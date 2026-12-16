"""PT acceptance runner: A1 full-suite equivalence and A2 module-level runs (PT CP0 v1r4 5.1).

usage (from ``haloflow/``, stdlib only, run as ``python3 -I scripts/pt_accept.py``):
  a1 --venv V --evidence E [--workers 2,4]
  a2 --venv V --evidence E --reference E/a1/reference.json --reference-sha256 <digest>

The runner orchestrates and validates; it never edits records. Exit codes: 0 every check
passed; 1 a check failed (one line ``PT-ACCEPT: check failed: <check>: <detail>`` per
failure, also in ``summary.json``); 2 a prerequisite refused, nothing run (one line
``PT-ACCEPT: refused: <key>: <detail>``).

a1: a serial run of ``PT_PATHS`` (read from the Makefile and required equal to the
workflow gate line) against a fresh serial database, then one parallel run per worker
count; every record valid, reporter ``node_source=node-record`` and not UNKNOWN, zero
database-URL skips, xdist metadata complete, serial-vs-parallel comparator exit 0, parallel
status equal to serial status, execution identity unchanged from start to end. Only then
an immutable ``reference.json`` (sha256 of every A1 artifact) and ``reference.sha256``.

a2: verifies the reference (digest, artifacts, record, identity) before anything runs,
never connects to (or passes on) the serial database, runs every module of the serial
record alone on a fresh one-worker invocation, compares each with the serial projection,
checks coverage, and re-verifies A1 and the identity at the end; writes only ``E/a2``.

Temporary roots: each invocation allocates its own ``mkdtemp(prefix="pta-")`` root
(``allocate_root``, looked up at call time) under ``/tmp`` or ``PT_TMP_BASE`` (an existing
directory of at most 20 characters), writes ``.pt-accept-owner`` (random token and pid)
there, gives every child a distinct subdirectory, and removes only that root, only after
re-reading the owner file, and only when every check passed. Otherwise the root is kept and
its path printed (``PT-ACCEPT: root kept: ...``).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

REFERENCE_SCHEMA = "haloflow.pt-accept-reference/v1"
OWNER_FILE = ".pt-accept-owner"
URL_SKIP_MESSAGE = "HALOFLOW_TEST_DATABASE_URL is not configured"
ABSENT_VARS = (
    "HALOFLOW_TEST_WORKERS",
    "HALOFLOW_TEST_PT_MANIFEST",
    "HALOFLOW_TEST_PT_TOKEN",
    "HALOFLOW_TEST_SERIAL_URL_IGNORED",
    "HALOFLOW_MIGRATION_DATABASE_URL",
    "PYTEST_ADDOPTS",
)
ABSENT_PREFIXES = ("PYTEST_XDIST_", "CI_PYTEST_")
URL_VARS = ("HALOFLOW_TEST_DATABASE_URL", "HALOFLOW_MIGRATION_DATABASE_URL")


class Refused(Exception):
    def __init__(self, key: str, detail: str) -> None:
        super().__init__(f"{key}: {detail}")
        self.key = key
        self.detail = detail


# ------------------------------------------------------------------ pure checks (N4) ----


def project(serial: dict[str, Any], module_file: str) -> dict[str, Any]:
    """The serial record restricted to one module file's nodeids."""

    nodes = [n for n in serial["collected"] if n.split("::", 1)[0] == module_file]
    phases = {n: serial["phases"][n] for n in nodes if n in serial["phases"]}
    failed = any(p[1] == "failed" for n in nodes for p in phases.get(n, []))
    return {
        "schema": serial["schema"],
        "exitstatus": 1 if failed else 0,
        "options": serial["options"],
        "collected": nodes,
        "collection_errors": [],
        "phases": phases,
    }


def coverage_problems(serial: dict[str, Any], per_module: dict[str, dict[str, Any]]) -> list[str]:
    """The union of the per-module collections must equal the serial collection exactly,
    and no node may appear in two modules."""

    problems: list[str] = []
    where: dict[str, list[str]] = {}
    for module, record in sorted(per_module.items()):
        for node in record.get("collected", []):
            where.setdefault(node, []).append(module)
    expected = set(serial["collected"])
    for node in serial["collected"]:
        if node not in where:
            problems.append(f"serial node not run by any module: {node}")
    for node, modules in sorted(where.items()):
        if node not in expected:
            problems.append(f"module node not in the serial record: {node} ({', '.join(modules)})")
        if len(modules) > 1:
            problems.append(f"node in {len(modules)} modules: {node} ({', '.join(modules)})")
    return problems


