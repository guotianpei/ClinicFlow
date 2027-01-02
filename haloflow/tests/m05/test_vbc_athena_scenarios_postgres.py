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
- C-12 (red v1r1): `m05_vb_operations.book_started_at` is declared but never written by VB1, so
  event time is asserted on `created_at` and `terminal_at` only; the column joins the C-12 gaps.

Red v1r1 (Codex REVISE a51a6760):
- BC-RED-2: every phase asserts its exact vendor traffic with the lossless `rd.req`/`rd.exp`
  representation (`AthenaWorld.take`), including zero-request phases.
- BC-RED-1.3: the non-matching attribution / reconciliation records are in the stored offer's
  14:30Z-15:00Z window and differ in the vendor visit type (63), and a pass-through spy proves the
  adapter's list output reaches VB1's classifier / the controlled reconciler.
- BC-RED-3: full item rows at the first terminal step, full session-row snapshots for the S-B1
  refusals, and S-A6b's operation state, stored response and event times.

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

from haloflow.m05.vb_contract import Appointment, Unknown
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


def rec(ref: str, vendor_type: str = "62") -> Appointment:
    """The record the adapter must hand downstream for `rd.appt_row(appointmentid=ref, ...)`
    under SCEN_ATHENA (independent literal: 10:30 New York = 14:30Z, 30 minutes)."""
    return Appointment(ref, PRACTICE, PATIENT, "active", rd.utc(2027, 3, 15, 14, 30),
                       rd.utc(2027, 3, 15, 15, 0), "1", "71", "L-1", (vendor_type,),
                       v.PROVIDER_DISPLAY, v.LOCATION_DISPLAY, None)


#: the marker of an expected adapter Unknown in the spy's record
UNK: Final = "Unknown"

#: plan 4.3 (correlation off): list row -> (p5 rows, the list the classifier must receive, the
#: VB1 F-unres cause). BC-RED-1.3: the non-matching record is in the offer window (14:30Z-15:00Z)
#: and differs in the vendor visit type only, so it reaches R10 and is not a window exclusion.
TABLE_43: Final[dict[str, tuple[list[dict[str, Any]], object, str]]] = {
    "complete_empty": ([], [], "write_unconfirmed_none_found"),
    "one_matching_active": ([rd.appt_row()], [rec("2001")], "write_unconfirmed_ambiguous"),
    "one_non_matching": ([rd.appt_row(appointmenttypeid="63")], [rec("2001", "63")],
                         "write_unconfirmed_none_found"),
    "two_matching": ([rd.appt_row(), rd.appt_row(appointmentid="2002")],
                     [rec("2001"), rec("2002")], "write_unconfirmed_ambiguous"),
    "unknown": ([rd.appt_row(starttime="10:3")], UNK, "write_unconfirmed_ambiguous"),
}

#: exact vendor traffic per phase (independent literals; plan 2.6 request shapes)
LOOKUP: Final = [rd.pat_q()]
#: offers(): now 2027-03-15 13:00Z, 14 days -> 03/29 13:00Z (09:00 New York, 06:00 Phoenix);
#: departments in the binding's order (1, 21), provider 71 bound for both
OFFERS: Final = [rd.open_q("1", "71", end="03/29/2027"), rd.open_q("21", "71", end="03/29/2027")]
PUT: Final = rd.put_q("1001", "1")
GET: Final = rd.get_q(REPLY_ID)
#: attribution / reconciliation: the stored offer window 14:30Z-15:00Z is 03/15 in both zones
LIST: Final = rd.pa_q()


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
        self._mark = 0

    def take(self) -> list[rd.Req]:
        """The exact requests since the previous `take` (one phase)."""
        out = self.vendor.reqs()[self._mark:]
        self._mark = len(self.vendor.requests)
        return out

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


