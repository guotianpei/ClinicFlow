"""D3b slice 3 on a RETAINED tenant upgraded 185 -> slice-3 target (U11-U14; RED BY DESIGN).

Codex's v1r1 point 2: the v3 membership identity differs from v2's, so switching workers on
a tenant that carries slice-2 state must preserve reconciliation by the original attempt
id, the retry budget and deadline per operation scope, and create no second submission.
The slice-2 state is produced through the slice-2 GATEWAYS (claim_v2, authorize_send_v2,
fail) and the payer directly - never through the worker - so these rows are independent of
which worker version the tree carries.

Sequence per row: provision at 185 (`D3B2Install`), create the slice-2 state, upgrade with
`TenantMigrationRunner.apply` + `TenantUpgrader.upgrade` to the slice-3 target, run the
(v3) worker.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import d3a_support as d
import d3b3_support as b3
import d3b_support as b
import m02_support
import pytest
import sa_support as sa

pytestmark = pytest.mark.postgres

OP = b.MEMBERSHIP_OP
BASELINE = 185


@pytest.fixture
def retained(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
             m05_reset: Any) -> Iterator[b3.D3B2Install]:
    yield from b3.module_install_baseline2(request, m02_ids, m05_reset,
                                           f"d3bru3:{request.node.name}")


def at(seconds: float) -> str:
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=seconds)
    return base.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def submit_by(payer: Any) -> str:
    """A send deadline inside the window, on the FIXTURE clock (moved by `b.advance`)."""
    return (payer.clock.worker_now() + timedelta(seconds=b.SEND_WINDOW_S)).strftime(
        "%Y-%m-%dT%H:%M:%S.%fZ")


def recorded(inst: sa.SAInstall) -> tuple[str, int]:
    (row,) = d.q(inst, "SELECT lifecycle_state, schema_version FROM shared.tenants"
                 " WHERE tenant_id = %s", (inst.tenant_id,))
    return str(row[0]), int(row[1])


def run(inst: d.D3AInstall, payer: Any, ref: str, key: str, worker: str = b.W2) -> str:
    return asyncio.run(b.run_once(inst, payer, ref, key, worker))


def slice2_dispatched(inst: d.D3AInstall, ref: str, key: str, rev: int) -> tuple[str, int]:
    """A v2 attempt, claimed and authorized through the slice-2 gateways."""
    assert d.outcome(d.reassess(inst, ref, at(-5))) in ("published", "already_current")
    got = b.claim_v2(inst, ref, key, rev, b.W1)
    assert d.outcome(got) == "inserted", got
    a1, epoch = str(got["attempt_id"]), int(got["lease_epoch"])
    assert d.outcome(b.authorize_send_v2(inst, a1, b.W1, epoch, rev)) == "authorized"
    return a1, epoch


def upgrade(inst: d.D3AInstall) -> int:
    """185 -> the slice-3 target through M01's runner and upgrader; returns the target."""
    from staff_support import staff_manifest

    from haloflow.m01.provisioning import TenantMigrationRunner
    from haloflow.m01.provisioning.upgrader import TenantUpgrader, UpgradeRequest

    registry = b.d3b_registry()
    target = int(registry.target_version)
    assert target > BASELINE, target
    assert recorded(inst) == ("active", BASELINE)
    migrator = m02_support._connection_factory(inst.ids.logins[sa.MIGRATOR])  # noqa: SLF001
    runner = TenantMigrationRunner(migrator, registry, manifest=staff_manifest())
    asyncio.run(runner.apply(tenant_id=inst.tenant_id, schema_key=inst.schema))
    upgrader = TenantUpgrader(
        m02_support._connection_factory(inst.ids.logins["haloflow_provisioner"]),  # noqa: SLF001
        migrator, runner, supported_schema_versions=b.d3b_supported(),
        manifest=staff_manifest())
    outcome = asyncio.run(upgrader.upgrade(UpgradeRequest(
        tenant_id=inst.tenant_id, schema_key=inst.schema, actor_id="d3b-slice3-retained",
        execution_id=uuid.uuid4())))
    assert (outcome.from_version, outcome.to_version, outcome.published) == (BASELINE, target,
                                                                              True)
    assert recorded(inst) == ("active", target)
    return target


