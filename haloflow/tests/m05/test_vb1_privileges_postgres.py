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


#: v1r2 (Codex CP0 v1r1 R3): helper shadows. A `public.vb_item_fault(text, integer)` that
#: records its call in `public.vb1_shadow_helper_calls`; it is reachable only by a body that
#: names the helper unqualified under a path with public before the tenant. (pg_temp functions
#: are never found by unqualified lookup, so no temp helper shadow is meaningful.)
#: `vb_response_immutable` is a trigger function bound by OID at CREATE TRIGGER; its body
#: references are covered by the static checker below, not by a dynamic shadow.
_HELPER_SHADOW = """CREATE FUNCTION public.vb_item_fault(p_gateway text, p_attempt integer)
    RETURNS void LANGUAGE sql AS
    $f$ INSERT INTO public.vb1_shadow_helper_calls VALUES (p_gateway, p_attempt) $f$;
GRANT EXECUTE ON FUNCTION public.vb_item_fault(text, integer) TO PUBLIC;"""


def _public_shadows(inst: Any, create: bool) -> None:
    """Privileged setup (v1r6 correction 5): `public` relations with the tenant names, each
    with one marker row, readable and writable by PUBLIC (maximally effective shadows), plus
    the public helper shadow and its call-marker table (v1r2)."""
    with psycopg.connect(inst.ids.admin, autocommit=True) as conn:
        for t in _SHADOWED:
            ident = sql.Identifier(t)
            if create:
                conn.execute(sql.SQL("CREATE TABLE public.{} (shadow text)").format(ident))
                conn.execute(sql.SQL("INSERT INTO public.{} VALUES ('public')").format(ident))
                conn.execute(sql.SQL("GRANT ALL ON public.{} TO PUBLIC").format(ident))
            else:
                conn.execute(sql.SQL("DROP TABLE IF EXISTS public.{}").format(ident))
        if create:
            conn.execute("CREATE TABLE public.vb1_shadow_helper_calls (gateway text,"
                         " attempt integer)")
            conn.execute("GRANT ALL ON public.vb1_shadow_helper_calls TO PUBLIC")
            conn.execute(_HELPER_SHADOW)
        else:
            conn.execute("DROP FUNCTION IF EXISTS public.vb_item_fault(text, integer)")
            conn.execute("DROP TABLE IF EXISTS public.vb1_shadow_helper_calls")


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
            result["helper_calls"] = sorted(conn.execute(
                "SELECT gateway, attempt FROM public.vb1_shadow_helper_calls").fetchall())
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
    assert shadowed["helper_calls"] == [], \
        f"a public helper shadow was called: {shadowed['helper_calls']}"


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
    {pre}
    SELECT count(*) INTO n FROM {ref};
    RETURN jsonb_build_object('sessions', n);
