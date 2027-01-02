"""VB1 CP7b units (no database): voice profile composition, voice budgets, EffectiveClock,
VoiceStop under the actual DrainCoordinator, the administrative OpSupervisor on the INSTALLED
psycopg driver seams, the retained-connection transfer rule and its operation-owned
serialisation, the driver capability refusal and the test-only seams. SYNTHETIC ONLY.

Design: claude_vb1-cp7b-design-v1r4-2026-12-11.md (ALIGNED, Codex 81e5e05f), sections 0 (D1),
2.3, 3.3, 3.4 and 8 (R2, R3 operations, R4). Every production name used here is listed in
the CP7b test API contract of the RED packet. Production modules are imported inside each row,
so an absent module fails that row (ABSENT_HELPER) and never the collection.
"""

from __future__ import annotations

import asyncio
import contextlib
import gc
import importlib
import time
import warnings
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

SRC = Path(__file__).resolve().parents[2] / "src" / "haloflow"


def _m(name: str) -> ModuleType:
    return importlib.import_module(f"haloflow.synthetic.{name}")


# ------------------------------------------------------------------------- D1 profile

def test_cp7b_u_profile_voice_registered() -> None:
    p = _m("profiles")
    assert p.VOICE == "voice"
    # vbc CP-H (plan v1r3 3.1 P1, additive; declared amendment): the set gains voice-vbc (254)
    # B11 FB-A (contract v1r4 section 6, additive; declared affected test): gains fb (260)
    assert p.PROFILES == ("default", "eligibility", "fax", "voice", "voice-vbc", "fb")
    assert p.TARGETS == {"default": 97, "eligibility": 135, "fax": 153, "voice": 238,
                         "voice-vbc": 254, "fb": 260}
    assert p.valid("voice") == "voice"
    assert p.has_eligibility("voice") is True
    assert p.schedulers("voice") == p.schedulers("eligibility")
    # genuinely fax-only branches stay exact
    assert p.has_eligibility("fax") is True and p.has_eligibility("default") is False


def test_cp7b_u_profile_voice_registry_and_catalog_composition() -> None:
    p = _m("profiles")
    comp = _m("composition")
    el = {f"include_el{n}": True for n in ("1", "2", "3a", "3b", "4", "5")}
    d3 = {f"include_d3{n}": True for n in ("a", "b", "c", "c2", "c3")}
    reg = p.registry("voice")
    want = comp.build_synthetic_registry(**el, **d3, include_hx1=True, include_vb1=True)
    assert reg.target_version == 238 == want.target_version
    assert reg.migration_ids == want.migration_ids
    cat = p.catalog("voice")
    want_cat = comp.build_synthetic_catalog(**el, **d3, include_vb1=True)
    assert sorted(cat.catalog.keys()) == sorted(want_cat.catalog.keys())
    # no FX unit in voice; fax unchanged
    assert p.registry("fax").target_version == 153
    fx = set(p.registry("fax").migration_ids) - set(p.registry("eligibility").migration_ids)
    assert fx and not fx & set(reg.migration_ids)


def test_cp7b_u_installed_profile_voice_module_target() -> None:
    mod = _m("installed_profile_voice")
    fax = _m("installed_profile_fax")
    assert isinstance(mod.PROFILE_ID, str) and len(mod.PROFILE_ID) == 64
    assert mod.PROFILE_ID != fax.PROFILE_ID
    for name in ("POINTS", "LABELS", "REPLACED", "COMPLETION", "SEALED_READY_DIGEST"):
        assert hasattr(mod, name), name


# ------------------------------------------------------------------------- budgets

def test_cp7b_u_budget_voice_defaults_46() -> None:
    lc = _m("lifecycle")
    cfg = lc.LifecycleConfig()
    assert cfg.voice_stop_timeout_s == 4
    assert cfg.t_total == 30
    total = cfg.t_total + 2 * cfg.eligibility_stop_timeout_s + 2 * cfg.voice_stop_timeout_s
    assert total == 46
    lc.check_voice_budget(cfg)                          # does not raise


def test_cp7b_u_budget_56s_custom_refused_for_voice_only() -> None:
    lc = _m("lifecycle")
    errors = _m("errors")
    cfg = lc.LifecycleConfig(t_lease=23)                # t_total 48; eligibility total 56
    assert cfg.t_total + 2 * cfg.eligibility_stop_timeout_s == 56   # accepted elsewhere
    with pytest.raises(errors.SyntheticRefused) as e:
        lc.check_voice_budget(cfg)                      # 56 + 8 = 64 > 60
    assert e.value.code == "BUDGET_TOTAL_EXCEEDED"


