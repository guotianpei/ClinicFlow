"""VBC P1a red: the athenahealth Preview probe runner (design v1r3 section C5, rows P1-P4).
No database, no network: every request goes to an httpx.MockTransport that records it, so "no
request" is an exact count.

P1  Wrong host, wrong practice, a patient outside the allowlist (read and book): ProbeRefused
    with ZERO requests and no ledger intent. Control: an allowed read sends exactly one GET to
    the Preview URL.
    Red: SCAFFOLDING (ProvenanceLedger / ProbeRunner raise NotImplementedError).
P2  Read-only default refuses book and cancel with zero requests; --writes without (or with a
    wrong) exception value, and the exception without --writes, are refused. Redaction removes
    name, dob, phone and address values (any depth, any key case) from the recorded raw
    responses while a non-identifying field is kept.
    Red: SCAFFOLDING.
P3  Injected fsync failure: no request. The write-ahead intent is on disk when the booking PUT
    arrives. Restart reconciles open records (read-back GET first) before a new write; an
    unreconcilable open record blocks the new write.
    Red: SCAFFOLDING.
P4  Cancel refused for a missing record, for an open record without a result, and for a
    read-back mismatch on EACH recorded attribute (host, practice, department, patient, slot,
    start date, start time, provider, appointment type, status, appointment id): no cancel
    request. A full match sends exactly one cancel, after the read-back.
    Red: SCAFFOLDING.
P0  Constants (Preview host, bounds, write exception value). Red: passes (constants are real).
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from haloflow.m05 import vbc_probe
from haloflow.m05.vbc_probe import (
    BookProbe,
    ProbeConfig,
    ProbeRefused,
    ProbeRunner,
    ProvenanceLedger,
    ProvenanceRecord,
)

PREVIEW_HOST = "api.preview.platform.athenahealth.com"
PRACTICE = "195900"
PATIENT = "P-SYN-1"
PATIENT_2 = "P-SYN-2"
SLOT = "A100"
EXCEPTION = "OD-2026-12-18"

PHI_VALUES = (
    "Zelphina", "Quaxworth", "Orvella", "02/03/1961", "5550142337", "5550199888", "5550177001",
    "17 Synthetic Lane", "Apt 9Q", "Testburg", "00011", "04/05/1977",
)

PATIENT_BODY: list[dict[str, Any]] = [{
    "patientid": PATIENT,
    "firstname": "Zelphina",
    "lastname": "Quaxworth",
    "dob": "02/03/1961",
    "homephone": "5550142337",
    "mobilephone": "5550199888",
    "address1": "17 Synthetic Lane",
    "address2": "Apt 9Q",
    "city": "Testburg",
    "zip": "00011",
    "status": "active",
    "contacts": [{"Name": "Orvella", "WorkPhone": "5550177001", "DOB": "04/05/1977"}],
}]

READBACK: dict[str, str] = {
    "appointmentid": SLOT,
    "departmentid": "D1",
    "patientid": PATIENT,
    "providerid": "PR7",
    "appointmenttypeid": "AT2",
    "date": "12/21/2026",
    "starttime": "09:00",
    "appointmentstatus": "f",
}


def _record(op: str = "op-1", **over: str) -> ProvenanceRecord:
    base = ProvenanceRecord(
        operation_id=op, host=PREVIEW_HOST, practice_id=PRACTICE, department_id="D1",
        patient_id=PATIENT, slot_id=SLOT, expected_start="12/21/2026 09:00", provider_id="PR7",
        appointment_type_id="AT2", expected_status="f",
    )
    return dataclasses.replace(base, **over)


def _book(op: str = "op-new", slot: str = "A200") -> BookProbe:
    return BookProbe(
        operation_id=op, department_id="D1", patient_id=PATIENT, slot_id=slot,
        expected_start="12/22/2026 10:00", provider_id="PR7", appointment_type_id="AT2",
        expected_status="f",
    )


class Recorder:
    """MockTransport handler: records (method, url) and answers the pinned shapes."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str]] = []
        self.readback: dict[str, str] = dict(READBACK)
        self.readback_status = 200
        self.on_put: Callable[[httpx.Request], None] | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, str(request.url)))
        path = request.url.path
        if request.method == "GET" and "/patients/" in path:
            return httpx.Response(200, json=PATIENT_BODY)
        if request.method == "GET" and "/appointments/" in path:
            if self.readback_status != 200:
                return httpx.Response(self.readback_status, json={"error": "unavailable"})
            return httpx.Response(200, json=[dict(self.readback)])
        if request.method == "PUT" and path.endswith("/cancel"):
            return httpx.Response(200, json={"status": "cancelled"})
        if request.method == "PUT" and "/appointments/" in path:
            if self.on_put is not None:
                self.on_put(request)
            return httpx.Response(200, json=[{"appointmentid": path.rsplit("/", 1)[1]}])
        return httpx.Response(404, json={"error": "unexpected"})

    def cancels(self) -> list[tuple[str, str]]:
        return [r for r in self.requests if r[0] == "PUT" and r[1].endswith("/cancel")]

    def puts(self) -> list[tuple[str, str]]:
        return [r for r in self.requests if r[0] == "PUT"]


