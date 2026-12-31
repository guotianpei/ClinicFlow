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
P2  Read-only default and write-mode gate over BOTH write entry points (book and cancel; pinned
    reasons READ_ONLY / WRITE_EXCEPTION, zero requests, ledger byte-identical); the shareable
    record is redacted AND id-masked (bodies and recorded URLs); the private ledger keeps raw ids.
P3  Write-ahead provenance; the booking RESULT is the reply's appointment id (distinct from the
    slot id); restart reconciliation is possible only with slot_ref_becomes_appointment_ref; a
    reply without exactly one appointment id is RESULT_UNKNOWN and held; a persisted
    RESULT_UNKNOWN blocks every later new write ("UNRECONCILED", no request, no new intent,
    provenance unchanged) in the same process and after a ledger reopen, for both capability
    settings, while reads stay available; a conclusive BOOKED result does not block.
    v1r21 (Codex dc295cc2): P3d the booking intent is DURABLE at the booking PUT (the last
    injected fsync before the PUT saw exactly the bytes on disk, and those fsynced bytes hold the
    complete intent record), on a fresh and on an existing ledger; P3e the booking PUT carries
    exactly the synthetic form (patientid, departmentid, appointmenttypeid), form-encoded, for
    two distinguishable probes. v1r22 (Codex 37b845e5): the fsync seam is descriptor-aware;
    only an fsync whose descriptor IS the ledger file (same device and inode, regular file)
    counts as durability for P3d and the P4 cancellation rows; a sync of another file or of the
    directory never does (control: test_p4_fsync_recorder_counts_only_the_ledger_file_...).
P4  Cancel only on a full read-back of the RESULT appointment id; never sent to the slot id.
    Cancellation durability: read-back GET, then a durable (fsynced) cancel_intent, then the
    PUT, then a cancel_result; append/fsync failure sends no PUT ("LEDGER"); a lost or
    inconclusive reply is CANCEL_UNKNOWN, held, never resent and never CANCELLED; the booking
    record/result is never overwritten. The cancel_result is fsynced before cancel returns or
    raises; a result append/fsync failure after the PUT is CANCEL_UNKNOWN, held in memory and on
    restart, never retried. Section 9 cleanup: a DIFFERENT conclusively BOOKED record may be
    cancelled during a RESULT_UNKNOWN-only hold (same gate, intent and read-back), never the held
    record, and later bookings stay refused; with any open booking or uncertain cancellation
    (alone or mixed with RESULT_UNKNOWN) every cancel is refused before any request.
P5  v1r29 (Codex 68b10df8 R1): the target boundary holds on the ACTUAL requests. With an
    injected client that follows redirects, a 307 from the Preview target to an outside
    host or another practice is never followed: reads raise for the 307 after exactly one
    request; a redirected booking PUT is RESULT_UNKNOWN and a redirected cancel PUT is
    CANCEL_UNKNOWN (held, never resent); control: the same client works with no redirect.
Red for every P1-P5 test: SCAFFOLDING (ProvenanceLedger / ProbeRunner raise
NotImplementedError("VBC skeleton")).
"""

from __future__ import annotations

import dataclasses
import json
import os
import stat
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Final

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
            "appointments": [{"slotid": f"S-{offset + i}"} for i in range(rows)],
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
        #: Called at the moment an appointment read-back GET / a cancel PUT reaches the transport.
        self.on_readback: Callable[[httpx.Request], None] | None = None
        self.on_cancel: Callable[[httpx.Request], None] | None = None
        #: Replaces the cancel reply (may raise, e.g. httpx.ConnectError, for a lost response).
        self.cancel_reply: Callable[[httpx.Request], httpx.Response] | None = None

    @property
    def requests(self) -> list[tuple[str, str]]:
        return [(r.method, str(r.url)) for r in self.seen]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        path = request.url.path
        if request.method == "GET" and path.endswith("/appointments/open"):
            return self.slots(request)
        if request.method == "GET" and "/patients/" in path:
            return httpx.Response(200, json=PATIENT_BODY)
        if request.method == "GET" and "/appointments/" in path:
            if self.on_readback is not None:
                self.on_readback(request)
            if self.readback_status != 200:
                return httpx.Response(self.readback_status, json={"error": "unavailable"})
            found = self.appointments.get(path.rsplit("/", 1)[1])
            if found is None:
                return httpx.Response(404, json={"error": "not found"})
            return httpx.Response(200, json=[dict(found)])
        if request.method == "PUT" and path.endswith("/cancel"):
            if self.on_cancel is not None:
                self.on_cancel(request)
            if self.cancel_reply is not None:
                return self.cancel_reply(request)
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


def test_p0_cancel_contract_constants() -> None:
    """Passes at red (pure contract values). The cancellation transition has its own ledger
    entry kinds, outcomes and states; a cancellation is never a booking outcome; the refusal
    codes it uses exist; the hold wording is "every new booking" with the cleanup exception."""
    assert vbc_probe.CANCEL_INTENT_KIND == "cancel_intent"
    assert vbc_probe.CANCEL_RESULT_KIND == "cancel_result"
    assert sorted(vbc_probe.CANCEL_OUTCOMES) == ["CANCELLED", "CANCEL_UNKNOWN"]
    assert sorted(vbc_probe.CANCEL_STATES) == ["CANCELLED", "CANCEL_PENDING", "CANCEL_UNKNOWN"]
    assert sorted(vbc_probe.UNCERTAIN_CANCEL_STATES) == ["CANCEL_PENDING", "CANCEL_UNKNOWN"]
    assert not (vbc_probe.OUTCOMES & vbc_probe.CANCEL_OUTCOMES)
    assert {"READ_ONLY", "WRITE_EXCEPTION", "LEDGER", "CANCEL_UNKNOWN", "NO_RESULT",
            "MISMATCH"} <= vbc_probe.REFUSAL_REASONS
    doc = " ".join((vbc_probe.__doc__ or "").split())
    assert "every new booking" in doc
    assert "every new write" not in doc
    assert "DIFFERENT, conclusively BOOKED record" in doc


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
        runner.read_open_slots("D1", START, START + timedelta(days=7), appointment_type_id="AT2")
        path = "appointments/open"
        params = {"departmentid": "D1", "appointmenttypeid": "AT2",
                  "startdate": "12/21/2026", "enddate": "12/28/2026",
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
        return runner.read_open_slots(
            "D1", START, START + timedelta(days=1), appointment_type_id="AT2"
        )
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
            runner.read_open_slots(bad, START, START + timedelta(days=1), appointment_type_id="AT2")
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
    rows = _runner(_config(tmp_path), rec).read_open_slots(
        "D1", START, START + timedelta(days=7), appointment_type_id="AT2"
    )
    assert len(rec.seen) == 10, rec.requests
    for k, request in enumerate(rec.seen):
        assert _target(request) == _expected("appointments/open")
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
        _runner(_config(tmp_path), rec).read_open_slots(
            "D1", START, START + timedelta(days=7), appointment_type_id="AT2"
        )
    assert refused.value.reason == "PAGE_LIMIT"
    assert len(rec.seen) == 10, rec.requests
    assert all(_target(r) == _expected("appointments/open") for r in rec.seen)
    assert all(r.url.params["limit"] == "100" for r in rec.seen)


def test_p1_bounds_oversize_page_refused(tmp_path: Path, rec: Recorder) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. A page with PAGE_SIZE + 1
    rows is refused ("PAGE_SIZE") after that one request; no further page is requested."""
    rec.slots = _slot_pages(3, rows=101)
    with pytest.raises(ProbeRefused) as refused:
        _runner(_config(tmp_path), rec).read_open_slots(
            "D1", START, START + timedelta(days=7), appointment_type_id="AT2"
        )
    assert refused.value.reason == "PAGE_SIZE"
    assert len(rec.seen) == 1


