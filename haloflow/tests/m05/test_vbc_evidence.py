"""P1b Unit A (CP-A): the `CapabilityEvidence` gate, rows A-00..A-26.

Governing: `claude_p1b-plan-v1r4-2026-12-29.md` section 3 (3.6 lists the rows; 3.4 is the input
table); design v1r3 C4; efficiency disposition C2; Codex REVISE 15a49de5 (F1/F2), f83adefc
(R1-R3), 9948424e (V2-R1..R3) and 31a1b0ae (V3-R1).

The specification is written here as literals, never derived from the module under test: the
required booking attributes, every numeric limit and the protocol identity (Preview host,
evidence and record schema tags, producer tag). A-00 then pins the exported constants to them.

Fixtures only: no network, no database, no credentials. Every record and evidence file is built
here from synthetic values with correct digests, so each negative reaches its own check. Patient
values are synthetic per-run pseudonyms (`ptok:` + 32 hex), never patient ids.
"""

from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys
from collections.abc import Callable
from typing import Any

import pytest

from haloflow.m05.vb_booking import NormalisedKind, normalise_book
from haloflow.m05.vb_contract import BookRaw, BookRawKind, Capabilities
from haloflow.m05.vbc_evidence import (
    ATTRS as GATE_ATTRS,
)
from haloflow.m05.vbc_evidence import (
    MAX_EVIDENCE_BYTES as GATE_MAX_EVIDENCE_BYTES,
)
from haloflow.m05.vbc_evidence import (
    MAX_MAPPINGS as GATE_MAX_MAPPINGS,
)
from haloflow.m05.vbc_evidence import (
    MAX_RECORD_BYTES as GATE_MAX_RECORD_BYTES,
)
from haloflow.m05.vbc_evidence import (
    MAX_RECORD_LINES as GATE_MAX_RECORD_LINES,
)
from haloflow.m05.vbc_evidence import (
    PREVIEW_HOST as GATE_PREVIEW_HOST,
)
from haloflow.m05.vbc_evidence import (
    PRODUCER as GATE_PRODUCER,
)
from haloflow.m05.vbc_evidence import (
    RECORD_SCHEMA as GATE_RECORD_SCHEMA,
)
from haloflow.m05.vbc_evidence import (
    SCHEMA as GATE_SCHEMA,
)
from haloflow.m05.vbc_evidence import (
    CapabilityEvidence,
    ErrorMapping,
    EvidenceRefused,
    TrustedRun,
    classify_book_error,
    load_evidence,
)

PRACTICE = "195900"
RUN = "0123456789abcdef0123456789abcdef"
OTHER_RUN = "fedcba9876543210fedcba9876543210"
SLOT = "1001"
OTHER_APPT = "2002"
P = "ptok:" + "a" * 32
P2 = "ptok:" + "b" * 32
PARAM = "bookingnote"
FIELD = "appointmentnote"
CORR = "HF-7f3a"
OCC_TEXT = "The appointment ID is already booked."
VAL_TEXT = "Invalid appointmenttypeid."
EXPORT_PAGE = "p10-error-reference"
EXPORT_SHA = hashlib.sha256(b"synthetic exported page").hexdigest()
EXPORT_INDEX = {EXPORT_PAGE: EXPORT_SHA}

# ---- the specification (plan 3.0 I1, 3.4): literals, independent of the module -----------------
#: Every booking attribute a proving read-back must preserve.
SPEC_ATTRS = ("patientid", "departmentid", "providerid", "appointmenttypeid", "date", "starttime")
SPEC_EVIDENCE_BYTES = 1_048_576
SPEC_RECORD_BYTES = 8_388_608
SPEC_RECORD_LINES = 10_000
SPEC_MAPPINGS = 64
#: Protocol identity (plan 3.2-3.4): the only target host and the three format tags.
SPEC_HOST = "api.preview.platform.athenahealth.com"
SPEC_SCHEMA = "haloflow.vbc.capability_evidence/3"
SPEC_RECORD_SCHEMA = "haloflow.vbc.observations/1"
SPEC_PRODUCER = "haloflow.m05.vbc_evidence_run/1"
DEFERRED = ("can_send_correlation", "can_read_correlation")

ALL_FALSE = Capabilities(slot_ref_becomes_appointment_ref=False, can_send_correlation=False,
                         can_read_correlation=False, conflict_signal="generic",
                         supports_hold=False)
ENABLEABLE = ("slot_ref_becomes_appointment_ref", "conflict_signal")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def dumps(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True).encode("utf-8")


# ---- record fixtures -------------------------------------------------------------------------

def booked(**over: Any) -> dict[str, Any]:
    """The booking binding: id, active status and every ATTRS value (plan 3.0 I1)."""
    row: dict[str, Any] = {"appointmentid": SLOT, "appointmentstatus": "f", "patientid": P,
                           "departmentid": "21", "providerid": "71", "appointmenttypeid": "82",
                           "date": "01/05/2027", "starttime": "09:00"}
    row.update(over)
    return row


def obs(operation: str, *, status: int | None = 200, body: Any = None, slot: str | None = None,
        appt: str | None = None, patient: str | None = None,
        form: dict[str, Any] | None = None, outcome: str = "RESPONSE",
        **over: Any) -> dict[str, Any]:
    o: dict[str, Any] = {"kind": "observation", "v": 1, "run_id": RUN, "seq": 0,
                         "operation": operation, "host": SPEC_HOST, "practice_id": PRACTICE,
                         "request": {"slot_id": slot, "appointment_id": appt,
                                     "patient": patient, "form": form},
                         "outcome": outcome, "status": status, "body": body}
    o.update(over)
    return o


def book_form(**over: Any) -> dict[str, str]:
    f = {"patientid": P, "departmentid": "21", "reasonid": "5", PARAM: CORR}
    f.update(over)
    return f


def standard_observations() -> list[dict[str, Any]]:
    """seq 2..9: every proof the four predicates need, in a valid order."""
    return [
        # 2: book slot S for P, correlation sent; reply id == S with the full binding
        obs("book", slot=SLOT, patient=P, form=book_form(), body=[booked()]),
        # 3: read-back of S preserves the binding and shows the correlation
        obs("read_appointment", appt=SLOT, body=[booked(**{FIELD: CORR})]),
        # 4: P's appointment list shows S once, preserved, with the correlation
        obs("list_patient_appointments", patient=P,
            body={"appointments": [booked(**{FIELD: CORR}), booked(appointmentid=OTHER_APPT)],
                  "totalcount": 2}),
        # 5: a second booking of S (another patient) -> 400 OCCUPIED body
        obs("book", slot=SLOT, patient=P2, form=book_form(patientid=P2), status=400,
            body={"error": OCC_TEXT}),
        # 6: read-back after the conflict: the first booking survives unchanged
        obs("read_appointment", appt=SLOT, body=[booked()]),
        # 7: a validation failure
        obs("book", slot="1002", patient=P, form=book_form(), status=400,
            body={"error": VAL_TEXT}),
        # 8: an unrelated GET
        obs("read_open_slots", body={"appointments": [], "totalcount": 0}),
        # 9: a transport error
        obs("read_appointment", appt=SLOT, status=None, outcome="TRANSPORT_ERROR"),
    ]


