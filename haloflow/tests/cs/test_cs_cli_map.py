"""CS GREEN v1r1 rows C20-C23 (Codex REVISE 7bace75a R1): a scope-map fault is a phase-B
condition. CP0 v1r2 section 2 (M02: "a malformed map is rejected at load and the CLI falls back to
FULL") and section 3 (phase A fatal, phase B conservative FULL).

The real ``ci_resolve.py`` CLI runs from a temporary copy of ``haloflow/ci`` whose
``scope-map.json`` is replaced by one fault (or removed), with the same exact-argv ``gh``/``git``
shims as test_cs_cli.py. Expectations:
  * C20: valid phase A + each map fault -> exit 0, complete identity outputs, FULL row 5
    ``scope_map_error``; the PR read still happens (STALE/label/ready precedence is kept), the
    change list is never read (no merge-base, deepen or diff).
  * C21: a map fault together with a phase-A failure (parent mismatch, fetch failure, bad
    dispatch input) still exits 1 with no output: an unproven identity never becomes FULL.
  * C22: push and dispatch keep rows 1 and 2 with a broken map.
  * C23: with a broken map, a superseded head is STALE row 0, a labelled PR row 3, a non-draft PR
    row 4 (rows checked before row 5).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from cs_support import (
    CI,
    H2,
    OUTPUT_KEYS,
    B,
    H,
    M,
    argv_of,
    calls,
    catfile_cmd,
    commit_text,
    fetch_cmd,
    parse_github_output,
    pulls_cmd,
    write_shim,
)
from test_cs_cli import DISPATCH_SEQ, PR_A, api_pull, pr_payload, scenario

REASON = "scope_map_error"


def _valid_map() -> dict[str, Any]:
    data: dict[str, Any] = json.loads((CI / "scope-map.json").read_text(encoding="utf-8"))
    return data


def _write_json(p: Path, data: Any) -> None:
    p.write_text(json.dumps(data), encoding="utf-8")


def _unknown_key(p: Path) -> None:
    _write_json(p, {**_valid_map(), "extra": 1})


def _duplicate_key(p: Path) -> None:
    text = json.dumps(_valid_map())
    p.write_text(text[:-1] + ', "schema": 1}', encoding="utf-8")


def _non_list_field(p: Path) -> None:
    _write_json(p, {**_valid_map(), "always_full": "haloflow/ci/**"})


def _empty_targets(p: Path) -> None:
    m = _valid_map()
    m["scoped"][0]["targets"] = []
    _write_json(p, m)


def _malformed_json(p: Path) -> None:
    p.write_text("{not json", encoding="utf-8")


def _missing(p: Path) -> None:
    p.unlink()


FAULTS: dict[str, Callable[[Path], None]] = {
    "unknown_key": _unknown_key,
    "duplicate_key": _duplicate_key,
    "non_list_field": _non_list_field,
    "empty_targets": _empty_targets,
    "malformed_json": _malformed_json,
    "missing_file": _missing,
}


def run_cli(
    tmp: Path,
    fault: str,
    sc: dict[str, Any],
    event_name: str,
    payload: dict[str, Any],
    github_sha: str,
    inputs: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], str]:
    """The real CLI from a copy of haloflow/ci with one scope-map fault; exact-argv shims."""
    ci = tmp / "ci"
    ci.mkdir()
    for name in ("ci_resolve.py", "ci_select_mode.py", "scope-map.json"):
        shutil.copyfile(CI / name, ci / name)
    FAULTS[fault](ci / "scope-map.json")
    bindir = tmp / "bin"
    bindir.mkdir()
    scen = tmp / "scenario.json"
    for key in sc:
        argv_of(key)
    scen.write_text(json.dumps(sc), encoding="utf-8")
    write_shim(bindir, "gh", scen)
    write_shim(bindir, "git", scen)
    ev = tmp / "event.json"
    ev.write_text(json.dumps(payload), encoding="utf-8")
    out = tmp / "github_output"
    out.write_text("", encoding="utf-8")
    cmd = [
        sys.executable,
        "-I",
        str(ci / "ci_resolve.py"),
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
    p = subprocess.run(cmd, cwd=str(tmp), env=env, capture_output=True, text=True, timeout=60)
    return p.returncode, parse_github_output(out.read_text(encoding="utf-8")), p.stderr


def full_identity(code: int, out: dict[str, str], err: str) -> dict[str, str]:
    assert code == 0, (code, err)
    assert set(out) == OUTPUT_KEYS, out
    assert (out["tested_sha"], out["head_sha"], out["base_sha"]) == (M, H, B), out
    assert json.loads(out["tested_parents"]) == [B, H], out
    return out


def fatal(code: int, out: dict[str, str], err: str) -> None:
    assert code == 1, (code, err)
    assert "ci_resolve: FATAL phase A:" in err, err
    assert out == {}, out


def _dispatch(tmp: Path, fault: str, sc: dict[str, Any], **inputs: str) -> Any:
    ins = {"pr": "7", "head": H, **inputs}
    return run_cli(tmp, fault, sc, "workflow_dispatch", {"inputs": ins}, "a" * 40, inputs=ins)


# --- C20: valid identity + map fault -> FULL row 5 scope_map_error ---------------------------


@pytest.mark.parametrize("fault", sorted(FAULTS))
def test_cs_c20_map_fault_after_valid_identity_is_full(tmp_path: Path, fault: str) -> None:
    out = full_identity(*run_cli(tmp_path, fault, scenario(), "pull_request", pr_payload(), M))
    assert (out["mode"], out["row"], out["reason"], out["paths"]) == ("FULL", "5", REASON, "[]")
    assert calls(tmp_path) == PR_A + [pulls_cmd()]  # PR read kept; change list never read


# --- C21: map fault never rescues a phase-A failure -----------------------------------------


@pytest.mark.parametrize("fault", sorted(FAULTS))
def test_cs_c21_map_fault_with_parent_mismatch_is_fatal(tmp_path: Path, fault: str) -> None:
    sc = scenario(**{catfile_cmd(M): {"out": commit_text([B, H2])}})
    fatal(*run_cli(tmp_path, fault, sc, "pull_request", pr_payload(), M))
    assert calls(tmp_path) == PR_A


def test_cs_c21b_map_fault_with_unavailable_tested_is_fatal(tmp_path: Path) -> None:
    sc = scenario(**{fetch_cmd(M, H, B): {"out": "", "code": 128}})
    fatal(*run_cli(tmp_path, "unknown_key", sc, "pull_request", pr_payload(), M))
    assert calls(tmp_path) == [fetch_cmd(M, H, B)]


def test_cs_c21c_map_fault_with_bad_dispatch_input_is_fatal(tmp_path: Path) -> None:
    fatal(*_dispatch(tmp_path, "missing_file", scenario(), head=H.upper()))
    assert calls(tmp_path) == []


def test_cs_c21d_map_fault_with_dispatch_parent_mismatch_is_fatal(tmp_path: Path) -> None:
    sc = scenario(**{catfile_cmd(M): {"out": commit_text([B, H2])}})
    fatal(*_dispatch(tmp_path, "malformed_json", sc))
    assert calls(tmp_path) == DISPATCH_SEQ


# --- C22: push and dispatch rows do not depend on the map ------------------------------------


@pytest.mark.parametrize("fault", ["unknown_key", "missing_file"])
def test_cs_c22_push_full_row1_with_broken_map(tmp_path: Path, fault: str) -> None:
    payload = {"ref": "refs/heads/main", "before": B, "after": H}
    code, out, err = run_cli(tmp_path, fault, scenario(), "push", payload, H)
    assert code == 0, (code, err)
    assert set(out) == OUTPUT_KEYS
    assert (out["mode"], out["row"], out["reason"]) == ("FULL", "1", "push_protected")
    assert (out["tested_sha"], out["base_sha"]) == (H, B)
    assert calls(tmp_path) == [fetch_cmd(H), catfile_cmd(H)]


@pytest.mark.parametrize("fault", ["duplicate_key", "missing_file"])
def test_cs_c22b_dispatch_full_row2_with_broken_map(tmp_path: Path, fault: str) -> None:
    out = full_identity(*_dispatch(tmp_path, fault, scenario()))
    assert (out["mode"], out["row"], out["reason"]) == ("FULL", "2", "dispatch")
    assert calls(tmp_path) == DISPATCH_SEQ


# --- C23: rows 0, 3 and 4 still precede the row-5 map fault ----------------------------------


@pytest.mark.parametrize(
    ("pull", "payload_draft", "expected"),
    [
        (api_pull(head=H2), True, ("STALE", "0", "superseded_head")),
        (api_pull(labels=("full-ci",)), True, ("FULL", "3", "label_full_ci")),
        (api_pull(draft=False), False, ("FULL", "4", "not_draft")),
    ],
    ids=["superseded", "labelled", "not_draft"],
)
def test_cs_c23_earlier_rows_precede_map_fault(
    tmp_path: Path, pull: str, payload_draft: bool, expected: tuple[str, str, str]
) -> None:
    sc = scenario(**{pulls_cmd(): {"out": pull}})
    payload = pr_payload(draft=payload_draft)
    out = full_identity(*run_cli(tmp_path, "empty_targets", sc, "pull_request", payload, M))
    assert (out["mode"], out["row"], out["reason"]) == expected
    assert calls(tmp_path) == PR_A + [pulls_cmd()]
