"""PT rows C1-C10: controller collection, completion and crash handling under xdist (D4).

Requirement trace: v2r1 R1.3/R1.4 xdist controls; PT CP0 D2, D4. The node record keeps
exactly the six keys; xdist completeness problems invalidate it through
``collection_errors`` (``xdist: ...``), which the UNCHANGED comparator and reporter enforce.
Provenance: real nested runs; C5/C6/C7 add explicit injection (``-p pt_inject``).
"""

from __future__ import annotations

import json
from pathlib import Path

import pt_support as s
import pytest

SIX_KEYS = {"schema", "exitstatus", "options", "collected", "collection_errors", "phases"}

A = '''
def test_a1():
    assert True

def test_a2():
    assert True
'''
B = '''
def test_b1():
    assert True

def test_b2():
    assert True
'''
DIVERGENT = '''
import os
import pytest

IDS = ["x", "y"] + (["z"] if os.environ.get("PYTEST_XDIST_WORKER") == "gw1" else [])

@pytest.mark.parametrize("v", IDS)
def test_param(v):
    assert v
'''
BROKEN_ON_GW1 = '''
import os
if os.environ.get("PYTEST_XDIST_WORKER") == "gw1":
    raise ImportError("collection error only on gw1")

def test_ok():
    assert True
'''
KILLER = '''
import os, signal

def test_killer():
    if os.environ.get("PT_C4_KILL") == "1":
        os.kill(os.getpid(), signal.SIGKILL)
    assert True
'''
FILES = {"test_a.py": A, "test_b.py": B}


def _need() -> None:
    assert s.xdist_available(), "pytest-xdist is not installed in this environment (PT dependency)"
    s.pg_bin()


def _par(tmp_path: Path, files: dict[str, str], **kw: object) -> s.Nested:
    return s.run_nested(tmp_path, files, workers=2, n="2", tag="par", **kw)  # type: ignore[arg-type]


def test_c1_valid_metadata_bearing_record(tmp_path: Path) -> None:
    _need()
    serial = s.run_nested(tmp_path / "serial", FILES, tag="serial")
    par = _par(tmp_path / "par", FILES)
    assert par.rc == 0, par.output[-2000:]
    record = par.record()
    assert set(record) == SIX_KEYS
    assert sorted(record["collected"]) == sorted(serial.record()["collected"])
    assert record["collection_errors"] == []
    rc, out = s.compare_cli(par.nodes, par.nodes)
    assert rc == 0, out
    rc, out = s.compare_cli(serial.nodes, par.nodes)
    assert rc == 0, out
    rc_r, report = s.reporter_cli(par, s.empty_manifest(tmp_path), "success")
    assert rc_r == 0
    assert report["node_source"] == "node-record", report
    assert report["status"] == "PASS", report
    meta = par.metadata()
    assert meta["schema"] == "haloflow.pytest-xdist/v1"
    assert sorted(meta["workers"]) == ["gw0", "gw1"]
    digests = {w["collection_sha256"] for w in meta["workers"].values()}
    assert len(digests) == 1
    assert meta["problems"] == []


def test_c2_divergent_worker_collection_invalidates(tmp_path: Path) -> None:
    _need()
    par = _par(tmp_path, {"test_div.py": DIVERGENT, **FILES})
    assert par.rc != 0
    record = par.record()
    assert set(record) == SIX_KEYS
    assert any("collection differs" in e for e in s.xdist_entries(record)), record
    rc, out = s.compare_cli(par.nodes, par.nodes)
    assert rc == 2, out


def test_c3_collection_error_in_one_worker_invalidates(tmp_path: Path) -> None:
    _need()
    par = _par(tmp_path, {"test_broken.py": BROKEN_ON_GW1, **FILES})
    assert par.rc != 0
    (tmp_path / "c3-exit.txt").write_text(str(par.rc))  # exact xdist exit recorded
    record = par.record()
    assert record["collection_errors"], record
    rc, out = s.compare_cli(par.nodes, par.nodes)
    assert rc == 2, out


@pytest.mark.parametrize("restart_zero", [True, False], ids=["c4a_no_restart", "c4b_restart"])
def test_c4_killed_worker_invalidates(tmp_path: Path, restart_zero: bool) -> None:
    _need()
    files = {"test_killer.py": KILLER, **FILES}
    par = s.run_nested(
        tmp_path, files, workers=2, n="2", tag="par",
        restart_zero=restart_zero, env={"PT_C4_KILL": "1"},
    )
    assert par.rc != 0
    entries = s.xdist_entries(par.record())
    if restart_zero:
        assert any(("crash item" in e) or ("no testnodedown" in e) or ("went down" in e)
                   for e in entries), entries
    else:
        assert any(("crash item" in e) or ("started twice" in e) for e in entries), entries
    rc, out = s.compare_cli(par.nodes, par.nodes)
    assert rc == 2, out


