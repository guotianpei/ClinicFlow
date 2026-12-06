"""Appointment verification D3c-3 test support (RED BY DESIGN until D3c-3 source exists).

Frozen by Codex 2026-12-05T14:47Z (`codex_d3c3-test-freeze.md`): architecture v1 (51ffa9f5) as
amended by v1r1 (b2627aed) and v1r2 (644c9bca) and the baseline witness (339bca61), test packet
v1 (f77ecf93) as amended by the same three. Synthetic only; simulated chart only; no real EHR.

Interface pinned by these rows (implementation follows the red gate):

Composition: `build_synthetic_registry(..., include_d3c2=True, include_d3c3=True)` and the same
flag on `build_synthetic_catalog`; `include_d3c3` requires `include_d3c2` (ValueError otherwise);
target 218 (`D3C3_TARGET`); `include_d3c3=False` is the t215 baseline (G03). Units: t216 migrator
`m05_av_emr` (tables `m05_av_emr_declarations`, `m05_av_emr_fields`, `m05_av_emr_identity`,
`m05_av_emr_intake`, `m05_av_emr_orders`, `m05_av_emr_imports`, `m05_av_emr_attempts`;
declaration load; grants); t217 gateway `m05_av_emr_import` (capability `m05.publish`, statement
key `m05.verification.emr_import`); t218 owner helper `av_documentation(uuid)` and the overlays of
`av_request`, `av_staff_indicator`, `av_staff_packet` (gateway bodies unchanged).

Python: `haloflow.m05.av_emr` — `DECLARATION` (dict), `DECLARATION_VERSION = 1`,
`OWN_NOTE_MARKER = 'HALOFLOW-AV'`, `ENTITIES`, `validate_envelope(env) -> None | Refusal(code,
path, count)` (pure; mirrors t217 steps 1 and 6), `finding_kind(question_type, finding) -> str`,
`declaration_digest() -> str` (sha256 of canonical JSON), `SCHEMAS` (keys: import.request/
.response/.refusal, inquiry.request/.response/.refusal, record_evidence.prepare/.request/
.response/.refusal, disposition.request/.response/.refusal, packet.response) and `EXAMPLES`;
`haloflow.m05.av_emr_units`
(`D3C3_TENANT_MIGRATIONS`, `D3C3_INSTALLED_STATE_PROFILES`, `D3C3_TEST_PROFILE_SQL`);
`haloflow.m05.av_statements.D3C3_STATEMENTS`.

Envelope (`d3c3.import.v1`): {schema, declaration_version, trace_id, source:{entity, source_id,
source_version}, appointment_id, provenance:{author, marker}, observed_at, fields:{...}}.
Gateway result: {schema_version, outcome, import_id?, detail?}. Outcomes — ledger: applied, held,
superseded_on_arrival, evidence_absent, evidence_inaccessible, evidence_pending, evidence_failed;
attempt-only: replayed, VERSION_CONFLICT, UNDECLARED_FIELD, MALFORMED, DECLARATION_VERSION,
IDENTITY_REBOUND, COVERAGE_UNKNOWN, DEPENDENCY_MISSING, DISPATCH_REFUSED, NOT_FOUND. Refusal
detail shapes are fixed (constant pointers only; never a key name or value).

Documentation truth: `av_documentation(p_ref)` rows {event_id, class, reason, coverage_version,
verification_id, doc_state, item_id, outcome_code, lineage}; `doc_state` in {queued,
reconciliation_pending, confirmed, failed, staff_reported_manual_entry}; never `delivered`.
Indicator overlay: `documentation[]` = live non-terminal rows (failed carries item_id);
`requires_staff` excludes type documentation; `next_action` / `follow_up` derived live (C3).
Packet overlay: `documentation[]`, `documentation_history[]` (all rows incl. terminal, with
outcome_code).

E5 composition for the E rows (PC-2): `doc_runtime(install)` applies `SIM_CHART_SQL` once per
install and builds the real `DocService` over the install (W_TIMER context with exactly
DOC_CAPABILITIES; staff context with DOC_MANUAL_CAPABILITY). E5 events come from an E2
settlement (`settle_e2`) or an E1 manual routing (`manual_routing_appointment`).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import d3a_support as d
import d3b3_support as b3
import d3c2_support as x
import d3c_support as c
import el1_support as el
import el2_support as e2
import m02_support
import sa_support as sa
import si_support as si

D3C3_TARGET: Final = 218
BASELINE_TARGET: Final = 215
IMPORT_FN: Final = "m05_av_emr_import"
IMPORT_KEY: Final = "m05.verification.emr_import"
DOC_FN: Final = "av_documentation"
SCHEMA_ID: Final = "d3c3.import.v1"
DECLARATION_VERSION: Final = 1
MARKER: Final = "HALOFLOW-AV"
CONNECTOR: Final = "cgm-emds-simulated"
W_IMPORT: Final = "00000000-0000-4000-8000-0000000d3c30"

LEDGER_OUTCOMES: Final = frozenset({
    "applied", "held", "superseded_on_arrival", "evidence_absent", "evidence_inaccessible",
    "evidence_pending", "evidence_failed"})
TERMINAL_ATTEMPTS: Final = LEDGER_OUTCOMES | frozenset({
    "replayed", "VERSION_CONFLICT", "UNDECLARED_FIELD", "MALFORMED", "DECLARATION_VERSION",
    "IDENTITY_REBOUND", "COVERAGE_UNKNOWN", "NOT_FOUND"})
TRANSIENT_ATTEMPTS: Final = frozenset({"DEPENDENCY_MISSING", "DISPATCH_REFUSED"})
REFUSALS: Final = frozenset({
    "VERSION_CONFLICT", "UNDECLARED_FIELD", "MALFORMED", "DECLARATION_VERSION",
    "IDENTITY_REBOUND", "COVERAGE_UNKNOWN", "DEPENDENCY_MISSING", "DISPATCH_REFUSED",
    "NOT_FOUND", "FORBIDDEN"})
DOC_STATES_ACTIVE: Final = ("queued", "reconciliation_pending", "failed")
DOC_STATES_TERMINAL: Final = ("confirmed", "staff_reported_manual_entry")
UNDECLARED_PATH: Final = "/fields/<undeclared>"

# A1 declared fields (independent copy — the oracle for G01's Python ↔ SQL ↔ JSON comparison is
# the implementation's own canonical digest; this copy pins the ENTITY/FIELD SET only).
DECLARED: Final[dict[str, dict[str, bool]]] = {
    "appointment": {"appointment_id": True, "patient_ref": True, "start_at": True,
                    "status": True, "confirmation": True, "department_tz": True,
                    "source_status": True, "patient_first_name": True, "provider_ref": True,
                    "department_ref": True},
    "insurance": {"coverage_id": True, "state": True, "payer_id": False, "member_id": False,
                  "relationship": False, "patient_name": False, "patient_dob": False,
                  "subscriber_name": False, "subscriber_dob": False,
                  "subscriber_member_id": False},
    "order": {"order_id": True, "service_id": True, "category": True, "confirmed": True,
              "procedure_code": False},
    "eligibility_evidence": {"evidence_id": True, "coverage_id": True, "question_type": True,
                             "observed_at": True, "result": True, "source_note": False},
}
GAP_REGISTER: Final = ("av", "staff", "document", "emr", "disposition")


# --- composition -------------------------------------------------------------------------------


def witness() -> bool:
    """Red-witness mode (test-side only, never CI): build on the t215 registry so every row
    reaches its NEXT missing interface after `include_d3c3`."""
    return bool(os.environ.get("D3C3_WITNESS"))


def _flags() -> dict[str, Any]:
    return {**c.E_CHAIN, "include_d3a": True, "include_d3b": True, "include_d3c": True,
            "include_d3c2": True}


def d3c3_registry() -> Any:
    from haloflow.synthetic.composition import build_synthetic_registry

    if witness():
        return build_synthetic_registry(**_flags())
    return build_synthetic_registry(**_flags(), include_d3c3=True)


def d3c3_catalog() -> Any:
    from haloflow.synthetic.composition import build_synthetic_catalog

    if witness():
        return build_synthetic_catalog(**_flags())
    return build_synthetic_catalog(**_flags(), include_d3c3=True)


def baseline_registry() -> Any:
    """The t215 baseline in the D3c-3 composition (`include_d3c3=False`), or the same call
    without the flag on a tree that lacks it; target 215 either way."""
    from haloflow.synthetic.composition import build_synthetic_registry

    try:
        registry = build_synthetic_registry(**_flags(), include_d3c3=False)
    except TypeError:
        registry = build_synthetic_registry(**_flags())
    assert int(registry.target_version) == BASELINE_TARGET, registry.target_version
    return registry


def d3c3_supported() -> frozenset[int]:
    return frozenset({int(d3c3_registry().target_version)})


class D3C3Install(x.D3C2Install):
    """A synthetic tenant at the D3c-3 target (t218)."""

    @property
    def runtime_target(self) -> int:
        return int(d3c3_registry().target_version)

    def runtime_registry(self) -> Any:
        return d3c3_registry()

    def runtime_catalog(self) -> Any:
        return d3c3_catalog()

    def require(self) -> None:
        if not self._attempted:
            self._attempted = True
            try:
                import sh2_support as sh2
                import si_support as si
                from staff_support import staff_manifest

                registry = d3c3_registry()
                m02_support.provision_sync(self.ids, registry, self.tenant,
                                           supported=frozenset({int(registry.target_version)}),
                                           manifest=staff_manifest())
                sa.admin(self, sa.SA_TEST_PROFILE_SQL.format(schema=self.schema))
                sa.admin(self, si.si_test_profile_sql().format(schema=self.schema))
                c.apply_e_chain_profiles(self)
                from haloflow.m05.av_extract_units import D3C2_TEST_PROFILE_SQL
                from haloflow.m05.av_staff_units import D3C_TEST_PROFILE_SQL

                sa.admin(self, D3C_TEST_PROFILE_SQL.format(schema=self.schema))
                sa.admin(self, D3C2_TEST_PROFILE_SQL.format(schema=self.schema))
                if not witness():
                    assert int(registry.target_version) == D3C3_TARGET, registry.target_version
                    from haloflow.m05.av_emr_units import D3C3_TEST_PROFILE_SQL

                    sa.admin(self, D3C3_TEST_PROFILE_SQL.format(schema=self.schema))
                sh2.settings_raw(self, clinic_display_name=sh2.CLINIC, clinic_tz=e2.NY)
            except Exception as error:  # noqa: BLE001 - reported in each row's body
                self._error = error
        if self._error is not None:
            code = getattr(self._error, "reason_code", None)
            raise AssertionError(
                f"D3c-3 test installation failed: {type(self._error).__name__}"
                + (f" ({code})" if code else "")
            ) from self._error


class BaselineInstall(x.D3C2Install):
    """A synthetic tenant provisioned at the t215 baseline (G03 upgrade, W-E5 witnesses)."""

    @property
    def runtime_target(self) -> int:
        return BASELINE_TARGET

    def runtime_registry(self) -> Any:
        return baseline_registry()

    def runtime_catalog(self) -> Any:
        from haloflow.synthetic.composition import build_synthetic_catalog

        return build_synthetic_catalog(**_flags())


def module_install(request: Any, ids: m02_support.Identities,
                   reset: Callable[[tuple[str, str]], None], label: str) -> Iterator[D3C3Install]:
    tenant = m02_support.tenant_for(f"{request.module.__name__}:{label}")
    reset(tenant)
    try:
        yield D3C3Install(ids, tenant)
    finally:
        reset(tenant)


def module_install_baseline(request: Any, ids: m02_support.Identities,
                            reset: Callable[[tuple[str, str]], None],
                            label: str) -> Iterator[BaselineInstall]:
    tenant = m02_support.tenant_for(f"{request.module.__name__}:{label}")
    reset(tenant)
    try:
        yield BaselineInstall(ids, tenant)
    finally:
        reset(tenant)


def upgrade_to_d3c3(install: Any) -> None:
    """The M01 lifecycle upgrade t215 -> t218 (G05)."""
    from staff_support import staff_manifest

    from haloflow.m01.provisioning import TenantMigrationRunner
    from haloflow.m01.provisioning.upgrader import TenantUpgrader, UpgradeRequest

    registry = d3c3_registry()
    migrator = m02_support._connection_factory(install.ids.logins[sa.MIGRATOR])  # noqa: SLF001
    runner = TenantMigrationRunner(migrator, registry, manifest=staff_manifest())
    asyncio.run(runner.apply(tenant_id=install.tenant_id, schema_key=install.schema))
    upgrader = TenantUpgrader(
        m02_support._connection_factory(install.ids.logins["haloflow_provisioner"]),  # noqa: SLF001
        migrator, runner, supported_schema_versions=d3c3_supported(), manifest=staff_manifest())
    outcome = asyncio.run(upgrader.upgrade(UpgradeRequest(
        tenant_id=install.tenant_id, schema_key=install.schema, actor_id="d3c3-g05",
        execution_id=uuid.uuid4())))
    assert (outcome.from_version, outcome.to_version, outcome.published) == (
        BASELINE_TARGET, D3C3_TARGET, True), outcome


# --- envelopes and the importer ------------------------------------------------------------------


def now_z(offset_s: float = 0) -> str:
    return (datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=offset_s)
            ).strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def env(entity: str, fields: dict[str, Any], *, appointment_id: str, source_id: str,
        version: int = 1, author: str = "emr", marker: str | None = None,
        trace_id: str = "trace-at71", observed_at: str | None = None,
        declaration_version: int = DECLARATION_VERSION, **top: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "schema": SCHEMA_ID, "declaration_version": declaration_version, "trace_id": trace_id,
        "source": {"entity": entity, "source_id": source_id, "source_version": version},
        "appointment_id": appointment_id,
        "provenance": {"author": author, "marker": marker},
        "observed_at": observed_at or now_z(), "fields": fields}
    body.update(top)
    return body


def appointment_fields(appointment_id: str, patient: str, start: str, *,
                       status: str = "booked", department_tz: str = el.NY) -> dict[str, Any]:
    return {"appointment_id": appointment_id, "patient_ref": patient, "start_at": start,
            "status": status, "confirmation": "not_confirmed", "department_tz": department_tz,
            "source_status": status, "patient_first_name": "Synthetic",
            "provider_ref": si.PROVIDER,
            "department_ref": "dept-1"}


def insurance_fields(coverage_id: str = "COV-1", *, state: str = "present",
                     member_id: str = "M000001", payer_id: str = el.PRIORITY[0],
                     **over: Any) -> dict[str, Any]:
    if state != "present":
        return {"coverage_id": coverage_id, "state": state}
    f = {"coverage_id": coverage_id, "state": "present", "payer_id": payer_id,
         "member_id": member_id, "relationship": "self", "patient_name": "Synthetic Patient",
         "patient_dob": "1970-01-01", "subscriber_name": None, "subscriber_dob": None,
         "subscriber_member_id": None}
    f.update(over)
    return f


def order_fields(order_id: str, *, service_id: str = "S1", procedure_code: str | None = "99213",
                 category: str = "office_visit", confirmed: bool = True) -> dict[str, Any]:
    f: dict[str, Any] = {"order_id": order_id, "service_id": service_id, "category": category,
                         "confirmed": confirmed}
    if procedure_code is not None:
        f["procedure_code"] = procedure_code
    return f


def evidence_fields(evidence_id: str, *, coverage_id: str = "COV-1", question_type: str = "M",
                    status: str = "available", finding: str | None = "active",
                    observed_at: str | None = None, source_note: str | None = None
                    ) -> dict[str, Any]:
    result: dict[str, Any] = {"status": status}
    if finding is not None:
        result["finding"] = finding
    f: dict[str, Any] = {"evidence_id": evidence_id, "coverage_id": coverage_id,
                         "question_type": question_type,
                         "observed_at": observed_at or now_z(-86400), "result": result}
    if source_note is not None:
        f["source_note"] = source_note
    return f


def request_digest(envelope: dict[str, Any]) -> str:
    return digest(envelope)


def imp(install: Any, envelope: dict[str, Any], *, actor: str = W_IMPORT,
        idempotency_key: str | None = None) -> dict[str, Any]:
    """t217 through the gateway (the D3c-1/D3c-2 ingest precedent: `m05.publish`)."""
    return sa.call(install, IMPORT_FN, c.actor_cmd(
        actor, envelope=envelope,
        idempotency_key=idempotency_key or request_digest(envelope)))


def imp_code(install: Any, envelope: dict[str, Any], **kw: Any) -> str:
    return c.code_of(lambda: imp(install, envelope, **kw))


def imp_in(conn: Any, install: Any, envelope: dict[str, Any], *, actor: str = W_IMPORT
           ) -> dict[str, Any]:
    return sa.call_in(conn, install, IMPORT_FN, c.actor_cmd(
        actor, envelope=envelope, idempotency_key=request_digest(envelope)))


def appointment_ref_for(install: Any, appointment_id: str) -> str:
    """The deterministic ref the importer mints (A2): `av_uuid_det(canonical(tenant,
    'appointment', appointment_id))` — read back from the intake row once bound."""
    rows = d.q(install, "SELECT appointment_ref::text FROM {s}.m05_av_emr_intake"
               " WHERE appointment_id = %s", (appointment_id,))
    assert rows and rows[0][0], rows
    return str(rows[0][0])


# --- durable-state readers -----------------------------------------------------------------------


def _rows(install: Any, sql: str, params: Any = None) -> list[dict[str, Any]]:
    cols_sql = sql.replace("SELECT ", "SELECT row_to_json(t) FROM (SELECT ", 1) + ") AS t"
    return [dict(r[0]) for r in d.q(install, cols_sql, params)]


def ledger(install: Any, entity: str | None = None, source_id: str | None = None
           ) -> list[dict[str, Any]]:
    where, params = "true", []
    if entity is not None:
        where += " AND source_entity = %s"
        params.append(entity)
    if source_id is not None:
        where += " AND source_id = %s"
        params.append(source_id)
    return _rows(install, "SELECT import_id::text, source_entity, source_id, source_version,"
                 " appointment_id, appointment_ref::text, outcome, detail, material_digest,"
                 " trace_id FROM {s}.m05_av_emr_imports WHERE " + where
                 + " ORDER BY received_at, source_version", params or None)


def attempts(install: Any, req: str | None = None) -> list[dict[str, Any]]:
    where = "true" if req is None else "request_digest = %s"
    return _rows(install, "SELECT request_digest, outcome, terminal, attempt_count,"
                 " import_id::text, detail FROM {s}.m05_av_emr_attempts WHERE " + where
                 + " ORDER BY received_at", None if req is None else (req,))


def identity(install: Any, entity: str, source_id: str) -> list[dict[str, Any]]:
    return _rows(install, "SELECT source_entity, source_id, appointment_id FROM"
                 " {s}.m05_av_emr_identity WHERE source_entity = %s AND source_id = %s",
                 (entity, source_id))


def intake(install: Any, appointment_id: str) -> dict[str, Any] | None:
    rows = _rows(install, "SELECT appointment_id, appointment_ref::text, intake_version,"
                 " coverage_version, coverage_id FROM {s}.m05_av_emr_intake"
                 " WHERE appointment_id = %s", (appointment_id,))
    return rows[0] if rows else None


def staged_orders(install: Any, appointment_id: str) -> list[dict[str, Any]]:
    return _rows(install, "SELECT order_id, source_version, fields FROM {s}.m05_av_emr_orders"
                 " WHERE appointment_id = %s ORDER BY order_id", (appointment_id,))


def services(install: Any, ref: str) -> tuple[int | None, list[dict[str, Any]]]:
    rows = d.q(install, "SELECT intake_version, services FROM {s}.m05_av_intake"
               " WHERE appointment_ref = %s", (ref,))
    if not rows:
        return None, []
    return int(rows[0][0]), list(rows[0][1])


def emr_evidence(install: Any, ref: str) -> list[dict[str, Any]]:
    return _rows(install, "SELECT seq, lineage_key, source_version, content, supersedes FROM"
                 " {s}.m05_av_evidence WHERE appointment_ref = %s AND lineage_key LIKE 'emr:%%'"
                 " ORDER BY seq", (ref,))


def el_appointment(install: Any, ref: str) -> dict[str, Any] | None:
    rows = _rows(install, "SELECT coverage_state, coverage_version, start_at::text, status FROM"
                 " {s}.m05_el_appointments WHERE appointment_ref = %s", (ref,))
    return rows[0] if rows else None


def el_coverage(install: Any, ref: str) -> list[dict[str, Any]]:
    return _rows(install, "SELECT coverage_version, state, completeness, member_id, block FROM"
                 " {s}.m05_el_coverage WHERE appointment_ref = %s ORDER BY coverage_version",
                 (ref,))


def stale(install: Any, ref: str) -> bool:
    rows = d.q(install, "SELECT stale FROM {s}.m05_av_current WHERE appointment_ref = %s",
               (ref,))
    return bool(rows and rows[0][0])


def alerts(install: Any, ref: str, code: str) -> int:
    return x.alerts(install, ref, code)


def doc(install: Any, ref: str) -> list[dict[str, Any]]:
    """t218 `av_documentation(p_ref)` (owner call; the test connects as admin)."""
    rows = d.q(install, "SELECT row_to_json(r) FROM {s}." + DOC_FN + "(%s) AS r"
               " ORDER BY r.created_at, r.event_id", (ref,))
    return [dict(r[0]) for r in rows]


def doc_ops(install: Any, ref: str) -> list[dict[str, Any]]:
    return _rows(install, "SELECT event_id::text, state, epoch, permit_sent, permit_closed,"
                 " issued_permits::text[], attempts, reads, last_failure, item_id::text FROM"
                 " {s}.m05_el_doc_ops WHERE appointment_ref = %s ORDER BY created_at", (ref,))


def doc_ops_digest(install: Any, ref: str) -> str:
    return digest(doc_ops(install, ref))


def case_events(install: Any, ref: str) -> list[dict[str, Any]]:
    return _rows(install, "SELECT event_id::text, seq, kind, class, reason, coverage_version,"
                 " verification_id::text FROM {s}.m05_el_case_events WHERE appointment_ref = %s"
                 " ORDER BY seq", (ref,))


def documentation_work_rows(install: Any, ref: str) -> int:
    """Direct count of `m05_av_work_state` rows of type documentation (the column exists on
    the baseline, `av_staff_units.py:208`; `d3c_support.work_state` does not project it)."""
    return int(d.q(install, "SELECT count(*) FROM {s}.m05_av_work_state WHERE appointment_ref"
                   " = %s AND obligation_type = 'documentation'", (ref,))[0][0])


def protected_surface_digests(install: Any) -> dict[str, str]:
    """Canonical FULL-row digests (every column, ordered by primary key) of the tenant's
    protected surfaces — the shared chart filtered to this tenant: the G02 unchanged-state
    oracle. Any in-place change, delete or insert on any appointment changes a digest."""
    tenant = install.tenant[0]
    specs = {
        "sim_chart.entries": ("SELECT row_to_json(t) FROM sim_chart.entries t WHERE tenant = %s"
                              " ORDER BY event_id", (tenant,)),
        "sim_chart.permits": ("SELECT row_to_json(t) FROM sim_chart.permits t WHERE tenant = %s"
                              " ORDER BY permit_id", (tenant,)),
        "m05_el_doc_ops": ("SELECT row_to_json(t) FROM {s}.m05_el_doc_ops t ORDER BY event_id",
                           None),
        "m05_followup_items": ("SELECT row_to_json(t) FROM {s}.m05_followup_items t"
                               " ORDER BY item_id", None),
        "m05_av_work_state": ("SELECT row_to_json(t) FROM {s}.m05_av_work_state t"
                              " ORDER BY appointment_ref, obligation_key, occurrence", None),
        "m05_av_dispositions": ("SELECT row_to_json(t) FROM {s}.m05_av_dispositions t"
                                " ORDER BY appointment_ref, obligation_key, occurrence", None),
        "m05_el_case_events": ("SELECT row_to_json(t) FROM {s}.m05_el_case_events t"
                               " ORDER BY event_id", None),
    }
    out: dict[str, str] = {}
    for name, (sql, params) in specs.items():
        rows = d.q(install, sql, params)
        out[name] = digest([r[0] for r in rows])
    return out


#: Case-event kinds E1 itself writes (`eligibility_units.py`: plan-time manual settlement
#: `open_or_note`; `note_only` for coverage_changed / rescheduled / cancelled).
E1_CASE_EVENT_KINDS = frozenset({"open_or_note", "note_only"})
#: Import entities whose `applied` outcome dispatches into E1 (`appointment_put`,
#: `m05_el_intake('put')`), which may legitimately append E1 case events.
E1_DISPATCH_ENTITIES = frozenset({"appointment", "insurance"})


def _case_event_rows(install: Any) -> dict[str, dict[str, Any]]:
    rows = d.q(install, "SELECT row_to_json(t)::text, appointment_ref::text, kind FROM"
               " {s}.m05_el_case_events t", None)
    return {str(r[0]): {"appointment_ref": str(r[1]), "kind": str(r[2])} for r in rows}


def gimp(install: Any, envelope: dict[str, Any], *, watch: tuple[Any, ...] = (),
         call: Callable[..., dict[str, Any]] | None = None, **kw: Any) -> dict[str, Any]:
    """`imp` under the G02 full-row protection (Codex red v1r3 review, finding 2): every
    protected surface of `install` (and of every install in `watch`) is byte-identical after
    the call. The one relaxation is legitimate E1 behaviour: when an appointment / insurance
    import returns `applied` (an E1 dispatch), `m05_el_case_events` of `install` may gain rows,
    but every pre-existing row stays byte-identical, every added row is on THIS import's
    appointment, and every added kind is one E1 writes. Chart entries/permits, doc ops,
    follow-up items, work state and dispositions stay strict on every call. `call` replaces
    `imp` only in the PR-8 premise control that proves the oracle detects violations."""
    targets = (install, *watch)
    for i in targets:     # v1r5 (Codex red v1r4 finding 2): the FIXTURE initializes the chart;
        assert sim_chart_present(i), "sim_chart not initialized before the G02 snapshot"
    before = [protected_surface_digests(i) for i in targets]
    ev_before = _case_event_rows(install)
    got = (call or imp)(install, envelope, **kw)
    entity = envelope["source"]["entity"]
    relax = entity in E1_DISPATCH_ENTITIES and got.get("outcome") == "applied"
    for n, (i, b) in enumerate(zip(targets, before, strict=True)):
        after = protected_surface_digests(i)
        for surface, value in b.items():
            if n == 0 and relax and surface == "m05_el_case_events":
                continue
            assert after[surface] == value, (surface, entity, got)
    if relax:
        ev_after = _case_event_rows(install)
        assert set(ev_before) <= set(ev_after), ("case event changed or removed", got)
        added = [ev_after[k] for k in set(ev_after) - set(ev_before)]
        if added:
            ref = appointment_ref_for(install, envelope["appointment_id"])
            assert all(a["appointment_ref"] == ref for a in added), (added, ref)
            assert all(a["kind"] in E1_CASE_EVENT_KINDS for a in added), added
    return got


def m_tuple(install: Any, ref: str) -> tuple[Any, ...]:
    """(adequacy, finding, reason, accepted) of the single M question on the current
    assessment — PR-6 pins the unanswered value ('missing', 'unknown', 'answer_absent', [])."""
    result = x.assessment(install, ref, int(d.current(install, ref)[0]))
    (m,) = [q for q in x.qmap(result).values() if q["type"] == "M"]
    return (m.get("adequacy"), m.get("finding"), m.get("reason"), m.get("accepted"))


UNANSWERED_M: Final[tuple[Any, ...]] = ("missing", "unknown", "answer_absent", [])


# --- G02 protected-row fixture (v1r5; Codex red v1r4 review, findings 1 and 2) ------------------

#: The surfaces `protected_surface_digests` reads (same filters in `protected_surface_counts`).
PROTECTED_SURFACES: Final = ("sim_chart.entries", "sim_chart.permits", "m05_el_doc_ops",
                             "m05_followup_items", "m05_av_work_state", "m05_av_dispositions",
                             "m05_el_case_events")


def sim_chart_present(install: Any) -> bool:
    (n,) = d.q(install, "SELECT count(*) FROM pg_namespace WHERE nspname = 'sim_chart'")[0]
    return int(n) == 1


def protected_surface_counts(install: Any) -> dict[str, int]:
    """Row counts of the tenant's protected surfaces (the shared chart filtered to the tenant)."""
    out: dict[str, int] = {}
    for name in PROTECTED_SURFACES:
        if name.startswith("sim_chart."):
            rows = d.q(install, f"SELECT count(*) FROM {name} WHERE tenant = %s",
                       (install.tenant[0],))
        else:
            rows = d.q(install, f"SELECT count(*) FROM {{s}}.{name}", None)
        out[name] = int(rows[0][0])
    return out


