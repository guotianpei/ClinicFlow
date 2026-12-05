"""Appointment verification D3c-1 test support (staff resolution; RED BY DESIGN on a648c45).

Governing: D3c-1 test packet v1 (sha256 8b6d4d0d...4108) + v1r1 delta (39cd310a...9271) +
Codex's freeze ruling `codex_d3c1-v1r1-freeze-ruling.md` (2026-12-03T02:32:59Z, ALIGN with
binding corrections); D3c-1 architecture v1 (50b86821...) + v1r1 delta (52e4bf5a...) + R4
routing correction (062dff4c...); D3c requirements v1 (1ea6b2f0...) with CR-1..CR-5;
OD-D3C1..3 (15c3754e...). Builds on D3b slice 3 (main a648c45, target t191). Synthetic only;
no live connector, model call, screen, real EHR or patient message.

D3C-1 INTERFACE PINS (what the D3c-1 source must provide; every row is class B until it
exists, except the rows marked CONTROL):

Registry / catalogue
- `build_synthetic_registry(include_el1..include_el5=True, include_d3a=True, include_d3b=True,
  include_d3c=True)` and the same flags on `build_synthetic_catalog`; `include_d3c` requires
  `include_el5` and `include_d3b` (ValueError otherwise) because D3c-1 extends E3a's create
  v3, E3b's v4 actions and E5's CHECK lists; `include_d3c=False` is the t191 baseline in the
  same composition (G02, G05g). D3c-1 units t192..t205, target 205 (`D3C_TARGET`); every
  t001..t191 unit identical. The runtime target is the registry's (205).
- t192 `m05_av_staff` (SQL): `m05_av_work_state` (PK (appointment_ref, obligation_key,
  occurrence); partial UNIQUE on the open occurrence; item_id uuid UNIQUE; source_event_id
  uuid UNIQUE NOT NULL; predecessor_occurrence; reopened_from; review_woken_at; closed rows
  immutable: BEFORE UPDATE trigger -> OCCURRENCE_CLOSED), `m05_av_contacts`,
  `m05_av_dispositions`, `m05_av_inconclusive`, `m05_av_staff_text`,
  `m05_av_staff_idempotency` (tuple includes `occurrence`); `m05_av_settings` +
  inconclusive_cap (DEFAULT 2) + channel_environments jsonb; the two item-kind CHECKs
  re-added with E5's list + AV_KINDS (DOC_KIND preserved); `m05_outcome_kinds` + 12 av rows;
  event types `m05_av_obligation_opened` and `m05_av_staff_action` (inactive; the D3c test
  profile activates them) with contracts and envelope allowlists; helpers (owner-only
  EXECUTE) `av_project_work`, `av_mark_stale`, `av_scope_verdict` (STABLE),
  `av_scope_on_refusal` (VOLATILE), `av_uuid_det` (IMMUTABLE), `av_obligation_canon`
  (the existing D3a `av_mark_stale` and `av_canon(jsonb)` are reused, not redefined).
- t193 `m05_av_publish_v2` (t158 body + projection; returns `opened[]`), t194
  `m05_create_item_v4` (v3 body + AV_KINDS in the step-1 list + the work-state link; a
  zero-row link update REFUSES `SOURCE_NOT_ELIGIBLE`), t195 `m05_av_staff_prepare`, t196
  `m05_av_staff_apply`, t197 `m05_av_packet`, t198 `m05_av_indicator`, t199/t200
  `m05_av_receive_v2`/`m05_av_reconciled_v2` (CREATE OR REPLACE: C1 count at settle),
  t201 `m05_av_claim_v3` (CREATE OR REPLACE: step 0 join, then `av_scope_verdict`),
  t202/t203 `m05_apply_action_v4`/`m05_prepare_action_v4` (V5_REQUIRED on av_* items),
  t204 `m05_av_inputs` (work.obligations[] state/contact/due/review + work.dispositions[];
  wraps the t186 av_request, slice-3 recovery preserved), t205 `m05_av_review_tick`.
- Statements (`D3C_STATEMENTS`): `m05.verification.publish_v2` and
  `m05.verification.create_item` under the NEW capability `m05.verification.publish`;
  `m05.verification.review_tick` under `m05.verification.worker`;
  `m05.verification.staff_prepare` / `staff_apply` (WRITE) and `packet` / `indicator`
  (READ) under `m05.staff`.
- Python: `haloflow.m05.av_worker.AppointmentVerificationPublisher(foundation)` admitting
  exactly `PUBLISH_CAPABILITIES = {m05.verification.worker, m05.verification.publish,
  m02.observation.append}`; `.publish(context, appointment_ref)` = publish_v2 ->
  one M02 observation per opened occurrence -> create_item per occurrence, one
  TransactionBinding. Result: `{outcome: 'published' | 'already_current', opened: [
  {obligation_key, occurrence, obligation_type, source_event_id, item_id,
  created_or_existing}], created: <count of 'created'>}` - `created` is NOT defaulted by
  the test (Codex red review: G05a). `av_runner` publishes through it on D3c registries.
  `AppointmentVerificationService.ALL_KEYS` does NOT gain publish_v2 (FUNCTION_UNKNOWN).
- Direct statement execution under a worker-only context refuses at the m01 statement
  layer: `CapabilityDenied(reason_code='STATEMENT_CAPABILITY_DENIED')` (gateway.py
  `_resolve_statement`), the SAME exception for a VALID command - pinned in G05d (red
  review: the catch must not accept malformed input or a missing statement key).

Identity (F6 as corrected by Codex: SHA-256 name-based = UUIDv8, RFC 9562 5.5)
- canonical = schema_key + U+001F + str(appointment_ref) + U+001F + obligation_key + U+001F
  + str(occurrence); id = first 16 bytes of sha256(NS_AV.bytes || utf8(canonical)) with
  byte 6 := (b & 0x0f) | 0x80 and byte 8 := (b & 0x3f) | 0x80. Python mirror: `det_id`.
  Namespace e11f1ac6-856c-5906-8f0a-12ff4a24cf03; test vector (schema 'tenant_a1b2c3d4',
  ref 00000000-0000-4000-8000-00000000a001, key '0'*64, occurrence 1) =
  be6ad3a9-602c-875f-b403-8db047550310 (Codex-verified; pinned in G03).

Observation (per opened occurrence)
- one `patient_events` row (the M02 table): event_type m05_av_obligation_opened v1;
  event_id = source_event_id; correlation_id = appointment_ref; producer_dedupe_key =
  'avobl:' + source_event_id.hex; top-level patient_id = m05_el_appointments.patient_id;
  metadata {appointment_ref, obligation_key, occurrence, obligation_type, patient_id};
  workload = W_TIMER (= the intake-map producer).

Staff authorization: actor principals are active m01 staff of the tenant with `act` access
(seeded through the staff admin gateway); `m05.clinic_confirm` = the m01 role `supervisor`
(or `clinic_admin`). FORBIDDEN before any read.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import os
import threading
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Final

import d3a_support as d
import d3b3_support as b3
import d3b_support as b
import m02_support
import sa_support as sa
import staff_support as st
from psycopg.types.json import Jsonb

D3C_TARGET: Final = 208
BASELINE_TARGET: Final = 191
AV_KINDS: Final = ("av_verification", "av_clarification", "av_disposition", "av_handoff_auth")
AV_OUTCOMES: Final = ("av_completed", "av_disposition", "av_ceased")
DISPOSITION_TYPES: Final = ("proceed_self_pay_acknowledged", "proceed_clinic_risk",
                            "reschedule", "cancel_visit")                   # OD-D3C1
CHANNELS: Final = ("payer_phone", "payer_portal", "payer_fax", "patient_provided",
                   "emr_record", "other")                                    # OD-D3C2
INCONCLUSIVE_CAP: Final = 2                                                  # OD-D3C3
PUBLISH_CAPABILITY: Final = "m05.verification.publish"
APPEND_CAPABILITY: Final = "m02.observation.append"
STAFF_CAPABILITY: Final = "m05.staff"
EVENT_OPENED: Final = "m05_av_obligation_opened"
EVENT_STAFF_ACTION: Final = "m05_av_staff_action"
NEW_GATEWAYS: Final = ("m05_av_publish_v2", "m05_create_item_v4", "m05_av_staff_prepare",
                       "m05_av_staff_apply", "m05_av_packet", "m05_av_indicator",
                       "m05_av_review_tick",
                       # OD-D3C1-4 (green v3): the D3c-aware staff action gateways
                       "m05_prepare_action_v5", "m05_apply_action_v5")
# OD-D3C1-4: t208 removes the runtime role's EXECUTE from the superseded v4 staff gateways
CLOSED_GATEWAYS: Final = ("m05_prepare_action_v4", "m05_apply_action_v4")
# `av_canon(jsonb)` and `av_mark_stale` already exist on main (D3a); D3c-1 reuses
# `av_mark_stale` and names its tuple encoder `av_obligation_canon`.
HELPERS: Final = ("av_project_work", "av_scope_verdict", "av_scope_on_refusal", "av_uuid_det",
                  "av_obligation_canon")
EXISTING_HELPERS: Final = ("av_mark_stale", "av_canon")
PRIVATE_TABLES: Final = ("m05_av_work_state", "m05_av_contacts", "m05_av_dispositions",
                         "m05_av_staff_text", "m05_av_staff_idempotency",
                         "m05_av_inconclusive")
NS_AV: Final = uuid.uuid5(uuid.NAMESPACE_URL, "haloflow:m05:av-obligation")
NS_AV_EXPECTED: Final = "e11f1ac6-856c-5906-8f0a-12ff4a24cf03"
F6_VECTOR: Final = ("tenant_a1b2c3d4", "00000000-0000-4000-8000-00000000a001", "0" * 64, 1,
                    "be6ad3a9-602c-875f-b403-8db047550310")
W_AV: Final = sa.W_TIMER
ST1: Final = "00000000-0000-4000-8000-0000000d3c01"
ST2: Final = "00000000-0000-4000-8000-0000000d3c02"
ST3: Final = "00000000-0000-4000-8000-0000000d3c03"     # supervisor: m05.clinic_confirm
ST4: Final = "00000000-0000-4000-8000-0000000d3c06"     # clinic_admin: m05.clinic_confirm
XT: Final = "00000000-0000-4000-8000-0000000a00ff"      # not staff of the tenant
MEMBER_ID: Final = "MEM-0001"
REFUSALS: Final = ("FORBIDDEN", "CONFLICT", "MALFORMED", "NOT_OPEN", "ACTION_NOT_AUTHORIZED",
                   "V5_REQUIRED", "IDEMPOTENCY_MISMATCH", "OCCURRENCE_CLOSED")


# --- identity (F6) --------------------------------------------------------------------------


def canonical(schema: str, ref: str, key: str, occurrence: int) -> str:
    return "\x1f".join((schema, str(ref), key, str(int(occurrence))))


def det_id(schema: str, ref: str, key: str, occurrence: int) -> str:
    """The Python mirror of `av_uuid_det(av_obligation_canon(...))` (UUIDv8 over SHA-256)."""
    digest = bytearray(hashlib.sha256(
        NS_AV.bytes + canonical(schema, ref, key, occurrence).encode("utf-8")).digest()[:16])
    digest[6] = (digest[6] & 0x0F) | 0x80
    digest[8] = (digest[8] & 0x3F) | 0x80
    return str(uuid.UUID(bytes=bytes(digest)))


def dedupe_key(source_event_id: str) -> str:
    return "avobl:" + uuid.UUID(source_event_id).hex


# --- registry / install ---------------------------------------------------------------------


def witness() -> bool:
    """Red-witness mode (test-side only, never CI): build on the t191 registry so every row
    reaches its NEXT missing interface after `include_d3c`."""
    return bool(os.environ.get("D3C_WITNESS"))


# The D3c-1 composition carries the eligibility chain E1..E5 (t118 create v3, t123/t124 the
# v4 actions, t128 the DOC_KIND CHECKs) UNDER the D3a/D3b units: the D3a/D3b suites run on
# E1+E2+D3 alone (155 units), which has neither `m05_create_item_v3` nor `m05_apply_action_v4`
# nor E5's CHECK lists - every D3c-1 pin that extends them needs them installed. FX1-FX5 are
# not included (they touch no item-kind CHECK; disclosed). `include_d3c` requires
# `include_el5` and `include_d3b` (ValueError otherwise).
E_CHAIN: Final = {"include_el1": True, "include_el2": True, "include_el3a": True,
                  "include_el3b": True, "include_el4": True, "include_el5": True}


def d3c_registry() -> Any:
    from haloflow.synthetic.composition import build_synthetic_registry

    if witness():
        return build_synthetic_registry(**E_CHAIN, include_d3a=True, include_d3b=True)
    return build_synthetic_registry(**E_CHAIN, include_d3a=True, include_d3b=True,
                                    include_d3c=True)


def d3c_catalog() -> Any:
    from haloflow.synthetic.composition import build_synthetic_catalog

    if witness():
        return build_synthetic_catalog(**E_CHAIN, include_d3a=True, include_d3b=True)
    return build_synthetic_catalog(**E_CHAIN, include_d3a=True, include_d3b=True,
                                   include_d3c=True)


def baseline_registry() -> Any:
    """The t191 baseline (main a648c45) in the D3c composition (E1..E5 + D3a + D3b, 173
    units): `include_d3c=False` on the D3c tree, the same call without the flag on a tree
    that lacks it. Asserted to be target 191 either way."""
    from haloflow.synthetic.composition import build_synthetic_registry

    try:
        registry = build_synthetic_registry(**E_CHAIN, include_d3a=True, include_d3b=True,
                                            include_d3c=False)
    except TypeError:
        registry = build_synthetic_registry(**E_CHAIN, include_d3a=True, include_d3b=True)
    assert int(registry.target_version) == BASELINE_TARGET, registry.target_version
    return registry


def d3c_supported() -> frozenset[int]:
    return frozenset({int(d3c_registry().target_version)})


class D3CInstall(b.D3BInstall):
    """A synthetic tenant at the D3c-1 target (t205)."""

    @property
    def runtime_target(self) -> int:            # the E3a drain composes the install's own
        return int(d3c_registry().target_version)

    def runtime_registry(self) -> Any:
        return d3c_registry()

    def runtime_catalog(self) -> Any:
        return d3c_catalog()

    def require(self) -> None:
        if not self._attempted:
            self._attempted = True
            try:
                import el2_support as e2
                import sh2_support as sh2
                import si_support as si
                from staff_support import staff_manifest

                registry = d3c_registry()
                m02_support.provision_sync(self.ids, registry, self.tenant,
                                           supported=frozenset({int(registry.target_version)}),
                                           manifest=staff_manifest())
                sa.admin(self, sa.SA_TEST_PROFILE_SQL.format(schema=self.schema))
                sa.admin(self, si.si_test_profile_sql().format(schema=self.schema))
                apply_e_chain_profiles(self)
                sh2.settings_raw(self, clinic_display_name=sh2.CLINIC, clinic_tz=e2.NY)
                if not witness():
                    assert int(registry.target_version) == D3C_TARGET, registry.target_version
            except Exception as error:  # noqa: BLE001 - reported in each row's body
                self._error = error
        if self._error is not None:
            code = getattr(self._error, "reason_code", None)
            raise AssertionError(
                f"D3c-1 test installation failed: {type(self._error).__name__}"
                + (f" ({code})" if code else "")
            ) from self._error


class BaselineInstall(b.D3BInstall):
    """A synthetic tenant provisioned at the t191 baseline, for the upgrade rows."""

    runtime_target: int = BASELINE_TARGET

    def runtime_registry(self) -> Any:
        return baseline_registry()

    def runtime_catalog(self) -> Any:
        from haloflow.synthetic.composition import build_synthetic_catalog

        return build_synthetic_catalog(**E_CHAIN, include_d3a=True, include_d3b=True)

    def require(self) -> None:
        if not self._attempted:
            self._attempted = True
            try:
                import el2_support as e2
                import sh2_support as sh2
                import si_support as si
                from staff_support import staff_manifest

                registry = baseline_registry()
                m02_support.provision_sync(self.ids, registry, self.tenant,
                                           supported=frozenset({int(registry.target_version)}),
                                           manifest=staff_manifest())
                sa.admin(self, sa.SA_TEST_PROFILE_SQL.format(schema=self.schema))
                sa.admin(self, si.si_test_profile_sql().format(schema=self.schema))
                apply_e_chain_profiles(self)
                sh2.settings_raw(self, clinic_display_name=sh2.CLINIC, clinic_tz=e2.NY)
            except Exception as error:  # noqa: BLE001
                self._error = error
        if self._error is not None:
            raise AssertionError(f"t191 baseline installation failed: "
                                 f"{type(self._error).__name__}") from self._error


def apply_e_chain_profiles(install: Any) -> None:
    """The E3a test profile (the resolution profile and the case event activation + intake
    map), as `EL3AInstall.require` applies them - the D3 tenants carry the E chain here."""
    import el3a_support as e3

    from haloflow.synthetic.composition import RESOLUTION_PROFILE_SQL

    sa.admin(install, RESOLUTION_PROFILE_SQL.format(schema=install.schema))
    sa.admin(install, e3.el3a_profile_sql().format(schema=install.schema))
    # GREEN (disclosed): the D3c TEST profile - the two AV event types activated and the four
    # intake-map rows (the E3a precedent: the migration leaves event types inactive) - applied
    # to a tenant provisioned at the D3c target only (never the t191 baseline tenant)
    if int(getattr(install, "runtime_target", 0)) == D3C_TARGET and not witness():
        from haloflow.m05.av_staff_units import D3C_TEST_PROFILE_SQL

        sa.admin(install, D3C_TEST_PROFILE_SQL.format(schema=install.schema))


def module_install(request: Any, ids: m02_support.Identities,
                   reset: Callable[[tuple[str, str]], None], label: str) -> Iterator[D3CInstall]:
    tenant = m02_support.tenant_for(f"{request.module.__name__}:{label}")
    reset(tenant)
    try:
        yield D3CInstall(ids, tenant)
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


def upgrade_to_d3c(install: Any) -> None:
    """The M01 lifecycle upgrade t191 -> t205 (G02)."""
    from staff_support import staff_manifest

    from haloflow.m01.provisioning import TenantMigrationRunner

    runner = TenantMigrationRunner(m02_support._connection_factory(  # noqa: SLF001
        install.ids.logins[sa.MIGRATOR]), d3c_registry(), manifest=staff_manifest())
    asyncio.run(runner.apply(tenant_id=install.tenant_id, schema_key=install.schema))


def seed_staff(install: Any) -> None:
    """ST1, ST2, ST3 as active staff with read/act through the staff admin gateway; ST3 also
    holds the m01 role `supervisor`, which D3c-1 binds as the `m05.clinic_confirm` capability
    (no new m01 role; the role grant uses the same fixture escape hatch as `ensure_admin`).
    XT is deliberately not seeded (K05, P04c)."""
    from psycopg import sql

    for actor in (ST1, ST2, ST3, ST4):
        st.seed_staff(install, actor, name=f"D3c staff {actor[-2:]}")
    for actor, role in ((ST3, "supervisor"), (ST4, "clinic_admin")):   # green v2: both roles
        st.admin_rows(install, sql.SQL(
            "INSERT INTO {}.m01_staff_roles (staff_id, role, granted_by, granted_at)"
            " VALUES (%s, %s, 'fixture', clock_timestamp()) ON CONFLICT DO NOTHING"
        ).format(sql.Identifier(install.schema)), (actor, role))


# --- the D3c fixture policy (clinic obligation rules; D1 rules unchanged) -------------------------


def _rule(rule_id: str, when: dict[str, Any], then: dict[str, Any], unknown: dict[str, Any], *,
          types: tuple[str, ...], priority: int = 50) -> dict[str, Any]:
    return {"rule_id": rule_id, "version": 1, "criterion": "obligation",
            "question_types": list(types), "priority": priority, "depends_on": [],
            "when": when, "then": then, "unknown": unknown}


def _eq(path: str, value: Any) -> dict[str, Any]:
    return {"op": "eq", "left": {"op": "field", "path": path},
            "right": {"op": "lit", "value": value}}


OBLIGATION_RULES: Final = (
    # the D1 reference family rules (tests/m05/assessment/test_d1_families.py), restated:
    # the clinic policy that opens disposition / handoff / clarification / review obligations
    _rule("OBL-DISPOSE", _eq("question.finding", "inactive"),
          {"outcome": "disposition", "queue": "clinic"},
          {"outcome": "unresolved", "reason": "finding_unknown"}, types=("M",)),
    _rule("OBL-HANDOFF", _eq("question.finding", "required"),
          {"outcome": "handoff_auth", "queue": "authorization"},
          {"outcome": "unresolved", "reason": "finding_unknown"}, types=("A",)),
    _rule("OBL-CLARIFY", _eq("question.applicability", "unresolved"),
          {"outcome": "clarification", "queue": "verification"},
          {"outcome": "unresolved", "reason": "applicability_unknown"}, types=("policy",)),
    # GREEN (disclosed): `present(obligation.review)` first - without it a question with no
    # review set evaluates Unknown and the `unknown` branch (`waiting`) would make every
    # automatic question staff work (the D1 Kleene semantics; test fixture only)
    _rule("OBL-REVIEW", {"op": "and", "args": [
                             {"op": "present", "path": "obligation.review"},
                             {"op": "ge", "left": {"op": "field", "path": "evaluation_instant"},
                              "right": {"op": "field", "path": "obligation.review"}}]},
          {"outcome": "review_due", "queue": "verification"},
          {"outcome": "waiting", "reason": "review_not_set"}, types=("*",), priority=60),
)
# OBL-REVIEW sits at priority 60: at one priority, matched rules with different outputs are
# a configuration conflict and D1 fails closed (evaluator._select), and its `unknown`
# branch (no review set -> `waiting`) would otherwise tie with OBL-DISPOSE / OBL-HANDOFF.


def policy_bundle(types: tuple[str, ...] = ("M", "B", "N")) -> dict[str, Any]:
    """The slice-3 bundle (`b3.policy_bundle`) plus the four clinic obligation rules above;
    `ACT-PRI` order unchanged. Every D3c-1 row uses this bundle (disclosed fixture policy)."""
    bundle = b3.policy_bundle(types)
    present = {r.get("rule_id") for r in bundle["rules"]}
    bundle["rules"] = [*bundle["rules"], *(r for r in OBLIGATION_RULES
                                           if r["rule_id"] not in present)]
    return bundle


# --- gateway wrappers --------------------------------------------------------------------------


def actor_cmd(actor: str, **fields: Any) -> dict[str, Any]:
    return {"schema_version": 1, **fields, "attribution": sa.attribution(actor, kind="actor")}


def staff_prepare(install: Any, ref: str, key: str, action: str, actor: str = ST1,
                  **extra: Any) -> dict[str, Any]:
    return sa.call(install, "m05_av_staff_prepare", actor_cmd(
        actor, appointment_ref=ref, obligation_key=key, action=action, **extra))


def staff_apply(install: Any, ref: str, key: str, action: str, token: Any, body: dict[str, Any],
                actor: str = ST1, idempotency_key: str | None = None) -> dict[str, Any]:
    """GREEN (disclosed): through the real staff service (`haloflow.m05.av_staff`), which
    runs the `m05_av_staff_apply` gateway and appends the `m05_av_staff_action` observation
    in ONE transaction (M02's append is runtime-only, so the SQL gateway cannot). Database
    refusals surface as the psycopg error `code_of` reads."""
    async def run_apply() -> dict[str, Any]:
        async with staff_runtime(install, actor) as (svc, ctx):
            return dict(await svc.apply(await ctx(), appointment_ref=ref, obligation_key=key,
                                        action=action, token=token, body=body,
                                        idempotency_key=idempotency_key
                                        or f"idem-{uuid.uuid4().hex[:12]}"))
    return asyncio.run(run_apply())


def packet(install: Any, ref: str, key: str, actor: str = ST1) -> dict[str, Any]:
    return sa.call(install, "m05_av_packet", actor_cmd(actor, appointment_ref=ref,
                                                       obligation_key=key))


def indicator(install: Any, ref: str, actor: str = ST1) -> dict[str, Any]:
    return sa.call(install, "m05_av_indicator", actor_cmd(actor, appointment_ref=ref))


def review_tick(install: Any, limit: int = 100) -> dict[str, Any]:
    return d.gw(install, "m05_av_review_tick", limit=limit)


def publish_v2_sql(install: Any, ref: str, assessment: dict[str, Any], *, fingerprint: str,
                   instant: str, generation: int) -> dict[str, Any]:
    return d.gw(install, "m05_av_publish_v2", appointment_ref=ref, assessment=assessment,
                input_fingerprint=fingerprint, evaluation_instant=instant,
                read_generation=generation)


def reconciled_v2(install: Any, attempt_id: str, worker: str, epoch: int, found: str,
                  result: dict[str, Any] | None = None) -> dict[str, Any]:
    """t189 `m05_av_reconciled_v2` (replaced at t200 with the C1 count at settle); the
    slice-2 `b.reconciled` field set (transport named, authoritative)."""
    fields: dict[str, Any] = {"attempt_id": attempt_id, "worker": worker, "lease_epoch": epoch,
                              "found": found, "send_transport": b.SIM_TRANSPORT,
                              "authoritative": True}
    if result is not None:
        fields["result"] = result
    return d.gw(install, "m05_av_reconciled_v2", **fields)


def reconciled_v2_in(conn: Any, install: Any, attempt_id: str, worker: str, epoch: int,
                     found: str, result: dict[str, Any]) -> dict[str, Any]:
    return d.gw_in(conn, install, "m05_av_reconciled_v2", attempt_id=attempt_id, worker=worker,
                   lease_epoch=epoch, found=found, send_transport=b.SIM_TRANSPORT,
                   authoritative=True, result=result)


def create_item(install: Any, source_event_id: str, kind: str, *,
                principal: str = W_AV, principal_kind: str = "workload") -> dict[str, Any]:
    command = {"schema_version": 1, "source_event_id": source_event_id, "item_kind": kind,
               "attribution": sa.attribution(principal, kind=principal_kind)}
    return sa.call(install, "m05_create_item_v4", command)


def v3_create_item(install: Any, source_event_id: str, kind: str) -> dict[str, Any]:
    command = {"schema_version": 1, "source_event_id": source_event_id, "item_kind": kind,
               "attribution": sa.attribution(W_AV)}
    return sa.call(install, "m05_create_item_v3", command)


def prepare_and_apply(install: Any, ref: str, key: str, action: str, body: dict[str, Any],
                      actor: str = ST1, idempotency_key: str | None = None) -> dict[str, Any]:
    tok = staff_prepare(install, ref, key, action, actor)["token"]
    return staff_apply(install, ref, key, action, tok, body, actor, idempotency_key)


def code_of(thunk: Callable[[], Any]) -> str:
    """The closed refusal code of a gateway call (P0001 message), or 'ok'."""
    import psycopg

    try:
        got = thunk()
    except psycopg.Error as error:
        diag = getattr(error, "diag", None)
        return str(diag.message_primary if diag is not None else error).split(":")[0]
    if isinstance(got, dict) and got.get("outcome") in REFUSALS:
        return str(got["outcome"])
    return "ok"


# --- durable-state readers -----------------------------------------------------------------------


def work_state(install: Any, ref: str) -> list[dict[str, Any]]:
    cols = ("obligation_key", "occurrence", "item_id", "source_event_id", "state",
            "waiting_reason", "review_at", "review_woken_at", "owner", "queue", "version",
            "closed_basis", "closed_reason", "predecessor_occurrence", "reopened_from")
    rows = d.q(install, "SELECT " + ", ".join(cols) + " FROM {s}.m05_av_work_state"
               " WHERE appointment_ref = %s ORDER BY obligation_key, occurrence", (ref,))
    return [dict(zip(cols, (str(v) if isinstance(v, uuid.UUID) else v for v in r), strict=True))
            for r in rows]


def av_items(install: Any, ref: str | None = None) -> list[tuple[str, str, str, str | None, int]]:
    """(item_id, source_event_id, item_kind, outcome_code, version) of every av_* item."""
    rows = d.q(install, "SELECT item_id::text, source_event_id::text, item_kind, outcome_code,"
               " version FROM {s}.m05_followup_items WHERE item_kind = ANY(%s::text[])"
               " ORDER BY created_at", (list(AV_KINDS),))
    if ref is not None:
        wanted = {w["source_event_id"] for w in work_state(install, ref)}
        rows = [r for r in rows if r[1] in wanted]
    return [(str(r[0]), str(r[1]), str(r[2]), r[3], int(r[4])) for r in rows]


def items_of_kinds(install: Any, kinds: list[str]) -> list[tuple[str, str]]:
    """(item_id, item_kind) of every follow-up item of the given kinds - the same read shape
    as `av_items` (`= ANY(%s::text[])` with a list), usable on t191 for any kind (C00)."""
    rows = d.q(install, "SELECT item_id::text, item_kind FROM {s}.m05_followup_items WHERE"
               " item_kind = ANY(%s::text[]) ORDER BY created_at", (list(kinds),))
    return [(str(r[0]), str(r[1])) for r in rows]


def event_type_states(install: Any, types: list[str]) -> dict[str, bool]:
    """{event_type: is_active} for the named event types (absent names are absent keys)."""
    rows = d.q(install, "SELECT event_type, is_active FROM {s}.event_types WHERE event_type"
               " = ANY(%s::text[])", (list(types),))
    return {str(r[0]): bool(r[1]) for r in rows}


def create_item_calls(install: Any) -> int:
    """Counted TEST seam (D3c pin): `m05_av_test_counter('create_item_calls')` = the number
    of `m05_create_item_v4` invocations on the tenant (any outcome)."""
    return int(d.q(install, "SELECT {s}.m05_av_test_counter('create_item_calls')")[0][0])


def events_for(install: Any, ids: list[str]) -> list[dict[str, Any]]:
    if not ids:
        return []
    rows = d.q(install, "SELECT event_id::text, event_type, producer_dedupe_key,"
               " patient_id::text, workload_id::text, correlation_id::text FROM"
               " {s}.patient_events WHERE event_id = ANY(%s::uuid[]) ORDER BY event_id", (ids,))
    return [dict(zip(("event_id", "event_type", "producer_dedupe_key", "patient_id",
                      "workload_id", "correlation_id"), r, strict=True)) for r in rows]


def contacts(install: Any, ref: str) -> list[tuple[Any, ...]]:
    return d.q(install, "SELECT obligation_key, channel, claim_level, awaiting_reply, actor"
               " FROM {s}.m05_av_contacts WHERE appointment_ref = %s ORDER BY contact_id", (ref,))


def dispositions(install: Any, ref: str) -> list[tuple[Any, ...]]:
    return d.q(install, "SELECT context_revision, type, reason_digest, closes, remaining FROM"
               " {s}.m05_av_dispositions WHERE appointment_ref = %s ORDER BY disposition_id",
               (ref,))


def staff_text(install: Any, ref: str) -> list[tuple[Any, ...]]:
    return d.q(install, "SELECT obligation_key, occurrence, kind, body FROM {s}.m05_av_staff_text"
               " WHERE appointment_ref = %s ORDER BY text_id", (ref,))


def staff_text_bindings(install: Any, ref: str) -> list[tuple[Any, ...]]:
    """(occurrence, body, contact occurrence, contact idempotency_key) per limitation text."""
    return d.q(install, "SELECT t.occurrence, t.body, c.occurrence, c.idempotency_key FROM"
               " {s}.m05_av_staff_text t LEFT JOIN {s}.m05_av_contacts c ON c.contact_id ="
               " t.contact_id WHERE t.appointment_ref = %s AND t.kind = 'limitations'"
               " ORDER BY t.text_id", (ref,))


def item_row(install: Any, item_id: str) -> tuple[Any, ...]:
    (row,) = d.q(install, "SELECT state, assignee_id::text, outcome_code, version FROM"
                 " {s}.m05_followup_items WHERE item_id = %s", (item_id,))
    return row


def item_history(install: Any, item_id: str) -> list[tuple[Any, ...]]:
    return d.q(install, "SELECT seq, action, actor_id::text, before::text, after::text FROM"
               " {s}.m05_followup_history WHERE item_id = %s ORDER BY seq", (item_id,))


def item_transitions(install: Any, item_id: str) -> list[dict[str, Any]]:
    cols = ("occurrence", "from_version", "to_version", "from_state", "to_state", "assignee_id",
            "outcome_code", "basis", "attributed_to")
    rows = d.q(install, "SELECT " + ", ".join(cols) + " FROM {s}.m05_av_item_transitions WHERE"
               " item_id = %s ORDER BY transition_id", (item_id,))
    return [dict(zip(cols, (str(v) if isinstance(v, uuid.UUID) else v for v in r), strict=True))
            for r in rows]


def staff_evidence(install: Any, ref: str) -> list[dict[str, Any]]:
    rows = d.q(install, "SELECT seq, question_key, lineage_key, source_version, content FROM"
               " {s}.m05_av_evidence WHERE appointment_ref = %s AND lineage_key LIKE 'staff:%%'"
               " ORDER BY seq", (ref,))
    return [dict(zip(("seq", "question_key", "lineage_key", "source_version", "content"),
                     r, strict=True)) for r in rows]


def inconclusive(install: Any, ref: str) -> list[tuple[Any, ...]]:
    return d.q(install, "SELECT question_key, operation_ref, count, attempt_ids,"
               " exhausted_reason FROM {s}.m05_av_inconclusive WHERE appointment_ref = %s"
               " ORDER BY operation_ref", (ref,))


def idempotency_rows(install: Any, ref: str) -> int:
    return int(d.q(install, "SELECT count(*) FROM {s}.m05_av_staff_idempotency"
                   " WHERE appointment_ref = %s", (ref,))[0][0])


def audit_count(install: Any, ref: str, kind: str) -> int:
    return int(d.q(install, "SELECT count(*) FROM {s}.m05_av_audit WHERE appointment_ref = %s"
                   " AND kind = %s", (ref, kind))[0][0])


def table_counts(install: Any, tables: tuple[str, ...]) -> dict[str, int]:
    return {t: int(d.q(install, "SELECT count(*) FROM {s}." + t)[0][0]) for t in tables}


def execute_set(install: Any) -> set[tuple[str, str]]:
    """(proname, identity args) of every av / create-item / staff-action function with
    runtime EXECUTE (the staff-action family added for OD-D3C1-4's t208 closure)."""
    rows = d.q(install, "SELECT p.proname, pg_get_function_identity_arguments(p.oid) FROM"
               " pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = %s"
               " AND p.proname ~ '^(m05_av_|av_|m05_create_item_|m05_prepare_action_"
               "|m05_apply_action_)' AND"
               " has_function_privilege('haloflow_runtime', p.oid, 'EXECUTE')",
               (install.schema,))
    return {(str(r[0]), str(r[1])) for r in rows}


def all_functions(install: Any) -> set[str]:
    rows = d.q(install, "SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid ="
               " p.pronamespace WHERE n.nspname = %s AND p.proname ~"
               " '^(m05_av_|av_|m05_create_item_)'", (install.schema,))
    return {str(r[0]) for r in rows}


def table_privilege(install: Any, table: str) -> bool:
    (row,) = d.q(install, "SELECT has_table_privilege('haloflow_runtime', %s, 'SELECT') OR"
                 " has_table_privilege('haloflow_runtime', %s, 'INSERT') OR"
                 " has_table_privilege('haloflow_runtime', %s, 'UPDATE') OR"
                 " has_table_privilege('haloflow_runtime', %s, 'DELETE')",
                 tuple(f"{install.schema}.{table}" for _ in range(4)))
    return bool(row[0])


def check_constraint(install: Any, name: str) -> str:
    (row,) = d.q(install, "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c JOIN"
                 " pg_namespace n ON n.oid = c.connamespace WHERE n.nspname = %s AND"
                 " c.conname = %s", (install.schema, name))
    return str(row[0])


def settings(install: Any) -> dict[str, Any]:
    (row,) = d.q(install, "SELECT inconclusive_cap, channel_environments FROM {s}.m05_av_settings")
    return {"inconclusive_cap": row[0], "channel_environments": row[1]}


def set_channel_environment(install: Any, channel: str, environment: str) -> None:
    d.q(install, "UPDATE {s}.m05_av_settings SET channel_environments ="
        " COALESCE(channel_environments, '{{}}'::jsonb) || %s", (Jsonb({channel: environment}),))


# --- protected durable state (W07/G04 primary control; Codex red review) ----------------------

# Every coverage, patient-channel, outbound-message and EHR write-back table a staff action or
# publisher pass must never touch - by VALUE and row identity, not by count (an in-place
# update keeps the count). Only the tables present in the installed schema are snapshotted;
# the snapshot records which, so a composition without a table is visible, not silent.
PROTECTED_TABLES: Final = ("m05_el_coverage", "m05_el_appointments", "m05_av_contexts",
                           "m05_patient_contacts", "m05_contact_state", "m05_appointments",
                           "m05_reminder_windows", "m05_contact_entries", "m05_outbound_ops",
                           "m05_outbound_schedule", "m05_outbound_send_tickets",
                           "m05_outbound_render_inputs", "m05_writeback_ops",
                           "m05_writeback_permits", "m05_writeback_baselines")


def protected_tables_present(install: Any) -> tuple[str, ...]:
    rows = d.q(install, "SELECT table_name FROM information_schema.tables WHERE table_schema"
               " = %s AND table_name = ANY(%s) ORDER BY table_name",
               (install.schema, list(PROTECTED_TABLES)))
    return tuple(str(r[0]) for r in rows)


def protected_snapshot(install: Any) -> dict[str, tuple[str, ...]]:
    """{table: every row as ordered JSON text} for the protected tables present - a value and
    identity oracle (a changed column, a replaced row or a new row all differ)."""
    out: dict[str, tuple[str, ...]] = {}
    for table in protected_tables_present(install):
        rows = d.q(install, "SELECT row_to_json(t)::text FROM {s}." + table + " t ORDER BY 1")
        out[table] = tuple(str(r[0]) for r in rows)
    return out


def seed_protected(install: Any, patient: str) -> str:
    """Representative patient-channel records for the appointment's patient
    (`m05_patient_contacts`, `m05_contact_state`), seeded as fixture rows (the directory
    gateway is not executable by the D3 test role on these tenants); the coverage row and the
    context row already exist from enrolment and sync. Returns the phone."""
    from psycopg import sql

    phone = sa.fresh_phone()
    sa.admin(install, sql.SQL(
        "INSERT INTO {s}.m05_patient_contacts (phone, patient_id) VALUES (%s, %s::uuid)"
    ).format(s=sql.Identifier(install.schema)), (phone, patient))
    sa.admin(install, sql.SQL(
        "INSERT INTO {s}.m05_contact_state (phone, opted_out) VALUES (%s, false)"
        " ON CONFLICT DO NOTHING").format(s=sql.Identifier(install.schema)), (phone,))
    return phone


def guarded(install: Any, thunk: Callable[[], Any]) -> Any:
    """Run one staff action or publisher pass and assert the protected tables are
    byte-identical before and after (W07/G04 primary control)."""
    before = protected_snapshot(install)
    assert before, "no protected table present"
    assert any(before.get(t) for t in ("m05_el_coverage", "m05_patient_contacts")), before
    got = thunk()
    after = protected_snapshot(install)
    assert after == before, {t: (before.get(t), after.get(t)) for t in set(before) | set(after)
                             if before.get(t) != after.get(t)}
    return got


# --- C1 accounting (baseline after M; attempts and receipts by id; Codex red review) --------------


@dataclass(frozen=True)
class Baseline:
    """Attempt ids and payer receipt ids present when the prerequisite M settled; every C1
    assertion counts what is NEW relative to this and names it by question / operation."""
    attempts: frozenset[str]
    receipts: frozenset[str]


def baseline(install: Any, ref: str, payer: Any) -> Baseline:
    return Baseline(frozenset(str(a[0]) for a in b.attempts_of(install, ref)),
                    frozenset(str(k) for k in payer.receipts))


def attempts_for(install: Any, ref: str, key: str, base: Baseline | None = None
                 ) -> list[tuple[str, str, str]]:
    """(attempt_id, state, operation_ref) of the question's attempts in creation order,
    excluding the baseline's."""
    rows = d.q(install, "SELECT attempt_id::text, state, operation_ref FROM {s}.m05_av_attempts"
               " WHERE appointment_ref = %s AND question_key = %s ORDER BY created_at,"
               " attempt_id", (ref, key))
    return [(str(r[0]), str(r[1]), str(r[2])) for r in rows
            if base is None or str(r[0]) not in base.attempts]


def new_receipts(payer: Any, base: Baseline, operation_ref: str | None = None) -> dict[str, str]:
    """{attempt_id: operation_ref} of the payer receipts not in the baseline, each identified
    through the accepted request it answered (optionally only one operation)."""
    ops = {aid: str(req["operation_ref"]) for aid, req in payer.requests}
    out = {str(k): ops[str(k)] for k in payer.receipts if str(k) not in base.receipts}
    assert all(v for v in out.values()), out                   # every receipt has its request
    if operation_ref is not None:
        out = {k: v for k, v in out.items() if v == operation_ref}
    return out


def race(install: Any, calls: list[Callable[[Any], Any]], *, lock_timeout: str = "10s"
         ) -> list[Any]:
    """Synchronized INDEPENDENT sessions: every call runs on its own runtime connection in
    its own transaction, released together at a barrier; returns the outcomes in call order
    and re-raises the first thread error. Asserts the calls genuinely overlapped (every call
    started before the first one finished)."""
    n = len(calls)
    barrier = threading.Barrier(n)
    results: list[Any] = [None] * n
    started: list[float] = [0.0] * n
    finished: list[float] = [0.0] * n
    errors: list[BaseException] = []

    def runner(i: int, fn: Callable[[Any], Any]) -> None:
        try:
            with sa.runtime_conn(install) as conn:
                conn.execute(f"SET lock_timeout = '{lock_timeout}'")
                with conn.transaction():
                    barrier.wait(10)
                    started[i] = time.monotonic()
                    results[i] = fn(conn)
                    finished[i] = time.monotonic()
        except BaseException as error:  # noqa: BLE001 - re-raised in the caller
            errors.append(error)
            barrier.abort()                         # release the others (BrokenBarrierError)

    threads = [threading.Thread(target=runner, args=(i, fn)) for i, fn in enumerate(calls)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    if errors:
        raise errors[0]
    assert max(started) <= min(finished), (started, finished)
    return results


# --- the simulated payer with the ordinary `inconclusive` answer (C1) ---------------------------


class SimPayerC1(b3.SimPayer3):
    """Slice-3 payer plus the script kinds `inconclusive` / `inconclusive_reply_lost`: an
    answered result whose finding for the request's own question is the explicit
    `inconclusive` (settle v2 accepts it for every type and, on main, settles it as evidence
    only - the C1 target behaviour counts it; the negative-N escalation is untouched). The
    result comes from `b3.result_for`, the same generator `FileSimPayer` uses (C04)."""

    async def submit(self, attempt_id: str, request: Any) -> Any:
        op = str(request["operation_ref"])
        n = self._per_op.get(op, 0) + 1
        kind = self.script.get((op, n))
        if kind not in ("inconclusive", "inconclusive_reply_lost"):
            return await super().submit(attempt_id, request)
        self.submits.append(str(attempt_id))
        self._per_op[op] = n
        result = b3.result_for("inconclusive", dict(request))   # one generator (FileSimPayer too)
        async with self._lock:
            self.requests.append((str(attempt_id), dict(request)))
            self.receipts[str(attempt_id)] = result
        if kind == "inconclusive_reply_lost":           # receipt written, reply lost (C05)
            raise TimeoutError()
        return dict(result)


# --- the publisher (F7) ---------------------------------------------------------------------------


@asynccontextmanager
async def publisher_runtime(install: Any, *, caps: frozenset[str] | None = None,
                            kind: str = "workload") -> AsyncIterator[tuple[Any, Any, Any]]:
    """Yields (AppointmentVerificationPublisher, AppointmentVerificationService, context
    factory) on the D3c registry; `caps` defaults to PUBLISH_CAPABILITIES."""
    from uuid import NAMESPACE_URL, uuid5

    import service_support as sv

    from haloflow.m01.activation import ActivationPolicy
    from haloflow.m01.context import CorrelationSource, Principal, PrincipalKind, TrustedSource
    from haloflow.m01.control_store import PsycopgControlStore
    from haloflow.m01.pool import TenantPool
    from haloflow.m01.runtime import TenantRuntimeDependencies, compose_tenant_runtime
    from haloflow.m02.observation import EventFoundation
    from haloflow.m05.av_statements import WORKER_CAPABILITY
    from haloflow.m05.av_worker import AppointmentVerificationService

    worker_module = importlib.import_module("haloflow.m05.av_worker")
    publisher_cls = worker_module.AppointmentVerificationPublisher
    capabilities = caps if caps is not None else frozenset(
        {WORKER_CAPABILITY, PUBLISH_CAPABILITY, APPEND_CAPABILITY})
    pool = TenantPool(install.ids.logins[sa.RUNTIME], min_size=1, max_size=3)
    await pool.open()
    try:
        rt = compose_tenant_runtime(
            TenantRuntimeDependencies(
                pool=pool, control_store=PsycopgControlStore(pool),
                migrator_connect=sv._factory(install.ids.logins[sa.MIGRATOR]),
                provisioner_connect=sv._factory(install.ids.logins["haloflow_provisioner"])),
            registry=install.runtime_registry(), catalog=install.runtime_catalog(),
            supported_schema_versions=frozenset({int(install.runtime_target)}),
            activation_policy=ActivationPolicy.ENFORCE)

        async def context() -> Any:
            return await rt.resolver.resolve(
                principal=Principal(kind=PrincipalKind.WORKLOAD if kind == "workload"
                                    else PrincipalKind.ACTOR,
                                    id=W_AV if kind == "workload" else ST1,
                                    auth_method="test",
                                    authorized_tenant_ids=frozenset({install.tenant[0]}),
                                    capabilities=capabilities),
                tenant_hint=install.tenant[0], purpose="operations", capabilities=capabilities,
                source=TrustedSource.WORKER,
                execution_id=uuid5(NAMESPACE_URL, f"haloflow-test:d3c:{uuid.uuid4()}"),
                correlation_id=uuid.uuid4(),
                correlation_source=CorrelationSource.TRUSTED_INFRASTRUCTURE)

        foundation = EventFoundation(rt.gateway, producer_service=sa.PRODUCER)
        yield publisher_cls(foundation), AppointmentVerificationService(foundation), context
    finally:
        await pool.close()


def publish(install: Any, ref: str, *, caps: frozenset[str] | None = None,
            kind: str = "workload") -> dict[str, Any]:
    """One publisher pass (snapshot -> evaluate -> publish_v2 -> observations -> items) through
    the real publisher; returns its result dict (or {'refused': code})."""
    async def body() -> dict[str, Any]:
        async with publisher_runtime(install, caps=caps, kind=kind) as (pub, _svc, ctx):
            try:
                return dict(await pub.publish(await ctx(), uuid.UUID(ref)))
            except Exception as error:  # noqa: BLE001 - the refusal code is the assertion
                code = getattr(error, "code", None) or getattr(error, "args", [""])[0]
                return {"refused": str(code), "error": type(error).__name__}
    return asyncio.run(body())


def runner_pass(install: Any, ref: str) -> dict[str, Any]:
    """The normal runner pass on the D3c registry (`av_runner` publishes through the
    publisher); the test counts publisher calls with `publisher_calls`. GREEN (disclosed):
    the runner holds no gateway, so the pass receives the publisher it publishes through."""
    async def body() -> dict[str, Any]:
        runner = importlib.import_module("haloflow.m05.av_runner")
        async with publisher_runtime(install) as (pub, _svc, ctx):
            return dict(await runner.reassess_one(await ctx(), uuid.UUID(ref), publisher=pub))
    return asyncio.run(body())


@asynccontextmanager
async def staff_runtime(install: Any, actor: str
                        ) -> AsyncIterator[tuple[Any, Any]]:
    """Yields (AppointmentVerificationStaffService, context factory) for an ACTOR principal
    holding the staff and append capabilities on the D3c registry."""
    from uuid import NAMESPACE_URL, uuid5

    import service_support as sv

    from haloflow.m01.activation import ActivationPolicy
    from haloflow.m01.context import CorrelationSource, Principal, PrincipalKind, TrustedSource
    from haloflow.m01.control_store import PsycopgControlStore
    from haloflow.m01.pool import TenantPool
    from haloflow.m01.runtime import TenantRuntimeDependencies, compose_tenant_runtime
    from haloflow.m02.observation import EventFoundation
    from haloflow.m05.av_staff import AppointmentVerificationStaffService

    capabilities = frozenset({STAFF_CAPABILITY, APPEND_CAPABILITY})
    pool = TenantPool(install.ids.logins[sa.RUNTIME], min_size=1, max_size=3)
    await pool.open()
    try:
        rt = compose_tenant_runtime(
            TenantRuntimeDependencies(
                pool=pool, control_store=PsycopgControlStore(pool),
                migrator_connect=sv._factory(install.ids.logins[sa.MIGRATOR]),
                provisioner_connect=sv._factory(install.ids.logins["haloflow_provisioner"])),
            registry=install.runtime_registry(), catalog=install.runtime_catalog(),
            supported_schema_versions=frozenset({int(install.runtime_target)}),
            activation_policy=ActivationPolicy.ENFORCE)

        async def context() -> Any:
            return await rt.resolver.resolve(
                principal=Principal(kind=PrincipalKind.ACTOR, id=actor, auth_method="test",
                                    authorized_tenant_ids=frozenset({install.tenant[0]}),
                                    capabilities=capabilities),
                tenant_hint=install.tenant[0], purpose="operations", capabilities=capabilities,
                source=TrustedSource.HTTP,
                execution_id=uuid5(NAMESPACE_URL, f"haloflow-test:d3c-staff:{uuid.uuid4()}"),
                correlation_id=uuid.uuid4(),
                correlation_source=CorrelationSource.TRUSTED_INFRASTRUCTURE)

        yield AppointmentVerificationStaffService(
            EventFoundation(rt.gateway, producer_service=sa.PRODUCER)), context
    finally:
        await pool.close()


def publisher_calls() -> int:
    """Counted test seam (D3c pin): `haloflow.m05.av_worker.PUBLISHER_CALLS` increments per
    `AppointmentVerificationPublisher.publish` invocation."""
    return int(importlib.import_module("haloflow.m05.av_worker").PUBLISHER_CALLS)


def arm_fault(install: Any, fault: str | None) -> None:
    """Owner-only TEST seam `m05_av_test_fault(text)`: 'after_append_before_create' raises
    inside the publisher binding after the second observation; 'lose_commit_ack' lets COMMIT
    succeed and raises on the client; NULL clears."""
    d.q(install, "SELECT {s}.m05_av_test_fault(%s)", (fault,))


__all__ = ["AV_KINDS", "AV_OUTCOMES", "CHANNELS", "D3C_TARGET", "DISPOSITION_TYPES",
           "D3CInstall", "SimPayerC1", "det_id", "publish", "runner_pass"]
