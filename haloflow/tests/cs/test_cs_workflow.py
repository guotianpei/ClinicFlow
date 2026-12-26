"""CS workflow wiring rows WF00-WF15 and the aggregate's pre-checkout step ID13/ID14
(CS CP0 v1r2 sections 4-5; RED v1r1 Codex R1).

Rows about value transport do not inspect flag names: they **render** the step's declared
``env`` and ``run`` text (job env + step env, GitHub expression substitution via ``gh_expr``)
from contexts carrying distinct fixture values, **execute** the rendered script with
``bash --noprofile --norc -eo pipefail`` (GitHub's default shell) where ``python3``, ``git``
and ``scripts/verified-install.sh`` are recorders, and assert the exact values that reach the
consumer: the resolved tuple, every needs result, run id, attempt, job and matrix slots.
"""

from __future__ import annotations

import hashlib
import json
import re
import stat
import subprocess
import sys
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
RUN_ID, ATTEMPT = "31337", "3"
OK_RESULTS = {j: "success" for j in ["resolve", *FULL_JOBS]}
PT_JOB, PT_INPUT = "pt-equivalence", "pt_equivalence"  # PT GREEN, advisory (Codex 19765cc5)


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
    results: dict[str, str] | None = None,
    tested: str = T,
) -> dict[str, Any]:
    res = {**OK_RESULTS, **(results or {})}
    need: dict[str, Any] = {j: {"result": res[j], "outputs": {}} for j in FULL_JOBS}
    need["resolve"] = {
        "result": res["resolve"],
        "outputs": {
            "mode": mode,
            "tested_sha": tested,
            "head_sha": HD,
            "base_sha": BS,
            "tested_parents": f'["{BS}","{HD}"]',
            "paths": '["tests/m05"]',
            "row": "7",
            "reason": "r",
            "event": event,
            "resolved_at": "2026-12-12T00:00:00Z",
        },
    }
    return {
        "github": {
            "event_name": event,
            "run_attempt": attempt,
            "run_id": run_id,
            "workflow": "M01 tenant isolation",
            "sha": github_sha,
            "repository": "o/r",
            "workspace": "/ws",
            "event": {"pull_request": {"number": pr, "head": {"sha": HD}}}
            if event == "pull_request"
            else {},
        },
        "inputs": {"pr": "7", "head": HD} if event == "workflow_dispatch" else {},
        "needs": need,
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


def is_checkout(s: dict[str, Any]) -> bool:
    return str(s.get("uses", "")).startswith("actions/checkout@")


def run_of(s: dict[str, Any]) -> str:
    return str(s.get("run", ""))


# --- executing a rendered step with recorders --------------------------------------------------

RECORDER = """#!{py}
import json, os, sys
rec = {{"tool": {tool!r}, "argv": sys.argv[1:], "env": dict(os.environ)}}
with open(os.environ["CS_REC"], "a") as fh:
    fh.write(json.dumps(rec) + "\\n")
if {tool!r} == "git" and sys.argv[1:] == ["rev-parse", "HEAD"]:
    print(os.environ.get("CS_FAKE_HEAD", ""))
sys.exit(int(os.environ.get("CS_FAKE_EXIT", "0")))
"""


def _recorder(path: Path, tool: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(RECORDER.format(py=sys.executable, tool=tool), encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def exec_step(
    tmp: Path, job: str, step: dict[str, Any], c: dict[str, Any], fake_head: str = T
) -> tuple[int, list[dict[str, Any]], dict[str, str]]:
    """Render ``step`` (job env + step env + run) from ``c`` and run it. Returns
    (exit code, recorded invocations, the rendered declared env)."""
    tmp.mkdir(parents=True, exist_ok=True)
    work = tmp / "work"
    bindir = tmp / "bin"
    for tool in ("python3", "git"):
        _recorder(bindir / tool, tool)
    _recorder(work / "scripts" / "verified-install.sh", "verified-install.sh")
    rec = tmp / "rec.jsonl"
    rec.write_text("", encoding="utf-8")
    declared = {**job_env(job, c)}
    declared.update({k: gh_expr.render(str(v), c) for k, v in (step.get("env") or {}).items()})
    runner = {
        "PATH": f"{bindir}:/usr/bin:/bin",
        "GITHUB_RUN_ID": c["github"]["run_id"],
        "GITHUB_RUN_ATTEMPT": c["github"]["run_attempt"],
        "GITHUB_SHA": c["github"]["sha"],
        "GITHUB_EVENT_NAME": c["github"]["event_name"],
        "GITHUB_EVENT_PATH": str(tmp / "event.json"),
        "GITHUB_OUTPUT": str(tmp / "github_output"),
        "GITHUB_ENV": str(tmp / "github_env"),
        "GITHUB_REPOSITORY": "o/r",
        "RUNNER_TEMP": "/rt",
        "CS_REC": str(rec),
        "CS_FAKE_HEAD": fake_head,
    }
    script = tmp / "step.sh"
    script.write_text(gh_expr.render(run_of(step), c), encoding="utf-8")
    p = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)],
        cwd=work,
        env={**runner, **declared},
        capture_output=True,
        text=True,
        timeout=60,
    )
    records = [json.loads(x) for x in rec.read_text(encoding="utf-8").splitlines() if x]
    return p.returncode, records, declared