class ListSpy:
    """Pass-through wrapper: forwards every SchedulingAdapter method unchanged and records what
    `list_patient_appointments` returned, i.e. what reaches VB1's classifier (Driver N) or the
    controlled reconciler (Driver C, as `inner`). Test-side only (BC-RED-1.3)."""

    def __init__(self, inner: AthenaSchedulingAdapter) -> None:
        self.inner = inner
        self.lists: list[Any] = []

    def capabilities(self) -> Any:
        return self.inner.capabilities()

    async def search_patients(self, b: Any, criteria: Any) -> Any:
        return await self.inner.search_patients(b, criteria)

    async def search_open_slots(self, b: Any, visit: Any, window: Any) -> Any:
        return await self.inner.search_open_slots(b, visit, window)

    async def read_slot(self, b: Any, slot_ref: str) -> Any:
        return await self.inner.read_slot(b, slot_ref)

    async def book(self, b: Any, slot_ref: str, patient_ref: str, visit: Any,
                   op_ref: str) -> Any:
        return await self.inner.book(b, slot_ref, patient_ref, visit, op_ref)

    async def get_appointment(self, b: Any, appointment_ref: str) -> Any:
        return await self.inner.get_appointment(b, appointment_ref)

    async def list_patient_appointments(self, b: Any, patient_ref: str, window: Any) -> Any:
        out = await self.inner.list_patient_appointments(b, patient_ref, window)
        self.lists.append(out)
        return out


def assert_lists(spy: ListSpy, expected: object) -> None:
    (got,) = spy.lists
    if expected == UNK:
        assert isinstance(got, Unknown), got
    else:
        assert got == expected, got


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


def times(inst: Any, op_id: str) -> tuple[Any, Any]:
    (row,) = v.q(inst, "SELECT created_at, terminal_at"
                 " FROM {schema}.m05_vb_operations WHERE op_id = %s", (op_id,))
    return row[0], row[1]


def assert_times(inst: Any, op_id: str) -> None:
    """C-12 event time (red v1r1 correction): `created_at` and `terminal_at` are written by VB1;
    `book_started_at` is declared in t220 but no VB1 path writes it, so it is a recorded gap and
    is not asserted."""
    created, terminal = times(inst, op_id)
    assert created is not None and terminal is not None, (created, terminal)
    assert created <= terminal, (created, terminal)


def item_full(inst: Any, sid: str) -> list[tuple[Any, ...]]:
    """C-12 item fields (BC-RED-3): clinic, kind, op, reason, discriminator, appointment_ref,
    may_land_late, callback_text, and created_at equal to its operation's terminal_at."""
    return [tuple(r) for r in v.q(
        inst, "SELECT i.clinic_id, i.item_kind, i.op_id::text, i.reason, i.discriminator,"
        " i.appointment_ref, i.may_land_late, i.callback_text, i.created_at = o.terminal_at"
        " FROM {schema}.m05_vb_items i LEFT JOIN {schema}.m05_vb_operations o"
        " ON o.op_id = i.op_id WHERE i.session_id = %s ORDER BY i.reason", (sid,))]


def one_item(op: str, cause: str, ref: str | None) -> list[tuple[Any, ...]]:
    return [(v.CLINIC_A, "vb_callback", op, cause, "", ref, True, v.CALLBACK, True)]


def session_json(inst: Any, sid: str) -> str:
    """plan 4.4a "unchanged": the whole session row except last_activity_at."""
    return str(v.q(inst, "SELECT (to_jsonb(s) - 'last_activity_at')::text"
                   " FROM {schema}.m05_vb_call_sessions s WHERE session_id = %s", (sid,))[0][0])


def items_json(inst: Any, sid: str) -> list[str]:
    return [str(r[0]) for r in v.q(inst, "SELECT to_jsonb(i)::text FROM {schema}.m05_vb_items i"
                                   " WHERE session_id = %s ORDER BY item_id", (sid,))]


def readback_events(records: list[logging.LogRecord], op_id: str) -> list[dict[str, str]]:
    return [f for e, f in lg._events(records)  # noqa: SLF001
            if e == "readback" and f.get("op_id") == op_id]


# ==== S-A1: the normal path ======================================================================


