"""SUPPLEMENTAL CP5 amendment L2 evidence (NOT a frozen VB1 test). SYNTHETIC ONLY.

Governing: claude_vb1-cp5-amendment-l2-2026-12-09 and the Codex ruling
codex_vb1-cp5-amendment-l2-review ("Evidence required in the CP5 implementation packet"). L2
lets offers be minted on a VERIFIED or BOOKED_VERIFIED session (service gate
`VoiceBookingService.offers`, SQL gate in `m05_vb_offer_mint`); every other status stays
NOT_VERIFIED, and handles minted after a booking are unusable for another booking (B1 answers
SESSION_CLOSED to a new client_op_id before it reads an offer). Every phone, patient, slot,
credential and display string is invented; nothing here is approved patient-facing wording.

Rows:

1. L2-INERT[profile]: book once, mint a fresh offer, a new client_op_id -> SESSION_CLOSED with
   nothing written, replay -> the original bytes.
2. L2-REFUSED-SERVICE[state]: offers() -> 409 NOT_VERIFIED before any availability search,
   write-free; in-row control: the same service and simulator search and mint for a VERIFIED
   session.
3. L2-REFUSED-GATEWAY[state]: direct m05_vb_offer_mint -> NOT_VERIFIED, write-free; in-row
   control: the same command aimed at a VERIFIED session mints that very handle.
4. L2-NULL-PATIENT: the gateway's own patient_ref IS NULL guard on a VERIFIED session.
5. L2-VERIFIED-CONTROL / L2-BOOKED-CONTROL: positive mints carrying the session's patient_ref.

How each refused state is reached (rows 2 and 3 share `_in_state`): OPEN = session_open then
identify with P1's phone (CANDIDATES: OPEN with the unverified hint patient_ref P1); BOOKING = a
real booking claimed by B1 and HELD at the `after_lease_check` pause point; PENDING_STAFF =
handoff staff_request (H1 + H2) on a VERIFIED session; DECLINED = end 'declined'; ABANDONED = end
'disconnect'; REFUSED = OWNER-BUILT (`v.owner_insert_session`): no gateway or service path sets
REFUSED (no SQL body writes that status). Every refused state carries patient_ref P1, so in the
gateway rows only the STATUS clause of the mint gate can refuse (the null-patient clause is
row 4's subject).
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from typing import Any, Final

import pytest
import test_vb1_postgres as base
import vb1_support as v
import vb1_world as w

install, sim, clock, svc = base.install, base.sim, base.clock, base.svc
body, run, verified, offer, book = base.body, base.run, base.verified, base.offer, base.book

pytestmark = pytest.mark.postgres

A: Final = v.CLINIC_A
BOUND: Final = 20.0
GW_VERIFY: Final = "m05_vb_verify_record"
REFUSED_STATES: Final = ("OPEN", "BOOKING", "PENDING_STAFF", "DECLINED", "REFUSED",
                         "ABANDONED")

Probe = Callable[[str], Awaitable[dict[str, Any]]]


@pytest.fixture
def world(install: v.VB1Install) -> w.World:
    return w.build_world(install)


# --- shared helpers ------------------------------------------------------------------------------


def _snap(inst: v.VB1Install) -> dict[str, Any]:
    """Every VB1 row of both clinics (whole rows, to_jsonb)."""
    return {c: w.snapshot(inst, c) for c in (v.CLINIC_A, v.CLINIC_B)}


def _owner(inst: v.VB1Install, statement: str, params: tuple[Any, ...] = ()) -> None:
    out = v.as_role(inst, v.OWNER, statement, params)
    assert out["outcome"] == "success", out


def _full(inst: v.VB1Install, sid: str) -> str:
    """The WHOLE session row (to_jsonb), last_activity_at and finalized_at included."""
    rows = v.q(inst, "SELECT to_jsonb(s)::text FROM {schema}.m05_vb_call_sessions s"
               " WHERE s.session_id = %s", (sid,))
    assert len(rows) == 1, rows
    return str(rows[0][0])


def _op_full(inst: v.VB1Install, op_id: str) -> str:
    """The WHOLE operation row (to_jsonb): state, response_json, terminal_at, lease, ..."""
    rows = v.q(inst, "SELECT to_jsonb(o)::text FROM {schema}.m05_vb_operations o"
               " WHERE o.op_id = %s", (op_id,))
    assert len(rows) == 1, rows
    return str(rows[0][0])


def _status_patient(inst: v.VB1Install, sid: str) -> tuple[Any, ...]:
    return tuple(v.q(inst, "SELECT status, patient_ref FROM {schema}.m05_vb_call_sessions"
                     " WHERE session_id = %s", (sid,))[0])


def _offer_rows(inst: v.VB1Install, handle_sha256: str) -> list[tuple[Any, ...]]:
    """(session_id, patient_ref, consumed_by_op) of the offer row(s) with this handle hash."""
    return [tuple(r) for r in v.q(
        inst, "SELECT session_id::text, patient_ref, consumed_by_op::text FROM"
        " {schema}.m05_vb_offers WHERE handle_sha256 = %s", (handle_sha256,))]


def _n_offers(inst: v.VB1Install, sid: str) -> int:
    return int(v.q(inst, "SELECT count(*) FROM {schema}.m05_vb_offers WHERE session_id = %s",
                   (sid,))[0][0])


def _mint_cmd(world: w.World, sid: str) -> dict[str, Any]:
    """The world's VALID own-clinic mint command (one SLOT-NY-0001 spec under the seeded rules,
    a fresh handle hash), aimed at `sid`; only session_id differs from the accepted CP3
    command builder (which asserts the exact COMMAND_KEYS)."""
    return {**w.command(world, "m05_vb_offer_mint", A), "session_id": sid}


def _handle_of(cmd: dict[str, Any]) -> str:
    (spec,) = cmd["offers"]
    return str(spec["handle_sha256"])


def _confirmation(s: Any, start_local: str = "2027-03-15T10:30:00-04:00") -> dict[str, str]:
    (appt,) = s.active_appointments(A)
    return {"appointment_ref": appt.appointment_ref, "start_local": start_local,
            "time_zone": v.NY, "provider_display": v.PROVIDER_DISPLAY,
            "location_display": v.LOCATION_DISPLAY}


async def _in_state(state: str, inst: v.VB1Install, s: Any, clk: v.FakeClock,
                    probe: Probe) -> dict[str, Any]:
    """Reach `state` for clinic A through the normal service / gateway flows (REFUSED: owner-
    built, no flow reaches it), assert the precondition (status = `state`, patient_ref P1),
    run `probe(session_id)` while the session is in that state, then clean up. BOOKING: the
    booking is HELD at `after_lease_check` for the whole probe; it is released and awaited only
    afterwards (bounded, non-cancelling) and its reply kind is recorded as `booking_kind`.
    Cleanup (`finally`) only releases and settles; it never decides an outcome."""
    p = v.Pauses()
    s1 = v.service(inst, s, clk, "w1", p)
    if state == "REFUSED":
        sid = v.owner_insert_session(inst, "REFUSED")  # owner-built: no path sets REFUSED
    elif state == "OPEN":
        sid = await base.opened(s1)
        await s1.identify(v.auth(), sid, base.P1_PHONE)  # CANDIDATES: OPEN + hint P1
    else:
        sid = await verified(s1)
    if state == "BOOKING":
        o = await offer(s1, sid)
        p.hold("after_lease_check")
        task = asyncio.create_task(book(s1, sid, o))
        try:
            await asyncio.wait_for(p.reached("after_lease_check"), BOUND)
            v.assert_session(inst, sid, status="BOOKING")
            assert _status_patient(inst, sid) == ("BOOKING", "P1"), _status_patient(inst, sid)
            out = await probe(sid)
            assert v.session_row(inst, sid)["status"] == "BOOKING", "left BOOKING during probe"
            p.release("after_lease_check")
            done, _pending = await asyncio.wait({task}, timeout=BOUND)
            assert task in done, "the held booking did not finish after release"
            out["booking_kind"] = body(task.result())["kind"]
            return out
        finally:
            with contextlib.suppress(KeyError):
                p.release("after_lease_check")
            await v.settle(task)
    if state == "PENDING_STAFF":
        await s1.handoff(v.auth(), sid, "staff_request")
    elif state == "DECLINED":
        await s1.end(v.auth(), sid, "declined")
    elif state == "ABANDONED":
        await s1.end(v.auth(), sid, "disconnect")
    assert _status_patient(inst, sid) == (state, "P1"), _status_patient(inst, sid)
    return await probe(sid)


# --- 1. L2-INERT ---------------------------------------------------------------------------------


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_cp5_l2_inert_post_booking_offer(install: v.VB1Install, svc: Any, sim: Any,
                                             profile: str) -> None:
    """CP5 L2-INERT[profile] (Codex L2 ruling, first bullet): the normal flow books once
    (OP_BOOKED, session BOOKED_VERIFIED). offers() on that session then answers 200 OFFERS with
    a non-empty list (asserted on the reply itself, so a gate refusal shows as NOT_VERIFIED, not
    as T36's KeyError), after exactly one availability search; the fresh SLOT-NY-0002 offer row
    carries the session's patient P1 and is unconsumed. Booking it with a NEW client_op_id ->
    409 SESSION_CLOSED, and: exactly one operation row (no op-2), sim book calls 1, the fresh
    offer still unconsumed, the session row and the original operation row (the whole row:
    state, response_json, terminal_at, ...) byte-identical, both clinics' rows unchanged. A
    replay of op-1 returns the original bytes (= the stored response), also write-free.
    Discriminates: dropping BOOKED_VERIFIED from EITHER offers gate (service gate: 409
    NOT_VERIFIED with no search; SQL gate: 409 NOT_VERIFIED after the search), and any change
    that lets a post-booking handle be claimed (a second op, a second book call, a consumed
    offer, a reopened session or a rewritten original operation)."""
    async def go() -> dict[str, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        first = await book(svc, sid, o)
        searches = sim.calls["search_open_slots"]
        again = await svc.offers(v.auth(), sid, "VT-1")
        r: dict[str, Any] = {"sid": sid, "o": o, "first": first, "again": again,
                             "searches": sim.calls["search_open_slots"] - searches}
        if (again.status, body(again).get("kind")) != (200, "OFFERS"):
            return r  # the refusal is decided on the reply below, not by a KeyError here
        o2 = next((x for x in body(again)["offers"] if x["slot_ref"] == "SLOT-NY-0002"), None)
        r["o2"] = o2
        if o2 is None:
            return r
        op = v.op_id_of(install, sid, "op-1")
        r["before"] = {"session": _full(install, sid), "op": _op_full(install, op),
                       "snap": _snap(install), "book": sim.calls["book"]}
        r["new"] = await book(svc, sid, o2, cop="op-2")
        r["after_new"] = {"session": _full(install, sid), "op": _op_full(install, op),
                          "snap": _snap(install), "book": sim.calls["book"]}
        r["replay"] = await book(svc, sid, o)  # op-1, the original handle and fields
        r["after_replay"] = {"session": _full(install, sid), "op": _op_full(install, op),
                             "snap": _snap(install), "book": sim.calls["book"]}
        return r

    r = run(go())
    sid = r["sid"]
    op = v.op_id_of(install, sid, "op-1")
    v.assert_op_response(r["first"].body, kind="OP_BOOKED", retryable=False,
                         session_after="BOOKED_VERIFIED", callback=None, op_id=op,
                         client_op_id="op-1", confirmation=_confirmation(sim))
    # the post-booking offers reply, asserted directly (an L2 gate refusal shows here)
    again = r["again"]
    assert (again.status, body(again).get("kind")) == (200, "OFFERS"), again.body
    assert body(again)["offers"], "OFFERS with an empty list after the booking"
    assert r["searches"] == 1, r["searches"]
    o2 = r["o2"]
    assert o2 is not None, again.body
    assert _offer_rows(install, v.sha(o2["handle"])) == [(sid, "P1", None)]
    # the new client_op_id is refused before any offer read, claim or adapter call
    new = r["new"]
    assert (new.status, body(new)["kind"]) == (409, "SESSION_CLOSED"), new.body
    assert r["after_new"] == r["before"], "the refused attempt wrote"
    assert [x["op_id"] for x in v.ops_of(install, sid)] == [op]
    assert v.q(install, "SELECT count(*) FROM {schema}.m05_vb_operations WHERE session_id = %s"
               " AND client_op_id = 'op-2'", (sid,)) == [(0,)]
    assert sim.calls["book"] == 1
    assert _offer_rows(install, v.sha(o2["handle"])) == [(sid, "P1", None)]
    row = v.op_row(install, op)
    assert (row["state"], row["response_json"]) == ("VERIFIED", r["first"].body), row
    assert row["terminal_at"] is not None, row
    v.assert_session(install, sid, status="BOOKED_VERIFIED", last_op=op, failures=0)
    # replay of the first client_op_id: the original bytes, nothing written
    assert r["replay"].body == r["first"].body == v.stored_response(install, op)
    assert r["after_replay"] == r["before"], "the replay wrote"


# --- 2. L2-REFUSED-SERVICE -----------------------------------------------------------------------


@pytest.mark.parametrize("state", REFUSED_STATES)
def test_vb1_cp5_l2_refused_service(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                    state: str) -> None:
    """CP5 L2-REFUSED-SERVICE[state] (Codex L2 ruling, second bullet, service gate): on a valid,
    state-consistent session in `state` (reached as the module docstring lists; REFUSED is
    owner-built), offers() -> 409 NOT_VERIFIED with no offers in the body; the ONLY gateway the
    probing service called is the write-free LOOKUP (no mint); the adapter's search_open_slots
    count is unchanged (the refusal precedes the availability search); both clinics' rows are
    byte-identical. In-row CONTROL: the same probing service and simulator, on a VERIFIED
    session, search once and answer 200 OFFERS (so an unchanged counter is not a dead
    counter). Discriminates widening the service gate to `state` (a search and a mint call
    happen even though the SQL gate still refuses afterwards) and moving the status check
    after the search."""
    async def go() -> dict[str, Any]:
        s2 = v.service(install, sim, clock, "w2")

        async def probe(sid: str) -> dict[str, Any]:
            before, searches = _snap(install), sim.calls["search_open_slots"]
            seen = len(s2.gateways.calls)
            reply = await s2.offers(v.auth(), sid, "VT-1")
            return {"reply": reply, "before": before, "after": _snap(install),
                    "searches": sim.calls["search_open_slots"] - searches,
                    "gateways": list(s2.gateways.calls[seen:])}

        r = await _in_state(state, install, sim, clock, probe)
        ok_sid = await verified(s2)
        searches = sim.calls["search_open_slots"]
        r["control"] = await s2.offers(v.auth(), ok_sid, "VT-1")
        r["control_searches"] = sim.calls["search_open_slots"] - searches
        return r

    r = run(go())
    reply = r["reply"]
    assert (reply.status, body(reply)["kind"]) == (409, "NOT_VERIFIED"), reply.body
    assert "offers" not in body(reply), reply.body
    assert r["gateways"] == [GW_VERIFY], r["gateways"]
    assert r["searches"] == 0, f"{state}: availability searched before the refusal"
    assert r["after"] == r["before"], f"{state}: the refused offers request wrote"
    if state == "BOOKING":
        assert r["booking_kind"] == "OP_BOOKED", r["booking_kind"]  # fixture validity
    control = r["control"]
    assert (control.status, body(control)["kind"]) == (200, "OFFERS"), control.body
    assert body(control)["offers"] and r["control_searches"] == 1, control.body


# --- 3. L2-REFUSED-GATEWAY -----------------------------------------------------------------------


@pytest.mark.parametrize("state", REFUSED_STATES)
def test_vb1_cp5_l2_refused_gateway(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                    world: w.World, state: str) -> None:
    """CP5 L2-REFUSED-GATEWAY[state] (Codex L2 ruling, second bullet, SQL gate): a VALID
    own-clinic m05_vb_offer_mint command aimed at the session in `state` (patient_ref P1, so
    only the status clause can refuse) -> exactly {"outcome": "NOT_VERIFIED"} (no scope
    disclosed), no offer row with its handle, both clinics' rows byte-identical (the BOOKING
    case while the booking is still held). In-row CONTROL: the same command, only session_id
    changed to a VERIFIED session, mints that very handle. Discriminates widening the SQL gate
    to `state` (the handle is minted for the refused session) independently of the service
    gate."""
    cmd = _mint_cmd(world, world.clinics[A].sessions["ver"])
    handle = _handle_of(cmd)

    async def go() -> dict[str, Any]:
        async def probe(sid: str) -> dict[str, Any]:
            before = _snap(install)
            out = v.gw(install, "offer_mint", {**cmd, "session_id": sid})
            return {"out": out, "before": before, "after": _snap(install)}

        r = await _in_state(state, install, sim, clock, probe)
        r["ok_sid"] = await verified(v.service(install, sim, clock, "w2"))
        return r

    r = run(go())
    assert w.assert_success(r["out"]) == {"outcome": "NOT_VERIFIED"}, r["out"]
    assert r["after"] == r["before"], f"{state}: the refused mint wrote"
    assert _offer_rows(install, handle) == [], f"{state}: the refused handle exists"
    if state == "BOOKING":
        assert r["booking_kind"] == "OP_BOOKED", r["booking_kind"]  # fixture validity
    ok = w.assert_success(v.gw(install, "offer_mint", {**cmd, "session_id": r["ok_sid"]}))
    assert (ok["outcome"], ok["minted"]) == ("MINTED", [handle]), ok
    assert _offer_rows(install, handle) == [(r["ok_sid"], "P1", None)]


# --- 4. L2-NULL-PATIENT --------------------------------------------------------------------------


def test_vb1_cp5_l2_null_patient_gateway(install: v.VB1Install, world: w.World) -> None:
    """CP5 L2-NULL-PATIENT (Codex L2 ruling: "retain the gateway's null-patient refusal"): a
    VERIFIED session whose patient_ref is NULL is OWNER-BUILT (v.owner_insert_session, then one
    disclosed owner UPDATE): no gateway reaches it, because verify_record sets VERIFIED only
    together with a patient_ref (VERIFIED kind, or DOB_CHECK on a stored hint), so this clause
    is the mint gateway's own defence in depth. A valid command -> exactly
    {"outcome": "NOT_VERIFIED"}, both clinics byte-identical. CONTROL: an identical
    owner-built VERIFIED session that keeps patient_ref P1 mints the same handle with P1.
    Discriminates dropping the `patient_ref IS NULL` clause (a NULL-patient insert would fail
    the NOT NULL column instead of answering NOT_VERIFIED, or mint)."""
    sid = v.owner_insert_session(install, "VERIFIED")
    _owner(install, "UPDATE {schema}.m05_vb_call_sessions SET patient_ref = NULL"
           " WHERE session_id = %s", (sid,))
    assert _status_patient(install, sid) == ("VERIFIED", None)
    cmd = _mint_cmd(world, sid)
    handle = _handle_of(cmd)
    before = _snap(install)
    out = v.gw(install, "offer_mint", cmd)
    assert w.assert_success(out) == {"outcome": "NOT_VERIFIED"}, out
    assert _snap(install) == before
    ctl = v.owner_insert_session(install, "VERIFIED")
    assert _status_patient(install, ctl) == ("VERIFIED", "P1")
    ok = w.assert_success(v.gw(install, "offer_mint", {**cmd, "session_id": ctl}))
    assert (ok["outcome"], ok["minted"]) == ("MINTED", [handle]), ok
    assert _offer_rows(install, handle) == [(ctl, "P1", None)]


# --- 5. L2-VERIFIED-CONTROL / L2-BOOKED-CONTROL --------------------------------------------------


def _assert_minted_for(install: v.VB1Install, world: w.World, sid: str) -> None:
    """Direct mint on `sid` -> MINTED with exactly the command's handle (dropped 0); exactly one
    new offer row, on this session, carrying the SESSION's patient_ref (read from its row),
    unconsumed; the session row byte-identical (minting never reopens or touches it); clinic
    B's rows unchanged."""
    cmd = _mint_cmd(world, sid)
    handle = _handle_of(cmd)
    (status, patient) = _status_patient(install, sid)
    row, n, other = _full(install, sid), _n_offers(install, sid), w.snapshot(install, v.CLINIC_B)
    ok = w.assert_success(v.gw(install, "offer_mint", cmd))
    assert ok.get("outcome") == "MINTED", f"{status}: mint refused: {ok}"
    assert (ok["minted"], ok["dropped"]) == ([handle], 0), ok
    assert patient == "P1", (status, patient)
    assert _offer_rows(install, handle) == [(sid, patient, None)]
    assert _n_offers(install, sid) == n + 1
    assert _full(install, sid) == row, f"minting changed the {status} session row"
    assert w.snapshot(install, v.CLINIC_B) == other


