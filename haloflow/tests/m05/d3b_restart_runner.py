"""B28 (NFR-05) restart runner: ONE `run_question` in a FRESH PROCESS.

Usage: python d3b_restart_runner.py <job.json>

The job names the retained tenant (admin conninfo + role logins + tenant ids), the
appointment and question, the worker id, the shared `FileSimPayer` file, and optionally a
barrier directory: when given, the worker's `before_submit` seam writes
`<barrier>/dispatched` after `authorized` is COMMITTED and then blocks until
`<barrier>/go` exists (or until the parent SIGKILLs this process - B28b). After the run
the process writes `<job>.out` (the run outcome) and, with `hold_s` > 0, sleeps so the
parent can SIGKILL it while it is still alive (B28a). Nothing here is production code.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any


def main(argv: list[str]) -> int:
    job_path = Path(argv[1])
    job = json.loads(job_path.read_text())
    tests = Path(job["tests_dir"])
    for sub in ("m05", "m02", "m01", "synthetic", "platform"):
        if (tests / sub).is_dir():
            sys.path.insert(0, str(tests / sub))
    import d3b3_support as b3  # noqa: PLC0415
    import d3b_support as b  # noqa: PLC0415
    import el2_support as e2  # noqa: PLC0415
    import m02_support  # noqa: PLC0415

    ids = m02_support.Identities(admin=job["admin"], logins=dict(job["logins"]))
    install = b.D3BInstall(ids, (job["tenant"][0], job["tenant"][1]))
    install._attempted = True  # noqa: SLF001 - the tenant is already provisioned
    if job.get("composition") == "d3c":           # D3c-1: a tenant at target 205
        import d3c_support as c  # noqa: PLC0415

        install.runtime_target = c.D3C_TARGET  # type: ignore[attr-defined]
        install.runtime_registry = c.d3c_registry  # type: ignore[attr-defined]
        install.runtime_catalog = c.d3c_catalog  # type: ignore[attr-defined]
    elif job.get("composition") == "d3c3":        # D3c-3 GREEN v1r1 F5: a tenant at t218
        import d3c3_support as z  # noqa: PLC0415

        install.runtime_target = z.D3C3_TARGET  # type: ignore[attr-defined]
        install.runtime_registry = z.d3c3_registry  # type: ignore[attr-defined]
        install.runtime_catalog = z.d3c3_catalog  # type: ignore[attr-defined]
    elif job.get("composition") == "hx1":         # HX1 CP0 (disclosed): a tenant at t219
        import d3c3_support as z  # noqa: PLC0415
        import hx1_support as h  # noqa: PLC0415

        install.runtime_target = h.HX1_TARGET  # type: ignore[attr-defined]
        install.runtime_registry = h.hx1_registry  # type: ignore[attr-defined]
        install.runtime_catalog = z.d3c3_catalog  # type: ignore[attr-defined]
    payer =b3.FileSimPayer(job["payer"], create=False, transport_ref=job["transport_ref"],
                            guarantees=tuple(job["guarantees"]))
    barrier = Path(job["barrier"]) if job.get("barrier") else None
    barrier_kind = str(job.get("barrier_kind") or "dispatched")

    async def before_submit(attempt_id: str) -> None:
        if barrier is None or barrier_kind != "dispatched":
            return
        (barrier / "dispatched").write_text(attempt_id)
        while not (barrier / "go").exists():
            await asyncio.sleep(0.05)

    if barrier is not None and barrier_kind == "after_accept":
        # D3c-1 C04: block right after the payer accepted (receipt written, reply lost or
        # not yet settled) - the barrier FILE tells the parent, which SIGKILLs this process
        original_submit = payer.submit

        async def submit(attempt_id: str, request: Any) -> Any:
            try:
                return await original_submit(attempt_id, request)
            finally:
                barrier.write_text(str(attempt_id))
                while True:
                    await asyncio.sleep(0.05)

        payer.submit = submit  # type: ignore[method-assign]

    async def run() -> str:
        # `b.run_once` typed for the in-process SimPayer; same body with the file payer.
        mod = b.recovery_module()
        async with b.worker_runtime(install) as (service, context):
            worker = mod.RecoveringVerificationWorker(service, payer, worker_id=job["worker"],
                                                      clock=payer.clock.worker_now,
                                                      before_submit=before_submit)
            try:
                return str(await worker.run_question(context, job["ref"], job["key"]))
            except e2.Crash:
                return "crashed"

    outcome = asyncio.run(run())
    job_path.with_suffix(".out").write_text(str(outcome))
    hold = float(job.get("hold_s") or 0)
    if hold > 0:
        time.sleep(hold)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