def test_cp7b_u_budget_voice_pool_floor() -> None:
    lc = _m("lifecycle")
    errors = _m("errors")
    adm = _m("vb_admin")
    assert (adm.ADMIN_OP_S, adm.FENCE_S, adm.TAINT_READ_S) == (2, 1, 1)
    lc.check_voice_budget(lc.LifecycleConfig(t_pool=adm.ADMIN_OP_S + 2))
    with pytest.raises(errors.SyntheticRefused) as e:
        lc.check_voice_budget(lc.LifecycleConfig(t_pool=adm.ADMIN_OP_S + 1))
    assert e.value.code == "BUDGET_INVALID"


@pytest.mark.parametrize("bad", [0, -1, 11, True])
def test_cp7b_u_budget_voice_stop_timeout_bounds(bad: Any) -> None:
    lc = _m("lifecycle")
    errors = _m("errors")
    with pytest.raises(errors.SyntheticRefused):
        lc.LifecycleConfig(voice_stop_timeout_s=bad)


# ------------------------------------------------------------------------- R4 clock

def test_cp7b_u_effective_clock_floor_and_monotone() -> None:
    rt = _m("vb_runtime")
    t0 = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
    now = [t0]
    floor = t0 + timedelta(seconds=3)                   # a 3 s backward base
    clock = rt.EffectiveClock(lambda: now[0], floor)
    assert clock() == floor                             # never below the floor
    now[0] = t0 + timedelta(seconds=1)
    assert clock() == floor
    now[0] = t0 + timedelta(seconds=10)
    assert clock() == t0 + timedelta(seconds=10)
    now[0] = t0 + timedelta(seconds=5)                  # base goes back: no regression
    assert clock() == t0 + timedelta(seconds=10)
    bumped = clock.bump(t0 + timedelta(seconds=20))
    assert bumped == t0 + timedelta(seconds=20)
    assert clock() == bumped
    assert clock.bump(t0) == bumped                     # bump never moves backwards


# ------------------------------------------------------------------------- R2 VoiceStop

async def _worker(kind: str, stop: asyncio.Event, log: list[str]) -> None:
    if kind == "responsive":
        await stop.wait()
        log.append("exit")
        return
    if kind == "slow":                                  # needs the cancel stage
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            log.append("cancelled")
            raise


def _coordinator(lc: ModuleType, vs: Callable[[], Any], budget: float, rc: list[Any]) -> Any:
    def fatal(*args: Any) -> None:
        rc.append(args)

    return lc.DrainCoordinator(steps=lambda: [], producers=lambda: [("voice", vs, budget)],
                               gate=lc.TerminalGate(fatal), config=lc.LifecycleConfig())


@pytest.mark.parametrize("n", [0, 1, 2, 3, 4])
def test_cp7b_u_voicestop_actual_coordinator_n_tasks(n: int) -> None:
    lc = _m("lifecycle")
    rt = _m("vb_runtime")

    async def main() -> None:
        stop = asyncio.Event()
        log: list[str] = []
        tasks = [asyncio.create_task(_worker("responsive", stop, log)) for _ in range(n)]
        vs = rt.VoiceStop(stop, lambda: list(tasks), 0.4)
        fatal: list[Any] = []
        coord = _coordinator(lc, vs, 0.4, fatal)
        coord.request_stop("TEST")
        res = await coord.wait()
        assert res.disposition == "drained", res
        assert fatal == []
        assert stop.is_set()
        assert all(t.done() for t in tasks)
        assert log == ["exit"] * n
        orphans = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        assert orphans == []

    asyncio.run(main())


def test_cp7b_u_voicestop_empty_set_returns_without_wait() -> None:
    """Mutant: the empty-set guard removed -> asyncio.wait([]) raises ValueError."""
    rt = _m("vb_runtime")

    async def main() -> None:
        stop = asyncio.Event()
        vs = rt.VoiceStop(stop, lambda: [], 4)
        t0 = time.monotonic()
        await vs()
        assert stop.is_set()
        assert time.monotonic() - t0 < 0.1

    asyncio.run(main())


