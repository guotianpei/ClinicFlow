"""Connected booking P1a (vbc): the NORMAL service builder (design C4s, S6).
SYNTHETIC ONLY.

SKELETON: `build_service` raises NotImplementedError("VBC skeleton"); the signature is the P1a
interface contract (pinned by `tests/m05/test_vbc_staging_postgres.py`, S6).

This module is on the normal path (`vbc_serve` imports it). It never imports `vbc_controlled`, and
`build_service` has no staging parameter (no `**kwargs`) and no code path that reaches
`StagedAdapter`; only `vbc_serve --controlled-test` imports `vbc_controlled`, lazily.
"""

from __future__ import annotations

from typing import Any, Final

from haloflow.m05.vb_booking import Clock, GatewayPort
from haloflow.m05.vb_contract import SchedulingAdapter

_SKELETON: Final = "VBC skeleton"


def build_service(*, vb1_gateways: GatewayPort, vbc_gateways: Any, adapter: SchedulingAdapter,
                  settings: Any, display_map: dict[str, Any], clock: Clock,
                  worker_id: str) -> Any:
    """The normal service: the unchanged VB1 `VoiceBookingService` over `adapter` and a
    `Translator`. Never constructs a `StagedAdapter`."""
    raise NotImplementedError(_SKELETON)


__all__ = ["build_service"]