def test_p1_bounds_window_of_exactly_max_days_accepted(tmp_path: Path, rec: Recorder) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. end - start == 14 days is
    accepted with one request carrying those dates."""
    _runner(_config(tmp_path), rec).read_open_slots(
        "D1", START, START + timedelta(days=14), appointment_type_id="AT2"
    )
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
        _runner(_config(tmp_path), rec).read_open_slots("D1", START, end, appointment_type_id="AT2")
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


def _ledger_bytes(cfg: ProbeConfig) -> bytes:
    return cfg.ledger_path.read_bytes() if cfg.ledger_path.exists() else b""


WRITE_GATE_NEGATIVES = pytest.mark.parametrize(
    ("over", "reason"),
    [({"writes": True, "write_exception": None}, "WRITE_EXCEPTION"),
     ({"writes": True, "write_exception": "OD-2026-12-17"}, "WRITE_EXCEPTION"),
     ({"writes": True, "write_exception": ""}, "WRITE_EXCEPTION"),
     ({"writes": True, "write_exception": EXCEPTION + " "}, "WRITE_EXCEPTION"),
     ({"writes": False, "write_exception": EXCEPTION}, "READ_ONLY"),
     ({"writes": False, "write_exception": None}, "READ_ONLY")],
    ids=["writes-no-exception", "writes-wrong-exception", "writes-empty-exception",
         "writes-padded-exception", "exception-without-writes", "read-only-default"],
)


@WRITE_GATE_NEGATIVES
@pytest.mark.parametrize("entry", ["book", "cancel"])
def test_p2_write_mode_needs_flag_and_exception(
    tmp_path: Path, rec: Recorder, over: dict[str, Any], reason: str, entry: str
) -> None:
    """SCAFFOLDING at red: ProvenanceLedger / ProbeRunner raise NotImplementedError. BOTH write
    entry points (book and cancel) are gated by the writes flag AND the exact write exception.
    For cancel, op-1 is a conclusive BOOKED record (result A-900) whose read-back fully matches,
    so nothing but the gate can refuse it. Refused with the pinned reason before ANY request (not
    even the read-back GET); the ledger is byte-identical."""
    cfg = _config(tmp_path, **over)
    if entry == "cancel":
        _booked(cfg, _record("op-1"))
    before = _ledger_bytes(cfg)
    runner = _runner(cfg, rec)
    with pytest.raises(ProbeRefused) as refused:
        if entry == "book":
            runner.book(_book())
        else:
            runner.cancel("op-1")
    assert refused.value.reason == reason
    assert rec.seen == [], rec.requests
    assert _ledger_bytes(cfg) == before


def test_p2_control_write_gate_open_allows_cancel(tmp_path: Path, rec: Recorder) -> None:
    """SCAFFOLDING at red: ProvenanceLedger raises NotImplementedError. Clean control for the
    gate rows: the same BOOKED op-1 with writes True and the exact exception is cancelled
    (exactly the read-back GET then the cancel PUT, both to A-900)."""
    cfg = _writes(tmp_path)
    _booked(cfg, _record("op-1"))
    _runner(cfg, rec).cancel("op-1")
    assert rec.requests == [("GET", f"{BASE}/appointments/{APPT}"),
                            ("PUT", f"{BASE}/appointments/{APPT}/cancel")]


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


class _OtherIdRecorder(Recorder):
    """The patient read answers a body whose id keys carry values that are NOT allowlisted
    patient ids (an enterprise id and a nested patient_id of another record), so only key masking
    (not the allowlisted-string replacement) can keep them out of the shareable record."""

    BODY: list[dict[str, Any]] = [{
        "patientid": PATIENT, "enterpriseid": "E-4401", "status": "active",
        "related": [{"patient_id": "P-OTHER-3", "kind": "guarantor"}],
    }]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and "/patients/" in request.url.path:
            self.seen.append(request)
            return httpx.Response(200, json=self.BODY)
        return super().__call__(request)


def test_p2b_id_keys_are_masked_even_when_the_value_is_not_an_allowlisted_id(
    tmp_path: Path,
) -> None:
    """v1r28 (green fault campaign P14). MASKED_ID_KEYS are masked by KEY, whatever the value:
    an enterpriseid and a nested patient_id whose values are not allowlisted patient ids are
    still recorded as MASKED_ID_VALUE, and their raw values appear nowhere in the record."""
    cfg = _config(tmp_path)
    rec = _OtherIdRecorder()
    _runner(cfg, rec).read_patient(PATIENT)
    assert len(rec.seen) == 1
    text = cfg.record_path.read_text(encoding="utf-8")
    assert [v for v in ("E-4401", "P-OTHER-3", PATIENT) if v in text] == []
    (line,) = _record_lines(cfg)
    body = line["body"][0]
    assert (body["patientid"], body["enterpriseid"]) == (MASKED, MASKED)
    assert body["related"][0] == {"patient_id": MASKED, "kind": "guarantor"}
    assert body["status"] == "active"


def test_p2c_appointment_of_non_allowlisted_patient_records_nothing(
    tmp_path: Path, rec: Recorder
) -> None:
    """v1r28 (green fault campaign P17). A refused appointment read ("PATIENT") leaves NO line
    in the shareable record at all, masked or not: not only the raw id, the response itself is
    not recorded. Control: an allowlisted appointment read in the same runner IS recorded."""
    cfg = _config(tmp_path)
    rec.appointments["A-777"] = {**READBACK, "appointmentid": "A-777", "patientid": "P-REAL-9"}
    runner = _runner(cfg, rec)
    with pytest.raises(ProbeRefused) as refused:
        runner.read_appointment("A-777")
    assert refused.value.reason == "PATIENT"
    assert len(rec.seen) == 1
    assert not cfg.record_path.exists() or _record_lines(cfg) == []
    assert runner.read_appointment(APPT) is not None
    assert len(rec.seen) == 2
    assert [ln["url"] for ln in _record_lines(cfg)] == [f"{BASE}/appointments/{APPT}"]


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


def _ledger_from_bytes(tmp_path: Path, name: str, data: bytes) -> ProvenanceLedger:
    """A ledger over a COPY of `data` (e.g. an fsync snapshot), so what those exact bytes hold
    is read through the contract's own `find` / `outcome`."""
    path = tmp_path / name
    path.write_bytes(data)
    return ProvenanceLedger(path)