def test_cp7b_u_voicestop_cancel_stage_and_retry_joins_same_tasks() -> None:
    """Early wrapper cancel: children are cancelled and the retry joins the SAME tasks
    without re-running the grace. Each child ignores `stop`, absorbs its first cancel and
    exits on the second, so: mutant "child-cancel removed" leaves no cancel in the log after
    the wrapper cancel; mutant "retry re-runs the grace" waits 0.5 B (0.5 s) before its
    cancel stage and fails the < 0.3 s bound."""
    rt = _m("vb_runtime")

    async def main() -> None:
        stop = asyncio.Event()
        log: list[str] = []

        async def two_cancels() -> None:
            seen = 0
            while True:
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    seen += 1
                    log.append(f"cancel{seen}")
                    if seen == 2:
                        raise

        tasks = [asyncio.create_task(two_cancels()) for _ in range(2)]
        owned: list[asyncio.Task[Any]] = list(tasks)
        try:
            await asyncio.sleep(0)
            vs = rt.VoiceStop(stop, lambda: list(tasks), 1.0)
            wrapper = asyncio.create_task(vs())
            owned.append(wrapper)
            await asyncio.sleep(0.05)                  # inside the grace wait
            wrapper.cancel()
            with pytest.raises(asyncio.CancelledError):
                await wrapper
            await asyncio.sleep(0)
            assert sorted(log) == ["cancel1", "cancel1"]   # the wrapper cancelled its children
            assert not any(t.done() for t in tasks)
            t0 = time.monotonic()
            await vs()                                  # retry: no grace, same tasks
            assert time.monotonic() - t0 < 0.3
            assert all(t.done() for t in tasks)
            assert sorted(log) == ["cancel1", "cancel1", "cancel2", "cancel2"]
        finally:
            # Delta-2 C: bounded test cleanup AFTER every observation above (a no-op when they
            # passed). It never supplies a cancel before the assertion that detects a missing
            # one; it only ends whatever is left (each child exits on its second cancel), so a
            # failing row reports its assertion instead of hanging asyncio.run teardown.
            for _ in range(3):
                left = [t for t in owned if not t.done()]
                if not left:
                    break
                for t in left:
                    t.cancel()
                await asyncio.wait(left, timeout=1.0)

    asyncio.run(main())


def test_cp7b_u_voicestop_resistant_child_raises_incomplete() -> None:
    """Mutant: `return False` instead of raising VoiceStopIncomplete."""
    rt = _m("vb_runtime")

    async def main() -> None:
        stop = asyncio.Event()
        escape = asyncio.Event()
        log: list[str] = []

        async def resistant() -> None:
            while not escape.is_set():
                try:
                    await asyncio.sleep(3600)
                except asyncio.CancelledError:
                    log.append("resisted")

        task = asyncio.create_task(resistant())
        await asyncio.sleep(0)
        vs = rt.VoiceStop(stop, lambda: [task], 0.2)
        with pytest.raises(rt.VoiceStopIncomplete):
            await vs()
        with pytest.raises(rt.VoiceStopIncomplete):
            await vs()                                  # the retry joins the same task
        assert "resisted" in log and not task.done()
        escape.set()
        task.cancel()
        await asyncio.wait({task}, timeout=1)
        assert task.done()

    asyncio.run(main())


def test_cp7b_u_voicestop_resistant_child_terminal_under_coordinator() -> None:
    lc = _m("lifecycle")
    rt = _m("vb_runtime")

    async def main() -> Any:
        stop = asyncio.Event()
        escape = asyncio.Event()

        async def resistant() -> None:
            while not escape.is_set():
                with contextlib.suppress(asyncio.CancelledError):
                    await asyncio.sleep(3600)

        task = asyncio.create_task(resistant())
        vs = rt.VoiceStop(stop, lambda: [task], 0.2)
        fatal: list[Any] = []
        coord = _coordinator(lc, vs, 0.2, fatal)
        coord.request_stop("TEST")
        res = await coord.wait()
        escape.set()
        task.cancel()
        await asyncio.wait({task}, timeout=1)
        return res, fatal

    res, fatal = asyncio.run(main())
    assert res.disposition == "terminal"
    assert fatal and fatal[0][1] == "RUNTIME_STOP_FAILED"


