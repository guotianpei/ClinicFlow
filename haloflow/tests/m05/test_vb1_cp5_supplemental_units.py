"""SUPPLEMENTAL CP5 unit evidence (NOT a frozen VB1 test). SYNTHETIC ONLY.

Written and frozen BEFORE the CP5 product change (Codex freeze REVISE 29226354, F1 and F2). No
database. Governing: design claude_vb1-cp5-design-v1r1-2026-12-09 sections 5-7 and 10, the v1r2
amendment, and the freeze packet's stated helper contract (section 2 below).

1. F1 staff text: `vb_text.staff_item_text` (existing signature, CP0 skeleton at 8b1bc41) returns
   the v1r5 5.5 synthetic sentence for each write_unconfirmed_* cause with may_land_late=True,
   with and without an appointment_ref; the ref never enters the sentence. This approves no live
   staff wording.
2. F2 R10 record predicate, the CP5 helper contract stated before its implementation:

       haloflow.m05.vb_booking.R10Match            Enum: MATCH, MISMATCH, UNBOUND
       haloflow.m05.vb_booking.r10_match(record: Appointment, *, binding: ClinicBinding,
                                         canonical: tuple[str, ...],
                                         appointment_ref: str | None) -> R10Match

   `canonical` is the 13-element canonical tuple stored at B1 (v1r5 3.2): [5] patient_ref,
   [6] internal visit_type_id, [7] provider_id, [8] department_id, [9] location_id,
   [11] start_utc, [12] end_utc (RFC 3339 Z). Result:
   - UNBOUND when `binding.visit(canonical[6])` is None (the internal visit type has no vendor
     mapping), whatever the other fields hold: fail closed;
   - otherwise MATCH only when every clause holds: status active; record.practice_id ==
     binding.practice_id; patient_ref == [5]; department_id == [8] and
     binding.department(department_id) is not None; provider_id == [7]; location_id == [9];
     binding.visit([6]).vendor_visit_type_id in record.visit_type_ids; start_utc and end_utc
     equal [11] and [12] as instants; and, when `appointment_ref` is not None,
     record.appointment_ref == appointment_ref (the R10 wrong-returned-ref clause, Q9);
   - otherwise MISMATCH.
   Uses: R10 read-back passes the stored ref and finalizes F-ok only on MATCH (MISMATCH and
   UNBOUND give F-unres write_unconfirmed_readback). The attribution list filter passes
   appointment_ref=None: MATCH records count, MISMATCH records are filtered out, and any UNBOUND
   makes the list input LU (never L0).
   The import is function-local so the file collects at 8b1bc41; there the rows are HELPER-ABSENT
   (ImportError), not behavioural RED.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, Final

import pytest

from haloflow.m05.vb_contract import Appointment, ClinicBinding, DepartmentBinding, VisitBinding

# --- 1. F1: staff item text (v1r5 5.5, R19; design v1r1 section 7) ------------------------------

STAFF_SENTENCE: Final = ("booking unconfirmed; an appointment may still appear in the EMR;"
                         " check before rebooking")
CAUSES: Final = ("write_unconfirmed_readback", "write_unconfirmed_none_found",
                 "write_unconfirmed_ambiguous")
REF: Final = "APPT-SENTINEL-7Q"


@pytest.mark.parametrize("appointment_ref", [REF, None], ids=["with-ref", "without-ref"])
@pytest.mark.parametrize("reason", CAUSES)
def test_vb1_cp5_staff_item_text_may_land_late(reason: str, appointment_ref: str | None) -> None:
    """CP5 STAFF-TEXT (Codex freeze F1): the exact synthetic sentence for every unresolved cause
    with may_land_late=True; the appointment_ref (a sentinel) never enters the text. Discriminates
    a cause-specific or ref-carrying formatter and a dropped may_land_late sentence."""
    from haloflow.m05 import vb_text

    text = vb_text.staff_item_text(reason, may_land_late=True, appointment_ref=appointment_ref)
    assert text == STAFF_SENTENCE, text
    assert REF not in text and "APPT" not in text


# --- 2. F2: R10 record predicate (design v1r1 section 5, v1r2; stated contract above) -----------

PRACTICE: Final = "PR-1"
NY: Final = "America/New_York"
START: Final = datetime(2027, 3, 15, 14, 30, tzinfo=UTC)
END: Final = datetime(2027, 3, 15, 15, 0, tzinfo=UTC)
CANONICAL: Final = ("vb1-c1", "clinic-a", "sess-1", "op-1", "f" * 64, "P1", "VT-1", "PROV-1",
                    "D-NY", "LOC-1", "SLOT-NY-0001", "2027-03-15T14:30:00Z",
                    "2027-03-15T15:00:00Z")
BOUND: Final = ClinicBinding(clinic_id="clinic-a", practice_id=PRACTICE,
                             departments=(DepartmentBinding("D-NY", NY),),
                             visit_types=(VisitBinding("VT-1", "VVT-1"),))
UNBOUND_VISIT: Final = replace(BOUND, visit_types=(VisitBinding("VT-2", "VVT-2"),))
RECORD: Final = Appointment(appointment_ref="APPT-1", practice_id=PRACTICE, patient_ref="P1",
                            status="active", start_utc=START, end_utc=END, department_id="D-NY",
                            provider_id="PROV-1", location_id="LOC-1", visit_type_ids=("VVT-1",),
                            provider_display="Dr. Example", location_display="Example Clinic",
                            correlation_ref=None)


def _r10(record: Appointment, binding: ClinicBinding = BOUND,
         canonical: tuple[str, ...] = CANONICAL, appointment_ref: str | None = "APPT-1") -> Any:
    from haloflow.m05.vb_booking import r10_match  # type: ignore[attr-defined]

    return r10_match(record, binding=binding, canonical=canonical, appointment_ref=appointment_ref)


def _kind(name: str) -> Any:
    from haloflow.m05.vb_booking import R10Match  # type: ignore[attr-defined]

    return getattr(R10Match, name)


@pytest.mark.parametrize("appointment_ref", ["APPT-1", None], ids=["readback", "list-filter"])
def test_vb1_cp5_r10_match_bound_positive_control(appointment_ref: str | None) -> None:
    """CP5 R10-BOUND (Codex freeze F2): the otherwise-matching bound record is MATCH, both for
    the read-back (stored ref given) and the list filter (no ref). Positive control for the
    UNBOUND and MISMATCH rows below."""
    assert _r10(RECORD, appointment_ref=appointment_ref) is _kind("MATCH")


@pytest.mark.parametrize("record_visits", [("VVT-1",), ("VT-1",), ("VVT-1", "VT-1")],
                         ids=["vendor-id", "internal-id", "both"])
@pytest.mark.parametrize("appointment_ref", ["APPT-1", None], ids=["readback", "list-filter"])
def test_vb1_cp5_r10_match_unbound_visit_fails_closed(record_visits: tuple[str, ...],
                                                      appointment_ref: str | None) -> None:
    """CP5 R10-UNBOUND (Codex freeze F2; design v1r1 section 5 fail-closed clause): the internal
    visit type has no vendor mapping in the binding; every other field equals the request. The
    predicate itself is reached (no pre-book guard in a pure call) and must answer UNBOUND, never
    MATCH, whatever visit ids the record carries. Discriminates "an unbound visit type is treated
    as a match" and "compare by internal id"."""
    out = _r10(replace(RECORD, visit_type_ids=record_visits), binding=UNBOUND_VISIT,
               appointment_ref=appointment_ref)
    assert out is _kind("UNBOUND"), out


