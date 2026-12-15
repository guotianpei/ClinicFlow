"""VB1 late-observation lifecycle (LR, LP-claim, evidence read, LP-finish, SW late) and the
R-boundary rows that end in a late observation, on a REAL t238 tenant.

Governing: v1r5 sections 5.2 (LR, LP-claim, LP-finish, SW late), 5.4 ("worker after a rejected
B2"), 5.5 (rule LO1-LO7), 6 (X15, X21-X25) and 7 (T20, T39, T54, T55, T58-T60, T63-T65).

LR is driven by the orchestrator where the trace has a worker (T39, T54, T55, T59, T60) and
directly at the `m05_vb_late_receive` gateway, as the op's origin worker, where the rule table
needs an arbitrary observation against a real terminal op (T63 duplicates, T65). The LR command
keys used here (clinic_id, session_id, op_id, worker_id, kind, appointment_ref) are part of the
CP0 contract.

CP0 classification: every row is SKELETON-BLOCKED; deciding assertions are `assert_items`,
`assert_session` (live in test_vb1_checkers_postgres.py) and `_obs` (live control below).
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

OBS_COLS = ("kind", "appointment_ref", "status", "attempts", "evidence", "disposition")


def _obs(install: v.VB1Install, op_id: str | None = None) -> list[dict[str, Any]]:
    rows = v.q(install, "SELECT kind, appointment_ref, status, attempts, evidence, disposition"
               " FROM {schema}.m05_vb_late_observations WHERE %s::uuid IS NULL OR op_id ="
               " %s::uuid ORDER BY received_at, obs_id", (op_id, op_id))
    return [dict(zip(OBS_COLS, r, strict=True)) for r in rows]


def _expire(clock: v.FakeClock) -> None:
    clock.advance(seconds=31)


async def _killed(coro: Any) -> None:
    try:
        await coro
    except v.WorkerKilled:
        return
    raise AssertionError("the worker was expected to die at its pause point")


def _lr(install: v.VB1Install, sid: str, op_id: str, kind: str, ref: str | None = None,
        worker: str = "w1", now: str = "2027-03-15T13:05:00Z") -> dict[str, Any]:
    """LR with exactly the frozen keys (vb_commands: the six aligned keys plus now)."""
    return v.gw(install, "late_receive", {"clinic_id": v.CLINIC_A, "session_id": sid,
                                          "op_id": op_id, "worker_id": worker, "kind": kind,
                                          "appointment_ref": ref, "now": now})


# --- live control for `_obs` (classification (c): one-field-wrong state must fail) --------------


def test_vb1_ctl_obs_reader(install: v.VB1Install) -> None:
    import uuid

    sid = v.owner_insert_session(install, "VERIFIED")
    op = str(uuid.uuid4())
    offer_id = str(uuid.uuid4())
    for statement, params in (
        ("INSERT INTO {schema}.m05_vb_offers (offer_id, clinic_id, session_id, handle_sha256,"
         " patient_ref, visit_type_id, provider_id, department_id, location_id, slot_ref,"
         " start_utc, end_utc, time_zone, expires_at, created_at) VALUES (%s, %s, %s,"
         " repeat('a', 64), 'P1', 'VT-1', 'PR-1', 'D-NY', 'L-1', 'S', now(),"
         " now() + interval '20 minutes', 'America/New_York', now(), now())",
         (offer_id, v.CLINIC_A, sid)),
        ("INSERT INTO {schema}.m05_vb_operations (op_id, clinic_id, session_id, client_op_id,"
         " offer_id, state, origin_worker, canonical, digest, op_ref, response_json, terminal_at,"
         " created_at) VALUES (%s, %s, %s, 'c', %s, 'FAILED', 'w1', 'x', repeat('b', 64),"
         " repeat('c', 32), '{}', now(), now())", (op, v.CLINIC_A, sid, offer_id)),
        ("INSERT INTO {schema}.m05_vb_late_observations (obs_id, clinic_id, session_id, op_id,"
         " kind, received_at, status) VALUES (%s, %s, %s, %s, 'CONFLICT', now(), 'PENDING')",
         (str(uuid.uuid4()), v.CLINIC_A, sid, op)),
    ):
        out = v.as_role(install, v.OWNER, statement, params)
        assert out["outcome"] == "success", out
    got = _obs(install, op)
    assert [(o["kind"], o["status"], o["evidence"], o["disposition"]) for o in got] == [
        ("CONFLICT", "PENDING", "NOT_RUN", None)]
    assert _obs(install, str(uuid.uuid4())) == []  # scoped to the op
    assert len(_obs(install)) == 1  # unscoped reads every observation
    with pytest.raises(AssertionError):  # a one-field-wrong expectation fails
        assert [(o["status"], o["disposition"]) for o in got] == [("PROCESSED", "NO_EFFECT")]
    # v1r2 (Codex CP0 v1r1 R7): `_obs_lease` is exercised here, on both lease states
    assert _obs_lease(install, op) == [("PENDING", 0, None, False)]
    assert v.as_role(install, v.OWNER, "UPDATE {schema}.m05_vb_late_observations SET attempts"
                     " = 1, lease_owner = 's1', lease_until = now() + interval '30 seconds'"
                     " WHERE op_id = %s", (op,))["outcome"] == "success"
    assert _obs_lease(install, op) == [("PENDING", 1, "s1", True)]
    assert _obs_lease(install, str(uuid.uuid4())) == []


# --- T20: attribution UNDETERMINED -> PENDING_STAFF, no resend ------------------------------------


def test_vb1_t20_undetermined_attribution_no_resend(install: v.VB1Install, sim: Any,
                                                    clock: v.FakeClock) -> None:
    pauses = v.Pauses()
    pauses.kill("after_book_return")
    w1 = v.service(install, sim, clock, "w1", pauses)

    async def go() -> str:
        sid = await verified(w1)
        o = await offer(w1, sid)
        sim.arm("error_before_write")
        await _killed(book(w1, sid, o))
        sim.arm("attribution_read_fail")  # S and L both UNKNOWN once: UNDETERMINED
        _expire(clock)
        await v.recovery(install, sim, clock).recover_once()
        return sid

    sid = run(go())
    v.assert_session(install, sid, status="PENDING_STAFF", failures=0)
    v.assert_items(install, sid, {("write_unconfirmed_ambiguous", "")})
    assert sim.calls["book"] == 1  # never a resend


# --- T39 (X15) / T54 (X21) / T55 (X22): late results around R ------------------------------------


def test_vb1_t39_late_b2_after_r_found_is_lo1_consistent(install: v.VB1Install, sim: Any,
                                                         clock: v.FakeClock) -> None:
    pauses = v.Pauses()
    pauses.hold("after_book_return")
    w1 = v.service(install, sim, clock, "w1", pauses)

    async def go() -> tuple[str, Any]:
        sid = await verified(w1)
        o = await offer(w1, sid)
        task = asyncio.create_task(book(w1, sid, o))
        await pauses.reached("after_book_return")
        _expire(clock)
        await v.recovery(install, sim, clock).recover_once()  # FOUND by correlation -> VERIFIED
        pauses.release("after_book_return")
        reply = await task  # B2 rejected -> LR -> the stored terminal response
        await v.sweepers(install, sim, clock).sweep_late()
        return sid, reply

    sid, reply = run(go())
    op = v.ops_of(install, sid)[0]
    v.assert_session(install, sid, status="BOOKED_VERIFIED")
    assert reply.body == op["response_json"]
    assert [(o["kind"], o["status"], o["disposition"]) for o in _obs(install)] == [
        ("BOOKED", "PROCESSED", "CONSISTENT")]
    v.assert_items(install, sid, set())
    assert sim.calls["book"] == 1


@pytest.mark.parametrize("trace", ["t54_pause_after_l", "t55_delay_commit"])
def test_vb1_t54_t55_late_write_after_f_unres_is_lo3(install: v.VB1Install, sim: Any,
                                                     clock: v.FakeClock, trace: str) -> None:
    pauses = v.Pauses()
    if trace == "t54_pause_after_l":
        pauses.hold("after_lease_check")
    w1 = v.service(install, sim, clock, "w1", pauses)

    async def go() -> tuple[str, Any, str | None]:
        sid = await verified(w1)
        o = await offer(w1, sid)
        if trace == "t55_delay_commit":
            sim.arm("delay_commit")
        task = asyncio.create_task(book(w1, sid, o))
        if trace == "t54_pause_after_l":
            await pauses.reached("after_lease_check")
        else:
            while sim.calls["book"] == 0:
                await asyncio.sleep(0.01)
        _expire(clock)
        await v.recovery(install, sim, clock).recover_once()  # ABSENT -> F-unres
        stored = v.ops_of(install, sid)[0]["response_json"]
        if trace == "t54_pause_after_l":
            pauses.release("after_lease_check")
        else:
            sim.delay_gate.set()
        reply = await task
        await v.sweepers(install, sim, clock).sweep_late()
        return sid, reply, stored

    sid, reply, stored = run(go())
    op = v.ops_of(install, sid)[0]
    assert op["state"] == "UNRESOLVED" and op["response_json"] == stored  # byte-unchanged
    assert reply.body == stored  # the worker returns the stored PENDING text
    (ref,) = [a.appointment_ref for a in sim.active_appointments(v.CLINIC_A)]
    v.assert_items(install, sid, {("write_unconfirmed_none_found", ""),
                                  ("late_write_after_resolution", ref)})
    assert [(o["status"], o["disposition"], o["evidence"]) for o in _obs(install)] == [
        ("PROCESSED", "LATE_WRITE", "MATCHED_ACTIVE")]
    v.assert_session(install, sid, status="PENDING_STAFF")
    assert sim.calls["book"] == 1


# --- T58 (X23): the documented L-limit, amended per Codex CP0 section 6 item 6 -------------------


@pytest.mark.parametrize("variant", ["killed_after_return", "ack_lost_after_commit"])
def test_vb1_t58_documented_boundary(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                     variant: str) -> None:
    """The worker is held after L while R (lease expired, nothing written yet) resolves the op
    to F-unres ABSENT with may_land_late. Then the worker's book commits in the EMR.
    - killed_after_return: the worker dies; no LR, so ZERO observations and no late item.
    - ack_lost_after_commit: the SURVIVING worker sees UNKNOWN, its stale B2 is refused, and
      it calls LR(UNKNOWN) (v1r5 5.4 worker rule): exactly one UNKNOWN observation, processed
      by SW late as NO_INFO, still no late item.
    Both: the may_land_late follow-up stays, and no automatic discovery of the unknown
    appointment ref (the L-limit)."""
    pauses = v.Pauses()
    pauses.hold("after_lease_check")
    if variant == "killed_after_return":
        pauses.kill("after_book_return")
    w1 = v.service(install, sim, clock, "w1", pauses)

    async def go() -> tuple[str, Any]:
        sid = await verified(w1)
        o = await offer(w1, sid)
        if variant == "ack_lost_after_commit":
            sim.arm("ack_lost_after_commit")
        task = asyncio.create_task(book(w1, sid, o))
        reply: Any = None
        try:
            await asyncio.wait_for(pauses.reached("after_lease_check"), 20)
            _expire(clock)
            assert await v.recovery(install, sim, clock).recover_once() == 1
            v.assert_session(install, sid, status="PENDING_STAFF", failures=0)
            pauses.release("after_lease_check")
            if variant == "killed_after_return":
                await _killed(asyncio.wait_for(task, 20))
            else:
                reply = await asyncio.wait_for(task, 20)
        finally:
            await v.settle(task)
        await v.sweepers(install, sim, clock).sweep_late()
        return sid, reply

    sid, reply = run(go())
    assert n_appointments(sim) == 1  # the appointment exists in the simulator
    op = v.op_id_of(install, sid, "op-1")
    if variant == "killed_after_return":
        assert _obs(install) == []
    else:
        assert [(o["kind"], o["appointment_ref"], o["status"], o["disposition"])
                for o in _obs(install, op)] == [("UNKNOWN", None, "PROCESSED", "NO_INFO")]
        assert reply.body == v.stored_response(install, op)  # LR returned the stored response
    assert v.q(install, "SELECT reason, may_land_late FROM {schema}.m05_vb_items WHERE"
               " session_id = %s", (sid,)) == [("write_unconfirmed_none_found", True)]
    assert v.op_row(install, op)["appointment_ref"] is None  # never discovered automatically
    v.assert_session(install, sid, status="PENDING_STAFF")
    assert sim.calls["book"] == 1


# --- T59 (X24): LP-finish item fault; restart between claim and finish ----------------------------


async def _failed_op_with_booked_obs(install: v.VB1Install, sim: Any,
                                     clock: v.FakeClock) -> tuple[str, str]:
    w1 = v.service(install, sim, clock, "w1")
    sid = await verified(w1)
    o = await offer(w1, sid)
    sim.arm("validation_error")
    await book(w1, sid, o)  # F-fail (iv): op FAILED, no stored ref
    op = v.op_id_of(install, sid, "op-1")
    out = _lr(install, sid, op, "BOOKED", "APPT-LATE-1")
    assert out["outcome"] == "success", out
    return sid, op


def _obs_lease(install: v.VB1Install, op: str) -> list[tuple[Any, ...]]:
    return v.q(install, "SELECT status, attempts, lease_owner, lease_until IS NOT NULL FROM"
               " {schema}.m05_vb_late_observations WHERE op_id = %s", (op,))


@pytest.mark.parametrize("variant", ["fault", "restart"])
def test_vb1_t59_lp_finish_fault_or_restart_then_processed_once(
        install: v.VB1Install, sim: Any, clock: v.FakeClock, variant: str) -> None:
    """Codex CP0 F2: after the faulted LP-finish rolls back, the observation is PENDING and
    still leased to s1 (pinned); the fault is cleared and the lease expires before the new
    consumer s2 runs and completes it exactly once."""
    async def go() -> tuple[str, str]:
        sid, op = await _failed_op_with_booked_obs(install, sim, clock)
        if variant == "fault":
            v.set_hook(install, "m05_vb_late_finish", 1)
            await v.sweepers(install, sim, clock, "s1").sweep_late()
            assert _obs_lease(install, op) == [("PENDING", 1, "s1", True)]
            assert ("late_write_after_resolution", "APPT-LATE-1") not in v.items(install, sid)
            v.set_hook(install, "m05_vb_late_finish", 0)
            await v.sweepers(install, sim, clock, "s2").sweep_late()  # lease still held
            assert _obs_lease(install, op) == [("PENDING", 1, "s1", True)]
        else:
            dying = v.Pauses()
            dying.kill("late_between_claim_and_finish")
            await _killed(v.sweepers(install, sim, clock, "s1", dying).sweep_late())
            assert _obs_lease(install, op) == [("PENDING", 1, "s1", True)]
        _expire(clock)
        await v.sweepers(install, sim, clock, "s2").sweep_late()
        return sid, op

    sid, op = run(go())
    assert [(o["status"], o["attempts"], o["disposition"]) for o in _obs(install, op)] == [
        ("PROCESSED", 2, "LATE_WRITE")]
    assert sorted(v.items(install, sid)).count(("late_write_after_resolution", "APPT-LATE-1")) == 1


# --- SW late lifecycle (v1r5 5.2 SW late; Codex CP0 F7) ------------------------------------------


#: v1r2 (Codex CP0 v1r1 R2): the schedule is driven from the RECORDED lease_until, never from
#: elapsed sweep time. Frozen eligibility rule (vb_booking.LATE_BACKOFF_*): an observation with
#: `attempts` = a whose failed LP-finish left lease_until = L is claimable iff
#: now > L + backoff(a + 1), strict (v1r5 LP-claim: lease_until < now), where backoff(n) = 0
#: for n <= 3, else min(60 * 2 ** (n - 4), 900). A claim sets lease_until = now + 30 s.
_LATE_TARGET_ATTEMPTS = 11      # crosses the cap (attempt 8 onwards waits 900 s)


def _ref_backoff(n: int) -> int:
    return 0 if n <= 3 else min(60 * 2 ** (n - 4), 900)


async def _drive_late_schedule(sweep: Any, read: Any, set_now: Any, now: Any,
                               target: int = _LATE_TARGET_ATTEMPTS) -> list[tuple[str, int]]:
    """The integration oracle, shared by the PG row and the live control. `read()` returns
    (status, attempts, lease_until). Each step asserts at its own instant: one second before
    the eligible instant and AT it (strict rule: neither claims), then one second after (exactly
    one new attempt, lease_until = now + 30 s). Returns the (instant label, attempts) trail."""
    from datetime import timedelta

    trail: list[tuple[str, int]] = []
    await sweep()                                   # attempt 1 (fresh observation)
    status, a, lease = read()
    assert (status, a) == ("PENDING", 1), f"first sweep: {(status, a)}"
    assert lease == now() + timedelta(seconds=30), f"attempt 1 lease_until {lease}"
    trail.append(("first", a))
    while a < target:
        eligible = lease + timedelta(seconds=_ref_backoff(a + 1))
        for label, at in (("before", eligible - timedelta(seconds=1)), ("at", eligible)):
            set_now(at)
            await sweep()
            s2, a2, l2 = read()
            assert (s2, a2, l2) == ("PENDING", a, lease), (
                f"attempt {a + 1} claimed {label} its eligible instant L+{_ref_backoff(a + 1)}s:"
                f" {(s2, a2)}")
            trail.append((label, a2))
        set_now(eligible + timedelta(seconds=1))
        await sweep()
        s2, a2, l2 = read()
        assert (s2, a2) == ("PENDING", a + 1), (
            f"attempt {a + 1} not claimed 1 s after L+{_ref_backoff(a + 1)}s: {(s2, a2)}")
        assert l2 == now() + timedelta(seconds=30), f"attempt {a + 1} lease_until {l2}"
        trail.append(("after", a2))
        a, lease = a2, l2
    return trail


def test_vb1_sw_late_backoff_after_three_attempts_and_never_dropped(install: v.VB1Install,
                                                                     sim: Any,
                                                                     clock: v.FakeClock) -> None:
    """With LP-finish failing on every sweep, the lease-driven oracle above walks attempts 1 to
    11 (just-before / at / after each eligible instant; attempts 2-3 at lease expiry, 4 at
    L+60 s, 5 at L+120 s, ..., 8-11 at the 900 s cap); the observation is never dropped. After
    the fault clears, one sweep past the next eligible instant processes it exactly once."""
    from datetime import timedelta

    sweeper = v.sweepers(install, sim, clock, "s1")

    async def go() -> tuple[str, str]:
        sid, op = await _failed_op_with_booked_obs(install, sim, clock)
        v.set_hook(install, "m05_vb_late_finish", 1)

        def read() -> tuple[str, int, Any]:
            rows = v.q(install, "SELECT status, attempts, lease_until FROM"
                       " {schema}.m05_vb_late_observations WHERE op_id = %s", (op,))
            assert len(rows) == 1, rows
            return rows[0][0], rows[0][1], rows[0][2]

        def set_now(at: Any) -> None:
            clock.now = at

        await _drive_late_schedule(sweeper.sweep_late, read, set_now, clock)
        _status, a, lease = read()
        v.set_hook(install, "m05_vb_late_finish", 0)
        clock.now = lease + timedelta(seconds=_ref_backoff(a + 1) + 1)
        await sweeper.sweep_late()
        return sid, op

    sid, op = run(go())
    assert [(o["status"], o["attempts"], o["disposition"]) for o in _obs(install, op)] == [
        ("PROCESSED", _LATE_TARGET_ATTEMPTS + 1, "LATE_WRITE")]
    assert sorted(v.items(install, sid)).count(("late_write_after_resolution", "APPT-LATE-1")) == 1


class _RefLateObs:
    """In-memory model for the live schedule control. `rule(a, lease, claimed_at, now)` decides
    claimability; the correct rule is the frozen one above."""

    def __init__(self, clock: v.FakeClock, rule: Any, drop_after: int | None = None) -> None:
        self.clock, self.rule, self.drop_after = clock, rule, drop_after
        self.status, self.attempts, self.lease, self.claimed_at = "PENDING", 0, None, None

    async def sweep(self) -> None:
        from datetime import timedelta

        now = self.clock()
        if self.status != "PENDING":
            return
        if self.drop_after is not None and self.attempts >= self.drop_after:
            self.status = "DROPPED"
            return
        if self.lease is None or self.rule(self.attempts, self.lease, self.claimed_at, now):
            self.attempts += 1
            self.lease, self.claimed_at = now + timedelta(seconds=30), now
            # LP-finish faulted: rolls back, lease stays held

    def read(self) -> tuple[str, int, Any]:
        return self.status, self.attempts, self.lease


def test_vb1_sw_late_backoff_schedule_control() -> None:
    """Live control for the oracle above (Codex CP0 v1r1 R2): the frozen rule passes; each
    defective rule is rejected AT the step it breaks."""
    from datetime import timedelta

    def drive(rule: Any, drop_after: int | None = None) -> list[tuple[str, int]]:
        clock = v.FakeClock()
        obs = _RefLateObs(clock, rule, drop_after)

        def set_now(at: Any) -> None:
            clock.now = at

        return asyncio.run(_drive_late_schedule(obs.sweep, obs.read, set_now, clock))

    def correct(a: int, lease: Any, _c: Any, now: Any) -> bool:
        return bool(now > lease + timedelta(seconds=_ref_backoff(a + 1)))

    trail = drive(correct)
    assert trail[-1] == ("after", _LATE_TARGET_ATTEMPTS) and len(trail) == 1 + 3 * 10

    bad = {
        "no backoff": (lambda a, lease, _c, now: now > lease, "attempt 4 claimed before"),
        "inclusive boundary": (lambda a, lease, _c, now:
                               now >= lease + timedelta(seconds=_ref_backoff(a + 1)),
                               "attempt 2 claimed at"),
        "from claim time (v1r1 arithmetic)": (
            lambda a, _l, claimed, now: now > claimed + timedelta(seconds=_ref_backoff(a + 1)),
            "attempt 2 claimed before"),
        "uncapped": (lambda a, lease, _c, now:
                     now > lease + timedelta(seconds=60 * 2 ** max(a - 3, 0) if a >= 3 else 0),
                     "attempt 8 not claimed"),
        "backoff from attempt 1": (lambda a, lease, _c, now:
                                   now > lease + timedelta(seconds=60 * a),
                                   "attempt 2 not claimed"),
    }
    for name, (rule, msg) in bad.items():
        with pytest.raises(AssertionError, match=msg):
            drive(rule)
            pytest.fail(f"defective rule passed: {name}")
    with pytest.raises(AssertionError, match="attempt 6 claimed before|not claimed"):
        drive(correct, drop_after=5)


def test_vb1_sw_late_aged_pending_health_metric(install: v.VB1Install, sim: Any,
                                                clock: v.FakeClock) -> None:
    """vb_late_pending_aged: PENDING observations received more than 15 min before now. A
    PENDING observation 14 min old is not aged, 16 min old is; once PROCESSED it is not
    counted."""
    from haloflow.m05.vb_booking import LATE_PENDING_AGED_METRIC

    sweeper = v.sweepers(install, sim, clock, "s1")

    async def go() -> list[int]:
        sid, op = await _failed_op_with_booked_obs(install, sim, clock)  # received 13:05Z
        clock.now = clock.now.replace(hour=13, minute=19)
        v.set_hook(install, "m05_vb_late_finish", 1)
        got = []
        await sweeper.sweep_late()
        got.append((await sweeper.health_metrics())[LATE_PENDING_AGED_METRIC])
        clock.now = clock.now.replace(minute=21, second=30)
        await sweeper.sweep_late()
        got.append((await sweeper.health_metrics())[LATE_PENDING_AGED_METRIC])
        v.set_hook(install, "m05_vb_late_finish", 0)
        clock.advance(minutes=1)
        await sweeper.sweep_late()
        assert [o["status"] for o in _obs(install, op)] == ["PROCESSED"]
        clock.advance(minutes=1)
        await sweeper.sweep_late()
        got.append((await sweeper.health_metrics())[LATE_PENDING_AGED_METRIC])
        return got

    assert run(go()) == [0, 1, 0]


@pytest.mark.parametrize("point", ["late_between_claim_and_finish", "late_before_finish"])
def test_vb1_sw_late_stale_observation_lease_is_rejected(install: v.VB1Install, sim: Any,
                                                         clock: v.FakeClock, point: str) -> None:
    """Codex CP0 F7: s1 claims and is held (before its evidence read, or after the read and
    its lease re-check but before LP-finish); its lease expires; s2 claims and processes. On
    release s1's next gateway call is refused for its stale lease: before the read it makes
    NO evidence read; before finish its LP-finish changes nothing. Processed once, one item.
    Scope (v1r2, Codex CP0 v1r1 R5): this service row asserts the no-read / no-change
    behaviour only; the P0003 VB_STALE_LEASE code itself is pinned at the gateway by
    test_vb1_isolation_postgres.py::test_vb1_r5_stale_observation_lease_is_p0003."""
    held = v.Pauses()
    held.hold(point)
    s1 = v.sweepers(install, sim, clock, "s1", held)
    s2 = v.sweepers(install, sim, clock, "s2")

    async def go() -> tuple[str, str, int, int]:
        sid, op = await _failed_op_with_booked_obs(install, sim, clock)
        task = asyncio.create_task(s1.sweep_late())
        try:
            await asyncio.wait_for(held.reached(point), 20)
            reads_held = sim.calls["get_appointment"]
            _expire(clock)
            await s2.sweep_late()
            assert [o["status"] for o in _obs(install, op)] == ["PROCESSED"]
            snapshot = (_obs(install, op), v.items(install, sid))
            reads_s2 = sim.calls["get_appointment"]
            held.release(point)
            await asyncio.wait_for(task, 20)
        finally:
            await v.settle(task)
        assert (_obs(install, op), v.items(install, sid)) == snapshot
        return sid, op, reads_held, reads_s2

    sid, op, reads_held, reads_s2 = run(go())
    s2_reads = reads_s2 - reads_held
    assert s2_reads == 1
    assert sim.calls["get_appointment"] == reads_s2  # s1 made no read after release
    if point == "late_between_claim_and_finish":
        assert reads_held == 0  # s1 was held before any evidence read
    assert [(o["attempts"], o["disposition"]) for o in _obs(install, op)] == [(2, "LATE_WRITE")]
    assert sorted(v.items(install, sid)).count(("late_write_after_resolution", "APPT-LATE-1")) == 1


# --- T60 (X25): LR before finalization; LP-claim waits for the terminal op ------------------------


def test_vb1_t60_lr_while_non_terminal_then_f_unres_then_lo3(install: v.VB1Install, sim: Any,
                                                             clock: v.FakeClock) -> None:
    rpause = v.Pauses()
    rpause.hold("recovery_after_attribution")
    wpause = v.Pauses()
    wpause.hold("after_lease_check")
    w1 = v.service(install, sim, clock, "w1", wpause)

    async def go() -> tuple[str, int]:
        sid = await verified(w1)
        o = await offer(w1, sid)
        worker = asyncio.create_task(book(w1, sid, o))
        await wpause.reached("after_lease_check")
        _expire(clock)
        rec = asyncio.create_task(v.recovery(install, sim, clock, "r1", rpause).recover_once())
        await rpause.reached("recovery_after_attribution")  # R read ABSENT and paused
        wpause.release("after_lease_check")
        await worker  # books; B2 rejected; LR commits while the op is non-terminal
        assert [o["status"] for o in _obs(install)] == ["PENDING"]
        await v.sweepers(install, sim, clock).sweep_late()  # LP-claim refuses: op non-terminal
        attempts = int(_obs(install)[0]["attempts"])
        rpause.release("recovery_after_attribution")
        await rec  # F-unres
        await v.sweepers(install, sim, clock).sweep_late()
        return sid, attempts

    sid, attempts_while_open = run(go())
    assert attempts_while_open == 0
    (ref,) = [a.appointment_ref for a in sim.active_appointments(v.CLINIC_A)]
    assert [(o["status"], o["disposition"]) for o in _obs(install)] == [
        ("PROCESSED", "LATE_WRITE")]
    assert ("late_write_after_resolution", ref) in v.items(install, sid)
    v.assert_session(install, sid, status="PENDING_STAFF")


# --- T63: concurrent consumers; duplicate delivery ------------------------------------------------


@pytest.mark.parametrize("variant", ["two_consumers", "duplicate_delivery"])
def test_vb1_t63_one_transition_one_item(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                         variant: str) -> None:
    async def go() -> tuple[str, str]:
        w1 = v.service(install, sim, clock, "w1")
        sid = await verified(w1)
        o = await offer(w1, sid)
        sim.arm("validation_error")
        await book(w1, sid, o)
        op = v.ops_of(install, sid)[0]["op_id"]
        for _ in range(3 if variant == "duplicate_delivery" else 1):
            out = _lr(install, sid, op, "BOOKED", "APPT-LATE-2")
            assert out["outcome"] == "success", out
        a, b = v.sweepers(install, sim, clock, "s1"), v.sweepers(install, sim, clock, "s2")
        await asyncio.gather(a.sweep_late(), b.sweep_late())
        return sid, op

    sid, op = run(go())
    got = _obs(install, op)
    assert len(got) == 1 and got[0]["status"] == "PROCESSED" and got[0]["attempts"] == 1
    v.assert_items(install, sid, {("late_write_after_resolution", "APPT-LATE-2")})


# --- T64: evidence read failure or inactive never suppresses the item ----------------------------


@pytest.mark.parametrize(("fault", "evidence"), [("readback_fail", "UNKNOWN"),
                                                 ("readback_inactive", "INACTIVE")])
def test_vb1_t64_evidence_does_not_gate_the_item(install: v.VB1Install, sim: Any,
                                                 clock: v.FakeClock, fault: str,
                                                 evidence: str) -> None:
    async def go() -> tuple[str, str]:
        w1 = v.service(install, sim, clock, "w1")
        sid = await verified(w1)
        o = await offer(w1, sid)
        sim.arm("validation_error")
        await book(w1, sid, o)
        op = v.ops_of(install, sid)[0]["op_id"]
        sim.external_book(v.CLINIC_A, "SLOT-NY-0001", "P1")
        (ref,) = [a.appointment_ref for a in sim.active_appointments(v.CLINIC_A)]
        assert _lr(install, sid, op, "BOOKED", ref)["outcome"] == "success"
        sim.arm(fault)
        await v.sweepers(install, sim, clock).sweep_late()
        return sid, ref

    sid, ref = run(go())
    assert [(o["status"], o["evidence"], o["disposition"]) for o in _obs(install)] == [
        ("PROCESSED", evidence, "LATE_WRITE")]
    v.assert_items(install, sid, {("late_write_after_resolution", ref)})


# --- T65: the rule table LO1-LO7 against real terminal operations ---------------------------------


async def _terminal(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                    state: str) -> tuple[str, str, str | None]:
    """Drive a real op to `state`; returns (session, op, stored appointment_ref)."""
    w1 = v.service(install, sim, clock, "w1")
    sid = await verified(w1)
    o = await offer(w1, sid)
    if state == "VERIFIED":
        await book(w1, sid, o)
    elif state == "UNRESOLVED_WRITTEN":
        sim.arm("readback_fail")
        await book(w1, sid, o)
    elif state == "UNRESOLVED_INTENT":
        dying = v.Pauses()
        dying.kill("after_book_return")
        sim.arm("error_before_write")
        await _killed(book(v.service(install, sim, clock, "w1", dying), sid, o))
        _expire(clock)
        await v.recovery(install, sim, clock).recover_once()
    else:  # FAILED
        sim.arm("validation_error")
        await book(w1, sid, o)
    op = v.ops_of(install, sid)[0]
    return sid, str(op["op_id"]), op["appointment_ref"]


LO_ROWS = [
    # (rule, terminal state, observation kind, ref ("st" = the stored ref), disposition, item)
    ("LO1", "VERIFIED", "BOOKED", "st", "CONSISTENT", None),
    ("LO2", "UNRESOLVED_WRITTEN", "BOOKED", "st", "KNOWN_UNRESOLVED", None),
    ("LO3-unres", "UNRESOLVED_INTENT", "BOOKED", "APPT-X", "LATE_WRITE", "late_write"),
    ("LO3-written", "UNRESOLVED_WRITTEN", "BOOKED", "APPT-X", "LATE_WRITE", "late_write"),
    ("LO3-failed", "FAILED", "BOOKED", "APPT-X", "LATE_WRITE", "late_write"),
    ("LO4", "VERIFIED", "BOOKED", "APPT-X", "DIVERGENT", "late_write"),
    ("LO5-conflict", "VERIFIED", "CONFLICT", None, "DIVERGENT", "contradiction"),
    ("LO5-rejected", "VERIFIED", "REJECTED", None, "DIVERGENT", "contradiction"),
    ("LO6-failed", "FAILED", "CONFLICT", None, "NO_EFFECT", None),
    ("LO6-unres", "UNRESOLVED_INTENT", "REJECTED", None, "NO_EFFECT", None),
    ("LO7-verified", "VERIFIED", "UNKNOWN", None, "NO_INFO", None),
    ("LO7-failed", "FAILED", "UNKNOWN", None, "NO_INFO", None),
]


@pytest.mark.parametrize(("rule", "state", "kind", "ref", "disposition", "item"), LO_ROWS,
                         ids=[r[0] for r in LO_ROWS])
def test_vb1_t65_rule_table(install: v.VB1Install, sim: Any, clock: v.FakeClock, rule: str,
                            state: str, kind: str, ref: str | None, disposition: str,
                            item: str | None) -> None:
    async def go() -> tuple[str, str, str | None, set[tuple[str, str]], dict[str, Any]]:
        sid, op, st = await _terminal(install, sim, clock, state)
        before = v.items(install, sid)
        session_before = v.session_row(install, sid)
        observed = st if ref == "st" else ref
        out = _lr(install, sid, op, kind, observed)
        assert out["outcome"] == "success", out
        await v.sweepers(install, sim, clock).sweep_late()
        return sid, op, observed, before, session_before

    sid, op, observed, before, session_before = run(go())
    expected = set(before)
    if item == "late_write":
        assert observed is not None
        expected.add(("late_write_after_resolution", observed))
    elif item == "contradiction":
        expected.add(("late_result_contradiction", op))
    v.assert_items(install, sid, expected)
    assert [(o["status"], o["disposition"]) for o in _obs(install, op)] == [
        ("PROCESSED", disposition)], rule
    assert v.session_row(install, sid) == session_before  # LR/LP never change the session
