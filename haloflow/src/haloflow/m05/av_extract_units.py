"""Appointment verification D3c-2: extraction contracts, per-tenant migration units t209..t215.
SYNTHETIC ONLY (composed behind `include_d3c2`, on D3c-1; target 215).

Governing: D3c-2 architecture v1 + v1r1 + v1r2 (ALIGN `codex_d3c2-architecture-v1r2-review.md`),
the frozen test packet v1 + v1r1 + v1r2 (`codex_d3c2-test-packet-v1r2-freeze.md`), the red
accepted at 93be68c (`codex_d3c2-red-v1r2-acceptance.md`, 2026-12-04). As D3c-1: NO existing
typed gateway body is replaced; the two owner helpers the frozen gateways call
(`av_staff_packet`, `av_project_work`) are replaced in place by renaming the D3c-1 bodies and
wrapping them (the t201 / t203 helper-replacement precedent).

- t209 `m05_av_extract` (migrator SQL): the seven tables, the adapter catalogue rows, the
  constant tables rendered from `haloflow.m05.av_extract` (G03), `m05_av_settings.
  extraction_enabled`, the event type `m05_av_extraction` (inactive; the D3c-2 TEST profile
  activates it), the owner helpers, the two helper replacements, grants.
- t210 `m05_av_document_ingest` (WRITE, publish capability), t211 `m05_av_extract_claim`,
  t212 `m05_av_extract_settle` (worker capability), t213 `m05_av_documents_read` (READ),
  t214 `m05_av_document_review` (WRITE) under `m05.staff` (actor-authenticated; a returned
  FORBIDDEN before any read): NEW typed gateways (EXECUTE to haloflow_runtime).
- t215 `m05_av_extract_test_seams` (SQL): owner-only TEST seams (`m05_av_test_extract_fault`).

Identity: `document_id = av_uuid_det(schema || US || source_class || US || source_id)` (a v8
deterministic id, the D3c-1 F6 mechanism), the same across source versions.
"""

from __future__ import annotations

import json
import re
from types import MappingProxyType
from typing import Final

from haloflow.m01.provisioning.roles import RUNTIME_ROLE
from haloflow.m01.provisioning.units import UnitDefinition, UnitDefinitions
from haloflow.m05 import av_extract as ax
from haloflow.m05.av_slice3_units import CONDITION_DIMENSIONS
from haloflow.m05.av_staff_units import D3C_TARGET as BASELINE_TARGET
from haloflow.m05.av_staff_units import W_AV
from haloflow.m05.av_units import _INSTANT_RE, _gateway, _text_field
from haloflow.m05.eligibility_units import _MALFORMED, _in
from haloflow.m05.eligibility_worker_units import _int_field, _out, _uuid_field
from haloflow.m05.intake_units import (
    _ATTRIBUTION,
    _DECLARE_COMMON,
    _TENANT,
    _contract,
    _workload,
)
from haloflow.m05.reminder_units import _definition, _profile

MIGRATION_ID: Final = "t209_m05_av_extract"
D3C2_TARGET: Final = 215
EVENT_EXTRACTION: Final = "m05_av_extraction"
EXTRACTION_METADATA_KEYS: Final = ("document_id", "source_version", "text_digest", "claim_id",
                                   "settle_digest", "adapter_set_digest", "targets", "accepted",
                                   "untrusted_content_noted")
SOURCE_CLASSES: Final = ("payer_fax", "payer_portal", "payer_letter", "emr_text",
                         "patient_provided")
DOC_STATES: Final = ("pending", "claimed", "settled", "review_required", "reviewed",
                     "superseded")
TARGET_STATES: Final = ("pending", "accepted", "unknown", "clarification", "failed",
                        "superseded", "reviewed")
REVIEW_OUTCOMES: Final = ("fact_recorded", "no_fact", "not_applicable")
ATTEMPT_OUTCOMES: Final = ("committed", "disabled", "superseded", "claim_lost")
DEFAULT_DEADLINE_S: Final = 5

_EXTRACTION_SCHEMA: Final = (
    '{"type":"object","additionalProperties":false,'
    '"required":[' + ",".join(f'"{k}"' for k in EXTRACTION_METADATA_KEYS) + '],'
    '"properties":{"document_id":{"type":"string"},"source_version":{"type":"integer"},'
    '"text_digest":{"type":"string"},"claim_id":{"type":"string"},'
    '"settle_digest":{"type":"string"},"adapter_set_digest":{"type":"string"},'
    '"targets":{"type":"integer"},"accepted":{"type":"integer"},'
    '"untrusted_content_noted":{"type":"boolean"}}}')


def _sql_literal(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).replace("'", "''")


_TABLE_ROWS: Final = ",\n".join(
    f"    ('{name}', '{_sql_literal(value)}'::jsonb)" for name, value in (
        ("FINDING_PHRASES_V1", ax.FINDING_PHRASES_V1), ("DOMAIN_TOKENS_V1", ax.DOMAIN_TOKENS_V1),
        ("N_SELF_SUFFICIENT", list(ax.N_SELF_SUFFICIENT)), ("AUTHORITY_V1", ax.AUTHORITY_V1),
        ("AUTH_LABELS_V1", list(ax.AUTH_LABELS_V1)), ("HEDGE_CUES_V1", list(ax.HEDGE_CUES_V1)),
        ("IMPERATIVE_CUES_V1", list(ax.IMPERATIVE_CUES_V1)),
        ("HISTORICAL_CUES_V1", list(ax.HISTORICAL_CUES_V1)),
        ("NORMALIZATION_V1", ax.NORMALIZATION_V1), ("REASONS", list(ax.REASONS))))
_AUTHORITY_ROWS: Final = ", ".join(
    f"('{cls}', '{t}')" for cls, types in sorted(ax.AUTHORITY_V1.items()) for t in types)
_ORIGIN_CASE: Final = " ".join(f"WHEN '{c}' THEN '{o}'"
                               for c, o in sorted(ax.ORIGIN_BY_CLASS.items()))

# --- the D3c-2 TEST profile ---------------------------------------------------------------------

D3C2_TEST_PROFILE_SQL: Final = (
    "UPDATE {schema}.event_types SET is_active = true WHERE event_type = '"
    + EVENT_EXTRACTION + "';\n")

# --- t209 migrator ------------------------------------------------------------------------------

