"""Runtime seal scope of a synthetic install (Option B B3a, v1r1 D1.1-D1.4). SYNTHETIC ONLY.

Every table of the owned view belongs to exactly one of two explicit, disjoint inventories
(names `shared.<t>` / `{tenant}.<t>`):

- `RUNTIME_MUTABLE_TABLES`: row contents may change after the first runtime start, because a
  path the synthetic runtime COMPOSES writes them (Codex Q4 / Q-T2: classified by reachable
  composed write paths, then validated on a real B2 install: SC1). Their catalog definitions
  (columns, constraints, indexes, policies, grants) stay sealed.
- `INSTALL_SEALED_TABLES`: everything else, including every `shared.*` table (Q-T1:
  `shared.isolation_alerts` is sealed, so an alert makes the next start refuse), the
  `m01_staff*` tables, `m05_activation_records` and `m05_reminder_settings` (no staff-admin,
  activation or settings path is composed).

`sealed_digest(capture)` and `reduced_baseline(state)` are PURE (no database): the reduced
baseline is a projection of the state file's stored B2 seal and the pinned
`installed_profile.SEALED_READY_DIGEST`, never of the live database (mutant 11, U5).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any, Final

RUNTIME_MUTABLE_TABLES: Final = frozenset({
    "{tenant}.event_handoff_outbox", "{tenant}.m05_appointment_profile",
    "{tenant}.m05_appointments", "{tenant}.m05_contact_state",
    "{tenant}.m05_followup_actions", "{tenant}.m05_followup_history",
    "{tenant}.m05_followup_items", "{tenant}.m05_followup_notes",
    "{tenant}.m05_inbound_replies", "{tenant}.m05_outbound_ops",
    "{tenant}.m05_outbound_render_inputs", "{tenant}.m05_outbound_schedule",
    "{tenant}.m05_outbound_send_tickets", "{tenant}.m05_patient_contacts",
    "{tenant}.m05_reminder_windows", "{tenant}.m05_writeback_baselines",
    "{tenant}.m05_writeback_ops", "{tenant}.m05_writeback_permits",
    "{tenant}.patient_event_links", "{tenant}.patient_events",
})

INSTALL_SEALED_TABLES: Final = frozenset({
    "shared.access_audit_log", "shared.isolation_alerts", "shared.schema_migrations",
    "shared.staff_identity_anchor", "shared.staff_identity_bindings",
    "shared.staff_identity_log", "shared.staff_sessions", "shared.support_access_grants",
    "shared.support_operator_logins", "shared.tenant_auth_settings",
    "shared.tenant_auth_settings_log", "shared.tenant_state_history", "shared.tenants",
    "{tenant}.access_audit_outbox", "{tenant}.event_contracts", "{tenant}.event_types",
    "{tenant}.m01_staff", "{tenant}.m01_staff_action_keys", "{tenant}.m01_staff_admin_log",
    "{tenant}.m01_staff_bootstrap_keys", "{tenant}.m01_staff_bootstrap_log",
    "{tenant}.m01_staff_followup_access", "{tenant}.m01_staff_role_guard",
    "{tenant}.m01_staff_roles", "{tenant}.m02_envelope_path_allowlist",
    "{tenant}.m02_link_resolvers", "{tenant}.m05_activation_records",
    "{tenant}.m05_intake_map", "{tenant}.m05_intake_workloads",
    "{tenant}.m05_outcome_codes", "{tenant}.m05_reminder_settings",
    "{tenant}.operation_registry", "{tenant}.ref_action_families",
    "{tenant}.ref_event_levels", "{tenant}.ref_event_statuses",
})

# Eligibility E4 (eligibility install profile only; a default install has none of these
# tables). Runtime-mutable: the tables the composed eligibility scheduler and the E3b staff
# actions write. Sealed: the eligibility settings, the priority payers and the E3b reference
# tables (no settings or reference write path is composed).
EL_RUNTIME_MUTABLE_TABLES: Final = frozenset({
    "{tenant}.m05_el_appointments", "{tenant}.m05_el_attempts", "{tenant}.m05_el_case_events",
    "{tenant}.m05_el_case_notes", "{tenant}.m05_el_cases", "{tenant}.m05_el_counts",
    "{tenant}.m05_el_coverage", "{tenant}.m05_el_late_answers", "{tenant}.m05_el_triggers",
    "{tenant}.m05_el_verifications", "{tenant}.m05_contact_entries",
    "{tenant}.m05_el_doc_ops",                     # E5: the documentation ops
})
# Eligibility E5: the SIMULATED chart store (schema `sim_chart`, eligibility profile only;
# outside the shared / tenant inventories). Written by the composed doc service at runtime.
SIM_CHART_RUNTIME_MUTABLE_TABLES: Final = frozenset({"sim_chart.permits", "sim_chart.entries"})
EL_INSTALL_SEALED_TABLES: Final = frozenset({
    "{tenant}.m05_el_settings", "{tenant}.m05_el_priority_payers",
    "{tenant}.m05_contact_codes", "{tenant}.m05_outcome_kinds",
})

# FX-IN FX3a (fax profile only): the receipt path the fax app composes writes the fax, its
# sorting item, its history and (FR-7) discrepancies. Lines and the ingress workload are
# written only by the installer; queues, rules and the settings audit only by the support
# settings gateway, which FX3a does not compose, so they stay sealed.
FX_RUNTIME_MUTABLE_TABLES: Final = frozenset({
    "{tenant}.m05_fx_faxes", "{tenant}.m05_fx_sorting", "{tenant}.m05_fx_history",
    "{tenant}.m05_fx_discrepancies",
})
FX_INSTALL_SEALED_TABLES: Final = frozenset({
    "{tenant}.m05_fx_workloads", "{tenant}.m05_fx_queues", "{tenant}.m05_fx_lines",
    "{tenant}.m05_fx_rules", "{tenant}.m05_fx_settings_audit",
    "{tenant}.m05_fx_senders",  # FX4: written only by the support sender gateway (t147)
})

# VB1 CP7b (voice profile only; design v1r4 section 7). Classified by the composed write paths
# of the voice runtime (the VB1 request service, R, the sweeps and LP through CatalogGateways,
# and the start/stop credential rotation and revocation):
# - runtime-mutable: sessions, offers, operations, items and late observations (the VB1
#   gateways), and the m05_vb_integrations ROW contents: each start retires the line's valid
#   rows and inserts one (credential_id, token_sha256, line_ids, valid_from, created_at,
#   replaces_credential_id), each stop sets valid_until. Before the first start the full seal
#   binds them (an extra credential row diverges); the definition stays sealed always.
# - install-sealed: the clinic binding and the line (written only by the installer), and the
#   test-hook table (no synthetic writer).
# D3a..D3c3 (`m05_av_*`): no AV service is composed by any synthetic runtime, so every AV table
# is install-sealed (its sequences keep their installed values). HX1 creates no table.
VB_RUNTIME_MUTABLE_TABLES: Final = frozenset({
    "{tenant}.m05_vb_call_sessions", "{tenant}.m05_vb_offers", "{tenant}.m05_vb_operations",
    "{tenant}.m05_vb_items", "{tenant}.m05_vb_late_observations",
    "{tenant}.m05_vb_integrations",
})
# vbc G-WIRE/G-OPS P9 (plan v1r3 3.1): the four connected-booking tables (t239) are written by the
# vbc gateways at runtime, so their ROW contents are runtime-mutable. Their definitions, the t253
# trigger and every vbc function stay sealed (`sealed_view` keeps the catalogue entries).
VBC_RUNTIME_MUTABLE_TABLES: Final = frozenset({
    "{tenant}.m05_vbc_calls", "{tenant}.m05_vbc_tool_calls", "{tenant}.m05_vbc_offer_choices",
    "{tenant}.m05_vbc_reconciliations",
})
# B11 FB-A (contract v1r4 section 6): the two feedback tables (t255) are written by
# `m05_fb_submit_v1` at runtime, so their ROW contents are runtime-mutable. Their definitions,
# the deferred event trigger and every FB function stay sealed.
FB_RUNTIME_MUTABLE_TABLES: Final = frozenset({
    "{tenant}.m05_fb_feedback", "{tenant}.m05_fb_events",
})
VB_INSTALL_SEALED_TABLES: Final = frozenset({
    "{tenant}.m05_vb_clinic_bindings", "{tenant}.m05_vb_lines", "{tenant}.m05_vb_test_hooks",
})
D3_INSTALL_SEALED_TABLES: Final = frozenset("{tenant}." + t for t in (
    "m05_av_adapters", "m05_av_alerts", "m05_av_assessments", "m05_av_attempts",
    "m05_av_audit", "m05_av_backfill_state", "m05_av_candidates", "m05_av_capture_fields",
    "m05_av_catalog_answers", "m05_av_catalog_inputs", "m05_av_connection_issues",
    "m05_av_contacts", "m05_av_contexts", "m05_av_current", "m05_av_dispositions",
    "m05_av_document_review_history", "m05_av_document_review_idem",
    "m05_av_document_targets", "m05_av_documents", "m05_av_emr_attempts",
    "m05_av_emr_connectors", "m05_av_emr_declarations", "m05_av_emr_fields",
    "m05_av_emr_identity", "m05_av_emr_imports", "m05_av_emr_intake", "m05_av_emr_orders",
    "m05_av_evidence", "m05_av_evidence_contracts", "m05_av_extract_attempts",
    "m05_av_extract_authority", "m05_av_extract_idempotency", "m05_av_extract_tables",
    "m05_av_extract_test_hooks", "m05_av_findings", "m05_av_inconclusive", "m05_av_intake",
    "m05_av_item_transitions", "m05_av_obligations", "m05_av_restrictions",
    "m05_av_retry_budget", "m05_av_route_blocks", "m05_av_settings",
    "m05_av_staff_idempotency", "m05_av_staff_text", "m05_av_staff_work",
    "m05_av_test_counters", "m05_av_test_hooks", "m05_av_test_injected_work",
    "m05_av_work_state"))

# The token `view.capture` substitutes for the tenant schema in normalised names.
SCHEMA_TOKEN: Final = "<SCHEMA>"


def generic_table(name: str, schema: str | None = None) -> str:
    """`<schema>.<t>` / `<SCHEMA>.<t>` / `{tenant}.<t>` / `shared.<t>` -> inventory form."""

    nsp, _, rel = name.partition(".")
    if nsp in (SCHEMA_TOKEN, "{tenant}") or (schema is not None and nsp == schema):
        return "{tenant}." + rel
    return name


def is_runtime_mutable(name: str, schema: str | None = None) -> bool:
    table = generic_table(name, schema)
    return (table in RUNTIME_MUTABLE_TABLES or table in EL_RUNTIME_MUTABLE_TABLES
            or table in SIM_CHART_RUNTIME_MUTABLE_TABLES or table in FX_RUNTIME_MUTABLE_TABLES
            or table in VB_RUNTIME_MUTABLE_TABLES or table in VBC_RUNTIME_MUTABLE_TABLES
            or table in FB_RUNTIME_MUTABLE_TABLES)


def sealed_view(normalised: Mapping[str, Any]) -> dict[str, Any]:
    """The normalised owned view minus the ROW CONTENT keys (`rows:<table>`) of the
    runtime-mutable tables. Their catalog entries (relations, columns, constraints, indexes,
    triggers, policies, sequence definitions and ownership) are kept."""

    return {k: v for k, v in normalised.items()
            if not (k.startswith("rows:") and is_runtime_mutable(k[len("rows:"):]))}


def sealed_digest(capture: Any) -> str:
    """sha256 of the sort_keys JSON of `sealed_view(capture.normalised)` (the encoding of the
    B2 profile digest). `SEALED_READY_DIGEST` is this value at the ready point."""

    return hashlib.sha256(json.dumps(sealed_view(capture.normalised),
                                     sort_keys=True).encode()).hexdigest()


def reduced_baseline(state: Mapping[str, Any]) -> dict[str, Any]:
    """Pure projection of the stored B2 seal (`state["seal"]`): the same-install values of
    the sealed tables only. Drops ONLY the `nondet` entries of runtime-mutable tables;
    identities and ledger are kept unchanged."""

    seal = state["seal"]
    return {"nondet": {table: rows for table, rows in seal["nondet"].items()
                       if not is_runtime_mutable(table)},
            "identities": seal["identities"], "ledger": seal["ledger"]}
