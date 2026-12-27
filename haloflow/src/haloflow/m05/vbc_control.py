"""vbc control host: the run-dir unix socket of a running `vbc_serve` (plan v1r3 sections 1.3
rows 2/6/7/8, 1.4, 1.5 and 6). SYNTHETIC ONLY.

CP-O RED SKELETON: the names and constants below are the CP-O contract the red tests pin; every
behaviour raises `NotImplementedError("VBC CP-O skeleton")`. `vbc_serve` does not start a host
yet (CP-O green starts it in the lifespan only after `lc.start()` returned RUNNING, and adds the
`vbc_control_close` voice task).

Contract (green):
- Socket `<VBC_RUN_DIR>/vbc-control.sock`, AF_UNIX, created under umask 0177 and checked 0600; an
  existing path is unlinked only while the run-dir lock is held and only if it is a uid-owned
  socket (a regular file or another object is never removed: CONTROL_START_FAILED).
- One request per connection: one JSON object terminated by a newline, at most MAX_REQUEST bytes
  including the newline, read within READ_DEADLINE_S; strict JSON (UTF-8, no duplicate keys,
  exact keys and types per command). One JSON reply line, written within WRITE_S.
- Commands. Normal mode: `{"cmd":"status"}`, `{"cmd":"stop"}`. Controlled mode adds
  `{"cmd":"arm_a7"}`, `{"cmd":"arm_a6b","call_id":<str>}`,
  `{"cmd":"release","latch":"attribution_hold"}`,
  `{"cmd":"reconcile","op_id":<str>,"probe_record_id":<str>}`. A controlled command in normal
  mode is UNKNOWN_CMD. `release` of any other latch (including `book_hold`) is MALFORMED.
- Connections are serviced concurrently (one task each, in `connections`); `status` and `stop`
  run inline in their connection task. `stop`: `lc.request_stop("OPERATOR_STOP")`, then
  `server.should_exit = True`, then `writer.write(b'{"stopping":true}\n')`, then
  TRACE `stop.replied`, with NO await between `request_stop` and `stop.replied` (the reply
  bytes are handed to the transport in the same loop step that closed admission; only then is
  the write drained and the connection closed); idempotent.
- The socket path's existing object is examined with `os.lstat` (type and `st_uid`); after
  bind the live socket is checked to be the uid's AF_UNIX socket with mode exactly 0600
  (created under umask 0177, whatever umask was inherited).
- Admission point A (effectful commands), one synchronous block: `lc.http_enter()` False ->
  STOPPING; slot busy -> `http_leave()`, BUSY; else take the slot, create the command task, add it
  to `commands`, attach the done-callback (slot free, `http_leave()`, discard) - the ONLY place
  the count is released. The connection task then awaits `asyncio.shield(task)`.
- `close_acceptance()` (D2, from the `vbc_control_close` voice task): close the server, cancel
  connections still in the reader phase; never touches `commands`.
- `aclose()` (X, after STOPPED): assert `commands` empty, cancel and join `connections` (JOIN_S),
  unlink the socket this host created.
- Replies (one JSON line, keys exactly as listed):
  - `status`: `{"state": "RUNNING"|"STOPPING", "mode": "normal"|"controlled", "lifespan": <L>}`;
    controlled mode adds `"latches": {"a7_armed": bool, "attribution_closed": bool,
    "book_held": bool, "a6b_pending": bool, "a6b_result": null|"END_RECORDED"|"INCONCLUSIVE"}`
    (the staged state, read live from the service);
  - `stop`: `{"stopping": true}`;
  - `arm_a7`: `{"armed": "attribution_hold"}`; refused ALREADY_ARMED (armed) or
    ATTRIBUTION_CLOSED (closed);
  - `arm_a6b`: `{"armed": "book_hold", "call_id": <id>}`; refused HOLD_PENDING while a hold is
    armed and not yet consumed, or in force;
  - `release`: `{"released": "attribution_hold"}`; refused NOT_CLOSED when not closed;
  - `reconcile`: `{"result": "LINKED"|"UNKNOWN"}`; refused ATTRIBUTION_CLOSED while closed;
  - any refusal: `{"error": <code>}`; a command task that raised: `{"error": "FAILED"}`.
- A refused request has no effect: no count taken, no command task, no staged-state change.

Test seams (production calls them only when set; they observe, never decide):
- `COMMAND_PAUSE(name)`, awaited at `"command.start"` (every effectful command task),
  `"reconcile.between_ops"` (after `/ctl` op 1 read_canonical, before the adapter list) and
  `"close.before_acceptance"` (in the `vbc_control_close` voice task, after `voice.stop` is set
  and before `close_acceptance()`; the D0-to-D2 barrier of Codex CPO-D5. If VoiceStop's grace
  cancels the task there, `close_acceptance()` still runs before the cancellation propagates);
- `TRACE(event, info)` at `conn.open` (`task`), `conn.reader_done` (`task`, `cmd`),
  `conn.close` (`task`, `cancelled`), `cmd.create` (`task`, `cmd`), `cmd.done` (`task`,
  `cancelled`, `outcome` = "ok" | "failed" | "cancelled"; emitted at the END of the
  done-callback, after the slot is freed and `http_leave()` ran), `admission` (`outcome` =
  "taken" | "STOPPING" | "BUSY", `cmd`), `stop.accepted`, `stop.replied`, `acceptance.closed`,
  `host.started`, `host.closed`. `task` is `id()` of the asyncio task.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

SKELETON: Final = "VBC CP-O skeleton"

SOCKET_NAME: Final = "vbc-control.sock"
MAX_REQUEST: Final = 1024
READ_DEADLINE_S: Final = 5.0
WRITE_S: Final = 1.0
JOIN_S: Final = 1.0
STOP_REASON: Final = "OPERATOR_STOP"
START_FAILED_REASON: Final = "CONTROL_START_FAILED"

NORMAL_COMMANDS: Final = ("status", "stop")
CONTROLLED_COMMANDS: Final = ("arm_a7", "arm_a6b", "release", "reconcile")
EFFECTFUL_COMMANDS: Final = CONTROLLED_COMMANDS
ATTRIBUTION_LATCH: Final = "attribution_hold"

# reply error codes
STOPPING: Final = "STOPPING"
BUSY: Final = "BUSY"
FAILED: Final = "FAILED"
MALFORMED: Final = "MALFORMED"
UNKNOWN_CMD: Final = "UNKNOWN_CMD"
TOO_LARGE: Final = "TOO_LARGE"
READ_TIMEOUT: Final = "READ_TIMEOUT"
ALREADY_ARMED: Final = "ALREADY_ARMED"
ATTRIBUTION_CLOSED: Final = "ATTRIBUTION_CLOSED"
HOLD_PENDING: Final = "HOLD_PENDING"
NOT_CLOSED: Final = "NOT_CLOSED"
CONTROL_START_FAILED: Final = "CONTROL_START_FAILED"

COMMAND_PAUSE: Callable[[str], Awaitable[None]] | None = None
TRACE: Callable[[str, dict[str, Any]], None] | None = None


class ControlRefused(ValueError):
    """A request refused before any effect; `code` is the reply's error code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Request:
    cmd: str
    args: dict[str, str]


def parse_request(raw: bytes, *, controlled: bool) -> Request:
    """One request line (without its newline) -> Request, or ControlRefused(code)."""
    raise NotImplementedError(SKELETON)


class ControlHost:
    """Owner of the acceptor, the connection tasks, the command tasks and the effect slot."""

    def __init__(self, lc: Any, *, run_dir: Path, server_ref: Callable[[], Any], service: Any,
                 controlled: bool) -> None:
        self.lc = lc
        self.run_dir = run_dir
        self.server_ref = server_ref
        self.service = service
        self.controlled = controlled
        self.connections: set[Any] = set()
        self.commands: set[Any] = set()
        self.slot: Any = None

    @property
    def socket_path(self) -> Path:
        return self.run_dir / SOCKET_NAME

    async def start(self) -> None:
        raise NotImplementedError(SKELETON)

    def close_acceptance(self) -> None:
        raise NotImplementedError(SKELETON)

    async def aclose(self) -> None:
        raise NotImplementedError(SKELETON)
