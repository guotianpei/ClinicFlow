"""VB1 CP7a log rows LG-1 .. LG-10 (R13) on a REAL t238 tenant. SYNTHETIC ONLY.

Governing: design claude_vb1-cp7a-design-v1r2-2026-12-11 (sections 2.1-2.5 event schemas,
producers, exit definitions; 5.3 rows LG-1..LG-10 and the 5.3.0 profile x fault x event matrix)
and the API contract the lead fixed for the RED phase (cp7a_test_api_contract). Codex freeze
pins honoured here: recovery fixtures leave an ELIGIBLE non-terminal operation before R claims
it (asserted); event assertions are isolated to the named step (caplog cleared right before the
act, records taken right after it); every wrapper / fake is labelled TEST-SIDE in its docstring;
every new emitter branch of 2.3 has a positive row; the terminal state each existing CP5 / CP6
row pins for the same fixture is asserted again (logging must not change a booking outcome).

Every row, per step: clear, act, parse the "vb ..." records of THAT step only (`_events`),
assert the expected event list in order with every field (`_expect`), assert every logged id is
a DB id of that step's rows (`_assert_ids`), and assert the T26 forbidden values absent from
every attribute of every record of the step (`_record_text` / `_assert_absent`, reused from the
T26 rows). The schema table below is written independently of the implementation.

The rows reuse the accepted rigs (CP5 / CP6 supplemental, T26, vb1_support); the only new test
doubles are `_RaiseBefore` (TEST-SIDE WRAPPER over the real GatewayPort), `SentinelZqx` (a
TEST-SIDE error type) and `_FakeService` (TEST-SIDE FAKE for LG-10). No production file and no
existing test file is changed. New production names (`vb_booking.r10_match` is existing) are
never imported here: the rows observe the loggers only.

RED at 016b1d4 (no emitter exists): the controls (`test_vb1_cp7_logs_control_*`) PASS; every
LG row fails at its first event assertion ("event list mismatch: expected [...], got []") after
its terminal-state assertions passed; LG-10 not_implemented fails on its status (501 != 503).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import sys
import uuid
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import timedelta
from typing import Any, Final

import httpx
import pytest
import test_vb1_cp5_supplemental_postgres as cp5
import test_vb1_cp6_supplemental_postgres as cp6
import test_vb1_ingress_postgres as t26
import test_vb1_postgres as base
import vb1_http as http
import vb1_support as v
import vb1_world as w
from fastapi import FastAPI

from haloflow.synthetic.vb_wiring import BODY_CAP, PREFIX

install, sim, clock = base.install, base.sim, base.clock
run, offer, book, body = base.run, base.offer, base.book, base.body

pytestmark = pytest.mark.postgres

A: Final = v.CLINIC_A
PROFILES: Final = base.PROFILES
BOOKING_LOGGER: Final = "haloflow.m05.vb_booking"
WIRING_LOGGER: Final = "haloflow.synthetic.vb_wiring"
GW_R: Final = "m05_vb_recover_claim"
GW_L: Final = "m05_vb_lease_check"
GW_B2: Final = "m05_vb_book_record"
GW_FOK: Final = "m05_vb_book_finalize_ok"
GW_FUNRES: Final = "m05_vb_book_finalize_unresolved"
GW_LR: Final = "m05_vb_late_receive"
GW_LC: Final = "m05_vb_late_claim"
GW_LLC: Final = "m05_vb_late_lease_check"
GW_LF: Final = "m05_vb_late_finish"
GW_SA: Final = "m05_vb_sweep_abandon"
GW_SH: Final = "m05_vb_sweep_handoff"
GW_OPEN: Final = "m05_vb_session_open"
NONE_FOUND, AMBIGUOUS, READBACK = cp5.NONE_FOUND, cp5.AMBIGUOUS, cp5.READBACK
NOW: Final = w.NOW

#: the T26 sentinel patient (distinctive values; added to clinic A's simulator data per row)
SENTINEL: Final = t26.SENTINEL
CALL_SENTINEL: Final = t26.CALL_SENTINEL
#: LG-9 / LG-10 error sentinels (design U-L1 / LG-9 values)
ERR_SQLSTATE: Final = "P1555"
ERR_MESSAGE: Final = "SyntheticSentinelZqx +15550100777 19660606"

#: event -> rendered field names in order (clinic first where bound), written independently of
#: the implementation from design 2.3 and the contract table
SCHEMA: Final[dict[str, tuple[str, ...]]] = {
    "ingress_rejected": ("reason",),
    "request_refused": ("reply", "sqlstate", "error_class"),
    "op_finalized": ("op_id", "gateway", "path"),
    "op_failed_recorded": ("op_id",),
    "op_not_committed": ("op_id", "reason", "path"),
    "readback": ("op_id", "result"),
    "attribution": ("op_id", "decision"),
    "late_received": ("op_id", "result"),
    "recovery": ("clinic", "op_id", "result"),
    "recovery_none": ("clinic", "result"),
    "late_finish": ("obs_id", "evidence", "result"),
    "sweep_pass": ("clinic", "sweep", "count", "ended"),
    "late_pending_aged": ("clinic", "count"),
}
_ID_FIELDS: Final = ("op_id", "obs_id")
_COMMITTED: Final = ("op_finalized", "op_failed_recorded")

Ev = tuple[str, dict[str, object]]


# --- the checker (exercised on synthetic records by the controls below) --------------------------


def _vb_records(records: Iterable[logging.LogRecord]) -> list[logging.LogRecord]:
    return [r for r in records if r.name in (BOOKING_LOGGER, WIRING_LOGGER)
            and isinstance(r.msg, str) and r.msg.startswith("vb ")]


def _events(records: Iterable[logging.LogRecord]) -> list[tuple[str, dict[str, str]]]:
    """The "vb <event> k=v ..." records of one step, parsed. Each record must be hygienic (no
    args, no exc_info / exc_text / stack_info), name a known event from its own logger (E1 from
    the wiring logger, every other event from the booking logger) and carry exactly the
    event's fields in schema order."""
    out: list[tuple[str, dict[str, str]]] = []
    for r in _vb_records(records):
        assert r.args == () and r.exc_info is None and r.exc_text is None \
            and r.stack_info is None, "record hygiene: a vb record carries args/exc/stack"
        tokens = r.getMessage().split(" ")
        event = tokens[1] if len(tokens) > 1 else ""
        assert event in SCHEMA, "unknown vb event in a record"
        want_logger = WIRING_LOGGER if event == "ingress_rejected" else BOOKING_LOGGER
        assert r.name == want_logger, f"{event} logged by the wrong logger"
        fields: dict[str, str] = {}
        for token in tokens[2:]:
            key, sep, value = token.partition("=")
            assert sep and key and key not in fields, f"malformed field in {event}"
            fields[key] = value
        assert tuple(fields) == SCHEMA[event], \
            f"schema mismatch for {event}: {tuple(fields)} != {SCHEMA[event]}"
        out.append((event, fields))
    return out


def _expect(records: Iterable[logging.LogRecord], expected: list[Ev], *,
            unordered_tail: int = 0) -> None:
    """The step's events equal `expected` in order, every field included. A committed event
    (E3 / E4) for an op after a non-commit (E5) for the same op is refused first. The last
    `unordered_tail` events are compared as a multiset (E11 / E12 order is not specified)."""
    got = _events(records)
    stopped: set[str] = set()
    for event, fields in got:
        if event == "op_not_committed":
            stopped.add(fields["op_id"])
        elif event in _COMMITTED and fields["op_id"] in stopped:
            raise AssertionError(f"committed event {event} after a non-commit for the same op")
    want = [(e, {k: str(x) for k, x in f.items()}) for e, f in expected]

    def order(items: list[tuple[str, dict[str, str]]]) -> list[tuple[str, dict[str, str]]]:
        if unordered_tail <= 0:
            return items
        head, tail = items[:-unordered_tail], items[-unordered_tail:]
        return head + sorted(tail, key=lambda ef: (ef[0], sorted(ef[1].items())))

    got_o, want_o = order(got), order(want)
    names, want_names = [e for e, _f in got_o], [e for e, _f in want_o]
    if names != want_names:
        if Counter(names) == Counter(want_names):
            raise AssertionError(f"event order mismatch: expected {want_names}, got {names}")
        raise AssertionError(f"event list mismatch: expected {want_names}, got {names}")
    for i, ((event, fields), (_we, wfields)) in enumerate(zip(got_o, want_o, strict=True)):
        assert fields == wfields, \
            f"field mismatch at #{i} {event}: expected {wfields}, got {fields}"


def _assert_ids(records: Iterable[logging.LogRecord], ids: Iterable[str]) -> None:
    """Every logged op_id / obs_id is one of the DB ids of this step's rows."""
    allowed = set(ids)
    for event, fields in _events(records):
        for key in _ID_FIELDS:
            if key in fields:
                assert fields[key] in allowed, \
                    f"logged {key} of {event} is not a DB id of this step"


def _check(records: list[logging.LogRecord], expected: list[Ev], *, ids: Iterable[str] = (),
           forbidden: dict[str, str], unordered_tail: int = 0) -> None:
    t26._assert_absent(t26._record_text(records), forbidden)  # noqa: SLF001
    _expect(records, expected, unordered_tail=unordered_tail)
    _assert_ids(records, ids)


# --- event builders --------------------------------------------------------------------------


def e1(reason: str) -> Ev:
    return ("ingress_rejected", {"reason": reason})


def e2(reply: str, sqlstate: str, error_class: str = "GATEWAY") -> Ev:
    return ("request_refused", {"reply": reply, "sqlstate": sqlstate, "error_class": error_class})


def e3(op: str, gateway: str, path: str = "REQUEST") -> Ev:
    return ("op_finalized", {"op_id": op, "gateway": gateway, "path": path})


def e4(op: str) -> Ev:
    return ("op_failed_recorded", {"op_id": op})


def e5(op: str, reason: str, path: str = "REQUEST") -> Ev:
    return ("op_not_committed", {"op_id": op, "reason": reason, "path": path})


def e6(op: str, result: str) -> Ev:
    return ("readback", {"op_id": op, "result": result})


def e7(op: str, decision: str) -> Ev:
    return ("attribution", {"op_id": op, "decision": decision})


