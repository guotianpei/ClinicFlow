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
import logging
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


@pytest.mark.parametrize("line", ["LINE-UNKNOWN", "LINE-B1", "LINE-A2"])
def test_vb1_t02b_t02c_unknown_or_unbound_line_is_refused(install: v.VB1Install, svc: Any,
                                                          line: str) -> None:
    # LINE-A2 is a real clinic-A line, but outside CRED-A's line set (only CRED-A-OLD has it)
    reply = run(svc.open_session(v.auth("CRED-A", line), "call-t02b"))
    assert reply.status in (401, 403) and body(reply)["kind"] in (
        "UNKNOWN_LINE", "LINE_NOT_PERMITTED"), reply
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
    (v.UNKNOWN_PHONE, {"new_patient": True}, "new_patient"),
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


def test_vb1_t10_t11_handle_from_another_call_or_patient_is_refused(
        install: v.VB1Install, svc: Any, sim: Any) -> None:
    async def go() -> Any:
        s1 = await verified(svc)
        o = await offer(svc, s1)
        s2 = await verified(svc)
        return await book(svc, s2, o)

    assert body(run(go()))["kind"] == "OFFER_INVALID"
    assert sim.calls["book"] == 0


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
                                  "department_location"])
def test_vb1_t13_rule_changed_after_the_offer_is_refused(install: v.VB1Install, svc: Any,
                                                         sim: Any, rule: str) -> None:
    patch = {"open_hours": "jsonb_set(rules, '{open_hours,D-NY}', '[\"12:00\",\"17:00\"]')",
             "lead_time": "jsonb_set(rules, '{lead_time_minutes}', '600')",
             "horizon": "jsonb_set(rules, '{horizon_days}', '0')",
             "provider": "jsonb_set(rules, '{eligible_providers}', '[\"PR-2\"]')",
             "department_location": "jsonb_set(rules, '{locations}', '[]')"}[rule]

    async def go() -> Any:
        sid = await verified(svc)
        o = await offer(svc, sid)
        v.admin(install, f"UPDATE {{schema}}.m05_vb_clinic_bindings SET rules = {patch}"
                f" WHERE clinic_id = '{v.CLINIC_A}'")
        return await book(svc, sid, o)

    assert body(run(go()))["kind"] == "RULE_FAILED"
    assert sim.calls["book"] == 0


def test_vb1_t13_ineligible_provider_is_never_offered(install: v.VB1Install, svc: Any) -> None:
    async def go() -> list[dict[str, Any]]:
        sid = await verified(svc)
        return list(body(await svc.offers(v.auth(), sid, "VT-1"))["offers"])

    offers = run(go())
    assert offers and all(o["provider_id"] == "PR-1" for o in offers), offers


