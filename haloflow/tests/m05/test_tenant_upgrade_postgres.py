"""M01 tenant upgrade lifecycle: U01-U10 (RED BY DESIGN on main 489ee0b).

Owner authority: Rachel, 2026-11-30 2:44 PM ET (`claude_owner-decision-m01-upgrade-2026-11-30.md`).
Design v1 (2bb8c7aa) accepted by Codex 2026-11-30T19:51:30Z with additions
(`codex_m01-upgrade-design-review.md`): two registry targets available on main; a
ledger-ahead / record-lagging stale case; publication atomicity; an already-current tenant
is verified before success; startup behaviour unchanged.

The gap (measured 2026-11-30): `TenantMigrationRunner.apply` brings the schema and its
ledger to the registry target but never writes `shared.tenants.schema_version`; only
provisioning does. The tenant resolver therefore refuses an upgraded tenant with
SCHEMA_VERSION_INCOMPATIBLE. Admission is correct and is not changed here.

Registries (both on main): the D3a synthetic registry (target 173) is the "old" version and
the D3b registry (target 180 on main; measured, so the slice-2 target once #126 lands)
the "new" one. These rows live under tests/m05 because
they use the synthetic tenant fixtures; nothing here imports unmerged slice-2 code.

PINS (new `haloflow.m01.provisioning.upgrader`):
- `TenantUpgrader(connect_provisioner, connect_migrator, runner, *,
  supported_schema_versions, manifest)`; `upgrade(UpgradeRequest) -> UpgradeOutcome`.
- `UpgradeRequest(tenant_id, schema_key, actor_id, execution_id, actor_kind="workload",
  reason_code="tenant_upgraded")` (the provisioning request's shape).
- `UpgradeOutcome(tenant_id, from_version, to_version, applied_migrations, published)`.
- Refusals raise `TenantUpgradeFailed(reason_code)`; migration failures propagate as the
  runner's `TenantMigrationFailed`. A database error during publication raises
  `TenantUpgradeFailed("REGISTRY_WRITE_FAILED")` chained `from` a sanitized error naming
  only the SQLSTATE (no driver text), as provisioning's activation does. Codes:
  SCHEMA_VERSION_UNSUPPORTED (target not supported; before any I/O), TENANT_NOT_FOUND,
  REGISTRY_TENANT_MISMATCH, UPGRADE_STATE_INVALID (not active), UPGRADE_STALE_TARGET
  (recorded version above the target, or applied ledger units beyond the target registry),
  VERIFICATION_FAILED, UPGRADE_CONFLICT (compare-and-set lost), REGISTRY_WRITE_FAILED.
- Order: validate -> role safety -> under the runner's tenant advisory lock: read the row ->
  apply -> verify (ledger exactly the registry at its checksums + the installed-state
  comparator) -> publish the version and one `active -> active` history row in ONE
  transaction (compare-and-set on the recorded version). An already-current tenant is
  verified and returns published=False.
- Synthetic verification assumes an idle tenant (Codex): lock serialisation of upgrades does
  not by itself make an upgrade safe under live worker traffic.
"""

from __future__ import annotations

import asyncio
import threading
import time
import uuid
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

OLD = 173
# The "new" version and its last unit are measured from the D3b registry: 180 (slice 1) on
# main, the slice-2 target once #126 is on top. Rows never hard-code either.
NEW = int(b.d3b_registry().target_version)
NEW_LAST = max(str(u.migration_id) for u in b.d3b_registry())
HISTORY_SQL = ("SELECT prior_state, new_state, reason_code FROM shared.tenant_state_history"
               " WHERE tenant_id = %s ORDER BY event_id")


@pytest.fixture
def old_tenant(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
               m05_reset: Any) -> Iterator[d.D3AInstall]:
    """A tenant provisioned at the D3a target (173)."""
    yield from d.module_install(request, m02_ids, m05_reset, f"m01up:{request.node.name}")


@pytest.fixture
def new_tenant(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
               m05_reset: Any) -> Iterator[b.D3BInstall]:
    """A tenant provisioned at the D3b target (NEW)."""
    yield from b.module_install(request, m02_ids, m05_reset, f"m01up-n:{request.node.name}")


