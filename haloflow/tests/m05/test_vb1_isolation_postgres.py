"""VB1 clinic isolation at the GATEWAY boundary (T27, R14) and the clinic-consistency schema
(C3), on a REAL t238 tenant with an owner-built valid world in clinics A and B.

Governing: v1r5 3.3 / R14; structure correction C3/C4; Codex CP0 review F1 (actual ids, valid
workers and leases; own-clinic positive plus otherwise-identical foreign negative; specified
refusal; no row changes; second-tenant control in addition to same-tenant A/B).

Command contract: `haloflow.m05.vb_commands` (frozen at CP0). Refusal: P0002 VB_NOT_FOUND.

CP0 classification:
- `test_vb1_t27_gateway_*`, `test_vb1_t27_null_target_*`, `test_vb1_t27_second_tenant_*`:
  SKELETON-BLOCKED. Deciding assertions: `w.assert_success`, `w.assert_not_found`, snapshot
  equality; each is shown live in `test_vb1_ctl_isolation_*` below.
- `test_vb1_c3_*` schema rows and `test_vb1_ctl_*`: (d)/(c) controls, pass at CP0.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import m02_support
import pytest
import vb1_support as v
import vb1_world as w

from haloflow.m05.vb_commands import COMMAND_KEYS
from haloflow.m05.vb_units import GATEWAY_NAMES

pytestmark = pytest.mark.postgres

DIRECTIONS = ((v.CLINIC_A, v.CLINIC_B), (v.CLINIC_B, v.CLINIC_A))


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[v.VB1Install]:
    yield from v.t238_install(request, m02_ids, m05_reset)


@pytest.fixture
def world(install: v.VB1Install) -> w.World:
    return w.build_world(install)


# --- T27 gateway matrix ------------------------------------------------------------------------


@pytest.mark.parametrize(("me", "them"), DIRECTIONS, ids=["A_to_B", "B_to_A"])
@pytest.mark.parametrize("gateway", w.TARGETED)
def test_vb1_t27_gateway_refuses_foreign_ids_and_changes_nothing(
        install: v.VB1Install, world: w.World, gateway: str, me: str, them: str) -> None:
    name = gateway.removeprefix("m05_vb_")
    # own-clinic positive (rolled back): the same command shape succeeds on own ids
    w.assert_success(v.gw(install, name, w.command(world, gateway, me), rollback=True))
    before = {c: w.snapshot(install, c) for c in (me, them)}
    # otherwise identical command, committed, aimed at the other clinic's ids
    w.assert_not_found(v.gw(install, name, w.command(world, gateway, me, target=them)))
    after = {c: w.snapshot(install, c) for c in (me, them)}
    assert after[them] == before[them], f"{gateway} changed a row of {them}"
    assert after[me] == before[me], f"{gateway} changed a row of {me} on a refused call"


#: v1r2 (Codex CP0 v1r1 R5): LR one-field mutations of a VALID own command. Each pairs the own
#: clinic and otherwise valid ids with exactly one wrong relationship field.
_LR_MUTATIONS = {
    "own_clinic_other_session": lambda wd, me: {"session_id": wd.clinics[me].sessions["ver"]},
    "foreign_session_own_op": lambda wd, me: {
        "session_id": wd.clinics[wd.other(me)].sessions["term"]},
    "non_origin_worker": lambda wd, me: {"worker_id": "w2"},
}


@pytest.mark.parametrize(("me", "them"), DIRECTIONS, ids=["A_to_B", "B_to_A"])
@pytest.mark.parametrize("mutation", list(_LR_MUTATIONS))
def test_vb1_t27_lr_relationship_and_origin_worker(install: v.VB1Install, world: w.World,
                                                   mutation: str, me: str, them: str) -> None:
    """LR scopes by the op's session and origin worker, not only by op.clinic: one-field
    mutations (same-clinic other session; foreign session with the own op; non-origin worker)
    are each refused P0002 VB_NOT_FOUND and change no operation, session, observation or item
    of either clinic; the unmutated own command succeeds (rolled back first)."""
    own = w.command(world, "m05_vb_late_receive", me)
    w.assert_success(v.gw(install, "late_receive", own, rollback=True))
    before = {c: w.snapshot(install, c) for c in (me, them)}
    bad = {**own, **_LR_MUTATIONS[mutation](world, me)}
    changed = [k for k in own if own[k] != bad[k]]
    assert len(changed) == 1, (mutation, changed)
    w.assert_not_found(v.gw(install, "late_receive", bad))
    assert {c: w.snapshot(install, c) for c in (me, them)} == before, f"{mutation} changed rows"
    w.assert_success(v.gw(install, "late_receive", own))  # still valid after the refusal


@pytest.mark.parametrize(("gateway", "key"), [("m05_vb_recover_claim", "op_id"),
                                              ("m05_vb_sweep_abandon", "session_id"),
                                              ("m05_vb_sweep_handoff", "session_id"),
                                              ("m05_vb_late_claim", "obs_id")])
def test_vb1_t27_null_target_selects_only_own_clinic(install: v.VB1Install, world: w.World,
                                                     gateway: str, key: str) -> None:
    """A null target picks the next candidate in clinic_id only: clinic A's calls claim clinic
    A's candidate(s) (A's rows change), then drain; clinic B's equally eligible candidate is
    neither returned (its ids never appear in a result) nor changed. v1r2 adds LP-claim (R5):
    each clinic's free PENDING observation on a terminal op is eligible."""
    import json

    name = gateway.removeprefix("m05_vb_")
    b = world.clinics[v.CLINIC_B]
    b_ids = {*b.sessions.values(), *b.ops.values(), *b.offers.values(), b.obs_free,
             b.obs_leased, b.item}
    before_a, before_b = w.snapshot(install, v.CLINIC_A), w.snapshot(install, v.CLINIC_B)
    for _ in range(3):  # drain every clinic A candidate
        value = w.assert_success(v.gw(install, name, {**w.command(world, gateway, v.CLINIC_A),
                                                      key: None}))
        leaked = sorted(i for i in b_ids if i in json.dumps(value))
        assert not leaked, f"{gateway} returned clinic B ids {leaked}"
    assert w.snapshot(install, v.CLINIC_A) != before_a, f"{gateway} claimed no own candidate"
    assert w.snapshot(install, v.CLINIC_B) == before_b, f"{gateway} reached clinic B"
    if gateway == "m05_vb_late_claim":
        a = world.clinics[v.CLINIC_A]
        assert v.q(install, "SELECT lease_owner, attempts FROM {schema}.m05_vb_late_observations"
                   " WHERE obs_id = %s", (a.obs_free,)) == [("s1", 1)]
        assert v.q(install, "SELECT lease_owner, attempts FROM {schema}.m05_vb_late_observations"
                   " WHERE obs_id = %s", (b.obs_free,)) == [(None, 0)]
    w.assert_success(v.gw(install, name, w.command(world, gateway, v.CLINIC_B), rollback=True))


