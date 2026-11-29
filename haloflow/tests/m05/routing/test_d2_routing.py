"""D2 routing and registry rows R01..R26 (test packet v1r1 §5 "R").

Inputs per row: test-owned question instances, CONFIG_BASE, READY_ALL, no restrictions and
full permissions unless the row says otherwise. Every row asserts the resolver does not
mutate its inputs (d2_support.resolve) and, where it evaluates, zero external effects.
"""

from __future__ import annotations

import copy
from typing import Any

import d1_support as s1
import d2_support as s
import pytest

# ------------------------------------------------------------------ catalog and surface


def test_catalog_matches_packet_reference() -> None:
    pkg = s.routing()
    for op, expected in s.CATALOG_EXPECTED.items():
        entry = pkg.CATALOG[op]
        for name, value in expected.items():
            assert entry[name] == value, (op, name, entry.get(name))
    assert tuple(pkg.CAPABILITY_KEYS) == s.CAPABILITY_KEYS


def test_r01_per_capability_operations() -> None:
    pkg = s.routing()
    d = s.resolve(pkg, s.base_instances(), s.config_base())
    s.assert_route(d["q-M"], "automatic_available", "SIM.membership.v1")
    s.assert_route(d["q-B"], "automatic_available", "SIM.benefit.v1")
    s.assert_route(d["q-N"], "automatic_available", "SIM.network.v1")
    s.assert_route(d["q-A"], "staff_only", None, missing_inputs=["procedure_code"])


def test_r02_unknown_product_does_not_match_exact() -> None:
    pkg = s.routing()
    insts = [dict(i, route_scope=dict(i["route_scope"], product="UNKNOWN"))
             for i in s.base_instances()]
    d = s.resolve(pkg, insts, s.config_base())
    for key in d:
        s.assert_route(d[key], "none", None)
        assert "no_mapping" in s.reasons(d[key])


def test_r03_exclusion_beats_broader_mapping() -> None:
    pkg = s.routing()
    cfg = s.config_base()
    cfg["mappings"].append(s.mapping("MAP-N-BROAD", "network_participation",
                                     ["SIM.network.v1"], product=s.broad("BASIS-N"),
                                     service=s.broad("BASIS-N")))
    cfg["exclusions"].append({"exclusion_id": "EXC-N", "version": 1,
                              "capability_key": "network_participation",
                              "match": {"tenant": s.exact("T"),
                                        "environment": s.exact("simulated"),
                                        "payer": s.exact("PAYER_A"),
                                        "product": s.exact("PROD_A")}})
    d = s.resolve(pkg, [s.instance("q-N", "N")], cfg)
    s.assert_route(d["q-N"], "none", None)
    assert "excluded" in s.reasons(d["q-N"])


@pytest.mark.parametrize("dim,value", [("tenant", "T2"), ("environment", "live")])
def test_r04_tenant_or_environment_mismatch(dim: str, value: str) -> None:
    pkg = s.routing()
    cfg = s.config_base()
    for m in cfg["mappings"]:
        m["match"][dim] = s.exact(value)
    d = s.resolve(pkg, s.base_instances(), cfg)
    for key in d:
        s.assert_route(d[key], "none", None)


def _r05_config(reverse: bool = False) -> dict[str, Any]:
    cfg = s.config_base()
    cfg["mappings"] = [m for m in cfg["mappings"] if m["mapping_id"] != "MAP-B"]
    cfg["mappings"] += [
        # red r2 fix: operations that need no procedure code, so the category instance can
        # select the exact-tier operation (R01: a missing input gives staff_only, op null).
        s.mapping("MAP-B-EXACT", "service_benefit", ["SIM.benefit.v1"],
                  service=s.exact("consult"), granularity="category"),
        s.mapping("MAP-B-BROAD", "service_benefit", ["SIM.generic_elig.v1"],
                  product=s.broad("BASIS-B"), service=s.exact("consult"),
                  granularity="category"),
    ]
    if reverse:
        cfg["mappings"].reverse()
    return cfg


def test_r05_exact_beats_broad_with_tiers_traced() -> None:
    pkg = s.routing()
    d = s.resolve(pkg, [s.instance("q-B", "B")], _r05_config())
    assert d["q-B"]["operation_ref"] == "SIM.benefit.v1"
    tiers = [(t.get("mapping_id"), t.get("tier")) for t in d["q-B"]["trace"]
             if t.get("mapping_id") in ("MAP-B-EXACT", "MAP-B-BROAD")]
    ids = [m for m, _ in tiers]
    assert "MAP-B-EXACT" in ids and "MAP-B-BROAD" in ids
    assert ids.index("MAP-B-EXACT") < ids.index("MAP-B-BROAD")
    assert all(tier is not None for _, tier in tiers)


