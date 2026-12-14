"""VB1 behaviour on a REAL t238 tenant: ingress/session (CP2), handoff (CP2), offers and rules
(CP3), book/replay/claims (CP4), finalization and immutable responses (CP5).

Governing: v1r5 section 7 plus the v1r6 delta (T66-T68, amended T15a/T16/T17) and Codex's v1r6
corrections 1-4 (X29 relative oracle; F-unres never increments failures; reachable T66
schedules; T16 = OP_CONFLICT then a separate offers request).

CP0 classification: every row here is SKELETON-BLOCKED (the orchestrator raises
NotImplementedError; gateways raise P0001 'VB1 skeleton'). Each row's deciding assertions are
the shared checkers in vb1_support, shown live in test_vb1_checkers_postgres.py, plus the
row-specific values asserted inline (appointment counts, adapter counters, bytes equality).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Iterator
from typing import Any

import m02_support
import pytest
import vb1_support as v

pytestmark = pytest.mark.postgres

P1_PHONE = "+15550100001"
SHARED_PHONE = "+15550100002"
DOB_OK = {"dob": "1970-01-01"}
DOB_BAD = {"dob": "1999-09-09"}
FIELDS = ("visit_type_id", "provider_id", "department_id", "location_id", "slot_ref",
          "start_utc", "end_utc")
PROFILES = ("athena-sim", "generic-sim")


def _profile(request: pytest.FixtureRequest) -> str:
    callspec = getattr(request.node, "callspec", None)
    return str(callspec.params.get("profile", "athena-sim")) if callspec else "athena-sim"


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[v.VB1Install]:
    yield from v.t238_install(request, m02_ids, m05_reset, profile=_profile(request))


@pytest.fixture
def sim(request: pytest.FixtureRequest) -> Any:
    return v.simulator(_profile(request))


@pytest.fixture
def clock() -> v.FakeClock:
    return v.FakeClock()


@pytest.fixture
def svc(install: v.VB1Install, sim: Any, clock: v.FakeClock) -> Any:
    return v.service(install, sim, clock)


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def body(reply: Any) -> dict[str, Any]:
    data = json.loads(reply.body)
    assert isinstance(data, dict)
    return data


async def opened(svc: Any, a: Any = None) -> str:
    reply = await svc.open_session(a or v.auth(), f"call-{uuid.uuid4().hex[:12]}")
    assert reply.status == 200, reply
    return str(body(reply)["session_id"])


async def verified(svc: Any, a: Any = None, phone: str = P1_PHONE) -> str:
    a = a or v.auth()
    sid = await opened(svc, a)
    await svc.identify(a, sid, phone)
    reply = await svc.verify(a, sid, DOB_OK)
    assert body(reply)["kind"] == "VERIFIED", reply
    return sid


async def offer(svc: Any, sid: str, slot: str = "SLOT-NY-0001", a: Any = None) -> dict[str, Any]:
    reply = await svc.offers(a or v.auth(), sid, "VT-1")
    offers = body(reply)["offers"]
    return dict(next(o for o in offers if o["slot_ref"] == slot))


def fields(o: dict[str, Any]) -> dict[str, str]:
    return {k: str(o[k]) for k in FIELDS}


async def book(svc: Any, sid: str, o: dict[str, Any], cop: str = "op-1",
               a: Any = None) -> Any:
    return await svc.book(a or v.auth(), sid, cop, o["handle"], fields(o))


def n_appointments(sim: Any, clinic: str = v.CLINIC_A) -> int:
    return len(sim.active_appointments(clinic))


def sessions_count(inst: Any) -> int:
    return int(v.q(inst, "SELECT count(*) FROM {schema}.m05_vb_call_sessions")[0][0])


# --- CP2: ingress, session, isolation (R1, R2, R14) ---------------------------------------------


@pytest.mark.parametrize("which", ["none", "wrong", "expired", "rotated_out"])
def test_vb1_t01_bad_credential_is_401_and_creates_nothing(install: v.VB1Install, svc: Any,
                                                           clock: v.FakeClock,
                                                           which: str) -> None:
    from haloflow.m05.vb_booking import Auth

    if which == "expired":
        clock.now = clock.now.replace(year=2027, month=7)  # CRED-A-OLD expires 2027-06-01
        a = v.auth("CRED-A-OLD")
    elif which == "rotated_out":
        clock.now = clock.now.replace(year=2027, month=7)
        a = v.auth("CRED-A-OLD", "LINE-A2")
    else:
        a = Auth("" if which == "none" else v.sha("not-a-token"), "LINE-A1")
    reply = run(svc.open_session(a, "call-t01"))
    assert (reply.status, body(reply)["kind"]) == (401, "UNAUTHENTICATED"), reply
    assert sessions_count(install) == 0


def test_vb1_t01b_previous_credential_before_expiry_is_accepted(install: v.VB1Install,
                                                                svc: Any) -> None:
    reply = run(svc.open_session(v.auth("CRED-A-OLD", "LINE-A2"), "call-t01b"))
    assert reply.status == 200, reply
    assert sessions_count(install) == 1


def test_vb1_t02_body_clinic_differs_is_refused(install: v.VB1Install, svc: Any) -> None:
    reply = run(svc.open_session(v.auth(), "call-t02", body_clinic_id=v.CLINIC_B))
    assert (reply.status, body(reply)["kind"]) == (403, "CLINIC_MISMATCH"), reply
    assert sessions_count(install) == 0


@pytest.mark.parametrize(("line", "status", "kind"), [
    ("", 401, "UNKNOWN_LINE"), ("LINE-UNKNOWN", 401, "UNKNOWN_LINE"),
    ("LINE-B1", 403, "LINE_NOT_PERMITTED"), ("LINE-A2", 403, "LINE_NOT_PERMITTED")])
def test_vb1_t02b_t02c_unknown_or_unbound_line_is_refused(install: v.VB1Install, svc: Any,
                                                          line: str, status: int,
                                                          kind: str) -> None:
    """Codex CP0 section 6 item 2, one mapping per case: missing/unknown line 401
    UNKNOWN_LINE; a known line outside the credential's set 403 LINE_NOT_PERMITTED (LINE-B1 is
    clinic B's; LINE-A2 is clinic A's but only CRED-A-OLD holds it)."""
    from haloflow.m05.vb_booking import Auth

    reply = run(svc.open_session(Auth(v.sha(v.TOKENS["CRED-A"]), line), "call-t02b"))
    assert (reply.status, body(reply)["kind"]) == (status, kind), reply
    assert sessions_count(install) == 0


@pytest.mark.parametrize("which", ["foreign", "unknown", "malformed"])
def test_vb1_t03_foreign_unknown_or_malformed_session_is_refused(install: v.VB1Install,
                                                                 svc: Any, which: str) -> None:
    async def go() -> Any:
        other = await opened(svc, v.auth("CRED-B", "LINE-B1"))
        sid = {"foreign": other, "unknown": str(uuid.uuid4()), "malformed": "not-a-uuid"}[which]
        return await svc.identify(v.auth(), sid, P1_PHONE), other

    reply, other = run(go())
    assert (reply.status, body(reply)["kind"]) == (404, "SESSION_NOT_FOUND"), reply
    v.assert_session(install, other, status="OPEN")  # the other clinic's row is unchanged


# --- CP2: lookup, verify, handoff (R3, R4, R9) --------------------------------------------------


def test_vb1_t04_nothing_disclosed_before_verification(install: v.VB1Install, svc: Any) -> None:
    async def go() -> tuple[Any, Any]:
        sid = await opened(svc)
        ident = await svc.identify(v.auth(), sid, P1_PHONE)
        return ident, await svc.offers(v.auth(), sid, "VT-1")

    ident, offers = run(go())
    for leak in ("P1", "Synthetic Alex", "1970-01-01", "SLOT-"):
        assert leak not in ident.body and leak not in offers.body, leak
    assert body(offers)["kind"] == "NOT_VERIFIED"


@pytest.mark.parametrize(("phone", "verifier", "reason"), [
    (v.UNKNOWN_PHONE, None, "unknown_caller"),
    (SHARED_PHONE, None, "shared_phone"),
    (P1_PHONE, DOB_BAD, "verification_failed"),
    (P1_PHONE, {"declined": True}, "verification_declined"),
    # Codex CP0 F2: a reachable new-patient entry (a phone that finds a candidate, then the
    # caller says they are new); the unknown-phone sequence is its own row below
    (P1_PHONE, {"new_patient": True}, "new_patient"),
])
def test_vb1_t05_t07b_handoffs_create_one_item_before_the_promise(
        install: v.VB1Install, svc: Any, sim: Any, phone: str, verifier: Any,
        reason: str) -> None:
    async def go() -> tuple[str, Any, Any]:
        sid = await opened(svc)
        reply = await svc.identify(v.auth(), sid, phone)
        if verifier is not None:
            reply = await svc.verify(v.auth(), sid, verifier)
        again = await svc.identify(v.auth(), sid, phone)  # replay: same single item
        return sid, reply, again

    sid, reply, _again = run(go())
    v.assert_items(install, sid, {(reason, "")})
    v.assert_session(install, sid, status="PENDING_STAFF")
    assert body(reply)["kind"] == "HANDOFF" and "callback" in body(reply), reply
    assert v.q(install, "SELECT DISTINCT clinic_id FROM {schema}.m05_vb_items") == [(v.CLINIC_A,)]
    assert n_appointments(sim) == 0


def test_vb1_t05_unknown_caller_reason_is_preserved_after_a_new_patient_claim(
        install: v.VB1Install, svc: Any, sim: Any) -> None:
    """R9: a committed reason is never erased. Unknown phone commits unknown_caller (T05) and
    the session is PENDING_STAFF; a later new_patient claim cannot remove that item or
    reopen the session."""
    async def go() -> tuple[str, Any]:
        sid = await opened(svc)
        await svc.identify(v.auth(), sid, v.UNKNOWN_PHONE)
        return sid, await svc.verify(v.auth(), sid, {"new_patient": True})

    sid, reply = run(go())
    assert body(reply)["kind"] != "VERIFIED", reply
    assert ("unknown_caller", "") in v.items(install, sid)
    assert v.items(install, sid) <= {("unknown_caller", ""), ("new_patient", "")}
    v.assert_session(install, sid, status="PENDING_STAFF")
    assert n_appointments(sim) == 0


def test_vb1_t07c_staff_request_when_verified(install: v.VB1Install, svc: Any) -> None:
    async def go() -> str:
        sid = await verified(svc)
        await svc.handoff(v.auth(), sid, "staff_request")
        return sid

    sid = run(go())
    v.assert_items(install, sid, {("staff_request", "")})
    v.assert_session(install, sid, status="PENDING_STAFF")


def test_vb1_t24_decline_is_declined_with_no_item(install: v.VB1Install, svc: Any) -> None:
    async def go() -> str:
        sid = await verified(svc)
        await svc.decline(v.auth(), sid)
        return sid

    sid = run(go())
    v.assert_session(install, sid, status="DECLINED")
    v.assert_items(install, sid, set())


@pytest.mark.parametrize("configured", [True, False])
def test_vb1_t25_callback_time_in_the_text_only_when_configured(
        install: v.VB1Install, svc: Any, configured: bool) -> None:
    if not configured:
        v.admin(install, "UPDATE {schema}.m05_vb_clinic_bindings SET callback_text = NULL"
                f" WHERE clinic_id = '{v.CLINIC_A}'")

    async def go() -> Any:
        sid = await opened(svc)
        return await svc.identify(v.auth(), sid, v.UNKNOWN_PHONE)

    reply = run(go())
    assert ("within one business day" in reply.body) == configured, reply.body


def test_vb1_t49_end_with_pending_reason_is_not_abandoned(install: v.VB1Install, svc: Any,
                                                          sim: Any, clock: v.FakeClock) -> None:
    async def go() -> str:
        sid = await verified(svc)
        v.as_role(install, v.OWNER, "UPDATE {schema}.m05_vb_call_sessions SET handoff_reasons ="
                  " ARRAY['staff_request'] WHERE session_id = %s", (sid,))  # H1 committed only
        await svc.end(v.auth(), sid, "disconnect")
        await v.sweepers(install, sim, clock).sweep_handoff()
        return sid

    sid = run(go())
    v.assert_session(install, sid, status="PENDING_STAFF")
    v.assert_items(install, sid, {("staff_request", "")})


# --- CP3: offers and rules (R5, R6, R17) --------------------------------------------------------


def test_vb1_t09_expired_handle_new_op_is_refused(install: v.VB1Install, svc: Any, sim: Any,
                                                  clock: v.FakeClock) -> None:
    async def go() -> Any:
        sid = await verified(svc)
        o = await offer(svc, sid)
        clock.advance(seconds=601)
        return await book(svc, sid, o)

    reply = run(go())
    assert body(reply)["kind"] == "OFFER_INVALID", reply
    assert sim.calls["book"] == 0


def test_vb1_t10_handle_from_another_call_is_refused(install: v.VB1Install, svc: Any,
                                                    sim: Any) -> None:
    async def go() -> Any:
        s1 = await verified(svc)
        o = await offer(svc, s1)
        s2 = await verified(svc)
        return await book(svc, s2, o)

    assert body(run(go()))["kind"] == "OFFER_INVALID"
    assert sim.calls["book"] == 0
    assert v.q(install, "SELECT count(*) FROM {schema}.m05_vb_operations") == [(0,)]


@pytest.mark.parametrize("forged", ["P2", "P9"])
def test_vb1_t11_forged_patient_in_the_same_session_is_refused(install: v.VB1Install,
                                                              svc: Any, sim: Any,
                                                              forged: str) -> None:
    """Codex CP0 F7: the handle is from THIS session (minted for P1) but the request names
    another patient (same clinic P2, other clinic P9): refused, zero write calls."""
    async def go() -> Any:
        sid = await verified(svc)
        o = await offer(svc, sid)
        return await svc.book(v.auth(), sid, "op-1", o["handle"],
                              fields(o) | {"patient_ref": forged})

    assert body(run(go()))["kind"] == "OFFER_INVALID"
    assert sim.calls["book"] == 0
    assert n_appointments(sim) == 0 and n_appointments(sim, v.CLINIC_B) == 0
    assert v.q(install, "SELECT count(*) FROM {schema}.m05_vb_operations") == [(0,)]


@pytest.mark.parametrize("field", FIELDS)
def test_vb1_t12_substituting_any_bound_field_is_refused(install: v.VB1Install, svc: Any,
                                                         sim: Any, field: str) -> None:
    async def go() -> Any:
        sid = await verified(svc)
        o = await offer(svc, sid)
        changed = fields(o) | {field: fields(o)[field] + "-X"}
        return await svc.book(v.auth(), sid, "op-1", o["handle"], changed)

    assert body(run(go()))["kind"] == "OFFER_INVALID"
    assert sim.calls["book"] == 0


@pytest.mark.parametrize("rule", ["open_hours", "lead_time", "horizon", "provider",
                                  "department", "location"])
def test_vb1_t13_rule_changed_after_the_offer_is_refused(install: v.VB1Install, svc: Any,
                                                         sim: Any, rule: str) -> None:
    patch = {"open_hours": "jsonb_set(rules, '{open_hours,D-NY}', '[\"12:00\",\"17:00\"]')",
             "lead_time": "jsonb_set(rules, '{lead_time_minutes}', '600')",
             "horizon": "jsonb_set(rules, '{horizon_days}', '0')",
             "provider": "jsonb_set(rules, '{eligible_providers}', '[\"PR-2\"]')",
             "department": "jsonb_set(rules, '{departments}', '[\"D-AZ\"]')",  # F7
             "location": "jsonb_set(rules, '{locations}', '[]')"}[rule]

    async def go() -> Any:
        sid = await verified(svc)
        o = await offer(svc, sid)
        v.admin(install, f"UPDATE {{schema}}.m05_vb_clinic_bindings SET rules = {patch}"
                f" WHERE clinic_id = '{v.CLINIC_A}'")
        return await book(svc, sid, o)

    assert body(run(go()))["kind"] == "RULE_FAILED"
    assert sim.calls["book"] == 0
    assert v.q(install, "SELECT count(*) FROM {schema}.m05_vb_operations") == [(0,)]


def test_vb1_t13_ineligible_provider_is_never_offered(install: v.VB1Install, svc: Any) -> None:
    async def go() -> list[dict[str, Any]]:
        sid = await verified(svc)
        return list(body(await svc.offers(v.auth(), sid, "VT-1"))["offers"])

    offers = run(go())
    assert offers and all(o["provider_id"] == "PR-1" for o in offers), offers


def test_vb1_t14_t14b_t14c_time_zones(install: v.VB1Install, svc: Any, sim: Any,
                                      clock: v.FakeClock) -> None:
    """Codex CP0 F2: D-NY opens 00:00-23:59 for this row (admin seam), so both 01:30 fold
    instants are inside open hours; FOLD2 (the -05:00 instant) is then booked and its
    read-back start must be that instant. The spring-gap oracle is the pure
    `nonexistent_local` row in test_vb1_units (the applicable conversion boundary)."""
    clock.now = clock.now.replace(month=3, day=1)
    v.admin(install, "UPDATE {schema}.m05_vb_clinic_bindings SET rules = jsonb_set(rules,"
            " '{open_hours,D-NY}', '[\"00:00\",\"23:59\"]')"
            f" WHERE clinic_id = '{v.CLINIC_A}'")
    assert v.q(install, "SELECT rules->'open_hours'->'D-NY' FROM"
               " {schema}.m05_vb_clinic_bindings WHERE clinic_id = %s",
               (v.CLINIC_A,)) == [(["00:00", "23:59"],)]

    async def go() -> tuple[list[dict[str, Any]], Any]:
        sid = await verified(svc)
        offers = list(body(await svc.offers(v.auth(), sid, "VT-1", window_days=300))["offers"])
        fold2 = next(o for o in offers if o["slot_ref"] == "SLOT-NY-FOLD2")
        return offers, await book(svc, sid, fold2, "op-fold2")

    offer_list, booked = run(go())
    assert body(booked)["kind"] == "OP_BOOKED", booked
    assert body(booked)["confirmation"]["start_local"] == "2027-11-07T01:30:00-05:00"
    appts = sim.active_appointments(v.CLINIC_A)
    assert [a.start_utc.isoformat() for a in appts] == ["2027-11-07T06:30:00+00:00"]
    offers = {o["slot_ref"]: o for o in offer_list}
    # spring gap: 10:00 local exists (14:00Z, -04:00); fold: two distinct instants with offsets
    assert offers["SLOT-NY-SPRING"]["offset"] == "-04:00"
    assert (offers["SLOT-NY-FOLD1"]["start_utc"], offers["SLOT-NY-FOLD1"]["offset"]) == (
        "2027-11-07T05:30:00Z", "-04:00")
    assert (offers["SLOT-NY-FOLD2"]["start_utc"], offers["SLOT-NY-FOLD2"]["offset"]) == (
        "2027-11-07T06:30:00Z", "-05:00")
    assert offers["SLOT-AZ-0001"]["offset"] == "-07:00"  # D-AZ: no DST shift


def test_vb1_t32_unbound_visit_type_refused_without_adapter_call(install: v.VB1Install,
                                                                 svc: Any, sim: Any) -> None:
    async def go() -> Any:
        sid = await verified(svc)
        return await svc.offers(v.auth(), sid, "VT-UNBOUND")

    assert body(run(go()))["kind"] == "VISIT_TYPE_UNBOUND"
    assert sum(sim.calls.values()) == 1  # only the identify lookup


# --- CP4: book, replay, claims (R7, R8, R18) ----------------------------------------------------


def test_vb1_t15a_athena_conflict_then_separate_offers(install: v.VB1Install, svc: Any,
                                                       sim: Any) -> None:
    async def go() -> tuple[str, Any, list[dict[str, Any]], Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        sim.external_book(v.CLINIC_A, "SLOT-NY-0001", "P2")
        reply = await book(svc, sid, o)
        fresh = list(body(await svc.offers(v.auth(), sid, "VT-1"))["offers"])
        retry = await book(svc, sid, next(x for x in fresh), cop="op-2")
        return sid, reply, fresh, retry

    sid, reply, fresh, retry = run(go())
    v.assert_op_response(reply.body, kind="OP_CONFLICT", retryable=True,
                         session_after="VERIFIED", callback=None,
                         op_id=v.op_id_of(install, sid, "op-1"), client_op_id="op-1")
    assert all(o["slot_ref"] != "SLOT-NY-0001" for o in fresh), fresh
    assert body(retry)["kind"] == "OP_BOOKED", retry
    v.assert_session(install, sid, status="BOOKED_VERIFIED", failures=1)


@pytest.mark.parametrize("profile", ["generic-sim"])
def test_vb1_t15g_generic_occupied_is_unknown_then_staff(install: v.VB1Install, svc: Any,
                                                         sim: Any, profile: str) -> None:
    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        sim.external_book(v.CLINIC_A, "SLOT-NY-0001", "P2")
        return sid, await book(svc, sid, o)

    sid, reply = run(go())
    v.assert_op_response(reply.body, kind="OP_UNRESOLVED", retryable=False,
                         session_after="PENDING_STAFF", callback=v.CALLBACK,
                         op_id=v.op_id_of(install, sid, "op-1"), client_op_id="op-1")
    v.assert_session(install, sid, status="PENDING_STAFF", failures=0)
    assert {r for r, _d in v.items(install, sid)} <= {"write_unconfirmed_none_found",
                                                      "write_unconfirmed_ambiguous"}
    assert len(v.items(install, sid)) == 1 and sim.calls["book"] == 1


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("winner", ["first", "second"])
def test_vb1_t16_two_calls_one_slot(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                    profile: str, winner: str) -> None:
    """v1r2 (Codex CP0 v1r1 R4): the two `book` calls contend AT the simulator's slot
    check/write boundary (SlotContention seam, keyed by each op's op_ref). Both calls are
    proven inside `book` (2 book calls counted) before either moves; the forced winner is held
    at the boundary while the loser is released and must not reach it
    (`drive_slot_contention`); then the winner writes. Both orders. The loser then makes the
    separate offers request (v1r6 A2) and the taken slot is absent."""
    from haloflow.synthetic.vb_scheduler_sim import SlotContention

    s1 = v.service(install, sim, clock, "w1")
    s2 = v.service(install, sim, clock, "w2")
    c = SlotContention()
    sim.contention = c
    c.hold("entry")
    c.hold("boundary")

    async def go() -> tuple[Any, Any, str, str, list[dict[str, Any]]]:
        a_sid, b_sid = await verified(s1), await verified(s2)
        oa, ob = await offer(s1, a_sid), await offer(s2, b_sid)
        ta = asyncio.create_task(book(s1, a_sid, oa))
        tb = asyncio.create_task(book(s2, b_sid, ob))
        try:
            async def op_ref(sid: str) -> str:
                while True:  # B1 commits before book is entered; bounded by wait_for
                    rows = v.q(install, "SELECT op_ref FROM {schema}.m05_vb_operations WHERE"
                               " session_id = %s AND client_op_id = 'op-1'", (sid,))
                    if rows:
                        return str(rows[0][0])
                    await asyncio.sleep(0.01)

            ref = {sid: await asyncio.wait_for(op_ref(sid), 20) for sid in (a_sid, b_sid)}
            await asyncio.wait_for(asyncio.gather(c.reached("entry", ref[a_sid]),
                                                  c.reached("entry", ref[b_sid])), 20)
            assert sim.calls["book"] == 2, "both contenders must be inside book"
            (tw, w_sid), (tl, l_sid) = (((ta, a_sid), (tb, b_sid)) if winner == "first"
                                        else ((tb, b_sid), (ta, a_sid)))
            await v.drive_slot_contention(c, ref[w_sid], ref[l_sid])
            r_win = await asyncio.wait_for(tw, 20)
            r_lose = await asyncio.wait_for(tl, 20)
        finally:
            c.release_all()
            await v.settle(ta, tb)
        loser_svc = s1 if l_sid == a_sid else s2
        fresh = list(body(await loser_svc.offers(v.auth(), l_sid, "VT-1"))["offers"]) \
            if profile == "athena-sim" else []
        return r_win, r_lose, l_sid, w_sid, fresh

    r1, r2, loser, winner_sid, fresh = run(go())
    assert body(r1)["kind"] == "OP_BOOKED", r1
    assert sim.calls["book"] == 2 and n_appointments(sim) == 1
    v.assert_session(install, winner_sid, status="BOOKED_VERIFIED", failures=0)
    v.assert_items(install, winner_sid, set())
    if profile == "athena-sim":
        v.assert_op_response(r2.body, kind="OP_CONFLICT", retryable=True,
                             session_after="VERIFIED", callback=None,
                             op_id=v.op_id_of(install, loser, "op-1"), client_op_id="op-1")
        v.assert_session(install, loser, status="VERIFIED", failures=1)
        v.assert_items(install, loser, set())
        assert fresh and all(o["slot_ref"] != "SLOT-NY-0001" for o in fresh), fresh
    else:
        v.assert_op_response(r2.body, kind="OP_UNRESOLVED", retryable=False,
                             session_after="PENDING_STAFF", callback=v.CALLBACK,
                             op_id=v.op_id_of(install, loser, "op-1"), client_op_id="op-1")
        v.assert_session(install, loser, status="PENDING_STAFF", failures=0)
        assert len(v.items(install, loser)) == 1
    v.assert_i7_everywhere(install)


@pytest.mark.parametrize("profile", PROFILES)
def test_vb1_t17_sequential_replay_after_success(install: v.VB1Install, svc: Any, sim: Any,
                                                 profile: str) -> None:
    async def go() -> tuple[Any, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        return await book(svc, sid, o), await book(svc, sid, o)

    first, second = run(go())
    assert second.body == first.body and body(first)["kind"] == "OP_BOOKED"
    assert sim.calls["book"] == 1


@pytest.mark.parametrize("profile", PROFILES)
def test_vb1_t17b_concurrent_duplicate(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                       profile: str) -> None:
    """Codex CP0 F5: the original is HELD at after_lease_check (op INTENT committed, book not
    sent; proven by `reached`), the duplicate arrives then: PENDING_CONFIRMATION, no second
    op, no book. After release the original books; a later replay returns its stored bytes."""
    p1 = v.Pauses()
    s1 = v.service(install, sim, clock, "w1", pause=p1)
    s2 = v.service(install, sim, clock, "w2")

    async def go() -> tuple[str, Any, Any, Any]:
        sid = await verified(s1)
        o = await offer(s1, sid)
        p1.hold("after_lease_check")
        task = asyncio.create_task(book(s1, sid, o))
        try:
            await asyncio.wait_for(p1.reached("after_lease_check"), 20)
            dup = await book(s2, sid, o)
            assert sim.calls["book"] == 0
            p1.release("after_lease_check")
            first = await asyncio.wait_for(task, 20)
        finally:
            await v.settle(task)
        return sid, first, dup, await book(s2, sid, o)

    sid, first, dup, later = run(go())
    assert body(dup)["kind"] == "PENDING_CONFIRMATION", dup
    assert body(first)["kind"] == "OP_BOOKED", first
    assert later.body == first.body == v.stored_response(install, v.op_id_of(install, sid,
                                                                             "op-1"))
    assert sim.calls["book"] == 1 and len(v.ops_of(install, sid)) == 1


@pytest.mark.parametrize("change", ["expiry", "rule"])
def test_vb1_t17c_t17d_replay_after_expiry_or_rule_change(install: v.VB1Install, svc: Any,
                                                          sim: Any, clock: v.FakeClock,
                                                          change: str) -> None:
    async def go() -> tuple[Any, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        first = await book(svc, sid, o)
        if change == "expiry":
            clock.advance(hours=2)
        else:
            v.admin(install, "UPDATE {schema}.m05_vb_clinic_bindings SET rules ="
                    " jsonb_set(rules, '{open_hours,D-NY}', '[\"16:00\",\"17:00\"]')"
                    f" WHERE clinic_id = '{v.CLINIC_A}'")
        return first, await book(svc, sid, o)

    first, again = run(go())
    assert again.body == first.body and sim.calls["book"] == 1


def test_vb1_t18_changed_payload(install: v.VB1Install, svc: Any, sim: Any) -> None:
    async def go() -> Any:
        sid = await verified(svc)
        o = await offer(svc, sid)
        o2 = await offer(svc, sid, "SLOT-NY-0002")
        await book(svc, sid, o)
        return await book(svc, sid, o2)  # same client_op_id, other payload

    assert body(run(go()))["kind"] == "CHANGED_PAYLOAD"
    assert sim.calls["book"] == 1


def test_vb1_t34_concurrent_same_session_offers(install: v.VB1Install, sim: Any,
                                                clock: v.FakeClock) -> None:
    p1 = v.Pauses()
    s1 = v.service(install, sim, clock, "w1", pause=p1)
    s2 = v.service(install, sim, clock, "w2")

    async def go() -> tuple[str, Any, Any]:
        sid = await verified(s1)
        oa, ob = await offer(s1, sid), await offer(s1, sid, "SLOT-NY-0002")
        p1.hold("after_lease_check")
        task = asyncio.create_task(book(s1, sid, oa, "op-a"))
        try:
            await asyncio.wait_for(p1.reached("after_lease_check"), 20)
            other = await book(s2, sid, ob, "op-b")
            p1.release("after_lease_check")
            first = await asyncio.wait_for(task, 20)
        finally:
            await v.settle(task)
        return sid, first, other

    sid, first, other = run(go())
    assert body(other)["kind"] == "BOOKING_IN_PROGRESS", other
    assert body(first)["kind"] == "OP_BOOKED", first
    assert sim.calls["book"] == 1
    assert [o["client_op_id"] for o in v.ops_of(install, sid)] == ["op-a"]


def test_vb1_t36_t36b_new_op_after_terminal_and_replay_after_closure(
        install: v.VB1Install, svc: Any, sim: Any) -> None:
    async def go() -> tuple[Any, Any, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        first = await book(svc, sid, o)
        o2 = await offer(svc, sid, "SLOT-NY-0002")
        new = await book(svc, sid, o2, cop="op-2")
        return first, new, await book(svc, sid, o)

    first, new, replay = run(go())
    assert body(new)["kind"] == "SESSION_CLOSED"
    assert replay.body == first.body and sim.calls["book"] == 1


def test_vb1_t37_three_definitive_failures_reach_retry_limit(install: v.VB1Install, svc: Any,
                                                              sim: Any) -> None:
    async def go() -> tuple[str, list[Any]]:
        sid = await verified(svc)
        replies = []
        for n in range(3):
            o = await offer(svc, sid, "SLOT-NY-0001" if n == 0 else "SLOT-NY-0002")
            sim.arm("validation_error")
            replies.append(await book(svc, sid, o, cop=f"op-{n}"))
        return sid, replies

    sid, replies = run(go())
    for n in (0, 1):
        v.assert_op_response(replies[n].body, kind="OP_REJECTED", retryable=True,
                             session_after="VERIFIED", callback=None,
                             op_id=v.op_id_of(install, sid, f"op-{n}"), client_op_id=f"op-{n}")
    v.assert_op_response(replies[-1].body, kind="OP_REJECTED", retryable=False,
                         session_after="PENDING_STAFF", callback=v.CALLBACK,
                         op_id=v.op_id_of(install, sid, "op-2"), client_op_id="op-2")
    v.assert_session(install, sid, status="PENDING_STAFF", failures=3)
    v.assert_items(install, sid, {("retry_limit", "")})


# --- CP5: confirmation (R10, R15) ---------------------------------------------------------------


def _confirmation(sim: Any, start_local: str) -> dict[str, str]:
    (appt,) = sim.active_appointments(v.CLINIC_A)
    return {"appointment_ref": appt.appointment_ref, "start_local": start_local,
            "time_zone": v.NY, "provider_display": v.PROVIDER_DISPLAY,
            "location_display": v.LOCATION_DISPLAY}


@pytest.mark.parametrize("profile", PROFILES)
def test_vb1_t08_confirmation_uses_read_back_display_fields(install: v.VB1Install, svc: Any,
                                                            sim: Any, profile: str) -> None:
    """The exact confirmation object (read-back fields only); the text formatter's
    request-vs-read-back oracle is the pure T08 row in test_vb1_units (with its control)."""
    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        return sid, await book(svc, sid, await offer(svc, sid))

    sid, reply = run(go())
    data = v.assert_op_response(reply.body, kind="OP_BOOKED", retryable=False,
                                session_after="BOOKED_VERIFIED", callback=None,
                                op_id=v.op_id_of(install, sid, "op-1"), client_op_id="op-1",
                                confirmation=_confirmation(sim, "2027-03-15T10:30:00-04:00"))
    assert v.PROVIDER_DISPLAY in data["text"] and v.LOCATION_DISPLAY in data["text"]
    assert "PR-1" not in data["text"] and "SLOT-NY-0001" not in data["text"]


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("fault", ["readback_fail", "readback_inactive",
                                   "readback_wrong_practice",
                                   *(f"readback_mismatch:{f}" for f in (
                                       "patient", "practice", "department", "provider",
                                       "location", "visit_type", "start", "end"))])
def test_vb1_t22_t23_t23b_t23c_failed_read_back_is_pending_staff(
        install: v.VB1Install, svc: Any, sim: Any, profile: str, fault: str) -> None:
    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        sim.arm(fault)
        return sid, await book(svc, sid, o)

    sid, reply = run(go())
    v.assert_op_response(reply.body, kind="OP_UNRESOLVED", retryable=False,
                         session_after="PENDING_STAFF", callback=v.CALLBACK,
                         op_id=v.op_id_of(install, sid, "op-1"), client_op_id="op-1")
    v.assert_session(install, sid, status="PENDING_STAFF", failures=0)
    v.assert_items(install, sid, {("write_unconfirmed_readback", "")})
    (ref,) = v.q(install, "SELECT appointment_ref FROM {schema}.m05_vb_items WHERE"
                 " session_id = %s", (sid,))[0]
    assert ref is not None  # WRITTEN: the item carries the appointment_ref (F-unres)


@pytest.mark.parametrize("profile", PROFILES)
def test_vb1_t28_error_before_write_is_never_booked_verified(install: v.VB1Install, svc: Any,
                                                             sim: Any, profile: str) -> None:
    async def go() -> str:
        sid = await verified(svc)
        o = await offer(svc, sid)
        sim.arm("error_before_write")
        await book(svc, sid, o)
        return sid

    sid = run(go())
    assert v.session_row(install, sid)["status"] != "BOOKED_VERIFIED"
    assert n_appointments(sim) == 0


# --- CP5: finalization branches, pointer (I7, A1, A2) -------------------------------------------


async def _held_book(svc: Any, pauses: v.Pauses, sid: str, o: dict[str, Any],
                     point: str = "after_lease_check", cop: str = "op-1") -> Any:
    """Start a booking and return its task once it is HELD at `point` (proven reached)."""
    pauses.hold(point)
    task = asyncio.create_task(book(svc, sid, o, cop))
    await asyncio.wait_for(pauses.reached(point), 20)
    return task


@pytest.mark.parametrize(("end", "outcome"), [("done", "DECLINED"), ("declined", "DECLINED"),
                                              ("disconnect", "ABANDONED")])
def test_vb1_t44_end_then_conflict_is_f_fail_ii(install: v.VB1Install, sim: Any,
                                                clock: v.FakeClock, end: str,
                                                outcome: str) -> None:
    """E commits while the booking is held after L (Codex CP0 F5: reached barrier, no sleep)."""
    p = v.Pauses()
    svc = v.service(install, sim, clock, pause=p)

    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        sim.external_book(v.CLINIC_A, "SLOT-NY-0001", "P2")
        task = await _held_book(svc, p, sid, o)
        try:
            await svc.end(v.auth(), sid, end)
            row = v.session_row(install, sid)
            assert (row["status"], row["end_requested"]) == ("BOOKING", end), row
            p.release("after_lease_check")
            return sid, await asyncio.wait_for(task, 20)
        finally:
            await v.settle(task)

    sid, reply = run(go())
    v.assert_op_response(reply.body, kind="OP_CONFLICT", retryable=False, session_after=outcome,
                         callback=None, op_id=v.op_id_of(install, sid, "op-1"),
                         client_op_id="op-1")
    v.assert_session(install, sid, status=outcome, failures=1)
    v.assert_items(install, sid, set())


@pytest.mark.parametrize("result", ["verified", "conflict"])
def test_vb1_t46_t47_handoff_during_booking(install: v.VB1Install, sim: Any,
                                            clock: v.FakeClock, result: str) -> None:
    p = v.Pauses()
    svc = v.service(install, sim, clock, pause=p)

    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        if result == "conflict":
            sim.external_book(v.CLINIC_A, "SLOT-NY-0001", "P2")
        task = await _held_book(svc, p, sid, o)
        try:
            await svc.handoff(v.auth(), sid, "staff_request")  # H1 only: pointer is set
            v.assert_session(install, sid, status="BOOKING",
                             pending=frozenset({"staff_request"}))
            assert v.items(install, sid) == set()
            p.release("after_lease_check")
            return sid, await asyncio.wait_for(task, 20)
        finally:
            await v.settle(task)

    sid, reply = run(go())
    op = v.op_id_of(install, sid, "op-1")
    if result == "verified":
        v.assert_op_response(reply.body, kind="OP_BOOKED", retryable=False,
                             session_after="BOOKED_VERIFIED", callback=v.CALLBACK, op_id=op,
                             client_op_id="op-1",
                             confirmation=_confirmation(sim, "2027-03-15T10:30:00-04:00"))
        v.assert_session(install, sid, status="BOOKED_VERIFIED", failures=0)
    else:
        v.assert_op_response(reply.body, kind="OP_CONFLICT", retryable=False,
                             session_after="PENDING_STAFF", callback=v.CALLBACK, op_id=op,
                             client_op_id="op-1")
        v.assert_session(install, sid, status="PENDING_STAFF", failures=1)
    v.assert_items(install, sid, {("staff_request", "")})
    v.assert_i7_everywhere(install, no_pending=True)


def test_vb1_t53_staff_request_after_booked_verified(install: v.VB1Install, svc: Any) -> None:
    async def go() -> tuple[str, str]:
        sid = await verified(svc)
        await book(svc, sid, await offer(svc, sid))
        op = v.ops_of(install, sid)[0]["op_id"]
        v.assert_session(install, sid, status="BOOKED_VERIFIED", last_op=op)
        await svc.handoff(v.auth(), sid, "staff_request")
        return sid, op

    sid, op = run(go())
    v.assert_session(install, sid, status="BOOKED_VERIFIED", last_op=op)
    v.assert_items(install, sid, {("staff_request", "")})


# --- T52a / T68: item fault on attempt 1, observed rollback, in-place retry (X29; F2, F3) -------

RESULTS = [("athena-sim", "conflict"), ("athena-sim", "rejected"), ("generic-sim", "rejected")]


def _arm_result(sim: Any, result: str) -> None:
    if result == "conflict":
        sim.external_book(v.CLINIC_A, "SLOT-NY-0001", "P2")
    else:
        sim.arm("validation_error")


def _op_state(inst: Any, op_id: str) -> tuple[Any, ...]:
    row = v.op_row(inst, op_id)
    return row["state"], row["response_json"], row["terminal_at"]


@pytest.mark.parametrize(("profile", "result"), RESULTS)
@pytest.mark.parametrize("branch", ["i", "iii"])
def test_vb1_t52a_t68_item_fault_retried_in_place_persists_once(
        install: v.VB1Install, sim: Any, clock: v.FakeClock, branch: str, profile: str,
        result: str) -> None:
    """X29 with Codex correction 1 and CP0 F2/F3. Branch (i): B1 is claimed FIRST and held
    after L; H1 then commits through the service (B1 would refuse a pending reason). The B2
    item insert is faulted on attempt 1 only (stateless seam). Held at before_b2_retry, another
    connection sees: op INTENT, response NULL, terminal_at NULL, failures unchanged, pointer
    kept, no items, one book call. After release: relative failure oracle (i) 0->0->1, (iii)
    2->2->3; reply bytes == stored bytes; terminal_at stable on replay; 0 observations."""
    p = v.Pauses()
    svc = v.service(install, sim, clock, pause=p)
    other = v.service(install, sim, clock, "w2")
    want_reason = "staff_request" if branch == "i" else "retry_limit"

    async def go() -> dict[str, Any]:
        sid = await verified(svc)
        if branch == "iii":  # two prior definitive failures (initial counter 2)
            for n in range(2):
                o = await offer(svc, sid, "SLOT-NY-0002")
                sim.arm("validation_error")
                pre = await book(svc, sid, o, cop=f"pre-{n}")
                assert body(pre)["kind"] == "OP_REJECTED" and body(pre)["retryable"], pre
        v.assert_session(install, sid, status="VERIFIED", failures=2 if branch == "iii" else 0)
        before = int(v.session_row(install, sid)["failures"])
        book_before = sim.calls["book"]  # v1r2 (Codex R1): pre-final counter, delta oracle
        assert book_before == (2 if branch == "iii" else 0), book_before
        o = await offer(svc, sid)
        task = await _held_book(svc, p, sid, o, cop="op-final")
        try:
            op = v.op_id_of(install, sid, "op-final")
            if branch == "i":
                h1 = await other.handoff(v.auth(), sid, "staff_request")
                assert h1.status == 200, h1
                v.assert_session(install, sid, status="BOOKING",
                                 pending=frozenset({"staff_request"}))
            v.set_hook(install, "m05_vb_book_record", 1)
            _arm_result(sim, result)
            p.hold("before_b2_retry")
            p.release("after_lease_check")
            await asyncio.wait_for(p.reached("before_b2_retry"), 20)
            mid = {"op": _op_state(install, op), "row": v.session_row(install, sid),
                   "items": v.items(install, sid), "book": sim.calls["book"]}
            p.release("before_b2_retry")
            reply = await asyncio.wait_for(task, 20)
        finally:
            await v.settle(task)
        terminal_at = v.op_row(install, op)["terminal_at"]
        book_after_final = sim.calls["book"]
        replay = await book(other, sid, o, cop="op-final")
        return {"sid": sid, "op": op, "before": before, "mid": mid, "reply": reply,
                "replay": replay, "terminal_at": terminal_at, "book_before": book_before,
                "book_after_final": book_after_final}

    r = run(go())
    sid, op, before, mid = r["sid"], r["op"], r["before"], r["mid"]
    book_before = r["book_before"]
    assert mid["op"] == ("INTENT", None, None), f"after the faulted attempt: {mid['op']}"
    assert mid["row"]["failures"] == before, "failures changed by a rolled-back attempt"
    assert mid["row"]["active_op_id"] == op and mid["row"]["status"] == "BOOKING"
    assert mid["items"] == set()
    assert mid["book"] == book_before + 1, ("one book call by the held attempt", mid["book"])
    assert r["book_after_final"] == book_before + 1, "the in-place retry re-called book"
    kind = "OP_CONFLICT" if result == "conflict" else "OP_REJECTED"
    v.assert_op_response(r["reply"].body, kind=kind, retryable=False,
                         session_after="PENDING_STAFF", callback=v.CALLBACK, op_id=op,
                         client_op_id="op-final")
    final = v.op_row(install, op)
    assert final["state"] == "FAILED" and final["response_json"] == r["reply"].body
    assert r["replay"].body == r["reply"].body
    assert final["terminal_at"] == r["terminal_at"] is not None  # stable across the replay
    v.assert_session(install, sid, status="PENDING_STAFF", failures=before + 1)
    v.assert_items(install, sid, {(want_reason, "")})
    assert sim.calls["book"] == book_before + 1, "the replay re-called book"
    assert sim.calls["book"] == (3 if branch == "iii" else 1)
    assert v.q(install, "SELECT count(*) FROM {schema}.m05_vb_late_observations") == [(0,)]


@pytest.mark.parametrize("profile", PROFILES)
def test_vb1_t68_f_unres_item_fault_never_increments_failures(install: v.VB1Install, sim: Any,
                                                              clock: v.FakeClock,
                                                              profile: str) -> None:
    """X29 for F-unres (Codex correction 1: F-unres never increments failures): the
    write_unconfirmed_readback item insert faulted on attempt 1; held at
    before_finalize_retry the op is still WRITTEN with no response, failures 0, pointer kept;
    after release UNRESOLVED once, failures still 0."""
    p = v.Pauses()
    svc = v.service(install, sim, clock, pause=p)

    async def go() -> dict[str, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        v.set_hook(install, "m05_vb_book_finalize_unresolved", 1)
        sim.arm("readback_fail")
        p.hold("before_finalize_retry")
        task = asyncio.create_task(book(svc, sid, o))
        try:
            await asyncio.wait_for(p.reached("before_finalize_retry"), 20)
            op = v.op_id_of(install, sid, "op-1")
            mid = {"op": _op_state(install, op), "row": v.session_row(install, sid),
                   "items": v.items(install, sid)}
            p.release("before_finalize_retry")
            reply = await asyncio.wait_for(task, 20)
        finally:
            await v.settle(task)
        return {"sid": sid, "op": op, "mid": mid, "reply": reply}

    r = run(go())
    assert r["mid"]["op"] == ("WRITTEN", None, None), r["mid"]["op"]
    assert r["mid"]["row"]["failures"] == 0 and r["mid"]["row"]["active_op_id"] == r["op"]
    assert r["mid"]["items"] == set()
    v.assert_op_response(r["reply"].body, kind="OP_UNRESOLVED", retryable=False,
                         session_after="PENDING_STAFF", callback=v.CALLBACK, op_id=r["op"],
                         client_op_id="op-1")
    assert v.stored_response(install, r["op"]) == r["reply"].body
    v.assert_session(install, r["sid"], status="PENDING_STAFF", failures=0)
    v.assert_items(install, r["sid"], {("write_unconfirmed_readback", "")})


@pytest.mark.parametrize("profile", PROFILES)
def test_vb1_t68_f_ok_item_fault_retried_in_place(install: v.VB1Install, sim: Any,
                                                  clock: v.FakeClock, profile: str) -> None:
    """v1r2 (Codex CP0 v1r1 R1): F-ok inserts items for pending reasons, so it is on the
    item-fault seam too. H1 staff_request commits while the booking is held after L; F-ok's
    item insert is faulted on attempt 1. Held at before_finalize_retry another connection
    sees op WRITTEN, no response, pointer kept, no items, one book call. After release:
    BOOKED_VERIFIED once, items {staff_request}, pointer null, failures 0, replay identical
    and no further book call."""
    p = v.Pauses()
    svc = v.service(install, sim, clock, pause=p)
    other = v.service(install, sim, clock, "w2")

    async def go() -> dict[str, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        task = await _held_book(svc, p, sid, o)
        try:
            op = v.op_id_of(install, sid, "op-1")
            h1 = await other.handoff(v.auth(), sid, "staff_request")
            assert h1.status == 200, h1
            v.assert_session(install, sid, status="BOOKING",
                             pending=frozenset({"staff_request"}))
            v.set_hook(install, "m05_vb_book_finalize_ok", 1)
            p.hold("before_finalize_retry")
            p.release("after_lease_check")
            await asyncio.wait_for(p.reached("before_finalize_retry"), 20)
            mid = {"op": _op_state(install, op), "row": v.session_row(install, sid),
                   "items": v.items(install, sid), "book": sim.calls["book"]}
            p.release("before_finalize_retry")
            reply = await asyncio.wait_for(task, 20)
        finally:
            await v.settle(task)
        book_after = sim.calls["book"]
        replay = await book(other, sid, o)
        return {"sid": sid, "op": op, "mid": mid, "reply": reply, "replay": replay,
                "book_after": book_after}

    r = run(go())
    assert r["mid"]["op"] == ("WRITTEN", None, None), r["mid"]["op"]
    assert r["mid"]["row"]["active_op_id"] == r["op"] and r["mid"]["row"]["status"] == "BOOKING"
    assert r["mid"]["row"]["failures"] == 0
    assert r["mid"]["items"] == set() and r["mid"]["book"] == 1
    v.assert_op_response(r["reply"].body, kind="OP_BOOKED", retryable=False,
                         session_after="BOOKED_VERIFIED", callback=v.CALLBACK, op_id=r["op"],
                         client_op_id="op-1",
                         confirmation=_confirmation(sim, "2027-03-15T10:30:00-04:00"))
    assert v.op_row(install, r["op"])["state"] == "VERIFIED"
    assert v.stored_response(install, r["op"]) == r["reply"].body == r["replay"].body
    assert r["book_after"] == 1 and sim.calls["book"] == 1, "F-ok retry or replay re-called book"
    v.assert_session(install, r["sid"], status="BOOKED_VERIFIED", failures=0)
    assert v.session_row(install, r["sid"])["active_op_id"] is None
    v.assert_items(install, r["sid"], {("staff_request", "")})


# --- T27 (service level) / T33': isolation and no holds -----------------------------------------

CRED_B = ("CRED-B", "LINE-B1")
P9_PHONE = "+15550100009"
P9_DOB = {"dob": "1979-09-09"}


def test_vb1_t27_other_clinic_handle_and_session_are_refused(install: v.VB1Install, svc: Any,
                                                             sim: Any) -> None:
    """Codex CP0 F2: clinic B's own verification and offers succeed FIRST (P9's own phone and
    DOB); then clinic A uses B's handle in its own session, and B's session id: both refused,
    no clinic B row changes, no book call. The per-gateway matrix is
    test_vb1_isolation_postgres; the adapter matrix is test_vb1_simulator."""
    import vb1_world as w

    a_b = v.auth(*CRED_B)

    async def go() -> tuple[str, Any, Any]:
        sid_b = await opened(svc, a_b)
        await svc.identify(a_b, sid_b, P9_PHONE)
        assert body(await svc.verify(a_b, sid_b, P9_DOB))["kind"] == "VERIFIED"
        o_b = await offer(svc, sid_b, "SLOT-B-0001", a=a_b)
        before = w.snapshot(install, v.CLINIC_B)
        sid_a = await verified(svc)
        handle = await book(svc, sid_a, o_b)
        session = await svc.offers(v.auth(), sid_b, "VT-1")
        assert w.snapshot(install, v.CLINIC_B) == before
        return sid_b, handle, session

    sid_b, handle, session = run(go())
    assert body(handle)["kind"] == "OFFER_INVALID", handle
    assert (session.status, body(session)["kind"]) == (404, "SESSION_NOT_FOUND"), session
    v.assert_session(install, sid_b, status="VERIFIED")
    assert sim.calls["book"] == 0


def test_vb1_t33_no_hold_or_release_calls(install: v.VB1Install, svc: Any, sim: Any) -> None:
    async def go() -> None:
        sid = await verified(svc)
        await book(svc, sid, await offer(svc, sid))

    run(go())
    assert (sim.calls["hold"], sim.calls["release"]) == (0, 0)
    assert sim.calls["book"] == 1
