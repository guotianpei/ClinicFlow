"""PT GREEN regression rows for Codex REVISE 3f8b0974 (review of 7941963), R1-R3.

Requirement trace: PT CP0 v1r4 D1 (invocation-owned clusters, fail-closed teardown), D5
(cleanup by ownership, never by name), D2/D6 (every parallel process opts in and binds an
owned cluster); `codex_pt-green-7941963-review.md` R1, R2, R3.

Provenance: no PostgreSQL. R1/R2 use a stand-in ``pg_ctl``/``psql`` directory (a scripted
``pg_ctl status`` sequence and a recorded ``stop``) with the committed plugin, cleaner and
runner code; R3 runs real nested pytest-xdist on synthetic tests. Every row was run against
7941963 (failing-without) and against the corrected head (passing-with).
"""

from __future__ import annotations

import fcntl
import importlib
import json
import os
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pt_support as s
import pytest

if str(s.TESTS) not in sys.path:
    sys.path.insert(0, str(s.TESTS))
import pt_clusters as pc  # noqa: E402

FAKE_PG_CTL = """#!{python}
import os, sys
action = sys.argv[-1]
if action == "status":
    path = os.environ["FAKE_PG_STATUS"]
    with open(path) as handle:
        codes = [line.strip() for line in handle if line.strip()]
    if len(codes) > 1:
        with open(path, "w") as handle:
            handle.write("\\n".join(codes[1:]) + "\\n")
    code = int(codes[0])
    print("pg_ctl: fake status", code)
    if code not in (0, 3):
        print("pg_ctl: could not open PID file: Permission denied", file=sys.stderr)
    sys.exit(code)
if action == "stop":
    with open(os.environ["FAKE_PG_LOG"], "a") as handle:
        handle.write(" ".join(sys.argv[1:]) + "\\n")
    sys.exit(int(os.environ.get("FAKE_PG_STOP_RC", "0")))
sys.exit(0)
"""

FAKE_PSQL = """#!{python}
import os
# pt_clean runs psql with PATH only, so the token comes from a file beside this script.
token = os.path.join(os.path.dirname(os.path.abspath(__file__)), "token")
print(open(token).read().strip() if os.path.exists(token) else "")
"""


@pytest.fixture
def fake_pg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    """A stand-in PostgreSQL bin dir; ``set_status("0\\n3")`` scripts ``pg_ctl status``
    (one exit code per call, the last one sticky: 0 running, 3 stopped, else an error)."""

    bindir = tmp_path / "fakebin"
    bindir.mkdir()
    for name, body in (("pg_ctl", FAKE_PG_CTL), ("psql", FAKE_PSQL),
                       ("initdb", "#!/bin/sh\nexit 0\n"), ("postgres", "#!/bin/sh\nexit 0\n")):
        path = bindir / name
        path.write_text(body.format(python=sys.executable))
        path.chmod(0o755)
    status = tmp_path / "status-seq"
    log = tmp_path / "pg_ctl.log"
    log.write_text("")
    monkeypatch.setenv("HALOFLOW_SYNTHETIC_PG_BIN", str(bindir))
    monkeypatch.setenv("FAKE_PG_STATUS", str(status))
    monkeypatch.setenv("FAKE_PG_LOG", str(log))

    def set_status(seq: str) -> None:
        status.write_text(seq.strip() + "\n")

    set_status("3")
    yield SimpleNamespace(bindir=bindir, set_status=set_status, log=log)


