"""SUPPLEMENTAL CP3 evidence (NOT a frozen VB1 test): design claude_vb1-cp3-design section 6 and
the Codex CP3 implementation pins (ALIGN b2b160b4). SYNTHETIC ONLY.

1. Offer-side T14 facts through the real service (the frozen combined T14 row stays blocked
   until CP5): spring offset, both fold instants with their offsets, D-AZ without DST. No book.
2. SQL/Python R6 rule agreement: the authoritative predicate inside m05_vb_offer_mint (one
   offer per call, observed as minted / dropped) against `vb_booking.rule_allows`, over lead and
   horizon equality and neighbours, open-hours boundaries, both fold instants, malformed and
   missing rule keys, and an invalid zone, with the database session TimeZone UTC and
   America/New_York and Pacific/Auckland. Both sides must agree on every case, and the valid
   rules must produce both outcomes (not vacuous).
3. Configuration read point: a rule change committed between LOOKUP and mint (during the
   adapter search) is observed by the mint (the offer is dropped, OFFERS is empty).
4. Direct m05_vb_book_intent probes (the Python shape checks cannot hide a missing SQL check):
   every canonical element substituted, malformed canonical forms, digest mismatch, a consumed,
   expired, foreign-session or other-patient offer -> OFFER_INVALID; a rule narrowed after the
   mint -> RULE_FAILED; OFFER_INVALID precedes RULE_FAILED; every refusal writes nothing; the
   valid control is the B1 claim (CP4 evolution of the CP3-time skeleton control).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
import sa_support as sa
import test_vb1_postgres as base
import vb1_support as v
import vb1_world as w
from psycopg import sql

install, sim, clock, svc = base.install, base.sim, base.clock, base.svc
body, run, verified = base.body, base.run, base.verified

pytestmark = pytest.mark.postgres


@pytest.fixture
def world(install: v.VB1Install) -> w.World:
    return w.build_world(install)


def gw_tz(inst: Any, name: str, command: dict[str, Any], tz: str) -> dict[str, Any]:
    """`v.gw` with the database session TimeZone set to `tz` first."""
    statement = sql.SQL("SELECT {}.{}(%s::jsonb)").format(
        sql.Identifier(inst.schema), sql.Identifier(f"m05_vb_{name}"))
    with psycopg.connect(inst.ids.logins[sa.RUNTIME], autocommit=True) as conn:
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(sa.RUNTIME)))
        conn.execute(sql.SQL("SET TimeZone = {}").format(sql.Literal(tz)))
        try:
            with conn.transaction():
                conn.execute("SELECT set_config('app.tenant_id', %s, true)", (inst.tenant_id,))
                row = conn.execute(statement, (json.dumps(command),)).fetchone()
            return {"outcome": "success", "value": None if row is None else row[0]}
        except psycopg.Error as error:
            return {"outcome": "error", "sqlstate": error.sqlstate,
                    "message": error.diag.message_primary}


def _set_rules(inst: Any, rules: dict[str, Any]) -> None:
    v.admin(inst, "UPDATE {schema}.m05_vb_clinic_bindings SET rules = '"
            + json.dumps(rules).replace("'", "''") + f"'::jsonb WHERE clinic_id = '{v.CLINIC_A}'")


def _set_binding(inst: Any, binding: dict[str, Any]) -> None:
    v.admin(inst, "UPDATE {schema}.m05_vb_clinic_bindings SET binding = '"
            + json.dumps(binding).replace("'", "''")
            + f"'::jsonb WHERE clinic_id = '{v.CLINIC_A}'")


# --- 1. offer-side T14 facts -------------------------------------------------------------------


def test_vb1_cp3_offer_side_t14_facts(install: v.VB1Install, svc: Any,
                                      clock: v.FakeClock) -> None:
    clock.now = clock.now.replace(month=3, day=1)
    v.admin(install, "UPDATE {schema}.m05_vb_clinic_bindings SET rules = jsonb_set(rules,"
            " '{open_hours,D-NY}', '[\"00:00\",\"23:59\"]')"
            f" WHERE clinic_id = '{v.CLINIC_A}'")

    async def go() -> list[dict[str, Any]]:
        sid = await verified(svc)
        return list(body(await svc.offers(v.auth(), sid, "VT-1", window_days=300))["offers"])

    offers = {o["slot_ref"]: o for o in run(go())}
    assert offers["SLOT-NY-SPRING"]["offset"] == "-04:00", offers["SLOT-NY-SPRING"]
    assert (offers["SLOT-NY-FOLD1"]["start_utc"], offers["SLOT-NY-FOLD1"]["offset"],
            offers["SLOT-NY-FOLD1"]["start_local"]) == (
        "2027-11-07T05:30:00Z", "-04:00", "2027-11-07T01:30:00-04:00")
    assert (offers["SLOT-NY-FOLD2"]["start_utc"], offers["SLOT-NY-FOLD2"]["offset"],
            offers["SLOT-NY-FOLD2"]["start_local"]) == (
        "2027-11-07T06:30:00Z", "-05:00", "2027-11-07T01:30:00-05:00")
    assert offers["SLOT-AZ-0001"]["offset"] == "-07:00"
    assert all("patient" not in json.dumps(o).lower() for o in offers.values())


# --- 2. SQL / Python agreement ------------------------------------------------------------------

_NOW = w.NOW  # 2027-03-15T13:00Z (EDT since 2027-03-14)
_BIND = {"departments": {"D-NY": v.NY, "D-AZ": v.AZ}, "visit_types": {"VT-1": "VVT-1"}}


def _instants() -> dict[str, datetime]:
    lead = _NOW + timedelta(minutes=60)
    horizon = _NOW + timedelta(days=400)
    return {
        "lead-1s": lead - timedelta(seconds=1), "lead": lead,
        "lead+1s": lead + timedelta(seconds=1),
        # 400 days later is 2028-04-18 13:00Z = 09:00 EDT: inside 08:00-17:00
        "horizon-1s": horizon - timedelta(seconds=1), "horizon": horizon,
        "horizon+1s": horizon + timedelta(seconds=1),
        "open-1min": datetime(2027, 3, 16, 11, 59, tzinfo=UTC),   # 07:59 EDT
        "open": datetime(2027, 3, 16, 12, 0, tzinfo=UTC),         # 08:00 EDT
        "close-1min": datetime(2027, 3, 16, 20, 59, tzinfo=UTC),  # 16:59 EDT
        "close": datetime(2027, 3, 16, 21, 0, tzinfo=UTC),        # 17:00 EDT
        "winter-open": datetime(2027, 12, 1, 13, 0, tzinfo=UTC),  # 08:00 EST
        "winter-before": datetime(2027, 12, 1, 12, 59, tzinfo=UTC),  # 07:59 EST
        "fold1": datetime(2027, 11, 7, 5, 30, tzinfo=UTC),        # 01:30 EDT
        "fold2": datetime(2027, 11, 7, 6, 30, tzinfo=UTC),        # 01:30 EST
    }


_VALID = dict(v.RULES_A)
_RULESETS: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {
    "valid": (_VALID, _BIND),
    "ny-all-day": ({**_VALID, "open_hours": {**_VALID["open_hours"], "D-NY": ["00:00", "23:59"]}},
                   _BIND),
    "lead-string": ({**_VALID, "lead_time_minutes": "60"}, _BIND),
    "lead-fraction": ({**_VALID, "lead_time_minutes": 60.5}, _BIND),
    "lead-negative": ({**_VALID, "lead_time_minutes": -1}, _BIND),
    "lead-bool": ({**_VALID, "lead_time_minutes": True}, _BIND),
    "horizon-null": ({**_VALID, "horizon_days": None}, _BIND),
    "horizon-too-big": ({**_VALID, "horizon_days": 10000}, _BIND),
    "horizon-missing": ({k: x for k, x in _VALID.items() if k != "horizon_days"}, _BIND),
    "providers-not-list": ({**_VALID, "eligible_providers": "PR-1"}, _BIND),
    "providers-non-string": ({**_VALID, "eligible_providers": ["PR-1", 7]}, _BIND),
    "departments-missing": ({k: x for k, x in _VALID.items() if k != "departments"}, _BIND),
    "locations-null": ({**_VALID, "locations": None}, _BIND),
    "hours-missing-dept": ({**_VALID, "open_hours": {"D-AZ": ["08:00", "17:00"]}}, _BIND),
    "hours-not-object": ({**_VALID, "open_hours": [["08:00", "17:00"]]}, _BIND),
    "hours-one-digit": ({**_VALID, "open_hours": {"D-NY": ["8:00", "17:00"]}}, _BIND),
    "hours-three": ({**_VALID, "open_hours": {"D-NY": ["08:00", "12:00", "17:00"]}}, _BIND),
    "hours-24": ({**_VALID, "open_hours": {"D-NY": ["08:00", "24:00"]}}, _BIND),
    "hours-trailing-newline": ({**_VALID, "open_hours": {"D-NY": ["08:00\n", "17:00"]}}, _BIND),
    "zone-invalid": (_VALID, {**_BIND, "departments": {"D-NY": "Not/AZone", "D-AZ": v.AZ}}),
    "rules-empty": ({}, _BIND),
}


def _python(rules: dict[str, Any], binding: dict[str, Any], start: datetime) -> bool:
    # imported here, not at module level, so the file collects on the pre-CP3 source and its
    # database rows run there (Codex CP3 F1: a baseline must execute test bodies)
    from haloflow.m05.vb_booking import rule_allows

    return rule_allows(rules, dict(binding["departments"]), "PR-1", "D-NY", "L-1", start, _NOW)


@pytest.mark.parametrize("tz", ["UTC", "America/New_York", "Pacific/Auckland"])
def test_vb1_cp3_sql_and_python_rule_predicates_agree(install: v.VB1Install, world: w.World,
                                                      tz: str) -> None:
    sid = world.clinics[v.CLINIC_A].sessions["ver"]
    disagreements, valid_outcomes = [], set()
    for rname, (rules, binding) in _RULESETS.items():
        _set_rules(install, rules)
        _set_binding(install, binding)
        zone = binding["departments"]["D-NY"]
        for iname, start in _instants().items():
            handle = uuid.uuid4().hex
            spec = {"handle_sha256": v.sha(handle), "slot_ref": f"AGREE-{iname}",
                    "provider_id": "PR-1", "department_id": "D-NY", "location_id": "L-1",
                    "start_utc": w.iso(start), "end_utc": w.iso(start + timedelta(minutes=30)),
                    "time_zone": zone}
            cmd = {**w.command(world, "m05_vb_offer_mint", v.CLINIC_A), "session_id": sid,
                   "offers": [spec]}
            value = w.assert_success(gw_tz(install, "offer_mint", cmd, tz))
            assert value["outcome"] == "MINTED", value
            sql_ok = value["minted"] == [v.sha(handle)]
            py_ok = _python(rules, binding, start)
            if rname == "valid":
                valid_outcomes.add(py_ok)
            if sql_ok != py_ok:
                disagreements.append((rname, iname, sql_ok, py_ok))
    assert disagreements == [], disagreements
    assert valid_outcomes == {True, False}  # the boundaries discriminate on valid rules


def test_vb1_cp3_valid_rule_boundaries_are_exact(install: v.VB1Install) -> None:
    """The expected truth table on the valid rules (inclusive lead/horizon, half-open hours),
    independent of either implementation's agreement."""
    want = {"lead-1s": False, "lead": True, "lead+1s": True, "horizon-1s": True,
            "horizon": True, "horizon+1s": False, "open-1min": False, "open": True,
            "close-1min": True, "close": False, "winter-open": True, "winter-before": False,
            "fold1": False, "fold2": False}
    got = {k: _python(_VALID, _BIND, t) for k, t in _instants().items()}
    assert got == want, got
    all_day = _RULESETS["ny-all-day"][0]
    assert _python(all_day, _BIND, _instants()["fold1"]) and \
        _python(all_day, _BIND, _instants()["fold2"])