@pytest.mark.parametrize("gateway", ["m05_vb_late_lease_check", "m05_vb_late_finish"])
@pytest.mark.parametrize("case", ["other_worker", "lease_expired"])
def test_vb1_r5_stale_observation_lease_is_p0003(install: v.VB1Install, world: w.World,
                                                 gateway: str, case: str) -> None:
    """Direct gateway check for the observation stale-lease error (Codex CP0 v1r1 R5): on the
    observation leased to w1 until NOW+30 s, a call by another worker, or by w1 after the lease
    expired, is refused P0003 VB_STALE_LEASE and changes nothing; the own in-lease call
    succeeds (rolled back)."""
    from datetime import timedelta

    name = gateway.removeprefix("m05_vb_")
    own = w.command(world, gateway, v.CLINIC_A)
    w.assert_success(v.gw(install, name, own, rollback=True))
    before = w.snapshot(install, v.CLINIC_A)
    bad = ({**own, "worker_id": "w2"} if case == "other_worker"
           else {**own, "now": w.iso(w.NOW + timedelta(seconds=31))})
    w.assert_stale_lease(v.gw(install, name, bad))
    assert w.snapshot(install, v.CLINIC_A) == before


@pytest.fixture
def install2(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
             m05_reset: Any) -> Iterator[v.VB1Install]:
    yield from v.t238_install(request, m02_ids, m05_reset, label="tenant2")


def test_vb1_t27_second_tenant_ids_are_not_found(install: v.VB1Install, world: w.World,
                                                 install2: v.VB1Install) -> None:
    """C4 second-tenant control (in addition to, not instead of, same-tenant A/B): tenant 2's
    clinic A ids sent to tenant 1's gateways with clinic A identity are not found."""
    world2 = w.build_world(install2)
    w.assert_success(v.gw(install, "lease_check",
                          w.command(world, "m05_vb_lease_check", v.CLINIC_A), rollback=True))
    snaps = (w.snapshot(install, v.CLINIC_A), w.snapshot(install2, v.CLINIC_A))
    for gateway in w.TARGETED:
        out = v.gw(install, gateway.removeprefix("m05_vb_"),
                   w.command(world2, gateway, v.CLINIC_A))
        try:
            w.assert_not_found(out)
        except AssertionError as error:
            raise AssertionError(f"{gateway}: {error}") from None
    assert (w.snapshot(install, v.CLINIC_A), w.snapshot(install2, v.CLINIC_A)) == snaps


