"""Appointment verification D3c-3: simulated CGM eMDs import and documentation truth, per-tenant
migration units t216..t218. SYNTHETIC ONLY (composed behind `include_d3c3`, on D3c-2; target
218).

Governing: D3c-3 architecture v1 + v1r1 + v1r2 + the baseline-witness corrections, frozen with
the test packet (`codex_d3c3-test-freeze.md`); red accepted at d2d04db
(`codex_d3c3-red-v1r6-source-review.md`).

- t216 `m05_av_emr` (migrator SQL): the D3c-3 tables (declarations, declared fields, connector
  principal, identity, intake binding, staged orders, the processed-material ledger, the
  attempt log), the declaration load from `haloflow.m05.av_emr.DECLARATION`, the owner helpers
  (envelope validator mirroring `av_emr.validate_envelope`, dispatch through EXISTING gateways
  only, the attempt record), grants. No E1 / E2 / E5 / D1 table is created or altered.
- t217 `m05_av_emr_import` (WRITE, publish capability): the importer gateway (A2 / A3 / C1 and
  the witness corrections). The gateway's own writes are the five D3c-3 tables; every other
  effect goes through an existing path: `m05_directory_v4` (appointment_put),
  `m05_el_intake('put')` (insurance), `m05_av_services_put` (orders), `m05_av_context_sync` +
  `av_append` (evidence), the alert helper (version conflict).
- t218 `m05_av_emr_documentation` (SQL): the read-only derivation `av_documentation(p_ref)` over
  E5's own rows (`eligibility_doc_rules.selection_sql` verbatim), the live documentation list,
  and the helper replacements of `av_request` (carry), `av_staff_indicator` (live C3 overlay)
  and `av_staff_packet` (documentation / documentation_history) by renaming the D3c-2 bodies
  and wrapping them (the t201 / t203 / t209 precedent). Gateway bodies are unchanged.
"""

from __future__ import annotations

import json
import re
from types import MappingProxyType
from typing import Final

from haloflow.m01.provisioning.roles import RUNTIME_ROLE
from haloflow.m01.provisioning.units import UnitDefinition, UnitDefinitions
from haloflow.m05 import av_emr
from haloflow.m05.av_extract_units import D3C2_TARGET as BASELINE_TARGET
from haloflow.m05.eligibility_doc_rules import selection_sql
from haloflow.m05.eligibility_units import _MALFORMED
from haloflow.m05.eligibility_worker_units import _out
from haloflow.m05.intake_units import _ATTRIBUTION, _DECLARE_COMMON, _TENANT
from haloflow.m05.reminder_units import _definition, _profile

MIGRATION_ID: Final = "t216_m05_av_emr"
D3C3_TARGET: Final = 218
LEDGER_OUTCOMES: Final = av_emr.LEDGER_OUTCOMES
ATTEMPT_OUTCOMES: Final = (*av_emr.LEDGER_OUTCOMES, "replayed", *av_emr.REFUSAL_CODES)
DOC_STATES_ACTIVE: Final = ("queued", "reconciliation_pending", "failed")
DOC_STATES_TERMINAL: Final = ("confirmed", "staff_reported_manual_entry")


def _lit(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).replace("'", "''")


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


_FIELD_ROWS: Final = ",\n".join(
    f"    ({av_emr.DECLARATION_VERSION}, '{entity}', '{field}', "
    f"{'true' if spec['required'] else 'false'}, '{spec['kind']}', '{_lit(spec)}'::jsonb, {n})"
    for entity, ent in av_emr.DECLARATION["entities"].items()
    for n, (field, spec) in enumerate(ent["fields"].items(), start=1))

# --- the D3c-3 TEST profile -----------------------------------------------------------------------

#: D3c-3 activates nothing test-only: the connector principal is part of the synthetic
#: declaration load (t216) so the lifecycle upgrade 215 -> 218 is usable as installed.
D3C3_TEST_PROFILE_SQL: Final = "SELECT 1 FROM {schema}.m05_av_emr_declarations LIMIT 1;\n"

# --- t216 migrator --------------------------------------------------------------------------------

