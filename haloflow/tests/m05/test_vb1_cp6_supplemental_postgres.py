"""SUPPLEMENTAL CP6 evidence, part A (NOT a frozen VB1 test). SYNTHETIC ONLY.

Written and frozen BEFORE the CP6 product change. Governing (later supersedes earlier where it
says so): design claude_vb1-cp6-design (base), v1r1, v1r2, v1r3, and the Codex rulings
codex_vb1-cp6-design-review / -v1r1-review / -v1r2-review / -v1r3-review (their pins are
binding). Part B (W1-W3, N1-N3, R/R, P1-P5 races) is a separate file. Every phone, patient,
slot, credential, ref and display string is invented.

Ground rules: every row runs on a fresh tenant (per-test install fixture), uses the REAL
generated gateways as the runtime role with FKs active, is serial (DR1 alone holds one owner
row lock to place its defensive seam, with a bounded barrier), asserts at its own step, and
waits only with explicit bounds. Owner-role seams are disclosed in each docstring. Cleanup
(`finally`) only releases and settles; it never decides an outcome.

Rows (section numbers are this file's):
1. D1 request-path replay read after a stale L (base 3.3, v1r1 5 Q1, Codex Q1 ALIGN pins).
2. Stale B2 -> LR for every normalised kind; exhausted definitive retries -> LR then 503
   (base 3.3, v1r1 5 'Kept', Codex Q1-Q4 'Preserve').
3. R: never books; own B2 stale -> 0, no LR, next R resolves; recover_once counting
   (base 3.2, v1r1 5 Q4, Codex Q4).
4. Observation lease pins (v1r1 4.1): P0003 VB_STALE_LEASE triple; equality valid.
5. LP-claim backoff boundary through the real gateway (v1r1 4.2, v1r2 4, v1r3 F1).
6. F1-MAX (v1r3 F1 + Codex v1r3 pin 1).
7. LO rule SQL == Python over the 20 reachable inputs (base 2.5 / 5.9).
8. Sweep bounds and faults (v1r1 4.3, v1r2 4); SW abandon isolated predicate (v1r2 4, W2).
9. DR1 defensive op re-check (v1r1 2.4, renamed DR1 in v1r2 4).

Pinned result shapes (minimal; design 2.1-2.6): R `{"claimed": bool}` (+ op_id, session_id,
state when claimed); LR `{"terminal": true, "response_json": <stored text>}` or
`{"terminal": false}`; LP-claim `{"claimed": bool, "aged_pending": int}` (+ obs_id, kind,
appointment_ref, op_id when claimed); SW abandon `{"abandoned": true, "session_id": ...}` or
`{"abandoned": false}`; late lease check / LP-finish: a jsonb object (no key pinned).

RED at e0c1062: CP6 gateways answer P0001 'VB1 skeleton'; RecoveryWorker.recover_once,
Sweepers.sweep_late / sweep_abandon / health_metrics raise NotImplementedError('VB1
skeleton'). Rows that drive only CP4/CP5 request paths (D1, stale B2, exhausted B2) fail on an
explicit 'CP6 ... absent' assertion: the CP6 branch is not reached at this head.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import time
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

import psycopg
import pytest
import test_vb1_postgres as base
import vb1_support as v
import vb1_world as w
from psycopg import sql

from haloflow.m05.vb_commands import COMMAND_KEYS

install, sim, clock = base.install, base.sim, base.clock
body, run, verified, offer, book = base.body, base.run, base.verified, base.offer, base.book

pytestmark = pytest.mark.postgres

A: Final = v.CLINIC_A
NOW: Final = w.NOW
BOUND: Final = 20.0
#: bounded barrier poll for DR1 (shorter than any statement / lock timeout and the watchdog)
BARRIER_SECONDS: Final = 5.0
INT4_MAX: Final = 2147483647
GW_B1: Final = "m05_vb_book_intent"
GW_L: Final = "m05_vb_lease_check"
GW_B2: Final = "m05_vb_book_record"
GW_FUNRES: Final = "m05_vb_book_finalize_unresolved"
GW_R: Final = "m05_vb_recover_claim"
GW_LR: Final = "m05_vb_late_receive"
GW_LC: Final = "m05_vb_late_claim"
GW_LLC: Final = "m05_vb_late_lease_check"
GW_LF: Final = "m05_vb_late_finish"
GW_SA: Final = "m05_vb_sweep_abandon"
NONE_FOUND: Final = "write_unconfirmed_none_found"
AMBIGUOUS: Final = "write_unconfirmed_ambiguous"
READBACK: Final = "write_unconfirmed_readback"
LATE_WRITE: Final = "late_write_after_resolution"
CONTRADICTION: Final = "late_result_contradiction"
KINDS: Final = ("BOOKED", "CONFLICT", "REJECTED", "UNKNOWN")


@pytest.fixture
def world(install: v.VB1Install) -> w.World:
    return w.build_world(install)


# --- shared helpers ------------------------------------------------------------------------------


def _owner(inst: v.VB1Install, statement: str, params: tuple[Any, ...] = ()) -> list[Any]:
    out = v.as_role(inst, v.OWNER, statement, params)
    assert out["outcome"] == "success", out
    return list(out["rows"])


def _snap(inst: v.VB1Install) -> dict[str, Any]:
    return {c: w.snapshot(inst, c) for c in (v.CLINIC_A, v.CLINIC_B)}


def _row(inst: v.VB1Install, table: str, key: str, value: str) -> dict[str, Any]:
    """The WHOLE row (to_jsonb) of `table` where `key` = value."""
    rows = v.q(inst, f"SELECT to_jsonb(t)::text FROM {{schema}}.{table} t WHERE t.{key} = %s",
               (value,))
    assert len(rows) == 1, (table, value, rows)
    data = json.loads(str(rows[0][0]))
    assert isinstance(data, dict)
    return data


def _op_full(inst: v.VB1Install, op: str) -> dict[str, Any]:
    return _row(inst, "m05_vb_operations", "op_id", op)


def _session_full(inst: v.VB1Install, sid: str) -> dict[str, Any]:
    return _row(inst, "m05_vb_call_sessions", "session_id", sid)


OBS_COLS: Final = ("obs_id", "kind", "appointment_ref", "status", "attempts", "lease_owner",
                   "lease_until", "evidence", "disposition", "received_at", "processed_at")


def _obs(inst: v.VB1Install, op: str | None = None) -> list[dict[str, Any]]:
    rows = v.q(inst, "SELECT obs_id::text, kind, appointment_ref, status, attempts, lease_owner,"
               " lease_until, evidence, disposition, received_at, processed_at FROM"
               " {schema}.m05_vb_late_observations WHERE %s::uuid IS NULL OR op_id = %s::uuid"
               " ORDER BY received_at, obs_id", (op, op))
    return [dict(zip(OBS_COLS, r, strict=True)) for r in rows]


def _one_obs(inst: v.VB1Install, obs_id: str) -> dict[str, Any]:
    got = [o for o in _obs(inst) if o["obs_id"] == obs_id]
    assert len(got) == 1, (obs_id, got)
    return got[0]


def _parse(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _is_stale(result: Any) -> bool:
    return (isinstance(result, Exception) and getattr(result, "sqlstate", None) == "P0003"
            and getattr(result, "message", None) == "VB_STALE_LEASE")


@dataclass
class _Call:
    gateway: str
    command: dict[str, Any]
    result: Any = None  # the returned dict, or the exception raised


Hook = Callable[[str, dict[str, Any], Counter[str]], Awaitable[None]]


class _GwTap:
    """Test-side GatewayPort wrapper: records every call (gateway, command, result or error),
    counts per gateway, and awaits `hook(gateway, command, counts)` BEFORE forwarding; a hook
    may raise (simulated failure, nothing forwarded or committed) or block."""

    def __init__(self, inner: Any, hook: Hook | None = None) -> None:
        self.inner, self.hook = inner, hook
        self.counts: Counter[str] = Counter()
        self.log: list[_Call] = []

    async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]:
        self.counts[gateway] += 1
        entry = _Call(gateway, dict(command))
        self.log.append(entry)
        try:
            if self.hook is not None:
                await self.hook(gateway, command, self.counts)
            out = dict(await self.inner.call(gateway, command))
        except BaseException as error:
            entry.result = error
            raise
        entry.result = out
        return out

    def since(self, n: int) -> list[_Call]:
        return self.log[n:]

    def names(self, n: int = 0) -> list[str]:
        return [c.gateway for c in self.log[n:]]


def _tap(obj: Any, hook: Hook | None = None) -> _GwTap:
    tap = _GwTap(obj.gateways, hook)
    obj.gateways = tap
    return tap


class _NoBookAdapter:
    """Test-side adapter wrapper for R: counts `book` (R must never call it) and delegates every
    call to the unchanged simulator."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.book_calls = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def capabilities(self) -> Any:
        return self.inner.capabilities()

    async def book(self, *args: Any, **kwargs: Any) -> Any:
        self.book_calls += 1
        return await self.inner.book(*args, **kwargs)


def _fail(gateway: str, nth: int | None = None) -> Hook:
    """A hook that fails `gateway` (every call, or only its nth) with a connection-loss error,
    nothing forwarded."""
    async def hook(name: str, _command: dict[str, Any], counts: Counter[str]) -> None:
        if name == gateway and (nth is None or counts[name] == nth):
            raise v.GatewayError("08006", "synthetic connection lost")
    return hook


async def _reach(p: v.Pauses, name: str, task: asyncio.Task[Any]) -> None:
    """Wait (bounded) until `task` reaches pause `name`; if the task finishes first its own
    outcome is raised (e.g. the CP6 skeleton), else 'finished before reaching'."""
    waiter = asyncio.ensure_future(p.reached(name))
    try:
        done, _p = await asyncio.wait({waiter, task}, timeout=BOUND,
                                      return_when=asyncio.FIRST_COMPLETED)
    finally:
        if not waiter.done():
            waiter.cancel()
    if waiter in done:
        return
    if task in done:
        task.result()
        raise AssertionError(f"the call finished before reaching pause {name}")
    raise AssertionError(f"pause {name} not reached within {BOUND}s")


