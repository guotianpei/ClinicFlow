"""CS end-to-end resolve CLI rows C01-C19 (CS CP0 v1r2 section 3; RED v1r1 Codex R2).

The real ``ci/ci_resolve.py`` runs in a subprocess (``python3 -I``) with ``gh`` and ``git``
replaced by shims on PATH. The shims match the **complete argv exactly** (no prefixes) and log
every call, so each row asserts:
  * the exit code and either the complete output key set (success) or no output (fatal);
  * the exact, ordered gh/git command sequence: fetched revisions and options, the three-dot
    NUL name-status rename/copy diff, merge-base operands, bounded deepening, and the absence of
    any phase-B call after a phase-A failure.

Pinned command lines (``cs_support``):
  git fetch --no-tags --depth=2 origin <tested> <head> <base>      (PR, dispatch)
  git fetch --no-tags --depth=2 origin <sha>                       (push)
  git cat-file commit <tested>
  gh api repos/<repo>/pulls/<n>
  git merge-base <base> <head>
  git fetch --no-tags --deepen=50 origin <base> <head>             (at most 10 times)
  git diff -z --name-status --find-renames --find-copies --no-color --no-ext-diff <base>...<head>
Order: PR = fetch, cat-file, pulls read, then (only for a draft, unlabelled, current-head PR)
merge-base [deepen, merge-base]* and diff. Dispatch = pulls read, fetch, cat-file. Push = fetch,
cat-file. A phase-A failure stops before the pulls read (PR) or after it (dispatch).
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from cs_support import (
    H2,
    OUTPUT_KEYS,
    B,
    H,
    M,
    calls,
    catfile_cmd,
    commit_text,
    deepen_cmd,
    diff_cmd,
    fetch_cmd,
    merge_base_cmd,
    pulls_cmd,
    raw_calls,
    run_resolve_cli,
    write_shim,
)

M05 = "haloflow/src/haloflow/m05/a.py"
MB = "1" * 40
PR_A = [fetch_cmd(M, H, B), catfile_cmd(M)]
PR_FULL_SEQ = PR_A + [pulls_cmd(), merge_base_cmd(B, H), diff_cmd(B, H)]
DISPATCH_SEQ = [pulls_cmd(), fetch_cmd(M, H, B), catfile_cmd(M)]


def pr_payload(draft: bool = True, head: str = H, base: str = B) -> dict[str, Any]:
    return {
        "action": "synchronize",
        "number": 7,
        "pull_request": {
            "number": 7,
            "draft": draft,
            "head": {"sha": head},
            "base": {"sha": base},
            "labels": [],
        },
    }


def api_pull(
    head: str = H,
    draft: bool = True,
    labels: tuple[str, ...] = (),
    merge: str | None = M,
    mergeable: Any = True,
) -> str:
    return json.dumps(
        {
            "number": 7,
            "draft": draft,
            "head": {"sha": head},
            "base": {"sha": B},
            "merge_commit_sha": merge,
            "mergeable": mergeable,
            "labels": [{"name": n} for n in labels],
        }
    )


def z(*items: str) -> str:
    return b"".join(i.encode() + b"\x00" for i in items).hex()


def scenario(**over: Any) -> dict[str, Any]:
    sc: dict[str, Any] = {
        fetch_cmd(M, H, B): {"out": ""},
        fetch_cmd(H): {"out": ""},
        catfile_cmd(M): {"out": commit_text([B, H])},
        catfile_cmd(H): {"out": commit_text([B])},
        merge_base_cmd(B, H): {"out": MB + "\n"},
        deepen_cmd(B, H): {"out": ""},
        diff_cmd(B, H): {"out": z("M", M05), "bytes": True},
        pulls_cmd(): {"out": api_pull()},
    }
    sc.update(over)
    return sc


def ok(code: int, out: dict[str, str] | None, err: str = "") -> dict[str, str]:
    assert code == 0, (code, err)
    assert out is not None and set(out) == OUTPUT_KEYS, out
    for k in ("tested_sha", "head_sha", "base_sha"):
        assert len(out[k]) == 40 and all(c in "0123456789abcdef" for c in out[k]), (k, out[k])
    assert isinstance(json.loads(out["tested_parents"]), list)
    assert isinstance(json.loads(out["paths"]), list)
    assert out["resolved_at"].endswith("Z")
    return out


def fatal(code: int, out: dict[str, str] | None, err: str) -> None:
    """Phase A refusal: exit exactly 1, a pinned diagnostic, and no output at all."""
    assert code == 1, (code, err)
    assert "ci_resolve: FATAL phase A:" in err, err
    assert out == {}, out  # nothing at all, in particular no mode=


def _pr(tmp: Path, payload: dict[str, Any] | None = None, **over: Any) -> dict[str, str]:
    return ok(*run_resolve_cli(tmp, scenario(**over), "pull_request", payload or pr_payload(), M))


def _dispatch(tmp: Path, sc: dict[str, Any]) -> tuple[int, dict[str, str] | None, str]:
    return run_resolve_cli(
        tmp,
        sc,
        "workflow_dispatch",
        {"inputs": {"pr": "7", "head": H}},
        "a" * 40,
        inputs={"pr": "7", "head": H},
    )


# --- successes, with the exact command sequence ---------------------------------------------


def test_cs_c01_draft_pr_scoped(tmp_path: Path) -> None:
    out = _pr(tmp_path)
    assert (out["mode"], out["row"], json.loads(out["paths"])) == ("SCOPED", "7", ["tests/m05"])
    assert (out["tested_sha"], out["head_sha"], out["base_sha"]) == (M, H, B)
    assert json.loads(out["tested_parents"]) == [B, H]
    assert (out["reason"], out["event"]) == ("scoped", "pull_request")
    assert calls(tmp_path) == PR_FULL_SEQ


def test_cs_c02_non_draft_pr_full(tmp_path: Path) -> None:
    out = _pr(tmp_path, pr_payload(draft=False), **{pulls_cmd(): {"out": api_pull(draft=False)}})
    assert (out["mode"], out["row"], json.loads(out["paths"])) == ("FULL", "4", [])
    assert calls(tmp_path) == PR_A + [pulls_cmd()]


def test_cs_c02b_labelled_pr_full_no_diff(tmp_path: Path) -> None:
    out = _pr(tmp_path, **{pulls_cmd(): {"out": api_pull(labels=("full-ci",))}})
    assert (out["mode"], out["row"]) == ("FULL", "3")
    assert calls(tmp_path) == PR_A + [pulls_cmd()]


def test_cs_c03_push_full(tmp_path: Path) -> None:
    payload = {"ref": "refs/heads/main", "before": B, "after": H}
    out = ok(*run_resolve_cli(tmp_path, scenario(), "push", payload, H))
    got = (out["mode"], out["row"], out["tested_sha"], out["head_sha"], out["base_sha"])
    assert got == ("FULL", "1", H, H, B)
    assert json.loads(out["tested_parents"]) == [B]
    assert calls(tmp_path) == [fetch_cmd(H), catfile_cmd(H)]


def test_cs_c04_dispatch_full(tmp_path: Path) -> None:
    out = ok(*_dispatch(tmp_path, scenario()))
    assert (out["mode"], out["row"], out["tested_sha"], out["head_sha"]) == ("FULL", "2", M, H)
    assert calls(tmp_path) == DISPATCH_SEQ


# --- phase A fatal: no outputs, no phase-B calls ---------------------------------------------


def test_cs_c05_dispatch_gh_fails(tmp_path: Path) -> None:
    fatal(*_dispatch(tmp_path, scenario(**{pulls_cmd(): {"out": "", "code": 1}})))
    assert calls(tmp_path) == [pulls_cmd()]


def test_cs_c06_dispatch_gh_malformed(tmp_path: Path) -> None:
    fatal(*_dispatch(tmp_path, scenario(**{pulls_cmd(): {"out": "{not json"}})))
    assert calls(tmp_path) == [pulls_cmd()]


def test_cs_c06b_dispatch_gh_missing_merge_sha(tmp_path: Path) -> None:
    body = json.loads(api_pull())
    del body["merge_commit_sha"]
    fatal(*_dispatch(tmp_path, scenario(**{pulls_cmd(): {"out": json.dumps(body)}})))
    assert calls(tmp_path) == [pulls_cmd()]


def test_cs_c07_tested_commit_unavailable(tmp_path: Path) -> None:
    sc = scenario(**{fetch_cmd(M, H, B): {"out": "", "code": 128}})
    fatal(*run_resolve_cli(tmp_path, sc, "pull_request", pr_payload(), M))
    assert calls(tmp_path) == [fetch_cmd(M, H, B)]


def test_cs_c08_parent_read_fails(tmp_path: Path) -> None:
    sc = scenario(**{catfile_cmd(M): {"out": "", "code": 128}})
    fatal(*run_resolve_cli(tmp_path, sc, "pull_request", pr_payload(), M))
    assert calls(tmp_path) == PR_A


def test_cs_c08b_parent_line_malformed(tmp_path: Path) -> None:
    sc = scenario(**{catfile_cmd(M): {"out": "tree x\nparent zz\n\nm\n"}})
    fatal(*run_resolve_cli(tmp_path, sc, "pull_request", pr_payload(), M))
    assert calls(tmp_path) == PR_A


def test_cs_c15_phase_a_failure_not_swallowed(tmp_path: Path) -> None:
    sc = scenario(**{catfile_cmd(M): {"out": commit_text([B, H2])}})
    fatal(*run_resolve_cli(tmp_path, sc, "pull_request", pr_payload(), M))
    assert calls(tmp_path) == PR_A  # no pulls read, merge-base or diff after a phase-A failure


def test_cs_c15b_dispatch_parent_mismatch_fatal(tmp_path: Path) -> None:
    sc = scenario(**{catfile_cmd(M): {"out": commit_text([B, H2])}})
    fatal(*_dispatch(tmp_path, sc))
    assert calls(tmp_path) == DISPATCH_SEQ


# --- phase B degradation ---------------------------------------------------------------------


def test_cs_c09_diff_fails_full(tmp_path: Path) -> None:
    out = _pr(tmp_path, **{diff_cmd(B, H): {"out": "", "code": 128}})
    assert (out["mode"], out["row"], out["reason"]) == ("FULL", "5", "diff_failed")
    assert calls(tmp_path) == PR_FULL_SEQ


def test_cs_c10_diff_not_nul_terminated_full(tmp_path: Path) -> None:
    raw = (b"M\x00" + M05.encode()).hex()
    out = _pr(tmp_path, **{diff_cmd(B, H): {"out": raw, "bytes": True}})
    assert (out["mode"], out["reason"]) == ("FULL", "diff_parse_failed")


@pytest.mark.parametrize("payload", [("R100", M05), ("X", M05)])
def test_cs_c11_rename_one_path_or_unknown_status_full(
    tmp_path: Path, payload: tuple[str, str]
) -> None:
    out = _pr(tmp_path, **{diff_cmd(B, H): {"out": z(*payload), "bytes": True}})
    assert (out["mode"], out["reason"]) == ("FULL", "diff_parse_failed")


def test_cs_c12_merge_base_never_found_full(tmp_path: Path) -> None:
    out = _pr(tmp_path, **{merge_base_cmd(B, H): {"out": "", "code": 1}})
    assert (out["mode"], out["row"], out["reason"]) == ("FULL", "5", "merge_base_missing")
    want = PR_A + [pulls_cmd(), merge_base_cmd(B, H)]
    want += [deepen_cmd(B, H), merge_base_cmd(B, H)] * 10
    assert calls(tmp_path) == want  # bounded: exactly 10 deepens, then no diff


def test_cs_c13_pr_read_fails_full(tmp_path: Path) -> None:
    out = _pr(tmp_path, **{pulls_cmd(): {"out": "", "code": 1}})
    assert (out["mode"], out["row"], out["reason"]) == ("FULL", "5", "pr_read_failed")
    assert out["tested_sha"] == M  # phase A identity unaffected
    assert calls(tmp_path) == PR_A + [pulls_cmd()]


def test_cs_c14_selector_fault_full(tmp_path: Path) -> None:
    code, out, err = run_resolve_cli(
        tmp_path,
        scenario(),
        "pull_request",
        pr_payload(),
        M,
        extra_env={"CS_TEST_MODE": "1", "CS_FAULT_SELECTOR": "1"},
    )
    out2 = ok(code, out, err)
    assert (out2["mode"], out2["row"], out2["reason"]) == ("FULL", "5", "selector_error")


def test_cs_c14b_fault_switch_ignored_without_test_mode(tmp_path: Path) -> None:
    code, out, err = run_resolve_cli(
        tmp_path, scenario(), "pull_request", pr_payload(), M, extra_env={"CS_FAULT_SELECTOR": "1"}
    )
    assert ok(code, out, err)["mode"] == "SCOPED"


def test_cs_c16_output_not_writable(tmp_path: Path) -> None:
    code, _, err = run_resolve_cli(
        tmp_path, scenario(), "pull_request", pr_payload(), M, output_writable=False
    )
    assert code == 1, (code, err)
    assert "ci_resolve: FATAL output:" in err, err


def test_cs_c17_superseded_head_stale(tmp_path: Path) -> None:
    out = _pr(tmp_path, **{pulls_cmd(): {"out": api_pull(head=H2)}})
    got = (out["mode"], out["row"], out["reason"], out["head_sha"])
    assert got == ("STALE", "0", "superseded_head", H)
    assert calls(tmp_path) == PR_A + [pulls_cmd()]


# --- the replay itself discriminates (controls for R2) ----------------------------------------


DIFF_OPTS = [
    "-z",
    "--name-status",
    "--find-renames",
    "--find-copies",
    "--no-color",
    "--no-ext-diff",
]


@pytest.mark.parametrize(
    "argv",
    [
        # two-dot range instead of three-dot
        ["diff", *DIFF_OPTS, f"{B}..{H}"],
        # missing -z
        ["diff", *DIFF_OPTS[1:], f"{B}...{H}"],
        # --name-only instead of --name-status
        ["diff", "-z", "--name-only", *DIFF_OPTS[2:], f"{B}...{H}"],
        # missing --find-copies
        ["diff", *DIFF_OPTS[:3], *DIFF_OPTS[4:], f"{B}...{H}"],
        # wrong operands
        ["diff", *DIFF_OPTS, f"{H}...{B}"],
        # wrong fetched revision / missing option / extra argument
        ["fetch", "--no-tags", "--depth=2", "origin", M, H, H2],
        ["fetch", "--depth=2", "origin", M, H, B],
        ["fetch", "--no-tags", "--depth=2", "origin", M, H, B, "extra"],
        ["merge-base", H, B],
        ["cat-file", "-p", M],
        # merged arguments: same characters when joined with spaces, different argv (v1r2)
        ["fetch", "--no-tags --depth=2", "origin", M, H, B],
        ["fetch", "--no-tags", "--depth=2", f"origin {M}", H, B],
        ["diff", "-z --name-status", *DIFF_OPTS[2:], f"{B}...{H}"],
        ["merge-base", f"{B} {H}"],
        ["cat-file", f"commit {M}"],
        # split argument
        ["diff", *DIFF_OPTS, B, f"...{H}"],
    ],
)
def test_cs_c18_shim_refuses_wrong_git_argv(tmp_path: Path, argv: list[str]) -> None:
    sc = tmp_path / "scenario.json"
    sc.write_text(json.dumps(scenario()), encoding="utf-8")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    write_shim(bindir, "git", sc)
    p = subprocess.run([str(bindir / "git"), *argv], capture_output=True)
    assert p.returncode == 97
    assert raw_calls(tmp_path) == [{"argv": ["git", *argv], "matched": False}]
    with pytest.raises(AssertionError):
        calls(tmp_path)


def test_cs_c19_shim_accepts_exact_argv_control(tmp_path: Path) -> None:
    sc = tmp_path / "scenario.json"
    sc.write_text(json.dumps(scenario()), encoding="utf-8")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    write_shim(bindir, "git", sc)
    p = subprocess.run([str(bindir / "git"), "diff", *DIFF_OPTS, f"{B}...{H}"], capture_output=True)
    assert p.returncode == 0 and p.stdout == bytes.fromhex(z("M", M05))
    assert raw_calls(tmp_path) == [
        {"argv": ["git", "diff", *DIFF_OPTS, f"{B}...{H}"], "matched": True}
    ]
    assert calls(tmp_path) == [diff_cmd(B, H)]
