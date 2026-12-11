"""VB1 CP7a pure units (no database): U-M1..U-M3, U-L0..U-L7, U-P1. SYNTHETIC ONLY.

Governing: claude_vb1-cp7a-design-v1r2-2026-12-11.md (ALIGNED by Codex) sections 2 (F1 log
contract: one emitter, closed values, field-specific fallback, bound clinic) and 5.3 rows
U-M1..U-M3, U-L0..U-L7, U-P1; probes 5.4; baseline classes 5.5; the lead's API contract
cp7a_test_api_contract.md (VbEvent, VbLog, error_class_of, sqlstate_of, KNOWN_SQLSTATES,
outcome_metric).

Independence: the event schema table, closed sets, fallbacks and rendering below are hard-coded
here from the contract, not read from the implementation. Every NEW production name is resolved
lazily inside `_production()` (called from inside each row), so the module collects at the basis
016b1d4 and each production row fails as an absent helper (AttributeError) or, for the metric,
the skeleton (NotImplementedError) - never as a collection error.

Fixture-driven assertion controls (v1r5 9.4, Codex freeze pins): each row is a `_check_*(impl)`
helper taking the implementation as a parameter. The production row runs it on `_production()`;
the matching `test_vb1_cp7_control_*` runs the SAME helper on a test-side reference that follows
the contract (it must pass) and on deliberately defective references (each must be rejected with
a specific AssertionError text). The references are test code, never product code.

Record checks: every LogRecord is checked for `args == ()`, `exc_info is None`, `exc_text is
None`, `stack_info is None`, and every attribute (`r.__dict__`, as the T26 `_record_text`) is
scanned for the forbidden sentinels.
"""

from __future__ import annotations

import base64
import enum
import functools
import hashlib
import json
import logging
import re
import uuid
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, NoReturn

import pytest

from haloflow.m05 import vb_booking as vb
from haloflow.m05.vb_commands import AUTH_REFUSALS

# --- the contract, hard-coded test-side (design 2.2-2.4, API contract table) ---------------------

_BOOKING_LOGGER: Final = "haloflow.m05.vb_booking"
_CAPTURE_LOGGER: Final = "tests.m05.vb1_cp7.capture"

_EVENT_VALUES: Final[dict[str, str]] = {
    "INGRESS_REJECTED": "ingress_rejected", "REQUEST_REFUSED": "request_refused",
    "OP_FINALIZED": "op_finalized", "OP_FAILED_RECORDED": "op_failed_recorded",
    "OP_NOT_COMMITTED": "op_not_committed", "READBACK": "readback",
    "ATTRIBUTION": "attribution", "LATE_RECEIVED": "late_received", "RECOVERY": "recovery",
    "RECOVERY_NONE": "recovery_none", "LATE_FINISH": "late_finish",
    "SWEEP_PASS": "sweep_pass", "LATE_PENDING_AGED": "late_pending_aged",
}

#: slot kinds: "code" (closed set in _SETS), "sqlstate", "uuid", "int"
_SCHEMA: Final[dict[str, tuple[bool, tuple[tuple[str, str], ...]]]] = {
    "INGRESS_REJECTED": (False, (("reason", "code"),)),
    "REQUEST_REFUSED": (False, (("reply", "code"), ("sqlstate", "sqlstate"),
                                ("error_class", "code"))),
    "OP_FINALIZED": (False, (("op_id", "uuid"), ("gateway", "code"), ("path", "code"))),
    "OP_FAILED_RECORDED": (False, (("op_id", "uuid"),)),
    "OP_NOT_COMMITTED": (False, (("op_id", "uuid"), ("reason", "code"), ("path", "code"))),
    "READBACK": (False, (("op_id", "uuid"), ("result", "code"))),
    "ATTRIBUTION": (False, (("op_id", "uuid"), ("decision", "code"))),
    "LATE_RECEIVED": (False, (("op_id", "uuid"), ("result", "code"))),
    "RECOVERY": (True, (("op_id", "uuid"), ("result", "code"))),
    "RECOVERY_NONE": (True, (("result", "code"),)),
    "LATE_FINISH": (False, (("obs_id", "uuid"), ("evidence", "code"), ("result", "code"))),
    "SWEEP_PASS": (True, (("sweep", "code"), ("count", "int"), ("ended", "code"))),
    "LATE_PENDING_AGED": (True, (("count", "int"),)),
}

_PATH: Final = frozenset({"REQUEST", "RECOVERY"})
_REPLY_KINDS: Final = frozenset({"UNAUTHENTICATED", "UNKNOWN_LINE", "LINE_NOT_PERMITTED",
                                 "CLINIC_MISMATCH", "SESSION_NOT_FOUND",
                                 "TEMPORARILY_UNAVAILABLE"})
_ERROR_CLASSES: Final = frozenset({"GATEWAY", "TIMEOUT", "CONNECTION", "OTHER"})
_SETS: Final[dict[tuple[str, str], frozenset[str]]] = {
    ("INGRESS_REJECTED", "reason"): frozenset({"ROUTE_UNKNOWN", "BODY_TOO_LARGE", "BAD_REQUEST",
                                               "SERVICE_ERROR"}),
    ("REQUEST_REFUSED", "reply"): _REPLY_KINDS,
    ("REQUEST_REFUSED", "error_class"): _ERROR_CLASSES,
    ("OP_FINALIZED", "gateway"): frozenset({"FINALIZE_OK", "FINALIZE_UNRESOLVED"}),
    ("OP_FINALIZED", "path"): _PATH,
    ("OP_NOT_COMMITTED", "reason"): frozenset({"LEASE_STALE", "LEASE_FAILED", "B2_STALE",
                                               "B2_EXHAUSTED", "FINALIZE_STALE",
                                               "FINALIZE_EXHAUSTED"}),
    ("OP_NOT_COMMITTED", "path"): _PATH,
    ("READBACK", "result"): frozenset({"MATCH", "MISMATCH", "UNBOUND", "NOT_APPOINTMENT"}),
    ("ATTRIBUTION", "decision"): frozenset({"FOUND", "ABSENT", "UNDETERMINED"}),
    ("LATE_RECEIVED", "result"): frozenset({"TERMINAL", "NON_TERMINAL", "LR_FAILED"}),
    ("RECOVERY", "result"): frozenset({"COMMITTED", "STOPPED"}),
    ("RECOVERY_NONE", "result"): frozenset({"NONE_ELIGIBLE", "CLAIM_FAILED"}),
    ("LATE_FINISH", "evidence"): frozenset({"MATCHED_ACTIVE", "MISMATCH", "INACTIVE",
                                            "NOT_FOUND", "UNKNOWN", "NOT_RUN"}),
    ("LATE_FINISH", "result"): frozenset({"PROCESSED", "LEASE_STALE", "FINISH_STALE",
                                          "ITEM_FAULT", "ERROR_END"}),
    ("SWEEP_PASS", "sweep"): frozenset({"ABANDON", "HANDOFF", "LATE"}),
    ("SWEEP_PASS", "ended"): frozenset({"DRAINED", "ERROR", "BOUND"}),
}
#: AUTH_REFUSALS SQLSTATEs (all P0002) + P0001 (item fault) + P0003 (stale), design 2.2
_KNOWN_SQLSTATES: Final = frozenset({"P0001", "P0002", "P0003"})
_INT_MAX: Final = 1_000_000

_U1: Final = uuid.UUID("3f2b8c1e-6d4a-4f7b-9c2e-1a5b7d9e0c3f")
_U2: Final = uuid.UUID("7a0d5e93-2c4b-4e1f-8b6a-0f9e3d2c1b5a")
_CLINIC: Final = "clinic-a"

# --- forbidden sentinels (design 5.3 U-L1); synthetic values only ------------------------------

_HANDLE: Final = base64.urlsafe_b64encode(
    hashlib.sha256(b"vb1-cp7-synthetic-offer-handle").digest()).rstrip(b"=").decode()