async def _finish(task: asyncio.Task[Any], timeout: float = BOUND) -> Any:
    done, _p = await asyncio.wait({task}, timeout=timeout)
    assert task in done, f"the call did not finish within {timeout}s"
    return task.result()


def _take_lease(inst: v.VB1Install, op: str, clock: v.FakeClock, owner: str = "r9") -> None:
    """Owner seam: another worker now holds the op lease (live for 30 s from the clock)."""
    _owner(inst, "UPDATE {schema}.m05_vb_operations SET lease_owner = %s, lease_until = %s"
           " WHERE op_id = %s", (owner, clock.now + timedelta(seconds=30), op))


def _funres_as(inst: v.VB1Install, op: str, worker: str, clock: v.FakeClock) -> str:
    """The REAL F-unres gateway (CP5) run by `worker` (the new lease owner) on the INTENT op:
    UNRESOLVED none_found with real stored bytes. Returns the stored response."""
    out = w.assert_success(v.gw(inst, "book_finalize_unresolved", {
        "clinic_id": A, "now": w.iso(clock.now), "op_id": op, "worker_id": worker,
        "attempt": 1, "cause": NONE_FOUND}))
    assert out.get("outcome") == "UNRESOLVED", out
    return v.stored_response(inst, op)


def _kind_of(reply: Any) -> tuple[int, str]:
    return reply.status, str(body(reply)["kind"])


# --- owner-built terminal operations and observations (privileged setup) -------------------------

_FX: Final = w.FIXTURES[A]


def _own_session(inst: v.VB1Install, status: str, last_activity: datetime,
                 reasons: tuple[str, ...] = (), done: tuple[str, ...] = ()) -> str:
    sid = str(uuid.uuid4())
    terminal = status in ("BOOKED_VERIFIED", "PENDING_STAFF", "DECLINED", "REFUSED", "ABANDONED")
    _owner(inst, "INSERT INTO {schema}.m05_vb_call_sessions (session_id, clinic_id,"
           " provider_call_id, line_id, status, patient_ref, handoff_reasons, handoff_done,"
           " outcome_mode, opened_at, last_activity_at, finalized_at) VALUES"
           " (%s, %s, %s, 'LINE-A1', %s, %s, %s, %s, %s, %s, %s, %s)",
           (sid, A, f"cp6-{sid[:8]}", status, None if status == "OPEN" else "P1", list(reasons),
            list(done), "SIMULATED" if terminal else None, last_activity - timedelta(minutes=1),
            last_activity, last_activity if terminal else None))
    return sid


def _own_terminal(inst: v.VB1Install, state: str, stored_ref: str | None) -> tuple[str, str]:
    """A terminal op (`state`, stored appointment_ref) on its own terminal session, origin
    worker w1; one owner transaction. Returns (session_id, op_id)."""
    sid, offer_id, op = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    handle = f"cp6-handle-{uuid.uuid4().hex}"
    status = "BOOKED_VERIFIED" if state == "VERIFIED" else "PENDING_STAFF"
    canon = w.canonical(_FX, sid, "cp6-op", handle)
    response = json.dumps({"v": "vb1-r1", "kind": f"OP_{state}", "op_id": op,
                           "client_op_id": "cp6-op", "retryable": False,
                           "session_after": status, "callback": None, "text": "cp6"},
                          separators=(",", ":"))
    w._owner_tx(inst, [
        ("INSERT INTO {schema}.m05_vb_call_sessions (session_id, clinic_id, provider_call_id,"
         " line_id, status, patient_ref, opened_at, last_activity_at, outcome_mode,"
         " finalized_at) VALUES (%s,%s,%s,'LINE-A1',%s,'P1',%s,%s,'SIMULATED',%s)",
         (sid, A, f"cp6-term-{sid[:8]}", status, NOW - timedelta(minutes=5),
          NOW - timedelta(minutes=1), NOW - timedelta(minutes=1))),
        ("INSERT INTO {schema}.m05_vb_offers (offer_id, clinic_id, session_id, handle_sha256,"
         " patient_ref, visit_type_id, provider_id, department_id, location_id, slot_ref,"
         " start_utc, end_utc, time_zone, expires_at, created_at) VALUES"
         " (%s,%s,%s,%s,'P1','VT-1',%s,%s,%s,%s,%s,%s,%s,%s,%s)",
         (offer_id, A, sid, v.sha(handle), _FX.provider, _FX.dept, _FX.location, _FX.slot,
          _FX.start, _FX.start + timedelta(minutes=30), _FX.tz, NOW + timedelta(minutes=10),
          NOW - timedelta(minutes=4))),
        ("INSERT INTO {schema}.m05_vb_operations (op_id, clinic_id, session_id, client_op_id,"
         " offer_id, state, origin_worker, canonical, digest, op_ref, appointment_ref,"
         " response_json, terminal_at, book_started_at, created_at) VALUES"
         " (%s,%s,%s,'cp6-op',%s,%s,'w1',%s,%s,%s,%s,%s,%s,%s,%s)",
         (op, A, sid, offer_id, state, canon, hashlib.sha256(canon.encode()).hexdigest(),
          uuid.uuid4().hex, stored_ref, response, NOW - timedelta(minutes=1),
          NOW - timedelta(minutes=3), NOW - timedelta(minutes=3))),
        ("UPDATE {schema}.m05_vb_offers SET consumed_by_op = %s WHERE offer_id = %s",
         (op, offer_id)),
        ("UPDATE {schema}.m05_vb_call_sessions SET last_op_id = %s WHERE session_id = %s",
         (op, sid)),
    ])
    return sid, op


def _own_obs(inst: v.VB1Install, sid: str, op: str, kind: str, ref: str | None,
             received_at: datetime, *, attempts: int = 0, lease_owner: str | None = None,
             lease_until: datetime | None = None) -> str:
    obs = str(uuid.uuid4())
    _owner(inst, "INSERT INTO {schema}.m05_vb_late_observations (obs_id, clinic_id, session_id,"
           " op_id, kind, appointment_ref, received_at, status, attempts, lease_owner,"
           " lease_until) VALUES (%s, %s, %s, %s, %s, %s, %s, 'PENDING', %s, %s, %s)",
           (obs, A, sid, op, kind, ref, received_at, attempts, lease_owner, lease_until))
    return obs


def _ref_backoff(n: int) -> int:
    """Test-owned closed form (v1r1 4.2): 0 for n <= 3, 900 for n >= 8, else 60 * 2 ** (n-4)."""
    return 0 if n <= 3 else (900 if n >= 8 else 60 * 2 ** (n - 4))


# --- 1. D1: the request-path replay read after a stale L (base 3.3, v1r1 5 Q1, Codex Q1) ---------


@dataclass
class _D1:
    p: v.Pauses
    tap: _GwTap
    sid: str
    op: str
    task: asyncio.Task[Any]
    stored: str | None
    n: int  # log length when the pause is released


async def _d1_setup(install: v.VB1Install, sim: Any, clock: v.FakeClock, *, terminal: bool,
                    hook: Hook | None = None) -> _D1:
    """w1 claims (B1) and is held at `before_lease_check`. Owner seam: r9 takes the lease (live
    30 s); `terminal`: r9 then runs the REAL F-unres (UNRESOLVED none_found, real stored bytes).
    The clock advances 5 s (the replay read must carry a refreshed `now`). Not yet released."""
    p = v.Pauses()
    s1 = v.service(install, sim, clock, "w1", p)
    sid = await verified(s1)
    o = await offer(s1, sid)
    tap = _tap(s1, hook)
    p.hold("before_lease_check")
    task = asyncio.create_task(book(s1, sid, o))
    await _reach(p, "before_lease_check", task)
    op = v.op_id_of(install, sid, "op-1")
    _take_lease(install, op, clock)
    stored = _funres_as(install, op, "r9", clock) if terminal else None
    clock.advance(seconds=5)
    return _D1(p, tap, sid, op, task, stored, len(tap.log))


async def _d1_cleanup(d: _D1) -> None:
    with contextlib.suppress(KeyError):
        d.p.release("before_lease_check")
    # CP6 test correction c5 (disclosed): a task still running here has already failed the row
    # (e.g. `_finish`'s own bound); cancel it before settling, so the cleanup cannot time out and
    # replace the row's own assertion in the report (mutation discovery 2026-12-11:
    # D1-unbounded-first-read reported the 30 s settle TimeoutError, not 'did not finish').
    if not d.task.done():
        d.task.cancel()
    await v.settle(d.task)


def _d1_replays(d: _D1, clock: v.FakeClock) -> list[_Call]:
    """The calls after release: the stale L first, then the R8 replay read(s) of the ORIGINAL
    B1 command with a refreshed `now` only (Codex Q1 pin)."""
    after = d.tap.since(d.n)
    assert after and after[0].gateway == GW_L and _is_stale(after[0].result), \
        f"expected the stale L first: {[(c.gateway, c.result) for c in after]}"
    replays = [c for c in after if c.gateway == GW_B1]
    assert replays, "CP6 D1 absent: no R8 replay read after the stale L"
    claim = d.tap.log[[c.gateway for c in d.tap.log].index(GW_B1)].command
    for c in replays:
        assert {k: x for k, x in c.command.items() if k != "now"} == \
            {k: x for k, x in claim.items() if k != "now"}, "the replay read is not the B1 command"
        assert _parse(str(c.command["now"])) == clock.now, "the replay read's now is not refreshed"
    assert [c.gateway for c in after if c.gateway not in (GW_L, GW_B1)] == [], \
        f"D1 made another gateway call: {[c.gateway for c in after]}"
    return replays


