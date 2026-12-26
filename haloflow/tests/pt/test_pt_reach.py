"""PT rows R1-R6: gate reachability in parallel mode (PT-R5; v2r1 R3.3/R3.4; D7 line).

The harness runs in a scratch git repository laid out like ``haloflow/`` (Makefile,
``src/haloflow``, ``tests/m01``, ``tests/m02``, a conftest registering the committed PT
plugin) with a workflow copy whose gate test line is the D7 opt-in line, so the resolved
parallel command, specimen detection and collection-error refusal run for real without the
full suite. Agreement-check contract: a resolved test line containing ``-n <N>`` requires
``HALOFLOW_TEST_WORKERS=<N>`` for ``--rows test-ci`` and the variable ABSENT for every other
row; a mismatch is logged as ``C12: ...`` and exits nonzero before any gate command runs.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pt_support as s
import pytest

D7_LINE = "$VENV/bin/pytest tests/m01 tests/m02 -n 2 --dist loadfile --max-worker-restart=0 -q -rA"
WORKFLOW = f"""jobs:
  verify-m01:
    steps:
      # gate-reachability: lint
      - run: $VENV/bin/ruff check src
      # gate-reachability: type
      - run: $VENV/bin/mypy src
      # gate-reachability: test
      - run: {D7_LINE}
