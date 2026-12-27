"""CP-O parent-side support (Codex CPO-D1, CPO-D3). SYNTHETIC ONLY.

- `cpo_serve`: a real `vbc_serve` child through `vbc_cpo_child.py` (explicitly selected; the CP-R
  child is reused unchanged inside it), launched `python -B -P` with PYTHONPATH = the worktree
  source; registered with the CP-R cleanup lists (`s.CHILDREN`, `w.SERVES`), so the `pg`
  fixture's bounded teardown stops it.
- `mtrace` / `first` / `events`: the child's MONOTONIC observations (`<bar>/mtrace.txt`).
- `ops_cli`: `python -B -P -m haloflow.m05.vbc_ops <args>` as a separate process, bound to the
  worktree source by PYTHONPATH (`-P` keeps PYTHONPATH and drops the cwd; `-I` would drop it),
  with its monotonic start/end; `cli_origin` records where that interpreter imports haloflow
  from.
- `raw_request`: a plain AF_UNIX client for byte-exact protocol rows.
- `StatementLog`: `log_statement=all` with an application-name prefix on the row's OWN disposable
  cluster (ALTER SYSTEM + pg_reload_conf), verified by a marker statement before use (the
  positive control of the observation method).
"""

from __future__ import annotations

import atexit
import contextlib
import json
import os
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import b2_support as s
import pytest
import test_vbc_wire_postgres as w

HERE: Final = Path(__file__).resolve().parent
CHILD: Final = HERE / "vbc_cpo_child.py"
SKELETON: Final = "VBC CP-O skeleton"
SOCKET_NAME: Final = "vbc-control.sock"


def src_env() -> dict[str, str]:
    """The interpreter environment that binds a child to THIS worktree's source."""
    return {"PATH": os.environ.get("PATH", ""), "LC_ALL": os.environ.get("LC_ALL") or "C",
            "PYTHONPATH": str(s.SRC)}


BARS: list[Path] = []
RETAIN_ENV: Final = "CPO_RETAIN_DIR"


def _retain_at_exit() -> None:
    """Codex CPO-R4: when the evidence driver sets CPO_RETAIN_DIR (one directory per row), copy
    every child's barrier directory (origins.json, mtrace.txt, trace.txt, out.txt, retained
    statement logs) there with a SHA256SUMS, at pytest process exit: before the driver's bounded
    runner removes the row's basetemp."""
    import hashlib
    import shutil

    dest = os.environ.get(RETAIN_ENV)
    if not dest or not BARS:
        return
    root = Path(dest)
    root.mkdir(parents=True, exist_ok=True)
    sums: list[str] = []
    for bar in BARS:
        if not bar.exists():
            continue
        target = root / bar.name
        shutil.copytree(bar, target, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("*.reached", "*.go", "*.released",
                                                      "block", "unblock", "probe"))
        for f in sorted(target.rglob("*")):
            if f.is_file():
                sums.append(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  "
                            f"{f.relative_to(root)}")
    (root / "SHA256SUMS").write_text("\n".join(sums) + "\n")


atexit.register(_retain_at_exit)


@pytest.fixture(autouse=True)
def cpo_retained() -> Iterator[None]:
    """Row teardown copy of the retained directories (an xdist worker may leave without running
    atexit); the atexit hook stays the backstop. Idempotent (dirs_exist_ok)."""
    yield
    _retain_at_exit()


def cpo_serve(env: dict[str, str], tmp_path: Path, name: str, *, port: int | None = None,
              argv: tuple[str, ...] = (), cpo: dict[str, Any] | None = None,
              fault: str = "", hold: tuple[str, ...] = (), book_pause: tuple[str, ...] = (),
              tpause: tuple[str, ...] = (), sim_hold: tuple[str, ...] = (),
              umask: int = -1) -> w.Serve:
    """`umask` (>= 0): the child's inherited umask (CPO-R3 rows use a permissive 0o000)."""
    bar = tmp_path / f"bar-{name}"
    bar.mkdir(parents=True)
    BARS.append(bar)
    port = w.free_port() if port is None else port
    payload = json.dumps({"bar": str(bar), "environ": env, "src": str(s.SRC),
                          "argv": ["--port", str(port), *argv], "fault": fault,
                          "hold": list(hold), "book_pause": list(book_pause),
                          "tpause": list(tpause), "sim_hold": list(sim_hold),
                          "cpo": cpo or {}})
    out = (bar / "out.txt").open("wb")
    proc = subprocess.Popen([sys.executable, "-B", "-P", str(CHILD), payload], env=src_env(),
                            stdout=out, stderr=subprocess.STDOUT, umask=umask)
    s.CHILDREN.append(proc)
    sv = w.Serve(proc, bar, port, Path(env["VBC_RUN_DIR"]))
    w.SERVES.append(sv)
    return sv


