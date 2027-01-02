"""P1b CP-B: athenahealth read maps (`vbc_athena`, `vbc_athena_map`), rows B-00a..B-19.

Governing: `claude_p1b-cpbc-plan-v1r4-2026-12-30.md` (Codex ALIGN 88f2a3fb) sections 1, 2.2-2.7,
2.6a and 4.1. The specification is written here as literals (ids, limits, caps, query strings,
expected values, the F01-F39 inventory), never derived from the module under test.

Fixtures only: a recording `httpx.MockTransport` vendor, synthetic ids, synthetic phone numbers in
the 555 range and synthetic dates of birth. No network, no database, no credentials. Every row
builds its own adapter, vendor and evidence (no order dependence) and asserts the exact request
list it expects, including "zero requests".

Evidence comes from the CP-A gate's own fixture builders (`test_vbc_evidence`, imported as a
sibling module in prepend import mode, as the CP-K guard does with the CP-A2 harness).
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from urllib.parse import parse_qsl, urlsplit

import httpx
import pytest
import test_vbc_evidence as ev  # the CP-A gate fixtures (same directory, prepend import mode)

from haloflow.m05 import vbc_athena_map as amap
from haloflow.m05.vb_contract import (
    Appointment,
    BookRawKind,
    Candidate,
    Capabilities,
    ClinicBinding,
    DepartmentBinding,
    PatientCriteria,
    Slot,
    SlotState,
    SlotStateKind,
    Unknown,
    VisitBinding,
    Window,
)
from haloflow.m05.vbc_athena import (
    AthenaBinding,
    AthenaSchedulingAdapter,
    ConstructionRefused,
)
from haloflow.m05.vbc_evidence import EvidenceRefused, TrustedRun

# ---- the specification (plan 2.2, 2.5, 2.6a, 2.7): literals ------------------------------------

HOST: Final = "https://api.preview.platform.athenahealth.com"
PRACTICE: Final = "195900"
CLINIC: Final = "syn-clinic-a"
NY: Final = "America/New_York"
AZ: Final = "America/Phoenix"
VT: Final = "VT-1"
TYPE: Final = "62"            # vendor_visit_type_id = athena appointmenttypeid
REASON: Final = "5"           # athena reasonid for TYPE (request only)
PHONE: Final = "+15550100001"
ANYPHONE: Final = "5550100001"
PATIENT: Final = "4101"
BIND: Final = ClinicBinding(CLINIC, PRACTICE,
                            (DepartmentBinding("1", NY), DepartmentBinding("21", AZ)),
                            (VisitBinding(VT, TYPE),))
VISIT: Final = BIND.visit_types[0]
SITE_1: Final = ("L-1", "Synthetic Clinic A, Suite 2")
SITE_21: Final = ("L-21", "Synthetic Clinic A, Desert Annex")
ATHENA: Final = AthenaBinding(
    clinic_id=CLINIC, practice_id=PRACTICE, reasons={TYPE: REASON},
    providers={("1", TYPE): ("71",), ("21", TYPE): ("72",)},
    sites={"1": SITE_1, "21": SITE_21},
    provider_display={"71": "Dr. Synthetic Rivera", "72": "Dr. Synthetic Chen",
                      "73": "Dr. Synthetic Park"})
ZONES: Final = {"1": NY, "21": AZ}
#: plan 2.6a literal limits and caps
OPEN_LIMIT, PAT_LIMIT, PA_LIMIT = 500, 50, 500
#: a window inside one local day in both zones (2027-03-15, EDT and MST)
W: Final = Window(datetime(2027, 3, 15, 12, 0, tzinfo=UTC),
                  datetime(2027, 3, 15, 22, 0, tzinfo=UTC))
ALL_FALSE: Final = Capabilities(False, False, False, "generic", False)


def utc(*a: int) -> datetime:
    return datetime(*a, tzinfo=UTC)


def run(coro: Any) -> Any:
    return asyncio.run(coro)


# ---- the recording vendor ----------------------------------------------------------------------

class Vendor:
    """Every request is recorded; `respond` decides the reply (default 404 non-JSON)."""

    def __init__(self, respond: Callable[[httpx.Request], httpx.Response] | None = None) -> None:
        self.requests: list[httpx.Request] = []
        self.respond = respond or (lambda r: httpx.Response(404, text="not found"))

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.respond(request)

    def calls(self) -> list[tuple[str, str, dict[str, str]]]:
        """Convenience view (offsets, dates) only; exact traffic is asserted with `reqs`."""
        return [(r.method, r.url.path, dict(parse_qsl(r.url.query.decode())))
                for r in self.requests]

    def reqs(self) -> list[Req]:
        return [req(r) for r in self.requests]


# ---- the lossless request representation (BC-RED-2) --------------------------------------------

#: (method, scheme, host, port, path, sorted query pairs with multiplicity, body content type,
#:  sorted form pairs with multiplicity)
Req = tuple[str, str, str, int | None, str, tuple[tuple[str, str], ...], str,
            tuple[tuple[str, str], ...]]
HOST_NAME: Final = "api.preview.platform.athenahealth.com"
FORM: Final = "application/x-www-form-urlencoded"


def _pairs(raw: bytes) -> tuple[tuple[str, str], ...]:
    return tuple(sorted(parse_qsl(raw.decode("utf-8", "replace"), keep_blank_values=True)))


def req(r: httpx.Request) -> Req:
    body = r.content
    ctype = r.headers.get("content-type", "").split(";")[0] if body else ""
    return (r.method, r.url.scheme, r.url.host, r.url.port, r.url.path, _pairs(r.url.query),
            ctype, _pairs(body) if body else ())


def exp(method: str, path: str, query: dict[str, str] | None = None,
        form: dict[str, str] | None = None) -> Req:
    """An independently literal expected request on the fixed origin."""
    return (method, "https", HOST_NAME, None, path, tuple(sorted((query or {}).items())),
            FORM if form else "", tuple(sorted((form or {}).items())))


D15: Final = "03/15/2027"


def open_q(dept: str, provider: str, offset: int = 0, start: str = D15, end: str = D15,
           reason: str = REASON) -> Req:
    return exp("GET", f"/v1/{PRACTICE}/appointments/open",
               {"departmentid": dept, "reasonid": reason, "providerid": provider,
                "startdate": start, "enddate": end, "limit": "500", "offset": str(offset)})


#: the two availability requests of the default binding and window (department order 1, 21)
OPEN_BOTH: Final = [open_q("1", "71"), open_q("21", "72")]


def pa_q(offset: int = 0, start: str = D15, end: str = D15, patient: str = PATIENT) -> Req:
    return exp("GET", f"/v1/{PRACTICE}/patients/{patient}/appointments",
               {"showpast": "true", "showcancelled": "true", "startdate": start, "enddate": end,
                "limit": "500", "offset": str(offset)})


def pat_q(offset: int = 0) -> Req:
    return exp("GET", f"/v1/{PRACTICE}/patients",
               {"anyphone": "5550100001", "limit": "50", "offset": str(offset)})


def get_q(appointment_id: str) -> Req:
    return exp("GET", f"/v1/{PRACTICE}/appointments/{appointment_id}")


def put_q(appointment_id: str, dept: str, patient: str = PATIENT,
          reason: str = REASON) -> Req:
    return exp("PUT", f"/v1/{PRACTICE}/appointments/{appointment_id}",
               form={"patientid": patient, "reasonid": reason, "departmentid": dept})


def next_url(request: httpx.Request, offset: int) -> str:
    return str(request.url.copy_set_param("offset", str(offset)))


def paged(key: str, rows: list[dict[str, Any]],
          limit: int) -> Callable[[httpx.Request], httpx.Response]:
    """An honest paginated endpoint: totalcount = len(rows), full pages, `next` until done."""

    def respond(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params.get("offset", "0"))
        chunk = rows[offset:offset + limit]
        body: dict[str, Any] = {key: chunk, "totalcount": len(rows)}
        if offset + len(chunk) < len(rows):
            body["next"] = next_url(request, offset + len(chunk))
        return httpx.Response(200, json=body)

    return respond


class RecSink:
    def __init__(self) -> None:
        self.events: list[tuple[str, str, int]] = []

    def excluded(self, read: str, reason: str, count: int) -> None:
        self.events.append((read, reason, count))

    def total(self, reason: str) -> int:
        return sum(c for _r, why, c in self.events if why == reason)


# ---- evidence and construction -----------------------------------------------------------------

def evidence_inputs(*, mode: str = "fixture",
                    claims: Callable[[list[bytes]], list[Any]] | None = None,
                    mappings: list[dict[str, Any]]
                    | Callable[[list[bytes]], list[dict[str, Any]]] | None = None,
                    practice: str = PRACTICE) -> dict[str, Any]:
    """`mappings` may be a builder of the record lines (a probed mapping cites a record line)."""
    ls = ev.build_record(mode=mode, start_over={"practice_id": practice}) if practice != PRACTICE \
        else ev.build_record(mode=mode)
    maps = mappings(ls) if callable(mappings) else mappings
    doc = ev.dumps(ev.evidence(ls, claims(ls) if claims else None, maps,
                               practice_id=practice))
    rec = ev.join(ls)
    return {"evidence_bytes": doc, "record_bytes": rec,
            "trusted": TrustedRun(run_id=ev.RUN, record_sha256=ev.sha(rec),
                                  evidence_sha256=ev.sha(doc)),
            "export_index": ev.EXPORT_INDEX}


def client_for(vendor: Vendor) -> httpx.AsyncClient:
    # follow_redirects=True on purpose: the adapter must refuse redirects itself (B-07h)
    return httpx.AsyncClient(base_url=HOST, transport=httpx.MockTransport(vendor),
                             follow_redirects=True)


def make(vendor: Vendor | None = None, *, clinic: ClinicBinding = BIND,
         athena: AthenaBinding = ATHENA, zones: dict[str, str] | None = None,
         sink: RecSink | None = None,
         **ev_kw: Any) -> tuple[AthenaSchedulingAdapter, Vendor, RecSink]:
    v = vendor or Vendor()
    s = sink or RecSink()
    a = AthenaSchedulingAdapter.from_evidence(
        client=client_for(v), clinic=clinic, athena=athena,
        department_zones=ZONES if zones is None else zones, sink=s, **evidence_inputs(**ev_kw))
    return a, v, s


# ---- vendor row builders (synthetic, plan 2.7 fixture shapes) ----------------------------------

def open_row(**over: Any) -> dict[str, Any]:
    row: dict[str, Any] = {"appointmentid": "1001", "departmentid": "1", "date": "03/15/2027",
                           "starttime": "10:30", "duration": 30, "providerid": "71",
                           "appointmenttypeid": TYPE, "reasonid": "999"}
    row.update(over)
    return row


def appt_row(**over: Any) -> dict[str, Any]:
    row: dict[str, Any] = {"appointmentid": "2001", "patientid": PATIENT, "appointmentstatus": "f",
                           "departmentid": "1", "date": "03/15/2027", "starttime": "10:30",
                           "duration": 30, "providerid": "71", "appointmenttypeid": TYPE}
    row.update(over)
    return row


def patient_row(pid: str, dob: str | None = "01/01/1970") -> dict[str, Any]:
    row: dict[str, Any] = {"patientid": pid, "firstname": "Synthetic", "lastname": "Caller"}
    if dob is not None:
        row["dob"] = dob
    return row


SLOT_1001: Final = Slot("ath1.195900.1.1001", PRACTICE, utc(2027, 3, 15, 14, 30),
                        utc(2027, 3, 15, 15, 0), "1", "71", "L-1", (TYPE,))
APPT_2001: Final = Appointment("2001", PRACTICE, PATIENT, "active", utc(2027, 3, 15, 14, 30),
                               utc(2027, 3, 15, 15, 0), "1", "71", "L-1", (TYPE,),
                               "Dr. Synthetic Rivera", "Synthetic Clinic A, Suite 2", None)


def open_vendor(rows_by_dept: dict[str, list[dict[str, Any]]]) -> Vendor:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path != f"/v1/{PRACTICE}/appointments/open":
            return httpx.Response(404, text="no")
        rows = rows_by_dept.get(request.url.params.get("departmentid", ""), [])
        return paged("appointments", rows, OPEN_LIMIT)(request)
    return Vendor(respond)


def pa_vendor(rows: list[dict[str, Any]]) -> Vendor:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path != f"/v1/{PRACTICE}/patients/{PATIENT}/appointments":
            return httpx.Response(404, text="no")
        return paged("appointments", rows, PA_LIMIT)(request)
    return Vendor(respond)


def patients_vendor(rows: list[dict[str, Any]]) -> Vendor:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path != f"/v1/{PRACTICE}/patients":
            return httpx.Response(404, text="no")
        return paged("patients", rows, PAT_LIMIT)(request)
    return Vendor(respond)


def json_vendor(body: Any, status: int = 200) -> Vendor:
    return Vendor(lambda r: httpx.Response(status, json=body))


def open_slots(a: AthenaSchedulingAdapter, window: Window = W) -> Any:
    return run(a.search_open_slots(BIND, VISIT, window))


def recover(a: AthenaSchedulingAdapter, window: Window = W) -> Any:
    return run(a.list_patient_appointments(BIND, PATIENT, window))


def lookup(a: AthenaSchedulingAdapter, criteria: PatientCriteria | None = None) -> Any:
    return run(a.search_patients(BIND, criteria or PatientCriteria(phone=PHONE)))


# ==== B-00: evidence before construction (plan 2.3, BC-R1) ======================================


def test_b00a_absent_evidence_refused_with_zero_requests() -> None:
    v = Vendor()
    inputs = evidence_inputs()
    inputs["evidence_bytes"] = None
    with pytest.raises(EvidenceRefused) as exc:
        AthenaSchedulingAdapter.from_evidence(client=client_for(v), clinic=BIND, athena=ATHENA,
                                              department_zones=ZONES, sink=RecSink(), **inputs)
    assert exc.value.code == "ABSENT"
    assert v.requests == []


@pytest.mark.parametrize("damage", ["evidence_bytes", "record_digest"])
def test_b00b_tampered_evidence_refused(damage: str) -> None:
    v = Vendor()
    inputs = evidence_inputs()
    if damage == "evidence_bytes":
        inputs["evidence_bytes"] = inputs["evidence_bytes"] + b" "
        code = "FILE_DIGEST"
    else:
        t = inputs["trusted"]
        inputs["trusted"] = TrustedRun(t.run_id, "0" * 64, t.evidence_sha256)
        code = "RECORD_DIGEST"
    with pytest.raises(EvidenceRefused) as exc:
        AthenaSchedulingAdapter.from_evidence(client=client_for(v), clinic=BIND, athena=ATHENA,
                                              department_zones=ZONES, sink=RecSink(), **inputs)
    assert exc.value.code == code
    assert v.requests == []


@pytest.mark.parametrize("case", ["evidence_practice", "athena_practice", "athena_clinic"])
def test_b00c_wrong_practice_or_clinic_refused(case: str) -> None:
    v = Vendor()
    athena = ATHENA
    kw: dict[str, Any] = {}
    if case == "evidence_practice":
        kw["practice"] = "195901"
    elif case == "athena_practice":
        athena = AthenaBinding("syn-clinic-a", "195901", ATHENA.reasons, ATHENA.providers,
                               ATHENA.sites, ATHENA.provider_display)
    else:
        athena = AthenaBinding("syn-clinic-b", PRACTICE, ATHENA.reasons, ATHENA.providers,
                               ATHENA.sites, ATHENA.provider_display)
    with pytest.raises((EvidenceRefused, ConstructionRefused)) as exc:
        AthenaSchedulingAdapter.from_evidence(client=client_for(v), clinic=BIND, athena=athena,
                                              department_zones=ZONES, sink=RecSink(),
                                              **evidence_inputs(**kw))
    if isinstance(exc.value, ConstructionRefused):
        assert exc.value.code == "PRACTICE"
    assert v.requests == []


def test_b00d_valid_fixture_evidence_constructs_all_false() -> None:
    a, v, _s = make()
    assert a.capabilities() == ALL_FALSE
    assert v.requests == []


def test_b00e_capabilities_masked_whatever_the_evidence(monkeypatch: pytest.MonkeyPatch) -> None:
    # CAP-1 and conflict_signal proven: the conflict proof needs the probed OCCUPIED mapping
    proven, pv, _s = make(mode="provider", claims=ev.full_claims,
                          mappings=lambda ls: [ev.occupied_probe(ls)])
    assert proven.capabilities() == Capabilities(False, False, False, "distinct", False)
    assert pv.reqs() == []
    # a future CP-K evidence object advertising correlation and CAP-1: still masked here
    from haloflow.m05 import vbc_evidence
    monkeypatch.setattr(vbc_evidence.CapabilityEvidence, "capabilities",
                        lambda self: Capabilities(True, True, True, "generic", True))
    future, fv, _s2 = make()
    assert future.capabilities() == ALL_FALSE
    assert fv.reqs() == []


@pytest.mark.parametrize("case", ["direct_init", "zone_missing", "zone_not_iana", "zone_differs",
                                  "reason_missing", "site_missing", "display_missing",
                                  "display_blank", "provider_pair_missing"])
def test_b00f_construction_checks(case: str) -> None:
    v = Vendor()
    if case == "direct_init":
        with pytest.raises(TypeError):
            AthenaSchedulingAdapter(_token=object())  # type: ignore[call-arg]
        assert v.requests == []
        return
    zones: dict[str, str] = dict(ZONES)
    athena = ATHENA
    code = "ZONE"
    if case == "zone_missing":
        del zones["21"]
    elif case == "zone_not_iana":
        zones["21"] = "MST"
    elif case == "zone_differs":
        zones["21"] = "America/Denver"
    else:
        code = "BINDING"
        reasons, providers = dict(ATHENA.reasons), dict(ATHENA.providers)
        sites, disp = dict(ATHENA.sites), dict(ATHENA.provider_display)
        if case == "reason_missing":
            reasons.clear()
        elif case == "site_missing":
            del sites["21"]
        elif case == "display_missing":
            del disp["72"]
        elif case == "display_blank":
            disp["71"] = " "
        else:
            del providers[("21", TYPE)]
        athena = AthenaBinding(CLINIC, PRACTICE, reasons, providers, sites, disp)
    with pytest.raises(ConstructionRefused) as exc:
        make(v, athena=athena, zones=zones)
    assert exc.value.code == code
    assert v.requests == []


# ==== B-01..B-04, B-13, B-18: strict availability rows (excluded and counted) ===================


GOOD_DEPT_21: Final = [open_row(appointmentid="1101", departmentid="21", starttime="08:00",
                                providerid="72")]
SLOT_1101: Final = Slot("ath1.195900.21.1101", PRACTICE, utc(2027, 3, 15, 15, 0),
                        utc(2027, 3, 15, 15, 30), "21", "72", "L-21", (TYPE,))


def test_b_open_control_two_departments_exact_requests() -> None:
    a, v, s = make(open_vendor({"1": [open_row()], "21": GOOD_DEPT_21}))
    assert open_slots(a) == [SLOT_1001, SLOT_1101]
    assert v.reqs() == OPEN_BOTH
    assert s.events == [] or all(c == 0 for _r, _w, c in s.events)


@pytest.mark.parametrize("field,value", [
    ("appointmentid", "1001\n"), ("appointmentid", " 1001"), ("appointmentid", "١٠"),
    ("appointmentid", "01001"), ("appointmentid", True), ("providerid", "71\n"),
    ("providerid", "07"), ("providerid", False)])
def test_b01_strict_ids_exclude_the_row(field: str, value: object) -> None:
    a, v, s = make(open_vendor({"1": [open_row(**{field: value})], "21": GOOD_DEPT_21}))
    assert open_slots(a) == [SLOT_1101]
    assert s.total("row_invalid") == 1
    assert v.reqs() == OPEN_BOTH


B02_BAD: Final = [
    ("date", "2027-03-15"), ("date", "3/15/2027"), ("date", "02/30/2027"),
    ("date", "03/15/2027\n"), ("starttime", "10:30 AM"), ("starttime", "24:00"),
    ("starttime", "9:30"), ("starttime", "10:60")]


@pytest.mark.parametrize("field,value", B02_BAD)
def test_b02_strict_date_time_exclude_the_row(field: str, value: str) -> None:
    a, v, s = make(open_vendor({"1": [open_row(**{field: value})], "21": GOOD_DEPT_21}))
    assert open_slots(a) == [SLOT_1101]
    assert s.total("row_invalid") == 1
    assert v.reqs() == OPEN_BOTH


@pytest.mark.parametrize("field,value", B02_BAD)
@pytest.mark.parametrize("shape", ["sole", "valid_plus_invalid"])
def test_b02_reconciliation_invalid_date_time_whole_read_unknown(field: str, value: str,
                                                                shape: str) -> None:
    """B-02's reconciliation counterpart (plan 2.6 row table): the whole read is Unknown; with
    a valid row alongside, silently dropping the bad row would return [APPT_2001]."""
    bad = appt_row(appointmentid="2002", **{field: value})
    rows = [bad] if shape == "sole" else [appt_row(), bad]
    a, v, _s = make(pa_vendor(rows))
    assert isinstance(recover(a), Unknown)
    assert v.reqs() == [pa_q()]


def test_b02_reconciliation_valid_pair_control() -> None:
    a, v, _s = make(pa_vendor([appt_row(), appt_row(appointmentid="2002", starttime="11:00")]))
    assert [r.appointment_ref for r in recover(a)] == ["2001", "2002"]
    assert v.reqs() == [pa_q()]


def test_b03_dst_gap_excluded_never_shifted() -> None:
    w = Window(utc(2027, 3, 14, 5, 0), utc(2027, 3, 14, 12, 0))
    gap = open_row(date="03/14/2027", starttime="02:30")
    a, v, s = make(open_vendor({"1": [gap], "21": []}))
    assert open_slots(a, w) == []
    assert s.total("row_invalid") == 1
    # NY 00:00 EST .. 08:00 EDT on 03/14; AZ 22:00 on 03/13 .. 05:00 on 03/14
    assert v.reqs() == [open_q("1", "71", start="03/14/2027", end="03/14/2027"),
                        open_q("21", "72", start="03/13/2027", end="03/14/2027")]
    a2, v2, _s2 = make(pa_vendor([appt_row(date="03/14/2027", starttime="02:30")]))
    assert isinstance(recover(a2, w), Unknown)
    assert v2.reqs() == [pa_q(start="03/13/2027", end="03/14/2027")]


def test_b04_dst_fold_excluded_never_guessed() -> None:
    w = Window(utc(2027, 11, 7, 4, 0), utc(2027, 11, 7, 8, 0))
    fold = open_row(date="11/07/2027", starttime="01:30")
    a, v, s = make(open_vendor({"1": [fold], "21": []}))
    assert open_slots(a, w) == []
    assert s.total("row_invalid") == 1
    # NY 00:00 EDT .. 03:00 EST on 11/07; AZ 21:00 on 11/06 .. 01:00 on 11/07
    assert v.reqs() == [open_q("1", "71", start="11/07/2027", end="11/07/2027"),
                        open_q("21", "72", start="11/06/2027", end="11/07/2027")]
    a2, v2, _s2 = make(pa_vendor([appt_row(date="11/07/2027", starttime="01:30")]))
    assert isinstance(recover(a2, w), Unknown)
    assert v2.reqs() == [pa_q(start="11/06/2027", end="11/07/2027")]


@pytest.mark.parametrize("missing", ["appointmentid", "date", "starttime", "duration",
                                     "departmentid", "providerid", "appointmenttypeid"])
def test_b13_missing_required_field_excluded(missing: str) -> None:
    row = open_row()
    del row[missing]
    a, v, s = make(open_vendor({"1": [row], "21": GOOD_DEPT_21}))
    assert open_slots(a) == [SLOT_1101]
    assert s.total("row_invalid") == 1
    assert v.reqs() == OPEN_BOTH


@pytest.mark.parametrize("value", [None, True, 0, -5, 481, "30 ", "030", "", 30.0])
def test_b18_bad_duration(value: object) -> None:
    row = open_row()
    if value is None:
        del row["duration"]
    else:
        row["duration"] = value
    a, v, s = make(open_vendor({"1": [row], "21": []}))
    assert open_slots(a) == []
    assert s.total("row_invalid") == 1
    assert v.reqs() == OPEN_BOTH
    bad = appt_row()
    if value is None:
        del bad["duration"]
    else:
        bad["duration"] = value
    a2, v2, _s2 = make(pa_vendor([bad]))
    assert isinstance(recover(a2), Unknown)
    assert v2.reqs() == [pa_q()]


@pytest.mark.parametrize("value", [30, "30", 480])
def test_b18_valid_duration_sets_end(value: object) -> None:
    # BC-RED-1: 480 minutes from 14:30Z ends 22:30Z, so the window reaches 23:00Z (plan 2.6:
    # rows are kept only if end_utc <= window.end); local dates are still 03/15 in both zones
    wide = Window(utc(2027, 3, 15, 12, 0), utc(2027, 3, 15, 23, 0))
    a, v, s = make(open_vendor({"1": [open_row(duration=value)], "21": []}))
    (slot,) = open_slots(a, wide)
    minutes = 30 if value in (30, "30") else 480
    assert slot.end_utc == utc(2027, 3, 15, 14, 30) + timedelta(minutes=minutes)
    assert s.total("out_of_window") == 0
    assert v.reqs() == OPEN_BOTH


def test_b18_slot_ending_after_the_window_is_excluded_and_counted() -> None:
    a, v, s = make(open_vendor({"1": [open_row(duration=480)], "21": []}))
    assert open_slots(a) == []          # ends 22:30Z, after W.end 22:00Z
    assert s.total("out_of_window") == 1
    assert v.reqs() == OPEN_BOTH


def test_b05b_row_department_differs_from_query_excluded() -> None:
    a, v, s = make(open_vendor({"1": [open_row(departmentid="21")], "21": []}))
    assert open_slots(a) == []
    assert s.total("row_invalid") == 1
    assert v.reqs() == OPEN_BOTH


def test_b09_unbound_provider_excluded_never_blank() -> None:
    a, v, s = make(open_vendor({"1": [open_row(providerid="73")], "21": GOOD_DEPT_21}))
    assert open_slots(a) == [SLOT_1101]
    assert s.total("provider_unbound") == 1
    assert v.reqs() == OPEN_BOTH


def test_b_open_rows_outside_window_excluded_and_counted() -> None:
    late = open_row(appointmentid="1002", starttime="19:00")  # 23:00Z, after W.end
    a, v, s = make(open_vendor({"1": [open_row(), late], "21": []}))
    assert open_slots(a) == [SLOT_1001]
    assert s.total("out_of_window") == 1
    assert v.reqs() == OPEN_BOTH


# ==== B-05: the method guard (plan 2.3) =========================================================


FOREIGN: Final = [
    ClinicBinding("syn-clinic-b", PRACTICE, BIND.departments, BIND.visit_types),
    ClinicBinding(CLINIC, "195901", BIND.departments, BIND.visit_types),
]


@pytest.mark.parametrize("other", FOREIGN, ids=["other_clinic", "other_practice"])
def test_b05_foreign_binding_zero_requests(other: ClinicBinding) -> None:
    empty = {"appointments": [], "totalcount": 0}
    a, v, _s = make(Vendor(lambda r: httpx.Response(200, json=empty)))
    assert isinstance(run(a.search_patients(other, PatientCriteria(phone=PHONE))), Unknown)
    assert isinstance(run(a.search_open_slots(other, VISIT, W)), Unknown)
    assert run(a.read_slot(other, "ath1.195900.1.1001")) == SlotState(SlotStateKind.UNKNOWN)
    assert run(a.book(other, "ath1.195900.1.1001", PATIENT, VISIT, "0" * 32)).kind \
        is BookRawKind.VALIDATION
    assert isinstance(run(a.get_appointment(other, "2001")), Unknown)
    assert isinstance(run(a.list_patient_appointments(other, PATIENT, W)), Unknown)
    assert v.reqs() == []


# ==== B-06, B-07*: the pagination contract (plan 2.6 / 2.6a) ====================================


def scripted(pages: list[Callable[[httpx.Request], httpx.Response]]) -> Vendor:
    it = iter(pages)
    return Vendor(lambda r: next(it)(r))


def pa_page(rows: list[dict[str, Any]], total: Any, nxt: Callable[[httpx.Request], str] | None
            = None, **extra: Any) -> Callable[[httpx.Request], httpx.Response]:
    def respond(request: httpx.Request) -> httpx.Response:
        body: dict[str, Any] = {"appointments": rows, "totalcount": total, **extra}
        if nxt is not None:
            body["next"] = nxt(request)
        return httpx.Response(200, json=body)
    return respond


def full(n: int, start: int = 0) -> list[dict[str, Any]]:
    """n interpretable rows outside W (other dates), distinct ids."""
    return [appt_row(appointmentid=str(5000 + start + i), date="03/20/2027") for i in range(n)]


def test_b06_totalcount_changes_between_pages() -> None:
    v = scripted([pa_page(full(500), 501, lambda r: next_url(r, 500)),
                  pa_page(full(1, 500), 502)])
    a, _v, _s = make(v)
    assert isinstance(recover(a), Unknown)
    assert v.reqs() == [pa_q(), pa_q(500)]


@pytest.mark.parametrize("target", ["other_host", "other_practice", "other_patient"])
def test_b07a_next_out_of_scope_never_requested(target: str) -> None:
    def nxt(r: httpx.Request) -> str:
        url = r.url.copy_set_param("offset", "500")
        if target == "other_host":
            return str(url.copy_with(host="evil.example.com"))
        if target == "other_practice":
            return str(url.copy_with(path=url.path.replace(PRACTICE, "195901")))
        return str(url.copy_with(path=url.path.replace(f"/patients/{PATIENT}/", "/patients/4102/")))
    v = scripted([pa_page(full(500), 501, nxt), pa_page(full(1, 500), 501)])
    a, _v, _s = make(v)
    assert isinstance(recover(a), Unknown)
    assert v.reqs() == [pa_q()]


@pytest.mark.parametrize("param,value", [("showcancelled", "false"), ("showpast", "false"),
                                         ("startdate", "03/16/2027"), ("limit", "100")])
def test_b07b_next_with_changed_filter(param: str, value: str) -> None:
    v = scripted([pa_page(full(500), 501,
                          lambda r: str(r.url.copy_set_param("offset", "500")
                                        .copy_set_param(param, value))),
                  pa_page(full(1, 500), 501)])
    a, _v, _s = make(v)
    assert isinstance(recover(a), Unknown)
    assert v.reqs() == [pa_q()]


def test_b07b_open_slots_next_with_changed_reason_or_department() -> None:
    for param, value in (("reasonid", "6"), ("departmentid", "21")):
        rows = [open_row(appointmentid=str(3000 + i), date="03/20/2027") for i in range(500)]

        def respond(r: httpx.Request, p: str = param, val: str = value,
                    rr: list[dict[str, Any]] = rows) -> httpx.Response:
            if r.url.params.get("departmentid") != "1":
                return httpx.Response(200, json={"appointments": [], "totalcount": 0})
            return httpx.Response(200, json={
                "appointments": rr, "totalcount": 501,
                "next": str(r.url.copy_set_param("offset", "500").copy_set_param(p, val))})
        a, v, _s = make(Vendor(respond))
        assert isinstance(open_slots(a), Unknown)
        # departments are read in the binding's order; the read stops at the first Unknown
        assert v.reqs() == [open_q("1", "71")]


@pytest.mark.parametrize("case", ["loop", "empty_page_with_next", "short_page_with_next"])
def test_b07c_no_progress(case: str) -> None:
    if case == "loop":
        v = scripted([pa_page(full(500), 1000, lambda r: next_url(r, 0)),
                      pa_page(full(500), 1000, lambda r: next_url(r, 0))])
    elif case == "empty_page_with_next":
        v = scripted([pa_page([], 1, lambda r: next_url(r, 0))])
    else:
        v = scripted([pa_page(full(3), 51, lambda r: next_url(r, 3))])
    a, _v, _s = make(v)
    assert isinstance(recover(a), Unknown)
    assert v.reqs() == [pa_q()]


def test_b07c_short_page_with_next_patients() -> None:
    v = scripted([lambda r: httpx.Response(200, json={
        "patients": [patient_row("4101"), patient_row("4102"), patient_row("4103")],
        "totalcount": 51, "next": next_url(r, 3)})])
    a, _v, _s = make(v)
    assert isinstance(lookup(a), Unknown)
    assert v.reqs() == [pat_q()]


@pytest.mark.parametrize("case", ["next_missing_outstanding", "extra_next_after_total"])
def test_b07d_next_disagrees_with_totalcount(case: str) -> None:
    if case == "next_missing_outstanding":
        v = scripted([pa_page(full(500), 501)])
        expected = [pa_q()]
    else:
        v = scripted([pa_page(full(500), 501, lambda r: next_url(r, 500)),
                      pa_page(full(1, 500), 501, lambda r: next_url(r, 501))])
        expected = [pa_q(), pa_q(500)]
    a, _v, _s = make(v)
    assert isinstance(recover(a), Unknown)
    assert v.reqs() == expected


def test_b07e_patients_exact_cap_complete() -> None:
    rows = [patient_row(str(6000 + i)) for i in range(100)]
    a, v, _s = make(patients_vendor(rows))
    out = lookup(a)
    assert [c.patient_ref for c in out] == [str(6000 + i) for i in range(100)]
    assert v.reqs() == [pat_q(), pat_q(50)]


def test_b07e_patients_one_over_cap_unknown_after_first_page() -> None:
    rows = [patient_row(str(6000 + i)) for i in range(101)]
    a, v, _s = make(patients_vendor(rows))
    assert isinstance(lookup(a), Unknown)
    assert v.reqs() == [pat_q()]


def test_b07e_patient_appointments_cap() -> None:
    a, v, _s = make(pa_vendor(full(2000)))
    assert recover(a) == []
    assert v.reqs() == [pa_q(), pa_q(500), pa_q(1000), pa_q(1500)]
    a2, v2, _s2 = make(pa_vendor(full(2001)))
    assert isinstance(recover(a2), Unknown)
    assert v2.reqs() == [pa_q()]


@pytest.mark.parametrize("where", ["within_page", "across_pages"])
def test_b07f_duplicate_row_id(where: str) -> None:
    if where == "within_page":
        v = scripted([pa_page([appt_row(), appt_row()], 2)])
        expected = [pa_q()]
    else:
        rows = full(500)
        v = scripted([pa_page(rows, 501, lambda r: next_url(r, 500)),
                      pa_page([rows[0]], 501)])
        expected = [pa_q(), pa_q(500)]
    a, _v, _s = make(v)
    assert isinstance(recover(a), Unknown)
    assert v.reqs() == expected


@pytest.mark.parametrize("body", [
    {"totalcount": 0}, {"appointments": {}, "totalcount": 0},
    {"appointments": [], "totalcount": True}, {"appointments": [], "totalcount": -1},
    {"appointments": [], "totalcount": "0"}, {"appointments": [], "totalcount": 0, "next": 5},
    {"appointments": ["2001"], "totalcount": 1}, [],
], ids=["key_missing", "not_list", "total_bool", "total_negative", "total_string", "next_not_str",
        "row_not_object", "envelope_list"])
def test_b07g_malformed_envelope(body: Any) -> None:
    a, v, _s = make(json_vendor(body))
    assert isinstance(recover(a), Unknown)
    assert v.reqs() == [pa_q()]


@pytest.mark.parametrize("status", [302, 404, 500, "non_json"])
def test_b07h_redirect_error_non_json(status: object) -> None:
    def respond(r: httpx.Request) -> httpx.Response:
        if r.url.path.endswith("/patients/4102/appointments"):
            return httpx.Response(200, json={"appointments": [appt_row(patientid="4102")],
                                             "totalcount": 1})
        if status == 302:
            return httpx.Response(302, headers={
                "location": f"{HOST}/v1/{PRACTICE}/patients/4102/appointments"})
        if status == "non_json":
            return httpx.Response(200, text="<html>")
        return httpx.Response(int(str(status)), json={"error": "x"})
    a, v, _s = make(Vendor(respond))
    assert isinstance(recover(a), Unknown)
    assert v.reqs() == [pa_q()]


# ==== B-08, B-16, B-17: reconciliation reads (plan 2.6 row table) ===============================


@pytest.mark.parametrize("status", ["o", "x", "2", "3", "4"])
def test_b08_non_f_status_is_inactive(status: str) -> None:
    a, v, _s = make(pa_vendor([appt_row(appointmentstatus=status)]))
    (rec,) = recover(a)
    assert rec.status == "inactive"
    assert v.reqs() == [pa_q()]


@pytest.mark.parametrize("status", ["z", "F", "", None, 2])
def test_b08_unknown_status_unknown(status: object) -> None:
    a, v, _s = make(pa_vendor([appt_row(appointmentstatus=status)]))
    assert isinstance(recover(a), Unknown)
    assert v.reqs() == [pa_q()]


def test_b_reconciliation_control_exact_record_and_request() -> None:
    a, v, _s = make(pa_vendor([appt_row()]))
    assert recover(a) == [APPT_2001]
    assert v.reqs() == [pa_q()]


@pytest.mark.parametrize("body", [
    {"error": "The appointment is not available."}, [],
    [appt_row(), appt_row(appointmentid="2002")],
    [appt_row(appointmentid="2002")],
], ids=["undocumented_not_found", "empty_list", "two_rows", "other_id"])
def test_b16_get_appointment_never_not_found(body: Any) -> None:
    a, v, _s = make(json_vendor(body, 404 if isinstance(body, dict) else 200))
    assert isinstance(run(a.get_appointment(BIND, "2001")), Unknown)
    assert v.reqs() == [get_q("2001")]


def test_b16_control_get_appointment_parses_the_row() -> None:
    a, v, _s = make(json_vendor([appt_row()]))
    assert run(a.get_appointment(BIND, "2001")) == APPT_2001
    assert v.reqs() == [get_q("2001")]


@pytest.mark.parametrize("case", ["sole_malformed", "valid_plus_malformed", "unbound_provider"])
def test_b17_uninterpretable_reconciliation_row_is_unknown(case: str) -> None:
    rows = {"sole_malformed": [appt_row(starttime="10:3")],
            "valid_plus_malformed": [appt_row(), appt_row(appointmentid="2002", starttime="25:00")],
            "unbound_provider": [appt_row(providerid="79")]}[case]
    a, v, _s = make(pa_vendor(rows))
    assert isinstance(recover(a), Unknown)
    assert v.reqs() == [pa_q()]


def test_b17c_empty_complete_read() -> None:
    a, v, _s = make(pa_vendor([]))
    assert recover(a) == []
    assert v.reqs() == [pa_q()]


def test_b17c_two_page_read_window_rows_and_counts() -> None:
    rows = full(498) + [appt_row(appointmentid="2001"), appt_row(appointmentid="2002",
                                                                  starttime="11:00"),
                        appt_row(appointmentid="2003", starttime="12:00")]
    a, v, s = make(pa_vendor(rows))
    out = recover(a)
    assert [r.appointment_ref for r in out] == ["2001", "2002", "2003"]
    assert s.total("out_of_window") == 498
    assert v.reqs() == [pa_q(), pa_q(500)]


def test_b17c_unbound_department_row_excluded_and_counted() -> None:
    a, v, s = make(pa_vendor([appt_row(), appt_row(appointmentid="2002", departmentid="31")]))
    assert recover(a) == [APPT_2001]
    assert s.total("dept_unbound") == 1
    assert v.reqs() == [pa_q()]


def test_b17c_foreign_patient_row_unknown() -> None:
    a, v, _s = make(pa_vendor([appt_row(patientid="4102")]))
    assert isinstance(recover(a), Unknown)
    assert v.reqs() == [pa_q()]


# ==== B-10, B-11: phone-only lookup (plan 2.5, BC-R2) ==========================================


def test_b10_phone_only_lookup_one_candidate() -> None:
    a, v, _s = make(patients_vendor([patient_row(PATIENT)]))
    assert lookup(a) == [Candidate(PATIENT, verified=False, dob="1970-01-01")]
    assert v.reqs() == [exp("GET", f"/v1/{PRACTICE}/patients",
                            {"anyphone": ANYPHONE, "limit": "50", "offset": "0"})]


def test_b10_absent_dob_is_none() -> None:
    a, v, _s = make(patients_vendor([patient_row(PATIENT, dob=None)]))
    assert lookup(a) == [Candidate(PATIENT, verified=False, dob=None)]
    assert v.reqs() == [pat_q()]


def test_b10c_no_dob_or_phone_in_sink_or_logs(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    a, v, s = make(patients_vendor([patient_row(PATIENT, dob="02/03/1971"),
                                    patient_row("4102", dob="04/05/1972")]))
    lookup(a)
    assert v.reqs() == [pat_q()]
    text = caplog.text + json.dumps(s.events)
    for secret in ("02/03/1971", "1971-02-03", "04/05/1972", "1972-04-05", PHONE, ANYPHONE):
        assert secret not in text


@pytest.mark.parametrize("criteria", [
    PatientCriteria(), PatientCriteria(phone=""), PatientCriteria(phone=ANYPHONE),
    PatientCriteria(phone=PHONE + "\n"), PatientCriteria(phone="+445550100001"),
    PatientCriteria(phone="+1555010000"), PatientCriteria(phone=PHONE, name="Synthetic Caller"),
    PatientCriteria(phone=PHONE, dob="1970-01-01"), PatientCriteria(name="Synthetic Caller"),
], ids=["none", "empty", "no_plus1", "newline", "uk", "short", "with_name", "with_dob",
        "name_only"])
def test_b10m_unsupported_criteria_zero_requests(criteria: PatientCriteria) -> None:
    a, v, _s = make(patients_vendor([patient_row(PATIENT)]))
    out = lookup(a, criteria)
    assert isinstance(out, Unknown) and out.reason == "criteria"
    assert v.reqs() == []


def test_b11_shared_phone_three_on_one_page() -> None:
    rows = [patient_row("4103"), patient_row("4101"), patient_row("4102")]
    a, v, _s = make(patients_vendor(rows))
    out = lookup(a)
    assert [c.patient_ref for c in out] == ["4103", "4101", "4102"]
    assert all(c.verified is False for c in out)
    assert v.reqs() == [pat_q()]


def test_b11p_fifty_one_candidates_on_two_pages() -> None:
    rows = [patient_row(str(7000 + i)) for i in range(51)]
    a, v, _s = make(patients_vendor(rows))
    out = lookup(a)
    assert [c.patient_ref for c in out] == [str(7000 + i) for i in range(51)]
    assert all(c.verified is False for c in out)
    assert v.reqs() == [
        exp("GET", f"/v1/{PRACTICE}/patients", {"anyphone": ANYPHONE, "limit": "50",
                                                 "offset": "0"}),
        exp("GET", f"/v1/{PRACTICE}/patients", {"anyphone": ANYPHONE, "limit": "50",
                                                 "offset": "50"})]


# ---- comparator controls (BC-RED-2): the representation itself must discriminate ---------------

ORIGIN: Final = f"https://{HOST_NAME}"


def _get(url: str) -> httpx.Request:
    return httpx.Request("GET", url)


def _put(url: str, body: bytes, ctype: str = FORM) -> httpx.Request:
    return httpx.Request("PUT", url, content=body, headers={"content-type": ctype})


PAT_PATH: Final = f"/v1/{PRACTICE}/patients"
PUT_PATH: Final = f"/v1/{PRACTICE}/appointments/1001"
GOOD_FORM: Final = f"patientid={PATIENT}&reasonid={REASON}&departmentid=1".encode()


def test_request_comparator_positive_controls() -> None:
    assert req(_get(f"{ORIGIN}{PAT_PATH}?anyphone=5550100001&limit=50&offset=0")) == pat_q()
    # parameter order is not significant; multiplicity and values are
    assert req(_get(f"{ORIGIN}{PAT_PATH}?offset=0&limit=50&anyphone=5550100001")) == pat_q()
    assert req(_put(f"{ORIGIN}{PUT_PATH}", GOOD_FORM)) == put_q("1001", "1")
    assert req(_get(f"{ORIGIN}/v1/{PRACTICE}/appointments/2001")) == get_q("2001")


@pytest.mark.parametrize("url", [
    f"https://wrong.invalid{PAT_PATH}?anyphone=5550100001&limit=50&offset=0",       # foreign host
    f"http://{HOST_NAME}{PAT_PATH}?anyphone=5550100001&limit=50&offset=0",          # scheme
    f"{ORIGIN}:8443{PAT_PATH}?anyphone=5550100001&limit=50&offset=0",                # port
    f"{ORIGIN}/v1/195901/patients?anyphone=5550100001&limit=50&offset=0",            # practice
    f"{ORIGIN}{PAT_PATH}?anyphone=5550100001&anyphone=5550100001&limit=50&offset=0",  # duplicate
    f"{ORIGIN}{PAT_PATH}?anyphone=5550100001&limit=50&offset=0&lastname=X",          # extra filter
    f"{ORIGIN}{PAT_PATH}?anyphone=5550100001&limit=50",                              # missing
    f"{ORIGIN}{PAT_PATH}?anyphone=5550100001&limit=50&offset=0&offset=50",           # dup offset
    f"{ORIGIN}{PAT_PATH}?anyphone=5550100002&limit=50&offset=0",                     # value
    f"{ORIGIN}{PAT_PATH}?anyphone=5550100001&limit=50&offset=0&anyphone=",           # blank extra
])
def test_request_comparator_query_and_origin_controls(url: str) -> None:
    assert req(_get(url)) != pat_q()


def test_request_comparator_method_and_body_on_get_controls() -> None:
    url = f"{ORIGIN}{PAT_PATH}?anyphone=5550100001&limit=50&offset=0"
    assert req(httpx.Request("POST", url)) != pat_q()
    assert req(httpx.Request("GET", url, content=b"x=1",
                             headers={"content-type": FORM})) != pat_q()


@pytest.mark.parametrize("body,ctype", [
    (GOOD_FORM + b"&appointmenttypeid=62", FORM),                              # extra field
    (f"patientid={PATIENT}&reasonid={REASON}".encode(), FORM),                 # missing field
    (GOOD_FORM + b"&departmentid=1", FORM),                                     # duplicate field
    (f"patientid=4102&reasonid={REASON}&departmentid=1".encode(), FORM),       # altered value
    (GOOD_FORM, "application/json"),                                           # content type
    (f'{{"patientid":"{PATIENT}","reasonid":"{REASON}","departmentid":"1"}}'.encode(),
     "application/json"),                                                      # JSON body
])
def test_request_comparator_form_controls(body: bytes, ctype: str) -> None:
    assert req(_put(f"{ORIGIN}{PUT_PATH}", body, ctype)) != put_q("1001", "1")


def test_request_comparator_list_controls() -> None:
    good = _get(f"{ORIGIN}{PAT_PATH}?anyphone=5550100001&limit=50&offset=0")
    v = Vendor()
    v.requests = [good, good]                       # an unexpected extra request
    assert v.reqs() != [pat_q()]
    v.requests = []                                 # a missing request
    assert v.reqs() != [pat_q()]
    second = _get(f"{ORIGIN}{PAT_PATH}?anyphone=5550100001&limit=50&offset=50")
    v.requests = [second, good]                     # order is significant
    assert v.reqs() != [pat_q(), pat_q(50)]


def test_request_comparator_codex_b11p_witness() -> None:
    """Codex a51a6760 witness: a wrong origin plus a duplicated anyphone filter on B-11p's two
    pages must not satisfy B-11p's expected list."""
    witness = [_get(f"https://wrong.invalid{PAT_PATH}?anyphone=5550100001&anyphone=5550100001"
                    f"&limit=50&offset={o}") for o in (0, 50)]
    v = Vendor()
    v.requests = witness
    expected = [exp("GET", PAT_PATH, {"anyphone": ANYPHONE, "limit": "50", "offset": "0"}),
                exp("GET", PAT_PATH, {"anyphone": ANYPHONE, "limit": "50", "offset": "50"})]
    assert v.reqs() != expected
    for r, e in zip(v.reqs(), expected, strict=True):   # each defect alone also fails
        assert r != e
    only_dup = [_get(f"{ORIGIN}{PAT_PATH}?anyphone=5550100001&anyphone=5550100001&limit=50"
                     f"&offset={o}") for o in (0, 50)]
    only_host = [_get(f"https://wrong.invalid{PAT_PATH}?anyphone=5550100001&limit=50"
                      f"&offset={o}") for o in (0, 50)]
    for variant in (only_dup, only_host):
        v.requests = variant
        assert v.reqs() != expected


