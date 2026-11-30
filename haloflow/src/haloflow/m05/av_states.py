"""Appointment verification D3a: the attempt state sets (one constant, D3 v2r1 section 1).

`UNRESOLVED` is shared by the `av_attempts_open` partial unique index predicate and the
claim function (asserted equal by test A28); D3b extends both together.
"""

from __future__ import annotations

from typing import Final

UNRESOLVED: Final = ("claimed", "dispatched", "acknowledged", "response_received",
                     "normalized", "reconciling")
TERMINAL: Final = ("settled", "failed", "superseded", "cancelled")
ALL_STATES: Final = (*UNRESOLVED, *TERMINAL)
CLAIM_RETRY_LIMIT: Final = 3
LEASE_S: Final = 60
MEMBERSHIP_OPERATION: Final = "SIM.membership.v1"
EVALUATOR_VERSION: Final = "d1.1"


def sql_list(states: tuple[str, ...]) -> str:
    """The SQL literal list of `states` ('a', 'b', ...)."""
    return ", ".join(f"'{s}'" for s in states)
