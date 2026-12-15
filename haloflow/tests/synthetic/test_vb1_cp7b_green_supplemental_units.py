"""VB1 CP7b GREEN supplemental units (database-free; synthetic only).

Added at GREEN from the production diff review. Each row fails on 54fa440 for the defect it
names, and passes once that defect is fixed:

- S1 (design 3.4 transfer rule): if the caller of `acquire` is cancelled after the acquisition
  task has finished but before the caller resumes, the connection the task opened is disposed
  of, never orphaned. For `kv`, an orphan would keep holding K_V.
- S2 (design 3.4 lazy reconnect): two concurrent `taint_read` calls that both find `taint`
  unusable open ONE replacement connection. A second connection would be an untracked
  `/taint` backend that quiescence counts.
- S3 (design 2.2(3)): a rotate whose COMMIT fails with a connection error (not a deadline)
  refuses with VOICE_CREDENTIAL_UNCERTAIN, not with the driver's exception.
- S4 (design 2.1/3.4, Codex d989d6f4 R1; fails on 7d67801): a completed fence check that
  observes the lock not held poisons kv (sticky): a later check answers False without touching
  the session, and kv stays open until the lease step.
"""

from __future__ import annotations

import asyncio
from typing import Any

import psycopg
import pytest

from haloflow.synthetic import vb_admin, vb_runtime
from haloflow.synthetic.errors import SyntheticRefused
from haloflow.synthetic.vb_admin import OpSupervisor, RetainedConn, acquire
from haloflow.synthetic.vb_runtime import VbRuntime

BOUND_S = 5.0


class FakeConn:
    """A stand-in for an AsyncConnection that records whether it was closed."""

    def __init__(self, label: str) -> None:
        self.label = label
        self.closed = False

    async def close(self) -> None:
        self.closed = True


# ------------------------------------------------------------------------------------- S1

def test_cp7b_green_s1_acquire_cancel_after_completion_disposes_connection() -> None:
    async def scenario() -> tuple[FakeConn, bool, bool]:
        sup = OpSupervisor()
        release = asyncio.Event()
        entered = asyncio.Event()
        made: list[FakeConn] = []

        async def connect(_op: vb_admin.Op) -> FakeConn:
            entered.set()
            await release.wait()
            conn = FakeConn("kv")
            made.append(conn)
            return conn

        caller = asyncio.ensure_future(acquire(sup, "kv", connect, BOUND_S, kind="kv"))
        await asyncio.wait_for(entered.wait(), BOUND_S)
        release.set()
        # One yield: the acquisition task runs to completion; the caller's wake-up is only
        # scheduled behind this coroutine. Cancelling now is the "finished, caller not yet
        # resumed" window.
        await asyncio.sleep(0)
        assert made, "the acquisition task did not complete in the window"
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller
        joined = await sup.join(BOUND_S)
        return made[0], joined, caller.cancelled()

    conn, joined, cancelled = asyncio.run(scenario())
    assert cancelled
    assert joined, "an owned disposal operation did not end"
    assert conn.closed, "the connection the finished acquisition opened was orphaned"


def test_cp7b_green_s1_control_uncancelled_acquire_adopts_open_connection() -> None:
    """Control: without the cancel the same acquisition is adopted and stays open."""

    async def scenario() -> RetainedConn[Any]:
        sup = OpSupervisor()

        async def connect(_op: vb_admin.Op) -> FakeConn:
            await asyncio.sleep(0)
            return FakeConn("kv")

        return await acquire(sup, "kv", connect, BOUND_S, kind="kv")

    held = asyncio.run(scenario())
    assert isinstance(held, RetainedConn)
    assert held.conn.closed is False and held.closed is False


# ------------------------------------------------------------------------------------- S2