def build_record(observations: list[dict[str, Any]] | None = None, *, mode: str = "provider",
                 start_over: dict[str, Any] | None = None,
                 end_over: dict[str, Any] | None = None, renumber: bool = True) -> list[bytes]:
    os_ = copy.deepcopy(observations if observations is not None else standard_observations())
    if renumber:
        for i, o in enumerate(os_, start=2):
            o["seq"] = i
    start = {"kind": "run_start", "v": 1, "schema": SPEC_RECORD_SCHEMA, "run_id": RUN,
             "mode": mode, "host": SPEC_HOST, "practice_id": PRACTICE, "producer": SPEC_PRODUCER}
    start.update(start_over or {})
    end = {"kind": "run_end", "v": 1, "run_id": RUN, "observations": len(os_)}
    end.update(end_over or {})
    return [dumps(start), *(dumps(o) for o in os_), dumps(end)]


def join(lines: list[bytes]) -> bytes:
    return b"".join(ln + b"\n" for ln in lines)


def ref(lines: list[bytes], role: str, seq: int) -> dict[str, Any]:
    return {"role": role, "seq": seq, "line_sha256": sha(lines[seq - 1])}


PROOFS: dict[str, list[tuple[str, int]]] = {
    "slot_ref_becomes_appointment_ref": [("book", 2), ("readback", 3)],
    "conflict_signal": [("first_book", 2), ("second_book", 5), ("readback", 6)],
}


def claim(lines: list[bytes], name: str, result: str = "CONFIRMED",
          roles: list[tuple[str, int]] | None = None) -> dict[str, Any]:
    use = roles if roles is not None else (PROOFS[name] if result != "NOT_PROBED" else [])
    return {"capability": name, "result": result,
            "observations": [ref(lines, r, s) for r, s in use], "limits": "synthetic fixture"}


def occupied_probe(lines: list[bytes]) -> dict[str, Any]:
    return {"kind": "OCCUPIED", "status": 400, "field": "error", "equals": OCC_TEXT,
            "provenance": {"source": "probe", "seq": 5, "line_sha256": sha(lines[4])}}


def export_mapping(kind: str, text: str, *, field: str = "error", page: str = EXPORT_PAGE,
                   page_sha: str = EXPORT_SHA, status: int = 400) -> dict[str, Any]:
    return {"kind": kind, "status": status, "field": field, "equals": text,
            "provenance": {"source": "export", "page": page, "page_sha256": page_sha}}


def evidence(lines: list[bytes], claims: list[dict[str, Any]] | None = None,
             mappings: list[dict[str, Any]] | None = None, **over: Any) -> dict[str, Any]:
    d: dict[str, Any] = {"schema": SPEC_SCHEMA, "run_id": RUN, "record_sha256": sha(join(lines)),
                         "host": SPEC_HOST, "practice_id": PRACTICE,
                         "capabilities": claims or [], "error_mappings": mappings or []}
    d.update(over)
    return d


def load(doc: dict[str, Any] | bytes | None, lines: list[bytes] | None = None, *,
         record: bytes | None = None, trusted: TrustedRun | None = None,
         practice: str = PRACTICE,
         export_index: dict[str, str] | None = None) -> CapabilityEvidence:
    ls = lines if lines is not None else build_record()
    rec = record if record is not None else join(ls)
    data = dumps(doc) if isinstance(doc, dict) else doc
    t = trusted or TrustedRun(run_id=RUN, record_sha256=sha(rec),
                              evidence_sha256=sha(data if data is not None else b""))
    return load_evidence(data, rec, trusted=t, practice_id=practice,
                         export_index=export_index if export_index is not None else EXPORT_INDEX)


def refused(code: str, fn: Callable[[], object]) -> None:
    with pytest.raises(EvidenceRefused) as exc:
        fn()
    assert exc.value.code == code


def full_claims(lines: list[bytes]) -> list[dict[str, Any]]:
    return [claim(lines, n) for n in ENABLEABLE]


def test_a00_exported_constants_match_the_specification() -> None:
    assert GATE_ATTRS == SPEC_ATTRS
    assert (GATE_MAX_EVIDENCE_BYTES, GATE_MAX_RECORD_BYTES, GATE_MAX_RECORD_LINES,
            GATE_MAX_MAPPINGS) == (SPEC_EVIDENCE_BYTES, SPEC_RECORD_BYTES, SPEC_RECORD_LINES,
                                   SPEC_MAPPINGS)
    assert (GATE_PREVIEW_HOST, GATE_SCHEMA, GATE_RECORD_SCHEMA, GATE_PRODUCER) == (
        SPEC_HOST, SPEC_SCHEMA, SPEC_RECORD_SCHEMA, SPEC_PRODUCER)


def test_control_valid_empty_evidence_loads_all_false() -> None:
    ls = build_record()
    ev = load(evidence(ls), ls)
    assert ev.run_id == RUN
    assert ev.mode == "provider"
    assert ev.capabilities() == ALL_FALSE


# ---- A-01..A-03 ------------------------------------------------------------------------------

def test_a01_absent_refused() -> None:
    refused("ABSENT", lambda: load(None))


def test_a02_evidence_digest_checked_before_parse() -> None:
    ls = build_record()
    t = TrustedRun(run_id=RUN, record_sha256=sha(join(ls)), evidence_sha256=sha(b"other"))
    refused("FILE_DIGEST", lambda: load(b"not json", ls, trusted=t))
    refused("FILE_DIGEST", lambda: load(evidence(ls), ls, trusted=t))


def test_a03_record_digest_mismatch_refused() -> None:
    ls = build_record()
    data = dumps(evidence(ls))
    t = TrustedRun(run_id=RUN, record_sha256=sha(join(ls) + b"x"), evidence_sha256=sha(data))
    refused("RECORD_DIGEST", lambda: load(data, ls, trusted=t))


# ---- A-04: evidence input table ---------------------------------------------------------------

def _ls() -> list[bytes]:
    return build_record()


def _ev(**over: Any) -> bytes:
    return dumps(evidence(_ls(), **over))


def _claim_with(**over: Any) -> bytes:
    c = claim(_ls(), "slot_ref_becomes_appointment_ref", "NOT_CONFIRMED", [("book", 2)])
    c.update(over)
    return dumps(evidence(_ls(), [c]))


def _ref_with(**over: Any) -> bytes:
    c = claim(_ls(), "slot_ref_becomes_appointment_ref", "NOT_CONFIRMED", [("book", 2)])
    c["observations"][0].update(over)
    return dumps(evidence(_ls(), [c]))


def _map_with(**over: Any) -> bytes:
    m = export_mapping("OCCUPIED", OCC_TEXT)
    m.update(over)
    return dumps(evidence(_ls(), mappings=[m]))


def _prov_with(prov: Any) -> bytes:
    m = export_mapping("OCCUPIED", OCC_TEXT)
    m["provenance"] = prov
    return dumps(evidence(_ls(), mappings=[m]))