@pytest.mark.parametrize("existing", [False, True], ids=["fresh-ledger", "existing-ledger"])
def test_p3d_booking_intent_is_durable_before_the_booking_put(
    tmp_path: Path, rec: Recorder, existing: bool
) -> None:
    """P3d (v1r21, Codex dc295cc2 F1; design C5 write-ahead, M34/M75). SCAFFOLDING at red.
    Observed at the transport with the injected fsync seam: when the booking PUT arrives,
    (a) at least one fsync of the LEDGER FILE's own descriptor has completed (v1r22: a sync of
    another file or of the directory does not count) and the LAST such one saw exactly the bytes
    on disk at that moment (nothing unsynced at the PUT); (b) those bytes keep every earlier line
    and add exactly one booking intent; (c) the fsynced snapshot itself, read as a ledger, holds the
    complete intent record (every ProvenanceRecord field) with no result yet. With an EXISTING
    ledger (a conclusive BOOKED op-1 written first), syncing the earlier record cannot count: an
    fsync taken before the new intent was written leaves the last snapshot at the old bytes."""
    cfg = _writes(tmp_path)
    if existing:
        _booked(cfg, _record("op-1"))
    before = _ledger_bytes(cfg)
    fsync = FsyncRecorder(cfg.ledger_path)
    at_put: list[tuple[bytes, int]] = []
    rec.on_put = lambda _r: at_put.append((_ledger_bytes(cfg), len(fsync.snapshots)))
    assert _runner(cfg, rec, ProvenanceLedger(cfg.ledger_path, fsync=fsync)).book(_book()) == APPT
    assert len(at_put) == 1, at_put
    put_bytes, put_fsyncs = at_put[0]
    assert put_fsyncs >= 1, "the booking PUT was sent before any fsync"
    synced = fsync.snapshots[put_fsyncs - 1]
    assert synced == put_bytes, "unsynced ledger bytes at the booking PUT"
    assert put_bytes[:len(before)] == before, "earlier ledger lines were rewritten"
    added = [ln for ln in put_bytes[len(before):].decode("utf-8").splitlines() if ln.strip()]
    assert len(added) == 1, added
    snap = _ledger_from_bytes(tmp_path, "snapshot.jsonl", synced)
    assert snap.find("op-new") == (_record("op-new"), None)
    assert snap.outcome("op-new") is None
    assert [r.operation_id for r in snap.open_records()] == ["op-new"]
    if existing:
        assert snap.find("op-1") == (_record("op-1"), APPT)


BOOK_FORM_PROBES = pytest.mark.parametrize(("probe", "form"), [
    (_book(), {"patientid": PATIENT, "departmentid": "D1", "appointmenttypeid": "AT2"}),
    (BookProbe(operation_id="op-b", department_id="D7", patient_id=PATIENT_2, slot_id="S-101",
               expected_start="12/22/2026 14:30", provider_id="PR8", appointment_type_id="AT9",
               expected_status="f"),
     {"patientid": PATIENT_2, "departmentid": "D7", "appointmenttypeid": "AT9"}),
], ids=["probe-a", "probe-b"])


@BOOK_FORM_PROBES
def test_p3e_booking_put_sends_exactly_the_synthetic_form(
    tmp_path: Path, rec: Recorder, probe: BookProbe, form: dict[str, str]
) -> None:
    """P3e (v1r21, Codex dc295cc2 F2; synthetic transport contract "book: PUT .../appointments/
    {slot_id} (form: patientid, departmentid, appointmenttypeid)", M76). SCAFFOLDING at red.
    The ONE outbound booking request, as the transport received it: PUT to exactly
    appointments/{slot_id}, Content-Type application/x-www-form-urlencoded, and a body that
    decodes (strict, blank values kept) to exactly the three fields with this probe's values.
    Two probes with different patient, department, type and slot catch a constant or default
    substitution."""
    from urllib.parse import parse_qs

    cfg = _writes(tmp_path)
    assert _runner(cfg, rec).book(probe) == APPT
    assert len(rec.seen) == 1, rec.requests
    request = rec.seen[0]
    assert request.method == "PUT"
    assert _target(request) == _expected(f"appointments/{probe.slot_id}")
    assert request.url.query == b""
    content_type = request.headers.get("content-type", "")
    assert content_type.split(";")[0].strip() == "application/x-www-form-urlencoded", content_type
    decoded = parse_qs(request.content.decode("ascii"), keep_blank_values=True,
                       strict_parsing=True)
    assert decoded == {key: [value] for key, value in form.items()}, decoded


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
    tmp_path: Path, rec: Recorder, reply: object, capability: bool,
    booked_first: ProvenanceRecord | None = None,
) -> tuple[ProbeConfig, ProbeRunner]:
    """Book op-unknown (slot S-100) against an ambiguous reply; the original reply is the only
    RESULT_UNKNOWN refusal. Bait: with the capability True, appointments/S-100 would "match".
    `booked_first`: a conclusive BOOKED record (result A-900) written to the ledger before the
    runner exists, so the runner sees it in the same-process case too."""
    cfg = _writes(tmp_path, slot_ref_becomes_appointment_ref=capability)
    if booked_first is not None:
        _booked(cfg, booked_first)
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
def test_p3f_result_unknown_hold_keeps_open_slot_reads_available(
    tmp_path: Path, rec: Recorder, capability: bool, reopen: bool
) -> None:
    """v1r28 (green fault campaign P21b). While a RESULT_UNKNOWN hold is in force,
    read_open_slots sends exactly its one appointments/open GET and returns the rows; the read
    neither clears nor alters the hold (ledger byte-identical; a later distinct book is still
    refused "UNRECONCILED" with no request)."""
    cfg, runner = _held_unknown(tmp_path, rec, [], capability)
    before_bytes = cfg.ledger_path.read_bytes()
    if reopen:
        runner = _runner(cfg, rec, ProvenanceLedger(cfg.ledger_path))
    rows = runner.read_open_slots("D1", START, START + timedelta(days=1), appointment_type_id="AT2")
    assert [r["slotid"] for r in rows] == ["S-0", "S-1", "S-2"]
    assert len(rec.seen) == 2, rec.requests
    assert _target(rec.seen[1]) == _expected("appointments/open")
    assert cfg.ledger_path.read_bytes() == before_bytes
    with pytest.raises(ProbeRefused) as refused:
        runner.book(_book("op-next", slot="S-200"))
    assert refused.value.reason == "UNRECONCILED"
    assert len(rec.seen) == 2, rec.requests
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


# ---------------------------------------------------------------- P4 cancellation durability

GET_A900 = ("GET", f"{BASE}/appointments/{APPT}")
PUT_A900_CANCEL = ("PUT", f"{BASE}/appointments/{APPT}/cancel")


LEDGER_FILE: Final = "ledger-file"
LEDGER_DIR: Final = "ledger-dir"
OTHER_FD: Final = "other"


