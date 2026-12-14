"""PT rows E1-E5: serial vs parallel node-record equivalence and report transport.

Requirement trace: PT-R1, v2r1 R1.1 (strict-XPASS discriminator across xdist transport).
Provenance: real nested pytest runs of synthetic files (no PostgreSQL); the PT plugin is
loaded as tests/conftest.py loads it. A parallel run with ``HALOFLOW_TEST_WORKERS`` needs
the PT plugin's clusters, so these rows also need ``HALOFLOW_SYNTHETIC_PG_BIN``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import pt_support as s

MIXED = '''
import pytest

@pytest.fixture
def broken_setup():
    raise RuntimeError("setup boom")

@pytest.fixture
def broken_teardown():
    yield
    raise RuntimeError("teardown boom")

def test_pass():
    assert True

def test_fail():
    assert False

def test_skip():
    pytest.skip("skip")

@pytest.mark.xfail(reason="x")
def test_xfail():
    assert False

@pytest.mark.xfail(strict=True, reason="x")
def test_xpass_strict():
    assert True

@pytest.mark.xfail(strict=False, reason="x")
def test_xpass_nonstrict():
    assert True

@pytest.mark.xfail(raises=ValueError, reason="x")
def test_raises_mismatch():
    raise TypeError("wrong")

def test_setup_error(broken_setup):
    assert True

def test_teardown_error(broken_teardown):
    assert True

@pytest.mark.xfail(run=False, reason="x")
def test_xfail_norun():
    assert True
'''

SECOND = '''
def test_other_a():
    assert True

def test_other_b():
    assert 1 + 1 == 2
'''

STRICT_PASS = '''
import pytest

@pytest.mark.xfail(strict=True, raises=ValueError, reason="x")
def test_same_node():
    assert True
'''

STRICT_MISMATCH = '''
import pytest

@pytest.mark.xfail(strict=True, raises=ValueError, reason="x")
def test_same_node():
    raise TypeError("not the expected exception")
'''

CAPTURE_PLUGIN = '''
import json, os

def pytest_runtest_logreport(report):
    if os.environ.get("PYTEST_XDIST_WORKER"):
        return
    path = os.environ["PT_E3_CAPTURE"]
    sem = getattr(report, "haloflow_sem", None)
    with open(path, "a") as handle:
        handle.write(json.dumps([report.nodeid, report.when, report.outcome, sem]) + "\\n")
'''

OPTIONS_FILE = '''
import pytest
import sys

@pytest.mark.xfail(sys.platform != "nonexistent-platform", reason="conditional")
def test_conditional_xfail():
    assert False

@pytest.mark.xfail(reason="default strictness from ini")
def test_ini_strict_xpass():
    assert True

def test_runtime_marker(request):
    request.applymarker(pytest.mark.xfail(reason="runtime"))
    assert False
'''


def _need_xdist() -> None:
    assert s.xdist_available(), "pytest-xdist is not installed in this environment (PT dependency)"


def _pair(tmp_path: Path, files: dict[str, str], n: str, **kw: object) -> tuple[s.Nested, s.Nested]:
    s.pg_bin()
    serial = s.run_nested(tmp_path / "serial", files, tag="serial", **kw)  # type: ignore[arg-type]
    parallel = s.run_nested(
        tmp_path / f"n{n}", files, workers=int(n), n=n, tag=f"n{n}", **kw  # type: ignore[arg-type]
    )
    return serial, parallel


def test_e1_mixed_outcomes_serial_equals_parallel(tmp_path: Path) -> None:
    _need_xdist()
    files = {"test_mixed.py": MIXED, "test_second.py": SECOND}
    serial, parallel = _pair(tmp_path, files, "2")
    assert serial.rc == 1, serial.output[-2000:]
    rc_s, out_s = s.compare_cli(serial.nodes, serial.nodes)
    assert rc_s == 0, out_s
    assert parallel.rc == 1, parallel.output[-2000:]
    rc_p, out_p = s.compare_cli(parallel.nodes, parallel.nodes)
    assert rc_p == 0, out_p
    rc, out = s.compare_cli(serial.nodes, parallel.nodes)
    assert rc == 0, out


def test_e2_strict_xpass_differs_from_raises_mismatch_under_xdist(tmp_path: Path) -> None:
    _need_xdist()
    s_pass, p_pass = _pair(tmp_path / "pass", {"test_node.py": STRICT_PASS}, "2")
    s_mis, p_mis = _pair(tmp_path / "mismatch", {"test_node.py": STRICT_MISMATCH}, "2")
    rc, out = s.compare_cli(p_pass.nodes, p_mis.nodes)
    assert rc == 1, out
    assert "test_node.py::test_same_node" in out
    rc, out = s.compare_cli(s_pass.nodes, p_pass.nodes)
    assert rc == 0, out
    rc, out = s.compare_cli(s_mis.nodes, p_mis.nodes)
    assert rc == 0, out
    sig = p_pass.record()["phases"]["test_node.py::test_same_node"]
    assert sig[1][:3] == ["call", "failed", False], sig


def test_e3_haloflow_sem_survives_transport(tmp_path: Path) -> None:
    _need_xdist()
    files = {"test_mixed.py": MIXED, "e3_capture.py": CAPTURE_PLUGIN}
    serial_cap, parallel_cap = tmp_path / "serial.jsonl", tmp_path / "parallel.jsonl"
    s.pg_bin()
    serial = s.run_nested(
        tmp_path / "s", files, tag="s",
        plugins=("ci_pytest_session", "ci_pytest_nodes", "e3_capture"),
        env={"PT_E3_CAPTURE": str(serial_cap)},
    )
    assert serial.rc == 1, serial.output[-2000:]
    parallel = s.run_nested(
        tmp_path / "p", files, tag="p", workers=2, n="2",
        plugins=("ci_pytest_session", "ci_pytest_nodes", "e3_capture"),
        env={"PT_E3_CAPTURE": str(parallel_cap)},
    )
    assert parallel.rc == 1, parallel.output[-2000:]

    def load(path: Path) -> dict[tuple[str, str], object]:
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        return {(r[0], r[1]): r[3] for r in rows}

    got_s, got_p = load(serial_cap), load(parallel_cap)
    assert set(got_s) == set(got_p)
    for key, sem in got_p.items():
        assert isinstance(sem, dict) and sem.get("v") == 1, (key, sem)
        assert sem == got_s[key], (key, sem, got_s[key])


@pytest.mark.parametrize(
    "variant",
    ["default", "ini_strict", "runxfail"],
)
def test_e4_xfail_option_variants_equal(tmp_path: Path, variant: str) -> None:
    _need_xdist()
    ini = "xfail_strict = true" if variant == "ini_strict" else None
    extra = ["--runxfail"] if variant == "runxfail" else None
    serial, parallel = _pair(
        tmp_path, {"test_options.py": OPTIONS_FILE}, "2", ini=ini, extra_args=extra
    )
    rec_s, rec_p = serial.record(), parallel.record()
    assert rec_s["options"] == rec_p["options"]
    assert rec_s["options"]["runxfail"] is (variant == "runxfail")
    assert rec_s["options"]["xfail_strict"] is (variant == "ini_strict")
    rc, out = s.compare_cli(serial.nodes, parallel.nodes)
    assert rc == 0, out


def test_e5_two_workers_equal_four_workers(tmp_path: Path) -> None:
    _need_xdist()
    s.pg_bin()
    files = {"test_mixed.py": MIXED, "test_second.py": SECOND}
    two = s.run_nested(tmp_path / "n2", files, workers=2, n="2", tag="n2")
    four = s.run_nested(tmp_path / "n4", files, workers=4, n="4", tag="n4")
    rc, out = s.compare_cli(two.nodes, four.nodes)
    assert rc == 0, out
