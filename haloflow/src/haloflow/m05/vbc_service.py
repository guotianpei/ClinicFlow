"""Connected booking P1a (vbc): the NORMAL service builder (design C4s, S6).
SYNTHETIC ONLY.

`build_service` composes the unchanged VB1 `VoiceBookingService` over the given adapter (no
wrapper) and a `vbc_vapi.Translator` over it; the signature is the P1a interface contract (pinned
by `tests/m05/test_vbc_staging_postgres.py`, S6).

This module is on the normal path (`vbc_serve` imports it). It never imports `vbc_controlled`, and
`build_service` has no staging parameter (no `**kwargs`) and no code path that reaches
`StagedAdapter`; only `vbc_serve --controlled-test` imports `vbc_controlled`, lazily.

The service's Translator follows the RECOVERY_PENDING replay rule (recovery lease, WAIT on a live
lease until the injected-clock budget, one handoff attempt per request after expiry, immediate
HOLDING_TEXT when an attempt is not complete) and the MISMATCH_TEXT rule, both stated in the
`vbc_vapi` module docstring. `clock` is the only time source for every lease, budget and deadline.
"""

from __future__ import annotations

from typing import Any

from haloflow.m05.vb_booking import Clock, GatewayPort, VoiceBookingService
from haloflow.m05.vb_contract import SchedulingAdapter
from haloflow.m05.vbc_vapi import Translator


class VbcService:
    """One vbc service: `.vb1` (the unchanged VB1 `VoiceBookingService`) and `.translator` (the
    `Translator` over it); `handle` is the listener's entry point."""

    def __init__(self, vb1: VoiceBookingService, translator: Translator) -> None:
        self.vb1 = vb1
        self.translator = translator

    async def handle(self, message: dict[str, Any]) -> dict[str, Any]:
        return await self.translator.handle(message)


def build_service(*, vb1_gateways: GatewayPort, vbc_gateways: Any, adapter: SchedulingAdapter,
                  settings: Any, display_map: dict[str, Any], clock: Clock,
                  worker_id: str) -> VbcService:
    """The normal service: the unchanged VB1 `VoiceBookingService` over `adapter` and a
    `Translator`. Never constructs a `StagedAdapter`."""
    vb1 = VoiceBookingService(vb1_gateways, adapter, worker_id=worker_id, clock=clock)
    translator = Translator(vbc_gateways, vb1, settings=settings, display_map=display_map,
                            clock=clock)
    return VbcService(vb1, translator)


def compose_normal(voice: Any, *, vbc_gateways: Any, settings: Any, display_map: dict[str, Any],
                   pause: Any = None) -> VbcService:
    """vbc G-WIRE CP-R (plan v1r3 5): the normal service over the EXISTING voice composition:
    `voice.service` (the VB1 service the voice runtime built over its adapter) and a Translator
    on the voice clock. `build_service` is unchanged (S6)."""
    translator = Translator(vbc_gateways, voice.service, settings=settings,
                            display_map=display_map, clock=voice.clock, pause=pause)
    return VbcService(voice.service, translator)


__all__ = ["VbcService", "build_service", "compose_normal"]
