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
