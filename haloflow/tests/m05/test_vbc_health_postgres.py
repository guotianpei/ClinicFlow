"""vbc G-OPS CP-H: t253 `ending_since` and t254 `m05_vbc_health` on REAL tenants. SYNTHETIC ONLY.

Governing: plan claude_vbc-gwire-gops-plan-v1r3-2026-12-24.md sections 3.2 and 7 (CP-H rows
H1-H5), Codex ALIGN 2dab45a3 (codex_vbc-gwire-gops-plan-v1r3-review-2026-12-24.md). Every row
runs on its OWN fresh install (the `install` fixture provisions per test node) and asserts at its
own step. Synthetic identifiers only.

Expected red outcome against the CP-H skeleton (t253's trigger function returns NEW unchanged;
t254 raises the skeleton error):
- H1 (status / report / idle): SEMANTIC. `ending_since` stays NULL after the first transition.
- H2a-H2d: SEMANTIC (the trigger does not set, keep or overwrite the column). H2b's first step
  (a BOUND insert without a value is NULL) is a control that passes at red; its forged-value step
  is the SEMANTIC failure.
- H3 (every boundary row) and H3s (scope): SKELETON (t254 raises P0001 "VBC skeleton").
- H3c / H3d (H-F1, divergent clocks): the fixture steps (real transition, real retries, real claim
  sweep, the asserted clock differences) run first; H3c then fails SEMANTICALLY at the clock
  assertion (the skeleton trigger leaves `ending_since` NULL), H3d at the health read (SKELETON).
- H3s's clinic-B NULL-age row (H-F2) is verified before the first health read.
- H4: SKELETON at the health step. The upgrade, the NULL kept by the migration and the retry
  step are asserted first and pass at red. They are the data-preservation controls.
- H5a (grants and catalog shape): PASSES at red by design (the skeleton is installed with its
  final grants and volatility). H5b (READ ONLY probe): SKELETON.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any, Final

import m02_support
import pytest
import vb1_support as v
import vbc_support as w
from psycopg import sql

from haloflow.m05.vbc_units import (
    CONTROLLED_ROLE,
    ENDING_SINCE_TRIGGER,
    HEALTH_GATEWAY,
    HEALTH_KEYS,
    HEALTH_THRESHOLD_S,
    VBC_OPS_TARGET,
    VBC_TARGET,
)

pytestmark = pytest.mark.postgres

T0: Final = datetime.fromisoformat(w.NOW.replace("Z", "+00:00"))
LINE_B1: Final = "LINE-B1"
ORG_OTHER: Final = "00000000-0000-4000-8000-00000000a0ff"


def iso(t: datetime) -> str:
    return t.isoformat().replace("+00:00", "Z")


def at(seconds: float) -> str:
    return iso(T0 + timedelta(seconds=seconds))


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[w.VbcInstall]:
    yield from w.t_vbc_install(request, m02_ids, m05_reset, ops=True)


@pytest.fixture
def install252(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
               m05_reset: Any) -> Iterator[w.VbcInstall]:
    yield from w.t_vbc_install(request, m02_ids, m05_reset, label="h4", ops=False)


def call_row(inst: Any, call_id: str, org: str = w.ORG) -> dict[str, Any]:
    rows = v.q(inst, "SELECT state, ending_since, updated_at, end_attempts, report_kind"
               " FROM {schema}.m05_vbc_calls WHERE provider = 'vapi' AND org_id = %s"
               " AND call_id = %s", (org, call_id))
    assert len(rows) == 1, rows
    state, since, updated, attempts, report = rows[0]
    return {"state": state, "ending_since": since, "updated_at": updated,
            "end_attempts": attempts, "report_kind": report}


def ok(out: dict[str, Any]) -> dict[str, Any]:
    assert out["outcome"] == "success", out
    value = out["value"]
    assert isinstance(value, dict), value
    return value


def health(inst: Any, now: str, *, clinic: str = v.CLINIC_A, org: str = w.ORG) -> dict[str, Any]:
    return w.gw(inst, HEALTH_GATEWAY.removeprefix("m05_vbc_"),
                {"provider": "vapi", "org_id": org, "clinic_id": clinic, "now": now})


def expect_health(inst: Any, now: str, *, ending: int, unknown: int, pending: int,
                  clinic: str = v.CLINIC_A, org: str = w.ORG) -> None:
    out = health(inst, now, clinic=clinic, org=org)
    value = ok(out)
    assert set(value) == set(HEALTH_KEYS), value
    assert (value["ending_aged"], value["ending_since_unknown"],
            value["recovery_pending_aged"], value["threshold_s"]) == (
        ending, unknown, pending, HEALTH_THRESHOLD_S), value
    assert datetime.fromisoformat(str(value["as_of"]).replace("Z", "+00:00")) == \
        datetime.fromisoformat(now.replace("Z", "+00:00")), value


# --- H1: real t242 transitions set ending_since once; nothing later changes it -----------------

def _begin(inst: Any, call_id: str, signal: str, now: str) -> dict[str, Any]:
    if signal == "idle":
        return ok(w.gw(inst, "end_begin", {"provider": "vapi", "org_id": w.ORG,
                                           "clinic_id": v.CLINIC_A, "now": now,
                                           "kind": "disconnect", "signal": "idle",
                                           "sweep": True}))
    return ok(w.gw(inst, "end_begin", {**w.call_key(call_id, now=now), "kind": "disconnect",
                                       "signal": signal}))


@pytest.mark.parametrize("signal", ["status", "report", "idle"])
def test_vbc_h1_first_transition_sets_ending_since_and_nothing_later_changes_it(
        install: w.VbcInstall, signal: str) -> None:
    """H1. Step-by-step: each step asserts its own effect."""
    c = w.new_call()
    w.seed_binding(install, c)
    assert call_row(install, c)["ending_since"] is None          # step 0: BOUND has none
    t_begin = 31 * 60 if signal == "idle" else 0                  # idle needs 30 min quiet
    out = _begin(install, c, signal, at(t_begin))
    assert out["outcome"] in ("BEGUN", "TAKEN"), out
    row = call_row(install, c)
    assert row["state"] == "ENDING", row                          # step 1: the transition
    assert row["ending_since"] == T0 + timedelta(seconds=t_begin), row
    first = row["ending_since"]
    for i in (1, 2, 3):                                           # steps 2-4: retries
        t = t_begin + 60 * i
        out = ok(w.gw(install, "end_attempt", {"provider": "vapi", "org_id": w.ORG,
                                               "clinic_id": v.CLINIC_A, "now": at(t),
                                               "call_id": c}))
        row = call_row(install, c)
        assert row["updated_at"] == T0 + timedelta(seconds=t), (i, row)
        assert row["ending_since"] == first, (i, row)
    dup = _begin(install, c, "status", at(t_begin + 200))         # step 5: duplicate end
    assert dup["outcome"] == "NOOP", dup
    assert call_row(install, c)["ending_since"] == first
    rep = ok(w.gw(install, "report", {**w.call_key(c, now=at(t_begin + 240)),
                                      "report_kind": "customer-ended-call"}))
    assert call_row(install, c)["ending_since"] == first, rep     # step 6: a later report
    done = ok(w.gw(install, "end_done", {**w.call_key(c, now=at(t_begin + 300)),
                                         "kind": "SESSION_ENDED"}))
    row = call_row(install, c)                                     # step 7: ENDED keeps it
    assert row["state"] == "ENDED" and row["ending_since"] == first, (done, row)


# --- H2: the trigger owns the column -----------------------------------------------------------

_INSERT: Final = ("INSERT INTO {schema}.m05_vbc_calls (provider, org_id, call_id, assistant_id,"
                  " line_id, clinic_id, state, end_kind, end_result_kind, ending_since,"
                  " created_at, last_event_at, updated_at) VALUES ('vapi', %s, %s, %s, %s, %s,"
                  " %s, %s, %s, %s, %s, %s, %s)")


def _owner_insert(inst: Any, call_id: str, state: str, *, updated: str,
                  forged: str | None, clinic: str = v.CLINIC_A, line: str = w.LINE_A1,
                  org: str = w.ORG) -> None:
    end_kind = None if state == "BOUND" else "disconnect"
    result = "SESSION_ENDED" if state == "ENDED" else None
    out = w.as_role(inst, w.OWNER, _INSERT, (org, call_id, w.ASSIST_A1, line, clinic, state,
                                              end_kind, result, forged, w.NOW, w.NOW, updated))
    assert out["outcome"] == "success", out


def test_vbc_h2a_insert_ending_takes_updated_at_and_overwrites_a_forged_value(
        install: w.VbcInstall) -> None:
    c = w.new_call()
    _owner_insert(install, c, "ENDING", updated=at(5), forged=at(-9999))
    assert call_row(install, c)["ending_since"] == T0 + timedelta(seconds=5)


def test_vbc_h2b_insert_bound_has_no_ending_since_even_when_supplied(
        install: w.VbcInstall) -> None:
    """H2b. CONTROL at red for the NULL case without a forged value; the forged variant is
    SEMANTIC (the skeleton keeps the forged value)."""
    c1, c2 = w.new_call(), w.new_call()
    _owner_insert(install, c1, "BOUND", updated=w.NOW, forged=None)
    assert call_row(install, c1)["ending_since"] is None
    _owner_insert(install, c2, "BOUND", updated=w.NOW, forged=at(1))
    assert call_row(install, c2)["ending_since"] is None


def test_vbc_h2c_update_cannot_change_an_existing_value(install: w.VbcInstall) -> None:
    c = w.new_call()
    _owner_insert(install, c, "ENDING", updated=at(7), forged=None)
    assert call_row(install, c)["ending_since"] == T0 + timedelta(seconds=7)
    out = w.as_role(install, w.OWNER, "UPDATE {schema}.m05_vbc_calls SET ending_since = %s,"
                    " updated_at = %s WHERE call_id = %s", (at(-500), at(900), c))
    assert out["outcome"] == "success", out
    assert call_row(install, c)["ending_since"] == T0 + timedelta(seconds=7)


def test_vbc_h2d_ending_row_without_a_value_never_acquires_one(install: w.VbcInstall) -> None:
    """H2d. A row that is already ENDING with NULL (the pre-migration shape, made here by
    disabling the trigger for the insert as the owner of the table) keeps NULL through a direct
    UPDATE of the column and through a real end_attempt."""
    c = w.new_call()
    table = f'"{install.schema}".m05_vbc_calls'
    for stmt, params in (
            (f"ALTER TABLE {table} DISABLE TRIGGER {ENDING_SINCE_TRIGGER}", ()),
            (_INSERT, (w.ORG, c, w.ASSIST_A1, w.LINE_A1, v.CLINIC_A, "ENDING", "disconnect",
                       None, None, w.NOW, w.NOW, w.NOW)),
            (f"ALTER TABLE {table} ENABLE TRIGGER {ENDING_SINCE_TRIGGER}", ())):
        out = w.as_role(install, "haloflow_migrator", stmt, params)
        assert out["outcome"] == "success", (stmt, out)
    assert call_row(install, c)["ending_since"] is None
    out = w.as_role(install, w.OWNER, "UPDATE {schema}.m05_vbc_calls SET ending_since = %s"
                    " WHERE call_id = %s", (at(1), c))
    assert out["outcome"] == "success", out
    assert call_row(install, c)["ending_since"] is None
    ok(w.gw(install, "end_attempt", {"provider": "vapi", "org_id": w.ORG,
                                     "clinic_id": v.CLINIC_A, "now": at(60), "call_id": c}))
    assert call_row(install, c)["ending_since"] is None


# --- H3: exact boundaries and scope ------------------------------------------------------------

_TOOL: Final = ("INSERT INTO {schema}.m05_vbc_tool_calls (provider, org_id, call_id,"
                " tool_call_id, clinic_id, digest, tool_name, state, claim_token, reply_text,"
                " created_at, updated_at) VALUES ('vapi', %s, %s, %s, %s, %s, 'lookup', %s, %s,"
                " %s, %s, %s)")


def _tool(inst: Any, state: str, created: str, *, clinic: str = v.CLINIC_A,
          line: str = w.LINE_A1, org: str = w.ORG) -> None:
    """One ledger row under its own BOUND parent binding (a BOUND row never counts)."""
    c = w.new_call()
    _owner_insert(inst, c, "BOUND", updated=w.NOW, forged=None, clinic=clinic, line=line,
                  org=org)
    terminal = state in ("DONE", "RECOVERED")
    token = None if terminal else "00000000-0000-4000-8000-0000000e0001"
    reply = "synthetic reply" if terminal else None
    out = w.as_role(inst, w.OWNER, _TOOL, (org, c, "tc-1", clinic, "0" * 64, state, token,
                                           reply, created, created))
    assert out["outcome"] == "success", out


NOW_H: Final = at(10_000)
EDGE: Final = 10_000 - HEALTH_THRESHOLD_S          # exactly 600 s before NOW_H
INSIDE: Final = EDGE + 0.000001                     # 599.999999 s before NOW_H


@pytest.mark.parametrize(("case", "expected"), [
    ("ending_at_600", (1, 0, 0)),
    ("ending_at_599_999999", (0, 0, 0)),
    ("pending_at_600", (0, 0, 1)),
    ("pending_at_599_999999", (0, 0, 0)),
    ("bound_old", (0, 0, 0)),
    ("ended_old", (0, 0, 0)),
    ("claimed_old", (0, 0, 0)),
    ("done_old", (0, 0, 0)),
    ("recovered_old", (0, 0, 0)),
])
def test_vbc_h3_health_boundaries(install: w.VbcInstall, case: str,
                                  expected: tuple[int, int, int]) -> None:
    """H3. One fresh install per row; the row's own fixture, then one health read."""
    old = at(0)
    if case.startswith("ending_at"):
        t = EDGE if case.endswith("600") else INSIDE
        _owner_insert(install, w.new_call(), "ENDING", updated=at(t), forged=None)
    elif case.startswith("pending_at"):
        t = EDGE if case.endswith("600") else INSIDE
        _tool(install, "RECOVERY_PENDING", at(t))
    elif case == "bound_old":
        _owner_insert(install, w.new_call(), "BOUND", updated=old, forged=None)
    elif case == "ended_old":
        _owner_insert(install, w.new_call(), "ENDED", updated=old, forged=None)
    else:
        _tool(install, case.removesuffix("_old").upper(), old)
    ending, unknown, pending = expected
    expect_health(install, NOW_H, ending=ending, unknown=unknown, pending=pending)


