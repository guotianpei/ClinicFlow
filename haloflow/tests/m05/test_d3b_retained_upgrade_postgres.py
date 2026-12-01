"""D3b slice 2 on a RETAINED tenant upgraded 180 -> 185 through M01's TenantUpgrader.

Codex's merge-order condition (M01 design review, 2026-11-30): after the M01 upgrade
lifecycle exists, a tenant provisioned at the D3b slice-1 baseline (t180) must be upgraded
in place to the slice-2 registry and then run the slice-2 worker end to end: a transient
failure, no retry before it is due, then the retry settles.

Sequence on one tenant:
1. Provisioned at t180 (`b.module_install_baseline`), recorded version 180.
2. `TenantMigrationRunner.apply` alone: ledger reaches the slice-2 target, the record stays
   180, and the slice-2 worker is refused SCHEMA_VERSION_INCOMPATIBLE (the M01 gap).
3. `TenantUpgrader.upgrade`: verifies and publishes 180 -> target, one active->active row.
4. Slice-2 worker: transient (failed:transient, budget 1, due 60 s after the anchored
   failure), retry_not_due at +30 s, settled at +60 s; two receipts, one evidence row.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from typing import Any

import d3a_support as d
import d3b_support as b
import m02_support
import pytest
import sa_support as sa

pytestmark = pytest.mark.postgres

OP = b.MEMBERSHIP_OP
BASELINE = 180


@pytest.fixture
def retained(
    request: pytest.FixtureRequest, m02_ids: m02_support.Identities, m05_reset: Any
) -> Iterator[b.D3B1Install]:
    yield from b.module_install_baseline(request, m02_ids, m05_reset, f"d3bru:{request.node.name}")


def recorded(inst: sa.SAInstall) -> tuple[str, int]:
    (row,) = d.q(
        inst,
        "SELECT lifecycle_state, schema_version FROM shared.tenants WHERE tenant_id = %s",
        (inst.tenant_id,),
    )
    return str(row[0]), int(row[1])


def history(inst: sa.SAInstall) -> list[tuple[Any, ...]]:
    return [
        tuple(r)
        for r in d.q(
            inst,
            "SELECT prior_state, new_state, reason_code FROM shared.tenant_state_history"
            " WHERE tenant_id = %s ORDER BY event_id",
            (inst.tenant_id,),
        )
    ]


def applied(inst: sa.SAInstall) -> list[str]:
    return sorted(
        str(r[0])
        for r in d.q(
            inst,
            "SELECT migration_id FROM shared.schema_migrations"
            " WHERE tenant_id = %s AND state = 'applied'",
            (inst.tenant_id,),
        )
    )


def run(inst: d.D3AInstall, payer: b.SimPayer, ref: str, key: str) -> str:
    return asyncio.run(b.run_once(inst, payer, ref, key, b.W1))


def test_d3b_retained_tenant_upgraded_180_to_slice2_retries_and_settles(
    retained: b.D3B1Install,
) -> None:
    from staff_support import staff_manifest

    from haloflow.m01.errors import TenantUnavailable
    from haloflow.m01.provisioning import TenantMigrationRunner
    from haloflow.m01.provisioning.upgrader import TenantUpgrader, UpgradeRequest

    inst = d.ready(retained)
    registry = b.d3b_registry()
    target = int(registry.target_version)
    slice2 = sorted(u.migration_id for u in registry if b.unit_version(u) > BASELINE)
    assert target > BASELINE and slice2, (target, slice2)
    assert recorded(inst) == ("active", BASELINE)
    assert max(applied(inst)).startswith("t180_")
    before = history(inst)

    def migrator() -> Any:
        return m02_support._connection_factory(inst.ids.logins[sa.MIGRATOR])  # noqa: SLF001

    runner = TenantMigrationRunner(migrator(), registry, manifest=staff_manifest())

    # 2. apply alone: schema and ledger move, the record does not; admission refuses.
    asyncio.run(runner.apply(tenant_id=inst.tenant_id, schema_key=inst.schema))
    assert applied(inst)[-len(slice2) :] == slice2
    assert recorded(inst) == ("active", BASELINE)
    ref, _patient, _rev = d.appointment(inst)
    key = d.membership_key(inst, ref)
    with pytest.raises(TenantUnavailable) as refused:
        run(inst, b.SimPayer(), ref, key)
    assert refused.value.reason_code == "SCHEMA_VERSION_INCOMPATIBLE"

    # 3. the M01 upgrade publishes the verified version.
    upgrader = TenantUpgrader(
        m02_support._connection_factory(inst.ids.logins["haloflow_provisioner"]),  # noqa: SLF001
        migrator(),
        runner,
        supported_schema_versions=b.d3b_supported(),
        manifest=staff_manifest(),
    )
    outcome = asyncio.run(
        upgrader.upgrade(
            UpgradeRequest(
                tenant_id=inst.tenant_id,
                schema_key=inst.schema,
                actor_id="d3b-retained-upgrade",
                execution_id=uuid.uuid4(),
            )
        )
    )
    assert (outcome.from_version, outcome.to_version, outcome.published) == (BASELINE, target, True)
    assert outcome.applied_migrations == ()  # apply had already run
    assert recorded(inst) == ("active", target)
    assert history(inst) == [*before, ("active", "active", "tenant_upgraded")]

    # 4. slice-2 worker on the same retained tenant: transient, not due, retry settles.
    payer = b.SimPayer({(OP, 1): "transient"})
    assert run(inst, payer, ref, key) == "failed:transient"
    (a1,) = [str(r[0]) for r in b.attempts_of(inst, ref)]
    f1 = b.failure(inst, a1)
    assert (f1["state"], f1["failure_class"]) == ("failed", "transient")
    assert (f1["next_due_at"] - f1["failed_at"]).total_seconds() == 60
    assert b.budget(inst, ref)["used"] == 1

    b.advance(inst, payer, 30)
    assert run(inst, payer, ref, key) == "retry_not_due"
    b.advance(inst, payer, 30)
    assert run(inst, payer, ref, key) == "settled"
    rows = b.attempts_of(inst, ref)
    assert [r[1] for r in rows] == ["failed", "settled"]
    assert list(payer.receipts) == [str(r[0]) for r in rows]  # two receipts
    assert len(b.evidence_for(inst, str(rows[1][0]))) == 1
    assert b.staff_work(inst, ref) == []
