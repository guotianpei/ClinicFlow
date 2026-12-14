"""Shared support for the PT (parallel tests) rows. Frozen with the tests at RED.

Contract pinned by these tests (PT CP0 v1r4, Codex ALIGN 652328a3):

Opt-in and binding (``tests/pt_clusters.py``, registered from ``tests/conftest.py``):
  * ``HALOFLOW_TEST_WORKERS=N`` together with ``-n N`` opts in. Any other combination
    (``-n`` without the variable, a different ``-n`` value, ``-n auto``, the variable without
    ``-n``, the variable set to the empty string) is a configure-time usage error: pytest
    exit 4 and a line starting ``PT:`` before any cluster is created or any connection made.
  * The controller records an inherited ``HALOFLOW_TEST_DATABASE_URL`` (password redacted)
    as ``serial_url_ignored`` and deletes ``HALOFLOW_TEST_DATABASE_URL`` and
    ``HALOFLOW_MIGRATION_DATABASE_URL`` from ``os.environ`` before workers are spawned.
  * Invocation directory ``<root>/haloflow-pt-XXXXXXXX`` (``root`` = ``HALOFLOW_TEST_PT_ROOT``,
    else ``$RUNNER_TEMP``, else ``/tmp``) holding ``invocation.json`` (``token``,
    ``controller_pid``, ``created_at``, ``data_dirs``, ``serial_url_ignored``),
    ``controller.lock`` (exclusive flock held for the controller's lifetime),
    ``manifest.json`` (published with ``os.replace`` only after every cluster is ready; one
    entry per worker: ``worker``, ``port``, ``socket_dir``, ``data_dir``,
    ``system_identifier``, ``pg_version``) and ``w<i>/`` per cluster.
  * One invocation token shared by all clusters of an invocation, stored in
    ``postgres.public.pt_owner(token)`` of each cluster; tokens differ across invocations.
  * Ports: random in 20000-29999, bind-checked on 127.0.0.1, then ``pg_ctl start``; at most
    3 attempts, then the run fails (never skips).
  * When ``HALOFLOW_TEST_PT_EVIDENCE`` names a file, the controller writes there at
    unconfigure a JSON copy of ``invocation.json`` plus ``manifest`` and ``teardown``
    (``{"stopped": [...], "removed": bool}``), ``bind_log`` (one entry per worker bind:
    ``worker``, ``system_identifier``, ``urls_absent_on_arrival``) and ``start_attempts``
    (cluster index as string -> number of ``pg_ctl start`` attempts).
  * ``scripts/pt_clean.py --root R [--older-than D] [--stop-orphans]`` prints a JSON list of
    ``{"path", "class", "action"}``; an orphan stopped and then removed in one run appears
    twice (``stopped`` then ``removed``). Liveness is the ``controller.lock`` flock only.
  * Each worker, in ``pytest_configure``, requires both URL variables absent on arrival,
    binds both from its manifest entry, verifies ``system_identifier`` and the token, and
    marks the entry consumed (``w<i>/consumed``); a second bind is refused.
  * Test-only fault seams (used only by ``tests/pt/pt_inject.py`` via ``PT_INJECT``):
    module-level functions ``_initdb(data_dir)``, ``_start_cluster(entry)``,
    ``_choose_port()``, ``_publish_manifest(path, manifest)``, ``_bind_target(entry)``,
    ``_select_entry(manifest, worker_id)`` (the manifest entry a worker binds and verifies
    against) and ``_consume(entry)`` (writes ``w<i>/consumed``, refusing an entry already
    consumed). ``bind_worker`` calls them in that order (RED r2, I3).

Node record under xdist (``ci/ci_pytest_nodes.py``): exactly the six keys; ``collected``
from ``pytest_xdist_node_collection_finished``; completeness problems appended to
``collection_errors`` as ``xdist: ...`` entries; metadata to ``CI_PYTEST_XDIST_FILE``
(``haloflow.pytest-xdist/v1``: ``workers``, ``crash_items``, ``starts``, ``problems``).
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

HALOFLOW = Path(__file__).resolve().parents[2]
TESTS = HALOFLOW / "tests"
SCRIPTS = HALOFLOW / "scripts"
PLUGIN_DIR = HALOFLOW / "ci"
PT_DIR = Path(__file__).resolve().parent
FIXTURES = PT_DIR / "fixtures"

PT_PATHS = (
    "tests/m01",
    "tests/m02",
    "tests/m05",
    "tests/platform",
    "tests/synthetic",
    "tests/rf",
    "tests/cs",
    "tests/pt",
)

# D6: always removed from a nested child's environment.
REMOVED_ENV_PREFIXES = ("PYTEST_XDIST_", "CI_PYTEST_")
REMOVED_ENV = (
    "PYTEST_ADDOPTS",
    "PYTEST_CURRENT_TEST",
    "HALOFLOW_TEST_WORKERS",
    "HALOFLOW_TEST_PT_MANIFEST",
    "HALOFLOW_TEST_PT_TOKEN",
    "HALOFLOW_TEST_DATABASE_URL",
    "HALOFLOW_MIGRATION_DATABASE_URL",
    "HALOFLOW_TEST_SERIAL_URL_IGNORED",
    "HALOFLOW_TEST_PT_EVIDENCE",
    "HALOFLOW_TEST_PT_ROOT",
    "PT_INJECT",
)
CARRIED_ENV = (
    "PATH",
    "HOME",
    "LANG",
    "HALOFLOW_SYNTHETIC_PG_BIN",
    "HALOFLOW_TEST_DISPOSABLE_CLUSTER",
)


def child_env(**explicit: str) -> dict[str, str]:
    """D6 nested-run environment: carried keys only, every outer PT/xdist/CI variable
    removed, then exactly the row's explicit settings."""

    env = {k: os.environ[k] for k in CARRIED_ENV if k in os.environ}
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    for key in list(env):
        if key in REMOVED_ENV or key.startswith(REMOVED_ENV_PREFIXES):
            del env[key]
    env.update(explicit)
    return env


