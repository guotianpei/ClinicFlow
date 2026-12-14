"""Supervised administrative operations of the voice runtime (VB1 CP7b, design v1r4 3.4).
SYNTHETIC ONLY.

psycopg's `AsyncConnection.wait` answers a cancellation while ACTIVE by awaiting its own cancel
round trip and a further result wait before it re-raises, so a timeout around an operation
cannot return at its deadline. Every administrative operation therefore runs as ONE owned task:

- `OpSupervisor.run` waits for that task with `asyncio.wait(..., timeout=budget)`, which never
  awaits the task's cancellation. At the deadline the operation is marked abandoned, cancelled
  WITHOUT being awaited, and the caller gets `AdminDeadline` at its budget. A cancelled caller
  abandons the operation the same way and re-raises.
- The task stays in `pending` until it really ends; quiescence joins `pending`. Its outcome is
  always retrieved by a done-callback; an abandoned operation's exception is recorded as its
  class name only (no message, no traceback, no "never retrieved" channel).
- A retained connection (`kv`, `taint`) is adopted only by a body that sees `op.abandoned` unset,
  with no await between that check and the adoption; a late or cancelled acquisition is closed.
- Each use of a retained connection is itself an owned operation. The per-connection lock is
  acquired INSIDE the operation task, so serialisation belongs to the operation for its whole
  life, never to its caller. The budget runs from call entry and covers the lock wait. A missed
  budget (active or still queued) poisons the connection: kv is treated as lost (the owner's
  `on_poison` requests the stop) and kept open until the lease step; taint is closed after its
  active use ends. A caller cancellation alone abandons the operation but does not poison.

`TAIL_HOLD` and `BODY_HOLD` are test-only seams (None in every non-test process).
"""

from __future__ import annotations

import asyncio
import contextlib
import math
import time
from collections.abc import Awaitable, Callable
from typing import Any, Final, Generic, TypeVar

import psycopg
from psycopg.conninfo import make_conninfo

from haloflow.synthetic.dsn import AdminEndpoint
from haloflow.synthetic.errors import SyntheticRefused

T = TypeVar("T")

ADMIN_OP_S: Final = 2
FENCE_S: Final = 1
TAINT_READ_S: Final = 1
MIN_LIBPQ: Final = 170000
CHECK_INTERVAL_MS: Final = 200

# Test-only seams (None in production; never assigned by any src module).
TAIL_HOLD: Callable[[str], Awaitable[None]] | None = None
BODY_HOLD: Callable[[str], Awaitable[None]] | None = None


class AdminDeadline(Exception):
    """An administrative operation missed its caller-facing budget (closed, no detail)."""


class Poisoned(Exception):
    """A retained connection that is poisoned or closed answered without touching its session."""


class Op:
    """The per-operation flags shared between the caller side and the operation task."""

    __slots__ = ("abandoned", "name")

    def __init__(self, name: str) -> None:
        self.name = name
        self.abandoned = False

    def __repr__(self) -> str:
        return f"Op({self.name!r}, abandoned={self.abandoned})"


async def tail_hold(name: str) -> None:
    hook = TAIL_HOLD
    if hook is not None:
        await hook(name)


async def body_hold(name: str) -> None:
    hook = BODY_HOLD
    if hook is not None:
        await hook(name)