WRONG = [None, True, 1, 1.5, [], {}]
EVIDENCE_TABLE: list[tuple[str, Callable[[], bytes]]] = [
    ("non-utf8", lambda: b"\xff\xfe{}"),
    ("not json", lambda: b"{"),
    ("array", lambda: b"[]"),
    # Every evidence value is typed, so a non-finite constant in an existing value is also a type
    # error; the strict-constant parse is defence in depth here (record bodies are where it binds).
    *[(f"{c} in an existing value", (lambda c=c: _claim_with().replace(
        b'"limits": "synthetic fixture"', b'"limits": ' + c.encode())))
      for c in ("NaN", "Infinity", "-Infinity")],
    ("dup top key", lambda: _ev()[:-1] + b', "schema": "x"}'),
    ("dup nested key", lambda: _claim_with().replace(b'"result": "NOT_CONFIRMED"',
                                                     b'"result": "x", "result": "NOT_CONFIRMED"')),
    ("deep nesting", lambda: _ev()[:-1] + b', "z": ' + b"[" * 100000 + b"]" * 100000 + b"}"),
    ("missing key", lambda: dumps({k: v for k, v in evidence(_ls()).items() if k != "host"})),
    ("extra key", lambda: _ev(extra=1)),
    *[(f"schema {w!r}", (lambda w=w: _ev(schema=w))) for w in WRONG],
    *[(f"host {w!r}", (lambda w=w: _ev(host=w))) for w in WRONG],
    *[(f"practice {w!r}", (lambda w=w: _ev(practice_id=w))) for w in WRONG],
    *[(f"run_id {w!r}", (lambda w=w: _ev(run_id=w))) for w in WRONG],
    ("run_id upper hex", lambda: _ev(run_id=RUN.upper())),
    ("run_id 31 hex", lambda: _ev(run_id=RUN[:-1])),
    *[(f"record_sha256 {w!r}", (lambda w=w: _ev(record_sha256=w))) for w in WRONG],
    ("record_sha256 short", lambda: _ev(record_sha256="ab")),
    # removed from the schema (plan 3.0 I5): a claim cannot name a correlation field at all
    *[(f"{k} present", (lambda k=k: _ev(**{k: "patientid"})))
      for k in ("correlation_param", "correlation_field")],
    *[(f"capabilities {w!r}", (lambda w=w: _ev(capabilities=w))) for w in [None, 1, {}, "x"]],
    *[(f"error_mappings {w!r}", (lambda w=w: _ev(error_mappings=w))) for w in [None, 1, {}, "x"]],
    ("claim not object", lambda: _ev(capabilities=[[]])),
    ("claim extra key", lambda: _claim_with(extra=1)),
    *[(f"claim capability {w!r}", (lambda w=w: _claim_with(capability=w))) for w in WRONG],
    *[(f"claim result {w!r}", (lambda w=w: _claim_with(result=w))) for w in WRONG],
    *[(f"claim limits {w!r}", (lambda w=w: _claim_with(limits=w))) for w in WRONG],
    *[(f"claim observations {w!r}", (lambda w=w: _claim_with(observations=w)))
      for w in [None, 1, {}, "x"]],
    ("reference not object", lambda: _claim_with(observations=[[]])),
    *[(f"reference role {w!r}", (lambda w=w: _ref_with(role=w))) for w in WRONG],
    *[(f"reference seq {w!r}", (lambda w=w: _ref_with(seq=w))) for w in [None, True, "2", 2.0]],
    *[(f"reference digest {w!r}", (lambda w=w: _ref_with(line_sha256=w)))
      for w in [None, 1, "XYZ", "A" * 64]],
    ("mapping not object", lambda: _ev(error_mappings=["x"])),
    ("mapping missing key", lambda: dumps(evidence(_ls(), mappings=[
        {k: v for k, v in export_mapping("OCCUPIED", OCC_TEXT).items() if k != "field"}]))),
    *[(f"mapping kind {w!r}", (lambda w=w: _map_with(kind=w))) for w in WRONG],
    *[(f"mapping status {w!r}", (lambda w=w: _map_with(status=w)))
      for w in [None, True, "400", 400.0]],
    *[(f"mapping field {w!r}", (lambda w=w: _map_with(field=w))) for w in WRONG],
    *[(f"mapping equals {w!r}", (lambda w=w: _map_with(equals=w))) for w in WRONG],
    *[(f"provenance {w!r}", (lambda w=w: _prov_with(w))) for w in [None, 1, [], "export"]],
    ("provenance unhashable source", lambda: _prov_with({"source": []})),
    ("provenance unknown source", lambda: _prov_with({"source": "memo"})),
    ("export provenance extra key", lambda: _prov_with(
        {"source": "export", "page": EXPORT_PAGE, "page_sha256": EXPORT_SHA, "x": 1})),
    ("export page not str", lambda: _prov_with(
        {"source": "export", "page": 1, "page_sha256": EXPORT_SHA})),
    ("export digest format", lambda: _prov_with(
        {"source": "export", "page": EXPORT_PAGE, "page_sha256": "ab"})),
    ("probe seq bool", lambda: _prov_with(
        {"source": "probe", "seq": True, "line_sha256": "0" * 64})),
    ("probe digest format", lambda: _prov_with({"source": "probe", "seq": 5, "line_sha256": 5})),
]


@pytest.mark.parametrize("name,make", EVIDENCE_TABLE, ids=[n for n, _ in EVIDENCE_TABLE])
def test_a04_evidence_input_table_malformed(name: str, make: Callable[[], bytes]) -> None:
    refused("MALFORMED", lambda: load(make()))


# ---- A-05..A-07 ------------------------------------------------------------------------------

def test_a05_schema_refused() -> None:
    ls = build_record()
    refused("SCHEMA", lambda: load(evidence(ls, schema="haloflow.vbc.capability_evidence/2"),
                                   ls))


def test_a06_run_id_or_record_digest_differs_from_trusted() -> None:
    ls = build_record()
    refused("RUN_ID", lambda: load(evidence(ls, run_id=OTHER_RUN), ls))
    refused("RUN_ID", lambda: load(evidence(ls, record_sha256="0" * 64), ls))


def test_a07_host_and_practice_refused() -> None:
    ls = build_record()
    refused("HOST", lambda: load(evidence(ls, host="api.platform.athenahealth.com"), ls))
    refused("PRACTICE", lambda: load(evidence(ls), ls, practice="1"))


OTHER_HOST = "api.other.example"
PROTOCOL_CASES: list[tuple[str, str, dict[str, Any], dict[str, Any], dict[str, Any]]] = [
    # label, code, evidence override, record header override, observation override
    ("evidence host not Preview", "HOST", {"host": OTHER_HOST}, {}, {}),
    ("evidence schema other version", "SCHEMA",
     {"schema": "haloflow.vbc.capability_evidence/999"}, {}, {}),
    ("record schema other version", "RECORD", {}, {"schema": "haloflow.vbc.observations/999"}, {}),
    ("record producer other", "RECORD", {}, {"producer": "different.producer/999"}, {}),
    ("record header host not Preview", "TARGET", {}, {"host": OTHER_HOST}, {}),
    ("proving observation host not Preview", "TARGET", {}, {}, {"host": OTHER_HOST}),
]