# --- C3 schema (positive controls at CP0) ------------------------------------------------------


def _insert(inst: Any, table: str, cols: dict[str, Any]) -> dict[str, Any]:
    names = ", ".join(cols)
    marks = ", ".join(["%s"] * len(cols))
    return v.as_role(inst, v.OWNER, f"INSERT INTO {{schema}}.{table} ({names}) VALUES ({marks})",
                     tuple(cols.values()))


def test_vb1_c3_items_must_match_session_clinic_and_operation(install: v.VB1Install,
                                                             world: w.World) -> None:
    a, b = world.clinics[v.CLINIC_A], world.clinics[v.CLINIC_B]
    base = {"item_id": None, "clinic_id": v.CLINIC_A, "session_id": a.sessions["term"],
            "reason": "retry_limit", "discriminator": "", "op_id": None, "created_at": w.NOW}
    bad = (
        {"clinic_id": v.CLINIC_B},                                   # clinic != session clinic
        {"op_id": b.ops["term"]},                                    # op of another clinic
        {"op_id": a.ops["book"]},                                    # op of another session
    )
    for change in bad:
        out = _insert(install, "m05_vb_items", {**base, "item_id": str(uuid.uuid4()), **change})
        assert (out["outcome"], out.get("sqlstate")) == ("error", "23503"), (change, out)
    ok = _insert(install, "m05_vb_items", {**base, "item_id": str(uuid.uuid4()),
                                           "op_id": a.ops["term"]})
    assert ok["outcome"] == "success", ok


def test_vb1_c3_offers_operations_observations_match_session_clinic(install: v.VB1Install,
                                                                   world: w.World) -> None:
    a, b = world.clinics[v.CLINIC_A], world.clinics[v.CLINIC_B]
    offer = {"offer_id": str(uuid.uuid4()), "clinic_id": v.CLINIC_B,
             "session_id": a.sessions["ver"], "handle_sha256": v.sha(uuid.uuid4().hex),
             "patient_ref": "P1", "visit_type_id": "VT-1", "provider_id": "PR-1",
             "department_id": "D-NY", "location_id": "L-1", "slot_ref": "SLOT-NY-0002",
             "start_utc": w.NOW, "end_utc": w.NOW.replace(hour=14), "time_zone": v.NY,
             "expires_at": w.NOW.replace(hour=14), "created_at": w.NOW}
    out = _insert(install, "m05_vb_offers", offer)
    assert (out["outcome"], out.get("sqlstate")) == ("error", "23503"), out
    assert _insert(install, "m05_vb_offers", {**offer, "clinic_id": v.CLINIC_A})["outcome"] \
        == "success"
    op = {"op_id": str(uuid.uuid4()), "clinic_id": v.CLINIC_A, "session_id": a.sessions["ver"],
          "client_op_id": "c3-op", "offer_id": b.offers["ver"], "state": "INTENT",
          "origin_worker": "w1", "canonical": "[]", "digest": "0" * 64,
          "op_ref": uuid.uuid4().hex, "created_at": w.NOW}
    out = _insert(install, "m05_vb_operations", op)  # offer of another session (and clinic)
    assert (out["outcome"], out.get("sqlstate")) == ("error", "23503"), out
    out = _insert(install, "m05_vb_operations", {**op, "offer_id": offer["offer_id"],
                                                 "clinic_id": v.CLINIC_B})
    assert (out["outcome"], out.get("sqlstate")) == ("error", "23503"), out
    assert _insert(install, "m05_vb_operations", {**op, "offer_id": offer["offer_id"]})[
        "outcome"] == "success"
    obs = {"obs_id": str(uuid.uuid4()), "clinic_id": v.CLINIC_B, "session_id": a.sessions["term"],
           "op_id": a.ops["term"], "kind": "UNKNOWN", "received_at": w.NOW, "status": "PENDING"}
    out = _insert(install, "m05_vb_late_observations", obs)
    assert (out["outcome"], out.get("sqlstate")) == ("error", "23503"), out
    assert _insert(install, "m05_vb_late_observations", {**obs, "clinic_id": v.CLINIC_A})[
        "outcome"] == "success"


# --- live controls for the deciding assertions above ------------------------------------------


