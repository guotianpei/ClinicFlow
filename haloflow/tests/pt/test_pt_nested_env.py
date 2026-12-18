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


# ---- N6: support ownership of nested children (RED r2/r3, Codex 47c1903b F5, fdb8be92 R1) --
# Support self-checks (expected to pass at RED and GREEN). No PT plugin and no PostgreSQL.
# Every owned child here leaves a KEEPER descendant in its process group that IGNORES SIGTERM
# and writes a heartbeat. xdist workers exit by themselves once their controller's channel
# closes, and a SIGTERM-accepting grandchild dies with a group SIGTERM, so only a keeper
# tells "the whole group was stopped and verified empty" from "the leader was joined"
# (Codex fdb8be92 R1 reproduced exactly that gap at 994f59d).

KEEPER = (
    "import os, signal, sys, time\n"
    "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
    "open(sys.argv[2], 'w').write(str(os.getpid()))\n"
    "while True:\n"
    "    open(sys.argv[1], 'w').write(repr(time.time()))\n"
    "    time.sleep(0.1)\n"
)

SLEEPER = """
import os, subprocess, sys, time

def test_sleep_{n}():
    pids = os.environ["PT_PIDS"]
    subprocess.Popen([sys.executable, "-c", {keeper!r}, os.path.join(pids, "hb-{n}"),
                      os.path.join(pids, "k{n}")])
    open(os.path.join(pids, "w" + str(os.getpid())), "w").write("x")
    time.sleep(300)
"""


def _sleeper(n: int) -> str:
    return SLEEPER.format(n=n, keeper=KEEPER)


def _alive(pid: int) -> bool:
    import os

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _members(pids: Path) -> tuple[list[int], list[int]]:
    workers = [int(p.name[1:]) for p in pids.glob("w*")]
    keepers = [int(p.read_text()) for p in pids.glob("k*") if p.read_text()]
    return workers, keepers


def _heartbeats_stopped(pids: Path) -> bool:
    import time

    before = {p.name: p.read_text() for p in pids.glob("hb-*")}
    time.sleep(0.5)
    return before == {p.name: p.read_text() for p in pids.glob("hb-*")}


def _assert_group_gone(pids: Path) -> None:
    workers, keepers = _members(pids)
    assert keepers, "premise: no keeper started"
    s.wait_for(lambda: not any(_alive(w) for w in workers), "xdist workers gone", 30)
    s.wait_for(lambda: not any(_alive(k) for k in keepers), "SIGTERM-ignoring keeper gone", 10)
    assert _heartbeats_stopped(pids), "a keeper is still writing its heartbeat"


def _sleepers(tmp_path: Path) -> tuple[s.Nested, Path]:
    assert s.xdist_available(), "pytest-xdist is not installed in this environment (PT dependency)"
    pids = tmp_path / "pids"
    pids.mkdir()
    run = s.run_nested(
        tmp_path / "w", {"test_s1.py": _sleeper(1), "test_s2.py": _sleeper(2)},
        n="2", with_pt=False, spawn=True, env={"PT_PIDS": str(pids)},
    )
    # If this wait fails, the pt_owned finalizer reaps the registered run (N6c proves it).
    s.wait_for(lambda: len(list(pids.glob("w*"))) == 2 and len(list(pids.glob("hb-*"))) == 2,
               "both sleeper workers and their keepers running", 120)
    return run, pids


def test_n6a_timeout_stops_and_joins_child_and_workers_then_removes_state(tmp_path: Path) -> None:
    run, pids = _sleepers(tmp_path)
    controller = run.extra["popen"]
    workers, keepers = _members(pids)
    assert all(_alive(w) for w in workers + keepers)
    with pytest.raises(AssertionError, match="timed out after 2s") as info:
        s.finish_spawned(run, timeout=2)
    assert controller.poll() is not None, "controller still alive after a timeout"
    _assert_group_gone(pids)
    assert "group killed" in str(info.value), info.value  # SIGTERM was not enough
    assert not run.basetemp.exists(), "basetemp kept after the child was joined"
    assert (run.nodes.parent / "stdout.txt").exists(), "child output not retained"
    assert str(run.nodes.parent) in str(info.value)
    assert not s.is_owned(run)