T216_SQL: Final = (r"""
-- t216:step:tables
CREATE TABLE {schema}.m05_av_emr_declarations (
    declaration_version integer PRIMARY KEY CHECK (declaration_version >= 1),
    digest char(64) NOT NULL,
    document jsonb NOT NULL CHECK (jsonb_typeof(document) = 'object'),
    loaded_at timestamptz NOT NULL
);
CREATE TABLE {schema}.m05_av_emr_fields (
    declaration_version integer NOT NULL
        REFERENCES {schema}.m05_av_emr_declarations (declaration_version),
    entity varchar(24) NOT NULL,
    field varchar(32) NOT NULL,
    required boolean NOT NULL,
    kind varchar(16) NOT NULL CHECK (kind IN ('text', 'enum', 'instant', 'date', 'boolean',
                                              'result')),
    spec jsonb NOT NULL CHECK (jsonb_typeof(spec) = 'object'),
    ordinal integer NOT NULL,
    PRIMARY KEY (declaration_version, entity, field)
);
CREATE TABLE {schema}.m05_av_emr_connectors (
    principal_id uuid PRIMARY KEY,
    connector varchar(32) NOT NULL
);
CREATE TABLE {schema}.m05_av_emr_identity (
    source_entity varchar(24) NOT NULL,
    source_id text NOT NULL CHECK (char_length(source_id) BETWEEN 1 AND 128),
    appointment_id text NOT NULL CHECK (char_length(appointment_id) BETWEEN 1 AND 128),
    created_at timestamptz NOT NULL,
    PRIMARY KEY (source_entity, source_id)
);
CREATE TABLE {schema}.m05_av_emr_intake (
    appointment_id text PRIMARY KEY CHECK (char_length(appointment_id) BETWEEN 1 AND 128),
    appointment_ref uuid,
    intake_version integer NOT NULL DEFAULT 0 CHECK (intake_version >= 0),
    coverage_version integer,
    coverage_id text,
    updated_at timestamptz NOT NULL
);
CREATE TABLE {schema}.m05_av_emr_orders (
    appointment_id text NOT NULL,
    order_id text NOT NULL CHECK (char_length(order_id) BETWEEN 1 AND 128),
    source_version integer NOT NULL CHECK (source_version >= 1),
    fields jsonb NOT NULL CHECK (jsonb_typeof(fields) = 'object'),
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (appointment_id, order_id)
);
CREATE TABLE {schema}.m05_av_emr_imports (
    import_id uuid PRIMARY KEY,
    source_entity varchar(24) NOT NULL,
    source_id text NOT NULL,
    source_version integer NOT NULL CHECK (source_version >= 1),
    appointment_id text NOT NULL,
    appointment_ref uuid,
    outcome varchar(24) NOT NULL CHECK (outcome IN (__LEDGER__)),
    detail jsonb NOT NULL CHECK (jsonb_typeof(detail) = 'object'),
    material_digest char(64) NOT NULL,
    trace_id text,
    received_at timestamptz NOT NULL,
    UNIQUE (source_entity, source_id, source_version)
);
CREATE TABLE {schema}.m05_av_emr_attempts (
    request_digest char(64) PRIMARY KEY,
    outcome varchar(24) NOT NULL CHECK (outcome IN (__ATTEMPTS__)),
    terminal boolean NOT NULL,
    attempt_count integer NOT NULL CHECK (attempt_count >= 1),
    import_id uuid,
    detail jsonb NOT NULL CHECK (jsonb_typeof(detail) = 'object'),
    trace_id text,
    received_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);

-- t216:step:declaration
INSERT INTO {schema}.m05_av_emr_declarations (declaration_version, digest, document, loaded_at)
VALUES (__DV__, '__DIGEST__', '__DOCUMENT__'::jsonb, clock_timestamp());
INSERT INTO {schema}.m05_av_emr_fields (declaration_version, entity, field, required, kind, spec,
    ordinal) VALUES
__FIELD_ROWS__;
INSERT INTO {schema}.m05_av_emr_connectors (principal_id, connector)
VALUES ('__PRINCIPAL__', '__CONNECTOR__');

-- t216:step:helpers
-- One declared field value (A1 kinds; mirrors av_emr._value_ok).
CREATE FUNCTION {schema}.av_emr_value_ok(p_spec jsonb, p_v jsonb) RETURNS boolean
    LANGUAGE plpgsql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_t text := jsonb_typeof(p_v);
    v_k text := p_spec ->> 'kind';
BEGIN
    IF p_v IS NULL OR v_t = 'null' THEN
        RETURN COALESCE((p_spec ->> 'nullable')::boolean, false);
    END IF;
    IF v_k = 'boolean' THEN
        RETURN v_t = 'boolean';
    END IF;
    IF v_t <> 'string' THEN
        RETURN false;
    END IF;
    IF v_k = 'text' THEN
        RETURN char_length(p_v #>> '{}') BETWEEN 1 AND (p_spec ->> 'max_length')::integer;
    ELSIF v_k = 'enum' THEN
        RETURN (p_spec -> 'enum') @> jsonb_build_array(p_v #>> '{}');
    ELSIF v_k = 'instant' THEN
        RETURN (p_v #>> '{}') ~ '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z$';
    ELSIF v_k = 'date' THEN
        RETURN (p_v #>> '{}') ~ '^\d{4}-\d{2}-\d{2}$';
    END IF;
    RETURN false;
END;
$body$;
-- The fixed MALFORMED refusal (C2: a constant pointer, never a value).
CREATE FUNCTION {schema}.av_emr_malformed(p_path text) RETURNS jsonb
    LANGUAGE sql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT jsonb_build_object('code', 'MALFORMED', 'detail', jsonb_build_object('path', p_path))
$body$;
CREATE FUNCTION {schema}.av_emr_is_int(p_v jsonb) RETURNS boolean
    LANGUAGE sql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT COALESCE(jsonb_typeof(p_v) = 'number' AND (p_v #>> '{}') ~ '^[0-9]{1,9}$', false)
$body$;
CREATE FUNCTION {schema}.av_emr_text_ok(p_v jsonb, p_max integer) RETURNS boolean
    LANGUAGE sql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT COALESCE(jsonb_typeof(p_v) = 'string' AND char_length(p_v #>> '{}') BETWEEN 1 AND p_max,
                false)
$body$;
-- The envelope validator (A1 / A3 step 1, the typed result of step 6): NULL when acceptable,
-- else {code, detail} with a FIXED detail shape (C2: constant pointers only). The order is
-- the order of `haloflow.m05.av_emr.validate_envelope`.
CREATE FUNCTION {schema}.av_emr_validate(p_env jsonb) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_dv integer;
    v_n integer;
    v_src jsonb;
    v_entity text;
    v_fields jsonb;
    v_prov jsonb;
    v_k text;
    v_f record;
    v_when jsonb;
    v_never jsonb;
    v_needed boolean;
    v_res jsonb;
    v_status text;
    v_qt text;
BEGIN
    IF jsonb_typeof(p_env) IS DISTINCT FROM 'object' THEN
        RETURN {schema}.av_emr_malformed('/');
    END IF;
    SELECT max(d.declaration_version) INTO v_dv FROM {schema}.m05_av_emr_declarations AS d;
    -- every predicate below rejects NULL (`IS NOT TRUE`), never `NOT` (GREEN v1 F2)
    IF {schema}.av_emr_is_int(p_env -> 'declaration_version') IS NOT TRUE THEN
        RETURN {schema}.av_emr_malformed('/declaration_version');
    END IF;
    IF (p_env ->> 'declaration_version')::integer <> v_dv THEN
        RETURN jsonb_build_object('code', 'DECLARATION_VERSION',
                                  'detail', jsonb_build_object('installed', v_dv));
    END IF;
    SELECT count(*) INTO v_n FROM jsonb_object_keys(p_env) AS k(key)
     WHERE k.key NOT IN (__TOP__);
    IF v_n > 0 THEN
        RETURN jsonb_build_object('code', 'UNDECLARED_FIELD', 'detail',
                                  jsonb_build_object('path', '/<undeclared>', 'count', v_n));
    END IF;
    v_src := p_env -> 'source';
    IF jsonb_typeof(v_src) = 'object' AND jsonb_typeof(v_src -> 'entity') = 'string' THEN
        v_entity := v_src ->> 'entity';
    END IF;
    v_fields := p_env -> 'fields';
    IF jsonb_typeof(v_fields) = 'object' AND v_entity IN (__ENTITIES__) THEN
        SELECT count(*) INTO v_n FROM jsonb_object_keys(v_fields) AS k(key)
         WHERE NOT EXISTS (SELECT 1 FROM {schema}.m05_av_emr_fields AS f
                            WHERE f.declaration_version = v_dv AND f.entity = v_entity
                              AND f.field = k.key);
        IF v_n > 0 THEN
            RETURN jsonb_build_object('code', 'UNDECLARED_FIELD', 'detail',
                                      jsonb_build_object('path', '/fields/<undeclared>',
                                                         'count', v_n));
        END IF;
    END IF;
    FOREACH v_k IN ARRAY ARRAY[__TOP__] LOOP
        IF NOT (p_env ? v_k) THEN
            RETURN {schema}.av_emr_malformed('/' || v_k);
        END IF;
    END LOOP;
    IF (p_env -> 'schema') IS DISTINCT FROM to_jsonb('__SCHEMA_ID__'::text) THEN
        RETURN {schema}.av_emr_malformed('/schema');
    END IF;
    IF jsonb_typeof(p_env -> 'trace_id') IS DISTINCT FROM 'string'
       OR (p_env ->> 'trace_id') !~ '^[A-Za-z0-9_-]{1,64}$' THEN
        RETURN {schema}.av_emr_malformed('/trace_id');
    END IF;
    IF jsonb_typeof(v_src) IS DISTINCT FROM 'object' THEN
        RETURN {schema}.av_emr_malformed('/source');
    END IF;
    SELECT count(*) INTO v_n FROM jsonb_object_keys(v_src) AS k(key)
     WHERE k.key NOT IN ('entity', 'source_id', 'source_version');
    IF v_n > 0 THEN
        RETURN jsonb_build_object('code', 'UNDECLARED_FIELD', 'detail',
                                  jsonb_build_object('path', '/<undeclared>', 'count', v_n));
    END IF;
    IF v_entity IS NULL OR v_entity NOT IN (__ENTITIES__) THEN
        RETURN {schema}.av_emr_malformed('/source/entity');
    END IF;
    IF NOT (v_src ? 'source_id')
       OR {schema}.av_emr_text_ok(v_src -> 'source_id', 128) IS NOT TRUE THEN
        RETURN {schema}.av_emr_malformed('/source/source_id');
    END IF;
    IF NOT (v_src ? 'source_version')
       OR {schema}.av_emr_is_int(v_src -> 'source_version') IS NOT TRUE
       OR (v_src ->> 'source_version')::integer < 1 THEN
        RETURN {schema}.av_emr_malformed('/source/source_version');
    END IF;
    IF {schema}.av_emr_text_ok(p_env -> 'appointment_id', 128) IS NOT TRUE THEN
        RETURN {schema}.av_emr_malformed('/appointment_id');
    END IF;
    v_prov := p_env -> 'provenance';
    IF jsonb_typeof(v_prov) IS DISTINCT FROM 'object' THEN
        RETURN {schema}.av_emr_malformed('/provenance');
    END IF;
    SELECT count(*) INTO v_n FROM jsonb_object_keys(v_prov) AS k(key)
     WHERE k.key NOT IN ('author', 'marker');
    IF v_n > 0 THEN
        RETURN jsonb_build_object('code', 'UNDECLARED_FIELD', 'detail',
                                  jsonb_build_object('path', '/<undeclared>', 'count', v_n));
    END IF;
    IF jsonb_typeof(v_prov -> 'author') IS DISTINCT FROM 'string'
       OR (v_prov ->> 'author') NOT IN ('emr', 'haloflow') THEN
        RETURN {schema}.av_emr_malformed('/provenance/author');
    END IF;
    IF NOT (v_prov ? 'marker') OR (jsonb_typeof(v_prov -> 'marker') = 'null'
                                   OR {schema}.av_emr_text_ok(v_prov -> 'marker', 64)) IS NOT TRUE
    THEN
        RETURN {schema}.av_emr_malformed('/provenance/marker');
    END IF;
    IF jsonb_typeof(p_env -> 'observed_at') IS DISTINCT FROM 'string'
       OR (p_env ->> 'observed_at') !~ '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z$' THEN
        RETURN {schema}.av_emr_malformed('/observed_at');
    END IF;
    IF jsonb_typeof(v_fields) IS DISTINCT FROM 'object' THEN
        RETURN {schema}.av_emr_malformed('/fields');
    END IF;
    FOR v_f IN SELECT f.field, f.required, f.kind, f.spec FROM {schema}.m05_av_emr_fields AS f
                WHERE f.declaration_version = v_dv AND f.entity = v_entity
                ORDER BY f.ordinal LOOP
        v_when := v_f.spec -> 'required_when';
        v_never := v_f.spec -> 'forbidden_when';
        IF v_never IS NOT NULL
           AND (v_fields -> (v_never ->> 'field')) = (v_never -> 'equals') THEN
            IF v_fields ? v_f.field THEN
                RETURN {schema}.av_emr_malformed('/fields/' || v_f.field);
            END IF;
            CONTINUE;
        END IF;
        v_needed := v_f.required OR (v_when IS NOT NULL
                                     AND (v_fields -> (v_when ->> 'field')) = (v_when -> 'equals'));
        IF NOT (v_fields ? v_f.field) THEN
            IF v_needed THEN
                RETURN {schema}.av_emr_malformed('/fields/' || v_f.field);
            END IF;
            CONTINUE;
        END IF;
        IF v_f.kind = 'result' THEN
            v_res := v_fields -> v_f.field;
            v_qt := v_fields ->> 'question_type';
            IF jsonb_typeof(v_res) IS DISTINCT FROM 'object'
               OR EXISTS (SELECT 1 FROM jsonb_object_keys(v_res) AS k(key)
                           WHERE k.key NOT IN ('status', 'finding')) THEN
                RETURN {schema}.av_emr_malformed('/fields/result');
            END IF;
            IF jsonb_typeof(v_res -> 'status') IS DISTINCT FROM 'string'
               OR (v_res ->> 'status') NOT IN (__STATUSES__) THEN
                RETURN {schema}.av_emr_malformed('/fields/result/status');
            END IF;
            v_status := v_res ->> 'status';
            IF v_status = 'available' THEN
                IF jsonb_typeof(v_res -> 'finding') IS DISTINCT FROM 'string'
                   OR NOT COALESCE((SELECT d.document #> ARRAY['result', 'findings', v_qt]
                                      FROM {schema}.m05_av_emr_declarations AS d
                                     WHERE d.declaration_version = v_dv)
                                   @> jsonb_build_array(v_res ->> 'finding'), false) THEN
                    RETURN {schema}.av_emr_malformed('/fields/result/finding');
                END IF;
            ELSIF v_res ? 'finding' THEN
                RETURN {schema}.av_emr_malformed('/fields/result/finding');
            END IF;
            CONTINUE;
        END IF;
        IF jsonb_typeof(v_fields -> v_f.field) = 'null' AND v_needed AND v_when IS NOT NULL THEN
            RETURN {schema}.av_emr_malformed('/fields/' || v_f.field);
        END IF;
        IF {schema}.av_emr_value_ok(v_f.spec, v_fields -> v_f.field) IS NOT TRUE THEN
            RETURN {schema}.av_emr_malformed('/fields/' || v_f.field);
        END IF;
    END LOOP;
    IF v_entity = 'appointment'
       AND (v_fields -> 'appointment_id') IS DISTINCT FROM (p_env -> 'appointment_id') THEN
        RETURN {schema}.av_emr_malformed('/fields/appointment_id');
    END IF;
    RETURN NULL;
END;
$body$;
-- The appointment ref the importer mints (A2): deterministic per tenant and EMR id.
CREATE FUNCTION {schema}.av_emr_ref(p_tenant text, p_appointment_id text) RETURNS uuid
    LANGUAGE sql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT {schema}.av_uuid_det({schema}.av_canon(jsonb_build_array(p_tenant, 'appointment',
                                                                  p_appointment_id)))
$body$;
-- The attribution under which the importer reaches an existing typed gateway: the workload
-- registered for that gateway's role, the caller's execution identity (decision 2 of the green
-- progress note). NULL when no such workload is registered.
CREATE FUNCTION {schema}.av_emr_workload(p_attr jsonb, p_role text) RETURNS jsonb
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT jsonb_build_object('principal_kind', 'workload', 'principal_id', (w.workload_id)::text,
       'auth_method', p_attr ->> 'auth_method', 'execution_id', p_attr ->> 'execution_id',
       'request_id', p_attr -> 'request_id', 'purpose_code', p_attr ->> 'purpose_code')
  FROM {schema}.m05_intake_workloads AS w WHERE w.workload_role = p_role
$body$;
-- The version-conflict alert (mirrors av_append's lineage_conflict alert).
CREATE FUNCTION {schema}.av_emr_alert(p_code text, p_ref uuid, p_detail jsonb) RETURNS void
    LANGUAGE sql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
INSERT INTO {schema}.m05_av_alerts (code, appointment_ref, detail, created_at)
VALUES (p_code, p_ref, p_detail, clock_timestamp())
$body$;
-- One t171 services[] element from a staged order (the D3c-1 R6 code shape).
CREATE FUNCTION {schema}.av_emr_service(p_fields jsonb) RETURNS jsonb
    LANGUAGE sql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT jsonb_build_object('service_id', p_fields -> 'service_id', 'category',
       p_fields -> 'category', 'confirmed', p_fields -> 'confirmed', 'codes',
       CASE WHEN p_fields ? 'procedure_code'
            THEN jsonb_build_array(jsonb_build_object('code', p_fields -> 'procedure_code',
                                                      'confirmed', p_fields -> 'confirmed'))
            ELSE '[]'::jsonb END)
$body$;
-- Record one attempt and return the public response (refusals and transients live ONLY here;
-- a transient attempt is re-evaluated in full on resubmission and its row updated).
CREATE FUNCTION {schema}.av_emr_attempt(p_req text, p_outcome text, p_import uuid,
                                        p_detail jsonb, p_trace text) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_now timestamptz := clock_timestamp();
    v_detail jsonb := COALESCE(p_detail, '{}'::jsonb);
    v_out jsonb;
BEGIN
    INSERT INTO {schema}.m05_av_emr_attempts AS a (request_digest, outcome, terminal,
        attempt_count, import_id, detail, trace_id, received_at, updated_at)
    VALUES (p_req, p_outcome, p_outcome NOT IN (__TRANSIENT__), 1, p_import, v_detail,
            p_trace, v_now, v_now)
    ON CONFLICT (request_digest) DO UPDATE
       SET outcome = EXCLUDED.outcome, terminal = EXCLUDED.terminal,
           attempt_count = a.attempt_count + 1, import_id = EXCLUDED.import_id,
           detail = EXCLUDED.detail, updated_at = EXCLUDED.updated_at;
    v_out := jsonb_build_object('schema_version', 1, 'outcome', p_outcome);
    IF p_import IS NOT NULL THEN
        v_out := v_out || jsonb_build_object('import_id', (p_import)::text);
    END IF;
    IF v_detail <> '{}'::jsonb THEN
        v_out := v_out || jsonb_build_object('detail', v_detail);
    END IF;
    RETURN v_out;
END;
$body$;

-- t216:step:grants
REVOKE ALL ON {schema}.m05_av_emr_declarations, {schema}.m05_av_emr_fields,
    {schema}.m05_av_emr_connectors, {schema}.m05_av_emr_identity, {schema}.m05_av_emr_intake,
    {schema}.m05_av_emr_orders, {schema}.m05_av_emr_imports, {schema}.m05_av_emr_attempts
    FROM haloflow_runtime;
GRANT SELECT ON {schema}.m05_av_emr_declarations, {schema}.m05_av_emr_fields,
    {schema}.m05_av_emr_connectors TO haloflow_m05_owner;
GRANT SELECT, INSERT, UPDATE, DELETE ON {schema}.m05_av_emr_identity,
    {schema}.m05_av_emr_intake, {schema}.m05_av_emr_orders TO haloflow_m05_owner;
GRANT SELECT, INSERT, UPDATE ON {schema}.m05_av_emr_imports, {schema}.m05_av_emr_attempts
    TO haloflow_m05_owner;
REVOKE ALL ON FUNCTION {schema}.av_emr_malformed(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION {schema}.av_emr_malformed(text) TO haloflow_m05_owner;
REVOKE ALL ON FUNCTION {schema}.av_emr_value_ok(jsonb, jsonb), {schema}.av_emr_is_int(jsonb),
    {schema}.av_emr_text_ok(jsonb, integer), {schema}.av_emr_validate(jsonb),
    {schema}.av_emr_ref(text, text), {schema}.av_emr_workload(jsonb, text),
    {schema}.av_emr_alert(text, uuid, jsonb), {schema}.av_emr_service(jsonb),
    {schema}.av_emr_attempt(text, text, uuid, jsonb, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION {schema}.av_emr_value_ok(jsonb, jsonb), {schema}.av_emr_is_int(jsonb),
    {schema}.av_emr_text_ok(jsonb, integer), {schema}.av_emr_validate(jsonb),
    {schema}.av_emr_ref(text, text), {schema}.av_emr_workload(jsonb, text),
    {schema}.av_emr_alert(text, uuid, jsonb), {schema}.av_emr_service(jsonb),
    {schema}.av_emr_attempt(text, text, uuid, jsonb, text) TO haloflow_m05_owner;
""").replace("__LEDGER__", _in(LEDGER_OUTCOMES)).replace("__ATTEMPTS__", _in(ATTEMPT_OUTCOMES)) \
    .replace("__DV__", str(av_emr.DECLARATION_VERSION)) \
    .replace("__DIGEST__", av_emr.declaration_digest()) \
    .replace("__DOCUMENT__", _lit(av_emr.DECLARATION)).replace("__FIELD_ROWS__", _FIELD_ROWS) \
    .replace("__PRINCIPAL__", av_emr.CONNECTOR_PRINCIPAL) \
    .replace("__CONNECTOR__", av_emr.CONNECTOR) \
    .replace("__TOP__", _in(("schema", "declaration_version", "trace_id", "source",
                              "appointment_id", "provenance", "observed_at", "fields"))) \
    .replace("__ENTITIES__", _in(av_emr.ENTITIES)) \
    .replace("__SCHEMA_ID__", av_emr.SCHEMA_ID) \
    .replace("__STATUSES__", _in(av_emr.RESULT_STATUSES)) \
    .replace("__TRANSIENT__", _in(av_emr.TRANSIENT))

