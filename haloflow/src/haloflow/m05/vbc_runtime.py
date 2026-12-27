"""vbc G-WIRE (CP-R): the production composition of `vbc_serve` over the synthetic voice
lifecycle. SYNTHETIC / TEST ONLY.

CP-R green: the contract below was frozen by the CP-R red tests (Codex ACCEPT b20e298f at
46d4b0b: `tests/synthetic/test_vbc_wire_postgres.py` and the V8 amendment of
`tests/m05/test_vbc_serve.py`).

Governing: plan claude_vbc-gwire-gops-plan-v1r3-2026-12-24.md sections 1.3, 4, 5 and 6 (W-R1);
Codex ALIGN 2dab45a3. CP-R shipped no control host. vbc G-OPS CP-O (frozen by the CP-O red
tests, Codex ACCEPT b64dae00 at 26c386c) adds it: the lifespan starts `vbc_control.ControlHost`
only after `lc.start()` returned and the lifecycle is RUNNING; a failed start requests the stop
`CONTROL_START_FAILED`, awaits it and re-raises (`vbc_serve: failed: start CONTROL_START_FAILED`,
exit 1); after STOPPED the lifespan awaits `host.aclose()`; the extension adds the voice task
`vbc_control_close` (D2: `host.close_acceptance()`), so `voice.tasks` is the seven loops plus it.

Contract (frozen by the CP-R red tests):
- `load_config(environ) -> VbcConfig` reads the vbc variables ONCE, before any database or
  network I/O (it reads the two files and stats the run directory, nothing else). Every refusal
  is a `VbcConfigRefused` (a `vbc_serve.LaunchRefused`) whose message is exactly its code, never
  a value from the environment or a file:
  - `VBC_ORG_INVALID`: `VBC_VAPI_ORG_ID` absent, empty, or not a lower-case canonical UUID;
  - `VBC_ASSISTANT_FILE_INVALID`: `VBC_ASSISTANT_FILE` absent, not an absolute path, unreadable,
    not strict UTF-8 JSON (duplicate keys, NaN/Infinity refused), or not exactly
    `{"schema_version": 1, "assistant_id": <uuid>, "phone_number_id": <uuid>}` (JSON integer 1,
    lower-case canonical UUID strings, no other key);
  - `VBC_DISPLAY_MAP_INVALID`: `VBC_DISPLAY_MAP` absent or refused by
    `vbc_vapi.load_display_map`;
  - `VBC_RUN_DIR_INVALID`: `VBC_RUN_DIR` absent, relative, with a symlink component, not a
    directory, not owned by the effective uid, or not mode 0700.
- The run-dir lock `LOCK_NAME` (0600, `flock LOCK_EX|LOCK_NB`) is taken in the app lifespan
  before `lc.start()`; another holder gives `VBC_ALREADY_RUNNING`. Its content
  `{"lifespan", "pid", "mode"}` is written once the lifespan is known and cleared (own content
  only) after the lifecycle stopped; the lock is released last.
- `route_settings(config, voice)` gives the Translator's settings: org id and ONE assistant route
  `{line_id: voice.line_id, clinic_id: vb_fixtures.CLINIC_ID, phone_number_id: <file>,
  token_sha256: sha256(voice.token)}` (plan 5, F3).
- `VbcCatalogGateways(rt, tenant_id)` (public `rt`, `tenant_id`; one public operation `call`):
  each call is ONE composed-catalogue statement `RUNTIME_KEYS[name]` (name `m05_vbc_<name>`) in
  its own guarded tenant transaction (principal capability `RUNTIME_CAPABILITY`); a name without
  a runtime key raises KeyError before any I/O (no resolver, transaction or statement call); a
  database error becomes `vb_runtime.GatewayError(sqlstate, message)`; an M01 refusal
  (`TenantDenied`, `CapabilityDenied`, `ActivationRefused`) propagates unchanged, with its
  reason code.
- `VbcVoiceExtension`: `wrap_adapter(tainted)` (normal: identity; controlled: a `StagedAdapter`),
  `owned_suffixes()` -> `OWNED_SUFFIXES`, `start(voice)` -> the vbc loop factories in
  `LOOP_CADENCE_S` (started in `voice.tasks` by `run_loop`, so D2's VoiceStop joins them; the
  hook `b3.start.voice.vbc` fires once they are registered). After the voice start it holds
  `mode`, `settings` (`route_settings`), `gateways` (`VbcCatalogGateways`) and `service`
  (`VbcService`; controlled: `ControlledTestService` over `vbc_controlled.ControlledGateways`).
- `construct_app(plan, environ=...)` returns the listener app with `app.state.lifecycle` and
  `app.state.vbc` (the extension). `vbc_serve.main` exit codes: 0 after an outside stop that
  drained; `EXIT_REFUSED` (2) for a configuration, run-dir lock or lifecycle start refusal
  (`vbc_serve: refused: <CODE>`); `EXIT_START_FAILED` (1) for any other start failure
  (`vbc_serve: failed: start`); `EXIT_RUNTIME_STOPPED` (1) when the lifecycle stopped itself;
  the inherited terminal path exits 3. A served run ends with one stderr line
  `vbc_serve: stopped: <disposition> <lc.stop_code> <result.reason>`; exit 0 iff the
  disposition is `drained` and the stop code RUNTIME_STOPPED.
- Signals (Codex REVISE 9e0fdc8a R-R1): the default serve builds `uvicorn.Config(app, host,
  port, lifespan="on", timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_S)` and
  `uvicorn.Server(config)`, and replaces `server.handle_exit` ON THE INSTANCE before
  `server.run()`: SIGINT/SIGTERM only schedule `lc.request_stop("SIGNAL")` on the server's event
  loop (`call_soon_threadsafe`); they do not set `should_exit` and are not recorded for re-raise,
  so the process exit code is vbc_serve's (never -15). A supervisor task started in the lifespan
  sets `server.should_exit` once the lifecycle has left RUNNING (any stop source). Hence the
  lifecycle's D3 step (`b3.stop.http`, budget `T_HTTP`) decides about in-flight requests:
  drained within T_HTTP -> the normal stop; not drained -> the inherited terminal path
  (`fatal: HTTP_NOT_DRAINED http`, exit 3) at D3 + T_HTTP, before uvicorn's graceful window
  (`GRACEFUL_SHUTDOWN_S`) could cancel a request.
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import hashlib
import json
import os
import re
import stat
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final, NoReturn

from haloflow.m05.vbc_serve import LaunchRefused

ORG_ENV: Final = "VBC_VAPI_ORG_ID"
ASSISTANT_FILE_ENV: Final = "VBC_ASSISTANT_FILE"
DISPLAY_MAP_ENV: Final = "VBC_DISPLAY_MAP"
RUN_DIR_ENV: Final = "VBC_RUN_DIR"

ORG_INVALID: Final = "VBC_ORG_INVALID"
ASSISTANT_FILE_INVALID: Final = "VBC_ASSISTANT_FILE_INVALID"
DISPLAY_MAP_INVALID: Final = "VBC_DISPLAY_MAP_INVALID"
RUN_DIR_INVALID: Final = "VBC_RUN_DIR_INVALID"
ALREADY_RUNNING: Final = "VBC_ALREADY_RUNNING"

#: the lifecycle application name of every vbc_serve process (backends `<APP_NAME>/v<L>...`)
APP_NAME: Final = "vbc-serve"
LOCK_NAME: Final = "vbc_serve.lock"
#: plan 1.2: the inherited terminal HTTP policy with the maximum window
T_HTTP: Final = 10
#: plan 1.3 row 15: ceil(T_drain = 54) + 1
GRACEFUL_SHUTDOWN_S: Final = 55
#: plan 5: the vbc loops and their cadences (seconds)
LOOP_CADENCE_S: Final = {"vbc_end": 15.0, "vbc_idle": 60.0, "vbc_recovery": 5.0}
#: plan 1.3 row 8: the controlled backend suffix quiescence (D6) waits for
OWNED_SUFFIXES: Final = ("ctl",)
#: vbc_serve exit codes beyond plan_launch's EXIT_REFUSED (module docstring)
EXIT_START_FAILED: Final = 1
EXIT_RUNTIME_STOPPED: Final = 1
#: plan 4: the runtime principal's capability and the 11 runtime keys (t240..t250)
RUNTIME_CAPABILITY: Final = "m05.voice.vbc"
RUNTIME_GATEWAYS: Final = ("bind", "attach", "end_begin", "end_done", "end_attempt", "report",
                           "claim", "finish", "publish_offers", "recovered", "recovery_attempt")
RUNTIME_KEYS: Final = {name: f"m05.voice.vbc.{name}" for name in RUNTIME_GATEWAYS}
#: the gateway-name prefix the Translator uses (`m05_vbc_<name>`)
GATEWAY_PREFIX: Final = "m05_vbc_"
#: the vbc runtime workload principal (synthetic)
VBC_WORKLOAD: Final = "00000000-0000-4000-8000-0000000b0c01"
#: the install profile vbc_serve requests
PROFILE: Final = "voice-vbc"
#: the supervisor's poll of the lifecycle state (pacing only)
SUPERVISE_S: Final = 0.05
#: the stop reasons this module issues
SIGNAL_REASON: Final = "SIGNAL"
LIFESPAN_REASON: Final = "LIFESPAN"
#: vbc G-OPS CP-O (plan 1.5): the voice task that closes the control acceptance at D2, and its
#: run_loop cadence (pacing only; the step returns once `voice.stop` is set)
CONTROL_CLOSE_TASK: Final = "vbc_control_close"
CONTROL_CLOSE_S: Final = 1.0

_UUID_RE: Final = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
                             re.ASCII)
_ASSISTANT_KEYS: Final = frozenset({"schema_version", "assistant_id", "phone_number_id"})


#: TEST-ONLY seams (None in every non-test process; set only by the CP-R test child or rows):
#: the Translator's pause (vbc_vapi pause points) and the lifecycle's voice clock base
TRANSLATOR_PAUSE: Callable[[str], Awaitable[None]] | None = None
VOICE_CLOCK: Callable[[], datetime] | None = None


class VbcConfigRefused(LaunchRefused):
    """A refused vbc configuration; the message is exactly `code`."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class AssistantFile:
    assistant_id: str
    phone_number_id: str