def _r06_config() -> dict[str, Any]:
    cfg = s.config_base()
    cfg["mappings"].append(s.mapping("MAP-B2", "service_benefit", ["SIM.benefit_proc.v1"],
                                     service=s.exact("consult"), granularity="category"))
    return cfg


def test_r06a_equal_tier_conflict_rejected_by_validation() -> None:
    pkg = s.routing()
    code, detail = s.rejected(pkg, lambda: pkg.validate(_r06_config()))
    assert code == "equal_tier_conflict"
    assert {"MAP-B", "MAP-B2"} <= set(map(str, detail["mappings"]))


def test_r06b_equal_tier_conflict_at_runtime_is_exception() -> None:
    pkg = s.routing()
    d = s.resolve(pkg, [s.instance("q-B", "B")], _r06_config())
    s.assert_route(d["q-B"], "none", None)
    exc = d["q-B"]["exception"]
    assert exc["code"] == "configuration_exception"
    assert exc["rules"] == [["MAP-B", 1], ["MAP-B2", 1]]


def test_r07_load_order_does_not_matter() -> None:
    pkg = s.routing()
    from haloflow.m05.assessment import canonical_bytes
    a = s.resolve(pkg, [s.instance("q-B", "B")], _r05_config())
    b = s.resolve(pkg, [s.instance("q-B", "B")], _r05_config(reverse=True))
    assert canonical_bytes(a) == canonical_bytes(b)


def test_r08_generic_cannot_answer_network() -> None:
    pkg = s.routing()
    cfg = s.config_base()
    s.find_mapping(cfg, "MAP-N")["operations"] = ["SIM.generic_elig.v1"]
    d = s.resolve(pkg, [s.instance("q-N", "N")], cfg)
    s.assert_route(d["q-N"], "none", None)
    assert "cannot_answer" in s.reasons(d["q-N"])


def test_r09_generic_benefit_is_partial() -> None:
    pkg = s.routing()
    cfg = s.config_base()
    s.find_mapping(cfg, "MAP-B")["operations"] = ["SIM.generic_elig.v1"]
    d = s.resolve(pkg, [s.instance("q-B", "B")], cfg)
    s.assert_route(d["q-B"], "automatic_available", "SIM.generic_elig.v1")
    assert any(t.get("partial") is True for t in d["q-B"]["trace"])
    any_grain = copy.deepcopy(cfg)
    s.find_mapping(any_grain, "MAP-B")["granularity"] = None
    s.find_mapping(any_grain, "MAP-B")["match"]["service"] = s.exact("consult", "99999")
    proc = s.resolve(pkg, [s.instance("q-B", "B", procedure_code="99999",
                                      granularity="procedure")], any_grain)
    assert proc["q-B"]["availability"] != "automatic_available"
    assert "scope_too_broad" in s.reasons(proc["q-B"])


def test_r10_documented_but_not_ready() -> None:
    pkg = s.routing()
    readiness = s.ready_all()
    readiness["SIM.auth_req.v1"] = {"clinic_entitlement": False, "clinic_enablement": False,
                                    "runtime_health": "healthy"}
    inst = s.instance("q-A", "A", procedure_code="99999", granularity="procedure")
    d = s.resolve(pkg, [inst], s.config_base(), readiness=readiness)
    assert d["q-A"]["availability"] != "automatic_available"
    assert d["q-A"]["missing_readiness"] == ["scope_validated", "clinic_entitlement",
                                             "clinic_enablement"]


@pytest.mark.parametrize("label,entry,named", [
    ("omitted", {"scope_validated": True, "clinic_entitlement": True,
                 "runtime_health": "healthy"}, "clinic_enablement"),
    ("unknown", s.ready(runtime_health="unknown"), "runtime_health"),
    ("health-omitted", {"scope_validated": True, "clinic_entitlement": True,
                        "clinic_enablement": True}, "runtime_health"),
])
def test_r11_readiness_fails_closed(label: str, entry: dict[str, Any], named: str) -> None:
    pkg = s.routing()
    readiness = s.ready_all()
    readiness["SIM.network.v1"] = entry
    readiness["SIM.portal_a.v1"] = s.ready()
    d = s.resolve(pkg, [s.instance("q-N", "N")], s.config_base(), readiness=readiness,
                  permissions=["CHECK_N"])
    assert d["q-N"]["availability"] != "automatic_available"
    assert named in d["q-N"]["missing_readiness"]


