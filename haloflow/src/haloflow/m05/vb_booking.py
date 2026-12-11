"""Voice booking V1 (VB1): booking logic. SYNTHETIC ONLY.

Governing: consolidated package v1r5 (sections 3 to 5) plus the v1r6 delta; Codex ALIGN for
CP0 (relay 20261206T044448Z). At CP0 every behaviour raised `NotImplementedError('VB1
skeleton')`; the names, types and enumerations below are the contract the frozen tests bind to.
CP1 implemented the attribution classifier, the late rule and the canonical digest. CP2
(design + v1r1 delta, Codex ALIGN 74ddd8a8) implements open_session, identify, verify (the
SYNTHETIC VERIFIER FIXTURE, not a verification policy), the authentication gate and the early
NOT_VERIFIED guard of offers, the authentication gate of book, decline, handoff (H1, pause
`h1_committed`, H2), end, and Sweepers.sweep_handoff. CP3 (design claude_vb1-cp3-design,
Codex ALIGN b2b160b4) implements offers (R17 visit binding, adapter search, the pure R6
prefilter `rule_allows`, minting in the authoritative gateway, R5 handles) and the R6 refusal
branches of book (OFFER_INVALID before RULE_FAILED). CP4 (design v1r1, Codex ALIGN 876985d6)
implements the B1 claim with R8 replay and its guard order, the bounded in-flight wait, the L
lease check, the adapter call with op_ref, `normalise_book`, B2 with its retry, and the F-fail
branches (i) to (iv) with stored response bytes; E during BOOKING records the request and
answers END_RECORDED. CP5 (design claude_vb1-cp5-design-v1r1 + v1r2, Codex ALIGN; freeze ALIGN
e975d2cd) implements the read-back with the R10 predicate `r10_match`, F-ok, request-path
attribution of an UNKNOWN result (FOUND -> B2 BOOKED(ref) -> read-back; ABSENT / UNDETERMINED
-> F-unres), F-unres, and the finalize retry; LOOKUP is read without the session lock (L1).
CP6 implements recovery (R), late receive (LR), the late sweep and SW abandon. CP7a (design
claude_vb1-cp7a-design-v1r2, Codex ALIGN) adds the outcome metric (R12) and the closed-value
event log (R13: `VbEvent`, `VbLog`); logging is additive and never changes a booking outcome.

Depends only on `vb_contract` (R16, T31): no `haloflow.synthetic` or vendor import.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import secrets
import time as _monotonic_time
import uuid
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from enum import Enum
from typing import Any, Final, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from haloflow.m05 import vb_text
from haloflow.m05.vb_commands import AUTH_REFUSALS, ITEM_FAULT_MESSAGE
from haloflow.m05.vb_contract import (
    Appointment,
    BookRaw,
    BookRawKind,
    Capabilities,
    ClinicBinding,
    DepartmentBinding,
    NotFound,
    PatientCriteria,
    SchedulingAdapter,
    Slot,
    SlotState,
    SlotStateKind,
    Unknown,
    VisitBinding,
    Window,
)

__all__ = [
    "CANONICAL_VERSION", "RESPONSE_VERSION", "Attribution", "CorrClass", "Disposition",
    "LateDecision", "ListClass", "Normalised", "NormalisedKind", "ObsKind", "OpTerminal",
    "SlotClass", "UnreachableLateInput", "canonical_bytes", "canonical_digest",
    "classify_attribution", "late_rule", "normalise_book", "R10Match", "r10_match",
    "Auth", "GatewayPort", "Reply", "VoiceBookingService", "RecoveryWorker", "Sweepers",
    "KNOWN_SQLSTATES", "OutcomeMetric", "TERMINAL_OUTCOMES", "VbEvent", "VbLog",
    "error_class_of", "outcome_metric", "sqlstate_of",
]

SKELETON: Final = "VB1 skeleton"
CANONICAL_VERSION: Final = "vb1-c1"  # v1r5 section 3.2, element 1
RESPONSE_VERSION: Final = "vb1-r1"  # v1r6 A2, key "v"


# --- attribution (v1r5 section 4.3) ----------------------------------------------------------


class SlotClass(Enum):
    OPEN = "OPEN"
    OCC_OURS_A = "OCC_OURS_A"
    OCC_OURS_I = "OCC_OURS_I"
    OCC_OTHER = "OCC_OTHER"
    NF = "NF"
    UNK = "UNK"
    NA = "NA"  # slot_ref_becomes_appointment_ref is false


class ListClass(Enum):
    L0 = "L0"
    L1 = "L1"
    LN = "LN"
    LU = "LU"


class CorrClass(Enum):
    EQ = "EQ"
    NE = "NE"
    CU = "CU"


class Attribution(Enum):
    FOUND = "FOUND"
    ABSENT = "ABSENT"
    UNDETERMINED = "UNDETERMINED"


def classify_attribution(can_read_correlation: bool, s: SlotClass, lst: ListClass,
                         c: CorrClass) -> Attribution:
    """The pure 14-row classifier (every one of the 168 inputs matches exactly one row).

    FOUND needs a correlation reading that equals ours (rows 1 and 10); an ambiguous or
    unreadable signal is UNDETERMINED, never ABSENT (v1r5 4.3).
    """
    S, L, C, A = SlotClass, ListClass, CorrClass, Attribution
    if s is S.OCC_OURS_A:  # rows 1-3
        return A.FOUND if can_read_correlation and c is C.EQ else A.UNDETERMINED
    if s in (S.OPEN, S.OCC_OTHER):  # rows 5-8
        return A.ABSENT if lst is L.L0 else A.UNDETERMINED
    if s is S.NA:  # rows 10-14
        if lst is L.L0:
            return A.ABSENT
        if lst is L.L1 and can_read_correlation and c is C.EQ:
            return A.FOUND
        return A.UNDETERMINED
    return A.UNDETERMINED  # rows 4 (OCC_OURS_I) and 9 (NF, UNK)


# --- normalisation (v1r5 section 4.2) --------------------------------------------------------


class NormalisedKind(Enum):
    BOOKED = "BOOKED"
    CONFLICT = "CONFLICT"
    REJECTED = "REJECTED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class Normalised:
    kind: NormalisedKind
    appointment_ref: str | None = None


def normalise_book(caps: Capabilities, raw: BookRaw) -> Normalised:
    """Map a raw book outcome by the declared conflict signal (distinct or generic). CP4.
    An occupied-slot error is a definitive CONFLICT only where the adapter declares a distinct
    conflict signal; a generic one is UNKNOWN (it may hide our own write). A success without an
    appointment reference cannot be recorded as WRITTEN, so it is UNKNOWN (fail closed)."""
    kind = raw.kind
    if kind is BookRawKind.SUCCESS:
        return (Normalised(NormalisedKind.BOOKED, raw.appointment_ref) if raw.appointment_ref
                else Normalised(NormalisedKind.UNKNOWN))
    if kind is BookRawKind.OCCUPIED:
        return Normalised(NormalisedKind.CONFLICT if caps.conflict_signal == "distinct"
                          else NormalisedKind.UNKNOWN)
    if kind is BookRawKind.VALIDATION:
        return Normalised(NormalisedKind.REJECTED)
    return Normalised(NormalisedKind.UNKNOWN)


# --- late observations (v1r5 section 5.5, LO1 to LO7) ----------------------------------------


class OpTerminal(Enum):
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"
    UNRESOLVED = "UNRESOLVED"


class ObsKind(Enum):
    BOOKED = "BOOKED"
    CONFLICT = "CONFLICT"
    REJECTED = "REJECTED"
    UNKNOWN = "UNKNOWN"


class Disposition(Enum):
    CONSISTENT = "CONSISTENT"
    KNOWN_UNRESOLVED = "KNOWN_UNRESOLVED"
    LATE_WRITE = "LATE_WRITE"
    DIVERGENT = "DIVERGENT"
    NO_EFFECT = "NO_EFFECT"
    NO_INFO = "NO_INFO"


class UnreachableLateInput(ValueError):
    """VERIFIED without a stored ref, or FAILED with one (v1r5 5.5 reachability)."""


@dataclass(frozen=True)
class LateDecision:
    rule: str  # "LO1" .. "LO7"
    disposition: Disposition
    item_reason: str | None  # late_write_after_resolution | late_result_contradiction | None
    discriminator: str  # the appointment_ref, the op_id, or "" when no item


def late_rule(op_state: OpTerminal, stored_ref: str | None, kind: ObsKind,
              ref: str | None, op_id: str) -> LateDecision:
    """One rule for every late observation; raises UnreachableLateInput on unreachable input."""
    if (op_state is OpTerminal.VERIFIED) != (stored_ref is not None) and \
            op_state is not OpTerminal.UNRESOLVED:
        raise UnreachableLateInput(f"{op_state.value} with stored_ref={stored_ref!r}")
    verified = op_state is OpTerminal.VERIFIED
    if kind is ObsKind.BOOKED:
        if ref is None:
            raise ValueError("a BOOKED observation carries an appointment_ref")
        if ref == stored_ref:
            return (LateDecision("LO1", Disposition.CONSISTENT, None, "") if verified
                    else LateDecision("LO2", Disposition.KNOWN_UNRESOLVED, None, ""))
        if verified:
            return LateDecision("LO4", Disposition.DIVERGENT, "late_write_after_resolution", ref)
        return LateDecision("LO3", Disposition.LATE_WRITE, "late_write_after_resolution", ref)
    if kind in (ObsKind.CONFLICT, ObsKind.REJECTED):
        if verified:
            return LateDecision("LO5", Disposition.DIVERGENT, "late_result_contradiction", op_id)
        return LateDecision("LO6", Disposition.NO_EFFECT, None, "")
    return LateDecision("LO7", Disposition.NO_INFO, None, "")


# --- canonical request (v1r5 section 3.2) ----------------------------------------------------


def canonical_bytes(elements: tuple[str, ...]) -> bytes:
    """JSON array of the 13 string elements; ensure_ascii, no whitespace, no newline."""
    if len(elements) != 13 or not all(isinstance(e, str) for e in elements):
        raise ValueError("the canonical request is exactly 13 string elements")
    if elements[0] != CANONICAL_VERSION:
        raise ValueError(f"canonical version must be {CANONICAL_VERSION}")
    return json.dumps(list(elements), ensure_ascii=True, separators=(",", ":")).encode("ascii")


def canonical_digest(elements: tuple[str, ...]) -> str:
    """Lowercase hex SHA-256 of `canonical_bytes`."""
    return hashlib.sha256(canonical_bytes(elements)).hexdigest()


# --- outcome metric (R12, T29) ------------------------------------------------------------------

TERMINAL_OUTCOMES: Final = ("BOOKED_VERIFIED", "PENDING_STAFF", "DECLINED", "REFUSED", "ABANDONED")


@dataclass(frozen=True)
class OutcomeMetric:
    """R12: computed over TERMINAL sessions only (every terminal outcome present, zero if none);
    non-terminal sessions (OPEN, VERIFIED, BOOKING) are counted separately as `open`."""

    terminal: dict[str, int]
    open: int


#: the non-terminal session statuses (counted as `open`, never as an outcome)
_OPEN_STATUSES: Final = ("OPEN", "VERIFIED", "BOOKING")


def outcome_metric(statuses: Iterable[str]) -> OutcomeMetric:
    """R12 / T29: every terminal outcome in TERMINAL_OUTCOMES order (zero if none) and the
    non-terminal count. Fails closed: a non-str element or an unknown status raises ValueError
    (never counted as open, never dropped). The type is checked before any comparison."""
    terminal = dict.fromkeys(TERMINAL_OUTCOMES, 0)
    open_count = 0
    for status in statuses:
        if type(status) is not str:
            raise ValueError("outcome_metric: a session status is not a str")
        if status in terminal:
            terminal[status] += 1
        elif status in _OPEN_STATUSES:
            open_count += 1
        else:
            raise ValueError("outcome_metric: unknown session status")
    return OutcomeMetric(terminal, open_count)


# --- the event log (R13; CP7a design v1r2 section 2) --------------------------------------------
#: One emitter, closed values only. Every event has a fixed schema (the call-site fields in render
#: order and, per field, its value type); a value is checked by its EXACT type first and is never
#: formatted, hashed or compared before that check; an invalid value is replaced by a fixed token
#: (`OTHER` in sqlstate slots, `INVALID` elsewhere). The record is one pre-rendered string with no
#: args, no extra, no exc_info and no stack_info: no exception, request, response or patient value
#: can reach a handler through it.

_LOG: Final = logging.getLogger(__name__)
_LOG_LEVEL: Final = logging.INFO
_INVALID: Final = "INVALID"
_OTHER: Final = "OTHER"
_INT_MAX: Final = 1_000_000
_CLINIC_MAX: Final = 64


class VbEvent(Enum):
    """The VB1 log events (design 2.3); the value is the rendered event name."""

    INGRESS_REJECTED = "ingress_rejected"      # E1 (router, haloflow.synthetic.vb_wiring)
    REQUEST_REFUSED = "request_refused"        # E2
    OP_FINALIZED = "op_finalized"              # E3
    OP_FAILED_RECORDED = "op_failed_recorded"  # E4
    OP_NOT_COMMITTED = "op_not_committed"      # E5
    READBACK = "readback"                      # E6
    ATTRIBUTION = "attribution"                # E7
    LATE_RECEIVED = "late_received"            # E8
    RECOVERY = "recovery"                      # E9 (claimed)
    RECOVERY_NONE = "recovery_none"            # E9 (nothing claimed)
    LATE_FINISH = "late_finish"                # E10
    SWEEP_PASS = "sweep_pass"                  # E11
    LATE_PENDING_AGED = "late_pending_aged"    # E12


#: design 2.2: the SQLSTATEs a log may carry (AUTH_REFUSALS, the item fault, the stale lease)
KNOWN_SQLSTATES: Final = frozenset(
    {state for state, _message in AUTH_REFUSALS} | {"P0001", "P0003"})
_ERROR_CLASSES: Final = frozenset({"GATEWAY", "TIMEOUT", "CONNECTION", "OTHER"})
_REPLY_KINDS: Final = frozenset(
    {kind for _status, kind in AUTH_REFUSALS.values()} | {"TEMPORARILY_UNAVAILABLE"})
_PATHS: Final = frozenset({"REQUEST", "RECOVERY"})
#: slot types other than a closed code set
_SQLSTATE: Final = "sqlstate"
_UUID: Final = "uuid"
_COUNT: Final = "count"
_Slot = frozenset[str] | str
#: event -> (renders the bound clinic first, ((call-site field, slot type), ...) in render order)
_SCHEMAS: Final[dict[VbEvent, tuple[bool, tuple[tuple[str, _Slot], ...]]]] = {
    VbEvent.INGRESS_REJECTED: (False, (
        ("reason", frozenset({"ROUTE_UNKNOWN", "BODY_TOO_LARGE", "BAD_REQUEST",
                              "SERVICE_ERROR"})),)),
    VbEvent.REQUEST_REFUSED: (False, (
        ("reply", _REPLY_KINDS), ("sqlstate", _SQLSTATE), ("error_class", _ERROR_CLASSES))),
    VbEvent.OP_FINALIZED: (False, (
        ("op_id", _UUID), ("gateway", frozenset({"FINALIZE_OK", "FINALIZE_UNRESOLVED"})),
        ("path", _PATHS))),
    VbEvent.OP_FAILED_RECORDED: (False, (("op_id", _UUID),)),
    VbEvent.OP_NOT_COMMITTED: (False, (
        ("op_id", _UUID),
        ("reason", frozenset({"LEASE_STALE", "LEASE_FAILED", "B2_STALE", "B2_EXHAUSTED",
                              "FINALIZE_STALE", "FINALIZE_EXHAUSTED"})),
        ("path", _PATHS))),
    VbEvent.READBACK: (False, (
        ("op_id", _UUID),
        ("result", frozenset({"MATCH", "MISMATCH", "UNBOUND", "NOT_APPOINTMENT"})))),
    VbEvent.ATTRIBUTION: (False, (
        ("op_id", _UUID), ("decision", frozenset({"FOUND", "ABSENT", "UNDETERMINED"})))),
    VbEvent.LATE_RECEIVED: (False, (
        ("op_id", _UUID), ("result", frozenset({"TERMINAL", "NON_TERMINAL", "LR_FAILED"})))),
    VbEvent.RECOVERY: (True, (
        ("op_id", _UUID), ("result", frozenset({"COMMITTED", "STOPPED"})))),
    VbEvent.RECOVERY_NONE: (True, (
        ("result", frozenset({"NONE_ELIGIBLE", "CLAIM_FAILED"})),)),
    VbEvent.LATE_FINISH: (False, (
        ("obs_id", _UUID),
        ("evidence", frozenset({"MATCHED_ACTIVE", "MISMATCH", "INACTIVE", "NOT_FOUND",
                                "UNKNOWN", "NOT_RUN"})),
        ("result", frozenset({"PROCESSED", "LEASE_STALE", "FINISH_STALE", "ITEM_FAULT",
                              "ERROR_END"})))),
    VbEvent.SWEEP_PASS: (True, (
        ("sweep", frozenset({"ABANDON", "HANDOFF", "LATE"})), ("count", _COUNT),
        ("ended", frozenset({"DRAINED", "ERROR", "BOUND"})))),
    VbEvent.LATE_PENDING_AGED: (True, (("count", _COUNT),)),
}


def _canonical_uuid(value: str) -> bool:
    """`value` (already known to be exactly a str) is a canonical lowercase dashed UUID."""
    if len(value) != 36:
        return False
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False


def _slot_value(slot: _Slot, value: object) -> str:
    """The rendered value of one slot, or its fixed fallback. The exact type is checked FIRST
    (a str subclass, bytes, a container or any other object is never hashed, compared or
    formatted); only an exact str / int reaches a membership, parse or range test."""
    if isinstance(slot, frozenset):
        return value if type(value) is str and value in slot else _INVALID
    if slot == _SQLSTATE:
        return value if type(value) is str and value in KNOWN_SQLSTATES else _OTHER
    if slot == _UUID:
        return value if type(value) is str and _canonical_uuid(value) else _INVALID
    if type(value) is int and 0 <= value <= _INT_MAX:
        return str(value)
    return _INVALID


class VbLog:
    """The VB1 event emitter (design 2.1). The clinic is BOUND at construction (the worker's own
    configured clinic; None for the request path and the router) and is never a call-site
    field. `emit` raises TypeError only for a programming error (not a VbEvent, an unknown or a
    missing field); it never raises on a field value."""

    def __init__(self, logger: logging.Logger, *, clinic_id: str | None) -> None:
        self._logger = logger
        self._clinic: str = (clinic_id if type(clinic_id) is str
                             and 1 <= len(clinic_id) <= _CLINIC_MAX else _INVALID)

    def emit(self, event: VbEvent, **fields: object) -> None:
        if type(event) is not VbEvent:
            raise TypeError("VbLog.emit: the event is not a VbEvent")
        has_clinic, schema = _SCHEMAS[event]
        names = {name for name, _slot in schema}
        if set(fields) != names:
            raise TypeError(f"VbLog.emit: the fields of {event.name} do not match its schema")
        parts = [f" {name}={_slot_value(slot, fields[name])}" for name, slot in schema]
        if has_clinic:
            parts.insert(0, f" clinic={self._clinic}")
        self._logger.log(_LOG_LEVEL, "vb " + event.value + "".join(parts))


def error_class_of(e: BaseException) -> str:
    """The error class DERIVED by isinstance only (design 2.2, R3.1); the exception's text and
    type name are never read: GATEWAY (a str `sqlstate` attribute), TIMEOUT, CONNECTION
    (ConnectionError / OSError), else OTHER."""
    try:
        state = getattr(e, "sqlstate", None)
    except Exception:  # noqa: BLE001 - a hostile attribute is no sqlstate
        state = None
    if isinstance(state, str):
        return "GATEWAY"
    if isinstance(e, TimeoutError):
        return "TIMEOUT"
    if isinstance(e, OSError):  # ConnectionError is an OSError
        return "CONNECTION"
    return "OTHER"


def sqlstate_of(e: BaseException) -> str:
    """The exception's `sqlstate` only if it is exactly a str in KNOWN_SQLSTATES, else OTHER."""
    try:
        state = getattr(e, "sqlstate", None)
    except Exception:  # noqa: BLE001 - a hostile attribute is no sqlstate
        return _OTHER
    return state if type(state) is str and state in KNOWN_SQLSTATES else _OTHER


