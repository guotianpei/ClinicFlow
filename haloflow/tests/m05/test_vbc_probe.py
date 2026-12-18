"""VBC P1a red: the athenahealth Preview probe runner (design v1r3 section C5, rows P0-P4).

No database, no network: every request goes to an httpx.MockTransport that records the actual
outbound `httpx.Request`, so "no request" is an exact count and every allowed target is observed
(scheme, host, port, userinfo, path, query), not inferred from the arguments.

The HTTP shapes used here are the module's SYNTHETIC transport/normalization contract, not
athenahealth provider facts; the provider mapping is gated on P1b evidence. Slot ids (S-...) and
booked appointment ids (A-...) are deliberately distinct in every fixture.

P0  Constants and pure contract values. Red: passes (constants are real in the skeleton).
P1  Request target pinned: allowed reads hit exactly https://{PREVIEW_HOST}/v1/{practice}/...;
    wrong host, wrong practice, non-allowlisted patient and every malformed id (traversal,
    encoded slash, query, fragment, userinfo, whitespace, absolute and authority URLs, empty,
    over-long, non-ASCII) are refused with ZERO transport requests and no ledger intent.
P1b Bounds: page size on every page, page limit (ProbeRefused("PAGE_LIMIT") after exactly
    MAX_PAGES requests), oversize page, 14-day window boundary; a server "next" URL is never
    followed.
P2  Read-only default and write-mode gate; the shareable record is redacted AND id-masked
    (bodies and recorded URLs); the private ledger keeps raw ids.
P3  Write-ahead provenance; the booking RESULT is the reply's appointment id (distinct from the
    slot id); restart reconciliation is possible only with slot_ref_becomes_appointment_ref; a
    reply without exactly one appointment id is RESULT_UNKNOWN and held; a persisted
    RESULT_UNKNOWN blocks every later new write ("UNRECONCILED", no request, no new intent,
    provenance unchanged) in the same process and after a ledger reopen, for both capability
    settings, while reads stay available; a conclusive BOOKED result does not block.
P4  Cancel only on a full read-back of the RESULT appointment id; never sent to the slot id.
Red for every P1-P4 test: SCAFFOLDING (ProvenanceLedger / ProbeRunner raise
NotImplementedError("VBC skeleton")).
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable
from datetime import date, timedelta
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
BASE = f"https://{PREVIEW_HOST}/v1/{PRACTICE}"
PATIENT = "P-SYN-1"
PATIENT_2 = "P-SYN-2"
SLOT = "S-100"  # the open slot that is booked
APPT = "A-900"  # the appointment id the booking reply returns (distinct from SLOT)
EXCEPTION = "OD-2026-12-18"
MASKED = "[MASKED]"
REDACTED = "[REDACTED]"
START = date(2026, 12, 21)

PHI_VALUES = (
    "Zelphina", "Quaxworth", "Orvella", "02/03/1961", "5550142337", "5550199888", "5550177001",
    "17 Synthetic Lane", "Apt 9Q", "Testburg", "00011", "04/05/1977",
)
ALLOWLISTED_IDS = (PATIENT, PATIENT_2)

PATIENT_BODY: list[dict[str, Any]] = [{
    "patientid": PATIENT,
    "enterpriseid": PATIENT,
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
    "note": f"duplicate of {PATIENT_2}",
    "contacts": [{"Name": "Orvella", "WorkPhone": "5550177001", "DOB": "04/05/1977",
                  "PatientID": PATIENT_2}],
}]

READBACK: dict[str, str] = {
    "appointmentid": APPT,
    "departmentid": "D1",
    "patientid": PATIENT,
    "providerid": "PR7",
    "appointmenttypeid": "AT2",
    "date": "12/21/2026",
    "starttime": "09:00",
    "appointmentstatus": "f",
}

BAD_IDS = [
    "", "a/b", "..", "../195901", "P-SYN-1/../../x", "%2F", "a%2Fb", "a?b=1", "a#frag",
    "u@evil.example", "a b", " P-SYN-1", "P-SYN-1\n", "\t", "https://evil.example/x",
    "//evil.example", "x" * 65, "P-SYN-١",
]


def _record(op: str = "op-1", **over: str) -> ProvenanceRecord:
    base = ProvenanceRecord(
        operation_id=op, host=PREVIEW_HOST, practice_id=PRACTICE, department_id="D1",
        patient_id=PATIENT, slot_id=SLOT, expected_start="12/21/2026 09:00", provider_id="PR7",
        appointment_type_id="AT2", expected_status="f",
    )
    return dataclasses.replace(base, **over)


def _book(op: str = "op-new", slot: str = SLOT) -> BookProbe:
    return BookProbe(
        operation_id=op, department_id="D1", patient_id=PATIENT, slot_id=slot,
        expected_start="12/21/2026 09:00", provider_id="PR7", appointment_type_id="AT2",
        expected_status="f",
    )


def _slot_pages(
    total_pages: int | None, rows: int = vbc_probe.PAGE_SIZE
) -> Callable[[httpx.Request], httpx.Response]:
    """Open-slot pages; `total_pages=None` always offers a next page (a hostile "next" URL)."""

    def handler(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params.get("offset", "0"))
        page = offset // vbc_probe.PAGE_SIZE
        more = total_pages is None or page + 1 < total_pages
        body = {
            "slots": [{"slotid": f"S-{offset + i}"} for i in range(rows)],
            "next": "https://evil.example/next" if more else None,
        }
        return httpx.Response(200, json=body)

    return handler


class Recorder:
    """MockTransport handler: records every actual request and answers the synthetic shapes."""

    def __init__(self) -> None:
        self.seen: list[httpx.Request] = []
        self.appointments: dict[str, dict[str, str]] = {APPT: dict(READBACK)}
        self.readback_status = 200
        self.book_reply: object = [{"appointmentid": APPT}]
        self.slots: Callable[[httpx.Request], httpx.Response] = _slot_pages(1, rows=3)
        self.on_put: Callable[[httpx.Request], None] | None = None

    @property
    def requests(self) -> list[tuple[str, str]]:
        return [(r.method, str(r.url)) for r in self.seen]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        path = request.url.path
        if request.method == "GET" and path.endswith("/openslots"):
            return self.slots(request)
        if request.method == "GET" and "/patients/" in path:
            return httpx.Response(200, json=PATIENT_BODY)
        if request.method == "GET" and "/appointments/" in path:
            if self.readback_status != 200:
                return httpx.Response(self.readback_status, json={"error": "unavailable"})
            found = self.appointments.get(path.rsplit("/", 1)[1])
            if found is None:
                return httpx.Response(404, json={"error": "not found"})
            return httpx.Response(200, json=[dict(found)])
        if request.method == "PUT" and path.endswith("/cancel"):
            return httpx.Response(200, json={"status": "cancelled"})
        if request.method == "PUT" and "/appointments/" in path:
            if self.on_put is not None:
                self.on_put(request)
            return httpx.Response(200, json=self.book_reply)
        return httpx.Response(404, json={"error": "unexpected"})

    def cancels(self) -> list[tuple[str, str]]:
        return [r for r in self.requests if r[0] == "PUT" and r[1].endswith("/cancel")]

    def puts(self) -> list[tuple[str, str]]:
        return [r for r in self.requests if r[0] == "PUT"]

    def gets(self) -> list[tuple[str, str]]:
        return [r for r in self.requests if r[0] == "GET"]


@pytest.fixture
def rec() -> Recorder:
    return Recorder()


def _config(tmp_path: Path, **over: Any) -> ProbeConfig:
    base = ProbeConfig(
        host=PREVIEW_HOST, practice_id=PRACTICE, preview_practice_id=PRACTICE,
        patient_allowlist=frozenset(ALLOWLISTED_IDS),
        ledger_path=tmp_path / "provenance.jsonl", record_path=tmp_path / "raw.jsonl",
    )
    return dataclasses.replace(base, **over)


def _writes(tmp_path: Path, **over: Any) -> ProbeConfig:
    return _config(tmp_path, writes=True, write_exception=EXCEPTION, **over)


def _runner(cfg: ProbeConfig, rec: Recorder, ledger: ProvenanceLedger | None = None) -> ProbeRunner:
    client = httpx.Client(transport=httpx.MockTransport(rec))
    return ProbeRunner(cfg, client, ledger or ProvenanceLedger(cfg.ledger_path))


def _target(request: httpx.Request) -> tuple[str, str, int | None, bytes, str, str]:
    url = request.url
    return (url.scheme, url.host, url.port, url.userinfo, url.raw_path.split(b"?")[0].decode(),
            url.fragment)


def _expected(path: str) -> tuple[str, str, int | None, bytes, str, str]:
    return ("https", PREVIEW_HOST, None, b"", f"/v1/{PRACTICE}/{path}", "")


def _record_lines(cfg: ProbeConfig) -> list[dict[str, Any]]:
    text = cfg.record_path.read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


# ---------------------------------------------------------------- P0


def test_p0_constants() -> None:
    """Passes at red (constants are real in the skeleton)."""
    assert vbc_probe.PREVIEW_HOST == PREVIEW_HOST
    assert (vbc_probe.MAX_PAGES, vbc_probe.PAGE_SIZE, vbc_probe.MAX_WINDOW_DAYS) == (10, 100, 14)
    assert vbc_probe.WRITE_EXCEPTION_ENV == "VBC_PREVIEW_WRITE_EXCEPTION"
    assert vbc_probe.WRITE_EXCEPTION_VALUE == EXCEPTION


def test_p0_slot_and_appointment_are_distinct_in_the_contract(tmp_path: Path) -> None:
    """Passes at red (pure contract values). The slot id is not a read-back key; the read-back
    compares the ledger RESULT appointment id; the equality capability defaults False; the HTTP
    shapes are declared synthetic and gated on P1b."""
    assert "slot_id" not in vbc_probe.READBACK_KEYS
    assert vbc_probe.READBACK_KEYS["appointment_id"] == "appointmentid"
    assert list(vbc_probe.READBACK_KEYS.values()).count("appointmentid") == 1
    assert _config(tmp_path).slot_ref_becomes_appointment_ref is False
    doc = vbc_probe.__doc__ or ""
    assert "SYNTHETIC" in doc and "P1b" in doc and "NOT" in doc


def test_p0_masking_and_id_constants() -> None:
    """Passes at red (pure contract values): masked form, masked keys, id charset."""
    assert vbc_probe.MASKED_ID_VALUE == MASKED
    assert vbc_probe.REDACTED_VALUE == REDACTED
    assert {"patientid", "enterpriseid"} <= vbc_probe.MASKED_ID_KEYS
    assert not (vbc_probe.MASKED_ID_KEYS & vbc_probe.REDACTED_KEYS)
    assert all(vbc_probe.ID_PATTERN.match(i) for i in (PATIENT, SLOT, APPT, PRACTICE, "x" * 64))
    assert not any(vbc_probe.ID_PATTERN.match(i) for i in BAD_IDS)
    assert {"PAGE_LIMIT", "PAGE_SIZE", "WINDOW", "ID", "UNRECONCILED", "RESULT_UNKNOWN"} <= (
        vbc_probe.REFUSAL_REASONS)


# ---------------------------------------------------------------- P1 request target


@pytest.mark.parametrize(
    "method", ["read_patient", "read_open_slots", "read_appointment"],
)
def test_p1_control_allowed_reads_hit_the_exact_preview_target(
    tmp_path: Path, rec: Recorder, method: str
) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. Pins the actual outbound
    request (scheme, host, default port, no userinfo, path, query, no fragment) of each typed
    read."""
    runner = _runner(_config(tmp_path), rec)
    if method == "read_patient":
        runner.read_patient(PATIENT)
        path, params = f"patients/{PATIENT}", {}
    elif method == "read_open_slots":
        runner.read_open_slots("D1", START, START + timedelta(days=7))
        path = "openslots"
        params = {"departmentid": "D1", "startdate": "12/21/2026", "enddate": "12/28/2026",
                  "limit": "100", "offset": "0"}
    else:
        runner.read_appointment(APPT)
        path, params = f"appointments/{APPT}", {}
    assert len(rec.seen) == 1, rec.requests
    request = rec.seen[0]
    assert request.method == "GET"
    assert _target(request) == _expected(path)
    assert dict(request.url.params) == params


