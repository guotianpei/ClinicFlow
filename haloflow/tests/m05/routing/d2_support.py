"""D2 policy and routing: shared fixtures, call-surface pins and oracles (red packet).

Frozen sources: requirements v1.4 (e16585e8...), D2 architecture v2 (841317dc...), D2 test
packet v1r1 (e35938b8..., Codex ACCEPT for red tests 2026-11-29T03:24Z), D1 as merged at
8fe0b24.

The packages under test (`haloflow.m05.routing`, and the D2 additions to
`haloflow.m05.assessment`) are imported lazily inside each test body (`routing()`,
`assessment()`), never at collection or fixture setup, so a missing implementation makes each
row FAIL in its own body (class-B red rule).

Golden values here are written from the packet and architecture, independently of any
implementation. Library-level only: no database, network, model or ambient clock.

Call-surface pins made concrete here (packet §1 left the shapes open; red packet §2 lists
them for Codex's review):
- Question instance: {"key", "type", "scope", "route_scope"}; key/type/scope are exactly the
  D1 question's; route_scope = {tenant, environment, payer, product, category,
  procedure_code, granularity, delegate, provider, site, auth_ref}.
- Mapping: {"mapping_id", "version", "capability_key", "match": {dim: {"exact": [...]} |
  {"explicit_all": {"basis": ref}}}, "granularity", "delegate", "operations": [...]}.
- RouteDecision: packet §1, with trace = [{"operation_ref", "reason", ...}] in walk order.
"""

from __future__ import annotations

import copy
import importlib
from collections.abc import Callable, Mapping
from types import ModuleType
from typing import Any, cast

import d1_support as s1  # on sys.path via this directory's conftest.py

# ---------------------------------------------------------------------------- packages


def routing() -> ModuleType:
    """Import the routing package inside the test body (class-B red rule)."""
    return importlib.import_module("haloflow.m05.routing")


def assessment() -> ModuleType:
    return cast(ModuleType, s1.assessment())


# ---------------------------------------------------------------------------- pins

CAPABILITY_KEYS = (
    "membership", "service_benefit", "network_participation", "frequency_history",
    "auth_requirement", "auth_on_file", "auth_status", "auth_submission",
    "referral_requirement", "referral_status", "referral_submission", "notification",
    "attachment",
)

# Question type -> capability key (packet §4; AS answers on-file/status, AP is bound to an
# approval and routed with auth_status, RQ/RS referral, H history).
TYPE_CAPABILITY = {
    "M": "membership", "B": "service_benefit", "N": "network_participation",
    "A": "auth_requirement", "AS": "auth_status", "AP": "auth_status",
    "RQ": "referral_requirement", "RS": "referral_status", "H": "frequency_history",
}

# Capability key -> the automatic permission it needs; staff channels need PORTAL.
CAPABILITY_PERMISSION = {
    "membership": "CHECK_M", "service_benefit": "CHECK_B",
    "network_participation": "CHECK_N", "auth_requirement": "CHECK_A",
    "auth_status": "CHECK_A", "auth_on_file": "CHECK_A",
    "referral_requirement": "CHECK_R", "referral_status": "CHECK_R",
    "frequency_history": "CHECK_H",
}

# Fixed reporting order of readiness names in `missing_readiness` (packet R10).
READINESS_ORDER = ("documentation", "implemented", "scope_validated", "clinic_entitlement",
                   "clinic_enablement", "runtime_health")

LIMITS = {"mappings_per_config": 500, "operations_per_mapping": 5,
          "values_per_dimension": 50, "layers": 4, "preview_fixtures": 200,
          "overrides_per_clinic": 200}

# Packet §2 reference catalog (independent oracle for routing.CATALOG).
CATALOG_EXPECTED: dict[str, dict[str, Any]] = {
    "SIM.membership.v1": {"answers": ["membership"], "granularity": "coverage",
                          "effect": "inquiry", "required_inputs": ["member", "coverage"]},
    "SIM.generic_elig.v1": {"answers": ["membership"], "partial": ["service_benefit"],
                            "granularity": "category", "effect": "inquiry",
                            "required_inputs": ["member"]},
    "SIM.benefit.v1": {"answers": ["service_benefit"], "granularity": "category",
                       "effect": "inquiry", "required_inputs": ["member", "category"]},
    "SIM.benefit_proc.v1": {"answers": ["service_benefit"], "granularity": "procedure",
                            "effect": "inquiry", "required_inputs": ["member",
                                                                     "procedure_code"]},
    "SIM.network.v1": {"answers": ["network_participation"], "granularity": "provider+site",
                       "effect": "inquiry", "required_inputs": ["member", "provider", "site"]},
    "SIM.auth_req.v1": {"answers": ["auth_requirement"], "granularity": "procedure",
                        "effect": "inquiry", "required_inputs": ["member", "procedure_code"]},
    "SIM.auth_status.v1": {"answers": ["auth_on_file", "auth_status"],
                           "granularity": "procedure", "effect": "inquiry",
                           "required_inputs": ["member", "auth_ref"]},
    "SIM.auth_submit.v1": {"answers": ["auth_submission"], "granularity": "procedure",
                           "effect": "submission"},
    "SIM.portal_a.v1": {"answers": ["membership", "service_benefit",
                                    "network_participation", "auth_requirement"],
                        "granularity": "coverage", "effect": "staff_assisted",
                        "required_inputs": ["member"],
                        "scope": {"payers": ["PAYER_A"], "products": ["PROD_A", "PROD_B"],
                                  "delegate": None}},
    "SIM.deleg_x_auth.v1": {"answers": ["auth_requirement"], "granularity": "procedure",
                            "effect": "inquiry", "required_inputs": ["member",
                                                                     "procedure_code"],
                            "scope": {"payers": ["PAYER_A"], "delegate": "DELEG_X",
                                      "products": {"explicit_all": {"basis": "BASIS-DX"}}}},
}