#: the request path's emitter (unbound: the request path logs no clinic id)
_REQUEST_LOG: Final = VbLog(_LOG, clinic_id=None)


# --- orchestrator (v1r5 sections 5.2 to 5.5; v1r6 A1/A2) --------------------------------------


@dataclass(frozen=True)
class Auth:
    """The authenticated ingress identity (R1): bearer token hash and trusted called line."""

    token_sha256: str
    line_id: str


@dataclass(frozen=True)
class Reply:
    """What a request returns. `body` is the exact response bytes for terminal operation
    responses (v1r6 A2: the stored `response_json`, verbatim) and canonical JSON otherwise."""

    status: int
    kind: str
    body: str


class GatewayPort(Protocol):
    """One committed SECURITY DEFINER gateway call per method call (v1r5 5.1)."""

    async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]: ...


Clock = Callable[[], datetime]
Pause = Callable[[str], Awaitable[None]]  # test seam: named pause points (C1..C4, L, R)

#: The named pause points the orchestrator / workers await (test seam; a pause may block on an
#: event, or raise to simulate the worker dying there). Part of the frozen CP0 contract.
PAUSE_POINTS: Final = (
    "after_intent",            # C1: B1 committed, nothing else (0 book calls if killed here)
    "before_lease_check",      # X14: before L
    "after_lease_check",       # X21: L passed, adapter call not yet made
    "after_book_return",       # C2 / X23: adapter returned, B2 not yet called
    "after_written",           # C3: B2 committed WRITTEN, read-back not yet done
    "before_finalize",         # T57 (Codex CP0 F5): read-back done, F-ok / F-unres not yet called
    "after_finalize",          # C4: F-ok committed, response not yet returned
    "before_b2_retry",         # X19b variant k: B2 rolled back once, retry not yet made
    "recovery_after_attribution",  # X25: R classified, finalization not yet called
    "late_between_claim_and_finish",  # T59 restart: LP-claim committed, LP-finish not yet
    "h1_committed",            # T50: H1 committed, H2 not yet called
    "before_finalize_retry",   # T68 (CP0 F3, v1r1 R1): F-ok/F-unres rolled back once, no retry
    "late_before_finish",      # T59 / F7: LP lease re-check passed after read, LP-finish not yet
)
#: Leases are taken from the command's `now` (the service clock), 30 s (v1r5 5.2).
LEASE_SECONDS: Final = 30
#: Late observation retry backoff after the third failed attempt (Codex CP0 F7): delay before
#: attempt n (n >= 4) is min(BASE * 2 ** (n - 4), CAP) seconds. An observation with `attempts`
#: = a is eligible for LP-claim when its lease is free or `now > lease_until +
#: late_backoff_seconds(a + 1)` (strict, as v1r5 LP-claim `lease_until < now`; v1r2, Codex CP0
#: v1r1 R2). Observations are never dropped.
LATE_BACKOFF_BASE_SECONDS: Final = 60
LATE_BACKOFF_CAP_SECONDS: Final = 900
#: Health metric: PENDING late observations older than this are counted as aged (F7).
LATE_PENDING_AGED_SECONDS: Final = 900
LATE_PENDING_AGED_METRIC: Final = "vb_late_pending_aged"