def short_root(prefix: str) -> Path:
    """A new short temporary root (macOS socket limit), never a fixed path (D6)."""

    base = os.environ.get("PT_TMP_BASE", "/tmp")
    return Path(tempfile.mkdtemp(prefix=prefix, dir=base))


def pg_bin() -> Path:
    raw = os.environ.get("HALOFLOW_SYNTHETIC_PG_BIN", "")
    assert raw, "HALOFLOW_SYNTHETIC_PG_BIN is required for PT pg rows (never skipped)"
    path = Path(raw)
    for tool in ("initdb", "pg_ctl", "postgres"):
        assert (path / tool).exists(), f"{tool} missing under {path}"
    return path


def xdist_available() -> bool:
    try:
        import xdist  # noqa: F401
    except ImportError:
        return False
    return True


@dataclass
class Nested:
    rc: int
    stdout: str
    stderr: str
    workdir: Path
    nodes: Path
    session: Path
    junit: Path
    xdist: Path
    evidence: Path
    basetemp: Path
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def output(self) -> str:
        return self.stdout + self.stderr

    def record(self) -> dict[str, Any]:
        loaded: dict[str, Any] = json.loads(self.nodes.read_text())
        return loaded

    def metadata(self) -> dict[str, Any]:
        loaded: dict[str, Any] = json.loads(self.xdist.read_text())
        return loaded

    def pt_evidence(self) -> dict[str, Any]:
        loaded: dict[str, Any] = json.loads(self.evidence.read_text())
        return loaded


def write_files(workdir: Path, files: dict[str, str]) -> None:
    for name, body in files.items():
        path = workdir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)


# A synthetic conftest that loads the real PT plugin the way tests/conftest.py does
# (one tryfirst registration), so nested runs exercise the committed lifecycle code.
PT_CONFTEST = '''
import sys
sys.path.insert(0, {tests!r})
import pytest

@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    import pt_clusters
    if not config.pluginmanager.has_plugin("pt-clusters"):
        config.pluginmanager.register(pt_clusters, "pt-clusters")
'''


def pt_conftest() -> str:
    return PT_CONFTEST.format(tests=str(TESTS))