# --- 3. configuration read point ----------------------------------------------------------------


def test_vb1_cp3_rule_change_between_lookup_and_mint_is_observed(install: v.VB1Install,
                                                                 svc: Any, sim: Any) -> None:
    orig = sim.search_open_slots

    async def search_then_narrow(*a: Any, **kw: Any) -> Any:
        found = await orig(*a, **kw)  # LOOKUP has read the old rules; now commit a change
        v.admin(install, "UPDATE {schema}.m05_vb_clinic_bindings SET rules = jsonb_set(rules,"
                f" '{{eligible_providers}}', '[\"PR-NOBODY\"]') WHERE clinic_id = '{v.CLINIC_A}'")
        return found

    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        sim.search_open_slots = search_then_narrow
        try:
            return sid, await svc.offers(v.auth(), sid, "VT-1")
        finally:
            sim.search_open_slots = orig

    sid, reply = run(go())
    assert body(reply) == {"kind": "OFFERS", "offers": []}, reply  # the mint saw the change
    assert v.q(install, "SELECT count(*) FROM {schema}.m05_vb_offers WHERE session_id = %s",
               (sid,)) == [(0,)]


# --- 4. direct book_intent probes ---------------------------------------------------------------

_ELEMENTS = ["version", "clinic", "session", "client_op", "handle", "patient", "visit_type",
             "provider", "department", "location", "slot", "start", "end"]


