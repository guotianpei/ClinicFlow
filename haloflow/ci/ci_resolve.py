"""Change-scoped CI: resolve the tested revision and the run mode (CS CP0 v1r2 section 3).

Two phases, two failure policies:

* **Phase A** proves the tested revision and is fatal. Any failure raises ``ResolveError``; the
  CLI then exits 1, prints ``ci_resolve: FATAL phase A: ...`` and writes **no** output, so no
  execution job is admitted and the aggregate fails.
    - pull_request: tested = ``--github-sha`` (the merge ref), head/base from the event;
      ``git fetch --no-tags --depth=2 origin <tested> <head> <base>``; the parents of tested,
      read from its commit object header (``git cat-file commit``), must be exactly [base, head].
    - workflow_dispatch: ``inputs.pr`` positive integer, ``inputs.head`` 40 lowercase hex,
      checked before any call; one ``gh api repos/<repo>/pulls/<pr>`` read must give
      ``head.sha == inputs.head``, ``mergeable is true`` and a 40-hex ``merge_commit_sha``
      (tested) with ``base.sha`` (base); after the fetch the parents must be [base, head].
    - push: tested = head = ``--github-sha``, base = ``before``; parents recorded, not compared.
* **Phase B** (pull_request only) chooses the scope and never fails the run: any failure only
  degrades the decision to FULL row 5 with a named reason. One PR read gives draft, labels and
  the current head (superseded head -> STALE). Only a draft, unlabelled, current-head PR reads
  the change list: ``git merge-base <base> <head>`` (after at most 10 ``--deepen=50`` fetches),
  then ``git diff -z --name-status --find-renames --find-copies --no-color --no-ext-diff
  <base>...<head>``. The selector runs inside a ``try``: a fault gives FULL ``selector_error``.

Outputs (written once to ``$GITHUB_OUTPUT`` after both phases): tested_sha, head_sha,
base_sha, tested_parents (JSON), mode, row, reason, paths (JSON), event, resolved_at.

Stdlib only; run with the runner's ``python3 -I``. ``CS_FAULT_SELECTOR=1`` injects a selector
fault and is honoured only together with ``CS_TEST_MODE=1`` (tests; never set by the workflow).
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:  # ``python3 -I`` does not put the script directory on sys.path
    sys.path.insert(0, _HERE)

import ci_select_mode as sel  # noqa: E402

SHA_RE = re.compile(r"[0-9a-f]{40}\Z")
PR_NUMBER_RE = re.compile(r"[1-9][0-9]{0,9}\Z")
STATUS_RE = re.compile(r"(?:[AMDT]|[RC](?:0[0-9][0-9]|100))\Z")
MAX_DEEPEN = 10
DEEPEN_BY = 50


class ResolveError(Exception):
    """Phase A failure: the tested revision is not proven. Fatal."""


class ApiError(Exception):
    """The GitHub API read failed or returned something unusable."""


class GitError(Exception):
    """A git command failed."""


class DiffParseError(Exception):
    """The NUL-separated name-status output is incomplete or malformed."""


@dataclass(frozen=True)
class Event:
    name: str
    payload: Any
    github_sha: str
    repo: str
    inputs_pr: str | None = None
    inputs_head: str | None = None


@dataclass(frozen=True)
class Resolved:
    tested_sha: str
    head_sha: str
    base_sha: str
    tested_parents: tuple[str, ...]
    mode: str
    row: int
    reason: str
    paths: tuple[str, ...]
    event: str


class Api(Protocol):
    def get_pull(self, repo: str, number: int) -> dict[str, Any]: ...


class Git(Protocol):
    def fetch(self, *shas: str) -> None: ...
    def commit_text(self, sha: str) -> str: ...
    def merge_base(self, a: str, b: str) -> str | None: ...
    def deepen(self) -> None: ...
    def diff_name_status_z(self, base: str, head: str) -> bytes: ...


# --- parsers ---------------------------------------------------------------------------------


def parse_name_status_z(data: bytes) -> tuple[sel.Change, ...]:
    """Parse ``git diff -z --name-status`` output. R/C take two paths, A/M/D/T one.

    Complete or nothing: the output must be NUL-terminated and every token consumed. Paths are
    decoded with ``surrogateescape`` so non-UTF-8 bytes reach the selector (invalid_path).
    """
    if not data:
        return ()
    if not data.endswith(b"\x00"):
        raise DiffParseError("output is not NUL-terminated")
    tokens = data[:-1].split(b"\x00")
    changes: list[sel.Change] = []
    i = 0
    while i < len(tokens):
        status = tokens[i].decode("ascii", "replace")
        if not STATUS_RE.match(status):
            raise DiffParseError(f"unknown status token {status!r}")
        n = 2 if status[0] in "RC" else 1
        if i + n > len(tokens) - 1:
            raise DiffParseError(f"status {status} needs {n} path(s)")
        paths = tuple(t.decode("utf-8", "surrogateescape") for t in tokens[i + 1 : i + 1 + n])
        changes.append(sel.Change(status=status, paths=paths))
        i += 1 + n
    return tuple(changes)


def parse_commit_parents(commit_text: str) -> list[str]:
    """The ordered ``parent`` lines of a raw commit object's header (up to the first blank line).

    Reads the object itself, so it is independent of shallow-clone boundaries.
    """
    header = commit_text.split("\n\n", 1)[0]
    lines = header.split("\n")
    if not lines or not lines[0].startswith("tree "):
        raise ResolveError("commit object has no tree header")
    parents: list[str] = []
    for line in lines[1:]:
        if line.startswith("parent"):
            sha = line[len("parent ") :] if line.startswith("parent ") else ""
            if not SHA_RE.match(sha):
                raise ResolveError(f"malformed parent line {line!r}")
            parents.append(sha)
    return parents


# --- phase A ---------------------------------------------------------------------------------


def _sha(value: Any, what: str) -> str:
    if not isinstance(value, str) or not SHA_RE.match(value):
        raise ResolveError(f"{what} is not 40 lowercase hex: {value!r}")
    return value


def _get(obj: Any, *keys: str) -> Any:
    for k in keys:
        if not isinstance(obj, dict) or k not in obj:
            return None
        obj = obj[k]
    return obj


def _parents(git: Git, tested: str) -> list[str]:
    try:
        text = git.commit_text(tested)
    except GitError as exc:
        raise ResolveError(f"cannot read commit {tested}: {exc}") from exc
    return parse_commit_parents(text)


def _fetch(git: Git, *shas: str) -> None:
    try:
        git.fetch(*shas)
    except GitError as exc:
        raise ResolveError(f"fetch of {' '.join(shas)} failed: {exc}") from exc


def _phase_a(event: Event, api: Api) -> tuple[str, str, str]:
    """Validate inputs and (dispatch) read the PR. Returns (tested, head, base) before fetching."""
    if event.name == "pull_request":
        pr = _get(event.payload, "pull_request")
        head = _sha(_get(pr, "head", "sha"), "pull_request.head.sha")
        base = _sha(_get(pr, "base", "sha"), "pull_request.base.sha")
        tested = _sha(event.github_sha, "github.sha")
        return tested, head, base
    if event.name == "workflow_dispatch":
        pr_s, head = event.inputs_pr or "", event.inputs_head or ""
        if not PR_NUMBER_RE.match(pr_s):
            raise ResolveError(f"inputs.pr is not a positive integer: {pr_s!r}")
        _sha(head, "inputs.head")
        try:
            body = api.get_pull(event.repo, int(pr_s))
        except ApiError as exc:
            raise ResolveError(f"PR read failed: {exc}") from exc
        if _get(body, "head", "sha") != head:
            raise ResolveError("PR head is not inputs.head (the PR moved or the input is old)")
        if _get(body, "mergeable") is not True:
            raise ResolveError("PR is not mergeable")
        tested = _sha(_get(body, "merge_commit_sha"), "merge_commit_sha")
        base = _sha(_get(body, "base", "sha"), "base.sha")
        return tested, head, base
    if event.name == "push":
        tested = _sha(event.github_sha, "github.sha")
        base = _sha(_get(event.payload, "before"), "push before")
        return tested, tested, base
    raise ResolveError(f"unexpected event {event.name!r}")


# --- phase B ---------------------------------------------------------------------------------


def _pr_snapshot(body: Any) -> tuple[bool, tuple[str, ...], str]:
    draft = _get(body, "draft")
    labels = _get(body, "labels")
    head = _get(body, "head", "sha")
    if not isinstance(draft, bool) or not isinstance(labels, list):
        raise ApiError("PR response lacks draft/labels")
    names: list[str] = []
    for label in labels:
        name = _get(label, "name")
        if not isinstance(name, str):
            raise ApiError("malformed label")
        names.append(name)
    if not isinstance(head, str) or not SHA_RE.match(head):
        raise ApiError("PR response lacks head.sha")
    return draft, tuple(names), head


def _changes(git: Git, base: str, head: str) -> tuple[tuple[sel.Change, ...] | None, set[str]]:
    flags: set[str] = set()
    try:
        found = git.merge_base(base, head)
        deepens = 0
        while found is None and deepens < MAX_DEEPEN:
            git.deepen()
            deepens += 1
            found = git.merge_base(base, head)
    except GitError:
        found = None
    if found is None:
        return None, {"merge_base_missing"}
    try:
        data = git.diff_name_status_z(base, head)
    except GitError:
        return None, {"diff_failed"}
    try:
        return parse_name_status_z(data), flags
    except DiffParseError:
        return None, {"diff_parse_failed"}


def resolve(event: Event, api: Api, git: Git, scope_map: sel.ScopeMap | None) -> Resolved:
    """Phase A (raises ``ResolveError``), then phase B (never raises).

    ``scope_map`` None means the map failed to load: a phase-B condition (FULL row 5
    ``scope_map_error`` after the PR read), never a reason to fail phase A.
    """
    tested, head, base = _phase_a(event, api)
    if event.name == "push":
        _fetch(git, tested)
    else:
        _fetch(git, tested, head, base)
    parents = _parents(git, tested)
    if event.name != "push" and parents != [base, head]:
        raise ResolveError(f"parents of {tested} are {parents}, expected [{base}, {head}]")

    if event.name == "pull_request":
        ctx = _pr_context(event, api, git, base, head, scope_map is not None)
    else:
        ctx = sel.Ctx(event=event.name, ref=_get(event.payload, "ref"))
    try:
        d = sel.select_mode(ctx, scope_map)
    except Exception:  # noqa: BLE001 - any selector fault degrades to FULL, never to a scope
        d = sel.Decision("FULL", 5, (), "selector_error")
    return Resolved(
        tested, head, base, tuple(parents), d.mode, d.row, d.reason, d.paths, event.name
    )


def _pr_context(event: Event, api: Api, git: Git, base: str, head: str, have_map: bool) -> sel.Ctx:
    payload_draft = _get(event.payload, "pull_request", "draft")
    action = _get(event.payload, "action")
    number = _get(event.payload, "pull_request", "number")
    try:
        if not isinstance(number, int) or isinstance(number, bool) or number < 1:
            raise ApiError("event has no PR number")
        api_draft, labels, api_head = _pr_snapshot(api.get_pull(event.repo, number))
    except Exception:  # noqa: BLE001 - phase B: any read fault is FULL row 5
        return sel.Ctx(
            event="pull_request",
            action=action,
            payload_draft=payload_draft is True,
            flags=frozenset({"pr_read_failed"}),
        )
    common: dict[str, Any] = {
        "event": "pull_request",
        "action": action,
        "payload_draft": payload_draft is True,
        "api_draft": api_draft,
        "api_labels": labels,
    }
    superseded = api_head != head
    if superseded or sel.FULL_CI_LABEL in labels or not (payload_draft is True and api_draft):
        return sel.Ctx(**common, superseded=superseded)  # decided before the change list
    if not have_map:  # rows 0/3/4 are decided above; the change list is not read
        return sel.Ctx(**common, flags=frozenset({"scope_map_error"}))
    changes, flags = _changes(git, base, head)
    return sel.Ctx(**common, changes=changes, flags=frozenset(flags))


# --- CLI: real gh / git ----------------------------------------------------------------------


def _run(argv: list[str]) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(argv, capture_output=True, timeout=600, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise GitError(f"{argv[0]}: {exc}") from exc


class GhApi:
    def get_pull(self, repo: str, number: int) -> dict[str, Any]:
        try:
            p = _run(["gh", "api", f"repos/{repo}/pulls/{number}"])
        except GitError as exc:
            raise ApiError(str(exc)) from exc
        if p.returncode != 0:
            raise ApiError(f"gh api exited {p.returncode}")
        try:
            body = json.loads(p.stdout.decode("utf-8"))
        except ValueError as exc:
            raise ApiError(f"gh api returned invalid JSON: {exc}") from exc
        if not isinstance(body, dict):
            raise ApiError("gh api returned a non-object")
        return body


class CliGit:
    def __init__(self) -> None:
        self._pair: tuple[str, str] | None = None

    def _ok(self, argv: list[str]) -> bytes:
        p = _run(argv)
        if p.returncode != 0:
            raise GitError(f"{' '.join(argv[:3])} exited {p.returncode}")
        return p.stdout

    def fetch(self, *shas: str) -> None:
        self._ok(["git", "fetch", "--no-tags", "--depth=2", "origin", *shas])

    def commit_text(self, sha: str) -> str:
        return self._ok(["git", "cat-file", "commit", sha]).decode("utf-8", "surrogateescape")

    def merge_base(self, a: str, b: str) -> str | None:
        self._pair = (a, b)
        p = _run(["git", "merge-base", a, b])
        found = p.stdout.decode("ascii", "replace").strip()
        return found if p.returncode == 0 and SHA_RE.match(found) else None

    def deepen(self) -> None:
        if self._pair is None:
            raise GitError("deepen before merge-base")
        self._ok(["git", "fetch", "--no-tags", f"--deepen={DEEPEN_BY}", "origin", *self._pair])

    def diff_name_status_z(self, base: str, head: str) -> bytes:
        return self._ok(
            [
                "git",
                "diff",
                "-z",
                "--name-status",
                "--find-renames",
                "--find-copies",
                "--no-color",
                "--no-ext-diff",
                f"{base}...{head}",
            ]
        )


class _FaultyScopeMap(sel.ScopeMap):
    def classify(self, path: str) -> tuple[str, tuple[str, ...]]:
        raise RuntimeError("CS_FAULT_SELECTOR: injected selector fault")


def _outputs(r: Resolved) -> str:
    now = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    pairs = [
        ("tested_sha", r.tested_sha),
        ("head_sha", r.head_sha),
        ("base_sha", r.base_sha),
        ("tested_parents", json.dumps(list(r.tested_parents), separators=(",", ":"))),
        ("mode", r.mode),
        ("row", str(r.row)),
        ("reason", r.reason),
        ("paths", json.dumps(list(r.paths), separators=(",", ":"))),
        ("event", r.event),
        ("resolved_at", now),
    ]
    return "".join(f"{k}={v}\n" for k, v in pairs)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="ci_resolve.py")
    ap.add_argument("--event-path", required=True)
    ap.add_argument("--event-name", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--github-sha", required=True)
    ap.add_argument("--inputs-pr", default="")
    ap.add_argument("--inputs-head", default="")
    ap.add_argument("--output", required=True)
    args = ap.parse_args(argv)
    # The scope map is phase-B input: a load failure never fails the run (CS GREEN v1r1, R1).
    scope_map: sel.ScopeMap | None
    try:
        scope_map = sel.load_scope_map(sel.DEFAULT_SCOPE_MAP)
    except sel.ScopeMapError as exc:
        sys.stderr.write(f"ci_resolve: scope map unusable, FULL fallback: {exc}\n")
        scope_map = None
    if (
        scope_map is not None
        and os.environ.get("CS_TEST_MODE") == "1"
        and os.environ.get("CS_FAULT_SELECTOR") == "1"
    ):
        scope_map = _FaultyScopeMap(json.loads(sel.DEFAULT_SCOPE_MAP.read_text(encoding="utf-8")))
    try:
        payload = json.loads(Path(args.event_path).read_text(encoding="utf-8"))
        event = Event(
            name=args.event_name,
            payload=payload,
            github_sha=args.github_sha,
            repo=args.repo,
            inputs_pr=args.inputs_pr,
            inputs_head=args.inputs_head,
        )
        resolved = resolve(event, GhApi(), CliGit(), scope_map)
    except (ResolveError, OSError, ValueError) as exc:
        sys.stderr.write(f"ci_resolve: FATAL phase A: {exc}\n")
        return 1
    text = _outputs(resolved)
    try:
        with open(args.output, "a", encoding="utf-8") as fh:
            fh.write(text)
    except OSError as exc:
        sys.stderr.write(f"ci_resolve: FATAL output: {exc}\n")
        return 1
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
