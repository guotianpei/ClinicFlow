"""P1b CP-K correction (Codex K-GREEN-1): the transformed-proof guard on CAP-2, rows K-56..K-58.

Governing: P1b plan v1r4 3.0 I1 (every booking ATTRS value is an original non-empty string),
CP-A2 plan v1r3 4.5a (REDACTED_PROOF for a CONFIRMED claim carrying `rtok:`, or `ptok:` outside
`patientid`, under ATTRS / `appointmentid` / `appointmentstatus`), and CP-K plan v1r2 3.6 / 3.9
(the CAP-2 read-back `bookingnote` is irrelevant, which does not waive the ordinary proof keys).

Every row drives the real producer into the real builder (no hand-edited record). A synthetic
allowlisted id `77777` makes the producer tokenize a matching attribute value: a string containing
it becomes `rtok:`, the exact string becomes `ptok:`, and the integer 77777 becomes an `rtok:`
STRING, which would newly satisfy the gate's string test (the original integer would not). Each
row first asserts that the recorded attribute really is tokenized, at its own step, and then that
the builder refuses REDACTED_PROOF and publishes nothing.

Red at baf2f05: the CAP-2 builder branch returns before the inherited PROOF_KEYS loop, so matching
tokenized values publish and one-sided ones reach the gate (OBSERVATION). Controls pass.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
from typing import Any, Final

import httpx
import pytest
import test_vbc_evidence_run as r2  # the CP-A2 harness (same directory, prepend import mode)

from haloflow.m05 import vbc_evidence
from haloflow.m05.vbc_evidence import TrustedRun
from haloflow.m05.vbc_evidence_run import RunConfig, run

CAP1: Final = "slot_ref_becomes_appointment_ref"
CAP2: Final = "can_send_correlation"
CAP3: Final = "can_read_correlation"
M: Final = "hfk-0123456789abcdef01234567"
ID: Final = "77777"  # synthetic allowlisted id, contained in no request field and not in M
GUARDED: Final = ("departmentid", "providerid", "appointmenttypeid", "date", "starttime")
VALUES: Final[dict[str, object]] = {
    "contains-id-string": "x77777y",  # -> rtok:
    "exact-id-string": ID,            # -> ptok: under a non-patient key
    "id-integer": 77777,              # -> rtok: (a string; the original integer is not)
}
SIDES: Final = ("both", "book-only", "readback-only")


@pytest.fixture(autouse=True)
def known_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("haloflow.m05.vbc_evidence_run.secrets.token_bytes",
                        lambda n=None: r2.KEY if n == 32 else os.urandom(n or 32))


def _row(attr: str | None = None, value: object = None, *, note: object = M,
         drop_note: bool = False) -> dict[str, Any]:
    row: dict[str, Any] = {**r2.row(r2.SLOT)}
    if attr is not None:
        row[attr] = value
    if not drop_note:
        row["bookingnote"] = note
    return row


def _fake(book_row: dict[str, Any], read_row: dict[str, Any]) -> r2.Fake:
    fake = r2.Fake()

    def override(request: httpx.Request) -> httpx.Response | None:
        parts = request.url.path.split("/")[3:]
        if request.method == "PUT" and parts == ["appointments", r2.SLOT]:
            return httpx.Response(200, json=[book_row])
        if request.method == "GET" and parts == ["appointments", r2.SLOT]:
            return httpx.Response(200, json=[read_row])
        return None

    fake.override = override
    return fake


def _run(tmp: Path, fake: r2.Fake) -> r2.Result:
    config: RunConfig = r2.cfg(tmp, patient_allowlist=frozenset({r2.P1, r2.P2, ID}))
    data = r2.steps({**r2.book_step(), "correlate": True},
                    {"op": "read_appointment", "appointment_id": {"result_of": 0}})
    out, err = io.StringIO(), io.StringIO()
    code = run(config, data, transport=httpx.MockTransport(fake), stdout=out, stderr=err,
               marker_source=lambda: M)
    rec = config.record_path.read_bytes() if config.record_path.exists() else b""
    first = out.getvalue().splitlines()[:1]
    run_id = first[0].split(" ", 1)[1] if first and first[0].startswith("RUN_ID ") else ""
    return r2.Result(code, out.getvalue(), err.getvalue(), rec, run_id)


def _claims(*caps: str) -> dict[str, object]:
    return {"capabilities": [{"capability": c, "result": "CONFIRMED", "limits": "t",
                              "observations": [{"role": "book", "seq": 2},
                                               {"role": "readback", "seq": 3}]} for c in caps],
            "error_mappings": []}


def _token(value: object) -> bool:
    return isinstance(value, str) and value.startswith(("rtok:", "ptok:"))


def _refused(tmp: Path, res: r2.Result, *caps: str) -> None:
    built = r2.do_build(tmp, res, _claims(*caps))
    assert (built.code, built.err.strip()) == (2, "refused: REDACTED_PROOF")
    assert built.record == b"" and not (tmp / "evidence.json").exists()


# ---- K-56: every guarded attribute, every token shape, either or both proof rows ---------------


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("kind", list(VALUES))
@pytest.mark.parametrize("attr", GUARDED)
def test_k_56_cap2_tokenized_proof_attribute_refused(tmp_path: Path, attr: str, kind: str,
                                                     side: str) -> None:
    value = VALUES[kind]
    book_row = _row(attr, value) if side != "readback-only" else _row()
    read_row = _row(attr, value) if side != "book-only" else _row()
    res = _run(tmp_path, _fake(book_row, read_row))
    assert res.code == 0, res.err
    book, readback = res.obs
    # the producer really tokenized the attribute on the selected side(s), and only there
    assert _token(book["body"][0][attr]) is (side != "readback-only")
    assert _token(readback["body"][0][attr]) is (side != "book-only")
    if kind == "exact-id-string":
        tokens = [o["body"][0][attr] for o in res.obs if _token(o["body"][0][attr])]
        assert all(t.startswith("ptok:") for t in tokens)
    _refused(tmp_path, res, CAP2)


@pytest.mark.parametrize("attr", GUARDED)
def test_k_56i_integer_original_fails_the_binding_its_token_would_pass(tmp_path: Path,
                                                                       attr: str) -> None:
    """Why the guard matters: the original integer is not a valid binding, the token is."""
    res = _run(tmp_path, _fake(_row(attr, 77777), _row(attr, 77777)))
    assert res.code == 0, res.err
    book = res.obs[0]
    original = {**book, "body": [{**book["body"][0], attr: 77777}]}
    assert vbc_evidence._booking(original) is None
    assert vbc_evidence._booking(book) is not None
    _refused(tmp_path, res, CAP2)


# ---- K-56c: controls -----------------------------------------------------------------------------


@pytest.mark.parametrize("attr", GUARDED)
def test_k_56c_ordinary_matching_values_publish(tmp_path: Path, attr: str) -> None:
    res = _run(tmp_path, _fake(_row(attr, "SAFE-1"), _row(attr, "SAFE-1")))
    assert res.code == 0, res.err
    assert all(o["body"][0][attr] == "SAFE-1" for o in res.obs)
    built = r2.do_build(tmp_path, res, _claims(CAP2))
    assert built.code == 0, built.err
    ev = vbc_evidence.load_evidence(
        built.record, res.record,
        trusted=TrustedRun(res.run_id, r2.sha(res.record), r2.sha(built.record)),
        practice_id=r2.PRACTICE, export_index={})
    assert ev.mode == "fixture" and ev.capabilities().can_send_correlation is False


@pytest.mark.parametrize("attr", GUARDED)
def test_k_56p_inherited_cap1_and_cap3_still_refuse(tmp_path: Path, attr: str) -> None:
    """Same record: the inherited CAP-1 guard and CAP-3's selected-row guard are unchanged."""
    res = _run(tmp_path, _fake(_row(attr, 77777), _row(attr, 77777)))
    assert res.code == 0, res.err
    _refused(tmp_path, res, CAP1)
    _refused(tmp_path, res, CAP2, CAP3)