ZERO_EFFECTS = s1.ZERO_EFFECTS

# The D1 families' authorization-handoff rule (test_d1_families.HANDOFF_RULE), restated.
HANDOFF_RULE = s1.rule("OBL-HANDOFF", "obligation",
                       s1.expr("eq", left=s1.field("question.finding"),
                               right=s1.lit("required")),
                       {"outcome": "handoff_auth", "queue": "authorization"},
                       {"outcome": "unresolved", "reason": "finding_unknown"},
                       types=("A",), priority=50)

# ---------------------------------------------------------------------------- config


def exact(*values: str) -> dict[str, Any]:
    return {"exact": list(values)}


def broad(basis: str | None = "BASIS-1") -> dict[str, Any]:
    return {"explicit_all": {"basis": basis} if basis is not None else {}}


def mapping(mapping_id: str, capability_key: str, operations: list[str], *,
            product: dict[str, Any] | None = None, service: dict[str, Any] | None = None,
            granularity: str | None = None, delegate: str | None = None,
            tenant: str = "T", environment: str = "simulated", payer: str = "PAYER_A",
            version: int = 1, drop: tuple[str, ...] = ()) -> dict[str, Any]:
    match: dict[str, Any] = {"tenant": exact(tenant), "environment": exact(environment),
                             "payer": exact(payer),
                             "product": product if product is not None else exact("PROD_A")}
    if service is not None:
        match["service"] = service
    for dim in drop:
        match.pop(dim, None)
    return {"mapping_id": mapping_id, "version": version, "capability_key": capability_key,
            "match": match, "granularity": granularity, "delegate": delegate,
            "operations": list(operations)}


def capability(operation_ref: str, capability_key: str, *, payer: str = "PAYER_A",
               execution_mode: str | None = None,
               documentation: str = "documented_available") -> dict[str, Any]:
    record: dict[str, Any] = {"payer": payer, "capability_key": capability_key,
                              "operation_ref": operation_ref,
                              "documentation": {"status": documentation,
                                                "source": "doc-ref-1",
                                                "published": "2026-10-01",
                                                "reviewed": "2026-11-01"}}
    if execution_mode is not None:
        record["execution_mode"] = execution_mode
    return record


def config_base() -> dict[str, Any]:
    """CONFIG_BASE (packet §5): PAYER_A, every material dimension exact."""
    caps = [capability(op, key) for op, key in (
        ("SIM.membership.v1", "membership"), ("SIM.benefit.v1", "service_benefit"),
        ("SIM.generic_elig.v1", "service_benefit"), ("SIM.generic_elig.v1", "membership"),
        ("SIM.benefit_proc.v1", "service_benefit"), ("SIM.network.v1", "network_participation"),
        ("SIM.portal_a.v1", "network_participation"), ("SIM.portal_a.v1", "service_benefit"),
        ("SIM.portal_a.v1", "membership"), ("SIM.portal_a.v1", "auth_requirement"),
        ("SIM.auth_req.v1", "auth_requirement"), ("SIM.deleg_x_auth.v1", "auth_requirement"),
        ("SIM.auth_status.v1", "auth_status"),
    )]
    return {
        "schema": "d2.config.v1", "tenant": "T", "environment": "simulated",
        "capabilities": caps,
        "mappings": [
            mapping("MAP-M", "membership", ["SIM.membership.v1"]),
            mapping("MAP-B", "service_benefit", ["SIM.benefit.v1", "SIM.generic_elig.v1"],
                    service=exact("consult"), granularity="category"),
            mapping("MAP-N", "network_participation", ["SIM.network.v1", "SIM.portal_a.v1"],
                    service=exact("consult")),
            mapping("MAP-A", "auth_requirement", ["SIM.auth_req.v1"],
                    service=exact("consult", "99999", "88888")),
        ],
        "exclusions": [],
    }


