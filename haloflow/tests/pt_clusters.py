"""PT: one disposable PostgreSQL 17 cluster per xdist worker (PT CP0 v1r4, D1-D6).

Registered from ``tests/conftest.py`` by one tryfirst ``pytest_configure``. Inert unless
``HALOFLOW_TEST_WORKERS`` is present in the environment or ``-n`` is given.

Opt-in (controller, configure time). ``HALOFLOW_TEST_WORKERS=N`` together with ``-n N``
opts in. Every other combination (``-n`` without the variable, a different ``-n``, ``-n
auto``/``logical``, the variable without ``-n``, the variable set to the empty string) is a
usage error (pytest exit 4, message starting ``PT:``) before any cluster or connection.

Controller lifecycle (D1, D5). Under ``<root>/haloflow-pt-XXXXXXXX`` (``root`` =
``HALOFLOW_TEST_PT_ROOT``, else ``$RUNNER_TEMP``, else ``/tmp``) the controller takes an
exclusive ``flock`` on ``controller.lock`` (held until its cleanup is finished; the kernel
releases it on any death, which is the only liveness signal ``scripts/pt_clean.py`` uses),
writes ``invocation.json``, creates one cluster per worker in ``w<i>/`` (port random in
20000-29999, bind-checked on 127.0.0.1, then ``pg_ctl start``; at most 3 attempts per
cluster, then the run fails), stores the invocation token in ``postgres.public.pt_owner``
of each cluster, publishes ``manifest.json`` with ``os.replace`` only after every cluster is
ready, re-reads and validates it centrally (distinct ports and system identifiers, token,
PostgreSQL >= 17), records and removes the inherited service URLs from ``os.environ`` and
only then lets xdist spawn the workers. Any failure stops and removes what was created and
fails the run before any test. At unconfigure (normal end, SIGTERM, SIGINT; atexit as a
backstop) it stops every cluster, writes the optional evidence file
(``HALOFLOW_TEST_PT_EVIDENCE``), removes the directory and releases the lock.

Worker binding (configure time, before any test module is imported). Both URL variables
must be absent on arrival; the worker selects its manifest entry, connects to the bind
target, verifies the system identifier and the token, marks the entry consumed (a second
bind is refused) and sets ``HALOFLOW_TEST_DATABASE_URL`` and
``HALOFLOW_MIGRATION_DATABASE_URL`` to its own cluster.

Fault seams (used only by ``tests/pt/pt_inject.py``): ``_initdb``, ``_start_cluster``,
``_choose_port``, ``_publish_manifest``, ``_bind_target``, ``bind_worker``,
``_select_entry`` and ``_consume``; the code below always calls them through this module.
"""

from __future__ import annotations

import atexit
import contextlib
import fcntl
import json
import os
import random
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import IO, Any

import pytest

WORKERS_ENV = "HALOFLOW_TEST_WORKERS"
MANIFEST_ENV = "HALOFLOW_TEST_PT_MANIFEST"
TOKEN_ENV = "HALOFLOW_TEST_PT_TOKEN"
EVIDENCE_ENV = "HALOFLOW_TEST_PT_EVIDENCE"
ROOT_ENV = "HALOFLOW_TEST_PT_ROOT"
IGNORED_ENV = "HALOFLOW_TEST_SERIAL_URL_IGNORED"
CRASH_ENV = "HALOFLOW_TEST_PT_CRASH_CONTROL"  # A3 only; see _crash_spec
URL_VARS = ("HALOFLOW_TEST_DATABASE_URL", "HALOFLOW_MIGRATION_DATABASE_URL")
WORKER_ENV = "PYTEST_XDIST_WORKER"
PREFIX = "haloflow-pt-"
DBNAME = "haloflow_test_pt"
PORT_RANGE = (20000, 29999)
START_ATTEMPTS = 3
MIN_SERVER_VERSION = 170000
SOCKET_PREFIX = "haloflow-pts-"
SOCKET_OWNER_FILE = "pt-owner.json"  # R2: binds a short socket root to its invocation
# sun_path size (including the terminating NUL): 104 on macOS/BSD, 108 on Linux.
SOCKET_PATH_LIMIT = 104 if sys.platform == "darwin" else 108


