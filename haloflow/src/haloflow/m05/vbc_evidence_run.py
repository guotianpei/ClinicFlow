"""Connected booking P1b (VBC) CP-A2: the evidence producer and builder.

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
capability.

Correlation (CP-K) is opt-in per booking step: `"correlate": true` makes the producer generate a
marker (`hfk-` + 24 hex), check it and the `bookingnote` key before any intent, and send it as
`bookingnote`. The operator can never supply a marker value. Only run-issued markers stay in clear
in the typed record; every other note value is tokenized, and the runner record redacts notes.
This is a synthetic evidence utility: live provider writes still need the write exception and the
separate CP-W authorizations, and using the staff-visible `bookingnote` field in production is an
owner decision (Q-1) before any runtime wiring.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Final, TextIO
from urllib.parse import parse_qsl

import httpx

from haloflow.m05 import vbc_evidence as gate
from haloflow.m05.vbc_probe import (
    ID_PATTERN,
    MARKER_PATTERN,
    MASKED_ID_KEYS,
    NOTE_KEYS,
    PREVIEW_HOST,
    REDACTED_KEYS,
    RESERVED_PATH_WORDS,
    SEND_PARAM,
    WRITE_EXCEPTION_ENV,
    BookProbe,
    ProbeConfig,
    ProbeRefused,
    ProbeRunner,
    ProvenanceLedger,
)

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
_DATE = re.compile(r"\A\d{4}-\d{2}-\d{2}\Z")
_SHA_LINE = re.compile(r"\A([0-9a-f]{64}) [ *](.+)\Z")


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
    #: CP-K: a `book` step marked `"correlate": true` sends a producer-generated marker.
    correlate: bool = False


#: CP-K marker length (prefix + 24 hex), for the marker-bearing admission reserve.
_MARKER_WIDTH: Final = 28


def _default_marker() -> str:
    return "hfk-" + secrets.token_hex(12)


# ---- strict JSON and canonical encoding ------------------------------------------------------


class _Strict(ValueError):
    pass


def _pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    out: dict[str, object] = {}
    for key, value in pairs:
        if key in out:
            raise _Strict("duplicate key")
        out[key] = value
    return out


def _no_constant(_: str) -> object:
    raise _Strict("non-finite constant")


def _strict_json(data: bytes) -> object:
    """UTF-8, no duplicate key at any depth, no NaN/Infinity; ValueError otherwise."""
    try:
        text = data.decode("utf-8")
        return json.loads(text, object_pairs_hook=_pairs, parse_constant=_no_constant)
    except (UnicodeDecodeError, RecursionError) as exc:
        raise _Strict("not strict JSON") from exc


def _canon(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---- steps (4.1) -----------------------------------------------------------------------------


def _parse_steps(data: bytes) -> list[_Step]:
    """Strict steps file; any structural failure raises ProducerRefused("STEPS")."""
    if len(data) > MAX_STEPS_BYTES:
        raise ProducerRefused("STEPS")
    try:
        doc = _strict_json(data)
    except ValueError:
        raise ProducerRefused("STEPS") from None
    if not isinstance(doc, dict) or set(doc) != {"v", "steps"}:
        raise ProducerRefused("STEPS")
    if type(doc["v"]) is not int or doc["v"] != 1 or not isinstance(doc["steps"], list):
        raise ProducerRefused("STEPS")
    raw_steps: list[object] = doc["steps"]
    if len(raw_steps) > MAX_STEPS:
        raise ProducerRefused("STEPS")
    steps: list[_Step] = []
    for index, raw in enumerate(raw_steps):
        if not isinstance(raw, dict) or not isinstance(raw.get("op"), str):
            raise ProducerRefused("STEPS")
        op = raw["op"]
        keys = _STEP_KEYS.get(op)
        correlate = False
        if keys is not None and op == "book" and "correlate" in raw:
            # CP-K 3.2: optional, exactly JSON true/false, book steps only
            if type(raw["correlate"]) is not bool:
                raise ProducerRefused("STEPS")
            correlate = raw["correlate"]
            raw = {k: v for k, v in raw.items() if k != "correlate"}
        if keys is None or set(raw) != {"op", *keys}:
            raise ProducerRefused("STEPS")
        fields: dict[str, str] = {}
        result_of: int | None = None
        for key in keys:
            value = raw[key]
            if op == "read_appointment" and isinstance(value, dict):
                ref = value.get("result_of")
                if set(value) != {"result_of"} or type(ref) is not int:
                    raise ProducerRefused("STEPS")
                if not 0 <= ref < index or steps[ref].op != "book":
                    raise ProducerRefused("STEPS")
                result_of = ref
                continue
            if not isinstance(value, str):
                raise ProducerRefused("STEPS")
            if key in ("start_date", "end_date"):
                if _DATE.fullmatch(value) is None:
                    raise ProducerRefused("STEPS")
                try:
                    date.fromisoformat(value)
                except ValueError:
                    raise ProducerRefused("STEPS") from None
            fields[key] = value
        steps.append(_Step(op, fields, result_of, correlate))
    return steps


# ---- pseudonymization / transformation (4.5) -------------------------------------------------


class _Transform:
    def __init__(self, key: bytes, allowlist: frozenset[str]) -> None:
        self._key = key
        self._allow = tuple(sorted(allowlist))
        #: CP-K: markers this run issued (registered only after every step-entry check).
        self.issued: set[str] = set()

    def ptok(self, patient_id: str) -> str:
        digest = hmac.new(self._key, b"p\x00" + patient_id.encode("utf-8"), hashlib.sha256)
        return "ptok:" + digest.hexdigest()[:32]

    def rtok(self, value: object) -> str:
        digest = hmac.new(self._key, b"r\x00" + _canon(value), hashlib.sha256)
        return "rtok:" + digest.hexdigest()[:32]

    def contains(self, text: str) -> bool:
        return any(i in text for i in self._allow)

    def __call__(self, value: object) -> object:
        if isinstance(value, str):
            if value.startswith(PREFIXES):
                return self.rtok(value)
            if value in self._allow:
                return self.ptok(value)
            return self.rtok(value) if self.contains(value) else value
        if isinstance(value, bool) or value is None:
            return value
        if isinstance(value, (int, float)):
            return self.rtok(value) if self.contains(str(value)) else value
        if isinstance(value, list):
            return [self(item) for item in value]
        if isinstance(value, dict):
            if any(self.contains(k) or k.startswith(PREFIXES) for k in value):
                return self.rtok(value)
            out: dict[str, object] = {}
            for k, v in value.items():
                low = k.lower()
                if low in NOTE_KEYS:
                    # CP-K 3.5: only a run-issued marker under the exact key stays in clear
                    keep = k == SEND_PARAM and isinstance(v, str) and v in self.issued
                    out[k] = v if keep else self.rtok(v)
                elif (isinstance(v, str) and v.startswith(PREFIXES)) or low in REDACTED_KEYS:
                    out[k] = self.rtok(v)
                elif low in MASKED_ID_KEYS:
                    out[k] = self.ptok(v) if isinstance(v, str) else self.rtok(v)
                else:
                    out[k] = self(v)
            return out
        return self.rtok(repr(value))


# ---- the exchange recorder (4.3) -------------------------------------------------------------


@dataclass
class _Pending:
    request: httpx.Request
    meta: dict[str, object]
    response: httpx.Response | None = None


class _Recorder:
    def __init__(self, fd: int, *, run_id: str, cfg: RunConfig, transform: _Transform) -> None:
        self._fd = fd
        self.run_id = run_id
        self._cfg = cfg
        self._t = transform
        self.hash = hashlib.sha256()
        self.bytes_used = 0
        self.lines_used = 0
        self.observations = 0
        self.pending: _Pending | None = None
        self.terminal = False
        self.reason: str | None = None
        self.earmark_bytes = 0
        self.earmark_lines = 0
        self.footer_written = False
        self.footer_max = len(_canon(self._footer(MAX_RECORD_LINES - 2))) + 1
        self.w_put = max(self._fallback_len(self._max_put_meta(op), 99_999)
                         for op in ("book", "cancel"))
        #: CP-K 3.3 step 6: the reserve of a marker-bearing booking PUT
        self.w_put_marker = max(self.w_put, self._fallback_len(
            self._max_put_meta("book", marker=True), 99_999))

    # -- encoding
    def _footer(self, count: int) -> dict[str, object]:
        return {"kind": "run_end", "v": 1, "run_id": self.run_id, "observations": count}

    def _obs(self, seq: int, meta: Mapping[str, object], outcome: str, status: int | None,
             body: object) -> dict[str, object]:
        return {"kind": "observation", "v": 1, "run_id": self.run_id, "seq": seq,
                "operation": meta["operation"], "host": meta["host"],
                "practice_id": meta["practice_id"], "request": meta["request"],
                "outcome": outcome, "status": status, "body": body}

    def _fallback_len(self, meta: Mapping[str, object], seq: int) -> int:
        return len(_canon(self._obs(seq, meta, "TRANSPORT_ERROR", None, None))) + 1

    def _max_put_meta(self, op: str, *, marker: bool = False) -> dict[str, object]:
        wide = "X" * 64
        pseudonym = "ptok:" + "0" * 32
        form: dict[str, str] | None = None
        if op == "book":
            form = {"patientid": pseudonym, "departmentid": wide, "appointmenttypeid": wide}
            if marker:
                form[SEND_PARAM] = "h" * _MARKER_WIDTH
        return {"operation": op, "host": PREVIEW_HOST,
                "practice_id": self._cfg.preview_practice_id,
                "request": {"slot_id": wide if op == "book" else None,
                            "appointment_id": wide if op == "cancel" else None,
                            "patient": pseudonym if op == "book" else None, "form": form}}

    def _write(self, obj: Mapping[str, object]) -> None:
        self._write_line(_canon(obj))

    def _write_line(self, encoded: bytes) -> None:
        line = encoded + b"\n"
        view = memoryview(line)
        while view:
            written = os.write(self._fd, view)
            view = view[written:]
        self.hash.update(line)
        self.bytes_used += len(line)
        self.lines_used += 1

    def write_header(self, mode: str) -> None:
        self._write({"kind": "run_start", "v": 1, "schema": RECORD_SCHEMA, "run_id": self.run_id,
                     "mode": mode, "host": PREVIEW_HOST,
                     "practice_id": self._cfg.preview_practice_id, "producer": PRODUCER})

    def write_footer(self) -> None:
        if self.footer_written:
            return
        self.finalize_prior()
        self._write(self._footer(self.observations))
        self.footer_written = True

    def _write_obs(self, meta: Mapping[str, object], outcome: str, status: int | None,
                   body: object) -> None:
        self._write(self._obs(self.lines_used + 1, meta, outcome, status, body))
        self.observations += 1

    def _stop(self, reason: str) -> None:
        if not self.terminal:
            self.terminal = True
            self.reason = reason

    # -- admission (A0) and earmark
    def admit_write(self, *, marker: bool = False) -> None:
        reserve = self.w_put_marker if marker else self.w_put
        if (self.bytes_used + reserve + self.footer_max > MAX_RECORD_BYTES
                or self.lines_used + 1 + 1 > MAX_RECORD_LINES):
            self._stop("RECORD_BOUND")
            raise ProducerRefused("RECORD_BOUND")
        self.earmark_bytes, self.earmark_lines = reserve, 1

    def release_earmark(self) -> None:
        self.earmark_bytes = self.earmark_lines = 0

    # -- E1
    def finalize_prior(self) -> None:
        pending, self.pending = self.pending, None
        if pending is not None:
            outcome = "REFUSED" if pending.response is not None else "TRANSPORT_ERROR"
            self._write_obs(pending.meta, outcome, None, None)

    # -- request hook (E1-E5)
    def on_request(self, request: httpx.Request) -> None:
        self.finalize_prior()
        if self.terminal:
            raise ProducerRefused(self.reason or "RECORD_BOUND")
        meta = self._route(request)
        earmarked_put = request.method == "PUT" and self.earmark_bytes > 0
        extra_b = 0 if earmarked_put else self.earmark_bytes
        extra_l = 0 if earmarked_put else self.earmark_lines
        need = self._fallback_len(meta, self.lines_used + 1)
        if (self.bytes_used + need + extra_b + self.footer_max > MAX_RECORD_BYTES
                or self.lines_used + 1 + extra_l + 1 > MAX_RECORD_LINES):
            self._stop("RECORD_BOUND")
            raise ProducerRefused("RECORD_BOUND")
        if earmarked_put:
            self.release_earmark()
        self.pending = _Pending(request, meta)

    # -- response hook (E6)
    def on_response(self, response: httpx.Response) -> None:
        pending = self.pending
        if (pending is None or pending.response is not None
                or response.request is not pending.request):
            self._stop("INTERNAL")
            return
        pending.response = response

    # -- recording observer (E7-E10)
    def observe(self, response: httpx.Response) -> None:
        pending = self.pending
        is_get = response.request.method == "GET"
        if pending is None or pending.response is not response:
            self._stop("INTERNAL")
            if is_get:
                raise ProducerRefused("INTERNAL")
            return
        # One body-validation boundary (A2-RED-1): parse, transform AND serialization. Anything
        # the canonical encoding cannot represent (non-finite number, lone surrogate, excessive
        # depth) gives body null; status and attribution are kept. `pending` stays set until a
        # line is written, so any unexpected failure is still finalized (E1) as REFUSED.
        seq, status = self.lines_used + 1, response.status_code
        try:
            line = _canon(self._obs(seq, pending.meta, "RESPONSE", status,
                                    self._t(_strict_json(response.content))))
        except (ValueError, RecursionError):  # includes UnicodeError
            line = _canon(self._obs(seq, pending.meta, "RESPONSE", status, None))
        extra = self.earmark_bytes if is_get else 0
        if self.bytes_used + len(line) + 1 + extra + self.footer_max <= MAX_RECORD_BYTES:
            self._write_line(line)
            self.observations += 1
            self.pending = None
            return
        self._write_obs(pending.meta, "REFUSED", None, None)
        self.pending = None
        self._stop("RECORD_BOUND")
        if is_get:
            raise ProducerRefused("RECORD_BOUND")

    # -- routing and collision (E3)
    def _route(self, request: httpx.Request) -> dict[str, object]:
        url = request.url
        if (url.scheme != "https" or url.host != PREVIEW_HOST or url.port is not None
                or url.userinfo or url.fragment):
            raise ProducerRefused("TARGET")
        parts = url.raw_path.split(b"?")[0].decode("ascii", "replace").split("/")
        practice = self._cfg.preview_practice_id
        if len(parts) < 4 or parts[0] != "" or parts[1] != "v1" or parts[2] != practice:
            raise ProducerRefused("TARGET")
        rest = parts[3:]
        method = request.method

        def ident(value: str, *, appointment: bool = False) -> str:
            if ID_PATTERN.fullmatch(value) is None:
                raise ProducerRefused("TARGET")
            if appointment and value.lower() in RESERVED_PATH_WORDS:
                raise ProducerRefused("TARGET")
            return value

        slot: str | None = None
        appointment: str | None = None
        patient_raw: str | None = None
        form: dict[str, str] | None = None
        if method == "GET" and len(rest) == 2 and rest[0] == "patients":
            operation, patient_raw = "read_patient", ident(rest[1])
        elif method == "GET" and len(rest) == 3 and rest[0] == "patients" \
                and rest[2] == "appointments":
            operation, patient_raw = "list_patient_appointments", ident(rest[1])
        elif method == "GET" and rest == ["appointments", "open"]:
            operation = "read_open_slots"
        elif method == "GET" and len(rest) == 2 and rest[0] == "appointments":
            operation, appointment = "read_appointment", ident(rest[1], appointment=True)
        elif method == "PUT" and len(rest) == 2 and rest[0] == "appointments":
            operation, slot = "book", ident(rest[1], appointment=True)
            form = self._form(request)
            patient_raw = form.get("patientid") if form is not None else None
        elif method == "PUT" and len(rest) == 3 and rest[0] == "appointments" \
                and rest[2] == "cancel":
            operation, appointment = "cancel", ident(rest[1], appointment=True)
            form = self._form(request)
        else:
            raise ProducerRefused("TARGET")
        t = self._t
        checked = [v for v in (slot, appointment) if v is not None]
        checked += [v for _, v in url.params.multi_items()]
        if form is not None:
            checked += [k for k in form]
            checked += [v for k, v in form.items() if k != "patientid"]
        if any(t.contains(v) for v in checked):
            raise ProducerRefused("COLLISION")
        recorded_form = t(form) if form is not None else None
        return {"operation": operation, "host": url.host, "practice_id": parts[2],
                "request": {"slot_id": slot, "appointment_id": appointment,
                            "patient": t.ptok(patient_raw) if patient_raw is not None else None,
                            "form": recorded_form}}

    @staticmethod
    def _form(request: httpx.Request) -> dict[str, str] | None:
        content = request.content
        if not content:
            return None
        try:
            pairs = parse_qsl(content.decode("ascii"), keep_blank_values=True,
                              strict_parsing=True)
        except (UnicodeDecodeError, ValueError):
            raise ProducerRefused("TARGET") from None
        form: dict[str, str] = {}
        for key, value in pairs:
            if key in form:
                raise ProducerRefused("TARGET")
            form[key] = value
        return form


# ---- the producer (4.1, 4.2) -----------------------------------------------------------------


def _same_file(a: Path, b: Path) -> bool:
    if a.resolve() == b.resolve():
        return True
    try:
        sa, sb = a.stat(), b.stat()
    except OSError:
        return False
    return (sa.st_dev, sa.st_ino) == (sb.st_dev, sb.st_ino)


def _distinct(paths: Sequence[Path]) -> bool:
    return not any(_same_file(paths[i], paths[j])
                   for i in range(len(paths)) for j in range(i + 1, len(paths)))


def _preflight(config: RunConfig, steps: list[_Step]) -> None:
    allow = config.patient_allowlist
    if any(not isinstance(i, str) or not i for i in allow):
        raise ProducerRefused("STEPS")
    statics = [config.practice_id, config.preview_practice_id, *FORM_KEYS, *PATH_WORDS]
    for step in steps:
        if step.op == "book":
            statics += [step.fields[k] for k in ("slot_id", "department_id",
                                                 "appointment_type_id")]
    if any(i in s for i in allow for s in statics):
        raise ProducerRefused("COLLISION")
    if not _distinct([config.record_path, config.runner_record_path, config.ledger_path]):
        raise ProducerRefused("PATHS")
    if os.path.lexists(config.record_path):
        raise ProducerRefused("EXISTS")


def _fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def run(config: RunConfig, steps_data: bytes, *, transport: httpx.BaseTransport | None = None,
        stdout: TextIO | None = None, stderr: TextIO | None = None,
        marker_source: Callable[[], str] | None = None) -> int:
    """Run the steps through the probe runner and write the typed record (plan 4.1-4.3).

    `marker_source` (CP-K 3.3 step 1) is injectable for tests only; the default generates
    `"hfk-" + secrets.token_hex(12)`.
    """
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    try:
        steps = _parse_steps(steps_data)
        _preflight(config, steps)
        fd = os.open(config.record_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except ProducerRefused as refused:
        print(f"refused: {refused.reason}", file=err)
        return 2
    except FileExistsError:
        print("refused: EXISTS", file=err)
        return 2
    run_id = secrets.token_hex(16)
    transform = _Transform(secrets.token_bytes(32), config.patient_allowlist)
    rec = _Recorder(fd, run_id=run_id, cfg=config, transform=transform)
    mode = "provider" if transport is None and config.host == PREVIEW_HOST else "fixture"
    first: str | None = None
    try:
        rec.write_header(mode)
        hooks: dict[str, list[Callable[..., object]]] = {
            "request": [rec.on_request], "response": [rec.on_response]}
        if transport is None:
            client = httpx.Client(timeout=30.0, follow_redirects=False, event_hooks=hooks)
        else:
            client = httpx.Client(transport=transport, follow_redirects=False, event_hooks=hooks)
        probe_cfg = ProbeConfig(
            host=config.host, practice_id=config.practice_id,
            preview_practice_id=config.preview_practice_id,
            patient_allowlist=config.patient_allowlist, ledger_path=config.ledger_path,
            record_path=config.runner_record_path, writes=config.writes,
            write_exception=config.write_exception,
            slot_ref_becomes_appointment_ref=config.slot_ref_becomes_appointment_ref,
        )
        ledger = ProvenanceLedger(config.ledger_path)
        with client:
            runner = ProbeRunner(probe_cfg, client, ledger, observer=rec.observe)
            first = _execute(steps, runner, ledger, rec, transform, err,
                             marker_source if marker_source is not None else _default_marker)
    finally:
        rec.write_footer()
        os.fsync(fd)
        os.close(fd)
        _fsync_dir(config.record_path.parent)
    print(f"RUN_ID {run_id}", file=out)
    print(f"RECORD_SHA256 {rec.hash.hexdigest()}", file=out)
    if first is not None:
        print(f"refused: {first}", file=err)
        return 2
    return 0


def _execute(steps: list[_Step], runner: ProbeRunner, ledger: ProvenanceLedger, rec: _Recorder,
             transform: _Transform, err: TextIO,
             marker_source: Callable[[], str] = _default_marker) -> str | None:
    results: dict[int, str] = {}
    first: str | None = None
    read_only = False
    for index, step in enumerate(steps):
        if read_only and step.op not in READ_OPS:
            print(f"skipped: step {index}", file=err)
            continue
        reason: str | None = None
        uncertain = False
        try:
            marker = None
            if step.op in WRITE_OPS:
                marker = _step_entry(step, ledger, rec, transform, marker_source)
            value = _call(step, runner, results, marker)
            if isinstance(value, str) and step.op == "book":
                results[index] = value
        except ProbeRefused as refused:
            reason = refused.reason
            uncertain = reason in UNCERTAIN_WRITE_REASONS
        except ProducerRefused as refused:
            reason = refused.reason
        except Exception as exc:  # noqa: BLE001 - any other failure ends the run (4.2)
            reason = type(exc).__name__
        finally:
            rec.release_earmark()
        rec.finalize_prior()
        if reason is None and rec.terminal:
            reason = rec.reason
        if reason is None:
            continue
        if first is None:
            first = reason
        if uncertain and not rec.terminal:
            read_only = True
            continue
        break
    return first


def _step_entry(step: _Step, ledger: ProvenanceLedger, rec: _Recorder,
                transform: _Transform, marker_source: Callable[[], str]) -> str | None:
    """A1 static checks, then A0 admission, before the runner can append anything (4.3).

    CP-K 3.3: for a correlated book, generate -> MARKER -> MARKER_REUSE -> COLLISION over the
    prospective form (marker value, SEND_PARAM key, statics) -> marker reserve -> register.
    """
    if step.op == "book":
        marker: str | None = None
        statics = [step.fields[k] for k in ("slot_id", "department_id", "appointment_type_id")]
        if step.correlate:
            marker = marker_source()
            if not isinstance(marker, str) or MARKER_PATTERN.fullmatch(marker) is None:
                raise ProducerRefused("MARKER")
            if marker in transform.issued:
                raise ProducerRefused("MARKER_REUSE")
            statics = [marker, SEND_PARAM, *statics]
        if any(transform.contains(s) for s in statics):
            raise ProducerRefused("COLLISION")
        rec.admit_write(marker=marker is not None)
        if marker is not None:
            transform.issued.add(marker)
        return marker
    else:
        try:
            found = ledger.find(step.fields["operation_id"])
        except (OSError, ValueError):
            found = None  # the runner itself refuses an unreadable ledger ("LEDGER")
        if found is not None and found[1] is not None and transform.contains(found[1]):
            raise ProducerRefused("COLLISION")
    rec.admit_write()
    return None


def _call(step: _Step, runner: ProbeRunner, results: Mapping[int, str],
          marker: str | None = None) -> object:
    f = step.fields
    if step.op == "read_patient":
        return runner.read_patient(f["patient_id"])
    if step.op == "read_open_slots":
        return runner.read_open_slots(f["department_id"], date.fromisoformat(f["start_date"]),
                                      date.fromisoformat(f["end_date"]),
                                      appointment_type_id=f["appointment_type_id"])
    if step.op == "list_patient_appointments":
        return runner.list_patient_appointments(f["patient_id"],
                                                date.fromisoformat(f["start_date"]),
                                                date.fromisoformat(f["end_date"]))
    if step.op == "read_appointment":
        if step.result_of is not None:
            if step.result_of not in results:
                raise ProducerRefused("RESULT_OF")
            return runner.read_appointment(results[step.result_of])
        return runner.read_appointment(f["appointment_id"])
    if step.op == "book":
        return runner.book(BookProbe(**f, correlation_marker=marker))
    if step.op == "cancel":
        runner.cancel(f["operation_id"])
        return None
    return runner.reconcile_open()


# ---- the builder (5) -------------------------------------------------------------------------


_CLAIM_KEYS: Final = frozenset({"capability", "result", "observations", "limits"})
_CLAIM_MAP_KEYS: Final = frozenset({"kind", "status", "field", "equals", "provenance"})


def _int(value: object) -> bool:
    return type(value) is int


def _claims(doc: object) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    if not isinstance(doc, dict) or set(doc) != {"capabilities", "error_mappings"}:
        raise ProducerRefused("CLAIMS")
    caps, maps = doc["capabilities"], doc["error_mappings"]
    if not isinstance(caps, list) or not isinstance(maps, list):
        raise ProducerRefused("CLAIMS")
    for c in caps:
        if not isinstance(c, dict) or set(c) != _CLAIM_KEYS or not all(
                isinstance(c[k], str) for k in ("capability", "result", "limits")):
            raise ProducerRefused("CLAIMS")
        refs = c["observations"]
        if not isinstance(refs, list) or not all(
                isinstance(r, dict) and set(r) == {"role", "seq"} and isinstance(r["role"], str)
                and _int(r["seq"]) for r in refs):
            raise ProducerRefused("CLAIMS")
    for m in maps:
        if not isinstance(m, dict) or set(m) != _CLAIM_MAP_KEYS or not _int(m["status"]) \
                or not all(isinstance(m[k], str) for k in ("kind", "field", "equals")):
            raise ProducerRefused("CLAIMS")
        p = m["provenance"]
        if not isinstance(p, dict) or not (
                (p.get("source") == "probe" and set(p) == {"source", "seq"} and _int(p["seq"]))
                or (p.get("source") == "export" and set(p) == {"source", "page"}
                    and isinstance(p["page"], str))):
            raise ProducerRefused("CLAIMS")
    return caps, maps


def _export_index(paths: Sequence[Path]) -> dict[str, str]:
    index: dict[str, str] = {}
    for path in paths:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            match = _SHA_LINE.fullmatch(line)
            if match is None:
                raise ProducerRefused("EXPORT_PAGE")
            digest, name = match.groups()
            if index.setdefault(name, digest) != digest:
                raise ProducerRefused("EXPORT_PAGE")
    return index


_CORRELATION_CAPS: Final = frozenset({"can_send_correlation", "can_read_correlation"})


def _tokenized(row: Mapping[str, object], keys: frozenset[str]) -> bool:
    for key in keys:
        value = row.get(key)
        if isinstance(value, str) and (value.startswith("rtok:") or (
                value.startswith("ptok:") and key != "patientid")):
            return True
    return False


def _line(lines: list[bytes], seq: object) -> dict[str, object] | None:
    try:
        obs = json.loads(lines[int(str(seq)) - 1])
    except (ValueError, IndexError):
        return None
    return obs if isinstance(obs, dict) else None


def _correlation_redacted(lines: list[bytes], c: Mapping[str, object]) -> bool:
    """CP-K 3.9: the sent marker, and for CAP-3 the selected proof row, must be in clear."""
    refs = c["observations"]
    assert isinstance(refs, list)
    by_role = {r["role"]: _line(lines, r["seq"]) for r in refs if isinstance(r, dict)}
    book = by_role.get("book")
    if book is None:
        return False
    req = book.get("request")
    form = req.get("form") if isinstance(req, dict) else None
    note = form.get(SEND_PARAM) if isinstance(form, dict) else None
    if not (isinstance(note, str) and MARKER_PATTERN.fullmatch(note)):
        return True
    readback = by_role.get("readback")
    if c["capability"] != "can_read_correlation" or readback is None:
        return False  # CAP-2's read-back note is never inspected
    reply = book.get("body")
    reply_row = reply if isinstance(reply, dict) else (
        reply[0] if isinstance(reply, list) and len(reply) == 1 else None)
    booked = reply_row.get("appointmentid") if isinstance(reply_row, dict) else None
    body = readback.get("body")
    keys = frozenset({*PROOF_KEYS, SEND_PARAM})
    if readback.get("operation") == "list_patient_appointments":
        listed = body.get("appointments") if isinstance(body, dict) else None
        rows = [x for x in listed if isinstance(x, dict)] if isinstance(listed, list) else []
        return any(_tokenized(x, keys) for x in rows if x.get("appointmentid") == booked)
    if isinstance(body, list) and len(body) == 1:
        body = body[0]
    return isinstance(body, dict) and _tokenized(body, keys)


#: The roles whose every body row is checked on PROOF_KEYS (CP-A2 4.5a), per capability; a
#: capability not listed has all its roles checked (CAP-1, conflict_signal: inherited). CAP-2
#: checks its booking reply and its read-back rows (PROOF_KEYS has no `bookingnote`, so the
#: read-back note stays irrelevant); CAP-3's read-back is checked on its selected proof row
#: only, by `_correlation_redacted` (Codex K-GREEN-1).
_ROW_CHECKED_ROLES: Final[Mapping[str, frozenset[str]]] = {
    "can_send_correlation": frozenset({"book", "readback"}),
    "can_read_correlation": frozenset({"book"}),
}


def _redacted_proof(lines: list[bytes], caps: list[dict[str, object]]) -> bool:
    for c in caps:
        if c["result"] != "CONFIRMED":
            continue
        if c["capability"] in _CORRELATION_CAPS and _correlation_redacted(lines, c):
            return True
        checked = _ROW_CHECKED_ROLES.get(str(c["capability"]))
        refs = c["observations"]
        assert isinstance(refs, list)
        for r in refs:
            if checked is not None and r["role"] not in checked:
                continue
            try:
                obs = json.loads(lines[r["seq"] - 1])
            except (ValueError, IndexError):
                continue
            body = obs.get("body") if isinstance(obs, dict) else None
            rows = [body] if isinstance(body, dict) else (
                [x for x in body if isinstance(x, dict)] if isinstance(body, list) else [])
            for row in rows:
                for key in PROOF_KEYS:
                    value = row.get(key)
                    if isinstance(value, str) and (value.startswith("rtok:") or (
                            value.startswith("ptok:") and key != "patientid")):
                        return True
    return False


def build(record_path: Path, claims_path: Path, evidence_path: Path, *, run_id: str,
          record_sha256: str, practice_id: str, export_index_paths: Sequence[Path] = (),
          stdout: TextIO | None = None, stderr: TextIO | None = None) -> int:
    """Build, verify and publish the evidence file (plan section 5)."""
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    try:
        data = _build_bytes(record_path, claims_path, evidence_path, run_id=run_id,
                            record_sha256=record_sha256, practice_id=practice_id,
                            export_index_paths=export_index_paths)
        _publish(data, evidence_path)
    except ProducerRefused as refused:
        print(f"refused: {refused.reason}", file=err)
        return 2
    except gate.EvidenceRefused as refused:
        print(f"refused: {refused.code}", file=err)
        return 2
    print(f"EVIDENCE_SHA256 {_sha(data)}", file=out)
    return 0


def _build_bytes(record_path: Path, claims_path: Path, evidence_path: Path, *, run_id: str,
                 record_sha256: str, practice_id: str,
                 export_index_paths: Sequence[Path]) -> bytes:
    if not _distinct([record_path, claims_path, evidence_path]):
        raise ProducerRefused("PATHS")
    if os.path.lexists(evidence_path):
        raise ProducerRefused("EXISTS")
    record = record_path.read_bytes()
    if _sha(record) != record_sha256:
        raise ProducerRefused("RECORD_DIGEST")
    try:
        claims_doc = _strict_json(claims_path.read_bytes())
    except ValueError:
        raise ProducerRefused("CLAIMS") from None
    caps, maps = _claims(claims_doc)
    lines = record.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    index = _export_index(export_index_paths)

    def digest(seq: object) -> str:
        assert isinstance(seq, int)
        if not 2 <= seq <= len(lines) - 1:
            raise ProducerRefused("LINE_RANGE")
        return _sha(lines[seq - 1])

    out_caps = []
    for c in caps:
        refs = c["observations"]
        assert isinstance(refs, list)
        out_caps.append({**c, "observations": [
            {"role": r["role"], "seq": r["seq"], "line_sha256": digest(r["seq"])} for r in refs]})
    out_maps = []
    for m in maps:
        p = m["provenance"]
        assert isinstance(p, dict)
        if p["source"] == "probe":
            prov = {"source": "probe", "seq": p["seq"], "line_sha256": digest(p["seq"])}
        else:
            page = p["page"]
            assert isinstance(page, str)
            if page not in index:
                raise ProducerRefused("EXPORT_PAGE")
            prov = {"source": "export", "page": page, "page_sha256": index[page]}
        out_maps.append({**m, "provenance": prov})
    if _redacted_proof(lines, caps):
        raise ProducerRefused("REDACTED_PROOF")
    data = _canon({"schema": SCHEMA, "run_id": run_id, "record_sha256": record_sha256,
                   "host": PREVIEW_HOST, "practice_id": practice_id,
                   "capabilities": out_caps, "error_mappings": out_maps})
    gate.load_evidence(data, record, trusted=gate.TrustedRun(run_id, record_sha256, _sha(data)),
                       practice_id=practice_id, export_index=index)
    return data


def _publish(data: bytes, evidence_path: Path) -> None:
    """No-clobber publication by stage (plan 5.4)."""
    directory = evidence_path.parent
    temp = directory / f".{evidence_path.name}.{secrets.token_hex(8)}.tmp"
    try:  # P1
        fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        _unlink_quietly(temp)
        raise ProducerRefused("IO") from None
    try:  # P2
        os.link(temp, evidence_path)
    except FileExistsError:
        _unlink_quietly(temp)
        raise ProducerRefused("EXISTS") from None
    except OSError:
        _unlink_quietly(temp)
        raise ProducerRefused("IO") from None
    try:  # P3, P4: the evidence is published; it is never removed here
        os.unlink(temp)
        _fsync_dir(directory)
    except OSError:
        raise ProducerRefused("IO_AFTER_PUBLISH") from None


def _unlink_quietly(path: Path) -> None:
    with contextlib.suppress(OSError):
        os.unlink(path)


# ---- CLI -------------------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m haloflow.m05.vbc_evidence_run")
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run")
    r.add_argument("--host", default=PREVIEW_HOST)
    r.add_argument("--practice-id", required=True)
    r.add_argument("--preview-practice-id", required=True)
    r.add_argument("--patient", action="append", default=[])
    r.add_argument("--ledger", type=Path, required=True)
    r.add_argument("--runner-record", type=Path, required=True)
    r.add_argument("--record", type=Path, required=True)
    r.add_argument("--steps", type=Path, required=True)
    r.add_argument("--writes", action="store_true")
    b = sub.add_parser("build")
    b.add_argument("--record", type=Path, required=True)
    b.add_argument("--claims", type=Path, required=True)
    b.add_argument("--evidence", type=Path, required=True)
    b.add_argument("--run-id", required=True)
    b.add_argument("--record-sha256", required=True)
    b.add_argument("--practice-id", required=True)
    b.add_argument("--export-index", type=Path, action="append", default=[])
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "build":
        return build(args.record, args.claims, args.evidence, run_id=args.run_id,
                     record_sha256=args.record_sha256, practice_id=args.practice_id,
                     export_index_paths=args.export_index)
    steps_path: Path = args.steps
    if steps_path.stat().st_size > MAX_STEPS_BYTES:
        print("refused: STEPS", file=sys.stderr)
        return 2
    config = RunConfig(
        host=args.host, practice_id=args.practice_id,
        preview_practice_id=args.preview_practice_id, patient_allowlist=frozenset(args.patient),
        ledger_path=args.ledger, runner_record_path=args.runner_record, record_path=args.record,
        writes=args.writes, write_exception=os.environ.get(WRITE_EXCEPTION_ENV),
    )
    return run(config, steps_path.read_bytes())


if __name__ == "__main__":
    raise SystemExit(main())