def status_problems(serial_status: str, parallel_status: dict[int, str]) -> list[str]:
    problems: list[str] = []
    if serial_status == "UNKNOWN":
        problems.append("serial status is UNKNOWN")
    for workers, status in sorted(parallel_status.items()):
        if status == "UNKNOWN":
            problems.append(f"n{workers} status is UNKNOWN")
        if status != serial_status:
            problems.append(f"n{workers} status {status} differs from serial {serial_status}")
    return problems


def url_skip_count(junit: Path) -> int:
    root = ET.parse(junit).getroot()
    return sum(
        1 for skipped in root.iter("skipped") if URL_SKIP_MESSAGE in skipped.get("message", "")
    )


def identity_diff(a: dict[str, Any], b: dict[str, Any]) -> list[str]:
    return [
        f"{key}: {json.dumps(a.get(key))[:200]} != {json.dumps(b.get(key))[:200]}"
        for key in sorted(set(a) | set(b))
        if a.get(key) != b.get(key)
    ]


def allocate_root(base: Path) -> Path:
    """The only temporary-root allocation: a new ``pta-`` directory under ``base``."""

    return Path(tempfile.mkdtemp(prefix="pta-", dir=base))


# -------------------------------------------------------------------------- helpers -----


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")


def run(args: list[str], cwd: Path | None = None, env: dict[str, str] | None = None,
        ) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, check=False)