def late_backoff_seconds(attempt: int) -> int:
    """Delay before late-observation attempt `attempt` (1-based); 0 for attempts 1 to 3, then
    min(BASE * 2 ** (attempt - 4), CAP); the cap is applied BEFORE the power (attempt >= 8), so
    any integer input is cheap (v1r1 4.2)."""
    if attempt <= 3:
        return 0
    if attempt >= 8:
        return LATE_BACKOFF_CAP_SECONDS
    return min(LATE_BACKOFF_BASE_SECONDS * (1 << (attempt - 4)), LATE_BACKOFF_CAP_SECONDS)


# --- local time (T14, Codex CP0 F2) ------------------------------------------------------------


def nonexistent_local(day: str, hhmm: str, tz: str) -> bool:
    """True when wall time `hhmm` on ISO `day` does not exist in `tz` (a spring-forward gap)."""
    naive = datetime.fromisoformat(f"{day}T{hhmm}:00")
    zone = ZoneInfo(tz)
    round_trip = naive.replace(tzinfo=zone).astimezone(UTC).astimezone(zone)
    return round_trip.replace(tzinfo=None) != naive


def in_open_hours(instant: datetime, open_from: str, open_to: str, tz: str) -> bool:
    """True when aware `instant`, read as local wall time in `tz`, lies in [open_from, open_to)."""
    if instant.tzinfo is None:
        raise ValueError("instant must be timezone-aware")
    local = instant.astimezone(ZoneInfo(tz)).time()
    return time.fromisoformat(open_from) <= local < time.fromisoformat(open_to)


# --- offer rules (R6; CP3 design section 4) ---------------------------------------------------
#: The Python MIRROR of the authoritative SQL predicate in vb_units (`_rule_ok`): used only to
#: prefilter search results before minting; the gateways re-apply the SQL predicate to the
#: CURRENT rules under the session lock (mint and B1). Fails closed on any malformed rule.

_HHMM: Final = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


def _str_list(value: object) -> list[str] | None:
    if isinstance(value, list) and all(isinstance(x, str) for x in value):
        return value
    return None


def _bounded_int(value: object, hi: int) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= hi:
        return value
    return None


def rule_allows(rules: dict[str, Any], dept_zones: dict[str, str], provider_id: str,
                department_id: str, location_id: str, start_utc: datetime,
                now: datetime) -> bool:
    """R6 for one offer against `rules`: provider, department (also bound, with its zone),
    location, lead time (inclusive), horizon (inclusive, a fixed UTC duration of days x 86400 s)
    and open hours [from, to) in the department's IANA zone. Explicitly True or False."""
    providers = _str_list(rules.get("eligible_providers"))
    departments = _str_list(rules.get("departments"))
    locations = _str_list(rules.get("locations"))
    lead = _bounded_int(rules.get("lead_time_minutes"), 999_999)
    horizon = _bounded_int(rules.get("horizon_days"), 9_999)
    hours_all = rules.get("open_hours")
    hours = hours_all.get(department_id) if isinstance(hours_all, dict) else None
    tz = dept_zones.get(department_id)
    if (providers is None or departments is None or locations is None or lead is None
            or horizon is None or tz is None or start_utc.tzinfo is None
            or not (isinstance(hours, list) and len(hours) == 2
                    and all(isinstance(h, str) and _HHMM.fullmatch(h) for h in hours))):
        return False
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return (provider_id in providers and department_id in departments
            and location_id in locations
            and start_utc >= now + timedelta(minutes=lead)
            and start_utc <= now + timedelta(seconds=horizon * 86400)
            and in_open_hours(start_utc, hours[0], hours[1], tz))


#: CP2: the request-path reply kinds and HTTP statuses (design 1(c); T01-T03 pin the first five)
_UNAVAILABLE: Final = (503, "TEMPORARILY_UNAVAILABLE")
_VERIFY_DIGEST_VERSION: Final = "vb1-v1"
_US: Final = "\x1f"
#: session statuses closed WITHOUT a staff item (no promise is ever due on them)
_CLOSED_NO_ITEM: Final = ("DECLINED", "REFUSED", "ABANDONED")
_GW_OPEN: Final = "m05_vb_session_open"
_GW_VERIFY: Final = "m05_vb_verify_record"
_GW_H1: Final = "m05_vb_handoff_request"
_GW_H2: Final = "m05_vb_handoff_process"
_GW_END: Final = "m05_vb_session_end"
_GW_SWEEP_HANDOFF: Final = "m05_vb_sweep_handoff"
_GW_L: Final = "m05_vb_lease_check"
_GW_B2: Final = "m05_vb_book_record"
#: CP6 gateways (design base 2.1-2.6)
_GW_R: Final = "m05_vb_recover_claim"
_GW_LR: Final = "m05_vb_late_receive"
_GW_LATE_CLAIM: Final = "m05_vb_late_claim"
_GW_LATE_LEASE: Final = "m05_vb_late_lease_check"
_GW_LATE_FINISH: Final = "m05_vb_late_finish"
_GW_SWEEP_ABANDON: Final = "m05_vb_sweep_abandon"
#: a bound on one sweep pass: at most this many claim calls (each iteration makes one claim, then
#: commits it or skips it, or stops); the finite-pass guarantee of every sweeper (v1r2 4)
_SWEEP_MAX: Final = 1000
#: CP4 (design claude_vb1-cp4-design-v1r1 sections 3-6, Codex ALIGN 876985d6)
#: R8 / v1r5 5.4: an existing non-terminal operation is waited for this long, on REAL monotonic
#: time (the injected Clock is a business clock and never advances in tests), polling the
#: write-free replay branch of the same B1 command
IN_FLIGHT_WAIT_SECONDS: Final = 2.0
IN_FLIGHT_POLL_SECONDS: Final = 0.1
#: v1r6 A2 / X19: B2 (and its F-fail) is retried in place, with the one adapter result already
#: obtained, at most this many attempts; the adapter is never called again
B2_ATTEMPTS: Final = 3
#: the session statuses a terminal outcome leaves (SESSION_CLOSED applies only after these)
_SESSION_TERMINAL: Final = ("BOOKED_VERIFIED", "PENDING_STAFF", "DECLINED", "REFUSED",
                            "ABANDONED")
_STALE: Final = ("P0003", "VB_STALE_LEASE")
_PLAIN_409: Final = ("CHANGED_PAYLOAD", "BOOKING_IN_PROGRESS", "SESSION_CLOSED",
                     "OFFER_INVALID", "RULE_FAILED")


@dataclass(frozen=True)
class _PollFailure:
    """An exception raised INSIDE one poll, carried as a value so the outer deadline's
    TimeoutError can never be confused with a gateway TimeoutError (Codex CP4 pin)."""

    error: Exception


def _is_stale(error: Exception) -> bool:
    return (str(getattr(error, "sqlstate", "")), str(getattr(error, "message", ""))) == _STALE


def _is_item_fault(error: Exception) -> bool:
    """The item-insert fault (seam `vb_item_fault`): the whole transaction rolled back."""
    return (str(getattr(error, "sqlstate", "")), str(getattr(error, "message", ""))) == (
        "P0001", ITEM_FAULT_MESSAGE)


def _pending_confirmation() -> Reply:
    """v1r5 5.4: an operation still non-terminal (no promise, no booking claim)."""
    return _reply(200, "PENDING_CONFIRMATION")


def _unavailable() -> Reply:
    return _reply(*_UNAVAILABLE, text=vb_text.temporarily_unavailable_text())


def _stored(response_json: str) -> Reply:
    """A terminal operation response: the stored bytes verbatim (v1r6 A2)."""
    return Reply(200, str(json.loads(response_json)["kind"]), response_json)


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _reply(status: int, kind: str, **fields: Any) -> Reply:
    body = json.dumps({"kind": kind, **fields}, ensure_ascii=True, separators=(",", ":"))
    return Reply(status, kind, body)