def _completed_outcomes(replays: list[_Call]) -> set[Any]:
    """CP6 test correction c2 (disclosed): the outcomes of the replay reads that COMPLETED. Under
    the accepted CP4 contract every poll is bounded by the time left, so the LAST poll may be
    cancelled by the outer deadline (recorded as CancelledError by the tap); no other replay may
    lack a dict result, and at least one must have completed."""
    for c in replays[:-1]:
        assert isinstance(c.result, dict), f"a non-final replay read did not complete: {c.result!r}"
    last = replays[-1].result
    assert isinstance(last, dict | asyncio.CancelledError), f"final replay read: {last!r}"
    done = {c.result.get("outcome") for c in replays if isinstance(c.result, dict)}
    assert done, "no replay read completed"
    return done


def test_vb1_cp6_d1_stale_l_op_terminal_returns_stored_bytes(install: v.VB1Install, sim: Any,
                                                             clock: v.FakeClock) -> None:
    """CP6 D1-TERM (base 3.3 D1; Codex Q1 ALIGN; T39b requirement): stale L (r9 owns the lease
    and finalized the op through the real F-unres) -> ONE R8 replay read (the original B1
    command, refreshed now) answering REPLAY -> reply 200 with body == the stored response_json.
    No book call, no other gateway call. Discriminates 'stale L answered PENDING_CONFIRMATION'
    and a replay with a changed canonical / digest / client_op_id."""
    async def go() -> tuple[_D1, Any, list[_Call]]:
        d = await _d1_setup(install, sim, clock, terminal=True)
        try:
            d.p.release("before_lease_check")
            reply = await _finish(d.task)
        finally:
            await _d1_cleanup(d)
        return d, reply, _d1_replays(d, clock)

    d, reply, replays = run(go())
    assert [c.result.get("outcome") for c in replays] == ["REPLAY"], replays
    assert (reply.status, reply.body) == (200, d.stored), reply
    assert sim.calls["book"] == 0


def test_vb1_cp6_d1_stale_l_op_non_terminal_pending_after_bounded_wait(
        install: v.VB1Install, sim: Any, clock: v.FakeClock) -> None:
    """CP6 D1-INFLIGHT (base 3.3 D1; v1r1 5 Q1: the first replay read runs through
    `_await_in_flight`'s machinery): stale L on a NON-terminal op (r9 holds the lease) -> replay
    read(s) answering IN_FLIGHT until the outer deadline -> 200 PENDING_CONFIRMATION, no
    earlier than IN_FLIGHT_WAIT_SECONDS after release; the op unchanged; no book call.
    Discriminates an immediate PENDING_CONFIRMATION without the replay read / wait."""
    from haloflow.m05.vb_booking import IN_FLIGHT_WAIT_SECONDS

    async def go() -> tuple[_D1, Any, float, dict[str, Any], list[_Call]]:
        d = await _d1_setup(install, sim, clock, terminal=False)
        op_before = _op_full(install, d.op)
        try:
            t0 = time.monotonic()
            d.p.release("before_lease_check")
            reply = await _finish(d.task)
            elapsed = time.monotonic() - t0
        finally:
            await _d1_cleanup(d)
        return d, reply, elapsed, op_before, _d1_replays(d, clock)

    d, reply, elapsed, op_before, replays = run(go())
    assert _completed_outcomes(replays) == {"IN_FLIGHT"}, replays
    assert _kind_of(reply) == (200, "PENDING_CONFIRMATION"), reply
    assert elapsed >= IN_FLIGHT_WAIT_SECONDS - 0.1, f"no bounded wait: {elapsed:.2f}s"
    assert _op_full(install, d.op) == op_before
    assert sim.calls["book"] == 0


def test_vb1_cp6_d1_replay_read_gateway_failure_is_503(install: v.VB1Install, sim: Any,
                                                       clock: v.FakeClock) -> None:
    """CP6 D1-FAIL (Codex Q1: keep the distinction between a gateway error and the outer
    deadline): the first replay read fails (test-side tap, connection loss, nothing forwarded)
    on a TERMINAL op -> 503 TEMPORARILY_UNAVAILABLE (never the stored bytes, never
    PENDING_CONFIRMATION). Discriminates a failure mapped to PENDING_CONFIRMATION."""
    async def go() -> tuple[_D1, Any, list[_Call]]:
        d = await _d1_setup(install, sim, clock, terminal=True, hook=_fail(GW_B1, nth=2))
        try:
            d.p.release("before_lease_check")
            reply = await _finish(d.task)
        finally:
            await _d1_cleanup(d)
        return d, reply, _d1_replays(d, clock)

    d, reply, replays = run(go())
    assert len(replays) == 1 and isinstance(replays[0].result, v.GatewayError), replays
    assert _kind_of(reply) == (503, "TEMPORARILY_UNAVAILABLE"), reply
    assert reply.body != d.stored


class _BlockB1:
    """Hook: the first replay read (B1 call 2) blocks until cancelled; records entry and the
    cancellation."""

    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self.cancelled = False
        self._never = asyncio.Event()

    async def __call__(self, name: str, _command: dict[str, Any], counts: Counter[str]) -> None:
        if name == GW_B1 and counts[name] == 2:
            self.entered.set()
            try:
                await self._never.wait()
            except asyncio.CancelledError:
                self.cancelled = True
                raise


def test_vb1_cp6_d1_blocked_replay_read_past_deadline_is_pending(install: v.VB1Install,
                                                                 sim: Any,
                                                                 clock: v.FakeClock) -> None:
    """CP6 D1-BLOCKED (Codex Q1: 'Bound the newly introduced first replay read too'): the first
    replay read blocks (test-side tap) on a TERMINAL op -> after the outer deadline 200
    PENDING_CONFIRMATION, within the test bound (never a hang, never the stored bytes from a
    later read). Discriminates an unbounded first read."""
    from haloflow.m05.vb_booking import IN_FLIGHT_WAIT_SECONDS

    block = _BlockB1()

    async def go() -> tuple[_D1, Any, float]:
        d = await _d1_setup(install, sim, clock, terminal=True, hook=block)
        try:
            t0 = time.monotonic()
            d.p.release("before_lease_check")
            reply = await _finish(d.task)
            elapsed = time.monotonic() - t0
        finally:
            await _d1_cleanup(d)
        return d, reply, elapsed

    d, reply, elapsed = run(go())
    assert block.entered.is_set(), "CP6 D1 absent: no R8 replay read after the stale L"
    assert _kind_of(reply) == (200, "PENDING_CONFIRMATION"), reply
    assert IN_FLIGHT_WAIT_SECONDS - 0.1 <= elapsed < BOUND, f"elapsed {elapsed:.2f}s"


def test_vb1_cp6_d1_cancellation_propagates(install: v.VB1Install, sim: Any,
                                            clock: v.FakeClock) -> None:
    """CP6 D1-CANCEL (Codex Q1 cancellation control): the request is cancelled while blocked
    inside the replay read -> the task ends CANCELLED (no blanket catch turns it into a reply),
    the read itself was cancelled, and nothing is written (both clinics unchanged)."""
    block = _BlockB1()

    async def go() -> tuple[bool, dict[str, Any], dict[str, Any]]:
        d = await _d1_setup(install, sim, clock, terminal=True, hook=block)
        before = _snap(install)
        try:
            d.p.release("before_lease_check")
            entered = asyncio.ensure_future(block.entered.wait())
            try:
                await asyncio.wait({entered, d.task}, timeout=BOUND,
                                   return_when=asyncio.FIRST_COMPLETED)
            finally:
                entered.cancel()
            assert block.entered.is_set(), "CP6 D1 absent: no R8 replay read after the stale L"
            assert not d.task.done(), d.task
            d.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.wait_for(d.task, BOUND)
            return d.task.cancelled(), before, _snap(install)
        finally:
            await _d1_cleanup(d)

    cancelled, before, after = run(go())
    assert cancelled is True
    assert block.cancelled is True, "the replay read was not cancelled"
    assert after == before


@pytest.mark.parametrize("terminal", [True, False], ids=["replay", "in_flight"])
def test_vb1_cp6_d1_replay_read_writes_nothing(install: v.VB1Install, sim: Any,
                                               clock: v.FakeClock, terminal: bool) -> None:
    """CP6 D1-NOWRITE (base 5.11; v1r1 5 Q1 'snapshot unchanged'): the replay read(s) after the
    stale L, with a LATER command clock, leave every row of both clinics byte-identical (whole
    rows: session last_activity_at, op lease, observations, items). The replay read must have
    happened (else the row proves nothing)."""
    async def go() -> tuple[dict[str, Any], dict[str, Any], list[_Call]]:
        d = await _d1_setup(install, sim, clock, terminal=terminal)
        before = _snap(install)
        try:
            d.p.release("before_lease_check")
            await _finish(d.task)
        finally:
            await _d1_cleanup(d)
        return before, _snap(install), _d1_replays(d, clock)

    before, after, replays = run(go())
    assert _completed_outcomes(replays) == {"REPLAY" if terminal else "IN_FLIGHT"}
    assert after == before


# --- 2. stale B2 -> LR; exhausted definitive retries (base 3.3, v1r1 5 'Kept') -----------------


def _arm_kind(sim: Any, kind: str) -> None:
    """Simulator seams (athena-sim, distinct conflict signal) for each normalised kind."""
    if kind == "CONFLICT":
        sim.external_book(A, "SLOT-NY-0001", "P2")
    elif kind == "REJECTED":
        sim.arm("validation_error")
    elif kind == "UNKNOWN":
        sim.arm("error_before_write")
    else:
        assert kind == "BOOKED", kind


def _assert_lr_command(call: _Call, sid: str, op: str, kind: str, ref: str | None,
                       clock: v.FakeClock) -> None:
    cmd = call.command
    assert set(cmd) == set(COMMAND_KEYS[GW_LR]), cmd
    assert (cmd["clinic_id"], cmd["session_id"], cmd["op_id"], cmd["worker_id"], cmd["kind"],
            cmd["appointment_ref"]) == (A, sid, op, "w1", kind, ref), cmd
    assert _parse(str(cmd["now"])) == clock.now, cmd


