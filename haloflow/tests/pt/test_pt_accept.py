"""PT rows N3-N5h: the acceptance runner ``scripts/pt_accept.py`` (PT CP0 v1r4 section 5.1).

Runner module contract used by N4 (pure functions, importable from ``scripts/``):
  ``project(serial: dict, module_file: str) -> dict``: the serial record restricted to that
    file's nodeids (same schema and options, ``collection_errors`` empty, ``exitstatus`` 1 if
    any projected node has a failed phase else 0);
  ``coverage_problems(serial: dict, per_module: dict[str, dict]) -> list[str]``;
  ``status_problems(serial_status: str, parallel_status: dict[int, str]) -> list[str]``;
  ``url_skip_count(junit: Path) -> int`` (skips whose message is
    ``HALOFLOW_TEST_DATABASE_URL is not configured``);
  ``identity_diff(a: dict, b: dict) -> list[str]``;
  ``allocate_root(base: Path) -> Path`` (``mkdtemp(prefix="pta-")``; the only allocation).
Exit codes: 0 all checks passed; 1 a check failed; 2 a prerequisite refused, nothing run.
Refusal line (RED r1): on exit 2 the runner prints one line ``PT-ACCEPT: refused: <key>: <detail>``
naming the failed prerequisite (keys in ``REFUSAL_KEYS``). Exit 2 alone is not evidence of a
refusal: Python's own "can't open file" exit is 2 too, which let N3 pass vacuously at fb97a4a.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import stat
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pt_support as s
import pytest


def runner() -> ModuleType:
    if str(s.SCRIPTS) not in sys.path:
        sys.path.insert(0, str(s.SCRIPTS))
    return importlib.import_module("pt_accept")


def _need_pg() -> None:
    s.pg_bin()


def _record(nodes: dict[str, list[list[Any]]], exitstatus: int = 0) -> dict[str, Any]:
    return {
        "schema": "haloflow.pytest-nodes/v1",
        "exitstatus": exitstatus,
        "options": {"runxfail": False, "xfail_strict": False},
        "collected": list(nodes),
        "collection_errors": [],
        "phases": nodes,
    }


PASS3 = [["setup", "passed", False, False], ["call", "passed", False, False],
         ["teardown", "passed", False, False]]
FAIL3 = [["setup", "passed", False, False], ["call", "failed", True, False],
         ["teardown", "passed", False, False]]


# ---- N4: pure checks -----------------------------------------------------------------

def test_n4_projection_rule() -> None:
    r = runner()
    serial = _record({"tests/a/test_x.py::t1": PASS3, "tests/a/test_x.py::t2": FAIL3,
                      "tests/b/test_y.py::t3": PASS3}, exitstatus=1)
    proj = r.project(serial, "tests/a/test_x.py")
    assert proj["collected"] == ["tests/a/test_x.py::t1", "tests/a/test_x.py::t2"]
    assert proj["exitstatus"] == 1 and proj["collection_errors"] == []
    assert proj["options"] == serial["options"] and proj["schema"] == serial["schema"]
    assert r.project(serial, "tests/b/test_y.py")["exitstatus"] == 0


def test_n4_coverage_problems() -> None:
    r = runner()
    serial = _record({"tests/a/test_x.py::t1": PASS3, "tests/b/test_y.py::t3": PASS3})
    good = {"tests/a/test_x.py": _record({"tests/a/test_x.py::t1": PASS3}),
            "tests/b/test_y.py": _record({"tests/b/test_y.py::t3": PASS3})}
    assert r.coverage_problems(serial, good) == []
    missing = {"tests/a/test_x.py": good["tests/a/test_x.py"]}
    assert any("tests/b/test_y.py::t3" in p for p in r.coverage_problems(serial, missing))
    twice = dict(good)
    twice["tests/b/test_y.py"] = _record({"tests/b/test_y.py::t3": PASS3,
                                          "tests/a/test_x.py::t1": PASS3})
    assert any("tests/a/test_x.py::t1" in p for p in r.coverage_problems(serial, twice))


def test_n4_status_and_identity_and_skips(tmp_path: Path) -> None:
    r = runner()
    assert r.status_problems("PASS", {2: "PASS", 4: "PASS"}) == []
    assert r.status_problems("PASS", {2: "PASS", 4: "NOT_CLEAN"})
    assert r.status_problems("UNKNOWN", {2: "UNKNOWN"})
    a = {"head": "1" * 40, "locks": {"x": "aa"}}
    assert r.identity_diff(a, dict(a)) == []
    assert r.identity_diff(a, {**a, "head": "2" * 40})
    junit = tmp_path / "j.xml"
    junit.write_text(
        '<testsuites><testsuite><testcase classname="m" name="t">'
        '<skipped message="HALOFLOW_TEST_DATABASE_URL is not configured"/></testcase>'
        '<testcase classname="m" name="u"/></testsuite></testsuites>'
    )
    assert r.url_skip_count(junit) == 1


# ---- N3: prerequisite refusals ---------------------------------------------------------

@pytest.fixture
def sentinel() -> Iterator[s.Sentinel]:
    cluster = s.Sentinel()
    try:
        yield cluster
    finally:
        cluster.stop()


@pytest.fixture
def scratch(tmp_path: Path) -> Path:
    return s.build_scratch(tmp_path / "scratch")


BASE_ENV = {"HALOFLOW_TEST_DISPOSABLE_CLUSTER": "1"}


def _env(**extra: str) -> dict[str, str]:
    env = dict(BASE_ENV)
    if "HALOFLOW_SYNTHETIC_PG_BIN" in os.environ:
        env["HALOFLOW_SYNTHETIC_PG_BIN"] = os.environ["HALOFLOW_SYNTHETIC_PG_BIN"]
    env.update(extra)
    return env


def _nothing_run(evidence: Path) -> bool:
    return not (evidence / "a1" / "serial").exists() and not list(evidence.glob("a2/0*"))


REFUSAL_KEYS = {
    "url_absent": "database_url", "bad_name": "database_name", "not_fresh": "database_not_fresh",
    "workers_set": "HALOFLOW_TEST_WORKERS", "workers_empty": "HALOFLOW_TEST_WORKERS",
    "xdist_var": "PYTEST_XDIST_WORKER", "ci_var": "CI_PYTEST_", "dirty_tree": "dirty_tree",
    "reference_exists": "reference_exists", "pg_bin_missing": "pg_bin",
    "new_commit": "identity", "lock_changed": "identity", "replaced_record": "artifact_digest",
    "edited_artifact_digest": "artifact_digest", "wrong_digest": "reference_sha256",
    "reference_missing": "reference_missing",
}


def _assert_refused(rc: int, out: str, case: str) -> None:
    """Exit 2 AND the runner's own refusal line for this prerequisite."""
    assert rc == 2, (rc, out[-3000:])
    lines = [ln for ln in out.splitlines() if ln.startswith("PT-ACCEPT: refused: ")]
    assert lines, ("exit 2 without the runner's refusal line", out[-3000:])
    key = REFUSAL_KEYS[case]
    assert any(ln[len("PT-ACCEPT: refused: "):].startswith(key) for ln in lines), (key, lines)