def run_nested(
    workdir: Path,
    files: dict[str, str],
    *,
    workers: int | None = None,
    n: str | None = None,
    dist: str = "loadfile",
    restart_zero: bool = True,
    env: dict[str, str] | None = None,
    plugins: tuple[str, ...] = ("ci_pytest_session", "ci_pytest_nodes"),
    extra_args: list[str] | None = None,
    targets: list[str] | None = None,
    tag: str = "run",
    with_pt: bool = True,
    ini: str | None = None,
    timeout: float = 600,
    spawn: bool = False,
    cwd: Path | None = None,
) -> Nested:
    """Run a real nested pytest on synthetic files with the D6 child environment.

    ``workers`` sets ``HALOFLOW_TEST_WORKERS``; ``n`` adds ``-n <n>`` (with ``--dist`` and,
    by default, ``--max-worker-restart=0``). Artifacts go under ``workdir``; the basetemp
    is a new short root, removed afterwards."""

    workdir.mkdir(parents=True, exist_ok=True)
    body = dict(files)
    if with_pt and "conftest.py" not in body:
        body["conftest.py"] = pt_conftest()
    write_files(workdir, body)
    if ini is not None:
        (workdir / "pytest.ini").write_text("[pytest]\n" + ini + "\n")
    out = workdir / tag
    out.mkdir(parents=True, exist_ok=True)
    nodes, session = out / "nodes.json", out / "session.json"
    junit, xd, evidence = out / "junit.xml", out / "xdist.json", out / "pt-evidence.json"
    basetemp = short_root("ptn-")
    explicit = {
        "PYTHONPATH": os.pathsep.join(
            [str(PLUGIN_DIR), str(TESTS), str(PT_DIR), str(workdir), str(HALOFLOW / "src")]
        ),
        "CI_PYTEST_SESSION_FILE": str(session),
        "CI_PYTEST_NODES_FILE": str(nodes),
        "CI_PYTEST_XDIST_FILE": str(xd),
        "HALOFLOW_TEST_PT_EVIDENCE": str(evidence),
    }
    if workers is not None:
        explicit["HALOFLOW_TEST_WORKERS"] = str(workers)
    explicit.update(env or {})
    # -P (RED r1): never prepend the child's cwd to sys.path. With cwd=haloflow/ the repo's
    # alembic/ package (it has __init__.py) shadowed the installed alembic in P3 at fb97a4a.
    args = [sys.executable, "-P", "-m", "pytest", "-q", "-rA", "-p", "no:cacheprovider"]
    if n is not None or workers is not None:
        args += ["-p", "xdist"]
    for plugin in plugins:
        args += ["-p", plugin]
    args += ["-o", "junit_family=xunit1", f"--junitxml={junit}", f"--basetemp={basetemp}"]
    if n is not None:
        args += ["-n", n, "--dist", dist]
        if restart_zero:
            args += ["--max-worker-restart=0"]
    args += extra_args or []
    args += (
        targets
        if targets is not None
        else sorted(k for k in files if Path(k).name.startswith("test_"))
    )
    nested = Nested(-1, "", "", workdir, nodes, session, junit, xd, evidence, basetemp)
    nested.extra["args"] = args
    nested.extra["env"] = child_env(**explicit)
    nested.extra["cwd"] = str(cwd or workdir)
    nested.extra["tag"] = tag
    # RED r2 (F5): the child runs in its own session so its whole process group (controller
    # and xdist workers) can be stopped and joined; it is registered before anything waits.
    owned = spawn_owned(
        "pytest", args, cwd=cwd or workdir, env=nested.extra["env"], out=out, tag=tag,
        settle=lambda failed: _settle(nested, pt_root_too=failed),
    )
    nested.extra["popen"] = owned.proc
    nested.extra["owned"] = owned
    if spawn:
        return nested
    return finish_spawned(nested, timeout=timeout)


# ---- process ownership and durable child evidence (RED r2/r3, Codex 47c1903b F5/F6,
# ---- fdb8be92 R1/R3) ---------------------------------------------------------------------
#
# Every nested command (pytest, the runner, the reach harness) is an ``Owned`` process: it
# starts in its own session (so its process group is exactly the child and its descendants
# that did not detach), is registered before anything waits on it, and stays registered
# until its whole group is verified empty. On a timeout or at a finalizer the group gets
# SIGTERM, then SIGKILL for whatever is left (also when the leader already exited), and the
# row fails if any member survives. Only then are postmasters under its roots stopped and
# rechecked and its basetemp removed. On a normal exit the group is not signalled: the L6
# rows deliberately observe what a killed controller leaves behind.

CURRENT_NODE = ""  # the running item's real node id, set by the ``pt_owned`` fixture (R3)


@dataclass(eq=False)
class Owned:
    kind: str
    args: list[str]
    cwd: str
    env: dict[str, str]
    tag: str
    out: Path
    proc: subprocess.Popen[str]
    settle: Callable[[bool], list[Path]]
    artifacts: Callable[[], list[Path]]
    handles: tuple[IO[str], IO[str]]
    how: str = ""


# RED r4 (Codex f7054c82 R1): after a normal leader exit, members still in the group get
# this long to leave by themselves (xdist workers do, once their controller's channel
# closes) before they are treated as a leak. No signal is sent within this window.
NORMAL_EXIT_DRAIN = 10.0


def _read_output(owned: Owned) -> tuple[str, str]:
    """Full stdout/stderr through the handles opened at spawn (RED r4, Codex f7054c82 R2):
    they stay readable even if a destructive child or fault removed the spool files."""

    texts = []
    for handle in owned.handles:
        handle.flush()
        handle.seek(0)
        texts.append(handle.read())
    return texts[0], texts[1]


def _close(owned: Owned) -> None:
    for handle in owned.handles:
        with contextlib.suppress(OSError):
            handle.close()


_OWNED: list[Owned] = []


