#!/usr/bin/env python3
"""Build the HERMETIC historical-installer fixtures (TEST ONLY, VBC P1a v1r25; Codex
codex_b2-legacy-fixture-ruling-2026-12-22.md). SYNTHETIC ONLY.

A legacy installer fixture freezes the COMPLETE source closure its child imports, taken from the
fixture's own immutable commit: every git blob under `haloflow/src/haloflow/` and
`haloflow/alembic/` at that commit, byte-identical (nothing patched, no pin regenerated). The
earlier fixtures froze only `haloflow/src/haloflow/synthetic/` and borrowed the live Alembic tree
and the live non-synthetic modules, so the first migration after 009 broke them.

    python scripts/build_legacy_fixtures.py [--check]

Writes, per fixture, `tests/synthetic/fixtures/<name>.zip` (paths as in git, sorted, fixed
timestamps, deflate level 9) and `<name>.manifest.json` ({"commit", "paths": {path: blob}}).
`--check` rebuilds in memory and compares bytes with the committed files. Requires the commits
in the local object store (`git cat-file -e <commit>`).
"""

from __future__ import annotations

import argparse
import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

HALOFLOW = Path(__file__).resolve().parent.parent
REPO = HALOFLOW.parent
FIXTURES = HALOFLOW / "tests" / "synthetic" / "fixtures"
ROOTS = ("haloflow/src/haloflow/", "haloflow/alembic/")
FIXTURE_COMMITS = {
    # accepted B2 (Option B), the B3a F-R1 legacy writer
    "b2_e05bc51_hermetic": "e05bc51049ae53a67e5fb1cba8c7d20ac2e6f5e7",
    # merged E3b, the E4 pre-E4 writer
    "el4_3a8b884_hermetic": "3a8b884313fec1dbec1c3eb5f16908e7e0104664",
}


def git(*args: str) -> bytes:
    return subprocess.run(["git", "-C", str(REPO), *args], check=True,
                          capture_output=True).stdout


def tree(commit: str) -> dict[str, str]:
    """{path: blob id} of every regular file under ROOTS at `commit`."""
    out: dict[str, str] = {}
    for line in git("ls-tree", "-r", "-z", commit, "--", *ROOTS).split(b"\0"):
        if not line:
            continue
        meta, path = line.decode().split("\t", 1)
        mode, kind, blob = meta.split()
        if kind != "blob" or mode not in ("100644", "100755"):
            raise SystemExit(f"unexpected entry {mode} {kind} {path}")
        out[path] = blob
    return dict(sorted(out.items()))


def build(commit: str) -> tuple[bytes, bytes]:
    paths = tree(commit)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for path, blob in paths.items():
            info = zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, git("cat-file", "blob", blob), compresslevel=9)
    manifest = json.dumps({"commit": commit, "paths": paths}, indent=1, sort_keys=True) + "\n"
    return buf.getvalue(), manifest.encode()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    ok = True
    for name, commit in FIXTURE_COMMITS.items():
        data, manifest = build(commit)
        targets = {FIXTURES / f"{name}.zip": data, FIXTURES / f"{name}.manifest.json": manifest}
        for path, want in targets.items():
            if args.check:
                same = path.exists() and path.read_bytes() == want
                ok &= same
                print(f"{'MATCHES' if same else 'DIFFERS'} {path.name}")
            else:
                path.write_bytes(want)
                print(f"wrote {path.name} ({len(want)} bytes)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