def seed_protected_surfaces(install: Any, *, days: float = 6) -> dict[str, Any]:
    """FIXTURE (v1r5; Codex red v1r4 review, finding 1). Representative rows on EVERY protected
    surface of the tenant, on a SEPARATE protected appointment — never the appointment under
    test, so I01's clean target and I03's unanswered M are preserved — seeded BEFORE the
    test's first import, so every `gimp` call executes with existing rows present:

    - the shared chart is initialized first, outside any protected operation (finding 2);
    - E5 through its real path: an E2 settlement documented by E5 (case event, doc op
      `appended`, chart permit and chart entry), then a second settlement driven to
      `needs_check` (a second doc op, its E5 follow-up item, further permits);
    - one AV work-state row (`waiting`, review 30 days out so no sweep wakes it) and one
      disposition as FIXTURE rows on that appointment: an M-only tenant has no staff
      occurrence of its own, and the importer must leave either untouched.

    Precondition: `d.ready`, a policy and a routing are installed. Asserts every surface is
    non-empty; returns {ref, events, counts}."""
    import test_d3c_slice1_postgres as s1

    ensure_sim_chart(install)
    ref, _patient, _rev = d.appointment(install, days=days, member_id=c.MEMBER_ID)
    assert d.outcome(d.reassess(install, ref, s1.at(-5))) == "published"
    ev1 = settle_e2(install, ref, "booking")
    doc_pass(install)
    doc_pass(install)
    ops = {o["event_id"]: o for o in doc_ops(install, ref)}
    assert ops[ev1["event_id"]]["state"] == "appended", ops
    ev2 = settle_e2(install, ref, "dayof")
    op: dict[str, Any] | None = None
    for _ in range(6):
        doc_pass(install, chart_setup=lambda ch: ch.fail_next(1))
        op = next((o for o in doc_ops(install, ref) if o["event_id"] == ev2["event_id"]), None)
        if op is not None and op["state"] == "needs_check":
            break
        if op is not None:
            age_op(install, ev2["event_id"])
    assert op is not None and (op["state"], op["last_failure"]) == (
        "needs_check", "attempts_exhausted") and op["item_id"], op
    revision = int(d.current(install, ref)[0])
    waiting_key = digest({"fixture": "g02-protected-work", "ref": ref})
    closed_key = digest({"fixture": "g02-protected-disposition", "ref": ref})
    d.q(install, "INSERT INTO {s}.m05_av_work_state (appointment_ref, obligation_key, occurrence,"
        " source_event_id, obligation_type, question_type, scope, state, waiting_reason,"
        " review_at, queue, version, created_at, updated_at) VALUES (%s, %s, 1, %s,"
        " 'verification', 'M', jsonb_build_object(), 'waiting', 'clinic', clock_timestamp()"
        " + interval '30 days', 'verification', 1, clock_timestamp(), clock_timestamp())",
        (ref, waiting_key, sa.new_id()))
    d.q(install, "INSERT INTO {s}.m05_av_dispositions (appointment_ref, context_revision,"
        " obligation_key, occurrence, type, actor, reason_digest, closes, remaining, created_at)"
        " VALUES (%s, %s, %s, 1, 'proceed_clinic_risk', %s, %s,"
        " jsonb_build_array(jsonb_build_object()), jsonb_build_object(), clock_timestamp())",
        (ref, revision, closed_key, c.ST1, digest("g02 protected fixture reason")))
    counts = protected_surface_counts(install)
    assert all(n > 0 for n in counts.values()), counts
    return {"ref": ref, "events": (ev1, ev2), "counts": counts}


