"""P1b CP-B / CP-C: the athenahealth `SchedulingAdapter` over an injected httpx client.
SYNTHETIC / FIXTURES ONLY: no credentials, no default network client.

Governing: `claude_p1b-cpbc-plan-v1r4-2026-12-30.md` (Codex ALIGN 88f2a3fb):
- 2.2 `AthenaBinding` (reasons, providers, sites, provider displays);
- 2.3 construction only through `from_evidence` (CP-A `load_evidence` for the binding's practice;
  refusal propagates), zone observations, the private construction token, capability masking
  (CAP-1/2/3 and hold always False; only `conflict_signal` from evidence) and the method guard
  (the complete `ClinicBinding` by value, normalised);
- 2.4-2.6a the operation map, phone-only lookup, pagination and reconciliation contract: the
  adapter builds every request itself; a vendor `next` is only a validated presence signal; no
  redirect is followed; any page-contract failure makes the whole read Unknown;
- 2.8 / 2.8a the book data flow and what the slot-reference codec does (and does not) guarantee.

Nothing is logged: rows carry patient data; exclusions are reported as counts through the sink.
The `httpx` request log would carry the lookup query (the caller's phone number in `anyphone`),
so a filter on the `httpx` logger strips the query from every URL in its records (B-10c).
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Final, Protocol
from urllib.parse import parse_qsl

import httpx

from haloflow.m05 import vbc_athena_map as amap
from haloflow.m05.vb_contract import (
    Appointment,
    BookRaw,
    BookRawKind,
    Candidate,
    Capabilities,
    ClinicBinding,
    HoldRaw,
    NotFound,
    PatientCriteria,
    Slot,
    SlotState,
    SlotStateKind,
    Unknown,
    VisitBinding,
    Window,
)
from haloflow.m05.vbc_evidence import (
    CapabilityEvidence,
    TrustedRun,
    classify_book_error,
    load_evidence,
)

_PHONE: Final = re.compile(r"\+1([0-9]{10})", re.ASCII)
_TOKEN: Final = object()
_Row = dict[str, object]
_GuardKey = tuple[str, str, frozenset[tuple[str, str]], frozenset[tuple[str, str]]]
_REQUIRED: Final = ("appointmentid", "departmentid", "date", "starttime", "duration",
                    "providerid", "appointmenttypeid")


class _RedactQuery(logging.Filter):
    """Strips the query string from URLs in `httpx` log records (it may hold a phone number)."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple):
            record.args = tuple(a.copy_with(query=None) if isinstance(a, httpx.URL) else a
                                for a in args)
        return True


def _install_redaction() -> None:
    target = logging.getLogger("httpx")
    if not any(isinstance(f, _RedactQuery) for f in target.filters):
        target.addFilter(_RedactQuery())


_install_redaction()


class ConstructionRefused(Exception):
    """Construction refused by a plan 2.3 check: PRACTICE, BINDING or ZONE."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ExclusionSink(Protocol):
    """Non-PHI exclusion counts (plan 2.6 item 6): reason codes and counts only."""

    def excluded(self, read: str, reason: str, count: int) -> None: ...


class NullSink:
    def excluded(self, read: str, reason: str, count: int) -> None:
        return None


@dataclass(frozen=True)
class AthenaBinding:
    """Plan 2.2: adapter-side configuration (VB1 stays EMR-neutral)."""

    clinic_id: str
    practice_id: str
    #: vendor_visit_type_id (athena appointmenttypeid) -> athena reasonid (request only)
    reasons: Mapping[str, str]
    #: (department_id, vendor_visit_type_id) -> provider ids searched for availability
    providers: Mapping[tuple[str, str], tuple[str, ...]]
    #: department_id -> (location_id, location_display)
    sites: Mapping[str, tuple[str, str]]
    #: provider id -> display text
    provider_display: Mapping[str, str]


def _key(b: ClinicBinding) -> _GuardKey:
    """The method guard's normalised value of a binding (order is not significant)."""
    return (b.clinic_id, b.practice_id,
            frozenset((d.department_id, d.time_zone) for d in b.departments),
            frozenset((v.visit_type_id, v.vendor_visit_type_id) for v in b.visit_types))


def _strict(value: object) -> bool:
    return isinstance(value, str) and amap.parse_id(value) == value


def _text(value: object) -> bool:
    return isinstance(value, str) and value.strip() != ""