@pytest.mark.parametrize("label,code,ev_over,start_over,obs_over", PROTOCOL_CASES,
                         ids=[c[0] for c in PROTOCOL_CASES])
def test_a07_protocol_identity_refused_with_otherwise_valid_proof(
        label: str, code: str, ev_over: dict[str, Any], start_over: dict[str, Any],
        obs_over: dict[str, Any]) -> None:
    # Codex V3-R1 shape: a correctly digested CAP-1 proof that is valid except for one protocol
    # value. The expected values are the SPEC_* literals, so a gate whose own constant drifted
    # (host, either schema tag, producer) is detected here, not only by A-00.
    os_ = standard_observations()
    for i in (0, 1):
        os_[i].update(obs_over)
    ls = build_record(os_, start_over=start_over)
    doc = evidence(ls, [claim(ls, "slot_ref_becomes_appointment_ref")], **ev_over)
    refused(code, lambda: load(doc, ls))


def test_a07_protocol_identity_control_loads_with_spec_values() -> None:
    ls = build_record()
    ev = load(evidence(ls, [claim(ls, "slot_ref_becomes_appointment_ref")]), ls)
    assert ev.capabilities().slot_ref_becomes_appointment_ref is True


# ---- A-08: record input table ----------------------------------------------------------------

def _rec(mutate: Callable[[list[bytes]], list[bytes]]) -> bytes:
    return join(mutate(build_record()))


def _one(**over: Any) -> bytes:
    o = obs("read_open_slots", body={})
    o.update(over)
    return join(build_record([o]))


def _one_req(**over: Any) -> bytes:
    o = obs("read_open_slots", body={})
    o["request"].update(over)
    return join(build_record([o]))


RECORD_TABLE: list[tuple[str, Callable[[], bytes]]] = [
    ("no final newline", lambda: join(build_record())[:-1]),
    ("carriage return", lambda: join(build_record()).replace(b"\n", b"\r\n", 1)),
    ("empty line", lambda: _rec(lambda ls: [ls[0], b"", *ls[1:]])),
    ("header only", lambda: _rec(lambda ls: ls[:1])),
    ("line not object", lambda: _rec(lambda ls: [ls[0], b"[1]", *ls[1:]])),
    ("line not json", lambda: _rec(lambda ls: [ls[0], b"{", *ls[1:]])),
    ("line not utf8", lambda: _rec(lambda ls: [ls[0], b'{"\xff": 1}', *ls[1:]])),
    ("dup key in line", lambda: _rec(lambda ls: [ls[0], ls[1][:-1] + b', "seq": 2}', *ls[2:]])),
    # non-finite constants inside an existing body value: schema otherwise valid, digests fresh
    *[(f"{c} in body value", (lambda v=v: _one(body={"appointments": [], "totalcount": v})))
      for c, v in (("NaN", float("nan")), ("Infinity", float("inf")),
                   ("-Infinity", float("-inf")))],
    ("header wrong producer", lambda: join(build_record(start_over={"producer": "x/1"}))),
    ("header wrong schema", lambda: join(build_record(start_over={"schema": "x/1"}))),
    ("header run differs", lambda: join(build_record(start_over={"run_id": OTHER_RUN}))),
    ("header bad mode", lambda: join(build_record(start_over={"mode": "live"}))),
    ("header mode list", lambda: join(build_record(start_over={"mode": []}))),
    ("header v bool", lambda: join(build_record(start_over={"v": True}))),
    ("header host int", lambda: join(build_record(start_over={"host": 1}))),
    ("header extra key", lambda: join(build_record(start_over={"x": 1}))),
    ("footer count", lambda: join(build_record(end_over={"observations": 99}))),
    ("footer count bool", lambda: join(build_record([], end_over={"observations": False}))),
    ("footer run differs", lambda: join(build_record(end_over={"run_id": OTHER_RUN}))),
    ("footer missing", lambda: _rec(lambda ls: ls[:-1])),
    ("seq not line", lambda: join(build_record(
        [{**o, "seq": 7} for o in standard_observations()], renumber=False))),
    ("seq bool", lambda: join(build_record([obs("read_open_slots", seq=True)], renumber=False))),
    ("observation extra key", lambda: _one(x=1)),
    ("observation field missing", lambda: join(build_record(
        [{k: v for k, v in standard_observations()[0].items() if k != "outcome"}]))),
    ("observation v 2", lambda: _one(v=2)),
    ("operation unknown", lambda: join(build_record([obs("delete_everything")]))),
    ("operation list", lambda: _one(operation=[])),
    ("operation dict", lambda: _one(operation={})),
    ("outcome list", lambda: _one(outcome=["RESPONSE"])),
    ("outcome unknown", lambda: _one(outcome="DONE")),
    ("host list", lambda: _one(host=[])),
    ("run_id int", lambda: _one(run_id=1)),
    ("response without status", lambda: _one(status=None)),
    ("status bool", lambda: _one(status=True)),
    ("status float", lambda: _one(status=200.0)),
    ("status on transport error", lambda: _one(outcome="TRANSPORT_ERROR", status=500)),
    ("request not object", lambda: _one(request=[])),
    ("request extra key", lambda: _one_req(x=None)),
    ("slot id int", lambda: _one_req(slot_id=1001)),
    ("appointment id list", lambda: _one_req(appointment_id=[])),
    ("patient masked placeholder", lambda: _one_req(patient="[MASKED]")),
    ("patient raw id", lambda: _one_req(patient="60179")),
    ("patient short pseudonym", lambda: _one_req(patient="ptok:abc")),
    ("form list", lambda: _one_req(form=[])),
    ("form non-str value", lambda: _one_req(form={"patientid": 1})),
]


@pytest.mark.parametrize("name,make", RECORD_TABLE, ids=[n for n, _ in RECORD_TABLE])
def test_a08_record_input_table(name: str, make: Callable[[], bytes]) -> None:
    rec = make()
    doc = evidence(build_record(), record_sha256=sha(rec))
    refused("RECORD", lambda: load(doc, record=rec))


# ---- A-09: bounds at exact maximum and one over ----------------------------------------------

def _evidence_of_size(size: int) -> bytes:
    ls = build_record()
    c = claim(ls, "can_send_correlation", "NOT_PROBED")
    c["limits"] = ""
    base = len(dumps(evidence(ls, [c])))
    c["limits"] = "x" * (size - base)
    data = dumps(evidence(ls, [c]))
    assert len(data) == size
    return data


def test_a09_evidence_size_bound() -> None:
    ls = build_record()
    assert load(_evidence_of_size(SPEC_EVIDENCE_BYTES), ls).capabilities() == ALL_FALSE
    refused("MALFORMED", lambda: load(_evidence_of_size(SPEC_EVIDENCE_BYTES + 1), ls))


def _record_of_size(size: int) -> bytes:
    base = len(join(build_record([obs("read_open_slots", body={"pad": ""})])))
    rec = join(build_record([obs("read_open_slots", body={"pad": "x" * (size - base)})]))
    assert len(rec) == size
    return rec


