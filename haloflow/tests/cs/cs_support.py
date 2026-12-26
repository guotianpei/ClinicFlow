"""Shared support for the CS (change-scoped CI) tests. Pure: no database, no network.

Contract pinned by these tests (Codex ALIGN c91c8de4 on CS CP0 v1r2,
``claude_cs-cp0-v1r2-2026-12-12.md``). Modules live in ``haloflow/ci`` and are stdlib-only.

``ci_select_mode``
  ``Change(status: str, paths: tuple[str, ...])``  (status as git prints it: A M D T, R075, C100)
  ``Ctx(event, ref=None, action=None, payload_draft=None, api_draft=None, api_labels=None,
        changes=None, flags=frozenset(), superseded=False)``
      ``api_labels``/``api_draft`` None means the run-time PR read failed or was not made;
      ``changes`` None means no change list; ``flags`` subset of
      {"pr_read_failed", "base_missing", "merge_base_missing", "diff_failed", "diff_parse_failed"}.
  ``Decision(mode, row, paths, reason)``; ``mode`` in FULL SCOPED NONE STALE;
      ``paths`` a sorted tuple.
  ``load_scope_map(path) -> ScopeMap`` raises ``ScopeMapError``; ``DEFAULT_SCOPE_MAP`` (Path).
      ``ScopeMap.always_full`` (list of globs in file order); ``ScopeMap.classify(path)`` is the
      per-path lookup ``select_mode`` calls (a fault there propagates out of ``select_mode``).
      Globs: ``**`` = zero or more whole segments, ``*`` = within one segment, case-sensitive.
  ``select_mode(ctx, scope_map) -> Decision`` (pure).

``ci_resolve``
  ``parse_name_status_z(data: bytes) -> tuple[Change, ...]`` raises ``DiffParseError``.
  ``parse_commit_parents(commit_text: str) -> list[str]`` raises ``ResolveError``.
  ``Event(name, payload, github_sha, repo, inputs_pr=None, inputs_head=None)``
  ``resolve(event, api, git, scope_map) -> Resolved`` raises ``ResolveError`` (phase A).
      api: ``get_pull(repo, number) -> dict`` (raises ``ApiError``)
      git: ``fetch(*shas)``, ``commit_text(sha) -> str``, ``merge_base(a, b) -> str | None``,
           ``deepen()``, ``diff_name_status_z(base, head) -> bytes``  (raise ``GitError``)
  ``Resolved``: tested_sha, head_sha, base_sha, tested_parents (tuple), mode, row, reason,
      paths (tuple), event.
  CLI: ``python3 -I ci/ci_resolve.py --event-path P --event-name N --repo R --github-sha S
      [--inputs-pr X --inputs-head Y] --output FILE`` using ``gh`` and ``git`` from PATH.

``ci_identity``
  ``FULL_INVENTORY`` (eleven (job, rows, part) tuples, P2), ``ADVISORY`` ((job, None, None)).
  ``artifact_name(kind, job, rows, part, run_id, attempt) -> str``.
  CLI ``stage`` and ``check`` (arguments in the CP0 v1r2 section 4).
"""

from __future__ import annotations

import importlib
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

HALOFLOW = Path(__file__).resolve().parents[2]
REPO = HALOFLOW.parent
CI = HALOFLOW / "ci"
WORKFLOW = REPO / ".github" / "workflows" / "m01.yml"
FIXTURES = Path(__file__).resolve().parent / "fixtures"

if str(CI) not in sys.path:
    sys.path.insert(0, str(CI))

# Fixed synthetic SHAs (40 lowercase hex).
B = "b" * 40
H = "c" * 40
M = "d" * 40
H2 = "e" * 40
X = "f" * 40
W = "a" * 40


def sel() -> ModuleType:
    return importlib.import_module("ci_select_mode")


def res() -> ModuleType:
    return importlib.import_module("ci_resolve")


def ident() -> ModuleType:
    return importlib.import_module("ci_identity")


def scope_map() -> Any:
    s = sel()
    return s.load_scope_map(s.DEFAULT_SCOPE_MAP)


def commit_text(parents: list[str], tree: str = "0" * 40) -> str:
    lines = [f"tree {tree}"] + [f"parent {p}" for p in parents]
    lines += ["author a <a@x> 0 +0000", "committer a <a@x> 0 +0000", "", "msg", ""]
    return "\n".join(lines)


def workflow() -> dict[str, Any]:
    import yaml

    data: dict[str, Any] = yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    # BaseLoader keeps every scalar a string and keeps the key "on" as "on".
    return data


def jobs() -> dict[str, Any]:
    j: dict[str, Any] = workflow()["jobs"]
    return j


