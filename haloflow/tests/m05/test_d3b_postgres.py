"""Appointment verification D3b, first red slice: B01-B06 and B15 (RED BY DESIGN).

Each row provisions a fresh synthetic tenant in its body. The intended red causes are the
missing D3b source: `build_synthetic_registry(include_d3b=...)` does not exist (TypeError at
provisioning, reported as "D3b test installation failed", or at `upgrade_to_d3b` in B01), or
ModuleNotFoundError for `haloflow.m05.av_recovery`. Interface pins and Codex's P1-P4: the
d3b_support docstring. The D3a rows in test_d3a_postgres.py are the passing control.

Sources: D3b test packet v1 (050647d7) sections 2-4 and 7; Codex review 2026-11-30T00:04:57Z.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import d3a_support as d
import d3b_support as b
import m02_support
import pytest

pytestmark = pytest.mark.postgres


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[b.D3BInstall]:
    yield from b.module_install(request, m02_ids, m05_reset, f"d3b:{request.node.name}")


@pytest.fixture
def d3a_install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
                m05_reset: Any) -> Iterator[d.D3AInstall]:
    yield from d.module_install(request, m02_ids, m05_reset, f"d3b-d3a:{request.node.name}")


def at(seconds: float) -> str:
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=seconds)
    return base.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def setup(install: d.D3AInstall) -> tuple[d.D3AInstall, str, str, int]:
    inst = d.ready(install)
    ref, _patient, rev = d.appointment(inst)
    return inst, ref, d.membership_key(inst, ref), rev


def dispatched(inst: d.D3AInstall, ref: str, key: str, rev: int,
               worker: str = d.W1, *, bound: bool = False) -> tuple[str, int]:
    """Publish an assessment, claim and authorize: the attempt is committed `dispatched`.
    `bound` uses the D3b sender path (authorize_send, FIX v1r1 A.1); otherwise D3a
    authorize (an unbound row)."""
    assert d.outcome(d.reassess(inst, ref, at(-5))) == "published"
    got = d.claim(inst, ref, key, rev, worker)
    assert d.outcome(got) == "inserted", got
    attempt, epoch = str(got["attempt_id"]), int(got["lease_epoch"])
    granted = (b.authorize_send(inst, attempt, worker, epoch, rev) if bound
               else d.authorize(inst, attempt, worker, epoch, rev))
    assert d.outcome(granted) == "authorized", granted
    return attempt, epoch


def takeover(inst: d.D3AInstall, attempt: str, worker: str = d.W2) -> int:
    d.expire_lease(inst, attempt)
    got = d.take_over(inst, attempt, worker)
    assert d.outcome(got) == "taken_over", got
    return int(got["lease_epoch"])


def run(inst: d.D3AInstall, payer: b.SimPayer, ref: str, key: str, worker: str) -> str:
    return asyncio.run(b.run_once(inst, payer, ref, key, worker))


def only_attempt(inst: d.D3AInstall, ref: str) -> str:
    rows = b.attempts_of(inst, ref)
    assert len(rows) == 1, rows
    return str(rows[0][0])


# --- B01/B02 migration and the state set ---------------------------------------------------

_SNAPSHOT = ("SELECT attempt_id::text, pg_catalog.to_jsonb(a) FROM {s}.m05_av_attempts AS a"
             " ORDER BY attempt_id")


def test_d3b_b01_t174_leaves_d3a_attempts_unchanged(d3a_install: d.D3AInstall) -> None:
    """A tenant at the D3a target holding one attempt in each of claimed, dispatched,
    settled, failed(not_sent) and cancelled is upgraded to D3b: every D3a column of every
    row is unchanged, the recovery columns are 0/NULL, the open-index predicate still equals
    UNRESOLVED, and the D3a units are identical in both registries."""
    inst = d.ready(d3a_install)
    states: dict[str, tuple[str, str | None]] = {}
    for label in ("claimed", "dispatched", "settled", "failed", "cancelled"):
        ref, _patient, rev = d.appointment(inst)
        key = d.membership_key(inst, ref)
        assert d.outcome(d.reassess(inst, ref, at(-5))) == "published"
        got = d.claim(inst, ref, key, rev, d.W1)
        attempt, epoch = str(got["attempt_id"]), int(got["lease_epoch"])
        if label == "cancelled":
            d.append(inst, ref, question_key=key, lineage_key=f"emr:B01:{ref}",
                     source_version=1, content=d.active_evidence(at(-60)))
            assert d.authorize(inst, attempt, d.W1, epoch, rev)["reason"] \
                == "reassessment_pending"
        elif label != "claimed":
            assert d.outcome(d.authorize(inst, attempt, d.W1, epoch, rev)) == "authorized"
            if label == "settled":
                assert d.outcome(d.complete(inst, attempt, d.W1, epoch,
                                            {"class": "active", "reason": "coverage_active"})
                                 ) == "settled"
            elif label == "failed":
                assert d.outcome(d.fail_not_sent(inst, attempt, d.W1, epoch)) == "failed"
        row = d.attempt_row(inst, attempt)
        states[attempt] = (str(row[0]), row[3])
    assert sorted(s for s, _r in states.values()) == sorted(
        ["claimed", "dispatched", "settled", "failed", "cancelled"])
    before = {r[0]: r[1] for r in d.q(inst, _SNAPSHOT)}
    assert len(before) == 5

    b.upgrade_to_d3b(inst)

    after = {r[0]: r[1] for r in d.q(inst, _SNAPSHOT)}
    assert set(after) == set(before)
    for attempt, old in before.items():
        new = after[attempt]
        assert {k: new[k] for k in old} == old, attempt          # D3a columns unchanged
        assert new["retry_count"] == 0, attempt
        for column in b.RECOVERY_COLUMNS[1:]:
            assert new[column] is None, (attempt, column)
    assert b.index_states(inst) == set(b.UNRESOLVED)
    applied = {str(r[0]) for r in d.q(inst, "SELECT migration_id FROM"
                                      " shared.schema_migrations WHERE tenant_id = %s"
                                      " AND state = 'applied'", (inst.tenant_id,))}
    d3b_units = [u for u in b.d3b_registry().units
                 if b.unit_version(u) >= b.FIRST_D3B_VERSION]
    assert d3b_units and {u.migration_id for u in d3b_units} <= applied
    old_units = {u.migration_id: u for u in d.d3a_registry().units}
    new_units = {u.migration_id: u for u in b.d3b_registry().units
                 if b.unit_version(u) < b.FIRST_D3B_VERSION}
    assert new_units == old_units


def test_d3b_b02_one_state_constant_and_reconcile_transitions(install: b.D3BInstall) -> None:
    """At the D3b target: the open-index predicate, the claim function's join set and the
    Python constant are one UNRESOLVED set; `acknowledged` and `reconciling`, reached through
    the real gateways (not UPDATE), join; begin_reconcile is allowed only from dispatched and
    acknowledged."""
    from haloflow.m05 import av_states

    inst, ref, key, rev = setup(install)
    assert tuple(av_states.UNRESOLVED) == b.UNRESOLVED
    assert b.index_states(inst) == set(b.UNRESOLVED)
    assert d.outcome(d.reassess(inst, ref, at(-5))) == "published"
    got = d.claim(inst, ref, key, rev, d.W1)
    attempt, epoch = str(got["attempt_id"]), int(got["lease_epoch"])
    assert d.outcome(b.begin_reconcile(inst, attempt, d.W1, epoch)) == "not_dispatched"
    assert d.outcome(b.acknowledge(inst, attempt, d.W1, epoch)) == "not_dispatched"
    # FIX v1r1: the D3b sender path, so the T19 close below is reachable (a D3a-authorized,
    # unbound row stays open on absence: B40); then database time passes the window.
    assert d.outcome(b.authorize_send(inst, attempt, d.W1, epoch, rev)) == "authorized"
    b.set_db_offset(inst, b.SEND_WINDOW_S + b.SKEW_S + 1)
    assert d.outcome(b.acknowledge(inst, attempt, d.W1, epoch)) == "acknowledged"
    assert d.outcome(b.acknowledge(inst, attempt, d.W1, epoch)) == "already_acknowledged"
    assert d.attempt_row(inst, attempt)[0] == "acknowledged"
    joined = d.claim(inst, ref, key, rev, d.W2)
    assert (d.outcome(joined), joined["attempt_id"]) == ("joined", attempt)
    assert d.outcome(b.begin_reconcile(inst, attempt, d.W1, epoch)) == "reconciling"
    assert d.outcome(b.begin_reconcile(inst, attempt, d.W1, epoch)) == "already_reconciling"
    assert d.outcome(b.acknowledge(inst, attempt, d.W1, epoch)) == "not_dispatched"
    assert d.attempt_row(inst, attempt)[0] == "reconciling"
    joined = d.claim(inst, ref, key, rev, d.W2)
    assert (d.outcome(joined), joined["attempt_id"]) == ("joined", attempt)
    assert b.attempts_of(inst, ref) == [(attempt, "reconciling", None, d.W1, epoch)]
    got = b.reconciled(inst, attempt, d.W1, epoch, "not_received")
    assert d.outcome(got) == "failed"
    assert d.attempt_row(inst, attempt)[:4] == ("failed", d.W1, epoch, "not_received")
    assert d.outcome(b.begin_reconcile(inst, attempt, d.W1, epoch)) == "already_terminal"
    assert d.outcome(b.reconciled(inst, attempt, d.W1, epoch, "not_received")) \
        == "already_terminal"
    fresh = d.claim(inst, ref, key, rev, d.W2)
    assert d.outcome(fresh) == "inserted" and fresh["attempt_id"] != attempt


# --- B03-B06 recovery and reconciliation (P1) ----------------------------------------------

def test_d3b_b03_crash_before_handoff_reconciles_not_received(install: b.D3BInstall) -> None:
    """A20a extended (Codex 2026-11-30T02:33:39Z): the original attempt is committed
    `dispatched` by real claim and authorize transactions and the worker dies BEFORE
    invoking submit, so the payer never sees it. After the lease expires W2 takes over and
    reconciles by the original id (lookup: not_received), never submitting it; the next run
    claims a fresh attempt id: exactly one submit and one receipt for the identity."""
    inst, ref, key, rev = setup(install)
    original, _epoch = dispatched(inst, ref, key, rev, bound=True)  # committed; no port call
    payer = b.SimPayer()
    d.expire_lease(inst, original)
    b.advance(inst, payer, b.SEND_WINDOW_S + b.SKEW_S + 1)     # FIX v1r1: window closed

    assert run(inst, payer, ref, key, b.W2) == "not_received"
    assert payer.submits == [] and payer.receipts == {}       # never submitted
    assert payer.lookups == [original]
    assert d.attempt_row(inst, original)[:4] == ("failed", b.W2, 2, "not_received")
    assert b.recovery(inst, original)["reconcile_outcome"] == "not_received"
    assert b.evidence_for(inst, original) == []

    assert run(inst, payer, ref, key, b.W2) == "settled"
    rows = b.attempts_of(inst, ref)
    assert [r[1] for r in rows] == ["failed", "settled"]
    fresh = str(rows[1][0])
    assert fresh != original
    assert payer.submits == [fresh]                           # exactly one submit
    assert list(payer.receipts) == [fresh]                    # exactly one receipt
    assert payer.lookups == [original]
    assert [(r[0], r[1]) for r in b.evidence_for(inst, fresh)] == [
        (key, int(d.q(inst, "SELECT context_revision FROM {s}.m05_av_attempts"
                      " WHERE attempt_id = %s", (fresh,))[0][0]))]
    kinds = b.audit_kinds(inst, original)
    assert "reconcile_begun" in kinds and "reconciled_not_received" in kinds


def test_d3b_b04_reply_lost_reconciles_by_original_id(install: b.D3BInstall) -> None:
    """AT-26: the payer accepted the call and the reply was lost (timeout). The next run
    reconciles by the ORIGINAL id: lookup received -> settled, exactly one submit, one
    receipt, one normalized result and one effect."""
    inst, ref, key, _rev = setup(install)
    payer = b.SimPayer({(b.MEMBERSHIP_OP, 1): "timeout_after_accept"})
    assert run(inst, payer, ref, key, b.W1) == "ambiguous"
    attempt = only_attempt(inst, ref)
    assert d.attempt_row(inst, attempt)[0] == "dispatched"
    assert list(payer.receipts) == [attempt]

    # FIX v1r1 (Codex 03:14Z finding 1): a restarted W1 inside the send window cannot tell
    # a live sender from a dead one, so it neither looks up nor reconciles.
    assert run(inst, payer, ref, key, b.W1) == "in_flight"
    assert payer.lookups == [] and d.attempt_row(inst, attempt)[0] == "dispatched"
    assert "reconcile_begun" not in b.audit_kinds(inst, attempt)
    assert "reconcile_deferred" in b.audit_kinds(inst, attempt)
    b.advance(inst, payer, b.SEND_WINDOW_S + b.SKEW_S + 1)

    assert run(inst, payer, ref, key, b.W1) == "settled"     # a restarted W1, same lease
    assert payer.submits == [attempt]                        # exactly one submit
    assert payer.lookups == [attempt]
    assert list(payer.receipts) == [attempt]
    row = d.attempt_row(inst, attempt)
    assert (row[0], row[4]) == ("settled", d.digest_of(payer.receipts[attempt]))
    assert b.recovery(inst, attempt)["reconcile_outcome"] == "received"
    assert b.recovery(inst, attempt)["answered_question_keys"] == [key]
    evidence = b.evidence_for(inst, attempt)
    assert len(evidence) == 1 and evidence[0][0] == key       # one effect
    assert b.attempts_of(inst, ref) == [(attempt, "settled", None, b.W1, 1)]
    # A further run finds the question answered: no second submit, attempt or effect.
    assert run(inst, payer, ref, key, b.W1) == "skip:adequate_evidence"
    assert payer.submits == [attempt] and len(b.attempts_of(inst, ref)) == 1
    assert len(b.evidence_for(inst, attempt)) == 1


def test_d3b_b05_unknown_keeps_reconciling_and_joins(install: b.D3BInstall) -> None:
    """Lookup `unknown`: the attempt stays `reconciling` (visible, audited), an equivalent
    claim joins it, and no run submits again - across restarts and owners - until a lookup
    answers; then it settles once on the original id."""
    inst, ref, key, rev = setup(install)
    payer = b.SimPayer({(b.MEMBERSHIP_OP, 1): "timeout_after_accept"},
                       lookup_script=["unknown", "unknown"])
    assert run(inst, payer, ref, key, b.W1) == "ambiguous"
    attempt = only_attempt(inst, ref)
    d.expire_lease(inst, attempt)
    b.advance(inst, payer, b.SEND_WINDOW_S + b.SKEW_S + 1)     # FIX v1r1: window closed

    assert run(inst, payer, ref, key, b.W2) == "reconciling"
    assert d.attempt_row(inst, attempt)[:3] == ("reconciling", b.W2, 2)
    assert b.recovery(inst, attempt)["reconcile_outcome"] == "unknown"
    assert "reconcile_unknown" in b.audit_kinds(inst, attempt)
    joined = d.claim(inst, ref, key, rev, b.W3)
    assert (d.outcome(joined), joined["attempt_id"]) == ("joined", attempt)
    assert len(b.attempts_of(inst, ref)) == 1

    d.expire_lease(inst, attempt)
    assert run(inst, payer, ref, key, b.W3) == "reconciling"   # a new owner looks again
    assert d.attempt_row(inst, attempt)[:3] == ("reconciling", b.W3, 3)
    assert payer.submits == [attempt]                           # still one submit
    assert payer.lookups == [attempt, attempt]

    assert run(inst, payer, ref, key, b.W3) == "settled"       # lookup now answers
    assert payer.submits == [attempt] and payer.lookups == [attempt] * 3
    assert list(payer.receipts) == [attempt]
    assert d.attempt_row(inst, attempt)[0] == "settled"
    assert len(b.evidence_for(inst, attempt)) == 1
    assert len(b.attempts_of(inst, ref)) == 1


def test_d3b_b06_stale_owner_is_fenced_before_any_mutation(install: b.D3BInstall) -> None:
    """D3a T4 extended to acknowledge, receive, begin_reconcile and reconciled: after a
    takeover the old owner's calls are `fenced` and change nothing (no state, owner, epoch,
    result, evidence or recovery column); the current owner proceeds."""
    inst, ref, key, rev = setup(install)
    attempt, e1 = dispatched(inst, ref, key, rev)
    e2_ = takeover(inst, attempt)
    assert e2_ == e1 + 1
    result = b.answered(key)

    def unchanged() -> None:
        assert d.attempt_row(inst, attempt)[1:5] == (b.W2, e2_, None, None)
        assert b.evidence_for(inst, attempt) == []

    assert d.outcome(b.acknowledge(inst, attempt, b.W1, e1)) == "fenced"
    assert d.outcome(b.receive(inst, attempt, b.W1, e1, result)) == "fenced"
    assert d.outcome(b.begin_reconcile(inst, attempt, b.W1, e1)) == "fenced"
    assert d.attempt_row(inst, attempt)[0] == "dispatched"
    unchanged()
    assert b.recovery(inst, attempt)["reconcile_outcome"] is None

    assert d.outcome(b.begin_reconcile(inst, attempt, b.W2, e2_)) == "reconciling"
    for found, extra in (("received", result), ("not_received", None), ("unknown", None)):
        assert d.outcome(b.reconciled(inst, attempt, b.W1, e1, found, extra)) == "fenced"
    assert d.outcome(b.receive(inst, attempt, b.W1, e1, result)) == "fenced"
    assert d.attempt_row(inst, attempt)[0] == "reconciling"
    unchanged()
    assert b.recovery(inst, attempt)["reconcile_outcome"] is None

    assert d.outcome(b.reconciled(inst, attempt, b.W2, e2_, "received", result)) == "settled"
    row = d.attempt_row(inst, attempt)
    assert (row[0], row[4]) == ("settled", d.digest_of(result))
    assert d.outcome(b.reconciled(inst, attempt, b.W1, e1, "received", result)) == "fenced"
    assert d.outcome(b.receive(inst, attempt, b.W2, e2_, result)) == "already_settled"
    assert d.outcome(b.receive(inst, attempt, b.W2, e2_, b.answered(key, "inactive"))) \
        == "result_conflict"
    assert d.attempt_row(inst, attempt)[4] == d.digest_of(result)
    assert len(b.evidence_for(inst, attempt)) == 1


# --- B15 not_sent ----------------------------------------------------------------------------

def test_d3b_b15_not_sent_fails_with_zero_receipts_then_fresh(install: b.D3BInstall) -> None:
    """A definite non-delivery (NotSent): failed(not_sent) with zero receipts and no lookup;
    the next run claims a fresh attempt id (D3a T9) and settles with one receipt."""
    inst, ref, key, _rev = setup(install)
    payer = b.SimPayer({(b.MEMBERSHIP_OP, 1): "timeout_before_send"})
    assert run(inst, payer, ref, key, b.W1) == "not_sent"
    original = only_attempt(inst, ref)
    assert d.attempt_row(inst, original)[:4] == ("failed", b.W1, 1, "not_sent")
    assert payer.receipts == {} and payer.lookups == [] and payer.submits == [original]
    assert b.evidence_for(inst, original) == []

    assert run(inst, payer, ref, key, b.W1) == "settled"
    rows = b.attempts_of(inst, ref)
    assert [r[1] for r in rows] == ["failed", "settled"]
    fresh = str(rows[1][0])
    assert fresh != original and list(payer.receipts) == [fresh]
    assert payer.submits == [original, fresh] and payer.lookups == []
    assert len(b.evidence_for(inst, fresh)) == 1