def _binding_ok(clinic: ClinicBinding, athena: AthenaBinding) -> bool:
    """Plan 2.2 table: every bound visit, department pair, site and provider display covered."""
    if not _strict(athena.practice_id):
        return False
    for v in clinic.visit_types:
        if not _strict(athena.reasons.get(v.vendor_visit_type_id)):
            return False
    for d in clinic.departments:
        site = athena.sites.get(d.department_id)
        if site is None or len(site) != 2 or not _text(site[0]) or not _text(site[1]):
            return False
        for v in clinic.visit_types:
            providers = athena.providers.get((d.department_id, v.vendor_visit_type_id))
            if providers is None:
                return False
            for p in providers:
                if not _strict(p) or not _text(athena.provider_display.get(p)):
                    return False
    return all(_text(text) for text in athena.provider_display.values())


def _zones_ok(clinic: ClinicBinding, zones: Mapping[str, str]) -> bool:
    for d in clinic.departments:
        observed = zones.get(d.department_id)
        if observed is None or amap.zone(observed) is None or observed != d.time_zone:
            return False
    return True


def _json(response: httpx.Response) -> object:
    try:
        return json.loads(response.content)
    except ValueError:
        return _INVALID


_INVALID: Final = object()


def _in_window(start: datetime, end: datetime, window: Window) -> bool:
    """Plan 2.6: a row is kept only if it lies wholly inside the window."""
    return window.start_utc <= start and end <= window.end_utc


