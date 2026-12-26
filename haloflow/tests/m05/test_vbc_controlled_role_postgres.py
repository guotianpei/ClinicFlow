"""vbc P1a section 6 scope correction (Codex ALIGN): the controlled-test execution role
`haloflow_vbc_controlled`. Tests-first (RED). SYNTHETIC / TEST ONLY.

Green adds Alembic revision 010 (`010_vbc_controlled_role.py`, the 005/008 pattern), the
`provisioning.json` USAGE-only profile and migrator edge, and moves the t251/t252 EXECUTE grants
(`m05_vbc_reconcile`, `m05_vbc_read_canonical`) from haloflow_runtime to the new role. Every row
below but the R12c and R13c controls fails at red because none of that exists; each docstring
states why ("SEMANTIC at red"); R12c's and R13c's say "Control (passes at red)".

Pinned rule (the 008 rule, applied to one role; the strict identity-owner variant for incoming
members, because nothing may reach this role but the migrator's SET-only edge):
- created only if absent, `NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS`,
  no password, no per-role settings; an existing role is never ALTERed;
- preflight BEFORE any mutation, refusing with the fixed text `VBC_ROLE_UNSAFE` when a pre-existing
  role has any of those attributes, any outgoing membership, any incoming member other than
  haloflow_migrator, a password, any per-role setting in any database, or a migrator edge
  whose options are not exactly `INHERIT FALSE, SET TRUE, ADMIN FALSE`;
- one membership edge, `GRANT haloflow_vbc_controlled TO haloflow_migrator WITH INHERIT FALSE,
  SET TRUE, ADMIN FALSE`;
- `downgrade()` raises, consistent with 001-009.

Rows:
- R00 revision module: 010 revises 009, is the single Alembic head, downgrade raises and calls
  no `op`.
- R01 manifest: USAGE-only profile (six flags false), migrator edge (SET, not INHERIT, not ADMIN),
  controlled, not an approved unit execution role.
- R02 role attributes after the migration.
- R03 migrator edge: exactly one incoming edge, the pinned options; no outgoing edge; effective
  SET true / USAGE false for the migrator.
- R04 no application role (runtime and every other non-test `haloflow_*` role but the migrator)
  has a MEMBER path (recursive `pg_has_role`).
- R05..R09 preflight on a disposable database copied from a 009 template (roles are cluster-global,
  so each case makes the session's role unsafe, runs 009 -> 010, and restores it in a `finally`):
  safe pre-existing role accepted unchanged (R05); pre-existing role without the edge gets exactly
  the pinned edge, attributes untouched (R06); unsafe attribute (R07); a password or a per-role
  setting, role-level or per-database (R07b; Codex correction 3); extra incoming member,
  including haloflow_runtime (R08); outgoing membership, including membership in
  haloflow_runtime (R09); migrator edge with other options (R10). A refusal leaves alembic at 009
  and the role exactly as the test left it.
- R11..R14 effective privileges on a REAL t252 vbc tenant: tenant-schema USAGE without CREATE
  (R11); EXECUTE on exactly the two controlled jsonb gateways, by direct ACL and EFFECTIVELY,
  over every routine of the tenant schema by full identity (R12; v1r20, Codex 12c2775a F1);
  R12c is the control proving that routine oracle detects PUBLIC-derived EXECUTE and tells
  overloads apart (passes at red); no relation ACL entry, no EFFECTIVE privilege on any tenant
  relation (all eight PG17 table privileges incl. SELECT/MAINTAIN, sequence USAGE/SELECT/UPDATE),
  and an actual SELECT plus direct DML/TRUNCATE refused with 42501 (R13; Codex correction 2);
  R13c is the control proving that effective helper detects PUBLIC SELECT (passes at red);
  haloflow_runtime cannot EXECUTE the two and still executes the other eleven (R14; overlaps S6e
  in test_vbc_staging_postgres.py, kept here as this package's own row).
"""

from __future__ import annotations

import importlib.util
import os
import secrets
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType
from typing import Any, Final

import m02_support
import psycopg
import pytest
import vbc_support as w
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from haloflow.m05.vbc_units import GATEWAY_NAMES, TABLES

pytestmark = pytest.mark.postgres

ROLE: Final = "haloflow_vbc_controlled"
MIGRATOR: Final = "haloflow_migrator"
RUNTIME: Final = "haloflow_runtime"
UNSAFE: Final = "VBC_ROLE_UNSAFE"
CONTROLLED_GATEWAYS: Final = frozenset({"m05_vbc_reconcile", "m05_vbc_read_canonical"})
ATTRIBUTES: Final = ("LOGIN", "SUPERUSER", "CREATEDB", "CREATEROLE", "REPLICATION", "BYPASSRLS")
HALOFLOW: Final = Path(__file__).resolve().parents[2]
REVISION_010: Final = HALOFLOW / "alembic" / "versions" / "010_vbc_controlled_role.py"
RED: Final = ("SEMANTIC at red: role haloflow_vbc_controlled does not exist (Alembic revision 010"
              " on the 005/008 pattern is the green step)")


