"""P1b CP-A2: the evidence producer and builder (plan `claude_p1b-cpa2-plan-v1r3-2026-12-29.md`,
ALIGNED by Codex 810bd19d), rows R2-00..R2-28, plus the P-1..P-5 runner corrections.

No database, no network: every exchange goes to an `httpx.MockTransport` that records the actual
outbound requests. The oracle is independent: the protocol identity, routes, limits and the
pseudonym construction are literals here, and expected pseudonyms/tokens are computed in this file
with its own `hmac` call over a patched, known run key. Every row asserts at its own step.

Red: the producer and builder raise NotImplementedError and P-1..P-5 are absent from the runner,
so every row that exercises them fails; constant rows (R2-00) and the import guard (R2-26) pass.
"""

from __future__ import annotations

import dataclasses
import hashlib
import hmac
import io
import json
import os
import stat
import subprocess
import sys
from collections.abc import Callable, Iterator, Sequence
from datetime import date
from pathlib import Path
from typing import Any, Final

import httpx
import pytest

from haloflow.m05 import vbc_evidence, vbc_evidence_run, vbc_probe
from haloflow.m05.vbc_evidence_run import RunConfig, build, run
from haloflow.m05.vbc_probe import (
    BookProbe,
    ProbeConfig,
    ProbeRefused,
    ProbeRunner,
    ProvenanceLedger,
    ProvenanceRecord,
)

# ---- independent specification literals -----------------------------------------------------

SPEC_HOST: Final = "api.preview.platform.athenahealth.com"
SPEC_RECORD_SCHEMA: Final = "haloflow.vbc.observations/1"
SPEC_PRODUCER: Final = "haloflow.m05.vbc_evidence_run/1"
SPEC_SCHEMA: Final = "haloflow.vbc.capability_evidence/3"
SPEC_OPEN_PATH: Final = "appointments/open"
SPEC_PAGE: Final = 100
SPEC_PAGES: Final = 10
SPEC_RECORD_BYTES: Final = 8_388_608
SPEC_RECORD_LINES: Final = 10_000
SPEC_UNCERTAIN: Final = frozenset({"RESULT_UNKNOWN", "CANCEL_UNKNOWN", "LEDGER"})
SPEC_RESERVED: Final = frozenset({"open", "booked", "changed"})
SPEC_ROUTES: Final = {  # (method, path after /v1/{practice}/) -> operation
    ("GET", "patients/{id}"): "read_patient",
    ("GET", "patients/{id}/appointments"): "list_patient_appointments",
    ("GET", "appointments/open"): "read_open_slots",
    ("GET", "appointments/{id}"): "read_appointment",
    ("PUT", "appointments/{id}"): "book",
    ("PUT", "appointments/{id}/cancel"): "cancel",
}

KEY: Final = bytes(range(32))
PRACTICE: Final = "195977"
P1: Final = "PSYNQ7X1"
P2: Final = "PSYNQ7X2"
FOREIGN: Final = "PFORN9Z9"
SLOT: Final = "S-100"
MSG: Final = "That appointment time was already booked."
EXCEPTION: Final = "OD-2026-12-18"
START: Final = date(2026, 12, 21)
ROW_ATTRS: Final = {"departmentid": "D1", "providerid": "PR7", "appointmenttypeid": "AT2",
                    "date": "12/21/2026", "starttime": "09:00", "appointmentstatus": "f"}


