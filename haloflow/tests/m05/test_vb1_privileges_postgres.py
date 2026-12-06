"""VB1 privileges and storage invariants on a REAL t238 tenant.

Governing: v1r5 3.3 / T30a-e / T61; v1r6 A1, A5.2 (pg_temp last; shadow objects), A5.3 (T61
and T61b are CP0 positive controls), A4 T67 (CP0 positive control); Codex v1r6 correction 5
(public shadow objects by privileged setup; no extra runtime grant). Structure correction C1:
each gateway is a typed unit, so the ACL rows also check what the platform guarantees.

CP0 classification (v1r5 9.4): every row here is (d) a positive control EXCEPT
`test_vb1_t30e_shadow_objects_have_no_effect`, which is skeleton-blocked (it needs a gateway
that succeeds) and has a live control (`..._shadow_control`).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import m02_support
import psycopg
import pytest
import sa_support as sa
import vb1_support as v
from psycopg import sql

from haloflow.m05.vb_units import GATEWAY_NAMES, TABLES, VB1_TARGET

pytestmark = pytest.mark.postgres

GATEWAYS = tuple(name for name, _tx in GATEWAY_NAMES)
HELPERS = (("vb_response_immutable", ""),)
EXPECTED_CONFIG = "search_path=pg_catalog, {schema}, pg_temp"


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[v.VB1Install]:
    yield from v.t238_install(request, m02_ids, m05_reset)


def _vb1_functions(inst: Any) -> list[tuple[str, str, str | None, bool, list[str] | None]]:
    rows = v.q(inst, "SELECT p.proname, pg_get_function_identity_arguments(p.oid), p.proacl::text,"
               " p.prosecdef, p.proconfig FROM pg_proc p JOIN pg_namespace n"
               " ON n.oid = p.pronamespace WHERE n.nspname = %s"
               " AND (p.proname LIKE 'm05\\_vb\\_%%' OR p.proname LIKE 'vb\\_%%')"
               " ORDER BY 1", (inst.schema,))
    return [(str(r[0]), str(r[1]), r[2], bool(r[3]), r[4]) for r in rows]


# --- composition ----------------------------------------------------------------------------------


def test_vb1_c01_flag_defaults_off_requires_hx1_and_targets_238() -> None:
    import d3c3_support as z

    from haloflow.synthetic.composition import build_synthetic_catalog, build_synthetic_registry

    assert int(build_synthetic_registry(**z._flags(), include_d3c3=True,  # noqa: SLF001
                                        include_hx1=True).target_version) == 219
    with pytest.raises(ValueError, match="composes on HX1"):
        build_synthetic_registry(**z._flags(), include_d3c3=True,  # noqa: SLF001
                                 include_vb1=True)
    with pytest.raises(ValueError, match="composes on D3c-3"):
        build_synthetic_catalog(**z._flags(), include_vb1=True)  # noqa: SLF001
    assert int(v.vb1_registry().target_version) == VB1_TARGET == 238
    assert v.vb1_catalog() is not None  # the VB1 statement keys compose into the catalogue


def test_vb1_c02_install_is_a_real_t238_tenant(install: v.VB1Install) -> None:
    import hx1_support as h

    assert h.recorded_version(install) == VB1_TARGET
    present = {r[0] for r in v.q(install, "SELECT tablename FROM pg_tables WHERE schemaname = %s",
                                 (install.schema,))}
    assert set(TABLES) <= present
    assert {f[0] for f in _vb1_functions(install)} >= set(GATEWAYS)


# --- T30a-d: ACL --------------------------------------------------------------------------------


def test_vb1_t30a_no_public_or_null_acl_on_any_vb1_function(install: v.VB1Install) -> None:
    funcs = _vb1_functions(install)
    assert {f[0] for f in funcs} == set(GATEWAYS) | {h for h, _a in HELPERS}, funcs
    for name, args, acl, _secdef, _cfg in funcs:
        assert acl is not None, f"{name}({args}) has a NULL proacl"
        assert not any(entry.startswith("=") for entry in acl.strip("{}").split(",")), \
            f"{name}({args}) is PUBLIC-executable: {acl}"
    fresh = f"vb1_fresh_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(install.ids.admin, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(fresh)))
        try:
            rows = conn.execute(
                "SELECT p.proname, has_function_privilege(%s, p.oid, 'EXECUTE') FROM pg_proc p"
                " JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = %s"
                " AND (p.proname LIKE 'm05\\_vb\\_%%' OR p.proname LIKE 'vb\\_%%')",
                (fresh, install.schema)).fetchall()
            assert len(rows) == len(funcs)
            for name, allowed in rows:
                assert allowed is False, f"fresh role can execute {name}"
        finally:
            conn.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(fresh)))


def test_vb1_t30b_unauthorized_roles_are_denied_before_the_body(install: v.VB1Install) -> None:
    checked = 0
    for role in ("haloflow_support", "haloflow_provisioner"):
        if not v.q(install, "SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)):
            continue
        checked += 1
        for name in GATEWAYS:
            out = v.as_role(install, role,
                            f"SELECT {{schema}}.{name}('{{}}'::jsonb)")
            assert (out["outcome"], out.get("sqlstate")) == ("error", "42501"), (role, name, out)
            assert out["message"] == f"permission denied for function {name}", out
    assert checked >= 1


def test_vb1_t30c_runtime_reaches_every_gateway_body(install: v.VB1Install) -> None:
    """Positive control: the runtime role is NOT denied (42501); at CP0 the body itself
    answers (P0001 'VB1 skeleton'), which proves the call reached the body."""
    for name in GATEWAYS:
        out = v.gw(install, name.removeprefix("m05_vb_"), {}, rollback=True)
        assert out.get("sqlstate") != "42501", (name, out)
        assert out["outcome"] == "success" or out.get("sqlstate") in ("P0001", "22023"), \
            (name, out)


def test_vb1_t30d_runtime_has_no_direct_table_access(install: v.VB1Install) -> None:
    for table in TABLES:
        for stmt in (f"SELECT 1 FROM {{schema}}.{table} LIMIT 1",
                     f"INSERT INTO {{schema}}.{table} DEFAULT VALUES",
                     f"DELETE FROM {{schema}}.{table} WHERE false"):
            out = v.as_role(install, sa.RUNTIME, stmt)
            assert (out["outcome"], out.get("sqlstate")) == ("error", "42501"), (table, out)
        rows = v.q(install, "SELECT has_table_privilege('haloflow_runtime', %s, p) FROM"
                   " unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE']) AS p",
                   (f"{install.schema}.{table}",))
        assert not any(r[0] for r in rows), table


# --- T30e: SECURITY DEFINER, pinned search_path with pg_temp last, shadow objects -------------


def test_vb1_t30e_definer_and_exact_search_path(install: v.VB1Install) -> None:
    want = EXPECTED_CONFIG.replace("{schema}", install.schema)
    for name, _args, _acl, secdef, cfg in _vb1_functions(install):
        assert cfg is not None and want in cfg, f"{name}: proconfig {cfg}"
        if name in GATEWAYS:
            assert secdef, f"{name} is not SECURITY DEFINER"
        else:
            assert not secdef, f"helper {name} must be SECURITY INVOKER"


_SHADOWED = ("m05_vb_call_sessions", "m05_vb_operations", "m05_vb_offers",
             "m05_vb_late_observations", "m05_vb_lines", "m05_vb_integrations",
             "m05_vb_clinic_bindings")


def _open_command() -> dict[str, Any]:
    return {"auth": {"token_sha256": v.sha(v.TOKENS["CRED-A"]), "line_id": "LINE-A1"},
            "provider_call_id": f"call-{uuid.uuid4().hex[:12]}", "now": "2027-03-15T13:00:00Z"}


def _shadow_setup(inst: Any) -> None:
    """Privileged setup (v1r6 correction 5): `public` objects with the tenant table names."""
    with psycopg.connect(inst.ids.admin, autocommit=True) as conn:
        for t in _SHADOWED:
            conn.execute(sql.SQL("CREATE TABLE IF NOT EXISTS public.{} (shadow text)").format(
                sql.Identifier(t)))
            conn.execute(sql.SQL("GRANT ALL ON public.{} TO haloflow_runtime").format(
                sql.Identifier(t)))


def _shadow_teardown(inst: Any) -> None:
    with psycopg.connect(inst.ids.admin, autocommit=True) as conn:
        for t in _SHADOWED:
            conn.execute(sql.SQL("DROP TABLE IF EXISTS public.{}").format(sql.Identifier(t)))


def _call_with_temp_shadows(inst: Any, name: str, command: dict[str, Any]) -> dict[str, Any]:
    """In ONE runtime session: temp tables named like the tenant tables, then the gateway."""
    import json

    with psycopg.connect(inst.ids.logins[sa.RUNTIME], autocommit=True) as conn:
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(sa.RUNTIME)))
        conn.execute(sql.SQL("SET search_path = pg_temp, public, {}").format(
            sql.Identifier(inst.schema)))
        temp_ok: bool | str = True
        for t in _SHADOWED:
            try:
                conn.execute(sql.SQL("CREATE TEMP TABLE {} (shadow text)").format(
                    sql.Identifier(t)))
                conn.execute(sql.SQL("INSERT INTO pg_temp.{} VALUES ('temp')").format(
                    sql.Identifier(t)))
            except psycopg.Error as error:
                temp_ok = str(error.sqlstate)  # recorded; 42501 = no TEMP privilege
                break
        try:
            with conn.transaction():
                conn.execute("SELECT set_config('app.tenant_id', %s, true)", (inst.tenant_id,))
                row = conn.execute(sql.SQL("SELECT {}.{}(%s::jsonb)").format(
                    sql.Identifier(inst.schema), sql.Identifier(name)),
                    (json.dumps(command),)).fetchone()
            return {"outcome": "success", "value": row[0] if row else None, "temp": temp_ok}
        except psycopg.Error as error:
            return {"outcome": "error", "sqlstate": error.sqlstate,
                    "message": error.diag.message_primary, "temp": temp_ok}


def _check_shadow_result(out: dict[str, Any], shadow_rows: list[Any]) -> None:
    assert out["outcome"] == "success", f"gateway did not succeed under shadows: {out}"
    assert isinstance(out["value"], dict) and out["value"].get("session_id"), out
    assert shadow_rows == [], f"shadow objects were written: {shadow_rows}"


def test_vb1_t30e_shadow_objects_have_no_effect(install: v.VB1Install) -> None:
    """Skeleton-blocked at CP0 (needs `m05_vb_session_open` to succeed). Deciding assertion:
    `_check_shadow_result` - the gateway succeeds, creates the tenant session row, and the
    `public` and temp shadow objects stay untouched."""
    _shadow_setup(install)
    try:
        cmd = _open_command()
        out = _call_with_temp_shadows(install, "m05_vb_session_open", cmd)
        shadow_rows = [r for t in _SHADOWED
                       for r in v.q(install, f"SELECT shadow FROM public.{t}")]
        _check_shadow_result(out, shadow_rows)
        rows = v.q(install, "SELECT clinic_id, status FROM {schema}.m05_vb_call_sessions"
                   " WHERE provider_call_id = %s", (cmd["provider_call_id"],))
        assert rows == [(v.CLINIC_A, "OPEN")], rows
    finally:
        _shadow_teardown(install)


def test_vb1_t30e_shadow_control(install: v.VB1Install) -> None:
    """Live control: the shadows ARE effective for unqualified names in the runtime session
    (so a non-qualified gateway body would hit them), and the checker rejects both a failing
    gateway and a written shadow."""
    _shadow_setup(install)
    try:
        # temp-schema shadows: the runtime role cannot create temporary objects at all in this
        # deployment (no TEMP privilege; none is granted for this test, per correction 5), so a
        # pg_temp shadow is impossible for the caller; recorded as an environment fact
        probe = _call_with_temp_shadows(install, "m05_vb_session_open", _open_command())
        assert probe["temp"] in (True, "42501"), probe
        with psycopg.connect(install.ids.logins[sa.RUNTIME], autocommit=True) as conn:
            conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(sa.RUNTIME)))
            conn.execute(sql.SQL("SET search_path = public, {}").format(
                sql.Identifier(install.schema)))
            (row,) = conn.execute("SELECT count(*) FROM m05_vb_call_sessions").fetchall()
            assert row[0] == 0  # resolved to public.m05_vb_call_sessions (runtime may read it)
    finally:
        _shadow_teardown(install)
    with pytest.raises(AssertionError, match="did not succeed"):
        _check_shadow_result({"outcome": "error", "sqlstate": "P0001"}, [])
    with pytest.raises(AssertionError, match="shadow objects were written"):
        _check_shadow_result({"outcome": "success", "value": {"session_id": "x"}}, [("w",)])


# --- storage fixtures (owner-role DML; privileged setup only) ----------------------------------

_NOW = "2027-03-15T13:00:00Z"


def _session(inst: Any, status: str = "VERIFIED", clinic: str = v.CLINIC_A,
             line: str = "LINE-A1") -> str:
    sid = str(uuid.uuid4())
    out = v.as_role(inst, v.OWNER,
                    "INSERT INTO {schema}.m05_vb_call_sessions (session_id, clinic_id,"
                    " provider_call_id, line_id, status, patient_ref, opened_at,"
                    " last_activity_at) VALUES (%s, %s, %s, %s, %s, 'P1', %s, %s)",
                    (sid, clinic, f"call-{sid[:8]}", line, status, _NOW, _NOW))
    assert out["outcome"] == "success", out
    return sid


def _op(inst: Any, sid: str, state: str = "INTENT", response: str | None = None) -> str:
    offer, op = str(uuid.uuid4()), str(uuid.uuid4())
    out = v.as_role(inst, v.OWNER,
                    "INSERT INTO {schema}.m05_vb_offers (offer_id, clinic_id, session_id,"
                    " handle_sha256, patient_ref, visit_type_id, provider_id, department_id,"
                    " location_id, slot_ref, start_utc, end_utc, time_zone, expires_at,"
                    " created_at) VALUES (%s, %s, %s, %s, 'P1', 'VT-1', 'PR-1', 'D-NY', 'L-1',"
                    " 'SLOT-NY-0001', '2027-03-15T14:30:00Z', '2027-03-15T15:00:00Z',"
                    " 'America/New_York', '2027-03-15T13:10:00Z', %s)",
                    (offer, v.CLINIC_A, sid, v.sha(offer), _NOW))
    assert out["outcome"] == "success", out
    terminal = state in ("VERIFIED", "FAILED", "UNRESOLVED")
    out = v.as_role(inst, v.OWNER,
                    "INSERT INTO {schema}.m05_vb_operations (op_id, clinic_id, session_id,"
                    " client_op_id, offer_id, state, origin_worker, canonical, digest, op_ref,"
                    " appointment_ref, response_json, terminal_at, created_at) VALUES"
                    " (%s, %s, %s, %s, %s, %s, 'w1', '[]', %s, %s, %s, %s, %s, %s)",
                    (op, v.CLINIC_A, sid, f"c-{op[:8]}", offer, state, v.sha(op),
                     uuid.UUID(op).hex, "SLOT-NY-0001" if state in ("WRITTEN", "VERIFIED")
                     else None, response, _NOW if terminal else None, _NOW))
    assert out["outcome"] == "success", out
    return op


def _upd(inst: Any, statement: str, params: tuple[Any, ...]) -> dict[str, Any]:
    return v.as_role(inst, v.OWNER, statement, params)


# --- T61 / T61b: I7 and the pointer relationship (CP0 positive controls) -----------------------


def test_vb1_t61_i7_check_constraint(install: v.VB1Install) -> None:
    sid = _session(install, "VERIFIED")
    op = _op(install, sid)
    bad_booking = _upd(install, "UPDATE {schema}.m05_vb_call_sessions SET status = 'BOOKING'"
                       " WHERE session_id = %s", (sid,))
    assert (bad_booking["outcome"], bad_booking.get("sqlstate")) == ("error", "23514"), bad_booking
    ok = _upd(install, "UPDATE {schema}.m05_vb_call_sessions SET status = 'BOOKING',"
              " active_op_id = %s, last_op_id = %s WHERE session_id = %s", (op, op, sid))
    assert ok["outcome"] == "success", ok  # control: the consistent pair is accepted
    terminal_with_pointer = _upd(
        install, "UPDATE {schema}.m05_vb_call_sessions SET status = 'PENDING_STAFF',"
        " outcome_mode = 'SIMULATED', finalized_at = %s WHERE session_id = %s", (_NOW, sid))
    assert (terminal_with_pointer["outcome"], terminal_with_pointer.get("sqlstate")) == (
        "error", "23514"), terminal_with_pointer
    verified_with_pointer = _upd(install, "UPDATE {schema}.m05_vb_call_sessions SET status ="
                                 " 'VERIFIED' WHERE session_id = %s", (sid,))
    assert verified_with_pointer.get("sqlstate") == "23514", verified_with_pointer


def test_vb1_t61b_pointer_names_an_operation_of_the_same_session(
        install: v.VB1Install) -> None:
    s1, s2 = _session(install), _session(install)
    op2 = _op(install, s2)
    cross = _upd(install, "UPDATE {schema}.m05_vb_call_sessions SET status = 'BOOKING',"
                 " active_op_id = %s WHERE session_id = %s", (op2, s1))
    assert (cross["outcome"], cross.get("sqlstate")) == ("error", "23503"), cross
    cross_last = _upd(install, "UPDATE {schema}.m05_vb_call_sessions SET last_op_id = %s"
                      " WHERE session_id = %s", (op2, s1))
    assert cross_last.get("sqlstate") == "23503", cross_last
    own = _upd(install, "UPDATE {schema}.m05_vb_call_sessions SET last_op_id = %s"
               " WHERE session_id = %s", (op2, s2))
    assert own["outcome"] == "success", own  # control


# --- T67: response storage (CP0 positive control) ------------------------------------------------

_RESP = '{"v":"vb1-r1","kind":"OP_CONFLICT"}'


def test_vb1_t67_response_state_check(install: v.VB1Install) -> None:
    sid = _session(install)
    op = _op(install, sid)
    no_resp = _upd(install, "UPDATE {schema}.m05_vb_operations SET state = 'FAILED',"
                   " terminal_at = %s WHERE op_id = %s", (_NOW, op))
    assert (no_resp["outcome"], no_resp.get("sqlstate")) == ("error", "23514"), no_resp
    resp_non_terminal = _upd(install, "UPDATE {schema}.m05_vb_operations SET response_json = %s"
                             " WHERE op_id = %s", (_RESP, op))
    assert resp_non_terminal.get("sqlstate") == "23514", resp_non_terminal
    ok = _upd(install, "UPDATE {schema}.m05_vb_operations SET state = 'FAILED',"
              " response_json = %s, terminal_at = %s WHERE op_id = %s", (_RESP, _NOW, op))
    assert ok["outcome"] == "success", ok  # control: the atomic terminal transition


@pytest.mark.parametrize("change", [
    "response_json = '{\"v\":\"vb1-r1\",\"kind\":\"OP_REJECTED\"}'",
    "response_json = NULL, state = 'INTENT', terminal_at = NULL",
    "terminal_at = '2027-03-15T13:05:00Z'",
    "terminal_at = NULL",
    "state = 'UNRESOLVED'",
])
def test_vb1_t67_write_once_trigger(install: v.VB1Install, change: str) -> None:
    sid = _session(install)
    op = _op(install, sid, "FAILED", _RESP)
    out = _upd(install, f"UPDATE {{schema}}.m05_vb_operations SET {change} WHERE op_id = %s",
               (op,))
    assert (out["outcome"], out.get("sqlstate"), out.get("message")) == (
        "error", "P0001", "VB_RESPONSE_IMMUTABLE"), out
    same = _upd(install, "UPDATE {schema}.m05_vb_operations SET lease_owner = 'w2'"
                " WHERE op_id = %s", (op,))
    assert same["outcome"] == "success", same  # control: other columns may still change
    (row,) = v.q(install, "SELECT response_json, state FROM {schema}.m05_vb_operations"
                 " WHERE op_id = %s", (op,))
    assert row == (_RESP, "FAILED")
