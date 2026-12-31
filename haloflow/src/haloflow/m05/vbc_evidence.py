"""Connected booking P1b (VBC) Unit A: the `CapabilityEvidence` gate.

Governing: `claude_p1b-plan-v1r4-2026-12-29.md` section 3 (CP-A), design v1r3 section C4 and the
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
The correlation capabilities follow the CP-K marker contract (`claude_p1b-cpk-plan-v1r2`, 3.6-3.8):
CAP-2 `can_send_correlation` proves a marker-bearing booking and its read-back; CAP-3
`can_read_correlation` proves the marker is readable on the same booking, and is evaluated after
every other claim so that the disposition does not depend on claim order.
Classification collects every matching mapping: exactly one kind classifies, anything else is
GENERIC. Mappings never change `conflict_signal`. Every refusal is `EvidenceRefused(code)` with a
fixed code (`REFUSAL_CODES`).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from haloflow.m05.vb_contract import BookRawKind, Capabilities
from haloflow.m05.vbc_probe import MARKER_PATTERN, PREVIEW_HOST, SEND_PARAM

__all__ = [
    "ATTRS", "CAPABILITY_ROLES", "DEFERRED_CAPABILITIES", "MARKER_PATTERN", "MAX_EVIDENCE_BYTES",
    "MAX_MAPPINGS", "MAX_RECORD_BYTES", "MAX_RECORD_LINES", "OPERATIONS", "PREVIEW_HOST",
    "PRODUCER", "READ_FIELDS", "RECORD_SCHEMA", "REFUSAL_CODES", "SCHEMA", "SEND_PARAM",
    "CapabilityEvidence", "ErrorMapping",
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
    "can_send_correlation": frozenset({"book", "readback"}),
    "can_read_correlation": frozenset({"book", "readback"}),
}
#: Capabilities known but not enableable. Empty since CP-K (both correlation capabilities have
#: a marker contract); kept exported so a later deferral has one place to go.
DEFERRED_CAPABILITIES: Final[frozenset[str]] = frozenset()
#: The read-back field that must echo the marker for CAP-3 (case-sensitive, exact key).
READ_FIELDS: Final = ("bookingnote",)
RESULTS: Final = frozenset({"CONFIRMED", "NOT_CONFIRMED", "NOT_PROBED"})
OUTCOMES: Final = frozenset({"RESPONSE", "REFUSED", "TRANSPORT_ERROR"})
MAPPING_KINDS: Final = {"OCCUPIED": BookRawKind.OCCUPIED, "VALIDATION": BookRawKind.VALIDATION}

REFUSAL_CODES: Final = (
    "ABSENT", "FILE_DIGEST", "RECORD_DIGEST", "MALFORMED", "SCHEMA", "RUN_ID", "HOST", "PRACTICE",
    "RECORD", "TARGET", "MAPPING", "EXPORT_PAGE", "LINE_RANGE", "LINE_DIGEST",
    "MAPPING_OBSERVATION", "MAPPING_CONFLICT", "UNKNOWN_CAPABILITY", "DUPLICATE_CAPABILITY",
    "BAD_RESULT", "DEFERRED", "ROLES", "OBSERVATION",
)

_HEX32 = re.compile(r"\A[0-9a-f]{32}\Z")
_HEX64 = re.compile(r"\A[0-9a-f]{64}\Z")
_PTOK = re.compile(r"\Aptok:[0-9a-f]{32}\Z")

_TOP_KEYS = frozenset({"schema", "run_id", "record_sha256", "host", "practice_id",
                       "capabilities", "error_mappings"})
_CAP_KEYS = frozenset({"capability", "result", "observations", "limits"})
_REF_KEYS = frozenset({"role", "seq", "line_sha256"})
_MAP_KEYS = frozenset({"kind", "status", "field", "equals", "provenance"})
_EXPORT_KEYS = frozenset({"source", "page", "page_sha256"})
_PROBE_KEYS = frozenset({"source", "seq", "line_sha256"})
_START_KEYS = frozenset({"kind", "v", "schema", "run_id", "mode", "host", "practice_id",
                         "producer"})
_OBS_KEYS = frozenset({"kind", "v", "run_id", "seq", "operation", "host", "practice_id",
                       "request", "outcome", "status", "body"})
_REQ_KEYS = frozenset({"slot_id", "appointment_id", "patient", "form"})
_END_KEYS = frozenset({"kind", "v", "run_id", "observations"})

Obs = Mapping[str, object]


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
        return name in self.enabled

    def capabilities(self) -> Capabilities:
        return Capabilities(
            slot_ref_becomes_appointment_ref=self.proven("slot_ref_becomes_appointment_ref"),
            can_send_correlation=self.proven("can_send_correlation"),
            can_read_correlation=self.proven("can_read_correlation"),
            conflict_signal="distinct" if self.proven("conflict_signal") else "generic",
            supports_hold=False,
        )


# ---- strict JSON and type helpers ------------------------------------------------------------

class _Strict(Exception):
    pass


def _pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    out: dict[str, object] = {}
    for key, value in pairs:
        if key in out:
            raise _Strict
        out[key] = value
    return out


def _no_constant(_: str) -> object:
    raise _Strict


def _strict_json(data: bytes) -> object:
    """UTF-8 JSON; duplicate keys and NaN/Infinity refused at any depth. Raises ValueError."""
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=_pairs,
                          parse_constant=_no_constant)
    except (UnicodeDecodeError, _Strict, RecursionError) as exc:
        raise ValueError("strict") from exc


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _int(value: object) -> bool:
    return type(value) is int


def _str(value: object) -> bool:
    return isinstance(value, str)


def _obj(value: object, keys: frozenset[str]) -> dict[str, object] | None:
    if isinstance(value, dict) and set(value) == keys:
        return value
    return None


def _hex(value: object, pattern: re.Pattern[str]) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


# ---- record ----------------------------------------------------------------------------------

def _check_observation(entry: object, index: int) -> None:
    obs = _obj(entry, _OBS_KEYS)
    if obs is None or obs["kind"] != "observation" or not _int(obs["v"]) or obs["v"] != 1:
        raise EvidenceRefused("RECORD")
    for key in ("run_id", "operation", "host", "practice_id", "outcome"):
        if not _str(obs[key]):
            raise EvidenceRefused("RECORD")
    if obs["operation"] not in OPERATIONS or obs["outcome"] not in OUTCOMES:
        raise EvidenceRefused("RECORD")
    if not _int(obs["seq"]) or obs["seq"] != index:
        raise EvidenceRefused("RECORD")
    if obs["outcome"] == "RESPONSE":
        if not _int(obs["status"]):
            raise EvidenceRefused("RECORD")
    elif obs["status"] is not None:
        raise EvidenceRefused("RECORD")
    req = _obj(obs["request"], _REQ_KEYS)
    if req is None:
        raise EvidenceRefused("RECORD")
    for key in ("slot_id", "appointment_id"):
        if not (req[key] is None or _str(req[key])):
            raise EvidenceRefused("RECORD")
    if not (req["patient"] is None or _hex(req["patient"], _PTOK)):
        raise EvidenceRefused("RECORD")
    form = req["form"]
    if not (form is None or (isinstance(form, dict)
                             and all(_str(v) for v in form.values()))):
        raise EvidenceRefused("RECORD")


def _parse_record(record_bytes: bytes, run_id: str) -> tuple[list[bytes], list[dict[str, object]],
                                                             str]:
    if len(record_bytes) > MAX_RECORD_BYTES or not record_bytes.endswith(b"\n") \
            or b"\r" in record_bytes:
        raise EvidenceRefused("RECORD")
    lines = record_bytes[:-1].split(b"\n")
    if len(lines) < 2 or len(lines) > MAX_RECORD_LINES or any(not ln for ln in lines):
        raise EvidenceRefused("RECORD")
    parsed: list[dict[str, object]] = []
    for ln in lines:
        try:
            entry = _strict_json(ln)
        except ValueError:
            raise EvidenceRefused("RECORD") from None
        if not isinstance(entry, dict):
            raise EvidenceRefused("RECORD")
        parsed.append(entry)
    start, end = _obj(parsed[0], _START_KEYS), _obj(parsed[-1], _END_KEYS)
    if start is None or start["kind"] != "run_start" or not _int(start["v"]) \
            or start["v"] != 1 or start["schema"] != RECORD_SCHEMA \
            or start["run_id"] != run_id or start["producer"] != PRODUCER \
            or not _str(start["mode"]) or start["mode"] not in ("provider", "fixture") \
            or not _str(start["host"]) or not _str(start["practice_id"]):
        raise EvidenceRefused("RECORD")
    if end is None or end["kind"] != "run_end" or not _int(end["v"]) or end["v"] != 1 \
            or end["run_id"] != run_id or not _int(end["observations"]) \
            or end["observations"] != len(lines) - 2:
        raise EvidenceRefused("RECORD")
    for index, entry in enumerate(parsed[1:-1], start=2):
        _check_observation(entry, index)
    return lines, parsed, str(start["mode"])


# ---- predicates ------------------------------------------------------------------------------

def _req(obs: Obs, key: str) -> object:
    req = obs["request"]
    assert isinstance(req, dict)
    return req[key]


def _seq(obs: Obs) -> int:
    value = obs["seq"]
    assert isinstance(value, int)
    return value


def _ok(obs: Obs, operation: str) -> bool:
    return obs["operation"] == operation and obs["outcome"] == "RESPONSE" and obs["status"] == 200


def _single(obs: Obs) -> dict[str, object] | None:
    body = obs["body"]
    if isinstance(body, dict):
        return body
    if isinstance(body, list) and len(body) == 1 and isinstance(body[0], dict):
        return body[0]
    return None


@dataclass(frozen=True)
class _Booking:
    appointment_id: str
    slot_id: str
    patient: str
    attrs: tuple[str, ...]


def _booking(book: Obs) -> _Booking | None:
    slot, patient = _req(book, "slot_id"), _req(book, "patient")
    if not _ok(book, "book") or not _str(slot) or not _hex(patient, _PTOK):
        return None
    row = _single(book)
    if row is None:
        return None
    appt = row.get("appointmentid")
    if not _str(appt) or not appt or row.get("appointmentstatus") != ACTIVE:
        return None
    attrs = tuple(row.get(a) for a in ATTRS)
    if not all(_str(v) and v for v in attrs) or row.get("patientid") != patient:
        return None
    return _Booking(str(appt), str(slot), str(patient), tuple(str(v) for v in attrs))


def _preserves(row: Mapping[str, object], b: _Booking) -> bool:
    return (row.get("appointmentid") == b.appointment_id
            and row.get("appointmentstatus") == ACTIVE
            and all(row.get(a) == v for a, v in zip(ATTRS, b.attrs, strict=True)))


def _preserved(readback: Obs, after: Obs, b: _Booking) -> dict[str, object] | None:
    if not _ok(readback, "read_appointment") or _seq(readback) <= _seq(after) \
            or _req(readback, "appointment_id") != b.appointment_id:
        return None
    row = _single(readback)
    if row is None or not _preserves(row, b):
        return None
    return row


_SLOT_ID = re.compile(r"\A[A-Za-z0-9-]{1,64}\Z")


def _marker(book: Obs) -> str | None:
    form = _req(book, "form")
    value = form.get(SEND_PARAM) if isinstance(form, dict) else None
    if isinstance(value, str) and MARKER_PATTERN.fullmatch(value) is not None:
        return value
    return None


def _send_correlation(r: Mapping[str, Obs], parsed: list[dict[str, object]]) -> bool:
    """CAP-2 (CP-K 3.6): full booking binding, marker sent and unique, booking read back."""
    book = r["book"]
    b = _booking(book)
    if b is None or _SLOT_ID.fullmatch(b.slot_id) is None:
        return False
    marker = _marker(book)
    if marker is None:
        return False
    for entry in parsed[1:-1]:
        if entry is book or entry["operation"] != "book":
            continue
        form = _req(entry, "form")
        if isinstance(form, dict) and form.get(SEND_PARAM) == marker:
            return False
    return _preserved(r["readback"], book, b) is not None


def _carries(value: object, marker: str) -> bool:
    if isinstance(value, dict):
        return any(_carries(v, marker) for v in value.values())
    if isinstance(value, list):
        return any(_carries(v, marker) for v in value)
    return value == marker


def _read_correlation(r: Mapping[str, Obs]) -> bool:
    """CAP-3 (CP-K 3.7) on its own; the CAP-2 pairing is checked by the caller."""
    book, readback = r["book"], r["readback"]
    b = _booking(book)
    marker = _marker(book)
    if b is None or marker is None or readback["outcome"] != "RESPONSE" \
            or readback["status"] != 200 or _seq(readback) <= _seq(book):
        return False
    field = READ_FIELDS[0]
    if readback["operation"] == "read_appointment":
        if _req(readback, "appointment_id") != b.appointment_id:
            return False
        row = _single(readback)
        return row is not None and _preserves(row, b) and row.get(field) == marker
    if readback["operation"] != "list_patient_appointments" \
            or _req(readback, "patient") != b.patient:
        return False
    body = readback["body"]
    rows = body.get("appointments") if isinstance(body, dict) else None
    if not isinstance(rows, list) or not all(isinstance(x, dict) for x in rows):
        return False
    hits = [x for x in rows if x.get("appointmentid") == b.appointment_id]
    if len(hits) != 1 or not _preserves(hits[0], b) or hits[0].get(field) != marker:
        return False
    return not any(_carries(x, marker) for x in rows if x is not hits[0])


def _predicate(name: str, r: Mapping[str, Obs], mappings: tuple[ErrorMapping, ...],
               parsed: list[dict[str, object]]) -> bool:
    if name == "can_send_correlation":
        return _send_correlation(r, parsed)
    if name == "can_read_correlation":
        return _read_correlation(r)
    if name == "slot_ref_becomes_appointment_ref":
        b = _booking(r["book"])
        return (b is not None and b.appointment_id == b.slot_id
                and _preserved(r["readback"], r["book"], b) is not None)
    if name == "conflict_signal":
        first, second = r["first_book"], r["second_book"]
        b = _booking(first)
        if b is None:
            return False
        status = second["status"]
        if second["operation"] != "book" or second["outcome"] != "RESPONSE" \
                or _seq(second) <= _seq(first) or _req(second, "slot_id") != b.slot_id \
                or not _int(status) or not 400 <= int(str(status)) <= 499:
            return False
        if _classify(int(str(status)), second["body"], mappings) is not BookRawKind.OCCUPIED:
            return False
        return _preserved(r["readback"], second, b) is not None
    return False


def _classify(status: int, body: object, mappings: tuple[ErrorMapping, ...]) -> BookRawKind:
    """Collect every matching mapping; exactly one kind classifies, otherwise GENERIC."""
    if not isinstance(body, dict):
        return BookRawKind.GENERIC
    kinds = {m.kind for m in mappings
             if m.status == status and m.field in body and body[m.field] == m.equals}
    return next(iter(kinds)) if len(kinds) == 1 else BookRawKind.GENERIC


# ---- load ------------------------------------------------------------------------------------

def _check_shape(doc: object) -> dict[str, object]:
    top = _obj(doc, _TOP_KEYS)
    if top is None:
        raise EvidenceRefused("MALFORMED")
    for key in ("schema", "host", "practice_id"):
        if not _str(top[key]):
            raise EvidenceRefused("MALFORMED")
    if not _hex(top["run_id"], _HEX32) or not _hex(top["record_sha256"], _HEX64):
        raise EvidenceRefused("MALFORMED")
    caps, maps = top["capabilities"], top["error_mappings"]
    if not isinstance(caps, list) or not isinstance(maps, list) or len(maps) > MAX_MAPPINGS:
        raise EvidenceRefused("MALFORMED")
    for c in caps:
        cap = _obj(c, _CAP_KEYS)
        if cap is None or not _str(cap["capability"]) or not _str(cap["result"]) \
                or not _str(cap["limits"]) or not isinstance(cap["observations"], list):
            raise EvidenceRefused("MALFORMED")
        for r in cap["observations"]:
            ref = _obj(r, _REF_KEYS)
            if ref is None or not _str(ref["role"]) or not _int(ref["seq"]) \
                    or not _hex(ref["line_sha256"], _HEX64):
                raise EvidenceRefused("MALFORMED")
    for m in maps:
        mp = _obj(m, _MAP_KEYS)
        if mp is None or not _str(mp["kind"]) or not _int(mp["status"]) \
                or not _str(mp["field"]) or not _str(mp["equals"]):
            raise EvidenceRefused("MALFORMED")
        prov = mp["provenance"]
        source = prov.get("source") if isinstance(prov, dict) else None
        if source == "export":
            ex = _obj(prov, _EXPORT_KEYS)
            if ex is None or not _str(ex["page"]) or not _hex(ex["page_sha256"], _HEX64):
                raise EvidenceRefused("MALFORMED")
        elif source == "probe":
            pr = _obj(prov, _PROBE_KEYS)
            if pr is None or not _int(pr["seq"]) or not _hex(pr["line_sha256"], _HEX64):
                raise EvidenceRefused("MALFORMED")
        else:
            raise EvidenceRefused("MALFORMED")
    return top


def _ref(lines: list[bytes], parsed: list[dict[str, object]], seq: object, digest: object,
         run_id: str, practice_id: str) -> dict[str, object]:
    assert _int(seq)
    index = int(str(seq))
    if not 2 <= index <= len(lines) - 1:
        raise EvidenceRefused("LINE_RANGE")
    if _sha(lines[index - 1]) != digest:
        raise EvidenceRefused("LINE_DIGEST")
    obs = parsed[index - 1]
    if obs["run_id"] != run_id or obs["host"] != PREVIEW_HOST or obs["practice_id"] != practice_id:
        raise EvidenceRefused("TARGET")
    return obs


def _load_mappings(raw_maps: list[dict[str, object]], lines: list[bytes],
                   parsed: list[dict[str, object]], run_id: str, practice_id: str, mode: str,
                   export_index: Mapping[str, str]) -> tuple[ErrorMapping, ...]:
    mappings: list[ErrorMapping] = []
    for m in raw_maps:
        kind, status, field, equals = m["kind"], m["status"], m["field"], m["equals"]
        assert _str(kind) and _int(status) and _str(field) and _str(equals)
        if kind not in MAPPING_KINDS or not 400 <= int(str(status)) <= 499 or not field:
            raise EvidenceRefused("MAPPING")
        prov = m["provenance"]
        assert isinstance(prov, dict)
        if prov["source"] == "export":
            if export_index.get(str(prov["page"])) != prov["page_sha256"]:
                raise EvidenceRefused("EXPORT_PAGE")
        else:
            obs = _ref(lines, parsed, prov["seq"], prov["line_sha256"], run_id, practice_id)
            body = obs["body"]
            if obs["operation"] != "book" or obs["outcome"] != "RESPONSE" \
                    or obs["status"] != status or not isinstance(body, dict) \
                    or body.get(str(field)) != equals:
                raise EvidenceRefused("MAPPING_OBSERVATION")
            if mode != "provider":
                continue  # a fixture observation never makes a mapping usable
        new = ErrorMapping(MAPPING_KINDS[str(kind)], int(str(status)), str(field), str(equals))
        for old in mappings:
            if (old.status, old.field, old.equals) == (new.status, new.field, new.equals) \
                    and old.kind is not new.kind:
                raise EvidenceRefused("MAPPING_CONFLICT")
        mappings.append(new)
    return tuple(mappings)


def load_evidence(file_bytes: bytes | None, record_bytes: bytes, *, trusted: TrustedRun,
                  practice_id: str, export_index: Mapping[str, str]) -> CapabilityEvidence:
    """Verify an evidence file against its record; see the module docstring and plan 3.4."""
    if file_bytes is None:
        raise EvidenceRefused("ABSENT")
    if _sha(file_bytes) != trusted.evidence_sha256:
        raise EvidenceRefused("FILE_DIGEST")
    if _sha(record_bytes) != trusted.record_sha256:
        raise EvidenceRefused("RECORD_DIGEST")
    if len(file_bytes) > MAX_EVIDENCE_BYTES:
        raise EvidenceRefused("MALFORMED")
    try:
        doc = _strict_json(file_bytes)
    except ValueError:
        raise EvidenceRefused("MALFORMED") from None
    top = _check_shape(doc)
    if top["schema"] != SCHEMA:
        raise EvidenceRefused("SCHEMA")
    if top["run_id"] != trusted.run_id or top["record_sha256"] != trusted.record_sha256:
        raise EvidenceRefused("RUN_ID")
    if top["host"] != PREVIEW_HOST:
        raise EvidenceRefused("HOST")
    if top["practice_id"] != practice_id:
        raise EvidenceRefused("PRACTICE")
    run_id = trusted.run_id
    lines, parsed, mode = _parse_record(record_bytes, run_id)
    if parsed[0]["host"] != PREVIEW_HOST or parsed[0]["practice_id"] != practice_id:
        raise EvidenceRefused("TARGET")
    raw_maps = top["error_mappings"]
    assert isinstance(raw_maps, list)
    mappings = _load_mappings(raw_maps, lines, parsed, run_id, practice_id, mode, export_index)

    enabled: set[str] = set()
    seen: set[str] = set()
    cap2_book: int | None = None  # the book seq of a CONFIRMED CAP-2 whose predicate held
    cap3: tuple[Mapping[str, Obs], bool] | None = None  # deferred CAP-3 (CP-K 3.7)
    raw_caps = top["capabilities"]
    assert isinstance(raw_caps, list)
    for c in raw_caps:
        name, result = c["capability"], c["result"]
        if name not in CAPABILITY_ROLES and name not in DEFERRED_CAPABILITIES:
            raise EvidenceRefused("UNKNOWN_CAPABILITY")
        if name in seen:
            raise EvidenceRefused("DUPLICATE_CAPABILITY")
        seen.add(name)
        if result not in RESULTS:
            raise EvidenceRefused("BAD_RESULT")
        if name in DEFERRED_CAPABILITIES and result != "NOT_PROBED":  # empty since CP-K
            raise EvidenceRefused("DEFERRED")
        roles = [r["role"] for r in c["observations"]]
        required = CAPABILITY_ROLES.get(str(name), frozenset())
        if len(roles) != len(set(roles)) \
                or (result == "CONFIRMED" and set(roles) != required) \
                or (result == "NOT_CONFIRMED" and not set(roles) <= required) \
                or (result == "NOT_PROBED" and roles):
            raise EvidenceRefused("ROLES")
        refs = {r["role"]: _ref(lines, parsed, r["seq"], r["line_sha256"], run_id, practice_id)
                for r in c["observations"]}
        if result != "CONFIRMED":
            continue
        if name == "can_read_correlation":
            cap3 = (refs, _predicate(str(name), refs, mappings, parsed))
            continue
        if not _predicate(str(name), refs, mappings, parsed):
            raise EvidenceRefused("OBSERVATION")
        if name == "can_send_correlation":
            cap2_book = _seq(refs["book"])
        if mode == "provider":
            enabled.add(name)
    if cap3 is not None:
        refs3, held = cap3
        if not held or cap2_book is None or _seq(refs3["book"]) != cap2_book:
            raise EvidenceRefused("OBSERVATION")
        if mode == "provider":
            enabled.add("can_read_correlation")
    return CapabilityEvidence(run_id=run_id, practice_id=practice_id, mode=mode,
                              enabled=frozenset(enabled), mappings=mappings)


def classify_book_error(status: object, body: object,
                        evidence: CapabilityEvidence) -> BookRawKind:
    """A non-success booking reply: GENERIC unless the matching mappings agree on one kind."""
    if not _int(status) or not 400 <= int(str(status)) <= 499 or not isinstance(body, bytes):
        return BookRawKind.GENERIC
    try:
        parsed = _strict_json(body)
    except ValueError:
        return BookRawKind.GENERIC
    return _classify(int(str(status)), parsed, evidence.mappings)