#: In-place single-surface mutations of EXISTING seeded rows (row counts unchanged) for the
#: PR-9 control; each statement RETURNs one row per touched row and changes every touched row
#: on EVERY application (counters / timestamps advance). The flag = shared chart (admin).
EXISTING_ROW_MUTATIONS: Final[dict[str, tuple[str, bool]]] = {
    "sim_chart.entries": ("UPDATE sim_chart.entries SET body = body || jsonb_build_object("
                          "'probe', COALESCE((body ->> 'probe')::int, 0) + 1)"
                          " WHERE tenant = %s RETURNING 1", True),
    "sim_chart.permits": ("UPDATE sim_chart.permits SET issued_at = issued_at + interval"
                          " '1 microsecond' WHERE tenant = %s RETURNING 1", True),
    "m05_el_doc_ops": ("UPDATE {s}.m05_el_doc_ops SET next_at = COALESCE(next_at,"
                       " clock_timestamp()) + interval '1 microsecond' RETURNING 1", False),
    "m05_followup_items": ("UPDATE {s}.m05_followup_items SET version = version + 1"
                           " RETURNING 1", False),
    "m05_av_work_state": ("UPDATE {s}.m05_av_work_state SET scope = scope ||"
                          " jsonb_build_object('probe', COALESCE((scope ->> 'probe')::int, 0)"
                          " + 1) WHERE state <> 'closed' RETURNING 1", False),
    "m05_av_dispositions": ("UPDATE {s}.m05_av_dispositions SET created_at = created_at"
                            " + interval '1 microsecond' RETURNING 1", False),
    "m05_el_case_events": ("UPDATE {s}.m05_el_case_events SET created_at = created_at"
                           " + interval '1 microsecond' RETURNING 1", False),
}


