"""vbc G-WIRE/G-OPS CP-O: the control host and the operator stop, on PostgreSQL 17. SYNTHETIC
ONLY. RED BY DESIGN (tests first; the production names are the CP-O skeleton
`haloflow.m05.vbc_control` and the `vbc_ops` socket subcommands).

Governing: plan claude_vbc-gwire-gops-plan-v1r3-2026-12-24.md sections 1.3 (rows 2, 6, 7, 8),
1.4, 1.5, 6 and 7 (CP-O table); design claude_vbc-gwire-cpo-red-design-v1-2026-12-27.md as
revised by Codex 35ab5015 (CPO-D1..D5; the finding-response map is in the red packet).

Location (Codex ALIGN 35ab5015 item 1): tests/synthetic, as CP-R. Children are launched by
`vbc_cpo_support.cpo_serve` through `vbc_cpo_child.py` (CPO-D1): the CP-R child runs unchanged
inside it; CP-O observations are MONOTONIC (`mtrace`).

Rows -> plan item (this file):
- cpo_p0_harness_child_selected_and_seams_live ..... CPO-D1 preflight (no CP-O behaviour)
- cpo_p1_statement_log_positive_control ............ CPO-D3 preflight (observation method)
(further rows are added by the CP-O red packet; see its row table)
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import b2_support as s  # noqa: E402
import pytest  # noqa: E402
import test_vbc_wire_postgres as w  # noqa: E402
import vbc_cpo_support as c  # noqa: E402

pytestmark = pytest.mark.postgres

# the CP-R fixtures, reused unchanged (per-row disposable cluster with bounded child teardown;
# seam reset; haloflow loggers enabled)
pg = w.pg
_seams_reset = w._seams_reset
_haloflow_loggers_enabled = w._haloflow_loggers_enabled


def test_cpo_p0_harness_child_selected_and_seams_live(pg: s.PgCluster, tmp_path: Path) -> None:
    """CPO-D1 retest: the CP-O child (not the CP-R script) runs the real vbc_serve from THIS
    worktree; CP-O hook observations carry monotonic stamps and the live counter; the
    synchronous fault block holds the loop at its hook and releases it; the thread-injected
    loop block holds a RUNNING server and releases it; the CLI interpreter imports this
    worktree. No CP-O behaviour is exercised (passes at red)."""
    inst = w.vbc_install(pg, tmp_path)
    env = w.vbc_env(inst, tmp_path)
    t_launch = time.monotonic()
    sv = c.cpo_serve(env, tmp_path, "p0", cpo={"fault_block": "b3.start.pool",
                                               "loop_block": True})
    origins = c.assert_child_origin(sv)
    assert origins["haloflow"].endswith(os.path.join("haloflow", "__init__.py")), origins
    # the synchronous fault block holds start at b3.start.pool (CP-R's callback still runs)
    enter = c.wait_event(sv, "faultblock.enter", 120)
    assert enter.mono > t_launch
    time.sleep(1.0)
    assert c.first(sv, "faultblock.exit") is None
    # the CP-O block runs before CP-R's callback: CP-R's wall-clock trace has the previous
    # point, not yet this one, and gains it once released (CP-R's callback is kept and called)
    assert "b3.start.a1" in sv.trace() and "b3.start.pool" not in sv.trace(), sv.trace()
    assert not w.port_open(sv.port)
    (sv.bar / "unblock").touch()
    c.wait_event(sv, "faultblock.exit", 30)
    sv.running()
    assert "b3.start.pool" in sv.trace(), sv.trace()
    hooks = [e for e in c.mtrace(sv) if e.name.startswith("hook b3.start.")]
    assert [e.name for e in hooks][:2] == ["hook b3.start.a0", "hook b3.start.lease"], hooks
    assert all(hooks[i].mono <= hooks[i + 1].mono for i in range(len(hooks) - 1))
    assert c.first(sv, "child.main") is not None
    # the loop block holds a RUNNING server: the port accepts (kernel backlog) but nothing is
    # served; released, it serves again
    (sv.bar / "unblock").unlink()
    (sv.bar / "block").touch()
    c.wait_event(sv, "loopblock.enter", 30)
    box: dict[str, object] = {}
    th = w.bg_post(box, "r", sv.port, w.message("status-update", "call-p0", status="queued"))
    time.sleep(1.5)
    assert "r" not in box, box
    (sv.bar / "unblock").touch()
    c.wait_event(sv, "loopblock.exit", 30)
    th.join(30)
    assert "r" in box, box
    # the CLI interpreter is bound to this worktree
    c.cli_origin(env)
    w.signal_stop(sv)
    hook_stop = [e for e in c.mtrace(sv) if e.name == "hook b3.stop.http"]
    assert hook_stop and hook_stop[0].info.get("counter") == 0, hook_stop


def test_cpo_p1_statement_log_positive_control(pg: s.PgCluster) -> None:
    """CPO-D3 preflight: row-local log_statement=all with the application-name prefix is live on
    this disposable cluster (a marker statement under a known application_name is found), and an
    unmatched application filter finds nothing."""
    log = c.StatementLog(pg)
    assert log.statements("cpo-log-probe", log.marker), log.lines()[-20:]
    assert log.statements("cpo-log-other", log.marker) == []
