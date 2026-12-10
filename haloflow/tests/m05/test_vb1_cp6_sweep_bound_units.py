"""SUPPLEMENTAL CP6 freeze r1 evidence (NOT a frozen VB1 test). SYNTHETIC ONLY. No database.

Written BEFORE the CP6 product change, in answer to Codex freeze r0 REVISE F1 (relay
20261210T182708Z-codex-to-claude-1156fb94, codex_vb1-cp6-tests-freeze-r0-review.md): the
per-pass sweep limit had no executable coverage. Governing: design v1r1 4.3 ('both sweepers use
the existing `_SWEEP_MAX = 1000` per pass') and v1r2 4 ('`_SWEEP_MAX = 1000` is the finite-pass
guarantee. A lease can expire during a long pass, so the same observation may be claimed again
in that pass. Each claim is one attempt ... bounded by `_SWEEP_MAX`. There is no seen-id
policy'); base 3.4 (sweep_late: LP-claim with a null target, NOT_RUN evidence for a non-BOOKED
kind, LP-finish with attempt = 1 exactly once per claim; P0003 at finish skips the observation
and the pass continues; sweep_abandon loops SW abandon with a null target until
`abandoned: false`), v1r1 4.3 (sweep_late returns the number of observations whose PROCESSED
committed; the gauge is the `aged_pending` of the last LP-claim of the last pass).

Method (Codex F1: 'a test-side fake port is appropriate for this orchestration property; it
must exercise the real method'): the REAL `Sweepers.sweep_late` / `Sweepers.sweep_abandon` run
against `_FinitePort`, a test-side GatewayPort that holds a FINITE pool of LIMIT + EXTRA work
items (EXTRA = 3) and answers exactly like the aligned gateway contracts (result shapes pinned in
test_vb1_cp6_supplemental_postgres.py: LP-claim `{"claimed": bool, "aged_pending": int}` plus
obs_id / kind / appointment_ref / op_id when claimed; SW abandon `{"abandoned": true,
"session_id": ...}` or `{"abandoned": false}`; LP-finish 'a jsonb object, no key pinned' - the
fake returns a superset `{"processed": true, "status": "PROCESSED", ...}`, and a NON-RAISING
LP-finish is a committed PROCESSED, as every LP-finish failure raises). Every command is
checked against vb_commands.COMMAND_KEYS. Any other gateway or any adapter use is recorded and
asserted absent. Because the pool is finite, a missing-bound mutant terminates on its own and
fails a call-count / remaining-work assertion, never a watchdog.

The limit is the real default: LIMIT = 1000 is pinned literally AND against
`vb_booking._SWEEP_MAX` (no reduced-bound seam is used; 1000 fake calls take milliseconds).

Rows:
  SB-LATE       sweep_late, LIMIT + 3 distinct claimable observations: exactly LIMIT LP-claim
                calls, LIMIT LP-finish calls (attempt 1, the claimed obs_id, NOT_RUN), returns
                LIMIT, 3 remain; the next pass takes the 3 (4 claims: 3 + the empty one) and
                returns 3; gauge = aged_pending of the last claim of each pass.
  SB-LATE-SKIP  sweep_late, every LP-finish answers P0003 VB_STALE_LEASE (skipped, pass
                continues): exactly LIMIT claims, returns 0. The bound counts CLAIMS, not commits.
  SB-LATE-SAME  sweep_late, the fake re-offers the SAME observation on every claim (its lease
                expired during the long pass, v1r2 4) and every finish is P0003: exactly LIMIT
                claims, returns 0. Discriminates both a missing bound and a seen-id early stop
                (v1r2 4: 'no seen-id policy').
  SB-ABANDON    sweep_abandon, LIMIT + 3 distinct idle sessions: exactly LIMIT SW abandon calls,
                returns LIMIT, 3 remain; the next pass abandons the 3 (4 calls) and returns 3.
  SB-CONTROL    LIVE CONTROL (test-owned, passes at RED by design): a test-owned bounded
                reference loop satisfies every SB-LATE / SB-ABANDON assertion against the same
                fake, and the missing-bound MUTANT of that loop (`while True`) terminates on the
                finite pool and is rejected by the deciding assertion (claims LIMIT + 4 != LIMIT,
                returns LIMIT + 3 != LIMIT, remaining 0 != 3); a seen-id mutant is rejected by
                SB-LATE-SAME (2 claims != LIMIT).

Mutation plan entry (concrete product anchor due with implementation, as agreed): M-SWEEP-BOUND
- replace the `for _ in range(_SWEEP_MAX)` pass loop of sweep_late (M-SWEEP-BOUND-L) and of
sweep_abandon (M-SWEEP-BOUND-A) with an unbounded loop. Deciding rows: SB-LATE (claims == LIMIT;
remaining == 3), SB-LATE-SKIP / SB-LATE-SAME (claims == LIMIT), SB-ABANDON (calls == LIMIT;
remaining == 3). M-SWEEP-SEEN (a seen-id early stop in sweep_late): deciding row SB-LATE-SAME.

RED at e0c1062 / 0cc43a8: sweep_late / sweep_abandon raise NotImplementedError('VB1 skeleton')
(SKELETON-BLOCKED); SB-CONTROL passes.
"""