def opts(argv: list[str]) -> dict[str, str]:
    """``--flag value`` pairs of an argv; a flag followed by another flag (or by nothing) is a
    boolean switch and maps to ""."""
    out: dict[str, str] = {}
    i = 0
    while i < len(argv):
        if argv[i].startswith("--"):
            assert argv[i] not in out, f"duplicate {argv[i]}"
            if i + 1 < len(argv) and not argv[i + 1].startswith("--"):
                out[argv[i]] = argv[i + 1]
                i += 2
            else:
                out[argv[i]] = ""
                i += 1
        else:
            i += 1
    return out


def one_python(records: list[dict[str, Any]], script: str, sub: str | None = None) -> list[str]:
    hits = [
        r["argv"]
        for r in records
        if r["tool"] == "python3"
        and len(r["argv"]) >= 2
        and r["argv"][0] == "-I"
        and r["argv"][1].endswith(script)
        and (sub is None or (len(r["argv"]) > 2 and r["argv"][2] == sub))
    ]
    assert len(hits) == 1, records
    argv: list[str] = hits[0]
    return argv


# --- WF00-WF03 --------------------------------------------------------------------------------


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
    # PT GREEN (Codex 19765cc5 R1): the one addition is the optional PT equivalence switch.
    assert set(inputs) == {"pr", "head", PT_INPUT}
    for k in ("pr", "head"):
        assert inputs[k]["required"] == "true" and inputs[k]["type"] == "string"
    pt = inputs[PT_INPUT]
    assert (pt["required"], pt["type"], pt["default"]) == ("false", "boolean", "false")


def test_cs_wf03_resolve_job_and_needs() -> None:
    r = jobs()["resolve"]
    assert "needs" not in r and "if" not in r
    text = " ".join(run_of(s) for s in r["steps"])
    assert "ci/ci_resolve.py" in text and "pytest" not in text
    for j in EXEC_JOBS:
        assert "resolve" in needs(j), j
    assert set(jobs()) == set(EXEC_JOBS) | {"resolve", "verify-m01-all", PT_JOB}
    # PT GREEN (Codex 19765cc5 R1): the advisory PT job needs resolve only, is outside the
    # aggregate, and records no CS identity.
    assert needs(PT_JOB) == ["resolve"]
    assert PT_JOB not in needs("verify-m01-all")
    pt_text = json.dumps(jobs()[PT_JOB])
    for marker in ("cs-identity", "cs-full-identity", "ci_identity.py"):
        assert marker not in pt_text, marker


PT_GUARD_EVENTS = ["workflow_dispatch", "pull_request", "push"]
PT_GUARD_INPUTS: list[bool | None] = [True, False, None]  # None: the input is absent
PT_GUARD_MODES = ["FULL", "SCOPED", "NONE", "STALE", ""]