def is_owned(run: Nested) -> bool:
    return any(o is run.extra.get("owned") for o in _OWNED)


def spawn_owned(
    kind: str, args: list[str], *, cwd: Path | str, env: dict[str, str], out: Path,
    tag: str = "", settle: Callable[[bool], list[Path]] | None = None,
    artifacts: Callable[[], list[Path]] | None = None,
) -> Owned:
    out.mkdir(parents=True, exist_ok=True)
    # Kept open (read/write) for the child's whole life: output survives an unlinked spool.
    so = (out / "stdout.txt").open("w+")
    se = (out / "stderr.txt").open("w+")
    proc = subprocess.Popen(
        args, cwd=cwd, env=env, stdout=so, stderr=se, text=True, start_new_session=True,
    )
    owned = Owned(kind, [str(a) for a in args], str(cwd), env, tag, out, proc,
                  settle or (lambda failed: []), artifacts or (lambda: []), (so, se))
    _OWNED.append(owned)
    return owned


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # a member exists (owned by someone else is impossible here)
        return True
    return True


def _group_gone(proc: subprocess.Popen[str], timeout: float) -> bool:
    import time

    deadline = time.monotonic() + timeout
    while True:
        proc.poll()  # reap the leader so it cannot keep the group alive as a zombie
        if proc.returncode is not None and not _group_alive(proc.pid):
            return True
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)


def _stop_group(proc: subprocess.Popen[str], grace: float = 15) -> str:
    """Stop the child's whole process group and verify it is empty. SIGTERM first, then
    SIGKILL for every member still present (whether or not the leader has exited). Raises if
    a member survives SIGKILL. Returns how the leader and the group ended."""

    import signal

    leader = "exited" if proc.poll() is not None else "running"
    if leader == "exited" and not _group_alive(proc.pid):
        return "exited; group empty"
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGTERM)
    if _group_gone(proc, grace):
        return f"{leader}; group terminated"
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGKILL)
    if _group_gone(proc, 30):
        return f"{leader}; group killed"
    raise AssertionError(f"process group {proc.pid} still has members after SIGKILL")


def finish_owned(owned: Owned, timeout: float) -> tuple[int, str, str, Path | None]:
    """Wait for an owned child; release ownership only once its whole group is empty.

    - Timeout or interruption: the group is stopped (SIGTERM, then SIGKILL) and verified
      empty; the row fails naming it.
    - Normal leader exit (RED r4, Codex f7054c82 R1): no signal is sent while remaining
      members leave by themselves within ``NORMAL_EXIT_DRAIN``. Members still present after
      that are a LEAK: they are stopped and verified gone, and the row fails naming it.
      A pg_ctl postmaster is in its own session, not in this group, so the L6 orphan
      observations are untouched.
    - In every case the full output (read through the spawn-time handles), command and exit
      are recorded BEFORE roots are settled, state is removed or the entry is released."""

    timed_out = False
    leak = ""
    try:
        owned.proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        owned.how = _stop_group(owned.proc)
    finally:
        if owned.proc.poll() is None:  # an exception other than the timeout
            owned.how = _stop_group(owned.proc)
    if not owned.how:  # normal leader exit
        if not _group_alive(owned.proc.pid):
            owned.how = "exited; group empty"
        elif _group_gone(owned.proc, NORMAL_EXIT_DRAIN):
            owned.how = "exited; group drained"
        else:
            leak = _stop_group(owned.proc)  # raises (entry kept) if a member survives
            owned.how = f"exited; LEAK: group members alive {NORMAL_EXIT_DRAIN}s after exit, {leak}"
    rc = owned.proc.returncode if owned.proc.returncode is not None else -1
    stdout, stderr = _read_output(owned)
    note = ("timeout; " if timed_out else "") + owned.how
    where = record_child(owned.kind, owned.args, owned.cwd, owned.env, rc, stdout, stderr,
                         tag=owned.tag, note=note, artifacts=owned.artifacts())
    left = owned.settle(timed_out or bool(leak))
    _OWNED.remove(owned)
    _close(owned)
    if timed_out:
        raise AssertionError(
            f"{owned.kind} run timed out after {timeout}s; child {owned.how} and joined; "
            f"postmasters stopped: {left}; outputs retained at {owned.out} and {where}"
        )
    if leak:
        raise AssertionError(
            f"{owned.kind} run exited but left live members in its process group: "
            f"{owned.how}; postmasters stopped: {left}; outputs retained at {owned.out} "
            f"and {where}"
        )
    return rc, stdout, stderr, where