def test_u11_v2_attempt_with_unknown_outcome_is_reconciled_by_v3_without_resubmit(
        retained: b3.D3B2Install) -> None:
    inst = d.ready(retained)
    ref, _p, rev = d.appointment(inst)
    key = d.membership_key(inst, ref)
    a1, _epoch = slice2_dispatched(inst, ref, key, rev)
    payer = b3.SimPayer3({(OP, 1): "timeout_after_accept"})
    with pytest.raises(TimeoutError):
        asyncio.run(payer.submit(a1, {"attempt_id": a1, "operation_ref": OP,
                                      "question_key": key, "submit_by": submit_by(payer)}))
    assert list(payer.receipts) == [a1]
    upgrade(inst)
    assert d.attempt_row(inst, a1)[0] == "dispatched"
    b.advance(inst, payer, b.SEND_WINDOW_S + b.SKEW_S + 1)     # the send window is over
    d.expire_lease(inst, a1)                                  # the D3a lease: wall clock
    assert run(inst, payer, ref, key) == "settled"
    rows = b.attempts_of(inst, ref)
    assert [str(r[0]) for r in rows] == [a1] and rows[0][1] == "settled"   # SAME id
    assert payer.submits == [a1] and payer.lookups == [a1]
    assert len(b.evidence_for(inst, a1)) == 1                    # own key: lineage av:<a1>
    assert b3.evidence_kinds(inst, ref, key) == [(rev, "active", "active")]


def test_u12_cumulative_scope_budget_spans_v2_and_v3_identities(
        retained: b3.D3B2Install) -> None:
    """B09 across the upgrade: the original call plus three retries. Two transient failures
    charged under the v2 identity (used 2, backoff 60 then 300), upgrade, the third retry is
    scheduled under v3 (used 3, backoff 900) in ONE cumulative scope row; the FOURTH
    submission runs at +900 and its failure exhausts the budget (one staff item, four
    distinct receipts); the fifth is refused by both claim entry points (claim_v3
    `retry_exhausted`; the D3a claim's insert guard) with no row and no submission."""
    import psycopg

    inst = d.ready(retained)
    ref, _p, rev = d.appointment(inst)
    key = d.membership_key(inst, ref)
    payer = b3.SimPayer3({(OP, n): "transient" for n in (1, 2, 3, 4)})
    for n, gap in ((1, 60), (2, 300)):
        a, epoch = slice2_dispatched(inst, ref, key, rev)
        asyncio.run(payer.submit(a, {"attempt_id": a, "operation_ref": OP,
                                     "question_key": key, "submit_by": submit_by(payer)}))
        assert d.outcome(b.fail(inst, a, b.W1, epoch, "transient", "sim_transient")) == "failed"
        f = b.failure(inst, a)
        assert (f["next_due_at"] - f["failed_at"]).total_seconds() == gap
        assert b.budget(inst, ref)["used"] == n
        b.advance(inst, payer, gap)
    assert len(b.attempts_of(inst, ref)) == 2
    upgrade(inst)
    assert run(inst, payer, ref, key) == "failed:transient"             # v3 identity
    rows = b.attempts_of(inst, ref)
    assert [r[1] for r in rows] == ["failed", "failed", "failed"]
    assert list(payer.receipts) == [str(r[0]) for r in rows]
    budget = b3.scope_budget(inst, ref, key, OP)
    assert budget["used"] == 3 and budget["exhausted"] is False
    f3 = b.failure(inst, str(rows[2][0]))
    assert (f3["next_due_at"] - f3["failed_at"]).total_seconds() == 900
    assert b.staff_work(inst, ref) == []
    # F5 (PT GREEN): av_now() is clock_timestamp() + offset, so real time keeps running; the
    # not-yet-due check sits 60 s before the due time (was 1 s), the eligible step at it.
    b.advance(inst, payer, 840)
    assert run(inst, payer, ref, key) == "retry_not_due"
    b.advance(inst, payer, 60)
    assert run(inst, payer, ref, key) == "failed:transient"             # fourth: eligible
    rows = b.attempts_of(inst, ref)
    assert [r[1] for r in rows] == ["failed"] * 4
    assert list(payer.receipts) == [str(r[0]) for r in rows]             # four receipts
    budget = b3.scope_budget(inst, ref, key, OP)
    assert (budget["used"], budget["exhausted"], budget["exhausted_reason"]) == (3, True, "budget")
    assert b.failure(inst, str(rows[3][0]))["next_due_at"] is None
    assert [(r[0], r[1]) for r in b.staff_work(inst, ref)] == [(str(rows[3][0]), "budget")]
    assert run(inst, payer, ref, key) == "retry_exhausted"               # fifth: refused
    with pytest.raises(psycopg.Error, match="RETRY_NOT_ELIGIBLE"):
        d.claim(inst, ref, key, rev, b.W3)                               # D3a entry point
    assert len(b.attempts_of(inst, ref)) == 4 and len(payer.submits) == 4


def test_u13_exhausted_v2_staff_outcome_blocks_v3(retained: b3.D3B2Install) -> None:
    inst = d.ready(retained)
    ref, _p, rev = d.appointment(inst)
    key = d.membership_key(inst, ref)
    a1, epoch = slice2_dispatched(inst, ref, key, rev)
    payer = b3.SimPayer3({(OP, 1): "permanent"})
    asyncio.run(payer.submit(a1, {"attempt_id": a1, "operation_ref": OP, "question_key": key,
                                  "submit_by": submit_by(payer)}))
    assert d.outcome(b.fail(inst, a1, b.W1, epoch, "permanent", "sim_permanent")) == "failed"
    assert [(r[0], r[1]) for r in b.staff_work(inst, ref)] == [(a1, "permanent")]
    assert b.budget(inst, ref)["exhausted"] is True                       # genuine 185 state
    upgrade(inst)
    assert run(inst, payer, ref, key) == "retry_exhausted"
    assert len(b.attempts_of(inst, ref)) == 1 and payer.submits == [a1]
    entries = [w for w in b3.work_entries(inst, ref) if w.get("question_type") == "M"]
    assert len(entries) == 1 and entries[0]["recovery"] == "exhausted"