def test_a09_record_size_bound() -> None:
    at = _record_of_size(SPEC_RECORD_BYTES)
    ev = load(evidence(build_record(), record_sha256=sha(at)), record=at)
    assert ev.capabilities() == ALL_FALSE
    over = _record_of_size(SPEC_RECORD_BYTES + 1)
    refused("RECORD", lambda: load(evidence(build_record(), record_sha256=sha(over)),
                                   record=over))


def _record_of_lines(n: int) -> bytes:
    rec = join(build_record([obs("read_open_slots", body={}) for _ in range(n - 2)]))
    assert rec.count(b"\n") == n
    return rec


def test_a09_record_line_bound() -> None:
    at = _record_of_lines(SPEC_RECORD_LINES)
    assert load(evidence(build_record(), record_sha256=sha(at)), record=at).mode == "provider"
    over = _record_of_lines(SPEC_RECORD_LINES + 1)
    refused("RECORD", lambda: load(evidence(build_record(), record_sha256=sha(over)),
                                   record=over))


def _mappings(n: int) -> list[dict[str, Any]]:
    return [export_mapping("VALIDATION", f"Invalid field {i}.") for i in range(n)]


def test_a09_mapping_count_bound() -> None:
    ls = build_record()
    ev = load(evidence(ls, mappings=_mappings(SPEC_MAPPINGS)), ls)
    assert len(ev.mappings) == SPEC_MAPPINGS
    refused("MALFORMED", lambda: load(evidence(ls, mappings=_mappings(SPEC_MAPPINGS + 1)), ls))


# ---- A-10..A-13: claim integrity and roles ----------------------------------------------------

def test_a10_unknown_duplicate_bad_result() -> None:
    ls = build_record()
    refused("UNKNOWN_CAPABILITY", lambda: load(evidence(ls, [
        {**claim(ls, "slot_ref_becomes_appointment_ref"), "capability": "supports_hold"}]), ls))
    refused("DUPLICATE_CAPABILITY", lambda: load(evidence(ls, [
        claim(ls, "slot_ref_becomes_appointment_ref"),
        claim(ls, "slot_ref_becomes_appointment_ref", "NOT_PROBED")]), ls))
    refused("DUPLICATE_CAPABILITY", lambda: load(evidence(ls, [
        claim(ls, "can_send_correlation", "NOT_PROBED"),
        claim(ls, "can_send_correlation", "NOT_PROBED")]), ls))
    refused("BAD_RESULT", lambda: load(evidence(ls, [
        claim(ls, "slot_ref_becomes_appointment_ref", "YES")]), ls))


@pytest.mark.parametrize("seq", [0, 1, 10, -1])
def test_a11_reference_out_of_range(seq: int) -> None:
    ls = build_record()
    c = claim(ls, "slot_ref_becomes_appointment_ref")
    c["observations"][0] = {"role": "book", "seq": seq, "line_sha256": sha(ls[1])}
    refused("LINE_RANGE", lambda: load(evidence(ls, [c]), ls))


def test_a11_reference_digest_of_another_line() -> None:
    ls = build_record()
    c = claim(ls, "slot_ref_becomes_appointment_ref")
    c["observations"][0]["line_sha256"] = sha(ls[2])
    refused("LINE_DIGEST", lambda: load(evidence(ls, [c]), ls))


@pytest.mark.parametrize("over", [{"run_id": OTHER_RUN}, {"host": "example.org"},
                                  {"practice_id": "1"}])
def test_a12_target_refused(over: dict[str, Any]) -> None:
    os_ = standard_observations()
    os_[0].update(over)
    ls = build_record(os_)
    refused("TARGET", lambda: load(evidence(ls, [claim(ls, "slot_ref_becomes_appointment_ref")]),
                                   ls))


def test_a12_header_target_refused() -> None:
    ls = build_record(start_over={"practice_id": "1"})
    refused("TARGET", lambda: load(evidence(ls), ls))


ROLE_CASES: list[tuple[str, str, list[tuple[str, int]]]] = [
    ("confirmed missing", "CONFIRMED", [("book", 2)]),
    ("confirmed duplicate", "CONFIRMED", [("book", 2), ("readback", 3), ("book", 2)]),
    ("confirmed extra", "CONFIRMED", [("book", 2), ("readback", 3), ("list", 4)]),
    ("confirmed wrong name", "CONFIRMED", [("first_book", 2), ("readback", 3)]),
    ("not confirmed superset", "NOT_CONFIRMED", [("book", 2), ("readback", 3), ("list", 4)]),
    ("not confirmed duplicate", "NOT_CONFIRMED", [("book", 2), ("book", 2)]),
    ("not probed with reference", "NOT_PROBED", [("book", 2)]),
]


@pytest.mark.parametrize("name,result,roles", ROLE_CASES, ids=[c[0] for c in ROLE_CASES])
def test_a13_roles_refused(name: str, result: str, roles: list[tuple[str, int]]) -> None:
    ls = build_record()
    refused("ROLES", lambda: load(evidence(ls, [
        claim(ls, "slot_ref_becomes_appointment_ref", result, roles)]), ls))


def test_a13_not_confirmed_subset_allowed() -> None:
    ls = build_record()
    ev = load(evidence(ls, [claim(ls, "slot_ref_becomes_appointment_ref", "NOT_CONFIRMED",
                                  [("readback", 3)])]), ls)
    assert ev.capabilities() == ALL_FALSE


# ---- A-14..A-16: predicates and preservation -------------------------------------------------

@pytest.mark.parametrize("name", ENABLEABLE)
def test_a14_positive_proof_switches_only_its_flag(name: str) -> None:
    ls = build_record()
    mappings = [occupied_probe(ls)] if name == "conflict_signal" else []
    ev = load(evidence(ls, [claim(ls, name)], mappings), ls)
    assert ev.proven(name) is True
    caps = ev.capabilities()
    assert getattr(caps, name) == ("distinct" if name == "conflict_signal" else True)
    for other in ENABLEABLE:
        if other != name:
            assert getattr(caps, other) in (False, "generic")


CORR_PROOF = [("book", 2), ("readback", 3)]
DEFERRED_REFUSED: list[tuple[str, str, list[tuple[str, int]]]] = [
    ("confirmed with a real marker proof", "CONFIRMED", CORR_PROOF),
    ("confirmed list proof", "CONFIRMED", [("book", 2), ("readback", 3), ("list", 4)]),
    ("not confirmed with references", "NOT_CONFIRMED", CORR_PROOF),
    ("not confirmed without references", "NOT_CONFIRMED", []),
]


@pytest.mark.parametrize("cap", DEFERRED)
@pytest.mark.parametrize("label,result,roles", DEFERRED_REFUSED,
                         ids=[c[0] for c in DEFERRED_REFUSED])
def test_a14_correlation_capabilities_deferred(cap: str, label: str, result: str,
                                               roles: list[tuple[str, int]]) -> None:
    # The fixture DOES send a bookingnote marker and read it back (seq 2..4): even a real marker
    # cannot enable correlation at CP-A (plan 3.0 I5; Codex 9948424e V2-R2 scope simplification).
    ls = build_record()
    refused("DEFERRED", lambda: load(evidence(ls, [claim(ls, cap, result, roles)]), ls))


