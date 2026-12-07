"""CI test-result reporter and expected-red classifier (diagnostic only).

Reads the JUnit XML that the gated pytest step wrote and produces:

1. a complete machine-readable report (JSON) saved with the uploaded evidence;
2. GitHub workflow notices carrying the run status, counts, hashes, and the
   complete list of non-passing / drifted nodes, split into numbered chunks so a
   reader of the check-run annotations can verify the list is complete.

It NEVER changes the job outcome: it always exits 0. The gate is still pytest's
own exit status. The classification is a reading aid, not an acceptance.

Run status (one of):
- ``UNKNOWN``  the result cannot be classified: pytest did not run or was
  cancelled; the session record (ci/ci_pytest_session.py) is missing or
  malformed; pytest's own exit status is not 0 or 1 (interrupted, internal or
  usage error, nothing collected); the exit status disagrees with the step
  outcome or with the raw report (exit 1 with no failure/error, exit 0 with
  one); the report is missing, malformed or empty; its totals disagree with its
  test cases; it does not contain every collected test; or a collection error
  occurred;
- ``PASS``     every collected node passed or was skipped and no manifest entry
  drifted;
- ``EXPECTED_RED_ONLY``  every failure is a reviewed manifest entry, there are no
  errors, and no manifest entry drifted;
- ``NOT_CLEAN``  anything else: an unclassified failure, any error (setup,
  teardown), a manifest entry now passing, skipped or not collected.

Node classes: ``passed``, ``skipped``, ``expected_failed``, ``unclassified_failed``,
``error`` (setup/teardown error; never expected), ``expected_now_passing``,
``expected_skipped``, ``expected_not_collected``.

The manifest (JSON) is pinned and reviewed by hand: ``{"source_ref": str,
"scope": str, "entries": [{"node": str, "rationale": str}, ...]}``. Nothing is
ever added to it automatically. ``source_ref`` (a 40-hex commit) and ``scope``
are validated and shown in the report and the summary notice; any malformed
shape makes the run UNKNOWN. Applicability: the entries were reviewed at
``source_ref``; a reader must confirm the classified head descends from it (the
CI checkout is shallow, so this script does not check ancestry). An empty
manifest classifies every failure as unclassified (conservative).

Node identities (RF). With ``--nodes`` (the record from ci/ci_pytest_nodes.py) the report
is checked against the exact collected node ids: a missing, malformed or invalid required
record, identities that cannot be mapped 1:1 (``ambiguous_nodes``), a set difference
between collected and reported identities, or an outcome that disagrees with the
record's phase signature (``node_mismatches``) makes the run UNKNOWN. ``node_source``
says which source was used: ``node-record``, ``junit-only`` or ``refused``. Without a
record, ``classname`` (the collecting module) wins over ``file`` (the defining module),
so a test re-collected in another module keeps its own identity.

Stdlib only; run with ``python -I``. scripts/ci_compare_nodes.py is imported from this
file's own directory (record validation has one source).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCHEMA = "haloflow.ci-test-report/v1"
# Measured 2026-10-31 (run 41202862803): the check-run annotations API returns at
# most 4096 characters of a notice message. Chunks stay below that with margin,
# measured in UTF-8 bytes. At most 10 notices per step: summary + 8 + TRUNCATED.
CHUNK_CHARS = 3800
MAX_CHUNKS = 8

_PRIORITY = {"error": 3, "failure": 2, "skipped": 1}


class ReportUnusable(Exception):
    """The JUnit report cannot be classified; the message is a fixed reason."""


@dataclass
class Parsed:
    outcomes: dict[str, str] = field(default_factory=dict)
    multiple: list[str] = field(default_factory=list)
    collection_errors: list[str] = field(default_factory=list)
    # identities whose repeated testcase elements are not one execution, plus collected
    # ids (node record) that could not be mapped 1:1; never folded (RF C05b/C05c)
    ambiguous: list[str] = field(default_factory=list)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _module_split_candidates(classname: str, name: str) -> list[str]:
    """Every node id ``classname`` can denote: module parts, then class parts."""

    parts = [p for p in classname.split(".") if p]
    return [
        "::".join(["/".join(parts[:k]) + ".py", *parts[k:], name]) for k in range(len(parts), 0, -1)
    ]


def _node_id(case: ET.Element, collected: frozenset[str] | None = None) -> tuple[str, bool]:
    """pytest node id from an xunit1 testcase, and whether it was resolved unambiguously.

    ``file`` is the module that DEFINES the test; ``classname`` starts with the module that
    COLLECTED it. They differ when a test function is imported into another module and
    re-collected there (D3c retained modules); the collecting module is the node's module.
    With a node record, the candidate that names a collected node is used; without one,
    the module is the leading lowercase-initial parts of ``classname`` (pytest classes
    are ``Test*``), and a classname with no such parts is ambiguous.
    """

    name = case.get("name", "")
    classname = case.get("classname", "")
    file = case.get("file")
    if not file:
        return (f"{classname}::{name}" if classname else name), True
    module = file[:-3].replace("/", ".") if file.endswith(".py") else file
    if classname and classname != module and not classname.startswith(module + "."):
        candidates = _module_split_candidates(classname, name)
        if collected is not None:
            hits = [c for c in candidates if c in collected]
            if len(hits) == 1:
                return hits[0], True
            return (hits[0] if hits else candidates[0]), False
        parts = [p for p in classname.split(".") if p]
        cut = next((i for i, p in enumerate(parts) if p[:1].isupper()), len(parts))
        if cut == 0:
            return candidates[-1], False
        return "::".join(["/".join(parts[:cut]) + ".py", *parts[cut:], name]), True
    return defining_node_id(case), True


def defining_node_id(case: ET.Element) -> str:
    """The pre-RF node id, keyed by the DEFINING module (``file``), exactly as the basis.

    Kept for callers whose contract is the defining file, e.g. the M02 observation mutation
    harness (``scripts/m02_observation_mutants.failure_sites``), whose sites are lines of
    that file. ``_node_id`` uses it whenever ``classname`` agrees with ``file``.
    """

    name = case.get("name", "")
    classname = case.get("classname", "")
    file = case.get("file")
    if not file:
        return f"{classname}::{name}" if classname else name
    module = file[:-3].replace("/", ".") if file.endswith(".py") else file
    rest = classname[len(module) + 1 :] if classname.startswith(module + ".") else ""
    parts = [file, *([p for p in rest.split(".") if p] if rest else []), name]
    return "::".join(parts)


def _is_teardown_error(case: ET.Element) -> bool:
    return any(
        c.tag == "error" and (c.get("message") or "").startswith("failed on teardown") for c in case
    )


def parse_junit(data: bytes, collected: frozenset[str] | None = None) -> Parsed:
    try:
        root = ET.fromstring(data)
    except ET.ParseError as error:
        raise ReportUnusable("JUnit report malformed") from error
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    if not suites:
        raise ReportUnusable("JUnit report has no testsuite")
    parsed = Parsed()
    declared: Counter[str] = Counter()
    seen: Counter[str] = Counter()
    elements: dict[str, list[ET.Element]] = {}
    ambiguous: set[str] = set()
    for suite in suites:
        for key in ("tests", "failures", "errors", "skipped"):
            try:
                declared[key] += int(suite.get(key, "0"))
            except ValueError as error:
                raise ReportUnusable("JUnit testsuite totals malformed") from error
        for case in suite.iter("testcase"):
            node, resolved = _node_id(case, collected)
            if not resolved:
                ambiguous.add(node)
            elements.setdefault(node, []).append(case)
            tags = {child.tag for child in case} & set(_PRIORITY)
            for tag in tags:
                seen[{"failure": "failures", "error": "errors", "skipped": "skipped"}[tag]] += 1
            seen["tests"] += 1
            errors = [c for c in case if c.tag == "error"]
            if any((c.get("message") or "").startswith("collection failure") for c in errors):
                parsed.collection_errors.append(node)
            outcome = max(tags, key=_PRIORITY.__getitem__) if tags else "passed"
            if node in parsed.outcomes or len(tags) > 1:
                parsed.multiple.append(node)
                previous = parsed.outcomes.get(node, "passed")
                if _PRIORITY.get(previous, 0) > _PRIORITY.get(outcome, 0):
                    outcome = previous
            parsed.outcomes[node] = outcome
    if seen["tests"] == 0:
        raise ReportUnusable("JUnit report contains no test cases")
    if dict(declared) != {k: seen[k] for k in declared}:
        raise ReportUnusable("JUnit testsuite totals disagree with test cases")
    # Repeated elements for one identity are one execution only as pytest writes it: a
    # call or setup result followed by a separate teardown-error element. Anything else
    # (two call results, two plain elements) means two nodes collapsed into one identity.
    for node, cases in elements.items():
        if len(cases) > 1 and not (
            len(cases) == 2 and not _is_teardown_error(cases[0]) and _is_teardown_error(cases[1])
        ):
            ambiguous.add(node)
    if collected is not None and ambiguous:
        # collected ids left unmatched that share a test name with an ambiguous identity
        tails = {a.partition("::")[2] for a in ambiguous}
        ambiguous |= {n for n in collected - set(elements) if n.partition("::")[2] in tails}
    parsed.ambiguous = sorted(ambiguous)
    return parsed


@dataclass
class Manifest:
    source_ref: str
    scope: str
    entries: dict[str, str]


_HEX = set("0123456789abcdef")


def load_manifest(data: bytes) -> Manifest:
    raw = json.loads(data)
    if not isinstance(raw, dict) or set(raw) != {"source_ref", "scope", "entries"}:
        raise ValueError("manifest must have exactly source_ref, scope, entries")
    source_ref, scope = raw["source_ref"], raw["scope"]
    if not isinstance(source_ref, str) or len(source_ref) != 40 or not set(source_ref) <= _HEX:
        raise ValueError("manifest source_ref must be a 40-hex lowercase commit")
    if not isinstance(scope, str) or not scope.strip():
        raise ValueError("manifest scope must be a non-empty string")
    if not isinstance(raw["entries"], list):
        raise ValueError("manifest entries must be a list")
    entries: dict[str, str] = {}
    for entry in raw["entries"]:
        if not isinstance(entry, dict) or set(entry) != {"node", "rationale"}:
            raise ValueError("manifest entry must have exactly node, rationale")
        node, rationale = entry["node"], entry["rationale"]
        if not isinstance(node, str) or not node or "::" not in node:
            raise ValueError("manifest node must be a full pytest node id")
        if not isinstance(rationale, str) or not rationale.strip():
            raise ValueError("manifest entry needs a rationale")
        if node in entries:
            raise ValueError("duplicate manifest node")
        entries[node] = rationale
    return Manifest(source_ref=source_ref, scope=scope, entries=entries)


def load_session(data: bytes) -> dict[str, int]:
    raw = json.loads(data)
    keys = {"exitstatus", "testscollected", "testsfailed"}
    if not isinstance(raw, dict) or set(raw) != keys:
        raise ValueError("session record must have exactly " + ", ".join(sorted(keys)))
    for key in keys:
        if type(raw[key]) is not int or raw[key] < 0:
            raise ValueError("session record values must be non-negative integers")
    return {key: raw[key] for key in keys}


def classify(parsed: Parsed, expected: dict[str, str]) -> dict[str, str]:
    classes: dict[str, str] = {}
    for node, outcome in parsed.outcomes.items():
        if outcome == "error":
            classes[node] = "error"
        elif node in expected:
            classes[node] = {
                "failure": "expected_failed",
                "passed": "expected_now_passing",
                "skipped": "expected_skipped",
            }[outcome]
        elif outcome == "failure":
            classes[node] = "unclassified_failed"
        else:
            classes[node] = outcome
    for node in expected:
        if node not in parsed.outcomes:
            classes[node] = "expected_not_collected"
    return classes


def run_status(classes: dict[str, str]) -> str:
    values = set(classes.values())
    if values <= {"passed", "skipped"}:
        return "PASS"
    if values <= {"passed", "skipped", "expected_failed"}:
        return "EXPECTED_RED_ONLY"
    return "NOT_CLEAN"


def _escape_data(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_property(text: str) -> str:
    return _escape_data(text).replace(":", "%3A").replace(",", "%2C")


def notice(title: str, message: str) -> str:
    return f"::notice title={_escape_property(title)}::{_escape_data(message)}"


_RECORD_OUTCOME = {"failed": "failure", "skipped": "skipped", "passed": "passed"}


def record_outcome(phases: list[list[Any]]) -> str:
    """The JUnit outcome pytest writes for a node with this phase signature."""

    outcomes = []
    for when, outcome, _raised, _wasxfail in phases:
        if outcome == "failed" and when in ("setup", "teardown"):
            outcomes.append("error")
        else:
            outcomes.append(_RECORD_OUTCOME[outcome])
    return max(outcomes, key=lambda o: _PRIORITY.get(o, 0))


def _load_node_record(path: Path) -> tuple[dict[str, Any] | None, str | None, bool]:
    """(record, refusal reason, missing). Validation is the comparator's (one source)."""

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import ci_compare_nodes as cn
    finally:
        sys.path.pop(0)
    try:
        record = cn.load(path)
    except cn.RecordMissing:
        return None, "node record missing", True
    except cn.RecordInvalid:
        return None, "node record malformed", False
    found = cn.problems(record)
    if found:
        return None, "node record invalid: " + "; ".join(found), False
    return record, None, False


