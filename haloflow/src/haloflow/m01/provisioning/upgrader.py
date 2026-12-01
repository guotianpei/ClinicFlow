"""Tenant upgrade lifecycle: publish a tenant's recorded schema version after an upgrade.

Owner authority: Rachel, 2026-11-30 (`claude_owner-decision-m01-upgrade-2026-11-30.md`).
Design v1 accepted by Codex 2026-11-30T19:51:30Z (`codex_m01-upgrade-design-review.md`);
red tests 56bced1 accepted 2026-11-30T20:01:24Z.

The gap this closes: `TenantMigrationRunner.apply` brings a tenant's schema and its ledger
to the registry target but never writes `shared.tenants.schema_version`; only provisioning's
activation does. Admission (the resolver, startup) requires the recorded version to be
supported, so an upgraded tenant stayed unadmittable. Admission itself is NOT changed.

`TenantUpgrader.upgrade(request)`, in order:
1. Validate the request and require the registry target to be supported, before any I/O
   (SCHEMA_VERSION_UNSUPPORTED, as provisioning's R-E10).
2. Role safety on the provisioner connection (stage 1, as provisioning).
3. Under the runner's per-tenant advisory lock (the same lock provisioning and `apply` use):
   a. Read the registry row: TENANT_NOT_FOUND, REGISTRY_TENANT_MISMATCH,
      UPGRADE_STATE_INVALID (not active), UPGRADE_STALE_TARGET (recorded version above the
      target, or ledger units in ANY state outside the target registry - an interrupted or
      failed newer upgrade).
   b. `runner.apply_within_lock`, only when the recorded version is below the target (a
      migration failure propagates as TenantMigrationFailed). Already current never applies.
   c. Verify, on a migrator connection in one REPEATABLE READ, READ ONLY transaction: the
      tenant's WHOLE ledger (every row, every state) is exactly the registry's units, each
      applied, at the registry checksums, and
      every typed unit's installed function matches its frozen declaration (the shared
      installed-state comparator). Otherwise VERIFICATION_FAILED.
   d. Already current (recorded == target): return published=False after verification.
   e. Publish in ONE transaction: compare-and-set the recorded version (still active,
      still the version read in (a), below the target) and append one `active -> active`
      history row. Zero rows: UPGRADE_CONFLICT. A database error: REGISTRY_WRITE_FAILED,
      chained from a sanitized error (sqlstate only, never driver text), as provisioning.

Synthetic verification assumes an idle tenant: serialising upgrades on the tenant lock does
not by itself make an upgrade safe under live worker traffic (Codex).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from psycopg import AsyncConnection, sql
from psycopg import Error as PsycopgError

from haloflow.m01.errors import ConnectionModeRejected, ExecutionRoleUnavailable, M01Error
from haloflow.m01.provisioning import installed_state
from haloflow.m01.provisioning.codes import PreconditionCode, SanitizedErrorCode
from haloflow.m01.provisioning.installed_checks import FunctionCheck, registry_function_checks
from haloflow.m01.provisioning.manifest import ProvisioningManifest
from haloflow.m01.provisioning.role_safety import assert_execution_roles_safe
from haloflow.m01.provisioning.roles import PROVISIONER_ROLE
from haloflow.m01.provisioning.runner import (
    ConnectionFactory,
    TenantMigrationRunner,
    _assume_migrator,
    require_explicit_transactions,
)
from haloflow.m01.provisioning.verification import VerificationMismatch
from haloflow.m01.resolver import SCHEMA_KEY_PATTERN, TENANT_ID_PATTERN

_ACTOR_KINDS = frozenset({"actor", "workload"})
_ACTIVE = "active"

UNSUPPORTED = PreconditionCode.SCHEMA_VERSION_UNSUPPORTED.value
NOT_FOUND = "TENANT_NOT_FOUND"
MISMATCH = "REGISTRY_TENANT_MISMATCH"
STATE_INVALID = "UPGRADE_STATE_INVALID"
STALE_TARGET = "UPGRADE_STALE_TARGET"
VERIFICATION_FAILED = SanitizedErrorCode.VERIFICATION_FAILED.value
CONFLICT = "UPGRADE_CONFLICT"
REGISTRY_WRITE_FAILED = SanitizedErrorCode.REGISTRY_WRITE_FAILED.value
REASON_CODE_INVALID = "REASON_CODE_INVALID"


class TenantUpgradeFailed(M01Error):
    """A tenant upgrade did not publish. The recorded version is unchanged."""

    code = "TENANT_UPGRADE_FAILED"


@dataclass(frozen=True, slots=True)
class UpgradeRequest:
    tenant_id: str
    schema_key: str
    actor_id: str
    execution_id: UUID
    actor_kind: str = "workload"
    reason_code: str = "tenant_upgraded"


@dataclass(frozen=True, slots=True)
class UpgradeOutcome:
    tenant_id: str
    from_version: int
    to_version: int
    applied_migrations: tuple[str, ...]
    published: bool


class TenantUpgrader:
    """Migrates, verifies and then publishes one tenant's recorded schema version."""

    def __init__(
        self,
        connect_provisioner: ConnectionFactory,
        connect_migrator: ConnectionFactory,
        runner: TenantMigrationRunner,
        *,
        supported_schema_versions: Sequence[int] | frozenset[int] | range,
        manifest: ProvisioningManifest | None = None,
    ) -> None:
        self._connect_provisioner = connect_provisioner
        self._connect_migrator = connect_migrator
        self._runner = runner
        self._supported = frozenset(supported_schema_versions)
        if manifest is not None and manifest != runner.manifest:
            raise ValueError("runner and upgrader manifests must match")
        self._manifest = runner.manifest

    async def upgrade(self, request: UpgradeRequest) -> UpgradeOutcome:
        _validate_request(request)
        registry = self._runner.registry
        target = int(registry.target_version)
        if target not in self._supported:
            raise TenantUpgradeFailed(reason_code=UNSUPPORTED)
        expected_ledger = {unit.migration_id: unit.checksum for unit in registry}
        checks = registry_function_checks(registry)

        connection = await self._connect_provisioner()
        try:
            await _assume_provisioner(connection)
            try:
                await assert_execution_roles_safe(connection, registry, manifest=self._manifest)
            except ExecutionRoleUnavailable as error:
                raise TenantUpgradeFailed(reason_code=error.reason_code) from error
            async with self._runner.tenant_lock(request.tenant_id):
                recorded = await self._read_row(connection, request, target)
                await self._refuse_ledger_ahead(request, expected_ledger)
                published = recorded < target
                # Already current is verification only: never apply (r2, Codex eee2f16).
                applied = (await self._runner.apply_within_lock(
                    tenant_id=request.tenant_id, schema_key=request.schema_key)
                    if published else ())
                await self._verify(request, expected_ledger, checks)
                if published:
                    await self._publish(connection, request, recorded, target)
        finally:
            await connection.close()
        return UpgradeOutcome(
            tenant_id=request.tenant_id, from_version=recorded, to_version=target,
            applied_migrations=tuple(o.migration_id for o in applied if o.applied),
            published=published)

    async def _read_row(self, connection: AsyncConnection, request: UpgradeRequest,
                        target: int) -> int:
        async with connection.transaction():
            row = await (await connection.execute(
                "SELECT schema_key, lifecycle_state, schema_version FROM shared.tenants"
                " WHERE tenant_id = %s", (request.tenant_id,))).fetchone()
        if row is None:
            raise TenantUpgradeFailed(reason_code=NOT_FOUND)
        schema_key, lifecycle_state, version = row
        if schema_key != request.schema_key:
            raise TenantUpgradeFailed(reason_code=MISMATCH)
        if lifecycle_state != _ACTIVE:
            raise TenantUpgradeFailed(reason_code=STATE_INVALID)
        if type(version) is not int:
            raise TenantUpgradeFailed(reason_code=VERIFICATION_FAILED)
        if version > target:
            raise TenantUpgradeFailed(reason_code=STALE_TARGET)
        return version

    async def _ledger(self, connection: AsyncConnection,
                      tenant_id: str) -> list[tuple[str, str, str]]:
        rows = await (await connection.execute(
            "SELECT migration_id, state, checksum FROM shared.schema_migrations"
            " WHERE tenant_id = %s", (tenant_id,))).fetchall()
        return [(str(r[0]), str(r[1]), str(r[2])) for r in rows]

    async def _refuse_ledger_ahead(self, request: UpgradeRequest,
                                   expected: dict[str, str]) -> None:
        """Applied units outside the target registry: a newer upgrade already ran."""
        connection = await self._connect_migrator()
        try:
            await _assume_migrator(connection)
            async with connection.transaction():
                ledger = await self._ledger(connection, request.tenant_id)
        finally:
            await connection.close()
        # Any unit outside the target registry, whatever its state (r2): an interrupted or
        # failed newer upgrade must not be verified past or published over.
        if any(mid not in expected for mid, _state, _c in ledger):
            raise TenantUpgradeFailed(reason_code=STALE_TARGET)

    async def _verify(self, request: UpgradeRequest, expected: dict[str, str],
                      checks: Sequence[FunctionCheck]) -> None:
        connection = await self._connect_migrator()
        try:
            await _assume_migrator(connection)
            await connection.execute("BEGIN ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            try:
                # Exact tenant ledger (r2): every row, every state. The membership must be
                # the registry's units, each applied, at its registry checksum; nothing is
                # filtered away before comparing.
                ledger = await self._ledger(connection, request.tenant_id)
                exact = {mid: (state, checksum) for mid, state, checksum in ledger}
                if len(exact) != len(ledger) or exact != {
                        mid: ("applied", checksum) for mid, checksum in expected.items()}:
                    raise TenantUpgradeFailed(reason_code=VERIFICATION_FAILED)
                for check in checks:
                    profile = check.profile
                    expected_config, expected_body = check.expected(request.schema_key)
                    rows = await (await connection.execute(
                        installed_state.INSTALLED_FUNCTION_QUERY,
                        (list(profile.argument_types), profile.return_type,
                         request.schema_key, profile.function_name))).fetchall()
                    try:
                        installed_state.compare_installed_function(
                            profile, schema_key=request.schema_key,
                            expected_config=expected_config, expected_body=expected_body,
                            rows=rows)
                    except VerificationMismatch:
                        raise TenantUpgradeFailed(reason_code=VERIFICATION_FAILED) from None
            finally:
                await connection.rollback()
        except PsycopgError as error:
            raise TenantUpgradeFailed(reason_code=VERIFICATION_FAILED) from _sanitize(error)
        finally:
            await connection.close()

    async def _publish(self, connection: AsyncConnection, request: UpgradeRequest,
                       recorded: int, target: int) -> None:
        try:
            async with connection.transaction():
                cursor = await connection.execute(
                    """
                    UPDATE shared.tenants
                       SET schema_version = %s, updated_at = statement_timestamp()
                     WHERE tenant_id = %s AND schema_key = %s
                       AND lifecycle_state = 'active'
                       AND schema_version = %s AND schema_version < %s
                    """,
                    (target, request.tenant_id, request.schema_key, recorded, target))
                if cursor.rowcount != 1:
                    raise TenantUpgradeFailed(reason_code=CONFLICT)
                await connection.execute(
                    """
                    INSERT INTO shared.tenant_state_history
                        (tenant_id, prior_state, new_state, reason_code,
                         actor_kind, actor_id, execution_id)
                    VALUES (%s, 'active', 'active', %s, %s, %s, %s)
                    """,
                    (request.tenant_id, request.reason_code, request.actor_kind,
                     request.actor_id, request.execution_id))
        except PsycopgError as error:
            raise TenantUpgradeFailed(reason_code=REGISTRY_WRITE_FAILED) from _sanitize(error)


async def _assume_provisioner(connection: AsyncConnection) -> None:
    # The provisioner's contract (provisioner._assume_provisioner), failing as an upgrade.
    try:
        await require_explicit_transactions(connection)
    except ConnectionModeRejected as error:
        raise TenantUpgradeFailed(reason_code=error.reason_code) from None
    await connection.execute("SET search_path = pg_catalog")
    await connection.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(PROVISIONER_ROLE)))