def git(hf: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return run(["git", "-C", str(hf), *args])


def say(line: str) -> None:
    print(line, flush=True)


def makefile_paths(hf: Path) -> list[str]:
    for line in (hf / "Makefile").read_text().splitlines():
        match = re.match(r"^PT_PATHS\s*[:?]?=\s*(.*)$", line)
        if match:
            return match.group(1).split()
    raise Refused("path_list", "Makefile has no PT_PATHS")


def gate_line(hf: Path) -> str:
    workflow = hf.parent / ".github" / "workflows" / "m01.yml"
    lines = workflow.read_text().splitlines()
    marks = [i for i, ln in enumerate(lines) if ln.strip() == "# gate-reachability: test"]
    if len(marks) != 1 or marks[0] + 1 >= len(lines):
        raise Refused("path_list", f"{workflow}: gate test marker found {len(marks)} times")
    line = lines[marks[0] + 1].strip()
    if not line.startswith("- run: $VENV/bin/pytest "):
        raise Refused("path_list", f"gate test line is not a single pytest line: {line}")
    return line[len("- run: "):]


def gate_paths(line: str) -> list[str]:
    paths: list[str] = []
    for token in line.split()[1:]:
        if token.startswith("-"):
            break
        paths.append(token)
    return paths


def port_range() -> str:
    if sys.platform == "darwin":
        proc = run(["sysctl", "-n", "net.inet.ip.portrange.first", "net.inet.ip.portrange.last"])
        return " ".join(proc.stdout.split())
    try:
        return " ".join(Path("/proc/sys/net/ipv4/ip_local_port_range").read_text().split())
    except OSError:
        return "unknown"


def pg_bin() -> Path:
    return Path(os.environ.get("HALOFLOW_SYNTHETIC_PG_BIN", ""))


def identity(hf: Path, venv: Path) -> dict[str, Any]:
    head = git(hf, "rev-parse", "HEAD").stdout.strip()
    clean = git(hf, "status", "--porcelain").stdout == ""
    locks = {
        str(p.relative_to(hf)): sha256_file(p)
        for p in sorted((hf / "locks").rglob("*")) if p.is_file()
    } if (hf / "locks").is_dir() else {}
    freeze = run([str(venv / "bin" / "python"), "-m", "pip", "freeze"]).stdout
    try:
        paths: Any = makefile_paths(hf)
    except (OSError, Refused):
        paths = None
    try:
        line: Any = gate_line(hf)
    except (OSError, Refused):
        line = None
    return {
        "head": head,
        "clean_tree": clean,
        "locks": locks,
        "pip_freeze_sha256": sha256_bytes(freeze.encode()),
        "python": run([str(venv / "bin" / "python"), "-V"]).stdout.strip(),
        "pg_version": run([str(pg_bin() / "pg_config"), "--version"]).stdout.strip(),
        "uname": " ".join([platform.system(), platform.release(), platform.machine()]),
        "port_range": port_range(),
        "pt_paths_sha256": sha256_bytes(json.dumps(paths).encode()),
        "gate_line_sha256": sha256_bytes(json.dumps(line).encode()),
    }


# ------------------------------------------------------------------- prerequisites ------


def common_prerequisites(hf: Path, venv: Path) -> None:
    if not (hf / "alembic.ini").exists():
        raise Refused("working_directory", f"{hf} has no alembic.ini (run from haloflow/)")
    if git(hf, "rev-parse", "HEAD").returncode != 0:
        raise Refused("git", "git rev-parse HEAD failed")
    status = git(hf, "status", "--porcelain").stdout
    if status:
        raise Refused("dirty_tree", status.strip().splitlines()[0])
    for var in ABSENT_VARS:
        if var in os.environ:
            raise Refused(
                var, f"must be absent from the runner environment (is {os.environ[var]!r})"
            )
    for var in sorted(os.environ):
        if var.startswith(ABSENT_PREFIXES):
            raise Refused(var, "must be absent from the runner environment")
    if os.environ.get("HALOFLOW_TEST_DISPOSABLE_CLUSTER") != "1":
        raise Refused("disposable_cluster", "HALOFLOW_TEST_DISPOSABLE_CLUSTER=1 is required")
    tools = pg_bin()
    for tool in ("initdb", "pg_ctl", "postgres"):
        if not str(tools) or not (tools / tool).exists():
            raise Refused("pg_bin", f"{tool} not found in HALOFLOW_SYNTHETIC_PG_BIN={tools}")
    version = run([str(tools / "postgres"), "--version"]).stdout
    if not re.search(r"\b17\.\d+", version):
        raise Refused("pg_bin", f"postgres reports {version.strip()!r}, 17.x required")
    if not (venv / "bin" / "pytest").exists():
        raise Refused("venv", f"{venv}/bin/pytest not found")
    paths = makefile_paths(hf)
    if gate_paths(gate_line(hf)) != paths:
        raise Refused("path_list", f"Makefile PT_PATHS {paths} != gate line paths")
    raw_base = os.environ.get("PT_TMP_BASE")
    if raw_base is not None and (len(raw_base) > 20 or not Path(raw_base).is_dir()):
        raise Refused("PT_TMP_BASE", f"{raw_base!r} must be an existing directory of <= 20 chars")


def psql(url: str, statement: str) -> subprocess.CompletedProcess[str]:
    return run([str(pg_bin() / "psql"), "-X", "-A", "-t", "-v", "ON_ERROR_STOP=1",
                "-d", url, "-c", statement],
               env={"PATH": os.environ.get("PATH", ""), "PGCONNECT_TIMEOUT": "10"})


def serial_database() -> dict[str, Any]:
    url = os.environ.get("HALOFLOW_TEST_DATABASE_URL")
    if not url:
        raise Refused("database_url", "HALOFLOW_TEST_DATABASE_URL is not set")
    match = re.match(r"^postgresql://(?:([^:@/]*)(?::[^@/]*)?@)?([^:/?]*)(?::(\d+))?/([^?]+)", url)
    if not match:
        raise Refused("database_url", "HALOFLOW_TEST_DATABASE_URL is not a postgresql:// URL")
    dbname = match.group(4)
    if not dbname.startswith("haloflow_test"):
        raise Refused("database_name", f"{dbname!r} does not start with haloflow_test")
    version = psql(url, "SELECT current_setting('server_version_num')::int")
    if version.returncode != 0:
        raise Refused("database_connect", version.stderr.strip())
    if int(version.stdout.strip()) < 170000:
        raise Refused("database_version", f"server_version_num {version.stdout.strip()} < 170000")
    fresh = psql(url, "SELECT (to_regclass('public.alembic_version') IS NULL)::int, "
                      "(SELECT count(*) FROM pg_namespace WHERE nspname = 'shared')")
    values = fresh.stdout.strip().split("|")
    if fresh.returncode != 0 or values != ["1", "0"]:
        raise Refused("database_not_fresh", f"(alembic_version absent, shared schemas) = {values}"
                      " (expected ['1', '0'])")
    return {"host": match.group(2), "port": match.group(3), "dbname": dbname,
            "fresh_at_start": True}


# ------------------------------------------------------------------------ the runs ------


class Root:
    def __init__(self) -> None:
        base = Path(os.environ.get("PT_TMP_BASE") or "/tmp")
        self.path = Path(sys.modules[__name__].allocate_root(base))
        self.token = secrets.token_hex(16)
        (self.path / OWNER_FILE).write_text(f"{self.token} {os.getpid()}\n")

    def owner_problem(self) -> str | None:
        owner = self.path / OWNER_FILE
        if not owner.exists():
            return "missing"
        if owner.read_text().split()[:1] != [self.token]:
            return "mismatch"
        return None


def child_env(hf: Path, out: Path, *, workers: int | None, url: bool) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if url or k not in URL_VARS}
    env.update({
        "PYTHONPATH": str(hf / "ci"),
        "CI_PYTEST_SESSION_FILE": str(out / "session.json"),
        "CI_PYTEST_NODES_FILE": str(out / "nodes.json"),
        "PYTEST_ADDOPTS": (
            "-p ci_pytest_session -p ci_pytest_nodes -o junit_family=xunit1 "
            f"--junitxml={out / 'junit.xml'}"
        ),
    })
    if workers is not None:
        env["HALOFLOW_TEST_WORKERS"] = str(workers)
        env["CI_PYTEST_XDIST_FILE"] = str(out / "xdist.json")
        env["HALOFLOW_TEST_PT_EVIDENCE"] = str(out / "pt-evidence.json")
    return env