def _runtime_with_unusable_taint() -> tuple[VbRuntime, list[FakeConn], asyncio.Event]:
    rt = VbRuntime.for_test()
    made: list[FakeConn] = []
    gate = asyncio.Event()

    async def connect_taint(_op: vb_admin.Op) -> FakeConn:
        await gate.wait()
        conn = FakeConn(f"taint-{len(made)}")
        made.append(conn)
        return conn

    async def taint_body(_conn: Any, _op: vb_admin.Op) -> list[tuple[Any, ...]]:
        return []

    rt._connect_taint = connect_taint  # type: ignore[method-assign]
    rt._taint_body = taint_body  # type: ignore[method-assign]
    old = RetainedConn(rt.ops, "taint", FakeConn("taint-old"), "taint")
    old.poisoned = True
    old.closed = True
    rt.taint = old
    return rt, made, gate


def test_cp7b_green_s2_concurrent_taint_reconnect_opens_one_connection() -> None:
    async def scenario() -> tuple[list[Any], list[FakeConn], Any]:
        rt, made, gate = _runtime_with_unusable_taint()
        first = asyncio.ensure_future(rt.taint_read(BOUND_S))
        second = asyncio.ensure_future(rt.taint_read(BOUND_S))
        for _ in range(5):                       # both callers reach the reconnect point
            await asyncio.sleep(0)
        gate.set()
        results = await asyncio.wait_for(asyncio.gather(first, second), BOUND_S)
        await rt.ops.join(BOUND_S)
        return list(results), made, rt.taint

    results, made, current = asyncio.run(scenario())
    assert all(r is not None for r in results), results
    assert len(made) == 1, f"{len(made)} replacement taint connections were opened"
    assert current is not None and current.conn is made[0]


def test_cp7b_green_s2_control_single_reader_reconnects_once() -> None:
    async def scenario() -> tuple[Any, list[FakeConn]]:
        rt, made, gate = _runtime_with_unusable_taint()
        gate.set()
        result = await asyncio.wait_for(rt.taint_read(BOUND_S), BOUND_S)
        return result, made

    result, made = asyncio.run(scenario())
    assert result is not None and len(made) == 1


# ------------------------------------------------------------------------------------- S3

class _Cursor:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    async def fetchall(self) -> list[tuple[Any, ...]]:
        return self._rows


class _RotateConn:
    """Rotate statements in order: line read, integrations FOR UPDATE, retire, insert."""

    def __init__(self, commit_error: BaseException | None) -> None:
        self.calls = 0
        self.commit_error = commit_error
        self.closed = False

    async def set_autocommit(self, _value: bool) -> None:
        return None

    async def execute(self, _query: Any, _params: Any = None) -> _Cursor:
        self.calls += 1
        return _Cursor([("LINE-1",)] if self.calls == 1 else [])

    async def commit(self) -> None:
        if self.commit_error is not None:
            raise self.commit_error

    async def close(self) -> None:
        self.closed = True


def _rotate(monkeypatch: pytest.MonkeyPatch, commit_error: BaseException | None) -> Any:
    conn = _RotateConn(commit_error)

    async def fake_connect(*_a: Any, **_k: Any) -> _RotateConn:
        return conn

    async def fake_guard(*_a: Any, **_k: Any) -> None:
        return None

    monkeypatch.setattr(vb_runtime, "admin_op_connect", fake_connect)
    monkeypatch.setattr("haloflow.synthetic.guard.guard_async", fake_guard)
    rt = VbRuntime.for_test(token="t" * 64)
    rt.credential_id = __import__("uuid").uuid4()
    rt._schema = "s"
    rt._expected = "x"

    async def run() -> None:
        await rt._rotate()

    try:
        asyncio.run(run())
    except SyntheticRefused as exc:
        return exc.code, conn
    except Exception as exc:  # noqa: BLE001 - the row reports which class escaped
        return type(exc).__name__, conn
    return None, conn


def test_cp7b_green_s3_rotate_commit_connection_loss_is_credential_uncertain(
        monkeypatch: pytest.MonkeyPatch) -> None:
    code, conn = _rotate(monkeypatch, psycopg.OperationalError("server closed the connection"))
    assert conn.calls == 4, conn.calls                # every statement ran; COMMIT failed
    assert code == "VOICE_CREDENTIAL_UNCERTAIN", code
    assert conn.closed


def test_cp7b_green_s3_control_rotate_commit_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    code, conn = _rotate(monkeypatch, None)
    assert (code, conn.calls, conn.closed) == (None, 4, True)


