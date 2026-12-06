"""Voice booking V1 (VB1) statement keys (synthetic; `include_vb1`).

One capability, `m05.voice.booking`, held by the VB1 ingress / worker / sweeper workload
context. Every key is a WRITE: each gateway takes the session row lock or writes (v1r5 5.1).
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

from haloflow.m01.statements import StatementDefinitions, StatementMode
from haloflow.m05.vb_units import GATEWAY_NAMES

VOICE_CAPABILITY: Final = "m05.voice.booking"
KEYS: Final = MappingProxyType({
    name.removeprefix("m05_vb_"): f"m05.voice.{name.removeprefix('m05_vb_')}"
    for name, _tx in GATEWAY_NAMES})

VB1_STATEMENTS: Final[StatementDefinitions] = MappingProxyType({
    f"m05.voice.{name.removeprefix('m05_vb_')}": (StatementMode.WRITE, VOICE_CAPABILITY,
                                                  f"SELECT {name}(%(command)s)")
    for name, _tx in GATEWAY_NAMES})

__all__ = ["KEYS", "VB1_STATEMENTS", "VOICE_CAPABILITY"]
