"""D2 fact semantics F01..F11, obligation policy O01..O04, D1 v2 surface and purity.

Every F/O row builds a schema d1.request.v2 request, resolves its route map through the
libraries under test (question_instances + routing.resolve) and evaluates it; the shared
invariants (input unchanged, zero effects) are asserted by d1_support.run.
"""

from __future__ import annotations

import ast
import copy
import json
from pathlib import Path
from typing import Any, cast

import d1_support as s1
import d2_parity as par
import d2_support as s
import pytest

SCOPE_S1 = {"service_date": "2026-11-30", "payer": "PAYER_A", "product": "PROD_A",
            "service_id": "S1"}
BINDING = {"service": "S1", "provider": "R1", "site": "H1", "from": "2026-11-01",
           "to": "2026-12-31", "units_total": 4, "units_used": 1}


def ev(evidence_id: str, qtype: str, value: dict[str, Any], **over: Any) -> dict[str, Any]:
    return cast(dict[str, Any], s1.evidence(evidence_id, qtype, value, scope=dict(SCOPE_S1),
                                            **over))


def need(*types: str, depends: dict[str, tuple[str, ...]] | None = None) -> s1.Mutation:
    def m(req: dict[str, Any]) -> None:
        for qtype in types:
            s1.require(req, qtype, depends_on=(depends or {}).get(qtype, ("M",)))
    return m


def add(*items: dict[str, Any]) -> s1.Mutation:
    def m(req: dict[str, Any]) -> None:
        req["evidence"].extend(copy.deepcopy(list(items)))
    return m


def ctx(**over: Any) -> s1.Mutation:
    def m(req: dict[str, Any]) -> None:
        req["context"].update(over)
    return m


def service(**over: Any) -> s1.Mutation:
    def m(req: dict[str, Any]) -> None:
        req["context"]["services"][0].update(over)
    return m