def timed(cmd: list[str]) -> list[str]:
    tool = Path("/usr/bin/time")
    if not tool.exists():
        return cmd
    return [str(tool), "-l" if sys.platform == "darwin" else "-v", *cmd]


def peak_rss_kib(log: str) -> int | None:
    match = re.search(r"Maximum resident set size \(kbytes\): (\d+)", log)
    if match:
        return int(match.group(1))
    match = re.search(r"^\s*(\d+)\s+maximum resident set size", log, re.M)
    return int(match.group(1)) // 1024 if match else None


def pytest_run(hf: Path, venv: Path, out: Path, targets: list[str], basetemp: Path,
               workers: int | None, url: bool, pt_root: Path) -> dict[str, Any]:
    out.mkdir(parents=True, exist_ok=True)
    cmd = [str(venv / "bin" / "pytest"), *targets]
    if workers is not None:
        cmd += ["-n", str(workers), "--dist", "loadfile", "--max-worker-restart=0"]
    cmd += ["-q", "-rA", "-p", "no:cacheprovider", f"--basetemp={basetemp}"]
    env = child_env(hf, out, workers=workers, url=url)
    env["HALOFLOW_TEST_PT_ROOT"] = str(pt_root)
    pt_root.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    proc = run(timed(cmd), cwd=hf, env=env)
    wall = round(time.monotonic() - start, 1)
    log = proc.stdout + proc.stderr
    (out / "pytest.log").write_text(f"$ {' '.join(cmd)}\n{log}")
    (out / "exit").write_text(f"{proc.returncode}\n")
    return {"command": cmd, "exit": proc.returncode, "wall_seconds": wall,
            "peak_rss_kib": peak_rss_kib(log),
            "url_passed": url and "HALOFLOW_TEST_DATABASE_URL" in env}


def compare(hf: Path, a: Path, b: Path) -> tuple[int, str]:
    proc = run([sys.executable, "-I", str(hf / "scripts" / "ci_compare_nodes.py"), str(a), str(b)])
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def report(hf: Path, out: Path, head: str, rc: int) -> tuple[int, dict[str, Any], str]:
    proc = run([sys.executable, "-I", str(hf / "scripts" / "ci_test_report.py"),
                "--junit", str(out / "junit.xml"), "--session", str(out / "session.json"),
                "--manifest", str(hf / "ci" / "expected-red.json"),
                "--out", str(out / "classification.json"),
                "--pytest-outcome", "success" if rc == 0 else "failure",
                "--source-sha", head, "--nodes", str(out / "nodes.json"), "--require-nodes"])
    try:
        data: dict[str, Any] = json.loads((out / "classification.json").read_text())
    except (OSError, ValueError):
        data = {}
    return proc.returncode, data, (proc.stdout + proc.stderr).strip()


def teardown_problems(evidence_path: Path, label: str) -> list[str]:
    """R1 (Codex 3f8b0974): a parallel child passes only if its controller recorded a
    complete teardown: ``ok`` true, removed, nothing still running, no unknown status."""

    try:
        evidence = json.loads(evidence_path.read_text())
    except (OSError, ValueError) as exc:
        return [f"{label}: PT evidence unreadable: {exc}"]
    teardown = evidence.get("teardown") if isinstance(evidence, dict) else None
    if not isinstance(teardown, dict):
        return [f"{label}: no teardown record in the PT evidence"]
    problems: list[str] = []
    if teardown.get("ok") is not True or teardown.get("removed") is not True:
        problems.append(f"{label}: teardown not complete: ok={teardown.get('ok')!r}, "
                        f"removed={teardown.get('removed')!r}")
    for key in ("still_running", "unknown"):
        value = teardown.get(key)
        if value != []:
            problems.append(f"{label}: teardown {key}={value!r}")
    return problems


def root_cluster_problems(root: Root) -> list[str]:
    """Every data dir under the runner root that still has a postmaster.pid, with its
    ``pg_ctl status`` class. Under ``pg/`` (PT invocations) any PID file is a problem; a
    test-owned cluster elsewhere in the root is one unless affirmatively stopped (exit 3)."""

    problems: list[str] = []
    for pid_file in sorted(root.path.rglob("postmaster.pid")):
        data_dir = pid_file.parent
        proc = run([str(pg_bin() / "pg_ctl"), "-D", str(data_dir), "status"])
        state = {0: "running", 3: "stopped"}.get(proc.returncode, "unknown")
        under_pg = (root.path / "pg") in data_dir.parents
        if under_pg or state != "stopped":
            problems.append(f"{data_dir}: postmaster.pid present, status {state}")
    return problems


