"""PT rows N3-N5j and N4i: the acceptance runner ``scripts/pt_accept.py`` (PT CP0 v1r4 5.1).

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
import shutil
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
    # RED r2 (Codex 47c1903b F4): the projected phases are the serial phases of exactly
    # the projected nodes, unchanged.
    assert proj["phases"] == {k: serial["phases"][k] for k in proj["collected"]}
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
    # RED r2 (D2 ruling): parse the key up to its own ": " boundary and compare exactly; only
    # the documented CI_PYTEST_* family matches by prefix (the variable's full name).
    keys = []
    for ln in lines:
        rest = ln[len("PT-ACCEPT: refused: "):]
        assert ": " in rest, ("refusal line without '<key>: <detail>'", ln)
        keys.append(rest.split(": ", 1)[0])
    if key == "CI_PYTEST_":
        assert any(k.startswith("CI_PYTEST_") and k.isupper() for k in keys), (key, lines)
    else:
        assert key in keys, (key, lines)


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
# RED r2 (Codex 47c1903b F3). Runner module contract used here: ``main(argv: list[str]) -> int``
# is the CLI entry (``sys.exit(main(sys.argv[1:]))`` under ``__main__``), and ``main`` looks
# ``allocate_root`` up as a module global at call time. The N5h fault is installed by a
# test-only LOADER that imports the real runner, replaces ``allocate_root`` BEFORE calling
# ``main`` and records that the injected root was used; nothing is appended after the entry.

FAULT_LOADER = """
import os, sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pt_accept_real as real  # noqa: E402


def _fault_root(base):  # N5h INJECTED shared-root fault
    root = Path(os.environ["PT_FAULT_ROOT"])
    with open(os.environ["PT_FAULT_USED"], "a") as handle:
        handle.write(str(root) + "\\n")
    return root


real.allocate_root = _fault_root
sys.exit(real.main(sys.argv[1:]))
"""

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


def _digests(d):
    return {str(p.relative_to(d)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(d.rglob("*")) if p.is_file()}


def _root_checks(evidence, sub, outer, step):
    root = Path(json.loads((evidence / sub / "summary.json").read_text())["tmp_root"])
    r = root.resolve()
    assert not r.is_relative_to(outer) and not outer.is_relative_to(r), (step, r, outer)
    assert not root.exists(), f"{step}: runner root not removed after success: {root}"
    return r


def test_scenario(tmp_path, tmp_path_factory):
    marker = tmp_path / "outer-marker"
    secret = secrets.token_hex(16)
    marker.write_text(secret)
    outer = tmp_path_factory.getbasetemp().resolve()
    mutate = os.environ.get("PT_N5_MUTATE") == "1"
    hf = s.build_scratch(tmp_path / "scratch", runner_loader=FAULT_LOADER if mutate else None)
    head = subprocess.run(["git", "-C", str(hf), "rev-parse", "HEAD"],
                          capture_output=True, text=True, check=True).stdout
    evidence = tmp_path / "E"
    env = {"HALOFLOW_TEST_DISPOSABLE_CLUSTER": "1",
           "HALOFLOW_SYNTHETIC_PG_BIN": os.environ["HALOFLOW_SYNTHETIC_PG_BIN"],
           "HALOFLOW_TEST_DATABASE_URL": os.environ["PT_N5_URL"],
           "PT_FAULT_ROOT": str(outer), "PT_FAULT_USED": os.environ["PT_FAULT_USED"]}
    record = {"outer_basetemp": str(outer), "outer_tmp_path": str(tmp_path.resolve())}
    # step a1: checked at its own step
    rc, out = s.run_accept(hf, "a1", evidence, "--workers", "2", env=env)
    assert marker.exists() and marker.read_text() == secret, "outer marker destroyed by a1"
    assert _tree_ok(hf, head), "scratch repo damaged by a1"
    assert rc == 0, out[-3000:]
    record["a1_root"] = str(_root_checks(evidence, "a1", outer, "a1"))
    a1_digests = _digests(evidence / "a1")
    ref = evidence / "a1" / "reference.json"
    digest = (evidence / "a1" / "reference.sha256").read_text().split()[0]
    assert digest == hashlib.sha256(ref.read_bytes()).hexdigest()
    # step a2: checked at its own step, and A1 preserved through it
    rc, out = s.run_accept(hf, "a2", evidence, "--reference", str(ref),
                           "--reference-sha256", digest, env=env)
    assert marker.exists() and marker.read_text() == secret, "outer marker destroyed by a2"
    assert _tree_ok(hf, head), "scratch repo damaged by a2"
    assert rc == 0, out[-3000:]
    record["a2_root"] = str(_root_checks(evidence, "a2", outer, "a2"))
    assert _digests(evidence / "a1") == a1_digests, "A1 evidence changed by a2"
    assert record["a1_root"] != record["a2_root"]
    Path(os.environ["PT_N5_RECORD"]).write_text(json.dumps(record))
'''.replace("FAULT_LOADER", repr(FAULT_LOADER))


def _scenario(tmp_path: Path, sentinel: s.Sentinel, mutate: bool) -> tuple[s.Nested, Path, Path]:
    record = tmp_path / "roots.json"
    used = tmp_path / "fault-used.txt"  # outside the disposable outer basetemp
    run = s.run_nested(
        tmp_path / "outer", {"test_scenario.py": SCENARIO}, with_pt=False,
        env={"PT_N5_URL": sentinel.url, "PT_N5_RECORD": str(record),
             "PT_N5_MUTATE": "1" if mutate else "0", "PT_FAULT_USED": str(used)},
        timeout=1800,
    )
    return run, record, used


def test_n5g_outer_state_survives_inner_runs(tmp_path: Path, sentinel: s.Sentinel) -> None:
    """Passing control: the unmodified runner keeps the outer marker, the scratch tree and
    A1's evidence through both steps; each step's resolved root is disjoint from the outer
    basetemp and removed."""

    _need_pg()
    assert s.xdist_available(), "pytest-xdist is not installed in this environment (PT dependency)"
    run, record, used = _scenario(tmp_path, sentinel, mutate=False)
    assert run.rc == 0, run.output[-4000:]
    roots = json.loads(record.read_text())
    assert roots["a1_root"] != roots["a2_root"]
    assert not used.exists(), "fault loader active in the control"


def test_n5h_shared_root_fault_destroys_outer_marker(tmp_path: Path, sentinel: s.Sentinel) -> None:
    """Negative control in a disposable outer subprocess: with allocate_root replaced by the
    loader to return the outer basetemp, the specific marker-preservation assertion fails,
    and the loader's record proves the injected root was used."""

    _need_pg()
    assert s.xdist_available(), "pytest-xdist is not installed in this environment (PT dependency)"
    run, _, used = _scenario(tmp_path, sentinel, mutate=True)
    assert used.exists(), ("the injected allocate_root was never called", run.output[-4000:])
    assert used.read_text().splitlines()[0], used.read_text()
    assert run.rc == 1, run.output[-4000:]
    assert "outer marker destroyed by a1" in run.output, run.output[-4000:]


