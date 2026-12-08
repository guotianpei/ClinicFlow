"""SUPPLEMENTAL CP2 v1r1 evidence (NOT a frozen VB1 test), Codex CP2 review F1 and the digest
paths promised by the CP2 design ruling. SYNTHETIC ONLY.

F1 (v1r5 5.2: H1 precondition ANY session state; 5.3; R9): a staff request after E closed the
session is recorded, H2 / SW handoff create exactly one item, and the terminal outcome
(status, outcome_mode, finalized_at) stays unchanged:
- end-first then H1 (done -> DECLINED, disconnect -> ABANDONED), through the real service;
- H1-first then end (the reason is finalised first; E is a no-op on PENDING_STAFF);
- E and H1 as REAL competing transactions on one session row (RowLockBarrier,
  pg_blocking_pids), both commit orders: the request is never lost;
- duplicate requests after the close: one item;
- H2 item fault after the close: no promise, reason kept, SW handoff recovers one item;
- worker death at `h1_committed` after the close: SW handoff recovers one item.
Digest paths (direct gateway, verify_record): DOB_CHECK with a missing / null / malformed digest
is refused P0001 and writes nothing; a candidate stored without a DOB never verifies; a stale
hint (a second CANDIDATES replaced the first) never verifies with the first digest; CANDIDATES
with a malformed digest is refused.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
import test_vb1_postgres as base
import vb1_support as v
import vb1_world as w

install, sim, clock, svc = base.install, base.sim, base.clock, base.svc
body, run, verified = base.body, base.run, base.verified

pytestmark = pytest.mark.postgres

_TERMINAL = {"done": "DECLINED", "declined": "DECLINED", "disconnect": "ABANDONED"}


def _closed_row(install: v.VB1Install, sid: str) -> tuple[Any, ...]:
    rows = v.q(install, "SELECT status, outcome_mode, finalized_at FROM"
               " {schema}.m05_vb_call_sessions WHERE session_id = %s", (sid,))
    assert len(rows) == 1, rows
    return tuple(rows[0])


async def _killed(coro: Any) -> None:
    try:
        await coro
    except v.WorkerKilled:
        return
    raise AssertionError("the worker was expected to die at its pause point")


# --- F1: end first, then H1 --------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["done", "declined", "disconnect"])
def test_vb1_cp2r1_h1_after_end_records_and_creates_one_item(install: v.VB1Install, svc: Any,
                                                             kind: str) -> None:
    async def go() -> tuple[str, Any, Any, Any]:
        sid = await verified(svc)
        ended = await svc.end(v.auth(), sid, kind)
        assert body(ended)["kind"] == "SESSION_ENDED", ended  # step 1: closed, no promise
        closed = _closed_row(install, sid)
        assert closed[0] == _TERMINAL[kind], closed
        v.assert_items(install, sid, set())
        reply = await svc.handoff(v.auth(), sid, "staff_request")
        return sid, closed, reply, _closed_row(install, sid)

    sid, closed, reply, after = run(go())
    assert body(reply)["kind"] == "HANDOFF", reply  # step 2: promised from the committed item
    v.assert_session(install, sid, status=_TERMINAL[kind])  # nothing pending
    v.assert_items(install, sid, {("staff_request", "")})
    assert after == closed, (closed, after)  # terminal outcome unchanged


def test_vb1_cp2r1_h1_first_then_end(install: v.VB1Install, svc: Any) -> None:
    async def go() -> tuple[str, Any, Any]:
        sid = await verified(svc)
        first = await svc.handoff(v.auth(), sid, "staff_request")
        v.assert_session(install, sid, status="PENDING_STAFF")
        v.assert_items(install, sid, {("staff_request", "")})
        return sid, first, await svc.end(v.auth(), sid, "done")

    sid, first, ended = run(go())
    assert body(first)["kind"] == "HANDOFF", first
    assert body(ended)["kind"] == "HANDOFF", ended  # E is a no-op on the finalised session
    v.assert_session(install, sid, status="PENDING_STAFF")
    v.assert_items(install, sid, {("staff_request", "")})


@pytest.mark.parametrize("order", ["end_first", "h1_first"])
def test_vb1_cp2r1_end_and_h1_race_never_lose_the_request(install: v.VB1Install, sim: Any,
                                                         clock: v.FakeClock,
                                                         order: str) -> None:
    s1, s2 = v.service(install, sim, clock, "w1"), v.service(install, sim, clock, "w2")

    async def go() -> tuple[str, list[Any]]:
        sid = await verified(s1)
        barrier = v.RowLockBarrier(install, sid)
        tasks: list[Any] = []
        try:
            starts = [lambda: s1.end(v.auth(), sid, "done"),
                      lambda: s2.handoff(v.auth(), sid, "staff_request")]
            for n, start in enumerate(starts if order == "end_first" else starts[::-1]):
                tasks.append(asyncio.create_task(start()))
                await barrier.wait_for(n + 1)  # proven blocked in pg_blocking_pids, in order
            assert v.session_row(install, sid)["status"] == "VERIFIED"  # nothing committed yet
            barrier.release()
            return sid, list(await v.settle(*tasks))
        finally:
            barrier.close()

    sid, results = run(go())
    end_reply, h_reply = results if order == "end_first" else results[::-1]
    assert body(h_reply)["kind"] == "HANDOFF", h_reply
    v.assert_items(install, sid, {("staff_request", "")})
    # end first: DECLINED kept; H1 first: H1+H2 finalise PENDING_STAFF, E is then a no-op
    v.assert_session(install, sid, status="DECLINED" if order == "end_first" else "PENDING_STAFF")
    assert body(end_reply)["kind"] in (("SESSION_ENDED",) if order == "end_first"
                                       else ("HANDOFF",)), end_reply


def test_vb1_cp2r1_duplicate_requests_after_close_one_item(install: v.VB1Install,
                                                           svc: Any) -> None:
    async def go() -> tuple[str, list[Any]]:
        sid = await verified(svc)
        await svc.end(v.auth(), sid, "done")
        replies = [await svc.handoff(v.auth(), sid, "staff_request") for _ in range(3)]
        return sid, replies

    sid, replies = run(go())
    assert [body(r)["kind"] for r in replies] == ["HANDOFF"] * 3, replies
    v.assert_items(install, sid, {("staff_request", "")})
    v.assert_session(install, sid, status="DECLINED")


def test_vb1_cp2r1_h2_fault_after_close_then_sweep(install: v.VB1Install, sim: Any,
                                                   clock: v.FakeClock, svc: Any) -> None:
    async def go() -> tuple[str, Any, Any]:
        sid = await verified(svc)
        await svc.end(v.auth(), sid, "disconnect")
        closed = _closed_row(install, sid)
        v.set_hook(install, "m05_vb_handoff_process", 1)
        reply = await svc.handoff(v.auth(), sid, "staff_request")
        assert body(reply)["kind"] == "TEMPORARILY_UNAVAILABLE", reply  # no promise
        v.assert_session(install, sid, status="ABANDONED",
                         pending=frozenset({"staff_request"}))  # the marker is committed
        v.assert_items(install, sid, set())
        v.set_hook(install, "m05_vb_handoff_process", 0)
        swept = await v.sweepers(install, sim, clock).sweep_handoff()
        return sid, closed, swept

    sid, closed, swept = run(go())
    assert swept == 1, swept
    v.assert_session(install, sid, status="ABANDONED")
    v.assert_items(install, sid, {("staff_request", "")})
    assert _closed_row(install, sid) == closed


def test_vb1_cp2r1_end_on_closed_session_settles_a_pending_reason(install: v.VB1Install,
                                                                  svc: Any) -> None:
    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        await svc.end(v.auth(), sid, "done")
        v.set_hook(install, "m05_vb_handoff_process", 1)
        failed = await svc.handoff(v.auth(), sid, "staff_request")
        assert body(failed)["kind"] == "TEMPORARILY_UNAVAILABLE", failed
        v.set_hook(install, "m05_vb_handoff_process", 0)
        return sid, await svc.end(v.auth(), sid, "done")  # a repeated E: H2 now, not ENDED

    sid, again = run(go())
    assert body(again)["kind"] == "HANDOFF", again
    v.assert_session(install, sid, status="DECLINED")
    v.assert_items(install, sid, {("staff_request", "")})


def test_vb1_cp2r1_crash_at_h1_committed_after_close_then_sweep(install: v.VB1Install,
                                                                sim: Any,
                                                                clock: v.FakeClock) -> None:
    pauses = v.Pauses()
    pauses.kill("h1_committed")
    w1 = v.service(install, sim, clock, "w1", pauses)
    w0 = v.service(install, sim, clock, "w0")

    async def go() -> str:
        sid = await verified(w0)
        await w0.end(v.auth(), sid, "done")
        await _killed(w1.handoff(v.auth(), sid, "staff_request"))
        v.assert_session(install, sid, status="DECLINED", pending=frozenset({"staff_request"}))
        v.assert_items(install, sid, set())
        await v.sweepers(install, sim, clock).sweep_handoff()
        return sid

    sid = run(go())
    v.assert_session(install, sid, status="DECLINED")
    v.assert_items(install, sid, {("staff_request", "")})


# --- digest paths of verify_record (direct gateway) --------------------------------------------


@pytest.fixture
def world(install: v.VB1Install) -> w.World:
    return w.build_world(install)


def _verify(world: w.World, result: dict[str, Any]) -> dict[str, Any]:
    return {**w.command(world, "m05_vb_verify_record", v.CLINIC_A), "result": result}


def _malformed(out: dict[str, Any]) -> None:
    assert (out.get("outcome"), out.get("sqlstate"), out.get("message")) == \
        ("error", "P0001", "VB_COMMAND_MALFORMED"), out


_D1, _D2 = "1" * 64, "2" * 64


@pytest.mark.parametrize("result", [{"kind": "DOB_CHECK"}, {"kind": "DOB_CHECK", "digest": None},
                                    {"kind": "DOB_CHECK", "digest": "ABC"},
                                    {"kind": "DOB_CHECK", "digest": "A" * 64},
                                    {"kind": "DOB_CHECK", "digest": 7},
                                    {"kind": "CANDIDATES", "patient_ref": "P1",
                                     "verify_digest": "zz"}],
                         ids=["missing", "null", "short", "uppercase", "number",
                              "candidates-malformed"])
def test_vb1_cp2r1_malformed_digest_refused_no_write(install: v.VB1Install, world: w.World,
                                                     result: dict[str, Any]) -> None:
    w.assert_success(v.gw(install, "verify_record", _verify(world, {
        "kind": "CANDIDATES", "patient_ref": "P1", "verify_digest": _D1})))
    before = {c: w.snapshot(install, c) for c in (v.CLINIC_A, v.CLINIC_B)}
    _malformed(v.gw(install, "verify_record", _verify(world, result)))
    assert {c: w.snapshot(install, c) for c in (v.CLINIC_A, v.CLINIC_B)} == before


def test_vb1_cp2r1_candidate_without_dob_never_verifies(install: v.VB1Install,
                                                        world: w.World) -> None:
    w.assert_success(v.gw(install, "verify_record", _verify(world, {
        "kind": "CANDIDATES", "patient_ref": "P1", "verify_digest": None})))
    value = w.assert_success(v.gw(install, "verify_record", _verify(world, {
        "kind": "DOB_CHECK", "digest": _D1})))
    assert (value["verified"], value["status"]) == (False, "OPEN"), value
    sid = world.clinics[v.CLINIC_A].sessions["open"]
    v.assert_session(install, sid, status="OPEN", pending=frozenset({"verification_failed"}))


def test_vb1_cp2r1_stale_hint_never_verifies(install: v.VB1Install, world: w.World) -> None:
    sid = world.clinics[v.CLINIC_A].sessions["open"]
    for ref, digest in (("P1", _D1), ("P2", _D2)):  # the second lookup replaces the hint
        w.assert_success(v.gw(install, "verify_record", _verify(world, {
            "kind": "CANDIDATES", "patient_ref": ref, "verify_digest": digest})))
    stale = w.assert_success(v.gw(install, "verify_record", _verify(world, {
        "kind": "DOB_CHECK", "digest": _D1})))
    assert (stale["verified"], stale["status"]) == (False, "OPEN"), stale
    rows = v.q(install, "SELECT patient_ref, status, handoff_reasons FROM"
               " {schema}.m05_vb_call_sessions WHERE session_id = %s", (sid,))
    assert rows[0][0] == "P2" and rows[0][1] == "OPEN", rows
    assert "verification_failed" in rows[0][2], rows
    assert json.dumps(stale).find(_D1) == -1 and json.dumps(stale).find(_D2) == -1  # never out