@pytest.mark.parametrize("value", ["unknown", "VAL-1", "true", "yes", 1, [True],
                                   {"ref": "VAL-1"}, False, None, "<omitted>"])
def test_r11b_scope_validated_requires_literal_true(value: Any) -> None:
    """Codex 2026-11-29: only literal True satisfies scope_validated. Every other value,
    including a nonempty unknown string, fails closed by name with all other inputs ready."""
    pkg = s.routing()
    readiness = s.ready_all("SIM.portal_a.v1")
    entry = s.ready()
    if value == "<omitted>":
        del entry["scope_validated"]
    else:
        entry["scope_validated"] = value
    readiness["SIM.network.v1"] = entry
    d = s.resolve(pkg, [s.instance("q-N", "N")], s.config_base(), readiness=readiness)
    assert d["q-N"]["availability"] != "automatic_available"
    assert d["q-N"]["operation_ref"] != "SIM.network.v1"
    assert "scope_validated" in d["q-N"]["missing_readiness"]


@pytest.mark.parametrize("ref", ["<omitted>", "", "   ", None, 5, ["VAL-1"]])
def test_r11c_scope_validation_needs_evidence(ref: Any) -> None:
    """Architecture v2 §3: scope validation carries evidence. With the flag literally True,
    an absent, blank or non-text scope_validation_ref still fails closed by name."""
    pkg = s.routing()
    readiness = s.ready_all("SIM.portal_a.v1")
    entry = s.ready(scope_validated=True)
    if ref == "<omitted>":
        del entry["scope_validation_ref"]
    else:
        entry["scope_validation_ref"] = ref
    readiness["SIM.network.v1"] = entry
    d = s.resolve(pkg, [s.instance("q-N", "N")], s.config_base(), readiness=readiness)
    assert d["q-N"]["availability"] != "automatic_available"
    assert "scope_validated" in d["q-N"]["missing_readiness"]


def test_r11b_control_literal_true_is_ready() -> None:
    pkg = s.routing()
    readiness = s.ready_all("SIM.portal_a.v1")
    readiness["SIM.network.v1"] = s.ready(scope_validated=True)
    d = s.resolve(pkg, [s.instance("q-N", "N")], s.config_base(), readiness=readiness)
    s.assert_route(d["q-N"], "automatic_available", "SIM.network.v1", missing_readiness=[])


def _primary_down() -> dict[str, Any]:
    readiness = s.ready_all()
    readiness["SIM.network.v1"] = s.ready(runtime_health="down")
    return readiness


def test_r12_staff_fallback() -> None:
    pkg = s.routing()
    d = s.resolve(pkg, [s.instance("q-N", "N")], s.config_base(), readiness=_primary_down())
    s.assert_route(d["q-N"], "staff_only", "SIM.portal_a.v1")


def test_r12b_staff_channel_needs_own_permission() -> None:
    pkg = s.routing()
    perms = [p for p in s.PERMISSIONS if p != "PORTAL"]
    d = s.resolve(pkg, [s.instance("q-N", "N")], s.config_base(), readiness=_primary_down(),
                  permissions=perms)
    s.assert_route(d["q-N"], "none", None)


def test_r12c_staff_channel_out_of_declared_scope() -> None:
    pkg = s.routing()
    cfg = s.config_base()
    s.find_mapping(cfg, "MAP-N")["match"]["product"] = s.exact("PROD_A", "PROD_C")
    d = s.resolve(pkg, [s.instance("q-N", "N", product="PROD_C")], cfg,
                  readiness=_primary_down())
    s.assert_route(d["q-N"], "none", None)
    assert "staff_channel_out_of_scope" in s.reasons(d["q-N"])


