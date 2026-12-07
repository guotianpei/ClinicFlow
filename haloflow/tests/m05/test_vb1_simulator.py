"""VB1 synthetic scheduler (test infrastructure, NOT vendor capability): adapter-boundary
isolation (T27 adapter matrix), fault-seam controls and the F1 regression.

Governing: v1r5 3.1 / R14 (every adapter call is clinic-scoped); Codex CP0 review F1 (the
simulator booked clinic B's patient P9 into clinic A; probe `codex_vb1-cp0-local-probes.py`)
and section 6 items 4 and 8 (attribution_read_fail consumes both reads; independent simulator
controls).

CP0 classification:
- `test_vb1_sim_t27_book_refuses_a_patient_of_another_clinic` is an EXPECTED BEHAVIOURAL RED
  (a): it reproduces the reported defect and goes GREEN when the simulator is corrected at
  CP1 (the R14 adapter allocation; v1r2 corrects the earlier "CP4", Codex CP0 v1r1 review).
- every other row is a (d) positive control and passes at CP0.
No database is used.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import vb1_support as v

from haloflow.m05.vb_contract import (
    Appointment,
    BookRawKind,
    NotFound,
    PatientCriteria,
    SlotStateKind,
    Unknown,
    VisitBinding,
    Window,
)

PROFILES = ("athena-sim", "generic-sim")
VT = VisitBinding("VT-1", "VVT-1")
WINDOW = Window(datetime(2027, 3, 1, tzinfo=UTC), datetime(2027, 4, 1, tzinfo=UTC))
P9_PHONE = "+15550100009"


def run(coro: Any) -> Any:
    return asyncio.run(coro)


@pytest.mark.parametrize("profile", PROFILES)
def test_vb1_sim_t27_book_refuses_a_patient_of_another_clinic(profile: str) -> None:
    """F1 regression (EXPECTED RED at CP0): clinic A binding + clinic A slot + clinic B's P9
    must be a VALIDATION refusal that inserts nothing in either clinic."""
    sim = v.simulator(profile)
    raw = run(sim.book(v.binding(v.CLINIC_A), "SLOT-NY-0001", "P9", VT, "0" * 32))
    assert raw.kind == BookRawKind.VALIDATION, f"book with a foreign patient returned {raw}"
    assert sim.active_appointments(v.CLINIC_A) == []
    assert sim.active_appointments(v.CLINIC_B) == []


@pytest.mark.parametrize("profile", PROFILES)
def test_vb1_sim_t27_own_clinic_book_succeeds(profile: str) -> None:
    """Positive control for the row above: the same call with clinic A's own P1 books."""
    sim = v.simulator(profile)
    raw = run(sim.book(v.binding(v.CLINIC_A), "SLOT-NY-0001", "P1", VT, "0" * 32))
    assert raw.kind == BookRawKind.SUCCESS and raw.appointment_ref, raw
    assert [a.patient_ref for a in sim.active_appointments(v.CLINIC_A)] == ["P1"]
    b = v.simulator(profile)
    raw_b = run(b.book(v.binding(v.CLINIC_B), "SLOT-B-0001", "P9", VT, "0" * 32))
    assert raw_b.kind == BookRawKind.SUCCESS, raw_b