@pytest.mark.parametrize("case", ["bad_patientid", "bad_dob", "duplicate"])
def test_b11t_malformed_candidates_unknown(case: str) -> None:
    rows = {"bad_patientid": [patient_row("4101\n")],
            "bad_dob": [patient_row(PATIENT, dob="1970-01-01")],
            "duplicate": [patient_row(PATIENT), patient_row(PATIENT)]}[case]
    a, v, _s = make(patients_vendor(rows))
    assert isinstance(lookup(a), Unknown)
    assert v.reqs() == [pat_q()]


# ==== B-14: the field inventory (plan 2.7, BC-R5b) ==============================================

U: Final = "synthetic fixture / unverified"
#: plan 2.7 F01-F39: (id, endpoint, source, target, provenance, frozen)
SPEC_FIELDS: Final = [
    ("F01", "p1 open item", "appointmentid", "Slot.slot_ref", U, False),
    ("F02", "p1 open item", "departmentid", "Slot.department_id", U, False),
    ("F03", "p1 open item", "date+starttime", "Slot.start_utc", U, False),
    ("F04", "p1 open item", "duration", "Slot.end_utc", U, False),
    ("F05", "p1 open item", "providerid", "Slot.provider_id", U, False),
    ("F06", "p1 open item", "appointmenttypeid", "Slot.visit_type_ids", U, False),
    ("F07", "p1 envelope", "appointments,totalcount,next", "pagination", "export:p1", True),
    ("F08", "p3 GET detail", "appointmentid", "Appointment.appointment_ref", "export:p3", True),
    ("F09", "p3 GET detail", "patientid", "Appointment.patient_ref", "export:p3", True),
    ("F10", "p3 GET detail", "appointmentstatus", "Appointment.status", "export:p3", True),
    ("F11", "p3 GET detail", "date+starttime", "Appointment.start_utc", "export:p3", True),
    ("F12", "p3 GET detail", "duration", "Appointment.end_utc", "export:p3", True),
    ("F13", "p3 GET detail", "departmentid", "Appointment.department_id", "export:p3", True),
    ("F14", "p3 GET detail", "providerid", "Appointment.provider_id", "export:p3", True),
    ("F15", "p3 GET detail", "appointmenttypeid", "Appointment.visit_type_ids", "export:p3", True),
    ("F16", "p3 GET reply", "envelope", "parse precondition", U, False),
    ("F17", "p5 item", "appointmentid", "Appointment.appointment_ref", U, False),
    ("F18", "p5 item", "patientid", "Appointment.patient_ref", U, False),
    ("F19", "p5 item", "appointmentstatus", "Appointment.status", U, False),
    ("F20", "p5 item", "date+starttime", "Appointment.start_utc", U, False),
    ("F21", "p5 item", "duration", "Appointment.end_utc", U, False),
    ("F22", "p5 item", "departmentid", "Appointment.department_id", U, False),
    ("F23", "p5 item", "providerid", "Appointment.provider_id", U, False),
    ("F24", "p5 item", "appointmenttypeid", "Appointment.visit_type_ids", U, False),
    ("F25", "p5 envelope", "appointments,totalcount,next", "pagination", "export:p5", True),
    ("F26", "p6 patients item", "patientid", "Candidate.patient_ref", U, False),
    ("F27", "p6 patients item", "dob", "Candidate.dob", U, False),
    ("F28", "p6 patients envelope", "patients,totalcount,next", "pagination", "export:p6", True),
    ("F29", "p2 PUT reply", "appointmentid", "BookRaw.appointment_ref", "export:p2", True),
    ("F30", "p2 PUT reply", "envelope", "parse precondition", U, False),
    ("F31", "p11 status values", "f,x,o,2,3,4", "status transform", "export:p11", True),
    ("F32", "binding", "ClinicBinding.practice_id", "practice_id", "binding", True),
    ("F33", "binding", "athena.sites", "location_id,location_display", "binding", True),
    ("F34", "binding", "athena.provider_display", "provider_display", "binding", True),
    ("F35", "binding", "athena.reasons", "PUT reasonid", "binding", True),
    ("F36", "adapter", "slot_ref codec", "Slot.slot_ref format", "design", True),
    ("F37", "adapter", "location rule", "location_id", "design", True),
    ("F38", "adapter", "duration bound 1..480", "end_utc check", "design", True),
    ("F39", "adapter", "correlation_ref None", "Appointment.correlation_ref", "design", True),
]