def test_cp7b_u_loop_cadence_timeout_is_not_a_crash_and_worker_death_reported() -> None:
    rt = _m("vb_runtime")

    async def main() -> None:
        stop = asyncio.Event()
        steps: list[int] = []
        reasons: list[str] = []

        async def step() -> None:
            steps.append(1)

        task = asyncio.create_task(rt.run_loop("recover", step, 0.02, stop, reasons.append))
        await asyncio.sleep(0.1)
        assert len(steps) >= 3 and not task.done() and reasons == []
        stop.set()
        await asyncio.wait_for(task, 1)
        assert reasons == []

        stop2 = asyncio.Event()

        async def boom() -> None:
            raise RuntimeError("x")

        task2 = asyncio.create_task(rt.run_loop("late", boom, 0.02, stop2, reasons.append))
        await asyncio.sleep(0.08)
        assert not task2.done() and reasons == []       # a step Exception is caught
        task2.cancel()                                  # dies while stop is unset
        with pytest.raises(asyncio.CancelledError):
            await task2
        assert reasons == ["VOICE_WORKER_FAILED"]

    asyncio.run(main())


# ------------------------------------------------------------------------- R3 supervisor

def _driver_seam(cancel_delay: float, hold: asyncio.Event | None = None) -> Any:
    """Codex's seams on the INSTALLED AsyncConnection.wait (connection_async.py:516-550)."""
    from psycopg import connection_async as ca

    calls: list[tuple[str, Any]] = []

    async def fake_wait(*args: Any, **kwargs: Any) -> None:
        calls.append(("wait", kwargs.get("timeout")))
        if len(calls) == 1:
            await asyncio.Event().wait()
        if hold is not None:
            await hold.wait()

    async def delayed_cancel(*, timeout: float) -> None:
        calls.append(("cancel", timeout))
        await asyncio.sleep(cancel_delay)

    fake = SimpleNamespace(pgconn=SimpleNamespace(socket=-1, transaction_status=ca.ACTIVE),
                           _try_cancel=delayed_cancel)
    return ca, fake, fake_wait, calls


@pytest.mark.parametrize("variant", ["delayed_cancel", "held_result"])
def test_cp7b_u_supervisor_driver_discriminators(variant: str) -> None:
    adm = _m("vb_admin")

    async def main() -> None:
        hold = asyncio.Event() if variant == "held_result" else None
        ca, fake, fake_wait, calls = _driver_seam(0.3 if hold is None else 0.0, hold)
        sup = adm.OpSupervisor()
        with patch.object(ca.waiting, "wait_async", fake_wait):
            async def body(op: Any) -> None:
                await ca.AsyncConnection.wait(fake, None)

            t0 = time.monotonic()
            with pytest.raises(adm.AdminDeadline):
                await sup.run("rotate", body, 0.05)
            assert time.monotonic() - t0 < 0.12        # caller regains control at budget
            assert len(sup.pending) == 1
            await asyncio.sleep(0.02)
            assert ("cancel", 5.0) in calls             # the driver's own cancel path ran
            if hold is not None:
                assert await sup.join(0.1) is False     # survives a failed quiesce
                assert len(sup.pending) == 1
                hold.set()
            assert await sup.join(1.0) is True
            assert sup.pending == set()

    asyncio.run(main())


def test_cp7b_u_supervisor_control_timeout_at_alone_overruns() -> None:
    """Control for mutant `timeout_at instead of the supervisor`: the bare driver path
    overruns the budget, so the row above discriminates."""
    async def main() -> float:
        ca, fake, fake_wait, _ = _driver_seam(0.15)
        with patch.object(ca.waiting, "wait_async", fake_wait):
            t0 = time.monotonic()
            with pytest.raises(TimeoutError):
                async with asyncio.timeout(0.02):
                    await ca.AsyncConnection.wait(fake, None)
            return time.monotonic() - t0

    assert asyncio.run(main()) > 0.12


def test_cp7b_u_supervisor_abandoned_exception_retrieved_class_name_only(
        caplog: pytest.LogCaptureFixture) -> None:
    """Mutant: the done-callback discards without retrieving."""
    adm = _m("vb_admin")
    secret = "tok-SECRET-should-never-appear"
    handler_calls: list[dict[str, Any]] = []

    async def main() -> None:
        asyncio.get_running_loop().set_exception_handler(lambda _l, c: handler_calls.append(c))
        sup = adm.OpSupervisor()

        async def body(op: Any) -> None:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await asyncio.sleep(0.01)
                raise RuntimeError(secret) from None

        with pytest.raises(adm.AdminDeadline):
            await sup.run("revoke", body, 0.02)
        assert await sup.join(1.0) is True
        assert sup.errors == ["RuntimeError"]

    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        asyncio.run(main())
        gc.collect()
    assert handler_calls == []
    assert not [x for x in w if "never retrieved" in str(x.message)]
    assert secret not in caplog.text
    assert "Traceback" not in caplog.text