def _settle(nested: Nested, *, pt_root_too: bool) -> list[Path]:
    """After the child is joined: stop and recheck every postmaster under its basetemp (and,
    when ``pt_root_too``, under its ``HALOFLOW_TEST_PT_ROOT``); only then remove the basetemp.
    Returns the data dirs that were still running."""

    roots = [nested.basetemp]
    pt_root = nested.extra["env"].get("HALOFLOW_TEST_PT_ROOT")
    if pt_root_too and pt_root:
        roots.append(Path(pt_root))
    found: list[Path] = []
    for root in roots:
        if root.exists():
            found += stop_all_under(root)
    shutil.rmtree(nested.basetemp, ignore_errors=True)
    return found


def finish_spawned(nested: Nested, timeout: float = 600) -> Nested:
    """Wait for a run and fill in its exit code and output. On timeout the child's process
    group is stopped and joined, postmasters it left under its basetemp or PT root are stopped
    and rechecked, its outputs are retained, and the row fails naming them."""

    owned: Owned = nested.extra["owned"]
    try:
        nested.rc, nested.stdout, nested.stderr, _ = finish_owned(owned, timeout)
    except AssertionError:
        nested.rc = owned.proc.returncode if owned.proc.returncode is not None else -1
        raise
    nested.extra["ended"] = owned.how
    return nested


def reap_owned() -> list[str]:
    """Finalizer: stop every still-registered child's whole group and verify it empty (a row
    that failed while waiting on a barrier or a startup wait), then stop and recheck what it
    left under its roots. A child stays registered if its group cannot be verified empty.
    Returns a description of each child whose group had to be stopped."""

    reaped: list[str] = []
    errors: list[str] = []
    for owned in list(_OWNED):
        try:
            how = _stop_group(owned.proc)
        except AssertionError as error:
            errors.append(f"{owned.tag}: {error}")
            continue
        stdout, stderr = _read_output(owned)
        record_child(owned.kind, owned.args, owned.cwd, owned.env,
                     owned.proc.returncode if owned.proc.returncode is not None else -1,
                     stdout, stderr, tag=owned.tag, note=f"reaped: {how}",
                     artifacts=owned.artifacts())
        left = owned.settle(True)
        _OWNED.remove(owned)
        _close(owned)
        if how != "exited; group empty" or left:
            reaped.append(f"{owned.tag}: {how}; postmasters stopped {left}")
    assert not errors, f"owned children could not be stopped: {errors}"
    return reaped


_SEQ: dict[str, int] = {}


def _redact(value: str) -> str:
    import re

    return re.sub(r"(://[^:/@\s]+):[^@\s]*@", r"\1:***@", value)


def record_child(kind: str, args: list[str], cwd: str, env: dict[str, str], rc: int,
                 stdout: str, stderr: str, *, tag: str = "", note: str = "",
                 artifacts: list[Path] | None = None) -> Path | None:
    """F6: when ``PT_CHILD_LOG_DIR`` is set (evidence capture), keep each nested command's
    full output and provenance under ``<dir>/<node>/<NN>-<kind>-<tag>/`` and append the
    mapping to ``<dir>/index.jsonl``.

    ``<node>`` (R3) is the running item's real node id from ``CURRENT_NODE`` (set from
    ``request.node.nodeid``, so a row that rewrites ``PYTEST_CURRENT_TEST`` as part of its
    fault cannot relabel its evidence); ``PYTEST_CURRENT_TEST`` is only a fallback. Inside a
    disposable outer run (N5g/h) ``PT_PARENT_NODE`` names the outer node: the record is
    filed under it, with the inner node kept as ``inner``. ``artifacts`` (files or
    directories, e.g. the reach harness evidence) are copied in under ``artifacts/``."""

    import re

    base = os.environ.get("PT_CHILD_LOG_DIR")
    current = CURRENT_NODE or os.environ.get("PYTEST_CURRENT_TEST", "").rsplit(" (", 1)[0]
    parent = os.environ.get("PT_PARENT_NODE", "")
    if not base or not (current or parent):
        return None
    node, inner = (parent, current) if parent else (current, "")
    safe = re.sub(r"[^A-Za-z0-9._\[\]=-]+", "__", node)
    _SEQ[node] = _SEQ.get(node, 0) + 1
    label = re.sub(r"[^A-Za-z0-9_-]+", "_", tag)
    prefix = f"inner{os.getpid()}-" if inner else ""
    where = Path(base) / safe / f"{prefix}{_SEQ[node]:02d}-{kind}-{label}"
    where.mkdir(parents=True, exist_ok=True)
    (where / "command.json").write_text(json.dumps({
        "node": node, "inner": inner, "kind": kind, "args": [_redact(a) for a in args],
        "cwd": cwd, "env": {k: _redact(v) for k, v in sorted(env.items())}, "exit": rc,
        "note": note,
    }, indent=1))
    (where / "stdout.txt").write_text(stdout)
    (where / "stderr.txt").write_text(stderr)
    copied = []
    for item in artifacts or []:
        if not item.exists():
            continue
        dest = where / "artifacts" / item.name
        if item.is_dir():
            shutil.copytree(item, dest, symlinks=True, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("*.sock", ".s.PGSQL.*", "ptroot"))
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(item, dest)
        copied.append(item.name)
    with (Path(base) / "index.jsonl").open("a") as index:
        index.write(json.dumps({"node": node, "inner": inner,
                                "dir": str(where.relative_to(base)), "kind": kind, "exit": rc,
                                "note": note, "artifacts": copied}) + "\n")
    return where