from __future__ import annotations

import inspect
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, Final

import pytest

from haloflow.m05 import vb_booking
from haloflow.m05.vb_commands import COMMAND_KEYS

LIMIT: Final = 1000
EXTRA: Final = 3
CLINIC: Final = "clinic-a"
WORKER: Final = "sw-bound-1"
NOW: Final = datetime(2027, 3, 15, 12, 0, tzinfo=UTC)
GW_LC: Final = "m05_vb_late_claim"
GW_LF: Final = "m05_vb_late_finish"
GW_SA: Final = "m05_vb_sweep_abandon"
GAUGE: Final = "vb_late_pending_aged"


class _GwError(Exception):
    """A gateway refusal as the real port raises it (sqlstate + message attributes)."""

    def __init__(self, sqlstate: str, message: str) -> None:
        super().__init__(f"{sqlstate}: {message}")
        self.sqlstate = sqlstate
        self.message = message


class _FinitePort:
    """Test-side GatewayPort with a finite pool of LIMIT + EXTRA work items.

    late:    LP-claim hands out the next pool observation (kind CONFLICT, so the aligned evidence
             is NOT_RUN: no lease check, no adapter read) and removes it from the pool; with
             `same=True` it hands out the SAME observation on each of LIMIT + EXTRA claims.
             LP-finish answers PROCESSED, or P0003 VB_STALE_LEASE when `stale_finish`.
    abandon: SW abandon hands out the next pool session and removes it.
    The `aged_pending` of claim n (1-based, counted over the port's lifetime) is 50000 + n."""

    def __init__(self, *, stale_finish: bool = False, same: bool = False) -> None:
        self.pool: list[str] = [f"obs-{i:05d}" for i in range(LIMIT + EXTRA)]
        self.sessions: list[str] = [f"sess-{i:05d}" for i in range(LIMIT + EXTRA)]
        self.stale_finish, self.same = stale_finish, same
        self.same_left = LIMIT + EXTRA
        self.counts: Counter[str] = Counter()
        self.claimed: list[str] = []
        self.finished: list[tuple[str, int, str]] = []  # (obs_id, attempt, evidence)
        self.abandoned: list[str] = []
        self.last_aged: int | None = None
        self.violations: list[str] = []

    async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]:
        self.counts[gateway] += 1
        want = COMMAND_KEYS.get(gateway)
        if want is None or set(command) != set(want):
            self.violations.append(f"{gateway} keys {sorted(command)}")
        if command.get("clinic_id") != CLINIC or command.get("worker_id") != WORKER:
            self.violations.append(f"{gateway} scope {command.get('clinic_id')!r}"
                                   f" {command.get('worker_id')!r}")
        if gateway == GW_LC:
            return self._claim(command)
        if gateway == GW_LF:
            return self._finish(command)
        if gateway == GW_SA:
            return self._abandon(command)
        self.violations.append(f"unexpected gateway {gateway}")
        raise _GwError("P0001", f"unexpected gateway {gateway}")

    def _claim(self, command: dict[str, Any]) -> dict[str, Any]:
        if command.get("obs_id") is not None:
            self.violations.append(f"LP-claim with a target {command.get('obs_id')!r}")
        aged = 50000 + self.counts[GW_LC]
        self.last_aged = aged
        if self.same:
            if self.same_left == 0:
                return {"claimed": False, "aged_pending": aged}
            self.same_left -= 1
            obs = "obs-same"
        else:
            if not self.pool:
                return {"claimed": False, "aged_pending": aged}
            obs = self.pool.pop(0)
        self.claimed.append(obs)
        return {"claimed": True, "aged_pending": aged, "obs_id": obs, "kind": "CONFLICT",
                "appointment_ref": None, "op_id": f"op-{obs}", "op_state": "UNRESOLVED",
                "op_appointment_ref": None, "canonical": None, "binding": None,
                "patient_ref": "P-SYN-1"}

    def _finish(self, command: dict[str, Any]) -> dict[str, Any]:
        obs = command.get("obs_id")
        if not self.claimed or obs != self.claimed[-1]:
            self.violations.append(f"LP-finish {obs!r} is not the last claim")
        self.finished.append((str(obs), command.get("attempt"), command.get("evidence")))
        if self.stale_finish:
            raise _GwError("P0003", "VB_STALE_LEASE")
        return {"processed": True, "status": "PROCESSED", "obs_id": obs,
                "disposition": "LO_SYNTHETIC", "evidence": command.get("evidence")}

    def _abandon(self, command: dict[str, Any]) -> dict[str, Any]:
        if command.get("session_id") is not None:
            self.violations.append(f"SW abandon with a target {command.get('session_id')!r}")
        if not self.sessions:
            return {"abandoned": False}
        sid = self.sessions.pop(0)
        self.abandoned.append(sid)
        return {"abandoned": True, "session_id": sid}


