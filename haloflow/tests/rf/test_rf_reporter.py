"""RF CP0 executable tests: node record, discriminator, comparator, reporter fix.

Traced to RF CP0 (claude_rf-cp0-and-r1-correction-2026-12-06.md) as revised by RF CP0 r1
(claude_rf-cp0-r1-revision-2026-12-06.md), Codex ALIGN 06149613. Row ids are in each
test name. Provenance: "real-run" rows use unmodified pytest on synthetic files;
"injected" rows apply an explicit, labelled edit to a real-run record (rf_support.edited).
Synthetic only; no database. Run from haloflow/:  pytest tests/rf -q -rA -p no:cacheprovider
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from rf_support import (
    BASELINE_REPORTER,
    BASELINE_REPORTER_SHA256,
    HALOFLOW,
    SCRIPTS,
    Run,
    baseline_reporter,
    cli,
    comparator,
    edited,
    manifest,
    nodes_plugin,
    persist,
    phases_of,
    reporter,
    run_pytest,
    session_plugin,
)

# --------------------------------------------------------------------------- fixtures

MIXED = """
import os
import pytest

@pytest.fixture
def broken_setup():
    raise RuntimeError("setup boom")

@pytest.fixture
def broken_teardown():
    yield
    raise RuntimeError("teardown boom")

def test_pass():
    pass

def test_fail():
    assert 1 == 2

def test_setup_error(broken_setup):
    pass

def test_teardown_error_after_pass(broken_teardown):
    pass

@pytest.mark.skip(reason="mark")
def test_skip_mark():
    pass

def test_skip_body():
    pytest.skip("body")

@pytest.mark.xfail(raises=ValueError)
def test_xfail():
    raise ValueError("expected")

@pytest.mark.xfail(strict=False)
def test_xpass_nonstrict():
    pass

@pytest.mark.xfail(strict=True)
def test_xpass_strict():
    pass

@pytest.mark.parametrize("p", ["a.b", "a/b", "[bracket]"])
def test_param(p):
    pass

class TestGroup:
    def test_method(self):
        pass

    class TestInner:
        def test_inner(self):
            pass
"""

# R01 expected per-node phase signatures (when, outcome, raised, wasxfail)
EXPECTED_SIGNATURES = {
    "test_mixed.py::test_pass": [
        ["setup", "passed", False, False],
        ["call", "passed", False, False],
        ["teardown", "passed", False, False],
    ],
    "test_mixed.py::test_fail": [
        ["setup", "passed", False, False],
        ["call", "failed", True, False],
        ["teardown", "passed", False, False],
    ],
    "test_mixed.py::test_setup_error": [
        ["setup", "failed", True, False],
        ["teardown", "passed", False, False],
    ],
    "test_mixed.py::test_teardown_error_after_pass": [
        ["setup", "passed", False, False],
        ["call", "passed", False, False],
        ["teardown", "failed", True, False],
    ],
    "test_mixed.py::test_skip_mark": [
        ["setup", "skipped", True, False],
        ["teardown", "passed", False, False],
    ],
    "test_mixed.py::test_skip_body": [
        ["setup", "passed", False, False],
        ["call", "skipped", True, False],
        ["teardown", "passed", False, False],
    ],
    "test_mixed.py::test_xfail": [
        ["setup", "passed", False, False],
        ["call", "skipped", True, True],
        ["teardown", "passed", False, False],
    ],
    "test_mixed.py::test_xpass_nonstrict": [
        ["setup", "passed", False, False],
        ["call", "passed", False, True],
        ["teardown", "passed", False, False],
    ],
    "test_mixed.py::test_xpass_strict": [
        ["setup", "passed", False, False],
        ["call", "failed", False, False],
        ["teardown", "passed", False, False],
    ],
}
PARAM_AND_CLASS_IDS = [
    "test_mixed.py::test_param[a.b]",
    "test_mixed.py::test_param[a/b]",
    "test_mixed.py::test_param[[bracket]]",
    "test_mixed.py::TestGroup::test_method",
    "test_mixed.py::TestGroup::TestInner::test_inner",
]

ORIGIN = """
import os
import pytest

@pytest.mark.parametrize("p", ["a.b", "a/b", "[bracket]"])
def test_t(p, request):
    module = request.node.nodeid.split("::")[0][:-3].replace("test_", "")
    assert os.environ.get("RF_FAIL_IN", "") != f"{module}:{p}"