# --- helpers -------------------------------------------------------------------------------------


def _admin_one(admin: str, query: str, params: Any = None) -> tuple[Any, ...] | None:
    with psycopg.connect(admin, autocommit=True) as conn:
        return conn.execute(query, params).fetchone()


def _admin_all(admin: str, query: str, params: Any = None) -> list[tuple[Any, ...]]:
    with psycopg.connect(admin, autocommit=True) as conn:
        return conn.execute(query, params).fetchall()


def _admin_exec(admin: str, statement: sql.Composable) -> None:
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(statement)


def _require_role(admin: str) -> None:
    if _admin_one(admin, "SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = %s", (ROLE,)) is None:
        pytest.fail(RED)


def _role_state(admin: str) -> tuple[Any, ...]:
    """Attributes, every edge in or out of the role, password PRESENCE (a boolean only; the
    password or its hash is never selected) and every per-role setting in any database
    (pg_db_role_setting; '' marks the role-level, all-databases entry): the 'never altered'
    oracle."""
    attrs = _admin_one(admin, "SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole,"
                       " rolreplication, rolbypassrls FROM pg_catalog.pg_roles WHERE rolname = %s",
                       (ROLE,))
    edges = _admin_all(admin, "SELECT r.rolname, m.rolname, a.inherit_option, a.set_option,"
                       " a.admin_option FROM pg_catalog.pg_auth_members a"
                       " JOIN pg_catalog.pg_roles r ON r.oid = a.roleid"
                       " JOIN pg_catalog.pg_roles m ON m.oid = a.member"
                       " WHERE r.rolname = %s OR m.rolname = %s ORDER BY 1, 2", (ROLE, ROLE))
    password = _admin_one(admin, "SELECT rolpassword IS NOT NULL FROM pg_catalog.pg_authid"
                          " WHERE rolname = %s", (ROLE,))
    settings = _admin_all(admin, "SELECT COALESCE(d.datname, ''), s.setconfig"
                          " FROM pg_catalog.pg_db_role_setting s"
                          " JOIN pg_catalog.pg_roles r ON r.oid = s.setrole"
                          " LEFT JOIN pg_catalog.pg_database d ON d.oid = s.setdatabase"
                          " WHERE r.rolname = %s ORDER BY 1", (ROLE,))
    return (attrs, tuple(edges), None if password is None else bool(password[0]),
            tuple((str(db), tuple(config)) for db, config in settings))


SAFE_STATE: Final = ((False,) * 6, ((ROLE, MIGRATOR, False, True, False),), False, ())


def _version(url: str) -> str | None:
    row = _admin_one(url, "SELECT version_num FROM public.alembic_version")
    return None if row is None else str(row[0])


def _drop_role(admin: str, name: str) -> None:
    assert name.startswith("haloflow_test_vbcr_"), name
    _admin_exec(admin, sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(name)))


def _refused(admin: str, url: str, apply_migrations: Callable[..., None]) -> None:
    before = _role_state(admin)
    with pytest.raises(Exception, match=UNSAFE):  # alembic wraps the database error
        apply_migrations(url, "010")
    assert _version(url) == "009", "010 recorded despite the refusal"
    assert _role_state(admin) == before, "010 altered the pre-existing role"


TABLE_PRIVILEGES: Final = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES",
                           "TRIGGER", "MAINTAIN")
SEQUENCE_PRIVILEGES: Final = ("USAGE", "SELECT", "UPDATE")
# tables, partitioned tables, views, materialized views, foreign tables; sequences separately
TABLE_KINDS: Final = ("r", "p", "v", "m", "f")


def _effective_relation_violations(
        run: Callable[[str, tuple[Any, ...]], list[tuple[Any, ...]]], role: str,
        schema: str) -> list[tuple[str, str, str]]:
    """EFFECTIVE (direct, PUBLIC-derived or inherited) privileges `role` holds on every relation
    in `schema`: has_table_privilege for every PG17 table privilege (MAINTAIN included) on every
    table-like relation, has_sequence_privilege USAGE/SELECT/UPDATE on every sequence. Returns
    the held (relname, relkind, privilege) triples; the rule is that there are none. `run` is
    the caller's query function (R13: the tenant install; the control row: the admin login)."""
    version = run("SELECT current_setting('server_version_num')::int", ())
    assert version and int(version[0][0]) >= 170000, ("PostgreSQL 17+ required (MAINTAIN)",
                                                      version)
    relations = run("SELECT c.oid::bigint, c.relname, c.relkind::text FROM pg_catalog.pg_class c"
                    " JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace"
                    " WHERE n.nspname = %s AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')"
                    " ORDER BY c.relname", (schema,))
    assert relations, ("no relation in the schema: the check would be vacuous", schema)
    held: list[tuple[str, str, str]] = []
    for oid, relname, relkind in relations:
        if relkind == "S":
            function, privileges = "has_sequence_privilege", SEQUENCE_PRIVILEGES
        else:
            assert relkind in TABLE_KINDS, relkind
            function, privileges = "has_table_privilege", TABLE_PRIVILEGES
        for privilege in privileges:
            row = run(f"SELECT pg_catalog.{function}(%s, %s::oid, %s)",
                      (role, int(oid), privilege))
            if row != [(False,)]:
                held.append((str(relname), str(relkind), privilege))
    return held