def _intent(world: w.World, elements: list[str] | None = None, *, canonical: str | None = None,
            digest: str | None = None, session_key: str = "ver") -> dict[str, Any]:
    me = world.clinics[v.CLINIC_A]
    fx, sid, handle = me.fx, me.sessions[session_key], me.handles[session_key]
    base_cmd = w.command(world, "m05_vb_book_intent", v.CLINIC_A)
    good = json.loads(w.canonical(fx, sid, "world-new-op", handle))
    text = canonical if canonical is not None else json.dumps(
        elements if elements is not None else good, ensure_ascii=True, separators=(",", ":"))
    return {**base_cmd, "session_id": sid, "handle_sha256": v.sha(handle), "canonical": text,
            "digest": digest if digest is not None else hashlib.sha256(text.encode()).hexdigest()}


def _good(world: w.World) -> list[str]:
    me = world.clinics[v.CLINIC_A]
    return list(json.loads(w.canonical(me.fx, me.sessions["ver"], "world-new-op",
                                       me.handles["ver"])))


def _snap(install: v.VB1Install) -> dict[str, Any]:
    return {c: w.snapshot(install, c) for c in (v.CLINIC_A, v.CLINIC_B)}


def _outcome(install: v.VB1Install, cmd: dict[str, Any]) -> str:
    out = v.gw(install, "book_intent", cmd)
    if out.get("outcome") == "error":
        return f"error {out.get('sqlstate')} {out.get('message')}"
    return str(w.assert_success(out).get("outcome"))


