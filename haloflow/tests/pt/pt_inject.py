"""Test-only fault injection for PT rows (provenance "inj"). Never loaded by the gate.

Loaded in nested runs with ``-p pt_inject`` and configured by the ``PT_INJECT`` environment
variable (a JSON object). At import it patches the documented module-level seams of the
committed code; the hooks under test call through those seams, so a patched seam changes
exactly one behaviour and everything else runs as committed.

Seams (contract, pinned with the tests):
  ``ci_pytest_nodes``: ``_on_collection_finished(worker_id, ids)``,
  ``_on_testnodedown(worker_id, error)``, ``_on_logreport(report)``.
  ``pt_clusters``: ``_initdb(data_dir)``, ``_start_cluster(entry)``, ``_choose_port()``,
  ``_publish_manifest(path, manifest)``, ``_bind_target(entry)``, ``bind_worker(config)``,
  ``_select_entry(manifest, worker_id)`` (the entry a worker binds AND verifies against) and
  ``_consume(entry)`` (marks ``w<i>/consumed``; raises if already consumed) (RED r2).

Keys of ``PT_INJECT``:
  ``drop_nodedown``: worker id whose testnodedown is suppressed on the controller (C5).
  ``drop_collection``: worker id whose collection-finished is suppressed (C6).
  ``duplicate_call``: nodeid whose call report is delivered twice (C7).
  ``initdb_fail``: cluster index whose initdb raises (L2).
  ``initdb_barrier``: directory; the second initdb writes ``waiting`` there and blocks until
    ``release`` exists (L1).
  ``port_collisions``: k; the first k cluster starts find their bind-checked port taken by a
    listener opened between the check and ``pg_ctl start`` (L3).
  ``manifest_edit``: ``dup_port`` | ``dup_sysid`` | ``wrong_token`` | ``pg16`` (L4).
  ``reinject_url``: URL set in a worker's environment before binding (B2).
  ``bind_target``: URL every worker binds to instead of its entry (B4, I3 with the w0 URL).
  ``shared_cluster``: true: every worker binds to entry w0 (I3).
  ``rebind``: true: a worker binds a second time (B5).
  ``publish_fault``: ``worker_write`` | ``double`` | ``direct`` (C8, RED r2): a worker also
    publishes the node record through ``write_atomic`` at its own session finish; the
    controller publishes it twice; or the controller writes it directly (no temporary file
    and no ``os.replace``).
"""

from __future__ import annotations

import importlib
import json
import os
import socket
import time
from pathlib import Path
from typing import Any

SPEC: dict[str, Any] = json.loads(os.environ.get("PT_INJECT", "{}") or "{}")
_HELD: list[socket.socket] = []


def _patch_nodes() -> None:
    nodes: Any = importlib.import_module("ci_pytest_nodes")

    if "drop_nodedown" in SPEC:
        original = nodes._on_testnodedown

        def drop_nodedown(worker_id: str, error: object) -> None:
            if worker_id != SPEC["drop_nodedown"]:
                original(worker_id, error)

        nodes._on_testnodedown = drop_nodedown

    if "drop_collection" in SPEC:
        original_c = nodes._on_collection_finished

        def drop_collection(worker_id: str, ids: list[str]) -> None:
            if worker_id != SPEC["drop_collection"]:
                original_c(worker_id, ids)

        nodes._on_collection_finished = drop_collection

    if "duplicate_call" in SPEC:
        original_l = nodes._on_logreport

        def duplicate(report: Any) -> None:
            original_l(report)
            if report.nodeid == SPEC["duplicate_call"] and report.when == "call":
                original_l(report)

        nodes._on_logreport = duplicate

    fault = SPEC.get("publish_fault")
    if fault == "double":
        original_w = nodes.write_atomic

        def twice(path: Path, data: dict[str, Any]) -> None:
            original_w(path, data)
            original_w(path, data)

        nodes.write_atomic = twice
    elif fault == "direct":

        def direct(path: Path, data: dict[str, Any]) -> None:
            with open(path, "w") as handle:
                handle.write(json.dumps(data, sort_keys=True) + "\n")

        nodes.write_atomic = direct