class _NoAdapter:
    """No adapter call is expected on these paths (CONFLICT -> NOT_RUN; abandon reads none)."""

    def __init__(self) -> None:
        self.used: list[str] = []

    def __getattr__(self, name: str) -> Any:
        self.used.append(name)
        raise AssertionError(f"adapter.{name} used on a sweep-bound row")


def _sweepers(port: _FinitePort, adapter: _NoAdapter) -> Any:
    return vb_booking.Sweepers(port, adapter,  # type: ignore[arg-type]
                               worker_id=WORKER, clinic_id=CLINIC, clock=lambda: NOW)


def _clean(port: _FinitePort, adapter: _NoAdapter) -> None:
    assert port.violations == [], port.violations[:5]
    assert adapter.used == [], adapter.used[:5]


def test_vb1_cp6_sweep_max_is_pinned() -> None:
    """SB-PIN (v1r1 4.3, v1r2 4): the finite-pass limit is the existing `_SWEEP_MAX = 1000`."""
    assert vb_booking._SWEEP_MAX == LIMIT


# --- the deciding assertions, shared by the product rows and the live control ------------------


async def _check_late(sweep: Callable[[], Awaitable[int]], port: _FinitePort,
                      gauge: Callable[[], Awaitable[dict[str, int]]] | None) -> None:
    # pass 1: exactly LIMIT claims, every claim finished once with attempt 1 and NOT_RUN
    got = await sweep()
    assert port.counts[GW_LC] == LIMIT, f"pass 1 made {port.counts[GW_LC]} claims, want {LIMIT}"
    assert port.counts[GW_LF] == LIMIT, f"pass 1 made {port.counts[GW_LF]} finishes"
    assert got == LIMIT, f"pass 1 returned {got}, want {LIMIT}"
    assert port.finished == [(o, 1, "NOT_RUN") for o in port.claimed]
    assert len(port.pool) == EXTRA, f"{len(port.pool)} observations remain, want {EXTRA}"
    if gauge is not None:
        assert (await gauge())[GAUGE] == 50000 + LIMIT  # the last claim of pass 1
    # pass 2: the remaining EXTRA, then the empty claim ends the pass
    got2 = await sweep()
    assert port.counts[GW_LC] == LIMIT + EXTRA + 1, port.counts
    assert got2 == EXTRA, f"pass 2 returned {got2}, want {EXTRA}"
    assert port.pool == []
    assert len(port.claimed) == len(set(port.claimed)) == LIMIT + EXTRA
    if gauge is not None:
        assert (await gauge())[GAUGE] == 50000 + LIMIT + EXTRA + 1  # the empty claim