@dataclass(frozen=True)
class VbcConfig:
    org_id: str
    assistant: AssistantFile
    display_map: dict[str, Any]
    run_dir: Path


@dataclass(frozen=True)
class AssistantRoute:
    line_id: str
    clinic_id: str
    phone_number_id: str
    token_sha256: str


@dataclass(frozen=True)
class VbcRouteSettings:
    org_id: str
    assistants: dict[str, AssistantRoute]


# --------------------------------------------------------------------------- configuration

def _canonical_uuid(value: object) -> bool:
    return isinstance(value, str) and _UUID_RE.fullmatch(value) is not None \
        and str(uuid.UUID(value)) == value


def _reject_constant(name: str) -> NoReturn:
    raise ValueError(f"non-finite JSON constant {name}")


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate JSON key")
        out[key] = value
    return out


def _strict_json(raw: bytes) -> Any:
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_no_duplicates,
                      parse_constant=_reject_constant)


def _org(environ: Mapping[str, str]) -> str:
    org = environ.get(ORG_ENV, "")
    if not _canonical_uuid(org):
        raise VbcConfigRefused(ORG_INVALID)
    return org


def _assistant(environ: Mapping[str, str]) -> AssistantFile:
    path = environ.get(ASSISTANT_FILE_ENV, "")
    try:
        if not path or not os.path.isabs(path):
            raise ValueError("not an absolute path")
        doc = _strict_json(Path(path).read_bytes())
        if not isinstance(doc, dict) or set(doc) != _ASSISTANT_KEYS:
            raise ValueError("not the assistant file shape")
        version = doc["schema_version"]
        if type(version) is not int or version != 1:
            raise ValueError("schema_version is not the JSON integer 1")
        if not (_canonical_uuid(doc["assistant_id"]) and _canonical_uuid(doc["phone_number_id"])):
            raise ValueError("an id is not a lower-case canonical UUID")
    except (OSError, ValueError):
        raise VbcConfigRefused(ASSISTANT_FILE_INVALID) from None
    return AssistantFile(assistant_id=doc["assistant_id"], phone_number_id=doc["phone_number_id"])


