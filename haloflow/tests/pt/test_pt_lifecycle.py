"""PT rows L1-L7: invocation-owned cluster lifecycle and orphan recovery (D1, D5).

Requirement trace: PT-R2; plan v2 3.2; PT CP0 D1, D5. Provenance: real nested runs on new
disposable clusters; L2-L4 and L6c add injection. Every row creates its invocations under
its own short root; the ``pt_root`` finalizer stops any postmaster still running under it and
FAILS the row if it had to (final cleanup guarantee), except where a row deliberately leaves
an orphan and stops it itself first.
"""

from __future__ import annotations

import json
import os
import signal
import time
from collections.abc import Iterator
from pathlib import Path

import pt_support as s
import pytest

PAUSE = '''
import json, os, time
import psycopg

def test_pause():
    gate = os.environ["PT_GATE"]
    worker = os.environ.get("PYTEST_XDIST_WORKER", "serial")
    with psycopg.connect(os.environ["HALOFLOW_TEST_DATABASE_URL"]) as conn:
        sysid = str(conn.execute("SELECT system_identifier FROM pg_control_system()").fetchone()[0])
    admin = os.environ["HALOFLOW_TEST_DATABASE_URL"].rsplit("/", 1)[0] + "/postgres"
    with psycopg.connect(admin) as conn:
        token = conn.execute("SELECT token FROM pt_owner").fetchone()[0]
    # published atomically (temp + os.replace): the rows read started.* as soon as two exist,
    # and a plain open()+dump can be observed empty (main CI 53229668630, JSONDecodeError)
    tmp = os.path.join(gate, f".started.{worker}.tmp")
    with open(tmp, "w") as handle:
        json.dump({"worker": worker, "sysid": sysid, "token": token}, handle)
    os.replace(tmp, os.path.join(gate, f"started.{worker}"))
    deadline = time.monotonic() + 120
    while not os.path.exists(os.path.join(gate, "release")):
        assert time.monotonic() < deadline, "gate never released"
        time.sleep(0.05)
'''
PLAIN = '''
def test_plain():
    assert True
'''


def _need() -> None:
    assert s.xdist_available(), "pytest-xdist is not installed in this environment (PT dependency)"
    s.pg_bin()


@pytest.fixture
def pt_root() -> Iterator[Path]:
    root = s.short_root("ptr-")
    yield root
    # RED r2 (F5): first stop and join any child still running (a row that failed at a
    # barrier wait keeps its spawned run registered), so no live controller can start a
    # cluster after the scan; then stop and recheck every postmaster under the root.
    reaped = s.reap_owned()
    leftover = s.stop_all_under(root)
    assert reaped == [] and leftover == [], (
        f"children still running: {reaped}; postmasters left running under {root}: {leftover}"
    )


def _invocations(root: Path) -> list[Path]:
    return sorted(root.glob("haloflow-pt-*"))


def _no_postmaster(root: Path) -> bool:
    return not any(s.postmaster_running(p.parent) for p in root.rglob("postmaster.pid"))


def _paused(tmp_path: Path, pt_root: Path, tag: str = "run", **env: str) -> tuple[s.Nested, Path]:
    gate = tmp_path / f"gate-{tag}"
    gate.mkdir(parents=True)
    run = s.run_nested(
        tmp_path / tag, {"test_pause_a.py": PAUSE, "test_pause_b.py": PAUSE},
        workers=2, n="2", tag=tag, spawn=True,
        env={"PT_GATE": str(gate), "HALOFLOW_TEST_PT_ROOT": str(pt_root), **env},
    )
    s.wait_for(lambda: len(list(gate.glob("started.*"))) == 2, f"{tag}: both workers started")
    return run, gate


def test_l1_manifest_published_after_all_ready_shared_token(tmp_path: Path, pt_root: Path) -> None:
    _need()
    barrier = tmp_path / "barrier"
    barrier.mkdir()
    gate = tmp_path / "gate"
    gate.mkdir()
    run = s.run_nested(
        tmp_path / "run", {"test_pause_a.py": PAUSE, "test_pause_b.py": PAUSE},
        workers=2, n="2", spawn=True,
        plugins=("ci_pytest_session", "ci_pytest_nodes", "pt_inject"),
        env={"PT_INJECT": json.dumps({"initdb_barrier": str(barrier)}),
             "PT_GATE": str(gate), "HALOFLOW_TEST_PT_ROOT": str(pt_root)},
    )
    s.wait_for(lambda: (barrier / "waiting").exists(), "second initdb at the barrier")
    inv = _invocations(pt_root)
    assert len(inv) == 1
    assert not (inv[0] / "manifest.json").exists(), "manifest published before all clusters ready"
    assert s.lock_is_held(inv[0] / "controller.lock")
    (barrier / "release").write_text("go")
    s.wait_for(lambda: len(list(gate.glob("started.*"))) == 2, "both workers started")
    token = json.loads((inv[0] / "invocation.json").read_text())["token"]
    seen = [json.loads(p.read_text()) for p in gate.glob("started.*")]
    assert {o["token"] for o in seen} == {token}
    assert len({o["sysid"] for o in seen}) == 2
    assert (inv[0] / "manifest.json").exists()
    (gate / "release").write_text("go")
    s.finish_spawned(run)
    assert run.rc == 0, run.output[-3000:]


