"""Change-scoped CI: per-job execution identity and the aggregate check (CS CP0 v1r2 section 4).

``stage`` (first step after checkout in every execution job) proves the job runs the resolved
revision and records it:
  1. ``git rev-parse HEAD`` equals ``--tested``;
  2. the parents read from the checked-out commit object's own header (``git cat-file commit
     HEAD``; shallow-safe, the reader ``ci_resolve`` uses) equal ``--expect-parents`` in order;
  3. ``(kind, job, rows, part)`` is one of the twelve valid execution identities
     (eleven FULL plus the advisory scoped job; amendment P2, 2026-12-26).
Then it writes the closed-schema record to ``--out``. Any failure: exit 1, ``ci_identity:
REFUSED: ...``, no file.

``check`` (the aggregate ``verify-m01-all``) passes only if every needed job succeeded, every
downloaded record is a well-formed FULL record correctly attributed by its artifact name, of
this run and no later attempt, no (entry, attempt) is duplicated, every FULL entry has a record,
and each entry's **selected** record (highest attempt) carries exactly the resolved tuple.
CLI: ``check --dir D --needs "<toJSON(needs)>" --run-id R --attempt A``; the resolved tuple and
every result come from the one ``needs`` document.

Stdlib only; run with the runner's ``python3 -I``.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NoReturn

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:  # ``python3 -I`` does not put the script directory on sys.path
    sys.path.insert(0, _HERE)

from ci_resolve import ResolveError, parse_commit_parents  # noqa: E402

FULL_INVENTORY: tuple[tuple[str, str | None, str | None], ...] = (
    ("verify-m01", None, None),
    ("verify-m01-reach", "lint-type", "full"),
    ("verify-m01-reach", "test-ci", "a"),
    ("verify-m01-reach", "test-ci", "b"),
    # amendment P2 (2026-12-26): four single-run Make parts replace test-make a/b
    ("verify-m01-reach", "test-make", "a1"),
    ("verify-m01-reach", "test-make", "a2"),
    ("verify-m01-reach", "test-make", "b1"),
    ("verify-m01-reach", "test-make", "b2"),
    ("verify-m01-reach", "test-unit", "full"),
    ("verify-m01-mutation", None, None),
    ("verify-m01-b2-mutation", None, None),
)
ADVISORY: tuple[str, None, None] = ("verify-m01-scoped", None, None)
# needs of the aggregate whose result must be exactly "success"
REQUIRED_RESULTS = (
    "resolve",
    "verify-m01",
    "verify-m01-reach",
    "verify-m01-mutation",
    "verify-m01-b2-mutation",
)
RECORD_KEYS = frozenset(
    {
        "schema",
        "kind",
        "job",
        "rows",
        "part",
        "tested_sha",
        "head_sha",
        "base_sha",
        "parents",
        "run_id",
        "run_attempt",
    }
)
SHA_RE = re.compile(r"[0-9a-f]{40}\Z")
POSITIVE_RE = re.compile(r"[1-9][0-9]{0,18}\Z")
RECORD_FILE = "identity.json"


class Refused(Exception):
    pass


def artifact_name(
    kind: str, job: str, rows: str | None, part: str | None, run_id: str, attempt: str
) -> str:
    """Upload name; FULL and advisory use disjoint prefixes. Absent matrix slots are empty."""
    if kind == "advisory":
        return f"cs-advisory-identity-{job}-{run_id}-{attempt}"
    return f"cs-full-identity-{job}-{rows or ''}-{part or ''}-{run_id}-{attempt}"


def _entry_label(job: str, rows: str | None, part: str | None) -> str:
    return job if rows is None else f"{job} {rows}/{part}"


def schema_problems(rec: Any) -> list[str]:
    """Closed-schema violations of one record (empty list: well-formed)."""
    if not isinstance(rec, dict):
        return ["record is not a JSON object"]
    out: list[str] = []
    keys = set(rec)
    if keys != RECORD_KEYS:
        out.append(
            f"keys differ: missing {sorted(RECORD_KEYS - keys)}, extra {sorted(keys - RECORD_KEYS)}"
        )
        return out
    if type(rec["schema"]) is not int or rec["schema"] != 1:
        out.append(f"schema must be the integer 1, got {rec['schema']!r}")
    if rec["kind"] not in ("full", "advisory"):
        out.append(f"kind invalid: {rec['kind']!r}")
    if not isinstance(rec["job"], str) or not rec["job"]:
        out.append(f"job invalid: {rec['job']!r}")
    for k in ("rows", "part"):
        if rec[k] is not None and (not isinstance(rec[k], str) or not rec[k]):
            out.append(f"{k} must be a non-empty string or null, got {rec[k]!r}")
    for k in ("tested_sha", "head_sha", "base_sha"):
        if not isinstance(rec[k], str) or not SHA_RE.match(rec[k]):
            out.append(f"{k} is not 40 lowercase hex: {rec[k]!r}")
    parents = rec["parents"]
    if not isinstance(parents, list) or not all(
        isinstance(p, str) and SHA_RE.match(p) for p in parents
    ):
        out.append(f"parents must be a list of 40-hex SHAs, got {parents!r}")
    for k in ("run_id", "run_attempt"):
        if not isinstance(rec[k], str) or not POSITIVE_RE.match(rec[k]):
            out.append(f"{k} must be a positive integer string, got {rec[k]!r}")
    return out


def check(
    directory: Path | str,
    resolved: Mapping[str, Any],
    results: Mapping[str, Any],
    run_id: str | int,
    attempt: str | int,
) -> list[str]:
    """Aggregate check; returns the problems (empty list: pass)."""
    problems: list[str] = []
    for job in REQUIRED_RESULTS:
        if results.get(job) != "success":
            problems.append(f"needs.{job}.result is {results.get(job)!r}, not success")

    run_s, current = str(run_id), int(attempt)
    root = Path(directory)
    selected: dict[tuple[str, str | None, str | None], tuple[int, str, dict[str, Any]]] = {}
    seen: set[tuple[str, str | None, str | None, int]] = set()
    try:
        subdirs = sorted(root.iterdir())
    except OSError as exc:
        return [*problems, f"cannot list identity directory {root}: {exc}"]
    for sub in subdirs:
        where = f"artifact {sub.name}"
        if not sub.is_dir():
            problems.append(f"{where}: not an artifact directory")
            continue
        contents = sorted(p.name for p in sub.iterdir())
        if contents != [RECORD_FILE]:
            problems.append(f"{where}: expected exactly {RECORD_FILE}, found {contents}")
            continue
        try:
            rec = json.loads((sub / RECORD_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            problems.append(f"{where}: unreadable record: {exc}")
            continue
        bad = schema_problems(rec)
        if bad:
            problems += [f"{where}: {b}" for b in bad]
            continue
        entry = (rec["job"], rec["rows"], rec["part"])
        label = _entry_label(*entry)
        if rec["kind"] != "full" or entry not in FULL_INVENTORY:
            problems.append(f"{where}: {rec['kind']} record {label} is not a FULL inventory entry")
            continue
        expected_name = artifact_name(
            rec["kind"], rec["job"], rec["rows"], rec["part"], rec["run_id"], rec["run_attempt"]
        )
        if sub.name != expected_name:
            problems.append(f"{where}: attribution differs from its record ({expected_name})")
            continue
        if rec["run_id"] != run_s:
            problems.append(f"{where}: run_id {rec['run_id']} is not this run {run_s}")
            continue
        n = int(rec["run_attempt"])
        if n > current:
            problems.append(f"{where}: run_attempt {n} is after the current attempt {current}")
            continue
        if (*entry, n) in seen:
            problems.append(f"{where}: duplicate record for {label} attempt {n}")
            continue
        seen.add((*entry, n))
        if entry not in selected or n > selected[entry][0]:
            selected[entry] = (n, sub.name, rec)

    want = {
        "tested_sha": resolved.get("tested_sha"),
        "head_sha": resolved.get("head_sha"),
        "base_sha": resolved.get("base_sha"),
        "parents": list(resolved.get("tested_parents") or []),
    }
    for entry in FULL_INVENTORY:
        label = _entry_label(*entry)
        if entry not in selected:
            problems.append(f"missing identity record for {label}")
            continue
        n, name, rec = selected[entry]
        for field, value in want.items():
            if rec[field] != value:
                problems.append(
                    f"{label} (attempt {n}, {name}): {field} {rec[field]!r} != resolved {value!r}"
                )
    return problems


# --- CLI -------------------------------------------------------------------------------------


def _refuse(message: str) -> NoReturn:
    raise Refused(message)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        _refuse(f"usage: {message}")


def _git(*args: str) -> str:
    p = subprocess.run(["git", *args], capture_output=True, text=True, check=False)
    if p.returncode != 0:
        _refuse(f"git {' '.join(args)} exited {p.returncode}: {p.stderr.strip()}")
    return p.stdout


def _slot(value: str) -> str | None:
    return None if value == "-" else value


def _stage(a: argparse.Namespace) -> None:
    for name in ("tested", "head", "base"):
        if not SHA_RE.match(getattr(a, name)):
            _refuse(f"--{name} is not 40 lowercase hex")
    try:
        expect = json.loads(a.expect_parents)
    except ValueError:
        _refuse("--expect-parents is not JSON")
    if not isinstance(expect, list) or not all(isinstance(p, str) for p in expect):
        _refuse("--expect-parents is not a JSON list of SHAs")
    if not POSITIVE_RE.match(a.run_id) or not POSITIVE_RE.match(a.attempt):
        _refuse("--run-id and --attempt must be positive integers")
    head = _git("rev-parse", "HEAD").strip()
    if head != a.tested:
        _refuse(f"checkout HEAD {head} is not the tested revision {a.tested}")
    try:
        parents = parse_commit_parents(_git("cat-file", "commit", "HEAD"))
    except ResolveError as exc:
        _refuse(f"cannot read HEAD parents: {exc}")
    if parents != expect:
        _refuse(f"HEAD parents {parents} differ from the resolved parents {expect}")
    entry = (a.job, _slot(a.rows), _slot(a.part))
    if not (
        (a.kind == "full" and entry in FULL_INVENTORY)
        or (a.kind == "advisory" and entry == ADVISORY)
    ):
        _refuse(f"({a.kind}, {a.job}, {a.rows}, {a.part}) is not a valid execution identity")
    rec = {
        "schema": 1,
        "kind": a.kind,
        "job": a.job,
        "rows": entry[1],
        "part": entry[2],
        "tested_sha": a.tested,
        "head_sha": a.head,
        "base_sha": a.base,
        "parents": parents,
        "run_id": a.run_id,
        "run_attempt": a.attempt,
    }
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
    sys.stdout.write(f"ci_identity: staged {out}\n")


def _check(a: argparse.Namespace) -> None:
    try:
        needs = json.loads(a.needs)
    except ValueError:
        _refuse("--needs is not JSON")
    if not isinstance(needs, dict):
        _refuse("--needs is not an object")
    results = {job: v.get("result") for job, v in needs.items() if isinstance(v, dict)}
    resolve_need = needs.get("resolve")
    outputs = resolve_need.get("outputs") if isinstance(resolve_need, dict) else None
    if not isinstance(outputs, dict):
        outputs = {}
    problems: list[str] = []
    if outputs.get("mode") != "FULL":
        problems.append(f"not a FULL run ({outputs.get('mode')})")
    try:
        parents = json.loads(outputs.get("tested_parents") or "null")
    except ValueError:
        parents = None
    if not isinstance(parents, list):
        problems.append("needs.resolve.outputs.tested_parents is not a JSON list")
        parents = None
    resolved = {
        "tested_sha": outputs.get("tested_sha"),
        "head_sha": outputs.get("head_sha"),
        "base_sha": outputs.get("base_sha"),
        "tested_parents": parents,
    }
    for k in ("tested_sha", "head_sha", "base_sha"):
        if not isinstance(resolved[k], str) or not SHA_RE.match(resolved[k] or ""):
            problems.append(f"needs.resolve.outputs.{k} is not 40 lowercase hex")
    if not POSITIVE_RE.match(a.run_id) or not POSITIVE_RE.match(a.attempt):
        _refuse("--run-id and --attempt must be positive integers")
    problems += check(a.dir, resolved, results, a.run_id, a.attempt)
    if problems:
        _refuse("\n  ".join(["identity check failed:", *problems]))
    sys.stdout.write(f"ci_identity: {len(FULL_INVENTORY)} FULL records match resolve\n")


def main(argv: list[str]) -> int:
    ap = _Parser(prog="ci_identity.py")
    sub = ap.add_subparsers(dest="cmd", required=True, parser_class=_Parser)
    st = sub.add_parser("stage")
    for opt in ("--kind", "--tested", "--head", "--base", "--expect-parents", "--job"):
        st.add_argument(opt, required=True)
    for opt in ("--rows", "--part", "--run-id", "--attempt", "--out"):
        st.add_argument(opt, required=True)
    ck = sub.add_parser("check")
    for opt in ("--dir", "--needs", "--run-id", "--attempt"):
        ck.add_argument(opt, required=True)
    try:
        a = ap.parse_args(argv)
        if a.cmd == "stage":
            _stage(a)
        else:
            _check(a)
    except Refused as exc:
        sys.stderr.write(f"ci_identity: REFUSED: {exc}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