async def _check_late_claims_only(sweep: Callable[[], Awaitable[int]],
                                  port: _FinitePort) -> None:
    got = await sweep()
    assert port.counts[GW_LC] == LIMIT, f"the pass made {port.counts[GW_LC]} claims, want {LIMIT}"
    assert port.counts[GW_LF] == LIMIT, f"the pass made {port.counts[GW_LF]} finishes"
    assert got == 0, f"no PROCESSED committed, but the pass returned {got}"
    assert all(a == 1 for _o, a, _e in port.finished)


async def _check_abandon(sweep: Callable[[], Awaitable[int]], port: _FinitePort) -> None:
    got = await sweep()
    assert port.counts[GW_SA] == LIMIT, f"pass 1 made {port.counts[GW_SA]} calls, want {LIMIT}"
    assert got == LIMIT, f"pass 1 returned {got}, want {LIMIT}"
    assert len(port.sessions) == EXTRA, f"{len(port.sessions)} sessions remain, want {EXTRA}"
    got2 = await sweep()
    assert port.counts[GW_SA] == LIMIT + EXTRA + 1, port.counts
    assert got2 == EXTRA, f"pass 2 returned {got2}, want {EXTRA}"
    assert port.sessions == []
    assert len(port.abandoned) == len(set(port.abandoned)) == LIMIT + EXTRA


# --- product rows (SKELETON-BLOCKED at RED) ------------------------------------------------------


async def test_vb1_cp6_sweep_late_pass_is_bounded() -> None:
    """SB-LATE (v1r1 4.3, v1r2 4, base 3.4): LIMIT + 3 claimable observations; one pass makes
    exactly LIMIT LP-claims and LIMIT LP-finishes (attempt 1, NOT_RUN, the claimed obs_id),
    returns LIMIT and leaves 3; the next pass returns 3 after 4 claims. Missing-bound mutant:
    1004 claims, returns 1003, 0 remain."""
    port, adapter = _FinitePort(), _NoAdapter()
    sw = _sweepers(port, adapter)
    await _check_late(sw.sweep_late, port, sw.health_metrics)
    assert set(port.counts) == {GW_LC, GW_LF}, port.counts
    _clean(port, adapter)


async def test_vb1_cp6_sweep_late_bound_counts_claims_not_commits() -> None:
    """SB-LATE-SKIP (v1r1 4.3 'P0003 at finish -> skip; the pass continues'; v1r2 4 'each claim
    is one attempt ... bounded by _SWEEP_MAX'): every LP-finish is P0003, so nothing commits;
    the pass still stops after exactly LIMIT claims and returns 0. Discriminates a bound on
    committed observations only (it would drain all LIMIT + 3)."""
    port, adapter = _FinitePort(stale_finish=True), _NoAdapter()
    await _check_late_claims_only(_sweepers(port, adapter).sweep_late, port)
    assert len(port.pool) == EXTRA
    _clean(port, adapter)


async def test_vb1_cp6_sweep_late_reclaimed_observation_is_bounded() -> None:
    """SB-LATE-SAME (v1r2 4: a lease can expire during a long pass, so the same observation may
    be claimed again; no seen-id policy): the port re-offers ONE observation on each of LIMIT + 3
    claims and every finish is P0003; exactly LIMIT claims, returns 0. Discriminates a missing
    bound (LIMIT + 4 claims) and a seen-id early stop (2 claims)."""
    port, adapter = _FinitePort(stale_finish=True, same=True), _NoAdapter()
    await _check_late_claims_only(_sweepers(port, adapter).sweep_late, port)
    assert port.same_left == EXTRA
    _clean(port, adapter)


async def test_vb1_cp6_sweep_abandon_pass_is_bounded() -> None:
    """SB-ABANDON (v1r1 4.3, base 3.4): LIMIT + 3 idle sessions; one pass makes exactly LIMIT SW
    abandon calls (null target), returns LIMIT and leaves 3; the next pass returns 3 after 4
    calls. Missing-bound mutant: 1004 calls, returns 1003, 0 remain."""
    port, adapter = _FinitePort(), _NoAdapter()
    await _check_abandon(_sweepers(port, adapter).sweep_abandon, port)
    assert set(port.counts) == {GW_SA}, port.counts
    _clean(port, adapter)


