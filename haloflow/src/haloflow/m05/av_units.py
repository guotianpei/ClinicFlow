"""Appointment verification D3a: per-tenant migration units t154..t173. SYNTHETIC ONLY.

Composed ONLY into the synthetic registry behind `include_d3a` (with `include_el2`); the
production registry {36} and catalogue are unchanged. Governing: D3 architecture v2
(750fcbe9) as amended by v2r1 (97594c3e); D3a test packet v1 (5a93c10a) + v1r1 delta
(c65f2222), Codex red clearance 2026-11-29T13:31Z (9e4244f).

Numbering: t154.. so D3a never collides with, and always orders after, E3a..FX5
(t118..t153). The D3a target on the E2 registry is therefore 173.

- t154 (migrator SQL): the D3a tables, the `av_attempts_open` partial unique index (the
  UNRESOLVED set from `av_states`), the trigger status `skipped_assessed` with
  `skip_assessment_revision` / `skip_until`, the settled-E2 projection row trigger, and the
  invoker helper functions the gateways call (canonical JSON and D1 key derivation, material
  context, question set, inputs fingerprint, snapshot request, advisory decision, evidence
  append). Helpers are owned by the migrator, SECURITY INVOKER, EXECUTE granted to the M05
  owner only (the E2 `el_past_cutoff` precedent).
- t155..t171 runtime gateways (timer workload, jsonb in / jsonb out, closed key sets).
- t172, t173 owner-only typed TEST seams: claim contention and the tenant policy bundle.

Lock order per appointment (every writer): the E1 key row (`m05_el_appointments`) ->
`m05_av_current` -> restrictions (read) -> attempts -> obligations.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

from haloflow.m01.provisioning.roles import RUNTIME_ROLE
from haloflow.m01.provisioning.units import UnitDefinition, UnitDefinitions
from haloflow.m05.av_states import (
    ALL_STATES,
    CLAIM_RETRY_LIMIT,
    EVALUATOR_VERSION,
    LEASE_S,
    MEMBERSHIP_OPERATION,
    TERMINAL,
    UNRESOLVED,
    sql_list,
)
from haloflow.m05.eligibility_units import _MALFORMED, _typed, _typed_profile
from haloflow.m05.eligibility_worker_units import _head, _int_field, _out, _uuid_field
from haloflow.m05.reminder_units import _definition, _profile

MIGRATION_ID: Final = "t154_m05_av_tables"
D3A_TARGET: Final = 173
MAX_AGE_S: Final = 7 * 24 * 3600

_U: Final = sql_list(UNRESOLVED)
_T: Final = sql_list(TERMINAL)
_A: Final = sql_list(ALL_STATES)

# The D3a default tenant policy (OD-AV5: HaloFlow-managed rules): a consult needs membership;
# evidence is fresh for MAX_AGE_S from its observation. The reference obligation table applies.
DEFAULT_POLICY: Final = (
    '{"bundle_id": "d3a-default", "version": 1, "limits_version": "d1.1",'
    ' "templates": [{"template_id": "consult-base", "category": "consult", "payer": null,'
    ' "questions": [{"type": "M", "requiredness": "required", "depends_on": []}]}],'
    ' "rules": ['
    '{"rule_id": "ACC-ENV", "version": 1, "criterion": "acceptance", "question_types": ["*"],'
    ' "priority": 100, "depends_on": [],'
    ' "when": {"op": "eq", "left": {"op": "field", "path": "evidence.environment"},'
    ' "right": {"op": "field", "path": "context.environment"}},'
    ' "then": {"outcome": "accept"},'
    ' "unknown": {"outcome": "reject", "reason": "environment_unknown"}},'
    '{"rule_id": "FRS-AGE", "version": 1, "criterion": "freshness", "question_types": ["*"],'
    ' "priority": 100, "depends_on": [],'
    ' "when": {"op": "and", "args": ['
    '{"op": "ge", "left": {"op": "field", "path": "evidence.age_seconds"},'
    ' "right": {"op": "lit", "value": 0}},'
    '{"op": "le", "left": {"op": "field", "path": "evidence.age_seconds"},'
    f' "right": {{"op": "lit", "value": {MAX_AGE_S}}}}}]}},'
    ' "then": {"outcome": "fresh"},'
    ' "unknown": {"outcome": "insufficient", "reason": "observation_time_unknown"}},'
    '{"rule_id": "OBL-ROUTE", "version": 1, "criterion": "obligation", "question_types": ["*"],'
    ' "priority": 100, "depends_on": [],'
    ' "when": {"op": "eq", "left": {"op": "field", "path": "route"},'
    ' "right": {"op": "lit", "value": "staff_only"}},'
    ' "then": {"outcome": "staff_verification", "queue": "verification"},'
    ' "unknown": {"outcome": "unresolved", "reason": "route_unknown"}},'
    '{"rule_id": "ACT-PRI", "version": 1, "criterion": "action_priority",'
    ' "question_types": ["*"], "priority": 100, "depends_on": [],'
    ' "when": {"op": "present", "path": "obligation.type"},'
    ' "then": {"order": ["CLARIFY_PRIORITY", "CLARIFY_CATEGORY", "RESOLVE_CONFLICT", "VERIFY",'
    ' "CHECK_M", "REVIEW_REPLY", "HANDOFF_AUTH", "DISPOSE", "DOCUMENT", "WAIT_REPLY",'
    ' "WAIT_AUTO"]}, "unknown": {"order": []}}]}'
)
PERMISSIONS: Final = ('["CHECK_M", "CLARIFY_CATEGORY", "CLARIFY_PRIORITY", "DISPOSE", "DOCUMENT",'
                      ' "HANDOFF_AUTH", "RESOLVE_CONFLICT", "REVIEW_REPLY", "VERIFY",'
                      ' "WAIT_AUTO", "WAIT_REPLY"]')

# Simulated readiness of the E2 clearinghouse membership operation (D2 section 4b: every
# dimension explicit and positive; enablement additionally follows the E2 switch).
READINESS: Final = ('{"SIM.membership.v1": {"scope_validated": true,'
                    ' "scope_validation_ref": "SYN-E2-CLEARINGHOUSE-SIMULATED",'
                    ' "clinic_entitlement": true, "clinic_enablement": true,'
                    ' "runtime_health": "healthy"}}')

# --- t154 migrator --------------------------------------------------------------------

T154_SQL: Final = r"""
-- t154:step:tables
CREATE TABLE {schema}.m05_av_settings (
    id boolean PRIMARY KEY DEFAULT true CHECK (id),
    policy jsonb NOT NULL,
    permissions jsonb NOT NULL,
    max_age_s integer NOT NULL CHECK (max_age_s > 0),
    readiness jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(readiness) = 'object'),
    restrictions_version integer NOT NULL DEFAULT 0 CHECK (restrictions_version >= 0)
);
INSERT INTO {schema}.m05_av_settings (id, policy, permissions, max_age_s, readiness)
VALUES (true, '__POLICY__'::jsonb, '__PERMISSIONS__'::jsonb, __MAX_AGE__,
        '__READINESS__'::jsonb);
CREATE TABLE {schema}.m05_av_intake (
    appointment_ref uuid PRIMARY KEY
        REFERENCES {schema}.m05_el_appointments (appointment_ref),
    intake_version integer NOT NULL CHECK (intake_version >= 1),
    services jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(services) = 'array'),
    updated_at timestamptz NOT NULL
);
CREATE TABLE {schema}.m05_av_contexts (
    appointment_ref uuid NOT NULL
        REFERENCES {schema}.m05_el_appointments (appointment_ref),
    revision integer NOT NULL CHECK (revision >= 1),
    material jsonb NOT NULL,
    material_digest char(64) NOT NULL CHECK (material_digest ~ '^[0-9a-f]{64}$'),
    coverage_version integer,
    intake_version integer,
    services jsonb NOT NULL,
    emr_check_deadline timestamptz,
    created_at timestamptz NOT NULL,
    PRIMARY KEY (appointment_ref, revision)
);
CREATE TABLE {schema}.m05_av_evidence (
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    appointment_ref uuid NOT NULL
        REFERENCES {schema}.m05_el_appointments (appointment_ref),
    coverage_version integer NOT NULL CHECK (coverage_version >= 1),
    question_key char(64) NOT NULL CHECK (question_key ~ '^[0-9a-f]{64}$'),
    question_type varchar(16) NOT NULL,
    coverage_id text NOT NULL,
    subject text NOT NULL,
    lineage_key text NOT NULL CHECK (char_length(lineage_key) BETWEEN 1 AND 160),
    source_version integer NOT NULL CHECK (source_version >= 1),
    content jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(content) = 'object'),
    content_digest char(64) NOT NULL CHECK (content_digest ~ '^[0-9a-f]{64}$'),
    context_revision integer,
    supersedes bigint REFERENCES {schema}.m05_av_evidence (seq),
    created_at timestamptz NOT NULL,
    UNIQUE (lineage_key, source_version)
);
CREATE INDEX m05_av_evidence_appt ON {schema}.m05_av_evidence (appointment_ref, seq);
CREATE TABLE {schema}.m05_av_current (
    appointment_ref uuid PRIMARY KEY
        REFERENCES {schema}.m05_el_appointments (appointment_ref),
    assessment_revision integer,
    input_fingerprint char(64),
    evaluation_instant timestamptz,
    generation bigint NOT NULL DEFAULT 0 CHECK (generation >= 0),
    stale boolean NOT NULL DEFAULT false
);
CREATE TABLE {schema}.m05_av_assessments (
    appointment_ref uuid NOT NULL
        REFERENCES {schema}.m05_el_appointments (appointment_ref),
    revision integer NOT NULL CHECK (revision >= 1),
    context_revision integer NOT NULL,
    coverage_versions jsonb NOT NULL,
    input_fingerprint char(64) NOT NULL,
    evaluation_instant timestamptz NOT NULL,
    generation bigint NOT NULL,
    result jsonb NOT NULL,
    result_digest char(64) NOT NULL,
    created_at timestamptz NOT NULL,
    PRIMARY KEY (appointment_ref, revision)
);
CREATE TABLE {schema}.m05_av_obligations (
    appointment_ref uuid NOT NULL
        REFERENCES {schema}.m05_el_appointments (appointment_ref),
    obligation_key char(64) NOT NULL,
    body jsonb NOT NULL,
    version integer NOT NULL CHECK (version >= 1),
    open boolean NOT NULL,
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (appointment_ref, obligation_key)
);
CREATE TABLE {schema}.m05_av_restrictions (
    restriction_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    operation_ref text NOT NULL CHECK (char_length(operation_ref) BETWEEN 1 AND 64),
    kind varchar(16) NOT NULL CHECK (kind IN ('pause', 'revocation')),
    created_at timestamptz NOT NULL
);
CREATE TABLE {schema}.m05_av_attempts (
    attempt_id uuid PRIMARY KEY,
    appointment_ref uuid NOT NULL
        REFERENCES {schema}.m05_el_appointments (appointment_ref),
    question_key char(64) NOT NULL,
    context_revision integer NOT NULL,
    operation_ref text NOT NULL,
    operation_identity char(64) NOT NULL CHECK (operation_identity ~ '^[0-9a-f]{64}$'),
    owner text NOT NULL,
    lease_epoch integer NOT NULL CHECK (lease_epoch >= 1),
    lease_until timestamptz,
    state varchar(20) NOT NULL CHECK (state IN (__ALL__)),
    reason varchar(32),
    result jsonb,
    result_digest char(64),
    terminal_owner text,
    terminal_epoch integer,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);
CREATE UNIQUE INDEX av_attempts_open ON {schema}.m05_av_attempts (operation_identity)
    WHERE state IN (__UNRESOLVED__);
