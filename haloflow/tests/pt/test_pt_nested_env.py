"""PT rows N1-N2: nested-run environment contract and one path list (PT CP0 D6).

N1a exercises the frozen support helper itself (expected to pass at RED and GREEN). N1b
needs the PT plugin and xdist. N2 reads the committed workflow and Makefile.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pt_support as s
import pytest

OUTER = {
    "PYTEST_XDIST_WORKER": "gw7",
    "PYTEST_XDIST_WORKER_COUNT": "8",
    "PYTEST_XDIST_TESTRUNUID": "outer",
    "PYTEST_ADDOPTS": "-p something_outer",
    "PYTEST_CURRENT_TEST": "outer::test (call)",
    "CI_PYTEST_NODES_FILE": "/nonexistent/outer/nodes.json",
    "CI_PYTEST_SESSION_FILE": "/nonexistent/outer/session.json",
    "CI_PYTEST_XDIST_FILE": "/nonexistent/outer/xdist.json",
    "HALOFLOW_TEST_WORKERS": "8",
    "HALOFLOW_TEST_PT_MANIFEST": "/nonexistent/outer/manifest.json",
    "HALOFLOW_TEST_PT_TOKEN": "outer-token",
    "HALOFLOW_TEST_DATABASE_URL": "postgresql://postgres@127.0.0.1:1/haloflow_test_outer",
    "HALOFLOW_MIGRATION_DATABASE_URL": "postgresql://postgres@127.0.0.1:1/haloflow_test_outer",
    "HALOFLOW_TEST_SERIAL_URL_IGNORED": "postgresql://outer",
    "HALOFLOW_TEST_PT_EVIDENCE": "/nonexistent/outer/evidence.json",
    "HALOFLOW_TEST_PT_ROOT": "/nonexistent/outer/root",
    "PT_INJECT": "{}",
}


def test_n1a_child_env_removes_every_outer_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in OUTER.items():
        monkeypatch.setenv(key, value)
    env = s.child_env(EXPLICIT_ONE="1")
    leaked = sorted(k for k in env if k in OUTER)
    assert leaked == [], leaked
    assert env["EXPLICIT_ONE"] == "1"
    assert env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == "1"
    assert set(env) <= set(s.CARRIED_ENV) | {"EXPLICIT_ONE", "PYTEST_DISABLE_PLUGIN_AUTOLOAD"}


def test_n1b_child_run_owns_its_invocation_and_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert s.xdist_available(), "pytest-xdist is not installed in this environment (PT dependency)"
    s.pg_bin()
    for key, value in OUTER.items():
        monkeypatch.setenv(key, value)
    root = s.short_root("ptr-")
    try:
        run = s.run_nested(
            tmp_path, {"test_x.py": "def test_x():\n    pass\n"}, workers=2, n="2",
            env={"HALOFLOW_TEST_PT_ROOT": str(root)},
        )
        assert run.rc == 0, run.output[-3000:]
        assert run.nodes.is_relative_to(tmp_path) and run.nodes.exists()
        assert not Path(OUTER["CI_PYTEST_NODES_FILE"]).exists()
        evidence = run.pt_evidence()
        assert evidence["token"] != OUTER["HALOFLOW_TEST_PT_TOKEN"]
        assert evidence["serial_url_ignored"] is None
        assert Path(evidence["manifest_path"]).is_relative_to(root)
    finally:
        leftover = s.stop_all_under(root)
        assert leftover == []


def _gate_paths(workflow: str) -> list[str]:
    lines = workflow.splitlines()
    marker = re.compile(r"^\s*# gate-reachability: test\s*$")
    marks = [i for i, line in enumerate(lines) if marker.match(line)]
    assert len(marks) == 1
    command = lines[marks[0] + 1].split("- run:", 1)[1].strip()
    words = command.split()
    assert words[0] == "$VENV/bin/pytest"
    return [w for w in words[1:] if w.startswith("tests/")]


def _make_paths(makefile: str) -> list[str]:
    match = re.search(r"^PT_PATHS\s*[:?]?=\s*(.+)$", makefile, re.MULTILINE)
    assert match, "Makefile defines no PT_PATHS"
    return match.group(1).split()


def test_n2_one_path_list() -> None:
    workflow = (s.HALOFLOW.parent / ".github" / "workflows" / "m01.yml").read_text()
    makefile = (s.HALOFLOW / "Makefile").read_text()
    assert _gate_paths(workflow) == list(s.PT_PATHS)
    assert _make_paths(makefile) == list(s.PT_PATHS)
    assert re.search(r"^test-par:", makefile, re.MULTILINE), "Makefile has no test-par target"
    assert "$(PT_PATHS)" in makefile.split("test-par:", 1)[1].split("\n\n", 1)[0]
    assert "pt-equivalence:" in workflow and "scripts/pt_accept.py a1" in workflow
    assert json.dumps(list(s.PT_PATHS))  # the frozen list itself is eight paths
    assert len(s.PT_PATHS) == 8


# ---- N6: support ownership of nested children (RED r2, Codex 47c1903b F5) ---------------
# Support self-checks (expected to pass at RED and GREEN). A real nested pytest with two
# xdist workers records its pids and sleeps; no PT plugin and no PostgreSQL are involved.

# RED r2 probe finding: xdist workers exit by themselves once the controller's channel
# closes, so "workers gone" alone did not tell a process-group stop from a leader-only kill.
# Each sleeper also starts a grandchild in the same process group that outlives its parent;
# only stopping the whole group removes it.
SLEEPER = '''
import os, subprocess, time

def test_sleep_{n}():
    grandchild = subprocess.Popen(["sleep", "300"])
    open(os.path.join(os.environ["PT_PIDS"], "g" + str(grandchild.pid)), "w").write("x")
    open(os.path.join(os.environ["PT_PIDS"], str(os.getpid())), "w").write("x")
    time.sleep(300)
'''


def _alive(pid: int) -> bool:
    import os

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _sleepers(tmp_path: Path) -> tuple[s.Nested, Path]:
    assert s.xdist_available(), "pytest-xdist is not installed in this environment (PT dependency)"
    pids = tmp_path / "pids"
    pids.mkdir()
    run = s.run_nested(
        tmp_path / "w", {"test_s1.py": SLEEPER.format(n=1), "test_s2.py": SLEEPER.format(n=2)},
        n="2", with_pt=False, spawn=True, env={"PT_PIDS": str(pids)},
    )
    s.wait_for(lambda: len(list(pids.iterdir())) == 4, "both sleeper workers running", 120)
    return run, pids


def _members(pids: Path) -> tuple[list[int], list[int]]:
    names = [p.name for p in pids.iterdir()]
    return ([int(n) for n in names if not n.startswith("g")],
            [int(n[1:]) for n in names if n.startswith("g")])


def test_n6a_timeout_stops_and_joins_child_and_workers_then_removes_state(tmp_path: Path) -> None:
    run, pids = _sleepers(tmp_path)
    controller = run.extra["popen"]
    workers, grandchildren = _members(pids)
    assert all(_alive(w) for w in workers + grandchildren)
    with pytest.raises(AssertionError, match="timed out after 2s") as info:
        s.finish_spawned(run, timeout=2)
    assert controller.poll() is not None, "controller still alive after a timeout"
    s.wait_for(lambda: not any(_alive(w) for w in workers), "xdist workers gone", 30)
    s.wait_for(lambda: not any(_alive(g) for g in grandchildren), "process group stopped", 10)
    assert not run.basetemp.exists(), "basetemp kept after the child was joined"
    assert (run.nodes.parent / "stdout.txt").exists(), "child output not retained"
    assert str(run.nodes.parent) in str(info.value)
    assert run not in s._OWNED


def test_n6b_finalizer_reaps_a_child_left_at_a_failed_wait(tmp_path: Path) -> None:
    run, pids = _sleepers(tmp_path)
    workers, grandchildren = _members(pids)
    assert run in s._OWNED  # registered at creation, before any wait
    reaped = s.reap_owned()
    assert len(reaped) == 1 and ("terminated" in reaped[0] or "killed" in reaped[0]), reaped
    assert run.extra["popen"].poll() is not None
    s.wait_for(lambda: not any(_alive(w) for w in workers), "xdist workers gone", 30)
    s.wait_for(lambda: not any(_alive(g) for g in grandchildren), "process group stopped", 10)
    assert not run.basetemp.exists()
    assert s._OWNED == []
