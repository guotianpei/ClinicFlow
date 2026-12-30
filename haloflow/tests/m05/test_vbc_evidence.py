"""P1b Unit A (CP-A): the `CapabilityEvidence` gate, rows A-01..A-16.

Governing: `claude_p1b-plan-v1r0-2026-12-29.md` section 3; design v1r3 C4; efficiency disposition
C2. Fixtures only: no network, no database, no credentials. Every evidence file and probe record
here is built in the test from synthetic values; each case asserts at its own step.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from collections.abc import Callable
from typing import Any

import pytest

from haloflow.m05.vb_contract import BookRawKind, Capabilities
from haloflow.m05.vbc_evidence import (
    CAPABILITY_NAMES,
    PREVIEW_HOST,
    SCHEMA,
    SHAPE_NAMES,
    CapabilityEvidence,
    EvidenceRefused,
    classify_http_error,
    load_evidence,
)

PRACTICE = "195900"
RUN_ID = "0123456789abcdef0123456789abcdef"

ALL_FALSE = Capabilities(slot_ref_becomes_appointment_ref=False, can_send_correlation=False,
                         can_read_correlation=False, conflict_signal="generic",
                         supports_hold=False)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def record_lines() -> list[bytes]:
    """A synthetic redacted probe record: one response per line, as `vbc_probe` writes it."""
    entries: list[dict[str, Any]] = [
        {"method": "PUT", "url": f"https://{PREVIEW_HOST}/v1/{PRACTICE}/appointments/1001",
         "status": 200, "body": [{"appointmentid": "1001"}]},
        {"method": "GET", "url": f"https://{PREVIEW_HOST}/v1/{PRACTICE}/appointments/1001",
         "status": 200, "body": [{"appointmentid": "1001", "appointmentstatus": "f"}]},
        {"method": "PUT", "url": f"https://{PREVIEW_HOST}/v1/{PRACTICE}/appointments/1001",
         "status": 400, "body": {"error": "The appointment ID is already booked."}},
        {"method": "PUT", "url": f"https://{PREVIEW_HOST}/v1/{PRACTICE}/appointments/1002",
         "status": 400, "body": {"error": "Invalid appointmenttypeid."}},
        {"method": "PUT", "url": f"https://{PREVIEW_HOST}/v1/{PRACTICE}/appointments/1003",
         "status": 503, "body": {"error": "The appointment ID is already booked."}},
    ]
    return [json.dumps(e, sort_keys=True).encode("utf-8") for e in entries]


def record_bytes(lines: list[bytes] | None = None) -> bytes:
    return b"".join(line + b"\n" for line in (lines if lines is not None else record_lines()))


def row(capability: str, line: int, *, result: str = "CONFIRMED", source: str = "probe",
        lines: list[bytes] | None = None) -> dict[str, Any]:
    ls = lines if lines is not None else record_lines()
    return {"capability": capability, "source": source, "probe_row": f"P-{capability}",
            "record_line": line, "line_sha256": sha(ls[line - 1]), "result": result,
            "limits": "synthetic fixture"}


def doc(rows: list[dict[str, Any]], **over: Any) -> dict[str, Any]:
    d: dict[str, Any] = {"schema": SCHEMA, "run_id": RUN_ID, "environment_host": PREVIEW_HOST,
                         "practice_id": PRACTICE, "record_sha256": sha(record_bytes()),
                         "rows": rows}
    d.update(over)
    return d


def encode(d: dict[str, Any]) -> bytes:
    return json.dumps(d, sort_keys=True).encode("utf-8")


def load(d: dict[str, Any] | bytes | None, *, expected_sha256: str | None = None,
         run_id: str = RUN_ID, practice: str = PRACTICE,
         record: bytes | None = None) -> CapabilityEvidence:
    data = encode(d) if isinstance(d, dict) else d
    return load_evidence(
        data,
        expected_sha256=expected_sha256 if expected_sha256 is not None else sha(data or b""),
        expected_run_id=run_id, practice_id=practice,
        record_bytes=record if record is not None else record_bytes())


def refused(code: str, fn: Callable[[], object]) -> None:
    with pytest.raises(EvidenceRefused) as exc:
        fn()
    assert exc.value.code == code


# ---- A-01..A-11: refusals --------------------------------------------------------------------

def test_a01_absent_file_refused() -> None:
    refused("ABSENT", lambda: load(None, expected_sha256=sha(b"")))


@pytest.mark.parametrize("data", [b"\xff\xfe", b"not json", b"[]", b"null"])
def test_a02_malformed_bytes_refused(data: bytes) -> None:
    refused("MALFORMED", lambda: load(data))


@pytest.mark.parametrize("mutate", [
    lambda d: d.pop("rows"),
    lambda d: d.update(extra="x"),
    lambda d: d.update(rows="not a list"),
    lambda d: d.update(run_id=7),
])
def test_a02_malformed_shape_refused(mutate: Callable[[dict[str, Any]], object]) -> None:
    d = doc([])
    mutate(d)
    refused("MALFORMED", lambda: load(d))


def test_a02_wrong_schema_refused() -> None:
    refused("SCHEMA", lambda: load(doc([], schema="haloflow.vbc.capability_evidence/2")))


def test_a03_file_digest_mismatch_refused() -> None:
    data = encode(doc([]))
    refused("FILE_DIGEST", lambda: load(data, expected_sha256=sha(data + b" ")))


def test_a03_digest_checked_before_parse() -> None:
    # A file that is not even JSON is refused for its digest first: the digest binds the bytes.
    refused("FILE_DIGEST", lambda: load(b"not json", expected_sha256=sha(b"other")))


def test_a04_run_id_mismatch_refused() -> None:
    refused("RUN_ID", lambda: load(doc([]), run_id="f" * 32))


def test_a05_host_refused() -> None:
    refused("HOST", lambda: load(doc([], environment_host="api.platform.athenahealth.com")))


def test_a06_practice_refused() -> None:
    refused("PRACTICE", lambda: load(doc([]), practice="1"))


def test_a07_unknown_capability_refused() -> None:
    refused("UNKNOWN_CAPABILITY", lambda: load(doc([row("supports_hold", 1)])))


def test_a08_duplicate_capability_refused() -> None:
    rows = [row("can_read_correlation", 2, result="NOT_CONFIRMED"),
            row("can_read_correlation", 2)]
    refused("DUPLICATE_CAPABILITY", lambda: load(doc(rows)))


@pytest.mark.parametrize("bad", [{"source": "memo"}, {"result": "YES"}, {"record_line": "1"}])
def test_a08_bad_row_refused(bad: dict[str, Any]) -> None:
    r = row("can_read_correlation", 2)
    r.update(bad)
    refused("BAD_ROW", lambda: load(doc([r])))


def test_a09_record_digest_mismatch_refused() -> None:
    altered = record_lines()
    altered[1] = altered[1].replace(b'"f"', b'"x"')
    refused("RECORD_DIGEST", lambda: load(doc([]), record=record_bytes(altered)))


def test_a10_line_digest_mismatch_refused() -> None:
    r = row("slot_ref_becomes_appointment_ref", 1)
    r["line_sha256"] = sha(record_lines()[1])  # the digest of a different line
    refused("LINE_DIGEST", lambda: load(doc([r])))


@pytest.mark.parametrize("line", [0, len(record_lines()) + 1, -1])
def test_a11_record_line_out_of_range_refused(line: int) -> None:
    r = row("slot_ref_becomes_appointment_ref", 1)
    r["record_line"] = line
    refused("LINE_RANGE", lambda: load(doc([r])))


def test_a01_to_a11_valid_file_loads() -> None:
    # Control: the unaltered fixture passes every check above.
    ev = load(doc([row("can_read_correlation", 2, result="NOT_PROBED")]))
    assert ev.run_id == RUN_ID
    assert ev.practice_id == PRACTICE
    assert len(ev.record) == len(record_lines())


# ---- A-12, A-13, A-16: flags -----------------------------------------------------------------

def test_a12_no_rows_all_false() -> None:
    assert load(doc([])).capabilities() == ALL_FALSE


@pytest.mark.parametrize("name,line", [
    ("slot_ref_becomes_appointment_ref", 1), ("can_send_correlation", 1),
    ("can_read_correlation", 2), ("conflict_signal", 3),
])
def test_a12_each_flag_needs_its_own_confirmed_row(name: str, line: int) -> None:
    others = [n for n in CAPABILITY_NAMES if n != name]
    rows = [row(n, 1) for n in others]
    caps = load(doc(rows)).capabilities()
    value = getattr(caps, name)
    assert value in (False, "generic")
    for n in others:
        assert getattr(caps, n) in (True, "distinct")
    assert caps.supports_hold is False


@pytest.mark.parametrize("name,line,on", [
    ("slot_ref_becomes_appointment_ref", 1, True), ("can_send_correlation", 1, True),
    ("can_read_correlation", 2, True), ("conflict_signal", 3, "distinct"),
])
def test_a12_confirmed_probe_row_switches_only_its_flag(name: str, line: int, on: object) -> None:
    ev = load(doc([row(name, line)]))
    assert ev.proven(name) is True
    caps = ev.capabilities()
    assert getattr(caps, name) == on
    for n in CAPABILITY_NAMES:
        if n != name:
            assert getattr(caps, n) in (False, "generic")


@pytest.mark.parametrize("result", ["NOT_CONFIRMED", "NOT_PROBED"])
def test_a13_slot_ref_false_unless_confirmed(result: str) -> None:
    ev = load(doc([row("slot_ref_becomes_appointment_ref", 1, result=result)]))
    assert ev.proven("slot_ref_becomes_appointment_ref") is False
    assert ev.capabilities().slot_ref_becomes_appointment_ref is False


def test_a13_supports_hold_never_true() -> None:
    rows = [row(n, 1) for n in CAPABILITY_NAMES]
    assert load(doc(rows)).capabilities().supports_hold is False


@pytest.mark.parametrize("name", list(CAPABILITY_NAMES) + list(SHAPE_NAMES))
def test_a16_export_provenance_never_switches_a_flag(name: str) -> None:
    ev = load(doc([row(name, 1, source="export")]))
    assert ev.proven(name) is False
    assert ev.capabilities() == ALL_FALSE


# ---- A-14: error classification -------------------------------------------------------------

OCCUPIED_BODY = json.dumps({"error": "The appointment ID is already booked."}).encode()
VALIDATION_BODY = json.dumps({"error": "Invalid appointmenttypeid."}).encode()


@pytest.mark.parametrize("status", [400, 403, 404, 409, 422])
def test_a14_4xx_generic_without_shape_rows(status: int) -> None:
    ev = load(doc([]))
    assert classify_http_error(status, OCCUPIED_BODY, ev) is BookRawKind.GENERIC


def test_a14_proven_occupied_shape_matches_exactly() -> None:
    ev = load(doc([row("error_shape_occupied", 3)]))
    assert classify_http_error(400, OCCUPIED_BODY, ev) is BookRawKind.OCCUPIED


def test_a14_proven_validation_shape_matches_exactly() -> None:
    ev = load(doc([row("error_shape_validation", 4)]))
    assert classify_http_error(400, VALIDATION_BODY, ev) is BookRawKind.VALIDATION


@pytest.mark.parametrize("status,body", [
    (409, OCCUPIED_BODY),  # same text, different status
    (400, json.dumps({"error": "The appointment ID is already booked"}).encode()),  # text differs
    (400, json.dumps({"detailedmessage": "The appointment ID is already booked."}).encode()),
    (400, b"The appointment ID is already booked."),  # not JSON
])
def test_a14_near_miss_stays_generic(status: int, body: bytes) -> None:
    ev = load(doc([row("error_shape_occupied", 3)]))
    assert classify_http_error(status, body, ev) is BookRawKind.GENERIC


@pytest.mark.parametrize("result,source", [("NOT_CONFIRMED", "probe"), ("NOT_PROBED", "probe"),
                                           ("CONFIRMED", "export")])
def test_a14_unproven_shape_row_stays_generic(result: str, source: str) -> None:
    ev = load(doc([row("error_shape_occupied", 3, result=result, source=source)]))
    assert classify_http_error(400, OCCUPIED_BODY, ev) is BookRawKind.GENERIC


@pytest.mark.parametrize("status", [500, 502, 503, 302, 200])
def test_a14_non_4xx_is_generic(status: int) -> None:
    ev = load(doc([row("error_shape_occupied", 3), row("error_shape_validation", 4)]))
    assert classify_http_error(status, OCCUPIED_BODY, ev) is BookRawKind.GENERIC


def test_a14_shape_proven_on_a_5xx_line_never_classifies() -> None:
    # A CONFIRMED shape row that cites a 5xx observation proves nothing about a 4xx shape:
    # only 4xx replies can be VALIDATION or OCCUPIED, whatever the evidence row says.
    ev = load(doc([row("error_shape_occupied", 5)]))
    assert classify_http_error(503, OCCUPIED_BODY, ev) is BookRawKind.GENERIC


# ---- A-15: import boundary -------------------------------------------------------------------

def test_a15_no_haloflow_ehr_import() -> None:
    code = ("import sys, haloflow.m05.vbc_evidence; "
            "bad = sorted(m for m in sys.modules if m == 'haloflow.ehr' "
            "or m.startswith('haloflow.ehr.')); print(bad); raise SystemExit(1 if bad else 0)")
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