@pytest.mark.parametrize(
    "case",
    ["url_absent", "bad_name", "not_fresh", "workers_set", "workers_empty", "xdist_var",
     "ci_var", "dirty_tree", "reference_exists"],
)
def test_n3a_a1_prerequisite_refusals(
    tmp_path: Path, scratch: Path, sentinel: s.Sentinel, case: str
) -> None:
    _need_pg()
    evidence = tmp_path / "E"
    env = _env(HALOFLOW_TEST_DATABASE_URL=sentinel.url)
    if case == "url_absent":
        del env["HALOFLOW_TEST_DATABASE_URL"]
    elif case == "bad_name":
        sentinel.admin("CREATE DATABASE other_name")
        env["HALOFLOW_TEST_DATABASE_URL"] = sentinel.url.rsplit("/", 1)[0] + "/other_name"
    elif case == "not_fresh":
        sentinel.admin("CREATE TABLE alembic_version (version_num text)", sentinel.dbname)
    elif case == "workers_set":
        env["HALOFLOW_TEST_WORKERS"] = "2"
    elif case == "workers_empty":
        env["HALOFLOW_TEST_WORKERS"] = ""
    elif case == "xdist_var":
        env["PYTEST_XDIST_WORKER"] = "gw0"
    elif case == "ci_var":
        env["CI_PYTEST_NODES_FILE"] = str(tmp_path / "x.json")
    elif case == "dirty_tree":
        (scratch / "untracked.txt").write_text("dirty")
    elif case == "reference_exists":
        (evidence / "a1").mkdir(parents=True)
        (evidence / "a1" / "reference.json").write_text("{}")
    rc, out = s.run_accept(scratch, "a1", evidence, "--workers", "2", env=env)
    _assert_refused(rc, out, case)
    assert _nothing_run(evidence)


