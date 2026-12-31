"""P1b CP-B/C supplemental red (answers Codex REVISE 72b3ccac, green v1r0 review).

Additive: the three frozen red v1r1 modules (Codex 370507ed) are unchanged; this module reuses
their harness (`test_vbc_athena_read`, same directory, prepend import mode) and the same lossless
request representation (`rd.req`/`rd.exp`). Governing: plan v1r4 sections 2.6, 2.6a and 2.7.

- BC-GREEN-1 (plan 2.6 item 3, R-B4/RQ-10): every page holds at most its endpoint limit; an
  oversized page, terminal or not, first or later, makes the whole read Unknown.
- BC-GREEN-2 (plan 2.6 row table and window rule): a reconciliation row is first interpreted
  structurally (identity, department, interval); a row wholly or partly outside the window is
  excluded and counted; provider membership / display is then required only of retained rows. An
  in-window unbound provider still makes the whole read Unknown.
- BC-GREEN-3 (plan 2.6/2.7, R-B2/R-B3): an unrepresentable UTC start or end instant is an
  uninterpretable row: availability excludes and counts it (valid rows kept); GET and
  reconciliation return Unknown. Never an exception.

Coverage note: the frozen red v1r1 rows did not assert terminal-page size, representable
datetimes or the provider/window interaction; these rows add them.
SYNTHETIC ONLY: every id, phone, name and display string is invented.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, Final
from zoneinfo import ZoneInfo

import httpx
import pytest
import test_vbc_athena_read as rd  # the CP-B harness (same directory, prepend import mode)

from haloflow.m05 import vbc_athena_map as amap
from haloflow.m05.vb_contract import Unknown, Window

PRACTICE: Final = rd.PRACTICE
APPT_2001: Final = rd.APPT_2001
APPT_2002: Final = replace(APPT_2001, appointment_ref="2002",
                           start_utc=rd.utc(2027, 3, 15, 15, 0),
                           end_utc=rd.utc(2027, 3, 15, 15, 30))


def page(key: str, rows: list[dict[str, Any]], total: int, nxt: int | None = None) -> Any:
    """One scripted page; `nxt` is the honest next offset (validated by the adapter)."""
    def respond(request: httpx.Request) -> httpx.Response:
        body: dict[str, Any] = {key: rows, "totalcount": total}
        if nxt is not None:
            body["next"] = rd.next_url(request, nxt)
        return httpx.Response(200, json=body)
    return respond


def in_window_appts(n: int, start: int = 6000) -> list[dict[str, Any]]:
    return [rd.appt_row(appointmentid=str(start + i)) for i in range(n)]


def in_window_open(n: int, start: int = 3000) -> list[dict[str, Any]]:
    return [rd.open_row(appointmentid=str(start + i)) for i in range(n)]


# ==== BC-GREEN-1: oversized pages ================================================================


def test_g1_patients_oversized_terminal_first_page_unknown() -> None:
    rows = [rd.patient_row(str(7000 + i)) for i in range(51)]
    v = rd.scripted([page("patients", rows, 51)])            # limit 50, no next
    a, _v, _s = rd.make(v)
    assert isinstance(rd.lookup(a), Unknown)
    assert v.reqs() == [rd.pat_q()]


def test_g1_patients_full_terminal_page_control() -> None:
    rows = [rd.patient_row(str(7000 + i)) for i in range(50)]
    v = rd.scripted([page("patients", rows, 50)])
    a, _v, _s = rd.make(v)
    assert [c.patient_ref for c in rd.lookup(a)] == [str(7000 + i) for i in range(50)]
    assert v.reqs() == [rd.pat_q()]


def test_g1_patient_appointments_oversized_terminal_first_page_unknown() -> None:
    v = rd.scripted([page("appointments", in_window_appts(501), 501)])   # limit 500
    a, _v, _s = rd.make(v)
    assert isinstance(rd.recover(a), Unknown)
    assert v.reqs() == [rd.pa_q()]


def test_g1_patient_appointments_oversized_terminal_later_page_unknown() -> None:
    v = rd.scripted([page("appointments", rd.full(500), 1001, nxt=500),
                     page("appointments", rd.full(501, 500), 1001)])
    a, _v, _s = rd.make(v)
    assert isinstance(rd.recover(a), Unknown)
    assert v.reqs() == [rd.pa_q(), rd.pa_q(500)]


def test_g1_patient_appointments_full_pages_control() -> None:
    v = rd.scripted([page("appointments", rd.full(500), 1000, nxt=500),
                     page("appointments", rd.full(500, 500), 1000)])
    a, _v, s = rd.make(v)
    assert rd.recover(a) == []
    assert s.total("out_of_window") == 1000
    assert v.reqs() == [rd.pa_q(), rd.pa_q(500)]


def test_g1_availability_oversized_terminal_first_page_unknown_stops() -> None:
    # the trailing empty page answers a (defective) second-department request, so a defect fails
    # at the assertion below rather than in the fixture
    v = rd.scripted([page("appointments", in_window_open(501), 501),
                     page("appointments", [], 0)])
    a, _v, _s = rd.make(v)
    assert isinstance(rd.open_slots(a), Unknown)
    assert v.reqs() == [rd.open_q("1", "71")]       # stops at the first Unknown department


def test_g1_availability_oversized_terminal_later_page_unknown() -> None:
    v = rd.scripted([page("appointments", in_window_open(500), 1001, nxt=500),
                     page("appointments", in_window_open(501, 3500), 1001),
                     page("appointments", [], 0)])
    a, _v, _s = rd.make(v)
    assert isinstance(rd.open_slots(a), Unknown)
    assert v.reqs() == [rd.open_q("1", "71"), rd.open_q("1", "71", offset=500)]


def test_g1_availability_full_terminal_page_control() -> None:
    v = rd.scripted([page("appointments", in_window_open(500), 500),
                     page("appointments", rd.GOOD_DEPT_21, 1)])
    a, _v, _s = rd.make(v)
    out = rd.open_slots(a)
    assert len(out) == 501 and out[-1] == rd.SLOT_1101
    assert out[0].slot_ref == "ath1.195900.1.3000"
    assert v.reqs() == rd.OPEN_BOTH


# ==== BC-GREEN-2: window exclusion before provider membership (reconciliation) ===================

#: second-row interval -> (row overrides, in the window?)
WHERE: Final[dict[str, dict[str, Any]]] = {
    "in_window": {"starttime": "11:00"},                          # 15:00Z-15:30Z
    "outside": {"date": "03/20/2027"},                            # another day
    "crossing_end": {"starttime": "17:30", "duration": 480},      # 21:30Z-05:30Z, W ends 22:00Z
}
#: provider -> bound for department 1 under TYPE?
PROVIDERS: Final = {"bound_71": "71", "displayed_unlisted_73": "73",
                    "undisplayed_unlisted_79": "79"}


@pytest.mark.parametrize("shape", ["alone", "beside_valid"])
@pytest.mark.parametrize("prov", list(PROVIDERS))
@pytest.mark.parametrize("where", list(WHERE))
def test_g2_reconciliation_window_then_membership(where: str, prov: str, shape: str) -> None:
    second = rd.appt_row(appointmentid="2002", providerid=PROVIDERS[prov], **WHERE[where])
    rows = [second] if shape == "alone" else [rd.appt_row(), second]
    a, v, s = rd.make(rd.pa_vendor(rows))
    out = rd.recover(a)
    assert v.reqs() == [rd.pa_q()]
    valid = [] if shape == "alone" else [APPT_2001]
    if where == "in_window":
        if prov == "bound_71":
            assert out == [*valid, APPT_2002]
        else:
            assert isinstance(out, Unknown)      # in-window unbound provider: whole read Unknown
        assert s.total("out_of_window") == 0
    else:
        assert out == valid                      # excluded and counted, whatever the provider
        assert s.total("out_of_window") == 1


def test_g2_get_unbound_provider_still_unknown() -> None:
    v = rd.json_vendor([rd.appt_row(providerid="73", date="03/20/2027")])
    a, _v, _s = rd.make(v)
    assert isinstance(rd.run(a.get_appointment(rd.BIND, "2001")), Unknown)
    assert v.reqs() == [rd.get_q("2001")]


# ==== BC-GREEN-3: unrepresentable instants are uninterpretable rows ==============================


@pytest.mark.parametrize("date,time,zone", [
    ("12/31/9999", "23:30", rd.NY),      # UTC start past datetime.max
    ("12/31/9999", "17:30", rd.AZ),      # 00:30Z on year 10000
    ("01/01/0001", "00:00", "Asia/Tokyo"),   # UTC start before datetime.min
])
def test_g3_map_unrepresentable_utc_is_none(date: str, time: str, zone: str) -> None:
    assert amap.local_to_utc(date, time, zone) is None


def test_g3_map_extreme_but_representable_control() -> None:
    assert amap.local_to_utc("12/31/9999", "18:30", rd.NY) == datetime(9999, 12, 31, 23, 30,
                                                                     tzinfo=UTC)
    # year 1 in Asia/Tokyo is local mean time (+09:18:59); computed independently via zoneinfo
    tokyo = datetime(1, 1, 2, 0, 0, tzinfo=ZoneInfo("Asia/Tokyo")).astimezone(UTC)
    assert amap.local_to_utc("01/02/0001", "00:00", "Asia/Tokyo") == tokyo


#: bad interval -> row overrides (department 1, New York)
BAD: Final[dict[str, dict[str, Any]]] = {
    "start_overflow": {"date": "12/31/9999", "starttime": "23:30"},
    "end_overflow": {"date": "12/31/9999", "starttime": "18:30", "duration": 60},
}


@pytest.mark.parametrize("bad", list(BAD))
def test_g3_availability_excludes_and_keeps_valid_rows(bad: str) -> None:
    rows = [rd.open_row(), rd.open_row(appointmentid="1002", **BAD[bad])]
    a, v, s = rd.make(rd.open_vendor({"1": rows, "21": rd.GOOD_DEPT_21}))
    assert rd.open_slots(a) == [rd.SLOT_1001, rd.SLOT_1101]
    assert s.total("row_invalid") == 1
    assert v.reqs() == rd.OPEN_BOTH


@pytest.mark.parametrize("bad", list(BAD))
def test_g3_get_appointment_unknown(bad: str) -> None:
    v = rd.json_vendor([rd.appt_row(**BAD[bad])])
    a, _v, _s = rd.make(v)
    assert isinstance(rd.run(a.get_appointment(rd.BIND, "2001")), Unknown)
    assert v.reqs() == [rd.get_q("2001")]


@pytest.mark.parametrize("shape", ["alone", "beside_valid"])
@pytest.mark.parametrize("bad", list(BAD))
def test_g3_reconciliation_unknown(bad: str, shape: str) -> None:
    second = rd.appt_row(appointmentid="2002", **BAD[bad])
    rows = [second] if shape == "alone" else [rd.appt_row(), second]
    a, v, _s = rd.make(rd.pa_vendor(rows))
    assert isinstance(rd.recover(a), Unknown)
    assert v.reqs() == [rd.pa_q()]


def test_g3_end_inside_range_control() -> None:
    w = Window(rd.utc(9999, 12, 31, 0, 0), rd.utc(9999, 12, 31, 23, 59))
    row = rd.open_row(date="12/31/9999", starttime="18:00", duration=30)   # 23:00Z-23:30Z
    a, _v, _s = rd.make(rd.open_vendor({"1": [row], "21": []}))
    (slot,) = rd.open_slots(a, w)
    assert slot.end_utc == rd.utc(9999, 12, 31, 23, 30)