# --- t217 the importer gateway --------------------------------------------------------------------

_REFUSE: Final = ("RETURN {schema}.av_emr_attempt(v_req, {code}, NULL, {detail}, v_trace);")


def _refuse(code: str, detail: str = "NULL") -> str:
    """Release a claimed identity (refusals reserve nothing), then record and return."""
    return ("IF v_claimed THEN\n            DELETE FROM {schema}.m05_av_emr_identity"
            " WHERE source_entity = v_entity AND source_id = v_sid;\n        END IF;\n        "
            + _REFUSE.replace("{code}", code).replace("{detail}", detail))


_T217_BODY: Final = ("\nDECLARE" + _DECLARE_COMMON + r"""
    v_now timestamptz;
    v_tenant text;
    v_env jsonb;
    v_req text;
    v_trace text;
    v_bad jsonb;
    v_att record;
    v_entity text;
    v_sid text;
    v_ver integer;
    v_aid text;
    v_fields jsonb;
    v_material text;
    v_import uuid;
    v_ref uuid;
    v_exists boolean;
    v_bound text;
    v_claimed boolean := false;
    v_led record;
    v_max integer;
    v_in record;
    v_k record;
    v_c record;
    v_wattr jsonb;
    v_cmd jsonb;
    v_got jsonb;
    v_detail jsonb;
    v_outcome text;
    v_released jsonb := '[]'::jsonb;
    v_iv integer;
    v_services jsonb;
    v_qt text;
    v_ctx jsonb;
    v_scope jsonb;
    v_key text;
    v_q jsonb;
    v_n integer;
    v_content jsonb;
    v_status text;
    v_refused text;
BEGIN""" + _TENANT + r"""
    IF v_keys IS DISTINCT FROM ARRAY['attribution', 'envelope', 'idempotency_key',
                                     'schema_version']::text[]
       OR jsonb_typeof(p_command -> 'idempotency_key') IS DISTINCT FROM 'string'
       OR char_length(p_command ->> 'idempotency_key') NOT BETWEEN 1 AND 128 THEN
        """ + _MALFORMED + r"""
    END IF;
""" + _ATTRIBUTION + r"""
    -- authorization before any read or audit (G05): the registered connector principal only
    IF (v_attr ->> 'principal_kind') <> 'actor'
       OR NOT EXISTS (SELECT 1 FROM {schema}.m05_av_emr_connectors AS c
                       WHERE c.principal_id = (v_attr ->> 'principal_id')::uuid) THEN
        RETURN """ + _out(outcome="'FORBIDDEN'") + r""";
    END IF;
    v_now := clock_timestamp();
    v_tenant := v_setting;
    v_env := p_command -> 'envelope';
    v_req := {schema}.av_digest(v_env);
    -- identical requests serialize: the second sees the first's terminal attempt (I01c (i))
    PERFORM pg_advisory_xact_lock(hashtextextended('m05_av_emr:req:' || v_req, 0));
    IF jsonb_typeof(v_env -> 'trace_id') = 'string'
       AND (v_env ->> 'trace_id') ~ '^[A-Za-z0-9_-]{1,64}$' THEN
        v_trace := v_env ->> 'trace_id';
    END IF;
    -- 1. shape (A1; C2 fixed details)
    v_bad := {schema}.av_emr_validate(v_env);
    IF v_bad IS NOT NULL THEN
        RETURN {schema}.av_emr_attempt(v_req, v_bad ->> 'code', NULL, v_bad -> 'detail', v_trace);
    END IF;
    v_entity := v_env #>> '{source,entity}';
    v_sid := v_env #>> '{source,source_id}';
    v_ver := (v_env #>> '{source,source_version}')::integer;
    v_aid := v_env ->> 'appointment_id';
    v_fields := v_env -> 'fields';
    v_ref := {schema}.av_emr_ref(v_tenant, v_aid);
    v_import := {schema}.av_uuid_det({schema}.av_canon(jsonb_build_array(v_tenant, v_entity,
                                                                           v_sid, v_ver)));
    v_material := {schema}.av_digest(jsonb_build_object('entity', v_entity, 'source_id', v_sid,
        'source_version', v_ver, 'appointment_id', v_aid, 'provenance', v_env -> 'provenance',
        'observed_at', v_env -> 'observed_at', 'fields', v_fields - 'source_note'));
    -- 2. ownership: lookup paths need the E1 row of THIS schema; the response is identical for
    -- a foreign, a nonexistent and an unenrolled appointment id (C1, witness ruling 2)
    v_exists := EXISTS (SELECT 1 FROM {schema}.m05_el_appointments AS a
                         WHERE a.appointment_ref = v_ref);
    IF v_entity IN ('insurance', 'eligibility_evidence') AND NOT v_exists THEN
        RETURN {schema}.av_emr_attempt(v_req, 'DEPENDENCY_MISSING', NULL,
                                       jsonb_build_object('dependency', 'appointment'), v_trace);
    END IF;
    -- identity binding (witness ruling 2): the inserted-or-existing row decides
    SELECT i.appointment_id INTO v_bound FROM {schema}.m05_av_emr_identity AS i
     WHERE i.source_entity = v_entity AND i.source_id = v_sid;
    IF NOT FOUND THEN
        INSERT INTO {schema}.m05_av_emr_identity (source_entity, source_id, appointment_id,
            created_at)
        VALUES (v_entity, v_sid, v_aid, v_now) ON CONFLICT DO NOTHING;
        IF FOUND THEN
            v_claimed := true;
            v_bound := v_aid;
        ELSE
            SELECT i.appointment_id INTO v_bound FROM {schema}.m05_av_emr_identity AS i
             WHERE i.source_entity = v_entity AND i.source_id = v_sid;
        END IF;
    END IF;
    IF v_bound IS DISTINCT FROM v_aid THEN
        """ + _refuse("'IDENTITY_REBOUND'") + r"""
    END IF;
    -- 3. replay (only after ownership): a terminal attempt returns its recorded result
    SELECT a.* INTO v_att FROM {schema}.m05_av_emr_attempts AS a WHERE a.request_digest = v_req;
    IF FOUND AND v_att.terminal THEN
        IF v_att.outcome IN (__LEDGER__) OR v_att.outcome = 'replayed' THEN
            RETURN {schema}.av_emr_attempt(v_req, 'replayed', v_att.import_id, NULL, v_trace);
        END IF;
        -- a replayed refusal reserves nothing either: release an identity this call claimed
        -- (GREEN v1 F3)
        """ + _refuse("v_att.outcome", "v_att.detail") + r"""
    END IF;
    -- every effect on one appointment serializes on its key (A2 / C1)
    PERFORM pg_advisory_xact_lock(hashtextextended('m05_av_emr:appt:' || v_tenant || ':'
                                                   || (v_ref)::text, 0));
    -- then, for every entity EXCEPT appointment, the SHARED E1 key-row lock (the _LOCK_KEY
    -- protocol of t155/E2/staff; av_append's precondition), held to commit through every
    -- coverage/context/evidence read, the append and the ledger write. Lock order: request
    -- advisory, appointment advisory, E1 row. Every E1 read below happens under it, so the
    -- coverage binding is (re)validated after the wait (GREEN v1 F1).
    -- An appointment envelope takes NO shared business-row lock here: it dispatches through
    -- m05_directory_v4, whose order is contact_state rows (sorted) -> m05_appointments row ->
    -- E1 row (m05_el_intake put). Locking E1 first would invert that order against an ordinary
    -- directory put on the same appointment (deadlock; GREEN v1r1 R1). The appointment path
    -- t171 release takes E1 through _LOCK_KEY after the directory already holds it.
    IF v_entity <> 'appointment' THEN
        PERFORM 1 FROM {schema}.m05_el_appointments AS a WHERE a.appointment_ref = v_ref
           FOR UPDATE;
        v_exists := FOUND;
    ELSE
        -- re-read existence AFTER importer serialization (identity and appointment advisory
        -- waits): an importer enrolment (+ insurance) committed while this call waited must be
        -- seen, or the first-put pending coverage would replace it (GREEN v1r2 review R1). The
        -- read takes no lock; a concurrent non-importer enrolment is caught after dispatch.
        v_exists := EXISTS (SELECT 1 FROM {schema}.m05_el_appointments AS a
                             WHERE a.appointment_ref = v_ref);
    END IF;
    -- 4. version
    SELECT l.import_id, l.material_digest INTO v_led FROM {schema}.m05_av_emr_imports AS l
     WHERE l.source_entity = v_entity AND l.source_id = v_sid AND l.source_version = v_ver;
    IF FOUND THEN
        IF v_led.material_digest = v_material THEN
            RETURN {schema}.av_emr_attempt(v_req, 'replayed', v_led.import_id, NULL, v_trace);
        END IF;
        PERFORM {schema}.av_emr_alert('emr_version_conflict', v_ref, jsonb_build_object(
            'source_entity', v_entity, 'source_version', v_ver, 'kept', v_led.material_digest,
            'refused', v_material));
        """ + _refuse("'VERSION_CONFLICT'") + r"""
    END IF;
    SELECT max(l.source_version) INTO v_max FROM {schema}.m05_av_emr_imports AS l
     WHERE l.source_entity = v_entity AND l.source_id = v_sid;
    IF v_max IS NOT NULL AND v_ver < v_max THEN
        INSERT INTO {schema}.m05_av_emr_imports (import_id, source_entity, source_id,
            source_version, appointment_id, appointment_ref, outcome, detail, material_digest,
            trace_id, received_at)
        VALUES (v_import, v_entity, v_sid, v_ver, v_aid, CASE WHEN v_exists THEN v_ref END,
            'superseded_on_arrival', '{}'::jsonb, v_material, v_trace, v_now);
        RETURN {schema}.av_emr_attempt(v_req, 'superseded_on_arrival', v_import, NULL, v_trace);
    END IF;
    SELECT i.* INTO v_in FROM {schema}.m05_av_emr_intake AS i WHERE i.appointment_id = v_aid;
    -- coverage binding of evidence (witness ruling 1)
    IF v_entity = 'eligibility_evidence' THEN
        IF v_in.coverage_id IS DISTINCT FROM (v_fields ->> 'coverage_id') THEN
            """ + _refuse("'COVERAGE_UNKNOWN'", "jsonb_build_object('reason', 'coverage_id')") \
    + r"""
        END IF;
        SELECT a.coverage_version, a.coverage_state INTO v_k FROM {schema}.m05_el_appointments AS a
         WHERE a.appointment_ref = v_ref;
        IF v_k.coverage_version IS DISTINCT FROM v_in.coverage_version
           OR v_k.coverage_state <> 'present' THEN
            """ + _refuse("'COVERAGE_UNKNOWN'",
                          "jsonb_build_object('reason', 'coverage_replaced')") + r"""
        END IF;
    END IF;
    -- 5. own-note suppression reads provenance ONLY (never text)
    IF v_env #>> '{provenance,author}' = 'haloflow'
       AND v_env #>> '{provenance,marker}' = '__MARKER__' THEN
        v_outcome := 'applied';
        v_detail := jsonb_build_object('own_note', true);
    -- 6. dispatch through existing paths only
    ELSIF v_entity = 'appointment' THEN
        v_wattr := {schema}.av_emr_workload(v_attr, 'directory');
        IF v_wattr IS NULL THEN
            """ + _refuse("'DISPATCH_REFUSED'",
                          "jsonb_build_object('reason', 'directory_unavailable')") + r"""
        END IF;
        v_cmd := jsonb_build_object('schema_version', 1, 'op', 'appointment_put',
            'appointment_ref', (v_ref)::text,
            'patient_id', CASE WHEN (v_fields ->> 'patient_ref') ~ c_uuid
                               THEN v_fields ->> 'patient_ref'
                               ELSE ({schema}.av_uuid_det({schema}.av_canon(jsonb_build_array(
                                        v_tenant, 'patient', v_fields ->> 'patient_ref'))))::text
                          END,
            'start_at', v_fields -> 'start_at', 'status', v_fields -> 'status',
            'first_name', v_fields -> 'patient_first_name',
            'confirmation', v_fields -> 'confirmation',
            'department_tz', v_fields -> 'department_tz',
            'source_status', v_fields -> 'source_status',
            'provider_ref', v_fields -> 'provider_ref',
            'department_ref', v_fields -> 'department_ref', 'attribution', v_wattr);
        IF NOT v_exists THEN
            -- the first put enrols with explicit pending coverage (witness W1a/W1b); later puts
            -- omit coverage so E1 preserves its current version (W1d)
            v_cmd := v_cmd || jsonb_build_object('coverage',
                                                 jsonb_build_object('state', 'pending'));
        END IF;
        -- Protected initialization (GREEN v1r2 review R1): the unlocked existence read can be
        -- stale against an enrolment committed by any writer (an ordinary directory put) before
        -- the directory takes its own locks. Inside the directory's lock order (contact_state ->
        -- m05_appointments -> E1), E1 decides fresh-vs-existing under its row lock: a fresh
        -- enrolment is coverage version 1, while a pending block over an existing row is a new
        -- version >= 2 (or leaves a version >= 2 unchanged). Seeing that, the attempt raises,
        -- its subtransaction rolls back every directory/E1/release write, and the put is redone
        -- once without coverage, so pending never replaces coverage installed by another writer
        -- and no E1-before-directory lock is taken. An existing row stays existing (E1 rows are
        -- never deleted), so the second attempt cannot need a third.
        FOR v_try IN 1..2 LOOP
        BEGIN
            v_got := {schema}.m05_directory_v4(v_cmd);
            IF v_got ->> 'outcome' IS DISTINCT FROM 'applied' THEN
                RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'DISPATCH_REFUSED';
            END IF;
            IF NOT v_exists AND COALESCE((SELECT a.coverage_version
                                            FROM {schema}.m05_el_appointments AS a
                                           WHERE a.appointment_ref = v_ref), 1) <> 1 THEN
                RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'ENROLLED_CONCURRENTLY';
            END IF;
            INSERT INTO {schema}.m05_av_emr_intake (appointment_id, appointment_ref, updated_at)
            VALUES (v_aid, v_ref, v_now)
            ON CONFLICT (appointment_id) DO UPDATE
               SET appointment_ref = EXCLUDED.appointment_ref, updated_at = EXCLUDED.updated_at;
            -- release the staged orders held for this appointment id (one t171 call)
            SELECT COALESCE(jsonb_agg((l.import_id)::text ORDER BY l.received_at, l.import_id),
                            '[]'::jsonb)
              INTO v_released FROM {schema}.m05_av_emr_imports AS l
             WHERE l.appointment_id = v_aid AND l.outcome = 'held' AND l.appointment_ref IS NULL;
            IF v_released <> '[]'::jsonb THEN
                SELECT i.intake_version INTO v_iv FROM {schema}.m05_av_emr_intake AS i
                 WHERE i.appointment_id = v_aid;
                v_iv := GREATEST(v_iv, COALESCE((SELECT x.intake_version
                                                    FROM {schema}.m05_av_intake AS x
                                                   WHERE x.appointment_ref = v_ref), 0)) + 1;
                SELECT COALESCE(jsonb_agg({schema}.av_emr_service(o.fields) ORDER BY o.order_id),
                                '[]'::jsonb)
                  INTO v_services FROM {schema}.m05_av_emr_orders AS o
                 WHERE o.appointment_id = v_aid;
                v_got := {schema}.m05_av_services_put(jsonb_build_object('schema_version', 1,
                    'appointment_ref', (v_ref)::text, 'intake_version', v_iv,
                    'services', v_services,
                    'attribution', {schema}.av_emr_workload(v_attr, 'timer')));
                IF v_got ->> 'outcome' IS DISTINCT FROM 'applied' THEN
                    RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'DISPATCH_REFUSED';
                END IF;
                UPDATE {schema}.m05_av_emr_intake SET intake_version = v_iv, updated_at = v_now
                 WHERE appointment_id = v_aid;
                UPDATE {schema}.m05_av_emr_imports SET appointment_ref = v_ref
                 WHERE appointment_id = v_aid AND outcome = 'held' AND appointment_ref IS NULL;
            END IF;
            EXIT;
        EXCEPTION WHEN OTHERS THEN
            IF SQLERRM = 'ENROLLED_CONCURRENTLY' AND v_try = 1 THEN
                v_exists := true;
                v_cmd := v_cmd - 'coverage';
                v_released := '[]'::jsonb;
            ELSE
                v_refused := 'directory_refused';
                EXIT;
            END IF;
        END;
        END LOOP;
        IF v_refused IS NOT NULL THEN
            """ + _refuse("'DISPATCH_REFUSED'", "jsonb_build_object('reason', v_refused)") + r"""
        END IF;
        v_outcome := 'applied';
        v_detail := jsonb_build_object('dispatch', 'appointment_put', 'gateway', 'applied',
                                       'coverage_sent', NOT v_exists, 'released', v_released);
    ELSIF v_entity = 'insurance' THEN
        SELECT a.patient_id, a.start_at, a.status, a.department_tz INTO v_k
          FROM {schema}.m05_el_appointments AS a WHERE a.appointment_ref = v_ref FOR UPDATE;
        BEGIN
            v_got := {schema}.m05_el_intake(jsonb_build_object('op', 'put',
                'appointment_ref', (v_ref)::text, 'patient_id', (v_k.patient_id)::text,
                'start_at', to_jsonb(v_k.start_at), 'status', v_k.status,
                'department_tz', to_jsonb(v_k.department_tz), 'has_coverage', true,
                'coverage', CASE WHEN v_fields ->> 'state' = 'none'
                                 THEN jsonb_build_object('state', 'none')
                                 ELSE jsonb_build_object('state', 'present',
                                     'payer_id', v_fields -> 'payer_id',
                                     'member_id', v_fields -> 'member_id',
                                     'relationship', v_fields -> 'relationship',
                                     'patient_name', v_fields -> 'patient_name',
                                     'patient_dob', v_fields -> 'patient_dob',
                                     'subscriber_name', COALESCE(v_fields -> 'subscriber_name',
                                                                 'null'::jsonb),
                                     'subscriber_dob', COALESCE(v_fields -> 'subscriber_dob',
                                                                'null'::jsonb),
                                     'subscriber_member_id', COALESCE(
                                         v_fields -> 'subscriber_member_id', 'null'::jsonb))
                            END));
        EXCEPTION WHEN OTHERS THEN
            v_refused := 'intake_refused';
        END;
        IF v_refused IS NOT NULL THEN
            """ + _refuse("'DISPATCH_REFUSED'", "jsonb_build_object('reason', v_refused)") + r"""
        END IF;
        SELECT a.coverage_version INTO v_n FROM {schema}.m05_el_appointments AS a
         WHERE a.appointment_ref = v_ref;
        INSERT INTO {schema}.m05_av_emr_intake (appointment_id, appointment_ref, coverage_version,
            coverage_id, updated_at)
        VALUES (v_aid, v_ref, v_n, v_fields ->> 'coverage_id', v_now)
        ON CONFLICT (appointment_id) DO UPDATE
           SET appointment_ref = EXCLUDED.appointment_ref,
               coverage_version = EXCLUDED.coverage_version,
               coverage_id = EXCLUDED.coverage_id, updated_at = EXCLUDED.updated_at;
        v_outcome := 'applied';
        v_detail := jsonb_build_object('dispatch', 'el_intake_put',
                                       'gateway', COALESCE(v_got ->> 'outcome', 'applied'),
                                       'coverage_version', v_n);
    ELSIF v_entity = 'order' THEN
        BEGIN
            INSERT INTO {schema}.m05_av_emr_orders (appointment_id, order_id, source_version,
                fields, updated_at)
            VALUES (v_aid, v_fields ->> 'order_id', v_ver, v_fields - 'order_id', v_now)
            ON CONFLICT (appointment_id, order_id) DO UPDATE
               SET source_version = EXCLUDED.source_version, fields = EXCLUDED.fields,
                   updated_at = EXCLUDED.updated_at;
            IF v_in.appointment_ref IS NOT NULL AND v_exists THEN
                v_iv := GREATEST(v_in.intake_version, COALESCE((SELECT x.intake_version
                                                                  FROM {schema}.m05_av_intake AS x
                                                                 WHERE x.appointment_ref = v_ref),
                                                                0)) + 1;
                SELECT COALESCE(jsonb_agg({schema}.av_emr_service(o.fields) ORDER BY o.order_id),
                                '[]'::jsonb)
                  INTO v_services FROM {schema}.m05_av_emr_orders AS o
                 WHERE o.appointment_id = v_aid;
                v_wattr := {schema}.av_emr_workload(v_attr, 'timer');
                IF v_wattr IS NULL THEN
                    RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'DISPATCH_REFUSED';
                END IF;
                v_got := {schema}.m05_av_services_put(jsonb_build_object('schema_version', 1,
                    'appointment_ref', (v_ref)::text, 'intake_version', v_iv,
                    'services', v_services, 'attribution', v_wattr));
                IF v_got ->> 'outcome' IS DISTINCT FROM 'applied' THEN
                    RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'DISPATCH_REFUSED';
                END IF;
                UPDATE {schema}.m05_av_emr_intake SET intake_version = v_iv, updated_at = v_now
                 WHERE appointment_id = v_aid;
                v_outcome := 'applied';
                v_detail := jsonb_build_object('dispatch', 'services_put', 'gateway', 'applied',
                                               'intake_version', v_iv);
            ELSE
                v_outcome := 'held';
                v_detail := '{}'::jsonb;
            END IF;
        EXCEPTION WHEN OTHERS THEN
            v_refused := 'services_refused';
        END;
        IF v_refused IS NOT NULL THEN
            """ + _refuse("'DISPATCH_REFUSED'", "jsonb_build_object('reason', v_refused)") + r"""
        END IF;
    ELSE
        v_status := v_fields #>> '{result,status}';
        IF v_status <> 'available' THEN
            -- the four evidence conditions: a ledger row, never an evidence row (A3 step 6)
            v_outcome := 'evidence_' || v_status;
            v_detail := '{}'::jsonb;
        ELSE
            BEGIN
                -- the AV context must exist on the BOUND coverage version before the key is
                -- resolved: t155 (the only context writer) is asked to sync otherwise
                IF (SELECT x.coverage_version FROM {schema}.m05_av_contexts AS x
                     WHERE x.appointment_ref = v_ref ORDER BY x.revision DESC LIMIT 1)
                   IS DISTINCT FROM v_in.coverage_version THEN
                    v_wattr := {schema}.av_emr_workload(v_attr, 'timer');
                    IF v_wattr IS NULL THEN
                        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'DISPATCH_REFUSED';
                    END IF;
                    v_got := {schema}.m05_av_context_sync(jsonb_build_object('schema_version', 1,
                        'appointment_ref', (v_ref)::text, 'attribution', v_wattr));
                    IF v_got ->> 'outcome' NOT IN ('applied', 'unchanged', 'synced',
                                                    'created') THEN
                        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'DISPATCH_REFUSED';
                    END IF;
                END IF;
                SELECT c.payer_id, c.member_id, a.patient_id INTO v_c
                  FROM {schema}.m05_el_appointments AS a
                  JOIN {schema}.m05_el_coverage AS c ON c.appointment_ref = a.appointment_ref
                                                    AND c.coverage_version = a.coverage_version
                 WHERE a.appointment_ref = v_ref;
                v_qt := v_fields ->> 'question_type';
                v_ctx := jsonb_build_object('tenant', v_tenant, 'clinic', v_tenant,
                    'source_system', 'haloflow-synthetic', 'appointment_id', (v_ref)::text);
                IF v_qt = 'M' THEN
                    v_scope := jsonb_build_object('coverage_id',
                        {schema}.av_coverage_id(v_c.payer_id), 'coverage_version',
                        v_in.coverage_version);
                    v_key := {schema}.av_key(v_ctx, 'M', v_scope);
                    v_scope := NULL;
                ELSE
                    SELECT count(*), min(q.value ->> 'key') INTO v_n, v_key
                      FROM jsonb_array_elements({schema}.av_current_questions(v_ref)) AS q(value)
                     WHERE q.value ->> 'type' = v_qt
                       AND (q.value #>> '{scope,coverage_version}')::integer
                           = v_in.coverage_version;
                    IF v_n <> 1 THEN
                        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'QUESTION_UNRESOLVED';
                    END IF;
                    SELECT q.value -> 'scope' INTO v_scope
                      FROM jsonb_array_elements({schema}.av_current_questions(v_ref)) AS q(value)
                     WHERE q.value ->> 'key' = v_key;
                END IF;
                v_content := jsonb_strip_nulls(jsonb_build_object(
                    'value', jsonb_build_object('kind', v_fields #>> '{result,finding}'),
                    'observed_at', {schema}.av_iso((v_fields ->> 'observed_at')::timestamptz),
                    'source_class', 'emr', 'environment', 'simulated',
                    'origin', jsonb_build_object('connector', '__CONNECTOR__',
                        'declaration_version', __DV__, 'entity', 'eligibility_evidence',
                        'evidence_id', v_fields ->> 'evidence_id'),
                    'reason', 'emr_record', 'scope', v_scope));
                v_got := {schema}.av_append(v_ref, v_in.coverage_version, v_key, v_qt,
                    {schema}.av_coverage_id(v_c.payer_id),
                    (v_c.patient_id)::text || ':'
                        || {schema}.av_member_digest(v_ref, v_c.member_id),
                    'emr:' || v_tenant || ':eligibility_evidence:' || v_sid, v_ver, v_content,
                    NULL, v_attr ->> 'principal_id');
                IF v_got ->> 'outcome' NOT IN ('appended', 'unchanged') THEN
                    RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'DISPATCH_REFUSED';
                END IF;
            EXCEPTION WHEN OTHERS THEN
                v_refused := CASE WHEN SQLERRM = 'QUESTION_UNRESOLVED' THEN 'question_unresolved'
                                  ELSE 'evidence_refused' END;
            END;
            IF v_refused IS NOT NULL THEN
                """ + _refuse("'DISPATCH_REFUSED'", "jsonb_build_object('reason', v_refused)") \
    + r"""
            END IF;
            v_outcome := 'applied';
            v_detail := jsonb_build_object('dispatch', 'av_append',
                                           'gateway', v_got ->> 'outcome',
                                           'evidence_seq', (v_got ->> 'sequence')::bigint);
        END IF;
    END IF;
    INSERT INTO {schema}.m05_av_emr_imports (import_id, source_entity, source_id, source_version,
        appointment_id, appointment_ref, outcome, detail, material_digest, trace_id, received_at)
    VALUES (v_import, v_entity, v_sid, v_ver, v_aid,
        CASE WHEN v_exists OR v_entity = 'appointment' THEN v_ref END, v_outcome, v_detail,
        v_material, v_trace, v_now);
    RETURN {schema}.av_emr_attempt(v_req, v_outcome, v_import, v_detail, v_trace);
END;
""").replace("__LEDGER__", _in(LEDGER_OUTCOMES)).replace("__MARKER__", av_emr.OWN_NOTE_MARKER) \
    .replace("__CONNECTOR__", av_emr.CONNECTOR).replace("__DV__", str(av_emr.DECLARATION_VERSION))

