"""vbc G-WIRE (CP-R): the production composition of `vbc_serve` over the synthetic voice
lifecycle. SYNTHETIC / TEST ONLY.

CP-R RED SKELETON: names, constants and signatures only. Every behaviour raises
`NotImplementedError(SKELETON)`; the CP-R red tests (`tests/synthetic/test_vbc_wire_postgres.py`,
the V8 amendment of `tests/m05/test_vbc_serve.py`) pin what the green implementation must do.

Governing: plan claude_vbc-gwire-gops-plan-v1r3-2026-12-24.md sections 1.3, 4, 5 and 6 (W-R1);
Codex ALIGN 2dab45a3. CP-R ships NO control host (no socket, no ControlHost, no
`vbc_control_close`, no socket subcommand): `construct_app` serves the listener and the
lifecycle only.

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

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from haloflow.m05.vbc_serve import LaunchRefused

SKELETON: Final = "VBC CP-R skeleton"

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


def load_config(environ: Mapping[str, str]) -> VbcConfig:
    """Module docstring. Raises `VbcConfigRefused`."""
    raise NotImplementedError(SKELETON)


def route_settings(config: VbcConfig, voice: Any) -> VbcRouteSettings:
    """Module docstring (plan 5, F3)."""
    raise NotImplementedError(SKELETON)


class VbcCatalogGateways:
    """Module docstring (plan 4, 5)."""

    def __init__(self, rt: Any, tenant_id: str) -> None:
        self.rt = rt
        self.tenant_id = tenant_id

    async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError(SKELETON)


class VbcVoiceExtension:
    """Module docstring (plan 5)."""

    def __init__(self, config: VbcConfig, *, mode: str,
                 environ: Mapping[str, str] | None = None) -> None:
        self.config = config
        self.mode = mode
        self.environ = environ
        self.settings: VbcRouteSettings | None = None
        self.gateways: VbcCatalogGateways | None = None
        self.service: Any = None

    def wrap_adapter(self, tainted: Any) -> Any:
        raise NotImplementedError(SKELETON)

    def owned_suffixes(self) -> tuple[str, ...]:
        raise NotImplementedError(SKELETON)

    def start(self, voice: Any) -> dict[str, Callable[[], Any]]:
        raise NotImplementedError(SKELETON)


__all__ = ["ALREADY_RUNNING", "APP_NAME", "ASSISTANT_FILE_ENV", "ASSISTANT_FILE_INVALID",
           "DISPLAY_MAP_ENV", "DISPLAY_MAP_INVALID", "EXIT_RUNTIME_STOPPED",
           "EXIT_START_FAILED", "GRACEFUL_SHUTDOWN_S", "LOCK_NAME",
           "LOOP_CADENCE_S", "ORG_ENV", "ORG_INVALID", "OWNED_SUFFIXES", "RUNTIME_CAPABILITY",
           "RUNTIME_GATEWAYS", "RUNTIME_KEYS", "RUN_DIR_ENV", "RUN_DIR_INVALID", "SKELETON",
           "T_HTTP", "TRANSLATOR_PAUSE", "VOICE_CLOCK", "AssistantFile", "AssistantRoute",
           "VbcCatalogGateways", "VbcConfig", "VbcConfigRefused", "VbcRouteSettings",
           "VbcVoiceExtension", "load_config", "route_settings"]