def test_b14_field_inventory_is_the_literal_specification() -> None:
    got = [(e.entry_id, e.endpoint, e.source, e.target, e.provenance, e.frozen)
           for e in amap.FIELD_MAP]
    assert got == SPEC_FIELDS
    for e in amap.FIELD_MAP:
        kind = e.provenance.split(":", 1)[0] if e.provenance.startswith("export:") \
            else e.provenance
        assert kind in ("export", "binding", "design", U)
        assert (e.provenance == U) is (e.frozen is False)
    unverified = {e.entry_id for e in amap.FIELD_MAP if e.provenance == U}
    assert unverified == {"F01", "F02", "F03", "F04", "F05", "F06", "F16", "F17", "F18", "F19",
                          "F20", "F21", "F22", "F23", "F24", "F26", "F27", "F30"}


def test_b14_limits_and_bound_literals() -> None:
    assert dict(amap.LIMITS) == {"open": (500, 10), "patients": (50, 2),
                                 "patient_appointments": (500, 4)}
    assert amap.MAX_DURATION == 480


# ==== B-15: the reviewed error-mapping table (plan 2.8; evidence export mappings) ===============

#: plan 2.8 / receipt p8-p11: the exact texts pinned for the red freeze
MAPPED: Final = [
    (409, "That appointment time was already booked.", "OCCUPIED", BookRawKind.OCCUPIED),
    (409, "Invalid Booking: No availability for this appointment type and duration", "VALIDATION",
     BookRawKind.VALIDATION),
    (409, "Invalid Booking: This patient cannot book this appointment", "VALIDATION",
     BookRawKind.VALIDATION),
    (409, "Invalid Booking: This appointment type is not approved during your selected time for"
          " this provider.", "VALIDATION", BookRawKind.VALIDATION),
    (409, "Invalid Booking: Rule violation", "VALIDATION", BookRawKind.VALIDATION),
    (400, "Additional fields are required.", "VALIDATION", BookRawKind.VALIDATION),
    (400, "Required data is missing.", "VALIDATION", BookRawKind.VALIDATION),
    (400, "Input is invalid.", "VALIDATION", BookRawKind.VALIDATION),
    (400, "In general, dates must be mm/dd/yyyy.", "VALIDATION", BookRawKind.VALIDATION),
]
UNMAPPED: Final = [
    (409, "That appointment time was already booked or not available for booking."),
    (409, "Multi-user conflict was detected."),
    (409, "A conflict occurred with the current state of the target resource."),
    (400, "The data provided is invalid."),
    (404, "The appointment is not available."),
    (410, "The appointment is not available."),
]