T209_SQL: Final = (r"""
-- t209:step:tables
CREATE TABLE {schema}.m05_av_documents (
    document_id uuid NOT NULL,
    source_version integer NOT NULL CHECK (source_version >= 1),
    appointment_ref uuid NOT NULL REFERENCES {schema}.m05_el_appointments (appointment_ref),
    source_class varchar(16) NOT NULL CHECK (source_class IN (__SOURCE_CLASSES__)),
    source_id text NOT NULL CHECK (char_length(source_id) BETWEEN 1 AND 128),
    environment varchar(16) NOT NULL,
    observed_at timestamptz,
    received_at timestamptz NOT NULL,
    provenance jsonb NOT NULL CHECK (jsonb_typeof(provenance) = 'object'),
    question_keys jsonb NOT NULL CHECK (jsonb_typeof(question_keys) = 'array'),
    text text NOT NULL CHECK (octet_length(text) BETWEEN 1 AND 65536),
    text_digest char(64) NOT NULL,
    material_digest char(64) NOT NULL,
    trace_id text,
    state varchar(16) NOT NULL CHECK (state IN (__DOC_STATES__)),
    reason varchar(40),
    claim_id uuid,
    lease_owner text,
    lease_until timestamptz,
    adapter_set jsonb,
    adapter_set_digest char(64),
    validator_version text,
    normalization_version text,
    generation_at_commit bigint,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (document_id, source_version),
    UNIQUE (source_class, source_id, source_version)
);
CREATE INDEX m05_av_documents_appt ON {schema}.m05_av_documents (appointment_ref, created_at);
CREATE INDEX m05_av_documents_claim ON {schema}.m05_av_documents (state, created_at);
CREATE TABLE {schema}.m05_av_adapters (
    adapter_id varchar(32) NOT NULL,
    adapter_version varchar(16) NOT NULL,
    template_version varchar(16),
    enabled boolean NOT NULL,
    position smallint NOT NULL,
    PRIMARY KEY (adapter_id, adapter_version)
);
INSERT INTO {schema}.m05_av_adapters (adapter_id, adapter_version, template_version, enabled,
                                      position) VALUES
    ('stub-pattern', '1', NULL, true, 1), ('stub-table', '1', NULL, true, 2),
    ('stub-table', '2', NULL, false, 3);
CREATE TABLE {schema}.m05_av_candidates (
    candidate_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id uuid NOT NULL,
    source_version integer NOT NULL,
    question_key char(64) NOT NULL,
    question_type varchar(16) NOT NULL,
    adapter_id varchar(32) NOT NULL,
    adapter_version varchar(16) NOT NULL,
    template_version varchar(16),
    item_ordinal integer NOT NULL CHECK (item_ordinal >= 0),
    output_kind varchar(24) NOT NULL CHECK (output_kind IN (__OUTPUT_KINDS__)),
    proposed jsonb NOT NULL,
    validation jsonb NOT NULL,
    outcome varchar(16) NOT NULL,
    reason varchar(40),
    evidence_seq bigint REFERENCES {schema}.m05_av_evidence (seq),
    untrusted_content_noted boolean NOT NULL DEFAULT false,
    claim_id uuid NOT NULL,
    created_at timestamptz NOT NULL,
    FOREIGN KEY (document_id, source_version) REFERENCES {schema}.m05_av_documents,
    UNIQUE (document_id, source_version, question_key, adapter_id, adapter_version, item_ordinal)
);
CREATE UNIQUE INDEX m05_av_candidates_fact ON {schema}.m05_av_candidates
    (document_id, source_version, question_key) WHERE evidence_seq IS NOT NULL;
CREATE TABLE {schema}.m05_av_document_targets (
    document_id uuid NOT NULL,
    source_version integer NOT NULL,
    question_key char(64) NOT NULL,
    question_type varchar(16) NOT NULL,
    state varchar(16) NOT NULL CHECK (state IN (__TARGET_STATES__)),
    reason varchar(40),
    evidence_seq bigint REFERENCES {schema}.m05_av_evidence (seq),
    review_outcome varchar(24) CHECK (review_outcome IN (__REVIEW_OUTCOMES__)),
    reviewed_by text,
    reviewed_at timestamptz,
    review_assessment_revision integer,
    PRIMARY KEY (document_id, source_version, question_key),
    FOREIGN KEY (document_id, source_version) REFERENCES {schema}.m05_av_documents
);
CREATE TABLE {schema}.m05_av_document_review_history (
    history_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id uuid NOT NULL,
    source_version integer NOT NULL,
    question_key char(64),
    action varchar(32) NOT NULL,
    outcome varchar(24),
    actor text NOT NULL,
    assessment_revision integer,
    claim_id uuid,
    at timestamptz NOT NULL,
    FOREIGN KEY (document_id, source_version) REFERENCES {schema}.m05_av_documents
);
CREATE TABLE {schema}.m05_av_extract_attempts (
    attempt_id uuid PRIMARY KEY,
    claim_id uuid NOT NULL,
    document_id uuid NOT NULL,
    source_version integer NOT NULL,
    outcome varchar(16) NOT NULL CHECK (outcome IN (__ATTEMPT_OUTCOMES__)),
    adapter_set_digest char(64),
    validator_version text,
    normalization_version text,
    result jsonb NOT NULL,
    at timestamptz NOT NULL,
    FOREIGN KEY (document_id, source_version) REFERENCES {schema}.m05_av_documents,
    UNIQUE (document_id, source_version, claim_id)
);
CREATE TABLE {schema}.m05_av_extract_idempotency (
    document_id uuid NOT NULL,
    source_version integer NOT NULL,
    claim_id uuid NOT NULL,
    settle_digest char(64) NOT NULL,
    result jsonb NOT NULL,
    at timestamptz NOT NULL,
    PRIMARY KEY (document_id, source_version),
    FOREIGN KEY (document_id, source_version) REFERENCES {schema}.m05_av_documents
);
CREATE TABLE {schema}.m05_av_document_review_idem (
    actor text NOT NULL,
    idempotency_key text NOT NULL,
    result jsonb NOT NULL,
    PRIMARY KEY (actor, idempotency_key)
);
CREATE TABLE {schema}.m05_av_extract_tables (
    table_name text PRIMARY KEY,
    body jsonb NOT NULL
);
INSERT INTO {schema}.m05_av_extract_tables (table_name, body) VALUES
__TABLE_ROWS__;
CREATE TABLE {schema}.m05_av_extract_authority (
    source_class varchar(16) NOT NULL, question_type varchar(16) NOT NULL,
    PRIMARY KEY (source_class, question_type));
INSERT INTO {schema}.m05_av_extract_authority (source_class, question_type)
VALUES __AUTHORITY_ROWS__;
CREATE TABLE {schema}.m05_av_extract_test_hooks (
    id boolean PRIMARY KEY DEFAULT true CHECK (id),
    fault text
);
INSERT INTO {schema}.m05_av_extract_test_hooks (id, fault) VALUES (true, NULL);
ALTER TABLE {schema}.m05_av_settings ADD COLUMN extraction_enabled boolean NOT NULL DEFAULT true;

-- t209:step:events (inactive; the D3c-2 TEST profile activates it)
INSERT INTO {schema}.event_types (event_type, action_family, is_active) VALUES
    ('__EVENT_EXTRACTION__', 'm05_intake', false);
""" + _contract(EVENT_EXTRACTION, _EXTRACTION_SCHEMA) + r"""
INSERT INTO {schema}.m02_envelope_path_allowlist
    (consumer_module, event_type, contract_version, json_path) VALUES
""" + ",\n".join(f"    ('m05', '{EVENT_EXTRACTION}', 1, '{k}')" for k in EXTRACTION_METADATA_KEYS)
    + r""";

-- t209:step:helpers
-- Canonical text: NFC, LF line ends.
CREATE FUNCTION {schema}.av_doc_text_canon(p text) RETURNS text
    LANGUAGE sql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT normalize(replace(replace(p, E'\r\n', E'\n'), E'\r', E'\n'), NFC)
$body$;
CREATE FUNCTION {schema}.av_doc_id(p_class text, p_source_id text) RETURNS uuid
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT {schema}.av_uuid_det('{schema}' || chr(31) || 'document' || chr(31) || p_class
                            || chr(31) || p_source_id)
$body$;
-- One append-only history row.
CREATE FUNCTION {schema}.av_doc_history(p_doc uuid, p_ver integer, p_key text, p_action text,
                                        p_outcome text, p_actor text, p_rev integer,
                                        p_claim uuid, p_now timestamptz) RETURNS void
    LANGUAGE sql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
INSERT INTO {schema}.m05_av_document_review_history (document_id, source_version, question_key,
    action, outcome, actor, assessment_revision, claim_id, at)
VALUES (p_doc, p_ver, p_key, p_action, p_outcome, p_actor, p_rev, p_claim, p_now)
$body$;
-- The current questions of an appointment as the extractor sees them: key, type, the bound
-- scope (service, the single confirmed procedure code, provider, site, coverage), the
-- coverage's payer / product, and the current adequacy. No member id, no patient.
CREATE FUNCTION {schema}.av_extract_questions(p_ref uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_ctx jsonb := {schema}.av_current_context(p_ref);
    v_a record;
    v_q jsonb;
    v_svc jsonb;
    v_cov jsonb;
    v_code text;
    v_scope jsonb;
    v_out jsonb := '[]'::jsonb;
    v_adq text;
BEGIN
    IF v_ctx IS NULL THEN
        RETURN v_out;
    END IF;
    SELECT * INTO v_a FROM {schema}.av_current_assessment(p_ref);
    FOR v_q IN SELECT q.value FROM jsonb_array_elements({schema}.av_current_questions(p_ref))
                 AS q(value) LOOP
        CONTINUE WHEN (v_q ->> 'type') NOT IN ('M', 'B', 'N', 'A');
        v_scope := jsonb_build_object('coverage_id', v_q #>> '{scope,coverage_id}');
        SELECT s.value INTO v_svc
          FROM jsonb_array_elements(COALESCE(v_ctx -> 'services', '[]'::jsonb)) AS s(value)
         WHERE s.value ->> 'service_id' = v_q #>> '{scope,service_id}';
        IF v_q #>> '{scope,service_id}' IS NOT NULL THEN
            v_scope := v_scope || jsonb_build_object('service_id', v_q #>> '{scope,service_id}');
            SELECT c.value ->> 'code' INTO v_code
              FROM jsonb_array_elements(COALESCE(v_svc -> 'codes', '[]'::jsonb)) AS c(value)
             WHERE c.value -> 'confirmed' = 'true'::jsonb;
            IF v_code IS NOT NULL AND (SELECT count(*) FROM jsonb_array_elements(
                    COALESCE(v_svc -> 'codes', '[]'::jsonb)) AS c(value)
                    WHERE c.value -> 'confirmed' = 'true'::jsonb) = 1 THEN
                v_scope := v_scope || jsonb_build_object('procedure_code', v_code);
            END IF;
        END IF;
        IF v_q #>> '{scope,provider}' IS NOT NULL THEN
            v_scope := v_scope || jsonb_build_object('provider', v_q #>> '{scope,provider}');
        END IF;
        IF v_q #>> '{scope,site}' IS NOT NULL THEN
            v_scope := v_scope || jsonb_build_object('site', v_q #>> '{scope,site}');
        END IF;
        SELECT c.value INTO v_cov
          FROM jsonb_array_elements(COALESCE(v_ctx -> 'coverages', '[]'::jsonb)) AS c(value)
         WHERE c.value ->> 'coverage_id' = v_q #>> '{scope,coverage_id}';
        SELECT a.value ->> 'adequacy' INTO v_adq
          FROM jsonb_array_elements(COALESCE(v_a.result -> 'questions', '[]'::jsonb)) AS a(value)
         WHERE a.value ->> 'key' = v_q ->> 'key';
        v_out := v_out || jsonb_build_object(
            'question_key', v_q ->> 'key', 'type', v_q ->> 'type', 'scope', v_scope,
            'payer_id', v_cov ->> 'payer', 'product', v_cov -> 'product',
            'adequacy', v_adq);
    END LOOP;
    RETURN v_out;
END;
$body$;
-- Document state, derived (V3 precedence): superseded (terminal) > review_required (no
-- targets, or any target unresolved) > settled (every target accepted) > reviewed.
CREATE FUNCTION {schema}.av_doc_refresh(p_doc uuid, p_ver integer, p_now timestamptz)
    RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_state text;
    v_n integer;
    v_open integer;
    v_acc integer;
BEGIN
    SELECT d.state INTO v_state FROM {schema}.m05_av_documents AS d
     WHERE d.document_id = p_doc AND d.source_version = p_ver;
    IF v_state IN ('superseded', 'pending', 'claimed') THEN
        RETURN v_state;
    END IF;
    SELECT count(*),
           count(*) FILTER (WHERE t.state IN ('unknown', 'clarification', 'failed', 'pending')
                              AND t.review_outcome IS NULL),
           count(*) FILTER (WHERE t.state = 'accepted')
      INTO v_n, v_open, v_acc
      FROM {schema}.m05_av_document_targets AS t
     WHERE t.document_id = p_doc AND t.source_version = p_ver;
    IF v_n = 0 THEN
        v_state := CASE WHEN EXISTS (SELECT 1 FROM {schema}.m05_av_document_review_history AS h
                                      WHERE h.document_id = p_doc AND h.source_version = p_ver
                                        AND h.question_key IS NULL AND h.action = 'review')
                        THEN 'reviewed' ELSE 'review_required' END;
    ELSIF v_open > 0 THEN
        v_state := 'review_required';
    ELSIF v_acc = v_n THEN
        v_state := 'settled';
    ELSE
        v_state := 'reviewed';
    END IF;
    UPDATE {schema}.m05_av_documents SET state = v_state, updated_at = p_now
     WHERE document_id = p_doc AND source_version = p_ver AND state IS DISTINCT FROM v_state;
    RETURN v_state;
END;
$body$;
-- Candidate projection (C-B, green v1r1): the durable candidate is a CLOSED typed projection.
-- av_candidate_project returns the approved projection rebuilt field by field - or NULL when
-- any top-level, `proposed`, `validation` or `fact` member is missing, mistyped, out of range
-- or outside the closed key set - so nothing beyond the contract reaches a durable store or a
-- replay response. av_candidate_shape_ok is its boolean form.
CREATE FUNCTION {schema}.av_proj_text(p jsonb, p_re text) RETURNS boolean
    LANGUAGE sql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT COALESCE(jsonb_typeof(p) = 'string' AND (p #>> '{}') ~ p_re, false)
$body$;
CREATE FUNCTION {schema}.av_proj_locator(p jsonb) RETURNS boolean
    LANGUAGE sql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT COALESCE(jsonb_typeof(p) = 'array' AND jsonb_array_length(p) = 2
   AND jsonb_typeof(p -> 0) = 'number' AND jsonb_typeof(p -> 1) = 'number'
   AND (p ->> 0) ~ '^[0-9]{1,6}$' AND (p ->> 1) ~ '^[0-9]{1,6}$'
   AND (p ->> 0)::integer < (p ->> 1)::integer, false)
$body$;
-- the C-B invalid marker: {valid:false} or {valid:false, digest:<hex64>}, nothing else
CREATE FUNCTION {schema}.av_proj_invalid(p jsonb) RETURNS boolean
    LANGUAGE sql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT COALESCE(jsonb_typeof(p) = 'object' AND (p ? 'valid') AND p -> 'valid' = 'false'::jsonb
   AND (p - 'valid' - 'digest') = '{}'::jsonb
   AND (NOT (p ? 'digest') OR {schema}.av_proj_text(p -> 'digest', '^[0-9a-f]{64}$')), false)
$body$;
-- a scope object. p_invalid=true: the proposed scope - condition dimensions only, a value is
-- a condition token or the invalid marker; p_invalid=false: the fact scope - the question's
-- scope dimensions (service_id and the condition dimensions; never coverage_id) with token
-- values only
CREATE FUNCTION {schema}.av_proj_scope(p jsonb, p_invalid boolean) RETURNS boolean
    LANGUAGE sql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT COALESCE(jsonb_typeof(p) = 'object'
   AND NOT EXISTS (SELECT 1 FROM jsonb_each(p) AS e(key, value)
                    WHERE ((e.key IN (__DIMENSIONS__)
                            OR (NOT p_invalid AND e.key = 'service_id'))
                           AND ({schema}.av_proj_text(e.value, '^[A-Za-z0-9_.-]{1,64}$')
                                OR (p_invalid AND {schema}.av_proj_invalid(e.value))))
                          IS NOT TRUE), false)
$body$;
CREATE FUNCTION {schema}.av_candidate_project(p jsonb) RETURNS jsonb
    LANGUAGE plpgsql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_prop jsonb;
    v_val jsonb;
    v_g jsonb;
    v_fact jsonb;
    v_ref jsonb;
    v_is_fact boolean;
    v_stage text := '^(pass|skipped|fail:[a-z_]{1,40})$';
    v_reason text := '^(__REASON_ALTS__)$';
BEGIN
    IF (jsonb_typeof(p) <> 'object') IS DISTINCT FROM false THEN
        RETURN NULL;
    END IF;
    -- (1) the closed top-level key set
    IF ((p - ARRAY['question_key', 'question_type', 'adapter_id', 'adapter_version',
                  'template_version', 'item_ordinal', 'output_kind', 'proposed', 'validation',
                  'outcome', 'reason', 'untrusted_content_noted', 'is_fact', 'question_outcome',
                  'question_reason', 'fact']) <> '{}'::jsonb) IS DISTINCT FROM false THEN
        RETURN NULL;
    END IF;
    IF (NOT ({schema}.av_proj_text(p -> 'question_key', '^[0-9a-f]{64}$')
            AND {schema}.av_proj_text(p -> 'question_type', '^[A-Z]$')
            AND {schema}.av_proj_text(p -> 'adapter_id', '^[a-z0-9-]{1,32}$')
            AND {schema}.av_proj_text(p -> 'adapter_version', '^[0-9.]{1,16}$')
            AND (jsonb_typeof(p -> 'template_version') = 'null'
                 OR {schema}.av_proj_text(p -> 'template_version', '^[A-Za-z0-9._-]{1,32}$'))
            AND jsonb_typeof(p -> 'item_ordinal') = 'number'
            AND (p ->> 'item_ordinal') ~ '^[0-9]{1,4}$'
            AND (p ->> 'output_kind') IN (__OUTPUT_KINDS__)
            AND (p ->> 'outcome') IN ('accepted', 'unknown', 'clarification', 'failed')
            AND (jsonb_typeof(p -> 'reason') = 'null'
                 OR {schema}.av_proj_text(p -> 'reason', v_reason))
            AND jsonb_typeof(p -> 'untrusted_content_noted') = 'boolean'
            AND jsonb_typeof(p -> 'is_fact') = 'boolean'
            AND (p ->> 'question_outcome') IN ('accepted', 'unknown', 'clarification', 'failed')
            AND (jsonb_typeof(p -> 'question_reason') = 'null'
                 OR {schema}.av_proj_text(p -> 'question_reason', v_reason))))
       IS DISTINCT FROM false THEN
        RETURN NULL;
    END IF;
    v_is_fact := (p -> 'is_fact') = 'true'::jsonb;
    IF (v_is_fact <> (p ? 'fact')) IS DISTINCT FROM false THEN
        RETURN NULL;
    END IF;
    -- (2) proposed: kind / finding / scope / locator / scope_locator / reference / abstain
    v_prop := p -> 'proposed';
    IF (jsonb_typeof(v_prop) <> 'object'
       OR (v_prop - ARRAY['kind', 'finding', 'scope', 'locator', 'scope_locator', 'reference',
                          'abstain']) <> '{}'::jsonb) IS DISTINCT FROM false THEN
        RETURN NULL;
    END IF;
    IF ((v_prop ? 'kind') AND NOT ((jsonb_typeof(v_prop -> 'kind') = 'string'
                                   AND (v_prop ->> 'kind') IN (__ITEM_KINDS__))
                                  OR {schema}.av_proj_invalid(v_prop -> 'kind')))
       IS DISTINCT FROM false THEN
        RETURN NULL;
    END IF;
    IF ((v_prop ? 'finding') AND NOT ({schema}.av_proj_text(v_prop -> 'finding', '^[a-z_]{1,32}$')
                                     OR {schema}.av_proj_invalid(v_prop -> 'finding')))
       IS DISTINCT FROM false THEN
        RETURN NULL;
    END IF;
    IF ((v_prop ? 'scope') AND NOT {schema}.av_proj_scope(v_prop -> 'scope', true))
       IS DISTINCT FROM false THEN
        RETURN NULL;
    END IF;
    IF ((v_prop ? 'locator') AND NOT ({schema}.av_proj_locator(v_prop -> 'locator')
                                     OR {schema}.av_proj_invalid(v_prop -> 'locator')))
       IS DISTINCT FROM false THEN
        RETURN NULL;
    END IF;
    IF ((v_prop ? 'scope_locator') AND NOT ({schema}.av_proj_locator(v_prop -> 'scope_locator')
                                           OR {schema}.av_proj_invalid(v_prop -> 'scope_locator')))
       IS DISTINCT FROM false THEN
        RETURN NULL;
    END IF;
    IF v_prop ? 'reference' THEN
        v_ref := v_prop -> 'reference';
        IF (NOT ({schema}.av_proj_invalid(v_ref)
                 OR (jsonb_typeof(v_ref) = 'object'
                     AND (v_ref - ARRAY['value', 'locator', 'label_locator', 'source'])
                         = '{}'::jsonb
                     AND {schema}.av_proj_text(v_ref -> 'value', '^[A-Z0-9][A-Z0-9-]{3,31}$')
                     AND {schema}.av_proj_locator(v_ref -> 'locator')
                     AND {schema}.av_proj_locator(v_ref -> 'label_locator')
                     AND (v_ref ->> 'source') IN ('labelled', 'qualifier'))))
           IS DISTINCT FROM false THEN
            RETURN NULL;
        END IF;
    END IF;
    IF ((v_prop ? 'abstain')
        AND NOT {schema}.av_proj_text(v_prop -> 'abstain', '^[a-z_]{1,64}$'))
       IS DISTINCT FROM false THEN
        RETURN NULL;
    END IF;
    -- (3) validation: schema / grounding / normalization / agreement, exactly
    v_val := p -> 'validation';
    IF (jsonb_typeof(v_val) <> 'object'
       OR (v_val - ARRAY['schema', 'grounding', 'normalization', 'agreement']) <> '{}'::jsonb
       OR NOT (v_val ? 'schema' AND v_val ? 'grounding' AND v_val ? 'normalization'
               AND v_val ? 'agreement')
       OR NOT {schema}.av_proj_text(v_val -> 'schema', v_stage)
       OR NOT {schema}.av_proj_text(v_val -> 'agreement', v_stage)) IS DISTINCT FROM false THEN
        RETURN NULL;
    END IF;
    v_g := v_val -> 'grounding';
    IF (jsonb_typeof(v_g) <> 'object'
       OR EXISTS (SELECT 1 FROM jsonb_each(v_g) AS e(key, value)
                   WHERE (((e.key IN ('contains', 'authority', 'observation_time', 'scope',
                                      'assertion', 'domain', 'polarity', 'reference')
                            AND {schema}.av_proj_text(e.value, v_stage))
                           OR (e.key = 'resolved'
                               AND {schema}.av_proj_text(e.value, '^[a-z_]{1,32}$')))
                         IS NOT TRUE)))
       IS DISTINCT FROM false THEN
        RETURN NULL;
    END IF;
    IF (jsonb_typeof(v_val -> 'normalization') <> 'object'
       OR ((v_val -> 'normalization') - 'applied') <> '{}'::jsonb
       OR jsonb_typeof(v_val -> 'normalization' -> 'applied') <> 'array'
       OR EXISTS (SELECT 1 FROM jsonb_array_elements(v_val -> 'normalization' -> 'applied') AS a
                   WHERE {schema}.av_proj_text(a.value, '^[a-z_.]{1,40}$') IS NOT TRUE))
       IS DISTINCT FROM false THEN
        RETURN NULL;
    END IF;
    -- (4) fact: the accepted evidence content only
    IF v_is_fact THEN
        v_fact := p -> 'fact';
        IF (jsonb_typeof(v_fact) <> 'object'
           OR (v_fact - ARRAY['value', 'finding', 'scope', 'observed_at', 'source_class',
                              'environment', 'locator', 'text_digest', 'scope_locator',
                              'reference', 'reference_provenance', 'origin', 'adapters'])
              <> '{}'::jsonb
           OR jsonb_typeof(v_fact -> 'value') <> 'object'
           OR ((v_fact -> 'value') - 'kind') <> '{}'::jsonb
           OR NOT {schema}.av_proj_text(v_fact -> 'value' -> 'kind', '^[a-z_]{1,32}$')
           OR NOT {schema}.av_proj_text(v_fact -> 'finding', '^[a-z_]{1,32}$')
           OR NOT {schema}.av_proj_scope(v_fact -> 'scope', false)
           OR NOT (jsonb_typeof(v_fact -> 'observed_at') = 'null'
                   OR {schema}.av_proj_text(v_fact -> 'observed_at', '^[0-9T:.+Z-]{10,40}$'))
           OR (v_fact ->> 'source_class') IS DISTINCT FROM 'document'
           OR NOT {schema}.av_proj_text(v_fact -> 'environment', '^[a-z]{1,16}$')
           OR NOT {schema}.av_proj_locator(v_fact -> 'locator')
           OR NOT {schema}.av_proj_text(v_fact -> 'text_digest', '^[0-9a-f]{64}$')
           OR ((v_fact ? 'scope_locator')
               AND NOT {schema}.av_proj_locator(v_fact -> 'scope_locator'))
           OR ((v_fact ? 'reference')
               AND NOT {schema}.av_proj_text(v_fact -> 'reference', '^[A-Z0-9][A-Z0-9-]{3,31}$'))
           OR ((v_fact ? 'reference_provenance')
               AND NOT (jsonb_typeof(v_fact -> 'reference_provenance') = 'object'
                        AND ((v_fact -> 'reference_provenance')
                             - ARRAY['locator', 'label_locator', 'source']) = '{}'::jsonb
                        AND {schema}.av_proj_locator(v_fact -> 'reference_provenance' -> 'locator')
                        AND {schema}.av_proj_locator(v_fact -> 'reference_provenance'
                                                     -> 'label_locator')
                        AND (v_fact -> 'reference_provenance' ->> 'source')
                            IN ('labelled', 'qualifier')))
           OR NOT {schema}.av_proj_text(v_fact -> 'origin', '^doc:[0-9a-f-]{36}$')
           OR jsonb_typeof(v_fact -> 'adapters') <> 'array'
           OR EXISTS (SELECT 1 FROM jsonb_array_elements(v_fact -> 'adapters') AS a(value)
                       WHERE (jsonb_typeof(a.value) = 'object'
                              AND (a.value ? 'id') AND (a.value ? 'version')
                              AND (a.value - ARRAY['id', 'version']) = '{}'::jsonb
                              AND {schema}.av_proj_text(a.value -> 'id', '^[a-z0-9-]{1,32}$')
                              AND {schema}.av_proj_text(a.value -> 'version', '^[0-9.]{1,16}$'))
                             IS NOT TRUE))
           IS DISTINCT FROM false THEN
            RETURN NULL;
        END IF;
    END IF;
    -- (5) the approved projection, rebuilt from the validated members only
    RETURN jsonb_build_object(
               'question_key', p -> 'question_key', 'question_type', p -> 'question_type',
               'adapter_id', p -> 'adapter_id', 'adapter_version', p -> 'adapter_version',
               'template_version', p -> 'template_version', 'item_ordinal', p -> 'item_ordinal',
               'output_kind', p -> 'output_kind', 'proposed', v_prop, 'validation', v_val,
               'outcome', p -> 'outcome', 'reason', p -> 'reason',
               'untrusted_content_noted', p -> 'untrusted_content_noted',
               'is_fact', p -> 'is_fact', 'question_outcome', p -> 'question_outcome',
               'question_reason', p -> 'question_reason')
           || CASE WHEN v_is_fact THEN jsonb_build_object('fact', v_fact) ELSE '{}'::jsonb END;
END;
$body$;
CREATE FUNCTION {schema}.av_candidate_shape_ok(p jsonb) RETURNS boolean
    LANGUAGE sql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT {schema}.av_candidate_project(p) IS NOT NULL
$body$;
-- The documents[] block of a staff packet (NFR-02: typed fields, locators, digests only).
CREATE FUNCTION {schema}.av_staff_documents(p_ref uuid, p_qkey text) RETURNS jsonb
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT COALESCE(jsonb_agg(jsonb_build_object(
           'document_id', (d.document_id)::text, 'source_version', d.source_version,
           'source_class', d.source_class, 'observed_at', {schema}.av_iso(d.observed_at),
           'state', d.state,
           'outcome', CASE WHEN t.state = 'reviewed' THEN t.review_outcome ELSE t.state END,
           'reason', t.reason,
           'untrusted_content_noted', COALESCE((SELECT bool_or(c.untrusted_content_noted)
                                                  FROM {schema}.m05_av_candidates AS c
                                                 WHERE c.document_id = d.document_id
                                                   AND c.source_version = d.source_version), false),
           'advisory', COALESCE((SELECT jsonb_agg(jsonb_build_object('kind', c.output_kind,
                                     'label', {schema}.av_staff_labels(ARRAY['advisory.'
                                         || c.output_kind]) ->> ('advisory.' || c.output_kind))
                                     ORDER BY c.candidate_id)
                                   FROM {schema}.m05_av_candidates AS c
                                  WHERE c.document_id = d.document_id
                                    AND c.source_version = d.source_version
                                    AND c.question_key = t.question_key
                                    AND c.output_kind IN ('suggested_classification', 'summary',
                                                          'proposed_next_action')), '[]'::jsonb),
           'reference_hint', 'doc:' || (d.document_id)::text || ':' || (d.source_version)::text)
           ORDER BY d.created_at, d.document_id, d.source_version), '[]'::jsonb)
  FROM {schema}.m05_av_documents AS d
  JOIN {schema}.m05_av_document_targets AS t
    ON t.document_id = d.document_id AND t.source_version = d.source_version
 WHERE d.appointment_ref = p_ref AND (t.question_key)::text = p_qkey
   AND d.state <> 'superseded'
$body$;

-- One claim-result row: the canonical input and the trusted document fields; the PINNED
-- adapter set of the document row; no member id, no patient.
CREATE FUNCTION {schema}.av_claim_row(p_doc uuid, p_ver integer, p_claim uuid, p_targets jsonb)
    RETURNS jsonb
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT jsonb_build_object(
           'document_id', (d.document_id)::text, 'source_version', d.source_version,
           'appointment_ref', (d.appointment_ref)::text, 'claim_id', (p_claim)::text,
           'source_class', d.source_class, 'provenance', d.provenance,
           'observed_at', {schema}.av_iso(d.observed_at),
           'received_at', {schema}.av_iso(d.received_at), 'environment', d.environment,
           'text', d.text, 'text_digest', d.text_digest, 'adapter_set', d.adapter_set,
           'adapter_set_digest', d.adapter_set_digest,
           'questions', (SELECT COALESCE(jsonb_agg(q.value - 'adequacy'), '[]'::jsonb)
                           FROM jsonb_array_elements(p_targets) AS q(value)),
           'target_keys', (SELECT COALESCE(jsonb_agg(t.question_key ORDER BY t.question_key),
                                           '[]'::jsonb)
                             FROM {schema}.m05_av_document_targets AS t
                            WHERE t.document_id = d.document_id
                              AND t.source_version = d.source_version AND t.state = 'pending'))
  FROM {schema}.m05_av_documents AS d
 WHERE d.document_id = p_doc AND d.source_version = p_ver
$body$;

-- t209:step:replacements
-- `av_staff_packet`: the frozen D3c-1 body keeps its name's behaviour under
-- `av_staff_packet_d3c1`; the replacement adds `documents[]` for the packet's question key.
ALTER FUNCTION {schema}.av_staff_packet(uuid, text, integer)
    RENAME TO av_staff_packet_d3c1;
CREATE FUNCTION {schema}.av_staff_packet(p_ref uuid, p_key text, p_occurrence integer)
    RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_packet jsonb := {schema}.av_staff_packet_d3c1(p_ref, p_key, p_occurrence);
BEGIN
    IF v_packet IS NULL THEN
        RETURN NULL;
    END IF;
    RETURN v_packet || jsonb_build_object('documents',
        {schema}.av_staff_documents(p_ref, v_packet #>> '{question,key}'));
END;
$body$;
-- `av_project_work`: the D3c-1 projection runs unchanged, then the D3c-2 per-target closure
-- (V3): unresolved targets of a current, independently adequate question auto-close
-- `not_applicable` (actor system, revision recorded); unresolved targets of a question no
-- longer current are marked superseded; accepted targets and manual decisions are never
-- touched; an empty target set is never closed automatically.
ALTER FUNCTION {schema}.av_project_work(uuid, timestamptz) RENAME TO av_project_work_d3c1;
CREATE FUNCTION {schema}.av_project_work(p_ref uuid, p_now timestamptz) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_proj jsonb := {schema}.av_project_work_d3c1(p_ref, p_now);
    v_a record;
    v_t record;
    v_q jsonb;
BEGIN
    SELECT * INTO v_a FROM {schema}.av_current_assessment(p_ref);
    IF v_a.revision IS NULL THEN
        RETURN v_proj;
    END IF;
    FOR v_t IN SELECT t.*, d.appointment_ref
                 FROM {schema}.m05_av_document_targets AS t
                 JOIN {schema}.m05_av_documents AS d
                   ON d.document_id = t.document_id AND d.source_version = t.source_version
                WHERE d.appointment_ref = p_ref AND d.state = 'review_required'
                  AND t.state IN ('unknown', 'clarification', 'failed')
                  AND t.review_outcome IS NULL
                ORDER BY t.document_id, t.source_version, t.question_key LOOP
        SELECT q.value INTO v_q
          FROM jsonb_array_elements(COALESCE(v_a.result -> 'questions', '[]'::jsonb)) AS q(value)
         WHERE q.value ->> 'key' = (v_t.question_key)::text;
        IF v_q IS NULL THEN
            UPDATE {schema}.m05_av_document_targets
               SET state = 'superseded', reason = 'question_superseded'
             WHERE document_id = v_t.document_id AND source_version = v_t.source_version
               AND question_key = v_t.question_key;
            PERFORM {schema}.av_doc_history(v_t.document_id, v_t.source_version,
                (v_t.question_key)::text, 'superseded', 'question_superseded', 'system',
                v_a.revision, NULL, p_now);
            PERFORM {schema}.av_doc_refresh(v_t.document_id, v_t.source_version, p_now);
            CONTINUE;
        END IF;
        IF v_q ->> 'adequacy' = 'adequate'
           AND NOT (COALESCE(v_q -> 'accepted', '[]'::jsonb)
                    @> to_jsonb('doc:' || (v_t.document_id)::text || ':'
                                || (v_t.question_key)::text)) THEN
            UPDATE {schema}.m05_av_document_targets
               SET state = 'reviewed', review_outcome = 'not_applicable', reviewed_by = 'system',
                   reviewed_at = p_now, review_assessment_revision = v_a.revision
             WHERE document_id = v_t.document_id AND source_version = v_t.source_version
               AND question_key = v_t.question_key;
            PERFORM {schema}.av_doc_history(v_t.document_id, v_t.source_version,
                (v_t.question_key)::text, 'auto_close', 'not_applicable', 'system',
                v_a.revision, NULL, p_now);
            PERFORM {schema}.av_doc_refresh(v_t.document_id, v_t.source_version, p_now);
        END IF;
    END LOOP;
    RETURN v_proj;
END;
$body$;

-- t209:step:grants
REVOKE ALL ON {schema}.m05_av_documents, {schema}.m05_av_adapters, {schema}.m05_av_candidates,
    {schema}.m05_av_document_targets, {schema}.m05_av_document_review_history,
    {schema}.m05_av_extract_attempts, {schema}.m05_av_extract_idempotency,
    {schema}.m05_av_document_review_idem, {schema}.m05_av_extract_tables,
    {schema}.m05_av_extract_authority, {schema}.m05_av_extract_test_hooks FROM haloflow_runtime;
GRANT SELECT, INSERT, UPDATE ON {schema}.m05_av_documents, {schema}.m05_av_adapters,
    {schema}.m05_av_candidates, {schema}.m05_av_document_targets,
    {schema}.m05_av_document_review_history, {schema}.m05_av_extract_attempts,
    {schema}.m05_av_extract_idempotency, {schema}.m05_av_document_review_idem,
    {schema}.m05_av_extract_test_hooks TO haloflow_m05_owner;
GRANT SELECT ON {schema}.m05_av_extract_tables, {schema}.m05_av_extract_authority
    TO haloflow_m05_owner;
GRANT USAGE ON SEQUENCE {schema}.m05_av_candidates_candidate_id_seq,
    {schema}.m05_av_document_review_history_history_id_seq TO haloflow_m05_owner;
GRANT EXECUTE ON FUNCTION {schema}.av_doc_text_canon(text), {schema}.av_doc_id(text, text),
    {schema}.av_doc_history(uuid, integer, text, text, text, text, integer, uuid, timestamptz),
    {schema}.av_extract_questions(uuid), {schema}.av_doc_refresh(uuid, integer, timestamptz),
    {schema}.av_candidate_shape_ok(jsonb), {schema}.av_candidate_project(jsonb),
    {schema}.av_proj_text(jsonb, text), {schema}.av_proj_locator(jsonb),
    {schema}.av_proj_invalid(jsonb), {schema}.av_proj_scope(jsonb, boolean),
    {schema}.av_claim_row(uuid, integer, uuid, jsonb), {schema}.av_staff_documents(uuid, text),
    {schema}.av_staff_packet_d3c1(uuid, text, integer),
    {schema}.av_staff_packet(uuid, text, integer),
    {schema}.av_project_work_d3c1(uuid, timestamptz), {schema}.av_project_work(uuid, timestamptz)
    TO haloflow_m05_owner;
""").replace("__SOURCE_CLASSES__", _in(SOURCE_CLASSES)).replace("__DOC_STATES__", _in(DOC_STATES)) \
    .replace("__OUTPUT_KINDS__", _in(ax.OUTPUT_KINDS)) \
    .replace("__ITEM_KINDS__", _in(ax.ITEM_KINDS)) \
    .replace("__DIMENSIONS__", _in(CONDITION_DIMENSIONS)) \
    .replace("__REASON_ALTS__", "|".join(ax.REASONS)) \
    .replace("__TARGET_STATES__", _in(TARGET_STATES)) \
    .replace("__REVIEW_OUTCOMES__", _in(REVIEW_OUTCOMES)) \
    .replace("__ATTEMPT_OUTCOMES__", _in(ATTEMPT_OUTCOMES)).replace("__TABLE_ROWS__", _TABLE_ROWS) \
    .replace("__AUTHORITY_ROWS__", _AUTHORITY_ROWS) \
    .replace("__EVENT_EXTRACTION__", EVENT_EXTRACTION)