def test_l2_partial_startup_torn_down(tmp_path: Path, pt_root: Path) -> None:
    _need()
    run = s.run_nested(
        tmp_path, {"test_plain.py": PLAIN}, workers=2, n="2",
        plugins=("ci_pytest_session", "ci_pytest_nodes", "pt_inject"),
        env={"PT_INJECT": json.dumps({"initdb_fail": 1}), "HALOFLOW_TEST_PT_ROOT": str(pt_root)},
    )
    assert run.rc != 0
    assert "initdb of cluster 1 forced to fail" in run.output, run.output[-3000:]
    assert not run.nodes.exists() or run.record()["phases"] == {}
    assert not list(pt_root.rglob("manifest.json"))
    assert _no_postmaster(pt_root)
    assert _invocations(pt_root) == []


@pytest.mark.parametrize(("collisions", "ok"), [(1, True), (3, False)], ids=["one", "exhausted"])
def test_l3_start_time_port_collision(
    tmp_path: Path, pt_root: Path, collisions: int, ok: bool
) -> None:
    _need()
    run = s.run_nested(
        tmp_path, {"test_plain.py": PLAIN}, workers=2, n="2",
        plugins=("ci_pytest_session", "ci_pytest_nodes", "pt_inject"),
        env={"PT_INJECT": json.dumps({"port_collisions": collisions}),
             "HALOFLOW_TEST_PT_ROOT": str(pt_root)},
    )
    if ok:
        assert run.rc == 0, run.output[-3000:]
        attempts = run.pt_evidence()["start_attempts"]
        assert attempts["0"] == 2 and attempts["1"] == 1, attempts
        ports = [w["port"] for w in run.pt_evidence()["manifest"]["workers"]]
        assert all(20000 <= int(p) <= 29999 for p in ports), ports
    else:
        assert run.rc != 0
        assert "PT:" in run.output and "3 attempts" in run.output, run.output[-3000:]
    assert _no_postmaster(pt_root)
    assert _invocations(pt_root) == []


@pytest.mark.parametrize("kind", ["dup_port", "dup_sysid", "wrong_token", "pg16"])
def test_l4_central_validation_aborts_before_workers(
    tmp_path: Path, pt_root: Path, kind: str
) -> None:
    _need()
    marker = tmp_path / "ran"
    probe = f'''
def test_marker():
    open({str(marker)!r}, "w").write("ran")
'''
    run = s.run_nested(
        tmp_path / "run", {"test_marker.py": probe}, workers=2, n="2",
        plugins=("ci_pytest_session", "ci_pytest_nodes", "pt_inject"),
        env={"PT_INJECT": json.dumps({"manifest_edit": kind}),
             "HALOFLOW_TEST_PT_ROOT": str(pt_root)},
    )
    assert run.rc != 0
    assert "PT:" in run.output, run.output[-3000:]
    assert not marker.exists()
    assert _no_postmaster(pt_root)
    assert _invocations(pt_root) == []


@pytest.mark.parametrize("how", ["normal", "SIGTERM", "SIGINT"])
def test_l5_controller_cleanup(tmp_path: Path, pt_root: Path, how: str) -> None:
    _need()
    run, gate = _paused(tmp_path, pt_root)
    inv = _invocations(pt_root)[0]
    data_dirs = [Path(d) for d in json.loads((inv / "invocation.json").read_text())["data_dirs"]]
    assert all(s.postmaster_running(d) for d in data_dirs)
    if how == "normal":
        (gate / "release").write_text("go")
    else:
        pid = int(json.loads((inv / "invocation.json").read_text())["controller_pid"])
        os.kill(pid, getattr(signal, how))
        (gate / "release").write_text("go")
    s.finish_spawned(run)
    if how == "normal":
        assert run.rc == 0, run.output[-3000:]
    assert not inv.exists()
    assert not any(s.postmaster_running(d) for d in data_dirs)


def _orphan(tmp_path: Path, pt_root: Path, tag: str = "run") -> tuple[Path, list[Path]]:
    """Start a paused run, SIGKILL its controller, return (invocation dir, data dirs)."""

    before = set(_invocations(pt_root))
    run, gate = _paused(tmp_path, pt_root, tag=tag)
    new = sorted(set(_invocations(pt_root)) - before)
    assert len(new) == 1, new
    target = new[0]
    meta = json.loads((target / "invocation.json").read_text())
    os.kill(int(meta["controller_pid"]), signal.SIGKILL)
    (gate / "release").write_text("go")
    s.finish_spawned(run)
    s.wait_for(lambda: not s.lock_is_held(target / "controller.lock"), "lock released by kernel")
    return target, [Path(d) for d in meta["data_dirs"]]


