"""Appointment verification D3b, slice-1 corrections: B31-B40 (RED BY DESIGN on e318ff9).

Codex REVISE on green e318ff9 (2026-11-30T03:14:30Z, `codex_d3b-slice1-green-review.md`):
(1) a live same-owner sender versus a safely recoverable attempt; (2) a closed INT-02 result
before persistence and digest; (3) a malformed lookup `found`. Design v1 (13a1e491) as
amended by the v1r1 delta (ebdc589e) after Codex's review 2026-11-30T13:21:03Z. Interface
pins: the "FIX v1r1 PINS" block of the d3b_support docstring.

Expected red causes on e318ff9: `m05_av_authorize_send` / `m05_av_test_clock_offset` do not
exist; `RecoveringVerificationWorker` takes no `clock` / `before_submit`; `m05_av_reconciled`
refuses the new keys; extra fields persist (B36/B37); TypeError on a non-string `found` (B38).

Time: database time moves only through the owner-only clock-offset seam (av_now()); no
deadline is rewritten and no trigger is disabled. The payer's clock may sit up to SKEW_S
ahead of or behind the database (skew is defined relative to the database).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import d3a_support as d
import d3b_support as b
import m02_support
import psycopg
import pytest

pytestmark = pytest.mark.postgres

PAST_WINDOW = b.SEND_WINDOW_S + b.SKEW_S + 1


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[b.D3BInstall]:
    yield from b.module_install(request, m02_ids, m05_reset, f"d3bfx:{request.node.name}")


def at(seconds: float) -> str:
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=seconds)
    return base.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def setup(install: d.D3AInstall) -> tuple[d.D3AInstall, str, str, int]:
    inst = d.ready(install)
    ref, _patient, rev = d.appointment(inst)
    return inst, ref, d.membership_key(inst, ref), rev


def claimed(inst: d.D3AInstall, ref: str, key: str, rev: int,
            worker: str = d.W1) -> tuple[str, int]:
    assert d.outcome(d.reassess(inst, ref, at(-5))) == "published"
    got = d.claim(inst, ref, key, rev, worker)
    assert d.outcome(got) == "inserted", got
    return str(got["attempt_id"]), int(got["lease_epoch"])


def bound(inst: d.D3AInstall, ref: str, key: str, rev: int, worker: str = d.W1,
          **send: Any) -> tuple[str, int, str]:
    """claim + authorize_send: committed `dispatched` and bound; returns submit_by."""
    attempt, epoch = claimed(inst, ref, key, rev, worker)
    got = b.authorize_send(inst, attempt, worker, epoch, rev, **send)
    assert d.outcome(got) == "authorized", got
    return attempt, epoch, str(got["submit_by"])


def run(inst: d.D3AInstall, payer: b.SimPayer, ref: str, key: str, worker: str) -> str:
    return asyncio.run(b.run_once(inst, payer, ref, key, worker))


def attempts(inst: d.D3AInstall, ref: str) -> list[str]:
    return [str(r[0]) for r in b.attempts_of(inst, ref)]


def instant(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def db_at(inst: d.D3AInstall, payer: b.SimPayer, target: datetime) -> None:
    """Place database time (and the fixture's database time) at `target` (+ the few ms the
    next gateway call takes)."""
    offset = (target - datetime.now(UTC)).total_seconds()
    payer.clock.db_offset = offset
    b.set_db_offset(inst, offset)


def causes(inst: d.D3AInstall, attempt: str) -> list[str]:
    return [str(v.get("cause")) for k, v in b.audit_rows(inst, attempt)
            if k == "absence_not_authoritative"]


async def overlap(inst: d.D3AInstall, payer: b.SimPayer, ref: str, key: str, *,
                  pause: str, middle: Callable[[], Any]) -> tuple[str, Any]:
    """Run 1 (W1) is paused at `pause` ('before_submit' = after the authorize commit and
    before the worker's deadline check; 'before_accept' = inside the port, immediately
    before durable acceptance). `middle()` runs while it is paused (it may start other runs
    with asyncio); then run 1 is released and finishes. Returns (run 1's outcome, middle's
    value)."""
    reached, go = asyncio.Event(), asyncio.Event()

    async def hold(_attempt: str) -> None:
        reached.set()
        await go.wait()

    if pause == "before_accept":
        payer.before_accept = hold
        first = asyncio.create_task(b.run_once(inst, payer, ref, key, b.W1))
    else:
        first = asyncio.create_task(b.run_once(inst, payer, ref, key, b.W1,
                                               before_submit=hold))
    paused = asyncio.create_task(reached.wait())
    done, _pending = await asyncio.wait({first, paused}, timeout=60,
                                        return_when=asyncio.FIRST_COMPLETED)
    if paused not in done:
        paused.cancel()
        if first in done:      # surfaces run 1's own exception, or its early outcome
            raise AssertionError(f"run 1 finished before pausing: {first.result()!r}")
        raise AssertionError("run 1 did not reach the pause within 60 s")
    payer.before_accept = None
    value = middle()
    if asyncio.iscoroutine(value):
        value = await value
    go.set()
    return await asyncio.wait_for(first, timeout=60), value


# --- B31/B32/B32b overlapping runners under one configured worker id ----------------------

def test_d3b_b31_overlap_sender_finishes_first(install: b.D3BInstall) -> None:
    """Run 1 (W1) is paused after the committed authorization and before submit. Run 2,
    same configured worker id and live epoch, cannot tell it from a dead sender: it neither
    looks up nor reconciles (in_flight, audit reconcile_deferred) and claims nothing. Run 1
    is released and settles: one submit, one receipt, one evidence row, one attempt."""
    inst, ref, key, _rev = setup(install)
    payer = b.SimPayer()

    async def second() -> tuple[str, str, list[str]]:
        attempt = attempts(inst, ref)[0]
        outcome = await b.run_once(inst, payer, ref, key, b.W1)
        return outcome, str(d.attempt_row(inst, attempt)[0]), b.audit_kinds(inst, attempt)

    first, (got, state, kinds) = asyncio.run(overlap(inst, payer, ref, key,
                                                     pause="before_submit", middle=second))
    assert got == "in_flight"
    assert state == "dispatched"
    assert "reconcile_deferred" in kinds and "reconcile_begun" not in kinds
    assert first == "settled"
    only = attempts(inst, ref)
    assert len(only) == 1
    assert payer.submits == only and list(payer.receipts) == only
    assert payer.lookups == []
    assert len(b.evidence_for(inst, only[0])) == 1
    assert b.binding(inst, only[0])["send_transport"] == b.SIM_TRANSPORT


def test_d3b_b32_overlap_window_closes_while_sender_paused(install: b.D3BInstall) -> None:
    """Run 1 is paused before its deadline check. Time passes the window (database and
    fixture together; the deadline itself is never touched). Run 2 (same W1) reconciles A
    not_received -> failed(not_received); run 3 claims B, submits once and settles. Run 1
    is released: its clock is past submit_by, so it does not call the port
    (send_window_closed). Exactly one receipt, for B; evidence for B only."""
    inst, ref, key, _rev = setup(install)
    payer = b.SimPayer()

    async def later() -> tuple[str, str]:
        b.advance(inst, payer, PAST_WINDOW)
        second = await b.run_once(inst, payer, ref, key, b.W1)
        third = await b.run_once(inst, payer, ref, key, b.W1)
        return second, third

    first, (second, third) = asyncio.run(overlap(inst, payer, ref, key,
                                                 pause="before_submit", middle=later))
    a_id, b_id = attempts(inst, ref)
    assert (second, third, first) == ("not_received", "settled", "send_window_closed")
    assert d.attempt_row(inst, a_id)[:4] == ("failed", b.W1, 1, "not_received")
    assert d.attempt_row(inst, b_id)[0] == "settled"
    assert payer.submits == [b_id]                      # run 1 never reached the port
    assert list(payer.receipts) == [b_id]
    assert payer.lookups == [a_id]
    assert b.evidence_for(inst, a_id) == [] and len(b.evidence_for(inst, b_id)) == 1


def test_d3b_b32b_sender_paused_immediately_before_acceptance(install: b.D3BInstall) -> None:
    """Run 1 passes its deadline check and is paused inside the port, immediately before
    the payer's locked deadline check and receipt write. Runs 2 and 3 as B32. On release
    the payer refuses (its clock is past A's submit_by): no receipt for A. Exactly one
    durable receipt across both attempt ids; run 1's not-sent report finds A already
    failed (D3a fail_not_sent answers `already_failed`)."""
    inst, ref, key, _rev = setup(install)
    payer = b.SimPayer()

    async def later() -> tuple[str, str]:
        b.advance(inst, payer, PAST_WINDOW)
        second = await b.run_once(inst, payer, ref, key, b.W1)
        third = await b.run_once(inst, payer, ref, key, b.W1)
        return second, third

    first, (second, third) = asyncio.run(overlap(inst, payer, ref, key,
                                                 pause="before_accept", middle=later))
    a_id, b_id = attempts(inst, ref)
    assert (second, third) == ("not_received", "settled")
    assert first == "already_failed"                    # D3a fail_not_sent on a failed row
    assert payer.submits == [a_id, b_id]
    assert payer.refused == [a_id]
    assert list(payer.receipts) == [b_id]               # one durable receipt in total
    assert d.attempt_row(inst, a_id)[:4] == ("failed", b.W1, 1, "not_received")
    assert b.evidence_for(inst, a_id) == [] and len(b.evidence_for(inst, b_id)) == 1


# --- B34 the binding, its immutability and the deferral ----------------------------------

def test_d3b_b34_authorize_send_binds_immutably_and_defers(install: b.D3BInstall) -> None:
    """authorize_send binds submit_by (database clock + SEND_WINDOW_S), the transport and
    the guarantees atomically with `authorized`, and returns submit_by. The binding cannot
    be changed afterwards. D3a authorize leaves a row unbound. Inside the window
    begin_reconcile is send_window_open with no change (audit reconcile_deferred); after
    it, reconciling."""
    inst, ref, key, rev = setup(install)
    before = datetime.now(UTC)
    attempt, epoch, submit_by = bound(inst, ref, key, rev)
    row = b.binding(inst, attempt)
    assert row["submit_by"] == instant(submit_by)
    assert before + timedelta(seconds=b.SEND_WINDOW_S) <= row["submit_by"] \
        <= datetime.now(UTC) + timedelta(seconds=b.SEND_WINDOW_S)
    assert row["send_transport"] == b.SIM_TRANSPORT
    assert sorted(row["send_guarantees"]) == sorted(b.GUARANTEES)
    assert d.attempt_row(inst, attempt)[0] == "dispatched"

    for column, value in (("submit_by", "clock_timestamp() + interval '1 hour'"),
                          ("submit_by", "NULL"), ("send_transport", "'sim.payer.v2'"),
                          ("send_guarantees", "'[]'::jsonb")):
        with pytest.raises(psycopg.Error):
            d.q(inst, "UPDATE {s}.m05_av_attempts SET " + column + " = " + value
                + " WHERE attempt_id = %s", (attempt,))
    assert b.binding(inst, attempt) == row

    assert d.outcome(b.begin_reconcile(inst, attempt, d.W1, epoch)) == "send_window_open"
    assert d.attempt_row(inst, attempt)[0] == "dispatched"
    assert "reconcile_deferred" in b.audit_kinds(inst, attempt)
    assert "reconcile_begun" not in b.audit_kinds(inst, attempt)
    b.set_db_offset(inst, PAST_WINDOW)
    assert d.outcome(b.begin_reconcile(inst, attempt, d.W1, epoch)) == "reconciling"

    ref2, _p, rev2 = d.appointment(inst)
    key2 = d.membership_key(inst, ref2)
    plain, plain_epoch = claimed(inst, ref2, key2, rev2)
    assert d.outcome(d.authorize(inst, plain, d.W1, plain_epoch, rev2)) == "authorized"
    assert b.binding(inst, plain) == dict.fromkeys(b.BOUND_COLUMNS)


# --- B35 / B40 absence that is not authoritative keeps the attempt open --------------------

def test_d3b_b35_port_without_authoritative_absence(install: b.D3BInstall) -> None:
    """The sender's port enforces its deadline but does not promise authoritative absence:
    after the window a not_received lookup is recorded as unknown (reconciling, open,
    joinable; cause guarantee_missing) and no fresh attempt is claimed, on every rerun."""
    inst, ref, key, _rev = setup(install)
    payer = b.SimPayer({(b.MEMBERSHIP_OP, 1): "timeout_not_received"},
                       guarantees=("deadline_at_acceptance",))
    assert run(inst, payer, ref, key, b.W1) == "ambiguous"
    (attempt,) = attempts(inst, ref)
    assert b.binding(inst, attempt)["send_guarantees"] == ["deadline_at_acceptance"]
    b.advance(inst, payer, PAST_WINDOW)
    for n in (1, 2):
        assert run(inst, payer, ref, key, b.W1) == "reconciling"
        assert d.attempt_row(inst, attempt)[0] == "reconciling"
        assert b.recovery(inst, attempt)["reconcile_outcome"] == "unknown"
        assert attempts(inst, ref) == [attempt]
        assert payer.lookups == [attempt] * n
        assert causes(inst, attempt) == ["guarantee_missing"] * n
    assert payer.receipts == {} and payer.submits == [attempt]


def test_d3b_b40_unbound_changed_or_nonauthoritative_absence_stays_open(
        install: b.D3BInstall) -> None:
    """Absence closes nothing when the original sender's guarantee is not established: a
    D3a-authorized (unbound) row; a reconciler naming another transport; a lookup declared
    non-authoritative; and a restart whose port declares a different transport. Each is
    recorded unknown with its cause. A positive receipt still settles an unbound row."""
    inst = d.ready(install)

    # unbound (legacy D3a sender)
    ref, _p, rev = d.appointment(inst)
    key = d.membership_key(inst, ref)
    plain, epoch = claimed(inst, ref, key, rev)
    assert d.outcome(d.authorize(inst, plain, d.W1, epoch, rev)) == "authorized"
    assert d.outcome(b.begin_reconcile(inst, plain, d.W1, epoch)) == "reconciling"
    got = b.reconciled(inst, plain, d.W1, epoch, "not_received")
    assert d.outcome(got) == "reconciling"
    assert d.attempt_row(inst, plain)[0] == "reconciling"
    assert b.recovery(inst, plain)["reconcile_outcome"] == "unknown"
    assert causes(inst, plain) == ["unbound"]
    result = b.answered(key)
    assert d.outcome(b.reconciled(inst, plain, d.W1, epoch, "received", result)) == "settled"
    assert len(b.evidence_for(inst, plain)) == 1

    # bound, then a reconciler naming another transport / a non-authoritative lookup
    ref2, _p2, rev2 = d.appointment(inst)
    key2 = d.membership_key(inst, ref2)
    attempt, epoch2, _by = bound(inst, ref2, key2, rev2)
    b.set_db_offset(inst, PAST_WINDOW)
    assert d.outcome(b.begin_reconcile(inst, attempt, d.W1, epoch2)) == "reconciling"
    assert d.outcome(b.reconciled(inst, attempt, d.W1, epoch2, "not_received",
                                  send_transport="sim.payer.v2")) == "reconciling"
    assert d.outcome(b.reconciled(inst, attempt, d.W1, epoch2, "not_received",
                                  authoritative=False)) == "reconciling"
    assert causes(inst, attempt) == ["transport_changed", "lookup_not_authoritative"]
    assert d.attempt_row(inst, attempt)[0] == "reconciling"
    assert b.recovery(inst, attempt)["reconcile_outcome"] == "unknown"
    b.set_db_offset(inst, 0)

    # a restart whose port declares a different transport
    ref3, _p3, _rev3 = d.appointment(inst)
    key3 = d.membership_key(inst, ref3)
    first = b.SimPayer({(b.MEMBERSHIP_OP, 1): "timeout_not_received"})
    assert run(inst, first, ref3, key3, b.W1) == "ambiguous"
    (third,) = attempts(inst, ref3)
    changed = b.SimPayer(clock=first.clock, transport_ref="sim.payer.v2")
    b.advance(inst, changed, PAST_WINDOW)
    assert run(inst, changed, ref3, key3, b.W1) == "reconciling"
    assert causes(inst, third) == ["transport_changed"]
    assert attempts(inst, ref3) == [third]
    assert d.attempt_row(inst, third)[0] == "reconciling"


# --- B39 skew boundaries (payer clock at +/- SKEW_S relative to the database) --------------

def test_d3b_b39_skew_boundaries(install: b.D3BInstall) -> None:
    """The payer accepts up to and including submit_by on its own clock and refuses after
    it. With the payer SKEW_S behind the database, its last acceptance happens at database
    time submit_by + SKEW_S, where reconciliation is still deferred; one second later it is
    allowed and the lookup observes that acceptance (received, settled - never closed as
    not_received). With the payer SKEW_S ahead, the same holds trivially."""
    inst, ref, key, rev = setup(install)
    attempt, epoch, submit_by = bound(inst, ref, key, rev)
    deadline = instant(submit_by)
    payer = b.SimPayer()
    request = {"attempt_id": attempt, "appointment_ref": ref, "question_key": key,
               "operation_ref": b.MEMBERSHIP_OP, "submit_by": submit_by}

    # payer SKEW_S ahead: its deadline instant is database time submit_by - SKEW_S
    payer.clock.payer_pinned = deadline + timedelta(milliseconds=1)
    with pytest.raises(b.recovery_module().NotSent):
        asyncio.run(payer.submit("probe-ahead", dict(request)))
    assert payer.refused == ["probe-ahead"] and payer.receipts == {}

    # payer SKEW_S behind: database time submit_by + SKEW_S - 1 s, deferred
    db_at(inst, payer, deadline + timedelta(seconds=b.SKEW_S - 1))
    assert d.outcome(b.begin_reconcile(inst, attempt, d.W1, epoch)) == "send_window_open"
    payer.clock.payer_pinned = deadline                   # equality is accepted
    asyncio.run(payer.submit(attempt, dict(request)))
    assert list(payer.receipts) == [attempt]
    payer.clock.payer_pinned = deadline + timedelta(milliseconds=1)
    with pytest.raises(b.recovery_module().NotSent):
        asyncio.run(payer.submit("probe-behind", dict(request)))
    assert payer.refused == ["probe-ahead", "probe-behind"]

    # one second past submit_by + SKEW_S: allowed, and the lookup sees the acceptance
    db_at(inst, payer, deadline + timedelta(seconds=b.SKEW_S + 1))
    assert d.outcome(b.begin_reconcile(inst, attempt, d.W1, epoch)) == "reconciling"
    looked = asyncio.run(payer.lookup(attempt))
    assert looked["found"] == "received"
    assert d.outcome(b.reconciled(inst, attempt, d.W1, epoch, "received",
                                  looked["result"])) == "settled"
    assert list(payer.receipts) == [attempt]


# --- B36/B37 closed INT-02 result ----------------------------------------------------------

def _answer(key: str, **extra: Any) -> dict[str, Any]:
    return {"question_key": key, "finding": "active", "value": {"kind": "active"}, **extra}


def invalid_results(key: str) -> list[tuple[str, dict[str, Any], str, str | None]]:
    """(label, result, reason, level). Every payload carries the sentinel where a field can
    carry it, so its absence from every table proves rejected payloads are not stored."""
    s = b.SENTINEL
    ok = _answer(key)
    cases: list[tuple[str, dict[str, Any], str, str | None]] = [
        ("top_extra", {"status": "answered", "answers": [ok], "raw": s}, "closed_shape", "top"),
        ("answer_extra", {"status": "answered", "answers": [_answer(key, member_name=s)]},
         "closed_shape", "answer"),
        ("value_extra", {"status": "answered", "answers": [
            {**ok, "value": {"kind": "active", "raw": s}}]}, "closed_shape", "value"),
        ("status_null", {"status": None, "answers": [ok]}, "shape", None),
        ("status_type", {"status": 1, "answers": [ok]}, "shape", None),
        ("answers_null", {"status": "answered", "answers": None}, "shape", None),
        ("answers_type", {"status": "answered", "answers": {"0": s}}, "shape", None),
        ("answer_null", {"status": "answered", "answers": [None]}, "answer_key", None),
        ("finding_null", {"status": "answered", "answers": [{**ok, "finding": None}]},
         "answer_key", None),
        ("finding_type", {"status": "answered", "answers": [{**ok, "finding": 1}]},
         "answer_key", None),
        ("key_null", {"status": "answered", "answers": [{**ok, "question_key": None}]},
         "answer_key", None),
        ("value_null", {"status": "answered", "answers": [{**ok, "value": None}]},
         "closed_shape", "answer"),
        ("value_type", {"status": "answered", "answers": [{**ok, "value": s}]},
         "closed_shape", "answer"),
        ("value_missing", {"status": "answered", "answers": [
            {"question_key": key, "finding": "active"}]}, "closed_shape", "answer"),
        ("kind_null", {"status": "answered", "answers": [{**ok, "value": {"kind": None}}]},
         "closed_shape", "value"),
        ("kind_type", {"status": "answered", "answers": [{**ok, "value": {"kind": 1}}]},
         "closed_shape", "value"),
        ("conditions_null", {"status": "conditional", "answers": [
            _answer(key, conditions=None)]}, "closed_shape", "answer"),
        ("conditions_type", {"status": "conditional", "answers": [
            _answer(key, conditions=s)]}, "closed_shape", "answer"),
        ("conditions_item", {"status": "conditional", "answers": [
            _answer(key, conditions=[1])]}, "closed_shape", "answer"),
        ("conditions_empty", {"status": "conditional", "answers": [
            _answer(key, conditions=[])]}, "closed_shape", "answer"),
        ("conditions_blank", {"status": "conditional", "answers": [
            _answer(key, conditions=[""])]}, "closed_shape", "answer"),
        ("conditions_long", {"status": "conditional", "answers": [
            _answer(key, conditions=[s + "x" * 129])]}, "closed_shape", "answer"),
        ("conditions_many", {"status": "conditional", "answers": [
            _answer(key, conditions=[f"c{n}" for n in range(17)])]}, "closed_shape",
         "answer"),
    ]
    return cases


def assert_refusals(inst: d.D3AInstall, attempt: str, key: str,
                    call: Callable[[dict[str, Any]], dict[str, Any]], state: str) -> None:
    for label, result, reason, level in invalid_results(key):
        before = len(b.audit_rows(inst, attempt))
        assert d.outcome(call(result)) == "result_invalid", label
        row = d.attempt_row(inst, attempt)
        assert (row[0], row[4]) == (state, None), label
        new = b.audit_rows(inst, attempt)[before:]
        assert [k for k, _v in new] == ["result_invalid"], (label, new)
        expected = {"reason": reason} if level is None else {"reason": reason, "level": level}
        assert new[0][1] == expected, (label, new[0][1])
    got = d.q(inst, "SELECT result FROM {s}.m05_av_attempts WHERE attempt_id = %s",
              (attempt,))
    assert got == [(None,)]
    assert b.evidence_for(inst, attempt) == []
    assert b.mentions(inst, b.SENTINEL) == []


def test_d3b_b36_closed_result_on_receive(install: b.D3BInstall) -> None:
    """T14: every extra, null or wrong-typed field is refused with no change (existing
    reasons kept; new refusals `closed_shape` + level); no rejected payload reaches result,
    audit, evidence or alerts. A valid conditional result settles and the stored result is
    exactly the constructed closed form, digested as such."""
    inst, ref, key, rev = setup(install)
    attempt, epoch, _by = bound(inst, ref, key, rev)
    assert_refusals(inst, attempt, key,
                    lambda r: b.receive(inst, attempt, d.W1, epoch, r), "dispatched")
    valid = {"answers": [{"conditions": ["referral needed"], "finding": "active",
                          "question_key": key, "value": {"kind": "active"}}],
             "status": "conditional"}
    assert d.outcome(b.receive(inst, attempt, d.W1, epoch, valid)) == "settled"
    stored = d.q(inst, "SELECT result, result_digest FROM {s}.m05_av_attempts"
                 " WHERE attempt_id = %s", (attempt,))[0]
    assert stored == (valid, d.digest_of(valid))
    assert b.recovery(inst, attempt)["answered_question_keys"] == [key]


def test_d3b_b37_closed_result_on_reconcile(install: b.D3BInstall) -> None:
    """T18: the same refusals through reconciled(found = received), leaving the attempt
    reconciling with no reconcile_outcome; then a valid partial result settles with the
    constructed form stored."""
    inst, ref, key, rev = setup(install)
    attempt, epoch, _by = bound(inst, ref, key, rev)
    b.set_db_offset(inst, PAST_WINDOW)
    assert d.outcome(b.begin_reconcile(inst, attempt, d.W1, epoch)) == "reconciling"
    assert_refusals(inst, attempt, key,
                    lambda r: b.reconciled(inst, attempt, d.W1, epoch, "received", r),
                    "reconciling")
    assert b.recovery(inst, attempt)["reconcile_outcome"] is None
    valid = {"answers": [_answer(key)], "status": "partial"}
    assert d.outcome(b.reconciled(inst, attempt, d.W1, epoch, "received", valid)) \
        == "settled"
    stored = d.q(inst, "SELECT result, result_digest FROM {s}.m05_av_attempts"
                 " WHERE attempt_id = %s", (attempt,))[0]
    assert stored == (valid, d.digest_of(valid))
    assert b.recovery(inst, attempt)["reconcile_outcome"] == "received"


# --- B38 malformed lookup outcome ---------------------------------------------------------

def test_d3b_b38_malformed_found_is_not_an_answer(install: b.D3BInstall) -> None:
    """A lookup whose `found` is a list, an object or a number decides nothing: the run
    returns reconciling, raises nothing, and the attempt stays reconciling with no
    reconcile_outcome; a truthful lookup then settles it once."""
    inst, ref, key, _rev = setup(install)
    payer = b.SimPayer({(b.MEMBERSHIP_OP, 1): "timeout_after_accept"},
                       lookup_script=[{"found": ["received"]}, {"found": {"received": 1}},
                                      {"found": 3}])
    assert run(inst, payer, ref, key, b.W1) == "ambiguous"
    (attempt,) = attempts(inst, ref)
    b.advance(inst, payer, PAST_WINDOW)
    for _n in range(3):
        assert run(inst, payer, ref, key, b.W1) == "reconciling"
        assert d.attempt_row(inst, attempt)[0] == "reconciling"
        assert b.recovery(inst, attempt)["reconcile_outcome"] is None
    assert run(inst, payer, ref, key, b.W1) == "settled"
    assert payer.submits == [attempt] and payer.lookups == [attempt] * 4
    assert len(b.evidence_for(inst, attempt)) == 1