def pytest_sessionfinish(session: Any, exitstatus: Any) -> None:
    """C8 ``worker_write``: a worker publishes the node record itself."""

    worker = os.environ.get("PYTEST_XDIST_WORKER")
    target = os.environ.get("CI_PYTEST_NODES_FILE")
    if SPEC.get("publish_fault") == "worker_write" and worker and target:
        nodes: Any = importlib.import_module("ci_pytest_nodes")
        nodes.write_atomic(Path(target), {"schema": "worker", "worker": worker})


def _patch_clusters() -> None:
    pc: Any = importlib.import_module("pt_clusters")

    if "initdb_fail" in SPEC or "initdb_barrier" in SPEC:
        original_i = pc._initdb
        calls = {"n": 0}

        def initdb(data_dir: Path) -> None:
            index = calls["n"]
            calls["n"] += 1
            if SPEC.get("initdb_fail") == index:
                raise RuntimeError(f"PT_INJECT: initdb of cluster {index} forced to fail")
            if "initdb_barrier" in SPEC and index == 1:
                barrier = Path(SPEC["initdb_barrier"])
                (barrier / "waiting").write_text(str(data_dir))
                deadline = time.monotonic() + 120
                while not (barrier / "release").exists():
                    if time.monotonic() > deadline:
                        raise RuntimeError("PT_INJECT: initdb barrier never released")
                    time.sleep(0.05)
            original_i(data_dir)

        pc._initdb = initdb

    if "port_collisions" in SPEC:
        original_s = pc._start_cluster
        left = {"n": int(SPEC["port_collisions"])}

        def start(entry: dict[str, Any]) -> Any:
            if left["n"] > 0:
                left["n"] -= 1
                taker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                taker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
                taker.bind(("127.0.0.1", int(entry["port"])))
                taker.listen(1)
                _HELD.append(taker)
            return original_s(entry)

        pc._start_cluster = start

    if "manifest_edit" in SPEC:
        original_p = pc._publish_manifest

        def publish(path: Path, manifest: dict[str, Any]) -> None:
            entries = manifest["workers"]
            kind = SPEC["manifest_edit"]
            if kind == "dup_port":
                entries[1]["port"] = entries[0]["port"]
            elif kind == "dup_sysid":
                entries[1]["system_identifier"] = entries[0]["system_identifier"]
            elif kind == "wrong_token":
                manifest["token"] = "0" * 32
            elif kind == "pg16":
                entries[0]["pg_version"] = 160000
            original_p(path, manifest)

        pc._publish_manifest = publish

    if "bind_target" in SPEC:

        def bind_target(entry: dict[str, Any]) -> Any:
            return SPEC["bind_target"]

        pc._bind_target = bind_target

    if SPEC.get("shared_cluster"):
        # RED r2 (Codex 47c1903b F1): isolation deliberately removed. Every worker selects
        # entry w0 (so it binds AND verifies against w0, passing the system_identifier/token
        # checks) and consumed-marking is skipped, so the second worker is not refused as a
        # rebind. The row then reaches its collision and lock checks on one real cluster.
        def select_entry(manifest: dict[str, Any], worker_id: str) -> dict[str, Any]:
            first: dict[str, Any] = manifest["workers"][0]
            return first

        def consume(entry: dict[str, Any]) -> None:
            return None

        pc._select_entry = select_entry
        pc._consume = consume

    if "reinject_url" in SPEC and os.environ.get("PYTEST_XDIST_WORKER"):
        os.environ["HALOFLOW_TEST_DATABASE_URL"] = SPEC["reinject_url"]

    if SPEC.get("rebind"):
        original_w = pc.bind_worker

        def bind_twice(config: Any) -> Any:
            result = original_w(config)
            for key in ("HALOFLOW_TEST_DATABASE_URL", "HALOFLOW_MIGRATION_DATABASE_URL"):
                os.environ.pop(key, None)
            original_w(config)
            return result

        pc.bind_worker = bind_twice


_patch_nodes()
if SPEC.keys() - {"drop_nodedown", "drop_collection", "duplicate_call", "publish_fault"}:
    _patch_clusters()