def test_vb1_ctl_isolation_world_is_valid_and_commands_are_complete(install: v.VB1Install,
                                                                   world: w.World) -> None:
    """(d) the owner-built world satisfies every schema constraint (it committed), each
    gateway has a command with exactly the frozen keys, in both clinics and both directions."""
    assert set(COMMAND_KEYS) == {n for n, _t in GATEWAY_NAMES}
    for gateway in COMMAND_KEYS:
        for me, them in DIRECTIONS:
            assert tuple(w.command(world, gateway, me)) == COMMAND_KEYS[gateway]
            if gateway in w.TARGETED:
                own, foreign = w.command(world, gateway, me), w.command(world, gateway, me, them)
                assert own != foreign and set(own) == set(foreign)
    counts = v.q(install, "SELECT clinic_id, count(*) FROM {schema}.m05_vb_call_sessions"
                 " GROUP BY 1 ORDER BY 1")
    assert counts == [(v.CLINIC_A, 8), (v.CLINIC_B, 8)], counts
    v.assert_i7_everywhere(install)


def test_vb1_ctl_isolation_snapshot_detects_any_foreign_row_change(install: v.VB1Install,
                                                                  world: w.World) -> None:
    """(c) mutation control for the snapshot equality: one owner UPDATE of one clinic B row
    (in each of the five tables in turn) is detected; clinic A's snapshot is unaffected."""
    b = world.clinics[v.CLINIC_B]
    changes = (
        ("UPDATE {schema}.m05_vb_call_sessions SET last_activity_at = last_activity_at"
         " + interval '1 second' WHERE session_id = %s", b.sessions["ver"]),
        ("UPDATE {schema}.m05_vb_offers SET expires_at = expires_at + interval '1 second'"
         " WHERE offer_id = %s", b.offers["ver"]),
        ("UPDATE {schema}.m05_vb_operations SET lease_until = lease_until"
         " + interval '1 second' WHERE op_id = %s", b.ops["book"]),
        ("UPDATE {schema}.m05_vb_late_observations SET attempts = attempts + 1"
         " WHERE obs_id = %s", b.obs_free),
    )
    for statement, key in changes:
        before_a, before_b = w.snapshot(install, v.CLINIC_A), w.snapshot(install, v.CLINIC_B)
        assert v.as_role(install, v.OWNER, statement, (key,))["outcome"] == "success"
        assert w.snapshot(install, v.CLINIC_B) != before_b, statement
        assert w.snapshot(install, v.CLINIC_A) == before_a, statement
    before_b = w.snapshot(install, v.CLINIC_B)
    with pytest.raises(AssertionError, match="23503"):  # clinic A item on a B session
        v.owner_insert_item(install, b.sessions["pend"], "staff_request")
    assert w.snapshot(install, v.CLINIC_B) == before_b


def test_vb1_ctl_isolation_refusal_and_success_matchers() -> None:
    """(c) the matchers accept only the specified outcome: skeleton, permission, other
    validation codes and a foreign-row success are all rejected."""
    w.assert_not_found({"outcome": "error", "sqlstate": "P0002", "message": "VB_NOT_FOUND"})
    for wrong in ({"outcome": "error", "sqlstate": "P0001", "message": "VB1 skeleton"},
                  {"outcome": "error", "sqlstate": "42501", "message": "permission denied"},
                  {"outcome": "error", "sqlstate": "P0002", "message": "VB_STALE_LEASE"},
                  {"outcome": "error", "sqlstate": "22023", "message": "VB_NOT_FOUND"},
                  {"outcome": "success", "value": {}}):
        with pytest.raises(AssertionError, match="expected scope refusal"):
            w.assert_not_found(wrong)
    w.assert_stale_lease({"outcome": "error", "sqlstate": "P0003", "message": "VB_STALE_LEASE"})
    for wrong in ({"outcome": "error", "sqlstate": "P0002", "message": "VB_NOT_FOUND"},
                  {"outcome": "error", "sqlstate": "P0003", "message": "VB_NOT_FOUND"},
                  {"outcome": "error", "sqlstate": "P0001", "message": "VB1 skeleton"},
                  {"outcome": "success", "value": {}}):
        with pytest.raises(AssertionError, match="expected stale-lease refusal"):
            w.assert_stale_lease(wrong)
    assert w.assert_success({"outcome": "success", "value": {"k": 1}}) == {"k": 1}
    for wrong in ({"outcome": "success", "value": None}, {"outcome": "error"}):
        with pytest.raises(AssertionError):
            w.assert_success(wrong)