_CREDENTIAL: Final = "vb1SynCredZqx7Q2-cp7_0001"
_SENTINELS: Final[dict[str, str]] = {
    "name": "SyntheticSentinelZqx",
    "phone": "15550100777",
    "dob": "19660606",
    "patient_ref": "PREF_SENTINEL_7Q2",
    "op_ref": "9f1c3a7e5b2d4c6e8a0f1b3d5c7e9a2b",
    "handle": _HANDLE,
    "handle_sha256": hashlib.sha256(_HANDLE.encode()).hexdigest(),
    "credential": _CREDENTIAL,
    "credential_sha256": hashlib.sha256(_CREDENTIAL.encode()).hexdigest(),
    "appointment_ref": "APPT-syn-clinic-a-0001",
    "sqlstate_like": "P1555",
}


# --- capture, scan, hygiene --------------------------------------------------------------------


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@contextmanager
def _capturing(name: str) -> Iterator[_Capture]:
    """Attach a capturing handler at DEBUG to the named logger; restore afterwards."""
    logger = logging.getLogger(name)
    handler, old = _Capture(), logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    try:
        yield handler
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old)


def _record_text(records: Iterable[logging.LogRecord]) -> str:
    """Everything a handler could emit: message, args, and every record attribute (T26)."""
    return "\n".join(f"{r.getMessage()} {r.args!r} {r.__dict__!r}" for r in records)


def _assert_absent(text: str, extra: dict[str, str] | None = None) -> None:
    forbidden = {**_SENTINELS, **(extra or {})}
    leaked = sorted(name for name, value in forbidden.items() if value and value in text)
    assert not leaked, f"forbidden values in record attributes: {leaked}"


def _hygiene(r: logging.LogRecord) -> None:
    assert (r.args, r.exc_info, r.exc_text, r.stack_info) == ((), None, None, None), \
        "record hygiene: exc_info is None and args == () (exc_text, stack_info None) violated"


def _render(event: str, clinic: str, values: dict[str, object]) -> str:
    """The expected message: `vb <value>`, clinic first when the schema has it, then fields."""
    has_clinic, schema = _SCHEMA[event]
    head = f"vb {_EVENT_VALUES[event]}" + (f" clinic={clinic}" if has_clinic else "")
    return head + "".join(f" {name}={values[name]}" for name, _kind in schema)


def _default(event: str, field: str, kind: str) -> object:
    if kind == "code":
        return sorted(_SETS[(event, field)])[0]
    if kind == "sqlstate":
        return "P0003"
    if kind == "uuid":
        return str(_U1)
    return 3


def _defaults(event: str) -> dict[str, object]:
    return {name: _default(event, name, kind) for name, kind in _SCHEMA[event][1]}


def _expect_raises(exc: type[BaseException], fn: Callable[[], object], what: str) -> None:
    """Like pytest.raises but reports through AssertionError (so a control can match it).
    NotImplementedError (the skeleton) propagates unchanged so the baseline class stays honest."""
    try:
        fn()
    except exc:
        return
    except NotImplementedError:
        raise
    except Exception as other:  # noqa: BLE001 - reported as a wrong exception type
        raise AssertionError(f"{what} raised {type(other).__name__}, "
                             f"not {exc.__name__}") from None
    raise AssertionError(f"{what} did not raise {exc.__name__}")


# --- the implementation under check ------------------------------------------------------------


@dataclass(frozen=True)
class _Impl:
    label: str
    vblog: Callable[..., Any]
    vbevent: Any
    error_class_of: Callable[[BaseException], str]
    sqlstate_of: Callable[[BaseException], str]
    known_sqlstates: frozenset[str]
    refusal: Callable[[Exception], Any]


def _production() -> _Impl:
    """Resolves the NEW CP7a names lazily: absent at the basis -> AttributeError."""
    vbm: Any = vb
    return _Impl("production", vbm.VbLog, vbm.VbEvent, vbm.error_class_of, vbm.sqlstate_of,
                 vbm.KNOWN_SQLSTATES, vb._refusal)


def _emit(impl: _Impl, cap: _Capture, clinic: object, event: str,
          fields: dict[str, object]) -> logging.LogRecord:
    cap.records.clear()
    log = impl.vblog(logging.getLogger(_CAPTURE_LOGGER), clinic_id=clinic)
    log.emit(impl.vbevent[event], **fields)
    assert len(cap.records) == 1, f"{event}: exactly one record per emit, got {len(cap.records)}"
    rec = cap.records[0]
    _hygiene(rec)
    return rec


# --- test-side REFERENCE implementation (follows the contract) and its defective variants -------


class _RefEvent(enum.Enum):
    INGRESS_REJECTED = "ingress_rejected"
    REQUEST_REFUSED = "request_refused"
    OP_FINALIZED = "op_finalized"
    OP_FAILED_RECORDED = "op_failed_recorded"
    OP_NOT_COMMITTED = "op_not_committed"
    READBACK = "readback"
    ATTRIBUTION = "attribution"
    LATE_RECEIVED = "late_received"
    RECOVERY = "recovery"
    RECOVERY_NONE = "recovery_none"
    LATE_FINISH = "late_finish"
    SWEEP_PASS = "sweep_pass"
    LATE_PENDING_AGED = "late_pending_aged"


class _RefVbLog:
    """TEST-SIDE REFERENCE emitter (not product code). `flaw` selects a deliberate defect:
    code_open, sqlstate_open, raw_render, leak_extra, uuid_parse, bool_count, ignore_unknown,
    clinic_override, unbound_first_field, exc_info, str_coerce (str() of every string-slot value
    and of the bound clinic before validation), member_first (closed-set membership tested
    before the type check)."""

    def __init__(self, logger: logging.Logger, *, clinic_id: object,
                 flaw: str | None = None) -> None:
        self._logger, self._flaw = logger, flaw
        self._unbound = clinic_id is None
        if flaw == "str_coerce" and clinic_id is not None:
            clinic_id = str(clinic_id)
        ok = type(clinic_id) is str and 1 <= len(clinic_id) <= 64
        self._clinic = clinic_id if ok else "INVALID"

    def _value(self, event: str, field: str, kind: str, v: object) -> tuple[str, bool]:
        """(rendered, valid). Never formats an invalid input."""
        flaw = self._flaw
        if flaw == "str_coerce" and kind != "int":
            v = str(v)
        if kind == "sqlstate":
            if flaw == "member_first":
                if v in _KNOWN_SQLSTATES and type(v) is str:
                    return v, True
                return "OTHER", False
            if type(v) is str and (v in _KNOWN_SQLSTATES
                                   or (flaw == "sqlstate_open" and len(v) == 5)):
                return v, True
            return "OTHER", False
        if kind == "code":
            if flaw == "member_first":
                if v in _SETS[(event, field)] and type(v) is str:
                    return v, True
                return "INVALID", False
            if type(v) is str and (v in _SETS[(event, field)]
                                   or (flaw == "code_open" and re.fullmatch("[A-Z0-9_]+", v))):
                return v, True
            return "INVALID", False
        if kind == "uuid":
            if type(v) is str:
                try:
                    canonical = str(uuid.UUID(v)) == v
                except ValueError:
                    canonical = False
                if canonical or (flaw == "uuid_parse" and _parses(v)):
                    return v, True
            return "INVALID", False
        good_type = (isinstance(v, int) if flaw == "bool_count" else type(v) is int)
        if good_type and isinstance(v, int) and 0 <= v <= _INT_MAX:
            return str(v), True
        return "INVALID", False

    def emit(self, event: object, **fields: object) -> None:
        if not isinstance(event, _RefEvent):
            raise TypeError("not a VbEvent")
        has_clinic, schema = _SCHEMA[event.name]
        names = {n for n, _k in schema}
        allowed = names | ({"clinic"} if self._flaw == "clinic_override" else set())
        if set(fields) - allowed and self._flaw != "ignore_unknown":
            raise TypeError("unknown field")
        if names - set(fields):
            raise TypeError("missing field")
        parts: list[tuple[str, str]] = []
        raw: dict[str, object] = {}
        for name, kind in schema:
            shown, valid = self._value(event.name, name, kind, fields[name])
            if not valid:
                raw[f"vb_raw_{name}"] = fields[name]
                if self._flaw == "raw_render" and type(fields[name]) is str:
                    shown = str(fields[name])
            parts.append((name, shown))
        if has_clinic:
            clinic = str(self._clinic)
            if self._flaw == "clinic_override" and type(fields.get("clinic")) is str:
                clinic = str(fields["clinic"])
            if self._flaw == "unbound_first_field" and self._unbound:
                clinic = parts[0][1]
            parts.insert(0, ("clinic", clinic))
        rendered = f"vb {event.value}" + "".join(f" {k}={v}" for k, v in parts)
        if self._flaw == "exc_info":
            self._logger.log(logging.INFO, rendered, exc_info=True)
        elif self._flaw == "leak_extra":
            self._logger.log(logging.INFO, rendered, extra=raw)
        else:  # the contract: no args, no extra, exc_info absent
            self._logger.log(logging.INFO, rendered)


