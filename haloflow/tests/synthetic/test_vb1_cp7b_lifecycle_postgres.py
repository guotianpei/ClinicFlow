"""VB1 CP7b PostgreSQL rows: voice lifecycle start and stop, partial start at every
acquisition point, the four loops, the drain order, supervised administrative operations on a
real server (lock waits, cancellation, late acquisition), quiescence, F1 adopted-kv poisoning,
attestation parity and the voice budget. SYNTHETIC ONLY. RED BY DESIGN.

Design: claude_vb1-cp7b-design-v1r4-2026-12-11.md (ALIGNED, Codex 81e5e05f). Every production
name used here is listed in the CP7b test API contract (cp7b_test_api_contract.md, including
"## Added by helper B"). Production modules are imported inside each row, so an absent module
or profile fails that row in its own body. Each row installs its own voice profile on its own
fresh cluster (`pg`). Races use real sessions and barriers (pg_blocking_pids, pg_locks
waiters, test seams that await events); no sleep is used as synchronisation.

Rows -> design sections -> mutants discriminated (design 8):
- names_visible_then_gone (2.1 naming, 3.4 quiesce): <app>/v<L>, /lease, /kv, /taint while
  running, /adm during an operation; none after the stop -> mutant "pool name not
  lifespan-scoped", "kv closed before lease".
- partial_start[point] (3.1, R2): a failure after each acquisition point reaches revoke,
  close, quiesce and lease cleanup (not terminal), and a later start succeeds -> mutants
  "empty-set guard removed", "revoke skipped on partial start", "kv closed outside the lease
  step".
- loops_and_worker_failed (3.2): four loop tasks, run_once, a dead loop -> VOICE_WORKER_FAILED.
- http_drained_before_revoke (2.4, 3.1) -> mutant "revoke before the HTTP drain".
- lock_wait_revoke_row_lock (R3 real lock wait): the revoke UPDATE blocked by a held row lock
  ends within budget by lock_timeout/cancellation while the blocker holds; skipped/uncertain;
  drained (NOT terminal) -> mutants "server-side options dropped", "timeout_at instead of the
  supervisor".
- lock_wait_kx_* / lock_wait_row_at_start (R3 real-server lock waits): K_X held exclusive and
  the integration row FOR UPDATE held, at start and at stop.
- acquisition_cancelled (R3, R2 fix): the caller cancelled during the kv acquisition; the
  held body is released from the quiesce barrier -> closed, no named backend, K_V free, no
  terminal -> mutant "abandoned check removed from the transfer";
  acquisition_cancelled_unreleased_terminal: never released -> terminal (recording seam).
- Every terminal row (acquisition_cancelled_unreleased_terminal, r4_* terminal,
  tail_hold_terminal, f1_kv_poisoned_terminal_stays_held) observes K_V AND K_S retained
  (the recording seam keeps the process alive and the lease step never runs), then tears
  down BOTH lease resources explicitly (`_terminal_teardown`, checked) before asserting
  that no name remains (F2, Codex REVISE 69521b8).
- r4_kv_queued_check_bounded_behind_abandoned_use[watcher|book x drained|terminal] (R4):
  queued check fails closed within FENCE_S from call entry behind a held, caller-abandoned
  use -> mutant "timeout started only after lock acquisition".
- r4_taint_queued_read_bounded_behind_abandoned_use (R4 taint): Unknown in TAINT_READ_S,
  book GENERIC no write, taint closed only after the active use, next read reconnects.
- late_acquisition_closed (R3): a kv acquisition finishing after its deadline is closed and
  a second session then obtains K_V -> same mutant.
- tail_hold_terminal / tail_unset_control (R3 terminal unconfirmed cleanup) -> mutants
  "pending not joined at quiesce", "kv closed on terminal".
- f1_kv_poisoned_* (3.4 F1): delayed fence misses FENCE_S while an in-flight HTTP request
  holds the drain -> RUNTIME_LEASE_LOST; K_V stays held until the lease step, free after;
  the terminal variant keeps it held -> mutant "a poisoned kv closed when its use ends".
- f1_kv_backend_terminated (2.1 involuntary loss): next fence false, a successor may acquire.
- f1_queued_use_behind_poison (3.4): the queued fence fails closed without entering its body.
- attest_parity (3.4): admin_op_connect refuses with admin_connect's code on the same
  mismatch (a non-loopback server address).
- budget_56s_voice_refused (3.3 budget).
- driver_identity_capture (3.4): psycopg version, impl, libpq (CONTROL; recorded).
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import logging
import sys
import time
import uuid
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any, Literal

import b2_support as s
import b3a_support as b3
import b3b_support as bb
import el4_support as e4
import psycopg
import pytest

pytestmark = pytest.mark.postgres

VOICE = "voice"
APP = "cp7b-lc"
CLINIC = "syn-voice-clinic"
SIM_ROUTE = "/synthetic/v1/simulator/voice"
SLACK = 1.0
LOOPS = ("recover", "abandon", "handoff", "late")
# 3.1 acquisition points, in order; hooks.FAULT "b3.start.voice.<point>" fires right after
# each (contract addition). Points at or after "rotate" have a committed credential row.
POINTS = ("kv", "credential", "rotate", "taint", "taint_read", "adapter", "service",
          "ingress", "recover", "abandon", "handoff", "late")


# ---------------------------------------------------------------------------- fixtures

@pytest.fixture(autouse=True)
def _haloflow_loggers_enabled() -> Iterator[None]:
    manager = logging.Logger.manager
    names = [n for n, lg in list(manager.loggerDict.items())
             if (n == "haloflow" or n.startswith("haloflow."))
             and isinstance(lg, logging.Logger) and lg.disabled]
    for n in names:
        logging.getLogger(n).disabled = False
    try:
        yield
    finally:
        for n in names:
            logging.getLogger(n).disabled = True


@pytest.fixture(autouse=True)
def _seams_reset() -> Iterator[None]:
    yield
    hooks = sys.modules.get("haloflow.synthetic.hooks")
    if hooks is not None:
        hooks.FAULT = None
        hooks.AFAULT = None
    adm = sys.modules.get("haloflow.synthetic.vb_admin")
    if adm is not None:
        adm.TAIL_HOLD = None
        adm.BODY_HOLD = None
    rt = sys.modules.get("haloflow.synthetic.vb_runtime")
    if rt is not None:
        rt.BOOK_PAUSE = None


@pytest.fixture
def pg(tmp_path: Path) -> Iterator[s.PgCluster]:
    import shutil

    with s.cluster(tmp_path) as c:
        yield c
    s.reap()
    shutil.rmtree(tmp_path / "pg", ignore_errors=True)


# ---------------------------------------------------------------------------- helpers

def _install(pg: s.PgCluster, tmp_path: Path) -> b3.Install:
    return e4.install(pg, tmp_path, VOICE)


def _q(inst: b3.Install, text: str, params: Any = None) -> list[tuple[Any, ...]]:
    return e4.q(inst, text, params)


def _creds(inst: b3.Install) -> dict[str, tuple[Any, ...]]:
    rows = _q(inst, "SELECT credential_id::text, valid_from, valid_until"
              " FROM {s}.m05_vb_integrations")
    return {str(r[0]): r for r in rows}


def _target_oid(inst: b3.Install) -> int:
    ((oid,),) = inst.admin("SELECT oid FROM pg_database WHERE datname = %s", (s.TARGET_DB,),
                           db="postgres")
    return int(oid)


def _kv_free(inst: b3.Install) -> bool:
    k = s.mod("vb_runtime").K_V_CLASS
    oid = _target_oid(inst)
    with inst.c.connect("postgres") as a:
        got = bool(a.execute("SELECT pg_try_advisory_lock(%s, %s)", (k, oid)).fetchone()[0])  # type: ignore[index]
        if got:
            a.execute("SELECT pg_advisory_unlock(%s, %s)", (k, oid))
    return got


def _names(inst: b3.Install, prefix: str) -> list[str]:
    with inst.c.connect("postgres") as a:
        return sorted(str(r[0]) for r in a.execute(
            "SELECT application_name FROM pg_stat_activity"
            " WHERE starts_with(application_name, %s)", (prefix,)).fetchall())


def _lc(inst: b3.Install, app: str = APP, **kw: Any) -> Any:
    return e4.lifecycle(inst, profile=VOICE, app_name=app, **kw)


def _prefix(lc: Any) -> str:
    return f"{lc.application_name}/v{lc.voice.lifespan}"


async def _stop(lc: Any) -> Any:
    if lc.state == "RUNNING":
        lc.request_stop("TEST")
    return await asyncio.wait_for(lc.wait_stopped(), 90)


async def _until(pred: Callable[[], Any], timeout: float = 30) -> Any:
    """Bounded polling of an INDEPENDENT server observation (barrier, as RowLockBarrier)."""
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while True:
        v = await asyncio.to_thread(pred)
        if v:
            return v
        assert loop.time() < end, "barrier not reached"
        await asyncio.sleep(0.02)


def _body_hold(fn: Callable[[str], Awaitable[None]]) -> None:
    s.mod("vb_admin").BODY_HOLD = fn


def _tail_hold(fn: Callable[[str], Awaitable[None]]) -> None:
    s.mod("vb_admin").TAIL_HOLD = fn


async def _resist(release: asyncio.Event) -> None:
    """Hold until `release`, absorbing cancellation (an unresponsive tail)."""
    while not release.is_set():
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.shield(release.wait())


# F2 (Codex REVISE 69521b8): the terminal rows use the RECORDING fatal seam, so the process is
# not exited; the unchanged coordinator returns at the failed quiesce and never runs the lease
# step. Both lease resources therefore legitimately REMAIN after a terminal: the kv session
# (K_V, `RetainedConn.lease_close()` is its kv-only API) and the distinct K_S lease session
# (`runtime.lease`, a `SyntheticLease` on `<app>/lease`). The rows first OBSERVE that both are
# retained, then tear BOTH down explicitly (test-owned cleanup; production semantics unchanged)
# before asserting that every name is gone or starting another lifecycle.
TEARDOWN_OK: dict[str, Any] = {"joined": True, "kv_closed": True, "ks_released": True}


def _lease_app(lc: Any) -> str | None:
    runtime = getattr(lc, "runtime", None)
    lease = runtime.lease if runtime is not None else None
    return None if lease is None else str(lease.application_name)


async def _ks_retained(inst: b3.Install, lc: Any) -> bool:
    """K_S still held by this lifecycle: its `/lease` backend is present AND a second session
    cannot take the exclusive K_S lock."""
    app = _lease_app(lc)
    if app is None:
        return False
    present = bool(await asyncio.to_thread(b3.backends, inst, app))
    free = await asyncio.to_thread(b3.ks_free, inst)
    return present and not free


async def _terminal_teardown(inst: b3.Install, lc: Any,
                             releases: tuple[asyncio.Event, ...] = ()) -> dict[str, Any]:
    """Explicit, bounded teardown of BOTH test-owned lease resources after a terminal row's
    observations (F2). Never raises: each step's outcome is recorded (a class name on
    failure) and the caller asserts `== TEARDOWN_OK` after its body, so a failing body keeps
    its own diagnostic. kv None (never adopted) counts as closed."""
    out: dict[str, Any] = {}
    for ev in releases:
        ev.set()
    voice = getattr(lc, "voice", None)
    try:
        out["joined"] = None if voice is None else bool(await voice.ops.join(10))
    except Exception as e:
        out["joined"] = type(e).__name__
    kv = None if voice is None else voice.kv
    try:
        if kv is not None and not kv.closed:
            await asyncio.wait_for(kv.lease_close(), 10)
        out["kv_closed"] = kv is None or kv.closed is True
    except Exception as e:
        out["kv_closed"] = type(e).__name__
    runtime = getattr(lc, "runtime", None)
    lease = runtime.lease if runtime is not None else None
    try:
        if lease is None:
            out["ks_released"] = None
        else:
            app = str(lease.application_name)
            await asyncio.wait_for(asyncio.to_thread(lease.release), 10)
            await _until(lambda: b3.backends(inst, app) == [], 10)
            out["ks_released"] = await asyncio.to_thread(b3.ks_free, inst)
    except Exception as e:
        out["ks_released"] = type(e).__name__
    return out


class Holder:
    """A test session holding a lock in an open transaction (target database). `blocked()`
    lists (pid, application_name) of backends blocked by it, directly or transitively
    (pg_blocking_pids, as vb1_support.RowLockBarrier)."""

    def __init__(self, inst: b3.Install, statement: str, params: Any = None) -> None:
        self.inst = inst
        self.conn = psycopg.connect(inst.c.dsn())
        self.pid = int(self.conn.execute("SELECT pg_backend_pid()").fetchone()[0])  # type: ignore[index]
        self.conn.execute(statement.replace("{s}", inst.schema), params)

    def blocked(self) -> list[tuple[int, str]]:
        with self.inst.c.connect("postgres") as probe:
            rows = probe.execute("SELECT pid, application_name, pg_blocking_pids(pid)"
                                 " FROM pg_stat_activity"
                                 " WHERE cardinality(pg_blocking_pids(pid)) > 0").fetchall()
        reached, changed = {self.pid}, True
        while changed:
            changed = False
            for pid, _app, blockers in rows:
                if int(pid) not in reached and reached & {int(b) for b in blockers}:
                    reached.add(int(pid))
                    changed = True
        return [(int(p), str(a)) for p, a, _b in rows if int(p) in reached - {self.pid}]

    def holding(self) -> bool:
        return not self.conn.closed and \
            self.conn.info.transaction_status == psycopg.pq.TransactionStatus.INTRANS

    def release(self) -> None:
        if not self.conn.closed:
            self.conn.rollback()
            self.conn.close()


def _adm_blocked(h: Holder, suffix: str = "/adm") -> list[tuple[int, str]]:
    return [x for x in h.blocked() if x[1].endswith(suffix)]


def _server_log(inst: b3.Install) -> str:
    return (inst.c.root / "log").read_text(errors="replace")


# ---------------------------------------------------------------------------- start / stop

def test_cp7b_lc_names_visible_then_gone(pg: s.PgCluster, tmp_path: Path) -> None:
    """2.1 naming + 3.4: while running, <app>/v<L> (pool), /lease, /kv and /taint are present
    (L = 12 hex, worker vb1sim-<L>); /adm is present during an operation (held at the revoke
    body); after the stop no backend with the prefix remains and K_V is free."""
    inst = _install(pg, tmp_path)
    seen: dict[str, Any] = {}

    async def at_revoke(name: str) -> None:
        if name == "revoke":
            seen["during_revoke"] = await asyncio.to_thread(_names, inst, seen["prefix"])

    async def body() -> Any:
        lc = _lc(inst)
        await lc.start()
        v = lc.voice
        assert len(v.lifespan) == 12 and int(v.lifespan, 16) >= 0
        assert v.worker_id == f"vb1sim-{v.lifespan}"
        assert lc.application_name == APP
        seen["prefix"] = p = _prefix(lc)
        names = set(_names(inst, p))
        assert {p, p + "/lease", p + "/kv", p + "/taint"} <= names, names
        assert names <= {p, p + "/lease", p + "/kv", p + "/taint", p + "/adm"}, names
        assert not _kv_free(inst)
        _body_hold(at_revoke)
        return await _stop(lc)

    res = asyncio.run(body())
    assert res.disposition == "drained", res
    assert seen["prefix"] + "/adm" in seen["during_revoke"]
    s.wait_for(lambda: _names(inst, seen["prefix"]) == [], 30)
    assert _kv_free(inst) and b3.ks_free(inst)


@pytest.mark.parametrize("point", POINTS)
def test_cp7b_lc_partial_start_each_point(pg: s.PgCluster, tmp_path: Path, point: str) -> None:
    """3.1 + R2: a failure right after acquisition point `point` -> start fails
    (LifecycleStartFailed, class name only), the STARTUP_FAILED drain revokes a committed row
    (points from `rotate`), closes, quiesces and releases K_V and K_S; not terminal; then a
    later start succeeds and stops cleanly."""
    inst = _install(pg, tmp_path)
    lcm = s.mod("lifecycle")
    calls: list[tuple[Any, ...]] = []

    def fault(p: str, _info: Any) -> None:
        if p == f"b3.start.voice.{point}":
            raise RuntimeError("cp7b partial start")

    s.mod("hooks").FAULT = fault
    lc = _lc(inst, fatal_exit=lambda *a: calls.append(a))
    with pytest.raises(lcm.LifecycleStartFailed) as ei:
        asyncio.run(lc.start())
    s.mod("hooks").FAULT = None
    assert ei.value.cause == "RuntimeError"
    assert lc.state == "FAILED" and calls == []
    assert lc.voice is not None                            # registered before acquiring
    prefix = _prefix(lc)
    rows = _creds(inst)
    if POINTS.index(point) >= POINTS.index("rotate"):
        (row,) = rows.values()
        assert row[0] == str(lc.voice.credential_id)
        assert row[2] is not None, "the drain must revoke a committed credential"
    else:
        assert rows == {}
    if POINTS.index(point) >= POINTS.index("recover"):
        assert all(t.done() for t in lc.voice.tasks.values())
    assert lc.voice.ops.pending == set()
    s.wait_for(lambda: _names(inst, prefix) == [], 30)
    assert _kv_free(inst) and b3.ks_free(inst)

    async def later() -> Any:
        lc2 = _lc(inst, APP + "2")
        await lc2.start()
        return await _stop(lc2)

    assert asyncio.run(later()).disposition == "drained"


def test_cp7b_lc_loops_and_worker_failed(pg: s.PgCluster, tmp_path: Path) -> None:
    """3.2: the four loop tasks exist and run; run_once drives each step; a loop task that
    ends while stop is unset -> request_stop("VOICE_WORKER_FAILED"), drained."""
    inst = _install(pg, tmp_path)

    async def body() -> Any:
        lc = _lc(inst)
        await lc.start()
        v = lc.voice
        assert set(v.tasks) == set(LOOPS)
        assert not any(t.done() for t in v.tasks.values())
        assert not v.stop.is_set()
        for name in LOOPS:
            await asyncio.wait_for(v.run_once(name), 30)
        assert lc.state == "RUNNING"
        v.tasks["late"].cancel()
        res = await asyncio.wait_for(lc.wait_stopped(), 90)
        assert v.stop.is_set() and all(t.done() for t in v.tasks.values())
        return res

    res = asyncio.run(body())
    assert res.reason == "VOICE_WORKER_FAILED" and res.disposition == "drained", res


def test_cp7b_lc_http_drained_before_revoke(pg: s.PgCluster, tmp_path: Path) -> None:
    """2.4 / 3.1: with one admitted request in flight, the revoke body is entered only after
    that request left (order oracle) -> mutant "revoke before the HTTP drain"."""
    inst = _install(pg, tmp_path)
    order: list[str] = []
    inflight_at_revoke: list[int] = []

    async def body() -> Any:
        lc = _lc(inst)
        await lc.start()

        async def at_revoke(name: str) -> None:
            if name == "revoke":
                order.append("revoke")
                inflight_at_revoke.append(lc.http_in_flight)

        def leave() -> None:
            order.append("http_left")
            lc.http_leave()

        _body_hold(at_revoke)
        assert lc.http_enter()

        def fault(p: str, _info: Any) -> None:
            if p == "b3.stop.http":
                order.append("http_step")
                asyncio.get_running_loop().call_later(0.5, leave)

        s.mod("hooks").FAULT = fault
        return await _stop(lc)

    res = asyncio.run(body())
    assert res.disposition == "drained", res
    assert order == ["http_step", "http_left", "revoke"], order
    assert inflight_at_revoke == [0]


# ---------------------------------------------------------------------------- real lock waits

def test_cp7b_lc_lock_wait_revoke_row_lock(pg: s.PgCluster, tmp_path: Path) -> None:
    """R3 real lock wait (NOT terminal): a test session holds the own integration row FOR
    UPDATE from just before the pool step; the revoke's UPDATE (/adm) is blocked (barrier:
    pg_blocking_pids); it ends within ADMIN_OP_S by the server lock_timeout and cancellation
    while the blocker STILL holds; revoke recorded skipped/uncertain; the drain completes."""
    inst = _install(pg, tmp_path)
    adm = s.mod("vb_admin")
    calls: list[tuple[Any, ...]] = []
    holder: list[Holder] = []

    async def body() -> tuple[Any, float, bool]:
        lc = _lc(inst, fatal_exit=lambda *a: calls.append(a))
        await lc.start()
        cid = str(lc.voice.credential_id)

        def fault(p: str, _info: Any) -> None:
            if p == "b3.stop.pool":
                holder.append(Holder(inst, "SELECT 1 FROM {s}.m05_vb_integrations"
                                     " WHERE credential_id = %s FOR UPDATE", (cid,)))

        s.mod("hooks").FAULT = fault
        lc.request_stop("TEST")
        await _until(lambda: holder and _adm_blocked(holder[0]), 30)
        t_block = time.monotonic()
        await _until(lambda: [e for e in lc.voice.events if e in (
            "VOICE_REVOKE_SKIPPED", "VOICE_REVOKE_UNCERTAIN")], adm.ADMIN_OP_S + 5)
        elapsed = time.monotonic() - t_block

        def unblocked_while_held() -> bool:
            assert holder[0].holding(), "the blocker released before /adm left the wait"
            return not _adm_blocked(holder[0])

        # bounded poll: /adm leaves the lock wait while the blocker STILL holds its row lock
        await _until(unblocked_while_held, SLACK)
        still = holder[0].holding()
        res = await asyncio.wait_for(lc.wait_stopped(), 90)
        assert holder[0].holding()                      # the blocker held throughout
        return res, elapsed, still

    try:
        res, elapsed, still = asyncio.run(body())
    finally:
        for h in holder:
            h.release()
    assert elapsed <= adm.ADMIN_OP_S + SLACK, elapsed
    assert still
    assert calls == [] and res.disposition != "terminal", (calls, res)
    (row,) = _creds(inst).values()
    assert row[2] is None                                # the revoke did not apply
    log = _server_log(inst)
    assert "lock timeout" in log or "canceling statement" in log


def test_cp7b_lc_lock_wait_kx_at_stop(pg: s.PgCluster, tmp_path: Path) -> None:
    """R3 real-server lock wait: K_X held exclusive by a test session from just before the
    pool step; the revoke's guard (shared K_X, /adm) waits (barrier: pg_locks waiter blocked
    by the holder); it ends within ADMIN_OP_S; skipped/uncertain; drained, not terminal."""
    inst = _install(pg, tmp_path)
    adm = s.mod("vb_admin")
    k_x = s.mod("guard").K_X
    calls: list[tuple[Any, ...]] = []
    holder: list[Holder] = []

    async def body() -> tuple[Any, float]:
        lc = _lc(inst, fatal_exit=lambda *a: calls.append(a))
        await lc.start()

        def fault(p: str, _info: Any) -> None:
            if p == "b3.stop.pool":
                holder.append(Holder(inst, "SELECT pg_advisory_xact_lock(%s)", (k_x,)))

        s.mod("hooks").FAULT = fault
        lc.request_stop("TEST")
        await _until(lambda: holder and _adm_blocked(holder[0]), 30)
        t_block = time.monotonic()
        await _until(lambda: [e for e in lc.voice.events if e in (
            "VOICE_REVOKE_SKIPPED", "VOICE_REVOKE_UNCERTAIN")], adm.ADMIN_OP_S + 5)
        elapsed = time.monotonic() - t_block
        assert holder[0].holding()
        return await asyncio.wait_for(lc.wait_stopped(), 90), elapsed

    try:
        res, elapsed = asyncio.run(body())
    finally:
        for h in holder:
            h.release()
    assert elapsed <= adm.ADMIN_OP_S + SLACK, elapsed
    assert calls == [] and res.disposition != "terminal", (calls, res)
    (row,) = _creds(inst).values()
    assert row[2] is None


@pytest.mark.parametrize("lock", ["kx", "row"])
def test_cp7b_lc_lock_wait_at_start(pg: s.PgCluster, tmp_path: Path, lock: str) -> None:
    """R3 real-server lock waits at start: right after the kv acquisition a test session
    holds K_X exclusive, or the line's existing integration row FOR UPDATE; the rotate (/adm)
    blocks (barrier) and ends within ADMIN_OP_S; the start fails, not terminal; the rows are
    unchanged; K_V is released by the drain."""
    inst = _install(pg, tmp_path)
    e4.first_start(inst, VOICE)                       # an existing (ended) row of the line
    adm = s.mod("vb_admin")
    k_x = s.mod("guard").K_X
    before = _creds(inst)
    calls: list[tuple[Any, ...]] = []
    holder: list[Holder] = []

    def fault(p: str, _info: Any) -> None:
        if p == "b3.start.voice.kv" and not holder:
            if lock == "kx":
                holder.append(Holder(inst, "SELECT pg_advisory_xact_lock(%s)", (k_x,)))
            else:
                holder.append(Holder(inst, "SELECT 1 FROM {s}.m05_vb_integrations"
                                     " FOR UPDATE"))

    async def body() -> tuple[BaseException | None, float, Any]:
        s.mod("hooks").FAULT = fault
        lc = _lc(inst, fatal_exit=lambda *a: calls.append(a))
        task = asyncio.get_running_loop().create_task(lc.start())
        await _until(lambda: holder and _adm_blocked(holder[0]), 30)
        t_block = time.monotonic()
        err: BaseException | None = None
        try:
            await asyncio.wait_for(asyncio.shield(task), 60)
        except Exception as e:  # noqa: BLE001 - the row asserts the failure below
            err = e
        return err, time.monotonic() - t_block, lc

    try:
        err, elapsed, lc = asyncio.run(body())
    finally:
        for h in holder:
            h.release()
    assert err is not None and lc.state == "FAILED"
    # the rotate (<= ADMIN_OP_S) and the drain's no-op revoke (<= ADMIN_OP_S, it may wait on
    # K_X too) plus the bounded close steps
    assert elapsed <= 2 * adm.ADMIN_OP_S + lc.config.t_quiesce + SLACK, elapsed
    assert calls == []
    assert _creds(inst) == before
    s.wait_for(lambda: _names(inst, _prefix(lc)) == [], 30)
    assert _kv_free(inst)


# ---------------------------------------------------------------------------- acquisition

async def _cancel_start_at_kv(lc: Any, entered: asyncio.Event,
                               release: asyncio.Event) -> asyncio.Task[None]:
    """Start `lc`, wait for the kv acquisition body to reach its hold, cancel the start
    caller and wait (bounded) for the cancelled start to finish its abort. The caller of this
    helper releases the held body from a SEPARATE barrier (or never, in the terminal row)."""
    task = asyncio.get_running_loop().create_task(lc.start())
    try:
        await asyncio.wait_for(entered.wait(), 60)
    except BaseException:
        release.set()
        task.cancel()
        raise
    task.cancel()
    done, _ = await asyncio.wait({task}, timeout=90)
    assert task in done, "the cancelled start did not finish its abort within 90 s"
    return task


async def _acq_cleanup(lc: Any, task: asyncio.Task[None] | None,
                       release: asyncio.Event) -> None:
    """Unconditional, bounded cleanup: release the held body, wait for the start task, join
    the pending operations, close an adopted kv (never expected here)."""
    release.set()
    if task is not None and not task.done():
        task.cancel()
        await asyncio.wait({task}, timeout=30)
    if lc.voice is not None:
        await lc.voice.ops.join(5)
        if lc.voice.kv is not None and not lc.voice.kv.closed:
            await asyncio.wait_for(lc.voice.kv.lease_close(), 10)


def test_cp7b_lc_acquisition_cancelled(pg: s.PgCluster, tmp_path: Path) -> None:
    """R3 (R2 round-2 fix): the start caller is cancelled while the kv acquisition body is
    held (absorbing the cancel). The cancelled start awaits `_abort` -> coordinator -> voice
    quiesce, which must join the held operation; the body is therefore released from that
    SEPARATE barrier (hooks.FAULT "b3.stop.quiesce"), before the final start result is
    awaited. -> the start ends cancelled; ownership abandoned and NOT transferred (no adopted
    kv); the late connection closed (no `/kv` backend, a second session takes K_V); a clean
    abort (no terminal recorded: the recording fatal seam saw nothing); nothing written.
    Mutant "abandoned check removed from the transfer" -> adopted kv / K_V held."""
    inst = _install(pg, tmp_path)
    entered = asyncio.Event()
    release = asyncio.Event()
    calls: list[tuple[Any, ...]] = []
    seen: dict[str, Any] = {}

    async def hold(name: str) -> None:
        if name == "kv":
            entered.set()
            await _resist(release)

    def fault(p: str, _info: Any) -> None:
        if p == "b3.stop.quiesce":
            seen["held_at_quiesce"] = not release.is_set() and entered.is_set()
            release.set()

    async def body() -> Any:
        _body_hold(hold)
        s.mod("hooks").FAULT = fault
        lc = _lc(inst, fatal_exit=lambda *a: calls.append(a))
        task: asyncio.Task[None] | None = None
        try:
            task = await _cancel_start_at_kv(lc, entered, release)
            assert task.cancelled(), task
            assert seen.get("held_at_quiesce") is True, seen   # released by quiesce, not later
            assert calls == [], calls                           # no terminal recorded
            assert lc.voice.ops.pending == set()                # the held op was joined
            assert lc.voice.kv is None                          # abandoned: no transfer
            return lc
        finally:
            await _acq_cleanup(lc, task, release)

    lc = asyncio.run(body())
    assert lc.state == "FAILED" and calls == []
    s.wait_for(lambda: _names(inst, _prefix(lc)) == [], 30)     # late connection closed
    assert b3.backends(inst, _prefix(lc) + "/kv") == []
    assert _kv_free(inst) and b3.ks_free(inst)
    assert _creds(inst) == {}


def test_cp7b_lc_acquisition_cancelled_unreleased_terminal(pg: s.PgCluster,
                                                           tmp_path: Path) -> None:
    """R2 terminal companion: as above, but the held kv acquisition body is NEVER released
    during the drain -> voice quiesce cannot join it -> terminal POOL_NOT_QUIESCENT recorded
    through the RECORDING fatal seam (the process is not exited); the CAPTURED acquisition
    operation is still in `pending` (membership, not "any pending task"); nothing was adopted;
    the K_S lease is retained (the lease step never ran). Then (F2) explicit teardown: release,
    bounded join (the late acquisition is closed by the transfer rule), and the K_S lease
    session released through `runtime.lease`; checked results; then no name remains and K_V
    and K_S are free."""
    inst = _install(pg, tmp_path)
    entered = asyncio.Event()
    release = asyncio.Event()
    calls: list[tuple[Any, ...]] = []
    lc_ref: list[Any] = []
    first: set[Any] = set()
    td: dict[str, Any] = {}

    async def hold(name: str) -> None:
        if name == "kv":
            if lc_ref and lc_ref[0].voice is not None:
                first.update(lc_ref[0].voice.ops.pending)   # the acquisition op, captured
            entered.set()
            await _resist(release)

    async def body() -> Any:
        _body_hold(hold)
        lc = _lc(inst, fatal_exit=lambda *a: calls.append(a))
        lc_ref.append(lc)
        task: asyncio.Task[None] | None = None
        try:
            task = await _cancel_start_at_kv(lc, entered, release)
            assert not release.is_set()
            assert len(calls) == 1 and "POOL_NOT_QUIESCENT" in calls[0], calls
            assert first and first <= lc.voice.ops.pending, (first, lc.voice.ops.pending)
            assert lc.voice.kv is None
            assert await _ks_retained(inst, lc) is True             # lease step never ran
        finally:
            if task is not None and not task.done():
                task.cancel()
                await asyncio.wait({task}, timeout=30)
            td.update(await _terminal_teardown(inst, lc, (release,)))
        assert lc.voice.ops.pending == set()
        return lc

    lc = asyncio.run(body())
    assert td == TEARDOWN_OK, td
    assert lc.state == "FAILED" and len(calls) == 1
    s.wait_for(lambda: _names(inst, _prefix(lc)) == [], 30)
    assert _kv_free(inst) and b3.ks_free(inst)
    assert _creds(inst) == {}


def test_cp7b_lc_late_acquisition_closed(pg: s.PgCluster, tmp_path: Path) -> None:
    """R3: the kv acquisition body is held past ADMIN_OP_S (absorbing the cancel) and released
    when the STARTUP_FAILED drain reaches quiesce: the late acquisition completes its try-lock
    and is closed by the transfer rule (never adopted); the drain completes (not terminal);
    a second session then obtains K_V."""
    inst = _install(pg, tmp_path)
    release = asyncio.Event()
    calls: list[tuple[Any, ...]] = []

    async def hold(name: str) -> None:
        if name == "kv":
            await _resist(release)

    def fault(p: str, _info: Any) -> None:
        if p == "b3.stop.quiesce":
            release.set()

    async def body() -> tuple[str, Any]:
        _body_hold(hold)
        s.mod("hooks").FAULT = fault
        lc = _lc(inst, fatal_exit=lambda *a: calls.append(a))
        errors = s.mod("errors")
        lcm = s.mod("lifecycle")
        code = ""
        try:
            await lc.start()
        except (errors.SyntheticRefused, lcm.LifecycleStartFailed) as e:
            code = str(getattr(e, "code", getattr(e, "cause", "")))
        return code, lc

    code, lc = asyncio.run(body())
    assert code, "start must fail at the kv deadline"
    assert release.is_set() and calls == []
    assert lc.voice.kv is None and lc.voice.ops.pending == set()
    s.wait_for(lambda: _names(inst, _prefix(lc)) == [], 30)
    assert _kv_free(inst)


# ---------------------------------------------------------------------------- quiescence

def test_cp7b_lc_tail_hold_terminal(pg: s.PgCluster, tmp_path: Path) -> None:
    """R3 terminal unconfirmed cleanup: TAIL_HOLD holds the revoke's completion/disposal tail
    (absorbing the cancel) past t_quiesce -> terminal POOL_NOT_QUIESCENT; the task is still in
    `pending`; the adopted kv is NOT closed and a second session's try-lock on K_V is false;
    the K_S lease is retained too (the lease step never ran). Server timeouts stay enabled.
    Then (F2) explicit teardown of kv AND the K_S lease session, checked; no name remains."""
    inst = _install(pg, tmp_path)
    release = asyncio.Event()
    calls: list[tuple[Any, ...]] = []
    td: dict[str, Any] = {}

    async def tail(name: str) -> None:
        if name == "revoke":
            await _resist(release)

    async def body() -> Any:
        lc = _lc(inst, fatal_exit=lambda *a: calls.append(a))
        await lc.start()
        _tail_hold(tail)
        try:
            lc.request_stop("TEST")
            res = await asyncio.wait_for(lc.wait_stopped(), 90)
            assert res.disposition == "terminal" and res.code == "POOL_NOT_QUIESCENT", res
            assert len(calls) == 1 and "POOL_NOT_QUIESCENT" in calls[0], calls
            assert len(lc.voice.ops.pending) >= 1
            assert lc.voice.kv is not None and lc.voice.kv.closed is False
            assert await asyncio.to_thread(_kv_free, inst) is False
            assert await _ks_retained(inst, lc) is True
        finally:
            td.update(await _terminal_teardown(inst, lc, (release,)))
        return lc

    lc = asyncio.run(body())
    assert td == TEARDOWN_OK, td
    s.wait_for(lambda: _names(inst, _prefix(lc)) == [], 30)
    assert _kv_free(inst) and b3.ks_free(inst)


def test_cp7b_lc_tail_unset_control_drains(pg: s.PgCluster, tmp_path: Path) -> None:
    """Control for the row above: the same stop with TAIL_HOLD unset drains cleanly: no
    `pending`, no named backend, K_V free."""
    inst = _install(pg, tmp_path)
    calls: list[tuple[Any, ...]] = []

    async def body() -> Any:
        lc = _lc(inst, fatal_exit=lambda *a: calls.append(a))
        await lc.start()
        assert s.mod("vb_admin").TAIL_HOLD is None
        res = await _stop(lc)
        assert lc.voice.ops.pending == set()
        return res, lc

    res, lc = asyncio.run(body())
    assert res.disposition == "drained" and calls == [], (res, calls)
    s.wait_for(lambda: _names(inst, _prefix(lc)) == [], 30)
    assert _kv_free(inst)


# ---------------------------------------------------------------------------- F1 kv

def _f1_config() -> Any:
    return s.mod("lifecycle").LifecycleConfig(t_http=5)


class _Park(asyncio.Event):
    """The served request's existing pause seam (`bb.asgi(..., hold_body=)`): `parked` is set
    when the response body send reaches the hold, i.e. the request is admitted, its handler
    has finished, and it is still in flight (held before the HTTP drain can complete)."""

    def __init__(self) -> None:
        super().__init__()
        self.parked = asyncio.Event()

    async def wait(self) -> Literal[True]:
        self.parked.set()
        return await super().wait()


def test_cp7b_lc_f1_kv_poisoned_held_until_lease_step(pg: s.PgCluster, tmp_path: Path) -> None:
    """3.4 F1 (design 8): a delayed fence (BODY_HOLD sleeps past FENCE_S; its cancellation
    finishes at once) while an in-flight simulator HTTP request, held by its existing pause
    seam (the response body hold), holds the drain -> fence False, kv poisoned, stop requested
    RUNTIME_LEASE_LOST; a second session's try-lock on K_V is false during the HTTP hold, at
    the quiesce step and at the lease step's start; true after the stop."""
    inst = _install(pg, tmp_path)
    adm = s.mod("vb_admin")
    calls: list[tuple[Any, ...]] = []
    seen: dict[str, bool] = {}

    async def slow(name: str) -> None:
        if name == "fence":
            await asyncio.sleep(adm.FENCE_S + 1)

    def fault(p: str, _info: Any) -> None:
        if p in ("b3.stop.quiesce", "b3.stop.lease"):
            seen[p] = _kv_free(inst)

    async def body() -> tuple[Any, bb.Resp]:
        lc = _lc(inst, config=_f1_config(), fatal_exit=lambda *a: calls.append(a))
        await lc.start()
        app = s.mod("app").create_synthetic_app(lifecycle=lc, bind=bb.BIND)
        tok = await bb.session_token(app)
        hold = _Park()
        held = asyncio.get_running_loop().create_task(bb.asgi(
            app, "POST", SIM_ROUTE, headers=bb.post_headers(tok),
            body=bb.jbody({"script": "book_and_confirm", "caller": "P1"}), hold_body=hold,
            timeout=120))
        try:
            await asyncio.wait_for(hold.parked.wait(), 60)       # barrier: request parked
            assert lc.http_in_flight == 1
            _body_hold(slow)
            t0 = time.monotonic()
            assert await lc.voice.fence() is False
            assert time.monotonic() - t0 <= adm.FENCE_S + SLACK
            assert lc.voice.kv.poisoned is True and lc.voice.kv.closed is False
            assert lc.stop_code == "RUNTIME_LEASE_LOST"
            s.mod("hooks").FAULT = fault
            seen["http_hold"] = await asyncio.to_thread(_kv_free, inst)
            assert lc.http_in_flight == 1                           # still held at the check
            assert await lc.voice.fence() is False                 # every later check fails
        finally:
            hold.set()
        r = await held
        return await asyncio.wait_for(lc.wait_stopped(), 90), r

    res, held_resp = asyncio.run(body())
    assert held_resp.status == 200, (held_resp.status, held_resp.raw[:300])
    assert calls == [] and res.disposition != "terminal", (calls, res)
    assert res.reason == "RUNTIME_LEASE_LOST"
    assert seen == {"http_hold": False, "b3.stop.quiesce": False, "b3.stop.lease": False}, seen
    assert _kv_free(inst)