@pytest.mark.parametrize(
    "host", ["api.platform.athenahealth.com", "api.preview.platform.athenahealth.com.evil.test",
             "API.PREVIEW.PLATFORM.ATHENAHEALTH.COM", "localhost", "evil.example",
             "api.preview.platform.athenahealth.com:8443",
             "user@api.preview.platform.athenahealth.com",
             "https://api.preview.platform.athenahealth.com", ""],
)
@pytest.mark.parametrize("method", ["read_patient", "read_open_slots", "read_appointment"])
def test_p1_wrong_host_refused_before_any_request(
    tmp_path: Path, rec: Recorder, host: str, method: str
) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. Refused ("HOST"), zero
    requests."""
    runner = _runner(_config(tmp_path, host=host), rec)
    with pytest.raises(ProbeRefused) as refused:
        _call_read(runner, method)
    assert refused.value.reason == "HOST"
    assert rec.seen == []


def _call_read(runner: ProbeRunner, method: str) -> object:
    if method == "read_patient":
        return runner.read_patient(PATIENT)
    if method == "read_open_slots":
        return runner.read_open_slots("D1", START, START + timedelta(days=1))
    return runner.read_appointment(APPT)


@pytest.mark.parametrize(
    ("practice", "preview", "reason"),
    [("1", PRACTICE, "PRACTICE"), (PRACTICE, "1", "PRACTICE"),
     ("195900/../1", "195900/../1", "ID"), ("..", "..", "ID"), ("", "", "ID"),
     ("195900?x=1", "195900?x=1", "ID")],
    ids=["practice-mismatch", "preview-mismatch", "traversal", "dotdot", "empty", "query"],
)
@pytest.mark.parametrize("method", ["read_patient", "read_open_slots", "read_appointment"])
def test_p1_wrong_practice_refused_before_any_request(
    tmp_path: Path, rec: Recorder, practice: str, preview: str, reason: str, method: str
) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. A practice that differs from
    the Preview practice, or a practice id outside ID_PATTERN, is refused with zero requests."""
    runner = _runner(_config(tmp_path, practice_id=practice, preview_practice_id=preview), rec)
    with pytest.raises(ProbeRefused) as refused:
        _call_read(runner, method)
    assert refused.value.reason == reason
    assert rec.seen == []