def _refusal(error: Exception) -> Reply:
    """Map a gateway error to a reply by its EXACT (SQLSTATE, message) pair (Codex CP2 pin):
    the five request-path refusals; anything else (connection loss with an unknown commit
    outcome, item fault, malformed, unexpected) is TEMPORARILY_UNAVAILABLE with no promise and
    no detail. Logs E2 with the mapped reply kind and the derived codes only (CP7a 2.3)."""
    pair = (str(getattr(error, "sqlstate", "")), str(getattr(error, "message", "")))
    status, kind = AUTH_REFUSALS.get(pair, _UNAVAILABLE)
    _REQUEST_LOG.emit(VbEvent.REQUEST_REFUSED, reply=kind, sqlstate=sqlstate_of(error),
                      error_class=error_class_of(error))
    if kind == _UNAVAILABLE[1]:
        return _reply(status, kind, text=vb_text.temporarily_unavailable_text())
    return _reply(status, kind)


def verify_digest(session_id: str, patient_ref: str, dob: str) -> str:
    """SYNTHETIC VERIFIER FIXTURE (DOB equality against the single lookup candidate); not a
    verification policy. Session-bound, so a digest cannot be replayed into another session."""
    text = _US.join((_VERIFY_DIGEST_VERSION, session_id, patient_ref, dob))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


#: the seven offer-bound request fields, in canonical order (v1r5 3.2 elements 7-13)
BOOK_FIELDS: Final = ("visit_type_id", "provider_id", "department_id", "location_id",
                      "slot_ref", "start_utc", "end_utc")
_GW_MINT: Final = "m05_vb_offer_mint"
_GW_B1: Final = "m05_vb_book_intent"


def _utc_z(t: datetime) -> str:
    """UTC to the second with a Z (the canonical and offer instant form)."""
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _offset(t: datetime, tz: str) -> str:
    off = t.astimezone(ZoneInfo(tz)).utcoffset()
    assert off is not None
    minutes = int(off.total_seconds()) // 60
    sign = "-" if minutes < 0 else "+"
    return f"{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"


def _slot_provenance_ok(slot: Slot, binding: ClinicBinding, visit: VisitBinding) -> bool:
    """The neutral Slot contract before minting (Codex CP3 pin 2): the practice the slot came
    from is the binding's, it supports the bound vendor visit type, its department is bound,
    and its instants are aware, second-aligned and ordered."""
    return (slot.practice_id == binding.practice_id
            and visit.vendor_visit_type_id in slot.visit_type_ids
            and binding.department(slot.department_id) is not None
            and slot.start_utc.tzinfo is not None and slot.end_utc.tzinfo is not None
            and slot.start_utc < slot.end_utc
            and slot.start_utc.microsecond == 0 and slot.end_utc.microsecond == 0)


def _offer_spec(handle_sha256: str, slot: Slot, tz: str) -> dict[str, str]:
    return {"handle_sha256": handle_sha256, "slot_ref": slot.slot_ref,
            "provider_id": slot.provider_id, "department_id": slot.department_id,
            "location_id": slot.location_id, "start_utc": _utc_z(slot.start_utc),
            "end_utc": _utc_z(slot.end_utc), "time_zone": tz}


def _offer_reply(handle: str, slot: Slot, visit_type_id: str, tz: str) -> dict[str, str]:
    return {"handle": handle, "slot_ref": slot.slot_ref, "visit_type_id": visit_type_id,
            "provider_id": slot.provider_id, "department_id": slot.department_id,
            "location_id": slot.location_id, "start_utc": _utc_z(slot.start_utc),
            "end_utc": _utc_z(slot.end_utc), "time_zone": tz,
            "offset": _offset(slot.start_utc, tz),
            "start_local": slot.start_utc.astimezone(ZoneInfo(tz)).isoformat()}


def _binding(scope: dict[str, Any]) -> ClinicBinding:
    """The clinic binding read under the gateway's authentication and scope checks (2.1)."""
    b = scope["binding"]
    return ClinicBinding(
        str(scope["clinic_id"]), str(b["practice_id"]),
        tuple(DepartmentBinding(str(d), str(tz)) for d, tz in sorted(b["departments"].items())),
        tuple(VisitBinding(str(vt), str(vv)) for vt, vv in sorted(b["visit_types"].items())))


# --- CP5: R10 and request-path attribution (design claude_vb1-cp5-design-v1r1 sections 5-6) ----

_GW_FOK: Final = "m05_vb_book_finalize_ok"
_GW_FUNRES: Final = "m05_vb_book_finalize_unresolved"
#: design 9: F-ok / F-unres are retried in place like B2, with the same in-memory result
FINALIZE_ATTEMPTS: Final = 3


class R10Match(Enum):
    """The R10 record predicate (stated contract, Codex freeze ALIGN e975d2cd)."""

    MATCH = "MATCH"
    MISMATCH = "MISMATCH"
    UNBOUND = "UNBOUND"


def _parse_z(text: str) -> datetime:
    """A canonical RFC 3339 UTC second with Z (as stored at B1) as an aware instant."""
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def r10_match(record: Appointment, *, binding: ClinicBinding, canonical: tuple[str, ...],
              appointment_ref: str | None) -> R10Match:
    """R10 (design 5): `canonical` is the 13-element B1 tuple ([5] patient, [6] internal visit
    type, [7] provider, [8] department, [9] location, [11] start, [12] end). UNBOUND when the
    internal visit type has no vendor mapping (fail closed, whatever the record holds);
    otherwise MATCH only when every clause holds, else MISMATCH. With `appointment_ref` None
    (the attribution list filter) the ref clause is skipped."""
    visit = binding.visit(canonical[6])
    if visit is None:
        return R10Match.UNBOUND
    try:
        start, end = _parse_z(canonical[11]), _parse_z(canonical[12])
    except ValueError:
        return R10Match.MISMATCH
    instants_ok = (record.start_utc.tzinfo is not None and record.end_utc.tzinfo is not None
                   and record.start_utc == start and record.end_utc == end)
    ok = (record.status == "active"
          and record.practice_id == binding.practice_id
          and record.patient_ref == canonical[5]
          and record.department_id == canonical[8]
          and binding.department(record.department_id) is not None
          and record.provider_id == canonical[7]
          and record.location_id == canonical[9]
          and visit.vendor_visit_type_id in record.visit_type_ids
          and instants_ok
          and (appointment_ref is None or record.appointment_ref == appointment_ref))
    return R10Match.MATCH if ok else R10Match.MISMATCH


def _r10_canonical(scope: dict[str, Any], fields: dict[str, str]) -> tuple[str, ...]:
    """The request side of R10: the bound fields B1 stored (the R6 check made the session's
    patient element equal to the locked row), in canonical positions; positions 0-4 are not
    used by R10 or attribution."""
    return ("", str(scope["clinic_id"]), str(scope["session_id"]), "", "",
            str(scope.get("patient_ref") or ""), *(fields[k] for k in BOOK_FIELDS))


def _slot_class(state: SlotState, patient_ref: str) -> tuple[SlotClass, Appointment | None]:
    """S of v1r5 4.3; "ours" means the session's patient. Returns the slot's appointment as the
    correlation candidate for OCC_OURS_A."""
    if state.kind is SlotStateKind.OPEN:
        return SlotClass.OPEN, None
    if state.kind is SlotStateKind.NOT_FOUND:
        return SlotClass.NF, None
    appt = state.appointment
    if state.kind is not SlotStateKind.OCCUPIED or appt is None:
        return SlotClass.UNK, None
    if appt.patient_ref != patient_ref:
        return SlotClass.OCC_OTHER, None
    if appt.status == "active":
        return SlotClass.OCC_OURS_A, appt
    return SlotClass.OCC_OURS_I, None


def _list_class(found: list[Appointment] | Unknown, binding: ClinicBinding,
                canon: tuple[str, ...]) -> tuple[ListClass, Appointment | None]:
    """L of v1r5 4.3: active records matching every bound field (the R10 predicate without the
    ref clause). An unknown read, or an unbound internal visit type (even for an empty list),
    is LU (fails closed to UNDETERMINED, never absence)."""
    if isinstance(found, Unknown) or binding.visit(canon[6]) is None:
        return ListClass.LU, None
    results = [r10_match(r, binding=binding, canonical=canon, appointment_ref=None)
               for r in found]
    if R10Match.UNBOUND in results:
        return ListClass.LU, None
    matches = [r for r, m in zip(found, results, strict=True) if m is R10Match.MATCH]
    if not matches:
        return ListClass.L0, None
    if len(matches) == 1:
        return ListClass.L1, matches[0]
    return ListClass.LN, None


class _StaleLease(Exception):
    """L was refused P0003 VB_STALE_LEASE: another worker owns the operation; no further adapter
    call. The request path answers with one R8 replay read (D1); R stops (counts 0)."""


class _Stop(Exception):
    """A resolution step failed in a way that is not a stale lease (e.g. L lost the connection):
    stop with `reply` (request path) or count 0 (R). Nothing more is called."""

    def __init__(self, reply: Reply) -> None:
        super().__init__(reply.kind)
        self.reply = reply


class _StaleB2(Exception):
    """B2 was refused P0003: the in-memory adapter result could not be recorded by this worker.
    The request path sends it as LR (spec 5.4); R stops (counts 0) and never sends LR."""

    def __init__(self, normalised: Normalised) -> None:
        super().__init__(normalised.kind.value)
        self.normalised = normalised


class _B2Exhausted(Exception):
    """Every in-place B2 attempt failed (rolled back or uncertain). The request path sends LR for
    a definitive CONFLICT / REJECTED, then answers 503 (X19b); R stops (counts 0)."""

    def __init__(self, normalised: Normalised) -> None:
        super().__init__(normalised.kind.value)
        self.normalised = normalised


@dataclass(frozen=True)
class _Done:
    """The end of one resolution: the reply for the request path, and whether a finalizer (F-ok /
    F-unres) RETURNED its committed terminal state (R counts only that, v1r1 5 Q4)."""

    reply: Reply
    committed: bool