class OpSupervisor:
    """Owns every administrative operation task of one voice lifespan."""

    def __init__(self) -> None:
        self.pending: set[asyncio.Task[Any]] = set()
        self.errors: list[str] = []
        self._ops: dict[asyncio.Task[Any], Op] = {}

    def _done(self, task: asyncio.Task[Any]) -> None:
        self.pending.discard(task)
        op = self._ops.pop(task, None)
        if task.cancelled():
            return
        exc = task.exception()                      # always retrieved
        if exc is not None and op is not None and op.abandoned:
            self.errors.append(type(exc).__name__)

    def spawn(self, name: str, body: Callable[[Op], Awaitable[T]]) -> tuple[Op, asyncio.Task[T]]:
        op = Op(name)
        task: asyncio.Task[T] = asyncio.get_running_loop().create_task(_call(body, op))
        self.pending.add(task)
        self._ops[task] = op
        task.add_done_callback(self._done)
        return op, task

    def track(self, name: str, coro_fn: Callable[[], Awaitable[Any]]) -> None:
        """Own a disposal task (joined at quiescence like every operation)."""
        self.spawn(name, lambda _op: coro_fn())

    async def wait_for(self, op: Op, task: asyncio.Task[T], timeout: float,
                       orphan: Callable[[T], None] | None = None) -> T:
        try:
            done, _ = await asyncio.wait({task}, timeout=max(0.0, timeout))
        except asyncio.CancelledError:
            op.abandoned = True
            task.cancel()
            # The task may already have finished before this caller resumed (cancel() is then
            # a no-op): its result is handed to `orphan` for disposal, never dropped.
            if (orphan is not None and task.done() and not task.cancelled()
                    and task.exception() is None):
                orphan(task.result())
            raise
        if not done:
            op.abandoned = True
            task.cancel()
            raise AdminDeadline(op.name)
        return task.result()

    async def run(self, name: str, body: Callable[[Op], Awaitable[T]], budget: float,
                  orphan: Callable[[T], None] | None = None) -> T:
        op, task = self.spawn(name, body)
        return await self.wait_for(op, task, budget, orphan)

    async def join(self, timeout: float) -> bool:
        """True when every owned operation (abandoned ones included) has ended in time."""
        if self.pending:
            await asyncio.wait(set(self.pending), timeout=max(0.0, timeout))
        return not self.pending


async def _call(body: Callable[[Op], Awaitable[T]], op: Op) -> T:
    return await body(op)


class RetainedConn(Generic[T]):
    """A retained administrative connection (`kv` or `taint`)."""

    def __init__(self, sup: OpSupervisor, name: str, conn: Any, kind: str,
                 on_poison: Callable[[], None] | None = None) -> None:
        if kind not in ("kv", "taint"):
            raise ValueError("kind")
        self._sup = sup
        self.name = name
        self.conn = conn
        self.kind = kind
        self.poisoned = False
        self.closed = False
        self.on_poison = on_poison
        self._lock = asyncio.Lock()

    def __repr__(self) -> str:
        return (f"RetainedConn({self.kind}, poisoned={self.poisoned}, closed={self.closed})")

    def _poison(self) -> None:
        if self.poisoned:
            return
        self.poisoned = True
        if self.kind == "taint":
            self._sup.track(f"{self.name}-dispose", self._dispose_after_use)
        if self.on_poison is not None:
            self.on_poison()

    def invalidate(self) -> None:
        """A use that completed with a negative server observation (kv: the fence found the
        lock not held): the same sticky, idempotent poison as an error or a missed deadline.
        Nothing is closed here; a kv keeps its session until the lease step (3.4)."""
        self._poison()

    async def _dispose_after_use(self) -> None:
        async with self._lock:                    # waits for the active use to end
            await self._close()

    async def _close(self) -> None:
        if self.closed:
            return
        self.closed = True
        with contextlib.suppress(Exception):       # disposal is best effort
            await self.conn.close()

    async def use(self, op_name: str, body: Callable[[Any, Op], Awaitable[Any]],
                  budget: float) -> Any:
        # A poisoned connection answers at once only when no operation still owns the session;
        # a use queued behind a live (abandoned) operation waits for it to end first (3.4).
        if self.closed or (self.poisoned and not self._lock.locked()):
            raise Poisoned(op_name)
        entry = time.monotonic()

        async def guarded(op: Op) -> Any:
            async with self._lock:                 # owned by THIS operation task
                if self.poisoned or self.closed or op.abandoned:
                    raise Poisoned(op_name)
                return await body(self.conn, op)

        op, task = self._sup.spawn(op_name, guarded)
        try:
            return await self._sup.wait_for(op, task, budget - (time.monotonic() - entry))
        except Poisoned:
            raise
        except Exception:
            # a missed deadline, or the session failing under the use (involuntary loss, a
            # server error): the connection is not trusted again (kv: lease lost; taint: closed
            # after the use, the next read reconnects)
            self._poison()
            raise

    @property
    def busy(self) -> bool:
        """An operation currently owns the session (its use has not ended)."""
        return self._lock.locked()

    async def lease_close(self) -> None:
        """kv only: the lease step's close (the session end releases the advisory lock)."""
        if self.kind != "kv":
            raise ValueError("lease_close is the kv lease step")
        await self._close()

    async def close_owned(self) -> None:
        """taint only: the pool step's close, after any active use ends."""
        async with self._lock:
            await self._close()


