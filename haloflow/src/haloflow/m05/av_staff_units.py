"""Appointment verification D3c-1: staff resolution, per-tenant migration units t192..t205.
SYNTHETIC ONLY (composed behind `include_d3c`, on E1..E5 + D3a + D3b; target 205).

Governing: D3c-1 architecture v1 + v1r1 delta + R4 routing correction, the frozen test packet
(v1 + v1r1 delta + Codex's freeze ruling 2026-12-03T02:32:59Z), the red gate accepted at
0b10dea (2026-12-03T14:58Z) and the green design note (relay 20261203T151359Z): typed
gateways are verified by body sha256 at install and at every upgrade / startup against their
own frozen declaration, so NO existing gateway body is replaced. Behaviour the frozen rows
pin under existing names arrives through hooks those bodies already call, or triggers:

- t192 `m05_av_staff` (migrator SQL): the staff tables, both item-kind CHECKs re-added with
  E5's list + AV_KINDS (DOC_KIND preserved), `m05_outcome_kinds` CHECK + 12 av rows, two
  event types (inactive; the D3c test profile activates them) with contracts and envelope
  allowlists, `m05_av_settings` + `inconclusive_cap` / `channel_environments`, the owner-only
  helpers (`av_obligation_canon`, `av_uuid_det`, `av_project_work`, the packet / indicator /
  token builders) and the test-counter table.
- t193 `m05_av_publish_v2`, t194 `m05_create_item_v4`, t195 `m05_av_staff_prepare`, t196
  `m05_av_staff_apply`, t197 `m05_av_packet`, t198 `m05_av_indicator`, t205
  `m05_av_review_tick`: NEW typed gateways (EXECUTE to haloflow_runtime).
- t199 `m05_av_settle_count` (SQL): AFTER UPDATE trigger on `m05_av_attempts` - the C1 count
  at settle for `receive_v2` AND `reconciled_v2` (own-question `inconclusive`, distinct
  attempts, cap -> exhausted + staff work `inconclusive`).
- t200 `m05_av_scope_verdict` (SQL): `av_scope_verdict` (STABLE) and `av_scope_on_refusal`
  (VOLATILE).
- t201 `m05_av_claim_verdict` (SQL): `av_eligibility_scope`, which `claim_v3` calls, becomes
  the VOLATILE wrapper over the two (the t186 helper-replacement precedent).
- t202 `m05_av_v4_guard` (SQL): BEFORE triggers refusing `V5_REQUIRED` for every v4 mutation
  of an `av_*` item outside the D3c owner path.
- t203 `m05_av_inputs_work` (SQL): `av_request` gains `work.obligations[]` state / contact /
  due / review from the OPEN occurrences, `work.dispositions[]` of the current revision, and
  the publisher's clock (`trigger.at`).
- t204 `m05_av_test_seams` (SQL): owner-only TEST seams.

Identity (F6 as corrected): `source_event_id = av_uuid_det(av_obligation_canon(schema_key,
appointment_ref, obligation_key, occurrence))` = first 16 bytes of
sha256(NS_AV_BYTES || utf8(canonical)), version nibble 8 (RFC 9562 5.5), variant 10.
"""

from __future__ import annotations

import re
import uuid
from types import MappingProxyType
from typing import Final

from haloflow.m01.provisioning.installed_state import AclAmendment
from haloflow.m01.provisioning.roles import RUNTIME_ROLE
from haloflow.m01.provisioning.units import ACL_CLOSURE_KIND, UnitDefinition, UnitDefinitions
from haloflow.m02.roles import M05_OWNER_ROLE
from haloflow.m05.av_units import (
    _HAS_CONTEXT,
    _INSTANT_RE,
    _KEY_RE,
    _LOCK_KEY,
    _gateway,
    _object_field,
    _text_field,
)
from haloflow.m05.eligibility_case_units import _CREATE_V3_BODY
from haloflow.m05.eligibility_doc_units import _ALL_KINDS_SQL as _E5_KINDS_SQL
from haloflow.m05.eligibility_staff_units import APPLY_V4_ID, PREPARE_V4_ID
from haloflow.m05.eligibility_units import _MALFORMED, _in
from haloflow.m05.eligibility_worker_units import _int_field, _out, _uuid_field
from haloflow.m05.intake_units import _ATTRIBUTION, _DECLARE_COMMON, _TENANT, _contract
from haloflow.m05.reminder_units import _definition, _profile
from haloflow.m05.writeback_units import _replace_once

MIGRATION_ID: Final = "t192_m05_av_staff"
D3C_TARGET: Final = 208
BASELINE_TARGET: Final = 191

AV_KINDS: Final = ("av_verification", "av_clarification", "av_disposition", "av_handoff_auth")
AV_TYPES: Final = ("verification", "clarification", "disposition", "handoff_auth")
AV_OUTCOMES: Final = ("av_completed", "av_disposition", "av_ceased")
DISPOSITION_TYPES: Final = ("proceed_self_pay_acknowledged", "proceed_clinic_risk", "reschedule",
                            "cancel_visit")                                     # OD-D3C1
CHANNELS: Final = ("payer_phone", "payer_portal", "payer_fax", "patient_provided", "emr_record",
                   "other")                                                      # OD-D3C2
INCONCLUSIVE_CAP: Final = 2                                                      # OD-D3C3
CLAIM_LEVELS: Final = ("suggested", "prepared", "sent", "acknowledged",
                       "staff_reported_completed")
CONFIRMED_CLAIM_LEVEL: Final = "independently_confirmed"       # never from the staff key
WAITING_REASONS: Final = ("patient", "payer", "clinic")
ACTIONS: Final = ("claim", "reassign", "record_evidence", "correct_evidence", "disposition")
WORKER_CAPABILITY: Final = "m05.verification.worker"
PUBLISH_CAPABILITY: Final = "m05.verification.publish"
APPEND_CAPABILITY: Final = "m02.observation.append"
STAFF_CAPABILITY: Final = "m05.staff"
PUBLISH_CAPABILITIES: Final = frozenset({WORKER_CAPABILITY, PUBLISH_CAPABILITY,
                                         APPEND_CAPABILITY})
EVENT_OPENED: Final = "m05_av_obligation_opened"
EVENT_STAFF_ACTION: Final = "m05_av_staff_action"
OPENED_METADATA_KEYS: Final = ("appointment_ref", "obligation_key", "occurrence",
                               "obligation_type", "patient_id")
STAFF_ACTION_METADATA_KEYS: Final = ("action", "appointment_ref", "obligation_key", "occurrence",
                                     "idempotency_key", "request_digest", "limitations_digest",
                                     "reason_digest", "result_code", "versions")
NS_AV: Final = uuid.uuid5(uuid.NAMESPACE_URL, "haloflow:m05:av-obligation")
W_AV: Final = "00000000-0000-4000-8000-00000005a004"   # the AV worker = the timer workload
# The clinic-confirmation capability is the m01 role (no new m01 role or access value).
CONFIRM_ROLES: Final = ("supervisor", "clinic_admin")
# Evidence contracts (WRK-02): per question type, the required and optional capture fields;
# `patient_provided` is never a payer-fact channel (R6).
EVIDENCE_CONTRACTS: Final = MappingProxyType({
    "M": {"findings": ("active", "inactive"),
          "required": ("finding", "observed_at", "channel"),
          "optional": ("reference", "valid_from", "valid_to")},
    "B": {"findings": ("covered", "excluded", "conditional"),
          "required": ("finding", "scope.procedure_code", "observed_at", "channel"),
          "optional": ("reference", "limitations", "conditions")},
    "N": {"findings": ("participating", "not_participating"),
          "required": ("finding", "scope.provider", "observed_at", "channel"),
          "optional": ("scope.site", "reference")},
    "A": {"findings": ("required", "not_required", "conditional", "approved", "submitted"),
          "required": ("finding", "scope.procedure_code", "observed_at", "channel"),
          "optional": ("reference", "valid_from", "valid_to", "units", "conditions")},
})
PAYER_FACT_CHANNELS: Final = ("payer_phone", "payer_portal", "payer_fax", "emr_record", "other")
AUTHORITY_BY_CHANNEL: Final = MappingProxyType({
    "payer_phone": "payer_via_staff", "payer_portal": "payer_via_staff",
    "payer_fax": "payer_via_staff", "emr_record": "emr_via_staff",
    "patient_provided": "patient", "other": "unverified"})
# What this slice replaces (name, transition): helpers the frozen gateways call and the three
# kind CHECKs. No typed gateway body is replaced (see the module docstring).
D3C_REPLACED: Final = (
    ("m05_intake_map_item_kind_check", 192),
    ("m05_followup_items_item_kind_check", 192),
    ("m05_outcome_kinds_item_kind_check", 192),
    ("av_eligibility_scope", 201),
    ("av_current_context", 203),
    ("av_request", 203),
)

_AV_KINDS_SQL: Final = _in(AV_KINDS)
_AV_TYPES_SQL: Final = _in(AV_TYPES)
_KINDS_WITH_AV_SQL: Final = _E5_KINDS_SQL + ", " + _AV_KINDS_SQL
_NS_HEX: Final = NS_AV.bytes.hex()
_OUTCOME_ROWS: Final = ",\n".join(f"    ('{k}', '{o}')" for k in AV_KINDS for o in AV_OUTCOMES)
_OPENED_SCHEMA: Final = (
    '{"type":"object","additionalProperties":false,'
    '"required":[' + ",".join(f'"{k}"' for k in OPENED_METADATA_KEYS) + '],'
    '"properties":{"appointment_ref":{"type":"string"},"obligation_key":{"type":"string"},'
    '"occurrence":{"type":"integer"},'
    '"obligation_type":{"enum":[' + ",".join(f'"{t}"' for t in AV_TYPES) + ']},'
    '"patient_id":{"type":"string"}}}')
_STAFF_ACTION_SCHEMA: Final = (
    '{"type":"object","additionalProperties":false,'
    '"required":[' + ",".join(f'"{k}"' for k in STAFF_ACTION_METADATA_KEYS) + '],'
    '"properties":{"action":{"type":"string"},"appointment_ref":{"type":"string"},'
    '"obligation_key":{"type":"string"},"occurrence":{"type":"integer"},'
    '"idempotency_key":{"type":"string"},"request_digest":{"type":"string"},'
    '"limitations_digest":{},"reason_digest":{},"result_code":{"type":"string"},'
    '"versions":{}}}')   # M02 admits type string/integer/boolean only; the rest untyped
_CONTRACT_SQL: Final = ", ".join(
    f"('{t}', '{f}')" for t, c in sorted(EVIDENCE_CONTRACTS.items()) for f in c["findings"])
_REQUIRED_SQL: Final = ", ".join(
    f"('{t}', '{f}')" for t, c in sorted(EVIDENCE_CONTRACTS.items()) for f in c["required"])
_OPTIONAL_SQL: Final = ", ".join(
    f"('{t}', '{f}')" for t, c in sorted(EVIDENCE_CONTRACTS.items()) for f in c["optional"])
_AUTHORITY_CASE: Final = " ".join(
    f"WHEN '{c}' THEN '{a}'" for c, a in sorted(AUTHORITY_BY_CHANNEL.items()))

# --- the D3c TEST profile (the installer's profile phase, as EL3A_TEST_PROFILE_SQL) -----------

D3C_TEST_PROFILE_SQL: Final = (
    f"UPDATE {{schema}}.event_types SET is_active = true WHERE event_type IN ('{EVENT_OPENED}',"
    f" '{EVENT_STAFF_ACTION}');\n"
    "INSERT INTO {schema}.m05_intake_map (source_event_type, source_contract_version,\n"
    "    discriminator_path, discriminator_value, item_kind, producer_workload_id,\n"
    "    active_in_production) VALUES\n"
    + ",\n".join(f"    ('{EVENT_OPENED}', 1, 'obligation_type', '{t}', 'av_{t}', '{W_AV}', false)"
                 for t in AV_TYPES) + ";\n")

# --- t192 migrator ----------------------------------------------------------------------------

