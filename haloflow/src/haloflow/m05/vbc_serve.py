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
`construct_app`), `serve(app, host=plan.host, port=plan.port)` (default `uvicorn.run`, looked up
at call time), and returns 0.

`construct_app(plan)` is the real wiring (service over production gateways and adapter, then
`vbc_listener.build_app(settings_of(plan), service.handle, ...)`). Its gateway/adapter wiring is
NOT pinned by `test_vbc_serve.py` (no database, no network there).

Green-prep: the production gateway and adapter classes the service needs do not exist in the
package yet (the binding/ledger tests use test-local gateways), so `construct_app` refuses with
NotImplementedError naming that later gate; planning, selection, gating and serving are complete.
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
    """The real application construction (module docstring; not pinned by the unit tests).
    vbc G-WIRE CP-R red skeleton: the contract is `vbc_runtime`'s module docstring."""
    raise NotImplementedError("VBC CP-R skeleton")


def _serve_uvicorn(app: Any, *, host: str, port: int) -> None:
    import uvicorn

    uvicorn.run(app, host=host, port=port)


def main(argv: Sequence[str] | None = None, *, environ: Mapping[str, str] | None = None,
         serve: Callable[..., Any] | None = None,
         build: Callable[[LaunchPlan], Any] | None = None) -> int:
    """Plan, build, serve (module docstring). Returns 0, or `EXIT_REFUSED` on a refusal."""
    args = list(sys.argv[1:] if argv is None else argv)
    env: Mapping[str, str] = os.environ if environ is None else environ
    try:
        plan = plan_launch(args, env)
    except LaunchRefused as error:
        print(f"vbc_serve: refused: {error}", file=sys.stderr)
        return EXIT_REFUSED
    app = (construct_app if build is None else build)(plan)
    (_serve_uvicorn if serve is None else serve)(app, host=plan.host, port=plan.port)
    return 0


__all__ = ["BIND_HOST", "CONTROLLED_ENV", "CONTROLLED_FLAG", "DEFAULT_PORT", "EXIT_REFUSED",
           "SECRET_ENV", "LaunchPlan", "LaunchRefused", "Mode", "construct_app", "main",
           "plan_launch", "settings_of"]


if __name__ == "__main__":
    raise SystemExit(main())