@pytest.mark.parametrize("case", ["workers_set", "workers_empty", "xdist_var", "ci_var",
                                  "dirty_tree", "pg_bin_missing"])
def test_n3b_a2_prerequisite_refusals(tmp_path: Path, scratch: Path, case: str) -> None:
    evidence = tmp_path / "E"
    env = _env()
    if case == "workers_set":
        env["HALOFLOW_TEST_WORKERS"] = "1"
    elif case == "workers_empty":
        env["HALOFLOW_TEST_WORKERS"] = ""
    elif case == "xdist_var":
        env["PYTEST_XDIST_WORKER"] = "gw0"
    elif case == "ci_var":
        env["CI_PYTEST_SESSION_FILE"] = str(tmp_path / "x.json")
    elif case == "dirty_tree":
        (scratch / "untracked.txt").write_text("dirty")
    elif case == "pg_bin_missing":
        env["HALOFLOW_SYNTHETIC_PG_BIN"] = str(tmp_path / "nope")
    rc, out = s.run_accept(scratch, "a2", evidence, "--reference",
                           str(evidence / "a1" / "reference.json"),
                           "--reference-sha256", "0" * 64, env=env)
    _assert_refused(rc, out, case)
    assert _nothing_run(evidence)


# ---- N5: A1 -> A2 continuation and reference binding ----------------------------------

def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _a1(tmp_path: Path, scratch: Path, sentinel: s.Sentinel) -> tuple[Path, str, str]:
    assert s.xdist_available(), "pytest-xdist is not installed in this environment (PT dependency)"
    evidence = tmp_path / "E"
    rc, out = s.run_accept(scratch, "a1", evidence, "--workers", "2",
                           env=_env(HALOFLOW_TEST_DATABASE_URL=sentinel.url))
    assert rc == 0, out[-4000:]
    ref = evidence / "a1" / "reference.json"
    digest = (evidence / "a1" / "reference.sha256").read_text().split()[0]
    assert digest == _digest(ref)
    return evidence, digest, out


def test_n5a_continuation_without_new_database(
    tmp_path: Path, scratch: Path, sentinel: s.Sentinel
) -> None:
    _need_pg()
    evidence, digest, _ = _a1(tmp_path, scratch, sentinel)
    assert sentinel.has_table("alembic_version")  # a1's serial run migrated it
    a1_digests = {p: _digest(p) for p in (evidence / "a1").rglob("*") if p.is_file()}
    sentinel.mark()
    rc, out = s.run_accept(scratch, "a2", evidence, "--reference",
                           str(evidence / "a1" / "reference.json"), "--reference-sha256", digest,
                           env=_env(HALOFLOW_TEST_DATABASE_URL=sentinel.url))
    assert rc == 0, out[-4000:]
    assert sentinel.connections_since_mark() == []
    assert {p: _digest(p) for p in (evidence / "a1").rglob("*") if p.is_file()} == a1_digests
    summary = json.loads((evidence / "a2" / "summary.json").read_text())
    assert summary["reference_sha256"] == digest and summary["identity_match"] is True
    assert summary["serial_url_passed_to_children"] is False