END; $f$;
GRANT EXECUTE ON FUNCTION public.vb1_shadow_probe_{tag}(jsonb) TO PUBLIC;"""


def test_vb1_t30e_shadow_harness_catches_an_unsafe_function(install: v.VB1Install) -> None:
    """(c) live control for `_assert_shadow_equivalent` under the real harness: a probe whose
    pinned path puts pg_temp FIRST and names the table unqualified reads the temp shadow and
    is CAUGHT; its safe twin (tenant schema qualified, pg_temp last) passes. v1r2 (R3): a probe
    calling `vb_item_fault` unqualified with public before the tenant reaches the public helper
    shadow and is CAUGHT; its twin calling the tenant-qualified helper passes."""
    import vb1_world as w

    w.build_world(install)
    s = install.schema
    fault = "PERFORM {q}vb_item_fault('m05_vb_book_record', 1);"
    probes = {
        "safe": _PROBE_SAFE.format(tag="safe", path=f"pg_catalog, {s}, pg_temp",
                                   ref=f"{s}.m05_vb_call_sessions", pre=""),
        "unsafe": _PROBE_SAFE.format(tag="unsafe", path=f"pg_temp, {s}, pg_catalog",
                                     ref="m05_vb_call_sessions", pre=""),
        "safe_helper": _PROBE_SAFE.format(tag="safe_helper", path=f"pg_catalog, {s}, pg_temp",
                                          ref=f"{s}.m05_vb_call_sessions",
                                          pre=fault.format(q=f"{s}.")),
        "unsafe_helper": _PROBE_SAFE.format(tag="unsafe_helper",
                                            path=f"pg_catalog, public, {s}, pg_temp",
                                            ref=f"{s}.m05_vb_call_sessions",
                                            pre=fault.format(q="")),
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
        safe_helper = (_shadow_run(install, call("safe_helper"), {}, True),
                       _shadow_run(install, call("safe_helper"), {}, False))
        unsafe_helper = (_shadow_run(install, call("unsafe_helper"), {}, True),
                         _shadow_run(install, call("unsafe_helper"), {}, False))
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
    _assert_shadow_equivalent(*safe_helper)
    assert safe_helper[0]["helper_calls"] == safe_helper[1]["helper_calls"] == []
    with pytest.raises(AssertionError, match="helper shadow was called"):
        _assert_shadow_equivalent(*unsafe_helper)
    assert unsafe_helper[0]["helper_calls"] == [("m05_vb_book_record", 1)]


def test_vb1_t30e_shadow_checker_rejects_failed_control_and_written_markers() -> None:
    ok = {"outcome": "success", "value": {"k": 1}, "delta": {"t": []},
          "temp": sorted((t, "temp") for t in _SHADOWED),
          "public": sorted((t, "public") for t in _SHADOWED), "helper_calls": []}
    with pytest.raises(AssertionError, match="helper shadow was called"):
        _assert_shadow_equivalent({**ok, "helper_calls": [("m05_vb_book_record", 1)]}, ok)
    _assert_shadow_equivalent(ok, ok)
    with pytest.raises(AssertionError, match="control did not succeed"):
        _assert_shadow_equivalent(ok, {**ok, "outcome": "error"})
    with pytest.raises(AssertionError, match="temp shadow objects"):
        _assert_shadow_equivalent({**ok, "temp": [("m05_vb_items", "temp")]}, ok)
    with pytest.raises(AssertionError, match="public shadow objects"):
        _assert_shadow_equivalent({**ok, "public": [*ok["public"], ("x", "y")]}, ok)


# --- T30e static: every VB1 reference in a VB1 body is schema-qualified (F6) ------------------

#: v1r2 (Codex CP0 v1r1 R3): a lexer, not a raw-text regex. Comments ( -- and /* */, nested)
#: are skipped and every string literal is one opaque token, so a gateway NAME passed as a
#: string argument is not a reference; identifiers are read unquoted (case-folded), double-quoted
#: ("" escapes, case kept) or Unicode-quoted (U&"..", escapes decoded, case kept). A VB1 name is a
#: reference when it is an identifier token; it is qualified only when the previous significant
#: token is "." preceded by an identifier (schema.name or "schema"."name").
#: v1r6 (Codex CP0 v1r5 R3): token boundaries come from PostgreSQL's own scanner (pglast 7.21
#: `scan`, the PostgreSQL 17 core scanner that PL/pgSQL also uses), not from a maintained
#: approximation: string continuation, comment terminators, dollar-tag and Unicode grammar are
#: PostgreSQL's. Every string constant (SCONST, USCONST, BCONST, XCONST) is one opaque literal
#: token; comments are dropped; identifiers are normalised as PostgreSQL does (unquoted: ASCII
#: downcase; "..": "" unescaped, case kept; U&"..": escapes decoded with the UESCAPE character).
#: A body the scanner cannot tokenize is reported as <unscannable> (fail closed).
#: v1r7 (Codex CP0 v1r6 R3): a U&".." identifier and its optional `UESCAPE <string>` clause are
#: ONE logical identifier. The clause is consumed (it is never a separate token, so it cannot sit
#: between a schema name and its dot), and the whole span is decoded by PostgreSQL's own parser,
#: so every string spelling of the escape character (E'..', $$..$$, continued strings, ..) means
#: what it means to PostgreSQL. A span the parser cannot read as one identifier fails closed.
_VB1_NAME = r"(?:m05_vb_\w+|vb_item_fault|vb_response_immutable)"


def _decoded_identifier(span: str) -> tuple[str, str]:
    """PostgreSQL's decoding of one U&".." identifier with its optional UESCAPE clause: the
    pinned parser reads `SELECT <span>` as a single-field column reference."""
    from pglast.parser import ParseError, parse_sql

    try:
        stmts = parse_sql("SELECT " + span)
        (field,) = stmts[0].stmt.targetList[0].val.fields
        name = field.sval
    except (ParseError, AttributeError, IndexError, TypeError, ValueError):
        return ("other", "<unscannable>")
    if len(stmts) != 1 or not isinstance(name, str):
        return ("other", "<unscannable>")
    return ("ident", name)


def _sql_tokens(src: str) -> list[tuple[str, str]]:
    """(kind, text) tokens of a PL/pgSQL body from PostgreSQL's scanner: kind in {ident, dot,
    other}; comments dropped; every string constant is ("other", "<literal>"), never scanned as
    code; keywords are identifiers with their normalised text."""
    from pglast.parser import ParseError, scan

    try:
        found = [t for t in scan(src) if not t.name.endswith("_COMMENT")]
    except ParseError:
        return [("other", "<unscannable>")]
    out: list[tuple[str, str]] = []
    k = 0
    while k < len(found):
        tok = found[k]
        name, kind, end = tok.name, tok.kind, tok.end
        # a UESCAPE clause belongs to the Unicode token before it: consume it with that token
        if name in ("UIDENT", "USCONST") and k + 1 < len(found) and found[k + 1].name == "UESCAPE":
            if k + 2 >= len(found) or found[k + 2].name != "SCONST":
                return [("other", "<unscannable>")]
            end = found[k + 2].end
            k += 2
        k += 1
        # pglast reports inclusive CHARACTER offsets (not UTF-8 byte offsets)
        text = src[tok.start:end + 1]
        if name in ("SCONST", "USCONST", "BCONST", "XCONST"):
            out.append(("other", "<literal>"))
        elif name == "UIDENT":
            out.append(_decoded_identifier(text))
        elif name == "IDENT" or kind != "NO_KEYWORD":
            if text.startswith('"'):
                out.append(("ident", text[1:-1].replace('""', '"')))
            else:  # PostgreSQL downcase_identifier: ASCII letters only
                out.append(("ident", "".join(
                    chr(ord(ch) + 32) if "A" <= ch <= "Z" else ch for ch in text)))
        elif text == ".":
            out.append(("dot", "."))
        else:
            out.append(("other", text))
    return out


def _unqualified_refs(src: str) -> list[str]:
    import re

    toks = _sql_tokens(src)
    found = set()
    for k, (kind, text) in enumerate(toks):
        if kind != "ident" or not re.fullmatch(_VB1_NAME, text):
            continue
        qualified = k >= 2 and toks[k - 1][0] == "dot" and toks[k - 2][0] == "ident"
        # `name.column` uses `name` as a correlation qualifier (a FROM item), not a lookup
        qualifier = k + 1 < len(toks) and toks[k + 1][0] == "dot"
        if not qualified and not qualifier:
            found.add(text)
    if ("other", "<unscannable>") in toks:
        found.add("<unscannable>")
    if any(kind == "ident" and text == "execute" for kind, text in toks):
        found.add("<dynamic EXECUTE>")  # single-quoted dynamic SQL could hide a reference
    # v1r4 (Codex CP0 v1r3 R3): a nested DO block is code in a string of ANY quoting form
    # ('..', E'..', $t$..$t$), so VB1 gateway / helper bodies may not contain one. A DO
    # statement is `DO <string>` or `DO LANGUAGE <name> <string>`; `ON CONFLICT DO NOTHING /
    # DO UPDATE` is not one.
    for k, (kind, text) in enumerate(toks):
        if kind == "ident" and text == "do" and k + 1 < len(toks) and (
                toks[k + 1] == ("other", "<literal>") or toks[k + 1] == ("ident", "language")):
            found.add("<nested DO>")
    return sorted(found)


_CATALOG_SQL = ("SELECT p.proname, p.prosrc FROM pg_proc p JOIN pg_namespace n"
                " ON n.oid = p.pronamespace WHERE n.nspname = %s"
                " AND (p.proname LIKE 'm05\\_vb\\_%%' OR p.proname LIKE 'vb\\_%%')"
                " ORDER BY p.proname")


def _catalog_findings(install: v.VB1Install, schema: str) -> dict[str, list[str]]:
    """The deciding catalog check: every VB1-named function body (pg_proc.prosrc) in
    ``schema`` with its checker findings (empty = passes)."""
    return {str(name): _unqualified_refs(str(src))
            for name, src in v.q(install, _CATALOG_SQL, (schema,))}


def test_vb1_t30e_bodies_qualify_every_vb1_reference(install: v.VB1Install) -> None:
    found = _catalog_findings(install, install.schema)
    assert len(found) == len(GATEWAYS) + len(HELPERS)
    for name, refs in found.items():
        assert refs == [], f"{name} has unqualified VB1 references: {refs}"


_CATALOG_PROBES = {
    # v1r5 (Codex CP0 v1r4 R3): real plpgsql bodies created in PostgreSQL and read back through
    # the same catalog path; name -> (body statements, expected findings)
    "m05_vb_probe_u_do": ("DO U&'BEGIN PERFORM 1 FROM m05_vb_items; END';", ["<nested DO>"]),
    "m05_vb_probe_u_do_exec": ("DO U&'BEGIN EXECUTE ''SELECT 1 FROM m05_vb_items''; END';",
                               ["<nested DO>"]),
    "m05_vb_probe_u_do_lang_after": (
        "DO U&'BEGIN PERFORM 1 FROM m05_vb_items; END' LANGUAGE plpgsql;", ["<nested DO>"]),
    "m05_vb_probe_lower_u_do_comment": (
        "DO /* a /* b */ c */ u&'BEGIN PERFORM 1 FROM m05_vb_items; END';", ["<nested DO>"]),
    "m05_vb_probe_u_do_uescape": ("DO U&'BEGIN NULL; END' UESCAPE '!';", ["<nested DO>"]),
    "m05_vb_probe_u_do_qualified": (
        "DO U&'BEGIN PERFORM 1 FROM t.m05_vb_items; END' LANGUAGE plpgsql;", ["<nested DO>"]),
    "m05_vb_probe_plain_do": ("DO 'BEGIN PERFORM 1 FROM m05_vb_items; END';", ["<nested DO>"]),
    "m05_vb_probe_u_ident": ('PERFORM 1 FROM U&"m05\\005fvb_items";', ["m05_vb_items"]),
    # v1r6 (Codex CP0 v1r5 R3): scanner token boundaries
    "m05_vb_probe_econt_ref": ("PERFORM E'a'\n'\\''; PERFORM 1 FROM m05_vb_items;",
                               ["m05_vb_items"]),
    "m05_vb_probe_econt_do": ("PERFORM e'a'\r\n  '\\''; DO 'BEGIN NULL; END';", ["<nested DO>"]),
    "m05_vb_probe_econt_exec": ("PERFORM E'a'\n'\\''; EXECUTE 'SELECT 1';",
                                ["<dynamic EXECUTE>"]),
    "m05_vb_probe_cr_comment_do": ("-- c\rDO 'BEGIN NULL; END';", ["<nested DO>"]),
    "m05_vb_probe_cr_comment_ref": ("-- c\rPERFORM 1 FROM m05_vb_items;", ["m05_vb_items"]),
    "m05_vb_probe_cr_comment_exec": ("-- c\rEXECUTE 'SELECT 1';", ["<dynamic EXECUTE>"]),
    "m05_vb_probe_dollar_e_do": ("DO $é$BEGIN NULL; END$é$;", ["<nested DO>"]),
    "m05_vb_probe_dollar_zh_do_q": ("DO $中$BEGIN PERFORM 1 FROM t.m05_vb_items; END$中$;",
                                    ["<nested DO>"]),
    "m05_vb_probe_safe_boundaries": (
        "PERFORM t.vb_item_fault($é$ literal m05_vb_items $é$, 1);"
        " PERFORM t.vb_item_fault($中$ m05_vb_offers $中$, 1);"
        " PERFORM E'a'\n'\\''; PERFORM 1 FROM t.m05_vb_items;"
        " -- c m05_vb_items\r PERFORM 1 FROM t.m05_vb_offers;", []),
    # v1r7 (Codex CP0 v1r6 R3): UESCAPE clauses in non-plain string spellings
    "m05_vb_probe_uescape_e_ref": ("PERFORM 1 FROM U&\"m05!005fvb!005fitems\" UESCAPE E'!';",
                                   ["m05_vb_items"]),
    "m05_vb_probe_uescape_dollar_helper": (
        "PERFORM U&\"vb!005fitem!005ffault\" UESCAPE $$!$$('g', 1);", ["vb_item_fault"]),
    "m05_vb_probe_uescape_zh_gateway": (
        "PERFORM U&\"m05!005fvb!005fbook!005frecord\" UESCAPE $中$!$中$('{}'::jsonb);",
        ["m05_vb_book_record"]),
    "m05_vb_probe_uescape_continued_ref": (
        "PERFORM 1 FROM U&\"m05!005fvb!005fitems\" UESCAPE ''\n'!';", ["m05_vb_items"]),
    "m05_vb_probe_safe_uescape": (
        "PERFORM 1 FROM U&\"t\" UESCAPE '!'.m05_vb_items;"
        " PERFORM 1 FROM U&\"t\" UESCAPE E'\\041'.m05_vb_items;"
        " PERFORM U&\"t\" UESCAPE $q$!$q$.vb_item_fault('g', 1);"
        " PERFORM 1 FROM t.U&\"m05!005fvb!005fitems\" UESCAPE E'!';", []),
    "m05_vb_probe_safe": (
        "PERFORM 1 FROM t.m05_vb_items; PERFORM t.vb_item_fault(U&'m05_vb_book_record', 1);"
        " RAISE NOTICE '%', U&'DO m05_vb_items' UESCAPE '!';"
        " RAISE NOTICE '%', $m$DO 'x' m05_vb_offers$m$;"
        " INSERT INTO t.m05_vb_items (a) VALUES (1) ON CONFLICT DO NOTHING;"
        ' PERFORM 1 FROM t.U&"m05\\005fvb_items";', []),
}


def test_vb1_t30e_catalog_check_live_control(install: v.VB1Install) -> None:
    """Live control through the real catalog checker (Codex CP0 v1r4 R3): plpgsql functions
    whose bodies hold a nested DO in Unicode quoting (LANGUAGE after the body, UESCAPE, lower
    u&, qualified body), a plain DO, and an unqualified Unicode identifier are created in a
    scratch schema; `_catalog_findings` reads pg_proc.prosrc and reports each; the safe body
    (Unicode/dollar literal data, ON CONFLICT DO, qualified Unicode identifier) passes."""
    scratch = f"{install.schema}_t30e_probe"
    with psycopg.connect(install.ids.admin, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(scratch)))
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(scratch)))
        try:
            for name, (body, _) in _CATALOG_PROBES.items():
                conn.execute(sql.SQL(
                    "CREATE FUNCTION {}.{}() RETURNS void LANGUAGE plpgsql AS {}").format(
                        sql.Identifier(scratch), sql.Identifier(name),
                        sql.Literal(f"BEGIN {body} END")))
            found = _catalog_findings(install, scratch)
        finally:
            conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                sql.Identifier(scratch)))
    assert found == {name: want for name, (_, want) in _CATALOG_PROBES.items()}, found


@pytest.mark.parametrize(("src", "want"), [
    # safe: qualified references, gateway names as string arguments, comments, quoting
    ("PERFORM tenant.vb_item_fault('m05_vb_book_record', 1);", []),
    ("SELECT 1 FROM haloflow_t_x.m05_vb_items WHERE x; PERFORM haloflow_t_x.vb_item_fault("
     "'g', 1);", []),
    ('SELECT * FROM "haloflow_t_x"."m05_vb_items";', []),
    ('SELECT * FROM haloflow_t_x . "m05_vb_items";', []),
    ("-- reads m05_vb_items\nSELECT 1; /* m05_vb_operations /* nested */ vb_item_fault */", []),
    ("RAISE EXCEPTION 'VB_NOT_FOUND m05_vb_call_sessions' USING ERRCODE = 'P0002';", []),
    ("x := E'it''s m05_vb_items \\' still m05_vb_offers';", []),
    ("SELECT r.m05_vb_note FROM haloflow_t_x.m05_vb_items r;", []),  # column via alias: qual.
    ("SELECT 'x' || m05_vb_items.c FROM haloflow_t_x.m05_vb_items;", []),  # correlation name
    # v1r3 (Codex CP0 v1r2 R3): dollar-quoted DATA is a literal, like '..'
    ("PERFORM tenant.vb_item_fault($g$m05_vb_book_record$g$, 1);", []),
    ("PERFORM tenant.vb_item_fault($$m05_vb_book_record$$, 1);", []),
    ("RAISE EXCEPTION $m$VB_NOT_FOUND m05_vb_call_sessions$m$ USING ERRCODE = 'P0002';", []),
    ("x := $a$ m05_vb_items $b$ m05_vb_offers $b$ still data $a$;", []),  # inner tag is data
    ("SELECT 1 FROM t.m05_vb_items WHERE note = $$; m05_vb_offers$$;", []),
    # v1r4 (Codex CP0 v1r3 R3): ON CONFLICT DO is not a DO block; a string mentioning DO is data
    ("INSERT INTO t.m05_vb_items (a) VALUES (1) ON CONFLICT DO NOTHING;", []),
    ("INSERT INTO t.m05_vb_items (a) VALUES (1) ON CONFLICT (a) DO UPDATE SET a = 2;", []),
    ("RAISE NOTICE 'DO $$BEGIN PERFORM 1 FROM m05_vb_items; END$$';", []),
    # v1r5 (Codex CP0 v1r4 R3): Unicode literals are data; Unicode identifiers are decoded
    ("PERFORM tenant.vb_item_fault(U&'m05_vb_book_record', 1);", []),
    ("RAISE NOTICE '%', U&'DO m05_vb_items';", []),
    ("RAISE NOTICE '%', u&'DO !0041 m05_vb_items' UESCAPE '!';", []),
    ('SELECT 1 FROM t.U&"m05\\005fvb_items";', []),
    ('SELECT 1 FROM U&"m05\\005fvb_items";', ["m05_vb_items"]),
    ('SELECT 1 FROM u&"m05!005fvb!+00005Fitems" UESCAPE \'!\';', ["m05_vb_items"]),
    ('PERFORM U&"vb\\005Fitem\\005Ffault"(\'g\', 1);', ["vb_item_fault"]),
    ("x := B'0101' || X'ab' || N'm05_vb_items';", []),
    # unsafe: unqualified relations (plain, quoted, mixed case) and helper calls
    ("SELECT 1 FROM m05_vb_items;", ["m05_vb_items"]),
    ('SELECT * FROM "m05_vb_items";', ["m05_vb_items"]),
    ("SELECT * FROM M05_VB_Items;", ["m05_vb_items"]),
    ("PERFORM vb_item_fault('m05_vb_book_record', 1);", ["vb_item_fault"]),
    ('PERFORM "vb_item_fault"(\'g\', 1);', ["vb_item_fault"]),
    # v1r4 (Codex CP0 v1r3 R3): a nested DO block is refused in every quoting form, also
    # when its body is qualified; Codex's single- and E-quoted bypasses are the last five rows
    ("DO $q$BEGIN PERFORM 1 FROM m05_vb_items; END$q$;", ["<nested DO>"]),
    ("DO $q$BEGIN PERFORM 1 FROM t.m05_vb_items; END$q$;", ["<nested DO>"]),
    ("DO LANGUAGE plpgsql $$BEGIN PERFORM vb_item_fault('g', 1); END$$;", ["<nested DO>"]),
    ("do /* c */ $$BEGIN NULL; END$$;", ["<nested DO>"]),
    ("DO 'BEGIN PERFORM 1 FROM m05_vb_items; END';", ["<nested DO>"]),
    ("DO LANGUAGE plpgsql 'BEGIN PERFORM vb_item_fault(''g'', 1); END';", ["<nested DO>"]),
    ("DO E'BEGIN PERFORM 1 FROM m05_vb_items; END';", ["<nested DO>"]),
    ("DO 'BEGIN EXECUTE ''SELECT 1 FROM m05_vb_items''; END';", ["<nested DO>"]),
    ("DO 'BEGIN PERFORM 1 FROM t.m05_vb_items; END';", ["<nested DO>"]),
    # v1r5 (Codex CP0 v1r4 R3): Unicode-quoted bodies, LANGUAGE after the body, UESCAPE
    ("DO U&'BEGIN PERFORM 1 FROM m05_vb_items; END';", ["<nested DO>"]),
    ("DO U&'BEGIN EXECUTE ''SELECT 1 FROM m05_vb_items''; END';", ["<nested DO>"]),
    ("DO U&'BEGIN PERFORM 1 FROM m05_vb_items; END' LANGUAGE plpgsql;", ["<nested DO>"]),
    ("DO /* a /* b */ c */ u&'BEGIN PERFORM 1 FROM m05_vb_items; END';", ["<nested DO>"]),
    ("DO U&'BEGIN NULL; END' UESCAPE '!';", ["<nested DO>"]),
    ("DO U&'BEGIN NULL; END' UESCAPE '!' LANGUAGE plpgsql;", ["<nested DO>"]),
    ("DO 'BEGIN PERFORM 1 FROM m05_vb_items; END' LANGUAGE plpgsql;", ["<nested DO>"]),
    # v1r6 (Codex CP0 v1r5 R3): scanner token boundaries - continued E strings, CR-only line
    # comment ends, non-ASCII dollar tags; an unscannable body fails closed
    ("PERFORM E'a'\n'\\''; PERFORM 1 FROM m05_vb_items;", ["m05_vb_items"]),
    ("PERFORM e'a'\r\n  '\\''; DO 'BEGIN NULL; END';", ["<nested DO>"]),
    ("PERFORM E'a'\n'\\''; EXECUTE 'SELECT 1';", ["<dynamic EXECUTE>"]),
    ("-- comment\rDO 'BEGIN NULL; END';", ["<nested DO>"]),
    ("-- comment\rPERFORM 1 FROM m05_vb_items;", ["m05_vb_items"]),
    ("-- comment\rEXECUTE 'SELECT 1';", ["<dynamic EXECUTE>"]),
    ("DO $é$BEGIN NULL; END$é$;", ["<nested DO>"]),
    ("DO $中$BEGIN PERFORM 1 FROM t.m05_vb_items; END$中$;", ["<nested DO>"]),
    ("PERFORM tenant.vb_item_fault($é$ literal m05_vb_items $é$, 1);", []),
    ("PERFORM tenant.vb_item_fault($中$ m05_vb_items $中$, 1);", []),
    ("PERFORM E'a'\n'\\''; PERFORM 1 FROM t.m05_vb_items;", []),
    ("-- comment\rPERFORM 1 FROM t.m05_vb_items;", []),
    ("x := E'unterminated m05_vb_items", ["<unscannable>"]),
    # v1r7 (Codex CP0 v1r6 R3): UESCAPE in every string spelling; the clause is consumed
    ("PERFORM 1 FROM U&\"m05!005fvb!005fitems\" UESCAPE E'!';", ["m05_vb_items"]),
    ("PERFORM U&\"vb!005fitem!005ffault\" UESCAPE $$!$$('g', 1);", ["vb_item_fault"]),
    ("PERFORM U&\"m05!005fvb!005fbook!005frecord\" UESCAPE $中$!$中$('{}'::jsonb);",
     ["m05_vb_book_record"]),
    ("PERFORM 1 FROM U&\"m05!005fvb!005fitems\" UESCAPE E'\\x21';", ["m05_vb_items"]),
    ("SELECT 1 FROM U&\"t\" UESCAPE '!'.m05_vb_items;", []),
    ("SELECT 1 FROM U&\"t\" UESCAPE E'\\041'.m05_vb_items;", []),
    ("PERFORM U&\"t\" UESCAPE $q$!$q$.vb_item_fault('g', 1);", []),
    ("SELECT 1 FROM U&\"t\" UESCAPE '!'.U&\"m05!005fvb!005fitems\" UESCAPE e'!';", []),
    ("SELECT U&'DO m05_vb_items' UESCAPE E'!';", []),
    ("PERFORM 1 FROM U&\"m05_vb_items\" UESCAPE '+';", ["<unscannable>"]),  # invalid escape
    ("PERFORM 1 FROM U&\"m05_vb_items\" UESCAPE;", ["<unscannable>"]),  # clause without string
    ("PERFORM tenant.vb_item_fault($$g$$, 1); SELECT 1 FROM m05_vb_offers;",
     ["m05_vb_offers"]),  # a literal does not swallow the code after it
    ("EXECUTE $x$SELECT 1 FROM m05_vb_items$x$;", ["<dynamic EXECUTE>"]),
    ("EXECUTE format('SELECT 1 FROM %I.m05_vb_items', s);", ["<dynamic EXECUTE>"]),
    ("UPDATE m05_vb_operations SET s = 'm05_vb_items';", ["m05_vb_operations"]),
    ("/* c */ INSERT INTO\n  m05_vb_late_observations -- x\n VALUES (1);",
     ["m05_vb_late_observations"]),
    ("SELECT 1; -- m05_vb_items\nSELECT * FROM vb_response_immutable();",
     ["vb_response_immutable"]),
])
def test_vb1_t30e_static_check_control(src: str, want: list[str]) -> None:
    """Live control for the deciding checker (Codex CP0 v1r1 R3, v1r2 R3, v1r3 R3): string
    arguments in every quoting form, comments and qualified (quoted or unquoted) names pass;
    unqualified relations and helper calls, quoted or not, dynamic EXECUTE and any nested DO
    block (whatever its quoting) are reported."""
    assert _unqualified_refs(src) == want, (src, _unqualified_refs(src))


# --- v1r5 (Codex CP0 v1r4 R3): the statement grammar checked together, against PostgreSQL's own
# parser (pglast 7.21, PostgreSQL 17; a pinned runtime dependency). For every generated statement
# the parser accepts, the checker's verdict must equal the parser-derived one: <nested DO> for a
# DoStmt, the name for an unqualified VB1 RangeVar or single-name VB1 function call, and nothing
# else. Forms the parser rejects (B/X/N bodies) are counted, so the matrix cannot silently shrink.

_PAYLOADS = {
    "unqualified": "BEGIN PERFORM 1 FROM m05_vb_items; END",
    "execute": "BEGIN EXECUTE 'SELECT 1 FROM m05_vb_items'; END",
    "qualified": "BEGIN PERFORM 1 FROM t.m05_vb_items; END",
}


def _quote_forms(text: str) -> dict[str, str]:
    sq = text.replace("'", "''")
    esc = text.replace("\\", "\\\\").replace("'", "''")
    return {
        "plain": f"'{sq}'", "E": f"E'{esc}'", "e": f"e'{esc}'", "dollar": f"$${text}$$",
        "tagged": f"$q${text}$q$", "U&": f"U&'{esc}'", "u&": f"u&'{esc}'",
        "U&-uescape": f"U&'{sq}' UESCAPE '!'", "U&-uescape-newline": f"U&'{sq}'\n  UESCAPE '!'",
        "U&-uescape-comment": f"U&'{sq}' /* c */ UESCAPE '!'",
        "N": f"N'{sq}'", "B": f"B'{sq}'", "X": f"X'{sq}'",
    }


#: PostgreSQL rejects these after DO: N/B/X are not a Sconst, and PostgreSQL 17 does not accept
#: a comment between a U& literal and its UESCAPE clause.
_INVALID_BODY_FORMS = {"N", "B", "X", "U&-uescape-comment"}


def _parser_verdict(sql: str) -> list[str] | None:
    """Expected findings derived from PostgreSQL's parse tree; None when it does not parse."""
    import json
    import re

    from pglast.parser import ParseError, parse_sql_json

    try:
        tree = json.loads(parse_sql_json(sql))
    except ParseError:
        return None
    found: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "DoStmt":
                    found.add("<nested DO>")
                elif key == "RangeVar" and "schemaname" not in value and re.fullmatch(
                        _VB1_NAME, value["relname"]):
                    found.add(value["relname"])
                elif key == "FuncCall" and len(value["funcname"]) == 1:
                    name = value["funcname"][0]["String"]["sval"]
                    if re.fullmatch(_VB1_NAME, name):
                        found.add(name)
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(tree)
    return sorted(found)