def test_l6a_dead_controller_running_postmaster_refused(tmp_path: Path, pt_root: Path) -> None:
    _need()
    inv, data_dirs = _orphan(tmp_path, pt_root)
    time.sleep(1)
    assert all(s.postmaster_running(d) for d in data_dirs), "premise: postmasters survive"
    rc, result = s.pt_clean(pt_root, "--older-than", "0s")
    assert rc == 0
    entry = next(e for e in result if Path(e["path"]) == inv)
    assert (entry["class"], entry["action"]) == ("orphan-running", "refused"), entry
    assert inv.exists() and (inv / "invocation.json").exists()
    assert all(d.exists() and s.postmaster_running(d) for d in data_dirs)
    s.stop_all_under(inv)  # the row's own orphan; the fixture then sees none


def test_l6b_stop_orphans_with_ownership_check(tmp_path: Path, pt_root: Path) -> None:
    _need()
    inv, data_dirs = _orphan(tmp_path, pt_root)
    rc, result = s.pt_clean(pt_root, "--older-than", "0s", "--stop-orphans")
    assert rc == 0
    actions = [e["action"] for e in result if Path(e["path"]) == inv]
    assert actions == ["stopped", "removed"], result
    assert not inv.exists()
    assert not any(s.postmaster_running(d) for d in data_dirs)


def test_l6c_token_mismatch_orphan_refused_and_left_running(tmp_path: Path, pt_root: Path) -> None:
    _need()
    inv, data_dirs = _orphan(tmp_path, pt_root)
    meta = json.loads((inv / "invocation.json").read_text())
    meta["token"] = "f" * 32  # INJECTED: on-disk token no longer matches pt_owner
    (inv / "invocation.json").write_text(json.dumps(meta))
    rc, result = s.pt_clean(pt_root, "--older-than", "0s", "--stop-orphans")
    assert rc == 0
    entry = next(e for e in result if Path(e["path"]) == inv)
    assert entry["action"] == "refused", entry
    assert all(s.postmaster_running(d) for d in data_dirs)
    s.stop_all_under(inv)


def test_l6d_stale_stopped_removed_younger_kept(tmp_path: Path, pt_root: Path) -> None:
    _need()
    old, old_dirs = _orphan(tmp_path, pt_root, tag="old")
    s.stop_all_under(old)
    young, young_dirs = _orphan(tmp_path, pt_root, tag="young")
    s.stop_all_under(young)
    meta = json.loads((old / "invocation.json").read_text())
    meta["created_at"] = time.time() - 7200  # INJECTED: two hours old
    (old / "invocation.json").write_text(json.dumps(meta))
    rc, result = s.pt_clean(pt_root, "--older-than", "1h")
    assert rc == 0
    by_path = {Path(e["path"]): e for e in result}
    assert by_path[old]["class"] == "stale-stopped" and by_path[old]["action"] == "removed"
    assert by_path[young]["action"] == "kept"
    assert not old.exists() and young.exists()


def test_l6e_live_unknown_and_unprefixed_untouched(tmp_path: Path, pt_root: Path) -> None:
    _need()
    other = pt_root / "other-dir"
    other.mkdir()
    bogus = pt_root / "haloflow-pt-bogus"
    bogus.mkdir()
    run, gate = _paused(tmp_path, pt_root)
    live = [d for d in _invocations(pt_root) if d != bogus][0]
    rc, result = s.pt_clean(pt_root, "--older-than", "0s", "--stop-orphans")
    assert rc == 0
    by_path = {Path(e["path"]): e for e in result}
    assert (by_path[live]["class"], by_path[live]["action"]) == ("live", "untouched")
    assert (by_path[bogus]["class"], by_path[bogus]["action"]) == ("unknown", "refused")
    assert other not in by_path
    assert other.exists() and bogus.exists() and live.exists()
    (gate / "release").write_text("go")
    s.finish_spawned(run)
    assert run.rc == 0, run.output[-3000:]


def test_l7_two_simultaneous_invocations(tmp_path: Path, pt_root: Path) -> None:
    _need()
    run_a, gate_a = _paused(tmp_path, pt_root, tag="a")
    run_b, gate_b = _paused(tmp_path, pt_root, tag="b")
    dirs = _invocations(pt_root)
    assert len(dirs) == 2
    infos = [json.loads((d / "invocation.json").read_text()) for d in dirs]
    assert infos[0]["token"] != infos[1]["token"]
    manifests = [json.loads((d / "manifest.json").read_text()) for d in dirs]
    ports = [w["port"] for m in manifests for w in m["workers"]]
    assert len(set(ports)) == 4, ports
    assert all(s.lock_is_held(d / "controller.lock") for d in dirs)
    for gate in (gate_a, gate_b):
        (gate / "release").write_text("go")
    for run in (run_a, run_b):
        s.finish_spawned(run)
        assert run.rc == 0, run.output[-3000:]
        rc, out = s.compare_cli(run.nodes, run.nodes)
        assert rc == 0, out