# ---- N5i / N5j: runner root ownership (RED r2, Codex 47c1903b F3) ------------------------
# The scratch's serial test tampers with the runner's own root (``<basetemp>/..``) during a
# real a1: the owner file is deleted (missing) or rewritten (mismatch). The runner must then
# refuse to remove that root: exit 1, a line ``PT-ACCEPT: root kept: owner token <missing|
# mismatch>: <root>``, the root and its contents left in place, nothing outside it touched.

TAMPER = '''
from pathlib import Path


def test_tamper(tmp_path_factory):
    root = Path(tmp_path_factory.getbasetemp()).parent
    owner = root / ".pt-accept-owner"
    if {mode!r} == "missing":
        owner.unlink(missing_ok=True)
    else:
        owner.write_text("0" * 32 + " 1\\n")
'''


@pytest.mark.parametrize("mode", ["missing", "mismatch"])
def test_n5i_owner_token_cleanup_refused(
    tmp_path: Path, sentinel: s.Sentinel, mode: str
) -> None:
    _need_pg()
    assert s.xdist_available(), "pytest-xdist is not installed in this environment (PT dependency)"
    keep = tmp_path / "outside-marker"
    keep.write_text("x")
    scratch = s.build_scratch(tmp_path / "scratch", sb_source=TAMPER.format(mode=mode))
    evidence = tmp_path / "E"
    rc, out = s.run_accept(scratch, "a1", evidence, "--workers", "2",
                           env=_env(HALOFLOW_TEST_DATABASE_URL=sentinel.url))
    root: Path | None = None
    try:
        assert rc == 1, (rc, out[-3000:])
        root = Path(json.loads((evidence / "a1" / "summary.json").read_text())["tmp_root"])
        lines = [ln for ln in out.splitlines() if ln.startswith("PT-ACCEPT: root kept: ")]
        assert lines and f"owner token {mode}" in lines[0] and str(root) in lines[0], out[-3000:]
        assert root.exists(), "root removed despite the owner-token failure"
        owner = root / ".pt-accept-owner"
        assert (not owner.exists()) if mode == "missing" else owner.read_text().startswith("0" * 32)
        assert keep.exists()
    finally:
        if root is not None and root.exists():
            s.stop_all_under(root)
            shutil.rmtree(root, ignore_errors=True)