def compare_cli(a: Path, b: Path) -> tuple[int, str]:
    args = [sys.executable, "-I", str(SCRIPTS / "ci_compare_nodes.py"), str(a), str(b)]
    proc = subprocess.run(args, capture_output=True, text=True, check=False)
    record_child("compare", args, os.getcwd(), {}, proc.returncode, proc.stdout, proc.stderr)
    return proc.returncode, proc.stdout + proc.stderr


def reporter_cli(run: Nested, manifest: Path, outcome: str) -> tuple[int, dict[str, Any]]:
    out = run.workdir / "classification.json"
    proc = subprocess.run(
        [
            sys.executable,
            "-I",
            str(SCRIPTS / "ci_test_report.py"),
            "--junit", str(run.junit),
            "--session", str(run.session),
            "--manifest", str(manifest),
            "--out", str(out),
            "--pytest-outcome", outcome,
            "--source-sha", "0" * 40,
            "--nodes", str(run.nodes),
            "--require-nodes",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    record_child("reporter", [str(a) for a in proc.args], os.getcwd(), {}, proc.returncode,
                 proc.stdout, proc.stderr)
    report: dict[str, Any] = json.loads(out.read_text()) if out.exists() else {}
    return proc.returncode, report


def empty_manifest(workdir: Path) -> Path:
    path = workdir / "expected-red.json"
    path.write_text(json.dumps({"source_ref": "0" * 40, "scope": "synthetic", "entries": []}))
    return path


def xdist_entries(record: dict[str, Any]) -> list[str]:
    return [e for e in record["collection_errors"] if str(e).startswith("xdist:")]


class Sentinel:
    """A new disposable PG17 cluster standing in for the CI service, with
    ``log_connections=on`` so every connection attempt is a log line (B1, B4, N5)."""

    def __init__(self) -> None:
        import random
        import socket as _socket

        self.root = short_root("pts-")
        self.data = self.root / "d"
        self.sock = self.root / "s"
        self.log = self.root / "log"
        self.sock.mkdir()
        tools = pg_bin()
        subprocess.run(
            [str(tools / "initdb"), "-D", str(self.data), "-A", "trust", "-U", "postgres"],
            capture_output=True, check=True,
        )
        for _ in range(10):
            port = random.randint(30000, 31999)
            with _socket.socket() as probe:
                try:
                    probe.bind(("127.0.0.1", port))
                except OSError:
                    continue
            opts = (
                f"-c listen_addresses=127.0.0.1 -c port={port} "
                f"-c unix_socket_directories={self.sock} -c log_connections=on"
            )
            started = subprocess.run(
                [str(tools / "pg_ctl"), "-D", str(self.data), "-l", str(self.log), "-w",
                 "-o", opts, "start"],
                capture_output=True, check=False,
            )
            if started.returncode == 0:
                self.port = port
                break
        else:
            raise AssertionError("sentinel cluster did not start")
        self.dbname = "haloflow_test_sentinel"
        self.admin(f"CREATE DATABASE {self.dbname}")
        self.mark()

    @property
    def url(self) -> str:
        return f"postgresql://postgres@127.0.0.1:{self.port}/{self.dbname}"

    def admin(self, statement: str, dbname: str = "postgres") -> list[tuple[Any, ...]]:
        import psycopg

        with psycopg.connect(host=str(self.sock), port=self.port, user="postgres",
                             dbname=dbname, autocommit=True) as conn:
            cur = conn.execute(statement)
            return list(cur.fetchall()) if cur.description else []

    def mark(self) -> None:
        """Remember the log length; ``connections_since_mark`` counts only later lines."""
        self._offset = self.log.stat().st_size if self.log.exists() else 0

    def connections_since_mark(self) -> list[str]:
        with self.log.open("rb") as handle:
            handle.seek(self._offset)
            tail = handle.read().decode(errors="replace")
        return [line for line in tail.splitlines() if "connection received" in line]

    def has_table(self, name: str) -> bool:
        """Admin query over the socket (it logs its own connection: count first)."""
        rows = self.admin(f"SELECT to_regclass('public.{name}') IS NOT NULL", self.dbname)
        return bool(rows[0][0])

    def stop(self) -> None:
        subprocess.run(
            [str(pg_bin() / "pg_ctl"), "-D", str(self.data), "-m", "immediate", "-w", "stop"],
            capture_output=True, check=False,
        )
        shutil.rmtree(self.root, ignore_errors=True)


def wait_for(predicate: Any, what: str, timeout: float = 120) -> None:
    import time

    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out waiting for {what}")
        time.sleep(0.05)


def pt_clean(root: Path, *flags: str) -> tuple[int, list[dict[str, Any]]]:
    """Run ``scripts/pt_clean.py --root <root> <flags>``; stdout is a JSON list of
    ``{"path", "class", "action"}`` (class: live | orphan-running | stale-stopped | unknown;
    action: untouched | refused | stopped | removed | kept)."""

    proc = subprocess.run(
        [sys.executable, "-I", str(SCRIPTS / "pt_clean.py"), "--root", str(root), *flags],
        capture_output=True, text=True, check=False,
    )
    record_child("pt_clean", [str(a) for a in proc.args], os.getcwd(), {}, proc.returncode,
                 proc.stdout, proc.stderr)
    try:
        parsed: list[dict[str, Any]] = json.loads(proc.stdout) if proc.stdout.strip() else []
    except ValueError as error:
        raise AssertionError(
            f"pt_clean output is not JSON: {proc.stdout!r} {proc.stderr!r}"
        ) from error
    return proc.returncode, parsed


def lock_is_held(lock: Path) -> bool:
    import fcntl

    with lock.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(handle, fcntl.LOCK_UN)
        return False


SCRATCH_TEST_DB = '''
def test_db_one(migrated_database):
    assert migrated_database

def test_db_two(migrated_database):
    assert migrated_database
'''
SCRATCH_TEST_PLAIN = '''
def test_plain_one():
    assert True
'''
SCRATCH_DIFFERS = '''
import os

def test_differs_between_modes():
    assert "PYTEST_XDIST_WORKER" not in os.environ
'''


def build_scratch(
    where: Path,
    *,
    differ: bool = False,
    runner_source: str | None = None,
    runner_loader: str | None = None,
    sb_source: str | None = None,
) -> Path:
    """A scratch git repository laid out like the project (``<where>/haloflow`` plus
    ``<where>/.github/workflows/m01.yml``) for real ``pt_accept.py`` runs (N5). It carries the
    committed alembic tree, CI plugins, comparator, reporter, conftest, PT plugin and runner
    (or ``runner_source``), a two-path ``PT_PATHS`` and a matching gate line. Returns the
    scratch ``haloflow`` directory with a clean tree at one commit.

    ``runner_loader`` (RED r2, N5h): the committed runner is copied as
    ``scripts/pt_accept_real.py`` and this source becomes ``scripts/pt_accept.py``
    (a test-only loader that patches the real module before calling ``main``).
    ``sb_source`` replaces the ``tests/sb`` test (N5i)."""

    repo = where
    hf = repo / "haloflow"
    for rel in ("alembic.ini", "alembic", "ci", "tests/conftest.py", "tests/pt_clusters.py",
                "scripts/ci_compare_nodes.py", "scripts/ci_test_report.py", "locks"):
        src = HALOFLOW / rel
        dst = hf / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__"))
        elif src.exists():
            shutil.copyfile(src, dst)
    runner = hf / "scripts" / "pt_accept.py"
    runner.parent.mkdir(parents=True, exist_ok=True)
    if runner_source is not None:
        runner.write_text(runner_source)
    elif runner_loader is not None:
        real = SCRIPTS / "pt_accept.py"
        if real.exists():
            shutil.copyfile(real, runner.parent / "pt_accept_real.py")
        runner.write_text(runner_loader)
    elif (SCRIPTS / "pt_accept.py").exists():
        shutil.copyfile(SCRIPTS / "pt_accept.py", runner)
    write_files(hf, {
        "tests/sa/test_sa.py": SCRATCH_TEST_DB,
        "tests/sb/test_sb.py": sb_source if sb_source is not None
        else (SCRATCH_DIFFERS if differ else SCRATCH_TEST_PLAIN),
        "Makefile": "PT_PATHS = tests/sa tests/sb\n\ntest-par:\n\t$(VENV)/bin/pytest $(PT_PATHS)\n",
        ".gitignore": "__pycache__/\n*.pyc\n",
    })
    write_files(repo, {".github/workflows/m01.yml": (
        "jobs:\n  verify-m01:\n    steps:\n      # gate-reachability: test\n"
        "      - run: $VENV/bin/pytest tests/sa tests/sb -q -rA\n"
    )})
    git = ["git", "-C", str(repo), "-c", "user.name=pt", "-c", "user.email=pt@example.invalid"]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "scratch"], check=True)
    return hf


