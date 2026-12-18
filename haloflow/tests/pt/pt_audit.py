"""Test-only write audit for C8 (RED r2, Codex 47c1903b F4). Never loaded by the gate.

Loaded first (``-p pt_audit``) in a nested run; xdist forwards ``-p`` to every worker, so it
is active in the controller and in each worker. For the three record files named by
``CI_PYTEST_NODES_FILE``, ``CI_PYTEST_SESSION_FILE`` and ``CI_PYTEST_XDIST_FILE`` it logs, per
process, to ``$PT_AUDIT_LOG/audit.<pid>.jsonl``:

  ``direct_write``  an ``open``/``io.open``/``os.open`` of the target itself for writing
                    (a non-atomic write);
  ``replace``       an ``os.replace`` onto the target, with its source path.

``role`` is the xdist worker id, or ``controller``. ``audit_problems`` turns the events
into the C8 verdict: every target published exactly once, by the controller, only through
``os.replace`` from a temporary file in the target's own directory, and never written
directly.
"""

from __future__ import annotations

import builtins
import io
import json
import os
from pathlib import Path
from typing import Any

_LOG = os.environ.get("PT_AUDIT_LOG")
_ROLE = os.environ.get("PYTEST_XDIST_WORKER", "controller")
_TARGET_VARS = ("CI_PYTEST_NODES_FILE", "CI_PYTEST_SESSION_FILE", "CI_PYTEST_XDIST_FILE")


def _targets() -> set[str]:
    return {os.path.realpath(os.environ[v]) for v in _TARGET_VARS if os.environ.get(v)}


def _is_target(path: Any) -> bool:
    if isinstance(path, int):
        return False
    try:
        return os.path.realpath(os.fspath(path)) in _targets()
    except TypeError:
        return False


def _log(event: str, **fields: Any) -> None:
    if not _LOG:
        return
    line = json.dumps({"event": event, "role": _ROLE, "pid": os.getpid(), **fields})
    with _ORIG_OPEN(os.path.join(_LOG, f"audit.{os.getpid()}.jsonl"), "a") as handle:
        handle.write(line + "\n")


_ORIG_OPEN = builtins.open
_ORIG_OS_OPEN = os.open
_ORIG_REPLACE = os.replace


def _writing(mode: str) -> bool:
    return any(c in mode for c in "wax+")


def _open(file: Any, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
    if _writing(mode) and _is_target(file):
        _log("direct_write", path=os.path.realpath(os.fspath(file)))
    return _ORIG_OPEN(file, mode, *args, **kwargs)


def _os_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
    if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC) and _is_target(path):
        _log("direct_write", path=os.path.realpath(os.fspath(path)))
    return _ORIG_OS_OPEN(path, flags, *args, **kwargs)


def _replace(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
    if _is_target(dst):
        _log("replace", src=os.path.realpath(os.fspath(src)), dst=os.path.realpath(os.fspath(dst)))
    _ORIG_REPLACE(src, dst, *args, **kwargs)


if _LOG:
    builtins.open = _open
    io.open = _open
    os.open = _os_open
    os.replace = _replace
    _log("loaded")  # proves the audit is active in this process (controller and each worker)


def load(log_dir: Path) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for path in sorted(log_dir.glob("audit.*.jsonl")):
        events += [json.loads(line) for line in path.read_text().splitlines() if line]
    return events


def audit_problems(events: list[dict[str, Any]], targets: list[Path]) -> list[str]:
    problems: list[str] = []
    for target in targets:
        real = os.path.realpath(target)
        mine = [e for e in events if e.get("dst", e.get("path")) == real]
        direct = [e for e in mine if e["event"] == "direct_write"]
        replaces = [e for e in mine if e["event"] == "replace"]
        name = Path(real).name
        for e in direct:
            problems.append(f"{name}: direct write by {e['role']}")
        for e in replaces:
            if e["role"] != "controller":
                problems.append(f"{name}: written by {e['role']}")
            src = e["src"]
            if os.path.dirname(src) != os.path.dirname(real) or not os.path.basename(
                src
            ).startswith(f".{name}."):
                problems.append(f"{name}: replaced from {src}, not a sibling temporary file")
        if len(replaces) != 1:
            problems.append(f"{name}: published {len(replaces)} times")
    return problems