class PTError(Exception):
    """A PT lifecycle or binding failure; reported with a ``PT:`` prefix."""


def _usage(message: str) -> pytest.UsageError:
    return pytest.UsageError(f"PT: {message}")


def _pg_bin() -> Path:
    raw = os.environ.get("HALOFLOW_SYNTHETIC_PG_BIN", "")
    if not raw:
        raise PTError("HALOFLOW_SYNTHETIC_PG_BIN is required for parallel runs")
    path = Path(raw)
    for tool in ("initdb", "pg_ctl", "postgres"):
        if not (path / tool).exists():
            raise PTError(f"{tool} not found in HALOFLOW_SYNTHETIC_PG_BIN={raw}")
    return path


def _redact(url: str) -> str:
    return re.sub(r"(://[^:/@\s]+):[^@\s]*@", r"\1:***@", url)


# ---------------------------------------------------------------------------- opt-in ----


def _raw_n_values(config: pytest.Config) -> list[str]:
    args = list(config.invocation_params.args)
    values: list[str] = []
    for index, arg in enumerate(args):
        if arg in ("-n", "--numprocesses") and index + 1 < len(args):
            values.append(str(args[index + 1]))
        elif arg.startswith("--numprocesses="):
            values.append(arg.split("=", 1)[1])
        elif arg.startswith("-n") and len(arg) > 2:
            values.append(arg[2:])
    addopts = os.environ.get("PYTEST_ADDOPTS", "")
    values += re.findall(r"(?:-n\s*|--numprocesses[=\s])(\S+)", addopts)
    return values


def _requested_workers(config: pytest.Config) -> int | None:
    """None when xdist is off; otherwise the worker count; raises on auto/logical."""

    for value in _raw_n_values(config):
        if value in ("auto", "logical"):
            raise _usage(f"-n {value} is not allowed; use -n <N> with {WORKERS_ENV}=<N>")
    try:
        numprocesses = config.getoption("numprocesses")
    except ValueError:
        return None
    if numprocesses in (None, 0):
        return None
    return int(numprocesses)


def _opt_in(config: pytest.Config) -> int | None:
    """Apply the opt-in rules; returns N when opted in, None for an inert serial run."""

    present = WORKERS_ENV in os.environ
    raw = os.environ.get(WORKERS_ENV, "")
    n = _requested_workers(config)
    if present and raw.strip() == "":
        raise _usage(f"{WORKERS_ENV} is set but empty")
    if not present:
        if n is not None:
            raise _usage(f"-n {n} requires {WORKERS_ENV}={n} (parallel runs must opt in)")
        return None
    if not raw.isdigit() or int(raw) < 1:
        raise _usage(f"{WORKERS_ENV}={raw!r} is not a positive integer")
    if n is None:
        raise _usage(f"{WORKERS_ENV}={raw} requires -n {raw}")
    if n != int(raw):
        raise _usage(f"{WORKERS_ENV}={raw} does not match -n {n}")
    return n


# ------------------------------------------------------------------ cluster seams -------


