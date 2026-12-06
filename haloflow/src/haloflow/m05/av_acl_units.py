"""HX1: D3c-2 helper EXECUTE closure, t219. SYNTHETIC ONLY.

Composed only behind `include_hx1` (on `include_d3c3`). Governing: HX1 package v1r1
(`claude_hx1-helper-execute-closure-package-v1r1-2026-12-05.md`, Codex ALIGN for CP0
20261206T033712Z, `codex_hx1-helper-execute-closure-v1r1-review.md`).

At t218 fifteen SECURITY INVOKER helpers created by the D3c-2 units (t209, t215) are executable
by `haloflow_runtime` only through their PUBLIC EXECUTE entry. Every legitimate caller is a
SECURITY DEFINER gateway running as the M05 owner, so t219 revokes PUBLIC and re-asserts the
owner's EXECUTE. No earlier unit is edited; bodies are unchanged; no explicit grant is removed.

CP0 (RED, accepted at 9f3e960) registered a no-op step; CP1 (GREEN) applies the closure.
"""

from __future__ import annotations

import re
from types import MappingProxyType
from typing import Final

from haloflow.m01.provisioning.installed_state import InstalledStateProfile
from haloflow.m01.provisioning.units import UnitDefinitions
from haloflow.m05.av_emr_units import D3C3_TARGET as BASELINE_TARGET

MIGRATION_ID: Final = "t219_m05_av_helper_acl_closure"
HX1_TARGET: Final = 219

# The fifteen closed helpers (identity argument types), exactly the captured t218 PUBLIC-only set.
CLOSED_HELPERS: Final[tuple[str, ...]] = (
    "av_candidate_project(jsonb)",
    "av_candidate_shape_ok(jsonb)",
    "av_claim_row(uuid, integer, uuid, jsonb)",
    "av_doc_history(uuid, integer, text, text, text, text, integer, uuid, timestamptz)",
    "av_doc_id(text, text)",
    "av_doc_refresh(uuid, integer, timestamptz)",
    "av_doc_text_canon(text)",
    "av_extract_questions(uuid)",
    "av_proj_invalid(jsonb)",
    "av_proj_locator(jsonb)",
    "av_proj_scope(jsonb, boolean)",
    "av_proj_text(jsonb, text)",
    "av_project_work(uuid, timestamptz)",
    "av_staff_documents(uuid, text)",
    "m05_av_test_extract_fault(text)",
)

_SIGNATURES: Final = ", ".join("{schema}." + sig for sig in CLOSED_HELPERS)

# CP1 (GREEN): the fifteen exact signatures lose PUBLIC; the M05 owner's EXECUTE is re-asserted
# (idempotent). The migrator, as function owner, keeps its implicit and explicit EXECUTE; no
# runtime grant is added and no other function's ACL is touched.
T219_SQL: Final = (
    "-- t219:step:grants\n"
    f"REVOKE ALL ON FUNCTION {_SIGNATURES} FROM PUBLIC;\n"
    f"GRANT EXECUTE ON FUNCTION {_SIGNATURES} TO haloflow_m05_owner;\n")

assert not re.search(r"__[A-Z_]+__", T219_SQL)

HX1_TENANT_MIGRATIONS: Final[UnitDefinitions] = MappingProxyType({MIGRATION_ID: T219_SQL})
# No gateway: the unit is migrator SQL only, so it declares no installed-state profile.
HX1_INSTALLED_STATE_PROFILES: Final[MappingProxyType[str, InstalledStateProfile]] = \
    MappingProxyType({})
assert len(HX1_TENANT_MIGRATIONS) == HX1_TARGET - BASELINE_TARGET

__all__ = ["CLOSED_HELPERS", "HX1_INSTALLED_STATE_PROFILES", "HX1_TARGET",
           "HX1_TENANT_MIGRATIONS", "MIGRATION_ID", "T219_SQL"]