CREATE TABLE {schema}.m05_av_alerts (
    alert_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code varchar(32) NOT NULL,
    appointment_ref uuid,
    detail jsonb NOT NULL,
    created_at timestamptz NOT NULL
);
CREATE TABLE {schema}.m05_av_audit (
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind varchar(32) NOT NULL,
    actor text,
    appointment_ref uuid,
    attempt_id uuid,
    context_revision integer,
    generation bigint,
    versions jsonb NOT NULL,
    created_at timestamptz NOT NULL
);
CREATE TABLE {schema}.m05_av_backfill_state (
    id boolean PRIMARY KEY DEFAULT true CHECK (id),
    high_water jsonb
);
INSERT INTO {schema}.m05_av_backfill_state (id, high_water) VALUES (true, NULL);
CREATE TABLE {schema}.m05_av_test_hooks (
    id boolean PRIMARY KEY DEFAULT true CHECK (id),
    claim_contention integer NOT NULL DEFAULT 0 CHECK (claim_contention >= 0)
);
INSERT INTO {schema}.m05_av_test_hooks (id) VALUES (true);
ALTER TABLE {schema}.m05_el_triggers DROP CONSTRAINT m05_el_triggers_status_check;
ALTER TABLE {schema}.m05_el_triggers
    ADD CONSTRAINT m05_el_triggers_status_check CHECK (status IN ('pending', 'assigned',
        'satisfied', 'skipped_fresh', 'superseded', 'cancelled', 'not_applicable', 'deferred',
        'skipped_assessed')),
    ADD COLUMN skip_assessment_revision integer,
    ADD COLUMN skip_until timestamptz;

-- t154:step:helpers
CREATE FUNCTION {schema}.av_canon(p jsonb) RETURNS text
    LANGUAGE plpgsql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_t text := pg_catalog.jsonb_typeof(p);
    v_out text;
BEGIN
    -- Canonical JSON (D1 canonical_bytes): keys sorted by code point, compact separators,
    -- UTF-8 unescaped. Integers, strings, booleans and null only (no floats in D3a input).
    IF v_t = 'object' THEN
        SELECT '{' || COALESCE(pg_catalog.string_agg(pg_catalog.to_json(e.key)::text || ':'
                   || {schema}.av_canon(e.value), ',' ORDER BY e.key COLLATE "C"), '') || '}'
          INTO v_out FROM pg_catalog.jsonb_each(p) AS e;
        RETURN v_out;
    ELSIF v_t = 'array' THEN
        SELECT '[' || COALESCE(pg_catalog.string_agg({schema}.av_canon(x.v), ','
                   ORDER BY x.o), '') || ']'
          INTO v_out FROM pg_catalog.jsonb_array_elements(p) WITH ORDINALITY AS x(v, o);
        RETURN v_out;
    END IF;
    RETURN p::text;
END;
$body$;
CREATE FUNCTION {schema}.av_digest(p jsonb) RETURNS text
    LANGUAGE sql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to({schema}.av_canon(p),
       'UTF8')), 'hex')
$body$;
CREATE FUNCTION {schema}.av_iso(p timestamptz) RETURNS text
    LANGUAGE sql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT pg_catalog.to_char(pg_catalog.timezone('UTC', p), 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"')
$body$;
CREATE FUNCTION {schema}.av_parse_instant(p text) RETURNS timestamptz
    LANGUAGE plpgsql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
BEGIN
    IF p IS NULL OR p !~ '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$' THEN
        RETURN NULL;
    END IF;
    RETURN (pg_catalog.replace(pg_catalog.replace(p, 'T', ' '), 'Z', '') || '+00')
           ::timestamptz;
END;
$body$;
CREATE FUNCTION {schema}.av_member_digest(p_ref uuid, p_member text) RETURNS text
    LANGUAGE sql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
       (p_ref)::text || '|' || COALESCE(p_member, ''), 'UTF8')), 'hex')
$body$;
CREATE FUNCTION {schema}.av_audit(p_kind text, p_actor text, p_ref uuid, p_attempt uuid,
                                  p_revision integer, p_generation bigint, p_versions jsonb)
    RETURNS void
    LANGUAGE sql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
INSERT INTO {schema}.m05_av_audit (kind, actor, appointment_ref, attempt_id, context_revision,
    generation, versions, created_at)
VALUES (p_kind, p_actor, p_ref, p_attempt, p_revision, p_generation,
    COALESCE(p_versions, '{}'::jsonb), pg_catalog.clock_timestamp())
$body$;
-- The coverage identity as the D1 evaluator sees it: one coverage per E1 coverage version.
CREATE FUNCTION {schema}.av_coverage_id(p_payer text) RETURNS text
    LANGUAGE sql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT 'cov:' || COALESCE(p_payer, 'unknown')
$body$;
-- D1 question key (D1 key schema d1.key.v1, canonical digest).
CREATE FUNCTION {schema}.av_key(p_ctx jsonb, p_type text, p_scope jsonb) RETURNS text
    LANGUAGE sql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT {schema}.av_digest(pg_catalog.jsonb_build_object('schema', 'd1.key.v1',
       'kind', 'question', 'tenant', p_ctx -> 'tenant', 'clinic', p_ctx -> 'clinic',
       'source_system', p_ctx -> 'source_system', 'appointment_id', p_ctx -> 'appointment_id',
       'type', p_type, 'scope', p_scope))