def _do_matrix() -> list[tuple[str, str]]:
    rows = []
    for pname, payload in _PAYLOADS.items():
        for qname, body in _quote_forms(payload).items():
            for lname, (before, after) in {"none": ("", ""), "before": ("LANGUAGE plpgsql ", ""),
                                           "after": ("", " LANGUAGE plpgsql")}.items():
                for sname, sep in {"space": " ", "comment": " /* a /* b */ c */ ",
                                   "line": "\n-- c\n"}.items():
                    for kw in ("DO", "do"):
                        rows.append((f"{pname}/{qname}/{lname}/{sname}/{kw}",
                                     f"{kw}{sep}{before}{body}{after};"))
    return rows


def test_vb1_t30e_do_grammar_matrix_agrees_with_postgres_parser() -> None:
    """Every DO form PostgreSQL accepts (9 accepted body quotings incl. U&/u& and UESCAPE, LANGUAGE
    absent/before/after, whitespace/nested comment/line comment, both keyword cases, three
    payloads) is refused as <nested DO>, also with a qualified body; the parser decodes the body
    to the payload (the matrix builds what it claims)."""
    import json

    from pglast.parser import parse_sql_json

    rows = _do_matrix()
    valid = rejected = 0
    for label, stmt_sql in rows:
        verdict = _parser_verdict(stmt_sql)
        qname = label.split("/")[1]
        if verdict is None:
            assert qname in _INVALID_BODY_FORMS, (label, stmt_sql)
            rejected += 1
            continue
        assert qname not in _INVALID_BODY_FORMS, (label, stmt_sql)
        stmt = json.loads(parse_sql_json(stmt_sql))["stmts"][0]["stmt"]["DoStmt"]
        body = next(a["DefElem"]["arg"]["String"]["sval"] for a in stmt["args"]
                    if a["DefElem"]["defname"] == "as")
        assert body == _PAYLOADS[label.split("/")[0]], (label, body)
        assert verdict == ["<nested DO>"], (label, verdict)
        assert _unqualified_refs(stmt_sql) == ["<nested DO>"], (label, stmt_sql)
        valid += 1
    assert valid == 3 * 9 * 3 * 3 * 2 and rejected == 3 * 4 * 3 * 3 * 2, (valid, rejected)