def _parses(v: str) -> bool:
    try:
        uuid.UUID(v)
    except ValueError:
        return False
    return True


def _ref_error_class_of(e: BaseException, flaw: str | None = None) -> str:
    if isinstance(getattr(e, "sqlstate", None), str):
        return "GATEWAY"
    if flaw == "class_name":
        return type(e).__name__.upper()
    if isinstance(e, TimeoutError):
        return "TIMEOUT"
    if isinstance(e, ConnectionError | OSError):
        return "CONNECTION"
    return "OTHER"


def _ref_sqlstate_of(e: BaseException, flaw: str | None = None) -> str:
    s = getattr(e, "sqlstate", None)
    if type(s) is str and (s in _KNOWN_SQLSTATES or flaw == "sqlstate_any"):
        return s
    return "OTHER"


@dataclass(frozen=True)
class _RefReply:
    """TEST-SIDE reference reply (status and kind only; the body is not under check here)."""

    status: int
    kind: str


#: test-side copy of the frozen AUTH_REFUSALS mapping (agreement asserted in the l5 control)
_REF_REFUSALS: Final[dict[tuple[str, str], tuple[int, str]]] = {
    ("P0002", "VB_UNAUTHENTICATED"): (401, "UNAUTHENTICATED"),
    ("P0002", "VB_UNKNOWN_LINE"): (401, "UNKNOWN_LINE"),
    ("P0002", "VB_LINE_NOT_PERMITTED"): (403, "LINE_NOT_PERMITTED"),
    ("P0002", "VB_CLINIC_MISMATCH"): (403, "CLINIC_MISMATCH"),
    ("P0002", "VB_NOT_FOUND"): (404, "SESSION_NOT_FOUND"),
}


def _ref_reply(error: Exception) -> _RefReply:
    """The refusal reply mapping, entirely test-side (R1 of the CP7a RED review): no production
    function is called, so the reference control is isolated from production logging."""
    s, m = getattr(error, "sqlstate", None), getattr(error, "message", None)
    if type(s) is str and type(m) is str and (s, m) in _REF_REFUSALS:
        return _RefReply(*_REF_REFUSALS[(s, m)])
    return _RefReply(503, "TEMPORARILY_UNAVAILABLE")


def _reference(flaw: str | None = None) -> _Impl:
    """The test-side reference (flaw None) or one defective variant of it."""
    def refusal(error: Exception) -> Any:
        reply = _ref_reply(error)
        logger = logging.getLogger(_BOOKING_LOGGER)
        if flaw == "error_arg":
            logger.info("vb request_refused %s", error)
            return reply
        _RefVbLog(logger, clinic_id=None, flaw=flaw).emit(
            _RefEvent.REQUEST_REFUSED, reply=reply.kind,
            sqlstate=_ref_sqlstate_of(error, flaw), error_class=_ref_error_class_of(error, flaw))
        return reply

    return _Impl(f"reference[{flaw}]", functools.partial(_RefVbLog, flaw=flaw), _RefEvent,
                 functools.partial(_ref_error_class_of, flaw=flaw),
                 functools.partial(_ref_sqlstate_of, flaw=flaw), _KNOWN_SQLSTATES, refusal)


# === U-M1..U-M3: the outcome metric (R12) ========================================================

_TERMINAL: Final = ("BOOKED_VERIFIED", "PENDING_STAFF", "DECLINED", "REFUSED", "ABANDONED")
_NON_TERMINAL: Final = ("OPEN", "VERIFIED", "BOOKING")
_M2_INPUT: Final = ("REFUSED", "REFUSED", "OPEN")
#: the T29 inputs (copied from test_vb1_units.py, which is not edited)
_T29_INPUT: Final = ("OPEN", "VERIFIED", "BOOKING", "BOOKED_VERIFIED", "BOOKED_VERIFIED",
                     "PENDING_STAFF", "DECLINED", "ABANDONED", "VERIFIED")
Metric = Callable[[Any], vb.OutcomeMetric]


def _check_m1(metric: Metric) -> None:
    for bad in (("BOOKED",), ("OPEN", "booked_verified"), ("",)):
        _expect_raises(ValueError, functools.partial(metric, bad), f"unknown status {bad!r}")
    for bad_obj in ((3,), (None,), (b"OPEN",), ("OPEN", 3)):
        _expect_raises(ValueError, functools.partial(metric, bad_obj),
                       f"non-str status {bad_obj!r}")


def _check_m2(metric: Metric) -> None:
    got = metric(_M2_INPUT)
    want = ({"BOOKED_VERIFIED": 0, "PENDING_STAFF": 0, "DECLINED": 0, "REFUSED": 2,
             "ABANDONED": 0}, 1)
    assert (got.terminal, got.open) == want, \
        f"REFUSED counted: expected terminal/open {want}, got {(got.terminal, got.open)}"


def _check_m3(metric: Metric) -> None:
    assert tuple(vb.TERMINAL_OUTCOMES) == _TERMINAL
    for statuses in (_M2_INPUT, _T29_INPUT, ()):
        got = metric(statuses)
        assert tuple(got.terminal) == _TERMINAL, \
            f"terminal key order/completeness for {statuses!r}: {tuple(got.terminal)}"


def test_vb1_cp7_um1_unknown_and_non_str_raise() -> None:
    """U-M1: an unknown status string and a non-str element raise ValueError."""
    _check_m1(vb.outcome_metric)


def test_vb1_cp7_um2_refused_counted() -> None:
    """U-M2: ("REFUSED", "REFUSED", "OPEN") -> REFUSED 2, other outcomes 0, open 1."""
    _check_m2(vb.outcome_metric)


def test_vb1_cp7_um3_terminal_key_order() -> None:
    """U-M3: terminal key order and completeness == TERMINAL_OUTCOMES (U-M2 and T29 inputs)."""
    _check_m3(vb.outcome_metric)


def _ref_metric(statuses: Any, flaw: str | None = None) -> vb.OutcomeMetric:
    keys = sorted(_TERMINAL) if flaw == "sorted_keys" else list(_TERMINAL)
    if flaw == "drop_refused":
        keys.remove("REFUSED")
    terminal, open_ = dict.fromkeys(keys, 0), 0
    for s in statuses:
        if type(s) is not str:
            raise ValueError("non-str status")
        if s in terminal:
            terminal[s] += 1
        elif s in _NON_TERMINAL or flaw == "unknown_open":
            open_ += 1
        elif s == "REFUSED" and flaw == "drop_refused":
            continue
        else:
            raise ValueError("unknown status")
    return vb.OutcomeMetric(terminal, open_)