"""
RETAINED = "from test_origin import test_t  # re-collected (D3c retained-module pattern)\n"
RECOLLECT_IDS = sorted(
    f"{m}.py::test_t[{p}]"
    for m in ("test_origin", "test_retained")
    for p in ("a.b", "a/b", "[bracket]")
)


def _collect_only(workdir: Path, targets: list[str]) -> list[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
    env["PYTHONPATH"] = str(workdir)
    out = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "-q",
            "-p",
            "no:cacheprovider",
            *targets,
        ],
        cwd=workdir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    return [ln.strip() for ln in out.splitlines() if "::" in ln]


def _report(run: Run, workdir: Path, entries: list[str] | None = None, **kw: Any) -> dict[str, Any]:
    report, _ = reporter().build(
        junit=run.junit,
        session=run.session,
        manifest=manifest(workdir, entries or []),
        pytest_outcome="success" if run.rc == 0 else "failure",
        source_sha="s",
        head_sha="h",
        **kw,
    )
    out: dict[str, Any] = report
    return out


# =========================================================================== B1 recorder


def test_r01_exact_nodeids_and_phase_signatures(tmp_path: Path) -> None:
    """R01 real-run: exact nodeids (== --collect-only) and one valid signature per node."""
    run = run_pytest(tmp_path, {"test_mixed.py": MIXED})
    assert run.rc == 1, run.stdout[-2000:]
    rec = run.record()
    assert rec["schema"] == "haloflow.pytest-nodes/v1"
    assert rec["collected"] == _collect_only(tmp_path, ["test_mixed.py"])
    assert set(PARAM_AND_CLASS_IDS) <= set(rec["collected"])
    for node, signature in EXPECTED_SIGNATURES.items():
        assert rec["phases"][node] == signature, node
    for node in PARAM_AND_CLASS_IDS:
        assert [p[0] for p in rec["phases"][node]] == ["setup", "call", "teardown"]
    assert set(rec["phases"]) == set(rec["collected"])
    assert comparator().problems(rec) == []


def test_r02_record_write_is_atomic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """R02 injected: if the final rename fails, the target keeps its previous complete bytes."""
    plugin = nodes_plugin()
    target = tmp_path / "nodes.json"
    target.write_text('{"previous": true}')

    def refuse(src: object, dst: object) -> None:
        raise OSError("injected rename failure")

    monkeypatch.setattr(os, "replace", refuse)
    with pytest.raises(OSError, match="injected"):
        plugin.write_atomic(target, {"schema": "x"})
    assert target.read_text() == '{"previous": true}'
    assert sorted(p.name for p in tmp_path.iterdir()) == ["nodes.json"], (
        "temporary file left behind"
    )


def test_r03_xdist_worker_writes_nothing(tmp_path: Path) -> None:
    """R03 real-run: with PYTEST_XDIST_WORKER set, neither plugin writes a record."""
    run = run_pytest(
        tmp_path, {"test_a.py": "def test_ok():\n    pass\n"}, env={"PYTEST_XDIST_WORKER": "gw0"}
    )
    assert run.rc == 0, run.stdout + run.stderr
    assert not run.nodes.exists()
    assert not run.session.exists()


def test_r04_session_plugin_write_is_atomic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R04 injected: the session plugin uses the same atomic write (never a partial file)."""
    plugin = session_plugin()
    target = tmp_path / "session.json"
    target.write_text('{"previous": true}')
    monkeypatch.setenv("CI_PYTEST_SESSION_FILE", str(target))
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)

    def refuse(src: object, dst: object) -> None:
        raise OSError("injected rename failure")

    monkeypatch.setattr(os, "replace", refuse)

    class _Session:
        testscollected = 1
        testsfailed = 0

    with pytest.raises(OSError, match="injected"):
        plugin.pytest_sessionfinish(_Session(), 0)
    assert target.read_text() == '{"previous": true}'


def test_r05_collection_error_makes_record_invalid(tmp_path: Path) -> None:
    """R05 real-run: a collection error is recorded and the record is invalid."""
    run = run_pytest(
        tmp_path,
        {
            "test_ok.py": "def test_ok():\n    pass\n",
            "test_broken.py": "import nonexistent_module_rf\n",
        },
    )
    assert run.rc == 2
    rec = run.record()
    assert rec["exitstatus"] == 2
    assert rec["collection_errors"], rec
    assert comparator().problems(rec)


def test_r06a_exit_1_with_x_is_a_valid_complete_record(tmp_path: Path) -> None:
    """R06a real-run: -x with one failure exits 1; the record is complete and valid."""
    run = run_pytest(tmp_path, {"test_a.py": "def test_bad():\n    assert 0\n"}, extra=["-x"])
    assert run.rc == 1
    rec = run.record()
    assert rec["exitstatus"] == 1
    assert comparator().problems(rec) == []


def test_r06f_incomplete_exit_1_is_refused(tmp_path: Path) -> None:
    """R06f real-run (Codex 3bdfaa6b F2): -x stops after the first of two tests. Exit 1, both
    collected, only the first executed -> record invalid (a collected node with no phase
    signature), comparator CLI nonzero, and the reporter returns UNKNOWN when it is required."""
    files = {"test_a.py": "def test_first():\n    assert 0\n\ndef test_second():\n    pass\n"}
    complete = run_pytest(tmp_path / "complete", files)
    run = run_pytest(tmp_path / "x", files, extra=["-x"])
    assert run.rc == 1
    rec = run.record()
    assert rec["exitstatus"] == 1
    assert rec["collected"] == ["test_a.py::test_first", "test_a.py::test_second"]
    assert list(rec["phases"]) == ["test_a.py::test_first"]
    problems = comparator().problems(rec)
    assert any("test_a.py::test_second" in p for p in problems), problems
    rc, out = cli(complete.nodes, run.nodes)
    assert rc != 0, out
    assert "status: invalid" in out and "test_a.py::test_second" in out, out
    report = _report(run, tmp_path / "x", nodes=run.nodes, require_nodes=True)
    assert report["status"] == "UNKNOWN"
    assert "test_a.py::test_second" in (report["reason"] or "")


EXIT_PLUGIN_INTERRUPT = """
def pytest_runtest_call(item):
    if item.name == "test_interrupt":
        raise KeyboardInterrupt
"""
EXIT_PLUGIN_INTERNAL = """
def pytest_collection_modifyitems(items):
    raise RuntimeError("injected internal error")
"""


def test_r06b_keyboard_interrupt_exit_2_is_invalid(tmp_path: Path) -> None:
    """R06b real-run: KeyboardInterrupt gives exit 2; record present and invalid."""
    run = run_pytest(
        tmp_path,
        {
            "test_a.py": "def test_interrupt():\n    pass\n",
            "rf_exit_interrupt.py": EXIT_PLUGIN_INTERRUPT,
        },
        extra=["-p", "rf_exit_interrupt"],
        targets=["test_a.py"],
    )
    assert run.rc == 2
    rec = run.record()
    assert rec["exitstatus"] == 2
    assert comparator().problems(rec)