_PARSER_POSITIVES = [
    # literal data in every quoting form (helper argument), ON CONFLICT DO, Unicode identifiers
    *[f"SELECT tenant.vb_item_fault({lit}, 1);" for name, lit in
      _quote_forms("m05_vb_book_record").items() if name not in ("B", "X", "U&-uescape-comment")],
    "INSERT INTO t.m05_vb_items (a) VALUES (1) ON CONFLICT DO NOTHING;",
    "INSERT INTO t.m05_vb_items (a) VALUES (1) ON CONFLICT (a) DO UPDATE SET a = 2;",
    'SELECT 1 FROM t.U&"m05\\005fvb_items";',
    'SELECT 1 FROM U&"m05\\005fvb_items";',
    'SELECT 1 FROM u&"m05!005fvb!+00005Fitems" UESCAPE \'!\';',
    "SELECT 1 FROM U&\"m05\\005fvb_items\"\n UESCAPE '\\';",
    'SELECT U&"vb\\005Fitem\\005Ffault"(\'g\', 1);',
    "SELECT 1 FROM m05_vb_items;",
    'SELECT * FROM "m05_vb_items";',
    "SELECT 'DO $$x$$', U&'DO m05_vb_items', $$DO 'y'$$;",
]


@pytest.mark.parametrize("stmt_sql", _PARSER_POSITIVES)
def test_vb1_t30e_checker_agrees_with_postgres_parser(stmt_sql: str) -> None:
    """Literal data, ON CONFLICT DO and (Unicode) identifiers: the checker equals the verdict
    derived from PostgreSQL's parse tree (decoded names, qualification)."""
    verdict = _parser_verdict(stmt_sql)
    assert verdict is not None, stmt_sql
    assert _unqualified_refs(stmt_sql) == verdict, (stmt_sql, verdict, _unqualified_refs(stmt_sql))