# --- t218 documentation truth ---------------------------------------------------------------------

_SELECTION: Final = selection_sql("{schema}")

T218_SQL: Final = (r"""
-- t218:step:derivation
-- `av_documentation(p_ref)`: E5's documentable events for one appointment
-- (`eligibility_doc_rules.selection_sql` VERBATIM, restricted to p_ref), joined to the immutable
-- event row, E5's op and E5's own item. `delivered` is never derived (Codex section 3).
CREATE FUNCTION {schema}.av_documentation(p_ref uuid)
    RETURNS TABLE (event_id uuid, class text, reason text, coverage_version integer,
                   verification_id uuid, doc_state text, item_id uuid, outcome_code text,
                   lineage text, created_at timestamptz)
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
WITH sel AS (__SELECTION__ AND e.appointment_ref = p_ref)
SELECT ev.event_id, (ev.class)::text, (ev.reason)::text, ev.coverage_version,
       ev.verification_id,
       CASE WHEN o.event_id IS NULL THEN 'queued'
            WHEN o.state IN ('ready', 'retry_wait') THEN 'queued'
            WHEN o.state = 'claimed' AND NOT o.permit_sent THEN 'queued'
            WHEN o.state IN ('claimed', 'reconciling', 'manual_pending')
                THEN 'reconciliation_pending'
            WHEN o.state = 'appended' THEN 'confirmed'
            WHEN o.state = 'needs_check' THEN 'failed'
            WHEN o.state = 'manual_done' THEN 'staff_reported_manual_entry'
       END,
       CASE WHEN i.state <> 'resolved' THEN i.item_id END,
       (i.outcome_code)::text,
       (SELECT x.lineage_key FROM {schema}.m05_av_evidence AS x
         WHERE ev.verification_id IS NOT NULL AND x.appointment_ref = p_ref
           AND x.lineage_key LIKE 'e2:%'
           AND split_part(x.lineage_key, ':', 3) = (ev.verification_id)::text
         ORDER BY x.seq LIMIT 1),
       ev.created_at
  FROM sel AS s
  JOIN {schema}.m05_el_case_events AS ev ON ev.event_id = s.event_id
  LEFT JOIN {schema}.m05_el_doc_ops AS o ON o.event_id = ev.event_id
  LEFT JOIN {schema}.m05_followup_items AS i ON i.item_id = o.item_id
                                            AND i.item_kind = 'eligibility_doc_check'
$body$;
-- The documentation obligation's D1 scope and key (evaluator.py key rule; one per event).
CREATE FUNCTION {schema}.av_doc_scope(p_ref uuid, p_event uuid) RETURNS jsonb
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT jsonb_build_object('coverage_id', {schema}.av_coverage_id(
           (SELECT c.payer_id FROM {schema}.m05_el_coverage AS c
             WHERE c.appointment_ref = p_ref AND c.coverage_version = e.coverage_version)),
       'coverage_version', e.coverage_version, 'doc_event', (e.event_id)::text)
  FROM {schema}.m05_el_case_events AS e WHERE e.event_id = p_event
$body$;
CREATE FUNCTION {schema}.av_doc_key(p_ref uuid, p_scope jsonb) RETURNS text
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT {schema}.av_digest(jsonb_build_object('schema', 'd1.key.v1', 'kind', 'obligation',
       'tenant', current_setting('app.tenant_id', true),
       'clinic', current_setting('app.tenant_id', true),
       'source_system', 'haloflow-synthetic', 'appointment_id', (p_ref)::text,
       'type', 'documentation', 'question_type', 'M', 'scope', p_scope))
$body$;
-- The live, non-terminal documentation rows (C3): one read of the derivation.
CREATE FUNCTION {schema}.av_doc_live(p_ref uuid) RETURNS jsonb
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT COALESCE(jsonb_agg(jsonb_build_object(
           'obligation_key', {schema}.av_doc_key(p_ref, {schema}.av_doc_scope(p_ref, d.event_id)),
           'event_id', (d.event_id)::text, 'doc_state', d.doc_state,
           'item_id', (d.item_id)::text, 'action', 'DOCUMENT', 'owner', 'e5_item',
           'state', CASE WHEN {schema}.av_permissions() ? 'DOCUMENT' THEN 'ready'
                         ELSE 'blocked' END)
           ORDER BY d.created_at, d.event_id), '[]'::jsonb)
  FROM {schema}.av_documentation(p_ref) AS d
 WHERE d.doc_state IN (__ACTIVE__)
$body$;
CREATE FUNCTION {schema}.av_doc_history(p_ref uuid) RETURNS jsonb
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT COALESCE(jsonb_agg(jsonb_build_object(
           'event_id', (d.event_id)::text, 'class', d.class, 'reason', d.reason,
           'coverage_version', d.coverage_version, 'verification_id', (d.verification_id)::text,
           'doc_state', d.doc_state, 'item_id', (d.item_id)::text,
           'outcome_code', d.outcome_code, 'created_at', {schema}.av_iso(d.created_at))
           ORDER BY d.created_at, d.event_id), '[]'::jsonb)
  FROM {schema}.av_documentation(p_ref) AS d
$body$;

-- t218:step:replacements
-- `av_request`: the D3c-2 request unchanged, plus the carried documentation work (v1r1 A4):
-- failed -> open (actionable via E5's item), confirmed / staff-reported -> closed; queued and
-- reconciliation_pending are E5 automation in flight and are NOT carried.
ALTER FUNCTION {schema}.av_request(uuid) RENAME TO av_request_d3c2;
CREATE FUNCTION {schema}.av_request(p_ref uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_req jsonb := {schema}.av_request_d3c2(p_ref);
    v_docs jsonb;
BEGIN
    SELECT COALESCE(jsonb_agg(jsonb_build_object('type', 'documentation', 'question_type', 'M',
               'scope', {schema}.av_doc_scope(p_ref, d.event_id),
               'state', CASE WHEN d.doc_state = 'failed' THEN 'open' ELSE 'closed' END)
               ORDER BY d.created_at, d.event_id), '[]'::jsonb)
      INTO v_docs
      FROM {schema}.av_documentation(p_ref) AS d
     WHERE d.doc_state IN ('failed', __TERMINAL__);
    IF v_docs = '[]'::jsonb OR v_req IS NULL THEN
        RETURN v_req;
    END IF;
    RETURN jsonb_set(v_req, '{work,obligations}',
                     COALESCE(v_req #> '{work,obligations}', '[]'::jsonb) || v_docs);
END;
$body$;
-- `av_staff_indicator`: the D3c-2 indicator, with documentation / next_action / follow_up
-- derived LIVE from one documentation read and the current assessment (C3).
ALTER FUNCTION {schema}.av_staff_indicator(uuid) RENAME TO av_staff_indicator_d3c2;
CREATE FUNCTION {schema}.av_staff_indicator(p_ref uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_ind jsonb := {schema}.av_staff_indicator_d3c2(p_ref);
    v_a record;
    v_live jsonb;
    v_order jsonb;
    v_actions jsonb;
    v_primary jsonb;
    v_exception boolean;
    v_follow text;
    v_state text;
BEGIN
    IF v_ind IS NULL THEN
        RETURN NULL;
    END IF;
    SELECT * INTO v_a FROM {schema}.av_current_assessment(p_ref);
    v_live := {schema}.av_doc_live(p_ref);
    v_exception := COALESCE(jsonb_typeof(v_a.result -> 'configuration_exception'), 'null')
                   <> 'null';
    -- the evaluator's own order: prominent (staff, ready), ACT-PRI index, then the pinned
    -- tie-break (due_present, due, obligation_key, code)
    SELECT r.value #> '{then,order}' INTO v_order
      FROM {schema}.m05_av_settings AS s,
           jsonb_array_elements(COALESCE(s.policy -> 'rules', '[]'::jsonb)) AS r(value)
     WHERE r.value ->> 'criterion' = 'action_priority' AND (r.value -> 'then') ? 'order'
     LIMIT 1;
    SELECT COALESCE(jsonb_agg(a.value), '[]'::jsonb) INTO v_actions
      FROM jsonb_array_elements(COALESCE(v_a.result -> 'actions', '[]'::jsonb)) AS a(value)
     WHERE a.value ->> 'code' IS DISTINCT FROM 'DOCUMENT';
    SELECT v_actions || COALESCE(jsonb_agg(jsonb_build_object('code', 'DOCUMENT',
               'mode', 'staff', 'state', 'ready', 'due', NULL,
               'obligation_key', l.value ->> 'obligation_key')), '[]'::jsonb)
      INTO v_actions
      FROM jsonb_array_elements(v_live) AS l(value)
     WHERE l.value ->> 'doc_state' = 'failed' AND l.value ->> 'state' = 'ready';
    IF NOT v_exception THEN
        SELECT x.value INTO v_primary FROM jsonb_array_elements(v_actions) AS x(value)
         ORDER BY CASE WHEN x.value ->> 'mode' = 'staff' AND x.value ->> 'state' = 'ready'
                       THEN 0 ELSE 1 END,
                  COALESCE((SELECT o.n FROM jsonb_array_elements_text(COALESCE(v_order,
                                '[]'::jsonb)) WITH ORDINALITY AS o(code, n)
                             WHERE o.code = x.value ->> 'code'), 1000000),
                  CASE WHEN COALESCE(x.value ->> 'due', '') <> '' THEN 0 ELSE 1 END,
                  COALESCE(x.value ->> 'due', '') COLLATE "C",
                  (x.value ->> 'obligation_key') COLLATE "C",
                  (x.value ->> 'code') COLLATE "C"
         LIMIT 1;
    END IF;
    -- D1's own follow_up rule (evaluator.py) with the documentation obligations replaced by
    -- their live E5 state (C3, E09): failed is staff work; queued / reconciliation_pending are
    -- automation in flight and add nothing; terminal rows are done.
    IF EXISTS (SELECT 1 FROM jsonb_array_elements(COALESCE(v_a.result -> 'obligations',
                                                           '[]'::jsonb)) AS o(value)
                WHERE o.value ->> 'state' <> 'closed' AND o.value ->> 'mode' = 'staff'
                  AND o.value ->> 'type' IS DISTINCT FROM 'documentation')
       OR EXISTS (SELECT 1 FROM jsonb_array_elements(v_live) AS l(value)
                   WHERE l.value ->> 'doc_state' = 'failed') THEN
        v_follow := 'yes';
    ELSIF EXISTS (SELECT 1 FROM jsonb_array_elements(COALESCE(v_a.result -> 'obligations',
                                                              '[]'::jsonb)) AS o(value)
                   WHERE o.value ->> 'state' <> 'closed'
                     AND o.value ->> 'type' IS DISTINCT FROM 'documentation')
          OR v_a.result ->> 'applicability' = 'unresolved' THEN
        v_follow := 'undetermined';
    ELSE
        v_follow := 'no';
    END IF;
    v_state := CASE WHEN v_exception THEN 'blocked'
                    WHEN v_primary IS NOT NULL THEN 'action'
                    WHEN v_a.result ->> 'applicability' = 'unresolved' THEN 'blocked'
                    WHEN EXISTS (SELECT 1 FROM jsonb_array_elements(COALESCE(
                                     v_a.result -> 'obligations', '[]'::jsonb)) AS o(value)
                                  WHERE o.value ->> 'state' = 'blocked'
                                    AND o.value ->> 'type' IS DISTINCT FROM 'documentation')
                         OR EXISTS (SELECT 1 FROM jsonb_array_elements(v_live) AS l(value)
                                     WHERE l.value ->> 'doc_state' = 'failed'
                                       AND l.value ->> 'state' = 'blocked') THEN 'blocked'
                    ELSE 'none' END;
    RETURN v_ind || jsonb_build_object('follow_up', v_follow,
        'next_action', v_primary ->> 'code', 'primary_state', v_state,
        'documentation', v_live);
END;
$body$;
-- `av_staff_packet`: the D3c-2 packet plus the live documentation list and the full history.
ALTER FUNCTION {schema}.av_staff_packet(uuid, text, integer) RENAME TO av_staff_packet_d3c2;
CREATE FUNCTION {schema}.av_staff_packet(p_ref uuid, p_key text, p_occurrence integer)
    RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_packet jsonb := {schema}.av_staff_packet_d3c2(p_ref, p_key, p_occurrence);
BEGIN
    IF v_packet IS NULL THEN
        RETURN NULL;
    END IF;
    -- the gap register (architecture section 2, E12): recorded evidence of every class and
    -- the clinic's dispositions are shown HERE, never under documentation. Summaries only: no
    -- subject, lineage, member or free text (S06).
    RETURN v_packet || jsonb_build_object(
        'documentation', {schema}.av_doc_live(p_ref),
        'documentation_history', {schema}.av_doc_history(p_ref),
        'evidence', (SELECT COALESCE(jsonb_agg(jsonb_build_object(
                         'seq', e.seq, 'question_type', e.question_type,
                         'coverage_version', e.coverage_version,
                         'source_class', e.content ->> 'source_class',
                         'finding', e.content #>> '{value,kind}',
                         'reason', e.content ->> 'reason',
                         'environment', e.content ->> 'environment',
                         'observed_at', e.content ->> 'observed_at') ORDER BY e.seq),
                         '[]'::jsonb)
                       FROM {schema}.m05_av_evidence AS e WHERE e.appointment_ref = p_ref),
        'dispositions', (SELECT COALESCE(jsonb_agg(jsonb_build_object(
                             'type', x.type, 'obligation_key', x.obligation_key,
                             'occurrence', x.occurrence,
                             'created_at', {schema}.av_iso(x.created_at))
                             ORDER BY x.disposition_id), '[]'::jsonb)
                           FROM {schema}.m05_av_dispositions AS x
                          WHERE x.appointment_ref = p_ref));
END;
$body$;

-- t218:step:grants
REVOKE ALL ON FUNCTION {schema}.av_documentation(uuid), {schema}.av_doc_scope(uuid, uuid),
    {schema}.av_doc_key(uuid, jsonb), {schema}.av_doc_live(uuid), {schema}.av_doc_history(uuid),
    {schema}.av_request(uuid), {schema}.av_staff_indicator(uuid),
    {schema}.av_staff_packet(uuid, text, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION {schema}.av_documentation(uuid), {schema}.av_doc_scope(uuid, uuid),
    {schema}.av_doc_key(uuid, jsonb), {schema}.av_doc_live(uuid), {schema}.av_doc_history(uuid),
    {schema}.av_request(uuid), {schema}.av_staff_indicator(uuid),
    {schema}.av_staff_packet(uuid, text, integer) TO haloflow_m05_owner;
-- the renamed D3c-2 bodies keep only the owner's EXECUTE (a rename carries the old grants; the
-- t209 packet body was PUBLIC-executable - GREEN v1r1 F5 finding, closed here, not widened)
REVOKE ALL ON FUNCTION {schema}.av_request_d3c2(uuid), {schema}.av_staff_indicator_d3c2(uuid),
    {schema}.av_staff_packet_d3c2(uuid, text, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION {schema}.av_request_d3c2(uuid), {schema}.av_staff_indicator_d3c2(uuid),
    {schema}.av_staff_packet_d3c2(uuid, text, integer) TO haloflow_m05_owner;
""").replace("__SELECTION__", _SELECTION).replace("__ACTIVE__", _in(DOC_STATES_ACTIVE)) \
    .replace("__TERMINAL__", _in(DOC_STATES_TERMINAL))