def pt_guard(event: str, pt_input: bool | None, mode: str) -> bool:
    c = ctx(mode=mode, event=event)
    inputs: dict[str, Any] = dict(c["inputs"])
    if pt_input is not None:
        # also set on pull_request/push, so the event predicate is exercised on its own
        inputs[PT_INPUT] = pt_input
    c["inputs"] = inputs
    return gh_expr.truthy(gh_expr.evaluate(jobs()[PT_JOB]["if"], c))


@pytest.mark.parametrize("mode", PT_GUARD_MODES)
@pytest.mark.parametrize("pt_input", PT_GUARD_INPUTS)
@pytest.mark.parametrize("event", PT_GUARD_EVENTS)
def test_cs_wf03d_pt_equivalence_guard(event: str, pt_input: bool | None, mode: str) -> None:
    """45 contexts: the PT job runs only for a dispatch with the input true on a FULL resolve."""
    want = event == "workflow_dispatch" and pt_input is True and mode == "FULL"
    assert pt_guard(event, pt_input, mode) is want


def test_cs_wf03b_resolve_outputs_map_to_the_resolver_step() -> None:
    keys = sorted(
        [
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
        ]
    )
    outs = jobs()["resolve"]["outputs"]
    assert sorted(outs) == keys
    step_ids = [s.get("id") for s in jobs()["resolve"]["steps"] if "ci/ci_resolve.py" in run_of(s)]
    assert step_ids == ["resolve"]
    c = {"steps": {"resolve": {"outputs": {k: f"value-of-{k}" for k in keys}}}}
    for k in keys:
        assert gh_expr.render(outs[k], c) == f"value-of-{k}", k


@pytest.mark.parametrize("event", ["pull_request", "workflow_dispatch", "push"])
def test_cs_wf03c_resolver_invocation_values(tmp_path: Path, event: str) -> None:
    step = next(s for s in jobs()["resolve"]["steps"] if "ci/ci_resolve.py" in run_of(s))
    c = ctx(event=event, github_sha="9" * 40)
    code, records, _ = exec_step(tmp_path, "resolve", step, c)
    assert code == 0
    o = opts(one_python(records, "ci/ci_resolve.py"))
    assert o["--event-path"] == str(tmp_path / "event.json")
    assert o["--event-name"] == event
    assert o["--repo"] == "o/r"
    assert o["--github-sha"] == "9" * 40
    assert o["--output"] == str(tmp_path / "github_output")
    if event == "workflow_dispatch":
        assert (o["--inputs-pr"], o["--inputs-head"]) == ("7", HD)
    else:
        assert o.get("--inputs-pr", "") == "" and o.get("--inputs-head", "") == ""


# --- WF04 -------------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["FULL", "SCOPED", "NONE", "STALE", ""])
def test_cs_wf04_job_gating_by_mode(mode: str) -> None:
    for j in FULL_JOBS:
        assert gh_expr.truthy(gh_expr.evaluate(jobs()[j]["if"], ctx(mode))) == (mode == "FULL"), j
    got = gh_expr.truthy(gh_expr.evaluate(jobs()[ADVISORY_JOB]["if"], ctx(mode)))
    assert got == (mode == "SCOPED")


# --- WF05: order, and the values the stage step receives --------------------------------------


@pytest.mark.parametrize("job", EXEC_JOBS)
def test_cs_wf05_checkout_stage_install_order(job: str) -> None:
    st = steps(job)
    assert is_checkout(st[0])
    assert gh_expr.render(st[0]["with"]["ref"], ctx(tested="7" * 40)) == "7" * 40
    assert "ci/ci_identity.py stage" in run_of(st[1])
    assert str(st[2].get("uses", "")).startswith("actions/setup-python@")
    assert "scripts/verified-install.sh" in run_of(st[3])
    for s in st[:3]:
        assert "verify-evidence" not in run_of(s), s
        assert "verify-evidence" not in json.dumps(s.get("with", {})), s
    assert "continue-on-error" not in st[1]