def test_vb1_cp7_control_metric() -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the test-side reference
    _ref_metric, not production. The reference passes U-M1..U-M3; METRIC-unknown-open,
    METRIC-drop-refused and a sorted-keys variant are rejected."""
    for check in (_check_m1, _check_m2, _check_m3):
        check(_ref_metric)
    with pytest.raises(AssertionError, match=r"unknown status \('BOOKED',\) did not raise"):
        _check_m1(functools.partial(_ref_metric, flaw="unknown_open"))
    with pytest.raises(AssertionError, match="REFUSED counted"):
        _check_m2(functools.partial(_ref_metric, flaw="drop_refused"))
    with pytest.raises(AssertionError, match="terminal key order"):
        _check_m3(functools.partial(_ref_metric, flaw="drop_refused"))
    with pytest.raises(AssertionError, match="terminal key order"):
        _check_m3(functools.partial(_ref_metric, flaw="sorted_keys"))


# === U-L0: positive controls (every event, every valid value, schema order) =====================


def _check_l0(impl: _Impl) -> None:
    got_events = {m.name: m.value for m in impl.vbevent}
    assert got_events == _EVENT_VALUES, f"VbEvent members/values: {got_events}"
    with _capturing(_CAPTURE_LOGGER) as cap:
        for event, (_has_clinic, schema) in _SCHEMA.items():
            base = _defaults(event)
            rec = _emit(impl, cap, _CLINIC, event, base)
            assert rec.getMessage() == _render(event, _CLINIC, base), \
                f"{event}: valid values rendered in schema order expected"
            for field, kind in schema:
                if kind == "code":
                    values: list[object] = list(sorted(_SETS[(event, field)]))
                elif kind == "sqlstate":
                    values = list(sorted(_KNOWN_SQLSTATES))
                elif kind == "uuid":
                    values = [str(_U1), str(_U2)]
                else:
                    values = [0, 1, _INT_MAX]
                for v in values:
                    fields = {**base, field: v}
                    rec = _emit(impl, cap, _CLINIC, event, fields)
                    assert rec.getMessage() == _render(event, _CLINIC, fields), \
                        f"{event}.{field}: valid value {v!r} rendered as given expected"
                    _assert_absent(_record_text([rec]))


def test_vb1_cp7_ul0_valid_values_render_in_schema_order() -> None:
    """U-L0: every event with valid values renders exactly them, in schema order, one record per
    call; clinic events render the bound clinic first."""
    _check_l0(_production())


def test_vb1_cp7_control_l0() -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the test-side reference _RefVbLog,
    not production. The reference passes U-L0; a variant that passes exc_info and one that
    emits no record are rejected. The hard-coded reply-kind and SQLSTATE sets agree with the
    frozen AUTH_REFUSALS (design 2.2, 2.4)."""
    assert {kind for _status, kind in AUTH_REFUSALS.values()} | {
        "TEMPORARILY_UNAVAILABLE"} == _REPLY_KINDS
    assert {state for state, _msg in AUTH_REFUSALS} | {"P0001", "P0003"} == _KNOWN_SQLSTATES
    _check_l0(_reference())
    with pytest.raises(AssertionError, match=r"exc_info is None and args == \(\)"):
        _check_l0(_reference("exc_info"))

    class _NoRecord(_RefVbLog):
        def emit(self, event: object, **fields: object) -> None:
            return None

    broken = _Impl("no-record", _NoRecord, _RefEvent, _ref_error_class_of, _ref_sqlstate_of,
                   _KNOWN_SQLSTATES, _reference().refusal)
    with pytest.raises(AssertionError, match="exactly one record per emit, got 0"):
        _check_l0(broken)


# === U-L1: value matrix with the field-specific fallback =========================================

_STRING_SLOTS: Final = [(event, field, kind) for event, (_c, schema) in _SCHEMA.items()
                        for field, kind in schema if kind != "int"]
_L1_CASES: Final = [(event, field, sname) for event, field, _k in _STRING_SLOTS
                    for sname in _SENTINELS]


def _check_l1(impl: _Impl, event: str, field: str, sname: str) -> None:
    kind = dict(_SCHEMA[event][1])[field]
    fields = {**_defaults(event), field: _SENTINELS[sname]}
    with _capturing(_CAPTURE_LOGGER) as cap:
        rec = _emit(impl, cap, _CLINIC, event, fields)
    fallback = "OTHER" if kind == "sqlstate" else "INVALID"
    label = "sqlstate slot" if kind == "sqlstate" else "slot"
    assert rec.getMessage() == _render(event, _CLINIC, {**fields, field: fallback}), \
        f"{event}.{field} with sentinel {sname}: {label} rendered {fallback} expected"
    _assert_absent(_record_text([rec]))


@pytest.mark.parametrize(("event", "field", "sname"), _L1_CASES,
                         ids=[f"{e}-{f}-{s}" for e, f, s in _L1_CASES])
def test_vb1_cp7_ul1_sentinel_matrix(event: str, field: str, sname: str) -> None:
    """U-L1: every event x every string call-site slot x every forbidden sentinel renders the
    slot's fallback (OTHER in sqlstate slots, INVALID otherwise); the sentinel is absent from
    every record attribute."""
    _check_l1(_production(), event, field, sname)


def test_vb1_cp7_control_l1() -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the test-side reference _RefVbLog,
    not production. The reference passes all U-L1 cases; LOG-value-open, LOG-sqlstate-open, a
    raw-render and an extra-leak variant are rejected."""
    assert len(_STRING_SLOTS) == 25 and len(_SENTINELS) == 11 and len(_L1_CASES) == 275
    ref = _reference()
    for case in _L1_CASES:
        _check_l1(ref, *case)
    with pytest.raises(AssertionError, match="reason with sentinel sqlstate_like: slot rendered "
                                             "INVALID"):
        _check_l1(_reference("code_open"), "INGRESS_REJECTED", "reason", "sqlstate_like")
    with pytest.raises(AssertionError, match="sqlstate slot rendered OTHER"):
        _check_l1(_reference("sqlstate_open"), "REQUEST_REFUSED", "sqlstate", "sqlstate_like")
    with pytest.raises(AssertionError, match="slot rendered INVALID"):
        _check_l1(_reference("raw_render"), "LATE_FINISH", "obs_id", "op_ref")
    with pytest.raises(AssertionError, match=r"forbidden values in record attributes: \['phone'"):
        _check_l1(_reference("leak_extra"), "READBACK", "result", "phone")


# === U-L2: unknown / missing field, clinic= at a call site, non-VbEvent -> TypeError =============


def _check_l2(impl: _Impl) -> None:
    log = impl.vblog(logging.getLogger(_CAPTURE_LOGGER), clinic_id=_CLINIC)
    with _capturing(_CAPTURE_LOGGER):
        for event, (_has_clinic, schema) in _SCHEMA.items():
            ev, base = impl.vbevent[event], _defaults(event)
            _expect_raises(TypeError, functools.partial(log.emit, ev, **base, note="x"),
                           f"{event}: unknown field note")
            _expect_raises(TypeError, functools.partial(log.emit, ev, **base, clinic=_CLINIC),
                           f"{event}: clinic= at a call site")
            for name, _kind in schema:
                partial = {k: v for k, v in base.items() if k != name}
                _expect_raises(TypeError, functools.partial(log.emit, ev, **partial),
                               f"{event}: missing field {name}")
            for not_event in (_EVENT_VALUES[event], event, vb.SlotClass.OPEN):
                _expect_raises(TypeError, functools.partial(log.emit, not_event, **base),
                               f"{event}: non-VbEvent {not_event!r}")


def test_vb1_cp7_ul2_schema_violations_raise_type_error() -> None:
    """U-L2: unknown field (incl. clinic=), missing field, non-VbEvent -> TypeError."""
    _check_l2(_production())


def test_vb1_cp7_control_l2() -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the test-side reference _RefVbLog,
    not production. The reference passes U-L2; a variant ignoring unknown fields and one taking
    the clinic from a call-site field are rejected."""
    _check_l2(_reference())
    with pytest.raises(AssertionError, match="unknown field note did not raise TypeError"):
        _check_l2(_reference("ignore_unknown"))
    with pytest.raises(AssertionError, match="clinic= at a call site did not raise TypeError"):
        _check_l2(_reference("clinic_override"))


