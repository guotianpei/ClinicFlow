"""Connected booking P1a (vbc): the `python -m haloflow.m05.vbc_serve` entry point.
SYNTHETIC / TEST ONLY.

The constants, `LaunchPlan` and the signatures are the P1a launch contract (pinned by
`tests/m05/test_vbc_serve.py`, V1-V10).

Governing: design v1r3 C1 ("started by `python -m haloflow.m05.vbc_serve`, bound to 127.0.0.1 on
its own port"; key handling R1) and C4s (`build_controlled_test_service` is called only by
`vbc_serve --controlled-test`, which requires `VBC_CONTROLLED_TEST=1`).

`plan_launch(argv, environ) -> LaunchPlan` is pure (no listener, no database, no network):
- `host` is always `BIND_HOST` ("127.0.0.1"). No option or environment variable changes it; an
  unknown argument such as `--host 0.0.0.0` is refused.
- `port` is `DEFAULT_PORT` (8790, the `VbcSettings` default) unless `--port N` is given, N a
  decimal integer in 1..65535 (ASCII digits only); anything else is refused.
- `SECRET_ENV` (`VBC_VAPI_HMAC_SECRET`) must be present and non-empty, else refused. It is read
  once, here; the plan holds it as `secret` (redacted from repr/str) and `settings_of` encodes it
  as UTF-8 for the verifier. It never appears in a refusal message.
- mode "normal": `builder` is `vbc_service.build_service`.
- `--controlled-test`: refused unless `environ[CONTROLLED_ENV] == "1"` exactly, and the refusal
  happens BEFORE `haloflow.m05.vbc_controlled` is imported; with it, mode "controlled" and
  `builder` is `vbc_controlled.build_controlled_test_service` (imported lazily, only here).
- Arguments are never abbreviated (`allow_abbrev=False`). Every refusal is a `LaunchRefused`
  (a `ValueError`) raised by `plan_launch`; argparse never exits the process from it.

`main(argv=None, *, environ=None, serve=None, build=None) -> int`: `argv` defaults to
`sys.argv[1:]`, `environ` to `os.environ`. `plan = plan_launch(argv, environ)`; on
`LaunchRefused` it writes one line `vbc_serve: refused: <message>` to stderr and returns
`EXIT_REFUSED` (2) without calling `build` or `serve`. Otherwise `app = build(plan)` (default
`construct_app(plan, environ=environ)`), then `serve(app, host=plan.host, port=plan.port)`
(default: `uvicorn.Server(uvicorn.Config(...))` with the vbc signal bridge, looked up at call
time). A `LaunchRefused` from the build is a refusal as above. The exit code and the final line
follow the `vbc_runtime` module docstring (0, 1, 2; 3 is the inherited terminal path); a build
that records no vbc state (a test build) returns 0 after `serve` returns.

`construct_app(plan, environ=...)` is the real wiring (vbc G-WIRE CP-R): `vbc_runtime.build_app`
composes the synthetic voice lifecycle, the vbc extension and the listener. Its wiring is pinned
by `tests/synthetic/test_vbc_wire_postgres.py`, not by `test_vbc_serve.py` (no database there).
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal, NoReturn

from haloflow.m05 import vbc_service
from haloflow.m05.vbc_listener import VbcSettings

#: the only bind address (C1)
BIND_HOST: Final = "127.0.0.1"
#: the default port (the `VbcSettings` default)
DEFAULT_PORT: Final = 8790
#: the HMAC key variable (C1, R1)
SECRET_ENV: Final = "VBC_VAPI_HMAC_SECRET"
#: the controlled-test switch (C4s); equal to `vbc_controlled.CONTROLLED_ENV`, defined here so the
#: gate never imports `vbc_controlled`
CONTROLLED_ENV: Final = "VBC_CONTROLLED_TEST"
#: the argument that selects the controlled-test builder (C4s)
CONTROLLED_FLAG: Final = "--controlled-test"
#: `main`'s return code for a refused launch
EXIT_REFUSED: Final = 2

_PORT_RE: Final = re.compile(r"[0-9]+", re.ASCII)

Mode = Literal["normal", "controlled"]


class LaunchRefused(ValueError):
    """A refused launch. The message never contains the HMAC secret."""


@dataclass(frozen=True)
class LaunchPlan:
    """What `main` will start. `secret` is excluded from repr (and so from str)."""

    host: str
    port: int
    mode: Mode
    builder: Callable[..., Any]
    secret: str = field(repr=False)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise LaunchRefused(" ".join(message.split()))


def _parser() -> _Parser:
    parser = _Parser(prog="vbc_serve", add_help=False, allow_abbrev=False, exit_on_error=False)
    parser.add_argument("--port", default=None)
    parser.add_argument(CONTROLLED_FLAG, dest="controlled", action="store_true")
    return parser


def _port(raw: str | None) -> int:
    if raw is None:
        return DEFAULT_PORT
    if _PORT_RE.fullmatch(raw) is None or not 1 <= int(raw) <= 65535:
        raise LaunchRefused("--port must be a decimal integer in 1..65535")
    return int(raw)


def plan_launch(argv: Sequence[str], environ: Mapping[str, str]) -> LaunchPlan:
    """Pure launch planning (module docstring). Raises `LaunchRefused`."""
    try:
        args = _parser().parse_args(list(argv))
    except argparse.ArgumentError as error:
        raise LaunchRefused(" ".join(str(error).split())) from None
    port = _port(args.port)
    secret = environ.get(SECRET_ENV, "")
    if not secret:
        raise LaunchRefused(f"{SECRET_ENV} must be set and non-empty")
    if not args.controlled:
        return LaunchPlan(host=BIND_HOST, port=port, mode="normal",
                          builder=vbc_service.build_service, secret=secret)
    if environ.get(CONTROLLED_ENV) != "1":
        raise LaunchRefused(f"{CONTROLLED_FLAG} requires {CONTROLLED_ENV}=1")
    from haloflow.m05 import vbc_controlled  # lazily: only a gated controlled launch

    return LaunchPlan(host=BIND_HOST, port=port, mode="controlled",
                      builder=vbc_controlled.build_controlled_test_service, secret=secret)


def settings_of(plan: LaunchPlan) -> VbcSettings:
    """The listener settings: `hmac_secret = plan.secret.encode("utf-8")`, `bind_host` and `port`
    from the plan."""
    return VbcSettings(hmac_secret=plan.secret.encode("utf-8"), bind_host=plan.host,
                       port=plan.port)


def construct_app(plan: LaunchPlan, *, environ: Mapping[str, str] | None = None) -> Any:
    """The real application construction: `vbc_runtime.build_app` (the contract is
    `vbc_runtime`'s module docstring). Raises `vbc_runtime.VbcConfigRefused` (a
    `LaunchRefused`) for a refused configuration, before any I/O."""
    from haloflow.m05 import vbc_runtime

    return vbc_runtime.build_app(plan, os.environ if environ is None else environ)


def _serve_uvicorn(app: Any, *, host: str, port: int) -> None:
    """`uvicorn.Server(Config(...))` with the signal bridge on the Server instance
    (`vbc_runtime` docstring "Signals")."""
    import uvicorn

    from haloflow.m05 import vbc_runtime

    config = uvicorn.Config(app, host=host, port=port, lifespan="on",
                            timeout_graceful_shutdown=vbc_runtime.GRACEFUL_SHUTDOWN_S)
    server = uvicorn.Server(config)
    state = getattr(app, "state", None)
    if state is not None:
        state.vbc_server = server

    def handle_exit(sig: int, frame: Any) -> None:
        vbc_runtime.signal_stop(app, server)

    server.handle_exit = handle_exit  # type: ignore[method-assign]
    server.run()


def _finish(app: Any, error: BaseException | None) -> int:
    """`main`'s exit code and final line from what the lifespan recorded (module docstring)."""
    from haloflow.m05 import vbc_runtime

    state = getattr(app, "state", None)
    outcome = getattr(state, "vbc_outcome", None)
    if outcome is None and error is not None and not isinstance(error, SystemExit):
        outcome = vbc_runtime.outcome_of(error)
    if outcome is not None:
        kind, code = outcome
        if kind == "refused":
            print(f"vbc_serve: refused: {code}", file=sys.stderr)
            return EXIT_REFUSED
        # CP-O: a failed start with a code (CONTROL_START_FAILED) names it
        print("vbc_serve: failed: start" + ("" if code is None else f" {code}"), file=sys.stderr)
        return vbc_runtime.EXIT_START_FAILED
    if error is not None:           # e.g. the listener bind failed after a drained lifespan
        print("vbc_serve: failed: start", file=sys.stderr)
        return vbc_runtime.EXIT_START_FAILED
    result = getattr(state, "vbc_result", None)
    if state is None or result is None:     # no vbc lifespan ran (a test build)
        return 0
    stop_code = state.lifecycle.stop_code
    print(f"vbc_serve: stopped: {result.disposition} {stop_code} {result.reason}",
          file=sys.stderr)
    if result.disposition == "drained" and stop_code == "RUNTIME_STOPPED":
        return 0
    return vbc_runtime.EXIT_RUNTIME_STOPPED