def _display_map(environ: Mapping[str, str]) -> dict[str, Any]:
    from haloflow.m05.vbc_vapi import load_display_map

    path = environ.get(DISPLAY_MAP_ENV, "")
    try:
        if not path:
            raise ValueError("absent")
        _strict_json(Path(path).read_bytes())          # strict JSON first (duplicates, NaN)
        return load_display_map(path)
    except (OSError, ValueError):
        raise VbcConfigRefused(DISPLAY_MAP_INVALID) from None


def _run_dir(environ: Mapping[str, str]) -> Path:
    raw = environ.get(RUN_DIR_ENV, "")
    try:
        if not raw or not os.path.isabs(raw) or os.path.realpath(raw) != raw:
            raise ValueError("relative, not normal, or with a symlink component")
        st = os.lstat(raw)
    except (OSError, ValueError):
        raise VbcConfigRefused(RUN_DIR_INVALID) from None
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid() \
            or stat.S_IMODE(st.st_mode) != 0o700:
        raise VbcConfigRefused(RUN_DIR_INVALID)
    return Path(raw)


def load_config(environ: Mapping[str, str]) -> VbcConfig:
    """Module docstring: the vbc variables, read once, before any database or network I/O.
    Raises `VbcConfigRefused` (message = code)."""
    org = _org(environ)
    assistant = _assistant(environ)
    display_map = _display_map(environ)
    run_dir = _run_dir(environ)
    return VbcConfig(org_id=org, assistant=assistant, display_map=display_map, run_dir=run_dir)