def _null_age_ending(inst: Any, call_id: str, *, clinic: str = v.CLINIC_A,
                     line: str = w.LINE_A1) -> None:
    """FIXTURE (the declared historical-row technique, as H2d): an ENDING row with a NULL
    `ending_since`, written with the trigger disabled for that insert as haloflow_migrator, then
    re-enabled. The row's clinic, state and NULL age are verified before any health read."""
    table = f'"{inst.schema}".m05_vbc_calls'
    for stmt, params in (
            (f"ALTER TABLE {table} DISABLE TRIGGER {ENDING_SINCE_TRIGGER}", ()),
            (_INSERT, (w.ORG, call_id, w.ASSIST_A1, line, clinic, "ENDING", "disconnect",
                       None, None, w.NOW, w.NOW, w.NOW)),
            (f"ALTER TABLE {table} ENABLE TRIGGER {ENDING_SINCE_TRIGGER}", ())):
        out = w.as_role(inst, "haloflow_migrator", stmt, params)
        assert out["outcome"] == "success", (stmt, out)
    rows = v.q(inst, "SELECT clinic_id, state, ending_since FROM {schema}.m05_vbc_calls"
               " WHERE provider = 'vapi' AND org_id = %s AND call_id = %s", (w.ORG, call_id))
    assert rows == [(clinic, "ENDING", None)], rows