def test_cp7b_lc_f1_kv_poisoned_terminal_stays_held(pg: s.PgCluster, tmp_path: Path) -> None:
    """3.4 F1 terminal variant: the fence's tail is held (TAIL_HOLD, absorbing the cancel)
    past t_quiesce -> poisoned, RUNTIME_LEASE_LOST, terminal POOL_NOT_QUIESCENT; kv is not
    closed voluntarily and K_V stays held (try-lock false) after the terminal; K_S retained
    (the lease step never ran). Then (F2) explicit teardown of kv AND the K_S lease session,
    checked; no name remains."""
    inst = _install(pg, tmp_path)
    release = asyncio.Event()
    calls: list[tuple[Any, ...]] = []
    td: dict[str, Any] = {}

    async def tail(name: str) -> None:
        if name == "fence":
            await _resist(release)

    async def body() -> Any:
        lc = _lc(inst, fatal_exit=lambda *a: calls.append(a))
        await lc.start()
        _tail_hold(tail)
        try:
            assert await lc.voice.fence() is False
            assert lc.voice.kv.poisoned is True
            res = await asyncio.wait_for(lc.wait_stopped(), 90)
            assert res.disposition == "terminal" and res.code == "POOL_NOT_QUIESCENT", res
            assert res.reason == "RUNTIME_LEASE_LOST"
            assert lc.voice.kv.closed is False
            assert await asyncio.to_thread(_kv_free, inst) is False
            assert await _ks_retained(inst, lc) is True
        finally:
            td.update(await _terminal_teardown(inst, lc, (release,)))
        return lc

    lc = asyncio.run(body())
    assert len(calls) == 1
    assert td == TEARDOWN_OK, td
    s.wait_for(lambda: _names(inst, _prefix(lc)) == [], 30)
    assert _kv_free(inst) and b3.ks_free(inst)


