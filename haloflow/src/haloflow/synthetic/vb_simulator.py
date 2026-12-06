"""VB1 simulator driver page (v1r5 section 8, CP7): scripted synthetic calls driven in process
through the VB1 ingress, every result labelled SIMULATED. No audio, no live voice provider.
SYNTHETIC ONLY.

CP0 skeleton: `run_scripted_call` raises `NotImplementedError('VB1 skeleton')`.
"""

from __future__ import annotations

from typing import Any, Final

SKELETON: Final = "VB1 skeleton"
SCRIPTS: Final = ("book_and_confirm", "unknown_caller_handoff", "decline")


async def run_scripted_call(ingress_app: Any, script: str) -> list[dict[str, Any]]:
    """Drive one scripted call (`script` in SCRIPTS); returns the labelled step results."""
    raise NotImplementedError(SKELETON)