def child_origins(sv: w.Serve) -> dict[str, Any]:
    f = sv.bar / "origins.json"
    w.until(lambda: f.exists() or sv.proc.poll() is not None, 60, "origins.json")
    assert f.exists(), sv.out()[-2000:]
    return dict(json.loads(f.read_text()))


def assert_child_origin(sv: w.Serve) -> dict[str, Any]:
    o = child_origins(sv)
    src = str(Path(s.SRC).resolve())
    for key in ("haloflow", "vbc_control", "vbc_ops", "vbc_serve"):
        assert str(Path(o[key]).resolve()).startswith(src), (key, o, src)
    assert o["flags_safe_path"] is True and o["flags_isolated"] is False, o
    return o


@dataclass(frozen=True)
class Event:
    name: str
    mono: float
    info: dict[str, Any]


def mtrace(sv: w.Serve) -> list[Event]:
    f = sv.bar / "mtrace.txt"
    out: list[Event] = []
    for ln in (f.read_text().splitlines() if f.exists() else []):
        parts = ln.split("\t")
        if len(parts) != 3:
            continue                                 # a line still being written
        try:
            out.append(Event(parts[0], float(parts[1]), dict(json.loads(parts[2]))))
        except ValueError:
            continue
    return out


def events(sv: w.Serve, name: str) -> list[Event]:
    return [e for e in mtrace(sv) if e.name == name]


def first(sv: w.Serve, name: str) -> Event | None:
    found = events(sv, name)
    return found[0] if found else None


def wait_event(sv: w.Serve, name: str, timeout: float = 60) -> Event:
    def got() -> Event | None:
        e = first(sv, name)
        if e is None and sv.proc.poll() is not None:
            raise AssertionError(f"child exited rc={sv.proc.returncode} before {name}:"
                                 f" {sv.out()[-2000:]}")
        return e
    return w.until(got, timeout, name)  # type: ignore[no-any-return]


CLI_WRAPPER: Final = HERE / "vbc_cpo_cli.py"


@dataclass(frozen=True)
class CliRun:
    """One CLI process. `t0`/`t1`: the parent's monotonic time around the whole process;
    `main_t0`/`main_t1`: the wrapper's independent monotonic stamps immediately around
    `vbc_ops.main` (None if the wrapper wrote none)."""
    rc: int
    stdout: str
    stderr: str
    t0: float
    t1: float
    main_t0: float | None = None
    main_t1: float | None = None

    @property
    def duration(self) -> float:
        return self.t1 - self.t0

    @property
    def main_elapsed(self) -> float:
        assert self.main_t0 is not None and self.main_t1 is not None, self.stderr[-1500:]
        return self.main_t1 - self.main_t0

    def json_line(self) -> dict[str, Any]:
        lines = [ln for ln in self.stdout.splitlines() if ln.strip()]
        assert len(lines) == 1, (self.rc, self.stdout, self.stderr[-2000:])
        return dict(json.loads(lines[0]))


def _cli_argv(timing: Path, args: tuple[str, ...]) -> list[str]:
    return [sys.executable, "-B", "-P", str(CLI_WRAPPER), str(timing), *args]


def _timing_file(env: dict[str, str]) -> Path:
    return Path(env["VBC_RUN_DIR"]).parent / f"cli-timing-{uuid.uuid4().hex[:10]}.json"