@pytest.mark.parametrize("cap", DEFERRED)
def test_a14_correlation_not_probed_loads_and_stays_off(cap: str) -> None:
    ls = build_record()
    ev = load(evidence(ls, [claim(ls, cap, "NOT_PROBED")]), ls)
    assert ev.proven(cap) is False
    assert ev.capabilities() == ALL_FALSE


@pytest.mark.parametrize("cap", DEFERRED)
def test_a14_correlation_not_probed_with_reference_refused(cap: str) -> None:
    ls = build_record()
    refused("ROLES", lambda: load(evidence(ls, [claim(ls, cap, "NOT_PROBED", [("book", 2)])]),
                                  ls))


@pytest.mark.parametrize("alias", ["patientid", "departmentid"])
def test_a14_ordinary_field_alias_cannot_be_declared(alias: str) -> None:
    # Codex V2-R2 counterexample shape: relabel an ordinary echoed field as the correlation
    # marker. The names are no longer part of the schema, so the file is refused outright.
    os_ = standard_observations()
    os_[0]["request"]["form"].pop(PARAM)
    os_[1]["body"] = [booked()]
    os_[2]["body"] = {"appointments": [booked()], "totalcount": 1}
    ls = build_record(os_)
    refused("MALFORMED", lambda: load(evidence(
        ls, [claim(ls, "can_send_correlation", "CONFIRMED", CORR_PROOF)],
        correlation_param=alias, correlation_field=alias), ls))


def test_a14_capabilities_never_report_deferred_or_hold() -> None:
    # Even an evidence object constructed directly with every name enabled reports correlation
    # and hold off: only the two CP-A predicates can switch a flag.
    ev = CapabilityEvidence(run_id=RUN, practice_id=PRACTICE, mode="provider",
                            enabled=frozenset({*ENABLEABLE, *DEFERRED, "supports_hold"}),
                            mappings=())
    assert ev.capabilities() == Capabilities(True, False, False, "distinct", False)


def test_a14_object_body_form_accepted() -> None:
    os_ = standard_observations()
    os_[0]["body"] = booked()
    os_[1]["body"] = booked(**{FIELD: CORR})
    ls = build_record(os_)
    assert load(evidence(ls, [claim(ls, "slot_ref_becomes_appointment_ref")]), ls).proven(
        "slot_ref_becomes_appointment_ref")


def _mut(index: int, **over: Any) -> list[dict[str, Any]]:
    os_ = standard_observations()
    os_[index].update(over)
    return os_


def _req(index: int, **over: Any) -> list[dict[str, Any]]:
    os_ = standard_observations()
    os_[index]["request"].update(over)
    return os_


def _form(index: int, **over: Any) -> list[dict[str, Any]]:
    os_ = standard_observations()
    os_[index]["request"]["form"].update(over)
    return os_


def _both(readback: int = 1, **over: Any) -> Callable[[], list[dict[str, Any]]]:
    """Booking reply AND its read-back carry the same deviation, so the read-back is consistent
    with the reply and only the booking-binding rule itself can refuse (no masking)."""
    def make() -> list[dict[str, Any]]:
        os_ = standard_observations()
        os_[0]["body"] = [booked(**over)]
        os_[readback]["body"] = [booked(**over)]
        if "appointmentid" in over:
            os_[readback]["request"]["appointment_id"] = over["appointmentid"]
        return os_
    return make


Case = tuple[str, str, Callable[[], list[dict[str, Any]]], list[tuple[str, int]] | None]
SEMANTIC_CASES: list[Case] = [
    ("cap1 wrong operation", "slot_ref_becomes_appointment_ref",
     lambda: _mut(0, operation="read_appointment"), None),
    ("cap1 failed book 4xx", "slot_ref_becomes_appointment_ref", lambda: _mut(0, status=409),
     None),
    ("cap1 reply id differs from slot", "slot_ref_becomes_appointment_ref",
     lambda: _mut(0, body=[booked(appointmentid=OTHER_APPT)]), None),
    ("cap1 two rows in reply", "slot_ref_becomes_appointment_ref",
     lambda: _mut(0, body=[booked(), booked()]), None),
    ("cap1 no patient sent", "slot_ref_becomes_appointment_ref",
     lambda: _req(0, patient=None), None),
    ("cap1 reply patient differs from sent", "slot_ref_becomes_appointment_ref",
     lambda: _mut(0, body=[booked(patientid=P2)]), None),
    ("cap1 reply inactive", "slot_ref_becomes_appointment_ref",
     lambda: _mut(0, body=[booked(appointmentstatus="x")]), None),
    ("cap1 reply missing provider", "slot_ref_becomes_appointment_ref",
     lambda: _mut(0, body=[{k: v for k, v in booked().items() if k != "providerid"}]), None),
    ("cap1 id differs from slot, read back consistently", "slot_ref_becomes_appointment_ref",
     _both(appointmentid=OTHER_APPT), None),
    ("cap1 empty provider, read back consistently", "slot_ref_becomes_appointment_ref",
     _both(providerid=""), None),
    ("cap1 reply patient differs from sent, read back consistently",
     "slot_ref_becomes_appointment_ref", _both(patientid=P2), None),
    ("cap4 first booking empty provider, read back consistently", "conflict_signal",
     _both(4, providerid=""), None),
    ("cap4 first booking patient differs from sent, read back consistently", "conflict_signal",
     _both(4, patientid=P2), None),
    ("cap4 first booking inactive, read back consistently", "conflict_signal",
     _both(4, appointmentstatus="x"), None),
    ("cap1 readback of another id", "slot_ref_becomes_appointment_ref",
     lambda: _req(1, appointment_id=OTHER_APPT), None),
    ("cap1 readback transport error", "slot_ref_becomes_appointment_ref",
     lambda: standard_observations(), [("book", 2), ("readback", 9)]),
    ("cap1 readback is a GET of slots", "slot_ref_becomes_appointment_ref",
     lambda: standard_observations(), [("book", 2), ("readback", 8)]),
    ("cap4 second booking other slot", "conflict_signal", lambda: _req(3, slot_id="1009"),
     None),
    ("cap4 second booking 200", "conflict_signal",
     lambda: _mut(3, status=200, body=[booked(appointmentid="1010")]), None),
    ("cap4 second booking 500 with occupied body", "conflict_signal",
     lambda: _mut(3, status=500), None),
    ("cap4 second booking body not OCCUPIED", "conflict_signal",
     lambda: _mut(3, body={"error": "Something else."}), None),
    ("cap4 readback after conflict shows another id", "conflict_signal",
     lambda: _mut(4, body=[booked(appointmentid=OTHER_APPT)]), None),
]


def _ordered(observations: list[dict[str, Any]]) -> Callable[[], list[dict[str, Any]]]:
    return lambda: observations