_T192_BASE: Final = (r"""
-- t192:step:identity
-- 16 raw namespace bytes (uuid5(NAMESPACE_URL, 'haloflow:m05:av-obligation')) as a bytea
-- literal: never re-encoded; `convert_to` applies to the NAME only (F6 / Codex 2c).
CREATE FUNCTION {schema}.av_uuid_det(p_name text) RETURNS uuid
    LANGUAGE sql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT (pg_catalog.encode(
    pg_catalog.set_byte(pg_catalog.set_byte(d.h, 6, (pg_catalog.get_byte(d.h, 6) & 15) | 128),
                        8, (pg_catalog.get_byte(d.h, 8) & 63) | 128), 'hex'))::uuid
  FROM (SELECT pg_catalog.substr(pg_catalog.sha256('\x__NS__'::bytea
               OPERATOR(pg_catalog.||) pg_catalog.convert_to(p_name, 'UTF8')), 1, 16)
          AS h) AS d
$body$;
CREATE FUNCTION {schema}.av_obligation_canon(p_schema text, p_ref uuid, p_key text,
                                             p_occurrence integer) RETURNS text
    LANGUAGE sql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT p_schema || pg_catalog.chr(31) || (p_ref)::text || pg_catalog.chr(31) || p_key
       || pg_catalog.chr(31) || (p_occurrence)::text
$body$;

-- t192:step:tables
CREATE TABLE {schema}.m05_av_work_state (
    appointment_ref uuid NOT NULL
        REFERENCES {schema}.m05_el_appointments (appointment_ref),
    obligation_key char(64) NOT NULL,
    occurrence integer NOT NULL CHECK (occurrence >= 1),
    source_event_id uuid NOT NULL UNIQUE,
    item_id uuid UNIQUE REFERENCES {schema}.m05_followup_items (item_id),
    obligation_type varchar(16) NOT NULL CHECK (obligation_type IN (__AV_TYPES__)),
    question_type varchar(16) NOT NULL,
    scope jsonb NOT NULL,
    state varchar(8) NOT NULL CHECK (state IN ('open', 'waiting', 'closed')),
    waiting_reason varchar(8) NOT NULL DEFAULT 'none'
        CHECK (waiting_reason IN ('none', 'patient', 'payer', 'clinic')),
    review_at timestamptz,
    review_woken_at timestamptz,
    due_at timestamptz,
    owner text,
    queue varchar(16) NOT NULL,
    version integer NOT NULL CHECK (version >= 1),
    closed_basis varchar(12) CHECK (closed_basis IN ('completed', 'disposition', 'ceased')),
    closed_reason varchar(32),
    closed_at timestamptz,
    predecessor_occurrence integer,
    reopened_from char(64),
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (appointment_ref, obligation_key, occurrence),
    CHECK ((state = 'waiting') = (waiting_reason <> 'none')),
    CHECK (state <> 'waiting' OR review_at IS NOT NULL),
    CHECK ((state = 'closed') = (closed_basis IS NOT NULL)),
    CHECK ((state = 'closed') = (closed_at IS NOT NULL))
);
CREATE UNIQUE INDEX m05_av_work_state_open ON {schema}.m05_av_work_state
    (appointment_ref, obligation_key) WHERE state <> 'closed';
CREATE FUNCTION {schema}.av_work_state_immutable() RETURNS trigger
    LANGUAGE plpgsql SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
BEGIN
    IF OLD.state = 'closed' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'OCCURRENCE_CLOSED';
    END IF;
    RETURN NEW;
END;
$body$;
CREATE TRIGGER m05_av_work_state_immutable
    BEFORE UPDATE ON {schema}.m05_av_work_state
    FOR EACH ROW EXECUTE FUNCTION {schema}.av_work_state_immutable();
CREATE TABLE {schema}.m05_av_contacts (
    contact_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    appointment_ref uuid NOT NULL
        REFERENCES {schema}.m05_el_appointments (appointment_ref),
    obligation_key char(64) NOT NULL,
    occurrence integer NOT NULL,
    channel varchar(16) NOT NULL CHECK (channel IN (__CHANNELS__)),
    claim_level varchar(26) NOT NULL CHECK (claim_level IN (__CLAIM_LEVELS__)),
    awaiting_reply boolean NOT NULL,
    actor text NOT NULL,
    idempotency_key text NOT NULL,
    created_at timestamptz NOT NULL
);
CREATE TABLE {schema}.m05_av_dispositions (
    disposition_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    appointment_ref uuid NOT NULL
        REFERENCES {schema}.m05_el_appointments (appointment_ref),
    context_revision integer NOT NULL,
    obligation_key char(64) NOT NULL,
    occurrence integer NOT NULL,
    type varchar(32) NOT NULL CHECK (type IN (__DISPOSITION_TYPES__)),
    actor text NOT NULL,
    reason_digest char(64) NOT NULL,
    closes jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(closes) = 'array'),
    remaining jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(remaining) = 'object'),
    created_at timestamptz NOT NULL
);
CREATE TABLE {schema}.m05_av_inconclusive (
    appointment_ref uuid NOT NULL
        REFERENCES {schema}.m05_el_appointments (appointment_ref),
    question_key char(64) NOT NULL,
    context_revision integer NOT NULL,
    operation_ref text NOT NULL,
    attempt_ids jsonb NOT NULL DEFAULT '[]'::jsonb
        CHECK (pg_catalog.jsonb_typeof(attempt_ids) = 'array'),
    count integer NOT NULL DEFAULT 0 CHECK (count >= 0),
    exhausted_at timestamptz,
    exhausted_reason varchar(16) CHECK (exhausted_reason IN ('cap', 'deadline')),
    PRIMARY KEY (appointment_ref, question_key, context_revision, operation_ref),
    CHECK ((exhausted_at IS NULL) = (exhausted_reason IS NULL))
);
CREATE TABLE {schema}.m05_av_staff_text (
    text_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    appointment_ref uuid NOT NULL
        REFERENCES {schema}.m05_el_appointments (appointment_ref),
    obligation_key char(64) NOT NULL,
    occurrence integer NOT NULL,
    kind varchar(12) NOT NULL CHECK (kind IN ('limitations', 'reason')),
    body varchar(500) NOT NULL,
    actor text NOT NULL,
    idempotency_key text NOT NULL,
    contact_id bigint REFERENCES {schema}.m05_av_contacts (contact_id),
    created_at timestamptz NOT NULL,
    CHECK (kind <> 'limitations' OR contact_id IS NOT NULL OR occurrence >= 1)
);
-- Every state change of a staff-facing AV item on the owner path, attributed (a staff
-- principal, or the system path that made it): the item lifecycle is reconstructible
-- without a fabricated staff action (the history CHECK reserves `resolve` rows for a
-- staff resolution event).
CREATE TABLE {schema}.m05_av_item_transitions (
    transition_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    item_id uuid NOT NULL REFERENCES {schema}.m05_followup_items (item_id),
    appointment_ref uuid NOT NULL,
    obligation_key char(64) NOT NULL,
    occurrence integer NOT NULL,
    from_version integer,
    to_version integer NOT NULL,
    from_state varchar(16),
    to_state varchar(16) NOT NULL,
    assignee_id uuid,
    outcome_code varchar(32),
    basis varchar(16) NOT NULL,
    attributed_to text NOT NULL,
    created_at timestamptz NOT NULL
);
CREATE TABLE {schema}.m05_av_staff_idempotency (
    principal text NOT NULL,
    appointment_ref uuid NOT NULL
        REFERENCES {schema}.m05_el_appointments (appointment_ref),
    obligation_key char(64) NOT NULL,
    occurrence integer NOT NULL,
    action varchar(16) NOT NULL,
    idempotency_key text NOT NULL,
    request_digest char(64) NOT NULL,
    result jsonb NOT NULL,
    created_at timestamptz NOT NULL,
    PRIMARY KEY (principal, appointment_ref, obligation_key, occurrence, action, idempotency_key)
);
CREATE TABLE {schema}.m05_av_test_counters (
    name text PRIMARY KEY,
    value bigint NOT NULL DEFAULT 0
);
CREATE TABLE {schema}.m05_av_test_injected_work (
    appointment_ref uuid NOT NULL
        REFERENCES {schema}.m05_el_appointments (appointment_ref),
    entry jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.clock_timestamp()
);
CREATE TABLE {schema}.m05_av_evidence_contracts (
    question_type text NOT NULL, finding text NOT NULL, PRIMARY KEY (question_type, finding));
INSERT INTO {schema}.m05_av_evidence_contracts (question_type, finding) VALUES __CONTRACT_ROWS__;
CREATE TABLE {schema}.m05_av_capture_fields (
    question_type text NOT NULL, field text NOT NULL, required boolean NOT NULL,
    PRIMARY KEY (question_type, field));
INSERT INTO {schema}.m05_av_capture_fields (question_type, field, required)
SELECT t.question_type, t.field, true FROM (VALUES __REQUIRED_ROWS__) AS t(question_type, field);
INSERT INTO {schema}.m05_av_capture_fields (question_type, field, required)
SELECT t.question_type, t.field, false FROM (VALUES __OPTIONAL_ROWS__) AS t(question_type, field);
ALTER TABLE {schema}.m05_av_settings
    ADD COLUMN inconclusive_cap integer NOT NULL DEFAULT __CAP__ CHECK (inconclusive_cap >= 1),
    ADD COLUMN channel_environments jsonb
        CHECK (channel_environments IS NULL
               OR pg_catalog.jsonb_typeof(channel_environments) = 'object');
ALTER TABLE {schema}.m05_av_test_hooks ADD COLUMN publisher_fault text;

-- t192:step:item_kind (E5's lists + AV_KINDS; DOC_KIND preserved, F2)
ALTER TABLE {schema}.m05_intake_map DROP CONSTRAINT m05_intake_map_item_kind_check,
    ADD CONSTRAINT m05_intake_map_item_kind_check CHECK (item_kind IN (__KINDS__));
ALTER TABLE {schema}.m05_followup_items DROP CONSTRAINT m05_followup_items_item_kind_check,
    ADD CONSTRAINT m05_followup_items_item_kind_check CHECK (item_kind IN (__KINDS__));
ALTER TABLE {schema}.m05_outcome_kinds DROP CONSTRAINT m05_outcome_kinds_item_kind_check,
    ADD CONSTRAINT m05_outcome_kinds_item_kind_check CHECK (item_kind IN (__KINDS__));
INSERT INTO {schema}.m05_outcome_codes (outcome_code, display_label, note_required) VALUES
    ('av_completed', 'Verification completed', false),
    ('av_disposition', 'Closed by clinic decision', false),
    ('av_ceased', 'No longer applies', false);
INSERT INTO {schema}.m05_outcome_kinds (item_kind, outcome_code) VALUES
__OUTCOME_ROWS__;

-- t192:step:events (inactive; the D3c TEST profile activates them)
INSERT INTO {schema}.event_types (event_type, action_family, is_active) VALUES
    ('__EVENT_OPENED__', 'm05_intake', false), ('__EVENT_STAFF_ACTION__', 'm05_intake', false);
""" + _contract(EVENT_OPENED, _OPENED_SCHEMA)
    + _contract(EVENT_STAFF_ACTION, _STAFF_ACTION_SCHEMA) + r"""
INSERT INTO {schema}.m02_envelope_path_allowlist
    (consumer_module, event_type, contract_version, json_path) VALUES
""" + ",\n".join(f"    ('m05', '{EVENT_OPENED}', 1, '{k}')" for k in OPENED_METADATA_KEYS) + ",\n" \
    + ",\n".join(f"    ('m05', '{EVENT_STAFF_ACTION}', 1, '{k}')"
                 for k in STAFF_ACTION_METADATA_KEYS) \
    + r""";

-- t192:step:helpers
-- One item transition record (owner path), keyed to item, occurrence, version and outcome.
CREATE FUNCTION {schema}.av_item_transition(p_item uuid, p_ref uuid, p_key text,
                                            p_occurrence integer, p_from_version integer,
                                            p_from_state text, p_basis text, p_actor text,
                                            p_now timestamptz) RETURNS void
    LANGUAGE sql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
INSERT INTO {schema}.m05_av_item_transitions (item_id, appointment_ref, obligation_key,
    occurrence, from_version, to_version, from_state, to_state, assignee_id, outcome_code,
    basis, attributed_to, created_at)
SELECT i.item_id, p_ref, p_key, p_occurrence, p_from_version, i.version, p_from_state,
       i.state, i.assignee_id, i.outcome_code, p_basis, p_actor, p_now
  FROM {schema}.m05_followup_items AS i WHERE i.item_id = p_item
$body$;
-- Counted TEST seams: a sequence per name (non-transactional, so calls of a rolled-back
-- transaction stay countable) beside the committed table count.
CREATE SEQUENCE {schema}.m05_av_tc_create_item_calls;
CREATE SEQUENCE {schema}.m05_av_tc_idempotency_lookup;
CREATE SEQUENCE {schema}.m05_av_tc_created;
CREATE SEQUENCE {schema}.m05_av_tc_statements;
CREATE FUNCTION {schema}.av_count(p_name text) RETURNS void
    LANGUAGE plpgsql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
BEGIN
    IF p_name NOT IN ('create_item_calls', 'idempotency_lookup', 'created', 'statements') THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'COUNTER_UNKNOWN';
    END IF;
    PERFORM pg_catalog.nextval(('{schema}.m05_av_tc_' || p_name)::regclass);
    INSERT INTO {schema}.m05_av_test_counters (name, value) VALUES (p_name, 1)
    ON CONFLICT (name) DO UPDATE SET value = {schema}.m05_av_test_counters.value + 1;
END;
$body$;
CREATE FUNCTION {schema}.av_seq_value(p_name text) RETURNS bigint
    LANGUAGE plpgsql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v bigint;
BEGIN
    IF p_name NOT IN ('create_item_calls', 'idempotency_lookup', 'created', 'statements') THEN
        RETURN 0;
    END IF;
    EXECUTE pg_catalog.format('SELECT CASE WHEN is_called THEN last_value ELSE 0 END FROM %I.%I',
                              '{schema}', 'm05_av_tc_' || p_name) INTO v;
    RETURN v;
END;
$body$;
CREATE FUNCTION {schema}.av_text_digest(p text) RETURNS text
    LANGUAGE sql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT CASE WHEN p IS NULL THEN NULL ELSE pg_catalog.encode(pg_catalog.sha256(
    pg_catalog.convert_to((pg_catalog.to_json(p))::text, 'UTF8')), 'hex') END
$body$;
-- The current assessment row (NULL fields when none).
CREATE FUNCTION {schema}.av_current_assessment(p_ref uuid, OUT revision integer,
                                               OUT result jsonb, OUT context_revision integer,
                                               OUT generation bigint, OUT fingerprint text,
                                               OUT evaluated_at timestamptz)
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT a.revision, a.result, a.context_revision, c.generation, c.input_fingerprint,
       a.evaluation_instant
  FROM {schema}.m05_av_current AS c
  JOIN {schema}.m05_av_assessments AS a
    ON a.appointment_ref = c.appointment_ref AND a.revision = c.assessment_revision
 WHERE c.appointment_ref = p_ref
$body$;
-- The obligation body (from the current assessment) of a key, or NULL.
CREATE FUNCTION {schema}.av_obligation(p_ref uuid, p_key text) RETURNS jsonb
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT o.value FROM {schema}.av_current_assessment(p_ref) AS a
 CROSS JOIN LATERAL pg_catalog.jsonb_array_elements(COALESCE(a.result -> 'obligations',
                                                             '[]'::jsonb)) AS o(value)
 WHERE o.value ->> 'key' = p_key LIMIT 1
$body$;
-- The question an obligation is about (same type and scope), from the current assessment.
CREATE FUNCTION {schema}.av_obligation_question(p_ref uuid, p_ob jsonb) RETURNS jsonb
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT q.value FROM {schema}.av_current_assessment(p_ref) AS a
 CROSS JOIN LATERAL pg_catalog.jsonb_array_elements(COALESCE(a.result -> 'questions',
                                                             '[]'::jsonb)) AS q(value)
 WHERE q.value ->> 'type' = p_ob ->> 'question_type'
   AND COALESCE(q.value -> 'scope', '{}'::jsonb) = COALESCE(p_ob -> 'scope', '{}'::jsonb)
 LIMIT 1
$body$;
-- The projection (R4): work occurrences for the current assessment's staff-mode AV
-- obligations, under the caller's key-row lock. Reuses the open occurrence; closes it when
-- the obligation closed; opens occurrence 1, or max+1 with `predecessor_occurrence` after a
-- closed one; an open occurrence whose obligation is no longer emitted closes `completed`
-- when staff evidence answered it, else `ceased` / `superseded_context`. Items of closed
-- occurrences resolve with the matching av outcome. Returns the occurrences still unlinked.
CREATE FUNCTION {schema}.av_project_work(p_ref uuid, p_now timestamptz) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_a record;
    v_ob jsonb;
    v_key text;
    v_type text;
    v_open record;
    v_prior integer;
    v_basis text;
    v_closes jsonb;
    v_ceased_keys jsonb := '[]'::jsonb;
    v_ceased_types jsonb := '{}'::jsonb;
    v_from text;
    v_due timestamptz := {schema}.av_deadline(p_ref);
    v_patient uuid;
    v_current_keys jsonb := '[]'::jsonb;
    v_changed boolean := false;
    v_iv integer;
    v_is text;
BEGIN
    SELECT * INTO v_a FROM {schema}.av_current_assessment(p_ref);
    IF v_a.revision IS NULL THEN
        RETURN pg_catalog.jsonb_build_object('opened', '[]'::jsonb, 'changed', false);
    END IF;
    SELECT a.patient_id INTO v_patient FROM {schema}.m05_el_appointments AS a
     WHERE a.appointment_ref = p_ref;
    FOR v_ob IN SELECT o.value FROM pg_catalog.jsonb_array_elements(
                    COALESCE(v_a.result -> 'obligations', '[]'::jsonb)) AS o(value)
                 ORDER BY o.value ->> 'obligation_type', o.value ->> 'key' COLLATE "C" LOOP
        v_key := v_ob ->> 'key';
        v_type := v_ob ->> 'type';
        CONTINUE WHEN v_ob ->> 'mode' IS DISTINCT FROM 'staff'
                  OR v_type NOT IN (__AV_TYPES__);
        v_current_keys := v_current_keys || pg_catalog.to_jsonb(v_key);
        SELECT w.* INTO v_open FROM {schema}.m05_av_work_state AS w
         WHERE w.appointment_ref = p_ref AND w.obligation_key = v_key AND w.state <> 'closed';
        IF FOUND THEN
            IF v_ob ->> 'state' = 'closed' THEN
                v_basis := COALESCE(v_ob ->> 'basis', 'completed');
                UPDATE {schema}.m05_av_work_state
                   SET state = 'closed', waiting_reason = 'none', closed_basis = v_basis,
                       closed_reason = v_basis, closed_at = p_now, updated_at = p_now
                 WHERE appointment_ref = p_ref AND obligation_key = v_key
                   AND occurrence = v_open.occurrence;
                v_changed := true;
                IF v_open.item_id IS NOT NULL THEN
                    SELECT i.version, i.state INTO v_iv, v_is FROM {schema}.m05_followup_items AS i
                     WHERE i.item_id = v_open.item_id;
                    UPDATE {schema}.m05_followup_items
                       SET state = 'resolved', version = version + 1,
                           outcome_code = CASE v_basis WHEN 'disposition' THEN 'av_disposition'
                                                       ELSE 'av_completed' END
                     WHERE item_id = v_open.item_id AND state <> 'resolved';
                    IF FOUND THEN
                        PERFORM {schema}.av_item_transition(v_open.item_id, p_ref, v_key,
                            v_open.occurrence, v_iv, v_is, v_basis, 'system:projection', p_now);
                    END IF;
                END IF;
                PERFORM {schema}.av_audit('work_closed', NULL, p_ref, NULL, v_a.context_revision,
                    v_a.generation, pg_catalog.jsonb_build_object('obligation_key', v_key,
                        'occurrence', v_open.occurrence, 'basis', v_basis));
            ELSE
                UPDATE {schema}.m05_av_work_state
                   SET due_at = COALESCE({schema}.av_parse_instant(v_ob ->> 'due'), due_at, v_due),
                       updated_at = p_now
                 WHERE appointment_ref = p_ref AND obligation_key = v_key
                   AND occurrence = v_open.occurrence
                   AND due_at IS DISTINCT FROM
                       COALESCE({schema}.av_parse_instant(v_ob ->> 'due'), due_at, v_due);
            END IF;
            CONTINUE;
        END IF;
        CONTINUE WHEN v_ob ->> 'state' = 'closed';
        SELECT max(w.occurrence) INTO v_prior FROM {schema}.m05_av_work_state AS w
         WHERE w.appointment_ref = p_ref AND w.obligation_key = v_key;
        INSERT INTO {schema}.m05_av_work_state (appointment_ref, obligation_key, occurrence,
            source_event_id, item_id, obligation_type, question_type, scope, state,
            waiting_reason, review_at, due_at, owner, queue, version, predecessor_occurrence,
            reopened_from, created_at, updated_at)
        VALUES (p_ref, v_key, COALESCE(v_prior, 0) + 1,
            {schema}.av_uuid_det({schema}.av_obligation_canon('{schema}', p_ref, v_key,
                                                             COALESCE(v_prior, 0) + 1)),
            NULL, v_type, v_ob ->> 'question_type', COALESCE(v_ob -> 'scope', '{}'::jsonb),
            'open', 'none', NULL, COALESCE({schema}.av_parse_instant(v_ob ->> 'due'), v_due),
            NULL, COALESCE(v_ob ->> 'queue', 'verification'), 1, v_prior, NULL, p_now, p_now);
        v_changed := true;
        PERFORM {schema}.av_audit('work_opened', NULL, p_ref, NULL, v_a.context_revision,
            v_a.generation, pg_catalog.jsonb_build_object('obligation_key', v_key,
                'occurrence', COALESCE(v_prior, 0) + 1, 'predecessor', v_prior));
    END LOOP;
    -- occurrences whose obligation the current assessment no longer emits
    FOR v_open IN SELECT w.* FROM {schema}.m05_av_work_state AS w
                   WHERE w.appointment_ref = p_ref AND w.state <> 'closed'
                     AND NOT (v_current_keys @> pg_catalog.to_jsonb((w.obligation_key)::text))
                   ORDER BY w.obligation_key LOOP
        IF EXISTS (SELECT 1 FROM {schema}.m05_av_evidence AS e
                    WHERE e.appointment_ref = p_ref
                      AND e.lineage_key LIKE 'staff:' || v_open.obligation_key || ':%') THEN
            v_basis := 'completed';
        ELSE
            v_basis := 'ceased';
            v_ceased_types := v_ceased_types || pg_catalog.jsonb_build_object(
                v_open.obligation_type || '|' || v_open.question_type,
                (v_open.obligation_key)::text);
        END IF;
        UPDATE {schema}.m05_av_work_state
           SET state = 'closed', waiting_reason = 'none', closed_basis = v_basis,
               closed_reason = CASE v_basis WHEN 'ceased' THEN 'superseded_context'
                                            ELSE 'completed' END,
               closed_at = p_now, updated_at = p_now
         WHERE appointment_ref = p_ref AND obligation_key = v_open.obligation_key
           AND occurrence = v_open.occurrence;
        v_changed := true;
        IF v_open.item_id IS NOT NULL THEN
            SELECT i.version, i.state INTO v_iv, v_is FROM {schema}.m05_followup_items AS i
             WHERE i.item_id = v_open.item_id;
            UPDATE {schema}.m05_followup_items
               SET state = 'resolved', version = version + 1,
                   outcome_code = CASE v_basis WHEN 'ceased' THEN 'av_ceased'
                                               ELSE 'av_completed' END
             WHERE item_id = v_open.item_id AND state <> 'resolved';
            IF FOUND THEN
                PERFORM {schema}.av_item_transition(v_open.item_id, p_ref,
                    (v_open.obligation_key)::text, v_open.occurrence, v_iv, v_is, v_basis,
                    'system:projection', p_now);
            END IF;
        END IF;
        PERFORM {schema}.av_audit('work_closed', NULL, p_ref, NULL, v_a.context_revision,
            v_a.generation, pg_catalog.jsonb_build_object('obligation_key',
                v_open.obligation_key, 'occurrence', v_open.occurrence, 'basis', v_basis));
    END LOOP;
    -- a key opened in this pass with the same (type, question_type) as one ceased in this
    -- pass carries `reopened_from` (W11's superseded context)
    IF v_ceased_types <> '{}'::jsonb THEN
        UPDATE {schema}.m05_av_work_state AS w
           SET reopened_from = (v_ceased_types ->> (w.obligation_type || '|' || w.question_type))
         WHERE w.appointment_ref = p_ref AND w.state <> 'closed' AND w.created_at = p_now
           AND w.reopened_from IS NULL
           AND v_ceased_types ? (w.obligation_type || '|' || w.question_type)
           AND (v_ceased_types ->> (w.obligation_type || '|' || w.question_type))
               <> (w.obligation_key)::text;
    END IF;
    RETURN pg_catalog.jsonb_build_object('changed', v_changed, 'opened',
           (SELECT COALESCE(pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object(
                'obligation_key', (w.obligation_key)::text, 'occurrence', w.occurrence,
                'obligation_type', w.obligation_type,
                'source_event_id', (w.source_event_id)::text, 'patient_id', (v_patient)::text)
                ORDER BY w.obligation_type, w.obligation_key COLLATE "C", w.occurrence),
                '[]'::jsonb)
              FROM {schema}.m05_av_work_state AS w
             WHERE w.appointment_ref = p_ref AND w.state <> 'closed' AND w.item_id IS NULL));
END;
$body$;
REVOKE ALL ON FUNCTION {schema}.av_uuid_det(text),
    {schema}.av_obligation_canon(text, uuid, text, integer), {schema}.av_work_state_immutable(),
    {schema}.av_item_transition(uuid, uuid, text, integer, integer, text, text, text,
                                timestamptz),
    {schema}.av_count(text), {schema}.av_seq_value(text),
    {schema}.av_text_digest(text),
    {schema}.av_current_assessment(uuid), {schema}.av_obligation(uuid, text),
    {schema}.av_obligation_question(uuid, jsonb), {schema}.av_project_work(uuid, timestamptz)
    FROM PUBLIC;

-- t192:step:runtime_privileges
REVOKE ALL ON {schema}.m05_av_work_state, {schema}.m05_av_contacts, {schema}.m05_av_dispositions,
    {schema}.m05_av_inconclusive, {schema}.m05_av_staff_text, {schema}.m05_av_staff_idempotency,
    {schema}.m05_av_test_counters, {schema}.m05_av_test_injected_work,
    {schema}.m05_av_evidence_contracts, {schema}.m05_av_capture_fields,
    {schema}.m05_av_item_transitions FROM haloflow_runtime;

-- t192:step:grants
GRANT SELECT, INSERT, UPDATE ON {schema}.m05_av_work_state, {schema}.m05_av_inconclusive,
    {schema}.m05_av_test_counters TO haloflow_m05_owner;
GRANT SELECT, INSERT ON {schema}.m05_av_contacts, {schema}.m05_av_dispositions,
    {schema}.m05_av_staff_text, {schema}.m05_av_staff_idempotency,
    {schema}.m05_av_test_injected_work, {schema}.m05_av_item_transitions
    TO haloflow_m05_owner;
-- the clinic-confirm capability reads the m01 role row (supervisor / clinic_admin) beside
-- the verified standing; read-only, the m01 role surface exposes supervisor alone
GRANT SELECT ON {schema}.m01_staff_roles TO haloflow_m05_owner;
GRANT SELECT ON {schema}.m05_av_evidence_contracts, {schema}.m05_av_capture_fields
    TO haloflow_m05_owner;
GRANT SELECT, UPDATE ON {schema}.m05_followup_items TO haloflow_m05_owner;
GRANT USAGE ON SEQUENCE {schema}.m05_av_tc_create_item_calls,
    {schema}.m05_av_tc_idempotency_lookup, {schema}.m05_av_tc_created,
    {schema}.m05_av_tc_statements TO haloflow_m05_owner;
GRANT EXECUTE ON FUNCTION {schema}.av_uuid_det(text),
    {schema}.av_obligation_canon(text, uuid, text, integer),
    {schema}.av_item_transition(uuid, uuid, text, integer, integer, text, text, text,
                                timestamptz),
    {schema}.av_count(text), {schema}.av_seq_value(text), {schema}.av_text_digest(text),
    {schema}.av_current_assessment(uuid), {schema}.av_obligation(uuid, text),
    {schema}.av_obligation_question(uuid, jsonb), {schema}.av_project_work(uuid, timestamptz)
    TO haloflow_m05_owner;
""").replace("__NS__", _NS_HEX).replace("__AV_TYPES__", _AV_TYPES_SQL) \
    .replace("__CHANNELS__", _in(CHANNELS)).replace("__CLAIM_LEVELS__", _in(CLAIM_LEVELS)) \
    .replace("__DISPOSITION_TYPES__", _in(DISPOSITION_TYPES)) \
    .replace("__CONTRACT_ROWS__", _CONTRACT_SQL).replace("__REQUIRED_ROWS__", _REQUIRED_SQL) \
    .replace("__OPTIONAL_ROWS__", _OPTIONAL_SQL).replace("__CAP__", str(INCONCLUSIVE_CAP)) \
    .replace("__KINDS__", _KINDS_WITH_AV_SQL).replace("__OUTCOME_ROWS__", _OUTCOME_ROWS) \
    .replace("__EVENT_OPENED__", EVENT_OPENED).replace("__EVENT_STAFF_ACTION__", EVENT_STAFF_ACTION)