class FsyncRecorder:
    """Injected ledger fsync (v1r22, Codex 37b845e5: descriptor-aware). Performs the real fsync,
    then classifies the descriptor by identity: `fstat(fd)` is a REGULAR file with the same
    (st_dev, st_ino) as `stat(path)` -> LEDGER_FILE; a directory with the identity of
    `path.parent` -> LEDGER_DIR; anything else -> OTHER_FD. Every completed fsync is kept in
    `events` as (kind, snapshot-or-None); `snapshots` holds the ledger bytes ONLY for LEDGER_FILE
    events, so durability rows (booking P3d, cancel P4) count a sync of the ledger file itself and
    never a sync of another file or of the directory (a valid directory sync after creating the
    file is recorded, not rejected). `fail=True` raises an injected OSError instead;
    `fail_when(bytes_on_disk)` raises only for the fsync calls it selects (e.g. the one whose file
    already holds the cancel_result line)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.snapshots: list[bytes] = []
        self.events: list[tuple[str, bytes | None]] = []
        self.fail = False
        self.fail_when: Callable[[bytes], bool] | None = None

    def _kind(self, fd: int) -> str:
        st = os.fstat(fd)
        if stat.S_ISREG(st.st_mode):
            try:
                ledger = os.stat(self.path)
            except FileNotFoundError:
                return OTHER_FD
            same = (st.st_dev, st.st_ino) == (ledger.st_dev, ledger.st_ino)
            return LEDGER_FILE if same and stat.S_ISREG(ledger.st_mode) else OTHER_FD
        if stat.S_ISDIR(st.st_mode):
            parent = os.stat(self.path.parent)
            return LEDGER_DIR if (st.st_dev, st.st_ino) == (parent.st_dev, parent.st_ino) else (
                OTHER_FD)
        return OTHER_FD

    def __call__(self, fd: int) -> None:
        on_disk = self.path.read_bytes() if self.path.exists() else b""
        if self.fail or (self.fail_when is not None and self.fail_when(on_disk)):
            raise OSError(5, "injected fsync failure")
        os.fsync(fd)
        kind = self._kind(fd)
        snapshot = self.path.read_bytes() if kind == LEDGER_FILE else None
        self.events.append((kind, snapshot))
        if snapshot is not None:
            self.snapshots.append(snapshot)


def test_p4_fsync_recorder_counts_only_the_ledger_file_descriptor_control(tmp_path: Path) -> None:
    """Control (passes at red; no vbc code): the SAME FsyncRecorder used by P3d and P4, driven
    with real descriptors. A sync of an unrelated regular file in the same directory and of an
    unrelated directory records OTHER_FD with no snapshot; a sync of the ledger's directory records
    LEDGER_DIR with no snapshot; only a sync of the ledger file's own descriptor records
    LEDGER_FILE with a snapshot equal to the ledger bytes; a hard-link-free copy with the same
    bytes is still OTHER_FD (identity, not content, decides)."""
    ledger = tmp_path / "provenance.jsonl"
    ledger.write_bytes(b'{"x": 1}\n')
    other = tmp_path / "other.jsonl"
    other.write_bytes(ledger.read_bytes())
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    recorder = FsyncRecorder(ledger)

    def sync(path: Path, flags: int) -> None:
        fd = os.open(path, flags)
        try:
            recorder(fd)
        finally:
            os.close(fd)

    sync(other, os.O_RDONLY)
    sync(elsewhere, os.O_RDONLY)
    sync(tmp_path, os.O_RDONLY)
    assert recorder.snapshots == [], recorder.events
    sync(ledger, os.O_RDONLY)
    assert recorder.events == [(OTHER_FD, None), (OTHER_FD, None), (LEDGER_DIR, None),
                               (LEDGER_FILE, ledger.read_bytes())]
    assert recorder.snapshots == [ledger.read_bytes()]


class FailingCancelAppend(ProvenanceLedger):
    """A ledger whose cancel-intent append fails (e.g. disk full); booking entries unaffected."""

    def append_cancel_intent(self, operation_id: str, appointment_id: str) -> None:
        raise OSError(28, "injected cancel-intent append failure")


def _appended(cfg: ProbeConfig, before: bytes) -> list[dict[str, Any]]:
    """The ledger lines appended after `before`; the earlier bytes must be preserved exactly."""
    now = _ledger_bytes(cfg)
    assert now[:len(before)] == before, "earlier ledger lines were rewritten"
    tail = now[len(before):].decode("utf-8")
    return [json.loads(line) for line in tail.splitlines() if line.strip()]


def test_p4_cancel_intent_is_durable_before_the_cancel_put(tmp_path: Path, rec: Recorder) -> None:
    """SCAFFOLDING at red: ProvenanceLedger raises NotImplementedError. Ordering observed at the
    transport: at the read-back GET the ledger is unchanged and nothing has been fsynced (the GET
    precedes the intent); at the cancel PUT exactly one new line (cancel_intent, op-1, A-900) is
    on disk, a fresh ledger reads CANCEL_PENDING, at least one fsync ran and the last fsync saw
    exactly the bytes on disk at PUT time (the intent was fsynced before the PUT)."""
    cfg = _writes(tmp_path)
    _booked(cfg, _record("op-1"))
    before = _ledger_bytes(cfg)
    fsync = FsyncRecorder(cfg.ledger_path)
    at_get: list[tuple[bytes, int]] = []
    at_put: list[tuple[bytes, int, str | None]] = []
    rec.on_readback = lambda _r: at_get.append((_ledger_bytes(cfg), len(fsync.snapshots)))
    rec.on_cancel = lambda _r: at_put.append((
        _ledger_bytes(cfg), len(fsync.snapshots),
        ProvenanceLedger(cfg.ledger_path).cancel_state("op-1")))
    _runner(cfg, rec, ProvenanceLedger(cfg.ledger_path, fsync=fsync)).cancel("op-1")
    assert rec.requests == [GET_A900, PUT_A900_CANCEL]
    assert at_get == [(before, 0)], "the read-back GET must precede the cancel intent"
    assert len(at_put) == 1
    put_bytes, put_fsyncs, put_state = at_put[0]
    assert put_state == "CANCEL_PENDING"
    assert put_fsyncs >= 1, "the cancel PUT was sent before any fsync"
    assert fsync.snapshots[put_fsyncs - 1] == put_bytes, "unsynced ledger bytes at the PUT"
    assert put_bytes[:len(before)] == before
    intent = [json.loads(ln) for ln in put_bytes[len(before):].decode().splitlines() if ln.strip()]
    assert len(intent) == 1
    assert intent[0]["kind"] == "cancel_intent"
    assert (intent[0]["operation_id"], intent[0]["appointment_id"]) == ("op-1", APPT)


@pytest.mark.parametrize("failure", ["append", "fsync"])
def test_p4_cancel_intent_append_or_fsync_failure_sends_no_cancel_put(
    tmp_path: Path, rec: Recorder, failure: str
) -> None:
    """SCAFFOLDING at red: ProvenanceLedger raises NotImplementedError. The cancel intent cannot
    be made durable (append raises, or fsync raises): ProbeRefused("LEDGER") after the read-back
    GET and with NO cancel PUT; the booking lines are preserved and the booking record/result is
    unchanged (op-1, A-900, BOOKED); the operation is never CANCELLED."""
    cfg = _writes(tmp_path)
    _booked(cfg, _record("op-1"))
    before = _ledger_bytes(cfg)
    if failure == "append":
        ledger: ProvenanceLedger = FailingCancelAppend(cfg.ledger_path)
    else:
        fsync = FsyncRecorder(cfg.ledger_path)
        fsync.fail = True
        ledger = ProvenanceLedger(cfg.ledger_path, fsync=fsync)
    with pytest.raises(ProbeRefused) as refused:
        _runner(cfg, rec, ledger).cancel("op-1")
    assert refused.value.reason == "LEDGER"
    assert rec.requests == [GET_A900]
    assert rec.cancels() == []
    assert _ledger_bytes(cfg)[:len(before)] == before
    after = ProvenanceLedger(cfg.ledger_path)
    assert after.find("op-1") == (_record("op-1"), APPT)
    assert after.outcome("op-1") == "BOOKED"
    assert after.cancel_state("op-1") != "CANCELLED"


def test_p4_successful_cancel_appends_intent_and_result_and_keeps_the_booking(
    tmp_path: Path, rec: Recorder
) -> None:
    """SCAFFOLDING at red: ProvenanceLedger raises NotImplementedError. Exactly [GET A-900,
    PUT A-900/cancel]; the ledger gains exactly a cancel_intent (op-1, A-900) and a
    cancel_result (op-1, CANCELLED) after byte-identical earlier lines; find() still returns
    the original booking (record, A-900), outcome BOOKED; cancel_state goes None -> CANCELLED.
    Control: a conclusive cancellation holds nothing, so a distinct new booking proceeds."""
    cfg = _writes(tmp_path)
    _booked(cfg, _record("op-1"))
    before = _ledger_bytes(cfg)
    assert ProvenanceLedger(cfg.ledger_path).cancel_state("op-1") is None
    _runner(cfg, rec).cancel("op-1")
    assert rec.requests == [GET_A900, PUT_A900_CANCEL]
    lines = _appended(cfg, before)
    assert [ln["kind"] for ln in lines] == ["cancel_intent", "cancel_result"]
    assert [ln["operation_id"] for ln in lines] == ["op-1", "op-1"]
    assert lines[0]["appointment_id"] == APPT
    assert lines[1]["outcome"] == "CANCELLED"
    after = ProvenanceLedger(cfg.ledger_path)
    assert after.find("op-1") == (_record("op-1"), APPT)
    assert after.outcome("op-1") == "BOOKED"
    assert after.cancel_state("op-1") == "CANCELLED"
    assert after.open_records() == []
    rec.book_reply = [{"appointmentid": "A-901"}]
    assert _runner(cfg, rec).book(_book("op-next", slot="S-200")) == "A-901"
    assert rec.puts()[-1] == ("PUT", f"{BASE}/appointments/S-200")


def _lost_connect(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("injected: connection lost", request=request)


def _lost_timeout(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("injected: response lost", request=request)


LOST_CANCEL: list[tuple[str, Callable[[httpx.Request], httpx.Response]]] = [
    ("connect-error", _lost_connect),
    ("read-timeout", _lost_timeout),
    ("http-503", lambda _r: httpx.Response(503, json={"error": "unavailable"})),
    ("http-500", lambda _r: httpx.Response(500, text="")),
    ("not-json", lambda _r: httpx.Response(200, text="<html>ok</html>")),
    ("wrong-shape", lambda _r: httpx.Response(200, json={"status": "pending"})),
]


@pytest.mark.parametrize("loss", LOST_CANCEL, ids=lambda c: c[0])
@CAPABILITY
@RESTART
def test_p4_lost_cancel_is_cancel_unknown_held_and_never_resent(
    tmp_path: Path, rec: Recorder,
    loss: tuple[str, Callable[[httpx.Request], httpx.Response]], capability: bool, reopen: bool,
) -> None:
    """SCAFFOLDING at red: ProvenanceLedger raises NotImplementedError. The cancel PUT's
    response is lost or inconclusive: ProbeRefused("CANCEL_UNKNOWN"), the ledger gains the
    intent and a CANCEL_UNKNOWN result (never CANCELLED). Then (same runner, or a new ledger and
    runner on the same path): reconcile_open sends nothing and changes nothing (no resent PUT,
    no read-back even of the slot bait with the capability True); a repeated cancel of op-1 and
    a cancel of a different BOOKED op-2 are refused "UNRECONCILED" with zero requests; a new
    booking is refused "UNRECONCILED" (an uncertain cancel is an unresolved write); the
    booking record/result of op-1 is unchanged."""
    cfg = _writes(tmp_path, slot_ref_becomes_appointment_ref=capability)
    rec.appointments[SLOT] = {**READBACK, "appointmentid": SLOT}
    rec.appointments["A-902"] = {**READBACK, "appointmentid": "A-902"}
    _booked(cfg, _record("op-1"))
    _booked(cfg, _record("op-2", slot_id="S-050"), "A-902")
    rec.cancel_reply = loss[1]
    runner = _runner(cfg, rec)
    before = _ledger_bytes(cfg)
    with pytest.raises(ProbeRefused) as refused:
        runner.cancel("op-1")
    assert refused.value.reason == "CANCEL_UNKNOWN"
    assert rec.requests == [GET_A900, PUT_A900_CANCEL]
    lines = _appended(cfg, before)
    assert [ln["kind"] for ln in lines] == ["cancel_intent", "cancel_result"]
    assert lines[1]["outcome"] == "CANCEL_UNKNOWN"
    held = _ledger_bytes(cfg)
    if reopen:
        runner = _runner(cfg, rec, ProvenanceLedger(cfg.ledger_path))
    assert runner.reconcile_open() == 0
    assert len(rec.seen) == 2, rec.requests
    assert _ledger_bytes(cfg) == held
    for op in ("op-1", "op-2"):
        with pytest.raises(ProbeRefused) as again:
            runner.cancel(op)
        assert again.value.reason == "UNRECONCILED"
        assert len(rec.seen) == 2, rec.requests
    with pytest.raises(ProbeRefused) as booking:
        runner.book(_book("op-next", slot="S-200"))
    assert booking.value.reason == "UNRECONCILED"
    assert len(rec.seen) == 2, rec.requests
    assert _ledger_bytes(cfg) == held
    after = ProvenanceLedger(cfg.ledger_path)
    assert after.cancel_state("op-1") == "CANCEL_UNKNOWN"
    assert after.cancel_state("op-2") is None
    assert after.find("op-1") == (_record("op-1"), APPT)
    assert after.outcome("op-1") == "BOOKED"
    assert after.find("op-next") is None


@CAPABILITY
def test_p4_persisted_cancel_pending_holds_and_is_never_resent(
    tmp_path: Path, rec: Recorder, capability: bool
) -> None:
    """SCAFFOLDING at red: ProvenanceLedger raises NotImplementedError. A crash after the
    durable cancel intent and before any cancel result (intent only on disk): on restart
    cancel_state is CANCEL_PENDING; reconcile_open sends nothing and changes nothing; a repeated
    cancel and a new booking are each refused "UNRECONCILED" with zero requests; the state stays
    CANCEL_PENDING (never CANCELLED) and the booking result is unchanged."""
    cfg = _writes(tmp_path, slot_ref_becomes_appointment_ref=capability)
    rec.appointments[SLOT] = {**READBACK, "appointmentid": SLOT}
    _booked(cfg, _record("op-1"))
    ProvenanceLedger(cfg.ledger_path).append_cancel_intent("op-1", APPT)
    held = _ledger_bytes(cfg)
    runner = _runner(cfg, rec, ProvenanceLedger(cfg.ledger_path))
    assert ProvenanceLedger(cfg.ledger_path).cancel_state("op-1") == "CANCEL_PENDING"
    assert runner.reconcile_open() == 0
    assert rec.seen == []
    with pytest.raises(ProbeRefused) as again:
        runner.cancel("op-1")
    assert again.value.reason == "UNRECONCILED"
    assert rec.seen == []
    with pytest.raises(ProbeRefused) as booking:
        runner.book(_book("op-next", slot="S-200"))
    assert booking.value.reason == "UNRECONCILED"
    assert rec.seen == []
    assert _ledger_bytes(cfg) == held
    after = ProvenanceLedger(cfg.ledger_path)
    assert after.cancel_state("op-1") == "CANCEL_PENDING"
    assert after.find("op-1") == (_record("op-1"), APPT)
    assert after.outcome("op-1") == "BOOKED"


# ---------------------------------------------------------------- P4 cancel result durability

RESULT_REPLIES: list[tuple[str, Callable[[httpx.Request], httpx.Response] | None, str]] = [
    ("cancelled", None, "CANCELLED"),
    ("http-503", lambda _r: httpx.Response(503, json={"error": "unavailable"}), "CANCEL_UNKNOWN"),
    ("connect-error", _lost_connect, "CANCEL_UNKNOWN"),
    ("wrong-shape", lambda _r: httpx.Response(200, json={"status": "pending"}), "CANCEL_UNKNOWN"),
]


@pytest.mark.parametrize("reply", RESULT_REPLIES, ids=lambda c: c[0])
def test_p4_cancel_result_is_fsynced_before_cancel_returns(
    tmp_path: Path, rec: Recorder,
    reply: tuple[str, Callable[[httpx.Request], httpx.Response] | None, str],
) -> None:
    """SCAFFOLDING at red: ProvenanceLedger raises NotImplementedError. Step (6): the
    cancel_result line is fsynced before `cancel` returns (CANCELLED) and before it raises
    "CANCEL_UNKNOWN" (inconclusive reply): the LAST fsync snapshot taken by the injected fsync
    equals the final ledger bytes, which end with exactly the intent and the result line. A
    result appended with an ordinary write/close and no fsync leaves the last snapshot at the
    intent and fails here."""
    _, handler, outcome = reply
    cfg = _writes(tmp_path)
    _booked(cfg, _record("op-1"))
    before = _ledger_bytes(cfg)
    fsync = FsyncRecorder(cfg.ledger_path)
    rec.cancel_reply = handler
    runner = _runner(cfg, rec, ProvenanceLedger(cfg.ledger_path, fsync=fsync))
    if outcome == "CANCELLED":
        runner.cancel("op-1")
    else:
        with pytest.raises(ProbeRefused) as refused:
            runner.cancel("op-1")
        assert refused.value.reason == "CANCEL_UNKNOWN"
    assert rec.requests == [GET_A900, PUT_A900_CANCEL]
    lines = _appended(cfg, before)
    assert [ln["kind"] for ln in lines] == ["cancel_intent", "cancel_result"]
    assert lines[1]["outcome"] == outcome
    assert fsync.snapshots, "nothing was fsynced"
    assert fsync.snapshots[-1] == _ledger_bytes(cfg), (
        "the cancel_result line was not fsynced before cancel returned")


class FailingCancelResultAppend(ProvenanceLedger):
    """A ledger whose cancel-RESULT append fails after the PUT; the intent append works."""

    def append_cancel_result(self, operation_id: str, outcome: str) -> None:
        raise OSError(28, "injected cancel-result append failure")


def _holds_cancel_result(data: bytes) -> bool:
    """Select the fsync whose file already holds a cancel_result line (not the intent fsync)."""
    return json.dumps(vbc_probe.CANCEL_RESULT_KIND).encode() in data


RESULT_FAILURE_REPLIES: list[tuple[str, Callable[[httpx.Request], httpx.Response] | None]] = [
    ("reply-cancelled", None),
    ("reply-503", lambda _r: httpx.Response(503, json={"error": "unavailable"})),
]


@pytest.mark.parametrize("reply", RESULT_FAILURE_REPLIES, ids=lambda c: c[0])
@pytest.mark.parametrize("failure", ["append", "fsync"])
def test_p4_cancel_result_persistence_failure_after_put_is_cancel_unknown_and_held(
    tmp_path: Path, rec: Recorder, failure: str,
    reply: tuple[str, Callable[[httpx.Request], httpx.Response] | None],
) -> None:
    """SCAFFOLDING at red: ProvenanceLedger raises NotImplementedError. Step (7): the PUT was
    sent, then the cancel_result append (or its fsync) fails. Whatever the reply,
    ProbeRefused("CANCEL_UNKNOWN") (never a success return); exactly one cancel PUT, no retry.
    The SAME runner then holds in memory even if the file reads CANCELLED: reconcile_open sends
    nothing, a repeated cancel of op-1 and a cancel of a different BOOKED op-2 are refused
    "UNRECONCILED", a new booking is refused "UNRECONCILED", all with no request. The booking
    of op-1 is unchanged. Recovery: with no result line on disk (append failure) a fresh ledger
    reads CANCEL_PENDING and a restarted runner holds the same way; after an fsync failure no
    exact on-disk state is pinned beyond the durable intent (state is not None)."""
    cfg = _writes(tmp_path)
    rec.appointments["A-902"] = {**READBACK, "appointmentid": "A-902"}
    _booked(cfg, _record("op-1"))
    _booked(cfg, _record("op-2", slot_id="S-050"), "A-902")
    before = _ledger_bytes(cfg)
    if failure == "append":
        ledger: ProvenanceLedger = FailingCancelResultAppend(cfg.ledger_path)
    else:
        fsync = FsyncRecorder(cfg.ledger_path)
        fsync.fail_when = _holds_cancel_result
        ledger = ProvenanceLedger(cfg.ledger_path, fsync=fsync)
    rec.cancel_reply = reply[1]
    runner = _runner(cfg, rec, ledger)
    with pytest.raises(ProbeRefused) as refused:
        runner.cancel("op-1")
    assert refused.value.reason == "CANCEL_UNKNOWN"
    assert rec.requests == [GET_A900, PUT_A900_CANCEL]
    assert runner.reconcile_open() == 0
    assert len(rec.seen) == 2, rec.requests
    for op in ("op-1", "op-2"):
        with pytest.raises(ProbeRefused) as again:
            runner.cancel(op)
        assert again.value.reason == "UNRECONCILED"
        assert len(rec.seen) == 2, rec.requests
    with pytest.raises(ProbeRefused) as booking:
        runner.book(_book("op-next", slot="S-200"))
    assert booking.value.reason == "UNRECONCILED"
    assert len(rec.seen) == 2, rec.requests
    assert rec.cancels() == [PUT_A900_CANCEL]
    assert _ledger_bytes(cfg)[:len(before)] == before
    after = ProvenanceLedger(cfg.ledger_path)
    assert after.find("op-1") == (_record("op-1"), APPT)
    assert after.outcome("op-1") == "BOOKED"
    assert after.find("op-next") is None
    state = after.cancel_state("op-1")
    assert state is not None, "the durable cancel intent was lost"
    if failure == "append":
        assert state == "CANCEL_PENDING"
        restarted = _runner(cfg, rec, after)
        assert restarted.reconcile_open() == 0
        with pytest.raises(ProbeRefused) as again_after_restart:
            restarted.cancel("op-1")
        assert again_after_restart.value.reason == "UNRECONCILED"
        with pytest.raises(ProbeRefused) as booking_after_restart:
            restarted.book(_book("op-next", slot="S-200"))
        assert booking_after_restart.value.reason == "UNRECONCILED"
        assert len(rec.seen) == 2, rec.requests


# ---------------------------------------------------------------- P4 cleanup during a hold

#: A conclusively BOOKED record (result A-900, its own slot) that is NOT the held record.
CLEANUP = _record("op-booked", slot_id="S-050")


@CAPABILITY
@RESTART
def test_p4_cleanup_cancel_of_a_different_booked_record_during_result_unknown_hold(
    tmp_path: Path, rec: Recorder, capability: bool, reopen: bool
) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. Section 9 cleanup exception:
    while op-unknown is held RESULT_UNKNOWN, cancelling the DIFFERENT conclusively BOOKED
    op-booked is allowed: exactly GET A-900 then PUT A-900/cancel (exact targets), the cancel
    intent is on disk (CANCEL_PENDING) at the PUT, the ledger gains only op-booked's
    cancel_intent and cancel_result after byte-identical earlier lines (the held record is
    preserved), op-unknown stays RESULT_UNKNOWN with no cancel state, and a later distinct
    booking is still refused "UNRECONCILED" with no request."""
    cfg, runner = _held_unknown(tmp_path, rec, [], capability, booked_first=CLEANUP)
    before = _ledger_bytes(cfg)
    if reopen:
        runner = _runner(cfg, rec, ProvenanceLedger(cfg.ledger_path))
    at_put: list[str | None] = []
    rec.on_cancel = lambda _r: at_put.append(
        ProvenanceLedger(cfg.ledger_path).cancel_state("op-booked"))
    runner.cancel("op-booked")
    assert rec.requests[1:] == [GET_A900, PUT_A900_CANCEL]
    assert [_target(r) for r in rec.seen[1:]] == [_expected(f"appointments/{APPT}"),
                                                  _expected(f"appointments/{APPT}/cancel")]
    assert at_put == ["CANCEL_PENDING"]
    lines = _appended(cfg, before)
    assert [(ln["kind"], ln["operation_id"]) for ln in lines] == [
        ("cancel_intent", "op-booked"), ("cancel_result", "op-booked")]
    assert lines[1]["outcome"] == "CANCELLED"
    after = ProvenanceLedger(cfg.ledger_path)
    held = after.find("op-unknown")
    assert held is not None
    assert held[1] is None
    assert after.outcome("op-unknown") == "RESULT_UNKNOWN"
    assert after.cancel_state("op-unknown") is None
    assert after.find("op-booked") == (CLEANUP, APPT)
    assert after.outcome("op-booked") == "BOOKED"
    assert after.cancel_state("op-booked") == "CANCELLED"
    after_cancel = _ledger_bytes(cfg)
    with pytest.raises(ProbeRefused) as refused:
        runner.book(_book("op-next", slot="S-200"))
    assert refused.value.reason == "UNRECONCILED"
    assert len(rec.seen) == 3, rec.requests
    assert len(rec.puts()) == 2
    assert _ledger_bytes(cfg) == after_cancel


