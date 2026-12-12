"""Change-scoped CI: the pure mode selector (CS, plan v2 section 2; CS CP0 v1r2 section 2).

``select_mode(ctx, scope_map) -> Decision`` decides, for one workflow run, whether the gated
suite runs in full (FULL), runs only the mapped test directories as an advisory job (SCOPED),
does not run at all (NONE, documentation-only draft PRs) or must not run because the run was
superseded by a newer head (STALE). It performs no I/O; ``ci_resolve.py`` gathers the inputs.

Decision table (plan v2 2.2, first match wins; the row number is reported):

  push to a protected branch            FULL  row 1  push_protected
  workflow_dispatch                     FULL  row 2  dispatch
  any other non-PR event                FULL  row 5  unexpected_event
  PR: run-time PR read failed           FULL  row 5  pr_read_failed
  PR: event head is not the current     STALE row 0  superseded_head
  PR: label ``full-ci`` (API snapshot)  FULL  row 3  label_full_ci
  PR: not draft (payload AND API)       FULL  row 4  not_draft
  PR: phase-B flag / no list / empty    FULL  row 5  <flag> | diff_failed | empty_diff
      / more than max_files entries                  | too_many_files
  PR: any invalid, always-FULL or       FULL  row 5  invalid_path | always_full_path
      unmapped path (old and new names)              | unmapped_path
  PR: documentation only                NONE  row 6  docs_only
  PR: otherwise                         SCOPED row 7 scoped, sorted union of targets

Globs (scope map): ``**`` matches zero or more whole path segments, ``*`` matches within one
segment; matching is case-sensitive and nothing else is special. Stdlib only; run with the
runner's ``python3 -I``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_SCOPE_MAP = Path(__file__).with_name("scope-map.json")

PROTECTED_PUSH_REFS = ("refs/heads/main", "refs/heads/feature/m01-tenant-context")
FULL_CI_LABEL = "full-ci"
# Phase-B flags in the order they are reported when several are set.
# ``scope_map_error``: the scope map could not be loaded (phase B; CS GREEN v1r1, Codex R1).
ROW5_FLAGS = (
    "scope_map_error",
    "base_missing",
    "merge_base_missing",
    "diff_failed",
    "diff_parse_failed",
)
KNOWN_FLAGS = frozenset({"pr_read_failed", *ROW5_FLAGS})

INVALID = "invalid"
ALWAYS_FULL = "always_full"
DOCS = "docs"
SCOPED = "scoped"
UNMAPPED = "unmapped"


class ScopeMapError(Exception):
    """The scope map file is missing, malformed or violates its closed schema."""


@dataclass(frozen=True)
class Change:
    """One entry of ``git diff --name-status``: the status token and its one or two paths."""

    status: str
    paths: tuple[str, ...]


@dataclass(frozen=True)
class Ctx:
    """Selector inputs. ``api_*`` None: the run-time PR read failed or was not made."""

    event: str
    ref: str | None = None
    action: str | None = None
    payload_draft: bool | None = None
    api_draft: bool | None = None
    api_labels: tuple[str, ...] | None = None
    changes: tuple[Change, ...] | None = None
    flags: frozenset[str] = field(default_factory=frozenset)
    superseded: bool = False


@dataclass(frozen=True)
class Decision:
    mode: str
    row: int
    paths: tuple[str, ...]
    reason: str


def _segment_regex(segment: str) -> re.Pattern[str]:
    return re.compile("".join(".*" if c == "*" else re.escape(c) for c in segment) + r"\Z")


class _Glob:
    def __init__(self, pattern: str) -> None:
        self.pattern = pattern
        self.parts: list[str | re.Pattern[str]] = [
            p if p == "**" else _segment_regex(p) for p in pattern.split("/")
        ]

    def match(self, path: str) -> bool:
        return self._match(0, path.split("/"), 0)

    def _match(self, i: int, segs: list[str], j: int) -> bool:
        if i == len(self.parts):
            return j == len(segs)
        part = self.parts[i]
        if part == "**":
            return any(self._match(i + 1, segs, k) for k in range(j, len(segs) + 1))
        assert isinstance(part, re.Pattern)
        return j < len(segs) and part.match(segs[j]) is not None and self._match(i + 1, segs, j + 1)


def invalid_path(path: str) -> bool:
    """Path content the selector refuses to scope (plan S24): FULL, ``invalid_path``."""
    if not path or path.startswith("/") or path.endswith("/") or "\\" in path:
        return True
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in path):
        return True
    try:
        path.encode("utf-8")  # surrogate escapes from non-UTF-8 bytes do not encode
    except UnicodeEncodeError:
        return True
    return any(seg in ("", ".", "..") for seg in path.split("/"))


class ScopeMap:
    """The loaded ``scope-map.json``. ``classify`` is the per-path lookup ``select_mode`` uses."""

    def __init__(self, raw: dict[str, Any]) -> None:
        self.max_files: int = raw["max_files"]
        self.docs_allowlist: list[str] = list(raw["docs_allowlist"])
        self.docs_denylist: list[str] = list(raw["docs_denylist"])
        self.always_full: list[str] = list(raw["always_full"])
        self.scoped: list[tuple[list[str], list[str]]] = [
            (list(e["paths"]), list(e["targets"])) for e in raw["scoped"]
        ]
        self._allow = [_Glob(g) for g in self.docs_allowlist]
        self._deny = [_Glob(g) for g in self.docs_denylist]
        self._full = [_Glob(g) for g in self.always_full]
        self._scoped = [([_Glob(g) for g in ps], ts) for ps, ts in self.scoped]

    def classify(self, path: str) -> tuple[str, tuple[str, ...]]:
        """(category, targets). Categories: invalid, always_full, docs, scoped, unmapped."""
        if invalid_path(path):
            return (INVALID, ())
        if any(g.match(path) for g in self._full):
            return (ALWAYS_FULL, ())
        if any(g.match(path) for g in self._allow) and not any(g.match(path) for g in self._deny):
            return (DOCS, ())
        targets: set[str] = set()
        for globs, ts in self._scoped:
            if any(g.match(path) for g in globs):
                targets.update(ts)
        if targets:
            return (SCOPED, tuple(sorted(targets)))
        return (UNMAPPED, ())


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ScopeMapError(f"duplicate key {k!r}")
        out[k] = v
    return out


def _globs(value: Any, name: str) -> None:
    if not isinstance(value, list) or not value:
        raise ScopeMapError(f"{name} must be a non-empty list")
    for g in value:
        if not isinstance(g, str) or not g or invalid_path(g.replace("*", "x")):
            raise ScopeMapError(f"{name}: invalid glob {g!r}")


def load_scope_map(path: Path | str) -> ScopeMap:
    """Load and validate the closed-schema scope map; any defect raises ``ScopeMapError``."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=_no_duplicates)
    except ScopeMapError:
        raise
    except (OSError, ValueError) as exc:
        raise ScopeMapError(f"cannot read scope map: {exc}") from exc
    keys = {"schema", "max_files", "docs_allowlist", "docs_denylist", "always_full", "scoped"}
    if not isinstance(raw, dict) or set(raw) != keys:
        raise ScopeMapError(f"scope map keys must be exactly {sorted(keys)}")
    if type(raw["schema"]) is not int or raw["schema"] != 1:
        raise ScopeMapError("schema must be the integer 1")
    if type(raw["max_files"]) is not int or raw["max_files"] < 1:
        raise ScopeMapError("max_files must be a positive integer")
    _globs(raw["docs_allowlist"], "docs_allowlist")
    _globs(raw["docs_denylist"], "docs_denylist")
    _globs(raw["always_full"], "always_full")
    if not isinstance(raw["scoped"], list) or not raw["scoped"]:
        raise ScopeMapError("scoped must be a non-empty list")
    for entry in raw["scoped"]:
        if not isinstance(entry, dict) or set(entry) != {"paths", "targets"}:
            raise ScopeMapError("each scoped entry has exactly paths and targets")
        _globs(entry["paths"], "scoped.paths")
        _globs(entry["targets"], "scoped.targets")
    return ScopeMap(raw)