def mutate_existing(install: Any, surface: str) -> int:
    """Apply `EXISTING_ROW_MUTATIONS[surface]`; returns the number of rows touched."""
    statement, shared = EXISTING_ROW_MUTATIONS[surface]
    if shared:
        return len(sa.admin(install, statement, (install.tenant[0],)))
    return len(d.q(install, statement, None))


def doc_items(install: Any, ref: str | None = None) -> list[dict[str, Any]]:
    return _rows(install, "SELECT i.item_id::text, i.state, i.outcome_code, i.version FROM"
                 " {s}.m05_followup_items i JOIN {s}.m05_el_doc_ops o ON o.item_id = i.item_id"
                 " WHERE i.item_kind = 'eligibility_doc_check'"
                 + ("" if ref is None else " AND o.appointment_ref = %s"),
                 None if ref is None else (ref,))


def chart_entries(install: Any, ref: str) -> list[dict[str, Any]]:
    return _rows(install, "SELECT event_id::text, permit_id::text FROM sim_chart.entries"
                 " WHERE appointment_ref = %s ORDER BY committed_at", (ref,))


def indicator(install: Any, ref: str, actor: str = c.ST1) -> dict[str, Any]:
    return c.indicator(install, ref, actor)


def packet(install: Any, ref: str, key: str, actor: str = c.ST1) -> dict[str, Any]:
    return c.packet(install, ref, key, actor)