$body$;
-- The material context (D1 v1 context minus appointment_version) of one appointment, or
-- NULL when the appointment is not visible.
CREATE FUNCTION {schema}.av_material(p_ref uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_a record;
    v_c record;
    v_p record;
    v_i record;
    v_prev jsonb;
    v_tenant text := pg_catalog.current_setting('app.tenant_id', true);
    v_cov jsonb := '[]'::jsonb;
    v_services jsonb;
    v_subject text;
BEGIN
    SELECT a.* INTO v_a FROM {schema}.m05_el_appointments AS a WHERE a.appointment_ref = p_ref;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    SELECT p.provider_ref, p.department_ref INTO v_p FROM {schema}.m05_appointment_profile AS p
     WHERE p.appointment_ref = p_ref;
    SELECT c.* INTO v_c FROM {schema}.m05_el_coverage AS c
     WHERE c.appointment_ref = p_ref AND c.coverage_version = v_a.coverage_version;
    IF FOUND AND v_c.state = 'present' THEN
        v_cov := pg_catalog.jsonb_build_array(pg_catalog.jsonb_build_object(
            'coverage_id', {schema}.av_coverage_id(v_c.payer_id),
            'version', v_a.coverage_version, 'payer', v_c.payer_id, 'product', NULL,
            'relationship', v_c.relationship, 'priority', 1));
    END IF;
    v_subject := (v_a.patient_id)::text || ':'
        || {schema}.av_member_digest(p_ref, CASE WHEN FOUND THEN v_c.member_id END);
    SELECT i.intake_version, i.services INTO v_i FROM {schema}.m05_av_intake AS i
     WHERE i.appointment_ref = p_ref;
    IF FOUND THEN
        -- added_in_version: copied forward from the latest earlier intake revision of the
        -- context; a service absent there (new or re-added) carries this intake version.
        SELECT x.services INTO v_prev FROM {schema}.m05_av_contexts AS x
         WHERE x.appointment_ref = p_ref AND x.intake_version IS NOT NULL
           AND x.intake_version <= v_i.intake_version
         ORDER BY x.revision DESC LIMIT 1;
        SELECT COALESCE(pg_catalog.jsonb_agg(s.value || pg_catalog.jsonb_build_object(
                   'added_in_version', COALESCE(
                       (SELECT (o.value -> 'added_in_version')
                          FROM pg_catalog.jsonb_array_elements(COALESCE(v_prev, '[]'::jsonb))
                               AS o
                         WHERE o.value ->> 'service_id' = s.value ->> 'service_id' LIMIT 1),
                       pg_catalog.to_jsonb(v_i.intake_version)))
                   ORDER BY s.o), '[]'::jsonb)
          INTO v_services
          FROM pg_catalog.jsonb_array_elements(v_i.services) WITH ORDINALITY AS s(value, o);
    ELSE
        v_services := '[{"service_id": "S1", "category": "consult", "confirmed": true,'
                      ' "origin": "haloflow", "codes": []}]'::jsonb;
    END IF;
    RETURN pg_catalog.jsonb_build_object(
        'tenant', v_tenant, 'clinic', v_tenant, 'environment', 'simulated',
        'source_system', 'haloflow-synthetic', 'appointment_id', (p_ref)::text,
        'patient', v_subject, 'status', v_a.status, 'clinic_zone', v_a.zone,
        'service_date', CASE WHEN v_a.zone IS NULL THEN NULL ELSE pg_catalog.to_char(
            (pg_catalog.timezone(v_a.zone, v_a.start_at))::date, 'YYYY-MM-DD') END,
        'provider', v_p.provider_ref, 'site', v_p.department_ref, 'coverages', v_cov,
        'stated_reason', NULL, 'booked_category', 'consult', 'services', v_services,
        'suggestions', '[]'::jsonb, 'intake_version', COALESCE(v_i.intake_version, NULL));
END;
$body$;
-- The D1 question instances of a context under a policy (D1 _expand / _scopes / keys).
CREATE FUNCTION {schema}.av_questions(p_ctx jsonb, p_policy jsonb) RETURNS jsonb
    LANGUAGE plpgsql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_svc jsonb;
    v_tpl jsonb;
    v_qd jsonb;
    v_cov jsonb;
    v_scope jsonb;
    v_type text;
    v_found jsonb := '{}'::jsonb;
    v_matched boolean := false;
    v_payers jsonb;
    c_cov constant text[] := ARRAY['M', 'B', 'A', 'N', 'deductible', 'utilization', 'AS', 'AP',
                                   'RQ', 'RS', 'H'];
    c_svc constant text[] := ARRAY['B', 'A', 'deductible', 'utilization', 'AS', 'AP', 'RQ',
                                   'RS', 'H'];
BEGIN
    SELECT COALESCE(pg_catalog.jsonb_agg(c.value -> 'payer'), '[]'::jsonb) INTO v_payers
      FROM pg_catalog.jsonb_array_elements(COALESCE(p_ctx -> 'coverages', '[]'::jsonb)) AS c;
    FOR v_svc IN SELECT s.value FROM pg_catalog.jsonb_array_elements(
                     COALESCE(p_ctx -> 'services', '[]'::jsonb)) AS s
                  WHERE s.value -> 'confirmed' = 'true'::jsonb LOOP
        FOR v_tpl IN SELECT t.value FROM pg_catalog.jsonb_array_elements(
                         COALESCE(p_policy -> 'templates', '[]'::jsonb)) AS t LOOP
            CONTINUE WHEN v_tpl -> 'category' IS DISTINCT FROM v_svc -> 'category';
            CONTINUE WHEN COALESCE(v_tpl -> 'payer', 'null'::jsonb) <> 'null'::jsonb
                      AND NOT (v_payers @> pg_catalog.jsonb_build_array(v_tpl -> 'payer'));
            v_matched := true;
            FOR v_qd IN SELECT q.value FROM pg_catalog.jsonb_array_elements(
                            COALESCE(v_tpl -> 'questions', '[]'::jsonb)) AS q LOOP
                v_type := v_qd ->> 'type';
                IF v_type = ANY (c_cov) THEN
                    FOR v_cov IN SELECT c.value FROM pg_catalog.jsonb_array_elements(
                                     COALESCE(p_ctx -> 'coverages', '[]'::jsonb)) AS c LOOP
                        v_scope := pg_catalog.jsonb_build_object(
                            'coverage_id', v_cov -> 'coverage_id',
                            'coverage_version', v_cov -> 'version');
                        IF v_type = ANY (c_svc) THEN
                            v_scope := v_scope || pg_catalog.jsonb_build_object(
                                'service_id', v_svc -> 'service_id');
                        END IF;
                        IF v_type = 'N' THEN
                            v_scope := v_scope || pg_catalog.jsonb_build_object(
                                'provider', p_ctx -> 'provider', 'site', p_ctx -> 'site');
                        END IF;
                        v_found := v_found || pg_catalog.jsonb_build_object(
                            {schema}.av_canon(pg_catalog.jsonb_build_object('type', v_type,
                                                                            'scope', v_scope)),
                            pg_catalog.jsonb_build_object('key', {schema}.av_key(p_ctx, v_type,
                                v_scope), 'type', v_type, 'scope', v_scope));
                    END LOOP;
                ELSE
                    v_scope := '{}'::jsonb;
                    v_found := v_found || pg_catalog.jsonb_build_object(
                        {schema}.av_canon(pg_catalog.jsonb_build_object('type', v_type,
                                                                        'scope', v_scope)),
                        pg_catalog.jsonb_build_object('key', {schema}.av_key(p_ctx, v_type,
                            v_scope), 'type', v_type, 'scope', v_scope));
                END IF;
            END LOOP;
        END LOOP;
    END LOOP;
    IF NOT v_matched OR v_found = '{}'::jsonb THEN
        v_found := v_found || pg_catalog.jsonb_build_object('policy',
            pg_catalog.jsonb_build_object('key', {schema}.av_key(p_ctx, 'policy', '{}'::jsonb),
                                          'type', 'policy', 'scope', '{}'::jsonb));
    END IF;
    RETURN (SELECT COALESCE(pg_catalog.jsonb_agg(e.value ORDER BY e.key COLLATE "C"),
                            '[]'::jsonb)
              FROM pg_catalog.jsonb_each(v_found) AS e);
END;
$body$;
CREATE FUNCTION {schema}.av_context(p_ref uuid) RETURNS record
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT x.revision, x.material, x.coverage_version, x.emr_check_deadline
  FROM {schema}.m05_av_contexts AS x
 WHERE x.appointment_ref = p_ref ORDER BY x.revision DESC LIMIT 1
$body$;
-- The current context as the evaluator sees it (material + appointment_version).
CREATE FUNCTION {schema}.av_current_context(p_ref uuid) RETURNS jsonb
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT x.material || pg_catalog.jsonb_build_object('appointment_version', x.revision)
  FROM {schema}.m05_av_contexts AS x
 WHERE x.appointment_ref = p_ref ORDER BY x.revision DESC LIMIT 1
$body$;
CREATE FUNCTION {schema}.av_current_questions(p_ref uuid) RETURNS jsonb
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT {schema}.av_questions({schema}.av_current_context(p_ref),
                             (SELECT s.policy FROM {schema}.m05_av_settings AS s))
$body$;
-- The inputs whose digest is the publication fingerprint (D3 v2 section 4).
CREATE FUNCTION {schema}.av_inputs(p_ref uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_rev integer;
    v_hw bigint;
    v_s record;
    v_in jsonb;
BEGIN
    SELECT max(x.revision) INTO v_rev FROM {schema}.m05_av_contexts AS x
     WHERE x.appointment_ref = p_ref;
    SELECT COALESCE(max(e.seq), 0) INTO v_hw FROM {schema}.m05_av_evidence AS e
     WHERE e.appointment_ref = p_ref;
    SELECT s.policy, s.readiness, s.permissions, s.restrictions_version INTO v_s
      FROM {schema}.m05_av_settings AS s;
    v_in := pg_catalog.jsonb_build_object('context_revision', v_rev,
        'evidence_high_water', v_hw, 'config_digest', {schema}.av_digest(
            pg_catalog.jsonb_build_object('policy', v_s.policy, 'readiness', v_s.readiness,
                                          'permissions', v_s.permissions)),
        'restrictions_version', v_s.restrictions_version,
        'evaluator_version', '__EVALUATOR__');
    RETURN v_in || pg_catalog.jsonb_build_object('fingerprint', {schema}.av_digest(v_in));
END;
$body$;
-- The D1 evaluator request for the current inputs (schema v2: the runner attaches the D2
-- per-question-instance route map computed from `av_routing`).
CREATE FUNCTION {schema}.av_request(p_ref uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_ctx jsonb := {schema}.av_current_context(p_ref);
    v_s record;
    v_ev jsonb;
BEGIN
    SELECT s.policy INTO v_s FROM {schema}.m05_av_settings AS s;
    -- The latest source version of each lineage (a correction supersedes by reference).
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
    RETURN pg_catalog.jsonb_build_object(
        'schema', 'd1.request.v2', 'evaluation_instant', NULL,
        'trigger', pg_catalog.jsonb_build_object('kind', 'timer', 'reason', 'd3a reassessment'),
        'context', v_ctx, 'evidence', v_ev,
        'work', '{"obligations": [], "dispositions": []}'::jsonb,
        'snapshots', pg_catalog.jsonb_build_object(
            'policy', v_s.policy,
            'permissions', {schema}.av_permissions(),
            'reference', pg_catalog.jsonb_build_object('currency_scale',
                pg_catalog.jsonb_build_object('USD', 2))));
END;
$body$;
-- The effective permissions: configured minus revoked (restriction kind 'revocation').
CREATE FUNCTION {schema}.av_permissions() RETURNS jsonb
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT COALESCE(pg_catalog.jsonb_agg(p.value ORDER BY p.value #>> '{}' COLLATE "C"),
                '[]'::jsonb)
  FROM {schema}.m05_av_settings AS s
 CROSS JOIN LATERAL pg_catalog.jsonb_array_elements(s.permissions) AS p(value)
 WHERE NOT EXISTS (SELECT 1 FROM {schema}.m05_av_restrictions AS r
                    WHERE r.kind = 'revocation' AND r.operation_ref = p.value #>> '{}')
$body$;
-- The D2 routing inputs for the appointment: the effective synthetic configuration (the E2
-- clearinghouse membership operation for the current payer, any product by recorded basis),
-- simulated readiness (enablement follows the E2 switch), restrictions and permissions.
CREATE FUNCTION {schema}.av_routing(p_ref uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_ctx jsonb := {schema}.av_current_context(p_ref);
    v_s record;
    v_enabled boolean;
    v_payers jsonb;
    v_ready jsonb;
BEGIN
    SELECT s.readiness, s.restrictions_version INTO v_s FROM {schema}.m05_av_settings AS s;
    SELECT e.enabled INTO v_enabled FROM {schema}.m05_el_settings AS e;
    SELECT COALESCE(pg_catalog.jsonb_agg(DISTINCT c.value -> 'payer'), '[]'::jsonb)
      INTO v_payers
      FROM pg_catalog.jsonb_array_elements(COALESCE(v_ctx -> 'coverages', '[]'::jsonb)) AS c
     WHERE c.value -> 'payer' <> 'null'::jsonb;
    SELECT COALESCE(pg_catalog.jsonb_object_agg(r.key, r.value || pg_catalog.jsonb_build_object(
               'clinic_enablement', COALESCE(v_enabled, false)
                                    AND COALESCE((r.value ->> 'clinic_enablement')::boolean,
                                                 false))), '{}'::jsonb)
      INTO v_ready FROM pg_catalog.jsonb_each(v_s.readiness) AS r;
    RETURN pg_catalog.jsonb_build_object(
        'config', pg_catalog.jsonb_build_object(
            'schema', 'd2.config.v1', 'tenant', v_ctx -> 'tenant',
            'environment', 'simulated',
            'capabilities', (SELECT COALESCE(pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object(
                    'payer', p.value, 'capability_key', 'membership',
                    'operation_ref', '__MEMBERSHIP__',
                    'documentation', pg_catalog.jsonb_build_object(
                        'status', 'documented_available',
                        'source', 'synthetic-e2-clearinghouse',
                        'published', '2026-11-19', 'reviewed', '2026-11-29'))
                    ORDER BY p.value #>> '{}' COLLATE "C"), '[]'::jsonb)
                    FROM pg_catalog.jsonb_array_elements(v_payers) AS p),
            'mappings', (SELECT COALESCE(pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object(
                    'mapping_id', 'MAP-M-' || (p.value #>> '{}'), 'version', 1,
                    'capability_key', 'membership',
                    'match', pg_catalog.jsonb_build_object(
                        'tenant', pg_catalog.jsonb_build_object('exact',
                            pg_catalog.jsonb_build_array(v_ctx -> 'tenant')),
                        'environment', pg_catalog.jsonb_build_object('exact',
                            pg_catalog.jsonb_build_array('simulated')),
                        'payer', pg_catalog.jsonb_build_object('exact',
                            pg_catalog.jsonb_build_array(p.value)),
                        'product', pg_catalog.jsonb_build_object('explicit_all',
                            pg_catalog.jsonb_build_object('basis',
                                                          'SYN-D3A-E2-ANY-PRODUCT'))),
                    'granularity', NULL, 'delegate', NULL,
                    'operations', pg_catalog.jsonb_build_array('__MEMBERSHIP__'))
                    ORDER BY p.value #>> '{}' COLLATE "C"), '[]'::jsonb)
                    FROM pg_catalog.jsonb_array_elements(v_payers) AS p),
            'exclusions', '[]'::jsonb),
        'readiness', v_ready,
        'restrictions', pg_catalog.jsonb_build_object('version', v_s.restrictions_version,
            'paused_operations', (SELECT COALESCE(pg_catalog.jsonb_agg(DISTINCT r.operation_ref),
                                                  '[]'::jsonb)
                                    FROM {schema}.m05_av_restrictions AS r
                                   WHERE r.kind = 'pause'),
            'revoked_permissions', (SELECT COALESCE(pg_catalog.jsonb_agg(DISTINCT
                                        r.operation_ref), '[]'::jsonb)
                                      FROM {schema}.m05_av_restrictions AS r
                                     WHERE r.kind = 'revocation')),
        'permissions', {schema}.av_permissions());
END;
$body$;
-- The current assessment's question with `p_key`, or NULL.
CREATE FUNCTION {schema}.av_assessed(p_ref uuid, p_key text) RETURNS jsonb
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT q.value FROM {schema}.m05_av_current AS c
  JOIN {schema}.m05_av_assessments AS a
    ON a.appointment_ref = c.appointment_ref AND a.revision = c.assessment_revision
 CROSS JOIN LATERAL pg_catalog.jsonb_array_elements(a.result -> 'questions') AS q(value)
 WHERE c.appointment_ref = p_ref AND q.value ->> 'key' = p_key
 LIMIT 1
$body$;
-- The advisory decision for one question (writes nothing): {outcome, reason, skip_until}.
CREATE FUNCTION {schema}.av_advice(p_ref uuid, p_key text, p_now timestamptz) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_q jsonb;
    v_dep jsonb;
    v_type text;
    v_expiry timestamptz;
    v_ctx record;
    v_max integer;
BEGIN
    v_q := {schema}.av_assessed(p_ref, p_key);
    IF v_q IS NOT NULL THEN
        IF v_q ->> 'applicability' = 'inapplicable' AND v_q ->> 'reason' = 'dependency_inactive'
        THEN
            RETURN '{"outcome": "skip", "reason": "premise_inactive"}'::jsonb;
        END IF;
        -- prerequisites declared by the policy templates for this question type
        FOR v_type IN
            SELECT DISTINCT d.value #>> '{}'
              FROM {schema}.m05_av_settings AS s
             CROSS JOIN LATERAL pg_catalog.jsonb_array_elements(s.policy -> 'templates') AS t
             CROSS JOIN LATERAL pg_catalog.jsonb_array_elements(t.value -> 'questions') AS q
             CROSS JOIN LATERAL pg_catalog.jsonb_array_elements(
                 COALESCE(q.value -> 'depends_on', '[]'::jsonb)) AS d
             WHERE q.value ->> 'type' = v_q ->> 'type'
        LOOP
            SELECT x.value INTO v_dep
              FROM {schema}.m05_av_current AS c
              JOIN {schema}.m05_av_assessments AS a
                ON a.appointment_ref = c.appointment_ref AND a.revision = c.assessment_revision
             CROSS JOIN LATERAL pg_catalog.jsonb_array_elements(a.result -> 'questions')
                   AS x(value)
             WHERE c.appointment_ref = p_ref AND x.value ->> 'type' = v_type
               AND (x.value -> 'scope' -> 'coverage_id') IS NOT DISTINCT FROM
                   (v_q -> 'scope' -> 'coverage_id')
             LIMIT 1;
            IF v_dep IS NOT NULL THEN
                IF v_dep ->> 'finding' = 'inactive' THEN
                    RETURN '{"outcome": "skip", "reason": "premise_inactive"}'::jsonb;
                END IF;
                IF v_dep ->> 'adequacy' NOT IN ('adequate', 'justified') THEN
                    RETURN '{"outcome": "skip", "reason": "awaiting_prerequisite"}'::jsonb;
                END IF;
            END IF;
        END LOOP;
        IF v_q ->> 'adequacy' IN ('adequate', 'justified') THEN
            -- adequate until the earliest accepted record leaves its freshness window
            SELECT s.max_age_s INTO v_max FROM {schema}.m05_av_settings AS s;
            SELECT min({schema}.av_parse_instant(e.content ->> 'observed_at')
                       + pg_catalog.make_interval(secs => v_max))
              INTO v_expiry
              FROM {schema}.m05_av_evidence AS e
             WHERE e.appointment_ref = p_ref
               AND e.lineage_key IN (
                   SELECT COALESCE(a.value ->> 'evidence_id', a.value #>> '{}')
                     FROM pg_catalog.jsonb_array_elements(COALESCE(v_q -> 'accepted',
                                                                   '[]'::jsonb)) AS a)
               AND NOT EXISTS (SELECT 1 FROM {schema}.m05_av_evidence AS n
                                WHERE n.lineage_key = e.lineage_key
                                  AND n.source_version > e.source_version);
            IF v_expiry IS NULL OR v_expiry > p_now THEN
                RETURN pg_catalog.jsonb_build_object('outcome', 'skip',
                    'reason', 'adequate_evidence', 'skip_until', {schema}.av_iso(v_expiry));
            END IF;
        END IF;
    END IF;
    SELECT * INTO v_ctx FROM {schema}.av_context(p_ref)
        AS (revision integer, material jsonb, coverage_version integer,
            emr_check_deadline timestamptz);
    IF v_ctx.emr_check_deadline IS NOT NULL AND v_ctx.emr_check_deadline > p_now THEN
        RETURN '{"outcome": "skip", "reason": "awaiting_emr"}'::jsonb;
    END IF;
    RETURN '{"outcome": "proceed"}'::jsonb;
END;
$body$;
-- The ONE authoritative per-question decision (both dispatch paths): NULL = authorized, else
-- the refusal reason. Requires a current published assessment; the question present,
-- required, applicable and open in it; the assessment's D2 per-instance route automatic for
-- this operation; and, live, no pause of the operation, the permission held and E2 enabled.
CREATE FUNCTION {schema}.av_gate(p_ref uuid, p_key text, p_op text, p_expected integer,
                                 p_now timestamptz) RETURNS text
    LANGUAGE plpgsql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_c record;
    v_latest integer;
    v_q jsonb;
    v_adv jsonb;
    v_enabled boolean;
BEGIN
    SELECT c.* INTO v_c FROM {schema}.m05_av_current AS c WHERE c.appointment_ref = p_ref;
    IF NOT FOUND OR v_c.assessment_revision IS NULL THEN
        RETURN 'assessment_absent';
    END IF;
    SELECT max(x.revision) INTO v_latest FROM {schema}.m05_av_contexts AS x
     WHERE x.appointment_ref = p_ref;
    IF v_c.stale OR v_latest IS DISTINCT FROM p_expected OR (
            SELECT a.context_revision FROM {schema}.m05_av_assessments AS a
             WHERE a.appointment_ref = p_ref AND a.revision = v_c.assessment_revision)
            IS DISTINCT FROM v_latest THEN
        RETURN 'reassessment_pending';
    END IF;
    v_q := {schema}.av_assessed(p_ref, p_key);
    IF v_q IS NULL OR v_q ->> 'requiredness' IS DISTINCT FROM 'required'
       OR v_q ->> 'applicability' IS DISTINCT FROM 'applicable' THEN
        RETURN 'question_closed';
    END IF;
    v_adv := {schema}.av_advice(p_ref, p_key, p_now);
    IF (v_adv ->> 'reason') IN ('adequate_evidence', 'premise_inactive') THEN
        RETURN 'question_closed';
    END IF;
    IF (v_adv ->> 'reason') = 'awaiting_prerequisite' THEN
        RETURN 'awaiting_prerequisite';
    END IF;
    SELECT e.enabled INTO v_enabled FROM {schema}.m05_el_settings AS e;
    IF v_q #>> '{route,availability}' IS DISTINCT FROM 'automatic_available'
       OR v_q #>> '{route,operation_ref}' IS DISTINCT FROM p_op
       OR NOT COALESCE(v_enabled, false) THEN
        RETURN 'route_unavailable';
    END IF;
    IF EXISTS (SELECT 1 FROM {schema}.m05_av_restrictions AS r
                WHERE r.kind = 'pause' AND r.operation_ref = p_op) THEN
        RETURN 'restricted';
    END IF;
    IF NOT ({schema}.av_permissions() @> '["CHECK_M"]'::jsonb) THEN
        RETURN 'permission';
    END IF;
    RETURN NULL;
END;
$body$;
-- Mark the appointment's current assessment stale (same transaction as the change).
CREATE FUNCTION {schema}.av_mark_stale(p_ref uuid) RETURNS void
    LANGUAGE sql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
UPDATE {schema}.m05_av_current SET stale = true WHERE appointment_ref = p_ref
$body$;
-- Append one evidence record (under the caller's key-row lock).
CREATE FUNCTION {schema}.av_append(p_ref uuid, p_coverage_version integer, p_key text,
                                   p_type text, p_coverage_id text, p_subject text,
                                   p_lineage text, p_source_version integer, p_content jsonb,
                                   p_context_revision integer, p_actor text) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_digest text := {schema}.av_digest(p_content);
    v_old record;
    v_prev bigint;
    v_seq bigint;
    v_now timestamptz := pg_catalog.clock_timestamp();
BEGIN
    SELECT e.seq, e.content_digest INTO v_old FROM {schema}.m05_av_evidence AS e
     WHERE e.lineage_key = p_lineage AND e.source_version = p_source_version;
    IF FOUND THEN
        IF v_old.content_digest = v_digest THEN
            RETURN pg_catalog.jsonb_build_object('outcome', 'unchanged', 'sequence', v_old.seq);
        END IF;
        INSERT INTO {schema}.m05_av_alerts (code, appointment_ref, detail, created_at)
        VALUES ('lineage_conflict', p_ref, pg_catalog.jsonb_build_object('lineage_key',
                p_lineage, 'source_version', p_source_version, 'kept', v_old.content_digest,
                'refused', v_digest), v_now);
        PERFORM {schema}.av_audit('lineage_conflict', p_actor, p_ref, NULL, p_context_revision,
            NULL, pg_catalog.jsonb_build_object('lineage_key', p_lineage, 'source_version',
                p_source_version, 'kept', v_old.content_digest, 'refused', v_digest));
        RETURN '{"outcome": "lineage_conflict"}'::jsonb;
    END IF;
    SELECT e.seq INTO v_prev FROM {schema}.m05_av_evidence AS e
     WHERE e.lineage_key = p_lineage AND e.source_version < p_source_version
     ORDER BY e.source_version DESC LIMIT 1;
    INSERT INTO {schema}.m05_av_evidence (appointment_ref, coverage_version, question_key,
        question_type, coverage_id, subject, lineage_key, source_version, content,
        content_digest, context_revision, supersedes, created_at)
    VALUES (p_ref, p_coverage_version, p_key, p_type, p_coverage_id, p_subject, p_lineage,
        p_source_version, p_content, v_digest, p_context_revision, v_prev, v_now)
    RETURNING seq INTO v_seq;
    PERFORM {schema}.av_mark_stale(p_ref);
    PERFORM {schema}.av_audit('evidence_appended', p_actor, p_ref, NULL, p_context_revision,
        NULL, pg_catalog.jsonb_build_object('lineage_key', p_lineage, 'source_version',
            p_source_version, 'coverage_version', p_coverage_version, 'sequence', v_seq,
            'content_digest', v_digest));
    RETURN pg_catalog.jsonb_build_object('outcome', 'appended', 'sequence', v_seq);
END;
$body$;
-- The settled-E2 projection: one evidence row per settled verification (D3 v2 section 7).
CREATE FUNCTION {schema}.av_project(p_vid uuid) RETURNS boolean
    LANGUAGE plpgsql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_v record;
    v_c record;
    v_tenant text := pg_catalog.current_setting('app.tenant_id', true);
    v_ctx jsonb;
    v_scope jsonb;
    v_attempt text;
    v_kind text;
    v_got jsonb;
BEGIN
    SELECT v.* INTO v_v FROM {schema}.m05_el_verifications AS v WHERE v.verification_id = p_vid;
    IF NOT FOUND OR v_v.state <> 'settled' THEN
        RETURN false;
    END IF;
    SELECT c.* INTO v_c FROM {schema}.m05_el_coverage AS c
     WHERE c.appointment_ref = v_v.appointment_ref
       AND c.coverage_version = v_v.coverage_version;
    SELECT (a.attempt_id)::text INTO v_attempt FROM {schema}.m05_el_attempts AS a
     WHERE a.verification_id = p_vid AND a.state = 'answered' ORDER BY a.n DESC LIMIT 1;
    v_ctx := pg_catalog.jsonb_build_object('tenant', v_tenant, 'clinic', v_tenant,
        'source_system', 'haloflow-synthetic', 'appointment_id', (v_v.appointment_ref)::text);
    v_scope := pg_catalog.jsonb_build_object('coverage_id', {schema}.av_coverage_id(
        v_v.payer_id), 'coverage_version', v_v.coverage_version);
    v_kind := CASE v_v.result_class WHEN 'active' THEN 'active' WHEN 'inactive' THEN 'inactive'
              ELSE 'inconclusive' END;
    v_got := {schema}.av_append(v_v.appointment_ref, v_v.coverage_version,
        {schema}.av_key(v_ctx, 'M', v_scope), 'M', {schema}.av_coverage_id(v_v.payer_id),
        (v_v.patient_id)::text || ':' || COALESCE(v_v.member_digest,
            {schema}.av_member_digest(v_v.appointment_ref, v_c.member_id)),
        'e2:' || v_tenant || ':' || (p_vid)::text, 1,
        pg_catalog.jsonb_strip_nulls(pg_catalog.jsonb_build_object(
            'value', pg_catalog.jsonb_build_object('kind', v_kind),
            'observed_at', {schema}.av_iso(COALESCE(v_v.observed_at, v_v.settled_at)),
            'source_class', 'payer', 'environment', 'simulated', 'origin', 'e2-clearinghouse',
            'upstream_txn', v_attempt, 'reason', v_v.reason)),
        NULL, NULL);
    RETURN v_got ->> 'outcome' = 'appended';
END;
$body$;
CREATE FUNCTION {schema}.av_project_trigger() RETURNS trigger
    LANGUAGE plpgsql SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
BEGIN
    PERFORM {schema}.av_project(NEW.verification_id);
    RETURN NULL;
END;
$body$;
CREATE TRIGGER m05_av_project_settled
    AFTER UPDATE OF state ON {schema}.m05_el_verifications
    FOR EACH ROW WHEN (NEW.state = 'settled' AND OLD.state IS DISTINCT FROM 'settled')
    EXECUTE FUNCTION {schema}.av_project_trigger();
REVOKE ALL ON FUNCTION {schema}.av_canon(jsonb), {schema}.av_digest(jsonb),
    {schema}.av_iso(timestamptz), {schema}.av_parse_instant(text),
    {schema}.av_member_digest(uuid, text),
    {schema}.av_audit(text, text, uuid, uuid, integer, bigint, jsonb),
    {schema}.av_coverage_id(text), {schema}.av_key(jsonb, text, jsonb),
    {schema}.av_material(uuid), {schema}.av_questions(jsonb, jsonb),
    {schema}.av_context(uuid), {schema}.av_current_context(uuid),
    {schema}.av_current_questions(uuid), {schema}.av_inputs(uuid), {schema}.av_request(uuid),
    {schema}.av_assessed(uuid, text), {schema}.av_advice(uuid, text, timestamptz),
    {schema}.av_permissions(), {schema}.av_routing(uuid),
    {schema}.av_gate(uuid, text, text, integer, timestamptz), {schema}.av_mark_stale(uuid),
    {schema}.av_append(uuid, integer, text, text, text, text, text, integer, jsonb, integer,
                       text),
    {schema}.av_project(uuid), {schema}.av_project_trigger() FROM PUBLIC;

-- t154:step:runtime_privileges
REVOKE ALL ON {schema}.m05_av_settings, {schema}.m05_av_intake, {schema}.m05_av_contexts,
    {schema}.m05_av_evidence, {schema}.m05_av_current, {schema}.m05_av_assessments,
    {schema}.m05_av_obligations, {schema}.m05_av_restrictions, {schema}.m05_av_attempts,
    {schema}.m05_av_alerts, {schema}.m05_av_audit, {schema}.m05_av_backfill_state,
    {schema}.m05_av_test_hooks FROM haloflow_runtime;

-- t154:step:grants
GRANT SELECT, UPDATE ON {schema}.m05_av_settings TO haloflow_m05_owner;
GRANT SELECT, INSERT, UPDATE ON {schema}.m05_av_intake, {schema}.m05_av_contexts,
    {schema}.m05_av_current, {schema}.m05_av_obligations, {schema}.m05_av_attempts,
    {schema}.m05_av_backfill_state, {schema}.m05_av_test_hooks TO haloflow_m05_owner;
GRANT SELECT, INSERT ON {schema}.m05_av_evidence, {schema}.m05_av_assessments,
    {schema}.m05_av_restrictions, {schema}.m05_av_alerts, {schema}.m05_av_audit
    TO haloflow_m05_owner;
GRANT UPDATE (status, skip_assessment_revision, skip_until, updated_at)
    ON {schema}.m05_el_triggers TO haloflow_m05_owner;
GRANT EXECUTE ON FUNCTION {schema}.av_canon(jsonb), {schema}.av_digest(jsonb),
    {schema}.av_iso(timestamptz), {schema}.av_parse_instant(text),
    {schema}.av_member_digest(uuid, text),
    {schema}.av_audit(text, text, uuid, uuid, integer, bigint, jsonb),
    {schema}.av_coverage_id(text), {schema}.av_key(jsonb, text, jsonb),
    {schema}.av_material(uuid), {schema}.av_questions(jsonb, jsonb),
    {schema}.av_context(uuid), {schema}.av_current_context(uuid),
    {schema}.av_current_questions(uuid), {schema}.av_inputs(uuid), {schema}.av_request(uuid),
    {schema}.av_assessed(uuid, text), {schema}.av_advice(uuid, text, timestamptz),
    {schema}.av_permissions(), {schema}.av_routing(uuid),
    {schema}.av_gate(uuid, text, text, integer, timestamptz), {schema}.av_mark_stale(uuid),
    {schema}.av_append(uuid, integer, text, text, text, text, text, integer, jsonb, integer,
                       text),
    {schema}.av_project(uuid), {schema}.av_project_trigger() TO haloflow_m05_owner;
""".replace("__POLICY__", DEFAULT_POLICY).replace("__PERMISSIONS__", PERMISSIONS) \
    .replace("__READINESS__", READINESS) \
    .replace("__MAX_AGE__", str(MAX_AGE_S)).replace("__ALL__", _A) \
    .replace("__UNRESOLVED__", _U).replace("__EVALUATOR__", EVALUATOR_VERSION) \
    .replace("__MEMBERSHIP__", MEMBERSHIP_OPERATION)

# --- gateway field fragments ----------------------------------------------------------

_KEY_RE: Final = "'^[0-9a-f]{64}$'"
_WORKER_RE: Final = "'^[A-Za-z0-9._:-]{1,64}$'"
_OP_RE: Final = "'^[A-Za-z0-9._:-]{1,64}$'"
_LINEAGE_RE: Final = "'^[A-Za-z0-9._:-]{1,160}$'"
_INSTANT_RE: Final = r"'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$'"


def _text_field(name: str, var: str, pattern: str) -> str:
    return f"""
    IF pg_catalog.jsonb_typeof(p_command OPERATOR(pg_catalog.->) '{name}')
          IS DISTINCT FROM 'string'
       OR (p_command OPERATOR(pg_catalog.->>) '{name}') OPERATOR(pg_catalog.!~) {pattern} THEN
        {_MALFORMED}
    END IF;
    {var} := p_command OPERATOR(pg_catalog.->>) '{name}';
"""


def _object_field(name: str, var: str) -> str:
    return f"""
    IF pg_catalog.jsonb_typeof(p_command OPERATOR(pg_catalog.->) '{name}')
          IS DISTINCT FROM 'object' THEN
        {_MALFORMED}
    END IF;
    {var} := p_command OPERATOR(pg_catalog.->) '{name}';
"""


def _array_field(name: str, var: str) -> str:
    return f"""
    IF pg_catalog.jsonb_typeof(p_command OPERATOR(pg_catalog.->) '{name}')
          IS DISTINCT FROM 'array' THEN
        {_MALFORMED}
    END IF;
    {var} := p_command OPERATOR(pg_catalog.->) '{name}';
"""


def _gateway(keys: tuple[str, ...], declare: str, parse: str, body: str) -> str:
    return (_head("\n    v_now timestamptz;\n    v_actor text;" + declare,
                  ("attribution", "schema_version", *keys))
            + "    v_actor := v_attr OPERATOR(pg_catalog.->>) 'principal_id';\n"
            + parse + body + "\nEND;\n")


_NOT_FOUND: Final = "RETURN " + _out(outcome="'not_found'") + ";"
_LOCK_KEY: Final = """
    PERFORM 1 FROM {schema}.m05_el_appointments AS a WHERE a.appointment_ref = v_ref FOR UPDATE;
    IF NOT FOUND THEN
        """ + _NOT_FOUND + """
    END IF;
"""
_HAS_CONTEXT: Final = """
    IF NOT EXISTS (SELECT 1 FROM {schema}.m05_av_contexts AS x
                    WHERE x.appointment_ref = v_ref) THEN
        """ + _NOT_FOUND + """
    END IF;
"""

# --- t155 context sync ------------------------------------------------------------------

_SYNC: Final = _gateway(("appointment_ref",), """
    v_ref uuid;
    v_material jsonb;
    v_digest text;
    v_last record;
    v_rev integer;
""", _uuid_field("appointment_ref", "v_ref"), _LOCK_KEY + r"""
    v_material := {schema}.av_material(v_ref);
    IF v_material IS NULL THEN
        """ + _NOT_FOUND + r"""
    END IF;
    v_digest := {schema}.av_digest(v_material);
    SELECT x.revision, x.material_digest INTO v_last FROM {schema}.m05_av_contexts AS x
     WHERE x.appointment_ref = v_ref ORDER BY x.revision DESC LIMIT 1;
    IF FOUND AND v_last.material_digest = v_digest THEN
        RETURN """ + _out(outcome="'unchanged'", revision="v_last.revision") + r""";
    END IF;
    v_rev := COALESCE(v_last.revision, 0) OPERATOR(pg_catalog.+) 1;
    INSERT INTO {schema}.m05_av_contexts (appointment_ref, revision, material, material_digest,
        coverage_version, intake_version, services, emr_check_deadline, created_at)
    VALUES (v_ref, v_rev, v_material, v_digest,
        (v_material #>> '{coverages,0,version}')::integer,
        (v_material OPERATOR(pg_catalog.->>) 'intake_version')::integer,
        v_material OPERATOR(pg_catalog.->) 'services', NULL, v_now);
    INSERT INTO {schema}.m05_av_current (appointment_ref) VALUES (v_ref)
        ON CONFLICT (appointment_ref) DO UPDATE SET stale = true;
    PERFORM {schema}.av_audit('context_revision', v_actor, v_ref, NULL, v_rev, NULL,
        pg_catalog.jsonb_build_object('material_digest', v_digest));
    RETURN """ + _out(outcome="'created'", revision="v_rev") + r""";""")

# --- t156 evidence append ---------------------------------------------------------------

_APPEND: Final = _gateway(
    ("appointment_ref", "content", "coverage_version", "lineage_key", "question_key",
     "source_version"), """
    v_ref uuid;
    v_cv integer;
    v_key text;
    v_lineage text;
    v_sv integer;
    v_content jsonb;
    v_q jsonb;
    v_ctx record;
""", _uuid_field("appointment_ref", "v_ref") + _int_field("coverage_version", "v_cv", 1, 1000000)
    + _text_field("question_key", "v_key", _KEY_RE)
    + _text_field("lineage_key", "v_lineage", _LINEAGE_RE)
    + _int_field("source_version", "v_sv", 1, 1000000000) + _object_field("content", "v_content")
    + r"""
    IF pg_catalog.jsonb_typeof(v_content OPERATOR(pg_catalog.->) 'value')
          IS DISTINCT FROM 'object' THEN
        """ + _MALFORMED + r"""
    END IF;""", _LOCK_KEY + _HAS_CONTEXT + r"""
    SELECT q.value INTO v_q FROM pg_catalog.jsonb_array_elements(
        {schema}.av_current_questions(v_ref)) AS q(value)
     WHERE q.value OPERATOR(pg_catalog.->>) 'key' = v_key;
    IF v_q IS NULL THEN
        RETURN """ + _out(outcome="'unknown_question'") + r""";
    END IF;
    SELECT * INTO v_ctx FROM {schema}.av_context(v_ref)
        AS (revision integer, material jsonb, coverage_version integer,
            emr_check_deadline timestamptz);
    RETURN pg_catalog.jsonb_build_object('schema_version', 1) || {schema}.av_append(
        v_ref, v_cv, v_key, v_q OPERATOR(pg_catalog.->>) 'type',
        COALESCE(v_q #>> '{scope,coverage_id}', ''),
        v_ctx.material OPERATOR(pg_catalog.->>) 'patient', v_lineage, v_sv, v_content,
        v_ctx.revision, v_actor);""")

# --- t157 inputs, t166 questions, t167 snapshot -----------------------------------------

_INPUTS: Final = _gateway(("appointment_ref",), """
    v_ref uuid;
    v_in jsonb;
    v_c record;
""", _uuid_field("appointment_ref", "v_ref"), _HAS_CONTEXT + r"""
    v_in := {schema}.av_inputs(v_ref);
    SELECT c.generation, c.evaluation_instant, c.stale INTO v_c FROM {schema}.m05_av_current AS c
     WHERE c.appointment_ref = v_ref;
    RETURN """ + _out(
    fingerprint="v_in OPERATOR(pg_catalog.->) 'fingerprint'", generation="v_c.generation",
    stale="v_c.stale",
    context_revision="v_in OPERATOR(pg_catalog.->) 'context_revision'",
    evidence_high_water="v_in OPERATOR(pg_catalog.->) 'evidence_high_water'",
    evaluation_instant="{schema}.av_iso(v_c.evaluation_instant)") + ";")

_QUESTIONS: Final = _gateway(("appointment_ref",), """
    v_ref uuid;
""", _uuid_field("appointment_ref", "v_ref"), _HAS_CONTEXT + r"""
    RETURN """ + _out(outcome="'ok'", questions="{schema}.av_current_questions(v_ref)") + ";")

_SNAPSHOT: Final = _gateway(("appointment_ref",), """
    v_ref uuid;
    v_in jsonb;
    v_gen bigint;
""", _uuid_field("appointment_ref", "v_ref"), _HAS_CONTEXT + r"""
    v_in := {schema}.av_inputs(v_ref);
    SELECT c.generation INTO v_gen FROM {schema}.m05_av_current AS c
     WHERE c.appointment_ref = v_ref;
    RETURN """ + _out(outcome="'ok'", request="{schema}.av_request(v_ref)",
                      routing="{schema}.av_routing(v_ref)",
                      fingerprint="v_in OPERATOR(pg_catalog.->) 'fingerprint'",
                      generation="v_gen") + ";")

# --- t158 publish -----------------------------------------------------------------------

_PUBLISH: Final = _gateway(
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
    v_cur_digest text;
    v_rev integer;
    v_ctx_rev integer;
    v_requeue timestamptz;
    v_ob jsonb;
    v_t record;
    v_adv jsonb;
    v_instant_text text;
""", _uuid_field("appointment_ref", "v_ref") + _object_field("assessment", "v_assessment")
    + _text_field("evaluation_instant", "v_instant_text", _INSTANT_RE)
    + _text_field("input_fingerprint", "v_fp", _KEY_RE)
    + _int_field("read_generation", "v_read", 0, 2000000000) + r"""
    v_instant := {schema}.av_parse_instant(v_instant_text);""", _LOCK_KEY + _HAS_CONTEXT + r"""
    SELECT c.* INTO v_c FROM {schema}.m05_av_current AS c WHERE c.appointment_ref = v_ref
       FOR UPDATE;
    v_in := {schema}.av_inputs(v_ref);
    v_requeue := GREATEST(v_instant, v_c.evaluation_instant);
    -- 1. fingerprint, 2. generation, 3. instant (D3a test packet v1r1 section 3)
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
            RETURN """ + _out(
    outcome="'discarded_older_instant'",
    requeue_instant=("CASE WHEN v_fp IS DISTINCT FROM v_c.input_fingerprint"
                     " THEN {schema}.av_iso(v_c.evaluation_instant) END")) + r""";
        END IF;
        IF v_instant = v_c.evaluation_instant AND v_fp = v_c.input_fingerprint THEN
            SELECT a.result_digest INTO v_cur_digest FROM {schema}.m05_av_assessments AS a
             WHERE a.appointment_ref = v_ref AND a.revision = v_c.assessment_revision;
            IF v_cur_digest = v_digest THEN
                RETURN """ + _out(outcome="'already_current'", requeue_instant="NULL") + r""";
            END IF;
            INSERT INTO {schema}.m05_av_alerts (code, appointment_ref, detail, created_at)
            VALUES ('nondeterministic_result', v_ref, pg_catalog.jsonb_build_object(
                    'current', v_cur_digest, 'refused', v_digest,
                    'evaluation_instant', v_instant_text), v_now);
            PERFORM {schema}.av_audit('nondeterministic_result', v_actor, v_ref, NULL,
                (v_in OPERATOR(pg_catalog.->>) 'context_revision')::integer, v_c.generation,
                pg_catalog.jsonb_build_object('current', v_cur_digest, 'refused', v_digest));
            RETURN """ + _out(outcome="'nondeterministic_result'", requeue_instant="NULL") + r""";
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
    -- obligations by stable key, version incremented on change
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
    -- T11: claimed attempts of a superseded context are cancelled; dispatched ones complete.
    UPDATE {schema}.m05_av_attempts
       SET state = 'cancelled', reason = 'superseded_context', lease_until = NULL,
           terminal_owner = owner, terminal_epoch = lease_epoch, updated_at = v_now
     WHERE appointment_ref = v_ref AND state = 'claimed' AND context_revision < v_ctx_rev;
    -- A skipped trigger whose justification is gone reopens (D3 v2r1 section 6).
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
    PERFORM {schema}.av_audit('published', v_actor, v_ref, NULL, v_ctx_rev,
        v_c.generation OPERATOR(pg_catalog.+) 1, pg_catalog.jsonb_build_object(
            'assessment_revision', v_rev, 'input_fingerprint', v_fp, 'result_digest', v_digest,
            'evaluation_instant', v_instant_text));
    RETURN """ + _out(outcome="'published'", revision="v_rev",
                      generation="v_c.generation OPERATOR(pg_catalog.+) 1",
                      requeue_instant="NULL") + ";")

# --- t159 advise ------------------------------------------------------------------------

_ADVISE: Final = _gateway(("appointment_ref", "question_key"), """
    v_ref uuid;
    v_key text;
    v_adv jsonb;
""", _uuid_field("appointment_ref", "v_ref") + _text_field("question_key", "v_key", _KEY_RE),
    _HAS_CONTEXT + r"""
    v_adv := {schema}.av_advice(v_ref, v_key, v_now);
    IF v_adv OPERATOR(pg_catalog.->>) 'outcome' = 'skip' THEN
        RETURN """ + _out(outcome="'skip'", reason="v_adv OPERATOR(pg_catalog.->>) 'reason'")
    + r""";
    END IF;
    RETURN """ + _out(outcome="'proceed'") + ";")

# --- t160 claim (insert-or-join, D3 v2r1 section 1; bounded retry, packet v1 T3) --------

_CLAIM: Final = _gateway(
    ("appointment_ref", "context_revision", "operation_ref", "question_key", "request_digest",
     "worker"), """
    v_ref uuid;
    v_rev integer;
    v_op text;
    v_key text;
    v_rd text;
    v_worker text;
    v_identity text;
    v_try integer := 0;
    v_contend integer;
    v_id uuid;
    v_row record;
""", _uuid_field("appointment_ref", "v_ref") + _int_field("context_revision", "v_rev", 1, 1000000)
    + _text_field("operation_ref", "v_op", _OP_RE) + _text_field("question_key", "v_key", _KEY_RE)
    + _text_field("request_digest", "v_rd", _KEY_RE) + _text_field("worker", "v_worker",
                                                                   _WORKER_RE),
    _LOCK_KEY + r"""
    IF NOT EXISTS (SELECT 1 FROM {schema}.m05_av_contexts AS x
                    WHERE x.appointment_ref = v_ref AND x.revision = v_rev) THEN
        """ + _NOT_FOUND + r"""
    END IF;
    v_identity := pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
        v_setting || '|' || v_key || '|' || (v_rev)::text || '|' || v_op || '|' || v_rd,
        'UTF8')), 'hex');
    SELECT h.claim_contention INTO v_contend FROM {schema}.m05_av_test_hooks AS h FOR UPDATE;
    UPDATE {schema}.m05_av_test_hooks SET claim_contention = 0;
    WHILE v_try < __LIMIT__ LOOP
        v_try := v_try OPERATOR(pg_catalog.+) 1;
        PERFORM {schema}.av_audit('claim_try', v_worker, v_ref, NULL, v_rev, NULL,
            pg_catalog.jsonb_build_object('try', v_try, 'operation_identity', v_identity));
        IF v_contend >= v_try THEN
            CONTINUE;   -- TEST seam: the open row resolved between insert and read
        END IF;
        v_id := pg_catalog.gen_random_uuid();
        INSERT INTO {schema}.m05_av_attempts (attempt_id, appointment_ref, question_key,
            context_revision, operation_ref, operation_identity, owner, lease_epoch,
            lease_until, state, created_at, updated_at)
        VALUES (v_id, v_ref, v_key, v_rev, v_op, v_identity, v_worker, 1,
            v_now OPERATOR(pg_catalog.+) make_interval(secs => __LEASE__), 'claimed', v_now,
            v_now)
        ON CONFLICT (operation_identity) WHERE state IN (__UNRESOLVED__) DO NOTHING;
        IF FOUND THEN
            PERFORM {schema}.av_audit('claim', v_worker, v_ref, v_id, v_rev, NULL,
                pg_catalog.jsonb_build_object('operation_identity', v_identity,
                                              'operation_ref', v_op));
            RETURN """ + _out(outcome="'inserted'", attempt_id="(v_id)::text", owner="v_worker",
                              lease_epoch="1") + r""";
        END IF;
        SELECT a.attempt_id, a.owner, a.lease_epoch INTO v_row FROM {schema}.m05_av_attempts AS a
         WHERE a.operation_identity = v_identity AND a.state IN (__UNRESOLVED__);
        IF FOUND THEN
            PERFORM {schema}.av_audit('claim_joined', v_worker, v_ref, v_row.attempt_id, v_rev,
                NULL, pg_catalog.jsonb_build_object('owner', v_row.owner));
            RETURN """ + _out(outcome="'joined'", attempt_id="(v_row.attempt_id)::text",
                              owner="v_row.owner", lease_epoch="v_row.lease_epoch") + r""";
        END IF;
    END LOOP;
    PERFORM {schema}.av_audit('claim_deferred', v_worker, v_ref, NULL, v_rev, NULL,
        pg_catalog.jsonb_build_object('tries', v_try, 'operation_identity', v_identity));
    RETURN """ + _out(outcome="'deferred'", reason="'claim_contention'") + ";") \
    .replace("__LIMIT__", str(CLAIM_RETRY_LIMIT)).replace("__LEASE__", str(LEASE_S)) \
    .replace("__UNRESOLVED__", _U)

# --- t161 authorize / t162 complete / t163 fail_not_sent / t164 take_over ---------------

# Visibility -> fence -> state (packet v1r1 section 2). On an unresolved row the fence is the
# current owner, epoch and a live lease; on a terminal row, the owner and epoch recorded at
# the terminal transition (no lease).
_FENCE: Final = r"""
    SELECT a.* INTO v_a FROM {schema}.m05_av_attempts AS a WHERE a.attempt_id = v_attempt;
    IF NOT FOUND THEN
        """ + _NOT_FOUND + r"""
    END IF;
    v_ref := v_a.appointment_ref;
    PERFORM 1 FROM {schema}.m05_el_appointments AS k WHERE k.appointment_ref = v_ref FOR UPDATE;
    SELECT c.* INTO v_c FROM {schema}.m05_av_current AS c WHERE c.appointment_ref = v_ref
       FOR UPDATE;
    -- restrictions (share): serialises against m05_av_restrict, which holds the settings row
    -- FOR UPDATE; held to commit, so an in-flight revocation wins once its writer is first.
    PERFORM 1 FROM {schema}.m05_av_settings AS s FOR SHARE;
    SELECT a.* INTO v_a FROM {schema}.m05_av_attempts AS a WHERE a.attempt_id = v_attempt
       FOR UPDATE;
    IF v_a.state IN (__TERMINAL__) THEN
        v_fenced := v_a.terminal_owner IS DISTINCT FROM v_worker
                    OR v_a.terminal_epoch IS DISTINCT FROM v_epoch;
    ELSE
        v_fenced := v_a.owner <> v_worker OR v_a.lease_epoch <> v_epoch
                    OR v_a.lease_until IS NULL OR v_a.lease_until <= v_now;
    END IF;
    IF v_fenced THEN
        PERFORM {schema}.av_audit('gate_fenced', v_worker, v_ref, v_attempt,
            v_a.context_revision, v_c.generation, pg_catalog.jsonb_build_object(
                'call', '__CALL__', 'owner', v_a.owner, 'lease_epoch', v_a.lease_epoch,
                'caller_epoch', v_epoch));
        RETURN """ + _out(outcome="'fenced'") + r""";
    END IF;
""".replace("__TERMINAL__", _T)

_ATTEMPT_DECLARE: Final = """
    v_attempt uuid;
    v_worker text;
    v_epoch integer;
    v_ref uuid;
    v_a record;
    v_c record;
    v_fenced boolean;
"""
_ATTEMPT_PARSE: Final = (_uuid_field("attempt_id", "v_attempt")
                         + _text_field("worker", "v_worker", _WORKER_RE)
                         + _int_field("lease_epoch", "v_epoch", 1, 2000000000))


def _terminal(state: str, code: str) -> str:
    return f"""
    UPDATE {{schema}}.m05_av_attempts
       SET state = '{state}', reason = {code}, lease_until = NULL, terminal_owner = owner,
           terminal_epoch = lease_epoch, updated_at = v_now
     WHERE attempt_id = v_attempt;
"""


_AUTHORIZE: Final = _gateway(
    ("attempt_id", "expected_context_revision", "lease_epoch", "worker"),
    _ATTEMPT_DECLARE + """
    v_expected integer;
    v_reason text;
""", _ATTEMPT_PARSE + _int_field("expected_context_revision", "v_expected", 1, 1000000),
    _FENCE.replace("__CALL__", "authorize") + r"""
    IF v_a.state IN (__TERMINAL__) THEN
        RETURN """ + _out(outcome="'already_terminal'") + r""";
    END IF;
    IF v_a.state <> 'claimed' THEN
        RETURN """ + _out(outcome="'already_dispatched'") + r""";
    END IF;
    -- the one authoritative per-question decision (stale first), plus the attempt's own
    -- context revision
    v_reason := {schema}.av_gate(v_ref, v_a.question_key, v_a.operation_ref, v_expected, v_now);
    IF v_reason IS NULL AND v_a.context_revision <> v_expected THEN
        v_reason := 'reassessment_pending';
    END IF;
    IF v_reason IS NOT NULL THEN
""" + _terminal("cancelled", "v_reason") + r"""
        PERFORM {schema}.av_audit('gate_cancelled', v_worker, v_ref, v_attempt,
            v_a.context_revision, v_c.generation, pg_catalog.jsonb_build_object(
                'reason', v_reason, 'lease_epoch', v_epoch));
        RETURN """ + _out(outcome="'cancelled'", reason="v_reason") + r""";
    END IF;
    UPDATE {schema}.m05_av_attempts SET state = 'dispatched', updated_at = v_now
     WHERE attempt_id = v_attempt;
    PERFORM {schema}.av_audit('gate_authorized', v_worker, v_ref, v_attempt,
        v_a.context_revision, v_c.generation, pg_catalog.jsonb_build_object(
            'lease_epoch', v_epoch, 'operation_ref', v_a.operation_ref,
            'input_fingerprint', v_c.input_fingerprint));
    RETURN """ + _out(outcome="'authorized'", operation_ref="v_a.operation_ref",
                      context_revision="v_a.context_revision") + ";") \
    .replace("__TERMINAL__", _T).replace("__MEMBERSHIP__", MEMBERSHIP_OPERATION)

_COMPLETE: Final = _gateway(
    ("attempt_id", "lease_epoch", "result", "worker"),
    _ATTEMPT_DECLARE + """
    v_result jsonb;
    v_digest text;
    v_ctx record;
    v_cov_id text;
    v_got jsonb;
""", _ATTEMPT_PARSE + _object_field("result", "v_result") + r"""
    IF pg_catalog.jsonb_typeof(v_result OPERATOR(pg_catalog.->) 'class')
          IS DISTINCT FROM 'string' THEN
        """ + _MALFORMED + r"""
    END IF;""", _FENCE.replace("__CALL__", "complete") + r"""
    v_digest := pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
        {schema}.av_canon(v_result), 'UTF8')), 'hex');
    IF v_a.state = 'settled' THEN
        IF v_a.result_digest = v_digest THEN
            RETURN """ + _out(outcome="'already_settled'") + r""";
        END IF;
        INSERT INTO {schema}.m05_av_alerts (code, appointment_ref, detail, created_at)
        VALUES ('result_conflict', v_ref, pg_catalog.jsonb_build_object('attempt_id',
                (v_attempt)::text, 'kept', v_a.result_digest, 'refused', v_digest), v_now);
        PERFORM {schema}.av_audit('result_conflict', v_worker, v_ref, v_attempt,
            v_a.context_revision, v_c.generation, pg_catalog.jsonb_build_object(
                'kept', v_a.result_digest, 'refused', v_digest));
        RETURN """ + _out(outcome="'result_conflict'") + r""";
    END IF;
    IF v_a.state = 'failed' THEN
        RETURN """ + _out(outcome="'already_failed'") + r""";
    END IF;
    IF v_a.state IN (__TERMINAL__) THEN
        RETURN """ + _out(outcome="'already_terminal'") + r""";
    END IF;
    IF v_a.state <> 'dispatched' THEN
        RETURN """ + _out(outcome="'not_dispatched'") + r""";
    END IF;
    UPDATE {schema}.m05_av_attempts
       SET state = 'settled', result = v_result, result_digest = v_digest, lease_until = NULL,
           terminal_owner = owner, terminal_epoch = lease_epoch, updated_at = v_now
     WHERE attempt_id = v_attempt;
    -- The response is evidence bound to the attempt's own context revision (EXE-08).
    SELECT x.material, x.coverage_version INTO v_ctx FROM {schema}.m05_av_contexts AS x
     WHERE x.appointment_ref = v_ref AND x.revision = v_a.context_revision;
    v_cov_id := v_ctx.material #>> '{coverages,0,coverage_id}';
    v_got := {schema}.av_append(v_ref, COALESCE(v_ctx.coverage_version, 1), v_a.question_key,
        'M', COALESCE(v_cov_id, ''), v_ctx.material OPERATOR(pg_catalog.->>) 'patient',
        'av:' || (v_attempt)::text, 1, pg_catalog.jsonb_strip_nulls(
            pg_catalog.jsonb_build_object('value', pg_catalog.jsonb_build_object('kind',
                CASE v_result OPERATOR(pg_catalog.->>) 'class' WHEN 'active' THEN 'active'
                     WHEN 'inactive' THEN 'inactive' ELSE 'inconclusive' END),
            'observed_at', {schema}.av_iso(v_now), 'source_class', 'payer',
            'environment', 'simulated', 'origin', 'av-membership',
            'upstream_txn', (v_attempt)::text,
            'reason', v_result OPERATOR(pg_catalog.->>) 'reason')),
        v_a.context_revision, v_worker);
    PERFORM {schema}.av_audit('settled', v_worker, v_ref, v_attempt, v_a.context_revision,
        v_c.generation, pg_catalog.jsonb_build_object('result_digest', v_digest,
            'evidence', v_got));
    RETURN """ + _out(outcome="'settled'") + ";").replace("__TERMINAL__", _T)

_FAIL: Final = _gateway(
    ("attempt_id", "lease_epoch", "worker"), _ATTEMPT_DECLARE, _ATTEMPT_PARSE,
    _FENCE.replace("__CALL__", "fail_not_sent") + r"""
    IF v_a.state = 'settled' THEN
        RETURN """ + _out(outcome="'already_settled'") + r""";
    END IF;
    IF v_a.state = 'failed' THEN
        RETURN """ + _out(outcome="'already_failed'") + r""";
    END IF;
    IF v_a.state IN (__TERMINAL__) THEN
        RETURN """ + _out(outcome="'already_terminal'") + r""";
    END IF;
    IF v_a.state <> 'dispatched' THEN
        RETURN """ + _out(outcome="'not_dispatched'") + r""";
    END IF;
""" + _terminal("failed", "'not_sent'") + r"""
    PERFORM {schema}.av_audit('failed_not_sent', v_worker, v_ref, v_attempt,
        v_a.context_revision, v_c.generation, '{}'::jsonb);
    RETURN """ + _out(outcome="'failed'", reason="'not_sent'") + ";").replace("__TERMINAL__", _T)

_TAKE_OVER: Final = _gateway(("attempt_id", "worker"), """
    v_attempt uuid;
    v_worker text;
    v_a record;
    v_epoch integer;
""", _uuid_field("attempt_id", "v_attempt") + _text_field("worker", "v_worker", _WORKER_RE),
    r"""
    SELECT a.* INTO v_a FROM {schema}.m05_av_attempts AS a WHERE a.attempt_id = v_attempt;
    IF NOT FOUND THEN
        """ + _NOT_FOUND + r"""
    END IF;
    PERFORM 1 FROM {schema}.m05_el_appointments AS k
     WHERE k.appointment_ref = v_a.appointment_ref FOR UPDATE;
    SELECT a.* INTO v_a FROM {schema}.m05_av_attempts AS a WHERE a.attempt_id = v_attempt
       FOR UPDATE;
    IF v_a.state IN (__TERMINAL__) THEN
        RETURN """ + _out(outcome="'already_terminal'") + r""";
    END IF;
    IF v_a.lease_until IS NOT NULL AND v_a.lease_until > v_now THEN
        RETURN """ + _out(outcome="'lease_live'", owner="v_a.owner",
                          lease_epoch="v_a.lease_epoch", state="v_a.state") + r""";
    END IF;
    v_epoch := v_a.lease_epoch OPERATOR(pg_catalog.+) 1;
    UPDATE {schema}.m05_av_attempts
       SET owner = v_worker, lease_epoch = v_epoch,
           lease_until = v_now OPERATOR(pg_catalog.+) make_interval(secs => __LEASE__),
           updated_at = v_now
     WHERE attempt_id = v_attempt;
    PERFORM {schema}.av_audit('take_over', v_worker, v_a.appointment_ref, v_attempt,
        v_a.context_revision, NULL, pg_catalog.jsonb_build_object('previous_owner', v_a.owner,
            'lease_epoch', v_epoch));
    RETURN """ + _out(outcome="'taken_over'", lease_epoch="v_epoch", state="v_a.state") + ";") \
    .replace("__TERMINAL__", _T).replace("__LEASE__", str(LEASE_S))

# --- t165 restrict, t168 backfill, t171 services_put ------------------------------------

_RESTRICT: Final = _gateway(("kind", "operation_ref"), """
    v_op text;
    v_kind text;
    v_version integer;
""", _text_field("operation_ref", "v_op", _OP_RE)
    + _text_field("kind", "v_kind", "'^(pause|revocation)$'"), r"""
    SELECT s.restrictions_version INTO v_version FROM {schema}.m05_av_settings AS s FOR UPDATE;
    INSERT INTO {schema}.m05_av_restrictions (operation_ref, kind, created_at)
    VALUES (v_op, v_kind, v_now);
    UPDATE {schema}.m05_av_settings
       SET restrictions_version = v_version OPERATOR(pg_catalog.+) 1;
    PERFORM {schema}.av_audit('restriction', v_actor, NULL, NULL, NULL, NULL,
        pg_catalog.jsonb_build_object('operation_ref', v_op, 'kind', v_kind,
            'restrictions_version', v_version OPERATOR(pg_catalog.+) 1));
    RETURN """ + _out(outcome="'applied'",
                      restrictions_version="v_version OPERATOR(pg_catalog.+) 1") + ";")

_BACKFILL: Final = _gateway(("limit",), """
    v_limit integer;
    v_hw jsonb;
    v_v record;
    v_n integer := 0;
    v_last jsonb;
""", _int_field("limit", "v_limit", 1, 1000), r"""
    SELECT b.high_water INTO v_hw FROM {schema}.m05_av_backfill_state AS b FOR UPDATE;
    v_last := v_hw;
    FOR v_v IN
        SELECT v.verification_id, v.appointment_ref, v.settled_at
          FROM {schema}.m05_el_verifications AS v
         WHERE v.state = 'settled'
           AND (v_hw IS NULL OR (v.settled_at, v.verification_id) >
                ((v_hw OPERATOR(pg_catalog.->>) 'settled_at')::timestamptz,
                 (v_hw OPERATOR(pg_catalog.->>) 'verification_id')::uuid))
         ORDER BY v.settled_at, v.verification_id
         LIMIT v_limit
    LOOP
        PERFORM 1 FROM {schema}.m05_el_appointments AS k
         WHERE k.appointment_ref = v_v.appointment_ref FOR UPDATE;
        PERFORM {schema}.av_project(v_v.verification_id);
        v_n := v_n OPERATOR(pg_catalog.+) 1;
        v_last := pg_catalog.jsonb_build_object('settled_at', v_v.settled_at,
                                                'verification_id', (v_v.verification_id)::text);
    END LOOP;
    UPDATE {schema}.m05_av_backfill_state SET high_water = v_last;
    RETURN """ + _out(outcome="CASE WHEN v_n > 0 THEN 'applied' ELSE 'complete' END",
                      processed="v_n") + ";")

_SERVICES_PUT: Final = _gateway(("appointment_ref", "intake_version", "services"), """
    v_ref uuid;
    v_iv integer;
    v_services jsonb;
    v_cur integer;
""", _uuid_field("appointment_ref", "v_ref") + _int_field("intake_version", "v_iv", 1, 1000000)
    + _array_field("services", "v_services") + r"""
    IF EXISTS (SELECT 1 FROM pg_catalog.jsonb_array_elements(v_services) AS s(value)
                WHERE pg_catalog.jsonb_typeof(s.value) <> 'object'
                   OR pg_catalog.jsonb_typeof(s.value OPERATOR(pg_catalog.->) 'service_id')
                      IS DISTINCT FROM 'string'
                   OR pg_catalog.jsonb_typeof(s.value OPERATOR(pg_catalog.->) 'category')
                      IS DISTINCT FROM 'string'
                   OR pg_catalog.jsonb_typeof(s.value OPERATOR(pg_catalog.->) 'confirmed')
                      IS DISTINCT FROM 'boolean'
                   OR s.value ? 'added_in_version') THEN
        """ + _MALFORMED + r"""
    END IF;""", _LOCK_KEY + r"""
    SELECT i.intake_version INTO v_cur FROM {schema}.m05_av_intake AS i
     WHERE i.appointment_ref = v_ref FOR UPDATE;
    IF FOUND AND v_cur >= v_iv THEN
        RETURN """ + _out(outcome="'stale_intake'", intake_version="v_cur") + r""";
    END IF;
    INSERT INTO {schema}.m05_av_intake (appointment_ref, intake_version, services, updated_at)
    VALUES (v_ref, v_iv, v_services, v_now)
    ON CONFLICT (appointment_ref) DO UPDATE
       SET intake_version = EXCLUDED.intake_version, services = EXCLUDED.services,
           updated_at = EXCLUDED.updated_at;
    RETURN """ + _out(outcome="'applied'", intake_version="v_iv") + ";")

# --- t169 E2 due v2 (advisory gate at every trigger), t170 E2 dispatch v2 (authority) ---

_DUE_V2: Final = _gateway(("limit",), """
    v_limit integer;
    v_t record;
    v_adv jsonb;
    v_skip boolean;
    v_until timestamptz;
    v_skipped integer := 0;
    v_q jsonb;
    v_rev integer;
    v_v1 jsonb;
""", _int_field("limit", "v_limit", 1, 1000), r"""
    FOR v_t IN
        SELECT t.appointment_ref, t.trigger
          FROM {schema}.m05_el_triggers AS t
          JOIN {schema}.m05_el_appointments AS a USING (appointment_ref)
         WHERE (t.status = 'pending'
                OR (t.status = 'skipped_assessed' AND t.skip_until IS NOT NULL
                    AND t.skip_until <= v_now))
           AND t.due_at IS NOT NULL AND t.due_at <= v_now
           AND a.status = 'booked' AND a.coverage_state = 'present'
           AND t.coverage_version = a.coverage_version
           AND EXISTS (SELECT 1 FROM {schema}.m05_av_contexts AS x
                        WHERE x.appointment_ref = t.appointment_ref)
         ORDER BY t.appointment_ref,
                  CASE t.trigger WHEN 'booking' THEN 1 WHEN 'previsit' THEN 2 ELSE 3 END
         LIMIT v_limit
    LOOP
        PERFORM 1 FROM {schema}.m05_el_appointments AS a
         WHERE a.appointment_ref = v_t.appointment_ref FOR UPDATE SKIP LOCKED;
        IF NOT FOUND THEN
            CONTINUE;
        END IF;
        -- skip only when every membership question is adequately answered and fresh
        v_skip := false;
        v_until := NULL;
        FOR v_q IN SELECT q.value FROM pg_catalog.jsonb_array_elements(
                       {schema}.av_current_questions(v_t.appointment_ref)) AS q(value)
                    WHERE q.value OPERATOR(pg_catalog.->>) 'type' = 'M' LOOP
            v_adv := {schema}.av_advice(v_t.appointment_ref,
                                        v_q OPERATOR(pg_catalog.->>) 'key', v_now);
            IF (v_adv OPERATOR(pg_catalog.->>) 'reason') IS DISTINCT FROM 'adequate_evidence' THEN
                v_skip := false;
                EXIT;
            END IF;
            v_skip := true;
            v_until := LEAST(COALESCE(v_until, 'infinity'::timestamptz),
                COALESCE({schema}.av_parse_instant(v_adv OPERATOR(pg_catalog.->>) 'skip_until'),
                         'infinity'::timestamptz));
        END LOOP;
        SELECT c.assessment_revision INTO v_rev FROM {schema}.m05_av_current AS c
         WHERE c.appointment_ref = v_t.appointment_ref;
        IF v_skip THEN
            UPDATE {schema}.m05_el_triggers
               SET status = 'skipped_assessed', skip_assessment_revision = v_rev,
                   skip_until = CASE WHEN v_until = 'infinity'::timestamptz THEN NULL
                                     ELSE v_until END,
                   updated_at = v_now
             WHERE appointment_ref = v_t.appointment_ref AND trigger = v_t.trigger;
            v_skipped := v_skipped OPERATOR(pg_catalog.+) 1;
            PERFORM {schema}.av_audit('trigger_skipped', v_actor, v_t.appointment_ref, NULL,
                NULL, NULL, pg_catalog.jsonb_build_object('trigger', v_t.trigger,
                    'assessment_revision', v_rev, 'skip_until', {schema}.av_iso(v_until)));
        ELSE
            UPDATE {schema}.m05_el_triggers
               SET status = 'pending', skip_assessment_revision = NULL, skip_until = NULL,
                   updated_at = v_now
             WHERE appointment_ref = v_t.appointment_ref AND trigger = v_t.trigger
               AND status = 'skipped_assessed';
        END IF;
    END LOOP;
    -- the remaining pending triggers follow the E2 v1 due rules unchanged
    v_v1 := {schema}.m05_el_due(p_command);
    RETURN v_v1 OPERATOR(pg_catalog.||) pg_catalog.jsonb_build_object('skipped_assessed',
                                                                    v_skipped);""")

_DISPATCH_V2: Final = _gateway(("epoch", "verification_id"), """
    v_vid uuid;
    v_epoch integer;
    v_v record;
    v_rev integer;
    v_key text;
    v_reason text;
""", _uuid_field("verification_id", "v_vid") + _int_field("epoch", "v_epoch", 0, 2000000000),
    r"""
    SELECT v.appointment_ref, v.coverage_version INTO v_v
      FROM {schema}.m05_el_verifications AS v WHERE v.verification_id = v_vid;
    IF NOT FOUND THEN
        RETURN {schema}.m05_el_dispatch(p_command);
    END IF;
    PERFORM 1 FROM {schema}.m05_el_appointments AS k
     WHERE k.appointment_ref = v_v.appointment_ref FOR UPDATE;
    PERFORM 1 FROM {schema}.m05_av_current AS c
     WHERE c.appointment_ref = v_v.appointment_ref FOR UPDATE;
    -- restrictions (share), as in m05_av_authorize: serialised against m05_av_restrict
    PERFORM 1 FROM {schema}.m05_av_settings AS s FOR SHARE;
    -- the same authoritative decision as m05_av_authorize, for the membership question of
    -- the verification's coverage version in the current context (none -> not dispatched)
    SELECT max(x.revision) INTO v_rev FROM {schema}.m05_av_contexts AS x
     WHERE x.appointment_ref = v_v.appointment_ref;
    SELECT q.value OPERATOR(pg_catalog.->>) 'key' INTO v_key
      FROM pg_catalog.jsonb_array_elements(
           {schema}.av_current_questions(v_v.appointment_ref)) AS q(value)
     WHERE q.value OPERATOR(pg_catalog.->>) 'type' = 'M'
       AND (q.value #>> '{scope,coverage_version}')::integer = v_v.coverage_version
     LIMIT 1;
    IF v_rev IS NULL THEN
        v_reason := 'assessment_absent';
    ELSIF v_key IS NULL THEN
        v_reason := 'question_closed';
    ELSE
        v_reason := {schema}.av_gate(v_v.appointment_ref, v_key, 'SIM.membership.v1', v_rev, v_now);
    END IF;
    IF v_reason IS NOT NULL THEN
        PERFORM {schema}.av_audit('gate_suppressed_e2', v_actor, v_v.appointment_ref, NULL,
            NULL, NULL, pg_catalog.jsonb_build_object('verification_id', (v_vid)::text,
                'reason', v_reason));
        RETURN """ + _out(outcome="'suppressed'", reason="v_reason") + r""";
    END IF;
    RETURN {schema}.m05_el_dispatch(p_command);""".replace("__MEMBERSHIP__",
                                                           MEMBERSHIP_OPERATION))

# --- t172 / t173 owner-only TEST seams --------------------------------------------------

_CONTENTION_PARAMS: Final = (("p_n", "int4"),)
_CONTENTION_BODY: Final = r"""
BEGIN
    UPDATE {schema}.m05_av_test_hooks SET claim_contention = GREATEST(p_n, 0);
    RETURN true;
END;
"""
_POLICY_PARAMS: Final = (("p_bundle", "jsonb"),)
_POLICY_BODY: Final = r"""
BEGIN
    IF pg_catalog.jsonb_typeof(p_bundle) IS DISTINCT FROM 'object' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'COMMAND_MALFORMED';
    END IF;
    UPDATE {schema}.m05_av_settings SET policy = p_bundle;
    RETURN true;
END;
"""

# --- registration -----------------------------------------------------------------------

GATEWAYS: Final = (
    ("t155_m05_av_context_sync", "m05_av_context_sync", _SYNC),
    ("t156_m05_av_evidence_append", "m05_av_evidence_append", _APPEND),
    ("t157_m05_av_inputs", "m05_av_inputs", _INPUTS),
    ("t158_m05_av_publish", "m05_av_publish", _PUBLISH),
    ("t159_m05_av_advise", "m05_av_advise", _ADVISE),
    ("t160_m05_av_claim", "m05_av_claim", _CLAIM),
    ("t161_m05_av_authorize", "m05_av_authorize", _AUTHORIZE),
    ("t162_m05_av_complete", "m05_av_complete", _COMPLETE),
    ("t163_m05_av_fail_not_sent", "m05_av_fail_not_sent", _FAIL),
    ("t164_m05_av_take_over", "m05_av_take_over", _TAKE_OVER),
    ("t165_m05_av_restrict", "m05_av_restrict", _RESTRICT),
    ("t166_m05_av_questions", "m05_av_questions", _QUESTIONS),
    ("t167_m05_av_snapshot", "m05_av_snapshot", _SNAPSHOT),
    ("t168_m05_av_backfill", "m05_av_backfill", _BACKFILL),
    ("t169_m05_el_due_v2", "m05_el_due_v2", _DUE_V2),
    ("t170_m05_el_dispatch_v2", "m05_el_dispatch_v2", _DISPATCH_V2),
    ("t171_m05_av_services_put", "m05_av_services_put", _SERVICES_PUT),
)
SEAMS: Final = (
    ("t172_m05_av_test_claim_contention", "m05_av_test_claim_contention", _CONTENTION_PARAMS,
     _CONTENTION_BODY),
    ("t173_m05_av_test_set_policy", "m05_av_test_set_policy", _POLICY_PARAMS, _POLICY_BODY),
)

_ALL: Final[dict[str, str | UnitDefinition]] = {
    MIGRATION_ID: T154_SQL,
    **{mid: _definition(name, "volatile", body, RUNTIME_ROLE) for mid, name, body in GATEWAYS},
    **{mid: _typed(name, params, "bool", "volatile", body)
       for mid, name, params, body in SEAMS},
}

D3A_TENANT_MIGRATIONS: Final[UnitDefinitions] = MappingProxyType(dict(sorted(_ALL.items())))
D3A_INSTALLED_STATE_PROFILES: Final = MappingProxyType({
    **{mid: _profile(name, "volatile", RUNTIME_ROLE) for mid, name, _body in GATEWAYS},
    **{mid: _typed_profile(name, params, "bool", "volatile")
       for mid, name, params, _body in SEAMS},
})