# --- staff gateway plumbing -------------------------------------------------------------------

_STAFF_HEAD_DECLARE: Final = r"""
    v_now timestamptz;
    v_actor text;
    v_actor_id uuid;
    v_ref uuid;
    v_key text;
    v_action text;
    v_occ integer;
    v_w record;
    v_tok jsonb;
    v_body jsonb;
    v_idem text;
    v_result jsonb;
    v_fields jsonb := '[]'::jsonb;
    v_fresh jsonb;
    v_conflicts jsonb;
    v_digest text;
    v_stored record;
    v_ob jsonb;
    v_q jsonb;
    v_ctx record;
    v_material jsonb;
    v_a record;
    v_kind text;
    v_channel text;
    v_finding text;
    v_scope jsonb;
    v_content jsonb;
    v_lineage text;
    v_sv integer;
    v_limit text;
    v_reason text;
    v_level text;
    v_awaiting boolean;
    v_wreason text;
    v_review timestamptz;
    v_queue text;
    v_owner text;
    v_dim text;
    v_value text;
    v_confirmed boolean;
    v_env text;
    v_authority text;
    v_dtype text;
    v_remaining jsonb;
    v_closes jsonb;
    v_covered jsonb := '[]'::jsonb;
    v_sup record;
    v_auth jsonb;
    v_event uuid;
    v_meta jsonb;
    v_x record;
    v_s record;
    v_state text;
    v_prev_review timestamptz;
    v_contact_id bigint;
    v_item record;
    v_hseq integer;
    v_svc_id text;
    v_candidates integer;
"""


def _staff_gateway(keysets: tuple[tuple[str, ...], ...], body: str) -> str:
    """An ACTOR gateway: the frozen attribution shape, then FORBIDDEN before any read
    unless the principal is an actor who is active with read and act (t022, the m01 staff
    membership lock FIRST, then the appointment key - the E3b lock order)."""
    alternatives = " AND ".join(
        "v_keys IS DISTINCT FROM ARRAY[" + ", ".join(f"'{k}'" for k in sorted(
            ("attribution", "schema_version", *keys))) + "]::text[]"
        for keys in keysets)
    return ("\nDECLARE" + _DECLARE_COMMON + _STAFF_HEAD_DECLARE + "\nBEGIN" + _TENANT
            + f"\n    IF {alternatives} THEN\n        {_MALFORMED}\n    END IF;\n"
            + _ATTRIBUTION + r"""
    v_actor := v_attr OPERATOR(pg_catalog.->>) 'principal_id';
    v_actor_id := (v_actor)::uuid;
    IF (v_attr OPERATOR(pg_catalog.->>) 'principal_kind') <> 'actor'
       OR NOT {schema}.m01_staff_assignable(v_actor_id) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'FORBIDDEN';
    END IF;
    v_now := pg_catalog.clock_timestamp();
""" + body + "\nEND;\n")


_STAFF_REF_KEY: Final = (_uuid_field("appointment_ref", "v_ref")
                         + _text_field("obligation_key", "v_key", _KEY_RE))
_ACTION_RE: Final = "'^[a-z_]{1,32}$'"
_IDEM_RE: Final = "'^[A-Za-z0-9._:-]{1,128}$'"


def _refuse(code: str, fields: str | None = None) -> str:
    """A returned staff refusal (audited `staff_refused`), never a raise."""
    extra = "" if fields is None else f", 'fields', {fields}"
    return (f"""
        PERFORM {{schema}}.av_audit('staff_refused', v_actor, v_ref, NULL, NULL, NULL,
            pg_catalog.jsonb_build_object('code', '{code}', 'action', v_action,
                'obligation_key', v_key{extra}));
        RETURN pg_catalog.jsonb_build_object('schema_version', 1, 'outcome', '{code}'{extra});
""")


_MALFORMED_FIELDS: Final = _refuse("MALFORMED", "v_fields")

# --- the helper SQL shared by prepare / apply / packet / indicator (owner-only; t195) ----------

_STAFF_HELPERS_SQL: Final = r"""
-- t195:step:helpers
-- The freshness token of an occurrence (K01-K04, K12): every field the staff decision
-- rested on. `case_version` is the open E3a case's version (0 when none).
CREATE FUNCTION {schema}.av_staff_token(p_ref uuid, p_key text, p_occurrence integer)
    RETURNS jsonb
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT pg_catalog.jsonb_build_object(
    'case_version', COALESCE((SELECT c.case_version FROM {schema}.m05_el_cases AS c
                               WHERE c.appointment_ref = p_ref AND c.state = 'open'), 0),
    'context_revision', (SELECT max(x.revision) FROM {schema}.m05_av_contexts AS x
                          WHERE x.appointment_ref = p_ref),
    'assessment_revision', c.assessment_revision,
    'generation', c.generation,
    'input_fingerprint', {schema}.av_inputs(p_ref) ->> 'fingerprint',   -- the LIVE inputs
    'evidence_high_water', (SELECT COALESCE(max(e.seq), 0) FROM {schema}.m05_av_evidence AS e
                             WHERE e.appointment_ref = p_ref),
    'obligation_version', w.version,
    'occurrence', w.occurrence)
  FROM {schema}.m05_av_current AS c, {schema}.m05_av_work_state AS w
 WHERE c.appointment_ref = p_ref AND w.appointment_ref = p_ref
   AND w.obligation_key = p_key AND w.occurrence = p_occurrence
$body$;
-- The clinic-confirmation capability (`m05.clinic_confirm`): the m01 supervisor role
-- through the owner-readable standing (no new m01 role; OD-D3C2 patient_provided rule).
CREATE FUNCTION {schema}.av_staff_can_confirm(p_actor uuid) RETURNS boolean
    LANGUAGE sql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT COALESCE(({schema}.m01_staff_member_standing(p_actor) ->> 'assignable')::boolean, false)
       AND EXISTS (SELECT 1 FROM {schema}.m01_staff_roles AS r
                    WHERE r.staff_id = p_actor AND r.role IN ('supervisor', 'clinic_admin'))
$body$;
-- The linked item follows the work owner: assignee, version, a `claim` / `reassign` history
-- row (a real staff actor) and the transition record; nothing when the occurrence has no
-- item yet or the item is already resolved.
CREATE FUNCTION {schema}.av_item_assign(p_item uuid, p_ref uuid, p_key text, p_occurrence integer,
                                        p_assignee uuid, p_action text, p_actor text,
                                        p_now timestamptz) RETURNS void
    LANGUAGE plpgsql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_i record;
    v_seq integer;
BEGIN
    IF p_item IS NULL THEN
        RETURN;
    END IF;
    SELECT i.state, i.assignee_id, i.outcome_code, i.version INTO v_i
      FROM {schema}.m05_followup_items AS i WHERE i.item_id = p_item FOR UPDATE;
    IF NOT FOUND OR v_i.state = 'resolved' OR v_i.assignee_id IS NOT DISTINCT FROM p_assignee THEN
        RETURN;
    END IF;
    UPDATE {schema}.m05_followup_items SET assignee_id = p_assignee, version = version + 1
     WHERE item_id = p_item;
    SELECT COALESCE(max(h.seq), 0) + 1 INTO v_seq FROM {schema}.m05_followup_history AS h
     WHERE h.item_id = p_item;
    INSERT INTO {schema}.m05_followup_history (history_id, item_id, seq, action, actor_id, before,
        after, resolution_event_id, assertion_kind, created_at)
    VALUES (pg_catalog.gen_random_uuid(), p_item, v_seq, p_action, (p_actor)::uuid,
        pg_catalog.jsonb_build_object('state', v_i.state, 'assignee_id', v_i.assignee_id,
                                      'outcome_code', v_i.outcome_code),
        pg_catalog.jsonb_build_object('state', v_i.state, 'assignee_id', p_assignee,
                                      'outcome_code', v_i.outcome_code),
        NULL, NULL, p_now);
    PERFORM {schema}.av_item_transition(p_item, p_ref, p_key, p_occurrence, v_i.version, v_i.state,
                                        p_action, p_actor, p_now);
END;
$body$;
-- The ranked action codes of one obligation key in the current assessment.
CREATE FUNCTION {schema}.av_authorized_actions(p_ref uuid, p_key text) RETURNS jsonb
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT COALESCE(pg_catalog.jsonb_agg(x.value -> 'code' ORDER BY x.o), '[]'::jsonb)
  FROM {schema}.av_current_assessment(p_ref) AS a
 CROSS JOIN LATERAL pg_catalog.jsonb_array_elements(COALESCE(a.result -> 'actions', '[]'::jsonb))
       WITH ORDINALITY AS x(value, o)
 WHERE x.value ->> 'obligation_key' = p_key
$body$;
-- The label subset a packet or indicator carries (GOV-04: the fixed table, no payment or
-- coverage wording; the Python table is the pin, this is its SQL mirror for the surfaces).
CREATE FUNCTION {schema}.av_staff_labels(p_keys text[]) RETURNS jsonb
    LANGUAGE sql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT COALESCE(pg_catalog.jsonb_object_agg(k.key, k.label), '{}'::jsonb)
  FROM (VALUES __LABEL_ROWS__) AS k(key, label)
 WHERE k.key = ANY (p_keys)
$body$;
-- The staff packet (WRK-01/WRK-02, P04a): what the staff member needs and nothing more.
CREATE FUNCTION {schema}.av_staff_packet(p_ref uuid, p_key text, p_occurrence integer)
    RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_w record;
    v_ob jsonb;
    v_q jsonb;
    v_ctx jsonb := {schema}.av_current_context(p_ref);
    v_svc jsonb;
    v_cov record;
    v_a record;
    v_known jsonb;
    v_attempts jsonb;
    v_contacts jsonb;
    v_capture jsonb;
    v_route text;
    v_perms jsonb := {schema}.av_permissions();
    v_qtype text;
    v_labels text[];
BEGIN
    SELECT w.* INTO v_w FROM {schema}.m05_av_work_state AS w
     WHERE w.appointment_ref = p_ref AND w.obligation_key = p_key AND w.occurrence = p_occurrence;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    SELECT * INTO v_a FROM {schema}.av_current_assessment(p_ref);
    v_ob := {schema}.av_obligation(p_ref, p_key);
    IF v_ob IS NULL THEN
        v_ob := pg_catalog.jsonb_build_object('key', p_key, 'type', v_w.obligation_type,
            'question_type', v_w.question_type, 'scope', v_w.scope, 'state', v_w.state);
    END IF;
    v_q := COALESCE({schema}.av_obligation_question(p_ref, v_ob),
                    pg_catalog.jsonb_build_object('type', v_w.question_type, 'scope', v_w.scope));
    v_qtype := v_q ->> 'type';
    SELECT s.value INTO v_svc
      FROM pg_catalog.jsonb_array_elements(COALESCE(v_ctx -> 'services', '[]'::jsonb)) AS s(value)
     WHERE (v_q #>> '{scope,service_id}') IS NULL
        OR s.value ->> 'service_id' = v_q #>> '{scope,service_id}'
     LIMIT 1;
    SELECT c.payer_id, c.member_id INTO v_cov FROM {schema}.m05_el_coverage AS c
      JOIN {schema}.m05_el_appointments AS k ON k.appointment_ref = c.appointment_ref
       AND k.coverage_version = c.coverage_version
     WHERE c.appointment_ref = p_ref;
    -- every question's current evidence standing, in type order (accepted, or rejected
    -- with its reason, e.g. environment_mismatch), questions without evidence omitted
    SELECT COALESCE(pg_catalog.jsonb_agg(e.entry ORDER BY e.rank, e.qkey), '[]'::jsonb)
      INTO v_known
      FROM (SELECT q.value ->> 'key' AS qkey,
                   pg_catalog.array_position(ARRAY['M', 'B', 'N', 'A', 'policy'],
                                             q.value ->> 'type') AS rank,
                   pg_catalog.jsonb_build_object(
                       'question_type', q.value ->> 'type',
                       'finding', CASE WHEN pg_catalog.jsonb_array_length(COALESCE(
                                           q.value -> 'accepted', '[]'::jsonb)) > 0
                                       THEN q.value ->> 'finding' ELSE 'unknown' END,
                       'status', CASE WHEN pg_catalog.jsonb_array_length(COALESCE(
                                          q.value -> 'accepted', '[]'::jsonb)) > 0
                                      THEN 'accepted' ELSE 'rejected' END,
                       'reason', CASE WHEN pg_catalog.jsonb_array_length(COALESCE(
                                          q.value -> 'accepted', '[]'::jsonb)) > 0
                                      THEN q.value ->> 'reason'
                                      ELSE q.value #>> '{rejected,0,reason}' END,
                       'environment', q.value #>> '{rejected,0,environment}') AS entry
              FROM pg_catalog.jsonb_array_elements(COALESCE(v_a.result -> 'questions',
                                                             '[]'::jsonb)) AS q(value)
             WHERE pg_catalog.jsonb_array_length(COALESCE(q.value -> 'accepted', '[]'::jsonb)) > 0
                OR pg_catalog.jsonb_array_length(COALESCE(q.value -> 'rejected', '[]'::jsonb)) > 0
           ) AS e;
    SELECT COALESCE(pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object(
               'attempt_id', (t.attempt_id)::text, 'state', t.state,
               'operation_ref', t.operation_ref, 'reason', t.reason,
               'created_at', {schema}.av_iso(t.created_at)) ORDER BY t.created_at, t.attempt_id),
           '[]'::jsonb)
      INTO v_attempts
      FROM {schema}.m05_av_attempts AS t
     WHERE t.appointment_ref = p_ref AND (t.question_key)::text = v_q ->> 'key';
    SELECT COALESCE(pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object(
               'channel', c.channel, 'claim_level', c.claim_level,
               'awaiting_reply', c.awaiting_reply, 'actor', c.actor,
               'idempotency_key', c.idempotency_key, 'created_at', {schema}.av_iso(c.created_at),
               'limitations', (SELECT t.body FROM {schema}.m05_av_staff_text AS t
                                WHERE t.contact_id = c.contact_id AND t.kind = 'limitations'
                                ORDER BY t.text_id DESC LIMIT 1))
               ORDER BY c.contact_id), '[]'::jsonb)
      INTO v_contacts
      FROM {schema}.m05_av_contacts AS c
     WHERE c.appointment_ref = p_ref AND c.obligation_key = p_key AND c.occurrence = p_occurrence;
    IF v_w.obligation_type = 'disposition' THEN
        v_capture := pg_catalog.jsonb_build_object('required',
            pg_catalog.jsonb_build_array('type', 'reason', 'remaining'), 'optional', '[]'::jsonb);
    ELSIF v_w.obligation_type = 'clarification' THEN
        v_capture := pg_catalog.jsonb_build_object('required',
            pg_catalog.jsonb_build_array('dim', 'value', 'channel', 'observed_at'),
            'optional', pg_catalog.jsonb_build_array('clinic_confirmed', 'service_id'));
    ELSE
        v_capture := pg_catalog.jsonb_build_object(
            'required', COALESCE((SELECT pg_catalog.jsonb_agg(f.field ORDER BY f.o)
                                    FROM (SELECT x.field, pg_catalog.array_position(
                                                 ARRAY['finding', 'scope.procedure_code',
                                                       'scope.provider', 'observed_at',
                                                       'channel'], x.field) AS o
                                            FROM {schema}.m05_av_capture_fields AS x
                                           WHERE x.question_type = v_qtype AND x.required) AS f),
                                 '[]'::jsonb),
            'optional', COALESCE((SELECT pg_catalog.jsonb_agg(x.field ORDER BY x.field)
                                    FROM {schema}.m05_av_capture_fields AS x
                                   WHERE x.question_type = v_qtype AND NOT x.required),
                                 '[]'::jsonb));
    END IF;
    v_capture := v_capture || pg_catalog.jsonb_build_object('fields',
        (SELECT COALESCE(pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object(
                    'name', f.value #>> '{}',
                    'label', {schema}.av_staff_labels(ARRAY['capture.' || (f.value #>> '{}')])
                             ->> ('capture.' || (f.value #>> '{}')))), '[]'::jsonb)
           FROM pg_catalog.jsonb_array_elements(v_capture -> 'required') AS f(value)));
    v_route := COALESCE(v_q #>> '{route,availability}', 'none');
    v_labels := ARRAY['obligation.' || v_w.obligation_type, 'state.' || v_w.state,
                      'route.' || v_route, 'question.' || v_qtype];
    RETURN pg_catalog.jsonb_build_object(
        'schema_version', 1,
        'obligation_key', p_key, 'occurrence', p_occurrence,
        'obligation_type', v_w.obligation_type, 'state', v_w.state,
        'question', pg_catalog.jsonb_build_object('type', v_qtype, 'key', v_q ->> 'key',
            'scope', COALESCE(v_q -> 'scope', '{}'::jsonb), 'finding', v_q ->> 'finding',
            'adequacy', v_q ->> 'adequacy', 'reason', v_q ->> 'reason'),
        'why_required', {schema}.av_staff_labels(ARRAY['obligation.' || v_w.obligation_type])
                        ->> ('obligation.' || v_w.obligation_type),
        'service', pg_catalog.jsonb_build_object(
            'service_id', v_svc ->> 'service_id', 'category', v_svc ->> 'category',
            'confirmed', (v_svc -> 'confirmed'), 'codes', COALESCE(v_svc -> 'codes', '[]'::jsonb),
            'service_date', v_ctx ->> 'service_date', 'provider', v_ctx ->> 'provider',
            'site', v_ctx ->> 'site'),
        'insurance', pg_catalog.jsonb_build_object(
            'payer_id', v_cov.payer_id, 'product', NULL,
            'member_last4', CASE WHEN v_cov.member_id IS NULL THEN NULL
                                 ELSE pg_catalog.right(v_cov.member_id, 4) END),
        'known_evidence', v_known,
        'prior_attempts', v_attempts,
        'channel', pg_catalog.jsonb_build_object('route', v_route,
            'approved_destination', CASE WHEN v_perms @> '["PORTAL"]'::jsonb THEN 'PORTAL' END),
        'residual_question', pg_catalog.jsonb_build_object('type', v_qtype, 'key', v_q ->> 'key',
            'label', {schema}.av_staff_labels(ARRAY['question.' || v_qtype])
                     ->> ('question.' || v_qtype)),
        'capture', v_capture,
        'authorized_actions', {schema}.av_authorized_actions(p_ref, p_key),
        'owner', v_w.owner, 'queue', v_w.queue, 'due', {schema}.av_iso(v_w.due_at),
        'waiting', pg_catalog.jsonb_build_object('reason', v_w.waiting_reason,
            'review_at', {schema}.av_iso(v_w.review_at)),
        'contacts', v_contacts,
        'labels', {schema}.av_staff_labels(v_labels));
END;
$body$;
-- The appointment indicator (WRK-03, P01-P03): one assessment revision, read lock-free.
CREATE FUNCTION {schema}.av_staff_indicator(p_ref uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_a record;
    v_open jsonb;
    v_staff jsonb;
    v_auto jsonb;
    v_wait jsonb;
    v_doc jsonb;
    v_neg jsonb;
    v_disp boolean;
    v_completion boolean;
BEGIN
    SELECT * INTO v_a FROM {schema}.av_current_assessment(p_ref);
    IF v_a.revision IS NULL THEN
        RETURN NULL;
    END IF;
    SELECT COALESCE(pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object(
               'obligation_key', o.value ->> 'key', 'type', o.value ->> 'type',
               'question_type', o.value ->> 'question_type', 'state', o.value ->> 'state',
               'mode', o.value ->> 'mode', 'queue', o.value ->> 'queue')
               ORDER BY o.value ->> 'key' COLLATE "C"), '[]'::jsonb)
      INTO v_open
      FROM pg_catalog.jsonb_array_elements(COALESCE(v_a.result -> 'obligations', '[]'::jsonb))
           AS o(value)
     WHERE o.value ->> 'state' <> 'closed';
    SELECT COALESCE(pg_catalog.jsonb_agg(x.value), '[]'::jsonb) INTO v_staff
      FROM pg_catalog.jsonb_array_elements(v_open) AS x(value)
     WHERE x.value ->> 'mode' = 'staff' AND x.value ->> 'state' IN ('ready', 'blocked')
       AND x.value ->> 'type' <> 'documentation';
    SELECT COALESCE(pg_catalog.jsonb_agg(x.value), '[]'::jsonb) INTO v_auto
      FROM pg_catalog.jsonb_array_elements(v_open) AS x(value)
     WHERE x.value ->> 'mode' = 'system';
    SELECT COALESCE(pg_catalog.jsonb_agg(x.value), '[]'::jsonb) INTO v_wait
      FROM pg_catalog.jsonb_array_elements(v_open) AS x(value)
     WHERE x.value ->> 'mode' = 'staff' AND x.value ->> 'state' = 'waiting';
    SELECT COALESCE(pg_catalog.jsonb_agg(x.value), '[]'::jsonb) INTO v_doc
      FROM pg_catalog.jsonb_array_elements(v_open) AS x(value)
     WHERE x.value ->> 'type' = 'documentation';
    SELECT COALESCE(pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object(
               'question_type', q.value ->> 'type', 'finding', q.value ->> 'finding')
               ORDER BY q.value ->> 'key' COLLATE "C"), '[]'::jsonb)
      INTO v_neg
      FROM pg_catalog.jsonb_array_elements(COALESCE(v_a.result -> 'questions', '[]'::jsonb))
           AS q(value)
     WHERE q.value ->> 'finding' IN ('inactive', 'excluded', 'not_participating');
    v_disp := EXISTS (SELECT 1 FROM {schema}.m05_av_dispositions AS d
                       WHERE d.appointment_ref = p_ref
                         AND d.context_revision = v_a.context_revision)
              OR EXISTS (SELECT 1 FROM pg_catalog.jsonb_array_elements(COALESCE(
                              v_a.result -> 'obligations', '[]'::jsonb)) AS o(value)
                          WHERE o.value ->> 'basis' = 'disposition');
    v_completion := COALESCE((v_a.result ->> 'completion')::boolean, false);
    RETURN pg_catalog.jsonb_build_object(
        'schema_version', 1,
        'assessment_revision', v_a.revision, 'evaluated_at', {schema}.av_iso(v_a.evaluated_at),
        'follow_up', v_a.result ->> 'follow_up',
        'next_action', v_a.result #>> '{primary,code}',
        'requires_staff', v_staff, 'awaiting_automation', v_auto, 'waiting', v_wait,
        'documentation', v_doc,
        'verified', v_completion AND NOT v_disp AND v_neg = '[]'::jsonb,
        'disposition_based', v_disp, 'negative_findings', v_neg,
        'labels', {schema}.av_staff_labels(ARRAY['indicator.follow_up',
            'indicator.verified', 'indicator.disposition_based']));
END;
$body$;
-- The clock-free D1 instant text for `review` / `due` work fields.
REVOKE ALL ON FUNCTION {schema}.av_staff_token(uuid, text, integer),
    {schema}.av_item_assign(uuid, uuid, text, integer, uuid, text, text, timestamptz),
    {schema}.av_staff_can_confirm(uuid), {schema}.av_authorized_actions(uuid, text),
    {schema}.av_staff_labels(text[]), {schema}.av_staff_packet(uuid, text, integer),
    {schema}.av_staff_indicator(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION {schema}.av_staff_token(uuid, text, integer),
    {schema}.av_item_assign(uuid, uuid, text, integer, uuid, text, text, timestamptz),
    {schema}.av_staff_can_confirm(uuid), {schema}.av_authorized_actions(uuid, text),
    {schema}.av_staff_labels(text[]), {schema}.av_staff_packet(uuid, text, integer),
    {schema}.av_staff_indicator(uuid) TO haloflow_m05_owner;
"""

