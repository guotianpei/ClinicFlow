"""Code-defined connector-operation catalog and capability keys (D2 architecture v2 §3).

Configuration may only reference these operations by `operation_ref`; it can never carry a
URL, header, transformation or credential (CFG-13). Synthetic operations only.
"""

from __future__ import annotations

from typing import Any, Final

CAPABILITY_KEYS: Final = (
    "membership", "service_benefit", "network_participation", "frequency_history",
    "auth_requirement", "auth_on_file", "auth_status", "auth_submission",
    "referral_requirement", "referral_status", "referral_submission", "notification",
    "attachment",
)
SUBMISSION_KEYS: Final = frozenset({"auth_submission", "referral_submission"})

TYPE_CAPABILITY: Final = {
    "M": "membership", "B": "service_benefit", "N": "network_participation",
    "A": "auth_requirement", "AS": "auth_status", "AP": "auth_status",
    "RQ": "referral_requirement", "RS": "referral_status", "H": "frequency_history",
}
CAPABILITY_PERMISSION: Final = {
    "membership": "CHECK_M", "service_benefit": "CHECK_B",
    "network_participation": "CHECK_N", "auth_requirement": "CHECK_A",
    "auth_status": "CHECK_A", "auth_on_file": "CHECK_A",
    "referral_requirement": "CHECK_R", "referral_status": "CHECK_R",
    "frequency_history": "CHECK_H",
}
STAFF_PERMISSION: Final = "PORTAL"
MATERIAL_BASE: Final = ("tenant", "environment", "payer", "product")
READINESS_ORDER: Final = ("documentation", "implemented", "scope_validated",
                          "clinic_entitlement", "clinic_enablement", "runtime_health")

CATALOG: Final[dict[str, dict[str, Any]]] = {
    "SIM.membership.v1": {"answers": ["membership"], "partial": [], "granularity": "coverage",
                          "effect": "inquiry", "execution_mode": "automatic",
                          "required_inputs": ["member", "coverage"]},
    "SIM.generic_elig.v1": {"answers": ["membership"], "partial": ["service_benefit"],
                            "granularity": "category", "effect": "inquiry",
                            "execution_mode": "automatic", "required_inputs": ["member"]},
    "SIM.benefit.v1": {"answers": ["service_benefit"], "partial": [],
                       "granularity": "category", "effect": "inquiry",
                       "execution_mode": "automatic",
                       "required_inputs": ["member", "category"]},
    "SIM.benefit_proc.v1": {"answers": ["service_benefit"], "partial": [],
                            "granularity": "procedure", "effect": "inquiry",
                            "execution_mode": "automatic",
                            "required_inputs": ["member", "procedure_code"]},
    "SIM.network.v1": {"answers": ["network_participation"], "partial": [],
                       "granularity": "provider+site", "effect": "inquiry",
                       "execution_mode": "automatic",
                       "required_inputs": ["member", "provider", "site"]},
    "SIM.auth_req.v1": {"answers": ["auth_requirement"], "partial": [],
                        "granularity": "procedure", "effect": "inquiry",
                        "execution_mode": "automatic",
                        "required_inputs": ["member", "procedure_code"]},
    "SIM.auth_status.v1": {"answers": ["auth_on_file", "auth_status"], "partial": [],
                           "granularity": "procedure", "effect": "inquiry",
                           "execution_mode": "automatic",
                           "required_inputs": ["member", "auth_ref"]},
    "SIM.auth_submit.v1": {"answers": ["auth_submission"], "partial": [],
                           "granularity": "procedure", "effect": "submission",
                           "execution_mode": "automatic", "required_inputs": ["member"]},
    "SIM.portal_a.v1": {"answers": ["membership", "service_benefit",
                                    "network_participation", "auth_requirement"],
                        "partial": [], "granularity": "coverage", "effect": "staff_assisted",
                        "execution_mode": "staff_assisted", "required_inputs": ["member"],
                        "scope": {"payers": ["PAYER_A"], "products": ["PROD_A", "PROD_B"],
                                  "delegate": None}},
    "SIM.deleg_x_auth.v1": {"answers": ["auth_requirement"], "partial": [],
                            "granularity": "procedure", "effect": "inquiry",
                            "execution_mode": "automatic",
                            "required_inputs": ["member", "procedure_code"],
                            "scope": {"payers": ["PAYER_A"], "delegate": "DELEG_X",
                                      "products": {"explicit_all": {"basis": "BASIS-DX"}}}},
}


def classify_effect(operation: dict[str, Any]) -> str:
    """Business effect from the catalog, independent of the HTTP method (AT-60)."""
    entry = CATALOG.get(str(operation.get("operation_ref")))
    return "unknown" if entry is None else str(entry["effect"])


def connection_test(operation_ref: str) -> dict[str, str]:
    """CFG-14: no approved safe probe exists in D2; a diagnostic never creates evidence."""
    return {"status": "unavailable", "reason": "no_approved_safe_probe"}