def route_settings(config: VbcConfig, voice: Any) -> VbcRouteSettings:
    """Module docstring (plan 5, F3): the single route over the rotated voice credential."""
    from haloflow.synthetic import vb_fixtures

    if voice.token is None or voice.line_id is None:
        raise RuntimeError("the voice credential is not rotated")
    route = AssistantRoute(line_id=str(voice.line_id), clinic_id=vb_fixtures.CLINIC_ID,
                           phone_number_id=config.assistant.phone_number_id,
                           token_sha256=hashlib.sha256(voice.token.encode()).hexdigest())
    return VbcRouteSettings(org_id=config.org_id,
                            assistants={config.assistant.assistant_id: route})


# --------------------------------------------------------------------------- gateways

class VbcCatalogGateways:
    """Module docstring (plan 4, 5): one composed-catalogue runtime statement per call, in its
    own guarded tenant transaction, as the vbc runtime principal."""

    def __init__(self, rt: Any, tenant_id: str) -> None:
        self.rt = rt
        self.tenant_id = tenant_id

    async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]:
        if not gateway.startswith(GATEWAY_PREFIX):
            raise KeyError(gateway)
        key = RUNTIME_KEYS[gateway[len(GATEWAY_PREFIX):]]    # KeyError before any I/O
        import psycopg
        from psycopg.types.json import Jsonb

        from haloflow.m01.context import (
            CorrelationSource,
            Principal,
            PrincipalKind,
            TrustedSource,
        )
        from haloflow.synthetic.vb_runtime import PURPOSE, GatewayError

        caps = frozenset({RUNTIME_CAPABILITY})
        context = await self.rt.resolver.resolve(
            principal=Principal(kind=PrincipalKind.WORKLOAD, id=VBC_WORKLOAD,
                                auth_method="synthetic_vbc",
                                authorized_tenant_ids=frozenset({self.tenant_id}),
                                capabilities=caps),
            tenant_hint=self.tenant_id, purpose=PURPOSE, capabilities=caps,
            source=TrustedSource.WORKER, execution_id=uuid.uuid4(), correlation_id=uuid.uuid4(),
            correlation_source=CorrelationSource.TRUSTED_INFRASTRUCTURE)

        async def body(handle: Any) -> Any:
            row = await handle.fetch_one(key, {"command": Jsonb(command)})
            return None if row is None else row[0]

        try:
            value = await self.rt.gateway.with_tenant_transaction(context, body)
        except psycopg.Error as error:
            raise GatewayError(error.sqlstate, error.diag.message_primary) from None
        return value if isinstance(value, dict) else {"value": value}


# --------------------------------------------------------------------------- extension