from haloflow.m05.av_staff_labels import LABELS as _LABELS  # noqa: E402 - rendered into t192

_LABEL_ROWS: Final = ", ".join(
    "('" + k.replace("'", "''") + "', '" + v.replace("'", "''") + "')" for k, v in _LABELS.items())
T192_SQL: Final = _T192_BASE + _STAFF_HELPERS_SQL.replace("__LABEL_ROWS__", _LABEL_ROWS)
assert not re.search(r"__[A-Z_]+__", T192_SQL), "unrendered t192"

# --- t195 prepare -----------------------------------------------------------------------------

_PREPARE_BODY: Final = _staff_gateway(
    (("appointment_ref", "obligation_key", "action"),
     ("appointment_ref", "obligation_key", "action", "occurrence")),
    _STAFF_REF_KEY + _text_field("action", "v_action", _ACTION_RE) + r"""
    IF p_command ? 'occurrence' THEN""" + _int_field("occurrence", "v_occ", 1, 1000000) + r"""
    END IF;
    IF v_action NOT IN (__ACTIONS__) THEN
        v_fields := '["action"]'::jsonb;""" + _MALFORMED_FIELDS + r"""
    END IF;
    IF v_occ IS NULL THEN
        SELECT w.* INTO v_w FROM {schema}.m05_av_work_state AS w
         WHERE w.appointment_ref = v_ref AND w.obligation_key = v_key AND w.state <> 'closed';
    ELSE
        SELECT w.* INTO v_w FROM {schema}.m05_av_work_state AS w
         WHERE w.appointment_ref = v_ref AND w.obligation_key = v_key AND w.occurrence = v_occ;
    END IF;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'NOT_OPEN';
    END IF;
    PERFORM {schema}.av_audit('staff_prepared', v_actor, v_ref, NULL, NULL, NULL,
        pg_catalog.jsonb_build_object('action', v_action, 'obligation_key', v_key,
                                      'occurrence', v_w.occurrence));
    RETURN pg_catalog.jsonb_build_object('schema_version', 1, 'outcome', 'ok',
        'action', v_action,
        'packet', {schema}.av_staff_packet(v_ref, v_key, v_w.occurrence),
        'token', {schema}.av_staff_token(v_ref, v_key, v_w.occurrence));
""").replace("__ACTIONS__", _in(ACTIONS))

# --- t197 packet / t198 indicator (READ) ------------------------------------------------------

_PACKET_BODY: Final = _staff_gateway((("appointment_ref", "obligation_key"),), _STAFF_REF_KEY + r"""
    SELECT w.* INTO v_w FROM {schema}.m05_av_work_state AS w
     WHERE w.appointment_ref = v_ref AND w.obligation_key = v_key
     ORDER BY (w.state <> 'closed') DESC, w.occurrence DESC LIMIT 1;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'NOT_OPEN';
    END IF;
    RETURN pg_catalog.jsonb_build_object('schema_version', 1, 'outcome', 'ok')
           || {schema}.av_staff_packet(v_ref, v_key, v_w.occurrence);
""")

_INDICATOR_BODY: Final = _staff_gateway((("appointment_ref",),),
                                        _uuid_field("appointment_ref", "v_ref") + r"""
    v_result := {schema}.av_staff_indicator(v_ref);
    IF v_result IS NULL THEN
        RETURN pg_catalog.jsonb_build_object('schema_version', 1, 'outcome', 'not_found');
    END IF;
    RETURN v_result || pg_catalog.jsonb_build_object('outcome', 'ok');
""")

# --- t196 apply -------------------------------------------------------------------------------

_STRUCTURED_KEYS: Final = ("kind", "finding", "scope", "channel", "claim_level", "awaiting_reply",
                           "waiting_reason", "review_at", "queue", "type", "dim", "value",
                           "observed_at", "clinic_confirmed", "supersedes", "remaining",
                           "service_id", "owner")