# A routine's identity: its name and its INPUT argument types (what tells overloads apart),
# printed by format_type, so `m05_vbc_reconcile(jsonb)` and a `m05_vbc_reconcile(text)` overload
# are two identities. Argument NAMES are not part of the identity and are not printed.
_IDENTITY: Final = (
    "p.proname || '(' || COALESCE((SELECT pg_catalog.string_agg("
    "pg_catalog.format_type(a.t, NULL), ',' ORDER BY a.i)"
    " FROM pg_catalog.unnest(p.proargtypes::oid[]) WITH ORDINALITY AS a(t, i)), '') || ')'")
CONTROLLED_IDENTITIES: Final = frozenset({"m05_vbc_reconcile(jsonb)",
                                          "m05_vbc_read_canonical(jsonb)"})


def _routine_execute(run: Callable[[str, tuple[Any, ...]], list[tuple[Any, ...]]], role: str,
                     schema: str) -> tuple[dict[str, bool], set[str]]:
    """Every routine (function, procedure, aggregate, window; any name) in `schema`, by full
    identity: (identity -> EFFECTIVE EXECUTE for `role`, the identities on which `role` holds a
    DIRECT EXECUTE ACL entry). Effective is has_function_privilege on the oid, so PUBLIC-derived
    and inherited EXECUTE count; direct is aclexplode on proacl for the role's own grantee oid.
    Duplicate identities are refused (they would collapse in the map)."""
    rows = run(f"SELECT {_IDENTITY}, pg_catalog.has_function_privilege(%s, p.oid, 'EXECUTE'),"
               " EXISTS (SELECT 1 FROM pg_catalog.aclexplode(p.proacl) acl"
               " WHERE acl.grantee = %s::regrole AND acl.privilege_type = 'EXECUTE')"
               " FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n"
               " ON n.oid = p.pronamespace WHERE n.nspname = %s ORDER BY 1",
               (role, role, schema))
    assert rows, ("no routine in the schema: the check would be vacuous", schema)
    identities = [str(r[0]) for r in rows]
    assert len(identities) == len(set(identities)), ("duplicate identity", identities)
    effective = {str(ident): bool(ok) for ident, ok, _ in rows}
    direct = {str(ident) for ident, _, has in rows if has}
    return effective, direct


def _executable(inst: Any, role: str) -> dict[str, bool]:
    """The vbc gateways only (R14's intended set), keyed by full identity: exactly one jsonb
    identity per gateway name, so an overload can neither hide nor be collapsed."""
    effective, _ = _routine_execute(lambda query, params: w.q(inst, query, params), role,
                                    inst.schema)
    out = {ident: ok for ident, ok in effective.items() if ident.startswith("m05_vbc_")}
    # H7 (declared amendment): exactly the install's gateways (t254 adds the health gateway)
    assert set(out) == {f"{name}(jsonb)" for name in inst.gateway_names()}, out
    return out


# --- fixtures ------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def admin(migrated_database: str) -> str:
    """The session database's admin conninfo, refused unless the cluster is disposable (roles
    are cluster-global; the preflight rows alter the shared role and restore it)."""
    row = _admin_one(migrated_database, "SELECT current_database()")
    assert row is not None and str(row[0]).startswith("haloflow_test"), row
    if os.environ.get("HALOFLOW_TEST_DISPOSABLE_CLUSTER") != "1":
        pytest.fail("HALOFLOW_TEST_DISPOSABLE_CLUSTER=1 is required (cluster-global role edits)")
    return migrated_database


@pytest.fixture(scope="module")
def template_009(admin: str, database_url: Callable[..., str],
                 apply_migrations: Callable[..., None]) -> Iterator[str]:
    name = f"haloflow_test_vbcr_{secrets.token_hex(3)}_tpl"
    _admin_exec(admin, sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        apply_migrations(database_url(conninfo_to_dict(admin), name), "009")
        yield name
    finally:
        _admin_exec(admin, sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
            sql.Identifier(name)))


@pytest.fixture
def fresh_009(admin: str, template_009: str, database_url: Callable[..., str]) -> Iterator[str]:
    name = f"haloflow_test_vbcr_{secrets.token_hex(4)}"
    _admin_exec(admin, sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
        sql.Identifier(name), sql.Identifier(template_009)))
    try:
        url = database_url(conninfo_to_dict(admin), name)
        assert _version(url) == "009"
        yield url
    finally:
        _admin_exec(admin, sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
            sql.Identifier(name)))


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[w.VbcInstall]:
    yield from w.t_vbc_install(request, m02_ids, m05_reset)


# --- R00, R01: revision module and manifest (no tenant) -------------------------------------------


