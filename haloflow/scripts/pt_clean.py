"""Classify and clean PT invocation directories (PT CP0 D5). Local tool; stdlib only.

usage: python3 -I scripts/pt_clean.py --root DIR [--older-than D] [--stop-orphans]

Examines only the direct children of ``--root`` named ``haloflow-pt-*`` and prints a JSON
list of ``{"path", "class", "action"}``:

  live            ``controller.lock`` is held (the kernel releases it on any controller
                  death): untouched, whatever its age.
  orphan-running  lock free, some data dir has a running postmaster: refused, nothing
                  deleted. With ``--stop-orphans`` each running postmaster is first checked:
                  its ``postmaster.pid`` data dir lies inside this invocation directory and a
                  connection over its socket returns a ``pt_owner`` token equal to
                  ``invocation.json``'s token. Only then ``pg_ctl stop -m fast -w``; then the
                  directory is removed after a recheck shows nothing running (two entries,
                  ``stopped`` then ``removed``). On any mismatch: refused, left running.
  stale-stopped   lock free, nothing running, older than D: removed (rechecked first).
  stopped         lock free, nothing running, younger than D: kept.
  unknown         prefixed but no readable ``invocation.json``: refused.

Liveness is the lock only (no pid or age inference). No pid is ever signalled directly.
Exit 0 after classifying; 2 on a usage error.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

PREFIX = "haloflow-pt-"
SOCKET_PREFIX = "haloflow-pts-"


def parse_duration(text: str) -> float:
    match = re.fullmatch(r"(\d+(?:\.\d+)?)([smhd])", text.strip())
    if not match:
        raise argparse.ArgumentTypeError(f"bad duration {text!r} (use e.g. 0s, 30m, 1h, 2d)")
    unit = {"s": 1, "m": 60, "h": 3600, "d": 86400}[match.group(2)]
    return float(match.group(1)) * unit


def pg_bin() -> Path:
    raw = os.environ.get("HALOFLOW_SYNTHETIC_PG_BIN", "")
    if not raw:
        raise SystemExit("pt_clean: HALOFLOW_SYNTHETIC_PG_BIN is required")
    return Path(raw)


def lock_held(lock: Path) -> bool:
    if not lock.exists():
        return False
    with lock.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(handle, fcntl.LOCK_UN)
        return False


def running(data_dir: Path) -> bool:
    if not (data_dir / "postmaster.pid").exists():
        return False
    proc = subprocess.run(
        [str(pg_bin() / "pg_ctl"), "-D", str(data_dir), "status"],
        capture_output=True, text=True, check=False,
    )
    return proc.returncode == 0


def data_dirs(inv: Path, info: dict[str, Any]) -> list[Path]:
    found = {p.parent for p in inv.rglob("postmaster.pid")}
    found |= {Path(d) for d in info.get("data_dirs", []) if isinstance(d, str)}
    return sorted(found)


def owner_check(inv: Path, data_dir: Path, token: str) -> str | None:
    """None when the running postmaster is provably this invocation's; else the reason."""

    try:
        resolved = data_dir.resolve()
        resolved.relative_to(inv.resolve())
    except (OSError, ValueError):
        return f"{data_dir} is not inside {inv}"
    try:
        lines = (data_dir / "postmaster.pid").read_text().splitlines()
        pid_data_dir = Path(lines[1]).resolve()
        port = int(lines[3])
        socket_dir = lines[4].strip()
    except (OSError, IndexError, ValueError) as exc:
        return f"unreadable postmaster.pid: {exc}"
    if pid_data_dir != resolved:
        return f"postmaster.pid names {pid_data_dir}"
    proc = subprocess.run(
        [str(pg_bin() / "psql"), "-X", "-A", "-t", "-h", socket_dir, "-p", str(port),
         "-U", "postgres", "-d", "postgres", "-c", "SELECT token FROM public.pt_owner"],
        capture_output=True, text=True, check=False,
        env={"PATH": os.environ.get("PATH", ""), "PGCONNECT_TIMEOUT": "10"},
    )
    if proc.returncode != 0:
        return f"token query failed: {proc.stderr.strip()}"
    if proc.stdout.strip() != token:
        return "pt_owner token differs from invocation.json"
    return None


def remove(inv: Path, info: dict[str, Any]) -> None:
    """Remove the invocation directory and its recorded short socket directory, if any."""

    shutil.rmtree(inv)
    sock = info.get("socket_root")
    if isinstance(sock, str) and Path(sock).name.startswith(SOCKET_PREFIX):
        shutil.rmtree(sock, ignore_errors=True)


def stop(data_dir: Path) -> None:
    subprocess.run(
        [str(pg_bin() / "pg_ctl"), "-D", str(data_dir), "-m", "fast", "-w", "-t", "60", "stop"],
        capture_output=True, text=True, check=False,
    )


def classify(inv: Path, older_than: float, stop_orphans: bool) -> list[dict[str, Any]]:
    def out(cls: str, action: str, **extra: Any) -> dict[str, Any]:
        return {"path": str(inv), "class": cls, "action": action, **extra}

    try:
        info = json.loads((inv / "invocation.json").read_text())
        token = str(info["token"])
    except (OSError, ValueError, KeyError, TypeError):
        return [out("unknown", "refused", reason="no readable invocation.json")]
    if lock_held(inv / "controller.lock"):
        return [out("live", "untouched")]
    dirs = data_dirs(inv, info)
    live = [d for d in dirs if running(d)]
    if live:
        if not stop_orphans:
            return [out("orphan-running", "refused", running=[str(d) for d in live])]
        reasons = {str(d): r for d in live if (r := owner_check(inv, d, token)) is not None}
        if reasons:
            return [out("orphan-running", "refused", reasons=reasons)]
        for d in live:
            stop(d)
        result = [out("orphan-running", "stopped", stopped=[str(d) for d in live])]
        still = [d for d in dirs if running(d)]
        if still or lock_held(inv / "controller.lock"):
            result.append(out("orphan-running", "refused", running=[str(d) for d in still]))
            return result
        remove(inv, info)
        result.append(out("orphan-running", "removed"))
        return result
    age = time.time() - float(info.get("created_at", 0))
    if age < older_than:
        return [out("stopped", "kept", age_seconds=round(age, 1))]
    # Recheck immediately before deletion: nothing running, lock still free.
    if any(running(d) for d in dirs) or lock_held(inv / "controller.lock"):
        return [out("stale-stopped", "refused", reason="changed during check")]
    remove(inv, info)
    return [out("stale-stopped", "removed", age_seconds=round(age, 1))]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pt_clean.py")
    parser.add_argument("--root", default=os.environ.get("RUNNER_TEMP") or "/tmp")
    parser.add_argument("--older-than", type=parse_duration, default=parse_duration("24h"))
    parser.add_argument("--stop-orphans", action="store_true")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 2)
    root = Path(args.root)
    if not root.is_dir():
        print(f"pt_clean: --root {root} is not a directory", file=sys.stderr)
        return 2
    results: list[dict[str, Any]] = []
    for inv in sorted(root.iterdir()):
        if inv.is_dir() and not inv.is_symlink() and inv.name.startswith(PREFIX):
            results += classify(inv, args.older_than, args.stop_orphans)
    print(json.dumps(results, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