@pytest.mark.parametrize("job", EXEC_JOBS)
def test_cs_wf05c_stage_receives_resolved_values(tmp_path: Path, job: str) -> None:
    kind = "advisory" if job == ADVISORY_JOB else "full"
    for i, (rows, part) in enumerate(matrix_entries(job)):
        c = ctx(rows=rows, part=part, run_id=RUN_ID, attempt=ATTEMPT, tested="7" * 40)
        code, records, _ = exec_step(tmp_path / str(i), job, steps(job)[1], c)
        assert code == 0
        argv = one_python(records, "ci/ci_identity.py", "stage")
        o = opts(argv)
        assert o == {
            "--kind": kind,
            "--tested": "7" * 40,
            "--head": HD,
            "--base": BS,
            "--expect-parents": f'["{BS}","{HD}"]',
            "--job": job,
            "--rows": rows or "-",
            "--part": part or "-",
            "--run-id": RUN_ID,
            "--attempt": ATTEMPT,
            "--out": "/rt/cs-identity/identity.json",
        }, o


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
    kind = "advisory" if job == ADVISORY_JOB else "full"
    for rows, part in matrix_entries(job):
        c = ctx(rows=rows, part=part, run_id="555", attempt="2")
        name = gh_expr.render(up["with"]["name"], c)
        assert name == ident().artifact_name(kind, job, rows, part, "555", "2"), name


# --- WF06-WF07, WF14 and the aggregate's execution ---------------------------------------------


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
    assert st[0]["name"] == "Resolved FULL run" and not is_checkout(st[0])
    assert is_checkout(st[1])
    assert gh_expr.render(st[1]["with"]["ref"], ctx(tested="7" * 40)) == "7" * 40
    assert str(st[3].get("uses", "")).startswith("actions/download-artifact@")
    assert "ci/ci_identity.py check" in run_of(st[4])
    assert "concurrency" not in a and "concurrency" not in jobs()["resolve"]


def _precheck(tmp: Path, c: dict[str, Any]) -> tuple[int, dict[str, str]]:
    step = _aggregate()["steps"][0]
    assert step.get("name") == "Resolved FULL run", step.get("name")
    code, _, declared = exec_step(tmp, "verify-m01-all", step, c)
    return code, declared


def test_cs_id13_precheck_env_is_bound_to_resolve(tmp_path: Path) -> None:
    c = ctx(mode="SCOPED", results={"resolve": "cancelled"}, tested="7" * 40)
    _, declared = _precheck(tmp_path, c)
    assert declared == {
        "RESOLVE_RESULT": "cancelled",
        "RESOLVE_MODE": "SCOPED",
        "RESOLVE_TESTED": "7" * 40,
    }


def test_cs_id13b_precheck_positive_full(tmp_path: Path) -> None:
    assert _precheck(tmp_path, ctx())[0] == 0


@pytest.mark.parametrize("result", ["failure", "cancelled", "skipped"])
def test_cs_id13c_precheck_refuses_failed_resolve(tmp_path: Path, result: str) -> None:
    assert _precheck(tmp_path, ctx(results={"resolve": result}))[0] != 0


@pytest.mark.parametrize("tested", ["", "d" * 39, "D" * 40])
def test_cs_id13d_precheck_refuses_bad_tested(tmp_path: Path, tested: str) -> None:
    assert _precheck(tmp_path, ctx(tested=tested))[0] != 0


@pytest.mark.parametrize("mode", ["SCOPED", "NONE", "STALE", "", "full"])
def test_cs_id14_precheck_refuses_non_full(tmp_path: Path, mode: str) -> None:
    assert _precheck(tmp_path, ctx(mode=mode))[0] != 0


def test_cs_wf07b_head_assertion_bound_to_resolve(tmp_path: Path) -> None:
    step = _aggregate()["steps"][2]
    c = ctx(tested="7" * 40)
    code, records, _ = exec_step(tmp_path / "a", "verify-m01-all", step, c, fake_head="7" * 40)
    assert code == 0
    assert any(r["tool"] == "git" and r["argv"] == ["rev-parse", "HEAD"] for r in records)
    code, _, _ = exec_step(tmp_path / "b", "verify-m01-all", step, c, fake_head=T)
    assert code != 0


def aggregate_download_pattern() -> str:
    for s in _aggregate()["steps"]:
        if str(s.get("uses", "")).startswith("actions/download-artifact@"):
            p: str = s["with"]["pattern"]
            return p
    raise AssertionError("no download step")