def test_n6b_finalizer_reaps_a_child_left_at_a_failed_wait(tmp_path: Path) -> None:
    run, pids = _sleepers(tmp_path)
    assert s.is_owned(run)  # registered at creation, before any wait
    reaped = s.reap_owned()
    assert len(reaped) == 1 and "group killed" in reaped[0], reaped
    assert run.extra["popen"].poll() is not None
    _assert_group_gone(pids)
    assert not run.basetemp.exists()
    assert s._OWNED == []


FAILED_SETUP = """
import os
from pathlib import Path

import pt_support as s
import pytest

SLEEPER = {sleeper!r}


@pytest.fixture
def started(tmp_path):
    pids = Path(os.environ["PT_PIDS"])
    s.run_nested(tmp_path / "w", {{"test_s1.py": SLEEPER}}, n="2", with_pt=False,
                 spawn=True, env={{"PT_PIDS": str(pids)}})
    s.wait_for(lambda: len(list(pids.glob("hb-*"))) == 1, "keeper running", 120)
    # INJECTED: a startup condition that never holds; the handle is lost with this frame.
    s.wait_for(lambda: (pids / "never").exists(), "a startup condition that never holds", 2)
    yield


def test_uses_started(started):
    pass
"""


def _child_log(tmp_path: Path) -> Path:
    import os

    return Path(os.environ.get("PT_CHILD_LOG_DIR") or tmp_path / "childlog")


def test_n6c_failed_setup_wait_reaches_the_finalizer(tmp_path: Path) -> None:
    """A real outer pytest (``-p pt_owned``) whose fixture spawns an owned child and then
    fails a startup wait, losing the handle. The pt_owned finalizer must stop the whole
    group (keeper included), fail the teardown naming it, and record the child's output
    under this node."""

    import json

    assert s.xdist_available(), "pytest-xdist is not installed in this environment (PT dependency)"
    pids = tmp_path / "pids"
    pids.mkdir()
    logs = _child_log(tmp_path)
    outer = s.run_nested(
        tmp_path / "outer", {"test_failed_setup.py": FAILED_SETUP.format(sleeper=_sleeper(1))},
        with_pt=False, plugins=("pt_owned",),
        env={"PT_PIDS": str(pids), "PT_CHILD_LOG_DIR": str(logs),
             "PT_PARENT_NODE": s.CURRENT_NODE},
    )
    assert outer.rc != 0
    assert "timed out waiting for a startup condition that never holds" in outer.output
    assert "children still running at teardown (stopped now)" in outer.output, outer.output[-3000:]
    _assert_group_gone(pids)
    rows = [json.loads(ln) for ln in (logs / "index.jsonl").read_text().splitlines()]
    mine = [r for r in rows if r["node"] == s.CURRENT_NODE and r["inner"]
            and r["note"].startswith("reaped:")]
    assert len(mine) == 1, rows
    record = logs / mine[0]["dir"]
    assert (record / "stdout.txt").exists() and (record / "command.json").exists()
    basetemp = next(a for a in json.loads((record / "command.json").read_text())["args"]
                    if a.startswith("--basetemp="))
    assert not Path(basetemp.split("=", 1)[1]).exists(), "inner basetemp kept after the reap"


FAKE_ACCEPT = """
import os, subprocess, sys, time
pids = os.environ["PT_PIDS"]
subprocess.Popen([sys.executable, "-c", {keeper!r}, os.path.join(pids, "hb-1"),
                  os.path.join(pids, "k1")])
time.sleep(300)
"""

FAKE_REACH = """#!/bin/bash
{python} -c {keeper} {pids}/hb-1 {pids}/k1 &
sleep 300
"""


