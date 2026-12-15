"""Voice booking V1 (VB1): the EMR-neutral scheduling contract. SYNTHETIC ONLY.

Governing: consolidated package v1r5 section 3 plus the v1r6 delta (Codex ALIGN for CP0,
relay 20261206T044448Z). Typed Protocol and frozen result dataclasses; no I/O here.

Booking logic (`vb_booking`) depends only on this module and on `Capabilities` (R16): it never
imports a simulator or a vendor module (T31). Every call takes the clinic's `ClinicBinding`
and is clinic-scoped (R14). Vendor ids come only from the binding (R17).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Literal, Protocol, runtime_checkable

__all__ = [
    "Appointment", "BookRaw", "BookRawKind", "Candidate", "Capabilities", "ClinicBinding",
    "DepartmentBinding", "HoldRaw", "NotFound", "PatientCriteria", "SchedulingAdapter", "Slot",
    "SlotState", "SlotStateKind", "Unknown", "VisitBinding", "Window",
]


@dataclass(frozen=True)
class Capabilities:
    """Declared by each adapter; booking logic branches only on these (v1r5 section 4.1)."""

    slot_ref_becomes_appointment_ref: bool
    can_send_correlation: bool
    can_read_correlation: bool
    conflict_signal: Literal["distinct", "generic"]
    supports_hold: bool  # declared only; never used in V1 (R20)


@dataclass(frozen=True)
class DepartmentBinding:
    department_id: str
    time_zone: str  # IANA name; rules are evaluated in it (R6)


@dataclass(frozen=True)
class VisitBinding:
    visit_type_id: str  # internal id
    vendor_visit_type_id: str  # from the clinic binding only (R17)


@dataclass(frozen=True)
class ClinicBinding:
    clinic_id: str
    practice_id: str
    departments: tuple[DepartmentBinding, ...]
    visit_types: tuple[VisitBinding, ...]

    def department(self, department_id: str) -> DepartmentBinding | None:
        return next((d for d in self.departments if d.department_id == department_id), None)

    def visit(self, visit_type_id: str) -> VisitBinding | None:
        return next((v for v in self.visit_types if v.visit_type_id == visit_type_id), None)


@dataclass(frozen=True)
class Window:
    start_utc: datetime
    end_utc: datetime


@dataclass(frozen=True)
class PatientCriteria:
    phone: str | None = None
    name: str | None = None
    dob: str | None = None


@dataclass(frozen=True)
class Candidate:
    """A lookup hint only (R3); never a verified identity.

    `dob` (CP2, additive; Codex ALIGN 74ddd8a8): the date of birth the EMR's patient search
    returns with the record. A verification input only: never logged, never put in a response,
    never stored raw (the orchestrator stores only a session-bound digest of it)."""

    patient_ref: str
    verified: bool = False
    dob: str | None = None


@dataclass(frozen=True)
class Slot:
    slot_ref: str
    practice_id: str
    start_utc: datetime
    end_utc: datetime
    department_id: str
    provider_id: str
    location_id: str
    visit_type_ids: tuple[str, ...]


@dataclass(frozen=True)
class Appointment:
    """A read-back record. `practice_id` is the practice the record was READ FROM (v1r5 3.1)."""

    appointment_ref: str
    practice_id: str
    patient_ref: str
    status: Literal["active", "inactive"]
    start_utc: datetime
    end_utc: datetime
    department_id: str
    provider_id: str
    location_id: str
    visit_type_ids: tuple[str, ...]
    provider_display: str
    location_display: str
    correlation_ref: str | None


@dataclass(frozen=True)
class Unknown:
    """The adapter could not tell (failure, timeout, transport)."""

    reason: str = "unknown"


@dataclass(frozen=True)
class NotFound:
    pass


class SlotStateKind(Enum):
    OPEN = "OPEN"
    OCCUPIED = "OCCUPIED"
    NOT_FOUND = "NOT_FOUND"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class SlotState:
    kind: SlotStateKind
    appointment: Appointment | None = None  # set only for OCCUPIED


class BookRawKind(Enum):
    SUCCESS = "success"
    OCCUPIED = "occupied_slot_error"
    VALIDATION = "validation_error"
    GENERIC = "generic_error"
    TIMEOUT = "timeout_or_transport"


@dataclass(frozen=True)
class BookRaw:
    """The adapter's raw outcome; booking logic normalises it (v1r5 4.2)."""

    kind: BookRawKind
    appointment_ref: str | None = None  # set only for SUCCESS


@dataclass(frozen=True)
class HoldRaw:
    ok: bool


@runtime_checkable
class SchedulingAdapter(Protocol):
    def capabilities(self) -> Capabilities: ...

    async def search_patients(self, b: ClinicBinding,
                              criteria: PatientCriteria) -> list[Candidate] | Unknown: ...

    async def search_open_slots(self, b: ClinicBinding, visit: VisitBinding,
                                window: Window) -> list[Slot] | Unknown: ...

    async def read_slot(self, b: ClinicBinding, slot_ref: str) -> SlotState: ...

    async def book(self, b: ClinicBinding, slot_ref: str, patient_ref: str, visit: VisitBinding,
                   op_ref: str) -> BookRaw: ...
    # `op_ref` is exactly the operation's stored `m05_vb_operations.op_ref` (32 hex); tests key
    # the R4 contention seam on it (frozen in CP0 v1r2).

    async def get_appointment(self, b: ClinicBinding,
                              appointment_ref: str) -> Appointment | NotFound | Unknown: ...

    async def list_patient_appointments(self, b: ClinicBinding, patient_ref: str,
                                        window: Window) -> list[Appointment] | Unknown: ...

    async def hold(self, b: ClinicBinding, slot_ref: str) -> HoldRaw: ...  # never in V1

    async def release(self, b: ClinicBinding, slot_ref: str) -> HoldRaw: ...  # never in V1