def obligations(install: Any, ref: str) -> list[dict[str, Any]]:
    return b3.obligations(install, ref)


def actions(install: Any, ref: str) -> list[dict[str, Any]]:
    return b3.actions(install, ref)


SCAN_TABLES: Final = ("m05_av_emr_imports", "m05_av_emr_attempts", "m05_av_emr_identity",
                      "m05_av_emr_intake", "m05_av_emr_orders", "m05_av_evidence", "m05_av_audit",
                      "m05_av_staff_text", "m05_av_contexts", "m05_el_coverage",
                      "m05_el_appointments", "m05_av_documents", "patient_events")


def sentinel_hits(install: Any, needle: str, *, strict: bool = True) -> dict[str, int]:
    """Rows per durable surface containing `needle` (row_to_json text). `strict` (the default,
    used at target 218) raises on ANY scan error — a permission or SQL failure must never read
    as "no hits" (Codex red review). `strict=False` is only for the witness rows that run on
    the 215 baseline, where the D3c-3 tables do not exist; there an absent table counts 0."""
    out: dict[str, int] = {}
    for table in SCAN_TABLES:
        try:
            (n,) = d.q(install, f"SELECT count(*) FROM {{s}}.{table} AS t"
                       " WHERE row_to_json(t)::text LIKE %s", (f"%{needle}%",))[0]
        except Exception as error:  # noqa: BLE001 - strict re-raises with the surface named
            if strict:
                raise AssertionError(f"privacy scan could not read {table}: {error}") from error
            n = 0
        out[table] = int(n)
    return out