def evaluate(*mutations: s1.Mutation, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    pkg = s.assessment()
    return s.evaluate(s.with_routes(s.v2_request(pkg, *mutations), cfg))


def approved(**binding: Any) -> dict[str, Any]:
    return ev("E-AP1", "AP", {"kind": "approved", "binding": dict(BINDING, **binding)})


# ------------------------------------------------------------------ D1 v2 surface


def test_question_instances_equal_evaluator_expansion() -> None:
    pkg = s.assessment()
    for mutations in ((), (need("B", "N", "A"),), (need("B"), service(
            codes=[{"system": "CPT", "code": "99999", "confirmed": True}]))):
        req = s.v2_request(pkg, *mutations)
        instances = pkg.question_instances(req)
        result = s.evaluate(s.with_routes(req))
        assert [(i["key"], i["type"], i["scope"]) for i in instances] == [
            (q["key"], q["type"], q["scope"]) for q in result["questions"]]
        for inst in instances:
            if inst["type"] in s.TYPE_CAPABILITY:
                assert set(inst["route_scope"]) == set(s.route_scope())


def test_d2_routing_package_is_isolated() -> None:
    import test_d1_controls as c
    package = Path(__file__).resolve().parents[3] / "src" / "haloflow" / "m05" / "routing"
    assert package.is_dir(), f"{package} does not exist"
    problems: dict[str, list[str]] = {}
    for path in sorted(package.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        found = c.violations(source)
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.ImportFrom) and node.level == 0:
                mod = node.module or ""
                if mod.startswith("haloflow.") and not mod.startswith(
                        ("haloflow.m05.routing", "haloflow.m05.assessment")):
                    found.append(f"project helper outside package: {mod}")
        if found:
            problems[path.name] = found
    assert problems == {}


# ------------------------------------------------------------------ F: fact semantics


def test_f01_conditional_auth_with_unknown_site() -> None:
    r = evaluate(need("A", "AP"), ctx(site=None),
                 add(ev("E-A1", "A", {"kind": "conditional", "conditions": {"site": "H2"}})))
    s1.assert_q(r, "A", "conditional", "insufficient", "site_unknown")
    assert "CLARIFY_SITE" in s1.codes(r)
    assert s1.question(r, "AP")["finding"] == "unknown"


def test_f02a_matching_approval_is_positive_control() -> None:
    r = evaluate(need("AP"), add(approved()))
    s1.assert_q(r, "AP", "approved", "adequate", "approval_applies")


@pytest.mark.parametrize("row,over,reason", [
    ("F02b", {"service": "S2"}, "approval_service_mismatch"),
    ("F02c", {"provider": "R2"}, "approval_provider_mismatch"),
    ("F02d", {"site": "H2"}, "approval_site_mismatch"),
    ("F02e", {"to": "2026-11-29"}, "approval_dates_mismatch"),
])
def test_f02_binding_mismatch(row: str, over: dict[str, Any], reason: str) -> None:
    r = evaluate(need("AP"), add(approved(**over)))
    q = s1.assert_q(r, "AP", "mismatch", "insufficient", reason)
    assert q["rejected"] == [{"evidence_id": "E-AP1", "reason": reason}]


def test_f02f_units_insufficient() -> None:
    r = evaluate(need("AP"), service(units_required=2), add(approved(units_used=3)))
    s1.assert_q(r, "AP", "mismatch", "insufficient", "approval_units_insufficient")


def test_f02g_units_required_unknown() -> None:
    r = evaluate(need("AP"), service(units_required=None), add(approved()))
    s1.assert_q(r, "AP", "unknown", "insufficient", "units_required_unknown")


F03_CASES: list[tuple[str, dict[str, Any], tuple[str, str, str]]] = [
    ("A", {"kind": "not_required"}, ("not_required", "adequate",
                                     "authorization_not_required")),
    ("A", {"kind": "required"}, ("required", "adequate", "authorization_required")),
    ("AS", {"kind": "on_file"}, ("on_file", "adequate", "authorization_on_file")),
    ("AS", {"kind": "submitted"}, ("submitted", "insufficient",
                                   "submitted_awaiting_decision")),
    ("AS", {"kind": "pending_decision"}, ("pending_decision", "insufficient",
                                          "decision_pending")),
    ("AP", {"kind": "approved", "binding": dict(BINDING, to="2026-11-29")},
     ("mismatch", "insufficient", "approval_dates_mismatch")),
]


def test_f03_six_authorization_states_are_distinct() -> None:
    triples = []
    for qtype, value, expected in F03_CASES:
        r = evaluate(need("A", "AS", "AP"), add(ev("E-X", qtype, value)))
        q = s1.question(r, qtype)
        triples.append((qtype, q["finding"], q["reason"]))
        assert (q["finding"], q["adequacy"], q["reason"]) == expected
        others = [s1.question(r, t) for t in ("AS", "AP") if t != qtype]
        assert all(o["finding"] not in ("approved", "submitted") for o in others)
        if value["kind"] == "not_required":
            assert all(o["finding"] == "unknown" for o in others)
    assert len(set(triples)) == 6


def _history(**over: Any) -> dict[str, Any]:
    value = {"kind": "history", "period": {"from": "2025-01-01", "to": "2026-10-31"},
             "limitations": ["claims_lag_90d"], "services": ["S9"], "source": "plan"}
    value.update(over)
    return ev("E-H1", "H", value)


def test_f04_history_absence_is_not_proof() -> None:
    r = evaluate(need("H"), add(_history()))
    q = s1.assert_q(r, "H", "unknown", "insufficient", "history_absent_not_proof")
    assert q["history"] == {"period": {"from": "2025-01-01", "to": "2026-10-31"},
                            "limitations": ["claims_lag_90d"]}


def test_f05_history_source_out_of_scope() -> None:
    def ma(req: dict[str, Any]) -> None:
        req["context"]["coverages"][0]["product"] = "MA_PLAN"
    hist = _history(source="ffs_claims", services=["S1"])
    hist["scope"] = dict(SCOPE_S1, product="MA_PLAN")   # red r2 fix: scope matches coverage
    r = evaluate(need("H"), ma, add(hist))
    q = s1.question(r, "H")
    assert q["adequacy"] != "adequate" and q["reason"] == "history_source_out_of_scope"


TIER = {"kind": "tier_amount", "tier": "in_network", "amount_minor": 2500, "currency": "USD"}


def test_f06_tier_amount_does_not_answer_participation() -> None:
    def n_scope(req: dict[str, Any]) -> None:
        req["evidence"].append(s1.evidence("E-N1", "N", dict(TIER), scope={
            "service_date": "2026-11-30", "payer": "PAYER_A", "product": "PROD_A",
            "provider": "R1", "site": "H1"}))
    r = evaluate(need("N", "B"), n_scope)
    q = s1.assert_q(r, "N", "unknown", "missing", "participation_absent")
    assert {"evidence_id": "E-N1", "reason": "tier_not_participation"} in q["rejected"]


def test_f07_network_and_benefit_granularity() -> None:
    n_scope = {"service_date": "2026-11-30", "payer": "PAYER_A", "product": "PROD_A",
               "provider": "R1", "site": "H1"}
    a = evaluate(need("N"), add(s1.evidence("E-N1", "N", {"kind": "participating"},
                                            scope=n_scope, origin="SIM.network.v1")))
    s1.assert_q(a, "N", "participating", "adequate", "current_participation")
    b = evaluate(need("N"), add(s1.evidence("E-N2", "N", dict(TIER), scope=n_scope)))
    assert s1.question(b, "N")["adequacy"] != "adequate"
    c = evaluate(need("B"), service(codes=[{"system": "CPT", "code": "99999",
                                            "confirmed": True}]),
                 add(ev("E-B1", "B", {"kind": "covered"}, granularity="category")))
    qc = s1.question(c, "B")
    assert (qc["adequacy"], qc["reason"]) == ("insufficient", "scope_too_broad")


def test_f08_calculation_is_never_payer_stated() -> None:
    calc = {"kind": "calculation", "formula": "visits_total - visits_used",
            "inputs": {"visits_total": 20, "visits_used": 12}, "qualifications": ["derived"]}
    r = evaluate(need("H"), add(ev("E-C1", "H", calc)))
    q = s1.question(r, "H")
    assert q["reason"] == "derived_value" and q["adequacy"] != "adequate"
    assert q["calculation"] == {"formula": calc["formula"], "inputs": calc["inputs"],
                                "qualifications": ["derived"]}


def test_f09_referral_required_without_status() -> None:
    r = evaluate(need("RQ", "RS", depends={"RS": ("RQ",)}),
                 add(ev("E-RQ", "RQ", {"kind": "required"})))
    s1.assert_q(r, "RQ", "required", "adequate", "referral_required")
    s1.assert_q(r, "RS", "unknown", "missing", "answer_absent")
    opened = s1.open_obligations(r)
    assert [o["question_type"] for o in opened if o["question_type"] == "RS"] == ["RS"]
    assert not [o for o in r["obligations"] if o["type"] == "handoff_auth"]


def test_f10_referral_for_other_provider() -> None:
    r = evaluate(need("RQ", "RS", depends={"RS": ("RQ",)}),
                 add(ev("E-RQ", "RQ", {"kind": "required"}),
                     ev("E-RS", "RS", {"kind": "on_file", "binding": dict(BINDING,
                                                                          provider="R2")})))
    s1.assert_q(r, "RS", "mismatch", "insufficient", "referral_provider_mismatch")


def test_f11_referral_not_required() -> None:
    r = evaluate(need("RQ", "RS", "A", depends={"RS": ("RQ",)}),
                 add(ev("E-RQ", "RQ", {"kind": "not_required"}),
                     ev("E-A1", "A", {"kind": "required"})))
    s1.assert_q(r, "RQ", "not_required", "adequate", "referral_not_required")
    rs = s1.question(r, "RS")
    assert (rs["applicability"], rs["reason"]) == ("not_applicable", "referral_not_required")
    s1.assert_q(r, "A", "required", "adequate", "authorization_required")


# ------------------------------------------------------------------ O: obligation policy

CORPUS = json.loads((Path(__file__).resolve().parent / "fixtures" /
                     "d1_parity_corpus.json").read_text("utf-8"))


def test_o01_corpus_covers_every_d1_test() -> None:
    """Control: every D1 test is either decision-bearing (in the corpus) or listed as
    structural-only, so the corpus cannot silently shrink."""
    import subprocess
    import sys
    listed = {t for e in CORPUS["entries"] for t in e["tests"]} | {
        e["test"] for e in CORPUS["structural"]}
    out = subprocess.run([sys.executable, "-P", "-m", "pytest", "--collect-only", "-q",
                          "-p", "no:cacheprovider", str(Path(__file__).resolve().parents[1]
                                                        / "assessment")],
                         capture_output=True, text=True, check=True).stdout
    collected = {line.split("tests/m05/", 1)[-1] for line in out.splitlines() if "::" in line}
    assert {t.split("tests/m05/", 1)[-1] for t in listed} == collected


@pytest.mark.parametrize("entry", CORPUS["entries"], ids=[e["id"] for e in CORPUS["entries"]])
def test_o01_policy_move_keeps_d1_decisions(entry: dict[str, Any]) -> None:
    pkg = s.assessment()
    req = copy.deepcopy(entry["request"])
    original = {r["rule_id"] for r in req["snapshots"]["policy"]["rules"]}
    bundle = pkg.with_obligation_policy(req["snapshots"]["policy"])
    req["snapshots"]["policy"] = bundle
    result = s1.run(pkg, req)
    assert pkg.digest(par.decision_outputs(result)) == entry["golden"]["decision_digest"]
    assert par.branch_choices(result, original) == entry["golden"]["branches"]
    assert result["trace"]["policy_bundle"]["digest"] == pkg.digest(bundle)
    assert par.rule_ref_problems(result, bundle) == []


def test_o01_rule_ref_validator_rejects_wrong_references() -> None:
    """Control on the oracle itself (passes now): a reference to a missing rule, a
    non-obligation rule, a rule for another question type, or a rule that did not fire
    for that question is reported."""
    bundle = {"rules": [
        {"rule_id": "OBL-1", "version": 1, "criterion": "obligation",
         "question_types": ["B"], "priority": 10},
        {"rule_id": "ACC-1", "version": 1, "criterion": "acceptance",
         "question_types": ["*"], "priority": 0},
        {"rule_id": "OBL-2", "version": 1, "criterion": "obligation",
         "question_types": ["B"], "priority": 20}]}
    q = {"key": "qB", "type": "B", "scope": {"coverage_id": "V1"}}
    fired = {"criterion": "obligation", "question_key": "qB", "rule_id": "OBL-1",
             "rule_version": 1, "branch": "true"}
    silent = dict(fired, rule_id="OBL-2", branch="false")

    def result(ref: Any, qtype: str = "B") -> dict[str, Any]:
        return {"questions": [q], "trace": {"criteria": [fired, silent]},
                "obligations": [{"key": "o1", "question_type": qtype,
                                 "scope": {"coverage_id": "V1"}, "rule_ref": ref}]}

    assert par.rule_ref_problems(result(["OBL-1", 1]), bundle) == []
    for bad in (None, ["OBL-9", 1], ["OBL-1", 2], ["ACC-1", 1], ["OBL-2", 1]):
        assert par.rule_ref_problems(result(bad), bundle), bad
    assert par.rule_ref_problems(result(["OBL-1", 1], qtype="N"), bundle)
    # A fired but outranked rule is not the governing reference (green M9).
    outranked = {"rules": [dict(bundle["rules"][0], priority=10),
                           dict(bundle["rules"][2], priority=50)]}
    both = dict(silent, branch="true")
    res = result(["OBL-2", 1])
    res["trace"]["criteria"] = [fired, both]
    assert par.rule_ref_problems(res, outranked)
    res["obligations"][0]["rule_ref"] = ["OBL-1", 1]
    assert par.rule_ref_problems(res, outranked) == []


def test_o02_policy_preview_shows_follow_up_and_rule_trace() -> None:
    rpkg, apkg = s.routing(), s.assessment()
    import test_d2_publication as p
    policy = s1.base_bundle()
    policy["templates"][0]["questions"].append({"type": "B", "requiredness": "required",
                                                "depends_on": ["M"]})
    d = dict(p.draft(), policy=policy)
    d["config"] = s.config_base()
    _, rec = p.call(rpkg, "preview", p.state0(rpkg), d, p.DEPS, p.env(),
                    [s.v2_request(apkg)], actor=p.ACTOR, reason="policy", at=p.T0)
    changes = rec["appointments"][0]["changes"]
    assert any(c["type"] == "B" for c in changes["questions"])
    # red r2 fix: B routes automatic under CONFIG_BASE, so the new obligation is system-mode
    # and D1 reports follow-up "undetermined" (D1 aggregate rules), not "yes".
    assert changes["follow_up"] == {"before": "no", "after": "undetermined"}
    assert changes["actions"]
    assert any("rule_ref" in step for step in rec["appointments"][0]["trace"])


def test_o03_known_requirement_hands_off_without_inquiry() -> None:
    cfg = s.config_base()
    cfg["mappings"] = [m for m in cfg["mappings"] if m["mapping_id"] != "MAP-A"]

    def rule(req: dict[str, Any]) -> None:
        req["snapshots"]["policy"]["rules"].append(copy.deepcopy(s.HANDOFF_RULE))

    r = evaluate(need("A"), rule, add(ev("E-A1", "A", {"kind": "required"})), cfg=cfg)
    assert s1.question(r, "A")["route"]["availability"] == "none"
    assert "HANDOFF_AUTH" in s1.codes(r)
    assert not [c for c in s1.codes(r) if c.startswith("CHECK_")]


def test_o04_missing_key_fails_closed() -> None:
    pkg = s.assessment()
    req = s.with_routes(s.v2_request(pkg, need("B")))
    b_key = s1.question(s.evaluate(req), "B")["key"]
    assert req["snapshots"]["route_decisions"][b_key]["availability"] == "automatic_available"
    del req["snapshots"]["route_decisions"][b_key]
    r = s.evaluate(req)
    assert s1.question(r, "B")["route"]["availability"] == "none"
    assert "CHECK_B" not in s1.codes(r)


# ---------------------------------------------------------------- CFG-17 bundle ownership
# Codex 2026-11-29 (D2 REVISE): obligation conditions, outputs and action ranking are rules
# in the bundle; a bundle-only change must show in preview as obligation, ranking and trace.

def _br(rule_id: str, priority: int, when: dict[str, Any], obligation: dict[str, Any] | None,
        *, types: tuple[str, ...] = ("*",), version: int = 1) -> dict[str, Any]:
    out = {"branch": rule_id.lower(), "obligation": obligation, "close_work": None}
    return {"rule_id": rule_id, "version": version, "criterion": "obligation",
            "phase": "branch", "question_types": list(types), "priority": priority,
            "depends_on": [], "when": when, "then": out, "unknown": copy.deepcopy(out)}


def _ob(action: str, *, mode: str = "staff", queue: str = "verification") -> dict[str, Any]:
    return {"type": "verification", "mode": mode, "state": "ready", "queue": queue,
            "action": action, "adopt_existing": False, "dependency_block": True}


KIND_NONE = s1.expr("eq", left=s1.field("obligation.kind"), right=s1.lit("none"))
N_STAFF = _br("OBL-BR-N-STAFF", 1_000_555, KIND_NONE, _ob("VERIFY"), types=("N",))


def _rule(bundle: dict[str, Any], rule_id: str) -> dict[str, Any]:
    return next(r for r in bundle["rules"] if r["rule_id"] == rule_id)


def _policy_preview(policy: dict[str, Any]) -> dict[str, Any]:
    rpkg, apkg = s.routing(), s.assessment()
    import test_d2_publication as p
    fx = s.v2_request(apkg, need("B"), need("N"))
    d = {"revision": "r2", "base": "r1", "config": s.config_base(), "policy": policy}
    _, rec = p.call(rpkg, "preview", p.state0(rpkg), d, p.DEPS, p.env(), [fx],
                    actor=p.ACTOR, reason="policy", at=p.T0)
    return cast(dict[str, Any], rec["appointments"][0])


def _moved(*mutations: s1.Mutation) -> dict[str, Any]:
    apkg = s.assessment()
    req = s.v2_request(apkg, need("B"), need("N"), *mutations)
    return cast(dict[str, Any], apkg.with_obligation_policy(req["snapshots"]["policy"]))


def test_o05_policy_reference_rules_are_in_the_bundle() -> None:
    """Every obligation condition and output and the ranking live in bundle rules: the
    moved bundle carries the branch, carry and rank phases, each a validated rule."""
    apkg = s.assessment()
    bundle = _moved()
    phases = {r.get("phase") for r in bundle["rules"]}
    assert {"branch", "carry", "rank"} <= phases
    apkg.validate_bundle(bundle)
    again = apkg.with_obligation_policy(bundle)
    assert again == bundle   # idempotent: a bundle's own rules are kept, never replaced
    edited = copy.deepcopy(bundle)
    _rule(edited, "OBL-BR-AUTOMATIC")["version"] = 2
    assert _rule(apkg.with_obligation_policy(edited), "OBL-BR-AUTOMATIC")["version"] == 2
    # Codex 2026-11-29 (r3 review): a bundle that carries the policy is never re-seeded, so a
    # deliberate deletion survives the normal entry point.
    trimmed = copy.deepcopy(bundle)
    trimmed["rules"] = [r for r in trimmed["rules"] if r["rule_id"] != "OBL-BR-AUTOMATIC"]
    assert apkg.with_obligation_policy(trimmed) == trimmed


def test_o05_bundle_only_change_shows_obligation_ranking_and_trace_in_preview() -> None:
    base = _policy_preview(_moved())
    assert base["changes"]["actions"]["before"] == ["CHECK_B", "CHECK_N"]
    assert base["changes"]["obligations"] == []

    draft = _moved()
    draft["rules"].append(copy.deepcopy(N_STAFF))
    a = _policy_preview(draft)
    # obligation: N becomes a staff verification decided by the new rule
    assert [c["change"] for c in a["changes"]["obligations"]] == ["changed"]
    assert a["changes"]["actions"] == {"before": ["CHECK_B", "CHECK_N"],
                                       "after": ["VERIFY", "CHECK_B"]}
    refs = sorted(tuple(t["rule_ref"]) for t in a["trace"] if "rule_ref" in t)
    assert refs == [("OBL-BR-AUTOMATIC", 1), ("OBL-BR-N-STAFF", 1)]

    # ranking only: the rank rule (prominence) is edited, obligations stay as above
    ranked = copy.deepcopy(draft)
    rank = _rule(ranked, "ACT-RANK")
    rank["version"] = 2
    rank["then"] = dict(rank["then"], prominent=[{"mode": "system", "state": "ready"}])
    b = _policy_preview(ranked)
    assert b["changes"]["obligations"] == a["changes"]["obligations"]
    assert b["changes"]["actions"]["after"] == ["CHECK_B", "VERIFY"]


def test_o06_removing_a_reference_rule_changes_the_decision() -> None:
    """No hidden evaluator branch: without OBL-BR-AUTOMATIC, an automatic route no longer
    yields a system check; the next governing rule (staff verification) decides."""
    pkg = s.assessment()
    req = s.with_routes(s.v2_request(pkg, need("B")))
    bundle = pkg.with_obligation_policy(req["snapshots"]["policy"])
    req["snapshots"]["policy"] = bundle
    r = s.evaluate(req)
    b_ob = next(o for o in r["obligations"] if o["question_type"] == "B")
    assert (b_ob["mode"], b_ob["rule_ref"]) == ("system", ["OBL-BR-AUTOMATIC", 1])
    assert "CHECK_B" in s1.codes(r)

    trimmed = copy.deepcopy(bundle)
    trimmed["rules"] = [x for x in trimmed["rules"] if x["rule_id"] != "OBL-BR-AUTOMATIC"]
    req["snapshots"]["policy"] = trimmed
    r = s.evaluate(req)
    b_ob = next(o for o in r["obligations"] if o["question_type"] == "B")
    assert (b_ob["mode"], b_ob["rule_ref"]) == ("staff", ["OBL-BR-STAFF-VERIFY", 1])
    assert "CHECK_B" not in s1.codes(r)
    assert par.rule_ref_problems(r, trimmed) == []


def test_o06b_removal_holds_through_decide_and_preview() -> None:
    """The normal entry point (publish.decide, used by preview and impact) keeps a draft's
    deliberate deletion: decide equals direct evaluation, and preview shows the change."""
    rpkg, apkg = s.routing(), s.assessment()
    import test_d2_publication as p
    fx = s.v2_request(apkg, need("B"))
    bundle = apkg.with_obligation_policy(fx["snapshots"]["policy"])
    trimmed = copy.deepcopy(bundle)
    trimmed["rules"] = [x for x in trimmed["rules"] if x["rule_id"] != "OBL-BR-AUTOMATIC"]
    _, via_decide = rpkg.decide(s.config_base(), fx, p.env(), policy=trimmed)
    direct_req = s.with_routes(fx)
    direct_req["snapshots"]["policy"] = trimmed
    direct = s.evaluate(direct_req)
    assert par.decision_outputs(via_decide) == par.decision_outputs(direct)
    assert "CHECK_B" not in s1.codes(via_decide)
    b_ob = next(o for o in via_decide["obligations"] if o["question_type"] == "B")
    assert b_ob["rule_ref"] == ["OBL-BR-STAFF-VERIFY", 1]
    d = {"revision": "r2", "base": "r1", "config": s.config_base(), "policy": trimmed}
    _, rec = p.call(rpkg, "preview", p.state0(rpkg), d, p.DEPS, p.env(), [fx],
                    actor=p.ACTOR, reason="policy", at=p.T0)
    actions = rec["appointments"][0]["changes"]["actions"]
    assert "CHECK_B" in actions["before"] and "CHECK_B" not in actions["after"]
    assert ("OBL-BR-STAFF-VERIFY", 1) in {tuple(t["rule_ref"]) for t in
                                         rec["appointments"][0]["trace"] if "rule_ref" in t}


@pytest.mark.parametrize("drop", ["all_branch", "all_phases"])
def test_o06c_configured_policy_is_explicit_even_when_emptied(drop: str) -> None:
    """Codex r4 review: a configured (seeded) policy carries an explicit format marker, so
    removing every branch rule (carry/rank kept), or every policy rule, is never re-seeded
    by the normal entry point; decide, preview and direct evaluation agree and fail closed."""
    rpkg, apkg = s.routing(), s.assessment()
    import test_d2_publication as p
    fx = s.v2_request(apkg, need("B"))
    bundle = apkg.with_obligation_policy(fx["snapshots"]["policy"])
    assert bundle["obligation_policy"] == "explicit"
    gone = ("branch",) if drop == "all_branch" else ("branch", "carry", "rank")
    emptied = copy.deepcopy(bundle)
    emptied["rules"] = [x for x in emptied["rules"] if x.get("phase") not in gone]
    assert apkg.with_obligation_policy(emptied) == emptied
    _, via_decide = rpkg.decide(s.config_base(), fx, p.env(), policy=emptied)
    direct_req = s.with_routes(fx)
    direct_req["snapshots"]["policy"] = emptied
    direct = s.evaluate(direct_req)
    assert par.decision_outputs(via_decide) == par.decision_outputs(direct)
    assert "CHECK_B" not in s1.codes(via_decide)
    b_ob = next(o for o in via_decide["obligations"] if o["question_type"] == "B")
    assert b_ob["mode"] == "staff" and "rule_ref" not in b_ob       # fail closed, no rule
    d = {"revision": "r2", "base": "r1", "config": s.config_base(), "policy": emptied}
    _, rec = p.call(rpkg, "preview", p.state0(rpkg), d, p.DEPS, p.env(), [fx],
                    actor=p.ACTOR, reason="policy", at=p.T0)
    actions = rec["appointments"][0]["changes"]["actions"]
    assert "CHECK_B" in actions["before"] and "CHECK_B" not in actions["after"]


def test_o06c_legacy_bundle_seeded_once_with_marker() -> None:
    apkg = s.assessment()
    fx = s.v2_request(apkg, need("B"))
    legacy = fx["snapshots"]["policy"]
    assert "obligation_policy" not in legacy
    seeded = apkg.with_obligation_policy(legacy)
    assert seeded["obligation_policy"] == "explicit"
    assert len([r for r in seeded["rules"] if r.get("phase") == "branch"]) == 16
    bad = dict(seeded, obligation_policy="implicit")
    req = s.with_routes(fx)
    req["snapshots"]["policy"] = bad
    assert s.evaluate(req)["rejection"] == {"code": "invalid_policy_output"}


def test_o07_equal_priority_branch_conflict_fails_closed() -> None:
    pkg = s.assessment()
    req = s.with_routes(s.v2_request(pkg, need("B")))
    bundle = pkg.with_obligation_policy(req["snapshots"]["policy"])
    clash = _br("OBL-BR-CLASH", _rule(bundle, "OBL-BR-AUTOMATIC")["priority"], KIND_NONE,
                _ob("REVIEW_REPLY"), types=("B",))
    bundle["rules"].append(clash)
    req["snapshots"]["policy"] = bundle
    r = s.evaluate(req)
    assert r["configuration_exception"] == {"criterion": "obligation",
                                            "rule_ids": ["OBL-BR-AUTOMATIC", "OBL-BR-CLASH"]}
    b_ob = next(o for o in r["obligations"] if o["question_type"] == "B")
    assert b_ob["mode"] == "staff" and "rule_ref" not in b_ob
    assert "CHECK_B" not in s1.codes(r)


@pytest.mark.parametrize("label,edit", [
    ("placeholder", lambda t: t["obligation"].update(action="CHECK_{context.member}")),
    ("mode", lambda t: t["obligation"].update(mode="robot")),
    ("state", lambda t: t["obligation"].update(state="sent")),
    ("extra-field", lambda t: t["obligation"].update(url="https://x")),
    ("missing-field", lambda t: t["obligation"].pop("queue")),
    ("branch-name", lambda t: t.update(branch="")),
])
def test_o08_invalid_policy_output_is_rejected(label: str, edit: Any) -> None:
    pkg = s.assessment()
    req = s.with_routes(s.v2_request(pkg, need("B")))
    bundle = pkg.with_obligation_policy(req["snapshots"]["policy"])
    edit(_rule(bundle, "OBL-BR-AUTOMATIC")["then"])
    req["snapshots"]["policy"] = bundle
    r = s.evaluate(req)
    assert r["status"] == "rejected"
    assert r["rejection"] == {"code": "invalid_policy_output"}


def test_o08_invalid_rank_output_is_rejected() -> None:
    pkg = s.assessment()
    req = s.with_routes(s.v2_request(pkg, need("B")))
    bundle = pkg.with_obligation_policy(req["snapshots"]["policy"])
    _rule(bundle, "ACT-RANK")["then"]["tie_break"] = ["random"]
    req["snapshots"]["policy"] = bundle
    assert s.evaluate(req)["rejection"] == {"code": "invalid_policy_output"}


def test_o09_output_placeholder_defaults() -> None:
    """`{trigger.queue|clinic}` and `{work.type|verification}` fall back to their declared
    defaults when the trigger names no queue or the carried work names no type."""
    pkg = s.assessment()

    def disposition(req: dict[str, Any]) -> None:
        req["snapshots"]["policy"]["rules"].append(s1.rule(
            "OBL-DISPOSE-M", "obligation", s1.lit(True), {"outcome": "disposition"},
            {"outcome": "disposition"}, types=("M",), priority=5))
        req.setdefault("work", {}).setdefault("obligations", []).append(
            {"question_type": "X", "scope": {"coverage_id": "V9"}, "state": "open"})

    req = s.with_routes(s.v2_request(pkg, disposition))
    bundle = pkg.with_obligation_policy(req["snapshots"]["policy"])
    req["snapshots"]["policy"] = bundle
    r = s.evaluate(req)
    assert s1.question(r, "M")["adequacy"] in ("adequate", "justified")
    disp = next(o for o in r["obligations"] if o["type"] == "disposition")
    assert (disp["queue"], disp["rule_ref"]) == ("clinic", ["OBL-BR-RESOLVED-DISPOSITION", 1])
    carried = next(o for o in r["obligations"] if o["question_type"] == "X")
    assert (carried["type"], carried["queue"], carried["rule_ref"]) == (
        "verification", "verification", ["OBL-CARRY-OTHER", 1])
    assert par.rule_ref_problems(r, bundle) == []