def build(
    *,
    junit: Path,
    session: Path,
    manifest: Path,
    pytest_outcome: str,
    source_sha: str,
    head_sha: str,
    nodes: Path | None = None,
    require_nodes: bool = False,
) -> tuple[dict[str, Any], list[str]]:
    """``nodes``: the node record (ci/ci_pytest_nodes.py). With it, node identities and
    outcomes are checked against the record. ``require_nodes``: a missing, malformed or
    invalid record makes the run UNKNOWN; there is never a JUnit-only fallback then. A
    supplied record that exists but is malformed or invalid is refused even when not
    required; only a missing, not-required record falls back to JUnit only."""
    report: dict[str, Any] = {
        "schema": SCHEMA,
        "source_sha": source_sha,
        "head_sha": head_sha,
        "pytest_outcome": pytest_outcome,
        "pytest_session": None,
        "status": "UNKNOWN",
        "reason": None,
        "junit_sha256": None,
        "manifest_sha256": None,
        "manifest_source_ref": None,
        "manifest_scope": None,
        "manifest_entries": None,
        "counts": {},
        "nodes": {},
        "multiple_outcome_nodes": [],
        "node_source": "junit-only",
        "ambiguous_nodes": [],
        "node_mismatches": [],
    }

    def unknown(reason: str) -> tuple[dict[str, Any], list[str]]:
        report["reason"] = reason
        return report, _notices(report)

    try:
        manifest_bytes = manifest.read_bytes()
        report["manifest_sha256"] = _sha256(manifest_bytes)
        loaded = load_manifest(manifest_bytes)
    except (OSError, ValueError, TypeError) as error:
        return unknown(f"manifest unusable: {type(error).__name__}")
    report["manifest_source_ref"] = loaded.source_ref
    report["manifest_scope"] = loaded.scope
    report["manifest_entries"] = len(loaded.entries)
    if pytest_outcome not in ("success", "failure"):
        return unknown(f"pytest step outcome {pytest_outcome or 'absent'}")
    node_record: dict[str, Any] | None = None
    if nodes is None:
        if require_nodes:
            report["node_source"] = "refused"
            return unknown("node record required but not supplied")
    else:
        node_record, refusal, missing = _load_node_record(nodes)
        if refusal is not None and (require_nodes or not missing):
            report["node_source"] = "refused"
            return unknown(refusal)
        if node_record is not None:
            report["node_source"] = "node-record"
    collected = frozenset(node_record["collected"]) if node_record is not None else None
    try:
        record = load_session(session.read_bytes())
    except OSError:
        return unknown("pytest session record missing")
    except (ValueError, TypeError):
        return unknown("pytest session record malformed")
    report["pytest_session"] = record
    exitstatus = record["exitstatus"]
    if exitstatus not in (0, 1):
        return unknown(f"pytest exit status {exitstatus} (not a completed run)")
    if (exitstatus == 0) != (pytest_outcome == "success"):
        return unknown(f"pytest exit status {exitstatus} disagrees with step outcome")
    try:
        junit_bytes = junit.read_bytes()
    except OSError:
        return unknown("JUnit report missing")
    report["junit_sha256"] = _sha256(junit_bytes)
    try:
        parsed = parse_junit(junit_bytes, collected)
    except ReportUnusable as error:
        return unknown(str(error))
    classes = classify(parsed, loaded.entries)
    report["nodes"] = dict(sorted(classes.items()))
    report["multiple_outcome_nodes"] = sorted(set(parsed.multiple))
    report["counts"] = dict(sorted(Counter(classes.values()).items()))
    report["ambiguous_nodes"] = parsed.ambiguous
    if parsed.collection_errors:
        return unknown("collection error or interruption")
    if parsed.ambiguous:
        return unknown(
            f"ambiguous JUnit identities ({len(parsed.ambiguous)}): " + ", ".join(parsed.ambiguous)
        )
    if node_record is not None:
        if node_record["exitstatus"] != exitstatus:
            return unknown(
                f"node record exit status {node_record['exitstatus']} disagrees with "
                f"session exit status {exitstatus}"
            )
        executed = set(parsed.outcomes)
        missing_ids = sorted(set(node_record["collected"]) - executed)
        extra_ids = sorted(executed - set(node_record["collected"]))
        if missing_ids or extra_ids:
            return unknown(
                "node record and JUnit identities differ: not in JUnit "
                f"{missing_ids}; not collected {extra_ids}"
            )
        mismatches = sorted(
            node
            for node in executed
            if record_outcome(node_record["phases"][node]) != parsed.outcomes[node]
        )
        report["node_mismatches"] = mismatches
        if mismatches:
            return unknown(
                f"node record and JUnit disagree on the outcome of {len(mismatches)} node(s): "
                + ", ".join(mismatches)
            )
    if len(parsed.outcomes) != record["testscollected"]:
        return unknown(
            f"report has {len(parsed.outcomes)} tests, session collected "
            f"{record['testscollected']} (incomplete run)"
        )
    raw_red = any(outcome in ("failure", "error") for outcome in parsed.outcomes.values())
    if exitstatus == 1 and not raw_red:
        return unknown("pytest failed but the report shows no failure or error")
    if exitstatus == 0 and raw_red:
        return unknown("pytest succeeded but the report shows failures or errors")
    report["status"] = run_status(classes)
    return report, _notices(report)


