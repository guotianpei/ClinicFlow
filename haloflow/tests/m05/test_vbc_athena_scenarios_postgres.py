"""P1b CP-C scenario rows (S mode): the athenahealth adapter under the real VB1 service.

Governing: `claude_p1b-cpbc-plan-v1r4-2026-12-30.md` (Codex ALIGN 88f2a3fb) sections 4.3, 4.4,
4.4a and C-12. Two drivers:

- Driver N (t238): `VoiceBookingService(DbGateways(inst), <athena adapter>, ...)` exactly as
  `vb1_support.service` builds it, on a tenant whose clinic-A binding is re-seeded through the
  admin seam with numeric athena ids (practice 195900; departments 1 New York and 21 Phoenix;
  VT-1 -> appointmenttypeid 62; site L-1 for both).
- Driver C (t252, S-A7L rows): `build_controlled_test_service` through the existing
  `test_vbc_staging_postgres.controlled` builder, with the athena adapter as `inner`.

The adapter is `AthenaSchedulingAdapter.from_evidence` over a recording `httpx.MockTransport`
(`AthenaWorld`) with valid fixture-mode evidence; PUT counts come from that transport log. At red
the adapter factory raises NotImplementedError, so every row fails at its adapter construction.

Red-packet corrections recorded against plan v1r4 (no other deviation):
- S-B1b: the mapped `Invalid Booking:` text is an HTTP 409 reply (p10), not 400.
- S-A6b: the cited VB1 row (`test_vb1_cp4_end_during_booking_is_recorded_with_a_goodbye`) holds
  the book at `after_lease_check`, with a definitive rejection; this row uses the same seam and
  outcome so it is literally that row with the athena adapter. The plan's `after_book_return`
  name was wrong.

SYNTHETIC ONLY: every id, phone, name and display string is invented.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import Callable, Iterator
from typing import Any, Final

import httpx
import m02_support
import pytest
import test_vb1_cp7_logs_postgres as lg
import test_vbc_athena_read as rd
import test_vbc_staging_postgres as st
import vb1_support as v
import vbc_support as w

from haloflow.m05.vb_contract import Appointment
from haloflow.m05.vbc_athena import AthenaBinding, AthenaSchedulingAdapter

pytestmark = pytest.mark.postgres

PRACTICE: Final = "195900"
PATIENT: Final = rd.PATIENT              # "4101"
PHONE: Final = "+15550100001"
DOB_OK: Final = {"dob": "1970-01-01"}
SLOT_1: Final = "ath1.195900.1.1001"
REPLY_ID: Final = "3001"
PUT_PATH: Final = f"/v1/{PRACTICE}/appointments/1001"
GET_PATH: Final = f"/v1/{PRACTICE}/appointments/{REPLY_ID}"
FIELDS: Final = ("visit_type_id", "provider_id", "department_id", "location_id", "slot_ref",
                 "start_utc", "end_utc")
OCC_409: Final = "That appointment time was already booked."
REJECT_409: Final = "Invalid Booking: Rule violation"
START_LOCAL: Final = "2027-03-15T10:30:00-04:00"

#: the numeric athena binding seeded for clinic A (plan 4.4 Driver N)
BINDING_JSON: Final = {"departments": {"1": v.NY, "21": v.AZ}, "visit_types": {"VT-1": "62"}}
RULES_JSON: Final = {**v.RULES_A, "open_hours": {"1": ["08:00", "17:00"], "21": ["08:00", "17:00"]},
                     "eligible_providers": ["71"], "departments": ["1", "21"],
                     "locations": ["L-1"]}
SCEN_ATHENA: Final = AthenaBinding(
    clinic_id=v.CLINIC_A, practice_id=PRACTICE, reasons={"62": "5"},
    providers={("1", "62"): ("71",), ("21", "62"): ("71",)},
    sites={"1": ("L-1", v.LOCATION_DISPLAY), "21": ("L-1", v.LOCATION_DISPLAY)},
    provider_display={"71": v.PROVIDER_DISPLAY})
#: the record the fixture read-back returns for REPLY_ID (independent literal, F08-F15 + binding)
BOOKED: Final = Appointment(REPLY_ID, PRACTICE, PATIENT, "active", rd.utc(2027, 3, 15, 14, 30),
                            rd.utc(2027, 3, 15, 15, 0), "1", "71", "L-1", ("62",),
                            v.PROVIDER_DISPLAY, v.LOCATION_DISPLAY, None)
CONFIRMATION: Final = {"appointment_ref": REPLY_ID, "start_local": START_LOCAL,
                       "time_zone": v.NY, "provider_display": v.PROVIDER_DISPLAY,
                       "location_display": v.LOCATION_DISPLAY}

#: plan 4.3 (correlation off): list row -> (p5 rows, the VB1 F-unres cause)
TABLE_43: Final[dict[str, tuple[list[dict[str, Any]], str]]] = {
    "complete_empty": ([], "write_unconfirmed_none_found"),
    "one_matching_active": ([rd.appt_row()], "write_unconfirmed_ambiguous"),
    "one_non_matching": ([rd.appt_row(starttime="11:00")], "write_unconfirmed_none_found"),
    "two_matching": ([rd.appt_row(), rd.appt_row(appointmentid="2002")],
                     "write_unconfirmed_ambiguous"),
    "unknown": ([rd.appt_row(starttime="10:3")], "write_unconfirmed_ambiguous"),
}


# --- the recording vendor world ----------------------------------------------------------------


class AthenaWorld:
    """One fixture vendor per row: every request is recorded; each endpoint is scriptable."""

    def __init__(self) -> None:
        self.open_rows: dict[str, list[dict[str, Any]]] = {"1": [rd.open_row()], "21": []}
        self.patients: list[dict[str, Any]] = [rd.patient_row(PATIENT)]
        self.put: Callable[[httpx.Request], httpx.Response] = \
            lambda r: httpx.Response(200, json=[{"appointmentid": REPLY_ID}])
        self.get_row: dict[str, Any] = rd.appt_row(appointmentid=REPLY_ID)
        self.pa_rows: list[dict[str, Any]] = []
        self.vendor = rd.Vendor(self._respond)

    def _respond(self, r: httpx.Request) -> httpx.Response:
        path = r.url.path
        if r.method == "PUT":
            return self.put(r)
        if path == f"/v1/{PRACTICE}/appointments/open":
            rows = self.open_rows.get(r.url.params.get("departmentid", ""), [])
            return rd.paged("appointments", rows, rd.OPEN_LIMIT)(r)
        if path == f"/v1/{PRACTICE}/patients":
            return rd.paged("patients", self.patients, rd.PAT_LIMIT)(r)
        if path == f"/v1/{PRACTICE}/patients/{PATIENT}/appointments":
            return rd.paged("appointments", self.pa_rows, rd.PA_LIMIT)(r)
        if path == GET_PATH:
            return httpx.Response(200, json=[self.get_row])
        return httpx.Response(404, text="no")

    def puts(self) -> list[httpx.Request]:
        return [r for r in self.vendor.requests if r.method == "PUT"]

    def paths(self, method: str = "GET") -> list[str]:
        return [r.url.path for r in self.vendor.requests if r.method == method]


def adapter(world: AthenaWorld, **ev_kw: Any) -> AthenaSchedulingAdapter:
    a, _v, _s = rd.make(world.vendor, athena=SCEN_ATHENA, **ev_kw)
    return a


def seed_athena_binding(inst: Any) -> None:
    def j(x: object) -> str:
        return json.dumps(x, sort_keys=True).replace("'", "''")
    v.admin(inst, f"UPDATE {{schema}}.m05_vb_clinic_bindings SET practice_id = '{PRACTICE}',"
            f" binding = '{j(BINDING_JSON)}'::jsonb, rules = '{j(RULES_JSON)}'::jsonb"
            f" WHERE clinic_id = '{v.CLINIC_A}'")
    got = v.q(inst, "SELECT practice_id, binding, rules FROM {schema}.m05_vb_clinic_bindings"
              " WHERE clinic_id = %s", (v.CLINIC_A,))
    assert got == [(PRACTICE, BINDING_JSON, RULES_JSON)], got


# --- fixtures ------------------------------------------------------------------------------------


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[v.VB1Install]:
    for inst in v.t238_install(request, m02_ids, m05_reset, label="athena-n"):
        seed_athena_binding(inst)
        yield inst


@pytest.fixture
def install_c(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
              m05_reset: Any) -> Iterator[w.VbcInstall]:
    for inst in w.t_vbc_install(request, m02_ids, m05_reset):
        seed_athena_binding(inst)
        yield inst


@pytest.fixture
def clock() -> v.FakeClock:
    return v.FakeClock()


# --- VB1 request helpers (public service methods, unchanged) ------------------------------------


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def body(reply: Any) -> dict[str, Any]:
    data = json.loads(reply.body)
    assert isinstance(data, dict)
    return data


async def verified(svc: Any) -> str:
    reply = await svc.open_session(v.auth(), f"call-{uuid.uuid4().hex[:12]}")
    assert reply.status == 200, reply
    sid = str(body(reply)["session_id"])
    await svc.identify(v.auth(), sid, PHONE)
    got = await svc.verify(v.auth(), sid, DOB_OK)
    assert body(got)["kind"] == "VERIFIED", got.body
    return sid


async def offer(svc: Any, sid: str, slot: str = SLOT_1) -> dict[str, Any]:
    offers = body(await svc.offers(v.auth(), sid, "VT-1"))["offers"]
    return dict(next(o for o in offers if o["slot_ref"] == slot))


async def book(svc: Any, sid: str, o: dict[str, Any], cop: str = "op-1") -> Any:
    return await svc.book(v.auth(), sid, cop, o["handle"], {k: str(o[k]) for k in FIELDS})


def op_full(inst: Any, op_id: str) -> str:
    return str(v.q(inst, "SELECT to_jsonb(o)::text FROM {schema}.m05_vb_operations o"
                   " WHERE op_id = %s", (op_id,))[0][0])


def n_ops(inst: Any) -> int:
    return int(v.q(inst, "SELECT count(*) FROM {schema}.m05_vb_operations")[0][0])


def times(inst: Any, op_id: str) -> tuple[Any, Any, Any]:
    (row,) = v.q(inst, "SELECT created_at, book_started_at, terminal_at"
                 " FROM {schema}.m05_vb_operations WHERE op_id = %s", (op_id,))
    return row[0], row[1], row[2]


def assert_times(inst: Any, op_id: str) -> None:
    created, started, terminal = times(inst, op_id)
    assert created is not None and started is not None and terminal is not None, \
        (created, started, terminal)
    assert created <= started <= terminal, (created, started, terminal)


def readback_events(records: list[logging.LogRecord], op_id: str) -> list[dict[str, str]]:
    return [f for e, f in lg._events(records)  # noqa: SLF001
            if e == "readback" and f.get("op_id") == op_id]


def lookup_query(world: AthenaWorld) -> list[tuple[str, str, dict[str, str]]]:
    return [c for c in world.vendor.calls() if c[1] == f"/v1/{PRACTICE}/patients"]


# ==== S-A1: the normal path ======================================================================


def test_s_a1_lookup_verify_offer_book_read_back_match(install: v.VB1Install,
                                                       clock: v.FakeClock) -> None:
    world = AthenaWorld()
    svc = v.service(install, adapter(world), clock)

    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        assert lookup_query(world) == [("GET", f"/v1/{PRACTICE}/patients",
                                        {"anyphone": "5550100001", "limit": "50",
                                         "offset": "0"})]
        o = await offer(svc, sid)
        assert (o["start_utc"], o["department_id"], o["location_id"]) == (
            "2027-03-15T14:30:00Z", "1", "L-1"), o
        return sid, await book(svc, sid, o)

    sid, reply = run(go())
    assert reply.status == 200, reply.body
    op = v.op_id_of(install, sid, "op-1")
    data = v.assert_op_response(reply.body, kind="OP_BOOKED", retryable=False,
                                session_after="BOOKED_VERIFIED", callback=None, op_id=op,
                                client_op_id="op-1", confirmation=CONFIRMATION)
    assert "start_utc" not in data["confirmation"]
    row = v.op_row(install, op)
    assert (row["state"], row["appointment_ref"]) == ("VERIFIED", REPLY_ID), row
    assert_times(install, op)
    v.assert_session(install, sid, status="BOOKED_VERIFIED", failures=0)
    assert v.items(install, sid) == set()
    assert len(world.puts()) == 1
    assert world.paths("PUT") == [PUT_PATH]
    assert world.paths().count(GET_PATH) == 1


# ==== S-A1c, S-A1d: success then a read-back that does not confirm ==============================


@pytest.mark.parametrize("case", ["other_appointmentid", "other_department"])
def test_s_a1c_s_a1d_read_back_not_confirmed(install: v.VB1Install, clock: v.FakeClock,
                                             caplog: pytest.LogCaptureFixture,
                                             case: str) -> None:
    caplog.set_level(logging.DEBUG)
    world = AthenaWorld()
    if case == "other_appointmentid":        # S-A1c: adapter Unknown (B-16 boundary)
        world.get_row = rd.appt_row(appointmentid="3002")
    else:                                    # S-A1d: a real record in department 21
        world.get_row = rd.appt_row(appointmentid=REPLY_ID, departmentid="21",
                                    starttime="07:30")
    svc = v.service(install, adapter(world), clock)

    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        caplog.clear()
        return sid, await book(svc, sid, o)

    sid, reply = run(go())
    op = v.op_id_of(install, sid, "op-1")
    v.assert_op_response(reply.body, kind="OP_UNRESOLVED", retryable=False,
                         session_after="PENDING_STAFF", callback=v.CALLBACK, op_id=op,
                         client_op_id="op-1")
    result = "NOT_APPOINTMENT" if case == "other_appointmentid" else "MISMATCH"
    assert readback_events(caplog.records, op) == [{"op_id": op, "result": result}]
    row = v.op_row(install, op)
    assert (row["state"], row["appointment_ref"]) == ("UNRESOLVED", REPLY_ID), row
    assert v.stored_response(install, op) == reply.body
    assert_times(install, op)
    v.assert_items(install, sid, {("write_unconfirmed_readback", "")})
    v.assert_session(install, sid, status="PENDING_STAFF", failures=0)
    assert len(world.puts()) == 1


# ==== S-B1a..S-B1d: offer validity upstream of the adapter (plan 4.4a) ==========================


def test_s_b1a_expired_offer_refused_before_any_operation(install: v.VB1Install,
                                                          clock: v.FakeClock) -> None:
    world = AthenaWorld()
    svc = v.service(install, adapter(world), clock)

    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        clock.advance(seconds=601)     # past offer_ttl_seconds 600
        return sid, await book(svc, sid, o)

    sid, reply = run(go())
    assert (reply.status, body(reply)["kind"]) == (409, "OFFER_INVALID"), reply.body
    assert n_ops(install) == 0
    assert v.items(install, sid) == set()
    v.assert_session(install, sid, status="VERIFIED", failures=0)
    assert world.puts() == []


def test_s_b1b_rejected_then_consumed_offer_refused(install: v.VB1Install,
                                                    clock: v.FakeClock) -> None:
    world = AthenaWorld()
    world.put = lambda r: httpx.Response(409, json={"error": REJECT_409})
    svc = v.service(install, adapter(world, mappings=rd.mapping_evidence()), clock)

    async def go() -> dict[str, Any]:
        out: dict[str, Any] = {}
        sid = await verified(svc)
        o = await offer(svc, sid)
        out["sid"], out["first"] = sid, await book(svc, sid, o)
        op = v.op_id_of(install, sid, "op-1")
        # the first command's own step: F-fail branch iv
        v.assert_op_response(out["first"].body, kind="OP_REJECTED", retryable=True,
                             session_after="VERIFIED", callback=None, op_id=op,
                             client_op_id="op-1")
        assert v.op_row(install, op)["state"] == "FAILED"
        assert v.op_row(install, op)["appointment_ref"] is None
        assert_times(install, op)
        v.assert_session(install, sid, status="VERIFIED", failures=1)
        assert v.items(install, sid) == set()
        consumed = v.q(install, "SELECT consumed_by_op::text, expires_at > %s"
                       " FROM {schema}.m05_vb_offers WHERE session_id = %s AND slot_ref = %s",
                       (clock(), sid, SLOT_1))
        assert consumed == [(op, True)], consumed
        out["op"], out["before"] = op, op_full(install, op)
        out["second"] = await book(svc, sid, o, cop="op-2")
        return out

    r = run(go())
    assert (r["second"].status, body(r["second"])["kind"]) == (409, "OFFER_INVALID"), \
        r["second"].body
    assert [x["client_op_id"] for x in v.ops_of(install, r["sid"])] == ["op-1"]
    assert op_full(install, r["op"]) == r["before"]
    assert v.items(install, r["sid"]) == set()
    v.assert_session(install, r["sid"], status="VERIFIED", failures=1)
    assert len(world.puts()) == 1


def test_s_b1c_handle_of_another_session_refused(install: v.VB1Install,
                                                 clock: v.FakeClock) -> None:
    world = AthenaWorld()
    svc = v.service(install, adapter(world), clock)

    async def go() -> tuple[str, Any]:
        s1 = await verified(svc)
        o = await offer(svc, s1)
        s2 = await verified(svc)
        return s2, await book(svc, s2, o)

    s2, reply = run(go())
    assert (reply.status, body(reply)["kind"]) == (409, "OFFER_INVALID"), reply.body
    assert n_ops(install) == 0
    assert v.items(install, s2) == set()
    v.assert_session(install, s2, status="VERIFIED", failures=0)
    assert world.puts() == []


def test_s_b1d_booked_then_same_handle_session_closed(install: v.VB1Install,
                                                      clock: v.FakeClock) -> None:
    world = AthenaWorld()
    svc = v.service(install, adapter(world), clock)

    async def go() -> dict[str, Any]:
        out: dict[str, Any] = {}
        sid = await verified(svc)
        o = await offer(svc, sid)
        out["sid"], out["first"] = sid, await book(svc, sid, o)
        op = v.op_id_of(install, sid, "op-1")
        v.assert_op_response(out["first"].body, kind="OP_BOOKED", retryable=False,
                             session_after="BOOKED_VERIFIED", callback=None, op_id=op,
                             client_op_id="op-1", confirmation=CONFIRMATION)
        assert_times(install, op)
        out["op"], out["before"] = op, op_full(install, op)
        out["second"] = await book(svc, sid, o, cop="op-2")
        return out

    r = run(go())
    assert (r["second"].status, body(r["second"])["kind"]) == (409, "SESSION_CLOSED"), \
        r["second"].body
    assert [x["client_op_id"] for x in v.ops_of(install, r["sid"])] == ["op-1"]
    assert op_full(install, r["op"]) == r["before"]
    assert v.items(install, r["sid"]) == set()
    v.assert_session(install, r["sid"], status="BOOKED_VERIFIED", failures=0)
    assert len(world.puts()) == 1


# ==== S-A4, S-A7: uncertain writes, attribution per plan 4.3 =====================================


def _uncertain(install: v.VB1Install, clock: v.FakeClock, world: AthenaWorld,
               case: str, **ev_kw: Any) -> None:
    rows, cause = TABLE_43[case]
    world.pa_rows = rows
    a = adapter(world, **ev_kw)
    assert a.capabilities().can_read_correlation is False
    assert a.capabilities().slot_ref_becomes_appointment_ref is False
    svc = v.service(install, a, clock)

    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        return sid, await book(svc, sid, await offer(svc, sid))

    sid, reply = run(go())
    op = v.op_id_of(install, sid, "op-1")
    v.assert_op_response(reply.body, kind="OP_UNRESOLVED", retryable=False,
                         session_after="PENDING_STAFF", callback=v.CALLBACK, op_id=op,
                         client_op_id="op-1")
    row = v.op_row(install, op)
    assert (row["state"], row["appointment_ref"]) == ("UNRESOLVED", None), row
    assert v.stored_response(install, op) == reply.body
    assert_times(install, op)
    v.assert_items(install, sid, {(cause, "")})
    v.assert_session(install, sid, status="PENDING_STAFF", failures=0)
    assert len(world.puts()) == 1
    assert world.paths().count(f"/v1/{PRACTICE}/patients/{PATIENT}/appointments") >= 1
    assert GET_PATH not in world.paths()      # no read-back without a reply id


@pytest.mark.parametrize("case", list(TABLE_43))
def test_s_a4_slot_lost_generic_conflict_attribution(install: v.VB1Install,
                                                     clock: v.FakeClock, case: str) -> None:
    world = AthenaWorld()
    world.put = lambda r: httpx.Response(409, json={"error": OCC_409})
    _uncertain(install, clock, world, case, mappings=rd.mapping_evidence())


@pytest.mark.parametrize("case", list(TABLE_43))
def test_s_a7_timeout_after_put_attribution_no_retry(install: v.VB1Install,
                                                     clock: v.FakeClock, case: str) -> None:
    world = AthenaWorld()

    def timeout(r: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("synthetic timeout after the PUT was recorded", request=r)
    world.put = timeout
    _uncertain(install, clock, world, case)


# ==== S-A6b: end requested while the book is held (the cited VB1 row, literally) =================


def test_s_a6b_end_during_booking_is_recorded(install: v.VB1Install, clock: v.FakeClock) -> None:
    """Literal outcome of `test_vb1_cp4_end_during_booking_is_recorded_with_a_goodbye`."""
    world = AthenaWorld()
    world.put = lambda r: httpx.Response(409, json={"error": REJECT_409})
    a = adapter(world, mappings=rd.mapping_evidence())
    p = v.Pauses()
    s1, s2 = v.service(install, a, clock, "w1", p), v.service(install, a, clock, "w2")

    async def go() -> tuple[str, Any, dict[str, Any], Any]:
        sid = await verified(s1)
        o = await offer(s1, sid)
        p.hold("after_lease_check")
        task = asyncio.create_task(book(s1, sid, o))
        try:
            await asyncio.wait_for(p.reached("after_lease_check"), 20)
            ended = await s2.end(v.auth(), sid, "done")
            mid = v.session_row(install, sid)
            assert world.puts() == []          # the end is recorded before the write
            p.release("after_lease_check")
            first = await asyncio.wait_for(task, 20)
        finally:
            await v.settle(task)
        return sid, ended, mid, first

    sid, ended, mid, first = run(go())
    assert (ended.status, body(ended)["kind"]) == (200, "END_RECORDED"), ended
    assert "callback" not in body(ended) and "book" not in body(ended).get("text", "").lower()
    assert (mid["status"], mid["end_requested"]) == ("BOOKING", "done"), mid
    assert body(first)["session_after"] == "DECLINED", first
    v.assert_session(install, sid, status="DECLINED", failures=1)
    assert len(world.puts()) <= 1


# ==== S-A7L*: controlled A7 reconciliation (Driver C) ===========================================

RECON: Final[dict[str, tuple[list[dict[str, Any]], str]]] = {
    "L": ([rd.appt_row(appointmentid=REPLY_ID)], "LINKED"),
    "L0_empty": ([], "UNKNOWN"),
    "L0_non_matching": ([rd.appt_row(appointmentid=REPLY_ID, starttime="11:00")], "UNKNOWN"),
    "L2": ([rd.appt_row(appointmentid=REPLY_ID), rd.appt_row(appointmentid="3002")], "UNKNOWN"),
    "LU": ([rd.appt_row(appointmentid=REPLY_ID, starttime="10:3")], "UNKNOWN"),
}


@pytest.mark.parametrize("case", list(RECON))
def test_s_a7l_controlled_reconcile(install_c: w.VbcInstall, clock: v.FakeClock,
                                    case: str) -> None:
    rows, expected = RECON[case]
    world = AthenaWorld()
    control = st.ControlGateways(install_c)
    svc = st.controlled(install_c, adapter(world), clock, control=control)

    async def go() -> dict[str, Any]:
        out: dict[str, Any] = {}
        sid = await verified(svc.vb1)
        o = await offer(svc.vb1, sid)
        svc.staged.arm_a7()
        reply = await book(svc.vb1, sid, o)
        op = v.op_id_of(install_c, sid, "op-1")
        # step 1: a real UNRESOLVED op, attribution answered Unknown while the latch is closed
        v.assert_op_response(reply.body, kind="OP_UNRESOLVED", retryable=False,
                             session_after="PENDING_STAFF", callback=v.CALLBACK, op_id=op,
                             client_op_id="op-1")
        v.assert_items(install_c, sid, {("write_unconfirmed_ambiguous", "")})
        assert len(world.puts()) == 1
        # step 2: snapshot, read-only
        out.update(sid=sid, op=op, reply=reply, op_before=st.op_json(install_c, op),
                   items_before=st.item_rows(install_c, sid))
        # steps 3-4: release, script the independent read, reconcile
        world.pa_rows = rows
        svc.staged.release_attribution()
        out["result"] = await svc.reconcile(clinic_id=v.CLINIC_A, op_id=op,
                                            probe_record_id=f"probe-{case}")
        return out

    r = run(go())
    op, sid = r["op"], r["sid"]
    assert r["result"] == expected, r["result"]
    recon = st.recon_rows(install_c, op)
    if expected == "LINKED":
        assert len(recon) == 1, recon
        got = recon[0]
        assert (got["op_id"], got["clinic_id"], got["item_id"], got["appointment_ref"],
                got["probe_record_id"]) == (op, v.CLINIC_A, r["items_before"][0]["item_id"],
                                            REPLY_ID, f"probe-{case}"), got
        assert got["attr_digest"] == st.expected_attr_digest(BOOKED, "62"), got
        stamps = v.q(install_c, "SELECT read_at IS NOT NULL, created_at IS NOT NULL"
                     " FROM {schema}.m05_vbc_reconciliations WHERE op_id = %s", (op,))
        assert stamps == [(True, True)], stamps
        assert len(control.called("reconcile")) == 1
    else:
        assert recon == [], recon
        assert control.called("reconcile") == []
    assert st.op_json(install_c, op) == r["op_before"]
    assert v.stored_response(install_c, op) == r["reply"].body
    assert st.item_rows(install_c, sid) == r["items_before"]
    v.assert_session(install_c, sid, status="PENDING_STAFF", failures=0)
    assert len(world.puts()) == 1