def test_cp7b_lc_f1_kv_backend_terminated(pg: s.PgCluster, tmp_path: Path) -> None:
    """2.1 / 3.4 involuntary loss: pg_terminate_backend on the kv backend -> the next fence is
    False, stop RUNTIME_LEASE_LOST, and a successor session may acquire K_V at once."""
    inst = _install(pg, tmp_path)

    async def body() -> Any:
        lc = _lc(inst)
        await lc.start()
        (pid,) = b3.backends(inst, _prefix(lc) + "/kv")
        assert s.terminate_backend(inst.c, pid)
        await _until(lambda: b3.backends(inst, _prefix(lc) + "/kv") == [], 30)
        assert await asyncio.to_thread(_kv_free, inst) is True       # successor may acquire
        assert await lc.voice.fence() is False
        assert lc.stop_code == "RUNTIME_LEASE_LOST"
        return await asyncio.wait_for(lc.wait_stopped(), 90)

    res = asyncio.run(body())
    assert res.reason == "RUNTIME_LEASE_LOST"


def test_cp7b_lc_f1_queued_use_behind_poison(pg: s.PgCluster, tmp_path: Path) -> None:
    """3.4: a second fence queued behind the poisoning use fails closed WITHOUT entering its
    body (the BODY_HOLD seam sees exactly one fence) and without a statement on kv: the
    count of /kv pg_locks statements taken right before the second use is queued equals the
    count after it resolves. lease_check_s = 30 keeps the watcher's own /kv pg_locks check
    out of that window; the log is flushed up to the window's end by a marker statement from
    a test session (bounded poll until the marker is in the server log)."""
    inst = _install(pg, tmp_path)
    adm = s.mod("vb_admin")
    entered: list[str] = []
    in_body = asyncio.Event()
    b3.trace_on(inst)
    marker_app = "cp7b-lc-flush"

    async def slow(name: str) -> None:
        if name == "fence":
            entered.append(name)
            in_body.set()
            await asyncio.sleep(adm.FENCE_S + 1)

    def kv_pg_locks(prefix: str, pid: int) -> int:
        return len([x for x in b3.trace(inst, prefix + "/kv").get(pid, []) if "pg_locks" in x])

    def flushed(tag: str) -> Callable[[], bool]:
        with psycopg.connect(inst.c.dsn("postgres"), application_name=marker_app,
                             autocommit=True) as m:
            m.execute(psycopg.sql.SQL("SELECT {}").format(psycopg.sql.Literal(tag)))
        return lambda: any(tag in x for st in b3.trace(inst, marker_app).values() for x in st)

    async def body() -> None:
        lc = _lc(inst, config=s.mod("lifecycle").LifecycleConfig(lease_check_s=30))
        await lc.start()
        p = _prefix(lc)
        (pid,) = b3.backends(inst, p + "/kv")
        _body_hold(slow)
        first = asyncio.get_running_loop().create_task(lc.voice.fence())
        await asyncio.wait_for(in_body.wait(), 30)       # barrier: first use holds the lock
        await _until(await asyncio.to_thread(flushed, "cp7b-before-second"), 10)
        n_before = kv_pg_locks(p, pid)
        second = asyncio.get_running_loop().create_task(lc.voice.fence())
        assert await first is False
        assert await second is False
        assert entered == ["fence"]
        await _until(await asyncio.to_thread(flushed, "cp7b-after-second"), 10)
        n_after = kv_pg_locks(p, pid)
        assert n_after == n_before, b3.trace(inst, p + "/kv").get(pid, [])
        await _stop(lc)

    asyncio.run(body())