def test_vb1_cp3_book_intent_valid_control_is_claimed(install: v.VB1Install,
                                                      world: w.World) -> None:
    """CP4 evolution (Codex CP4 ALIGN 876985d6 pin; replaces the CP3-time control
    `..._valid_control_reaches_the_cp4_skeleton`): the valid request passing every R6 check is
    now the B1 claim: one INTENT operation, the offer consumed, the session BOOKING with both
    pointers on it; the other clinic is unchanged."""
    me = world.clinics[v.CLINIC_A]
    other = w.snapshot(install, v.CLINIC_B)
    out = v.gw(install, "book_intent", _intent(world))
    value = w.assert_success(out)
    assert value.get("outcome") == "CLAIMED", value
    op = str(value["op_id"])
    assert v.q(install, "SELECT state, client_op_id, offer_id::text FROM"
               " {schema}.m05_vb_operations WHERE session_id = %s",
               (me.sessions["ver"],)) == [("INTENT", "world-new-op", me.offers["ver"])]
    assert v.q(install, "SELECT consumed_by_op::text FROM {schema}.m05_vb_offers WHERE"
               " offer_id = %s", (me.offers["ver"],)) == [(op,)]
    row = v.session_row(install, me.sessions["ver"])
    assert (row["status"], row["active_op_id"], row["last_op_id"]) == ("BOOKING", op, op), row
    assert w.snapshot(install, v.CLINIC_B) == other


@pytest.mark.parametrize("index", range(13), ids=_ELEMENTS)
def test_vb1_cp3_book_intent_each_canonical_element_is_bound(install: v.VB1Install,
                                                             world: w.World, index: int) -> None:
    elements = _good(world)
    elements[index] = elements[index] + "x" if index not in (11, 12) else \
        elements[index].replace(":00Z", ":01Z")
    before = _snap(install)
    assert _outcome(install, _intent(world, elements)) == "OFFER_INVALID"
    assert _snap(install) == before


@pytest.mark.parametrize("canonical", [
    "not json", "[]", "{}", "null", "\"vb1-c1\"",
    json.dumps(["vb1-c1"] * 12), json.dumps(["vb1-c1"] * 14),
    "[\"vb1-c1\",1,2,3,4,5,6,7,8,9,10,11,12]", "[\"vb1-c1\\u0000\"]",
    json.dumps(["vb1-c1", None] + ["x"] * 11)],
    ids=["text", "empty-array", "object", "null", "scalar", "12", "14", "numbers", "nul",
         "null-element"])
def test_vb1_cp3_book_intent_malformed_canonical_is_offer_invalid(install: v.VB1Install,
                                                                  world: w.World,
                                                                  canonical: str) -> None:
    before = _snap(install)
    assert _outcome(install, _intent(world, canonical=canonical)) == "OFFER_INVALID"
    assert _snap(install) == before


