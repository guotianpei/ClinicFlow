"""`python -m haloflow.m05.vbc_ops` - the vbc operator CLI (plan v1r3 section 6). SYNTHETIC ONLY.

CP-H allocation (Codex ALIGN 2dab45a3 item 3): the `health` subcommand and its exit contract are
CP-H. It opens its own attested SyntheticRuntime (application_name `<app>-ops`) and makes one READ
call of `m05.voice.vbc.health` for (vapi, VBC_VAPI_ORG_ID, the synthetic clinic). Output is ONE
JSON line; exit 0 clean, 3 STOP ADVISED (any count > 0), 2 refused, misconfigured or unreachable
(including STATE_DIVERGED).

The socket subcommands (status, stop, arm-a7, arm-a6b, release-attribution, reconcile) are CP-O.

CP-H SKELETON: names only; behaviour raises NotImplementedError.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

EXIT_CLEAN: Final = 0
EXIT_REFUSED: Final = 2
EXIT_ADVISED: Final = 3


def health_exit(value: Any) -> int:
    """The exit code of one health value: 0 when every count is 0, 3 when any is > 0. A value that
    is not exactly the five-key contract raises ValueError."""
    raise NotImplementedError("vbc_ops.health_exit (CP-H skeleton)")


def main(argv: Sequence[str] | None = None, *, environ: Mapping[str, str] | None = None) -> int:
    raise NotImplementedError("vbc_ops.main (CP-H skeleton)")


if __name__ == "__main__":
    raise SystemExit(main())