def test_s_a1_lookup_verify_offer_book_read_back_match(install: v.VB1Install,
                                                       clock: v.FakeClock) -> None:
    world = AthenaWorld()
    svc = v.service(install, adapter(world), clock)

    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        assert world.take() == LOOKUP
        o = await offer(svc, sid)
        assert world.take() == OFFERS
        assert (o["start_utc"], o["department_id"], o["location_id"]) == (
            "2027-03-15T14:30:00Z", "1", "L-1"), o
        return sid, await book(svc, sid, o)

    sid, reply = run(go())
    assert world.take() == [PUT, GET]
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
    assert world.vendor.reqs() == [*LOOKUP, *OFFERS, PUT, GET]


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
        assert world.take() == LOOKUP
        o = await offer(svc, sid)
        assert world.take() == OFFERS
        caplog.clear()
        return sid, await book(svc, sid, o)

    sid, reply = run(go())
    assert world.take() == [PUT, GET]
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
    # the op was WRITTEN(3001), so the item carries the reply id (C-12)
    assert item_full(install, sid) == one_item(op, "write_unconfirmed_readback", REPLY_ID)
    v.assert_session(install, sid, status="PENDING_STAFF", failures=0)


# ==== S-B1a..S-B1d: offer validity upstream of the adapter (plan 4.4a) ==========================


def test_s_b1a_expired_offer_refused_before_any_operation(install: v.VB1Install,
                                                          clock: v.FakeClock) -> None:
    world = AthenaWorld()
    svc = v.service(install, adapter(world), clock)

    async def go() -> tuple[str, str, Any]:
        sid = await verified(svc)
        assert world.take() == LOOKUP
        o = await offer(svc, sid)
        assert world.take() == OFFERS
        clock.advance(seconds=601)     # past offer_ttl_seconds 600
        before = session_json(install, sid)
        return sid, before, await book(svc, sid, o)

    sid, before, reply = run(go())
    assert world.take() == []
    assert (reply.status, body(reply)["kind"]) == (409, "OFFER_INVALID"), reply.body
    assert n_ops(install) == 0
    assert v.items(install, sid) == set()
    assert session_json(install, sid) == before
    v.assert_session(install, sid, status="VERIFIED", failures=0)


def test_s_b1b_rejected_then_consumed_offer_refused(install: v.VB1Install,
                                                    clock: v.FakeClock) -> None:
    world = AthenaWorld()
    world.put = lambda r: httpx.Response(409, json={"error": REJECT_409})
    svc = v.service(install, adapter(world, mappings=rd.mapping_evidence()), clock)

    async def go() -> dict[str, Any]:
        out: dict[str, Any] = {}
        sid = await verified(svc)
        assert world.take() == LOOKUP
        o = await offer(svc, sid)
        assert world.take() == OFFERS
        out["sid"], out["first"] = sid, await book(svc, sid, o)
        assert world.take() == [PUT]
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
        assert v.stored_response(install, op) == out["first"].body
        out["op"], out["before"] = op, op_full(install, op)
        out["session_before"] = session_json(install, sid)
        out["items_before"] = items_json(install, sid)
        out["second"] = await book(svc, sid, o, cop="op-2")
        return out

    r = run(go())
    assert world.take() == []
    assert (r["second"].status, body(r["second"])["kind"]) == (409, "OFFER_INVALID"), \
        r["second"].body
    assert [x["client_op_id"] for x in v.ops_of(install, r["sid"])] == ["op-1"]
    assert op_full(install, r["op"]) == r["before"]
    assert v.stored_response(install, r["op"]) == r["first"].body
    assert session_json(install, r["sid"]) == r["session_before"]
    assert items_json(install, r["sid"]) == r["items_before"] == []
    v.assert_session(install, r["sid"], status="VERIFIED", failures=1)


def test_s_b1c_handle_of_another_session_refused(install: v.VB1Install,
                                                 clock: v.FakeClock) -> None:
    world = AthenaWorld()
    svc = v.service(install, adapter(world), clock)

    async def go() -> tuple[str, str, str, str, Any]:
        s1 = await verified(svc)
        assert world.take() == LOOKUP
        o = await offer(svc, s1)
        assert world.take() == OFFERS
        s2 = await verified(svc)
        assert world.take() == LOOKUP
        b1, b2 = session_json(install, s1), session_json(install, s2)
        return s1, s2, b1, b2, await book(svc, s2, o)

    s1, s2, b1, b2, reply = run(go())
    assert world.take() == []
    assert (reply.status, body(reply)["kind"]) == (409, "OFFER_INVALID"), reply.body
    assert n_ops(install) == 0
    assert v.items(install, s2) == set() and v.items(install, s1) == set()
    assert (session_json(install, s1), session_json(install, s2)) == (b1, b2)
    v.assert_session(install, s2, status="VERIFIED", failures=0)