def _full(row: int, reason: str) -> Decision:
    return Decision("FULL", row, (), reason)


def select_mode(ctx: Ctx, scope_map: ScopeMap | None) -> Decision:
    """The decision table above. A fault in ``scope_map.classify`` propagates (S28).

    ``scope_map`` None (it failed to load) is only legal with the ``scope_map_error`` flag,
    which decides row 5 before any path is looked up; push and dispatch never use it.
    """
    if ctx.event == "push":
        if ctx.ref in PROTECTED_PUSH_REFS:
            return _full(1, "push_protected")
        return _full(5, "unexpected_event")
    if ctx.event == "workflow_dispatch":
        return _full(2, "dispatch")
    if ctx.event != "pull_request":
        return _full(5, "unexpected_event")

    unknown = set(ctx.flags) - KNOWN_FLAGS
    if unknown:
        raise ValueError(f"unknown selector flags {sorted(unknown)}")
    if "pr_read_failed" in ctx.flags or ctx.api_draft is None or ctx.api_labels is None:
        return _full(5, "pr_read_failed")
    if ctx.superseded:
        return Decision("STALE", 0, (), "superseded_head")
    if FULL_CI_LABEL in ctx.api_labels:
        return _full(3, "label_full_ci")
    if not (ctx.payload_draft is True and ctx.api_draft is True):
        return _full(4, "not_draft")
    for flag in ROW5_FLAGS:
        if flag in ctx.flags:
            return _full(5, flag)
    if ctx.changes is None:
        return _full(5, "diff_failed")
    if scope_map is None:
        raise ValueError("no scope map without the scope_map_error flag")
    if not ctx.changes:
        return _full(5, "empty_diff")
    if len(ctx.changes) > scope_map.max_files:
        return _full(5, "too_many_files")

    categories: set[str] = set()
    targets: set[str] = set()
    for change in ctx.changes:
        for path in change.paths:  # renames and copies: old and new names both count
            category, ts = scope_map.classify(path)
            categories.add(category)
            targets.update(ts)
    for category, reason in (
        (INVALID, "invalid_path"),
        (ALWAYS_FULL, "always_full_path"),
        (UNMAPPED, "unmapped_path"),
    ):
        if category in categories:
            return _full(5, reason)
    if categories == {DOCS}:
        return Decision("NONE", 6, (), "docs_only")
    return Decision("SCOPED", 7, tuple(sorted(targets)), "scoped")