ORDER_CASES: list[Case] = [
    ("cap1 readback before book", "slot_ref_becomes_appointment_ref",
     _ordered([obs("read_appointment", appt=SLOT, body=[booked()]),
               obs("book", slot=SLOT, patient=P, form=book_form(), body=[booked()])]),
     [("book", 3), ("readback", 2)]),
    ("cap4 conflict before first booking", "conflict_signal",
     _ordered([obs("book", slot=SLOT, patient=P2, form=book_form(), status=400,
                   body={"error": OCC_TEXT}),
               obs("book", slot=SLOT, patient=P, form=book_form(), body=[booked()]),
               obs("read_appointment", appt=SLOT, body=[booked()])]),
     [("first_book", 3), ("second_book", 2), ("readback", 4)]),
    ("cap4 readback before conflict", "conflict_signal",
     _ordered([obs("book", slot=SLOT, patient=P, form=book_form(), body=[booked()]),
               obs("read_appointment", appt=SLOT, body=[booked()]),
               obs("book", slot=SLOT, patient=P2, form=book_form(), status=400,
                   body={"error": OCC_TEXT})]),
     [("first_book", 2), ("second_book", 4), ("readback", 3)]),
]


def _expect_observation(cap: str, make: Callable[[], list[dict[str, Any]]],
                        roles: list[tuple[str, int]] | None) -> None:
    ls = build_record(make())
    mappings = [export_mapping("OCCUPIED", OCC_TEXT)] if cap == "conflict_signal" else []
    refused("OBSERVATION", lambda: load(evidence(ls, [claim(ls, cap, roles=roles)], mappings),
                                        ls))


@pytest.mark.parametrize("name,cap,make,roles", SEMANTIC_CASES + ORDER_CASES,
                         ids=[c[0] for c in SEMANTIC_CASES + ORDER_CASES])
def test_a15_correctly_hashed_but_wrong_refused(
        name: str, cap: str, make: Callable[[], list[dict[str, Any]]],
        roles: list[tuple[str, int]] | None) -> None:
    _expect_observation(cap, make, roles)


def _preservation_cases() -> list[tuple[str, Any]]:
    cases: list[tuple[str, Any]] = []
    for a in SPEC_ATTRS:
        cases.append((f"{a} changed", {a: "changed"}))
        cases.append((f"{a} missing", a))
    cases.append(("status cancelled", {"appointmentstatus": "x"}))
    cases.append(("patient another pseudonym", {"patientid": P2}))
    cases.append(("patient masked placeholder", {"patientid": "[MASKED]"}))
    return cases


PRESERVATION = _preservation_cases()


def _altered(row: dict[str, Any], change: Any) -> dict[str, Any]:
    if isinstance(change, str):
        return {k: v for k, v in row.items() if k != change}
    return {**row, **change}


# readback index (0-based in standard_observations) per capability
PRESERVE_TARGETS = [("slot_ref_becomes_appointment_ref", 1), ("conflict_signal", 4)]


@pytest.mark.parametrize("cap,index", PRESERVE_TARGETS, ids=[c for c, _ in PRESERVE_TARGETS])
@pytest.mark.parametrize("label,change", PRESERVATION, ids=[c for c, _ in PRESERVATION])
def test_a16_readback_must_preserve_the_booking(cap: str, index: int, label: str,
                                                change: Any) -> None:
    def make() -> list[dict[str, Any]]:
        os_ = standard_observations()
        os_[index]["body"] = [_altered(os_[index]["body"][0], change)]
        return os_
    _expect_observation(cap, make, None)


def test_a16_conflict_with_replacement_is_not_distinct() -> None:
    # The second write's error matches OCCUPIED, but the read-back shows the slot now holds
    # the second patient's booking under the same id: replacement, not preservation.
    _expect_observation("conflict_signal",
                        lambda: _mut(4, body=[booked(patientid=P2)]), None)


# ---- A-17, A-18: fixture mode, unconfirmed claims, hold ---------------------------------------

def test_a17_fixture_mode_never_enables() -> None:
    ls = build_record(mode="fixture")
    ev = load(evidence(ls, full_claims(ls), [export_mapping("OCCUPIED", OCC_TEXT)]), ls)
    assert ev.mode == "fixture"
    assert ev.capabilities() == ALL_FALSE


def test_a17_probed_mapping_from_fixture_record_dropped() -> None:
    ls = build_record(mode="fixture")
    ev = load(evidence(ls, [], [occupied_probe(ls)]), ls)
    assert ev.mappings == ()
    assert classify_book_error(400, dumps({"error": OCC_TEXT}), ev) is BookRawKind.GENERIC


@pytest.mark.parametrize("result", ["NOT_CONFIRMED", "NOT_PROBED"])
def test_a18_unconfirmed_claims_leave_flags_off(result: str) -> None:
    ls = build_record()
    ev = load(evidence(ls, [claim(ls, n, result) for n in ENABLEABLE]), ls)
    assert ev.capabilities() == ALL_FALSE


def test_a18_unconfirmed_references_still_integrity_checked() -> None:
    ls = build_record()
    c = claim(ls, "slot_ref_becomes_appointment_ref", "NOT_CONFIRMED")
    c["observations"][0]["line_sha256"] = sha(ls[2])
    refused("LINE_DIGEST", lambda: load(evidence(ls, [c]), ls))


def test_a18_supports_hold_never_enabled() -> None:
    ls = build_record()
    ev = load(evidence(ls, full_claims(ls), [occupied_probe(ls)]), ls)
    assert ev.capabilities() == Capabilities(True, False, False, "distinct", False)


# ---- A-19..A-25: error mappings ---------------------------------------------------------------

OCC_BODY = dumps({"error": OCC_TEXT})
VAL_BODY = dumps({"error": VAL_TEXT})


def test_a19_documented_mappings_classify_and_keep_conflict_generic() -> None:
    ls = build_record()
    ev = load(evidence(ls, [], [export_mapping("OCCUPIED", OCC_TEXT),
                                export_mapping("VALIDATION", VAL_TEXT)]), ls)
    assert classify_book_error(400, OCC_BODY, ev) is BookRawKind.OCCUPIED
    assert classify_book_error(400, VAL_BODY, ev) is BookRawKind.VALIDATION
    caps = ev.capabilities()
    assert caps.conflict_signal == "generic"
    assert normalise_book(caps, BookRaw(BookRawKind.OCCUPIED)).kind is NormalisedKind.UNKNOWN
    assert normalise_book(caps, BookRaw(classify_book_error(400, VAL_BODY, ev))).kind \
        is NormalisedKind.REJECTED


def test_a20_probed_mapping_with_conflict_proof_gives_conflict() -> None:
    ls = build_record()
    ev = load(evidence(ls, [claim(ls, "conflict_signal")], [occupied_probe(ls)]), ls)
    kind = classify_book_error(400, OCC_BODY, ev)
    assert kind is BookRawKind.OCCUPIED
    assert normalise_book(ev.capabilities(), BookRaw(kind)).kind is NormalisedKind.CONFLICT


def test_a20_probed_mapping_alone_keeps_conflict_generic() -> None:
    ls = build_record()
    ev = load(evidence(ls, [], [occupied_probe(ls)]), ls)
    kind = classify_book_error(400, OCC_BODY, ev)
    assert kind is BookRawKind.OCCUPIED
    assert normalise_book(ev.capabilities(), BookRaw(kind)).kind is NormalisedKind.UNKNOWN


