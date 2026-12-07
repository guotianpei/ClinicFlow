"""Shared support for the RF (reporter fix) tests. Synthetic, no database.

Contract pinned by these tests (Codex ALIGN 06149613 on RF CP0 r1; plan v2 + v2r1):

Node record written by ``ci/ci_pytest_nodes.py`` (``-p ci_pytest_nodes``, ``ci/`` on
PYTHONPATH, output path in ``CI_PYTEST_NODES_FILE``), controller only, atomically::

    {"schema": "haloflow.pytest-nodes/v1",
     "exitstatus": int,
     "options": {"runxfail": bool, "xfail_strict": bool},
     "collected": [nodeid, ...],
     "collection_errors": [str, ...],
     "phases": {nodeid: [[when, outcome, raised, wasxfail], ...]}}

``scripts/ci_compare_nodes.py``:
  ``load(path) -> dict`` raises ``RecordMissing`` / ``RecordInvalid``;
  ``problems(record) -> list[str]`` (empty = valid);
  ``compare(a, b) -> Result`` with ``.status`` in {"equal", "different", "invalid",
  "incomparable"} and ``.diffs: list[str]``;
  CLI ``python -I scripts/ci_compare_nodes.py A B`` exits 0 only for "equal"; it prints a
  line ``status: <status>`` and every diff/problem line (each naming the node ids, option
  names or fields involved). A missing file prints "missing" and exits nonzero. The CLI,
  not the reporter, is the enforcing boundary (RF-3).

``scripts/ci_test_report.py``: ``build(..., nodes=None, require_nodes=False)``; the report
gains ``node_source`` ("node-record" | "junit-only" | "refused"), ``ambiguous_nodes``
(sorted collected ids that cannot be mapped 1:1) and ``node_mismatches`` (sorted ids whose
JUnit outcome disagrees with the node record). A required record that is missing,
malformed or fails ``problems()`` gives status UNKNOWN with the cause in ``reason``; it
never falls back to the JUnit-only path.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

HALOFLOW = Path(__file__).resolve().parents[2]
SCRIPTS = HALOFLOW / "scripts"
PLUGIN_DIR = HALOFLOW / "ci"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
BASELINE_REPORTER = FIXTURES / "baseline_ci_test_report_40388e9.py"
BASELINE_REPORTER_SHA256 = "7e123d8c2f8b169f56832d96b50766d13a686c7a44142cd1db51fd96c5503746"
SHA = "3ae9404534cf6d41c67dd6a2e4a40253a7947499"

for _p in (str(SCRIPTS), str(PLUGIN_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def comparator() -> ModuleType:
    """Import scripts/ci_compare_nodes.py fresh (absent before RF GREEN: the row fails)."""
    return importlib.import_module("ci_compare_nodes")


def reporter() -> ModuleType:
    return importlib.import_module("ci_test_report")


def baseline_reporter() -> ModuleType:
    spec = importlib.util.spec_from_file_location("rf_baseline_reporter", BASELINE_REPORTER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["rf_baseline_reporter"] = module
    spec.loader.exec_module(module)
    loaded: ModuleType = module
    return loaded


def nodes_plugin() -> ModuleType:
    return importlib.import_module("ci_pytest_nodes")


def session_plugin() -> ModuleType:
    return importlib.import_module("ci_pytest_session")


@dataclass
class Run:
    rc: int
    junit: Path
    session: Path
    nodes: Path
    stdout: str
    stderr: str

    def record(self) -> dict[str, Any]:
        loaded: dict[str, Any] = json.loads(self.nodes.read_text())
        return loaded


def run_pytest(
    workdir: Path,
    files: dict[str, str],
    *,
    env: dict[str, str] | None = None,
    extra: list[str] | None = None,
    ini: str | None = None,
    nodes: bool = True,
    targets: list[str] | None = None,
    tag: str = "run",
) -> Run:
    """Run real pytest in ``workdir`` on synthetic files with the CI plugins loaded as the
    workflow loads them. ``tag`` keeps artifacts of several runs in one directory apart."""

    workdir.mkdir(parents=True, exist_ok=True)
    for name, body in files.items():
        path = workdir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
    if ini is not None:
        (workdir / "pytest.ini").write_text("[pytest]\n" + ini + "\n")
    junit = workdir / f"{tag}.junit.xml"
    session = workdir / f"{tag}.session.json"
    record = workdir / f"{tag}.nodes.json"
    for stale in (junit, session, record):
        if stale.exists():
            stale.unlink()
    base = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "CI_PYTEST_"))}
    base.update(env or {})
    base["PYTHONPATH"] = os.pathsep.join([str(PLUGIN_DIR), str(workdir)])
    base["CI_PYTEST_SESSION_FILE"] = str(session)
    args = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        "-p",
        "ci_pytest_session",
    ]
    if nodes:
        base["CI_PYTEST_NODES_FILE"] = str(record)
        args += ["-p", "ci_pytest_nodes"]
    args += ["-o", "junit_family=xunit1", f"--junitxml={junit}", *(extra or [])]
    args += (
        targets
        if targets is not None
        else sorted(n for n in files if Path(n).name.startswith("test_"))
    )
    proc = subprocess.run(args, cwd=workdir, env=base, capture_output=True, text=True, check=False)
    output = proc.stdout + proc.stderr
    for plugin in ("ci_pytest_nodes", "ci_pytest_session"):
        # Make the RED reason explicit: an absent plugin is a named failure, not a bare exit code.
        assert f"No module named '{plugin}'" not in output, (
            f"plugin ci/{plugin}.py is absent:\n{output[-1500:]}"
        )
    return Run(proc.returncode, junit, session, record, proc.stdout, proc.stderr)


def manifest(workdir: Path, entries: list[str]) -> Path:
    path = workdir / "manifest.json"
    path.write_text(
        json.dumps(
            {
                "source_ref": SHA,
                "scope": "synthetic",
                "entries": [{"node": n, "rationale": "synthetic"} for n in entries],
            }
        )
    )
    return path


def cli(a: Path, b: Path) -> tuple[int, str]:
    """Run the enforcing comparator CLI exactly as CI does; return (exit code, stdout+stderr)."""
    proc = subprocess.run(
        [sys.executable, "-I", str(SCRIPTS / "ci_compare_nodes.py"), str(a), str(b)],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode, proc.stdout + proc.stderr


def persist(workdir: Path, name: str, record: dict[str, Any]) -> Path:
    """Write an (injected) record to disk so the CLI reads the same bytes the API saw."""
    path = workdir / f"{name}.nodes.json"
    path.write_text(json.dumps(record))
    return path


def edited(record: dict[str, Any], **changes: Any) -> dict[str, Any]:
    """INJECTED provenance: a deep copy of a real-run record with an explicit edit."""

    copy: dict[str, Any] = json.loads(json.dumps(record))
    copy.update(changes)
    return copy


def phases_of(record: dict[str, Any], suffix: str) -> list[list[Any]]:
    matches = [n for n in record["phases"] if n.endswith(suffix)]
    assert len(matches) == 1, (suffix, matches)
    value: list[list[Any]] = record["phases"][matches[0]]
    return value
