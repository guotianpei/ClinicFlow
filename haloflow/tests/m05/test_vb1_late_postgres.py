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
import contextlib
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
        worker: str = "w1") -> dict[str, Any]:
    return v.gw(install, "late_receive", {"clinic_id": v.CLINIC_A, "session_id": sid,
                                          "op_id": op_id, "worker_id": worker, "kind": kind,
                                          "appointment_ref": ref})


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
        sim.arm("attribution_read_fail", times=2)  # S and L both UNKNOWN: UNDETERMINED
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


# --- T58 (X23): the documented L-limit ------------------------------------------------------------


@pytest.mark.parametrize("variant", ["killed_after_return", "ack_lost_after_commit"])
def test_vb1_t58_documented_boundary_no_observation(install: v.VB1Install, sim: Any,
                                                    clock: v.FakeClock, variant: str) -> None:
    pauses = v.Pauses()
    pauses.hold("after_lease_check")
    if variant == "killed_after_return":
        pauses.kill("after_book_return")
    w1 = v.service(install, sim, clock, "w1", pauses)

    async def go() -> str:
        sid = await verified(w1)
        o = await offer(w1, sid)
        if variant == "ack_lost_after_commit":
            sim.arm("ack_lost_after_commit")
        task = asyncio.create_task(book(w1, sid, o))
        await pauses.reached("after_lease_check")
        _expire(clock)
        await v.recovery(install, sim, clock).recover_once()  # nothing written yet: ABSENT
        pauses.release("after_lease_check")
        with contextlib.suppress(v.WorkerKilled):
            await task
        await v.sweepers(install, sim, clock).sweep_late()
        return sid

    sid = run(go())
    assert n_appointments(sim) == 1  # the appointment exists in the simulator
    assert _obs(install) == []  # LIMIT: no observation, no late item (v1r5 T58, literal)
    assert v.q(install, "SELECT reason, may_land_late FROM {schema}.m05_vb_items WHERE"
               " session_id = %s", (sid,)) == [("write_unconfirmed_none_found", True)]
    v.assert_session(install, sid, status="PENDING_STAFF")
    assert sim.calls["book"] == 1


# --- T59 (X24): LP-finish item fault; restart between claim and finish ----------------------------


@pytest.mark.parametrize("variant", ["fault", "restart"])
def test_vb1_t59_lp_finish_fault_or_restart_then_processed_once(
        install: v.VB1Install, sim: Any, clock: v.FakeClock, variant: str) -> None:
    async def go() -> tuple[str, str]:
        w1 = v.service(install, sim, clock, "w1")
        sid = await verified(w1)
        o = await offer(w1, sid)
        sim.arm("validation_error")
        await book(w1, sid, o)  # F-fail (iv): op FAILED, st null
        op = v.ops_of(install, sid)[0]["op_id"]
        out = _lr(install, sid, op, "BOOKED", "APPT-LATE-1")
        assert out["outcome"] == "success", out
        if variant == "fault":
            v.set_hook(install, "m05_vb_late_finish", 1)
            await v.sweepers(install, sim, clock).sweep_late()
            assert [(o["status"], o["attempts"]) for o in _obs(install, op)] == [("PENDING", 1)]
            assert ("late_write_after_resolution", "APPT-LATE-1") not in v.items(install, sid)
        else:
            dying = v.Pauses()
            dying.kill("late_between_claim_and_finish")
            await _killed(v.sweepers(install, sim, clock, "s1", dying).sweep_late())
            assert [o["status"] for o in _obs(install, op)] == ["PENDING"]
            _expire(clock)
        await v.sweepers(install, sim, clock, "s2").sweep_late()
        return sid, op

    sid, op = run(go())
    assert [(o["status"], o["disposition"]) for o in _obs(install, op)] == [
        ("PROCESSED", "LATE_WRITE")]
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