def find_mapping(cfg: dict[str, Any], mapping_id: str) -> dict[str, Any]:
    for m in cfg["mappings"]:
        if m["mapping_id"] == mapping_id:
            return cast(dict[str, Any], m)
    raise KeyError(mapping_id)


# ---------------------------------------------------------------------------- readiness

PERMISSIONS = ["CHECK_M", "CHECK_B", "CHECK_N", "CHECK_A", "PORTAL"]


def ready(**over: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {"scope_validated": True, "scope_validation_ref": "VAL-1",
                             "clinic_entitlement": True,
                             "clinic_enablement": True, "runtime_health": "healthy"}
    entry.update(over)
    return entry


def ready_all(*omit: str) -> dict[str, dict[str, Any]]:
    """READY_ALL for every catalog operation except those omitted."""
    return {op: ready() for op in CATALOG_EXPECTED if op not in omit}


def no_restrictions() -> dict[str, Any]:
    return {"version": 1, "paused_operations": [], "revoked_permissions": []}


# ---------------------------------------------------------------------------- instances


def route_scope(**over: Any) -> dict[str, Any]:
    scope: dict[str, Any] = {"tenant": "T", "environment": "simulated", "payer": "PAYER_A",
                             "product": "PROD_A", "category": "consult",
                             "procedure_code": None, "granularity": "category",
                             "delegate": None, "provider": "R1", "site": "H1",
                             "auth_ref": None}
    scope.update(over)
    return scope


def instance(key: str, qtype: str, **over: Any) -> dict[str, Any]:
    """A test-owned question instance (the routing library does not need D1 to run)."""
    return {"key": key, "type": qtype, "scope": {"coverage_id": "V1"},
            "route_scope": route_scope(**over)}


def base_instances() -> list[dict[str, Any]]:
    return [instance("q-M", "M", category=None, granularity="coverage"),
            instance("q-B", "B"), instance("q-N", "N"), instance("q-A", "A")]


def resolve(pkg: ModuleType, instances: list[dict[str, Any]], cfg: dict[str, Any], *,
            readiness: dict[str, Any] | None = None,
            restrictions: dict[str, Any] | None = None,
            permissions: list[str] | None = None) -> dict[str, dict[str, Any]]:
    """Call routing.resolve and assert inputs are not mutated."""
    args = (instances, cfg, readiness if readiness is not None else ready_all(),
            restrictions if restrictions is not None else no_restrictions(),
            permissions if permissions is not None else list(PERMISSIONS))
    before = copy.deepcopy(args)
    out = cast(dict[str, dict[str, Any]], pkg.resolve(*args))
    assert args == before, "resolve() mutated its input"
    assert set(out) == {i["key"] for i in instances}
    return dict(out)


def reasons(decision: Mapping[str, Any]) -> list[str]:
    return [step["reason"] for step in decision["trace"]]


def assert_route(decision: Mapping[str, Any], availability: str, operation: str | None,
                 *, missing_inputs: list[str] | None = None,
                 missing_readiness: list[str] | None = None) -> None:
    assert decision["availability"] == availability, decision
    assert decision["operation_ref"] == operation, decision
    if missing_inputs is not None:
        assert decision["missing_inputs"] == missing_inputs, decision
    if missing_readiness is not None:
        assert decision["missing_readiness"] == missing_readiness, decision


def rejected(pkg: ModuleType, fn: Callable[[], Any]) -> tuple[str, Any]:
    with_exc = None
    try:
        fn()
    except pkg.ConfigRejected as exc:
        with_exc = exc
    assert with_exc is not None, "expected ConfigRejected"
    return with_exc.code, with_exc.detail


# ---------------------------------------------------------------------------- D1 v2 requests


def v2_request(pkg: ModuleType, *mutations: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    """D1 base request as schema d1.request.v2 (no per-type routes; route map added later)."""
    req = cast(dict[str, Any], s1.build(pkg, *mutations))
    req["schema"] = "d1.request.v2"
    req["snapshots"].pop("routes", None)
    req["snapshots"]["permissions"] = sorted(set(req["snapshots"]["permissions"])
                                             | set(PERMISSIONS))
    for svc in req["context"]["services"]:
        svc.setdefault("units_required", 1)
    return req


def with_routes(req: dict[str, Any], cfg: dict[str, Any] | None = None, *,
                readiness: dict[str, Any] | None = None,
                restrictions: dict[str, Any] | None = None) -> dict[str, Any]:
    """Resolve routes through the libraries under test and attach `route_decisions`."""
    apkg, rpkg = assessment(), routing()
    instances = apkg.question_instances(req)
    decisions = resolve(rpkg, instances, cfg if cfg is not None else config_base(),
                        readiness=readiness, restrictions=restrictions,
                        permissions=list(req["snapshots"]["permissions"]))
    out = copy.deepcopy(req)
    out["snapshots"]["route_decisions"] = decisions
    return out


def evaluate(req: dict[str, Any]) -> dict[str, Any]:
    pkg = assessment()
    return cast(dict[str, Any], s1.run(pkg, req))
