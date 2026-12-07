"""Voice booking V1 (VB1): booking logic. SYNTHETIC ONLY. CP0 SKELETON.

Governing: consolidated package v1r5 (sections 3 to 5) plus the v1r6 delta; Codex ALIGN for
CP0 (relay 20261206T044448Z). At CP0 every behaviour raises `NotImplementedError('VB1
skeleton')`; the names, types and enumerations below are the contract the frozen tests bind to.

Depends only on `vb_contract` (R16, T31): no `haloflow.synthetic` or vendor import.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any, Final, Protocol

from haloflow.m05.vb_contract import BookRaw, Capabilities, SchedulingAdapter

__all__ = [
    "CANONICAL_VERSION", "RESPONSE_VERSION", "Attribution", "CorrClass", "Disposition",
    "LateDecision", "ListClass", "Normalised", "NormalisedKind", "ObsKind", "OpTerminal",
    "SlotClass", "UnreachableLateInput", "canonical_bytes", "canonical_digest",
    "classify_attribution", "late_rule", "normalise_book",
    "Auth", "GatewayPort", "Reply", "VoiceBookingService", "RecoveryWorker", "Sweepers",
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
    """Map a raw book outcome by the declared conflict signal (distinct or generic)."""
    raise NotImplementedError(SKELETON)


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


def outcome_metric(statuses: Iterable[str]) -> OutcomeMetric:
    raise NotImplementedError(SKELETON)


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
    """Delay before late-observation attempt `attempt` (1-based); 0 for attempts 1 to 3."""
    raise NotImplementedError(SKELETON)


# --- local time (T14, Codex CP0 F2) ------------------------------------------------------------


def nonexistent_local(day: str, hhmm: str, tz: str) -> bool:
    """True when wall time `hhmm` on ISO `day` does not exist in `tz` (a spring-forward gap)."""
    raise NotImplementedError(SKELETON)


def in_open_hours(instant: datetime, open_from: str, open_to: str, tz: str) -> bool:
    """True when aware `instant`, read as local wall time in `tz`, lies in [open_from, open_to)."""
    raise NotImplementedError(SKELETON)


class VoiceBookingService:
    """The request orchestrator: several gateway calls per request, adapter calls between."""

    def __init__(self, gateways: GatewayPort, adapter: SchedulingAdapter, *, worker_id: str,
                 clock: Clock, pause: Pause | None = None) -> None:
        self.gateways = gateways
        self.adapter = adapter
        self.worker_id = worker_id
        self.clock = clock
        self.pause = pause

    async def open_session(self, auth: Auth, provider_call_id: str,
                           body_clinic_id: str | None = None) -> Reply:
        raise NotImplementedError(SKELETON)

    async def identify(self, auth: Auth, session_id: str, phone: str) -> Reply:
        raise NotImplementedError(SKELETON)

    async def verify(self, auth: Auth, session_id: str, verifier_input: dict[str, Any]) -> Reply:
        raise NotImplementedError(SKELETON)

    async def offers(self, auth: Auth, session_id: str, visit_type_id: str,
                     window_days: int = 14) -> Reply:
        raise NotImplementedError(SKELETON)

    async def book(self, auth: Auth, session_id: str, client_op_id: str, offer_handle: str,
                   fields: dict[str, str]) -> Reply:
        raise NotImplementedError(SKELETON)

    async def decline(self, auth: Auth, session_id: str) -> Reply:
        raise NotImplementedError(SKELETON)

    async def handoff(self, auth: Auth, session_id: str, reason: str) -> Reply:
        raise NotImplementedError(SKELETON)

    async def end(self, auth: Auth, session_id: str, kind: str) -> Reply:
        raise NotImplementedError(SKELETON)


class RecoveryWorker:
    """R: claims expired non-terminal operations; never calls `book` (R19)."""

    def __init__(self, gateways: GatewayPort, adapter: SchedulingAdapter, *, worker_id: str,
                 clinic_id: str, clock: Clock, pause: Pause | None = None) -> None:
        self.gateways = gateways
        self.adapter = adapter
        self.worker_id = worker_id
        self.clinic_id = clinic_id  # worker-path gateways are clinic-scoped (vb_commands)
        self.clock = clock
        self.pause = pause

    async def recover_once(self) -> int:
        raise NotImplementedError(SKELETON)


class Sweepers:
    """SW abandon, SW handoff and SW late (v1r5 5.2, 5.5)."""

    def __init__(self, gateways: GatewayPort, adapter: SchedulingAdapter, *, worker_id: str,
                 clinic_id: str, clock: Clock, pause: Pause | None = None) -> None:
        self.gateways = gateways
        self.adapter = adapter
        self.worker_id = worker_id
        self.clinic_id = clinic_id  # worker-path gateways are clinic-scoped (vb_commands)
        self.clock = clock
        self.pause = pause

    async def sweep_abandon(self) -> int:
        raise NotImplementedError(SKELETON)

    async def sweep_handoff(self) -> int:
        raise NotImplementedError(SKELETON)

    async def sweep_late(self) -> int:
        raise NotImplementedError(SKELETON)

    async def health_metrics(self) -> dict[str, int]:
        """Operational gauges as of the last `sweep_late`; includes LATE_PENDING_AGED_METRIC
        (Codex CP0 F7), taken from LP-claim's `aged_pending` result (vb_commands)."""
        raise NotImplementedError(SKELETON)