# --- t210 ingest --------------------------------------------------------------------------------

_INGEST_KEYS: Final = ("source_class", "source_id", "source_version", "appointment_ref",
                       "environment", "received_at", "observed_at", "provenance", "question_keys",
                       "text")


def _worker_body(keysets: tuple[tuple[str, ...], ...], declare: str, body: str) -> str:
    """A WORKLOAD gateway (the timer workload, as every D3a/D3b worker key) admitting one of
    several closed key sets."""
    alternatives = " AND ".join(
        "v_keys IS DISTINCT FROM ARRAY[" + ", ".join(f"'{k}'" for k in sorted(
            ("attribution", "schema_version", *keys))) + "]::text[]"
        for keys in keysets)
    return ("\nDECLARE" + _DECLARE_COMMON + "\n    v_now timestamptz;\n    v_actor text;" + declare
            + "\nBEGIN" + _TENANT
            + f"\n    IF {alternatives} THEN\n        {_MALFORMED}\n    END IF;\n"
            + _ATTRIBUTION + _workload("timer")
            + "\n    v_now := clock_timestamp();\n    v_actor := v_attr ->> 'principal_id';\n"
            + body + "\nEND;\n")


_T210_BODY: Final = _worker_body((_INGEST_KEYS, (*_INGEST_KEYS, "trace_id")), r"""
    v_ref uuid;
    v_class text;
    v_sid text;
    v_ver integer;
    v_env text;
    v_received timestamptz;
    v_observed timestamptz;
    v_prov jsonb;
    v_qkeys jsonb;
    v_text text;
    v_trace text;
    v_fields jsonb := '[]'::jsonb;
    v_digest text;
    v_material text;
    v_doc uuid;
    v_existing record;
    v_max integer;
    v_enabled boolean;
    v_state text;
    v_reason text;
    v_k text;
    v_questions jsonb;
    v_q jsonb;
""", _uuid_field("appointment_ref", "v_ref") + _int_field("source_version", "v_ver", 1, 999999)
    + _text_field("source_class", "v_class", "'^[a-z_]{1,16}$'")
    + _text_field("source_id", "v_sid", "'^[A-Za-z0-9._:/-]{1,128}$'")
    + _text_field("environment", "v_env", "'^[a-z_]{1,16}$'")
    + _text_field("received_at", "v_k", _INSTANT_RE)
    + r"""
    v_received := {schema}.av_parse_instant(v_k);
    IF jsonb_typeof(p_command -> 'observed_at') = 'string' THEN
        v_observed := {schema}.av_parse_instant(p_command ->> 'observed_at');
        IF v_observed IS NULL THEN
            """ + _MALFORMED + r"""
        END IF;
    ELSIF (p_command ? 'observed_at') AND jsonb_typeof(p_command -> 'observed_at') <> 'null' THEN
        """ + _MALFORMED + r"""
    END IF;
    IF jsonb_typeof(p_command -> 'provenance') IS DISTINCT FROM 'object'
       OR jsonb_typeof(p_command -> 'question_keys') IS DISTINCT FROM 'array'
       OR jsonb_typeof(p_command -> 'text') IS DISTINCT FROM 'string' THEN
        """ + _MALFORMED + r"""
    END IF;
    IF jsonb_typeof(p_command -> 'trace_id') = 'string' THEN
        v_trace := p_command ->> 'trace_id';
        IF v_trace !~ '^[A-Za-z0-9._:-]{1,64}$' THEN
            """ + _MALFORMED + r"""
        END IF;
    ELSIF (p_command ? 'trace_id') AND jsonb_typeof(p_command -> 'trace_id') <> 'null' THEN
        """ + _MALFORMED + r"""
    END IF;
    v_prov := p_command -> 'provenance';
    v_qkeys := p_command -> 'question_keys';
    IF v_class NOT IN (__SOURCE_CLASSES__) THEN
        v_fields := v_fields || '"source_class"'::jsonb;
    END IF;
    -- typed provenance (green v1r1): a closed key set; each field typed and in its
    -- enumeration - a missing or null field never passes
    IF jsonb_typeof(v_prov) IS DISTINCT FROM 'object'
       OR (v_prov - ARRAY['origin', 'payer_id', 'product', 'observed_at_source']) <> '{}'::jsonb
    THEN
        v_fields := v_fields || '"provenance"'::jsonb;
    ELSE
        IF jsonb_typeof(v_prov -> 'origin') IS DISTINCT FROM 'string'
           OR (v_prov ->> 'origin') IS DISTINCT FROM (CASE v_class __ORIGIN_CASE__ END) THEN
            v_fields := v_fields || '"provenance.origin"'::jsonb;
        END IF;
        IF jsonb_typeof(v_prov -> 'observed_at_source') IS DISTINCT FROM 'string'
           OR COALESCE(v_prov ->> 'observed_at_source', '') NOT IN ('letter_date', 'portal_as_of',
                                                                     'eob_date', 'emr_field',
                                                                     'unknown') THEN
            v_fields := v_fields || '"provenance.observed_at_source"'::jsonb;
        END IF;
        IF (v_prov ? 'payer_id') AND NOT {schema}.av_proj_text(v_prov -> 'payer_id',
                                                                 '^[A-Za-z0-9._:-]{1,64}$') THEN
            v_fields := v_fields || '"provenance.payer_id"'::jsonb;
        END IF;
        IF (v_prov ? 'product') AND NOT {schema}.av_proj_text(v_prov -> 'product',
                                                                '^[A-Za-z0-9 ._:-]{1,64}$') THEN
            v_fields := v_fields || '"provenance.product"'::jsonb;
        END IF;
    END IF;
    v_text := {schema}.av_doc_text_canon(p_command ->> 'text');
    IF v_text IS NULL OR octet_length(v_text) < 1 OR octet_length(v_text) > 65536 THEN
        v_fields := v_fields || '"text"'::jsonb;
    END IF;
    IF v_fields <> '[]'::jsonb THEN
        RETURN """ + _out(outcome="'MALFORMED'", fields="v_fields") + r""";
    END IF;
    PERFORM 1 FROM {schema}.m05_el_appointments AS a WHERE a.appointment_ref = v_ref FOR UPDATE;
    IF NOT FOUND THEN
        RETURN """ + _out(outcome="'not_found'") + r""";
    END IF;
    v_questions := {schema}.av_extract_questions(v_ref);
    FOR v_k IN SELECT k.value #>> '{}' FROM jsonb_array_elements(v_qkeys) AS k(value) LOOP
        IF v_k IS NULL OR v_k !~ '^[0-9a-f]{64}$' THEN
            RETURN """ + _out(outcome="'MALFORMED'", fields="'[\"question_keys\"]'::jsonb") + r""";
        END IF;
    END LOOP;
    v_digest := encode(sha256(convert_to(v_text, 'UTF8')), 'hex');
    v_material := {schema}.av_digest(jsonb_build_object(
        'appointment_ref', (v_ref)::text, 'source_class', v_class, 'source_id', v_sid,
        'source_version', v_ver, 'observed_at', {schema}.av_iso(v_observed),
        'environment', v_env,
        'question_keys', (SELECT COALESCE(jsonb_agg(k.value ORDER BY k.value #>> '{}'),
                                          '[]'::jsonb) FROM jsonb_array_elements(v_qkeys) AS k),
        'text_digest', v_digest, 'origin', v_prov ->> 'origin', 'payer_id', v_prov ->> 'payer_id',
        'product', v_prov ->> 'product', 'observed_at_source', v_prov ->> 'observed_at_source'));
    v_doc := {schema}.av_doc_id(v_class, v_sid);
    SELECT d.material_digest, d.state INTO v_existing FROM {schema}.m05_av_documents AS d
     WHERE d.source_class = v_class AND d.source_id = v_sid AND d.source_version = v_ver;
    IF FOUND THEN
        IF v_existing.material_digest = v_material THEN
            RETURN """ + _out(outcome="'already_current'", document_id="(v_doc)::text",
                               source_version="v_ver", state="v_existing.state") + r""";
        END IF;
        INSERT INTO {schema}.m05_av_alerts (code, appointment_ref, detail, created_at)
        VALUES ('document_conflict', v_ref, jsonb_build_object('document_id', (v_doc)::text,
                'source_version', v_ver, 'kept', v_existing.material_digest,
                'refused', v_material), v_now);
        RETURN """ + _out(outcome="'VERSION_CONFLICT'") + r""";
    END IF;
    -- NEW intake only (an exact retry of a stored identity replays above, whatever has since
    -- retired): a targeted key must be a CURRENT question of the appointment (green v1r1/r2);
    -- a key that stops being current before settlement is superseded at settle
    FOR v_k IN SELECT k.value #>> '{}' FROM jsonb_array_elements(v_qkeys) AS k(value) LOOP
        IF NOT EXISTS (SELECT 1 FROM jsonb_array_elements(v_questions) AS q(value)
                        WHERE q.value ->> 'question_key' = v_k) THEN
            RETURN """ + _out(outcome="'MALFORMED'", fields="'[\"question_keys\"]'::jsonb") + r""";
        END IF;
    END LOOP;
    SELECT max(d.source_version) INTO v_max FROM {schema}.m05_av_documents AS d
     WHERE d.source_class = v_class AND d.source_id = v_sid;
    IF v_max IS NOT NULL AND v_ver < v_max THEN
        RETURN """ + _out(outcome="'STALE_VERSION'") + r""";
    END IF;
    SELECT s.extraction_enabled INTO v_enabled FROM {schema}.m05_av_settings AS s;
    v_state := 'pending';
    IF NOT COALESCE(v_enabled, true) THEN
        v_state := 'review_required';
        v_reason := 'extraction_disabled';
    END IF;
    INSERT INTO {schema}.m05_av_documents (document_id, source_version, appointment_ref,
        source_class, source_id, environment, observed_at, received_at, provenance,
        question_keys, text, text_digest, material_digest, trace_id, state, reason,
        created_at, updated_at)
    VALUES (v_doc, v_ver, v_ref, v_class, v_sid, v_env, v_observed, v_received, v_prov,
        v_qkeys, v_text, v_digest, v_material, v_trace, v_state, v_reason, v_now, v_now);
    FOR v_k IN SELECT DISTINCT k.value #>> '{}' FROM jsonb_array_elements(v_qkeys) AS k(value) LOOP
        SELECT q.value INTO v_q FROM jsonb_array_elements(v_questions) AS q(value)
         WHERE q.value ->> 'question_key' = v_k;
        INSERT INTO {schema}.m05_av_document_targets (document_id, source_version, question_key,
            question_type, state, reason)
        VALUES (v_doc, v_ver, v_k, COALESCE(v_q ->> 'type', 'unknown'),
                CASE WHEN v_state = 'pending' THEN 'pending' ELSE 'failed' END,
                CASE WHEN v_state = 'pending' THEN NULL ELSE 'extraction_disabled' END);
    END LOOP;
    PERFORM {schema}.av_audit('document_ingested', v_actor, v_ref, NULL, NULL, NULL,
        jsonb_build_object('document_id', (v_doc)::text, 'source_version', v_ver,
            'source_class', v_class, 'text_digest', v_digest, 'state', v_state));
    RETURN """ + _out(outcome="'created'", document_id="(v_doc)::text", source_version="v_ver",
                       state="v_state") + r""";
""").replace("__SOURCE_CLASSES__", _in(SOURCE_CLASSES)).replace("__ORIGIN_CASE__", _ORIGIN_CASE)

