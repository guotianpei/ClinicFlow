"""CP-O CLI wrapper (Codex CPO-R2): `python -B -P vbc_cpo_cli.py <timing file> <vbc_ops args>`.

Imports `haloflow.m05.vbc_ops` FIRST (import time is outside the measurement), then records an
independent `time.monotonic()` immediately before and immediately after `vbc_ops.main(args)` in
`<timing file>` (`{"t0", "t1", "origin"}`, written after main returns or raises), and exits with
main's code. The CLI's own `elapsed_s` is compared with `t1 - t0` by the tests; neither value
comes from the other. No haloflow code is changed or wrapped.
"""

from __future__ import annotations

import json
import sys
import time


def run() -> int:
    timing, *args = sys.argv[1:]
    from haloflow.m05 import vbc_ops

    t0 = time.monotonic()
    rc: object = 1
    try:
        rc = vbc_ops.main(args)
    except SystemExit as stop:
        rc = stop.code
    finally:
        t1 = time.monotonic()
        with open(timing, "w") as f:
            json.dump({"t0": t0, "t1": t1, "origin": vbc_ops.__file__}, f)
    return rc if isinstance(rc, int) else 1


if __name__ == "__main__":
    raise SystemExit(run())
