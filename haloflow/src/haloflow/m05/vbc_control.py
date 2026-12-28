"""vbc control host: the run-dir unix socket of a running `vbc_serve` (plan v1r3 sections 1.3
rows 2/6/7/8, 1.4, 1.5 and 6). SYNTHETIC ONLY.

CP-O green: the contract below was frozen by the CP-O red tests (Codex ACCEPT b64dae00 at
26c386c: tests/synthetic/test_vbc_control.py, test_vbc_ops_postgres.py and their helpers).
`vbc_runtime` starts the host in the vbc_serve lifespan only after `lc.start()` returned and the
lifecycle is RUNNING, and runs the `vbc_control_close` voice task (plan 1.5).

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

Green details (where the contract above is silent):
- Order of the per-request decision: line framing (TOO_LARGE, READ_TIMEOUT, MALFORMED when the
  peer ends the input without a newline), then `parse_request` (MALFORMED for UTF-8, strict JSON,
  non-object, missing or non-string `cmd`; UNKNOWN_CMD; then exact keys and types per command),
  then for an effectful command the admission point A. Inside that one synchronous block, after
  STOPPING and BUSY, the command's state precondition is checked (ALREADY_ARMED,
  ATTRIBUTION_CLOSED, HOLD_PENDING, NOT_CLOSED): a refusal there releases the count it just took
  (`http_leave()`) in the same block, creates no task and changes no state; TRACE `admission`
  carries the refusal code as its outcome. A refusal never reaches a command task.
- String arguments (`call_id`, `op_id`, `probe_record_id`) are non-empty JSON strings of at most
  MAX_ARG characters; anything else is MALFORMED.
- `reconcile` runs `ControlledTestService.reconcile` for the synthetic clinic; the pause
  `reconcile.between_ops` is passed to it as `between_ops` (awaited right after op 1 returned).
- A failed start raises `ControlStartFailed` (code CONTROL_START_FAILED) after removing only a
  socket this host bound (same inode); an existing object it did not create is never removed.
- The stop reply is handed to the kernel synchronously (`_write_now`: a non-blocking write on
  the connection's socket when the transport has nothing queued; any remainder through the
  transport). uvloop defers `transport.write` to a later loop iteration, so without this a loop
  wedged after `stop.replied` never sends the reply (O6e, run at 55ec17f).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import stat
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, NoReturn

SOCKET_NAME: Final = "vbc-control.sock"
MAX_REQUEST: Final = 1024
READ_DEADLINE_S: Final = 5.0
WRITE_S: Final = 1.0
JOIN_S: Final = 1.0
STOP_REASON: Final = "OPERATOR_STOP"
START_FAILED_REASON: Final = "CONTROL_START_FAILED"
#: the longest accepted string argument (green detail)
MAX_ARG: Final = 128
#: the umask the socket is bound under (mode 0600)
SOCKET_UMASK: Final = 0o177

NORMAL_COMMANDS: Final = ("status", "stop")
CONTROLLED_COMMANDS: Final = ("arm_a7", "arm_a6b", "release", "reconcile")
EFFECTFUL_COMMANDS: Final = CONTROLLED_COMMANDS
ATTRIBUTION_LATCH: Final = "attribution_hold"
BOOK_LATCH: Final = "book_hold"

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

_ARGS: Final = {"status": (), "stop": (), "arm_a7": (), "arm_a6b": ("call_id",),
                "release": ("latch",), "reconcile": ("op_id", "probe_record_id")}


class ControlRefused(ValueError):
    """A request refused before any effect; `code` is the reply's error code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ControlStartFailed(RuntimeError):
    """The control host could not start (green detail); `code` is CONTROL_START_FAILED."""

    def __init__(self, detail: str) -> None:
        super().__init__(f"{CONTROL_START_FAILED} {detail}")
        self.code = CONTROL_START_FAILED
        self.detail = detail


@dataclass(frozen=True)
class Request:
    cmd: str
    args: dict[str, str]


def _trace(event: str, **info: Any) -> None:
    hook = TRACE
    if hook is not None:
        hook(event, info)


def _malformed() -> NoReturn:
    raise ControlRefused(MALFORMED)


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            _malformed()
        out[key] = value
    return out


def _no_constant(_name: str) -> NoReturn:
    _malformed()


