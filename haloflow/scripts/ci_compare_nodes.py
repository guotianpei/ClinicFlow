"""Validate and compare two pytest node records (ci/ci_pytest_nodes.py). Enforcing.

Usage (stdlib only; run with ``python -I``)::

    python -I scripts/ci_compare_nodes.py A.json B.json

Prints ``status: <equal|different|invalid|incomparable>`` and one line per difference or
problem, each naming the node ids, option names or fields involved. Exit code: 0 only for
``equal``; 1 different; 2 invalid (including a missing or unreadable record); 3
incomparable (the runs used different xfail options, so their outcomes cannot be compared).

A record is valid only when: its schema is ``haloflow.pytest-nodes/v1``; pytest's exit
status is 0 or 1 (a completed run); there are no collection errors; ``options`` holds
exactly the booleans ``runxfail`` and ``xfail_strict``; ``collected`` is a list of unique
node ids; every collected node has exactly one valid phase signature and no other node
has one. A valid signature is ``setup`` passed, then ``call``, then ``teardown``; or
``setup`` failed or skipped, then ``teardown``. Each phase is ``[when, outcome, raised,
wasxfail]`` with outcome passed, failed or skipped and two booleans. Validation is total
over JSON input: a field of the wrong JSON type is reported as a problem, never raised.

Two valid records with equal options are ``equal`` when their collected node sets, their
exit statuses and every node's phase signature are equal. Message text, durations and
order of execution are not compared.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCHEMA = "haloflow.pytest-nodes/v1"
KEYS = {"schema", "exitstatus", "options", "collected", "collection_errors", "phases"}
OPTIONS = ("runxfail", "xfail_strict")
OUTCOMES = {"passed", "failed", "skipped"}
EXIT = {"equal": 0, "different": 1, "invalid": 2, "incomparable": 3}


class RecordMissing(Exception):
    """The record file does not exist."""


class RecordInvalid(Exception):
    """The record file exists but is not a JSON object."""


@dataclass
class Result:
    status: str
    diffs: list[str] = field(default_factory=list)


def load(path: Path) -> dict[str, Any]:
    try:
        data = path.read_bytes()
    except FileNotFoundError as error:
        raise RecordMissing(f"missing record: {path}") from error
    except OSError as error:
        raise RecordInvalid(f"unreadable record: {path}: {type(error).__name__}") from error
    try:
        raw = json.loads(data)
    except ValueError as error:
        raise RecordInvalid(f"malformed record (not JSON): {path}") from error
    if not isinstance(raw, dict):
        raise RecordInvalid(f"malformed record (not a JSON object): {path}")
    return raw


def _is_bool(value: object) -> bool:
    return type(value) is bool


def _signature_problem(phases: object) -> str | None:
    if not isinstance(phases, list) or not phases:
        return "empty or non-list phase signature"
    for phase in phases:
        # Types first: a JSON list or object is unhashable, so a set-membership test on an
        # unchecked value would raise instead of reporting the record invalid.
        if not (
            isinstance(phase, list)
            and len(phase) == 4
            and isinstance(phase[0], str)
            and isinstance(phase[1], str)
            and phase[0] in ("setup", "call", "teardown")
            and phase[1] in OUTCOMES
            and _is_bool(phase[2])
            and _is_bool(phase[3])
        ):
            return f"malformed phase {phase!r}"
    whens = [phase[0] for phase in phases]
    setup_outcome = phases[0][1]
    if whens[:1] != ["setup"]:
        return f"phase sequence {whens} does not start with setup"
    if setup_outcome == "passed":
        if whens != ["setup", "call", "teardown"]:
            return f"phase sequence {whens} after a passed setup (want setup, call, teardown)"
    elif whens != ["setup", "teardown"]:
        return f"phase sequence {whens} after a {setup_outcome} setup (want setup, teardown)"
    return None


def problems(record: dict[str, Any]) -> list[str]:
    """Every reason the record is not a valid, complete, completed run (empty = valid)."""

    out: list[str] = []
    if set(record) != KEYS:
        out.append(f"record keys {sorted(record)} != {sorted(KEYS)}")
        return out
    if record["schema"] != SCHEMA:
        out.append(f"schema {record['schema']!r} != {SCHEMA!r}")
    exitstatus = record["exitstatus"]
    if type(exitstatus) is not int:
        out.append(f"exitstatus {exitstatus!r} is not an integer")
    elif exitstatus not in (0, 1):
        out.append(f"exitstatus {exitstatus} (not a completed run)")
    errors = record["collection_errors"]
    if not isinstance(errors, list):
        out.append("collection_errors is not a list")
    elif errors:
        out.append(f"collection errors: {', '.join(map(str, errors))}")
    options = record["options"]
    if (
        not isinstance(options, dict)
        or set(options) != set(OPTIONS)
        or not all(_is_bool(options[k]) for k in OPTIONS)
    ):
        out.append(f"options {options!r} must be exactly booleans {', '.join(OPTIONS)}")
    collected = record["collected"]
    phases = record["phases"]
    if not isinstance(collected, list) or not all(isinstance(n, str) for n in collected):
        out.append("collected is not a list of node ids")
        return out
    if not isinstance(phases, dict):
        out.append("phases is not an object")
        return out
    seen: set[str] = set()
    for node in collected:
        if node in seen:
            out.append(f"node collected twice: {node}")
        seen.add(node)
    if not collected:
        out.append("no collected nodes")
    for node in collected:
        if node not in phases:
            out.append(f"collected node without phase signature (not executed): {node}")
    for node in phases:
        if node not in seen:
            out.append(f"phase signature for uncollected node: {node}")
    for node in sorted(set(phases) & seen):
        problem = _signature_problem(phases[node])
        if problem:
            out.append(f"invalid phase signature for {node}: {problem}")
    return out


def compare(a: dict[str, Any], b: dict[str, Any]) -> Result:
    invalid = [f"A: {p}" for p in problems(a)] + [f"B: {p}" for p in problems(b)]
    if invalid:
        return Result("invalid", invalid)
    option_diffs = [
        f"option {k}: A={a['options'][k]} B={b['options'][k]}"
        for k in OPTIONS
        if a["options"][k] != b["options"][k]
    ]
    if option_diffs:
        return Result("incomparable", option_diffs)
    diffs: list[str] = []
    if a["exitstatus"] != b["exitstatus"]:
        diffs.append(f"exitstatus: A={a['exitstatus']} B={b['exitstatus']}")
    nodes_a, nodes_b = set(a["collected"]), set(b["collected"])
    diffs += [f"node only in A: {n}" for n in sorted(nodes_a - nodes_b)]
    diffs += [f"node only in B: {n}" for n in sorted(nodes_b - nodes_a)]
    for node in sorted(nodes_a & nodes_b):
        if a["phases"][node] != b["phases"][node]:
            diffs.append(
                f"phase signature differs for {node}: "
                f"A={json.dumps(a['phases'][node])} B={json.dumps(b['phases'][node])}"
            )
    return Result("different" if diffs else "equal", diffs)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: ci_compare_nodes.py A.json B.json", file=sys.stderr)
        print("status: invalid")
        return EXIT["invalid"]
    records: list[dict[str, Any]] = []
    refused: list[str] = []
    for label, path in zip("AB", argv, strict=True):
        try:
            records.append(load(Path(path)))
        except (RecordMissing, RecordInvalid) as error:
            refused.append(f"{label}: {error}")
    result = Result("invalid", refused) if refused else compare(records[0], records[1])
    print(f"status: {result.status}")
    for line in result.diffs:
        print(line)
    return EXIT[result.status]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
