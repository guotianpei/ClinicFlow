"""Observation helpers for the PT I4 consumers. Frozen with the PT tests."""

import json
import os
import time

import psycopg


def observe(module: str, test: str, url: str, counts: dict[str, int]) -> None:
    with psycopg.connect(url) as conn:
        row = conn.execute("SELECT system_identifier FROM pg_control_system()").fetchone()
    assert row is not None
    worker = os.environ.get("PYTEST_XDIST_WORKER", "serial")
    out = os.path.join(os.environ["PT_I4_DIR"], f"obs.{worker}.{module}.{test}.json")
    with open(out, "w") as handle:
        json.dump(
            {
                "worker": worker,
                "pid": os.getpid(),
                "module": module,
                "test": test,
                "migrated_database": counts["migrated_database"],
                "role_logins": counts["role_logins"],
                "sysid": str(row[0]),
            },
            handle,
        )


def rendezvous(group: str, timeout: float = 60) -> None:
    """Prove two groups run concurrently on two distinct workers: write our worker id and
    wait (bounded) for the other group's file carrying a different worker id."""

    base = os.environ["PT_I4_DIR"]
    worker = os.environ.get("PYTEST_XDIST_WORKER", "serial")
    with open(os.path.join(base, f"rv.{group}"), "w") as handle:
        handle.write(worker)
    other = os.path.join(base, "rv." + ("wB" if group == "wA" else "wA"))
    deadline = time.monotonic() + timeout
    while True:
        if os.path.exists(other):
            with open(other) as handle:
                theirs = handle.read()
            if theirs and theirs != worker:
                return
            assert theirs != worker, f"both groups on one worker {worker}"
        assert time.monotonic() < deadline, "rendezvous timed out (groups not concurrent)"
        time.sleep(0.05)
