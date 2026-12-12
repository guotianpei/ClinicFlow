"""CS workflow wiring rows WF01-WF15 and the aggregate's pre-checkout step ID13/ID14
(CS CP0 v1r2 sections 4-5). Static over the parsed ``.github/workflows/m01.yml``; expressions
are evaluated with the strict subset evaluator ``gh_expr`` where a row is about behaviour.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path
from typing import Any

import gh_expr
import pytest
from cs_support import FIXTURES, WORKFLOW, ident, jobs, workflow

BASELINE = FIXTURES / "m01_baseline_dab1b80.yml"
BASELINE_SHA256 = "a8f255e4c0d9e0067c56dee910e91038cd038a67765a0a8795f81eaf3e066d27"
FULL_JOBS = ["verify-m01", "verify-m01-reach", "verify-m01-mutation", "verify-m01-b2-mutation"]
ADVISORY_JOB = "verify-m01-scoped"
EXEC_JOBS = FULL_JOBS + [ADVISORY_JOB]
T, HD, BS, W = "d" * 40, "c" * 40, "b" * 40, "a" * 40


def steps(job: str) -> list[dict[str, Any]]:
    s: list[dict[str, Any]] = jobs()[job]["steps"]
    return s


def needs(job: str) -> list[str]:
    n = jobs()[job].get("needs", [])
    return [n] if isinstance(n, str) else list(n)


def ctx(
    mode: str = "FULL",
    event: str = "pull_request",
    attempt: str = "1",
    run_id: str = "100",
    pr: str = "7",
    rows: str | None = None,
    part: str | None = None,
    github_sha: str = W,
) -> dict[str, Any]:
    return {
        "github": {
            "event_name": event,
            "run_attempt": attempt,
            "run_id": run_id,
            "workflow": "M01 tenant isolation",
            "sha": github_sha,
            "event": {"pull_request": {"number": pr, "head": {"sha": HD}}}
            if event == "pull_request"
            else {},
        },
        "needs": {
            "resolve": {
                "result": "success",
                "outputs": {
                    "mode": mode,
                    "tested_sha": T,
                    "head_sha": HD,
                    "base_sha": BS,
                    "tested_parents": f'["{BS}","{HD}"]',
                    "paths": '["tests/m05"]',
                },
            }
        },
        "matrix": {"rows": rows, "part": part} if rows else {},
        "runner": {"temp": "/rt"},
        "steps": {"pytest": {"outcome": "success"}},
        "env": {},
    }


def matrix_entries(job: str) -> list[tuple[str | None, str | None]]:
    strat = jobs()[job].get("strategy")
    if not strat:
        return [(None, None)]
    return [(e["rows"], e["part"]) for e in strat["matrix"]["include"]]


def job_env(job: str, c: dict[str, Any]) -> dict[str, str]:
    env = jobs()[job].get("env", {}) or {}
    return {k: gh_expr.render(str(v), c) for k, v in env.items()}


def step_index(job: str, pred: Any) -> int:
    for i, s in enumerate(steps(job)):
        if pred(s):
            return i
    raise AssertionError(f"{job}: step not found")


def is_checkout(s: dict[str, Any]) -> bool:
    return str(s.get("uses", "")).startswith("actions/checkout@")


def run_of(s: dict[str, Any]) -> str:
    return str(s.get("run", ""))


# --- WF01-WF03 -------------------------------------------------------------------------------


def test_cs_wf00_baseline_fixture_pinned() -> None:
    assert hashlib.sha256(BASELINE.read_bytes()).hexdigest() == BASELINE_SHA256


def test_cs_wf01_triggers() -> None:
    on = workflow()["on"]
    prt = on["pull_request"]
    assert "paths" not in prt and "paths-ignore" not in prt
    assert sorted(prt["types"]) == sorted(
        ["opened", "reopened", "synchronize", "ready_for_review", "labeled", "unlabeled"]
    )
    assert on["push"] == {"branches": ["main", "feature/m01-tenant-context"]}


def test_cs_wf02_dispatch_inputs() -> None:
    inputs = workflow()["on"]["workflow_dispatch"]["inputs"]
    assert set(inputs) == {"pr", "head"}
    for k in ("pr", "head"):
        assert inputs[k]["required"] == "true" and inputs[k]["type"] == "string"


def test_cs_wf03_resolve_job_and_needs() -> None:
    r = jobs()["resolve"]
    assert "needs" not in r and "if" not in r
    text = " ".join(run_of(s) for s in r["steps"])
    assert "ci/ci_resolve.py" in text and "pytest" not in text
    for j in EXEC_JOBS:
        assert "resolve" in needs(j), j
    assert set(jobs()) == set(EXEC_JOBS) | {"resolve", "verify-m01-all"}


def test_cs_wf03b_resolve_outputs() -> None:
    outs = jobs()["resolve"]["outputs"]
    assert set(outs) == {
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


# --- WF04 ------------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["FULL", "SCOPED", "NONE", "STALE", ""])
def test_cs_wf04_job_gating_by_mode(mode: str) -> None:
    for j in FULL_JOBS:
        assert gh_expr.truthy(gh_expr.evaluate(jobs()[j]["if"], ctx(mode))) == (mode == "FULL"), j
    got = gh_expr.truthy(gh_expr.evaluate(jobs()[ADVISORY_JOB]["if"], ctx(mode)))
    assert got == (mode == "SCOPED")


# --- WF05 ------------------------------------------------------------------------------------


@pytest.mark.parametrize("job", EXEC_JOBS)
def test_cs_wf05_checkout_stage_install_order(job: str) -> None:
    st = steps(job)
    assert is_checkout(st[0])
    assert st[0]["with"]["ref"].replace(" ", "") == "${{needs.resolve.outputs.tested_sha}}"
    assert "ci/ci_identity.py stage" in run_of(st[1])
    assert str(st[2].get("uses", "")).startswith("actions/setup-python@")
    assert "scripts/verified-install.sh" in run_of(st[3])
    for s in st[:3]:
        assert "verify-evidence" not in run_of(s), s
    stage = st[1]
    kind = "advisory" if job == ADVISORY_JOB else "full"
    r = run_of(stage)
    assert f"--kind {kind}" in r
    assert '--expect-parents "$TESTED_PARENTS"' in r
    assert '--tested "$TESTED_SHA"' in r
    assert '--out "$RUNNER_TEMP/cs-identity/identity.json"' in r
    assert "continue-on-error" not in stage
    if job == "verify-m01-reach":
        assert '--rows "${{ matrix.rows }}"' in r and '--part "${{ matrix.part }}"' in r
    else:
        assert "--rows - --part -" in r
    assert job_env(job, ctx())["TESTED_PARENTS"] == f'["{BS}","{HD}"]'


@pytest.mark.parametrize("job", EXEC_JOBS)
def test_cs_wf05b_identity_upload(job: str) -> None:
    ups = [
        s
        for s in steps(job)
        if str(s.get("uses", "")).startswith("actions/upload-artifact@")
        and "cs-identity/identity.json" in str(s.get("with", {}).get("path", ""))
    ]
    assert len(ups) == 1, job
    up = ups[0]
    assert up["if"].replace(" ", "") in ("${{always()}}", "always()")
    assert up["with"]["path"] == "${{ runner.temp }}/cs-identity/identity.json"
    for rows, part in matrix_entries(job):
        c = ctx(rows=rows, part=part, run_id="555", attempt="2")
        name = gh_expr.render(up["with"]["name"], c)
        kind = "advisory" if job == ADVISORY_JOB else "full"
        assert name == ident().artifact_name(kind, job, rows, part, "555", "2"), name


# --- WF06-WF07, WF14 -------------------------------------------------------------------------


def test_cs_wf06_advisory_job_named_and_outside_aggregate() -> None:
    assert jobs()[ADVISORY_JOB]["name"] == "verify-m01-scoped (advisory)"
    assert ADVISORY_JOB not in needs("verify-m01-all")


def _aggregate() -> dict[str, Any]:
    a: dict[str, Any] = jobs()["verify-m01-all"]
    return a


def test_cs_wf07_aggregate_shape() -> None:
    a = _aggregate()
    assert a["if"].replace(" ", "") in ("${{always()}}", "always()")
    assert sorted(needs("verify-m01-all")) == sorted(["resolve"] + FULL_JOBS)
    st = a["steps"]
    assert st[0]["name"] == "Resolved FULL run" and not any(is_checkout(s) for s in st[:1])
    assert (
        is_checkout(st[1])
        and st[1]["with"]["ref"].replace(" ", "") == "${{needs.resolve.outputs.tested_sha}}"
    )
    assert 'test "$(git rev-parse HEAD)" = "$RESOLVE_TESTED"' in run_of(st[2])
    assert str(st[3].get("uses", "")).startswith("actions/download-artifact@")
    assert "ci/ci_identity.py check" in run_of(st[4])
    assert "concurrency" not in a and "concurrency" not in jobs()["resolve"]


def aggregate_download_pattern() -> str:
    for s in _aggregate()["steps"]:
        if str(s.get("uses", "")).startswith("actions/download-artifact@"):
            p: str = s["with"]["pattern"]
            return p
    raise AssertionError("no download step")


def test_cs_wf14_download_and_check_same_dir() -> None:
    st = _aggregate()["steps"]
    dl = next(s for s in st if str(s.get("uses", "")).startswith("actions/download-artifact@"))
    assert dl["with"]["pattern"] == "cs-full-identity-*-${{ github.run_id }}-*"
    assert dl["with"]["path"] == "${{ runner.temp }}/cs-full-ids"
    assert dl["with"]["merge-multiple"] == "false"
    assert "run-id" not in dl["with"]
    chk = next(s for s in st if "ci/ci_identity.py check" in run_of(s))
    assert '--dir "$RUNNER_TEMP/cs-full-ids"' in run_of(chk)
    for flag in ("--resolved", "--results", "--run-id", "--attempt"):
        assert flag in run_of(chk)


def _precheck(tmp: Path, result: str, mode: str, tested: str) -> int:
    step = _aggregate()["steps"][0]
    script = tmp / "s.sh"
    script.write_text(run_of(step), encoding="utf-8")
    env = {
        "PATH": "/usr/bin:/bin",
        "RESOLVE_RESULT": result,
        "RESOLVE_MODE": mode,
        "RESOLVE_TESTED": tested,
    }
    declared = step.get("env", {})
    assert set(declared) == {"RESOLVE_RESULT", "RESOLVE_MODE", "RESOLVE_TESTED"}
    return subprocess.run(["bash", "-e", str(script)], env=env, capture_output=True).returncode


def test_cs_id13_aggregate_refuses_failed_resolve(tmp_path: Path) -> None:
    assert _precheck(tmp_path, "success", "FULL", T) == 0
    for result in ("failure", "cancelled", "skipped", ""):
        assert _precheck(tmp_path, result, "FULL", T) != 0, result
    for tested in ("", "d" * 39, "D" * 40):
        assert _precheck(tmp_path, "success", "FULL", tested) != 0, tested


@pytest.mark.parametrize("mode", ["SCOPED", "NONE", "STALE", "", "full"])
def test_cs_id14_aggregate_refuses_non_full(tmp_path: Path, mode: str) -> None:
    assert _precheck(tmp_path, "success", mode, T) != 0


# --- WF09-WF11 -------------------------------------------------------------------------------


def _markers(text: str) -> dict[str, str]:
    lines = text.splitlines()
    out: dict[str, str] = {}
    for i, line in enumerate(lines):
        m = re.match(r"\s*# gate-reachability: (\w+)\s*$", line)
        if m:
            out[m.group(1)] = lines[i + 1].strip()
    return out


def test_cs_wf09_gate_commands_only_gain_tests_cs() -> None:
    old = _markers(BASELINE.read_text(encoding="utf-8"))
    new = _markers(WORKFLOW.read_text(encoding="utf-8"))
    assert set(new) == set(old) == {"lint", "type", "test"}
    assert new["lint"] == old["lint"].replace(" tests/rf ", " tests/rf tests/cs ")
    assert new["type"] == old["type"].replace(" tests/rf", " tests/rf tests/cs")
    assert new["test"] == old["test"].replace(" tests/rf ", " tests/rf tests/cs ")
    for k in ("lint", "type", "test"):
        assert new[k] != old[k]


def test_cs_wf10_rf_report_identity() -> None:
    st = steps("verify-m01")
    rep = next(s for s in st if "scripts/ci_test_report.py" in run_of(s))
    c = ctx()
    assert gh_expr.render(rep["env"]["HEAD_SHA"], c) == HD
    assert '--source-sha "$TESTED_SHA"' in run_of(rep)
    assert job_env("verify-m01", c)["TESTED_SHA"] == T


@pytest.mark.parametrize("job", EXEC_JOBS)
def test_cs_wf11_installer_source_revision_is_tested_sha(job: str) -> None:
    inst = [s for s in steps(job) if "scripts/verified-install.sh" in run_of(s)]
    assert len(inst) == 1
    assert '--source-revision "$TESTED_SHA"' in run_of(inst[0])
    env = jobs()[job]["env"]
    for k, out in (
        ("TESTED_SHA", "tested_sha"),
        ("HEAD_SHA", "head_sha"),
        ("BASE_SHA", "base_sha"),
        ("TESTED_PARENTS", "tested_parents"),
    ):
        assert env[k].replace(" ", "") == "${{needs.resolve.outputs." + out + "}}", (job, k)


def test_cs_wf11_no_workflow_sha_outside_resolve() -> None:
    for name, job in jobs().items():
        if name == "resolve":
            continue
        text = repr(job)
        assert "GITHUB_SHA" not in text and "github.sha" not in text, name
    res_text = repr(jobs()["resolve"])
    assert res_text.count("github.sha") == 1 and "--github-sha" in res_text


@pytest.mark.parametrize("job", EXEC_JOBS)
def test_cs_wf11b_dispatch_context_tested_sha_everywhere(job: str) -> None:
    c = ctx(event="workflow_dispatch", github_sha=W)
    env = job_env(job, c)
    assert env["TESTED_SHA"] == T and env["TESTED_SHA"] != W
    assert gh_expr.render(steps(job)[0]["with"]["ref"], c) == T
    if job == "verify-m01":
        rep = next(s for s in steps(job) if "scripts/ci_test_report.py" in run_of(s))
        assert gh_expr.render(rep["env"]["HEAD_SHA"], c) == HD


def test_cs_wf12_inventory_matches_workflow() -> None:
    inv = [tuple(e) for e in ident().FULL_INVENTORY]
    from_wf: list[tuple[str, str | None, str | None]] = []
    for j in FULL_JOBS:
        for rows, part in matrix_entries(j):
            from_wf.append((j, rows, part))
    assert sorted(inv, key=repr) == sorted(from_wf, key=repr)
    assert tuple(ident().ADVISORY) == (ADVISORY_JOB, None, None)


def test_cs_wf13_no_test_switches_in_workflow() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "CS_TEST_MODE" not in text and "CS_FAULT_SELECTOR" not in text


def test_cs_wf15_advisory_job_gates() -> None:
    st = steps(ADVISORY_JOB)
    old = _markers(WORKFLOW.read_text(encoding="utf-8"))
    runs = [run_of(s).strip() for s in st]
    assert old["lint"].removeprefix("- run: ") in runs
    assert old["type"].removeprefix("- run: ") in runs
    pyt = [s for s in st if "pytest" in run_of(s) and "$SCOPED_PATHS" in run_of(s)]
    assert len(pyt) == 1
    assert pyt[0]["env"]["SCOPED_PATHS"].replace(" ", "") == "${{needs.resolve.outputs.paths}}"
    assert any("scripts/ci_compare_nodes.py" in run_of(s) for s in st)
