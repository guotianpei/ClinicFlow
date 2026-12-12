"""CS end-to-end resolve CLI rows C01-C17 (CS CP0 v1r2 section 3).

The real ``ci/ci_resolve.py`` runs in a subprocess (``python3 -I``) with ``gh`` and ``git``
replaced by shims on PATH that replay recorded stdout/exit codes. Every row asserts the exit
code and either the complete output key set (success) or that no output was written (fatal).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from cs_support import H2, OUTPUT_KEYS, B, H, M, commit_text, run_resolve_cli

M05 = "haloflow/src/haloflow/m05/a.py"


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
        "git fetch": {"out": ""},
        f"git cat-file commit {M}": {"out": commit_text([B, H])},
        f"git cat-file commit {H}": {"out": commit_text([B])},
        "git merge-base": {"out": "1" * 40 + "\n"},
        "git diff": {"out": z("M", M05), "bytes": True},
        "gh api repos/o/r/pulls/7": {"out": api_pull()},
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


def test_cs_c01_draft_pr_scoped(tmp_path: Path) -> None:
    out = ok(*run_resolve_cli(tmp_path, scenario(), "pull_request", pr_payload(), M))
    assert (out["mode"], out["row"], json.loads(out["paths"])) == ("SCOPED", "7", ["tests/m05"])
    assert (out["tested_sha"], out["head_sha"], out["base_sha"]) == (M, H, B)
    assert json.loads(out["tested_parents"]) == [B, H]
    assert (out["reason"], out["event"]) == ("scoped", "pull_request")


def test_cs_c02_non_draft_pr_full(tmp_path: Path) -> None:
    sc = scenario(**{"gh api repos/o/r/pulls/7": {"out": api_pull(draft=False)}})
    out = ok(*run_resolve_cli(tmp_path, sc, "pull_request", pr_payload(draft=False), M)[:2])
    assert (out["mode"], out["row"], json.loads(out["paths"])) == ("FULL", "4", [])


def test_cs_c03_push_full(tmp_path: Path) -> None:
    payload = {"ref": "refs/heads/main", "before": B, "after": H}
    out = ok(*run_resolve_cli(tmp_path, scenario(), "push", payload, H)[:2])
    assert (out["mode"], out["row"], out["tested_sha"], out["head_sha"], out["base_sha"]) == (
        "FULL",
        "1",
        H,
        H,
        B,
    )


def test_cs_c04_dispatch_full(tmp_path: Path) -> None:
    out = ok(
        *run_resolve_cli(
            tmp_path,
            scenario(),
            "workflow_dispatch",
            {"inputs": {"pr": "7", "head": H}},
            "a" * 40,
            inputs={"pr": "7", "head": H},
        )[:2]
    )
    assert (out["mode"], out["row"], out["tested_sha"], out["head_sha"]) == ("FULL", "2", M, H)


def _dispatch(tmp: Path, sc: dict[str, Any]) -> tuple[int, dict[str, str] | None, str]:
    return run_resolve_cli(
        tmp,
        sc,
        "workflow_dispatch",
        {"inputs": {"pr": "7", "head": H}},
        "a" * 40,
        inputs={"pr": "7", "head": H},
    )


def test_cs_c05_dispatch_gh_fails(tmp_path: Path) -> None:
    fatal(*_dispatch(tmp_path, scenario(**{"gh api repos/o/r/pulls/7": {"out": "", "code": 1}})))


def test_cs_c06_dispatch_gh_malformed(tmp_path: Path) -> None:
    fatal(*_dispatch(tmp_path, scenario(**{"gh api repos/o/r/pulls/7": {"out": "{not json"}})))


def test_cs_c06b_dispatch_gh_missing_merge_sha(tmp_path: Path) -> None:
    body = json.loads(api_pull())
    del body["merge_commit_sha"]
    fatal(*_dispatch(tmp_path, scenario(**{"gh api repos/o/r/pulls/7": {"out": json.dumps(body)}})))


def test_cs_c07_tested_commit_unavailable(tmp_path: Path) -> None:
    sc = scenario(**{"git fetch": {"out": "", "code": 128}})
    fatal(*run_resolve_cli(tmp_path, sc, "pull_request", pr_payload(), M))


def test_cs_c08_parent_read_fails(tmp_path: Path) -> None:
    sc = scenario(**{f"git cat-file commit {M}": {"out": "", "code": 128}})
    fatal(*run_resolve_cli(tmp_path, sc, "pull_request", pr_payload(), M))


def test_cs_c08b_parent_line_malformed(tmp_path: Path) -> None:
    sc = scenario(**{f"git cat-file commit {M}": {"out": "tree x\nparent zz\n\nm\n"}})
    fatal(*run_resolve_cli(tmp_path, sc, "pull_request", pr_payload(), M))


def _pr(tmp: Path, **over: Any) -> dict[str, str]:
    return ok(*run_resolve_cli(tmp, scenario(**over), "pull_request", pr_payload(), M))


def test_cs_c09_diff_fails_full(tmp_path: Path) -> None:
    out = _pr(tmp_path, **{"git diff": {"out": "", "code": 128}})
    assert (out["mode"], out["row"], out["reason"]) == ("FULL", "5", "diff_failed")


def test_cs_c10_diff_not_nul_terminated_full(tmp_path: Path) -> None:
    out = _pr(tmp_path, **{"git diff": {"out": (b"M\x00" + M05.encode()).hex(), "bytes": True}})
    assert (out["mode"], out["reason"]) == ("FULL", "diff_parse_failed")


def test_cs_c11_rename_one_path_or_unknown_status_full(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    out = _pr(tmp_path / "a", **{"git diff": {"out": z("R100", M05), "bytes": True}})
    assert (out["mode"], out["reason"]) == ("FULL", "diff_parse_failed")
    out = _pr(tmp_path / "b", **{"git diff": {"out": z("X", M05), "bytes": True}})
    assert (out["mode"], out["reason"]) == ("FULL", "diff_parse_failed")


def test_cs_c12_merge_base_never_found_full(tmp_path: Path) -> None:
    out = _pr(tmp_path, **{"git merge-base": {"out": "", "code": 1}})
    assert (out["mode"], out["row"], out["reason"]) == ("FULL", "5", "merge_base_missing")


def test_cs_c13_pr_read_fails_full(tmp_path: Path) -> None:
    out = _pr(tmp_path, **{"gh api repos/o/r/pulls/7": {"out": "", "code": 1}})
    assert (out["mode"], out["row"], out["reason"]) == ("FULL", "5", "pr_read_failed")
    assert out["tested_sha"] == M  # phase A identity unaffected


def test_cs_c14_selector_fault_full(tmp_path: Path) -> None:
    code, out, _ = run_resolve_cli(
        tmp_path,
        scenario(),
        "pull_request",
        pr_payload(),
        M,
        extra_env={"CS_TEST_MODE": "1", "CS_FAULT_SELECTOR": "1"},
    )
    out2 = ok(code, out)
    assert (out2["mode"], out2["row"], out2["reason"]) == ("FULL", "5", "selector_error")


def test_cs_c14b_fault_switch_ignored_without_test_mode(tmp_path: Path) -> None:
    code, out, _ = run_resolve_cli(
        tmp_path, scenario(), "pull_request", pr_payload(), M, extra_env={"CS_FAULT_SELECTOR": "1"}
    )
    assert ok(code, out)["mode"] == "SCOPED"


def test_cs_c15_phase_a_failure_not_swallowed(tmp_path: Path) -> None:
    sc = scenario(**{f"git cat-file commit {M}": {"out": commit_text([B, H2])}})
    fatal(*run_resolve_cli(tmp_path, sc, "pull_request", pr_payload(), M))


def test_cs_c16_output_not_writable(tmp_path: Path) -> None:
    code, _, err = run_resolve_cli(
        tmp_path, scenario(), "pull_request", pr_payload(), M, output_writable=False
    )
    assert code == 1, (code, err)
    assert "ci_resolve: FATAL output:" in err, err


def test_cs_c17_superseded_head_stale(tmp_path: Path) -> None:
    out = _pr(tmp_path, **{"gh api repos/o/r/pulls/7": {"out": api_pull(head=H2)}})
    assert (out["mode"], out["row"], out["reason"], out["head_sha"]) == (
        "STALE",
        "0",
        "superseded_head",
        H,
    )