# ------------------------------------------------- R4 detection under retained contention

def _kv_activity(inst: b3.Install, app: str) -> list[tuple[int, str]]:
    """(pid, state) of every backend named `app` (pg_stat_activity)."""
    with inst.c.connect("postgres") as a:
        return [(int(p), str(st)) for p, st in a.execute(
            "SELECT pid, state FROM pg_stat_activity WHERE application_name = %s",
            (app,)).fetchall()]


class _FirstHold:
    """BODY_HOLD for one operation name: the FIRST entry is held (absorbing cancellation)
    until `release`; every entry is counted, so `entries == 1` proves no queued body ran."""

    def __init__(self, op: str) -> None:
        self.op = op
        self.entries = 0
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def __call__(self, name: str) -> None:
        if name != self.op:
            return
        self.entries += 1
        if self.entries == 1:
            self.entered.set()
            await _resist(self.release)


async def _caller_abandon(task: asyncio.Task[Any]) -> None:
    """Cancel the CALLER of an active use (not a deadline) and wait, bounded, for the caller
    to return; the operation task itself stays held."""
    task.cancel()
    done, _ = await asyncio.wait({task}, timeout=SLACK)
    assert task in done, "a caller-cancelled use must return without waiting for its tail"
    assert task.cancelled() or isinstance(task.exception(), asyncio.CancelledError)