@pytest.mark.parametrize(
    ("key", "needle"),
    [("drop_nodedown", "has no testnodedown"), ("drop_collection", "sent no collection")],
    ids=["c5_testnodedown", "c6_collection"],
)
def test_c5_c6_missing_completion_refused_with_complete_phases(
    tmp_path: Path, key: str, needle: str
) -> None:
    _need()
    par = _par(
        tmp_path, FILES,
        plugins=("ci_pytest_session", "ci_pytest_nodes", "pt_inject"),
        env={"PT_INJECT": json.dumps({key: "gw1"})},
    )
    record = par.record()
    assert set(record) == SIX_KEYS
    every = {"test_a.py::test_a1", "test_a.py::test_a2", "test_b.py::test_b1", "test_b.py::test_b2"}
    assert every <= set(record["phases"]), record["phases"]
    assert all(len(record["phases"][n]) == 3 for n in every)
    assert any(needle in e and "gw1" in e for e in s.xdist_entries(record)), record
    rc, out = s.compare_cli(par.nodes, par.nodes)
    assert rc == 2, out
    rc_r, report = s.reporter_cli(par, s.empty_manifest(tmp_path), "success")
    assert rc_r == 0
    assert report["node_source"] == "refused", report
    assert report["status"] == "UNKNOWN", report


def test_c7_duplicated_call_report_invalid(tmp_path: Path) -> None:
    _need()
    par = _par(
        tmp_path, FILES,
        plugins=("ci_pytest_session", "ci_pytest_nodes", "pt_inject"),
        env={"PT_INJECT": json.dumps({"duplicate_call": "test_a.py::test_a1"})},
    )
    # RED r1: the record must exist, so comparator exit 2 cannot come from "missing record".
    assert par.nodes.exists(), par.output[-2000:]
    rc, out = s.compare_cli(par.nodes, par.nodes)
    assert rc == 2, out
    assert "test_a.py::test_a1" in out


C8_FAULTS = {
    # RED r2 (Codex 47c1903b F4): each protection has a fault that must be detected.
    "worker_write": "nodes.json: written by gw",
    "double": "nodes.json: published 2 times",
    "direct": "nodes.json: direct write by controller",
}


@pytest.mark.parametrize("fault", ["control", *C8_FAULTS])
def test_c8_controller_only_atomic_writes(tmp_path: Path, fault: str) -> None:
    """The real processes' writes are audited (``-p pt_audit`` in the controller and every
    worker): each record file is published exactly once, by the controller, through
    ``os.replace`` from a sibling temporary file, and never written directly."""

    import pt_audit

    _need()
    audit = tmp_path / "audit"
    audit.mkdir()
    env = {"PT_AUDIT_LOG": str(audit)}
    if fault != "control":
        env["PT_INJECT"] = json.dumps({"publish_fault": fault})
    par = _par(
        tmp_path / "run", FILES,
        plugins=("pt_audit", "ci_pytest_session", "ci_pytest_nodes", "pt_inject"), env=env,
    )
    events = pt_audit.load(audit)
    loaded = {e["role"] for e in events if e["event"] == "loaded"}
    assert loaded == {"controller", "gw0", "gw1"}, (loaded, par.output[-2000:])
    problems = pt_audit.audit_problems(events, [par.nodes, par.session, par.xdist])
    if fault == "control":
        assert par.rc == 0, par.output[-2000:]
        assert problems == [], problems
        names = sorted(p.name for p in par.nodes.parent.iterdir())
        assert not [n for n in names if n.endswith(".tmp")], names
        session = json.loads(par.session.read_text())
        assert session["testscollected"] == len(par.record()["collected"]) == 4
        return
    assert any(p.startswith(C8_FAULTS[fault]) for p in problems), problems
    # The fault is confined to the node record: the other two files stay clean.
    assert not [p for p in problems if not p.startswith("nodes.json")], problems