class _Resolver:
    """The shared resolution core (CP6 design 3.1, v1r1 5 Q4): the accepted CP5 code paths (L
    before every adapter read, read-back with R10, attribution, F-ok / F-unres with their
    in-place retry) used by the request worker and by R. Stale and failed steps are raised as
    `_StaleLease` / `_Stop` / `_StaleB2` / `_B2Exhausted`; each caller decides what they mean
    (the request path: D1 replay read, LR; R: count 0). Request-only behaviour (LR, D1) is not
    here. Both subclasses hold gateways, adapter, worker_id, clock and pause as attributes read at
    call time. CP7a: every non-commit exit logs E5, a RETURNED finalizer E3, the read-back E6 and
    the attribution E7, with the subclass's `_path` (REQUEST / RECOVERY)."""

    gateways: GatewayPort
    adapter: SchedulingAdapter
    worker_id: str
    clock: Clock
    pause: Pause | None
    _log: VbLog
    _path: str

    def _not_committed(self, op_id: str, reason: str) -> None:
        self._log.emit(VbEvent.OP_NOT_COMMITTED, op_id=op_id, reason=reason, path=self._path)

    def _now(self) -> str:
        return _iso(self.clock())

    async def _pause(self, name: str) -> None:
        if self.pause is not None:
            await self.pause(name)

    async def _b2(self, clinic_id: str, op_id: str, normalised: Normalised) -> dict[str, Any]:
        """B2 with its in-place retry (v1r6 A2 / X19), one in-memory result, no adapter call:
        attempts 1-3 with `before_b2_retry`; stale -> _StaleB2; exhausted -> _B2Exhausted."""
        for attempt in range(1, B2_ATTEMPTS + 1):
            if attempt > 1:
                await self._pause("before_b2_retry")
            try:
                return await self.gateways.call(_GW_B2, {
                    "clinic_id": clinic_id, "now": self._now(), "op_id": op_id,
                    "worker_id": self.worker_id, "attempt": attempt,
                    "normalised": {"kind": normalised.kind.value,
                                   "appointment_ref": normalised.appointment_ref}})
            except Exception as error:  # noqa: BLE001 - rolled back, or an uncertain commit
                if _is_stale(error):
                    self._not_committed(op_id, "B2_STALE")
                    raise _StaleB2(normalised) from None
                if attempt == B2_ATTEMPTS:
                    self._not_committed(op_id, "B2_EXHAUSTED")
                    raise _B2Exhausted(normalised) from None
        raise AssertionError("unreachable")  # pragma: no cover

    async def _lease(self, clinic_id: str, op_id: str) -> None:
        """L before every operation-resolution adapter call: returns when renewed; a stale lease
        raises _StaleLease, any other failure _Stop(503). No adapter call follows either."""
        try:
            await self.gateways.call(_GW_L, {"clinic_id": clinic_id, "now": self._now(),
                                             "op_id": op_id, "worker_id": self.worker_id})
        except Exception as error:  # noqa: BLE001 - L failed: no further adapter call
            if _is_stale(error):
                self._not_committed(op_id, "LEASE_STALE")
                raise _StaleLease from None
            self._not_committed(op_id, "LEASE_FAILED")
            raise _Stop(_unavailable()) from None

    async def _read_back(self, clinic_id: str, binding: ClinicBinding, op_id: str, ref: str,
                         canon: tuple[str, ...]) -> _Done:
        """WRITTEN(ref) -> ONE read (L, get_appointment), R10 in Python, then F-ok with the five
        read-back values or F-unres write_unconfirmed_readback. The read result is kept in
        memory: a finalize retry never reads again (design 5). CP7a E6 logs the ONE R10 result
        (NOT_APPOINTMENT, with no R10 call, when the read returned no Appointment)."""
        await self._lease(clinic_id, op_id)
        try:
            record = await self.adapter.get_appointment(binding, ref)
        except Exception:  # noqa: BLE001 - transport: unknown, never a confirmation
            record = Unknown("transport")
        match: R10Match | None = None
        if isinstance(record, Appointment):
            match = r10_match(record, binding=binding, canonical=canon, appointment_ref=ref)
        self._log.emit(VbEvent.READBACK, op_id=op_id,
                       result="NOT_APPOINTMENT" if match is None else match.value)
        readback: dict[str, str] | None = None
        if isinstance(record, Appointment) and match is R10Match.MATCH:
            dept = binding.department(record.department_id)
            assert dept is not None  # R10 MATCH requires the department to be bound
            readback = {"appointment_ref": record.appointment_ref,
                        "start_utc": _utc_z(record.start_utc), "time_zone": dept.time_zone,
                        "provider_display": record.provider_display,
                        "location_display": record.location_display}
        await self._pause("before_finalize")
        if readback is not None:
            return await self._finalize(_GW_FOK, clinic_id, op_id, {"readback": readback})
        return await self._finalize(_GW_FUNRES, clinic_id, op_id,
                                    {"cause": "write_unconfirmed_readback"})

    async def _classify(self, clinic_id: str, binding: ClinicBinding, op_id: str, op_ref: str,
                        canon: tuple[str, ...]) -> tuple[Attribution, Appointment | None]:
        """Attribution of an INTENT / UNKNOWN operation (design 6, the v1r5 4.3 procedure): S, L
        and C inputs, each read after its own L; the pure CP1 classifier decides. A read failure
        is an unknown input (UNK / LU), never absence. Returns the decision and the FOUND
        candidate. `book` is never called."""
        caps = self.adapter.capabilities()
        patient = canon[5]
        s, candidate = SlotClass.NA, None
        if caps.slot_ref_becomes_appointment_ref:  # otherwise S = NA and NO read_slot call
            await self._lease(clinic_id, op_id)
            try:
                state = await self.adapter.read_slot(binding, canon[10])
            except Exception:  # noqa: BLE001 - an unknown input, never absence
                state = SlotState(SlotStateKind.UNKNOWN)
            s, candidate = _slot_class(state, patient)
        lst = ListClass.L0
        if s in (SlotClass.OPEN, SlotClass.OCC_OTHER, SlotClass.NA):
            await self._lease(clinic_id, op_id)
            try:
                found = await self.adapter.list_patient_appointments(
                    binding, patient, Window(_parse_z(canon[11]), _parse_z(canon[12])))
            except Exception:  # noqa: BLE001 - an unknown input, never absence
                found = Unknown("transport")
            lst, single = _list_class(found, binding, canon)
            if single is not None:
                candidate = single
        corr = CorrClass.CU
        if caps.can_read_correlation and candidate is not None:
            corr = CorrClass.EQ if candidate.correlation_ref == op_ref else CorrClass.NE
        return classify_attribution(caps.can_read_correlation, s, lst, corr), candidate

    async def _resolve(self, clinic_id: str, binding: ClinicBinding, op_id: str,
                       canon: tuple[str, ...], decision: Attribution,
                       candidate: Appointment | None) -> _Done:
        """FOUND -> B2 BOOKED(ref) -> read-back; ABSENT -> F-unres none_found; UNDETERMINED ->
        F-unres ambiguous. CP7a E7 logs the classifier's decision."""
        self._log.emit(VbEvent.ATTRIBUTION, op_id=op_id, decision=decision.value)
        if decision is Attribution.FOUND and candidate is not None:
            ref = candidate.appointment_ref
            out = await self._b2(clinic_id, op_id, Normalised(NormalisedKind.BOOKED, ref))
            if out.get("outcome") != "WRITTEN":
                return _Done(_unavailable(), False)
            await self._pause("after_written")
            return await self._read_back(clinic_id, binding, op_id, ref, canon)
        cause = ("write_unconfirmed_none_found" if decision is Attribution.ABSENT
                 else "write_unconfirmed_ambiguous")
        await self._pause("before_finalize")
        return await self._finalize(_GW_FUNRES, clinic_id, op_id, {"cause": cause})

    async def _finalize(self, gateway: str, clinic_id: str, op_id: str,
                        extra: dict[str, Any]) -> _Done:
        """F-ok / F-unres with the in-place retry (design 9): attempts 1-3 with
        `before_finalize_retry`, the same in-memory result, no adapter call. Stale (P0003) ->
        PENDING_CONFIRMATION (an earlier uncertain commit lands here too, never a success);
        exhausted -> 503 with nothing stored (a later R resolves it). Only a returned committed
        state is `committed`. CP7a: E3 only once the call RETURNED (committed); a stale or
        exhausted finalizer logs E5."""
        out: dict[str, Any] | None = None
        for attempt in range(1, FINALIZE_ATTEMPTS + 1):
            if attempt > 1:
                await self._pause("before_finalize_retry")
            try:
                out = await self.gateways.call(gateway, {
                    "clinic_id": clinic_id, "now": self._now(), "op_id": op_id,
                    "worker_id": self.worker_id, "attempt": attempt, **extra})
                break
            except Exception as error:  # noqa: BLE001 - rolled back, or an uncertain commit
                if _is_stale(error):
                    self._not_committed(op_id, "FINALIZE_STALE")
                    return _Done(_pending_confirmation(), False)
                if attempt == FINALIZE_ATTEMPTS:
                    self._not_committed(op_id, "FINALIZE_EXHAUSTED")
                    return _Done(_unavailable(), False)
        assert out is not None
        self._log.emit(VbEvent.OP_FINALIZED, op_id=op_id, path=self._path,
                       gateway="FINALIZE_OK" if gateway == _GW_FOK else "FINALIZE_UNRESOLVED")
        await self._pause("after_finalize")
        return _Done(_stored(str(out["response_json"])), True)