def test_r13_outage_and_unsupported_are_distinct() -> None:
    pkg = s.routing()
    cfg = s.config_base()
    s.find_mapping(cfg, "MAP-N")["operations"] = ["SIM.network.v1"]
    down = s.resolve(pkg, [s.instance("q-N", "N")], cfg, readiness=_primary_down())
    assert "outage" in s.reasons(down["q-N"])
    cfg2 = copy.deepcopy(cfg)
    for cap in cfg2["capabilities"]:
        if cap["operation_ref"] == "SIM.network.v1":
            cap["execution_mode"] = "unavailable"
    unsupported = s.resolve(pkg, [s.instance("q-N", "N")], cfg2)
    assert "unsupported" in s.reasons(unsupported["q-N"])
    assert "outage" not in s.reasons(unsupported["q-N"])
    for d in (down, unsupported):
        s.assert_route(d["q-N"], "none", None)


def test_r14_broad_applicability_rules() -> None:
    pkg = s.routing()
    cfg = s.config_base()
    s.find_mapping(cfg, "MAP-M")["match"].pop("product")
    d = s.resolve(pkg, [s.base_instances()[0]], cfg)
    s.assert_route(d["q-M"], "none", None)                      # (a) absent never means all
    cfg_b = s.config_base()
    s.find_mapping(cfg_b, "MAP-M")["match"]["product"] = s.broad(None)
    code, _ = s.rejected(pkg, lambda: pkg.validate(cfg_b))
    assert code == "broad_without_basis"                        # (b)
    cfg_c = s.config_base()
    s.find_mapping(cfg_c, "MAP-M")["match"]["product"] = s.broad("BASIS-M")
    inst = s.instance("q-M", "M", category=None, granularity="coverage", product="UNKNOWN")
    d = s.resolve(pkg, [inst], cfg_c)
    s.assert_route(d["q-M"], "automatic_available", "SIM.membership.v1")  # (c)


@pytest.mark.parametrize("field_name", ["url", "headers", "credential", "transform"])
def test_r15_forbidden_fields(field_name: str) -> None:
    pkg = s.routing()
    cfg = s.config_base()
    cfg["mappings"][0][field_name] = "x"
    code, _ = s.rejected(pkg, lambda: pkg.validate(cfg))
    assert code == "forbidden_field"


def test_r16_unresolved_binding() -> None:
    pkg = s.routing()
    cfg = s.config_base()
    s.find_mapping(cfg, "MAP-M")["operations"] = ["SIM.missing.v9"]
    warnings = pkg.validate(cfg, draft=True)
    assert [w["code"] for w in warnings] == ["unresolved_binding"]
    d = s.resolve(pkg, [s.base_instances()[0]], cfg)
    s.assert_route(d["q-M"], "none", None, missing_readiness=["implemented"])


def test_r17_submission_never_routed_for_inquiry() -> None:
    pkg = s.routing()
    cfg = s.config_base()
    s.find_mapping(cfg, "MAP-A")["operations"] = ["SIM.auth_submit.v1"]
    code, _ = s.rejected(pkg, lambda: pkg.validate(cfg))
    assert code == "submission_for_inquiry"
    assert pkg.classify_effect({"operation_ref": "SIM.auth_req.v1",
                                "http_method": "POST"}) == "inquiry"


def test_r18_connection_test_never_probes() -> None:
    pkg = s.routing()
    for op in s.CATALOG_EXPECTED:
        assert pkg.connection_test(op) == {"status": "unavailable",
                                           "reason": "no_approved_safe_probe"}


def test_r19_auth_requirement_and_status_are_separate() -> None:
    pkg = s.routing()
    cfg = s.config_base()
    cfg["mappings"].append(s.mapping("MAP-AS", "auth_status", ["SIM.auth_status.v1"],
                                     service=s.exact("99999")))
    insts = [s.instance("q-A", "A", procedure_code="99999", granularity="procedure"),
             s.instance("q-AS", "AS", procedure_code="99999", granularity="procedure",
                        auth_ref="AUTH-1")]
    d = s.resolve(pkg, insts, cfg)
    s.assert_route(d["q-A"], "automatic_available", "SIM.auth_req.v1")
    s.assert_route(d["q-AS"], "automatic_available", "SIM.auth_status.v1")


def test_r20a_conflicting_documentation_blocks_automatic() -> None:
    pkg = s.routing()
    cfg = s.config_base()
    for cap in cfg["capabilities"]:
        if cap["operation_ref"] == "SIM.membership.v1":
            cap["documentation"]["status"] = "conflicting"
    d = s.resolve(pkg, [s.base_instances()[0]], cfg)
    assert d["q-M"]["availability"] != "automatic_available"
    assert "documentation" in d["q-M"]["missing_readiness"]