def test_vbc_h3s_health_is_scoped_to_provider_org_and_clinic(install: w.VbcInstall) -> None:
    """H3s. Aged rows of clinic B and of another org are not counted for clinic A of ORG; each
    scope then sees exactly its own rows. H-F2 (Codex a84466aa): clinic B of the SAME org also
    holds an ENDING row with a NULL `ending_since`, so a health body without the clinic predicate
    on `ending_since_unknown` reports 1 for clinic A (killed at the first read), and clinic B's own
    read is its positive control (unknown = 1)."""
    _owner_insert(install, w.new_call(), "ENDING", updated=at(0), forged=None,
                  clinic=v.CLINIC_B, line=LINE_B1)
    _tool(install, "RECOVERY_PENDING", at(0), clinic=v.CLINIC_B, line=LINE_B1)
    _null_age_ending(install, w.new_call(), clinic=v.CLINIC_B, line=LINE_B1)
    _owner_insert(install, w.new_call(), "ENDING", updated=at(0), forged=None, org=ORG_OTHER)
    expect_health(install, NOW_H, ending=0, unknown=0, pending=0)
    expect_health(install, NOW_H, ending=1, unknown=1, pending=1, clinic=v.CLINIC_B)
    expect_health(install, NOW_H, ending=1, unknown=0, pending=0, org=ORG_OTHER)