class VoiceBookingService(_Resolver):
    """The request orchestrator: several gateway calls per request, adapter calls between."""

    _path = "REQUEST"

    def __init__(self, gateways: GatewayPort, adapter: SchedulingAdapter, *, worker_id: str,
                 clock: Clock, pause: Pause | None = None) -> None:
        self.gateways = gateways
        self.adapter = adapter
        self.worker_id = worker_id
        self.clock = clock
        self.pause = pause
        self._log = VbLog(_LOG, clinic_id=None)  # the request path logs no clinic id

    # --- helpers ------------------------------------------------------------------------------

    async def _verify_record(self, auth: Auth, session_id: str,
                             result: dict[str, Any]) -> dict[str, Any]:
        return await self.gateways.call(_GW_VERIFY, {
            "auth": {"token_sha256": auth.token_sha256, "line_id": auth.line_id},
            "now": self._now(), "session_id": session_id, "result": result})

    async def _lookup(self, auth: Auth, session_id: str) -> dict[str, Any]:
        """LOOKUP: authentication, line and session scope, read-only. A refusal raises, so the
        caller makes no adapter call (R1, R2)."""
        return await self._verify_record(auth, session_id, {"kind": "LOOKUP"})

    async def _settle(self, scope: dict[str, Any], *, after_h1: bool = True) -> Reply:
        """After a committed reason (H1 effect): pause `h1_committed`, then H2 (one attempt).
        A promise only when H2 reports the item committed or already confirmed. H2 rechecks
        the pointer and the pending reasons under its own lock; `scope` is only a hint."""
        if scope.get("active_op_id") is not None:
            return _reply(200, "HANDOFF_QUEUED", text=vb_text.QUEUED_TEXT)  # finalizer's work
        if after_h1:
            await self._pause("h1_committed")
        try:
            h2 = await self.gateways.call(_GW_H2, {
                "clinic_id": scope["clinic_id"], "now": self._now(),
                "session_id": scope["session_id"], "worker_id": self.worker_id, "attempt": 1})
        except Exception as error:  # noqa: BLE001 - mapped; the marker stays for SW handoff
            return _refusal(error)
        return self._state_reply(h2)

    def _state_reply(self, state: dict[str, Any]) -> Reply:
        """A reply from committed session state only: a staff promise exactly when every reason
        has a committed item and no operation is active."""
        status, pending = state.get("status"), list(state.get("pending") or [])
        done = list(state.get("done") or [])
        if state.get("active_op_id") is not None:
            return _reply(200, "HANDOFF_QUEUED", text=vb_text.QUEUED_TEXT) if pending or done \
                else _reply(409, "BOOKING_IN_PROGRESS")
        if done and not pending:
            cb = state.get("callback_text")
            return _reply(200, "HANDOFF", callback=cb, text=vb_text.pending_text(cb))
        if pending:  # committed reason without a confirmed item: no promise
            return _reply(*_UNAVAILABLE, text=vb_text.temporarily_unavailable_text())
        if status in _CLOSED_NO_ITEM:
            return _reply(200, "SESSION_ENDED", text=vb_text.ENDED_TEXT)
        if status == "VERIFIED":
            return _reply(200, "VERIFIED", text=vb_text.VERIFIED_TEXT)
        if status == "BOOKED_VERIFIED":
            return _reply(200, "BOOKED")
        return _reply(200, "VERIFY_REQUIRED", text=vb_text.VERIFY_PROMPT_TEXT)

    async def _after_record(self, scope: dict[str, Any]) -> Reply:
        if scope.get("pending"):
            return await self._settle(scope)
        return self._state_reply(scope)

    # --- request methods ------------------------------------------------------------------------

    async def open_session(self, auth: Auth, provider_call_id: str,
                           body_clinic_id: str | None = None) -> Reply:
        try:
            out = await self.gateways.call(_GW_OPEN, {
                "auth": {"token_sha256": auth.token_sha256, "line_id": auth.line_id},
                "now": self._now(), "provider_call_id": provider_call_id,
                "body_clinic_id": body_clinic_id})
        except Exception as error:  # noqa: BLE001 - mapped by exact code/message pair
            return _refusal(error)
        return _reply(200, "SESSION_OPEN", session_id=str(out["session_id"]))

    async def identify(self, auth: Auth, session_id: str, phone: str) -> Reply:
        try:
            scope = await self._lookup(auth, session_id)
        except Exception as error:  # noqa: BLE001
            return _refusal(error)
        if scope["status"] != "OPEN" or scope.get("pending"):
            return await self._after_record(scope)  # no adapter call on a decided session
        try:
            found = await self.adapter.search_patients(_binding(scope),
                                                       PatientCriteria(phone=phone))
        except Exception:  # noqa: BLE001 - transport failure: fail closed, never "no candidate"
            found = Unknown("transport")
        if isinstance(found, Unknown):
            return _reply(*_UNAVAILABLE, text=vb_text.temporarily_unavailable_text())
        if len(found) == 1:
            c = found[0]
            digest = (None if c.dob is None
                      else verify_digest(str(scope["session_id"]), c.patient_ref, c.dob))
            result: dict[str, Any] = {"kind": "CANDIDATES", "patient_ref": c.patient_ref,
                                      "verify_digest": digest}
        else:
            result = {"kind": "UNKNOWN_CALLER" if not found else "SHARED_PHONE"}
        try:
            scope = await self._verify_record(auth, session_id, result)
        except Exception as error:  # noqa: BLE001
            return _refusal(error)
        return await self._after_record(scope)

    async def verify(self, auth: Auth, session_id: str, verifier_input: dict[str, Any]) -> Reply:
        try:
            scope = await self._lookup(auth, session_id)
        except Exception as error:  # noqa: BLE001
            return _refusal(error)
        if scope["status"] != "OPEN" or scope.get("pending"):
            return await self._after_record(scope)
        # SYNTHETIC VERIFIER FIXTURE (DOB equality against the single lookup candidate); not
        # a verification policy. Pure: no adapter call. The hint never leaves this method.
        hint = scope.get("patient_ref")
        result: dict[str, Any]
        if verifier_input == {"declined": True}:
            result = {"kind": "VERIFY_DECLINED"}
        elif verifier_input == {"new_patient": True}:
            result = {"kind": "NEW_PATIENT"}
        elif set(verifier_input) == {"dob"} and isinstance(verifier_input["dob"], str) and hint:
            result = {"kind": "DOB_CHECK", "digest": verify_digest(
                str(scope["session_id"]), str(hint), verifier_input["dob"])}
        else:
            result = {"kind": "VERIFY_FAILED"}
        try:
            scope = await self._verify_record(auth, session_id, result)
        except Exception as error:  # noqa: BLE001
            return _refusal(error)
        return await self._after_record(scope)

    async def offers(self, auth: Auth, session_id: str, visit_type_id: str,
                     window_days: int = 14) -> Reply:
        try:
            scope = await self._lookup(auth, session_id)  # R1/R2/R14 gate from CP2 on
        except Exception as error:  # noqa: BLE001
            return _refusal(error)
        if scope["status"] not in ("VERIFIED", "BOOKED_VERIFIED"):  # CP5 L2 (T36, R18)
            return _reply(409, "NOT_VERIFIED", text=vb_text.NOT_VERIFIED_TEXT)
        binding = _binding(scope)
        visit = binding.visit(visit_type_id)
        if visit is None:  # R17: refused with no adapter call (T32)
            return _reply(409, "VISIT_TYPE_UNBOUND")
        now = self.clock()
        if not isinstance(window_days, int) or not 1 <= window_days <= 400:
            return _reply(400, "BAD_REQUEST")
        try:
            found = await self.adapter.search_open_slots(
                binding, visit, Window(now, now + timedelta(days=window_days)))
        except Exception:  # noqa: BLE001 - transport failure: unavailable, never "no slots"
            found = Unknown("transport")
        if isinstance(found, Unknown):
            return _reply(*_UNAVAILABLE, text=vb_text.temporarily_unavailable_text())
        zones = {d.department_id: d.time_zone for d in binding.departments}
        raw_rules = scope.get("rules")
        rules: dict[str, Any] = raw_rules if isinstance(raw_rules, dict) else {}
        specs: dict[str, tuple[str, Slot]] = {}
        for slot in found:
            if not _slot_provenance_ok(slot, binding, visit) or not rule_allows(
                    rules, zones, slot.provider_id, slot.department_id, slot.location_id,
                    slot.start_utc, now):
                continue
            handle = secrets.token_urlsafe(16)  # R5: 128 random bits; only its hash is stored
            specs[hashlib.sha256(handle.encode("ascii")).hexdigest()] = (handle, slot)
        if not specs:
            return _reply(200, "OFFERS", offers=[])  # genuine empty availability
        try:
            out = await self.gateways.call(_GW_MINT, {
                "auth": {"token_sha256": auth.token_sha256, "line_id": auth.line_id},
                "now": self._now(), "session_id": session_id, "visit_type_id": visit_type_id,
                "offers": [_offer_spec(h, s, zones[s.department_id]) for h, (_r, s)
                           in specs.items()]})
        except Exception as error:  # noqa: BLE001 - an uncertain commit never yields OFFERS
            return _refusal(error)
        if out.get("outcome") == "NOT_VERIFIED":
            return _reply(409, "NOT_VERIFIED", text=vb_text.NOT_VERIFIED_TEXT)
        if out.get("outcome") != "MINTED":
            return _reply(409, str(out.get("outcome", "VISIT_TYPE_UNBOUND")))
        minted = [h for h in out.get("minted", []) if h in specs]  # confirmed by the commit
        return _reply(200, "OFFERS", offers=[
            _offer_reply(specs[h][0], specs[h][1], visit_type_id, zones[specs[h][1].department_id])
            for h in minted])

    async def book(self, auth: Auth, session_id: str, client_op_id: str, offer_handle: str,
                   fields: dict[str, str]) -> Reply:
        """CP4: authentication, then B1 in the gateway: R8 replay first (stored bytes / in-flight
        wait / CHANGED_PAYLOAD), then the new-attempt guards, the R6 refusals and the claim;
        after a claim L, one adapter call, normalisation and B2 with its in-place retry. No
        status gate here: R8 replay must work on a closed session."""
        try:
            scope = await self._lookup(auth, session_id)  # R1/R2/R14; the session patient
        except Exception as error:  # noqa: BLE001
            return _refusal(error)
        if set(fields) != set(BOOK_FIELDS) or not all(isinstance(fields[k], str)
                                                      for k in BOOK_FIELDS):
            return _reply(409, "OFFER_INVALID")  # e.g. an injected patient_ref (T11)
        handle_sha256 = hashlib.sha256(offer_handle.encode("utf-8")).hexdigest()
        elements = (CANONICAL_VERSION, str(scope["clinic_id"]), str(scope["session_id"]),
                    client_op_id, handle_sha256, str(scope.get("patient_ref") or ""),
                    *(fields[k] for k in BOOK_FIELDS))
        canonical = canonical_bytes(elements).decode("ascii")
        command = {
            "auth": {"token_sha256": auth.token_sha256, "line_id": auth.line_id},
            "now": self._now(), "session_id": session_id, "client_op_id": client_op_id,
            "handle_sha256": handle_sha256, "canonical": canonical,
            "digest": hashlib.sha256(canonical.encode("ascii")).hexdigest(),
            "worker_id": self.worker_id}
        try:
            out = await self.gateways.call(_GW_B1, command)
        except Exception as error:  # noqa: BLE001 - an uncertain commit never yields a claim
            return _refusal(error)
        outcome = out.get("outcome")
        if outcome == "REPLAY":
            return _stored(str(out["response_json"]))
        if outcome == "IN_FLIGHT":
            return await self._await_in_flight(command)
        if outcome in _PLAIN_409:
            return _reply(409, str(outcome))
        if outcome == "NOT_VERIFIED":
            return _reply(409, "NOT_VERIFIED", text=vb_text.NOT_VERIFIED_TEXT)
        if outcome == "HANDOFF_PENDING":
            return await self._close_pending(scope)
        if outcome != "CLAIMED":  # INVALID_STATE or anything unexpected: fail closed
            return _unavailable()
        return await self._book_claimed(scope, str(out["op_id"]), str(out["op_ref"]), fields,
                                        command)

    async def _await_in_flight(self, command: dict[str, Any], *, first_now: bool = False) -> Reply:
        """R8 wait (design 5): re-issue the SAME B1 command (its replay branch is write-free and
        authenticated) until the operation is terminal or one real monotonic deadline passes.
        Each poll is bounded by the time left. A failure INSIDE a poll is carried as a value
        and mapped fail-closed (503); only the outer deadline yields PENDING_CONFIRMATION.
        Cancellation propagates (no BaseException is caught). CP6 D1 (`first_now`, after a
        stale L): the first replay read is issued at once, bounded by the same deadline (v1r1 5
        Q1); only the original request worker does this, R never does."""
        deadline = _monotonic_time.monotonic() + IN_FLIGHT_WAIT_SECONDS
        immediate = first_now
        while True:
            remaining = deadline - _monotonic_time.monotonic()
            if remaining <= 0:
                return _pending_confirmation()
            if not immediate:
                await asyncio.sleep(min(IN_FLIGHT_POLL_SECONDS, remaining))
                remaining = deadline - _monotonic_time.monotonic()
                if remaining <= 0:
                    return _pending_confirmation()
            immediate = False
            try:
                polled = await asyncio.wait_for(self._poll(command), timeout=remaining)
            except TimeoutError:  # the outer deadline: inner errors never reach here
                return _pending_confirmation()
            if isinstance(polled, _PollFailure):
                return _refusal(polled.error)
            if polled.get("outcome") == "REPLAY":
                return _stored(str(polled["response_json"]))
            if polled.get("outcome") != "IN_FLIGHT":
                return _unavailable()

    async def _poll(self, command: dict[str, Any]) -> dict[str, Any] | _PollFailure:
        try:
            return await self.gateways.call(_GW_B1, {**command, "now": self._now()})
        except Exception as error:  # noqa: BLE001 - carried as a value (see _await_in_flight)
            return _PollFailure(error)

    async def _close_pending(self, scope: dict[str, Any]) -> Reply:
        """B1 refused a new attempt on a VERIFIED session holding a pending reason (write-free).
        H2 finalizes it; SESSION_CLOSED only once H2 has committed a terminal status (v1r6 A2);
        an H2 failure or a non-terminal result is 503 with no promise (the marker stays)."""
        try:
            h2 = await self.gateways.call(_GW_H2, {
                "clinic_id": scope["clinic_id"], "now": self._now(),
                "session_id": scope["session_id"], "worker_id": self.worker_id, "attempt": 1})
        except Exception:  # noqa: BLE001 - mapped; SW handoff retries
            return _unavailable()
        if h2.get("status") in _SESSION_TERMINAL:
            return _reply(409, "SESSION_CLOSED")
        return _unavailable()

    async def _book_claimed(self, scope: dict[str, Any], op_id: str, op_ref: str,
                            fields: dict[str, str], command: dict[str, Any]) -> Reply:
        """After the B1 claim: L, ONE adapter call with the stored op_ref, normalisation, B2 with
        the in-place retry (design 6), then read-back or attribution (the shared resolver). CP6
        request-only branches (design 3.3, v1r1 5): a stale L -> D1, one bounded R8 replay read
        of the original B1 `command`; a stale B2 -> LR with the in-memory result; exhausted B2
        retries with a definitive CONFLICT / REJECTED -> LR, then 503. No BaseException is
        caught around a pause point."""
        clinic_id = str(scope["clinic_id"])
        normalised: Normalised | None = None
        try:
            await self._pause("after_intent")
            await self._pause("before_lease_check")
            await self._lease(clinic_id, op_id)
            await self._pause("after_lease_check")
            binding = _binding(scope)
            visit = binding.visit(fields["visit_type_id"])
            if visit is None:  # the binding no longer binds the visit type: no adapter call
                return _unavailable()
            try:
                raw = await self.adapter.book(binding, fields["slot_ref"],
                                              str(scope.get("patient_ref") or ""), visit, op_ref)
            except Exception:  # noqa: BLE001 - transport: the outcome is unknown, not a failure
                normalised = Normalised(NormalisedKind.UNKNOWN)
            else:
                normalised = normalise_book(self.adapter.capabilities(), raw)
            await self._pause("after_book_return")
            out = await self._b2(clinic_id, op_id, normalised)
            outcome = out.get("outcome")
            if outcome == "FAILED":
                self._log.emit(VbEvent.OP_FAILED_RECORDED, op_id=op_id)  # F-fail committed
                return _stored(str(out["response_json"]))
            canon = _r10_canonical(scope, fields)
            if outcome == "WRITTEN" and normalised.appointment_ref is not None:
                await self._pause("after_written")
                return (await self._read_back(clinic_id, binding, op_id,
                                              normalised.appointment_ref, canon)).reply
            if outcome == "UNKNOWN":
                decision, candidate = await self._classify(clinic_id, binding, op_id, op_ref,
                                                           canon)
                return (await self._resolve(clinic_id, binding, op_id, canon, decision,
                                            candidate)).reply
            return _unavailable()  # unexpected: fail closed, no promise
        except _StaleLease:
            return await self._await_in_flight(command, first_now=True)  # D1
        except _Stop as stop:
            return stop.reply
        except _StaleB2 as stale:
            return await self._late_receive(scope, op_id, stale.normalised)
        except _B2Exhausted as exhausted:
            if exhausted.normalised.kind in (NormalisedKind.CONFLICT, NormalisedKind.REJECTED):
                await self._late_receive(scope, op_id, exhausted.normalised)  # X19b, then 503
            return _unavailable()

    async def _late_receive(self, scope: dict[str, Any], op_id: str,
                            normalised: Normalised) -> Reply:
        """LR as the origin worker (spec 5.4): the result this worker holds becomes a durable
        late observation. Terminal -> the stored bytes; NON_TERMINAL or an LR failure ->
        PENDING_CONFIRMATION (no promise; a later R or sweep resolves it). CP7a E8 logs which
        (LR returns no observation id, so none is logged)."""
        try:
            out = await self.gateways.call(_GW_LR, {
                "clinic_id": str(scope["clinic_id"]), "session_id": str(scope["session_id"]),
                "op_id": op_id, "worker_id": self.worker_id, "kind": normalised.kind.value,
                "appointment_ref": normalised.appointment_ref, "now": self._now()})
        except Exception:  # noqa: BLE001 - the L-limit: no promise either way
            self._log.emit(VbEvent.LATE_RECEIVED, op_id=op_id, result="LR_FAILED")
            return _pending_confirmation()
        if out.get("terminal") is True and isinstance(out.get("response_json"), str):
            self._log.emit(VbEvent.LATE_RECEIVED, op_id=op_id, result="TERMINAL")
            return _stored(str(out["response_json"]))
        self._log.emit(VbEvent.LATE_RECEIVED, op_id=op_id, result="NON_TERMINAL")
        return _pending_confirmation()

    async def decline(self, auth: Auth, session_id: str) -> Reply:
        return await self.end(auth, session_id, "declined")

    async def handoff(self, auth: Auth, session_id: str, reason: str) -> Reply:
        """H1 then (pause `h1_committed`) H2 (v1r5 5.2). H1 failure: nothing claimed; H2
        failure or a connection loss: TEMPORARILY_UNAVAILABLE, the marker stays for SW."""
        try:
            scope = await self.gateways.call(_GW_H1, {
                "auth": {"token_sha256": auth.token_sha256, "line_id": auth.line_id},
                "now": self._now(), "session_id": session_id, "reason": reason})
        except Exception as error:  # noqa: BLE001
            return _refusal(error)
        if not scope.get("recorded"):
            return self._state_reply(scope)
        return await self._settle(scope)

    async def end(self, auth: Auth, session_id: str, kind: str) -> Reply:
        try:
            scope = await self.gateways.call(_GW_END, {
                "auth": {"token_sha256": auth.token_sha256, "line_id": auth.line_id},
                "now": self._now(), "session_id": session_id, "kind": kind})
        except Exception as error:  # noqa: BLE001
            return _refusal(error)
        if scope.get("pending") and scope.get("active_op_id") is None:
            # E left it to H2 (T49), or a reason H1 committed on a closed session is still
            # without its item: H2 now, never a bare SESSION_ENDED over a pending request
            return await self._settle(scope, after_h1=False)
        if scope.get("recorded") and scope.get("active_op_id") is not None:
            # CP4 (T44 / T51 / T66 HTTP (ii)): E during BOOKING records the request only; the
            # booking's finalizer closes the session (F-fail (ii) / (i), F-ok, F-unres). The
            # caller is ending the call: a goodbye, no outcome claim, no promise.
            return _reply(200, "END_RECORDED", text=vb_text.ENDED_TEXT)
        return self._state_reply(scope)  # closed, nothing pending: SESSION_ENDED or HANDOFF