class VbcVoiceExtension:
    """Module docstring (plan 5): the vbc part of the voice start."""

    def __init__(self, config: VbcConfig, *, mode: str,
                 environ: Mapping[str, str] | None = None) -> None:
        self.config = config
        self.mode = mode
        self.environ = environ
        self.lifecycle: Any = None
        self.settings: VbcRouteSettings | None = None
        self.gateways: VbcCatalogGateways | None = None
        self.service: Any = None
        self.staged: Any = None
        #: CP-O: the control host, set by the lifespan once it started (after RUNNING)
        self.host: Any = None
        self._voice_stop: asyncio.Event | None = None

    def wrap_adapter(self, tainted: Any) -> Any:
        if self.mode == "normal":
            return tainted
        from haloflow.m05.vbc_controlled import StagedAdapter

        self.staged = StagedAdapter(tainted)
        return self.staged

    def owned_suffixes(self) -> tuple[str, ...]:
        return OWNED_SUFFIXES

    def start(self, voice: Any, *, rt: Any,
              tenant_id: str) -> dict[str, tuple[Callable[[], Awaitable[Any]], float]]:
        """Compose the service over the voice runtime's VB1 service; return the vbc loops."""
        from haloflow.m05 import vbc_service

        self.settings = route_settings(self.config, voice)
        self.gateways = VbcCatalogGateways(rt, tenant_id)
        pause = TRANSLATOR_PAUSE
        if self.mode == "normal":
            self.service = vbc_service.compose_normal(
                voice, vbc_gateways=self.gateways, settings=self.settings,
                display_map=self.config.display_map, pause=pause)
        else:
            from haloflow.m05 import vbc_controlled

            if self.staged is None or self.lifecycle is None:
                raise RuntimeError("controlled composition without its adapter or lifecycle")
            control = vbc_controlled.ControlledGateways(
                voice, endpoint=voice.endpoint, schema=str(voice.schema), tenant_id=tenant_id,
                expected=str(voice.expected),
                login=self.lifecycle.runtime.state["logins"]["migrator"])
            self.service = vbc_controlled.compose_controlled(
                voice, self.staged, vbc_gateways=self.gateways, control_gateways=control,
                settings=self.settings, display_map=self.config.display_map,
                environ=self.environ, pause=pause)
        translator = self.service.translator
        steps: dict[str, Callable[[], Awaitable[Any]]] = {
            "vbc_end": translator.end_sweep, "vbc_idle": translator.idle_sweep,
            "vbc_recovery": translator.recovery_sweep}
        loops = {name: (steps[name], LOOP_CADENCE_S[name]) for name in LOOP_CADENCE_S}
        self._voice_stop = voice.stop
        loops[CONTROL_CLOSE_TASK] = (self.control_close, CONTROL_CLOSE_S)
        return loops

    async def control_close(self) -> None:
        """CP-O `vbc_control_close` (plan 1.5, row 12): awaits `voice.stop` (VoiceStop sets it
        first), then the test pause `close.before_acceptance`, then `host.close_acceptance()`,
        which runs even if VoiceStop's grace cancels the pause; returns at once."""
        from haloflow.m05 import vbc_control

        assert self._voice_stop is not None
        await self._voice_stop.wait()
        host = self.host
        if host is None:
            return
        try:
            pause = vbc_control.COMMAND_PAUSE
            if pause is not None:
                await pause("close.before_acceptance")
        finally:
            host.close_acceptance()


# --------------------------------------------------------------------------- run-dir lock

class RunDirLock:
    """The run-dir lock `LOCK_NAME` (0600, `flock LOCK_EX|LOCK_NB`): another holder gives
    `VBC_ALREADY_RUNNING` and its content is never touched."""

    def __init__(self, run_dir: Path) -> None:
        self.path = run_dir / LOCK_NAME
        self._fd: int | None = None
        self._content: dict[str, Any] | None = None
        #: R-G1: set once `write` has begun changing the file under our flock; a failed or
        #: short write leaves our own partial bytes there, which `release` then clears
        self._publishing = False

    def acquire(self) -> None:
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            raise VbcConfigRefused(ALREADY_RUNNING) from None
        self._fd = fd

    def write(self, content: dict[str, Any]) -> None:
        """Publish `content` completely or raise (R-G1): a short write is an OSError."""
        assert self._fd is not None
        data = json.dumps(content, sort_keys=True).encode()
        self._publishing = True
        os.ftruncate(self._fd, 0)
        written = os.pwrite(self._fd, data, 0)
        if written != len(data):
            raise OSError(f"run-dir lock metadata short write ({written} of {len(data)} bytes)")
        os.fsync(self._fd)
        self._content = content

    def release(self) -> None:
        """Clear our own content (never another lifespan's), then unlock. Content we only
        partly published (a failed `write`) is ours too: we held the flock throughout."""
        fd, self._fd = self._fd, None
        if fd is None:
            return
        try:
            if self._content is None and self._publishing:
                os.ftruncate(fd, 0)
                os.fsync(fd)
            elif self._content is not None:
                raw = os.pread(fd, 65536, 0)
                with contextlib.suppress(ValueError):
                    if json.loads(raw.decode() or "null") == self._content:
                        os.ftruncate(fd, 0)
                        os.fsync(fd)
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)


