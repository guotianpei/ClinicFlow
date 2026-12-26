"""vbc statement keys (synthetic; `include_vbc_ops`). SYNTHETIC ONLY.

G-OPS CP-H (plan v1r3 section 4, Codex ALIGN 2dab45a3): the health read `m05.voice.vbc.health`
(t254), StatementMode.READ, capability `m05.voice.vbc.health`, NOT activation-protected (a
gateway-boundary property; the synthetic install keeps activation records sealed, plan 3.3).
G-WIRE CP-R (plan v1r3 section 4) adds the eleven runtime keys `m05.voice.vbc.<name>`
(t240..t250, StatementMode.WRITE, capability `m05.voice.vbc`), every one activation-protected
(`VBC_RUNTIME_PROTECTED`). The controlled functions t251/t252 have no key.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

from haloflow.m01.statements import StatementDefinitions, StatementMode
from haloflow.m05.vbc_units import GATEWAY_NAMES, HEALTH_GATEWAY

HEALTH_CAPABILITY: Final = "m05.voice.vbc.health"
HEALTH_KEY: Final = "m05.voice.vbc.health"
#: the runtime principal's capability (plan 4)
RUNTIME_CAPABILITY: Final = "m05.voice.vbc"
#: gateway function names without a runtime key (controlled only, plan 4)
CONTROLLED_GATEWAYS: Final = ("m05_vbc_reconcile", "m05_vbc_read_canonical")
#: `<name>` -> `m05.voice.vbc.<name>` for the runtime gateways t240..t250, in unit order
RUNTIME_KEYS: Final = MappingProxyType({
    g.removeprefix("m05_vbc_"): f"m05.voice.vbc.{g.removeprefix('m05_vbc_')}"
    for g in GATEWAY_NAMES if g not in CONTROLLED_GATEWAYS})

VBC_HEALTH_STATEMENTS: Final[StatementDefinitions] = MappingProxyType({
    HEALTH_KEY: (StatementMode.READ, HEALTH_CAPABILITY, f"SELECT {HEALTH_GATEWAY}(%(command)s)"),
})

VBC_RUNTIME_STATEMENTS: Final[StatementDefinitions] = MappingProxyType({
    key: (StatementMode.WRITE, RUNTIME_CAPABILITY, f"SELECT m05_vbc_{name}(%(command)s)")
    for name, key in RUNTIME_KEYS.items()})
VBC_RUNTIME_PROTECTED: Final = frozenset(RUNTIME_KEYS.values())

__all__ = ["CONTROLLED_GATEWAYS", "HEALTH_CAPABILITY", "HEALTH_KEY", "RUNTIME_CAPABILITY",
           "RUNTIME_KEYS", "VBC_HEALTH_STATEMENTS", "VBC_RUNTIME_PROTECTED",
           "VBC_RUNTIME_STATEMENTS"]
