"""Connected booking P1a (vbc): the `python -m haloflow.m05.vbc_serve` entry point.
SYNTHETIC / TEST ONLY.

SKELETON: every behaviour raises NotImplementedError("VBC skeleton"); the constants, `LaunchPlan`
and the signatures are the P1a launch contract (pinned by `tests/m05/test_vbc_serve.py`, V1-V9).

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
`construct_app`), `serve(app, host=plan.host, port=plan.port)` (default `uvicorn.run`), and
returns 0.

`construct_app(plan)` is the real wiring (service over production gateways and adapter, then
`vbc_listener.build_app(settings_of(plan), service.handle, ...)`). Its gateway/adapter wiring is
NOT pinned by `test_vbc_serve.py` (no database, no network there).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal

from haloflow.m05.vbc_listener import VbcSettings

_SKELETON: Final = "VBC skeleton"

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


def plan_launch(argv: Sequence[str], environ: Mapping[str, str]) -> LaunchPlan:
    """Pure launch planning (module docstring). Raises `LaunchRefused`."""
    raise NotImplementedError(_SKELETON)


def settings_of(plan: LaunchPlan) -> VbcSettings:
    """The listener settings: `hmac_secret = plan.secret.encode("utf-8")`, `bind_host` and `port`
    from the plan."""
    raise NotImplementedError(_SKELETON)


def construct_app(plan: LaunchPlan) -> Any:
    """The real application construction (module docstring; not pinned by the unit tests)."""
    raise NotImplementedError(_SKELETON)


def main(argv: Sequence[str] | None = None, *, environ: Mapping[str, str] | None = None,
         serve: Callable[..., Any] | None = None,
         build: Callable[[LaunchPlan], Any] | None = None) -> int:
    """Plan, build, serve (module docstring). Returns 0, or `EXIT_REFUSED` on a refusal."""
    raise NotImplementedError(_SKELETON)


__all__ = ["BIND_HOST", "CONTROLLED_ENV", "CONTROLLED_FLAG", "DEFAULT_PORT", "EXIT_REFUSED",
           "SECRET_ENV", "LaunchPlan", "LaunchRefused", "Mode", "construct_app", "main",
           "plan_launch", "settings_of"]


if __name__ == "__main__":
    raise SystemExit(main())