# === U-L3: uuid slots accept only the canonical form =============================================

_UUID_SLOTS: Final = [(e, f) for e, f, k in _STRING_SLOTS if k == "uuid"]


def _check_l3(impl: _Impl) -> None:
    forms: tuple[tuple[str, object], ...] = (
        ("32-hex", _U1.hex), ("uppercase", str(_U1).upper()), ("braced", "{" + str(_U1) + "}"),
        ("urn", _U1.urn), ("UUID object", _U1))
    with _capturing(_CAPTURE_LOGGER) as cap:
        for event, field in _UUID_SLOTS:
            base = _defaults(event)
            for label, value in forms:
                rec = _emit(impl, cap, _CLINIC, event, {**base, field: value})
                assert rec.getMessage() == _render(event, _CLINIC, {**base, field: "INVALID"}), \
                    f"{event}.{field}: {label} rendered INVALID expected"
            for good in (str(_U1), str(_U2)):
                rec = _emit(impl, cap, _CLINIC, event, {**base, field: good})
                assert rec.getMessage() == _render(event, _CLINIC, {**base, field: good}), \
                    f"{event}.{field}: canonical uuid kept expected"


def test_vb1_cp7_ul3_uuid_slots_canonical_only() -> None:
    """U-L3: uppercase, braced, 32-hex, urn (and a UUID object) -> INVALID; canonical kept."""
    _check_l3(_production())


def test_vb1_cp7_control_l3() -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the test-side reference _RefVbLog,
    not production. The reference passes U-L3; LOG-uuid-shape (any uuid.UUID()-parsable value
    accepted) is rejected."""
    assert len(_UUID_SLOTS) == 8
    _check_l3(_reference())
    with pytest.raises(AssertionError, match="32-hex rendered INVALID"):
        _check_l3(_reference("uuid_parse"))


# === U-L4: count slots ===========================================================================

_INT_SLOTS: Final = [(e, f) for e, (_c, s) in _SCHEMA.items() for f, k in s if k == "int"]


def _check_l4(impl: _Impl) -> None:
    bad: tuple[tuple[str, object], ...] = (("True", True), ("-1", -1),
                                           ("1_000_001", 1_000_001), ("str '3'", "3"),
                                           ("float 3.0", 3.0))
    with _capturing(_CAPTURE_LOGGER) as cap:
        for event, field in _INT_SLOTS:
            base = _defaults(event)
            for label, value in bad:
                rec = _emit(impl, cap, _CLINIC, event, {**base, field: value})
                assert rec.getMessage() == _render(event, _CLINIC, {**base, field: "INVALID"}), \
                    f"{event}.{field}: {label} rendered INVALID expected"
            for good in (0, _INT_MAX):
                rec = _emit(impl, cap, _CLINIC, event, {**base, field: good})
                assert rec.getMessage() == _render(event, _CLINIC, {**base, field: good}), \
                    f"{event}.{field}: {good} kept expected"


def test_vb1_cp7_ul4_count_slots() -> None:
    """U-L4: True, -1, 1_000_001, "3" (and 3.0) -> INVALID; 0 and 1_000_000 kept."""
    _check_l4(_production())


def test_vb1_cp7_control_l4() -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the test-side reference _RefVbLog,
    not production. The reference passes U-L4; a variant accepting bool is rejected."""
    assert _INT_SLOTS == [("SWEEP_PASS", "count"), ("LATE_PENDING_AGED", "count")]
    _check_l4(_reference())
    with pytest.raises(AssertionError, match="True rendered INVALID"):
        _check_l4(_reference("bool_count"))


# === U-L5: derivation (error_class_of / sqlstate_of) and _refusal ================================


class SentinelZqx(Exception):
    """A gateway-shaped exception whose class name and text are forbidden in logs (U-L5: the
    class name is itself a sentinel)."""

    def __init__(self, sqlstate: str, message: str) -> None:
        super().__init__(message)
        self.sqlstate = sqlstate
        self.message = message


def _check_l5(impl: _Impl) -> None:
    phone = _SENTINELS["phone"]
    assert impl.known_sqlstates == _KNOWN_SQLSTATES, "KNOWN_SQLSTATES"
    err_a = SentinelZqx("P1555", f"gateway failed for {phone}")
    cases: tuple[tuple[str, BaseException, str, str], ...] = (
        ("a", err_a, "GATEWAY", "OTHER"),
        ("b", SentinelZqx("P0002", f"VB_UNAUTHENTICATED {phone}"), "GATEWAY", "P0002"),
        ("c", TimeoutError(phone), "TIMEOUT", "OTHER"),
        ("d", ConnectionResetError(phone), "CONNECTION", "OTHER"),
        ("d2", OSError(phone), "CONNECTION", "OTHER"),
        ("e", ValueError(phone), "OTHER", "OTHER"),
    )
    for label, err, want_class, want_state in cases:
        assert impl.error_class_of(err) == want_class, f"({label}) error_class expected"
        assert impl.sqlstate_of(err) == want_state, f"({label}) sqlstate expected"
    with _capturing(_BOOKING_LOGGER) as cap:
        reply = impl.refusal(err_a)
    assert (reply.status, reply.kind) == (503, "TEMPORARILY_UNAVAILABLE"), "reply unchanged"
    records = [r for r in cap.records if r.getMessage().startswith("vb request_refused")]
    assert len(records) == 1 and len(cap.records) == 1, \
        f"one E2 record expected, got {len(cap.records)} records"
    _hygiene(records[0])
    assert records[0].getMessage() == ("vb request_refused reply=TEMPORARILY_UNAVAILABLE "
                                       "sqlstate=OTHER error_class=GATEWAY"), "E2 rendering"
    _assert_absent(_record_text(records), {"class_name": "SentinelZqx"})


def test_vb1_cp7_ul5_error_class_and_sqlstate_derivation() -> None:
    """U-L5: error_class_of / sqlstate_of derive by isinstance and KNOWN_SQLSTATES only; then
    `_refusal(e)` for (a) logs one E2 record with no sentinel, no class name, exc_info None."""
    _check_l5(_production())


def _control_l5_body() -> None:
    assert dict(AUTH_REFUSALS) == _REF_REFUSALS, "test-side refusal table drifted"
    _check_l5(_reference())
    with pytest.raises(AssertionError, match=r"\(c\) error_class expected"):
        _check_l5(_reference("class_name"))
    with pytest.raises(AssertionError, match=r"\(a\) sqlstate expected"):
        _check_l5(_reference("sqlstate_any"))
    with pytest.raises(AssertionError, match=r"exc_info is None and args == \(\)"):
        _check_l5(_reference("exc_info"))
    with pytest.raises(AssertionError, match=r"exc_info is None and args == \(\)"):
        _check_l5(_reference("error_arg"))


def test_vb1_cp7_control_l5() -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the test-side reference
    _ref_error_class_of / _ref_sqlstate_of / refusal, not production. The reference passes
    U-L5; LOG-class-name, an accept-any-code sqlstate_of, LOG-exc-info and an error-as-arg
    variant are rejected. The reference reply is built test-side (`_ref_reply`): no production
    function is called (R1 of the CP7a RED review)."""
    _control_l5_body()


def _install_refusal_double(monkeypatch: pytest.MonkeyPatch) -> None:
    """LABELLED TEST DOUBLE (test-side, not product code): replaces `vb._refusal` with a wrapper
    that delegates to the real one and ADDITIONALLY emits one E2 record through the test-side
    reference emitter on the booking logger - the E2 behaviour production must gain."""
    real = vb._refusal

    def refusal_with_e2(error: Exception) -> vb.Reply:
        reply = real(error)
        _RefVbLog(logging.getLogger(_BOOKING_LOGGER), clinic_id=None).emit(
            _RefEvent.REQUEST_REFUSED, reply=reply.kind, sqlstate=_ref_sqlstate_of(error),
            error_class=_ref_error_class_of(error))
        return reply

    monkeypatch.setattr(vb, "_refusal", refusal_with_e2)


def test_vb1_cp7_control_l5_isolated_from_production_refusal(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the test-side reference
    refusal, not production, while a LABELLED TEST DOUBLE of `vb._refusal` that emits the
    required E2 is installed (R1 of the CP7a RED review). The double is shown live (calling
    `vb._refusal` now logs an E2 record), and the unchanged l5 control - including its
    exact-one-record invariant and every negative control - still passes, so the reference
    does not depend on whether production `_refusal` logs."""
    _install_refusal_double(monkeypatch)
    with _capturing(_BOOKING_LOGGER) as cap:
        reply = vb._refusal(SentinelZqx("P1555", "double liveness"))
    assert reply.kind == "TEMPORARILY_UNAVAILABLE"
    e2 = [r for r in cap.records if r.getMessage().startswith("vb request_refused")]
    assert len(e2) >= 1, "the labelled double emitted no E2 record"
    _control_l5_body()