def _group_lines(report: dict[str, Any]) -> list[tuple[str, str]]:
    """(header, member) pairs for every non-passing node, in a stable order.

    header is ``"<class> <file>"``; member is the rest of the node id after
    ``"<file>::"``. A reader rebuilds each node id as ``file + "::" + member``.
    """

    pairs: list[tuple[str, str]] = []
    for node, cls in report["nodes"].items():
        if cls == "passed":
            continue
        file, sep, rest = node.partition("::")
        pairs.append((f"{cls} {file}", rest if sep else ""))
    pairs.sort()
    return pairs


def _chunk(pairs: list[tuple[str, str]]) -> tuple[list[list[str]], list[int], int]:
    """Self-contained chunks: each repeats its group header. Returns the chunk
    lines, the node count per chunk and the number of nodes shown."""

    chunks: list[list[str]] = []
    counts: list[int] = []
    size = 0
    shown = 0
    current_header: str | None = None
    for header, member in pairs:
        line = "  " + member
        need = len(line.encode()) + 1
        if header != current_header:
            need += len(header.encode()) + 1
        if not chunks or (size + need > CHUNK_CHARS and counts[-1] > 0):
            if len(chunks) == MAX_CHUNKS:
                break
            chunks.append([])
            counts.append(0)
            size = 0
            current_header = None
            need = len(line.encode()) + 1 + len(header.encode()) + 1
        if header != current_header:
            chunks[-1].append(header)
            current_header = header
        chunks[-1].append(line)
        counts[-1] += 1
        size += need
        shown += 1
    return chunks, counts, shown


