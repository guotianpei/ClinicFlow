"""VB1 CP7a LG-3 attempt-count rows (Codex GREEN review F1, 2026-12-11). SYNTHETIC ONLY.

The frozen LG-3 spy (`test_vb1_cp7_logs_postgres._spy_r10`) records a `_read_back` ->
`r10_match` call only after the real matcher RETURNED. A read-back that calls the matcher for a
non-Appointment and catches the resulting error therefore leaves that spy empty, although the
design (2.5, 5.4) forbids the call. These rows add an ATTEMPT count: the TEST-SIDE wrapper
records the call on ENTRY, before delegating, so an attempt stays observable even when the
caller catches its exception. Results are kept in a separate list and asserted separately.

Additive: the four frozen CP7a files are unchanged; this file reuses their rigs.

Rows (both scheduling profiles):
- A-MATCH: happy book -> ONE attempt (an Appointment), result MATCH; E6 MATCH, E3 FINALIZE_OK.
- A-MISMATCH: readback_mismatch:patient -> ONE attempt, result MISMATCH; E6 MISMATCH, E3 F-unres.
- A-ZERO: readback_fail (not an Appointment) -> ZERO attempts, zero results; E6 NOT_APPOINTMENT,
  E3 F-unres.
- A-UNBOUND (R): read-back after an unbind -> ONE attempt, result UNBOUND; E6 UNBOUND, E3
  F-unres RECOVERY, E9 COMMITTED.
- A-CONTROL (pure, no database): a TEST-SIDE caller named `_read_back` calls the matcher with a
  non-Appointment and catches the error -> the attempt spy records ONE attempt and no result,
  while the frozen result-only spy records nothing (the blind spot this file closes).
"""

from __future__ import annotations

import logging
import sys
from typing import Any

import pytest
import test_vb1_cp5_supplemental_postgres as cp5
import test_vb1_cp6_supplemental_postgres as cp6
import test_vb1_cp7_logs_postgres as lg
import test_vb1_postgres as base
import vb1_support as v

install, sim, clock = base.install, base.sim, base.clock
run, body = base.run, base.body

pytestmark = pytest.mark.postgres

PROFILES = base.PROFILES
READBACK = cp5.READBACK


class _Attempts:
    """TEST-SIDE WRAPPER over `vb_booking.r10_match` (behaviour unchanged): for every call whose
    IMMEDIATE caller frame is `_read_back`, appends the first argument's type name to
    `attempts` BEFORE delegating, then the returned result's value to `results` after it."""

    def __init__(self) -> None:
        self.attempts: list[str] = []
        self.results: list[str] = []

    def clear(self) -> None:
        self.attempts.clear()
        self.results.clear()


def _attempt_spy(monkeypatch: pytest.MonkeyPatch) -> _Attempts:
    from haloflow.m05 import vb_booking

    real = vb_booking.r10_match
    rec = _Attempts()

    def spy(*args: Any, **kwargs: Any) -> Any:
        mine = sys._getframe(1).f_code.co_name == "_read_back"  # noqa: SLF001
        if mine:
            rec.attempts.append(type(args[0]).__name__ if args else "?")
        result = real(*args, **kwargs)
        if mine:
            rec.results.append(str(result.value))
        return result

    monkeypatch.setattr(vb_booking, "r10_match", spy)
    return rec


async def _book(svc: Any, s: Any, caplog: pytest.LogCaptureFixture, rec: _Attempts,
                fault: str | None) -> tuple[str, dict[str, Any], Any, list[logging.LogRecord]]:
    """A sentinel session, an offer, the fault armed on the simulator (if any), then THE step:
    one book call."""
    sid = await lg._verified_s(svc)  # noqa: SLF001
    o = await base.offer(svc, sid)
    if fault is not None:
        s.arm(fault)
    caplog.clear()
    rec.clear()
    reply = await base.book(svc, sid, o)
    return sid, o, reply, list(caplog.records)


@pytest.mark.parametrize("profile", [pytest.param(p, id=p) for p in PROFILES])
def test_vb1_cp7_lg3a_match_one_attempt(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                        profile: str, caplog: pytest.LogCaptureFixture,
                                        monkeypatch: pytest.MonkeyPatch) -> None:
    """A-MATCH: one `_read_back` attempt with an Appointment, result MATCH; OP_BOOKED, op
    VERIFIED, session BOOKED_VERIFIED; E6 MATCH, E3 FINALIZE_OK."""
    caplog.set_level(logging.DEBUG)
    lg._add_sentinel(sim)  # noqa: SLF001
    rec = _attempt_spy(monkeypatch)
    svc = v.service(install, sim, clock)
    sid, o, reply, recs = run(_book(svc, sim, caplog, rec, None))
    assert body(reply)["kind"] == "OP_BOOKED", reply
    ops = v.ops_of(install, sid)
    assert len(ops) == 1 and ops[0]["state"] == "VERIFIED", ops
    v.assert_session(install, sid, status="BOOKED_VERIFIED", failures=0)
    assert rec.attempts == ["Appointment"], f"expected 1 _read_back r10 attempt, got {rec.attempts}"
    assert rec.results == ["MATCH"], f"expected result MATCH, got {rec.results}"
    op = str(ops[0]["op_id"])
    lg._check(recs, [lg.e6(op, "MATCH"), lg.e3(op, "FINALIZE_OK")], ids={op},  # noqa: SLF001
              forbidden=lg._forbidden(install, sim, handles=[o["handle"]]))  # noqa: SLF001