# === U-L6: the bound clinic ======================================================================

_CLINIC_EVENTS: Final = [e for e, (c, _s) in _SCHEMA.items() if c]


def _check_l6(impl: _Impl) -> None:
    bad: tuple[tuple[str, object], ...] = (("unbound", None), ("non-str", 5), ("empty", ""),
                                           ("65-char", "c" * 65), ("bytes", b"clinic-a"))
    with _capturing(_CAPTURE_LOGGER) as cap:
        for event in _CLINIC_EVENTS:
            base = _defaults(event)
            for label, bound in bad:
                rec = _emit(impl, cap, bound, event, base)
                assert rec.getMessage() == _render(event, "INVALID", base), \
                    f"{event}: {label} clinic rendered INVALID expected"
            for good in ("c" * 64, "clinic-a", "worker-clinic-w"):
                rec = _emit(impl, cap, good, event, base)
                assert rec.getMessage() == _render(event, good, base), \
                    f"{event}: bound clinic rendered expected"


def test_vb1_cp7_ul6_bound_clinic_validation() -> None:
    """U-L6: unbound -> clinic=INVALID; bound non-str / empty / 65-char -> INVALID; a valid
    bound clinic is rendered."""
    _check_l6(_production())


def test_vb1_cp7_control_l6() -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the test-side reference _RefVbLog,
    not production. The reference passes U-L6; LOG-unbound-clinic (the first call field rendered
    as clinic) is rejected."""
    assert _CLINIC_EVENTS == ["RECOVERY", "RECOVERY_NONE", "SWEEP_PASS", "LATE_PENDING_AGED"]
    _check_l6(_reference())
    with pytest.raises(AssertionError, match="unbound clinic rendered INVALID"):
        _check_l6(_reference("unbound_first_field"))


# === U-L7: scanner control =======================================================================


def test_vb1_cp7_ul7_scanner_control() -> None:
    """U-L7 (scanner control, as the T26 control; passes at the basis): leaks injected directly
    through the booking logger (args, extra, message, exc_info) are reported by the scanner and
    the hygiene check; a permitted canonical UUID is not reported."""
    logger = logging.getLogger(_BOOKING_LOGGER)
    with _capturing(_BOOKING_LOGGER) as cap:
        logger.info("p %s", _SENTINELS["phone"])
        logger.debug("x", extra={"op": _SENTINELS["op_ref"]})
        logger.warning("h " + _SENTINELS["handle"])
    with pytest.raises(AssertionError, match=r"\['handle', 'op_ref', 'phone'\]"):
        _assert_absent(_record_text(cap.records))
    with pytest.raises(AssertionError, match=r"exc_info is None and args == \(\)"):
        _hygiene(cap.records[0])
    with _capturing(_BOOKING_LOGGER) as cap:
        try:
            raise SentinelZqx("P1555", "x")
        except SentinelZqx:
            logger.exception("boom")
    with pytest.raises(AssertionError, match=r"exc_info is None and args == \(\)"):
        _hygiene(cap.records[0])
    with pytest.raises(AssertionError, match="class_name"):
        _assert_absent(_record_text(cap.records), {"class_name": "SentinelZqx"})
    with _capturing(_BOOKING_LOGGER) as cap:
        logger.info(f"vb op_failed_recorded op_id={_U1}")
    _hygiene(cap.records[0])
    _assert_absent(_record_text(cap.records))


# === U-L8: non-string values - type first, never formatted (R2 of the CP7a RED review) =========


class _S(str):
    """A str SUBCLASS carrying a VALID value: `type(v) is str` is false, so it must render the
    fallback, never its text (design 2.1/2.2: the exact type is checked first)."""


class _Booby:
    """TEST-SIDE HOSTILE VALUE: every formatting, hashing and equality hook records the attempt
    and raises. A conforming emitter never calls any of them (design 2.1: no str(), no repr(),
    the type is checked before anything else)."""

    def __init__(self) -> None:
        self.attempts: list[str] = []

    def _hit(self, name: str) -> NoReturn:
        self.attempts.append(name)
        raise RuntimeError(f"booby value: {name} called")

    def __str__(self) -> str:
        self._hit("__str__")

    def __repr__(self) -> str:
        self._hit("__repr__")

    def __format__(self, spec: str) -> str:
        self._hit("__format__")

    def __hash__(self) -> int:
        self._hit("__hash__")

    def __eq__(self, other: object) -> bool:
        self._hit("__eq__")


_L8_VALUES: Final = ("int5", "none", "bytes", "list", "dict", "str_subclass", "booby")
_L8_CTOR: Final = "ctor_clinic_id"
_STD_RECORD_KEYS: Final = frozenset(
    logging.LogRecord("x", logging.INFO, "p", 1, "m", (), None).__dict__) | {"message", "asctime"}


def _l8_value(vname: str, valid_text: str) -> object:
    """Built inside the test (never a parametrize argument), so pytest never formats it."""
    values: dict[str, Callable[[], object]] = {
        "int5": lambda: 5, "none": lambda: None, "bytes": lambda: b"ABANDON",
        "list": lambda: ["ABANDON"], "dict": lambda: {"ABANDON": 1},
        "str_subclass": lambda: _S(valid_text), "booby": _Booby}
    return values[vname]()


def _l8_valid_text(event: str, slot: str) -> str:
    if slot == _L8_CTOR:
        return _CLINIC
    kind = dict(_SCHEMA[event][1])[slot]
    return "P0002" if kind == "sqlstate" else str(_default(event, slot, kind))


def _check_l8(impl: _Impl, event: str, slot: str, vname: str) -> None:
    value = _l8_value(vname, _l8_valid_text(event, slot))
    base = _defaults(event)
    if slot == _L8_CTOR:
        clinic, fields, fallback = value, base, "INVALID"
        want = _render(event, "INVALID", base)
    else:
        kind = dict(_SCHEMA[event][1])[slot]
        fallback = "OTHER" if kind == "sqlstate" else "INVALID"
        clinic, fields = _CLINIC, {**base, slot: value}
        want = _render(event, _CLINIC, {**base, slot: fallback})
    escaped: str | None = None
    with _capturing(_CAPTURE_LOGGER) as cap:
        try:
            log = impl.vblog(logging.getLogger(_CAPTURE_LOGGER), clinic_id=clinic)
            log.emit(impl.vbevent[event], **fields)
        except Exception as error:  # noqa: BLE001 - reported below as an escaped exception
            escaped = type(error).__name__
    attempts = list(value.attempts) if isinstance(value, _Booby) else []
    assert not attempts, f"{event}.{slot}: formatting attempt on the value: {attempts}"
    assert escaped is None, f"{event}.{slot} value {vname}: exception escaped emit: {escaped}"
    assert len(cap.records) == 1, \
        f"{event}.{slot}: exactly one record per emit, got {len(cap.records)}"
    rec = cap.records[0]
    _hygiene(rec)
    # identity is meaningful only for non-interned objects (None and small ints are shared)
    leaked = value is not None and type(value) is not int and any(
        v is value for v in rec.__dict__.values())
    assert not leaked, \
        f"{event}.{slot} value {vname}: the value object leaked into a record attribute"
    extra_keys = sorted(set(rec.__dict__) - _STD_RECORD_KEYS)
    assert not extra_keys, f"{event}.{slot}: extra record attributes {extra_keys}"
    assert rec.getMessage() == want, \
        f"{event}.{slot} value {vname}: fallback expected ({fallback})"
    _assert_absent(_record_text([rec]))


_L8_CASES: Final = (
    [(event, field, vname) for event, field, _k in _STRING_SLOTS for vname in _L8_VALUES]
    + [(event, _L8_CTOR, vname) for event in _CLINIC_EVENTS for vname in _L8_VALUES])


@pytest.mark.parametrize(("event", "slot", "vname"), _L8_CASES,
                         ids=[f"{e}-{s}-{v}" for e, s, v in _L8_CASES])
def test_vb1_cp7_ul8_non_string_values(event: str, slot: str, vname: str) -> None:
    """U-L8 (R2 of the CP7a RED review; design 2.1/2.2 type-first, never-format): every string
    call-site slot (closed codes, error_class, sqlstate, uuid) and the VbLog constructor clinic
    receive int 5, None, bytes, a list, a dict, a str subclass carrying a VALID value, and a
    hostile object -> the field fallback (OTHER for sqlstate, INVALID otherwise and for the
    clinic), exactly one record, hygiene, no leaked value, no extra attribute, ZERO
    formatting / hash / eq attempts on the hostile object, and no exception escaping."""
    _check_l8(_production(), event, slot, vname)


def test_vb1_cp7_control_l8() -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the test-side reference _RefVbLog,
    not production. The reference passes every U-L8 case; a str()-coercing variant
    (str_coerce) and a membership-before-type variant (member_first) are rejected."""
    assert len(_L8_CASES) == 25 * 7 + 4 * 7
    ref = _reference()
    for case in _L8_CASES:
        _check_l8(ref, *case)
    coerce, member = _reference("str_coerce"), _reference("member_first")
    with pytest.raises(AssertionError, match=r"reason: formatting attempt on the value: "
                                             r"\['__str__'\]"):
        _check_l8(coerce, "INGRESS_REJECTED", "reason", "booby")
    with pytest.raises(AssertionError, match="value str_subclass: fallback expected"):
        _check_l8(coerce, "SWEEP_PASS", "sweep", "str_subclass")
    with pytest.raises(AssertionError, match=r"value str_subclass: fallback expected \(OTHER\)"):
        _check_l8(coerce, "REQUEST_REFUSED", "sqlstate", "str_subclass")
    with pytest.raises(AssertionError, match="value str_subclass: fallback expected"):
        _check_l8(coerce, "OP_FINALIZED", "op_id", "str_subclass")
    with pytest.raises(AssertionError, match="value str_subclass: fallback expected"):
        _check_l8(coerce, "RECOVERY", _L8_CTOR, "str_subclass")
    with pytest.raises(AssertionError, match="formatting attempt on the value"):
        _check_l8(coerce, "SWEEP_PASS", _L8_CTOR, "booby")
    with pytest.raises(AssertionError, match=r"formatting attempt on the value: \['__hash__'\]"):
        _check_l8(member, "REQUEST_REFUSED", "error_class", "booby")
    with pytest.raises(AssertionError, match=r"formatting attempt on the value: \['__hash__'\]"):
        _check_l8(member, "REQUEST_REFUSED", "sqlstate", "booby")
    with pytest.raises(AssertionError, match="value list: exception escaped emit: TypeError"):
        _check_l8(member, "LATE_FINISH", "evidence", "list")