def test_cp7b_green_s3_control_pre_commit_refusal_keeps_its_code(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """A refusal raised before COMMIT (here: no line) keeps its own code; only an uncertain
    COMMIT becomes VOICE_CREDENTIAL_UNCERTAIN."""
    conn = _RotateConn(None)

    async def fake_connect(*_a: Any, **_k: Any) -> _RotateConn:
        return conn

    async def fake_guard(*_a: Any, **_k: Any) -> None:
        return None

    async def no_line(_q: Any, _p: Any = None) -> _Cursor:
        conn.calls += 1
        return _Cursor([])

    monkeypatch.setattr(vb_runtime, "admin_op_connect", fake_connect)
    monkeypatch.setattr("haloflow.synthetic.guard.guard_async", fake_guard)
    conn.execute = no_line  # type: ignore[method-assign]
    rt = VbRuntime.for_test(token="t" * 64)
    rt.credential_id = __import__("uuid").uuid4()
    rt._schema = "s"
    rt._expected = "x"
    with pytest.raises(SyntheticRefused) as info:
        asyncio.run(rt._rotate())
    assert info.value.code == "VOICE_LINE_INVALID"


# ------------------------------------------------------------------------------------- S4

class _FenceCursor:
    def __init__(self, row: tuple[Any, ...]) -> None:
        self._row = row

    async def fetchone(self) -> tuple[Any, ...]:
        return self._row


class _FenceConn:
    """A healthy kv session (labelled fake I/O) whose fence query answers `held`. It counts
    every statement, so a check that touches the session is visible."""

    def __init__(self, held: bool) -> None:
        self.held = held
        self.executes = 0
        self.closed = False

    async def execute(self, _query: Any, _params: Any = None) -> _FenceCursor:
        self.executes += 1
        return _FenceCursor((self.held,))

    async def close(self) -> None:
        self.closed = True


def _fence_runtime(held: bool) -> tuple[VbRuntime, _FenceConn, list[str]]:
    rt = VbRuntime.for_test()
    stops: list[str] = []
    rt._request_stop = stops.append
    rt.target_oid = 1
    conn = _FenceConn(held)
    rt.kv = RetainedConn(rt.ops, "kv", conn, "kv",
                         on_poison=lambda: stops.append("on_poison"))
    return rt, conn, stops


def test_cp7b_green_s4_negative_fence_poisons_kv_sticky_without_closing() -> None:
    """Design 2.1/3.4 (Codex d989d6f4 R1): a completed check that observes the lock not held
    poisons kv like an error or deadline. Each step is asserted where it happens."""

    async def scenario() -> None:
        rt, conn, stops = _fence_runtime(held=False)
        kv = rt.kv
        assert kv is not None
        # step 1: the negative observation
        assert await asyncio.wait_for(rt.fence(), BOUND_S) is False
        assert conn.executes == 1
        assert kv.poisoned is True, "a negative fence result left kv unpoisoned"
        assert vb_runtime.LEASE_LOST in stops
        assert kv.closed is False and conn.closed is False, "kv was closed early"
        # step 2: a later check answers False without executing its body
        assert await asyncio.wait_for(rt.fence(), BOUND_S) is False
        assert conn.executes == 1, "a later fence touched the poisoned session"
        assert kv.closed is False and conn.closed is False
        # step 3: only the lease step closes it
        await asyncio.wait_for(rt.ops.join(BOUND_S), BOUND_S)
        await rt.close_kv()
        assert kv.closed is True and conn.closed is True

    asyncio.run(scenario())


def test_cp7b_green_s4_control_positive_fence_stays_usable() -> None:
    """Control: a check that observes the lock held passes, poisons nothing, requests no stop,
    and the next check runs its body again."""

    async def scenario() -> None:
        rt, conn, stops = _fence_runtime(held=True)
        kv = rt.kv
        assert kv is not None
        assert await asyncio.wait_for(rt.fence(), BOUND_S) is True
        assert (conn.executes, kv.poisoned, stops) == (1, False, [])
        assert await asyncio.wait_for(rt.fence(), BOUND_S) is True
        assert (conn.executes, kv.poisoned, stops, kv.closed) == (2, False, [], False)

    asyncio.run(scenario())
