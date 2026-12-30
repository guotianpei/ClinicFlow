"""P1b Unit A (CP-A): the `CapabilityEvidence` gate, rows A-01..A-26.

Governing: `claude_p1b-plan-v1r1-2026-12-29.md` section 3 (3.6 lists the rows); design v1r3 C4;
efficiency disposition C2; Codex REVISE 15a49de5 F1/F2. Fixtures only: no network, no database, no
credentials. Every record and evidence file is built here from synthetic values with correct
digests, so each negative case fails for its semantic reason, not for a hash. Each case asserts at
its own step.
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
    PREVIEW_HOST,
    PRODUCER,
    RECORD_SCHEMA,
    SCHEMA,
    CapabilityEvidence,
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
CORR = "HF-7f3a"
FIELD = "appointmentnote"
OCC_TEXT = "The appointment ID is already booked."
VAL_TEXT = "Invalid appointmenttypeid."
EXPORT_PAGE = "p10-error-reference"
EXPORT_SHA = hashlib.sha256(b"synthetic exported page").hexdigest()
EXPORT_INDEX = {EXPORT_PAGE: EXPORT_SHA}

ALL_FALSE = Capabilities(slot_ref_becomes_appointment_ref=False, can_send_correlation=False,
                         can_read_correlation=False, conflict_signal="generic",
                         supports_hold=False)
ENABLEABLE = ("slot_ref_becomes_appointment_ref", "can_send_correlation", "can_read_correlation",
              "conflict_signal")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def dumps(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True).encode("utf-8")


# ---- record fixtures -------------------------------------------------------------------------

def obs(operation: str, *, status: int | None = 200, body: Any = None, slot: str | None = None,
        appt: str | None = None, corr: str | None = None, outcome: str = "RESPONSE",
        **over: Any) -> dict[str, Any]:
    o: dict[str, Any] = {"kind": "observation", "v": 1, "run_id": RUN, "seq": 0,
                         "operation": operation, "host": PREVIEW_HOST, "practice_id": PRACTICE,
                         "request": {"slot_id": slot, "appointment_id": appt,
                                     "correlation": corr},
                         "outcome": outcome, "status": status, "body": body}
    o.update(over)
    return o


def appt_row(appt: str, **extra: Any) -> dict[str, Any]:
    return {"appointmentid": appt, "appointmentstatus": "f", **extra}


def standard_observations() -> list[dict[str, Any]]:
    """seq 2..9: every proof the four predicates need, in a valid order."""
    return [
        # 2: book slot S, reply id == S, correlation C sent
        obs("book", slot=SLOT, corr=CORR, body=[{"appointmentid": SLOT}]),
        # 3: read-back of S shows S with C in the correlation field
        obs("read_appointment", appt=SLOT, body=[appt_row(SLOT, **{FIELD: CORR})]),
        # 4: patient appointments list shows S once, with C
        obs("list_patient_appointments",
            body=[appt_row(SLOT, **{FIELD: CORR}), appt_row(OTHER_APPT)]),
        # 5: second booking of the same slot -> 400 OCCUPIED body
        obs("book", slot=SLOT, status=400, body={"error": OCC_TEXT}),
        # 6: read-back after the conflict still shows S
        obs("read_appointment", appt=SLOT, body=[appt_row(SLOT)]),
        # 7: a validation failure
        obs("book", slot="1002", status=400, body={"error": VAL_TEXT}),
        # 8: an unrelated GET
        obs("read_open_slots", body={"slots": []}),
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
    start = {"kind": "run_start", "v": 1, "schema": RECORD_SCHEMA, "run_id": RUN, "mode": mode,
             "host": PREVIEW_HOST, "practice_id": PRACTICE, "producer": PRODUCER}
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
    "can_send_correlation": [("book", 2), ("readback", 3)],
    "can_read_correlation": [("book", 2), ("readback", 3), ("list", 4)],
    "conflict_signal": [("first_book", 2), ("second_book", 5), ("readback", 6)],
}


def claim(lines: list[bytes], name: str, result: str = "CONFIRMED",
          roles: list[tuple[str, int]] | None = None) -> dict[str, Any]:
    return {"capability": name, "result": result,
            "observations": [ref(lines, r, s) for r, s in (roles if roles is not None
                                                           else PROOFS[name])],
            "limits": "synthetic fixture"}


def occupied_probe(lines: list[bytes]) -> dict[str, Any]:
    return {"kind": "OCCUPIED", "status": 400, "field": "error", "equals": OCC_TEXT,
            "provenance": {"source": "probe", "seq": 5, "line_sha256": sha(lines[4])}}


def export_mapping(kind: str, text: str, *, page: str = EXPORT_PAGE,
                   page_sha: str = EXPORT_SHA, status: int = 400) -> dict[str, Any]:
    return {"kind": kind, "status": status, "field": "error", "equals": text,
            "provenance": {"source": "export", "page": page, "page_sha256": page_sha}}


def evidence(lines: list[bytes], claims: list[dict[str, Any]] | None = None,
             mappings: list[dict[str, Any]] | None = None, **over: Any) -> dict[str, Any]:
    d: dict[str, Any] = {"schema": SCHEMA, "run_id": RUN, "record_sha256": sha(join(lines)),
                         "host": PREVIEW_HOST, "practice_id": PRACTICE,
                         "correlation_field": FIELD, "capabilities": claims or [],
                         "error_mappings": mappings or []}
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


# ---- control ---------------------------------------------------------------------------------

def test_control_valid_empty_evidence_loads_all_false() -> None:
    ls = build_record()
    ev = load(evidence(ls), ls)
    assert ev.run_id == RUN
    assert ev.mode == "provider"
    assert ev.capabilities() == ALL_FALSE


# ---- A-01..A-08: file, digest, shape, record --------------------------------------------------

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


def _ls() -> list[bytes]:
    return build_record()


MALFORMED_DOCS: list[tuple[str, Callable[[], bytes]]] = [
    ("non-utf8", lambda: b"\xff\xfe{}"),
    ("not json", lambda: b"{"),
    ("array", lambda: b"[]"),
    ("dup top key", lambda: dumps(evidence(_ls()))[:-1] + b', "schema": "x"}'),
    ("dup nested key", lambda: dumps(evidence(_ls(), [claim(_ls(), "can_send_correlation")]))
     .replace(b'"result": "CONFIRMED"', b'"result": "CONFIRMED", "result": "CONFIRMED"')),
    ("missing key", lambda: dumps({k: v for k, v in evidence(_ls()).items() if k != "host"})),
    ("extra key", lambda: dumps(evidence(_ls(), extra=1))),
    ("run id int", lambda: dumps(evidence(_ls(), run_id=7))),
    ("run id upper hex", lambda: dumps(evidence(_ls(), run_id=RUN.upper()))),
    ("record digest short", lambda: dumps(evidence(_ls(), record_sha256="ab"))),
    ("caps not list", lambda: dumps(evidence(_ls(), capabilities={}))),
    ("seq bool", lambda: dumps(evidence(_ls(), [
        {**claim(_ls(), "can_send_correlation"),
         "observations": [{"role": "book", "seq": True, "line_sha256": sha(_ls()[1])}]}]))),
    ("seq string", lambda: dumps(evidence(_ls(), [
        {**claim(_ls(), "can_send_correlation"),
         "observations": [{"role": "book", "seq": "2", "line_sha256": sha(_ls()[1])}]}]))),
    ("line digest bad format", lambda: dumps(evidence(_ls(), [
        {**claim(_ls(), "can_send_correlation"),
         "observations": [{"role": "book", "seq": 2, "line_sha256": "XYZ"}]}]))),
    ("mapping status bool", lambda: dumps(evidence(_ls(), mappings=[
        {**export_mapping("OCCUPIED", OCC_TEXT), "status": True}]))),
    ("mapping unknown source", lambda: dumps(evidence(_ls(), mappings=[
        {**export_mapping("OCCUPIED", OCC_TEXT), "provenance": {"source": "memo"}}]))),
    ("too many claims", lambda: dumps(evidence(_ls(), [
        claim(_ls(), "can_send_correlation", "NOT_PROBED", []) for _ in range(65)]))),
    ("correlation field int", lambda: dumps(evidence(_ls(), correlation_field=3))),
]


@pytest.mark.parametrize("name,make", MALFORMED_DOCS, ids=[n for n, _ in MALFORMED_DOCS])
def test_a04_malformed_refused(name: str, make: Callable[[], bytes]) -> None:
    refused("MALFORMED", lambda: load(make()))


def test_a05_schema_refused() -> None:
    ls = build_record()
    refused("SCHEMA", lambda: load(evidence(ls, schema="haloflow.vbc.capability_evidence/1"),
                                   ls))


def test_a06_run_id_differs_from_trusted_refused() -> None:
    ls = build_record()
    refused("RUN_ID", lambda: load(evidence(ls, run_id=OTHER_RUN), ls))


def test_a07_host_and_practice_refused() -> None:
    ls = build_record()
    refused("HOST", lambda: load(evidence(ls, host="api.platform.athenahealth.com"), ls))
    refused("PRACTICE", lambda: load(evidence(ls), ls, practice="1"))


def _record_with(mutate: Callable[[list[bytes]], list[bytes]]) -> bytes:
    return join(mutate(build_record()))


RECORD_CASES: list[tuple[str, Callable[[], bytes]]] = [
    ("no final newline", lambda: join(build_record())[:-1]),
    ("carriage return", lambda: join(build_record()).replace(b"\n", b"\r\n", 1)),
    ("empty line", lambda: _record_with(lambda ls: [ls[0], b"", *ls[1:]])),
    ("line not object", lambda: _record_with(lambda ls: [ls[0], b"[1]", *ls[1:]])),
    ("dup key in line", lambda: _record_with(
        lambda ls: [ls[0], ls[1][:-1] + b', "seq": 2}', *ls[2:]])),
    ("header wrong producer", lambda: join(build_record(start_over={"producer": "x/1"}))),
    ("header run differs", lambda: join(build_record(start_over={"run_id": OTHER_RUN}))),
    ("header bad mode", lambda: join(build_record(start_over={"mode": "live"}))),
    ("footer count", lambda: join(build_record(end_over={"observations": 99}))),
    ("footer missing", lambda: _record_with(lambda ls: ls[:-1])),
    ("seq not line", lambda: join(build_record(
        [{**o, "seq": 7} for o in standard_observations()], renumber=False))),
    ("observation field missing", lambda: join(build_record(
        [{k: v for k, v in standard_observations()[0].items() if k != "outcome"}]))),
    ("observation bad operation", lambda: join(build_record([obs("delete_everything")]))),
    ("response without status", lambda: join(build_record([obs("book", status=None)]))),
    ("status bool", lambda: join(build_record([obs("book", status=True)]))),
]


@pytest.mark.parametrize("name,make", RECORD_CASES, ids=[n for n, _ in RECORD_CASES])
def test_a08_record_refused(name: str, make: Callable[[], bytes]) -> None:
    rec = make()
    doc = evidence(build_record(), record_sha256=sha(rec))
    refused("RECORD", lambda: load(doc, record=rec))


# ---- A-09..A-12: claim integrity --------------------------------------------------------------

def test_a09_unknown_duplicate_bad_result() -> None:
    ls = build_record()
    refused("UNKNOWN_CAPABILITY", lambda: load(evidence(ls, [
        {**claim(ls, "can_send_correlation"), "capability": "supports_hold"}]), ls))
    refused("DUPLICATE_CAPABILITY", lambda: load(evidence(ls, [
        claim(ls, "can_send_correlation"), claim(ls, "can_send_correlation", "NOT_PROBED")]),
        ls))
    refused("BAD_RESULT", lambda: load(evidence(ls, [
        claim(ls, "can_send_correlation", "YES")]), ls))


@pytest.mark.parametrize("seq", [0, 1, 10, -1])
def test_a10_reference_out_of_range(seq: int) -> None:
    ls = build_record()
    c = claim(ls, "slot_ref_becomes_appointment_ref")
    c["observations"][0] = {"role": "book", "seq": seq, "line_sha256": sha(ls[1])}
    refused("LINE_RANGE", lambda: load(evidence(ls, [c]), ls))


def test_a10_reference_digest_of_another_line() -> None:
    ls = build_record()
    c = claim(ls, "slot_ref_becomes_appointment_ref")
    c["observations"][0]["line_sha256"] = sha(ls[2])
    refused("LINE_DIGEST", lambda: load(evidence(ls, [c]), ls))


@pytest.mark.parametrize("roles", [
    [("book", 2)],                                   # missing
    [("book", 2), ("readback", 3), ("book", 2)],     # duplicate
    [("book", 2), ("readback", 3), ("list", 4)],     # extra
    [("first_book", 2), ("readback", 3)],            # wrong name
])
def test_a11_roles_refused(roles: list[tuple[str, int]]) -> None:
    ls = build_record()
    refused("ROLES", lambda: load(evidence(ls, [
        claim(ls, "slot_ref_becomes_appointment_ref", roles=roles)]), ls))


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


# ---- A-13..A-17: confirming predicates and flags -------------------------------------------

@pytest.mark.parametrize("name", ENABLEABLE)
def test_a13_positive_proof_switches_only_its_flag(name: str) -> None:
    ls = build_record()
    mappings = [occupied_probe(ls)] if name == "conflict_signal" else []
    ev = load(evidence(ls, [claim(ls, name)], mappings), ls)
    assert ev.proven(name) is True
    caps = ev.capabilities()
    assert getattr(caps, name) == ("distinct" if name == "conflict_signal" else True)
    for other in ENABLEABLE:
        if other != name:
            assert getattr(caps, other) in (False, "generic")


def _mut(index: int, **over: Any) -> list[dict[str, Any]]:
    os_ = standard_observations()
    os_[index].update(over)
    return os_


def _req(index: int, **over: Any) -> list[dict[str, Any]]:
    os_ = standard_observations()
    os_[index]["request"].update(over)
    return os_


SEMANTIC_CASES: list[tuple[str, str, Callable[[], list[dict[str, Any]]],
                           list[tuple[str, int]] | None]] = [
    ("cap1 wrong operation", "slot_ref_becomes_appointment_ref",
     lambda: _mut(0, operation="read_appointment"), None),
    ("cap1 failed book 4xx", "slot_ref_becomes_appointment_ref", lambda: _mut(0, status=409),
     None),
    ("cap1 reply id differs from slot", "slot_ref_becomes_appointment_ref",
     lambda: _mut(0, body=[{"appointmentid": OTHER_APPT}]), None),
    ("cap1 two ids in reply", "slot_ref_becomes_appointment_ref",
     lambda: _mut(0, body=[{"appointmentid": SLOT}, {"appointmentid": SLOT}]), None),
    ("cap1 readback of another id", "slot_ref_becomes_appointment_ref",
     lambda: _req(1, appointment_id=OTHER_APPT), None),
    ("cap1 readback shows another id", "slot_ref_becomes_appointment_ref",
     lambda: _mut(1, body=[appt_row(OTHER_APPT)]), None),
    ("cap1 readback transport error", "slot_ref_becomes_appointment_ref",
     lambda: standard_observations(), [("book", 2), ("readback", 9)]),
    ("cap1 readback before book", "slot_ref_becomes_appointment_ref",
     lambda: standard_observations(), [("book", 6), ("readback", 3)]),
    ("cap1 missing readback (unrelated GET)", "slot_ref_becomes_appointment_ref",
     lambda: standard_observations(), [("book", 2), ("readback", 8)]),
    ("cap2 no correlation sent", "can_send_correlation", lambda: _req(0, correlation=None),
     None),
    ("cap2 unequal correlation", "can_send_correlation",
     lambda: _mut(1, body=[appt_row(SLOT, **{FIELD: CORR + "x"})]), None),
    ("cap2 correlation field absent", "can_send_correlation",
     lambda: _mut(1, body=[appt_row(SLOT)]), None),
    ("cap3 list lacks appointment", "can_read_correlation",
     lambda: _mut(2, body=[appt_row(OTHER_APPT)]), None),
    ("cap3 list unequal correlation", "can_read_correlation",
     lambda: _mut(2, body=[appt_row(SLOT, **{FIELD: "other"})]), None),
    ("cap3 list wrong operation", "can_read_correlation",
     lambda: _mut(2, operation="read_open_slots"), None),
    ("cap4 second booking other slot", "conflict_signal", lambda: _req(3, slot_id="1009"),
     None),
    ("cap4 second booking 200", "conflict_signal",
     lambda: _mut(3, status=200, body=[{"appointmentid": "1010"}]), None),
    ("cap4 second booking body not OCCUPIED", "conflict_signal",
     lambda: _mut(3, body={"error": "Something else."}), None),
    ("cap4 readback after conflict shows another id", "conflict_signal",
     lambda: _mut(4, body=[appt_row(OTHER_APPT)]), None),
    ("cap4 second before first", "conflict_signal", lambda: standard_observations(),
     [("first_book", 6), ("second_book", 5), ("readback", 6)]),
]


@pytest.mark.parametrize("name,cap,make,roles", SEMANTIC_CASES,
                         ids=[c[0] for c in SEMANTIC_CASES])
def test_a14_correctly_hashed_but_wrong_refused(
        name: str, cap: str, make: Callable[[], list[dict[str, Any]]],
        roles: list[tuple[str, int]] | None) -> None:
    ls = build_record(make())
    mappings = [{**export_mapping("OCCUPIED", OCC_TEXT)}] if cap == "conflict_signal" else []
    refused("OBSERVATION", lambda: load(evidence(ls, [claim(ls, cap, roles=roles)], mappings),
                                        ls))


ORDER_CASES: list[tuple[str, str, list[dict[str, Any]], list[tuple[str, int]]]] = [
    ("cap1 readback before book", "slot_ref_becomes_appointment_ref",
     [obs("read_appointment", appt=SLOT, body=[appt_row(SLOT)]),
      obs("book", slot=SLOT, body=[{"appointmentid": SLOT}])],
     [("book", 3), ("readback", 2)]),
    ("cap3 list before book", "can_read_correlation",
     [obs("list_patient_appointments", body=[appt_row(SLOT, **{FIELD: CORR})]),
      obs("book", slot=SLOT, corr=CORR, body=[{"appointmentid": SLOT}]),
      obs("read_appointment", appt=SLOT, body=[appt_row(SLOT, **{FIELD: CORR})])],
     [("book", 3), ("readback", 4), ("list", 2)]),
    ("cap3 list shows the appointment twice", "can_read_correlation",
     [obs("book", slot=SLOT, corr=CORR, body=[{"appointmentid": SLOT}]),
      obs("read_appointment", appt=SLOT, body=[appt_row(SLOT, **{FIELD: CORR})]),
      obs("list_patient_appointments",
          body=[appt_row(SLOT, **{FIELD: CORR}), appt_row(SLOT, **{FIELD: CORR})])],
     [("book", 2), ("readback", 3), ("list", 4)]),
    ("cap4 conflict before first booking", "conflict_signal",
     [obs("book", slot=SLOT, status=400, body={"error": OCC_TEXT}),
      obs("book", slot=SLOT, body=[{"appointmentid": SLOT}]),
      obs("read_appointment", appt=SLOT, body=[appt_row(SLOT)])],
     [("first_book", 3), ("second_book", 2), ("readback", 4)]),
    ("cap2 nothing sent and nothing read back", "can_send_correlation",
     [obs("book", slot=SLOT, body=[{"appointmentid": SLOT}]),
      obs("read_appointment", appt=SLOT, body=[appt_row(SLOT)])],
     [("book", 2), ("readback", 3)]),
    ("cap2 empty correlation echoed", "can_send_correlation",
     [obs("book", slot=SLOT, corr="", body=[{"appointmentid": SLOT}]),
      obs("read_appointment", appt=SLOT, body=[appt_row(SLOT, **{FIELD: ""})])],
     [("book", 2), ("readback", 3)]),
]


@pytest.mark.parametrize("name,cap,os_,roles", ORDER_CASES, ids=[c[0] for c in ORDER_CASES])
def test_a14_order_and_uniqueness_refused(name: str, cap: str, os_: list[dict[str, Any]],
                                          roles: list[tuple[str, int]]) -> None:
    ls = build_record(os_)
    mappings = [export_mapping("OCCUPIED", OCC_TEXT)] if cap == "conflict_signal" else []
    refused("OBSERVATION", lambda: load(evidence(ls, [claim(ls, cap, roles=roles)], mappings),
                                        ls))


def test_a06_record_digest_named_in_file_differs_from_trusted() -> None:
    ls = build_record()
    refused("RUN_ID", lambda: load(evidence(ls, record_sha256="0" * 64), ls))


def test_a14_correlation_field_null_refused() -> None:
    ls = build_record()
    refused("OBSERVATION", lambda: load(evidence(ls, [claim(ls, "can_send_correlation")],
                                                 correlation_field=None), ls))


def test_a15_fixture_mode_never_enables() -> None:
    ls = build_record(mode="fixture")
    ev = load(evidence(ls, full_claims(ls), [export_mapping("OCCUPIED", OCC_TEXT)]), ls)
    assert ev.mode == "fixture"
    assert ev.capabilities() == ALL_FALSE


@pytest.mark.parametrize("result", ["NOT_CONFIRMED", "NOT_PROBED"])
def test_a16_unconfirmed_claims_leave_flags_off(result: str) -> None:
    ls = build_record()
    ev = load(evidence(ls, [claim(ls, n, result) for n in ENABLEABLE]), ls)
    assert ev.capabilities() == ALL_FALSE


def test_a16_unconfirmed_references_still_integrity_checked() -> None:
    ls = build_record()
    c = claim(ls, "slot_ref_becomes_appointment_ref", "NOT_CONFIRMED")
    c["observations"][0]["line_sha256"] = sha(ls[2])
    refused("LINE_DIGEST", lambda: load(evidence(ls, [c]), ls))


def test_a17_supports_hold_never_enabled() -> None:
    ls = build_record()
    ev = load(evidence(ls, full_claims(ls), [occupied_probe(ls)]), ls)
    caps = ev.capabilities()
    assert caps.supports_hold is False
    assert caps == Capabilities(True, True, True, "distinct", False)


# ---- A-18..A-25: error mappings ---------------------------------------------------------------

OCC_BODY = dumps({"error": OCC_TEXT})
VAL_BODY = dumps({"error": VAL_TEXT})


def test_a18_documented_mappings_classify_and_keep_conflict_generic() -> None:
    ls = build_record()
    ev = load(evidence(ls, [], [export_mapping("OCCUPIED", OCC_TEXT),
                                export_mapping("VALIDATION", VAL_TEXT)]), ls)
    assert classify_book_error(400, OCC_BODY, ev) is BookRawKind.OCCUPIED
    assert classify_book_error(400, VAL_BODY, ev) is BookRawKind.VALIDATION
    caps = ev.capabilities()
    assert caps.conflict_signal == "generic"
    occ = normalise_book(caps, BookRaw(classify_book_error(400, OCC_BODY, ev)))
    val = normalise_book(caps, BookRaw(classify_book_error(400, VAL_BODY, ev)))
    assert occ.kind is NormalisedKind.UNKNOWN
    assert val.kind is NormalisedKind.REJECTED


def test_a19_probed_mapping_with_conflict_proof_gives_conflict() -> None:
    ls = build_record()
    ev = load(evidence(ls, [claim(ls, "conflict_signal")], [occupied_probe(ls)]), ls)
    kind = classify_book_error(400, OCC_BODY, ev)
    assert kind is BookRawKind.OCCUPIED
    assert normalise_book(ev.capabilities(), BookRaw(kind)).kind is NormalisedKind.CONFLICT


def test_a19_probed_mapping_alone_keeps_conflict_generic() -> None:
    ls = build_record()
    ev = load(evidence(ls, [], [occupied_probe(ls)]), ls)
    kind = classify_book_error(400, OCC_BODY, ev)
    assert kind is BookRawKind.OCCUPIED
    assert normalise_book(ev.capabilities(), BookRaw(kind)).kind is NormalisedKind.UNKNOWN


@pytest.mark.parametrize("status,body", [
    (400, dumps({"error": OCC_TEXT[:-1]})),             # same status, other text
    (409, OCC_BODY),                                    # same text, other status
    (400, dumps({"detailedmessage": OCC_TEXT})),        # other field
    (400, OCC_TEXT.encode()),                           # not JSON
    (400, dumps([{"error": OCC_TEXT}])),                # not an object
    (400, dumps({"error": [OCC_TEXT]})),                # field not a string
], ids=["text", "status", "field", "non-json", "non-object", "non-string"])
def test_a20_near_misses(status: int, body: bytes) -> None:
    ls = build_record()
    ev = load(evidence(ls, [], [export_mapping("OCCUPIED", OCC_TEXT)]), ls)
    assert classify_book_error(status, body, ev) is BookRawKind.GENERIC


@pytest.mark.parametrize("page,page_sha", [("p99-missing", EXPORT_SHA), (EXPORT_PAGE, "0" * 64)])
def test_a21_export_page_refused(page: str, page_sha: str) -> None:
    ls = build_record()
    refused("EXPORT_PAGE", lambda: load(evidence(ls, [], [
        export_mapping("OCCUPIED", OCC_TEXT, page=page, page_sha=page_sha)]), ls))


@pytest.mark.parametrize("seq,text,status", [
    (5, "Other text.", 400),     # observation shows other text
    (5, OCC_TEXT, 409),          # other status
    (3, OCC_TEXT, 400),          # a read, not a booking
])
def test_a22_probed_mapping_not_shown_refused(seq: int, text: str, status: int) -> None:
    ls = build_record()
    m = {"kind": "OCCUPIED", "status": status, "field": "error", "equals": text,
         "provenance": {"source": "probe", "seq": seq, "line_sha256": sha(ls[seq - 1])}}
    refused("MAPPING_OBSERVATION", lambda: load(evidence(ls, [], [m]), ls))


def test_a23_probed_mapping_from_fixture_record_dropped() -> None:
    ls = build_record(mode="fixture")
    ev = load(evidence(ls, [], [occupied_probe(ls)]), ls)
    assert classify_book_error(400, OCC_BODY, ev) is BookRawKind.GENERIC


def test_a24_mapping_conflict_and_bad_mapping() -> None:
    ls = build_record()
    refused("MAPPING_CONFLICT", lambda: load(evidence(ls, [], [
        export_mapping("OCCUPIED", OCC_TEXT), export_mapping("VALIDATION", OCC_TEXT)]), ls))
    refused("MAPPING", lambda: load(evidence(ls, [], [export_mapping("CONFLICT", OCC_TEXT)]),
                                    ls))
    refused("MAPPING", lambda: load(evidence(ls, [], [
        export_mapping("OCCUPIED", OCC_TEXT, status=500)]), ls))


@pytest.mark.parametrize("status", [200, 302, 500, 503])
def test_a25_non_4xx_generic(status: int) -> None:
    ls = build_record()
    ev = load(evidence(ls, [], [{**export_mapping("OCCUPIED", OCC_TEXT)}]), ls)
    assert classify_book_error(status, OCC_BODY, ev) is BookRawKind.GENERIC


# ---- A-26: import boundary -------------------------------------------------------------------

def test_a26_no_haloflow_ehr_import() -> None:
    code = ("import sys, haloflow.m05.vbc_evidence; "
            "bad = sorted(m for m in sys.modules if m == 'haloflow.ehr' "
            "or m.startswith('haloflow.ehr.')); print(bad); raise SystemExit(1 if bad else 0)")
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