def run_checks(hf: Path, out: Path, head: str, result: dict[str, Any], label: str,
               workers: int | None, expect_ignored_url: bool) -> tuple[list[tuple[str, str]], str]:
    """Per-run checks; returns (failures, reporter status)."""

    failures: list[tuple[str, str]] = []
    rc = int(result["exit"])
    if rc not in (0, 1):
        failures.append(("pytest_exit", f"{label}: pytest exit {rc}"))
    nodes = out / "nodes.json"
    code, text = compare(hf, nodes, nodes)
    if code != 0:
        failures.append(("record", f"{label}: node record self-compare exit {code}: {text[:500]}"))
    code, data, text = report(hf, out, head, rc)
    status = str(data.get("status", "UNKNOWN"))
    if code != 0 or data.get("node_source") != "node-record" or status == "UNKNOWN":
        failures.append(("reporter", f"{label}: reporter exit {code}, node_source="
                         f"{data.get('node_source')}, status={status} {text[:300]}"))
    try:
        skips = url_skip_count(out / "junit.xml")
    except (OSError, ET.ParseError) as exc:
        failures.append(("url_skips", f"{label}: junit unreadable: {exc}"))
    else:
        if skips:
            failures.append(("url_skips", f"{label}: {skips} skips for '{URL_SKIP_MESSAGE}'"))
    if workers is not None:
        try:
            meta = json.loads((out / "xdist.json").read_text())
        except (OSError, ValueError) as exc:
            failures.append(("xdist", f"{label}: xdist metadata unreadable: {exc}"))
        else:
            digests = {w.get("collection_sha256") for w in meta.get("workers", {}).values()}
            if len(meta.get("workers", {})) != workers or len(digests) != 1 or meta.get("problems"):
                failures.append(("xdist", f"{label}: workers {sorted(meta.get('workers', {}))}, "
                                 f"{len(digests)} collection digests, "
                                 f"problems {meta.get('problems')}"))
        failures += [("teardown", p) for p in teardown_problems(out / "pt-evidence.json", label)]
        if expect_ignored_url:
            try:
                evidence = json.loads((out / "pt-evidence.json").read_text())
                ignored = evidence.get("serial_url_ignored")
            except (OSError, ValueError):
                ignored = None
            if not ignored:
                failures.append(("serial_url", f"{label}: HALOFLOW_TEST_SERIAL_URL_IGNORED not "
                                 "recorded in the parallel evidence"))
    return failures, status


def a1_artifacts(a1: Path) -> dict[str, str]:
    return {
        str(p.relative_to(a1)): sha256_file(p)
        for p in sorted(a1.rglob("*"))
        if p.is_file() and p.name not in ("reference.json", "reference.sha256")
    }


def finish(root: Root, failures: list[tuple[str, str]], summary: dict[str, Any],
           summary_path: Path) -> bool:
    """Record failures; decide whether the root may be removed. Returns success."""

    problem = root.owner_problem()
    if problem is not None:
        failures.append(("root_owner", f"owner token {problem}"))
    summary["failures"] = [{"check": c, "detail": d} for c, d in failures]
    summary["result"] = "failed" if failures else "passed"
    write_json(summary_path, summary)
    for check, detail in failures:
        say(f"PT-ACCEPT: check failed: {check}: {detail}")
    if problem is not None:
        say(f"PT-ACCEPT: root kept: owner token {problem}: {root.path}")
    elif failures:
        say(f"PT-ACCEPT: root kept: check failed: {root.path}")
    return not failures


def remove_root(root: Root) -> bool:
    """Delete the runner root only if it is ours AND no cluster under it is running, unknown
    or (under pg/) left with a PID file. R1 (Codex 3f8b0974): the owner token proves
    ownership, not that processes stopped. Returns True when the root was removed."""

    if root.owner_problem() is not None:
        say(f"PT-ACCEPT: root kept: owner token {root.owner_problem()}: {root.path}")
        return False
    problems = root_cluster_problems(root)
    if problems:
        for problem in problems:
            say(f"PT-ACCEPT: root kept: cluster left: {problem}")
        return False
    shutil.rmtree(root.path)
    return True


def release_root(root: Root, summary: dict[str, Any], summary_path: Path) -> bool:
    """The last step of a passing subcommand: remove the root (rechecked there); if it must
    be kept, the subcommand fails and its summary says so. Runs before an A1 reference is
    published, so a kept root never comes with a successful reference."""

    if remove_root(root):
        return True
    summary["failures"] = [*summary.get("failures", []),
                           {"check": "root_release", "detail": f"root kept: {root.path}"}]
    summary["result"] = "failed"
    write_json(summary_path, summary)
    return False


