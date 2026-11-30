"""Appointment verification D3a statement keys (synthetic; composed behind `include_d3a`).

One capability, held only by the appointment-verification worker's timer-workload context.
Not activation-protected (the E2 worker keys precedent).
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

from haloflow.m01.statements import StatementDefinitions, StatementMode

WORKER_CAPABILITY: Final = "m05.verification.worker"
_FUNCTIONS: Final = ("context_sync", "evidence_append", "inputs", "publish", "advise", "claim",
                     "authorize", "complete", "fail_not_sent", "take_over", "restrict",
                     "questions", "snapshot", "backfill", "services_put")
KEYS: Final = MappingProxyType({name: f"m05.verification.{name}" for name in _FUNCTIONS})
DUE_V2_KEY: Final = "m05.eligibility.due_v2"
DISPATCH_V2_KEY: Final = "m05.eligibility.dispatch_v2"

D3A_STATEMENTS: Final[StatementDefinitions] = MappingProxyType({
    **{KEYS[name]: (StatementMode.WRITE, WORKER_CAPABILITY,
                    f"SELECT m05_av_{name}(%(command)s)") for name in _FUNCTIONS},
    DUE_V2_KEY: (StatementMode.WRITE, "m05.eligibility.worker",
                 "SELECT m05_el_due_v2(%(command)s)"),
    DISPATCH_V2_KEY: (StatementMode.WRITE, "m05.eligibility.worker",
                      "SELECT m05_el_dispatch_v2(%(command)s)"),
})