def test_p1_patient_outside_allowlist_refused_before_any_request(
    tmp_path: Path, rec: Recorder
) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. Refused ("PATIENT"), zero
    requests."""
    runner = _runner(_config(tmp_path), rec)
    with pytest.raises(ProbeRefused) as refused:
        runner.read_patient("P-REAL-9")
    assert refused.value.reason == "PATIENT"
    assert rec.seen == []


@pytest.mark.parametrize("bad", BAD_IDS, ids=lambda b: repr(b)[:24])
@pytest.mark.parametrize(
    "entry", ["read_patient", "read_open_slots", "read_appointment", "book_patient",
              "book_slot", "book_department"],
)
def test_p1_malformed_id_refused_before_any_request(
    tmp_path: Path, rec: Recorder, bad: str, entry: str
) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. Every id that would be placed
    in a request path or query must fullmatch ID_PATTERN. For patient ids the bad value is ALSO
    put in the allowlist, so only the charset check can refuse it. Refused ("ID"), zero requests,
    no ledger intent."""
    cfg = _writes(tmp_path, patient_allowlist=frozenset({PATIENT, PATIENT_2, bad}))
    runner = _runner(cfg, rec)
    with pytest.raises(ProbeRefused) as refused:
        if entry == "read_patient":
            runner.read_patient(bad)
        elif entry == "read_open_slots":
            runner.read_open_slots(bad, START, START + timedelta(days=1))
        elif entry == "read_appointment":
            runner.read_appointment(bad)
        elif entry == "book_patient":
            runner.book(dataclasses.replace(_book(), patient_id=bad))
        elif entry == "book_slot":
            runner.book(_book(slot=bad))
        else:
            runner.book(dataclasses.replace(_book(), department_id=bad))
    assert refused.value.reason == "ID"
    assert rec.seen == []
    assert ProvenanceLedger(cfg.ledger_path).open_records() == []


