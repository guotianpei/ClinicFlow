"""PT rows P1-P3: B2 per-case clusters under parallel workers (PT-R7; PT CP0 D1, F6-F8).

b2_support contract added by PT (test support only): ``PgCluster.start`` with a TCP
``listen`` address chooses its port by ``candidate_port(listen)`` (bind-checked on that
actual listen address), retries a ``pg_ctl start`` failure with a new candidate at most 3
times in total, records ``attempts``, and then fails with an AssertionError naming
"3 attempts" (never a skip); a socket path longer than the platform limit fails before
``initdb`` with an error naming "socket path length".
"""

from __future__ import annotations

import socket
from collections.abc import Iterator
from pathlib import Path

import pt_support as s
import pytest


def _b2() -> object:
    import importlib
    import sys

    if str(s.TESTS / "synthetic") not in sys.path:
        sys.path.insert(0, str(s.TESTS / "synthetic"))
    return importlib.import_module("b2_support")


@pytest.fixture
def short() -> Iterator[Path]:
    root = s.short_root("ptb2-")
    yield root
    s.stop_all_under(root)


def _occupy(address: str) -> tuple[socket.socket, int]:
    holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    holder.bind((address, 0))
    holder.listen(1)
    return holder, int(holder.getsockname()[1])


def test_p1_tcp_case_retries_occupied_port(short: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    s.pg_bin()
    b2 = _b2()
    ip = b2.non_loopback_ipv4()  # type: ignore[attr-defined]
    holder, busy = _occupy(ip)
    try:
        real = b2.candidate_port  # type: ignore[attr-defined]
        calls = {"n": 0}

        def first_busy(listen: str) -> int:
            calls["n"] += 1
            return busy if calls["n"] == 1 else real(listen)

        monkeypatch.setattr(b2, "candidate_port", first_busy)
        cluster = b2.PgCluster(short / "pg", listen=ip)  # type: ignore[attr-defined]
        cluster.start()
        try:
            assert cluster.port != busy
            assert cluster.attempts == 2
        finally:
            cluster.stop()
    finally:
        holder.close()


def test_p1_tcp_case_exhausted_fails_not_skips(
    short: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    s.pg_bin()
    b2 = _b2()
    ip = b2.non_loopback_ipv4()  # type: ignore[attr-defined]
    holder, busy = _occupy(ip)
    try:
        monkeypatch.setattr(b2, "candidate_port", lambda listen: busy)
        cluster = b2.PgCluster(short / "pg", listen=ip)  # type: ignore[attr-defined]
        with pytest.raises(AssertionError, match="3 attempts"):
            cluster.start()
    finally:
        holder.close()


def test_p2_socket_path_over_limit_named(tmp_path: Path) -> None:
    s.pg_bin()
    b2 = _b2()
    deep = tmp_path / ("d" * 60) / ("e" * 60)
    cluster = b2.PgCluster(deep / "pg")  # type: ignore[attr-defined]
    with pytest.raises((AssertionError, ValueError), match="socket path length"):
        cluster.start()
    assert not (deep / "pg" / "data").exists()


B2_USER = '''
import sys
sys.path.insert(0, {synthetic!r})
import b2_support

def test_b2_cluster_in_worker(tmp_path):
    with b2_support.cluster(tmp_path) as c:
        with c.connect("postgres") as conn:
            assert conn.execute("SELECT 1").fetchone()[0] == 1
'''


def test_p2_b2_cluster_runs_under_two_workers(tmp_path: Path) -> None:
    assert s.xdist_available(), "pytest-xdist is not installed in this environment (PT dependency)"
    s.pg_bin()
    body = B2_USER.format(synthetic=str(s.TESTS / "synthetic"))
    root = s.short_root("ptr-")
    try:
        run = s.run_nested(
            tmp_path, {"test_b2a.py": body, "test_b2b.py": body}, workers=2, n="2",
            env={"HALOFLOW_TEST_PT_ROOT": str(root)},
        )
        assert run.rc == 0, run.output[-3000:]
    finally:
        assert s.stop_all_under(root) == []


I8 = "tests/synthetic/test_b2_init_postgres.py::test_b2_i8_suite_cluster_refused_read_only"


@pytest.mark.parametrize("mode", ["alone_n1", "first_of_worker_n2"])
def test_p3_suite_cluster_premise_on_new_worker_cluster(tmp_path: Path, mode: str) -> None:
    """On an invocation-owned cluster (loopback/socket, never a Docker publish address) the
    row can only take its CLUSTER_NOT_FRESH branch; passing proves that branch's premise
    holds on a worker cluster that this file reached first."""

    assert s.xdist_available(), "pytest-xdist is not installed in this environment (PT dependency)"
    s.pg_bin()
    root = s.short_root("ptr-")
    targets = [str(s.HALOFLOW / I8)]
    if mode == "first_of_worker_n2":
        targets.append(str(s.HALOFLOW / "tests/m01/test_context.py"))
    try:
        run = s.run_nested(
            tmp_path, {}, workers=1 if mode == "alone_n1" else 2,
            n="1" if mode == "alone_n1" else "2", with_pt=False, cwd=s.HALOFLOW,
            targets=targets, env={"HALOFLOW_TEST_PT_ROOT": str(root)},
        )
        assert run.rc == 0, run.output[-3000:]
        phases = run.record()["phases"]
        assert [p[:2] for p in phases[I8]][1] == ["call", "passed"], phases[I8]
        for worker in run.pt_evidence()["manifest"]["workers"]:
            assert worker["socket_dir"]
    finally:
        assert s.stop_all_under(root) == []