class RecoveryWorker(_Resolver):
    """R (CP6 design 3.2, v1r1 5 Q4): claims ONE expired non-terminal operation of its clinic and
    resolves it through the shared resolver exactly as the request worker would after its book
    call: WRITTEN -> read-back; INTENT / UNKNOWN -> attribution, pause
    `recovery_after_attribution`, then FOUND -> B2 BOOKED(ref) -> read-back, ABSENT / UNDETERMINED
    -> F-unres. R never calls `book` (R19), never sends LR (it holds no adapter result of its own
    and is not the origin worker) and never issues a replay read: a stale lease, a stale B2 or
    exhausted retries stop it with 0, and a later R resumes."""

    _path = "RECOVERY"

    def __init__(self, gateways: GatewayPort, adapter: SchedulingAdapter, *, worker_id: str,
                 clinic_id: str, clock: Clock, pause: Pause | None = None) -> None:
        self.gateways = gateways
        self.adapter = adapter
        self.worker_id = worker_id
        self.clinic_id = clinic_id  # worker-path gateways are clinic-scoped (vb_commands)
        self.clock = clock
        self.pause = pause
        #: CP7a: bound to the configured worker clinic, never to a claim's clinic (design 2.1)
        self._log = VbLog(_LOG, clinic_id=clinic_id)

    async def recover_once(self) -> int:
        """One claim (null target). 1 only when a finalizer returned its committed terminal
        state; 0 when nothing was eligible or the resolution stopped. CP7a E9: CLAIM_FAILED /
        NONE_ELIGIBLE without an op, else COMMITTED (`done.committed`) or STOPPED."""
        try:
            claim = await self.gateways.call(_GW_R, {
                "clinic_id": self.clinic_id, "now": self._now(), "op_id": None,
                "worker_id": self.worker_id})
        except Exception:  # noqa: BLE001 - nothing claimed (or uncertain): a later R retries
            self._log.emit(VbEvent.RECOVERY_NONE, result="CLAIM_FAILED")
            return 0
        if claim.get("claimed") is not True:
            self._log.emit(VbEvent.RECOVERY_NONE, result="NONE_ELIGIBLE")
            return 0
        clinic_id, op_id = str(claim["clinic_id"]), str(claim["op_id"])
        binding = _binding(claim)
        canon = tuple(str(x) for x in json.loads(str(claim["canonical"])))
        try:
            if claim.get("state") == "WRITTEN" and claim.get("appointment_ref") is not None:
                done = await self._read_back(clinic_id, binding, op_id,
                                             str(claim["appointment_ref"]), canon)
            else:
                decision, candidate = await self._classify(clinic_id, binding, op_id,
                                                           str(claim["op_ref"]), canon)
                await self._pause("recovery_after_attribution")
                done = await self._resolve(clinic_id, binding, op_id, canon, decision, candidate)
        except (_StaleLease, _Stop, _StaleB2, _B2Exhausted):
            self._log.emit(VbEvent.RECOVERY, op_id=op_id, result="STOPPED")
            return 0
        self._log.emit(VbEvent.RECOVERY, op_id=op_id,
                       result="COMMITTED" if done.committed else "STOPPED")
        return 1 if done.committed else 0


