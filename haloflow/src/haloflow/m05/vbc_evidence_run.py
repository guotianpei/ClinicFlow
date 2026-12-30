"""Connected booking P1b (VBC) CP-A2: the evidence producer and builder. RED SKELETON.

Governing: `claude_p1b-cpa2-plan-v1r3-2026-12-29.md` (ALIGNED, Codex 810bd19d), sections 4 and 5;
plan `claude_p1b-plan-v1r4-2026-12-29.md` 3.0 I4, 3.1, 3.2. Run as
`python -m haloflow.m05.vbc_evidence_run {run,build}`.

Producer (`run`): composes the merged `ProbeRunner` (every host, practice, patient, write-gate,
ledger and bound check stays the runner's) with its own `httpx.Client` whose request and response
event hooks attribute every HTTP exchange from the ACTUAL request, plus the runner's recording
observer (P-4). It writes the typed record `RECORD_SCHEMA`: a `run_start` line, exactly one
observation per exchange that reached the transport (in send order), and one `run_end` line.
- Patient ids are per-run keyed pseudonyms (`ptok:` + 32 hex, HMAC-SHA256 with a 32-byte key held
  in memory only); every other transformed value is a keyed token of its original (`rtok:`),
  never a constant, so a transformation can never make two different originals equal (4.5).
- Exchange states and budget (4.3): finalize-prior on every request; a reserve of the longest
  fallback line plus the maximal footer before each send; step-entry admission (A0) and static
  checks (A1) before every `book` / `cancel`, so a write is never refused for budget or a static
  collision after its intent; a GET whose line does not fit stops the call before any ledger step.
- Step policy (4.2): after an uncertain write (`RESULT_UNKNOWN`, `CANCEL_UNKNOWN`, `LEDGER`) only
  read steps run; any other refusal ends the run. The footer is written exactly once.
- Stdout is exactly `RUN_ID <run_id>` and `RECORD_SHA256 <sha256>`.

Builder (`build`): turns the record plus the operator's claims into the evidence file, refuses
proofs that rest on transformed attributes (`REDACTED_PROOF`), verifies the file with the frozen
gate, publishes it without clobbering (temp file + `os.link`) and prints `EVIDENCE_SHA256`.

Mode is `provider` only when the producer created the client with the default transport to
`PREVIEW_HOST`; an injected transport always gives `fixture`, which the gate never lets enable a
capability. Correlation is never sent.
"""

from __future__ import annotations

import os  # noqa: F401  (patched by the CP-A2 tests)
import secrets  # noqa: F401  (patched by the CP-A2 tests)
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, TextIO

import httpx

from haloflow.m05 import vbc_evidence as gate

__all__ = [
    "FORM_KEYS", "MAX_RECORD_BYTES", "MAX_RECORD_LINES", "MAX_STEPS", "MAX_STEPS_BYTES",
    "PATH_WORDS", "PRODUCER", "RECORD_SCHEMA", "SCHEMA", "UNCERTAIN_WRITE_REASONS",
    "ProducerRefused", "RunConfig", "build", "main", "run",
]

PRODUCER: Final = gate.PRODUCER
RECORD_SCHEMA: Final = gate.RECORD_SCHEMA
SCHEMA: Final = gate.SCHEMA
MAX_RECORD_BYTES: Final = gate.MAX_RECORD_BYTES
MAX_RECORD_LINES: Final = gate.MAX_RECORD_LINES
MAX_STEPS_BYTES: Final = 65_536
MAX_STEPS: Final = 100
#: Keys of the booking form the runner sends; they reach the record as object keys (4.1).
FORM_KEYS: Final = ("patientid", "departmentid", "appointmenttypeid")
#: Fixed words of every request path the runner builds (4.1).
PATH_WORDS: Final = ("v1", "patients", "appointments", "open", "cancel")
#: Refusals after which the run continues read-only (4.2).
UNCERTAIN_WRITE_REASONS: Final = frozenset({"RESULT_UNKNOWN", "CANCEL_UNKNOWN", "LEDGER"})
READ_OPS: Final = frozenset({"read_patient", "read_open_slots", "list_patient_appointments",
                             "read_appointment"})
WRITE_OPS: Final = frozenset({"book", "cancel"})
PREFIXES: Final = ("ptok:", "rtok:")
#: The proof attributes the builder's REDACTED_PROOF guard inspects (4.5a).
PROOF_KEYS: Final = frozenset({*gate.ATTRS, "appointmentid", "appointmentstatus"})

_STEP_KEYS: Final[Mapping[str, tuple[str, ...]]] = {
    "read_patient": ("patient_id",),
    "read_open_slots": ("department_id", "appointment_type_id", "start_date", "end_date"),
    "list_patient_appointments": ("patient_id", "start_date", "end_date"),
    "read_appointment": ("appointment_id",),
    "book": ("operation_id", "department_id", "patient_id", "slot_id", "expected_start",
             "provider_id", "appointment_type_id", "expected_status"),
    "cancel": ("operation_id",),
    "reconcile": (),
}


class ProducerRefused(Exception):
    """A producer-side refusal with a fixed reason. Subclasses neither `ProbeRefused` nor
    `httpx.HTTPError`, so the runner's own handlers never swallow it (4.3)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class RunConfig:
    host: str
    practice_id: str
    preview_practice_id: str
    patient_allowlist: frozenset[str]
    ledger_path: Path
    runner_record_path: Path
    record_path: Path
    writes: bool = False
    write_exception: str | None = None
    slot_ref_becomes_appointment_ref: bool = False


@dataclass(frozen=True)
class _Step:
    op: str
    fields: Mapping[str, str]
    result_of: int | None = None


def run(config: RunConfig, steps_data: bytes, *, transport: httpx.BaseTransport | None = None,
        stdout: TextIO | None = None, stderr: TextIO | None = None) -> int:
    """Run the steps through the probe runner and write the typed record (plan 4.1-4.3)."""
    raise NotImplementedError("CP-A2 red skeleton")


def build(record_path: Path, claims_path: Path, evidence_path: Path, *, run_id: str,
          record_sha256: str, practice_id: str, export_index_paths: Sequence[Path] = (),
          stdout: TextIO | None = None, stderr: TextIO | None = None) -> int:
    """Build, verify and publish the evidence file (plan section 5)."""
    raise NotImplementedError("CP-A2 red skeleton")


def main(argv: Sequence[str] | None = None) -> int:
    raise NotImplementedError("CP-A2 red skeleton")


if __name__ == "__main__":
    raise SystemExit(main())
