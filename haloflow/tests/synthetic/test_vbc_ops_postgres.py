"""vbc G-WIRE/G-OPS CP-O: `vbc_ops` operator rows on PostgreSQL 17 (A7, A6b, health, stop-client
edges, runbook, end to end). SYNTHETIC ONLY. RED BY DESIGN (tests first; the production names
are the CP-O skeleton `haloflow.m05.vbc_control` and the `vbc_ops` socket subcommands).

Governing: plan claude_vbc-gwire-gops-plan-v1r3-2026-12-24.md sections 1.4, 6 and 7 (CP-O
table: O3, O4, O5, O6h, O7, E1); design claude_vbc-gwire-cpo-red-design-v1-2026-12-27.md as
revised by Codex 35ab5015 (finding-response map in the red packet). Children and the CLI as in
test_vbc_control.py (`vbc_cpo_support`: `python -B -P`, PYTHONPATH = this worktree's source).

Rows -> plan item:
- cpo_o3_a7_reconcile_linked ......................... O3 (A7 through vbc_ops, LINKED)
- cpo_o3_zero_matches_unknown ........................ O3 (0 matches -> UNKNOWN)
- cpo_o3_two_matches_unknown ......................... O3 (2 matches -> UNKNOWN)
- cpo_o4_a6b_held_until_end_recorded ................. O4
- cpo_o4_a6b_deadline_inconclusive ................... O4 deadline
- cpo_o4_a6b_lease_loss_fence_zero_writes ............ O4 lease loss
- cpo_o5_health_with_server[running|sigstopped|stopped]  O5 (inherited CP-H behaviour; passes
  at red, declared; the three server states are new evidence)
- cpo_o6h_client_edges[*] ............................ O6h (fake servers, test lock holder)
- cpo_o6h_client_socket_authority[*] ................. O6h socket authority (Codex CPO-R3:
  regular file, symlink to a live socket, injected other owner refused without connecting;
  uid_socket_control is the positive control)
- cpo_o7_runbook_exec_blocks ......................... O7 (runbook missing at red; JSON outcomes,
  row-owned process-group cleanup)
- cpo_e1_end_to_end .................................. E1
- cpo_g1r_* (additive, Codex REVISE cb067711 CPO-G1) .. the stop client's absolute probe budget
  on the real invocation: prompt confirmation through the proxy (control), stalled response,
  late lock with a slow probe, retry near exhaustion
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import b2_support as s  # noqa: E402
import el4_support as e4  # noqa: E402
import pytest  # noqa: E402
import test_vbc_profile_postgres as hp  # noqa: E402
import test_vbc_wire_postgres as w  # noqa: E402
import vbc_cpo_support as c  # noqa: E402

from haloflow.m05 import vbc_control as vc  # noqa: E402
from haloflow.m05 import vbc_ops as vo  # noqa: E402

pytestmark = pytest.mark.postgres

pg = w.pg
_seams_reset = w._seams_reset
_haloflow_loggers_enabled = w._haloflow_loggers_enabled
cpo_retained = c.cpo_retained

COUNTS = ("ending_aged", "ending_since_unknown", "recovery_pending_aged")


def _session_of(inst: Any, call_id: str) -> str:
    [(_, _, _, _, sid)] = w.calls(inst, call_id)
    return str(sid)


def _offer_slot(inst: Any, op: str) -> str:
    (slot,), = e4.q(inst, "SELECT slot_ref FROM {s}.m05_vb_offers WHERE consumed_by_op = %s",
                    (op,))
    return str(slot)


# ======================================================================================== O3

def test_cpo_o3_a7_reconcile_linked(pg: s.PgCluster, tmp_path: Path) -> None:
    """O3 (plan; Codex trace: an unresolved caller result and an OPEN staff obligation after
    evidence linkage). Through `vbc_ops` on the real controlled service: arm-a7; the book is
    held by the attribution latch (UNRESOLVED, item, PENDING_STAFF, UNRESOLVED_TEXT, no inner
    read: `vbc_cpo_support.a7_unresolved`); reconcile is refused ATTRIBUTION_CLOSED while the
    latch is closed; release; reconcile -> LINKED: exactly one evidence row (this op, the
    simulator's appointment, the probe id), the independent list read happened after the
    release, still one simulator write, the op, item and session rows unchanged (item OPEN,
    caller result unresolved) and the stored caller reply unchanged."""
    inst = w.vbc_install(pg, tmp_path)
    b = c.boot(inst, tmp_path, controlled=True)
    run = c.ops_cli(b.env, "arm-a7")
    assert run.rc == 0 and run.json_line() == {"armed": vc.ATTRIBUTION_LATCH}, c.cli_msg(run)
    call_id = str(uuid.uuid4())
    w.drive_to_offers(b.sv.port, inst, call_id)
    reads0 = len(c.sim_reads(b.sv))
    code, reply = w.post(b.sv.port, w.tool_calls(call_id, ("tc-book", "book", {"option": 1})))
    # CP-O amendment A-O2: VB1's unresolved sentence then its staff callback sentence (as CP-R
    # W8(d)): the prefix and no booking sentence; the stored reply must equal what was heard
    heard = w.result_text(reply, "tc-book") if code == 200 else ""
    assert heard.startswith(w.UNRESOLVED_TEXT) and w.BOOKED_PREFIX not in heard, reply
    [(op_uuid, state, _ref, _o)] = w.ops(inst)
    op = str(op_uuid)        # CP-O amendment A-O3: `w.ops` returns a uuid.UUID (argv needs text)
    assert state == "UNRESOLVED"
    assert len(c.sim_reads(b.sv)) == reads0, c.sim_reads(b.sv)[reads0:]
    [(item, _reason, _row)] = c.items_of(inst, op)
    sid = _session_of(inst, call_id)
    obligation = w.w11_obligation(inst, op, item, sid)
    run = c.ops_cli(b.env, "reconcile", "--op-id", op, "--probe-record-id", "cpo-o3-early")
    assert run.rc == vo.EXIT_REFUSED and run.json_line() == {"error": vc.ATTRIBUTION_CLOSED}, \
        c.cli_msg(run)
    assert c.reconciliations(inst) == []
    run = c.ops_cli(b.env, "release-attribution")
    assert run.rc == 0 and run.json_line() == {"released": vc.ATTRIBUTION_LATCH}, c.cli_msg(run)
    released = time.monotonic()
    run = c.ops_cli(b.env, "reconcile", "--op-id", op, "--probe-record-id", "cpo-o3")
    assert run.rc == 0 and run.json_line() == {"result": "LINKED"}, c.cli_msg(run)
    rows = c.reconciliations(inst)
    assert len(rows) == 1 and (rows[0][0], rows[0][1], rows[0][3]) == (op, item, "cpo-o3"), rows
    assert rows[0][2], rows
    lists = [e for e in c.sim_reads(b.sv) if e.name == "sim.read list_patient_appointments"]
    assert lists and all(e.mono > released for e in lists), lists
    assert b.sv.trace().count("sim.book") == 1
    assert w.w11_obligation(inst, op, item, sid) == obligation
    assert w.ledger_reply(inst, call_id, "tc-book") == heard
    w.signal_stop(b.sv)


def test_cpo_o3_zero_matches_unknown(pg: s.PgCluster, tmp_path: Path) -> None:
    """O3, 0 matches: a seeded UNRESOLVED op the simulator holds no appointment for. reconcile
    -> UNKNOWN; no evidence row; op 2 (m05_vbc_reconcile) never issued; the obligation rows
    unchanged."""
    inst = w.vbc_install(pg, tmp_path)
    e4.first_start(inst, w.VOICE_VBC)
    op, item, sid = c.seed_unresolved(inst)
    obligation = w.w11_obligation(inst, op, item, sid)
    b = c.boot(inst, tmp_path, controlled=True)
    run = c.ops_cli(b.env, "reconcile", "--op-id", op, "--probe-record-id", "cpo-o3-zero")
    assert run.rc == 0 and run.json_line() == {"result": "UNKNOWN"}, c.cli_msg(run)
    assert c.reconciliations(inst) == []
    assert "m05_vbc_reconcile" not in [e.info.get("gateway") for e in c.events(b.sv, "gw.issue")]
    assert w.w11_obligation(inst, op, item, sid) == obligation
    w.signal_stop(b.sv)


def test_cpo_o3_two_matches_unknown(pg: s.PgCluster, tmp_path: Path) -> None:
    """O3, 2 matches: after the A7 op, another appointment for the same patient in the same slot
    is written into the live simulator (child seam `sim_dup`, an external booking). reconcile
    -> UNKNOWN; no evidence row; op 2 never issued."""
    inst = w.vbc_install(pg, tmp_path)
    b = c.boot(inst, tmp_path, controlled=True)
    op, _call = c.a7_unresolved(b)
    (b.sv.bar / "sim_dup.json").write_text(json.dumps(
        {"clinic_id": w.CLINIC, "slot_ref": _offer_slot(inst, op), "patient_ref": w.PATIENT}))
    c.wait_event(b.sv, "sim.external_book", 10)
    run = c.ops_cli(b.env, "reconcile", "--op-id", op, "--probe-record-id", "cpo-o3-two")
    assert run.rc == 0 and run.json_line() == {"result": "UNKNOWN"}, c.cli_msg(run)
    assert c.reconciliations(inst) == []
    assert "m05_vbc_reconcile" not in [e.info.get("gateway") for e in c.events(b.sv, "gw.issue")]
    w.signal_stop(b.sv)


# ======================================================================================== O4

def _a6b_armed(b: c.Booted) -> tuple[str, dict[str, Any], threading.Thread]:
    """A call driven to offers, arm-a6b for it through vbc_ops, then the book posted in a thread
    and observed HELD (latch book_held, no simulator write)."""
    call_id = str(uuid.uuid4())
    w.drive_to_offers(b.sv.port, b.inst, call_id)
    run = c.ops_cli(b.env, "arm-a6b", "--call-id", call_id)
    assert run.rc == 0 and run.json_line() == {"armed": "book_hold", "call_id": call_id}, \
        c.cli_msg(run)
    box: dict[str, Any] = {}
    th = w.bg_post(box, "book", b.sv.port, w.tool_calls(call_id, ("tc-book", "book",
                                                                  {"option": 1})))
    w.until(lambda: c.latches(b.sock)["book_held"], 30, "A6b hold in force")
    time.sleep(0.5)
    assert "book" not in box and b.sv.trace().count("sim.book") == 0, box
    return call_id, box, th


def test_cpo_o4_a6b_held_until_end_recorded(pg: s.PgCluster, tmp_path: Path) -> None:
    """O4. The book is held until the call's binding is committed ENDED/END_RECORDED (a signed
    status-update `ended` over HTTP): then a6b_result END_RECORDED, exactly one simulator write
    after the end, the op VERIFIED and the caller hears the booking sentence."""
    inst = w.vbc_install(pg, tmp_path)
    b = c.boot(inst, tmp_path, controlled=True)
    call_id, box, th = _a6b_armed(b)
    code, _r = w.post(b.sv.port, w.message("status-update", call_id, status="ended"))
    assert code == 200
    th.join(30)
    assert box.get("book", ("missing",))[:2] == ("reply", 200), box
    assert c.latches(b.sock)["a6b_result"] == "END_RECORDED"
    assert b.sv.trace().count("sim.book") == 1
    [(_op, state, _ref, _o)] = w.ops(inst)
    assert state == "VERIFIED", w.ops(inst)
    assert w.result_text(box["book"][2], "tc-book").startswith(w.BOOKED_PREFIX), box
    w.signal_stop(b.sv)


def test_cpo_o4_a6b_deadline_inconclusive(pg: s.PgCluster, tmp_path: Path) -> None:
    """O4 deadline: no end signal; the hold lasts A6B_DEADLINE_S (10 s, the service clock is the
    real clock in vbc_serve) and then releases with a6b_result INCONCLUSIVE; the booking
    completes (one write, VERIFIED)."""
    inst = w.vbc_install(pg, tmp_path)
    b = c.boot(inst, tmp_path, controlled=True)
    t_hold = time.monotonic()
    _call, box, th = _a6b_armed(b)
    th.join(60)
    assert time.monotonic() - t_hold >= 10 - 1, time.monotonic() - t_hold
    assert box.get("book", ("missing",))[:2] == ("reply", 200), box
    assert c.latches(b.sock)["a6b_result"] == "INCONCLUSIVE"
    assert b.sv.trace().count("sim.book") == 1
    [(_op, state, _ref, _o)] = w.ops(inst)
    assert state == "VERIFIED", w.ops(inst)
    w.signal_stop(b.sv)


def test_cpo_o4_a6b_lease_loss_fence_zero_writes(pg: s.PgCluster, tmp_path: Path) -> None:
    """O4 lease loss: during the hold the voice kv backend is terminated (K_V lost); the
    server stops (lease lost). When the hold ends, the inner book meets the fence: zero
    simulator writes, no op WRITTEN or VERIFIED, and the server exits non-zero."""
    inst = w.vbc_install(pg, tmp_path)
    b = c.boot(inst, tmp_path, controlled=True)
    _call, box, th = _a6b_armed(b)
    w.terminate(inst, f"{w.APP}/v{b.lifespan}/kv")
    rc = b.sv.wait(120)
    th.join(30)
    assert rc != 0, (rc, b.sv.out()[-2000:])
    assert "RUNTIME_LEASE_LOST" in b.sv.out(), b.sv.out()[-2000:]
    assert b.sv.trace().count("sim.book") == 0, b.sv.trace()
    assert [r[1] for r in w.ops(inst) if r[1] in ("WRITTEN", "VERIFIED")] == [], w.ops(inst)


# ======================================================================================== O5

def _unreachable_env(env: dict[str, str], pg: s.PgCluster) -> dict[str, str]:
    import psycopg

    parts = psycopg.conninfo.conninfo_to_dict(env["HALOFLOW_SYNTHETIC_ADMIN_DSN"])
    # The cluster listens on a unix socket only (port 50000-59999, no TCP), so a free TCP port
    # can equal the cluster's own port and the "unreachable" DSN would reach it (CI 53182268198,
    # reach test-ci a: health exited 3 with the real counts). Exclude the cluster's port and
    # any port whose socket file exists in the DSN's socket directory.
    sock_dir = Path(str(parts.get("host", pg.sock)))
    while True:
        port = w.free_port()
        if port != pg.port and not (sock_dir / f".s.PGSQL.{port}").exists():
            break
    parts["port"] = str(port)
    return {**env, "HALOFLOW_SYNTHETIC_ADMIN_DSN": psycopg.conninfo.make_conninfo(**parts)}


def test_cpo_o5_unreachable_port_is_never_the_clusters_own(tmp_path: Path,
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    """The O5/O7 unreachable DSN never names the cluster's own unix-socket port, nor a port
    whose socket file exists in the DSN's socket directory (CI 53182268198)."""
    from types import SimpleNamespace

    sock = tmp_path / "s"
    sock.mkdir()
    (sock / ".s.PGSQL.51002").touch()
    offered = iter([51001, 51002, 51003])
    monkeypatch.setattr(w, "free_port", lambda: next(offered))
    pg = SimpleNamespace(port=51001, sock=sock)
    env = {"HALOFLOW_SYNTHETIC_ADMIN_DSN": f"host={sock} port=51001 user=postgres dbname=x"}
    got = _unreachable_env(env, pg)  # type: ignore[arg-type]
    import psycopg

    parts = psycopg.conninfo.conninfo_to_dict(got["HALOFLOW_SYNTHETIC_ADMIN_DSN"])
    assert parts["port"] == "51003" and parts["host"] == str(sock)


