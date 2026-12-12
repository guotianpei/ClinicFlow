"""The voice runtime of the synthetic simulator (VB1 CP7b, design v1r4 2-4). SYNTHETIC ONLY.

This module holds the per-lifespan pieces that do not depend on the served application:

- `EffectiveClock` (2.3): one monotone activation clock per lifespan, `max(base(), last)`,
  starting at the rotation floor; every command, lease, slot and credential time uses it.
- `VoiceStop` (3.3): the voice producer's stop, joining the SAME task objects across attempts.
- `run_loop` (3.2): the recover / abandon / handoff / late loops on one stop event.
- `VbRuntime`: the lifecycle's voice state (`lifecycle.voice`), registered before anything is
  acquired (3.1) so that a partial start is always cleaned up by the normal drain.

`BOOK_PAUSE` and `GATEWAY_COMMIT_PAUSE` are test-only seams (None in every non-test process).
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime, timedelta
from typing import Any, Final

from haloflow.synthetic.vb_admin import OpSupervisor, RetainedConn

#: the K_V advisory-lock class (objid = the target database oid, objsubid 2): one voice
#: lifespan per installed database.
K_V_CLASS: Final = 0x5642_3156                     # "VB1V"
LOOP_CADENCE_S: Final = {"recover": 2.0, "handoff": 5.0, "late": 5.0, "abandon": 10.0}
LOOPS: Final = ("recover", "abandon", "handoff", "late")
ONE_US: Final = timedelta(microseconds=1)
CLOCK_BEHIND_S: Final = 5.0

# Test-only seams (None in production; never assigned by any src module).
BOOK_PAUSE: Callable[[str], Awaitable[None]] | None = None
GATEWAY_COMMIT_PAUSE: Callable[[str], Awaitable[None]] | None = None


async def book_pause(point: str) -> None:
    hook = BOOK_PAUSE
    if hook is not None:
        await hook(point)


async def gateway_commit_pause(name: str) -> None:
    hook = GATEWAY_COMMIT_PAUSE
    if hook is not None:
        await hook(name)


def lifespan_id() -> str:
    return uuid.uuid4().hex[:12]


class EffectiveClock:
    """`max(base(), last)`, never below the floor and never moving backwards (2.3)."""

    def __init__(self, base: Callable[[], datetime], floor: datetime) -> None:
        self._base = base
        self._last = floor

    def __call__(self) -> datetime:
        now = self._base()
        if now > self._last:
            self._last = now
        return self._last

    def bump(self, at_least: datetime) -> datetime:
        self()
        if at_least > self._last:
            self._last = at_least
        return self._last

    def __repr__(self) -> str:
        return "EffectiveClock()"


class VoiceStopIncomplete(Exception):
    """A voice loop task did not end within the producer budget (closed, no detail)."""


class VoiceStop:
    """The voice producer's stop (3.3). Each attempt always sets `stop`; with no task created it
    returns at once. Otherwise: grace `0.5 B` (first attempt only), cancel the remaining, join
    `0.4 B`, raise `VoiceStopIncomplete` if any task is left. A cancelled attempt cancels its
    children and re-raises; the retry skips the grace and joins the SAME tasks."""

    def __init__(self, stop: asyncio.Event, tasks: Callable[[], Sequence[asyncio.Task[Any]]],
                 budget: float) -> None:
        self._stop = stop
        self._tasks_fn = tasks
        self._tasks: list[asyncio.Task[Any]] | None = None
        self._budget = float(budget)
        self._attempted = False

    async def __call__(self) -> None:
        self._stop.set()
        if self._tasks is None:
            self._tasks = list(self._tasks_fn())
        tasks = self._tasks
        if not tasks:
            return None
        first = not self._attempted
        self._attempted = True
        try:
            if first:
                await asyncio.wait(tasks, timeout=0.5 * self._budget)
            remaining = [t for t in tasks if not t.done()]
            for t in remaining:
                t.cancel()
            if remaining:
                await asyncio.wait(remaining, timeout=0.4 * self._budget)
        except asyncio.CancelledError:
            for t in tasks:
                if not t.done():
                    t.cancel()
            raise
        if any(not t.done() for t in tasks):
            raise VoiceStopIncomplete()
        return None


async def run_loop(name: str, step: Callable[[], Awaitable[Any]], interval: float,
                   stop: asyncio.Event, request_stop: Callable[[str], Any]) -> None:
    """One voice loop (3.2). A step's Exception is caught; the cadence wait is bounded and a
    cadence timeout is not a crash; a task ending while `stop` is unset requests the stop."""
    try:
        while not stop.is_set():
            with contextlib.suppress(Exception):
                await step()
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(interval):
                    await stop.wait()
    finally:
        if not stop.is_set():
            request_stop("VOICE_WORKER_FAILED")


class VbRuntime:
    """The voice state of one lifecycle (`lifecycle.voice`). Created holding nothing; every
    acquisition is recorded on it by the statement that acquires it (3.1)."""

    def __init__(self, *, application_name: str, lifespan: str | None = None) -> None:
        self.lifespan = lifespan or lifespan_id()
        self.base_name = application_name
        self.application_name = f"{application_name}/v{self.lifespan}"
        self.worker_id = f"vb1sim-{self.lifespan}"
        self.credential_id: uuid.UUID | None = None
        self._token: str | None = None
        self.clock: EffectiveClock | None = None
        self.ops = OpSupervisor()
        self.kv: RetainedConn[Any] | None = None
        self.taint: RetainedConn[Any] | None = None
        self.tasks: dict[str, asyncio.Task[Any]] = {}
        self.stop = asyncio.Event()
        self.events: list[str] = []
        self.service: Any = None
        self.adapter: Any = None
        self.sim: Any = None
        self.ingress: Any = None
        self.lease: Any = None
        self.target_oid: int | None = None
        self.line_id: str | None = None
        self.binding: Any = None

    @classmethod
    def for_test(cls, *, token: str | None = None, application_name: str = "test"
                 ) -> VbRuntime:
        runtime = cls(application_name=application_name)
        runtime._token = token
        return runtime

    @property
    def token(self) -> str | None:
        return self._token

    def name(self, suffix: str = "") -> str:
        return self.application_name + (f"/{suffix}" if suffix else "")

    def __repr__(self) -> str:
        return (f"VbRuntime(lifespan={self.lifespan!r}, credential="
                f"{'set' if self.credential_id is not None else 'none'})")

    __str__ = __repr__