def canon(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def ptok(raw: str, key: bytes = KEY) -> str:
    return "ptok:" + hmac.new(key, b"p\x00" + raw.encode(), hashlib.sha256).hexdigest()[:32]


def rtok(value: object, key: bytes = KEY) -> str:
    return "rtok:" + hmac.new(key, b"r\x00" + canon(value), hashlib.sha256).hexdigest()[:32]


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture(autouse=True)
def known_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the 32-byte run key is fixed; run ids and temp names stay random."""
    monkeypatch.setattr("haloflow.m05.vbc_evidence_run.secrets.token_bytes",
                        lambda n=None: KEY if n == 32 else os.urandom(n or 32))


# ---- fake provider -------------------------------------------------------------------------


def row(appointment: str, patient: str = P1, **over: str) -> dict[str, str]:
    return {"appointmentid": appointment, "patientid": patient, **ROW_ATTRS, **over}


Handler = Callable[[httpx.Request], httpx.Response]


class Fake:
    """Answers the documented paths; records every request that reaches the transport."""

    def __init__(self) -> None:
        self.seen: list[httpx.Request] = []
        self.patient_body: Callable[[str], object] = lambda pid: [
            {"patientid": pid, "firstname": "Zelphina", "lastname": "Quaxworth",
             "dob": "02/03/1961", "status": "active"}]
        self.appointments: dict[str, object] = {}
        self.book_replies: list[Handler] = []
        self.pages: Callable[[httpx.Request], object] | None = None
        self.override: Callable[[httpx.Request], httpx.Response | None] | None = None
        self.on_put: Callable[[httpx.Request], None] | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        if self.override is not None:
            answer = self.override(request)
            if answer is not None:
                return answer
        parts = request.url.path.split("/")[3:]
        if request.method == "GET" and parts[:1] == ["patients"] and len(parts) == 2:
            return httpx.Response(200, json=self.patient_body(parts[1]))
        if request.method == "GET" and (parts == ["appointments", "open"] or (
                parts[:1] == ["patients"] and parts[2:] == ["appointments"])):
            body = self.pages(request) if self.pages else {"appointments": [], "next": None}
            return httpx.Response(200, json=body)
        if request.method == "GET" and parts[:1] == ["appointments"] and len(parts) == 2:
            found = self.appointments.get(parts[1])
            if found is None:
                return httpx.Response(404, json={"error": "not found"})
            return httpx.Response(200, json=found)
        if request.method == "PUT" and parts[-1:] == ["cancel"]:
            return httpx.Response(200, json={"status": "cancelled"})
        if request.method == "PUT" and parts[:1] == ["appointments"]:
            if self.on_put is not None:
                self.on_put(request)
            if self.book_replies:
                return self.book_replies.pop(0)(request)
            form = dict(httpx.QueryParams(request.content.decode()))
            booked = row(parts[1], form.get("patientid", ""))
            self.appointments[parts[1]] = [booked]
            return httpx.Response(200, json=[booked])
        return httpx.Response(404, json={"error": "unexpected"})

    def paths(self) -> list[tuple[str, str]]:
        return [(r.method, r.url.path) for r in self.seen]


def cfg(tmp: Path, **over: Any) -> RunConfig:
    base = RunConfig(host=SPEC_HOST, practice_id=PRACTICE, preview_practice_id=PRACTICE,
                     patient_allowlist=frozenset({P1, P2}), ledger_path=tmp / "ledger.jsonl",
                     runner_record_path=tmp / "runner.jsonl", record_path=tmp / "record.jsonl",
                     writes=True, write_exception=EXCEPTION)
    return dataclasses.replace(base, **over)


def steps(*items: dict[str, object]) -> bytes:
    return json.dumps({"v": 1, "steps": list(items)}).encode()


def book_step(op: str = "op-1", slot: str = SLOT, patient: str = P1,
              **over: str) -> dict[str, object]:
    base: dict[str, object] = {
            "op": "book", "operation_id": op, "department_id": "D1", "patient_id": patient,
            "slot_id": slot, "expected_start": "12/21/2026 09:00", "provider_id": "PR7",
            "appointment_type_id": "AT2", "expected_status": "f"}
    return {**base, **over}


def read_step(appointment: object) -> dict[str, object]:
    return {"op": "read_appointment", "appointment_id": appointment}


@dataclasses.dataclass
class Result:
    code: int
    out: str
    err: str
    record: bytes
    run_id: str

    @property
    def lines(self) -> list[dict[str, Any]]:
        return [json.loads(x) for x in self.record.split(b"\n")[:-1]]

    @property
    def obs(self) -> list[dict[str, Any]]:
        return [x for x in self.lines if x["kind"] == "observation"]


def go(config: RunConfig, data: bytes, fake: Fake | None = None) -> Result:
    out, err = io.StringIO(), io.StringIO()
    code = run(config, data, transport=httpx.MockTransport(fake or Fake()), stdout=out,
               stderr=err)
    record = config.record_path.read_bytes() if config.record_path.exists() else b""
    first = out.getvalue().splitlines()[:1]
    run_id = first[0].split(" ", 1)[1] if first and first[0].startswith("RUN_ID ") else ""
    return Result(code, out.getvalue(), err.getvalue(), record, run_id)


def seed(ledger_path: Path, op: str, slot: str, result: str | None = None,
         outcome: str = "BOOKED", patient: str = P1) -> None:
    ledger = ProvenanceLedger(ledger_path)
    ledger.append_intent(ProvenanceRecord(
        operation_id=op, host=SPEC_HOST, practice_id=PRACTICE, department_id="D1",
        patient_id=patient, slot_id=slot, expected_start="12/21/2026 09:00", provider_id="PR7",
        appointment_type_id="AT2", expected_status="f"))
    if result is not None:
        ledger.append_result(op, result, outcome)


def seed_many(ledger_path: Path, count: int) -> None:
    """`count` open intents (slots S-0..), written in one go (same JSONL format as the ledger)."""
    lines = []
    for i in range(count):
        record = ProvenanceRecord(
            operation_id=f"op-{i}", host=SPEC_HOST, practice_id=PRACTICE, department_id="D1",
            patient_id=P1, slot_id=f"S-{i}", expected_start="12/21/2026 09:00",
            provider_id="PR7", appointment_type_id="AT2", expected_status="f")
        lines.append(json.dumps({"kind": "intent", **dataclasses.asdict(record)}, sort_keys=True))
    ledger_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def gate_load(record: bytes, run_id: str, claims: list[tuple[str, dict[str, int]]],
              maps: list[dict[str, object]] | None = None,
              index: dict[str, str] | None = None) -> str:
    """The frozen gate called directly with correctly hashed CONFIRMED claims."""
    lines = record.split(b"\n")[:-1]
    ev = {"schema": SPEC_SCHEMA, "run_id": run_id, "record_sha256": sha(record),
          "host": SPEC_HOST, "practice_id": PRACTICE,
          "capabilities": [{"capability": name, "result": "CONFIRMED", "limits": "test",
                            "observations": [{"role": r, "seq": s, "line_sha256": sha(lines[s - 1])}
                                             for r, s in roles.items()]}
                           for name, roles in claims],
          "error_mappings": maps or []}
    enc = json.dumps(ev).encode()
    try:
        loaded = vbc_evidence.load_evidence(
            enc, record, trusted=vbc_evidence.TrustedRun(run_id, sha(record), sha(enc)),
            practice_id=PRACTICE, export_index=index or {})
    except vbc_evidence.EvidenceRefused as refused:
        return refused.code
    caps = loaded.capabilities()
    return f"LOADED:{loaded.mode}:{caps.slot_ref_becomes_appointment_ref}:{caps.conflict_signal}"


def do_build(tmp: Path, res: Result, claims: dict[str, object], *,
             index_files: list[Path] | None = None, name: str = "evidence.json") -> Result:
    claims_path = tmp / f"claims-{name}"
    claims_path.write_text(json.dumps(claims))
    out, err = io.StringIO(), io.StringIO()
    code = build(tmp / "record.jsonl", claims_path, tmp / name, run_id=res.run_id,
                 record_sha256=sha(res.record), practice_id=PRACTICE,
                 export_index_paths=index_files or [], stdout=out, stderr=err)
    evidence = (tmp / name).read_bytes() if (tmp / name).exists() else b""
    return Result(code, out.getvalue(), err.getvalue(), evidence, res.run_id)


def not_probed() -> dict[str, object]:
    return {"capabilities": [{"capability": "slot_ref_becomes_appointment_ref",
                              "result": "NOT_PROBED", "observations": [], "limits": "t"}],
            "error_mappings": []}


def confirmed(name: str, roles: dict[str, int],
              maps: list[dict[str, object]] | None = None) -> dict[str, object]:
    return {"capabilities": [{"capability": name, "result": "CONFIRMED", "limits": "t",
                              "observations": [{"role": r, "seq": s} for r, s in roles.items()]}],
            "error_mappings": maps or []}


def export_index(tmp: Path) -> tuple[Path, str]:
    page = tmp / "p10.txt"
    page.write_text("documented error reference (synthetic)")
    digest = sha(page.read_bytes())
    index = tmp / "export.sha256"
    index.write_text(f"{digest}  p10.txt\n")
    return index, digest


OCCUPIED_EXPORT: Final = {"kind": "OCCUPIED", "status": 409, "field": "error", "equals": MSG,
                          "provenance": {"source": "export", "page": "p10.txt"}}


def occupied_409(request: httpx.Request) -> httpx.Response:
    return httpx.Response(409, json={"error": MSG})


# =============================================================================================
# R2-00 constants
# =============================================================================================


def test_r2_00_exported_constants_equal_the_specification_literals() -> None:
    assert vbc_evidence_run.PRODUCER == SPEC_PRODUCER
    assert vbc_evidence_run.RECORD_SCHEMA == SPEC_RECORD_SCHEMA
    assert vbc_evidence_run.SCHEMA == SPEC_SCHEMA
    assert vbc_evidence_run.MAX_RECORD_BYTES == SPEC_RECORD_BYTES
    assert vbc_evidence_run.MAX_RECORD_LINES == SPEC_RECORD_LINES
    assert vbc_evidence_run.FORM_KEYS == ("patientid", "departmentid", "appointmenttypeid")
    assert vbc_evidence_run.PATH_WORDS == ("v1", "patients", "appointments", "open", "cancel")
    assert vbc_evidence_run.UNCERTAIN_WRITE_REASONS == SPEC_UNCERTAIN
    assert (vbc_probe.PAGE_SIZE, vbc_probe.MAX_PAGES) == (SPEC_PAGE, SPEC_PAGES)
    assert vbc_probe.RESERVED_PATH_WORDS == SPEC_RESERVED


# =============================================================================================
# R2-01 / R2-02 run boundary and stdout
# =============================================================================================


def test_r2_01_zero_step_fixture_run_frames_a_valid_record(tmp_path: Path) -> None:
    res = go(cfg(tmp_path), steps())
    assert res.code == 0, res.err
    assert res.record.endswith(b"\n") and not res.record.endswith(b"\n\n")
    assert b"\r" not in res.record
    header, footer = res.lines[0], res.lines[-1]
    assert header == {"kind": "run_start", "v": 1, "schema": SPEC_RECORD_SCHEMA,
                      "run_id": res.run_id, "mode": "fixture", "host": SPEC_HOST,
                      "practice_id": PRACTICE, "producer": SPEC_PRODUCER}
    assert footer == {"kind": "run_end", "v": 1, "run_id": res.run_id, "observations": 0}
    assert len(res.lines) == 2
    built = do_build(tmp_path, res, not_probed())
    assert built.code == 0, built.err


def test_r2_02_stdout_is_exactly_run_id_and_record_digest(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    a = go(cfg(tmp_path / "a"), steps())
    b = go(cfg(tmp_path / "b"), steps())
    for res in (a, b):
        lines = res.out.splitlines()
        assert len(lines) == 2
        assert lines[0] == f"RUN_ID {res.run_id}"
        assert lines[1] == f"RECORD_SHA256 {sha(res.record)}"
        assert len(res.run_id) == 32 and all(c in "0123456789abcdef" for c in res.run_id)
        assert res.lines[0]["run_id"] == res.run_id
    assert a.run_id != b.run_id


# =============================================================================================
# R2-03 / R2-04 / R2-05 attribution from the actual request
# =============================================================================================


def _route(request: httpx.Request) -> tuple[str, str, str | None]:
    rest = request.url.path.split("/")[3:]
    for (method, pattern), operation in SPEC_ROUTES.items():
        pat = pattern.split("/")
        if method == request.method and len(pat) == len(rest) and all(
                p == "{id}" or p == r for p, r in zip(pat, rest, strict=True)):
            ident = next((r for p, r in zip(pat, rest, strict=True) if p == "{id}"), None)
            return operation, pattern, ident
    raise AssertionError(f"unrouted {request.method} {request.url.path}")


@pytest.mark.parametrize("op", ["read_patient", "read_open_slots", "list_patient_appointments",
                                "read_appointment", "book", "cancel"])
def test_r2_03_operation_ids_and_form_come_from_the_request_sent(tmp_path: Path, op: str) -> None:
    fake = Fake()
    fake.appointments["A-1"] = [row("A-1")]
    plans: dict[str, list[dict[str, object]]] = {
        "read_patient": [{"op": "read_patient", "patient_id": P1}],
        "read_open_slots": [{"op": "read_open_slots", "department_id": "D1",
                             "appointment_type_id": "AT2", "start_date": "2026-12-21",
                             "end_date": "2026-12-22"}],
        "list_patient_appointments": [{"op": "list_patient_appointments", "patient_id": P1,
                                       "start_date": "2026-12-21", "end_date": "2026-12-22"}],
        "read_appointment": [read_step("A-1")],
        "book": [book_step()],
        "cancel": [book_step(), {"op": "cancel", "operation_id": "op-1"}],
    }
    res = go(cfg(tmp_path), steps(*plans[op]), fake)
    assert res.code == 0, res.err
    assert len(res.obs) == len(fake.seen)
    for observation, request in zip(res.obs, fake.seen, strict=True):
        operation, pattern, ident = _route(request)
        assert observation["operation"] == operation
        assert observation["host"] == request.url.host == SPEC_HOST
        assert observation["practice_id"] == request.url.path.split("/")[2] == PRACTICE
        req = observation["request"]
        assert req["slot_id"] == (ident if operation == "book" else None)
        assert req["appointment_id"] == (ident if operation in ("read_appointment", "cancel")
                                         else None)
        if operation in ("read_patient", "list_patient_appointments"):
            assert req["patient"] == ptok(ident or "")
        if operation == "book":
            sent = dict(httpx.QueryParams(request.content.decode()))
            assert req["form"] == {"patientid": ptok(sent["patientid"]),
                                   "departmentid": sent["departmentid"],
                                   "appointmenttypeid": sent["appointmenttypeid"]}
            assert req["patient"] == ptok(sent["patientid"])
        else:
            assert req["form"] is None
        assert observation["outcome"] == "RESPONSE"
    assert [o["seq"] for o in res.obs] == list(range(2, 2 + len(res.obs)))


def test_r2_04_observation_shows_what_was_sent_not_what_was_planned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original_url = ProbeRunner._url
    original_put = ProbeRunner._put

    def url(self: ProbeRunner, practice: str, *segments: str) -> str:
        return original_url(self, practice, *("S-777" if s == SLOT else s for s in segments))

    def put(self: ProbeRunner, target: str, data: dict[str, str] | None = None) -> httpx.Response:
        sent = None if data is None else {**data, "departmentid": "D9"}
        return original_put(self, target, data=sent)

    monkeypatch.setattr(ProbeRunner, "_url", url)
    monkeypatch.setattr(ProbeRunner, "_put", put)
    fake = Fake()
    res = go(cfg(tmp_path), steps(book_step()), fake)
    assert res.code == 0, res.err
    assert fake.paths() == [("PUT", f"/v1/{PRACTICE}/appointments/S-777")]
    req = res.obs[0]["request"]
    assert req["slot_id"] == "S-777"
    assert req["form"]["departmentid"] == "D9"


def test_r2_05_internal_reads_are_recorded_as_what_they_are(tmp_path: Path) -> None:
    fake = Fake()
    res = go(cfg(tmp_path), steps(book_step(), {"op": "cancel", "operation_id": "op-1"}), fake)
    assert res.code == 0, res.err
    assert [(o["operation"], o["request"]["slot_id"], o["request"]["appointment_id"])
            for o in res.obs] == [("book", SLOT, None), ("read_appointment", None, SLOT),
                                  ("cancel", None, SLOT)]
    other = tmp_path / "rec"
    other.mkdir()
    c2 = cfg(other, slot_ref_becomes_appointment_ref=True)
    seed(c2.ledger_path, "o1", "S-1")
    seed(c2.ledger_path, "o2", "S-2")
    fake2 = Fake()
    res2 = go(c2, steps({"op": "reconcile"}), fake2)
    assert res2.code == 0, res2.err
    assert [(o["operation"], o["request"]["appointment_id"], o["seq"]) for o in res2.obs] == [
        ("read_appointment", "S-1", 2), ("read_appointment", "S-2", 3)]


# =============================================================================================
# R2-06 .. R2-08 exchange boundaries (A2-R2 E1)
# =============================================================================================


def _two_open(tmp: Path) -> RunConfig:
    c = cfg(tmp, slot_ref_becomes_appointment_ref=True)
    seed(c.ledger_path, "o1", "S-1")
    seed(c.ledger_path, "o2", "S-2")
    return c


def test_r2_06_reconcile_refused_then_valid_each_recorded_once_in_order(tmp_path: Path) -> None:
    c = _two_open(tmp_path)
    fake = Fake()
    fake.appointments["S-1"] = [row("S-1", FOREIGN)]
    fake.appointments["S-2"] = [row("S-2")]
    res = go(c, steps({"op": "reconcile"}), fake)
    assert res.code == 0, res.err
    assert [(o["request"]["appointment_id"], o["outcome"], o["status"], o["body"])
            for o in res.obs][0] == ("S-1", "REFUSED", None, None)
    assert (res.obs[1]["request"]["appointment_id"], res.obs[1]["outcome"]) == ("S-2", "RESPONSE")
    assert len(res.obs) == len(fake.seen) == 2
    assert FOREIGN.encode() not in res.record and ptok(FOREIGN).encode() not in res.record


def test_r2_07_reconcile_transport_error_then_valid(tmp_path: Path) -> None:
    c = _two_open(tmp_path)
    fake = Fake()
    fake.appointments["S-2"] = [row("S-2")]

    def lost(request: httpx.Request) -> httpx.Response | None:
        if request.url.path.endswith("/S-1"):
            raise httpx.ConnectError("synthetic", request=request)
        return None

    fake.override = lost
    res = go(c, steps({"op": "reconcile"}), fake)
    assert res.code == 0, res.err
    assert [(o["request"]["appointment_id"], o["outcome"], o["status"], o["body"])
            for o in res.obs] == [("S-1", "TRANSPORT_ERROR", None, None),
                                  ("S-2", "RESPONSE", 200, res.obs[1]["body"])]


def test_r2_08_negative_implicit_reconcile_refused_holds_without_intent_or_put(
    tmp_path: Path
) -> None:
    c = cfg(tmp_path, slot_ref_becomes_appointment_ref=True)
    seed(c.ledger_path, "prior", "S-1")
    fake = Fake()
    fake.appointments["S-1"] = [row("S-1", FOREIGN)]
    res = go(c, steps(book_step("new", slot="S-2")), fake)
    assert res.code == 2
    assert "refused: UNRECONCILED" in res.err
    assert [(o["operation"], o["outcome"]) for o in res.obs] == [("read_appointment", "REFUSED")]
    assert fake.paths() == [("GET", f"/v1/{PRACTICE}/appointments/S-1")]
    ledger = ProvenanceLedger(c.ledger_path)
    assert ledger.find("new") is None
    assert [r.operation_id for r in ledger.open_records()] == ["prior"]


def test_r2_08_positive_reconcile_resolves_then_the_put_is_recorded(tmp_path: Path) -> None:
    c = cfg(tmp_path, slot_ref_becomes_appointment_ref=True)
    seed(c.ledger_path, "prior", "S-1")
    fake = Fake()
    fake.appointments["S-1"] = [row("S-1")]
    res = go(c, steps(book_step("new", slot="S-2")), fake)
    assert res.code == 0, res.err
    assert [(o["operation"], o["outcome"]) for o in res.obs] == [("read_appointment", "RESPONSE"),
                                                                 ("book", "RESPONSE")]
    ledger = ProvenanceLedger(c.ledger_path)
    assert (ledger.outcome("prior"), ledger.outcome("new")) == ("RECONCILED", "BOOKED")


# =============================================================================================
# R2-09 response hooks never record what the runner refuses for patient scope
# =============================================================================================


def test_r2_09_foreign_appointment_reply_is_refused_and_never_recorded(tmp_path: Path) -> None:
    fake = Fake()
    fake.appointments["A-1"] = [row("A-1", FOREIGN)]
    c = cfg(tmp_path)
    res = go(c, steps(read_step("A-1")), fake)
    assert res.code == 2 and "refused: PATIENT" in res.err
    assert [(o["outcome"], o["status"], o["body"]) for o in res.obs] == [("REFUSED", None, None)]
    assert FOREIGN.encode() not in res.record and ptok(FOREIGN).encode() not in res.record
    assert not c.runner_record_path.exists() or FOREIGN not in c.runner_record_path.read_text()


def test_r2_09_patient_list_page_two_foreign_stops_the_read(tmp_path: Path) -> None:
    fake = Fake()

    def pages(request: httpx.Request) -> object:
        offset = int(request.url.params["offset"])
        patient = P1 if offset == 0 else FOREIGN
        return {"appointments": [row(f"A-{offset}", patient)], "next": "https://evil.example/n"}

    fake.pages = pages
    res = go(cfg(tmp_path), steps({"op": "list_patient_appointments", "patient_id": P1,
                                   "start_date": "2026-12-21", "end_date": "2026-12-22"}), fake)
    assert res.code == 2 and "refused: PATIENT" in res.err
    assert [o["outcome"] for o in res.obs] == ["RESPONSE", "REFUSED"]
    assert len(fake.seen) == 2
    assert FOREIGN.encode() not in res.record


def test_r2_09_read_patient_reply_naming_a_foreign_patient_is_refused(tmp_path: Path) -> None:
    fake = Fake()
    fake.patient_body = lambda pid: [{"patientid": pid, "contacts": [{"patientid": FOREIGN}]}]
    c = cfg(tmp_path)
    res = go(c, steps({"op": "read_patient", "patient_id": P1}), fake)
    assert res.code == 2 and "refused: PATIENT" in res.err
    assert [o["outcome"] for o in res.obs] == ["REFUSED"]
    assert not c.runner_record_path.exists() or FOREIGN not in c.runner_record_path.read_text()


# =============================================================================================
# R2-10 .. R2-13 transformation (A2-R1)
# =============================================================================================


def test_r2_10_book_and_readback_bind_to_one_pseudonym_and_cap1_validates(tmp_path: Path) -> None:
    res = go(cfg(tmp_path), steps(book_step(), read_step({"result_of": 0})))
    assert res.code == 0, res.err
    book, readback = res.obs
    expected = ptok(P1)
    assert book["request"]["patient"] == expected
    assert book["request"]["form"]["patientid"] == expected
    assert book["body"][0]["patientid"] == expected
    assert readback["body"][0]["patientid"] == expected
    assert book["body"][0]["date"] == "12/21/2026" and book["body"][0]["starttime"] == "09:00"
    assert gate_load(res.record, res.run_id,
                     [("slot_ref_becomes_appointment_ref", {"book": 2, "readback": 3})]) == \
        "LOADED:fixture:False:generic"
    built = do_build(tmp_path, res, confirmed("slot_ref_becomes_appointment_ref",
                                              {"book": 2, "readback": 3}))
    assert built.code == 0, built.err


FALSE_PRESERVATION = [  # (allowlisted id, attribute, original, changed)
    ("2026", "date", "12/21/2026", "12/22/2026"),
    ("30", "starttime", "10:30", "11:30"),
    ("12345", "providerid", "P12345", "Q12345"),
    ("12345", "departmentid", "D12345", "E12345"),
    ("12345", "appointmenttypeid", "T12345", "U12345"),
]


def _proof_run(tmp: Path, patient: str, attr: str, first: str, later: str,
               cap: str) -> tuple[Result, list[tuple[str, dict[str, int]]], dict[str, object]]:
    fake = Fake()
    reply = row(SLOT, patient, **{attr: first})
    fake.book_replies.append(lambda r: httpx.Response(200, json=[reply]))
    if cap == "conflict_signal":
        fake.book_replies.append(occupied_409)
    fake.appointments[SLOT] = [{**reply, attr: later}]
    c = cfg(tmp, patient_allowlist=frozenset({patient}))
    plan: list[dict[str, object]] = [book_step(patient=patient)]
    if cap == "conflict_signal":
        plan.append(book_step("op-2", patient=patient))
    plan.append(read_step({"result_of": 0}))
    res = go(c, steps(*plan), fake)
    if cap == "conflict_signal":
        roles = {"first_book": 2, "second_book": 3, "readback": 4}
    else:
        roles = {"book": 2, "readback": 3}
    claims = confirmed(cap, roles, [OCCUPIED_EXPORT] if cap == "conflict_signal" else None)
    return res, [(cap, roles)], claims


@pytest.mark.parametrize("cap", ["slot_ref_becomes_appointment_ref", "conflict_signal"])
@pytest.mark.parametrize(("patient", "attr", "first", "later"), FALSE_PRESERVATION,
                         ids=[c[1] for c in FALSE_PRESERVATION])
def test_r2_11_false_preservation_is_refused_by_tokens_and_by_the_builder(
    tmp_path: Path, patient: str, attr: str, first: str, later: str, cap: str
) -> None:
    index_file, digest = export_index(tmp_path)
    maps = [{**OCCUPIED_EXPORT, "provenance": {"source": "export", "page": "p10.txt",
                                               "page_sha256": digest}}] \
        if cap == "conflict_signal" else None
    changed = tmp_path / "changed"
    changed.mkdir()
    res, gate_claims, claims = _proof_run(changed, patient, attr, first, later, cap)
    assert res.code in (0, 2), res.err
    body_first = next(o for o in res.obs if o["operation"] == "book")["body"][0][attr]
    body_later = res.obs[-1]["body"][0][attr]
    assert body_first == rtok(first) and body_later == rtok(later)
    assert body_first != body_later
    # (i) tokens alone prevent false equality at the frozen gate
    assert gate_load(res.record, res.run_id, gate_claims, maps, {"p10.txt": digest}) == \
        "OBSERVATION"
    # (ii) the builder refuses a proof resting on transformed attributes
    built = do_build(changed, res, claims, index_files=[index_file])
    assert built.code == 2 and "refused: REDACTED_PROOF" in built.err
    assert not (changed / "evidence.json").exists()
    # unchanged colliding attributes: the gate loads, the builder still refuses
    same = tmp_path / "same"
    same.mkdir()
    res2, gate_claims2, claims2 = _proof_run(same, patient, attr, first, first, cap)
    assert gate_load(res2.record, res2.run_id, gate_claims2, maps, {"p10.txt": digest}) \
        .startswith("LOADED:fixture:False")
    built2 = do_build(same, res2, claims2, index_files=[index_file])
    assert built2.code == 2 and "refused: REDACTED_PROOF" in built2.err


def _read_patient_body(tmp: Path, body: object, allow: frozenset[str] = frozenset({P1, P2}),
                       key: bytes = KEY) -> object:
    fake = Fake()
    fake.patient_body = lambda pid: body
    res = go(cfg(tmp, patient_allowlist=allow), steps({"op": "read_patient", "patient_id": P1}),
             fake)
    assert res.code == 0, res.err
    return res.obs[0]["body"]


def test_r2_12_patient_keys_any_case_and_depth_give_one_pseudonym(tmp_path: Path) -> None:
    body = {"patientid": P1, "PatientID": P1, "nested": [{"PATIENTID": P1, "enterpriseid": P1}],
            "patient_id": P1}
    got = _read_patient_body(tmp_path, body)
    assert got == {"patientid": ptok(P1), "PatientID": ptok(P1),
                   "nested": [{"PATIENTID": ptok(P1), "enterpriseid": ptok(P1)}],
                   "patient_id": ptok(P1)}


def test_r2_12_non_string_patient_id_never_equals_the_pseudonym(tmp_path: Path) -> None:
    allow = frozenset({P1, "12345"})
    fake = Fake()
    fake.patient_body = lambda pid: {"patientid": pid, "other": {"enterpriseid": 12345}}
    res = go(cfg(tmp_path, patient_allowlist=allow),
             steps({"op": "read_patient", "patient_id": P1}), fake)
    assert res.code == 0, res.err
    got = res.obs[0]["body"]["other"]["enterpriseid"]
    assert got == rtok(12345) and got != ptok("12345")


def test_r2_12_non_string_id_under_patientid_is_refused_by_the_runner(tmp_path: Path) -> None:
    fake = Fake()
    fake.patient_body = lambda pid: {"patientid": pid, "other": {"patientid": 12345}}
    res = go(cfg(tmp_path, patient_allowlist=frozenset({P1, "12345"})),
             steps({"op": "read_patient", "patient_id": P1}), fake)
    assert res.code == 2 and "refused: PATIENT" in res.err
    assert [(o["outcome"], o["body"]) for o in res.obs] == [("REFUSED", None)]


def test_r2_12_foreign_id_under_a_patient_key_is_pseudonymized_without_refusal(
    tmp_path: Path
) -> None:
    got = _read_patient_body(tmp_path, {"enterpriseid": FOREIGN, "patientid": P1})
    assert got == {"enterpriseid": ptok(FOREIGN), "patientid": ptok(P1)}


def test_r2_12_redacted_keys_give_value_dependent_tokens(tmp_path: Path) -> None:
    got = _read_patient_body(tmp_path, {"patientid": P1, "firstname": "Zelphina",
                                        "lastname": "Quaxworth", "dob": "02/03/1961",
                                        "contacts": [{"Name": "Orvella", "City": "Testburg"}]})
    assert isinstance(got, dict)
    assert got["firstname"] == rtok("Zelphina") and got["lastname"] == rtok("Quaxworth")
    assert got["firstname"] != got["lastname"]
    assert got["dob"] == rtok("02/03/1961")
    assert got["contacts"] == [{"Name": rtok("Orvella"), "City": rtok("Testburg")}]


def test_r2_12_embedded_ids_and_ids_in_keys_are_tokenized(tmp_path: Path) -> None:
    got = _read_patient_body(tmp_path, {"patientid": P1, "note": f"Patient {P1} not found",
                                        "code": f"{P1}XYZ", "map": {f"k{P2}": 1},
                                        "plain": "unrelated", "exact": P2, "count": 7})
    assert got == {"patientid": ptok(P1), "note": rtok(f"Patient {P1} not found"),
                   "code": rtok(f"{P1}XYZ"), "map": rtok({f"k{P2}": 1}), "plain": "unrelated",
                   "exact": ptok(P2), "count": 7}


def test_r2_12_overlapping_ids_are_order_independent_and_types_stay_distinct(
    tmp_path: Path
) -> None:
    body = {"patientid": "123456", "a": "id 123456 and 12345", "n": 12345, "s": "12345"}
    one, two = tmp_path / "1", tmp_path / "2"
    one.mkdir()
    two.mkdir()
    fake = Fake()
    fake.patient_body = lambda pid: {**body, "patientid": pid}
    r1 = go(cfg(one, patient_allowlist=frozenset({"12345", "123456"})),
            steps({"op": "read_patient", "patient_id": "123456"}), fake)
    r2 = go(cfg(two, patient_allowlist=frozenset({"123456", "12345"})),
            steps({"op": "read_patient", "patient_id": "123456"}), fake)
    assert r1.obs[0]["body"] == r2.obs[0]["body"]
    got = r1.obs[0]["body"]
    assert got["n"] == rtok(12345) and got["s"] == ptok("12345") and got["n"] != got["s"]
    assert got["a"] == rtok("id 123456 and 12345")


def test_r2_12_output_surface_oracle_over_a_full_scenario(tmp_path: Path) -> None:
    fake = Fake()
    fake.book_replies.append(lambda r: httpx.Response(
        200, json=[row(SLOT, P1, note=f"booked for {P1}")]))
    fake.appointments[SLOT] = [row(SLOT)]

    def lost(request: httpx.Request) -> httpx.Response | None:
        if request.method == "GET" and request.url.path.endswith("/A-LOST"):
            raise httpx.ConnectError("synthetic", request=request)
        return None

    fake.override = lost
    res = go(cfg(tmp_path), steps(
        {"op": "read_patient", "patient_id": P1}, book_step(), read_step({"result_of": 0}),
        {"op": "cancel", "operation_id": "op-1"}, read_step("A-LOST")), fake)
    allow = (P1, P2)
    for line in res.lines:
        if line["kind"] != "observation":
            continue
        assert line["host"] == SPEC_HOST and line["practice_id"] == PRACTICE
        assert line["operation"] in SPEC_ROUTES.values()
        req = line["request"]
        for ident in (req["slot_id"], req["appointment_id"]):
            assert ident is None or not any(a in ident for a in allow)
        assert req["patient"] in (None, ptok(P1))

        def walk(value: object) -> Iterator[object]:
            if isinstance(value, dict):
                for k, v in value.items():
                    yield k
                    yield from walk(v)
            elif isinstance(value, list):
                for v in value:
                    yield from walk(v)
            else:
                yield value

        for leaf in [*walk(req["form"]), *walk(line["body"])]:
            if isinstance(leaf, str) and leaf.startswith(("ptok:", "rtok:")) and len(leaf) == 37:
                continue
            assert not any(a in str(leaf) for a in allow), leaf
    for ident in allow:  # byte scan: these test ids cannot occur in protocol text
        assert ident.encode() not in res.record
        assert ident not in res.out


@pytest.mark.parametrize(("allow", "over"), [
    ("id", {}), ("tient", {}), ("dep", {}), ("mentid", {}), ("typeid", {}), ("cancel", {}),
    ("1959", {}), ("S-1", {"slot": "S-100"}), ("D1", {"department_id": "D1"}),
    ("AT", {"appointment_type_id": "AT2"}),
], ids=["patientid-id", "patientid-tient", "dep", "mentid", "typeid", "path-word", "practice",
        "slot", "department", "type"])
def test_r2_13a_static_collisions_refused_at_preflight(
    tmp_path: Path, allow: str, over: dict[str, str]
) -> None:
    fake = Fake()
    c = cfg(tmp_path, patient_allowlist=frozenset({P1, allow}))
    step = book_step(**{k: v for k, v in over.items() if k != "slot"},
                     slot=over.get("slot", SLOT))
    res = go(c, steps(step), fake)
    assert res.code == 2 and res.err.strip() == "refused: COLLISION"
    assert res.out == "" and res.record == b""
    assert fake.seen == [] and not c.ledger_path.exists()


def test_r2_13a_preflight_precedence(tmp_path: Path) -> None:
    c = cfg(tmp_path, patient_allowlist=frozenset({P1, "id"}), runner_record_path=tmp_path
            / "record.jsonl")
    assert go(c, b'{"v": 2}').err.strip() == "refused: STEPS"
    assert go(c, steps()).err.strip() == "refused: COLLISION"


def test_r2_13b_cancel_of_a_result_id_containing_an_allowlisted_id_refused_before_runner(
    tmp_path: Path
) -> None:
    c = cfg(tmp_path)
    seed(c.ledger_path, "op-x", SLOT, result=f"A{P2}")
    before = c.ledger_path.read_bytes()
    fake = Fake()
    res = go(c, steps({"op": "cancel", "operation_id": "op-x"}), fake)
    assert res.code == 2 and "refused: COLLISION" in res.err
    assert fake.seen == [] and c.ledger_path.read_bytes() == before


def test_r2_13b_static_check_precedes_admission(tmp_path: Path) -> None:
    """A1 before A0 (plan 4.3): with too little budget left for the write, the collision is
    still what refuses the cancel."""
    probe = go(cfg(tmp_path), steps())
    target = SPEC_RECORD_BYTES - footer_max(probe.run_id) - w_put(probe.run_id) + 1
    res, c, fake = padded_run(
        tmp_path, "low", target, [{"op": "cancel", "operation_id": "op-x"}],
        seed_fn=lambda c: seed(c.ledger_path, "op-x", SLOT, result=f"A{P2}"))
    assert res.code == 2 and res.err.strip() == "refused: COLLISION"
    assert not any(f"A{P2}" in r.url.path for r in fake.seen)


def test_r2_13c_ordinary_form_loads_and_body_key_collision_loads(tmp_path: Path) -> None:
    fake = Fake()
    fake.book_replies.append(lambda r: httpx.Response(200, json=[{**row(SLOT), f"n{P1}": "x"}]))
    res = go(cfg(tmp_path), steps(book_step()), fake)
    assert res.code == 0, res.err
    assert res.obs[0]["request"]["form"] == {"patientid": ptok(P1), "departmentid": "D1",
                                             "appointmenttypeid": "AT2"}
    assert res.obs[0]["body"] == [rtok({**row(SLOT), f"n{P1}": "x"})]
    built = do_build(tmp_path, res, not_probed())
    assert built.code == 0, built.err


@pytest.mark.parametrize(("extra_key", "extra_value"), [("note", f"x{P2}"), (f"k{P2}", "x")],
                         ids=["form-value", "form-key"])
def test_r2_13d_runner_deviation_after_intent_keeps_the_unsent_intent_hold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extra_key: str, extra_value: str
) -> None:
    original_put = ProbeRunner._put

    def put(self: ProbeRunner, target: str, data: dict[str, str] | None = None) -> httpx.Response:
        return original_put(self, target, data={**(data or {}), extra_key: extra_value})

    monkeypatch.setattr(ProbeRunner, "_put", put)
    c = cfg(tmp_path)
    fake = Fake()
    res = go(c, steps(book_step()), fake)
    assert res.code == 2 and "refused: COLLISION" in res.err
    assert fake.seen == []
    ledger = ProvenanceLedger(c.ledger_path)
    assert [r.operation_id for r in ledger.open_records()] == ["op-1"]
    monkeypatch.setattr(ProbeRunner, "_put", original_put)
    runner = ProbeRunner(_probe_cfg(c), httpx.Client(transport=httpx.MockTransport(Fake())),
                         ProvenanceLedger(c.ledger_path))
    with pytest.raises(ProbeRefused) as refused:
        runner.book(BookProbe("op-2", "D1", P1, "S-200", "12/21/2026 09:00", "PR7", "AT2", "f"))
    assert refused.value.reason == "UNRECONCILED"


def _probe_cfg(c: RunConfig) -> ProbeConfig:
    return ProbeConfig(host=c.host, practice_id=c.practice_id,
                       preview_practice_id=c.preview_practice_id,
                       patient_allowlist=c.patient_allowlist, ledger_path=c.ledger_path,
                       record_path=c.runner_record_path, writes=c.writes,
                       write_exception=c.write_exception,
                       slot_ref_becomes_appointment_ref=c.slot_ref_becomes_appointment_ref)


def test_r2_13e_reserved_prefix_values_and_keys_are_tokenized(tmp_path: Path) -> None:
    fake_token = "rtok:" + "0" * 32
    got = _read_patient_body(tmp_path, {"patientid": P1, "x": fake_token,
                                        "y": {"ptok:abc": 1}, "z": {"enterpriseid": "ptok:zz"},
                                        "w": [fake_token, "plain"]})
    assert got == {"patientid": ptok(P1), "x": rtok(fake_token), "y": rtok({"ptok:abc": 1}),
                   "z": {"enterpriseid": rtok("ptok:zz")}, "w": [rtok(fake_token), "plain"]}


# =============================================================================================
# R2-14 key, R2-15 target in hook, R2-16..R2-18 runner controls through the producer
# =============================================================================================


def test_r2_14_run_key_is_never_written_and_changes_the_tokens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    res = go(cfg(tmp_path), steps({"op": "read_patient", "patient_id": P1}))
    for path in tmp_path.iterdir():
        data = path.read_bytes()
        assert KEY not in data and KEY.hex().encode() not in data, path.name
    assert KEY.hex() not in res.out
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.setattr("haloflow.m05.vbc_evidence_run.secrets.token_bytes",
                        lambda n=None: b"\xee" * 32 if n == 32 else os.urandom(n or 32))
    res2 = go(cfg(other), steps({"op": "read_patient", "patient_id": P1}))
    assert res2.obs[0]["request"]["patient"] == ptok(P1, b"\xee" * 32) != ptok(P1)


@pytest.mark.parametrize(("method", "target"), [
    ("GET", "https://evil.example/v1/195977/appointments/A-1"),
    ("GET", f"http://{SPEC_HOST}/v1/195977/appointments/A-1"),
    ("GET", f"https://{SPEC_HOST}/v1/195900/appointments/A-1"),
    ("GET", f"https://{SPEC_HOST}/v1/195977/openslots"),
    ("GET", f"https://{SPEC_HOST}/v1/195977/appointments/booked"),
    ("DELETE", f"https://{SPEC_HOST}/v1/195977/appointments/A-1"),
    ("DELETE", f"https://{SPEC_HOST}/v1/195977/appointments/A-1/cancel"),
    ("GET", f"https://{SPEC_HOST}/v1/195977/appointments/A.1"),
    ("GET", f"https://{SPEC_HOST}:8443/v1/195977/appointments/A-1"),
], ids=["other-host", "http", "other-practice", "openslots", "booked", "delete",
        "delete-cancel", "bad-id", "port"])
def test_r2_15_requests_outside_the_route_table_never_leave_the_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, method: str, target: str
) -> None:
    def get(self: ProbeRunner, url: str, params: object = None) -> httpx.Response:
        return self._client.request(method, target)

    monkeypatch.setattr(ProbeRunner, "_get", get)
    fake = Fake()
    res = go(cfg(tmp_path), steps(read_step("A-1")), fake)
    assert res.code == 2 and "refused: TARGET" in res.err
    assert fake.seen == [] and res.obs == []


def test_r2_15_query_value_containing_an_allowlisted_id_never_leaves_the_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original_get = ProbeRunner._get

    def get(self: ProbeRunner, url: str, params: dict[str, str] | None = None) -> httpx.Response:
        return original_get(self, url, {**(params or {}), "note": f"x{P2}"})

    monkeypatch.setattr(ProbeRunner, "_get", get)
    fake = Fake()
    fake.appointments["A-1"] = [row("A-1")]
    res = go(cfg(tmp_path), steps(read_step("A-1")), fake)
    assert res.code == 2 and "refused: COLLISION" in res.err
    assert fake.seen == [] and res.obs == []


@pytest.mark.parametrize(("over", "hold", "reason"), [
    ({"writes": False}, False, "READ_ONLY"),
    ({"write_exception": "OD-OTHER"}, False, "WRITE_EXCEPTION"),
    ({}, True, "UNRECONCILED"),
])
def test_r2_16_write_controls_refuse_without_request_line_or_ledger_change(
    tmp_path: Path, over: dict[str, object], hold: bool, reason: str
) -> None:
    c = cfg(tmp_path, **over)
    if hold:
        seed(c.ledger_path, "held", "S-9", result=None)
        seed(c.ledger_path, "held2", "S-8", result=None, outcome="RESULT_UNKNOWN")
    before = c.ledger_path.read_bytes() if c.ledger_path.exists() else None
    fake = Fake()
    fake.appointments["A-1"] = [row("A-1")]
    res = go(c, steps(book_step(), read_step("A-1")), fake)
    assert res.code == 2 and f"refused: {reason}" in res.err
    assert fake.seen == [] and res.obs == [] and res.lines[-1]["observations"] == 0
    after = c.ledger_path.read_bytes() if c.ledger_path.exists() else None
    assert after == before


def test_r2_17_intent_precedes_the_put_and_a_lost_reply_is_recorded(tmp_path: Path) -> None:
    c = cfg(tmp_path)
    fake = Fake()
    seen_at_put: dict[str, object] = {}

    def at_put(request: httpx.Request) -> None:
        seen_at_put["intent"] = ProvenanceLedger(c.ledger_path).find("op-1") is not None
        seen_at_put["record_lines"] = len(c.record_path.read_bytes().split(b"\n")) - 1
        raise httpx.ReadTimeout("synthetic lost reply", request=request)

    fake.on_put = at_put
    res = go(c, steps(book_step(), read_step("A-1")), fake)
    assert seen_at_put == {"intent": True, "record_lines": 1}
    assert res.code == 2 and "refused: RESULT_UNKNOWN" in res.err
    assert [(o["operation"], o["outcome"], o["status"], o["body"]) for o in res.obs][0] == \
        ("book", "TRANSPORT_ERROR", None, None)
    assert res.obs[0]["request"]["form"] == {"patientid": ptok(P1), "departmentid": "D1",
                                             "appointmenttypeid": "AT2"}
    assert ProvenanceLedger(c.ledger_path).outcome("op-1") == "RESULT_UNKNOWN"
    assert P1 in c.ledger_path.read_text() and P1.encode() not in res.record


def test_r2_18_wrong_practice_refused_before_any_request_and_footed(tmp_path: Path) -> None:
    fake = Fake()
    res = go(cfg(tmp_path, practice_id="195978"), steps(read_step("A-1")), fake)
    assert res.code == 2 and "refused: PRACTICE" in res.err
    assert fake.seen == [] and res.lines[-1] == {"kind": "run_end", "v": 1, "run_id": res.run_id,
                                                 "observations": 0}


# =============================================================================================
# R2-19 .. R2-21 runner corrections P-1 .. P-5 (exercised on the runner directly)
# =============================================================================================


def _runner(tmp: Path, fake: Fake, allow: frozenset[str] = frozenset({P1, P2}),
            observer: Callable[[httpx.Response], None] | None = None,
            **over: Any) -> tuple[ProbeRunner, ProbeConfig]:
    c = ProbeConfig(host=SPEC_HOST, practice_id=PRACTICE, preview_practice_id=PRACTICE,
                    patient_allowlist=allow, ledger_path=tmp / "l.jsonl",
                    record_path=tmp / "r.jsonl", writes=True, write_exception=EXCEPTION)
    c = dataclasses.replace(c, **over)
    client = httpx.Client(transport=httpx.MockTransport(fake))
    if observer is None:
        return ProbeRunner(c, client, ProvenanceLedger(c.ledger_path)), c
    return ProbeRunner(c, client, ProvenanceLedger(c.ledger_path), observer=observer), c


def _pages(total: int | None, rows: int = SPEC_PAGE) -> Callable[[httpx.Request], object]:
    def pages(request: httpx.Request) -> object:
        offset = int(request.url.params["offset"])
        more = total is None or offset // SPEC_PAGE + 1 < total
        return {"appointments": [{"slotid": f"S-{offset + i}"} for i in range(rows)],
                "next": "https://evil.example/next" if more else None, "totalcount": 5}
    return pages


def test_r2_19_open_slots_use_the_documented_path_and_query(tmp_path: Path) -> None:
    fake = Fake()
    fake.pages = _pages(SPEC_PAGES)
    runner, _ = _runner(tmp_path, fake)
    got = runner.read_open_slots("D1", START, date(2026, 12, 28), appointment_type_id="AT2")
    assert len(got) == SPEC_PAGE * SPEC_PAGES
    assert len(fake.seen) == SPEC_PAGES
    for k, request in enumerate(fake.seen):
        assert (request.url.scheme, request.url.host, request.url.path) == (
            "https", SPEC_HOST, f"/v1/{PRACTICE}/{SPEC_OPEN_PATH}")
        assert dict(request.url.params) == {
            "departmentid": "D1", "appointmenttypeid": "AT2", "startdate": "12/21/2026",
            "enddate": "12/28/2026", "limit": str(SPEC_PAGE), "offset": str(k * SPEC_PAGE)}
    assert all("evil.example" not in str(r.url) for r in fake.seen)


def test_r2_19_open_slot_bounds(tmp_path: Path) -> None:
    fake = Fake()
    fake.pages = _pages(None)
    runner, _ = _runner(tmp_path, fake)
    with pytest.raises(ProbeRefused) as refused:
        runner.read_open_slots("D1", START, START, appointment_type_id="AT2")
    assert refused.value.reason == "PAGE_LIMIT" and len(fake.seen) == SPEC_PAGES
    fake2 = Fake()
    fake2.pages = _pages(3, rows=SPEC_PAGE + 1)
    runner2, _ = _runner(tmp_path, fake2)
    with pytest.raises(ProbeRefused) as refused2:
        runner2.read_open_slots("D1", START, START, appointment_type_id="AT2")
    assert refused2.value.reason == "PAGE_SIZE" and len(fake2.seen) == 1
    fake3 = Fake()
    runner3, _ = _runner(tmp_path, fake3)
    for bad in ("", "a/b", "x" * 65, "AT 2"):
        with pytest.raises(ProbeRefused) as refused3:
            runner3.read_open_slots("D1", START, START, appointment_type_id=bad)
        assert refused3.value.reason == "ID"
    assert fake3.seen == []


def test_r2_20_patient_appointment_list_path_query_and_paging(tmp_path: Path) -> None:
    fake = Fake()

    def pages(request: httpx.Request) -> object:
        offset = int(request.url.params["offset"])
        more = offset // SPEC_PAGE + 1 < SPEC_PAGES
        return {"appointments": [row(f"A-{offset + i}") for i in range(SPEC_PAGE)],
                "next": "https://evil.example/n" if more else None}

    fake.pages = pages
    runner, _ = _runner(tmp_path, fake)
    got = runner.list_patient_appointments(P1, START, date(2027, 1, 4))
    assert len(got) == SPEC_PAGE * SPEC_PAGES
    for k, request in enumerate(fake.seen):
        assert request.url.path == f"/v1/{PRACTICE}/patients/{P1}/appointments"
        assert dict(request.url.params) == {
            "startdate": "12/21/2026", "enddate": "01/04/2027", "showcancelled": "true",
            "showpast": "true", "limit": str(SPEC_PAGE), "offset": str(k * SPEC_PAGE)}


def test_r2_20_patient_list_bounds_and_refusal_order(tmp_path: Path) -> None:
    fake = Fake()
    fake.pages = lambda r: {"appointments": [row("A-1")], "next": "x"}
    runner, _ = _runner(tmp_path, fake)
    with pytest.raises(ProbeRefused) as refused:
        runner.list_patient_appointments(P1, START, START)
    assert refused.value.reason == "PAGE_LIMIT" and len(fake.seen) == SPEC_PAGES
    fake2 = Fake()
    fake2.pages = lambda r: {"appointments": [row(f"A-{i}") for i in range(SPEC_PAGE + 1)],
                             "next": None}
    runner2, _ = _runner(tmp_path, fake2)
    with pytest.raises(ProbeRefused) as refused2:
        runner2.list_patient_appointments(P1, START, START)
    assert refused2.value.reason == "PAGE_SIZE"
    fake3 = Fake()
    runner3, _ = _runner(tmp_path, fake3, allow=frozenset({P1, "a/b"}))
    cases = [("a/b", START, START, "ID"), ("PNOTALLOW", START, START, "PATIENT"),
             (P1, START, date(2027, 1, 5), "WINDOW")]
    for patient, start, end, reason in cases:
        with pytest.raises(ProbeRefused) as refused3:
            runner3.list_patient_appointments(patient, start, end)
        assert refused3.value.reason == reason
    assert fake3.seen == []
    runner3.list_patient_appointments(P1, START, date(2027, 1, 4))
    assert len(fake3.seen) == 1


@pytest.mark.parametrize("word", ["open", "Booked", "CHANGED"])
def test_r2_21_reserved_path_words_are_refused_as_appointment_ids(
    tmp_path: Path, word: str
) -> None:
    fake = Fake()
    runner, c = _runner(tmp_path, fake)
    with pytest.raises(ProbeRefused) as refused:
        runner.read_appointment(word)
    assert refused.value.reason == "ID"
    with pytest.raises(ProbeRefused) as refused2:
        runner.book(BookProbe("op-w", "D1", P1, word, "12/21/2026 09:00", "PR7", "AT2", "f"))
    assert refused2.value.reason == "ID"
    assert fake.seen == [] and not c.ledger_path.exists()
    seed(c.ledger_path, "op-r", SLOT, result=word)
    before = c.ledger_path.read_bytes()
    with pytest.raises(ProbeRefused) as refused3:
        runner.cancel("op-r")
    assert refused3.value.reason == "ID"
    assert fake.seen == [] and c.ledger_path.read_bytes() == before


def test_r2_21_reconcile_skips_a_reserved_word_slot(tmp_path: Path) -> None:
    fake = Fake()
    runner, c = _runner(tmp_path, fake, slot_ref_becomes_appointment_ref=True)
    seed(c.ledger_path, "op-r", "open")
    assert runner.reconcile_open() == 0
    assert fake.seen == []


def test_r2_21_observer_sees_each_recorded_response_first_and_never_a_refused_one(
    tmp_path: Path
) -> None:
    fake = Fake()
    fake.appointments["A-1"] = [row("A-1")]
    fake.appointments["A-2"] = [row("A-2", FOREIGN)]
    calls: list[tuple[str, int]] = []
    runner, c = _runner(tmp_path, fake, observer=lambda r: calls.append(
        (r.request.url.path, len(c.record_path.read_bytes()) if c.record_path.exists() else 0)))
    runner.read_appointment("A-1")
    with pytest.raises(ProbeRefused):
        runner.read_appointment("A-2")
    assert calls == [(f"/v1/{PRACTICE}/appointments/A-1", 0)]
    assert len(c.record_path.read_text().splitlines()) == 1


def test_r2_21_observer_raising_on_a_get_leaves_the_ledger_untouched(tmp_path: Path) -> None:
    class Stop(Exception):
        pass

    def observer(response: httpx.Response) -> None:
        if response.request.method == "GET":
            raise Stop

    fake = Fake()
    fake.appointments[SLOT] = [row(SLOT)]
    runner, c = _runner(tmp_path, fake, observer=observer)
    seed(c.ledger_path, "booked", SLOT, result=SLOT)
    before = c.ledger_path.read_bytes()
    with pytest.raises(Stop):
        runner.cancel("booked")  # the read-back GET's observer raises before the cancel intent
    assert c.ledger_path.read_bytes() == before
    assert [r.method for r in fake.seen] == ["GET"]
    assert ProvenanceLedger(c.ledger_path).cancel_state("booked") is None


def test_r2_21_observer_none_keeps_the_runner_record_byte_identical(tmp_path: Path) -> None:
    def scenario(tmp: Path, observer: Callable[[httpx.Response], None] | None) -> bytes:
        fake = Fake()
        fake.appointments["A-1"] = [row("A-1")]
        runner, c = _runner(tmp, fake, observer=observer)
        runner.read_appointment("A-1")
        runner.book(BookProbe("op-1", "D1", P1, SLOT, "12/21/2026 09:00", "PR7", "AT2", "f"))
        return c.record_path.read_bytes()

    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    assert scenario(a, None) == scenario(b, lambda r: None)


# =============================================================================================
# R2-22 body strictness
# =============================================================================================


@pytest.mark.parametrize("content", [b"<html>oops</html>", b'{"a": NaN}', b'{"a": 1, "a": 2}',
                                     b"\xff\xfe"], ids=["non-json", "nan", "dup", "non-utf8"])
def test_r2_22_non_strict_bodies_are_recorded_as_null(tmp_path: Path, content: bytes) -> None:
    fake = Fake()
    fake.override = lambda r: httpx.Response(503, content=content)
    res = go(cfg(tmp_path), steps(read_step("A-1")), fake)
    assert [(o["outcome"], o["status"], o["body"]) for o in res.obs] == [("RESPONSE", 503, None)]
    assert do_build(tmp_path, res, not_probed()).code == 0


# =============================================================================================
# R2-23 bounds, admission and ledger effects (A2-R2)
# =============================================================================================


def footer_max(run_id: str) -> int:
    return len(canon({"kind": "run_end", "v": 1, "run_id": run_id, "observations": 9998})) + 1


def w_put(run_id: str, practice: str = PRACTICE) -> int:
    wide, pseudo = "X" * 64, "ptok:" + "0" * 32
    shapes = []
    for op in ("book", "cancel"):
        form = {"patientid": pseudo, "departmentid": wide, "appointmenttypeid": wide} \
            if op == "book" else None
        shapes.append({"kind": "observation", "v": 1, "run_id": run_id, "seq": 99999,
                       "operation": op, "host": SPEC_HOST, "practice_id": practice,
                       "request": {"slot_id": wide if op == "book" else None,
                                   "appointment_id": wide if op == "cancel" else None,
                                   "patient": pseudo if op == "book" else None, "form": form},
                       "outcome": "TRANSPORT_ERROR", "status": None, "body": None})
    return max(len(canon(s)) + 1 for s in shapes)


def fallback(run_id: str, seq: int, operation: str, request: dict[str, object],
             practice: str = PRACTICE) -> int:
    return len(canon({"kind": "observation", "v": 1, "run_id": run_id, "seq": seq,
                      "operation": operation, "host": SPEC_HOST, "practice_id": practice,
                      "request": request, "outcome": "TRANSPORT_ERROR", "status": None,
                      "body": None})) + 1


GET_A1 = {"slot_id": None, "appointment_id": "A-1", "patient": None, "form": None}


class Padder:
    """A read_appointment('A-1') reply whose length grows by exactly one byte per pad unit."""

    def __init__(self, fake: Fake, appointment: str = "A-1") -> None:
        self.pad = 0
        fake.appointments[appointment] = self  # resolved per request below
        self.appointment = appointment

    def body(self) -> list[dict[str, str]]:
        return [{**row(self.appointment), "pad": "x" * self.pad}]


class PadFake(Fake):
    def __call__(self, request: httpx.Request) -> httpx.Response:
        parts = request.url.path.split("/")[3:]
        if request.method == "GET" and len(parts) == 2 and parts[0] == "appointments":
            found = self.appointments.get(parts[1])
            if isinstance(found, Padder):
                self.seen.append(request)
                return httpx.Response(200, json=found.body())
        return super().__call__(request)


def used_after(tmp: Path, name: str, config_over: dict[str, Any], prefix: list[dict[str, object]],
               pad: int, seed_fn: Callable[[RunConfig], None] | None = None) -> int:
    """Bytes before the footer after running `prefix` with the padded read last."""
    d = tmp / name
    d.mkdir()
    c = cfg(d, **config_over)
    if seed_fn:
        seed_fn(c)
    fake = PadFake()
    padder = Padder(fake)
    padder.pad = pad
    res = go(c, steps(*prefix, read_step("A-1")), fake)
    assert res.code == 0, res.err
    return len(res.record) - len(canon(res.lines[-1])) - 1


def padded_run(tmp: Path, name: str, target_used: int, then: list[dict[str, object]],
               config_over: dict[str, Any] | None = None, prefix: Sequence[dict[str, object]] = (),
               seed_fn: Callable[[RunConfig], None] | None = None,
               fake_setup: Callable[[PadFake], None] | None = None) -> tuple[Result, RunConfig,
                                                                               PadFake]:
    """Run prefix + padded read (so that exactly `target_used` bytes precede the next step),
    then the steps in `then`."""
    over = config_over or {}
    base = used_after(tmp, name + "-cal", over, list(prefix), 0, seed_fn)
    pad = target_used - base
    assert pad >= 0
    d = tmp / name
    d.mkdir()
    c = cfg(d, **over)
    if seed_fn:
        seed_fn(c)
    fake = PadFake()
    padder = Padder(fake)
    padder.pad = pad
    if fake_setup:
        fake_setup(fake)
    res = go(c, steps(*prefix, read_step("A-1"), *then), fake)
    return res, c, fake


def test_r2_23a_exactly_ten_thousand_lines_load_and_one_more_exchange_is_not_sent(
    tmp_path: Path
) -> None:
    for count, code in ((9998, 0), (9999, 2)):
        d = tmp_path / str(count)
        d.mkdir()
        c = cfg(d, slot_ref_becomes_appointment_ref=True)
        seed_many(c.ledger_path, count)
        fake = Fake()
        res = go(c, steps({"op": "reconcile"}), fake)
        assert res.code == code, res.err
        assert len(res.lines) == SPEC_RECORD_LINES
        assert len(fake.seen) == 9998
        assert res.lines[-1]["observations"] == 9998
        if code:
            assert "refused: RECORD_BOUND" in res.err
        assert do_build(d, res, not_probed()).code == 0


def test_r2_23b_exact_byte_maximum_loads_and_one_more_byte_is_refused(tmp_path: Path) -> None:
    def seed_1000(c: RunConfig) -> None:
        seed_many(c.ledger_path, 1000)

    over = {"slot_ref_becomes_appointment_ref": True}
    prefix: list[dict[str, object]] = [{"op": "reconcile"}]
    # with 1000+ observations the actual footer has the same width as the reserved maximum
    base = used_after(tmp_path, "cal", over, prefix, 0, seed_1000)
    run_id_len_footer = footer_max("0" * 32)
    target_used = SPEC_RECORD_BYTES - run_id_len_footer
    d = tmp_path / "exact"
    d.mkdir()
    c = cfg(d, **over)
    seed_1000(c)
    fake = PadFake()
    padder = Padder(fake)
    padder.pad = target_used - base
    res = go(c, steps(*prefix, read_step("A-1")), fake)
    assert res.code == 0, res.err
    assert len(res.record) == SPEC_RECORD_BYTES
    assert do_build(d, res, not_probed()).code == 0
    d2 = tmp_path / "over"
    d2.mkdir()
    c2 = cfg(d2, **over)
    seed_1000(c2)
    fake2 = PadFake()
    padder2 = Padder(fake2)
    padder2.pad = target_used - base + 1
    res2 = go(c2, steps(*prefix, read_step("A-1"), read_step("A-2")), fake2)
    assert res2.code == 2 and "refused: RECORD_BOUND" in res2.err
    assert res2.obs[-1]["outcome"] == "REFUSED" and res2.obs[-1]["request"]["appointment_id"] \
        == "A-1"
    assert not any(r.url.path.endswith("/A-2") for r in fake2.seen)
    assert len(res2.record) <= SPEC_RECORD_BYTES
    assert do_build(d2, res2, not_probed()).code == 0


def test_r2_23c_transport_error_fits_at_the_exact_reserve_and_not_one_byte_below(
    tmp_path: Path
) -> None:
    for name, delta, sent in (("exact", 0, True), ("below", 1, False)):
        (tmp_path / f"{name}-id").mkdir()
        probe = go(cfg(tmp_path / f"{name}-id"), steps())
        need = fallback(probe.run_id, 3, "read_appointment",
                        {"slot_id": None, "appointment_id": "A-LOST", "patient": None,
                         "form": None})
        target = SPEC_RECORD_BYTES - need - footer_max(probe.run_id) + delta

        def setup(fake: PadFake) -> None:
            def lost(request: httpx.Request) -> httpx.Response | None:
                if request.url.path.endswith("/A-LOST"):
                    raise httpx.ConnectError("synthetic", request=request)
                return None
            fake.override = lost

        res, c, fake = padded_run(tmp_path, name, target, [read_step("A-LOST")],
                                  fake_setup=setup)
        lost_sent = any(r.url.path.endswith("/A-LOST") for r in fake.seen)
        assert lost_sent is sent
        if sent:
            assert res.obs[-1]["outcome"] == "TRANSPORT_ERROR"
            assert "refused: ConnectError" in res.err
        else:
            assert "refused: RECORD_BOUND" in res.err
        assert len(res.record) <= SPEC_RECORD_BYTES
        assert do_build(c.record_path.parent, res, not_probed()).code == 0


def test_r2_23d_final_read_over_budget_exits_two(tmp_path: Path) -> None:
    probe = go(cfg(tmp_path), steps())
    target = SPEC_RECORD_BYTES - footer_max(probe.run_id) - fallback(
        probe.run_id, 3, "read_appointment", {**GET_A1, "appointment_id": "A-2"})
    res, c, fake = padded_run(tmp_path, "d", target, [read_step("A-2")],
                              fake_setup=lambda f: f.appointments.__setitem__("A-2",
                                                                              [row("A-2")]))
    assert res.code == 2 and "refused: RECORD_BOUND" in res.err
    assert res.obs[-1]["outcome"] == "REFUSED" and res.lines[-1]["kind"] == "run_end"
    assert sum(1 for x in res.lines if x["kind"] == "run_end") == 1


def _booked(c: RunConfig) -> None:
    seed(c.ledger_path, "booked", SLOT, result=SLOT)


def test_r2_23e_cancel_readback_over_budget_stops_before_the_cancel_intent(
    tmp_path: Path
) -> None:
    probe = go(cfg(tmp_path), steps())
    rid = probe.run_id
    get_fb = fallback(rid, 3, "read_appointment", {**GET_A1, "appointment_id": SLOT})
    target = SPEC_RECORD_BYTES - footer_max(rid) - w_put(rid) - get_fb
    res, c, fake = padded_run(tmp_path, "e", target, [{"op": "cancel", "operation_id": "booked"}],
                              seed_fn=_booked,
                              fake_setup=lambda f: f.appointments.__setitem__(SLOT, [row(SLOT)]))
    assert res.code == 2 and "refused: RECORD_BOUND" in res.err
    assert [r.method for r in fake.seen].count("PUT") == 0
    ledger = ProvenanceLedger(c.ledger_path)
    assert ledger.cancel_state("booked") is None
    runner = ProbeRunner(_probe_cfg(c), httpx.Client(transport=httpx.MockTransport(Fake())),
                         ProvenanceLedger(c.ledger_path))
    assert runner.book(BookProbe("after", "D1", P1, "S-300", "12/21/2026 09:00", "PR7", "AT2",
                                 "f")) == "S-300"


def test_r2_23f_implicit_reconcile_get_over_budget_stops_before_the_new_intent(
    tmp_path: Path
) -> None:
    probe = go(cfg(tmp_path), steps())
    rid = probe.run_id
    get_fb = fallback(rid, 3, "read_appointment", {**GET_A1, "appointment_id": "S-1"})
    target = SPEC_RECORD_BYTES - footer_max(rid) - w_put(rid) - get_fb
    res, c, fake = padded_run(
        tmp_path, "f", target, [book_step("new", slot="S-2")],
        config_over={"slot_ref_becomes_appointment_ref": True},
        seed_fn=lambda c: seed(c.ledger_path, "prior", "S-1"),
        fake_setup=lambda f: f.appointments.__setitem__("S-1", [row("S-1")]))
    assert res.code == 2 and "refused: RECORD_BOUND" in res.err
    ledger = ProvenanceLedger(c.ledger_path)
    assert ledger.find("new") is None
    assert [r.operation_id for r in ledger.open_records()] == ["prior"]
    assert all(r.method == "GET" for r in fake.seen)


def test_r2_23g_book_reply_over_budget_keeps_the_durable_result(tmp_path: Path) -> None:
    probe = go(cfg(tmp_path), steps())
    rid = probe.run_id
    target = SPEC_RECORD_BYTES - footer_max(rid) - w_put(rid)

    def setup(fake: PadFake) -> None:
        fake.book_replies.append(lambda r: httpx.Response(
            200, json=[{**row(SLOT), "pad": "y" * 2000}]))

    res, c, fake = padded_run(tmp_path, "g", target, [book_step(), read_step("A-1")],
                              fake_setup=setup)
    assert res.code == 2 and "refused: RECORD_BOUND" in res.err
    assert (res.obs[-1]["operation"], res.obs[-1]["outcome"]) == ("book", "REFUSED")
    assert ProvenanceLedger(c.ledger_path).outcome("op-1") == "BOOKED"
    assert sum(1 for x in res.lines if x["kind"] == "run_end") == 1
    assert [r.method for r in fake.seen].count("PUT") == 1
    # E10 returns normally: the runner completes its own masked line for the PUT
    runner_lines = [json.loads(x) for x in c.runner_record_path.read_text().splitlines()]
    assert runner_lines[-1]["method"] == "PUT"


def test_r2_23g_no_request_after_the_run_turned_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """E2: once E10 has made the run terminal, a further request in the same runner call (an
    instrumented runner that reads after booking) is refused in the hook and never sent, even
    though budget remains (the oversized reply was never written)."""
    original_book = ProbeRunner.book

    def book(self: ProbeRunner, probe_: BookProbe) -> str:
        result = original_book(self, probe_)
        self.read_appointment("A-9")
        return result

    monkeypatch.setattr(ProbeRunner, "book", book)

    fake = Fake()
    fake.book_replies.append(lambda r: httpx.Response(
        200, json=[{**row(SLOT), "pad": "y" * SPEC_RECORD_BYTES}]))
    fake.appointments["A-9"] = [row("A-9")]
    res = go(cfg(tmp_path), steps(book_step()), fake)
    assert res.code == 2 and "refused: RECORD_BOUND" in res.err
    assert [r.method for r in fake.seen] == ["PUT"]
    assert [(o["operation"], o["outcome"]) for o in res.obs] == [("book", "REFUSED")]
    assert len(res.record) < 4096  # budget remained: only E2 can have stopped the GET


def test_r2_23h_instrumented_oversize_put_is_refused_after_the_intent_and_holds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    probe = go(cfg(tmp_path), steps())
    rid = probe.run_id
    target = SPEC_RECORD_BYTES - footer_max(rid) - w_put(rid)
    original_put = ProbeRunner._put

    def put(self: ProbeRunner, url: str, data: dict[str, str] | None = None) -> httpx.Response:
        return original_put(self, url, data={**(data or {}), "zpad": "z" * 1000})

    monkeypatch.setattr(ProbeRunner, "_put", put)
    res, c, fake = padded_run(tmp_path, "h", target, [book_step()])
    assert res.code == 2 and "refused: RECORD_BOUND" in res.err
    assert [r.method for r in fake.seen].count("PUT") == 0
    assert [r.operation_id for r in ProvenanceLedger(c.ledger_path).open_records()] == ["op-1"]
    monkeypatch.setattr(ProbeRunner, "_put", original_put)
    runner = ProbeRunner(_probe_cfg(c), httpx.Client(transport=httpx.MockTransport(Fake())),
                         ProvenanceLedger(c.ledger_path))
    with pytest.raises(ProbeRefused) as refused:
        runner.book(BookProbe("op-2", "D1", P1, "S-200", "12/21/2026 09:00", "PR7", "AT2", "f"))
    assert refused.value.reason == "UNRECONCILED"


@pytest.mark.parametrize("practice", [PRACTICE, "1959" * 16], ids=["configured", "max-width"])
@pytest.mark.parametrize("ledger_state", ["empty", "booked"])
def test_r2_23i_admission_before_book_exact_and_one_byte_short(
    tmp_path: Path, practice: str, ledger_state: str
) -> None:
    over = {"practice_id": practice, "preview_practice_id": practice}
    probe_dir = tmp_path / "probe"
    probe_dir.mkdir()
    probe = go(cfg(probe_dir, **over), steps())
    rid = probe.run_id
    seed_fn = _booked if ledger_state == "booked" else None
    for name, delta, admitted in (("exact", 0, True), ("short", 1, False)):
        target = SPEC_RECORD_BYTES - footer_max(rid) - w_put(rid, practice) + delta
        def big_reply(fake: PadFake) -> None:
            fake.book_replies.append(lambda r: httpx.Response(
                200, json=[{**row("S-200"), "pad": "y" * 2000}]))

        res, c, fake = padded_run(tmp_path, name, target, [book_step("op-n", slot="S-200")],
                                  config_over=over, seed_fn=seed_fn, fake_setup=big_reply)
        before_exists = ledger_state == "booked"
        puts = [r for r in fake.seen if r.method == "PUT"]
        assert len(res.record) <= SPEC_RECORD_BYTES
        if admitted:
            # A0 reserves only the PUT fallback: the PUT is sent, the reply line cannot fit
            assert len(puts) == 1
            assert res.code == 2 and "refused: RECORD_BOUND" in res.err
            assert (res.obs[-1]["operation"], res.obs[-1]["outcome"]) == ("book", "REFUSED")
            assert ProvenanceLedger(c.ledger_path).outcome("op-n") == "BOOKED"
        else:
            assert res.code == 2 and "refused: RECORD_BOUND" in res.err
            assert puts == []
            assert c.ledger_path.exists() is before_exists
            if before_exists:
                assert ProvenanceLedger(c.ledger_path).find("op-n") is None
            runner = ProbeRunner(_probe_cfg(c),
                                 httpx.Client(transport=httpx.MockTransport(Fake())),
                                 ProvenanceLedger(c.ledger_path))
            assert runner.book(BookProbe("again", "D1", P1, "S-201", "12/21/2026 09:00", "PR7",
                                         "AT2", "f")) == "S-201"
        assert sum(1 for x in res.lines if x["kind"] == "run_end") == 1


def test_r2_23i_admission_by_lines_before_book(tmp_path: Path) -> None:
    for count, admitted in ((9997, True), (9998, False)):
        d = tmp_path / str(count)
        d.mkdir()
        c = cfg(d, slot_ref_becomes_appointment_ref=True)
        seed_many(c.ledger_path, count)
        fake = Fake()
        for i in range(count):
            fake.appointments[f"S-{i}"] = [row(f"S-{i}")]
        res = go(c, steps({"op": "reconcile"}, book_step("op-n", slot="S-X")), fake)
        puts = [r for r in fake.seen if r.method == "PUT"]
        if admitted:
            assert res.code == 0, res.err
            assert len(res.lines) == SPEC_RECORD_LINES and len(puts) == 1
        else:
            assert res.code == 2 and "refused: RECORD_BOUND" in res.err
            assert puts == [] and ProvenanceLedger(c.ledger_path).find("op-n") is None


def test_r2_23j_admission_before_cancel_reserves_only_the_put(tmp_path: Path) -> None:
    probe = go(cfg(tmp_path), steps())
    rid = probe.run_id
    exact = SPEC_RECORD_BYTES - footer_max(rid) - w_put(rid)
    for name, target in (("short", exact + 1), ("exact", exact)):
        res, c, fake = padded_run(
            tmp_path, name, target, [{"op": "cancel", "operation_id": "booked"}],
            seed_fn=_booked, fake_setup=lambda f: f.appointments.__setitem__(SLOT, [row(SLOT)]))
        assert res.code == 2 and "refused: RECORD_BOUND" in res.err
        cancel_requests = [r for r in fake.seen if SLOT in r.url.path]
        assert cancel_requests == []  # short: refused at A0; exact: read-back refused at E4
        assert ProvenanceLedger(c.ledger_path).cancel_state("booked") is None


def test_r2_23k_lost_reply_after_exact_admission_is_recorded(tmp_path: Path) -> None:
    probe = go(cfg(tmp_path), steps())
    rid = probe.run_id
    target = SPEC_RECORD_BYTES - footer_max(rid) - w_put(rid)

    def setup(fake: PadFake) -> None:
        def lost(request: httpx.Request) -> httpx.Response | None:
            if request.method == "PUT":
                raise httpx.ReadTimeout("synthetic", request=request)
            return None
        fake.override = lost

    res, c, fake = padded_run(tmp_path, "k", target, [book_step()], fake_setup=setup)
    assert res.code == 2 and "refused: RESULT_UNKNOWN" in res.err
    assert (res.obs[-1]["operation"], res.obs[-1]["outcome"]) == ("book", "TRANSPORT_ERROR")
    assert ProvenanceLedger(c.ledger_path).outcome("op-1") == "RESULT_UNKNOWN"
    assert len(res.record) <= SPEC_RECORD_BYTES


def test_r2_23l_result_is_persisted_before_the_observer_and_append_failure_holds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    c = cfg(tmp_path)
    at_observer: list[str | None] = []
    original_record = ProbeRunner._record

    def record(self: ProbeRunner, method: str, url: str, response: httpx.Response,
               body: object) -> None:
        if method == "PUT":
            at_observer.append(ProvenanceLedger(c.ledger_path).outcome("op-1"))
        original_record(self, method, url, response, body)

    monkeypatch.setattr(ProbeRunner, "_record", record)
    res = go(c, steps(book_step()))
    assert res.code == 0, res.err
    assert at_observer == ["BOOKED"]
    other = tmp_path / "fail"
    other.mkdir()
    c2 = cfg(other)

    def fail(self: ProvenanceLedger, *a: object) -> None:
        raise OSError("synthetic append failure")

    monkeypatch.setattr(ProvenanceLedger, "append_result", fail)
    fake = Fake()
    res2 = go(c2, steps(book_step(), book_step("op-2", slot="S-200"), read_step("A-1")), fake)
    assert res2.code == 2 and "refused: LEDGER" in res2.err
    assert "skipped: step 1" in res2.err
    assert [r.method for r in fake.seen] == ["PUT", "GET"]
    assert ProvenanceLedger(c2.ledger_path).outcome("op-1") is None


# =============================================================================================
# R2-24 output paths
# =============================================================================================


def test_r2_24_output_path_collisions_refused_before_anything(tmp_path: Path) -> None:
    fake = Fake()
    (tmp_path / "exists.jsonl").write_text("x")
    cases = [
        (cfg(tmp_path, record_path=tmp_path / "exists.jsonl"), "EXISTS"),
        (cfg(tmp_path, runner_record_path=tmp_path / "record.jsonl"), "PATHS"),
        (cfg(tmp_path, ledger_path=tmp_path / "record.jsonl"), "PATHS"),
    ]
    alias = tmp_path / "alias.jsonl"
    alias.symlink_to(tmp_path / "ledger-real.jsonl")
    (tmp_path / "ledger-real.jsonl").write_text("")
    cases.append((cfg(tmp_path, ledger_path=tmp_path / "ledger-real.jsonl",
                      runner_record_path=alias), "PATHS"))
    hard = tmp_path / "hard.jsonl"
    os.link(tmp_path / "ledger-real.jsonl", hard)
    cases.append((cfg(tmp_path, ledger_path=tmp_path / "ledger-real.jsonl",
                      runner_record_path=hard), "PATHS"))
    for config, code in cases:
        res = go(config, steps(read_step("A-1")), fake)
        assert res.code == 2 and res.err.strip() == f"refused: {code}"
        assert res.out == ""
    assert fake.seen == []
    assert (tmp_path / "exists.jsonl").read_text() == "x"
    assert not (tmp_path / "record.jsonl").exists()


# =============================================================================================
# R2-25 builder
# =============================================================================================


def _cap1_run(tmp: Path) -> Result:
    return go(cfg(tmp), steps(book_step(), read_step({"result_of": 0})))


def test_r2_25_builder_fills_digests_and_prints_the_file_digest(tmp_path: Path) -> None:
    res = _cap1_run(tmp_path)
    index_file, digest = export_index(tmp_path)
    claims = confirmed("slot_ref_becomes_appointment_ref", {"book": 2, "readback": 3},
                       [OCCUPIED_EXPORT])
    built = do_build(tmp_path, res, claims, index_files=[index_file])
    assert built.code == 0, built.err
    assert built.out.splitlines() == [f"EVIDENCE_SHA256 {sha(built.record)}"]
    doc = json.loads(built.record)
    assert built.record == canon(doc)
    lines = res.record.split(b"\n")
    assert doc["capabilities"][0]["observations"] == [
        {"role": "book", "seq": 2, "line_sha256": sha(lines[1])},
        {"role": "readback", "seq": 3, "line_sha256": sha(lines[2])}]
    assert doc["error_mappings"][0]["provenance"] == {"source": "export", "page": "p10.txt",
                                                      "page_sha256": digest}
    loaded = vbc_evidence.load_evidence(
        built.record, res.record,
        trusted=vbc_evidence.TrustedRun(res.run_id, sha(res.record), sha(built.record)),
        practice_id=PRACTICE, export_index={"p10.txt": digest})
    assert loaded.mode == "fixture" and not loaded.capabilities().slot_ref_becomes_appointment_ref


@pytest.mark.parametrize(("mutate", "code"), [
    ("failing", "OBSERVATION"), ("digest", "RECORD_DIGEST"), ("claims", "CLAIMS"),
    ("range", "LINE_RANGE"), ("page", "EXPORT_PAGE"), ("exists", "EXISTS"),
])
def test_r2_25_builder_refusals_publish_nothing(tmp_path: Path, mutate: str, code: str) -> None:
    res = _cap1_run(tmp_path)
    claims: dict[str, object] = confirmed("slot_ref_becomes_appointment_ref",
                                          {"book": 2, "readback": 2})
    if mutate == "digest":
        res = dataclasses.replace(res, record=res.record + b"x")
        claims = not_probed()
    elif mutate == "claims":
        claims = {"capabilities": [{"capability": 1}], "error_mappings": []}
    elif mutate == "range":
        claims = confirmed("slot_ref_becomes_appointment_ref", {"book": 2, "readback": 4})
    elif mutate == "page":
        claims = {**not_probed(), "error_mappings": [
            {**OCCUPIED_EXPORT, "provenance": {"source": "export", "page": "missing.txt"}}]}
    elif mutate == "exists":
        (tmp_path / "evidence.json").write_text("competitor")
        claims = not_probed()
    built = do_build(tmp_path, res, claims)
    assert built.code == 2 and built.err.strip() == f"refused: {code}"
    assert built.out == ""
    leftovers = [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []
    if mutate == "exists":
        assert (tmp_path / "evidence.json").read_text() == "competitor"
    else:
        assert not (tmp_path / "evidence.json").exists()


@pytest.mark.parametrize("stage", ["P1-fsync", "P2-concurrent", "P2-other", "P3-unlink",
                                   "P4-dirsync"])
def test_r2_25_publication_failure_stages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    res = _cap1_run(tmp_path)
    clean = do_build(tmp_path, res, not_probed(), name="clean.json")  # unfaulted reference
    assert clean.code == 0, clean.err
    real_fsync, real_link, real_unlink = os.fsync, os.link, os.unlink
    evidence = tmp_path / "evidence.json"

    def fsync(fd: int) -> None:
        is_dir = stat.S_ISDIR(os.fstat(fd).st_mode)
        if (stage == "P1-fsync" and not is_dir) or (stage == "P4-dirsync" and is_dir):
            raise OSError("synthetic fsync failure")
        real_fsync(fd)

    def link(src: Any, dst: Any) -> None:
        if stage == "P2-concurrent":
            Path(dst).write_text("competitor")
        if stage == "P2-other":
            raise PermissionError("synthetic link failure")
        real_link(src, dst)

    def unlink(path: Any, *a: Any, **k: Any) -> None:
        if stage == "P3-unlink" and str(path).endswith(".tmp"):
            raise OSError("synthetic unlink failure")
        real_unlink(path, *a, **k)

    monkeypatch.setattr("haloflow.m05.vbc_evidence_run.os.fsync", fsync)
    monkeypatch.setattr("haloflow.m05.vbc_evidence_run.os.link", link)
    monkeypatch.setattr("haloflow.m05.vbc_evidence_run.os.unlink", unlink)
    built = do_build(tmp_path, res, not_probed())
    monkeypatch.undo()
    temps = [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]
    expected = {"P1-fsync": ("IO", False, False), "P2-concurrent": ("EXISTS", True, False),
                "P2-other": ("IO", False, False), "P3-unlink": ("IO_AFTER_PUBLISH", True, True),
                "P4-dirsync": ("IO_AFTER_PUBLISH", True, False)}[stage]
    assert built.code == 2 and built.err.strip() == f"refused: {expected[0]}"
    assert built.out == ""
    assert evidence.exists() is expected[1]
    assert bool(temps) is expected[2]
    if stage == "P2-concurrent":
        assert evidence.read_text() == "competitor"
    if stage in ("P3-unlink", "P4-dirsync"):
        # A2-RED-4: what was published is the complete verified file, byte for byte
        kept = evidence.read_bytes()
        assert kept == clean.record
        loaded = vbc_evidence.load_evidence(
            kept, res.record, trusted=vbc_evidence.TrustedRun(res.run_id, sha(res.record),
                                                              sha(kept)),
            practice_id=PRACTICE, export_index={})
        assert loaded.mode == "fixture"
    if stage == "P3-unlink":
        assert [t.read_bytes() for t in temps] == [clean.record]


def test_r2_25_redacted_proof_refused(tmp_path: Path) -> None:
    fake = Fake()
    reply = row(SLOT, P1, providerid=f"Q{P2}")
    fake.book_replies.append(lambda r: httpx.Response(200, json=[reply]))
    fake.appointments[SLOT] = [reply]
    res = go(cfg(tmp_path), steps(book_step(), read_step({"result_of": 0})), fake)
    built = do_build(tmp_path, res, confirmed("slot_ref_becomes_appointment_ref",
                                              {"book": 2, "readback": 3}))
    assert built.code == 2 and built.err.strip() == "refused: REDACTED_PROOF"


def test_r2_25_pseudonym_under_a_non_patient_proof_key_is_refused(tmp_path: Path) -> None:
    """A provider id equal to an allowlisted id becomes the same ptok in book and read-back:
    the gate would accept the equality, the builder must not (4.5a: ptok only under
    patientid)."""
    res = go(cfg(tmp_path, patient_allowlist=frozenset({P1, "PR7"})),
             steps(book_step(), read_step({"result_of": 0})))
    assert res.code == 0, res.err
    assert res.obs[0]["body"][0]["providerid"] == ptok("PR7") == res.obs[1]["body"][0]["providerid"]
    claims = [("slot_ref_becomes_appointment_ref", {"book": 2, "readback": 3})]
    assert gate_load(res.record, res.run_id, claims).startswith("LOADED:fixture:False")
    built = do_build(tmp_path, res, confirmed("slot_ref_becomes_appointment_ref",
                                              {"book": 2, "readback": 3}))
    assert built.code == 2 and built.err.strip() == "refused: REDACTED_PROOF"


# =============================================================================================
# R2-26 import boundary
# =============================================================================================


def test_r2_26_producer_import_does_not_load_the_ehr_package() -> None:
    code = ("import sys, haloflow.m05.vbc_evidence_run as m; "
            "print(any(n == 'haloflow.ehr' or n.startswith('haloflow.ehr.') for n in sys.modules))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         env={**os.environ}, check=False)
    assert out.stdout.strip() == "False", out.stderr


# =============================================================================================
# R2-27 CAP-4 end to end (A2-R3)
# =============================================================================================


def _cap4(tmp: Path, *, readback: object = None, lost_second: bool = False,
          tail: Sequence[dict[str, object]] = ()) -> tuple[Result, Fake, RunConfig]:
    fake = Fake()
    if lost_second:
        def second(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("synthetic", request=request)
        fake.book_replies.extend([lambda r: httpx.Response(200, json=[row(SLOT)]), second])
    else:
        fake.book_replies.extend([lambda r: httpx.Response(200, json=[row(SLOT)]),
                                  occupied_409])
    fake.appointments[SLOT] = readback if readback is not None else [row(SLOT)]
    c = cfg(tmp)
    res = go(c, steps(book_step(), book_step("op-2"), read_step({"result_of": 0}), *tail), fake)
    return res, fake, c


def test_r2_27_cap4_end_to_end_read_only_after_the_409(tmp_path: Path) -> None:
    index_file, digest = export_index(tmp_path)
    tail: list[dict[str, object]] = [book_step("op-3", slot="S-300"),
                                     {"op": "cancel", "operation_id": "op-1"}, {"op": "reconcile"}]
    res, fake, c = _cap4(tmp_path, tail=tail)
    assert res.code == 2 and "refused: RESULT_UNKNOWN" in res.err
    for k in (3, 4, 5):
        assert f"skipped: step {k}" in res.err
    assert [r.method for r in fake.seen] == ["PUT", "PUT", "GET"]
    assert ProvenanceLedger(c.ledger_path).outcome("op-2") == "RESULT_UNKNOWN"
    claims = confirmed("conflict_signal", {"first_book": 2, "second_book": 3, "readback": 4},
                       [OCCUPIED_EXPORT])
    built = do_build(tmp_path, res, claims, index_files=[index_file])
    assert built.code == 0, built.err
    loaded = vbc_evidence.load_evidence(
        built.record, res.record,
        trusted=vbc_evidence.TrustedRun(res.run_id, sha(res.record), sha(built.record)),
        practice_id=PRACTICE, export_index={"p10.txt": digest})
    assert loaded.capabilities().conflict_signal == "generic"


def test_r2_27_cap4_variants(tmp_path: Path) -> None:
    index_file, _ = export_index(tmp_path)
    claims = confirmed("conflict_signal", {"first_book": 2, "second_book": 3, "readback": 4},
                       [OCCUPIED_EXPORT])
    changed = tmp_path / "changed"
    changed.mkdir()
    res, _, _ = _cap4(changed, readback=[row(SLOT, providerid="PR8")])
    assert do_build(changed, res, claims, index_files=[index_file]).err.strip() == \
        "refused: OBSERVATION"
    missing = tmp_path / "missing"
    missing.mkdir()
    res2, _, _ = _cap4(missing)
    two_roles = confirmed("conflict_signal", {"first_book": 2, "second_book": 3},
                          [OCCUPIED_EXPORT])
    assert do_build(missing, res2, two_roles, index_files=[index_file]).err.strip() == \
        "refused: ROLES"
    lost = tmp_path / "lost"
    lost.mkdir()
    res3, fake3, c3 = _cap4(lost, lost_second=True)
    assert res3.obs[1]["outcome"] == "TRANSPORT_ERROR"
    assert do_build(lost, res3, claims, index_files=[index_file]).err.strip() == \
        "refused: OBSERVATION"
    assert ProvenanceLedger(c3.ledger_path).outcome("op-2") == "RESULT_UNKNOWN"
    assert [r.method for r in fake3.seen] == ["PUT", "PUT", "GET"]
    probe_map = tmp_path / "probe"
    probe_map.mkdir()
    res4, _, _ = _cap4(probe_map)
    probed = {**OCCUPIED_EXPORT, "provenance": {"source": "probe", "seq": 3}}
    built = do_build(probe_map, res4, {**not_probed(), "error_mappings": [probed]})
    assert built.code == 0, built.err
    loaded = vbc_evidence.load_evidence(
        built.record, res4.record,
        trusted=vbc_evidence.TrustedRun(res4.run_id, sha(res4.record), sha(built.record)),
        practice_id=PRACTICE, export_index={})
    assert vbc_evidence.classify_book_error(409, json.dumps({"error": MSG}).encode(), loaded) \
        .name == "GENERIC"


# =============================================================================================
# R2-28 steps preflight
# =============================================================================================


@pytest.mark.parametrize("data", [
    b'{"v": 1, "steps": [{"op": "read_patient"}]}',
    b'{"v": 1, "steps": [{"op": "read_patient", "patient_id": "PSYNQ7X1", "x": 1}]}',
    b'{"v": 1, "steps": [{"op": "read_patient", "patient_id": 7}]}',
    b'{"v": 1, "steps": [{"op": "book", "operation_id": "o", "department_id": "D1", '
    b'"patient_id": "PSYNQ7X1", "slot_id": "S-1", "expected_start": "x", "provider_id": "P", '
    b'"appointment_type_id": "A", "expected_status": "f"}, '
    b'{"op": "read_appointment", "appointment_id": {"result_of": true}}]}',
    b'{"v": 1, "steps": [{"op": "read_open_slots", "department_id": "D1", '
    b'"appointment_type_id": "AT2", "start_date": "2026-1-05", "end_date": "2026-01-06"}]}',
    b'{"v": 1, "steps": [{"op": "read_open_slots", "department_id": "D1", '
    b'"appointment_type_id": "AT2", "start_date": "2026-02-30", "end_date": "2026-03-01"}]}',
    b'{"v": 1, "steps": [{"op": "read_appointment", "appointment_id": {"result_of": 1}}, '
    b'{"op": "reconcile"}]}',
    b'{"v": 1, "steps": [{"op": "read_appointment", "appointment_id": {"result_of": 0}}]}',
    b'{"v": 1, "steps": [{"op": "reconcile"}, '
    b'{"op": "read_appointment", "appointment_id": {"result_of": 0}}]}',
    b'{"v": 1, "steps": [{"op": "delete"}]}',
    b'{"v": 1, "steps": [' + b", ".join([b'{"op": "reconcile"}'] * 101) + b"]}",
    b'{"v": 1, "v": 1, "steps": []}',
    b'{"v": 1, "steps": [{"op": "read_patient", "patient_id": NaN}]}',
    b'{"v": 2, "steps": []}',
], ids=["missing", "extra", "wrong-type", "bool-index", "bad-date", "impossible-date", "forward",
        "self", "non-book", "unknown-op", "too-many", "dup-key", "nan", "version"])
def test_r2_28_structural_failures_refused_before_any_file_or_request(
    tmp_path: Path, data: bytes
) -> None:
    fake = Fake()
    c = cfg(tmp_path)
    res = go(c, data, fake)
    assert res.code == 2 and res.err.strip() == "refused: STEPS"
    assert res.out == "" and not c.record_path.exists() and fake.seen == []


def test_r2_28_result_of_a_book_that_raised_is_refused_without_request(tmp_path: Path) -> None:
    fake = Fake()
    fake.book_replies.append(lambda r: httpx.Response(500, json={"error": "x"}))
    res = go(cfg(tmp_path), steps(book_step(), {"op": "read_patient", "patient_id": P1},
                                  read_step({"result_of": 0})), fake)
    assert res.code == 2 and "refused: RESULT_UNKNOWN" in res.err
    assert [r.method for r in fake.seen] == ["PUT", "GET"]
    ok = tmp_path / "ok"
    ok.mkdir()
    fake2 = Fake()
    fake2.book_replies.append(lambda r: httpx.Response(500, json={"error": "x"}))
    c2 = cfg(ok, writes=True)
    res2 = go(c2, steps({"op": "read_patient", "patient_id": P1}, book_step(),
                        read_step({"result_of": 1})), fake2)
    assert "refused: RESULT_UNKNOWN" in res2.err
    # RESULT_OF: the referenced book raised; the read-back step sends nothing and ends the run
    assert [r.method for r in fake2.seen] == ["GET", "PUT"]


# =============================================================================================
# v1r1 corrections (Codex 9c3acba3): A2-RED-1 .. A2-RED-4 and CLI entry coverage
# =============================================================================================


def _with_note(base: object, note: str) -> bytes:
    """A JSON reply text: `base` (a one-row list) with a raw `"note": <note>` member appended."""
    text = json.dumps(base)
    assert text.endswith("}]")
    return (text[:-2] + f', "note": {note}}}]').encode()


BODY_CASES = {  # name -> (raw JSON member text, expected recorded value or None for body null)
    "overflow": ("1e999", None),
    "lone-surrogate": ('"\\ud800"', None),
    "finite": ("1e3", 1000.0),
    "unicode": ('"\\u00e9t\\u00e9"', "été"),
}


@pytest.mark.parametrize("case", list(BODY_CASES))
def test_a2_red_1_get_body_boundary_keeps_the_exchange(tmp_path: Path, case: str) -> None:
    raw, value = BODY_CASES[case]
    fake = Fake()
    fake.override = lambda r: httpx.Response(200, content=_with_note([row("A-1")], raw)) \
        if r.url.path.endswith("/appointments/A-1") else None
    res = go(cfg(tmp_path), steps(read_step("A-1")), fake)
    assert res.code == 0, res.err
    assert len(fake.seen) == 1 and len(res.obs) == 1
    obs = res.obs[0]
    assert (obs["seq"], obs["operation"], obs["request"]["appointment_id"], obs["outcome"],
            obs["status"]) == (2, "read_appointment", "A-1", "RESPONSE", 200)
    if value is None:
        assert obs["body"] is None
    else:
        assert obs["body"] == [{**row("A-1", ptok(P1)), "note": value}]
    assert res.lines[-1]["observations"] == 1
    assert do_build(tmp_path, res, not_probed()).code == 0


@pytest.mark.parametrize("case", list(BODY_CASES))
def test_a2_red_1_put_body_boundary_keeps_the_exchange_after_booked(
    tmp_path: Path, case: str
) -> None:
    raw, value = BODY_CASES[case]
    fake = Fake()
    fake.book_replies.append(lambda r: httpx.Response(200, content=_with_note([row(SLOT)], raw)))
    c = cfg(tmp_path)
    res = go(c, steps(book_step()), fake)
    assert res.code == 0, res.err
    assert [r.method for r in fake.seen] == ["PUT"] and len(res.obs) == 1
    obs = res.obs[0]
    assert (obs["seq"], obs["operation"], obs["request"]["slot_id"], obs["outcome"],
            obs["status"]) == (2, "book", SLOT, "RESPONSE", 200)
    assert obs["request"]["form"] == {"patientid": ptok(P1), "departmentid": "D1",
                                      "appointmenttypeid": "AT2"}
    if value is None:
        assert obs["body"] is None
    else:
        assert obs["body"] == [{**row(SLOT, ptok(P1)), "note": value}]
    assert res.lines[-1]["observations"] == 1
    assert ProvenanceLedger(c.ledger_path).outcome("op-1") == "BOOKED"
    assert do_build(tmp_path, res, not_probed()).code == 0


def test_a2_red_2_read_back_uses_the_returned_appointment_of_the_referenced_booking(
    tmp_path: Path
) -> None:
    fake = Fake()
    fake.book_replies.extend([lambda r: httpx.Response(200, json=[row("A-900")]),
                              lambda r: httpx.Response(200, json=[row("A-901")])])
    fake.appointments["A-900"] = [row("A-900")]
    fake.appointments["A-901"] = [row("A-901")]
    res = go(cfg(tmp_path), steps(book_step("op-1", slot="S-100"), book_step("op-2", slot="S-200"),
                                  read_step({"result_of": 1}), read_step({"result_of": 0})), fake)
    assert res.code == 0, res.err
    assert fake.paths() == [("PUT", f"/v1/{PRACTICE}/appointments/S-100"),
                            ("PUT", f"/v1/{PRACTICE}/appointments/S-200"),
                            ("GET", f"/v1/{PRACTICE}/appointments/A-901"),
                            ("GET", f"/v1/{PRACTICE}/appointments/A-900")]
    assert [o["request"]["appointment_id"] for o in res.obs[2:]] == ["A-901", "A-900"]


def test_a2_red_2_unresolved_result_of_ends_the_run(tmp_path: Path) -> None:
    fake = Fake()
    fake.book_replies.append(lambda r: httpx.Response(500, json={"error": "x"}))
    res = go(cfg(tmp_path), steps(book_step(), read_step({"result_of": 0}),
                                  {"op": "read_patient", "patient_id": P1},
                                  read_step("A-1")), fake)
    assert res.code == 2
    assert res.err.splitlines()[-1] == "refused: RESULT_UNKNOWN"
    assert "skipped" not in res.err
    assert [r.method for r in fake.seen] == ["PUT"]  # nothing after the unresolved reference
    assert [o["operation"] for o in res.obs] == ["book"]
    assert res.lines[-1]["observations"] == 1


def _lost_put(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("synthetic lost reply", request=request)


@pytest.mark.parametrize("reason", ["RESULT_UNKNOWN", "CANCEL_UNKNOWN", "LEDGER"])
def test_a2_red_2_each_uncertain_write_continues_read_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    fake = Fake()
    fake.appointments["A-7"] = [row("A-7")]
    prefix: list[dict[str, object]] = [book_step()]
    if reason == "RESULT_UNKNOWN":
        fake.book_replies.append(_lost_put)
    elif reason == "CANCEL_UNKNOWN":
        fake.override = lambda r: _lost_put(r) if r.url.path.endswith("/cancel") else None
        prefix.append({"op": "cancel", "operation_id": "op-1"})
    else:
        def fail(self: ProvenanceLedger, *a: object) -> None:
            raise OSError("synthetic append failure")
        monkeypatch.setattr(ProvenanceLedger, "append_result", fail)
    tail: list[dict[str, object]] = [
        {"op": "read_patient", "patient_id": P1}, book_step("op-9", slot="S-900"),
        {"op": "cancel", "operation_id": "op-1"}, {"op": "reconcile"}, read_step("A-7")]
    c = cfg(tmp_path)
    res = go(c, steps(*prefix, *tail), fake)
    n = len(prefix)
    assert res.code == 2
    assert res.err.splitlines() == [f"skipped: step {n + 1}", f"skipped: step {n + 2}",
                                    f"skipped: step {n + 3}", f"refused: {reason}"]
    sent_after = fake.paths()[len(fake.paths()) - 2:]
    assert sent_after == [("GET", f"/v1/{PRACTICE}/patients/{P1}"),
                          ("GET", f"/v1/{PRACTICE}/appointments/A-7")]
    assert [o["operation"] for o in res.obs][-2:] == ["read_patient", "read_appointment"]
    assert not any("S-900" in r.url.path for r in fake.seen)
    ledger = ProvenanceLedger(c.ledger_path)
    assert ledger.find("op-9") is None
    if reason == "RESULT_UNKNOWN":
        assert ledger.outcome("op-1") == "RESULT_UNKNOWN"
    elif reason == "CANCEL_UNKNOWN":
        assert ledger.cancel_state("op-1") == "CANCEL_UNKNOWN"
    else:
        assert ledger.outcome("op-1") is None
    assert res.lines[-1]["observations"] == len(res.obs)


def _padded_steps(size: int) -> bytes:
    base = b'{"v": 1, "steps": []}'
    return base[:-1] + b" " * (size - len(base)) + b"}"


def test_a2_red_3_steps_byte_limit_exact_and_one_over(tmp_path: Path) -> None:
    ok, over = tmp_path / "ok", tmp_path / "over"
    ok.mkdir()
    over.mkdir()
    data = _padded_steps(65_536)
    assert len(data) == 65_536
    res = go(cfg(ok), data)
    assert res.code == 0, res.err
    fake = Fake()
    c = cfg(over)
    res2 = go(c, _padded_steps(65_537), fake)
    assert res2.code == 2 and res2.err.strip() == "refused: STEPS"
    assert res2.out == "" and not c.record_path.exists() and fake.seen == []
    assert not c.ledger_path.exists()


def test_a2_red_3_step_count_exact_and_one_over(tmp_path: Path) -> None:
    fake = Fake()
    read: dict[str, object] = {"op": "read_patient", "patient_id": P1}
    res = go(cfg(tmp_path), steps(*[read] * 100), fake)
    assert res.code == 0, res.err
    assert len(fake.seen) == 100 and len(res.obs) == 100


def _no_network(monkeypatch: pytest.MonkeyPatch, module: str, fake: Fake | None = None) -> None:
    """The CLI builds its own httpx.Client; give it a MockTransport (never the network)."""
    real = httpx.Client
    handler = fake if fake is not None else Fake()

    def client(*args: object, **kwargs: Any) -> httpx.Client:
        kwargs.pop("transport", None)
        return real(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(f"{module}.httpx.Client", client)


def _cli_run_args(d: Path, steps_file: Path) -> list[str]:
    return ["run", "--practice-id", PRACTICE, "--preview-practice-id", PRACTICE,
            "--patient", P1, "--ledger", str(d / "ledger.jsonl"),
            "--runner-record", str(d / "runner.jsonl"), "--record", str(d / "record.jsonl"),
            "--steps", str(steps_file)]


def test_a2_red_3_cli_steps_file_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake()
    _no_network(monkeypatch, "haloflow.m05.vbc_evidence_run", fake)
    over = tmp_path / "over"
    over.mkdir()
    (over / "steps.json").write_bytes(_padded_steps(65_537))
    assert vbc_evidence_run.main(_cli_run_args(over, over / "steps.json")) == 2
    out = capsys.readouterr()
    assert out.out == "" and out.err.strip() == "refused: STEPS"
    assert not (over / "record.jsonl").exists() and fake.seen == []
    ok = tmp_path / "ok"
    ok.mkdir()
    (ok / "steps.json").write_bytes(_padded_steps(65_536))
    assert vbc_evidence_run.main(_cli_run_args(ok, ok / "steps.json")) == 0
    out = capsys.readouterr()
    record = (ok / "record.jsonl").read_bytes()
    lines = out.out.splitlines()
    assert len(lines) == 2 and lines[1] == f"RECORD_SHA256 {sha(record)}"
    header = json.loads(record.splitlines()[0])
    assert lines[0] == f"RUN_ID {header['run_id']}"
    assert fake.seen == []


def test_cli_producer_run_and_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake()
    _no_network(monkeypatch, "haloflow.m05.vbc_evidence_run", fake)
    (tmp_path / "steps.json").write_bytes(steps({"op": "read_patient", "patient_id": P1}))
    assert vbc_evidence_run.main(_cli_run_args(tmp_path, tmp_path / "steps.json")) == 0
    lines = capsys.readouterr().out.splitlines()
    run_id, digest = lines[0].split(" ")[1], lines[1].split(" ")[1]
    record = (tmp_path / "record.jsonl").read_bytes()
    assert digest == sha(record) and len(fake.seen) == 1
    (tmp_path / "claims.json").write_text(json.dumps(not_probed()))
    args = ["build", "--record", str(tmp_path / "record.jsonl"), "--claims",
            str(tmp_path / "claims.json"), "--evidence", str(tmp_path / "evidence.json"),
            "--run-id", run_id, "--record-sha256", digest, "--practice-id", PRACTICE]
    assert vbc_evidence_run.main(args) == 0
    evidence = (tmp_path / "evidence.json").read_bytes()
    assert capsys.readouterr().out.splitlines() == [f"EVIDENCE_SHA256 {sha(evidence)}"]
    assert vbc_evidence_run.main(args) == 2  # no clobber through the CLI either
    assert capsys.readouterr().err.strip() == "refused: EXISTS"
    with pytest.raises(SystemExit) as exit_info:
        vbc_evidence_run.main(["build", "--record", str(tmp_path / "record.jsonl")])
    assert exit_info.value.code == 2


def _probe_cli_base(d: Path) -> list[str]:
    return ["--practice-id", PRACTICE, "--preview-practice-id", PRACTICE, "--patient", P1,
            "--ledger", str(d / "ledger.jsonl"), "--record", str(d / "record.jsonl")]


def test_cli_probe_read_open_slots_and_list_patient_appointments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake()
    fake.pages = lambda r: {"appointments": [row("A-1")], "next": None}
    _no_network(monkeypatch, "haloflow.m05.vbc_probe", fake)
    rc = vbc_probe.main([*_probe_cli_base(tmp_path), "read-open-slots", "D1", "2026-12-21",
                         "2026-12-22", "--appointment-type-id", "AT2"])
    assert rc == 0 and capsys.readouterr().out.strip() == "1 open slots recorded"
    rc = vbc_probe.main([*_probe_cli_base(tmp_path), "list-patient-appointments", P1,
                         "2026-12-21", "2026-12-22"])
    assert rc == 0 and capsys.readouterr().out.strip() == "1 patient appointments recorded"
    assert [(r.url.path, r.url.params.get("appointmenttypeid"), r.url.params.get("showcancelled"))
            for r in fake.seen] == [(f"/v1/{PRACTICE}/appointments/open", "AT2", None),
                                    (f"/v1/{PRACTICE}/patients/{P1}/appointments", None, "true")]
    with pytest.raises(SystemExit) as exit_info:
        vbc_probe.main([*_probe_cli_base(tmp_path), "read-open-slots", "D1", "2026-12-21",
                        "2026-12-22"])
    assert exit_info.value.code == 2
    assert len(fake.seen) == 2
