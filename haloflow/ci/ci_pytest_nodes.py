"""pytest plugin: record the exact collected node ids and per-phase signatures (CI only).

Loaded only by the gated CI pytest step (``-p ci_pytest_nodes`` with ``ci/`` on
``PYTHONPATH``) and only when ``CI_PYTEST_NODES_FILE`` names an output path. It changes
nothing about how tests run or how pytest exits. On an xdist worker
(``PYTEST_XDIST_WORKER`` set) it writes nothing; only the controlling process writes.

At session finish it writes one JSON record, atomically (temporary file in the same
directory, fsync, ``os.replace``), so a reader sees either the previous complete file or
the new complete file, never a partial one::

    {"schema": "haloflow.pytest-nodes/v1",
     "exitstatus": int,
     "options": {"runxfail": bool, "xfail_strict": bool},
     "collected": [nodeid, ...],
     "collection_errors": [str, ...],
     "phases": {nodeid: [[when, outcome, raised, wasxfail], ...]}}

``raised`` is ``call.excinfo is not None`` for that phase; ``wasxfail`` is whether the
final report carries ``wasxfail``. Both are read in a ``pytest_runtest_makereport``
wrapper marked ``tryfirst``: the outermost wrapper, so it sees the report after pytest's
skipping plugin has rewritten it (strict XPASS is ``failed`` with ``raised`` False). The
values travel on the report (``haloflow_sem``) and are recorded in
``pytest_runtest_logreport``.

``options.xfail_strict`` is the EFFECTIVE default strictness as pytest applies it:
``xfail_strict`` if it is set (not None), otherwise ``strict``.

Scope: serial runs. Under xdist the controller does not collect, so ``collected`` stays
empty and the record is invalid (fail closed) until the parallel package (PT) adds the
controller-side collection; this plugin does not claim xdist support.

scripts/ci_compare_nodes.py validates and compares these records.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest

ENV = "CI_PYTEST_NODES_FILE"
WORKER_ENV = "PYTEST_XDIST_WORKER"
SCHEMA = "haloflow.pytest-nodes/v1"

_collected: list[str] = []
_collection_errors: list[str] = []
_phases: dict[str, list[list[Any]]] = {}


def _active() -> bool:
    return bool(os.environ.get(ENV)) and not os.environ.get(WORKER_ENV)


def write_atomic(path: Path, data: dict[str, Any]) -> None:
    """Write JSON to ``path`` so readers never see a partial file."""

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(json.dumps(data, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def effective_xfail_strict(config: pytest.Config) -> bool:
    raw = config.getini("xfail_strict")
    if raw is not None:
        return bool(raw)
    try:
        return bool(config.getini("strict"))
    except ValueError:  # pytest without the ``strict`` ini option
        return False


def pytest_sessionstart(session: pytest.Session) -> None:
    _collected.clear()
    _collection_errors.clear()
    _phases.clear()


def pytest_collectreport(report: pytest.CollectReport) -> None:
    if report.failed:
        _collection_errors.append(report.nodeid or str(report.fspath))


def pytest_collection_finish(session: pytest.Session) -> None:
    _collected[:] = [item.nodeid for item in session.items]


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[None]
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    report = yield
    report.haloflow_sem = {  # type: ignore[attr-defined]
        "v": 1,
        "raised": call.excinfo is not None,
        "wasxfail": hasattr(report, "wasxfail"),
    }
    return report


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    sem = getattr(report, "haloflow_sem", None)
    if isinstance(sem, dict) and sem.get("v") == 1:
        raised, wasxfail = sem.get("raised"), sem.get("wasxfail")
    else:  # recorded as invalid (non-bool) rather than guessed
        raised, wasxfail = None, None
    _phases.setdefault(report.nodeid, []).append([report.when, report.outcome, raised, wasxfail])


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session: pytest.Session, exitstatus: int | pytest.ExitCode) -> None:
    if not _active():
        return
    record = {
        "schema": SCHEMA,
        "exitstatus": int(exitstatus),
        "options": {
            "runxfail": bool(session.config.getoption("runxfail", False)),
            "xfail_strict": effective_xfail_strict(session.config),
        },
        "collected": list(_collected),
        "collection_errors": list(_collection_errors),
        "phases": {node: list(phases) for node, phases in _phases.items()},
    }
    write_atomic(Path(os.environ[ENV]), record)
