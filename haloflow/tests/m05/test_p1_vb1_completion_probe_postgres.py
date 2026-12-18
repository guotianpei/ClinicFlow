"""P1 (connected booking) design probes against the UNCHANGED VB1 service at 99373af.

Codex REVISE dd85ae5e (P1 design v1r2): a returned VB1 reply is not proof that handoff (H1/H2)
or end (E) committed. These rows demonstrate, on a real t238 tenant with real gateway calls:

- the returned reply is IDENTICAL for "H1 failed before commit" and "H1 committed, H2 failed"
  (so P1 can never infer commitment from a return, text, or absence of an exception);
- the completion predicates proposed in P1 v1r3 section C3/C2:
  handoff is complete only when a handoff call returns kind HANDOFF; end is complete only when
  an end call returns one of END_RECORDED, SESSION_ENDED, HANDOFF, BOOKED;
- retrying the SAME VB1 call after the fault clears is safe and converges to exactly one staff
  item (reasons and items are deduplicated by VB1), including after a worker death between H1
  and H2 and after an SW handoff sweep won the race;
- end before B1 vs end after B1 (the vbc-claim vs VB1-B1 distinction).

Probe file only (branch probe/p1-vb1-completion); not part of any package. Each row asserts at
each step against the database, not only at the end.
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
DOB_OK = {"dob": "1970-01-01"}
H1, H2, E = "m05_vb_handoff_request", "m05_vb_handoff_process", "m05_vb_session_end"
REASON = "staff_request"
#: the P1 v1r3 completion predicates (C3, C2)
HANDOFF_DONE = frozenset({"HANDOFF"})
END_DONE = frozenset({"END_RECORDED", "SESSION_ENDED", "HANDOFF", "BOOKED"})


class FaultGateways(v.DbGateways):
    """Real gateways with one-shot faults: "before" raises a connection error without calling
    (nothing committed); "after" makes the real committed call, then loses the response."""

    def __init__(self, inst: Any) -> None:
        super().__init__(inst)
        self.plan: dict[str, str] = {}

    async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]:
        mode = self.plan.pop(gateway, None)
        if mode == "before":
            self.calls.append(gateway + ":lost-before")
            raise v.GatewayError("08006", "connection failure")
        out = await super().call(gateway, command)
        if mode == "after":
            self.calls.append(gateway + ":lost-after")
            raise v.GatewayError("08006", "connection failure")
        return out


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[v.VB1Install]:
    yield from v.t238_install(request, m02_ids, m05_reset)


@pytest.fixture
def sim() -> Any:
    return v.simulator("athena-sim")


@pytest.fixture
def clock() -> v.FakeClock:
    return v.FakeClock()


def svc_of(install: Any, sim: Any, clock: Any, pause: Any = None,
           worker: str = "w1") -> tuple[Any, FaultGateways]:
    from haloflow.m05.vb_booking import VoiceBookingService

    gws = FaultGateways(install)
    return VoiceBookingService(gws, sim, worker_id=worker, clock=clock, pause=pause), gws


def body(reply: Any) -> dict[str, Any]:
    data = json.loads(reply.body)
    assert isinstance(data, dict)
    return data


async def verified(svc: Any) -> str:
    a = v.auth()
    reply = await svc.open_session(a, f"call-{uuid.uuid4().hex[:12]}")
    sid = str(body(reply)["session_id"])
    await svc.identify(a, sid, P1_PHONE)
    assert body(await svc.verify(a, sid, DOB_OK))["kind"] == "VERIFIED"
    return sid


def row(install: Any, sid: str) -> dict[str, Any]:
    r = v.session_row(install, sid)
    print("ROW", sid[:8], {k: r[k] for k in ("status", "active_op_id", "end_requested",
                                             "handoff_reasons", "handoff_done")})
    return r


def items(install: Any, sid: str) -> set[tuple[str, str]]:
    got = v.items(install, sid)
    print("ITEMS", sid[:8], sorted(got))
    return got


def show(label: str, reply: Any) -> Any:
    print("REPLY", label, reply.status, reply.kind, reply.body)
    return reply


# --- handoff -------------------------------------------------------------------------------------


def test_p1_probe_h1_lost_before_commit_then_retry(install: Any, sim: Any, clock: Any) -> None:
    async def scenario() -> None:
        svc, gws = svc_of(install, sim, clock)
        sid = await verified(svc)
        gws.plan[H1] = "before"
        r1 = show("h1-before", await svc.handoff(v.auth(), sid, REASON))
        assert (r1.status, r1.kind) == (503, "TEMPORARILY_UNAVAILABLE")
        assert r1.kind not in HANDOFF_DONE
        s = row(install, sid)
        assert REASON not in (s["handoff_reasons"] or []) and s["status"] == "VERIFIED"
        assert items(install, sid) == set()
        r2 = show("retry", await svc.handoff(v.auth(), sid, REASON))
        assert r2.kind in HANDOFF_DONE
        s = row(install, sid)
        assert s["status"] == "PENDING_STAFF" and list(s["handoff_done"]) == [REASON]
        assert items(install, sid) == {(REASON, "")}

    asyncio.run(scenario())


def test_p1_probe_h1_committed_h2_failed_same_reply_then_retry(install: Any, sim: Any,
                                                                clock: Any) -> None:
    async def scenario() -> None:
        svc, gws = svc_of(install, sim, clock)
        # reference: the reply when H1 fails BEFORE commit, on a separate session
        ref_sid = await verified(svc)
        gws.plan[H1] = "before"
        ref = show("reference-h1-before", await svc.handoff(v.auth(), ref_sid, REASON))
        sid = await verified(svc)
        v.set_hook(install, H2, 1)  # H2's item insert fails (attempt 1 is the only attempt)
        r1 = show("h2-fault", await svc.handoff(v.auth(), sid, REASON))
        # the deciding observation: byte-identical reply to the H1-before-commit case
        assert (r1.status, r1.kind, r1.body) == (ref.status, ref.kind, ref.body)
        assert r1.kind not in HANDOFF_DONE
        s = row(install, sid)
        assert list(s["handoff_reasons"]) == [REASON] and list(s["handoff_done"] or []) == []
        assert s["status"] == "VERIFIED"
        assert items(install, sid) == set()
        # a retry while the fault persists: still not done, reason not duplicated, no item
        r2 = show("retry-fault-armed", await svc.handoff(v.auth(), sid, REASON))
        assert r2.kind not in HANDOFF_DONE
        assert list(row(install, sid)["handoff_reasons"]) == [REASON]
        assert items(install, sid) == set()
        v.set_hook(install, H2, 0)
        r3 = show("retry-fault-cleared", await svc.handoff(v.auth(), sid, REASON))
        assert r3.kind in HANDOFF_DONE
        s = row(install, sid)
        assert s["status"] == "PENDING_STAFF" and list(s["handoff_done"]) == [REASON]
        assert items(install, sid) == {(REASON, "")}

    asyncio.run(scenario())


def test_p1_probe_h1_response_lost_after_commit_then_retry(install: Any, sim: Any,
                                                           clock: Any) -> None:
    async def scenario() -> None:
        svc, gws = svc_of(install, sim, clock)
        sid = await verified(svc)
        gws.plan[H1] = "after"
        r1 = show("h1-after", await svc.handoff(v.auth(), sid, REASON))
        assert (r1.status, r1.kind) == (503, "TEMPORARILY_UNAVAILABLE")
        s = row(install, sid)
        assert list(s["handoff_reasons"]) == [REASON] and s["status"] == "VERIFIED"
        assert items(install, sid) == set()
        assert H2 not in gws.calls  # H2 never ran: the marker is the only durable trace
        r2 = show("retry", await svc.handoff(v.auth(), sid, REASON))
        assert r2.kind in HANDOFF_DONE
        assert items(install, sid) == {(REASON, "")}
        assert row(install, sid)["status"] == "PENDING_STAFF"

    asyncio.run(scenario())


def test_p1_probe_worker_dies_after_h1_then_sweep_wins_then_retry(install: Any, sim: Any,
                                                                  clock: Any) -> None:
    async def scenario() -> None:
        p = v.Pauses()
        p.kill("h1_committed")
        dying, _ = svc_of(install, sim, clock, pause=p)
        sid = await verified(dying)
        with pytest.raises(v.WorkerKilled):
            await dying.handoff(v.auth(), sid, REASON)
        s = row(install, sid)
        assert list(s["handoff_reasons"]) == [REASON] and list(s["handoff_done"] or []) == []
        assert items(install, sid) == set()
        # VB1's own SW handoff sweep processes the marker first
        sw = v.sweepers(install, sim, clock)
        swept = await sw.sweep_handoff()
        print("SWEEP", swept)
        assert items(install, sid) == {(REASON, "")}
        # P1's recovery retry of the SAME handoff: done, still exactly one item
        fresh, _ = svc_of(install, sim, clock, worker="w2")
        r = show("retry-after-sweep", await fresh.handoff(v.auth(), sid, REASON))
        assert r.kind in HANDOFF_DONE
        assert items(install, sid) == {(REASON, "")}

    asyncio.run(scenario())


def test_p1_probe_worker_dies_after_h1_then_retry_without_sweep(install: Any, sim: Any,
                                                                clock: Any) -> None:
    async def scenario() -> None:
        p = v.Pauses()
        p.kill("h1_committed")
        dying, _ = svc_of(install, sim, clock, pause=p)
        sid = await verified(dying)
        with pytest.raises(v.WorkerKilled):
            await dying.handoff(v.auth(), sid, REASON)
        assert items(install, sid) == set()
        fresh, _ = svc_of(install, sim, clock, worker="w2")
        r = show("retry", await fresh.handoff(v.auth(), sid, REASON))
        assert r.kind in HANDOFF_DONE
        assert items(install, sid) == {(REASON, "")}

    asyncio.run(scenario())


# --- end -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["before", "after"])
def test_p1_probe_end_gateway_fault_then_retry(install: Any, sim: Any, clock: Any,
                                               mode: str) -> None:
    async def scenario() -> None:
        svc, gws = svc_of(install, sim, clock)
        sid = await verified(svc)
        gws.plan[E] = mode
        r1 = show(f"end-{mode}", await svc.end(v.auth(), sid, "declined"))
        assert (r1.status, r1.kind) == (503, "TEMPORARILY_UNAVAILABLE")
        assert r1.kind not in END_DONE
        s = row(install, sid)
        assert s["status"] == ("VERIFIED" if mode == "before" else "DECLINED")
        r2 = show("retry", await svc.end(v.auth(), sid, "declined"))
        assert r2.kind in END_DONE and r2.kind == "SESSION_ENDED"
        assert row(install, sid)["status"] == "DECLINED"
        r3 = show("retry-again", await svc.end(v.auth(), sid, "declined"))
        assert r3.kind == "SESSION_ENDED" and row(install, sid)["status"] == "DECLINED"

    asyncio.run(scenario())


def test_p1_probe_end_with_pending_reason_and_h2_fault(install: Any, sim: Any,
                                                       clock: Any) -> None:
    async def scenario() -> None:
        svc, _ = svc_of(install, sim, clock)
        sid = await verified(svc)
        v.set_hook(install, H2, 1)
        show("handoff-h2-fault", await svc.handoff(v.auth(), sid, REASON))
        r1 = show("end-h2-fault", await svc.end(v.auth(), sid, "declined"))
        assert r1.kind not in END_DONE
        s = row(install, sid)
        assert s["status"] == "VERIFIED"  # NOT closed: E is a no-op while a reason is pending
        assert items(install, sid) == set()
        v.set_hook(install, H2, 0)
        r2 = show("end-retry", await svc.end(v.auth(), sid, "declined"))
        assert r2.kind in END_DONE and r2.kind == "HANDOFF"
        assert row(install, sid)["status"] == "PENDING_STAFF"
        assert items(install, sid) == {(REASON, "")}

    asyncio.run(scenario())


# --- end vs B1 (vbc claim is not a VB1 booking claim) --------------------------------------------


async def _offer(svc: Any, sid: str) -> dict[str, Any]:
    offers = body(await svc.offers(v.auth(), sid, "VT-1"))["offers"]
    return dict(next(o for o in offers if o["slot_ref"] == "SLOT-NY-0001"))


def _fields(o: dict[str, Any]) -> dict[str, str]:
    return {k: str(o[k]) for k in ("visit_type_id", "provider_id", "department_id",
                                   "location_id", "slot_ref", "start_utc", "end_utc")}


def test_p1_probe_end_before_b1_refuses_book(install: Any, sim: Any, clock: Any) -> None:
    async def scenario() -> None:
        svc, _ = svc_of(install, sim, clock)
        sid = await verified(svc)
        o = await _offer(svc, sid)  # a vbc claim would have been taken here, before B1
        r_end = show("end", await svc.end(v.auth(), sid, "declined"))
        assert r_end.kind == "SESSION_ENDED"
        assert row(install, sid)["status"] == "DECLINED"
        r_book = show("book-after-end", await svc.book(v.auth(), sid, "op-1", o["handle"],
                                                       _fields(o)))
        assert r_book.kind != "BOOKED" and r_book.status != 200
        assert v.ops_of(install, sid) == []
        assert len(sim.active_appointments(v.CLINIC_A)) == 0
        assert row(install, sid)["status"] == "DECLINED"

    asyncio.run(scenario())


def test_p1_probe_end_after_b1_is_recorded_and_finalized(install: Any, sim: Any,
                                                         clock: Any) -> None:
    async def scenario() -> None:
        p = v.Pauses()
        p.hold("after_intent")
        booker, _ = svc_of(install, sim, clock, pause=p)
        ender, _ = svc_of(install, sim, clock, worker="w2")
        sid = await verified(booker)
        o = await _offer(booker, sid)
        task = asyncio.create_task(booker.book(v.auth(), sid, "op-1", o["handle"], _fields(o)))
        try:
            await asyncio.wait_for(p.reached("after_intent"), 20)
            s = row(install, sid)
            assert s["status"] == "BOOKING" and s["active_op_id"] is not None
            r_end = show("end-during-booking", await ender.end(v.auth(), sid, "declined"))
            assert r_end.kind == "END_RECORDED" and r_end.kind in END_DONE
            s = row(install, sid)
            assert s["status"] == "BOOKING" and s["end_requested"] == "declined"
        finally:
            p.release("after_intent")
        r_book = show("book", await asyncio.wait_for(task, 30))
        s = row(install, sid)
        print("FINAL", r_book.kind, s["status"], s["end_requested"])
        assert s["active_op_id"] is None and s["end_requested"] == "declined"
        assert s["status"] not in ("OPEN", "VERIFIED", "BOOKING")
        r_again = show("end-again", await ender.end(v.auth(), sid, "declined"))
        assert r_again.kind in END_DONE

    asyncio.run(scenario())