def classify_late_evidence(result: object, canon: tuple[str, ...], binding: ClinicBinding,
                           ref: str) -> str:
    """The evidence of ONE `get_appointment(binding, ref)` for a late BOOKED observation (CP6
    design Q3, Codex pins): an exception instance or Unknown -> UNKNOWN; NotFound -> NOT_FOUND;
    an Appointment whose status is not active -> INACTIVE (before any field comparison);
    otherwise R10 with the op canonical, the binding and the observation's ref (returned-ref
    equality included): MATCH -> MATCHED_ACTIVE, MISMATCH or UNBOUND -> MISMATCH. Evidence is
    recorded only; it never gates an item or changes a response."""
    if isinstance(result, NotFound):
        return "NOT_FOUND"
    if not isinstance(result, Appointment):
        return "UNKNOWN"  # Unknown, an exception instance, or anything unexpected
    if result.status != "active":
        return "INACTIVE"
    match = r10_match(result, binding=binding, canonical=canon, appointment_ref=ref)
    return "MATCHED_ACTIVE" if match is R10Match.MATCH else "MISMATCH"


class Sweepers:
    """SW abandon, SW handoff and SW late (v1r5 5.2, 5.5). Every pass is bounded by `_SWEEP_MAX`
    gateway claims (v1r1 4.3, v1r2 4: the finite-pass guarantee)."""

    def __init__(self, gateways: GatewayPort, adapter: SchedulingAdapter, *, worker_id: str,
                 clinic_id: str, clock: Clock, pause: Pause | None = None) -> None:
        self.gateways = gateways
        self.adapter = adapter
        self.worker_id = worker_id
        self.clinic_id = clinic_id  # worker-path gateways are clinic-scoped (vb_commands)
        self.clock = clock
        self.pause = pause
        self._aged_pending = 0  # the gauge: aged_pending of the last LP-claim call
        #: CP7a: bound to the configured worker clinic, never to a claim's clinic (design 2.1)
        self._log = VbLog(_LOG, clinic_id=clinic_id)

    async def _pause(self, name: str) -> None:
        if self.pause is not None:
            await self.pause(name)

    def _pass_end(self, sweep: str, count: int, ended: str) -> None:
        """E11 at the end of every pass: the returned count and how the pass ended (DRAINED:
        nothing more; ERROR: an error ended it; BOUND: `_SWEEP_MAX` calls made)."""
        self._log.emit(VbEvent.SWEEP_PASS, sweep=sweep, count=count, ended=ended)

    async def sweep_abandon(self) -> int:
        """SW abandon with a null target (this clinic only, SKIP LOCKED in the gateway) until
        nothing is eligible, at most `_SWEEP_MAX` calls. Returns the number of sessions whose
        ABANDONED committed. A gateway error ends the pass; the candidate stays eligible."""
        done = 0
        ended = "BOUND"
        for _ in range(_SWEEP_MAX):
            try:
                out = await self.gateways.call(_GW_SWEEP_ABANDON, {
                    "clinic_id": self.clinic_id, "now": _iso(self.clock()), "session_id": None,
                    "worker_id": self.worker_id, "attempt": 1})
            except Exception:  # noqa: BLE001 - rolled back; retried by a later pass
                ended = "ERROR"
                break
            if out.get("abandoned") is not True:
                ended = "DRAINED"
                break
            done += 1
        self._pass_end("ABANDON", done, ended)
        return done

    async def sweep_handoff(self) -> int:
        """SW handoff: null-target calls (this clinic only, FOR UPDATE SKIP LOCKED in the
        gateway), attempt 1 per candidate, until none is eligible. Returns the number of
        candidates whose H2 COMMITTED. A failing candidate ends the pass (its marker stays for
        a later sweep), so a repeatedly failing candidate never loops."""
        done: set[str] = set()
        ended = "BOUND"
        for _ in range(_SWEEP_MAX):
            try:
                out = await self.gateways.call(_GW_SWEEP_HANDOFF, {
                    "clinic_id": self.clinic_id, "now": _iso(self.clock()), "session_id": None,
                    "worker_id": self.worker_id, "attempt": 1})
            except Exception:  # noqa: BLE001 - rolled back; retried by a later pass
                ended = "ERROR"
                break
            sid = out.get("session_id")
            if not out.get("processed") or sid is None or sid in done:
                ended = "DRAINED"
                break
            done.add(str(sid))
        self._pass_end("HANDOFF", len(done), ended)
        return len(done)

    async def sweep_late(self) -> int:
        """SW late (base 3.4, v1r1 4.3, D2): at most `_SWEEP_MAX` LP-claims (null target) per
        pass, each followed by the evidence (BOOKED: late lease check, then ONE get_appointment;
        other kinds: NOT_RUN) and exactly ONE LP-finish with attempt 1. P0003 at the lease check
        (no read) or at finish, and an item fault at finish, skip that observation and the pass
        continues: it stays PENDING with the attempts its claim set and becomes eligible after
        lease + backoff. A claim error, or any other lease-check / finish error, ends the pass.
        There is no seen-id policy (v1r2 4). Returns the number of observations whose PROCESSED
        committed. CP7a: E10 per claimed observation (its evidence stays NOT_RUN until
        computed), E11 at the end of the pass, E12 once per pass while the gauge is > 0."""
        done = 0
        ended = "BOUND"
        for _ in range(_SWEEP_MAX):
            try:
                claim = await self.gateways.call(_GW_LATE_CLAIM, {
                    "clinic_id": self.clinic_id, "now": _iso(self.clock()), "obs_id": None,
                    "worker_id": self.worker_id})
            except Exception:  # noqa: BLE001 - rolled back; a later pass retries
                ended = "ERROR"  # nothing claimed: no observation id, no E10
                break
            aged = claim.get("aged_pending")
            if isinstance(aged, int) and not isinstance(aged, bool):
                self._aged_pending = aged
            if claim.get("claimed") is not True:
                ended = "DRAINED"
                break
            obs_id = str(claim["obs_id"])
            await self._pause("late_between_claim_and_finish")
            evidence = "NOT_RUN"
            if claim.get("kind") == "BOOKED":
                try:
                    await self.gateways.call(_GW_LATE_LEASE, {
                        "clinic_id": self.clinic_id, "now": _iso(self.clock()),
                        "obs_id": obs_id, "worker_id": self.worker_id})
                except Exception as error:  # noqa: BLE001
                    if _is_stale(error):
                        self._late_finish(obs_id, evidence, "LEASE_STALE")
                        continue  # another worker owns it now: no read, next claim
                    self._late_finish(obs_id, evidence, "ERROR_END")
                    ended = "ERROR"
                    break
                evidence = await self._evidence(claim)
            await self._pause("late_before_finish")
            try:
                await self.gateways.call(_GW_LATE_FINISH, {
                    "clinic_id": self.clinic_id, "now": _iso(self.clock()), "obs_id": obs_id,
                    "worker_id": self.worker_id, "attempt": 1, "evidence": evidence})
            except Exception as error:  # noqa: BLE001
                if _is_stale(error):
                    self._late_finish(obs_id, evidence, "FINISH_STALE")
                    continue  # rolled back; eligible again after lease + backoff
                if _is_item_fault(error):
                    self._late_finish(obs_id, evidence, "ITEM_FAULT")
                    continue  # rolled back; eligible again after lease + backoff
                self._late_finish(obs_id, evidence, "ERROR_END")
                ended = "ERROR"
                break
            self._late_finish(obs_id, evidence, "PROCESSED")
            done += 1
        self._pass_end("LATE", done, ended)
        if self._aged_pending > 0:
            self._log.emit(VbEvent.LATE_PENDING_AGED, count=self._aged_pending)
        return done

    def _late_finish(self, obs_id: str, evidence: str, result: str) -> None:
        self._log.emit(VbEvent.LATE_FINISH, obs_id=obs_id, evidence=evidence, result=result)

    async def _evidence(self, claim: dict[str, Any]) -> str:
        binding = _binding({"clinic_id": self.clinic_id, "binding": claim["binding"]})
        canon = tuple(str(x) for x in json.loads(str(claim["canonical"])))
        ref = str(claim["appointment_ref"])
        result: object
        try:
            result = await self.adapter.get_appointment(binding, ref)
        except Exception as error:  # noqa: BLE001 - a transport failure is UNKNOWN evidence
            result = error
        return classify_late_evidence(result, canon, binding, ref)

    async def health_metrics(self) -> dict[str, int]:
        """Operational gauges as of the last `sweep_late`; includes LATE_PENDING_AGED_METRIC
        (Codex CP0 F7): the `aged_pending` of the last LP-claim call (v1r1 4.3)."""
        return {LATE_PENDING_AGED_METRIC: self._aged_pending}