def test_cp7b_u_supervisor_caller_cancel_abandons_and_reraises() -> None:
    adm = _m("vb_admin")

    async def main() -> None:
        sup = adm.OpSupervisor()
        seen: list[Any] = []
        release = asyncio.Event()

        async def body(op: Any) -> None:
            seen.append(op)
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await release.wait()
                raise

        caller = asyncio.create_task(sup.run("kv", body, 5))
        await asyncio.sleep(0.02)
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller
        assert seen[0].abandoned is True
        assert len(sup.pending) == 1                    # owned until it really ends
        release.set()
        assert await sup.join(1.0) is True

    asyncio.run(main())


# ------------------------------------------------------------------------- transfer rule

class _FakeConn:
    def __init__(self) -> None:
        self.closed = False
        self.uses = 0

    async def close(self) -> None:
        self.closed = True


def test_cp7b_u_transfer_late_acquisition_closed_not_adopted() -> None:
    """Mutant: the abandoned check removed from the transfer."""
    adm = _m("vb_admin")

    async def main() -> None:
        sup = adm.OpSupervisor()
        conn = _FakeConn()

        async def connect(op: Any) -> _FakeConn:
            # The deadline cancels this body (design 3.4: T.cancel()); a connect that completes
            # anyway still returns the connection, which the transfer must close because
            # op.abandoned is set.
            try:
                await asyncio.sleep(0.1)
            except asyncio.CancelledError:
                await asyncio.sleep(0.1)
            return conn

        with pytest.raises(adm.AdminDeadline):
            await adm.acquire(sup, "kv", connect, 0.02, kind="kv")
        assert await sup.join(1.0) is True
        assert conn.closed is True

        conn2 = _FakeConn()

        async def connect2(op: Any) -> _FakeConn:
            return conn2

        kept = await adm.acquire(sup, "kv", connect2, 1.0, kind="kv")
        assert kept.conn is conn2 and conn2.closed is False
        assert await sup.join(0.1) is True
        assert conn2.closed is False                   # not closed at context exit

    asyncio.run(main())


def test_cp7b_u_transfer_caller_cancel_during_connect_closes() -> None:
    adm = _m("vb_admin")

    async def main() -> None:
        sup = adm.OpSupervisor()
        conn = _FakeConn()
        gate = asyncio.Event()

        async def connect(op: Any) -> _FakeConn:
            while not gate.is_set():                    # absorbs the cancel, then completes
                with contextlib.suppress(asyncio.CancelledError):
                    await gate.wait()
            return conn

        caller = asyncio.create_task(adm.acquire(sup, "taint", connect, 5, kind="taint"))
        await asyncio.sleep(0.02)
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller
        gate.set()
        assert await sup.join(1.0) is True
        assert conn.closed is True

    asyncio.run(main())


def test_cp7b_u_retained_active_use_cancel_held_tail_then_queued_use() -> None:
    """Codex 81e5e05f: cancel the CALLER of an ACTIVE retained use whose cancellation tail is
    held, queue a second use, then drain. Serialisation is owned by the OPERATION task for its
    whole life: while the first operation's tail is held the queued body must not run; it runs
    only after the first operation has really ended. A caller cancel abandons the operation but
    does not poison the connection (design 3.4: only a missed use deadline poisons), so the
    queued use then runs normally. Mutant: a caller-owned lock (released when the cancelled
    caller unwinds) runs "second" while the tail is held."""
    adm = _m("vb_admin")

    async def main() -> None:
        sup = adm.OpSupervisor()
        conn = _FakeConn()

        async def connect(op: Any) -> _FakeConn:
            return conn

        kv = await adm.acquire(sup, "kv", connect, 1, kind="kv")
        tail = asyncio.Event()
        started = asyncio.Event()
        in_session: list[str] = []

        async def first(c: Any, op: Any) -> bool:
            in_session.append("first-start")
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await tail.wait()                       # the held cancellation tail
                in_session.append("first-end")
                raise
            return True

        async def second(c: Any, op: Any) -> bool:
            in_session.append("second")
            return True

        caller = asyncio.create_task(kv.use("fence", first, 5))
        await asyncio.wait_for(started.wait(), 1)
        (first_op,) = tuple(sup.pending)                # captured: the only operation so far
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller                                # the caller unwinds at once
        assert kv.poisoned is False
        q = asyncio.create_task(kv.use("fence", second, 5))
        await asyncio.sleep(0.1)
        assert in_session == ["first-start"]            # second has not touched the session
        assert not q.done()
        assert first_op in sup.pending and not first_op.done()   # the first op still owned
        tail.set()
        assert await asyncio.wait_for(q, 1) is True
        assert in_session == ["first-start", "first-end", "second"]
        assert await sup.join(1.0) is True
        assert conn.closed is False

    asyncio.run(main())