# --- t211 claim ---------------------------------------------------------------------------------

_T211_BODY: Final = _gateway(("limit", "lease_seconds", "owner"), r"""
    v_limit integer;
    v_lease integer;
    v_owner text;
    v_enabled boolean;
    v_set jsonb;
    v_set_digest text;
    v_d record;
    v_docs jsonb := '[]'::jsonb;
    v_claim uuid;
    v_questions jsonb;
    v_targets jsonb;
    v_q jsonb;
    v_n integer := 0;
    v_fault text;
    v_resolved integer;
    v_reopen boolean;
""", "", _int_field("limit", "v_limit", 1, 100) + _int_field("lease_seconds", "v_lease", 1, 3600)
    + _text_field("owner", "v_owner", "'^[A-Za-z0-9._:-]{1,64}$'") + r"""
    SELECT s.extraction_enabled INTO v_enabled FROM {schema}.m05_av_settings AS s;
    SELECT h.fault INTO v_fault FROM {schema}.m05_av_extract_test_hooks AS h;
    SELECT COALESCE(jsonb_agg(jsonb_build_object('adapter_id', a.adapter_id,
               'adapter_version', a.adapter_version, 'template_version', a.template_version)
               ORDER BY a.position, a.adapter_id, a.adapter_version), '[]'::jsonb)
      INTO v_set
      FROM {schema}.m05_av_adapters AS a WHERE a.enabled;
    v_set_digest := {schema}.av_digest(v_set);
    -- LIMIT inside the locking query: exactly the rows this claim takes are locked (SKIP
    -- LOCKED); while extraction is disabled only the owner's own live claims are returned
    -- (V5: the attempt is delivered and refused DISABLED at settle), nothing new is claimed
    -- Reopen predicate (green v1r1): a `no_adapters` document reopens only once an adapter is
    -- enabled again; an `extraction_disabled` document (targets failed, or the untargeted
    -- form with zero targets) only once extraction is enabled again - polls never churn
    FOR v_d IN SELECT d.document_id, d.source_version, d.appointment_ref, d.state, d.claim_id,
                      d.lease_owner, d.lease_until
                 FROM {schema}.m05_av_documents AS d
                WHERE (d.state = 'claimed' AND d.lease_owner = v_owner AND d.lease_until >= v_now)
                   OR (COALESCE(v_enabled, true) AND (
                          d.state = 'pending'
                       OR (d.state = 'claimed' AND d.lease_until < v_now)
                       OR (d.state = 'review_required' AND d.reason = 'extraction_disabled'
                           AND NOT EXISTS (SELECT 1 FROM {schema}.m05_av_document_targets AS t
                                            WHERE t.document_id = d.document_id
                                              AND t.source_version = d.source_version))
                       OR (d.state = 'review_required' AND EXISTS (
                              SELECT 1 FROM {schema}.m05_av_document_targets AS t
                               WHERE t.document_id = d.document_id
                                 AND t.source_version = d.source_version
                                 AND t.state = 'failed' AND t.review_outcome IS NULL
                                 AND (t.reason = 'extraction_disabled'
                                      OR (t.reason = 'no_adapters' AND v_set <> '[]'::jsonb))))))
                ORDER BY d.created_at, d.document_id, d.source_version
                LIMIT v_limit
                FOR UPDATE SKIP LOCKED LOOP
        v_questions := {schema}.av_extract_questions(v_d.appointment_ref);
        IF v_d.state = 'claimed' AND v_d.lease_owner = v_owner AND v_d.lease_until >= v_now THEN
            -- the owner's own live claim: the same claim id and the PINNED adapter set,
            -- whatever the live catalogue holds now
            v_claim := v_d.claim_id;
            UPDATE {schema}.m05_av_documents
               SET lease_until = v_now + make_interval(secs => v_lease), updated_at = v_now
             WHERE document_id = v_d.document_id AND source_version = v_d.source_version;
            SELECT COALESCE(jsonb_agg(q.value ORDER BY q.value ->> 'question_key'), '[]'::jsonb)
              INTO v_targets
              FROM jsonb_array_elements(v_questions) AS q(value)
             WHERE EXISTS (SELECT 1 FROM {schema}.m05_av_document_targets AS t
                            WHERE t.document_id = v_d.document_id
                              AND t.source_version = v_d.source_version
                              AND (t.question_key)::text = q.value ->> 'question_key'
                              AND t.state = 'pending');
            v_docs := v_docs || {schema}.av_claim_row(v_d.document_id, v_d.source_version,
                                                      v_claim, v_targets);
            v_n := v_n + 1;
            CONTINUE;
        END IF;
        v_reopen := v_d.state = 'review_required' AND EXISTS (
            SELECT 1 FROM {schema}.m05_av_document_targets AS t
             WHERE t.document_id = v_d.document_id AND t.source_version = v_d.source_version);
        IF v_reopen THEN
            -- the re-enable transition: only the reopenable targets return to pending
            UPDATE {schema}.m05_av_document_targets AS t
               SET state = 'pending', reason = NULL
             WHERE t.document_id = v_d.document_id AND t.source_version = v_d.source_version
               AND t.state = 'failed' AND t.reason IN ('extraction_disabled', 'no_adapters')
               AND t.review_outcome IS NULL;
            PERFORM {schema}.av_doc_history(v_d.document_id, v_d.source_version, NULL,
                'reopened_after_enable', NULL, v_owner, NULL, NULL, v_now);
        ELSIF NOT EXISTS (SELECT 1 FROM {schema}.m05_av_document_targets AS t
                           WHERE t.document_id = v_d.document_id
                             AND t.source_version = v_d.source_version) THEN
            IF v_d.state = 'review_required' THEN      -- the disabled untargeted intake
                PERFORM {schema}.av_doc_history(v_d.document_id, v_d.source_version, NULL,
                    'reopened_after_enable', NULL, v_owner, NULL, NULL, v_now);
            END IF;
            -- untargeted: the current questions the source is authoritative for and whose
            -- adequacy is not adequate (PD07 / X14: adequacy-filtered), written now
            v_resolved := 0;
            FOR v_q IN SELECT q.value FROM jsonb_array_elements(v_questions) AS q(value)
                        WHERE EXISTS (SELECT 1 FROM {schema}.m05_av_extract_authority AS au
                                       JOIN {schema}.m05_av_documents AS dd
                                         ON dd.document_id = v_d.document_id
                                        AND dd.source_version = v_d.source_version
                                      WHERE au.source_class = dd.source_class
                                        AND au.question_type = q.value ->> 'type')
                          AND (q.value ->> 'adequacy') IS DISTINCT FROM 'adequate' LOOP
                INSERT INTO {schema}.m05_av_document_targets (document_id, source_version,
                    question_key, question_type, state)
                VALUES (v_d.document_id, v_d.source_version, v_q ->> 'question_key',
                        v_q ->> 'type', 'pending');
                v_resolved := v_resolved + 1;
            END LOOP;
            IF v_resolved = 0 THEN
                UPDATE {schema}.m05_av_documents
                   SET state = 'review_required', reason = 'no_targets', updated_at = v_now
                 WHERE document_id = v_d.document_id AND source_version = v_d.source_version;
                PERFORM {schema}.av_doc_history(v_d.document_id, v_d.source_version, NULL,
                    'no_targets', NULL, v_owner, NULL, NULL, v_now);
                CONTINUE;
            END IF;
        END IF;
        IF v_set = '[]'::jsonb THEN
            -- no enabled adapter: decided at claim, no lease, no claim id, no attempt
            UPDATE {schema}.m05_av_document_targets AS t
               SET state = 'failed', reason = 'no_adapters'
             WHERE t.document_id = v_d.document_id AND t.source_version = v_d.source_version
               AND t.state = 'pending';
            UPDATE {schema}.m05_av_documents
               SET state = 'review_required', reason = 'no_adapters', updated_at = v_now
             WHERE document_id = v_d.document_id AND source_version = v_d.source_version;
            PERFORM {schema}.av_doc_history(v_d.document_id, v_d.source_version, NULL,
                'no_adapters', NULL, v_owner, NULL, NULL, v_now);
            CONTINUE;
        END IF;
        v_claim := gen_random_uuid();
        UPDATE {schema}.m05_av_documents
           SET state = 'claimed', claim_id = v_claim, lease_owner = v_owner,
               lease_until = v_now + make_interval(secs => v_lease), adapter_set = v_set,
               adapter_set_digest = v_set_digest, validator_version = '__VALIDATOR__',
               normalization_version = '__NORMALIZATION__', reason = NULL, updated_at = v_now
         WHERE document_id = v_d.document_id AND source_version = v_d.source_version;
        SELECT COALESCE(jsonb_agg(q.value ORDER BY q.value ->> 'question_key'), '[]'::jsonb)
          INTO v_targets
          FROM jsonb_array_elements(v_questions) AS q(value)
         WHERE EXISTS (SELECT 1 FROM {schema}.m05_av_document_targets AS t
                        WHERE t.document_id = v_d.document_id
                          AND t.source_version = v_d.source_version
                          AND (t.question_key)::text = q.value ->> 'question_key'
                          AND t.state = 'pending');
        v_docs := v_docs || {schema}.av_claim_row(v_d.document_id, v_d.source_version, v_claim,
                                                  v_targets);
        v_n := v_n + 1;
    END LOOP;
    RETURN """ + _out(outcome="'ok'", claimed="v_n", documents="v_docs", test_fault="v_fault")
    + ";\n").replace("__VALIDATOR__", ax.VALIDATOR_VERSION) \
    .replace("__NORMALIZATION__", ax.NORMALIZATION_VERSION)