@pytest.mark.parametrize("field", ["start", "end"])
@pytest.mark.parametrize("value", ["2027-02-30T10:00:00Z", "2027-03-15T24:00:00Z",
                                   "2027-03-15 14:30:00Z", "2027-03-15T14:30:00+00:00", ""])
def test_vb1_cp3_book_intent_malformed_instants_are_offer_invalid(install: v.VB1Install,
                                                                  world: w.World, field: str,
                                                                  value: str) -> None:
    elements = _good(world)
    elements[11 if field == "start" else 12] = value
    before = _snap(install)
    assert _outcome(install, _intent(world, elements)) == "OFFER_INVALID"
    assert _snap(install) == before


def test_vb1_cp3_book_intent_digest_mismatch_is_offer_invalid(install: v.VB1Install,
                                                              world: w.World) -> None:
    before = _snap(install)
    assert _outcome(install, _intent(world, digest="0" * 64)) == "OFFER_INVALID"
    assert _snap(install) == before


def _owner(install: v.VB1Install, statement: str, params: tuple[Any, ...]) -> None:
    out = v.as_role(install, v.OWNER, statement, params)
    assert out["outcome"] == "success", out


@pytest.mark.parametrize("case", ["consumed", "expired", "other-patient", "foreign-session",
                                  "unbound-visit", "zone-changed"])
def test_vb1_cp3_book_intent_offer_state_is_checked(install: v.VB1Install, world: w.World,
                                                    case: str) -> None:
    me = world.clinics[v.CLINIC_A]
    oid, sid = me.offers["ver"], me.sessions["ver"]
    cmd = _intent(world)
    if case == "consumed":
        _owner(install, "UPDATE {schema}.m05_vb_offers SET consumed_by_op = %s WHERE offer_id = %s",
               (me.ops["term"], oid))
    elif case == "expired":
        _owner(install, "UPDATE {schema}.m05_vb_offers SET expires_at = %s WHERE offer_id = %s",
               (w.NOW, oid))  # expires_at > now is required
    elif case == "other-patient":
        _owner(install, "UPDATE {schema}.m05_vb_offers SET patient_ref = 'P2' WHERE offer_id = %s",
               (oid,))
    elif case == "foreign-session":
        # an UNCONSUMED, unexpired offer with identical fields and the same patient, but minted
        # in another VERIFIED session of the same clinic ('pend'); sent from 'ver'
        other = f"vb1-cp3-foreign-{uuid.uuid4().hex}"
        _owner(install, "INSERT INTO {schema}.m05_vb_offers (offer_id, clinic_id, session_id,"
               " handle_sha256, patient_ref, visit_type_id, provider_id, department_id,"
               " location_id, slot_ref, start_utc, end_utc, time_zone, expires_at, created_at)"
               " SELECT gen_random_uuid(), clinic_id, %s, %s, patient_ref, visit_type_id,"
               " provider_id, department_id, location_id, slot_ref, start_utc, end_utc,"
               " time_zone, expires_at, created_at FROM {schema}.m05_vb_offers"
               " WHERE offer_id = %s", (me.sessions["pend"], v.sha(other), oid))
        elements = _good(world)
        elements[4] = v.sha(other)
        cmd = {**_intent(world, elements), "handle_sha256": v.sha(other)}
    elif case == "unbound-visit":
        _set_binding(install, {**_BIND, "visit_types": {"VT-2": "VVT-2"}})
    else:
        _set_binding(install, {**_BIND, "departments": {"D-NY": v.AZ, "D-AZ": v.AZ}})
    assert v.session_row(install, sid)["status"] == "VERIFIED"
    before = _snap(install)
    assert _outcome(install, cmd) == "OFFER_INVALID"
    assert _snap(install) == before


@pytest.mark.parametrize("patch", [
    "jsonb_set(rules, '{eligible_providers}', '[\"PR-2\"]')",
    "jsonb_set(rules, '{departments}', '[\"D-AZ\"]')",
    "jsonb_set(rules, '{locations}', '[\"L-9\"]')",
    "jsonb_set(rules, '{lead_time_minutes}', '600')",
    "jsonb_set(rules, '{horizon_days}', '0')",
    "jsonb_set(rules, '{open_hours,D-NY}', '[\"12:00\",\"17:00\"]')",
    "jsonb_set(rules, '{open_hours,D-NY}', '[\"08:00\",\"10:30\"]')",
    "rules - 'locations'"],
    ids=["provider", "department", "location", "lead", "horizon", "hours", "hours-close",
         "malformed"])