def _make_writable(path: Path) -> None:
    path.chmod(path.stat().st_mode | stat.S_IWUSR)


@pytest.mark.parametrize("case", ["new_commit", "lock_changed", "replaced_record",
                                  "edited_artifact_digest", "wrong_digest"])
def test_n5b_to_e_bad_reference_refused(
    tmp_path: Path, scratch: Path, sentinel: s.Sentinel, case: str
) -> None:
    _need_pg()
    evidence, digest, _ = _a1(tmp_path, scratch, sentinel)
    ref = evidence / "a1" / "reference.json"
    if case == "new_commit":
        (scratch / "tests" / "sb" / "README").write_text("changed")
        s.scratch_commit(scratch, "new commit")
    elif case == "lock_changed":
        lock = sorted((scratch / "locks").glob("*.txt"))[0]
        lock.write_text(lock.read_text() + "\n# changed\n")
        s.scratch_commit(scratch, "lock changed")
    elif case == "replaced_record":
        # A valid record of a different source with the same node and outcome: the
        # comparator accepts it, the reference digest must not.
        nodes = evidence / "a1" / "serial" / "nodes.json"
        other = json.loads(nodes.read_text())
        other["phases"] = dict(other["phases"])
        _make_writable(nodes)
        nodes.write_text(json.dumps(other, indent=1))
        rc_c, _ = s.compare_cli(nodes, nodes)
        assert rc_c == 0
    elif case == "edited_artifact_digest":
        data = json.loads(ref.read_text())
        first = sorted(data["artifacts"])[0]
        data["artifacts"][first] = "0" * 64
        _make_writable(ref)
        ref.write_text(json.dumps(data))
        digest = _digest(ref)
    elif case == "wrong_digest":
        digest = "f" * 64
    rc, out = s.run_accept(scratch, "a2", evidence, "--reference", str(ref),
                           "--reference-sha256", digest, env=_env())
    _assert_refused(rc, out, case)
    assert not list((evidence / "a2").glob("0*")) if (evidence / "a2").exists() else True


def test_n5f_failed_a1_writes_no_reference(tmp_path: Path, sentinel: s.Sentinel) -> None:
    _need_pg()
    assert s.xdist_available(), "pytest-xdist is not installed in this environment (PT dependency)"
    scratch = s.build_scratch(tmp_path / "scratch", differ=True)
    evidence = tmp_path / "E"
    rc, out = s.run_accept(scratch, "a1", evidence, "--workers", "2",
                           env=_env(HALOFLOW_TEST_DATABASE_URL=sentinel.url))
    assert rc == 1, (rc, out[-3000:])
    assert not (evidence / "a1" / "reference.json").exists()
    rc2, out2 = s.run_accept(scratch, "a2", evidence, "--reference",
                             str(evidence / "a1" / "reference.json"),
                             "--reference-sha256", "0" * 64, env=_env())
    _assert_refused(rc2, out2, "reference_missing")


# ---- N5g / N5h: outer-state preservation, run in a disposable outer subprocess --------