"""
MAKEFILE = """VENV ?= .venv
LINT_PATHS = src tests/conftest.py
test:
\t$(VENV)/bin/pytest tests/m01 tests/m02 -q
test-unit:
\t$(VENV)/bin/pytest tests/m01 tests/m02 -q
lint:
\t$(VENV)/bin/ruff check src
type:
\t$(VENV)/bin/mypy src
"""
PLAIN = "def test_ok():\n    assert True\n"
# RED r5 (Codex 2749f72d): the generated module imports os itself, so the baseline collects
# cleanly and only the specimen's presence raises the collection error (control: R5c below).
BROKEN_DURING_SPECIMEN = '''
import os

if os.path.exists(os.path.join(os.path.dirname(__file__), "test_c09_specimen.py")):
    raise ImportError("collection error injected while the specimen exists")

def test_fine():
    assert True
'''


def _scratch(where: Path, *, broken: bool = False) -> tuple[Path, Path]:
    hf = where / "haloflow"
    files = {
        "Makefile": MAKEFILE,
        "src/haloflow/__init__.py": "",
        "tests/conftest.py": s.pt_conftest(),
        "tests/m01/test_m01_plain.py": PLAIN,
        "tests/m02/test_m02_plain.py": PLAIN,
        ".gitignore": "__pycache__/\n*.pyc\n",
    }
    if broken:
        files["tests/m02/test_m02_broken.py"] = BROKEN_DURING_SPECIMEN
    s.write_files(hf, files)
    (hf / "scripts").mkdir()
    shutil.copyfile(s.SCRIPTS / "gate-reachability.sh", hf / "scripts" / "gate-reachability.sh")
    (hf / "scripts" / "gate-reachability.sh").chmod(0o755)
    # amendment P2 v1r2 (P2-R3): the harness's recovery pass predicate is a committed file
    (hf / "ci").mkdir()
    shutil.copyfile(s.HALOFLOW / "ci" / "ci_recovery_check.py", hf / "ci" / "ci_recovery_check.py")
    workflow = where / ".github" / "workflows" / "m01.yml"
    s.write_files(where, {".github/workflows/m01.yml": WORKFLOW})
    git = ["git", "-C", str(where), "-c", "user.name=pt", "-c", "user.email=pt@example.invalid"]
    subprocess.run(["git", "init", "-q", str(where)], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "scratch"], check=True)
    return hf, workflow


def _harness(hf: Path, workflow: Path, evidence: Path, *args: str,
             workers: str | None) -> tuple[int, str]:
    # RED r3 (Codex fdb8be92 R1/R3): an owned child with full recorded output and artifacts.
    return s.run_reach(hf, workflow, evidence, *args, workers=workers)


def _need() -> None:
    assert s.xdist_available(), "pytest-xdist is not installed in this environment (PT dependency)"
    s.pg_bin()


@pytest.mark.parametrize("part", ["a", "b"], ids=["r1_part_a", "r2_part_b"])
def test_r1_r2_parallel_line_detects_specimen(tmp_path: Path, part: str) -> None:
    _need()
    hf, workflow = _scratch(tmp_path / "repo")
    rc, log = _harness(hf, workflow, tmp_path / "E", "--rows", "test-ci", "--part", part,
                       workers="2")
    assert rc == 0, log[-4000:]
    assert f"PASS (test-ci, part {part})" in log
    node = "tests/m02/test_c09_specimen.py" if part == "a" else "tests/m01/test_c09_twin.py"
    assert f"'{node}::test_specimen' failed on its assertion" in log, log[-4000:]
    assert D7_LINE in log


def test_r3_parallel_line_without_workers_env_fails_agreement(tmp_path: Path) -> None:
    hf, workflow = _scratch(tmp_path / "repo")
    rc, log = _harness(hf, workflow, tmp_path / "E", "--rows", "test-ci", "--part", "a",
                       workers=None)
    assert rc != 0
    assert "C12" in log and "HALOFLOW_TEST_WORKERS" in log, log[-4000:]
    assert "baseline" not in log


@pytest.mark.parametrize("value", ["2", ""], ids=["set", "set_empty"])
def test_r4_make_row_with_workers_env_fails_agreement(tmp_path: Path, value: str) -> None:
    hf, workflow = _scratch(tmp_path / "repo")
    rc, log = _harness(hf, workflow, tmp_path / "E", "--rows", "test-make", "--part", "a",
                       workers=value)
    assert rc != 0
    assert "C12" in log, log[-4000:]
    assert "baseline" not in log


def test_r5_collection_error_in_parallel_mode_refused(tmp_path: Path) -> None:
    _need()
    hf, workflow = _scratch(tmp_path / "repo", broken=True)
    rc, log = _harness(hf, workflow, tmp_path / "E", "--rows", "test-ci", "--part", "a",
                       workers="2")
    assert rc != 0
    assert "NameError" not in log, log[-4000:]
    assert "a collection error, not an assertion failure" in log, log[-4000:]


def _collect(where: Path) -> tuple[int, str]:
    args = [sys.executable, "-I", "-m", "pytest", "--collect-only", "-q",
            "-p", "no:cacheprovider", "-c", str(where / "pytest.ini"), "--rootdir", str(where),
            str(where)]
    env = s.child_env()
    proc = subprocess.run(args, cwd=where, env=env, capture_output=True, text=True,
                          check=False, timeout=120)
    s.record_child("r5c-collect", args, str(where), env, proc.returncode, proc.stdout,
                   proc.stderr)
    return proc.returncode, proc.stdout + proc.stderr


def test_r5c_broken_module_control_no_pg(tmp_path: Path) -> None:
    """RED r5 (Codex 2749f72d): no-PG control for the R5 fixture. Without the specimen the
    generated module collects cleanly; with the specimen present it raises the injected
    ImportError (not a NameError) at collection."""

    where = tmp_path / "c"
    s.write_files(where, {"pytest.ini": "[pytest]\n",
                          "test_m02_broken.py": BROKEN_DURING_SPECIMEN})
    rc, out = _collect(where)
    assert rc == 0, out[-4000:]
    assert "test_m02_broken.py::test_fine" in out, out[-4000:]
    assert "Error" not in out, out[-4000:]

    (where / "test_c09_specimen.py").write_text("def test_specimen():\n    assert False\n")
    rc, out = _collect(where)
    assert rc != 0, out[-4000:]
    assert "ImportError" in out and "collection error injected while the specimen exists" in out, (
        out[-4000:])
    assert "NameError" not in out, out[-4000:]


def test_r6_selftest_includes_agreement_cases(tmp_path: Path) -> None:
    hf, workflow = _scratch(tmp_path / "repo")
    rc, log = _harness(hf, workflow, tmp_path / "E", "--selftest", workers=None)
    assert rc == 0, log[-4000:]
    assert "SELFTEST PASS" in log
    assert log.count("selftest C12") >= 3, log[-4000:]
