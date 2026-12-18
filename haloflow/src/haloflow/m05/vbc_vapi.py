"""Connected booking P1a (vbc): Vapi tool translation, binding and replay (design C2, C3).
SYNTHETIC / TEST ONLY.

SKELETON: every entry point raises NotImplementedError("VBC skeleton"); the signatures are the
P1a interface contract.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

_SKELETON = "VBC skeleton"


def load_display_map(path: str | Path) -> dict[str, Any]:
    """The `VBC_DISPLAY_MAP` file: provider_id and location_id to a spoken name."""
    raise NotImplementedError(_SKELETON)


class Translator:
    """One Vapi server message in, one reply out, through the vbc gateways and VB1."""

    def __init__(self, gateways: Any, vb1: Any, *, settings: Any, display_map: dict[str, Any],
                 clock: Callable[[], Any], pause: Any = None) -> None:
        self.gateways = gateways
        self.vb1 = vb1
        self.settings = settings
        self.display_map = display_map
        self.clock = clock
        self.pause = pause

    async def handle(self, message: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError(_SKELETON)

    async def end_sweep(self) -> int:
        raise NotImplementedError(_SKELETON)

    async def recovery_sweep(self) -> int:
        raise NotImplementedError(_SKELETON)

    async def idle_sweep(self) -> int:
        raise NotImplementedError(_SKELETON)


__all__ = ["Translator", "load_display_map"]
