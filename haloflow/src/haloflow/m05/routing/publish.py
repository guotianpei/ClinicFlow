"""Publication as pure state transitions, preview and impact (architecture v2 §6).

Every transition takes a state and returns (new_state, record) without mutating its inputs.
Records are bound to the digest of the draft plus every material dependency; activation
needs a current validation, preview and approval, and a matching expected active revision.
Restrictions live outside revisions and survive rollback. Nothing here enables a connection.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from typing import Any

from haloflow.m05.assessment import digest, evaluate, question_instances, with_obligation_policy

from .catalog import TYPE_CAPABILITY
from .resolve import LIMITS, ConfigRejected, matches, resolve, validate

Json = dict[str, Any]
ZERO_EFFECTS = {"sends": 0, "db_writes": 0, "staff_mutations": 0, "ehr_writes": 0}


class PublicationRefused(ValueError):
    def __init__(self, code: str, changed: Sequence[str] = ()) -> None:
        super().__init__(code)
        self.code = code
        self.changed = list(changed)


def _record(kind: str, revision: str, actor: str, reason: str, at: str,
            bound: Mapping[str, Any], **extra: Any) -> Json:
    if not actor or not reason:
        raise PublicationRefused("actor_and_reason_required")
    return {"kind": kind, "revision": revision, "actor": actor, "reason": reason,
            "effective_at": at, "bound": dict(bound), **extra}


def _bound(draft: Mapping[str, Any], deps: Mapping[str, Any]) -> Json:
    return {"draft": digest(dict(draft)), **dict(deps)}


def initial_state(config: Mapping[str, Any], *, revision: str, actor: str, reason: str,
                  at: str) -> Json:
    validate(config)
    rec = _record("initial", revision, actor, reason, at,
                  {"draft": digest({"revision": revision, "config": dict(config)})})
    return {"active": revision,
            "revisions": {revision: {"config": copy.deepcopy(dict(config)),
                                     "policy": None, "status": "active"}},
            "pending": {}, "history": [rec],
            "restrictions": {"paused_operations": [], "revoked_permissions": []}}


def _next(state: Mapping[str, Any]) -> Json:
    return copy.deepcopy(dict(state))


def validate_draft(state: Mapping[str, Any], draft: Mapping[str, Any],
                   deps: Mapping[str, Any], *, actor: str, reason: str,
                   at: str) -> tuple[Json, Json]:
    warnings = validate(draft["config"], draft=True)
    st = _next(state)
    bound = _bound(draft, deps)
    rec = _record("validate", str(draft["revision"]), actor, reason, at, bound,
                  warnings=warnings)
    st["pending"].setdefault(str(draft["revision"]), {})["validation"] = bound
    st["history"].append(rec)
    return st, rec


def approve(state: Mapping[str, Any], draft: Mapping[str, Any], deps: Mapping[str, Any], *,
            actor: str, reason: str, at: str) -> tuple[Json, Json]:
    bound = _bound(draft, deps)
    pending = dict(state.get("pending", {})).get(str(draft["revision"]), {})
    for step in ("validation", "preview"):
        _check(pending.get(step), bound, step)
    st = _next(state)
    rec = _record("approve", str(draft["revision"]), actor, reason, at, bound)
    st["pending"].setdefault(str(draft["revision"]), {})["approval"] = bound
    st["history"].append(rec)
    return st, rec


def _check(have: Mapping[str, Any] | None, bound: Mapping[str, Any], step: str) -> None:
    if have is None:
        raise PublicationRefused(f"{step}_required")
    changed = sorted(k for k in bound if have.get(k) != bound[k])
    if changed:
        raise PublicationRefused(f"stale_{step}", changed)


def activate(state: Mapping[str, Any], draft: Mapping[str, Any], deps: Mapping[str, Any], *,
             expected_active: str, actor: str, reason: str, at: str) -> tuple[Json, Json]:
    if state["active"] != expected_active:
        raise PublicationRefused("stale_editor", ["active"])
    bound = _bound(draft, deps)
    pending = dict(state.get("pending", {})).get(str(draft["revision"]), {})
    for step in ("validation", "preview", "approval"):
        _check(pending.get(step), bound, step)
    st = _next(state)
    revision = str(draft["revision"])
    st["revisions"][st["active"]]["status"] = "inactive"
    st["revisions"][revision] = {"config": copy.deepcopy(dict(draft["config"])),
                                 "policy": copy.deepcopy(draft.get("policy")),
                                 "status": "active"}
    st["active"] = revision
    rec = _record("activate", revision, actor, reason, at, bound)
    st["history"].append(rec)
    return st, rec


def rollback(state: Mapping[str, Any], to_revision: str, *, expected_active: str, actor: str,
             reason: str, at: str) -> tuple[Json, Json]:
    if state["active"] != expected_active:
        raise PublicationRefused("stale_editor", ["active"])
    if to_revision not in state["revisions"]:
        raise PublicationRefused("unknown_revision")
    st = _next(state)
    st["revisions"][st["active"]]["status"] = "inactive"
    st["revisions"][to_revision]["status"] = "active"
    st["active"] = to_revision
    rec = _record("rollback", to_revision, actor, reason, at, {"from": expected_active})
    st["history"].append(rec)
    return st, rec


def retire(state: Mapping[str, Any], revision: str, *, actor: str, reason: str,
           at: str) -> tuple[Json, Json]:
    if revision == state["active"] or revision not in state["revisions"]:
        raise PublicationRefused("cannot_retire")
    st = _next(state)
    st["revisions"][revision]["status"] = "retired"
    rec = _record("retire", revision, actor, reason, at, {})
    st["history"].append(rec)
    return st, rec


def add_restriction(state: Mapping[str, Any], restriction: Mapping[str, Any], *, actor: str,
                    reason: str, at: str) -> tuple[Json, Json]:
    st = _next(state)
    if "pause_operation" in restriction:
        st["restrictions"]["paused_operations"] = sorted(
            set(st["restrictions"]["paused_operations"]) | {restriction["pause_operation"]})
    if "revoke_permission" in restriction:
        st["restrictions"]["revoked_permissions"] = sorted(
            set(st["restrictions"]["revoked_permissions"]) | {restriction["revoke_permission"]})
    rec = _record("restrict", str(st["active"]), actor, reason, at, dict(restriction))
    st["history"].append(rec)
    return st, rec


def effective_snapshot(state: Mapping[str, Any]) -> Json:
    active = state["revisions"][state["active"]]
    return {"revision": state["active"], "config_digest": digest(active["config"]),
            "restrictions": copy.deepcopy(state["restrictions"]), "connections_enabled": []}


# ---------------------------------------------------------------------------- preview


def _restrictions(env: Mapping[str, Any], extra: Mapping[str, Any] | None = None) -> Json:
    base = dict(env.get("restrictions") or {})
    paused = set(base.get("paused_operations", [])) | set((extra or {}).get(
        "paused_operations", []))
    revoked = set(base.get("revoked_permissions", [])) | set((extra or {}).get(
        "revoked_permissions", []))
    return {"version": base.get("version", 1), "paused_operations": sorted(paused),
            "revoked_permissions": sorted(revoked)}


def decide(config: Mapping[str, Any], request: Mapping[str, Any], env: Mapping[str, Any], *,
           policy: Mapping[str, Any] | None = None,
           restrictions: Mapping[str, Any] | None = None) -> tuple[Json, Json]:
    """(route decisions, D1 v2 evaluation) of one appointment under one configuration."""
    req = copy.deepcopy(dict(request))
    if policy is not None:
        req["snapshots"]["policy"] = copy.deepcopy(dict(policy))
    req["snapshots"]["policy"] = with_obligation_policy(req["snapshots"]["policy"])
    decisions = resolve(question_instances(req), config, env.get("readiness") or {},
                        _restrictions(env, restrictions),
                        list(req["snapshots"].get("permissions", [])))
    req["snapshots"]["route_decisions"] = decisions
    return decisions, evaluate(req, zones=env["zones"])


def _diff(before_d: Json, before: Json, after_d: Json, after: Json) -> Json:
    qb = {q["key"]: q for q in before["questions"]}
    qa = {q["key"]: q for q in after["questions"]}
    questions = [{"key": k, "type": (qa.get(k) or qb[k])["type"],
                  "change": "added" if k not in qb else "removed" if k not in qa else "changed"}
                 for k in sorted(set(qb) | set(qa))
                 if k not in qb or k not in qa or {x: y for x, y in qb[k].items()
                                                   if x != "route"}
                 != {x: y for x, y in qa[k].items() if x != "route"}]
    routes = []
    for k in sorted(set(before_d) | set(after_d)):
        b, a = before_d.get(k) or {}, after_d.get(k) or {}
        pair_b = {"availability": b.get("availability", "none"),
                  "operation_ref": b.get("operation_ref")}
        pair_a = {"availability": a.get("availability", "none"),
                  "operation_ref": a.get("operation_ref")}
        if pair_b != pair_a:
            qtype = (qa.get(k) or qb.get(k) or {}).get("type")
            routes.append({"question_key": k, "question_type": qtype, "before": pair_b,
                           "after": pair_a})
    ob = {o["key"]: o for o in before["obligations"]}
    oa = {o["key"]: o for o in after["obligations"]}
    obligations = [{"key": k, "change": "added" if k not in ob else "removed"
                    if k not in oa else "changed"}
                   for k in sorted(set(ob) | set(oa))
                   if k not in ob or k not in oa or ob[k] != oa[k]]
    return {"questions": questions, "routes": routes, "obligations": obligations,
            "follow_up": {"before": before["follow_up"], "after": after["follow_up"]},
            "actions": {"before": [a["code"] for a in before["actions"]],
                        "after": [a["code"] for a in after["actions"]]}}


def _problems(active: Mapping[str, Any], candidate: Mapping[str, Any],
              fixtures: Sequence[Mapping[str, Any]]) -> list[Json]:
    old = {m["mapping_id"]: m for m in active.get("mappings", [])}
    problems: list[Json] = []
    instances = [(f["context"]["appointment_id"], question_instances(f)) for f in fixtures]
    for m in candidate.get("mappings", []):
        prior = old.get(m["mapping_id"])
        if prior is None:
            continue
        pm, cm = prior.get("match") or {}, m.get("match") or {}
        if any(dim in pm and dim not in cm for dim in pm):
            problems.append({"code": "no_longer_matches", "mapping_id": m["mapping_id"]})
            continue
        added: Json = {}
        for dim, spec in cm.items():
            was = pm.get(dim) or {}
            if "exact" in spec and "exact" in was:
                extra = sorted(set(spec["exact"]) - set(was["exact"]))
                if extra:
                    added[dim] = extra
            elif "explicit_all" in spec and "explicit_all" not in was:
                added[dim] = ["explicit_all"]
        if added:
            newly = [aid for aid, insts in instances
                     if any(TYPE_CAPABILITY.get(str(i.get("type")))
                            == m.get("capability_key") and matches(m, i.get(
                         "route_scope") or {}) and not matches(prior, i.get(
                             "route_scope") or {}) for i in insts)]
            problems.append({"code": "broadened", "mapping_id": m["mapping_id"],
                             "added": added, "newly_matched": newly})
    return problems


def preview(state: Mapping[str, Any], draft: Mapping[str, Any], deps: Mapping[str, Any],
            env: Mapping[str, Any], fixtures: Sequence[Mapping[str, Any]], *, actor: str,
            reason: str, at: str) -> tuple[Json, Json]:
    if len(fixtures) > LIMITS["preview_fixtures"]:
        raise ConfigRejected("limit_exceeded:preview_fixtures")
    active = state["revisions"][state["active"]]
    restrictions = state.get("restrictions")
    appointments = []
    for fx in fixtures:
        bd, before = decide(active["config"], fx, env, policy=active.get("policy"),
                            restrictions=restrictions)
        ad, after = decide(draft["config"], fx, env, policy=draft.get("policy"),
                           restrictions=restrictions)
        trace: list[Json] = [{"question_key": k, "route_trace": ad[k]["trace"]}
                             for k in sorted(ad) if ad[k] != bd.get(k)]
        trace += [{"obligation_key": o["key"], "rule_ref": o.get("rule_ref")}
                  for o in after["obligations"]]
        appointments.append({"appointment_id": fx["context"]["appointment_id"],
                             "appointment_version": fx["context"]["appointment_version"],
                             "changes": _diff(bd, before, ad, after), "trace": trace})
    bound = _bound(draft, deps)
    rec = _record("preview", str(draft["revision"]), actor, reason, at, bound,
                  appointments=appointments,
                  problems=_problems(active["config"], draft["config"], fixtures),
                  effects=dict(ZERO_EFFECTS))
    st = _next(state)
    st["pending"].setdefault(str(draft["revision"]), {})["preview"] = bound
    st["history"].append({k: v for k, v in rec.items() if k != "appointments"})
    return st, rec


def impact(active: Mapping[str, Any], candidate: Mapping[str, Any],
           appointments: Sequence[Mapping[str, Any]], env: Mapping[str, Any]) -> list[Json]:
    """Future appointment revisions whose assessment would change (CFG-09); no recompute in
    place, no effects."""
    out = []
    for appt in appointments:
        _, before = decide(active, appt, env)
        _, after = decide(candidate, appt, env)
        strip = ("trace", "replay_record")
        if {k: v for k, v in before.items() if k not in strip} != {
                k: v for k, v in after.items() if k not in strip}:
            out.append({"appointment_id": appt["context"]["appointment_id"],
                        "appointment_version": appt["context"]["appointment_version"]})
    return out
