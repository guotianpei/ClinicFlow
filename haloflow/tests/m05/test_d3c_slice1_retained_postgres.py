"""D3c-1 on a RETAINED tenant upgraded t191 -> t205 (G02, G05g-upgrade; RED BY DESIGN).

Codex G01-G04: compare (a) pre-existing business state byte-for-byte, (b) the intentional
additions as an exact expected delta, (c) the installed-profile transitions and replacement
identities read from the ledger - separately. The baseline state carries slice-3 rows (one
settled v3 attempt, its budget row) AND one E5 `eligibility_doc_check` item, so the item-kind
CHECK replacement is exercised against a row the new list must still accept (F2).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import d3a_support as d
import d3b3_support as b3
import d3b_support as b
import d3c_support as c
import m02_support
import pytest
import sa_support as sa

pytestmark = pytest.mark.postgres

S1 = {"service_id": "S1", "category": "consult", "confirmed": True}
BUSINESS_TABLES = ("m05_av_attempts", "m05_av_retry_budget", "m05_av_staff_work",
                   "m05_av_evidence", "m05_av_assessments", "m05_av_current", "m05_av_obligations",
                   "m05_followup_items", "m05_followup_history", "m05_el_cases", "m05_intake_map")


@pytest.fixture
def retained(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
             m05_reset: Any) -> Iterator[c.BaselineInstall]:
    yield from c.module_install_baseline(request, m02_ids, m05_reset,
                                         f"d3c1ru:{request.node.name}")


def at(seconds: float) -> str:
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=seconds)
    return base.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def owner_conn(inst: Any) -> Any:
    """A connection acting as the M05 owner (the t133 doc-raise gateway is owner-only)."""
    import psycopg

    conn = psycopg.connect(inst.ids.admin)
    conn.execute("SET ROLE haloflow_m05_owner")
    conn.commit()
    return conn


def raise_doc(inst: Any, event_id: str) -> dict[str, Any]:
    """One E5 `eligibility_doc_check` item for a case event, through the owner-only t133
    gateway inside one transaction (the tenant setting is transaction-local)."""
    with owner_conn(inst) as conn, conn.transaction():
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (inst.tenant_id,))
        (row,) = conn.execute(
            f"SELECT {inst.schema}.m05_el_doc_raise(jsonb_build_object('event_id', %s::uuid))",
            (event_id,)).fetchone()
    return dict(row)


def recorded(inst: Any) -> tuple[str, int]:
    (row,) = d.q(inst, "SELECT lifecycle_state, schema_version FROM shared.tenants"
                 " WHERE tenant_id = %s", (inst.tenant_id,))
    return str(row[0]), int(row[1])


def snapshot(inst: Any) -> dict[str, list[str]]:
    """Every business row as its text, per table, ordered (the byte-for-byte oracle)."""
    out: dict[str, list[str]] = {}
    for table in BUSINESS_TABLES:
        rows = d.q(inst, "SELECT row_to_json(t)::text FROM {s}." + table + " t ORDER BY 1")
        out[table] = [str(r[0]) for r in rows]
    return out


def baseline_state(inst: Any) -> tuple[str, str]:
    """Slice-3 state through supported calls (one settled v3 attempt on N) plus one E5 doc
    item through the E3a case flow; returns (appointment ref, doc item id)."""
    import el3a_support as e3

    inst = d.ready(inst)
    d.set_policy(inst, c.policy_bundle(("M", "N")))
    assert d.outcome(b3.route_all(inst)) == "applied"
    ref, _pt, _rev = d.appointment(inst, days=3, member_id=c.MEMBER_ID)
    assert d.outcome(d.services_put(inst, ref, 1, [S1])) == "applied"
    d.sync(inst, ref)
    assert d.outcome(d.reassess(inst, ref, at(-5))) == "published"
    payer = b3.SimPayer3()
    assert asyncio.run(b.run_once(inst, payer, ref, b3.key_of(inst, ref, "N"), d.W1)) == "settled"
    # the E5 item: an E3a manual case event, raised through the owner-only t133 gateway
    cref, _ = e3.manual(inst, datetime.now(UTC) + timedelta(days=2))
    e3.drain(inst)
    (event_id,) = d.q(inst, "SELECT event_id::text FROM {s}.m05_el_case_events WHERE"
                      " appointment_ref = %s ORDER BY seq LIMIT 1", (cref,))[0]
    item = str(raise_doc(inst, event_id)["item_id"])
    (kind,) = d.q(inst, "SELECT item_kind FROM {s}.m05_followup_items WHERE item_id = %s",
                  (item,))[0]
    assert kind == "eligibility_doc_check"
    return ref, item


def upgrade(inst: Any) -> int:
    """t191 -> t205 through M01's runner and upgrader (the recorded version advances only
    after installed-state verification)."""
    from staff_support import staff_manifest

    from haloflow.m01.provisioning import TenantMigrationRunner
    from haloflow.m01.provisioning.upgrader import TenantUpgrader, UpgradeRequest

    registry = c.d3c_registry()
    target = int(registry.target_version)
    assert target == c.D3C_TARGET, target
    assert recorded(inst) == ("active", c.BASELINE_TARGET)
    migrator = m02_support._connection_factory(inst.ids.logins[sa.MIGRATOR])  # noqa: SLF001
    runner = TenantMigrationRunner(migrator, registry, manifest=staff_manifest())
    asyncio.run(runner.apply(tenant_id=inst.tenant_id, schema_key=inst.schema))
    assert recorded(inst) == ("active", c.BASELINE_TARGET)        # not yet advanced
    upgrader = TenantUpgrader(
        m02_support._connection_factory(inst.ids.logins["haloflow_provisioner"]),  # noqa: SLF001
        migrator, runner, supported_schema_versions=c.d3c_supported(),
        manifest=staff_manifest())
    outcome = asyncio.run(upgrader.upgrade(UpgradeRequest(
        tenant_id=inst.tenant_id, schema_key=inst.schema, actor_id="d3c1-retained",
        execution_id=uuid.uuid4())))
    assert (outcome.from_version, outcome.to_version, outcome.published) == (
        c.BASELINE_TARGET, target, True)
    assert recorded(inst) == ("active", target)
    # GREEN (disclosed): the upgraded tenant's runtimes (the E3a drain of G05g-upgrade) now
    # compose the D3c registry, catalogue and target - the install object follows the tenant
    inst.runtime_target = target
    inst.runtime_registry = c.d3c_registry
    inst.runtime_catalog = c.d3c_catalog
    return target


def test_g02_upgrade_preserves_business_state_and_adds_exactly_the_delta(
        retained: c.BaselineInstall) -> None:
    inst = retained
    ref, doc_item = baseline_state(inst)
    before = snapshot(inst)
    ledger_before = b3.ledger(inst)
    assert max(ledger_before).startswith("t191_"), max(ledger_before)
    settings_before = d.q(inst, "SELECT count(*) FROM information_schema.columns WHERE"
                          " table_schema = %s AND table_name = 'm05_av_settings'",
                          (inst.schema,))[0][0]
    outcome_rows_before = int(d.q(inst, "SELECT count(*) FROM {s}.m05_outcome_kinds")[0][0])
    target = upgrade(inst)
    # (a) pre-existing business state byte-for-byte
    assert snapshot(inst) == before
    # (b) the intentional additions, exactly
    assert c.settings(inst)["inconclusive_cap"] == 2
    assert d.q(inst, "SELECT count(*) FROM information_schema.columns WHERE table_schema = %s"
               " AND table_name = 'm05_av_settings'", (inst.schema,))[0][0] == settings_before + 2
    outcome_rows = int(d.q(inst, "SELECT count(*) FROM {s}.m05_outcome_kinds")[0][0])
    assert outcome_rows == outcome_rows_before + 12
    # GREEN (disclosed): the migration adds the event types INACTIVE (the E3a t118 precedent);
    # the D3c TEST profile activates them on D3c-provisioned tenants, never in an upgrade
    events = c.event_type_states(inst, [c.EVENT_OPENED, c.EVENT_STAFF_ACTION])
    assert events == {c.EVENT_OPENED: False, c.EVENT_STAFF_ACTION: False}
    for table in c.PRIVATE_TABLES:
        assert int(d.q(inst, "SELECT count(*) FROM {s}." + table)[0][0]) == 0
    # the CHECKs accept both the old E5 row and the new kinds
    for name in ("m05_intake_map_item_kind_check", "m05_followup_items_item_kind_check"):
        definition = c.check_constraint(inst, name)
        assert "eligibility_doc_check" in definition and all(k in definition for k in c.AV_KINDS)
    (kind,) = d.q(inst, "SELECT item_kind FROM {s}.m05_followup_items WHERE item_id = %s",
                  (doc_item,))[0]
    assert kind == "eligibility_doc_check"
    # (c) ledger: unchanged checksums for t001..t191, exactly t192..t205 added; REPLACED
    # identities recorded for the six replaced functions and the three constraints
    after = b3.ledger(inst)
    assert {k: v for k, v in after.items() if k in ledger_before} == ledger_before
    added = sorted(set(after) - set(ledger_before))
    assert [int(k[1:4]) for k in added] == list(range(c.BASELINE_TARGET + 1, target + 1)), added
    from haloflow.m05.av_staff_units import D3C_REPLACED  # (identity, transition) pins
    replaced = {name for name, _transition in D3C_REPLACED}
    # GREEN (disclosed): typed gateway bodies are verified against their own declaration at
    # every upgrade, so no gateway body is replaced; the replaced identities are the helpers
    # the frozen gateways call (`av_eligibility_scope`, `av_request`, `av_current_context`)
    # and the three item-kind CHECK constraints
    assert replaced == {"av_eligibility_scope", "av_request", "av_current_context",
                        "m05_intake_map_item_kind_check", "m05_followup_items_item_kind_check",
                        "m05_outcome_kinds_item_kind_check"}
    assert all(c.BASELINE_TARGET < t <= target for _n, t in D3C_REPLACED), D3C_REPLACED
    (row,) = d.q(inst, "SELECT prior_state, new_state, reason_code FROM shared.tenant_state_history"
                 " WHERE tenant_id = %s ORDER BY event_id DESC LIMIT 1", (inst.tenant_id,))
    assert tuple(row) == ("active", "active", "tenant_upgraded")
    # the retained v3 attempt is still claimable/joinable state, not disturbed (slice-3 pin)
    assert len(b.attempts_of(inst, ref)) == 1


def test_g05g_e5_creation_still_works_after_upgrade_and_not_through_the_gateway(
        retained: c.BaselineInstall) -> None:
    import el3a_support as e3

    inst = retained
    _ref, _doc = baseline_state(inst)
    upgrade(inst)
    cref, _ = e3.manual(inst, datetime.now(UTC) + timedelta(days=3))
    e3.drain(inst)
    (event_id,) = d.q(inst, "SELECT event_id::text FROM {s}.m05_el_case_events WHERE"
                      " appointment_ref = %s ORDER BY seq LIMIT 1", (cref,))[0]
    assert raise_doc(inst, event_id)["item_id"]
    assert c.code_of(lambda: c.create_item(inst, event_id, "eligibility_doc_check")
                     ) == "COMMAND_MALFORMED"