def test_p1_book_for_patient_outside_allowlist_refused_without_intent(
    tmp_path: Path, rec: Recorder
) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError."""
    cfg = _writes(tmp_path)
    runner = _runner(cfg, rec)
    with pytest.raises(ProbeRefused) as refused:
        runner.book(dataclasses.replace(_book(), patient_id="P-REAL-9"))
    assert refused.value.reason == "PATIENT"
    assert rec.seen == []
    assert ProvenanceLedger(cfg.ledger_path).open_records() == []


# ---------------------------------------------------------------- P1 bounds


def test_p1_bounds_page_size_sent_on_every_page_and_exactly_max_pages_accepted(
    tmp_path: Path, rec: Recorder
) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. Exactly MAX_PAGES pages
    needed: accepted, every request carries limit=PAGE_SIZE and offset=k*PAGE_SIZE, all rows
    returned in order, the server "next" URL is never followed."""
    rec.slots = _slot_pages(10)
    rows = _runner(_config(tmp_path), rec).read_open_slots("D1", START, START + timedelta(days=7))
    assert len(rec.seen) == 10, rec.requests
    for k, request in enumerate(rec.seen):
        assert _target(request) == _expected("openslots")
        assert request.url.params["limit"] == "100"
        assert request.url.params["offset"] == str(k * 100)
    assert len(rows) == 1000
    assert (rows[0]["slotid"], rows[-1]["slotid"]) == ("S-0", "S-999")


def test_p1_bounds_endless_next_page_stops_at_max_pages(tmp_path: Path, rec: Recorder) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. A transport that always
    offers a next page sees exactly MAX_PAGES requests, then ProbeRefused("PAGE_LIMIT") (pinned:
    no truncated result is returned). No request goes to the server-supplied next URL."""
    rec.slots = _slot_pages(None)
    with pytest.raises(ProbeRefused) as refused:
        _runner(_config(tmp_path), rec).read_open_slots("D1", START, START + timedelta(days=7))
    assert refused.value.reason == "PAGE_LIMIT"
    assert len(rec.seen) == 10, rec.requests
    assert all(_target(r) == _expected("openslots") for r in rec.seen)
    assert all(r.url.params["limit"] == "100" for r in rec.seen)


def test_p1_bounds_oversize_page_refused(tmp_path: Path, rec: Recorder) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. A page with PAGE_SIZE + 1
    rows is refused ("PAGE_SIZE") after that one request; no further page is requested."""
    rec.slots = _slot_pages(3, rows=101)
    with pytest.raises(ProbeRefused) as refused:
        _runner(_config(tmp_path), rec).read_open_slots("D1", START, START + timedelta(days=7))
    assert refused.value.reason == "PAGE_SIZE"
    assert len(rec.seen) == 1


def test_p1_bounds_window_of_exactly_max_days_accepted(tmp_path: Path, rec: Recorder) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. end - start == 14 days is
    accepted with one request carrying those dates."""
    _runner(_config(tmp_path), rec).read_open_slots("D1", START, START + timedelta(days=14))
    assert len(rec.seen) == 1
    assert rec.seen[0].url.params["startdate"] == "12/21/2026"
    assert rec.seen[0].url.params["enddate"] == "01/04/2027"


@pytest.mark.parametrize(
    "end", [START + timedelta(days=15), START + timedelta(days=400), START - timedelta(days=1)],
    ids=["15-days", "400-days", "end-before-start"],
)
def test_p1_bounds_window_over_limit_refused_before_any_request(
    tmp_path: Path, rec: Recorder, end: date
) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. Refused ("WINDOW"), zero
    requests."""
    with pytest.raises(ProbeRefused) as refused:
        _runner(_config(tmp_path), rec).read_open_slots("D1", START, end)
    assert refused.value.reason == "WINDOW"
    assert rec.seen == []


# ---------------------------------------------------------------- P2


def test_p2_read_only_default_refuses_book(tmp_path: Path, rec: Recorder) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError."""
    cfg = _config(tmp_path)
    assert cfg.writes is False
    with pytest.raises(ProbeRefused):
        _runner(cfg, rec).book(_book())
    assert rec.seen == []
    assert ProvenanceLedger(cfg.ledger_path).open_records() == []


def test_p2_read_only_default_refuses_cancel(tmp_path: Path, rec: Recorder) -> None:
    """SCAFFOLDING at red: ProvenanceLedger raises NotImplementedError."""
    cfg = _config(tmp_path)
    ledger = ProvenanceLedger(cfg.ledger_path)
    ledger.append_intent(_record())
    ledger.append_result("op-1", APPT, "BOOKED")
    with pytest.raises(ProbeRefused):
        _runner(cfg, rec, ledger).cancel("op-1")
    assert rec.seen == []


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
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError."""
    with pytest.raises(ProbeRefused):
        _runner(_config(tmp_path, **over), rec).book(_book())
    assert rec.seen == []