# --- t212 settle (the V4 seven-step order) ------------------------------------------------------

_T212_BODY: Final = _gateway(("document_id", "source_version", "claim_id", "candidates", "owner"),
                             r"""
    v_doc uuid;
    v_ver integer;
    v_claim uuid;
    v_cands jsonb;
    v_owner text;
    v_d record;
    v_idem record;
    v_att record;
    v_digest text;
    v_result jsonb;
    v_c jsonb;
    v_ctx record;
    v_material jsonb;
    v_questions jsonb;
    v_q jsonb;
    v_t record;
    v_outcome text;
    v_reason text;
    v_fact jsonb;
    v_qkey text;
    v_append jsonb;
    v_seq bigint;
    v_cid bigint;
    v_accepted jsonb := '[]'::jsonb;
    v_evidence jsonb := '[]'::jsonb;
    v_cids jsonb := '[]'::jsonb;
    v_gen bigint;
    v_enabled boolean;
    v_untrusted boolean := false;
    v_n_targets integer := 0;
    v_n_acc integer := 0;
    v_event jsonb;
    v_patient uuid;
    v_rev integer;
""", "", _uuid_field("document_id", "v_doc") + _int_field("source_version", "v_ver", 1, 999999)
    + _uuid_field("claim_id", "v_claim")
    + _text_field("owner", "v_owner", "'^[A-Za-z0-9._:-]{1,64}$'")
    + r"""
    IF jsonb_typeof(p_command -> 'candidates') IS DISTINCT FROM 'array' THEN
        """ + _MALFORMED + r"""
    END IF;
    -- the closed typed projection, BEFORE any lock or write; only the projection is kept
    v_cands := '[]'::jsonb;
    FOR v_c IN SELECT c.value FROM jsonb_array_elements(p_command -> 'candidates') AS c(value)
    LOOP
        v_c := {schema}.av_candidate_project(v_c);
        IF v_c IS NULL THEN
            """ + _MALFORMED + r"""
        END IF;
        v_cands := v_cands || v_c;
    END LOOP;
    -- step 1: scope (the document belongs to this tenant schema)
    SELECT d.* INTO v_d FROM {schema}.m05_av_documents AS d
     WHERE d.document_id = v_doc AND d.source_version = v_ver;
    IF NOT FOUND THEN
        RETURN """ + _out(outcome="'FORBIDDEN'") + r""";
    END IF;
    PERFORM 1 FROM {schema}.m05_el_appointments AS a
     WHERE a.appointment_ref = v_d.appointment_ref FOR UPDATE;
    -- the document row lock serializes this settlement with any concurrent re-claim (t211
    -- locks the same row): the winning claim is checked under that lock
    SELECT d.* INTO v_d FROM {schema}.m05_av_documents AS d
     WHERE d.document_id = v_doc AND d.source_version = v_ver FOR UPDATE;
    v_digest := {schema}.av_digest(jsonb_build_object('text_digest', v_d.text_digest,
        'adapter_set_digest', v_d.adapter_set_digest, 'validator_version', v_d.validator_version,
        'normalization_version', v_d.normalization_version, 'candidates', v_cands));
    -- step 2: the committed identity first (immutable path)
    SELECT i.* INTO v_idem FROM {schema}.m05_av_extract_idempotency AS i
     WHERE i.document_id = v_doc AND i.source_version = v_ver;
    IF FOUND THEN
        IF v_idem.claim_id = v_claim THEN
            IF v_idem.settle_digest = v_digest THEN
                RETURN v_idem.result || jsonb_build_object('outcome', 'replayed');
            END IF;
            INSERT INTO {schema}.m05_av_alerts (code, appointment_ref, detail, created_at)
            VALUES ('settle_conflict', v_d.appointment_ref, jsonb_build_object('document_id',
                    (v_doc)::text, 'source_version', v_ver, 'claim_id', (v_claim)::text,
                    'kept', v_idem.settle_digest, 'refused', v_digest), v_now);
            PERFORM {schema}.av_doc_history(v_doc, v_ver, NULL, 'conflict', 'SETTLE_CONFLICT',
                v_owner, NULL, v_claim, v_now);
            RETURN """ + _out(outcome="'SETTLE_CONFLICT'", document_id="(v_doc)::text",
                               source_version="v_ver", claim_id="(v_claim)::text") + r""";
        END IF;
        SELECT a.* INTO v_att FROM {schema}.m05_av_extract_attempts AS a
         WHERE a.document_id = v_doc AND a.source_version = v_ver AND a.claim_id = v_claim;
        IF FOUND THEN
            RETURN v_att.result;                         -- 2(ii): a known earlier attempt
        END IF;
        v_result := """ + _out(outcome="'CLAIM_LOST'", document_id="(v_doc)::text",
                                source_version="v_ver", claim_id="(v_claim)::text") + r""";
        INSERT INTO {schema}.m05_av_extract_attempts (attempt_id, claim_id, document_id,
            source_version, outcome, adapter_set_digest, validator_version,
            normalization_version, result, at)
        VALUES (gen_random_uuid(), v_claim, v_doc, v_ver, 'claim_lost', v_d.adapter_set_digest,
                v_d.validator_version, v_d.normalization_version, v_result, v_now);
        RETURN v_result;                                 -- 2(iii): an unknown claim
    END IF;
    -- step 3: attempt dedup (an uncommitted identity; scoped to document / version / claim)
    SELECT a.* INTO v_att FROM {schema}.m05_av_extract_attempts AS a
     WHERE a.document_id = v_doc AND a.source_version = v_ver AND a.claim_id = v_claim;
    IF FOUND THEN
        RETURN v_att.result;
    END IF;
    -- step 4: claim fencing
    IF v_d.claim_id IS DISTINCT FROM v_claim THEN
        v_result := """ + _out(outcome="'CLAIM_LOST'", document_id="(v_doc)::text",
                                source_version="v_ver", claim_id="(v_claim)::text") + r""";
        INSERT INTO {schema}.m05_av_extract_attempts (attempt_id, claim_id, document_id,
            source_version, outcome, adapter_set_digest, validator_version,
            normalization_version, result, at)
        VALUES (gen_random_uuid(), v_claim, v_doc, v_ver, 'claim_lost', v_d.adapter_set_digest,
                v_d.validator_version, v_d.normalization_version, v_result, v_now);
        RETURN v_result;
    END IF;
    -- step 5: latest-version check
    IF EXISTS (SELECT 1 FROM {schema}.m05_av_documents AS n
                WHERE n.source_class = v_d.source_class AND n.source_id = v_d.source_id
                  AND n.source_version > v_ver) THEN
        v_result := """ + _out(outcome="'SUPERSEDED'", document_id="(v_doc)::text",
                                source_version="v_ver", claim_id="(v_claim)::text") + r""";
        IF v_d.state <> 'superseded' THEN
            UPDATE {schema}.m05_av_documents
               SET state = 'superseded', reason = NULL, lease_until = NULL, updated_at = v_now
             WHERE document_id = v_doc AND source_version = v_ver;
            UPDATE {schema}.m05_av_document_targets
               SET state = 'superseded', reason = 'question_superseded'
             WHERE document_id = v_doc AND source_version = v_ver
               AND state IN ('pending', 'unknown', 'clarification', 'failed');
            PERFORM {schema}.av_doc_history(v_doc, v_ver, NULL, 'superseded', 'SUPERSEDED',
                v_owner, NULL, v_claim, v_now);
        END IF;
        INSERT INTO {schema}.m05_av_extract_attempts (attempt_id, claim_id, document_id,
            source_version, outcome, adapter_set_digest, validator_version,
            normalization_version, result, at)
        VALUES (gen_random_uuid(), v_claim, v_doc, v_ver, 'superseded', v_d.adapter_set_digest,
                v_d.validator_version, v_d.normalization_version, v_result, v_now);
        RETURN v_result;
    END IF;
    -- step 5b, binding (green v1r2; after fencing and the version check, before any write):
    -- every candidate names a member of the PINNED adapter set, and every accepted fact
    -- carries THIS document's identity - origin, text digest, environment and observation
    -- time - and exactly the pinned members; a payload of another document / version / claim
    -- is a contract refusal
    IF EXISTS (SELECT 1 FROM jsonb_array_elements(v_cands) AS c(value)
                WHERE NOT EXISTS (SELECT 1 FROM jsonb_array_elements(v_d.adapter_set) AS a(value)
                                   WHERE a.value ->> 'adapter_id' = c.value ->> 'adapter_id'
                                     AND a.value ->> 'adapter_version'
                                         = c.value ->> 'adapter_version')
                   OR (c.value -> 'is_fact' = 'true'::jsonb AND (
                          (c.value -> 'fact' ->> 'origin') IS DISTINCT FROM 'doc:' || (v_doc)::text
                       OR (c.value -> 'fact' ->> 'text_digest') IS DISTINCT FROM v_d.text_digest
                       OR (c.value -> 'fact' ->> 'environment') IS DISTINCT FROM v_d.environment
                       OR (c.value -> 'fact' ->> 'observed_at')
                          IS DISTINCT FROM {schema}.av_iso(v_d.observed_at)
                       OR (SELECT COALESCE(jsonb_agg(jsonb_build_object(
                                      'adapter_id', x.value ->> 'id',
                                      'adapter_version', x.value ->> 'version')
                                      ORDER BY x.value ->> 'id', x.value ->> 'version'),
                                  '[]'::jsonb)
                             FROM jsonb_array_elements(c.value -> 'fact' -> 'adapters') AS x)
                          IS DISTINCT FROM
                          (SELECT COALESCE(jsonb_agg(jsonb_build_object(
                                      'adapter_id', a.value ->> 'adapter_id',
                                      'adapter_version', a.value ->> 'adapter_version')
                                      ORDER BY a.value ->> 'adapter_id',
                                               a.value ->> 'adapter_version'), '[]'::jsonb)
                             FROM jsonb_array_elements(v_d.adapter_set) AS a)))) THEN
        """ + _MALFORMED + r"""
    END IF;
    -- step 6: enablement
    SELECT s.extraction_enabled INTO v_enabled FROM {schema}.m05_av_settings AS s;
    IF NOT COALESCE(v_enabled, true) THEN
        v_result := """ + _out(outcome="'DISABLED'", document_id="(v_doc)::text",
                                source_version="v_ver", claim_id="(v_claim)::text",
                                candidates_discarded="v_cands") + r""";
        UPDATE {schema}.m05_av_document_targets
           SET state = 'failed', reason = 'extraction_disabled'
         WHERE document_id = v_doc AND source_version = v_ver AND review_outcome IS NULL
           AND state IN ('pending', 'unknown', 'clarification', 'failed');
        UPDATE {schema}.m05_av_documents
           SET state = 'review_required', reason = 'extraction_disabled', lease_until = NULL,
               updated_at = v_now
         WHERE document_id = v_doc AND source_version = v_ver;
        PERFORM {schema}.av_doc_history(v_doc, v_ver, NULL, 'disabled_attempt', 'DISABLED',
            v_owner, NULL, v_claim, v_now);
        INSERT INTO {schema}.m05_av_extract_attempts (attempt_id, claim_id, document_id,
            source_version, outcome, adapter_set_digest, validator_version,
            normalization_version, result, at)
        VALUES (gen_random_uuid(), v_claim, v_doc, v_ver, 'disabled', v_d.adapter_set_digest,
                v_d.validator_version, v_d.normalization_version,
                v_result - 'candidates_discarded', v_now);
        RETURN v_result;
    END IF;
    -- step 7: commit
    SELECT x.revision, x.material, x.coverage_version INTO v_ctx FROM {schema}.m05_av_contexts AS x
     WHERE x.appointment_ref = v_d.appointment_ref ORDER BY x.revision DESC LIMIT 1;
    v_material := v_ctx.material;
    v_questions := {schema}.av_extract_questions(v_d.appointment_ref);
    SELECT a.patient_id INTO v_patient FROM {schema}.m05_el_appointments AS a
     WHERE a.appointment_ref = v_d.appointment_ref;
    FOR v_t IN SELECT t.* FROM {schema}.m05_av_document_targets AS t
                WHERE t.document_id = v_doc AND t.source_version = v_ver AND t.state = 'pending'
                ORDER BY t.question_key LOOP
        v_qkey := (v_t.question_key)::text;
        v_n_targets := v_n_targets + 1;
        SELECT q.value INTO v_q FROM jsonb_array_elements(v_questions) AS q(value)
         WHERE q.value ->> 'question_key' = v_qkey;
        IF v_q IS NULL THEN
            UPDATE {schema}.m05_av_document_targets
               SET state = 'superseded', reason = 'question_superseded'
             WHERE document_id = v_doc AND source_version = v_ver
               AND question_key = v_t.question_key;
            PERFORM {schema}.av_doc_history(v_doc, v_ver, v_qkey, 'superseded',
                'question_superseded', v_owner, NULL, v_claim, v_now);
            CONTINUE;
        END IF;
        SELECT c.value ->> 'question_outcome', c.value ->> 'question_reason'
          INTO v_outcome, v_reason
          FROM jsonb_array_elements(v_cands) AS c(value)
         WHERE c.value ->> 'question_key' = v_qkey LIMIT 1;
        IF v_outcome IS NULL THEN
            v_outcome := 'unknown';
            v_reason := 'abstained';
        END IF;
        v_seq := NULL;
        IF v_outcome = 'accepted' THEN
            SELECT c.value -> 'fact' INTO v_fact FROM jsonb_array_elements(v_cands) AS c(value)
             WHERE c.value ->> 'question_key' = v_qkey AND c.value -> 'is_fact' = 'true'::jsonb
             LIMIT 1;
            IF v_fact IS NULL OR jsonb_typeof(v_fact) <> 'object' THEN
                """ + _MALFORMED + r"""
            END IF;
            v_append := {schema}.av_append(v_d.appointment_ref, COALESCE(v_ctx.coverage_version, 1),
                v_qkey, v_q ->> 'type', COALESCE(v_q #>> '{scope,coverage_id}', ''),
                v_material ->> 'patient', 'doc:' || (v_doc)::text || ':' || v_qkey, v_ver,
                v_fact, v_ctx.revision, v_actor);
            IF (v_append ->> 'outcome') NOT IN ('appended', 'unchanged') THEN
                v_outcome := 'unknown';
                v_reason := 'conflicting_statements';
            ELSE
                v_seq := (v_append ->> 'sequence')::bigint;
                v_accepted := v_accepted || to_jsonb(v_qkey);
                v_evidence := v_evidence || to_jsonb(v_seq);
                v_n_acc := v_n_acc + 1;
            END IF;
        END IF;
        UPDATE {schema}.m05_av_document_targets
           SET state = v_outcome, reason = v_reason, evidence_seq = v_seq
         WHERE document_id = v_doc AND source_version = v_ver AND question_key = v_t.question_key;
        FOR v_c IN SELECT c.value FROM jsonb_array_elements(v_cands) AS c(value)
                    WHERE c.value ->> 'question_key' = v_qkey
                    ORDER BY (c.value ->> 'adapter_id'), (c.value ->> 'adapter_version'),
                             (c.value ->> 'item_ordinal')::integer LOOP
            INSERT INTO {schema}.m05_av_candidates (document_id, source_version, question_key,
                question_type, adapter_id, adapter_version, template_version, item_ordinal,
                output_kind, proposed, validation, outcome, reason, evidence_seq,
                untrusted_content_noted, claim_id, created_at)
            VALUES (v_doc, v_ver, v_qkey, v_q ->> 'type', v_c ->> 'adapter_id',
                v_c ->> 'adapter_version', v_c ->> 'template_version',
                (v_c ->> 'item_ordinal')::integer, v_c ->> 'output_kind', v_c -> 'proposed',
                v_c -> 'validation', v_c ->> 'outcome', v_c ->> 'reason',
                CASE WHEN v_c -> 'is_fact' = 'true'::jsonb THEN v_seq END,
                COALESCE((v_c ->> 'untrusted_content_noted')::boolean, false), v_claim, v_now)
            RETURNING candidate_id INTO v_cid;
            v_cids := v_cids || to_jsonb(v_cid);
            v_untrusted := v_untrusted OR COALESCE((v_c ->> 'untrusted_content_noted')::boolean,
                                                  false);
        END LOOP;
    END LOOP;
    SELECT c.generation INTO v_gen FROM {schema}.m05_av_current AS c
     WHERE c.appointment_ref = v_d.appointment_ref;
    UPDATE {schema}.m05_av_documents
       SET state = 'settled', reason = NULL, lease_until = NULL,
           generation_at_commit = COALESCE(v_gen, 0), updated_at = v_now
     WHERE document_id = v_doc AND source_version = v_ver;
    PERFORM {schema}.av_doc_refresh(v_doc, v_ver, v_now);
    SELECT a.revision INTO v_rev FROM {schema}.av_current_assessment(v_d.appointment_ref) AS a;
    PERFORM {schema}.av_doc_history(v_doc, v_ver, NULL, 'settled', 'committed', v_owner, v_rev,
        v_claim, v_now);
    v_event := jsonb_build_object(
        'event_id', (gen_random_uuid())::text, 'event_type', '__EVENT_EXTRACTION__',
        'dedupe_key', 'avext:' || replace((v_doc)::text, '-', '') || ':' || (v_ver)::text || ':'
                      || v_digest,
        'occurred_at', {schema}.av_iso(v_now),
        'patient_id', (v_patient)::text,
        'metadata', jsonb_build_object('document_id', (v_doc)::text, 'source_version', v_ver,
            'text_digest', v_d.text_digest, 'claim_id', (v_claim)::text, 'settle_digest', v_digest,
            'adapter_set_digest', v_d.adapter_set_digest, 'targets', v_n_targets,
            'accepted', v_n_acc, 'untrusted_content_noted', v_untrusted));
    v_result := """ + _out(outcome="'committed'", document_id="(v_doc)::text",
                            source_version="v_ver", claim_id="(v_claim)::text",
                            accepted="v_accepted", evidence="v_evidence", candidate_ids="v_cids",
                            generation_at_commit="COALESCE(v_gen, 0)", event="v_event",
                            settle_digest="v_digest") + r""";
    INSERT INTO {schema}.m05_av_extract_idempotency (document_id, source_version, claim_id,
        settle_digest, result, at)
    VALUES (v_doc, v_ver, v_claim, v_digest, (v_result - 'event')
            || jsonb_build_object('candidates', v_cands), v_now);
    INSERT INTO {schema}.m05_av_extract_attempts (attempt_id, claim_id, document_id, source_version,
        outcome, adapter_set_digest, validator_version, normalization_version, result, at)
    VALUES (gen_random_uuid(), v_claim, v_doc, v_ver, 'committed', v_d.adapter_set_digest,
            v_d.validator_version, v_d.normalization_version, v_result - 'event', v_now);
    PERFORM {schema}.av_audit('extraction_settled', v_actor, v_d.appointment_ref, NULL,
        v_ctx.revision, v_gen, jsonb_build_object('document_id', (v_doc)::text,
            'source_version', v_ver, 'settle_digest', v_digest, 'accepted', v_n_acc,
            'targets', v_n_targets));
    RETURN v_result;
""").replace("__EVENT_EXTRACTION__", EVENT_EXTRACTION)

