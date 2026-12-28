"""vbc (connected booking P1a) installation tests on a REAL t252 tenant. SYNTHETIC ONLY.

Case ids, what each asserts, and the expected red outcome against the unchanged skeleton:
- i01: the vbc unit installs on VB1 at t252, the four tables exist and the gateway functions are
  exactly GATEWAY_NAMES. Infrastructure CONTROL: PASSES at red (the skeleton installs).
- i02: the binding and ledger state CHECK constraints refuse another state; positive inserts
  are controls. Infrastructure CONTROL: PASSES at red.
- i03 (v1r16, replaces `test_vbc_i03_bind_is_a_skeleton`; Codex review of self-report 213efa3c,
  finding 5 / F-L2, file `codex_vbc-p1a-self-report-213efa3c-review.md`): `m05_vbc_bind` with an
  EMPTY command answers exactly the error {"outcome": "error", "sqlstate": "P0001", "message":
  "VBC_COMMAND_MALFORMED"} and every vbc table is unchanged (row-for-row). Only the returned
  error and the unchanged tables are asserted; nothing here observes whether or in what order the
  gateway reads anything, so no read-order claim is made. Red: SEMANTIC (the skeleton answers
  P0001 "VBC skeleton", not VBC_COMMAND_MALFORMED).
- i03b (v1r16, the valid-bind CONTROL for i03): a well-formed bind of a call on clinic A's line
  succeeds and creates exactly ONE binding row (BOUND, no session, the command's identifiers); the
  other vbc tables are unchanged. Red: SEMANTIC (the skeleton raises P0001 "VBC skeleton" where a
  successful bind is required).
The v1r15 i03 (bind answers the skeleton error) was a red-only scaffolding pin that could not pass
once bind had a body; it is retired, not kept as a control.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, Final

import m02_support
import pytest
import vb1_support as v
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

    assert VBC_TARGET == w.VBC_TARGET == 252
    # H7 (declared amendment): the install's own target - 252, or 254 under VBC_TEST_TARGET=254
    assert h.recorded_version(install) == install.runtime_target in (252, w.VBC_OPS_TARGET)
    present = {r[0] for r in w.q(install, "SELECT tablename FROM pg_tables WHERE schemaname = %s",
                                 (install.schema,))}
    assert set(TABLES) <= present, present
    funcs = {r[0] for r in w.q(install, "SELECT p.proname FROM pg_proc p JOIN pg_namespace n"
                                " ON n.oid = p.pronamespace WHERE n.nspname = %s"
                                " AND p.proname LIKE 'm05\\_vbc\\_%%'", (install.schema,))}
    assert funcs == set(install.gateway_names()) >= set(GATEWAY_NAMES), funcs   # H7 amendment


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


def _vbc_tables(inst: Any) -> dict[str, list[str]]:
    """Every row of every vbc table, as sorted JSON text (the unchanged-state oracle)."""
    return {table: [r[0] for r in w.q(inst, "SELECT to_jsonb(t)::text FROM {schema}." + table
                                      + " t ORDER BY 1")]
            for table in TABLES}


#: the exact error a bind with an empty command answers (Codex 213efa3c finding 5)
MALFORMED_ERROR: Final = {"outcome": "error", "sqlstate": "P0001",
                          "message": "VBC_COMMAND_MALFORMED"}


def test_vbc_i03_bind_with_an_empty_command_is_refused_malformed(
        install: w.VbcInstall) -> None:
    """i03 (v1r16; Codex 213efa3c finding 5). SEMANTIC at red: the skeleton answers P0001
    "VBC skeleton". Asserts the returned error and unchanged tables only (no read-order claim)."""
    before = _vbc_tables(install)
    out = w.gw(install, "bind", {})
    assert out == MALFORMED_ERROR, out
    assert not w.is_skeleton(out), out
    assert _vbc_tables(install) == before


def test_vbc_i03b_valid_bind_control_creates_exactly_one_binding(install: w.VbcInstall) -> None:
    """i03b, the valid-bind CONTROL for i03 (v1r16). SEMANTIC at red: the skeleton raises P0001
    "VBC skeleton" where a successful bind is required."""
    before = _vbc_tables(install)
    assert before["m05_vbc_calls"] == []
    command = {"provider": "vapi", "org_id": ORG, "call_id": CALL, "clinic_id": v.CLINIC_A,
               "now": NOW, "assistant_id": ASSISTANT, "phone_number_id": None,
               "line_id": "LINE-A1"}
    out = w.gw(install, "bind", command)
    assert out["outcome"] == "success", out
    rows = w.q(install, "SELECT provider, org_id, call_id, assistant_id, phone_number_id, line_id,"
               " clinic_id, state, session_id FROM {schema}.m05_vbc_calls")
    assert rows == [("vapi", ORG, CALL, ASSISTANT, None, "LINE-A1", v.CLINIC_A, "BOUND",
                     None)], rows
    after = _vbc_tables(install)
    assert {t: r for t, r in after.items() if t != "m05_vbc_calls"} == {
        t: r for t, r in before.items() if t != "m05_vbc_calls"}