@pytest.fixture
def rec() -> Recorder:
    return Recorder()


def _config(tmp_path: Path, **over: Any) -> ProbeConfig:
    base = ProbeConfig(
        host=PREVIEW_HOST, practice_id=PRACTICE, preview_practice_id=PRACTICE,
        patient_allowlist=frozenset({PATIENT, PATIENT_2}),
        ledger_path=tmp_path / "provenance.jsonl", record_path=tmp_path / "raw.jsonl",
    )
    return dataclasses.replace(base, **over)


def _writes(tmp_path: Path, **over: Any) -> ProbeConfig:
    return _config(tmp_path, writes=True, write_exception=EXCEPTION, **over)


def _runner(cfg: ProbeConfig, rec: Recorder, ledger: ProvenanceLedger | None = None) -> ProbeRunner:
    client = httpx.Client(transport=httpx.MockTransport(rec))
    return ProbeRunner(cfg, client, ledger or ProvenanceLedger(cfg.ledger_path))


# ---------------------------------------------------------------- P0


def test_p0_constants() -> None:
    """Passes at red (constants are real in the skeleton)."""
    assert vbc_probe.PREVIEW_HOST == PREVIEW_HOST
    assert (vbc_probe.MAX_PAGES, vbc_probe.PAGE_SIZE, vbc_probe.MAX_WINDOW_DAYS) == (10, 100, 14)
    assert vbc_probe.WRITE_EXCEPTION_ENV == "VBC_PREVIEW_WRITE_EXCEPTION"
    assert vbc_probe.WRITE_EXCEPTION_VALUE == EXCEPTION


# ---------------------------------------------------------------- P1


def test_p1_control_allowed_read_sends_one_request(tmp_path: Path, rec: Recorder) -> None:
    runner = _runner(_config(tmp_path), rec)
    runner.read(f"patients/{PATIENT}", patient_id=PATIENT)
    assert rec.requests == [("GET", f"https://{PREVIEW_HOST}/v1/{PRACTICE}/patients/{PATIENT}")]


@pytest.mark.parametrize(
    "host", ["api.platform.athenahealth.com", "api.preview.platform.athenahealth.com.evil.test",
             "API.PREVIEW.PLATFORM.ATHENAHEALTH.COM", "localhost"],
)
def test_p1_wrong_host_refused_before_any_request(
    tmp_path: Path, rec: Recorder, host: str
) -> None:
    with pytest.raises(ProbeRefused):
        _runner(_config(tmp_path, host=host), rec).read(f"patients/{PATIENT}", patient_id=PATIENT)
    assert rec.requests == []


def test_p1_wrong_practice_refused_before_any_request(tmp_path: Path, rec: Recorder) -> None:
    with pytest.raises(ProbeRefused):
        _runner(_config(tmp_path, practice_id="1"), rec).read(
            f"patients/{PATIENT}", patient_id=PATIENT)
    assert rec.requests == []


def test_p1_patient_outside_allowlist_refused_before_any_request(
    tmp_path: Path, rec: Recorder
) -> None:
    runner = _runner(_config(tmp_path), rec)
    with pytest.raises(ProbeRefused):
        runner.read("patients/P-REAL-9", patient_id="P-REAL-9")
    assert rec.requests == []