def test_cs_wf14_download_step() -> None:
    st = _aggregate()["steps"]
    dl = next(s for s in st if str(s.get("uses", "")).startswith("actions/download-artifact@"))
    assert gh_expr.render(dl["with"]["pattern"], ctx(run_id="777")) == "cs-full-identity-*-777-*"
    assert gh_expr.render(dl["with"]["path"], ctx()) == "/rt/cs-full-ids"
    assert dl["with"]["merge-multiple"] == "false"
    assert "run-id" not in dl["with"]


@pytest.mark.parametrize(
    "results",
    [
        {},
        {"verify-m01": "failure"},
        {"verify-m01-reach": "skipped"},
        {"verify-m01-b2-mutation": "cancelled"},
        {"resolve": "failure"},
    ],
)
def test_cs_wf14b_checker_receives_actual_needs(tmp_path: Path, results: dict[str, str]) -> None:
    step = next(s for s in _aggregate()["steps"] if "ci/ci_identity.py check" in run_of(s))
    c = ctx(run_id=RUN_ID, attempt=ATTEMPT, results=results, tested="7" * 40)
    code, records, _ = exec_step(tmp_path, "verify-m01-all", step, c)
    assert code == 0  # the recorder stands in for the checker; its verdict is not tested here
    o = opts(one_python(records, "ci/ci_identity.py", "check"))
    assert set(o) == {"--dir", "--needs", "--run-id", "--attempt"}, o
    assert o["--dir"] == "/rt/cs-full-ids"
    assert (o["--run-id"], o["--attempt"]) == (RUN_ID, ATTEMPT)
    got = json.loads(o["--needs"])
    assert got == c["needs"]  # every result and the complete resolve outputs, as delivered


# --- WF09-WF11 --------------------------------------------------------------------------------


def _markers(text: str) -> dict[str, str]:
    lines = text.splitlines()
    out: dict[str, str] = {}
    for i, line in enumerate(lines):
        m = re.match(r"\s*# gate-reachability: (\w+)\s*$", line)
        if m:
            out[m.group(1)] = lines[i + 1].strip()
    return out


def _add(line: str, *edits: tuple[str, str]) -> str:
    for anchor, replacement in edits:
        assert line.count(anchor) == 1, (anchor, line)
        line = line.replace(anchor, replacement)
    return line


PT_SCRIPTS = " scripts/pt_clean.py scripts/pt_accept.py"


D7_WORKERS = "4"  # PT D7 (design v2, Codex ALIGN 0025e684; N=4 from the 1bb3c88 timings)
D7_PARALLEL = f" -n {D7_WORKERS} --dist loadfile --max-worker-restart=0"


def test_cs_wf09_gate_commands_only_gain_tests_cs() -> None:
    """CS added tests/cs; PT GREEN (Codex 19765cc5 R1) adds exactly tests/pt, tests/pt_clusters.py
    and the two PT scripts. PT D7 (CP0 D7) adds exactly the parallel options after tests/pt on
    the test line. Every baseline token stays, in order."""
    old = _markers(BASELINE.read_text(encoding="utf-8"))
    new = _markers(WORKFLOW.read_text(encoding="utf-8"))
    assert set(new) == set(old) == {"lint", "type", "test"}
    assert new["lint"] == _add(
        old["lint"],
        (" tests/rf ", " tests/rf tests/cs tests/pt tests/pt_clusters.py "),
        (" scripts/ci_compare_nodes.py ", f" scripts/ci_compare_nodes.py{PT_SCRIPTS} "),
    )
    assert new["type"] == _add(
        old["type"],
        (
            " scripts/ci_compare_nodes.py tests/rf",
            f" scripts/ci_compare_nodes.py{PT_SCRIPTS}"
            " tests/pt_clusters.py tests/rf tests/cs tests/pt",
        ),
    )
    assert new["test"] == _add(
        old["test"],
        (" tests/rf ", " tests/rf tests/cs tests/pt "),
        (" tests/pt -q ", f" tests/pt{D7_PARALLEL} -q "),
    )
    for k in ("lint", "type", "test"):
        assert new[k] != old[k]