@pytest.mark.parametrize("queued", ["watcher", "book"])
@pytest.mark.parametrize("outcome", ["drained", "terminal"])
def test_cp7b_lc_r4_kv_queued_check_bounded_behind_abandoned_use(
        pg: s.PgCluster, tmp_path: Path, queued: str, outcome: str) -> None:
    """R4 (design 2.1 detection bound incl. connection contention, 3.4; contract round 2
    "queue deadline from call entry"): an ACTIVE kv use ("fence") is held in its body
    (absorbing cancellation, beyond any queued deadline) and CALLER-abandoned (not a deadline
    poison: right after the cancel kv is not poisoned and no stop is requested). Then the
    `queued` check (the watcher's kv check via `VbRuntime.lease_check()`, or a book fence via
    `fence()`) is queued and must fail closed within FENCE_S + SLACK measured from CALL ENTRY,
    WITHOUT releasing the first tail; the other check then also fails closed in its own
    budget. Assertions: stop RUNTIME_LEASE_LOST; the queued bodies never ran (BODY_HOLD
    entries == 1) and the single `/kv` backend is not running a statement (no overlapping
    SQL); the first op still owned in `pending`; kv poisoned but NOT closed; K_V held during
    an admitted HTTP request (holds the drain), at quiesce and at the lease step's start.
    drained: the tail is released at quiesce -> drained, K_V free after the stop.
    terminal: never released -> terminal POOL_NOT_QUIESCENT (recording fatal seam), kv not
    closed, K_V retained (second-session try-lock false); bounded cleanup afterwards.
    Mutant "timeout started only after the per-connection lock is acquired" -> the queued
    check waits for the held tail -> fails the timing assertion (bounded by wait_for)."""
    inst = _install(pg, tmp_path)
    adm = s.mod("vb_admin")
    calls: list[tuple[Any, ...]] = []
    seen: dict[str, Any] = {}
    hold = _FirstHold("fence")

    def fault(p: str, _info: Any) -> None:
        if p == "b3.stop.quiesce":
            seen["quiesce_kv_free"] = _kv_free(inst)
            seen["quiesce_first_pending"] = bool(seen["first_ops"] & lc_ref[0].voice.ops.pending)
            if outcome == "drained":
                hold.release.set()
        elif p == "b3.stop.lease":
            seen["lease_kv_free"] = _kv_free(inst)
            seen["lease_kv_closed"] = lc_ref[0].voice.kv.closed

    lc_ref: list[Any] = []
    td: dict[str, Any] = {}

    async def check(lc: Any, which: str) -> tuple[Any, float]:
        call = lc.voice.lease_check if which == "watcher" else lc.voice.fence
        t0 = time.monotonic()                                    # CALL ENTRY
        got = await asyncio.wait_for(call(), adm.FENCE_S + 10)
        return got, time.monotonic() - t0

    async def body() -> Any:
        lc = _lc(inst, config=s.mod("lifecycle").LifecycleConfig(lease_check_s=30, t_http=5),
                 fatal_exit=lambda *a: calls.append(a))
        lc_ref.append(lc)
        await lc.start()
        kv_app = _prefix(lc) + "/kv"
        ((kv_pid, _st),) = await asyncio.to_thread(_kv_activity, inst, kv_app)
        admitted = False
        try:
            _body_hold(hold)
            before = set(lc.voice.ops.pending)
            first = asyncio.get_running_loop().create_task(lc.voice.fence())
            await asyncio.wait_for(hold.entered.wait(), 30)       # barrier: first use holds
            seen["first_ops"] = set(lc.voice.ops.pending) - before
            assert seen["first_ops"], "the active use is not an owned operation"
            await _caller_abandon(first)
            assert lc.voice.kv.poisoned is False, "caller cancel must not poison"
            assert lc.stop_code != "RUNTIME_LEASE_LOST"
            assert seen["first_ops"] <= lc.voice.ops.pending      # still owned
            assert lc.http_enter(), "a caller cancel must not request a stop"  # holds drain
            admitted = True
            other = "book" if queued == "watcher" else "watcher"
            for which in (queued, other):
                got, elapsed = await check(lc, which)
                assert got is False, (which, got)
                assert elapsed <= adm.FENCE_S + SLACK, (which, elapsed)
                assert not hold.release.is_set()                  # first tail NOT released
                assert hold.entries == 1, hold.entries             # queued body never ran
                assert seen["first_ops"] <= lc.voice.ops.pending
                assert lc.voice.kv.poisoned is True and lc.voice.kv.closed is False
                assert lc.stop_code == "RUNTIME_LEASE_LOST"
                act = await asyncio.to_thread(_kv_activity, inst, kv_app)
                assert act == [(kv_pid, "idle")] or act == [(kv_pid, "idle in transaction")], \
                    act                                           # no statement on /kv
            assert await asyncio.to_thread(_kv_free, inst) is False
            s.mod("hooks").FAULT = fault
            lc.http_leave()
            admitted = False
            res = await asyncio.wait_for(lc.wait_stopped(), 90)
            assert res.reason == "RUNTIME_LEASE_LOST", res
            assert seen["quiesce_kv_free"] is False and seen["quiesce_first_pending"] is True
            if outcome == "terminal":
                assert res.disposition == "terminal" and res.code == "POOL_NOT_QUIESCENT", res
                assert len(calls) == 1 and "POOL_NOT_QUIESCENT" in calls[0], calls
                assert seen["first_ops"] <= lc.voice.ops.pending
                assert lc.voice.kv.closed is False
                assert await asyncio.to_thread(_kv_free, inst) is False   # K_V retained
                assert await _ks_retained(inst, lc) is True              # K_S retained
            else:
                assert calls == [] and res.disposition == "drained", (calls, res)
                assert seen["lease_kv_free"] is False and seen["lease_kv_closed"] is False
                assert lc.voice.ops.pending == set()
            return lc
        finally:
            if admitted:
                lc.http_leave()
            hold.release.set()
            if lc.state == "RUNNING":
                lc.request_stop("TEST")
            with contextlib.suppress(Exception):
                await asyncio.wait_for(lc.wait_stopped(), 90)
            # F2: both outcomes end with the explicit, checked teardown; after a drained stop
            # the lease step already released K_S and kv (each step then records success).
            td.update(await _terminal_teardown(inst, lc))

    lc = asyncio.run(body())
    assert td["joined"] is True and td["kv_closed"] is True, td
    assert td["ks_released"] in ((True,) if outcome == "terminal" else (True, None)), td
    s.wait_for(lambda: _names(inst, _prefix(lc)) == [], 30)
    assert _kv_free(inst) and b3.ks_free(inst)


