"""Connected booking P1 (VBC): the athenahealth Preview probe runner.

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
- read_open_slots:   GET https://{PREVIEW_HOST}/v1/{preview_practice_id}/appointments/open
        ?departmentid=..&appointmenttypeid=..&startdate=MM/DD/YYYY&enddate=MM/DD/YYYY
        &limit=PAGE_SIZE&offset=k*PAGE_SIZE
        reply {"appointments": [row, ...], "next": <non-null while more pages exist>}
        (P1b CP-A2 P-1: path and page key aligned with EV-X1 p1; row fields still unverified)
- list_patient_appointments (P1b CP-A2 P-2, read-only; path per EV-X1 p5):
        GET https://{PREVIEW_HOST}/v1/{preview_practice_id}/patients/{patient_id}/appointments
        ?startdate=..&enddate=..&showcancelled=true&showpast=true&limit=PAGE_SIZE&offset=..
        reply {"appointments": [row, ...], "next": ...}; a page naming a non-allowlisted patient
        is refused (`ProbeRefused("PATIENT")`), not recorded, and ends the read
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

P1b CP-A2 additions (plan `claude_p1b-cpa2-plan-v1r3-2026-12-29.md` section 3):
- P-3: an id placed after `appointments/` must not be a word in `RESERVED_PATH_WORDS` (any case):
  `read_appointment`, the booking slot id and the cancel result id are refused ("ID") before any
  request; reconciliation skips such a slot.
- P-4: `ProbeRunner(..., observer=...)`: `_record` calls `observer(response)` FIRST, then writes its
  own masked line, so the observer sees exactly the responses the runner accepts for recording. An
  exception the observer raises propagates; for a GET this happens before any ledger append of
  that call. `observer=None` leaves behaviour unchanged.
- P-5: `read_patient` refuses ("PATIENT") and does not record a reply naming a non-allowlisted
  patient, like the appointment reads.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import json
import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import ClassVar, Final

import httpx

__all__ = [
    "CANCEL_INTENT_KIND", "CANCEL_OUTCOMES", "CANCEL_RESULT_KIND", "CANCEL_STATES",
    "UNCERTAIN_CANCEL_STATES", "ID_PATTERN", "MARKER_PATTERN", "MASKED_ID_KEYS",
    "MASKED_ID_VALUE", "MAX_PAGES", "MAX_WINDOW_DAYS", "NOTE_KEYS", "OUTCOMES", "SEND_PARAM",
    "PAGE_SIZE", "PREVIEW_HOST", "READBACK_KEYS", "REDACTED_KEYS", "REDACTED_VALUE",
    "RESERVED_PATH_WORDS",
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

#: Words that may not be used as an id after `appointments/` (P-3): `appointments/open` is the
#: open-slot path and `booked` / `changed` are documented feeds. Compared case-insensitively.
RESERVED_PATH_WORDS: Final = frozenset({"open", "booked", "changed"})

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

#: CP-K (plan cpk v1r2 3.1): the producer-owned correlation marker, the one booking parameter
#: that carries it, and the note keys whose values are private in every shareable output
#: (compared case-insensitively at any depth). NOTE_KEYS is a privacy set kept separate from
#: REDACTED_KEYS so the gate's READ_FIELDS stays disjoint from the redacted keys.
MARKER_PATTERN: Final = re.compile(r"\Ahfk-[0-9a-f]{24}\Z")
SEND_PARAM: Final = "bookingnote"
NOTE_KEYS: Final = frozenset({"bookingnote"})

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
    "MISMATCH", "LEDGER", "CANCEL_UNKNOWN", "MARKER",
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
    #: CP-K: the marker the booking sent, or None. Deliberately NOT a dataclass field: the
    #: ledger line of an unmarked record stays byte-identical (`asdict` of the ten fields) and
    #: the key is written only when a marker exists. Set via `_with_marker`.
    correlation_marker: ClassVar[str | None] = None


def _with_marker(record: ProvenanceRecord, marker: str | None) -> ProvenanceRecord:
    if marker is not None:
        object.__setattr__(record, "correlation_marker", marker)
    return record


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
    #: CP-K: a producer-generated marker sent as `SEND_PARAM`; None sends today's form.
    correlation_marker: str | None = None


_INTENT_KIND: Final = "intent"
_RESULT_KIND: Final = "result"
_RECORD_FIELDS: Final = tuple(f.name for f in dataclasses.fields(ProvenanceRecord))
_MARKER_KEY: Final = "correlation_marker"


@dataclass
class _LedgerView:
    """One parse of the ledger file. First intent / first result per operation wins."""

    intents: dict[str, ProvenanceRecord] = field(default_factory=dict)
    results: dict[str, tuple[str | None, str]] = field(default_factory=dict)
    cancel_intents: set[str] = field(default_factory=set)
    cancel_results: dict[str, str] = field(default_factory=dict)

    def cancel_state(self, operation_id: str) -> str | None:
        if operation_id in self.cancel_results:
            return self.cancel_results[operation_id]
        if operation_id in self.cancel_intents:
            return "CANCEL_PENDING"
        return None

    def uncertain_cancels(self) -> set[str]:
        ops = self.cancel_intents | set(self.cancel_results)
        return {op for op in ops if self.cancel_state(op) in UNCERTAIN_CANCEL_STATES}

    def open_ops(self) -> list[str]:
        return [op for op in self.intents if op not in self.results]

    def result_unknown_ops(self) -> list[str]:
        return [op for op, (_, out) in self.results.items() if out == "RESULT_UNKNOWN"]


def _str_field(entry: Mapping[str, object], key: str) -> str:
    value = entry.get(key)
    if not isinstance(value, str):
        raise ValueError(f"ledger entry field {key!r} is not a string")
    return value


def _parse_ledger(text: str) -> _LedgerView:
    """Strict parse: any malformed line raises ValueError (an unreadable ledger is never
    treated as empty, so it can never lift a hold)."""
    view = _LedgerView()
    for line in text.splitlines():
        if not line.strip():
            continue
        entry = json.loads(line)
        if not isinstance(entry, dict):
            raise ValueError("ledger line is not a JSON object")
        kind = entry.get("kind")
        op = _str_field(entry, "operation_id")
        if kind == _INTENT_KIND:
            record = ProvenanceRecord(**{name: _str_field(entry, name) for name in _RECORD_FIELDS})
            if _MARKER_KEY in entry:  # optional, but strict when present (null is malformed)
                marker = entry[_MARKER_KEY]
                if not isinstance(marker, str) or MARKER_PATTERN.fullmatch(marker) is None:
                    raise ValueError("ledger intent correlation_marker is malformed")
                _with_marker(record, marker)
            view.intents.setdefault(op, record)
        elif kind == _RESULT_KIND:
            appt = entry.get("appointment_id")
            if appt is not None and not isinstance(appt, str):
                raise ValueError("ledger result appointment_id is not a string")
            outcome = _str_field(entry, "outcome")
            if outcome not in OUTCOMES:
                raise ValueError("ledger result outcome is unknown")
            view.results.setdefault(op, (appt, outcome))
        elif kind == CANCEL_INTENT_KIND:
            _str_field(entry, "appointment_id")
            view.cancel_intents.add(op)
        elif kind == CANCEL_RESULT_KIND:
            outcome = _str_field(entry, "outcome")
            if outcome not in CANCEL_OUTCOMES:
                raise ValueError("ledger cancel outcome is unknown")
            view.cancel_results[op] = outcome
        else:
            raise ValueError("ledger line has an unknown kind")
    return view


class ProvenanceLedger:
    """PRIVATE write-ahead JSONL ledger (raw ids); every append is flushed and fsynced."""

    def __init__(self, path: Path, *, fsync: Callable[[int], None] = os.fsync) -> None:
        self._path = path
        self._fsync = fsync

    def _append(self, entry: Mapping[str, object]) -> None:
        line = (json.dumps(entry, sort_keys=True) + "\n").encode("utf-8")
        created = not self._path.exists()
        with open(self._path, "ab") as handle:
            handle.write(line)
            handle.flush()
            self._fsync(handle.fileno())
        if created:
            dir_fd = os.open(self._path.parent, os.O_RDONLY)
            try:
                self._fsync(dir_fd)
            finally:
                os.close(dir_fd)

    def _view(self) -> _LedgerView:
        if not self._path.exists():
            return _LedgerView()
        return _parse_ledger(self._path.read_text(encoding="utf-8"))

    def append_intent(self, record: ProvenanceRecord) -> None:
        entry: dict[str, object] = {"kind": _INTENT_KIND, **dataclasses.asdict(record)}
        if record.correlation_marker is not None:
            entry[_MARKER_KEY] = record.correlation_marker
        self._append(entry)

    def append_result(self, operation_id: str, appointment_id: str | None, outcome: str) -> None:
        if outcome not in OUTCOMES:
            raise ValueError(f"unknown outcome {outcome!r}")
        if (outcome == "RESULT_UNKNOWN") != (appointment_id is None):
            raise ValueError("RESULT_UNKNOWN carries no appointment id; other outcomes need one")
        self._append({"kind": _RESULT_KIND, "operation_id": operation_id,
                      "appointment_id": appointment_id, "outcome": outcome})

    def find(self, operation_id: str) -> tuple[ProvenanceRecord, str | None] | None:
        """The record and its result appointment id, or None if unknown."""
        view = self._view()
        record = view.intents.get(operation_id)
        if record is None:
            return None
        result = view.results.get(operation_id)
        return record, (result[0] if result is not None else None)

    def outcome(self, operation_id: str) -> str | None:
        """The result outcome (one of `OUTCOMES`), or None while the record is open."""
        result = self._view().results.get(operation_id)
        return result[1] if result is not None else None

    def open_records(self) -> list[ProvenanceRecord]:
        """Booking intents without a result (cancel entries are never open records)."""
        view = self._view()
        return [view.intents[op] for op in view.open_ops()]

    def append_cancel_intent(self, operation_id: str, appointment_id: str) -> None:
        """Append and fsync a `CANCEL_INTENT_KIND` line; raises (OSError) on failure."""
        self._append({"kind": CANCEL_INTENT_KIND, "operation_id": operation_id,
                      "appointment_id": appointment_id})

    def append_cancel_result(self, operation_id: str, outcome: str) -> None:
        """Append and fsync a `CANCEL_RESULT_KIND` line (outcome in `CANCEL_OUTCOMES`)."""
        if outcome not in CANCEL_OUTCOMES:
            raise ValueError(f"unknown cancel outcome {outcome!r}")
        self._append({"kind": CANCEL_RESULT_KIND, "operation_id": operation_id,
                      "outcome": outcome})

    def cancel_state(self, operation_id: str) -> str | None:
        """None, or one of `CANCEL_STATES`; never alters the booking `find` / `outcome`."""
        return self._view().cancel_state(operation_id)


def _parse_body(response: httpx.Response) -> tuple[bool, object]:
    """(True, parsed JSON) or (False, raw text) for an unparseable body."""
    try:
        return True, response.json()
    except ValueError:
        return False, response.text


def _patient_ids_in(body: object) -> list[object]:
    """Every value under a "patientid" key (any key case, any depth)."""
    found: list[object] = []
    if isinstance(body, dict):
        for key, value in body.items():
            if isinstance(key, str) and key.lower() == "patientid":
                found.append(value)
            found.extend(_patient_ids_in(value))
    elif isinstance(body, list):
        for item in body:
            found.extend(_patient_ids_in(item))
    return found


class ProbeRunner:
    def __init__(self, config: ProbeConfig, client: httpx.Client, ledger: ProvenanceLedger, *,
                 observer: Callable[[httpx.Response], None] | None = None) -> None:
        self._config = config
        self._client = client
        self._ledger = ledger
        self._observer = observer
        #: Operations whose cancellation is uncertain in THIS process (step 7), whatever the
        #: ledger file reads.
        self._uncertain_cancels: set[str] = set()
        #: Bookings whose result could not be persisted after the PUT (held in this process).
        self._unresolved_bookings: set[str] = set()

    # ------------------------------------------------------------ checks

    def _check_target(self) -> str:
        """Host and practice checks; returns the practice id used in every request path."""
        cfg = self._config
        if cfg.host != PREVIEW_HOST:
            raise ProbeRefused("HOST")
        self._check_id(cfg.practice_id)
        self._check_id(cfg.preview_practice_id)
        if cfg.practice_id != cfg.preview_practice_id:
            raise ProbeRefused("PRACTICE")
        return cfg.preview_practice_id

    @staticmethod
    def _check_id(value: object) -> str:
        if not isinstance(value, str) or ID_PATTERN.fullmatch(value) is None:
            raise ProbeRefused("ID")
        return value

    @classmethod
    def _check_appointment_id(cls, value: object) -> str:
        """`_check_id` plus P-3: not a reserved path word."""
        checked = cls._check_id(value)
        if checked.lower() in RESERVED_PATH_WORDS:
            raise ProbeRefused("ID")
        return checked

    def _check_patient(self, patient_id: str) -> str:
        self._check_id(patient_id)
        if patient_id not in self._config.patient_allowlist:
            raise ProbeRefused("PATIENT")
        return patient_id

    def _check_write_gate(self) -> None:
        if not self._config.writes:
            raise ProbeRefused("READ_ONLY")
        if self._config.write_exception != WRITE_EXCEPTION_VALUE:
            raise ProbeRefused("WRITE_EXCEPTION")

    def _view(self) -> _LedgerView:
        try:
            return self._ledger._view()
        except (OSError, ValueError) as exc:
            raise ProbeRefused("LEDGER") from exc

    def _url(self, practice: str, *segments: str) -> str:
        return "/".join((f"https://{PREVIEW_HOST}/v1/{practice}", *segments))

    # ------------------------------------------------------------ shareable record

    def _mask_string(self, text: str) -> str:
        ids = sorted((i for i in self._config.patient_allowlist if i), key=len, reverse=True)
        for patient_id in ids:
            text = text.replace(patient_id, MASKED_ID_VALUE)
        return text

    def _mask(self, value: object) -> object:
        if isinstance(value, dict):
            masked: dict[str, object] = {}
            for key, item in value.items():
                lowered = key.lower() if isinstance(key, str) else ""
                out_key = self._mask_string(str(key))
                if lowered in REDACTED_KEYS or lowered in NOTE_KEYS:
                    masked[out_key] = REDACTED_VALUE
                elif lowered in MASKED_ID_KEYS:
                    masked[out_key] = MASKED_ID_VALUE
                else:
                    masked[out_key] = self._mask(item)
            return masked
        if isinstance(value, list):
            return [self._mask(item) for item in value]
        if isinstance(value, str):
            return self._mask_string(value)
        return value

    def _record(self, method: str, url: str, response: httpx.Response, body: object) -> None:
        if self._observer is not None:
            self._observer(response)
        entry = {"method": method, "url": self._mask_string(url), "status": response.status_code,
                 "body": self._mask(body)}
        with open(self._config.record_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")

    # ------------------------------------------------------------ reads

    # Every request is sent with follow_redirects=False whatever the injected client's policy
    # (review 68b10df8 R1): the target checks bind the ACTUAL requests, so a 3xx is never followed
    # off the Preview host/practice. A redirected read raises on raise_for_status; a redirected
    # booking or cancel PUT is an uncertain write (RESULT_UNKNOWN / CANCEL_UNKNOWN), never resent.

    def _get(self, url: str, params: Mapping[str, str] | None = None) -> httpx.Response:
        return self._client.get(url, params=params, follow_redirects=False)

    def _put(self, url: str, data: Mapping[str, str] | None = None) -> httpx.Response:
        return self._client.put(url, data=data, follow_redirects=False)

    def read_patient(self, patient_id: str) -> object:
        """GET patients/{patient_id}; allowlisted, `ID_PATTERN` id only; records masked."""
        practice = self._check_target()
        self._check_patient(patient_id)
        url = self._url(practice, "patients", patient_id)
        response = self._get(url)
        _, body = _parse_body(response)
        self._check_patient_scope(body)
        self._record("GET", url, response, body)
        response.raise_for_status()
        return body

    def _check_patient_scope(self, body: object) -> None:
        """Refuse ("PATIENT") a reply naming any patient outside the allowlist (any depth)."""
        allow = self._config.patient_allowlist
        if any(not isinstance(p, str) or p not in allow for p in _patient_ids_in(body)):
            raise ProbeRefused("PATIENT")

    def read_open_slots(
        self, department_id: str, start_date: date, end_date: date, *, appointment_type_id: str
    ) -> list[Mapping[str, object]]:
        """Paged GET appointments/open within the window and page bounds (P-1)."""
        practice = self._check_target()
        self._check_id(department_id)
        self._check_id(appointment_type_id)
        self._check_window(start_date, end_date)
        url = self._url(practice, "appointments", "open")
        return self._paged(url, {
            "departmentid": department_id,
            "appointmenttypeid": appointment_type_id,
            "startdate": start_date.strftime("%m/%d/%Y"),
            "enddate": end_date.strftime("%m/%d/%Y"),
        }, patient_scope=False)

    def list_patient_appointments(
        self, patient_id: str, start_date: date, end_date: date
    ) -> list[Mapping[str, object]]:
        """Paged GET patients/{patient_id}/appointments (P-2, read-only); every page is
        patient-scope checked before it is recorded."""
        practice = self._check_target()
        self._check_patient(patient_id)
        self._check_window(start_date, end_date)
        url = self._url(practice, "patients", patient_id, "appointments")
        return self._paged(url, {
            "startdate": start_date.strftime("%m/%d/%Y"),
            "enddate": end_date.strftime("%m/%d/%Y"),
            "showcancelled": "true",
            "showpast": "true",
        }, patient_scope=True)

    @staticmethod
    def _check_window(start_date: date, end_date: date) -> None:
        if start_date > end_date or (end_date - start_date).days > MAX_WINDOW_DAYS:
            raise ProbeRefused("WINDOW")

    def _paged(self, url: str, query: Mapping[str, str], *,
               patient_scope: bool) -> list[Mapping[str, object]]:
        rows: list[Mapping[str, object]] = []
        for page in range(MAX_PAGES):
            params = {**query, "limit": str(PAGE_SIZE), "offset": str(page * PAGE_SIZE)}
            response = self._get(url, params)
            _, body = _parse_body(response)
            if patient_scope:
                self._check_patient_scope(body)
            self._record("GET", str(response.request.url), response, body)
            response.raise_for_status()
            if not isinstance(body, dict) or not isinstance(body.get("appointments"), list):
                raise ValueError("page is not {'appointments': [...], 'next': ...}")
            items: list[object] = body["appointments"]
            if len(items) > PAGE_SIZE:
                raise ProbeRefused("PAGE_SIZE")
            for row in items:
                if not isinstance(row, dict):
                    raise ValueError("page row is not an object")
                rows.append(row)
            # The server "next" value is only a more-pages signal; it is never followed.
            if body.get("next") is None:
                return rows
        raise ProbeRefused("PAGE_LIMIT")

    def _fetch_appointment(
        self, practice: str, appointment_id: str
    ) -> tuple[httpx.Response, object]:
        """GET appointments/{id}; a reply naming a non-allowlisted patient is refused
        ("PATIENT") and not recorded; anything else is recorded masked."""
        url = self._url(practice, "appointments", self._check_appointment_id(appointment_id))
        response = self._get(url)
        _, body = _parse_body(response)
        self._check_patient_scope(body)
        self._record("GET", url, response, body)
        return response, body

    def read_appointment(self, appointment_id: str) -> object:
        """GET appointments/{appointment_id}; refuses a reply for a non-allowlisted patient."""
        practice = self._check_target()
        self._check_appointment_id(appointment_id)
        response, body = self._fetch_appointment(practice, appointment_id)
        response.raise_for_status()
        return body

    def _read_back(self, practice: str, appointment_id: str) -> Mapping[str, object]:
        """The single read-back row, or ProbeRefused("READBACK") when unreadable."""
        try:
            response, body = self._fetch_appointment(practice, appointment_id)
        except httpx.HTTPError as exc:
            raise ProbeRefused("READBACK") from exc
        if (response.status_code != 200 or not isinstance(body, list) or len(body) != 1
                or not isinstance(body[0], dict)):
            raise ProbeRefused("READBACK")
        row: dict[str, object] = body[0]
        return row

    def _matches(self, record: ProvenanceRecord, appointment_id: str,
                 row: Mapping[str, object]) -> bool:
        cfg = self._config
        if record.host != cfg.host or record.practice_id != cfg.practice_id:
            return False
        for attribute, key in READBACK_KEYS.items():
            expected = (appointment_id if attribute == "appointment_id"
                        else getattr(record, attribute))
            value = row.get(key)
            if not isinstance(value, str) or value != expected:
                return False
        day, start = row.get("date"), row.get("starttime")
        if not isinstance(day, str) or not isinstance(start, str):
            return False
        return f"{day} {start}" == record.expected_start

    # ------------------------------------------------------------ reconciliation

    def reconcile_open(self) -> int:
        """Reconcile every open ledger record that can be linked; returns the count reconciled.

        A RESULT_UNKNOWN record is not open and is never read back or converted here."""
        if not self._config.slot_ref_becomes_appointment_ref:
            return 0  # slot id and appointment id are distinct: nothing can be linked.
        open_records = [
            rec for rec in self._ledger.open_records()
            if rec.operation_id not in self._unresolved_bookings
        ]
        if not open_records:
            return 0
        practice = self._check_target()
        count = 0
        for record in open_records:
            if (ID_PATTERN.fullmatch(record.slot_id) is None
                    or record.slot_id.lower() in RESERVED_PATH_WORDS):
                continue
            # C4 capability: the ONLY place slot id == appointment id is assumed.
            try:
                row = self._read_back(practice, record.slot_id)
            except ProbeRefused:
                continue
            if self._matches(record, record.slot_id, row):
                self._ledger.append_result(record.operation_id, record.slot_id, "RECONCILED")
                count += 1
        return count

    def _held_by_unknown_or_uncertain(self, view: _LedgerView) -> bool:
        return bool(view.result_unknown_ops() or view.uncertain_cancels()
                    or self._uncertain_cancels or self._unresolved_bookings)

    # ------------------------------------------------------------ writes

    def book(self, probe: BookProbe) -> str:
        """Write-ahead record, then the booking PUT; returns the reply's appointment id.

        Refused ("UNRECONCILED") with no request and no intent while any RESULT_UNKNOWN record,
        open record or uncertain cancellation (CANCEL_PENDING / CANCEL_UNKNOWN) is held."""
        self._check_write_gate()
        practice = self._check_target()
        self._check_id(probe.department_id)
        self._check_appointment_id(probe.slot_id)
        self._check_id(probe.appointment_type_id)
        self._check_patient(probe.patient_id)
        if not isinstance(probe.operation_id, str) or not probe.operation_id:
            raise ProbeRefused("ID")
        marker = probe.correlation_marker
        if marker is not None and (not isinstance(marker, str)
                                   or MARKER_PATTERN.fullmatch(marker) is None):
            raise ProbeRefused("MARKER")
        view = self._view()
        if probe.operation_id in view.intents:
            raise ProbeRefused("ID")  # an operation id is never reused
        if self._held_by_unknown_or_uncertain(view):
            raise ProbeRefused("UNRECONCILED")
        if view.open_ops():
            self.reconcile_open()
            if self._view().open_ops():
                raise ProbeRefused("UNRECONCILED")
        cfg = self._config
        record = ProvenanceRecord(
            operation_id=probe.operation_id, host=cfg.host, practice_id=cfg.practice_id,
            department_id=probe.department_id, patient_id=probe.patient_id,
            slot_id=probe.slot_id, expected_start=probe.expected_start,
            provider_id=probe.provider_id, appointment_type_id=probe.appointment_type_id,
            expected_status=probe.expected_status,
        )
        _with_marker(record, marker)
        try:
            self._ledger.append_intent(record)
        except Exception as exc:
            raise ProbeRefused("LEDGER") from exc
        url = self._url(practice, "appointments", probe.slot_id)
        form = {"patientid": probe.patient_id, "departmentid": probe.department_id,
                "appointmenttypeid": probe.appointment_type_id}
        if marker is not None:
            form[SEND_PARAM] = marker
        response: httpx.Response | None
        try:
            response = self._put(url, data=form)
        except httpx.HTTPError:
            response = None  # lost reply: an appointment may or may not exist
        body: object = None
        appointment_id: str | None = None
        if response is not None:
            parsed, body = _parse_body(response)
            if (parsed and response.status_code == 200 and isinstance(body, list)
                    and len(body) == 1 and isinstance(body[0], dict)):
                candidate = body[0].get("appointmentid")
                if isinstance(candidate, str) and ID_PATTERN.fullmatch(candidate) is not None:
                    appointment_id = candidate
        outcome = "BOOKED" if appointment_id is not None else "RESULT_UNKNOWN"
        try:
            self._ledger.append_result(probe.operation_id, appointment_id, outcome)
        except Exception as exc:
            self._unresolved_bookings.add(probe.operation_id)
            if response is not None:
                with contextlib.suppress(OSError):
                    self._record("PUT", url, response, body)
            raise ProbeRefused("LEDGER") from exc
        if response is not None:
            self._record("PUT", url, response, body)
        if appointment_id is None:
            raise ProbeRefused("RESULT_UNKNOWN")
        return appointment_id

    def cancel(self, operation_id: str) -> None:
        """Gate, record and hold checks, read-back GET, full match, durable cancel intent
        (append + fsync), cancel PUT, cancel result. See the module docstring's cancellation
        durability transition; an uncertain result raises ProbeRefused("CANCEL_UNKNOWN")."""
        # (1) write gate, before anything else.
        self._check_write_gate()
        practice = self._check_target()
        # (2) record checks, then hold checks.
        view = self._view()
        record = view.intents.get(operation_id)
        if record is None:
            raise ProbeRefused("NO_RECORD")
        result = view.results.get(operation_id)
        appointment_id = result[0] if result is not None else None
        if appointment_id is None:
            raise ProbeRefused("NO_RESULT")
        if (view.open_ops() or view.uncertain_cancels() or self._uncertain_cancels
                or self._unresolved_bookings):
            raise ProbeRefused("UNRECONCILED")
        if view.cancel_state(operation_id) is not None:
            # Already conclusively CANCELLED: the record no longer describes a live booking.
            raise ProbeRefused("MISMATCH")
        self._check_appointment_id(appointment_id)
        # (3) independent read-back of the RESULT appointment id; full match required.
        row = self._read_back(practice, appointment_id)
        if not self._matches(record, appointment_id, row):
            raise ProbeRefused("MISMATCH")
        # (4) durable cancel intent; no PUT unless it has returned.
        try:
            self._ledger.append_cancel_intent(operation_id, appointment_id)
        except Exception as exc:
            raise ProbeRefused("LEDGER") from exc
        # From here on the operation is held in memory until a CANCELLED result is durable.
        self._uncertain_cancels.add(operation_id)
        # (5) the cancel PUT, to the result appointment id only.
        url = self._url(practice, "appointments", appointment_id, "cancel")
        response: httpx.Response | None
        try:
            response = self._put(url)
        except httpx.HTTPError:
            response = None
        body: object = None
        outcome = "CANCEL_UNKNOWN"
        if response is not None:
            parsed, body = _parse_body(response)
            if (parsed and response.status_code == 200 and isinstance(body, dict)
                    and body.get("status") == "cancelled"):
                outcome = "CANCELLED"
        # (6) durable cancel result; (7) its failure is CANCEL_UNKNOWN, held, never retried.
        try:
            self._ledger.append_cancel_result(operation_id, outcome)
        except Exception as exc:
            if response is not None:
                with contextlib.suppress(OSError):
                    self._record("PUT", url, response, body)
            raise ProbeRefused("CANCEL_UNKNOWN") from exc
        if outcome == "CANCELLED":
            self._uncertain_cancels.discard(operation_id)
        if response is not None:
            self._record("PUT", url, response, body)
        if outcome != "CANCELLED":
            raise ProbeRefused("CANCEL_UNKNOWN")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m haloflow.m05.vbc_probe")
    parser.add_argument("--host", default=PREVIEW_HOST)
    parser.add_argument("--practice-id", required=True)
    parser.add_argument("--preview-practice-id", required=True)
    parser.add_argument("--patient", action="append", default=[],
                        help="synthetic allowlisted patient id (repeatable)")
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--record", type=Path, required=True)
    parser.add_argument("--writes", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("read-patient").add_argument("patient_id")
    slots = sub.add_parser("read-open-slots")
    slots.add_argument("department_id")
    slots.add_argument("start_date", type=date.fromisoformat)
    slots.add_argument("end_date", type=date.fromisoformat)
    slots.add_argument("--appointment-type-id", required=True)
    plist = sub.add_parser("list-patient-appointments")
    plist.add_argument("patient_id")
    plist.add_argument("start_date", type=date.fromisoformat)
    plist.add_argument("end_date", type=date.fromisoformat)
    sub.add_parser("read-appointment").add_argument("appointment_id")
    sub.add_parser("reconcile")
    book = sub.add_parser("book")
    for name in ("operation_id", "department_id", "patient_id", "slot_id", "expected_start",
                 "provider_id", "appointment_type_id", "expected_status"):
        book.add_argument(f"--{name.replace('_', '-')}", dest=name, required=True)
    sub.add_parser("cancel").add_argument("operation_id")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    config = ProbeConfig(
        host=args.host, practice_id=args.practice_id,
        preview_practice_id=args.preview_practice_id,
        patient_allowlist=frozenset(args.patient), ledger_path=args.ledger,
        record_path=args.record, writes=args.writes,
        write_exception=os.environ.get(WRITE_EXCEPTION_ENV),
    )
    with httpx.Client(timeout=30.0, follow_redirects=False) as client:
        runner = ProbeRunner(config, client, ProvenanceLedger(config.ledger_path))
        try:
            if args.command == "read-patient":
                runner.read_patient(args.patient_id)
                print("recorded")
            elif args.command == "read-open-slots":
                rows = runner.read_open_slots(args.department_id, args.start_date, args.end_date,
                                              appointment_type_id=args.appointment_type_id)
                print(f"{len(rows)} open slots recorded")
            elif args.command == "list-patient-appointments":
                rows = runner.list_patient_appointments(args.patient_id, args.start_date,
                                                        args.end_date)
                print(f"{len(rows)} patient appointments recorded")
            elif args.command == "read-appointment":
                runner.read_appointment(args.appointment_id)
                print("recorded")
            elif args.command == "reconcile":
                print(f"{runner.reconcile_open()} reconciled")
            elif args.command == "book":
                probe = BookProbe(
                    operation_id=args.operation_id, department_id=args.department_id,
                    patient_id=args.patient_id, slot_id=args.slot_id,
                    expected_start=args.expected_start, provider_id=args.provider_id,
                    appointment_type_id=args.appointment_type_id,
                    expected_status=args.expected_status,
                )
                print(f"booked {runner.book(probe)}")
            else:
                runner.cancel(args.operation_id)
                print("cancelled")
        except ProbeRefused as refused:
            print(f"refused: {refused.reason}", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