@pytest.mark.parametrize("event", ["pull_request", "workflow_dispatch"])
def test_cs_wf10_rf_report_receives_tested_and_head(tmp_path: Path, event: str) -> None:
    rep = next(
        s
        for s in steps("verify-m01")
        if run_of(s).lstrip().startswith("python3 -I scripts/ci_test_report.py")
    )
    c = ctx(event=event, github_sha=W, tested="7" * 40)
    code, records, _ = exec_step(tmp_path, "verify-m01", rep, c)
    assert code == 0
    o = opts(one_python(records, "scripts/ci_test_report.py"))
    assert o["--source-sha"] == "7" * 40
    assert o["--head-sha"] == HD


@pytest.mark.parametrize("job", EXEC_JOBS)
@pytest.mark.parametrize("event", ["pull_request", "workflow_dispatch"])
def test_cs_wf11_installer_receives_tested_sha(tmp_path: Path, job: str, event: str) -> None:
    inst = [s for s in steps(job) if "scripts/verified-install.sh" in run_of(s)]
    assert len(inst) == 1
    c = ctx(event=event, github_sha=W, tested="7" * 40)
    code, records, _ = exec_step(tmp_path, job, inst[0], c)
    assert code == 0
    hits = [r["argv"] for r in records if r["tool"] == "verified-install.sh"]
    assert len(hits) == 1
    assert opts(hits[0])["--source-revision"] == "7" * 40


def test_cs_wf11_no_workflow_sha_outside_resolve() -> None:
    for name, job in jobs().items():
        if name == "resolve":
            continue
        text = repr(job)
        assert "GITHUB_SHA" not in text and "github.sha" not in text, name
    res_text = repr(jobs()["resolve"])
    assert res_text.count("github.sha") == 1 and "--github-sha" in res_text


@pytest.mark.parametrize("job", EXEC_JOBS)
def test_cs_wf11b_dispatch_context_checkout_is_tested_sha(job: str) -> None:
    c = ctx(event="workflow_dispatch", github_sha=W, tested="7" * 40)
    assert gh_expr.render(steps(job)[0]["with"]["ref"], c) == "7" * 40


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


def test_cs_wf15_advisory_job_gates(tmp_path: Path) -> None:
    st = steps(ADVISORY_JOB)
    gate = _markers(WORKFLOW.read_text(encoding="utf-8"))
    runs = [run_of(s).strip() for s in st]
    assert gate["lint"].removeprefix("- run: ") in runs
    assert gate["type"].removeprefix("- run: ") in runs
    pyt = [s for s in st if "pytest" in run_of(s) and "SCOPED_PATHS" in run_of(s)]
    assert len(pyt) == 1
    c = ctx(mode="SCOPED")
    c["needs"]["resolve"]["outputs"]["paths"] = '["tests/m02","tests/m05"]'
    _, _, declared = exec_step(tmp_path, ADVISORY_JOB, pyt[0], c)
    assert declared["SCOPED_PATHS"] == '["tests/m02","tests/m05"]'
    assert any("scripts/ci_compare_nodes.py" in run_of(s) for s in st)


# --- WF16-WF17: PT D7 gate opt-in (CP0 D7, v2r1 R3.3; design v2, Codex ALIGN 0025e684) ---------
#
# The worker count reaches pytest (gate) and gate-reachability.sh C12 (reach) only through
# HALOFLOW_TEST_WORKERS. It must be "4" exactly on the verify-m01 gate step and on the two
# --rows test-ci reach entries, and ABSENT (not empty) everywhere else: the serial Make and
# mutation paths, and the other six reach entries (C12 refuses an empty value there).

WORKERS_VAR = "HALOFLOW_TEST_WORKERS"
REACH = "verify-m01-reach"
REACH_MATRIX = [
    {"rows": "lint-type", "part": "full"},
    {"rows": "test-ci", "part": "a", "workers": D7_WORKERS},
    {"rows": "test-ci", "part": "b", "workers": D7_WORKERS},
    # amendment P2 (2026-12-26): four single-run Make parts replace test-make a/b
    {"rows": "test-make", "part": "a1"},
    {"rows": "test-make", "part": "a2"},
    {"rows": "test-make", "part": "b1"},
    {"rows": "test-make", "part": "b2"},
    {"rows": "test-unit", "part": "full"},
]


