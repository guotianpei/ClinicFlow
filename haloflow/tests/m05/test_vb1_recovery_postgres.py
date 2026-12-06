"""VB1 recovery, crash points, sweepers, the I7/no-orphan proofs and the F-unres/F-ok replays
(CP5 and CP6 rows) on a REAL t238 tenant.

Governing: v1r5 sections 5.2, 5.3, 6 (X7, X8, X9, X11, X14, X18, X19b, X26) and 7 (T19-T21,
T25b'-T25d, T35, T38, T39b, T41-T43, T45, T48, T50-T52b, T56, T57); v1r6 A3/A4 (X30, T66
F-unres / F-ok, T68 F-unres) with Codex corrections 2 (F-unres never increments failures) and
3 (CP6-dependent variants are not claimed GREEN at CP5).

CP0 classification: every row is SKELETON-BLOCKED; deciding assertions are the shared checkers
(live in test_vb1_checkers_postgres.py) plus inline counters (book calls, appointments).
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
import test_vb1_postgres as base
import vb1_support as v

# fixtures shared with test_vb1_postgres (bound here so pytest collects them in this module)
install, sim, clock, svc = base.install, base.sim, base.clock, base.svc
PROFILES, body, book, n_appointments = base.PROFILES, base.body, base.book, base.n_appointments
offer, run, verified = base.offer, base.run, base.verified

pytestmark = pytest.mark.postgres


def _expire(clock: v.FakeClock) -> None:
    clock.advance(seconds=31)  # past the 30 s lease


async def _killed(coro: Any) -> None:
    try:
        await coro
    except v.WorkerKilled:
        return
    raise AssertionError("the worker was expected to die at its pause point")


_hook = v.set_hook


# --- T19 / T20: attribution after UNKNOWN (R, never a resend) -------------------------------------


def test_vb1_t19a_athena_unknown_then_found_by_correlation(install: v.VB1Install, sim: Any,
                                                           clock: v.FakeClock) -> None:
    pauses = v.Pauses()
    pauses.kill("after_book_return")
    worker = v.service(install, sim, clock, "w1", pauses)

    async def go() -> str:
        sid = await verified(worker)
        o = await offer(worker, sid)
        sim.arm("timeout_after_write")
        await _killed(book(worker, sid, o))
        _expire(clock)
        await v.recovery(install, sim, clock).recover_once()
        return sid

    sid = run(go())
    v.assert_session(install, sid, status="BOOKED_VERIFIED")
    assert sim.calls["book"] == 1 and n_appointments(sim) == 1


def test_vb1_t19a_ne_occupied_by_our_patient_without_correlation(
        install: v.VB1Install, sim: Any, clock: v.FakeClock) -> None:
    pauses = v.Pauses()
    pauses.kill("after_book_return")
    worker = v.service(install, sim, clock, "w1", pauses)

    async def go() -> str:
        sid = await verified(worker)
        o = await offer(worker, sid)
        sim.arm("error_before_write")
        await _killed(book(worker, sid, o))
        sim.external_book(v.CLINIC_A, "SLOT-NY-0001", "P1")  # ours, but no correlation
        _expire(clock)
        await v.recovery(install, sim, clock).recover_once()
        return sid

    sid = run(go())
    v.assert_session(install, sid, status="PENDING_STAFF", failures=0)
    v.assert_items(install, sid, {("write_unconfirmed_ambiguous", "")})
    assert sim.calls["book"] == 1


@pytest.mark.parametrize("profile", ["generic-sim"])
def test_vb1_t19g_generic_unknown_same_patient_booked_elsewhere(
        install: v.VB1Install, sim: Any, clock: v.FakeClock, profile: str) -> None:
    pauses = v.Pauses()
    pauses.kill("after_book_return")
    worker = v.service(install, sim, clock, "w1", pauses)

    async def go() -> str:
        sid = await verified(worker)
        o = await offer(worker, sid)
        sim.arm("error_before_write")
        await _killed(book(worker, sid, o))
        sim.external_book(v.CLINIC_A, "SLOT-NY-0001", "P1")  # row 12: L1 without correlation
        _expire(clock)
        await v.recovery(install, sim, clock).recover_once()
        return sid

    sid = run(go())
    v.assert_items(install, sid, {("write_unconfirmed_ambiguous", "")})
    v.assert_session(install, sid, status="PENDING_STAFF")
    assert sim.calls["book"] == 1


@pytest.mark.parametrize("profile", PROFILES)
def test_vb1_t20b_absent_after_unknown_is_pending_staff_no_resend(
        install: v.VB1Install, sim: Any, clock: v.FakeClock, profile: str) -> None:
    pauses = v.Pauses()
    pauses.kill("after_book_return")
    worker = v.service(install, sim, clock, "w1", pauses)

    async def go() -> str:
        sid = await verified(worker)
        o = await offer(worker, sid)
        sim.arm("error_before_write")
        await _killed(book(worker, sid, o))
        _expire(clock)
        await v.recovery(install, sim, clock).recover_once()
        return sid

    sid = run(go())
    v.assert_items(install, sid, {("write_unconfirmed_none_found", "")})
    may_land = v.q(install, "SELECT may_land_late FROM {schema}.m05_vb_items WHERE session_id ="
                   " %s", (sid,))
    assert may_land == [(True,)]
    assert sim.calls["book"] == 1  # never a resend


# --- T21: crash points C1-C4 ----------------------------------------------------------------------


@pytest.mark.parametrize(("point", "books", "status"), [
    ("after_intent", 0, "PENDING_STAFF"),       # C1: 0 book calls; ABSENT -> F-unres
    ("after_book_return", 1, "BOOKED_VERIFIED"),  # C2 (athena: FOUND by correlation)
    ("after_written", 1, "BOOKED_VERIFIED"),    # C3: WRITTEN -> read-back -> F-ok
    ("after_finalize", 1, "BOOKED_VERIFIED"),   # C4: already terminal; nothing to recover
])
def test_vb1_t21_crash_points(install: v.VB1Install, sim: Any, clock: v.FakeClock, point: str,
                              books: int, status: str) -> None:
    pauses = v.Pauses()
    pauses.kill(point)
    worker = v.service(install, sim, clock, "w1", pauses)

    async def go() -> tuple[str, Any]:
        sid = await verified(worker)
        o = await offer(worker, sid)
        await _killed(book(worker, sid, o))
        _expire(clock)
        await v.recovery(install, sim, clock).recover_once()
        return sid, await book(v.service(install, sim, clock, "w2"), sid, o)  # replay

    sid, replay = run(go())
    v.assert_session(install, sid, status=status)
    assert sim.calls["book"] == books and n_appointments(sim) == books
    stored = v.ops_of(install, sid)[0]["response_json"]
    assert replay.body == stored  # the replay returns the persisted bytes


# --- T25b' / T25c / T25d: item-insert faults and a down database --------------------------------


def test_vb1_t25b_prime_h2_fault_then_sweeper(install: v.VB1Install, svc: Any, sim: Any,
                                              clock: v.FakeClock) -> None:
    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        _hook(install, "m05_vb_handoff_process", 1)
        reply = await svc.handoff(v.auth(), sid, "staff_request")
        v.assert_items(install, sid, set())
        v.assert_session(install, sid, status="VERIFIED", pending=frozenset({"staff_request"}))
        await v.sweepers(install, sim, clock).sweep_handoff()
        return sid, reply

    sid, reply = run(go())
    assert body(reply)["kind"] == "TEMPORARILY_UNAVAILABLE"
    assert "callback" not in reply.body and "staff will" not in reply.body.lower()
    v.assert_session(install, sid, status="PENDING_STAFF")
    v.assert_items(install, sid, {("staff_request", "")})


def test_vb1_t25c_f_unres_fault_then_recovery(install: v.VB1Install, svc: Any, sim: Any,
                                              clock: v.FakeClock) -> None:
    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        sim.arm("readback_fail")
        _hook(install, "m05_vb_book_finalize_unresolved", 3)
        reply = await book(svc, sid, o)
        op = v.ops_of(install, sid)[0]
        assert (op["state"], op["response_json"]) == ("WRITTEN", None)
        _hook(install, "m05_vb_book_finalize_unresolved", 0)
        _expire(clock)
        sim.arm("readback_fail")
        await v.recovery(install, sim, clock).recover_once()
        return sid, reply

    sid, reply = run(go())
    assert body(reply)["kind"] == "TEMPORARILY_UNAVAILABLE"
    v.assert_session(install, sid, status="PENDING_STAFF", failures=0)
    v.assert_items(install, sid, {("write_unconfirmed_readback", "")})


def test_vb1_t25d_database_down_on_h1_persists_nothing(install: v.VB1Install, sim: Any,
                                                       clock: v.FakeClock) -> None:
    class DownGateways(v.DbGateways):
        async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]:
            if gateway.endswith("handoff_request"):
                raise v.GatewayError("08006", "connection failure (simulated)")
            return await super().call(gateway, command)

    from haloflow.m05.vb_booking import VoiceBookingService

    down = VoiceBookingService(DownGateways(install), sim, worker_id="w1", clock=clock)

    async def go() -> tuple[str, Any]:
        sid = await verified(down)
        return sid, await down.handoff(v.auth(), sid, "staff_request")

    sid, reply = run(go())
    assert body(reply)["kind"] == "TEMPORARILY_UNAVAILABLE"
    assert "callback" not in reply.body
    v.assert_session(install, sid, status="VERIFIED")
    v.assert_items(install, sid, set())


# --- T35 / T38 / T39b: claims, leases, lost lease -----------------------------------------------


def test_vb1_t35_unresolved_op_then_different_slot(install: v.VB1Install, sim: Any,
                                                   clock: v.FakeClock) -> None:
    pauses = v.Pauses()
    pauses.hold("after_book_return")
    w1, w2 = v.service(install, sim, clock, "w1", pauses), v.service(install, sim, clock, "w2")

    async def go() -> tuple[Any, Any]:
        sid = await verified(w1)
        oa, ob = await offer(w1, sid), await offer(w1, sid, "SLOT-NY-0002")
        task = asyncio.create_task(book(w1, sid, oa))
        await pauses.reached("after_book_return")
        during = await book(w2, sid, ob, "op-b")
        pauses.release("after_book_return")
        await task  # op A: WRITTEN -> read-back -> F-ok, session BOOKED_VERIFIED (terminal)
        return during, await book(w2, sid, ob, "op-c")

    during, after = run(go())
    assert body(during)["kind"] == "BOOKING_IN_PROGRESS"
    assert body(after)["kind"] == "SESSION_CLOSED"
    assert sim.calls["book"] == 1


def test_vb1_t38_unexpired_lease_blocks_recovery(install: v.VB1Install, sim: Any,
                                                 clock: v.FakeClock) -> None:
    pauses = v.Pauses()
    pauses.hold("after_written")
    w1 = v.service(install, sim, clock, "w1", pauses)

    async def go() -> tuple[int, Any, str]:
        sid = await verified(w1)
        o = await offer(w1, sid)
        task = asyncio.create_task(book(w1, sid, o))
        await pauses.reached("after_written")
        claimed = await v.recovery(install, sim, clock).recover_once()
        dup = await book(v.service(install, sim, clock, "w2"), sid, o)
        task.cancel()
        _expire(clock)
        await v.recovery(install, sim, clock).recover_once()
        return claimed, dup, sid

    claimed, dup, sid = run(go())
    assert claimed == 0 and body(dup)["kind"] == "PENDING_CONFIRMATION"
    v.assert_session(install, sid, status="BOOKED_VERIFIED")


def test_vb1_t39b_lease_lost_before_l_means_no_book(install: v.VB1Install, sim: Any,
                                                    clock: v.FakeClock) -> None:
    pauses = v.Pauses()
    pauses.hold("before_lease_check")
    w1 = v.service(install, sim, clock, "w1", pauses)

    async def go() -> tuple[str, Any]:
        sid = await verified(w1)
        o = await offer(w1, sid)
        task = asyncio.create_task(book(w1, sid, o))
        await pauses.reached("before_lease_check")
        _expire(clock)
        await v.recovery(install, sim, clock).recover_once()
        pauses.release("before_lease_check")
        return sid, await task

    sid, reply = run(go())
    assert sim.calls["book"] == 0
    v.assert_session(install, sid, status="PENDING_STAFF")
    assert reply.body == v.ops_of(install, sid)[0]["response_json"]


# --- T41-T43 / T45: end and abandonment -----------------------------------------------------------


def test_vb1_t41_omitted_end_abandons_except_booking(install: v.VB1Install, svc: Any, sim: Any,
                                                     clock: v.FakeClock) -> None:
    async def go() -> tuple[str, str]:
        idle = await verified(svc)
        pauses = v.Pauses()
        pauses.hold("after_written")
        busy_worker = v.service(install, sim, clock, "w2", pauses)
        busy = await verified(busy_worker)
        task = asyncio.create_task(book(busy_worker, busy, await offer(busy_worker, busy)))
        await pauses.reached("after_written")
        clock.advance(minutes=31)
        await v.sweepers(install, sim, clock).sweep_abandon()
        task.cancel()
        return idle, busy

    idle, busy = run(go())
    v.assert_session(install, idle, status="ABANDONED")
    assert v.session_row(install, busy)["status"] == "BOOKING"


def test_vb1_t42_duplicate_end_same_outcome(install: v.VB1Install, svc: Any) -> None:
    async def go() -> tuple[str, Any, Any]:
        sid = await verified(svc)
        return sid, await svc.end(v.auth(), sid, "done"), await svc.end(v.auth(), sid, "done")

    sid, first, second = run(go())
    assert first.body == second.body
    v.assert_session(install, sid, status="DECLINED")


@pytest.mark.parametrize("order", ["end_first", "book_first"])
def test_vb1_t43_end_book_race(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                               order: str) -> None:
    s1, s2 = v.service(install, sim, clock, "w1"), v.service(install, sim, clock, "w2")

    async def go() -> tuple[str, Any]:
        sid = await verified(s1)
        o = await offer(s1, sid)
        if order == "end_first":
            await s2.end(v.auth(), sid, "done")
            return sid, await book(s1, sid, o)
        reply = await book(s1, sid, o)
        await s2.end(v.auth(), sid, "done")
        return sid, reply

    sid, reply = run(go())
    if order == "end_first":
        v.assert_session(install, sid, status="DECLINED")
        assert body(reply)["kind"] == "SESSION_CLOSED" and sim.calls["book"] == 0
    else:
        v.assert_session(install, sid, status="BOOKED_VERIFIED")
    v.assert_i7_everywhere(install, no_pending=True)


def test_vb1_t45_disconnect_during_booking_then_unknown_and_recovery(
        install: v.VB1Install, sim: Any, clock: v.FakeClock) -> None:
    pauses = v.Pauses()
    pauses.kill("after_book_return")
    w1 = v.service(install, sim, clock, "w1", pauses)

    async def go() -> str:
        sid = await verified(w1)
        o = await offer(w1, sid)
        sim.arm("error_before_write")
        await _killed(book(w1, sid, o))
        await v.service(install, sim, clock, "w2").end(v.auth(), sid, "disconnect")
        _expire(clock)
        await v.recovery(install, sim, clock).recover_once()
        return sid

    sid = run(go())
    v.assert_session(install, sid, status="PENDING_STAFF", failures=0)
    v.assert_items(install, sid, {("write_unconfirmed_none_found", "")})


# --- T48 / T50: sweepers settle everything; crash between H1 and H2 ------------------------------


def test_vb1_t48_two_concurrent_sweepers_one_item_per_key(install: v.VB1Install, svc: Any,
                                                          sim: Any, clock: v.FakeClock) -> None:
    async def go() -> list[str]:
        sids = [await verified(svc) for _ in range(3)]
        for sid in sids:
            v.as_role(install, v.OWNER, "UPDATE {schema}.m05_vb_call_sessions SET"
                      " handoff_reasons = ARRAY['staff_request'] WHERE session_id = %s", (sid,))
        a, b = v.sweepers(install, sim, clock, "s1"), v.sweepers(install, sim, clock, "s2")
        await asyncio.gather(a.sweep_handoff(), b.sweep_handoff())
        return sids

    for sid in run(go()):
        v.assert_items(install, sid, {("staff_request", "")})
    v.assert_i7_everywhere(install, no_pending=True)


def test_vb1_t50_crash_between_h1_and_h2(install: v.VB1Install, sim: Any,
                                         clock: v.FakeClock) -> None:
    pauses = v.Pauses()
    pauses.kill("h1_committed")
    w1 = v.service(install, sim, clock, "w1", pauses)

    async def go() -> str:
        sid = await verified(w1)
        await _killed(w1.handoff(v.auth(), sid, "staff_request"))
        v.assert_session(install, sid, status="VERIFIED", pending=frozenset({"staff_request"}))
        await v.sweepers(install, sim, clock).sweep_handoff()
        return sid

    sid = run(go())
    v.assert_session(install, sid, status="PENDING_STAFF")
    v.assert_items(install, sid, {("staff_request", "")})


# --- T51 / T52b: handoff plus end plus a definitive failure; retries exhausted --------------------


@pytest.mark.parametrize("order", ["h1_then_end", "end_then_h1"])
@pytest.mark.parametrize("end", ["disconnect", "done", "declined"])
@pytest.mark.parametrize("result", ["conflict", "rejected"])
def test_vb1_t51_handoff_and_end_then_definitive_failure(
        install: v.VB1Install, sim: Any, clock: v.FakeClock, order: str, end: str,
        result: str) -> None:
    pauses = v.Pauses()
    pauses.hold("after_lease_check")
    w1, w2 = v.service(install, sim, clock, "w1", pauses), v.service(install, sim, clock, "w2")

    async def go() -> str:
        sid = await verified(w1)
        o = await offer(w1, sid)
        if result == "conflict":
            sim.external_book(v.CLINIC_A, "SLOT-NY-0001", "P2")
        else:
            sim.arm("validation_error")
        task = asyncio.create_task(book(w1, sid, o))
        await pauses.reached("after_lease_check")
        steps = [w2.handoff(v.auth(), sid, "staff_request"), w2.end(v.auth(), sid, end)]
        for step in (steps if order == "h1_then_end" else steps[::-1]):
            await step
        pauses.release("after_lease_check")
        await task
        return sid

    sid = run(go())
    v.assert_session(install, sid, status="PENDING_STAFF", failures=1)
    v.assert_items(install, sid, {("staff_request", "")})
    assert v.session_row(install, sid)["end_requested"] == end


@pytest.mark.parametrize("variant", ["e", "k"])
@pytest.mark.parametrize(("profile", "result"), [("athena-sim", "conflict"),
                                                 ("athena-sim", "rejected"),
                                                 ("generic-sim", "rejected")])
def test_vb1_t52b_retries_exhausted_or_killed_then_recovery(
        install: v.VB1Install, sim: Any, clock: v.FakeClock, variant: str, profile: str,
        result: str) -> None:
    pauses = v.Pauses()
    if variant == "k":
        pauses.kill("before_b2_retry")
    w1 = v.service(install, sim, clock, "w1", pauses)

    async def go() -> str:
        sid = await verified(w1)
        o = await offer(w1, sid)
        v.as_role(install, v.OWNER, "UPDATE {schema}.m05_vb_call_sessions SET handoff_reasons ="
                  " ARRAY['staff_request'] WHERE session_id = %s", (sid,))
        if result == "conflict":
            sim.external_book(v.CLINIC_A, "SLOT-NY-0001", "P2")
        else:
            sim.arm("validation_error")
        _hook(install, "m05_vb_book_record", 3)
        if variant == "k":
            await _killed(book(w1, sid, o))
        else:
            assert body(await book(w1, sid, o))["kind"] == "TEMPORARILY_UNAVAILABLE"
        _hook(install, "m05_vb_book_record", 0)
        _expire(clock)
        await v.recovery(install, sim, clock).recover_once()
        await v.sweepers(install, sim, clock).sweep_late()
        return sid

    sid = run(go())
    v.assert_session(install, sid, status="PENDING_STAFF", failures=0)  # F-fail never committed
    v.assert_items(install, sid, {("staff_request", ""), ("write_unconfirmed_none_found", "")})
    assert sim.calls["book"] == 1 and n_appointments(sim) == (1 if result == "conflict" else 0)
    obs = v.q(install, "SELECT kind, disposition FROM {schema}.m05_vb_late_observations")
    assert obs == ([] if variant == "k" else [(result.upper(), "NO_EFFECT")]), obs


# --- T56 / T57: pointer after every terminal branch; H1 against finalization ---------------------


#: branch -> (status right after the terminal transaction, final status, items before H1)
T56_BRANCHES: dict[str, tuple[str, str, set[tuple[str, str]]]] = {
    "f_ok": ("BOOKED_VERIFIED", "BOOKED_VERIFIED", set()),
    "f_unres_intent": ("PENDING_STAFF", "PENDING_STAFF",
                       {("write_unconfirmed_none_found", "")}),
    "f_unres_written": ("PENDING_STAFF", "PENDING_STAFF", {("write_unconfirmed_readback", "")}),
    "f_fail_i": ("PENDING_STAFF", "PENDING_STAFF", {("new_patient", "")}),
    "f_fail_ii_done": ("DECLINED", "DECLINED", set()),
    "f_fail_ii_declined": ("DECLINED", "DECLINED", set()),
    "f_fail_ii_disconnect": ("ABANDONED", "ABANDONED", set()),
    "f_fail_iii": ("PENDING_STAFF", "PENDING_STAFF", {("retry_limit", "")}),
    "f_fail_iv": ("VERIFIED", "PENDING_STAFF", set()),  # (iv): VERIFIED -> PENDING_STAFF by H2
}


@pytest.mark.parametrize("branch", sorted(T56_BRANCHES))
def test_vb1_t56_terminal_then_h1_crash_then_sweeper(install: v.VB1Install, sim: Any,
                                                     clock: v.FakeClock, branch: str) -> None:
    after_terminal, final, items_before = T56_BRANCHES[branch]
    pauses = v.Pauses()
    w1, w2 = v.service(install, sim, clock, "w1", pauses), v.service(install, sim, clock, "w2")

    async def go() -> tuple[str, str]:
        sid = await verified(w1)
        if branch == "f_fail_iii":  # two prior definitive failures (counter 2)
            for n in range(2):
                sim.arm("validation_error")
                await book(w1, sid, await offer(w1, sid, "SLOT-NY-0002"), f"pre-{n}")
        o = await offer(w1, sid)
        if branch == "f_unres_intent":
            sim.arm("error_before_write")
            pauses.kill("after_book_return")
            await _killed(book(w1, sid, o))
            _expire(clock)
            await v.recovery(install, sim, clock).recover_once()
        elif branch == "f_unres_written":
            sim.arm("readback_fail")
            await book(w1, sid, o)
        elif branch == "f_fail_i" or branch.startswith("f_fail_ii"):
            sim.arm("validation_error")
            pauses.hold("after_lease_check")
            task = asyncio.create_task(book(w1, sid, o))
            await pauses.reached("after_lease_check")
            if branch == "f_fail_i":
                await w2.handoff(v.auth(), sid, "new_patient")
            else:
                await w2.end(v.auth(), sid, branch.rsplit("_", 1)[1])
            pauses.release("after_lease_check")
            await task
        elif branch in ("f_fail_iii", "f_fail_iv"):
            sim.arm("validation_error")
            await book(w1, sid, o)
        else:
            await book(w1, sid, o)
        op = next(x["op_id"] for x in v.ops_of(install, sid) if x["client_op_id"] == "op-1")
        row = v.session_row(install, sid)  # immediately after the terminal transaction
        assert (row["status"], row["active_op_id"], row["last_op_id"]) == (
            after_terminal, None, op), row
        v.assert_items(install, sid, items_before)
        crash = v.Pauses()
        crash.kill("h1_committed")
        await _killed(v.service(install, sim, clock, "w3", crash).handoff(
            v.auth(), sid, "staff_request"))
        await v.sweepers(install, sim, clock).sweep_handoff()
        return sid, op

    sid, op = run(go())
    v.assert_session(install, sid, status=final, last_op=op)  # outcome unchanged (iv: via H2)
    v.assert_items(install, sid, items_before | {("staff_request", "")})
    v.assert_i7_everywhere(install, no_pending=True)


@pytest.mark.parametrize("order", ["h1_first", "finalize_first"])
@pytest.mark.parametrize("finalizer", ["f_ok", "f_fail_iv", "f_unres"])
def test_vb1_t57_h1_against_finalization_one_item(install: v.VB1Install, sim: Any,
                                                  clock: v.FakeClock, order: str,
                                                  finalizer: str) -> None:
    pauses = v.Pauses()
    point = "after_written" if finalizer != "f_fail_iv" else "after_lease_check"
    pauses.hold(point)
    w1, w2 = v.service(install, sim, clock, "w1", pauses), v.service(install, sim, clock, "w2")

    async def go() -> str:
        sid = await verified(w1)
        o = await offer(w1, sid)
        if finalizer == "f_fail_iv":
            sim.arm("validation_error")
        elif finalizer == "f_unres":
            sim.arm("readback_fail")
        task = asyncio.create_task(book(w1, sid, o))
        await pauses.reached(point)
        if order == "h1_first":
            await w2.handoff(v.auth(), sid, "staff_request")
            pauses.release(point)
            await task
        else:
            pauses.release(point)
            await task
            await w2.handoff(v.auth(), sid, "staff_request")
        await v.sweepers(install, sim, clock).sweep_handoff()
        return sid

    sid = run(go())
    assert sorted(r for r, _d in v.items(install, sid)).count("staff_request") == 1
    v.assert_i7_everywhere(install, no_pending=True)


# --- T66 F-unres (X30) and F-ok replay; T68 F-unres (Codex corrections 2 and 3) ----------------


def test_vb1_t66_f_unres_replay_after_recovery_x30(install: v.VB1Install, sim: Any,
                                                   clock: v.FakeClock) -> None:
    """CP6-dependent (R): not claimed GREEN at CP5 (Codex correction 3)."""
    pauses = v.Pauses()
    pauses.kill("after_book_return")
    w1 = v.service(install, sim, clock, "w1", pauses)

    async def go() -> tuple[str, list[Any]]:
        sid = await verified(w1)
        o = await offer(w1, sid)
        sim.arm("error_before_write")
        await _killed(book(w1, sid, o))
        _expire(clock)
        await v.recovery(install, sim, clock).recover_once()
        w2 = v.service(install, sim, clock, "w2")
        calls = dict(sim.calls)
        replays = [await book(w2, sid, o)]
        replays += list(await asyncio.gather(book(w2, sid, o), book(w2, sid, o)))
        assert dict(sim.calls) == calls
        return sid, replays

    sid, replays = run(go())
    stored = v.ops_of(install, sid)[0]["response_json"]
    v.assert_op_response(stored, kind="OP_UNRESOLVED", retryable=False,
                         session_after="PENDING_STAFF", callback=True)
    assert all(r.body == stored for r in replays)


@pytest.mark.parametrize("profile", PROFILES)
def test_vb1_t66_f_ok_replay_after_handoff_and_expiry(install: v.VB1Install, svc: Any, sim: Any,
                                                      clock: v.FakeClock, profile: str) -> None:
    async def go() -> tuple[Any, list[Any]]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        first = await book(svc, sid, o)
        await svc.handoff(v.auth(), sid, "staff_request")
        clock.advance(hours=3)
        return first, [await book(svc, sid, o)]

    first, replays = run(go())
    v.assert_op_response(first.body, kind="OP_BOOKED", retryable=False,
                         session_after="BOOKED_VERIFIED", callback=False)
    assert all(r.body == first.body for r in replays)


def test_vb1_t68_f_unres_fault_rolls_back_then_single_persistence(
        install: v.VB1Install, svc: Any, sim: Any, clock: v.FakeClock) -> None:
    """Codex correction 2: F-unres never increments failures (retained on both attempts)."""
    async def go() -> str:
        sid = await verified(svc)
        o = await offer(svc, sid)
        sim.arm("readback_fail")
        _hook(install, "m05_vb_book_finalize_unresolved", 1)
        await book(svc, sid, o)
        return sid

    sid = run(go())
    ops = v.ops_of(install, sid)
    assert len(ops) == 1 and ops[0]["state"] == "UNRESOLVED" and ops[0]["terminal_at"]
    v.assert_session(install, sid, status="PENDING_STAFF", failures=0)
    v.assert_items(install, sid, {("write_unconfirmed_readback", "")})
