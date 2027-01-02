"""P1b CP-C: athenahealth booking adapter rows C-01..C-16 (`vbc_athena`).

Governing: `claude_p1b-cpbc-plan-v1r4-2026-12-30.md` (Codex ALIGN 88f2a3fb) sections 2.3, 2.8,
2.8a, 2.6a (C-07 rows), 4.2 and 4.3. Expected values are literals; VB1's frozen helpers
(`normalise_book`, `r10_match`, `_list_class`, `classify_attribution`) are called unchanged to
show what the service does with the adapter's output.

Fixtures only: the recording `httpx.MockTransport` vendor and the evidence builders of
`test_vbc_athena_read` (same directory, prepend import mode). Every row builds its own adapter,
vendor and evidence and asserts the exact request list, including "zero requests", with the
lossless representation `rd.req`/`rd.exp` (BC-RED-2: fixed origin, method, path, query pairs with
multiplicity, form content type and form pairs with multiplicity).

Provider binding rule (plan 2.6, BC-RED-1): a provider is bound for a row when it is listed in
`AthenaBinding.providers[(row department, vendor type)]` for a vendor type the clinic binding maps;
`provider_display` alone does not bind it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any, Final

import httpx
import pytest
import test_vbc_athena_read as rd  # the CP-B harness (same directory, prepend import mode)
import test_vbc_evidence as ev

from haloflow.m05.vb_booking import (
    Attribution,
    CorrClass,
    ListClass,
    NormalisedKind,
    R10Match,
    SlotClass,
    _list_class,
    classify_attribution,
    normalise_book,
    r10_match,
)
from haloflow.m05.vb_contract import (
    Appointment,
    BookRaw,
    BookRawKind,
    ClinicBinding,
    DepartmentBinding,
    PatientCriteria,
    SlotStateKind,
    Unknown,
    VisitBinding,
)
from haloflow.m05.vbc_athena import AthenaBinding, AthenaSchedulingAdapter

PRACTICE: Final = rd.PRACTICE
PATIENT: Final = rd.PATIENT
BIND: Final = rd.BIND
VISIT: Final = rd.VISIT
TYPE: Final = rd.TYPE
REASON: Final = rd.REASON
OP_REF: Final = "0" * 32
SLOT_1: Final = "ath1.195900.1.1001"     # department 1 (NY), vendor appointment id S = 1001
SLOT_21: Final = "ath1.195900.21.1101"   # department 21 (AZ)
REPLY_ID: Final = "3001"                 # the PUT reply's id A, deliberately not S
PUT_1001: Final = f"/v1/{PRACTICE}/appointments/1001"
#: the 13-element B1 canonical for the offer SLOT_1 at 2027-03-15 10:30 EDT for 30 minutes
CANON: Final = ("", rd.CLINIC, "syn-session", "", "", PATIENT, rd.VT, "71", "1", "L-1", SLOT_1,
                "2027-03-15T14:30:00Z", "2027-03-15T15:00:00Z")


def run(coro: Any) -> Any:
    return rd.run(coro)


PUT_1: Final = rd.put_q("1001", "1")
PUT_21: Final = rd.put_q("1101", "21")
GET_REPLY: Final = rd.get_q(REPLY_ID)


def put_reply(status: int, body: Any) -> rd.Vendor:
    return rd.book_reply(status, body)


def ok_vendor(reply_id: str = REPLY_ID) -> rd.Vendor:
    return put_reply(200, [{"appointmentid": reply_id, "appointmentstatus": "f"}])


def book(a: AthenaSchedulingAdapter, slot_ref: str = SLOT_1, *, b: ClinicBinding = BIND,
         patient: str = PATIENT, visit: VisitBinding = VISIT) -> BookRaw:
    raw = run(a.book(b, slot_ref, patient, visit, OP_REF))
    assert isinstance(raw, BookRaw)
    return raw


# ==== C-01, C-02: success uses the reply id; CAP-1 masked ======================================


def test_c01_success_returns_the_reply_id_not_the_slot_id() -> None:
    a, v, _s = rd.make(ok_vendor())
    raw = book(a)
    assert raw == BookRaw(BookRawKind.SUCCESS, REPLY_ID)
    assert v.reqs() == [PUT_1]
    assert normalise_book(a.capabilities(), raw).appointment_ref == REPLY_ID


def test_c02_cap1_masked_even_when_evidence_proves_it() -> None:
    a, v, _s = rd.make(ok_vendor(), mode="provider", claims=ev.full_claims,
                       mappings=lambda ls: [ev.occupied_probe(ls)])
    assert a.capabilities().slot_ref_becomes_appointment_ref is False
    raw = book(a)
    assert raw.appointment_ref == REPLY_ID
    assert raw.appointment_ref not in (SLOT_1, "1001")
    assert v.reqs() == [PUT_1]


# ==== C-03..C-06: uncertain replies stay uncertain ==============================================


@pytest.mark.parametrize("body", [
    [], [{"appointmentid": "3001"}, {"appointmentid": "3002"}], [{"appointmentid": "03001"}],
    [{"appointmentid": True}], [{"appointmentstatus": "f"}], {"appointmentid": "3001"},
    ["3001"], "3001",
], ids=["zero", "two", "leading_zero", "bool", "missing", "object", "not_objects", "non_json"])
def test_c03_success_reply_without_one_strict_id_is_generic(body: Any) -> None:
    a, v, _s = rd.make(put_reply(200, body))
    raw = book(a)
    assert raw == BookRaw(BookRawKind.GENERIC)
    assert normalise_book(a.capabilities(), raw).kind is NormalisedKind.UNKNOWN
    assert v.reqs() == [PUT_1]


@pytest.mark.parametrize("exc", [httpx.ReadTimeout, httpx.ConnectError, httpx.RemoteProtocolError])
def test_c04_transport_failure_after_send_is_timeout_no_retry(exc: type[Exception]) -> None:
    def respond(r: httpx.Request) -> httpx.Response:
        raise exc("synthetic failure after the request was recorded", request=r)
    v = rd.Vendor(respond)
    a, _v, _s = rd.make(v)
    raw = book(a)
    assert raw == BookRaw(BookRawKind.TIMEOUT)
    assert normalise_book(a.capabilities(), raw).kind is NormalisedKind.UNKNOWN
    assert v.reqs() == [PUT_1]          # recorded once: sent, never retried


@pytest.mark.parametrize("status,body", [
    (400, {"error": "The data provided is invalid."}), (404, {"error": "Not found."}),
    (422, {"error": "Unprocessable."}), (500, {"error": "x"}), (503, "gateway"),
    (409, "<html>busy</html>"),
], ids=["400_overloaded", "404", "422", "500", "503_text", "409_non_json"])
def test_c05_unmapped_4xx_5xx_non_json_generic(status: int, body: Any) -> None:
    a, v, _s = rd.make(put_reply(status, body), mappings=rd.mapping_evidence())
    raw = book(a)
    assert raw == BookRaw(BookRawKind.GENERIC)
    assert normalise_book(a.capabilities(), raw).kind is NormalisedKind.UNKNOWN
    assert v.reqs() == [PUT_1]


OCC_409: Final = "That appointment time was already booked."


def test_c06_occupied_with_generic_signal_is_unknown() -> None:
    a, v, _s = rd.make(put_reply(409, {"error": OCC_409}), mappings=rd.mapping_evidence())
    assert a.capabilities().conflict_signal == "generic"
    raw = book(a)
    assert raw == BookRaw(BookRawKind.OCCUPIED)
    assert normalise_book(a.capabilities(), raw).kind is NormalisedKind.UNKNOWN
    assert v.reqs() == [PUT_1]


def test_c06_occupied_with_proven_distinct_signal_is_conflict() -> None:
    a, v, _s = rd.make(put_reply(409, {"error": OCC_409}), mode="provider",
                       claims=lambda ls: [ev.claim(ls, "conflict_signal")],
                       mappings=lambda ls: [ev.occupied_probe(ls), *rd.mapping_evidence()])
    assert a.capabilities().conflict_signal == "distinct"
    raw = book(a)
    assert raw == BookRaw(BookRawKind.OCCUPIED)
    assert normalise_book(a.capabilities(), raw).kind is NormalisedKind.CONFLICT
    assert v.reqs() == [PUT_1]


# ==== C-07a..C-07c: read-back record and R10 (plan 2.6a) ========================================

MATCHING: Final = Appointment(REPLY_ID, PRACTICE, PATIENT, "active", rd.utc(2027, 3, 15, 14, 30),
                              rd.utc(2027, 3, 15, 15, 0), "1", "71", "L-1", (TYPE,),
                              "Dr. Synthetic Rivera", "Synthetic Clinic A, Suite 2", None)


def r10(rec: Appointment, ref: str | None = REPLY_ID) -> R10Match:
    return r10_match(rec, binding=BIND, canonical=CANON, appointment_ref=ref)


@pytest.mark.parametrize("field,value", [
    ("start_utc", rd.utc(2027, 3, 15, 15, 0)), ("end_utc", rd.utc(2027, 3, 15, 15, 15)),
    ("provider_id", "73"), ("visit_type_ids", ("63",)), ("department_id", "21"),
    ("location_id", "L-9"), ("patient_ref", "4102"), ("practice_id", "195901"),
    ("status", "inactive"), ("appointment_ref", "3002"),
])
def test_c07a_r10_single_field_mismatch_control(field: str, value: object) -> None:
    """VB1-only control (passes at red): each single-field change is MISMATCH."""
    assert r10(MATCHING) is R10Match.MATCH
    assert r10(replace(MATCHING, **{field: value})) is R10Match.MISMATCH


def get_vendor(row: dict[str, Any]) -> rd.Vendor:
    def respond(r: httpx.Request) -> httpx.Response:
        if r.method == "GET" and r.url.path == f"/v1/{PRACTICE}/appointments/{REPLY_ID}":
            return httpx.Response(200, json=[row])
        return httpx.Response(404, text="no")
    return rd.Vendor(respond)


SITES_CHANGED: Final = AthenaBinding(
    clinic_id=rd.CLINIC, practice_id=PRACTICE, reasons={TYPE: REASON},
    providers=dict(rd.ATHENA.providers),
    sites={"1": ("L-9", "Synthetic Clinic A, Annex 9"), "21": rd.SITE_21},
    provider_display=dict(rd.ATHENA.provider_display))

#: BC-RED-1: provider 73 is bound for department 1 only in this binding (alternate provider)
ALT_PROVIDER: Final = AthenaBinding(
    clinic_id=rd.CLINIC, practice_id=PRACTICE, reasons={TYPE: REASON},
    providers={("1", TYPE): ("71", "73"), ("21", TYPE): ("72",)},
    sites=dict(rd.ATHENA.sites), provider_display=dict(rd.ATHENA.provider_display))

#: case -> (row override, adapter binding, the Appointment the parse step must return)
C07B: Final[dict[str, tuple[dict[str, Any], AthenaBinding, Appointment]]] = {
    "control": ({}, rd.ATHENA, MATCHING),
    "start": ({"starttime": "11:00"}, rd.ATHENA,
              replace(MATCHING, start_utc=rd.utc(2027, 3, 15, 15, 0),
                      end_utc=rd.utc(2027, 3, 15, 15, 30))),
    "duration": ({"duration": 45}, rd.ATHENA,
                 replace(MATCHING, end_utc=rd.utc(2027, 3, 15, 15, 15))),
    "provider": ({"providerid": "73"}, ALT_PROVIDER,
                 replace(MATCHING, provider_id="73", provider_display="Dr. Synthetic Park")),
    "type_generic_slot": ({"appointmenttypeid": "63"}, rd.ATHENA,
                          replace(MATCHING, visit_type_ids=("63",))),
    "department": ({"departmentid": "21", "providerid": "72", "starttime": "07:30"}, rd.ATHENA,
                   replace(MATCHING, department_id="21", provider_id="72",
                           provider_display="Dr. Synthetic Chen", location_id="L-21",
                           location_display="Synthetic Clinic A, Desert Annex")),
    "status_x": ({"appointmentstatus": "x"}, rd.ATHENA, replace(MATCHING, status="inactive")),
    "location": ({}, SITES_CHANGED,
                 replace(MATCHING, location_id="L-9",
                         location_display="Synthetic Clinic A, Annex 9")),
}


@pytest.mark.parametrize("case", list(C07B))
def test_c07b_parse_then_r10(case: str) -> None:
    over, athena, parsed = C07B[case]
    a, v, _s = rd.make(get_vendor(rd.appt_row(appointmentid=REPLY_ID, **over)), athena=athena)
    rec = run(a.get_appointment(BIND, REPLY_ID))
    # the parse step: the record carries the transport row, never the expectation
    assert rec == parsed
    assert v.reqs() == [GET_REPLY]
    # then R10 against the stored offer
    assert r10(rec) is (R10Match.MATCH if case == "control" else R10Match.MISMATCH)


@pytest.mark.parametrize("provider,athena", [
    ("73", rd.ATHENA),          # displayed but not listed for department 1 in this binding
    ("72", rd.ATHENA),          # listed for department 21 only
    ("79", ALT_PROVIDER),       # listed nowhere
], ids=["displayed_not_listed", "other_department", "unlisted"])
def test_c07b_unbound_provider_on_get_is_unknown(provider: str, athena: AthenaBinding) -> None:
    a, v, _s = rd.make(get_vendor(rd.appt_row(appointmentid=REPLY_ID, providerid=provider)),
                       athena=athena)
    assert isinstance(run(a.get_appointment(BIND, REPLY_ID)), Unknown)
    assert v.reqs() == [GET_REPLY]


def test_c07c_returned_reference_mismatch_is_unknown() -> None:
    a, v, _s = rd.make(get_vendor(rd.appt_row(appointmentid="3002")))
    assert isinstance(run(a.get_appointment(BIND, REPLY_ID)), Unknown)
    assert v.reqs() == [GET_REPLY]


# ==== C-08: the recovery table (plan 4.3; correlation off) ======================================

C08: Final[dict[str, tuple[list[dict[str, Any]], ListClass, Attribution]]] = {
    "complete_empty": ([], ListClass.L0, Attribution.ABSENT),
    "one_matching_active": ([rd.appt_row()], ListClass.L1, Attribution.UNDETERMINED),
    "one_non_matching": ([rd.appt_row(starttime="11:00")], ListClass.L0, Attribution.ABSENT),
    "two_matching": ([rd.appt_row(), rd.appt_row(appointmentid="2002")], ListClass.LN,
                     Attribution.UNDETERMINED),
    "unknown": ([rd.appt_row(starttime="10:3")], ListClass.LU, Attribution.UNDETERMINED),
}


C08_PURE: Final[dict[str, tuple[list[Appointment] | Unknown, ListClass, Attribution]]] = {
    "complete_empty": ([], ListClass.L0, Attribution.ABSENT),
    "one_matching_active": ([MATCHING], ListClass.L1, Attribution.UNDETERMINED),
    "one_non_matching": ([replace(MATCHING, start_utc=rd.utc(2027, 3, 15, 15, 0),
                                  end_utc=rd.utc(2027, 3, 15, 15, 30))],
                         ListClass.L0, Attribution.ABSENT),
    "two_matching": ([MATCHING, replace(MATCHING, appointment_ref="3002")], ListClass.LN,
                     Attribution.UNDETERMINED),
    "unknown": (Unknown("read"), ListClass.LU, Attribution.UNDETERMINED),
}


@pytest.mark.parametrize("case", list(C08_PURE))
def test_c08_pure_classifier_table_control(case: str) -> None:
    """VB1-only control (passes at red): plan 4.3 with hand-built lists, correlation off."""
    found, lclass, attribution = C08_PURE[case]
    got, _match = _list_class(found, BIND, CANON)
    assert got is lclass
    assert classify_attribution(False, SlotClass.NA, got, CorrClass.CU) is attribution


@pytest.mark.parametrize("case", list(C08))
def test_c08_recovery_table(case: str) -> None:
    rows, lclass, attribution = C08[case]
    a, v, _s = rd.make(rd.pa_vendor(rows))
    found = rd.recover(a)
    assert isinstance(found, Unknown) is (case == "unknown")
    got, _match = _list_class(found, BIND, CANON)
    assert got is lclass
    caps = a.capabilities()
    assert caps.can_read_correlation is False
    assert classify_attribution(caps.can_read_correlation, SlotClass.NA, got,
                                CorrClass.CU) is attribution
    assert v.reqs() == [rd.pa_q()]


# ==== C-09: the binding practice is applied ====================================================


def test_c09_read_back_record_takes_the_binding_practice() -> None:
    a, v, _s = rd.make(get_vendor(rd.appt_row(appointmentid=REPLY_ID, practiceid="195901")))
    rec = run(a.get_appointment(BIND, REPLY_ID))
    assert isinstance(rec, Appointment) and rec.practice_id == PRACTICE
    assert v.reqs() == [GET_REPLY]


def test_c09_foreign_binding_get_appointment_zero_requests() -> None:
    a, v, _s = rd.make(get_vendor(rd.appt_row(appointmentid=REPLY_ID)))
    foreign = replace(BIND, practice_id="195901")
    assert isinstance(run(a.get_appointment(foreign, REPLY_ID)), Unknown)
    assert v.reqs() == []


# ==== C-11: the exact book form =================================================================


@pytest.mark.parametrize("slot_ref,dept,path_id", [(SLOT_1, "1", "1001"), (SLOT_21, "21", "1101")])
def test_c11_form_is_exactly_three_keys(slot_ref: str, dept: str, path_id: str) -> None:
    a, v, _s = rd.make(ok_vendor())
    book(a, slot_ref)
    assert v.reqs() == [rd.exp("PUT", f"/v1/{PRACTICE}/appointments/{path_id}",
                               form={"patientid": PATIENT, "reasonid": REASON,
                                     "departmentid": dept})]
    ((r),) = v.requests
    assert r.url.query == b""
    assert OP_REF.encode() not in r.content and b"bookingnote" not in r.content


# ==== C-13: reference and input refusals before any request =====================================


@pytest.mark.parametrize("slot_ref", [
    "ath1.195900.1.1001\n", "ath1.195900.1.01001", "ath2.195900.1.1001", "ath1.195900.1",
    "1001", "", "ath1.195901.1.1001", "ath1.195900.31.1001",
], ids=["newline", "leading_zero", "version", "short", "bare_id", "empty", "foreign_practice",
        "unbound_department"])
def test_c13_bad_slot_ref_validation_zero_requests(slot_ref: str) -> None:
    a, v, _s = rd.make(ok_vendor())
    raw = book(a, slot_ref)
    assert raw == BookRaw(BookRawKind.VALIDATION)
    assert normalise_book(a.capabilities(), raw).kind is NormalisedKind.REJECTED
    assert v.reqs() == []


@pytest.mark.parametrize("visit", [VisitBinding(rd.VT, "63"), VisitBinding("VT-9", TYPE)],
                         ids=["vendor_type_differs", "visit_not_bound"])
def test_c13_unknown_reason_for_the_visit(visit: VisitBinding) -> None:
    a, v, _s = rd.make(ok_vendor())
    assert book(a, visit=visit) == BookRaw(BookRawKind.VALIDATION)
    assert v.reqs() == []


@pytest.mark.parametrize("patient", ["04101", "4101\n", " 4101", "", "abc", "٤١٠١"])
def test_c13_non_strict_patient_ref(patient: str) -> None:
    a, v, _s = rd.make(ok_vendor())
    raw = book(a, patient=patient)
    assert raw == BookRaw(BookRawKind.VALIDATION)
    assert normalise_book(a.capabilities(), raw).kind is NormalisedKind.REJECTED
    assert v.reqs() == []


# ==== C-14, C-15, C-15b: department travels in the reference; restart; two clinics ==============


def test_c14_each_slot_books_its_own_department() -> None:
    a, v, _s = rd.make(ok_vendor())
    assert book(a, SLOT_21).kind is BookRawKind.SUCCESS
    assert book(a, SLOT_1).kind is BookRawKind.SUCCESS
    assert v.reqs() == [PUT_21, PUT_1]


BIND_REV: Final = ClinicBinding(rd.CLINIC, PRACTICE,
                                (DepartmentBinding("21", rd.AZ), DepartmentBinding("1", rd.NY)),
                                (VisitBinding(rd.VT, TYPE),))


def test_c15_fresh_instance_with_equal_configuration_books_the_same_request() -> None:
    minted, mv, _ms = rd.make(rd.open_vendor({"1": [], "21": rd.GOOD_DEPT_21}))
    (slot,) = rd.open_slots(minted)
    assert slot.slot_ref == SLOT_21
    assert mv.reqs() == rd.OPEN_BOTH
    fresh, v, _s = rd.make(ok_vendor(), clinic=BIND_REV)
    assert book(fresh, slot.slot_ref, b=BIND).kind is BookRawKind.SUCCESS
    assert book(fresh, slot.slot_ref, b=BIND_REV).kind is BookRawKind.SUCCESS
    assert v.reqs() == [PUT_21, PUT_21]


def test_c15_other_practice_reference_with_identical_vendor_id_refused() -> None:
    a, v, _s = rd.make(ok_vendor(), clinic=BIND_REV)
    assert book(a, "ath1.195901.21.1101") == BookRaw(BookRawKind.VALIDATION)
    assert v.reqs() == []


CLINIC_B: Final = ClinicBinding("syn-clinic-b", PRACTICE, (DepartmentBinding("31", rd.NY),),
                                (VisitBinding(rd.VT, TYPE),))
ATHENA_B: Final = AthenaBinding(
    clinic_id="syn-clinic-b", practice_id=PRACTICE, reasons={TYPE: REASON},
    providers={("31", TYPE): ("74",)}, sites={"31": ("L-31", "Synthetic Clinic B, Main")},
    provider_display={"74": "Dr. Synthetic Okafor"})


def test_c15b_clinic_a_refuses_clinic_b_department() -> None:
    a, v, _s = rd.make(ok_vendor())
    assert book(a, "ath1.195900.31.100") == BookRaw(BookRawKind.VALIDATION)
    assert v.reqs() == []


def test_c15b_control_clinic_b_books_its_own_department() -> None:
    b, v, _s = rd.make(ok_vendor(), clinic=CLINIC_B, athena=ATHENA_B, zones={"31": rd.NY})
    assert book(b, "ath1.195900.31.100", b=CLINIC_B).kind is BookRawKind.SUCCESS
    put_31 = rd.put_q("100", "31")
    assert v.reqs() == [put_31]
    assert book(b, SLOT_1, b=CLINIC_B) == BookRaw(BookRawKind.VALIDATION)
    assert v.reqs() == [put_31]


# ==== C-16: the method guard (plan 2.3, BC-R5a) =================================================


def healthy_vendor() -> rd.Vendor:
    """Answers every documented request well, so a refusal can only come from the guard."""
    open_r = rd.open_vendor({"1": [rd.open_row()], "21": rd.GOOD_DEPT_21}).respond
    pa_r = rd.pa_vendor([rd.appt_row()]).respond
    pat_r = rd.patients_vendor([rd.patient_row(PATIENT)]).respond

    def respond(r: httpx.Request) -> httpx.Response:
        path = r.url.path
        if r.method == "PUT":
            return httpx.Response(200, json=[{"appointmentid": REPLY_ID}])
        if path == f"/v1/{PRACTICE}/appointments/open":
            return open_r(r)
        if path == f"/v1/{PRACTICE}/patients":
            return pat_r(r)
        if path == f"/v1/{PRACTICE}/patients/{PATIENT}/appointments":
            return pa_r(r)
        if path == f"/v1/{PRACTICE}/appointments/1001":
            return httpx.Response(200, json=[rd.appt_row(appointmentid="1001",
                                                         appointmentstatus="o")])
        if path == f"/v1/{PRACTICE}/appointments/2001":
            return httpx.Response(200, json=[rd.appt_row()])
        return httpx.Response(404, text="no")
    return rd.Vendor(respond)


Method = Callable[[AthenaSchedulingAdapter, ClinicBinding], Any]
METHODS: Final[dict[str, Method]] = {
    "search_patients": lambda a, b: a.search_patients(b, PatientCriteria(phone=rd.PHONE)),
    "search_open_slots": lambda a, b: a.search_open_slots(b, b.visit_types[0], rd.W),
    "read_slot": lambda a, b: a.read_slot(b, SLOT_1),
    "book": lambda a, b: a.book(b, SLOT_1, PATIENT, b.visit_types[0], OP_REF),
    "get_appointment": lambda a, b: a.get_appointment(b, "2001"),
    "list_patient_appointments": lambda a, b: a.list_patient_appointments(b, PATIENT, rd.W),
}
CHANGED: Final[dict[str, ClinicBinding]] = {
    "department_added": replace(BIND, departments=(*BIND.departments,
                                                   DepartmentBinding("31", rd.NY))),
    "zone_changed": replace(BIND, departments=(DepartmentBinding("1", rd.NY),
                                               DepartmentBinding("21", "America/Denver"))),
    "visit_mapping_changed": replace(BIND, visit_types=(VisitBinding(rd.VT, "63"),)),
}


def refused(name: str, out: object) -> bool:
    if name == "read_slot":
        return getattr(out, "kind", None) is SlotStateKind.UNKNOWN
    if name == "book":
        return out == BookRaw(BookRawKind.VALIDATION)
    return isinstance(out, Unknown)


@pytest.mark.parametrize("change", list(CHANGED))
@pytest.mark.parametrize("name", list(METHODS))
def test_c16_changed_binding_refused_zero_requests(name: str, change: str) -> None:
    a, v, _s = rd.make(healthy_vendor())
    assert refused(name, run(METHODS[name](a, CHANGED[change])))
    assert v.reqs() == []


#: exact traffic of each method under an equal binding; availability follows the department order
#: of the binding passed (contract clarification, BC-RED-2)
EQUAL_REQS: Final[dict[str, dict[str, list[rd.Req]]]] = {
    "same_order": {
        "search_patients": [rd.pat_q()],
        "search_open_slots": [rd.open_q("1", "71"), rd.open_q("21", "72")],
        "read_slot": [rd.get_q("1001")],
        "book": [PUT_1],
        "get_appointment": [rd.get_q("2001")],
        "list_patient_appointments": [rd.pa_q()],
    },
    "other_order": {
        "search_patients": [rd.pat_q()],
        "search_open_slots": [rd.open_q("21", "72"), rd.open_q("1", "71")],
        "read_slot": [rd.get_q("1001")],
        "book": [PUT_1],
        "get_appointment": [rd.get_q("2001")],
        "list_patient_appointments": [rd.pa_q()],
    },
}


@pytest.mark.parametrize("order", ["same_order", "other_order"])
@pytest.mark.parametrize("name", list(METHODS))
def test_c16_equal_binding_accepted(name: str, order: str) -> None:
    b = BIND if order == "same_order" else BIND_REV
    a, v, _s = rd.make(healthy_vendor())
    out = run(METHODS[name](a, b))
    assert not refused(name, out)
    assert v.reqs() == EQUAL_REQS[order][name]
    if name == "read_slot":
        assert out.kind is SlotStateKind.OPEN
