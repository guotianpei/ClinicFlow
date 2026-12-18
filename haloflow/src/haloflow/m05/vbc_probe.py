"""Connected booking P1 (VBC): the athenahealth Preview probe runner. RED SKELETON.

Governing: `claude_connected-booking-p1-design-v1r3-2026-12-18.md` section C5 (C4 for the
`slot_ref_becomes_appointment_ref` capability). Run as `python -m haloflow.m05.vbc_probe`.

- Enforced targets: config host == `PREVIEW_HOST`; config practice == the configured Preview
  practice; patient ids in the synthetic allowlist. Every request target is built by the runner
  itself from ids that fullmatch `ID_PATTERN`; there is no caller-supplied resource or URL, and a
  server-supplied "next" link is never followed. Anything else is refused (`ProbeRefused`) before
  any request.
- Bounds: `read_open_slots` sends `limit=PAGE_SIZE` on every page and at most `MAX_PAGES` requests.
  A reply that still offers a next page after `MAX_PAGES` pages is refused with
  `ProbeRefused("PAGE_LIMIT")` (no truncated result is returned); a page with more than
  `PAGE_SIZE` rows is refused with `ProbeRefused("PAGE_SIZE")`. Date window:
  `start_date <= end_date` and `(end_date - start_date).days <= MAX_WINDOW_DAYS`, else
  `ProbeRefused("WINDOW")` before any request.
- Read-only by default. Every response is recorded in the SHAREABLE record file (JSONL at
  `record_path`, one object per response: {"method", "url", "status", "body"}) after:
  (1) every key in `REDACTED_KEYS` is replaced by `REDACTED_VALUE`, at any depth, any key case;
  (2) every key in `MASKED_ID_KEYS` is replaced by `MASKED_ID_VALUE`, at any depth, any key case;
  (3) every occurrence of an allowlisted patient id in any string, including the recorded "url",
  is replaced by `MASKED_ID_VALUE`. The shareable record contains no allowlisted patient id.
- The PRIVATE provenance ledger (`ledger_path`) keeps raw ids: it is what reconciliation and
  cancel read back against, and it is never masked.
- Write mode only with `writes=True` and `write_exception == WRITE_EXCEPTION_VALUE` (from the
  `--writes` flag and `VBC_PREVIEW_WRITE_EXCEPTION`). This write gate is the FIRST check of BOTH
  write entry points, `book` and `cancel`: `writes` False is refused `ProbeRefused("READ_ONLY")`;
  `writes` True with a missing, empty or different exception is refused
  `ProbeRefused("WRITE_EXCEPTION")`; either refusal comes before ANY request (for cancel, not even
  the read-back GET) and leaves the ledger byte-identical.
- Write-ahead provenance: before each write a `ProvenanceRecord` is appended to the JSONL ledger
  and fsynced. If that fails, no request is sent. The ledger RESULT of a booking is the
  appointment id returned by the booking reply, never the slot id. A reply without exactly one
  valid appointment id records outcome "RESULT_UNKNOWN" with no appointment id; `book` raises
  `ProbeRefused("RESULT_UNKNOWN")` and the operation is held (it can never be cancelled).
  "RESULT_UNKNOWN" is raised ONLY for that original ambiguous reply.
- Unresolved-write hold: an ambiguous reply is not proof that no appointment was created. While
  the ledger holds ANY outstanding RESULT_UNKNOWN record, ANY open (unreconciled) record, or ANY
  uncertain cancellation (`cancel_state` "CANCEL_PENDING" or "CANCEL_UNKNOWN"), every new booking
  (a `book` of any probe) is refused with `ProbeRefused("UNRECONCILED")` before any request and
  before any new intent is appended; the held provenance stays in the ledger unchanged. The hold
  is read from the ledger, so it survives restart, and it does not depend on
  `slot_ref_becomes_appointment_ref`: a RESULT_UNKNOWN record has a result, so it is never
  "open", `reconcile_open` never reads it back, and nothing in the runner converts it. There is
  no automatic resolution and no operator override; it is resolved by a human outside the
  runner. Read-only calls stay available while held. A conclusive BOOKED result does not hold,
  and neither does a conclusive CANCELLED cancellation.
- Cleanup exception (the ONLY write allowed while held): while the outstanding holds are
  RESULT_UNKNOWN records only, a `cancel` of a DIFFERENT, conclusively BOOKED record (result
  appointment id present, no cancel entry) is allowed, subject to the same write gate, the same
  durable cancellation intent and the same complete independent read-back match as any cancel.
  It never clears, converts or alters a held record (its ledger lines stay byte-identical, it
  stays RESULT_UNKNOWN) and later new bookings stay refused "UNRECONCILED". Cancelling the
  RESULT_UNKNOWN record itself is refused `ProbeRefused("NO_RESULT")` (it has no result
  appointment id) with no request. While any open record or any uncertain cancellation is
  outstanding (alone, or together with RESULT_UNKNOWN holds: the presence of a RESULT_UNKNOWN
  hold never lifts another hold), every cancel of a record that passes the record checks is
  refused `ProbeRefused("UNRECONCILED")` before any request (not even the read-back GET, and
  cancel never reconciles an open record first, whatever `slot_ref_becomes_appointment_ref`
  says) and the ledger stays byte-identical.
- Restart: every record without a result is reconciled before any new booking. Slot id and
  appointment id are DISTINCT identifiers. Only when `slot_ref_becomes_appointment_ref` is True
  (a capability gated on P1b evidence, default False) may reconciliation read back
  `appointments/{slot_id}`; this is the ONLY place the runner assumes slot id == appointment id.
  With the capability False an open record cannot be linked to an appointment: no request is
  sent, it stays open, and every new booking is refused (`ProbeRefused("UNRECONCILED")`).
- Cancel: only for a ledger record with a result appointment id whose independent read-back of
  `appointments/{result appointment id}` matches EVERY recorded attribute plus that appointment
  id; the cancel goes to the result appointment id only. Otherwise refused and held for review.
- Cancellation durability transition (SYNTHETIC contract; a cancellation is recorded in its own
  ledger entries and NEVER overwrites or reuses the booking intent/result: `find` and `outcome`
  keep returning the original booking record, result appointment id and "BOOKED"). In order:
  (1) write gate ("READ_ONLY" / "WRITE_EXCEPTION"), no request;
  (2) record checks: unknown operation "NO_RECORD"; no result appointment id (open or
      RESULT_UNKNOWN) "NO_RESULT"; then hold checks ("UNRECONCILED", see above); no request;
  (3) the read-back GET `appointments/{result appointment id}` (it MAY and does precede the
      intent; the ledger is unchanged at the time of the GET); any difference is refused
      "MISMATCH" and an unreadable read-back "READBACK", both with no PUT and no cancel entry;
  (4) append a durable CANCEL INTENT line `{"kind": CANCEL_INTENT_KIND, "operation_id",
      "appointment_id"}` and fsync it; if the append or the fsync fails the cancel is refused
      `ProbeRefused("LEDGER")` and NO cancel PUT is sent (never "CANCELLED");
  (5) the cancel PUT, sent only after (4) has returned;
  (6) append and fsync a CANCEL RESULT line `{"kind": CANCEL_RESULT_KIND, "operation_id",
      "outcome"}`: "CANCELLED" only for HTTP 200 with a JSON object body whose "status" is
      "cancelled"; any other reply (non-200, unparseable body, other shape) or a transport
      error (lost response: connect error, timeout) records "CANCEL_UNKNOWN" and raises
      `ProbeRefused("CANCEL_UNKNOWN")`. The result line is fsynced BEFORE `cancel` returns
      (success) and before it raises "CANCEL_UNKNOWN" (inconclusive reply);
  (7) result persistence failure after the PUT (the append or the fsync of (6) raises): the
      cancel request has already happened, so `cancel` raises `ProbeRefused("CANCEL_UNKNOWN")`
      whatever the reply was (never a success return, never a claim of durable completion),
      sends NO second PUT, and the runner keeps that operation as CANCEL_UNKNOWN IN MEMORY for
      the rest of its life: in the same process it holds exactly like a recorded uncertain
      cancellation (every new booking and every cancel refused "UNRECONCILED", `reconcile_open`
      sends nothing), even if the ledger file happens to read otherwise. Recovery after restart
      relies on the durable intent of (4): with no result line on disk the state is
      "CANCEL_PENDING" (held, never resent); if a result line did reach the disk its outcome is
      read as written. No exact on-disk state is promised after a failed fsync. The original
      booking record, result appointment id and "BOOKED" outcome are never altered.
  `ProvenanceLedger.cancel_state(op)` is None (no cancel entry), "CANCEL_PENDING" (intent without
  result, e.g. a crash between (4) and (6)), "CANCELLED" or "CANCEL_UNKNOWN". PENDING and UNKNOWN
  are uncertain cancellations: unresolved writes that hold (above), are never treated as
  confirmed, and are never resent: `reconcile_open` sends no request for them and changes
  nothing, and a repeated cancel of that operation is refused "UNRECONCILED" with no request.

SYNTHETIC transport/normalization contract. The HTTP shapes below are the P1a safety shell's
synthetic contract, exercised only against `httpx.MockTransport` in the red tests. They are NOT
athenahealth provider facts: paths, field names, status codes, date formats, pagination shape and
whether a booked appointment keeps the open-slot id are all unverified. The real provider mapping
is gated on P1b evidence (exported reference pages plus read-only probe records) and is frozen
separately; nothing here may be cited as provider evidence.
- read_patient:      GET https://{PREVIEW_HOST}/v1/{preview_practice_id}/patients/{patient_id}
- read_open_slots:   GET https://{PREVIEW_HOST}/v1/{preview_practice_id}/openslots
        ?departmentid=..&startdate=MM/DD/YYYY&enddate=MM/DD/YYYY&limit=PAGE_SIZE&offset=k*PAGE_SIZE
        reply {"slots": [row, ...], "next": <non-null while more pages exist>}
- read_appointment:  GET https://{PREVIEW_HOST}/v1/{preview_practice_id}/appointments/{appt_id}
        reply [{"appointmentid", "departmentid", "patientid", "providerid", "appointmenttypeid",
        "date" (MM/DD/YYYY), "starttime" (HH:MM), "appointmentstatus"}]; a reply whose patientid
        is outside the allowlist is refused (`ProbeRefused("PATIENT")`) and not recorded.
- book:   PUT https://{PREVIEW_HOST}/v1/{preview_practice_id}/appointments/{slot_id}
        (form: patientid, departmentid, appointmenttypeid); reply [{"appointmentid": <appt id>}]
- cancel: PUT https://{PREVIEW_HOST}/v1/{preview_practice_id}/appointments/{appt_id}/cancel
Read-back comparison (`READBACK_KEYS`): host and practice_id against the runner's target;
expected_start against "{date} {starttime}"; "appointment_id" is the ledger RESULT appointment id
(from the booking reply) compared against appointmentid. The slot id is not a read-back key.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Final

import httpx

__all__ = [
    "CANCEL_INTENT_KIND", "CANCEL_OUTCOMES", "CANCEL_RESULT_KIND", "CANCEL_STATES",
    "UNCERTAIN_CANCEL_STATES", "ID_PATTERN", "MASKED_ID_KEYS", "MASKED_ID_VALUE", "MAX_PAGES",
    "MAX_WINDOW_DAYS", "OUTCOMES",
    "PAGE_SIZE", "PREVIEW_HOST", "READBACK_KEYS", "REDACTED_KEYS", "REDACTED_VALUE",
    "REFUSAL_REASONS", "WRITE_EXCEPTION_ENV", "WRITE_EXCEPTION_VALUE", "BookProbe", "ProbeConfig",
    "ProbeRefused", "ProbeRunner", "ProvenanceLedger", "ProvenanceRecord", "main",
]

PREVIEW_HOST: Final = "api.preview.platform.athenahealth.com"
MAX_PAGES: Final = 10
PAGE_SIZE: Final = 100
MAX_WINDOW_DAYS: Final = 14
WRITE_EXCEPTION_ENV: Final = "VBC_PREVIEW_WRITE_EXCEPTION"
WRITE_EXCEPTION_VALUE: Final = "OD-2026-12-18"

#: Every id placed in a request path or query (patient, department, slot, appointment, practice)
#: must fullmatch this pattern; anything else is refused with reason "ID" before any request.
ID_PATTERN: Final = re.compile(r"\A[A-Za-z0-9-]{1,64}\Z")

#: Patient-identifying keys (names, dob, phone, address), matched case-insensitively at any depth.
REDACTED_KEYS: Final = frozenset({
    "firstname", "lastname", "middlename", "preferredname", "name", "dob",
    "homephone", "mobilephone", "workphone", "phone",
    "address1", "address2", "address", "city", "zip",
})
REDACTED_VALUE: Final = "[REDACTED]"

#: Patient-id keys masked per OD-A2 in the shareable record, case-insensitively at any depth.
MASKED_ID_KEYS: Final = frozenset({"patientid", "patient_id", "enterpriseid"})
MASKED_ID_VALUE: Final = "[MASKED]"

#: Record attribute -> read-back key (see the module docstring for host, practice and start).
#: "appointment_id" is the ledger RESULT appointment id, not a `ProvenanceRecord` field.
READBACK_KEYS: Final[Mapping[str, str]] = {
    "department_id": "departmentid",
    "patient_id": "patientid",
    "provider_id": "providerid",
    "appointment_type_id": "appointmenttypeid",
    "expected_status": "appointmentstatus",
    "appointment_id": "appointmentid",
}

#: `ProbeRefused.reason` values.
REFUSAL_REASONS: Final = frozenset({
    "HOST", "PRACTICE", "PATIENT", "ID", "WINDOW", "PAGE_LIMIT", "PAGE_SIZE", "READ_ONLY",
    "WRITE_EXCEPTION", "UNRECONCILED", "RESULT_UNKNOWN", "NO_RECORD", "NO_RESULT", "READBACK",
    "MISMATCH", "LEDGER", "CANCEL_UNKNOWN",
})

#: Ledger result outcomes of a BOOKING (a cancellation never writes a booking result).
OUTCOMES: Final = frozenset({"BOOKED", "RESULT_UNKNOWN", "RECONCILED"})

#: Ledger entry kinds of the cancellation transition (separate from the booking entries).
CANCEL_INTENT_KIND: Final = "cancel_intent"
CANCEL_RESULT_KIND: Final = "cancel_result"
#: Outcomes a cancel RESULT line may carry.
CANCEL_OUTCOMES: Final = frozenset({"CANCELLED", "CANCEL_UNKNOWN"})
#: `ProvenanceLedger.cancel_state` values (None when the operation has no cancel entry).
CANCEL_STATES: Final = frozenset({"CANCEL_PENDING", "CANCELLED", "CANCEL_UNKNOWN"})
#: Cancel states that are unresolved writes (they hold new bookings and every cancel).
UNCERTAIN_CANCEL_STATES: Final = frozenset({"CANCEL_PENDING", "CANCEL_UNKNOWN"})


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
    #: C4 capability, gated on P1b evidence. Default False: slot id and appointment id are
    #: distinct and an open record cannot be linked to an appointment on restart.
    slot_ref_becomes_appointment_ref: bool = False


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
    """PRIVATE write-ahead JSONL ledger (raw ids); every append is flushed and fsynced."""

    def __init__(self, path: Path, *, fsync: Callable[[int], None] = os.fsync) -> None:
        raise NotImplementedError("VBC skeleton")

    def append_intent(self, record: ProvenanceRecord) -> None:
        raise NotImplementedError("VBC skeleton")

    def append_result(self, operation_id: str, appointment_id: str | None, outcome: str) -> None:
        raise NotImplementedError("VBC skeleton")

    def find(self, operation_id: str) -> tuple[ProvenanceRecord, str | None] | None:
        """The record and its result appointment id, or None if unknown."""
        raise NotImplementedError("VBC skeleton")

    def outcome(self, operation_id: str) -> str | None:
        """The result outcome (one of `OUTCOMES`), or None while the record is open."""
        raise NotImplementedError("VBC skeleton")

    def open_records(self) -> list[ProvenanceRecord]:
        """Booking intents without a result (cancel entries are never open records)."""
        raise NotImplementedError("VBC skeleton")

    def append_cancel_intent(self, operation_id: str, appointment_id: str) -> None:
        """Append and fsync a `CANCEL_INTENT_KIND` line; raises (OSError) on failure."""
        raise NotImplementedError("VBC skeleton")

    def append_cancel_result(self, operation_id: str, outcome: str) -> None:
        """Append and fsync a `CANCEL_RESULT_KIND` line (outcome in `CANCEL_OUTCOMES`)."""
        raise NotImplementedError("VBC skeleton")

    def cancel_state(self, operation_id: str) -> str | None:
        """None, or one of `CANCEL_STATES`; never alters the booking `find` / `outcome`."""
        raise NotImplementedError("VBC skeleton")


class ProbeRunner:
    def __init__(self, config: ProbeConfig, client: httpx.Client, ledger: ProvenanceLedger) -> None:
        raise NotImplementedError("VBC skeleton")

    def read_patient(self, patient_id: str) -> object:
        """GET patients/{patient_id}; allowlisted, `ID_PATTERN` id only; records masked."""
        raise NotImplementedError("VBC skeleton")

    def read_open_slots(
        self, department_id: str, start_date: date, end_date: date
    ) -> list[Mapping[str, object]]:
        """Paged GET openslots within the window and page bounds; returns all rows in order."""
        raise NotImplementedError("VBC skeleton")

    def read_appointment(self, appointment_id: str) -> object:
        """GET appointments/{appointment_id}; refuses a reply for a non-allowlisted patient."""
        raise NotImplementedError("VBC skeleton")

    def reconcile_open(self) -> int:
        """Reconcile every open ledger record that can be linked; returns the count reconciled.

        A RESULT_UNKNOWN record is not open and is never read back or converted here."""
        raise NotImplementedError("VBC skeleton")

    def book(self, probe: BookProbe) -> str:
        """Write-ahead record, then the booking PUT; returns the reply's appointment id.

        Refused ("UNRECONCILED") with no request and no intent while any RESULT_UNKNOWN record,
        open record or uncertain cancellation (CANCEL_PENDING / CANCEL_UNKNOWN) is held."""
        raise NotImplementedError("VBC skeleton")

    def cancel(self, operation_id: str) -> None:
        """Gate, record and hold checks, read-back GET, full match, durable cancel intent
        (append + fsync), cancel PUT, cancel result. See the module docstring's cancellation
        durability transition; an uncertain result raises ProbeRefused("CANCEL_UNKNOWN")."""
        raise NotImplementedError("VBC skeleton")


def main(argv: Sequence[str] | None = None) -> int:
    raise NotImplementedError("VBC skeleton")
