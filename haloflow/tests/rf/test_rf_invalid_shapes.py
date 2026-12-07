"""RF GREEN r2 regression (Codex REVISE 66ba80ec, F1): record validation is total over JSON
input shapes. A syntactically valid JSON record whose phase fields have the wrong JSON type
(a list or an object where a string is required) must be reported as invalid, never raise.

Every specimen starts from a real passing pytest run (real recorder, real JUnit, real session
record) and edits exactly one field of the persisted node record. Each row asserts at each
step: the valid control first, then the API, then the comparator CLI, then the reporter CLI.

Synthetic, no database. The frozen RF tests (test_rf_reporter.py) are unchanged.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from rf_support import (
    SCRIPTS,
    Run,
    cli,
    comparator,
    edited,
    manifest,
    persist,
    reporter,
    run_pytest,
)

NODE = "test_a.py::test_ok"
FILES = {"test_a.py": "def test_ok():\n    pass\n\ndef test_two():\n    pass\n"}

# (row id, phase index, field index, replacement). Field 1 is the outcome (the reported
# crash); field 0 is `when`, which is also a string field and must be total the same way.
SHAPES: list[tuple[str, int, int, Any]] = [
    ("call-outcome-list", 1, 1, []),
    ("call-outcome-object", 1, 1, {}),
    ("setup-outcome-list", 0, 1, ["passed"]),
    ("setup-outcome-object", 0, 1, {"passed": True}),
    ("call-when-list", 1, 0, ["call"]),
    ("call-when-object", 1, 0, {"call": 1}),
]


def _passing_run(tmp_path: Path) -> Run:
    run = run_pytest(tmp_path, FILES)
    assert run.rc == 0, run.stdout[-2000:]
    return run


def _with_field(rec: dict[str, Any], phase: int, index: int, value: Any) -> dict[str, Any]:
    phases = json.loads(json.dumps(rec["phases"]))
    phases[NODE][phase][index] = value
    return edited(rec, phases=phases)


def _reporter_cli(
    run: Run, workdir: Path, nodes: Path, out: Path
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-I",
            str(SCRIPTS / "ci_test_report.py"),
            "--junit",
            str(run.junit),
            "--session",
            str(run.session),
            "--manifest",
            str(manifest(workdir, [])),
            "--out",
            str(out),
            "--pytest-outcome",
            "success",
            "--source-sha",
            "s",
            "--head-sha",
            "h",
            "--nodes",
            str(nodes),
            "--require-nodes",
        ],
        capture_output=True,
        text=True,
        check=False,
    )


def test_x00_valid_control_through_api_and_both_clis(tmp_path: Path) -> None:
    """Control: the unedited real record is valid, compares equal to itself (exit 0) and the
    reporter CLI classifies the run PASS from the node record (exit 0)."""
    run = _passing_run(tmp_path)
    rec = run.record()
    assert comparator().problems(rec) == []
    assert comparator().compare(rec, rec).status == "equal"
    rc, out = cli(run.nodes, persist(tmp_path, "copy", rec))
    assert rc == 0, out
    assert "status: equal" in out, out
    out_path = tmp_path / "report.json"
    proc = _reporter_cli(run, tmp_path, run.nodes, out_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads(out_path.read_text())
    assert report["status"] == "PASS", report
    assert report["node_source"] == "node-record", report


@pytest.mark.parametrize(("row", "phase", "index", "value"), SHAPES, ids=[s[0] for s in SHAPES])
def test_x01_wrong_json_type_in_phase_is_invalid_not_a_crash(
    tmp_path: Path, row: str, phase: int, index: int, value: Any
) -> None:
    """F1: API -> named problem; compare -> invalid; comparator CLI -> exit 2, `status:
    invalid` and the node; reporter CLI (--nodes --require-nodes) -> exit 0, UNKNOWN,
    node_source refused, reason naming the invalid record and the node."""
    run = _passing_run(tmp_path)
    rec = run.record()
    bad = _with_field(rec, phase, index, value)

    # Step 1: API validation names the node and does not raise.
    found = comparator().problems(bad)
    assert any(NODE in p and "malformed phase" in p for p in found), found

    # Step 2: API comparison is `invalid` and names the node.
    result = comparator().compare(rec, bad)
    assert result.status == "invalid", result
    assert any(NODE in d for d in result.diffs), result.diffs

    # Step 3: comparator CLI exits with the documented invalid code, no traceback.
    bad_path = persist(tmp_path, f"x01_{row}", bad)
    rc, out = cli(run.nodes, bad_path)
    assert rc == comparator().EXIT["invalid"] == 2, out
    assert "status: invalid" in out and NODE in out, out
    assert "Traceback" not in out, out

    # Step 4: the reporter CLI stays diagnostic: exit 0, a written UNKNOWN classification.
    out_path = tmp_path / f"x01_{row}.report.json"
    proc = _reporter_cli(run, tmp_path, bad_path, out_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "Traceback" not in proc.stderr, proc.stderr
    report = json.loads(out_path.read_text())
    assert report["status"] == "UNKNOWN", report
    assert report["node_source"] == "refused", report
    reason = report["reason"] or ""
    assert reason.startswith("node record invalid:"), reason
    assert NODE in reason and "malformed phase" in reason, reason


@pytest.mark.parametrize(("row", "phase", "index", "value"), SHAPES, ids=[s[0] for s in SHAPES])
def test_x02_reporter_api_refuses_wrong_json_type(
    tmp_path: Path, row: str, phase: int, index: int, value: Any
) -> None:
    """F1 through the reporter API (build): UNKNOWN / refused, never an exception."""
    run = _passing_run(tmp_path)
    bad_path = persist(tmp_path, f"x02_{row}", _with_field(run.record(), phase, index, value))
    report, _ = reporter().build(
        junit=run.junit,
        session=run.session,
        manifest=manifest(tmp_path, []),
        pytest_outcome="success",
        source_sha="s",
        head_sha="h",
        nodes=bad_path,
        require_nodes=True,
    )
    assert report["status"] == "UNKNOWN", report
    assert report["node_source"] == "refused", report
    assert NODE in (report["reason"] or ""), report


# Every JSON value type, substituted at every position of the record. problems() must return
# (a list of strings) for each, never raise: validation is total over JSON input shapes.
JSON_VALUES: list[Any] = [None, True, 0, 1.5, "x", [], {}, ["passed"], {"k": []}]


def _positions(rec: dict[str, Any]) -> list[tuple[str, ...]]:
    out: list[tuple[str, ...]] = [(k,) for k in rec]
    out += [("options", k) for k in rec["options"]]
    out += [("collected", "0")]
    out += [("phases", NODE)]
    for i, phase in enumerate(rec["phases"][NODE]):
        out.append(("phases", NODE, str(i)))
        out += [("phases", NODE, str(i), str(j)) for j in range(len(phase))]
    return out


def _substitute(rec: dict[str, Any], path: tuple[str, ...], value: Any) -> dict[str, Any]:
    copy: Any = json.loads(json.dumps(rec))
    target = copy
    for key in path[:-1]:
        target = target[int(key)] if isinstance(target, list) else target[key]
    last = path[-1]
    if isinstance(target, list):
        target[int(last)] = value
    else:
        target[last] = value
    out: dict[str, Any] = copy
    return out


def _at(rec: dict[str, Any], path: tuple[str, ...]) -> Any:
    target: Any = rec
    for key in path:
        target = target[int(key)] if isinstance(target, list) else target[key]
    return target


def test_x03_validation_is_total_over_json_shapes(tmp_path: Path) -> None:
    """Every JSON value type at every record position: problems() returns a list of str and
    never raises; where the original is a scalar (string, boolean, integer), a list or an
    object in its place makes the record invalid."""
    rec = _passing_run(tmp_path).record()
    assert comparator().problems(rec) == []
    validate = comparator().problems
    checked = 0
    for path in _positions(rec):
        original = _at(rec, path)
        for value in JSON_VALUES:
            specimen = _substitute(rec, path, value)
            found = validate(specimen)
            assert isinstance(found, list), (path, value)
            assert all(isinstance(p, str) for p in found), (path, value)
            if not isinstance(original, (list, dict)) and isinstance(value, (list, dict)):
                assert found, (path, value)
            checked += 1
    assert checked == len(_positions(rec)) * len(JSON_VALUES) > 100