@pytest.mark.parametrize("profile", PROFILES)
def test_vb1_sim_t27_foreign_ids_are_invisible_at_every_read(profile: str) -> None:
    """Adapter T27 matrix: with clinic A's binding, clinic B's slot, patient, phone and
    appointment are not found; own-clinic ids in the same calls are found."""
    sim = v.simulator(profile)
    a, b = v.binding(v.CLINIC_A), v.binding(v.CLINIC_B)
    appt_b = run(sim.book(b, "SLOT-B-0001", "P9", VT, "1" * 32)).appointment_ref
    appt_a = run(sim.book(a, "SLOT-NY-0002", "P1", VT, "2" * 32)).appointment_ref
    assert appt_a and appt_b
    # book: a foreign slot ref is a validation refusal; nothing is inserted
    assert run(sim.book(a, "SLOT-B-0001", "P1", VT, "3" * 32)).kind == BookRawKind.VALIDATION
    assert len(sim.active_appointments(v.CLINIC_A)) == 1
    # search_patients: P9's phone finds nobody in A, P9 in B
    assert run(sim.search_patients(a, PatientCriteria(phone=P9_PHONE))) == []
    assert [c.patient_ref for c in run(sim.search_patients(
        b, PatientCriteria(phone=P9_PHONE)))] == ["P9"]
    # search_open_slots: never a clinic B slot
    slots = run(sim.search_open_slots(a, VT, WINDOW))
    assert slots and all(s.practice_id == v.PRACTICE_A for s in slots)
    assert "SLOT-B-0001" not in {s.slot_ref for s in slots}
    # read_slot: foreign slot is NOT_FOUND (athena) / NA-UNKNOWN (generic), own slot OCCUPIED
    foreign = run(sim.read_slot(a, "SLOT-B-0001")).kind
    own = run(sim.read_slot(a, "SLOT-NY-0002")).kind
    if profile == "athena-sim":
        assert (foreign, own) == (SlotStateKind.NOT_FOUND, SlotStateKind.OCCUPIED)
    else:
        assert (foreign, own) == (SlotStateKind.UNKNOWN, SlotStateKind.UNKNOWN)
    # get_appointment: foreign ref NotFound, own ref found
    assert isinstance(run(sim.get_appointment(a, appt_b)), NotFound)
    assert isinstance(run(sim.get_appointment(a, appt_a)), Appointment)
    # list_patient_appointments: P9 has nothing in A
    assert run(sim.list_patient_appointments(a, "P9", WINDOW)) == []
    assert len(run(sim.list_patient_appointments(a, "P1", WINDOW))) == 1


def test_vb1_sim_t27_binding_practice_mismatch_is_refused() -> None:
    """A binding naming clinic A with clinic B's practice is refused before any lookup."""
    from dataclasses import replace

    sim = v.simulator("athena-sim")
    forged = replace(v.binding(v.CLINIC_A), practice_id=v.PRACTICE_B)
    with pytest.raises(PermissionError):
        run(sim.search_patients(forged, PatientCriteria(phone="+15550100001")))
    with pytest.raises(PermissionError):
        run(sim.book(forged, "SLOT-NY-0001", "P1", VT, "0" * 32))
    assert sim.active_appointments(v.CLINIC_A) == []


@pytest.mark.parametrize("profile", PROFILES)
def test_vb1_sim_attribution_read_fail_consumes_both_reads_then_recovers(profile: str) -> None:
    """Section 6 item 4: one arming makes read_slot AND list_patient_appointments answer
    UNKNOWN once each; the next clean reads recover. Applies on both profiles (on generic-sim
    read_slot is NA and answers UNKNOWN regardless, so recovery is shown on the list read)."""
    sim = v.simulator(profile)
    a = v.binding(v.CLINIC_A)
    run(sim.book(a, "SLOT-NY-0001", "P1", VT, "0" * 32))
    sim.arm("attribution_read_fail")
    assert run(sim.read_slot(a, "SLOT-NY-0001")).kind == SlotStateKind.UNKNOWN
    assert isinstance(run(sim.list_patient_appointments(a, "P1", WINDOW)), Unknown)
    clean_slot = run(sim.read_slot(a, "SLOT-NY-0001")).kind
    clean_list = run(sim.list_patient_appointments(a, "P1", WINDOW))
    assert isinstance(clean_list, list) and len(clean_list) == 1
    assert clean_slot == (SlotStateKind.OCCUPIED if profile == "athena-sim"
                          else SlotStateKind.UNKNOWN)


def test_vb1_sim_faults_are_one_shot_and_unknown_names_are_refused() -> None:
    sim = v.simulator("athena-sim")
    a = v.binding(v.CLINIC_A)
    with pytest.raises(ValueError, match="unknown simulator fault"):
        sim.arm("no_such_fault")
    sim.arm("validation_error")
    assert run(sim.book(a, "SLOT-NY-0001", "P1", VT, "0" * 32)).kind == BookRawKind.VALIDATION
    assert run(sim.book(a, "SLOT-NY-0001", "P1", VT, "0" * 32)).kind == BookRawKind.SUCCESS
    sim.arm("readback_mismatch:start")
    appt = sim.active_appointments(v.CLINIC_A)[0]
    got = run(sim.get_appointment(a, appt.appointment_ref))
    assert isinstance(got, Appointment) and got.start_utc != appt.start_utc
    again = run(sim.get_appointment(a, appt.appointment_ref))
    assert isinstance(again, Appointment) and again.start_utc == appt.start_utc