_APPLY_BODY: Final = _staff_gateway(
    (("appointment_ref", "obligation_key", "action", "token", "body", "idempotency_key"),),
    _STAFF_REF_KEY + _text_field("action", "v_action", _ACTION_RE)
    + _object_field("token", "v_tok") + _object_field("body", "v_body")
    + _text_field("idempotency_key", "v_idem", _IDEM_RE) + r"""
    -- the appointment key (the publisher's and the projection's lock; K04 serialisation)
    PERFORM 1 FROM {schema}.m05_el_appointments AS a WHERE a.appointment_ref = v_ref FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'NOT_OPEN';
    END IF;
    IF v_action NOT IN (__ACTIONS__) THEN
        v_fields := '["action"]'::jsonb;""" + _MALFORMED_FIELDS + r"""
    END IF;
    -- the occurrence the token names (for the idempotency identity), then the target
    v_occ := CASE WHEN pg_catalog.jsonb_typeof(v_tok -> 'occurrence') = 'number'
                  THEN (v_tok ->> 'occurrence')::integer END;
    -- 1. idempotency BEFORE freshness (K08, K09, K13): the same principal, key and request
    PERFORM {schema}.av_count('idempotency_lookup');
    v_digest := {schema}.av_digest(pg_catalog.jsonb_build_object('action', v_action,
        'body', v_body, 'token', v_tok));
    SELECT i.request_digest, i.result INTO v_stored FROM {schema}.m05_av_staff_idempotency AS i
     WHERE i.principal = v_actor AND i.appointment_ref = v_ref AND i.obligation_key = v_key
       AND i.occurrence = COALESCE(v_occ, -1) AND i.action = v_action
       AND i.idempotency_key = v_idem;
    IF FOUND THEN
        IF v_stored.request_digest = v_digest THEN
            RETURN v_stored.result;
        END IF;
        PERFORM {schema}.av_audit('staff_refused', v_actor, v_ref, NULL, NULL, NULL,
            pg_catalog.jsonb_build_object('code', 'IDEMPOTENCY_MISMATCH', 'action', v_action,
                                          'obligation_key', v_key));
        RETURN pg_catalog.jsonb_build_object('schema_version', 1,
                                             'outcome', 'IDEMPOTENCY_MISMATCH');
    END IF;
    -- 2. the target occurrence: a correction names its (possibly closed) occurrence; every
    -- other action works the open one
    IF v_action = 'correct_evidence' THEN
        SELECT w.* INTO v_w FROM {schema}.m05_av_work_state AS w
         WHERE w.appointment_ref = v_ref AND w.obligation_key = v_key
           AND w.occurrence = COALESCE(v_occ, -1) FOR UPDATE;
    ELSE
        SELECT w.* INTO v_w FROM {schema}.m05_av_work_state AS w
         WHERE w.appointment_ref = v_ref AND w.obligation_key = v_key AND w.state <> 'closed'
           FOR UPDATE;
    END IF;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'NOT_OPEN';
    END IF;
    -- 3. freshness (K01-K04, K12): every token field against the durable state now; a
    -- changed context revision or evidence high-water explains the derived fingerprint
    v_fresh := {schema}.av_staff_token(v_ref, v_key, v_w.occurrence);
    SELECT COALESCE(pg_catalog.jsonb_agg(k.key ORDER BY k.key), '[]'::jsonb) INTO v_conflicts
      FROM pg_catalog.jsonb_object_keys(v_fresh) AS k(key)
     WHERE (v_fresh -> k.key) IS DISTINCT FROM (v_tok -> k.key)
       AND NOT (k.key = 'input_fingerprint'
                AND ((v_fresh -> 'context_revision') IS DISTINCT FROM (v_tok -> 'context_revision')
                     OR (v_fresh -> 'evidence_high_water')
                        IS DISTINCT FROM (v_tok -> 'evidence_high_water')));
    IF v_conflicts <> '[]'::jsonb THEN
        PERFORM {schema}.av_audit('staff_conflict', v_actor, v_ref, NULL, NULL, NULL,
            pg_catalog.jsonb_build_object('action', v_action, 'obligation_key', v_key,
                'occurrence', v_w.occurrence, 'conflict_fields', v_conflicts));
        RETURN pg_catalog.jsonb_build_object('schema_version', 1, 'outcome', 'CONFLICT',
            'conflict_fields', v_conflicts,
            'packet', {schema}.av_staff_packet(v_ref, v_key, v_w.occurrence),
            'token', v_fresh,
            'submitted_structured', pg_catalog.jsonb_build_object('action', v_action)
                || (SELECT COALESCE(pg_catalog.jsonb_object_agg(b.key, b.value), '{}'::jsonb)
                      FROM pg_catalog.jsonb_each(v_body) AS b
                     WHERE b.key IN (__STRUCTURED__)));
    END IF;
    IF v_w.state = 'closed' AND v_action <> 'correct_evidence' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'OCCURRENCE_CLOSED';
    END IF;
    SELECT * INTO v_a FROM {schema}.av_current_assessment(v_ref);
    v_ob := COALESCE({schema}.av_obligation(v_ref, v_key), pg_catalog.jsonb_build_object(
        'key', v_key, 'type', v_w.obligation_type, 'question_type', v_w.question_type,
        'scope', v_w.scope));
    v_q := {schema}.av_obligation_question(v_ref, v_ob);
    SELECT x.revision, x.material, x.coverage_version INTO v_ctx FROM {schema}.m05_av_contexts AS x
     WHERE x.appointment_ref = v_ref ORDER BY x.revision DESC LIMIT 1;
    v_material := v_ctx.material;
    v_auth := {schema}.av_authorized_actions(v_ref, v_key);
    v_meta := '{}'::jsonb;
    v_state := v_w.state;
    -- 4. validation and effects per action
    IF v_action = 'claim' THEN
        UPDATE {schema}.m05_av_work_state SET owner = v_actor, version = version + 1,
               updated_at = v_now
         WHERE appointment_ref = v_ref AND obligation_key = v_key AND occurrence = v_w.occurrence;
        PERFORM {schema}.av_item_assign(v_w.item_id, v_ref, v_key, v_w.occurrence, v_actor_id,
                                        'claim', v_actor, v_now);
    ELSIF v_action = 'reassign' THEN
        v_queue := v_body ->> 'queue';
        v_wreason := v_body ->> 'waiting_reason';
        v_owner := v_body ->> 'owner';
        IF v_queue IS NOT NULL AND v_queue !~ '^[a-z_]{1,16}$' THEN
            v_fields := v_fields || '"queue"'::jsonb;
        END IF;
        -- the proposed owner must be active staff of the tenant with read and act (t022,
        -- the membership lock); the shape alone proves nothing
        IF v_owner IS NOT NULL AND (v_owner !~ c_uuid
                                    OR NOT {schema}.m01_staff_assignable((v_owner)::uuid)) THEN
            v_fields := v_fields || '"owner"'::jsonb;
        END IF;
        IF v_wreason IS NOT NULL AND v_wreason NOT IN (__WAITING__) THEN
            v_fields := v_fields || '"waiting_reason"'::jsonb;
        END IF;
        IF v_body ? 'review_at' THEN
            v_review := {schema}.av_parse_instant(v_body ->> 'review_at');
            IF v_review IS NULL THEN
                v_fields := v_fields || '"review_at"'::jsonb;
            END IF;
        END IF;
        IF v_wreason IS NOT NULL AND NOT (v_body ? 'review_at') THEN
            v_fields := v_fields || '"review_at"'::jsonb;
        END IF;
        IF v_fields <> '[]'::jsonb THEN""" + _MALFORMED_FIELDS + r"""
        END IF;
        v_state := CASE WHEN v_wreason IS NOT NULL THEN 'waiting' ELSE v_w.state END;
        UPDATE {schema}.m05_av_work_state
           SET queue = COALESCE(v_queue, queue), owner = COALESCE(v_owner, owner),
               state = v_state,
               waiting_reason = CASE WHEN v_wreason IS NOT NULL THEN v_wreason
                                     WHEN v_state = 'waiting' THEN waiting_reason ELSE 'none' END,
               review_at = COALESCE(v_review, review_at),
               review_woken_at = CASE WHEN v_review IS NOT NULL
                                           AND v_review IS DISTINCT FROM review_at THEN NULL
                                      ELSE review_woken_at END,
               version = version + 1, updated_at = v_now
         WHERE appointment_ref = v_ref AND obligation_key = v_key AND occurrence = v_w.occurrence;
        IF v_owner IS NOT NULL AND v_owner IS DISTINCT FROM v_w.owner THEN
            PERFORM {schema}.av_item_assign(v_w.item_id, v_ref, v_key, v_w.occurrence,
                                            (v_owner)::uuid, 'reassign', v_actor, v_now);
        END IF;
        PERFORM {schema}.av_mark_stale(v_ref);
    ELSIF v_action IN ('record_evidence', 'correct_evidence') THEN
        v_kind := v_body ->> 'kind';
        v_channel := v_body ->> 'channel';
        IF v_kind IS NULL OR v_kind NOT IN ('answer', 'contact', 'clarification_answer') THEN
            v_fields := '["kind"]'::jsonb;""" + _MALFORMED_FIELDS + r"""
        END IF;
        IF v_action = 'correct_evidence' AND v_kind <> 'answer' THEN
            v_fields := '["kind"]'::jsonb;""" + _MALFORMED_FIELDS + r"""
        END IF;
        IF v_channel IS NULL OR v_channel NOT IN (__CHANNELS__) THEN
            v_fields := '["channel"]'::jsonb;""" + _MALFORMED_FIELDS + r"""
        END IF;
        v_limit := v_body ->> 'limitations';
        IF v_limit IS NOT NULL AND (pg_catalog.jsonb_typeof(v_body -> 'limitations') <> 'string'
                                    OR pg_catalog.char_length(v_limit) NOT BETWEEN 1 AND 500) THEN
            v_fields := '["limitations"]'::jsonb;""" + _MALFORMED_FIELDS + r"""
        END IF;
        IF v_channel = 'other' AND v_limit IS NULL THEN
            v_fields := '["limitations"]'::jsonb;""" + _MALFORMED_FIELDS + r"""
        END IF;
        v_env := COALESCE((SELECT s.channel_environments ->> v_channel
                             FROM {schema}.m05_av_settings AS s), v_material ->> 'environment');
        v_authority := CASE v_channel __AUTHORITY__ END;
        IF v_kind = 'contact' THEN
            v_level := v_body ->> 'claim_level';
            v_awaiting := CASE WHEN pg_catalog.jsonb_typeof(v_body -> 'awaiting_reply') = 'boolean'
                               THEN (v_body ->> 'awaiting_reply')::boolean END;
            v_wreason := v_body ->> 'waiting_reason';
            IF v_level IS NULL OR v_level NOT IN (__CLAIM_LEVELS__) THEN
                v_fields := v_fields || '"claim_level"'::jsonb;
            END IF;
            IF v_awaiting IS NULL THEN
                v_fields := v_fields || '"awaiting_reply"'::jsonb;
            END IF;
            IF v_awaiting THEN
                IF v_wreason IS NULL OR v_wreason NOT IN (__WAITING__) THEN
                    v_fields := v_fields || '"waiting_reason"'::jsonb;
                END IF;
                v_review := {schema}.av_parse_instant(v_body ->> 'review_at');
                IF v_review IS NULL THEN
                    v_fields := v_fields || '"review_at"'::jsonb;
                END IF;
            END IF;
            IF v_fields <> '[]'::jsonb THEN""" + _MALFORMED_FIELDS + r"""
            END IF;
            INSERT INTO {schema}.m05_av_contacts (appointment_ref, obligation_key, occurrence,
                channel, claim_level, awaiting_reply, actor, idempotency_key, created_at)
            VALUES (v_ref, v_key, v_w.occurrence, v_channel, v_level, v_awaiting, v_actor, v_idem,
                    v_now)
            RETURNING contact_id INTO v_contact_id;
            IF v_limit IS NOT NULL THEN
                INSERT INTO {schema}.m05_av_staff_text (appointment_ref, obligation_key,
                    occurrence, kind, body, actor, idempotency_key, contact_id, created_at)
                VALUES (v_ref, v_key, v_w.occurrence, 'limitations', v_limit, v_actor, v_idem,
                        v_contact_id, v_now);
            END IF;
            v_state := CASE WHEN v_awaiting THEN 'waiting' ELSE 'open' END;
            UPDATE {schema}.m05_av_work_state
               SET state = v_state,
                   waiting_reason = CASE WHEN v_awaiting THEN v_wreason ELSE 'none' END,
                   review_at = CASE WHEN v_awaiting THEN v_review END,
                   review_woken_at = CASE WHEN v_awaiting AND v_review IS DISTINCT FROM review_at
                                          THEN NULL WHEN v_awaiting THEN review_woken_at END,
                   version = version + 1, updated_at = v_now
             WHERE appointment_ref = v_ref AND obligation_key = v_key
               AND occurrence = v_w.occurrence;
            PERFORM {schema}.av_mark_stale(v_ref);
            v_meta := pg_catalog.jsonb_build_object('limitations_digest',
                                                    {schema}.av_text_digest(v_limit));
        ELSIF v_kind = 'clarification_answer' THEN
            v_dim := v_body ->> 'dim';
            v_value := v_body ->> 'value';
            v_confirmed := COALESCE((v_body ->> 'clinic_confirmed')::boolean, false);
            IF v_dim IS NULL OR v_dim NOT IN ('category', 'site', 'provider', 'procedure_code') THEN
                v_fields := v_fields || '"dim"'::jsonb;
            END IF;
            IF v_value IS NULL OR pg_catalog.jsonb_typeof(v_body -> 'value') <> 'string'
               OR v_value !~ '^[A-Za-z0-9_.-]{1,64}$' THEN
                v_fields := v_fields || '"value"'::jsonb;
            END IF;
            IF {schema}.av_parse_instant(v_body ->> 'observed_at') IS NULL THEN
                v_fields := v_fields || '"observed_at"'::jsonb;
            END IF;
            -- R6 / OD-D3C2: a value that adds or confirms a clinical service (the category,
            -- a procedure code) needs an EMR record or the explicit confirmation of an
            -- authorised principal (verified standing with a supervisor or clinic_admin
            -- role); a patient's report alone never confirms one. Any other actor who
            -- claims the confirmation is FORBIDDEN.
            IF v_dim IN ('category', 'procedure_code') AND v_channel <> 'emr_record' THEN
                IF NOT v_confirmed THEN
                    v_fields := v_fields || '"channel"'::jsonb;
                ELSIF NOT {schema}.av_staff_can_confirm(v_actor_id) THEN
                    RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'FORBIDDEN';
                END IF;
            END IF;
            -- a service-specific clarification binds to exactly one service: the named
            -- one, or the only candidate - the UNRESOLVED services for a category, every
            -- service for a procedure code; several candidates without a name stay
            -- ambiguous. Appointment-wide dims (site, provider) carry no service binding.
            v_svc_id := NULL;
            IF v_dim IN ('category', 'procedure_code') THEN
                v_svc_id := v_body ->> 'service_id';
                SELECT count(*) INTO v_candidates
                  FROM pg_catalog.jsonb_array_elements(COALESCE(v_material -> 'services',
                                                                 '[]'::jsonb)) AS sv(value)
                 WHERE (v_dim = 'procedure_code'
                        OR COALESCE((sv.value ->> 'confirmed')::boolean, false) = false)
                   AND (v_svc_id IS NULL OR sv.value ->> 'service_id' = v_svc_id);
                IF v_svc_id IS NULL AND v_candidates = 1 THEN
                    SELECT sv.value ->> 'service_id' INTO v_svc_id
                      FROM pg_catalog.jsonb_array_elements(COALESCE(v_material -> 'services',
                                                                     '[]'::jsonb)) AS sv(value)
                     WHERE v_dim = 'procedure_code'
                        OR COALESCE((sv.value ->> 'confirmed')::boolean, false) = false;
                END IF;
                IF v_svc_id IS NULL OR v_candidates <> 1 THEN
                    v_fields := v_fields || '"service_id"'::jsonb;
                END IF;
            END IF;
            IF v_dim = 'category' AND v_value IS NOT NULL AND NOT EXISTS (
                   SELECT 1 FROM {schema}.m05_av_settings AS s
                   CROSS JOIN LATERAL pg_catalog.jsonb_array_elements(
                       COALESCE(s.policy -> 'templates', '[]'::jsonb)) AS t(value)
                   WHERE t.value ->> 'category' = v_value) THEN
                v_fields := v_fields || '"value"'::jsonb;
            END IF;
            IF v_fields <> '[]'::jsonb THEN""" + _MALFORMED_FIELDS + r"""
            END IF;
            v_q := COALESCE(v_q, pg_catalog.jsonb_build_object('key', v_key, 'type',
                            v_w.question_type, 'scope', v_w.scope));
            v_lineage := 'staff:' || v_key || ':' || (v_w.occurrence)::text;
            SELECT COALESCE(max(e.source_version), 0) + 1 INTO v_sv
              FROM {schema}.m05_av_evidence AS e
             WHERE e.lineage_key = v_lineage;
            v_content := pg_catalog.jsonb_build_object(
                'value', pg_catalog.jsonb_build_object('kind', 'clarification'),
                'finding', 'clarified', 'dim', v_dim, 'clarification', v_value,
                'service_id', v_svc_id,
                'scope', COALESCE(v_q -> 'scope', '{}'::jsonb),
                'observed_at', v_body ->> 'observed_at', 'source_class', 'staff',
                'environment', v_env,
                'origin', pg_catalog.jsonb_build_object('channel', v_channel,
                    'reference', COALESCE(v_body ->> 'reference', 'unavailable'),
                    'author', v_actor, 'limitations_digest', {schema}.av_text_digest(v_limit)),
                'authority', v_authority,
                'clinic_confirmed_by', CASE WHEN v_confirmed THEN v_actor END);
            PERFORM {schema}.av_append(v_ref, COALESCE(v_ctx.coverage_version, 1),
                v_q ->> 'key', v_q ->> 'type', COALESCE(v_q #>> '{scope,coverage_id}', ''),
                v_material ->> 'patient', v_lineage, v_sv, v_content, v_ctx.revision, v_actor);
            IF v_limit IS NOT NULL THEN
                INSERT INTO {schema}.m05_av_staff_text (appointment_ref, obligation_key,
                    occurrence, kind, body, actor, idempotency_key, created_at)
                VALUES (v_ref, v_key, v_w.occurrence, 'limitations', v_limit, v_actor, v_idem,
                        v_now);
            END IF;
            UPDATE {schema}.m05_av_work_state SET version = version + 1, updated_at = v_now
             WHERE appointment_ref = v_ref AND obligation_key = v_key
               AND occurrence = v_w.occurrence;
            v_meta := pg_catalog.jsonb_build_object('limitations_digest',
                                                    {schema}.av_text_digest(v_limit));
        ELSE
            -- an answer: a payer fact needs a payer-fact channel (R6: never patient_provided)
            IF v_channel NOT IN (__PAYER_CHANNELS__) THEN
                v_fields := '["channel"]'::jsonb;""" + _MALFORMED_FIELDS + r"""
            END IF;
            IF v_q IS NULL THEN
                v_fields := '["question"]'::jsonb;""" + _MALFORMED_FIELDS + r"""
            END IF;
            v_finding := v_body ->> 'finding';
            IF v_finding IS NULL OR NOT EXISTS (SELECT 1
                                                  FROM {schema}.m05_av_evidence_contracts AS c
                                                 WHERE c.question_type = v_q ->> 'type'
                                                   AND c.finding = v_finding) THEN
                v_fields := v_fields || '"finding"'::jsonb;
            END IF;
            v_scope := COALESCE(v_body -> 'scope', '{}'::jsonb);
            IF pg_catalog.jsonb_typeof(v_scope) <> 'object' THEN
                v_scope := '{}'::jsonb;
            END IF;
            FOR v_x IN SELECT f.field FROM {schema}.m05_av_capture_fields AS f
                        WHERE f.question_type = v_q ->> 'type' AND f.required
                          AND f.field LIKE 'scope.%' ORDER BY f.field LOOP
                IF pg_catalog.jsonb_typeof(v_scope -> pg_catalog.substr(v_x.field, 7)) IS DISTINCT
                   FROM 'string' THEN
                    v_fields := v_fields || pg_catalog.to_jsonb(v_x.field);
                END IF;
            END LOOP;
            IF (v_scope ? 'provider') AND (v_scope ->> 'provider') IS DISTINCT FROM
               (v_material ->> 'provider') THEN
                v_fields := v_fields || '"scope.provider"'::jsonb;
            END IF;
            IF (v_scope ? 'site') AND (v_scope ->> 'site') IS DISTINCT FROM (v_material ->> 'site')
            THEN
                v_fields := v_fields || '"scope.site"'::jsonb;
            END IF;
            IF {schema}.av_parse_instant(v_body ->> 'observed_at') IS NULL THEN
                v_fields := v_fields || '"observed_at"'::jsonb;
            END IF;
            FOR v_x IN SELECT n FROM pg_catalog.unnest(ARRAY['valid_from', 'valid_to']) AS n LOOP
                IF v_body ? v_x.n AND {schema}.av_parse_instant(v_body ->> v_x.n) IS NULL THEN
                    v_fields := v_fields || pg_catalog.to_jsonb(v_x.n);
                END IF;
            END LOOP;
            v_lineage := 'staff:' || v_key || ':' || (v_w.occurrence)::text;
            SELECT COALESCE(max(e.source_version), 0) INTO v_sv FROM {schema}.m05_av_evidence AS e
             WHERE e.lineage_key = v_lineage;
            IF v_action = 'correct_evidence' THEN
                -- the superseded row must be the latest row of THIS lineage (W12)
                SELECT e.seq, e.source_version INTO v_sup FROM {schema}.m05_av_evidence AS e
                 WHERE e.appointment_ref = v_ref AND e.lineage_key = v_lineage
                   AND pg_catalog.jsonb_typeof(v_body #> '{supersedes,seq}') = 'number'
                   AND e.seq = (v_body #>> '{supersedes,seq}')::bigint
                   AND e.source_version = v_sv
                   AND (v_body #>> '{supersedes,source_version}')::integer = v_sv;
                IF NOT FOUND THEN
                    v_fields := v_fields || '"supersedes"'::jsonb;
                END IF;
            END IF;   -- a further answer on the lineage is a newer observation (W19)
            IF v_fields <> '[]'::jsonb THEN""" + _MALFORMED_FIELDS + r"""
            END IF;
            v_sv := v_sv + 1;
            v_content := pg_catalog.jsonb_build_object(
                'value', pg_catalog.jsonb_build_object('kind', v_finding),
                'finding', v_finding,
                'scope', COALESCE(v_q -> 'scope', '{}'::jsonb) || v_scope,
                'observed_at', v_body ->> 'observed_at', 'source_class', 'staff',
                'environment', v_env,
                'origin', pg_catalog.jsonb_build_object('channel', v_channel,
                    'reference', COALESCE(v_body ->> 'reference', 'unavailable'),
                    'author', v_actor, 'limitations_digest', {schema}.av_text_digest(v_limit)),
                'authority', v_authority, 'clinic_confirmed_by', NULL)
                || CASE WHEN v_body ? 'valid_from'
                        THEN pg_catalog.jsonb_build_object('valid_from', v_body -> 'valid_from')
                        ELSE '{}'::jsonb END
                || CASE WHEN v_body ? 'valid_to'
                        THEN pg_catalog.jsonb_build_object('valid_to', v_body -> 'valid_to')
                        ELSE '{}'::jsonb END
                || CASE WHEN v_body ? 'conditions'
                        THEN pg_catalog.jsonb_build_object('conditions', v_body -> 'conditions')
                        ELSE '{}'::jsonb END;
            PERFORM {schema}.av_append(v_ref, COALESCE(v_ctx.coverage_version, 1),
                v_q ->> 'key', v_q ->> 'type', COALESCE(v_q #>> '{scope,coverage_id}', ''),
                v_material ->> 'patient', v_lineage, v_sv, v_content, v_ctx.revision, v_actor);
            IF v_limit IS NOT NULL THEN
                INSERT INTO {schema}.m05_av_staff_text (appointment_ref, obligation_key,
                    occurrence, kind, body, actor, idempotency_key, created_at)
                VALUES (v_ref, v_key, v_w.occurrence, 'limitations', v_limit, v_actor, v_idem,
                        v_now);
            END IF;
            IF v_w.state <> 'closed' THEN
                UPDATE {schema}.m05_av_work_state SET version = version + 1, updated_at = v_now
                 WHERE appointment_ref = v_ref AND obligation_key = v_key
                   AND occurrence = v_w.occurrence;
            END IF;
            v_meta := pg_catalog.jsonb_build_object('limitations_digest',
                                                    {schema}.av_text_digest(v_limit));
        END IF;
    ELSIF v_action = 'disposition' THEN
        -- authorised only where the assessment ranks a clinic decision for this obligation
        IF NOT (v_auth @> '["DISPOSE"]'::jsonb OR v_auth @> '["HANDOFF_AUTH"]'::jsonb) THEN""" \
    + _refuse("ACTION_NOT_AUTHORIZED") + r"""
        END IF;
        v_dtype := v_body ->> 'type';
        v_reason := v_body ->> 'reason';
        v_remaining := v_body -> 'remaining';
        IF v_dtype IS NULL OR v_dtype NOT IN (__DISPOSITION_TYPES__) THEN
            v_fields := v_fields || '"type"'::jsonb;
        END IF;
        IF v_reason IS NULL OR pg_catalog.jsonb_typeof(v_body -> 'reason') <> 'string'
           OR pg_catalog.btrim(v_reason) = '' OR pg_catalog.char_length(v_reason) > 500 THEN
            v_fields := v_fields || '"reason"'::jsonb;
        END IF;
        IF pg_catalog.jsonb_typeof(v_remaining) IS DISTINCT FROM 'object' THEN
            v_fields := v_fields || '"remaining"'::jsonb;
            v_remaining := '{}'::jsonb;
        END IF;
        -- every required question with an open obligation must be accounted for
        FOR v_x IN SELECT DISTINCT q.value ->> 'key' AS qkey
                     FROM pg_catalog.jsonb_array_elements(COALESCE(v_a.result -> 'obligations',
                                                                   '[]'::jsonb)) AS o(value)
                     JOIN pg_catalog.jsonb_array_elements(COALESCE(v_a.result -> 'questions',
                                                                   '[]'::jsonb)) AS q(value)
                       ON q.value ->> 'type' = o.value ->> 'question_type'
                      AND COALESCE(q.value -> 'scope', '{}'::jsonb)
                          = COALESCE(o.value -> 'scope', '{}'::jsonb)
                    WHERE o.value ->> 'state' <> 'closed'
                      AND q.value ->> 'requiredness' = 'required'
                    ORDER BY 1 LOOP
            IF NOT (v_remaining ? v_x.qkey) THEN
                v_fields := v_fields || pg_catalog.to_jsonb(v_x.qkey);
            END IF;
        END LOOP;
        IF v_fields <> '[]'::jsonb THEN""" + _MALFORMED_FIELDS + r"""
        END IF;
        -- the decision closes this obligation's scope and every open occurrence it covers
        v_closes := pg_catalog.jsonb_build_array(COALESCE(v_ob -> 'scope', '{}'::jsonb));
        INSERT INTO {schema}.m05_av_dispositions (appointment_ref, context_revision, obligation_key,
            occurrence, type, actor, reason_digest, closes, remaining, created_at)
        VALUES (v_ref, v_ctx.revision, v_key, v_w.occurrence, v_dtype, v_actor,
                {schema}.av_text_digest(v_reason), v_closes, v_remaining, v_now);
        INSERT INTO {schema}.m05_av_staff_text (appointment_ref, obligation_key, occurrence, kind,
            body, actor, idempotency_key, created_at)
        VALUES (v_ref, v_key, v_w.occurrence, 'reason', v_reason, v_actor, v_idem, v_now);
        FOR v_x IN SELECT w.* FROM {schema}.m05_av_work_state AS w
                    WHERE w.appointment_ref = v_ref AND w.state <> 'closed'
                      AND (w.obligation_key = v_key
                           OR (w.obligation_type = 'disposition' AND w.scope <@ (v_ob -> 'scope')))
                    ORDER BY w.obligation_key LOOP
            UPDATE {schema}.m05_av_work_state
               SET state = 'closed', waiting_reason = 'none', closed_basis = 'disposition',
                   closed_reason = v_dtype, closed_at = v_now, version = version + 1,
                   updated_at = v_now
             WHERE appointment_ref = v_ref AND obligation_key = v_x.obligation_key
               AND occurrence = v_x.occurrence;
            IF v_x.item_id IS NOT NULL THEN
                SELECT i.version, i.state INTO v_item FROM {schema}.m05_followup_items AS i
                 WHERE i.item_id = v_x.item_id;
                UPDATE {schema}.m05_followup_items
                   SET state = 'resolved', version = version + 1, outcome_code = 'av_disposition'
                 WHERE item_id = v_x.item_id AND state <> 'resolved';
                IF FOUND THEN
                    PERFORM {schema}.av_item_transition(v_x.item_id, v_ref,
                        (v_x.obligation_key)::text, v_x.occurrence, v_item.version, v_item.state,
                        'disposition', v_actor, v_now);
                END IF;
            END IF;
            v_covered := v_covered || pg_catalog.jsonb_build_object('obligation_key',
                (v_x.obligation_key)::text, 'occurrence', v_x.occurrence);
        END LOOP;
        v_state := 'closed';
        PERFORM {schema}.av_mark_stale(v_ref);
        v_meta := pg_catalog.jsonb_build_object('reason_digest', {schema}.av_text_digest(v_reason),
                                                'disposition_type', v_dtype);
    END IF;
    -- 5. the record: audit, idempotency, and the event the staff service appends (one
    -- `m05_av_staff_action` per accepted action; digests only - P04)
    SELECT w.version, w.state INTO v_s FROM {schema}.m05_av_work_state AS w
     WHERE w.appointment_ref = v_ref AND w.obligation_key = v_key AND w.occurrence = v_w.occurrence;
    v_event := {schema}.av_uuid_det('avact' || pg_catalog.chr(31) || v_actor || pg_catalog.chr(31)
        || (v_ref)::text || pg_catalog.chr(31) || v_key || pg_catalog.chr(31)
        || (v_w.occurrence)::text || pg_catalog.chr(31) || v_action || pg_catalog.chr(31)
        || v_idem);
    v_meta := pg_catalog.jsonb_build_object(
        'action', v_action, 'appointment_ref', (v_ref)::text, 'obligation_key', v_key,
        'occurrence', v_w.occurrence, 'idempotency_key', v_idem, 'request_digest', v_digest,
        'limitations_digest', v_meta -> 'limitations_digest',
        'reason_digest', v_meta -> 'reason_digest', 'result_code', 'ok',
        'versions', pg_catalog.jsonb_build_object('obligation_version', v_s.version,
            'context_revision', v_ctx.revision, 'assessment_revision', v_a.revision));
    v_result := pg_catalog.jsonb_build_object('schema_version', 1, 'outcome', 'ok',
        'action', v_action, 'obligation_key', v_key, 'occurrence', v_w.occurrence,
        'version', v_s.version, 'state', v_s.state, 'covered', v_covered,
        'event', pg_catalog.jsonb_build_object('event_id', (v_event)::text,
            'event_type', '__EVENT_STAFF_ACTION__', 'dedupe_key', 'avact:' ||
            pg_catalog.replace((v_event)::text, '-', ''),
            'patient_id', (SELECT (k.patient_id)::text FROM {schema}.m05_el_appointments AS k
                            WHERE k.appointment_ref = v_ref),
            'occurred_at', {schema}.av_iso(v_now), 'metadata', v_meta));
    INSERT INTO {schema}.m05_av_staff_idempotency (principal, appointment_ref, obligation_key,
        occurrence, action, idempotency_key, request_digest, result, created_at)
    VALUES (v_actor, v_ref, v_key, COALESCE(v_occ, -1), v_action, v_idem, v_digest, v_result,
            v_now);
    PERFORM {schema}.av_audit('staff_action', v_actor, v_ref, NULL, v_ctx.revision, v_a.generation,
        v_meta);
    RETURN v_result;
""").replace("__ACTIONS__", _in(ACTIONS)).replace("__CHANNELS__", _in(CHANNELS)) \
    .replace("__CLAIM_LEVELS__", _in(CLAIM_LEVELS)).replace("__WAITING__", _in(WAITING_REASONS)) \
    .replace("__PAYER_CHANNELS__", _in(PAYER_FACT_CHANNELS)) \
    .replace("__DISPOSITION_TYPES__", _in(DISPOSITION_TYPES)) \
    .replace("__STRUCTURED__", _in(_STRUCTURED_KEYS)).replace("__AUTHORITY__", _AUTHORITY_CASE) \
    .replace("__EVENT_STAFF_ACTION__", EVENT_STAFF_ACTION)