def e8(op: str, result: str) -> Ev:
    return ("late_received", {"op_id": op, "result": result})


def e9(op: str, result: str) -> Ev:
    return ("recovery", {"clinic": A, "op_id": op, "result": result})


def e9n(result: str) -> Ev:
    return ("recovery_none", {"clinic": A, "result": result})


def e10(obs: str, evidence: str, result: str) -> Ev:
    return ("late_finish", {"obs_id": obs, "evidence": evidence, "result": result})


def e11(sweep: str, count: int, ended: str) -> Ev:
    return ("sweep_pass", {"clinic": A, "sweep": sweep, "count": count, "ended": ended})


def e12(count: int) -> Ev:
    return ("late_pending_aged", {"clinic": A, "count": count})


# --- fixture-driven assertion controls (pass at the basis) -----------------------------------

_C_OP: Final = "0b8a7c52-3f7e-4c1d-9a55-2f0d6c1e9a01"
_C_OP2: Final = "5d1f2e3a-4b5c-4d6e-8f70-81a2b3c4d5e6"


def _rec(msg: str, name: str = BOOKING_LOGGER) -> logging.LogRecord:
    return logging.LogRecord(name, logging.INFO, __file__, 1, msg, (), None)


def _good() -> list[logging.LogRecord]:
    return [_rec(f"vb readback op_id={_C_OP} result=MATCH"),
            _rec(f"vb op_finalized op_id={_C_OP} gateway=FINALIZE_OK path=REQUEST")]


_C_WANT: Final[list[Ev]] = [e6(_C_OP, "MATCH"), e3(_C_OP, "FINALIZE_OK")]
_C_FORBIDDEN: Final = {"phone": SENTINEL["phone"], "op_ref": "f" * 32}


def test_vb1_cp7_logs_control_correct_list_passes() -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the checker on synthetic
    LogRecords, not production. A correct step (E6 then E3, the right op_id, no sentinel)
    passes `_check`; foreign records (other loggers, non-"vb " messages) are ignored."""
    recs = [*_good(), _rec("vb readback is only a prefix here", "other.logger"),
            _rec("not a vb event")]
    _check(recs, _C_WANT, ids={_C_OP}, forbidden=_C_FORBIDDEN)
    assert [e for e, _f in _events(recs)] == ["readback", "op_finalized"]
    _check([_rec("vb ingress_rejected reason=ROUTE_UNKNOWN", WIRING_LOGGER)],
           [e1("ROUTE_UNKNOWN")], forbidden=_C_FORBIDDEN)
    _check([_rec("vb sweep_pass clinic=syn-clinic-a sweep=LATE count=0 ended=DRAINED"),
            _rec("vb late_pending_aged clinic=syn-clinic-a count=1")],
           [e12(1), e11("LATE", 0, "DRAINED")], forbidden=_C_FORBIDDEN, unordered_tail=2)


def test_vb1_cp7_logs_control_missing_event_fails() -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the checker on synthetic
    LogRecords, not production. A step without its E3 fails with 'event list mismatch'; an
    empty step (the basis) fails the same way."""
    with pytest.raises(AssertionError, match="event list mismatch"):
        _expect(_good()[:1], _C_WANT)
    with pytest.raises(AssertionError, match=r"event list mismatch: expected \['readback'"):
        _expect([], _C_WANT)


def test_vb1_cp7_logs_control_wrong_order_fails() -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the checker on synthetic
    LogRecords, not production. E3 before E6 fails with 'event order mismatch'; an unordered
    tail does not excuse a wrong head."""
    with pytest.raises(AssertionError, match="event order mismatch"):
        _expect(list(reversed(_good())), _C_WANT)
    with pytest.raises(AssertionError, match="event order mismatch"):
        _expect([*reversed(_good()), _rec("vb late_pending_aged clinic=syn-clinic-a count=1")],
                [*_C_WANT, e12(1)], unordered_tail=1)


def test_vb1_cp7_logs_control_wrong_id_fails() -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the checker on synthetic
    LogRecords, not production. An E3 naming another op: `_assert_ids` reports 'not a DB id of
    this step' and `_expect` a 'field mismatch'; a 32-hex op_ref in the slot is not a DB id."""
    recs = [_good()[0], _rec(f"vb op_finalized op_id={_C_OP2} gateway=FINALIZE_OK path=REQUEST")]
    with pytest.raises(AssertionError, match="logged op_id of op_finalized is not a DB id"):
        _assert_ids(recs, {_C_OP})
    with pytest.raises(AssertionError, match="field mismatch at #1 op_finalized"):
        _expect(recs, _C_WANT)
    hexed = [_rec(f"vb readback op_id={uuid.UUID(_C_OP).hex} result=MATCH")]
    with pytest.raises(AssertionError, match="logged op_id of readback is not a DB id"):
        _assert_ids(hexed, {_C_OP})


def test_vb1_cp7_logs_control_e3_after_non_commit_fails() -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the checker on synthetic
    LogRecords, not production. An extra E3 (or E4) after an E5 for the same op fails with
    'committed event ... after a non-commit', even when the expected list names it."""
    recs = [_rec(f"vb op_not_committed op_id={_C_OP} reason=FINALIZE_EXHAUSTED path=REQUEST"),
            _rec(f"vb op_finalized op_id={_C_OP} gateway=FINALIZE_UNRESOLVED path=REQUEST")]
    want = [e5(_C_OP, "FINALIZE_EXHAUSTED"), e3(_C_OP, "FINALIZE_UNRESOLVED")]
    with pytest.raises(AssertionError, match="committed event op_finalized after a non-commit"):
        _expect(recs, want)
    with pytest.raises(AssertionError, match="committed event op_failed_recorded after a"):
        _expect([recs[0], _rec(f"vb op_failed_recorded op_id={_C_OP}")],
                [e5(_C_OP, "FINALIZE_EXHAUSTED"), e4(_C_OP)])
    _expect(recs[:1], want[:1])  # the non-commit alone passes


def test_vb1_cp7_logs_control_sentinel_and_hygiene_fail() -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the checker on synthetic
    LogRecords, not production. A sentinel in an extra attribute, in args, or in the message
    is reported ('forbidden values in logs'); a vb record with args or exc_info fails
    'record hygiene'; a field outside the schema fails 'schema mismatch'."""
    leak = _good()
    leak[0].__dict__["leak"] = SENTINEL["phone"]
    with pytest.raises(AssertionError, match=r"forbidden values in logs: \['phone'\]"):
        _check(leak, _C_WANT, ids={_C_OP}, forbidden=_C_FORBIDDEN)
    in_args = logging.LogRecord(BOOKING_LOGGER, logging.INFO, __file__, 1,
                                "vb readback op_id=%s result=MATCH", ("f" * 32,), None)
    with pytest.raises(AssertionError, match=r"forbidden values in logs: \['op_ref'\]"):
        _check([in_args], [e6(_C_OP, "MATCH")], forbidden=_C_FORBIDDEN)
    with pytest.raises(AssertionError, match="record hygiene"):
        _events([in_args])
    with_exc = _good()
    with_exc[0].exc_info = (ValueError, ValueError("x"), None)
    with pytest.raises(AssertionError, match="record hygiene"):
        _events(with_exc)
    with pytest.raises(AssertionError, match="schema mismatch for readback"):
        _events([_rec(f"vb readback op_id={_C_OP} result=MATCH clinic=syn-clinic-a")])


# --- shared rig helpers (TEST-SIDE doubles labelled) -----------------------------------------


class SentinelZqx(v.GatewayError):
    """TEST-SIDE error type: shaped like the real gateway errors (sqlstate / message
    attributes); its class name, sqlstate and message are all forbidden in logs (LG-9)."""


def _connection_lost() -> Exception:
    return v.GatewayError("08006", "synthetic connection lost")


class _RaiseBefore:
    """TEST-SIDE WRAPPER over the real GatewayPort (vb1_support.DbGateways): counts calls per
    gateway and, for the ONE named gateway on the listed call numbers (its attempts), raises
    `make_error()` BEFORE delegating (nothing forwarded, nothing committed). Every other call is
    forwarded with the caller's exact arguments and its result returned unchanged; isolation is
    never relaxed (the runtime role and the tenant are the inner port's)."""

    def __init__(self, inner: Any, gateway: str, calls: Iterable[int],
                 make_error: Callable[[], Exception] = _connection_lost) -> None:
        self.inner, self.gateway, self.fail_on = inner, gateway, frozenset(calls)
        self.make_error = make_error
        self.counts: Counter[str] = Counter()
        self.log: list[tuple[str, bool]] = []  # (gateway, raised here)

    async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]:
        self.counts[gateway] += 1
        if gateway == self.gateway and self.counts[gateway] in self.fail_on:
            self.log.append((gateway, True))
            raise self.make_error()
        self.log.append((gateway, False))
        out: dict[str, Any] = await self.inner.call(gateway, command)
        return out

    def raised(self) -> list[str]:
        return [g for g, r in self.log if r]


def _wrap(obj: Any, gateway: str, calls: Iterable[int],
          make_error: Callable[[], Exception] = _connection_lost) -> _RaiseBefore:
    wrapper = _RaiseBefore(obj.gateways, gateway, calls, make_error)
    obj.gateways = wrapper
    return wrapper


def _add_sentinel(s: Any) -> None:
    from haloflow.synthetic.vb_scheduler_sim import SimPatient

    s.clinics[A].patients[SENTINEL["patient_ref"]] = SimPatient(
        SENTINEL["patient_ref"], SENTINEL["phone"], SENTINEL["name"], SENTINEL["dob"])


async def _verified_s(svc: Any) -> str:
    """Open, look up the T26 sentinel patient and verify it (the session patient is the
    sentinel, so its values are distinctive in the scan)."""
    sid = await base.opened(svc)
    await svc.identify(v.auth(), sid, SENTINEL["phone"])
    reply = await svc.verify(v.auth(), sid, {"dob": SENTINEL["dob"]})
    assert body(reply)["kind"] == "VERIFIED", reply
    return sid