SCENARIO = '''
import hashlib, json, os, secrets, subprocess
from pathlib import Path

import pt_support as s


def _tree_ok(hf, head):
    porcelain = subprocess.run(["git", "-C", str(hf), "status", "--porcelain"],
                               capture_output=True, text=True, check=True).stdout
    now = subprocess.run(["git", "-C", str(hf), "rev-parse", "HEAD"],
                         capture_output=True, text=True, check=True).stdout
    return porcelain == "" and now == head


def test_scenario(tmp_path, tmp_path_factory):
    marker = tmp_path / "outer-marker"
    secret = secrets.token_hex(16)
    marker.write_text(secret)
    source = None
    if os.environ.get("PT_N5_MUTATE") == "1":
        source = (s.SCRIPTS / "pt_accept.py").read_text() + (
            "\\n\\ndef allocate_root(base):  # N5h INJECTED shared-root fault\\n"
            "    return Path(os.environ[\\"PT_FAULT_ROOT\\"])\\n")
    hf = s.build_scratch(tmp_path / "scratch", runner_source=source)
    head = subprocess.run(["git", "-C", str(hf), "rev-parse", "HEAD"],
                          capture_output=True, text=True, check=True).stdout
    evidence = tmp_path / "E"
    env = {"HALOFLOW_TEST_DISPOSABLE_CLUSTER": "1",
           "HALOFLOW_SYNTHETIC_PG_BIN": os.environ["HALOFLOW_SYNTHETIC_PG_BIN"],
           "HALOFLOW_TEST_DATABASE_URL": os.environ["PT_N5_URL"],
           "PT_FAULT_ROOT": str(tmp_path_factory.getbasetemp())}
    rc, out = s.run_accept(hf, "a1", evidence, "--workers", "2", env=env)
    assert marker.exists() and marker.read_text() == secret, "outer marker destroyed by a1"
    assert _tree_ok(hf, head), "scratch repo damaged by a1"
    assert rc == 0, out[-3000:]
    ref = evidence / "a1" / "reference.json"
    digest = (evidence / "a1" / "reference.sha256").read_text().split()[0]
    rc, out = s.run_accept(hf, "a2", evidence, "--reference", str(ref),
                           "--reference-sha256", digest, env=env)
    assert marker.exists() and marker.read_text() == secret, "outer marker destroyed by a2"
    assert _tree_ok(hf, head), "scratch repo damaged by a2"
    assert rc == 0, out[-3000:]
    roots = []
    for sub in ("a1", "a2"):
        summary = json.loads((evidence / sub / "summary.json").read_text())
        roots.append(Path(summary["tmp_root"]))
    outer = tmp_path_factory.getbasetemp().resolve()
    record = {"roots": [str(r) for r in roots], "outer_basetemp": str(outer),
              "outer_tmp_path": str(tmp_path.resolve())}
    Path(os.environ["PT_N5_RECORD"]).write_text(json.dumps(record))
    assert roots[0] != roots[1]
    for root in roots:
        r = root.resolve()
        assert not r.is_relative_to(outer) and not outer.is_relative_to(r), (r, outer)
        assert not root.exists(), f"runner root not removed after success: {root}"
'''


def _scenario(tmp_path: Path, sentinel: s.Sentinel, mutate: bool) -> tuple[s.Nested, Path]:
    record = tmp_path / "roots.json"
    run = s.run_nested(
        tmp_path / "outer", {"test_scenario.py": SCENARIO}, with_pt=False,
        env={"PT_N5_URL": sentinel.url, "PT_N5_RECORD": str(record),
             "PT_N5_MUTATE": "1" if mutate else "0"},
        timeout=1800,
    )
    return run, record


def test_n5g_outer_state_survives_inner_runs(tmp_path: Path, sentinel: s.Sentinel) -> None:
    _need_pg()
    assert s.xdist_available(), "pytest-xdist is not installed in this environment (PT dependency)"
    run, record = _scenario(tmp_path, sentinel, mutate=False)
    assert run.rc == 0, run.output[-4000:]
    roots = json.loads(record.read_text())
    assert len(set(roots["roots"])) == 2


def test_n5h_shared_root_fault_destroys_outer_marker(tmp_path: Path, sentinel: s.Sentinel) -> None:
    _need_pg()
    assert s.xdist_available(), "pytest-xdist is not installed in this environment (PT dependency)"
    run, _ = _scenario(tmp_path, sentinel, mutate=True)
    assert run.rc == 1, run.output[-4000:]
    assert "outer marker destroyed by a1" in run.output, run.output[-4000:]