# === U-P1: worker clinic provenance ==============================================================

WORKER_CLINIC: Final = "worker-clinic-w"
CLAIM_CLINIC: Final = "claim-clinic-x"
_WORKER_ID: Final = "cp7-up1-worker"
_NOW: Final = datetime(2027, 3, 15, 12, 0, tzinfo=UTC)
_OP_ID: Final = "5c1e9a2b-3d4f-4a6b-8c7d-9e0f1a2b3c4d"
_OBS_ID: Final = "8d2f4b6a-1c3e-4f5a-9b7c-0d1e2f3a4b5c"
_SID: Final = "b4a3c2d1-e5f6-4a7b-8c9d-0e1f2a3b4c5d"
_BINDING: Final = {"practice_id": "PR-SYN-1", "departments": {"D-1": "America/New_York"},
                   "visit_types": {"VT-1": "VV-1"}}
_CANONICAL: Final = json.dumps(["vb1-c1", CLAIM_CLINIC, _SID, "", "", "P-SYN-1", "VT-1", "PRV-1",
                                "D-1", "LOC-1", "SLOT-1", "2027-03-16T14:00:00Z",
                                "2027-03-16T14:30:00Z"])


class _GwError(Exception):
    """A gateway refusal as the real port raises it (sqlstate + message attributes)."""

    def __init__(self, sqlstate: str, message: str) -> None:
        super().__init__(f"{sqlstate}: {message}")
        self.sqlstate = sqlstate
        self.message = message


class _ScriptedPort:
    """TEST-SIDE FAKE GatewayPort (pure, no database; the real gateways are untouched). Each
    gateway answers from its own FIFO script; an entry that is an exception is raised. A call to
    an unscripted or exhausted gateway is recorded in `unexpected` and raises."""

    def __init__(self, script: dict[str, list[dict[str, Any] | Exception]]) -> None:
        self.script = {g: list(items) for g, items in script.items()}
        self.calls: list[str] = []
        self.unexpected: list[str] = []

    async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(gateway)
        queue = self.script.get(gateway)
        if not queue:
            self.unexpected.append(gateway)
            raise _GwError("P0001", "unexpected gateway call")
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return dict(item)

    def drained(self) -> bool:
        return all(not q for q in self.script.values())