# ------------------------------------------------------------------ R20b, R21-R23


def _r21_config() -> dict[str, Any]:
    cfg = s.config_base()
    cfg["mappings"] = [m for m in cfg["mappings"] if m["mapping_id"] not in ("MAP-B", "MAP-A")]
    cfg["mappings"] += [
        s.mapping("MAP-B-CAT", "service_benefit", ["SIM.benefit.v1"],
                  service=s.exact("consult"), granularity="category"),
        s.mapping("MAP-B-PROC", "service_benefit", ["SIM.benefit_proc.v1"],
                  service=s.exact("99999", "88888"), granularity="procedure"),
        s.mapping("MAP-A-ADMIN", "auth_requirement", ["SIM.auth_req.v1"],
                  service=s.exact("consult", "99999", "88888")),
        s.mapping("MAP-A-DX", "auth_requirement", ["SIM.deleg_x_auth.v1"],
                  service=s.exact("88888"), delegate="DELEG_X"),
    ]
    return cfg


def _r21_instances() -> list[dict[str, Any]]:
    s1 = {"category": "consult"}
    s2 = {"category": "procedure", "procedure_code": "99999", "granularity": "procedure"}
    s3 = {"category": "procedure", "procedure_code": "88888", "granularity": "procedure",
          "delegate": "DELEG_X"}
    out = []
    for name, over in (("S1", s1), ("S2", s2), ("S3", s3)):
        for qtype in ("B", "A"):
            inst = s.instance(f"{name}.{qtype}", qtype, **over)
            inst["scope"]["service_id"] = name
            out.append(inst)
    return out


def test_r20b_delegate_beats_brand() -> None:
    pkg = s.routing()
    cfg = _r21_config()
    for cap in cfg["capabilities"]:
        if cap["operation_ref"] == "SIM.auth_req.v1":
            cap["brand_level"] = True
    d = s.resolve(pkg, _r21_instances(), cfg)
    s.assert_route(d["S3.A"], "automatic_available", "SIM.deleg_x_auth.v1")


def test_r21_three_instances_three_decisions() -> None:
    pkg = s.routing()
    d = s.resolve(pkg, _r21_instances(), _r21_config())
    s.assert_route(d["S1.B"], "automatic_available", "SIM.benefit.v1")
    s.assert_route(d["S2.B"], "automatic_available", "SIM.benefit_proc.v1")
    s.assert_route(d["S3.B"], "automatic_available", "SIM.benefit_proc.v1")
    s.assert_route(d["S1.A"], "staff_only", None, missing_inputs=["procedure_code"])
    s.assert_route(d["S2.A"], "automatic_available", "SIM.auth_req.v1")
    s.assert_route(d["S3.A"], "automatic_available", "SIM.deleg_x_auth.v1")


def _paused(*ops: str) -> dict[str, Any]:
    r = s.no_restrictions()
    r["paused_operations"] = list(ops)
    return r


def test_r22_restriction_without_fallback() -> None:
    pkg = s.routing()
    d = s.resolve(pkg, _r21_instances(), _r21_config(),
                  restrictions=_paused("SIM.benefit_proc.v1"))
    for key in ("S2.B", "S3.B"):
        s.assert_route(d[key], "none", None)
        assert "restricted" in s.reasons(d[key])
    s.assert_route(d["S1.B"], "automatic_available", "SIM.benefit.v1")


def _r22b() -> tuple[dict[str, Any], dict[str, Any]]:
    cfg = _r21_config()
    s.find_mapping(cfg, "MAP-B-PROC")["operations"] = ["SIM.benefit_proc.v1",
                                                       "SIM.portal_a.v1"]
    readiness = s.ready_all()
    readiness["SIM.benefit_proc.v1"] = s.ready(runtime_health="down")
    return cfg, readiness


def test_r22b_primary_down_fallback_restricted() -> None:
    pkg = s.routing()
    cfg, readiness = _r22b()
    d = s.resolve(pkg, _r21_instances(), cfg, readiness=readiness,
                  restrictions=_paused("SIM.portal_a.v1"))
    for key in ("S2.B", "S3.B"):
        s.assert_route(d[key], "none", None)
        rs = s.reasons(d[key])
        assert "outage" in rs and "restricted" in rs
        assert rs.index("outage") < rs.index("restricted")


