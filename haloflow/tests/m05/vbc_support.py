"""vbc (connected booking P1a) test support: a REAL t252 tenant (VB1 t238 plus the vbc unit),
seeded with the VB1 synthetic fixtures, and vbc gateway calls as the runtime role.

SYNTHETIC ONLY: every identifier below is invented.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any, Final

import d3c3_support as z
import hx1_support as h
import m02_support
import psycopg
import sa_support as sa
import vb1_support as v
from psycopg import sql

from haloflow.m05.vbc_contract import VBC_SKELETON

VBC_TARGET: Final = 252
SKELETON: Final = VBC_SKELETON


def vbc_registry() -> Any:
    from haloflow.synthetic.composition import build_synthetic_registry

    return build_synthetic_registry(**z._flags(), include_d3c3=True,  # noqa: SLF001
                                    include_hx1=True, include_vb1=True, include_vbc=True)


def vbc_catalog() -> Any:
    from haloflow.synthetic.composition import build_synthetic_catalog

    return build_synthetic_catalog(**z._flags(), include_d3c3=True,  # noqa: SLF001
                                   include_vb1=True, include_vbc=True)


class VbcInstall(v.VB1Install):
    """A synthetic tenant PROVISIONED at the vbc target (t252), seeded with the VB1 fixtures."""

    @property
    def runtime_target(self) -> int:
        return int(vbc_registry().target_version)

    def runtime_registry(self) -> Any:
        return vbc_registry()

    def runtime_catalog(self) -> Any:
        return vbc_catalog()

    def require(self) -> None:
        if not self._attempted:
            self._attempted = True
            try:
                import d3c_support as c
                import el2_support as e2
                import sh2_support as sh2
                import si_support as si
                from staff_support import staff_manifest

                from haloflow.m05.av_emr_units import D3C3_TEST_PROFILE_SQL
                from haloflow.m05.av_extract_units import D3C2_TEST_PROFILE_SQL
                from haloflow.m05.av_staff_units import D3C_TEST_PROFILE_SQL

                registry = vbc_registry()
                assert int(registry.target_version) == VBC_TARGET, registry.target_version
                m02_support.provision_sync(self.ids, registry, self.tenant,
                                           supported=frozenset({VBC_TARGET}),
                                           manifest=staff_manifest())
                sa.admin(self, sa.SA_TEST_PROFILE_SQL.format(schema=self.schema))
                sa.admin(self, si.si_test_profile_sql().format(schema=self.schema))
                c.apply_e_chain_profiles(self)
                sa.admin(self, D3C_TEST_PROFILE_SQL.format(schema=self.schema))
                sa.admin(self, D3C2_TEST_PROFILE_SQL.format(schema=self.schema))
                sa.admin(self, D3C3_TEST_PROFILE_SQL.format(schema=self.schema))
                sh2.settings_raw(self, clinic_display_name=sh2.CLINIC, clinic_tz=e2.NY)
                sa.admin(self, v.seed_sql(self.profile).replace("{schema}", self.schema))
            except Exception as error:  # noqa: BLE001 - reported in each row's body
                self._error = error
        if self._error is not None:
            code = getattr(self._error, "reason_code", None)
            raise AssertionError(
                f"vbc test installation failed: {type(self._error).__name__}"
                + (f" ({code})" if code else "")) from self._error


def t_vbc_install(request: Any, ids: m02_support.Identities,
                  reset: Callable[[tuple[str, str]], None], label: str = "",
                  profile: str = "athena-sim") -> Iterator[VbcInstall]:
    tenant = m02_support.tenant_for(f"{request.module.__name__}:{label}:{request.node.name}")
    reset(tenant)
    try:
        inst = VbcInstall(ids, tenant)
        inst.profile = profile
        inst.require()
        assert h.recorded_version(inst) == VBC_TARGET, h.recorded_version(inst)
        yield inst
    finally:
        reset(tenant)


def gw(inst: Any, name: str, command: dict[str, Any], *, rollback: bool = False) -> dict[str, Any]:
    """One call of `m05_vbc_<name>(jsonb)` as the runtime role (committed unless `rollback`).
    Returns {"outcome": "success", "value": <jsonb>} or {"outcome": "error", sqlstate, message}."""
    statement = sql.SQL("SELECT {}.{}(%s::jsonb)").format(
        sql.Identifier(inst.schema), sql.Identifier(f"m05_vbc_{name}"))
    with psycopg.connect(inst.ids.logins[sa.RUNTIME], autocommit=True) as conn:
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(sa.RUNTIME)))
        try:
            with conn.transaction(force_rollback=rollback):
                conn.execute("SELECT set_config('app.tenant_id', %s, true)", (inst.tenant_id,))
                row = conn.execute(statement, (json.dumps(command),)).fetchone()
            return {"outcome": "success", "value": None if row is None else row[0]}
        except psycopg.Error as error:
            return {"outcome": "error", "sqlstate": error.sqlstate,
                    "message": error.diag.message_primary}


def is_skeleton(outcome: dict[str, Any]) -> bool:
    return (outcome.get("outcome") == "error" and outcome.get("sqlstate") == "P0001"
            and outcome.get("message") == SKELETON)


# the VB1 database helpers apply unchanged to a vbc tenant
as_role = v.as_role
q = v.q
OWNER: Final = v.OWNER
