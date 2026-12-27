"""vbc G-WIRE/G-OPS CP-O: the control host and the operator stop, on PostgreSQL 17. SYNTHETIC
ONLY. RED BY DESIGN (tests first; the production names are the CP-O skeleton
`haloflow.m05.vbc_control` and the `vbc_ops` socket subcommands).

Governing: plan claude_vbc-gwire-gops-plan-v1r3-2026-12-24.md sections 1.3 (rows 2, 6, 7, 8),
1.4, 1.5, 6 and 7 (CP-O table); design claude_vbc-gwire-cpo-red-design-v1-2026-12-27.md as
revised by Codex 35ab5015 (CPO-D1..D5; the finding-response map is in the red packet).

Location (Codex ALIGN 35ab5015 item 1): tests/synthetic, as CP-R. Children are launched by
`vbc_cpo_support.cpo_serve` through `vbc_cpo_child.py` (CPO-D1): the CP-R child runs unchanged
inside it; CP-O observations are MONOTONIC (`mtrace`).

Rows -> plan item (this file):
- cpo_p0_harness_child_selected_and_seams_live ..... CPO-D1 preflight (no CP-O behaviour)
- cpo_p1_statement_log_positive_control ............ CPO-D3 preflight (observation method)
- cpo_o1_non_socket_path_refused_and_kept .......... O1 non-socket (CPO-D4 inode/content)
- cpo_o1_run_dir_owner_injected[2] ................. O1 owner, INJECTED input + control (CPO-D4)
- cpo_p2_armed_wedge_mechanism_watchdog ............ CPO-R1 preflight: the in-place block_on
  seam and the 55 s DRAIN_DEADLINE watchdog figure, measured (passes at red)
- cpo_r2_deadline_checks_discriminate[7] ........... CPO-R2 fault controls of the deadline
  checks (pure; passes at red)
- cpo_o1_stale_lock_and_stale_socket_taken_over .... O1 stale lock (CPO-R3: live, 0600, no inode
  policy)
- cpo_o1_stale_socket_other_owner_injected_kept .... O1 socket owner, INJECTED (CPO-R3)
- cpo_o1_socket_mode_owner_under_permissive_umask .. O1 socket mode 0600 under umask 0 (CPO-R3)
- cpo_o1_competing_starts_loser_keeps_winner_socket  O1 concurrent starts (CPO-D4 witness)
- cpo_o2_refused_without_effect[*] ................. O2 per input, both modes (CPO-D5)
- cpo_o2_size_boundary_and_read_deadline[2] ........ O2 1024 bytes, no newline within 5 s
- cpo_o2_mode_acceptance_normal / _controlled ...... O2 per-mode acceptance
- cpo_o2_effectful_after_d0_is_stopping ............ O2 after D0 (CPO-D5 D0-to-D2 barrier)
- cpo_o6a_idle_stop ................................ O6a
- cpo_o6b1 .. cpo_o6b5 ............................. O6b1-O6b5 (CPO-D2 timing, CPO-D3 two sources,
  O6b3 client SIGKILL + server-side cancel)
- cpo_o6c_abandoned_ctl_op_holds_d6[2] ............. O6c (CPO-D2 orthogonal predicate)
- cpo_o6d_late_ctl_backend_holds_d6[2] ............. O6d (CPO-D2 orthogonal predicate)
- cpo_o6e / o6f / o6g .............................. armed wedge, pre-stop wedge, SIGSTOP
- cpo_o6i_stop_during_starting_unreachable ......... O6i
- cpo_o6j_control_start_failure_after_running[2] ... O6j (CPO-D4 injection point)
- cpo_o6k_count_and_slot_released_exactly_once ..... CPO-D2 exactly-once release
O3, O4, O5, O6h, O7 and E1 are in test_vbc_ops_postgres.py.
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import socket
import stat
import sys
import time
import uuid
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import b2_support as s  # noqa: E402
import el4_support as e4  # noqa: E402
import pytest  # noqa: E402
import test_vbc_wire_postgres as w  # noqa: E402
import vbc_cpo_support as c  # noqa: E402

from haloflow.m05 import vbc_control as vc  # noqa: E402
from haloflow.m05 import vbc_ops as vo  # noqa: E402

pytestmark = pytest.mark.postgres

# the CP-R fixtures, reused unchanged (per-row disposable cluster with bounded child teardown;
# seam reset; haloflow loggers enabled)
pg = w.pg
_seams_reset = w._seams_reset
_haloflow_loggers_enabled = w._haloflow_loggers_enabled
cpo_retained = c.cpo_retained


def test_cpo_p0_harness_child_selected_and_seams_live(pg: s.PgCluster, tmp_path: Path) -> None:
    """CPO-D1 retest: the CP-O child (not the CP-R script) runs the real vbc_serve from THIS
    worktree; CP-O hook observations carry monotonic stamps and the live counter; the
    synchronous fault block holds the loop at its hook and releases it; the thread-injected
    loop block holds a RUNNING server and releases it; the CLI interpreter imports this
    worktree. No CP-O behaviour is exercised (passes at red)."""
    inst = w.vbc_install(pg, tmp_path)
    env = w.vbc_env(inst, tmp_path)
    t_launch = time.monotonic()
    sv = c.cpo_serve(env, tmp_path, "p0", cpo={"fault_block": "b3.start.pool",
                                               "loop_block": True})
    origins = c.assert_child_origin(sv)
    assert origins["haloflow"].endswith(os.path.join("haloflow", "__init__.py")), origins
    # the synchronous fault block holds start at b3.start.pool (CP-R's callback still runs)
    enter = c.wait_event(sv, "faultblock.enter", 120)
    assert enter.mono > t_launch
    time.sleep(1.0)
    assert c.first(sv, "faultblock.exit") is None
    # the CP-O block runs before CP-R's callback: CP-R's wall-clock trace has the previous
    # point, not yet this one, and gains it once released (CP-R's callback is kept and called)
    assert "b3.start.a1" in sv.trace() and "b3.start.pool" not in sv.trace(), sv.trace()
    assert not w.port_open(sv.port)
    (sv.bar / "unblock").touch()
    c.wait_event(sv, "faultblock.exit", 30)
    sv.running()
    assert "b3.start.pool" in sv.trace(), sv.trace()
    hooks = [e for e in c.mtrace(sv) if e.name.startswith("hook b3.start.")]
    assert [e.name for e in hooks][:2] == ["hook b3.start.a0", "hook b3.start.lease"], hooks
    assert all(hooks[i].mono <= hooks[i + 1].mono for i in range(len(hooks) - 1))
    assert c.first(sv, "child.main") is not None
    # the loop block holds a RUNNING server: the port accepts (kernel backlog) but nothing is
    # served; released, it serves again
    (sv.bar / "unblock").unlink()
    (sv.bar / "block").touch()
    c.wait_event(sv, "loopblock.enter", 30)
    box: dict[str, object] = {}
    th = w.bg_post(box, "r", sv.port, w.message("status-update", "call-p0", status="queued"))
    time.sleep(1.5)
    assert "r" not in box, box
    (sv.bar / "unblock").touch()
    c.wait_event(sv, "loopblock.exit", 30)
    th.join(30)
    assert "r" in box, box
    # the CLI interpreter is bound to this worktree
    c.cli_origin(env)
    w.signal_stop(sv)
    hook_stop = [e for e in c.mtrace(sv) if e.name == "hook b3.stop.http"]
    assert hook_stop and hook_stop[0].info.get("counter") == 0, hook_stop


def test_cpo_p1_statement_log_positive_control(pg: s.PgCluster) -> None:
    """CPO-D3 preflight: row-local log_statement=all with the application-name prefix is live on
    this disposable cluster (a marker statement under a known application_name is found), and an
    unmatched application filter finds nothing."""
    log = c.StatementLog(pg)
    assert log.statements("cpo-log-probe", log.marker), log.lines()[-20:]
    assert log.statements("cpo-log-other", log.marker) == []


# ===================================================================================== shared

def _exited(sv: w.Serve, timeout: float = 120) -> int:
    return sv.wait(timeout)


def _start_failed(sv: w.Serve, inst: Any) -> None:
    """CONTROL_START_FAILED after RUNNING (plan 1.3 "Failed start"): the child exits non-zero
    naming the code, the lifecycle stopped (its stop hooks ran), nothing left: lock free and
    cleared, K_V takeable, no named backend, port closed."""
    rc = _exited(sv)
    assert rc != 0, (rc, sv.out()[-2000:])
    assert vc.CONTROL_START_FAILED in sv.out(), sv.out()[-2000:]
    assert "b3.start.watcher" in sv.trace() and "b3.stop.lease" in sv.trace(), sv.trace()
    assert w.lock_content(sv.rd) is None and w.lock_free(sv.rd)
    assert w.k_v_free(inst)
    assert w.named_backends(inst) == [], w.named_backends(inst)
    assert not w.port_open(sv.port)


def _no_command_taken(sv: w.Serve) -> None:
    """No admission and no command task was ever recorded (a refusal takes no count)."""
    names = {e.name for e in c.mtrace(sv)}
    assert not {"ctl.admission", "ctl.cmd.create", "ctl.cmd.done"} & names, sorted(names)


# ======================================================================================== O1

def test_cpo_o1_non_socket_path_refused_and_kept(pg: s.PgCluster, tmp_path: Path) -> None:
    """O1 non-socket path (plan 6 "an existing path is unlinked only ... if it is a uid-owned
    socket"; Codex CPO-D4 "retain its inode/content"). A regular file already at
    `<run dir>/vbc-control.sock` at launch: CONTROL_START_FAILED after RUNNING, and the file is
    the same object afterwards (inode, mode and bytes)."""
    inst = w.vbc_install(pg, tmp_path)
    env = w.vbc_env(inst, tmp_path)
    keep = c.socket_path(Path(env["VBC_RUN_DIR"]))
    keep.write_bytes(b"cpo-o1-not-a-socket\n")
    before = os.lstat(keep)
    sv = c.cpo_serve(env, tmp_path, "a")
    c.assert_child_origin(sv)
    w.until(lambda: sv.proc.poll() is not None or w.port_open(sv.port), 180, "exit or listener")
    assert sv.proc.poll() is not None, ("the server runs beside a non-socket control path",
                                       sv.out()[-1500:])
    _start_failed(sv, inst)
    after = os.lstat(keep)
    assert (after.st_ino, after.st_mode, after.st_size) == \
        (before.st_ino, before.st_mode, before.st_size)
    assert keep.read_bytes() == b"cpo-o1-not-a-socket\n"


@pytest.mark.parametrize("variant", ["owner_mismatch", "owner_match_control"])
def test_cpo_o1_run_dir_owner_injected(pg: s.PgCluster, tmp_path: Path,
                                       monkeypatch: pytest.MonkeyPatch,
                                       capsys: pytest.CaptureFixture[str], variant: str) -> None:
    """O1 owner (Codex CPO-D4). INJECTED ownership input, branch-level evidence only (not a real
    different-uid filesystem test): `os.lstat` of the run dir, the input of the ownership check
    (vbc_runtime._run_dir), returns the real stat result with ONLY `st_uid` changed to another
    uid; every other path and field is real. `main()` in process with the W1 connect recorder:
    VBC_RUN_DIR_INVALID, exit 2, zero connect attempts, no lock content. Control (same row, same
    wrapper returning the unchanged stat): the wrapper saw the run dir, the start connects and
    drains. Passes at red (CP-R behaviour), recorded as such."""
    vbc_serve = w._m("haloflow.m05.vbc_serve")
    vbc_runtime = w._m("haloflow.m05.vbc_runtime")
    inst = w.vbc_install(pg, tmp_path)
    env = w.vbc_env(inst, tmp_path)
    rd = env["VBC_RUN_DIR"]
    real_lstat = os.lstat
    seen: list[str] = []

    def lstat(path: Any, *a: Any, **k: Any) -> os.stat_result:
        st = real_lstat(path, *a, **k)
        if os.fspath(path) != rd:
            return st
        seen.append(rd)
        if variant == "owner_match_control":
            return st
        fields = list(st)
        fields[4] = os.geteuid() + 1                 # st_uid only
        return os.stat_result(fields)

    box: dict[str, Any] = {}
    capsys.readouterr()
    rec = w.Recorder(monkeypatch)
    monkeypatch.setattr(vbc_runtime.os, "lstat", lstat)
    rc = vbc_serve.main(["--port", str(w.free_port())], environ=env,
                        serve=w.lifespan_serve(box))
    events = list(rec.events)
    monkeypatch.undo()
    err = capsys.readouterr().err
    assert seen and seen[0] == rd, seen                       # the injected input was consulted
    if variant == "owner_mismatch":
        assert events == [], events
        assert rc == w.REFUSED_EXIT, (rc, err[-1000:])
        assert err.splitlines() == ["vbc_serve: refused: VBC_RUN_DIR_INVALID"], err[-1000:]
        assert "served" not in box
        assert w.lock_content(Path(rd)) is None
        assert w.named_backends(inst) == []
        return
    assert rc == 0, (rc, err[-1000:])
    assert {"psycopg.connect", "psycopg.AsyncConnection.connect"} & set(events), events
    assert box["lifecycle_state"] == "RUNNING", box
    assert w.lock_content(Path(rd)) is None and w.lock_free(Path(rd))


def _dead_socket(path: Path) -> None:
    """A uid-owned AF_UNIX socket file, mode 0600, nobody listening (a crashed server's
    leftover); a connect to it is refused."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sk:
        sk.bind(str(path))
    os.chmod(path, 0o600)
    assert stat.S_ISSOCK(os.lstat(path).st_mode) and not _connects(path)


def _connects(path: Path) -> bool:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sk:
        sk.settimeout(2)
        try:
            sk.connect(str(path))
        except OSError:
            return False
        return True


def _live_socket(sv: w.Serve, timeout: float = 15) -> Path:
    """The control socket path accepts connections (a live listener, not a dead leftover)."""
    p = c.socket_path(sv.rd)
    with contextlib.suppress(AssertionError):
        w.until(lambda: _connects(p) or sv.proc.poll() is not None, timeout, "live socket")
    assert _connects(p), ("no live control socket while RUNNING (a stale socket was not taken"
                          " over)", sv.proc.poll(), sv.out()[-1500:])
    return p


def test_cpo_o1_stale_lock_and_stale_socket_taken_over(pg: s.PgCluster, tmp_path: Path) -> None:
    """O1 stale lock (Codex CPO-R3: no inode-allocation dependence). Lock content of a dead
    lifespan and no holder, plus a stale uid-owned 0600 socket nobody listens on (connect
    refused). The start takes both over: new lock content (this pid and lifespan); the path now
    accepts connections, is the uid's AF_UNIX socket with mode 0600, and its status names THIS
    lifespan; an ordinary stop then clears both. (Same-row control of the injected other-owner
    row below.)"""
    inst = w.vbc_install(pg, tmp_path)
    env = w.vbc_env(inst, tmp_path)
    rd = Path(env["VBC_RUN_DIR"])
    (rd / w.LOCK).write_text(json.dumps({"lifespan": "dead", "pid": 1, "mode": "normal"}))
    os.chmod(rd / w.LOCK, 0o600)
    _dead_socket(c.socket_path(rd))
    sv = c.cpo_serve(env, tmp_path, "a")
    c.assert_child_origin(sv)
    la = sv.running()
    content = w.lock_content(rd)
    assert content is not None and content["lifespan"] == la != "dead", content
    assert content["pid"] == sv.proc.pid, content
    sock = _live_socket(sv)
    c.assert_socket_authority(sock)
    assert c.status(sock) == {"state": "RUNNING", "mode": "normal", "lifespan": la}
    run = c.ops_cli(env, "stop")
    assert run.rc == 0 and run.json_line()["result"] == "STOPPED", c.cli_msg(run)
    assert _exited(sv) == 0
    assert not c.socket_path(rd).exists() and w.lock_content(rd) is None


def test_cpo_o1_stale_socket_other_owner_injected_kept(pg: s.PgCluster, tmp_path: Path) -> None:
    """O1 socket owner (Codex CPO-R3), INJECTED ownership input (branch-level evidence, not a
    real different-uid object): the same stale dead socket as the row above, but the child's
    `os.lstat` of the socket path reports another uid. The host must not unlink it:
    CONTROL_START_FAILED after RUNNING, the lifecycle stopped, nothing left, and the socket
    object is still there (same inode, still a socket). The row above is the matching-owner
    control (takeover)."""
    inst = w.vbc_install(pg, tmp_path)
    env = w.vbc_env(inst, tmp_path)
    rd = Path(env["VBC_RUN_DIR"])
    path = c.socket_path(rd)
    _dead_socket(path)
    ino = os.lstat(path).st_ino
    sv = c.cpo_serve(env, tmp_path, "a", cpo={"socket_owner_inject": True})
    c.assert_child_origin(sv)
    with contextlib.suppress(AssertionError):
        w.until(lambda: sv.proc.poll() is not None, 180, "exit")
    assert sv.proc.poll() is not None, ("the server runs although the socket path holds another"
                                       " uid's socket", sv.out()[-1500:])
    assert c.first(sv, "inject.socket_lstat") is not None      # the injected input was read
    _start_failed(sv, inst)
    st = os.lstat(path)
    assert stat.S_ISSOCK(st.st_mode) and st.st_ino == ino, (oct(st.st_mode), st.st_ino, ino)


def test_cpo_o1_socket_mode_owner_under_permissive_umask(pg: s.PgCluster,
                                                         tmp_path: Path) -> None:
    """O1 socket authority (Codex CPO-R3): the child inherits umask 0o000; the live control
    socket is still the effective uid's AF_UNIX socket with mode exactly 0600 (created under
    umask 0177), and it answers status."""
    inst = w.vbc_install(pg, tmp_path)
    b = c.boot(inst, tmp_path, umask=0o000)
    c.assert_socket_authority(b.sock)
    assert c.status(b.sock)["state"] == "RUNNING"
    w.signal_stop(b.sv)


def test_cpo_o1_competing_starts_loser_keeps_winner_socket(pg: s.PgCluster,
                                                          tmp_path: Path) -> None:
    """O1 concurrent starts (Codex CPO-D4 socket-ownership witness). Two children on one run
    dir are released by one gate file before `plan_launch`: exactly one runs, the other prints
    `vbc_serve: refused: VBC_ALREADY_RUNNING` and exits 2. Then, with the winner's socket live,
    a third start on the same run dir is refused the same way and the winner's socket is the
    same object (inode) and still answers status: the loser never removed or replaced it."""
    inst = w.vbc_install(pg, tmp_path)
    env = w.vbc_env(inst, tmp_path)
    gate = tmp_path / "start-gate"
    a = c.cpo_serve(env, tmp_path, "a", cpo={"start_gate": str(gate)})
    b2 = c.cpo_serve(env, tmp_path, "b", cpo={"start_gate": str(gate)})
    c.assert_child_origin(a)
    c.assert_child_origin(b2)
    c.wait_event(a, "startgate.enter", 120)
    c.wait_event(b2, "startgate.enter", 120)
    gate.touch()
    w.until(lambda: a.proc.poll() is not None or b2.proc.poll() is not None, 120, "one loser")
    loser, winner = (a, b2) if a.proc.poll() is not None else (b2, a)
    assert loser.wait() == w.REFUSED_EXIT, loser.out()[-1500:]
    assert "vbc_serve: refused: VBC_ALREADY_RUNNING" in loser.out(), loser.out()[-1500:]
    winner.running()
    sock = c.socket_ready(winner)
    ino = os.lstat(sock).st_ino
    third = c.cpo_serve(env, tmp_path, "c")
    c.assert_child_origin(third)
    assert third.wait() == w.REFUSED_EXIT, third.out()[-1500:]
    assert "vbc_serve: refused: VBC_ALREADY_RUNNING" in third.out(), third.out()[-1500:]
    assert os.lstat(sock).st_ino == ino
    assert c.status(sock)["state"] == "RUNNING"
    run = c.ops_cli(env, "stop")
    assert run.rc == 0 and run.json_line()["result"] == "STOPPED", c.cli_msg(run)
    assert _exited(winner) == 0


# ======================================================================================== O2

_PAD_STATUS = b'{"cmd":"status"'
_STATUS_1024 = _PAD_STATUS + b" " * (1024 - len(_PAD_STATUS) - 2) + b"}\n"
_STATUS_1025 = _PAD_STATUS + b" " * (1025 - len(_PAD_STATUS) - 2) + b"}\n"
assert len(_STATUS_1024) == 1024 and len(_STATUS_1025) == 1025

# (id, mode, exact bytes, expected error code). Plan O2: unknown cmd, extra key, duplicate key,
# wrong type, 1025 bytes, invalid UTF-8, `release book_hold`, controlled commands in normal mode;
# plus missing key and non-object (exact keys and types).
O2_CASES: list[tuple[str, str, bytes, str]] = []
for _mode in ("normal", "controlled"):
    O2_CASES += [
        (f"{_mode}-unknown-cmd", _mode, b'{"cmd":"launch"}\n', vc.UNKNOWN_CMD),
        (f"{_mode}-status-extra-key", _mode, b'{"cmd":"status","x":1}\n', vc.MALFORMED),
        (f"{_mode}-stop-extra-key", _mode, b'{"cmd":"stop","force":true}\n', vc.MALFORMED),
        (f"{_mode}-duplicate-key", _mode, b'{"cmd":"status","cmd":"status"}\n', vc.MALFORMED),
        (f"{_mode}-cmd-wrong-type", _mode, b'{"cmd":1}\n', vc.MALFORMED),
        (f"{_mode}-not-an-object", _mode, b'["status"]\n', vc.MALFORMED),
        (f"{_mode}-not-json", _mode, b'{"cmd":status}\n', vc.MALFORMED),
        (f"{_mode}-1025-bytes", _mode, _STATUS_1025, vc.TOO_LARGE),
        (f"{_mode}-invalid-utf8", _mode, b'{"cmd":"st\xffatus"}\n', vc.MALFORMED),
    ]
O2_CASES += [
    ("normal-arm_a7", "normal", b'{"cmd":"arm_a7"}\n', vc.UNKNOWN_CMD),
    ("normal-arm_a6b", "normal", b'{"cmd":"arm_a6b","call_id":"c-1"}\n', vc.UNKNOWN_CMD),
    ("normal-release", "normal", b'{"cmd":"release","latch":"attribution_hold"}\n',
     vc.UNKNOWN_CMD),
    ("normal-reconcile", "normal",
     b'{"cmd":"reconcile","op_id":"00000000-0000-4000-8000-000000000001",'
     b'"probe_record_id":"p-1"}\n', vc.UNKNOWN_CMD),
    ("normal-release-book_hold", "normal", b'{"cmd":"release","latch":"book_hold"}\n',
     vc.UNKNOWN_CMD),
    ("controlled-release-book_hold", "controlled", b'{"cmd":"release","latch":"book_hold"}\n',
     vc.MALFORMED),
    ("controlled-arm_a7-extra-key", "controlled", b'{"cmd":"arm_a7","x":1}\n', vc.MALFORMED),
    ("controlled-arm_a7-duplicate-key", "controlled", b'{"cmd":"arm_a7","cmd":"arm_a7"}\n',
     vc.MALFORMED),
    ("controlled-arm_a6b-missing-key", "controlled", b'{"cmd":"arm_a6b"}\n', vc.MALFORMED),
    ("controlled-arm_a6b-wrong-type", "controlled", b'{"cmd":"arm_a6b","call_id":7}\n',
     vc.MALFORMED),
    ("controlled-reconcile-wrong-type", "controlled",
     b'{"cmd":"reconcile","op_id":"00000000-0000-4000-8000-000000000001",'
     b'"probe_record_id":null}\n', vc.MALFORMED),
    ("controlled-release-extra-key", "controlled",
     b'{"cmd":"release","latch":"attribution_hold","x":1}\n', vc.MALFORMED),
]


@pytest.mark.parametrize(("mode", "data", "code"), [x[1:] for x in O2_CASES],
                         ids=[x[0] for x in O2_CASES])
def test_cpo_o2_refused_without_effect(pg: s.PgCluster, tmp_path: Path, mode: str, data: bytes,
                                       code: str) -> None:
    """O2 per input (Codex CPO-D5: both modes, exact bytes, reply and no-effect witnesses). The
    exact bytes on a fresh connection get exactly `{"error": <code>}`; then the database rows
    a command could change are unchanged, the staged state (controlled mode: the status
    latches) is unchanged, no admission or command task was recorded, and the server still
    answers status with the same state."""
    inst = w.vbc_install(pg, tmp_path)
    b = c.boot(inst, tmp_path, controlled=mode == "controlled")
    before_status = c.status(b.sock)
    assert before_status["mode"] == mode, before_status
    snap = c.snapshot(inst)
    assert c.req(b.sock, data) == {"error": code}
    assert c.snapshot(inst) == snap
    assert c.status(b.sock) == before_status
    if mode == "controlled":
        assert before_status["latches"] == c.IDLE_LATCHES, before_status
    _no_command_taken(b.sv)
    w.signal_stop(b.sv)


@pytest.mark.parametrize("mode", ["normal", "controlled"])
def test_cpo_o2_size_boundary_and_read_deadline(pg: s.PgCluster, tmp_path: Path,
                                                mode: str) -> None:
    """O2 boundaries: a valid status padded with JSON whitespace to exactly 1024 bytes
    (newline included) is answered; the same request without its newline, connection left open,
    gets `{"error":"READ_TIMEOUT"}` after the 5 s read deadline (monotonic window 5 s to 7 s)
    and the connection is closed; no admission or command task; still RUNNING."""
    inst = w.vbc_install(pg, tmp_path)
    b = c.boot(inst, tmp_path, controlled=mode == "controlled")
    assert c.req(b.sock, _STATUS_1024)["state"] == "RUNNING"
    t0 = time.monotonic()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sk:
        sk.settimeout(15)
        sk.connect(str(b.sock))
        sk.sendall(b'{"cmd":"status"}')
        got = b""
        while True:
            chunk = sk.recv(4096)
            if not chunk:
                break
            got += chunk
    waited = time.monotonic() - t0
    assert c.reply_of(got) == {"error": vc.READ_TIMEOUT}, got
    assert vc.READ_DEADLINE_S <= waited < vc.READ_DEADLINE_S + 2, waited
    _no_command_taken(b.sv)
    assert c.status(b.sock)["state"] == "RUNNING"
    w.signal_stop(b.sv)


def test_cpo_o2_mode_acceptance_normal(pg: s.PgCluster, tmp_path: Path) -> None:
    """O2 per-mode acceptance, normal mode: status is exactly
    `{"state":"RUNNING","mode":"normal","lifespan":<L>}` (no latches key); stop is exactly
    `{"stopping":true}` and the server drains with the OPERATOR_STOP line, exit 0."""
    inst = w.vbc_install(pg, tmp_path)
    b = c.boot(inst, tmp_path)
    assert c.status(b.sock) == {"state": "RUNNING", "mode": "normal", "lifespan": b.lifespan}
    assert c.req(b.sock, {"cmd": "stop"}) == {"stopping": True}
    assert _exited(b.sv) == 0, b.sv.out()[-2000:]
    assert b.sv.last_line() == c.OPERATOR_LINE, b.sv.out()[-2000:]
    w.stopped_cleanly(inst, b.sv)


def test_cpo_o2_mode_acceptance_controlled(pg: s.PgCluster, tmp_path: Path) -> None:
    """O2 per-mode acceptance, controlled mode, each reply and staged state at its own step:
    status with idle latches; arm_a7 -> armed, again -> ALREADY_ARMED (latches unchanged);
    release while not closed -> NOT_CLOSED; arm_a6b -> armed with the call id, again ->
    HOLD_PENDING; reconcile of an unknown op -> UNKNOWN with no reconciliation row."""
    inst = w.vbc_install(pg, tmp_path)
    b = c.boot(inst, tmp_path, controlled=True)
    assert c.status(b.sock) == {"state": "RUNNING", "mode": "controlled",
                                "lifespan": b.lifespan, "latches": c.IDLE_LATCHES}
    assert c.req(b.sock, {"cmd": "arm_a7"}) == {"armed": vc.ATTRIBUTION_LATCH}
    armed = {**c.IDLE_LATCHES, "a7_armed": True}
    assert c.latches(b.sock) == armed
    assert c.req(b.sock, {"cmd": "arm_a7"}) == {"error": vc.ALREADY_ARMED}
    assert c.latches(b.sock) == armed
    assert c.req(b.sock, {"cmd": "release", "latch": vc.ATTRIBUTION_LATCH}) == \
        {"error": vc.NOT_CLOSED}
    assert c.latches(b.sock) == armed
    assert c.req(b.sock, {"cmd": "arm_a6b", "call_id": "cpo-call-1"}) == \
        {"armed": "book_hold", "call_id": "cpo-call-1"}
    assert c.latches(b.sock) == {**armed, "a6b_pending": True}
    assert c.req(b.sock, {"cmd": "arm_a6b", "call_id": "cpo-call-2"}) == \
        {"error": vc.HOLD_PENDING}
    assert c.req(b.sock, {"cmd": "reconcile", "op_id": str(uuid.uuid4()),
                          "probe_record_id": "cpo-p-1"}) == {"result": "UNKNOWN"}
    assert c.reconciliations(inst) == []
    w.signal_stop(b.sv)


def test_cpo_o2_effectful_after_d0_is_stopping(pg: s.PgCluster, tmp_path: Path) -> None:
    """O2 effectful after D0 (Codex CPO-D5 deterministic D0-to-D2 barrier). Controlled mode,
    the `close.before_acceptance` pause armed. A stop is accepted (`{"stopping":true}`); D2 is
    held at the pause, so acceptance is still open: arm_a7, release and reconcile each get
    STOPPING (admission traced STOPPING, before `acceptance.closed`), the latches and the
    database are unchanged, a second stop is `{"stopping":true}` again and status says
    STOPPING. The pause is then released (not cancelled by VoiceStop's grace: a timing failure
    of the harness is reported as such) and the server drains, exit 0, OPERATOR_STOP."""
    inst = w.vbc_install(pg, tmp_path)
    b = c.boot(inst, tmp_path, controlled=True, cpo={"cpause": ["close.before_acceptance"]})
    snap = c.snapshot(inst)
    assert c.req(b.sock, {"cmd": "stop"}) == {"stopping": True}
    c.wait_event(b.sv, "cpause-close.before_acceptance#1", 30)
    for cmd in ({"cmd": "arm_a7"}, {"cmd": "release", "latch": vc.ATTRIBUTION_LATCH},
                {"cmd": "reconcile", "op_id": str(uuid.uuid4()), "probe_record_id": "p"}):
        assert c.req(b.sock, cmd) == {"error": vc.STOPPING}, cmd
    assert c.req(b.sock, {"cmd": "stop"}) == {"stopping": True}
    st = c.status(b.sock)
    assert st["state"] == "STOPPING" and st["latches"] == c.IDLE_LATCHES, st
    b.sv.go("cpause-close.before_acceptance#1")
    rc = _exited(b.sv)
    assert c.first(b.sv, "cpause-close.before_acceptance#1 cancelled") is None, \
        "HARNESS TIMING: the D2 barrier was cancelled by VoiceStop's grace before release"
    assert c.first(b.sv, "cpause-close.before_acceptance#1.released") is not None
    adm = c.events(b.sv, "ctl.admission")
    assert [e.info.get("outcome") for e in adm] == [vc.STOPPING] * 3, adm
    closed = c.wait_event(b.sv, "ctl.acceptance.closed", 5)
    assert all(e.mono < closed.mono for e in adm), (adm, closed)
    assert not {"ctl.cmd.create"} & {e.name for e in c.mtrace(b.sv)}
    assert c.snapshot(inst) == snap
    assert rc == 0 and b.sv.last_line() == c.OPERATOR_LINE, b.sv.out()[-2000:]
    w.stopped_cleanly(inst, b.sv)


# ======================================================================================= O6a

def test_cpo_o6a_idle_stop(pg: s.PgCluster, tmp_path: Path) -> None:
    """O6a. Idle server, `vbc_ops stop`: STOPPED, reply "stopping", exit 0; the server exits 0
    (waitpid) with the OPERATOR_STOP line; the listener refuses, the socket and the lock content
    are gone, the lock is free, a probe session takes K_V, no named backend."""
    inst = w.vbc_install(pg, tmp_path)
    b = c.boot(inst, tmp_path)
    run = c.ops_cli(b.env, "stop")
    assert run.rc == vo.EXIT_STOPPED, c.cli_msg(run)
    out = run.json_line()
    assert (out["result"], out["reply"]) == ("STOPPED", "stopping"), out
    c.check_stop_success_bound(run)                  # CPO-R2: 75 s overall, true elapsed
    assert _exited(b.sv) == 0, b.sv.out()[-2000:]
    assert b.sv.last_line() == c.OPERATOR_LINE, b.sv.out()[-2000:]
    assert not b.sock.exists()
    w.stopped_cleanly(inst, b.sv)


# ======================================================================================= O6b

def _ctl_app(b: c.Booted) -> str:
    return f"{w.APP}/v{b.lifespan}/ctl"


def _held_reconcile(b: c.Booted) -> tuple[str, str, c.BgCli, list[str]]:
    """A7 op (O3 steps), then client 1 `vbc_ops reconcile` held at `reconcile.between_ops`
    after op 1 (read_canonical) with the count held. Returns (op, probe, client 1, item rows)."""
    op, _call = c.a7_unresolved(b)
    items = [r[2] for r in c.items_of(b.inst, op)]
    probe = f"cpo-probe-{uuid.uuid4().hex[:8]}"
    p1 = c.ops_cli_bg(b.env, "reconcile", "--op-id", op, "--probe-record-id", probe)
    held = c.wait_event(b.sv, "cpause-reconcile.between_ops#1", 60)
    assert held.info.get("counter") == 1, held
    gws = [(e.name, e.info.get("gateway")) for e in c.mtrace(b.sv) if e.name.startswith("gw.")]
    assert ("gw.done", "m05_vbc_read_canonical") in gws, gws
    assert ("gw.issue", "m05_vbc_reconcile") not in gws, gws
    return op, probe, p1, items


def _reader_done(sv: w.Serve, cmd: str) -> c.Event:
    """The (last) TRACE conn.reader_done of the connection that read `cmd`."""
    found = [e for e in c.events(sv, "ctl.conn.reader_done") if e.info.get("cmd") == cmd]
    assert found, c.events(sv, "ctl.conn.reader_done")
    return found[-1]


def _task_of(sv: w.Serve, cmd: str) -> int:
    """The connection task that read `cmd` (TRACE conn.reader_done)."""
    return int(_reader_done(sv, cmd).info["task"])


def _conn_closed(sv: w.Serve, task: int, *, after: float) -> c.Event | None:
    """CP-O amendment A-O5: `task` is `id()` of the asyncio task (contract), unique only among
    live tasks, so successive connections can carry the same value (row 48 of the 55ec17f run:
    four connections, one id). The close of THIS connection is the first `conn.close` of `task`
    at or after `after` (its own conn.open / conn.reader_done)."""
    found = [e for e in c.events(sv, "ctl.conn.close")
             if e.info.get("task") == task and e.mono >= after]
    return found[0] if found else None


def _release_after_d3(b: c.Booted, tag: str) -> tuple[c.Event, c.Event, c.Event]:
    """Wait for D3 (`hook b3.stop.http`, counter 1), release `tag` at D3 + 4 s; returns
    (producers hook, D3 hook, release event) with the monotonic timing of Codex CPO-D2."""
    d3 = c.wait_event(b.sv, "hook b3.stop.http", 60)
    assert d3.info.get("counter") == 1, d3
    producers = c.first(b.sv, "hook b3.stop.producers")
    assert producers is not None and producers.mono <= d3.mono, (producers, d3)
    time.sleep(max(0.0, d3.mono + 4 - time.monotonic()))
    b.sv.go(tag)
    rel = c.wait_event(b.sv, f"{tag}.released", 10)
    assert rel.mono > producers.mono + 2.0, (rel, producers)   # past VoiceStop's 2 s grace
    assert rel.mono < d3.mono + 10, (rel, d3)                   # inside the D3 window
    return producers, d3, rel


def _command_survived(b: c.Booted, rel: c.Event, op: str, probe: str,
                      items: list[str]) -> None:
    """The held reconcile ran to completion after the release: never cancelled, op 2 issued
    after the release with the count held (counter 1), D3 ended after the command's done
    callback (port hook, counter 0), no /ctl spawn after D6, the evidence row exists and the
    staff item is unchanged (OPEN)."""
    creates = [e for e in c.events(b.sv, "ctl.cmd.create") if e.info.get("cmd") == "reconcile"]
    assert len(creates) == 1, creates
    task = creates[0].info["task"]
    done = [e for e in c.events(b.sv, "ctl.cmd.done")     # A-O5: id() reuse; after its create
            if e.info.get("task") == task and e.mono >= creates[0].mono]
    assert len(done) == 1 and done[0].info.get("cancelled") is False \
        and done[0].info.get("outcome") == "ok", done
    assert c.first(b.sv, "cpause-reconcile.between_ops#1 cancelled") is None
    issue2 = [e for e in c.events(b.sv, "gw.issue")
              if e.info.get("gateway") == "m05_vbc_reconcile"]
    assert len(issue2) == 1 and issue2[0].mono > rel.mono, (issue2, rel)
    assert issue2[0].info.get("counter") == 1, issue2
    port = c.wait_event(b.sv, "hook b3.stop.port", 5)
    assert port.info.get("counter") == 0 and port.mono > done[0].mono, (port, done)
    quiesce = c.wait_event(b.sv, "hook b3.stop.quiesce", 5)
    late = [e for e in c.events(b.sv, "spawn ctl") if e.mono > quiesce.mono]
    assert late == [], late
    rows = c.reconciliations(b.inst)
    assert [(r[0], r[3]) for r in rows] == [(op, probe)], rows
    assert [r[2] for r in c.items_of(b.inst, op)] == items


def test_cpo_o6b1_stop_while_reconcile_held(pg: s.PgCluster, tmp_path: Path,
                                            request: pytest.FixtureRequest) -> None:
    """O6b1 (plan text; Codex CPO-D2 timing). Client 1 `vbc_ops reconcile` is held between
    read_canonical and reconcile. Client 2 `vbc_ops stop` (a separate process): the stop is
    accepted and its reply written while the hold is in force (stop connection closed before
    the release; client 2 reports reply "stopping"); the watchdog arms (`b3.stop.watcher`).
    Release at D3 + 4 s, i.e. after D2 start + 2 s and before D3 + 10 s (monotonic). The command
    is never cancelled, op 2 is issued with the counter 1, D3 ends at 0, no /ctl spawn after D6,
    client 1 receives LINKED, server exit 0, K_V free, client 2 STOPPED. Positive control of the
    O6b2 statement method: the same row-local statement log sees op 2 (m05_vbc_reconcile) from
    the /ctl application."""
    log = c.StatementLog(pg)
    log.retain_at_teardown(request, tmp_path)
    inst = w.vbc_install(pg, tmp_path)
    b = c.boot(inst, tmp_path, controlled=True, cpo={"cpause": ["reconcile.between_ops"]})
    op, probe, p1, items = _held_reconcile(b)
    # mutant "command inline": the command must be its own task, not the connection task
    [cmd_task] = [e.info["task"] for e in c.events(b.sv, "ctl.cmd.create")
                  if e.info.get("cmd") == "reconcile"]
    assert cmd_task != _task_of(b.sv, "reconcile"), "command runs inline in its connection"
    # mutant "command in voice.tasks": voice.tasks is the seven loops plus vbc_control_close
    assert sorted(b.sv.probe()["tasks"]) == sorted([*w.W7_LOOPS, "vbc_control_close"]), \
        "an effectful command is registered in voice.tasks"
    p2 = c.ops_cli_bg(b.env, "stop")
    acc = c.wait_event(b.sv, "ctl.stop.accepted", 30)
    watcher = c.wait_event(b.sv, "hook b3.stop.watcher", 30)
    assert watcher.mono >= acc.mono, (watcher, acc)
    stop_read = _reader_done(b.sv, "stop")
    stop_task = int(stop_read.info["task"])
    w.until(lambda: _conn_closed(b.sv, stop_task, after=stop_read.mono), 10,
            "stop reply written")
    _producers, _d3, rel = _release_after_d3(b, "cpause-reconcile.between_ops#1")
    closed = _conn_closed(b.sv, stop_task, after=stop_read.mono)
    assert closed is not None and closed.mono < rel.mono, (closed, rel)
    r1 = c.finish(p1)
    assert r1.rc == 0 and r1.json_line() == {"result": "LINKED"}, c.cli_msg(r1)
    assert _exited(b.sv) == 0, b.sv.out()[-2000:]
    assert b.sv.last_line() == c.OPERATOR_LINE, b.sv.out()[-2000:]
    r2 = c.finish(p2)
    assert r2.rc == 0, c.cli_msg(r2)
    assert (r2.json_line()["result"], r2.json_line()["reply"]) == ("STOPPED", "stopping"), r2
    _command_survived(b, rel, op, probe, items)
    assert log.statements(_ctl_app(b), "m05_vbc_read_canonical"), log.lines()[-40:]
    assert log.statements(_ctl_app(b), "m05_vbc_reconcile"), log.lines()[-40:]
    w.stopped_cleanly(inst, b.sv)


def test_cpo_o6b2_hold_never_released_is_terminal(pg: s.PgCluster, tmp_path: Path,
                                                  request: pytest.FixtureRequest) -> None:
    """O6b2 (Codex CPO-D3: two sources, no fallback). As O6b1, never released:
    `fatal: HTTP_NOT_DRAINED http`, exit 3, observed in [D3 + 10, D3 + 12] s (monotonic). Op 2
    never issued: (1) the row-local PostgreSQL statement log (log_statement=all, application
    name prefix, verified before the child starts; O6b1 is the positive control that the
    method sees op 2) shows the /ctl application's read_canonical and NO m05_vbc_reconcile;
    (2) the child's gateway trace has no reconcile issue. Client 2 STOPPED or
    STOPPED_UNCONFIRMED; client 1 gets no result. A restart shows no reconciliation row. The
    retained log digest is recorded by the packet."""
    log = c.StatementLog(pg)
    log.retain_at_teardown(request, tmp_path)
    inst = w.vbc_install(pg, tmp_path)
    b = c.boot(inst, tmp_path, controlled=True, cpo={"cpause": ["reconcile.between_ops"]})
    op, _probe, p1, _items = _held_reconcile(b)
    p2 = c.ops_cli_bg(b.env, "stop")
    c.wait_event(b.sv, "ctl.stop.accepted", 30)
    d3 = c.wait_event(b.sv, "hook b3.stop.http", 60)
    assert d3.info.get("counter") == 1, d3
    rc = _exited(b.sv, 60)
    exited = time.monotonic()
    assert rc == w.TERMINAL_EXIT, (rc, b.sv.out()[-2000:])
    assert "fatal: HTTP_NOT_DRAINED http" in b.sv.out(), b.sv.out()[-2000:]
    assert d3.mono + 10 <= exited <= d3.mono + 12, (exited - d3.mono)
    ctl = _ctl_app(b)
    reads = log.statements(ctl, "m05_vbc_read_canonical")
    assert reads, log.lines()[-60:]
    assert log.statements(ctl, "m05_vbc_reconcile") == [], log.statements(ctl,
                                                                          "m05_vbc_reconcile")
    gws = [e.info.get("gateway") for e in c.events(b.sv, "gw.issue")]
    assert "m05_vbc_reconcile" not in gws, gws
    r1 = c.finish(p1)
    assert r1.rc != 0 and "LINKED" not in r1.stdout, c.cli_msg(r1)
    r2 = c.finish(p2)
    assert r2.json_line()["result"] in ("STOPPED", "STOPPED_UNCONFIRMED"), c.cli_msg(r2)
    assert r2.rc in (vo.EXIT_STOPPED, vo.EXIT_STOPPED_UNCONFIRMED), c.cli_msg(r2)
    again = c.boot(inst, tmp_path, "restart", controlled=True, env=b.env)
    assert c.reconciliations(inst) == [], c.reconciliations(inst)
    assert [str(r[0]) for r in w.ops(inst)] == [op]   # A-O3: `w.ops` returns uuid.UUID
    w.signal_stop(again.sv)


@pytest.mark.parametrize("variant", ["client_sigkill", "server_cancel"])
def test_cpo_o6b3_disconnect_keeps_command_and_count(pg: s.PgCluster, tmp_path: Path,
                                                     variant: str) -> None:
    """O6b3 (Codex CPO-D2). As O6b1, but client 1's connection ends during the hold:
    `client_sigkill` kills the client process (real disconnect); `server_cancel` cancels the
    connection task from the server side (child seam) and requires TRACE to show that
    connection task ended (conn.close, cancelled) while the command stayed pending (no
    cmd.done) and counted (D3 hook counter 1 AFTER the connection ended). Then the stop, the
    release at D3 + 4 s, op 2 with the count held, the evidence row, clean drain, exit 0."""
    inst = w.vbc_install(pg, tmp_path)
    cpo: dict[str, Any] = {"cpause": ["reconcile.between_ops"]}
    if variant == "server_cancel":
        cpo["cancel_conn"] = True
    b = c.boot(inst, tmp_path, controlled=True, cpo=cpo)
    op, probe, p1, items = _held_reconcile(b)
    conn_read = _reader_done(b.sv, "reconcile")
    conn_task = int(conn_read.info["task"])
    if variant == "client_sigkill":
        p1.proc.kill()
        p1.proc.wait(10)
    else:
        (b.sv.bar / "cancel_conn").touch()
        c.wait_event(b.sv, "cancel_conn", 10)
        ended = w.until(lambda: _conn_closed(b.sv, conn_task, after=conn_read.mono), 10,
                        "connection task ended")
        assert ended.info.get("cancelled") is True, ended
        [create] = [e for e in c.events(b.sv, "ctl.cmd.create")
                    if e.info.get("cmd") == "reconcile"]
        cmd_task = create.info["task"]
        assert cmd_task != conn_task                  # the command is its own task
        assert [e for e in c.events(b.sv, "ctl.cmd.done")   # A-O5: only after its own create
                if e.info.get("task") == cmd_task
                and e.mono >= create.mono] == []      # still pending after the conn ended
    p2 = c.ops_cli_bg(b.env, "stop")
    c.wait_event(b.sv, "ctl.stop.accepted", 30)
    if variant == "server_cancel":
        ended = _conn_closed(b.sv, conn_task, after=conn_read.mono)
        d3 = c.wait_event(b.sv, "hook b3.stop.http", 60)
        assert ended is not None and ended.mono < d3.mono and d3.info.get("counter") == 1, \
            (ended, d3)
    _p, _d3, rel = _release_after_d3(b, "cpause-reconcile.between_ops#1")
    assert _exited(b.sv) == 0, b.sv.out()[-2000:]
    assert b.sv.last_line() == c.OPERATOR_LINE, b.sv.out()[-2000:]
    _command_survived(b, rel, op, probe, items)
    r2 = c.finish(p2)
    assert r2.rc == 0 and r2.json_line()["result"] == "STOPPED", c.cli_msg(r2)
    if variant == "server_cancel":
        c.finish(p1)
    w.stopped_cleanly(inst, b.sv)


def test_cpo_o6b4_partial_reader_cancelled_at_d2(pg: s.PgCluster, tmp_path: Path) -> None:
    """O6b4. A raw connection sends `{"cmd":` with no newline and stays open. `vbc_ops stop`
    is processed independently (STOPPED). The partial connection's task ends cancelled at D2
    (`acceptance.closed`, within 1 s after it) or at its own 5 s read deadline, whichever is
    first; it never reached a command (no reader_done for it, no admission at all); its client
    sees the connection closed; exit 0."""
    inst = w.vbc_install(pg, tmp_path)
    b = c.boot(inst, tmp_path)
    partial = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        partial.settimeout(15)
        partial.connect(str(b.sock))
        partial.sendall(b'{"cmd":')
        opened = w.until(lambda: c.events(b.sv, "ctl.conn.open"), 10, "partial conn open")[0]
        task = opened.info["task"]
        run = c.ops_cli(b.env, "stop")
        assert run.rc == 0 and run.json_line()["result"] == "STOPPED", c.cli_msg(run)
        tail = b""
        while True:
            chunk = partial.recv(4096)
            if not chunk:
                break
            tail += chunk
    finally:
        partial.close()
    assert _exited(b.sv) == 0, b.sv.out()[-2000:]
    closed = _conn_closed(b.sv, task, after=opened.mono)
    acc_closed = c.first(b.sv, "ctl.acceptance.closed")
    assert closed is not None and acc_closed is not None, (closed, acc_closed)
    assert closed.info.get("cancelled") is True, closed
    assert closed.mono <= min(acc_closed.mono + 1.0, opened.mono + vc.READ_DEADLINE_S + 1.0), \
        (closed, acc_closed, opened)
    assert all(e.info.get("task") != task for e in c.events(b.sv, "ctl.conn.reader_done")
               if opened.mono <= e.mono <= closed.mono)    # A-O5: this connection's span only
    assert c.events(b.sv, "ctl.admission") == []
    assert b'"stopping"' not in tail, tail
    w.stopped_cleanly(inst, b.sv)


def test_cpo_o6b5_busy_then_stopping_then_idempotent_stop(pg: s.PgCluster,
                                                          tmp_path: Path) -> None:
    """O6b5 (Codex CPO-D5 barrier). While reconcile is held: arm_a7 -> BUSY (admission BUSY with
    the counter 1 before and after, latches unchanged). A stop is accepted; D2 is held at
    `close.before_acceptance`, so acceptance is open: arm_a7 -> STOPPING (admission STOPPING
    before acceptance.closed), stop again -> `{"stopping":true}`. Release D2, then the reconcile
    at D3 + 4 s: LINKED, exit 0."""
    inst = w.vbc_install(pg, tmp_path)
    b = c.boot(inst, tmp_path, controlled=True,
               cpo={"cpause": ["reconcile.between_ops", "close.before_acceptance"]})
    op, probe, p1, items = _held_reconcile(b)
    assert c.req(b.sock, {"cmd": "arm_a7"}) == {"error": vc.BUSY}
    busy = [e for e in c.events(b.sv, "ctl.admission") if e.info.get("outcome") == vc.BUSY]
    assert len(busy) == 1 and busy[0].info.get("counter") == 1, busy
    assert c.latches(b.sock) == c.IDLE_LATCHES
    assert c.req(b.sock, {"cmd": "stop"}) == {"stopping": True}
    c.wait_event(b.sv, "cpause-close.before_acceptance#1", 30)
    assert c.req(b.sock, {"cmd": "arm_a7"}) == {"error": vc.STOPPING}
    assert c.req(b.sock, {"cmd": "stop"}) == {"stopping": True}
    b.sv.go("cpause-close.before_acceptance#1")
    stopping = [e for e in c.events(b.sv, "ctl.admission")
                if e.info.get("outcome") == vc.STOPPING]
    closed = c.wait_event(b.sv, "ctl.acceptance.closed", 10)
    assert len(stopping) == 1 and stopping[0].mono < closed.mono, (stopping, closed)
    assert c.first(b.sv, "cpause-close.before_acceptance#1 cancelled") is None, \
        "HARNESS TIMING: the D2 barrier was cancelled by VoiceStop's grace before release"
    _p, _d3, rel = _release_after_d3(b, "cpause-reconcile.between_ops#1")
    r1 = c.finish(p1)
    assert r1.rc == 0 and r1.json_line() == {"result": "LINKED"}, c.cli_msg(r1)
    assert _exited(b.sv) == 0, b.sv.out()[-2000:]
    _command_survived(b, rel, op, probe, items)
    assert len(c.events(b.sv, "ctl.stop.accepted")) == 2
    w.stopped_cleanly(inst, b.sv)


# ================================================================================== O6c/O6d

def _k_v_held_by(inst: Any, la: str) -> bool:
    return (f"{w.APP}/v{la}/kv", True) in w.k_v_holders(inst)


def _seeded_controlled(pg: s.PgCluster, tmp_path: Path, cpo: dict[str, Any]
                       ) -> tuple[c.Booted, str]:
    inst = w.vbc_install(pg, tmp_path)
    e4.first_start(inst, w.VOICE_VBC)
    op, _item, _sid = c.seed_unresolved(inst)
    return c.boot(inst, tmp_path, controlled=True, cpo=cpo), op


@pytest.mark.parametrize("outcome", ["terminal", "late_completion"])
def test_cpo_o6c_abandoned_ctl_op_holds_d6(pg: s.PgCluster, tmp_path: Path,
                                           outcome: str) -> None:
    """O6c (Codex CPO-D2 orthogonal predicate: a real abandoned /ctl op in ops.pending AFTER
    its command released the count). The first /ctl op (read_canonical of a seeded UNRESOLVED
    op) waits on a gate and swallows its first cancellation: OpSupervisor abandons it at
    CTL_OP_S, the command fails (`{"error":"FAILED"}`, cmd.done failed). At the stop, D3 sees
    counter 0 while ops.pending is 1; D6 (`hook b3.stop.quiesce`, pending 1) waits on it with
    K_V held (pg_locks: `<app>/v<L>/kv` granted). `terminal`: never released ->
    `fatal: POOL_NOT_QUIESCENT quiesce`, exit 3, K_V still held 1 s into D6.
    `late_completion`: released 0.5 s into D6 -> the op resumes and ends, then D7 (`b3.stop.
    lease`) after the resume, exit 0. K_V is never released while the op runs."""
    b, op = _seeded_controlled(pg, tmp_path, {"ctl_cancel_ignore": True})
    run = c.ops_cli(b.env, "reconcile", "--op-id", op, "--probe-record-id", "cpo-o6c")
    assert run.rc == vo.EXIT_REFUSED and run.json_line() == {"error": vc.FAILED}, c.cli_msg(run)
    ignored = c.wait_event(b.sv, "ctl.op.cancel_ignored", 5)
    assert ignored.info.get("abandoned") is True, ignored
    done = c.events(b.sv, "ctl.cmd.done")
    assert len(done) == 1 and done[0].info.get("outcome") == "failed", done
    p2 = c.ops_cli_bg(b.env, "stop")
    d3 = c.wait_event(b.sv, "hook b3.stop.http", 60)
    assert (d3.info.get("counter"), d3.info.get("pending")) == (0, 1), d3
    d6 = c.wait_event(b.sv, "hook b3.stop.quiesce", 60)
    assert d6.info.get("pending") == 1, d6
    time.sleep(0.3)
    assert b.sv.proc.poll() is None and _k_v_held_by(b.inst, b.lifespan), \
        w.k_v_holders(b.inst)
    if outcome == "terminal":
        time.sleep(max(0.0, d6.mono + 1.0 - time.monotonic()))
        assert b.sv.proc.poll() is None and _k_v_held_by(b.inst, b.lifespan)
        assert _exited(b.sv, 60) == w.TERMINAL_EXIT, b.sv.out()[-2000:]
        assert "fatal: POOL_NOT_QUIESCENT quiesce" in b.sv.out(), b.sv.out()[-2000:]
        assert c.first(b.sv, "hook b3.stop.lease") is None
    else:
        time.sleep(max(0.0, d6.mono + 0.5 - time.monotonic()))
        (b.sv.bar / "ctl.go").touch()
        resumed = c.wait_event(b.sv, "ctl.op.resumed", 10)
        assert _exited(b.sv, 60) == 0, b.sv.out()[-2000:]
        lease = c.wait_event(b.sv, "hook b3.stop.lease", 5)
        assert lease.mono > resumed.mono, (lease, resumed)
        w.stopped_cleanly(b.inst, b.sv)
    r2 = c.finish(p2)
    assert r2.json_line()["result"] in ("STOPPED", "STOPPED_UNCONFIRMED"), c.cli_msg(r2)
    assert w.k_v_free(b.inst)


@pytest.mark.parametrize("outcome", ["terminal", "late_completion"])
def test_cpo_o6d_late_ctl_backend_holds_d6(pg: s.PgCluster, tmp_path: Path,
                                           outcome: str) -> None:
    """O6d (Codex CPO-D2 orthogonal predicate: a real /ctl backend in pg_stat_activity AFTER
    the op completed and ops.pending is empty). The first /ctl connection's close is deferred
    (child seam) while the op itself completes: the reconcile of a seeded op returns UNKNOWN
    (0 matches), the command is done, and a backend named `<app>/v<L>/ctl` remains. At the
    stop: D3 counter 0, D6 pending 0 with that backend present (the wait reason is the backend,
    not an op), K_V held. `terminal`: never closed -> `fatal: POOL_NOT_QUIESCENT quiesce`, exit
    3. `late_completion`: closed 0.5 s into D6 -> D7 after the close, exit 0. A mutant without
    the /ctl owned suffix releases K_V while the backend exists (killed at the K_V assertion)."""
    b, op = _seeded_controlled(pg, tmp_path, {"ctl_close_hold": True})
    run = c.ops_cli(b.env, "reconcile", "--op-id", op, "--probe-record-id", "cpo-o6d")
    assert run.rc == 0 and run.json_line() == {"result": "UNKNOWN"}, c.cli_msg(run)
    c.wait_event(b.sv, "ctl.close.deferred", 5)
    assert _ctl_app(b) in w.named_backends(b.inst), w.named_backends(b.inst)
    p2 = c.ops_cli_bg(b.env, "stop")
    d3 = c.wait_event(b.sv, "hook b3.stop.http", 60)
    assert d3.info.get("counter") == 0, d3
    d6 = c.wait_event(b.sv, "hook b3.stop.quiesce", 60)
    assert d6.info.get("pending") == 0, d6
    time.sleep(0.3)
    assert _ctl_app(b) in w.named_backends(b.inst), w.named_backends(b.inst)
    assert b.sv.proc.poll() is None and _k_v_held_by(b.inst, b.lifespan), \
        w.k_v_holders(b.inst)
    if outcome == "terminal":
        assert _exited(b.sv, 60) == w.TERMINAL_EXIT, b.sv.out()[-2000:]
        assert "fatal: POOL_NOT_QUIESCENT quiesce" in b.sv.out(), b.sv.out()[-2000:]
        assert c.first(b.sv, "hook b3.stop.lease") is None
    else:
        time.sleep(max(0.0, d6.mono + 0.5 - time.monotonic()))
        (b.sv.bar / "ctl_close.go").touch()
        released = c.wait_event(b.sv, "ctl.close.released", 10)
        assert _exited(b.sv, 60) == 0, b.sv.out()[-2000:]
        lease = c.wait_event(b.sv, "hook b3.stop.lease", 5)
        assert lease.mono > released.mono, (lease, released)
        w.stopped_cleanly(b.inst, b.sv)
    r2 = c.finish(p2)
    assert r2.json_line()["result"] in ("STOPPED", "STOPPED_UNCONFIRMED"), c.cli_msg(r2)
    w.until(lambda: w.k_v_free(b.inst), 30, "K_V free after exit")


# ================================================================================== O6e-O6g

WATCHDOG_AT_S = 55.0  # plan 1.4: T_drain 54 + 1 after request_stop (pinned independently)
TIMER_SLACK_S = 0.05  # request_stop precedes the traced acceptance by at most this


def test_cpo_p2_armed_wedge_mechanism_watchdog(pg: s.PgCluster, tmp_path: Path) -> None:
    """CPO-R1 preflight, independent of the (missing) control host. The CP-O child's in-place
    block (`block_on`) at the FIRST stop hook, `b3.stop.watcher`: a SIGTERM stop is requested
    (watchdog armed), the coordinator blocks the loop synchronously at its first step, so the
    drain is pending (no later stop hook) when the block is entered. The armed watchdog ends the
    process: `fatal: DRAIN_DEADLINE watchdog`, exit 3, at [sent + 55, hook + 56] s (monotonic),
    the block never exits. Positive control of ordinary idle drain: O6a and CP-R W6."""
    inst = w.vbc_install(pg, tmp_path)
    env = w.vbc_env(inst, tmp_path)
    sv = c.cpo_serve(env, tmp_path, "a", cpo={"block_on": ["hook b3.stop.watcher"]})
    c.assert_child_origin(sv)
    sv.running()
    sent = time.monotonic()
    sv.proc.terminate()
    blocked = c.wait_event(sv, "loopblock.enter", 30)
    hook = c.first(sv, "hook b3.stop.watcher")
    assert hook is not None and sent <= hook.mono <= blocked.mono, (sent, hook, blocked)
    assert [e.name for e in c.mtrace(sv) if e.name.startswith("hook b3.stop.")] == \
        ["hook b3.stop.watcher"]
    rc = _exited(sv, 90)
    exited = time.monotonic()
    assert rc == w.TERMINAL_EXIT, (rc, sv.out()[-2000:])
    assert "fatal: DRAIN_DEADLINE watchdog" in sv.out(), sv.out()[-2000:]
    assert sent + WATCHDOG_AT_S - TIMER_SLACK_S <= exited <= hook.mono + WATCHDOG_AT_S + 1, \
        (exited - sent, exited - hook.mono)
    assert c.first(sv, "loopblock.exit") is None
    assert [e.name for e in c.mtrace(sv) if e.name.startswith("hook b3.stop.")] == \
        ["hook b3.stop.watcher"]


def test_cpo_o6e_armed_wedge_watchdog(pg: s.PgCluster, tmp_path: Path) -> None:
    """O6e (Codex CPO-R1: deterministic armed wedge). The ORIGINAL stop client is `vbc_ops stop`.
    The child blocks the loop in place at `ctl.stop.replied`, which the contract emits after
    request_stop and the reply write with no await in between: so the reply bytes are with the
    transport, the watchdog is armed, and the drain has not run a single step (no stop hook, no
    acceptance.closed) when the block is entered. Order asserted: stop.accepted <= stop.replied
    <= loopblock.enter. The watchdog ends the process: `fatal: DRAIN_DEADLINE watchdog`, exit 3,
    at [accepted + 55 - 0.05, accepted + 56] s. The same client then reports reply "stopping"
    (received before the wedge), waited on the lock until the exit, and gives STOPPED or
    STOPPED_UNCONFIRMED within the 75 s overall bound. No fresh client is needed after D2."""
    inst = w.vbc_install(pg, tmp_path)
    b = c.boot(inst, tmp_path, cpo={"block_on": ["ctl.stop.replied"]})
    stopper = c.ops_cli_bg(b.env, "stop")
    blocked = c.wait_event(b.sv, "loopblock.enter", 30)
    acc = c.first(b.sv, "ctl.stop.accepted")
    replied = c.first(b.sv, "ctl.stop.replied")
    assert acc is not None and replied is not None, c.mtrace(b.sv)[-10:]
    assert acc.mono <= replied.mono <= blocked.mono, (acc, replied, blocked)
    assert not [e for e in c.mtrace(b.sv) if e.name.startswith("hook b3.stop.")
                or e.name == "ctl.acceptance.closed"], "the drain ran before the wedge"
    rc = _exited(b.sv, 90)
    exited = time.monotonic()
    assert rc == w.TERMINAL_EXIT, (rc, b.sv.out()[-2000:])
    assert "fatal: DRAIN_DEADLINE watchdog" in b.sv.out(), b.sv.out()[-2000:]
    assert acc.mono + WATCHDOG_AT_S - TIMER_SLACK_S <= exited <= acc.mono + WATCHDOG_AT_S + 1, \
        exited - acc.mono
    assert c.first(b.sv, "loopblock.exit") is None
    run = c.finish(stopper)
    out = run.json_line()
    assert (out["result"], out["reply"]) in (("STOPPED", "stopping"),
                                             ("STOPPED_UNCONFIRMED", "stopping")), c.cli_msg(run)
    assert run.rc == (0 if out["result"] == "STOPPED" else c.EXIT_STOPPED_UNCONFIRMED), \
        c.cli_msg(run)
    assert run.main_t1 is not None and run.main_t1 >= exited - 1.0, (run.main_t1, exited)
    c.check_stop_success_bound(run)


def _stop_after_wedge(b: c.Booted) -> None:
    """After an unarmed wedge ends: the queued stop is processed, or an ordinary stop is."""
    try:
        b.sv.proc.wait(10)
    except Exception:  # noqa: BLE001 - still running: stop it normally
        run = c.ops_cli(b.env, "stop")
        assert run.rc == 0 and run.json_line()["result"] == "STOPPED", c.cli_msg(run)
    assert _exited(b.sv) == 0, b.sv.out()[-2000:]
    assert b.sv.last_line() == c.OPERATOR_LINE, b.sv.out()[-2000:]


def _assert_stop_timeout(run: c.CliRun) -> None:
    """CPO-R2: contractual 63 s / exit 4 pinned in the support module (not vbc_ops), judged on
    the wrapper's independent monotonic stamps around `vbc_ops.main`; the reported elapsed time
    must agree with them."""
    assert run.rc == c.EXIT_STOP_TIMEOUT, c.cli_msg(run)
    c.check_stop_timeout(run.rc, run.json_line(), run.main_elapsed)
    assert run.duration >= c.STOP_TIMEOUT_AT_S, run.duration


@pytest.mark.parametrize(("label", "main_elapsed", "reported", "ok"), [
    ("control", 63.2, 63.1, True),
    ("early-deadline", 1.2, 1.1, False),
    ("extended-deadline", 119.0, 63.1, False),
    ("false-low-report", 63.5, 30.0, False),
    ("report-above-observed", 63.2, 63.6, False),
    ("just-under-63", 62.9, 62.85, False),
    ("at-64", 64.0, 63.9, False),
])
def test_cpo_r2_deadline_checks_discriminate(label: str, main_elapsed: float, reported: float,
                                             ok: bool) -> None:
    """CPO-R2 fault controls for the deadline judgement itself (no database): an early deadline,
    an extended deadline and a false or impossible elapsed report are each rejected; the
    control is accepted. The success-path bound rejects 75 s and accepts 10 s."""
    out = {"result": "STOP_TIMEOUT", "reply": "none", "detail": [], "elapsed_s": reported}
    if ok:
        c.check_stop_timeout(4, out, main_elapsed)
    else:
        with pytest.raises(AssertionError):
            c.check_stop_timeout(4, out, main_elapsed)
    good = c.CliRun(0, json.dumps({"result": "STOPPED", "reply": "stopping", "detail": [],
                                   "elapsed_s": 9.9}), "", 0.0, 10.5, 100.0, 110.0)
    c.check_stop_success_bound(good)
    slow = c.CliRun(0, json.dumps({"result": "STOPPED", "reply": "stopping", "detail": [],
                                   "elapsed_s": 74.9}), "", 0.0, 76.0, 100.0, 175.0)
    with pytest.raises(AssertionError):
        c.check_stop_success_bound(slow)


def test_cpo_o6f_pre_stop_wedge_stop_timeout(pg: s.PgCluster, tmp_path: Path) -> None:
    """O6f. The loop is blocked BEFORE the stop is sent: reply none, STOP_TIMEOUT, exit 4, the
    client's elapsed time in [63, 64) s; the child is alive, no stop was accepted and no signal
    was sent (no SIGNAL stop line). Unblocked, the child processes the queued stop or is
    stopped normally: exit 0, OPERATOR_STOP."""
    inst = w.vbc_install(pg, tmp_path)
    b = c.boot(inst, tmp_path, cpo={"loop_block": True})
    (b.sv.bar / "block").touch()
    c.wait_event(b.sv, "loopblock.enter", 10)
    run = c.ops_cli(b.env, "stop", timeout=120)
    _assert_stop_timeout(run)
    assert b.sv.proc.poll() is None
    assert c.first(b.sv, "ctl.stop.accepted") is None
    assert "SIGNAL" not in b.sv.out()
    (b.sv.bar / "unblock").touch()
    c.wait_event(b.sv, "loopblock.exit", 10)
    _stop_after_wedge(b)


def test_cpo_o6g_sigstop_stop_timeout(pg: s.PgCluster, tmp_path: Path) -> None:
    """O6g. The child is SIGSTOPped: connect succeeds (kernel backlog), reply none,
    STOP_TIMEOUT, exit 4 in [63, 64) s; nothing exits. SIGCONT (also in bounded cleanup): the
    queued stop is processed or an ordinary stop is; exit 0."""
    inst = w.vbc_install(pg, tmp_path)
    b = c.boot(inst, tmp_path)
    os.kill(b.sv.proc.pid, signal.SIGSTOP)
    try:
        run = c.ops_cli(b.env, "stop", timeout=120)
        _assert_stop_timeout(run)
        assert b.sv.proc.poll() is None
    finally:
        os.kill(b.sv.proc.pid, signal.SIGCONT)
    _stop_after_wedge(b)


# ======================================================================================= O6i

def test_cpo_o6i_stop_during_starting_unreachable(pg: s.PgCluster, tmp_path: Path) -> None:
    """O6i. Start held at `b3.start.voice.vbc` (synchronous fault block): the lock is held and
    no socket exists, so `vbc_ops stop` gives UNREACHABLE (6), reply null (nothing sent),
    detail `starting_or_wedged`; the child received no connection and no stop. Released, it
    reaches RUNNING with its socket and stops normally. (Kills "socket served before
    RUNNING".)"""
    inst = w.vbc_install(pg, tmp_path)
    env = w.vbc_env(inst, tmp_path)
    sv = c.cpo_serve(env, tmp_path, "a", cpo={"fault_block": "b3.start.voice.vbc"})
    c.assert_child_origin(sv)
    c.wait_event(sv, "faultblock.enter", 180)
    assert not w.lock_free(sv.rd)
    assert not c.socket_path(sv.rd).exists()
    run = c.ops_cli(env, "stop")
    assert run.rc == vo.EXIT_UNREACHABLE, c.cli_msg(run)
    out = run.json_line()
    assert (out["result"], out["reply"]) == ("UNREACHABLE", None), out
    assert "starting_or_wedged" in out["detail"], out
    (sv.bar / "unblock").touch()
    sv.running()
    c.socket_ready(sv)
    names = {e.name for e in c.mtrace(sv)}
    assert "ctl.stop.accepted" not in names and "ctl.conn.open" not in names, sorted(names)
    run = c.ops_cli(env, "stop")
    assert run.rc == 0 and run.json_line()["result"] == "STOPPED", c.cli_msg(run)
    assert _exited(sv) == 0 and sv.last_line() == c.OPERATOR_LINE, sv.out()[-2000:]


# ======================================================================================= O6j

@pytest.mark.parametrize("variant", ["regular_file_after_validation", "run_dir_not_writable"])
def test_cpo_o6j_control_start_failure_after_running(pg: s.PgCluster, tmp_path: Path,
                                                     variant: str) -> None:
    """O6j (Codex CPO-D4 injection point). The start is held at `b3.start.watcher`, the last
    start hook (run-dir validation already passed); then `regular_file_after_validation`
    creates a regular file at the socket path, or `run_dir_not_writable` makes the run dir
    0500 (the bind fails with a permission error). Released: RUNNING, then
    CONTROL_START_FAILED; the lifecycle stopped, the lock released, K_V free, exit non-zero;
    the regular file keeps its inode and bytes; no socket is left."""
    inst = w.vbc_install(pg, tmp_path)
    env = w.vbc_env(inst, tmp_path)
    rd = Path(env["VBC_RUN_DIR"])
    sv = c.cpo_serve(env, tmp_path, "a", cpo={"fault_block": "b3.start.watcher"})
    c.assert_child_origin(sv)
    c.wait_event(sv, "faultblock.enter", 180)
    path = c.socket_path(rd)
    ino = None
    if variant == "regular_file_after_validation":
        path.write_bytes(b"cpo-o6j-keep\n")
        ino = os.lstat(path).st_ino
    else:
        os.chmod(rd, 0o500)
    try:
        (sv.bar / "unblock").touch()
        with contextlib.suppress(AssertionError):
            w.until(lambda: sv.proc.poll() is not None, 60, "exit")
        assert sv.proc.poll() is not None, ("the server still runs 60 s after the control"
                                           " host could not start", sv.out()[-1500:])
    finally:
        os.chmod(rd, 0o700)
    _start_failed(sv, inst)
    if ino is not None:
        assert os.lstat(path).st_ino == ino and path.read_bytes() == b"cpo-o6j-keep\n"
    else:
        assert not path.exists()


# ======================================================================================= O6k

def test_cpo_o6k_count_and_slot_released_exactly_once(pg: s.PgCluster, tmp_path: Path) -> None:
    """O6k (Codex CPO-D2: exactly-once count and slot release on exception, success and
    disconnect; the next command is admitted after an ordinary failure). A lookup is held after
    its claim, so the HTTP count stays 1 throughout (a double release would show 0). Each
    command's cmd.done (emitted after its done-callback) shows the counter back at exactly 1:
    (1) reconcile with a malformed op id -> `{"error":"FAILED"}`, outcome failed; (2) arm_a7 is
    then ADMITTED (slot free) -> armed; (3) reconcile held at command.start (counter 2), its
    client disconnects, released -> outcome ok, counter 1. The lookup then completes and the
    stop's D3 hook sees 0."""
    inst = w.vbc_install(pg, tmp_path)
    b = c.boot(inst, tmp_path, controlled=True, tpause=("after_claim#1",),
               cpo={"cpause": ["command.start#3"]})
    box: dict[str, Any] = {}
    th = w.bg_post(box, "r", b.sv.port, w.tool_calls(str(uuid.uuid4()),
                                                     ("tc-held", "lookup", {})))
    b.sv.reached("tpause-after_claim#1")
    assert c.req(b.sock, {"cmd": "reconcile", "op_id": "not-a-uuid",
                          "probe_record_id": "p"}) == {"error": vc.FAILED}
    d1 = c.events(b.sv, "ctl.cmd.done")
    assert len(d1) == 1 and d1[0].info.get("outcome") == "failed" \
        and d1[0].info.get("counter") == 1, d1
    assert c.req(b.sock, {"cmd": "arm_a7"}) == {"armed": vc.ATTRIBUTION_LATCH}
    d2 = c.events(b.sv, "ctl.cmd.done")
    assert len(d2) == 2 and d2[1].info.get("outcome") == "ok" \
        and d2[1].info.get("counter") == 1, d2
    sk = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sk.settimeout(10)
    sk.connect(str(b.sock))
    sk.sendall(c.encode({"cmd": "reconcile", "op_id": str(uuid.uuid4()),
                         "probe_record_id": "p3"}))
    held = c.wait_event(b.sv, "cpause-command.start#3", 10)
    assert held.info.get("counter") == 2, held
    sk.close()
    time.sleep(0.5)
    b.sv.go("cpause-command.start#3")
    d3 = w.until(lambda: len(c.events(b.sv, "ctl.cmd.done")) == 3
                 and c.events(b.sv, "ctl.cmd.done"), 30, "third cmd.done")
    assert d3[2].info.get("outcome") == "ok" and d3[2].info.get("counter") == 1, d3
    b.sv.go("tpause-after_claim#1")
    th.join(30)
    assert box.get("r", ("missing",))[:2] == ("reply", 200), box
    w.signal_stop(b.sv)
    http = c.events(b.sv, "hook b3.stop.http")
    assert http and http[0].info.get("counter") == 0, http


# ================================================= additive at green (CP-O amendment A-O6)
# Two rows added at CP-O green because the planned mutation campaign's discovery run at 44b25c8
# showed mutants surviving every frozen row: CO-precondition-leaks-count (O6k never meets a
# precondition refusal) and R3-unlink-any-inode (no row replaces the socket before close).
# Additive only: no frozen row is changed by them.

def test_cpo_o6k2_precondition_refusals_release_the_count(pg: s.PgCluster,
                                                          tmp_path: Path) -> None:
    """A-O6. Controlled server: arm_a7 (taken), arm_a7 again (ALREADY_ARMED) and release
    while attribution is open (NOT_CLOSED). Each refusal is decided at admission point A,
    creates no command task and releases the count it took in the same block: TRACE admission
    carries the refusal code, there is one cmd.create, and the stop's D3 hook (`b3.stop.http`)
    sees counter 0, asserted before the stop's own outcome. Then STOPPED, exit 0, the server
    exits 0 with the OPERATOR_STOP line."""
    inst = w.vbc_install(pg, tmp_path)
    b = c.boot(inst, tmp_path, controlled=True)
    assert c.req(b.sock, {"cmd": "arm_a7"}) == {"armed": vc.ATTRIBUTION_LATCH}
    assert c.req(b.sock, {"cmd": "arm_a7"}) == {"error": vc.ALREADY_ARMED}
    assert c.req(b.sock, {"cmd": "release", "latch": vc.ATTRIBUTION_LATCH}) == \
        {"error": vc.NOT_CLOSED}
    refused = [e.info.get("outcome") for e in c.events(b.sv, "ctl.admission")
               if e.info.get("outcome") != "taken"]
    assert refused == [vc.ALREADY_ARMED, vc.NOT_CLOSED], c.events(b.sv, "ctl.admission")
    assert [e.info.get("cmd") for e in c.events(b.sv, "ctl.cmd.create")] == ["arm_a7"]
    stopper = c.ops_cli_bg(b.env, "stop")
    d3 = c.wait_event(b.sv, "hook b3.stop.http", 30)
    assert d3.info.get("counter") == 0, d3             # no count left behind by a refusal
    run = c.finish(stopper)
    assert run.rc == vo.EXIT_STOPPED, c.cli_msg(run)
    assert (run.json_line()["result"], run.json_line()["reply"]) == ("STOPPED", "stopping")
    assert _exited(b.sv) == 0, b.sv.out()[-2000:]
    assert b.sv.last_line() == c.OPERATOR_LINE, b.sv.out()[-2000:]


def test_cpo_o1_replaced_socket_kept_at_close(pg: s.PgCluster, tmp_path: Path) -> None:
    """A-O6. While the server runs, its socket path is replaced: the host's socket is unlinked
    and a test-owned socket is bound at the same path (another inode). At close the host
    removes only the socket it created (the inode recorded at bind), so after the stop
    (SIGTERM; the CLI cannot reach a replaced socket) the replacement is still there with its
    inode, and the host traced host.closed."""
    inst = w.vbc_install(pg, tmp_path)
    b = c.boot(inst, tmp_path)
    own = os.lstat(b.sock).st_ino
    b.sock.unlink()
    other = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        other.bind(str(b.sock))
        replaced = os.lstat(b.sock).st_ino
        assert replaced != own, (replaced, own)
        w.signal_stop(b.sv)
        assert c.first(b.sv, "ctl.host.closed") is not None, c.mtrace(b.sv)[-10:]
        st = os.lstat(b.sock)                          # FileNotFoundError if the host removed it
        assert stat.S_ISSOCK(st.st_mode) and st.st_ino == replaced, (st, replaced)
    finally:
        other.close()
        with contextlib.suppress(FileNotFoundError):
            b.sock.unlink()
