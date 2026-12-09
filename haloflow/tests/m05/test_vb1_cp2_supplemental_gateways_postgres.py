"""SUPPLEMENTAL CP2 evidence (NOT a frozen VB1 test): direct gateway rows for three Codex CP2
design pins that no CP2-scope frozen row exercises (found by the CP2 mutation probes):

- LOOKUP is read-only: it takes the session lock but writes nothing, not even
  `last_activity_at` (pin 1); [superseded in part by the CP5 amendment L1: LOOKUP no longer
  takes the session lock; the no-write assertion below is unchanged];
- H2 rechecks under its own lock: on a BOOKING session (active operation) with a pending
  reason, handoff_process and a targeted sweep_handoff insert no item and change nothing; the
  finalizer owns that work (pin 3);
- H2 vs SW handoff on one session as REAL concurrent transactions: both block on the session row
  (RowLockBarrier, pg_blocking_pids), then exactly one commits the item, the other re-reads the
  row after the wait and reports nothing processed; one item, PENDING_STAFF.

The owner-built world (vb1_world) supplies valid ids, workers and leases. SYNTHETIC ONLY.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from typing import Any

import m02_support
import pytest
import vb1_support as v
import vb1_world as w

pytestmark = pytest.mark.postgres


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[v.VB1Install]:
    yield from v.t238_install(request, m02_ids, m05_reset)


@pytest.fixture
def world(install: v.VB1Install) -> w.World:
    return w.build_world(install)


def test_vb1_cp2_lookup_takes_no_write(install: v.VB1Install, world: w.World) -> None:
    cmd = {**w.command(world, "m05_vb_verify_record", v.CLINIC_A), "result": {"kind": "LOOKUP"},
           "now": w.iso(w.NOW.replace(hour=14))}  # a later clock: a write would show
    before = {c: w.snapshot(install, c) for c in (v.CLINIC_A, v.CLINIC_B)}
    value = w.assert_success(v.gw(install, "verify_record", cmd))
    assert (value["status"], value["recorded"], value["verified"]) == ("OPEN", False, False)
    assert {c: w.snapshot(install, c) for c in (v.CLINIC_A, v.CLINIC_B)} == before


@pytest.mark.parametrize("gateway", ["m05_vb_handoff_process", "m05_vb_sweep_handoff"])
def test_vb1_cp2_h2_never_runs_while_an_operation_is_active(install: v.VB1Install,
                                                            world: w.World,
                                                            gateway: str) -> None:
    sid = world.clinics[v.CLINIC_A].sessions["book"]  # BOOKING, op INTENT leased to w1
    out = v.as_role(install, v.OWNER, "UPDATE {schema}.m05_vb_call_sessions SET handoff_reasons"
                    " = ARRAY['staff_request'] WHERE session_id = %s AND status = 'BOOKING'"
                    " RETURNING 1", (sid,))
    assert out == {"outcome": "success", "rows": [(1,)]}, out
    before = w.snapshot(install, v.CLINIC_A)
    cmd = {**w.command(world, gateway, v.CLINIC_A), "session_id": sid}
    value = w.assert_success(v.gw(install, gateway.removeprefix("m05_vb_"), cmd))
    assert (value["processed"], value["items"], value["status"]) == (False, 0, "BOOKING")
    assert w.snapshot(install, v.CLINIC_A) == before
    v.assert_items(install, sid, set())


def test_vb1_cp2_h2_and_sweeper_race_one_item(install: v.VB1Install, world: w.World) -> None:
    sid = world.clinics[v.CLINIC_A].sessions["pend"]  # VERIFIED with a pending staff_request
    h2 = w.command(world, "m05_vb_handoff_process", v.CLINIC_A)
    sw = {**w.command(world, "m05_vb_sweep_handoff", v.CLINIC_A), "session_id": sid}

    async def go() -> list[Any]:
        barrier = v.RowLockBarrier(install, sid)
        try:
            tasks = [asyncio.create_task(asyncio.to_thread(v.gw, install, "handoff_process", h2)),
                     asyncio.create_task(asyncio.to_thread(v.gw, install, "sweep_handoff", sw))]
            await barrier.wait_for(2)  # both contenders blocked inside their transactions
            barrier.release()
            return await v.settle(*tasks)
        finally:
            barrier.close()

    results = asyncio.run(go())
    values = [w.assert_success(r) for r in results]
    assert sorted(val["processed"] for val in values) == [False, True], values
    assert sorted(val["items"] for val in values) == [0, 1], values
    v.assert_items(install, sid, {("staff_request", "")})
    v.assert_session(install, sid, status="PENDING_STAFF")