def main(argv: Sequence[str] | None = None, *, environ: Mapping[str, str] | None = None,
         serve: Callable[..., Any] | None = None,
         build: Callable[[LaunchPlan], Any] | None = None) -> int:
    """Plan, build, serve (module docstring and `vbc_runtime` exit codes)."""
    args = list(sys.argv[1:] if argv is None else argv)
    env: Mapping[str, str] = os.environ if environ is None else environ
    try:
        plan = plan_launch(args, env)
    except LaunchRefused as error:
        print(f"vbc_serve: refused: {error}", file=sys.stderr)
        return EXIT_REFUSED
    try:
        app = construct_app(plan, environ=env) if build is None else build(plan)
    except LaunchRefused as refused:
        print(f"vbc_serve: refused: {refused}", file=sys.stderr)
        return EXIT_REFUSED
    failure: BaseException | None = None
    try:
        (_serve_uvicorn if serve is None else serve)(app, host=plan.host, port=plan.port)
    except (Exception, SystemExit) as caught:  # noqa: BLE001 - mapped to a closed exit code
        failure = caught
    return _finish(app, failure)


__all__ = ["BIND_HOST", "CONTROLLED_ENV", "CONTROLLED_FLAG", "DEFAULT_PORT", "EXIT_REFUSED",
           "SECRET_ENV", "LaunchPlan", "LaunchRefused", "Mode", "construct_app", "main",
           "plan_launch", "settings_of"]


if __name__ == "__main__":
    raise SystemExit(main())