def test_cp7b_lc_r4_taint_queued_read_bounded_behind_abandoned_use(pg: s.PgCluster,
                                                                   tmp_path: Path) -> None:
    """R4 taint (3.4 taint reuse/disposal lifetime): an ACTIVE taint read ("taint_read") is
    held in its body (absorbing cancellation) and caller-cancelled. A queued taint read must
    fail closed Unknown (None) within TAINT_READ_S + SLACK from call entry, and a book on a
    real offered slot answers GENERIC with no write, both without releasing the first tail
    and without entering their bodies. The `taint` backend is closed only AFTER the active
    use ends (still present, same pid, while held); after release + join the next read
    reconnects (a NEW backend pid) and answers a TaintSet. Not a lease loss: the stop is the
    test's own, drained. Mutant "timeout started only after lock acquisition" -> timing;
    mutant "taint closed while its active use runs" -> the pid assertion."""
    from test_vb1_cp7b_taint_postgres import Drive, _active  # the taint rows' driver

    inst = _install(pg, tmp_path)
    adm = s.mod("vb_admin")
    c = importlib.import_module("haloflow.m05.vb_contract")
    calls: list[tuple[Any, ...]] = []
    hold = _FirstHold("taint_read")

    async def body() -> Any:
        lc = _lc(inst, fatal_exit=lambda *a: calls.append(a))
        await lc.start()
        taint_app = _prefix(lc) + "/taint"
        try:
            d = Drive(inst, lc)
            b = d.binding()
            _sid, offers = await d.offers("P1")                  # before any hold
            x = offers[0]
            (pid0,) = await asyncio.to_thread(b3.backends, inst, taint_app)
            _body_hold(hold)
            before = set(lc.voice.ops.pending)
            first = asyncio.get_running_loop().create_task(lc.voice.taint_read())
            await asyncio.wait_for(hold.entered.wait(), 30)
            first_ops = set(lc.voice.ops.pending) - before
            assert first_ops
            await _caller_abandon(first)
            t0 = time.monotonic()                                # CALL ENTRY
            got = await asyncio.wait_for(lc.voice.taint_read(), adm.TAINT_READ_S + 10)
            elapsed = time.monotonic() - t0
            assert got is None, got                              # fail closed: Unknown
            assert elapsed <= adm.TAINT_READ_S + SLACK, elapsed
            before_active = _active(lc.voice)
            t0 = time.monotonic()
            raw = await asyncio.wait_for(lc.voice.adapter.book(
                b, x["slot_ref"], s.mod("vb_fixtures").PATIENTS["P1"],
                b.visit(x["visit_type_id"]), uuid.uuid4().hex), adm.TAINT_READ_S + 10)
            assert raw.kind is c.BookRawKind.GENERIC, raw
            assert time.monotonic() - t0 <= adm.TAINT_READ_S + SLACK
            assert _active(lc.voice) == before_active            # no write
            assert not hold.release.is_set() and hold.entries == 1
            assert first_ops <= lc.voice.ops.pending             # still owned
            assert lc.voice.taint.closed is False                # not closed while active
            assert await asyncio.to_thread(b3.backends, inst, taint_app) == [pid0]
            assert lc.stop_code != "RUNTIME_LEASE_LOST"          # taint loss is no lease loss
            assert lc.state == "RUNNING"
            hold.release.set()
            assert await lc.voice.ops.join(5) is True
            await _until(lambda: pid0 not in b3.backends(inst, taint_app), 10)
            again = await asyncio.wait_for(lc.voice.taint_read(), adm.TAINT_READ_S + 10)
            assert again is not None, "the next read must reconnect"
            pids = await asyncio.to_thread(b3.backends, inst, taint_app)
            assert len(pids) == 1 and pids[0] != pid0, (pid0, pids)
            assert hold.entries == 2
            return await _stop(lc), lc
        finally:
            hold.release.set()
            if lc.state == "RUNNING":
                lc.request_stop("TEST")
            with contextlib.suppress(Exception):
                await asyncio.wait_for(lc.wait_stopped(), 90)
            await lc.voice.ops.join(5)

    res, lc = asyncio.run(body())
    assert res.disposition == "drained" and calls == [], (res, calls)
    s.wait_for(lambda: _names(inst, _prefix(lc)) == [], 30)


