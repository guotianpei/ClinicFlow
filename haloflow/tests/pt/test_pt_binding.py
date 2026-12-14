"""PT rows B1-B8: opt-in rules, service-URL removal, worker binding, fail closed.

Requirement trace: PT-R3; v2r1 R3.1/R3.2; PT CP0 D3. Provenance: real nested runs; B2, B4,
B5 add injection (``-p pt_inject``); pg rows use a sentinel cluster with
``log_connections=on`` standing in for the CI service.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

import pt_support as s

PLAIN = '''
def test_one():
    assert True

def test_two():
    assert True
'''
SECOND = '''
def test_three():
    assert True
'''
ENV_PROBE = '''
import json, os

def test_env_probe():
    path = os.environ["PT_B_OUT"]
    worker = os.environ.get("PYTEST_XDIST_WORKER", "serial")
    with open(f"{path}.{worker}.{os.getpid()}.json", "w") as handle:
        json.dump({"worker": worker,
                   "url": os.environ.get("HALOFLOW_TEST_DATABASE_URL"),
                   "migration_url": os.environ.get("HALOFLOW_MIGRATION_DATABASE_URL")}, handle)
'''
IMPORT_TIME = '''
import json, os
import psycopg

URL_AT_IMPORT = os.environ.get("HALOFLOW_TEST_DATABASE_URL")

def test_import_time_binding():
    worker = os.environ["PYTEST_XDIST_WORKER"]
    with psycopg.connect(URL_AT_IMPORT) as conn:
        sysid = conn.execute("SELECT system_identifier FROM pg_control_system()").fetchone()[0]
    with open(os.environ["PT_B_OUT"] + f".{worker}.json", "w") as handle:
        json.dump({"worker": worker, "url": URL_AT_IMPORT, "sysid": str(sysid)}, handle)
'''
FILES = {"test_plain.py": PLAIN, "test_second.py": SECOND}


def _need() -> None:
    assert s.xdist_available(), "pytest-xdist is not installed in this environment (PT dependency)"
    s.pg_bin()


@pytest.fixture
def sentinel() -> Iterator[s.Sentinel]:
    cluster = s.Sentinel()
    try:
        yield cluster
    finally:
        cluster.stop()


@pytest.fixture
def pt_root(tmp_path: Path) -> Iterator[Path]:
    root = s.short_root("ptr-")
    try:
        yield root
    finally:
        s.stop_all_under(root)


def _invocations(root: Path) -> list[Path]:
    return sorted(root.glob("haloflow-pt-*"))


def test_b1_inherited_service_url_ignored_and_never_connected(
    tmp_path: Path, sentinel: s.Sentinel, pt_root: Path
) -> None:
    _need()
    out = tmp_path / "probe"
    sentinel.mark()
    run = s.run_nested(
        tmp_path / "run", {"test_env.py": ENV_PROBE, **FILES}, workers=2, n="2",
        env={"HALOFLOW_TEST_DATABASE_URL": sentinel.url,
             "HALOFLOW_MIGRATION_DATABASE_URL": sentinel.url,
             "HALOFLOW_TEST_PT_ROOT": str(pt_root), "PT_B_OUT": str(out)},
    )
    connections = sentinel.connections_since_mark()
    assert run.rc == 0, run.output[-3000:]
    assert connections == [], connections
    evidence = run.pt_evidence()
    ignored = evidence["serial_url_ignored"]
    assert ignored and str(sentinel.port) in ignored and "@" in ignored
    assert all(entry["urls_absent_on_arrival"] for entry in evidence["bind_log"])
    assert len(evidence["bind_log"]) == 2
    probe = [json.loads(p.read_text()) for p in tmp_path.glob("probe.*.json")]
    assert len(probe) == 1
    assert probe[0]["url"] and str(sentinel.port) not in probe[0]["url"]
    ports = {str(w["port"]) for w in evidence["manifest"]["workers"]}
    assert any(port in probe[0]["url"] for port in ports)


def test_b2_reinjected_url_refused(tmp_path: Path, sentinel: s.Sentinel, pt_root: Path) -> None:
    _need()
    sentinel.mark()
    run = s.run_nested(
        tmp_path, FILES, workers=2, n="2",
        plugins=("ci_pytest_session", "ci_pytest_nodes", "pt_inject"),
        env={"PT_INJECT": json.dumps({"reinject_url": sentinel.url}),
             "HALOFLOW_TEST_PT_ROOT": str(pt_root)},
    )
    assert run.rc != 0
    assert "PT:" in run.output and "unexpected external target" in run.output, run.output[-3000:]
    assert sentinel.connections_since_mark() == []
    rc, out = s.compare_cli(run.nodes, run.nodes)
    assert rc == 2, out


@pytest.mark.parametrize(
    ("workers", "n"),
    [(None, "2"), (2, "3"), (2, "auto"), (2, None)],
    ids=["b3a_n_without_var", "b3b_mismatch", "b3b_auto", "b3c_var_without_n"],
)
def test_b3_opt_in_rules_are_configure_time_usage_errors(
    tmp_path: Path, pt_root: Path, workers: int | None, n: str | None
) -> None:
    _need()
    run = s.run_nested(
        tmp_path, FILES, workers=workers, n=n,
        env={"HALOFLOW_TEST_PT_ROOT": str(pt_root)},
    )
    assert run.rc == 4, (run.rc, run.output[-3000:])
    assert "PT:" in run.output, run.output[-3000:]
    assert _invocations(pt_root) == []


def test_b4_binding_precedes_migration(
    tmp_path: Path, sentinel: s.Sentinel, pt_root: Path
) -> None:
    """A worker whose manifest target is the sentinel is refused at bind (configure), so no
    test code, and in particular no migration-like DDL, ever reaches the sentinel."""
    _need()
    ddl_user = '''
import os
import psycopg

def test_would_migrate():
    with psycopg.connect(os.environ["HALOFLOW_TEST_DATABASE_URL"], autocommit=True) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS alembic_version (version_num text)")
'''
    run = s.run_nested(
        tmp_path, {"test_db.py": ddl_user, "test_db2.py": ddl_user},
        workers=2, n="2",
        plugins=("ci_pytest_session", "ci_pytest_nodes", "pt_inject"),
        env={"PT_INJECT": json.dumps({"bind_target": sentinel.url}),
             "HALOFLOW_TEST_PT_ROOT": str(pt_root)},
    )
    assert run.rc != 0
    assert "PT:" in run.output, run.output[-3000:]
    assert not sentinel.has_table("alembic_version")


def test_b5_consumed_entry_cannot_bind_twice(tmp_path: Path, pt_root: Path) -> None:
    _need()
    run = s.run_nested(
        tmp_path, FILES, workers=2, n="2",
        plugins=("ci_pytest_session", "ci_pytest_nodes", "pt_inject"),
        env={"PT_INJECT": json.dumps({"rebind": True}), "HALOFLOW_TEST_PT_ROOT": str(pt_root)},
    )
    assert run.rc != 0
    assert "PT:" in run.output and "consumed" in run.output, run.output[-3000:]


def test_b6_import_time_read_sees_own_worker(tmp_path: Path, pt_root: Path) -> None:
    _need()
    out = tmp_path / "imp"
    run = s.run_nested(
        tmp_path / "run",
        {"test_imp_a.py": IMPORT_TIME, "test_imp_b.py": IMPORT_TIME.replace("binding", "b")},
        workers=2, n="2",
        env={"HALOFLOW_TEST_PT_ROOT": str(pt_root), "PT_B_OUT": str(out)},
    )
    assert run.rc == 0, run.output[-3000:]
    manifest = run.pt_evidence()["manifest"]["workers"]
    expected = {f"gw{e['worker']}": str(e["system_identifier"]) for e in manifest}
    seen = [json.loads(p.read_text()) for p in tmp_path.glob("imp.*.json")]
    assert seen, "no observation written"
    for obs in seen:
        assert obs["url"], obs
        assert obs["sysid"] == expected[obs["worker"]], (obs, expected)


def test_b7_serial_run_plugin_inert(tmp_path: Path, pt_root: Path) -> None:
    out = tmp_path / "probe"
    url = "postgresql://postgres@127.0.0.1:1/haloflow_test_unused"
    run = s.run_nested(
        tmp_path / "run", {"test_env.py": ENV_PROBE},
        env={"HALOFLOW_TEST_DATABASE_URL": url, "HALOFLOW_TEST_PT_ROOT": str(pt_root),
             "PT_B_OUT": str(out)},
    )
    assert run.rc == 0, run.output[-3000:]
    assert _invocations(pt_root) == []
    assert not run.evidence.exists()
    probe = [json.loads(p.read_text()) for p in tmp_path.glob("probe.*.json")]
    assert len(probe) == 1 and probe[0]["url"] == url and probe[0]["worker"] == "serial"


def test_b8_empty_workers_value_is_usage_error(tmp_path: Path, pt_root: Path) -> None:
    run = s.run_nested(
        tmp_path, FILES,
        env={"HALOFLOW_TEST_WORKERS": "", "HALOFLOW_TEST_PT_ROOT": str(pt_root)},
    )
    assert run.rc == 4, (run.rc, run.output[-3000:])
    assert "PT:" in run.output
    assert _invocations(pt_root) == []