@pytest.mark.parametrize("lr", ["terminal", "non_terminal", "fault"])
@pytest.mark.parametrize("kind", KINDS)
def test_vb1_cp6_stale_b2_sends_lr(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                   kind: str, lr: str) -> None:
    """CP6 STALE-B2-<kind>-<lr> (base 3.3 'Stale B2', spec 5.4; Codex: stale B2 handles every
    normalised kind, UNKNOWN included): w1 is held at after_book_return with its in-memory
    result; owner seam: r9 takes the lease (terminal / fault: r9 also finalizes through the real
    F-unres). On release w1's B2 is refused P0003 and w1 sends exactly ONE LR as the origin
    worker with that result (kind, ref of the B2 command). terminal -> reply == the stored bytes;
    non_terminal -> PENDING_CONFIRMATION; fault (test-side tap fails LR, nothing committed) ->
    PENDING_CONFIRMATION (even though the op is terminal). LR (terminal / non_terminal) leaves
    exactly one PENDING observation (attempts 0, NOT_RUN, received_at = now) and changes no op,
    session or item row; fault leaves none. One book call."""
    async def go() -> dict[str, Any]:
        p = v.Pauses()
        s1 = v.service(install, sim, clock, "w1", p)
        sid = await verified(s1)
        o = await offer(s1, sid)
        _arm_kind(sim, kind)
        tap = _tap(s1, _fail(GW_LR) if lr == "fault" else None)
        p.hold("after_book_return")
        task = asyncio.create_task(book(s1, sid, o))
        try:
            await _reach(p, "after_book_return", task)
            op = v.op_id_of(install, sid, "op-1")
            _take_lease(install, op, clock)
            stored = _funres_as(install, op, "r9", clock) if lr != "non_terminal" else None
            before = (_op_full(install, op), _session_full(install, sid), v.items(install, sid))
            n = len(tap.log)
            p.release("after_book_return")
            reply = await _finish(task)
        finally:
            with contextlib.suppress(KeyError):
                p.release("after_book_return")
            await v.settle(task)
        after = (_op_full(install, op), _session_full(install, sid), v.items(install, sid))
        return {"sid": sid, "op": op, "stored": stored, "reply": reply, "calls": tap.since(n),
                "before": before, "after": after}

    r = run(go())
    calls: list[_Call] = r["calls"]
    names = [c.gateway for c in calls]
    assert names[:1] == [GW_B2] and _is_stale(calls[0].result), names
    assert names == [GW_B2, GW_LR], f"CP6 stale-B2 LR absent: calls after release {names}"
    normalised = calls[0].command["normalised"]
    assert normalised["kind"] == kind, normalised
    ref = normalised["appointment_ref"]
    assert (ref is not None) == (kind == "BOOKED"), normalised
    _assert_lr_command(calls[1], r["sid"], r["op"], kind, ref, clock)
    if lr == "terminal":
        assert (r["reply"].status, r["reply"].body) == (200, r["stored"]), r["reply"]
        assert calls[1].result == {"terminal": True, "response_json": r["stored"]}, calls[1]
    else:
        assert _kind_of(r["reply"]) == (200, "PENDING_CONFIRMATION"), r["reply"]
    if lr == "non_terminal":
        assert calls[1].result == {"terminal": False}, calls[1]
    got = [(o["kind"], o["appointment_ref"], o["status"], o["attempts"], o["evidence"],
            o["disposition"], o["received_at"]) for o in _obs(install, r["op"])]
    want = [] if lr == "fault" else [(kind, ref, "PENDING", 0, "NOT_RUN", None, clock.now)]
    assert got == want, got
    assert r["after"] == r["before"], "LR changed an op, session or item row"
    assert sim.calls["book"] == 1


@pytest.mark.parametrize("lr", ["ok", "fault"])
@pytest.mark.parametrize("kind", ["CONFLICT", "REJECTED"])
def test_vb1_cp6_exhausted_definitive_b2_sends_lr_then_503(install: v.VB1Install, sim: Any,
                                                           clock: v.FakeClock, kind: str,
                                                           lr: str) -> None:
    """CP6 EXH-B2-<kind>-<lr> (base 3.3 'Exhausted B2 retries with a definitive CONFLICT or
    REJECTED', X19b; Codex: 'LR first, then 503 even if LR fails'): a test-side tap fails all
    three B2 attempts (nothing forwarded); w1 then sends ONE LR with the definitive result and
    answers 503 TEMPORARILY_UNAVAILABLE (not stored). ok: one PENDING observation of that kind
    (op INTENT, w1's lease, no response); fault (tap fails LR too): still 503, no observation.
    Discriminates exhaustion without LR and an LR failure changing the reply."""
    hooks = [_fail(GW_B2)] + ([_fail(GW_LR)] if lr == "fault" else [])

    async def hook(name: str, command: dict[str, Any], counts: Counter[str]) -> None:
        for h in hooks:
            await h(name, command, counts)

    async def go() -> tuple[str, str, Any, list[_Call]]:
        s1 = v.service(install, sim, clock, "w1", v.Pauses())
        sid = await verified(s1)
        o = await offer(s1, sid)
        _arm_kind(sim, kind)
        tap = _tap(s1, hook)
        reply = await book(s1, sid, o)
        op = v.op_id_of(install, sid, "op-1")
        return sid, op, reply, tap.log

    sid, op, reply, log = run(go())
    names = [c.gateway for c in log]
    tail = names[names.index(GW_B2):] if GW_B2 in names else names
    assert tail[:3] == [GW_B2] * 3, names
    assert tail == [GW_B2, GW_B2, GW_B2, GW_LR], f"CP6 exhausted-B2 LR absent: {tail}"
    lr_call = log[-1]
    _assert_lr_command(lr_call, sid, op, kind, None, clock)
    assert _kind_of(reply) == (503, "TEMPORARILY_UNAVAILABLE"), reply
    row = v.op_row(install, op)
    assert (row["state"], row["response_json"]) == ("INTENT", None), row
    v.assert_session(install, sid, status="BOOKING", failures=0)
    got = [(o["kind"], o["status"]) for o in _obs(install, op)]
    assert got == ([] if lr == "fault" else [(kind, "PENDING")]), got
    assert sim.calls["book"] == 1


# --- 3. R: never books; own B2 stale; recover_once counting (base 3.2, v1r1 5 Q4) ---------------


async def _killed_at(install: v.VB1Install, sim: Any, clock: v.FakeClock, point: str,
                     arm: tuple[str, ...] = ()) -> tuple[str, str]:
    """w1 books and dies (WorkerKilled) at `point`; returns (session, op)."""
    p = v.Pauses()
    p.kill(point)
    s1 = v.service(install, sim, clock, "w1", p)
    sid = await verified(s1)
    o = await offer(s1, sid)
    for fault in arm:
        sim.arm(fault)
    try:
        await book(s1, sid, o)
    except v.WorkerKilled:
        return sid, v.op_id_of(install, sid, "op-1")
    raise AssertionError(f"the worker did not die at {point}")


def _recovery(install: v.VB1Install, sim: Any, clock: v.FakeClock, worker: str = "r1",
              pause: Any = None, hook: Hook | None = None) -> tuple[Any, _GwTap, _NoBookAdapter]:
    adapter = _NoBookAdapter(sim)
    r = v.recovery(install, adapter, clock, worker, pause)
    return r, _tap(r, hook), adapter


#: path -> (kill point, simulator faults before the kill, after-kill seam, book calls,
#:          final session status, items)
_R_PATHS: Final[dict[str, tuple[str, tuple[str, ...], str | None, int, str,
                                set[tuple[str, str]]]]] = {
    "c1_after_intent": ("after_intent", (), None, 0, "PENDING_STAFF", {(NONE_FOUND, "")}),
    "intent_absent": ("after_book_return", ("error_before_write",), None, 1, "PENDING_STAFF",
                      {(NONE_FOUND, "")}),
    "intent_found": ("after_book_return", ("timeout_after_write",), None, 1, "BOOKED_VERIFIED",
                     set()),
    "intent_undetermined": ("after_book_return", ("error_before_write",), "ours_no_corr", 1,
                            "PENDING_STAFF", {(AMBIGUOUS, "")}),
    "written_ok": ("after_written", (), None, 1, "BOOKED_VERIFIED", set()),
    "written_unres": ("after_written", (), "readback_fail", 1, "PENDING_STAFF",
                      {(READBACK, "")}),
}


@pytest.mark.parametrize("path", list(_R_PATHS))
def test_vb1_cp6_r_never_books(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                               path: str) -> None:
    """CP6 R-NOBOOK-<path> (base 3.2 step 3 / 5.13; Codex Q4 'R must never book'): over every R
    path (C1 INTENT ABSENT, INTENT ABSENT / FOUND (R's own B2 then read-back) / UNDETERMINED,
    WRITTEN read-back MATCH / Unknown) R's adapter wrapper counts ZERO book calls, the book
    count per op stays <= 1, recover_once returns 1 with a committed terminal op, and R makes
    no B1 (no replay) and no LR call."""
    point, arm, seam, books, status, want_items = _R_PATHS[path]

    async def go() -> tuple[str, str, int, _GwTap, _NoBookAdapter]:
        sid, op = await _killed_at(install, sim, clock, point, arm)
        if seam == "ours_no_corr":
            sim.external_book(A, "SLOT-NY-0001", "P1")  # ours, no correlation (T19a_ne)
        elif seam is not None:
            sim.arm(seam)
        clock.advance(seconds=31)
        r, tap, adapter = _recovery(install, sim, clock)
        return sid, op, await r.recover_once(), tap, adapter

    sid, op, got, tap, adapter = run(go())
    assert adapter.book_calls == 0, "R called book"
    assert sim.calls["book"] == books <= 1, dict(sim.calls)
    assert got == 1, got
    assert v.op_row(install, op)["state"] in ("VERIFIED", "UNRESOLVED")
    v.assert_session(install, sid, status=status, failures=0)
    v.assert_items(install, sid, want_items)
    assert GW_B1 not in tap.names() and GW_LR not in tap.names(), tap.names()
    v.assert_i7_everywhere(install)