# ---------------------------------------------------------------------------- parity, budget

def test_cp7b_lc_attest_parity_admin_op_connect(tmp_path: Path) -> None:
    """3.4: admin_op_connect refuses with attest.admin_connect's code on the same mismatch (a
    server reached at a non-loopback address -> TARGET_MISMATCH); no backend remains."""
    adm = s.mod("vb_admin")
    attest = s.mod("attest")
    dsn = s.mod("dsn")
    errors = s.mod("errors")
    ip = s.non_loopback_ipv4()
    with s.cluster(tmp_path, listen=ip) as c:
        ep = dsn.AdminEndpoint(host=ip, port=c.port, target=s.TARGET_DB, user="postgres")
        with pytest.raises(errors.SyntheticRefused) as want:
            attest.admin_connect(ep, s.TARGET_DB)

        async def op() -> str:
            try:
                conn = await adm.admin_op_connect(ep, adm.ADMIN_OP_S, read_only=True,
                                                  application_name="cp7b-parity/adm")
            except errors.SyntheticRefused as e:
                return str(e.code)
            await conn.close()
            raise AssertionError("admin_op_connect accepted a mismatched endpoint")

        assert asyncio.run(op()) == want.value.code == "TARGET_MISMATCH"
        with c.connect("postgres") as a:
            assert a.execute("SELECT count(*) FROM pg_stat_activity WHERE application_name"
                             " = 'cp7b-parity/adm'").fetchone() == (0,)