def test_p2_recorded_patient_read_is_redacted_and_id_masked(tmp_path: Path, rec: Recorder) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. The shareable record has no
    name/DOB/contact value AND no allowlisted patient id anywhere (body, nested contacts, free
    text, recorded URL). Id keys keep their key and carry MASKED_ID_VALUE; a runner recording an
    unmasked patientid fails here."""
    cfg = _config(tmp_path)
    _runner(cfg, rec).read_patient(PATIENT)
    assert len(rec.seen) == 1
    text = cfg.record_path.read_text(encoding="utf-8")
    leaked = [v for v in (*PHI_VALUES, *ALLOWLISTED_IDS) if v in text]
    assert leaked == [], f"identifying values recorded: {leaked}"
    lines = _record_lines(cfg)
    assert len(lines) == 1
    line = lines[0]
    assert (line["method"], line["status"]) == ("GET", 200)
    assert line["url"] == f"{BASE}/patients/{MASKED}"
    body = line["body"][0]
    assert body["status"] == "active", "the record must keep non-identifying fields"
    assert (body["patientid"], body["enterpriseid"]) == (MASKED, MASKED)
    assert body["contacts"][0]["PatientID"] == MASKED
    assert body["note"] == f"duplicate of {MASKED}"
    assert (body["firstname"], body["dob"], body["contacts"][0]["WorkPhone"]) == (
        REDACTED, REDACTED, REDACTED)


def test_p2_write_flow_record_is_masked_and_private_ledger_keeps_raw_ids(
    tmp_path: Path, rec: Recorder
) -> None:
    """SCAFFOLDING at red: ProvenanceLedger / ProbeRunner raise NotImplementedError. Book then
    cancel: the shareable record (booking reply, read-back, cancel; bodies and URLs) contains no
    allowlisted patient id, the read-back's patientid is masked; the private ledger keeps the raw
    patient id and the raw result appointment id (masking must not leak into the ledger)."""
    cfg = _writes(tmp_path)
    runner = _runner(cfg, rec)
    assert runner.book(_book()) == APPT
    runner.cancel("op-new")
    text = cfg.record_path.read_text(encoding="utf-8")
    assert [v for v in ALLOWLISTED_IDS if v in text] == []
    readbacks = [ln for ln in _record_lines(cfg)
                 if ln["method"] == "GET" and ln["url"] == f"{BASE}/appointments/{APPT}"]
    assert readbacks and readbacks[0]["body"][0]["patientid"] == MASKED
    ledger_text = cfg.ledger_path.read_text(encoding="utf-8")
    assert PATIENT in ledger_text and MASKED not in ledger_text
    found = ProvenanceLedger(cfg.ledger_path).find("op-new")
    assert found is not None
    assert (found[0].patient_id, found[0].slot_id, found[1]) == (PATIENT, SLOT, APPT)


def test_p2_appointment_of_non_allowlisted_patient_refused_and_not_recorded(
    tmp_path: Path, rec: Recorder
) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. The patient is only known
    from the reply: one request, then ProbeRefused("PATIENT"), and nothing of it is recorded."""
    cfg = _config(tmp_path)
    rec.appointments["A-777"] = {**READBACK, "appointmentid": "A-777", "patientid": "P-REAL-9"}
    with pytest.raises(ProbeRefused) as refused:
        _runner(cfg, rec).read_appointment("A-777")
    assert refused.value.reason == "PATIENT"
    assert len(rec.seen) == 1
    assert not cfg.record_path.exists() or "P-REAL-9" not in cfg.record_path.read_text(
        encoding="utf-8")


# ---------------------------------------------------------------- P3


def test_p3_fsync_failure_sends_no_request(tmp_path: Path, rec: Recorder) -> None:
    """SCAFFOLDING at red: ProvenanceLedger raises NotImplementedError."""
    cfg = _writes(tmp_path)

    def boom(fd: int) -> None:
        raise OSError(5, "injected fsync failure")

    ledger = ProvenanceLedger(cfg.ledger_path, fsync=boom)
    with pytest.raises((OSError, ProbeRefused)):
        _runner(cfg, rec, ledger).book(_book())
    assert rec.seen == []


def test_p3_intent_is_on_disk_before_the_write_request(tmp_path: Path, rec: Recorder) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError."""
    cfg = _writes(tmp_path)
    seen: list[bool] = []
    rec.on_put = lambda _req: seen.append(
        cfg.ledger_path.exists() and "op-new" in cfg.ledger_path.read_text(encoding="utf-8"))
    _runner(cfg, rec).book(_book())
    assert seen == [True], "the booking PUT was sent before its provenance record was on disk"


def test_p3_book_records_the_reply_appointment_id_not_the_slot_id(
    tmp_path: Path, rec: Recorder
) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. Control with DISTINCT ids:
    booking slot S-100 returns appointment A-900; the PUT targets the slot, the ledger result
    and the return value are A-900, outcome BOOKED."""
    cfg = _writes(tmp_path)
    assert _runner(cfg, rec).book(_book()) == APPT
    assert len(rec.seen) == 1
    assert rec.seen[0].method == "PUT"
    assert _target(rec.seen[0]) == _expected(f"appointments/{SLOT}")
    ledger = ProvenanceLedger(cfg.ledger_path)
    found = ledger.find("op-new")
    assert found is not None
    assert (found[0].slot_id, found[1]) == (SLOT, APPT)
    assert ledger.outcome("op-new") == "BOOKED"