# --- registration ---------------------------------------------------------------------------------

GATEWAYS: Final = (("t217_m05_av_emr_import", "m05_av_emr_import", _T217_BODY),)
SQL_UNITS: Final = ((MIGRATION_ID, T216_SQL), ("t218_m05_av_emr_documentation", T218_SQL))
for _mid, _sql in SQL_UNITS:
    assert not re.search(r"__[A-Z_]+__", _sql), _mid
for _mid, _name, _body in GATEWAYS:
    assert not re.search(r"__[A-Z_]+__", _body), _mid

_ALL: Final[dict[str, str | UnitDefinition]] = {
    **dict(SQL_UNITS),
    **{mid: _definition(name, "volatile", body, RUNTIME_ROLE) for mid, name, body in GATEWAYS},
}
D3C3_TENANT_MIGRATIONS: Final[UnitDefinitions] = MappingProxyType(dict(sorted(_ALL.items())))
D3C3_INSTALLED_STATE_PROFILES: Final = MappingProxyType({
    mid: _profile(name, "volatile", RUNTIME_ROLE) for mid, name, _body in GATEWAYS})
assert len(D3C3_TENANT_MIGRATIONS) == D3C3_TARGET - BASELINE_TARGET

__all__ = ["D3C3_INSTALLED_STATE_PROFILES", "D3C3_TARGET", "D3C3_TENANT_MIGRATIONS",
           "D3C3_TEST_PROFILE_SQL", "T216_SQL", "T218_SQL"]