def test_n5j_failed_run_keeps_its_root_and_names_it(tmp_path: Path, sentinel: s.Sentinel) -> None:
    """A failed a1 check keeps the runner's root for diagnosis and prints its path."""

    _need_pg()
    assert s.xdist_available(), "pytest-xdist is not installed in this environment (PT dependency)"
    scratch = s.build_scratch(tmp_path / "scratch", differ=True)
    evidence = tmp_path / "E"
    rc, out = s.run_accept(scratch, "a1", evidence, "--workers", "2",
                           env=_env(HALOFLOW_TEST_DATABASE_URL=sentinel.url))
    root: Path | None = None
    try:
        assert rc == 1, (rc, out[-3000:])
        root = Path(json.loads((evidence / "a1" / "summary.json").read_text())["tmp_root"])
        assert root.exists() and (root / ".pt-accept-owner").exists(), root
        assert str(root) in out, out[-3000:]
    finally:
        if root is not None and root.exists():
            s.stop_all_under(root)
            shutil.rmtree(root, ignore_errors=True)


# ---- N4i: the checks enforced by real runner invocations (RED r2, Codex 47c1903b F4) ----
# Runner contract added for these rows: every failed check prints one line
# ``PT-ACCEPT: check failed: <check>: <detail>`` with <check> in
# {``coverage``, ``status``, ``url_skips``, ``identity``}, and the step exits 1. ``main``
# looks ``coverage_problems`` and ``status_problems`` up as module globals at call time.
# URL skips and a changed end identity are produced for real by the scratch's own test;
# coverage and classification faults are produced by a test-only CHECK_LOADER that hands
# the REAL check a mutated copy of the runner's own input and logs the call and result.

CHECK_LOADER = """
import json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pt_accept_real as real  # noqa: E402

FAULT = os.environ.get("PT_CHECK_FAULT", "")
_coverage, _status = real.coverage_problems, real.status_problems


def _log(check, args, result):
    with open(os.environ["PT_CHECK_CALLS"], "a") as handle:
        handle.write(json.dumps({"check": check, "fault": FAULT, "args": args,
                                 "result": list(result)}) + "\\n")


def coverage_problems(serial, per_module):
    per = dict(per_module)
    names = sorted(per)
    if FAULT == "coverage_missing":
        per.pop(names[-1])
    elif FAULT == "coverage_duplicate":
        node = per[names[0]]["collected"][0]
        rec = dict(per[names[-1]])
        rec["collected"] = [*rec["collected"], node]
        rec["phases"] = {**rec["phases"], node: per[names[0]]["phases"][node]}
        per[names[-1]] = rec
    result = _coverage(serial, per)
    _log("coverage", {"modules": names, "serial_collected": serial["collected"]}, result)
    return result


def status_problems(serial_status, parallel_status):
    par = dict(parallel_status)
    if FAULT == "status":
        other = "NOT_CLEAN" if serial_status != "NOT_CLEAN" else "PASS"
        par = {n: other for n in par}
    result = _status(serial_status, par)
    _log("status", {"serial": serial_status,
                    "parallel": {str(k): v for k, v in parallel_status.items()}}, result)
    return result


real.coverage_problems = coverage_problems
real.status_problems = status_problems
sys.exit(real.main(sys.argv[1:]))
"""

URL_SKIP_SB = '''
import pytest


def test_needs_url():
    pytest.skip("HALOFLOW_TEST_DATABASE_URL is not configured")
'''

IDENTITY_SB = '''
import os
from pathlib import Path


def test_changes_identity():
    if not os.environ.get("PYTEST_XDIST_WORKER"):
        makefile = Path(__file__).resolve().parents[2] / "Makefile"
        makefile.write_text(makefile.read_text() + "# touched during the run\\n")
'''


def _check_lines(out: str) -> dict[str, str]:
    lines = [ln[len("PT-ACCEPT: check failed: "):] for ln in out.splitlines()
             if ln.startswith("PT-ACCEPT: check failed: ")]
    return {ln.split(": ", 1)[0]: ln for ln in lines}