def at(seconds: float) -> str:
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=seconds)
    return base.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def old_registry() -> Any:
    from haloflow.synthetic.composition import build_synthetic_registry

    return build_synthetic_registry(include_el1=True, include_el2=True, include_d3a=True)


def new_registry() -> Any:
    return b.d3b_registry()


def runner_for(inst: sa.SAInstall, registry: Any) -> Any:
    from staff_support import staff_manifest

    from haloflow.m01.provisioning import TenantMigrationRunner

    return TenantMigrationRunner(m02_support._connection_factory(  # noqa: SLF001
        inst.ids.logins[sa.MIGRATOR]), registry, manifest=staff_manifest())


def upgrader_for(inst: sa.SAInstall, registry: Any,
                 supported: frozenset[int] | None = None) -> Any:
    from staff_support import staff_manifest

    from haloflow.m01.provisioning.upgrader import TenantUpgrader

    target = int(registry.target_version)
    return TenantUpgrader(
        m02_support._connection_factory(inst.ids.logins["haloflow_provisioner"]),  # noqa: SLF001
        m02_support._connection_factory(inst.ids.logins[sa.MIGRATOR]),  # noqa: SLF001
        runner_for(inst, registry),
        supported_schema_versions=supported if supported is not None else frozenset({target}),
        manifest=staff_manifest())


def request_for(inst: sa.SAInstall, reason: str = "tenant_upgraded") -> Any:
    from haloflow.m01.provisioning.upgrader import UpgradeRequest

    return UpgradeRequest(tenant_id=inst.tenant_id, schema_key=inst.schema,
                          actor_id="m01-upgrade-test", execution_id=uuid.uuid4(),
                          reason_code=reason)


def upgrade(inst: sa.SAInstall, registry: Any, *, supported: frozenset[int] | None = None,
            reason: str = "tenant_upgraded") -> Any:
    return asyncio.run(upgrader_for(inst, registry, supported).upgrade(
        request_for(inst, reason)))


def failure_code(inst: sa.SAInstall, registry: Any, **kw: Any) -> str:
    from haloflow.m01.provisioning.upgrader import TenantUpgradeFailed

    with pytest.raises(TenantUpgradeFailed) as raised:
        upgrade(inst, registry, **kw)
    return str(raised.value.reason_code)


def recorded(inst: sa.SAInstall) -> tuple[str, int]:
    row = sa.admin(inst, "SELECT lifecycle_state, schema_version FROM shared.tenants"
                         " WHERE tenant_id = %s", (inst.tenant_id,))
    return str(row[0][0]), int(row[0][1])


def history(inst: sa.SAInstall) -> list[tuple[Any, ...]]:
    return [tuple(r) for r in sa.admin(inst, HISTORY_SQL, (inst.tenant_id,))]


def applied(inst: sa.SAInstall) -> list[str]:
    return [str(r[0]) for r in sa.admin(
        inst, "SELECT migration_id FROM shared.schema_migrations WHERE tenant_id = %s"
              " AND state = 'applied' ORDER BY migration_id", (inst.tenant_id,))]


def worker_settles(inst: d.D3AInstall) -> str:
    """The D3b worker (supported = {NEW}) on this tenant: one membership question."""
    ref, _patient, _rev = d.appointment(inst)
    return asyncio.run(b.run_once(inst, b.SimPayer(), ref, d.membership_key(inst, ref), b.W1))


def ledger(inst: sa.SAInstall) -> list[tuple[Any, ...]]:
    """The tenant's whole ledger, every state (r2: exact-membership rows)."""
    return [tuple(r) for r in sa.admin(
        inst, "SELECT migration_id, state, checksum, attempt, completed_at"
              " FROM shared.schema_migrations WHERE tenant_id = %s ORDER BY migration_id",
        (inst.tenant_id,))]


def counted_upgrader(inst: sa.SAInstall, registry: Any,
                     during_apply: Any = None) -> tuple[Any, list[int]]:
    """An upgrader whose runner counts `apply_within_lock` calls; `during_apply(inst)` runs
    inside the lock before the real apply (r2: a unit appearing during the upgrade)."""
    upgrader = upgrader_for(inst, registry)
    runner = upgrader._runner  # noqa: SLF001 - the counted seam is the upgrader's runner
    calls: list[int] = []
    real = runner.apply_within_lock

    async def counting(**kw: Any) -> Any:
        calls.append(1)
        if during_apply is not None:
            during_apply(inst)
        return await real(**kw)

    runner.apply_within_lock = counting
    return upgrader, calls


