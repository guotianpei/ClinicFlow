"""vbc (connected booking P1a) infrastructure smoke test on a REAL t252 tenant.

Scaffolding only (not a semantic red test): the vbc unit installs on VB1, the four tables exist
with their state CHECK constraints, and a skeleton gateway raises P0001 'VBC skeleton'.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import m02_support
import pytest
import vbc_support as w

from haloflow.m05.vbc_contract import BINDING_STATES, LEDGER_STATES
from haloflow.m05.vbc_units import GATEWAY_NAMES, TABLES, VBC_TARGET

pytestmark = pytest.mark.postgres

ORG = "00000000-0000-4000-8000-0000000d0001"
CALL = "00000000-0000-4000-8000-0000000d0002"
ASSISTANT = "00000000-0000-4000-8000-0000000d0003"
NOW = "2027-03-15T13:00:00Z"


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[w.VbcInstall]:
    yield from w.t_vbc_install(request, m02_ids, m05_reset)


def _insert_call(inst: Any, state: str) -> dict[str, Any]:
    end_kind = None if state == "BOUND" else "disconnect"
    result = "SESSION_ENDED" if state == "ENDED" else None
    return w.as_role(inst, w.OWNER,
                     "INSERT INTO {schema}.m05_vbc_calls (provider, org_id, call_id,"
                     " assistant_id, line_id, clinic_id, state, end_kind, end_result_kind,"
                     " created_at, last_event_at, updated_at)"
                     " VALUES ('vapi', %s, %s, %s, 'LINE-A1', %s, %s, %s, %s, %s, %s, %s)",
                     (ORG, CALL, ASSISTANT, "syn-clinic-a", state, end_kind, result,
                      NOW, NOW, NOW))


def _insert_tool_call(inst: Any, state: str) -> dict[str, Any]:
    return w.as_role(inst, w.OWNER,
                     "INSERT INTO {schema}.m05_vbc_tool_calls (provider, org_id, call_id,"
                     " tool_call_id, clinic_id, digest, tool_name, state, claim_token,"
                     " created_at, updated_at)"
                     " VALUES ('vapi', %s, %s, 'tc-1', 'syn-clinic-a', %s, 'lookup', %s,"
                     " gen_random_uuid(), %s, %s)",
                     (ORG, CALL, "0" * 64, state, NOW, NOW))


def test_vbc_i01_install_is_a_real_t252_tenant_with_the_four_tables(
        install: w.VbcInstall) -> None:
    import hx1_support as h

    assert h.recorded_version(install) == VBC_TARGET == w.VBC_TARGET == 252
    present = {r[0] for r in w.q(install, "SELECT tablename FROM pg_tables WHERE schemaname = %s",
                                 (install.schema,))}
    assert set(TABLES) <= present, present
    funcs = {r[0] for r in w.q(install, "SELECT p.proname FROM pg_proc p JOIN pg_namespace n"
                                " ON n.oid = p.pronamespace WHERE n.nspname = %s"
                                " AND p.proname LIKE 'm05\\_vbc\\_%%'", (install.schema,))}
    assert funcs == set(GATEWAY_NAMES), funcs


def test_vbc_i02_state_check_constraints_refuse_other_states(install: w.VbcInstall) -> None:
    assert BINDING_STATES == ("BOUND", "ENDING", "ENDED")
    assert LEDGER_STATES == ("CLAIMED", "DONE", "RECOVERY_PENDING", "RECOVERED")
    refused = _insert_call(install, "REPORTED")
    assert refused["outcome"] == "error" and refused["sqlstate"] == "23514", refused
    ok = _insert_call(install, "BOUND")                     # positive control
    assert ok["outcome"] == "success", ok
    refused = _insert_tool_call(install, "REPORTED")
    assert refused["outcome"] == "error" and refused["sqlstate"] == "23514", refused
    ok = _insert_tool_call(install, "CLAIMED")              # positive control
    assert ok["outcome"] == "success", ok
    assert w.q(install, "SELECT state FROM {schema}.m05_vbc_calls") == [("BOUND",)]
    assert w.q(install, "SELECT state FROM {schema}.m05_vbc_tool_calls") == [("CLAIMED",)]


def test_vbc_i03_bind_is_a_skeleton(install: w.VbcInstall) -> None:
    out = w.gw(install, "bind", {})
    assert w.is_skeleton(out), out
    assert out == {"outcome": "error", "sqlstate": "P0001", "message": "VBC skeleton"}