def test_vb1_t14_t14b_t14c_time_zones(install: v.VB1Install, svc: Any,
                                      clock: v.FakeClock) -> None:
    clock.now = clock.now.replace(month=3, day=1)

    async def go() -> list[dict[str, Any]]:
        sid = await verified(svc)
        return list(body(await svc.offers(v.auth(), sid, "VT-1", window_days=300))["offers"])

    offers = {o["slot_ref"]: o for o in run(go())}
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
                         session_after="VERIFIED", callback=False)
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
                         session_after="PENDING_STAFF", callback=True)
    v.assert_session(install, sid, status="PENDING_STAFF", failures=0)
    assert {r for r, _d in v.items(install, sid)} <= {"write_unconfirmed_none_found",
                                                      "write_unconfirmed_ambiguous"}
    assert len(v.items(install, sid)) == 1 and sim.calls["book"] == 1


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("winner", ["first", "second"])
def test_vb1_t16_two_calls_one_slot(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                    profile: str, winner: str) -> None:
    s1, s2 = v.service(install, sim, clock, "w1"), v.service(install, sim, clock, "w2")

    async def go() -> tuple[Any, Any, str, str]:
        a_sid, b_sid = await verified(s1), await verified(s2)
        oa, ob = await offer(s1, a_sid), await offer(s2, b_sid)
        first, second = ((s1, a_sid, oa), (s2, b_sid, ob)) if winner == "first" else (
            (s2, b_sid, ob), (s1, a_sid, oa))
        r1 = await book(first[0], first[1], first[2])
        r2 = await book(second[0], second[1], second[2])
        return r1, r2, second[1], first[1]

    r1, r2, loser, winner_sid = run(go())
    assert body(r1)["kind"] == "OP_BOOKED"
    assert sim.calls["book"] == 2 and n_appointments(sim) == 1
    if profile == "athena-sim":
        v.assert_op_response(r2.body, kind="OP_CONFLICT", retryable=True,
                             session_after="VERIFIED", callback=False)
    else:
        v.assert_op_response(r2.body, kind="OP_UNRESOLVED", retryable=False,
                             session_after="PENDING_STAFF", callback=True)
        assert len(v.items(install, loser)) == 1
    v.assert_session(install, winner_sid, status="BOOKED_VERIFIED")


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
    s1, s2 = v.service(install, sim, clock, "w1"), v.service(install, sim, clock, "w2")

    async def go() -> list[Any]:
        sid = await verified(s1)
        o = await offer(s1, sid)
        sim.arm("delay_commit")
        task = asyncio.create_task(book(s1, sid, o))
        await asyncio.sleep(0.2)
        dup = await book(s2, sid, o)
        sim.disarm()
        return [await task, dup]

    first, dup = run(go())
    assert body(dup)["kind"] in ("PENDING_CONFIRMATION", "OP_BOOKED")
    if body(dup)["kind"] == "OP_BOOKED":
        assert dup.body == first.body
    assert sim.calls["book"] == 1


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
    s1, s2 = v.service(install, sim, clock, "w1"), v.service(install, sim, clock, "w2")

    async def go() -> list[Any]:
        sid = await verified(s1)
        oa, ob = await offer(s1, sid), await offer(s1, sid, "SLOT-NY-0002")
        sim.arm("delay_commit")
        task = asyncio.create_task(book(s1, sid, oa, "op-a"))
        await asyncio.sleep(0.2)
        other = await book(s2, sid, ob, "op-b")
        sim.disarm()
        return [await task, other]

    _first, other = run(go())
    assert body(other)["kind"] == "BOOKING_IN_PROGRESS"
    assert sim.calls["book"] == 1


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
    v.assert_op_response(replies[-1].body, kind="OP_REJECTED", retryable=False,
                         session_after="PENDING_STAFF", callback=True)
    v.assert_session(install, sid, status="PENDING_STAFF", failures=3)
    v.assert_items(install, sid, {("retry_limit", "")})


# --- CP5: confirmation (R10, R15) ---------------------------------------------------------------


@pytest.mark.parametrize("profile", PROFILES)
def test_vb1_t08_confirmation_uses_read_back_display_fields(install: v.VB1Install, svc: Any,
                                                            profile: str) -> None:
    async def go() -> Any:
        sid = await verified(svc)
        return await book(svc, sid, await offer(svc, sid))

    reply = run(go())
    data = v.assert_op_response(reply.body, kind="OP_BOOKED", retryable=False,
                                session_after="BOOKED_VERIFIED", callback=False)
    assert v.PROVIDER_DISPLAY in data["text"] and v.LOCATION_DISPLAY in data["text"]
    assert data["confirmation"]["provider_display"] == v.PROVIDER_DISPLAY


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
                         session_after="PENDING_STAFF", callback=True)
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


# --- CP5: finalization branches, pointer, immutable responses (I7, A1, A2) ----------------------


@pytest.mark.parametrize(("end", "outcome"), [("done", "DECLINED"), ("declined", "DECLINED"),
                                              ("disconnect", "ABANDONED")])
def test_vb1_t44_end_then_conflict_is_f_fail_ii(install: v.VB1Install, svc: Any, sim: Any,
                                                end: str, outcome: str) -> None:
    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        sim.external_book(v.CLINIC_A, "SLOT-NY-0001", "P2")
        sim.arm("delay_commit")
        task = asyncio.create_task(book(svc, sid, o))
        await asyncio.sleep(0.2)
        await svc.end(v.auth(), sid, end)
        sim.disarm()
        return sid, await task

    sid, reply = run(go())
    v.assert_op_response(reply.body, kind="OP_CONFLICT", retryable=False, session_after=outcome,
                         callback=False)
    v.assert_session(install, sid, status=outcome, failures=1)
    v.assert_items(install, sid, set())