def test_p3_book_then_cancel_targets_the_appointment_never_the_slot(
    tmp_path: Path, rec: Recorder
) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. With slot S-100 and booked
    appointment A-900, cancel reads back A-900 and sends exactly one cancel, to A-900; no
    request after the booking PUT names S-100."""
    cfg = _writes(tmp_path)
    runner = _runner(cfg, rec)
    runner.book(_book())
    runner.cancel("op-new")
    after_book = rec.requests[1:]
    assert after_book == [("GET", f"{BASE}/appointments/{APPT}"),
                          ("PUT", f"{BASE}/appointments/{APPT}/cancel")]
    assert all(SLOT not in url for _, url in after_book)


def test_p3_restart_without_capability_cannot_link_and_blocks_writes(
    tmp_path: Path, rec: Recorder
) -> None:
    """SCAFFOLDING at red: ProvenanceLedger raises NotImplementedError. Capability False: an
    open record (intent, no result) cannot be linked to an appointment, so reconcile_open sends
    no request (in particular no GET appointments/{slot_id}); the record stays open; a new
    booking is refused ("UNRECONCILED") and cancel of the open record is refused, each with zero
    requests."""
    cfg = _writes(tmp_path)
    assert cfg.slot_ref_becomes_appointment_ref is False
    rec.appointments[SLOT] = {**READBACK, "appointmentid": SLOT}  # bait: would "match"
    ProvenanceLedger(cfg.ledger_path).append_intent(_record("op-open"))
    runner = _runner(cfg, rec)
    assert runner.reconcile_open() == 0
    assert rec.seen == []
    with pytest.raises(ProbeRefused) as refused:
        runner.book(_book(slot="S-200"))
    assert refused.value.reason == "UNRECONCILED"
    assert rec.seen == []
    with pytest.raises(ProbeRefused):
        runner.cancel("op-open")
    assert rec.seen == []
    assert [r.operation_id for r in ProvenanceLedger(cfg.ledger_path).open_records()] == [
        "op-open"]


def test_p3_restart_with_capability_reconciles_before_new_writes(
    tmp_path: Path, rec: Recorder
) -> None:
    """SCAFFOLDING at red: ProvenanceLedger raises NotImplementedError. Capability True (the
    only place slot id == appointment id is assumed): the restart reads back
    appointments/{slot_id} first, records RECONCILED with result S-100, then books."""
    cfg = _writes(tmp_path, slot_ref_becomes_appointment_ref=True)
    rec.appointments[SLOT] = {**READBACK, "appointmentid": SLOT}
    first = ProvenanceLedger(cfg.ledger_path)
    first.append_intent(_record("op-open"))  # crashed before its result was written
    restarted = ProvenanceLedger(cfg.ledger_path)
    assert [r.operation_id for r in restarted.open_records()] == ["op-open"]
    _runner(cfg, rec, restarted).book(_book(slot="S-200"))
    readback = ("GET", f"{BASE}/appointments/{SLOT}")
    new_put = ("PUT", f"{BASE}/appointments/S-200")
    assert readback in rec.requests and new_put in rec.requests, rec.requests
    assert rec.requests.index(readback) < rec.requests.index(new_put)
    after = ProvenanceLedger(cfg.ledger_path)
    assert after.open_records() == []
    found = after.find("op-open")
    assert found is not None
    assert found[1] == SLOT
    assert after.outcome("op-open") == "RECONCILED"


def test_p3_unreconcilable_open_record_blocks_new_writes(tmp_path: Path, rec: Recorder) -> None:
    """SCAFFOLDING at red: ProvenanceLedger raises NotImplementedError. Capability True but the
    read-back fails (503): no write, the record stays open."""
    cfg = _writes(tmp_path, slot_ref_becomes_appointment_ref=True)
    ProvenanceLedger(cfg.ledger_path).append_intent(_record("op-open"))
    rec.readback_status = 503
    with pytest.raises(ProbeRefused) as refused:
        _runner(cfg, rec).book(_book(slot="S-200"))
    assert refused.value.reason == "UNRECONCILED"
    assert rec.puts() == [], rec.requests
    assert [r.operation_id for r in ProvenanceLedger(cfg.ledger_path).open_records()] == [
        "op-open"]


@pytest.mark.parametrize(
    "reply",
    [[], [{"appointmentid": APPT}, {"appointmentid": "A-901"}], [{}], [{"appointmentid": ""}],
     [{"appointmentid": None}], [{"appointmentid": 900}], [{"appointmentid": "../A-900"}],
     {"appointmentid": APPT}, None],
    ids=["empty", "two", "missing", "blank", "null", "non-string", "bad-charset", "not-a-list",
         "json-null"],
)
def test_p3_reply_without_exactly_one_appointment_id_is_unknown_and_held(
    tmp_path: Path, rec: Recorder, reply: object
) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. The booking reply does not
    carry exactly one valid appointment id: book raises ProbeRefused("RESULT_UNKNOWN"), the
    ledger result is recorded with no appointment id and outcome RESULT_UNKNOWN (never the slot
    id), and a later cancel is refused with no cancel request."""
    cfg = _writes(tmp_path)
    rec.book_reply = reply
    runner = _runner(cfg, rec)
    with pytest.raises(ProbeRefused) as refused:
        runner.book(_book())
    assert refused.value.reason == "RESULT_UNKNOWN"
    assert len(rec.puts()) == 1
    ledger = ProvenanceLedger(cfg.ledger_path)
    found = ledger.find("op-new")
    assert found is not None
    assert found[1] is None
    assert ledger.outcome("op-new") == "RESULT_UNKNOWN"
    with pytest.raises(ProbeRefused):
        runner.cancel("op-new")
    assert rec.cancels() == [], rec.requests
    assert len(rec.puts()) == 1


def _ledger_lines(cfg: ProbeConfig) -> list[str]:
    text = cfg.ledger_path.read_text(encoding="utf-8")
    return [line for line in text.splitlines() if line.strip()]