def mapping_evidence() -> list[dict[str, Any]]:
    return [ev.export_mapping(kind, text, status=status) for status, text, kind, _k in MAPPED]


def book_reply(status: int, body: Any) -> Vendor:
    def respond(r: httpx.Request) -> httpx.Response:
        if r.method == "PUT":
            return httpx.Response(status, json=body) if not isinstance(body, str) \
                else httpx.Response(status, text=body)
        return httpx.Response(404, text="no")
    return Vendor(respond)


def book(a: AthenaSchedulingAdapter) -> Any:
    return run(a.book(BIND, "ath1.195900.1.1001", PATIENT, VISIT, "0" * 32))


@pytest.mark.parametrize("status,text,_kind,expected", MAPPED)
def test_b15_mapped_texts(status: int, text: str, _kind: str, expected: BookRawKind) -> None:
    a, v, _s = make(book_reply(status, {"error": text}), mappings=mapping_evidence())
    assert book(a).kind is expected
    assert v.reqs() == [put_q("1001", "1")]


@pytest.mark.parametrize("status,text", UNMAPPED)
def test_b15_unmapped_texts_generic(status: int, text: str) -> None:
    a, v, _s = make(book_reply(status, {"error": text}), mappings=mapping_evidence())
    assert book(a).kind is BookRawKind.GENERIC
    assert v.reqs() == [put_q("1001", "1")]