# --- live control: the assertions decide between a bounded loop and its mutants ---------------


def _late_model(port: _FinitePort, *, bounded: bool, seen_stop: bool = False
                ) -> Callable[[], Awaitable[int]]:
    """Test-owned reference loop of base 3.4 (NOT product code) and its mutants."""
    async def sweep() -> int:
        done, seen, n = 0, set(), 0
        while not bounded or n < LIMIT:
            n += 1
            out = await port.call(GW_LC, {"clinic_id": CLINIC, "now": NOW.isoformat(),
                                          "obs_id": None, "worker_id": WORKER})
            if not out.get("claimed"):
                break
            if seen_stop and out["obs_id"] in seen:
                break
            seen.add(out["obs_id"])
            try:
                await port.call(GW_LF, {"clinic_id": CLINIC, "now": NOW.isoformat(),
                                        "obs_id": out["obs_id"], "worker_id": WORKER,
                                        "attempt": 1, "evidence": "NOT_RUN"})
            except _GwError as error:
                if error.sqlstate == "P0003":
                    continue
                break
            done += 1
        return done
    return sweep


def _abandon_model(port: _FinitePort, *, bounded: bool) -> Callable[[], Awaitable[int]]:
    async def sweep() -> int:
        done, n = 0, 0
        while not bounded or n < LIMIT:
            n += 1
            out = await port.call(GW_SA, {"clinic_id": CLINIC, "now": NOW.isoformat(),
                                          "session_id": None, "worker_id": WORKER, "attempt": 1})
            if not out.get("abandoned"):
                break
            done += 1
        return done
    return sweep


async def test_vb1_cp6_sweep_bound_control() -> None:
    """SB-CONTROL (LIVE CONTROL, test-owned, passes at RED by design): the bounded reference
    loops pass every deciding assertion against the finite port; the missing-bound mutants
    terminate on the finite pool (no watchdog) and fail the call-count assertion; the seen-id
    mutant fails SB-LATE-SAME with 2 claims."""
    port = _FinitePort()
    await _check_late(_late_model(port, bounded=True), port, None)
    _clean(port, _NoAdapter())
    port = _FinitePort(stale_finish=True)
    await _check_late_claims_only(_late_model(port, bounded=True), port)
    port = _FinitePort(stale_finish=True, same=True)
    await _check_late_claims_only(_late_model(port, bounded=True), port)
    port = _FinitePort()
    await _check_abandon(_abandon_model(port, bounded=True), port)

    port = _FinitePort()
    with pytest.raises(AssertionError, match=f"made {LIMIT + EXTRA + 1} claims"):
        await _check_late(_late_model(port, bounded=False), port, None)
    assert port.pool == [] and port.counts[GW_LC] == LIMIT + EXTRA + 1
    port = _FinitePort(stale_finish=True)
    with pytest.raises(AssertionError, match=f"made {LIMIT + EXTRA + 1} claims"):
        await _check_late_claims_only(_late_model(port, bounded=False), port)
    port = _FinitePort(stale_finish=True, same=True)
    with pytest.raises(AssertionError, match=f"made {LIMIT + EXTRA + 1} claims"):
        await _check_late_claims_only(_late_model(port, bounded=False), port)
    port = _FinitePort(stale_finish=True, same=True)
    with pytest.raises(AssertionError, match="made 2 claims"):
        await _check_late_claims_only(_late_model(port, bounded=True, seen_stop=True), port)
    port = _FinitePort()
    with pytest.raises(AssertionError, match=f"made {LIMIT + EXTRA + 1} calls"):
        await _check_abandon(_abandon_model(port, bounded=False), port)
    assert port.sessions == []
    # the product methods exist with the frozen signatures (the rows above call them)
    assert inspect.iscoroutinefunction(vb_booking.Sweepers.sweep_late)
    assert inspect.iscoroutinefunction(vb_booking.Sweepers.sweep_abandon)
