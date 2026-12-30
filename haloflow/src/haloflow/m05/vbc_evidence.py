"""Connected booking P1b (VBC) Unit A: the `CapabilityEvidence` gate. RED SKELETON.

Governing: `claude_p1b-plan-v1r0-2026-12-29.md` section 3 (CP-A), design v1r3 section C4 and the
efficiency disposition C2 (2026-12-23). Pure: no I/O, no network, no `haloflow.ehr` import.

The athenahealth scheduling adapter can only be constructed from a `CapabilityEvidence` built by
`load_evidence`. The gate:

- refuses (`EvidenceRefused(code)`) an absent, malformed, digest-mismatched or run-id-mismatched
  evidence file, a wrong host or practice, an unknown or duplicated capability row, and a row whose
  record line is out of range or does not hash to its recorded digest. The expected file sha256 and
  run id come from the probe run's own output, never from the file itself;
- sets every capability without a CONFIRMED row whose source is a probe observation to False (or
  "generic" for `conflict_signal`). Documentation provenance never switches a capability on;
- defaults `slot_ref_becomes_appointment_ref` to False and `supports_hold` to False (R20);
- classifies an HTTP 4xx reply as `BookRawKind.GENERIC` unless a CONFIRMED probe row proves the
  exact (status, body "error" text) shape for VALIDATION or OCCUPIED.

File interface (schema `SCHEMA`): a UTF-8 JSON object
  {"schema", "run_id", "environment_host", "practice_id", "record_sha256", "rows": [
     {"capability", "source", "probe_row", "record_line", "line_sha256", "result", "limits"}]}
`record_line` is 1-based into the redacted probe record (JSONL, one response per line: {"method",
"url", "status", "body"}); `line_sha256` is the sha256 of that line's bytes without its newline.

Refusal codes, checked in this order (the first failing check wins):
  ABSENT (no file bytes); FILE_DIGEST (sha256 of the file bytes != expected); MALFORMED (not UTF-8
  JSON object, a missing or extra key, a wrong type); SCHEMA; RUN_ID (file run id != expected);
  HOST (!= PREVIEW_HOST); PRACTICE (!= the configured practice); RECORD_DIGEST (sha256 of the
  record bytes != `record_sha256`, or a record line that is not a JSON object); then per row in
  file order: BAD_ROW (source or result not in the vocabulary, record_line not an int);
  UNKNOWN_CAPABILITY (not in CAPABILITY_NAMES + SHAPE_NAMES); DUPLICATE_CAPABILITY; LINE_RANGE
  (record_line outside 1..number of record lines); LINE_DIGEST.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from haloflow.m05.vb_contract import BookRawKind, Capabilities
from haloflow.m05.vbc_probe import PREVIEW_HOST

__all__ = [
    "CAPABILITY_NAMES", "CONFIRMED", "NOT_CONFIRMED", "NOT_PROBED", "PREVIEW_HOST",
    "REFUSAL_CODES", "RESULTS",
    "SCHEMA", "SHAPE_NAMES", "SOURCES", "CapabilityEvidence", "EvidenceRefused", "EvidenceRow",
    "classify_http_error", "load_evidence",
]

SCHEMA: Final = "haloflow.vbc.capability_evidence/1"

#: The four C4 capability flags that evidence can switch on (`supports_hold` never: R20).
CAPABILITY_NAMES: Final = (
    "slot_ref_becomes_appointment_ref",
    "can_send_correlation",
    "can_read_correlation",
    "conflict_signal",
)
#: Error shapes that evidence can prove; every other 4xx stays GENERIC.
SHAPE_NAMES: Final = ("error_shape_validation", "error_shape_occupied")

CONFIRMED: Final = "CONFIRMED"
NOT_CONFIRMED: Final = "NOT_CONFIRMED"
NOT_PROBED: Final = "NOT_PROBED"
RESULTS: Final = (CONFIRMED, NOT_CONFIRMED, NOT_PROBED)
#: "probe" rows cite a probe observation; "export" rows cite a documentation page only.
SOURCES: Final = ("probe", "export")
REFUSAL_CODES: Final = (
    "ABSENT", "FILE_DIGEST", "MALFORMED", "SCHEMA", "RUN_ID", "HOST", "PRACTICE",
    "RECORD_DIGEST", "BAD_ROW", "UNKNOWN_CAPABILITY", "DUPLICATE_CAPABILITY", "LINE_RANGE",
    "LINE_DIGEST",
)


class EvidenceRefused(Exception):
    """Construction refused. Carries a fixed code only (no file content)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class EvidenceRow:
    capability: str
    source: Literal["probe", "export"]
    probe_row: str
    record_line: int
    line_sha256: str
    result: Literal["CONFIRMED", "NOT_CONFIRMED", "NOT_PROBED"]
    limits: str


@dataclass(frozen=True)
class CapabilityEvidence:
    run_id: str
    environment_host: str
    practice_id: str
    record_sha256: str
    rows: tuple[EvidenceRow, ...]
    #: the parsed record lines, 1-based index i at position i - 1
    record: tuple[dict[str, object], ...]

    def proven(self, name: str) -> bool:
        """True only for a CONFIRMED row with source "probe"."""
        raise NotImplementedError("CP-A red skeleton")

    def capabilities(self) -> Capabilities:
        raise NotImplementedError("CP-A red skeleton")


def load_evidence(file_bytes: bytes | None, *, expected_sha256: str, expected_run_id: str,
                  practice_id: str, record_bytes: bytes) -> CapabilityEvidence:
    """Parse and verify an evidence file; see the module docstring for every refusal."""
    raise NotImplementedError("CP-A red skeleton")


def classify_http_error(status: int, body: bytes, evidence: CapabilityEvidence) -> BookRawKind:
    """Map a non-success booking reply. 4xx is GENERIC unless a proven shape matches exactly."""
    raise NotImplementedError("CP-A red skeleton")