def refused(upgrader: Any, inst: sa.SAInstall) -> str:
    from haloflow.m01.provisioning.upgrader import TenantUpgradeFailed

    with pytest.raises(TenantUpgradeFailed) as raised:
        asyncio.run(upgrader.upgrade(request_for(inst)))
    return str(raised.value.reason_code)


UNEXPECTED = "t999_unexpected_unit"


def add_unexpected_failed_unit(inst: sa.SAInstall) -> None:
    sa.admin(inst, "INSERT INTO shared.schema_migrations (tenant_id, migration_id, checksum,"
                   " state, sanitized_error_code) VALUES (%s, %s, %s, 'failed', 'X')",
             (inst.tenant_id, UNEXPECTED, "0" * 64))


def tamper(inst: sa.SAInstall) -> None:
    """Redefine one typed slice-1 gateway's body as the admin (installed-state drift)."""
    sa.admin(inst, f"CREATE OR REPLACE FUNCTION {inst.schema}.m05_av_test_clock_offset"
                   "(p_ms int8) RETURNS boolean LANGUAGE sql AS $$ SELECT false $$")


# --- U01 the lifecycle boundary, then the worker on the same tenant ------------------------

def test_m01_u01_apply_alone_leaves_the_record_upgrade_publishes_it(
        old_tenant: d.D3AInstall) -> None:
    inst = d.ready(old_tenant)
    assert recorded(inst) == ("active", OLD)
    before_history = history(inst)
    asyncio.run(runner_for(inst, new_registry()).apply(tenant_id=inst.tenant_id,
                                                      schema_key=inst.schema))
    assert max(applied(inst)) == NEW_LAST
    assert recorded(inst) == ("active", OLD)              # the gap: apply never publishes
    from haloflow.m01.errors import TenantUnavailable

    with pytest.raises(TenantUnavailable) as refused:
        worker_settles(inst)
    assert refused.value.reason_code == "SCHEMA_VERSION_INCOMPATIBLE"

    outcome = upgrade(inst, new_registry())
    assert (outcome.from_version, outcome.to_version, outcome.published) == (OLD, NEW, True)
    assert outcome.applied_migrations == ()               # apply had already run
    assert recorded(inst) == ("active", NEW)
    assert history(inst) == [*before_history, ("active", "active", "tenant_upgraded")]
    assert worker_settles(inst) == "settled"              # same retained tenant


# --- U02/U03 failed migration, then retry after the partial migration -----------------------

def test_m01_u02_u03_failed_migration_keeps_the_record_and_retry_publishes(
        old_tenant: d.D3AInstall) -> None:
    from haloflow.m01.provisioning.runner import TenantMigrationFailed

    inst = d.ready(old_tenant)
    before_history = history(inst)
    # a conflicting object makes t174 (ADD COLUMN retry_count) fail
    sa.admin(inst, f"ALTER TABLE {inst.schema}.m05_av_attempts ADD COLUMN retry_count int")
    with pytest.raises(TenantMigrationFailed):
        upgrade(inst, new_registry())
    assert recorded(inst) == ("active", OLD)
    assert history(inst) == before_history
    assert "t174_m05_av_recovery" not in applied(inst)

    sa.admin(inst, f"ALTER TABLE {inst.schema}.m05_av_attempts DROP COLUMN retry_count")
    outcome = upgrade(inst, new_registry())
    assert (outcome.to_version, outcome.published) == (NEW, True)
    assert "t174_m05_av_recovery" in outcome.applied_migrations
    assert recorded(inst) == ("active", NEW)
    assert len(history(inst)) == len(before_history) + 1