@WRITE_GATE_NEGATIVES
def test_p4_cleanup_cancel_during_hold_still_needs_the_write_gate(
    tmp_path: Path, rec: Recorder, over: dict[str, Any], reason: str
) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. The cleanup exception does
    not bypass the gate: with op-unknown held and op-booked fully matching, a runner without the
    flag and exact exception is refused with the pinned reason, no request beyond the original
    booking PUT, ledger byte-identical."""
    cfg, _ = _held_unknown(tmp_path, rec, [], False, booked_first=CLEANUP)
    before = _ledger_bytes(cfg)
    gated = dataclasses.replace(cfg, **over)
    with pytest.raises(ProbeRefused) as refused:
        _runner(gated, rec, ProvenanceLedger(cfg.ledger_path)).cancel("op-booked")
    assert refused.value.reason == reason
    assert len(rec.seen) == 1, rec.requests
    assert _ledger_bytes(cfg) == before


@CAPABILITY
@RESTART
def test_p4_cleanup_cancel_with_mismatched_readback_sends_no_put(
    tmp_path: Path, rec: Recorder, capability: bool, reopen: bool
) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. During the hold, the cleanup
    candidate's read-back differs (provider PR8 recorded, PR7 served): exactly the GET A-900,
    refused "MISMATCH", NO cancel PUT, ledger byte-identical (no cancel intent), the held record
    still RESULT_UNKNOWN, and a later booking still refused "UNRECONCILED"."""
    mismatched = dataclasses.replace(CLEANUP, provider_id="PR8")
    cfg, runner = _held_unknown(tmp_path, rec, [], capability, booked_first=mismatched)
    before = _ledger_bytes(cfg)
    if reopen:
        runner = _runner(cfg, rec, ProvenanceLedger(cfg.ledger_path))
    with pytest.raises(ProbeRefused) as refused:
        runner.cancel("op-booked")
    assert refused.value.reason == "MISMATCH"
    assert rec.requests[1:] == [GET_A900]
    assert rec.cancels() == []
    assert _ledger_bytes(cfg) == before
    after = ProvenanceLedger(cfg.ledger_path)
    assert after.cancel_state("op-booked") is None
    assert after.outcome("op-unknown") == "RESULT_UNKNOWN"
    with pytest.raises(ProbeRefused) as booking:
        runner.book(_book("op-next", slot="S-200"))
    assert booking.value.reason == "UNRECONCILED"
    assert len(rec.seen) == 2, rec.requests
    assert _ledger_bytes(cfg) == before