def _with_timing(rc: int, out: str, err: str, t0: float, t1: float, timing: Path) -> CliRun:
    if timing.exists():
        tm = json.loads(timing.read_text())
        return CliRun(rc, out, err, t0, t1, float(tm["t0"]), float(tm["t1"]))
    return CliRun(rc, out, err, t0, t1)


def ops_cli(env: dict[str, str], *args: str, timeout: float = 120,
            cwd: Path | None = None) -> CliRun:
    full = {**env, **src_env()}
    timing = _timing_file(env)
    t0 = time.monotonic()
    p = subprocess.run(_cli_argv(timing, args), env=full,
                       cwd=str(cwd or Path(env["VBC_RUN_DIR"]).parent),
                       capture_output=True, text=True, timeout=timeout)
    return _with_timing(p.returncode, p.stdout, p.stderr, t0, time.monotonic(), timing)


@dataclass
class BgCli:
    proc: subprocess.Popen[str]
    t0: float
    timing: Path


def ops_cli_bg(env: dict[str, str], *args: str, cwd: Path | None = None) -> BgCli:
    full = {**env, **src_env()}
    timing = _timing_file(env)
    t0 = time.monotonic()
    p = subprocess.Popen(_cli_argv(timing, args), env=full,
                         cwd=str(cwd or Path(env["VBC_RUN_DIR"]).parent),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    s.CHILDREN.append(p)  # type: ignore[arg-type]
    return BgCli(p, t0, timing)


def finish(bg: BgCli, timeout: float = 120) -> CliRun:
    out, err = bg.proc.communicate(timeout=timeout)
    return _with_timing(int(bg.proc.returncode), out, err, bg.t0, time.monotonic(), bg.timing)


# ---- contractual stop-client values, pinned here independently of vbc_ops (Codex CPO-R2)
STOP_TIMEOUT_AT_S: Final = 63.0      # plan 1.4: lock wait ends at start + 63 s
STOP_OVERALL_S: Final = 75.0         # plan 1.4: the success path's overall bound, probes included
EXIT_STOP_TIMEOUT: Final = 4
EXIT_STOPPED_UNCONFIRMED: Final = 5
EXIT_UNREACHABLE: Final = 6
REPORT_SLACK_S: Final = 0.25         # elapsed_s is taken inside main: within [E - slack, E]


def check_stop_timeout(rc: int, out: dict[str, Any], main_elapsed: float) -> None:
    """STOP_TIMEOUT judged on INDEPENDENT observations: the wrapper's monotonic time around
    `vbc_ops.main` must lie in [63, 64), and the CLI's own `elapsed_s` must agree with it (not
    above it, at most REPORT_SLACK_S below it). Neither bound comes from vbc_ops."""
    assert rc == EXIT_STOP_TIMEOUT, (rc, out)
    assert (out.get("result"), out.get("reply")) == ("STOP_TIMEOUT", "none"), out
    assert STOP_TIMEOUT_AT_S <= main_elapsed < STOP_TIMEOUT_AT_S + 1, main_elapsed
    reported = out.get("elapsed_s")
    assert isinstance(reported, (int, float)), out
    assert main_elapsed - REPORT_SLACK_S <= reported <= main_elapsed, (reported, main_elapsed)


def check_stop_success_bound(run: CliRun) -> None:
    """The success/probe path keeps the overall 75 s bound (independent wrapper time), and the
    reported elapsed time agrees with it."""
    out = run.json_line()
    assert run.main_elapsed < STOP_OVERALL_S, run.main_elapsed
    reported = out.get("elapsed_s")
    assert isinstance(reported, (int, float)), out
    assert run.main_elapsed - REPORT_SLACK_S <= reported <= run.main_elapsed, \
        (reported, run.main_elapsed)


def cli_origin(env: dict[str, str]) -> str:
    """Where the CLI wrapper (`python -B -P vbc_cpo_cli.py`, the interpreter and environment of
    every CLI row) imports vbc_ops from: must be the worktree. Runs `vbc_ops` with no arguments
    (USAGE, exit 2, no I/O) and reads the origin the wrapper recorded."""
    timing = _timing_file(env)
    p = subprocess.run(_cli_argv(timing, ()), env={**env, **src_env()},
                       cwd=str(Path(env["VBC_RUN_DIR"]).parent), capture_output=True, text=True,
                       timeout=60)
    assert p.returncode == 2 and timing.exists(), (p.returncode, p.stdout, p.stderr[-1500:])
    origin = str(json.loads(timing.read_text())["origin"])
    assert str(Path(origin).resolve()).startswith(str(Path(s.SRC).resolve())), (origin, p.stderr)
    return origin


def assert_cli_runs_skeleton_free(run: CliRun) -> None:
    """A CLI result that is a real answer, not the CP-O skeleton (red witness check)."""
    assert SKELETON not in run.stderr, ("CP-O skeleton", run.rc, run.stderr[-1500:])


def socket_path(rd: Path) -> Path:
    return rd / SOCKET_NAME


def raw_request(path: Path, data: bytes, *, timeout: float = 10,
                shut_write: bool = False) -> bytes:
    """Send `data` on a new connection and read the reply until EOF or timeout."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sk:
        sk.settimeout(timeout)
        sk.connect(str(path))
        sk.sendall(data)
        if shut_write:
            sk.shutdown(socket.SHUT_WR)
        chunks: list[bytes] = []
        with contextlib.suppress(TimeoutError, ConnectionResetError):
            while True:
                b = sk.recv(4096)
                if not b:
                    break
                chunks.append(b)
        return b"".join(chunks)


def reply_of(raw: bytes) -> dict[str, Any]:
    lines = raw.split(b"\n")
    assert len(lines) == 2 and lines[1] == b"", raw
    return dict(json.loads(lines[0]))


def socket_ready(sv: w.Serve, timeout: float = 15) -> Path:
    """The control socket (an AF_UNIX socket) exists while RUNNING (asserted after
    `sv.running()`; the host starts right after RUNNING, so 15 s is ample)."""
    import stat

    p = socket_path(sv.rd)

    def live() -> bool:
        return (p.exists() and stat.S_ISSOCK(os.lstat(p).st_mode)) or sv.proc.poll() is not None
    with contextlib.suppress(AssertionError):
        w.until(live, timeout, "control socket")
    assert p.exists() and stat.S_ISSOCK(os.lstat(p).st_mode), \
        ("no control socket while RUNNING", sv.proc.poll(), sv.out()[-1500:])
    assert_socket_authority(p)
    return p


def assert_socket_authority(p: Path) -> None:
    """Plan 6 (Codex CPO-R3): the live control socket is an AF_UNIX socket owned by the
    effective uid with mode exactly 0600."""
    import stat

    st = os.lstat(p)
    assert stat.S_ISSOCK(st.st_mode), oct(st.st_mode)
    assert st.st_uid == os.geteuid(), (st.st_uid, os.geteuid())
    assert stat.S_IMODE(st.st_mode) == 0o600, oct(stat.S_IMODE(st.st_mode))


CONTROLLED_ARGV: Final = ("--controlled-test",)
OPERATOR_LINE: Final = "vbc_serve: stopped: drained RUNTIME_STOPPED OPERATOR_STOP"
SNAP_TABLES: Final = ("m05_vb_operations", "m05_vb_items", "m05_vb_call_sessions",
                      "m05_vb_offers", "m05_vbc_calls", "m05_vbc_tool_calls",
                      "m05_vbc_reconciliations")


@dataclass
class Booted:
    inst: Any
    env: dict[str, str]
    sv: w.Serve
    lifespan: str
    sock: Path


def env_for(inst: Any, tmp_path: Path, *, controlled: bool) -> dict[str, str]:
    return w.vbc_env(inst, tmp_path, **({"VBC_CONTROLLED_TEST": "1"} if controlled else {}))


def boot(inst: Any, tmp_path: Path, name: str = "a", *, controlled: bool = False,
         env: dict[str, str] | None = None, **kw: Any) -> Booted:
    """A CP-O child on `inst`: origins checked, RUNNING, then the control socket exists (the
    first CP-O witness of most rows)."""
    env = env_for(inst, tmp_path, controlled=controlled) if env is None else env
    sv = cpo_serve(env, tmp_path, name, argv=CONTROLLED_ARGV if controlled else (), **kw)
    assert_child_origin(sv)
    la = sv.running()
    return Booted(inst, env, sv, la, socket_ready(sv))


def encode(obj: Any) -> bytes:
    return json.dumps(obj, separators=(",", ":")).encode() + b"\n"


def req(sock: Path, obj: Any, *, timeout: float = 10) -> dict[str, Any]:
    """One request (an object, or exact bytes) -> its one reply line."""
    data = obj if isinstance(obj, bytes) else encode(obj)
    return reply_of(raw_request(sock, data, timeout=timeout))


def status(sock: Path) -> dict[str, Any]:
    return req(sock, {"cmd": "status"})


def latches(sock: Path) -> dict[str, Any]:
    st = status(sock)
    assert st.get("mode") == "controlled", st
    return dict(st["latches"])


IDLE_LATCHES: Final = {"a7_armed": False, "attribution_closed": False, "book_held": False,
                       "a6b_pending": False, "a6b_result": None}


def snapshot(inst: Any) -> dict[str, list[str]]:
    """Every row of the tables a control command could change (whole rows, as jsonb text)."""
    import el4_support as e4

    return {t: sorted(str(r[0]) for r in e4.q(inst, "SELECT to_jsonb(x)::text FROM {s}."
                                                    + t + " AS x")) for t in SNAP_TABLES}


def cli_msg(run: CliRun) -> str:
    return f"rc={run.rc} stdout={run.stdout[-600:]!r} stderr={run.stderr[-1500:]!r}"


def seed_unresolved(inst: Any) -> tuple[str, str, str]:
    """W11's seed (FIXTURE, superuser, replica role): a PENDING_STAFF session with one
    UNRESOLVED op of a foreign worker and its OPEN item; the simulator holds no appointment for
    it (a reconcile finds 0 matches). Run after `e4.first_start`. Returns (op, item, session)."""
    from datetime import UTC, datetime

    t0 = datetime.now(UTC)
    sid, stmt = w.vb1_session(inst, t0, "PENDING_STAFF", terminal=True)
    op, op_stmts = w.vb1_op(sid, t0, "UNRESOLVED", lease_until=None)
    item = str(uuid.uuid4())
    w.admin_tx(inst, [stmt, *op_stmts,
                      ("UPDATE {s}.m05_vb_call_sessions SET last_op_id = %s WHERE session_id = %s",
                       (op, sid)),
                      ("INSERT INTO {s}.m05_vb_items (item_id, clinic_id, session_id, reason,"
                       " discriminator, op_id, created_at) VALUES (%s,%s,%s,"
                       "'write_unconfirmed_ambiguous','',%s,%s)", (item, w.CLINIC, sid, op, t0))])
    return op, item, sid


def sim_reads(sv: w.Serve) -> list[Event]:
    return [e for e in mtrace(sv) if e.name.startswith("sim.read ")]


def items_of(inst: Any, op: str) -> list[tuple[Any, ...]]:
    import el4_support as e4

    return e4.q(inst, "SELECT t.item_id::text, t.reason, to_jsonb(t)::text"
                      " FROM {s}.m05_vb_items AS t WHERE t.op_id = %s", (op,))


def a7_unresolved(b: Booted) -> tuple[str, str]:
    """O3 steps 1-2 through `vbc_ops` and the real listener, each asserted at its own step:
    arm-a7; a book over HTTP is held by the attribution latch -> the caller hears
    UNRESOLVED_TEXT, the op is UNRESOLVED with its item, the session PENDING_STAFF, exactly one
    simulator write and NO inner read; then release-attribution. Returns (op, call_id)."""
    import el4_support as e4

    run = ops_cli(b.env, "arm-a7")
    assert run.rc == 0, cli_msg(run)
    assert run.json_line() == {"armed": "attribution_hold"}, cli_msg(run)
    assert latches(b.sock)["a7_armed"] is True
    call_id = str(uuid.uuid4())
    w.drive_to_offers(b.sv.port, b.inst, call_id)
    reads_before = len(sim_reads(b.sv))
    code, reply = w.post(b.sv.port, w.tool_calls(call_id, ("tc-book", "book", {"option": 1})))
    assert code == 200, (code, reply)
    # CP-O amendment A-O2: the caller result is VB1's unresolved sentence followed by its staff
    # callback sentence (as CP-R W8(d) checks): the prefix, never a booking sentence
    heard = w.result_text(reply, "tc-book")
    assert heard.startswith(w.UNRESOLVED_TEXT) and w.BOOKED_PREFIX not in heard, reply
    [(op, state, _ref, _origin)] = w.ops(b.inst)
    assert state == "UNRESOLVED", w.ops(b.inst)
    assert len(items_of(b.inst, op)) == 1, items_of(b.inst, op)
    [(_, _, _, _, sid)] = w.calls(b.inst, call_id)
    assert e4.q(b.inst, "SELECT status FROM {s}.m05_vb_call_sessions WHERE session_id = %s",
                (sid,)) == [("PENDING_STAFF",)]
    assert b.sv.trace().count("sim.book") == 1
    assert len(sim_reads(b.sv)) == reads_before, sim_reads(b.sv)[reads_before:]
    assert latches(b.sock) == {**IDLE_LATCHES, "attribution_closed": True}
    run = ops_cli(b.env, "release-attribution")
    assert run.rc == 0, cli_msg(run)
    assert run.json_line() == {"released": "attribution_hold"}, cli_msg(run)
    assert latches(b.sock) == IDLE_LATCHES
    return str(op), call_id


def reconciliations(inst: Any) -> list[tuple[Any, ...]]:
    import el4_support as e4

    return e4.q(inst, "SELECT op_id::text, item_id::text, appointment_ref, probe_record_id"
                      " FROM {s}.m05_vbc_reconciliations")


class StatementLog:
    """Row-local PostgreSQL statement logging (CPO-D3)."""

    PREFIX: Final = "%m [%p] app=%a "

    def __init__(self, pg: s.PgCluster) -> None:
        self.pg = pg
        self.path = pg.root / "log"
        with pg.connect("postgres") as c:
            c.execute("ALTER SYSTEM SET log_statement = 'all'")
            c.execute(f"ALTER SYSTEM SET log_line_prefix = '{self.PREFIX}'")
            c.execute("SELECT pg_reload_conf()")
        self.marker = f"cpo_log_probe_{uuid.uuid4().hex[:12]}"
        app = "cpo-log-probe"

        def seen() -> bool:
            with self.pg.connect("postgres", ) as c2:
                c2.execute("SELECT set_config('application_name', %s, false)", (app,))
                c2.execute(f"SELECT '{self.marker}'")
            return any(self.marker in ln and f"app={app} " in ln for ln in self.lines())
        w.until(seen, 30, "statement log positive control")

    def lines(self) -> list[str]:
        return self.path.read_text(errors="replace").splitlines() if self.path.exists() else []

    def retain(self, dest_bar: Path) -> str:
        """Copy the complete statement log into a child's barrier directory (retained with it,
        CPO-R4) BEFORE the fixture removes the cluster; returns its sha256."""
        import hashlib

        data = self.path.read_bytes() if self.path.exists() else b""
        (dest_bar / "postgresql-statement.log").write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        (dest_bar / "postgresql-statement.log.sha256").write_text(digest + "\n")
        return digest

    def retain_at_teardown(self, request: Any, tmp_path: Path) -> Path:
        """Register retention of the complete log for this row (CPO-R4): at the row's teardown
        (pass or fail, before the cluster fixture is finalised) the log and its sha256 go to
        `tmp_path/bar-statement-log`, a retained barrier directory (copied by the CPO_RETAIN_DIR
        retention with the child directories)."""
        dest = tmp_path / "bar-statement-log"
        dest.mkdir(parents=True, exist_ok=True)
        BARS.append(dest)
        request.addfinalizer(lambda: self.retain(dest))
        return dest

    def statements(self, application_name: str, needle: str) -> list[str]:
        tag = f"app={application_name} "
        return [ln for ln in self.lines() if tag in ln and needle in ln
                and ("statement:" in ln or "execute" in ln)]