assert not re.search(r"__[A-Z_]+__", _APPLY_BODY), "unrendered"

# --- t193 publish_v2 --------------------------------------------------------------------------

_PUBLISH_V2: Final = _gateway(
    ("appointment_ref", "assessment", "evaluation_instant", "input_fingerprint",
     "read_generation"), """
    v_ref uuid;
    v_assessment jsonb;
    v_instant timestamptz;
    v_fp text;
    v_read bigint;
    v_c record;
    v_in jsonb;
    v_digest text;
    v_cur record;
    v_rev integer;
    v_ctx_rev integer;
    v_requeue timestamptz;
    v_ob jsonb;
    v_t record;
    v_instant_text text;
    v_proj jsonb;
    v_fault text;
""", _uuid_field("appointment_ref", "v_ref") + _object_field("assessment", "v_assessment")
    + _text_field("evaluation_instant", "v_instant_text", _INSTANT_RE)
    + _text_field("input_fingerprint", "v_fp", _KEY_RE)
    + _int_field("read_generation", "v_read", 0, 2000000000) + r"""
    v_instant := {schema}.av_parse_instant(v_instant_text);""", _LOCK_KEY + _HAS_CONTEXT + r"""
    PERFORM {schema}.av_count('statements');
    SELECT c.* INTO v_c FROM {schema}.m05_av_current AS c WHERE c.appointment_ref = v_ref
       FOR UPDATE;
    SELECT h.publisher_fault INTO v_fault FROM {schema}.m05_av_test_hooks AS h;
    v_in := {schema}.av_inputs(v_ref);
    v_requeue := GREATEST(v_instant, v_c.evaluation_instant);
    IF v_fp <> v_in OPERATOR(pg_catalog.->>) 'fingerprint' THEN
        RETURN """ + _out(outcome="'discarded_stale_inputs'",
                          requeue_instant="{schema}.av_iso(v_requeue)") + r""";
    END IF;
    IF v_read <> v_c.generation THEN
        RETURN """ + _out(outcome="'discarded_stale_generation'",
                          requeue_instant="{schema}.av_iso(v_requeue)") + r""";
    END IF;
    v_digest := {schema}.av_digest(v_assessment);
    IF v_c.evaluation_instant IS NOT NULL THEN
        IF v_instant < v_c.evaluation_instant THEN
            -- the requeue instant is always given (v2): the publisher re-evaluates at the
            -- current instant and lands on `already_current` or a new revision
            RETURN """ + _out(outcome="'discarded_older_instant'",
                              requeue_instant="{schema}.av_iso(v_c.evaluation_instant)") + r""";
        END IF;
        IF v_fp = v_c.input_fingerprint THEN
            SELECT a.result, a.result_digest INTO v_cur FROM {schema}.m05_av_assessments AS a
             WHERE a.appointment_ref = v_ref AND a.revision = v_c.assessment_revision;
            -- the same material (the instant-bound trace and replay record aside): project
            -- the work; current unless the projection changed it. The work state is an
            -- input the fingerprint does not cover, so a changed material at the same
            -- instant is a new revision here, not t158's nondeterminism alert (v2).
            IF {schema}.av_digest(v_assessment OPERATOR(pg_catalog.-) 'trace'
                                  OPERATOR(pg_catalog.-) 'replay_record')
               = {schema}.av_digest(v_cur.result OPERATOR(pg_catalog.-) 'trace'
                                    OPERATOR(pg_catalog.-) 'replay_record') THEN
                v_proj := {schema}.av_project_work(v_ref, v_now);
                IF NOT (v_proj OPERATOR(pg_catalog.->>) 'changed')::boolean THEN
                    RETURN """ + _out(outcome="'already_current'",
                                      revision="v_c.assessment_revision",
                                      generation="v_c.generation", requeue_instant="NULL",
                                      opened="v_proj OPERATOR(pg_catalog.->) 'opened'",
                                      occurred_at="{schema}.av_iso(v_now)", test_fault="v_fault") \
    + r""";
                END IF;
            END IF;
        END IF;
    END IF;
    v_ctx_rev := (v_in OPERATOR(pg_catalog.->>) 'context_revision')::integer;
    SELECT COALESCE(max(a.revision), 0) OPERATOR(pg_catalog.+) 1 INTO v_rev
      FROM {schema}.m05_av_assessments AS a WHERE a.appointment_ref = v_ref;
    INSERT INTO {schema}.m05_av_assessments (appointment_ref, revision, context_revision,
        coverage_versions, input_fingerprint, evaluation_instant, generation, result,
        result_digest, created_at)
    VALUES (v_ref, v_rev, v_ctx_rev,
        COALESCE((SELECT pg_catalog.jsonb_agg(c.value OPERATOR(pg_catalog.->) 'version'
                                              ORDER BY c.o)
                    FROM pg_catalog.jsonb_array_elements(COALESCE(
                         {schema}.av_current_context(v_ref) OPERATOR(pg_catalog.->) 'coverages',
                         '[]'::jsonb)) WITH ORDINALITY AS c(value, o)), '[]'::jsonb),
        v_fp, v_instant, v_c.generation OPERATOR(pg_catalog.+) 1, v_assessment, v_digest, v_now);
    UPDATE {schema}.m05_av_current
       SET assessment_revision = v_rev, input_fingerprint = v_fp, evaluation_instant = v_instant,
           generation = v_c.generation OPERATOR(pg_catalog.+) 1, stale = false
     WHERE appointment_ref = v_ref;
    FOR v_ob IN SELECT o.value FROM pg_catalog.jsonb_array_elements(COALESCE(
                    v_assessment OPERATOR(pg_catalog.->) 'obligations', '[]'::jsonb)) AS o(value)
    LOOP
        INSERT INTO {schema}.m05_av_obligations (appointment_ref, obligation_key, body,
            version, open, updated_at)
        VALUES (v_ref, v_ob OPERATOR(pg_catalog.->>) 'key', v_ob, 1,
            v_ob OPERATOR(pg_catalog.->>) 'state' <> 'closed', v_now)
        ON CONFLICT (appointment_ref, obligation_key) DO UPDATE
           SET body = EXCLUDED.body, open = EXCLUDED.open, updated_at = EXCLUDED.updated_at,
               version = {schema}.m05_av_obligations.version OPERATOR(pg_catalog.+) 1
         WHERE {schema}.m05_av_obligations.body IS DISTINCT FROM EXCLUDED.body;
    END LOOP;
    UPDATE {schema}.m05_av_attempts
       SET state = 'cancelled', reason = 'superseded_context', lease_until = NULL,
           terminal_owner = owner, terminal_epoch = lease_epoch, updated_at = v_now
     WHERE appointment_ref = v_ref AND state = 'claimed' AND context_revision < v_ctx_rev;
    FOR v_t IN SELECT t.trigger FROM {schema}.m05_el_triggers AS t
                WHERE t.appointment_ref = v_ref AND t.status = 'skipped_assessed' LOOP
        IF EXISTS (SELECT 1 FROM pg_catalog.jsonb_array_elements(
                       {schema}.av_current_questions(v_ref)) AS q(value)
                    WHERE q.value OPERATOR(pg_catalog.->>) 'type' = 'M'
                      AND {schema}.av_advice(v_ref, q.value OPERATOR(pg_catalog.->>) 'key',
                          v_now) OPERATOR(pg_catalog.->>) 'reason'
                          IS DISTINCT FROM 'adequate_evidence') THEN
            UPDATE {schema}.m05_el_triggers
               SET status = 'pending', skip_assessment_revision = NULL, skip_until = NULL,
                   updated_at = v_now
             WHERE appointment_ref = v_ref AND trigger = v_t.trigger;
        END IF;
    END LOOP;
    -- D3c-1: the work projection of the NEW revision (R4), under this key lock
    v_proj := {schema}.av_project_work(v_ref, v_now);
    PERFORM {schema}.av_audit('published', v_actor, v_ref, NULL, v_ctx_rev,
        v_c.generation OPERATOR(pg_catalog.+) 1, pg_catalog.jsonb_build_object(
            'assessment_revision', v_rev, 'input_fingerprint', v_fp, 'result_digest', v_digest,
            'evaluation_instant', v_instant_text,
            'opened', pg_catalog.jsonb_array_length(v_proj OPERATOR(pg_catalog.->) 'opened')));
    RETURN """ + _out(outcome="'published'", revision="v_rev",
                      generation="v_c.generation OPERATOR(pg_catalog.+) 1",
                      requeue_instant="NULL", opened="v_proj OPERATOR(pg_catalog.->) 'opened'",
                      occurred_at="{schema}.av_iso(v_now)", test_fault="v_fault") + ";")

# --- t194 create v4 ---------------------------------------------------------------------------

_CREATE_CREATED_RETURN_V4: Final = (
    "    RETURN pg_catalog.jsonb_build_object('schema_version', 1,\n"
    "        'item_id', v_item::text, 'created_or_existing', 'created');")
_V4_LINK: Final = (
    "    -- D3c-1: an AV item is recorded on its work occurrence (same transaction); a source\n"
    "    -- without an unlinked occurrence of this kind is not eligible\n"
    "    IF v_kind IN (" + _AV_KINDS_SQL + ") THEN\n"
    "        UPDATE {schema}.m05_av_work_state AS w SET item_id = v_item, updated_at = v_now4\n"
    "         WHERE w.source_event_id = v_source AND w.item_id IS NULL\n"
    "           AND w.obligation_type = pg_catalog.substr(v_kind, 4);\n"
    "        IF NOT FOUND THEN\n"
    "            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'SOURCE_NOT_ELIGIBLE';\n"
    "        END IF;\n"
    "        PERFORM {schema}.av_item_transition(v_item, w.appointment_ref,\n"
    "            (w.obligation_key)::text, w.occurrence, NULL, NULL, 'created',\n"
    "            'system:publisher', v_now4)\n"
    "           FROM {schema}.m05_av_work_state AS w WHERE w.item_id = v_item;\n"
    "    END IF;\n"
    "    PERFORM {schema}.av_count('created');\n" + _CREATE_CREATED_RETURN_V4)