def test_vb1_cp6_r_own_b2_stale_returns_0_no_lr_next_r_resolves(install: v.VB1Install,
                                                                sim: Any,
                                                                clock: v.FakeClock) -> None:
    """CP6 R-B2-STALE (base 3.2 step 4; v1r1 5 Q4 'R never sends LR'; design 5.14): athena,
    timeout after the write, w1 dies before B2. R1 classifies FOUND and is held at
    recovery_after_attribution; owner seam: r9 takes the lease. On release R1's B2 is refused
    P0003 -> recover_once returns 0, exactly one B2 and NO LR / finalizer call, op still INTENT
    with no ref, no observation, no item. After r9's lease expires the next R (r2) resolves it
    (FOUND -> B2 -> read-back -> F-ok) and returns 1; one book in total."""
    rp = v.Pauses()
    rp.hold("recovery_after_attribution")

    async def go() -> dict[str, Any]:
        sid, op = await _killed_at(install, sim, clock, "after_book_return",
                                   ("timeout_after_write",))
        clock.advance(seconds=31)
        r1, tap1, ad1 = _recovery(install, sim, clock, "r1", rp)
        task = asyncio.create_task(r1.recover_once())
        try:
            await _reach(rp, "recovery_after_attribution", task)
            _take_lease(install, op, clock)
            n = len(tap1.log)
            rp.release("recovery_after_attribution")
            first = await _finish(task)
        finally:
            with contextlib.suppress(KeyError):
                rp.release("recovery_after_attribution")
            await v.settle(task)
        mid = {"op": v.op_row(install, op), "obs": _obs(install, op),
               "items": v.items(install, sid), "calls": tap1.since(n),
               "reads": sim.calls["get_appointment"]}
        clock.advance(seconds=31)
        r2, _tap2, ad2 = _recovery(install, sim, clock, "r2")
        second = await r2.recover_once()
        return {"sid": sid, "op": op, "first": first, "second": second, "mid": mid,
                "books": ad1.book_calls + ad2.book_calls}

    r = run(go())
    calls: list[_Call] = r["mid"]["calls"]
    assert [c.gateway for c in calls] == [GW_B2] and _is_stale(calls[0].result), \
        [(c.gateway, c.result) for c in calls]
    assert r["first"] == 0, r["first"]
    assert (r["mid"]["op"]["state"], r["mid"]["op"]["appointment_ref"]) == ("INTENT", None)
    assert r["mid"]["obs"] == [] and r["mid"]["items"] == set(), r["mid"]
    assert r["mid"]["reads"] == 0, "R read back after its stale B2"
    assert r["second"] == 1, r["second"]
    v.assert_session(install, r["sid"], status="BOOKED_VERIFIED", failures=0)
    assert v.op_row(install, r["op"])["state"] == "VERIFIED"
    assert r["books"] == 0 and sim.calls["book"] == 1


@pytest.mark.parametrize("case", ["committed_terminal", "stale_l", "exhausted_finalize",
                                  "nothing_eligible"])
def test_vb1_cp6_recover_once_counts_only_committed_terminal(install: v.VB1Install, sim: Any,
                                                             clock: v.FakeClock,
                                                             case: str) -> None:
    """CP6 R-COUNT-<case> (base 3.2 step 4; v1r1 5 Q4: '1 only when R observed a committed
    terminal finalization'): committed_terminal -> 1 (op UNRESOLVED). stale_l: a tap hook moves
    the lease to r9 just before R's first L -> 0, no adapter read, no D1 replay (R stops on a
    stale L), op unchanged but for the seam; after expiry the next R -> 1. exhausted_finalize:
    the F-unres item seam armed through attempt 3 -> 0, op still INTENT, no item; cleared,
    expired, next R -> 1. nothing_eligible: no expired op -> 0 with only recover_claim called
    ({"claimed": false}) and no adapter call."""
    async def stale_hook(name: str, command: dict[str, Any], counts: Counter[str]) -> None:
        if name == GW_L and counts[name] == 1:
            _take_lease(install, str(command["op_id"]), clock)

    async def go() -> dict[str, Any]:
        out: dict[str, Any] = {}
        if case == "nothing_eligible":
            await verified(v.service(install, sim, clock, "w1"))
            before = dict(sim.calls)
            r, tap, ad = _recovery(install, sim, clock)
            out["first"] = await r.recover_once()
            out["calls"], out["adapter_delta"] = tap.log, dict(sim.calls) == before
            return out
        sid, op = await _killed_at(install, sim, clock, "after_book_return",
                                   ("error_before_write",))
        out["sid"], out["op"] = sid, op
        clock.advance(seconds=31)
        if case == "exhausted_finalize":
            v.set_hook(install, GW_FUNRES, 3)
        reads = sum(sim.calls[k] for k in ("read_slot", "list_patient_appointments",
                                            "get_appointment"))
        r, tap, ad = _recovery(install, sim, clock, "r1",
                               hook=stale_hook if case == "stale_l" else None)
        out["first"] = await r.recover_once()
        out["calls"] = tap.log
        out["reads"] = sum(sim.calls[k] for k in ("read_slot", "list_patient_appointments",
                                                  "get_appointment")) - reads
        out["mid_op"], out["mid_items"] = v.op_row(install, op), v.items(install, sid)
        if case != "committed_terminal":
            v.set_hook(install, GW_FUNRES, 0)
            clock.advance(seconds=31)
            r2, _t2, _a2 = _recovery(install, sim, clock, "r2")
            out["second"] = await r2.recover_once()
        return out

    r = run(go())
    names = [c.gateway for c in r["calls"]]
    if case == "nothing_eligible":
        assert r["first"] == 0 and names == [GW_R], (r["first"], names)
        assert r["calls"][0].result == {"claimed": False}, r["calls"][0].result
        assert r["adapter_delta"] is True, "R called the adapter with nothing to recover"
        return
    if case == "committed_terminal":
        assert r["first"] == 1, r["first"]
        assert r["mid_op"]["state"] == "UNRESOLVED", r["mid_op"]
        return
    assert r["first"] == 0, f"{case}: recover_once counted a non-terminal outcome"
    assert r["mid_op"]["state"] == "INTENT" and r["mid_op"]["response_json"] is None, r["mid_op"]
    assert r["mid_items"] == set(), r["mid_items"]
    assert GW_B1 not in names and GW_LR not in names, names
    if case == "stale_l":
        assert names == [GW_R, GW_L] and _is_stale(r["calls"][1].result), names
        assert r["reads"] == 0, "R read after its stale L"
    else:
        assert names.count(GW_FUNRES) == 3, names
    assert r["second"] == 1, r["second"]
    v.assert_session(install, r["sid"], status="PENDING_STAFF", failures=0)
    v.assert_items(install, r["sid"], {(NONE_FOUND, "")})
    assert sim.calls["book"] == 1


# --- 4. observation lease pins (v1r1 4.1) --------------------------------------------------------

_LEASE_CASES: Final = ("wrong_owner", "null_owner", "null_lease_until", "expired", "not_pending")


@pytest.mark.parametrize("case", _LEASE_CASES)
@pytest.mark.parametrize("gateway", [GW_LLC, GW_LF])
def test_vb1_cp6_observation_lease_refusal_is_p0003(install: v.VB1Install, world: w.World,
                                                    gateway: str, case: str) -> None:
    """CP6 OBS-LEASE-<gateway>-<case> (v1r1 4.1; Codex design review pin): on the world's
    observation leased to w1 until NOW+30 s, exactly one clause made false (owner seam where
    needed) -> the full ('error', P0003, VB_STALE_LEASE) triple (w.assert_stale_lease) and every
    row of both clinics unchanged: another worker; lease_owner NULL; lease_until NULL; now =
    lease_until + 1 s; status PROCESSED."""
    me = world.clinics[A]
    cmd = dict(w.command(world, gateway, A))
    if case == "wrong_owner":
        cmd["worker_id"] = "w2"
    elif case == "null_owner":
        _owner(install, "UPDATE {schema}.m05_vb_late_observations SET lease_owner = NULL"
               " WHERE obs_id = %s", (me.obs_leased,))
    elif case == "null_lease_until":
        _owner(install, "UPDATE {schema}.m05_vb_late_observations SET lease_until = NULL"
               " WHERE obs_id = %s", (me.obs_leased,))
    elif case == "expired":
        cmd["now"] = w.iso(NOW + timedelta(seconds=31))
    else:
        _owner(install, "UPDATE {schema}.m05_vb_late_observations SET status = 'PROCESSED',"
               " disposition = 'NO_EFFECT', processed_at = %s WHERE obs_id = %s",
               (NOW, me.obs_leased))
    before = _snap(install)
    w.assert_stale_lease(v.gw(install, gateway.removeprefix("m05_vb_"), cmd))
    assert _snap(install) == before


@pytest.mark.parametrize("gateway", [GW_LLC, GW_LF])
def test_vb1_cp6_observation_lease_equality_is_valid(install: v.VB1Install, world: w.World,
                                                     gateway: str) -> None:
    """CP6 OBS-LEASE-EQ (v1r1 4.1: 'lease_until = now is valid, the same convention as L'): at
    now == lease_until (NOW+30 s) the own worker's call succeeds. late_lease_check renews
    lease_until = now + 30 s (owner, attempts, status kept); LP-finish on the REJECTED
    observation of the UNRESOLVED op processes it LO6 NO_EFFECT (evidence as given,
    processed_at = now, lease kept) and inserts no item."""
    me = world.clinics[A]
    at = NOW + timedelta(seconds=30)
    cmd = {**w.command(world, gateway, A), "now": w.iso(at)}
    items_before = v.items(install, me.sessions["term"])
    w.assert_success(v.gw(install, gateway.removeprefix("m05_vb_"), cmd))
    o = _one_obs(install, me.obs_leased)
    if gateway == GW_LLC:
        assert (o["status"], o["attempts"], o["lease_owner"], o["lease_until"]) == (
            "PENDING", 1, w.WORKER, at + timedelta(seconds=30)), o
    else:
        assert (o["status"], o["disposition"], o["evidence"], o["processed_at"], o["attempts"],
                o["lease_owner"], o["lease_until"]) == (
            "PROCESSED", "NO_EFFECT", "NOT_RUN", at, 1, w.WORKER, at), o
    assert v.items(install, me.sessions["term"]) == items_before


