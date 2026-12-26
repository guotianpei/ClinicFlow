"""Amendment P2 v1r2 (Codex REVISE ec276723, P2-R3): pass predicate of the P2-R recovery run.

The P2-R recovery (gate-reachability.sh parts a2/b1) runs the real ``make test`` with
``TEST_PATHS`` narrowed to the recovery set twice, both reported through ``PYTEST_ADDOPTS`` of
that invocation only: once ``--collect-only`` (its output is ``--collected``) and once with
``--junitxml`` (``--junit``). Exit 0 and a pass count do not prove database execution
(``tests/conftest.py`` skips database consumers without ``HALOFLOW_TEST_DATABASE_URL``), so this
check passes only if:

  * the collect-only node lines agree with its own pytest count line (no truncated capture,
    no ``deselected``) and at least one node was collected;
  * the executed JUnit node set equals the collected node set, with no duplicate;
  * every node passed: zero skipped, zero failed, zero errored;
  * every node lies under a ``--require`` prefix and each prefix has a passing node;
  * the ``--binding-env`` variable is set; it is reported as host:port/database and user,
    never with a password.

On success it writes the node/result record to ``--out`` and prints one summary line.
A refusal is exit 1 with ``ci_recovery_check: REFUSED: <reason>`` lines on stderr and no file.
Stdlib only; run with ``python3 -I``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit

COUNT_RE = re.compile(r"(?P<n>\d+) tests? collected\b")
NONE_RE = re.compile(r"no tests collected\b")


def junit_key(nodeid: str) -> tuple[str, str]:
    """(classname, name) that pytest's JUnit XML writes for ``nodeid``."""
    path, *rest = nodeid.split("::")
    module = path.removesuffix(".py").replace("/", ".")
    return ".".join([module, *rest[:-1]]), rest[-1] if rest else ""


def read_collected(path: Path, problems: list[str]) -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        problems.append(f"collected output unreadable: {exc}")
        return []
    nodes: list[str] = []
    for line in lines:  # node lines come first; a blank or section line ends them
        if not line.strip() or line.startswith("="):
            break
        if "::" in line and not line[0].isspace():
            nodes.append(line.rstrip())
    count: int | None = None
    for line in lines:
        if "deselected" in line:
            problems.append(f"collection deselected nodes: {line.strip()}")
        m = COUNT_RE.search(line)
        if m:
            count = int(m.group("n"))
        elif NONE_RE.search(line):
            count = 0
    if count is None:
        problems.append("collected output has no pytest count line")
    elif count != len(nodes):
        problems.append(f"collected count {count} != {len(nodes)} node lines read")
    return nodes


def read_junit(path: Path, problems: list[str]) -> list[tuple[tuple[str, str], str]]:
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError) as exc:
        problems.append(f"junit XML unreadable: {exc}")
        return []
    out: list[tuple[tuple[str, str], str]] = []
    for case in root.iter("testcase"):
        tags = {child.tag for child in case}
        outcome = "passed"
        if "error" in tags:
            outcome = "error"
        elif "failure" in tags:
            outcome = "failed"
        elif "skipped" in tags:
            outcome = "skipped"
        out.append(((case.get("classname", ""), case.get("name", "")), outcome))
    return out


def under(nodeid: str, prefix: str) -> bool:
    path = nodeid.split("::")[0]
    return path == prefix or (prefix.endswith("/") and path.startswith(prefix))


HOST_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,252})\Z")
NAME_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,62}\Z")
PORT_RE = re.compile(r"[0-9]{1,5}\Z")