# --- staff gateways: a RETURNED refusal before any read ------------------------------------------

_STAFF_DECLARE: Final = r"""
    v_now timestamptz;
    v_actor text;
    v_actor_id uuid;
"""


def _staff_body(keysets: tuple[tuple[str, ...], ...], declare: str, body: str) -> str:
    alternatives = " AND ".join(
        "v_keys IS DISTINCT FROM ARRAY[" + ", ".join(f"'{k}'" for k in sorted(
            ("attribution", "schema_version", *keys))) + "]::text[]"
        for keys in keysets)
    return ("\nDECLARE" + _DECLARE_COMMON + _STAFF_DECLARE + declare + "\nBEGIN" + _TENANT
            + f"\n    IF {alternatives} THEN\n        {_MALFORMED}\n    END IF;\n"
            + _ATTRIBUTION + r"""
    v_actor := v_attr ->> 'principal_id';
    v_actor_id := (v_actor)::uuid;
    v_now := clock_timestamp();
    IF (v_attr ->> 'principal_kind') <> 'actor'
       OR NOT {schema}.m01_staff_assignable(v_actor_id) THEN
        RETURN """ + _out(outcome="'FORBIDDEN'") + r""";
    END IF;
""" + body + "\nEND;\n")


# t213 documents read
_T213_BODY: Final = _staff_body(
    (("appointment_ref",), ("appointment_ref", "document_id"),
     ("appointment_ref", "document_id", "source_version")), r"""
    v_ref uuid;
    v_doc uuid;
    v_ver integer;
    v_docs jsonb;
""", _uuid_field("appointment_ref", "v_ref") + r"""
    IF p_command ? 'document_id' THEN
        """ + _uuid_field("document_id", "v_doc") + r"""
    END IF;
    IF p_command ? 'source_version' THEN
        """ + _int_field("source_version", "v_ver", 1, 999999) + r"""
    END IF;
    IF NOT EXISTS (SELECT 1 FROM {schema}.m05_el_appointments AS a WHERE a.appointment_ref = v_ref)
    THEN
        RETURN """ + _out(outcome="'NOT_FOUND'") + r""";
    END IF;
    IF v_doc IS NOT NULL AND NOT EXISTS (SELECT 1 FROM {schema}.m05_av_documents AS d
                                          WHERE d.document_id = v_doc
                                            AND d.appointment_ref = v_ref) THEN
        -- green v1r1: a UUID version nibble is a format, not ownership. Every document id
        -- that is not in the actor's tenant gets ONE uniform, non-disclosing outcome
        RETURN """ + _out(outcome="'NOT_FOUND'") + r""";
    END IF;
    SELECT COALESCE(jsonb_agg(jsonb_build_object(
               'document_id', (d.document_id)::text, 'source_version', d.source_version,
               'source_class', d.source_class, 'observed_at', {schema}.av_iso(d.observed_at),
               'received_at', {schema}.av_iso(d.received_at), 'provenance', d.provenance,
               'state', d.state, 'reason', d.reason, 'trace_id', d.trace_id, 'text', d.text,
               'targets', (SELECT COALESCE(jsonb_agg(jsonb_build_object(
                               'question_key', (t.question_key)::text,
                               'question_type', t.question_type, 'state', t.state,
                               'reason', t.reason, 'review_outcome', t.review_outcome,
                               'reviewed_by', t.reviewed_by,
                               'reviewed_at', {schema}.av_iso(t.reviewed_at),
                               'review_assessment_revision', t.review_assessment_revision)
                               ORDER BY t.question_key), '[]'::jsonb)
                             FROM {schema}.m05_av_document_targets AS t
                            WHERE t.document_id = d.document_id
                              AND t.source_version = d.source_version),
               'candidates', (SELECT COALESCE(jsonb_agg(jsonb_build_object(
                                  'candidate_id', c.candidate_id,
                                  'question_key', (c.question_key)::text,
                                  'adapter_id', c.adapter_id, 'adapter_version', c.adapter_version,
                                  'item_ordinal', c.item_ordinal, 'output_kind', c.output_kind,
                                  'proposed', c.proposed, 'validation', c.validation,
                                  'outcome', c.outcome, 'reason', c.reason,
                                  'evidence_seq', c.evidence_seq,
                                  'untrusted_content_noted', c.untrusted_content_noted)
                                  ORDER BY c.candidate_id), '[]'::jsonb)
                                FROM {schema}.m05_av_candidates AS c
                               WHERE c.document_id = d.document_id
                                 AND c.source_version = d.source_version))
               ORDER BY d.created_at, d.document_id, d.source_version), '[]'::jsonb)
      INTO v_docs
      FROM {schema}.m05_av_documents AS d
     WHERE d.appointment_ref = v_ref
       AND (v_doc IS NULL OR d.document_id = v_doc)
       AND (v_ver IS NULL OR d.source_version = v_ver);
    PERFORM {schema}.av_audit('documents_read', v_actor, v_ref, NULL, NULL, NULL,
        jsonb_build_object('document_id', (v_doc)::text, 'source_version', v_ver,
                           'count', jsonb_array_length(v_docs)));
    RETURN """ + _out(outcome="'ok'", documents="v_docs") + ";\n")