def _health(env: dict[str, str]) -> tuple[int, dict[str, Any]]:
    run = c.ops_cli(env, "health", timeout=180)
    return run.rc, run.json_line()


@pytest.mark.parametrize("state", ["running", "sigstopped", "stopped"])
def test_cpo_o5_health_with_server(pg: s.PgCluster, tmp_path: Path, state: str) -> None:
    """O5 (inherited CP-H health; the server states are new evidence). With a vbc_serve child
    RUNNING, SIGSTOPped, or stopped: health exits 0 with all counts 0; after one aged ENDING
    call, one ENDING call without ending_since and one aged RECOVERY_PENDING row, it exits 3
    with each count exactly 1; refused (malformed org) and unreachable (closed port) each exit
    2; every result is ONE JSON line. SIGCONT is also sent in bounded cleanup."""
    inst = w.vbc_install(pg, tmp_path)
    env = w.vbc_env(inst, tmp_path)
    sv = c.cpo_serve(env, tmp_path, "a")
    c.assert_child_origin(sv)
    sv.running()
    stopped = False
    if state == "stopped":
        w.signal_stop(sv)
    elif state == "sigstopped":
        os.kill(sv.proc.pid, signal.SIGSTOP)
        stopped = True
    try:
        rc, value = _health(env)
        assert rc == 0 and tuple(value[k] for k in COUNTS) == (0, 0, 0), (rc, value)
        hp.call(inst, "ENDING", 700, org=w.ORG)
        hp.call(inst, "ENDING", 5, org=w.ORG, replica=True)
        hp.pending_tool(inst, 700, org=w.ORG)
        rc, value = _health(env)
        assert {k: value[k] for k in COUNTS} == dict.fromkeys(COUNTS, 1), value
        assert rc == vo.EXIT_ADVISED, (rc, value)
        rc, value = _health({**env, "VBC_VAPI_ORG_ID": "org-1"})
        assert rc == vo.EXIT_REFUSED and value["error"] == "CONFIG_INVALID", (rc, value)
        rc, value = _health(_unreachable_env(env, pg))
        assert rc == vo.EXIT_REFUSED and "error" in value, (rc, value)
    finally:
        if stopped:
            os.kill(sv.proc.pid, signal.SIGCONT)
    if state != "stopped":
        w.signal_stop(sv)