def cmd_a1(hf: Path, venv: Path, evidence: Path, workers: list[int]) -> int:
    a1 = evidence / "a1"
    common_prerequisites(hf, venv)
    if (a1 / "reference.json").exists():
        raise Refused("reference_exists", f"{a1 / 'reference.json'} exists; a1 never overwrites it")
    provenance = serial_database()
    start_identity = identity(hf, venv)
    head = start_identity["head"]
    paths = makefile_paths(hf)
    root = Root()
    say(f"PT-ACCEPT: a1 root {root.path}")
    summary: dict[str, Any] = {"subcommand": "a1", "tmp_root": str(root.path), "head": head,
                               "paths": paths, "workers": workers, "runs": {},
                               "basetemps": {}, "diagnostics": {}}
    failures: list[tuple[str, str]] = []
    serial_dir = a1 / "serial"
    summary["basetemps"]["serial"] = str(root.path / "s")
    summary["runs"]["serial"] = pytest_run(hf, venv, serial_dir, paths, root.path / "s", None,
                                           True, root.path / "pg")
    run_failures, serial_status = run_checks(hf, serial_dir, head, summary["runs"]["serial"],
                                             "serial", None, False)
    failures += run_failures
    parallel: dict[int, str] = {}
    url = os.environ["HALOFLOW_TEST_DATABASE_URL"]
    for n in workers:
        out = a1 / f"n{n}"
        before = psql(url, "SELECT numbackends, xact_commit FROM pg_stat_database "
                           "WHERE datname = current_database()").stdout.strip()
        summary["basetemps"][f"n{n}"] = str(root.path / f"n{n}")
        summary["runs"][f"n{n}"] = pytest_run(hf, venv, out, paths, root.path / f"n{n}", n,
                                              True, root.path / "pg")
        after = psql(url, "SELECT numbackends, xact_commit FROM pg_stat_database "
                          "WHERE datname = current_database()").stdout.strip()
        summary["diagnostics"][f"n{n}"] = {
            "label": "diagnostic, not a zero-connection proof",
            "numbackends_xact_commit_before": before, "after": after,
        }
        run_failures, status = run_checks(hf, out, head, summary["runs"][f"n{n}"], f"n{n}", n,
                                          True)
        failures += run_failures
        parallel[n] = status
        code, text = compare(hf, serial_dir / "nodes.json", out / "nodes.json")
        summary["runs"][f"n{n}"]["compare_with_serial"] = code
        if code != 0:
            failures.append(("compare", f"serial vs n{n}: comparator exit {code}: {text[:800]}"))
    status_list = sys.modules[__name__].status_problems(serial_status, parallel)
    summary["status"] = {
        "serial": serial_status, "parallel": {str(k): v for k, v in parallel.items()},
    }
    failures += [("status", p) for p in status_list]
    end_identity = identity(hf, venv)
    failures += [
        ("identity", f"changed during a1: {d}")
        for d in identity_diff(start_identity, end_identity)
    ]
    summary["identity"] = start_identity
    failures += [("clusters_left", p) for p in root_cluster_problems(root)]
    ok = finish(root, failures, summary, a1 / "summary.json")
    if not ok:
        return 1
    if not release_root(root, summary, a1 / "summary.json"):
        return 1
    reference = {
        "schema": REFERENCE_SCHEMA,
        "result": "passed",
        "identity": start_identity,
        "serial_url_provenance": provenance,
        "workers": workers,
        "tmp_root": str(root.path),
        "basetemps": summary["basetemps"],
        "artifacts": a1_artifacts(a1),
    }
    ref_path = a1 / "reference.json"
    ref_path.write_text(json.dumps(reference, indent=1, sort_keys=True) + "\n")
    digest = sha256_file(ref_path)
    (a1 / "reference.sha256").write_text(f"{digest}  reference.json\n")
    for path in a1.rglob("*"):
        if path.is_file():
            path.chmod(path.stat().st_mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))
    say(f"PT-ACCEPT: a1 passed; reference sha256 {digest}")
    return 0


