"""VB1 simulated scheduling adapter (two profiles). SYNTHETIC ONLY; never an EMR.

Governing: v1r5 sections 4.1, 4.2, 8 and 10; v1r6 delta. Implements `vb_contract.
SchedulingAdapter` over in-memory per-clinic tables. Invariant (the "unique partial index on
active bookings" of v1r5 section 8): at most one ACTIVE appointment per (clinic, slot_ref),
enforced under one lock, so concurrent `book` calls on one slot give at most one appointment.

HYPOTHETICAL (R21): athena-sim's correlation read-back and its distinct conflict signal are
simulator assumptions, NOT athenahealth capabilities. Real athenahealth: can_read_correlation
and conflict_signal are UNKNOWN (THIRD-PARTY-CODE evidence only).

Every adapter method is counted (`calls`), so tests can assert e.g. "0 book calls" (C1, X14)
or that replays make no adapter call (T66). Faults are armed per call site (`arm`).
"""

from __future__ import annotations

import asyncio
import itertools
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Final, Literal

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

Profile = Literal["athena-sim", "generic-sim"]
GuardCheck = Callable[[ClinicBinding, Slot, str], Awaitable[BookRaw | None]]

#: Labels carried into evidence (R21).
HYPOTHETICAL: Final = frozenset({"athena-sim.can_read_correlation",
                                 "athena-sim.conflict_signal"})

PROFILES: Final[dict[str, Capabilities]] = {
    "athena-sim": Capabilities(slot_ref_becomes_appointment_ref=True, can_send_correlation=True,
                               can_read_correlation=True, conflict_signal="distinct",
                               supports_hold=True),
    "generic-sim": Capabilities(slot_ref_becomes_appointment_ref=False,
                                can_send_correlation=False, can_read_correlation=False,
                                conflict_signal="generic", supports_hold=False),
}

#: Fault names (v1r5 section 8). `item_insert_fail:<gateway>:<attempts>` is a DATABASE seam
#: (the VB1 test hooks table), not a simulator fault, so it is not listed here.
FAULTS: Final = frozenset({
    "timeout_after_write", "ack_lost_after_commit", "delay_commit", "readback_fail",
    "readback_inactive", "readback_wrong_practice", "error_before_write", "validation_error",
    "attribution_read_fail",  # read_slot and list_patient_appointments answer UNKNOWN (T20)
    *(f"readback_mismatch:{f}" for f in ("patient", "practice", "department", "provider",
                                          "location", "visit_type", "start", "end")),
})


class AckLost(ConnectionError):
    """`ack_lost_after_commit`: the EMR committed, the caller never sees the result."""


class SlotContention:
    """Test seam (v1r2, Codex CP0 v1r1 R4): observable points inside `book`, keyed by op_ref.

    - "entry": the call is inside `book` (counted), before the slot guard.
    - "boundary": inside the slot guard, AFTER the occupancy check passed and BEFORE the
      appointment is written - the check/write boundary two contenders must never share.

    Every point records arrival (`reached`) and, while `hold(point)` is in force, blocks the
    caller until `release(point, key)` or `release_all()`."""

    def __init__(self) -> None:
        self._arrived: dict[tuple[str, str], asyncio.Event] = {}
        self._gates: dict[tuple[str, str], asyncio.Event] = {}
        self._held: set[str] = set()
        self.order: list[tuple[str, str]] = []

    def _event(self, table: dict[tuple[str, str], asyncio.Event],
               k: tuple[str, str]) -> asyncio.Event:
        return table.setdefault(k, asyncio.Event())

    def hold(self, point: str) -> None:
        self._held.add(point)

    def release(self, point: str, key: str) -> None:
        self._event(self._gates, (point, key)).set()

    def release_all(self) -> None:
        self._held.clear()
        for gate in self._gates.values():
            gate.set()

    def has_reached(self, point: str, key: str) -> bool:
        return self._event(self._arrived, (point, key)).is_set()

    async def reached(self, point: str, key: str) -> None:
        await self._event(self._arrived, (point, key)).wait()

    async def point(self, point: str, key: str) -> None:
        self.order.append((point, key))
        self._event(self._arrived, (point, key)).set()
        if point in self._held:
            await self._event(self._gates, (point, key)).wait()


