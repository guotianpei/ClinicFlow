"""CFG-17: the follow-up and action policy as inspectable, versioned rules (D2 arch. v2 §8).

The decision table that D1 encoded in evaluator branches is data here. Three rule phases,
each an ordinary `obligation` or `action_priority` rule carrying a `phase` marker:

- `branch` (obligation): per required question, after the clinic's own obligation rules
  have produced their trigger (`obligation.kind`). The governing branch rule decides whether
  an obligation is created, retained, closed, blocked or scheduled, and its type, owner
  mode, state, queue, action, dependency blocking and the reason shown while the answer is
  missing. It may also close the question's existing work item.
- `carry` (obligation): per carried-over work item that no question claimed.
- `rank` (action_priority): how ranked actions are ordered: which (mode, state) pairs are
  prominent, and the tie-break sequence after the clinic's action order.

`with_obligation_policy(bundle)` seeds a legacy bundle once with the reference rules and
marks it `"obligation_policy": "explicit"`; a marked bundle is left as configured (even with
every policy rule removed), so a clinic draft can change,
reprioritise, replace or delete any of them and the change is previewable. The evaluator
interprets only these rules for a bundle that carries them; for a D1 schema-v1 bundle
without them it interprets the same reference table without tracing it, so D1 decisions are
unchanged (corpus parity, test O01).

Output values are literals, `{path}` / `{path|default}` placeholders over a closed set of
view paths, or `{"field": path, "map": {...}, "default": value}`. Validation is static.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping
from typing import Any, Final

PHASES: Final = frozenset({"branch", "carry", "rank"})
MARKER: Final = "obligation_policy"      # the persisted policy-format marker
EXPLICIT: Final = "explicit"
PHASE_CRITERION: Final = {"branch": "obligation", "carry": "obligation",
                          "rank": "action_priority"}
PLACEHOLDER_PATHS: Final = frozenset({
    "question.type", "question.unknown_dimension", "trigger.queue", "work.type",
    "work.state", "existing.state"})
OBLIGATION_FIELDS: Final = ("type", "mode", "state", "queue", "action")
OBLIGATION_FLAGS: Final = ("adopt_existing", "dependency_block")
MODES: Final = frozenset({"staff", "system"})
STATES: Final = frozenset({"ready", "waiting", "blocked", "closed"})
RANK_KEYS: Final = frozenset({"due_present", "due", "obligation_key", "code"})
NONE: Final = "none"   # the explicit "absent" value in every policy view (never Unknown)
_PLACEHOLDER: Final = re.compile(r"\{([a-z_.]+)(?:\|([A-Za-z0-9_]*))?\}")
_TEXT: Final = re.compile(r"^[A-Za-z0-9_{}.|]+$")


class PolicyInvalid(ValueError):
    pass


# ----------------------------------------------------------------------------- expressions


def _f(path: str) -> dict[str, Any]:
    return {"op": "field", "path": path}


def _eq(path: str, value: Any) -> dict[str, Any]:
    return {"op": "eq", "left": _f(path), "right": {"op": "lit", "value": value}}


def _in(path: str, values: list[str]) -> dict[str, Any]:
    return {"op": "in", "item": _f(path), "set": {"op": "lit", "value": values}}


def _and(*args: dict[str, Any]) -> dict[str, Any]:
    return {"op": "and", "args": list(args)}


def _not(arg: dict[str, Any]) -> dict[str, Any]:
    return {"op": "not", "arg": arg}


TRUE: Final = {"op": "lit", "value": True}


def _ob(otype: Any, mode: str, state: Any, queue: Any, action: Any, *,
        adopt_existing: bool = False, dependency_block: bool = False,
        missing_reason: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"type": otype, "mode": mode, "state": state, "queue": queue,
                           "action": action, "adopt_existing": adopt_existing,
                           "dependency_block": dependency_block}
    if missing_reason is not None:
        out["missing_reason"] = missing_reason
    return out


CLOSE_WORK: Final = _ob("{work.type}", "staff", "closed", "verification", "VERIFY")
_STAFF_VERIFY: Final = _ob("verification", "staff", "ready", "verification", "VERIFY",
                           dependency_block=True)
FAIL_CLOSED: Final[dict[str, Any]] = {"branch": "fail_closed", "obligation": _STAFF_VERIFY,
                      "close_work": None}


def _rule(rule_id: str, phase: str, priority: int, when: dict[str, Any],
          then: dict[str, Any], *, types: tuple[str, ...] = ("*",),
          unknown: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"rule_id": rule_id, "version": 1, "criterion": PHASE_CRITERION[phase],
            "phase": phase, "question_types": list(types), "priority": priority,
            "depends_on": [], "when": when, "then": then,
            "unknown": copy.deepcopy(unknown if unknown is not None else FAIL_CLOSED)}


def _branch(name: str, obligation: dict[str, Any] | None, *,
            close_work: bool = False) -> dict[str, Any]:
    return {"branch": name, "obligation": obligation,
            "close_work": copy.deepcopy(CLOSE_WORK) if close_work else None}


_RESOLVED_STATE: Final = {"field": "existing.state", "map": {"closed": "closed"},
                          "default": "ready"}

# The reference decision table, in D1's evaluation order (lower priority decides first).
BRANCH_RULES: Final[tuple[dict[str, Any], ...]] = (
    _rule("OBL-BR-RESOLVED-DISPOSITION", "branch", 1_000_100,
          _and(_eq("question.resolved", True), _eq("obligation.kind", "disposition")),
          _branch("resolved_disposition",
                  _ob("disposition", "staff", _RESOLVED_STATE, "{trigger.queue|clinic}",
                      "DISPOSE", adopt_existing=True), close_work=True)),
    _rule("OBL-BR-RESOLVED-HANDOFF", "branch", 1_000_110,
          _and(_eq("question.resolved", True), _eq("obligation.kind", "handoff_auth")),
          _branch("resolved_handoff",
                  _ob("handoff_auth", "staff", _RESOLVED_STATE, "{trigger.queue|clinic}",
                      "HANDOFF_AUTH", adopt_existing=True), close_work=True)),
    _rule("OBL-BR-RESOLVED", "branch", 1_000_120, _eq("question.resolved", True),
          _branch("resolved", None, close_work=True)),
    _rule("OBL-BR-WORK-CLOSED", "branch", 1_000_200, _eq("work.state", "closed"),
          _branch("work_closed", None, close_work=True)),
    _rule("OBL-BR-POLICY-SILENT", "branch", 1_000_300,
          _and(_eq("question.type", "policy"),
               _not(_eq("obligation.kind", "clarification"))),
          _branch("policy_silent", None)),
    _rule("OBL-BR-CLARIFY-PRIORITY", "branch", 1_000_310, _eq("question.type", "priority"),
          _branch("clarify_priority", _ob("clarification", "staff", "ready", "verification",
                                          "CLARIFY_PRIORITY"))),
    _rule("OBL-BR-CLARIFY-CATEGORY", "branch", 1_000_320,
          _in("question.type", ["category", "policy"]),
          _branch("clarify_category", _ob("clarification", "staff", "ready", "verification",
                                          "CLARIFY_CATEGORY"))),
    _rule("OBL-BR-CLARIFY-DIMENSION", "branch", 1_000_400,
          _not(_eq("question.unknown_dimension", NONE)),
          _branch("clarify_dimension",
                  _ob("clarification", "staff", "ready", "verification",
                      "CLARIFY_{question.unknown_dimension}"))),
    _rule("OBL-BR-REVIEW-DUE", "branch", 1_000_500, _eq("obligation.kind", "review_due"),
          _branch("review_due", _ob("verification", "staff", "ready", "verification",
                                    "REVIEW_REPLY", dependency_block=True,
                                    missing_reason="review_due"))),
    _rule("OBL-BR-AWAITING-REPLY", "branch", 1_000_510,
          _eq("work.contact", "awaiting_reply"),
          _branch("awaiting_reply", _ob("verification", "staff", "waiting", "verification",
                                        "WAIT_REPLY", dependency_block=True,
                                        missing_reason="awaiting_reply"))),
    _rule("OBL-BR-RECOVERY-PENDING", "branch", 1_000_520, _eq("work.recovery", "pending"),
          _branch("recovery_pending", _ob("verification", "system", "waiting", "system",
                                          "WAIT_AUTO", dependency_block=True,
                                          missing_reason="recovery_pending"))),
    _rule("OBL-BR-RECOVERY-EXHAUSTED", "branch", 1_000_530,
          _eq("work.recovery", "exhausted"),
          _branch("recovery_exhausted", _ob("verification", "staff", "ready", "verification",
                                            "VERIFY", dependency_block=True,
                                            missing_reason="recovery_exhausted"))),
    _rule("OBL-BR-CONFLICTING", "branch", 1_000_540,
          _eq("question.adequacy", "conflicting"),
          _branch("conflicting", _ob("verification", "staff", "ready", "verification",
                                     "RESOLVE_CONFLICT", dependency_block=True))),
    _rule("OBL-BR-UNRESOLVED", "branch", 1_000_550, _eq("obligation.kind", "unresolved"),
          _branch("unresolved", _ob("verification", "staff", "blocked", "verification",
                                    "VERIFY", dependency_block=True))),
    _rule("OBL-BR-AUTOMATIC", "branch", 1_000_560,
          _and(_eq("obligation.kind", NONE), _eq("route", "automatic_available")),
          _branch("automatic", _ob("verification", "system", "ready", "system",
                                   "CHECK_{question.type}", dependency_block=True))),
    _rule("OBL-BR-STAFF-VERIFY", "branch", 1_000_900, TRUE,
          _branch("staff_verify", copy.deepcopy(_STAFF_VERIFY))),
)

_CARRY_STATE: Final = {"field": "work.state", "map": {"closed": "closed",
                                                      "waiting": "waiting"},
                       "default": "ready"}
_CARRY_FAIL: Final = {"branch": "carry_fail_closed",
                      "obligation": _ob("{work.type|verification}", "staff", _CARRY_STATE,
                                        "verification", "VERIFY")}

CARRY_RULES: Final[tuple[dict[str, Any], ...]] = (
    _rule("OBL-CARRY-DOCUMENTATION", "carry", 1_000_000, _eq("work.type", "documentation"),
          {"branch": "carry_documentation",
           "obligation": _ob("documentation", "staff", _CARRY_STATE, "chart", "DOCUMENT")},
          unknown=_CARRY_FAIL),
    _rule("OBL-CARRY-DISPOSITION", "carry", 1_000_010, _eq("work.type", "disposition"),
          {"branch": "carry_disposition",
           "obligation": _ob("disposition", "staff", _CARRY_STATE, "clinic", "DISPOSE")},
          unknown=_CARRY_FAIL),
    _rule("OBL-CARRY-HANDOFF", "carry", 1_000_020, _eq("work.type", "handoff_auth"),
          {"branch": "carry_handoff",
           "obligation": _ob("handoff_auth", "staff", _CARRY_STATE, "authorization",
                             "HANDOFF_AUTH")},
          unknown=_CARRY_FAIL),
    _rule("OBL-CARRY-OTHER", "carry", 1_000_900, TRUE,
          {"branch": "carry_other",
           "obligation": _ob("{work.type|verification}", "staff", _CARRY_STATE,
                             "verification", "VERIFY")},
          unknown=_CARRY_FAIL),
)

RANK_RULE: Final = _rule(
    "ACT-RANK", "rank", 1_000_000, TRUE,
    {"prominent": [{"mode": "staff", "state": "ready"}],
     "tie_break": ["due_present", "due", "obligation_key", "code"]},
    unknown={"prominent": [{"mode": "staff", "state": "ready"}],
             "tie_break": ["due_present", "due", "obligation_key", "code"]})

REFERENCE_RULES: Final = (*BRANCH_RULES, *CARRY_RULES, RANK_RULE)


def with_obligation_policy(bundle: Mapping[str, Any]) -> dict[str, Any]:
    """A copy of `bundle` carrying the policy rules. A legacy bundle (no policy-phase rule)
    is seeded once with the reference rules whose IDs it does not define; a bundle that
    already carries the policy is returned unchanged, so a clinic's edits, reprioritisation,
    replacements and deliberate deletions all survive (Codex r3 review)."""
    out = copy.deepcopy(dict(bundle))
    rules = list(out.get("rules", []))
    if carries_policy(out):
        return out
    out[MARKER] = EXPLICIT
    present = {r.get("rule_id") for r in rules if isinstance(r, Mapping)}
    rules.extend(copy.deepcopy(r) for r in REFERENCE_RULES if r["rule_id"] not in present)
    out["rules"] = rules
    return out


def carries_policy(bundle: Mapping[str, Any]) -> bool:
    """A configured policy: the explicit format marker, or (pre-marker drafts) any policy
    phase rule. A configured policy is interpreted as it stands, even with no rules left."""
    rules = bundle.get("rules") or []
    return bundle.get(MARKER) == EXPLICIT or any(
        isinstance(r, Mapping) and "phase" in r for r in rules)


def phase_rules(bundle: Mapping[str, Any], phase: str) -> list[Mapping[str, Any]]:
    """The bundle's rules of `phase` when it carries a configured policy, otherwise the
    reference rules (D1 schema-v1 legacy bundles)."""
    if carries_policy(bundle):
        return [r for r in bundle.get("rules") or [] if isinstance(r, Mapping)
                and r.get("phase") == phase]
    return [r for r in REFERENCE_RULES if r["phase"] == phase]


# ----------------------------------------------------------------------------- validation


def _check_value(value: Any) -> None:
    if isinstance(value, str):
        if not value or not _TEXT.match(value):
            raise PolicyInvalid("invalid_policy_output")
        stripped = _PLACEHOLDER.sub("", value)
        if "{" in stripped or "}" in stripped:
            raise PolicyInvalid("invalid_policy_output")
        for match in _PLACEHOLDER.finditer(value):
            if match.group(1) not in PLACEHOLDER_PATHS:
                raise PolicyInvalid("invalid_policy_output")
        return
    if isinstance(value, Mapping) and set(value) == {"field", "map", "default"} and \
            value["field"] in PLACEHOLDER_PATHS and isinstance(value["map"], Mapping) and \
            all(isinstance(k, str) and isinstance(v, str) and v
                for k, v in value["map"].items()) and isinstance(value["default"], str) \
            and value["default"]:
        return
    raise PolicyInvalid("invalid_policy_output")


def _check_obligation(spec: Any) -> None:
    if spec is None:
        return
    if not isinstance(spec, Mapping) or any(k not in spec for k in OBLIGATION_FIELDS):
        raise PolicyInvalid("invalid_policy_output")
    allowed = set(OBLIGATION_FIELDS) | set(OBLIGATION_FLAGS) | {"missing_reason"}
    if set(spec) - allowed:
        raise PolicyInvalid("invalid_policy_output")
    for name in OBLIGATION_FIELDS:
        _check_value(spec[name])
    if spec["mode"] not in MODES:
        raise PolicyInvalid("invalid_policy_output")
    if isinstance(spec["state"], str) and "{" not in spec["state"] and \
            spec["state"] not in STATES:
        raise PolicyInvalid("invalid_policy_output")
    if isinstance(spec["state"], Mapping) and not (
            set(spec["state"]["map"].values()) | {spec["state"]["default"]}) <= STATES:
        raise PolicyInvalid("invalid_policy_output")
    for flag in OBLIGATION_FLAGS:
        if not isinstance(spec.get(flag, False), bool):
            raise PolicyInvalid("invalid_policy_output")
    reason = spec.get("missing_reason")
    if reason is not None and not (isinstance(reason, str) and re.match(r"^[a-z_]+$",
                                                                        reason)):
        raise PolicyInvalid("invalid_policy_output")


def _check_outcome(phase: str, out: Any) -> None:
    if not isinstance(out, Mapping):
        raise PolicyInvalid("invalid_policy_output")
    if phase == "rank":
        prominent, tie = out.get("prominent"), out.get("tie_break")
        if set(out) - {"prominent", "tie_break"} or not isinstance(prominent, list) or \
                not isinstance(tie, list) or not set(tie) <= RANK_KEYS or \
                len(set(tie)) != len(tie):
            raise PolicyInvalid("invalid_policy_output")
        for p in prominent:
            if not (isinstance(p, Mapping) and set(p) == {"mode", "state"}
                    and p["mode"] in MODES and p["state"] in STATES):
                raise PolicyInvalid("invalid_policy_output")
        return
    if not isinstance(out.get("branch"), str) or not out["branch"]:
        raise PolicyInvalid("invalid_policy_output")
    keys = {"branch", "obligation"} | ({"close_work"} if phase == "branch" else set())
    if set(out) - keys or "obligation" not in out:
        raise PolicyInvalid("invalid_policy_output")
    _check_obligation(out["obligation"])
    if phase == "branch":
        _check_obligation(out.get("close_work"))
    elif out["obligation"] is None:
        raise PolicyInvalid("invalid_policy_output")


def check_policy_rule(rule: Mapping[str, Any]) -> None:
    """Raise PolicyInvalid unless a phase-marked rule is well formed (static check)."""
    phase = rule.get("phase")
    if phase not in PHASES or rule.get("criterion") != PHASE_CRITERION[str(phase)]:
        raise PolicyInvalid("invalid_policy_output")
    _check_outcome(str(phase), rule.get("then"))
    _check_outcome(str(phase), rule.get("unknown"))


# ----------------------------------------------------------------------------- rendering


def render(value: Any, view: Mapping[str, Any]) -> Any:
    """Render one validated output value against a policy view."""
    if isinstance(value, Mapping):
        got = view.get(value["field"], NONE)
        return value["map"].get(got, value["default"]) if isinstance(got, str) else \
            value["default"]

    def sub(match: re.Match[str]) -> str:
        got = view.get(match.group(1), NONE)
        if got in (None, NONE) and match.group(2) is not None:
            return match.group(2)
        return str(got)

    return _PLACEHOLDER.sub(sub, str(value))