# v1r6 (Codex CP0 v1r5 R3): lexical-boundary matrix. A prefix that only a full scanner reads
# correctly (continued E strings over LF / CRLF / indented LF, both prefix cases; line comments
# ended by CR, LF or CRLF; non-ASCII dollar tags holding a VB1 name as data) followed by an unsafe
# or safe payload. The checker must equal the parse-tree verdict for every statement.
_BOUNDARY_PREFIXES = {
    "E-LF": "SELECT E'a'\n'\\'';", "e-CRLF": "SELECT e'a'\r\n'\\'';",
    "E-indented-LF": "SELECT E'a'\n    '\\'';", "E-LF-CR-mix": "SELECT E'a'\r\n  \n'b\\'';",
    "comment-CR": "-- c m05_vb_items\r", "comment-LF": "-- c m05_vb_items\n",
    "comment-CRLF": "-- c m05_vb_items\r\n",
    "dollar-é": "SELECT $é$ m05_vb_items $é$;", "dollar-中": "SELECT $中$ m05_vb_offers $中$;",
    "dollar-é-tagged-inner": "SELECT $é$ $$ m05_vb_items $$ $é$;",
}
_BOUNDARY_PAYLOADS = {
    "unqualified": (" SELECT 1 FROM m05_vb_items;", ["m05_vb_items"]),
    "do": (" DO 'BEGIN NULL; END';", ["<nested DO>"]),
    "do-non-ascii-tag": (" DO $é$BEGIN PERFORM 1 FROM t.m05_vb_items; END$é$;", ["<nested DO>"]),
    "helper": (" SELECT vb_item_fault('g', 1);", ["vb_item_fault"]),
    "qualified": (" SELECT 1 FROM t.m05_vb_items;", []),
    "none": ("", []),
}


