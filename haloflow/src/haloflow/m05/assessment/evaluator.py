"""D1 offline evaluator (architecture v2 decision sequence 1-7; contract pins P2/P4).

Pure: one synthetic appointment revision in, a question-level assessment, obligations,
ranked proposed actions and a reproducible trace out. No queue or adapter receives the
actions; nothing is sent, written or mutated (`effects` is always zero).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import UTC, datetime
from fractions import Fraction
from typing import Any, Final, cast

from . import policy as pol
from .bundle import BundleRejected, validate_bundle
from .canonical import CanonicalError, canonical_bytes, digest, normalize
from .expressions import UNKNOWN, eval_expr
from .zones import ZoneData, ZoneMissing, local_datetime

EVALUATOR_VERSION: Final = "d1.1"
ZERO_EFFECTS: Final = {"sends": 0, "db_writes": 0, "staff_mutations": 0, "ehr_writes": 0}

_INSTANT: Final = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")
_FACT_TYPES: Final = frozenset({"AS", "AP", "RQ", "RS", "H"})   # D2 QUE-04/05 (packet §4)
_COVERAGE_TYPES: Final = frozenset({"M", "B", "A", "N", "deductible", "utilization"}) \
    | _FACT_TYPES
_SERVICE_TYPES: Final = frozenset({"B", "A", "deductible", "utilization"}) | _FACT_TYPES
SCHEMA_V2: Final = "d1.request.v2"
_META_TYPES: Final = frozenset({"category", "priority", "policy"})
_ABSENT_REASON: Final = {"N": "participation_absent"}
_STATUS_ACTIONS: Final = frozenset({"WAIT_AUTO", "WAIT_REPLY"})
_RESOLVED: Final = frozenset({"adequate", "justified"})
_FRESH_RANK: Final = {"fresh": 0, "unknown": 1, "stale": 2}


Json = dict[str, Any]


class _Reject(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _parse_instant(text: Any) -> datetime:
    if not isinstance(text, str) or not _INSTANT.match(text):
        raise _Reject("instant_precision")
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)


def _known(value: Any) -> bool:
    return value is not None and not (isinstance(value, Mapping) and "unknown" in value)


def _rejected(code: str, req: Any) -> Json:
    request_digest = digest(req) if isinstance(req, Mapping) else None
    return {
        "status": "rejected", "rejection": {"code": code}, "applicability": "unresolved",
        "configuration_exception": None, "questions": [], "completion": False,
        "obligations": [], "follow_up": "undetermined", "actions": [], "primary": None,
        "primary_state": "blocked", "effects": dict(ZERO_EFFECTS),
        "trace": {"input_digest": request_digest, "evaluator_version": EVALUATOR_VERSION,
                  "criteria": []},
        "replay_record": None,
    }


def evaluate(request: Mapping[str, Any], *, zones: ZoneData) -> Json:
    """Evaluate one canonical request. Never mutates `request`; never performs an effect."""
    try:
        req = normalize(request)
    except CanonicalError as exc:
        return _rejected(exc.code, None)
    try:
        return _Evaluation(req, zones).run()
    except _Reject as exc:
        return _rejected(exc.code, req)


def question_instances(request: Mapping[str, Any]) -> list[Json]:
    """The evaluator's question expansion with its keys (D2 architecture v2 §4a): exactly the
    questions `evaluate` produces, in its order, each with a `route_scope` for routing."""
    req = normalize(request)
    ev = _Evaluation(req, None)  # type: ignore[arg-type]  # expansion reads no zone data
    ev.coverages = {c["coverage_id"]: c for c in req["context"].get("coverages", [])}
    applicability = ev._applicability()
    questions, matched = ev._expand()
    if not matched:
        applicability = "unresolved"
    if applicability == "unresolved" or not questions:
        questions.append(ev._policy_question(applicability))
    return [{"key": q["key"], "type": q["type"], "scope": q["scope"],
             "route_scope": ev._route_scope(q)} for q in questions]


class _Evaluation:
    def __init__(self, req: Json, zones: ZoneData) -> None:
        self.req = req
        self.zones = zones
        self.criteria: list[Json] = []
        self.conflicts: list[Json] = []
        self.bindings: list[Json] = []

    # ------------------------------------------------------------------ rules

    def criterion(self, criterion: str, qtype: str, view: Mapping[str, Any],
                  question_key: str | None) -> Json | None:
        """Evaluate every clinic rule of `criterion` for `qtype`; return the winning outcome.

        Matching rules (True -> `then`, Unknown -> `unknown`) at the most precedent
        (lowest) priority decide. Equal outputs coalesce; different outputs record a
        configuration exception. Rule load order never decides (rules are a canonical set).
        Policy-phase rules (CFG-17) are not clinic triggers; `_phase` interprets them.
        """
        rules = [r for r in self.req["snapshots"]["policy"]["rules"]
                 if r["criterion"] == criterion and "phase" not in r
                 and ("*" in r["question_types"] or qtype in r["question_types"])]
        return self._select(criterion, rules, view, question_key, record=True)[0]

    def _phase(self, phase: str, qtype: str | None, view: Mapping[str, Any],
               question_key: str | None, *, record: bool = True,
               subject: str | None = None) -> tuple[Json, list[Any] | None]:
        """The governing CFG-17 policy rule of `phase` and its outcome. A bundle carrying
        the policy is interpreted and traced; a D1 schema-v1 bundle uses the reference
        table untraced. A tie between different outputs is a configuration exception and
        fails closed."""
        rules = [r for r in pol.phase_rules(self.req["snapshots"]["policy"]["rules"], phase)
                 if qtype is None or "*" in r["question_types"] or qtype in r["question_types"]]
        outcome, ref = self._select(pol.PHASE_CRITERION[phase], rules, view, question_key,
                                    record=record and self.moved_policy, subject=subject)
        if outcome is None:
            fallback = pol.RANK_RULE["unknown"] if phase == "rank" else pol.FAIL_CLOSED
            return dict(fallback), None
        return outcome, ref if self.moved_policy else None

    def _select(self, criterion: str, rules: list[Mapping[str, Any]],
                view: Mapping[str, Any], question_key: str | None, *,
                record: bool, subject: str | None = None
                ) -> tuple[Json | None, list[Any] | None]:
        rules = sorted(rules, key=lambda r: (r["priority"], r["rule_id"]))
        matched: list[tuple[int, str, Json]] = []
        versions: dict[str, int] = {}
        for rule in rules:
            truth = eval_expr(rule["when"], view)
            if truth is UNKNOWN:
                branch, outcome = "unknown", dict(rule["unknown"])
            elif truth is True:
                branch, outcome = "true", dict(rule["then"])
            else:
                branch, outcome = "false", None
            if record:
                self.criteria.append({
                    "criterion": criterion, "question_key": question_key,
                    "rule_id": rule["rule_id"], "rule_version": rule["version"],
                    "branch": branch,
                    "outcome": None if outcome is None else outcome.get(
                        "outcome", outcome.get("branch")),
                    "reason": None if outcome is None else outcome.get("reason"),
                    **({"subject": subject} if subject is not None else {}),
                })
            if outcome is not None:
                matched.append((rule["priority"], rule["rule_id"], outcome))
                versions[rule["rule_id"]] = rule["version"]
        if not matched:
            return None, None
        top = min(p for p, _, _ in matched)
        winners = [(rid, out) for p, rid, out in matched if p == top]
        outputs = {canonical_bytes(out) for _, out in winners}
        if len(outputs) > 1:
            self.conflicts.append({"criterion": criterion,
                                   "rule_ids": sorted(rid for rid, _ in winners)})
            return None, None
        return winners[0][1], [winners[0][0], versions[winners[0][0]]]

    # ------------------------------------------------------------------ run

    def run(self) -> Json:
        req = self.req
        ctx = req["context"]
        snapshots = req.get("snapshots")
        if not isinstance(snapshots, Mapping) or "policy" not in snapshots:
            raise _Reject("missing_content")
        self.instant = _parse_instant(req["evaluation_instant"])
        self._check_instants()
        try:
            validate_bundle(snapshots["policy"])
        except BundleRejected as exc:
            raise _Reject(exc.code) from exc
        self._check_record_versions()
        if ctx.get("environment") not in ("simulated", "sandbox"):
            raise _Reject("environment_mismatch")
        reference = snapshots.get("reference", {}).get("tzdata", {})
        if reference.get("release") != self.zones.release or \
                reference.get("digest") != self.zones.digest:
            raise _Reject("tzdata_mismatch")
        try:
            local = local_datetime(self.zones, ctx["clinic_zone"], self.instant)
        except ZoneMissing as exc:
            raise _Reject("zone_unavailable") from exc

        self.coverages = {c["coverage_id"]: c for c in ctx.get("coverages", [])}
        self.v2 = req.get("schema") == SCHEMA_V2
        self.routes: Mapping[str, Any] = {} if self.v2 else snapshots.get("routes", {})
        self.route_map: Mapping[str, Any] | None = snapshots.get("route_decisions") \
            if self.v2 else None
        self.permissions = set(snapshots.get("permissions", []))
        self.moved_policy = pol.carries_policy(snapshots["policy"]["rules"])

        applicability = self._applicability()
        questions, templates_matched = self._expand()
        if not templates_matched:
            applicability = "unresolved"
        if applicability == "unresolved" or not questions:
            questions.append(self._policy_question(applicability))
        for q in questions:
            if q["type"] not in _META_TYPES:
                self._assess(q, questions)
        self._referral_applicability(questions)
        if self.v2:
            for q in questions:
                if q["type"] not in _META_TYPES:
                    q["route"] = self._route_view(q)
        self._dependencies(questions)
        obligations = self._obligations(questions)
        exception = self.conflicts[0] if self.conflicts else None
        actions = [] if exception else self._actions(obligations)

        open_obligations = [o for o in obligations if o["state"] != "closed"]
        if any(o["mode"] == "staff" for o in open_obligations):
            follow_up = "yes"
        elif open_obligations or applicability == "unresolved":
            follow_up = "undetermined"
        else:
            follow_up = "no"
        completion = (exception is None and applicability == "resolved"
                      and all(q["adequacy"] in _RESOLVED for q in questions
                              if q["requiredness"] == "required"))
        if actions:
            primary_state = "action"
        elif exception or applicability == "unresolved" or any(
                o["state"] == "blocked" for o in open_obligations):
            primary_state = "blocked"
        else:
            primary_state = "none"

        input_digest = digest(req)
        bundle_digest = digest(snapshots["policy"])
        tz = {"release": self.zones.release, "digest": self.zones.digest}
        public_questions = [{k: v for k, v in q.items() if not k.startswith("_")}
                            for q in questions]
        public_obligations = [{k: v for k, v in o.items() if not k.startswith("_")}
                              for o in obligations]
        return {
            "status": "assessed", "rejection": None, "applicability": applicability,
            "configuration_exception": exception, "questions": public_questions,
            "completion": completion, "obligations": public_obligations,
            "follow_up": follow_up, "actions": actions,
            "primary": {"code": actions[0]["code"]} if actions else None,
            "primary_state": primary_state, "effects": dict(ZERO_EFFECTS),
            "trace": {
                "evaluator_version": EVALUATOR_VERSION,
                "evaluation_instant": req["evaluation_instant"],
                "evaluation_local_date": local.date().isoformat(),
                "evaluation_local_time": local.strftime("%H:%M:%S"),
                "service_date": ctx.get("service_date"),
                "input_digest": input_digest, "bundle_digest": bundle_digest, "tzdata": tz,
                "context": {"stated_reason": ctx.get("stated_reason"),
                            "booked_category": ctx.get("booked_category")},
                "suppressed": self._suppressed(),
                "bindings": self.bindings,
                "criteria": self.criteria,
                **({"policy_bundle": {"digest": bundle_digest,
                                      "version": snapshots["policy"].get("version")}}
                   if self.moved_policy else {}),
            },
            "replay_record": {"request": req, "input_digest": input_digest,
                              "bundle_digest": bundle_digest, "tzdata": tz},
        }

    # ------------------------------------------------------------------ validation

    def _check_instants(self) -> None:
        for ev in self.req.get("evidence", []):
            if ev.get("observed_at") is not None:
                _parse_instant(ev["observed_at"])
            if ev.get("retrieved_at") is not None:
                _parse_instant(ev["retrieved_at"])
        for ob in self.req.get("work", {}).get("obligations", []):
            for name in ("due", "review"):
                if ob.get(name) is not None:
                    _parse_instant(ob[name])

    def _check_record_versions(self) -> None:
        seen: dict[tuple[Any, Any], bytes] = {}
        for ev in self.req.get("evidence", []):
            ident = (ev.get("evidence_id"), ev.get("version"))
            body = canonical_bytes(ev)
            if ident in seen and seen[ident] != body:
                raise _Reject("conflicting_record_version")
            seen[ident] = body

    # ------------------------------------------------------------------ questions

    def _applicability(self) -> str:
        ctx = self.req["context"]
        view = {"context.environment": ctx.get("environment"),
                "context.service_date": ctx.get("service_date"),
                "evaluation_instant": self.req["evaluation_instant"]}
        outcome = self.criterion("applicability", "*", view, None)
        if outcome is not None and outcome.get("outcome") == "unresolved":
            return "unresolved"
        return "resolved"

    def _expand(self) -> tuple[list[Json], bool]:
        ctx = self.req["context"]
        policy = self.req["snapshots"]["policy"]
        payers = {c.get("payer") for c in self.coverages.values()}
        services = [s for s in ctx.get("services", []) if s.get("confirmed") is True]
        questions: dict[bytes, Json] = {}
        matched_any = False
        for service in services:
            for template in policy["templates"]:
                if template["category"] != service.get("category"):
                    continue
                if template.get("payer") not in (None, *payers):
                    continue
                matched_any = True
                for qdef in template["questions"]:
                    for scope in self._scopes(qdef["type"], service):
                        q = self._question(qdef, scope, template)
                        key = canonical_bytes({"type": q["type"], "scope": q["scope"]})
                        if key in questions:
                            if q["requiredness"] == "required":
                                questions[key]["requiredness"] = "required"
                            questions[key]["_depends_on"] = sorted(
                                set(questions[key]["_depends_on"]) | set(q["_depends_on"]))
                        else:
                            questions[key] = q
        ordered = [questions[k] for k in sorted(questions)]
        return ordered, matched_any

    def _scopes(self, qtype: str, service: Mapping[str, Any]) -> list[Json]:
        ctx = self.req["context"]
        if qtype not in _COVERAGE_TYPES:
            return [{}]
        out = []
        for cov in self.coverages.values():
            scope: Json = {"coverage_id": cov["coverage_id"], "coverage_version": cov["version"]}
            if qtype in _SERVICE_TYPES:
                scope["service_id"] = service["service_id"]
            if qtype == "N":
                scope["provider"] = ctx.get("provider")
                scope["site"] = ctx.get("site")
            out.append(scope)
        return out

    def _question(self, qdef: Mapping[str, Any], scope: Json,
                  template: Mapping[str, Any]) -> Json:
        ctx = self.req["context"]
        key = digest({"schema": "d1.key.v1", "kind": "question", "tenant": ctx["tenant"],
                      "clinic": ctx["clinic"], "source_system": ctx["source_system"],
                      "appointment_id": ctx["appointment_id"], "type": qdef["type"],
                      "scope": scope})
        q: Json = {"key": key, "type": qdef["type"], "scope": scope,
                   "requiredness": qdef["requiredness"], "applicability": "applicable",
                   "finding": "unknown", "adequacy": "missing", "reason": "answer_absent",
                   "accepted": [], "rejected": [], "_depends_on": list(qdef["depends_on"])}
        if qdef["type"] == "category":
            if template.get("ambiguous") is True:
                q.update(finding="unknown", adequacy="unresolved", reason="ambiguous_category")
            else:
                q.update(finding="confirmed", adequacy="adequate", reason="category_match")
        elif qdef["type"] == "priority":
            priorities = [c.get("priority") for c in self.coverages.values()]
            if all(isinstance(p, int) for p in priorities) and len(set(priorities)) == len(
                    priorities):
                q.update(finding="ordered", adequacy="adequate", reason="order_known")
            else:
                q.update(finding="unknown", adequacy="unresolved", reason="order_unknown")
        return q

    def _policy_question(self, applicability: str) -> Json:
        ctx = self.req["context"]
        key = digest({"schema": "d1.key.v1", "kind": "question", "tenant": ctx["tenant"],
                      "clinic": ctx["clinic"], "source_system": ctx["source_system"],
                      "appointment_id": ctx["appointment_id"], "type": "policy", "scope": {}})
        q: Json = {"key": key, "type": "policy", "scope": {}, "requiredness": "required",
                   "applicability": applicability, "accepted": [], "rejected": [],
                   "_depends_on": []}
        if applicability == "unresolved":
            q.update(finding="unknown", adequacy="unresolved", reason="applicability_unknown")
        else:
            q.update(finding="applicable", adequacy="adequate", reason="template_match")
        return q

    def _suppressed(self) -> list[Json]:
        ctx = self.req["context"]
        confirmed = {s.get("category") for s in ctx.get("services", [])
                     if s.get("confirmed") is True}
        return [{"service_category": s.get("service_category"), "source": s.get("source"),
                 "reason": "unconfirmed_order"}
                for s in ctx.get("suggestions", [])
                if s.get("service_category") not in confirmed]

    # ------------------------------------------------------------------ evidence

    def _assess(self, q: Json, questions: list[Json]) -> None:
        ctx = self.req["context"]
        scope = q["scope"]
        typed = [e for e in self.req.get("evidence", []) if e.get("question_type") == q["type"]]
        candidates: list[Json] = []
        excluded: list[Json] = []
        for ev in sorted(typed, key=lambda e: (e["evidence_id"], e.get("version", 0))):
            subject = ev.get("subject", {})
            if "coverage_id" in scope and subject.get("coverage_id") != scope["coverage_id"]:
                excluded.append({"evidence_id": ev["evidence_id"],
                                 "reason": "coverage_mismatch"})
                continue
            ev_service = ev.get("scope", {}).get("service_id")
            if ("service_id" in scope and ev_service is not None
                    and ev_service != scope["service_id"]
                    and any(o["type"] == q["type"]
                            and o["scope"].get("service_id") == ev_service
                            and o["scope"].get("coverage_id") == scope.get("coverage_id")
                            for o in questions)):
                # This record answers another question of the same type: excluded from this
                # question's candidates, traced with the same material mismatch reason it
                # would carry without the sibling question (green review H3).
                excluded.append({"evidence_id": ev["evidence_id"],
                                 "reason": "service_mismatch"})
                continue
            candidates.append(ev)

        if not candidates:
            q["rejected"] = excluded
            service = self._service(scope.get("service_id"))
            if q["requiredness"] == "informational":
                q.update(finding="unknown", adequacy="informational", reason="optional_absent")
            elif typed:
                q.update(finding="unknown", adequacy="missing", reason="no_matching_scope")
            elif service is not None and service.get("added_in_version") == ctx.get(
                    "appointment_version"):
                q.update(finding="unknown", adequacy="missing", reason="new_service")
            else:
                q.update(finding="unknown", adequacy="missing",
                         reason=_ABSENT_REASON.get(q["type"], "answer_absent"))
            return

        accepted: list[tuple[Json, str]] = []
        rejected: list[Json] = []
        for ev in sorted(candidates, key=lambda e: (e["evidence_id"], e.get("version", 0))):
            reason = self._mismatch(ev, q)
            if reason is None and q["type"] == "N" and ev["value"].get("kind") == "tier_amount":
                reason = "tier_not_participation"   # a benefit-tier fact (QUE-06, AT-45)
            if reason is None:
                outcome = self.criterion("acceptance", q["type"], self._evidence_view(ev, q),
                                         q["key"])
                if outcome is not None and outcome.get("outcome") == "reject":
                    reason = str(outcome.get("reason", "rejected"))
            if reason is not None:
                entry: Json = {"evidence_id": ev["evidence_id"], "reason": reason}
                if reason == "environment_mismatch":
                    entry["environment"] = ev.get("environment")
                rejected.append(entry)
                continue
            accepted.append((ev, self._freshness(ev, q)))
        q["rejected"] = sorted(rejected + excluded,
                               key=lambda e: (e["evidence_id"], e["reason"]))

        if not accepted:
            if all(r["reason"] == "tier_not_participation" for r in rejected):
                q.update(finding="unknown", adequacy="missing",
                         reason=_ABSENT_REASON.get(q["type"], "answer_absent"))
                return
            q.update(finding="unknown", adequacy="insufficient", reason=rejected[0]["reason"])
            return

        lineages: dict[str, list[tuple[Json, str]]] = {}
        for ev, fresh in accepted:
            lineages.setdefault(ev.get("upstream_txn") or ev["evidence_id"], []).append(
                (ev, fresh))
        reps: list[tuple[Json, str, list[str]]] = []
        inconsistent = False
        for group in lineages.values():
            if len({canonical_bytes(e["value"]) for e, _ in group}) > 1:
                inconsistent = True  # one upstream response cannot carry two values
            # The representative is one record: its value, observation and freshness travel
            # together (green review R1). Freshest first, then latest observation, then id.
            group.sort(key=lambda pair: str(pair[0]["evidence_id"]))
            group.sort(key=lambda pair: str(pair[0].get("observed_at") or ""), reverse=True)
            group.sort(key=lambda pair: _FRESH_RANK[pair[1]])  # stable: keeps the order above
            reps.append((group[0][0], group[0][1],
                         sorted({str(e.get("origin")) for e, _ in group})))
        reps.sort(key=lambda r: r[0]["evidence_id"])
        q["linked_origins"] = sorted({o for r in reps for o in r[2]})
        if inconsistent:
            q["accepted"] = sorted(e["evidence_id"] for e, _ in accepted)
            q.update(finding="disputed", adequacy="conflicting",
                     reason="inconsistent_lineage")
            return
        q["accepted"] = [r[0]["evidence_id"] for r in reps]
        for rep, _fresh, _origins in reps:
            ev_scope = rep.get("scope", {})
            bound_dims = [dim for dim in ("service_id", "coverage_id") if dim in scope]
            explicit = all(ev_scope.get(dim) == scope[dim] for dim in bound_dims)
            self.bindings.append({"question_key": q["key"], "evidence_id": rep["evidence_id"],
                                  "binding": "explicit" if explicit else "bound"})

        fresh_kinds = {r[0]["value"]["kind"] for r in reps if r[1] == "fresh"}
        if len(fresh_kinds) > 1:
            q.update(finding="disputed", adequacy="conflicting", reason="opposed_sources")
            return
        best = next((r for r in reps if r[1] == "fresh"), None) or next(
            (r for r in reps if r[1] == "unknown"), None) or reps[0]
        ev, fresh, _ = best
        finding, adequacy, reason = self._classify(ev, q)
        if fresh == "stale" and adequacy == "adequate":
            adequacy, reason = "stale", "window_expired"
        elif fresh == "unknown" and adequacy == "adequate":
            adequacy, reason = "insufficient", "observation_time_unknown"
        q.update(finding=finding, adequacy=adequacy, reason=reason)
        if "amount" in ev:
            q["amount"] = ev["amount"]
        value = ev["value"]
        if finding == "mismatch":
            q["accepted"] = []
            q["rejected"] = sorted(q["rejected"] + [{"evidence_id": ev["evidence_id"],
                                                     "reason": reason}],
                                   key=lambda e: (e["evidence_id"], e["reason"]))
        if value.get("kind") == "history":
            q["history"] = {"period": value.get("period"),
                            "limitations": list(value.get("limitations", []))}
        if value.get("kind") == "calculation":
            q["calculation"] = {"formula": value.get("formula"), "inputs": value.get("inputs"),
                                "qualifications": list(value.get("qualifications", []))}

    def _service(self, service_id: Any) -> Json | None:
        for service in self.req["context"].get("services", []):
            if service.get("service_id") == service_id:
                return dict(service)
        return None

    def _mismatch(self, ev: Mapping[str, Any], q: Mapping[str, Any]) -> str | None:
        ctx = self.req["context"]
        scope = q["scope"]
        subject = ev.get("subject", {})
        ev_scope = ev.get("scope", {})
        if subject.get("patient") != ctx.get("patient"):
            return "subject_mismatch"
        if "coverage_version" in scope and subject.get("coverage_version") != scope[
                "coverage_version"]:
            return "coverage_version_mismatch"
        if ev.get("environment") != ctx.get("environment"):
            return "environment_mismatch"
        if ev_scope.get("service_date") not in (None, ctx.get("service_date")):
            return "service_date_mismatch"
        coverage = self.coverages.get(scope.get("coverage_id", ""), {})
        for dim in ("payer", "product"):
            if coverage and ev_scope.get(dim) not in (None, coverage.get(dim)):
                return "product_mismatch"
        if "service_id" in scope:
            if ev_scope.get("service_id") is None:
                return "service_scope_unknown"
            if ev_scope["service_id"] != scope["service_id"]:
                return "service_mismatch"
        if q["type"] == "N":
            if ev_scope.get("provider") is None:
                return "provider_scope_unknown"
            if ev_scope["provider"] != ctx.get("provider"):
                return "provider_mismatch"
            if ev_scope.get("site") not in (None, ctx.get("site")):
                return "site_mismatch"
        return None

    def _evidence_view(self, ev: Mapping[str, Any], q: Mapping[str, Any]) -> Json:
        ctx = self.req["context"]
        view: Json = {
            "evidence.environment": ev.get("environment"),
            "evidence.source_class": ev.get("source_class"),
            "evidence.valid_from": ev.get("valid_from"),
            "evidence.valid_to": ev.get("valid_to"),
            "context.environment": ctx.get("environment"),
            "context.service_date": ctx.get("service_date"),
            "question.type": q["type"],
            "question.requiredness": q["requiredness"],
            "evaluation_instant": self.req["evaluation_instant"],
        }
        if ev.get("observed_at") is not None:
            age = self.instant - _parse_instant(ev["observed_at"])
            view["evidence.age_seconds"] = Fraction(
                age.days * 86400 * 10**6 + age.seconds * 10**6 + age.microseconds, 10**6)
        return {k: v for k, v in view.items() if v is not None}

    def _freshness(self, ev: Mapping[str, Any], q: Mapping[str, Any]) -> str:
        outcome = self.criterion("freshness", q["type"], self._evidence_view(ev, q), q["key"])
        if outcome is None:
            return "stale"
        if outcome.get("outcome") == "fresh":
            return "fresh"
        return "unknown"

    def _classify(self, ev: Mapping[str, Any], q: Mapping[str, Any]) -> tuple[str, str, str]:
        value = ev["value"]
        kind = value["kind"]
        ctx = self.req["context"]
        qtype = q["type"]
        if qtype in _FACT_TYPES or kind in ("history", "calculation", "tier_amount"):
            return self._classify_fact(ev, q)
        if kind == "covered" and qtype == "B" and ev.get("granularity") == "category" and \
                self._procedure_code(q["scope"].get("service_id")) is not None:
            return "covered", "insufficient", "scope_too_broad"
        if kind == "active":
            return "active", "adequate", "current_member"
        if kind == "inactive":
            return "inactive", "adequate", "current_negative"
        if kind == "covered":
            return "covered", "adequate", "current_benefit"
        if kind == "excluded":
            return "excluded", "adequate", "explicit_exclusion"
        if kind == "participating":
            return "participating", "adequate", "current_participation"
        if kind == "required":
            return "required", "adequate", "authorization_required"
        if kind == "not_required":
            return "not_required", "adequate", "authorization_not_required"
        if kind == "conditional":
            conditions = value.get("conditions", {})
            for dim in sorted(conditions):
                if not _known(ctx.get(dim)):
                    return "conditional", "insufficient", f"{dim}_unknown"
            if all(ctx.get(dim) == want for dim, want in conditions.items()):
                return "required", "adequate", "authorization_required"
            return "not_required", "adequate", "condition_not_met"
        if kind == "pending":
            return "pending", "insufficient", "pending"
        if kind == "unsupported":
            return "unsupported", "insufficient", "operation_unsupported"
        if kind == "unavailable":
            return "unavailable", "insufficient", f"attempt_{value.get('cause', 'failure')}"
        if kind == "generic_membership":
            return "unknown", "missing", "generic_return"
        return "unknown", "missing", "answer_absent"

    def _procedure_code(self, service_id: Any) -> str | None:
        service = self._service(service_id) or {}
        codes = [c.get("code") for c in service.get("codes", [])
                 if isinstance(c, Mapping) and c.get("confirmed") is True]
        return str(codes[0]) if len(codes) == 1 else None

    def _classify_fact(self, ev: Mapping[str, Any], q: Mapping[str, Any]
                       ) -> tuple[str, str, str]:
        """QUE-04-06 fact semantics (D2 test packet v1r1 §4)."""
        value = ev["value"]
        kind = value["kind"]
        qtype = q["type"]
        ctx = self.req["context"]
        if kind == "calculation":
            return "calculated", "insufficient", "derived_value"
        if qtype == "AS":
            return {"on_file": ("on_file", "adequate", "authorization_on_file"),
                    "submitted": ("submitted", "insufficient", "submitted_awaiting_decision"),
                    "pending_decision": ("pending_decision", "insufficient",
                                         "decision_pending"),
                    }.get(kind, ("unknown", "missing", "answer_absent"))
        if qtype == "AP":
            if kind != "approved":
                return "unknown", "missing", "answer_absent"
            binding = value.get("binding") or {}
            service = self._service(q["scope"].get("service_id")) or {}
            checks = (("service", binding.get("service") == q["scope"].get("service_id")),
                      ("provider", binding.get("provider") == ctx.get("provider")),
                      ("site", binding.get("site") == ctx.get("site")),
                      ("dates", str(binding.get("from", "")) <= str(ctx.get("service_date"))
                       <= str(binding.get("to", ""))))
            for dim, ok in checks:
                if not ok:
                    return "mismatch", "insufficient", f"approval_{dim}_mismatch"
            required = service.get("units_required")
            if not isinstance(required, int) or isinstance(required, bool):
                return "unknown", "insufficient", "units_required_unknown"
            remaining = int(binding.get("units_total", 0)) - int(binding.get("units_used", 0))
            if remaining < required:
                return "mismatch", "insufficient", "approval_units_insufficient"
            return "approved", "adequate", "approval_applies"
        if qtype == "RQ":
            return {"required": ("required", "adequate", "referral_required"),
                    "not_required": ("not_required", "adequate", "referral_not_required"),
                    }.get(kind, ("unknown", "missing", "answer_absent"))
        if qtype == "RS":
            if kind != "on_file":
                return "unknown", "missing", "answer_absent"
            binding = value.get("binding") or {}
            if binding.get("provider") not in (None, ctx.get("provider")):
                return "mismatch", "insufficient", "referral_provider_mismatch"
            return "on_file", "adequate", "referral_on_file"
        if qtype == "H" and kind == "history":
            coverage = self.coverages.get(q["scope"].get("coverage_id", ""), {})
            if value.get("source") == "ffs_claims" and str(coverage.get("product", "")
                                                           ).startswith("MA"):
                return "unknown", "insufficient", "history_source_out_of_scope"
            if q["scope"].get("service_id") not in value.get("services", []):
                return "unknown", "insufficient", "history_absent_not_proof"
            return "listed", "adequate", "history_lists_service"
        return "unknown", "missing", "answer_absent"

    def _dependencies(self, questions: list[Json]) -> None:
        for q in questions:
            for dep_type in q["_depends_on"]:
                for dep in questions:
                    if dep["type"] != dep_type:
                        continue
                    same_coverage = dep["scope"].get("coverage_id") in (
                        None, q["scope"].get("coverage_id"))
                    if same_coverage and dep["finding"] == "inactive" and \
                            dep["adequacy"] == "adequate":
                        q.update(finding="inapplicable", adequacy="justified",
                                 reason="dependency_inactive", applicability="inapplicable",
                                 accepted=[], rejected=[])

    # ------------------------------------------------------------------ obligations

    def _work_match(self, otype: str, qtype: str, scope: Mapping[str, Any]) -> Json | None:
        for ob in self.req.get("work", {}).get("obligations", []):
            if ob.get("type") == otype and ob.get("question_type") == qtype and all(
                    scope.get(k) == v for k, v in ob.get("scope", {}).items()):
                return dict(ob)
        return None

    def _closed_by_disposition(self, scope: Mapping[str, Any]) -> bool:
        for disp in self.req.get("work", {}).get("dispositions", []):
            for closes in disp.get("closes", []):
                if all(scope.get(k) == v for k, v in closes.items()):
                    return True
        return False

    def _obligation(self, otype: str, q: Mapping[str, Any] | None, *, mode: str,
                    state: str, queue: str, action: str, work: Mapping[str, Any] | None,
                    scope: Mapping[str, Any] | None = None, qtype: str | None = None,
                    rule_ref: list[Any] | None = None) -> Json:
        ctx = self.req["context"]
        oscope = dict(q["scope"]) if q is not None else dict(scope or {})
        otype_q = q["type"] if q is not None else qtype
        key = digest({"schema": "d1.key.v1", "kind": "obligation", "tenant": ctx["tenant"],
                      "clinic": ctx["clinic"], "source_system": ctx["source_system"],
                      "appointment_id": ctx["appointment_id"], "type": otype,
                      "question_type": otype_q, "scope": oscope})
        ob: Json = {"key": key, "type": otype, "question_type": otype_q, "scope": oscope,
                    **({"rule_ref": rule_ref} if rule_ref is not None else {}),
                    "state": state, "mode": mode, "queue": queue,
                    "due": (work or {}).get("due"), "review": (work or {}).get("review"),
                    "_action": action, "_question": q["key"] if q is not None else None}
        if state == "closed":
            ob["basis"] = "disposition" if self._closed_by_disposition(oscope) else "completed"
        return ob

    # ------------------------------------------------------------------ D2 routes / policy

    def _route(self, q: Mapping[str, Any]) -> Any:
        """Route availability for one question: per type (schema v1) or per question
        instance from `route_decisions` (schema v2; a missing map or key fails closed)."""
        if not self.v2:
            return self.routes.get(q["type"])
        if self.route_map is None:
            return "none"
        decision = self.route_map.get(q["key"])
        return "none" if not isinstance(decision, Mapping) else decision.get(
            "availability", "none")

    def _route_view(self, q: Mapping[str, Any]) -> Json:
        if self.route_map is None:
            return {"availability": "none", "operation_ref": None,
                    "reason": "route_map_missing"}
        decision = self.route_map.get(q["key"])
        if not isinstance(decision, Mapping):
            return {"availability": "none", "operation_ref": None, "reason": "route_missing"}
        trace = decision.get("trace") or []
        reason = trace[-1].get("reason") if trace and isinstance(trace[-1], Mapping) else None
        return {"availability": decision.get("availability", "none"),
                "operation_ref": decision.get("operation_ref"),
                "reason": reason or "resolved"}

    def _route_scope(self, q: Mapping[str, Any]) -> Json | None:
        if q["type"] in _META_TYPES:
            return None
        ctx = self.req["context"]
        scope = q["scope"]
        coverage = self.coverages.get(scope.get("coverage_id", ""), {})
        service = self._service(scope.get("service_id"))
        if service is None:
            confirmed = [s for s in ctx.get("services", []) if s.get("confirmed") is True]
            category = confirmed[0].get("category") if confirmed else ctx.get(
                "booked_category")
            code = None
        else:
            category = service.get("category")
            code = self._procedure_code(scope.get("service_id"))
        if q["type"] == "M":
            granularity = "coverage"
        else:
            granularity = "procedure" if code is not None else "category"
        delegates = coverage.get("delegates") or {}
        return {"tenant": ctx.get("tenant"), "environment": ctx.get("environment"),
                "payer": coverage.get("payer"), "product": coverage.get("product"),
                "category": category, "procedure_code": code, "granularity": granularity,
                "delegate": delegates.get(code) if code is not None else None,
                "provider": ctx.get("provider"), "site": ctx.get("site"),
                "auth_ref": coverage.get("auth_ref")}

    def _referral_applicability(self, questions: list[Json]) -> None:
        """RS is not applicable when the referral requirement is known not required."""
        for rq in questions:
            if rq["type"] != "RQ" or rq["finding"] != "not_required":
                continue
            for rs in questions:
                if rs["type"] == "RS" and rs["scope"].get("coverage_id") == rq["scope"].get(
                        "coverage_id") and rs["scope"].get("service_id") == rq["scope"].get(
                        "service_id"):
                    rs.update(applicability="not_applicable", finding="not_applicable",
                              adequacy="justified", reason="referral_not_required")

    def _obligation_view(self, q: Mapping[str, Any], work: Mapping[str, Any] | None) -> Json:
        view: Json = {"question.finding": q["finding"], "question.adequacy": q["adequacy"],
                      "question.applicability": q["applicability"],
                      "question.type": q["type"],
                      "evaluation_instant": self.req["evaluation_instant"]}
        route = self._route(q)
        if route is not None:
            view["route"] = route
        if work is not None:
            for name in ("type", "state", "review", "due"):
                if work.get(name) is not None:
                    view[f"obligation.{name}"] = work[name]
        return view

    def _obligations(self, questions: list[Json]) -> list[Json]:
        """Obligations from the CFG-17 policy (policy.py): per required question, the
        clinic's obligation rules give the trigger, then the governing `branch` rule decides
        the obligation; carried-over work no question claimed is decided by `carry` rules."""
        out: list[Json] = []
        used: set[bytes] = set()

        def take(work: Mapping[str, Any] | None) -> None:
            if work is not None:
                used.add(canonical_bytes(work))

        by_type = {q["type"]: q for q in questions}
        for q in questions:
            if q["requiredness"] != "required":
                continue
            work = self._work_match("verification", q["type"], q["scope"]) or \
                self._work_match("clarification", q["type"], q["scope"])
            take(work)
            trigger = self.criterion("obligation", q["type"], self._obligation_view(q, work),
                                     q["key"]) or {}
            view = self._branch_view(q, work, trigger)
            outcome, ref = self._phase("branch", q["type"], view, q["key"])
            spec, close = outcome.get("obligation"), outcome.get("close_work")
            if spec is not None:
                existing = work
                otype = str(pol.render(spec["type"], view))
                if spec.get("adopt_existing"):
                    existing = self._work_match(otype, q["type"], q["scope"])
                    take(existing)
                rv = dict(view, **{"existing.state": str((existing or {}).get(
                    "state") or pol.NONE)})
                if spec.get("missing_reason") and q["adequacy"] == "missing":
                    q["reason"] = spec["missing_reason"]
                ob = self._obligation(otype, q, mode=str(spec["mode"]),
                                      state=str(pol.render(spec["state"], rv)),
                                      queue=str(pol.render(spec["queue"], rv)),
                                      action=str(pol.render(spec["action"], rv)),
                                      work=existing, rule_ref=ref)
                if spec.get("dependency_block"):
                    self._block_on_dependencies(q, ob, by_type)
                out.append(ob)
            if close is not None and work is not None:
                out.append(self._obligation(str(pol.render(close["type"], view)), q,
                                            mode=str(close["mode"]),
                                            state=str(pol.render(close["state"], view)),
                                            queue=str(pol.render(close["queue"], view)),
                                            action=str(pol.render(close["action"], view)),
                                            work=work, rule_ref=ref))

        for work in self.req.get("work", {}).get("obligations", []):
            if canonical_bytes(work) in used:
                continue
            qkey = next((x["key"] for x in questions
                         if x["type"] == work.get("question_type")
                         and x["scope"] == work.get("scope", {})), None)
            view = {"work.type": self._text(work.get("type")),
                    "work.state": self._text(work.get("state")),
                    "evaluation_instant": self.req["evaluation_instant"]}
            qtype = self._text(work.get("question_type"))
            outcome, ref = self._phase("carry", qtype, view, qkey, record=False)
            spec = cast(Mapping[str, Any], outcome.get("obligation")
                        or pol.FAIL_CLOSED["obligation"])
            ob = self._obligation(str(pol.render(spec["type"], view)), None,
                                  mode=str(spec["mode"]),
                                  state=str(pol.render(spec["state"], view)),
                                  queue=str(pol.render(spec["queue"], view)),
                                  action=str(pol.render(spec["action"], view)),
                                  work=work, scope=work.get("scope", {}),
                                  qtype=work.get("question_type"), rule_ref=ref)
            # Trace the carry decision under the obligation it decided (no question may
            # exist for carried work, so the question key alone cannot identify it).
            self._phase("carry", qtype, view, qkey, subject=ob["key"])
            out.append(ob)
        unique: dict[str, Json] = {}
        for ob in out:
            unique.setdefault(ob["key"], ob)
        return [unique[k] for k in sorted(unique)]

    @staticmethod
    def _text(value: Any) -> str:
        return value if isinstance(value, str) and value else pol.NONE

    def _branch_view(self, q: Mapping[str, Any], work: Mapping[str, Any] | None,
                     trigger: Mapping[str, Any]) -> Json:
        """The complete policy view for one question (every path present: an absent value
        is the explicit "none", never Unknown)."""
        reason = q.get("reason") or ""
        dimension = reason[: -len("_unknown")].upper() if (
            q["finding"] == "conditional" and isinstance(reason, str)
            and reason.endswith("_unknown")) else pol.NONE
        route = self._route(q)
        queue = trigger.get("queue")
        w = work or {}
        return {"question.type": q["type"], "question.finding": q["finding"],
                "question.adequacy": q["adequacy"],
                "question.applicability": q["applicability"],
                "question.resolved": q["adequacy"] in _RESOLVED,
                "question.unknown_dimension": dimension,
                "obligation.kind": self._text(trigger.get("outcome")),
                "trigger.queue": str(queue) if queue is not None else pol.NONE,
                "route": self._text(route),
                "work.present": work is not None,
                "work.type": self._text(w.get("type")),
                "work.state": self._text(w.get("state")),
                "work.contact": self._text(w.get("contact")),
                "work.recovery": self._text(w.get("recovery")),
                "evaluation_instant": self.req["evaluation_instant"]}

    def _block_on_dependencies(self, q: Mapping[str, Any], ob: Json,
                               by_type: Mapping[str, Json]) -> None:
        for dep_type in q["_depends_on"]:
            dep = by_type.get(dep_type)
            if dep is not None and dep["requiredness"] == "required" and \
                    dep["adequacy"] not in _RESOLVED and ob["state"] != "waiting":
                ob["state"] = "blocked"
                ob["_dependency_blocked"] = True

    # ------------------------------------------------------------------ actions

    def _actions(self, obligations: list[Json]) -> list[Json]:
        outcome = self.criterion("action_priority", "*", {"obligation.type": "any"}, None)
        order = list((outcome or {}).get("order", []))
        ranking, _ = self._phase("rank", None, {"obligation.type": "any"}, None)
        prominent = [(p["mode"], p["state"]) for p in ranking.get("prominent", [])]
        tie_break = list(ranking.get("tie_break", []))
        actions: list[Json] = []
        for ob in obligations:
            if ob["state"] == "closed":
                continue
            code = ob["_action"]
            if code not in _STATUS_ACTIONS and code not in self.permissions:
                if ob["state"] == "ready":
                    ob["state"] = "blocked"
                continue
            if ob["state"] == "blocked" and not ob.get("_dependency_blocked"):
                state = "blocked"
            else:
                state = ob["state"]
            actions.append({"code": code, "mode": ob["mode"], "state": state,
                            "queue": ob["queue"], "due": ob["due"], "review": ob["review"],
                            "obligation_key": ob["key"]})

        def rank(a: Json) -> tuple[Any, ...]:
            index = order.index(a["code"]) if a["code"] in order else len(order)
            keys: dict[str, Any] = {"due_present": 0 if a["due"] else 1,
                                    "due": a["due"] or "",
                                    "obligation_key": a["obligation_key"], "code": a["code"]}
            return (0 if (a["mode"], a["state"]) in prominent else 1, index,
                    *(keys[k] for k in tie_break))

        actions.sort(key=rank)
        return actions
