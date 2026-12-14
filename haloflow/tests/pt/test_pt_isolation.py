"""PT rows I1-I6 and I4f: per-worker isolation (plan v2 3.6.3; PT CP0 I-rows).

Provenance: real nested runs on new disposable clusters; I3 and I4f add injection. The
synthetic tests inside the nested runs only RECORD what they observe (they pass either way);
the assertions here decide, so a collision or a re-armed fixture cannot hide as a nested
test failure.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pt_support as s
import pytest

ROLE_AND_LOCK = '''
import json, os, time
import psycopg

def _wait(base, name, timeout=60):
    deadline = time.monotonic() + timeout
    while not os.path.exists(os.path.join(base, name)):
        assert time.monotonic() < deadline, f"rendezvous {name} timed out"
        time.sleep(0.05)

def test_role_and_lock():
    base = os.environ["PT_I_DIR"]
    me = os.environ["PYTEST_XDIST_WORKER"]
    other = "gw1" if me == "gw0" else "gw0"
    url = os.environ["HALOFLOW_TEST_DATABASE_URL"]
    result = {"worker": me, "role_error": None, "lock_ok": None, "max_waiting": 0,
              "blocking_seen": False}
    open(os.path.join(base, f"ready.{me}"), "w").close()
    _wait(base, f"ready.{other}")
    with psycopg.connect(url, autocommit=True) as conn:
        try:
            conn.execute("CREATE ROLE pt_i1_same_name")
            open(os.path.join(base, f"created.{me}"), "w").close()
            _wait(base, f"created.{other}", timeout=10)
            conn.execute("DROP ROLE pt_i1_same_name")
        except Exception as error:  # recorded, decided by the outer test
            result["role_error"] = type(error).__name__ + ": " + str(error)[:200]
        open(os.path.join(base, f"roledone.{me}"), "w").close()
        _wait(base, f"roledone.{other}")
        try:
            conn.execute("SET lock_timeout = '3s'")
            conn.execute("SELECT pg_advisory_lock(424242)")
            result["lock_ok"] = True
        except Exception as error:
            result["lock_ok"] = False
            result["lock_error"] = type(error).__name__
        open(os.path.join(base, f"tried.{me}"), "w").close()
        deadline = time.monotonic() + 10
        while not os.path.exists(os.path.join(base, f"tried.{other}")):
            row = conn.execute(
                "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
            ).fetchone()
            result["max_waiting"] = max(result["max_waiting"], int(row[0]))
            blocked = conn.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE cardinality(pg_blocking_pids(pid)) > 0"
            ).fetchone()
            result["blocking_seen"] = result["blocking_seen"] or int(blocked[0]) > 0
            assert time.monotonic() < deadline, "other worker never tried the lock"
            time.sleep(0.02)
        if result["lock_ok"]:
            conn.execute("SELECT pg_advisory_unlock(424242)")
    with open(os.path.join(base, f"result.{me}.json"), "w") as handle:
        json.dump(result, handle)
'''

FAIL_WITH_FINALIZER = '''
import pytest

@pytest.fixture
def bad_finalizer():
    yield
    raise RuntimeError("finalizer boom")

def test_fails_and_finalizer_fails(bad_finalizer):
    assert False
'''

CHILDREN = '''
import json, os, subprocess, sys
import psycopg

def test_children():
    url = os.environ["HALOFLOW_TEST_DATABASE_URL"]
    with psycopg.connect(url) as conn:
        mine = str(conn.execute("SELECT system_identifier FROM pg_control_system()").fetchone()[0])
    code = ("import os, psycopg\\n"
            "c = psycopg.connect(os.environ['HALOFLOW_TEST_DATABASE_URL'])\\n"
            "print(c.execute('SELECT system_identifier FROM pg_control_system()').fetchone()[0])")
    child = subprocess.run([sys.executable, "-c", code], env=dict(os.environ),
                           capture_output=True, text=True, check=True)
    alembic = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"],
                             env=dict(os.environ), cwd=os.environ["PT_HALOFLOW"],
                             capture_output=True, text=True)
    with psycopg.connect(url) as conn:
        migrated = conn.execute(
            "SELECT to_regclass('public.alembic_version') IS NOT NULL").fetchone()[0]
    worker = os.environ["PYTEST_XDIST_WORKER"]
    with open(os.path.join(os.environ["PT_I_DIR"], f"children.{worker}.json"), "w") as handle:
        json.dump({"worker": worker, "mine": mine, "child": child.stdout.strip(),
                   "alembic_rc": alembic.returncode, "migrated": bool(migrated),
                   "alembic_err": alembic.stderr[-500:]}, handle)
'''


def _need() -> None:
    assert s.xdist_available(), "pytest-xdist is not installed in this environment (PT dependency)"
    s.pg_bin()


@pytest.fixture
def pt_root() -> Iterator[Path]:
    root = s.short_root("ptr-")
    yield root
    leftover = s.stop_all_under(root)
    assert leftover == [], f"postmasters left running under {root}: {leftover}"


def _role_lock_run(
    tmp_path: Path, pt_root: Path, inject: dict[str, object] | None
) -> list[dict[str, Any]]:
    idir = tmp_path / "i"
    idir.mkdir()
    plugins = ("ci_pytest_session", "ci_pytest_nodes") + (("pt_inject",) if inject else ())
    env = {"PT_I_DIR": str(idir), "HALOFLOW_TEST_PT_ROOT": str(pt_root)}
    if inject:
        env["PT_INJECT"] = json.dumps(inject)
    run = s.run_nested(
        tmp_path / "run",
        {"test_rl_a.py": ROLE_AND_LOCK, "test_rl_b.py": ROLE_AND_LOCK},
        workers=2, n="2", plugins=plugins, env=env,
    )
    results = [json.loads(p.read_text()) for p in idir.glob("result.*.json")]
    assert len(results) == 2, (results, run.output[-3000:])
    assert {r["worker"] for r in results} == {"gw0", "gw1"}
    return results


def test_i1_i2_no_interference_on_owned_clusters(tmp_path: Path, pt_root: Path) -> None:
    _need()
    results = _role_lock_run(tmp_path, pt_root, None)
    assert all(r["role_error"] is None for r in results), results
    assert all(r["lock_ok"] is True for r in results), results
    assert all(r["max_waiting"] == 0 and not r["blocking_seen"] for r in results), results


def test_i3_shared_cluster_negative_control_collides(tmp_path: Path, pt_root: Path) -> None:
    _need()
    results = _role_lock_run(tmp_path, pt_root, {"shared_cluster": True})
    role_errors = [r["role_error"] for r in results if r["role_error"]]
    assert len(role_errors) == 1 and "already exists" in role_errors[0], results
    assert sorted(r["lock_ok"] for r in results) == [False, True], results
    holder = next(r for r in results if r["lock_ok"])
    assert holder["max_waiting"] >= 1 and holder["blocking_seen"], results


I4_DIR = s.FIXTURES / "i4"
CONSUMERS = ("consumer_a1.py", "consumer_a2.py", "consumer_b1.py", "consumer_b2.py")
RESCOPE = '''

# I4f INJECTED: re-scope the shared fixtures to module scope (counted by argname).
@pytest.fixture(scope="module")
def migrated_database(test_conninfo: str) -> str:
    _apply_migrations_to(test_conninfo)
    return test_conninfo


@pytest.fixture(scope="module")
def role_logins(migrated_database: str) -> dict[str, str]:
    return {}
'''


def _i4_run(tmp_path: Path, pt_root: Path, rescope: bool) -> list[dict[str, Any]]:
    work = tmp_path / "i4"
    work.mkdir()
    for name in (*CONSUMERS, "i4_observe.py"):
        shutil.copyfile(I4_DIR / name, work / name)
    conftest = (s.TESTS / "conftest.py").read_text()
    (work / "conftest.py").write_text(conftest + (RESCOPE if rescope else ""))
    obs = tmp_path / "obs"
    obs.mkdir()
    run = s.run_nested(
        work, {}, workers=2, n="2", dist="loadgroup", with_pt=False, cwd=s.HALOFLOW,
        extra_args=["-o", "python_files=consumer_*.py", f"--rootdir={work}"],
        targets=[str(work / c) for c in CONSUMERS],
        env={"PT_I4_DIR": str(obs), "HALOFLOW_TEST_PT_ROOT": str(pt_root)},
    )
    observations = [json.loads(p.read_text()) for p in obs.glob("obs.*.json")]
    (tmp_path / "i4-output.txt").write_text(run.output)
    assert len(observations) == 12, (len(observations), run.output[-3000:])
    return observations


def _assignment(observations: list[dict[str, Any]]) -> dict[str, set[str]]:
    by_worker: dict[str, set[str]] = {}
    for o in observations:
        by_worker.setdefault(o["worker"], set()).add(o["module"])
    return by_worker


def test_i4_session_fixtures_once_per_worker_across_modules(tmp_path: Path, pt_root: Path) -> None:
    _need()
    observations = _i4_run(tmp_path, pt_root, rescope=False)
    by_worker = _assignment(observations)
    assert len(by_worker) == 2, by_worker
    assert sorted(len(m) for m in by_worker.values()) == [2, 2], by_worker
    groups = sorted(
        "".join(sorted({m.split("_")[-1][0] for m in mods})) for mods in by_worker.values()
    )
    assert groups == ["a", "b"], by_worker
    sysids: dict[str, set[str]] = {}
    for o in observations:
        sysids.setdefault(o["worker"], set()).add(o["sysid"])
        assert o["migrated_database"] == 1 and o["role_logins"] == 1, o
    assert all(len(v) == 1 for v in sysids.values()), sysids
    assert len({next(iter(v)) for v in sysids.values()}) == 2, sysids


def test_i4f_module_rescope_detected_at_module_boundary(tmp_path: Path, pt_root: Path) -> None:
    _need()
    observations = _i4_run(tmp_path, pt_root, rescope=True)
    by_worker = _assignment(observations)
    assert len(by_worker) == 2 and sorted(len(m) for m in by_worker.values()) == [2, 2]
    second_module_counts = {}
    for worker in by_worker:
        mine = [o for o in observations if o["worker"] == worker]
        assert max(o["migrated_database"] for o in mine) == 2, mine
        second_module_counts[worker] = sorted({o["migrated_database"] for o in mine})
    assert all(v == [1, 2] for v in second_module_counts.values()), second_module_counts


def test_i5_failure_and_finalizer_failure_under_xdist(tmp_path: Path, pt_root: Path) -> None:
    _need()
    run = s.run_nested(
        tmp_path, {"test_ff.py": FAIL_WITH_FINALIZER, "test_ok.py": "def test_ok():\n    pass\n"},
        workers=2, n="2", env={"HALOFLOW_TEST_PT_ROOT": str(pt_root)},
    )
    assert run.rc == 1, run.output[-3000:]
    sig = run.record()["phases"]["test_ff.py::test_fails_and_finalizer_fails"]
    assert [p[:2] for p in sig] == [["setup", "passed"], ["call", "failed"], ["teardown", "failed"]]
    assert list(pt_root.glob("haloflow-pt-*")) == []
    assert not any(s.postmaster_running(p.parent) for p in pt_root.rglob("postmaster.pid"))


def test_i6_subprocesses_inherit_worker_binding(tmp_path: Path, pt_root: Path) -> None:
    _need()
    idir = tmp_path / "i"
    idir.mkdir()
    run = s.run_nested(
        tmp_path / "run", {"test_ch_a.py": CHILDREN, "test_ch_b.py": CHILDREN},
        workers=2, n="2",
        env={"PT_I_DIR": str(idir), "HALOFLOW_TEST_PT_ROOT": str(pt_root),
             "PT_HALOFLOW": str(s.HALOFLOW)},
    )
    assert run.rc == 0, run.output[-3000:]
    seen = [json.loads(p.read_text()) for p in idir.glob("children.*.json")]
    assert len(seen) == 2
    manifest = run.pt_evidence()["manifest"]["workers"]
    expected = {f"gw{e['worker']}": str(e["system_identifier"]) for e in manifest}
    for o in seen:
        assert o["child"] == o["mine"] == expected[o["worker"]], o
        assert o["alembic_rc"] == 0 and o["migrated"], o