@pytest.mark.parametrize(("profile", "fault"), [
    pytest.param(p, f, id=f"{p}-{f}") for p in PROFILES
    for f in ("readback_mismatch:patient", "readback_fail")])
def test_vb1_cp7_lg3a_read_back_attempts(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                         profile: str, fault: str,
                                         caplog: pytest.LogCaptureFixture,
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """A-MISMATCH / A-ZERO: an Appointment -> ONE attempt (result MISMATCH); readback_fail (not
    an Appointment) -> ZERO attempts and zero results. Terminal state as LG-3 / T22-T23."""
    caplog.set_level(logging.DEBUG)
    lg._add_sentinel(sim)  # noqa: SLF001
    rec = _attempt_spy(monkeypatch)
    svc = v.service(install, sim, clock)
    sid, o, reply, recs = run(_book(svc, sim, caplog, rec, fault))
    op = cp5._assert_unresolved(install, sid, reply, READBACK, written=True)  # noqa: SLF001
    appointment = fault != "readback_fail"
    assert rec.attempts == (["Appointment"] if appointment else []), \
        f"expected {1 if appointment else 0} _read_back r10 attempt(s), got {rec.attempts}"
    assert rec.results == (["MISMATCH"] if appointment else []), \
        f"expected results {['MISMATCH'] if appointment else []}, got {rec.results}"
    result = "MISMATCH" if appointment else "NOT_APPOINTMENT"
    lg._check(recs, [lg.e6(op, result), lg.e3(op, "FINALIZE_UNRESOLVED")], ids={op},  # noqa: SLF001
              forbidden=lg._forbidden(install, sim, handles=[o["handle"]]))  # noqa: SLF001


@pytest.mark.parametrize("profile", [pytest.param(p, id=f"{p}-unbound") for p in PROFILES])
def test_vb1_cp7_lg3a_unbound_one_attempt(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                          profile: str, caplog: pytest.LogCaptureFixture,
                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """A-UNBOUND (R): the LG-3 UNBOUND fixture (w1 dies at after_written, VT-1 unbound, lease
    expired, ELIGIBLE asserted); R's read-back -> ONE attempt, result UNBOUND; recover_once 1,
    op UNRESOLVED, PENDING_STAFF; E6 UNBOUND, E3 F-unres RECOVERY, E9 COMMITTED."""
    caplog.set_level(logging.DEBUG)
    rec = _attempt_spy(monkeypatch)

    async def go() -> tuple[str, str, int, list[logging.LogRecord]]:
        sid, op = await cp6._killed_at(install, sim, clock, "after_written")  # noqa: SLF001
        cp5._set_binding(install, {**cp5._BIND, "visit_types": {"VT-2": "VVT-2"}})  # noqa: SLF001
        clock.advance(seconds=31)
        lg._assert_eligible(install, op, clock)  # noqa: SLF001
        r = v.recovery(install, sim, clock)
        caplog.clear()
        rec.clear()
        got = await r.recover_once()
        return sid, op, got, list(caplog.records)

    sid, op, got, recs = run(go())
    assert got == 1, got
    row = v.op_row(install, op)
    assert row["state"] == "UNRESOLVED" and row["appointment_ref"] is not None, row
    v.assert_session(install, sid, status="PENDING_STAFF", failures=0)
    assert rec.attempts == ["Appointment"], f"expected 1 _read_back r10 attempt, got {rec.attempts}"
    assert rec.results == ["UNBOUND"], f"expected result UNBOUND, got {rec.results}"
    lg._check(recs, [lg.e6(op, "UNBOUND"), lg.e3(op, "FINALIZE_UNRESOLVED", "RECOVERY"),  # noqa: SLF001
                     lg.e9(op, "COMMITTED")], ids={op},
              forbidden=lg._forbidden(install, sim))  # noqa: SLF001


def test_vb1_cp7_lg3a_control_caught_attempt_is_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    """A-CONTROL (pure, no database): a TEST-SIDE caller named `_read_back` calls the matcher
    with a non-Appointment and CATCHES the error. Each spy is installed ALONE (so its caller
    frame is that `_read_back`): the attempt spy records ONE attempt and no result; the frozen
    result-only spy records nothing - the blind spot the attempt count closes."""
    from haloflow.m05 import vb_booking
    from haloflow.m05.vb_contract import Unknown

    raised: list[str] = []

    def _read_back() -> None:  # TEST-SIDE caller: the frame name the spies key on
        try:
            vb_booking.r10_match(Unknown("transport"), binding=None,  # type: ignore[arg-type]
                                 canonical=(), appointment_ref="x")
        except Exception as error:  # noqa: BLE001 - the caught-error shape under test
            raised.append(type(error).__name__)

    with monkeypatch.context() as mp:
        frozen = lg._spy_r10(mp)  # noqa: SLF001
        _read_back()
    assert frozen == [], frozen
    with monkeypatch.context() as mp:
        rec = _attempt_spy(mp)
        _read_back()
    assert raised == ["AttributeError", "AttributeError"], raised
    assert rec.attempts == ["Unknown"], rec.attempts
    assert rec.results == [], rec.results