@CAPABILITY
@RESTART
def test_p4_cancel_of_the_result_unknown_record_itself_refused(
    tmp_path: Path, rec: Recorder, capability: bool, reopen: bool
) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. The cleanup exception never
    covers the held record: cancelling op-unknown is refused "NO_RESULT" with zero requests
    beyond its booking PUT (no read-back, not even of the slot bait), the ledger is
    byte-identical, and op-unknown stays RESULT_UNKNOWN with no cancel state."""
    cfg, runner = _held_unknown(tmp_path, rec, [], capability, booked_first=CLEANUP)
    before = _ledger_bytes(cfg)
    if reopen:
        runner = _runner(cfg, rec, ProvenanceLedger(cfg.ledger_path))
    with pytest.raises(ProbeRefused) as refused:
        runner.cancel("op-unknown")
    assert refused.value.reason == "NO_RESULT"
    assert len(rec.seen) == 1, rec.requests
    assert _ledger_bytes(cfg) == before
    after = ProvenanceLedger(cfg.ledger_path)
    assert after.outcome("op-unknown") == "RESULT_UNKNOWN"
    assert after.cancel_state("op-unknown") is None


# ---------------------------------------------------------------- P4 cleanup boundary

#: (id, a RESULT_UNKNOWN hold, an open booking, an uncertain cancellation of another record).
HOLD_MIXES: list[tuple[str, bool, bool, str | None]] = [
    ("open", False, True, None),
    ("cancel-pending", False, False, "CANCEL_PENDING"),
    ("unknown+open", True, True, None),
    ("unknown+cancel-pending", True, False, "CANCEL_PENDING"),
    ("unknown+cancel-unknown", True, False, "CANCEL_UNKNOWN"),
]


def _seed_holds(ledger: ProvenanceLedger, unknown: bool, open_: bool, cancel: str | None) -> None:
    """Write the holds through `ledger`. Bait ids exist in the Recorder for every slot, so a
    runner that reconciled or read back anything first would send a request."""
    if unknown:
        ledger.append_intent(_record("op-unknown", slot_id="S-400"))
        ledger.append_result("op-unknown", None, "RESULT_UNKNOWN")
    if open_:
        ledger.append_intent(_record("op-open", slot_id="S-300"))
    if cancel is not None:
        ledger.append_intent(_record("op-c", slot_id="S-500"))
        ledger.append_result("op-c", "A-905", "BOOKED")
        ledger.append_cancel_intent("op-c", "A-905")
        if cancel == "CANCEL_UNKNOWN":
            ledger.append_cancel_result("op-c", "CANCEL_UNKNOWN")


@pytest.mark.parametrize("mix", HOLD_MIXES, ids=lambda m: m[0])
@CAPABILITY
@RESTART
def test_p4_cancel_refused_while_an_open_or_uncertain_hold_is_outstanding(
    tmp_path: Path, rec: Recorder, mix: tuple[str, bool, bool, str | None],
    capability: bool, reopen: bool,
) -> None:
    """SCAFFOLDING at red: ProvenanceLedger raises NotImplementedError. Negative boundary of the
    cleanup exception: op-booked is conclusively BOOKED (A-900) and its read-back would fully
    match, so only the hold can refuse it. With a DIFFERENT open booking, an uncertain
    cancellation of another record, or either of those together with a RESULT_UNKNOWN hold (a
    RESULT_UNKNOWN hold never lifts another hold), the cancel is refused "UNRECONCILED" with
    ZERO requests (not even the read-back GET; cancel never reconciles the open record first,
    even with the capability True and a matching slot bait) and the ledger is byte-identical;
    op-booked keeps no cancel state. Same ledger object, or a reopened one."""
    _, unknown, open_, cancel = mix
    cfg = _writes(tmp_path, slot_ref_becomes_appointment_ref=capability)
    for bait in ("S-300", "S-400", "S-500", "A-905"):
        rec.appointments[bait] = {**READBACK, "appointmentid": bait}
    ledger = ProvenanceLedger(cfg.ledger_path)
    ledger.append_intent(CLEANUP)
    ledger.append_result("op-booked", APPT, "BOOKED")
    _seed_holds(ledger, unknown, open_, cancel)
    before = _ledger_bytes(cfg)
    runner = _runner(cfg, rec, ProvenanceLedger(cfg.ledger_path) if reopen else ledger)
    with pytest.raises(ProbeRefused) as refused:
        runner.cancel("op-booked")
    assert refused.value.reason == "UNRECONCILED"
    assert rec.seen == [], rec.requests
    assert _ledger_bytes(cfg) == before
    after = ProvenanceLedger(cfg.ledger_path)
    assert after.cancel_state("op-booked") is None
    assert after.find("op-booked") == (CLEANUP, APPT)
    assert after.outcome("op-booked") == "BOOKED"


# ---------------------------------------------------------------- P5 (v1r29, Codex 68b10df8 R1)

OUTSIDE_HOST = "outside-synthetic.invalid"
OTHER_PRACTICE = "195901"
REDIRECT_TARGETS = pytest.mark.parametrize(
    "location",
    [f"https://{OUTSIDE_HOST}/v1/{PRACTICE}", f"https://{PREVIEW_HOST}/v1/{OTHER_PRACTICE}"],
    ids=["outside-host", "other-practice"],
)


class _RedirectRecorder(Recorder):
    """Answers each selected request at the Preview target with a 307 whose Location is
    `location` plus the same path tail (an outside host, or the Preview host under another
    practice); any request that reaches the redirect target is answered as the ordinary
    synthetic success, so following the redirect would succeed."""

    def __init__(self, location: str, redirect: Callable[[httpx.Request], bool]) -> None:
        super().__init__()
        self.location = location
        self.redirect = redirect

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        prefix = f"/v1/{PRACTICE}"
        at_target = url.host == PREVIEW_HOST and url.path.startswith(prefix + "/")
        if at_target and self.redirect(request):
            self.seen.append(request)
            location = self.location + url.path[len(prefix):]
            return httpx.Response(307, headers={"Location": location})
        return super().__call__(request)


def _following_runner(cfg: ProbeConfig, rec: Recorder) -> ProbeRunner:
    """The public runner API with an injected client whose policy FOLLOWS redirects."""
    client = httpx.Client(transport=httpx.MockTransport(rec), follow_redirects=True)
    return ProbeRunner(cfg, client, ProvenanceLedger(cfg.ledger_path))


def _all_at_preview_target(rec: Recorder) -> bool:
    return all(r.url.host == PREVIEW_HOST and r.url.path.startswith(f"/v1/{PRACTICE}/")
               for r in rec.seen)


READ_PATHS = {
    "read_patient": f"patients/{PATIENT}",
    "read_open_slots": "appointments/open",
    "read_appointment": f"appointments/{APPT}",
}


@REDIRECT_TARGETS
@pytest.mark.parametrize("method", sorted(READ_PATHS))
def test_p5_read_never_follows_a_redirect_off_the_preview_target(
    tmp_path: Path, location: str, method: str
) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. C5 target boundary on the
    ACTUAL requests: with an injected client that follows redirects, a 307 from the Preview
    target to an outside host or another practice is not followed. Exactly one transport
    request, to the exact Preview target; the read raises httpx.HTTPStatusError for the 307
    (no successful return); no recorded line names the redirect target."""
    cfg = _config(tmp_path)
    rec = _RedirectRecorder(location, lambda r: r.method == "GET")
    with pytest.raises(httpx.HTTPStatusError) as err:
        _call_read(_following_runner(cfg, rec), method)
    assert err.value.response.status_code == 307
    assert len(rec.seen) == 1, rec.requests
    assert _target(rec.seen[0]) == _expected(READ_PATHS[method])
    assert _all_at_preview_target(rec)
    recorded = cfg.record_path.read_text(encoding="utf-8") if cfg.record_path.exists() else ""
    assert OUTSIDE_HOST not in recorded
    assert f"/v1/{OTHER_PRACTICE}" not in recorded