def test_s_b1d_booked_then_same_handle_session_closed(install: v.VB1Install,
                                                      clock: v.FakeClock) -> None:
    world = AthenaWorld()
    svc = v.service(install, adapter(world), clock)

    async def go() -> dict[str, Any]:
        out: dict[str, Any] = {}
        sid = await verified(svc)
        assert world.take() == LOOKUP
        o = await offer(svc, sid)
        assert world.take() == OFFERS
        out["sid"], out["first"] = sid, await book(svc, sid, o)
        assert world.take() == [PUT, GET]
        op = v.op_id_of(install, sid, "op-1")
        v.assert_op_response(out["first"].body, kind="OP_BOOKED", retryable=False,
                             session_after="BOOKED_VERIFIED", callback=None, op_id=op,
                             client_op_id="op-1", confirmation=CONFIRMATION)
        assert_times(install, op)
        assert v.stored_response(install, op) == out["first"].body
        out["op"], out["before"] = op, op_full(install, op)
        out["session_before"] = session_json(install, sid)
        out["items_before"] = items_json(install, sid)
        out["second"] = await book(svc, sid, o, cop="op-2")
        return out

    r = run(go())
    assert world.take() == []
    assert (r["second"].status, body(r["second"])["kind"]) == (409, "SESSION_CLOSED"), \
        r["second"].body
    assert [x["client_op_id"] for x in v.ops_of(install, r["sid"])] == ["op-1"]
    assert op_full(install, r["op"]) == r["before"]
    assert v.stored_response(install, r["op"]) == r["first"].body
    assert session_json(install, r["sid"]) == r["session_before"]
    assert items_json(install, r["sid"]) == r["items_before"] == []
    v.assert_session(install, r["sid"], status="BOOKED_VERIFIED", failures=0)


# ==== S-A4, S-A7: uncertain writes, attribution per plan 4.3 =====================================


def _uncertain(install: v.VB1Install, clock: v.FakeClock, world: AthenaWorld,
               case: str, **ev_kw: Any) -> None:
    rows, reaches, cause = TABLE_43[case]
    world.pa_rows = rows
    a = adapter(world, **ev_kw)
    assert a.capabilities().can_read_correlation is False
    assert a.capabilities().slot_ref_becomes_appointment_ref is False
    spy = ListSpy(a)
    svc = v.service(install, spy, clock)

    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        assert world.take() == LOOKUP
        o = await offer(svc, sid)
        assert world.take() == OFFERS
        return sid, await book(svc, sid, o)

    sid, reply = run(go())
    # one write, one attribution list read in the offer window, no read-back (no reply id)
    assert world.take() == [PUT, LIST]
    assert_lists(spy, reaches)
    op = v.op_id_of(install, sid, "op-1")
    v.assert_op_response(reply.body, kind="OP_UNRESOLVED", retryable=False,
                         session_after="PENDING_STAFF", callback=v.CALLBACK, op_id=op,
                         client_op_id="op-1")
    row = v.op_row(install, op)
    assert (row["state"], row["appointment_ref"]) == ("UNRESOLVED", None), row
    assert v.stored_response(install, op) == reply.body
    assert_times(install, op)
    v.assert_items(install, sid, {(cause, "")})
    assert item_full(install, sid) == one_item(op, cause, None)   # never WRITTEN: no ref
    v.assert_session(install, sid, status="PENDING_STAFF", failures=0)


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
        assert world.take() == LOOKUP
        o = await offer(s1, sid)
        assert world.take() == OFFERS
        p.hold("after_lease_check")
        task = asyncio.create_task(book(s1, sid, o))
        try:
            await asyncio.wait_for(p.reached("after_lease_check"), 20)
            ended = await s2.end(v.auth(), sid, "done")
            mid = v.session_row(install, sid)
            assert world.take() == []          # the end is recorded before the write
            p.release("after_lease_check")
            first = await asyncio.wait_for(task, 20)
        finally:
            await v.settle(task)
        return sid, ended, mid, first

    sid, ended, mid, first = run(go())
    assert (ended.status, body(ended)["kind"]) == (200, "END_RECORDED"), ended
    assert "callback" not in body(ended) and "book" not in body(ended).get("text", "").lower()
    assert (mid["status"], mid["end_requested"]) == ("BOOKING", "done"), mid
    assert world.take() == [PUT]           # the held book then writes once and is rejected
    assert body(first)["session_after"] == "DECLINED", first
    op = v.op_id_of(install, sid, "op-1")
    # BC-RED-3: the operation-creating terminal step of S-A6b (C-12)
    row = v.op_row(install, op)
    assert (row["state"], row["appointment_ref"]) == ("FAILED", None), row
    assert v.stored_response(install, op) == first.body
    assert_times(install, op)
    assert v.items(install, sid) == set()   # F-fail into DECLINED holds no item
    v.assert_session(install, sid, status="DECLINED", failures=1)