def test_vb1_cp3_book_intent_current_rules_decide(install: v.VB1Install, world: w.World,
                                                  patch: str) -> None:
    """One row per rule clause at B1 (Codex CP3 F1). The world's 'ver' offer is SLOT-NY-0001:
    PR-1, D-NY, L-1, 2027-03-15T14:30Z = 10:30 EDT, 90 min after the world clock. Each patch
    makes exactly one clause false for it ('hours-close': the half-open end 10:30 excludes
    10:30); the valid control (same offer, unpatched rules) is the B1 claim
    (`test_vb1_cp3_book_intent_valid_control_is_claimed`)."""
    v.admin(install, f"UPDATE {{schema}}.m05_vb_clinic_bindings SET rules = {patch}"
            f" WHERE clinic_id = '{v.CLINIC_A}'")
    before = _snap(install)
    assert _outcome(install, _intent(world)) == "RULE_FAILED"
    assert _snap(install) == before


def test_vb1_cp3_book_intent_offer_invalid_precedes_rule_failed(install: v.VB1Install,
                                                                world: w.World) -> None:
    v.admin(install, "UPDATE {schema}.m05_vb_clinic_bindings SET rules = jsonb_set(rules,"
            f" '{{eligible_providers}}', '[\"PR-2\"]') WHERE clinic_id = '{v.CLINIC_A}'")
    elements = _good(world)
    elements[10] = "SLOT-OTHER"
    assert _outcome(install, _intent(world, elements)) == "OFFER_INVALID"


def test_vb1_cp3_offer_mint_refusals_write_nothing(install: v.VB1Install, world: w.World) -> None:
    me = world.clinics[v.CLINIC_A]
    before = _snap(install)
    unbound = {**w.command(world, "m05_vb_offer_mint", v.CLINIC_A), "visit_type_id": "VT-9"}
    assert w.assert_success(v.gw(install, "offer_mint", unbound))["outcome"] == \
        "VISIT_TYPE_UNBOUND"
    assert _snap(install) == before
    # an OPEN session holding an UNVERIFIED lookup hint (CANDIDATES): never minted for
    w.assert_success(v.gw(install, "verify_record", {
        **w.command(world, "m05_vb_verify_record", v.CLINIC_A),
        "result": {"kind": "CANDIDATES", "patient_ref": "P1", "verify_digest": "1" * 64}}))
    hinted = _snap(install)
    not_verified = {**w.command(world, "m05_vb_offer_mint", v.CLINIC_A),
                    "session_id": me.sessions["open"]}
    assert w.assert_success(v.gw(install, "offer_mint", not_verified))["outcome"] == \
        "NOT_VERIFIED"
    assert _snap(install) == hinted


# --- 5. availability Unknown is never "no slots" (Codex CP3 F1) --------------------------------


@pytest.mark.parametrize("answer", ["unknown", "transport", "empty-control"])
def test_vb1_cp3_offers_unknown_is_unavailable_not_empty(install: v.VB1Install, svc: Any,
                                                          sim: Any, answer: str) -> None:
    """An adapter Unknown, or a transport failure, is TEMPORARILY_UNAVAILABLE with no offer
    minted; only a genuine empty search is OFFERS []. The adapter double replaces the simulator
    search for one call; the session is a real VERIFIED session in the database."""
    from haloflow.m05.vb_contract import Unknown

    async def double(*a: Any, **kw: Any) -> Any:
        sim.calls["search_open_slots"] += 1
        if answer == "unknown":
            return Unknown("probe")
        if answer == "transport":
            raise ConnectionError("probe transport failure")
        return []

    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        orig = sim.search_open_slots
        sim.search_open_slots = double
        try:
            return sid, await svc.offers(v.auth(), sid, "VT-1")
        finally:
            sim.search_open_slots = orig

    sid, reply = run(go())
    assert sim.calls["search_open_slots"] == 1
    if answer == "empty-control":
        assert (reply.status, body(reply)) == (200, {"kind": "OFFERS", "offers": []}), reply
    else:
        assert (reply.status, body(reply)["kind"]) == (503, "TEMPORARILY_UNAVAILABLE"), reply
    assert v.q(install, "SELECT count(*) FROM {schema}.m05_vb_offers WHERE session_id = %s",
               (sid,)) == [(0,)]
