"""VB1 CP7a supplemental row D1-IMM (design claude_vb1-cp7a-design-v1r2, 5.3 'D1', probe
D1-delayed-first-read in 5.4). SYNTHETIC ONLY.

Retained-behaviour control, expected to PASS at the basis 016b1d4 (whose stale-L path calls
`_await_in_flight(command, first_now=True)`): with `IN_FLIGHT_POLL_SECONDS` patched to 5.0 and
`IN_FLIGHT_WAIT_SECONDS` to 10.0, after the stale L the very next gateway call is the B1 replay
read and it starts less than 1.0 s (time.monotonic) after the stale L returned. A first read
delayed by one poll sleep would start about 5 s later (still inside the 10 s deadline, so the
reply alone would not discriminate it).

Rig: the CP6 D1 rig of `test_vb1_cp6_supplemental_postgres` reused as a module (setup, tap,
replay-read checks, cleanup that cancels before settling). TEST-SIDE timing wrapper `_Timed`
(labelled; not production) sits between the CP6 tap and the real `DbGateways` and records the
monotonic start/end of every gateway call after the hold point; it forwards every call
unchanged.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Final

import pytest
import test_vb1_cp6_supplemental_postgres as cp6
import test_vb1_postgres as base
import vb1_support as v

pytestmark = pytest.mark.postgres

install, sim, clock = base.install, base.sim, base.clock

POLL_SECONDS: Final = 5.0
WAIT_SECONDS: Final = 10.0
IMMEDIATE_BOUND: Final = 1.0


@dataclass
class _Timed:
    """TEST-SIDE GatewayPort wrapper: records (gateway, monotonic start, monotonic end) of every
    call and forwards it unchanged (result or exception)."""

    inner: Any
    calls: list[tuple[str, float, float]] = field(default_factory=list)

    async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]:
        start = time.monotonic()
        try:
            out: dict[str, Any] = await self.inner.call(gateway, command)
            return out
        finally:
            self.calls.append((gateway, start, time.monotonic()))


def test_vb1_cp7_d1_imm_first_replay_read_is_immediate(install: v.VB1Install, sim: Any,
                                                       clock: v.FakeClock,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    """D1-IMM (retained behaviour): stale L on a TERMINAL op (r9 owns the lease and ran the
    real F-unres) with the poll at 5 s and the deadline at 10 s -> the next gateway call is the
    B1 replay read (the original command, refreshed now), started < 1.0 s after the stale L
    returned; it answers REPLAY and the reply is the stored bytes; no book call."""
    from haloflow.m05 import vb_booking

    monkeypatch.setattr(vb_booking, "IN_FLIGHT_POLL_SECONDS", POLL_SECONDS)
    monkeypatch.setattr(vb_booking, "IN_FLIGHT_WAIT_SECONDS", WAIT_SECONDS)

    async def go() -> tuple[Any, Any, _Timed]:
        d = await cp6._d1_setup(install, sim, clock, terminal=True)  # noqa: SLF001
        timed = _Timed(d.tap.inner)
        d.tap.inner = timed
        try:
            d.p.release("before_lease_check")
            reply = await cp6._finish(d.task)  # noqa: SLF001
        finally:
            await cp6._d1_cleanup(d)  # noqa: SLF001
        return d, reply, timed

    d, reply, timed = cp6.run(go())
    after = d.tap.since(d.n)
    names = [c.gateway for c in after]
    assert len(names) >= 2 and names[:2] == [cp6.GW_L, cp6.GW_B1], \
        f"D1-IMM: expected the stale L then the B1 replay read, got {names}"
    assert cp6._is_stale(after[0].result), f"D1-IMM: L not stale: {after[0].result!r}"  # noqa: SLF001
    replays = cp6._d1_replays(d, clock)  # noqa: SLF001
    assert [t[0] for t in timed.calls] == names, (timed.calls, names)
    _l, _l_start, l_end = timed.calls[0]
    _b1, b1_start, _b1_end = timed.calls[1]
    gap = b1_start - l_end
    assert gap < IMMEDIATE_BOUND, \
        f"D1-IMM: the first replay read started {gap:.3f}s after the stale L (< 1.0 s expected)"
    assert [c.result.get("outcome") for c in replays] == ["REPLAY"], replays
    assert (reply.status, reply.body) == (200, d.stored), reply
    assert sim.calls["book"] == 0