# t214 document review
_T214_BODY: Final = _staff_body(
    (("document_id", "source_version", "question_key", "outcome", "idempotency_key"),), r"""
    v_doc uuid;
    v_ver integer;
    v_key text;
    v_outcome text;
    v_idem text;
    v_prior jsonb;
    v_d record;
    v_t record;
    v_rev integer;
    v_result jsonb;
    v_n integer;
    v_dstate text;
""", _uuid_field("document_id", "v_doc") + _int_field("source_version", "v_ver", 1, 999999)
    + _text_field("outcome", "v_outcome", "'^[a-z_]{1,24}$'")
    + _text_field("idempotency_key", "v_idem", "'^[A-Za-z0-9._:-]{1,128}$'") + r"""
    IF jsonb_typeof(p_command -> 'question_key') = 'string' THEN
        v_key := p_command ->> 'question_key';
        IF v_key !~ '^[0-9a-f]{64}$' THEN
            """ + _MALFORMED + r"""
        END IF;
    ELSIF jsonb_typeof(p_command -> 'question_key') IS DISTINCT FROM 'null' THEN
        """ + _MALFORMED + r"""
    END IF;
    IF v_outcome NOT IN ('fact_recorded', 'no_fact', 'not_applicable') THEN
        RETURN """ + _out(outcome="'MALFORMED'", fields="'[\"outcome\"]'::jsonb") + r""";
    END IF;
    SELECT i.result INTO v_prior FROM {schema}.m05_av_document_review_idem AS i
     WHERE i.actor = v_actor AND i.idempotency_key = v_idem;
    IF FOUND THEN
        RETURN v_prior;
    END IF;
    SELECT d.* INTO v_d FROM {schema}.m05_av_documents AS d
     WHERE d.document_id = v_doc AND d.source_version = v_ver;
    IF NOT FOUND THEN
        RETURN """ + _out(outcome="'NOT_FOUND'") + r""";   -- uniform, non-disclosing (green v1r1)
    END IF;
    PERFORM 1 FROM {schema}.m05_el_appointments AS a
     WHERE a.appointment_ref = v_d.appointment_ref FOR UPDATE;
    SELECT a.revision INTO v_rev FROM {schema}.av_current_assessment(v_d.appointment_ref) AS a;
    IF v_key IS NULL THEN
        -- document-level closure: only a document with zero targets, only not_applicable
        SELECT count(*) INTO v_n FROM {schema}.m05_av_document_targets AS t
         WHERE t.document_id = v_doc AND t.source_version = v_ver;
        IF v_n > 0 OR v_outcome <> 'not_applicable' THEN
            RETURN """ + _out(outcome="'MALFORMED'", fields="'[\"question_key\"]'::jsonb") + r""";
        END IF;
        IF v_d.state NOT IN ('review_required') THEN
            RETURN """ + _out(outcome="'NOT_OPEN'") + r""";
        END IF;
        PERFORM {schema}.av_doc_history(v_doc, v_ver, NULL, 'review', v_outcome, v_actor, v_rev,
            NULL, v_now);
        UPDATE {schema}.m05_av_documents SET state = 'reviewed', updated_at = v_now
         WHERE document_id = v_doc AND source_version = v_ver;
        v_result := """ + _out(outcome="'ok'", document_id="(v_doc)::text", source_version="v_ver",
                                state="'reviewed'") + r""";
        INSERT INTO {schema}.m05_av_document_review_idem (actor, idempotency_key, result)
        VALUES (v_actor, v_idem, v_result);
        PERFORM {schema}.av_audit('document_reviewed', v_actor, v_d.appointment_ref, NULL, v_rev,
            NULL, jsonb_build_object('document_id', (v_doc)::text, 'source_version', v_ver,
                'outcome', v_outcome));
        RETURN v_result;
    END IF;
    SELECT t.* INTO v_t FROM {schema}.m05_av_document_targets AS t
     WHERE t.document_id = v_doc AND t.source_version = v_ver AND (t.question_key)::text = v_key;
    IF NOT FOUND THEN
        RETURN """ + _out(outcome="'NOT_FOUND'") + r""";
    END IF;
    IF v_t.review_outcome IS NOT NULL OR v_t.state IN ('accepted', 'pending') THEN
        RETURN """ + _out(outcome="'NOT_OPEN'") + r""";
    END IF;
    IF v_outcome = 'fact_recorded' AND NOT EXISTS (
            SELECT 1 FROM {schema}.m05_av_evidence AS e
             WHERE e.appointment_ref = v_d.appointment_ref AND (e.question_key)::text = v_key
               AND e.content ->> 'source_class' = 'staff'
               AND e.content #>> '{origin,reference}'
                   = 'doc:' || (v_doc)::text || ':' || (v_ver)::text
               AND e.context_revision = (SELECT max(x.revision) FROM {schema}.m05_av_contexts AS x
                                          WHERE x.appointment_ref = v_d.appointment_ref)) THEN
        v_result := """ + _out(outcome="'MALFORMED'", fields="'[\"reference\"]'::jsonb") + r""";
        PERFORM {schema}.av_audit('staff_refused', v_actor, v_d.appointment_ref, NULL, v_rev, NULL,
            jsonb_build_object('code', 'MALFORMED', 'action', 'document_review',
                'document_id', (v_doc)::text, 'fields', '["reference"]'::jsonb));
        RETURN v_result;
    END IF;
    UPDATE {schema}.m05_av_document_targets
       SET state = 'reviewed', review_outcome = v_outcome, reviewed_by = v_actor,
           reviewed_at = v_now, review_assessment_revision = v_rev
     WHERE document_id = v_doc AND source_version = v_ver AND question_key = v_t.question_key;
    PERFORM {schema}.av_doc_history(v_doc, v_ver, v_key, 'review', v_outcome, v_actor, v_rev,
        NULL, v_now);
    PERFORM {schema}.av_doc_refresh(v_doc, v_ver, v_now);
    SELECT d.state INTO v_dstate FROM {schema}.m05_av_documents AS d
     WHERE d.document_id = v_doc AND d.source_version = v_ver;
    v_result := """ + _out(outcome="'ok'", document_id="(v_doc)::text", source_version="v_ver",
                            question_key="v_key", review_outcome="v_outcome", state="v_dstate")
    + r""";
    INSERT INTO {schema}.m05_av_document_review_idem (actor, idempotency_key, result)
    VALUES (v_actor, v_idem, v_result);
    PERFORM {schema}.av_audit('document_reviewed', v_actor, v_d.appointment_ref, NULL, v_rev, NULL,
        jsonb_build_object('document_id', (v_doc)::text, 'source_version', v_ver,
            'question_key', v_key, 'outcome', v_outcome));
    RETURN v_result;
""")

