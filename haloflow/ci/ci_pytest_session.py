"""pytest plugin: record how the session ended (diagnostic, CI only).

Loaded only by the gated CI pytest step, through that step's environment
(``-p ci_pytest_session`` with ``ci/`` on ``PYTHONPATH``; that directory holds
only this plugin and the expected-red manifest, so nothing else is shadowed), and only when
``CI_PYTEST_SESSION_FILE`` names an output path. It changes nothing about how
tests run or how pytest exits; at session finish it writes one small JSON file:

    {"exitstatus": int, "testscollected": int, "testsfailed": int}

``exitstatus`` is pytest's own final exit status as passed to
``pytest_sessionfinish`` (0 ok, 1 tests failed, 2 interrupted, 3 internal error,
4 usage error, 5 no tests collected). scripts/ci_test_report.py uses it to tell
an ordinary red run from an interrupted or incomplete one, which the GitHub step
outcome ("failure" for every non-zero exit) cannot.

The record is written atomically (temporary file in the same directory, fsync,
``os.replace``), so a reader never sees a partial file. On an xdist worker
(``PYTEST_XDIST_WORKER`` set) nothing is written; only the controlling process writes.
``ci/`` also holds ci_pytest_nodes.py (the node record, RF); neither shadows anything.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

import pytest

ENV = "CI_PYTEST_SESSION_FILE"
WORKER_ENV = "PYTEST_XDIST_WORKER"


# Run after the other sessionfinish implementations, so their effect on the run
# is already final when the record is written. (The former cast around hookimpl is
# redundant with the typed pytest 9 decorator; mypy reported redundant-cast.)
@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session: pytest.Session, exitstatus: int | pytest.ExitCode) -> None:
    target = os.environ.get(ENV)
    if not target or os.environ.get(WORKER_ENV):
        return
    record = {
        "exitstatus": int(exitstatus),
        "testscollected": int(session.testscollected),
        "testsfailed": int(session.testsfailed),
    }
    write_atomic(Path(target), record)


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
