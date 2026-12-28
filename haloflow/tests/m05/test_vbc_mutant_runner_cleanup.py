"""Mutation-runner cluster cleanup on every exit path (Codex review 945bef9e, P2 improvement).

`ci/vbc_gwire_mutants.run_rows` (CP-H, inherited) and `ci/vbc_gwire_cpr_mutants.run_direct`
must stop every PostgreSQL cluster a mutant run left under its basetemp BEFORE that basetemp is
deleted, on normal completion, on the expected xdist worker crash and on a timeout. These rows
use real child pytest processes (a tiny child test that leaves a `postmaster.pid` in its
basetemp, then exits, crashes its process with `os._exit(3)` or hangs) and a fake `pg_ctl`
that records each stop and whether the data directory still existed. No PostgreSQL runs.
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import stat
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

CI = Path(__file__).resolve().parents[2] / "ci"
CHILD = '''import os
import sys
import time


def test_child(tmp_path_factory, capsys):
    d = tmp_path_factory.getbasetemp() / "pg" / "data"
    d.mkdir(parents=True, exist_ok=True)
    (d / "postmaster.pid").write_text("0\\n")
    mode = os.environ["CF_CHILD_MODE"]
    if mode == "crash":
        os._exit(3)
    if mode == "fatal":           # the terminal path under a capsys row: line, then os._exit
        sys.stderr.write("fatal: CF_PROBE quiesce\\n")
        sys.stderr.flush()
        os._exit(3)
    if mode == "hang":
        time.sleep(120)
'''
PG_CTL = '''#!/bin/sh
d=""; prev=""
for a in "$@"; do
    if [ "$prev" = "-D" ]; then d="$a"; fi
    prev="$a"
done
if [ -d "$d" ]; then e=yes; else e=no; fi
echo "$* exists=$e" >> "$CF_PGCTL_LOG"
case "${CF_PGCTL_FAIL:-}" in
    rc) exit 1 ;;                 # stop refused: the postmaster.pid stays
    timeout) sleep 30 ;;          # stop hangs past the runner's bound
    stale) exit 0 ;;              # reports success but the postmaster.pid stays
esac
rm -f "$d/postmaster.pid"
'''


@pytest.fixture(scope="module")
def cpr() -> ModuleType:
    spec = importlib.util.spec_from_file_location("vbc_gwire_cpr_mutants",
                                                  CI / "vbc_gwire_cpr_mutants.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def scratch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    hf = tmp_path / "hf"
    (hf / "src").mkdir(parents=True)
    (hf / "tests").mkdir()
    (hf / "tests" / "test_child.py").write_text(CHILD)
    pg_bin = tmp_path / "pgbin"
    pg_bin.mkdir()
    (pg_bin / "pg_ctl").write_text(PG_CTL)
    (pg_bin / "pg_ctl").chmod(stat.S_IRWXU)
    log = tmp_path / "pg_ctl.log"
    log.write_text("")
    monkeypatch.setenv("CF_PGCTL_LOG", str(log))
    Path("/tmp/vbct").mkdir(exist_ok=True)
    return SimpleNamespace(hf=hf, src=hf / "src", pg_bin=str(pg_bin), log=log,
                           out=tmp_path / "out")


def _base_python() -> str:
    """The interpreter whose own site-packages hold pytest: the runner's venv chains exactly one
    site directory, so a venv that reaches pytest only through another .pth would not do."""
    site = Path(pytest.__file__).resolve().parents[1]
    candidate = site.parents[2] / "bin" / "python"
    return str(candidate) if candidate.exists() else sys.executable


def _stops(log: Path) -> list[str]:
    return [ln for ln in log.read_text().splitlines() if ln.strip()]


def _check_stopped(sc: SimpleNamespace, base: Path) -> None:
    stops = _stops(sc.log)
    assert len(stops) == 1, stops
    assert f"-D {base}/" in stops[0] and "/pg/data" in stops[0], stops
    assert stops[0].endswith("exists=yes"), stops       # stopped BEFORE the basetemp went
    assert not base.exists(), base


@pytest.mark.parametrize("mode", ["exit0", "crash", "hang"])
def test_rc01_run_rows_stops_clusters_on_every_exit(cpr: ModuleType, scratch: SimpleNamespace,
                                                    monkeypatch: pytest.MonkeyPatch,
                                                    mode: str) -> None:
    cph = cpr.cph
    monkeypatch.setenv("CF_CHILD_MODE", mode)
    monkeypatch.setattr(cph, "MUTANT_TIMEOUT_S", 15)
    scratch.out.mkdir()
    base = Path("/tmp/vbct") / ("gm" + hashlib.sha256(str(scratch.out).encode()).hexdigest()[:8])
    r: dict[str, Any] = cph.run_rows(scratch.hf, scratch.src, ("tests/test_child.py",),
                                     scratch.out, _base_python(), scratch.pg_bin)
    assert r["timed_out"] is (mode == "hang"), r
    if mode == "exit0":
        assert r["exit"] == 0, r
    else:
        assert r["exit"] != 0, r
    _check_stopped(scratch, base)


@pytest.mark.parametrize("mode", ["exit0", "crash", "hang"])
def test_rc02_run_direct_stops_clusters_on_every_exit(cpr: ModuleType, scratch: SimpleNamespace,
                                                      monkeypatch: pytest.MonkeyPatch,
                                                      mode: str) -> None:
    cph = cpr.cph
    monkeypatch.setenv("CF_CHILD_MODE", mode)
    monkeypatch.setattr(cph, "MUTANT_TIMEOUT_S", 15)
    scratch.out.mkdir()
    cph.venv_for(scratch.src, scratch.out, _base_python())
    base = Path("/tmp/vbct") / ("gd" + hashlib.sha256(str(scratch.out).encode()).hexdigest()[:8])
    m = SimpleNamespace(rows=("tests/test_child.py",))
    r: dict[str, Any] = cpr.run_direct(scratch.src, m, scratch.out, scratch.pg_bin)
    assert r["timed_out"] is (mode == "hang"), r
    assert r["exit"] == {"exit0": 0, "crash": 3, "hang": -9}[mode], r
    assert (scratch.out / "direct.log").exists()
    _check_stopped(scratch, base)


def test_rc03_no_leftover_child_process_after_timeout(cpr: ModuleType, scratch: SimpleNamespace,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """The hung child's whole process group is gone once run_direct returns."""
    cph = cpr.cph
    monkeypatch.setenv("CF_CHILD_MODE", "hang")
    monkeypatch.setattr(cph, "MUTANT_TIMEOUT_S", 15)
    scratch.out.mkdir()
    cph.venv_for(scratch.src, scratch.out, _base_python())
    r = cpr.run_direct(scratch.src, SimpleNamespace(rows=("tests/test_child.py",)), scratch.out,
                       scratch.pg_bin)
    pgid = r["pgid"]
    with pytest.raises(ProcessLookupError):
        os.killpg(pgid, 0)


