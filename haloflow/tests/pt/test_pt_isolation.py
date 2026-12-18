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
              "blocking_seen": False, "sysid": None, "role_created": False}
    open(os.path.join(base, f"ready.{me}"), "w").close()
    _wait(base, f"ready.{other}")
    with psycopg.connect(url, autocommit=True) as conn:
        result["sysid"] = str(conn.execute(
            "SELECT system_identifier FROM pg_control_system()").fetchone()[0])
        # RED r2 (Codex 47c1903b F1): every worker signals that it ATTEMPTED the create,
        # success or error, and both rendezvous on the attempts before any DROP; so the
        # intended duplicate-role collision produces exactly one error and no timeout.
        try:
            conn.execute("CREATE ROLE pt_i1_same_name")
            result["role_created"] = True
        except Exception as error:  # recorded, decided by the outer test
            result["role_error"] = type(error).__name__ + ": " + str(error)[:200]
        open(os.path.join(base, f"attempted.{me}"), "w").close()
        _wait(base, f"attempted.{other}")
        if result["role_created"]:
            conn.execute("DROP ROLE pt_i1_same_name")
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
    # RED r2 (Codex 47c1903b F2): -P, so haloflow/alembic (a regular package) cannot shadow
    # the installed alembic distribution when the child runs with cwd=haloflow.
    alembic = subprocess.run([sys.executable, "-P", "-m", "alembic", "upgrade", "head"],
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
    reaped = s.reap_owned()  # RED r2 (F5): join children before the postmaster scan
    leftover = s.stop_all_under(root)
    assert reaped == [] and leftover == [], (reaped, f"postmasters left under {root}: {leftover}")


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
    assert len({r["sysid"] for r in results}) == 2, results  # two different clusters
    assert all(r["role_created"] for r in results), results
    assert all(r["role_error"] is None for r in results), results
    assert all(r["lock_ok"] is True for r in results), results
    assert all(r["max_waiting"] == 0 and not r["blocking_seen"] for r in results), results


def test_i3_shared_cluster_negative_control_collides(tmp_path: Path, pt_root: Path) -> None:
    _need()
    results = _role_lock_run(tmp_path, pt_root, {"shared_cluster": True})
    # The injection reached the scenario on ONE cluster (not a binding refusal).
    assert len({r["sysid"] for r in results}) == 1 and results[0]["sysid"], results
    assert sorted(r["role_created"] for r in results) == [False, True], results
    role_errors = [r["role_error"] for r in results if r["role_error"]]
    assert len(role_errors) == 1, results
    # F3 (GREEN amendment, Codex 9aec45b9): two backends racing CREATE ROLE on one cluster
    # collide in one of two forms, both real: DuplicateObject if the winner committed before the
    # loser's name check, UniqueViolation on pg_authid_rolname_index if the loser waited on the
    # winner's uncommitted row. The recorded exception class name and text decide.
    error = role_errors[0]
    collided = (
        error.startswith("DuplicateObject: ")
        and 'role "pt_i1_same_name" already exists' in error
    ) or (
        error.startswith("UniqueViolation: ")
        and '"pg_authid_rolname_index"' in error
        and "Key (rolname)=(pt_i1_same_name) already exists" in error
    )
    assert collided, results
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


def _i4_run(
    tmp_path: Path, pt_root: Path, rescope: bool
) -> tuple[list[dict[str, Any]], s.Nested]:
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
    return observations, run


def _groups_and_clusters(observations: list[dict[str, Any]], run: s.Nested) -> None:
    """Shared I4/I4f checks: two workers, each running exactly one group's two modules
    (the in-test rendezvous proved the groups concurrent), each on one cluster, and the
    observed cluster identity of every worker equals its manifest entry."""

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
    assert all(len(v) == 1 for v in sysids.values()), sysids
    manifest = run.pt_evidence()["manifest"]["workers"]
    expected = {f"gw{e['worker']}": str(e["system_identifier"]) for e in manifest}
    assert {w: next(iter(v)) for w, v in sysids.items()} == expected, (sysids, expected)


def _assignment(observations: list[dict[str, Any]]) -> dict[str, set[str]]:
    by_worker: dict[str, set[str]] = {}
    for o in observations:
        by_worker.setdefault(o["worker"], set()).add(o["module"])
    return by_worker


def test_i4_session_fixtures_once_per_worker_across_modules(tmp_path: Path, pt_root: Path) -> None:
    _need()
    observations, run = _i4_run(tmp_path, pt_root, rescope=False)
    _groups_and_clusters(observations, run)
    for o in observations:
        assert o["migrated_database"] == 1 and o["role_logins"] == 1, o


def test_i4f_module_rescope_detected_at_module_boundary(tmp_path: Path, pt_root: Path) -> None:
    """Negative control: both shared fixtures re-scoped to module scope. At each worker's
    genuine second module (consumer_<g>2) BOTH counters read 2; in its first module both
    read 1. The I4 assertion (every observation 1/1) would therefore fail on this run."""

    _need()
    observations, run = _i4_run(tmp_path, pt_root, rescope=True)
    _groups_and_clusters(observations, run)
    for o in observations:
        second = o["module"].endswith("2")
        want = 2 if second else 1
        assert (o["migrated_database"], o["role_logins"]) == (want, want), o
    assert any(o["module"].endswith("2") for o in observations)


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


def test_i6p_alembic_child_premise_on_a_real_cluster(tmp_path: Path) -> None:
    """Premise control for I6 (RED r2, F2; expected to pass at RED and GREEN): the exact
    child command I6 uses (``python -P -m alembic upgrade head``, cwd haloflow/, the nested
    PYTHONPATH) migrates a real disposable PG17 database. Without ``-P`` the repository's
    alembic package shadows the distribution (``No module named alembic.__main__``)."""

    import subprocess
    import sys

    s.pg_bin()
    sentinel = s.Sentinel()
    try:
        env = s.child_env(
            PYTHONPATH=str(s.HALOFLOW / "src"),
            HALOFLOW_MIGRATION_DATABASE_URL=sentinel.url,
            HALOFLOW_TEST_DATABASE_URL=sentinel.url,
        )
        args = [sys.executable, "-P", "-m", "alembic", "upgrade", "head"]
        proc = subprocess.run(args, cwd=s.HALOFLOW, env=env, capture_output=True, text=True,
                              check=False, timeout=600)
        s.record_child("alembic", args, str(s.HALOFLOW), env, proc.returncode,
                       proc.stdout, proc.stderr, tag="with_P")
        assert proc.returncode == 0, proc.stderr[-3000:]
        assert sentinel.has_table("alembic_version")
        bare = [sys.executable, "-m", "alembic", "--help"]
        shadow = subprocess.run(bare, cwd=s.HALOFLOW, env=env, capture_output=True, text=True,
                                check=False, timeout=120)
        s.record_child("alembic", bare, str(s.HALOFLOW), env, shadow.returncode,
                       shadow.stdout, shadow.stderr, tag="without_P")
        assert shadow.returncode != 0 and "alembic.__main__" in shadow.stderr, shadow.stderr
    finally:
        sentinel.stop()