def test_r22c_primary_down_fallback_staff() -> None:
    pkg = s.routing()
    cfg, readiness = _r22b()
    d = s.resolve(pkg, _r21_instances(), cfg, readiness=readiness)
    for key in ("S2.B", "S3.B"):
        s.assert_route(d[key], "staff_only", "SIM.portal_a.v1")


def test_r23_permission_revoked() -> None:
    pkg = s.routing()
    perms = [p for p in s.PERMISSIONS if p not in ("CHECK_B", "PORTAL")]
    base = s.resolve(pkg, _r21_instances(), _r21_config())
    d = s.resolve(pkg, _r21_instances(), _r21_config(), permissions=perms)
    for key in ("S1.B", "S2.B", "S3.B"):
        s.assert_route(d[key], "none", None)
    for key in ("S1.A", "S2.A", "S3.A"):
        assert d[key] == base[key]


# ------------------------------------------------------------------ R24, R25, R26


def test_r24_v2_without_route_map_fails_closed_but_keeps_handoff() -> None:
    pkg = s.assessment()

    def need_a(req: dict[str, Any]) -> None:
        s1.require(req, "A")
        req["snapshots"]["policy"]["rules"].append(copy.deepcopy(s.HANDOFF_RULE))
        req["evidence"].append(s1.evidence("E-A1", "A", {"kind": "required"},
                                             scope={"service_date": "2026-11-30",
                                                    "payer": "PAYER_A", "product": "PROD_A",
                                                    "service_id": "S1"}))

    req = s.v2_request(pkg, need_a)
    assert pkg.question_instances(req)          # D2 surface present (class-B red until then)
    result = s.evaluate(req)
    assert result["status"] == "assessed"
    route_reasons = {q["key"]: q.get("route", {}).get("reason") for q in result["questions"]
                     if q["type"] not in ("category", "priority", "policy")}
    assert route_reasons and set(route_reasons.values()) == {"route_map_missing"}
    assert not [c for c in s1.codes(result) if c.startswith("CHECK_")]
    assert "HANDOFF_AUTH" in s1.codes(result)
    assert [o["type"] for o in result["obligations"] if o["type"] == "handoff_auth"] == [
        "handoff_auth"]


def test_r25_v1_requests_unchanged() -> None:
    """Under schema v1 the per-type routes are still read (D1 fixtures pass unchanged)."""
    pkg = s.assessment()

    def m(req: dict[str, Any]) -> None:
        s1.require(req, "B")
        req["snapshots"]["routes"]["B"] = "automatic_available"
        req["snapshots"]["permissions"].append("CHECK_B")

    req = s1.build(pkg, m)
    assert req["schema"] == "d1.request.v1"
    assert s1.codes(s1.run(pkg, req)) == ["CHECK_B"]
    # The same request as v2 with no route map does not read the per-type routes.
    v2 = copy.deepcopy(req)
    v2["schema"] = "d1.request.v2"
    assert pkg.question_instances(v2)
    assert "CHECK_B" not in s1.codes(s1.run(pkg, v2))


@pytest.mark.parametrize("limit,builder", [
    ("mappings_per_config", "mappings"),
    ("operations_per_mapping", "operations"),
    ("values_per_dimension", "values"),
])
def test_r26_limits(limit: str, builder: str) -> None:
    pkg = s.routing()

    def cfg_with(n: int) -> dict[str, Any]:
        cfg = s.config_base()
        if builder == "mappings":
            cfg["mappings"] = [s.mapping(f"MAP-{i:04d}", "membership", ["SIM.membership.v1"],
                                         product=s.exact(f"P{i:04d}")) for i in range(n)]
        elif builder == "operations":
            real = ["SIM.benefit.v1", "SIM.generic_elig.v1", "SIM.benefit_proc.v1",
                    "SIM.portal_a.v1"]
            # Fillers are unresolved bindings: a warning, never a rejection (R16).
            s.find_mapping(cfg, "MAP-B")["operations"] = (
                real + [f"SIM.filler{i}.v1" for i in range(n - len(real))])
        else:
            s.find_mapping(cfg, "MAP-M")["match"]["product"] = s.exact(
                *[f"P{i:02d}" for i in range(n)])
        return cfg

    at_limit = s.LIMITS[limit]
    pkg.validate(cfg_with(at_limit))
    code, _ = s.rejected(pkg, lambda: pkg.validate(cfg_with(at_limit + 1)))
    assert code == f"limit_exceeded:{limit}"
