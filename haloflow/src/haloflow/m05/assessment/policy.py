"""CFG-17: the obligation policy as an inspectable, versioned rule (D2 architecture v2 §8).

`with_obligation_policy(bundle)` returns a copy of a D1 bundle that carries the moved policy:
an explicit lowest-precedence `obligation` rule (OBL-DEFAULT) that decides every obligation no
other rule decides, so every obligation in the output names the governing rule (`rule_ref`)
and the trace names the bundle (`policy_bundle`). Decision outputs are unchanged (parity is
asserted over the D1 corpus by test O01).
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any, Final

DEFAULT_RULE: Final = {
    "rule_id": "OBL-DEFAULT", "version": 1, "criterion": "obligation",
    "question_types": ["*"], "priority": 1_000_000, "depends_on": [],
    "when": {"op": "lit", "value": True},
    "then": {"outcome": "default"},
    "unknown": {"outcome": "default"},
}


def with_obligation_policy(bundle: Mapping[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(dict(bundle))
    rules = [r for r in out.get("rules", []) if r.get("rule_id") != DEFAULT_RULE["rule_id"]]
    rules.append(copy.deepcopy(DEFAULT_RULE))
    out["rules"] = rules
    return out