@pytest.fixture
def short(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = s.short_root("ptg-")
    # Invocation.close() pops these; keep the worker's own values (if any) restorable.
    for key in (pc.MANIFEST_ENV, pc.TOKEN_ENV):
        if key in os.environ:
            monkeypatch.setenv(key, os.environ[key])
    yield root
    import shutil

    shutil.rmtree(root, ignore_errors=True)


def _invocation(root: Path, monkeypatch: pytest.MonkeyPatch, count: int = 2) -> pc.Invocation:
    """A real ``Invocation`` whose data dirs carry a postmaster.pid (no server started)."""

    monkeypatch.setenv(pc.ROOT_ENV, str(root))
    inv = pc.Invocation(count)
    inv.created_at = 0.0
    for data_dir in inv.data_dirs:
        Path(data_dir).mkdir(parents=True)
        (Path(data_dir) / "postmaster.pid").write_text("1\n")
    return inv


def _evidence(path: Path) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(path.read_text())
    return loaded


# ---- R1 (plugin): failed or unknown teardown keeps the invocation and fails the run -------


def test_g_r1a_stop_failure_retains_invocation_and_fails_session(
    fake_pg: SimpleNamespace, short: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    evidence = tmp_path / "pt-evidence.json"
    monkeypatch.setenv(pc.EVIDENCE_ENV, str(evidence))
    inv = _invocation(short, monkeypatch)
    fake_pg.set_status("0")  # every status: still running (stop did not work)
    session = SimpleNamespace(exitstatus=pytest.ExitCode.OK)
    pc.close_and_report(inv, session)
    assert inv.dir.exists(), "a still-running invocation must be retained"
    assert all(Path(d).exists() for d in inv.data_dirs)
    teardown = _evidence(evidence)["teardown"]
    assert teardown["removed"] is False and teardown["ok"] is False
    assert sorted(teardown["still_running"]) == sorted(inv.data_dirs)
    assert session.exitstatus == pytest.ExitCode.INTERNAL_ERROR


def test_g_r1b_unknown_status_is_not_stopped(
    fake_pg: SimpleNamespace, short: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    evidence = tmp_path / "pt-evidence.json"
    monkeypatch.setenv(pc.EVIDENCE_ENV, str(evidence))
    inv = _invocation(short, monkeypatch)
    fake_pg.set_status("1")  # pg_ctl status fails (e.g. PID file permission error)
    session = SimpleNamespace(exitstatus=pytest.ExitCode.OK)
    pc.close_and_report(inv, session)
    assert inv.dir.exists(), "unknown status deleted the invocation"
    teardown = _evidence(evidence)["teardown"]
    assert teardown["removed"] is False and teardown["ok"] is False
    assert sorted(teardown["unknown"]) == sorted(inv.data_dirs)
    assert session.exitstatus == pytest.ExitCode.INTERNAL_ERROR


def test_g_r1c_affirmatively_stopped_is_removed_and_session_unchanged(
    fake_pg: SimpleNamespace, short: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    evidence = tmp_path / "pt-evidence.json"
    monkeypatch.setenv(pc.EVIDENCE_ENV, str(evidence))
    inv = _invocation(short, monkeypatch)
    fake_pg.set_status("3")
    session = SimpleNamespace(exitstatus=pytest.ExitCode.TESTS_FAILED)
    pc.close_and_report(inv, session)
    assert not inv.dir.exists()
    teardown = _evidence(evidence)["teardown"]
    assert teardown["removed"] is True and teardown["ok"] is True
    assert teardown["still_running"] == [] and teardown["unknown"] == []
    assert session.exitstatus == pytest.ExitCode.TESTS_FAILED  # untouched
    assert fake_pg.log.read_text().count(" stop") == 2  # both clusters were asked to stop


# ---- R1 (runner): teardown evidence is checked; a root with clusters is never deleted ----


def runner() -> ModuleType:
    if str(s.SCRIPTS) not in sys.path:
        sys.path.insert(0, str(s.SCRIPTS))
    return importlib.import_module("pt_accept")


def _teardown_file(path: Path, **teardown: Any) -> Path:
    path.write_text(json.dumps({"serial_url_ignored": "x", "teardown": teardown}))
    return path


@pytest.mark.parametrize(
    ("teardown", "bad"),
    [
        ({"removed": True, "ok": True, "still_running": [], "unknown": []}, False),
        ({"removed": False, "ok": False, "still_running": ["/d"], "unknown": []}, True),
        ({"removed": False, "ok": False, "still_running": [], "unknown": ["/d"]}, True),
        ({"removed": True, "still_running": []}, True),  # no "ok"/"unknown": old format
        (None, True),
    ],
)
def test_g_r1d_runner_teardown_problems(
    tmp_path: Path, teardown: dict[str, Any] | None, bad: bool
) -> None:
    pa = runner()
    path = tmp_path / "pt-evidence.json"
    if teardown is None:
        problems = pa.teardown_problems(path, "n2")  # evidence missing
    else:
        problems = pa.teardown_problems(_teardown_file(path, **teardown), "n2")
    assert bool(problems) is bad, problems


def test_g_r1e_runner_run_checks_reports_failed_teardown(tmp_path: Path) -> None:
    pa = runner()
    out = tmp_path / "n2"
    out.mkdir()
    _teardown_file(out / "pt-evidence.json", removed=False, ok=False, still_running=["/d"],
                   unknown=[])
    failures, _ = pa.run_checks(s.HALOFLOW, out, "0" * 40, {"exit": 0}, "n2", 2, False)
    assert any(check == "teardown" for check, _ in failures), failures


@pytest.mark.parametrize("status", ["0", "1"])
def test_g_r1f_runner_root_with_cluster_is_kept(
    fake_pg: SimpleNamespace, short: Path, monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    pa = runner()
    monkeypatch.setenv("PT_TMP_BASE", str(short))
    root = pa.Root()
    data = root.path / "pg" / "haloflow-pt-x" / "w0" / "data"
    data.mkdir(parents=True)
    (data / "postmaster.pid").write_text("1\n")
    fake_pg.set_status(status)
    assert pa.root_cluster_problems(root), "a cluster under the root was not reported"
    assert pa.remove_root(root) is False
    assert data.exists(), "remove_root deleted a retained cluster"
    (data / "postmaster.pid").unlink()
    assert pa.root_cluster_problems(root) == []
    assert pa.remove_root(root) is True
    assert not root.path.exists()


# ---- R1/R2 (cleaner): unknown status, ownership-bound socket directories ----------------


def _write_invocation(inv: Path, token: str, socket_root: Any, data_dirs: list[str]) -> None:
    inv.mkdir(parents=True)
    (inv / "controller.lock").write_text("")
    (inv / "invocation.json").write_text(json.dumps({
        "token": token, "controller_pid": 1, "created_at": 0.0, "data_dirs": data_dirs,
        "socket_root": socket_root, "serial_url_ignored": None,
    }))


def _socket_dir(owner_token: str | None, invocation: Path) -> Path:
    sock = Path(tempfile.mkdtemp(prefix=pc.SOCKET_PREFIX, dir="/tmp"))
    (sock / "w0").mkdir()
    if owner_token is not None:
        (sock / pc.SOCKET_OWNER_FILE).write_text(json.dumps(
            {"token": owner_token, "invocation": str(invocation.resolve())}))
    return sock


def _row(result: list[dict[str, Any]], inv: Path) -> list[dict[str, Any]]:
    return [r for r in result if r["path"] == str(inv)]


def test_g_r1g_cleaner_unknown_status_refuses(fake_pg: SimpleNamespace, short: Path) -> None:
    inv = short / "haloflow-pt-unk"
    data = inv / "w0" / "data"
    _write_invocation(inv, "t" * 32, None, [str(data)])
    data.mkdir(parents=True)
    (data / "postmaster.pid").write_text("1\n")
    fake_pg.set_status("1")
    rc, result = s.pt_clean(short, "--older-than", "0s")
    assert rc == 0
    assert [r["action"] for r in _row(result, inv)] == ["refused"], result
    assert inv.exists() and (data / "postmaster.pid").exists()


def test_g_r1h_cleaner_stop_orphans_unknown_after_stop_refuses(
    fake_pg: SimpleNamespace, short: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = "a" * 32
    inv = short / "haloflow-pt-orph"
    data = inv / "w0" / "data"
    _write_invocation(inv, token, None, [str(data)])
    data.mkdir(parents=True)
    (data / "postmaster.pid").write_text(f"1\n{data}\n0\n25000\n{inv / 'w0'}\n")
    (fake_pg.bindir / "token").write_text(token)
    fake_pg.set_status("0\n1")  # running before the stop, unknown afterwards
    rc, result = s.pt_clean(short, "--older-than", "0s", "--stop-orphans")
    assert rc == 0
    actions = [r["action"] for r in _row(result, inv)]
    assert actions[-1] == "refused" and "removed" not in actions, result
    assert inv.exists()
    assert " stop" in fake_pg.log.read_text()


def test_g_r2a_live_peer_socket_dir_is_never_removed(fake_pg: SimpleNamespace, short: Path) -> None:
    peer = short / "haloflow-pt-peer"
    peer_sock = _socket_dir("p" * 32, peer)
    _write_invocation(peer, "p" * 32, str(peer_sock), [])
    stale = short / "haloflow-pt-stale"
    _write_invocation(stale, "s" * 32, str(peer_sock), [])
    with (peer / "controller.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            rc, result = s.pt_clean(short, "--older-than", "0s")
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
    try:
        assert rc == 0
        assert [r["action"] for r in _row(result, peer)] == ["untouched"]
        assert [r["action"] for r in _row(result, stale)] == ["refused"], result
        assert peer_sock.exists() and (peer_sock / pc.SOCKET_OWNER_FILE).exists()
        assert stale.exists(), "the stale invocation's diagnosis metadata was deleted"
    finally:
        import shutil

        shutil.rmtree(peer_sock, ignore_errors=True)


@pytest.mark.parametrize("case", ["outside_tmp", "missing_owner", "malformed", "relative"])
def test_g_r2b_foreign_or_malformed_socket_root_refused(
    fake_pg: SimpleNamespace, short: Path, tmp_path: Path, case: str
) -> None:
    inv = short / "haloflow-pt-bad"
    token = "b" * 32
    created: Path | None = None
    socket_root: Any
    if case == "outside_tmp":
        created = short / "nested" / f"{pc.SOCKET_PREFIX}foreign"
        created.mkdir(parents=True)
        (created / pc.SOCKET_OWNER_FILE).write_text(
            json.dumps({"token": token, "invocation": str((inv).resolve())}))
        socket_root = str(created)
    elif case == "missing_owner":
        created = _socket_dir(None, inv)
        socket_root = str(created)
    elif case == "malformed":
        socket_root = 5
    else:
        socket_root = f"{pc.SOCKET_PREFIX}rel"
    _write_invocation(inv, token, socket_root, [])
    try:
        rc, result = s.pt_clean(short, "--older-than", "0s")
        assert rc == 0
        assert [r["action"] for r in _row(result, inv)] == ["refused"], result
        assert inv.exists()
        if created is not None:
            assert created.exists()
    finally:
        if created is not None:
            import shutil

            shutil.rmtree(created, ignore_errors=True)


def test_g_r2c_owned_socket_root_removed_with_its_invocation(
    fake_pg: SimpleNamespace, short: Path
) -> None:
    inv = short / "haloflow-pt-good"
    token = "c" * 32
    sock = _socket_dir(token, inv)
    _write_invocation(inv, token, str(sock), [])
    rc, result = s.pt_clean(short, "--older-than", "0s")
    assert rc == 0
    assert [r["action"] for r in _row(result, inv)] == ["removed"], result
    assert not inv.exists() and not sock.exists()


def test_g_r2d_plugin_socket_root_carries_its_owner(
    fake_pg: SimpleNamespace, short: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deep = short / ("d" * 90)
    deep.mkdir()
    monkeypatch.setenv(pc.ROOT_ENV, str(deep))
    monkeypatch.delenv(pc.EVIDENCE_ENV, raising=False)
    inv = pc.Invocation(1)
    assert inv.socket_root is not None, "premise: the path needs the short socket root"
    owner = json.loads((inv.socket_root / pc.SOCKET_OWNER_FILE).read_text())
    assert owner == {"token": inv.token, "invocation": str(inv.dir.resolve())}
    inv.created_at = 0.0
    inv.close()
    assert not inv.dir.exists() and not inv.socket_root.exists()


# ---- R3: an inherited worker id never exempts a parallel start from opt-in/binding ---------

TWO = {"test_two.py": "def test_a():\n    pass\n\n\ndef test_b():\n    pass\n"}
DUMMY_URL = "postgresql://nobody@127.0.0.1:1/haloflow_test_dummy"


def test_g_r3a_inherited_worker_id_serial_still_runs(tmp_path: Path) -> None:
    run = s.run_nested(tmp_path, TWO, env={"PYTEST_XDIST_WORKER": "gw0"})
    assert run.rc == 0, run.output
    assert "2 passed" in run.output


@pytest.mark.parametrize("inherited", ["worker_id_only", "worker_id_manifest_workers"])
def test_g_r3b_inherited_worker_id_parallel_refused(tmp_path: Path, inherited: str) -> None:
    env = {"PYTEST_XDIST_WORKER": "gw0", "HALOFLOW_TEST_DATABASE_URL": DUMMY_URL}
    workers = None
    if inherited == "worker_id_manifest_workers":
        env[pc.MANIFEST_ENV] = str(tmp_path / "no-such-manifest.json")
        env[pc.TOKEN_ENV] = "e" * 32
        workers = 2
    run = s.run_nested(tmp_path, TWO, n="2", workers=workers, env=env)
    assert run.rc == 4, run.output
    assert "PT: " in run.output and "PYTEST_XDIST_WORKER" in run.output
    assert "passed" not in run.output.splitlines()[-1]


def test_g_r3c_tx_workers_without_opt_in_refused(tmp_path: Path) -> None:
    """``--tx`` starts real workers without ``-n``: the controller refuses before any."""

    run = s.run_nested(
        tmp_path, TWO, env={"HALOFLOW_TEST_DATABASE_URL": DUMMY_URL},
        extra_args=["-p", "xdist", "--tx", "2*popen", "--dist", "load",
                    "--max-worker-restart=0"],
        timeout=120,
    )
    assert run.rc == 4, run.output
    assert "PT: " in run.output and "--tx" in run.output
    assert "passed" not in run.output.splitlines()[-1]


def test_g_r3d_real_worker_without_binding_metadata_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A process with ``workerinput`` (a genuine xdist worker) and no manifest/token is
    refused at configure, whatever else its environment says."""

    monkeypatch.setattr(pc, "_real_worker", pc._real_worker)
    monkeypatch.setenv(pc.WORKER_ENV, "gw0")
    for key in (pc.MANIFEST_ENV, pc.TOKEN_ENV, pc.WORKERS_ENV, *pc.URL_VARS):
        monkeypatch.delenv(key, raising=False)
    config = SimpleNamespace(workerinput={"workerid": "gw0"})
    with pytest.raises(pytest.UsageError, match=r"^PT: .*missing"):
        pc.pytest_configure(config)  # type: ignore[arg-type]
