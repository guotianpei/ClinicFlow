"""Appointment verification D3a/D3b statement keys (synthetic; `include_d3a` / `include_d3b`).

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
# D3b (behind `include_d3b`): the recovery transitions T13, T14, T17-T20 and authorize_send
# (D3a authorize plus the durable sender binding), same capability.
_D3B_FUNCTIONS: Final = ("acknowledge", "receive", "begin_reconcile", "reconciled",
                         "authorize_send",
                         # slice 2 (t182..t184): classified failure, eligible claim, resume
                         "fail", "claim_v2", "resume", "authorize_send_v2",
                         # slice 3 (t187..t190): route-derived bound claim, settle v2, scope
                         # budget (the worker v3 keys; t176/t178/t182 stay for their pins)
                         "claim_v3", "receive_v2", "reconciled_v2", "fail_v2")
D3B_KEYS: Final = MappingProxyType({name: f"m05.verification.{name}" for name in _D3B_FUNCTIONS})
ALL_KEYS: Final = MappingProxyType({**KEYS, **D3B_KEYS})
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

D3B_STATEMENTS: Final[StatementDefinitions] = MappingProxyType({
    D3B_KEYS[name]: (StatementMode.WRITE, WORKER_CAPABILITY, f"SELECT m05_av_{name}(%(command)s)")
    for name in _D3B_FUNCTIONS})