def _derive_create_v4(source: str) -> str:
    """t119's body with the AV kinds admitted at step 1 (never DOC_KIND, G05g), the create
    counted (any outcome), the owner-path flag set, the AV occurrence link before the
    created-return, and the created count (sequence; G05c-i)."""
    from haloflow.m05.eligibility_case_units import _ALL_KINDS_SQL as _V3_KINDS

    out = source
    out = _replace_once(out, f"({_V3_KINDS})", f"({_V3_KINDS}, {_AV_KINDS_SQL})")
    out = _replace_once(out, "    v_existing record;\nBEGIN\n",
                        "    v_existing record;\n"
                        "    v_now4 timestamptz := pg_catalog.clock_timestamp();\n"
                        "BEGIN\n    PERFORM {schema}.av_count('create_item_calls');\n"
                        "    PERFORM {schema}.av_count('statements');\n")
    assert out.count(_CREATE_CREATED_RETURN_V4) == 1, "created return"
    return out.replace(_CREATE_CREATED_RETURN_V4, _V4_LINK)


_CREATE_V4_BODY: Final = _derive_create_v4(_CREATE_V3_BODY)
assert "av_verification" in _CREATE_V4_BODY and "eligibility_doc_check" not in _CREATE_V4_BODY

# --- t205 review tick (timer workload) --------------------------------------------------------

_REVIEW_TICK: Final = _gateway(("limit",), """
    v_limit integer;
    v_r record;
    v_n integer := 0;
""", _int_field("limit", "v_limit", 1, 1000), r"""
    PERFORM {schema}.av_count('statements');
    FOR v_r IN SELECT w.appointment_ref, w.obligation_key, w.occurrence, w.review_at
                 FROM {schema}.m05_av_work_state AS w
                WHERE w.state = 'waiting' AND w.review_at IS NOT NULL
                  AND w.review_at <= {schema}.av_now()
                  AND w.review_woken_at IS NULL     -- cleared whenever review_at changes
                ORDER BY w.review_at, w.appointment_ref, w.obligation_key
                LIMIT v_limit
                  FOR UPDATE SKIP LOCKED LOOP
        UPDATE {schema}.m05_av_work_state
           SET review_woken_at = {schema}.av_now(), updated_at = v_now
         WHERE appointment_ref = v_r.appointment_ref AND obligation_key = v_r.obligation_key
           AND occurrence = v_r.occurrence;
        PERFORM {schema}.av_mark_stale(v_r.appointment_ref);
        PERFORM {schema}.av_audit('review_woken', v_actor, v_r.appointment_ref, NULL, NULL, NULL,
            pg_catalog.jsonb_build_object('obligation_key', (v_r.obligation_key)::text,
                'occurrence', v_r.occurrence, 'review_at', {schema}.av_iso(v_r.review_at)));
        v_n := v_n OPERATOR(pg_catalog.+) 1;
    END LOOP;
    RETURN """ + _out(outcome="'ok'", woken="v_n") + ";")

# --- t199 the C1 count at settle (AFTER UPDATE trigger on m05_av_attempts) --------------------

T199_SQL: Final = r"""
-- t199:step:settle_count
-- Every settle path (receive_v2, reconciled_v2, their replays, the v1 paths) ends in the
-- one state transition to `settled` with the validated result on the row; the count sees
-- exactly that transition, once per distinct attempt, for the attempt's OWN question
-- answered `inconclusive` (the ordinary payer answer; the negative-N escalation of slice 3
-- is untouched). The cap closes the scope: exhausted 'cap' + staff work 'inconclusive'.
CREATE FUNCTION {schema}.av_settle_count() RETURNS trigger
    LANGUAGE plpgsql SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_cap integer;
    v_row record;
    v_now timestamptz := pg_catalog.clock_timestamp();
BEGIN
    IF NEW.state <> 'settled' OR OLD.state = 'settled' OR NEW.result IS NULL THEN
        RETURN NULL;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.jsonb_array_elements(
                       COALESCE(NEW.result -> 'answers', '[]'::jsonb)) AS a(value)
                    WHERE a.value ->> 'question_key' = (NEW.question_key)::text
                      AND a.value ->> 'finding' = 'inconclusive') THEN
        RETURN NULL;
    END IF;
    SELECT s.inconclusive_cap INTO v_cap FROM {schema}.m05_av_settings AS s;
    INSERT INTO {schema}.m05_av_inconclusive (appointment_ref, question_key, context_revision,
        operation_ref, attempt_ids, count)
    VALUES (NEW.appointment_ref, NEW.question_key, NEW.context_revision, NEW.operation_ref,
            '[]'::jsonb, 0)
    ON CONFLICT (appointment_ref, question_key, context_revision, operation_ref) DO NOTHING;
    SELECT * INTO v_row FROM {schema}.m05_av_inconclusive AS i
     WHERE i.appointment_ref = NEW.appointment_ref AND i.question_key = NEW.question_key
       AND i.context_revision = NEW.context_revision AND i.operation_ref = NEW.operation_ref
       FOR UPDATE;
    IF v_row.attempt_ids @> pg_catalog.to_jsonb((NEW.attempt_id)::text) THEN
        RETURN NULL;                                   -- counted once per distinct attempt
    END IF;
    UPDATE {schema}.m05_av_inconclusive
       SET attempt_ids = attempt_ids || pg_catalog.to_jsonb((NEW.attempt_id)::text),
           count = count + 1,
           exhausted_at = CASE WHEN exhausted_at IS NULL AND count + 1 >= v_cap THEN v_now
                               ELSE exhausted_at END,
           exhausted_reason = CASE WHEN exhausted_at IS NULL AND count + 1 >= v_cap THEN 'cap'
                                   ELSE exhausted_reason END
     WHERE appointment_ref = NEW.appointment_ref AND question_key = NEW.question_key
       AND context_revision = NEW.context_revision AND operation_ref = NEW.operation_ref;
    IF v_row.count + 1 >= v_cap AND v_row.exhausted_at IS NULL THEN
        PERFORM {schema}.av_staff_work_scope(NEW.appointment_ref, (NEW.question_key)::text,
                                             NEW.context_revision, 'inconclusive', v_now);
        PERFORM {schema}.av_audit('inconclusive_cap', NEW.owner, NEW.appointment_ref,
            NEW.attempt_id, NEW.context_revision, NULL, pg_catalog.jsonb_build_object(
                'operation_ref', NEW.operation_ref, 'count', v_row.count + 1, 'cap', v_cap));
    END IF;
    RETURN NULL;
END;
$body$;
REVOKE ALL ON FUNCTION {schema}.av_settle_count() FROM PUBLIC;
CREATE TRIGGER m05_av_attempts_settle_count
    AFTER UPDATE OF state ON {schema}.m05_av_attempts
    FOR EACH ROW EXECUTE FUNCTION {schema}.av_settle_count();
"""

# --- t200 the scope verdict -------------------------------------------------------------------

T200_SQL: Final = r"""
-- t200:step:verdict
-- Why a NEW attempt of this scope may not be created now (NULL when it may), in the frozen
-- order: route block, connection issue, the appointment deadline (R3: `av_now() >=
-- av_deadline`), the inconclusive cap (C1), then the slice-3 retry budget. STABLE: it
-- decides and writes nothing; `av_scope_on_refusal` records a refusal durably.
CREATE FUNCTION {schema}.av_scope_verdict(p_ref uuid, p_rev integer, p_op text, p_key text)
    RETURNS text
    LANGUAGE plpgsql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_b record;
BEGIN
    IF EXISTS (SELECT 1 FROM {schema}.m05_av_route_blocks AS r
                WHERE r.appointment_ref = p_ref AND r.context_revision = p_rev
                  AND r.operation_ref = p_op) THEN
        RETURN 'route_blocked';
    END IF;
    IF {schema}.av_connection_open(p_ref, p_rev, p_op) THEN
        RETURN 'connection_issue';
    END IF;
    IF {schema}.av_now() >= {schema}.av_deadline(p_ref) THEN
        RETURN 'deadline_passed';
    END IF;
    IF EXISTS (SELECT 1 FROM {schema}.m05_av_inconclusive AS i
                WHERE i.appointment_ref = p_ref AND i.question_key = p_key
                  AND i.context_revision = p_rev AND i.operation_ref = p_op
                  AND i.exhausted_at IS NOT NULL) THEN
        RETURN 'inconclusive_exhausted';
    END IF;
    SELECT * INTO v_b FROM {schema}.av_scope_budget(p_ref, p_key, p_rev, p_op);
    IF v_b.used IS NULL THEN
        RETURN NULL;
    END IF;
    IF v_b.exhausted THEN
        RETURN 'retry_exhausted';
    END IF;
    IF v_b.used > 0 AND {schema}.av_now() > {schema}.av_deadline(p_ref) THEN
        RETURN 'retry_deadline_passed';
    END IF;
    IF v_b.next_due_at IS NOT NULL AND v_b.next_due_at > {schema}.av_now() THEN
        RETURN 'retry_not_due';
    END IF;
    RETURN NULL;
END;
$body$;
-- The durable record of a deadline or cap refusal: a count-0 'deadline' row and the staff
-- work of the scope, each at most once (C03b-e).
CREATE FUNCTION {schema}.av_scope_on_refusal(p_ref uuid, p_rev integer, p_op text, p_key text,
                                             p_verdict text) RETURNS void
    LANGUAGE plpgsql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_now timestamptz := pg_catalog.clock_timestamp();
BEGIN
    IF p_verdict = 'deadline_passed' THEN
        INSERT INTO {schema}.m05_av_inconclusive (appointment_ref, question_key, context_revision,
            operation_ref, attempt_ids, count, exhausted_at, exhausted_reason)
        VALUES (p_ref, p_key, p_rev, p_op, '[]'::jsonb, 0, v_now, 'deadline')
        ON CONFLICT (appointment_ref, question_key, context_revision, operation_ref) DO UPDATE
           SET exhausted_at = COALESCE({schema}.m05_av_inconclusive.exhausted_at,
                                       EXCLUDED.exhausted_at),
               exhausted_reason = COALESCE({schema}.m05_av_inconclusive.exhausted_reason,
                                           EXCLUDED.exhausted_reason);
        PERFORM {schema}.av_staff_work_scope(p_ref, p_key, p_rev, 'deadline', v_now);
    ELSIF p_verdict = 'inconclusive_exhausted' THEN
        PERFORM {schema}.av_staff_work_scope(p_ref, p_key, p_rev, 'inconclusive', v_now);
    END IF;
END;
$body$;
REVOKE ALL ON FUNCTION {schema}.av_scope_verdict(uuid, integer, text, text),
    {schema}.av_scope_on_refusal(uuid, integer, text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION {schema}.av_scope_verdict(uuid, integer, text, text),
    {schema}.av_scope_on_refusal(uuid, integer, text, text, text) TO haloflow_m05_owner;
"""

# --- t201 the claim verdict: av_eligibility_scope becomes the recording wrapper --------------

T201_SQL: Final = r"""
-- t201:step:claim_verdict
-- `m05_av_claim_v3` (frozen) calls this helper once and returns its verdict as the claim
-- outcome; the replacement decides through `av_scope_verdict` and records a deadline or cap
-- refusal (the t186 helper-replacement precedent; VOLATILE now, by design).
CREATE OR REPLACE FUNCTION {schema}.av_eligibility_scope(p_ref uuid, p_rev integer, p_op text,
                                                         p_key text) RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_verdict text := {schema}.av_scope_verdict(p_ref, p_rev, p_op, p_key);
BEGIN
    IF v_verdict IN ('deadline_passed', 'inconclusive_exhausted') THEN
        PERFORM {schema}.av_scope_on_refusal(p_ref, p_rev, p_op, p_key, v_verdict);
    END IF;
    RETURN v_verdict;
END;
$body$;
"""

# --- t202 the v4 guard ------------------------------------------------------------------------

T202_SQL: Final = r"""
-- t202:step:v4_guard
-- Every item, history and contact-entry write of an `av_*` item outside the D3c owner path
-- (the publisher's create, the projection, the staff apply - identified by the call stack of
-- the write itself) is refused V5_REQUIRED before it lands: the frozen v4 gateways need no
-- body change. A legacy write in a transaction that also ran an owner-path operation is
-- still refused (the stack is per write).
CREATE FUNCTION {schema}.av_v4_guard() RETURNS trigger
    LANGUAGE plpgsql SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_kind text;
    v_item uuid;
    v_stack text;
BEGIN
    -- the owner path is established by the PL/pgSQL call stack of THIS write (a trusted,
    -- operation-scoped fact: callers cannot set it, and it ends with the operation), never
    -- by a session or transaction setting
    GET DIAGNOSTICS v_stack = PG_CONTEXT;
    -- the tenant schema's own functions only (a visible function prints unqualified; one
    -- in another schema, pg_temp included, prints qualified and does not match)
    IF v_stack ~ ('(^|\n)PL/pgSQL function ({schema}[.])?(m05_av_publish_v2[(]jsonb[)]'
                  '|m05_create_item_v4[(]jsonb[)]|m05_av_staff_apply[(]jsonb[)]'
                  '|av_project_work[(]uuid,timestamptz[)]'
                  '|av_item_assign[(]uuid,uuid,text,integer,uuid,text,text,timestamptz[)])'
                  ' line ') THEN
        RETURN NEW;
    END IF;
    IF TG_TABLE_NAME = 'm05_followup_items' THEN
        v_kind := NEW.item_kind;
    ELSIF TG_TABLE_NAME = 'm05_followup_history' THEN
        v_item := NEW.item_id;
    ELSE
        SELECT h.item_id INTO v_item FROM {schema}.m05_followup_history AS h
         WHERE h.history_id = NEW.history_id;
    END IF;
    IF v_kind IS NULL AND v_item IS NOT NULL THEN
        SELECT i.item_kind INTO v_kind FROM {schema}.m05_followup_items AS i
         WHERE i.item_id = v_item;
    END IF;
    IF v_kind IN (__AV_KINDS__) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'V5_REQUIRED';
    END IF;
    RETURN NEW;
END;
$body$;
REVOKE ALL ON FUNCTION {schema}.av_v4_guard() FROM PUBLIC;
CREATE TRIGGER m05_av_v4_guard_items
    BEFORE INSERT OR UPDATE ON {schema}.m05_followup_items
    FOR EACH ROW EXECUTE FUNCTION {schema}.av_v4_guard();
CREATE TRIGGER m05_av_v4_guard_history
    BEFORE INSERT ON {schema}.m05_followup_history
    FOR EACH ROW EXECUTE FUNCTION {schema}.av_v4_guard();
CREATE TRIGGER m05_av_v4_guard_contacts
    BEFORE INSERT ON {schema}.m05_contact_entries
    FOR EACH ROW EXECUTE FUNCTION {schema}.av_v4_guard();
""".replace("__AV_KINDS__", _AV_KINDS_SQL)

# --- t203 the request: work from the occurrences, the clarified context --------------------

