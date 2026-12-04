"""D06 (NFR-05) claimant process: ONE t211 claim in a FRESH PROCESS, held until SIGKILL.

Usage: python d3c2_restart_runner.py <job.json>

The job names the retained tenant (admin conninfo + role logins + tenant ids), the claim
owner, the claim limit / lease and a barrier directory. The process opens its own database
sessions (nothing is shared with the parent), calls `m05_av_extract_claim` once as `owner`,
writes `<barrier>/claimed` (JSON: the claimed document ids and claim ids) and then blocks
until the parent SIGKILLs it - it never settles. Nothing here is production code; the
D3c-2 tree needs no knowledge of it (Codex red review 2026-12-04: the runner arrives with
the red, independent sessions, the killed process acquires its own claims).
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path


def main(argv: list[str]) -> int:
    job_path = Path(argv[1])
    job = json.loads(job_path.read_text())
    tests = Path(job["tests_dir"])
    for sub in ("m05", "m02", "m01", "synthetic", "platform"):
        if (tests / sub).is_dir():
            sys.path.insert(0, str(tests / sub))
    import d3c2_support as x  # noqa: PLC0415
    import m02_support  # noqa: PLC0415

    ids = m02_support.Identities(admin=job["admin"], logins=dict(job["logins"]))
    install = x.D3C2Install(ids, (job["tenant"][0], job["tenant"][1]))
    install._attempted = True  # noqa: SLF001 - the tenant is already provisioned
    barrier = Path(job["barrier"])
    got = x.claim(install, limit=int(job["limit"]), lease_seconds=int(job["lease_seconds"]),
                  owner=str(job["owner"]))
    claimed = [{"document_id": str(r["document_id"]), "claim_id": str(r["claim_id"])}
               for r in got.get("documents", [])]
    (barrier / "claimed.tmp").write_text(json.dumps({"pid": job_path.name, "owner": job["owner"],
                                                     "claimed": claimed}))
    (barrier / "claimed.tmp").rename(barrier / "claimed")     # atomic for the parent's wait
    while True:                                                # held until SIGKILL (D06)
        time.sleep(0.05)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
