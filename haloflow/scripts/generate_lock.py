"""PT D1 -- regenerate a target's locks from their pins and compare with the committed locks.

Run on the target the locks name (macos-arm64-cp312 locally, linux-x86_64-cp312 in the
dispatch-only pt-equivalence job), from `haloflow/`:

    python3 -I scripts/generate_lock.py --target <target> --locks locks --out <dir>

For each committed lock of the target (`<target>.bootstrap.txt`, `<target>.txt`), every pin
`name==version` is downloaded on its own with

    <python> -m pip download --isolated --no-cache-dir --only-binary=:all: --no-deps
        --index-url https://pypi.org/simple --dest <dir>/wheels/<lock>/<name> name==version

and the lock is rewritten from the downloaded file: `name==version --hash=sha256:<digest>`,
in the committed order, under the committed two header lines and a recomputed count line.
The generated locks, a per-pin log and `generate-lock.json` (target, interpreter, pip version,
per-pin file name and digest, the committed and generated sha256 and the differing pins) go to
`<dir>`. Exit 0: every generated lock is byte-identical to the committed one. Exit 1: a lock
differs or a pin could not be downloaded as exactly one wheel. Exit 2: usage or premise error
(unknown target, the interpreter is not the target, unreadable lock).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lockfile  # noqa: E402

INDEX = "https://pypi.org/simple"
HEADER_COUNT = "# {n} distributions, every one pinned == with --hash=sha256."


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def host_target(python: str) -> str:
    """The approved target the interpreter actually is, or '' if none."""
    probe = (
        "import platform, sys; "
        "print(sys.platform, platform.machine(), f'cp{sys.version_info[0]}{sys.version_info[1]}')"
    )
    out = subprocess.run([python, "-I", "-c", probe], capture_output=True, text=True, check=True)
    plat, machine, tag = out.stdout.split()
    plat = {"darwin": "macosx"}.get(plat, plat)
    for name, (p, m, t) in lockfile.APPROVED_TARGETS.items():
        if (p, m, t) == (plat, machine, tag):
            return name
    return ""


def pins_in_order(path: Path) -> tuple[list[str], list[tuple[str, str]]]:
    """(the two leading header lines, [(name as written, version)] in file order)."""
    lockfile.parse_lock(path)  # the single parser's premises first
    lines = path.read_text(encoding="utf-8").splitlines()
    header = [ln for ln in lines[:3] if ln.startswith("#")]
    if len(header) != 3:
        raise lockfile.LockError(f"{path}: expected three header lines")
    pins = []
    for ln in lines[3:]:
        if ln.strip() and not ln.startswith("#"):
            name, rest = ln.split("==", 1)
            pins.append((name, rest.split()[0]))
    return header[:2], pins


def download(python: str, name: str, version: str, dest: Path) -> tuple[list[Path], str]:
    dest.mkdir(parents=True, exist_ok=True)
    cmd = [
        python, "-m", "pip", "download", "--isolated", "--no-cache-dir",
        "--only-binary=:all:", "--no-deps", "--index-url", INDEX,
        "--dest", str(dest), f"{name}=={version}",
    ]
    p = subprocess.run(cmd, capture_output=True, text=True)
    log = f"$ {' '.join(cmd)}\nexit {p.returncode}\n{p.stdout}{p.stderr}\n"
    files = sorted(f for f in dest.iterdir() if f.is_file()) if p.returncode == 0 else []
    return files, log


def generate(python: str, lock: Path, out: Path, log: list[str]) -> dict[str, object]:
    header, pins = pins_in_order(lock)
    lines = [*header, HEADER_COUNT.format(n=len(pins))]
    per_pin: dict[str, dict[str, str]] = {}
    problems: list[str] = []
    for name, version in pins:
        files, text = download(python, name, version, out / "wheels" / lock.stem / name)
        log.append(text)
        if len(files) != 1 or not files[0].name.endswith(".whl"):
            problems.append(f"{name}=={version}: expected one wheel, got {[f.name for f in files]}")
            continue
        digest = sha256(files[0].read_bytes())
        per_pin[name] = {"version": version, "file": files[0].name, "sha256": digest}
        lines.append(f"{name}=={version} --hash=sha256:{digest}")
    gen = out / lock.name
    gen.write_text("\n".join(lines) + "\n", encoding="utf-8")
    committed = lockfile.parse_lock(lock)
    generated = lockfile.parse_lock(gen) if not problems else {}
    differing = sorted(n for n in committed if committed[n] != generated.get(n))
    identical = not problems and gen.read_bytes() == lock.read_bytes()
    return {
        "lock": lock.name,
        "committed_sha256": sha256(lock.read_bytes()),
        "generated_sha256": sha256(gen.read_bytes()),
        "identical": identical,
        "differing_pins": differing,
        "problems": problems,
        "pins": per_pin,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--target", required=True)
    ap.add_argument("--locks", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--python", default=sys.executable)
    a = ap.parse_args(argv)
    if a.target not in lockfile.APPROVED_TARGETS:
        print(f"generate_lock: unknown target {a.target!r}", file=sys.stderr)
        return 2
    try:
        actual = host_target(a.python)
    except (OSError, subprocess.CalledProcessError, ValueError) as exc:
        print(f"generate_lock: cannot probe {a.python}: {exc}", file=sys.stderr)
        return 2
    if actual != a.target:
        print(f"generate_lock: {a.python} is {actual or 'no approved target'}, not {a.target}",
              file=sys.stderr)
        return 2
    if a.out.exists() and any(a.out.iterdir()):
        print(f"generate_lock: {a.out} exists and is not empty", file=sys.stderr)
        return 2
    a.out.mkdir(parents=True, exist_ok=True)
    pip_version = subprocess.run(
        [a.python, "-m", "pip", "--version"], capture_output=True, text=True
    ).stdout.strip()
    log: list[str] = []
    results = []
    try:
        for suffix in (".bootstrap.txt", ".txt"):
            results.append(generate(a.python, a.locks / f"{a.target}{suffix}", a.out, log))
    except lockfile.LockError as exc:
        print(f"generate_lock: {exc}", file=sys.stderr)
        return 2
    (a.out / "generate-lock.log").write_text("".join(log), encoding="utf-8")
    report = {
        "target": a.target,
        "python": a.python,
        "python_version": subprocess.run(
            [a.python, "-I", "-c", "import platform; print(platform.python_version())"],
            capture_output=True, text=True,
        ).stdout.strip(),
        "host": f"{platform.system()} {platform.machine()}",
        "pip": pip_version,
        "index": INDEX,
        "locks": results,
    }
    (a.out / "generate-lock.json").write_text(json.dumps(report, indent=2) + "\n",
                                              encoding="utf-8")
    ok = all(r["identical"] for r in results)
    for r in results:
        state = "identical" if r["identical"] else f"DIFFERS {r['differing_pins']} {r['problems']}"
        print(f"generate_lock: {a.target} {r['lock']}: {state}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
