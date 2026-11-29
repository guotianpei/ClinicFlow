"""O01 parity oracle: D1 decisions are unchanged when the obligation policy moves into rules.

Architecture v2 §8 parity: for every decision-bearing D1 control input, the decision outputs
and the decision branch choices are identical before and after the move; only identity
fields change (bundle digest, input digest, evaluator version, the moved rules' own trace
entries), and every obligation's `rule_ref` must name a rule of the governing bundle that
actually fired for that obligation.

The corpus (fixtures/d1_parity_corpus.json) was captured from the merged D1 baseline
(main 8fe0b24): every `evaluate` call made by tests/m05/assessment, recorded with its test
node id. Calls whose result is `rejected` and tests that never call `evaluate` are
structural-only controls, listed separately in the corpus and not compared here.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

IDENTITY_TRACE_FIELDS = ("input_digest", "bundle_digest", "evaluator_version", "criteria",
                         "policy_bundle")


def decision_outputs(result: Mapping[str, Any]) -> dict[str, Any]:
    """Result minus trace/replay record, minus per-item D2 annotations (rule_ref, route)."""
    out = copy.deepcopy({k: v for k, v in result.items()
                         if k not in ("trace", "replay_record")})
    for group in ("questions", "obligations"):
        for item in out.get(group, []):
            item.pop("rule_ref", None)
            item.pop("route", None)
    return out


def branch_choices(result: Mapping[str, Any], original_rule_ids: set[str]) -> dict[str, Any]:
    """Decision-bearing trace: the original rules' branch outcomes plus the other trace
    decisions (suppressed, bindings, context, local date/time); identity fields exempt."""
    trace = result.get("trace") or {}
    criteria = [[c["criterion"], c["question_key"], c["rule_id"], c["rule_version"],
                 c["branch"], c["outcome"], c["reason"]]
                for c in trace.get("criteria", []) if c["rule_id"] in original_rule_ids]
    rest = {k: v for k, v in trace.items() if k not in IDENTITY_TRACE_FIELDS}
    return {"criteria": sorted(criteria, key=repr), "trace": rest}


def rule_ref_problems(result: Mapping[str, Any], bundle: Mapping[str, Any]) -> list[str]:
    """Every obligation's rule_ref names an `obligation` rule of the governing bundle that
    applies to its question type, fired (true/unknown) for its question and governs it among
    the fired rules of its own policy phase."""
    rules = {(r["rule_id"], r["version"]): r for r in bundle["rules"]}
    criteria = result.get("trace", {}).get("criteria", [])
    keys = {(q["type"], repr(sorted(q["scope"].items()))): q["key"]
            for q in result.get("questions", [])}
    problems: list[str] = []
    for ob in result.get("obligations", []):
        ref = ob.get("rule_ref")
        if not isinstance(ref, list) or len(ref) != 2:
            problems.append(f"{ob['key']}: rule_ref missing or malformed")
            continue
        rule = rules.get((ref[0], ref[1]))
        if rule is None:
            problems.append(f"{ob['key']}: {ref} not in governing bundle")
            continue
        if rule["criterion"] != "obligation":
            problems.append(f"{ob['key']}: {ref} is not an obligation rule")
            continue
        qtype = ob.get("question_type")
        if "*" not in rule["question_types"] and qtype not in rule["question_types"]:
            problems.append(f"{ob['key']}: {ref} does not apply to {qtype}")
            continue
        qkey = keys.get((qtype, repr(sorted(ob.get("scope", {}).items()))))
        # A carried-over work item is traced under the obligation it decided (`subject`).
        def same(c: Mapping[str, Any], carry: bool = rule.get("phase") == "carry",
                 ob_key: Any = ob["key"], qkey: Any = qkey) -> bool:
            if carry:
                return bool(c.get("subject") == ob_key)
            return bool(c["question_key"] == qkey and "subject" not in c)

        fired = [c for c in criteria if c["rule_id"] == ref[0]
                 and c["rule_version"] == ref[1] and c["criterion"] == "obligation"
                 and c["branch"] in ("true", "unknown") and same(c)]
        if not fired:
            problems.append(f"{ob['key']}: {ref} did not fire for question {qkey}")
            continue
        # Governing = the fired obligation rule of highest precedence (lowest priority) for
        # this question within the same policy phase (CFG-17 `phase`; the clinic's trigger
        # rules carry none); a fired but outranked rule is the wrong reference (green M9).
        fired_all = [rules[(c["rule_id"], c["rule_version"])] for c in criteria
                     if c["criterion"] == "obligation" and same(c)
                     and c["branch"] in ("true", "unknown")
                     and (c["rule_id"], c["rule_version"]) in rules
                     and rules[(c["rule_id"], c["rule_version"])].get("phase")
                     == rule.get("phase")]
        if rule["priority"] != min(r["priority"] for r in fired_all):
            problems.append(f"{ob['key']}: {ref} fired but does not govern question {qkey}")
    return problems