T203_SQL: Final = r"""
-- t203:step:context
-- The current context with the staff clarifications of THIS revision applied to the intake
-- services (a confirmed category from the EMR record or a supervisor's clinic confirmation;
-- OD-D3C2): no context row is written - the overlay is read-time and revision-bound.
CREATE OR REPLACE FUNCTION {schema}.av_current_context(p_ref uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_ctx jsonb;
    v_rev integer;
    v_c record;
    v_services jsonb;
BEGIN
    SELECT x.material || pg_catalog.jsonb_build_object('appointment_version', x.revision),
           x.revision
      INTO v_ctx, v_rev
      FROM {schema}.m05_av_contexts AS x
     WHERE x.appointment_ref = p_ref ORDER BY x.revision DESC LIMIT 1;
    IF v_ctx IS NULL THEN
        RETURN NULL;
    END IF;
    FOR v_c IN SELECT e.content ->> 'clarification' AS category,
                      e.content ->> 'service_id' AS service_id
                 FROM {schema}.m05_av_evidence AS e
                WHERE e.appointment_ref = p_ref AND e.context_revision = v_rev
                  AND e.lineage_key LIKE 'staff:%' AND e.content ->> 'dim' = 'category'
                  AND NOT EXISTS (SELECT 1 FROM {schema}.m05_av_evidence AS n
                                   WHERE n.lineage_key = e.lineage_key
                                     AND n.source_version > e.source_version)
                ORDER BY e.seq LOOP
        SELECT COALESCE(pg_catalog.jsonb_agg(
                   CASE WHEN COALESCE((s.value ->> 'confirmed')::boolean, false) = false
                             AND (v_c.service_id IS NULL
                                  OR s.value ->> 'service_id' = v_c.service_id)
                        THEN s.value || pg_catalog.jsonb_build_object('category', v_c.category,
                                 'confirmed', true, 'confirmed_by', 'staff_clarification')
                        ELSE s.value END ORDER BY s.o), '[]'::jsonb)
          INTO v_services
          FROM pg_catalog.jsonb_array_elements(COALESCE(v_ctx -> 'services', '[]'::jsonb))
               WITH ORDINALITY AS s(value, o);
        v_ctx := v_ctx || pg_catalog.jsonb_build_object('services', v_services);
    END LOOP;
    RETURN v_ctx;
END;
$body$;

-- t203:step:request
-- `work.obligations`: the OPEN occurrences (state, contact, due, review) merged with the
-- slice-3 recovery entries, the closed disposition occurrences of THIS context revision
-- (so D1 keeps the historical closure, W11), and injected TEST entries; `work.dispositions`:
-- this revision's clinic decisions; `trigger.at`: the publisher's clock (the owner-only
-- `av_now` seam, so time-based rules see the fixture clock).
CREATE OR REPLACE FUNCTION {schema}.av_request(p_ref uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_ctx jsonb := {schema}.av_current_context(p_ref);
    v_rev integer := (v_ctx ->> 'appointment_version')::integer;
    v_s record;
    v_ev jsonb;
    v_work jsonb := '[]'::jsonb;
    v_recovery jsonb;
    v_w record;
    v_q jsonb;
    v_disp jsonb;
    v_entry jsonb;
BEGIN
    SELECT s.policy INTO v_s FROM {schema}.m05_av_settings AS s;
    SELECT COALESCE(pg_catalog.jsonb_agg(pg_catalog.jsonb_strip_nulls(
               pg_catalog.jsonb_build_object(
                   'evidence_id', e.lineage_key, 'version', e.source_version,
                   'question_type', e.question_type,
                   'subject', pg_catalog.jsonb_build_object('patient', e.subject,
                       'coverage_id', e.coverage_id, 'coverage_version', e.coverage_version),
                   'scope', COALESCE(e.content -> 'scope', '{}'::jsonb),
                   'environment', e.content -> 'environment',
                   'source_class', e.content -> 'source_class',
                   'origin', e.content -> 'origin', 'upstream_txn', e.content -> 'upstream_txn',
                   'observed_at', e.content -> 'observed_at',
                   'retrieved_at', e.content -> 'retrieved_at',
                   'valid_from', e.content -> 'valid_from', 'valid_to', e.content -> 'valid_to',
                   'value', e.content -> 'value'))
               ORDER BY e.lineage_key COLLATE "C"), '[]'::jsonb)
      INTO v_ev
      FROM {schema}.m05_av_evidence AS e
     WHERE e.appointment_ref = p_ref
       AND NOT EXISTS (SELECT 1 FROM {schema}.m05_av_evidence AS n
                        WHERE n.lineage_key = e.lineage_key
                          AND n.source_version > e.source_version);
    -- the open occurrences, each carrying its question's recovery state when it has one
    FOR v_w IN SELECT w.* FROM {schema}.m05_av_work_state AS w
                WHERE w.appointment_ref = p_ref AND w.state <> 'closed'
                ORDER BY w.obligation_key COLLATE "C", w.occurrence LOOP
        SELECT q.value INTO v_q FROM pg_catalog.jsonb_array_elements(
                   {schema}.av_current_questions(p_ref)) AS q(value)
         WHERE q.value ->> 'type' = v_w.question_type
           AND COALESCE(q.value -> 'scope', '{}'::jsonb) = v_w.scope LIMIT 1;
        -- an occurrence whose question the current context no longer poses (or never did:
        -- the policy question) gets no entry - D1's carry rules would otherwise keep it open
        -- forever; without an entry the obligation lapses and the projection closes the
        -- occurrence (completed when staff answered it, ceased otherwise)
        CONTINUE WHEN v_q IS NULL;
        v_entry := pg_catalog.jsonb_strip_nulls(pg_catalog.jsonb_build_object(
            'type', v_w.obligation_type, 'question_type', v_w.question_type,
            'scope', v_w.scope, 'state', v_w.state,
            'contact', CASE WHEN v_w.state = 'waiting' THEN 'awaiting_reply' END,
            -- `review` drives OBL-REVIEW; `due` stays on the occurrence (the packet carries
            -- it) so an opened occurrence does not re-publish an otherwise equal assessment
            'review', {schema}.av_iso(v_w.review_at),
            'occurrence', v_w.occurrence,
            'recovery', CASE WHEN v_w.obligation_type = 'verification' AND v_q IS NOT NULL
                             THEN {schema}.av_recovery_state(p_ref, v_rev, v_q ->> 'key') END));
        v_work := v_work || pg_catalog.jsonb_build_array(v_entry);
    END LOOP;
    -- the slice-3 recovery entries of questions no open occurrence represents
    SELECT COALESCE(pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object(
               'type', 'verification', 'question_type', q.value -> 'type',
               'scope', q.value -> 'scope', 'state', 'open', 'recovery', r.state)
               ORDER BY q.value ->> 'key' COLLATE "C"), '[]'::jsonb)
      INTO v_recovery
      FROM pg_catalog.jsonb_array_elements({schema}.av_current_questions(p_ref)) AS q(value)
     CROSS JOIN LATERAL (SELECT {schema}.av_recovery_state(p_ref, v_rev, q.value ->> 'key')
                             AS state) AS r
     WHERE r.state IS NOT NULL
       AND NOT EXISTS (SELECT 1 FROM {schema}.m05_av_work_state AS w
                        WHERE w.appointment_ref = p_ref AND w.state <> 'closed'
                          AND w.obligation_type = 'verification'
                          AND w.question_type = q.value ->> 'type'
                          AND w.scope = COALESCE(q.value -> 'scope', '{}'::jsonb));
    v_work := v_work || v_recovery;
    -- the closed disposition occurrences of this revision (the historical closure)
    SELECT COALESCE(pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object(
               'type', w.obligation_type, 'question_type', w.question_type, 'scope', w.scope,
               'state', 'closed', 'occurrence', w.occurrence)
               ORDER BY w.obligation_key COLLATE "C", w.occurrence), '[]'::jsonb)
      INTO v_disp
      FROM {schema}.m05_av_work_state AS w
     WHERE w.appointment_ref = p_ref AND w.state = 'closed' AND w.closed_basis = 'disposition'
       AND EXISTS (SELECT 1 FROM {schema}.m05_av_dispositions AS d
                    WHERE d.appointment_ref = p_ref AND d.context_revision = v_rev
                      AND d.obligation_key = w.obligation_key AND d.occurrence = w.occurrence);
    v_work := v_work || v_disp;
    -- injected TEST work (D3c-3 seam; e.g. documentation)
    SELECT v_work || COALESCE(pg_catalog.jsonb_agg(t.entry ORDER BY t.created_at), '[]'::jsonb)
      INTO v_work
      FROM {schema}.m05_av_test_injected_work AS t WHERE t.appointment_ref = p_ref;
    RETURN pg_catalog.jsonb_build_object(
        'schema', 'd1.request.v2', 'evaluation_instant', NULL,
        'trigger', pg_catalog.jsonb_build_object('kind', 'timer', 'reason', 'd3a reassessment',
                                                 'at', {schema}.av_iso({schema}.av_now())),
        'context', v_ctx, 'evidence', v_ev,
        'work', pg_catalog.jsonb_build_object('obligations', v_work,
            'dispositions', (SELECT COALESCE(pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object(
                                 'type', d.type, 'closes', d.closes, 'obligation_key',
                                 (d.obligation_key)::text, 'occurrence', d.occurrence)
                                 ORDER BY d.disposition_id), '[]'::jsonb)
                               FROM {schema}.m05_av_dispositions AS d
                              WHERE d.appointment_ref = p_ref AND d.context_revision = v_rev)),
        'snapshots', pg_catalog.jsonb_build_object(
            'policy', v_s.policy,
            'permissions', {schema}.av_permissions(),
            'reference', pg_catalog.jsonb_build_object('currency_scale',
                pg_catalog.jsonb_build_object('USD', 2))));
END;
$body$;
"""

# --- t204 the TEST seams (owner-only) ---------------------------------------------------------

T204_SQL: Final = r"""
-- t204:step:seams
-- `m05_av_test_counter(name)`: the counted seams. Counts live on sequences (non-transactional,
-- so a rolled-back transaction's calls stay visible) beside the committed table count:
--   create_item_calls        every `m05_create_item_v4` invocation, any outcome
--   idempotency_lookup       every staff-apply idempotency lookup (never before FORBIDDEN)
--   creates_before_refusal   item creates that did not survive their transaction =
--                            every `created` return minus the av items durably present
--   statements_after_refusal D3c gateway invocations that did not commit
CREATE FUNCTION {schema}.m05_av_test_counter(p_name text) RETURNS bigint
    LANGUAGE plpgsql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_seq bigint;
    v_committed bigint;
BEGIN
    IF p_name = 'creates_before_refusal' THEN
        RETURN {schema}.av_seq_value('created')
               - (SELECT count(*) FROM {schema}.m05_followup_items AS i
                   WHERE i.item_kind IN (__AV_KINDS__));
    END IF;
    IF p_name = 'statements_after_refusal' THEN
        SELECT COALESCE(c.value, 0) INTO v_committed FROM {schema}.m05_av_test_counters AS c
         WHERE c.name = 'statements';
        RETURN {schema}.av_seq_value('statements') - COALESCE(v_committed, 0);
    END IF;
    RETURN {schema}.av_seq_value(p_name);
END;
$body$;
-- `m05_av_test_fault(text)`: arms a publisher fault ('after_append_before_create',
-- 'lose_commit_ack'); NULL clears.
CREATE FUNCTION {schema}.m05_av_test_fault(p_fault text) RETURNS void
    LANGUAGE sql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
UPDATE {schema}.m05_av_test_hooks SET publisher_fault = p_fault
$body$;
-- `m05_av_test_inject_work(ref, entry)`: an extra `work.obligations[]` entry (D3c-3 seam).
CREATE FUNCTION {schema}.m05_av_test_inject_work(p_ref uuid, p_entry text) RETURNS void
    LANGUAGE sql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
INSERT INTO {schema}.m05_av_test_injected_work (appointment_ref, entry)
VALUES (p_ref, (p_entry)::jsonb)
$body$;
-- `m05_av_test_bump_case(ref)`: an E3a case action (the open case's version, or a synthetic
-- open case) - the token's `case_version` moves and nothing else (K03).
CREATE FUNCTION {schema}.m05_av_test_bump_case(p_ref uuid) RETURNS integer
    LANGUAGE plpgsql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_version integer;
BEGIN
    UPDATE {schema}.m05_el_cases SET case_version = case_version + 1
     WHERE appointment_ref = p_ref AND state = 'open'
    RETURNING case_version INTO v_version;
    IF NOT FOUND THEN
        INSERT INTO {schema}.m05_el_cases (case_id, appointment_ref, state, item_kind,
            source_event_id, item_id, current_class, current_reason, case_version, opened_at,
            closed_at)
        VALUES (pg_catalog.gen_random_uuid(), p_ref, 'open', 'eligibility_manual',
                pg_catalog.gen_random_uuid(), NULL, 'manual_required', 'synthetic_test', 1,
                pg_catalog.clock_timestamp(), NULL)
        RETURNING case_version INTO v_version;
    END IF;
    RETURN v_version;
END;
$body$;
-- `m05_av_test_hold_publication(jsonb)`: a publication in flight - under the appointment key
-- lock, the current assessment re-published as the next revision, uncommitted until the
-- holder commits (P01 reads one revision throughout).
CREATE FUNCTION {schema}.m05_av_test_hold_publication(p_command jsonb) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_ref uuid := (p_command ->> 'appointment_ref')::uuid;
    v_c record;
    v_a record;
    v_rev integer;
    v_now timestamptz := pg_catalog.clock_timestamp();
BEGIN
    PERFORM 1 FROM {schema}.m05_el_appointments AS a WHERE a.appointment_ref = v_ref FOR UPDATE;
    SELECT c.* INTO v_c FROM {schema}.m05_av_current AS c WHERE c.appointment_ref = v_ref
       FOR UPDATE;
    SELECT a.* INTO v_a FROM {schema}.m05_av_assessments AS a
     WHERE a.appointment_ref = v_ref AND a.revision = v_c.assessment_revision;
    v_rev := v_c.assessment_revision + 1;
    INSERT INTO {schema}.m05_av_assessments (appointment_ref, revision, context_revision,
        coverage_versions, input_fingerprint, evaluation_instant, generation, result,
        result_digest, created_at)
    VALUES (v_ref, v_rev, v_a.context_revision, v_a.coverage_versions, v_a.input_fingerprint,
            GREATEST(v_now, v_c.evaluation_instant + make_interval(secs => 1)), v_c.generation + 1,
            v_a.result, v_a.result_digest, v_now);
    UPDATE {schema}.m05_av_current
       SET assessment_revision = v_rev, generation = v_c.generation + 1,
           evaluation_instant = GREATEST(v_now, v_c.evaluation_instant + make_interval(secs => 1))
     WHERE appointment_ref = v_ref;
    RETURN pg_catalog.jsonb_build_object('schema_version', 1, 'outcome', 'held',
                                         'revision', v_rev);
END;
$body$;
REVOKE ALL ON FUNCTION {schema}.m05_av_test_counter(text), {schema}.m05_av_test_fault(text),
    {schema}.m05_av_test_inject_work(uuid, text), {schema}.m05_av_test_bump_case(uuid),
    {schema}.m05_av_test_hold_publication(jsonb) FROM PUBLIC;
""".replace("__AV_KINDS__", _AV_KINDS_SQL)

# --- t206 / t207 the D3c-aware staff-action gateways; t208 the closure (OD-D3C1-4) ------------
# The frozen t203 forbids advertising or applying v4 actions on a staff-verification item.
# The v4 bodies are installed-state verified and stay; the staff action keys re-bind to v5:
# the actor is authenticated first (an unauthenticated or malformed command learns nothing
# and is handed to v4 for its own refusal), then the item's kind is read without a lock - an
# `av_*` item is refused V5_REQUIRED before any item-specific result - and every other item
# is delegated to the unchanged v4 body. t208 removes the runtime role's EXECUTE from t123 /
# t124 (the L-1W W3b closure mechanism, precedent t125 / t153), so the direct call path ends.


def _v5_body(delegate: str, refusal: str) -> str:
    return (r"""
DECLARE
    c_uuid constant text := '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$';
    v_setting text;
    v_attr jsonb;
    v_kind text;
BEGIN
    v_setting := pg_catalog.current_setting('app.tenant_id', true);
    IF v_setting IS NULL OR v_setting = ''
       OR v_setting OPERATOR(pg_catalog.!~) '^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$' THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'tenant context invalid';
    END IF;
    IF pg_catalog.jsonb_typeof(p_command) = 'object' THEN
        v_attr := p_command OPERATOR(pg_catalog.->) 'attribution';
        -- authenticate the actor BEFORE any item-specific result: an actor principal who is
        -- active with read and act (t022); anything else is v4's own refusal
        IF pg_catalog.jsonb_typeof(v_attr) = 'object'
           AND (v_attr OPERATOR(pg_catalog.->>) 'principal_kind') = 'actor'
           AND (v_attr OPERATOR(pg_catalog.->>) 'principal_id') OPERATOR(pg_catalog.~) c_uuid
           AND pg_catalog.jsonb_typeof(p_command OPERATOR(pg_catalog.->) 'item_id') = 'string'
           AND (p_command OPERATOR(pg_catalog.->>) 'item_id') OPERATOR(pg_catalog.~) c_uuid
           AND {schema}.m01_staff_assignable((v_attr OPERATOR(pg_catalog.->>) 'principal_id')::uuid)
        THEN
            SELECT i.item_kind INTO v_kind FROM {schema}.m05_followup_items AS i
             WHERE i.item_id = (p_command OPERATOR(pg_catalog.->>) 'item_id')::uuid;
            IF v_kind IN (__AV_KINDS__) THEN
                """ + refusal + r"""
            END IF;
        END IF;
    END IF;
    RETURN {schema}.""" + delegate + r"""(p_command);
END;
""").replace("__AV_KINDS__", _AV_KINDS_SQL)


_PREPARE_V5_BODY: Final = _v5_body(
    "m05_prepare_action_v4",
    "RETURN pg_catalog.jsonb_build_object('schema_version', 1, 'decision', 'REFUSED',\n"
    "                                     'code', 'V5_REQUIRED');")
_APPLY_V5_BODY: Final = _v5_body(
    "m05_apply_action_v4",
    "RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'V5_REQUIRED';")
PREPARE_V5_ID: Final = "t206_m05_prepare_action_v5"
APPLY_V5_ID: Final = "t207_m05_apply_action_v5"
CLOSURE_ID: Final = "t208_m05_av_revoke_v4_staff"
D3C_ACL_AMENDMENTS: Final[tuple[AclAmendment, ...]] = tuple(
    AclAmendment(target_unit=unit, activated_by=CLOSURE_ID,
                 removes=((RUNTIME_ROLE, "EXECUTE", M05_OWNER_ROLE, False),))
    for unit in (PREPARE_V4_ID, APPLY_V4_ID))

# --- registration -----------------------------------------------------------------------------

GATEWAYS: Final = (
    ("t193_m05_av_publish_v2", "m05_av_publish_v2", _PUBLISH_V2),
    ("t194_m05_create_item_v4", "m05_create_item_v4", _CREATE_V4_BODY),
    ("t195_m05_av_staff_prepare", "m05_av_staff_prepare", _PREPARE_BODY),
    ("t196_m05_av_staff_apply", "m05_av_staff_apply", _APPLY_BODY),
    ("t197_m05_av_packet", "m05_av_packet", _PACKET_BODY),
    ("t198_m05_av_indicator", "m05_av_indicator", _INDICATOR_BODY),
    ("t205_m05_av_review_tick", "m05_av_review_tick", _REVIEW_TICK),
    (PREPARE_V5_ID, "m05_prepare_action_v5", _PREPARE_V5_BODY),
    (APPLY_V5_ID, "m05_apply_action_v5", _APPLY_V5_BODY),
)
SQL_UNITS: Final = (
    (MIGRATION_ID, T192_SQL),
    ("t199_m05_av_settle_count", T199_SQL),
    ("t200_m05_av_scope_verdict", T200_SQL),
    ("t201_m05_av_claim_verdict", T201_SQL),
    ("t202_m05_av_v4_guard", T202_SQL),
    ("t203_m05_av_inputs_work", T203_SQL),
    ("t204_m05_av_test_seams", T204_SQL),
)
for _mid, _sql in SQL_UNITS:
    assert not re.search(r"__[A-Z_]+__", _sql), _mid

_ALL: Final[dict[str, str | UnitDefinition]] = {
    **dict(SQL_UNITS),
    **{mid: _definition(name, "volatile", body, RUNTIME_ROLE) for mid, name, body in GATEWAYS},
    CLOSURE_ID: UnitDefinition(template="", kind=ACL_CLOSURE_KIND, execution_role=M05_OWNER_ROLE),
}
D3C_TENANT_MIGRATIONS: Final[UnitDefinitions] = MappingProxyType(dict(sorted(_ALL.items())))
D3C_INSTALLED_STATE_PROFILES: Final = MappingProxyType({
    mid: _profile(name, "volatile", RUNTIME_ROLE) for mid, name, _body in GATEWAYS})
assert len(D3C_TENANT_MIGRATIONS) == D3C_TARGET - BASELINE_TARGET

__all__ = ["ACTIONS", "AV_KINDS", "AV_OUTCOMES", "CHANNELS", "D3C_ACL_AMENDMENTS",
           "D3C_INSTALLED_STATE_PROFILES",
           "D3C_REPLACED", "D3C_TARGET", "D3C_TENANT_MIGRATIONS", "D3C_TEST_PROFILE_SQL",
           "DISPOSITION_TYPES", "EVENT_OPENED", "EVENT_STAFF_ACTION", "OPENED_METADATA_KEYS",
           "PUBLISH_CAPABILITIES", "STAFF_ACTION_METADATA_KEYS", "T192_SQL"]