def test_m01_u03_interrupted_after_migration_before_publication(
        old_tenant: d.D3AInstall) -> None:
    """The state a crash between apply and publication leaves (ledger NEW, record 173) is
    completed by the next upgrade: nothing re-applied, verified, published once."""
    inst = d.ready(old_tenant)
    asyncio.run(runner_for(inst, new_registry()).apply(tenant_id=inst.tenant_id,
                                                      schema_key=inst.schema))
    first = upgrade(inst, new_registry())
    again = upgrade(inst, new_registry())
    assert (first.published, first.applied_migrations) == (True, ())
    assert (again.published, again.from_version, again.to_version) == (False, NEW, NEW)
    assert recorded(inst) == ("active", NEW)
    assert [h for h in history(inst) if h[2] == "tenant_upgraded"] == [
        ("active", "active", "tenant_upgraded")]


# --- U04 failed verification; U10 an already-current tenant is verified --------------------

def test_m01_u04_failed_verification_keeps_the_previous_record(
        old_tenant: d.D3AInstall) -> None:
    inst = d.ready(old_tenant)
    before_history = history(inst)
    asyncio.run(runner_for(inst, new_registry()).apply(tenant_id=inst.tenant_id,
                                                      schema_key=inst.schema))
    tamper(inst)
    assert failure_code(inst, new_registry()) == "VERIFICATION_FAILED"
    assert recorded(inst) == ("active", OLD)
    assert history(inst) == before_history


def test_m01_u10_already_current_is_verified_before_success(new_tenant: b.D3BInstall) -> None:
    inst = d.ready(new_tenant)
    assert recorded(inst) == ("active", NEW)
    ok = upgrade(inst, new_registry())
    assert (ok.published, ok.from_version, ok.to_version) == (False, NEW, NEW)
    tamper(inst)
    assert failure_code(inst, new_registry()) == "VERIFICATION_FAILED"
    assert recorded(inst) == ("active", NEW)


# --- r2 (Codex eee2f16 review): already-current is verify-only; exact ledger ---------------

@pytest.mark.parametrize("damage", ["missing_last_unit", "last_unit_failed"])
def test_m01_u10b_already_current_with_incomplete_ledger_is_refused_without_apply(
        new_tenant: b.D3BInstall, damage: str) -> None:
    """recorded == target never calls apply_within_lock: an incomplete current ledger is
    refused by verification, and no migration SQL runs (ledger and history unchanged)."""
    inst = d.ready(new_tenant)
    assert recorded(inst) == ("active", NEW)
    if damage == "missing_last_unit":
        sa.admin(inst, "DELETE FROM shared.schema_migrations WHERE tenant_id = %s"
                       " AND migration_id = %s", (inst.tenant_id, NEW_LAST))
    else:
        sa.admin(inst, "UPDATE shared.schema_migrations SET state = 'failed',"
                       " sanitized_error_code = 'X' WHERE tenant_id = %s AND migration_id = %s",
                 (inst.tenant_id, NEW_LAST))
    before_ledger, before_history = ledger(inst), history(inst)
    upgrader, calls = counted_upgrader(inst, new_registry())
    assert refused(upgrader, inst) == "VERIFICATION_FAILED"
    assert calls == []
    assert ledger(inst) == before_ledger
    assert history(inst) == before_history
    assert recorded(inst) == ("active", NEW)


def test_m01_u06c_unexpected_non_applied_unit_refused_before_apply(
        old_tenant: d.D3AInstall) -> None:
    """A failed unit outside the target registry (an interrupted newer upgrade) is refused
    before any apply, whatever its state."""
    inst = d.ready(old_tenant)
    add_unexpected_failed_unit(inst)
    before_ledger, before_history = ledger(inst), history(inst)
    upgrader, calls = counted_upgrader(inst, new_registry())
    assert refused(upgrader, inst) == "UPGRADE_STALE_TARGET"
    assert calls == []
    assert ledger(inst) == before_ledger
    assert history(inst) == before_history
    assert recorded(inst) == ("active", OLD)


def test_m01_u06d_unexpected_unit_appearing_during_apply_fails_verification(
        old_tenant: d.D3AInstall) -> None:
    """Verification compares the WHOLE tenant ledger (every state) with the registry: a
    failed unit outside it that appears during the upgrade is not filtered away."""
    inst = d.ready(old_tenant)
    before_history = history(inst)
    upgrader, calls = counted_upgrader(inst, new_registry(),
                                       during_apply=add_unexpected_failed_unit)
    assert refused(upgrader, inst) == "VERIFICATION_FAILED"
    assert calls == [1]
    assert recorded(inst) == ("active", OLD)
    assert history(inst) == before_history
    assert (UNEXPECTED, "failed") in [(r[0], r[1]) for r in ledger(inst)]