@pytest.mark.parametrize("kind,op", [("kv", "fence"), ("taint", "taint_read")])
def test_cp7b_u_retained_queued_deadline_from_call_entry_behind_abandoned_use(
        kind: str, op: str) -> None:
    """Codex 85951b50 R4: an active use whose caller was cancelled (not poisoned) holds its
    tail far beyond the queued call's budget. The queued call must fail at its own budget
    measured from CALL ENTRY, without the first tail being released, without running its body,
    and poison the connection; the first operation stays owned. Mutant: the timeout started
    only after the lock is acquired -> the queued call waits for the tail and misses the bound."""
    adm = _m("vb_admin")

    async def main() -> None:
        sup = adm.OpSupervisor()
        conn = _FakeConn()

        async def connect(o: Any) -> _FakeConn:
            return conn

        rc = await adm.acquire(sup, kind, connect, 1, kind=kind)
        tail = asyncio.Event()
        started = asyncio.Event()
        ran: list[str] = []

        async def first(c: Any, o: Any) -> bool:
            ran.append("first")
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await tail.wait()                       # held far beyond the queued budget
                raise
            return True

        async def queued(c: Any, o: Any) -> bool:
            ran.append("queued")
            return True

        caller = asyncio.create_task(rc.use(op, first, 30))
        await asyncio.wait_for(started.wait(), 1)
        (first_op,) = tuple(sup.pending)                # captured: the only operation so far
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller
        assert rc.poisoned is False                     # a caller cancel alone never poisons
        try:
            t0 = time.monotonic()
            # bounded: a timeout-after-lock mutant fails here (TimeoutError) instead of hanging
            with pytest.raises(adm.AdminDeadline):
                await asyncio.wait_for(rc.use(op, queued, 0.2), 2.0)
            elapsed = time.monotonic() - t0
            assert elapsed < 0.2 + 0.15, elapsed        # bounded from call entry
            assert not tail.is_set()                    # the first tail was never released
            assert ran == ["first"]                     # the queued body never ran
            assert rc.poisoned is True
            assert first_op in sup.pending and not first_op.done()   # first op still owned
            assert conn.closed is False                 # kv: until lease; taint: after use
        finally:
            tail.set()                                  # unconditional bounded cleanup
            joined = await sup.join(1.0)
        assert joined is True
        assert conn.closed is (kind == "taint")

    asyncio.run(main())


def test_cp7b_u_retained_mutant_timeout_after_lock_discriminated() -> None:
    """Control: a model that starts the queued call's timeout only after acquiring the
    operation-owned lock waits for the held tail and overruns the 0.35 s bound asserted by the
    row above."""
    async def main() -> float:
        lock = asyncio.Lock()
        tail = asyncio.Event()

        async def first() -> None:
            async with lock:
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    await tail.wait()
                    raise

        t1 = asyncio.create_task(first())
        await asyncio.sleep(0.01)
        t1.cancel()                                     # caller-abandoned; tail held

        async def queued() -> None:
            async with lock:                            # timeout only after the lock
                await asyncio.wait_for(asyncio.sleep(0), 0.2)

        loop = asyncio.get_running_loop()
        loop.call_later(0.6, tail.set)
        t0 = time.monotonic()
        await queued()
        with contextlib.suppress(asyncio.CancelledError):
            await t1
        return time.monotonic() - t0

    assert asyncio.run(main()) > 0.35


