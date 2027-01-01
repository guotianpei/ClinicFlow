"""P1b CP-K: the correlation marker contract (CAP-2 / CAP-3), rows K-1..K-55.

Governing: `claude_p1b-cpk-plan-v1r2-2026-12-30.md` (ALIGNED, Codex 53c6b603), sections 3 and 4.
The specification is written here as literals (SPEC_*), never imported from the module under test.

No database, no network: gate rows build records here with correct digests; runner, producer and
builder rows use an `httpx.MockTransport` (the CP-A2 `Fake`, imported from its test module).
Every row asserts at its own step.

Red: the gate still defers both correlation capabilities, the runner has no marker input, the
producer has no `correlate` step key and no note privacy, so every row that exercises the new
contract fails; control rows that pin unchanged behaviour pass.
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import io
import json
import os
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Final

import httpx
import pytest
import test_vbc_evidence_run as r2  # the CP-A2 harness (same directory, prepend import mode)

from haloflow.m05 import vbc_evidence, vbc_evidence_run, vbc_probe
from haloflow.m05.vb_contract import Capabilities
from haloflow.m05.vbc_evidence import CapabilityEvidence, EvidenceRefused, TrustedRun
from haloflow.m05.vbc_evidence_run import RunConfig, run
from haloflow.m05.vbc_probe import BookProbe, ProbeRefused, ProbeRunner, ProvenanceLedger

# ---- independent specification literals (plan 3.1) -------------------------------------------

SPEC_MARKER_PATTERN: Final = r"\Ahfk-[0-9a-f]{24}\Z"
SPEC_SEND_PARAM: Final = "bookingnote"
SPEC_READ_FIELDS: Final = ("bookingnote",)
SPEC_NOTE_KEYS: Final = frozenset({"bookingnote"})
SPEC_ATTRS: Final = ("patientid", "departmentid", "providerid", "appointmenttypeid", "date",
                     "starttime")
SPEC_HOST: Final = "api.preview.platform.athenahealth.com"
SPEC_SCHEMA: Final = "haloflow.vbc.capability_evidence/3"
SPEC_RECORD_SCHEMA: Final = "haloflow.vbc.observations/1"
SPEC_PRODUCER: Final = "haloflow.m05.vbc_evidence_run/1"
SPEC_REDACTED: Final = "[REDACTED]"
SPEC_RECORD_BYTES: Final = 8_388_608
CAP2: Final = "can_send_correlation"
CAP3: Final = "can_read_correlation"

M: Final = "hfk-0123456789abcdef01234567"
M2: Final = "hfk-fedcba9876543210fedcba98"
UNISSUED: Final = "hfk-" + "1" * 24
CANARY: Final = "CANARY-NOTE-Zq81 patient says knee pain"

# =============================================================================================
# Gate fixtures (K-1..K-24)
# =============================================================================================

PRACTICE: Final = "195900"
RUN: Final = "0123456789abcdef0123456789abcdef"
SLOT: Final = "1001"
APPT: Final = "3001"
OTHER: Final = "3999"
P: Final = "ptok:" + "a" * 32
P2: Final = "ptok:" + "b" * 32


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def dumps(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True).encode("utf-8")


def appt_row(appointment: str = APPT, **over: Any) -> dict[str, Any]:
    row: dict[str, Any] = {"appointmentid": appointment, "appointmentstatus": "f", "patientid": P,
                           "departmentid": "21", "providerid": "71", "appointmenttypeid": "82",
                           "date": "01/05/2027", "starttime": "09:00"}
    row.update(over)
    return row


def form(marker: Any = M, **over: Any) -> dict[str, Any]:
    f: dict[str, Any] = {"patientid": P, "departmentid": "21", "appointmenttypeid": "82"}
    if marker is not None:
        f[SPEC_SEND_PARAM] = marker
    f.update(over)
    return f


def gobs(operation: str, *, status: int | None = 200, body: Any = None, slot: str | None = None,
         appt: str | None = None, patient: str | None = None, frm: dict[str, Any] | None = None,
         outcome: str = "RESPONSE") -> dict[str, Any]:
    return {"kind": "observation", "v": 1, "run_id": RUN, "seq": 0, "operation": operation,
            "host": SPEC_HOST, "practice_id": PRACTICE,
            "request": {"slot_id": slot, "appointment_id": appt, "patient": patient,
                        "form": frm},
            "outcome": outcome, "status": status, "body": body}


def base_obs() -> list[dict[str, Any]]:
    """seq 2: correlated book; 3: single read-back echoing the marker; 4: patient list page."""
    return [
        gobs("book", slot=SLOT, patient=P, frm=form(), body=[appt_row()]),
        gobs("read_appointment", appt=APPT, body=[appt_row(bookingnote=M)]),
        gobs("list_patient_appointments", patient=P,
             body={"appointments": [appt_row(OTHER, bookingnote="rtok:" + "c" * 32),
                                    appt_row(bookingnote=M)], "next": None}),
    ]


def record(observations: list[dict[str, Any]], *, mode: str = "provider") -> list[bytes]:
    os_ = copy.deepcopy(observations)
    for i, o in enumerate(os_, start=2):
        o["seq"] = i
    start = {"kind": "run_start", "v": 1, "schema": SPEC_RECORD_SCHEMA, "run_id": RUN,
             "mode": mode, "host": SPEC_HOST, "practice_id": PRACTICE, "producer": SPEC_PRODUCER}
    end = {"kind": "run_end", "v": 1, "run_id": RUN, "observations": len(os_)}
    return [dumps(start), *(dumps(o) for o in os_), dumps(end)]


def join(lines: list[bytes]) -> bytes:
    return b"".join(ln + b"\n" for ln in lines)


def claim(lines: list[bytes], name: str, result: str = "CONFIRMED",
          roles: list[tuple[str, int]] | None = None) -> dict[str, Any]:
    use = roles if roles is not None else []
    return {"capability": name, "result": result, "limits": "synthetic",
            "observations": [{"role": r, "seq": s, "line_sha256": sha(lines[s - 1])}
                             for r, s in use]}


SINGLE: Final = [("book", 2), ("readback", 3)]
LISTED: Final = [("book", 2), ("readback", 4)]


def evidence(lines: list[bytes], claims: list[dict[str, Any]], **over: Any) -> bytes:
    d: dict[str, Any] = {"schema": SPEC_SCHEMA, "run_id": RUN, "record_sha256": sha(join(lines)),
                         "host": SPEC_HOST, "practice_id": PRACTICE, "capabilities": claims,
                         "error_mappings": []}
    d.update(over)
    return dumps(d)


def load(lines: list[bytes], claims: list[dict[str, Any]], **over: Any) -> CapabilityEvidence:
    rec, data = join(lines), evidence(lines, claims, **over)
    return vbc_evidence.load_evidence(data, rec, trusted=TrustedRun(RUN, sha(rec), sha(data)),
                                      practice_id=PRACTICE, export_index={})


def refused(code: str, fn: Callable[[], object]) -> None:
    with pytest.raises(EvidenceRefused) as exc:
        fn()
    assert exc.value.code == code


def both(lines: list[bytes], cap3_roles: list[tuple[str, int]] = SINGLE
         ) -> list[dict[str, Any]]:
    return [claim(lines, CAP2, "CONFIRMED", SINGLE), claim(lines, CAP3, "CONFIRMED", cap3_roles)]


# ---- constants (plan 3.1, Q-2) -----------------------------------------------------------------


def test_k_00_exported_constants_equal_the_specification() -> None:
    assert vbc_evidence.MARKER_PATTERN.pattern == SPEC_MARKER_PATTERN
    assert vbc_probe.MARKER_PATTERN.pattern == SPEC_MARKER_PATTERN
    assert vbc_evidence.SEND_PARAM == SPEC_SEND_PARAM == vbc_probe.SEND_PARAM
    assert vbc_evidence.READ_FIELDS == SPEC_READ_FIELDS
    assert vbc_probe.NOTE_KEYS == SPEC_NOTE_KEYS
    # FORM_KEYS stays the three-key base form (plan 3.1); the marker key is separate
    assert vbc_evidence_run.FORM_KEYS == ("patientid", "departmentid", "appointmenttypeid")


def test_k_09_read_fields_disjoint_from_protected_and_binding_keys() -> None:
    protected = {*SPEC_ATTRS, "appointmentid", "appointmentstatus",
                 *vbc_probe.MASKED_ID_KEYS, *vbc_probe.REDACTED_KEYS}
    assert not set(vbc_evidence.READ_FIELDS) & protected
    assert SPEC_SEND_PARAM not in vbc_probe.REDACTED_KEYS  # privacy set kept separate (3.1)


def test_k_23_deferred_capabilities_is_an_empty_exported_frozenset() -> None:
    assert "DEFERRED_CAPABILITIES" in vbc_evidence.__all__
    deferred = vbc_evidence.DEFERRED_CAPABILITIES
    assert isinstance(deferred, frozenset) and not deferred


# ---- K-1 / K-3 CAP-2 positives -----------------------------------------------------------------


def test_k_01_cap2_positive_enables_send_only() -> None:
    ls = record(base_obs())
    ev = load(ls, [claim(ls, CAP2, "CONFIRMED", SINGLE)])
    caps = ev.capabilities()
    assert (caps.can_send_correlation, caps.can_read_correlation) == (True, False)
    assert caps.slot_ref_becomes_appointment_ref is False and caps.supports_hold is False


@pytest.mark.parametrize("note", ["absent", "tokenized"])
def test_k_03_cap2_does_not_need_an_echoed_marker(note: str) -> None:
    os_ = base_obs()
    row = os_[1]["body"][0]
    if note == "absent":
        row.pop(SPEC_SEND_PARAM)
    else:
        row[SPEC_SEND_PARAM] = "rtok:" + "d" * 32
    ls = record(os_)
    assert load(ls, [claim(ls, CAP2, "CONFIRMED", SINGLE)]).capabilities().can_send_correlation


# ---- K-2 CAP-2 one clause broken per case ------------------------------------------------------

Mut = Callable[[list[dict[str, Any]]], None]


def _set(path: Callable[[list[dict[str, Any]]], dict[str, Any]], key: str, value: Any) -> Mut:
    def mutate(os_: list[dict[str, Any]]) -> None:
        target = path(os_)
        if value is _POP:
            target.pop(key)
        else:
            target[key] = value
    return mutate


_POP: Final = object()


def _book(os_: list[dict[str, Any]]) -> dict[str, Any]:
    return os_[0]


def _book_row(os_: list[dict[str, Any]]) -> dict[str, Any]:
    row: dict[str, Any] = os_[0]["body"][0]
    return row


def _book_form(os_: list[dict[str, Any]]) -> dict[str, Any]:
    f: dict[str, Any] = os_[0]["request"]["form"]
    return f


def _read(os_: list[dict[str, Any]]) -> dict[str, Any]:
    return os_[1]


def _read_row(os_: list[dict[str, Any]]) -> dict[str, Any]:
    row: dict[str, Any] = os_[1]["body"][0]
    return row


def _two_rows(os_: list[dict[str, Any]]) -> None:
    os_[0]["body"] = [appt_row(), appt_row(OTHER)]


def _reuse(os_: list[dict[str, Any]]) -> None:
    os_.append(gobs("book", slot="1002", patient=P, frm=form(), status=409,
                    body={"error": "x"}))


def _transport(os_: list[dict[str, Any]]) -> None:
    os_[0].update(outcome="TRANSPORT_ERROR", status=None, body=None)


def _read_first(os_: list[dict[str, Any]]) -> None:
    os_[0], os_[1] = os_[1], os_[0]


CAP2_BROKEN: list[tuple[str, Mut, list[tuple[str, int]]]] = [
    ("book-409", _set(_book, "status", 409), SINGLE),
    ("book-transport-error", _transport, SINGLE),
    ("reply-two-rows", _two_rows, SINGLE),
    ("reply-empty-id", _set(_book_row, "appointmentid", ""), SINGLE),
    ("reply-cancelled", _set(_book_row, "appointmentstatus", "x"), SINGLE),
    *[(f"reply-{a}-empty", _set(_book_row, a, ""), SINGLE) for a in SPEC_ATTRS],
    *[(f"reply-{a}-missing", _set(_book_row, a, _POP), SINGLE) for a in SPEC_ATTRS],
    ("reply-other-patient", _set(_book_row, "patientid", P2), SINGLE),
    ("slot-not-id", _set(lambda os_: os_[0]["request"], "slot_id", "10/01"), SINGLE),
    ("no-marker", _set(_book_form, SPEC_SEND_PARAM, _POP), SINGLE),
    ("marker-prefix", _set(_book_form, SPEC_SEND_PARAM, "hfx-" + M[4:]), SINGLE),
    ("marker-23-hex", _set(_book_form, SPEC_SEND_PARAM, M[:-1]), SINGLE),
    ("marker-25-hex", _set(_book_form, SPEC_SEND_PARAM, M + "0"), SINGLE),
    ("marker-uppercase", _set(_book_form, SPEC_SEND_PARAM, M.upper()), SINGLE),
    ("marker-reused", _reuse, SINGLE),
    ("readback-500", _set(_read, "status", 500), SINGLE),
    ("readback-wrong-id", _set(_read, "request", {"slot_id": None, "appointment_id": OTHER,
                                                  "patient": None, "form": None}), SINGLE),
    ("readback-before-book", _read_first, [("book", 3), ("readback", 2)]),
    *[(f"readback-{a}-changed", _set(_read_row, a, "999" if a != "patientid" else P2), SINGLE)
      for a in SPEC_ATTRS],
    ("readback-cancelled", _set(_read_row, "appointmentstatus", "x"), SINGLE),
]


@pytest.mark.parametrize("label,mutate,roles", CAP2_BROKEN, ids=[c[0] for c in CAP2_BROKEN])
def test_k_02_cap2_each_clause_is_required(label: str, mutate: Mut,
                                          roles: list[tuple[str, int]]) -> None:
    os_ = base_obs()
    mutate(os_)
    ls = record(os_)
    refused("OBSERVATION", lambda: load(ls, [claim(ls, CAP2, "CONFIRMED", roles)]))


def test_k_02_cap2_non_string_marker_is_a_record_error() -> None:
    os_ = base_obs()
    os_[0]["request"]["form"][SPEC_SEND_PARAM] = 7
    ls = record(os_)
    refused("RECORD", lambda: load(ls, [claim(ls, CAP2, "CONFIRMED", SINGLE)]))


# ---- K-4 / K-5 CAP-3 positives -----------------------------------------------------------------


def test_k_04_cap3_positive_single_read() -> None:
    ls = record(base_obs())
    caps = load(ls, both(ls)).capabilities()
    assert (caps.can_send_correlation, caps.can_read_correlation) == (True, True)


def test_k_05_cap3_positive_patient_list_with_unrelated_tokenized_note() -> None:
    ls = record(base_obs())
    caps = load(ls, both(ls, LISTED)).capabilities()
    assert (caps.can_send_correlation, caps.can_read_correlation) == (True, True)


# ---- K-6..K-8, K-10..K-14 CAP-3 negatives ------------------------------------------------------


def _cap3_refused(os_: list[dict[str, Any]], roles: list[tuple[str, int]] = SINGLE) -> None:
    ls = record(os_)
    refused("OBSERVATION", lambda: load(ls, both(ls, roles)))


@pytest.mark.parametrize("status", [500, 404])
@pytest.mark.parametrize("path", ["single", "list"])
def test_k_06_cap3_needs_a_200_read(status: int, path: str) -> None:
    os_ = base_obs()
    os_[1 if path == "single" else 2]["status"] = status
    # CAP-2 still uses seq 3 for its read-back; for the list case it stays 200
    if path == "single":
        os_.append(gobs("read_appointment", appt=APPT, body=[appt_row()]))
        ls = record(os_)
        claims = [claim(ls, CAP2, "CONFIRMED", [("book", 2), ("readback", 5)]),
                  claim(ls, CAP3, "CONFIRMED", SINGLE)]
        refused("OBSERVATION", lambda: load(ls, claims))
    else:
        _cap3_refused(os_, LISTED)


def test_k_07_cap3_single_read_must_be_for_the_booked_id() -> None:
    os_ = base_obs()
    os_.append(gobs("read_appointment", appt=OTHER, body=[appt_row(bookingnote=M)]))
    ls = record(os_)
    claims = [claim(ls, CAP2, "CONFIRMED", SINGLE),
              claim(ls, CAP3, "CONFIRMED", [("book", 2), ("readback", 5)])]
    refused("OBSERVATION", lambda: load(ls, claims))


def test_k_08_cap3_list_must_be_for_the_booked_patient() -> None:
    os_ = base_obs()
    os_[2]["request"]["patient"] = P2
    _cap3_refused(os_, LISTED)


#: Ordinary echoed fields. `patientid` is excluded: it must equal the sent pseudonym, so it can
#: never also equal the marker in an otherwise valid booking.
ALIASES: Final = ("departmentid", "providerid", "appointmenttypeid", "date", "starttime",
                  "appointmentid")


@pytest.mark.parametrize("alias", ALIASES)
@pytest.mark.parametrize("path", ["single", "list"])
def test_k_10_cap3_ordinary_field_aliases_never_prove(alias: str, path: str) -> None:
    """The booking itself carries the marker value in an ordinary field that every read-back
    echoes (so CAP-2's binding and preservation hold), and no row has `bookingnote`: equality
    through any field other than READ_FIELDS must not prove CAP-3."""
    appt = M if alias == "appointmentid" else APPT
    over = {} if alias == "appointmentid" else {alias: M}
    os_ = [
        gobs("book", slot=SLOT, patient=P, frm=form(), body=[appt_row(appt, **over)]),
        gobs("read_appointment", appt=appt, body=[appt_row(appt, **over)]),
        gobs("list_patient_appointments", patient=P,
             body={"appointments": [appt_row(appt, **over)], "next": None}),
    ]
    ls = record(os_)
    # control: CAP-2 alone is valid on this record
    assert load(ls, [claim(ls, CAP2, "CONFIRMED", SINGLE)]).capabilities().can_send_correlation
    _cap3_refused(os_, SINGLE if path == "single" else LISTED)


@pytest.mark.parametrize("variant", ["absent", "other-marker", "notetext", "bookingnote2",
                                     "BookingNote"])
@pytest.mark.parametrize("path", ["single", "list"])
def test_k_11_cap3_absent_wrong_or_unrelated_field(variant: str, path: str) -> None:
    os_ = base_obs()
    idx, roles = (1, SINGLE) if path == "single" else (2, LISTED)
    rows = os_[idx]["body"] if path == "single" else os_[idx]["body"]["appointments"]
    target = rows[0] if path == "single" else rows[1]
    target.pop(SPEC_SEND_PARAM)
    if variant == "other-marker":
        target[SPEC_SEND_PARAM] = M2
    elif variant != "absent":
        target[variant] = M
    _cap3_refused(os_, roles)


@pytest.mark.parametrize("attr", [*SPEC_ATTRS, "appointmentstatus"])
@pytest.mark.parametrize("how", ["changed", "missing"])
def test_k_12_cap3_proof_row_must_preserve_the_booking(attr: str, how: str) -> None:
    os_ = base_obs()
    target = os_[2]["body"]["appointments"][1]
    if how == "missing":
        target.pop(attr)
    else:
        target[attr] = "x" if attr == "appointmentstatus" else (P2 if attr == "patientid"
                                                                  else "999")
    _cap3_refused(os_, LISTED)


def _single_proof_obs(mutate: Callable[[dict[str, Any]], None] | None) -> list[bytes]:
    """CAP-2 keeps its own valid read-back (seq 3, no note); CAP-3's single read is seq 5."""
    os_ = base_obs()
    os_[1]["body"][0].pop(SPEC_SEND_PARAM)
    proof = appt_row(bookingnote=M)
    if mutate is not None:
        mutate(proof)
    os_.append(gobs("read_appointment", appt=APPT, body=[proof]))
    return record(os_)


SINGLE5: Final = [("book", 2), ("readback", 5)]


def test_k_12s_single_read_positive_control() -> None:
    ls = _single_proof_obs(None)
    caps = load(ls, [claim(ls, CAP2, "CONFIRMED", SINGLE),
                     claim(ls, CAP3, "CONFIRMED", SINGLE5)]).capabilities()
    assert (caps.can_send_correlation, caps.can_read_correlation) == (True, True)


@pytest.mark.parametrize("attr", [*SPEC_ATTRS, "appointmentstatus"])
@pytest.mark.parametrize("how", ["changed", "missing"])
def test_k_12s_single_read_proof_row_must_preserve_the_booking(attr: str, how: str) -> None:
    def mutate(row: dict[str, Any]) -> None:
        if how == "missing":
            row.pop(attr)
        else:
            row[attr] = "x" if attr == "appointmentstatus" else (P2 if attr == "patientid"
                                                               else "999")

    ls = _single_proof_obs(mutate)
    # CAP-2 alone loads on this record: its own read-back (seq 3) is valid
    assert load(ls, [claim(ls, CAP2, "CONFIRMED", SINGLE)]).capabilities().can_send_correlation
    refused("OBSERVATION", lambda: load(ls, [claim(ls, CAP2, "CONFIRMED", SINGLE),
                                             claim(ls, CAP3, "CONFIRMED", SINGLE5)]))


def test_k_13_cap3_marker_only_on_another_appointment() -> None:
    os_ = base_obs()
    rows = os_[2]["body"]["appointments"]
    rows[1].pop(SPEC_SEND_PARAM)
    rows[0][SPEC_SEND_PARAM] = M
    _cap3_refused(os_, LISTED)


def test_k_13_cap3_marker_on_two_rows() -> None:
    os_ = base_obs()
    os_[2]["body"]["appointments"][0][SPEC_SEND_PARAM] = M
    _cap3_refused(os_, LISTED)


def test_k_13_cap3_marker_nested_in_another_row() -> None:
    os_ = base_obs()
    os_[2]["body"]["appointments"][0]["extra"] = {"deep": [M]}
    _cap3_refused(os_, LISTED)


def test_k_13_cap3_duplicate_booked_id_row_without_marker() -> None:
    os_ = base_obs()
    os_[2]["body"]["appointments"].append(appt_row())
    _cap3_refused(os_, LISTED)


@pytest.mark.parametrize("body", [
    [appt_row(bookingnote=M)],
    {"next": None},
    {"appointments": {"0": appt_row(bookingnote=M)}, "next": None},
    {"appointments": [appt_row(bookingnote=M), "row"], "next": None},
], ids=["list-body", "no-appointments", "appointments-not-list", "non-object-row"])
def test_k_14_cap3_malformed_list_wrapper(body: Any) -> None:
    os_ = base_obs()
    os_[2]["body"] = body
    _cap3_refused(os_, LISTED)


# ---- K-15 / K-16 prerequisite and order --------------------------------------------------------


def _second_booking(os_: list[dict[str, Any]]) -> None:
    os_.append(gobs("book", slot="1002", patient=P, frm=form(M2),
                    body=[appt_row("3002")]))
    os_.append(gobs("read_appointment", appt="3002", body=[appt_row("3002")]))


@pytest.mark.parametrize("cap2", ["absent", "not-confirmed", "not-probed", "other-book"])
def test_k_15_cap3_needs_a_confirmed_cap2_on_the_same_book(cap2: str) -> None:
    os_ = base_obs()
    _second_booking(os_)
    ls = record(os_)
    cap3 = claim(ls, CAP3, "CONFIRMED", SINGLE)
    claims = {"absent": [cap3],
              "not-confirmed": [claim(ls, CAP2, "NOT_CONFIRMED", [("book", 2)]), cap3],
              "not-probed": [claim(ls, CAP2, "NOT_PROBED"), cap3],
              "other-book": [claim(ls, CAP2, "CONFIRMED", [("book", 5), ("readback", 6)]),
                             cap3]}[cap2]
    refused("OBSERVATION", lambda: load(ls, claims))


@pytest.mark.parametrize("valid", [True, False])
def test_k_16_claim_order_never_changes_the_disposition(valid: bool) -> None:
    os_ = base_obs()
    if not valid:
        os_[0]["request"]["form"].pop(SPEC_SEND_PARAM)
    ls = record(os_)
    cap2, cap3 = both(ls)
    outcomes = []
    for order in ([cap2, cap3], [cap3, cap2]):
        try:
            caps = load(ls, order).capabilities()
            outcomes.append(("LOADED", caps.can_send_correlation, caps.can_read_correlation))
        except EvidenceRefused as exc:
            outcomes.append((exc.code, None, None))
    assert outcomes[0] == outcomes[1]
    assert outcomes[0] == (("LOADED", True, True) if valid else ("OBSERVATION", None, None))


# ---- K-17..K-20 result and role vocabulary (inherited CP-A 3.3/3.4) ---------------------------


@pytest.mark.parametrize("cap", [CAP2, CAP3])
@pytest.mark.parametrize("roles", [[], [("book", 2)], SINGLE], ids=["none", "book", "both"])
def test_k_17_not_confirmed_with_a_role_subset_loads_and_stays_off(
        cap: str, roles: list[tuple[str, int]]) -> None:
    ls = record(base_obs())
    ev = load(ls, [claim(ls, cap, "NOT_CONFIRMED", roles)])
    assert ev.proven(cap) is False
    caps = ev.capabilities()
    assert (caps.can_send_correlation, caps.can_read_correlation) == (False, False)


@pytest.mark.parametrize("cap", [CAP2, CAP3])
@pytest.mark.parametrize("result,roles", [
    ("NOT_CONFIRMED", [("list", 4)]),
    ("NOT_PROBED", [("book", 2)]),
    ("CONFIRMED", [("book", 2), ("book", 2)]),
    ("CONFIRMED", [("book", 2)]),
], ids=["nc-unknown-role", "np-with-ref", "duplicate-role", "confirmed-book-only"])
def test_k_18_role_errors(cap: str, result: str, roles: list[tuple[str, int]]) -> None:
    ls = record(base_obs())
    refused("ROLES", lambda: load(ls, [claim(ls, cap, result, roles)]))


@pytest.mark.parametrize("cap", [CAP2, CAP3])
def test_k_19_unknown_result_vocabulary(cap: str) -> None:
    ls = record(base_obs())
    refused("BAD_RESULT", lambda: load(ls, [claim(ls, cap, "PROBED", SINGLE)]))


@pytest.mark.parametrize("key", ["correlation_param", "correlation_field"])
def test_k_20_evidence_still_names_no_correlation_field(key: str) -> None:
    ls = record(base_obs())
    refused("MALFORMED", lambda: load(ls, both(ls), **{key: SPEC_SEND_PARAM}))


# ---- K-21..K-24 ------------------------------------------------------------------------------


def test_k_21_sound_fixture_proofs_load_with_both_flags_off() -> None:
    for roles in (SINGLE, LISTED):
        ls = record(base_obs(), mode="fixture")
        ev = load(ls, both(ls, roles))
        assert ev.mode == "fixture"
        caps = ev.capabilities()
        assert (caps.can_send_correlation, caps.can_read_correlation) == (False, False)


def test_k_22_direct_construction_reports_held_flags_but_never_hold() -> None:
    ev = CapabilityEvidence(run_id=RUN, practice_id=PRACTICE, mode="provider",
                            enabled=frozenset({"slot_ref_becomes_appointment_ref",
                                               "conflict_signal", CAP2, CAP3, "supports_hold"}),
                            mappings=())
    assert ev.capabilities() == Capabilities(True, True, True, "distinct", False)
    empty = CapabilityEvidence(run_id=RUN, practice_id=PRACTICE, mode="provider",
                               enabled=frozenset(), mappings=())
    assert empty.capabilities() == Capabilities(False, False, False, "generic", False)


def test_k_24_cap1_unchanged_with_a_marker_bearing_book_form() -> None:
    os_ = [gobs("book", slot=APPT, patient=P, frm=form(), body=[appt_row()]),
           gobs("read_appointment", appt=APPT, body=[appt_row()])]
    ls = record(os_)
    caps = load(ls, [claim(ls, "slot_ref_becomes_appointment_ref", "CONFIRMED",
                           SINGLE)]).capabilities()
    assert caps.slot_ref_becomes_appointment_ref is True
    assert (caps.can_send_correlation, caps.can_read_correlation) == (False, False)


# =============================================================================================
# Runner (K-25..K-29) and runner-side privacy (K-30)
# =============================================================================================

BASE_BODY: Final = f"patientid={r2.P1}&departmentid=D1&appointmenttypeid=AT2".encode()


def runner_for(tmp: Path, fake: r2.Fake, **over: Any) -> tuple[ProbeRunner, RunConfig]:
    c = r2.cfg(tmp, **over)
    client = httpx.Client(transport=httpx.MockTransport(fake))
    return ProbeRunner(r2._probe_cfg(c), client, ProvenanceLedger(c.ledger_path)), c


def probe(op: str = "op-1", slot: str = r2.SLOT, **over: Any) -> BookProbe:
    base: dict[str, Any] = dict(operation_id=op, department_id="D1", patient_id=r2.P1,
                                slot_id=slot, expected_start="12/21/2026 09:00",
                                provider_id="PR7", appointment_type_id="AT2",
                                expected_status="f")
    base.update(over)
    return BookProbe(**base)


def intent_lines(path: Path) -> list[dict[str, Any]]:
    return [x for x in (json.loads(ln) for ln in path.read_text().splitlines())
            if x["kind"] == "intent"]


def test_k_25_no_marker_put_and_intent_equal_the_basis(tmp_path: Path) -> None:
    fake = r2.Fake()
    runner, c = runner_for(tmp_path, fake)
    assert runner.book(probe()) == r2.SLOT
    puts = [r for r in fake.seen if r.method == "PUT"]
    assert [r.content for r in puts] == [BASE_BODY]
    assert puts[0].url.query == b""
    [intent] = intent_lines(c.ledger_path)
    assert "correlation_marker" not in intent
    assert set(intent) == {"kind", "operation_id", "host", "practice_id", "department_id",
                           "patient_id", "slot_id", "expected_start", "provider_id",
                           "appointment_type_id", "expected_status"}


def test_k_26_marker_is_sent_and_recorded_before_the_put(tmp_path: Path) -> None:
    fake = r2.Fake()
    runner, c = runner_for(tmp_path, fake)
    at_put: list[list[dict[str, Any]]] = []
    fake.on_put = lambda request: at_put.append(intent_lines(c.ledger_path))
    runner.book(probe(correlation_marker=M))
    # ledger step: the intent carries the marker before the PUT is sent
    assert [[i.get("correlation_marker") for i in snap] for snap in at_put] == [[M]]
    # PUT step: base form plus exactly the marker
    [put] = [r for r in fake.seen if r.method == "PUT"]
    assert put.content == BASE_BODY + f"&{SPEC_SEND_PARAM}={M}".encode()


@pytest.mark.parametrize("bad", ["hfx-" + M[4:], M[:-1], M + "0", M.upper(), "", 7, [M]],
                         ids=["prefix", "23", "25", "upper", "empty", "int", "list"])
def test_k_27_invalid_marker_refused_before_intent_and_request(tmp_path: Path, bad: Any) -> None:
    fake = r2.Fake()
    runner, c = runner_for(tmp_path, fake)
    with pytest.raises(ProbeRefused) as exc:
        runner.book(probe(correlation_marker=bad))
    assert exc.value.reason == "MARKER"
    assert not c.ledger_path.exists() and fake.seen == []


def _intent(**over: Any) -> str:
    entry: dict[str, Any] = {"kind": "intent", "operation_id": "old", "host": SPEC_HOST,
                             "practice_id": r2.PRACTICE, "department_id": "D1",
                             "patient_id": r2.P1, "slot_id": "S-OLD",
                             "expected_start": "12/21/2026 09:00", "provider_id": "PR7",
                             "appointment_type_id": "AT2", "expected_status": "f"}
    entry.update(over)
    return json.dumps(entry, sort_keys=True)


def _result() -> str:
    return json.dumps({"kind": "result", "operation_id": "old", "appointment_id": "S-OLD",
                       "outcome": "BOOKED"}, sort_keys=True)


@pytest.mark.parametrize("value,readable", [
    (_POP, True), (M, True), (None, False), (5, False), ("hfk-short", False),
], ids=["absent", "valid", "null", "int", "bad-format"])
def test_k_28_ledger_marker_field_is_optional_but_strict(tmp_path: Path, value: Any,
                                                        readable: bool) -> None:
    fake = r2.Fake()
    runner, c = runner_for(tmp_path, fake)
    over = {} if value is _POP else {"correlation_marker": value}
    c.ledger_path.write_text(_intent(**over) + "\n" + _result() + "\n")
    if readable:
        found = ProvenanceLedger(c.ledger_path).find("old")
        assert found is not None
        assert found[0].correlation_marker == (None if value is _POP else value)
        assert runner.book(probe("new", slot="S-NEW")) == "S-NEW"
    else:
        with pytest.raises(ProbeRefused) as exc:
            runner.book(probe("new", slot="S-NEW"))
        assert exc.value.reason == "LEDGER"
        assert [r for r in fake.seen if r.method == "PUT"] == []


def test_k_29_cancel_of_a_marker_booking_behaves_as_a_plain_one(tmp_path: Path) -> None:
    fake = r2.Fake()
    runner, c = runner_for(tmp_path, fake)
    runner.book(probe(correlation_marker=M))
    runner.cancel("op-1")
    assert ProvenanceLedger(c.ledger_path).cancel_state("op-1") == "CANCELLED"


#: The complete note privacy value table (plan 3.5): every JSON type, case-varied keys, nesting
#: in objects and in lists. (row index, path to the note inside the row, original value)
NOTE_TABLE: Final[list[tuple[int, tuple[Any, ...], Any]]] = [
    (0, ("bookingnote",), CANARY),
    (1, ("BookingNote",), CANARY),
    (1, ("nested", "BOOKINGNOTE"), CANARY),
    (2, ("bookingnote",), 12345),
    (3, ("bookingnote",), {"text": CANARY}),
    (4, ("bookingnote",), True),
    (5, ("bookingnote",), None),
    (6, ("bookingnote",), [CANARY, {"t": CANARY}]),
    (7, ("items", 0, "bookingNote"), CANARY),
]


def test_k_29r_open_marker_intent_reconciles_after_reload_without_a_note_echo(
        tmp_path: Path) -> None:
    """Recovery is marker-agnostic: an open intent carrying a valid marker, reloaded from the
    ledger, reconciles against a matching booking whose read-back has no note."""
    fake = r2.Fake()
    fake.appointments["S-M"] = [r2.row("S-M")]  # matching booking, no bookingnote
    c = r2.cfg(tmp_path, slot_ref_becomes_appointment_ref=True)
    c.ledger_path.write_text(_intent(operation_id="m", slot_id="S-M",
                                     correlation_marker=M) + "\n")
    runner = ProbeRunner(r2._probe_cfg(c), httpx.Client(transport=httpx.MockTransport(fake)),
                         ProvenanceLedger(c.ledger_path))  # fresh process view (reload)
    assert runner.reconcile_open() == 1
    assert ProvenanceLedger(c.ledger_path).outcome("m") == "RECONCILED"
    assert runner.book(probe("next", slot="S-N")) == "S-N"


def test_k_29r_result_unknown_marker_intent_still_holds(tmp_path: Path) -> None:
    fake = r2.Fake()
    c = r2.cfg(tmp_path, slot_ref_becomes_appointment_ref=True)
    c.ledger_path.write_text(
        _intent(operation_id="u", slot_id="S-U", correlation_marker=M) + "\n"
        + json.dumps({"kind": "result", "operation_id": "u", "appointment_id": None,
                      "outcome": "RESULT_UNKNOWN"}, sort_keys=True) + "\n")
    runner = ProbeRunner(r2._probe_cfg(c), httpx.Client(transport=httpx.MockTransport(fake)),
                         ProvenanceLedger(c.ledger_path))
    # the marker field is readable (not a malformed ledger) ...
    found = ProvenanceLedger(c.ledger_path).find("u")
    assert found is not None and found[0].correlation_marker == M
    # ... and the inherited hold is unchanged
    with pytest.raises(ProbeRefused) as exc:
        runner.book(probe("next", slot="S-N"))
    assert exc.value.reason == "UNRECONCILED"
    assert [r for r in fake.seen if r.method == "PUT"] == []


def _note_rows(patient: str = r2.P1) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = [{**r2.row(f"A-{i + 1}", patient)} for i in range(8)]
    for index, path, value in NOTE_TABLE:
        target: Any = rows[index]
        for step in path[:-1]:
            if isinstance(step, int):
                target = target[step]
            else:
                target = target.setdefault(step, [{}] if step == "items" else {})
        target[path[-1]] = copy.deepcopy(value)
    return rows


def _at(row: Any, path: tuple[Any, ...]) -> Any:
    for step in path:
        row = row[step]
    return row


def test_k_30_standalone_runner_record_redacts_every_note_value(tmp_path: Path) -> None:
    fake = r2.Fake()
    fake.appointments["A-1"] = [_note_rows()[0]]
    fake.pages = lambda request: {"appointments": _note_rows(), "next": None}
    runner, c = runner_for(tmp_path, fake)
    runner.read_appointment("A-1")
    runner.list_patient_appointments(r2.P1, r2.START, r2.START)
    text = c.runner_record_path.read_text()
    assert CANARY not in text and "12345" not in text
    single, listed = (json.loads(line)["body"] for line in text.splitlines())
    assert single[0]["bookingnote"] == SPEC_REDACTED
    rows = listed["appointments"]
    for index, path, _ in NOTE_TABLE:
        assert _at(rows[index], path) == SPEC_REDACTED, (index, path)


# =============================================================================================
# Producer (K-31..K-36 privacy, K-40..K-49b step entry) and builder (K-50..K-55)
# =============================================================================================


@pytest.fixture(autouse=True)
def known_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the 32-byte run key is fixed; every other size keeps real entropy, so the default
    marker generator (`token_hex(12)`) and run ids stay random (Codex K-RED-1)."""
    monkeypatch.setattr("haloflow.m05.vbc_evidence_run.secrets.token_bytes",
                        lambda n=None: r2.KEY if n == 32 else os.urandom(n or 32))


def markers(*values: str) -> Callable[[], str]:
    it: Iterator[str] = iter(values)
    return lambda: next(it)


def go(config: RunConfig, data: bytes, fake: r2.Fake | None = None,
       source: Callable[[], str] | None = None) -> r2.Result:
    out, err = io.StringIO(), io.StringIO()
    kwargs: dict[str, Any] = {}
    if source is not None:
        kwargs["marker_source"] = source
    code = run(config, data, transport=httpx.MockTransport(fake or r2.Fake()), stdout=out,
               stderr=err, **kwargs)
    rec = config.record_path.read_bytes() if config.record_path.exists() else b""
    first = out.getvalue().splitlines()[:1]
    run_id = first[0].split(" ", 1)[1] if first and first[0].startswith("RUN_ID ") else ""
    return r2.Result(code, out.getvalue(), err.getvalue(), rec, run_id)


def cbook(op: str = "op-1", slot: str = r2.SLOT, **over: Any) -> dict[str, object]:
    return {**r2.book_step(op, slot), "correlate": True, **over}


def echo_fake(marker: str = M, extra_rows: list[dict[str, Any]] | None = None) -> r2.Fake:
    """Books normally; single read-back and patient list echo `marker` under bookingnote."""
    fake = r2.Fake()

    def override(request: httpx.Request) -> httpx.Response | None:
        parts = request.url.path.split("/")[3:]
        if request.method == "GET" and parts == ["appointments", r2.SLOT]:
            return httpx.Response(200, json=[{**r2.row(r2.SLOT), "bookingnote": marker}])
        if request.method == "GET" and parts[:1] == ["patients"] and parts[2:] == ["appointments"]:
            rows = [*(extra_rows or []), {**r2.row(r2.SLOT), "bookingnote": marker}]
            return httpx.Response(200, json={"appointments": rows, "next": None})
        return None

    fake.override = override
    return fake


LIST_STEP: Final = {"op": "list_patient_appointments", "patient_id": r2.P1,
                    "start_date": "2026-12-21", "end_date": "2026-12-21"}


def correlated_run(tmp: Path, fake: r2.Fake | None = None) -> r2.Result:
    return go(r2.cfg(tmp), r2.steps(cbook(), {"op": "read_appointment",
                                             "appointment_id": {"result_of": 0}}, LIST_STEP),
              fake or echo_fake(extra_rows=[{**r2.row("A-9"), "bookingnote": CANARY},
                                            {**r2.row("A-8"), "bookingnote": UNISSUED}]),
              markers(M))


def test_k_31_typed_record_keeps_only_the_issued_marker(tmp_path: Path) -> None:
    res = correlated_run(tmp_path)
    assert res.code == 0, res.err
    book, single, listed = res.obs
    assert single["body"][0]["bookingnote"] == M
    rows = listed["body"]["appointments"]
    assert rows[0]["bookingnote"] == r2.rtok(CANARY)
    assert rows[1]["bookingnote"] == r2.rtok(UNISSUED)
    assert rows[2]["bookingnote"] == M
    runner_text = (tmp_path / "runner.jsonl").read_text()
    for text in (res.record.decode(), runner_text, res.out, res.err):
        assert CANARY not in text
    assert M not in runner_text and UNISSUED not in runner_text


def test_k_32_issued_marker_under_a_case_variant_is_tokenized(tmp_path: Path) -> None:
    fake = r2.Fake()
    fake.override = lambda request: (
        httpx.Response(200, json=[{**r2.row(r2.SLOT), "BookingNote": M}])
        if request.method == "GET" else None)
    res = go(r2.cfg(tmp_path), r2.steps(cbook(), {"op": "read_appointment",
                                                 "appointment_id": {"result_of": 0}}),
             fake, markers(M))
    assert res.code == 0, res.err
    assert res.obs[1]["body"][0]["BookingNote"] == r2.rtok(M)


def test_k_33_request_form_records_the_issued_marker_verbatim(tmp_path: Path) -> None:
    res = correlated_run(tmp_path)
    assert res.obs[0]["request"]["form"] == {"patientid": r2.ptok(r2.P1), "departmentid": "D1",
                                             "appointmenttypeid": "AT2",
                                             SPEC_SEND_PARAM: M}


def test_k_34_every_note_value_is_tokenized_in_the_typed_record(tmp_path: Path) -> None:
    fake = r2.Fake()
    fake.pages = lambda request: {"appointments": _note_rows(), "next": None}
    res = go(r2.cfg(tmp_path), r2.steps(LIST_STEP), fake)  # marker-free execution
    assert res.code == 0, res.err
    rows = res.obs[0]["body"]["appointments"]
    for index, path, value in NOTE_TABLE:
        assert _at(rows[index], path) == r2.rtok(value), (index, path)
    runner_rows = json.loads((tmp_path / "runner.jsonl").read_text().splitlines()[0])["body"]
    for index, path, _ in NOTE_TABLE:
        assert _at(runner_rows["appointments"][index], path) == SPEC_REDACTED
    for text in (res.record.decode(), (tmp_path / "runner.jsonl").read_text(), res.out, res.err):
        assert CANARY not in text


def test_k_35_note_free_no_marker_run_is_unchanged(tmp_path: Path) -> None:
    fake = r2.Fake()
    res = go(r2.cfg(tmp_path), r2.steps(r2.book_step()), fake)
    assert res.code == 0, res.err
    assert res.obs[0]["request"]["form"] == {"patientid": r2.ptok(r2.P1), "departmentid": "D1",
                                             "appointmenttypeid": "AT2"}
    assert [r.content for r in fake.seen if r.method == "PUT"] == [BASE_BODY]
    assert "correlation_marker" not in intent_lines(tmp_path / "ledger.jsonl")[0]


#: Exact output digests of a note-free, no-marker run (book, read-back, patient list) with a
#: controlled run id, captured at the basis 76fe52b (the CP-A2 accepted bytes). The green must
#: reproduce them byte for byte for correlate absent AND false (plan 3.2, K-35).
GOLDEN_NO_MARKER: Final = {
    "requests": "9bc635b23d1759f6bdbde3057491b10770b0953019809d7e9354d89095082d93",
    "ledger": "b491eb5fd4fdeed0fc211ff228c11a04e93e40f3474207262989807b25fe9b26",
    "record": "681f66fa4ea2e8cb751e2b3dae5fee7517df6488e42d162b6c1abe46a45f67e7",
    "runner": "19f7c3bb84df943be550a65997a58136a7b6aad709bdfe95cc1925914f25b772",
    "stdout": "d4747722d3d6c538d8a38de2830bf8f375d1b53d9900aea420a6fad2b1c4b02b",
}


def _golden_outputs(tmp: Path, monkeypatch: pytest.MonkeyPatch,
                    step: dict[str, object]) -> dict[str, str]:
    real_hex = vbc_evidence_run.secrets.token_hex
    monkeypatch.setattr("haloflow.m05.vbc_evidence_run.secrets.token_hex",
                        lambda n=None: "5" * 32 if n == 16 else real_hex(n))
    fake = r2.Fake()
    c = r2.cfg(tmp)
    res = go(c, r2.steps(step, {"op": "read_appointment", "appointment_id": {"result_of": 0}},
                         LIST_STEP), fake)
    assert res.code == 0, res.err
    assert res.run_id == "5" * 32
    requests = b"".join(r.method.encode() + b" " + bytes(r.url.raw_path) + b"\n" + r.content
                        + b"\n" for r in fake.seen)
    return {"requests": sha(requests), "ledger": sha(c.ledger_path.read_bytes()),
            "record": sha(res.record), "runner": sha(c.runner_record_path.read_bytes()),
            "stdout": sha(res.out.encode())}


@pytest.mark.parametrize("correlate", [_POP, False], ids=["absent", "false"])
def test_k_35b_no_marker_outputs_equal_the_basis_bytes(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, correlate: Any) -> None:
    step = r2.book_step()
    if correlate is not _POP:
        step["correlate"] = correlate
    assert _golden_outputs(tmp_path, monkeypatch, step) == GOLDEN_NO_MARKER


def test_k_36_no_marker_run_still_protects_notes(tmp_path: Path) -> None:
    fake = r2.Fake()
    fake.appointments["A-1"] = [_note_rows()[0]]
    fake.pages = lambda request: {"appointments": _note_rows(), "next": None}
    res = go(r2.cfg(tmp_path), r2.steps(r2.read_step("A-1"), LIST_STEP), fake)
    assert res.code == 0, res.err
    assert res.obs[0]["body"][0]["bookingnote"] == r2.rtok(CANARY)
    runner_text = (tmp_path / "runner.jsonl").read_text()
    for text in (res.record.decode(), runner_text, res.out, res.err):
        assert CANARY not in text


# ---- K-40..K-49b step entry ------------------------------------------------------------------


@pytest.mark.parametrize("value,accepted", [
    (_POP, True), (False, True), (True, True), (None, False), (0, False), (1, False),
    ("true", False)], ids=["absent", "false", "true", "null", "zero", "one", "string"])
def test_k_40_correlate_step_semantics(tmp_path: Path, value: Any, accepted: bool) -> None:
    step = r2.book_step()
    if value is not _POP:
        step["correlate"] = value
    fake = r2.Fake()
    res = go(r2.cfg(tmp_path), r2.steps(step), fake, markers(M) if value is True else None)
    if accepted:
        assert res.code == 0, res.err
        sent = fake.seen[-1].content
        assert (f"{SPEC_SEND_PARAM}=".encode() in sent) is (value is True)
    else:
        assert res.code == 2 and "refused: STEPS" in res.err
        assert fake.seen == []


@pytest.mark.parametrize("step", [
    {**r2.read_step("A-1"), "correlate": True},
    {**r2.book_step(), SPEC_SEND_PARAM: M},
    {**r2.book_step(), "marker": M},
    {**r2.book_step(), "correlation_marker": M},
    {**r2.book_step(), "correlate": True, "correlation_marker": M},
], ids=["non-book", "bookingnote-key", "marker-key", "correlation_marker-key", "both"])
def test_k_40_operator_cannot_supply_a_marker(tmp_path: Path, step: dict[str, object]) -> None:
    fake = r2.Fake()
    res = go(r2.cfg(tmp_path), r2.steps(step), fake, markers(M))
    assert res.code == 2 and "refused: STEPS" in res.err
    assert fake.seen == []


def test_k_41_generated_marker_reaches_put_and_record(tmp_path: Path) -> None:
    fake = r2.Fake()
    res = go(r2.cfg(tmp_path), r2.steps(cbook()), fake, markers(M))
    assert res.code == 0, res.err
    assert fake.seen[-1].content == BASE_BODY + f"&{SPEC_SEND_PARAM}={M}".encode()
    assert res.obs[0]["request"]["form"][SPEC_SEND_PARAM] == M
    assert [ln.split(" ")[0] for ln in res.out.splitlines()] == ["RUN_ID", "RECORD_SHA256"]


def test_k_41_default_source_generates_pattern_markers(tmp_path: Path) -> None:
    fake = r2.Fake()
    res = go(r2.cfg(tmp_path), r2.steps(cbook(), cbook("op-2", slot="S-101")), fake)
    assert res.code == 0, res.err
    sent = [res.obs[i]["request"]["form"][SPEC_SEND_PARAM] for i in (0, 1)]
    assert all(re.fullmatch(SPEC_MARKER_PATTERN, s) for s in sent) and sent[0] != sent[1]


def _no_intent(c: RunConfig, op: str) -> None:
    if c.ledger_path.exists():
        assert ProvenanceLedger(c.ledger_path).find(op) is None


def _restart_plain(c: RunConfig, slot: str = "S-777") -> None:
    """K-48: a later run on the same ledger is not held by the refused step."""
    runner = ProbeRunner(r2._probe_cfg(c), httpx.Client(transport=httpx.MockTransport(r2.Fake())),
                         ProvenanceLedger(c.ledger_path))
    assert runner.book(probe("again", slot=slot)) == slot


def test_k_42_forced_marker_reuse_refused_before_intent(tmp_path: Path) -> None:
    fake = r2.Fake()
    c = r2.cfg(tmp_path)
    res = go(c, r2.steps(cbook(), cbook("op-2", slot="S-101")), fake, markers(M, M))
    assert res.code == 2 and "refused: MARKER_REUSE" in res.err
    assert [r.method for r in fake.seen].count("PUT") == 1
    _no_intent(c, "op-2")
    assert sum(1 for x in res.lines if x["kind"] == "run_end") == 1
    _restart_plain(c)


@pytest.mark.parametrize("allow_id", ["hfk", "aaaa"])
def test_k_43_marker_containing_an_allowlisted_id(tmp_path: Path, allow_id: str) -> None:
    fake = r2.Fake()
    c = r2.cfg(tmp_path, patient_allowlist=frozenset({r2.P1, allow_id}))
    res = go(c, r2.steps(cbook()), fake, markers("hfk-" + "a" * 24))
    assert res.code == 2 and "refused: COLLISION" in res.err
    _no_intent(c, "op-1")
    assert [r for r in fake.seen if r.method == "PUT"] == []
    assert sum(1 for x in res.lines if x["kind"] == "run_end") == 1
    _restart_plain(c)


@pytest.mark.parametrize("bad", ["hfk-short", "HFK-0123456789ABCDEF01234567", M + "0", "", 7,
                                 None, [M]],
                         ids=["short", "upper", "25-hex", "empty", "int", "none", "list"])
def test_k_44_producer_refuses_a_malformed_generated_marker(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: Any) -> None:
    """The producer's own format check (3.3 step 2), before the runner is called: the runner's
    MARKER refusal must not be what stops it (book is never called)."""
    calls: list[BookProbe] = []
    original_book = ProbeRunner.book

    def book(self: ProbeRunner, probe_: BookProbe) -> str:
        calls.append(probe_)
        return original_book(self, probe_)

    monkeypatch.setattr(ProbeRunner, "book", book)
    fake = r2.Fake()
    c = r2.cfg(tmp_path)
    res = go(c, r2.steps(cbook()), fake, lambda: bad)
    assert res.code == 2 and "refused: MARKER" in res.err
    assert "MARKER_REUSE" not in res.err
    assert calls == []
    _no_intent(c, "op-1")
    assert fake.seen == []
    assert sum(1 for x in res.lines if x["kind"] == "run_end") == 1
    monkeypatch.setattr(ProbeRunner, "book", original_book)
    _restart_plain(c)


@pytest.mark.parametrize("allow_id", ["note", "king", "book", "bookingnote"])
def test_k_43a_send_param_key_containing_an_allowlisted_id(tmp_path: Path, allow_id: str) -> None:
    fake = r2.Fake()
    c = r2.cfg(tmp_path, patient_allowlist=frozenset({r2.P1, allow_id}))
    res = go(c, r2.steps(cbook()), fake, markers(M))
    assert res.code == 2 and "refused: COLLISION" in res.err
    _no_intent(c, "op-1")  # ledger step
    assert [r for r in fake.seen if r.method == "PUT"] == []  # transport step
    assert sum(1 for x in res.lines if x["kind"] == "run_end") == 1


@pytest.mark.parametrize("allow_id", ["note", "king", "book", "bookingnote"])
def test_k_48b_restart_with_a_plain_book_after_a_key_collision(tmp_path: Path,
                                                             allow_id: str) -> None:
    c = r2.cfg(tmp_path, patient_allowlist=frozenset({r2.P1, allow_id}))
    first = go(c, r2.steps(cbook()), r2.Fake(), markers(M))
    assert "refused: COLLISION" in first.err
    c2 = dataclasses.replace(c, record_path=tmp_path / "record2.jsonl")
    fake = r2.Fake()
    second = go(c2, r2.steps(r2.book_step("op-2")), fake)
    assert second.code == 0, second.err
    assert [r.method for r in fake.seen].count("PUT") == 1


def test_k_43b_inherited_static_collision_with_correlate(tmp_path: Path) -> None:
    fake = r2.Fake()
    c = r2.cfg(tmp_path, patient_allowlist=frozenset({r2.P1, "D1"}))
    res = go(c, r2.steps(cbook()), fake, markers(M))
    assert res.code == 2 and "refused: COLLISION" in res.err
    _no_intent(c, "op-1")
    assert fake.seen == []


def test_k_43c_safe_statics_admit_and_send_the_exact_prospective_form(tmp_path: Path) -> None:
    fake = r2.Fake()
    c = r2.cfg(tmp_path, patient_allowlist=frozenset({r2.P1, "PTA1X9Q"}))
    res = go(c, r2.steps(cbook()), fake, markers(M))
    assert res.code == 0, res.err
    [put] = [r for r in fake.seen if r.method == "PUT"]
    keys = [k for k, _ in httpx.QueryParams(put.content.decode()).multi_items()]
    assert keys == [*vbc_evidence_run.FORM_KEYS, SPEC_SEND_PARAM]


def test_k_43d_instrumented_runner_change_after_checks_still_holds(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    original_put = ProbeRunner._put

    def put(self: ProbeRunner, url: str, data: dict[str, str] | None = None) -> httpx.Response:
        return original_put(self, url, data={**(data or {}), "zz" + r2.P2: "x"})

    monkeypatch.setattr(ProbeRunner, "_put", put)
    fake = r2.Fake()
    c = r2.cfg(tmp_path)
    res = go(c, r2.steps(cbook()), fake, markers(M))
    assert res.code == 2 and "refused: COLLISION" in res.err
    assert [r for r in fake.seen if r.method == "PUT"] == []
    assert [x.operation_id for x in ProvenanceLedger(c.ledger_path).open_records()] == ["op-1"]


def w_put_marker(run_id: str, practice: str = r2.PRACTICE) -> int:
    wide, pseudo = "X" * 64, "ptok:" + "0" * 32
    shape = {"kind": "observation", "v": 1, "run_id": run_id, "seq": 99999, "operation": "book",
             "host": SPEC_HOST, "practice_id": practice,
             "request": {"slot_id": wide, "appointment_id": None, "patient": pseudo,
                         "form": {"patientid": pseudo, "departmentid": wide,
                                  "appointmenttypeid": wide, SPEC_SEND_PARAM: "hfk-" + "0" * 24}},
             "outcome": "TRANSPORT_ERROR", "status": None, "body": None}
    return len(r2.canon(shape)) + 1


def test_k_45_marker_reserve_is_larger_than_the_plain_reserve() -> None:
    rid = "0" * 32
    assert w_put_marker(rid) - r2.w_put(rid) == len(f',"{SPEC_SEND_PARAM}":"' + "h" * 28 + '"')


def _padded(tmp: Path, name: str, target: int, then: list[dict[str, object]],
            source: Callable[[], str], **kw: Any) -> tuple[r2.Result, RunConfig, r2.PadFake]:
    """r2.padded_run with a marker source: run() is patched to receive it."""
    original = vbc_evidence_run.run

    def sourced(*args: Any, **kwargs: Any) -> int:
        kwargs.setdefault("marker_source", source)
        return original(*args, **kwargs)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(r2, "run", sourced)
        return r2.padded_run(tmp, name, target, then, **kw)


@pytest.mark.parametrize("practice", [r2.PRACTICE, "1959" * 16], ids=["configured", "max-width"])
def test_k_45_admission_with_marker_exact_and_one_byte_short(tmp_path: Path,
                                                             practice: str) -> None:
    over = {"practice_id": practice, "preview_practice_id": practice}
    probe_dir = tmp_path / "probe"
    probe_dir.mkdir()
    rid = r2.go(r2.cfg(probe_dir, **over), r2.steps()).run_id
    for name, delta, admitted in (("exact", 0, True), ("short", 1, False)):
        target = SPEC_RECORD_BYTES - r2.footer_max(rid) - w_put_marker(rid, practice) + delta

        def big_reply(fake: r2.PadFake) -> None:
            fake.book_replies.append(lambda r: httpx.Response(
                200, json=[{**r2.row("S-200"), "pad": "y" * 2000}]))

        res, c, fake = _padded(tmp_path, name, target, [cbook("op-n", slot="S-200")],
                               markers(M), config_over=over, fake_setup=big_reply)
        puts = [r for r in fake.seen if r.method == "PUT"]
        assert len(res.record) <= SPEC_RECORD_BYTES
        assert res.code == 2 and "refused: RECORD_BOUND" in res.err
        if admitted:
            assert len(puts) == 1 and SPEC_SEND_PARAM.encode() in puts[0].content
            assert ProvenanceLedger(c.ledger_path).outcome("op-n") == "BOOKED"
        else:
            assert puts == []
            _no_intent(c, "op-n")
            _restart_plain(c)


def test_k_45_admission_with_marker_by_lines(tmp_path: Path) -> None:
    for count, admitted in ((9997, True), (9998, False)):
        d = tmp_path / str(count)
        d.mkdir()
        c = r2.cfg(d, slot_ref_becomes_appointment_ref=True)
        r2.seed_many(c.ledger_path, count)
        fake = r2.Fake()
        for i in range(count):
            fake.appointments[f"S-{i}"] = [r2.row(f"S-{i}")]
        res = go(c, r2.steps({"op": "reconcile"}, cbook("op-n", slot="S-X")), fake, markers(M))
        puts = [r for r in fake.seen if r.method == "PUT"]
        if admitted:
            assert res.code == 0, res.err
            assert len(puts) == 1
        else:
            assert res.code == 2 and "refused: RECORD_BOUND" in res.err
            assert puts == [] and ProvenanceLedger(c.ledger_path).find("op-n") is None


def test_k_46_lost_reply_after_exact_marker_admission(tmp_path: Path) -> None:
    rid = r2.go(r2.cfg(tmp_path), r2.steps()).run_id
    target = SPEC_RECORD_BYTES - r2.footer_max(rid) - w_put_marker(rid)

    def setup(fake: r2.PadFake) -> None:
        def lost(request: httpx.Request) -> httpx.Response | None:
            if request.method == "PUT":
                raise httpx.ReadTimeout("synthetic", request=request)
            return None
        fake.override = lost

    res, c, fake = _padded(tmp_path, "k46", target, [cbook()], markers(M), fake_setup=setup)
    assert res.code == 2 and "refused: RESULT_UNKNOWN" in res.err
    assert (res.obs[-1]["operation"], res.obs[-1]["outcome"]) == ("book", "TRANSPORT_ERROR")
    assert res.obs[-1]["request"]["form"][SPEC_SEND_PARAM] == M
    assert ProvenanceLedger(c.ledger_path).outcome("op-1") == "RESULT_UNKNOWN"
    assert len(res.record) <= SPEC_RECORD_BYTES


def test_k_47_internal_reconcile_read_keeps_the_marker_reservation(tmp_path: Path) -> None:
    rid = r2.go(r2.cfg(tmp_path), r2.steps()).run_id
    get_fb = r2.fallback(rid, 3, "read_appointment", {**r2.GET_A1, "appointment_id": "S-1"})
    for name, delta, get_sent in (("exact", 0, True), ("short", 1, False)):
        target = SPEC_RECORD_BYTES - r2.footer_max(rid) - w_put_marker(rid) - get_fb + delta
        res, c, fake = _padded(
            tmp_path, "k47" + name, target, [cbook("new", slot="S-2")], markers(M),
            config_over={"slot_ref_becomes_appointment_ref": True},
            seed_fn=lambda c: r2.seed(c.ledger_path, "prior", "S-1"),
            fake_setup=lambda f: f.appointments.__setitem__("S-1", [r2.row("S-1")]))
        gets = [r for r in fake.seen if r.method == "GET" and r.url.path.endswith("/S-1")]
        assert res.code == 2 and "refused: RECORD_BOUND" in res.err
        assert bool(gets) is get_sent
        assert [r for r in fake.seen if r.method == "PUT"] == []
        _no_intent(c, "new")


def test_k_49_no_marker_exact_admission_unchanged(tmp_path: Path) -> None:
    rid = r2.go(r2.cfg(tmp_path), r2.steps()).run_id
    target = SPEC_RECORD_BYTES - r2.footer_max(rid) - r2.w_put(rid)

    def big_reply(fake: r2.PadFake) -> None:
        fake.book_replies.append(lambda r: httpx.Response(
            200, json=[{**r2.row("S-200"), "pad": "y" * 2000}]))

    res, c, fake = r2.padded_run(tmp_path, "k49", target, [r2.book_step("op-n", slot="S-200")],
                                 fake_setup=big_reply)
    assert [r.method for r in fake.seen].count("PUT") == 1
    assert ProvenanceLedger(c.ledger_path).outcome("op-n") == "BOOKED"


@pytest.mark.parametrize("allow_id", ["note", "king", "book", "bookingnote"])
@pytest.mark.parametrize("correlate", [_POP, False], ids=["absent", "false"])
def test_k_49b_no_marker_run_ignores_the_unused_send_param(tmp_path: Path, allow_id: str,
                                                          correlate: Any) -> None:
    step = r2.book_step()
    if correlate is not _POP:
        step["correlate"] = correlate
    fake = r2.Fake()
    c = r2.cfg(tmp_path, patient_allowlist=frozenset({r2.P1, allow_id}))
    res = go(c, r2.steps(step), fake)
    assert res.code == 0, res.err
    [put] = [r for r in fake.seen if r.method == "PUT"]
    assert put.content == BASE_BODY and put.url.query == b""
    assert ProvenanceLedger(c.ledger_path).outcome("op-1") == "BOOKED"


# ---- K-50..K-55 builder and integration --------------------------------------------------------


def build_claims(*caps: tuple[str, dict[str, int]]) -> dict[str, object]:
    return {"capabilities": [{"capability": n, "result": "CONFIRMED", "limits": "t",
                              "observations": [{"role": r, "seq": s} for r, s in roles.items()]}
                             for n, roles in caps],
            "error_mappings": []}


def built_flags(res: r2.Result, built: r2.Result) -> tuple[bool, bool]:
    ev = vbc_evidence.load_evidence(
        built.record, res.record,
        trusted=TrustedRun(res.run_id, sha(res.record), sha(built.record)),
        practice_id=r2.PRACTICE, export_index={})
    assert ev.mode == "fixture"
    caps = ev.capabilities()
    return caps.can_send_correlation, caps.can_read_correlation


@pytest.mark.parametrize("readback", [3, 4], ids=["single", "list"])
def test_k_50_51_builder_publishes_fixture_correlation_proofs_disabled(
        tmp_path: Path, readback: int) -> None:
    res = correlated_run(tmp_path)
    assert res.code == 0, res.err
    built = r2.do_build(tmp_path, res, build_claims((CAP2, {"book": 2, "readback": 3}),
                                                    (CAP3, {"book": 2, "readback": readback})))
    assert built.code == 0, built.err
    assert built_flags(res, built) == (False, False)


def _rewrite(tmp: Path, res: r2.Result, seq: int, edit: Callable[[dict[str, Any]], None]
             ) -> r2.Result:
    lines = res.record.split(b"\n")[:-1]
    entry = json.loads(lines[seq - 1])
    edit(entry)
    lines[seq - 1] = r2.canon(entry)
    data = b"".join(ln + b"\n" for ln in lines)
    (tmp / "record.jsonl").write_bytes(data)
    return dataclasses.replace(res, record=data)


def test_k_52_cap2_proof_with_a_tokenized_sent_marker(tmp_path: Path) -> None:
    res = correlated_run(tmp_path)
    res = _rewrite(tmp_path, res, 2,
                   lambda e: e["request"]["form"].__setitem__(SPEC_SEND_PARAM, r2.rtok(M)))
    built = r2.do_build(tmp_path, res, build_claims((CAP2, {"book": 2, "readback": 3})))
    assert built.code == 2 and "refused: REDACTED_PROOF" in built.err


@pytest.mark.parametrize("where,key", [("single", "bookingnote"), ("list", "bookingnote"),
                                       ("list", "departmentid")])
def test_k_53_cap3_selected_row_tokenized(tmp_path: Path, where: str, key: str) -> None:
    res = correlated_run(tmp_path)
    seq = 3 if where == "single" else 4

    def edit(e: dict[str, Any]) -> None:
        rows = e["body"] if where == "single" else e["body"]["appointments"]
        rows[-1][key] = r2.rtok("x")

    res = _rewrite(tmp_path, res, seq, edit)
    built = r2.do_build(tmp_path, res, build_claims((CAP2, {"book": 2, "readback": 3}),
                                                    (CAP3, {"book": 2, "readback": seq})))
    assert built.code == 2 and "refused: REDACTED_PROOF" in built.err


def test_k_54_unrelated_tokenized_row_does_not_block_a_list_proof(tmp_path: Path) -> None:
    res = correlated_run(tmp_path)
    res = _rewrite(tmp_path, res, 4, lambda e: e["body"]["appointments"][0].__setitem__(
        "departmentid", r2.rtok("D9")))
    built = r2.do_build(tmp_path, res, build_claims((CAP2, {"book": 2, "readback": 3}),
                                                    (CAP3, {"book": 2, "readback": 4})))
    assert built.code == 0, built.err


@pytest.mark.parametrize("note", ["absent", "tokenized"])
def test_k_55_cap2_only_ignores_the_read_back_note(tmp_path: Path, note: str) -> None:
    res = correlated_run(tmp_path)

    def edit(e: dict[str, Any]) -> None:
        if note == "absent":
            e["body"][0].pop("bookingnote")
        else:
            e["body"][0]["bookingnote"] = r2.rtok(M)

    res = _rewrite(tmp_path, res, 3, edit)
    built = r2.do_build(tmp_path, res, build_claims((CAP2, {"book": 2, "readback": 3})))
    assert built.code == 0, built.err