@pytest.mark.parametrize("result", ["verified", "conflict"])
def test_vb1_t46_t47_handoff_during_booking(install: v.VB1Install, svc: Any, sim: Any,
                                            result: str) -> None:
    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        if result == "conflict":
            sim.external_book(v.CLINIC_A, "SLOT-NY-0001", "P2")
        sim.arm("delay_commit")
        task = asyncio.create_task(book(svc, sid, o))
        await asyncio.sleep(0.2)
        await svc.handoff(v.auth(), sid, "staff_request")
        sim.disarm()
        return sid, await task

    sid, reply = run(go())
    if result == "verified":
        v.assert_op_response(reply.body, kind="OP_BOOKED", retryable=False,
                             session_after="BOOKED_VERIFIED", callback=True)
        v.assert_session(install, sid, status="BOOKED_VERIFIED")
    else:
        v.assert_op_response(reply.body, kind="OP_CONFLICT", retryable=False,
                             session_after="PENDING_STAFF", callback=True)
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


@pytest.mark.parametrize("item_fault_attempts", [1])
@pytest.mark.parametrize("branch", ["i", "iii"])
def test_vb1_t52a_t68_item_fault_retried_in_place_persists_once(
        install: v.VB1Install, svc: Any, sim: Any, branch: str, item_fault_attempts: int) -> None:
    """X29 with Codex correction 1: relative oracle (unchanged, then plus one)."""
    async def go() -> tuple[str, int, Any]:
        sid = await verified(svc)
        if branch == "iii":  # two prior definitive failures (initial counter 2)
            for n in range(2):
                o = await offer(svc, sid, "SLOT-NY-0002")
                sim.arm("validation_error")
                await book(svc, sid, o, cop=f"pre-{n}")
        before = int(v.session_row(install, sid)["failures"])
        if branch == "i":
            v.as_role(install, v.OWNER, "UPDATE {schema}.m05_vb_call_sessions SET"
                      " handoff_reasons = ARRAY['staff_request'] WHERE session_id = %s", (sid,))
        v.set_hook(install, "m05_vb_book_record", item_fault_attempts)
        o = await offer(svc, sid)
        sim.arm("validation_error")
        return sid, before, await book(svc, sid, o, cop="op-final")

    sid, before, reply = run(go())
    ops = [o for o in v.ops_of(install, sid) if o["client_op_id"] == "op-final"]
    assert len(ops) == 1 and ops[0]["state"] == "FAILED" and ops[0]["terminal_at"] is not None
    assert reply.body == ops[0]["response_json"]  # persisted once; the reply IS the stored bytes
    v.assert_session(install, sid, status="PENDING_STAFF", failures=before + 1)
    v.assert_items(install, sid, {("staff_request" if branch == "i" else "retry_limit", "")})


# --- T66: immutable terminal-operation replay (v1r6 A4; Codex correction 3) ----------------------


@pytest.mark.parametrize(("profile", "result"), [("athena-sim", "conflict"),
                                                 ("athena-sim", "rejected"),
                                                 ("generic-sim", "rejected")])
def test_vb1_t66_iv_failure_replay_survives_later_booking_expiry_and_rule_change(
        install: v.VB1Install, svc: Any, sim: Any, clock: v.FakeClock, profile: str,
        result: str) -> None:
    async def go() -> tuple[str, Any, list[Any], dict[str, int]]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        if result == "conflict":
            sim.external_book(v.CLINIC_A, "SLOT-NY-0001", "P2")
        else:
            sim.arm("validation_error")
        first = await book(svc, sid, o)
        calls = dict(sim.calls)
        replays = [await book(svc, sid, o)]
        replays += list(await asyncio.gather(book(svc, sid, o), book(svc, sid, o)))
        counters = {k: sim.calls[k] - calls.get(k, 0) for k in sim.calls}
        b = await offer(svc, sid, "SLOT-NY-0002")                    # (a) op B books
        assert body(await book(svc, sid, b, cop="op-b"))["kind"] == "OP_BOOKED"
        replays.append(await book(svc, sid, o))
        clock.advance(hours=3)                                       # (c) handle expired
        replays.append(await book(svc, sid, o))
        v.admin(install, "UPDATE {schema}.m05_vb_clinic_bindings SET rules ="
                " jsonb_set(rules, '{open_hours,D-NY}', '[\"16:00\",\"17:00\"]')"
                f" WHERE clinic_id = '{v.CLINIC_A}'")               # (d) rule changed
        replays.append(await book(svc, sid, o))
        return sid, first, replays, counters

    sid, first, replays, counters = run(go())
    kind = "OP_CONFLICT" if result == "conflict" else "OP_REJECTED"
    v.assert_op_response(first.body, kind=kind, retryable=True, session_after="VERIFIED",
                         callback=False)
    stored = [o for o in v.ops_of(install, sid) if o["client_op_id"] == "op-1"][0]
    assert stored["response_json"] == first.body
    assert all(r.body == first.body for r in replays), [r.body for r in replays]
    assert all(n == 0 for n in counters.values()), counters  # replays made no adapter call
    v.assert_session(install, sid, status="BOOKED_VERIFIED", failures=1)