@pytest.mark.parametrize(
    "case",
    ["divergent", "drop_nodedown", "drop_collection"],
)
def test_c9_metadata_problems_equal_record_entries(tmp_path: Path, case: str) -> None:
    _need()
    if case == "divergent":
        par = _par(tmp_path, {"test_div.py": DIVERGENT, **FILES})
    else:
        par = _par(
            tmp_path, FILES,
            plugins=("ci_pytest_session", "ci_pytest_nodes", "pt_inject"),
            env={"PT_INJECT": json.dumps({case: "gw1"})},
        )
    entries = s.xdist_entries(par.record())
    assert entries
    assert par.metadata()["problems"] == entries


BASELINE_WRITER = s.FIXTURES / "baseline_ci_pytest_nodes_97e4653.py"
BASELINE_WRITER_SHA256 = "08c0349b136e8225461e8a4de00bf8f7ecfd0df1e0a591f713e05e9a993522e9"


def _c10_cases() -> dict[str, tuple[dict[str, str], str | None, list[str] | None, int]]:
    # RED r2 (Codex 47c1903b F4): the RF mixed-outcome and option cases, not two passing
    # files. (files, ini, extra args, expected exit status of both writers' runs)
    from test_pt_equivalence import MIXED, OPTIONS_FILE, SECOND, STRICT_MISMATCH, STRICT_PASS

    return {
        "mixed": ({"test_mixed.py": MIXED, "test_second.py": SECOND}, None, None, 1),
        "strict_pass": ({"test_node.py": STRICT_PASS}, None, None, 1),
        "strict_mismatch": ({"test_node.py": STRICT_MISMATCH}, None, None, 1),
        "options_default": ({"test_options.py": OPTIONS_FILE}, None, None, 0),
        "options_ini_strict": (
            {"test_options.py": OPTIONS_FILE}, "xfail_strict = true", None, 1,
        ),
        "options_runxfail": ({"test_options.py": OPTIONS_FILE}, None, ["--runxfail"], 1),
    }


C10_CASES = [
    "mixed", "strict_pass", "strict_mismatch",
    "options_default", "options_ini_strict", "options_runxfail",
]


def _c10_pair(tmp_path: Path, case: str) -> tuple[s.Nested, s.Nested]:
    import hashlib

    blob = BASELINE_WRITER.read_bytes()
    assert hashlib.sha256(blob).hexdigest() == BASELINE_WRITER_SHA256
    files, ini, extra, _ = _c10_cases()[case]
    # Regression guard (expected to pass at RED and GREEN): no PT plugin, serial writer only.
    current = s.run_nested(
        tmp_path / "current", files, tag="cur", with_pt=False, ini=ini, extra_args=extra,
    )
    base = s.run_nested(
        tmp_path / "base", {**files, "ci_pytest_nodes_baseline.py": blob.decode()},
        tag="base", plugins=("ci_pytest_session", "ci_pytest_nodes_baseline"), with_pt=False,
        ini=ini, extra_args=extra,
    )
    return current, base


@pytest.mark.parametrize("case", C10_CASES)
def test_c10_serial_record_unchanged_by_pt_writer(tmp_path: Path, case: str) -> None:
    """The serial record of the PT writer equals the baseline (97e4653, blob e689da1)
    writer's record on the RF mixed/strict/option cases (setup and teardown errors,
    strict XPASS, raises mismatch, ini strictness, --runxfail), has exactly six keys, and
    no metadata file is written serially even with CI_PYTEST_XDIST_FILE set."""

    expected_rc = _c10_cases()[case][3]
    current, base = _c10_pair(tmp_path, case)
    assert current.rc == expected_rc, current.output[-2000:]
    assert base.rc == expected_rc, base.output[-2000:]
    assert set(current.record()) == SIX_KEYS
    assert not current.xdist.exists()
    rc, out = s.compare_cli(base.nodes, current.nodes)
    assert rc == 0, out
    assert current.record() == base.record()


def test_c10s_strict_xpass_discriminated_by_both_writers(tmp_path: Path) -> None:
    """Control for C10: the comparator separates strict XPASS from a raises mismatch under
    the baseline writer and under the current writer alike, so C10's equality is not a
    comparator that accepts everything."""

    p_cur, p_base = _c10_pair(tmp_path / "pass", "strict_pass")
    m_cur, m_base = _c10_pair(tmp_path / "mismatch", "strict_mismatch")
    for left, right in ((p_base, m_base), (p_cur, m_cur)):
        rc, out = s.compare_cli(left.nodes, right.nodes)
        assert rc == 1, out
        assert "test_node.py::test_same_node" in out