# --- t215 test seams ----------------------------------------------------------------------------

T215_SQL: Final = r"""
-- t215:step:seams
-- `m05_av_test_extract_fault(text)`: arms an extractor fault ('crash_before_settle',
-- 'force_adapter_failure', 'force_timeout', 'pause_after_claim'); NULL clears. Owner only.
CREATE FUNCTION {schema}.m05_av_test_extract_fault(p_fault text) RETURNS void
    LANGUAGE sql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
UPDATE {schema}.m05_av_extract_test_hooks SET fault = p_fault
$body$;
GRANT EXECUTE ON FUNCTION {schema}.m05_av_test_extract_fault(text) TO haloflow_m05_owner;
"""

# --- registration ------------------------------------------------------------------------------

GATEWAYS: Final = (
    ("t210_m05_av_document_ingest", "m05_av_document_ingest", _T210_BODY),
    ("t211_m05_av_extract_claim", "m05_av_extract_claim", _T211_BODY),
    ("t212_m05_av_extract_settle", "m05_av_extract_settle", _T212_BODY),
    ("t213_m05_av_documents_read", "m05_av_documents_read", _T213_BODY),
    ("t214_m05_av_document_review", "m05_av_document_review", _T214_BODY),
)
SQL_UNITS: Final = (
    (MIGRATION_ID, T209_SQL),
    ("t215_m05_av_extract_test_seams", T215_SQL),
)
for _mid, _sql in SQL_UNITS:
    assert not re.search(r"__[A-Z_]+__", _sql), _mid
for _mid, _name, _body in GATEWAYS:
    assert not re.search(r"__[A-Z_]+__", _body), _mid

_ALL: Final[dict[str, str | UnitDefinition]] = {
    **dict(SQL_UNITS),
    **{mid: _definition(name, "volatile", body, RUNTIME_ROLE) for mid, name, body in GATEWAYS},
}
D3C2_TENANT_MIGRATIONS: Final[UnitDefinitions] = MappingProxyType(dict(sorted(_ALL.items())))
D3C2_INSTALLED_STATE_PROFILES: Final = MappingProxyType({
    mid: _profile(name, "volatile", RUNTIME_ROLE) for mid, name, _body in GATEWAYS})
assert len(D3C2_TENANT_MIGRATIONS) == D3C2_TARGET - BASELINE_TARGET
_ = W_AV

__all__ = ["D3C2_INSTALLED_STATE_PROFILES", "D3C2_TARGET", "D3C2_TENANT_MIGRATIONS",
           "D3C2_TEST_PROFILE_SQL", "DEFAULT_DEADLINE_S", "EVENT_EXTRACTION",
           "EXTRACTION_METADATA_KEYS", "T209_SQL", "T215_SQL"]