def _validate_request(request: UpgradeRequest) -> None:
    if not TENANT_ID_PATTERN.fullmatch(request.tenant_id):
        raise TenantUpgradeFailed(reason_code=PreconditionCode.TENANT_ID_INVALID.value)
    if not SCHEMA_KEY_PATTERN.fullmatch(request.schema_key):
        raise TenantUpgradeFailed(reason_code=PreconditionCode.SCHEMA_KEY_INVALID.value)
    if request.actor_kind not in _ACTOR_KINDS:
        raise TenantUpgradeFailed(reason_code=PreconditionCode.ACTOR_KIND_INVALID.value)
    if not request.actor_id:
        raise TenantUpgradeFailed(reason_code=PreconditionCode.ACTOR_ID_REQUIRED.value)
    if not isinstance(request.execution_id, UUID):
        raise TenantUpgradeFailed(reason_code=PreconditionCode.EXECUTION_ID_INVALID.value)
    if not request.reason_code or len(request.reason_code) > 64:
        raise TenantUpgradeFailed(reason_code=REASON_CODE_INVALID)


def _sanitize(error: PsycopgError) -> Exception:
    sqlstate = getattr(error, "sqlstate", None) or "unknown"
    return RuntimeError(f"database error, sqlstate {sqlstate}")


__all__ = [
    "TenantUpgradeFailed",
    "TenantUpgrader",
    "UpgradeOutcome",
    "UpgradeRequest",
]