def test_r06c_internal_error_exit_3_is_refused(tmp_path: Path) -> None:
    """R06c real-run: an internal hook error gives exit 3; record invalid or absent, refused."""
    run = run_pytest(
        tmp_path,
        {"test_a.py": "def test_ok():\n    pass\n", "rf_exit_internal.py": EXIT_PLUGIN_INTERNAL},
        extra=["-p", "rf_exit_internal"],
        targets=["test_a.py"],
    )
    assert run.rc == 3
    cn = comparator()
    if run.nodes.exists():
        assert cn.problems(run.record())
    else:
        with pytest.raises(cn.RecordMissing):
            cn.load(run.nodes)


def test_r06d_usage_error_exit_4_record_absent_and_refused(tmp_path: Path) -> None:
    """R06d real-run: an unknown option exits 4 before any record; a missing record is refused."""
    good = run_pytest(tmp_path / "good", {"test_a.py": "def test_ok():\n    pass\n"})
    run = run_pytest(
        tmp_path / "bad", {"test_a.py": "def test_ok():\n    pass\n"}, extra=["--no-such-flag-rf"]
    )
    assert run.rc == 4
    assert not run.nodes.exists()
    cn = comparator()
    with pytest.raises(cn.RecordMissing):
        cn.load(run.nodes)
    proc = subprocess.run(
        [
            sys.executable,
            "-I",
            str(SCRIPTS / "ci_compare_nodes.py"),
            str(good.nodes),
            str(run.nodes),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
    assert "missing" in (proc.stdout + proc.stderr).lower()


def test_r06e_no_tests_exit_5_is_invalid(tmp_path: Path) -> None:
    """R06e real-run: an empty test file exits 5; record present and invalid."""
    run = run_pytest(tmp_path, {"test_empty.py": "# no tests\n"})
    assert run.rc == 5
    rec = run.record()
    assert rec["exitstatus"] == 5
    assert comparator().problems(rec)


def test_r07_recorder_sees_report_after_skipping_rewrite(tmp_path: Path) -> None:
    """R07 real-run: strict XPASS is observed as failed with raised=False (post-skipping view)."""
    body = "import pytest\n@pytest.mark.xfail(strict=True)\ndef test_x():\n    pass\n"
    run = run_pytest(tmp_path, {"test_a.py": body})
    assert run.rc == 1
    assert phases_of(run.record(), "::test_x")[1] == ["call", "failed", False, False]


# =========================================================================== B2 discriminator


def _pair(
    tmp_path: Path,
    body: str,
    env_a: dict[str, str],
    env_b: dict[str, str],
    *,
    ini_a: str | None = None,
    ini_b: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    a = run_pytest(tmp_path / "a", {"test_n.py": body}, env=env_a, ini=ini_a)
    b = run_pytest(tmp_path / "b", {"test_n.py": body}, env=env_b, ini=ini_b)
    return a.record(), b.record()


def _assert_different(
    a: dict[str, Any], b: dict[str, Any], tmp_path: Path, node: str = "test_n.py::test_n"
) -> None:
    """Python API AND the enforcing CLI (RF-3) on the persisted _pair records."""
    cn = comparator()
    assert cn.problems(a) == [] and cn.problems(b) == []
    result = cn.compare(a, b)
    assert result.status == "different", (result.status, result.diffs)
    assert any(node in d for d in result.diffs), result.diffs
    rc, out = cli(tmp_path / "a" / "run.nodes.json", tmp_path / "b" / "run.nodes.json")
    assert rc != 0, out
    assert "status: different" in out, out
    assert node in out, out


SWITCH = 'import os\nimport pytest\nMODE = os.environ.get("RF_MODE", "a")\n'


def test_d01_strict_xpass_vs_raises_mismatch(tmp_path: Path) -> None:
    """D01 real-run (Codex counterexample): same node, strict xfail raises=ValueError."""
    body = SWITCH + (
        "@pytest.mark.xfail(strict=True, raises=ValueError)\n"
        "def test_n():\n    if MODE == 'b':\n        raise TypeError('x')\n"
    )
    a, b = _pair(tmp_path, body, {"RF_MODE": "a"}, {"RF_MODE": "b"})
    assert phases_of(a, "::test_n")[1] == ["call", "failed", False, False]
    assert phases_of(b, "::test_n")[1] == ["call", "failed", True, False]
    _assert_different(a, b, tmp_path)


def test_d02_strict_xpass_vs_assertion_failure(tmp_path: Path) -> None:
    """D02 real-run: A = strict XPASS (marker active, body passes); B = ordinary assertion
    failure (condition False so the marker is inactive). Corrected per Codex 3bdfaa6b: the
    r0 specimen kept the marker active in B, which is an expected xfail, not a failure."""
    body = SWITCH + (
        "@pytest.mark.xfail(MODE == 'a', strict=True, reason='c')\n"
        "def test_n():\n    assert MODE == 'a'\n"
    )
    a, b = _pair(tmp_path, body, {"RF_MODE": "a"}, {"RF_MODE": "b"})
    assert phases_of(a, "::test_n")[1] == ["call", "failed", False, False]
    assert phases_of(b, "::test_n")[1] == ["call", "failed", True, False]
    _assert_different(a, b, tmp_path)


def test_d03_xpass_nonstrict_vs_strict(tmp_path: Path) -> None:
    """D03 real-run: strictness switched by a conditional-free marker argument."""
    body = SWITCH + "@pytest.mark.xfail(strict=(MODE == 'b'))\ndef test_n():\n    pass\n"
    a, b = _pair(tmp_path, body, {"RF_MODE": "a"}, {"RF_MODE": "b"})
    _assert_different(a, b, tmp_path)


def test_d04_xfail_vs_skip_in_body(tmp_path: Path) -> None:
    """D04 real-run."""
    body = SWITCH + (
        "def test_n(request):\n"
        "    if MODE == 'a':\n        request.applymarker(pytest.mark.xfail(raises=ValueError))\n"
        "        raise ValueError('x')\n"
        "    pytest.skip('body')\n"
    )
    a, b = _pair(tmp_path, body, {"RF_MODE": "a"}, {"RF_MODE": "b"})
    _assert_different(a, b, tmp_path)


def test_d05_conditional_xfail_true_vs_false(tmp_path: Path) -> None:
    """D05 real-run, equal (default) ini on both sides."""
    body = (
        SWITCH
        + "@pytest.mark.xfail(MODE == 'a', strict=True, reason='c')\ndef test_n():\n    pass\n"
    )
    a, b = _pair(tmp_path, body, {"RF_MODE": "a"}, {"RF_MODE": "b"})
    _assert_different(a, b, tmp_path)


@pytest.mark.parametrize(
    "spelling", ["xfail_strict = true", "strict_xfail = true", "strict = true"]
)
def test_d06_strict_ini_is_incomparable_with_default(tmp_path: Path, spelling: str) -> None:
    """D06 real-run: raw signatures differ AND options differ -> 'incomparable', never an
    outcome difference. Effective strict = xfail_strict if not None else strict (probe)."""
    body = "import pytest\n@pytest.mark.xfail\ndef test_n():\n    pass\n"
    a, b = _pair(tmp_path, body, {}, {}, ini_a="", ini_b=spelling)
    assert a["options"]["xfail_strict"] is False
    assert b["options"]["xfail_strict"] is True
    assert phases_of(a, "::test_n")[1] == ["call", "passed", False, True]
    assert phases_of(b, "::test_n")[1] == ["call", "failed", False, False]
    result = comparator().compare(a, b)
    assert result.status == "incomparable", (result.status, result.diffs)
    rc, out = cli(tmp_path / "a" / "run.nodes.json", tmp_path / "b" / "run.nodes.json")
    assert rc != 0, out
    assert "status: incomparable" in out and "xfail_strict" in out, out


def test_d06b_strict_true_with_explicit_xfail_strict_false(tmp_path: Path) -> None:
    """D06b real-run (Codex 3bdfaa6b F4): `strict = true` + `xfail_strict = false` records
    effective False (explicit False is not None, so no fallback), runs non-strict, and is
    comparable and equal to the plain default. Catches `getini(xfail_strict) or strict`."""
    body = "import pytest\n@pytest.mark.xfail\ndef test_n():\n    pass\n"
    a, b = _pair(tmp_path, body, {}, {}, ini_a="", ini_b="strict = true\nxfail_strict = false")
    assert a["options"]["xfail_strict"] is False
    assert b["options"]["xfail_strict"] is False
    assert phases_of(b, "::test_n")[1] == ["call", "passed", False, True]
    assert comparator().compare(a, b).status == "equal"
    rc, out = cli(tmp_path / "a" / "run.nodes.json", tmp_path / "b" / "run.nodes.json")
    assert rc == 0, out


def test_d07_runtime_marker_vs_none(tmp_path: Path) -> None:
    """D07 real-run, equal (default) ini on both sides."""
    body = SWITCH + (
        "def test_n(request):\n"
        "    if MODE == 'a':\n        request.applymarker(pytest.mark.xfail(strict=True))\n"
    )
    a, b = _pair(tmp_path, body, {"RF_MODE": "a"}, {"RF_MODE": "b"})
    _assert_different(a, b, tmp_path)


def test_d08_runxfail_is_incomparable(tmp_path: Path) -> None:
    """D08 real-run: --runxfail vs default -> 'incomparable options'."""
    body = "import pytest\n@pytest.mark.xfail\ndef test_n():\n    pass\n"
    a = run_pytest(tmp_path / "a", {"test_n.py": body}).record()
    b = run_pytest(tmp_path / "b", {"test_n.py": body}, extra=["--runxfail"]).record()
    assert a["options"]["runxfail"] is False and b["options"]["runxfail"] is True
    assert comparator().compare(a, b).status == "incomparable"
    rc, out = cli(tmp_path / "a" / "run.nodes.json", tmp_path / "b" / "run.nodes.json")
    assert rc != 0, out
    assert "status: incomparable" in out and "runxfail" in out, out


# =========================================================================== B3 phase shapes

TEARDOWN_SWITCH = (
    SWITCH
    + """
@pytest.fixture
def maybe_broken_teardown():
    yield
    if MODE == "b":
        raise RuntimeError("teardown boom")
"""
)


def test_p01_failed_call_teardown_passed_vs_failed(tmp_path: Path) -> None:
    """P01 real-run (Codex v2 counterexample)."""
    body = TEARDOWN_SWITCH + "def test_n(maybe_broken_teardown):\n    assert 0\n"
    a, b = _pair(tmp_path, body, {"RF_MODE": "a"}, {"RF_MODE": "b"})
    _assert_different(a, b, tmp_path)


def test_p02_setup_skip_teardown_passed_vs_failed(tmp_path: Path) -> None:
    """P02 real-run: skip raised in a fixture after a teardown-bearing fixture is set up."""
    body = TEARDOWN_SWITCH + (
        "@pytest.fixture\ndef skipper(maybe_broken_teardown):\n    pytest.skip('setup skip')\n"
        "def test_n(skipper):\n    pass\n"
    )
    a, b = _pair(tmp_path, body, {"RF_MODE": "a"}, {"RF_MODE": "b"})
    _assert_different(a, b, tmp_path)


def test_p03_xfail_teardown_passed_vs_failed(tmp_path: Path) -> None:
    """P03 real-run."""
    body = TEARDOWN_SWITCH + (
        "@pytest.mark.xfail(raises=ValueError)\n"
        "def test_n(maybe_broken_teardown):\n    raise ValueError('x')\n"
    )
    a, b = _pair(tmp_path, body, {"RF_MODE": "a"}, {"RF_MODE": "b"})
    _assert_different(a, b, tmp_path)


def test_p04_setup_error_with_vs_without_teardown_error(tmp_path: Path) -> None:
    """P04 real-run."""
    body = TEARDOWN_SWITCH + (
        "@pytest.fixture\ndef broken(maybe_broken_teardown):\n"
        "    raise RuntimeError('setup boom')\n"
        "def test_n(broken):\n    pass\n"
    )
    a, b = _pair(tmp_path, body, {"RF_MODE": "a"}, {"RF_MODE": "b"})
    _assert_different(a, b, tmp_path)


def _real_record(tmp_path: Path) -> dict[str, Any]:
    return run_pytest(
        tmp_path, {"test_a.py": "def test_ok():\n    pass\n\ndef test_two():\n    pass\n"}
    ).record()


def _with_phases(rec: dict[str, Any], node: str, phases: list[list[Any]]) -> dict[str, Any]:
    new = dict(rec["phases"])
    new[node] = phases
    return edited(rec, phases=new)


def test_p05_missing_teardown_is_invalid(tmp_path: Path) -> None:
    """P05 injected (record edit): teardown phase removed."""
    rec = _real_record(tmp_path)
    node = "test_a.py::test_ok"
    bad = _with_phases(rec, node, rec["phases"][node][:2])
    assert comparator().problems(bad)
    assert comparator().compare(rec, bad).status == "invalid"
    rc, out = cli(tmp_path / "run.nodes.json", persist(tmp_path, "p05_bad", bad))
    assert rc != 0, out
    assert "status: invalid" in out and node in out, out


def test_p06_missing_setup_is_invalid(tmp_path: Path) -> None:
    """P06 injected (record edit): setup phase removed."""
    rec = _real_record(tmp_path)
    node = "test_a.py::test_ok"
    assert comparator().problems(_with_phases(rec, node, rec["phases"][node][1:]))


def test_p07_duplicated_call_is_invalid(tmp_path: Path) -> None:
    """P07 injected (record edit): call phase duplicated."""
    rec = _real_record(tmp_path)
    node = "test_a.py::test_ok"
    ph = rec["phases"][node]
    assert comparator().problems(_with_phases(rec, node, [ph[0], ph[1], ph[1], ph[2]]))


def test_p08_call_after_failed_setup_is_invalid(tmp_path: Path) -> None:
    """P08 injected (record edit): a call phase after a failed setup."""
    rec = _real_record(tmp_path)
    node = "test_a.py::test_ok"
    shape = [
        ["setup", "failed", True, False],
        ["call", "passed", False, False],
        ["teardown", "passed", False, False],
    ]
    assert comparator().problems(_with_phases(rec, node, shape))


# =========================================================================== B4 sets and exits


def test_s01_identical_runs_compare_equal(tmp_path: Path) -> None:
    """S01 real-run: two runs of the same mixed file are equal; CLI exits 0."""
    a = run_pytest(tmp_path / "a", {"test_mixed.py": MIXED})
    b = run_pytest(tmp_path / "b", {"test_mixed.py": MIXED})
    assert comparator().compare(a.record(), b.record()).status == "equal"
    proc = subprocess.run(
        [sys.executable, "-I", str(SCRIPTS / "ci_compare_nodes.py"), str(a.nodes), str(b.nodes)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_s02_equal_count_different_node(tmp_path: Path) -> None:
    """S02 real-run: one test renamed; counts equal, nodes differ; both ids listed."""
    run_a = run_pytest(tmp_path / "a", {"test_a.py": "def test_one():\n    pass\n"})
    run_b = run_pytest(tmp_path / "b", {"test_a.py": "def test_uno():\n    pass\n"})
    result = comparator().compare(run_a.record(), run_b.record())
    assert result.status == "different"
    text = "\n".join(result.diffs)
    assert "test_a.py::test_one" in text and "test_a.py::test_uno" in text
    rc, out = cli(run_a.nodes, run_b.nodes)
    assert rc != 0, out
    assert "status: different" in out, out
    assert "test_a.py::test_one" in out and "test_a.py::test_uno" in out, out


def test_s03_missing_node(tmp_path: Path) -> None:
    """S03 real-run: one node deselected in run B."""
    files = {"test_a.py": "def test_one():\n    pass\n\ndef test_two():\n    pass\n"}
    run_a = run_pytest(tmp_path / "a", files)
    run_b = run_pytest(tmp_path / "b", files, extra=["--deselect", "test_a.py::test_two"])
    result = comparator().compare(run_a.record(), run_b.record())
    assert result.status == "different"
    assert any("test_a.py::test_two" in d for d in result.diffs), result.diffs
    rc, out = cli(run_a.nodes, run_b.nodes)
    assert rc != 0, out
    assert "status: different" in out and "test_a.py::test_two" in out, out


def test_s04_outcome_for_uncollected_node_is_invalid(tmp_path: Path) -> None:
    """S04 injected (record edit): phases for a nodeid not in collected."""
    rec = _real_record(tmp_path)
    bad = _with_phases(rec, "test_a.py::test_ghost", rec["phases"]["test_a.py::test_ok"])
    assert comparator().problems(bad)
    rc, out = cli(tmp_path / "run.nodes.json", persist(tmp_path, "s04_bad", bad))
    assert rc != 0, out
    assert "status: invalid" in out and "test_a.py::test_ghost" in out, out


def test_s05_altered_outcome(tmp_path: Path) -> None:
    """S05 real-run: an env-toggled failure."""
    body = SWITCH + "def test_n():\n    assert MODE == 'a'\n"
    a, b = _pair(tmp_path, body, {"RF_MODE": "a"}, {"RF_MODE": "b"})
    _assert_different(a, b, tmp_path)


def test_s06_invalid_record_makes_comparison_invalid(tmp_path: Path) -> None:
    """S06 injected (record edit): exitstatus 2."""
    rec = _real_record(tmp_path)
    bad = edited(rec, exitstatus=2)
    result = comparator().compare(rec, bad)
    assert result.status == "invalid"
    rc, out = cli(tmp_path / "run.nodes.json", persist(tmp_path, "s06_bad", bad))
    assert rc != 0, out
    assert "status: invalid" in out and "exitstatus" in out, out


def test_s07_volatile_only_differences_are_equal(tmp_path: Path) -> None:
    """S07 real-run: differing traceback/reason text and durations only -> equal."""
    body = SWITCH + (
        "import time\n"
        "def test_n():\n    time.sleep(0.01 if MODE == 'a' else 0.05)\n"
        "    assert False, 'message ' + MODE\n"
        "@pytest.mark.skip(reason='reason ' + MODE)\ndef test_s():\n    pass\n"
    )
    a, b = _pair(tmp_path, body, {"RF_MODE": "a"}, {"RF_MODE": "b"})
    assert comparator().compare(a, b).status == "equal"
    rc, out = cli(tmp_path / "a" / "run.nodes.json", tmp_path / "b" / "run.nodes.json")
    assert rc == 0, out


# =========================================================================== B5 reporter


def test_c00_baseline_reporter_copy_is_byte_pinned() -> None:
    """Control: the vendored baseline reporter is the exact main@40388e9 blob."""
    assert hashlib.sha256(BASELINE_REPORTER.read_bytes()).hexdigest() == BASELINE_REPORTER_SHA256


def _recollect(tmp_path: Path, fail_in: str, *, nodes: bool = True) -> Run:
    return run_pytest(
        tmp_path,
        {"test_origin.py": ORIGIN, "test_retained.py": RETAINED},
        env={"RF_FAIL_IN": fail_in},
        nodes=nodes,
    )


def _baseline_report(run: Run, workdir: Path) -> dict[str, Any]:
    report, _ = baseline_reporter().build(
        junit=run.junit,
        session=run.session,
        manifest=manifest(workdir, []),
        pytest_outcome="success" if run.rc == 0 else "failure",
        source_sha="s",
        head_sha="h",
    )
    out: dict[str, Any] = report
    return out


def _junit_cases(run: Run) -> list[dict[str, str]]:
    import xml.etree.ElementTree as ET

    root = ET.fromstring(run.junit.read_bytes())
    return [dict(c.attrib) for c in root.iter("testcase")]


def test_c01_baseline_folds_recollected_tests_and_misattributes(tmp_path: Path) -> None:
    """C01 characterization (passes on the baseline copy; pins the defect exactly).
    The retained a.b failure is attributed to the origin id; 6 collected -> 3 identities."""
    run = _recollect(tmp_path, "retained:a.b", nodes=False)
    assert run.rc == 1
    assert sorted(_collect_only(tmp_path, ["test_origin.py", "test_retained.py"])) == RECOLLECT_IDS
    retained = [c for c in _junit_cases(run) if c.get("classname") == "test_retained"]
    assert sorted(c["name"] for c in retained) == [
        "test_t[[bracket]]",
        "test_t[a.b]",
        "test_t[a/b]",
    ]
    assert {c.get("file") for c in retained} == {"test_origin.py"}
    report = _baseline_report(run, tmp_path)
    assert report["status"] == "UNKNOWN"
    assert sorted(report["nodes"]) == sorted(
        i for i in RECOLLECT_IDS if i.startswith("test_origin")
    )
    assert sorted(report["multiple_outcome_nodes"]) == sorted(report["nodes"])
    assert report["nodes"]["test_origin.py::test_t[a.b]"] == "unclassified_failed"


def test_c01b_baseline_reduction_with_origin_side_failure(tmp_path: Path) -> None:
    """C01b characterization: an origin-side failure shows the same 3-identity reduction."""
    run = _recollect(tmp_path, "origin:a/b", nodes=False)
    report = _baseline_report(run, tmp_path)
    assert len(report["nodes"]) == 3
    assert report["nodes"]["test_origin.py::test_t[a/b]"] == "unclassified_failed"


def test_c02_record_recovers_six_identities_and_outcomes(tmp_path: Path) -> None:
    """C02: with the node record, 6 exact identities; only the retained a.b failed."""
    run = _recollect(tmp_path, "retained:a.b")
    report = _report(run, tmp_path, nodes=run.nodes, require_nodes=True)
    assert report["node_source"] == "node-record"
    assert sorted(report["nodes"]) == RECOLLECT_IDS
    failed = {n for n, c in report["nodes"].items() if c == "unclassified_failed"}
    assert failed == {"test_retained.py::test_t[a.b]"}
    assert report["status"] == "NOT_CLEAN"
    assert report["ambiguous_nodes"] == []

    run_b = _recollect(tmp_path / "b", "origin:a/b")
    report_b = _report(run_b, tmp_path / "b", nodes=run_b.nodes, require_nodes=True)
    failed_b = {n for n, c in report_b["nodes"].items() if c == "unclassified_failed"}
    assert failed_b == {"test_origin.py::test_t[a/b]"}


def test_c02b_junit_only_uses_collecting_module(tmp_path: Path) -> None:
    """C02b: without a record, the collecting module from classname wins over file."""
    run = _recollect(tmp_path, "retained:a.b", nodes=False)
    report = _report(run, tmp_path)
    assert report["node_source"] == "junit-only"
    assert sorted(report["nodes"]) == RECOLLECT_IDS
    assert {n for n, c in report["nodes"].items() if c == "unclassified_failed"} == {
        "test_retained.py::test_t[a.b]"
    }


def test_c02c_outcome_swap_is_detected(tmp_path: Path) -> None:
    """C02c: JUnit with the two a.b outcomes swapped classifies differently from C02."""
    run = _recollect(tmp_path, "retained:a.b", nodes=False)
    text = run.junit.read_text()
    import xml.etree.ElementTree as ET

    root = ET.fromstring(text)
    cases = {(c.get("classname"), c.get("name")): c for c in root.iter("testcase")}
    origin = cases[("test_origin", "test_t[a.b]")]
    retained = cases[("test_retained", "test_t[a.b]")]
    origin_children, retained_children = list(origin), list(retained)
    for child in origin_children:
        origin.remove(child)
    for child in retained_children:
        retained.remove(child)
    for child in retained_children:
        origin.append(child)
    for child in origin_children:
        retained.append(child)
    run.junit.write_bytes(ET.tostring(root))
    report = _report(run, tmp_path)
    assert sorted(report["nodes"]) == RECOLLECT_IDS
    assert {n for n, c in report["nodes"].items() if c == "unclassified_failed"} == {
        "test_origin.py::test_t[a.b]"
    }


def test_c03_missing_record_falls_back_to_junit_only(tmp_path: Path) -> None:
    """C03: no record and not required -> junit-only source, existing behaviour."""
    run = run_pytest(tmp_path, {"test_a.py": "def test_ok():\n    pass\n"}, nodes=False)
    report = _report(run, tmp_path)
    assert report["node_source"] == "junit-only"
    assert report["status"] == "PASS"


def test_c03b_required_missing_record_is_unknown(tmp_path: Path) -> None:
    """C03b (Codex ALIGN note): an explicitly required but missing record is refused."""
    run = run_pytest(tmp_path, {"test_a.py": "def test_ok():\n    pass\n"}, nodes=False)
    report = _report(run, tmp_path, nodes=run.nodes, require_nodes=True)
    assert report["status"] == "UNKNOWN"
    assert "record" in (report["reason"] or "")


def test_c03c_required_malformed_record_is_unknown(tmp_path: Path) -> None:
    """C03c injected (record file edit, Codex 3bdfaa6b F2): a supplied, required record that
    is not valid JSON is refused (UNKNOWN), never silently replaced by the JUnit-only path.
    The JUnit and session inputs are untouched and usable (C03 shows they give PASS)."""
    run = run_pytest(tmp_path, {"test_a.py": "def test_ok():\n    pass\n"})
    run.nodes.write_text('{"schema": "haloflow.pytest-nodes/v1", "collected": [')
    report = _report(run, tmp_path, nodes=run.nodes, require_nodes=True)
    assert report["status"] == "UNKNOWN"
    assert report["node_source"] != "junit-only"
    assert "record" in (report["reason"] or "")


def test_c03d_required_semantically_invalid_record_is_unknown(tmp_path: Path) -> None:
    """C03d injected (record edit): a well-formed required record that fails problems()
    (exitstatus 2) is refused (UNKNOWN), with the problem in the reason."""
    run = run_pytest(tmp_path, {"test_a.py": "def test_ok():\n    pass\n"})
    run.nodes.write_text(json.dumps(edited(run.record(), exitstatus=2)))
    report = _report(run, tmp_path, nodes=run.nodes, require_nodes=True)
    assert report["status"] == "UNKNOWN"
    assert report["node_source"] != "junit-only"
    assert "exitstatus" in (report["reason"] or "")


def _swap_ab_failure(run: Run) -> None:
    """JUnit edit: every case cleared, then a failure placed on the ORIGIN a.b case only.
    The record (unchanged) says the RETAINED a.b failed: the outcomes of the two a.b
    identities are exchanged."""
    import xml.etree.ElementTree as ET

    root = ET.fromstring(run.junit.read_bytes())
    for case in root.iter("testcase"):
        for child in list(case):
            case.remove(child)
        if case.get("classname") == "test_origin" and case.get("name") == "test_t[a.b]":
            ET.SubElement(case, "failure", {"message": "swapped"})
    run.junit.write_bytes(ET.tostring(root))


def test_c04_record_and_junit_disagree_is_unknown(tmp_path: Path) -> None:
    """C04 (Codex 3bdfaa6b F3): swapped JUnit against the unchanged node record -> UNKNOWN,
    with the named diagnostic `node_mismatches` listing exactly both swapped identities and a
    reason naming the record/JUnit disagreement. Control: the same run unmodified is
    NOT_CLEAN with no mismatches."""
    control_run = _recollect(tmp_path / "control", "retained:a.b")
    control = _report(
        control_run, tmp_path / "control", nodes=control_run.nodes, require_nodes=True
    )
    assert control["status"] == "NOT_CLEAN"
    assert control["node_mismatches"] == []

    run = _recollect(tmp_path / "swapped", "retained:a.b")
    _swap_ab_failure(run)
    report = _report(run, tmp_path / "swapped", nodes=run.nodes, require_nodes=True)
    assert report["status"] == "UNKNOWN"
    assert report["node_mismatches"] == [
        "test_origin.py::test_t[a.b]",
        "test_retained.py::test_t[a.b]",
    ]
    reason = (report["reason"] or "").lower()
    assert "node record" in reason and "junit" in reason and "disagree" in reason


def test_c05a_failure_plus_teardown_error_is_one_error_node(tmp_path: Path) -> None:
    """C05a: legitimate two-element node stays one 'error' node, NOT_CLEAN, with a record."""
    body = (
        "import pytest\n@pytest.fixture\ndef bad_teardown():\n"
        "    yield\n    raise RuntimeError('t')\n"
        "def test_n(bad_teardown):\n    assert 0\n"
    )
    run = run_pytest(tmp_path, {"test_a.py": body})
    report = _report(run, tmp_path, nodes=run.nodes, require_nodes=True)
    assert report["nodes"] == {"test_a.py::test_n": "error"}
    assert report["status"] == "NOT_CLEAN"
    assert report["ambiguous_nodes"] == []


def test_c05b_distinct_collected_ids_colliding_is_unknown(tmp_path: Path) -> None:
    """C05b injected (JUnit edit): classname removed from both a.b cases so they collide;
    the record's collected list has two distinct ids -> UNKNOWN, with the named diagnostic
    `ambiguous_nodes` equal to exactly both colliding collected ids (Codex 3bdfaa6b F3).
    Control: the same run unmodified is PASS with no ambiguity and no mismatches."""
    control_run = _recollect(tmp_path / "control", "")
    control = _report(
        control_run, tmp_path / "control", nodes=control_run.nodes, require_nodes=True
    )
    assert control["status"] == "PASS"
    assert control["ambiguous_nodes"] == []
    assert control["node_mismatches"] == []

    run = _recollect(tmp_path / "collide", "")
    import xml.etree.ElementTree as ET

    root = ET.fromstring(run.junit.read_bytes())
    for case in root.iter("testcase"):
        if case.get("name") == "test_t[a.b]":
            case.attrib.pop("classname", None)
            case.set("file", "test_origin.py")
    run.junit.write_bytes(ET.tostring(root))
    report = _report(run, tmp_path / "collide", nodes=run.nodes, require_nodes=True)
    assert report["status"] == "UNKNOWN"
    assert report["ambiguous_nodes"] == [
        "test_origin.py::test_t[a.b]",
        "test_retained.py::test_t[a.b]",
    ]
    assert "ambiguous" in (report["reason"] or "").lower()


def test_c05c_invalid_repeated_pattern_without_record_is_unknown(tmp_path: Path) -> None:
    """C05c injected (JUnit edit): two call-level failure elements for one identity."""
    run = run_pytest(tmp_path, {"test_a.py": "def test_n():\n    assert 0\n"}, nodes=False)
    import copy
    import xml.etree.ElementTree as ET

    root = ET.fromstring(run.junit.read_bytes())
    suite = next(root.iter("testsuite"))
    case = next(suite.iter("testcase"))
    suite.append(copy.deepcopy(case))
    suite.set("tests", "2")
    suite.set("failures", "2")
    run.junit.write_bytes(ET.tostring(root))
    report = _report(run, tmp_path)
    assert report["status"] == "UNKNOWN"
    assert "test_a.py::test_n" in report["ambiguous_nodes"]


def test_c06b_manifest_drift_is_separate_from_set_equality(tmp_path: Path) -> None:
    """C06b: an uncollected manifest entry is drift (NOT_CLEAN); executed-set equality holds."""
    run = run_pytest(tmp_path, {"test_a.py": "def test_ok():\n    pass\n"})
    report = _report(run, tmp_path, ["test_a.py::test_gone"], nodes=run.nodes, require_nodes=True)
    assert report["status"] == "NOT_CLEAN"
    assert report["nodes"]["test_a.py::test_gone"] == "expected_not_collected"
    assert report["nodes"]["test_a.py::test_ok"] == "passed"
    assert report["ambiguous_nodes"] == []


def test_c07_serial_semantics_match_baseline_where_unambiguous(tmp_path: Path) -> None:
    """C07 (RF-4): mixed suite, new reporter with record vs baseline reporter: same classes
    and status for every node the baseline mapped unambiguously."""
    run = run_pytest(tmp_path, {"test_mixed.py": MIXED})
    new = _report(run, tmp_path, nodes=run.nodes, require_nodes=True)
    old = _baseline_report(run, tmp_path)
    assert old["multiple_outcome_nodes"] == [] or set(old["multiple_outcome_nodes"]) == {
        "test_mixed.py::test_teardown_error_after_pass"
    }
    for node, cls in old["nodes"].items():
        assert new["nodes"][node] == cls, node
    assert new["status"] == old["status"]


def test_rf_files_are_not_loaded_by_the_gate() -> None:
    """Control: test-only exit plugins and record-edit helpers are not referenced by CI."""
    workflow = (HALOFLOW.parent / ".github" / "workflows" / "m01.yml").read_text()
    makefile = (HALOFLOW / "Makefile").read_text()
    for name in ("rf_exit_interrupt", "rf_exit_internal", "rf_support"):
        assert name not in workflow and name not in makefile