def _run(args: list[str], what: str) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(args, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise PTError(f"{what} failed (exit {proc.returncode}): {proc.stdout}{proc.stderr}")
    return proc


def _initdb(data_dir: Path) -> None:
    _run(
        [str(_pg_bin() / "initdb"), "-D", str(data_dir), "-A", "trust", "-U", "postgres",
         "-E", "UTF8", "--locale=C", "--no-sync", "--no-instructions"],
        f"initdb {data_dir}",
    )


def _choose_port() -> int:
    """A random port in 20000-29999 that binds on 127.0.0.1 now (not a reservation)."""

    for _ in range(200):
        port = random.randint(*PORT_RANGE)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
        return port
    raise PTError("no free candidate port in 20000-29999")


def _start_cluster(entry: dict[str, Any]) -> None:
    opts = (
        f"-c listen_addresses=127.0.0.1 -c port={entry['port']} "
        f"-c unix_socket_directories={entry['socket_dir']} -c fsync=off "
        "-c synchronous_commit=off -c full_page_writes=off -c max_connections=200"
    )
    _run(
        [str(_pg_bin() / "pg_ctl"), "-D", entry["data_dir"], "-l",
         str(Path(entry["data_dir"]).parent / "postgres.log"), "-w", "-t", "60", "-o", opts,
         "start"],
        f"pg_ctl start {entry['data_dir']} on port {entry['port']}",
    )


def _stop_cluster(data_dir: str, mode: str = "fast") -> bool:
    pid_file = Path(data_dir) / "postmaster.pid"
    if not pid_file.exists():
        return False
    subprocess.run(
        [str(_pg_bin() / "pg_ctl"), "-D", data_dir, "-m", mode, "-w", "-t", "60", "stop"],
        capture_output=True, text=True, check=False,
    )
    if _status(data_dir) != "stopped":
        subprocess.run(
            [str(_pg_bin() / "pg_ctl"), "-D", data_dir, "-m", "immediate", "-w", "stop"],
            capture_output=True, text=True, check=False,
        )
    return True


def _status(data_dir: str) -> str:
    """``running`` (pg_ctl status exit 0), ``stopped`` (exit 3, the documented "no server
    running") or ``unknown`` (any other result, e.g. an unreadable PID file). R1 (Codex
    3f8b0974): an inability to determine the state is never treated as stopped."""

    proc = subprocess.run(
        [str(_pg_bin() / "pg_ctl"), "-D", data_dir, "status"],
        capture_output=True, text=True, check=False,
    )
    if proc.returncode == 0:
        return "running"
    if proc.returncode == 3:
        return "stopped"
    return "unknown"


def _running(data_dir: str) -> bool:
    return _status(data_dir) == "running"


def _admin_url(entry: dict[str, Any], dbname: str = "postgres") -> str:
    return f"postgresql://postgres@127.0.0.1:{entry['port']}/{dbname}"


def _db_url(entry: dict[str, Any]) -> str:
    return _admin_url(entry, DBNAME)


def _prepare_cluster(entry: dict[str, Any], token: str) -> None:
    import psycopg

    with psycopg.connect(_admin_url(entry), autocommit=True) as conn:
        conn.execute(f"CREATE DATABASE {DBNAME}")
        conn.execute("CREATE TABLE public.pt_owner (token text NOT NULL)")
        conn.execute("INSERT INTO public.pt_owner (token) VALUES (%s)", (token,))
        row = conn.execute(
            "SELECT system_identifier, current_setting('server_version_num')::int "
            "FROM pg_control_system()"
        ).fetchone()
    assert row is not None
    entry["system_identifier"] = str(row[0])
    entry["pg_version"] = int(row[1])


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(data, handle, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _publish_manifest(path: Path, manifest: dict[str, Any]) -> None:
    _write_json_atomic(path, manifest)


def _query_one(url: str, statement: str) -> Any:
    import psycopg

    with psycopg.connect(url, autocommit=True, connect_timeout=10) as conn:
        row = conn.execute(statement).fetchone()
    return None if row is None else row[0]


def _validate_manifest(path: Path, token: str, count: int) -> dict[str, Any]:
    """Central validation of the published manifest, before any worker starts (L4)."""

    manifest: dict[str, Any] = json.loads(path.read_text())
    entries = manifest.get("workers", [])
    problems: list[str] = []
    if manifest.get("token") != token:
        problems.append("manifest token differs from the invocation token")
    if len(entries) != count:
        problems.append(f"manifest has {len(entries)} entries, expected {count}")
    ports = [e.get("port") for e in entries]
    if len(set(ports)) != len(ports):
        problems.append(f"duplicate port in manifest: {ports}")
    sysids = [e.get("system_identifier") for e in entries]
    if len(set(sysids)) != len(sysids):
        problems.append("duplicate system_identifier in manifest")
    for entry in entries:
        if int(entry.get("pg_version", 0)) < MIN_SERVER_VERSION:
            problems.append(f"w{entry.get('worker')}: PostgreSQL {entry.get('pg_version')} < 17")
    if not problems:
        for entry in entries:
            live = _query_one(_admin_url(entry), "SELECT token FROM public.pt_owner")
            if live != token:
                problems.append(f"w{entry['worker']}: pt_owner token differs")
            sysid = _query_one(
                _admin_url(entry), "SELECT system_identifier FROM pg_control_system()"
            )
            if str(sysid) != str(entry["system_identifier"]):
                problems.append(f"w{entry['worker']}: live system_identifier differs")
    if problems:
        raise PTError("manifest validation failed: " + "; ".join(problems))
    return manifest


# ------------------------------------------------------------------- controller ---------


class Invocation:
    def __init__(self, count: int) -> None:
        self.count = count
        base = os.environ.get(ROOT_ENV) or os.environ.get("RUNNER_TEMP") or "/tmp"
        self.dir = Path(tempfile.mkdtemp(prefix=PREFIX, dir=base))
        self.token = secrets.token_hex(16)
        self.lock_handle: IO[str] | None = None
        self.entries: list[dict[str, Any]] = []
        self.start_attempts: dict[str, int] = {}
        self.manifest: dict[str, Any] | None = None
        self.serial_url_ignored: str | None = None
        self.teardown: dict[str, Any] | None = None
        self.closed = False
        # Sockets live in w<i>/ when the path fits the platform limit; otherwise in one short
        # directory of this invocation (recorded, removed with it; pt_clean removes it too).
        probe = self.dir / "w0" / f".s.PGSQL.{PORT_RANGE[1]}"
        if len(os.fsencode(str(probe))) + 1 > SOCKET_PATH_LIMIT:
            self.socket_root: Path | None = Path(tempfile.mkdtemp(prefix=SOCKET_PREFIX, dir="/tmp"))
            # R2: the short root names its owner; pt_clean deletes it only on a token match.
            _write_json_atomic(
                self.socket_root / SOCKET_OWNER_FILE,
                {"token": self.token, "invocation": str(self.dir.resolve())},
            )
        else:
            self.socket_root = None

    def socket_dir(self, index: int) -> Path:
        if self.socket_root is None:
            return self.dir / f"w{index}"
        path = self.socket_root / f"w{index}"
        path.mkdir(mode=0o700, exist_ok=True)
        return path

    @property
    def data_dirs(self) -> list[str]:
        return [str(self.dir / f"w{i}" / "data") for i in range(self.count)]

    def _write_invocation(self) -> None:
        _write_json_atomic(self.dir / "invocation.json", self.info())

    def info(self) -> dict[str, Any]:
        return {
            "token": self.token,
            "controller_pid": os.getpid(),
            "created_at": self.created_at,
            "data_dirs": self.data_dirs,
            "socket_root": None if self.socket_root is None else str(self.socket_root),
            "serial_url_ignored": self.serial_url_ignored,
        }

    def start(self) -> None:
        handle = open(self.dir / "controller.lock", "a")  # noqa: SIM115 (held for life)
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.lock_handle = handle
        self.created_at = time.time()
        inherited = os.environ.get(URL_VARS[0])
        self.serial_url_ignored = _redact(inherited) if inherited else None
        self._write_invocation()
        for index in range(self.count):
            wdir = self.dir / f"w{index}"
            wdir.mkdir()
            data_dir = wdir / "data"
            module = sys.modules[__name__]
            module._initdb(data_dir)
            entry: dict[str, Any] = {
                "worker": index, "data_dir": str(data_dir),
                "socket_dir": str(self.socket_dir(index)),
            }
            for attempt in range(1, START_ATTEMPTS + 1):
                entry["port"] = module._choose_port()
                self.start_attempts[str(index)] = attempt
                try:
                    module._start_cluster(entry)
                    break
                except PTError as exc:
                    _stop_cluster(str(data_dir), "immediate")
                    if attempt == START_ATTEMPTS:
                        raise PTError(
                            f"cluster {index} did not start after {START_ATTEMPTS} attempts: "
                            f"{exc}"
                        ) from exc
            _prepare_cluster(entry, self.token)
            self.entries.append(entry)
        manifest = {"token": self.token, "workers": [dict(e) for e in self.entries]}
        path = self.dir / "manifest.json"
        sys.modules[__name__]._publish_manifest(path, manifest)
        self.manifest = _validate_manifest(path, self.token, self.count)
        for var in URL_VARS:
            os.environ.pop(var, None)
        if self.serial_url_ignored:
            os.environ[IGNORED_ENV] = self.serial_url_ignored
        os.environ[MANIFEST_ENV] = str(path)
        os.environ[TOKEN_ENV] = self.token

    def bind_log(self) -> list[dict[str, Any]]:
        log: list[dict[str, Any]] = []
        for path in sorted(self.dir.glob("w*/bind-*.json")):
            with contextlib.suppress(OSError, ValueError):
                log.append(json.loads(path.read_text()))
        return log

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        stopped: list[str] = []
        try:
            for data_dir in self.data_dirs:
                if Path(data_dir).exists() and _stop_cluster(data_dir):
                    stopped.append(data_dir)
            # R1 (Codex 3f8b0974): only affirmatively stopped clusters allow removal; a
            # running or undeterminable one keeps the whole invocation (and its socket root)
            # for diagnosis and explicit recovery, and the teardown is recorded as failed.
            status = {d: _status(d) for d in self.data_dirs if Path(d).exists()}
            still = [d for d, st in status.items() if st == "running"]
            unknown = [d for d, st in status.items() if st == "unknown"]
            bind_log = self.bind_log()
            removed = False
            if not still and not unknown:
                shutil.rmtree(self.dir, ignore_errors=True)
                removed = not self.dir.exists()
                if removed and self.socket_root is not None:
                    shutil.rmtree(self.socket_root, ignore_errors=True)
                    removed = not self.socket_root.exists()
            self.teardown = {
                "stopped": stopped, "removed": removed, "still_running": still,
                "unknown": unknown, "ok": removed and not still and not unknown,
            }
            target = os.environ.get(EVIDENCE_ENV)
            if target:
                evidence = {
                    **self.info(),
                    "manifest": self.manifest,
                    "teardown": self.teardown,
                    "bind_log": bind_log,
                    "start_attempts": self.start_attempts,
                    "manifest_path": str(self.dir / "manifest.json"),
                }
                Path(target).parent.mkdir(parents=True, exist_ok=True)
                _write_json_atomic(Path(target), evidence)
        finally:
            for key in (MANIFEST_ENV, TOKEN_ENV):
                os.environ.pop(key, None)
            if self.lock_handle is not None:
                with contextlib.suppress(OSError):
                    fcntl.flock(self.lock_handle.fileno(), fcntl.LOCK_UN)
                self.lock_handle.close()
                self.lock_handle = None


_INVOCATION: Invocation | None = None
_PREVIOUS_TERM: Any = None


def _on_sigterm(signum: int, frame: Any) -> None:
    raise KeyboardInterrupt(f"PT: controller received signal {signum}")


def _close_invocation() -> None:
    global _INVOCATION
    inv, _INVOCATION = _INVOCATION, None
    if inv is not None:
        inv.close()


def close_and_report(inv: Invocation, session: Any) -> bool:
    """Close ``inv``; on a failed teardown print a ``PT:`` line and make the pytest session
    fail (exit 3, INTERNAL_ERROR). Returns True when the teardown succeeded. R1 (Codex
    3f8b0974): a retained invocation is never reported as a clean run."""

    inv.close()
    teardown = inv.teardown or {}
    if teardown.get("ok") is True:
        return True
    print(
        f"PT: teardown failed; invocation kept at {inv.dir}: still running "
        f"{teardown.get('still_running')}, status unknown {teardown.get('unknown')}",
        file=sys.stderr,
    )
    session.exitstatus = pytest.ExitCode.INTERNAL_ERROR
    return False


def start_controller(count: int) -> Invocation:
    global _INVOCATION, _PREVIOUS_TERM
    inv = Invocation(count)
    _INVOCATION = inv
    atexit.register(_close_invocation)
    with contextlib.suppress(ValueError):  # not in the main thread
        _PREVIOUS_TERM = signal.signal(signal.SIGTERM, _on_sigterm)
    try:
        inv.start()
    except BaseException as exc:
        _close_invocation()
        if isinstance(exc, PTError):
            raise _usage(str(exc)) from exc
        raise
    return inv


# ---------------------------------------------------------------------- worker ----------


def _worker_index(worker_id: str) -> int:
    match = re.fullmatch(r"gw(\d+)", worker_id)
    if not match:
        raise PTError(f"unexpected xdist worker id {worker_id!r}")
    return int(match.group(1))


def _select_entry(manifest: dict[str, Any], worker_id: str) -> dict[str, Any]:
    index = _worker_index(worker_id)
    for entry in manifest["workers"]:
        if int(entry["worker"]) == index:
            return dict(entry)
    raise PTError(f"no manifest entry for worker {worker_id}")


def _bind_target(entry: dict[str, Any]) -> str:
    return _db_url(entry)


def _consume(entry: dict[str, Any]) -> None:
    marker = Path(entry["data_dir"]).parent / "consumed"
    try:
        fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError as exc:
        raise PTError(f"manifest entry w{entry['worker']} already consumed") from exc
    with os.fdopen(fd, "w") as handle:
        handle.write(f"{os.environ.get(WORKER_ENV, '?')} {os.getpid()}\n")


def bind_worker(config: pytest.Config) -> dict[str, Any]:
    worker_id = os.environ.get(WORKER_ENV, "")
    present = [v for v in URL_VARS if v in os.environ]
    if present:
        raise PTError(
            f"worker {worker_id}: unexpected external target in {', '.join(present)} "
            f"({_redact(os.environ[present[0]])}) before binding"
        )
    manifest_path = os.environ.get(MANIFEST_ENV)
    token = os.environ.get(TOKEN_ENV)
    if not manifest_path or not token:
        raise PTError(f"worker {worker_id}: {MANIFEST_ENV} or {TOKEN_ENV} missing")
    manifest = json.loads(Path(manifest_path).read_text())
    if manifest.get("token") != token:
        raise PTError(f"worker {worker_id}: manifest token differs from the invocation token")
    module = sys.modules[__name__]
    entry = module._select_entry(manifest, worker_id)
    url = module._bind_target(entry)
    admin = url.rsplit("/", 1)[0] + "/postgres"
    try:
        sysid = _query_one(url, "SELECT system_identifier FROM pg_control_system()")
        live_token = _query_one(admin, "SELECT token FROM public.pt_owner")
    except Exception as exc:  # noqa: BLE001 - any failure to verify is a refusal
        raise PTError(
            f"worker {worker_id}: bind target {_redact(url)} not verifiable: {exc}"
        ) from exc
    if str(sysid) != str(entry["system_identifier"]):
        raise PTError(
            f"worker {worker_id}: bind target {_redact(url)} has system_identifier {sysid}, "
            f"manifest says {entry['system_identifier']}"
        )
    if live_token != token:
        raise PTError(f"worker {worker_id}: bind target {_redact(url)} pt_owner token differs")
    module._consume(entry)
    for var in URL_VARS:
        os.environ[var] = url
    record = {
        "worker": worker_id,
        "entry": int(entry["worker"]),
        "system_identifier": str(sysid),
        "urls_absent_on_arrival": not present,
        "pid": os.getpid(),
    }
    bind_file = Path(entry["data_dir"]).parent / f"bind-{worker_id}-{os.getpid()}.json"
    with contextlib.suppress(OSError):
        _write_json_atomic(bind_file, record)
    return record


# ---------------------------------------------------------------------- hooks -----------


def _parallel_requested(config: pytest.Config) -> bool:
    """True when this process would start xdist workers (``-n`` or ``--tx`` with a dist
    mode); ``-n auto``/``logical`` raise the usual usage error."""

    if _requested_workers(config) is not None:
        return True
    try:
        tx = config.getoption("tx")
        dist = config.getoption("dist")
    except ValueError:
        return False
    return bool(tx) and dist != "no"


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    if hasattr(config, "workerinput"):
        # A genuine xdist worker (xdist gives every real worker a ``workerinput``). R3 (Codex
        # 3f8b0974): it must bind its own manifest entry; missing binding metadata is a
        # refusal, never a silent unbound run.
        global _real_worker
        _real_worker = True
        try:
            sys.modules[__name__].bind_worker(config)
        except PTError as exc:
            raise _usage(str(exc)) from exc
        return
    if os.environ.get(WORKER_ENV):
        # A pytest process started by a test running inside an xdist worker inherits that
        # worker's environment (PYTEST_XDIST_WORKER, the manifest and the bound URLs) but is
        # not itself a worker. Serially it runs against its parent worker's cluster and PT
        # neither binds nor opts in (F1). R3: it may never start workers of its own on that
        # inherited environment; a nested parallel run needs a clean environment and its own
        # opted-in invocation.
        if _parallel_requested(config):
            raise _usage(
                f"a parallel run (-n/--tx) with an inherited {WORKER_ENV}="
                f"{os.environ[WORKER_ENV]!r} is refused: it would start workers without an "
                "invocation of its own; start nested parallel runs from a clean environment"
            )
        return
    count = _opt_in(config)
    if count is None:
        if _parallel_requested(config):
            # R3: ``--tx`` starts real workers without ``-n``; they would have no invocation.
            raise _usage(f"--tx workers require -n <N> with {WORKERS_ENV}=<N> (opt-in)")
        if CRASH_ENV in os.environ:
            raise _usage(f"{CRASH_ENV} is set but this is not an opted-in parallel run")
        return
    _crash_spec()  # malformed values are a usage error before any worker starts
    start_controller(count)


_crash_finished = 0
_real_worker = False  # set in pytest_configure for a genuine xdist worker (has workerinput)


def _crash_spec() -> tuple[str, int] | None:
    """A3 crash control (PT CP0 A3): ``HALOFLOW_TEST_PT_CRASH_CONTROL=<worker id>:<k>`` makes
    that worker SIGKILL itself after its k-th finished test. Only `pt_accept.py a3` sets it;
    it is honoured only on an opted-in xdist worker and refused anywhere else."""
    raw = os.environ.get(CRASH_ENV)
    if raw is None:
        return None
    match = re.fullmatch(r"(gw\d+):([1-9]\d*)", raw)
    if match is None:
        raise _usage(f"{CRASH_ENV}={raw!r} is not <worker id>:<k>")
    return match.group(1), int(match.group(2))


@pytest.hookimpl(trylast=True)
def pytest_runtest_logfinish(nodeid: str, location: Any) -> None:
    global _crash_finished
    worker = os.environ.get(WORKER_ENV)
    if not _real_worker or not worker or CRASH_ENV not in os.environ \
            or WORKERS_ENV not in os.environ:
        return
    spec = _crash_spec()
    if spec is None or spec[0] != worker:
        return
    _crash_finished += 1
    if _crash_finished >= spec[1]:
        os.kill(os.getpid(), signal.SIGKILL)


@pytest.hookimpl(wrapper=True)
def pytest_sessionfinish(session: pytest.Session) -> Any:
    """Close the controller's invocation after every other sessionfinish implementation
    (xdist's node teardown included), so a failed teardown can still fail the session
    (R1). Unconfigure and atexit stay the backstop for interrupted runs."""

    global _INVOCATION
    try:
        return (yield)
    finally:
        inv, _INVOCATION = _INVOCATION, None
        if inv is not None:
            close_and_report(inv, session)


@pytest.hookimpl(trylast=True)
def pytest_unconfigure(config: pytest.Config) -> None:
    if os.environ.get(WORKER_ENV):
        return
    _close_invocation()
    if _PREVIOUS_TERM is not None:
        with contextlib.suppress(ValueError, TypeError):
            signal.signal(signal.SIGTERM, _PREVIOUS_TERM)