# --- H3c / H3d (H-F1): the age clocks are ending_since and created_at, never updated_at --------

def _clocks(inst: Any, call_id: str) -> tuple[datetime, datetime, datetime]:
    (created, since, updated), = v.q(
        inst, "SELECT created_at, ending_since, updated_at FROM {schema}.m05_vbc_calls"
        " WHERE provider = 'vapi' AND org_id = %s AND call_id = %s", (w.ORG, call_id))
    return created, since, updated


@pytest.mark.parametrize(("now_s", "expected"), [
    (100 + HEALTH_THRESHOLD_S, 1), (100 + HEALTH_THRESHOLD_S - 0.000001, 0)],
    ids=["600s_after_transition", "599_999999s_after_transition"])
def test_vbc_h3c_ending_age_is_the_first_transition_not_created_or_updated(
        install: w.VbcInstall, now_s: float, expected: int) -> None:
    """H3c (H-F1). A real ENDING transition at T0+100 on a binding created at T0, then two real
    retries (T0+300, T0+500) move `updated_at`. The three clocks differ (asserted). Health
    counts the row exactly 600 s after the TRANSITION and not 1 us earlier. Kills: age from
    `updated_at` (age 200 s at the first row -> 0, expected 1); age from `created_at` (age
    699.999999 s at the second row -> 1, expected 0)."""
    c = w.new_call()
    w.seed_binding(install, c)
    assert _begin(install, c, "status", at(100))["outcome"] in ("BEGUN", "TAKEN")
    for t in (300, 500):
        ok(w.gw(install, "end_attempt", {"provider": "vapi", "org_id": w.ORG,
                                         "clinic_id": v.CLINIC_A, "now": at(t), "call_id": c}))
    created, since, updated = _clocks(install, c)
    assert (created, since, updated) == (T0, T0 + timedelta(seconds=100),
                                         T0 + timedelta(seconds=500)), (created, since, updated)
    expect_health(install, at(now_s), ending=expected, unknown=0, pending=0)