def verify_reference(hf: Path, venv: Path, ref_path: Path, digest: str) -> dict[str, Any]:
    if not ref_path.is_file():
        raise Refused("reference_missing", f"{ref_path} does not exist")
    try:
        reference: dict[str, Any] = json.loads(ref_path.read_text())
    except ValueError as exc:
        raise Refused("reference_invalid", f"{ref_path}: {exc}") from exc
    if reference.get("schema") != REFERENCE_SCHEMA or reference.get("result") != "passed":
        raise Refused("reference_invalid", "schema or result is not a passed A1 reference")
    actual = sha256_file(ref_path)
    if actual != digest:
        raise Refused("reference_sha256", f"reference.json sha256 {actual} != {digest}")
    a1 = ref_path.parent
    for rel, expected in sorted(reference.get("artifacts", {}).items()):
        path = a1 / rel
        if not path.is_file():
            raise Refused("artifact_digest", f"{rel} missing")
        if sha256_file(path) != expected:
            raise Refused("artifact_digest", f"{rel} sha256 differs from the reference")
    nodes = a1 / "serial" / "nodes.json"
    code, text = compare(hf, nodes, nodes)
    if code != 0:
        raise Refused("reference_record", f"serial nodes.json invalid (exit {code}): {text[:300]}")
    diff = identity_diff(reference.get("identity", {}), identity(hf, venv))
    if diff:
        raise Refused("identity", "; ".join(diff))
    return reference


def cmd_a2(hf: Path, venv: Path, evidence: Path, ref_path: Path, digest: str) -> int:
    common_prerequisites(hf, venv)
    reference = verify_reference(hf, venv, ref_path, digest)
    a2 = evidence / "a2"
    a1 = ref_path.parent
    serial = json.loads((a1 / "serial" / "nodes.json").read_text())
    paths = makefile_paths(hf)
    head = reference["identity"]["head"]
    root = Root()
    say(f"PT-ACCEPT: a2 root {root.path}")
    summary: dict[str, Any] = {
        "subcommand": "a2", "tmp_root": str(root.path), "reference": str(ref_path),
        "reference_sha256": digest, "identity_match": True,
        "serial_url_passed_to_children": False, "modules": [],
    }
    failures: list[tuple[str, str]] = []
    modules = sorted({n.split("::", 1)[0] for n in serial["collected"]})
    a2.mkdir(parents=True, exist_ok=True)
    listing = "".join(f"{m}\n" for m in modules)
    (a2 / "modules.txt").write_text(listing)
    summary["modules_sha256"] = sha256_bytes(listing.encode())
    outside = [
        m for m in modules
        if not any(m == p or m.startswith(p.rstrip("/") + "/") for p in paths)
    ]
    if outside:
        failures.append(("modules", f"modules outside PT_PATHS: {outside}"))
    per_module: dict[str, dict[str, Any]] = {}
    width = max(3, len(str(len(modules))))
    for index, module in enumerate(modules):
        tag = str(index).zfill(width)
        out = a2 / tag
        result = pytest_run(hf, venv, out, [module], root.path / f"m{tag}", 1, False,
                            root.path / "pg")
        run_failures, _ = run_checks(hf, out, head, result, f"module {module}", 1, False)
        failures += run_failures
        entry = {"module": module, "dir": tag, "exit": result["exit"],
                 "wall_seconds": result["wall_seconds"]}
        try:
            record = json.loads((out / "nodes.json").read_text())
        except (OSError, ValueError):
            record = {"collected": [], "phases": {}}
        per_module[module] = record
        write_json(out / "serial-projection.json", project(serial, module))
        code, text = compare(hf, out / "serial-projection.json", out / "nodes.json")
        entry["compare_with_projection"] = code
        if code != 0:
            failures.append(("compare", f"module {module}: projection compare exit {code}: "
                             f"{text[:800]}"))
        summary["modules"].append(entry)
    failures += [("coverage", p)
                 for p in sys.modules[__name__].coverage_problems(serial, per_module)]
    for rel, expected in sorted(reference.get("artifacts", {}).items()):
        path = a1 / rel
        if not path.is_file() or sha256_file(path) != expected:
            failures.append(("artifact_digest", f"A1 artifact {rel} changed during a2"))
    diff = identity_diff(reference.get("identity", {}), identity(hf, venv))
    if diff:
        summary["identity_match"] = False
        failures += [("identity", f"changed during a2: {d}") for d in diff]
    failures += [("clusters_left", p) for p in root_cluster_problems(root)]
    ok = finish(root, failures, summary, a2 / "summary.json")
    if not ok:
        return 1
    if not release_root(root, summary, a2 / "summary.json"):
        return 1
    say(f"PT-ACCEPT: a2 passed; {len(modules)} modules")
    return 0


CRASH_ENV = "HALOFLOW_TEST_PT_CRASH_CONTROL"
CRASH_WORKER = "gw1"


def crash_problems(meta: dict[str, Any]) -> list[str]:
    return [p for p in meta.get("problems", [])
            if "crash item" in p or "testnodedown" in p or "went down" in p
            or "started twice" in p]