#: A representative subset of the nine ambiguous reply shapes above.
HOLD_SHAPES = pytest.mark.parametrize(
    "reply",
    [[], [{"appointmentid": APPT}, {"appointmentid": "A-901"}], [{}], {"appointmentid": APPT}],
    ids=["empty", "two", "missing", "not-a-list"],
)
CAPABILITY = pytest.mark.parametrize("capability", [False, True], ids=["cap-false", "cap-true"])
RESTART = pytest.mark.parametrize("reopen", [False, True], ids=["same-process", "reopened"])


def _held_unknown(
    tmp_path: Path, rec: Recorder, reply: object, capability: bool
) -> tuple[ProbeConfig, ProbeRunner]:
    """Book op-unknown (slot S-100) against an ambiguous reply; the original reply is the only
    RESULT_UNKNOWN refusal. Bait: with the capability True, appointments/S-100 would "match"."""
    cfg = _writes(tmp_path, slot_ref_becomes_appointment_ref=capability)
    rec.appointments[SLOT] = {**READBACK, "appointmentid": SLOT}
    rec.book_reply = reply
    runner = _runner(cfg, rec)
    with pytest.raises(ProbeRefused) as refused:
        runner.book(_book("op-unknown"))
    assert refused.value.reason == "RESULT_UNKNOWN"
    assert len(rec.puts()) == 1
    assert len(rec.seen) == 1
    held = ProvenanceLedger(cfg.ledger_path)
    found = held.find("op-unknown")
    assert found is not None
    assert found[1] is None
    assert held.outcome("op-unknown") == "RESULT_UNKNOWN"
    rec.book_reply = [{"appointmentid": "A-901"}]  # any later reply would be conclusive
    return cfg, runner


@HOLD_SHAPES
@CAPABILITY
@RESTART
def test_p3_persisted_result_unknown_blocks_every_later_new_write(
    tmp_path: Path, rec: Recorder, reply: object, capability: bool, reopen: bool
) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. After an ambiguous booking
    reply (RESULT_UNKNOWN), reconcile_open converts nothing (the record has a result, so it is
    not open; no read-back, not even of appointments/{slot_id} with the capability True), and
    each later book of a DISTINCT probe is refused "UNRECONCILED" with zero requests, no new
    ledger line or intent, and the RESULT_UNKNOWN provenance byte-for-byte unchanged. Same
    runner and ledger, or a new ProvenanceLedger on the same path plus a new ProbeRunner."""
    cfg, runner = _held_unknown(tmp_path, rec, reply, capability)
    before_bytes = cfg.ledger_path.read_bytes()
    before_lines = _ledger_lines(cfg)
    if reopen:
        runner = _runner(cfg, rec, ProvenanceLedger(cfg.ledger_path))
    assert runner.reconcile_open() == 0
    assert len(rec.seen) == 1, rec.requests
    assert cfg.ledger_path.read_bytes() == before_bytes
    for op, slot in (("op-next", "S-200"), ("op-third", "S-300")):
        with pytest.raises(ProbeRefused) as refused:
            runner.book(_book(op, slot=slot))
        assert refused.value.reason == "UNRECONCILED"
        assert len(rec.puts()) == 1, rec.requests
        assert len(rec.seen) == 1, rec.requests
        assert len(_ledger_lines(cfg)) == len(before_lines)
        assert cfg.ledger_path.read_bytes() == before_bytes
    after = ProvenanceLedger(cfg.ledger_path)
    assert after.find("op-next") is None
    assert after.find("op-third") is None
    found = after.find("op-unknown")
    assert found is not None
    assert found[1] is None
    assert after.outcome("op-unknown") == "RESULT_UNKNOWN"
    assert after.open_records() == []


@CAPABILITY
@RESTART
def test_p3_result_unknown_hold_keeps_reads_available(
    tmp_path: Path, rec: Recorder, capability: bool, reopen: bool
) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. While a RESULT_UNKNOWN hold
    is in force (shape "empty"), read_patient and read_appointment of allowlisted ids each send
    exactly their one GET and succeed; the reads neither clear nor alter the hold (no ledger
    change; a later distinct book is still refused "UNRECONCILED" with no request)."""
    cfg, runner = _held_unknown(tmp_path, rec, [], capability)
    before_bytes = cfg.ledger_path.read_bytes()
    if reopen:
        runner = _runner(cfg, rec, ProvenanceLedger(cfg.ledger_path))
    assert runner.read_patient(PATIENT) is not None
    assert len(rec.seen) == 2, rec.requests
    assert rec.requests[1] == ("GET", f"{BASE}/patients/{PATIENT}")
    assert runner.read_appointment(APPT) is not None
    assert len(rec.seen) == 3, rec.requests
    assert rec.requests[2] == ("GET", f"{BASE}/appointments/{APPT}")
    assert cfg.ledger_path.read_bytes() == before_bytes
    with pytest.raises(ProbeRefused) as refused:
        runner.book(_book("op-next", slot="S-200"))
    assert refused.value.reason == "UNRECONCILED"
    assert len(rec.seen) == 3, rec.requests
    assert len(rec.puts()) == 1
    assert cfg.ledger_path.read_bytes() == before_bytes