def scratch_commit(hf: Path, message: str) -> None:
    repo = hf.parent
    git = ["git", "-C", str(repo), "-c", "user.name=pt", "-c", "user.email=pt@example.invalid"]
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", message], check=True)


def _summary_root(evidence: Path, sub: str) -> Path | None:
    try:
        return Path(json.loads((evidence / sub / "summary.json").read_text())["tmp_root"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def run_accept(
    hf: Path, sub: str, evidence: Path, *args: str, env: dict[str, str] | None = None,
    timeout: float = 1800,
) -> tuple[int, str]:
    """Run ``scripts/pt_accept.py <sub>`` from the scratch ``haloflow`` directory as an owned
    child (R1): on timeout its group is stopped and verified empty, then postmasters under the
    runner's recorded root are stopped and rechecked; its outputs are retained."""

    venv = Path(sys.executable).parent.parent
    base = child_env(**(env or {}))
    base.pop("PYTEST_DISABLE_PLUGIN_AUTOLOAD", None)
    evidence.parent.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix=f"accept-out-{sub}-", dir=evidence.parent))

    def settle(failed: bool) -> list[Path]:
        root = _summary_root(evidence, sub) if failed else None
        return stop_all_under(root) if root is not None and root.exists() else []

    owned = spawn_owned(
        "pt_accept",
        [sys.executable, "-I", str(hf / "scripts" / "pt_accept.py"), sub,
         "--venv", str(venv), "--evidence", str(evidence), *args],
        cwd=hf, env=base, out=out, tag=sub, settle=settle,
        artifacts=lambda: [evidence / sub / "summary.json"],
    )
    rc, stdout, stderr, _ = finish_owned(owned, timeout)
    return rc, stdout + stderr