def parse_request(raw: bytes, *, controlled: bool) -> Request:
    """One request line (without its newline) -> Request, or ControlRefused(code)."""
    try:
        text = raw.decode("utf-8")
        obj = json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constant)
    except ControlRefused:
        raise
    except (UnicodeDecodeError, ValueError):
        _malformed()
    if not isinstance(obj, dict):
        _malformed()
    cmd = obj.get("cmd")
    if not isinstance(cmd, str):
        _malformed()
    if cmd not in _ARGS or (cmd in CONTROLLED_COMMANDS and not controlled):
        raise ControlRefused(UNKNOWN_CMD)
    names = _ARGS[cmd]
    if set(obj) != {"cmd", *names}:
        _malformed()
    args: dict[str, str] = {}
    for name in names:
        value = obj[name]
        if not isinstance(value, str) or not 1 <= len(value) <= MAX_ARG:
            _malformed()
        args[name] = value
    if cmd == "release" and args["latch"] != ATTRIBUTION_LATCH:
        _malformed()
    return Request(cmd, args)


def _line(obj: dict[str, Any]) -> bytes:
    return json.dumps(obj, separators=(",", ":"), sort_keys=True).encode() + b"\n"


def _write_now(writer: asyncio.StreamWriter, data: bytes) -> None:
    """Hand `data` to the kernel before returning when the transport holds nothing queued: an
    event loop may defer `transport.write` to a later iteration (uvloop queues every write),
    and the stop reply must leave even if the loop never runs again (CP-O O6e). The socket is
    non-blocking; whatever the kernel does not take now (or any error) goes through the
    transport as usual, so the byte order is kept."""
    sock = writer.get_extra_info("socket")
    if sock is not None and writer.transport.get_write_buffer_size() == 0:
        try:
            sent = os.write(sock.fileno(), data)
        except (BlockingIOError, InterruptedError):
            sent = 0
        except OSError:
            sent = 0                      # the transport reports the error on its own write
        data = data[sent:]
    if data:
        writer.write(data)