# --- U05 competing upgrades ----------------------------------------------------------------

def test_m01_u05_competing_upgrades_publish_once(old_tenant: d.D3AInstall) -> None:
    """The tenant's advisory lock is held by an admin session; two upgrades are started and
    observed waiting on it; on release exactly one publishes and the other finds the tenant
    already current. One history row."""
    from haloflow.m01.provisioning.runner import MIGRATION_LOCK_NAMESPACE, tenant_lock_key

    inst = d.ready(old_tenant)
    before_history = history(inst)
    key = tenant_lock_key(inst.tenant_id)
    results: list[Any] = []
    errors: list[BaseException] = []
    release = threading.Event()
    held = threading.Event()

    def holder() -> None:
        try:
            with psycopg.connect(inst.ids.admin, autocommit=True) as conn:
                conn.execute("SELECT pg_advisory_lock(%s, %s)", (MIGRATION_LOCK_NAMESPACE, key))
                held.set()
                release.wait(30)
                conn.execute("SELECT pg_advisory_unlock(%s, %s)",
                             (MIGRATION_LOCK_NAMESPACE, key))
        except BaseException as error:  # noqa: BLE001 - re-raised below
            errors.append(error)
            held.set()

    def contender() -> None:
        try:
            results.append(upgrade(inst, new_registry()))
        except BaseException as error:  # noqa: BLE001 - re-raised below
            errors.append(error)

    threads = [threading.Thread(target=holder), threading.Thread(target=contender),
               threading.Thread(target=contender)]
    threads[0].start()
    try:
        assert held.wait(10) and not errors
        threads[1].start()
        threads[2].start()
        deadline = time.monotonic() + 10
        waiting = 0
        while time.monotonic() < deadline:
            waiting = int(sa.admin(inst, "SELECT count(*) FROM pg_catalog.pg_locks"
                                         " WHERE locktype = 'advisory' AND NOT granted"
                                         " AND classid = %s::oid AND objid = %s::oid",
                                   (MIGRATION_LOCK_NAMESPACE, key % (1 << 32)))[0][0])
            if waiting >= 2 or len(errors) > 0:
                break
            time.sleep(0.05)
        if errors:
            raise errors[0]
        assert waiting >= 2, "both upgrades must be observed waiting on the tenant lock"
    finally:
        release.set()
        for thread in threads:
            thread.join(60)
    if errors:
        raise errors[0]
    assert sorted(r.published for r in results) == [False, True]
    assert recorded(inst) == ("active", NEW)
    assert len(history(inst)) == len(before_history) + 1


# --- U06 stale attempts ----------------------------------------------------------------------

def test_m01_u06_stale_target_cannot_overwrite_a_newer_record(new_tenant: b.D3BInstall) -> None:
    inst = d.ready(new_tenant)
    before = applied(inst)
    assert failure_code(inst, old_registry()) == "UPGRADE_STALE_TARGET"
    assert recorded(inst) == ("active", NEW)
    assert applied(inst) == before


def test_m01_u06b_ledger_ahead_of_a_lagging_record_refuses_the_stale_target(
        old_tenant: d.D3AInstall) -> None:
    """An interrupted newer upgrade left the ledger at NEW and the record at 173; a stale
    caller with the 173 registry must not publish (or verify) 173 as current."""
    inst = d.ready(old_tenant)
    asyncio.run(runner_for(inst, new_registry()).apply(tenant_id=inst.tenant_id,
                                                      schema_key=inst.schema))
    before_history = history(inst)
    assert failure_code(inst, old_registry()) == "UPGRADE_STALE_TARGET"
    assert recorded(inst) == ("active", OLD)
    assert history(inst) == before_history


# --- U07 unsupported target; U08 non-active tenant ------------------------------------------