_PENDING_LEASED: Final = (
    "INSERT INTO {schema}.m05_vbc_tool_calls (provider, org_id, call_id, tool_call_id, clinic_id,"
    " digest, tool_name, state, claim_token, lease_until, created_at, updated_at) VALUES ('vapi',"
    " %s, %s, 'tc-1', %s, %s, 'lookup', 'RECOVERY_PENDING', gen_random_uuid(), %s, %s, %s)")


@pytest.mark.parametrize(("now_s", "expected"), [
    (HEALTH_THRESHOLD_S, 1), (HEALTH_THRESHOLD_S - 0.000001, 0)],
    ids=["600s_after_created", "599_999999s_after_created"])
def test_vbc_h3d_pending_age_is_created_at_after_a_real_recovery_retry(
        install: w.VbcInstall, now_s: float, expected: int) -> None:
    """H3d (H-F1). A RECOVERY_PENDING row created at T0 with an expired recovery lease (T0+30)
    is retried by the REAL claim sweep at T0+500 (new token, new lease, `updated_at` = T0+500;
    asserted). Health counts it exactly 600 s after `created_at` and not 1 us earlier. Kills: age
    from `updated_at` (age 100 s at the first row -> 0, expected 1)."""
    c = w.new_call()
    _owner_insert(install, c, "BOUND", updated=w.NOW, forged=None)
    out = w.as_role(install, w.OWNER, _PENDING_LEASED, (w.ORG, c, v.CLINIC_A, "0" * 64, at(30),
                                                        at(0), at(0)))
    assert out["outcome"] == "success", out
    swept = ok(w.gw(install, "claim", {"provider": "vapi", "org_id": w.ORG,
                                       "clinic_id": v.CLINIC_A, "now": at(500), "sweep": True}))
    assert swept["outcome"] == "RECOVER" and swept["tool_call_id"] == "tc-1", swept
    (state, created, updated), = v.q(
        install, "SELECT state, created_at, updated_at FROM {schema}.m05_vbc_tool_calls"
        " WHERE provider = 'vapi' AND org_id = %s AND call_id = %s", (w.ORG, c))
    assert (state, created, updated) == ("RECOVERY_PENDING", T0, T0 + timedelta(seconds=500)), \
        (state, created, updated)
    expect_health(install, at(now_s), ending=0, unknown=0, pending=expected)


