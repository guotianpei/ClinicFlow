"""HX1 (D3c-2 helper EXECUTE closure, t219) test support. Synthetic only.

Governing: HX1 package v1r1 (`claude_hx1-helper-execute-closure-package-v1r1-2026-12-05.md`,
126edd40) with Codex's ALIGN for CP0 (`codex_hx1-helper-execute-closure-v1r1-review.md`,
48d7c517). Interface pinned here (implementation follows the red gate):

Composition: `build_synthetic_registry(..., include_d3c3=True, include_hx1=True)` targets 219;
`include_hx1` defaults to False (every existing D3c fixture keeps t218) and raises ValueError
without `include_d3c3`. Unit `t219_m05_av_helper_acl_closure` in `haloflow.m05.av_acl_units`
(`HX1_TENANT_MIGRATIONS`, `HX1_INSTALLED_STATE_PROFILES`); the catalogue is unchanged.

`HX1Install` OWNS its provisioning (Codex CP0 check 1): `require()` provisions with
`hx1_registry()` and asserts target 219, then applies the original D3c-3 test-profile sequence
unchanged. `t219_install` asserts the recorded tenant version and the runtime target before and
after each row (the `d3c3_retained.t218_install` pattern). No module global of another support
file is patched.
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Final

import d3a_support as d
import d3c3_support as z
import m02_support
import psycopg
import sa_support as sa
from psycopg import sql

HX1_TARGET: Final = 219
OWNER: Final = "haloflow_m05_owner"

# --- the closure set (independent copy of package v1r1 section 1) ------------------------------

# (proname, identity arguments as pg_get_function_identity_arguments prints them, arg types)
CLOSED: Final[tuple[tuple[str, str, tuple[str, ...]], ...]] = (
    ("av_candidate_project", "p jsonb", ("jsonb",)),
    ("av_candidate_shape_ok", "p jsonb", ("jsonb",)),
    ("av_claim_row", "p_doc uuid, p_ver integer, p_claim uuid, p_targets jsonb",
     ("uuid", "integer", "uuid", "jsonb")),
    ("av_doc_history", "p_doc uuid, p_ver integer, p_key text, p_action text, p_outcome text,"
     " p_actor text, p_rev integer, p_claim uuid, p_now timestamp with time zone",
     ("uuid", "integer", "text", "text", "text", "text", "integer", "uuid",
      "timestamp with time zone")),
    ("av_doc_id", "p_class text, p_source_id text", ("text", "text")),
    ("av_doc_refresh", "p_doc uuid, p_ver integer, p_now timestamp with time zone",
     ("uuid", "integer", "timestamp with time zone")),
    ("av_doc_text_canon", "p text", ("text",)),
    ("av_extract_questions", "p_ref uuid", ("uuid",)),
    ("av_proj_invalid", "p jsonb", ("jsonb",)),
    ("av_proj_locator", "p jsonb", ("jsonb",)),
    ("av_proj_scope", "p jsonb, p_invalid boolean", ("jsonb", "boolean")),
    ("av_proj_text", "p jsonb, p_re text", ("jsonb", "text")),
    ("av_project_work", "p_ref uuid, p_now timestamp with time zone",
     ("uuid", "timestamp with time zone")),
    ("av_staff_documents", "p_ref uuid, p_qkey text", ("uuid", "text")),
    ("m05_av_test_extract_fault", "p_fault text", ("text",)),
)
CLOSED_15: Final = frozenset((name, args) for name, args, _types in CLOSED)
assert len(CLOSED_15) == 15

# Same-named functions that are NOT closure targets (their privilege must not change).
OTHER_OVERLOADS: Final = (("av_doc_history", "uuid"),)

_DEFAULTS: Final[dict[str, Any]] = {
    "jsonb": "{}", "integer": 1, "text": "hx1-x", "boolean": False,
    "timestamp with time zone": "2027-01-01T00:00:00Z"}
_OVERRIDES: Final[dict[tuple[str, int], Any]] = {
    ("av_doc_id", 0): "payer_letter", ("m05_av_test_extract_fault", 0): "none",
    ("av_claim_row", 3): "[]", ("av_proj_scope", 0): "[]", ("av_proj_text", 0): '"hx1-x"'}


def arguments(name: str, types: tuple[str, ...]) -> tuple[Any, ...]:
    """Fixed synthetic argument values, one per declared type (package v1r1 section 5.1)."""
    out: list[Any] = []
    for i, t in enumerate(types):
        if (name, i) in _OVERRIDES:
            out.append(_OVERRIDES[(name, i)])
        elif t == "uuid":
            out.append(f"00000000-0000-4000-8000-{i + 1:012d}")
        else:
            out.append(_DEFAULTS[t])
    return tuple(out)


def call_statement(schema: str, name: str, types: tuple[str, ...]) -> sql.Composed:
    """`SELECT <schema>.<name>(%s::<t1>, ...)`: every argument cast to its exact declared type,
    so resolution has an exact-match candidate and no coercion path (types are constants)."""
    casts = sql.SQL(", ").join(sql.SQL("%s::" + t) for t in types)
    return sql.SQL("SELECT {}.{}(").format(sql.Identifier(schema), sql.Identifier(name)) + casts \
        + sql.SQL(")")


def regprocedure(inst: Any, name: str, types: tuple[str, ...]) -> int | None:
    (row,) = d.q(inst, "SELECT to_regprocedure(%s)::oid",
                 (f"{inst.schema}.{name}({', '.join(types)})",))
    return None if row[0] is None else int(row[0])


def call_as(inst: Any, role: str, name: str, types: tuple[str, ...]) -> dict[str, Any]:
    """One call of the exact signature as `role`, in a transaction that is ALWAYS rolled back
    (success or error). Returns the outcome; SQLSTATE and the primary message are separate."""
    login = inst.ids.logins[sa.RUNTIME] if role == sa.RUNTIME else inst.ids.admin
    statement = call_statement(inst.schema, name, types)
    values = arguments(name, types)
    with psycopg.connect(login, autocommit=True) as conn:
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
        try:
            with conn.transaction(force_rollback=True):
                conn.execute("SELECT set_config('app.tenant_id', %s, true)", (inst.tenant_id,))
                row = conn.execute(statement, values).fetchone()
            value = None if row is None else row[0]
            return {"outcome": "success", "value": value if isinstance(value, str | int | bool)
                    or value is None else json.dumps(value, sort_keys=True, default=str)}
        except psycopg.Error as error:
            return {"outcome": "error", "sqlstate": error.sqlstate,
                    "message": error.diag.message_primary}


def denial_message(name: str) -> str:
    return f"permission denied for function {name}"


def is_function_denial(outcome: dict[str, Any], name: str) -> bool:
    return (outcome.get("outcome") == "error" and outcome.get("sqlstate") == "42501"
            and outcome.get("message") == denial_message(name))


# --- catalogue observations --------------------------------------------------------------------


def function_acl(inst: Any, oid: int) -> str | None:
    (row,) = d.q(inst, "SELECT proacl::text FROM pg_proc WHERE oid = %s", (oid,))
    return None if row[0] is None else str(row[0])


def privilege(inst: Any, role: str, oid: int) -> bool:
    (row,) = d.q(inst, "SELECT has_function_privilege(%s, %s::oid, 'EXECUTE')", (role, oid))
    return bool(row[0])


def runtime_execute_set(inst: Any) -> set[tuple[str, str]]:
    """(proname, identity args) of EVERY function in the tenant schema runtime can execute."""
    rows = d.q(inst, "SELECT p.proname, pg_get_function_identity_arguments(p.oid) FROM pg_proc p"
               " JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = %s AND"
               " has_function_privilege('haloflow_runtime', p.oid, 'EXECUTE')", (inst.schema,))
    return {(str(r[0]), str(r[1])) for r in rows}


def public_or_null(inst: Any) -> set[tuple[str, str]]:
    """Functions in the tenant schema with a NULL proacl or an explicit PUBLIC EXECUTE entry."""
    rows = d.q(inst, "SELECT p.proname, pg_get_function_identity_arguments(p.oid) FROM pg_proc p"
               " JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = %s AND"
               " (p.proacl IS NULL OR EXISTS (SELECT 1 FROM aclexplode(p.proacl) AS a"
               " WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE'))", (inst.schema,))
    return {(str(r[0]), str(r[1])) for r in rows}


def acl_rows(inst: Any) -> set[tuple[str, str, str | None, bool]]:
    """(name, identity args, proacl, prosecdef) of every function in the tenant schema."""
    rows = d.q(inst, "SELECT p.proname, pg_get_function_identity_arguments(p.oid),"
               " p.proacl::text, p.prosecdef FROM pg_proc p JOIN pg_namespace n"
               " ON n.oid = p.pronamespace WHERE n.nspname = %s", (inst.schema,))
    return {(str(r[0]), str(r[1]), None if r[2] is None else str(r[2]), bool(r[3]))
            for r in rows}


def observe(inst: Any) -> dict[str, Any]:
    """Every closure identity's oid, ACL, effective privileges and actual runtime call outcome
    on one install. Never raises on a per-function observation (all 15 are always recorded)."""
    out: dict[str, Any] = {}
    for name, args, types in CLOSED:
        oid = regprocedure(inst, name, types)
        entry: dict[str, Any] = {"identity": f"{name}({args})", "types": list(types),
                                 "oid": oid}
        if oid is not None:
            (ident,) = d.q(inst, "SELECT pg_get_function_identity_arguments(%s::oid)", (oid,))
            entry.update(identity_args=str(ident[0]), proacl=function_acl(inst, oid),
                         runtime_privilege=privilege(inst, sa.RUNTIME, oid),
                         owner_privilege=privilege(inst, OWNER, oid))
        entry["arity_conflicts"] = [str(r[0]) for r in d.q(
            inst, "SELECT pg_get_function_identity_arguments(p.oid) FROM pg_proc p JOIN"
            " pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = %s AND p.proname = %s"
            " AND p.pronargs = %s AND (%s::oid IS NULL OR p.oid <> %s::oid)",
            (inst.schema, name, len(types), oid, oid))]
        entry["runtime_call"] = call_as(inst, sa.RUNTIME, name, types)
        out[name] = entry
    overloads = {}
    for name, types_text in OTHER_OVERLOADS:
        (row,) = d.q(inst, "SELECT to_regprocedure(%s)::oid",
                     (f"{inst.schema}.{name}({types_text})",))
        oid = None if row[0] is None else int(row[0])
        overloads[f"{name}({types_text})"] = None if oid is None else {
            "proacl": function_acl(inst, oid),
            "runtime_privilege": privilege(inst, sa.RUNTIME, oid)}
    return {"functions": out, "other_overloads": overloads}


def write_evidence(fallback_dir: Path, document: dict[str, Any]) -> Path:
    """`hx1_acl_evidence.json` in $HX1_EVIDENCE_DIR (packets set it) or the pytest temp dir.
    A write failure when the variable is set fails the caller."""
    target = Path(os.environ.get("HX1_EVIDENCE_DIR") or fallback_dir)
    path = target / "hx1_acl_evidence.json"
    path.write_text(json.dumps(document, indent=1, sort_keys=True, default=str) + "\n")
    return path


# --- the reviewed intended runtime surface (package v1r1 section 2; Codex ALIGN 42ae3c47) --------
# value: (family / defining units, tag). `intended` = mapped to an approved gateway contract;
# `pending_surface_review:SF-n` = preserved by HX1 but NOT independently approved (HX2 scope).
# m05_av_publish_v2: D3c-1 t193 (`av_staff_units.py:2485`), PUBLISH_V2_KEY, called by
# AppointmentVerificationPublisher._pass, pinned by G05f NEW_GATEWAYS (Codex-verified mapping).

HX1_INTENDED: Final[dict[tuple[str, str], tuple[str, str]]] = {
    ('m01_staff_admin_v2', 'p_command jsonb'): ('m01-staff t024-t029 (production)', 'intended'),
    ('m01_staff_display', 'p_query jsonb'): ('m01-staff t024-t029 (production)', 'intended'),
    ('m01_staff_followup_reader', 'p_staff_id uuid'): ('m01-staff t024-t029 (production)',
                                                       'intended'),
    ('m01_staff_self_standing', 'p_attribution jsonb'): ('m01-staff t024-t029 (production)',
                                                         'intended'),
    ('m02_append_observation', 'p_command jsonb'): ('m02 t003/t009 (production)', 'intended'),
    ('m02_lock_operation', 'p_operation_id uuid'): ('m02 t003/t009 (production)', 'intended'),
    ('m05_activation_probe', ''): ('S-C t046', 'intended'),
    ('m05_apply_action_v5', 'p_command jsonb'): ('D3c-1 t205-t207', 'intended'),
    ('m05_av_acknowledge', 'p_command jsonb'): ('D3b t175-t190', 'pending_surface_review:SF-2'),
    ('m05_av_advise', 'p_command jsonb'): ('D3a t155-t171', 'intended'),
    ('m05_av_authorize', 'p_command jsonb'): ('D3a t155-t171', 'pending_surface_review:SF-2'),
    ('m05_av_authorize_send', 'p_command jsonb'): ('D3b t175-t190',
                                                   'pending_surface_review:SF-2'),
    ('m05_av_authorize_send_v2', 'p_command jsonb'): ('D3b t175-t190', 'intended'),
    ('m05_av_backfill', 'p_command jsonb'): ('D3a t155-t171', 'pending_surface_review:SF-2'),
    ('m05_av_begin_reconcile', 'p_command jsonb'): ('D3b t175-t190', 'intended'),
    ('m05_av_claim', 'p_command jsonb'): ('D3a t155-t171', 'pending_surface_review:SF-2'),
    ('m05_av_claim_v2', 'p_command jsonb'): ('D3b t175-t190', 'pending_surface_review:SF-2'),
    ('m05_av_claim_v3', 'p_command jsonb'): ('D3b t175-t190', 'intended'),
    ('m05_av_complete', 'p_command jsonb'): ('D3a t155-t171', 'pending_surface_review:SF-2'),
    ('m05_av_context_sync', 'p_command jsonb'): ('D3a t155-t171', 'intended'),
    ('m05_av_document_ingest', 'p_command jsonb'): ('D3c-2 t210-t214',
                                                    'pending_surface_review:SF-2'),
    ('m05_av_document_review', 'p_command jsonb'): ('D3c-2 t210-t214',
                                                    'pending_surface_review:SF-2'),
    ('m05_av_documents_read', 'p_command jsonb'): ('D3c-2 t210-t214',
                                                   'pending_surface_review:SF-2'),
    ('m05_av_emr_import', 'p_command jsonb'): ('D3c-3 t217', 'intended'),
    ('m05_av_evidence_append', 'p_command jsonb'): ('D3a t155-t171',
                                                    'pending_surface_review:SF-2'),
    ('m05_av_extract_claim', 'p_command jsonb'): ('D3c-2 t210-t214', 'intended'),
    ('m05_av_extract_settle', 'p_command jsonb'): ('D3c-2 t210-t214', 'intended'),
    ('m05_av_fail', 'p_command jsonb'): ('D3b t175-t190', 'pending_surface_review:SF-2'),
    ('m05_av_fail_not_sent', 'p_command jsonb'): ('D3a t155-t171', 'intended'),
    ('m05_av_fail_v2', 'p_command jsonb'): ('D3b t175-t190', 'intended'),
    ('m05_av_indicator', 'p_command jsonb'): ('D3c-1 t193-t198', 'intended'),
    ('m05_av_inputs', 'p_command jsonb'): ('D3a t155-t171', 'intended'),
    ('m05_av_packet', 'p_command jsonb'): ('D3c-1 t193-t198', 'intended'),
    ('m05_av_publish', 'p_command jsonb'): ('D3a t155-t171', 'intended'),
    ('m05_av_publish_v2', 'p_command jsonb'): ('D3c-1 t193 (av_worker publisher)', 'intended'),
    ('m05_av_questions', 'p_command jsonb'): ('D3a t155-t171', 'pending_surface_review:SF-2'),
    ('m05_av_receive', 'p_command jsonb'): ('D3b t175-t190', 'pending_surface_review:SF-2'),
    ('m05_av_receive_v2', 'p_command jsonb'): ('D3b t175-t190', 'intended'),
    ('m05_av_reconciled', 'p_command jsonb'): ('D3b t175-t190', 'pending_surface_review:SF-2'),
    ('m05_av_reconciled_v2', 'p_command jsonb'): ('D3b t175-t190', 'intended'),
    ('m05_av_restrict', 'p_command jsonb'): ('D3a t155-t171', 'pending_surface_review:SF-2'),
    ('m05_av_resume', 'p_command jsonb'): ('D3b t175-t190', 'pending_surface_review:SF-2'),
    ('m05_av_review_tick', 'p_command jsonb'): ('D3c-1 t193-t198', 'intended'),
    ('m05_av_services_put', 'p_command jsonb'): ('D3a t155-t171', 'intended'),
    ('m05_av_snapshot', 'p_command jsonb'): ('D3a t155-t171', 'intended'),
    ('m05_av_staff_apply', 'p_command jsonb'): ('D3c-1 t193-t198', 'intended'),
    ('m05_av_staff_prepare', 'p_command jsonb'): ('D3c-1 t193-t198', 'intended'),
    ('m05_av_take_over', 'p_command jsonb'): ('D3a t155-t171', 'intended'),
    ('m05_close_window', 'p_command jsonb'): ('S-A intake t039/t041', 'intended'),
    ('m05_create_item_v2', 'p_command jsonb'): ('S-I writeback t080-t094', 'intended'),
    ('m05_create_item_v3', 'p_command jsonb'): ('E3a t119', 'intended'),
    ('m05_create_item_v4', 'p_command jsonb'): ('D3c-1 t194', 'intended'),
    ('m05_directory_v4', 'p_command jsonb'): ('E1 t103/t104', 'intended'),
    ('m05_due_windows', 'p_command jsonb'): ('S-B t045', 'intended'),
    ('m05_el_apply', 'p_command jsonb'): ('E3a t120/t121', 'intended'),
    ('m05_el_case_view', 'p_item_id uuid'): ('E3a t120/t121', 'intended'),
    ('m05_el_claim', 'p_command jsonb'): ('E2 t111-t117', 'intended'),
    ('m05_el_contact_history', 'p_item_id uuid'): ('E4 t127', 'intended'),
    ('m05_el_dispatch', 'p_command jsonb'): ('E2 t111-t117', 'intended'),
    ('m05_el_dispatch_v2', 'p_command jsonb'): ('D3a t169/t170', 'pending_surface_review:SF-1'),
    ('m05_el_doc_claim', 'p_command jsonb'): ('E5 t129-t135 (SF-3 historical)', 'intended'),
    ('m05_el_doc_enqueue', 'p_command jsonb'): ('E5 t129-t135 (SF-3 historical)', 'intended'),
    ('m05_el_doc_entry', 'p_command jsonb'): ('E5 t129-t135 (SF-3 historical)', 'intended'),
    ('m05_el_doc_item_state', 'p_command jsonb'): ('E5 t129-t135 (SF-3 historical)',
                                                   'intended'),
    ('m05_el_doc_manual', 'p_command jsonb'): ('E5 t129-t135 (SF-3 historical)', 'intended'),
    ('m05_el_doc_settle', 'p_command jsonb'): ('E5 t129-t135 (SF-3 historical)', 'intended'),
    ('m05_el_due', 'p_command jsonb'): ('E2 t111-t117', 'intended'),
    ('m05_el_due_v2', 'p_command jsonb'): ('D3a t169/t170', 'pending_surface_review:SF-1'),
    ('m05_el_expire', 'p_command jsonb'): ('E2 t111-t117', 'intended'),
    ('m05_el_record_answer', 'p_command jsonb'): ('E2 t111-t117', 'intended'),
    ('m05_el_settle', 'p_command jsonb'): ('E2 t111-t117', 'intended'),
    ('m05_el_tick', 'p_command jsonb'): ('E1 t103/t104', 'intended'),
    ('m05_el_timeout', 'p_command jsonb'): ('E2 t111-t117', 'intended'),
    ('m05_followup_reason', 'p_item_id uuid'): ('S-I writeback t080-t094', 'intended'),
    ('m05_get_history', 'p_item_id uuid'): ('m05-followup-read t017-t020 (production)',
                                            'intended'),
    ('m05_get_item', 'p_item_id uuid'): ('m05-followup-read t017-t020 (production)', 'intended'),
    ('m05_list_items', 'p_query jsonb'): ('m05-followup-read t017-t020 (production)',
                                          'intended'),
    ('m05_outbound_accepted_pending', 'p_command jsonb'): ('S-H3 t075', 'intended'),
    ('m05_outbound_claim_v2', 'p_command jsonb'): ('S-H2 reminder t066-t071', 'intended'),
    ('m05_outbound_consume', 'p_command jsonb'): ('S-H2 reminder t066-t071', 'intended'),
    ('m05_outbound_examine', 'p_command jsonb'): ('S-H2 reminder t066-t071', 'intended'),
    ('m05_outbound_expire', 'p_command jsonb'): ('S-H outbound t050-t056', 'intended'),
    ('m05_outbound_held', 'p_command jsonb'): ('S-H outbound t050-t056', 'intended'),
    ('m05_outbound_outcome', 'p_command jsonb'): ('S-H outbound t050-t056', 'intended'),
    ('m05_outbound_read_v2', 'p_command jsonb'): ('S-H2 reminder t066-t071', 'intended'),
    ('m05_outbound_ready', 'p_command jsonb'): ('S-H2 reminder t066-t071', 'intended'),
    ('m05_outbound_render_snapshot', 'p_command jsonb'): ('S-H2 reminder t066-t071', 'intended'),
    ('m05_prepare_action_v5', 'p_command jsonb'): ('D3c-1 t205-t207', 'intended'),
    ('m05_read_note', 'p_note_id uuid'): ('m05-followup-read t017-t020 (production)',
                                          'intended'),
    ('m05_register_dispatch', 'p_command jsonb'): ('S-A intake t039/t041', 'intended'),
    ('m05_register_inbound_v2', 'p_command jsonb'): ('S-H outbound t050-t056', 'intended'),
    ('m05_register_outbound', 'p_command jsonb'): ('S-H outbound t050-t056', 'intended'),
    ('m05_synthetic_display', 'p_item_id uuid'): ('B5 display t095-t097', 'intended'),
    ('m05_synthetic_scenario_claim', 'p_scenario text, p_refs jsonb'): ('B5 display t095-t097',
                                                                        'intended'),
    ('m05_synthetic_scenario_present', 'p_refs jsonb'): ('B5 display t095-t097', 'intended'),
    ('m05_writeback_capture_baseline', 'p_command jsonb'): ('S-I writeback t080-t094',
                                                            'intended'),
    ('m05_writeback_claim', 'p_command jsonb'): ('S-I writeback t080-t094', 'intended'),
    ('m05_writeback_claim_reconcile', 'p_command jsonb'): ('S-I writeback t080-t094',
                                                           'intended'),
    ('m05_writeback_create_settled_item', 'p_command jsonb'): ('S-I writeback t080-t094',
                                                               'intended'),
    ('m05_writeback_decide', 'p_command jsonb'): ('S-I writeback t080-t094', 'intended'),
    ('m05_writeback_discover', 'p_command jsonb'): ('S-I writeback t080-t094', 'intended'),
    ('m05_writeback_due', 'p_command jsonb'): ('S-I writeback t080-t094', 'intended'),
    ('m05_writeback_settle', 'p_command jsonb'): ('S-I writeback t080-t094', 'intended'),
    ('m05_writeback_spend', 'p_command jsonb'): ('S-I writeback t080-t094', 'intended'),
}
assert len(HX1_INTENDED) == 104
assert sum(tag.endswith("SF-1") for _f, tag in HX1_INTENDED.values()) == 2
assert sum(tag.endswith("SF-2") for _f, tag in HX1_INTENDED.values()) == 17
assert not (set(HX1_INTENDED) & CLOSED_15)


# --- composition and installs ------------------------------------------------------------------


def hx1_registry() -> Any:
    from haloflow.synthetic.composition import build_synthetic_registry

    return build_synthetic_registry(**z._flags(), include_d3c3=True,  # noqa: SLF001
                                    include_hx1=True)


def hx1_supported() -> frozenset[int]:
    return frozenset({int(hx1_registry().target_version)})


class HX1Install(z.D3C3Install):
    """A synthetic tenant PROVISIONED at the HX1 target (t219)."""

    @property
    def runtime_target(self) -> int:
        return int(hx1_registry().target_version)

    def runtime_registry(self) -> Any:
        return hx1_registry()

    def runtime_catalog(self) -> Any:
        return z.d3c3_catalog()

    def require(self) -> None:
        """`D3C3Install.require` with the HX1 registry; the test-profile sequence unchanged."""
        if not self._attempted:
            self._attempted = True
            try:
                import d3c_support as c
                import el2_support as e2
                import sh2_support as sh2
                import si_support as si
                from staff_support import staff_manifest

                from haloflow.m05.av_emr_units import D3C3_TEST_PROFILE_SQL
                from haloflow.m05.av_extract_units import D3C2_TEST_PROFILE_SQL
                from haloflow.m05.av_staff_units import D3C_TEST_PROFILE_SQL

                registry = hx1_registry()
                assert int(registry.target_version) == HX1_TARGET, registry.target_version
                m02_support.provision_sync(self.ids, registry, self.tenant,
                                           supported=frozenset({int(registry.target_version)}),
                                           manifest=staff_manifest())
                sa.admin(self, sa.SA_TEST_PROFILE_SQL.format(schema=self.schema))
                sa.admin(self, si.si_test_profile_sql().format(schema=self.schema))
                c.apply_e_chain_profiles(self)
                sa.admin(self, D3C_TEST_PROFILE_SQL.format(schema=self.schema))
                sa.admin(self, D3C2_TEST_PROFILE_SQL.format(schema=self.schema))
                sa.admin(self, D3C3_TEST_PROFILE_SQL.format(schema=self.schema))
                sh2.settings_raw(self, clinic_display_name=sh2.CLINIC, clinic_tz=e2.NY)
            except Exception as error:  # noqa: BLE001 - reported in each row's body
                self._error = error
        if self._error is not None:
            code = getattr(self._error, "reason_code", None)
            raise AssertionError(
                f"HX1 test installation failed: {type(self._error).__name__}"
                + (f" ({code})" if code else "")
            ) from self._error


def recorded_version(inst: Any) -> int:
    (row,) = d.q(inst, "SELECT schema_version FROM shared.tenants WHERE tenant_id = %s",
                 (inst.tenant_id,))
    return int(row[0])


def module_install(request: Any, ids: m02_support.Identities,
                   reset: Callable[[tuple[str, str]], None], label: str, *,
                   tenant_key: str | None = None) -> Iterator[HX1Install]:
    """`tenant_key` (optional) is the exact `tenant_for` key; by default the key is
    `<this module>:<label>` as every support module builds it."""
    tenant = m02_support.tenant_for(tenant_key or f"{request.module.__name__}:{label}")
    reset(tenant)
    try:
        yield HX1Install(ids, tenant)
    finally:
        reset(tenant)


def t219_install(request: Any, ids: m02_support.Identities,
                 reset: Callable[[tuple[str, str]], None], label: str, *,
                 tenant_key: str | None = None) -> Iterator[HX1Install]:
    """A provisioned t219 tenant; the recorded AND the runtime targets are asserted before the
    row runs and again after it. A row whose oracle pins its tenant identity (D3c-3 E08b pins
    the tenant id its obligation keys are computed from) is re-collected with the ORIGINAL
    module's `tenant_key`, so the same deterministic tenant is provisioned at t219."""
    for inst in module_install(request, ids, reset, label, tenant_key=tenant_key):
        inst.require()
        assert recorded_version(inst) == HX1_TARGET, recorded_version(inst)
        assert inst.runtime_target == HX1_TARGET
        assert int(inst.runtime_registry().target_version) == HX1_TARGET
        yield inst
        assert recorded_version(inst) == HX1_TARGET
        assert inst.runtime_target == HX1_TARGET


