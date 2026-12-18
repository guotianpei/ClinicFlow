"""Connected booking P1 (VBC): the athenahealth Preview probe runner. RED SKELETON.

Governing: `claude_connected-booking-p1-design-v1r3-2026-12-18.md` section C5. Run as
`python -m haloflow.m05.vbc_probe`.

- Enforced targets: host == `PREVIEW_HOST`; practice == the configured Preview practice; patient
  ids in the synthetic allowlist. Anything else is refused (`ProbeRefused`) before any request.
- Bounds: `MAX_PAGES` x `PAGE_SIZE`; date window at most `MAX_WINDOW_DAYS`.
- Read-only by default. Raw responses are recorded (JSONL at `record_path`) with every key in
  `REDACTED_KEYS` redacted, at any depth, before writing.
- Write mode only with `writes=True` and `write_exception == WRITE_EXCEPTION_VALUE` (from the
  `--writes` flag and `VBC_PREVIEW_WRITE_EXCEPTION`).
- Write-ahead provenance: before each write a `ProvenanceRecord` is appended to the JSONL ledger
  and fsynced. If that fails, no request is sent. On restart, every record without a result is
  reconciled (read back) before any new write; if it cannot be reconciled, no new write.
- Cancel: only for a ledger record whose independent read-back matches EVERY recorded attribute
  plus the appointment id; otherwise refused and held for review.

HTTP shapes (pinned for the red tests):
- read: GET  https://{host}/v1/{practice_id}/{resource}
- book: PUT  https://{host}/v1/{practice_id}/appointments/{slot_id}
        (form: patientid, departmentid, appointmenttypeid); reply [{"appointmentid", ...}]
- read-back: GET https://{host}/v1/{practice_id}/appointments/{appointment_id}
        reply [{"appointmentid", "departmentid", "patientid", "providerid", "appointmenttypeid",
        "date" (MM/DD/YYYY), "starttime" (HH:MM), "appointmentstatus"}]
- cancel: PUT https://{host}/v1/{practice_id}/appointments/{appointment_id}/cancel
Read-back comparison (`READBACK_KEYS`): host and practice_id against the runner's target;
expected_start against "{date} {starttime}"; slot_id and appointment_id against appointmentid.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import httpx

__all__ = [
    "MAX_PAGES", "MAX_WINDOW_DAYS", "PAGE_SIZE", "PREVIEW_HOST", "READBACK_KEYS", "REDACTED_KEYS",
    "WRITE_EXCEPTION_ENV", "WRITE_EXCEPTION_VALUE", "BookProbe", "ProbeConfig", "ProbeRefused",
    "ProbeRunner", "ProvenanceLedger", "ProvenanceRecord", "main",
]

PREVIEW_HOST: Final = "api.preview.platform.athenahealth.com"
MAX_PAGES: Final = 10
PAGE_SIZE: Final = 100
MAX_WINDOW_DAYS: Final = 14
WRITE_EXCEPTION_ENV: Final = "VBC_PREVIEW_WRITE_EXCEPTION"
WRITE_EXCEPTION_VALUE: Final = "OD-2026-12-18"

#: Patient-identifying keys (names, dob, phone, address), matched case-insensitively at any depth.
REDACTED_KEYS: Final = frozenset({
    "firstname", "lastname", "middlename", "preferredname", "name", "dob",
    "homephone", "mobilephone", "workphone", "phone",
    "address1", "address2", "address", "city", "zip",
})

#: Record attribute -> read-back key (see the module docstring for host, practice and start).
READBACK_KEYS: Final[Mapping[str, str]] = {
    "department_id": "departmentid",
    "patient_id": "patientid",
    "provider_id": "providerid",
    "appointment_type_id": "appointmenttypeid",
    "expected_status": "appointmentstatus",
    "slot_id": "appointmentid",
    "appointment_id": "appointmentid",
}


class ProbeRefused(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class ProbeConfig:
    host: str
    practice_id: str
    preview_practice_id: str
    patient_allowlist: frozenset[str]
    ledger_path: Path
    record_path: Path
    writes: bool = False
    write_exception: str | None = None


@dataclass(frozen=True)
class ProvenanceRecord:
    operation_id: str
    host: str
    practice_id: str
    department_id: str
    patient_id: str
    slot_id: str
    expected_start: str  # "MM/DD/YYYY HH:MM"
    provider_id: str
    appointment_type_id: str
    expected_status: str


@dataclass(frozen=True)
class BookProbe:
    operation_id: str
    department_id: str
    patient_id: str
    slot_id: str
    expected_start: str
    provider_id: str
    appointment_type_id: str
    expected_status: str


class ProvenanceLedger:
    """Write-ahead JSONL ledger; every append is flushed and fsynced (`fsync` injectable)."""

    def __init__(self, path: Path, *, fsync: Callable[[int], None] = os.fsync) -> None:
        raise NotImplementedError("VBC skeleton")

    def append_intent(self, record: ProvenanceRecord) -> None:
        raise NotImplementedError("VBC skeleton")

    def append_result(self, operation_id: str, appointment_id: str | None, outcome: str) -> None:
        raise NotImplementedError("VBC skeleton")

    def find(self, operation_id: str) -> tuple[ProvenanceRecord, str | None] | None:
        """The record and its result appointment id, or None if unknown."""
        raise NotImplementedError("VBC skeleton")

    def open_records(self) -> list[ProvenanceRecord]:
        """Intents without a result."""
        raise NotImplementedError("VBC skeleton")


class ProbeRunner:
    def __init__(self, config: ProbeConfig, client: httpx.Client, ledger: ProvenanceLedger) -> None:
        raise NotImplementedError("VBC skeleton")

    def read(self, resource: str, *, patient_id: str | None = None) -> object:
        """Read-only GET; records the redacted raw response."""
        raise NotImplementedError("VBC skeleton")

    def reconcile_open(self) -> int:
        """Read back every open ledger record and record its result; returns the count."""
        raise NotImplementedError("VBC skeleton")

    def book(self, probe: BookProbe) -> str:
        """Write-ahead record, then the booking PUT; returns the appointment id."""
        raise NotImplementedError("VBC skeleton")

    def cancel(self, operation_id: str) -> None:
        """Cancel only on a full read-back match; else ProbeRefused (held for review)."""
        raise NotImplementedError("VBC skeleton")


def main(argv: Sequence[str] | None = None) -> int:
    raise NotImplementedError("VBC skeleton")