# --- 5. LP-claim backoff boundary through the real gateway (v1r1 4.2, v1r2 4, v1r3 F1) ----------


@pytest.mark.parametrize("attempts", list(range(1, 13)))
def test_vb1_cp6_lp_claim_backoff_boundary(install: v.VB1Install, world: w.World,
                                           attempts: int) -> None:
    """CP6 LP-BACKOFF-<attempts> (base 5.8, v1r1 4.2, v1r2 4 strict boundary): owner seam gives
    the world's observation attempts = a, lease_owner s0, lease_until LB. With
    L = LB + backoff(a + 1) (test-owned closed form): an explicit LP-claim at L - 1 s and at L
    returns claimed false and changes nothing; at L + 1 s it claims: attempts a + 1,
    lease_owner s1, lease_until = now + 30 s. Discriminates backoff-off-by-one, the inclusive
    boundary and an uncapped exponent (a >= 7)."""
    me = world.clinics[A]
    obs, lb = me.obs_leased, NOW + timedelta(seconds=30)
    _owner(install, "UPDATE {schema}.m05_vb_late_observations SET attempts = %s,"
           " lease_owner = 's0', lease_until = %s WHERE obs_id = %s", (attempts, lb, obs))
    eligible = lb + timedelta(seconds=_ref_backoff(attempts + 1))

    def claim(at: datetime) -> dict[str, Any]:
        value = w.assert_success(v.gw(install, "late_claim", {
            "clinic_id": A, "now": w.iso(at), "obs_id": obs, "worker_id": "s1"}))
        assert isinstance(value.get("aged_pending"), int), value
        return value

    for label, at in (("L-1s", eligible - timedelta(seconds=1)), ("L", eligible)):
        before = _row(install, "m05_vb_late_observations", "obs_id", obs)
        value = claim(at)
        assert value.get("claimed") is False, f"attempts {attempts}: claimed at {label}: {value}"
        assert _row(install, "m05_vb_late_observations", "obs_id", obs) == before, label
    at = eligible + timedelta(seconds=1)
    value = claim(at)
    assert value.get("claimed") is True and value.get("obs_id") == obs, \
        f"attempts {attempts}: not claimed at L+1s: {value}"
    o = _one_obs(install, obs)
    assert (o["status"], o["attempts"], o["lease_owner"], o["lease_until"]) == (
        "PENDING", attempts + 1, "s1", at + timedelta(seconds=30)), o


# --- 6. F1-MAX (v1r3 F1, Codex v1r3 pin 1) ------------------------------------------------------


def test_vb1_cp6_f1_max_saturating_attempts_retry_liveness(install: v.VB1Install, sim: Any,
                                                           clock: v.FakeClock) -> None:
    """CP6 F1-MAX (v1r3 F1; Codex v1r3 pin 1). Owner setup: terminal UNRESOLVED op from INTENT
    (stored ref null), PENDING BOOKED observation with a fresh ref (LO3 input), attempts
    2147483646, lease s0 until L, received_at explicitly 1 h before L (aged at every step).
    (2) sweep_late at L+900: nothing claimed (strict). (3) item fault armed. (4) at L+901: the
    claim succeeds (attempts 2147483647, recorded lease s1 until L+931), the finish faults and
    rolls back: PENDING, no item. (5) at L+1831 nothing; at L+1832 the MAX_INT observation is
    RECLAIMED (attempts stays 2147483647, no 22003; new recorded lease L+1862), faults again,
    PENDING. (6) fault cleared: at L+2762 nothing; at L+2763 PROCESSED LATE_WRITE with exactly
    one late_write_after_resolution(ref) item; attempts 2147483647; op row and session row
    unchanged; the aged metric is 1 while pending and 0 on the next sweep."""
    from haloflow.m05.vb_booking import LATE_PENDING_AGED_METRIC

    ref = f"APPT-F1MAX-{uuid.uuid4().hex[:8]}"
    lease = NOW + timedelta(seconds=30)
    sid, op = _own_terminal(install, "UNRESOLVED", None)
    obs = _own_obs(install, sid, op, "BOOKED", ref, lease - timedelta(hours=1),
                   attempts=INT4_MAX - 1, lease_owner="s0", lease_until=lease)
    fixed = (_op_full(install, op), _session_full(install, sid))
    sw = v.sweepers(install, sim, clock, "s1")

    def state() -> tuple[Any, ...]:
        o = _one_obs(install, obs)
        return o["status"], o["attempts"], o["lease_owner"], o["lease_until"]

    async def sweep_at(offset: int) -> tuple[int, int]:
        clock.now = lease + timedelta(seconds=offset)
        done = await sw.sweep_late()
        return done, (await sw.health_metrics())[LATE_PENDING_AGED_METRIC]

    async def go() -> None:
        assert await sweep_at(900) == (0, 1)
        assert state() == ("PENDING", INT4_MAX - 1, "s0", lease), "claimed at L+900 (strict)"
        v.set_hook(install, GW_LF, 1)
        assert await sweep_at(901) == (0, 1)
        assert state() == ("PENDING", INT4_MAX, "s1", lease + timedelta(seconds=931)), state()
        assert v.items(install, sid) == set()
        assert await sweep_at(1831) == (0, 1)
        assert state() == ("PENDING", INT4_MAX, "s1", lease + timedelta(seconds=931)), \
            "claimed at L+1831 (strict)"
        assert await sweep_at(1832) == (0, 1)
        assert state() == ("PENDING", INT4_MAX, "s1", lease + timedelta(seconds=1862)), \
            f"MAX_INT observation must be reclaimed at L+1832: {state()}"
        assert v.items(install, sid) == set()
        v.set_hook(install, GW_LF, 0)
        assert await sweep_at(2762) == (0, 1)
        assert state()[3] == lease + timedelta(seconds=1862), "claimed at L+2762 (strict)"
        done, _aged = await sweep_at(2763)
        assert done == 1, done
        assert (await sweep_at(2764)) == (0, 0)

    run(go())
    o = _one_obs(install, obs)
    assert (o["status"], o["disposition"], o["attempts"]) == ("PROCESSED", "LATE_WRITE",
                                                              INT4_MAX), o
    v.assert_items(install, sid, {(LATE_WRITE, ref)})
    assert (_op_full(install, op), _session_full(install, sid)) == fixed


# --- 7. LO rule SQL == Python (base 2.5 / 5.9, v1r1 6) -------------------------------------------

_LO_STATES: Final = {"VERIFIED-R1": ("VERIFIED", "R1"), "FAILED-none": ("FAILED", None),
                     "UNRESOLVED-none": ("UNRESOLVED", None),
                     "UNRESOLVED-R1": ("UNRESOLVED", "R1")}
_LO_OBS: Final = (("BOOKED", "R1"), ("BOOKED", "R2"), ("CONFLICT", None), ("REJECTED", None),
                  ("UNKNOWN", None))
_LO_INPUTS: Final = [(s, k, r) for s in _LO_STATES for k, r in _LO_OBS]


@pytest.mark.parametrize(("state", "kind", "ref"), _LO_INPUTS,
                         ids=[f"{s}-{k}-{r or 'none'}" for s, k, r in _LO_INPUTS])
def test_vb1_cp6_lo_rule_sql_equals_python(install: v.VB1Install, state: str, kind: str,
                                           ref: str | None) -> None:
    """CP6 LO-SQL=PY-<input> (base 2.5 'a supplemental row checks all 20 reachable inputs
    against late_rule', 5.9): an owner-constructed terminal op (state, stored ref) receives the
    observation through the REAL LR (origin worker w1; terminal -> the stored bytes), is claimed
    by the REAL LP-claim (null target) and finished by the REAL LP-finish (attempt 1,
    evidence NOT_RUN). Disposition and the new item set equal haloflow.m05.vb_booking.late_rule
    (the CP1 pure rule; refs R1/R2 as in test_vb1_units); op and session rows unchanged."""
    from haloflow.m05.vb_booking import ObsKind, OpTerminal, late_rule

    op_state, stored = _LO_STATES[state]
    sid, op = _own_terminal(install, op_state, stored)
    fixed = (_op_full(install, op), _session_full(install, sid))
    stored_json = v.stored_response(install, op)
    t0 = NOW + timedelta(minutes=1)
    out = w.assert_success(v.gw(install, "late_receive", {
        "clinic_id": A, "session_id": sid, "op_id": op, "worker_id": "w1", "kind": kind,
        "appointment_ref": ref, "now": w.iso(t0)}))
    assert out == {"terminal": True, "response_json": stored_json}, out
    (o,) = _obs(install, op)
    at = t0 + timedelta(seconds=1)
    claimed = w.assert_success(v.gw(install, "late_claim", {
        "clinic_id": A, "now": w.iso(at), "obs_id": None, "worker_id": "s1"}))
    assert claimed.get("claimed") is True, claimed
    assert (claimed.get("obs_id"), claimed.get("kind"), claimed.get("appointment_ref"),
            claimed.get("op_id")) == (o["obs_id"], kind, ref, op), claimed
    w.assert_success(v.gw(install, "late_finish", {
        "clinic_id": A, "now": w.iso(at), "obs_id": o["obs_id"], "worker_id": "s1",
        "attempt": 1, "evidence": "NOT_RUN"}))
    want = late_rule(OpTerminal(op_state), stored, ObsKind(kind), ref, op)
    o = _one_obs(install, o["obs_id"])
    assert (o["status"], o["disposition"], o["evidence"], o["processed_at"], o["attempts"],
            o["lease_owner"]) == ("PROCESSED", want.disposition.value, "NOT_RUN", at, 1, "s1"), \
        (want, o)
    items = {(want.item_reason, want.discriminator)} if want.item_reason else set()
    v.assert_items(install, sid, items)
    assert (_op_full(install, op), _session_full(install, sid)) == fixed