def _load_revision_010() -> ModuleType:
    if not REVISION_010.exists():
        pytest.fail("SEMANTIC at red: alembic/versions/010_vbc_controlled_role.py does not exist")
    spec = importlib.util.spec_from_file_location("vbc_revision_010", REVISION_010)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_vbc_role_r00_revision_010_is_the_head_and_downgrade_raises() -> None:
    """R00. SEMANTIC at red: revision 010 does not exist (head is 009)."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    module = _load_revision_010()
    assert (module.revision, module.down_revision) == ("010", "009")
    script = ScriptDirectory.from_config(Config(str(HALOFLOW / "alembic.ini")))
    assert script.get_heads() == ["010"]

    calls: list[tuple[str, Any]] = []

    class _RecordingOp:
        def __getattr__(self, name: str) -> Any:
            def _record(*args: Any, **kwargs: Any) -> None:
                calls.append((name, args))

            return _record

    setattr(module, "op", _RecordingOp())  # noqa: B010 - module attribute swap
    with pytest.raises(RuntimeError):
        module.downgrade()
    assert calls == []


def test_vbc_role_r01_manifest_declares_a_usage_only_profile_and_the_migrator_edge() -> None:
    """R01. SEMANTIC at red: provisioning.json has no haloflow_vbc_controlled profile or edge."""
    from haloflow.composition import APPROVED_EXECUTION_ROLES
    from haloflow.m01.provisioning.manifest import load_provisioning_manifest

    manifest = load_provisioning_manifest()
    assert ROLE in manifest.execution_role_profiles, f"SEMANTIC at red: no {ROLE} profile"
    profile = manifest.execution_role_profiles[ROLE]
    assert (profile.login, profile.superuser, profile.createdb, profile.createrole,
            profile.replication, profile.bypassrls) == (False,) * 6
    assert tuple(profile.tenant_schema_privileges) == ("USAGE",)
    assert tuple(manifest.tenant_schema_role_privileges[ROLE].privileges) == ("USAGE",)
    edges = [(e.role, e.member, e.set, e.inherit, e.admin) for e in manifest.role_memberships]
    assert [e for e in edges if ROLE in (e[0], e[1])] == [(ROLE, MIGRATOR, True, False, False)]
    assert ROLE in manifest.controlled_roles
    assert ROLE not in APPROVED_EXECUTION_ROLES


# --- R02..R04: the role after the session migration -----------------------------------------------


def test_vbc_role_r02_nologin_without_elevated_flags_password_or_settings(admin: str) -> None:
    """R02. SEMANTIC at red: the role does not exist."""
    _require_role(admin)
    row = _admin_one(admin, "SELECT r.rolcanlogin, r.rolsuper, r.rolcreatedb, r.rolcreaterole,"
                     " r.rolreplication, r.rolbypassrls, a.rolpassword IS NULL,"
                     " r.rolconfig IS NULL FROM pg_catalog.pg_roles r"
                     " JOIN pg_catalog.pg_authid a ON a.oid = r.oid WHERE r.rolname = %s",
                     (ROLE,))
    assert row == (False, False, False, False, False, False, True, True), row


def test_vbc_role_r03_one_migrator_edge_with_the_pinned_options(admin: str) -> None:
    """R03. SEMANTIC at red: the role (and so its migrator edge) does not exist."""
    _require_role(admin)
    incoming = _admin_all(admin, "SELECT m.rolname, a.inherit_option, a.set_option,"
                          " a.admin_option FROM pg_catalog.pg_auth_members a"
                          " JOIN pg_catalog.pg_roles r ON r.oid = a.roleid"
                          " JOIN pg_catalog.pg_roles m ON m.oid = a.member"
                          " WHERE r.rolname = %s", (ROLE,))
    assert incoming == [(MIGRATOR, False, True, False)], incoming
    outgoing = _admin_all(admin, "SELECT r.rolname FROM pg_catalog.pg_auth_members a"
                          " JOIN pg_catalog.pg_roles r ON r.oid = a.roleid"
                          " JOIN pg_catalog.pg_roles m ON m.oid = a.member"
                          " WHERE m.rolname = %s", (ROLE,))
    assert outgoing == [], outgoing
    row = _admin_one(admin, "SELECT pg_has_role(%s, %s, 'SET'), pg_has_role(%s, %s, 'USAGE')",
                     (MIGRATOR, ROLE, MIGRATOR, ROLE))
    assert row == (True, False), row


def test_vbc_role_r04_no_application_role_has_a_membership_path(admin: str) -> None:
    """R04. SEMANTIC at red: the role does not exist (pg_has_role cannot be asked)."""
    _require_role(admin)
    rows = _admin_all(admin, "SELECT r.rolname, pg_has_role(r.oid, %s, 'MEMBER')"
                      " FROM pg_catalog.pg_roles r WHERE r.rolname LIKE 'haloflow\\_%%'"
                      " AND r.rolname NOT LIKE 'haloflow\\_test%%'"
                      " AND r.rolname NOT IN (%s, %s) ORDER BY 1", (ROLE, ROLE, MIGRATOR))
    names = {str(r[0]) for r in rows}
    assert RUNTIME in names, names
    assert [r[0] for r in rows if r[1]] == [], rows
    shim = _admin_one(admin, "SELECT pg_has_role(oid, %s, 'MEMBER') FROM pg_catalog.pg_roles"
                      " WHERE rolname = 'haloflow_test_runtime_login'", (ROLE,))
    assert shim in (None, (False,)), shim


# --- R05..R10: revision 010 preflight on a disposable 009 database --------------------------------


def test_vbc_role_r05_safe_pre_existing_role_is_accepted_unchanged(
        admin: str, fresh_009: str, apply_migrations: Callable[..., None]) -> None:
    """R05. SEMANTIC at red: the role does not exist (and revision 010 is absent)."""
    _require_role(admin)
    before = _role_state(admin)
    assert before == SAFE_STATE, before
    apply_migrations(fresh_009, "010")
    assert _version(fresh_009) == "010"
    assert _role_state(admin) == before


def test_vbc_role_r06_pre_existing_role_without_the_edge_gets_exactly_the_pinned_edge(
        admin: str, fresh_009: str, apply_migrations: Callable[..., None]) -> None:
    """R06. SEMANTIC at red: the role does not exist (and revision 010 is absent)."""
    _require_role(admin)
    _admin_exec(admin, sql.SQL("REVOKE {} FROM {}").format(sql.Identifier(ROLE),
                                                           sql.Identifier(MIGRATOR)))
    try:
        assert _role_state(admin) == ((False,) * 6, (), False, ())
        apply_migrations(fresh_009, "010")
        assert _version(fresh_009) == "010"
        assert _role_state(admin) == SAFE_STATE
    finally:
        if _role_state(admin)[1] == ():
            _admin_exec(admin, sql.SQL(
                "GRANT {} TO {} WITH INHERIT FALSE, SET TRUE, ADMIN FALSE").format(
                    sql.Identifier(ROLE), sql.Identifier(MIGRATOR)))
    assert _role_state(admin) == SAFE_STATE


@pytest.mark.parametrize("attribute", ATTRIBUTES)
def test_vbc_role_r07_unsafe_attribute_refused_before_any_mutation(
        admin: str, fresh_009: str, apply_migrations: Callable[..., None], attribute: str) -> None:
    """R07. SEMANTIC at red: the role does not exist (and revision 010 is absent)."""
    _require_role(admin)
    safe = _role_state(admin)
    _admin_exec(admin, sql.SQL("ALTER ROLE {} " + attribute).format(sql.Identifier(ROLE)))
    try:
        _refused(admin, fresh_009, apply_migrations)
    finally:
        _admin_exec(admin, sql.SQL("ALTER ROLE {} NO" + attribute).format(sql.Identifier(ROLE)))
    assert _role_state(admin) == safe


@pytest.mark.parametrize("case", ["password", "role-work_mem", "role-search_path",
                                  "target-db-search_path", "other-db-work_mem"])
def test_vbc_role_r07b_pre_existing_password_or_settings_refused(
        admin: str, fresh_009: str, apply_migrations: Callable[..., None], case: str) -> None:
    """R07b (Codex correction 3: R02's no-password/no-settings rule on a PRE-EXISTING role).
    SEMANTIC at red: the role does not exist (and revision 010 is absent). A password or a
    per-role setting (role-level, in the migrated database, or in another database) makes 010
    refuse with VBC_ROLE_UNSAFE, alembic stays at 009, and the password presence and settings
    are preserved exactly. Only password PRESENCE is ever read or asserted."""
    _require_role(admin)
    safe = _role_state(admin)
    assert safe[2:] == (False, ()), "precondition: no password and no settings"
    role = sql.Identifier(ROLE)
    target = sql.Identifier(str(conninfo_to_dict(fresh_009)["dbname"]))
    other_row = _admin_one(admin, "SELECT current_database()")
    assert other_row is not None
    other = sql.Identifier(str(other_row[0]))
    apply, restore = {
        # fixed dummy literal, not a secret; it is never selected, printed or asserted
        "password": (sql.SQL("ALTER ROLE {} PASSWORD 'vbcr-dummy-not-a-secret'").format(role),
                     sql.SQL("ALTER ROLE {} PASSWORD NULL").format(role)),
        "role-work_mem": (sql.SQL("ALTER ROLE {} SET work_mem = '8MB'").format(role),
                          sql.SQL("ALTER ROLE {} RESET ALL").format(role)),
        "role-search_path": (sql.SQL("ALTER ROLE {} SET search_path = pg_catalog").format(role),
                             sql.SQL("ALTER ROLE {} RESET ALL").format(role)),
        "target-db-search_path": (
            sql.SQL("ALTER ROLE {} IN DATABASE {} SET search_path = pg_catalog").format(
                role, target),
            sql.SQL("ALTER ROLE {} IN DATABASE {} RESET ALL").format(role, target)),
        "other-db-work_mem": (
            sql.SQL("ALTER ROLE {} IN DATABASE {} SET work_mem = '8MB'").format(role, other),
            sql.SQL("ALTER ROLE {} IN DATABASE {} RESET ALL").format(role, other)),
    }[case]
    _admin_exec(admin, apply)
    try:
        unsafe = _role_state(admin)
        if case == "password":
            assert unsafe[2] is True, "the password was not set (presence only)"
        else:
            assert len(unsafe[3]) == 1, unsafe[3]
        _refused(admin, fresh_009, apply_migrations)
        after = _role_state(admin)
        assert after[2] == unsafe[2], "password presence changed by the refused 010"
        assert after[3] == unsafe[3], ("settings changed by the refused 010", after[3])
    finally:
        _admin_exec(admin, restore)
    assert _role_state(admin) == safe


@pytest.mark.parametrize("member_kind", ["group-role", "plain-login", "superuser-login",
                                         "runtime"])
def test_vbc_role_r08_extra_incoming_member_refused(
        admin: str, fresh_009: str, apply_migrations: Callable[..., None],
        member_kind: str) -> None:
    """R08. SEMANTIC at red: the role does not exist (and revision 010 is absent)."""
    _require_role(admin)
    safe = _role_state(admin)
    created = member_kind != "runtime"
    member = RUNTIME if not created else f"haloflow_test_vbcr_{secrets.token_hex(3)}"
    attributes = {"group-role": "NOLOGIN", "plain-login": "LOGIN",
                  "superuser-login": "LOGIN SUPERUSER", "runtime": ""}[member_kind]
    try:
        if created:
            _admin_exec(admin, sql.SQL("CREATE ROLE {} " + attributes).format(
                sql.Identifier(member)))
        _admin_exec(admin, sql.SQL("GRANT {} TO {}").format(sql.Identifier(ROLE),
                                                            sql.Identifier(member)))
        _refused(admin, fresh_009, apply_migrations)
    finally:
        if created:
            _drop_role(admin, member)
        else:
            _admin_exec(admin, sql.SQL("REVOKE {} FROM {}").format(sql.Identifier(ROLE),
                                                                   sql.Identifier(RUNTIME)))
    assert _role_state(admin) == safe


@pytest.mark.parametrize("group_kind", ["fresh-group", "runtime"])
def test_vbc_role_r09_outgoing_membership_refused(
        admin: str, fresh_009: str, apply_migrations: Callable[..., None],
        group_kind: str) -> None:
    """R09. SEMANTIC at red: the role does not exist (and revision 010 is absent)."""
    _require_role(admin)
    safe = _role_state(admin)
    created = group_kind == "fresh-group"
    group = f"haloflow_test_vbcr_{secrets.token_hex(3)}" if created else RUNTIME
    try:
        if created:
            _admin_exec(admin, sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(group)))
        _admin_exec(admin, sql.SQL("GRANT {} TO {}").format(sql.Identifier(group),
                                                            sql.Identifier(ROLE)))
        _refused(admin, fresh_009, apply_migrations)
    finally:
        if created:
            _drop_role(admin, group)
        else:
            _admin_exec(admin, sql.SQL("REVOKE {} FROM {}").format(sql.Identifier(RUNTIME),
                                                                   sql.Identifier(ROLE)))
    assert _role_state(admin) == safe


@pytest.mark.parametrize(("option", "restore"), [
    ("GRANT {} TO {} WITH INHERIT TRUE", "GRANT {} TO {} WITH INHERIT FALSE"),
    ("GRANT {} TO {} WITH ADMIN TRUE", "REVOKE ADMIN OPTION FOR {} FROM {}"),
    ("GRANT {} TO {} WITH SET FALSE", "GRANT {} TO {} WITH SET TRUE"),
], ids=["inherit", "admin", "no-set"])
def test_vbc_role_r10_migrator_edge_with_other_options_refused(
        admin: str, fresh_009: str, apply_migrations: Callable[..., None], option: str,
        restore: str) -> None:
    """R10. SEMANTIC at red: the role does not exist (and revision 010 is absent)."""
    _require_role(admin)
    safe = _role_state(admin)
    _admin_exec(admin, sql.SQL(option).format(sql.Identifier(ROLE), sql.Identifier(MIGRATOR)))
    try:
        _refused(admin, fresh_009, apply_migrations)
    finally:
        _admin_exec(admin, sql.SQL(restore).format(sql.Identifier(ROLE),
                                                   sql.Identifier(MIGRATOR)))
    assert _role_state(admin) == safe


# --- R11..R14: effective privileges on a real t252 vbc tenant -------------------------------------


def test_vbc_role_r11_tenant_schema_usage_without_create(install: w.VbcInstall) -> None:
    """R11. SEMANTIC at red: the role does not exist, so no tenant-schema USAGE was granted."""
    install.require()
    _require_role(install.ids.admin)
    row = w.q(install, "SELECT has_schema_privilege(%s, %s, 'USAGE'),"
              " has_schema_privilege(%s, %s, 'CREATE')",
              (ROLE, install.schema, ROLE, install.schema))
    assert row == [(True, False)], row


def test_vbc_role_r12_executes_exactly_the_two_controlled_gateways(
        install: w.VbcInstall) -> None:
    """R12 (v1r20, Codex 12c2775a F1). SEMANTIC at red: the role does not exist; t251/t252 are
    granted to the runtime. Over EVERY routine of the tenant schema, by full identity: the role
    holds a direct EXECUTE entry on exactly the two jsonb gateways, and EFFECTIVE EXECUTE
    (direct, PUBLIC-derived or inherited) on exactly those two and nothing else. R12c proves the
    oracle sees PUBLIC-derived EXECUTE and tells overloads apart."""
    install.require()
    _require_role(install.ids.admin)
    effective, direct = _routine_execute(lambda query, params: w.q(install, query, params),
                                         ROLE, install.schema)
    assert direct == set(CONTROLLED_IDENTITIES), direct
    assert {ident for ident, ok in effective.items() if ok} == set(CONTROLLED_IDENTITIES), (
        sorted(ident for ident, ok in effective.items() if ok))
    assert {f"{name}(jsonb)" for name in GATEWAY_NAMES} <= set(effective), sorted(effective)


def test_vbc_role_r12c_routine_oracle_detects_public_execute_and_overloads_control(
        admin: str) -> None:
    """R12c. Control (passes at red): the SAME `_routine_execute` used by R12, run for a
    throwaway NOLOGIN probe role on a disposable scratch schema holding an overload pair
    `f(jsonb)` / `f(text)` and `g(jsonb)`. With EXECUTE revoked from PUBLIC it reports nothing
    (clean); after `GRANT EXECUTE ON FUNCTION f(jsonb) TO PUBLIC` it reports effective EXECUTE on
    exactly `f(jsonb)` - not `f(text)` - and no direct entry (a direct-ACL-only or name-keyed
    oracle would miss or blur it); a direct grant on `f(text)` shows as exactly that direct and
    effective identity; after the REVOKEs nothing again. Schema and role are dropped in
    `finally`."""
    probe = f"haloflow_test_vbcr_{secrets.token_hex(3)}"
    schema = f"vbcr_fctl_{secrets.token_hex(3)}"
    sch, role = sql.Identifier(schema), sql.Identifier(probe)

    def fn(name: str, arg: str) -> sql.Composable:
        return sql.SQL("{}.{}({})").format(sch, sql.Identifier(name), sql.SQL(arg))

    def held() -> tuple[set[str], set[str]]:
        effective, direct = _routine_execute(
            lambda query, params: _admin_all(admin, query, params), probe, schema)
        assert set(effective) == {"f(jsonb)", "f(text)", "g(jsonb)"}, effective
        return {ident for ident, ok in effective.items() if ok}, direct

    try:
        _admin_exec(admin, sql.SQL("CREATE ROLE {} NOLOGIN").format(role))
        _admin_exec(admin, sql.SQL("CREATE SCHEMA {}").format(sch))
        for name, arg in (("f", "jsonb"), ("f", "text"), ("g", "jsonb")):
            _admin_exec(admin, sql.SQL("CREATE FUNCTION {} RETURNS int LANGUAGE sql"
                                       " AS 'SELECT 1'").format(fn(name, arg)))
            _admin_exec(admin, sql.SQL("REVOKE EXECUTE ON FUNCTION {} FROM PUBLIC").format(
                fn(name, arg)))
        assert held() == (set(), set()), "clean control: the probe role executes nothing"
        _admin_exec(admin, sql.SQL("GRANT EXECUTE ON FUNCTION {} TO PUBLIC").format(
            fn("f", "jsonb")))
        assert held() == ({"f(jsonb)"}, set()), held()
        _admin_exec(admin, sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(
            fn("f", "text"), role))
        assert held() == ({"f(jsonb)", "f(text)"}, {"f(text)"}), held()
        _admin_exec(admin, sql.SQL("REVOKE EXECUTE ON FUNCTION {} FROM PUBLIC").format(
            fn("f", "jsonb")))
        _admin_exec(admin, sql.SQL("REVOKE EXECUTE ON FUNCTION {} FROM {}").format(
            fn("f", "text"), role))
        assert held() == (set(), set()), "after REVOKE the probe role executes nothing again"
    finally:
        _admin_exec(admin, sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sch))
        _drop_role(admin, probe)


def test_vbc_role_r13_no_table_privilege_and_direct_writes_refused(
        install: w.VbcInstall) -> None:
    """R13 (Codex correction 2: EFFECTIVE denial). SEMANTIC at red: the role does not exist
    (SET ROLE / has_table_privilege fail). No direct relation ACL entry; no effective privilege
    (direct, PUBLIC-derived or inherited) on ANY relation of the vbc tenant schema: all eight
    PG17 table privileges incl. SELECT and MAINTAIN, sequence USAGE/SELECT/UPDATE; an actual
    SELECT and the direct writes are refused with 42501. R13c proves the effective helper
    detects PUBLIC SELECT."""
    install.require()
    _require_role(install.ids.admin)
    entries = w.q(install, "SELECT c.relname, acl.privilege_type FROM pg_catalog.pg_class c"
                  " JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace,"
                  " LATERAL pg_catalog.aclexplode(c.relacl) acl"
                  " WHERE n.nspname = %s AND acl.grantee = %s::regrole", (install.schema, ROLE))
    assert entries == [], entries
    held = _effective_relation_violations(lambda query, params: w.q(install, query, params),
                                          ROLE, install.schema)
    assert held == [], held
    for table in TABLES:
        for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
            row = w.q(install, "SELECT has_table_privilege(%s, %s, %s)",
                      (ROLE, f"{install.schema}.{table}", privilege))
            assert row == [(False,)], (table, privilege)
        for statement in (f"SELECT 1 FROM {{schema}}.{table} LIMIT 1",
                          f"DELETE FROM {{schema}}.{table}", f"TRUNCATE {{schema}}.{table}"):
            out = w.as_role(install, ROLE, statement)
            assert (out["outcome"], out.get("sqlstate")) == ("error", "42501"), (statement, out)
    out = w.as_role(install, ROLE, "INSERT INTO {schema}.m05_vbc_reconciliations"
                    " (op_id, clinic_id, item_id, appointment_ref, attr_digest, read_at,"
                    " probe_record_id, created_at) VALUES (gen_random_uuid(), 'c',"
                    " gen_random_uuid(), 'r', repeat('0', 64), now(), 'p', now())")
    assert (out["outcome"], out.get("sqlstate")) == ("error", "42501"), out


def test_vbc_role_r13c_effective_helper_detects_public_select_control(admin: str) -> None:
    """R13c. Control (passes at red): the SAME `_effective_relation_violations` used by R13, run
    for a throwaway NOLOGIN probe role on a disposable scratch schema (one table, one sequence),
    reports nothing while clean, reports exactly SELECT on the table after `GRANT SELECT ... TO
    PUBLIC` (and USAGE on the sequence after `GRANT USAGE ... TO PUBLIC`), and nothing again
    after the REVOKEs. The probe role holds no direct grant throughout, so a direct-ACL-only
    oracle would miss both. Schema and role are dropped in `finally`."""
    probe = f"haloflow_test_vbcr_{secrets.token_hex(3)}"
    schema = f"vbcr_ctl_{secrets.token_hex(3)}"
    sch, tbl = sql.Identifier(schema), sql.Identifier(schema, "scratch")
    seq = sql.Identifier(schema, "scratch_seq")

    def held() -> list[tuple[str, str, str]]:
        return _effective_relation_violations(
            lambda query, params: _admin_all(admin, query, params), probe, schema)

    try:
        _admin_exec(admin, sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(probe)))
        _admin_exec(admin, sql.SQL("CREATE SCHEMA {}").format(sch))
        _admin_exec(admin, sql.SQL("CREATE TABLE {} (id int)").format(tbl))
        _admin_exec(admin, sql.SQL("CREATE SEQUENCE {}").format(seq))
        assert held() == [], "clean control: the probe role holds nothing"
        _admin_exec(admin, sql.SQL("GRANT SELECT ON {} TO PUBLIC").format(tbl))
        assert held() == [("scratch", "r", "SELECT")], held()
        direct = _admin_all(admin, "SELECT count(*) FROM pg_catalog.pg_class c,"
                            " LATERAL pg_catalog.aclexplode(c.relacl) acl"
                            " WHERE c.oid = %s::regclass AND acl.grantee = %s::regrole",
                            (f"{schema}.scratch", probe))
        assert direct == [(0,)], "the probe role must hold no DIRECT grant"
        _admin_exec(admin, sql.SQL("GRANT USAGE ON SEQUENCE {} TO PUBLIC").format(seq))
        assert held() == [("scratch", "r", "SELECT"), ("scratch_seq", "S", "USAGE")], held()
        _admin_exec(admin, sql.SQL("REVOKE SELECT ON {} FROM PUBLIC").format(tbl))
        _admin_exec(admin, sql.SQL("REVOKE USAGE ON SEQUENCE {} FROM PUBLIC").format(seq))
        assert held() == [], "after REVOKE the probe role holds nothing again"
    finally:
        _admin_exec(admin, sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sch))
        _drop_role(admin, probe)


def test_vbc_role_r14_runtime_cannot_execute_the_two_and_keeps_the_rest(
        install: w.VbcInstall) -> None:
    """R14 (overlaps S6e). SEMANTIC at red: t251/t252 are still granted to haloflow_runtime."""
    install.require()
    effective = _executable(install, RUNTIME)
    assert {ident for ident, ok in effective.items() if not ok} == set(CONTROLLED_IDENTITIES), (
        f"SEMANTIC at red: runtime EXECUTE map {effective}")
    for name in CONTROLLED_GATEWAYS:
        out = w.gw(install, name.removeprefix("m05_vbc_"), {}, rollback=True)
        assert (out["outcome"], out.get("sqlstate")) == ("error", "42501"), (name, out)
        assert out["message"] == f"permission denied for function {name}", out
