"""Connected booking P1b (VBC) Unit A: the `CapabilityEvidence` gate. RED SKELETON.

Governing: `claude_p1b-plan-v1r1-2026-12-29.md` section 3 (CP-A), design v1r3 section C4 and the
efficiency disposition C2 (2026-12-23). Pure: no I/O, no network, no `haloflow.ehr` import.

Inputs (plan 3.2, 3.3, 3.5):
- the typed observation record (`haloflow.vbc.observations/1`, written by the CP-A2 producer);
- the evidence file (`SCHEMA`), whose capability claims reference record observations by role;
- a `TrustedRun` (run id, record digest, evidence digest) taken from the producer and builder
  stdout recorded in the checkpoint record, never from the evidence file;
- the trusted export index (export page id -> sha256 of the exported file).

A capability is enabled only by a CONFIRMED claim whose predicate holds over observations of a
`provider`-mode run. A CONFIRMED claim whose predicate fails refuses the whole file. Error
mappings are separate: documented (export) or probed provenance; they never change
`conflict_signal`. Every refusal is `EvidenceRefused(code)` with a fixed code (`REFUSAL_CODES`,
in check order).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from haloflow.m05.vb_contract import BookRawKind, Capabilities
from haloflow.m05.vbc_probe import PREVIEW_HOST

__all__ = [
    "CAPABILITY_ROLES", "MAX_EVIDENCE_BYTES", "MAX_RECORD_BYTES", "MAX_RECORD_LINES", "MAX_ROWS",
    "OPERATIONS", "PREVIEW_HOST", "PRODUCER", "RECORD_SCHEMA", "REFUSAL_CODES", "SCHEMA",
    "CapabilityEvidence", "ErrorMapping", "EvidenceRefused", "TrustedRun",
    "classify_book_error", "load_evidence",
]

SCHEMA: Final = "haloflow.vbc.capability_evidence/2"
RECORD_SCHEMA: Final = "haloflow.vbc.observations/1"
PRODUCER: Final = "haloflow.m05.vbc_evidence_run/1"
MAX_EVIDENCE_BYTES: Final = 1 << 20
MAX_RECORD_BYTES: Final = 8 << 20
MAX_RECORD_LINES: Final = 10000
MAX_ROWS: Final = 64

OPERATIONS: Final = frozenset({"read_patient", "read_open_slots", "read_appointment",
                               "list_patient_appointments", "book", "cancel"})
#: The roles each enableable capability needs (plan 3.3). `supports_hold` is never enabled.
CAPABILITY_ROLES: Final[Mapping[str, frozenset[str]]] = {
    "slot_ref_becomes_appointment_ref": frozenset({"book", "readback"}),
    "can_send_correlation": frozenset({"book", "readback"}),
    "can_read_correlation": frozenset({"book", "readback", "list"}),
    "conflict_signal": frozenset({"first_book", "second_book", "readback"}),
}
RESULTS: Final = frozenset({"CONFIRMED", "NOT_CONFIRMED", "NOT_PROBED"})
MAPPING_KINDS: Final = {"OCCUPIED": BookRawKind.OCCUPIED, "VALIDATION": BookRawKind.VALIDATION}

REFUSAL_CODES: Final = (
    "ABSENT", "FILE_DIGEST", "RECORD_DIGEST", "MALFORMED", "SCHEMA", "RUN_ID", "HOST", "PRACTICE",
    "RECORD", "UNKNOWN_CAPABILITY", "DUPLICATE_CAPABILITY", "BAD_RESULT", "LINE_RANGE",
    "LINE_DIGEST", "ROLES", "TARGET", "OBSERVATION", "MAPPING", "EXPORT_PAGE",
    "MAPPING_OBSERVATION", "MAPPING_CONFLICT",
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


def classify_book_error(status: int, body: bytes, evidence: CapabilityEvidence) -> BookRawKind:
    """A non-success booking reply: 4xx is GENERIC unless an exact proven mapping matches."""
    raise NotImplementedError("CP-A red skeleton")