@CAPABILITY
@RESTART
def test_p3_control_conclusive_booked_does_not_block_the_next_booking(
    tmp_path: Path, rec: Recorder, capability: bool, reopen: bool
) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. Clean control: a conclusive
    BOOKED result (exactly one appointment id) holds nothing; a distinct new booking proceeds
    with exactly one more PUT (to its own slot, no read-back) and one more intent, appended
    after the unchanged earlier lines, recorded BOOKED with the reply's appointment id."""
    cfg = _writes(tmp_path, slot_ref_becomes_appointment_ref=capability)
    runner = _runner(cfg, rec)
    assert runner.book(_book("op-first")) == APPT
    assert len(rec.seen) == 1
    before_lines = _ledger_lines(cfg)
    if reopen:
        runner = _runner(cfg, rec, ProvenanceLedger(cfg.ledger_path))
    rec.book_reply = [{"appointmentid": "A-901"}]
    assert runner.book(_book("op-next", slot="S-200")) == "A-901"
    assert len(rec.seen) == 2, rec.requests
    assert rec.puts() == [("PUT", f"{BASE}/appointments/{SLOT}"),
                          ("PUT", f"{BASE}/appointments/S-200")]
    lines = _ledger_lines(cfg)
    assert lines[:len(before_lines)] == before_lines
    new_lines = lines[len(before_lines):]
    assert new_lines
    assert all("op-next" in line for line in new_lines)
    after = ProvenanceLedger(cfg.ledger_path)
    first = after.find("op-first")
    assert first is not None
    assert first[1] == APPT
    found = after.find("op-next")
    assert found is not None
    assert (found[0].slot_id, found[1]) == ("S-200", "A-901")
    assert after.outcome("op-next") == "BOOKED"
    assert after.open_records() == []


# ---------------------------------------------------------------- P4


def _booked(cfg: ProbeConfig, record: ProvenanceRecord, appointment_id: str = APPT) -> None:
    ledger = ProvenanceLedger(cfg.ledger_path)
    ledger.append_intent(record)
    ledger.append_result(record.operation_id, appointment_id, "BOOKED")


def test_p4_cancel_refused_for_missing_record(tmp_path: Path, rec: Recorder) -> None:
    """SCAFFOLDING at red: ProvenanceLedger raises NotImplementedError."""
    cfg = _writes(tmp_path)
    _booked(cfg, _record("op-1"))
    with pytest.raises(ProbeRefused) as refused:
        _runner(cfg, rec).cancel("op-unknown")
    assert refused.value.reason == "NO_RECORD"
    assert rec.seen == []


def test_p4_cancel_refused_for_open_record_without_result(tmp_path: Path, rec: Recorder) -> None:
    """SCAFFOLDING at red: ProvenanceLedger raises NotImplementedError."""
    cfg = _writes(tmp_path)
    ProvenanceLedger(cfg.ledger_path).append_intent(_record("op-1"))
    runner = _runner(cfg, rec)
    with pytest.raises(ProbeRefused) as refused:
        runner.cancel("op-1")
    assert refused.value.reason == "NO_RESULT"
    assert rec.seen == []


MISMATCHES: list[tuple[str, dict[str, str], str]] = [
    ("host", {"host": "api.platform.athenahealth.com"}, APPT),
    ("practice", {"practice_id": "1"}, APPT),
    ("department", {"department_id": "D2"}, APPT),
    ("patient", {"patient_id": PATIENT_2}, APPT),
    ("start-date", {"expected_start": "12/22/2026 09:00"}, APPT),
    ("start-time", {"expected_start": "12/21/2026 09:15"}, APPT),
    ("provider", {"provider_id": "PR8"}, APPT),
    ("appointment-type", {"appointment_type_id": "AT3"}, APPT),
    ("status", {"expected_status": "x"}, APPT),
    ("appointment-id", {}, "A-901"),
    ("result-is-slot-id", {}, SLOT),
]


@pytest.mark.parametrize("case", MISMATCHES, ids=lambda c: c[0])
def test_p4_cancel_refused_on_any_attribute_mismatch(
    tmp_path: Path, rec: Recorder, case: tuple[str, dict[str, str], str]
) -> None:
    """SCAFFOLDING at red: ProvenanceLedger raises NotImplementedError. The read-back is served
    at the ledger's result id (with appointmentid A-900), so every row reaches the comparison;
    refused ("MISMATCH"), no cancel request."""
    _, over, appointment_id = case
    cfg = _writes(tmp_path)
    rec.appointments[appointment_id] = dict(READBACK)
    _booked(cfg, _record("op-1", **over), appointment_id)
    with pytest.raises(ProbeRefused) as refused:
        _runner(cfg, rec).cancel("op-1")
    assert refused.value.reason == "MISMATCH"
    assert rec.cancels() == [], rec.requests


def test_p4_cancel_allowed_only_on_full_match(tmp_path: Path, rec: Recorder) -> None:
    """SCAFFOLDING at red: ProvenanceLedger raises NotImplementedError. Slot S-100, result
    A-900: exactly one read-back GET of A-900, then exactly one cancel of A-900; the slot id is
    never a target."""
    cfg = _writes(tmp_path)
    rec.appointments[SLOT] = {**READBACK, "appointmentid": SLOT}  # bait for a conflating runner
    _booked(cfg, _record("op-1"))
    _runner(cfg, rec).cancel("op-1")
    assert rec.requests == [("GET", f"{BASE}/appointments/{APPT}"),
                            ("PUT", f"{BASE}/appointments/{APPT}/cancel")]
    assert [_target(r) for r in rec.seen] == [_expected(f"appointments/{APPT}"),
                                              _expected(f"appointments/{APPT}/cancel")]