def _forbidden(inst: Any, s: Any = None, *, handles: Iterable[str] = (),
               extra: dict[str, str] | None = None) -> dict[str, str]:
    """The T26 forbidden values of one step: patient values (P1, P2, the sentinel), both
    credentials and their hashes, the clinic displays, every op_ref of the tenant, every
    simulator appointment_ref, the given offer handles and their hashes. The bare patient_ref
    'P1' is not scanned (two characters, not distinctive); the sentinel's ref is."""
    out = {"p1_phone": "+15550100001", "p1_name": "Synthetic Alex One", "p1_dob": "1970-01-01",
           "p2_phone": "+15550100002", "p2_name": "Synthetic Blair Two", "p2_dob": "1971-02-02",
           "s_phone": SENTINEL["phone"], "s_name": SENTINEL["name"], "s_dob": SENTINEL["dob"],
           "s_ref": SENTINEL["patient_ref"], "provider_display": v.PROVIDER_DISPLAY,
           "location_display": v.LOCATION_DISPLAY, "call": CALL_SENTINEL}
    for cred in ("CRED-A", "CRED-B"):
        out[cred] = v.TOKENS[cred]
        out[cred + "_sha256"] = v.sha(v.TOKENS[cred])
    if inst is not None:
        refs = v.q(inst, "SELECT op_ref FROM {schema}.m05_vb_operations ORDER BY op_id")
        for i, (ref,) in enumerate(refs):
            out[f"op_ref_{i}"] = str(ref)
    if s is not None:
        appts = sorted(a.appointment_ref for c in s.clinics.values()
                       for a in c.appointments.values())
        for i, ref in enumerate(appts):
            out[f"appointment_ref_{i}"] = ref
    for i, handle in enumerate(handles):
        out[f"handle_{i}"] = handle
        out[f"handle_sha256_{i}"] = v.sha(handle)
    return {**out, **(extra or {})}


