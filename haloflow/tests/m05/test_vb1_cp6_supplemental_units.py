"""SUPPLEMENTAL CP6 unit evidence (NOT a frozen VB1 test). SYNTHETIC ONLY. No database.

Written and frozen BEFORE the CP6 product change. Governing: design claude_vb1-cp6-design (base,
2.3 / 2.7 / 3.4 / 5.8 / 5.10), v1r1 (4.2 backoff, 5 Q3), v1r2 (4 backoff guards compare
`attempts` directly), v1r3 (F1: no eligibility cutoff, the SQL form equals
`late_backoff_seconds(attempts + 1)` over attempts 0..60 and at 2147483646 / 2147483647), and
the Codex rulings on them (Q3 ALIGN: INACTIVE first; MATCHED_ACTIVE needs R10 MATCH with the op
canonical, the clinic binding and the observation ref, returned-ref equality included; UNBOUND is
MISMATCH; Unknown / exception -> UNKNOWN; NotFound -> NOT_FOUND).

1. Backoff. `late_backoff_seconds(n)` against the closed form (0 for n <= 3, 900 for n >= 8,
   else 60 * 2 ** (n - 4)) for n = 0..60, 10**6, 2147483646 and 2147483647 (= 2**31 - 1), and
   the frozen vector. An in-test Python MODEL of the aligned SQL expression
   `CASE WHEN attempts <= 2 THEN 0 WHEN attempts >= 7 THEN 900 ELSE 60 * 2 ^ (attempts - 3) END`
   equals `late_backoff_seconds(attempts + 1)` for attempts 0..60, 2147483646 and 2147483647.
   The model evaluates in SQL `integer` range (int4 overflow raises, as PostgreSQL's 22003), so
   a guard written on `attempts + 1` is shown to overflow at MAX_INT (live control below).
2. Evidence classifier. CP6 PINS a new pure product function (stated contract, design Q3 +
   Codex pins):

       haloflow.m05.vb_booking.classify_late_evidence(result, canon, binding, ref) -> str

   `result` is what one `get_appointment(binding, ref)` produced: an `Appointment`, `NotFound`,
   `Unknown`, or the EXCEPTION INSTANCE the call raised (passed as the value). `canon` is the
   op's 13-element canonical tuple, `binding` the clinic binding, `ref` the observation's
   appointment_ref. The value is one of the EVIDENCE strings: exception or Unknown -> "UNKNOWN";
   NotFound -> "NOT_FOUND"; an Appointment with status inactive -> "INACTIVE" (checked BEFORE
   any field comparison, so an inactive record that also mismatches is INACTIVE); otherwise
   `r10_match(record, binding=binding, canonical=canon, appointment_ref=ref)`: MATCH ->
   "MATCHED_ACTIVE", MISMATCH or UNBOUND -> "MISMATCH".
   The import is function-local so the file collects at e0c1062; there these rows are
   HELPER-ABSENT (ImportError), not behavioural RED.

RED at e0c1062: backoff rows raise NotImplementedError('VB1 skeleton'); classifier rows raise
ImportError. The `*_control` rows are test-owned live controls and pass at RED by design.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, Final

import pytest

from haloflow.m05.vb_contract import (
    Appointment,
    ClinicBinding,
    DepartmentBinding,
    NotFound,
    Unknown,
    VisitBinding,
)

# --- 1. backoff (base 2.7, v1r1 4.2, v1r2 4, v1r3 F1) -------------------------------------------

INT4_MAX: Final = 2147483647
#: n = 0..60, plus the large inputs of v1r1 4.2 / v1r3 F1 (2147483647 is 2**31 - 1)
_N: Final = [*range(61), 10**6, INT4_MAX - 1, INT4_MAX]
_ATTEMPTS: Final = [*range(61), INT4_MAX - 1, INT4_MAX]
#: the frozen unit vector (test_vb1_units._BACKOFF_WANT), restated here
_FROZEN: Final = {1: 0, 2: 0, 3: 0, 4: 60, 5: 120, 6: 240, 7: 480, 8: 900, 9: 900, 50: 900}


def _closed_form(n: int) -> int:
    """v1r1 4.2: 0 for n <= 3, 900 for n >= 8, else 60 * 2 ** (n - 4) (test-owned)."""
    if n <= 3:
        return 0
    if n >= 8:
        return 900
    return 60 * (1 << (n - 4))


def _int4(x: int) -> int:
    """PostgreSQL `integer` arithmetic: a result outside int4 raises (SQLSTATE 22003)."""
    if not -2147483648 <= x <= INT4_MAX:
        raise OverflowError(f"integer out of range: {x}")
    return x


def _sql_model(attempts: int) -> int:
    """MODEL of the aligned SQL (v1r2 4 / v1r3 F1), evaluated in int4 like PostgreSQL:
    CASE WHEN attempts <= 2 THEN 0 WHEN attempts >= 7 THEN 900
    ELSE 60 * 2 ^ (attempts - 3) END. The guards compare `attempts` directly; the power is
    reached only for 3 <= attempts <= 6 (`^` is double precision in PostgreSQL)."""
    a = _int4(attempts)
    if a <= 2:
        return 0
    if a >= 7:
        return 900
    return int(60 * 2.0 ** _int4(a - 3))


def _late_backoff() -> Callable[[int], int]:
    from haloflow.m05.vb_booking import late_backoff_seconds

    fn: Callable[[int], int] = late_backoff_seconds
    return fn


@pytest.mark.parametrize("n", _N)
def test_vb1_cp6_late_backoff_closed_form(n: int) -> None:
    """CP6 BACKOFF-CF (v1r1 4.2 unit rows; v1r3 F1 large inputs): late_backoff_seconds(n) equals
    the closed form for n = 0..60, 10**6, 2147483646, 2147483647. Discriminates an off-by-one
    start (n <= 2 / n <= 4), a missing cap, and a large-input failure."""
    got = _late_backoff()(n)
    assert got == _closed_form(n), f"late_backoff_seconds({n}) = {got}, want {_closed_form(n)}"


def test_vb1_cp6_late_backoff_frozen_vector() -> None:
    """CP6 BACKOFF-VEC (base 2.7): 4 -> 60, 5 -> 120, 6 -> 240, 7 -> 480, then 900 from 8 on;
    0 for 1..3 (the frozen unit vector, restated)."""
    fn = _late_backoff()
    assert {n: fn(n) for n in _FROZEN} == _FROZEN


@pytest.mark.parametrize("attempts", _ATTEMPTS)
def test_vb1_cp6_late_backoff_sql_model_equals_python(attempts: int) -> None:
    """CP6 BACKOFF-SQL=PY (v1r2 4, v1r3 F1): the aligned SQL expression on the STORED attempts
    equals late_backoff_seconds(attempts + 1) for attempts 0..60, 2147483646, 2147483647 (the
    LP-claim eligibility is now > lease_until + this many seconds). The SQL side is the in-test
    int4 model; the generated SQL itself is compared at the gateway by the supplemental
    boundary rows."""
    assert _sql_model(attempts) == _late_backoff()(attempts + 1), attempts


def test_vb1_cp6_late_backoff_sql_model_control() -> None:
    """LIVE CONTROL (test-owned, passes at RED by design): the int4 model equals the closed form
    of attempts + 1 over every input above; the mutants are rejected at a named input:
    off-by-one guard (`attempts <= 3`), uncapped power, and the v1r1 form guarded on
    `attempts + 1` (overflows int4 at 2147483647, v1r2 4 / Codex v1r1)."""
    for a in _ATTEMPTS:
        assert _sql_model(a) == _closed_form(a + 1), a

    def off_by_one(a: int) -> int:
        return 0 if a <= 3 else (900 if a >= 7 else int(60 * 2.0 ** (a - 3)))

    def uncapped(a: int) -> int:
        return 0 if a <= 2 else int(60 * 2.0 ** min(a - 3, 60))

    def guard_on_plus_one(a: int) -> int:
        n = _int4(_int4(a) + 1)
        return 0 if n <= 3 else (900 if n >= 8 else int(60 * 2.0 ** (n - 4)))

    assert off_by_one(3) != _closed_form(4)
    assert uncapped(7) != _closed_form(8)
    assert guard_on_plus_one(INT4_MAX - 1) == _closed_form(INT4_MAX)
    with pytest.raises(OverflowError):
        guard_on_plus_one(INT4_MAX)
    assert _sql_model(INT4_MAX) == 900  # the aligned form does not overflow


# --- 2. evidence classifier (base 3.4 step 3, v1r1 5 Q3, Codex Q3 ALIGN) --------------------------

PRACTICE: Final = "PR-1"
NY: Final = "America/New_York"
START: Final = datetime(2027, 3, 15, 14, 30, tzinfo=UTC)
END: Final = datetime(2027, 3, 15, 15, 0, tzinfo=UTC)
REF: Final = "APPT-LATE-1"
CANON: Final = ("vb1-c1", "clinic-a", "sess-1", "op-1", "f" * 64, "P1", "VT-1", "PROV-1",
                "D-NY", "LOC-1", "SLOT-NY-0001", "2027-03-15T14:30:00Z", "2027-03-15T15:00:00Z")
BOUND: Final = ClinicBinding(clinic_id="clinic-a", practice_id=PRACTICE,
                             departments=(DepartmentBinding("D-NY", NY),),
                             visit_types=(VisitBinding("VT-1", "VVT-1"),))
UNBOUND_VISIT: Final = replace(BOUND, visit_types=(VisitBinding("VT-2", "VVT-2"),))
RECORD: Final = Appointment(appointment_ref=REF, practice_id=PRACTICE, patient_ref="P1",
                            status="active", start_utc=START, end_utc=END, department_id="D-NY",
                            provider_id="PROV-1", location_id="LOC-1", visit_type_ids=("VVT-1",),
                            provider_display="Dr. Example", location_display="Example Clinic",
                            correlation_ref=None)


def _classify(result: Any, binding: ClinicBinding = BOUND,
              canon: tuple[str, ...] = CANON, ref: str = REF) -> Any:
    from haloflow.m05.vb_booking import (  # type: ignore[attr-defined,unused-ignore]
        classify_late_evidence,
    )

    fn: Callable[..., Any] = classify_late_evidence
    return fn(result, canon, binding, ref)


def test_vb1_cp6_evidence_unknown_result() -> None:
    """CP6 EV-UNKNOWN (Q3): an Unknown read is UNKNOWN, never NOT_FOUND."""
    assert _classify(Unknown("transport")) == "UNKNOWN"


@pytest.mark.parametrize("error", [ConnectionError("synthetic transport failure"),
                                   TimeoutError("synthetic read timeout"),
                                   RuntimeError("synthetic adapter bug")],
                         ids=["connection", "timeout", "runtime"])
def test_vb1_cp6_evidence_raised_exception(error: Exception) -> None:
    """CP6 EV-RAISE (Q3, base 3.4: 'Unknown or an exception -> UNKNOWN'): the exception the
    get_appointment call raised, passed as `result`, is UNKNOWN (never NOT_FOUND / MISMATCH)."""
    assert _classify(error) == "UNKNOWN"


def test_vb1_cp6_evidence_not_found() -> None:
    """CP6 EV-NF (Q3): NotFound keeps its own value, NOT_FOUND (distinct from UNKNOWN)."""
    assert _classify(NotFound()) == "NOT_FOUND"


_INACTIVE_ALSO: Final[dict[str, dict[str, Any]]] = {
    "status-only": {},
    "and-patient": {"patient_ref": "P2"},
    "and-practice": {"practice_id": "PR-OTHER"},
    "and-returned-ref": {"appointment_ref": "APPT-OTHER"},
    "and-start": {"start_utc": datetime(2027, 3, 15, 14, 31, tzinfo=UTC)},
}


@pytest.mark.parametrize("also", list(_INACTIVE_ALSO))
def test_vb1_cp6_evidence_inactive_before_any_field(also: str) -> None:
    """CP6 EV-INACTIVE (Q3 'INACTIVE is checked first'; T64): an inactive record is INACTIVE even
    when other R10 fields also differ. Discriminates the evidence order (field comparison
    before status would answer MISMATCH)."""
    record = replace(RECORD, status="inactive", **_INACTIVE_ALSO[also])
    assert _classify(record) == "INACTIVE"


def test_vb1_cp6_evidence_inactive_before_unbound() -> None:
    """CP6 EV-INACTIVE-UNBOUND (Q3 ordering): inactive with an unbound internal visit type is
    INACTIVE (status first), not MISMATCH."""
    assert _classify(replace(RECORD, status="inactive"), binding=UNBOUND_VISIT) == "INACTIVE"


def test_vb1_cp6_evidence_matched_active() -> None:
    """CP6 EV-MATCH (Q3): an active record matching every R10 clause, returned ref equal to the
    observation ref -> MATCHED_ACTIVE. Positive control for the MISMATCH rows."""
    assert _classify(RECORD) == "MATCHED_ACTIVE"


_MISMATCH: Final[dict[str, dict[str, Any]]] = {
    "practice": {"practice_id": "PR-OTHER"},
    "patient": {"patient_ref": "P2"},
    "department": {"department_id": "D-AZ"},
    "provider": {"provider_id": "PROV-2"},
    "location": {"location_id": "LOC-2"},
    "vendor-visit-other": {"visit_type_ids": ("VVT-9",)},
    "internal-id-only": {"visit_type_ids": ("VT-1",)},
    "start": {"start_utc": datetime(2027, 3, 15, 14, 31, tzinfo=UTC)},
    "end": {"end_utc": datetime(2027, 3, 15, 15, 1, tzinfo=UTC)},
    "returned-ref": {"appointment_ref": "APPT-OTHER"},
}


@pytest.mark.parametrize("field", list(_MISMATCH))
def test_vb1_cp6_evidence_mismatch_per_r10_field(field: str) -> None:
    """CP6 EV-MISMATCH (Q3: R10 with the op canonical, the binding and the observation's ref,
    returned-reference equality included): one differing field of an ACTIVE record ->
    MISMATCH. Discriminates dropping any R10 clause, and the ref clause in particular."""
    assert _classify(replace(RECORD, **_MISMATCH[field])) == "MISMATCH"


def test_vb1_cp6_evidence_mismatch_department_not_bound() -> None:
    """CP6 EV-DEPT (R10 'department bound'): the record's department equals the canonical one
    but is not a binding department -> MISMATCH."""
    binding = replace(BOUND, departments=(DepartmentBinding("D-AZ", "America/Phoenix"),))
    assert _classify(RECORD, binding=binding) == "MISMATCH"


def test_vb1_cp6_evidence_ref_is_the_observation_ref() -> None:
    """CP6 EV-REF (Q3 'the observation's requested ref'): the same active record against a
    DIFFERENT observation ref is MISMATCH; against its own ref MATCHED_ACTIVE. Discriminates
    calling R10 with appointment_ref=None (the list-filter form, which ignores the ref)."""
    assert _classify(RECORD, ref="APPT-ANOTHER") == "MISMATCH"
    assert _classify(RECORD, ref=REF) == "MATCHED_ACTIVE"


@pytest.mark.parametrize("record_visits", [("VVT-1",), ("VT-1",), ("VVT-2",)],
                         ids=["vendor-id", "internal-id", "other-vendor-id"])
def test_vb1_cp6_evidence_unbound_visit_is_mismatch(record_visits: tuple[str, ...]) -> None:
    """CP6 EV-UNBOUND (Q3: 'UNBOUND counts as MISMATCH'): the canonical internal visit type has
    no vendor mapping in the binding; an ACTIVE record, whatever visit ids it carries ->
    MISMATCH (never MATCHED_ACTIVE, never UNKNOWN)."""
    record = replace(RECORD, visit_type_ids=record_visits)
    assert _classify(record, binding=UNBOUND_VISIT) == "MISMATCH"