def upgrade_to_hx1(install: Any, from_target: int) -> None:
    """The M01 lifecycle upgrade <from_target> -> t219 (HX-T6)."""
    from staff_support import staff_manifest

    from haloflow.m01.provisioning import TenantMigrationRunner
    from haloflow.m01.provisioning.upgrader import TenantUpgrader, UpgradeRequest

    registry = hx1_registry()
    migrator = m02_support._connection_factory(install.ids.logins[sa.MIGRATOR])  # noqa: SLF001
    runner = TenantMigrationRunner(migrator, registry, manifest=staff_manifest())
    asyncio.run(runner.apply(tenant_id=install.tenant_id, schema_key=install.schema))
    upgrader = TenantUpgrader(
        m02_support._connection_factory(install.ids.logins["haloflow_provisioner"]),  # noqa: SLF001
        migrator, runner, supported_schema_versions=hx1_supported(), manifest=staff_manifest())
    outcome = asyncio.run(upgrader.upgrade(UpgradeRequest(
        tenant_id=install.tenant_id, schema_key=install.schema, actor_id="hx1-t6",
        execution_id=uuid.uuid4())))
    assert (outcome.from_version, outcome.to_version, outcome.published) == (
        from_target, HX1_TARGET, True), outcome


__all__ = ["CLOSED", "CLOSED_15", "HX1_INTENDED", "HX1_TARGET", "HX1Install", "OTHER_OVERLOADS",
           "acl_rows", "arguments", "call_as", "call_statement", "denial_message",
           "hx1_registry", "is_function_denial", "module_install", "observe", "privilege",
           "public_or_null", "recorded_version", "regprocedure", "runtime_execute_set",
           "t219_install", "upgrade_to_hx1", "write_evidence"]