# --- 8. sweep bounds and faults (v1r1 4.3, v1r2 4); SW abandon predicate (v1r2 4 W2) ------------


def _sweeper(install: v.VB1Install, sim: Any, clock: v.FakeClock, p: v.Pauses | None = None,
             hook: Hook | None = None) -> tuple[Any, _GwTap]:
    sw = v.sweepers(install, sim, clock, "s1", p)
    return sw, _tap(sw, hook)


def test_vb1_cp6_sweep_late_continues_after_item_fault(install: v.VB1Install, sim: Any,
                                                       clock: v.FakeClock) -> None:
    """CP6 SW-LATE-FAULT (v1r1 4.3: 'an item fault at finish -> rolled back ... the pass
    continues with the next claim'; T59): two PENDING observations on one UNRESOLVED op; the
    older is BOOKED (LO3, needs an item; the item seam faults), the newer UNKNOWN (LO7, no
    item). One pass: returns 1 (committed PROCESSED count); the faulted one stays PENDING with
    the attempts and lease of its claim (s1, now + 30 s) and no item; the next is PROCESSED."""
    sid, op = _own_terminal(install, "UNRESOLVED", None)
    o1 = _own_obs(install, sid, op, "BOOKED", "APPT-SW-1", NOW - timedelta(minutes=10))
    o2 = _own_obs(install, sid, op, "UNKNOWN", None, NOW - timedelta(minutes=9))
    v.set_hook(install, GW_LF, 1)
    sw, _t = _sweeper(install, sim, clock)
    assert run(sw.sweep_late()) == 1
    a, b = _one_obs(install, o1), _one_obs(install, o2)
    assert (a["status"], a["attempts"], a["lease_owner"], a["lease_until"]) == (
        "PENDING", 1, "s1", NOW + timedelta(seconds=30)), a
    assert (b["status"], b["disposition"]) == ("PROCESSED", "NO_INFO"), b
    v.assert_items(install, sid, set())


@pytest.mark.parametrize("at", ["lease_check", "finish"])
def test_vb1_cp6_sweep_late_continues_after_p0003(install: v.VB1Install, sim: Any,
                                                  clock: v.FakeClock, at: str) -> None:
    """CP6 SW-LATE-STALE-<at> (v1r1 4.3: 'P0003 at the lease check or finish -> skip this
    observation, with no read after a stale check ... the pass continues'): at the first claim's
    pause (late_between_claim_and_finish for lease_check, late_before_finish for finish) an
    owner seam gives the claimed BOOKED observation's lease to s9. The pass skips it (no
    evidence read after a stale lease check; one read when the finish is stale), continues,
    processes the next (UNKNOWN) and returns 1; the skipped one stays PENDING, s9's, no item."""
    sid, op = _own_terminal(install, "UNRESOLVED", None)
    o1 = _own_obs(install, sid, op, "BOOKED", "APPT-SW-1", NOW - timedelta(minutes=10))
    o2 = _own_obs(install, sid, op, "UNKNOWN", None, NOW - timedelta(minutes=9))
    point = "late_between_claim_and_finish" if at == "lease_check" else "late_before_finish"
    stolen: list[Any] = []

    def steal() -> None:
        # only while the BOOKED observation is the one s1 has just claimed (claim order free)
        if not stolen:
            stolen.extend(_owner(install, "UPDATE {schema}.m05_vb_late_observations SET"
                                 " lease_owner = 's9' WHERE obs_id = %s AND lease_owner = 's1'"
                                 " AND status = 'PENDING' RETURNING obs_id", (o1,)))

    p = v.Pauses()
    p.on(point, steal)
    sw, tap = _sweeper(install, sim, clock, p)
    assert run(sw.sweep_late()) == 1
    assert len(stolen) == 1, "the seam never ran on the claimed BOOKED observation"
    a, b = _one_obs(install, o1), _one_obs(install, o2)
    assert (a["status"], a["attempts"], a["lease_owner"]) == ("PENDING", 1, "s9"), a
    assert (b["status"], b["disposition"]) == ("PROCESSED", "NO_INFO"), b
    assert sim.calls["get_appointment"] == (0 if at == "lease_check" else 1), dict(sim.calls)
    assert tap.counts[GW_LC] >= 2, tap.names()
    v.assert_items(install, sid, set())


def test_vb1_cp6_sweep_late_claim_error_ends_the_pass(install: v.VB1Install, sim: Any,
                                                      clock: v.FakeClock) -> None:
    """CP6 SW-LATE-CLAIMERR (v1r1 4.3: 'A claim error ... -> end the pass'): two eligible
    observations (UNKNOWN, CONFLICT: no items); a tap fails the SECOND LP-claim (nothing
    forwarded). Returns 1; no further claim; the second observation is untouched (attempts 0,
    no lease)."""
    sid, op = _own_terminal(install, "UNRESOLVED", None)
    o1 = _own_obs(install, sid, op, "UNKNOWN", None, NOW - timedelta(minutes=10))
    o2 = _own_obs(install, sid, op, "CONFLICT", None, NOW - timedelta(minutes=9))
    sw, tap = _sweeper(install, sim, clock, hook=_fail(GW_LC, nth=2))
    assert run(sw.sweep_late()) == 1
    assert (tap.counts[GW_LC], tap.counts[GW_LF]) == (2, 1), tap.names()
    assert _one_obs(install, o1)["status"] == "PROCESSED"
    b = _one_obs(install, o2)
    assert (b["status"], b["attempts"], b["lease_owner"]) == ("PENDING", 0, None), b


def test_vb1_cp6_sweep_late_other_finish_error_ends_the_pass(install: v.VB1Install, sim: Any,
                                                             clock: v.FakeClock) -> None:
    """CP6 SW-LATE-FINERR (v1r1 4.3: 'any other finish error -> end the pass'): a tap fails the
    first LP-finish with a connection loss (not P0003, not the item fault). Returns 0; no
    further claim; the claimed one keeps its claim (attempts 1, s1), the other is untouched."""
    sid, op = _own_terminal(install, "UNRESOLVED", None)
    o1 = _own_obs(install, sid, op, "UNKNOWN", None, NOW - timedelta(minutes=10))
    o2 = _own_obs(install, sid, op, "CONFLICT", None, NOW - timedelta(minutes=9))
    sw, tap = _sweeper(install, sim, clock, hook=_fail(GW_LF, nth=1))
    assert run(sw.sweep_late()) == 0
    assert (tap.counts[GW_LC], tap.counts[GW_LF]) == (1, 1), tap.names()
    a, b = _one_obs(install, o1), _one_obs(install, o2)
    assert (a["status"], a["attempts"], a["lease_owner"]) == ("PENDING", 1, "s1"), a
    assert (b["status"], b["attempts"], b["lease_owner"]) == ("PENDING", 0, None), b


def test_vb1_cp6_health_gauge_is_last_claim_aged_pending(install: v.VB1Install, sim: Any,
                                                         clock: v.FakeClock) -> None:
    """CP6 SW-LATE-GAUGE (v1r1 4.3: 'a gauge: the aged_pending of the last LP-claim call in the
    last pass'; base 2.3: received_at < now - 15 min, strictly): A UNKNOWN 30 min old (LO7,
    processed), B BOOKED 20 min old and C BOOKED exactly 15 min old (both fault: item seam). The
    claims see aged_pending 2 (A, B), then 1 (B; C is not aged at exactly 15 min); the gauge
    equals the LAST claim's value, 1, not the first (2)."""
    from haloflow.m05.vb_booking import LATE_PENDING_AGED_METRIC

    sid, op = _own_terminal(install, "UNRESOLVED", None)
    _own_obs(install, sid, op, "UNKNOWN", None, NOW - timedelta(minutes=30))
    _own_obs(install, sid, op, "BOOKED", "APPT-SW-B", NOW - timedelta(minutes=20))
    _own_obs(install, sid, op, "BOOKED", "APPT-SW-C", NOW - timedelta(minutes=15))
    v.set_hook(install, GW_LF, 1)
    sw, tap = _sweeper(install, sim, clock)

    async def go() -> tuple[int, int]:
        done = await sw.sweep_late()
        return done, (await sw.health_metrics())[LATE_PENDING_AGED_METRIC]

    done, gauge = run(go())
    aged = [c.result.get("aged_pending") for c in tap.log
            if c.gateway == GW_LC and isinstance(c.result, dict)]
    assert done == 1, done
    assert aged and aged[0] == 2 and aged[-1] == 1, aged
    assert gauge == aged[-1] == 1, (gauge, aged)


def _assert_abandoned(inst: v.VB1Install, sid: str, before: dict[str, Any],
                      at: datetime) -> None:
    after = _session_full(inst, sid)
    assert (after["status"], after["outcome_mode"], after["active_op_id"]) == (
        "ABANDONED", "SIMULATED", None), after
    assert _parse(after["finalized_at"]) == at, after
    for key in ("failures", "end_requested", "handoff_reasons", "handoff_done"):
        assert after[key] == before[key], key
    assert v.items(inst, sid) == set()