def test_vb1_sim_occupied_slot_and_correlation_by_profile() -> None:
    """Profile capabilities as declared (v1r5 4.1): athena reads correlation, generic does not;
    a second booking of a taken slot is OCCUPIED on both."""
    for profile, readable in (("athena-sim", True), ("generic-sim", False)):
        sim = v.simulator(profile)
        a = v.binding(v.CLINIC_A)
        ref = run(sim.book(a, "SLOT-NY-0001", "P1", VT, "ab" * 16)).appointment_ref
        assert run(sim.book(a, "SLOT-NY-0001", "P2", VT, "cd" * 16)).kind == BookRawKind.OCCUPIED
        got = run(sim.get_appointment(a, ref))
        assert isinstance(got, Appointment)
        assert (got.correlation_ref == "ab" * 16) is readable, (profile, got.correlation_ref)
        assert got.end_utc - got.start_utc == timedelta(minutes=30)


# --- R4 slot contention seam and its deciding driver (Codex CP0 v1r1 R4) ---------------------


async def _contend(sim: Any, winner: str) -> tuple[Any, Any, Any]:
    from haloflow.synthetic.vb_scheduler_sim import SlotContention

    c = SlotContention()
    sim.contention = c
    c.hold("entry")
    c.hold("boundary")
    a, ra, rb = v.binding(v.CLINIC_A), "aa" * 16, "bb" * 16
    ta = asyncio.create_task(sim.book(a, "SLOT-NY-0001", "P1", VT, ra))
    tb = asyncio.create_task(sim.book(a, "SLOT-NY-0001", "P2", VT, rb))
    try:
        win, lose = (ra, rb) if winner == "first" else (rb, ra)
        await v.drive_slot_contention(c, win, lose, timeout=5)
        return await asyncio.wait_for(ta, 5), await asyncio.wait_for(tb, 5), c
    finally:
        c.release_all()
        for t in (ta, tb):
            if not t.done():
                t.cancel()
        await asyncio.gather(ta, tb, return_exceptions=True)


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("winner", ["first", "second"])
def test_vb1_sim_slot_contention_one_appointment(profile: str, winner: str) -> None:
    """(d) control at CP0: the real simulator under the R4 driver - the forced winner books,
    the loser is OCCUPIED, one appointment; only the winner reached the boundary."""
    sim = v.simulator(profile)
    ra, rb, c = run(_contend(sim, winner))
    kinds = {"first": (ra.kind, rb.kind), "second": (rb.kind, ra.kind)}[winner]
    assert kinds == (BookRawKind.SUCCESS, BookRawKind.OCCUPIED), kinds
    assert len(sim.active_appointments(v.CLINIC_A)) == 1
    assert [p for p, _k in c.order].count("boundary") == 1


def test_vb1_sim_slot_contention_driver_rejects_an_unguarded_simulator() -> None:
    """Live control (R4): a double whose occupancy check and write are NOT under one guard
    lets both contenders reach the check/write boundary; the deciding driver rejects it, and
    without the driver the same double books the slot twice. Cleanup is bounded."""
    import contextlib

    from haloflow.synthetic.vb_scheduler_sim import SlotContention, VbSchedulerSim

    class Unguarded(VbSchedulerSim):
        def _slot_guard(self) -> Any:
            return contextlib.nullcontext()

    base = v.simulator("athena-sim")
    sim = Unguarded(base.profile, base.clinics)
    with pytest.raises(AssertionError, match="both contenders reached the slot check/write"):
        run(_contend(sim, "first"))
    # generic-sim mints distinct appointment refs (athena-sim reuses the slot_ref as the key)
    gen = v.simulator("generic-sim")
    sim2 = Unguarded(gen.profile, gen.clinics)
    refs = ("aa" * 16, "bb" * 16)

    async def free_race() -> list[Any]:
        c = SlotContention()
        sim2.contention = c
        c.hold("boundary")
        a = v.binding(v.CLINIC_A)
        ts = [asyncio.create_task(sim2.book(a, "SLOT-NY-0001", p, VT, r))
              for p, r in zip(("P1", "P2"), refs, strict=True)]
        try:
            await asyncio.wait_for(asyncio.gather(*(c.reached("boundary", r) for r in refs)), 5)
        finally:
            c.release_all()
        return list(await asyncio.gather(*ts, return_exceptions=True))

    out = run(free_race())
    # both passed the occupancy check; the second write hits the simulated unique index
    # (`_insert` invariant) instead of being answered OCCUPIED - the interleaving R4 forbids
    errors = [o for o in out if isinstance(o, RuntimeError)]
    assert len(errors) == 1 and "unique active booking" in str(errors[0]), out