def test_u14_additive_migration_keeps_installed_unit_checksums(
        retained: b3.D3B2Install) -> None:
    inst = d.ready(retained)
    before = b3.ledger(inst)
    assert max(before).startswith("t185_"), max(before)
    target = upgrade(inst)
    after = b3.ledger(inst)
    assert {k: v for k, v in after.items() if k in before} == before
    added = sorted(set(after) - set(before))
    assert added and all(int(k[1:4]) > BASELINE for k in added), added
    assert int(max(after)[1:4]) == target
    (row,) = d.q(inst, "SELECT prior_state, new_state, reason_code FROM"
                 " shared.tenant_state_history WHERE tenant_id = %s ORDER BY event_id DESC"
                 " LIMIT 1", (inst.tenant_id,))
    assert tuple(row) == ("active", "active", "tenant_upgraded")


# --- Codex review ba3ce9f (2026-12-01), finding 1: retained claimed rows carry no request ---

def test_u15_retained_claimed_row_is_bound_to_its_own_question_before_any_send(
        retained: b3.D3B2Install) -> None:
    """A slice-2 attempt claimed (not yet authorized) before t186 has `request` NULL. The v3
    run joins it and binds, atomically and before any submission, the compatible payload:
    the attempt's OWN question only, on the row's operation - the gate then sees a stored
    request and settlement accepts the original key. One submission, that payload sent."""
    inst = d.ready(retained)
    ref, _p, rev = d.appointment(inst)
    key = d.membership_key(inst, ref)
    assert d.outcome(d.reassess(inst, ref, at(-5))) in ("published", "already_current")
    got = b.claim_v2(inst, ref, key, rev, b.W1)
    assert d.outcome(got) == "inserted", got
    a1 = str(got["attempt_id"])
    upgrade(inst)
    (row,) = d.q(inst, "SELECT request, requested_keys, state FROM {s}.m05_av_attempts"
                 " WHERE attempt_id = %s", (a1,))
    assert (row[0], row[1], row[2]) == (None, None, "claimed")
    payer = b3.SimPayer3()
    assert run(inst, payer, ref, key, b.W1) == "settled"                 # the claiming worker
    rows = b.attempts_of(inst, ref)
    assert [(str(r[0]), r[1]) for r in rows] == [(a1, "settled")]        # the SAME id
    assert payer.submits == [a1]
    sent = dict(payer.requests)[a1]["request"]
    assert [q["question_key"] for q in sent["questions"]] == [key]
    assert sent["operation_ref"] == OP
    (row,) = d.q(inst, "SELECT request, requested_keys FROM {s}.m05_av_attempts"
                 " WHERE attempt_id = %s", (a1,))
    assert row[0] == sent and row[1] == [key]
    kinds = [k for (k, _v) in b.audit_rows(inst, a1)]
    assert kinds.index("request_bound") < kinds.index("settled")   # bound before the send
    assert len(b.evidence_for(inst, a1)) == 1


def test_u15b_retained_claimed_row_whose_inputs_are_missing_is_cancelled_not_sent(
        retained: b3.D3B2Install) -> None:
    """The same retained row when its inputs cannot be built at the v3 claim (no member id
    on the coverage): the row is cancelled (`missing_input`) before any submission, one
    staff-work item without an attempt, zero submissions, no replacement attempt."""
    inst = d.ready(retained)
    ref, _p, rev = d.appointment(inst, member_id=None)
    key = d.membership_key(inst, ref)
    assert d.outcome(d.reassess(inst, ref, at(-5))) in ("published", "already_current")
    got = b.claim_v2(inst, ref, key, rev, b.W1)
    assert d.outcome(got) == "inserted", got
    a1 = str(got["attempt_id"])
    upgrade(inst)
    payer = b3.SimPayer3()
    assert run(inst, payer, ref, key, b.W1) == "missing_input"
    assert [(str(r[0]), r[1]) for r in b.attempts_of(inst, ref)] == [(a1, "cancelled")]
    assert d.attempt_row(inst, a1)[3] == "missing_input"
    assert payer.submits == []
    assert [(r[0], r[1], r[2]) for r in b3.staff_rows(inst, ref)] == [(None, key, "missing_input")]
    assert run(inst, payer, ref, key, b.W1) == "missing_input"            # idempotent
    assert len(b.attempts_of(inst, ref)) == 1 and len(b3.staff_rows(inst, ref)) == 1
