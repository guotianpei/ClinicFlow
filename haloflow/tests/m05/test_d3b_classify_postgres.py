"""Appointment verification D3b slice 2: B07-B14 (RED BY DESIGN on dd0152a).

Classified recovery (EXE-06, EXE-11) and concurrent joins (EXE-04). Pins: "SLICE 2 PINS" in
the d3b_support docstring (pins v1 31bb53d2; Codex 2026-11-30T14:37:30Z,
`codex_d3b-slice2-interface-review.md`, including its additions: late wake-up, denial after
claim before authorize, no fourth backoff on exhaustion, a classified error recovered after
a lost reply, and a repeated classification counted once).

Expected red causes on dd0152a: `m05_av_claim_v2`, `m05_av_fail`, `m05_av_resume` and the
slice-2 tables do not exist; the worker neither classifies error results nor claims through
claim_v2. B07's join assertions may already hold on dd0152a for the D3a claim; its claim_v2
calls cannot.

Time: retry eligibility reads av_now() (the slice-1 seam, moved with `b.advance`); failure
times are anchored on it (`failed_at`), so `next_due_at - failed_at` is exact. Real audit and
evidence times are untouched.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import d3a_support as d
import d3b_support as b
import m02_support
import psycopg
import pytest
import sa_support as sa

pytestmark = pytest.mark.postgres

PAST_WINDOW = b.SEND_WINDOW_S + b.SKEW_S + 1
OP = b.MEMBERSHIP_OP
ANTHEM, SENTARA = "SYN-ANTHEM", "SYN-SENTARA"
ALT_OP = "SIM.generic_elig.v1"


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[b.D3BInstall]:
    yield from b.module_install(request, m02_ids, m05_reset, f"d3bs2:{request.node.name}")


@pytest.fixture
def other(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
          m05_reset: Any) -> Iterator[b.D3BInstall]:
    yield from b.module_install(request, m02_ids, m05_reset, f"d3bs2-o:{request.node.name}")


def at(seconds: float) -> str:
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=seconds)
    return base.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def appt(inst: d.D3AInstall, **cov: Any) -> tuple[str, str, int]:
    ref, _patient, rev = d.appointment(inst, **cov)
    return ref, d.membership_key(inst, ref), rev


def setup(install: d.D3AInstall, **cov: Any) -> tuple[d.D3AInstall, str, str, int]:
    inst = d.ready(install)
    return (inst, *appt(inst, **cov))


def run(inst: d.D3AInstall, payer: b.SimPayer, ref: str, key: str, worker: str) -> str:
    return asyncio.run(b.run_once(inst, payer, ref, key, worker))


def ids(inst: d.D3AInstall, ref: str) -> list[str]:
    return [str(r[0]) for r in b.attempts_of(inst, ref)]


def gap(row: dict[str, Any]) -> float:
    return float((row["next_due_at"] - row["failed_at"]).total_seconds())


def published(inst: d.D3AInstall, ref: str) -> None:
    assert d.outcome(d.reassess(inst, ref, at(-5))) == "published"


def claimed_v2(inst: d.D3AInstall, ref: str, key: str, rev: int,
               worker: str = d.W1) -> tuple[str, int]:
    published(inst, ref)
    got = b.claim_v2(inst, ref, key, rev, worker)
    assert d.outcome(got) == "inserted", got
    return str(got["attempt_id"]), int(got["lease_epoch"])


def guard_refuses(inst: d.D3AInstall, ref: str, key: str, rev: int) -> None:
    """The shared insertion guard: even the unchanged D3a claim cannot create the row."""
    before = len(ids(inst, ref))
    with pytest.raises(psycopg.Error, match="RETRY_NOT_ELIGIBLE"):
        d.claim(inst, ref, key, rev, b.W3)
    assert len(ids(inst, ref)) == before


class Holder:
    """Two real sessions with OBSERVED contention (Codex 14:53Z): session 1 runs `hold`
    inside an open transaction and records its backend pid; session 2 runs `wait`. Before
    release the main thread observes, within 5 s, a database session whose
    pg_blocking_pids contains session 1's pid. Thread exceptions are re-raised; release and
    join always happen."""

    def __init__(self, inst: d.D3AInstall) -> None:
        self.inst = inst
        self.held, self.release = threading.Event(), threading.Event()
        self.pid: int | None = None
        self.results: dict[str, Any] = {}
        self.errors: list[BaseException] = []

    def run(self, hold: Any, wait: Any) -> dict[str, Any]:
        def first() -> None:
            try:
                with sa.runtime_conn(self.inst) as conn, conn.transaction():
                    self.pid = int(conn.info.backend_pid)
                    self.results["first"] = hold(conn)
                    self.held.set()
                    self.release.wait(10)
            except BaseException as error:  # noqa: BLE001 - re-raised in the main thread
                self.errors.append(error)
                self.held.set()

        def second() -> None:
            try:
                self.held.wait(10)
                if not self.errors:
                    self.results["second"] = wait()
            except BaseException as error:  # noqa: BLE001 - re-raised in the main thread
                self.errors.append(error)

        t1, t2 = threading.Thread(target=first), threading.Thread(target=second)
        t1.start()
        t2.start()
        try:
            assert self.held.wait(10), "session 1 never held its transaction"
            if self.errors:
                raise self.errors[0]
            assert self.blocked_within(5.0), "session 2 never waited on session 1"
            assert "second" not in self.results
        finally:
            self.release.set()
            t1.join(15)
            t2.join(15)
        if self.errors:
            raise self.errors[0]
        assert not t1.is_alive() and not t2.is_alive()
        return self.results

    def blocked_within(self, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            got = d.q(self.inst, "SELECT count(*) FROM pg_catalog.pg_stat_activity AS a"
                      " WHERE %s = ANY (pg_catalog.pg_blocking_pids(a.pid))", (self.pid,))
            if int(got[0][0]) >= 1:
                return True
            time.sleep(0.05)
        return False


# --- B07 joins in every unresolved state, and a real two-session race ----------------------

@pytest.mark.parametrize("state", ["acknowledged", "reconciling", "response_received",
                                   "normalized"])
def test_d3b_b07_equivalent_claims_join_every_unresolved_state(install: b.D3BInstall,
                                                               state: str) -> None:
    """acknowledged and reconciling are reached through the real gateways; response_received
    and normalized (transaction-internal in T14, P4) are seeded for index coverage. In each,
    claim_v2 and the D3a claim both join the one open attempt: no second row."""
    inst, ref, key, rev = setup(install)
    attempt, epoch = claimed_v2(inst, ref, key, rev)
    assert d.outcome(b.authorize_send(inst, attempt, d.W1, epoch, rev)) == "authorized"
    if state == "acknowledged":
        assert d.outcome(b.acknowledge(inst, attempt, d.W1, epoch)) == "acknowledged"
    elif state == "reconciling":
        b.set_db_offset(inst, PAST_WINDOW)
        assert d.outcome(b.begin_reconcile(inst, attempt, d.W1, epoch)) == "reconciling"
    else:
        d.q(inst, "UPDATE {s}.m05_av_attempts SET state = %s WHERE attempt_id = %s",
            (state, attempt))                                  # SEEDED (P4 index coverage)
    assert d.attempt_row(inst, attempt)[0] == state
    v2 = b.claim_v2(inst, ref, key, rev, d.W2)
    assert (d.outcome(v2), v2["attempt_id"]) == ("joined", attempt)
    d3a = d.claim(inst, ref, key, rev, b.W3)
    assert (d.outcome(d3a), d3a["attempt_id"]) == ("joined", attempt)
    assert ids(inst, ref) == [attempt]


def test_d3b_b07_two_session_claim_v2_race_joins_one_id(install: b.D3BInstall) -> None:
    """Session 1 holds claim_v2 open inside its transaction; session 2's claim_v2 is observed
    waiting on session 1 (pg_blocking_pids), and once session 1 commits it joins the same
    attempt id."""
    inst, ref, key, rev = setup(install)
    published(inst, ref)
    results = Holder(inst).run(
        lambda conn: d.gw_in(conn, inst, "m05_av_claim_v2", appointment_ref=ref,
                             question_key=key, context_revision=rev, operation_ref=OP,
                             request_digest="0" * 64, worker=d.W1),
        lambda: b.claim_v2(inst, ref, key, rev, d.W2))
    assert d.outcome(results["first"]) == "inserted"
    assert d.outcome(results["second"]) == "joined"
    assert results["second"]["attempt_id"] == results["first"]["attempt_id"]
    assert len(ids(inst, ref)) == 1


# --- B08 transient twice, then ok; replay counted once; serialisation ---------------------

def test_d3b_b08_transient_twice_then_ok(install: b.D3BInstall) -> None:
    """Two failed(transient) attempts, due 60 s and then 300 s after their (anchored)
    failure; no attempt before either due time; the third attempt settles. Three receipts.
    A replayed classification is `already_failed` and consumes the budget once."""
    inst, ref, key, _rev = setup(install)
    payer = b.SimPayer({(OP, 1): "transient", (OP, 2): "transient"})
    assert run(inst, payer, ref, key, b.W1) == "failed:transient"
    (a1,) = ids(inst, ref)
    f1 = b.failure(inst, a1)
    assert (f1["state"], f1["failure_class"], f1["failure_code"]) == (
        "failed", "transient", "sim_transient")
    assert gap(f1) == 60
    assert b.budget(inst, ref) == {"used": 1, "next_due_at": f1["next_due_at"],
                                   "exhausted": False, "exhausted_reason": None}
    replay = b.fail(inst, a1, b.W1, 1, "transient", "sim_transient")
    assert d.outcome(replay) == "already_failed"
    assert b.budget(inst, ref)["used"] == 1 and b.staff_work(inst, ref) == []

    b.advance(inst, payer, 30)
    assert run(inst, payer, ref, key, b.W1) == "retry_not_due"
    assert ids(inst, ref) == [a1] and list(payer.receipts) == [a1]
    b.advance(inst, payer, 30)
    assert run(inst, payer, ref, key, b.W1) == "failed:transient"
    a1_, a2 = ids(inst, ref)
    assert a1_ == a1
    f2 = b.failure(inst, a2)
    assert gap(f2) == 300
    assert b.budget(inst, ref)["used"] == 2

    # F5 (PT GREEN): av_now() is clock_timestamp() + offset, so real time keeps running; the
    # not-yet-due check sits 60 s before the due time (was 1 s), the eligible step at it.
    b.advance(inst, payer, 240)
    assert run(inst, payer, ref, key, b.W1) == "retry_not_due"
    assert len(ids(inst, ref)) == 2
    b.advance(inst, payer, 60)
    assert run(inst, payer, ref, key, b.W1) == "settled"
    rows = b.attempts_of(inst, ref)
    assert [r[1] for r in rows] == ["failed", "failed", "settled"]
    assert list(payer.receipts) == [str(r[0]) for r in rows]      # three receipts
    assert len(b.evidence_for(inst, str(rows[2][0]))) == 1
    assert b.staff_work(inst, ref) == []


def test_d3b_b08_failure_and_claim_serialise(install: b.D3BInstall) -> None:
    """A transient classification held open in session 1; a competing claim_v2 is observed
    waiting on it (pg_blocking_pids), then sees the committed schedule (retry_not_due) and
    creates no row."""
    inst, ref, key, rev = setup(install)
    attempt, epoch = claimed_v2(inst, ref, key, rev)
    assert d.outcome(b.authorize_send(inst, attempt, d.W1, epoch, rev)) == "authorized"
    held = Holder(inst).run(
        lambda conn: d.gw_in(conn, inst, "m05_av_fail", attempt_id=attempt, worker=d.W1,
                             lease_epoch=epoch, failure_class="transient",
                             failure_code="sim_transient"),
        lambda: b.claim_v2(inst, ref, key, rev, d.W2))
    results = {"fail": held["first"], "claim": held["second"]}
    assert (d.outcome(results["fail"]), results["fail"]["retry"]) == ("failed", "scheduled")
    assert d.outcome(results["claim"]) == "retry_not_due"
    assert ids(inst, ref) == [attempt]


# --- B09 the budget: 4 attempts, never a fifth ----------------------------------------------

def test_d3b_b09_budget_spans_ids_restarts_and_owners(install: b.D3BInstall) -> None:
    """transient x4 across worker restarts and owners: backoffs 60, 300, 900 recorded; the
    fourth failure exhausts the budget (`budget`) with no next due (no fourth backoff
    element); a fifth claim creates no attempt and no receipt by either claim path; staff
    work for attempt 4."""
    inst, ref, key, rev = setup(install)
    payer = b.SimPayer({(OP, n): "transient" for n in range(1, 6)})
    workers = (b.W1, b.W2, b.W3, b.W1)
    for n, worker in enumerate(workers):
        if n:
            b.advance(inst, payer, b.BACKOFF_S[n - 1])
        assert run(inst, payer, ref, key, worker) == "failed:transient", n
    attempts = ids(inst, ref)
    assert len(attempts) == 4
    assert [gap(b.failure(inst, a)) for a in attempts[:3]] == [60, 300, 900]
    last = b.failure(inst, attempts[3])
    assert last["next_due_at"] is None
    assert b.budget(inst, ref) == {"used": 3, "next_due_at": None, "exhausted": True,
                                   "exhausted_reason": "budget"}
    assert b.staff_work(inst, ref) == [(attempts[3], "budget", True)]

    b.advance(inst, payer, 3600)
    assert run(inst, payer, ref, key, b.W2) == "retry_exhausted"
    assert d.outcome(b.claim_v2(inst, ref, key, rev, b.W2)) == "retry_exhausted"
    guard_refuses(inst, ref, key, rev)
    assert ids(inst, ref) == attempts
    assert list(payer.receipts) == attempts and payer.submits == attempts   # four, not five
    assert b.staff_work(inst, ref) == [(attempts[3], "budget", True)]


# --- B10 the appointment deadline ----------------------------------------------------------

def deadline_appt(inst: d.D3AInstall) -> tuple[str, str, int]:
    """An appointment whose deadline (start - 2 h) is 90 s after now (T)."""
    return appt(inst, days=(b.DEADLINE_LEAD_S + 90) / 86400)


def test_d3b_b10_deadline_allows_t60_and_refuses_t360(install: b.D3BInstall) -> None:
    """Deadline T+90: the T+60 retry runs; when it fails transient its next due is T+360,
    past the deadline, so it is refused (`deadline`, the candidate kept), staff work is
    created, and no third attempt is ever made."""
    inst = d.ready(install)
    ref, key, rev = deadline_appt(inst)
    payer = b.SimPayer({(OP, 1): "transient", (OP, 2): "transient"})
    assert run(inst, payer, ref, key, b.W1) == "failed:transient"
    (a1,) = ids(inst, ref)
    assert gap(b.failure(inst, a1)) == 60
    b.advance(inst, payer, 60)
    assert run(inst, payer, ref, key, b.W1) == "failed:transient"
    _a1, a2 = ids(inst, ref)
    f2 = b.failure(inst, a2)
    assert gap(f2) == 300
    assert b.budget(inst, ref) == {"used": 1, "next_due_at": f2["next_due_at"],
                                   "exhausted": True, "exhausted_reason": "deadline"}
    assert b.staff_work(inst, ref) == [(a2, "deadline", True)]
    b.advance(inst, payer, 300)
    assert run(inst, payer, ref, key, b.W1) == "retry_exhausted"
    guard_refuses(inst, ref, key, rev)
    assert ids(inst, ref) == [a1, a2] and list(payer.receipts) == [a1, a2]


def test_d3b_b10_late_wake_up_cannot_authorize(install: b.D3BInstall) -> None:
    """A retry due at T+60 (inside the deadline) that is first woken at T+100 (past it) is
    refused at claim time (`retry_deadline_passed`): no attempt, no receipt; the budget is
    exhausted (`deadline`) and the last attempt gets staff work once."""
    inst = d.ready(install)
    ref, key, rev = deadline_appt(inst)
    payer = b.SimPayer({(OP, 1): "transient"})
    assert run(inst, payer, ref, key, b.W1) == "failed:transient"
    (a1,) = ids(inst, ref)
    b.advance(inst, payer, 100)
    assert run(inst, payer, ref, key, b.W1) == "retry_deadline_passed"
    assert ids(inst, ref) == [a1] and list(payer.receipts) == [a1]
    assert b.budget(inst, ref)["exhausted_reason"] == "deadline"
    assert run(inst, payer, ref, key, b.W2) == "retry_exhausted"
    guard_refuses(inst, ref, key, rev)
    assert b.staff_work(inst, ref) == [(a1, "deadline", True)]


# --- B11 / B12 permanent and unsupported ----------------------------------------------------

def test_d3b_b11_permanent_stops_with_one_staff_item(install: b.D3BInstall) -> None:
    inst, ref, key, rev = setup(install)
    payer = b.SimPayer({(OP, 1): "permanent"})
    assert run(inst, payer, ref, key, b.W1) == "failed:permanent"
    (a1,) = ids(inst, ref)
    f = b.failure(inst, a1)
    assert (f["state"], f["failure_class"], f["failure_code"], f["next_due_at"]) == (
        "failed", "permanent", "sim_permanent", None)
    assert d.outcome(b.fail(inst, a1, b.W1, 1, "permanent", "sim_permanent")) \
        == "already_failed"
    assert b.staff_work(inst, ref) == [(a1, "permanent", True)]       # once, after replay
    assert b.budget(inst, ref) == {"used": 0, "next_due_at": None, "exhausted": True,
                                   "exhausted_reason": "permanent"}
    assert run(inst, payer, ref, key, b.W1) == "retry_exhausted"
    guard_refuses(inst, ref, key, rev)
    assert payer.submits == [a1] and b.evidence_for(inst, a1) == []


def test_d3b_b12_unsupported_blocks_the_route_for_this_revision(install: b.D3BInstall) -> None:
    """Reason, retry state and submit count are asserted separately."""
    inst, ref, key, rev = setup(install)
    payer = b.SimPayer({(OP, 1): "unsupported"})
    assert run(inst, payer, ref, key, b.W1) == "failed:unsupported"
    (a1,) = ids(inst, ref)
    # reason
    f = b.failure(inst, a1)
    assert (f["failure_class"], f["failure_code"]) == ("unsupported", "sim_unsupported")
    assert b.route_blocks(inst, ref) == [(rev, OP, a1)]
    assert b.staff_work(inst, ref) == [(a1, "unsupported", True)]
    # retry state
    assert f["next_due_at"] is None
    assert b.budget(inst, ref)["exhausted_reason"] == "unsupported"
    assert d.outcome(b.claim_v2(inst, ref, key, rev, b.W2)) == "route_blocked"
    guard_refuses(inst, ref, key, rev)
    # submit count
    assert run(inst, payer, ref, key, b.W1) == "route_blocked"
    assert payer.submits == [a1] and ids(inst, ref) == [a1]


# --- B13 access denial: scope, claimed-before-denial, pause/resume, revocation ---------------

def test_d3b_b13_access_denial_scope(install: b.D3BInstall, other: b.D3BInstall) -> None:
    inst = d.ready(install)
    oth = d.ready(other)
    a_ref, a_key, _ = appt(inst, payer=ANTHEM)           # will be denied
    b_ref, b_key, b_rev = appt(inst, payer=ANTHEM)       # another question, same binding
    c_ref, c_key, c_rev = appt(inst, payer=ANTHEM)       # claimed BEFORE the denial (v2)
    e_ref, e_key, e_rev = appt(inst, payer=ANTHEM)       # claimed BEFORE the denial (D3a)
    f_ref, f_key, f_rev = appt(inst, payer=ANTHEM)       # claimed BEFORE the denial (t179)
    x1_ref, x1_key, x1_rev = appt(inst, payer=ANTHEM)    # alternate operation, before
    x2_ref, x2_key, x2_rev = appt(inst, payer=ANTHEM)    # alternate operation, after
    s_ref, s_key, _ = appt(inst, payer=SENTARA)          # another payer
    o_ref, o_key, _ = appt(oth, payer=ANTHEM)            # another tenant

    # invariant traced: one connection (capability record) per payer and operation
    routing = d.q(inst, "SELECT {s}.av_routing(%s)", (a_ref,))[0][0]
    pairs = [(c["payer"], c["operation_ref"]) for c in routing["config"]["capabilities"]]
    assert len(pairs) == len(set(pairs)) and (ANTHEM, OP) in pairs

    c_attempt, c_epoch = claimed_v2(inst, c_ref, c_key, c_rev)
    e_attempt, e_epoch = claimed_v2(inst, e_ref, e_key, e_rev)
    f_attempt, f_epoch = claimed_v2(inst, f_ref, f_key, f_rev)
    # the eligible alternate operation on the same payer, BEFORE the denial: exact outcome
    published(inst, x1_ref)
    before = b.claim_v2(inst, x1_ref, x1_key, x1_rev, b.W2, operation_ref=ALT_OP)
    assert d.outcome(before) == "inserted", before

    payer = b.SimPayer({(OP, 1): "access_denied"})
    assert run(inst, payer, a_ref, a_key, b.W1) == "failed:access_denied"
    (denied,) = ids(inst, a_ref)
    assert b.connection_issues(inst) == [(ANTHEM, OP, denied, None)]
    assert b.staff_work(inst, a_ref) == [(denied, "access_denied", True)]

    # another question on the same tenant/payer/operation: refused, no row (both paths)
    assert run(inst, payer, b_ref, b_key, b.W1) == "connection_issue"
    assert ids(inst, b_ref) == []
    with pytest.raises(psycopg.Error, match="RETRY_NOT_ELIGIBLE"):
        d.claim(inst, b_ref, b_key, b_rev, b.W3)
    # claimed before the denial, authorized after it, through BOTH paths: never dispatched
    # (the insertion guard cannot cover an already claimed attempt)
    got = b.authorize_send_v2(inst, c_attempt, d.W1, c_epoch, c_rev)
    assert (d.outcome(got), got["reason"]) == ("cancelled", "connection_issue")
    with pytest.raises(psycopg.Error, match="CONNECTION_ISSUE"):
        d.authorize(inst, e_attempt, d.W1, e_epoch, e_rev)          # D3a path: shared guard
    with pytest.raises(psycopg.Error, match="CONNECTION_ISSUE"):
        b.authorize_send(inst, f_attempt, d.W1, f_epoch, f_rev)     # merged t179: shared guard
    assert d.attempt_row(inst, e_attempt)[0] == "claimed"
    assert d.attempt_row(inst, f_attempt)[0] == "claimed"
    assert not {c_attempt, e_attempt, f_attempt} & set(payer.submits)
    # the same eligible alternate operation AFTER the denial, on an equivalent fixture:
    # the same exact outcome
    published(inst, x2_ref)
    after = b.claim_v2(inst, x2_ref, x2_key, x2_rev, b.W2, operation_ref=ALT_OP)
    assert d.outcome(after) == d.outcome(before) == "inserted", after

    # another payer: proceeds, same transport and guarantees, no credential substitution
    assert run(inst, payer, s_ref, s_key, b.W1) == "settled"
    (s_attempt,) = ids(inst, s_ref)
    request = dict(payer.requests)[s_attempt]
    assert set(request) == {"attempt_id", "appointment_ref", "question_key", "operation_ref",
                            "submit_by", "request"}      # slice 3: the bound request
    bound = b.binding(inst, s_attempt)
    assert (bound["send_transport"], sorted(bound["send_guarantees"])) == (
        b.SIM_TRANSPORT, sorted(b.GUARANTEES))
    # another tenant: unaffected
    other_payer = b.SimPayer()
    assert run(oth, other_payer, o_ref, o_key, b.W1) == "settled"
    assert b.connection_issues(oth) == []

    # pause then resume clears the pause only; the denial stays
    d.restrict(inst, OP)
    p_ref, p_key, _ = appt(inst, payer=SENTARA)
    paused = run(inst, payer, p_ref, p_key, b.W1)
    # The pause bumps restrictions_version, so the run reassesses first and the route for
    # the paused operation is no longer automatic. Slice 2 saw av_gate cancel the claimed
    # attempt (cancelled:route_unavailable); slice 3's claim_v3 derives the route before it
    # inserts, so the refusal comes back from the claim and NO attempt row exists (design v1
    # §claim_v3, route_unavailable). Slice-3 green amendment of the slice-2 green correction.
    assert paused == "route_unavailable", paused
    assert ids(inst, p_ref) == []
    assert d.outcome(b.resume(inst, OP)) == "resumed"
    r_ref, r_key, _ = appt(inst, payer=SENTARA)
    assert run(inst, payer, r_ref, r_key, b.W1) == "settled"
    assert run(inst, payer, b_ref, b_key, b.W1) == "connection_issue"
    assert b.connection_issues(inst) == [(ANTHEM, OP, denied, None)]

    # resume never clears a revocation
    assert d.outcome(b.revoke(inst, "CHECK_M")) == "applied"
    assert d.outcome(b.resume(inst, "CHECK_M")) == "resumed"
    assert d.q(inst, "SELECT count(*) FROM {s}.m05_av_restrictions"
               " WHERE kind = 'revocation' AND operation_ref = 'CHECK_M'")[0][0] == 1
    assert "CHECK_M" not in d.q(inst, "SELECT {s}.av_permissions()")[0][0]
    v_ref, v_key, _ = appt(inst, payer=SENTARA)
    revoked = run(inst, payer, v_ref, v_key, b.W1)
    # As for the pause: the reassessed route is no longer automatic once CHECK_M is revoked,
    # so claim_v3 refuses route_unavailable without an attempt row (slice-3 amendment, as
    # above); the revocation itself is asserted above.
    assert revoked == "route_unavailable", revoked
    assert ids(inst, v_ref) == []


# --- B14 malformed, scope_mismatch, a classified error after a lost reply ------------------

@pytest.mark.parametrize(("kind", "code"), [("malformed", "result_invalid"),
                                            ("scope_mismatch", "sim_scope_mismatch")])
def test_d3b_b14_malformed_and_scope_mismatch_never_retry(install: b.D3BInstall, kind: str,
                                                          code: str) -> None:
    inst, ref, key, rev = setup(install)
    payer = b.SimPayer({(OP, 1): kind})
    assert run(inst, payer, ref, key, b.W1) == f"failed:{kind}"
    (a1,) = ids(inst, ref)
    f = b.failure(inst, a1)
    assert (f["state"], f["failure_class"], f["failure_code"], f["next_due_at"]) == (
        "failed", kind, code, None)
    assert b.evidence_for(inst, a1) == []
    assert b.budget(inst, ref) == {"used": 0, "next_due_at": None, "exhausted": True,
                                   "exhausted_reason": kind}
    assert b.staff_work(inst, ref) == [(a1, kind, True)]
    assert run(inst, payer, ref, key, b.W1) == "retry_exhausted"
    guard_refuses(inst, ref, key, rev)
    assert payer.submits == [a1]


def test_d3b_b14_invalid_result_at_the_gateway_is_still_refused(install: b.D3BInstall) -> None:
    """Slice-1 behaviour kept: a direct receive of an invalid payload is result_invalid with
    no change and no classification."""
    inst, ref, key, rev = setup(install)
    attempt, epoch = claimed_v2(inst, ref, key, rev)
    assert d.outcome(b.authorize_send(inst, attempt, d.W1, epoch, rev)) == "authorized"
    bad = {**b.answered(key), "raw": "unexpected"}
    assert d.outcome(b.receive(inst, attempt, d.W1, epoch, bad)) == "result_invalid"
    f = b.failure(inst, attempt)
    assert (f["state"], f["failure_class"]) == ("dispatched", None)
    assert b.staff_work(inst, ref) == []


def test_d3b_b14_classified_error_recovered_after_lost_reply(install: b.D3BInstall) -> None:
    """The payer accepts and answers transient, but the reply is lost. After the window the
    next run reconciles, finds the receipt, and classifies it exactly once through recovery
    (from reconciling): failed(transient), reconcile_outcome received, one budget use, due
    60 s later; the retry then settles. Two receipts in total."""
    inst, ref, key, _rev = setup(install)
    payer = b.SimPayer({(OP, 1): "transient_reply_lost"})
    assert run(inst, payer, ref, key, b.W1) == "ambiguous"
    (a1,) = ids(inst, ref)
    b.advance(inst, payer, PAST_WINDOW)
    assert run(inst, payer, ref, key, b.W1) == "failed:transient"
    f = b.failure(inst, a1)
    assert (f["state"], f["failure_class"], f["reconcile_outcome"]) == (
        "failed", "transient", "received")
    assert gap(f) == 60 and b.budget(inst, ref)["used"] == 1
    assert payer.lookups == [a1] and payer.submits == [a1]
    assert run(inst, payer, ref, key, b.W1) == "retry_not_due"
    assert b.budget(inst, ref)["used"] == 1
    b.advance(inst, payer, 60)
    assert run(inst, payer, ref, key, b.W1) == "settled"
    assert len(ids(inst, ref)) == 2 and len(payer.receipts) == 2


# --- r1 (Codex 2026-11-30T18:52:08Z): deadline at dispatch, settings, slice-1 baseline ------

def test_d3b_b10_retry_claimed_in_time_authorized_too_late(install: b.D3BInstall) -> None:
    """A retry claimed before the deadline but authorized after it never dispatches, on any
    path (checked in the order D3a, t179, v2). The D3a authorize and the merged t179 raise
    RETRY_DEADLINE_PASSED and leave their attempts claimed; v2 cancels it
    (`retry_deadline_passed`; budget exhausted `deadline`; one staff item for that attempt,
    unchanged by a repeated authorize). Zero submits."""
    inst = d.ready(install)
    rows = []
    for _path in ("v2", "t179", "d3a"):
        ref, key, rev = deadline_appt(inst)
        payer = b.SimPayer({(OP, 1): "transient"})
        assert run(inst, payer, ref, key, b.W1) == "failed:transient"
        rows.append((ref, key, rev, payer))
    shared = rows[0][3].clock
    for _ref, _key, _rev, p in rows:
        p.clock = shared
    b.advance(inst, rows[0][3], 62)                     # due: the retry may be claimed
    claimed = []
    for ref, key, rev, _p in rows:
        got = b.claim_v2(inst, ref, key, rev, d.W2)
        assert d.outcome(got) == "inserted", got
        claimed.append((str(got["attempt_id"]), int(got["lease_epoch"])))
    b.advance(inst, rows[0][3], 40)                     # T+102: past the T+90 deadline

    (_a, _k, a_rev, _p), (a_attempt, a_epoch) = rows[2], claimed[2]
    with pytest.raises(psycopg.Error, match="RETRY_DEADLINE_PASSED"):
        d.authorize(inst, a_attempt, d.W2, a_epoch, a_rev)
    (_t, _k, t_rev, _p), (t_attempt, t_epoch) = rows[1], claimed[1]
    with pytest.raises(psycopg.Error, match="RETRY_DEADLINE_PASSED"):
        b.authorize_send(inst, t_attempt, d.W2, t_epoch, t_rev)
    assert d.attempt_row(inst, t_attempt)[0] == "claimed"
    assert d.attempt_row(inst, a_attempt)[0] == "claimed"
    (v_ref, _k, v_rev, _p), (v_attempt, v_epoch) = rows[0], claimed[0]
    got = b.authorize_send_v2(inst, v_attempt, d.W2, v_epoch, v_rev)
    assert (d.outcome(got), got["reason"]) == ("cancelled", "retry_deadline_passed")
    assert d.outcome(b.authorize_send_v2(inst, v_attempt, d.W2, v_epoch, v_rev)) \
        != "authorized"
    assert b.budget(inst, v_ref)["exhausted_reason"] == "deadline"
    assert [w for w in b.staff_work(inst, v_ref) if w[0] == v_attempt] == [
        (v_attempt, "deadline", True)]

    for (_r, _k, _v, p), (attempt, _e) in zip(rows, claimed, strict=True):
        assert attempt not in p.submits


@pytest.mark.parametrize(("label", "assignment"), [
    ("short_array", "retry_backoff_s = '[60, 300]'::jsonb"),
    ("string_element", "retry_backoff_s = '[60, \"300\", 900]'::jsonb"),
    ("null_element", "retry_backoff_s = '[60, null, 900]'::jsonb"),
    ("negative_element", "retry_backoff_s = '[60, -1, 900]'::jsonb"),
    ("too_large_element", "retry_backoff_s = '[60, 300, 604801]'::jsonb"),
    ("not_array", "retry_backoff_s = pg_catalog.jsonb_build_object('a', 60)"),
    ("max_above_array", "max_retries = 4"),
    ("max_too_high", "max_retries = 11, retry_backoff_s = '[1,1,1,1,1,1,1,1,1,1,1]'::jsonb"),
])
def test_d3b_settings_invalid_write_keeps_last_valid(install: b.D3BInstall, label: str,
                                                     assignment: str) -> None:
    inst = d.ready(install)
    before = b.retry_settings(inst)
    with pytest.raises(psycopg.Error, match="RETRY_SETTINGS_INVALID"):
        d.q(inst, "UPDATE {s}.m05_av_settings SET " + assignment)
    assert b.retry_settings(inst) == before, label


def test_d3b_settings_nondefault_valid_configuration_is_used(install: b.D3BInstall) -> None:
    """backoff [10, 20], max 2: gaps 10 then 20, the third transient exhausts the budget
    with no next due; three receipts."""
    inst, ref, key, rev = setup(install)
    d.q(inst, "UPDATE {s}.m05_av_settings SET retry_backoff_s = '[10, 20]'::jsonb,"
        " max_retries = 2")
    assert b.retry_settings(inst)["max_retries"] == 2
    payer = b.SimPayer({(OP, n): "transient" for n in (1, 2, 3)})
    assert run(inst, payer, ref, key, b.W1) == "failed:transient"
    b.advance(inst, payer, 10)
    assert run(inst, payer, ref, key, b.W1) == "failed:transient"
    b.advance(inst, payer, 20)
    assert run(inst, payer, ref, key, b.W1) == "failed:transient"
    attempts = ids(inst, ref)
    assert [gap(b.failure(inst, a)) for a in attempts[:2]] == [10, 20]
    assert b.budget(inst, ref) == {"used": 2, "next_due_at": None, "exhausted": True,
                                   "exhausted_reason": "budget"}
    guard_refuses(inst, ref, key, rev)
    assert len(payer.receipts) == 3


@pytest.fixture
def baseline(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
             m05_reset: Any) -> Iterator[b.D3B1Install]:
    yield from b.module_install_baseline(request, m02_ids, m05_reset,
                                         f"d3bs1base:{request.node.name}")


def test_d3b_slice1_baseline_upgrades_with_t179_unchanged(baseline: b.D3B1Install) -> None:
    """t179 is byte-identical to the definition merged in #125 in both registries; a tenant
    at the slice-1 baseline (t180) holding a bound dispatched attempt upgrades to the full
    registry with that attempt and the installed t179 function unchanged, and then
    classifies and recovers through the slice-2 path."""
    import hashlib

    from haloflow.m05.av_recovery_units import D3B_TENANT_MIGRATIONS

    unit = D3B_TENANT_MIGRATIONS["t179_m05_av_authorize_send"]
    assert hashlib.sha256(unit.template.encode()).hexdigest() == b.T179_MERGED_SHA256
    full, base = b.d3b_registry(), b.d3b1_registry()
    assert int(base.target_version) == 180 and int(full.target_version) > 180

    inst = d.ready(baseline)
    ref, key, rev = appt(inst)
    published(inst, ref)
    got = d.claim(inst, ref, key, rev, d.W1)
    attempt, epoch = str(got["attempt_id"]), int(got["lease_epoch"])
    assert d.outcome(b.authorize_send(inst, attempt, d.W1, epoch, rev)) == "authorized"
    fn = ("SELECT pg_catalog.pg_get_functiondef(p.oid) FROM pg_catalog.pg_proc AS p"
          " JOIN pg_catalog.pg_namespace AS n ON n.oid = p.pronamespace"
          " WHERE n.nspname = %s AND p.proname = 'm05_av_authorize_send'")
    before_fn = d.q(inst, fn, (inst.schema,))
    before_row = d.q(inst, "SELECT state, owner, lease_epoch, submit_by, send_transport,"
                     " send_guarantees FROM {s}.m05_av_attempts WHERE attempt_id = %s",
                     (attempt,))

    b.upgrade_to_d3b(inst)

    assert d.q(inst, fn, (inst.schema,)) == before_fn
    assert d.q(inst, "SELECT state, owner, lease_epoch, submit_by, send_transport,"
               " send_guarantees FROM {s}.m05_av_attempts WHERE attempt_id = %s",
               (attempt,)) == before_row
    # After the upgrade, through the gateways (as the FX4/FX5 upgrade rows do): classify,
    # then recover. Measured 2026-11-30: TenantMigrationRunner.apply brings the schema and
    # its migration ledger to t185, but shared.tenants.schema_version stays 180 (only
    # provisioning writes it), so the worker's tenant resolver refuses the tenant with
    # SCHEMA_VERSION_INCOMPATIBLE against supported={185}. M01 has no upgrade step that
    # advances the recorded version; admission is correct as it stands and is not bypassed.
    ref2, key2, rev2 = appt(inst)
    a1, e1 = claimed_v2(inst, ref2, key2, rev2)
    assert d.outcome(b.authorize_send_v2(inst, a1, d.W1, e1, rev2)) == "authorized"
    assert d.outcome(b.fail(inst, a1, d.W1, e1, "transient", "sim_transient")) == "failed"
    assert gap(b.failure(inst, a1)) == 60
    assert d.outcome(b.claim_v2(inst, ref2, key2, rev2, d.W1)) == "retry_not_due"
    b.set_db_offset(inst, 61)
    a2 = b.claim_v2(inst, ref2, key2, rev2, d.W1)
    assert d.outcome(a2) == "inserted"
    granted = b.authorize_send_v2(inst, str(a2["attempt_id"]), d.W1, int(a2["lease_epoch"]),
                                  rev2)
    assert d.outcome(granted) == "authorized"
    assert d.outcome(b.receive(inst, str(a2["attempt_id"]), d.W1, int(a2["lease_epoch"]),
                               b.answered(key2))) == "settled"
