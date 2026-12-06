"""VB1 T66: immutable terminal-operation replay, the explicit v1r6 A4 matrix (Codex CP0 F4),
on a REAL t238 tenant.

Matrix:
- F-fail branches (i), (ii) done / declined / disconnect, (iii), (iv) x results athena-sim
  CONFLICT, athena-sim REJECTED, generic-sim REJECTED (generic has no definitive CONFLICT);
- (iv) x later session events: op B books, handle expiry, rule change, E declined, H2,
  SW abandon;
- F-ok per profile, before and after later events;
- HTTP: the ORIGINAL book response bytes and sequential + concurrent HTTP replays equal the
  stored `response_json` bytes (no reserialisation);
- F-unres X30 (T52b path, R dependent) is in test_vb1_recovery_postgres (CP6).

Every replay group is one sequential replay plus two concurrent replays from two workers; the
`counters` oracle (session row, every op row, items, observations, adapter calls,
appointments) is equal before and after EACH group. Changed payload and new-operation
behaviour are asserted per branch.

CP0 classification: every row is SKELETON-BLOCKED (CP5; the abandon event CP6). Deciding
assertions: `assert_op_response`, `stored_response`, `counters` (live:
test_vb1_checkers_postgres) and byte equality.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
import test_vb1_postgres as base
import vb1_http as http
import vb1_support as v

pytestmark = pytest.mark.postgres

install, sim, clock = base.install, base.sim, base.clock
run, body, offer, book, verified = base.run, base.body, base.offer, base.book, base.verified

RESULTS = [("athena-sim", "conflict"), ("athena-sim", "rejected"), ("generic-sim", "rejected")]
BRANCHES = [("i", None), ("ii", "done"), ("ii", "declined"), ("ii", "disconnect"),
            ("iii", None), ("iv", None)]


def _arm(sim: Any, result: str) -> None:
    if result == "conflict":
        sim.external_book(v.CLINIC_A, "SLOT-NY-0001", "P2")
    else:
        sim.arm("validation_error")


def _expected(branch: str, end: str | None) -> dict[str, Any]:
    """v1r6 A2 per branch: retryable, session_after, callback, items, failures."""
    if branch == "i":
        return {"retryable": False, "session_after": "PENDING_STAFF", "callback": v.CALLBACK,
                "items": {("staff_request", "")}, "failures": 1}
    if branch == "ii":
        return {"retryable": False, "callback": None, "items": set(), "failures": 1,
                "session_after": "ABANDONED" if end == "disconnect" else "DECLINED"}
    if branch == "iii":
        return {"retryable": False, "session_after": "PENDING_STAFF", "callback": v.CALLBACK,
                "items": {("retry_limit", "")}, "failures": 3}
    return {"retryable": True, "session_after": "VERIFIED", "callback": None, "items": set(),
            "failures": 1}


class Rig:
    """Two workers on one tenant: `svc` (with pauses) makes the original request, `other`
    makes H1 / E and the second concurrent replay."""

    def __init__(self, inst: Any, sim: Any, clock: v.FakeClock) -> None:
        self.inst, self.sim, self.clock = inst, sim, clock
        self.p = v.Pauses()
        self.svc = v.service(inst, sim, clock, "w1", pause=self.p)
        self.other = v.service(inst, sim, clock, "w2")

    async def terminal(self, branch: str, end: str | None, result: str
                       ) -> tuple[str, dict[str, Any], Any]:
        sid = await verified(self.svc)
        if branch == "iii":
            for n in range(2):
                o = await offer(self.svc, sid, "SLOT-NY-0002")
                self.sim.arm("validation_error")
                pre = await book(self.svc, sid, o, f"pre-{n}")
                assert body(pre)["kind"] == "OP_REJECTED", pre
        o = await offer(self.svc, sid)
        _arm(self.sim, result)
        if branch in ("i", "ii"):
            self.p.hold("after_lease_check")
            task = asyncio.create_task(book(self.svc, sid, o))
            try:
                await asyncio.wait_for(self.p.reached("after_lease_check"), 20)
                if branch == "i":
                    await self.other.handoff(v.auth(), sid, "staff_request")
                else:
                    await self.other.end(v.auth(), sid, str(end))
                self.p.release("after_lease_check")
                first = await asyncio.wait_for(task, 20)
            finally:
                await v.settle(task)
        else:
            first = await book(self.svc, sid, o)
        return sid, o, first

    async def replay_group(self, sid: str, o: dict[str, Any], cop: str = "op-1") -> list[str]:
        """One sequential replay, then two concurrent replays from two workers; asserts the
        counters are identical before and after; returns the reply bodies."""
        before = v.counters(self.inst, sid, self.sim)
        seq = await book(self.svc, sid, o, cop)
        conc = await asyncio.gather(book(self.svc, sid, o, cop), book(self.other, sid, o, cop))
        after = v.counters(self.inst, sid, self.sim)
        assert after == before, "a replay changed state or called the adapter"
        return [seq.body, *(r.body for r in conc)]


@pytest.mark.parametrize(("profile", "result"), RESULTS)
@pytest.mark.parametrize(("branch", "end"), BRANCHES)
def test_vb1_t66_failure_branch_replay_is_the_stored_bytes(
        install: v.VB1Install, sim: Any, clock: v.FakeClock, branch: str, end: str | None,
        profile: str, result: str) -> None:
    rig = Rig(install, sim, clock)
    want = _expected(branch, end)

    async def go() -> dict[str, Any]:
        sid, o, first = await rig.terminal(branch, end, result)
        replays = await rig.replay_group(sid, o)
        before = v.counters(install, sid, sim)
        changed = await book(rig.other, sid, o | {"start_utc": "2027-03-15T15:00:00Z"})
        assert v.counters(install, sid, sim) == before, "CHANGED_PAYLOAD changed state"
        o2 = await offer(rig.other, sid, "SLOT-NY-0002") if branch == "iv" else o
        new = await book(rig.other, sid, o2, "op-new")
        return {"sid": sid, "first": first, "replays": replays, "changed": changed,
                "new": new}

    r = run(go())
    sid = r["sid"]
    op = v.op_id_of(install, sid, "op-1")
    kind = "OP_CONFLICT" if result == "conflict" else "OP_REJECTED"
    v.assert_op_response(r["first"].body, kind=kind, retryable=want["retryable"],
                         session_after=want["session_after"], callback=want["callback"],
                         op_id=op, client_op_id="op-1")
    stored = v.stored_response(install, op)
    assert r["first"].body == stored
    assert r["replays"] == [stored] * 3
    assert body(r["changed"])["kind"] == "CHANGED_PAYLOAD"
    if branch == "iv":  # a new attempt proceeds; the failure count carries over
        assert body(r["new"])["kind"] == "OP_BOOKED", r["new"]
        v.assert_session(install, sid, status="BOOKED_VERIFIED", failures=1)
        v.assert_items(install, sid, set())
    else:  # a new client_op_id after a terminal session outcome
        assert body(r["new"])["kind"] == "SESSION_CLOSED", r["new"]
        v.assert_session(install, sid, status=want["session_after"],
                         failures=want["failures"])
        v.assert_items(install, sid, want["items"])
    assert v.stored_response(install, op) == stored


EVENTS = ["b_books", "expiry", "rule", "end_declined", "h2", "abandon"]


@pytest.mark.parametrize(("profile", "result"), RESULTS)
@pytest.mark.parametrize("event", EVENTS)
def test_vb1_t66_iv_replay_after_each_later_session_event(
        install: v.VB1Install, sim: Any, clock: v.FakeClock, event: str, profile: str,
        result: str) -> None:
    """X27/X28 and the H2 case (Codex CP0 F4): after each later event, a full replay group
    returns A's original bytes with the counters unchanged across THAT group; never
    SESSION_CLOSED, never B's response. The abandon event depends on SW abandon (CP6)."""
    rig = Rig(install, sim, clock)

    async def go() -> dict[str, Any]:
        sid, o, first = await rig.terminal("iv", None, result)
        group0 = await rig.replay_group(sid, o)
        if event == "b_books":
            b = await offer(rig.other, sid, "SLOT-NY-0002")
            assert body(await book(rig.other, sid, b, "op-b"))["kind"] == "OP_BOOKED"
        elif event == "expiry":
            clock.advance(hours=3)
        elif event == "rule":
            v.admin(install, "UPDATE {schema}.m05_vb_clinic_bindings SET rules ="
                    " jsonb_set(rules, '{open_hours,D-NY}', '[\"16:00\",\"17:00\"]')"
                    f" WHERE clinic_id = '{v.CLINIC_A}'")
        elif event == "end_declined":
            await rig.other.end(v.auth(), sid, "declined")
        elif event == "h2":
            await rig.other.handoff(v.auth(), sid, "staff_request")  # H1 + H2 (no pointer)
        else:
            clock.advance(minutes=31)
            await v.sweepers(install, sim, clock).sweep_abandon()
        group1 = await rig.replay_group(sid, o)
        return {"sid": sid, "first": first, "groups": group0 + group1}

    r = run(go())
    sid = r["sid"]
    op = v.op_id_of(install, sid, "op-1")
    kind = "OP_CONFLICT" if result == "conflict" else "OP_REJECTED"
    v.assert_op_response(r["first"].body, kind=kind, retryable=True, session_after="VERIFIED",
                         callback=None, op_id=op, client_op_id="op-1")
    assert r["groups"] == [v.stored_response(install, op)] * 6
    status = {"b_books": "BOOKED_VERIFIED", "expiry": "VERIFIED", "rule": "VERIFIED",
              "end_declined": "DECLINED", "h2": "PENDING_STAFF", "abandon": "ABANDONED"}[event]
    v.assert_session(install, sid, status=status, failures=1)
    v.assert_items(install, sid, {("staff_request", "")} if event == "h2" else set())


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_t66_f_ok_replay_before_and_after_later_events(install: v.VB1Install, sim: Any,
                                                           clock: v.FakeClock,
                                                           profile: str) -> None:
    rig = Rig(install, sim, clock)

    async def go() -> dict[str, Any]:
        sid = await verified(rig.svc)
        o = await offer(rig.svc, sid)
        first = await book(rig.svc, sid, o)
        groups = await rig.replay_group(sid, o)
        await rig.other.handoff(v.auth(), sid, "staff_request")
        groups += await rig.replay_group(sid, o)
        clock.advance(hours=3)
        groups += await rig.replay_group(sid, o)
        new = await book(rig.other, sid, o, "op-new")
        return {"sid": sid, "first": first, "groups": groups, "new": new}

    r = run(go())
    sid = r["sid"]
    op = v.op_id_of(install, sid, "op-1")
    (appt,) = sim.active_appointments(v.CLINIC_A)
    v.assert_op_response(r["first"].body, kind="OP_BOOKED", retryable=False,
                         session_after="BOOKED_VERIFIED", callback=None, op_id=op,
                         client_op_id="op-1",
                         confirmation={"appointment_ref": appt.appointment_ref,
                                       "start_local": "2027-03-15T10:30:00-04:00",
                                       "time_zone": v.NY,
                                       "provider_display": v.PROVIDER_DISPLAY,
                                       "location_display": v.LOCATION_DISPLAY})
    assert r["groups"] == [v.stored_response(install, op)] * 9
    assert body(r["new"])["kind"] == "SESSION_CLOSED"
    v.assert_session(install, sid, status="BOOKED_VERIFIED", failures=0)
    v.assert_items(install, sid, {("staff_request", "")})
    assert sim.calls["book"] == 1