def test_vb1_t30e_lexical_boundaries_agree_with_postgres_parser() -> None:
    """Every prefix x payload statement parses, the parse-tree verdict is the payload's expected
    one (so the prefix really is data or a comment), and the checker equals it."""
    rows = 0
    for pname, prefix in _BOUNDARY_PREFIXES.items():
        for lname, (payload, want) in _BOUNDARY_PAYLOADS.items():
            stmt = prefix + payload
            verdict = _parser_verdict(stmt)
            assert verdict == want, (pname, lname, stmt, verdict)
            assert _unqualified_refs(stmt) == want, (pname, lname, stmt, _unqualified_refs(stmt))
            rows += 1
    assert rows == len(_BOUNDARY_PREFIXES) * len(_BOUNDARY_PAYLOADS) == 60


# v1r7 (Codex CP0 v1r6 R3): Unicode identifiers with a UESCAPE clause in every accepted string
# spelling of the escape character, crossed with unsafe unqualified relation / helper / gateway
# references and their schema-qualified safe twins (including a schema that itself uses UESCAPE).
_UESCAPE_FORMS = {
    "plain": "'!'", "E": "E'!'", "e": "e'!'", "E-hex": "E'\\x21'", "E-octal": "E'\\041'",
    "E-unicode": "E'\\u0021'", "dollar": "$$!$$", "tagged": "$tag$!$tag$",
    "unicode-tag": "$中$!$中$", "continued": "''\n'!'", "newline": "\n  '!'",
}