def cmd_a3(hf: Path, venv: Path, evidence: Path, ref_path: Path, digest: str,
           workers: int, kill_after: int) -> int:
    """A3 real crash control: the full PT_PATHS at -n <workers>; worker gw1 SIGKILLs itself
    after its <kill_after>-th finished test. Passes only if the run fails, the xdist metadata
    names the crash, the comparator against the verified A1 serial record exits 2, and no
    cluster of the invocation is left running."""
    common_prerequisites(hf, venv)
    if workers < 2:
        raise Refused("workers", "a3 needs at least two workers")
    if kill_after < 1:
        raise Refused("kill_after", "--kill-after must be at least 1")
    reference = verify_reference(hf, venv, ref_path, digest)
    a1 = ref_path.parent
    a3 = evidence / "a3"
    if a3.exists():
        raise Refused("evidence_exists", f"{a3} exists; a3 never reuses an evidence directory")
    head = reference["identity"]["head"]
    paths = makefile_paths(hf)
    root = Root()
    say(f"PT-ACCEPT: a3 root {root.path}")
    summary: dict[str, Any] = {"subcommand": "a3", "tmp_root": str(root.path), "head": head,
                               "reference": str(ref_path), "reference_sha256": digest,
                               "workers": workers,
                               "crash_control": f"{CRASH_WORKER}:{kill_after}"}
    failures: list[tuple[str, str]] = []
    os.environ[CRASH_ENV] = f"{CRASH_WORKER}:{kill_after}"
    try:
        result = pytest_run(hf, venv, a3, paths, root.path / "c", workers, True, root.path / "pg")
    finally:
        os.environ.pop(CRASH_ENV, None)
    summary["run"] = result
    if int(result["exit"]) == 0:
        failures.append(("crash_exit", "the crashed run exited 0"))
    try:
        meta = json.loads((a3 / "xdist.json").read_text())
    except (OSError, ValueError) as exc:
        meta = {}
        failures.append(("xdist", f"xdist metadata unreadable: {exc}"))
    named = crash_problems(meta)
    summary["xdist_crash_entries"] = named
    if meta and not named:
        failures.append(("crash_entry", f"no crash entry in xdist problems {meta.get('problems')}"))
    code, text = compare(hf, a1 / "serial" / "nodes.json", a3 / "nodes.json")
    summary["compare_with_serial"] = code
    if code != 2:
        failures.append(("compare", f"serial vs crashed run: comparator exit {code} (want 2): "
                         f"{text[:500]}"))
    left = sorted(str(p) for p in (root.path / "pg").rglob("postmaster.pid"))
    summary["postmaster_pid_files_left"] = left
    if left:
        failures.append(("clusters_left", f"postmaster.pid still present: {left}"))
    diff = identity_diff(reference.get("identity", {}), identity(hf, venv))
    failures += [("identity", f"changed during a3: {d}") for d in diff]
    failures += [("teardown", p) for p in teardown_problems(a3 / "pt-evidence.json", "a3")]
    failures += [("clusters_left", p) for p in root_cluster_problems(root)]
    ok = finish(root, failures, summary, a3 / "summary.json")
    if not ok:
        return 1
    if not release_root(root, summary, a3 / "summary.json"):
        return 1
    say(f"PT-ACCEPT: a3 passed; crash detected ({len(named)} entries), comparator exit 2")
    return 0


def parse_workers(text: str) -> list[int]:
    values = [int(v) for v in text.split(",") if v.strip()]
    if not values or any(v < 1 for v in values):
        raise argparse.ArgumentTypeError(f"bad --workers {text!r}")
    return values


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="pt_accept.py")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("a1")
    p2 = sub.add_parser("a2")
    p3 = sub.add_parser("a3")
    for p in (p1, p2, p3):
        p.add_argument("--venv", type=Path, required=True)
        p.add_argument("--evidence", type=Path, required=True)
    p1.add_argument("--workers", type=parse_workers, default=[2, 4])
    for p in (p2, p3):
        p.add_argument("--reference", type=Path, required=True)
        p.add_argument("--reference-sha256", required=True)
    p3.add_argument("--workers", type=int, default=2)
    p3.add_argument("--kill-after", type=int, default=50)
    args = parser.parse_args(argv)
    hf = Path.cwd()
    try:
        if args.cmd == "a1":
            return cmd_a1(hf, args.venv, args.evidence, args.workers)
        if args.cmd == "a3":
            return cmd_a3(hf, args.venv, args.evidence, args.reference, args.reference_sha256,
                          args.workers, args.kill_after)
        return cmd_a2(hf, args.venv, args.evidence, args.reference, args.reference_sha256)
    except Refused as refused:
        say(f"PT-ACCEPT: refused: {refused.key}: {refused.detail}")
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