class _NoAdapter:
    """No adapter call is expected on these paths (stale L before any read; NOT_RUN evidence)."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"adapter.{name} used on a U-P1 row")


def _recovery_port() -> _ScriptedPort:
    claim = {"claimed": True, "clinic_id": CLAIM_CLINIC, "op_id": _OP_ID, "state": "WRITTEN",
             "appointment_ref": _SENTINELS["appointment_ref"], "op_ref": _SENTINELS["op_ref"],
             "binding": _BINDING, "canonical": _CANONICAL}
    return _ScriptedPort({vb._GW_R: [claim],
                          vb._GW_L: [_GwError("P0003", "VB_STALE_LEASE")]})


def _sweep_port() -> _ScriptedPort:
    late_claim = {"claimed": True, "clinic_id": CLAIM_CLINIC, "aged_pending": 2,
                  "obs_id": _OBS_ID, "kind": "CONFLICT", "appointment_ref": None,
                  "op_id": _OP_ID, "op_state": "UNRESOLVED", "op_appointment_ref": None,
                  "canonical": None, "binding": None, "patient_ref": "P-SYN-1"}
    return _ScriptedPort({
        vb._GW_LATE_CLAIM: [late_claim, {"claimed": False, "clinic_id": CLAIM_CLINIC,
                                         "aged_pending": 2}],
        vb._GW_LATE_FINISH: [{"processed": True, "status": "PROCESSED", "obs_id": _OBS_ID,
                              "clinic_id": CLAIM_CLINIC}],
        vb._GW_SWEEP_ABANDON: [{"abandoned": True, "session_id": _SID,
                                "clinic_id": CLAIM_CLINIC},
                               {"abandoned": False, "clinic_id": CLAIM_CLINIC}],
        vb._GW_SWEEP_HANDOFF: [{"processed": True, "session_id": _SID,
                                "clinic_id": CLAIM_CLINIC},
                               {"processed": False, "clinic_id": CLAIM_CLINIC}],
    })


def _check_worker_records(records: list[logging.LogRecord], want: list[str], *,
                          ordered: bool) -> None:
    for r in records:
        _hygiene(r)
    for r in records:
        for token in r.getMessage().split():
            if token.startswith("clinic="):
                assert token == f"clinic={WORKER_CLINIC}", f"clinic == {WORKER_CLINIC} expected"
    text = _record_text(records)
    assert CLAIM_CLINIC not in text, f"{CLAIM_CLINIC} present in a record attribute"
    _assert_absent(text)
    got = [r.getMessage() for r in records]
    if ordered:
        assert got == want, f"records {got} != expected {want}"
    else:
        assert sorted(got) == sorted(want), f"records {sorted(got)} != expected {sorted(want)}"


_WANT_RECOVERY: Final = [
    _render("OP_NOT_COMMITTED", "", {"op_id": _OP_ID, "reason": "LEASE_STALE",
                                     "path": "RECOVERY"}),
    _render("RECOVERY", WORKER_CLINIC, {"op_id": _OP_ID, "result": "STOPPED"}),
]
_WANT_ABANDON: Final = [_render("SWEEP_PASS", WORKER_CLINIC,
                                {"sweep": "ABANDON", "count": 1, "ended": "DRAINED"})]
_WANT_HANDOFF: Final = [_render("SWEEP_PASS", WORKER_CLINIC,
                                {"sweep": "HANDOFF", "count": 1, "ended": "DRAINED"})]
_WANT_LATE: Final = [
    _render("LATE_FINISH", "", {"obs_id": _OBS_ID, "evidence": "NOT_RUN",
                                "result": "PROCESSED"}),
    _render("SWEEP_PASS", WORKER_CLINIC, {"sweep": "LATE", "count": 1, "ended": "DRAINED"}),
    _render("LATE_PENDING_AGED", WORKER_CLINIC, {"count": 2}),
]


async def test_vb1_cp7_up1_recovery_worker_clinic_provenance() -> None:
    """U-P1 (R): RecoveryWorker(clinic_id=worker-clinic-w); the fake R claim returns
    clinic_id=claim-clinic-x and a WRITTEN op, L raises P0003 VB_STALE_LEASE -> E5
    OP_NOT_COMMITTED LEASE_STALE RECOVERY, then E9 RECOVERY clinic=worker-clinic-w STOPPED;
    claim-clinic-x is absent from every record. (The contract names are resolved first, so the
    row is absent-helper at the basis.)"""
    impl = _production()
    assert impl.vbevent["RECOVERY"].value == "recovery"
    port = _recovery_port()
    adapter: Any = _NoAdapter()
    worker = vb.RecoveryWorker(port, adapter, worker_id=_WORKER_ID, clinic_id=WORKER_CLINIC,
                               clock=lambda: _NOW)
    with _capturing(_BOOKING_LOGGER) as cap:
        got = await worker.recover_once()
    assert got == 0
    assert port.calls == [vb._GW_R, vb._GW_L] and port.unexpected == [], port.calls
    _check_worker_records(cap.records, _WANT_RECOVERY, ordered=True)


async def test_vb1_cp7_up1_sweepers_clinic_provenance() -> None:
    """U-P1 (SW): Sweepers(clinic_id=worker-clinic-w) with fakes whose results carry
    clinic_id=claim-clinic-x: LP-claim claimed once (aged_pending 2, kind CONFLICT so evidence
    NOT_RUN) then not claimed, LP-finish ok, abandon once then not, handoff once then not ->
    E11 SWEEP_PASS for each sweep (count 1, DRAINED) and E12 LATE_PENDING_AGED count 2, every
    clinic rendered worker-clinic-w; claim-clinic-x absent everywhere."""
    impl = _production()
    assert impl.vbevent["SWEEP_PASS"].value == "sweep_pass"
    port = _sweep_port()
    adapter: Any = _NoAdapter()
    sw = vb.Sweepers(port, adapter, worker_id=_WORKER_ID, clinic_id=WORKER_CLINIC,
                     clock=lambda: _NOW)
    for sweep, want, ordered in ((sw.sweep_abandon, _WANT_ABANDON, True),
                                 (sw.sweep_handoff, _WANT_HANDOFF, True),
                                 (sw.sweep_late, _WANT_LATE, False)):
        with _capturing(_BOOKING_LOGGER) as cap:
            assert await sweep() == 1
        _check_worker_records(cap.records, want, ordered=ordered)
    assert port.unexpected == [] and port.drained(), (port.unexpected, port.calls)


async def test_vb1_cp7_control_worker_records() -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the test-side reference _RefVbLog
    and the TEST-SIDE FAKE _ScriptedPort, not production workers. (a) The fake scripts answer
    as the U-P1 rows require (R claim with the claim clinic and a WRITTEN op; L raises an error
    the real `_is_stale` classifies as stale; LP-claim claimed once then not; unexpected calls
    recorded). (b) `_check_worker_records` accepts records from an emitter bound to the worker
    clinic and rejects LOG-clinic-from-claim, an extra-field leak of the claim clinic, a
    missing E9 and a record with args."""
    port = _recovery_port()
    claim = await port.call(vb._GW_R, {})
    assert (claim["claimed"], claim["clinic_id"], claim["state"]) == (True, CLAIM_CLINIC,
                                                                      "WRITTEN")
    assert claim["op_id"] == _OP_ID and claim["appointment_ref"] is not None
    assert len(json.loads(claim["canonical"])) == 13
    with pytest.raises(_GwError) as stale:
        await port.call(vb._GW_L, {})
    assert vb._is_stale(stale.value)
    with pytest.raises(_GwError):
        await port.call(vb._GW_L, {})
    assert port.unexpected == [vb._GW_L] and port.drained()
    sp = _sweep_port()
    first = await sp.call(vb._GW_LATE_CLAIM, {})
    second = await sp.call(vb._GW_LATE_CLAIM, {})
    assert (first["claimed"], first["aged_pending"], second["claimed"]) == (True, 2, False)
    assert first["kind"] != "BOOKED" and first["clinic_id"] == CLAIM_CLINIC

    def emit_recovery(clinic: str) -> list[logging.LogRecord]:
        log = _RefVbLog(logging.getLogger(_BOOKING_LOGGER), clinic_id=clinic)
        with _capturing(_BOOKING_LOGGER) as cap:
            unbound = _RefVbLog(logging.getLogger(_BOOKING_LOGGER), clinic_id=None)
            unbound.emit(_RefEvent.OP_NOT_COMMITTED, op_id=_OP_ID, reason="LEASE_STALE",
                         path="RECOVERY")
            log.emit(_RefEvent.RECOVERY, op_id=_OP_ID, result="STOPPED")
        return cap.records

    _check_worker_records(emit_recovery(WORKER_CLINIC), _WANT_RECOVERY, ordered=True)
    with pytest.raises(AssertionError, match=f"clinic == {WORKER_CLINIC} expected"):
        _check_worker_records(emit_recovery(CLAIM_CLINIC), _WANT_RECOVERY, ordered=True)
    records = emit_recovery(WORKER_CLINIC)
    with _capturing(_BOOKING_LOGGER) as cap:
        logging.getLogger(_BOOKING_LOGGER).info(_WANT_RECOVERY[1],
                                                extra={"claim_clinic": CLAIM_CLINIC})
    with pytest.raises(AssertionError, match=f"{CLAIM_CLINIC} present in a record attribute"):
        _check_worker_records([records[0], *cap.records], _WANT_RECOVERY, ordered=True)
    with pytest.raises(AssertionError, match="records .* != expected"):
        _check_worker_records(records[:1], _WANT_RECOVERY, ordered=True)
    with _capturing(_BOOKING_LOGGER) as cap:
        logging.getLogger(_BOOKING_LOGGER).info("vb recovery clinic=%s", WORKER_CLINIC)
    with pytest.raises(AssertionError, match=r"exc_info is None and args == \(\)"):
        _check_worker_records(cap.records, _WANT_RECOVERY, ordered=True)