@pytest.mark.parametrize(("profile", "outcome"), [("athena-sim", "booked"),
                                                  ("generic-sim", "booked"),
                                                  ("athena-sim", "conflict"),
                                                  ("athena-sim", "rejected"),
                                                  ("generic-sim", "rejected")])
def test_vb1_t66_http_original_and_replays_are_the_stored_bytes(
        install: v.VB1Install, sim: Any, clock: v.FakeClock, profile: str,
        outcome: str) -> None:
    """v1r6 A2 'the HTTP response for the request that terminalized the operation is exactly
    the stored bytes': the ORIGINAL HTTP book response, one sequential and two concurrent
    HTTP replays all have content == response_json.encode(); counters unchanged across the
    replays."""
    svc = v.service(install, sim, clock, "w1")
    svc2 = v.service(install, sim, clock, "w2")

    async def go() -> dict[str, Any]:
        app, app2 = http.app_for(svc), http.app_for(svc2)
        sid, o = await http.averified_with_offer(app)
        if outcome != "booked":
            _arm(sim, outcome)
        req = http.payload("book", sid, o)
        original = await http.apost(app, "book", req)
        before = v.counters(install, sid, sim)
        seq = await http.apost(app, "book", req)
        conc = await asyncio.gather(http.apost(app, "book", req), http.apost(app2, "book", req))
        assert v.counters(install, sid, sim) == before, "an HTTP replay changed state"
        return {"sid": sid, "original": original, "replays": [seq, *conc]}

    r = run(go())
    op = v.op_id_of(install, r["sid"], "op-1")
    stored = v.stored_response(install, op).encode("utf-8")
    assert r["original"].status_code == 200, r["original"].text
    assert r["original"].content == stored
    assert r["original"].headers["content-type"].startswith("application/json")
    assert [x.content for x in r["replays"]] == [stored] * 3
    kind = {"booked": "OP_BOOKED", "conflict": "OP_CONFLICT", "rejected": "OP_REJECTED"}[outcome]
    assert json.loads(r["original"].content)["kind"] == kind