# ======================================================================================= O6h

class _FakeServer:
    """A test AF_UNIX server at the control socket path: records every request it receives and
    answers per `mode` ("malformed" -> a non-JSON line, "eof" -> closes without a reply,
    "stopping" -> `{"stopping": true}`), then closes."""

    def __init__(self, path: Path, mode: str, on_request: Any = None) -> None:
        self.requests: list[bytes] = []
        self.connections = 0
        self._sk = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sk.bind(str(path))
        self._sk.listen(4)
        self._sk.settimeout(0.2)
        self._mode = mode
        self._on_request = on_request
        self._stop = threading.Event()
        self._th = threading.Thread(target=self._run, daemon=True)
        self._th.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sk.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            self.connections += 1
            with conn:
                conn.settimeout(5)
                data = b""
                with contextlib.suppress(OSError):
                    while not data.endswith(b"\n"):
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                self.requests.append(data)
                if self._mode == "malformed":
                    conn.sendall(b"not json\n")
                elif self._mode == "stopping":
                    conn.sendall(b'{"stopping":true}\n')
            if self._on_request is not None:
                self._on_request()

    def close(self) -> None:
        self._stop.set()
        self._sk.close()
        self._th.join(5)


class _LockHolder:
    """A test process-side `flock LOCK_EX` on the run-dir lock, with stale-looking content of a
    fake lifespan; `release_later(s)` frees it after `s` seconds."""

    def __init__(self, rd: Path, lifespan: str) -> None:
        self._fh = (rd / w.LOCK).open("a+")
        os.chmod(rd / w.LOCK, 0o600)
        fcntl.flock(self._fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self._fh.truncate(0)
        self._fh.write(json.dumps({"lifespan": lifespan, "pid": os.getpid(), "mode": "normal"}))
        self._fh.flush()

    def release(self) -> None:
        if not self._fh.closed:
            fcntl.flock(self._fh, fcntl.LOCK_UN)
            self._fh.close()

    def release_later(self, delay: float) -> None:
        threading.Timer(delay, self.release).start()


@contextlib.contextmanager
def _k_v_held(inst: Any) -> Iterator[None]:
    k = s.mod("vb_runtime").K_V_CLASS
    with inst.c.connect("postgres") as a:
        (oid,), = a.execute("SELECT oid::int FROM pg_database WHERE datname = %s",
                            (s.TARGET_DB,)).fetchall()
        a.execute("SELECT pg_advisory_lock(%s, %s)", (k, oid))
        yield


@contextlib.contextmanager
def _named_backend(inst: Any, name: str) -> Iterator[None]:
    with inst.c.connect("postgres") as a:
        a.execute("SELECT set_config('application_name', %s, false)", (name,))
        yield


O6H_CASES = ["socket_missing", "connect_refused", "malformed_then_free", "eof_then_free",
             "db_down_at_probe", "k_v_held_at_probe", "backend_left_at_probe",
             "lock_free_at_entry"]


@pytest.mark.parametrize("case", O6H_CASES)
def test_cpo_o6h_client_edges(pg: s.PgCluster, tmp_path: Path, case: str) -> None:
    """O6h (plan; client against fakes, no vbc_serve). The run dir is valid; a test holder
    holds the lock with the content of lifespan `fake` unless the case says otherwise.
    - socket_missing: UNREACHABLE (6), reply null, detail starting_or_wedged;
    - connect_refused: a socket file nobody listens on -> UNREACHABLE (6), reply null;
    - malformed_then_free / eof_then_free: the fake receives exactly `{"cmd":"stop"}` + newline,
      answers a malformed line / closes; the holder frees the lock 1 s later -> STOPPED, exit 0,
      reply "malformed" / "eof";
    - db_down_at_probe: reply stopping, lock freed, admin DSN on a closed port ->
      STOPPED_UNCONFIRMED (5);
    - k_v_held_at_probe / backend_left_at_probe: reply stopping, lock freed, but a test session
      holds K_V / a backend named `vbc-serve/vfake/x` exists -> STOPPED_UNCONFIRMED (5);
    - lock_free_at_entry: NOT_RUNNING (0), reply null, and the fake server (listening) records
      no connection."""
    inst = w.vbc_install(pg, tmp_path)
    env = w.vbc_env(inst, tmp_path)
    rd = Path(env["VBC_RUN_DIR"])
    path = c.socket_path(rd)
    holder = None if case == "lock_free_at_entry" else _LockHolder(rd, "fake")
    fake = None
    stack = contextlib.ExitStack()
    try:
        if case == "connect_refused":
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sk:
                sk.bind(str(path))
        elif case != "socket_missing":
            mode = {"malformed_then_free": "malformed", "eof_then_free": "eof"}.get(case,
                                                                                    "stopping")
            fake = _FakeServer(path, mode,
                               on_request=(lambda: holder.release_later(1.0)) if holder else None)
        if case == "db_down_at_probe":
            env = _unreachable_env(env, pg)
        elif case == "k_v_held_at_probe":
            stack.enter_context(_k_v_held(inst))
        elif case == "backend_left_at_probe":
            stack.enter_context(_named_backend(inst, f"{w.APP}/vfake/x"))
        run = c.ops_cli(env, "stop", timeout=120)
    finally:
        stack.close()
        if fake is not None:
            fake.close()
        if holder is not None:
            holder.release()
    out = run.json_line() if run.stdout.strip() else {}
    expected = {
        "socket_missing": (vo.EXIT_UNREACHABLE, "UNREACHABLE", None),
        "connect_refused": (vo.EXIT_UNREACHABLE, "UNREACHABLE", None),
        "malformed_then_free": (vo.EXIT_STOPPED, "STOPPED", "malformed"),
        "eof_then_free": (vo.EXIT_STOPPED, "STOPPED", "eof"),
        "db_down_at_probe": (vo.EXIT_STOPPED_UNCONFIRMED, "STOPPED_UNCONFIRMED", "stopping"),
        "k_v_held_at_probe": (vo.EXIT_STOPPED_UNCONFIRMED, "STOPPED_UNCONFIRMED", "stopping"),
        "backend_left_at_probe": (vo.EXIT_STOPPED_UNCONFIRMED, "STOPPED_UNCONFIRMED",
                                  "stopping"),
        "lock_free_at_entry": (vo.EXIT_NOT_RUNNING, "NOT_RUNNING", None),
    }[case]
    assert (run.rc, out.get("result"), out.get("reply")) == expected, c.cli_msg(run)
    if case == "socket_missing":
        assert "starting_or_wedged" in out["detail"], out
    if fake is not None:
        if case == "lock_free_at_entry":
            assert fake.connections == 0 and fake.requests == [], fake.requests
        else:
            assert fake.requests == [b'{"cmd":"stop"}\n'], fake.requests


O6H_AUTH_CASES = ["uid_socket_control", "regular_file", "symlink_to_live_socket",
                  "other_owner_injected"]


def _inject_other_owner(monkeypatch: pytest.MonkeyPatch, path: Path) -> list[str]:
    """In-process input injection (branch-level evidence, not a real different-uid object):
    `os.lstat(path)` reports the real result with st_uid + 1."""
    real = os.lstat
    seen: list[str] = []

    def fake(p: Any, *a: Any, **k: Any) -> os.stat_result:
        st = real(p, *a, **k)
        if os.fspath(p) != os.fspath(path):
            return st
        seen.append(os.fspath(p))
        fields = list(st[:10])
        fields[4] = st.st_uid + 1
        return os.stat_result(fields)

    monkeypatch.setattr(os, "lstat", fake)
    return seen


@pytest.mark.parametrize("case", O6H_AUTH_CASES)
def test_cpo_o6h_client_socket_authority(pg: s.PgCluster, tmp_path: Path, case: str,
                                         monkeypatch: pytest.MonkeyPatch,
                                         capsys: pytest.CaptureFixture[str]) -> None:
    """O6h socket authority (Codex CPO-R3; client against fakes, no vbc_serve). A test holder
    holds the lock (lifespan `fake`). The client examines the socket path with `os.lstat` and
    connects only to the effective uid's AF_UNIX socket:
    - uid_socket_control (positive control): a uid-owned fake socket answering stopping, holder
      frees the lock 1 s after the request -> STOPPED (0), reply stopping, one connection;
    - regular_file: a regular file at the path -> UNREACHABLE (6), reply null, the file unchanged
      (inode, content);
    - symlink_to_live_socket: a symlink at the path to a LIVE uid-owned fake socket elsewhere ->
      UNREACHABLE (6), reply null, the fake records 0 connections, the symlink kept;
    - other_owner_injected: a live fake socket at the path whose `os.lstat` reports another uid
      (in-process `vbc_ops.main(["stop"])`, injected) -> UNREACHABLE (6), reply null, 0
      connections, the socket kept."""
    inst = w.vbc_install(pg, tmp_path)
    env = w.vbc_env(inst, tmp_path)
    rd = Path(env["VBC_RUN_DIR"])
    path = c.socket_path(rd)
    holder = _LockHolder(rd, "fake")
    fake = None
    try:
        if case == "uid_socket_control":
            fake = _FakeServer(path, "stopping", on_request=lambda: holder.release_later(1.0))
        elif case == "regular_file":
            path.write_text("not a socket\n")
            os.chmod(path, 0o600)
        elif case == "symlink_to_live_socket":
            elsewhere = tmp_path / "elsewhere.sock"
            fake = _FakeServer(elsewhere, "stopping")
            os.symlink(elsewhere, path)
        else:
            fake = _FakeServer(path, "stopping")
        before = os.lstat(path)
        if case == "other_owner_injected":
            seen = _inject_other_owner(monkeypatch, path)
            rc = vo.main(["stop"], environ=env)
            monkeypatch.undo()
            text = capsys.readouterr().out
            assert seen, "the client never examined the socket path with os.lstat"
            lines = [ln for ln in text.splitlines() if ln.strip()]
            assert len(lines) == 1, text
            out, msg = json.loads(lines[0]), text
        else:
            run = c.ops_cli(env, "stop", timeout=120)
            rc, msg = run.rc, c.cli_msg(run)
            out = run.json_line() if run.stdout.strip() else {}
    finally:
        if fake is not None:
            fake.close()
        holder.release()
    if case == "uid_socket_control":
        assert (rc, out.get("result"), out.get("reply")) == (vo.EXIT_STOPPED, "STOPPED",
                                                             "stopping"), msg
        assert fake is not None and fake.connections == 1, fake and fake.requests
        return
    assert (rc, out.get("result"), out.get("reply")) == (vo.EXIT_UNREACHABLE, "UNREACHABLE",
                                                         None), msg
    after = os.lstat(path)
    assert (after.st_ino, stat.S_IFMT(after.st_mode)) == (before.st_ino,
                                                          stat.S_IFMT(before.st_mode))
    if case == "regular_file":
        assert path.read_text() == "not a socket\n"
    else:
        assert fake is not None and fake.connections == 0, ("the client connected", fake.requests)


# ======================================================================================== O7

RUNBOOK = s.SRC.parent.parent / "documentation" / "vbc-runbook.md"
_FENCE = re.compile(r"^```(vbc-exec|vbc-manual)[ \t]*\n(.*?)^```[ \t]*$", re.M | re.S)


def test_cpo_o7_runbook_exec_blocks(pg: s.PgCluster, tmp_path: Path) -> None:
    """O7. `documentation/vbc-runbook.md` exists; its fenced blocks are tagged `vbc-exec` or
    `vbc-manual` (at least one of each). Every `vbc-exec` block runs, in document order, with
    `bash -euo pipefail` from `haloflow/` on a synthetic voice-vbc install (the install's
    variables and the vbc variables in the environment, VBC_RUN_DIR a fresh 0700 dir) and exits
    0. The exec sequence starts a server (the run-dir lock is held after some block), asks
    health and status through vbc_ops, and stops it: at the end the lock is free, K_V is free
    and no named backend remains. `vbc-manual` blocks (the Vapi detach, the manual escalation)
    are never given to the executor: the executed texts are exactly the exec blocks.
    Outcomes are checked from the JSON lines the blocks print (Codex CPO-R4 green obligation):
    a health value with every count 0, a status reply with state RUNNING, and a stop line with
    result STOPPED; a substring match on the block text alone is not enough. Cleanup is
    row-owned: every block runs in its own session (process group) and the row kills every
    such group in `finally`, so a server a block leaves behind cannot outlive the row."""
    assert RUNBOOK.is_file(), f"runbook missing: {RUNBOOK}"
    text = RUNBOOK.read_text()
    blocks = [(m.group(1), m.group(2)) for m in _FENCE.finditer(text)]
    kinds = {k for k, _ in blocks}
    assert kinds == {"vbc-exec", "vbc-manual"}, kinds
    inst = w.vbc_install(pg, tmp_path)
    # CP-O amendment A-O7: the operator names the haloflow interpreter (runbook `VBC_PYTHON`, as
    # an activated venv would); CI's PATH `python` has no project packages (exact-head run
    # 52107794483: ModuleNotFoundError), and a bare PATH lookup is not the row's subject
    env = {**w.vbc_env(inst, tmp_path), **c.src_env(), "VBC_PYTHON": sys.executable}
    rd = Path(env["VBC_RUN_DIR"])
    executed: list[str] = []
    printed: list[dict[str, Any]] = []
    groups: list[int] = []
    lock_held_seen = False
    try:
        for kind, body in blocks:
            if kind != "vbc-exec":
                continue
            executed.append(body)
            proc = subprocess.Popen(["bash", "-euo", "pipefail", "-c", body],
                                    cwd=str(s.SRC.parent), env=env, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, start_new_session=True)
            groups.append(proc.pid)
            out, err = proc.communicate(timeout=300)
            assert proc.returncode == 0, (body, proc.returncode, out[-1500:], err[-1500:])
            for line in out.splitlines():
                with contextlib.suppress(ValueError):
                    value = json.loads(line)
                    if isinstance(value, dict):
                        printed.append(value)
            lock_held_seen = lock_held_seen or not w.lock_free(rd)
        assert executed == [b for k, b in blocks if k == "vbc-exec"]
        assert not {b for k, b in blocks if k == "vbc-manual"} & set(executed)
        assert lock_held_seen, "no vbc-exec block started a server"
        assert any(set(vo.COUNT_KEYS) <= v.keys() and all(v[k] == 0 for k in vo.COUNT_KEYS)
                   for v in printed), ("no clean health value printed", printed)
        assert any(v.get("state") == "RUNNING" and "lifespan" in v for v in printed), \
            ("no status reply with state RUNNING printed", printed)
        assert any(v.get("result") == "STOPPED" for v in printed), \
            ("no stop result STOPPED printed", printed)
        w.until(lambda: w.lock_free(rd), 30, "lock free after the runbook")
        assert w.k_v_free(inst)
        assert w.named_backends(inst) == [], w.named_backends(inst)
    finally:
        for pgid in groups:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(pgid, signal.SIGKILL)


# ======================================================================================== E1

def test_cpo_e1_end_to_end(pg: s.PgCluster, tmp_path: Path) -> None:
    """E1. provision (voice-vbc install), start, book (one write, VERIFIED), health 0; the booked
    call made ENDING with ending_since 700 s ago (FIXTURE, superuser, replica role) -> health 3
    (ending_aged 1); `vbc_ops stop` -> STOPPED; restart; recovery (the vbc_end sweep ends the
    aged ENDING call) -> health 0 within 120 s; `vbc_ops stop` -> STOPPED; nothing left."""
    inst = w.vbc_install(pg, tmp_path)
    env = w.vbc_env(inst, tmp_path)
    b = c.boot(inst, tmp_path, env=env)
    call_id = str(uuid.uuid4())
    w.drive_to_offers(b.sv.port, inst, call_id)
    code, reply = w.post(b.sv.port, w.tool_calls(call_id, ("tc-book", "book", {"option": 1})))
    assert code == 200 and w.result_text(reply, "tc-book").startswith(w.BOOKED_PREFIX), reply
    [(_op, state, _ref, _o)] = w.ops(inst)
    assert state == "VERIFIED"
    rc, value = _health(env)
    assert rc == 0, (rc, value)
    hp.admin_session(inst, [(
        "UPDATE {s}.m05_vbc_calls SET state = 'ENDING', end_kind = 'disconnect',"
        " ending_since = clock_timestamp() - interval '700 seconds',"
        " last_event_at = clock_timestamp() - interval '700 seconds',"
        " updated_at = clock_timestamp() - interval '700 seconds'"
        " WHERE call_id = %s", (call_id,))], replica=True)
    rc, value = _health(env)
    assert rc == vo.EXIT_ADVISED and value["ending_aged"] == 1, (rc, value)
    run = c.ops_cli(env, "stop")
    assert run.rc == 0 and run.json_line()["result"] == "STOPPED", c.cli_msg(run)
    assert b.sv.wait(60) == 0
    again = c.boot(inst, tmp_path, "restart", env=env)
    w.until(lambda: _health(env)[0] == 0, 120, "health 0 after recovery")
    assert w.calls(inst, call_id)[0][0] == "ENDED", w.calls(inst, call_id)
    run = c.ops_cli(env, "stop")
    assert run.rc == 0 and run.json_line()["result"] == "STOPPED", c.cli_msg(run)
    assert again.sv.wait(60) == 0
    w.stopped_cleanly(inst, again.sv)


# ================================================================ G1R (Codex REVISE cb067711)
# The stop client's absolute probe budget, measured on the real client invocation: the probes
# end by min(start + 74, lock-free + 12) (plan 1.4); a confirmation that cannot finish in that
# budget is STOPPED_UNCONFIRMED (5) with `probe_deadline`, never a late STOPPED; the client's
# own database connection does not outlive it. The client reaches PostgreSQL through a test
# proxy on a Unix socket (a directory the test owns, as the admin DSN rules require) that
# forwards every byte, optionally delaying the connection start and each query message, or
# stalling at the first query message (no byte forwarded either way after it, both sockets
# kept open). Network delay is not bounded by the server-side statement_timeout, which is the
# fault G1 names. Deterministic boundary controls: tests/m05/test_vbc_ops_stop_deadline.py.

G1_PROBE_END_FROM_START_S = 74.0   # plan 1.4: start + 75 - 1, pinned independently
G1_PROBE_WINDOW_S = 12.0           # plan 1.4: lock-free + 12
G1_SLACK_S = 1.5                   # process exit and the test's own scheduling


class _PgProxy:
    """Unix-socket proxy in front of the cluster's socket. `mode`: "pass"; "stall" (the first
    query message and everything after it is never forwarded); "slow" (connection start delayed
    `connect_s`, each Parse/Query message delayed `query_s`) from monotonic time `slow_from`
    on (connections opened earlier stay fast)."""

    def __init__(self, env: dict[str, str], mode: str, *, connect_s: float = 0.0,
                 query_s: float = 0.0, slow_from: float = 0.0) -> None:
        import psycopg

        parts = psycopg.conninfo.conninfo_to_dict(env["HALOFLOW_SYNTHETIC_ADMIN_DSN"])
        self.target = f"{parts['host']}/.s.PGSQL.{parts['port']}"
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="g1px-", dir="/tmp"))
        self.path = f"{self.dir}/.s.PGSQL.{parts['port']}"
        self.env = {**env, "HALOFLOW_SYNTHETIC_ADMIN_DSN":
                    psycopg.conninfo.make_conninfo(**{**parts, "host": self.dir})}
        self.mode, self.connect_s, self.query_s, self.slow_from = (mode, connect_s, query_s,
                                                                   slow_from)
        self.connections = 0
        self.open = 0
        self.stalled = 0
        self.client_closed: list[float] = []
        self._lock = threading.Lock()
        self._socks: list[socket.socket] = []
        self._sk = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sk.bind(self.path)
        self._sk.listen(16)
        self._sk.settimeout(0.2)
        self._stop = threading.Event()
        self._th = threading.Thread(target=self._accept, daemon=True)
        self._th.start()

    def _accept(self) -> None:
        while not self._stop.is_set():
            try:
                cl, _ = self._sk.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            up = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            up.connect(self.target)
            slow = self.mode == "slow" and time.monotonic() >= self.slow_from
            with self._lock:
                self.connections += 1
                self.open += 1
                self._socks += [cl, up]
            state = {"stalled": False}
            threading.Thread(target=self._c2s, args=(cl, up, slow, state), daemon=True).start()
            threading.Thread(target=self._s2c, args=(up, cl, state), daemon=True).start()

    @staticmethod
    def _read(sk: socket.socket, n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            chunk = sk.recv(n - len(buf))
            if not chunk:
                raise EOFError
            buf += chunk
        return buf

    def _c2s(self, cl: socket.socket, up: socket.socket, slow: bool,
             state: dict[str, bool]) -> None:
        try:
            startup = True
            while True:
                if startup:
                    head = self._read(cl, 8)
                    body = self._read(cl, int.from_bytes(head[:4], "big") - 8)
                    code = int.from_bytes(head[4:8], "big")
                    if slow:
                        time.sleep(self.connect_s)
                    up.sendall(head + body)
                    startup = code in (80877103, 80877104)       # SSL / GSSENC request
                    continue
                head = self._read(cl, 5)
                body = self._read(cl, int.from_bytes(head[1:5], "big") - 4)
                if head[:1] in (b"P", b"Q"):
                    if self.mode == "stall":
                        state["stalled"] = True
                        with self._lock:
                            self.stalled += 1
                        while True:                              # hold; forward nothing
                            if not cl.recv(4096):
                                raise EOFError
                    if slow:
                        time.sleep(self.query_s)
                up.sendall(head + body)
        except (EOFError, OSError):
            pass
        finally:
            with self._lock:
                self.open -= 1
                self.client_closed.append(time.monotonic())
            for sk in (cl, up):
                self._end(sk)

    @staticmethod
    def _end(sk: socket.socket) -> None:
        """shutdown, then close: on Linux a close() while the other proxy thread is blocked in
        recv() on the same socket does not end the connection (CI 52223266290: the backend
        never saw EOF and stayed), so the peer is told explicitly."""
        with contextlib.suppress(OSError):
            sk.shutdown(socket.SHUT_RDWR)
        with contextlib.suppress(OSError):
            sk.close()

    @staticmethod
    def _s2c(up: socket.socket, cl: socket.socket, state: dict[str, bool]) -> None:
        with contextlib.suppress(OSError):
            while True:
                chunk = up.recv(65536)
                if not chunk:
                    return
                if not state["stalled"]:
                    cl.sendall(chunk)

    def close(self) -> None:
        self._stop.set()
        with contextlib.suppress(OSError):
            self._sk.close()
        with self._lock:
            socks = list(self._socks)
        for sk in socks:
            self._end(sk)
        self._th.join(5)
        with contextlib.suppress(OSError):
            os.unlink(self.path)
        with contextlib.suppress(OSError):
            os.rmdir(self.dir)


def _ops_backends(inst: Any) -> int:
    with inst.c.connect("postgres") as a:
        (n,), = a.execute("SELECT count(*)::int FROM pg_stat_activity"
                          " WHERE application_name = %s", (vo.APPLICATION_NAME,)).fetchall()
    return int(n)


def _g1_stop(pg: s.PgCluster, tmp_path: Path, mode: str, *, release_after: float,
             cli_timeout: float, kv_until: float | None = None, **proxy: float
             ) -> tuple[c.CliRun, dict[str, Any], _PgProxy, float, Any]:
    """A test lock holder (lifespan `fake`) and a fake control socket answering stopping; the
    holder frees the lock `release_after` s after the request; optional K_V held by a test
    session until `kv_until` s after the request; `slow_from` in `proxy` is relative to the
    request too. Returns (run, json, proxy, monotonic time the lock was freed, inst)."""
    inst = w.vbc_install(pg, tmp_path)
    base = w.vbc_env(inst, tmp_path)
    rd = Path(base["VBC_RUN_DIR"])
    holder = _LockHolder(rd, "fake")
    freed: list[float] = []
    kv_conn: list[Any] = []
    px = _PgProxy(base, mode, connect_s=proxy.get("connect_s", 0.0),
                  query_s=proxy.get("query_s", 0.0), slow_from=float("inf"))

    def free() -> None:
        holder.release()
        freed.append(time.monotonic())

    def on_request() -> None:
        t = time.monotonic()
        px.slow_from = t + proxy.get("slow_from", 0.0)
        threading.Timer(release_after, free).start()
        if kv_conn and kv_until is not None:
            threading.Timer(kv_until, kv_conn[0].close).start()

    if kv_until is not None:
        k = s.mod("vb_runtime").K_V_CLASS
        a = inst.c.connect("postgres")
        (oid,), = a.execute("SELECT oid::int FROM pg_database WHERE datname = %s",
                            (s.TARGET_DB,)).fetchall()
        a.execute("SELECT pg_advisory_lock(%s, %s)", (k, oid))
        kv_conn.append(a)
    fake = _FakeServer(c.socket_path(rd), "stopping", on_request=on_request)
    try:
        run = c.ops_cli(px.env, "stop", timeout=cli_timeout)
        out = run.json_line()
        w.until(lambda: px.open == 0, 10, "the client's proxied connections closed")
        w.until(lambda: _ops_backends(inst) == 0, 10, "no vbc-ops backend left")
    finally:
        fake.close()
        holder.release()
        for a in kv_conn:
            with contextlib.suppress(Exception):
                a.close()
        px.close()
    assert freed, "lock never freed"
    return run, out, px, freed[0], inst


def test_cpo_g1r_prompt_confirmation_through_proxy(pg: s.PgCluster, tmp_path: Path) -> None:
    """G1R control: the same proxy in "pass" mode, lock freed 1 s after the request ->
    STOPPED (0), detail [], at least one proxied probe connection, ended well inside the
    budget, the client's connection closed and no vbc-ops backend left."""
    run, out, px, freed, _ = _g1_stop(pg, tmp_path, "pass", release_after=1.0, cli_timeout=60)
    assert (run.rc, out["result"], out["detail"]) == (vo.EXIT_STOPPED, "STOPPED", []), \
        c.cli_msg(run)
    assert px.connections >= 1, px.connections
    assert run.t1 <= freed + G1_PROBE_WINDOW_S, (run.t1 - freed)


def test_cpo_g1r_stalled_probe_unconfirmed_by_deadline(pg: s.PgCluster,
                                                      tmp_path: Path) -> None:
    """G1R stalled response: lock freed 1 s after the request; the proxy stalls at the first
    query (no reply ever). The client must end by lock-free + 12 (+ slack) with
    STOPPED_UNCONFIRMED (5) and `probe_deadline`, measured by the test around the real
    invocation; its proxied connection is closed after it exits and no vbc-ops backend
    remains. At 748b433 the client waits forever (the invocation times out)."""
    run, out, px, freed, _ = _g1_stop(pg, tmp_path, "stall", release_after=1.0, cli_timeout=45)
    assert (run.rc, out["result"]) == (vo.EXIT_STOPPED_UNCONFIRMED, "STOPPED_UNCONFIRMED"), \
        c.cli_msg(run)
    assert "probe_deadline" in out["detail"], out
    assert px.stalled >= 1, "the probe never reached the stalled query"
    assert run.t1 <= freed + G1_PROBE_WINDOW_S + G1_SLACK_S, (run.t1 - freed)
    assert run.main_t1 is not None and run.main_t1 <= freed + G1_PROBE_WINDOW_S + 0.5, \
        (run.main_t1 - freed if run.main_t1 is not None else None)


def test_cpo_g1r_late_lock_slow_probe_within_75(pg: s.PgCluster, tmp_path: Path) -> None:
    """G1R late lock release plus a slow first probe: lock freed 61 s after the request; every
    probe connection opened after the request is slow (start delayed 2 s, each query 3 s: one
    attempt takes ~14 s, more than the 13 s left). The client must not report a late STOPPED:
    STOPPED_UNCONFIRMED (5) with `probe_deadline`, and the real invocation measured by the test
    ends within start + 74 (+ 0.5) and under the 75 s bound. At 748b433 it reports STOPPED
    after ~75 s."""
    run, out, _px, _freed, _ = _g1_stop(pg, tmp_path, "slow", release_after=61.0,
                                        cli_timeout=120, connect_s=2.0, query_s=3.0)
    assert (run.rc, out["result"]) == (vo.EXIT_STOPPED_UNCONFIRMED, "STOPPED_UNCONFIRMED"), \
        c.cli_msg(run)
    assert "probe_deadline" in out["detail"], out
    assert run.main_t0 is not None and run.main_t1 is not None, run.stderr[-1500:]
    assert run.main_elapsed <= G1_PROBE_END_FROM_START_S + 0.5, run.main_elapsed
    assert run.main_elapsed < c.STOP_OVERALL_S, run.main_elapsed


def test_cpo_g1r_retry_near_exhaustion_bounded(pg: s.PgCluster, tmp_path: Path) -> None:
    """G1R retry near budget exhaustion: lock freed 1 s after the request; a test session holds
    K_V until 10 s after the request (probes fail fast, `k_v_held`, and are retried); probe
    connections opened from 10 s on are slow (2 s start, 3 s per query). The client must end
    by lock-free + 12 (+ slack) with STOPPED_UNCONFIRMED (5) and `probe_deadline`, never a late
    STOPPED. At 748b433 the retry at ~10 s starts and reports STOPPED at ~24 s."""
    run, out, _px, freed, _ = _g1_stop(pg, tmp_path, "slow", release_after=1.0, cli_timeout=90,
                                       kv_until=10.0, slow_from=10.0, connect_s=2.0,
                                       query_s=3.0)
    assert (run.rc, out["result"]) == (vo.EXIT_STOPPED_UNCONFIRMED, "STOPPED_UNCONFIRMED"), \
        c.cli_msg(run)
    assert "probe_deadline" in out["detail"], out
    assert run.t1 <= freed + G1_PROBE_WINDOW_S + G1_SLACK_S, (run.t1 - freed)
