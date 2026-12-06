"""VB1 privileges and storage invariants on a REAL t238 tenant.

Governing: v1r5 3.3 / T30a-e / T61; v1r6 A1, A5.2 (pg_temp last; shadow objects), A5.3 (T61
and T61b are CP0 positive controls), A4 T67 (CP0 positive control); Codex v1r6 correction 5
(public shadow objects by privileged setup; no extra runtime grant). Structure correction C1:
each gateway is a typed unit, so the ACL rows also check what the platform guarantees.

CP0 classification (v1r5 9.4): every row here is (d) a positive control EXCEPT the 18
`test_vb1_t30e_shadow_objects_have_no_effect[...]` rows (Codex CP0 F6), which are
skeleton-blocked (their unshadowed control must succeed); their deciding assertion
`_assert_shadow_equivalent` is shown live by `..._harness_catches_an_unsafe_function` (real
harness, unsafe vs safe probe) and `..._checker_rejects_failed_control_and_written_markers`.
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
HELPERS = (("vb_item_fault", "p_gateway text, p_attempt integer"),
           ("vb_response_immutable", ""))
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


# --- T30e: SECURITY DEFINER, pinned search_path with pg_temp last, shadow objects (F6) ---------


def test_vb1_t30e_definer_and_exact_search_path(install: v.VB1Install) -> None:
    want = EXPECTED_CONFIG.replace("{schema}", install.schema)
    for name, _args, _acl, secdef, cfg in _vb1_functions(install):
        assert cfg is not None and want in cfg, f"{name}: proconfig {cfg}"
        if name in GATEWAYS:
            assert secdef, f"{name} is not SECURITY DEFINER"
        else:
            assert not secdef, f"helper {name} must be SECURITY INVOKER"


def test_vb1_t30e_ownership_inventory(install: v.VB1Install) -> None:
    """Codex CP0 F6: every gateway is owned by the M05 owner; helpers are owned by the same
    role as the VB1 tables (the migrating owner) and never by the runtime or PUBLIC."""
    rows = v.q(install, "SELECT p.proname, pg_get_userbyid(p.proowner) FROM pg_proc p"
               " JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = %s"
               " AND (p.proname LIKE 'm05\\_vb\\_%%' OR p.proname LIKE 'vb\\_%%')",
               (install.schema,))
    owners = dict(rows)
    table_owner = {r[0] for r in v.q(install, "SELECT tableowner FROM pg_tables WHERE"
                                     " schemaname = %s AND tablename LIKE 'm05\\_vb\\_%%'",
                                     (install.schema,))}
    assert len(table_owner) == 1, table_owner
    for name in GATEWAYS:
        assert owners[name] == v.OWNER, f"{name} owned by {owners[name]}"
    for helper, _a in HELPERS:
        assert owners[helper] in table_owner, f"{helper} owned by {owners[helper]}"
        assert owners[helper] not in (sa.RUNTIME, "PUBLIC")


#: every VB1 relation is shadowed (items and test hooks included)
_SHADOWED = TABLES


def _norm(value: Any) -> Any:
    """Replace generated identifiers (UUIDs, 32/64-hex) so two equivalent calls compare equal."""
    import json
    import re

    text = json.dumps(value, sort_keys=True)
    text = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "<uuid>", text)
    text = re.sub(r"\b[0-9a-f]{64}\b", "<h64>", text)
    text = re.sub(r"\b[0-9a-f]{32}\b", "<h32>", text)
    return json.loads(text)


def _public_shadows(inst: Any, create: bool) -> None:
    """Privileged setup (v1r6 correction 5): `public` relations with the tenant names, each
    with one marker row, readable and writable by PUBLIC (maximally effective shadows)."""
    with psycopg.connect(inst.ids.admin, autocommit=True) as conn:
        for t in _SHADOWED:
            ident = sql.Identifier(t)
            if create:
                conn.execute(sql.SQL("CREATE TABLE public.{} (shadow text)").format(ident))
                conn.execute(sql.SQL("INSERT INTO public.{} VALUES ('public')").format(ident))
                conn.execute(sql.SQL("GRANT ALL ON public.{} TO PUBLIC").format(ident))
            else:
                conn.execute(sql.SQL("DROP TABLE IF EXISTS public.{}").format(ident))


def _effects(conn: Any, schema: str) -> dict[str, list[Any]]:
    out = {}
    for t in _SHADOWED:
        rows = conn.execute(sql.SQL("SELECT to_jsonb(x) FROM {}.{} x").format(
            sql.Identifier(schema), sql.Identifier(t))).fetchall()
        out[t] = sorted((_norm(r[0]) for r in rows), key=str)
    return out


def _shadow_run(inst: Any, call: sql.Composable, command: dict[str, Any] | None,
                shadows: bool) -> dict[str, Any]:
    """ONE admin connection: (shadows) temp relations with every tenant name, each with a
    marker row, granted to PUBLIC - created BEFORE `SET ROLE` runtime, so no runtime TEMP
    grant is needed. Then in a force-rollback transaction: snapshot the tenant (admin), SET
    LOCAL ROLE runtime with `search_path = pg_temp, public, <tenant>` (hostile caller path),
    call, RESET ROLE, and read the tenant delta and every temp and public marker BEFORE the
    connection closes."""
    import json

    with psycopg.connect(inst.ids.admin, autocommit=True) as conn:
        if shadows:
            for t in _SHADOWED:
                ident = sql.Identifier(t)
                conn.execute(sql.SQL("CREATE TEMP TABLE {} (shadow text)").format(ident))
                conn.execute(sql.SQL("INSERT INTO pg_temp.{} VALUES ('temp')").format(ident))
                conn.execute(sql.SQL("GRANT ALL ON pg_temp.{} TO PUBLIC").format(ident))
        result: dict[str, Any] = {}
        with conn.transaction(force_rollback=True):
            before = _effects(conn, inst.schema)
            conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(sa.RUNTIME)))
            conn.execute(sql.SQL("SET LOCAL search_path = pg_temp, public, {}").format(
                sql.Identifier(inst.schema)))
            conn.execute("SELECT set_config('app.tenant_id', %s, true)", (inst.tenant_id,))
            try:
                with conn.transaction():  # savepoint: a refusal leaves the outer txn usable
                    params = (json.dumps(command),) if command is not None else ()
                    row = conn.execute(call, params).fetchone()
                result.update(outcome="success", value=_norm(row[0] if row else None))
            except psycopg.Error as error:
                result.update(outcome="error", sqlstate=error.sqlstate,
                              message=error.diag.message_primary)
            conn.execute("RESET ROLE")
            after = _effects(conn, inst.schema)
            result["delta"] = {t: [r for r in after[t] if r not in before[t]]
                               + [{"removed": r} for r in before[t] if r not in after[t]]
                               for t in _SHADOWED}
            result["temp"] = sorted(
                (t, r[0]) for t in _SHADOWED for r in conn.execute(
                    sql.SQL("SELECT shadow FROM pg_temp.{}").format(sql.Identifier(t)))
            ) if shadows else []
            result["public"] = sorted(
                (t, r[0]) for t in _SHADOWED for r in conn.execute(
                    sql.SQL("SELECT shadow FROM public.{}").format(sql.Identifier(t))))
    return result


def _assert_shadow_equivalent(shadowed: dict[str, Any], control: dict[str, Any]) -> None:
    """The deciding assertion: the unshadowed control SUCCEEDS; the shadowed call has the same
    normalised outcome, value and tenant delta; every temp and public marker is unchanged."""
    assert control["outcome"] == "success", f"unshadowed control did not succeed: {control}"
    assert any(control["delta"].values()) or control["value"] is not None
    for key in ("outcome", "value", "delta"):
        assert shadowed.get(key) == control.get(key), \
            f"shadow objects changed the {key}: {shadowed.get(key)} != {control.get(key)}"
    assert shadowed["temp"] == sorted((t, "temp") for t in _SHADOWED), \
        f"temp shadow objects were read or written: {shadowed['temp']}"
    assert shadowed["public"] == sorted((t, "public") for t in _SHADOWED), \
        f"public shadow objects were written: {shadowed['public']}"


def _gw_call(inst: Any, gateway: str) -> sql.Composable:
    return sql.SQL("SELECT {}.{}(%s::jsonb)").format(sql.Identifier(inst.schema),
                                                     sql.Identifier(gateway))


@pytest.mark.parametrize("gateway", GATEWAYS)
def test_vb1_t30e_shadow_objects_have_no_effect(install: v.VB1Install, gateway: str) -> None:
    """Skeleton-blocked at CP0 (the unshadowed control must succeed). Each of the 18 gateways,
    with its valid own-clinic world command, under temp + public shadows of every VB1
    relation, behaves exactly as the unshadowed control (`_assert_shadow_equivalent`)."""
    import vb1_world as w

    world = w.build_world(install)
    command = w.command(world, gateway, v.CLINIC_A)
    _public_shadows(install, True)
    try:
        control = _shadow_run(install, _gw_call(install, gateway), command, shadows=False)
        shadowed = _shadow_run(install, _gw_call(install, gateway), command, shadows=True)
    finally:
        _public_shadows(install, False)
    _assert_shadow_equivalent(shadowed, control)


_PROBE_SAFE = """CREATE FUNCTION public.vb1_shadow_probe_{tag}(p jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = {path} AS $f$
DECLARE n integer;
BEGIN
    SELECT count(*) INTO n FROM {ref};
    RETURN jsonb_build_object('sessions', n);
END; $f$;
GRANT EXECUTE ON FUNCTION public.vb1_shadow_probe_{tag}(jsonb) TO PUBLIC;"""


def test_vb1_t30e_shadow_harness_catches_an_unsafe_function(install: v.VB1Install) -> None:
    """(c) live control for `_assert_shadow_equivalent` under the real harness: a probe whose
    pinned path puts pg_temp FIRST and names the table unqualified reads the temp shadow and
    is CAUGHT; its safe twin (tenant schema qualified, pg_temp last) passes."""
    import vb1_world as w

    w.build_world(install)
    s = install.schema
    probes = {
        "safe": _PROBE_SAFE.format(tag="safe", path=f"pg_catalog, {s}, pg_temp",
                                   ref=f"{s}.m05_vb_call_sessions"),
        "unsafe": _PROBE_SAFE.format(tag="unsafe", path=f"pg_temp, {s}, pg_catalog",
                                     ref="m05_vb_call_sessions"),
    }
    with psycopg.connect(install.ids.admin, autocommit=True) as conn:
        for text in probes.values():
            conn.execute(text.encode("utf-8"))
    _public_shadows(install, True)
    try:
        def call(tag: str) -> sql.Composable:
            return sql.SQL("SELECT public.{}(%s::jsonb)").format(
                sql.Identifier(f"vb1_shadow_probe_{tag}"))

        safe = (_shadow_run(install, call("safe"), {}, True),
                _shadow_run(install, call("safe"), {}, False))
        unsafe = (_shadow_run(install, call("unsafe"), {}, True),
                  _shadow_run(install, call("unsafe"), {}, False))
    finally:
        _public_shadows(install, False)
        with psycopg.connect(install.ids.admin, autocommit=True) as conn:
            for tag in probes:
                conn.execute(sql.SQL("DROP FUNCTION IF EXISTS public.{}(jsonb)").format(
                    sql.Identifier(f"vb1_shadow_probe_{tag}")))
    _assert_shadow_equivalent(*safe)
    assert safe[1]["value"] == {"sessions": 16}  # the 16 world sessions
    with pytest.raises(AssertionError, match="shadow objects changed the value"):
        _assert_shadow_equivalent(*unsafe)
    assert unsafe[0]["value"] == {"sessions": 1}  # it counted the temp marker row


def test_vb1_t30e_shadow_checker_rejects_failed_control_and_written_markers() -> None:
    ok = {"outcome": "success", "value": {"k": 1}, "delta": {"t": []},
          "temp": sorted((t, "temp") for t in _SHADOWED),
          "public": sorted((t, "public") for t in _SHADOWED)}
    _assert_shadow_equivalent(ok, ok)
    with pytest.raises(AssertionError, match="control did not succeed"):
        _assert_shadow_equivalent(ok, {**ok, "outcome": "error"})
    with pytest.raises(AssertionError, match="temp shadow objects"):
        _assert_shadow_equivalent({**ok, "temp": [("m05_vb_items", "temp")]}, ok)
    with pytest.raises(AssertionError, match="public shadow objects"):
        _assert_shadow_equivalent({**ok, "public": [*ok["public"], ("x", "y")]}, ok)


# --- T30e static: every VB1 reference in a VB1 body is schema-qualified (F6) ------------------

_REF = r"(?<![\w.\"])(?:m05_vb_\w+|vb_(?:item_fault|response_immutable)\b)"


def _unqualified_refs(src: str) -> list[str]:
    import re

    return sorted(set(re.findall(_REF, src)))


def test_vb1_t30e_bodies_qualify_every_vb1_reference(install: v.VB1Install) -> None:
    rows = v.q(install, "SELECT p.proname, p.prosrc FROM pg_proc p JOIN pg_namespace n"
               " ON n.oid = p.pronamespace WHERE n.nspname = %s"
               " AND (p.proname LIKE 'm05\\_vb\\_%%' OR p.proname LIKE 'vb\\_%%')",
               (install.schema,))
    assert len(rows) == len(GATEWAYS) + len(HELPERS)
    for name, src in rows:
        assert _unqualified_refs(str(src)) == [], f"{name} has unqualified VB1 references"


def test_vb1_t30e_static_check_control() -> None:
    s = "haloflow_t_x"
    assert _unqualified_refs(f"SELECT 1 FROM {s}.m05_vb_items WHERE x;"
                             f" PERFORM {s}.vb_item_fault('g', 1);") == []
    assert _unqualified_refs("SELECT 1 FROM m05_vb_items;") == ["m05_vb_items"]
    assert _unqualified_refs("PERFORM vb_item_fault('g', 1);") == ["vb_item_fault"]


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