_MISMATCH: Final = {
    "inactive": {"status": "inactive"},
    "practice": {"practice_id": "PR-OTHER"},
    "patient": {"patient_ref": "P2"},
    "department": {"department_id": "D-AZ"},
    "provider": {"provider_id": "PROV-2"},
    "location": {"location_id": "LOC-2"},
    "vendor-visit-other": {"visit_type_ids": ("VVT-9",)},
    "internal-id-only": {"visit_type_ids": ("VT-1",)},
    "start": {"start_utc": datetime(2027, 3, 15, 14, 31, tzinfo=UTC)},
    "end": {"end_utc": datetime(2027, 3, 15, 15, 1, tzinfo=UTC)},
    "ref": {"appointment_ref": "APPT-OTHER"},
}


@pytest.mark.parametrize("clause", list(_MISMATCH))
def test_vb1_cp5_r10_match_each_clause_is_a_mismatch(clause: str) -> None:
    """CP5 R10-CLAUSE (design v1r1 section 5): with the visit bound, one differing field makes
    the read-back record MISMATCH (never MATCH, never UNBOUND). 'department' differs from the
    request; the unbound-department case is the next row."""
    assert _r10(replace(RECORD, **_MISMATCH[clause])) is _kind("MISMATCH")


def test_vb1_cp5_r10_match_department_must_be_bound() -> None:
    """CP5 R10-DEPT: the record's department equals the request but is not one of the binding's
    departments -> MISMATCH."""
    binding = replace(BOUND, departments=(DepartmentBinding("D-AZ", "America/Phoenix"),))
    assert _r10(RECORD, binding=binding) is _kind("MISMATCH")


def test_vb1_cp5_r10_match_department_equality_is_its_own_clause() -> None:
    """CP5 R10-DEPT-EQ (added after implementation; Codex freeze r1 proof-limit note): the record's
    department is BOUND (D-AZ is one of the binding's departments) but differs from the request's
    department D-NY -> MISMATCH. Isolates the equality clause from the membership clause (the
    'department' clause row above violates both)."""
    binding = replace(BOUND, departments=(DepartmentBinding("D-NY", NY),
                                          DepartmentBinding("D-AZ", "America/Phoenix")))
    assert _r10(replace(RECORD, department_id="D-AZ"), binding=binding) is _kind("MISMATCH")


def test_vb1_cp5_r10_match_list_filter_ignores_ref() -> None:
    """CP5 R10-LIST: with appointment_ref=None (attribution list filter) a record with any ref
    that matches every bound field is MATCH; the ref clause applies only to the read-back."""
    out = _r10(replace(RECORD, appointment_ref="APPT-ANY"), appointment_ref=None)
    assert out is _kind("MATCH")