def test_cp7b_u_retained_deadline_poisons_queued_use_fails_closed() -> None:
    """Deadline variant (design 3.4): the first use misses its budget and POISONS kv; the
    queued use waits for the first operation to end and then answers Poisoned without
    touching the session; F1: the adopted kv is not closed."""
    adm = _m("vb_admin")

    async def main() -> None:
        sup = adm.OpSupervisor()
        conn = _FakeConn()

        async def connect(op: Any) -> _FakeConn:
            return conn

        kv = await adm.acquire(sup, "kv", connect, 1, kind="kv")
        tail = asyncio.Event()
        in_session: list[str] = []

        async def first(c: Any, op: Any) -> bool:
            in_session.append("first-start")
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await tail.wait()
                in_session.append("first-end")
                raise
            return True

        async def second(c: Any, op: Any) -> bool:
            in_session.append("second")
            return True

        with pytest.raises(adm.AdminDeadline):
            await kv.use("fence", first, 0.05)
        assert kv.poisoned is True
        q = asyncio.create_task(kv.use("fence", second, 5))
        await asyncio.sleep(0.1)
        assert in_session == ["first-start"] and not q.done()
        tail.set()
        with pytest.raises(adm.Poisoned):
            await asyncio.wait_for(q, 1)
        assert in_session == ["first-start", "first-end"]
        assert await sup.join(1.0) is True
        assert conn.closed is False                     # F1: adopted kv kept until lease

    asyncio.run(main())


def test_cp7b_u_retained_mutant_caller_owned_lock_discriminated() -> None:
    """Control: a CALLER-owned lock (the non-conforming v1r4 R3c model) lets the queued body
    run while the first operation's tail is still active. The row above refuses that."""
    async def main() -> list[str]:
        lock = asyncio.Lock()
        log: list[str] = []
        tail = asyncio.Event()

        async def first_op() -> None:
            log.append("first-start")
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await tail.wait()
                log.append("first-end")
                raise

        async def caller_use(op: Callable[[], Any], budget: float) -> None:
            async with lock:                            # caller-owned
                t = asyncio.create_task(op())
                done, _ = await asyncio.wait({t}, timeout=budget)
                if not done:
                    t.cancel()

        async def second_op() -> None:
            log.append("second")

        first = asyncio.create_task(caller_use(first_op, 5))
        await asyncio.sleep(0.02)
        first.cancel()                                  # the caller is cancelled
        with contextlib.suppress(asyncio.CancelledError):
            await first
        await caller_use(second_op, 0.5)                # the caller already released the lock
        tail.set()
        await asyncio.sleep(0.01)
        return log

    assert asyncio.run(main())[:2] == ["first-start", "second"]


def test_cp7b_u_retained_queued_caller_cancel_runs_nothing() -> None:
    adm = _m("vb_admin")

    async def main() -> None:
        sup = adm.OpSupervisor()
        conn = _FakeConn()

        async def connect(op: Any) -> _FakeConn:
            return conn

        kv = await adm.acquire(sup, "kv", connect, 1, kind="kv")
        gate = asyncio.Event()
        ran: list[str] = []

        async def slow(c: Any, op: Any) -> None:
            await gate.wait()

        async def queued(c: Any, op: Any) -> None:
            ran.append("queued")

        a = asyncio.create_task(kv.use("fence", slow, 1))
        await asyncio.sleep(0.01)
        b = asyncio.create_task(kv.use("fence", queued, 1))
        await asyncio.sleep(0.01)
        b.cancel()
        with pytest.raises(asyncio.CancelledError):
            await b
        gate.set()
        await a
        await asyncio.sleep(0.01)
        assert ran == []
        assert kv.poisoned is False
        assert await sup.join(1.0) is True

    asyncio.run(main())


def test_cp7b_u_retained_taint_poisoned_closed_after_use_then_reconnect() -> None:
    adm = _m("vb_admin")

    async def main() -> None:
        sup = adm.OpSupervisor()
        conn = _FakeConn()

        async def connect(op: Any) -> _FakeConn:
            return conn

        taint = await adm.acquire(sup, "taint", connect, 1, kind="taint")
        release = asyncio.Event()

        async def stuck(c: Any, op: Any) -> None:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await release.wait()
                raise

        with pytest.raises(adm.AdminDeadline):
            await taint.use("taint_read", stuck, 0.02)
        assert taint.poisoned is True
        assert conn.closed is False                     # its use has not ended yet
        release.set()
        assert await sup.join(1.0) is True
        assert conn.closed is True                      # taint: closed after its use ends
        with pytest.raises(adm.Poisoned):               # a poisoned taint answers at once
            await taint.use("taint_read", stuck, 0.02)
        conn2 = _FakeConn()                             # the next read reconnects (3.4)

        async def connect2(op: Any) -> _FakeConn:
            return conn2

        fresh = await adm.acquire(sup, "taint", connect2, 1, kind="taint")

        async def read(c: Any, op: Any) -> str:
            assert c is conn2
            return "ok"

        assert await fresh.use("taint_read", read, 1) == "ok"
        assert conn2.closed is False

    asyncio.run(main())