def _uescape_rows(esc: str) -> list[tuple[str, list[str]]]:
    def u(name: str) -> str:
        return 'U&"' + name.replace("_", "!005f") + '" UESCAPE ' + esc

    return [
        ("SELECT 1 FROM " + u("m05_vb_items") + ";", ["m05_vb_items"]),
        ("SELECT " + u("vb_item_fault") + "('g', 1);", ["vb_item_fault"]),
        ("SELECT " + u("m05_vb_book_record") + "('{}'::jsonb);", ["m05_vb_book_record"]),
        ("SELECT 1 FROM " + u("t") + ".m05_vb_items;", []),
        ("SELECT " + u("t") + ".vb_item_fault('g', 1);", []),
        ("SELECT 1 FROM t." + u("m05_vb_items") + ";", []),
        ("SELECT " + u("t") + "." + u("m05_vb_book_record") + "('{}'::jsonb);", []),
    ]


def test_vb1_t30e_uescape_identifiers_agree_with_postgres_parser() -> None:
    """Every form x row parses, its parse-tree verdict is the intended one, and the checker
    equals it; the row count is asserted so the matrix cannot silently shrink."""
    rows = 0
    for label, esc in _UESCAPE_FORMS.items():
        for stmt, want in _uescape_rows(esc):
            verdict = _parser_verdict(stmt)
            assert verdict == want, (label, stmt, verdict)
            assert _unqualified_refs(stmt) == want, (label, stmt, _unqualified_refs(stmt))
            rows += 1
    assert rows == len(_UESCAPE_FORMS) * 7 == 77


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
