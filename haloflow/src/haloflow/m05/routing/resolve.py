"""Configuration validation and per-question-instance route resolution (architecture v2 §4).

Pure: inputs are parsed mappings; nothing is read from the environment or the clock.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from .catalog import (
    CAPABILITY_PERMISSION,
    CATALOG,
    MATERIAL_BASE,
    READINESS_ORDER,
    STAFF_PERMISSION,
    SUBMISSION_KEYS,
    TYPE_CAPABILITY,
)

Json = dict[str, Any]
LIMITS: Final = {"mappings_per_config": 500, "operations_per_mapping": 5,
                 "values_per_dimension": 50, "layers": 4, "preview_fixtures": 200,
                 "overrides_per_clinic": 200}
FORBIDDEN_FIELDS: Final = frozenset({"url", "headers", "credential", "transform"})
UNKNOWN_VALUES: Final = frozenset({"UNKNOWN", ""})
TIERS: Final = ("override", "exact_exact", "exact_broad", "broad_exact", "broad_broad")


class ConfigRejected(ValueError):
    def __init__(self, code: str, detail: Any = None) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


# ---------------------------------------------------------------------------- matching


def material(capability_key: str) -> tuple[str, ...]:
    return MATERIAL_BASE if capability_key == "membership" else (*MATERIAL_BASE, "service")


def _known(value: Any) -> bool:
    return value is not None and value not in UNKNOWN_VALUES


def _dim_values(dim: str, scope: Mapping[str, Any]) -> list[Any]:
    if dim == "service":
        return [v for v in (scope.get("category"), scope.get("procedure_code")) if _known(v)]
    value = scope.get(dim)
    return [value] if _known(value) else []


def _dim_match(spec: Any, values: list[Any]) -> bool:
    if not isinstance(spec, Mapping):
        return False
    if "explicit_all" in spec:
        basis = spec["explicit_all"]
        return isinstance(basis, Mapping) and bool(basis.get("basis"))
    exact = spec.get("exact")
    return isinstance(exact, list) and any(v in exact for v in values)


def matches(mapping: Mapping[str, Any], scope: Mapping[str, Any]) -> bool:
    """Every material dimension present and matching; absent never means all (CFG-10)."""
    match = mapping.get("match") or {}
    for dim in material(str(mapping.get("capability_key"))):
        if dim not in match or not _dim_match(match[dim], _dim_values(dim, scope)):
            return False
    granularity = mapping.get("granularity")
    if granularity is not None and granularity != scope.get("granularity"):
        return False
    if str(mapping.get("capability_key")).startswith("auth_"):
        # The responsible delegate is material for authorization capabilities (CFG-16).
        return mapping.get("delegate") == scope.get("delegate")
    return mapping.get("delegate") is None


def _excluded(exclusion: Mapping[str, Any], scope: Mapping[str, Any]) -> bool:
    match = exclusion.get("match") or {}
    return bool(match) and all(_dim_match(spec, _dim_values(dim, scope))
                               for dim, spec in match.items())


def tier(mapping: Mapping[str, Any]) -> str:
    if mapping.get("override") is True:
        return "override"
    match = mapping.get("match") or {}

    def exact(dim: str) -> bool:
        spec = match.get(dim)
        return not (isinstance(spec, Mapping) and "explicit_all" in spec)

    product = exact("product")
    service = exact("service")
    return {(True, True): "exact_exact", (True, False): "exact_broad",
            (False, True): "broad_exact", (False, False): "broad_broad"}[(product, service)]


# ---------------------------------------------------------------------------- validation


def _walk_keys(value: Any) -> list[str]:
    found: list[str] = []
    if isinstance(value, Mapping):
        for key, inner in value.items():
            found.append(str(key))
            found.extend(_walk_keys(inner))
    elif isinstance(value, list):
        for inner in value:
            found.extend(_walk_keys(inner))
    return found


def _overlap(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    if a.get("capability_key") != b.get("capability_key") or tier(a) != tier(b):
        return False
    if a.get("granularity") != b.get("granularity") or a.get("delegate") != b.get("delegate"):
        return False
    ma, mb = a.get("match") or {}, b.get("match") or {}
    for dim in set(ma) & set(mb):
        sa, sb = ma[dim], mb[dim]
        if "explicit_all" in sa or "explicit_all" in sb:
            continue
        if not set(sa.get("exact", [])) & set(sb.get("exact", [])):
            return False
    return True


def validate(config: Mapping[str, Any], *, draft: bool = False) -> list[Json]:
    """Raise ConfigRejected for an unusable configuration; return warnings otherwise."""
    for section in ("mappings", "capabilities", "exclusions"):
        bad = sorted(FORBIDDEN_FIELDS & set(_walk_keys(config.get(section, []))))
        if bad:
            raise ConfigRejected("forbidden_field", {"fields": bad})
    mappings = list(config.get("mappings", []))
    if len(mappings) > LIMITS["mappings_per_config"]:
        raise ConfigRejected("limit_exceeded:mappings_per_config")
    warnings: list[Json] = []
    for m in mappings:
        ops = list(m.get("operations", []))
        if len(ops) > LIMITS["operations_per_mapping"]:
            raise ConfigRejected("limit_exceeded:operations_per_mapping",
                                 {"mapping": m.get("mapping_id")})
        for dim, spec in (m.get("match") or {}).items():
            if isinstance(spec, Mapping) and len(spec.get("exact", [])) > LIMITS[
                    "values_per_dimension"]:
                raise ConfigRejected("limit_exceeded:values_per_dimension",
                                     {"mapping": m.get("mapping_id"), "dimension": dim})
            if isinstance(spec, Mapping) and "explicit_all" in spec and not (
                    isinstance(spec["explicit_all"], Mapping)
                    and spec["explicit_all"].get("basis")):
                raise ConfigRejected("broad_without_basis",
                                     {"mapping": m.get("mapping_id"), "dimension": dim})
        for op in ops:
            entry = CATALOG.get(op)
            if entry is None:
                warnings.append({"code": "unresolved_binding", "mapping": m.get("mapping_id"),
                                 "operation_ref": op})
            elif entry["effect"] == "submission" and m.get(
                    "capability_key") not in SUBMISSION_KEYS:
                raise ConfigRejected("submission_for_inquiry",
                                     {"mapping": m.get("mapping_id"), "operation_ref": op})
    for i, a in enumerate(mappings):
        for b in mappings[i + 1:]:
            if _overlap(a, b) and list(a.get("operations", [])) != list(b.get("operations",
                                                                              [])):
                raise ConfigRejected("equal_tier_conflict",
                                     {"mappings": sorted([a["mapping_id"], b["mapping_id"]])})
    return warnings


# ---------------------------------------------------------------------------- resolution


def _record(config: Mapping[str, Any], payer: Any, key: str, op: str) -> Mapping[str, Any]:
    for rec in config.get("capabilities", []):
        if rec.get("payer") == payer and rec.get("capability_key") == key and rec.get(
                "operation_ref") == op:
            return dict(rec)
    return {}


def _in_scope(entry: Mapping[str, Any], key: str, scope: Mapping[str, Any]) -> bool:
    declared = entry.get("scope")
    if not isinstance(declared, Mapping):
        return True
    if scope.get("payer") not in declared.get("payers", []):
        return False
    products = declared.get("products")
    if isinstance(products, list) and scope.get("product") not in products:
        return False
    delegate_bound = key.startswith("auth_") and "delegate" in declared
    return not (delegate_bound and declared["delegate"] != scope.get("delegate"))


def _inputs(entry: Mapping[str, Any], scope: Mapping[str, Any]) -> list[str]:
    supplied = {"member": True, "coverage": True,
                "category": _known(scope.get("category")),
                "procedure_code": _known(scope.get("procedure_code")),
                "provider": _known(scope.get("provider")), "site": _known(scope.get("site")),
                "auth_ref": _known(scope.get("auth_ref"))}
    return [name for name in entry.get("required_inputs", []) if not supplied.get(name, False)]


def _missing_readiness(record: Mapping[str, Any], ready: Mapping[str, Any]) -> list[str]:
    doc = record.get("documentation") or {}
    missing: list[str] = []
    if doc.get("status") != "documented_available":
        missing.append("documentation")
    evidence = ready.get("scope_validation_ref")
    if ready.get("scope_validated") is not True or not (
            isinstance(evidence, str) and evidence.strip()):   # literal True plus evidence
        missing.append("scope_validated")
    if ready.get("clinic_entitlement") is not True:
        missing.append("clinic_entitlement")
    if ready.get("clinic_enablement") is not True:
        missing.append("clinic_enablement")
    if ready.get("runtime_health") != "healthy":
        missing.append("runtime_health")
    return missing


def _ordered(names: set[str]) -> list[str]:
    return [n for n in READINESS_ORDER if n in names]


def _decision(availability: str, operation: str | None, missing_readiness: set[str],
              missing_inputs: list[str], exception: Any, trace: list[Json]) -> Json:
    return {"availability": availability, "operation_ref": operation,
            "missing_readiness": _ordered(missing_readiness),
            "missing_inputs": list(missing_inputs), "exception": exception, "trace": trace}


def resolve_one(instance: Mapping[str, Any], config: Mapping[str, Any],
                readiness: Mapping[str, Any], restrictions: Mapping[str, Any],
                permissions: Sequence[str]) -> Json:
    key = TYPE_CAPABILITY.get(str(instance.get("type")))
    scope = instance.get("route_scope") or {}
    trace: list[Json] = []
    if key is None or not scope:
        trace.append({"operation_ref": None, "reason": "no_mapping"})
        return _decision("none", None, set(), [], None, trace)
    for exclusion in config.get("exclusions", []):
        if exclusion.get("capability_key") == key and _excluded(exclusion, scope):
            trace.append({"operation_ref": None, "reason": "excluded",
                          "exclusion_id": exclusion.get("exclusion_id")})
            return _decision("none", None, set(), [], None, trace)
    candidates = sorted((m for m in config.get("mappings", [])
                         if m.get("capability_key") == key and matches(m, scope)),
                        key=lambda m: (TIERS.index(tier(m)), str(m.get("mapping_id"))))
    if not candidates:
        trace.append({"operation_ref": None, "reason": "no_mapping"})
        return _decision("none", None, set(), [], None, trace)
    for m in candidates:
        trace.append({"operation_ref": None, "reason": "candidate",
                      "mapping_id": m.get("mapping_id"), "tier": tier(m)})
    top = [m for m in candidates if tier(m) == tier(candidates[0])]
    if len({tuple(m.get("operations", [])) for m in top}) > 1:
        rules = sorted([[m["mapping_id"], m["version"]] for m in top], key=repr)
        trace.append({"operation_ref": None, "reason": "configuration_exception"})
        return _decision("none", None, set(), [],
                         {"code": "configuration_exception", "rules": rules}, trace)
    chosen = top[0]
    perms = set(permissions) - set(restrictions.get("revoked_permissions", []))
    paused = set(restrictions.get("paused_operations", []))
    missing_ready: set[str] = set()
    needs: list[str] = []
    for op in chosen.get("operations", []):
        entry = CATALOG.get(op)
        if entry is None:
            missing_ready.add("implemented")
            trace.append({"operation_ref": op, "reason": "unresolved_binding"})
            continue
        record = _record(config, scope.get("payer"), key, op)
        mode = record.get("execution_mode", entry["execution_mode"])
        if mode == "unavailable":
            trace.append({"operation_ref": op, "reason": "unsupported"})
            continue
        partial = key not in entry["answers"]
        if partial and key not in entry.get("partial", []):
            trace.append({"operation_ref": op, "reason": "cannot_answer"})
            continue
        if entry["granularity"] == "category" and scope.get("granularity") == "procedure":
            trace.append({"operation_ref": op, "reason": "scope_too_broad"})
            continue
        staff = mode == "staff_assisted"
        if not _in_scope(entry, key, scope):
            trace.append({"operation_ref": op, "reason": "staff_channel_out_of_scope"
                          if staff else "out_of_scope"})
            continue
        if op in paused:
            trace.append({"operation_ref": op, "reason": "restricted"})
            continue
        if staff:
            if STAFF_PERMISSION not in perms:
                trace.append({"operation_ref": op, "reason": "permission"})
                continue
            trace.append({"operation_ref": op, "reason": "staff_channel"})
            return _decision("staff_only", op, missing_ready, [], None, trace)
        if CAPABILITY_PERMISSION.get(key) not in perms:
            trace.append({"operation_ref": op, "reason": "permission"})
            continue
        missing = _missing_readiness(record, readiness.get(op) or {})
        if missing:
            missing_ready.update(missing)
            health = (readiness.get(op) or {}).get("runtime_health")
            trace.append({"operation_ref": op, "reason": "outage"
                          if health in ("degraded", "down") else "not_ready"})
            continue
        lacking = _inputs(entry, scope)
        if lacking:
            needs = needs or lacking
            trace.append({"operation_ref": op, "reason": "needs_input"})
            continue
        step: Json = {"operation_ref": op, "reason": "selected"}
        if partial:
            step["partial"] = True
        trace.append(step)
        return _decision("automatic_available", op, missing_ready, [], None, trace)
    if needs:
        return _decision("staff_only", None, missing_ready, needs, None, trace)
    return _decision("none", None, missing_ready, [], None, trace)


def resolve(instances: Sequence[Mapping[str, Any]], config: Mapping[str, Any],
            readiness: Mapping[str, Any], restrictions: Mapping[str, Any],
            permissions: Sequence[str]) -> dict[str, Json]:
    """Route decisions keyed by question key (per question instance; §4a)."""
    return {str(i["key"]): resolve_one(i, config, readiness, restrictions, permissions)
            for i in instances}