def test_p1_book_for_patient_outside_allowlist_refused_without_intent(
    tmp_path: Path, rec: Recorder
) -> None:
    cfg = _writes(tmp_path)
    runner = _runner(cfg, rec)
    with pytest.raises(ProbeRefused):
        runner.book(dataclasses.replace(_book(), patient_id="P-REAL-9"))
    assert rec.requests == []
    assert ProvenanceLedger(cfg.ledger_path).open_records() == []


# ---------------------------------------------------------------- P2


def test_p2_read_only_default_refuses_book(tmp_path: Path, rec: Recorder) -> None:
    cfg = _config(tmp_path)
    assert cfg.writes is False
    with pytest.raises(ProbeRefused):
        _runner(cfg, rec).book(_book())
    assert rec.requests == []
    assert ProvenanceLedger(cfg.ledger_path).open_records() == []


def test_p2_read_only_default_refuses_cancel(tmp_path: Path, rec: Recorder) -> None:
    cfg = _config(tmp_path)
    ledger = ProvenanceLedger(cfg.ledger_path)
    ledger.append_intent(_record())
    ledger.append_result("op-1", SLOT, "BOOKED")
    with pytest.raises(ProbeRefused):
        _runner(cfg, rec, ledger).cancel("op-1")
    assert rec.requests == []


@pytest.mark.parametrize(
    "over",
    [{"writes": True, "write_exception": None},
     {"writes": True, "write_exception": "OD-2026-12-17"},
     {"writes": True, "write_exception": ""},
     {"writes": False, "write_exception": EXCEPTION}],
    ids=["writes-no-exception", "writes-wrong-exception", "writes-empty-exception",
         "exception-without-writes"],
)
def test_p2_write_mode_needs_flag_and_exception(
    tmp_path: Path, rec: Recorder, over: dict[str, Any]
) -> None:
    with pytest.raises(ProbeRefused):
        _runner(_config(tmp_path, **over), rec).book(_book())
    assert rec.requests == []


def test_p2_recorded_raw_responses_are_redacted(tmp_path: Path, rec: Recorder) -> None:
    cfg = _config(tmp_path)
    _runner(cfg, rec).read(f"patients/{PATIENT}", patient_id=PATIENT)
    assert len(rec.requests) == 1
    text = cfg.record_path.read_text(encoding="utf-8")
    assert "active" in text, "the recorded response must keep non-identifying fields"
    leaked = [v for v in PHI_VALUES if v in text]
    assert leaked == [], f"patient-identifying values recorded: {leaked}"
    for line in text.splitlines():
        if line.strip():
            json.loads(line)


# ---------------------------------------------------------------- P3


def test_p3_fsync_failure_sends_no_request(tmp_path: Path, rec: Recorder) -> None:
    cfg = _writes(tmp_path)

    def boom(fd: int) -> None:
        raise OSError(5, "injected fsync failure")

    ledger = ProvenanceLedger(cfg.ledger_path, fsync=boom)
    with pytest.raises((OSError, ProbeRefused)):
        _runner(cfg, rec, ledger).book(_book())
    assert rec.requests == []


def test_p3_intent_is_on_disk_before_the_write_request(tmp_path: Path, rec: Recorder) -> None:
    cfg = _writes(tmp_path)
    seen: list[bool] = []
    rec.on_put = lambda _req: seen.append(
        cfg.ledger_path.exists() and "op-new" in cfg.ledger_path.read_text(encoding="utf-8"))
    appointment = _runner(cfg, rec).book(_book())
    assert appointment == "A200"
    assert seen == [True], "the booking PUT was sent before its provenance record was on disk"
    found = ProvenanceLedger(cfg.ledger_path).find("op-new")
    assert found is not None
    assert found[1] == "A200"