NEAR_MISSES: list[tuple[str, object, object]] = [
    ("other text", 400, dumps({"error": OCC_TEXT[:-1]})),
    ("other status", 409, OCC_BODY),
    ("other field", 400, dumps({"detailedmessage": OCC_TEXT})),
    ("non-json", 400, OCC_TEXT.encode()),
    ("non-object", 400, dumps([{"error": OCC_TEXT}])),
    ("non-string value", 400, dumps({"error": [OCC_TEXT]})),
    ("NaN body", 400, b'{"error": "' + OCC_TEXT.encode() + b'", "n": NaN}'),
    ("duplicate key body", 400, b'{"error": "x", "error": "' + OCC_TEXT.encode() + b'"}'),
    ("status bool", True, OCC_BODY),
    ("status str", "400", OCC_BODY),
    ("body str", 400, OCC_TEXT),
    ("body None", 400, None),
    ("status 200", 200, OCC_BODY),
    ("status 500", 500, OCC_BODY),
]


@pytest.mark.parametrize("name,status,body", NEAR_MISSES, ids=[c[0] for c in NEAR_MISSES])
def test_a21_near_misses_are_generic(name: str, status: object, body: object) -> None:
    ls = build_record()
    ev = load(evidence(ls, [], [export_mapping("OCCUPIED", OCC_TEXT)]), ls)
    assert classify_book_error(status, body, ev) is BookRawKind.GENERIC


@pytest.mark.parametrize("status", [200, 302, 399, 500, 503])
def test_a21_non_4xx_generic_even_with_a_matching_mapping(status: int) -> None:
    # The classifier's own 4xx guard, independent of load-time mapping validation: an evidence
    # object built directly with a non-4xx mapping still never classifies a non-4xx reply.
    ev = CapabilityEvidence(run_id=RUN, practice_id=PRACTICE, mode="provider",
                            enabled=frozenset(),
                            mappings=(ErrorMapping(BookRawKind.OCCUPIED, status, "error",
                                                   OCC_TEXT),))
    assert classify_book_error(status, OCC_BODY, ev) is BookRawKind.GENERIC


BOTH_BODY = dumps({"error": VAL_TEXT, "detail": OCC_TEXT})
OVERLAP = [export_mapping("VALIDATION", VAL_TEXT, field="error"),
           export_mapping("OCCUPIED", OCC_TEXT, field="detail")]


@pytest.mark.parametrize("order", ["validation-first", "occupied-first"])
def test_a22_different_kind_overlap_is_generic_in_either_order(order: str) -> None:
    ls = build_record()
    maps = OVERLAP if order == "validation-first" else list(reversed(OVERLAP))
    ev = load(evidence(ls, [], maps), ls)
    kind = classify_book_error(400, BOTH_BODY, ev)
    assert kind is BookRawKind.GENERIC
    assert normalise_book(ev.capabilities(), BookRaw(kind)).kind is NormalisedKind.UNKNOWN
    distinct = Capabilities(False, False, False, "distinct", False)
    assert normalise_book(distinct, BookRaw(kind)).kind is NormalisedKind.UNKNOWN
    # each field alone still classifies
    assert classify_book_error(400, VAL_BODY, ev) is BookRawKind.VALIDATION
    assert classify_book_error(400, dumps({"detail": OCC_TEXT}), ev) is BookRawKind.OCCUPIED


def test_a23_same_kind_overlap_keeps_the_kind() -> None:
    ls = build_record()
    ev = load(evidence(ls, [], [export_mapping("OCCUPIED", OCC_TEXT, field="error"),
                                export_mapping("OCCUPIED", "Slot taken.", field="detail")]), ls)
    body = dumps({"error": OCC_TEXT, "detail": "Slot taken."})
    assert classify_book_error(400, body, ev) is BookRawKind.OCCUPIED


def test_a24_ambiguous_second_booking_does_not_prove_conflict() -> None:
    os_ = standard_observations()
    os_[3]["body"] = {"error": VAL_TEXT, "detail": OCC_TEXT}
    ls = build_record(os_)
    refused("OBSERVATION", lambda: load(evidence(ls, [claim(ls, "conflict_signal")],
                                                 OVERLAP), ls))
    refused("OBSERVATION", lambda: load(evidence(ls, [claim(ls, "conflict_signal")],
                                                 list(reversed(OVERLAP))), ls))


@pytest.mark.parametrize("page,page_sha", [("p99-missing", EXPORT_SHA), (EXPORT_PAGE, "0" * 64)])
def test_a25_export_page_refused(page: str, page_sha: str) -> None:
    ls = build_record()
    refused("EXPORT_PAGE", lambda: load(evidence(ls, [], [
        export_mapping("OCCUPIED", OCC_TEXT, page=page, page_sha=page_sha)]), ls))


@pytest.mark.parametrize("seq,text,status", [(5, "Other text.", 400), (5, OCC_TEXT, 409),
                                             (3, OCC_TEXT, 400)])
def test_a25_probed_mapping_not_shown_refused(seq: int, text: str, status: int) -> None:
    ls = build_record()
    m = {"kind": "OCCUPIED", "status": status, "field": "error", "equals": text,
         "provenance": {"source": "probe", "seq": seq, "line_sha256": sha(ls[seq - 1])}}
    refused("MAPPING_OBSERVATION", lambda: load(evidence(ls, [], [m]), ls))


def test_a25_probed_mapping_reference_checks() -> None:
    ls = build_record()
    m = occupied_probe(ls)
    m["provenance"]["seq"] = 10
    refused("LINE_RANGE", lambda: load(evidence(ls, [], [m]), ls))
    m = occupied_probe(ls)
    m["provenance"]["line_sha256"] = sha(ls[1])
    refused("LINE_DIGEST", lambda: load(evidence(ls, [], [m]), ls))


def test_a25_conflicting_and_bad_mappings() -> None:
    ls = build_record()
    refused("MAPPING_CONFLICT", lambda: load(evidence(ls, [], [
        export_mapping("OCCUPIED", OCC_TEXT), export_mapping("VALIDATION", OCC_TEXT)]), ls))
    for bad in (export_mapping("CONFLICT", OCC_TEXT), export_mapping("OCCUPIED", OCC_TEXT,
                                                                     status=500),
                export_mapping("OCCUPIED", OCC_TEXT, status=399),
                export_mapping("OCCUPIED", OCC_TEXT, field="")):
        refused("MAPPING", lambda bad=bad: load(evidence(ls, [], [bad]), ls))


def test_a25_mappings_checked_before_capabilities() -> None:
    ls = build_record()
    refused("MAPPING", lambda: load(evidence(
        ls, [{**claim(ls, "slot_ref_becomes_appointment_ref"), "capability": "unknown"}],
        [export_mapping("CONFLICT", OCC_TEXT)]), ls))


# ---- A-26: import boundary -------------------------------------------------------------------

def test_a26_no_haloflow_ehr_import() -> None:
    code = ("import sys, haloflow.m05.vbc_evidence; "
            "bad = sorted(m for m in sys.modules if m == 'haloflow.ehr' "
            "or m.startswith('haloflow.ehr.')); print(bad); raise SystemExit(1 if bad else 0)")
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