@pytest.mark.parametrize("text", ["that appointment time was already booked.",
                                  "That appointment time was already booked. ",
                                  " That appointment time was already booked.",
                                  "Invalid Booking:Rule violation"])
def test_b15_near_miss_generic(text: str) -> None:
    a, v, _s = make(book_reply(409, {"error": text}), mappings=mapping_evidence())
    assert book(a).kind is BookRawKind.GENERIC
    assert v.reqs() == [put_q("1001", "1")]


@pytest.mark.parametrize("detail", ["same patient", "different patient", ""])
def test_b15c_detailedmessage_never_changes_the_result(detail: str) -> None:
    body = {"error": "That appointment time was already booked.", "detailedmessage": detail}
    a, v, _s = make(book_reply(409, body), mappings=mapping_evidence())
    assert book(a).kind is BookRawKind.OCCUPIED
    assert v.reqs() == [put_q("1001", "1")]


@pytest.mark.parametrize("status,body", [(500, {"error": "x"}), (503, "gateway"), (409, "<html>")])
def test_b15_5xx_and_non_json_generic(status: int, body: Any) -> None:
    a, v, _s = make(book_reply(status, body), mappings=mapping_evidence())
    assert book(a).kind is BookRawKind.GENERIC
    assert v.reqs() == [put_q("1001", "1")]