@pytest.mark.parametrize("finalizer", ["end_declined", "abandon"])
def test_vb1_t66_iv_failure_replay_after_session_finalized(
        install: v.VB1Install, svc: Any, sim: Any, clock: v.FakeClock, finalizer: str) -> None:
    async def go() -> tuple[Any, list[Any], Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        sim.external_book(v.CLINIC_A, "SLOT-NY-0001", "P2")
        first = await book(svc, sid, o)
        if finalizer == "end_declined":
            await svc.end(v.auth(), sid, "declined")
        else:
            clock.advance(minutes=31)
            await v.sweepers(install, sim, clock).sweep_abandon()
        o2 = await offer(svc, sid, "SLOT-NY-0002")
        return first, [await book(svc, sid, o)], await book(svc, sid, o2, cop="op-new")

    first, replays, new = run(go())
    assert all(r.body == first.body for r in replays)
    assert body(new)["kind"] == "SESSION_CLOSED"


@pytest.mark.parametrize(("branch", "end"), [("i", None), ("ii", "done"), ("ii", "declined"),
                                             ("ii", "disconnect")])
def test_vb1_t66_terminal_failure_branches_replay_byte_identical(
        install: v.VB1Install, svc: Any, sim: Any, branch: str, end: str | None) -> None:
    async def go() -> tuple[Any, Any, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        sim.external_book(v.CLINIC_A, "SLOT-NY-0001", "P2")
        sim.arm("delay_commit")
        task = asyncio.create_task(book(svc, sid, o))
        await asyncio.sleep(0.2)
        if branch == "i":
            await svc.handoff(v.auth(), sid, "staff_request")
        else:
            await svc.end(v.auth(), sid, str(end))
        sim.disarm()
        first = await task
        return first, await book(svc, sid, o), await book(svc, sid, o | {"slot_ref": "X"})

    first, replay, changed = run(go())
    assert replay.body == first.body and body(first)["kind"] == "OP_CONFLICT"
    assert body(changed)["kind"] == "CHANGED_PAYLOAD"


# --- T27 / T33' / C4: isolation and no holds ----------------------------------------------------


def test_vb1_t27_other_clinic_ids_are_refused_and_rows_unchanged(install: v.VB1Install,
                                                                 svc: Any) -> None:
    async def go() -> tuple[str, Any]:
        sid_b = await verified(svc, v.auth("CRED-B", "LINE-B1"), "+15550100009")
        o_b = await offer(svc, sid_b, "SLOT-B-0001", a=v.auth("CRED-B", "LINE-B1"))
        sid_a = await verified(svc)
        return sid_b, await book(svc, sid_a, o_b)

    sid_b, reply = run(go())
    assert body(reply)["kind"] in ("OFFER_INVALID", "SESSION_NOT_FOUND")
    v.assert_session(install, sid_b, status="VERIFIED")
    for gw_name in ("book_intent", "late_receive", "late_claim", "late_finish"):
        out = v.gw(install, gw_name, {"clinic_id": v.CLINIC_A, "session_id": sid_b},
                   rollback=True)
        assert out["outcome"] == "error" and out.get("sqlstate") != "P0001", (gw_name, out)


def test_vb1_t33_no_hold_or_release_calls(install: v.VB1Install, svc: Any, sim: Any) -> None:
    async def go() -> None:
        sid = await verified(svc)
        await book(svc, sid, await offer(svc, sid))

    run(go())
    assert (sim.calls["hold"], sim.calls["release"]) == (0, 0)
    assert sim.calls["book"] == 1


# --- CP7: T26 logs carry none of the R13 forbidden values ---------------------------------------

#: distinctive synthetic sentinel patient (added to clinic A's simulator data for T26 only)
SENTINEL = {"patient_ref": "PREF-SENTINEL-7Q2", "phone": "+15550100777",
            "name": "Synthetic Sentinel Zqx", "dob": "1966-06-06"}


def _record_text(records: list[logging.LogRecord]) -> str:
    """Everything a handler could emit: message, args, and every extra attribute."""
    return "\n".join(f"{r.getMessage()} {r.args!r} {r.__dict__!r}" for r in records)


def _assert_absent(text: str, forbidden: dict[str, str]) -> None:
    leaked = sorted(name for name, value in forbidden.items() if value and value in text)
    assert not leaked, f"forbidden values in logs: {leaked}"


def test_vb1_t26_control() -> None:
    """(c) mutation control: the scanner catches each kind of sentinel when it IS logged."""
    forbidden = {"phone": SENTINEL["phone"], "op_ref": "f" * 32, "body": '{"kind":"OP_BOOKED"}'}
    record = logging.LogRecord("haloflow.m05.vb_booking", logging.INFO, __file__, 1,
                               "booked %s", (SENTINEL["phone"],), None)
    with pytest.raises(AssertionError, match="phone"):
        _assert_absent(_record_text([record]), forbidden)
    extra = logging.LogRecord("x", logging.INFO, __file__, 1, "ok", (), None)
    extra.__dict__["op"] = "f" * 32
    with pytest.raises(AssertionError, match="op_ref"):
        _assert_absent(_record_text([extra]), forbidden)
    _assert_absent(_record_text([logging.LogRecord("x", logging.INFO, __file__, 1,
                                                   "session %s", (str(uuid.uuid4()),),
                                                   None)]), forbidden)


@pytest.mark.parametrize("profile", PROFILES)
def test_vb1_t26_logs_carry_no_forbidden_values(install: v.VB1Install, sim: Any,
                                                clock: v.FakeClock, profile: str,
                                                caplog: pytest.LogCaptureFixture) -> None:
    from haloflow.synthetic.vb_scheduler_sim import SimPatient

    sim.clinics[v.CLINIC_A].patients[SENTINEL["patient_ref"]] = SimPatient(
        SENTINEL["patient_ref"], SENTINEL["phone"], SENTINEL["name"], SENTINEL["dob"])
    caplog.set_level(logging.DEBUG)
    service = v.service(install, sim, clock)

    async def go() -> tuple[str, dict[str, Any], Any]:
        sid = await opened(service)
        await service.identify(v.auth(), sid, SENTINEL["phone"])
        assert body(await service.verify(v.auth(), sid, {"dob": SENTINEL["dob"]}))["kind"] == \
            "VERIFIED"
        o = await offer(service, sid)
        reply = await book(service, sid, o)
        await service.handoff(v.auth(), sid, "staff_request")
        await service.end(v.auth(), sid, "done")
        await v.sweepers(install, sim, clock).sweep_handoff()
        return sid, o, reply

    sid, o, reply = run(go())
    op = v.ops_of(install, sid)[0]
    ref = str(v.q(install, "SELECT op_ref FROM {schema}.m05_vb_operations WHERE op_id = %s",
                  (op["op_id"],))[0][0])
    forbidden = {**SENTINEL, "handle": o["handle"], "handle_sha256": v.sha(o["handle"]),
                 "op_ref": ref, "credential": v.TOKENS["CRED-A"],
                 "credential_sha256": v.sha(v.TOKENS["CRED-A"]),
                 "appointment_ref": str(op["appointment_ref"] or ""), "body": reply.body}
    assert caplog.records, "the full run logged nothing (T26 needs real log output)"
    _assert_absent(_record_text(caplog.records), forbidden)  # permitted UUIDs/codes may appear