@pytest.mark.parametrize("kind", list(VALUES))
@pytest.mark.parametrize("attr", GUARDED)
def test_k_56q_cap3_alone_checks_its_book_row(tmp_path: Path, attr: str, kind: str) -> None:
    """CAP-3 claimed alone, token on the book row only: the CAP-3 `book` role keeps the
    inherited PROOF_KEYS check (REDACTED_PROOF, not a later gate OBSERVATION). Kills E22."""
    res = _run(tmp_path, _fake(_row(attr, VALUES[kind]), _row()))
    assert res.code == 0, res.err
    book, readback = res.obs
    assert _token(book["body"][0][attr]) and not _token(readback["body"][0][attr])
    _refused(tmp_path, res, CAP3)


# ---- K-57: the irrelevant CAP-2 read-back note does not waive the ordinary keys ------------------


@pytest.mark.parametrize("note", ["absent", "tokenized"])
def test_k_57_note_irrelevance_does_not_waive_attribute_guard(tmp_path: Path, note: str) -> None:
    read_row = (_row("providerid", 77777, drop_note=True) if note == "absent"
                else _row("providerid", 77777, note="other note"))
    res = _run(tmp_path, _fake(_row("providerid", 77777), read_row))
    assert res.code == 0, res.err
    readback = res.obs[1]["body"][0]
    assert ("bookingnote" not in readback) if note == "absent" else _token(readback["bookingnote"])
    _refused(tmp_path, res, CAP2)


@pytest.mark.parametrize("note", ["absent", "tokenized"])
def test_k_57c_clean_attributes_with_an_irrelevant_note_publish(tmp_path: Path, note: str) -> None:
    read_row = _row(drop_note=True) if note == "absent" else _row(note="other note")
    res = _run(tmp_path, _fake(_row(), read_row))
    assert res.code == 0, res.err
    built = r2.do_build(tmp_path, res, _claims(CAP2))
    assert built.code == 0, built.err


# ---- K-58: patientid keeps its pseudonym allowance on CAP-2 --------------------------------------


def test_k_58_patient_pseudonym_is_allowed_on_cap2(tmp_path: Path) -> None:
    res = _run(tmp_path, _fake(_row(), _row()))
    assert res.code == 0, res.err
    assert all(o["body"][0]["patientid"] == r2.ptok(r2.P1) for o in res.obs)
    assert json.loads(res.record.split(b"\n")[1])["request"]["form"]["bookingnote"] == M
    built = r2.do_build(tmp_path, res, _claims(CAP2))
    assert built.code == 0, built.err