def _spy_r10(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Wraps `vb_booking.r10_match` (behaviour unchanged) and records the result of every call
    whose IMMEDIATE caller frame is `_read_back` (attribution's `_list_class` and the late
    `classify_late_evidence` calls are excluded; design 2.5, R3.3)."""
    from haloflow.m05 import vb_booking

    real = vb_booking.r10_match
    seen: list[str] = []

    def spy(*args: Any, **kwargs: Any) -> Any:
        result = real(*args, **kwargs)
        if sys._getframe(1).f_code.co_name == "_read_back":  # noqa: SLF001
            seen.append(str(result.value))
        return result

    monkeypatch.setattr(vb_booking, "r10_match", spy)
    return seen


def _op_lease(inst: Any, op: str) -> tuple[str, Any]:
    rows = v.q(inst, "SELECT state, lease_until FROM {schema}.m05_vb_operations WHERE op_id = %s",
               (op,))
    assert len(rows) == 1, rows
    return str(rows[0][0]), rows[0][1]


def _assert_eligible(inst: Any, op: str, clk: v.FakeClock) -> None:
    """Codex freeze pin: the recovery fixture left an ELIGIBLE non-terminal op (expired)."""
    state, until = _op_lease(inst, op)
    assert state in ("INTENT", "WRITTEN", "UNKNOWN") and until is not None and until < clk.now, \
        f"the fixture left no eligible operation: {state} {until}"


def _obs_ids(inst: Any, op: str | None = None) -> list[str]:
    return [str(o["obs_id"]) for o in cp6._obs(inst, op)]  # noqa: SLF001


async def _book_step(svc: Any, caplog: pytest.LogCaptureFixture, spy: list[str],
                     arm: Callable[[], None]) -> tuple[str, dict[str, Any], Any,
                                                       list[logging.LogRecord], list[str]]:
    """A sentinel session, an offer, `arm()`, then THE step: one book call."""
    sid = await _verified_s(svc)
    o = await offer(svc, sid)
    arm()
    caplog.clear()
    spy.clear()
    reply = await book(svc, sid, o)
    return sid, o, reply, list(caplog.records), list(spy)


# --- LG-1: HTTP happy book (both profiles) -------------------------------------------------------


@pytest.mark.parametrize("profile", [pytest.param(p, id=p) for p in PROFILES])
def test_vb1_cp7_lg1_http_happy_book(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                     profile: str, caplog: pytest.LogCaptureFixture,
                                     monkeypatch: pytest.MonkeyPatch) -> None:
    """LG-1 (5.3.0): through the REAL router, the book step of a happy call -> BOOKED ->
    WRITTEN -> E6 MATCH, E3 FINALIZE_OK REQUEST with the op row's op_id; exactly ONE
    `_read_back` r10 call (MATCH). Terminal state as T08: OP_BOOKED with the read-back
    confirmation, op VERIFIED, session BOOKED_VERIFIED."""
    caplog.set_level(logging.DEBUG)
    _add_sentinel(sim)
    spy = _spy_r10(monkeypatch)
    app = http.app_for(v.service(install, sim, clock))

    async def go() -> tuple[str, dict[str, Any], httpx.Response, list[logging.LogRecord],
                            list[str]]:
        r = await http.apost(app, "session", {"provider_call_id": CALL_SENTINEL})
        assert r.status_code == 200, r.text
        sid = str(r.json()["session_id"])
        await http.apost(app, "lookup", {"session_id": sid, "phone": SENTINEL["phone"]})
        r = await http.apost(app, "verify", {"session_id": sid, "dob": SENTINEL["dob"]})
        assert r.json()["kind"] == "VERIFIED", r.text
        r = await http.apost(app, "availability", http.payload("availability", sid))
        o = dict(next(x for x in r.json()["offers"] if x["slot_ref"] == "SLOT-NY-0001"))
        caplog.clear()
        spy.clear()
        resp = await http.apost(app, "book", http.payload("book", sid, o))
        return sid, o, resp, list(caplog.records), list(spy)

    sid, o, resp, recs, calls = run(go())
    op = v.op_id_of(install, sid, "op-1")
    assert resp.status_code == 200, resp.text
    v.assert_op_response(resp.text, kind="OP_BOOKED", retryable=False,
                         session_after="BOOKED_VERIFIED", callback=None, op_id=op,
                         client_op_id="op-1", confirmation=cp5._confirmation(sim))  # noqa: SLF001
    assert v.op_row(install, op)["state"] == "VERIFIED"
    v.assert_session(install, sid, status="BOOKED_VERIFIED", failures=0)
    assert calls == ["MATCH"], f"expected one _read_back r10 call, got {calls}"
    _check(recs, [e6(op, "MATCH"), e3(op, "FINALIZE_OK")], ids={op},
           forbidden=_forbidden(install, sim, handles=[o["handle"]]))


# --- LG-2: definitive failures and the generic occupied slot (5.3.0) -----------------------------


def _occupied(s: Any) -> None:
    s.external_book(A, "SLOT-NY-0001", "P2")


@pytest.mark.parametrize(("profile", "case"), [
    pytest.param("athena-sim", "occupied", id="lg2a-athena-occupied-conflict"),
    pytest.param("athena-sim", "validation_error", id="lg2b-athena-validation-rejected"),
    pytest.param("generic-sim", "validation_error", id="lg2b-generic-validation-rejected"),
])
def test_vb1_cp7_lg2ab_failed_recorded(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                       profile: str, case: str,
                                       caplog: pytest.LogCaptureFixture,
                                       monkeypatch: pytest.MonkeyPatch) -> None:
    """LG-2a (athena: another patient's appointment in the slot -> distinct CONFLICT) and LG-2b
    (both: validation_error -> REJECTED): B2 records FAILED -> exactly E4 with the op_id; no
    E3 / E5 / E6 / E7; zero `_read_back` r10 calls. Terminal state as T15a / T37: OP_CONFLICT /
    OP_REJECTED retryable, session VERIFIED, failures 1, op FAILED, no item."""
    caplog.set_level(logging.DEBUG)
    _add_sentinel(sim)
    spy = _spy_r10(monkeypatch)
    svc = v.service(install, sim, clock)

    def arm() -> None:
        if case == "occupied":
            _occupied(sim)
        else:
            sim.arm("validation_error")

    sid, o, reply, recs, calls = run(_book_step(svc, caplog, spy, arm))
    op = v.op_id_of(install, sid, "op-1")
    kind = "OP_CONFLICT" if case == "occupied" else "OP_REJECTED"
    v.assert_op_response(reply.body, kind=kind, retryable=True, session_after="VERIFIED",
                         callback=None, op_id=op, client_op_id="op-1")
    assert v.op_row(install, op)["state"] == "FAILED"
    v.assert_session(install, sid, status="VERIFIED", failures=1)
    v.assert_items(install, sid, set())
    assert calls == [], f"expected zero _read_back r10 calls, got {calls}"
    _check(recs, [e4(op)], ids={op}, forbidden=_forbidden(install, sim, handles=[o["handle"]]))


@pytest.mark.parametrize("profile", [pytest.param("generic-sim", id="lg2c-generic-occupied")])
def test_vb1_cp7_lg2c_generic_occupied_is_absent(install: v.VB1Install, sim: Any,
                                                 clock: v.FakeClock, profile: str,
                                                 caplog: pytest.LogCaptureFixture,
                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    """LG-2c (generic: the occupied-slot error is UNKNOWN -> NA/L0 -> ABSENT; CP5
    generic-na-l0-occupied): E7 ABSENT, E3 FINALIZE_UNRESOLVED REQUEST; no E4, no E6, zero
    `_read_back` r10 calls. Terminal: OP_UNRESOLVED none_found, PENDING_STAFF, op not WRITTEN."""
    caplog.set_level(logging.DEBUG)
    _add_sentinel(sim)
    spy = _spy_r10(monkeypatch)
    svc = v.service(install, sim, clock)
    sid, o, reply, recs, calls = run(_book_step(
        svc, caplog, spy, lambda: cp5._setup_attribution(sim, "other_occupied")))  # noqa: SLF001
    op = cp5._assert_unresolved(install, sid, reply, NONE_FOUND, written=False)  # noqa: SLF001
    assert sim.calls["book"] == 1 and sim.calls["get_appointment"] == 0, dict(sim.calls)
    assert calls == [], f"expected zero _read_back r10 calls, got {calls}"
    _check(recs, [e7(op, "ABSENT"), e3(op, "FINALIZE_UNRESOLVED")], ids={op},
           forbidden=_forbidden(install, sim, handles=[o["handle"]]))


# --- LG-3: read-back results (both profiles) -----------------------------------------------------

_LG3_FAULTS: Final = ("readback_inactive", "readback_wrong_practice", "readback_fail",
                      *(f"readback_mismatch:{f}" for f in (
                          "patient", "practice", "department", "provider", "location",
                          "visit_type", "start", "end")))


@pytest.mark.parametrize(("profile", "fault"), [
    pytest.param(p, f, id=f"{p}-{f}") for p in PROFILES for f in _LG3_FAULTS])
def test_vb1_cp7_lg3_read_back_result(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                      profile: str, fault: str,
                                      caplog: pytest.LogCaptureFixture,
                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """LG-3 (2.5, R3.3): on the WRITTEN path every mismatch fault, inactive and wrong practice
    -> E6 MISMATCH + E3 FINALIZE_UNRESOLVED with ONE `_read_back` r10 call (result MISMATCH);
    readback_fail (not an Appointment) -> E6 NOT_APPOINTMENT + E3 FINALIZE_UNRESOLVED with ZERO
    calls. Terminal state as T22/T23: OP_UNRESOLVED, PENDING_STAFF, failures 0, one
    write_unconfirmed_readback item carrying the stored appointment_ref."""
    caplog.set_level(logging.DEBUG)
    _add_sentinel(sim)
    spy = _spy_r10(monkeypatch)
    svc = v.service(install, sim, clock)
    sid, o, reply, recs, calls = run(_book_step(svc, caplog, spy, lambda: sim.arm(fault)))
    op = cp5._assert_unresolved(install, sid, reply, READBACK, written=True)  # noqa: SLF001
    appointment = fault != "readback_fail"
    assert calls == (["MISMATCH"] if appointment else []), \
        f"expected {1 if appointment else 0} _read_back r10 call(s), got {calls}"
    result = "MISMATCH" if appointment else "NOT_APPOINTMENT"
    _check(recs, [e6(op, result), e3(op, "FINALIZE_UNRESOLVED")], ids={op},
           forbidden=_forbidden(install, sim, handles=[o["handle"]]))


@pytest.mark.parametrize("profile", [pytest.param(p, id=f"{p}-unbound") for p in PROFILES])
def test_vb1_cp7_lg3_read_back_unbound_via_recovery(install: v.VB1Install, sim: Any,
                                                    clock: v.FakeClock, profile: str,
                                                    caplog: pytest.LogCaptureFixture,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    """LG-3 UNBOUND: w1 dies at after_written (op WRITTEN with its ref; CP6 `_killed_at`), the
    clinic binding then unbinds VT-1 (admin seam, CP5 `_set_binding`), the lease expires (an
    ELIGIBLE op, asserted) and R reads back with the binding of its claim -> R10 UNBOUND ->
    E6 UNBOUND, E3 FINALIZE_UNRESOLVED RECOVERY, E9 COMMITTED, ONE `_read_back` r10 call. The
    request path cannot reach UNBOUND (CP5 R10-VTU: the visit check precedes book). Terminal:
    recover_once 1, op UNRESOLVED, PENDING_STAFF, write_unconfirmed_readback with the ref."""
    caplog.set_level(logging.DEBUG)
    spy = _spy_r10(monkeypatch)

    async def go() -> tuple[str, str, int, list[logging.LogRecord], list[str]]:
        sid, op = await cp6._killed_at(install, sim, clock, "after_written")  # noqa: SLF001
        cp5._set_binding(install, {**cp5._BIND, "visit_types": {"VT-2": "VVT-2"}})  # noqa: SLF001
        clock.advance(seconds=31)
        _assert_eligible(install, op, clock)
        r = v.recovery(install, sim, clock)
        caplog.clear()
        spy.clear()
        got = await r.recover_once()
        return sid, op, got, list(caplog.records), list(spy)

    sid, op, got, recs, calls = run(go())
    assert got == 1, got
    row = v.op_row(install, op)
    assert row["state"] == "UNRESOLVED" and row["appointment_ref"] is not None, row
    v.assert_session(install, sid, status="PENDING_STAFF", failures=0)
    v.assert_items(install, sid, {(READBACK, "")})
    assert cp5._cause_items(install, sid) == [(READBACK, row["appointment_ref"], True)]  # noqa: SLF001
    assert calls == ["UNBOUND"], f"expected one _read_back r10 call, got {calls}"
    _check(recs, [e6(op, "UNBOUND"), e3(op, "FINALIZE_UNRESOLVED", "RECOVERY"),
                  e9(op, "COMMITTED")], ids={op}, forbidden=_forbidden(install, sim))


# --- LG-4: request-path attribution (5.3.0) ------------------------------------------------------


@pytest.mark.parametrize(("profile", "setup"), [
    pytest.param("athena-sim", "timeout_after_write", id="lg4a-athena-found"),
    pytest.param("generic-sim", "timeout_after_write", id="lg4b-generic-undetermined"),
    pytest.param("athena-sim", "error_before_write", id="lg4c-athena-absent"),
    pytest.param("generic-sim", "error_before_write", id="lg4c-generic-absent"),
])
def test_vb1_cp7_lg4_attribution(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                 profile: str, setup: str, caplog: pytest.LogCaptureFixture,
                                 monkeypatch: pytest.MonkeyPatch) -> None:
    """LG-4a athena timeout_after_write -> OCC_OURS_A + EQ -> FOUND: E7 FOUND, E6 MATCH, E3
    FINALIZE_OK (one `_read_back` r10 call). LG-4b generic timeout_after_write -> NA/L1 without
    a readable correlation -> UNDETERMINED: E7 UNDETERMINED, E3 FINALIZE_UNRESOLVED, no E6 and
    ZERO `_read_back` calls. LG-4c error_before_write -> ABSENT on both: E7 ABSENT, E3
    FINALIZE_UNRESOLVED, no E6. Terminal state as the CP5 _ATTR rows."""
    caplog.set_level(logging.DEBUG)
    _add_sentinel(sim)
    spy = _spy_r10(monkeypatch)
    svc = v.service(install, sim, clock)
    sid, o, reply, recs, calls = run(_book_step(svc, caplog, spy, lambda: sim.arm(setup)))
    op = v.op_id_of(install, sid, "op-1")
    assert sim.calls["book"] == 1, dict(sim.calls)
    if profile == "athena-sim" and setup == "timeout_after_write":
        v.assert_op_response(reply.body, kind="OP_BOOKED", retryable=False,
                             session_after="BOOKED_VERIFIED", callback=None, op_id=op,
                             client_op_id="op-1", confirmation=cp5._confirmation(sim))  # noqa: SLF001
        assert v.op_row(install, op)["state"] == "VERIFIED"
        v.assert_session(install, sid, status="BOOKED_VERIFIED", failures=0)
        v.assert_items(install, sid, set())
        assert calls == ["MATCH"], f"expected one _read_back r10 call, got {calls}"
        want = [e7(op, "FOUND"), e6(op, "MATCH"), e3(op, "FINALIZE_OK")]
    else:
        undetermined = setup == "timeout_after_write"
        cp5._assert_unresolved(install, sid, reply,  # noqa: SLF001
                               AMBIGUOUS if undetermined else NONE_FOUND, written=False)
        assert sim.calls["get_appointment"] == 0, dict(sim.calls)
        assert calls == [], f"expected zero _read_back r10 calls, got {calls}"
        want = [e7(op, "UNDETERMINED" if undetermined else "ABSENT"),
                e3(op, "FINALIZE_UNRESOLVED")]
    _check(recs, want, ids={op}, forbidden=_forbidden(install, sim, handles=[o["handle"]]))


# --- LG-5: recovery ------------------------------------------------------------------------------


@pytest.mark.parametrize("profile", [pytest.param(p, id=p) for p in PROFILES])
def test_vb1_cp7_lg5a_recovery_committed(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                         profile: str,
                                         caplog: pytest.LogCaptureFixture) -> None:
    """LG-5a: ack_lost_after_commit (the EMR wrote, the worker never saw it) and w1 dies at
    after_book_return (CP6 `_killed_at`), so the op is left INTENT; the lease expires (ELIGIBLE,
    asserted); recover_once -> athena: E7 FOUND, E6 MATCH, E3 FINALIZE_OK RECOVERY, E9
    COMMITTED; generic: E7 UNDETERMINED, E3 FINALIZE_UNRESOLVED RECOVERY, E9 COMMITTED; E9
    carries the op row's op_id and the WORKER clinic. Terminal as CP6 R rows: 1; athena
    BOOKED_VERIFIED / op VERIFIED, generic PENDING_STAFF ambiguous; R never books."""
    caplog.set_level(logging.DEBUG)

    async def go() -> tuple[str, str, int, list[logging.LogRecord], Any]:
        sid, op = await cp6._killed_at(install, sim, clock, "after_book_return",  # noqa: SLF001
                                       ("ack_lost_after_commit",))
        clock.advance(seconds=31)
        _assert_eligible(install, op, clock)
        r, _tap, adapter = cp6._recovery(install, sim, clock)  # noqa: SLF001
        caplog.clear()
        got = await r.recover_once()
        return sid, op, got, list(caplog.records), adapter

    sid, op, got, recs, adapter = run(go())
    assert got == 1 and adapter.book_calls == 0, (got, adapter.book_calls)
    if profile == "athena-sim":
        assert v.op_row(install, op)["state"] == "VERIFIED"
        v.assert_session(install, sid, status="BOOKED_VERIFIED", failures=0)
        v.assert_items(install, sid, set())
        want = [e7(op, "FOUND"), e6(op, "MATCH"), e3(op, "FINALIZE_OK", "RECOVERY"),
                e9(op, "COMMITTED")]
    else:
        assert v.op_row(install, op)["state"] == "UNRESOLVED"
        v.assert_session(install, sid, status="PENDING_STAFF", failures=0)
        v.assert_items(install, sid, {(AMBIGUOUS, "")})
        want = [e7(op, "UNDETERMINED"), e3(op, "FINALIZE_UNRESOLVED", "RECOVERY"),
                e9(op, "COMMITTED")]
    _check(recs, want, ids={op}, forbidden=_forbidden(install, sim))


@pytest.mark.parametrize("case", ["none_eligible", "claim_failed"])
def test_vb1_cp7_lg5bc_recovery_nothing_claimed(install: v.VB1Install, sim: Any,
                                                clock: v.FakeClock, case: str,
                                                caplog: pytest.LogCaptureFixture) -> None:
    """LG-5b none_eligible: w1 died at after_book_return but its lease is LIVE (no clock
    advance: a non-terminal op that is not eligible) -> recover_once 0, E9 NONE_ELIGIBLE (no
    op_id field), only the claim was called. LG-5c claim_failed: the op IS eligible (asserted)
    and a TEST-SIDE wrapper raises on m05_vb_recover_claim call 1 -> 0, E9 CLAIM_FAILED. In
    both the op row is unchanged (CP6 R-COUNT nothing_eligible / claim error)."""
    caplog.set_level(logging.DEBUG)

    async def go() -> tuple[str, str, int, list[logging.LogRecord], dict[str, Any], Any]:
        sid, op = await cp6._killed_at(install, sim, clock, "after_book_return",  # noqa: SLF001
                                       ("error_before_write",))
        r = v.recovery(install, sim, clock)
        if case == "claim_failed":
            clock.advance(seconds=31)
            _assert_eligible(install, op, clock)
            wrapper = _wrap(r, GW_R, {1})
        else:
            state, until = _op_lease(install, op)
            assert state == "INTENT" and until >= clock.now, (state, until)
            wrapper = _wrap(r, "none", ())
        before = cp6._op_full(install, op)  # noqa: SLF001
        caplog.clear()
        got = await r.recover_once()
        return sid, op, got, list(caplog.records), before, wrapper

    sid, op, got, recs, before, wrapper = run(go())
    assert got == 0, got
    assert [g for g, _r in wrapper.log] == [GW_R], wrapper.log
    assert wrapper.raised() == ([GW_R] if case == "claim_failed" else []), wrapper.log
    assert cp6._op_full(install, op) == before, "the op changed"  # noqa: SLF001
    v.assert_session(install, sid, status="BOOKING", failures=0)
    result = "CLAIM_FAILED" if case == "claim_failed" else "NONE_ELIGIBLE"
    _check(recs, [e9n(result)], forbidden=_forbidden(install, sim))


def test_vb1_cp7_lg5d_recovery_stale_lease_stops(install: v.VB1Install, sim: Any,
                                                 clock: v.FakeClock,
                                                 caplog: pytest.LogCaptureFixture) -> None:
    """LG-5d (CP6 R-COUNT stale_l rig): an ELIGIBLE INTENT op (asserted); the CP6 tap hook gives
    the lease to r9 just before R's first L -> E5 LEASE_STALE RECOVERY then E9 STOPPED with the
    op_id; no E3. Terminal: recover_once 0, calls [R, L], op INTENT with no response, no item."""
    caplog.set_level(logging.DEBUG)

    async def stale_hook(name: str, command: dict[str, Any], counts: Counter[str]) -> None:
        if name == GW_L and counts[name] == 1:
            cp6._take_lease(install, str(command["op_id"]), clock)  # noqa: SLF001

    async def go() -> tuple[str, str, int, list[logging.LogRecord], Any]:
        sid, op = await cp6._killed_at(install, sim, clock, "after_book_return",  # noqa: SLF001
                                       ("error_before_write",))
        clock.advance(seconds=31)
        _assert_eligible(install, op, clock)
        r, tap, _adapter = cp6._recovery(install, sim, clock, "r1", hook=stale_hook)  # noqa: SLF001
        caplog.clear()
        got = await r.recover_once()
        return sid, op, got, list(caplog.records), tap

    sid, op, got, recs, tap = run(go())
    assert got == 0, got
    assert tap.names() == [GW_R, GW_L] and cp6._is_stale(tap.log[1].result), tap.names()  # noqa: SLF001
    row = v.op_row(install, op)
    assert (row["state"], row["response_json"]) == ("INTENT", None), row
    v.assert_items(install, sid, set())
    _check(recs, [e5(op, "LEASE_STALE", "RECOVERY"), e9(op, "STOPPED")], ids={op},
           forbidden=_forbidden(install, sim))


# --- LG-6: request-path non-commit exits -----------------------------------------------------


def test_vb1_cp7_lg6a_stale_lease_d1(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                     caplog: pytest.LogCaptureFixture) -> None:
    """LG-6a (CP6 D1-TERM rig): w1 held at before_lease_check, r9 takes the lease and finalizes
    through the real F-unres; on release w1's L is stale -> E5 LEASE_STALE REQUEST, then the D1
    replay read; no E3 / E4. Terminal: reply 200 == r9's stored bytes, no book call."""
    caplog.set_level(logging.DEBUG)

    async def go() -> tuple[Any, Any, list[logging.LogRecord]]:
        d = await cp6._d1_setup(install, sim, clock, terminal=True)  # noqa: SLF001
        try:
            caplog.clear()
            d.p.release("before_lease_check")
            reply = await cp6._finish(d.task)  # noqa: SLF001
            recs = list(caplog.records)
        finally:
            await cp6._d1_cleanup(d)  # noqa: SLF001
        return d, reply, recs

    d, reply, recs = run(go())
    assert (reply.status, reply.body) == (200, d.stored), reply
    assert sim.calls["book"] == 0
    assert v.op_row(install, d.op)["state"] == "UNRESOLVED"
    _check(recs, [e5(d.op, "LEASE_STALE")], ids={d.op}, forbidden=_forbidden(install, sim))


def test_vb1_cp7_lg6b_lease_failed(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                   caplog: pytest.LogCaptureFixture) -> None:
    """LG-6b: a TEST-SIDE wrapper raises a non-stale error (08006) on m05_vb_lease_check call 1
    -> E5 LEASE_FAILED REQUEST, no E3 / E4; reply 503 TEMPORARILY_UNAVAILABLE. Terminal: op
    INTENT with no response, session BOOKING, no adapter book call, no B2."""
    caplog.set_level(logging.DEBUG)
    _add_sentinel(sim)
    svc = v.service(install, sim, clock)

    async def go() -> tuple[str, dict[str, Any], Any, list[logging.LogRecord], _RaiseBefore]:
        sid = await _verified_s(svc)
        o = await offer(svc, sid)
        wrapper = _wrap(svc, GW_L, {1})
        caplog.clear()
        reply = await book(svc, sid, o)
        return sid, o, reply, list(caplog.records), wrapper

    sid, o, reply, recs, wrapper = run(go())
    assert (reply.status, body(reply)["kind"]) == (503, "TEMPORARILY_UNAVAILABLE"), reply
    assert wrapper.raised() == [GW_L] and GW_B2 not in wrapper.counts, wrapper.log
    op = v.op_id_of(install, sid, "op-1")
    row = v.op_row(install, op)
    assert (row["state"], row["response_json"]) == ("INTENT", None), row
    v.assert_session(install, sid, status="BOOKING", failures=0)
    assert sim.calls["book"] == 0
    _check(recs, [e5(op, "LEASE_FAILED")], ids={op},
           forbidden=_forbidden(install, sim, handles=[o["handle"]]))


async def _stale_b2(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                    caplog: pytest.LogCaptureFixture, lr: str) -> dict[str, Any]:
    """The CP6 STALE-B2 rig (REJECTED, athena): w1 held at after_book_return, r9 takes the lease
    (terminal / fault: r9 also finalizes through the real F-unres); THE step is the release."""
    p = v.Pauses()
    s1 = v.service(install, sim, clock, "w1", p)
    sid = await base.verified(s1)
    o = await offer(s1, sid)
    cp6._arm_kind(sim, "REJECTED")  # noqa: SLF001
    tap = cp6._tap(s1, cp6._fail(GW_LR) if lr == "fault" else None)  # noqa: SLF001
    p.hold("after_book_return")
    task = asyncio.create_task(book(s1, sid, o))
    try:
        await cp6._reach(p, "after_book_return", task)  # noqa: SLF001
        op = v.op_id_of(install, sid, "op-1")
        cp6._take_lease(install, op, clock)  # noqa: SLF001
        stored = cp6._funres_as(install, op, "r9", clock) if lr != "non_terminal" else None  # noqa: SLF001
        n = len(tap.log)
        caplog.clear()
        p.release("after_book_return")
        reply = await cp6._finish(task)  # noqa: SLF001
        recs = list(caplog.records)
    finally:
        with contextlib.suppress(KeyError):
            p.release("after_book_return")
        await v.settle(task)
    return {"sid": sid, "op": op, "o": o, "stored": stored, "reply": reply, "recs": recs,
            "names": [c.gateway for c in tap.since(n)]}


def _assert_stale_b2_terminal(install: v.VB1Install, sim: Any, r: dict[str, Any],
                              lr: str) -> None:
    """The CP6 STALE-B2 terminal pins: [B2, LR] after release; terminal -> the stored bytes,
    otherwise PENDING_CONFIRMATION; one PENDING REJECTED observation unless LR failed."""
    assert r["names"] == [GW_B2, GW_LR], r["names"]
    if lr == "terminal":
        assert (r["reply"].status, r["reply"].body) == (200, r["stored"]), r["reply"]
    else:
        assert cp6._kind_of(r["reply"]) == (200, "PENDING_CONFIRMATION"), r["reply"]  # noqa: SLF001
    got = [(o["kind"], o["status"]) for o in cp6._obs(install, r["op"])]  # noqa: SLF001
    assert got == ([] if lr == "fault" else [("REJECTED", "PENDING")]), got
    assert sim.calls["book"] == 1


def test_vb1_cp7_lg6c_stale_b2(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                               caplog: pytest.LogCaptureFixture) -> None:
    """LG-6c (CP6 STALE-B2 rig, non_terminal): B2 refused P0003 -> E5 B2_STALE REQUEST then E8
    (LR, NON_TERMINAL); no E3 / E4 / E6."""
    caplog.set_level(logging.DEBUG)
    r = run(_stale_b2(install, sim, clock, caplog, "non_terminal"))
    _assert_stale_b2_terminal(install, sim, r, "non_terminal")
    op = r["op"]
    _check(r["recs"], [e5(op, "B2_STALE"), e8(op, "NON_TERMINAL")], ids={op},
           forbidden=_forbidden(install, sim, handles=[r["o"]["handle"]]))


@pytest.mark.parametrize("kind", ["BOOKED", "REJECTED"])
def test_vb1_cp7_lg6d_b2_exhausted(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                   kind: str, caplog: pytest.LogCaptureFixture) -> None:
    """LG-6d: a TEST-SIDE wrapper raises a non-stale error on m05_vb_book_record attempts 1-3
    -> E5 B2_EXHAUSTED REQUEST; no E3 / E4. BOOKED: nothing else (no LR). REJECTED (a
    definitive result, CP6 EXH-B2 'LR first, then 503'): then E8 NON_TERMINAL. Terminal: 503,
    op INTENT with no response, session BOOKING; one PENDING observation for REJECTED only."""
    caplog.set_level(logging.DEBUG)
    _add_sentinel(sim)
    svc = v.service(install, sim, clock)

    async def go() -> tuple[str, dict[str, Any], Any, list[logging.LogRecord], _RaiseBefore]:
        sid = await _verified_s(svc)
        o = await offer(svc, sid)
        if kind == "REJECTED":
            sim.arm("validation_error")
        wrapper = _wrap(svc, GW_B2, {1, 2, 3})
        caplog.clear()
        reply = await book(svc, sid, o)
        return sid, o, reply, list(caplog.records), wrapper

    sid, o, reply, recs, wrapper = run(go())
    assert (reply.status, body(reply)["kind"]) == (503, "TEMPORARILY_UNAVAILABLE"), reply
    assert wrapper.raised() == [GW_B2] * 3, wrapper.log
    op = v.op_id_of(install, sid, "op-1")
    row = v.op_row(install, op)
    assert (row["state"], row["response_json"]) == ("INTENT", None), row
    v.assert_session(install, sid, status="BOOKING", failures=0)
    got = [(x["kind"], x["status"]) for x in cp6._obs(install, op)]  # noqa: SLF001
    assert got == ([("REJECTED", "PENDING")] if kind == "REJECTED" else []), got
    assert sim.calls["book"] == 1
    want = [e5(op, "B2_EXHAUSTED")] + ([e8(op, "NON_TERMINAL")] if kind == "REJECTED" else [])
    _check(recs, want, ids={op}, forbidden=_forbidden(install, sim, handles=[o["handle"]]))


@pytest.mark.parametrize("finalizer", ["f_ok", "f_unres"])
def test_vb1_cp7_lg6e_finalize_stale(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                     finalizer: str, caplog: pytest.LogCaptureFixture) -> None:
    """LG-6e (CP5 F-STALE rig): held at before_finalize, another worker takes the lease (owner
    seam); the finalizer is refused P0003 -> E6 (MATCH / NOT_APPOINTMENT for readback_fail),
    then E5 FINALIZE_STALE REQUEST; no E3. THE step is the whole book call (E6 precedes the
    pause). Terminal: 200 PENDING_CONFIRMATION, op WRITTEN with no response, session BOOKING,
    no item, no retry."""
    caplog.set_level(logging.DEBUG)
    p = v.Pauses()
    s1 = v.service(install, sim, clock, "w1", p)

    async def go() -> tuple[str, Any, list[logging.LogRecord]]:
        sid = await base.verified(s1)
        o = await offer(s1, sid)
        if finalizer == "f_unres":
            sim.arm("readback_fail")
        p.hold("before_finalize")
        caplog.clear()
        task = asyncio.create_task(book(s1, sid, o))
        try:
            await asyncio.wait_for(p.reached("before_finalize"), cp5.BOUND)
            cp5._stale(install, v.op_id_of(install, sid, "op-1"))  # noqa: SLF001
            p.release("before_finalize")
            done, _p = await asyncio.wait({task}, timeout=cp5.BOUND)
            assert task in done, "the booking did not finish"
            return sid, task.result(), list(caplog.records)
        finally:
            with contextlib.suppress(KeyError):
                p.release("before_finalize")
            await v.settle(task)

    sid, reply, recs = run(go())
    assert (reply.status, body(reply)["kind"]) == (200, "PENDING_CONFIRMATION"), reply
    op = v.op_id_of(install, sid, "op-1")
    row = v.op_row(install, op)
    assert (row["state"], row["response_json"]) == ("WRITTEN", None), row
    v.assert_session(install, sid, status="BOOKING", failures=0)
    v.assert_items(install, sid, set())
    assert "before_finalize_retry" not in p.seen and sim.calls["book"] == 1
    result = "MATCH" if finalizer == "f_ok" else "NOT_APPOINTMENT"
    _check(recs, [e6(op, result), e5(op, "FINALIZE_STALE")], ids={op},
           forbidden=_forbidden(install, sim))


def test_vb1_cp7_lg6f_finalize_exhausted(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                         caplog: pytest.LogCaptureFixture) -> None:
    """LG-6f (CP5 F-UNRES-EXH rig): readback_fail and the F-unres item seam armed through
    attempt 3 -> E6 NOT_APPOINTMENT, E5 FINALIZE_EXHAUSTED REQUEST; no E3. Terminal: 503, op
    WRITTEN with no response, session BOOKING, no item, two before_finalize_retry, one book and
    one read-back."""
    caplog.set_level(logging.DEBUG)
    _add_sentinel(sim)
    p = v.Pauses()
    s1 = v.service(install, sim, clock, "w1", p)

    def arm() -> None:
        sim.arm("readback_fail")
        v.set_hook(install, GW_FUNRES, 3)

    sid, o, reply, recs, _calls = run(_book_step(s1, caplog, [], arm))
    assert (reply.status, body(reply)["kind"]) == (503, "TEMPORARILY_UNAVAILABLE"), reply
    op = v.op_id_of(install, sid, "op-1")
    row = v.op_row(install, op)
    assert (row["state"], row["response_json"], row["terminal_at"]) == ("WRITTEN", None, None)
    v.assert_session(install, sid, status="BOOKING", failures=0)
    v.assert_items(install, sid, set())
    assert p.seen.count("before_finalize_retry") == 2, p.seen
    assert (sim.calls["book"], sim.calls["get_appointment"]) == (1, 1), dict(sim.calls)
    _check(recs, [e6(op, "NOT_APPOINTMENT"), e5(op, "FINALIZE_EXHAUSTED")], ids={op},
           forbidden=_forbidden(install, sim, handles=[o["handle"]]))


# --- LG-7: late observations ---------------------------------------------------------------------


@pytest.mark.parametrize("lr", ["terminal", "non_terminal", "fault"])
def test_vb1_cp7_lg7_late_receive(install: v.VB1Install, sim: Any, clock: v.FakeClock, lr: str,
                                  caplog: pytest.LogCaptureFixture) -> None:
    """LG-7 LR (CP6 STALE-B2 rig): after E5 B2_STALE the LR result is logged as E8 TERMINAL
    (r9 finalized), NON_TERMINAL, or LR_FAILED (CP6 tap fails LR); E8 has NO obs_id field."""
    caplog.set_level(logging.DEBUG)
    r = run(_stale_b2(install, sim, clock, caplog, lr))
    _assert_stale_b2_terminal(install, sim, r, lr)
    op = r["op"]
    result = {"terminal": "TERMINAL", "non_terminal": "NON_TERMINAL", "fault": "LR_FAILED"}[lr]
    _check(r["recs"], [e5(op, "B2_STALE"), e8(op, result)], ids={op},
           forbidden=_forbidden(install, sim, handles=[r["o"]["handle"]]))


#: evidence -> (observation kind, ref source, simulator fault before the sweep, disposition,
#:              item reason or None); every case on a FAILED op (validation_error)
_EVIDENCE: Final[dict[str, tuple[str, str, str | None, str, str | None]]] = {
    "MATCHED_ACTIVE": ("BOOKED", "external", None, "LATE_WRITE", "late_write_after_resolution"),
    "MISMATCH": ("BOOKED", "external", "readback_mismatch:provider", "LATE_WRITE",
                 "late_write_after_resolution"),
    "INACTIVE": ("BOOKED", "external", "readback_inactive", "LATE_WRITE",
                 "late_write_after_resolution"),
    "UNKNOWN": ("BOOKED", "external", "readback_fail", "LATE_WRITE",
                "late_write_after_resolution"),
    "NOT_FOUND": ("BOOKED", "absent", None, "LATE_WRITE", "late_write_after_resolution"),
    "NOT_RUN": ("UNKNOWN", "none", None, "NO_INFO", None),
}


@pytest.mark.parametrize("evidence", list(_EVIDENCE))
def test_vb1_cp7_lg7_sweep_late_processed_evidence(install: v.VB1Install, sim: Any,
                                                   clock: v.FakeClock, evidence: str,
                                                   caplog: pytest.LogCaptureFixture) -> None:
    """LG-7 PROCESSED per evidence kind (T64 / T65 rigs): a FAILED op (validation_error), one
    LR as the origin worker (BOOKED with the ref of a real active appointment of the session
    patient, a ref the simulator does not know, or an UNKNOWN result); THE step is one
    sweep_late: E10 obs_id == the observation row, evidence, PROCESSED; then E11 LATE count 1
    DRAINED. Terminal: the observation PROCESSED with that evidence and disposition, the item
    of the rule."""
    caplog.set_level(logging.DEBUG)
    kind, source, fault, disposition, item = _EVIDENCE[evidence]

    async def go() -> tuple[str, str, str | None, int, list[logging.LogRecord]]:
        w1 = v.service(install, sim, clock, "w1")
        sid = await base.verified(w1)
        o = await offer(w1, sid)
        sim.arm("validation_error")
        await book(w1, sid, o)
        op = v.op_id_of(install, sid, "op-1")
        ref: str | None = None
        if source == "external":
            ref = sim.external_book(A, "SLOT-NY-0001", "P1").appointment_ref
        elif source == "absent":
            ref = "APPT-LATE-NOT-FOUND"
        out = v.gw(install, "late_receive", {"clinic_id": A, "session_id": sid, "op_id": op,
                                             "worker_id": "w1", "kind": kind,
                                             "appointment_ref": ref, "now": w.iso(clock.now)})
        assert out["outcome"] == "success", out
        if fault is not None:
            sim.arm(fault)
        sw = v.sweepers(install, sim, clock, "s1")
        caplog.clear()
        done = await sw.sweep_late()
        return sid, op, ref, done, list(caplog.records)

    sid, op, ref, done, recs = run(go())
    assert done == 1, done
    (obs,) = cp6._obs(install, op)  # noqa: SLF001
    assert (obs["status"], obs["evidence"], obs["disposition"]) == (
        "PROCESSED", evidence, disposition), obs
    items: set[tuple[str, str]] = set()
    if item is not None:
        assert ref is not None
        items = {(item, ref)}
    v.assert_items(install, sid, items)
    _check(recs, [e10(str(obs["obs_id"]), evidence, "PROCESSED"), e11("LATE", 1, "DRAINED")],
           ids={str(obs["obs_id"])}, forbidden=_forbidden(install, sim))


@pytest.mark.parametrize("at", ["lease_check", "finish"])
def test_vb1_cp7_lg7_sweep_late_stale(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                      at: str, caplog: pytest.LogCaptureFixture) -> None:
    """LG-7 LEASE_STALE / FINISH_STALE (CP6 SW-LATE-STALE rig): the claimed BOOKED observation's
    lease is given to s9 at the pause before its late lease check (-> E10 NOT_RUN LEASE_STALE,
    no read) or before LP-finish (-> E10 NOT_FOUND FINISH_STALE, one read); the pass continues:
    E10 for the UNKNOWN observation NOT_RUN PROCESSED; E11 LATE count 1 DRAINED. Terminal as
    the CP6 row. The evidence on a lease-check exit is the not-yet-computed NOT_RUN."""
    caplog.set_level(logging.DEBUG)
    sid, op = cp6._own_terminal(install, "UNRESOLVED", None)  # noqa: SLF001
    o1 = cp6._own_obs(install, sid, op, "BOOKED", "APPT-SW-1", NOW - timedelta(minutes=10))  # noqa: SLF001
    o2 = cp6._own_obs(install, sid, op, "UNKNOWN", None, NOW - timedelta(minutes=9))  # noqa: SLF001
    point = "late_between_claim_and_finish" if at == "lease_check" else "late_before_finish"
    stolen: list[Any] = []

    def steal() -> None:
        if not stolen:
            stolen.extend(cp6._owner(install, "UPDATE {schema}.m05_vb_late_observations SET"  # noqa: SLF001
                                     " lease_owner = 's9' WHERE obs_id = %s AND lease_owner ="
                                     " 's1' AND status = 'PENDING' RETURNING obs_id", (o1,)))

    p = v.Pauses()
    p.on(point, steal)
    sw, _tap = cp6._sweeper(install, sim, clock, p)  # noqa: SLF001
    caplog.clear()
    done = run(sw.sweep_late())
    recs = list(caplog.records)
    assert done == 1 and len(stolen) == 1, (done, stolen)
    a, b = cp6._one_obs(install, o1), cp6._one_obs(install, o2)  # noqa: SLF001
    assert (a["status"], a["attempts"], a["lease_owner"]) == ("PENDING", 1, "s9"), a
    assert (b["status"], b["disposition"]) == ("PROCESSED", "NO_INFO"), b
    assert sim.calls["get_appointment"] == (0 if at == "lease_check" else 1), dict(sim.calls)
    v.assert_items(install, sid, set())
    first = (e10(o1, "NOT_RUN", "LEASE_STALE") if at == "lease_check"
             else e10(o1, "NOT_FOUND", "FINISH_STALE"))
    _check(recs, [first, e10(o2, "NOT_RUN", "PROCESSED"), e11("LATE", 1, "DRAINED")],
           ids={o1, o2}, forbidden=_forbidden(install, sim))


def test_vb1_cp7_lg7_sweep_late_item_fault(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                           caplog: pytest.LogCaptureFixture) -> None:
    """LG-7 ITEM_FAULT (CP6 SW-LATE-FAULT rig): the BOOKED observation's LP-finish hits the item
    seam (attempt 1) -> E10 NOT_FOUND ITEM_FAULT; the pass continues: E10 UNKNOWN NOT_RUN
    PROCESSED; E11 LATE count 1 DRAINED. Terminal as the CP6 row."""
    caplog.set_level(logging.DEBUG)
    sid, op = cp6._own_terminal(install, "UNRESOLVED", None)  # noqa: SLF001
    o1 = cp6._own_obs(install, sid, op, "BOOKED", "APPT-SW-1", NOW - timedelta(minutes=10))  # noqa: SLF001
    o2 = cp6._own_obs(install, sid, op, "UNKNOWN", None, NOW - timedelta(minutes=9))  # noqa: SLF001
    v.set_hook(install, GW_LF, 1)
    sw, _t = cp6._sweeper(install, sim, clock)  # noqa: SLF001
    caplog.clear()
    done = run(sw.sweep_late())
    recs = list(caplog.records)
    assert done == 1, done
    a, b = cp6._one_obs(install, o1), cp6._one_obs(install, o2)  # noqa: SLF001
    assert (a["status"], a["attempts"], a["lease_owner"], a["lease_until"]) == (
        "PENDING", 1, "s1", NOW + timedelta(seconds=30)), a
    assert (b["status"], b["disposition"]) == ("PROCESSED", "NO_INFO"), b
    v.assert_items(install, sid, set())
    _check(recs, [e10(o1, "NOT_FOUND", "ITEM_FAULT"), e10(o2, "NOT_RUN", "PROCESSED"),
                  e11("LATE", 1, "DRAINED")], ids={o1, o2}, forbidden=_forbidden(install, sim))


@pytest.mark.parametrize("at", ["lease_check", "finish"])
def test_vb1_cp7_lg7_sweep_late_error_end(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                          at: str, caplog: pytest.LogCaptureFixture) -> None:
    """LG-7 ERROR_END: a TEST-SIDE wrapper raises a non-stale error (08006) on the first
    m05_vb_late_lease_check (the claimed observation is BOOKED) or the first m05_vb_late_finish
    (CP6 SW-LATE-FINERR rig) -> E10 NOT_RUN ERROR_END, then E11 LATE count 0 ERROR; no further
    claim. Terminal: returns 0, the claimed observation keeps its claim (attempts 1, s1), the
    other is untouched."""
    caplog.set_level(logging.DEBUG)
    sid, op = cp6._own_terminal(install, "UNRESOLVED", None)  # noqa: SLF001
    first_kind, first_ref = ("BOOKED", "APPT-SW-1") if at == "lease_check" else ("UNKNOWN", None)
    o1 = cp6._own_obs(install, sid, op, first_kind, first_ref, NOW - timedelta(minutes=10))  # noqa: SLF001
    o2 = cp6._own_obs(install, sid, op, "CONFLICT", None, NOW - timedelta(minutes=9))  # noqa: SLF001
    sw = v.sweepers(install, sim, clock, "s1")
    wrapper = _wrap(sw, GW_LLC if at == "lease_check" else GW_LF, {1})
    caplog.clear()
    done = run(sw.sweep_late())
    recs = list(caplog.records)
    assert done == 0, done
    assert wrapper.counts[GW_LC] == 1 and len(wrapper.raised()) == 1, wrapper.log
    a, b = cp6._one_obs(install, o1), cp6._one_obs(install, o2)  # noqa: SLF001
    assert (a["status"], a["attempts"], a["lease_owner"]) == ("PENDING", 1, "s1"), a
    assert (b["status"], b["attempts"], b["lease_owner"]) == ("PENDING", 0, None), b
    assert sim.calls["get_appointment"] == 0, dict(sim.calls)
    _check(recs, [e10(o1, "NOT_RUN", "ERROR_END"), e11("LATE", 0, "ERROR")], ids={o1, o2},
           forbidden=_forbidden(install, sim))


def test_vb1_cp7_lg7_sweep_late_aged(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                     caplog: pytest.LogCaptureFixture) -> None:
    """LG-7 aged (CP6 SW-LATE-GAUGE semantics): one BOOKED observation 20 min old whose
    LP-finish hits the item seam stays PENDING and aged -> E10 NOT_FOUND ITEM_FAULT, then E11
    LATE count 0 DRAINED and E12 count == `health_metrics()` == 1 (E11 / E12 order not
    pinned by the design)."""
    from haloflow.m05.vb_booking import LATE_PENDING_AGED_METRIC

    caplog.set_level(logging.DEBUG)
    sid, op = cp6._own_terminal(install, "UNRESOLVED", None)  # noqa: SLF001
    o1 = cp6._own_obs(install, sid, op, "BOOKED", "APPT-SW-A", NOW - timedelta(minutes=20))  # noqa: SLF001
    v.set_hook(install, GW_LF, 1)
    sw = v.sweepers(install, sim, clock, "s1")

    async def go() -> tuple[int, list[logging.LogRecord], int]:
        caplog.clear()
        done = await sw.sweep_late()
        recs = list(caplog.records)
        return done, recs, (await sw.health_metrics())[LATE_PENDING_AGED_METRIC]

    done, recs, gauge = run(go())
    assert (done, gauge) == (0, 1), (done, gauge)
    assert cp6._one_obs(install, o1)["status"] == "PENDING"  # noqa: SLF001
    _check(recs, [e10(o1, "NOT_FOUND", "ITEM_FAULT"), e11("LATE", 0, "DRAINED"), e12(gauge)],
           ids={o1}, forbidden=_forbidden(install, sim), unordered_tail=2)


# --- LG-8: sweep pass matrix ---------------------------------------------------------------------

_SWEEP_GW: Final = {"ABANDON": GW_SA, "HANDOFF": GW_SH, "LATE": GW_LC}


@pytest.mark.parametrize(("sweep", "ended"), [
    pytest.param(s, e, id=f"{s.lower()}-{e.lower()}")
    for s in ("ABANDON", "HANDOFF", "LATE") for e in ("DRAINED", "ERROR", "BOUND")])
def test_vb1_cp7_lg8_sweep_pass(install: v.VB1Install, sim: Any, clock: v.FakeClock, sweep: str,
                                ended: str, caplog: pytest.LogCaptureFixture,
                                monkeypatch: pytest.MonkeyPatch) -> None:
    """LG-8: for each sweep, DRAINED (2 candidates -> count 2), ERROR (3 candidates, a TEST-SIDE
    wrapper raises on the 2nd claim / sweep call -> count 1), BOUND (`_SWEEP_MAX` patched to 2,
    3 candidates -> count 2). Returned value == E11 count == the expected number; LATE also
    logs one E10 PROCESSED per committed observation (claim order = received_at). Terminal:
    exactly `count` candidates changed (ABANDONED / staff item / PROCESSED), the rest not."""
    from haloflow.m05 import vb_booking

    caplog.set_level(logging.DEBUG)
    n = 2 if ended == "DRAINED" else 3
    expected = 1 if ended == "ERROR" else 2
    if ended == "BOUND":
        monkeypatch.setattr(vb_booking, "_SWEEP_MAX", 2)
    keys: list[str] = []
    sid = op = ""
    if sweep == "ABANDON":
        keys = [cp6._own_session(install, "VERIFIED", clock.now - timedelta(minutes=40 + i))  # noqa: SLF001
                for i in range(n)]
    elif sweep == "HANDOFF":
        svc = v.service(install, sim, clock)

        async def sessions() -> list[str]:
            return [await base.verified(svc) for _ in range(n)]

        keys = run(sessions())
        for s in keys:
            out = v.as_role(install, v.OWNER, "UPDATE {schema}.m05_vb_call_sessions SET"
                            " handoff_reasons = ARRAY['staff_request'] WHERE session_id = %s"
                            " AND status = 'VERIFIED' RETURNING 1", (s,))
            assert out == {"outcome": "success", "rows": [(1,)]}, out
    else:
        sid, op = cp6._own_terminal(install, "UNRESOLVED", None)  # noqa: SLF001
        # distinct kinds: one delivery per (op, kind, ref) is unique; none needs an item
        keys = [cp6._own_obs(install, sid, op, k, None, NOW - timedelta(minutes=10 - i))  # noqa: SLF001
                for i, k in enumerate(("UNKNOWN", "CONFLICT", "REJECTED")[:n])]
    sw = v.sweepers(install, sim, clock, "s1")
    wrapper = _wrap(sw, _SWEEP_GW[sweep], {2} if ended == "ERROR" else ())
    method = {"ABANDON": sw.sweep_abandon, "HANDOFF": sw.sweep_handoff,
              "LATE": sw.sweep_late}[sweep]
    caplog.clear()
    done = run(method())
    recs = list(caplog.records)
    assert done == expected, (done, expected)
    assert wrapper.raised() == ([_SWEEP_GW[sweep]] if ended == "ERROR" else []), wrapper.log
    want: list[Ev] = []
    if sweep == "ABANDON":
        status = [cp6._session_full(install, s)["status"] for s in keys]  # noqa: SLF001
        assert sorted(status) == sorted(["ABANDONED"] * expected
                                        + ["VERIFIED"] * (n - expected)), status
        ids: set[str] = set()
    elif sweep == "HANDOFF":
        with_item = [s for s in keys if v.items(install, s) == {("staff_request", "")}]
        assert len(with_item) == expected, with_item
        ids = set()
    else:
        rows = [cp6._one_obs(install, o) for o in keys]  # noqa: SLF001
        assert [r["status"] for r in rows] == ["PROCESSED"] * expected + ["PENDING"] * (
            n - expected), rows
        want = [e10(o, "NOT_RUN", "PROCESSED") for o in keys[:expected]]
        ids = set(keys)
    _check(recs, [*want, e11(sweep, expected, ended)], ids=ids,
           forbidden=_forbidden(install, sim))


# --- LG-9: request refusals ----------------------------------------------------------------------


@pytest.mark.parametrize("case", ["wrong_token", "foreign_line", "foreign_session",
                                  "sentinel_error"])
def test_vb1_cp7_lg9_refusal(install: v.VB1Install, sim: Any, clock: v.FakeClock, case: str,
                             caplog: pytest.LogCaptureFixture) -> None:
    """LG-9: wrong token (401 UNAUTHENTICATED), foreign line (403 LINE_NOT_PERMITTED), foreign
    session (404 SESSION_NOT_FOUND) -> E2 with the mapped kind, sqlstate P0002, error_class
    GATEWAY. sentinel_error: a TEST-SIDE wrapper raises `SentinelZqx` (sqlstate "P1555", a
    message with sentinels) on m05_vb_session_open -> 503 and E2 TEMPORARILY_UNAVAILABLE /
    OTHER / GATEWAY. No sentinel, class name or unknown SQLSTATE anywhere. Terminal as T01 /
    T02b / T03: no session created (the foreign one unchanged)."""
    from haloflow.m05.vb_booking import Auth

    caplog.set_level(logging.DEBUG)
    svc = v.service(install, sim, clock)
    bad_sha = v.sha("vb1-cp7-not-a-token")

    async def go() -> tuple[Any, list[logging.LogRecord], str | None]:
        other: str | None = None
        if case == "foreign_session":
            other = await base.opened(svc, v.auth("CRED-B", "LINE-B1"))
        if case == "sentinel_error":
            _wrap(svc, GW_OPEN, {1}, lambda: SentinelZqx(ERR_SQLSTATE, ERR_MESSAGE))
        caplog.clear()
        if case == "wrong_token":
            reply = await svc.open_session(Auth(bad_sha, "LINE-A1"), "call-lg9")
        elif case == "foreign_line":
            reply = await svc.open_session(Auth(v.sha(v.TOKENS["CRED-A"]), "LINE-B1"), "call-lg9")
        elif case == "foreign_session":
            assert other is not None
            reply = await svc.identify(v.auth(), other, SENTINEL["phone"])
        else:
            reply = await svc.open_session(v.auth(), "call-lg9")
        return reply, list(caplog.records), other

    reply, recs, other = run(go())
    want_reply = {"wrong_token": (401, "UNAUTHENTICATED"),
                  "foreign_line": (403, "LINE_NOT_PERMITTED"),
                  "foreign_session": (404, "SESSION_NOT_FOUND"),
                  "sentinel_error": (503, "TEMPORARILY_UNAVAILABLE")}[case]
    assert (reply.status, body(reply)["kind"]) == want_reply, reply
    if other is not None:
        assert base.sessions_count(install) == 1
        v.assert_session(install, other, status="OPEN")
    else:
        assert base.sessions_count(install) == 0
    sqlstate = "OTHER" if case == "sentinel_error" else "P0002"
    forbidden = _forbidden(install, sim, extra={
        "bad_token_sha256": bad_sha, "err_sqlstate": ERR_SQLSTATE, "err_message": ERR_MESSAGE,
        "err_name": "SyntheticSentinelZqx", "err_class": "SentinelZqx",
        "err_dob": "19660606"})
    _check(recs, [e2(want_reply[1], sqlstate)], forbidden=forbidden)


# --- LG-10: ingress rejections and the fail-closed service error -------------------------------


class _FakeService:
    """TEST-SIDE FAKE for LG-10 (no database): every service method records its route and
    raises `error` (None: the method must not be reached at all)."""

    def __init__(self, error: BaseException | None) -> None:
        self.error = error
        self.called: list[str] = []

    def __getattr__(self, name: str) -> Any:
        async def method(*_args: Any, **_kwargs: Any) -> Any:
            self.called.append(name)
            if self.error is None:
                raise AssertionError("the service must not be reached")
            raise self.error
        return method


_LG10: Final[dict[str, tuple[str, bytes, BaseException | None, int, str]]] = {
    "route_unknown": ("no-such-route", json.dumps({"provider_call_id": CALL_SENTINEL}).encode(),
                      None, 404, "ROUTE_UNKNOWN"),
    "body_too_large": ("session", json.dumps({"provider_call_id": CALL_SENTINEL
                                              + "x" * (BODY_CAP + 1)}).encode(),
                       None, 413, "BODY_TOO_LARGE"),
    "bad_json": ("session", b'{"provider_call_id": "' + CALL_SENTINEL.encode(), None, 400,
                 "BAD_REQUEST"),
    "not_implemented": ("session", json.dumps({"provider_call_id": CALL_SENTINEL}).encode(),
                        NotImplementedError("VB1 skeleton"), 503, "SERVICE_ERROR"),
    "runtime_error": ("session", json.dumps({"provider_call_id": CALL_SENTINEL}).encode(),
                      RuntimeError(ERR_MESSAGE), 503, "SERVICE_ERROR"),
}


@pytest.mark.parametrize("case", list(_LG10))
def test_vb1_cp7_lg10_ingress(case: str, caplog: pytest.LogCaptureFixture) -> None:
    """LG-10: unknown route -> 404 E1 ROUTE_UNKNOWN; oversized -> 413 E1 BODY_TOO_LARGE; bad
    JSON -> 400 E1 BAD_REQUEST (the service is never reached); a service raising
    NotImplementedError, or RuntimeError with a sentinel message -> exactly 503
    {"kind":"TEMPORARILY_UNAVAILABLE"} (the 501 handler is gone: fail closed) and E1
    SERVICE_ERROR. No body value, sentinel or exception text in any record."""
    caplog.set_level(logging.DEBUG)
    route, raw, error, status, reason = _LG10[case]
    fake = _FakeService(error)
    app = FastAPI()
    from haloflow.synthetic.vb_wiring import create_vb_ingress_router

    app.include_router(create_vb_ingress_router(fake))

    async def go() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://vb1.test") as c:
            return await c.post(f"{PREFIX}/{route}", content=raw,
                                headers=http.headers("CRED-A", "LINE-A1"))

    caplog.clear()
    resp = run(go())
    recs = list(caplog.records)
    assert resp.status_code == status, f"status {resp.status_code} != {status}: {resp.text}"
    if error is None:
        assert fake.called == [], fake.called
    else:
        assert fake.called == ["open_session"], fake.called
        assert resp.content == b'{"kind":"TEMPORARILY_UNAVAILABLE"}', resp.content
    forbidden = _forbidden(None, extra={"err_message": ERR_MESSAGE,
                                        "err_name": "SyntheticSentinelZqx"})
    _check(recs, [e1(reason)], forbidden=forbidden)