# --- H4: forward upgrade t252 -> t254 keeps unknown history visible ----------------------------

def test_vbc_h4_upgrade_keeps_pre_existing_ending_rows_unknown(install252: w.VbcInstall) -> None:
    c = w.new_call()
    w.seed_binding(install252, c, state="ENDING", end_kind="disconnect", end_attempts=1)
    assert w.h.recorded_version(install252) == VBC_TARGET
    w.upgrade_to_ops(install252)                                       # step 1: upgrade
    assert w.h.recorded_version(install252) == VBC_OPS_TARGET
    assert call_row(install252, c)["ending_since"] is None             # step 2: NULL kept
    ok(w.gw(install252, "end_attempt", {"provider": "vapi", "org_id": w.ORG,
                                        "clinic_id": v.CLINIC_A, "now": at(120),
                                        "call_id": c}))
    assert call_row(install252, c)["ending_since"] is None             # step 3: retry keeps
    expect_health(install252, at(120), ending=0, unknown=1, pending=0)  # step 4: visible


# --- H5: authority and shape -------------------------------------------------------------------

def test_vbc_h5a_health_grants_and_shape(install: w.VbcInstall) -> None:
    """H5a. PASSES at red by design: the skeleton carries the final grants and volatility."""
    fn = f"{install.schema}.{HEALTH_GATEWAY}(jsonb)"
    rows = v.q(install, "SELECT p.provolatile, p.prosecdef FROM pg_catalog.pg_proc p"
               " JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace"
               " WHERE n.nspname = %s AND p.proname = %s", (install.schema, HEALTH_GATEWAY))
    assert rows == [("s", True)], rows
    for role, allowed in (("haloflow_runtime", True), (CONTROLLED_ROLE, False),
                          ("public", False)):
        got = v.q(install, "SELECT pg_catalog.has_function_privilege(%s, %s, 'EXECUTE')",
                  (role, fn))
        assert got == [(allowed,)], (role, got)


def test_vbc_h5b_health_runs_inside_a_read_only_transaction(install: w.VbcInstall) -> None:
    """H5b. The runtime calls t254 inside a READ ONLY transaction and gets a result (a write
    would raise 25006)."""
    statement = sql.SQL("SELECT {}.{}(%s::jsonb)").format(
        sql.Identifier(install.schema), sql.Identifier(HEALTH_GATEWAY))
    import json

    import psycopg
    import sa_support as sa

    with psycopg.connect(install.ids.logins[sa.RUNTIME], autocommit=True) as conn:
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(sa.RUNTIME)))
        with conn.transaction():
            conn.execute("SET TRANSACTION READ ONLY")
            conn.execute("SELECT set_config('app.tenant_id', %s, true)", (install.tenant_id,))
            row = conn.execute(statement, (json.dumps(
                {"provider": "vapi", "org_id": w.ORG, "clinic_id": v.CLINIC_A,
                 "now": NOW_H}),)).fetchone()
    assert row is not None and isinstance(row[0], dict), row
    assert set(row[0]) == set(HEALTH_KEYS), row