async def acquire(sup: OpSupervisor, name: str, connect: Callable[[Op], Awaitable[Any]],
                  budget: float, *, kind: str,
                  on_poison: Callable[[], None] | None = None) -> RetainedConn[Any]:
    """Acquire a retained connection. Transfer rule: adopted only when the operation is not
    abandoned at the moment the connection exists (no await between check and adoption); a late
    or cancelled acquisition is closed (for kv the session end releases a lock never adopted).
    A caller cancelled after the acquisition finished but before it resumed never adopts the
    result: the connection is closed by an owned disposal operation (joined at quiescence)."""

    async def body(op: Op) -> RetainedConn[Any] | None:
        conn = await connect(op)
        if op.abandoned:
            with contextlib.suppress(Exception):
                await conn.close()
            return None
        return RetainedConn(sup, name, conn, kind, on_poison)

    def orphan(held: RetainedConn[Any] | None) -> None:
        if held is not None:
            sup.track(f"{name}-orphan", held._close)

    held = await sup.run(name, body, budget, orphan)
    if held is None:                               # pragma: no cover - abandoned is raised
        raise AdminDeadline(name)
    return held


def check_driver() -> None:
    """The cancel-safe libpq path is required (libpq >= 17 and psycopg cancel_safe)."""
    try:
        ok = psycopg.pq.version() >= MIN_LIBPQ and bool(psycopg.capabilities.has_cancel_safe())
    except Exception:                              # noqa: BLE001
        ok = False
    if not ok:
        raise SyntheticRefused("VOICE_DRIVER_UNSUPPORTED")


def driver_identity() -> dict[str, Any]:
    return {"psycopg": psycopg.__version__, "impl": psycopg.pq.__impl__,
            "libpq": psycopg.pq.version()}


async def admin_op_connect(endpoint: AdminEndpoint, budget: float, *, read_only: bool,
                           application_name: str, db: str | None = None
                           ) -> psycopg.AsyncConnection[Any]:
    """The operation connection: server options bound to the budget, then the same endpoint and
    version attestation as `attest.admin_connect` (same refusal codes). Closed on any failure."""
    ms = int(budget * 1000)
    options = (f"-c statement_timeout={ms} -c lock_timeout={ms}"
               f" -c idle_in_transaction_session_timeout={ms}"
               f" -c client_connection_check_interval={CHECK_INTERVAL_MS}"
               f" -c default_transaction_read_only={'on' if read_only else 'off'}")
    target = db or endpoint.target
    conninfo = make_conninfo(endpoint.conninfo(target), application_name=application_name,
                             connect_timeout=max(1, math.ceil(budget)), options=options)
    conn = await psycopg.AsyncConnection.connect(conninfo, autocommit=True)
    try:
        cur = await conn.execute(
            "SELECT pg_catalog.host(pg_catalog.inet_server_addr()),"
            " pg_catalog.current_setting('port'), pg_catalog.current_database(),"
            " pg_catalog.current_setting('server_version_num')::int")
        row = await cur.fetchone()
        addr, port, current, version = row if row is not None else (None, None, None, None)
        if (addr is not None and addr not in ("127.0.0.1", "::1")) \
                or str(port) != str(endpoint.port) or current != target:
            raise SyntheticRefused("TARGET_MISMATCH")
        if version is None or int(version) < 170000:
            raise SyntheticRefused("SERVER_VERSION_UNSUPPORTED")
    except BaseException:
        await conn.close()
        raise
    return conn