def run_reach(
    hf: Path, workflow: Path, evidence: Path, *args: str, workers: str | None,
    timeout: float = 1800,
) -> tuple[int, str]:
    """Run the scratch ``scripts/gate-reachability.sh`` as an owned child (R1/R3). Its full
    stdout/stderr, command, exit and every harness evidence file (except the cluster root)
    are recorded for the exact node; on timeout the group is stopped and verified empty and
    postmasters under ``<evidence>/ptroot`` are stopped and rechecked."""

    venv = Path(sys.executable).parent.parent
    env = {k: os.environ[k] for k in CARRIED_ENV if k in os.environ}
    env["PYTHONPATH"] = os.pathsep.join([str(PLUGIN_DIR), str(TESTS)])
    env["HALOFLOW_TEST_PT_ROOT"] = str(evidence / "ptroot")
    (evidence / "ptroot").mkdir(parents=True, exist_ok=True)
    if workers is not None:
        env["HALOFLOW_TEST_WORKERS"] = workers
    out = Path(tempfile.mkdtemp(prefix="reach-out-", dir=evidence.parent))

    def settle(failed: bool) -> list[Path]:
        return stop_all_under(evidence / "ptroot") if failed else []

    owned = spawn_owned(
        "reach",
        ["bash", str(hf / "scripts" / "gate-reachability.sh"), *args, "--venv", str(venv),
         "--workflow", str(workflow), "--evidence", str(evidence)],
        cwd=hf, env=env, out=out, tag="gate-reachability", settle=settle,
        artifacts=lambda: [evidence],
    )
    rc, stdout, stderr, _ = finish_owned(owned, timeout)
    log = evidence / "gate-reachability.log"
    return rc, (log.read_text() if log.exists() else "") + stdout + stderr


def postmaster_running(data_dir: Path) -> bool:
    proc = subprocess.run(
        [str(pg_bin() / "pg_ctl"), "-D", str(data_dir), "status"],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0


def stop_all_under(root: Path) -> list[Path]:
    """Stop every postmaster still running under ``root`` and recheck (RED r2, F5).

    Returns the data dirs whose postmaster was running (and was stopped). Raises if any is
    still running after the stop, so no row's cleanup can report success over a live
    postmaster."""

    stopped: list[Path] = []
    for pid_file in sorted(root.rglob("postmaster.pid")):
        data_dir = pid_file.parent
        if not postmaster_running(data_dir):
            continue
        subprocess.run(
            [str(pg_bin() / "pg_ctl"), "-D", str(data_dir), "-m", "immediate", "-w", "stop"],
            capture_output=True,
            text=True,
            check=False,
        )
        stopped.append(data_dir)
    alive = [d for d in stopped if postmaster_running(d)]
    assert not alive, f"postmasters still running after stop: {alive}"
    return stopped