class AthenaSchedulingAdapter:
    """The VB1 `SchedulingAdapter` for athenahealth (plan 2.3-2.8). Build with `from_evidence`."""

    def __init__(self, *, _token: object, client: httpx.AsyncClient, clinic: ClinicBinding,
                 athena: AthenaBinding, evidence: CapabilityEvidence,
                 sink: ExclusionSink) -> None:
        if _token is not _TOKEN:
            raise TypeError("AthenaSchedulingAdapter is built only by from_evidence")
        self._client = client
        self._clinic = clinic
        self._key = _key(clinic)
        self._athena = athena
        self._evidence = evidence
        self._sink = sink

    @classmethod
    def from_evidence(cls, *, client: httpx.AsyncClient, clinic: ClinicBinding,
                      athena: AthenaBinding, evidence_bytes: bytes | None, record_bytes: bytes,
                      trusted: TrustedRun, export_index: Mapping[str, str],
                      department_zones: Mapping[str, str],
                      sink: ExclusionSink | None = None) -> AthenaSchedulingAdapter:
        evidence = load_evidence(evidence_bytes, record_bytes, trusted=trusted,
                                 practice_id=clinic.practice_id, export_index=export_index)
        if not (evidence.practice_id == clinic.practice_id == athena.practice_id
                and athena.clinic_id == clinic.clinic_id):
            raise ConstructionRefused("PRACTICE")
        if not _binding_ok(clinic, athena):
            raise ConstructionRefused("BINDING")
        if not _zones_ok(clinic, department_zones):
            raise ConstructionRefused("ZONE")
        return cls(_token=_TOKEN, client=client, clinic=clinic, athena=athena,
                   evidence=evidence, sink=sink if sink is not None else NullSink())

    def capabilities(self) -> Capabilities:
        return Capabilities(slot_ref_becomes_appointment_ref=False, can_send_correlation=False,
                            can_read_correlation=False,
                            conflict_signal=self._evidence.capabilities().conflict_signal,
                            supports_hold=False)

    # --- shared plumbing --------------------------------------------------------------------

    def _guard(self, b: ClinicBinding) -> bool:
        return _key(b) == self._key

    def _emit(self, read: str, counts: Counter[str]) -> None:
        for reason, count in sorted(counts.items()):
            if count:
                self._sink.excluded(read, reason, count)

    async def _get(self, path: str, params: Mapping[str, str] | None = None
                   ) -> httpx.Response | None:
        try:
            response = await self._client.get(path, params=dict(params or {}),
                                              follow_redirects=False)
        except httpx.HTTPError:
            return None
        return response if response.status_code == 200 else None

    def _next_ok(self, nxt: str, path: str, params: Mapping[str, str]) -> bool:
        """The vendor `next` must name exactly the request the adapter builds itself."""
        try:
            got = httpx.URL(nxt)
        except (httpx.InvalidURL, TypeError, ValueError):
            return False
        want = self._client.build_request("GET", path, params=dict(params)).url
        pairs = parse_qsl(got.query.decode("ascii", "replace"), keep_blank_values=True)
        return (got.scheme == want.scheme and got.host == want.host and got.port == want.port
                and got.path == want.path and len(pairs) == len(dict(pairs))
                and dict(pairs) == dict(params))

    async def _paged(self, read: str, path: str, params: Mapping[str, str], key: str,
                     id_key: str) -> list[_Row] | None:
        """Plan 2.6/2.6a: every page built here; None (Unknown) on any contract failure."""
        limit, cap = amap.LIMITS[read]
        offset, total = 0, -1
        out: list[_Row] = []
        seen: set[str] = set()
        for _page in range(cap):
            query = {**params, "limit": str(limit), "offset": str(offset)}
            response = await self._get(path, query)
            if response is None:
                return None
            body = _json(response)
            if not isinstance(body, dict):
                return None
            rows, count = body.get(key), body.get("totalcount")
            has_next = "next" in body
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                return None
            if len(rows) > limit:  # BC-GREEN-1: every page, terminal or not, holds <= limit
                return None
            if isinstance(count, bool) or not isinstance(count, int) or count < 0:
                return None
            if has_next and not isinstance(body["next"], str):
                return None
            if total < 0:
                if count > limit * cap:
                    return None
                total = count
            elif count != total:
                return None
            reached = offset + len(rows)
            if reached > total:
                return None
            for row in rows:
                rid = amap.parse_id(row.get(id_key))
                if rid is not None:
                    if rid in seen:
                        return None
                    seen.add(rid)
            out.extend(rows)
            if reached == total:
                return None if has_next else out
            if len(rows) != limit or not has_next:
                return None
            if not self._next_ok(str(body["next"]), path,
                                 {**params, "limit": str(limit), "offset": str(reached)}):
                return None
            offset = reached
        return None

    def _structural(self, row: _Row, b: ClinicBinding) -> Appointment | None:
        """Structural interpretation of a p3/p5 row (identity, bound department, representable
        interval), or None. Provider membership / display is NOT checked here (BC-GREEN-2): the
        returned record carries an empty provider display until `_member` accepts it."""
        did = amap.parse_id(row.get("departmentid"))
        dept = b.department(did) if did is not None else None
        site = self._athena.sites.get(did) if did is not None else None
        aid = amap.parse_id(row.get("appointmentid"))
        patient = amap.parse_id(row.get("patientid"))
        status = amap.map_status(row.get("appointmentstatus"))
        pid = amap.parse_id(row.get("providerid"))
        tid = amap.parse_id(row.get("appointmenttypeid"))
        minutes = amap.parse_duration(row.get("duration"))
        if (dept is None or site is None or aid is None or patient is None or status is None
                or pid is None or tid is None or minutes is None):
            return None
        start = amap.local_to_utc(row.get("date"), row.get("starttime"), dept.time_zone)
        end = amap.end_utc(start, minutes) if start is not None else None
        if start is None or end is None:
            return None
        return Appointment(aid, b.practice_id, patient, status, start, end, dept.department_id,
                           pid, site[0], (tid,), "", site[1], None)

    def _member(self, appt: Appointment, b: ClinicBinding) -> Appointment | None:
        """Provider membership and display for a structurally valid record (plan 2.6, frozen
        C-07b rule), or None."""
        display = self._athena.provider_display.get(appt.provider_id)
        if display is None or not self._bound_provider(b, appt.department_id, appt.provider_id):
            return None
        return replace(appt, provider_display=display)

    def _appointment(self, row: _Row, b: ClinicBinding) -> Appointment | None:
        """A fully interpretable p3 row including provider membership (GET, read_slot), or None."""
        appt = self._structural(row, b)
        return self._member(appt, b) if appt is not None else None

    def _bound_provider(self, b: ClinicBinding, did: str, pid: str) -> bool:
        """Plan 2.6 (frozen C-07b rule): the provider is listed for the row's department under a
        vendor type the clinic binding maps; a display entry alone does not bind it."""
        return any(pid in self._athena.providers.get((did, v.vendor_visit_type_id), ())
                   for v in b.visit_types)

    def _bound_department(self, b: ClinicBinding, did: str) -> bool:
        return b.department(did) is not None and did in self._athena.sites

    # --- protocol methods -------------------------------------------------------------------

    async def search_patients(self, b: ClinicBinding,
                              criteria: PatientCriteria) -> list[Candidate] | Unknown:
        if not self._guard(b):
            return Unknown("binding")
        phone = criteria.phone
        m = _PHONE.fullmatch(phone) if isinstance(phone, str) else None
        if m is None or criteria.name is not None or criteria.dob is not None:
            return Unknown("criteria")
        rows = await self._paged("patients", f"/v1/{b.practice_id}/patients",
                                 {"anyphone": m.group(1)}, "patients", "patientid")
        if rows is None:
            return Unknown("read")
        out: list[Candidate] = []
        for row in rows:
            pid = amap.parse_id(row.get("patientid"))
            if pid is None:
                return Unknown("read")
            dob: str | None = None
            if "dob" in row:
                dob = amap.parse_date(row.get("dob"))
                if dob is None:
                    return Unknown("read")
            out.append(Candidate(pid, verified=False, dob=dob))
        return out

    async def search_open_slots(self, b: ClinicBinding, visit: VisitBinding,
                                window: Window) -> list[Slot] | Unknown:
        if not self._guard(b) or b.visit(visit.visit_type_id) != visit:
            return Unknown("binding")
        vendor_vt = visit.vendor_visit_type_id
        reason = self._athena.reasons.get(vendor_vt)
        if reason is None:
            return Unknown("binding")
        counts: Counter[str] = Counter()
        out: list[Slot] = []
        path = f"/v1/{b.practice_id}/appointments/open"
        for dept in b.departments:
            did = dept.department_id
            providers = self._athena.providers.get((did, vendor_vt), ())
            if not providers:
                continue
            params = {"departmentid": did, "reasonid": reason, "providerid": ",".join(providers),
                      "startdate": amap.local_date(window.start_utc, dept.time_zone),
                      "enddate": amap.local_date(window.end_utc, dept.time_zone)}
            rows = await self._paged("open", path, params, "appointments", "appointmentid")
            if rows is None:
                return Unknown("read")
            for row in rows:
                slot = self._slot(row, b, dept.department_id, dept.time_zone, providers)
                if isinstance(slot, str):
                    counts[slot] += 1
                elif not _in_window(slot.start_utc, slot.end_utc, window):
                    counts["out_of_window"] += 1
                else:
                    out.append(slot)
        self._emit("open", counts)
        return out

    def _slot(self, row: _Row, b: ClinicBinding, did: str, zone_name: str,
              providers: tuple[str, ...]) -> Slot | str:
        if any(k not in row for k in _REQUIRED):
            return "row_invalid"
        aid = amap.parse_id(row["appointmentid"])
        row_dept = amap.parse_id(row["departmentid"])
        pid = amap.parse_id(row["providerid"])
        tid = amap.parse_id(row["appointmenttypeid"])
        minutes = amap.parse_duration(row["duration"])
        start = amap.local_to_utc(row["date"], row["starttime"], zone_name)
        end = amap.end_utc(start, minutes) if start is not None and minutes is not None else None
        if (aid is None or row_dept is None or pid is None or tid is None or minutes is None
                or start is None or end is None or row_dept != did):
            return "row_invalid"
        if pid not in providers:
            return "provider_unbound"
        return Slot(amap.encode_slot_ref(b.practice_id, did, aid), b.practice_id, start, end,
                    did, pid, self._athena.sites[did][0], (tid,))

    async def _one_row(self, b: ClinicBinding, appointment_id: str) -> _Row | None:
        response = await self._get(f"/v1/{b.practice_id}/appointments/{appointment_id}")
        if response is None:
            return None
        body = _json(response)
        if not isinstance(body, list) or len(body) != 1 or not isinstance(body[0], dict):
            return None
        row: _Row = body[0]
        return row if amap.parse_id(row.get("appointmentid")) == appointment_id else None

    async def read_slot(self, b: ClinicBinding, slot_ref: str) -> SlotState:
        unknown = SlotState(SlotStateKind.UNKNOWN)
        parts = amap.decode_slot_ref(slot_ref)
        if not self._guard(b) or parts is None:
            return unknown
        practice, did, aid = parts
        if practice != b.practice_id or not self._bound_department(b, did):
            return unknown
        row = await self._one_row(b, aid)
        if row is None:
            return unknown
        if row.get("appointmentstatus") == "o":
            return SlotState(SlotStateKind.OPEN)
        appt = self._appointment(row, b)
        if appt is not None and appt.status == "active" and appt.department_id == did:
            return SlotState(SlotStateKind.OCCUPIED, appt)
        return unknown

    async def book(self, b: ClinicBinding, slot_ref: str, patient_ref: str, visit: VisitBinding,
                   op_ref: str) -> BookRaw:
        refused = BookRaw(BookRawKind.VALIDATION)
        parts = amap.decode_slot_ref(slot_ref)
        if not self._guard(b) or parts is None:
            return refused
        practice, did, aid = parts
        reason = self._athena.reasons.get(visit.vendor_visit_type_id)
        if (practice != b.practice_id or practice != self._athena.practice_id
                or not self._bound_department(b, did) or not _strict(patient_ref)
                or reason is None or b.visit(visit.visit_type_id) != visit):
            return refused
        form = {"patientid": patient_ref, "reasonid": reason, "departmentid": did}
        try:
            response = await self._client.put(f"/v1/{practice}/appointments/{aid}", data=form,
                                              follow_redirects=False)
        except httpx.HTTPError:
            return BookRaw(BookRawKind.TIMEOUT)  # sent or maybe sent: never retried
        if response.status_code != 200:
            return BookRaw(classify_book_error(response.status_code, response.content,
                                               self._evidence))
        body = _json(response)
        if isinstance(body, list) and len(body) == 1 and isinstance(body[0], dict):
            ref = amap.parse_id(body[0].get("appointmentid"))
            if ref is not None:
                return BookRaw(BookRawKind.SUCCESS, ref)
        return BookRaw(BookRawKind.GENERIC)

    async def get_appointment(self, b: ClinicBinding,
                              appointment_ref: str) -> Appointment | NotFound | Unknown:
        if not self._guard(b) or not _strict(appointment_ref):
            return Unknown("binding")
        row = await self._one_row(b, appointment_ref)
        appt = self._appointment(row, b) if row is not None else None
        return appt if appt is not None else Unknown("read")

    async def list_patient_appointments(self, b: ClinicBinding, patient_ref: str,
                                        window: Window) -> list[Appointment] | Unknown:
        if not self._guard(b) or not _strict(patient_ref):
            return Unknown("binding")
        zones = [d.time_zone for d in b.departments]
        starts = [_local(window.start_utc, z) for z in zones]
        ends = [_local(window.end_utc, z) for z in zones]
        params = {"showpast": "true", "showcancelled": "true",
                  "startdate": min(starts).strftime("%m/%d/%Y"),
                  "enddate": max(ends).strftime("%m/%d/%Y")}
        rows = await self._paged("patient_appointments",
                                 f"/v1/{b.practice_id}/patients/{patient_ref}/appointments",
                                 params, "appointments", "appointmentid")
        if rows is None:
            return Unknown("read")
        counts: Counter[str] = Counter()
        out: list[Appointment] = []
        for row in rows:
            if amap.parse_id(row.get("patientid")) != patient_ref:
                return Unknown("read")
            did = amap.parse_id(row.get("departmentid"))
            if did is None:
                return Unknown("read")
            if not self._bound_department(b, did):
                counts["dept_unbound"] += 1
                continue
            parsed = self._structural(row, b)
            if parsed is None:
                return Unknown("read")
            # BC-GREEN-2: the window exclusion comes before provider membership
            if not _in_window(parsed.start_utc, parsed.end_utc, window):
                counts["out_of_window"] += 1
                continue
            appt = self._member(parsed, b)
            if appt is None:
                return Unknown("read")
            out.append(appt)
        self._emit("patient_appointments", counts)
        return out

    async def hold(self, b: ClinicBinding, slot_ref: str) -> HoldRaw:
        return HoldRaw(False)

    async def release(self, b: ClinicBinding, slot_ref: str) -> HoldRaw:
        return HoldRaw(False)


def _local(instant: datetime, zone_name: str) -> date:
    z = amap.zone(zone_name)
    assert z is not None, zone_name
    return instant.astimezone(z).date()


__all__ = ["AthenaBinding", "AthenaSchedulingAdapter", "ConstructionRefused", "ExclusionSink",
           "NullSink"]