class _Framing(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


async def _read_line(reader: asyncio.StreamReader) -> bytes:
    """The request line without its newline (at most MAX_REQUEST bytes with it).

    The deadline is measured on time.monotonic(): the loop's timer may fire early (uvloop's
    libuv clock is cached at millisecond granularity, observed 0.4 ms early on CI run
    52141811627), so an early wake-up re-arms for the remainder and READ_TIMEOUT is never
    raised before READ_DEADLINE_S has elapsed. A cancelled read leaves unread bytes in the
    StreamReader buffer, so re-arming loses nothing."""
    buf = b""
    deadline = time.monotonic() + READ_DEADLINE_S
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError
        try:
            async with asyncio.timeout(left):
                chunk = await reader.read(MAX_REQUEST + 1 - len(buf))
        except TimeoutError:
            continue
        if not chunk:
            raise _Framing(MALFORMED)
        buf += chunk
        end = buf.find(b"\n")
        if end >= 0:
            if end + 1 > MAX_REQUEST:
                raise _Framing(TOO_LARGE)
            return buf[:end]
        if len(buf) >= MAX_REQUEST:
            raise _Framing(TOO_LARGE)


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
        self._server: asyncio.AbstractServer | None = None
        self._reading: set[asyncio.Task[Any]] = set()
        self._inode: int | None = None
        self._closed_acceptance = False
        self._closed = False

    @property
    def socket_path(self) -> Path:
        return self.run_dir / SOCKET_NAME

    # --- lifetime ------------------------------------------------------------------------------

    async def start(self) -> None:
        """Bind the socket (module docstring); ControlStartFailed on any failure."""
        path = self.socket_path
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            st = None
        except OSError as error:
            raise ControlStartFailed(f"lstat {type(error).__name__}") from None
        if st is not None:
            if not (stat.S_ISSOCK(st.st_mode) and st.st_uid == os.geteuid()):
                raise ControlStartFailed("existing path is not a uid-owned socket")
            try:
                os.unlink(path)
            except OSError as error:
                raise ControlStartFailed(f"unlink {type(error).__name__}") from None
        old = os.umask(SOCKET_UMASK)
        try:
            self._server = await asyncio.start_unix_server(self._connection, path=str(path))
        except OSError as error:
            raise ControlStartFailed(f"bind {type(error).__name__}") from None
        finally:
            os.umask(old)
        try:
            st = os.lstat(path)
            self._inode = st.st_ino
            if not (stat.S_ISSOCK(st.st_mode) and st.st_uid == os.geteuid()
                    and stat.S_IMODE(st.st_mode) == 0o600):
                raise ControlStartFailed("socket authority")
        except BaseException as error:
            self._server.close()
            self._server = None
            self._unlink_own()
            if isinstance(error, ControlStartFailed):
                raise
            if isinstance(error, OSError):
                raise ControlStartFailed(f"check {type(error).__name__}") from None
            raise
        _trace("host.started", path=str(path))

    def close_acceptance(self) -> None:
        """D2: no new connections; connections still reading are cancelled; commands untouched."""
        if self._closed_acceptance:
            return
        self._closed_acceptance = True
        if self._server is not None:
            self._server.close()
        for task in list(self._reading):
            task.cancel()
        _trace("acceptance.closed")

    async def aclose(self) -> None:
        """X (after STOPPED): commands are empty (D3); connections cancelled and joined
        (JOIN_S); the socket this host created is unlinked."""
        if self._closed:
            return
        self._closed = True
        assert not self.commands, "a control command outlived the drain"
        if self._server is not None:
            self._server.close()
        pending = [t for t in self.connections if not t.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.wait(pending, timeout=JOIN_S)
        self._unlink_own()
        _trace("host.closed")

    def _unlink_own(self) -> None:
        if self._inode is None:
            return
        inode, self._inode = self._inode, None
        with contextlib.suppress(OSError):
            st = os.lstat(self.socket_path)
            if stat.S_ISSOCK(st.st_mode) and st.st_ino == inode:
                os.unlink(self.socket_path)

    # --- connections ---------------------------------------------------------------------------

    async def _connection(self, reader: asyncio.StreamReader,
                          writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        assert task is not None
        self.connections.add(task)
        tid = id(task)
        _trace("conn.open", task=tid)
        cancelled = False
        try:
            await self._serve(task, reader, writer)
        except asyncio.CancelledError:
            cancelled = True
            raise
        except Exception:  # noqa: BLE001 - a connection error ends only this connection
            pass
        finally:
            self._reading.discard(task)
            writer.close()
            self.connections.discard(task)
            _trace("conn.close", task=tid, cancelled=cancelled)

    async def _reply(self, writer: asyncio.StreamWriter, obj: dict[str, Any]) -> None:
        writer.write(_line(obj))
        with contextlib.suppress(Exception):
            async with asyncio.timeout(WRITE_S):
                await writer.drain()

    async def _serve(self, task: asyncio.Task[Any], reader: asyncio.StreamReader,
                     writer: asyncio.StreamWriter) -> None:
        if self._closed_acceptance:
            return
        self._reading.add(task)
        try:
            raw = await _read_line(reader)
        except TimeoutError:
            self._reading.discard(task)
            await self._reply(writer, {"error": READ_TIMEOUT})
            return
        except _Framing as framing:
            self._reading.discard(task)
            await self._reply(writer, {"error": framing.code})
            return
        self._reading.discard(task)
        try:
            request = parse_request(raw, controlled=self.controlled)
        except ControlRefused as refused:
            _trace("conn.reader_done", task=id(task), cmd=None)
            await self._reply(writer, {"error": refused.code})
            return
        _trace("conn.reader_done", task=id(task), cmd=request.cmd)
        if request.cmd == "status":
            await self._reply(writer, self._status())
        elif request.cmd == "stop":
            self._stop(writer)
            with contextlib.suppress(Exception):
                async with asyncio.timeout(WRITE_S):
                    await writer.drain()
        else:
            await self._effectful(request, writer)

    # --- status and stop (inline) --------------------------------------------------------------

    def _status(self) -> dict[str, Any]:
        out: dict[str, Any] = {"state": "RUNNING" if self.lc.state == "RUNNING" else "STOPPING",
                               "mode": "controlled" if self.controlled else "normal",
                               "lifespan": self.lc.voice.lifespan}
        if self.controlled:
            staged = self.service.staged
            out["latches"] = {"a7_armed": bool(staged.a7_armed),
                              "attribution_closed": bool(staged.attribution_closed),
                              "book_held": bool(staged.book_held),
                              "a6b_pending": bool(staged.book_pending),
                              "a6b_result": self.service.a6b_result}
        return out

    def _stop(self, writer: asyncio.StreamWriter) -> None:
        """Synchronous (no await between request_stop and stop.replied; module docstring)."""
        self.lc.request_stop(STOP_REASON)
        _trace("stop.accepted")
        server = self.server_ref()
        if server is not None:
            server.should_exit = True
        _write_now(writer, _line({"stopping": True}))
        _trace("stop.replied")

    # --- effectful commands --------------------------------------------------------------------

    def _precondition(self, request: Request) -> str | None:
        staged = self.service.staged
        if request.cmd == "arm_a7":
            if staged.a7_armed:
                return ALREADY_ARMED
            if staged.attribution_closed:
                return ATTRIBUTION_CLOSED
        elif request.cmd == "arm_a6b":
            if staged.book_pending or staged.book_held:
                return HOLD_PENDING
        elif request.cmd == "release":
            if not staged.attribution_closed:
                return NOT_CLOSED
        elif request.cmd == "reconcile" and staged.attribution_closed:
            return ATTRIBUTION_CLOSED
        return None

    def _admit(self, request: Request) -> asyncio.Task[dict[str, Any]] | str:
        """Admission point A: one synchronous block (module docstring)."""
        if not self.lc.http_enter():
            _trace("admission", outcome=STOPPING, cmd=request.cmd)
            return STOPPING
        if self.slot is not None:
            self.lc.http_leave()
            _trace("admission", outcome=BUSY, cmd=request.cmd)
            return BUSY
        refusal = self._precondition(request)
        if refusal is not None:
            self.lc.http_leave()
            _trace("admission", outcome=refusal, cmd=request.cmd)
            return refusal
        task = asyncio.get_running_loop().create_task(self._run(request))
        self.slot = task
        self.commands.add(task)
        task.add_done_callback(self._command_done)
        _trace("admission", outcome="taken", cmd=request.cmd)
        _trace("cmd.create", task=id(task), cmd=request.cmd)
        return task

    def _command_done(self, task: asyncio.Task[Any]) -> None:
        """The ONLY place the count and the slot are released."""
        if self.slot is task:
            self.slot = None
        self.lc.http_leave()
        self.commands.discard(task)
        if task.cancelled():
            outcome = "cancelled"
        elif task.exception() is not None:
            outcome = "failed"
        else:
            outcome = "ok"
        _trace("cmd.done", task=id(task), cancelled=task.cancelled(), outcome=outcome)

    async def _effectful(self, request: Request, writer: asyncio.StreamWriter) -> None:
        admitted = self._admit(request)
        if isinstance(admitted, str):
            await self._reply(writer, {"error": admitted})
            return
        try:
            result = await asyncio.shield(admitted)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - a command that raised: FAILED
            await self._reply(writer, {"error": FAILED})
            return
        await self._reply(writer, result)

    async def _run(self, request: Request) -> dict[str, Any]:
        pause = COMMAND_PAUSE
        if pause is not None:
            await pause("command.start")
        service = self.service
        staged = service.staged
        if request.cmd == "arm_a7":
            staged.arm_a7()
            return {"armed": ATTRIBUTION_LATCH}
        if request.cmd == "arm_a6b":
            service.arm_a6b(request.args["call_id"])
            return {"armed": BOOK_LATCH, "call_id": request.args["call_id"]}
        if request.cmd == "release":
            staged.release_attribution()
            return {"released": ATTRIBUTION_LATCH}
        from haloflow.synthetic import vb_fixtures

        async def between_ops() -> None:
            hook = COMMAND_PAUSE
            if hook is not None:
                await hook("reconcile.between_ops")

        result = await service.reconcile(clinic_id=vb_fixtures.CLINIC_ID,
                                         op_id=request.args["op_id"],
                                         probe_record_id=request.args["probe_record_id"],
                                         between_ops=between_ops)
        return {"result": result}


__all__ = ["ALREADY_ARMED", "ATTRIBUTION_CLOSED", "ATTRIBUTION_LATCH", "BOOK_LATCH", "BUSY",
           "COMMAND_PAUSE", "CONTROLLED_COMMANDS", "CONTROL_START_FAILED", "EFFECTFUL_COMMANDS",
           "FAILED", "HOLD_PENDING", "JOIN_S", "MALFORMED", "MAX_ARG", "MAX_REQUEST",
           "NORMAL_COMMANDS", "NOT_CLOSED", "READ_DEADLINE_S", "READ_TIMEOUT", "SOCKET_NAME",
           "START_FAILED_REASON", "STOPPING", "STOP_REASON", "TOO_LARGE", "TRACE", "UNKNOWN_CMD",
           "WRITE_S", "ControlHost", "ControlRefused", "ControlStartFailed", "Request",
           "parse_request"]