def test_vb1_cp6_sweep_abandon_returns_committed_count(install: v.VB1Install, sim: Any,
                                                       clock: v.FakeClock) -> None:
    """CP6 SW-ABANDON-COUNT (v1r1 4.3: 'sweep_abandon() returns the number of sessions whose
    ABANDONED committed'): two eligible idle sessions (VERIFIED and OPEN, 40 min idle) are
    ABANDONED (SIMULATED, finalized_at = now, failures / end request / reasons kept, no item);
    an idle VERIFIED session with a pending reason and a 29-min-idle one are unchanged.
    Returns 2."""
    now = clock.now
    a = _own_session(install, "VERIFIED", now - timedelta(minutes=40))
    b = _own_session(install, "OPEN", now - timedelta(minutes=40))
    c = _own_session(install, "VERIFIED", now - timedelta(minutes=40), ("staff_request",))
    d = _own_session(install, "VERIFIED", now - timedelta(minutes=29))
    before = {s: _session_full(install, s) for s in (a, b, c, d)}
    sw, _t = _sweeper(install, sim, clock)
    assert run(sw.sweep_abandon()) == 2
    for s in (a, b):
        _assert_abandoned(install, s, before[s], now)
    for s in (c, d):
        assert _session_full(install, s) == before[s]


def test_vb1_cp6_sweep_abandon_gateway_error_ends_the_pass(install: v.VB1Install, sim: Any,
                                                           clock: v.FakeClock) -> None:
    """CP6 SW-ABANDON-ERR (v1r1 4.3: 'A gateway error ends the pass; the candidate stays
    eligible for the next pass'): two idle sessions; a tap fails the SECOND SW abandon call.
    Returns 1, no further call, exactly one ABANDONED and the other unchanged; the next pass
    (no fault) abandons it and returns 1."""
    now = clock.now
    a = _own_session(install, "VERIFIED", now - timedelta(minutes=40))
    b = _own_session(install, "VERIFIED", now - timedelta(minutes=41))
    before = {s: _session_full(install, s) for s in (a, b)}
    sw, tap = _sweeper(install, sim, clock, hook=_fail(GW_SA, nth=2))
    assert run(sw.sweep_abandon()) == 1
    assert tap.counts[GW_SA] == 2, tap.names()
    status = {s: _session_full(install, s)["status"] for s in (a, b)}
    assert sorted(status.values()) == ["ABANDONED", "VERIFIED"], status
    tap.hook = None
    assert run(sw.sweep_abandon()) == 1
    for s in (a, b):
        _assert_abandoned(install, s, before[s], now)


#: case -> (status, idle, reasons, done, abandoned)
_ABANDON: Final[dict[str, tuple[str, timedelta, tuple[str, ...], tuple[str, ...], bool]]] = {
    "idle_with_pending_reason": ("VERIFIED", timedelta(minutes=40), ("staff_request",), (),
                                 False),
    "idle_reason_done": ("VERIFIED", timedelta(minutes=40), ("staff_request",),
                         ("staff_request",), True),
    "idle_without_reason": ("VERIFIED", timedelta(minutes=40), (), (), True),
    "open_idle": ("OPEN", timedelta(minutes=40), (), (), True),
    "exactly_30_min": ("VERIFIED", timedelta(minutes=30), (), (), False),
    "30_min_plus_1s": ("VERIFIED", timedelta(minutes=30, seconds=1), (), (), True),
}


@pytest.mark.parametrize("case", list(_ABANDON))
def test_vb1_cp6_sw_abandon_isolated_predicate(install: v.VB1Install, case: str) -> None:
    """CP6 SW-ABANDON-PRED-<case> (base 2.6, 5.7; v1r2 4 W2 'a separate isolated predicate row';
    Codex v1r1: W2's pending-reason control must not be masked): an owner-built session, no
    concurrency, the real SW abandon gateway with an explicit target. Pending reason (reasons
    minus done non-empty) -> not abandoned, nothing changes; reasons all done -> abandoned;
    exactly 30 min idle -> not abandoned (strict); 30 min + 1 s -> abandoned; OPEN idle ->
    abandoned. Result {"abandoned": false} or {"abandoned": true, "session_id": <id>}."""
    status, idle, reasons, done, abandoned = _ABANDON[case]
    sid = _own_session(install, status, NOW - idle, reasons, done)
    before, snap = _session_full(install, sid), _snap(install)
    value = w.assert_success(v.gw(install, "sweep_abandon", {
        "clinic_id": A, "now": w.iso(NOW), "session_id": sid, "worker_id": "s1", "attempt": 1}))
    assert value.get("abandoned") is abandoned, value
    if abandoned:
        assert value.get("session_id") == sid, value
        _assert_abandoned(install, sid, before, NOW)
    else:
        assert _snap(install) == snap


# --- 9. DR1: R's defensive op re-check (v1r1 2.4; renamed DR1 in v1r2 4) -------------------------


class _OwnerHolder:
    """Owner-role connection in an explicit transaction holding one session row FOR UPDATE; it
    may then update the op (the disclosed setup seam) and commits on release."""

    def __init__(self, inst: v.VB1Install, sid: str) -> None:
        self.inst = inst
        self.conn = psycopg.connect(inst.ids.admin)
        self.conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(v.OWNER)))
        row = self.conn.execute("SELECT pg_backend_pid()").fetchone()
        assert row is not None
        self.pid = int(row[0])
        got = self.conn.execute(sql.SQL("SELECT 1 FROM {}.m05_vb_call_sessions WHERE"
                                        " session_id = %s FOR UPDATE").format(
                                            sql.Identifier(inst.schema)), (sid,)).fetchone()
        assert got is not None, sid

    def blocked(self) -> list[int]:
        with psycopg.connect(self.inst.ids.admin, autocommit=True) as probe:
            rows = probe.execute("SELECT pid FROM pg_stat_activity WHERE %s = ANY"
                                 " (pg_blocking_pids(pid))", (self.pid,)).fetchall()
        return [int(r[0]) for r in rows]

    def execute(self, statement: str, params: tuple[Any, ...]) -> None:
        self.conn.execute(statement.replace("{schema}", self.inst.schema).encode(), params)

    def commit(self) -> None:
        if not self.conn.closed:
            self.conn.commit()
            self.conn.close()

    def close(self) -> None:
        if not self.conn.closed:
            self.conn.rollback()
            self.conn.close()


@pytest.mark.parametrize("variant", ["renewed_while_waiting", "session_left_booking_while_waiting",
                                     "unchanged_control"])
def test_vb1_cp6_dr1_recover_claim_rechecks_after_locks(install: v.VB1Install, world: w.World,
                                                        variant: str) -> None:
    """CP6 DR1-<variant> (v1r1 2.4, renamed DR1 in v1r2 4). DEFENSIVE coverage, not a production
    reachability claim: every op mutator locks the session first, so this change is placed by an
    explicit OWNER SETUP SEAM. An owner connection holds the session of the world's expired
    INTENT op FOR UPDATE; recover_claim(explicit op) is started and must wait on it (bounded
    barrier, BARRIER-NOT-REACHED otherwise). renewed_while_waiting: the holder renews the op
    lease (lease_until = NOW + 30 s, owner w1) and commits -> R evaluates the predicate after
    its locks and returns claimed false, changing nothing. unchanged_control: the holder commits
    without a change -> claimed true, lease r1 until NOW + 30 s, state INTENT unchanged.
    session_left_booking_while_waiting (CP6 test addition c4, disclosed): the holder moves the
    session out of BOOKING (status VERIFIED, non-terminal; active_op_id NULL per I7) and
    commits while the
    op stays INTENT with its expired lease -> claimed false, nothing changed. The SESSION part
    of the post-lock predicate is the only thing that refuses it (the op re-check passes), so
    this variant discriminates removing the session predicate alone (mutant
    R-no-session-postlock), which W1 cannot: there the op re-check refuses as well."""
    me = world.clinics[A]
    sid, op = me.sessions["exp"], me.ops["exp"]
    cmd = w.command(world, GW_R, A)
    session_before = _session_full(install, sid)
    op_before = _op_full(install, op)

    async def go() -> dict[str, Any]:
        holder = _OwnerHolder(install, sid)
        task = asyncio.ensure_future(asyncio.to_thread(v.gw, install, "recover_claim", cmd))
        try:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + BARRIER_SECONDS
            while not task.done() and not await asyncio.to_thread(holder.blocked):
                if loop.time() >= deadline:
                    raise AssertionError("BARRIER-NOT-REACHED: recover_claim -> session holder")
                await asyncio.sleep(0.05)
            if task.done():
                w.assert_success(task.result())
                raise AssertionError("recover_claim did not wait on the held session")
            if variant == "renewed_while_waiting":
                holder.execute("UPDATE {schema}.m05_vb_operations SET lease_until = %s"
                               " WHERE op_id = %s", (NOW + timedelta(seconds=30), op))
            elif variant == "session_left_booking_while_waiting":
                holder.execute("UPDATE {schema}.m05_vb_call_sessions SET status ="
                               " 'VERIFIED', active_op_id = NULL WHERE session_id = %s",
                               (sid,))
            holder.commit()
            return w.assert_success(await _finish(task))
        finally:
            holder.close()
            await v.settle(task)

    value = run(go())
    row = _op_full(install, op)
    if variant == "renewed_while_waiting":
        assert value.get("claimed") is False and op not in json.dumps(value), value
        assert (row["state"], row["lease_owner"], _parse(row["lease_until"])) == (
            "INTENT", w.WORKER, NOW + timedelta(seconds=30)), row
    elif variant == "session_left_booking_while_waiting":
        assert value == {"claimed": False}, f"R claimed an op its session no longer books: {value}"
        assert row == op_before, row
        after = _session_full(install, sid)
        assert (after["status"], after["active_op_id"]) == ("VERIFIED", None), after
        assert {k: x for k, x in after.items() if k not in ("status", "active_op_id")} == {
            k: x for k, x in session_before.items() if k not in ("status", "active_op_id")}
        assert _obs(install, op) == []
        return
    else:
        assert value.get("claimed") is True, value
        assert (value.get("op_id"), value.get("session_id"), value.get("state")) == (
            op, sid, "INTENT"), value
        assert (row["state"], row["lease_owner"], _parse(row["lease_until"])) == (
            "INTENT", "r1", NOW + timedelta(seconds=30)), row
    assert _session_full(install, sid) == session_before
    assert _obs(install, op) == []
