"""vbc statement keys (synthetic; `include_vbc_ops`). SYNTHETIC ONLY.

G-OPS CP-H (plan v1r3 section 4, Codex ALIGN 2dab45a3): the health read `m05.voice.vbc.health`
(t254), StatementMode.READ, capability `m05.voice.vbc.health`, NOT activation-protected (a
gateway-boundary property; the synthetic install keeps activation records sealed, plan 3.3).
The eleven runtime keys (t240..t250, WRITE, capability `m05.voice.vbc`, activation-protected)
are CP-R and are not composed here yet.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

from haloflow.m01.statements import StatementDefinitions, StatementMode
from haloflow.m05.vbc_units import HEALTH_GATEWAY

HEALTH_CAPABILITY: Final = "m05.voice.vbc.health"
HEALTH_KEY: Final = "m05.voice.vbc.health"

VBC_HEALTH_STATEMENTS: Final[StatementDefinitions] = MappingProxyType({
    HEALTH_KEY: (StatementMode.READ, HEALTH_CAPABILITY, f"SELECT {HEALTH_GATEWAY}(%(command)s)"),
})

__all__ = ["HEALTH_CAPABILITY", "HEALTH_KEY", "VBC_HEALTH_STATEMENTS"]