def text_hits(blobs: dict[str, Any], needle: str) -> list[str]:
    """Names of captured non-table surfaces (logs, returned payloads) containing `needle`."""
    return [name for name, blob in blobs.items() if needle in json.dumps(blob, default=str)]


def coverage_cols_with(install: Any, ref: str, needle: str) -> set[str]:
    out: set[str] = set()
    for row in el_coverage(install, ref):
        if row.get("member_id") == needle:
            out.add("member_id")
        if needle in json.dumps(row.get("block")):
            out.add("block")
    return out


# --- E5 composition (PC-2) -----------------------------------------------------------------------


def ensure_sim_chart(install: Any) -> None:
    from haloflow.m05.simulated_chart import SIM_CHART_SQL

    (n,) = d.q(install, "SELECT count(*) FROM pg_namespace WHERE nspname = 'sim_chart'")[0]
    if int(n) == 0:
        sa.admin(install, SIM_CHART_SQL)


@asynccontextmanager
async def doc_runtime(install: Any) -> AsyncIterator[tuple[Any, Any, Any, Any]]:
    """Yields (DocService, SimulatedChart, doc context factory, staff context factory) over the
    install — the composition `wiring.build_doc_service` performs for the lifecycle."""
    from uuid import NAMESPACE_URL, uuid5

    import service_support as sv
    from psycopg.conninfo import make_conninfo

    from haloflow.m01.activation import ActivationPolicy
    from haloflow.m01.context import CorrelationSource, Principal, PrincipalKind, TrustedSource
    from haloflow.m01.control_store import PsycopgControlStore
    from haloflow.m01.pool import TenantPool
    from haloflow.m01.runtime import TenantRuntimeDependencies, compose_tenant_runtime
    from haloflow.m02.observation import EventFoundation
    from haloflow.m05.eligibility_doc import DOC_CAPABILITIES, STAFF_CAPABILITIES, DocService
    from haloflow.m05.simulated_chart import SimulatedChart

    ensure_sim_chart(install)
    login = install.ids.logins[sa.RUNTIME]
    pool = TenantPool(login, min_size=1, max_size=3)
    await pool.open()
    chart = SimulatedChart(make_conninfo(login, application_name="d3c3-chart"))
    try:
        rt = compose_tenant_runtime(
            TenantRuntimeDependencies(
                pool=pool, control_store=PsycopgControlStore(pool),
                migrator_connect=sv._factory(install.ids.logins[sa.MIGRATOR]),
                provisioner_connect=sv._factory(install.ids.logins["haloflow_provisioner"])),
            registry=install.runtime_registry(), catalog=install.runtime_catalog(),
            supported_schema_versions=frozenset({int(install.runtime_target)}),
            activation_policy=ActivationPolicy.ENFORCE)

        def _ctx(kind: Any, ident: str, caps: frozenset[str], source: Any) -> Any:
            async def context() -> Any:
                return await rt.resolver.resolve(
                    principal=Principal(kind=kind, id=ident, auth_method="test",
                                        authorized_tenant_ids=frozenset({install.tenant[0]}),
                                        capabilities=caps),
                    tenant_hint=install.tenant[0], purpose="operations", capabilities=caps,
                    source=source,
                    execution_id=uuid5(NAMESPACE_URL, f"haloflow-test:d3c3:{uuid.uuid4()}"),
                    correlation_id=uuid.uuid4(),
                    correlation_source=CorrelationSource.TRUSTED_INFRASTRUCTURE)
            return context

        svc = DocService(EventFoundation(rt.gateway, producer_service=sa.PRODUCER), chart,
                         (install.tenant[0],))
        yield (svc, chart,
               _ctx(PrincipalKind.WORKLOAD, sa.W_TIMER, frozenset(DOC_CAPABILITIES),
                    TrustedSource.WORKER),
               lambda staff=c.ST1: _ctx(PrincipalKind.ACTOR, staff,
                                        frozenset(STAFF_CAPABILITIES), TrustedSource.HTTP)())
    finally:
        await chart.aclose()
        await pool.close()