def test_p3_restart_reconciles_open_records_before_new_writes(
    tmp_path: Path, rec: Recorder
) -> None:
    cfg = _writes(tmp_path)
    first = ProvenanceLedger(cfg.ledger_path)
    first.append_intent(_record("op-open"))  # crashed before its result was written
    restarted = ProvenanceLedger(cfg.ledger_path)
    assert [r.operation_id for r in restarted.open_records()] == ["op-open"]
    _runner(cfg, rec, restarted).book(_book())
    readback = ("GET", f"https://{PREVIEW_HOST}/v1/{PRACTICE}/appointments/{SLOT}")
    new_put = ("PUT", f"https://{PREVIEW_HOST}/v1/{PRACTICE}/appointments/A200")
    assert readback in rec.requests and new_put in rec.requests, rec.requests
    assert rec.requests.index(readback) < rec.requests.index(new_put)
    after = ProvenanceLedger(cfg.ledger_path)
    assert after.open_records() == []
    found = after.find("op-open")
    assert found is not None
    assert found[1] == SLOT


def test_p3_unreconcilable_open_record_blocks_new_writes(tmp_path: Path, rec: Recorder) -> None:
    cfg = _writes(tmp_path)
    ProvenanceLedger(cfg.ledger_path).append_intent(_record("op-open"))
    rec.readback_status = 503
    with pytest.raises(ProbeRefused):
        _runner(cfg, rec).book(_book())
    assert rec.puts() == [], rec.requests
    assert [r.operation_id for r in ProvenanceLedger(cfg.ledger_path).open_records()] == [
        "op-open"]


# ---------------------------------------------------------------- P4


def _booked(cfg: ProbeConfig, record: ProvenanceRecord, appointment_id: str = SLOT) -> None:
    ledger = ProvenanceLedger(cfg.ledger_path)
    ledger.append_intent(record)
    ledger.append_result(record.operation_id, appointment_id, "BOOKED")


def test_p4_cancel_refused_for_missing_record(tmp_path: Path, rec: Recorder) -> None:
    cfg = _writes(tmp_path)
    _booked(cfg, _record("op-1"))
    with pytest.raises(ProbeRefused):
        _runner(cfg, rec).cancel("op-unknown")
    assert rec.requests == []


def test_p4_cancel_refused_for_open_record_without_result(tmp_path: Path, rec: Recorder) -> None:
    cfg = _writes(tmp_path)
    ProvenanceLedger(cfg.ledger_path).append_intent(_record("op-1"))
    runner = _runner(cfg, rec)
    with pytest.raises(ProbeRefused):
        runner.cancel("op-1")
    assert rec.cancels() == []


MISMATCHES: list[tuple[str, dict[str, str], str]] = [
    ("host", {"host": "api.platform.athenahealth.com"}, SLOT),
    ("practice", {"practice_id": "1"}, SLOT),
    ("department", {"department_id": "D2"}, SLOT),
    ("patient", {"patient_id": PATIENT_2}, SLOT),
    ("slot", {"slot_id": "A999"}, SLOT),
    ("start-date", {"expected_start": "12/22/2026 09:00"}, SLOT),
    ("start-time", {"expected_start": "12/21/2026 09:15"}, SLOT),
    ("provider", {"provider_id": "PR8"}, SLOT),
    ("appointment-type", {"appointment_type_id": "AT3"}, SLOT),
    ("status", {"expected_status": "x"}, SLOT),
    ("appointment-id", {}, "A101"),
]


@pytest.mark.parametrize("case", MISMATCHES, ids=lambda c: c[0])
def test_p4_cancel_refused_on_any_attribute_mismatch(
    tmp_path: Path, rec: Recorder, case: tuple[str, dict[str, str], str]
) -> None:
    _, over, appointment_id = case
    cfg = _writes(tmp_path)
    _booked(cfg, _record("op-1", **over), appointment_id)
    with pytest.raises(ProbeRefused):
        _runner(cfg, rec).cancel("op-1")
    assert rec.cancels() == [], rec.requests


def test_p4_cancel_allowed_only_on_full_match(tmp_path: Path, rec: Recorder) -> None:
    cfg = _writes(tmp_path)
    _booked(cfg, _record("op-1"))
    _runner(cfg, rec).cancel("op-1")
    readback = ("GET", f"https://{PREVIEW_HOST}/v1/{PRACTICE}/appointments/{SLOT}")
    cancel = ("PUT", f"https://{PREVIEW_HOST}/v1/{PRACTICE}/appointments/{SLOT}/cancel")
    assert rec.cancels() == [cancel]
    assert readback in rec.requests
    assert rec.requests.index(readback) < rec.requests.index(cancel)