def test_m01_u07_unsupported_target_refused_before_any_io(old_tenant: d.D3AInstall) -> None:
    """The upgrader's two connection factories and the runner's fail if called at all: the
    refusal happens before any I/O."""
    from staff_support import staff_manifest

    from haloflow.m01.provisioning import TenantMigrationRunner
    from haloflow.m01.provisioning.upgrader import TenantUpgradeFailed, TenantUpgrader

    inst = d.ready(old_tenant)
    before = applied(inst)
    calls: list[str] = []

    def refusing(name: str) -> Any:
        async def connect() -> Any:
            calls.append(name)
            raise AssertionError(f"{name} connection factory called before refusal")

        return connect

    runner = TenantMigrationRunner(refusing("runner"), new_registry(),
                                   manifest=staff_manifest())
    upgrader = TenantUpgrader(refusing("provisioner"), refusing("migrator"), runner,
                              supported_schema_versions=frozenset({OLD}),
                              manifest=staff_manifest())
    with pytest.raises(TenantUpgradeFailed) as raised:
        asyncio.run(upgrader.upgrade(request_for(inst)))
    assert raised.value.reason_code == "SCHEMA_VERSION_UNSUPPORTED"
    assert calls == []
    assert applied(inst) == before and recorded(inst) == ("active", OLD)


def test_m01_u08_non_active_tenant_is_not_upgraded(old_tenant: d.D3AInstall) -> None:
    inst = d.ready(old_tenant)
    before = applied(inst)
    sa.admin(inst, "UPDATE shared.tenants SET lifecycle_state = 'suspended'"
                   " WHERE tenant_id = %s", (inst.tenant_id,))
    try:
        assert failure_code(inst, new_registry()) == "UPGRADE_STATE_INVALID"
        assert applied(inst) == before
        assert recorded(inst) == ("suspended", OLD)
    finally:
        sa.admin(inst, "UPDATE shared.tenants SET lifecycle_state = 'active'"
                       " WHERE tenant_id = %s", (inst.tenant_id,))


# --- U09 publication atomicity ---------------------------------------------------------------

def test_m01_u09_failed_publication_leaves_neither_version_nor_history(
        old_tenant: d.D3AInstall) -> None:
    """With the ordinary upgrade reason, a history write for THIS tenant fails with a
    distinctive SQLSTATE and marker (test trigger). The upgrade fails with
    REGISTRY_WRITE_FAILED whose cause is exactly that fault, and the version update in the
    same transaction is rolled back: neither a version-only nor a history-only change
    survives. Without the fault the retry publishes once."""
    from haloflow.m01.provisioning.upgrader import TenantUpgradeFailed

    inst = d.ready(old_tenant)
    before_history = history(inst)
    trig = f"m01up_fail_{inst.schema}"
    sa.admin(inst, f"""
        CREATE FUNCTION shared.{trig}() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.tenant_id = '{inst.tenant_id}' THEN
                RAISE EXCEPTION USING ERRCODE = 'P0B09',
                    MESSAGE = 'M01UP_INJECTED_PUBLICATION_FAULT';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER {trig} BEFORE INSERT ON shared.tenant_state_history
            FOR EACH ROW EXECUTE FUNCTION shared.{trig}();""")
    try:
        with pytest.raises(TenantUpgradeFailed) as raised:
            upgrade(inst, new_registry())
        assert raised.value.reason_code == "REGISTRY_WRITE_FAILED"
        # M01 never carries driver text: the cause is the sanitized error naming only the
        # SQLSTATE (as provisioning's activation); P0B09 is the injected fault's own code.
        cause = raised.value.__cause__
        assert isinstance(cause, RuntimeError), cause
        assert str(cause) == "database error, sqlstate P0B09"
        assert "M01UP_INJECTED_PUBLICATION_FAULT" not in str(cause)
        assert recorded(inst) == ("active", OLD)          # no version-only update
        assert history(inst) == before_history            # no history-only row
        assert max(applied(inst)) == NEW_LAST   # migration stood
    finally:
        sa.admin(inst, f"DROP TRIGGER {trig} ON shared.tenant_state_history;"
                       f" DROP FUNCTION shared.{trig}()")
    outcome = upgrade(inst, new_registry())
    assert (outcome.published, outcome.applied_migrations) == (True, ())
    assert recorded(inst) == ("active", NEW)
    assert history(inst) == [*before_history, ("active", "active", "tenant_upgraded")]