def test_vb1_cp5_l2_verified_control(install: v.VB1Install, svc: Any,
                                     world: w.World) -> None:
    """CP5 L2-VERIFIED-CONTROL (positive control, Codex L2 ruling: "the positive VERIFIED
    control"): a VERIFIED session reached through the service flow (open, identify, DOB
    verify); a direct valid mint -> MINTED, the inserted offer row carries the session's own
    patient_ref (P1), unconsumed; the session row unchanged. Proves the refusal rows' command
    is mintable and that the mint gate still admits VERIFIED (an over-narrowed gate fails)."""
    sid = run(verified(svc))
    assert _status_patient(install, sid) == ("VERIFIED", "P1")
    _assert_minted_for(install, world, sid)


def test_vb1_cp5_l2_booked_verified_control(install: v.VB1Install, svc: Any, sim: Any,
                                            world: w.World) -> None:
    """CP5 L2-BOOKED-CONTROL (the L2 SQL gate, direct): a BOOKED_VERIFIED session reached
    through the normal flow (one OP_BOOKED); a direct valid mint -> MINTED, the inserted offer
    row carries the session's own patient_ref (P1), unconsumed; the session row and the
    operation row byte-identical (minting neither reopens the session nor touches the
    booking), still one operation and one book call. Discriminates removing BOOKED_VERIFIED
    from the SQL mint gate alone (NOT_VERIFIED here), with no service code on the path."""
    async def go() -> str:
        sid = await verified(svc)
        await book(svc, sid, await offer(svc, sid))
        return sid

    sid = run(go())
    op = v.op_id_of(install, sid, "op-1")
    v.assert_session(install, sid, status="BOOKED_VERIFIED", last_op=op, failures=0)
    assert _status_patient(install, sid) == ("BOOKED_VERIFIED", "P1")
    op_row = _op_full(install, op)
    _assert_minted_for(install, world, sid)
    assert _op_full(install, op) == op_row
    assert [x["op_id"] for x in v.ops_of(install, sid)] == [op]
    assert sim.calls["book"] == 1