def test_cp7b_u_retained_kv_poisoned_not_closed_until_lease_close() -> None:
    """Mutant: a poisoned kv closed when its use ends (F1)."""
    adm = _m("vb_admin")

    async def main() -> None:
        sup = adm.OpSupervisor()
        conn = _FakeConn()

        async def connect(op: Any) -> _FakeConn:
            return conn

        kv = await adm.acquire(sup, "kv", connect, 1, kind="kv")

        async def slow(c: Any, op: Any) -> bool:
            await asyncio.sleep(0.1)
            return True

        with pytest.raises(adm.AdminDeadline):
            await kv.use("fence", slow, 0.02)
        assert await sup.join(1.0) is True
        assert kv.poisoned is True and conn.closed is False
        await kv.lease_close()
        assert conn.closed is True

    asyncio.run(main())


# ------------------------------------------------------------------------- capability

@pytest.mark.parametrize("libpq,cancel_safe", [(160009, True), (180006, False)])
def test_cp7b_u_driver_capability_refused(libpq: int, cancel_safe: bool) -> None:
    adm = _m("vb_admin")
    errors = _m("errors")
    import psycopg

    with (patch.object(psycopg.pq, "version", lambda: libpq),
          patch.object(psycopg.capabilities, "has_cancel_safe", lambda *a, **k: cancel_safe),
          pytest.raises(errors.SyntheticRefused) as e):
        adm.check_driver()
    assert e.value.code == "VOICE_DRIVER_UNSUPPORTED"


def test_cp7b_u_driver_capability_installed_accepted() -> None:
    adm = _m("vb_admin")
    import psycopg

    assert psycopg.pq.version() >= 170000
    adm.check_driver()


# ------------------------------------------------------------------------- seams and secrets

def test_cp7b_u_seams_none_and_never_assigned_by_src() -> None:
    adm = _m("vb_admin")
    rt = _m("vb_runtime")
    assert adm.TAIL_HOLD is None and adm.BODY_HOLD is None and rt.BOOK_PAUSE is None
    assert rt.GATEWAY_COMMIT_PAUSE is None
    # AST walk: assignments, annotated/augmented assignments, attribute targets, `global`
    # rebinding and setattr; the only permitted binding is each seam's own module-level
    # `NAME: ... = None`.
    import ast

    seams = {"TAIL_HOLD", "BODY_HOLD", "BOOK_PAUSE", "GATEWAY_COMMIT_PAUSE"}
    home = {"vb_admin.py": {"TAIL_HOLD", "BODY_HOLD"},
            "vb_runtime.py": {"BOOK_PAUSE", "GATEWAY_COMMIT_PAUSE"}}
    offenders: list[tuple[str, int]] = []
    for path in SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        allowed = {id(n) for n in tree.body
                   if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)
                   and n.target.id in home.get(path.name, set())
                   and isinstance(n.value, ast.Constant) and n.value.value is None}
        for node in ast.walk(tree):
            targets: list[ast.expr] = []
            if isinstance(node, ast.Assign):
                targets = list(node.targets)
            elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
                targets = [node.target]
            rebinds = isinstance(node, ast.Global) and bool(seams & set(node.names))
            sets = (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "setattr" and len(node.args) >= 2
                    and isinstance(node.args[1], ast.Constant)
                    and node.args[1].value in seams)
            if rebinds or sets:
                offenders.append((path.name, getattr(node, "lineno", 0)))
            for t in targets:
                name = (t.id if isinstance(t, ast.Name)
                        else t.attr if isinstance(t, ast.Attribute) else None)
                if name in seams and id(node) not in allowed:
                    offenders.append((path.name, node.lineno))
    assert offenders == []


def test_cp7b_u_runtime_repr_hides_token() -> None:
    rt = _m("vb_runtime")
    runtime = rt.VbRuntime.for_test(token="tok-PLAINTEXT-xyz")
    assert "tok-PLAINTEXT-xyz" not in repr(runtime)
    assert "tok-PLAINTEXT-xyz" not in str(runtime)
    assert runtime.worker_id == f"vb1sim-{runtime.lifespan}"
    assert len(runtime.lifespan) == 12 and int(runtime.lifespan, 16) >= 0