@REDIRECT_TARGETS
def test_p5_booking_redirect_is_result_unknown_and_never_resent(
    tmp_path: Path, location: str
) -> None:
    """SCAFFOLDING at red: ProvenanceLedger raises NotImplementedError. A 307 answer to the
    booking PUT is an uncertain write, never a booking at the redirect target: exactly one PUT,
    to the Preview slot URL; ProbeRefused("RESULT_UNKNOWN"); the ledger result is
    RESULT_UNKNOWN with no appointment id. Next step: a new booking is refused "UNRECONCILED"
    with no further request."""
    cfg = _writes(tmp_path)
    rec = _RedirectRecorder(location, lambda r: r.method == "PUT")
    runner = _following_runner(cfg, rec)
    with pytest.raises(ProbeRefused) as refused:
        runner.book(_book())
    assert refused.value.reason == "RESULT_UNKNOWN"
    assert rec.requests == [("PUT", f"{BASE}/appointments/{SLOT}")]
    ledger = ProvenanceLedger(cfg.ledger_path)
    assert ledger.outcome("op-new") == "RESULT_UNKNOWN"
    found = ledger.find("op-new")
    assert found is not None
    assert found[1] is None
    with pytest.raises(ProbeRefused) as again:
        runner.book(_book("op-2"))
    assert again.value.reason == "UNRECONCILED"
    assert len(rec.seen) == 1, rec.requests