def parse_listing(message: str) -> list[tuple[str, str]]:
    """Inverse of one list chunk (decoded message text): (class, node id) pairs."""

    out: list[tuple[str, str]] = []
    header: tuple[str, str] | None = None
    for line in message.split("\n"):
        if line.startswith("  "):
            if header is None:
                raise ValueError("member line before any header")
            member = line[2:]
            out.append((header[0], f"{header[1]}::{member}" if member else header[1]))
        else:
            cls, _, file = line.partition(" ")
            header = (cls, file)
    return out


def _notices(report: dict[str, Any]) -> list[str]:
    pairs = _group_lines(report)
    chunks, per_chunk, shown = _chunk(pairs)
    counts = " ".join(f"{k}={v}" for k, v in report["counts"].items()) or "none"
    summary = (
        f"status={report['status']} reason={report['reason']} "
        f"source={report['source_sha']} head={report['head_sha']} "
        f"pytest={report['pytest_outcome']} session={report['pytest_session']} "
        f"manifest_source_ref={report['manifest_source_ref']} "
        f"manifest_entries={report['manifest_entries']} counts: {counts} "
        f"listed={shown}/{len(pairs)} chunks={len(chunks)} "
        f"junit_sha256={report['junit_sha256']} manifest_sha256={report['manifest_sha256']}"
    )
    out = [notice("ci-test-report summary", summary)]
    for index, (chunk, n) in enumerate(zip(chunks, per_chunk, strict=True), start=1):
        title = f"ci-test-report list {index}/{len(chunks)} nodes {n}"
        out.append(notice(title, "\n".join(chunk)))
    if shown < len(pairs):
        out.append(
            notice(
                "ci-test-report list TRUNCATED",
                f"{len(pairs) - shown} nodes not listed; the uploaded JSON is complete",
            )
        )
    return out


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--junit", type=Path, required=True)
    parser.add_argument("--session", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--pytest-outcome", default="")
    parser.add_argument("--source-sha", default="")
    parser.add_argument("--head-sha", default="")
    parser.add_argument("--nodes", type=Path, default=None)
    parser.add_argument("--require-nodes", action="store_true")
    args = parser.parse_args(argv)
    report, lines = build(
        junit=args.junit,
        session=args.session,
        manifest=args.manifest,
        pytest_outcome=args.pytest_outcome,
        source_sha=args.source_sha,
        head_sha=args.head_sha,
        nodes=args.nodes,
        require_nodes=args.require_nodes,
    )
    try:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n")
    except OSError:
        lines.append(notice("ci-test-report", "could not write the JSON report"))
    for line in lines:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
