"""Connected booking P1b (VBC) Unit A: the `CapabilityEvidence` gate. RED SKELETON.

Governing: `claude_p1b-plan-v1r3-2026-12-29.md` section 3 (CP-A), design v1r3 section C4 and the
efficiency disposition C2 (2026-12-23). Pure: no I/O, no network, no `haloflow.ehr` import.

Inputs (plan 3.2, 3.3, 3.5):
- the typed observation record (`RECORD_SCHEMA`, written by the CP-A2 producer); patient ids in
  it are per-run keyed pseudonyms (`ptok:` + 32 hex), never raw ids;
- the evidence file (`SCHEMA`), whose capability claims reference record observations by role;
- a `TrustedRun` (run id, record digest, evidence digest) taken from the producer and builder
  stdout recorded in the checkpoint record, never from the evidence file;
- the trusted export index (export page id -> sha256 of the captured page).

Checks follow plan 3.4 in order: type, then format, then vocabulary, then bound; strict JSON
everywhere (UTF-8, no duplicate keys, no NaN/Infinity). Error mappings are validated before
capabilities. A capability is enabled only by a CONFIRMED claim whose predicate holds over
observations of a `provider`-mode run; every read-back used as proof must preserve the booking's
attributes and active state. A CONFIRMED claim whose predicate fails refuses the whole file.
The correlation capabilities are deferred (plan 3.0 I5): they are accepted only as NOT_PROBED and
are never enabled here; their marker contract is a separate, later review.
Classification collects every matching mapping: exactly one kind classifies, anything else is
GENERIC. Mappings never change `conflict_signal`. Every refusal is `EvidenceRefused(code)` with a
fixed code (`REFUSAL_CODES`).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from haloflow.m05.vb_contract import BookRawKind, Capabilities
from haloflow.m05.vbc_probe import PREVIEW_HOST

__all__ = [
    "ATTRS", "CAPABILITY_ROLES", "DEFERRED_CAPABILITIES", "MAX_EVIDENCE_BYTES", "MAX_MAPPINGS",
    "MAX_RECORD_BYTES", "MAX_RECORD_LINES", "OPERATIONS", "PREVIEW_HOST", "PRODUCER",
    "RECORD_SCHEMA", "REFUSAL_CODES", "SCHEMA", "CapabilityEvidence", "ErrorMapping",
    "EvidenceRefused", "TrustedRun", "classify_book_error", "load_evidence",
]

SCHEMA: Final = "haloflow.vbc.capability_evidence/3"
RECORD_SCHEMA: Final = "haloflow.vbc.observations/1"
PRODUCER: Final = "haloflow.m05.vbc_evidence_run/1"
MAX_EVIDENCE_BYTES: Final = 1_048_576
MAX_RECORD_BYTES: Final = 8_388_608
MAX_RECORD_LINES: Final = 10_000
MAX_MAPPINGS: Final = 64

OPERATIONS: Final = frozenset({"read_patient", "read_open_slots", "read_appointment",
                               "list_patient_appointments", "book", "cancel"})
#: The booking attributes every proving read-back must preserve (plan 3.0 I1).
ATTRS: Final = ("patientid", "departmentid", "providerid", "appointmenttypeid", "date",
                "starttime")
ACTIVE: Final = "f"
#: The roles each enableable capability needs (plan 3.3). `supports_hold` is never enabled.
CAPABILITY_ROLES: Final[Mapping[str, frozenset[str]]] = {
    "slot_ref_becomes_appointment_ref": frozenset({"book", "readback"}),
    "conflict_signal": frozenset({"first_book", "second_book", "readback"}),
}
#: Known but not enableable at CP-A: only NOT_PROBED (no references) is accepted (plan 3.0 I5).
DEFERRED_CAPABILITIES: Final = frozenset({"can_send_correlation", "can_read_correlation"})
RESULTS: Final = frozenset({"CONFIRMED", "NOT_CONFIRMED", "NOT_PROBED"})
OUTCOMES: Final = frozenset({"RESPONSE", "REFUSED", "TRANSPORT_ERROR"})
MAPPING_KINDS: Final = {"OCCUPIED": BookRawKind.OCCUPIED, "VALIDATION": BookRawKind.VALIDATION}

REFUSAL_CODES: Final = (
    "ABSENT", "FILE_DIGEST", "RECORD_DIGEST", "MALFORMED", "SCHEMA", "RUN_ID", "HOST", "PRACTICE",
    "RECORD", "TARGET", "MAPPING", "EXPORT_PAGE", "LINE_RANGE", "LINE_DIGEST",
    "MAPPING_OBSERVATION", "MAPPING_CONFLICT", "UNKNOWN_CAPABILITY", "DUPLICATE_CAPABILITY",
    "BAD_RESULT", "DEFERRED", "ROLES", "OBSERVATION",
)


class EvidenceRefused(Exception):
    """Construction refused. Carries a fixed code only (no file content)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class TrustedRun:
    """From the producer/builder stdout in the checkpoint record, never from the file."""

    run_id: str
    record_sha256: str
    evidence_sha256: str


@dataclass(frozen=True)
class ErrorMapping:
    kind: BookRawKind
    status: int
    field: str
    equals: str


@dataclass(frozen=True)
class CapabilityEvidence:
    run_id: str
    practice_id: str
    mode: str
    enabled: frozenset[str]
    mappings: tuple[ErrorMapping, ...]

    def proven(self, name: str) -> bool:
        raise NotImplementedError("CP-A red skeleton")

    def capabilities(self) -> Capabilities:
        raise NotImplementedError("CP-A red skeleton")


def load_evidence(file_bytes: bytes | None, record_bytes: bytes, *, trusted: TrustedRun,
                  practice_id: str, export_index: Mapping[str, str]) -> CapabilityEvidence:
    """Verify an evidence file against its record; see the module docstring and plan 3.4."""
    raise NotImplementedError("CP-A red skeleton")


def classify_book_error(status: object, body: object,
                        evidence: CapabilityEvidence) -> BookRawKind:
    """A non-success booking reply: GENERIC unless the matching mappings agree on one kind."""
    raise NotImplementedError("CP-A red skeleton")