# ==== B-19: windows and zones (plan 2.6) ========================================================


def test_b19_window_crossing_local_midnight_requests_both_dates() -> None:
    w = Window(utc(2027, 3, 16, 2, 0), utc(2027, 3, 16, 6, 0))  # NY 22:00-02:00, AZ 19:00-23:00
    a, v, _s = make(open_vendor({"1": [], "21": []}))
    assert open_slots(a, w) == []
    assert v.reqs() == [open_q("1", "71", start="03/15/2027", end="03/16/2027"),
                        open_q("21", "72", start="03/15/2027", end="03/15/2027")]


def test_b19_patient_appointments_union_of_zones_and_showpast() -> None:
    w = Window(utc(2027, 3, 16, 2, 0), utc(2027, 3, 16, 6, 0))
    a, v, _s = make(pa_vendor([]))
    assert recover(a, w) == []
    assert v.reqs() == [pa_q(start="03/15/2027", end="03/16/2027")]


def test_b19_recovery_window_before_today_still_queried_with_showpast() -> None:
    w = Window(utc(2026, 1, 5, 14, 0), utc(2026, 1, 5, 15, 0))
    a, v, _s = make(pa_vendor([appt_row(date="01/05/2026", starttime="09:00",
                                        duration=60)]))
    (rec,) = recover(a, w)
    assert (rec.start_utc, rec.end_utc) == (utc(2026, 1, 5, 14, 0), utc(2026, 1, 5, 15, 0))
    assert v.reqs() == [pa_q(start="01/05/2026", end="01/05/2026")]