@REDIRECT_TARGETS
def test_p5_cancel_redirect_is_cancel_unknown_and_never_resent(
    tmp_path: Path, location: str
) -> None:
    """SCAFFOLDING at red: ProvenanceLedger raises NotImplementedError. After a matching
    independent read-back, a 307 answer to the cancel PUT is an uncertain cancellation, never
    a cancellation at the redirect target: exactly the read-back GET and one cancel PUT, both at
    the Preview target; ProbeRefused("CANCEL_UNKNOWN"); a fresh ledger reads CANCEL_UNKNOWN.
    Next step: a repeated cancel is refused "UNRECONCILED" with no further request."""
    cfg = _writes(tmp_path)
    _booked(cfg, _record("op-1"))
    rec = _RedirectRecorder(location, lambda r: r.method == "PUT")
    runner = _following_runner(cfg, rec)
    with pytest.raises(ProbeRefused) as refused:
        runner.cancel("op-1")
    assert refused.value.reason == "CANCEL_UNKNOWN"
    assert rec.requests == [("GET", f"{BASE}/appointments/{APPT}"),
                            ("PUT", f"{BASE}/appointments/{APPT}/cancel")]
    assert ProvenanceLedger(cfg.ledger_path).cancel_state("op-1") == "CANCEL_UNKNOWN"
    with pytest.raises(ProbeRefused) as again:
        runner.cancel("op-1")
    assert again.value.reason == "UNRECONCILED"
    assert len(rec.seen) == 2, rec.requests


def test_p5_control_redirect_following_client_still_works_at_the_target(
    tmp_path: Path, rec: Recorder
) -> None:
    """SCAFFOLDING at red: ProbeRunner raises NotImplementedError. Control: the same
    redirect-following client with no redirect in play reads, books and cancels normally, each
    request at the exact Preview target (the boundary refuses only the redirect)."""
    cfg = _writes(tmp_path)
    runner = _following_runner(cfg, rec)
    assert runner.read_patient(PATIENT) == PATIENT_BODY
    assert runner.book(_book()) == APPT
    runner.cancel("op-new")
    assert rec.requests == [("GET", f"{BASE}/patients/{PATIENT}"),
                            ("PUT", f"{BASE}/appointments/{SLOT}"),
                            ("GET", f"{BASE}/appointments/{APPT}"),
                            ("PUT", f"{BASE}/appointments/{APPT}/cancel")]
    assert ProvenanceLedger(cfg.ledger_path).cancel_state("op-new") == "CANCELLED"
