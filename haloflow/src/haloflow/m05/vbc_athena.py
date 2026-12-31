"""P1b CP-B / CP-C: the athenahealth `SchedulingAdapter` over an injected httpx client.
SYNTHETIC / FIXTURES ONLY: no credentials, no default network client.

RED SKELETON. Interfaces only; construction raises NotImplementedError until green.

Governing: `claude_p1b-cpbc-plan-v1r4-2026-12-30.md` (Codex ALIGN 88f2a3fb):
- 2.2 `AthenaBinding` (reasons, providers, sites, provider displays);
- 2.3 construction only through `from_evidence` (CP-A `load_evidence` for the binding's practice;
  refusal propagates), zone observations, the private construction token, capability masking
  (CAP-1/2/3 and hold always False; only `conflict_signal` from evidence) and the method guard
  (the complete `ClinicBinding` by value, normalised);
- 2.4-2.6a the operation map, phone-only lookup, pagination and reconciliation contract;
- 2.8 / 2.8a the book data flow and what the slot-reference codec does (and does not) guarantee.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

import httpx

from haloflow.m05.vb_contract import (
    Appointment,
    BookRaw,
    Candidate,
    Capabilities,
    ClinicBinding,
    HoldRaw,
    NotFound,
    PatientCriteria,
    Slot,
    SlotState,
    Unknown,
    VisitBinding,
    Window,
)
from haloflow.m05.vbc_evidence import TrustedRun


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


class AthenaSchedulingAdapter:
    """The VB1 `SchedulingAdapter` for athenahealth (plan 2.3-2.8). Build with `from_evidence`."""

    def __init__(self, *, _token: object, **kwargs: object) -> None:
        raise NotImplementedError("CP-B red skeleton")

    @classmethod
    def from_evidence(cls, *, client: httpx.AsyncClient, clinic: ClinicBinding,
                      athena: AthenaBinding, evidence_bytes: bytes | None, record_bytes: bytes,
                      trusted: TrustedRun, export_index: Mapping[str, str],
                      department_zones: Mapping[str, str],
                      sink: ExclusionSink | None = None) -> AthenaSchedulingAdapter:
        raise NotImplementedError("CP-B red skeleton")

    def capabilities(self) -> Capabilities:
        raise NotImplementedError("CP-B red skeleton")

    async def search_patients(self, b: ClinicBinding,
                              criteria: PatientCriteria) -> list[Candidate] | Unknown:
        raise NotImplementedError("CP-B red skeleton")

    async def search_open_slots(self, b: ClinicBinding, visit: VisitBinding,
                                window: Window) -> list[Slot] | Unknown:
        raise NotImplementedError("CP-B red skeleton")

    async def read_slot(self, b: ClinicBinding, slot_ref: str) -> SlotState:
        raise NotImplementedError("CP-B red skeleton")

    async def book(self, b: ClinicBinding, slot_ref: str, patient_ref: str, visit: VisitBinding,
                   op_ref: str) -> BookRaw:
        raise NotImplementedError("CP-C red skeleton")

    async def get_appointment(self, b: ClinicBinding,
                              appointment_ref: str) -> Appointment | NotFound | Unknown:
        raise NotImplementedError("CP-B red skeleton")

    async def list_patient_appointments(self, b: ClinicBinding, patient_ref: str,
                                        window: Window) -> list[Appointment] | Unknown:
        raise NotImplementedError("CP-B red skeleton")

    async def hold(self, b: ClinicBinding, slot_ref: str) -> HoldRaw:
        raise NotImplementedError("CP-B red skeleton")

    async def release(self, b: ClinicBinding, slot_ref: str) -> HoldRaw:
        raise NotImplementedError("CP-B red skeleton")


__all__ = ["AthenaBinding", "AthenaSchedulingAdapter", "ConstructionRefused", "ExclusionSink",
           "NullSink"]