def _drop_root(evidence: Path, sub: str) -> None:
    summary = evidence / sub / "summary.json"
    if summary.exists():
        root = Path(json.loads(summary.read_text()).get("tmp_root", "/nonexistent"))
        if root.exists():
            s.stop_all_under(root)
            shutil.rmtree(root, ignore_errors=True)


def _calls(path: Path) -> list[dict[str, Any]]:
    return [json.loads(ln) for ln in path.read_text().splitlines()] if path.exists() else []


@pytest.mark.parametrize("case", ["url_skips", "identity"])
def test_n4i_a1_real_check_failures(
    tmp_path: Path, sentinel: s.Sentinel, case: str
) -> None:
    """A real database-URL skip, and a real end-identity change (the serial run edits the
    tracked Makefile, so the clean-tree flag differs at the end), each fail a1 with exit 1
    and the named check line; no reference is written."""

    _need_pg()
    assert s.xdist_available(), "pytest-xdist is not installed in this environment (PT dependency)"
    sb = URL_SKIP_SB if case == "url_skips" else IDENTITY_SB
    scratch = s.build_scratch(tmp_path / "scratch", sb_source=sb)
    evidence = tmp_path / "E"
    try:
        rc, out = s.run_accept(scratch, "a1", evidence, "--workers", "2",
                               env=_env(HALOFLOW_TEST_DATABASE_URL=sentinel.url))
        assert rc == 1, (rc, out[-3000:])
        assert case in _check_lines(out), out[-3000:]
        assert not (evidence / "a1" / "reference.json").exists()
    finally:
        _drop_root(evidence, "a1")


@pytest.mark.parametrize(
    "fault", ["none", "status", "coverage_missing", "coverage_duplicate"]
)
def test_n4i_checks_wired_into_the_runner(
    tmp_path: Path, sentinel: s.Sentinel, fault: str
) -> None:
    """``none`` is the passing control (a1 and a2 exit 0; the real checks were called with
    the runner's own data and returned no problem). ``status`` hands the real status check a
    parallel classification that differs from the serial one: a1 exits 1 naming ``status``.
    ``coverage_*`` hand the real coverage check a module set with one module missing, or a
    node in two modules: a2 exits 1 naming ``coverage``."""

    _need_pg()
    assert s.xdist_available(), "pytest-xdist is not installed in this environment (PT dependency)"
    scratch = s.build_scratch(tmp_path / "scratch", runner_loader=CHECK_LOADER)
    evidence = tmp_path / "E"
    calls = tmp_path / "calls.jsonl"
    a1_fault = fault if fault == "status" else ""
    try:
        rc, out = s.run_accept(scratch, "a1", evidence, "--workers", "2", env=_env(
            HALOFLOW_TEST_DATABASE_URL=sentinel.url, PT_CHECK_CALLS=str(calls),
            PT_CHECK_FAULT=a1_fault))
        status_calls = [c for c in _calls(calls) if c["check"] == "status"]
        assert status_calls, ("status_problems never called by a1", out[-3000:])
        serial_status = json.loads(
            (evidence / "a1" / "serial" / "classification.json").read_text())["status"]
        assert status_calls[-1]["args"]["serial"] == serial_status
        assert set(status_calls[-1]["args"]["parallel"]) == {"2"}
        if fault == "status":
            assert rc == 1, (rc, out[-3000:])
            assert status_calls[-1]["result"], status_calls
            assert "status" in _check_lines(out), out[-3000:]
            assert not (evidence / "a1" / "reference.json").exists()
            return
        assert rc == 0, out[-4000:]
        assert status_calls[-1]["result"] == []
        digest = (evidence / "a1" / "reference.sha256").read_text().split()[0]
        rc2, out2 = s.run_accept(
            scratch, "a2", evidence, "--reference", str(evidence / "a1" / "reference.json"),
            "--reference-sha256", digest,
            env=_env(PT_CHECK_CALLS=str(calls), PT_CHECK_FAULT=fault if fault != "none" else ""),
        )
        cov = [c for c in _calls(calls) if c["check"] == "coverage"]
        assert len(cov) == 1, ("coverage_problems not called exactly once by a2", out2[-3000:])
        assert cov[0]["args"]["modules"] == ["tests/sa/test_sa.py", "tests/sb/test_sb.py"]
        if fault == "none":
            assert rc2 == 0, out2[-4000:]
            assert cov[0]["result"] == []
            return
        assert rc2 == 1, (rc2, out2[-3000:])
        assert cov[0]["result"], cov
        assert "coverage" in _check_lines(out2), out2[-3000:]
    finally:
        _drop_root(evidence, "a1")
        _drop_root(evidence, "a2")