@dataclass
class SimPatient:
    patient_ref: str
    phone: str
    name: str
    dob: str


@dataclass
class SimClinic:
    clinic_id: str
    practice_id: str
    slots: dict[str, Slot] = field(default_factory=dict)
    patients: dict[str, SimPatient] = field(default_factory=dict)
    appointments: dict[str, Appointment] = field(default_factory=dict)
    provider_display: dict[str, str] = field(default_factory=dict)
    location_display: dict[str, str] = field(default_factory=dict)


class VbSchedulerSim:
    """One simulator instance per test; `profile` fixes the declared capabilities."""

    def __init__(self, profile: Profile, clinics: dict[str, SimClinic], *,
                 ref_tag: str | None = None,
                 guard_check: GuardCheck | None = None) -> None:
        # VB1 CP7b (design v1r4 4.1/4.2; defaults keep every existing behaviour):
        # `ref_tag` puts the lifespan id into generic refs (APPT-<clinic>-<L>-<n>);
        # `guard_check` runs INSIDE the slot guard, after the occupancy check and before the
        # write (the voice runtime's per-book taint re-read and kv fence); a BookRaw it returns
        # is the answer and nothing is written; None lets the write proceed with no await.
        self.ref_tag = ref_tag
        self.guard_check = guard_check
        self.profile: Profile = profile
        self._caps = PROFILES[profile]
        self.clinics = clinics
        self.calls: Counter[str] = Counter()
        self._armed: dict[str, int] = {}
        self._lock = asyncio.Lock()
        self._seq = itertools.count(1)
        self.delay_gate: asyncio.Event | None = None  # `delay_commit`: book waits on it
        self.contention: SlotContention | None = None  # R4 test seam (None: no effect)

    def _slot_guard(self) -> asyncio.Lock:
        """The one lock that makes the occupancy check and the write atomic (overridden only
        by the unsafe control double in the tests)."""
        return self._lock

    # --- test controls ------------------------------------------------------------------------

    def arm(self, fault: str, times: int = 1) -> None:
        if fault not in FAULTS:
            raise ValueError(f"unknown simulator fault {fault!r}")
        if fault == "attribution_read_fail":
            # one arming fails BOTH attribution reads (read_slot and list_patient_appointments)
            # `times` times each; each read consumes its own count (Codex CP0 section 6 item 4).
            # Consumed on both profiles (on generic-sim read_slot is NA/UNKNOWN anyway).
            self._armed["attribution_read_fail:slot"] = times
            self._armed["attribution_read_fail:list"] = times
            return
        self._armed[fault] = times
        if fault == "delay_commit":
            self.delay_gate = asyncio.Event()

    def disarm(self) -> None:
        self._armed.clear()
        if self.delay_gate is not None:
            self.delay_gate.set()

    def _fire(self, fault: str) -> bool:
        left = self._armed.get(fault, 0)
        if left <= 0:
            return False
        self._armed[fault] = left - 1
        return True

    def _fire_prefix(self, prefix: str) -> str | None:
        for name, left in self._armed.items():
            if name.startswith(prefix) and left > 0:
                self._armed[name] = left - 1
                return name[len(prefix):]
        return None

    def external_book(self, clinic_id: str, slot_ref: str, patient_ref: str,
                      status: Literal["active", "inactive"] = "active") -> Appointment:
        """Someone else (staff, another channel) books the slot: X2, OCC_OTHER fixtures."""
        clinic = self.clinics[clinic_id]
        return self._insert(clinic, clinic.slots[slot_ref], patient_ref, None, status)

    def active_appointments(self, clinic_id: str) -> list[Appointment]:
        return [a for a in self.clinics[clinic_id].appointments.values()
                if a.status == "active"]

    # --- adapter ------------------------------------------------------------------------------

    def capabilities(self) -> Capabilities:
        return self._caps

    def _clinic(self, b: ClinicBinding) -> SimClinic:
        clinic = self.clinics[b.clinic_id]  # R14: every call is clinic-scoped
        if clinic.practice_id != b.practice_id:
            raise PermissionError("binding practice does not own this clinic")
        return clinic

    async def search_patients(self, b: ClinicBinding,
                              criteria: PatientCriteria) -> list[Candidate] | Unknown:
        self.calls["search_patients"] += 1
        clinic = self._clinic(b)
        return [Candidate(p.patient_ref, dob=p.dob) for p in clinic.patients.values()
                if criteria.phone is not None and p.phone == criteria.phone]

    async def search_open_slots(self, b: ClinicBinding, visit: VisitBinding,
                                window: Window) -> list[Slot] | Unknown:
        self.calls["search_open_slots"] += 1
        clinic = self._clinic(b)
        taken = {ref for ref, a in self._slot_index(clinic).items() if a is not None}
        return sorted((s for s in clinic.slots.values()
                       if visit.vendor_visit_type_id in s.visit_type_ids
                       and window.start_utc <= s.start_utc < window.end_utc
                       and s.slot_ref not in taken), key=lambda s: (s.start_utc, s.slot_ref))

    async def read_slot(self, b: ClinicBinding, slot_ref: str) -> SlotState:
        self.calls["read_slot"] += 1
        clinic = self._clinic(b)
        if self._fire("attribution_read_fail:slot"):
            return SlotState(SlotStateKind.UNKNOWN)
        if not self._caps.slot_ref_becomes_appointment_ref:
            return SlotState(SlotStateKind.UNKNOWN)  # not applicable on this profile
        if slot_ref not in clinic.slots:
            return SlotState(SlotStateKind.NOT_FOUND)
        appt = self._slot_index(clinic).get(slot_ref)
        if appt is None:
            return SlotState(SlotStateKind.OPEN)
        return SlotState(SlotStateKind.OCCUPIED, self._visible(appt))

    async def book(self, b: ClinicBinding, slot_ref: str, patient_ref: str, visit: VisitBinding,
                   op_ref: str) -> BookRaw:
        self.calls["book"] += 1
        clinic = self._clinic(b)
        if self._fire("error_before_write"):
            return BookRaw(BookRawKind.GENERIC)
        if self._fire("validation_error"):
            return BookRaw(BookRawKind.VALIDATION)
        if self._fire("delay_commit") and self.delay_gate is not None:
            await self.delay_gate.wait()
        if self.contention is not None:
            await self.contention.point("entry", op_ref)
        async with self._slot_guard():
            slot = clinic.slots.get(slot_ref)
            if slot is None or visit.vendor_visit_type_id not in slot.visit_type_ids:
                return BookRaw(BookRawKind.VALIDATION)
            if patient_ref not in clinic.patients:
                # R14 / Codex CP0 F1: a patient of another clinic (or none) is a validation
                # refusal in this clinic's scheduler, and nothing is inserted anywhere
                return BookRaw(BookRawKind.VALIDATION)
            if self._slot_index(clinic).get(slot_ref) is not None:
                return BookRaw(BookRawKind.OCCUPIED)
            if self.contention is not None:
                await self.contention.point("boundary", op_ref)
            if self.guard_check is not None:
                refused = await self.guard_check(b, slot, patient_ref)
                if refused is not None:
                    return refused
                if self._slot_index(clinic).get(slot_ref) is not None:   # pragma: no cover
                    return BookRaw(BookRawKind.OCCUPIED)                  # guard held: no change
            corr = op_ref if self._caps.can_send_correlation else None
            appt = self._insert(clinic, slot, patient_ref, corr, "active")
        if self._fire("ack_lost_after_commit"):
            raise AckLost(slot_ref)
        if self._fire("timeout_after_write"):
            return BookRaw(BookRawKind.TIMEOUT)
        return BookRaw(BookRawKind.SUCCESS, appt.appointment_ref)

    async def get_appointment(self, b: ClinicBinding,
                              appointment_ref: str) -> Appointment | NotFound | Unknown:
        self.calls["get_appointment"] += 1
        clinic = self._clinic(b)
        if self._fire("readback_fail"):
            return Unknown("readback_fail")
        appt = clinic.appointments.get(appointment_ref)
        if appt is None:
            return NotFound()
        appt = self._visible(appt)
        if self._fire("readback_inactive"):
            appt = replace(appt, status="inactive")
        if self._fire("readback_wrong_practice"):
            other = next(c for c in self.clinics.values() if c.practice_id != clinic.practice_id)
            appt = replace(appt, practice_id=other.practice_id)
        mismatch = self._fire_prefix("readback_mismatch:")
        if mismatch is not None:
            appt = _mutate(appt, mismatch)
        return appt

    async def list_patient_appointments(self, b: ClinicBinding, patient_ref: str,
                                        window: Window) -> list[Appointment] | Unknown:
        self.calls["list_patient_appointments"] += 1
        clinic = self._clinic(b)
        if self._fire("attribution_read_fail:list"):
            return Unknown("attribution_read_fail")
        return [self._visible(a) for a in clinic.appointments.values()
                if a.patient_ref == patient_ref
                and a.start_utc < window.end_utc and window.start_utc < a.end_utc]

    async def hold(self, b: ClinicBinding, slot_ref: str) -> HoldRaw:
        self.calls["hold"] += 1  # R20: V1 never calls this; T33' asserts the counter is 0
        return HoldRaw(False)

    async def release(self, b: ClinicBinding, slot_ref: str) -> HoldRaw:
        self.calls["release"] += 1
        return HoldRaw(False)

    # --- internals ----------------------------------------------------------------------------

    def _slot_index(self, clinic: SimClinic) -> dict[str, Appointment | None]:
        index: dict[str, Appointment | None] = dict.fromkeys(clinic.slots)
        for appt in clinic.appointments.values():
            if appt.status == "active":
                for ref, slot in clinic.slots.items():
                    if (slot.start_utc, slot.department_id, slot.provider_id) == (
                            appt.start_utc, appt.department_id, appt.provider_id):
                        index[ref] = appt
        return index

    def _insert(self, clinic: SimClinic, slot: Slot, patient_ref: str, corr: str | None,
                status: Literal["active", "inactive"]) -> Appointment:
        if status == "active" and self._slot_index(clinic).get(slot.slot_ref) is not None:
            raise RuntimeError("unique active booking per slot violated")
        ref = (slot.slot_ref if self._caps.slot_ref_becomes_appointment_ref
               and slot.slot_ref not in clinic.appointments
               else f"APPT-{clinic.clinic_id}-{self.ref_tag}-{next(self._seq):04d}"
               if self.ref_tag is not None
               else f"APPT-{clinic.clinic_id}-{next(self._seq):04d}")
        appt = Appointment(
            appointment_ref=ref, practice_id=clinic.practice_id, patient_ref=patient_ref,
            status=status, start_utc=slot.start_utc, end_utc=slot.end_utc,
            department_id=slot.department_id, provider_id=slot.provider_id,
            location_id=slot.location_id, visit_type_ids=slot.visit_type_ids,
            provider_display=clinic.provider_display.get(slot.provider_id, slot.provider_id),
            location_display=clinic.location_display.get(slot.location_id, slot.location_id),
            correlation_ref=corr)
        clinic.appointments[ref] = appt
        return appt

    def _visible(self, appt: Appointment) -> Appointment:
        """Correlation is readable only where the profile says so (A of v1r5 4.3)."""
        return appt if self._caps.can_read_correlation else replace(appt, correlation_ref=None)


def _mutate(appt: Appointment, fieldname: str) -> Appointment:
    later = datetime(2099, 1, 1, tzinfo=UTC)
    if fieldname == "patient":
        return replace(appt, patient_ref=appt.patient_ref + "-X")
    if fieldname == "practice":
        return replace(appt, practice_id=appt.practice_id + "-X")
    if fieldname == "department":
        return replace(appt, department_id=appt.department_id + "-X")
    if fieldname == "provider":
        return replace(appt, provider_id=appt.provider_id + "-X")
    if fieldname == "location":
        return replace(appt, location_id=appt.location_id + "-X")
    if fieldname == "visit_type":
        return replace(appt, visit_type_ids=("VT-OTHER",))
    if fieldname == "start":
        return replace(appt, start_utc=later)
    if fieldname == "end":
        return replace(appt, end_utc=later)
    raise ValueError(fieldname)
