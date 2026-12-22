"""Hermetic legacy-installer child (TEST ONLY; VBC P1a v1r25, Codex
codex_b2-legacy-fixture-ruling-2026-12-22.md). Runs a GENUINE historical synthetic installer
(e05bc51 accepted B2, or 3a8b884 pre-E4) in a fresh `python -I` process, importing ONLY that
commit's own source.

The fixture zip holds every blob under `haloflow/src/haloflow/` and `haloflow/alembic/` at the
fixture's commit (`scripts/build_legacy_fixtures.py`); the manifest lists each path's git blob id.
The parent pins both files' sha256; this child verifies that the zip's file set equals the
manifest and that every extracted file has its manifest blob id, then puts the extracted
`haloflow/src` FIRST on sys.path. The historical `migrate.py` derives its script location as
parents[3]/alembic, i.e. the extracted historical Alembic tree. Nothing is patched.

argv[1] = JSON {zip, manifest, extract_to, environ, action in {"init", "status"}, tag}
Prints `<tag>ORIGIN <json>` (import origins, Alembic head, library versions) and then exactly one
`<tag> <json>` result line: {"ok": true, "phase"|"status": ...} or the refusal with its code,
SyntheticRefused detail codes and the exception-type chain (never a message: messages may name a
connection string).
"""

from __future__ import annotations

import hashlib
import importlib
import json
import sys
import zipfile
from pathlib import Path
from typing import Any


def git_blob_id(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def extract_verified(zip_path: Path, manifest_path: Path, dest: Path) -> tuple[Path, str]:
    manifest = json.loads(manifest_path.read_bytes())
    paths: dict[str, str] = manifest["paths"]
    with zipfile.ZipFile(zip_path) as z:
        names = sorted(z.namelist())
        if names != sorted(paths):
            raise SystemExit(f"fixture file set differs from manifest: {len(names)}/{len(paths)}")
        z.extractall(dest)
    for path, blob in paths.items():
        if git_blob_id((dest / path).read_bytes()) != blob:
            raise SystemExit(f"fixture blob mismatch: {path}")
    return dest / "haloflow" / "src", str(manifest["commit"])


def _chain(e: BaseException) -> list[str]:
    out: list[str] = []
    cur: BaseException | None = e
    while cur is not None and len(out) < 8:
        out.append(type(cur).__name__)
        cur = cur.__cause__ or cur.__context__
    return out


def _detail(e: BaseException) -> list[str] | None:
    detail = getattr(e, "detail", None)
    if isinstance(detail, tuple) and all(isinstance(d, str) and len(d) <= 64 for d in detail):
        return list(detail)
    return None


def origins(dest: Path, src: Path, commit: str) -> dict[str, Any]:
    from importlib.metadata import version

    from alembic.script import ScriptDirectory

    root = dest.resolve()
    loaded = {name: m for name, m in sorted(sys.modules.items())
              if name == "haloflow" or name.startswith("haloflow.")}
    mods = {name: getattr(m, "__file__", None) for name, m in loaded.items()}

    def locations(m: Any) -> list[str]:
        # a namespace package (e.g. haloflow.m01.manifests) has no __file__: its __path__ counts
        f = getattr(m, "__file__", None)
        return [f] if f else [str(p) for p in getattr(m, "__path__", [])]

    foreign = sorted(name for name, m in loaded.items()
                     if not locations(m)
                     or not all(Path(p).resolve().is_relative_to(root) for p in locations(m)))
    alembic_dir = src.parent / "alembic"
    return {"commit": commit, "haloflow": mods.get("haloflow"),
            "provision": mods.get("haloflow.synthetic.provision"),
            "haloflow_modules": len(mods), "foreign_modules": foreign,
            "alembic_dir": str(alembic_dir),
            "alembic_head": ScriptDirectory(str(alembic_dir)).get_current_head(),
            "python": sys.version.split()[0], "flags_isolated": bool(sys.flags.isolated),
            "versions": {d: version(d) for d in ("psycopg", "alembic", "sqlalchemy")}}


def main() -> None:
    cfg = json.loads(sys.argv[1])
    tag = str(cfg["tag"])
    sys.dont_write_bytecode = True
    dest = Path(cfg["extract_to"])
    origin: dict[str, Any] = {}
    out: dict[str, Any]
    try:
        src, commit = extract_verified(Path(cfg["zip"]), Path(cfg["manifest"]), dest)
        sys.path.insert(0, str(src))
        provision = importlib.import_module("haloflow.synthetic.provision")
        try:
            if cfg["action"] == "init":
                out = {"ok": True,
                       "phase": provision.init(cfg["environ"], attest_flag=True).phase}
            else:
                st = provision.status(cfg["environ"])
                out = {"ok": True,
                       "status": {k: st[k] for k in ("phase", "sealed", "attested")}}
        finally:
            origin = origins(dest, src, commit)
    except Exception as e:  # noqa: BLE001 - reported to the parent row
        out = {"ok": False, "type": type(e).__name__, "code": getattr(e, "code", None),
               "detail": _detail(e), "chain": _chain(e)}
    print(f"{tag}ORIGIN " + json.dumps(origin, default=str), flush=True)
    print(f"{tag} " + json.dumps(out, default=str), flush=True)


if __name__ == "__main__":
    main()