def test_b19_az_row_converted_in_its_own_zone() -> None:
    a, v, _s = make(pa_vendor([appt_row(departmentid="21", providerid="72", starttime="08:00")]))
    (rec,) = recover(a)
    assert v.reqs() == [pa_q()]
    assert (rec.start_utc, rec.location_id, rec.location_display) == (
        utc(2027, 3, 15, 15, 0), "L-21", "Synthetic Clinic A, Desert Annex")


# ==== pure helpers (plan 2.7 common transforms) =================================================


@pytest.mark.parametrize("value,expected", [
    ("1", "1"), ("9999999999", "9999999999"), (42, "42"), ("0", None), ("01", None), ("1\n", None),
    (" 1", None), ("١", None), (True, None), (0, None), (10_000_000_000, None), ("", None),
    (1.0, None), (None, None)])
def test_parse_id_literal_table(value: object, expected: str | None) -> None:
    assert amap.parse_id(value) == expected


def test_slot_ref_codec_round_trip_and_refusals() -> None:
    assert amap.encode_slot_ref(PRACTICE, "1", "1001") == "ath1.195900.1.1001"
    assert amap.decode_slot_ref("ath1.195900.1.1001") == (PRACTICE, "1", "1001")
    for bad in ("ath1.195900.1.1001\n", "ath2.195900.1.1001", "ath1.195900.01.1001",
                "ath1.195900.1", "1001", "", None, "ath1.195900.1.1001.5"):
        assert amap.decode_slot_ref(bad) is None


def test_url_helpers_are_scope_literals() -> None:
    """Guard for this file's own vendor: `next_url` keeps path and every other parameter."""
    req = httpx.Request("GET", f"{HOST}/v1/{PRACTICE}/patients?anyphone=1&limit=50&offset=0")
    parts = urlsplit(next_url(req, 50))
    assert parts.path == f"/v1/{PRACTICE}/patients"
    assert dict(parse_qsl(parts.query)) == {"anyphone": "1", "limit": "50", "offset": "50"}
