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

Under xdist (PT, D4) the controller does not collect itself. ``collected`` is the common
list the workers report through ``pytest_xdist_node_collection_finished``, and the record
keeps exactly the six keys. Every completeness problem appends one ``xdist: ...`` entry to
``collection_errors``, which the unchanged comparator and reporter refuse:

  ``xdist: worker <id> sent no collection``
  ``xdist: worker <id> collection differs from <first id> (...)``
  ``xdist: worker <id> went down with error``
  ``xdist: worker <id> has no testnodedown``
  ``xdist: crash item <nodeid> on worker <id>``
  ``xdist: worker id <id> started twice``

When ``CI_PYTEST_XDIST_FILE`` is set and xdist is active, the controller also writes a
metadata artifact (evidence only; ``problems`` equals those entries, in order)::

    {"schema": "haloflow.pytest-xdist/v1",
     "workers": {id: {"collected": n, "collection_sha256": h, "down_error": str | None}},
     "crash_items": [{"nodeid": ..., "worker": ...}], "starts": {id: n}, "problems": [...]}

The xdist hooks call the module-level seams ``_on_collection_finished``,
``_on_testnodedown`` and ``_on_logreport`` (test fault injection patches these). Serial
behaviour is unchanged: no xdist hook fires and no metadata file is written.

scripts/ci_compare_nodes.py validates and compares these records.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import tempfile
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest

ENV = "CI_PYTEST_NODES_FILE"
WORKER_ENV = "PYTEST_XDIST_WORKER"
SCHEMA = "haloflow.pytest-nodes/v1"
XDIST_ENV = "CI_PYTEST_XDIST_FILE"
XDIST_SCHEMA = "haloflow.pytest-xdist/v1"

_collected: list[str] = []
_collection_errors: list[str] = []
_phases: dict[str, list[list[Any]]] = {}
# xdist controller state (PT D4)
_worker_ids: dict[str, list[str]] = {}
_downs: dict[str, str | None] = {}
_starts: dict[str, int] = {}
_crash_items: list[dict[str, str]] = []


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


# The metadata artifact is published through the writer as defined here, not through the
# module attribute ``write_atomic`` (the node record's seam), so a fault injected into the
# node record's publication cannot reach the metadata file.
_write_metadata = write_atomic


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
    _worker_ids.clear()
    _downs.clear()
    _starts.clear()
    _crash_items.clear()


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
    _on_logreport(report)


def _on_logreport(report: pytest.TestReport) -> None:
    sem = getattr(report, "haloflow_sem", None)
    if isinstance(sem, dict) and sem.get("v") == 1:
        raised, wasxfail = sem.get("raised"), sem.get("wasxfail")
    else:  # recorded as invalid (non-bool) rather than guessed
        raised, wasxfail = None, None
    _phases.setdefault(report.nodeid, []).append([report.when, report.outcome, raised, wasxfail])


def _worker_id(node: Any) -> str:
    return str(node.gateway.id)


def _on_collection_finished(worker_id: str, ids: list[str]) -> None:
    _worker_ids[worker_id] = list(ids)


def _on_testnodedown(worker_id: str, error: object) -> None:
    _downs[worker_id] = None if error is None else str(error)


@pytest.hookimpl(optionalhook=True)
def pytest_testnodeready(node: Any) -> None:
    worker = _worker_id(node)
    _starts[worker] = _starts.get(worker, 0) + 1


@pytest.hookimpl(optionalhook=True)
def pytest_xdist_node_collection_finished(node: Any, ids: list[str]) -> None:
    _on_collection_finished(_worker_id(node), list(ids))


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node: Any, error: object) -> None:
    _on_testnodedown(_worker_id(node), error)


@pytest.hookimpl(optionalhook=True)
def pytest_handlecrashitem(crashitem: str, report: Any, sched: Any) -> None:
    node = getattr(report, "node", None)
    worker = _worker_id(node) if node is not None else "?"
    _crash_items.append({"nodeid": str(crashitem), "worker": worker})


def _xdist_active(config: pytest.Config) -> bool:
    return bool(config.pluginmanager.hasplugin("dsession"))


def _worker_key(worker: str) -> tuple[int, str]:
    match = re.fullmatch(r"gw(\d+)", worker)
    return (int(match.group(1)), worker) if match else (1 << 30, worker)


def _first_difference(a: list[str], b: list[str]) -> int:
    for index, (left, right) in enumerate(zip(a, b, strict=False)):
        if left != right:
            return index
    return min(len(a), len(b))


def _xdist_problems() -> tuple[list[str], list[str]]:
    """The common collection and the ``xdist:`` completeness entries, in a fixed order."""

    workers = sorted(set(_starts) | set(_worker_ids) | set(_downs), key=_worker_key)
    problems: list[str] = []
    reference = next((w for w in workers if w in _worker_ids), None)
    collected = list(_worker_ids[reference]) if reference is not None else []
    for worker in workers:
        if _starts.get(worker, 0) > 1:
            problems.append(f"xdist: worker id {worker} started twice")
        if worker not in _worker_ids:
            problems.append(f"xdist: worker {worker} sent no collection")
        elif reference is not None and worker != reference and _worker_ids[worker] != collected:
            ids = _worker_ids[worker]
            problems.append(
                f"xdist: worker {worker} collection differs from {reference} "
                f"({len(ids)} vs {len(collected)} ids, first difference at index "
                f"{_first_difference(ids, collected)})"
            )
        if worker not in _downs:
            problems.append(f"xdist: worker {worker} has no testnodedown")
        elif _downs[worker] is not None:
            problems.append(f"xdist: worker {worker} went down with error")
    for crash in _crash_items:
        problems.append(f"xdist: crash item {crash['nodeid']} on worker {crash['worker']}")
    return collected, problems


def _collection_sha256(ids: list[str]) -> str:
    return hashlib.sha256(json.dumps(ids).encode()).hexdigest()


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session: pytest.Session, exitstatus: int | pytest.ExitCode) -> None:
    if not _active():
        return
    if _xdist_active(session.config):
        collected, problems = _xdist_problems()
        _collected[:] = collected
        _collection_errors.extend(problems)
        target = os.environ.get(XDIST_ENV)
        if target:
            _write_metadata(Path(target), {
                "schema": XDIST_SCHEMA,
                "workers": {
                    w: {
                        "collected": len(_worker_ids.get(w, [])),
                        "collection_sha256": (
                            _collection_sha256(_worker_ids[w]) if w in _worker_ids else None
                        ),
                        "down_error": _downs.get(w),
                    }
                    for w in sorted(set(_starts) | set(_worker_ids) | set(_downs),
                                    key=_worker_key)
                },
                "crash_items": list(_crash_items),
                "starts": dict(_starts),
                "problems": problems,
            })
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