# --------------------------------------------------------------------------- application

def outcome_of(error: BaseException) -> tuple[str, str | None]:
    """A start failure as ("refused", code), ("failed", CONTROL_START_FAILED) for a control host
    that could not start (CP-O), or ("failed", None)."""
    from haloflow.m05.vbc_control import ControlStartFailed
    from haloflow.synthetic.errors import SyntheticRefused

    if isinstance(error, ControlStartFailed):
        return ("failed", error.code)

    if isinstance(error, VbcConfigRefused):
        return ("refused", error.code)
    if isinstance(error, SyntheticRefused):
        return ("refused", error.code)
    if isinstance(error, LaunchRefused):
        return ("refused", str(error))
    return ("failed", None)


class _Admission:
    """The vbc admission middleware (plan 1.3 row 5): every HTTP request is counted by
    `http_enter`/`http_leave`; once admission is closed the answer is 503 with the stop code."""

    def __init__(self, app: Any, *, lifecycle: Any) -> None:
        self.app = app
        self.lifecycle = lifecycle

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if not self.lifecycle.http_enter():
            from starlette.responses import JSONResponse

            await JSONResponse({"error": self.lifecycle.stop_code}, status_code=503)(
                scope, receive, send)
            return
        try:
            await self.app(scope, receive, send)
        finally:
            self.lifecycle.http_leave()


async def _supervise(app: Any, lc: Any) -> None:
    """Plan 5 "Serving": once the lifecycle leaves RUNNING (any stop source), end uvicorn."""
    while lc.state == "RUNNING":
        await asyncio.sleep(SUPERVISE_S)
    server = app.state.vbc_server
    if server is not None:
        server.should_exit = True


def signal_stop(app: Any, server: Any) -> None:
    """The signal bridge (module docstring "Signals"): runs in the signal handler. It records
    the signal (`app.state.vbc_signalled`; the lifespan stops a lifecycle that only reaches
    RUNNING afterwards) and schedules `lc.request_stop("SIGNAL")` on the server loop. Nothing is
    recorded for re-raise, and `should_exit` is left to the supervisor. An app without vbc
    state (no lifecycle) gets uvicorn's own shutdown."""
    state = getattr(app, "state", None)
    lc = getattr(state, "lifecycle", None)
    if state is None or lc is None:
        server.should_exit = True
        return
    state.vbc_signalled = True
    loop = getattr(state, "vbc_loop", None)
    if loop is not None:
        loop.call_soon_threadsafe(lc.request_stop, SIGNAL_REASON)


async def _start_host(app: Any, lc: Any, extension: VbcVoiceExtension, config: VbcConfig,
                      plan: Any) -> Any:
    """CP-O plan 1.5 "Start" / "Failed start": the control host after RUNNING. A failure
    requests the stop `CONTROL_START_FAILED` (the lifespan's `finally` then awaits it) and
    re-raises; the host removed only a socket it created."""
    from haloflow.m05 import vbc_control

    host = vbc_control.ControlHost(lc, run_dir=config.run_dir,
                                   server_ref=lambda: app.state.vbc_server,
                                   service=extension.service,
                                   controlled=plan.mode == "controlled")
    try:
        await host.start()
    except BaseException:
        lc.request_stop(vbc_control.START_FAILED_REASON)
        raise
    extension.host = host
    return host


