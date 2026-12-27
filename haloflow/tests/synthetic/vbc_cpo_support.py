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

import contextlib
import json
import os
import socket
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import b2_support as s
import test_vbc_wire_postgres as w

HERE: Final = Path(__file__).resolve().parent
CHILD: Final = HERE / "vbc_cpo_child.py"
SKELETON: Final = "VBC CP-O skeleton"
SOCKET_NAME: Final = "vbc-control.sock"


def src_env() -> dict[str, str]:
    """The interpreter environment that binds a child to THIS worktree's source."""
    return {"PATH": os.environ.get("PATH", ""), "LC_ALL": os.environ.get("LC_ALL") or "C",
            "PYTHONPATH": str(s.SRC)}


def cpo_serve(env: dict[str, str], tmp_path: Path, name: str, *, port: int | None = None,
              argv: tuple[str, ...] = (), cpo: dict[str, Any] | None = None,
              fault: str = "", hold: tuple[str, ...] = (), book_pause: tuple[str, ...] = (),
              tpause: tuple[str, ...] = (), sim_hold: tuple[str, ...] = ()) -> w.Serve:
    bar = tmp_path / f"bar-{name}"
    bar.mkdir(parents=True)
    port = w.free_port() if port is None else port
    payload = json.dumps({"bar": str(bar), "environ": env, "src": str(s.SRC),
                          "argv": ["--port", str(port), *argv], "fault": fault,
                          "hold": list(hold), "book_pause": list(book_pause),
                          "tpause": list(tpause), "sim_hold": list(sim_hold),
                          "cpo": cpo or {}})
    out = (bar / "out.txt").open("wb")
    proc = subprocess.Popen([sys.executable, "-B", "-P", str(CHILD), payload], env=src_env(),
                            stdout=out, stderr=subprocess.STDOUT)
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


@dataclass(frozen=True)
class CliRun:
    rc: int
    stdout: str
    stderr: str
    t0: float
    t1: float

    @property
    def duration(self) -> float:
        return self.t1 - self.t0

    def json_line(self) -> dict[str, Any]:
        lines = [ln for ln in self.stdout.splitlines() if ln.strip()]
        assert len(lines) == 1, (self.rc, self.stdout, self.stderr[-2000:])
        return dict(json.loads(lines[0]))


def ops_cli(env: dict[str, str], *args: str, timeout: float = 120,
            cwd: Path | None = None) -> CliRun:
    full = {**env, **src_env()}
    t0 = time.monotonic()
    p = subprocess.run([sys.executable, "-B", "-P", "-m", "haloflow.m05.vbc_ops", *args],
                       env=full, cwd=str(cwd or Path(env["VBC_RUN_DIR"]).parent),
                       capture_output=True, text=True, timeout=timeout)
    return CliRun(p.returncode, p.stdout, p.stderr, t0, time.monotonic())


def ops_cli_bg(env: dict[str, str], *args: str, cwd: Path | None = None
               ) -> tuple[subprocess.Popen[str], float]:
    full = {**env, **src_env()}
    t0 = time.monotonic()
    p = subprocess.Popen([sys.executable, "-B", "-P", "-m", "haloflow.m05.vbc_ops", *args],
                         env=full, cwd=str(cwd or Path(env["VBC_RUN_DIR"]).parent),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    s.CHILDREN.append(p)  # type: ignore[arg-type]
    return p, t0


def finish(p: subprocess.Popen[str], t0: float, timeout: float = 120) -> CliRun:
    out, err = p.communicate(timeout=timeout)
    return CliRun(int(p.returncode), out, err, t0, time.monotonic())


def cli_origin(env: dict[str, str]) -> str:
    """Where `python -B -P` with this environment imports vbc_ops from (must be the worktree)."""
    p = subprocess.run([sys.executable, "-B", "-P", "-c",
                        "import haloflow.m05.vbc_ops as m; print(m.__file__)"],
                       env={**env, **src_env()}, cwd=str(Path(env["VBC_RUN_DIR"]).parent),
                       capture_output=True, text=True, timeout=60)
    origin = p.stdout.strip()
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


def socket_ready(sv: w.Serve, timeout: float = 60) -> Path:
    """The control socket exists while RUNNING (asserted after `sv.running()`)."""
    p = socket_path(sv.rd)
    w.until(lambda: p.exists() or sv.proc.poll() is not None, timeout, "control socket")
    assert p.exists(), ("no control socket while RUNNING", sv.out()[-1500:])
    return p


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

    def statements(self, application_name: str, needle: str) -> list[str]:
        tag = f"app={application_name} "
        return [ln for ln in self.lines() if tag in ln and needle in ln
                and ("statement:" in ln or "execute" in ln)]