@pytest.mark.parametrize("which", ["accept", "reach"])
def test_n6d_runner_and_reach_timeouts_stop_their_group(tmp_path: Path, which: str) -> None:
    """run_accept and run_reach are owned children too: a timeout stops the whole group
    (a SIGTERM-ignoring keeper included), verifies it empty, keeps the outputs and fails
    naming them. The scripts here are test fakes; the real runner/harness are not needed."""

    import shlex
    import sys

    pids = tmp_path / "pids"
    pids.mkdir()
    hf = tmp_path / "hf"
    (hf / "scripts").mkdir(parents=True)
    evidence = tmp_path / "E"
    evidence.mkdir()
    (hf / "scripts" / "pt_accept.py").write_text(FAKE_ACCEPT.format(keeper=KEEPER))
    (hf / "scripts" / "gate-reachability.sh").write_text(FAKE_REACH.format(
        python=shlex.quote(sys.executable), keeper=shlex.quote(KEEPER),
        pids=shlex.quote(str(pids))))
    with pytest.raises(AssertionError, match="timed out after 3s") as info:
        if which == "accept":
            s.run_accept(hf, "a1", evidence, env={"PT_PIDS": str(pids)}, timeout=3)
        else:
            s.run_reach(hf, tmp_path / "m01.yml", evidence, workers=None, timeout=3)
    assert (pids / "k1").exists(), ("premise: keeper never started", str(info.value))
    _assert_group_gone(pids)
    assert "group killed" in str(info.value), info.value
    out = Path(str(info.value).split("outputs retained at ", 1)[1].split(" and ", 1)[0])
    assert (out / "stdout.txt").exists() and (out / "stderr.txt").exists()
    assert s._OWNED == []


# ---- N6e: normal leader exit (RED r4, Codex f7054c82 R1) ---------------------------------
# A nested pytest that PASSES and exits 0. ``clean``: nothing else in its group; no signal.
# ``drain``: a descendant that accepts SIGTERM but finishes by itself 3 s after it starts;
# it must be allowed to finish (no signal) and ownership released only after it left.
# ``leak``: a SIGTERM-ignoring keeper left running; the helper must stop it, verify the
# group empty, retain output and fail the row naming the leak; state goes only after that.

EXITING = """
import os, subprocess, sys, time

DRAINER = (
    "import sys, time\\n"
    "time.sleep(float(sys.argv[2]))\\n"
    "open(sys.argv[1], 'w').write('finished-naturally')\\n"
)


def test_exits_normally():
    pids = os.environ["PT_PIDS"]
    case = os.environ["PT_CASE"]
    if case == "drain":
        subprocess.Popen([sys.executable, "-c", DRAINER, os.path.join(pids, "drained"), "3"])
    elif case == "leak":
        subprocess.Popen([sys.executable, "-c", {keeper!r}, os.path.join(pids, "hb-1"),
                          os.path.join(pids, "k1")])
        while not os.path.exists(os.path.join(pids, "hb-1")):
            time.sleep(0.05)
"""


@pytest.mark.parametrize("case", ["clean", "drain", "leak"])
def test_n6e_normal_exit_keeps_ownership_until_the_group_is_empty(
    tmp_path: Path, case: str
) -> None:
    pids = tmp_path / "pids"
    pids.mkdir()
    run = s.run_nested(
        tmp_path / "w", {"test_exit.py": EXITING.format(keeper=KEEPER)}, with_pt=False,
        spawn=True, env={"PT_PIDS": str(pids), "PT_CASE": case},
    )
    owned = run.extra["owned"]
    if case == "leak":
        with pytest.raises(AssertionError, match="left live members in its process group") as info:
            s.finish_spawned(run, timeout=120)
        assert run.rc == 0, "premise: the controller passed and exited 0"
        assert "LEAK" in owned.how and "group killed" in owned.how, owned.how
        _assert_group_gone(pids)
        assert (run.nodes.parent / "stdout.txt").exists(), "child output not retained"
        assert str(run.nodes.parent) in str(info.value)
        assert "1 passed" in (run.nodes.parent / "stdout.txt").read_text()
    else:
        s.finish_spawned(run, timeout=120)
        assert run.rc == 0, run.output[-3000:]
        assert "1 passed" in run.output, run.output[-3000:]
        if case == "clean":
            assert owned.how == "exited; group empty", owned.how
        else:
            assert owned.how == "exited; group drained", owned.how
            assert (pids / "drained").read_text() == "finished-naturally", "drainer was signalled"
    assert not run.basetemp.exists()
    assert not s.is_owned(run)