def build_app(plan: Any, environ: Mapping[str, str]) -> Any:
    """`vbc_serve.construct_app`: configuration first (no I/O beyond the two files and the run
    directory), then the lifecycle, the extension and the listener with the vbc lifespan."""
    from haloflow.m05 import vbc_listener
    from haloflow.m05.vbc_serve import settings_of
    from haloflow.synthetic.lifecycle import LifecycleConfig, SyntheticLifecycle

    config = load_config(environ)
    extension = VbcVoiceExtension(config, mode=plan.mode, environ=environ)
    lc = SyntheticLifecycle(environ, config=LifecycleConfig(t_http=T_HTTP),
                            application_name=APP_NAME, profile=PROFILE,
                            voice_clock=VOICE_CLOCK, voice_extension=extension)
    extension.lifecycle = lc

    async def handle(message: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = await extension.service.handle(message)
        return result

    app = vbc_listener.build_app(settings_of(plan), handle,
                                 clock_ms=lambda: int(time.time() * 1000))

    @contextlib.asynccontextmanager
    async def lifespan(_app: Any) -> AsyncIterator[None]:
        app.state.vbc_loop = asyncio.get_running_loop()
        lock = RunDirLock(config.run_dir)
        try:
            lock.acquire()
            try:
                await lc.start()
            except BaseException as error:
                app.state.vbc_outcome = outcome_of(error)
                raise
            # R-G1 (Codex REVISE 945bef9e): from here the lifecycle is RUNNING, so every exit,
            # including a failure while publishing the lock metadata or creating the
            # supervisor (which may then never exist), requests the stop and awaits it (the
            # inherited terminal policy applies if the drain cannot finish) before the outer
            # `finally` releases the lock. A failure before serving keeps its start outcome.
            supervisor: asyncio.Task[None] | None = None
            serving = False
            host: Any = None
            try:
                lock.write({"lifespan": lc.voice.lifespan, "pid": os.getpid(),
                            "mode": plan.mode})
                if app.state.vbc_signalled:            # a signal that came before RUNNING
                    lc.request_stop(SIGNAL_REASON)
                if lc.state == "RUNNING":              # CP-O plan 1.5: never during STARTING
                    host = await _start_host(app, lc, extension, config, plan)
                supervisor = asyncio.get_running_loop().create_task(_supervise(app, lc))
                serving = True
                yield
            except BaseException as error:
                if not serving:
                    app.state.vbc_outcome = outcome_of(error)
                raise
            finally:
                if supervisor is not None:
                    supervisor.cancel()
                lc.request_stop(LIFESPAN_REASON)
                app.state.vbc_result = await lc.wait_stopped()
                if host is not None:                   # X: after STOPPED (plan 1.5)
                    await host.aclose()
        except VbcConfigRefused as error:
            app.state.vbc_outcome = outcome_of(error)
            raise
        finally:
            lock.release()

    app.router.lifespan_context = lifespan
    app.add_middleware(_Admission, lifecycle=lc)
    app.state.lifecycle = lc
    app.state.vbc = extension
    app.state.vbc_server = None
    app.state.vbc_loop = None
    app.state.vbc_signalled = False
    app.state.vbc_outcome = None
    app.state.vbc_result = None
    return app


__all__ = ["ALREADY_RUNNING", "APP_NAME", "ASSISTANT_FILE_ENV", "ASSISTANT_FILE_INVALID",
           "DISPLAY_MAP_ENV", "DISPLAY_MAP_INVALID", "EXIT_RUNTIME_STOPPED",
           "EXIT_START_FAILED", "GATEWAY_PREFIX", "GRACEFUL_SHUTDOWN_S", "LIFESPAN_REASON",
           "LOCK_NAME", "LOOP_CADENCE_S", "ORG_ENV", "ORG_INVALID", "OWNED_SUFFIXES", "PROFILE",
           "RUNTIME_CAPABILITY", "RUNTIME_GATEWAYS", "RUNTIME_KEYS", "RUN_DIR_ENV",
           "RUN_DIR_INVALID", "SIGNAL_REASON", "SUPERVISE_S", "T_HTTP", "TRANSLATOR_PAUSE",
           "VBC_WORKLOAD", "VOICE_CLOCK", "AssistantFile", "AssistantRoute", "RunDirLock",
           "VbcCatalogGateways", "VbcConfig", "VbcConfigRefused", "VbcRouteSettings",
           "VbcVoiceExtension", "build_app", "load_config", "outcome_of", "route_settings",
           "signal_stop"]