@pytest.mark.parametrize("fail", ["rc", "timeout", "stale"])
def test_rc05_failed_stop_keeps_basetemp_and_reports(cpr: ModuleType, scratch: SimpleNamespace,
                                                     monkeypatch: pytest.MonkeyPatch,
                                                     fail: str) -> None:
    """Codex CPR-F1: a cluster stop that fails, times out or leaves its postmaster.pid must not
    delete the discovery paths. basetemp is kept, the run reports the failed data directory,
    and run_rows reports the same (both runners go through bounded_run)."""
    cph = cpr.cph
    monkeypatch.setenv("CF_CHILD_MODE", "crash")
    monkeypatch.setenv("CF_PGCTL_FAIL", fail)
    monkeypatch.setattr(cph, "MUTANT_TIMEOUT_S", 15)
    monkeypatch.setattr(cph, "STOP_TIMEOUT_S", 3, raising=False)
    scratch.out.mkdir()
    cph.venv_for(scratch.src, scratch.out, _base_python())
    base = Path("/tmp/vbct") / ("gd" + hashlib.sha256(str(scratch.out).encode()).hexdigest()[:8])
    try:
        r = cpr.run_direct(scratch.src, SimpleNamespace(rows=("tests/test_child.py",)),
                           scratch.out, scratch.pg_bin)
        assert r["exit"] == 3, r
        # the discovery paths survive a failed stop (the defect: they were deleted anyway)
        assert base.exists() and any(base.rglob("postmaster.pid")), base
        cleanup = r["cleanup"]
        assert cleanup["ok"] is False, cleanup
        assert cleanup["base_kept"] is True, cleanup
        assert [Path(p).name for p in cleanup["failed"]] == ["data"], cleanup
        assert "cleanup FAILED" in (scratch.out / "direct.log").read_text()
    finally:
        cph.shutil.rmtree(base, ignore_errors=True)


def test_rc06_successful_stop_reports_ok(cpr: ModuleType, scratch: SimpleNamespace,
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """The control for rc05: a stop that works reports ok and removes basetemp."""
    cph = cpr.cph
    monkeypatch.setenv("CF_CHILD_MODE", "crash")
    monkeypatch.setattr(cph, "MUTANT_TIMEOUT_S", 15)
    scratch.out.mkdir()
    cph.venv_for(scratch.src, scratch.out, _base_python())
    base = Path("/tmp/vbct") / ("gd" + hashlib.sha256(str(scratch.out).encode()).hexdigest()[:8])
    r = cpr.run_direct(scratch.src, SimpleNamespace(rows=("tests/test_child.py",)), scratch.out,
                       scratch.pg_bin)
    assert r["cleanup"] == {"ok": True, "stopped": 1, "failed": [], "base_kept": False}, r
    assert not base.exists()


def test_rc04_run_direct_keeps_a_captured_fatal_line(cpr: ModuleType, scratch: SimpleNamespace,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    """A row that uses capsys captures the terminal path's `fatal:` line; os._exit would drop it
    with the capture buffer. The direct run must still report it on stderr (the witness)."""
    cph = cpr.cph
    monkeypatch.setenv("CF_CHILD_MODE", "fatal")
    monkeypatch.setattr(cph, "MUTANT_TIMEOUT_S", 15)
    scratch.out.mkdir()
    cph.venv_for(scratch.src, scratch.out, _base_python())
    r = cpr.run_direct(scratch.src, SimpleNamespace(rows=("tests/test_child.py",)), scratch.out,
                       scratch.pg_bin)
    assert r["exit"] == 3, r
    assert "fatal: CF_PROBE quiesce" in r["stderr_tail"].splitlines(), r