def doc_pass(install: Any, *, hooks: dict[str, Any] | None = None,
             chart_setup: Callable[[Any], None] | None = None) -> dict[str, Any]:
    """One `DocService.run_pass` on a FRESH runtime/worker/chart instance (the fresh-observer
    rule of E03/E04). `chart_setup(chart)` arms test controls before the pass; `hooks` are
    DocService seams. Returns the counts, or {'crashed': True} on SimulatedCrash."""
    async def body() -> dict[str, Any]:
        from haloflow.m05.eligibility_doc import SimulatedCrash

        async with doc_runtime(install) as (svc, chart, ctx, _staff):
            if chart_setup is not None:
                chart_setup(chart)
            if hooks:
                svc.hooks.update(hooks)
            try:
                return dict(await svc.run_pass(await ctx()))
            except SimulatedCrash:
                return {"crashed": True}
    return asyncio.run(body())


def doc_manual(install: Any, item_id: str, version: int, staff: str = c.ST1) -> str:
    async def body() -> str:
        async with doc_runtime(install) as (svc, _chart, _ctx, staff_ctx):
            return str(await svc.manual(await staff_ctx(staff), item_id, version))
    return asyncio.run(body())


def age_op(install: Any, event_id: str, offset_s: float = -1.0) -> None:
    """FIXTURE (E5's own age pattern): next_at := now + offset on the E5 op row. Never used
    around a D3c-3 read — those rows assert the op digest unchanged."""
    d.q(install, "UPDATE {s}.m05_el_doc_ops SET next_at = clock_timestamp()"
        " + make_interval(secs => %s) WHERE event_id = %s", (offset_s, event_id))


def expire_doc_lease(install: Any, event_id: str) -> None:
    d.q(install, "UPDATE {s}.m05_el_doc_ops SET lease_until = clock_timestamp() - interval"
        " '1 second' WHERE event_id = %s", (event_id,))


# --- E5 event sources ----------------------------------------------------------------------------


def settle_e2(install: Any, ref: str, *triggers: str, cls: str = "active",
              reason: str = "coverage_active", observed_offset_s: float = -3600
              ) -> dict[str, Any]:
    """F-E2: make the named triggers due, let E2 create/attach ONE verification (W3b), settle
    it with a normalized result -> one case event with its verification id. Returns
    {verification_id, event_id, coverage_version}. A second call after the first settlement
    (another trigger, e.g. 'dayof') yields a second DISTINCT verification on the same coverage
    version (E11's premise, asserted at runtime)."""
    e2.make_due(install, ref, *(triggers or ("booking",)))
    due = e2.due(install)
    assert due.get("outcome") == "applied", due
    # E2's due path may already have created this appointment's verification at an earlier
    # advisory gate (D3a reassess runs t169); the one to settle is the appointment's single
    # verification in state `due` after this call (W3b: several triggers attach to ONE).
    open_ = [v for v in captured_verifications(install, ref) if v["state"] == "due"]
    assert len(open_) == 1, (open_, due)
    vid = str(open_[0]["verification_id"])
    observed = datetime.now(UTC) + timedelta(seconds=observed_offset_s)
    got = e2.run(install, vid, [e2.result_of(cls, reason, observed)])
    assert got["settle"].get("outcome") == "settled", got
    events = [r for r in case_events(install, ref) if r["verification_id"] == vid]
    assert len(events) == 1, events
    return {"verification_id": vid, "event_id": events[0]["event_id"],
            "coverage_version": int(events[0]["coverage_version"])}


def manual_routing_appointment(install: Any, days: float = 4) -> tuple[str, str, str]:
    """F-E1M: an appointment booked with coverage {state: none} -> E1 routes it manually
    (`manual_required / no_coverage`, verification_id NULL). Returns (ref, patient, event_id)."""
    ref, patient = sa.new_id(), sa.new_id()
    el.put(install, ref, patient, e2.future(days), coverage={"state": "none"})
    events = [r for r in case_events(install, ref)
              if r["class"] == "manual_required" and r["reason"] == "no_coverage"]
    assert len(events) == 1, case_events(install, ref)
    return ref, patient, events[0]["event_id"]


def captured_verifications(install: Any, ref: str) -> list[dict[str, Any]]:
    return _rows(install, "SELECT verification_id::text, owner_trigger, coverage_version, state"
                 " FROM {s}.m05_el_verifications WHERE appointment_ref = %s"
                 " ORDER BY created_at", (ref,))


# --- trace (C4): a NEW helper; d3c2_support.trace is untouched ----------------------------------