def write_shim(directory: Path, name: str, scenario: Path) -> None:
    """An executable ``gh``/``git`` replaying ``scenario`` by **exact, complete argv array**.

    ``scenario`` is JSON: {"<tool> <arg1> <arg2> ...": {"out", "code", "bytes"}}. Each key is the
    canonical command line of a pinned command; its argv array is ``key.split(" ")`` (pinned
    arguments never contain whitespace, see ``argv_of``). The shim compares the **list**
    ``[tool, *sys.argv[1:]]`` with each key's array, so two arguments never equal one argument
    containing a space ("--no-tags --depth=2" as one element does not match). There is no prefix
    matching: any different, missing, merged, split or extra argument is unmatched, exits 97 and
    is logged as such. Every call is appended to ``calls.jsonl`` beside the scenario as
    {"argv": [tool, args...], "matched": bool} (lossless; CS RED v1r2, Codex R2).
    """
    shim = directory / name
    log = scenario.parent / "calls.jsonl"
    shim.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        f"sc = json.load(open({str(scenario)!r}))\n"
        "table = [(k.split(' '), v) for k, v in sc.items()]\n"
        f"argv = [{name!r}] + sys.argv[1:]\n"
        "hit = next((v for k, v in table if k == argv), None)\n"
        f"with open({str(log)!r}, 'a') as fh:\n"
        "    fh.write(json.dumps({'argv': argv, 'matched': hit is not None}) + '\\n')\n"
        "if hit is None:\n"
        "    sys.stderr.write('shim: unmatched ' + json.dumps(argv) + '\\n')\n"
        "    sys.exit(97)\n"
        "out = hit.get('out', '')\n"
        "if hit.get('bytes'):\n"
        "    sys.stdout.buffer.write(bytes.fromhex(out))\n"
        "else:\n"
        "    sys.stdout.write(out)\n"
        "sys.exit(hit.get('code', 0))\n",
        encoding="utf-8",
    )
    shim.chmod(shim.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def argv_of(command: str) -> list[str]:
    """The argv array of a pinned command line; refuses any ambiguous spelling."""
    parts = command.split(" ")
    assert all(p and not any(c.isspace() for c in p) for p in parts), command
    return parts


def run_resolve_cli(
    tmp: Path,
    scenario: dict[str, Any],
    event_name: str,
    payload: dict[str, Any],
    github_sha: str,
    inputs: dict[str, str] | None = None,
    output_writable: bool = True,
    extra_env: dict[str, str] | None = None,
) -> tuple[int, dict[str, str] | None, str]:
    """Run the real CLI with shimmed gh/git. Returns (exit code, parsed outputs or None, stderr)."""
    bindir = tmp / "bin"
    bindir.mkdir(exist_ok=True)
    sc = tmp / "scenario.json"
    for key in scenario:
        argv_of(key)
    sc.write_text(json.dumps(scenario), encoding="utf-8")
    write_shim(bindir, "gh", sc)
    write_shim(bindir, "git", sc)
    ev = tmp / "event.json"
    ev.write_text(json.dumps(payload), encoding="utf-8")
    out = tmp / "github_output"
    if output_writable:
        out.write_text("", encoding="utf-8")
    else:
        out.mkdir()  # a directory cannot be opened for append
    cmd = [
        sys.executable,
        "-I",
        str(CI / "ci_resolve.py"),
        "--event-path",
        str(ev),
        "--event-name",
        event_name,
        "--repo",
        "o/r",
        "--github-sha",
        github_sha,
        "--output",
        str(out),
    ]
    for k, v in (inputs or {}).items():
        cmd += [f"--inputs-{k}", v]
    env = {"PATH": f"{bindir}{os.pathsep}/usr/bin{os.pathsep}/bin", "HOME": str(tmp)}
    env.update(extra_env or {})
    p = subprocess.run(cmd, cwd=str(tmp), env=env, capture_output=True, text=True, timeout=60)
    outputs: dict[str, str] | None = None
    if output_writable:
        outputs = parse_github_output(out.read_text(encoding="utf-8"))
    return p.returncode, outputs, p.stderr


def calls(tmp: Path) -> list[str]:
    """The ordered gh/git call log of the last ``run_resolve_cli`` in ``tmp``.

    Each entry is returned as its canonical command line only after asserting the call matched
    and that the recorded argv array equals ``argv_of`` of that line, so the rendering is
    lossless (no recorded argument contains whitespace).
    """
    out: list[str] = []
    for rec in raw_calls(tmp):
        argv = [str(a) for a in rec["argv"]]
        assert rec["matched"], f"unmatched (wrong, merged or extra argv) call: {argv!r}"
        line = " ".join(argv)
        assert argv_of(line) == argv, argv
        out.append(line)
    return out


def raw_calls(tmp: Path) -> list[dict[str, Any]]:
    """The lossless call records: {"argv": [tool, args...], "matched": bool}."""
    log = tmp / "calls.jsonl"
    if not log.exists():
        return []
    return [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]


# The exact git/gh command lines the resolve CLI must issue (CS RED v1r1, Codex R2).
def fetch_cmd(*shas: str) -> str:
    return "git fetch --no-tags --depth=2 origin " + " ".join(shas)


def deepen_cmd(base: str, head: str) -> str:
    return f"git fetch --no-tags --deepen=50 origin {base} {head}"


def catfile_cmd(sha: str) -> str:
    return f"git cat-file commit {sha}"


def merge_base_cmd(base: str, head: str) -> str:
    return f"git merge-base {base} {head}"


def diff_cmd(base: str, head: str) -> str:
    return (
        "git diff -z --name-status --find-renames --find-copies --no-color --no-ext-diff "
        f"{base}...{head}"
    )


def pulls_cmd(number: int = 7) -> str:
    return f"gh api repos/o/r/pulls/{number}"


def parse_github_output(text: str) -> dict[str, str]:
    """Parse ``key=value`` lines (single-line values only; JSON values are one line)."""
    result: dict[str, str] = {}
    for line in text.splitlines():
        if not line:
            continue
        key, sep, value = line.partition("=")
        assert sep, f"malformed output line {line!r}"
        assert key not in result, f"duplicate output key {key}"
        result[key] = value
    return result


OUTPUT_KEYS = frozenset(
    {
        "tested_sha",
        "head_sha",
        "base_sha",
        "tested_parents",
        "mode",
        "row",
        "reason",
        "paths",
        "event",
        "resolved_at",
    }
)