def test_cp7b_lc_admin_op_connect_server_options(pg: s.PgCluster, tmp_path: Path) -> None:
    """3.4: the operation connection carries the server options (statement_timeout,
    lock_timeout, idle_in_transaction_session_timeout = budget ms;
    client_connection_check_interval = 200; default_transaction_read_only) -> mutant "the
    server-side options dropped"."""
    inst = _install(pg, tmp_path)
    adm = s.mod("vb_admin")
    ep = s.mod("dsn").parse_admin_dsn(inst.env["HALOFLOW_SYNTHETIC_ADMIN_DSN"], {})

    async def body(read_only: bool) -> dict[str, str]:
        conn = await adm.admin_op_connect(ep, adm.ADMIN_OP_S, read_only=read_only,
                                          application_name="cp7b-opts/adm")
        try:
            out = {}
            for k in ("statement_timeout", "lock_timeout", "idle_in_transaction_session_timeout",
                      "client_connection_check_interval", "default_transaction_read_only",
                      "application_name"):
                cur = await conn.execute("SELECT current_setting(%s)", (k,))
                out[k] = str((await cur.fetchone())[0])  # type: ignore[index]
            return out
        finally:
            await conn.close()

    ms = f"{int(adm.ADMIN_OP_S * 1000)}ms"
    for ro in (True, False):
        got = asyncio.run(body(ro))
        assert got["statement_timeout"] == got["lock_timeout"] \
            == got["idle_in_transaction_session_timeout"] == ms.replace("000ms", "s"), got
        assert got["client_connection_check_interval"] == "200ms", got
        assert got["default_transaction_read_only"] == ("on" if ro else "off"), got
        assert got["application_name"] == "cp7b-opts/adm"


def test_cp7b_lc_budget_56s_voice_refused(pg: s.PgCluster, tmp_path: Path) -> None:
    """3.3 budget: the 56 s custom configuration (t_lease=23; accepted for eligibility) is
    refused for the voice start with BUDGET_TOTAL_EXCEEDED before any connection: no named
    backend, no credential row, K_S free."""
    inst = _install(pg, tmp_path)
    lcm = s.mod("lifecycle")
    errors = s.mod("errors")
    cfg = lcm.LifecycleConfig(t_lease=23)              # accepted by the existing checks
    assert cfg.t_total + 2 * cfg.eligibility_stop_timeout_s == 56
    lc = _lc(inst, config=cfg)
    with pytest.raises(errors.SyntheticRefused) as ei:
        asyncio.run(lc.start())
    assert ei.value.code == "BUDGET_TOTAL_EXCEEDED"
    assert _names(inst, APP) == [] and _creds(inst) == {}
    assert b3.ks_free(inst)


def test_cp7b_lc_driver_identity_capture() -> None:
    """3.4 CONTROL (capture row): the driver identity recorded in every RED/GREEN capture;
    the installed driver meets the voice requirement (libpq >= 17, cancel_safe)."""
    import psycopg as pq_mod

    ident = {"psycopg": pq_mod.__version__, "impl": pq_mod.pq.__impl__,
             "libpq": pq_mod.pq.version()}
    print("CP7B-DRIVER-IDENTITY", ident)
    assert ident["libpq"] >= 170000
    assert pq_mod.capabilities.has_cancel_safe()