# ==== S-A7L*: controlled A7 reconciliation (Driver C) ===========================================

#: case -> (p5 rows, the list the reconciler must receive, the reconcile result). BC-RED-1.3:
#: the non-matching record is in the offer window and differs in the vendor visit type only.
RECON: Final[dict[str, tuple[list[dict[str, Any]], object, str]]] = {
    "L": ([rd.appt_row(appointmentid=REPLY_ID)], [rec(REPLY_ID)], "LINKED"),
    "L0_empty": ([], [], "UNKNOWN"),
    "L0_non_matching": ([rd.appt_row(appointmentid=REPLY_ID, appointmenttypeid="63")],
                        [rec(REPLY_ID, "63")], "UNKNOWN"),
    "L2": ([rd.appt_row(appointmentid=REPLY_ID), rd.appt_row(appointmentid="3002")],
           [rec(REPLY_ID), rec("3002")], "UNKNOWN"),
    "LU": ([rd.appt_row(appointmentid=REPLY_ID, starttime="10:3")], UNK, "UNKNOWN"),
}


@pytest.mark.parametrize("case", list(RECON))
def test_s_a7l_controlled_reconcile(install_c: w.VbcInstall, clock: v.FakeClock,
                                    case: str) -> None:
    rows, reaches, expected = RECON[case]
    world = AthenaWorld()
    control = st.ControlGateways(install_c)
    spy = ListSpy(adapter(world))
    svc = st.controlled(install_c, spy, clock, control=control)

    async def go() -> dict[str, Any]:
        out: dict[str, Any] = {}
        sid = await verified(svc.vb1)
        assert world.take() == LOOKUP
        o = await offer(svc.vb1, sid)
        assert world.take() == OFFERS
        svc.staged.arm_a7()
        reply = await book(svc.vb1, sid, o)
        # the staged A7 forwards the write; the closed latch answers the list without a request
        assert world.take() == [PUT]
        assert spy.lists == []
        op = v.op_id_of(install_c, sid, "op-1")
        # step 1: a real UNRESOLVED op, attribution answered Unknown while the latch is closed
        v.assert_op_response(reply.body, kind="OP_UNRESOLVED", retryable=False,
                             session_after="PENDING_STAFF", callback=v.CALLBACK, op_id=op,
                             client_op_id="op-1")
        v.assert_items(install_c, sid, {("write_unconfirmed_ambiguous", "")})
        # C-12 at the first terminal step, independently of the later snapshot (BC-RED-3)
        assert item_full(install_c, sid) == one_item(op, "write_unconfirmed_ambiguous", None)
        assert v.stored_response(install_c, op) == reply.body
        assert_times(install_c, op)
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
    assert world.take() == [LIST]          # the independent read, in the offer window
    assert_lists(spy, reaches)             # what reached the reconciler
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
    assert item_full(install_c, sid) == one_item(op, "write_unconfirmed_ambiguous", None)
    v.assert_session(install_c, sid, status="PENDING_STAFF", failures=0)
    assert world.vendor.reqs() == [*LOOKUP, *OFFERS, PUT, LIST]