def gate_test_index(st: list[dict[str, Any]]) -> int:
    """Index in ``st`` (verify-m01's steps) of the step whose run is the line under the
    `# gate-reachability: test` marker."""
    line = _markers(WORKFLOW.read_text(encoding="utf-8"))["test"].removeprefix("- run: ")
    hits = [i for i, s in enumerate(st) if run_of(s).strip() == line]
    assert len(hits) == 1, hits
    return hits[0]


def reach_harness_steps() -> list[dict[str, Any]]:
    return [s for s in steps(REACH) if "scripts/gate-reachability.sh" in run_of(s)]


def effective_env(job: str, step: dict[str, Any], c: dict[str, Any]) -> dict[str, str]:
    """Workflow env, then job env, then step env (later wins), each value rendered from ``c``."""
    env: dict[str, str] = {}
    for layer in (workflow().get("env"), jobs()[job].get("env"), step.get("env")):
        env.update({k: gh_expr.render(str(v), c) for k, v in (layer or {}).items()})
    return env


def reach_ctx(entry: dict[str, str]) -> dict[str, Any]:
    """The FULL context of one actual matrix entry: every field of the entry, not only rows/part."""
    c = ctx(rows=entry["rows"], part=entry["part"])
    c["matrix"] = dict(entry)
    return c


def test_cs_wf16_gate_step_workers_agree_with_the_line() -> None:
    """The gate step's own env carries HALOFLOW_TEST_WORKERS equal to the line's `-n`; neither the
    workflow nor any job defines it, and no other verify-m01 step does."""
    st = steps("verify-m01")
    gi = gate_test_index(st)
    step = st[gi]
    line = run_of(step).strip()
    m = re.search(r" -n (\S+) ", f"{line} ")
    assert m, line
    env = step.get("env") or {}
    assert env.get(WORKERS_VAR) == m.group(1) == D7_WORKERS, (env, line)
    assert f"{D7_PARALLEL} " in f"{line} ", line
    assert WORKERS_VAR not in (workflow().get("env") or {})
    for name, job in jobs().items():
        assert WORKERS_VAR not in (job.get("env") or {}), name
    for i, s in enumerate(st):
        if i != gi:
            assert WORKERS_VAR not in (s.get("env") or {}), s
    assert effective_env("verify-m01", step, ctx())[WORKERS_VAR] == D7_WORKERS


def test_cs_wf17_reach_matrix_and_harness_step_selection() -> None:
    """Exact eight-entry matrix (amendment P2), `workers` only on test-ci a/b; two harness steps
    with identical run text and complementary matrix.rows guards; for every actual entry exactly
    one step runs, and its effective env has HALOFLOW_TEST_WORKERS == "4" for test-ci and no such
    key otherwise."""
    include = jobs()[REACH]["strategy"]["matrix"]["include"]
    assert include == REACH_MATRIX
    assert WORKERS_VAR not in (workflow().get("env") or {})
    assert WORKERS_VAR not in (jobs()[REACH].get("env") or {})
    harness = reach_harness_steps()
    assert len(harness) == 2, harness
    assert run_of(harness[0]) == run_of(harness[1])
    guards = sorted(str(s.get("if", "")).replace(" ", "") for s in harness)
    assert guards == sorted(["${{matrix.rows=='test-ci'}}", "${{matrix.rows!='test-ci'}}"]), guards
    for s in steps(REACH):
        if s not in harness:
            assert WORKERS_VAR not in (s.get("env") or {}), s
    for entry in include:
        c = reach_ctx(entry)
        chosen = [s for s in harness if gh_expr.truthy(gh_expr.evaluate(str(s["if"]), c))]
        assert len(chosen) == 1, (entry, [s.get("if") for s in chosen])
        env = effective_env(REACH, chosen[0], c)
        if entry["rows"] == "test-ci":
            assert env.get(WORKERS_VAR) == D7_WORKERS, (entry, env)
        else:
            assert WORKERS_VAR not in env, (entry, env)