def binding(env_name: str, problems: list[str]) -> str:
    """host[:port]/database user=<user> from a supported URI (P2-R4, Codex REVISE d718d349).

    Supported: ``postgresql://`` or ``postgres://`` with an authority, an allowlisted host, an
    optional numeric port 1-65535, an optional plain user, one plain database name, and no
    params, query or fragment. The password is accepted and never read into the output. Any
    other value is refused with a fixed message that never quotes the value or a parser error.
    """
    raw = os.environ.get(env_name, "")
    if not raw:
        problems.append(f"{env_name} is not set: no database binding for the recovery run")
        return ""
    refused = (
        f"{env_name} is not a supported postgresql:// URI (host, port, database, user only); "
        "value not shown"
    )
    try:
        u = urlsplit(raw)
        if u.scheme not in ("postgresql", "postgres") or not u.netloc:
            raise ValueError
        if u.query or u.fragment or ";" in u.path:
            raise ValueError
        hostport = u.netloc.rpartition("@")[2]
        host, sep, port = hostport.partition(":")
        if not HOST_RE.match(host) or (sep and not PORT_RE.match(port)):
            raise ValueError
        if port and not 1 <= int(port) <= 65535:
            raise ValueError
        user = u.netloc.rpartition("@")[0].partition(":")[0] if "@" in u.netloc else ""
        if user and not NAME_RE.match(user):
            raise ValueError
        database = u.path.removeprefix("/")
        if not u.path.startswith("/") or not NAME_RE.match(database):
            raise ValueError
    except ValueError:
        problems.append(refused)
        return ""
    return f"{host}{':' + port if port else ''}/{database} user={user}"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="ci_recovery_check")
    ap.add_argument("--junit", required=True, type=Path)
    ap.add_argument("--collected", required=True, type=Path)
    ap.add_argument("--require", action="append", required=True)
    ap.add_argument("--binding-env", required=True)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)

    problems: list[str] = []
    executed = read_junit(a.junit, problems)
    collected = read_collected(a.collected, problems)
    bound = binding(a.binding_env, problems)
    if not collected and not executed:
        problems.append("no node collected or executed by the recovery run")

    by_key: dict[tuple[str, str], str] = {}
    for key, outcome in executed:
        if key in by_key:
            problems.append(f"duplicate executed node {key[0]}::{key[1]}")
        by_key[key] = outcome
    want = {junit_key(n): n for n in collected}
    for key in sorted(set(by_key) - set(want)):
        problems.append(f"executed node not collected: {key[0]}::{key[1]}")
    for key in sorted(set(want) - set(by_key)):
        problems.append(f"collected node not executed: {want[key]}")
    counts = {o: sum(1 for v in by_key.values() if v == o) for o in ("passed", "skipped")}
    counts["failed"] = sum(1 for v in by_key.values() if v == "failed")
    counts["errors"] = sum(1 for v in by_key.values() if v == "error")
    if counts["skipped"]:
        problems.append(f"{counts['skipped']} node(s) skipped (database cases must execute)")
    if counts["failed"]:
        problems.append(f"{counts['failed']} node(s) failed")
    if counts["errors"]:
        problems.append(f"{counts['errors']} node(s) errored")
    for n in collected:
        if not any(under(n, p) for p in a.require):
            problems.append(f"node outside the recovery set: {n}")
    per_prefix = {
        p: sum(1 for n in collected if under(n, p) and by_key.get(junit_key(n)) == "passed")
        for p in a.require
    }
    for p, k in per_prefix.items():
        if k == 0:
            problems.append(f"no passing node under {p}")

    if problems:
        for p in problems:
            print(f"ci_recovery_check: REFUSED: {p}", file=sys.stderr)
        return 1
    nodes = sorted(collected)
    digest = hashlib.sha256("\n".join(nodes).encode("utf-8")).hexdigest()
    record = {
        "collected": len(nodes),
        **counts,
        "per_prefix": per_prefix,
        "binding": bound,
        "nodes_sha256": digest,
        "nodes": nodes,
    }
    a.out.write_text(json.dumps(record, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    prefixes = ", ".join(f"{p}: {k}" for p, k in per_prefix.items())
    print(
        f"collected {len(nodes)}, passed {counts['passed']}, skipped 0, failed 0, errors 0; "
        f"{prefixes}; service {bound}; nodes sha256 {digest}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