def trace_paths(install: Any, ref: str, trace_id: str, *,
                verification_ids: list[str], obligation_key: str | None = None,
                occurrence: int | None = None) -> dict[str, Any]:
    """Causal paths bound by exact identities (witness W3): P-ins per captured verification on
    the import's coverage version; P-ev through the emr evidence to the assessment and the
    captured obligation's transition; P-doc = the D3c-2 chain for a document with the trace."""
    paths: dict[str, Any] = {"ins": [], "ev": None, "doc": None}
    ins = [r for r in ledger(install, "insurance") if r.get("trace_id") == trace_id
           and r.get("appointment_ref") == ref]
    if ins:
        cv = (ins[-1].get("detail") or {}).get("coverage_version")
        for vid in verification_ids:
            vrow = d.q(install, "SELECT coverage_version FROM {s}.m05_el_verifications"
                       " WHERE verification_id = %s AND appointment_ref = %s", (vid, ref))
            if not vrow or (cv is not None and int(vrow[0][0]) != int(cv)):
                continue
            ev = [r for r in case_events(install, ref) if r["verification_id"] == vid]
            branch: dict[str, Any] = {"verification": vid, "e2_event": None,
                                      "documentation": None, "chart_entry": None}
            if ev:
                eid = ev[0]["event_id"]
                branch["e2_event"] = eid
                drow = [r for r in doc(install, ref) if r["event_id"] == eid]
                branch["documentation"] = drow[0]["doc_state"] if drow else None
                ce = [r for r in chart_entries(install, ref) if r["event_id"] == eid]
                branch["chart_entry"] = ce[0]["event_id"] if ce else None
            paths["ins"].append(branch)
        paths["ins_import"] = ins[-1]["import_id"]
        paths["coverage_version"] = cv
    evs = [r for r in ledger(install, "eligibility_evidence") if r.get("trace_id") == trace_id
           and r.get("appointment_ref") == ref]
    if evs:
        seqs = [(r.get("detail") or {}).get("evidence_seq") for r in evs]
        seqs = [int(s) for s in seqs if s is not None]
        p: dict[str, Any] = {"imports": [r["import_id"] for r in evs], "evidence": seqs,
                             "assessment": None, "staff_action": None}
        if seqs:
            lineages = [str(d.q(install, "SELECT lineage_key FROM {s}.m05_av_evidence WHERE"
                                 " seq = %s", (s,))[0][0]) for s in seqs]
            for revision, result in d.q(install, "SELECT revision, result FROM"
                                        " {s}.m05_av_assessments WHERE appointment_ref = %s"
                                        " ORDER BY revision", (ref,)):
                accepted = {a for q in x.qmap(result).values() for a in (q.get("accepted") or [])}
                if any(ln in accepted for ln in lineages):
                    p["assessment"] = int(revision)
                    break
            if p["assessment"] is not None and obligation_key is not None \
                    and occurrence is not None:
                rows = d.q(install, "SELECT t.transition_id, t.outcome_code FROM"
                           " {s}.m05_av_item_transitions t, {s}.m05_av_assessments s WHERE"
                           " s.appointment_ref = %s AND s.revision = %s AND t.appointment_ref"
                           " = %s AND t.obligation_key = %s AND t.occurrence = %s AND"
                           " t.created_at >= s.created_at ORDER BY t.transition_id LIMIT 1",
                           (ref, p["assessment"], ref, obligation_key, occurrence))
                if rows:
                    p["staff_action"] = {"transition": int(rows[0][0]),
                                         "outcome": str(rows[0][1])}
        paths["ev"] = p
    docs = d.q(install, "SELECT 1 FROM {s}.m05_av_documents WHERE appointment_ref = %s AND"
               " trace_id = %s", (ref, trace_id))
    if docs:
        paths["doc"] = x.trace(install, ref, trace_id, obligation_key=obligation_key,
                               occurrence=occurrence)
    return paths



# --- fixtures through the importer (the imported appointment IS the appointment under test) -----


def import_appointment(install: Any, aid: str, *, patient: str | None = None,
                       days: float = 3, insurance: dict[str, Any] | None = None,
                       trace_id: str = "trace-at71", coverage_source: str | None = None,
                       responses: dict[str, Any] | None = None) -> tuple[str, str]:
    """appointment envelope (first put -> pending v1) then insurance (present v2); returns the
    importer-bound (appointment_ref, patient). The insurance source identity is DISTINCT per
    appointment (`COV-<aid>` by default; identity = (entity, source_id) per tenant) and the
    block's coverage_id equals it. `responses`, when given, captures both gateway responses
    for the privacy sweep. Red until t217 exists."""
    patient = patient or sa.new_id()
    cov = coverage_source or f"COV-{aid}"
    block = dict(insurance) if insurance is not None else insurance_fields(cov)
    block["coverage_id"] = cov
    got = imp(install, env("appointment", appointment_fields(aid, patient, now_z(days * 86400)),
                           appointment_id=aid, source_id=aid, trace_id=trace_id))
    if responses is not None:
        responses[f"import.appointment.{aid}"] = got
    assert got["outcome"] == "applied", got
    ref = appointment_ref_for(install, aid)
    got = imp(install, env("insurance", block, appointment_id=aid, source_id=cov,
                           trace_id=trace_id))
    if responses is not None:
        responses[f"import.insurance.{aid}"] = got
    assert got["outcome"] == "applied", got
    return ref, patient


def av_setup_on(install: Any, ref: str, *, services: list[dict[str, Any]] | None = None
                ) -> None:
    """D3a context + published assessment on an existing enrolled appointment."""
    import test_d3c_slice1_postgres as s1

    c.seed_protected(install, d.q(install, "SELECT patient_id::text FROM {s}.m05_el_appointments"
                                           " WHERE appointment_ref = %s", (ref,))[0][0])
    if services is not None:
        assert d.outcome(d.services_put(install, ref, 1, services)) == "applied"
    d.sync(install, ref)
    assert d.outcome(d.reassess(install, ref, s1.at(-5))) == "published"


def pin_event(install: Any, event_id: str, pinned: str) -> None:
    """FIXTURE (E08b): give the E2 settlement's case event a constant id BEFORE any E5 op or
    case note references it, so the documentation obligation key is computable offline.
    Precondition asserted: no dependent rows yet (m05_el_doc_ops, m05_el_case_notes)."""
    for table, col in (("m05_el_doc_ops", "event_id"), ("m05_el_case_notes", "case_event_id")):
        (n,) = d.q(install, f"SELECT count(*) FROM {{s}}.{table} WHERE {col} = %s",
                   (event_id,))[0]
        assert int(n) == 0, (table, event_id)
    d.q(install, "UPDATE {s}.m05_el_case_events SET event_id = %s WHERE event_id = %s",
        (pinned, event_id))


def obligation_key_for(tenant: str, ref: str, otype: str, qtype: str,
                       scope: dict[str, Any]) -> str:
    """The D1 obligation key rule (`evaluator.py:738-751`), computed independently."""
    from haloflow.m05.assessment.canonical import digest as d1_digest

    return d1_digest({"schema": "d1.key.v1", "kind": "obligation", "tenant": tenant,
                      "clinic": tenant, "source_system": "haloflow-synthetic",
                      "appointment_id": ref, "type": otype, "question_type": qtype,
                      "scope": scope})



__all__ = ["BASELINE_TARGET", "D3C3_TARGET", "D3C3Install", "DECLARED", "GAP_REGISTER",
           "IMPORT_FN", "MARKER", "UNDECLARED_PATH", "doc", "doc_pass", "env", "imp",
           "settle_e2", "trace_paths"]
