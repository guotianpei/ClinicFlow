"""Appointment verification D3b slice 3: targeted operations, bound requests, results and
ranked actions after recovery, t186..t191. SYNTHETIC ONLY.

Composed only behind `include_d3b3` (with slices 1-2, t174..t185). Governing: D3b test
packet v1 (2026-11-29) rows B16-B30; slice 3 design v1 (8463632c) and v1r1 delta
(30e2031f) as ruled on by Codex (`codex_slice3-design-and-tracker-review.md`,
`codex_d3b-slice3-v1r1-ruling.md`); red 358b099 accepted 2026-12-01T18:28:05Z.

Why NEW units everywhere: the typed gateway units t154..t185 are verified after install by
body sha256, and their SQL checksums are pinned across the upgrade (U14). So every
behavioural change ships here: additive DDL, CREATE OR REPLACE of the helper functions the
earlier migrators created (no installed-state profile covers them), and versioned gateways.
Nothing in av_units / av_recovery_units / av_classify_units is edited.

- t186 (migrator, additive):
  - `m05_av_attempts.request`, `.requested_keys` (the BOUND request: operation, context
    revision, the authorized question keys with their scope, the operation's inputs by
    digest; immutable after the claim, REQUEST_IMMUTABLE);
  - `m05_av_settings.capabilities` (the synthetic D2 capability configuration; default = the
    membership-only configuration `av_routing` emitted before, byte for byte);
  - ONE cumulative retry budget per operation scope S = (appointment, question_key,
    context_revision, operation_ref): scope columns on `m05_av_retry_budget` (filled from
    the attempt by a BEFORE INSERT trigger, so the t182 gateway keeps working), pre-existing
    multi-identity scopes merged (sum used, bool_or exhausted, max next_due), UNIQUE (scope);
  - staff work without an attempt (`attempt_id` nullable; one open row per scope+reason)
    and the reasons `missing_input`, `inconclusive`;
  - replaced helpers: `av_eligibility` (per scope; the 4-argument form resolves the scope of
    an identity), `av_retry_late`, `av_insert_guard` (a different-identity open attempt in
    the scope is SCOPE_OPEN, never a second open row), `av_gate` (permission from
    TYPE_CAPABILITY o CAPABILITY_PERMISSION for the question's type AND for every key bound
    to the claimed attempt - Codex v1r1 point 1), `av_routing` (capabilities from settings,
    record overrides `payer` / `execution_mode`), `av_request` (`work.obligations[]` with
    `recovery` pending|exhausted from durable rows, deadline passage included - B30);
  - new helpers: `av_scope_budget`, `av_scope_of`, `av_question_map`, `av_bound_request`.
- t187 `m05_av_claim_v3` (route-derived operation and bound request; `route_unavailable`,
  `missing_input`; step 0 joins an unresolved attempt in the scope under ANY identity).
- t188 `m05_av_receive_v2`, t189 `m05_av_reconciled_v2`: settle v2 - answers only for the
  bound keys (`answer_unrequested` refuses the whole result), closed per-type findings
  (`answer_finding`), status consistency (`status_mismatch`), `<dimension>=<value>`
  conditions with unique dimensions (`condition_dimension`), evidence per answered key at
  the attempt's revision with the bound question's scope (lineage `av:<attempt>` for the
  attempt's own key as in slice 1, `av:<attempt>:<key>` for additional keys),
  an inconclusive answer to the attempt's own question -> one staff item + the scope budget
  exhausted (no automatic loop; Codex v1r1 point 4, reviewed case).
- t190 `m05_av_fail_v2`: t182's classification charged to the scope budget.
- t191 `m05_av_test_routing_put(jsonb)`: owner-only TEST seam (capabilities, permissions,
  readiness); bumps restrictions_version.

Privacy: the bound request carries the member DIGEST (the context's patient subject), never
a member id.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

from haloflow.m01.provisioning.roles import RUNTIME_ROLE
from haloflow.m01.provisioning.units import UnitDefinition, UnitDefinitions
from haloflow.m05.av_classify_units import (
    _FAIL,
    FAILURE_CLASSES,
    REFUSALS,
    WORK_REASONS,
)
from haloflow.m05.av_recovery_units import _RECEIVE, _RECONCILED, _SETTLE_SQL, _VALIDATE
from haloflow.m05.av_states import (
    LEASE_S,
    MEMBERSHIP_OPERATION,
    TERMINAL,
    UNRESOLVED,
    sql_list,
)
from haloflow.m05.av_units import (
    _CLAIM,
    _text_field,
)
from haloflow.m05.eligibility_units import _typed, _typed_profile
from haloflow.m05.eligibility_worker_units import _out
from haloflow.m05.reminder_units import _definition, _profile
from haloflow.m05.routing.catalog import (
    CAPABILITY_KEYS,
    CAPABILITY_PERMISSION,
    CATALOG,
    TYPE_CAPABILITY,
)

MIGRATION_ID: Final = "t186_m05_av_bound"
WORK_REASONS_V3: Final = (*WORK_REASONS, "missing_input", "inconclusive")
CLAIM_V3_REFUSALS: Final = (*REFUSALS, "route_unavailable", "missing_input")
CONDITION_DIMENSIONS: Final = ("procedure_code", "provider", "site")
CONDITION_RE: Final = "^(" + "|".join(CONDITION_DIMENSIONS) + ")=[A-Za-z0-9_.-]{1,64}$"
# The closed finding set per question type (design v1 P5; v1r1 section 4): the evidence kind
# D1 reads is the finding itself, except N `not_participating` (D1 has no negative N kind):
# the finding is retained as sent and the kind is `inconclusive`.
FINDINGS: Final[dict[str, tuple[str, ...]]] = {
    "M": ("active", "inactive"), "B": ("covered", "excluded"),
    "N": ("participating", "not_participating"),
    "A": ("required", "not_required", "conditional"),
}
_T: Final = sql_list(TERMINAL)
_U: Final = sql_list(UNRESOLVED)
_DEFAULT_CAPABILITIES: Final = (
    '[{"capability_key": "membership", "operation_ref": "' + MEMBERSHIP_OPERATION + '"}]')


def _sql_case(pairs: dict[str, str], var: str) -> str:
    whens = " ".join(f"WHEN '{k}' THEN '{v}'" for k, v in sorted(pairs.items()))
    return f"CASE {var} {whens} END"


# type -> permission, rendered from the Python constants (one source; the control row
# asserts the rendered map equals TYPE_CAPABILITY o CAPABILITY_PERMISSION)
TYPE_PERMISSION: Final[dict[str, str]] = {
    t: CAPABILITY_PERMISSION[c] for t, c in TYPE_CAPABILITY.items() if c in CAPABILITY_PERMISSION}
_PERMISSION_CASE: Final = _sql_case(TYPE_PERMISSION, "p_type")
_CAPABILITY_CASE: Final = _sql_case(dict(TYPE_CAPABILITY), "p_type")
_FINDING_ROWS: Final = ", ".join(
    f"('{t}', '{f}')" for t, fs in sorted(FINDINGS.items()) for f in fs)
# operation_ref -> (answers ∪ partial) capability keys, and required inputs
_ANSWERS_ROWS: Final = ", ".join(
    f"('{op}', '{cap}')" for op, e in sorted(CATALOG.items())
    for cap in (*e["answers"], *e["partial"]))
_INPUTS_ROWS: Final = ", ".join(
    f"('{op}', '{inp}')" for op, e in sorted(CATALOG.items()) for inp in e["required_inputs"])
_OPERATIONS: Final = sql_list(tuple(sorted(CATALOG)))
_CAPABILITIES: Final = sql_list(CAPABILITY_KEYS)

T186_SQL: Final = r"""
-- t186:step:columns
ALTER TABLE {schema}.m05_av_attempts
    ADD COLUMN request jsonb CHECK (request IS NULL OR pg_catalog.jsonb_typeof(request) = 'object'),
    ADD COLUMN requested_keys jsonb
        CHECK (requested_keys IS NULL OR pg_catalog.jsonb_typeof(requested_keys) = 'array');
ALTER TABLE {schema}.m05_av_settings
    ADD COLUMN capabilities jsonb NOT NULL DEFAULT '@@DEFAULT_CAPABILITIES@@'::jsonb
        CHECK (pg_catalog.jsonb_typeof(capabilities) = 'array');
ALTER TABLE {schema}.m05_av_retry_budget
    ADD COLUMN question_key char(64),
    ADD COLUMN context_revision integer,
    ADD COLUMN operation_ref text;

-- t186:step:budget_scope
-- The scope of every existing budget row comes from an attempt of its identity.
UPDATE {schema}.m05_av_retry_budget AS b
   SET question_key = x.question_key, context_revision = x.context_revision,
       operation_ref = x.operation_ref
  FROM (SELECT DISTINCT ON (a.operation_identity) a.operation_identity, a.question_key,
               a.context_revision, a.operation_ref
          FROM {schema}.m05_av_attempts AS a ORDER BY a.operation_identity, a.created_at) AS x
 WHERE x.operation_identity = b.operation_identity;
DELETE FROM {schema}.m05_av_retry_budget WHERE question_key IS NULL;   -- no attempt: no scope
-- Merge a scope that holds several identities into one cumulative row (sum used, any
-- exhausted, latest due); the row of the most recently updated identity is kept.
WITH ranked AS (
    SELECT b.operation_identity,
           pg_catalog.row_number() OVER (PARTITION BY b.appointment_ref, b.question_key,
               b.context_revision, b.operation_ref
               ORDER BY b.updated_at DESC, b.operation_identity) AS rn,
           pg_catalog.sum(b.used) OVER w AS s_used,
           pg_catalog.bool_or(b.exhausted) OVER w AS s_exhausted,
           pg_catalog.max(b.next_due_at) OVER w AS s_due,
           pg_catalog.max(b.exhausted_reason) OVER w AS s_reason
      FROM {schema}.m05_av_retry_budget AS b
    WINDOW w AS (PARTITION BY b.appointment_ref, b.question_key, b.context_revision,
                 b.operation_ref))
UPDATE {schema}.m05_av_retry_budget AS b
   SET used = r.s_used, exhausted = r.s_exhausted, next_due_at = r.s_due,
       exhausted_reason = CASE WHEN r.s_exhausted THEN COALESCE(b.exhausted_reason, r.s_reason)
                               ELSE b.exhausted_reason END
  FROM ranked AS r WHERE r.operation_identity = b.operation_identity AND r.rn = 1;
DELETE FROM {schema}.m05_av_retry_budget AS b
 USING (SELECT b2.operation_identity,
               pg_catalog.row_number() OVER (PARTITION BY b2.appointment_ref, b2.question_key,
                   b2.context_revision, b2.operation_ref
                   ORDER BY b2.updated_at DESC, b2.operation_identity) AS rn
          FROM {schema}.m05_av_retry_budget AS b2) AS r
 WHERE r.operation_identity = b.operation_identity AND r.rn > 1;
ALTER TABLE {schema}.m05_av_retry_budget
    ALTER COLUMN question_key SET NOT NULL,
    ALTER COLUMN context_revision SET NOT NULL,
    ALTER COLUMN operation_ref SET NOT NULL,
    ADD CONSTRAINT m05_av_retry_budget_scope
        UNIQUE (appointment_ref, question_key, context_revision, operation_ref);
ALTER TABLE {schema}.m05_av_retry_budget DROP CONSTRAINT m05_av_retry_budget_exhausted_reason_check;
ALTER TABLE {schema}.m05_av_retry_budget ADD CONSTRAINT m05_av_retry_budget_exhausted_reason_check
    CHECK (exhausted_reason IN (@@REASONS@@));
-- The t182 gateway inserts (operation_identity, appointment_ref, updated_at) only: the scope
-- columns are filled from the attempt before the row lands.
CREATE FUNCTION {schema}.av_budget_scope_guard() RETURNS trigger
    LANGUAGE plpgsql SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
BEGIN
    IF NEW.question_key IS NULL OR NEW.context_revision IS NULL OR NEW.operation_ref IS NULL
    THEN
        SELECT a.question_key, a.context_revision, a.operation_ref
          INTO NEW.question_key, NEW.context_revision, NEW.operation_ref
          FROM {schema}.m05_av_attempts AS a
         WHERE a.operation_identity = NEW.operation_identity
         ORDER BY a.created_at LIMIT 1;
    END IF;
    RETURN NEW;
END;
$body$;
CREATE TRIGGER m05_av_retry_budget_scope_guard
    BEFORE INSERT ON {schema}.m05_av_retry_budget
    FOR EACH ROW EXECUTE FUNCTION {schema}.av_budget_scope_guard();

-- t186:step:staff_work
ALTER TABLE {schema}.m05_av_staff_work ALTER COLUMN attempt_id DROP NOT NULL;
ALTER TABLE {schema}.m05_av_staff_work DROP CONSTRAINT m05_av_staff_work_reason_check;
ALTER TABLE {schema}.m05_av_staff_work ADD CONSTRAINT m05_av_staff_work_reason_check
    CHECK (reason IN (@@REASONS@@));
CREATE UNIQUE INDEX av_staff_work_scope_open ON {schema}.m05_av_staff_work
    (appointment_ref, question_key, context_revision, reason)
    WHERE attempt_id IS NULL AND open;

-- t186:step:immutable
CREATE FUNCTION {schema}.av_request_immutable() RETURNS trigger
    LANGUAGE plpgsql SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
BEGIN
    IF (OLD.request IS NOT NULL AND NEW.request IS DISTINCT FROM OLD.request)
       OR (OLD.requested_keys IS NOT NULL
           AND NEW.requested_keys IS DISTINCT FROM OLD.requested_keys) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'REQUEST_IMMUTABLE';
    END IF;
    RETURN NEW;
END;
$body$;
CREATE TRIGGER m05_av_attempts_request_immutable
    BEFORE UPDATE OF request, requested_keys ON {schema}.m05_av_attempts
    FOR EACH ROW EXECUTE FUNCTION {schema}.av_request_immutable();

-- t186:step:helpers
-- The scope (question_key, context_revision, operation_ref) of an identity, from its attempts.
CREATE FUNCTION {schema}.av_scope_of(p_identity text, OUT question_key text,
                                     OUT context_revision integer, OUT operation_ref text)
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT (a.question_key)::text, a.context_revision, a.operation_ref
  FROM {schema}.m05_av_attempts AS a
 WHERE a.operation_identity = p_identity ORDER BY a.created_at LIMIT 1
$body$;
-- The ONE cumulative budget row of a scope (NULL fields when none).
CREATE FUNCTION {schema}.av_scope_budget(p_ref uuid, p_key text, p_rev integer, p_op text,
                                         OUT used integer, OUT next_due_at timestamptz,
                                         OUT exhausted boolean, OUT exhausted_reason text,
                                         OUT operation_identity text)
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT b.used, b.next_due_at, b.exhausted, b.exhausted_reason, b.operation_identity
  FROM {schema}.m05_av_retry_budget AS b
 WHERE b.appointment_ref = p_ref AND b.question_key = p_key AND b.context_revision = p_rev
   AND b.operation_ref = p_op
$body$;
-- Why a NEW attempt in this scope may not be created now (NULL when it may).
CREATE FUNCTION {schema}.av_eligibility_scope(p_ref uuid, p_rev integer, p_op text,
                                              p_key text) RETURNS text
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
-- The t181 signature (callers: t183 claim_v2, the guards): the identity's scope decides.
CREATE OR REPLACE FUNCTION {schema}.av_eligibility(p_ref uuid, p_rev integer, p_op text,
                                                   p_identity text) RETURNS text
    LANGUAGE plpgsql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_s record;
BEGIN
    SELECT * INTO v_s FROM {schema}.av_scope_of(p_identity);
    IF v_s.question_key IS NULL THEN
        -- no attempt of this identity yet: only the operation-level refusals apply
        IF EXISTS (SELECT 1 FROM {schema}.m05_av_route_blocks AS r
                    WHERE r.appointment_ref = p_ref AND r.context_revision = p_rev
                      AND r.operation_ref = p_op) THEN
            RETURN 'route_blocked';
        END IF;
        IF {schema}.av_connection_open(p_ref, p_rev, p_op) THEN
            RETURN 'connection_issue';
        END IF;
        RETURN NULL;
    END IF;
    RETURN {schema}.av_eligibility_scope(p_ref, p_rev, p_op, v_s.question_key);
END;
$body$;
CREATE OR REPLACE FUNCTION {schema}.av_retry_late(p_ref uuid, p_identity text) RETURNS boolean
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT EXISTS (SELECT 1 FROM {schema}.m05_av_retry_budget AS b
                 JOIN {schema}.m05_av_attempts AS a
                   ON a.appointment_ref = b.appointment_ref AND a.question_key = b.question_key
                  AND a.context_revision = b.context_revision
                  AND a.operation_ref = b.operation_ref
                WHERE a.operation_identity = p_identity AND b.used > 0)
       AND {schema}.av_now() > {schema}.av_deadline(p_ref)
$body$;
CREATE OR REPLACE FUNCTION {schema}.av_insert_guard() RETURNS trigger
    LANGUAGE plpgsql SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
BEGIN
    -- an equivalent open attempt is joined (ON CONFLICT DO NOTHING); never refused here
    IF EXISTS (SELECT 1 FROM {schema}.m05_av_attempts AS a
                WHERE a.operation_identity = NEW.operation_identity
                  AND a.state IN (@@UNRESOLVED@@)) THEN
        RETURN NEW;
    END IF;
    -- an open attempt in the SAME SCOPE under another identity: never a second open row
    IF EXISTS (SELECT 1 FROM {schema}.m05_av_attempts AS a
                WHERE a.appointment_ref = NEW.appointment_ref
                  AND a.question_key = NEW.question_key
                  AND a.context_revision = NEW.context_revision
                  AND a.operation_ref = NEW.operation_ref
                  AND a.state IN (@@UNRESOLVED@@)) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'SCOPE_OPEN';
    END IF;
    IF {schema}.av_eligibility_scope(NEW.appointment_ref, NEW.context_revision,
                                     NEW.operation_ref, NEW.question_key) IS NOT NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'RETRY_NOT_ELIGIBLE';
    END IF;
    RETURN NEW;
END;
$body$;
-- The questions of a context revision as a key -> {type, scope} map.
CREATE FUNCTION {schema}.av_question_map(p_ref uuid, p_rev integer) RETURNS jsonb
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT COALESCE(pg_catalog.jsonb_object_agg(q.value ->> 'key',
           pg_catalog.jsonb_build_object('type', q.value -> 'type', 'scope', q.value -> 'scope')),
       '{}'::jsonb)
  FROM {schema}.m05_av_contexts AS x
 CROSS JOIN LATERAL pg_catalog.jsonb_array_elements({schema}.av_questions(
       x.material || pg_catalog.jsonb_build_object('appointment_version', x.revision),
       (SELECT s.policy FROM {schema}.m05_av_settings AS s))) AS q(value)
 WHERE x.appointment_ref = p_ref AND x.revision = p_rev
$body$;
-- type -> permission / capability, rendered from the Python constants.
CREATE FUNCTION {schema}.av_type_permission(p_type text) RETURNS text
    LANGUAGE sql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$ SELECT @@PERMISSION_CASE@@ $body$;
CREATE FUNCTION {schema}.av_type_capability(p_type text) RETURNS text
    LANGUAGE sql IMMUTABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$ SELECT @@CAPABILITY_CASE@@ $body$;
-- Catalog tables (rendered from the Python catalog): what an operation can answer, and
-- its required inputs.
CREATE TABLE {schema}.m05_av_catalog_answers (
    operation_ref text NOT NULL, capability_key text NOT NULL,
    PRIMARY KEY (operation_ref, capability_key));
INSERT INTO {schema}.m05_av_catalog_answers (operation_ref, capability_key)
VALUES @@ANSWERS_ROWS@@;
CREATE TABLE {schema}.m05_av_catalog_inputs (
    operation_ref text NOT NULL, input text NOT NULL, PRIMARY KEY (operation_ref, input));
INSERT INTO {schema}.m05_av_catalog_inputs (operation_ref, input) VALUES @@INPUTS_ROWS@@;
CREATE TABLE {schema}.m05_av_findings (
    question_type text NOT NULL, finding text NOT NULL, PRIMARY KEY (question_type, finding));
INSERT INTO {schema}.m05_av_findings (question_type, finding) VALUES @@FINDING_ROWS@@;
-- The bound request of an attempt-to-be: the authorized keys (own key + same-revision keys
-- whose capability the operation answers, routed to this operation, open and permitted),
-- their scope, and the operation's required inputs (member as the context's DIGEST). NULL
-- when a required input is missing. Read under the caller's key-row lock.
CREATE FUNCTION {schema}.av_bound_request(p_ref uuid, p_rev integer, p_op text, p_key text,
                                          p_now timestamptz, OUT request jsonb,
                                          OUT requested_keys jsonb, OUT missing text)
    LANGUAGE plpgsql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_ctx record;
    v_map jsonb := {schema}.av_question_map(p_ref, p_rev);
    v_q jsonb;
    v_e record;
    v_keys jsonb := '[]'::jsonb;
    v_questions jsonb := '[]'::jsonb;
    v_inputs jsonb := '{}'::jsonb;
    v_perms jsonb := {schema}.av_permissions();
    v_assessed jsonb;
    v_adv jsonb;
    v_svc jsonb;
    v_code text;
    v_member_present boolean;
    v_input text;
BEGIN
    SELECT x.material, x.coverage_version INTO v_ctx FROM {schema}.m05_av_contexts AS x
     WHERE x.appointment_ref = p_ref AND x.revision = p_rev;
    -- the authorized keys, in key order; the attempt's own key first
    FOR v_e IN SELECT e.key, e.value FROM pg_catalog.jsonb_each(v_map) AS e
               ORDER BY (e.key <> p_key), e.key COLLATE "C" LOOP
        v_q := v_e.value;
        CONTINUE WHEN v_e.key <> p_key AND NOT EXISTS (
            SELECT 1 FROM {schema}.m05_av_catalog_answers AS c
             WHERE c.operation_ref = p_op
               AND c.capability_key = {schema}.av_type_capability(v_q ->> 'type'));
        IF v_e.key <> p_key THEN
            v_assessed := {schema}.av_assessed(p_ref, v_e.key);
            CONTINUE WHEN v_assessed IS NULL
                      OR v_assessed ->> 'requiredness' IS DISTINCT FROM 'required'
                      OR v_assessed ->> 'applicability' IS DISTINCT FROM 'applicable'
                      OR v_assessed #>> '{route,availability}' IS DISTINCT FROM
                         'automatic_available'
                      OR v_assessed #>> '{route,operation_ref}' IS DISTINCT FROM p_op;
            v_adv := {schema}.av_advice(p_ref, v_e.key, p_now);
            CONTINUE WHEN (v_adv ->> 'reason') IN ('adequate_evidence', 'premise_inactive',
                                                   'awaiting_prerequisite');
            CONTINUE WHEN {schema}.av_type_permission(v_q ->> 'type') IS NULL
                      OR NOT (v_perms @> pg_catalog.to_jsonb(
                                  {schema}.av_type_permission(v_q ->> 'type')));
        END IF;
        v_keys := v_keys || pg_catalog.to_jsonb(v_e.key);
        v_questions := v_questions || pg_catalog.jsonb_build_array(pg_catalog.jsonb_build_object(
            'question_key', v_e.key, 'type', v_q -> 'type', 'scope', v_q -> 'scope'));
    END LOOP;
    -- the operation's inputs from the context revision (digests and identifiers only)
    SELECT c.member_id IS NOT NULL AND c.member_id <> '' INTO v_member_present
      FROM {schema}.m05_el_coverage AS c
     WHERE c.appointment_ref = p_ref AND c.coverage_version = v_ctx.coverage_version;
    v_svc := (SELECT s.value FROM pg_catalog.jsonb_array_elements(
                  COALESCE(v_ctx.material -> 'services', '[]'::jsonb)) AS s
               WHERE s.value ->> 'service_id' = (v_map -> p_key -> 'scope' ->> 'service_id')
               LIMIT 1);
    -- the approved procedure input is THE single confirmed code of the service (D1's
    -- `_procedure_code` rule): two or more distinct confirmed codes bind nothing
    -- (Codex ba3ce9f finding 2) - never a guessed one of them
    SELECT CASE WHEN pg_catalog.count(DISTINCT c.value ->> 'code') = 1
                THEN pg_catalog.min(c.value ->> 'code') END
      INTO v_code
      FROM pg_catalog.jsonb_array_elements(COALESCE(v_svc -> 'codes', '[]'::jsonb)) AS c
     WHERE c.value -> 'confirmed' = 'true'::jsonb;
    IF v_code IS NOT NULL AND (v_map -> p_key -> 'scope' ->> 'procedure_code') IS NOT NULL
       AND (v_map -> p_key -> 'scope' ->> 'procedure_code') IS DISTINCT FROM v_code THEN
        v_code := NULL;                  -- the question authorised another code: bind nothing
    END IF;
    FOR v_input IN SELECT i.input FROM {schema}.m05_av_catalog_inputs AS i
                    WHERE i.operation_ref = p_op ORDER BY i.input COLLATE "C" LOOP
        CASE v_input
            WHEN 'member' THEN
                IF NOT COALESCE(v_member_present, false) THEN
                    missing := 'member'; RETURN;
                END IF;
                v_inputs := v_inputs || pg_catalog.jsonb_build_object('member',
                    pg_catalog.split_part(v_ctx.material ->> 'patient', ':', 2));
            WHEN 'coverage' THEN
                IF v_ctx.material #>> '{coverages,0,coverage_id}' IS NULL THEN
                    missing := 'coverage'; RETURN;
                END IF;
                v_inputs := v_inputs || pg_catalog.jsonb_build_object('coverage',
                    pg_catalog.jsonb_build_object(
                        'coverage_id', v_ctx.material #> '{coverages,0,coverage_id}',
                        'version', v_ctx.material #> '{coverages,0,version}'));
            WHEN 'category' THEN
                IF v_svc ->> 'category' IS NULL THEN
                    missing := 'category'; RETURN;
                END IF;
                v_inputs := v_inputs || pg_catalog.jsonb_build_object('category',
                                                                     v_svc -> 'category');
            WHEN 'procedure_code' THEN
                IF v_code IS NULL THEN
                    missing := 'procedure_code'; RETURN;
                END IF;
                v_inputs := v_inputs || pg_catalog.jsonb_build_object('procedure_code', v_code);
            WHEN 'provider' THEN
                IF v_ctx.material ->> 'provider' IS NULL THEN
                    missing := 'provider'; RETURN;
                END IF;
                v_inputs := v_inputs || pg_catalog.jsonb_build_object('provider',
                                                                     v_ctx.material -> 'provider');
            WHEN 'site' THEN
                IF v_ctx.material ->> 'site' IS NULL THEN
                    missing := 'site'; RETURN;
                END IF;
                v_inputs := v_inputs || pg_catalog.jsonb_build_object('site',
                                                                     v_ctx.material -> 'site');
            ELSE
                missing := v_input; RETURN;          -- auth_ref: no synthetic source yet
        END CASE;
    END LOOP;
    request := pg_catalog.jsonb_build_object('operation_ref', p_op, 'context_revision', p_rev,
                                             'questions', v_questions, 'inputs', v_inputs);
    requested_keys := v_keys;
END;
$body$;
-- The ONE authoritative per-question decision, now for every bound key's permission.
CREATE OR REPLACE FUNCTION {schema}.av_gate(p_ref uuid, p_key text, p_op text,
                                            p_expected integer, p_now timestamptz)
    RETURNS text
    LANGUAGE plpgsql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_c record;
    v_latest integer;
    v_q jsonb;
    v_adv jsonb;
    v_enabled boolean;
    v_perms jsonb;
    v_bound jsonb;
    v_e jsonb;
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
    v_perms := {schema}.av_permissions();
    IF {schema}.av_type_permission(v_q ->> 'type') IS NULL
       OR NOT (v_perms @> pg_catalog.to_jsonb({schema}.av_type_permission(v_q ->> 'type')))
    THEN
        RETURN 'permission';
    END IF;
    -- every key bound to the claimed attempt of this scope keeps its permission (v1r1 p.1)
    SELECT a.request -> 'questions' INTO v_bound FROM {schema}.m05_av_attempts AS a
     WHERE a.appointment_ref = p_ref AND a.question_key = p_key AND a.operation_ref = p_op
       AND a.context_revision = p_expected AND a.state = 'claimed' AND a.request IS NOT NULL
     ORDER BY a.created_at DESC LIMIT 1;
    FOR v_e IN SELECT q.value FROM pg_catalog.jsonb_array_elements(
                   COALESCE(v_bound, '[]'::jsonb)) AS q(value) LOOP
        IF {schema}.av_type_permission(v_e ->> 'type') IS NULL
           OR NOT (v_perms @> pg_catalog.to_jsonb(
                       {schema}.av_type_permission(v_e ->> 'type'))) THEN
            RETURN 'permission';
        END IF;
    END LOOP;
    RETURN NULL;
END;
$body$;
-- The D2 routing inputs: capabilities from the synthetic configuration (one record per
-- payer x element, element overrides `payer` and `execution_mode`), one mapping per payer
-- listing that payer's operations in configuration order.
CREATE OR REPLACE FUNCTION {schema}.av_routing(p_ref uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_ctx jsonb := {schema}.av_current_context(p_ref);
    v_s record;
    v_enabled boolean;
    v_payers jsonb;
    v_ready jsonb;
    v_caps jsonb;
    v_maps jsonb;
BEGIN
    SELECT s.readiness, s.restrictions_version, s.capabilities INTO v_s
      FROM {schema}.m05_av_settings AS s;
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
    SELECT COALESCE(pg_catalog.jsonb_agg(pg_catalog.jsonb_strip_nulls(
               pg_catalog.jsonb_build_object(
                   'payer', p.value, 'capability_key', e.value -> 'capability_key',
                   'operation_ref', e.value -> 'operation_ref',
                   'execution_mode', e.value -> 'execution_mode',
                   'documentation', pg_catalog.jsonb_build_object(
                       'status', 'documented_available',
                       'source', 'synthetic-e2-clearinghouse',
                       'published', '2026-11-19', 'reviewed', '2026-11-29')))
               ORDER BY p.value #>> '{}' COLLATE "C", e.o), '[]'::jsonb)
      INTO v_caps
      FROM pg_catalog.jsonb_array_elements(v_payers) AS p
     CROSS JOIN pg_catalog.jsonb_array_elements(v_s.capabilities) WITH ORDINALITY AS e(value, o)
     WHERE e.value -> 'payer' IS NULL OR e.value -> 'payer' = 'null'::jsonb
        OR e.value -> 'payer' = p.value;
    -- one mapping per payer x capability (D2 matches mappings by capability_key; the
    -- `service` dimension is material for every capability but membership)
    SELECT COALESCE(pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object(
               'mapping_id', 'MAP-' || k.key || '-' || (p.value #>> '{}'), 'version', 1,
               'capability_key', k.key,
               'match', pg_catalog.jsonb_build_object(
                   'tenant', pg_catalog.jsonb_build_object('exact',
                       pg_catalog.jsonb_build_array(v_ctx -> 'tenant')),
                   'environment', pg_catalog.jsonb_build_object('exact',
                       pg_catalog.jsonb_build_array('simulated')),
                   'payer', pg_catalog.jsonb_build_object('exact',
                       pg_catalog.jsonb_build_array(p.value)),
                   'product', pg_catalog.jsonb_build_object('explicit_all',
                       pg_catalog.jsonb_build_object('basis', 'SYN-D3A-E2-ANY-PRODUCT')))
                   || CASE WHEN k.key = 'membership' THEN '{}'::jsonb
                      ELSE pg_catalog.jsonb_build_object('service',
                           pg_catalog.jsonb_build_object('explicit_all',
                               pg_catalog.jsonb_build_object('basis',
                                                             'SYN-D3B3-ANY-SERVICE')))
                      END,
               'granularity', NULL, 'delegate', NULL,
               'operations', (SELECT COALESCE(pg_catalog.jsonb_agg(x.op ORDER BY x.o),
                                              '[]'::jsonb)
                                FROM (SELECT DISTINCT ON (e.value ->> 'operation_ref')
                                             e.value -> 'operation_ref' AS op, e.o
                                        FROM pg_catalog.jsonb_array_elements(v_s.capabilities)
                                             WITH ORDINALITY AS e(value, o)
                                       WHERE e.value ->> 'capability_key' = k.key
                                         AND (e.value -> 'payer' IS NULL
                                              OR e.value -> 'payer' = 'null'::jsonb
                                              OR e.value -> 'payer' = p.value)
                                       ORDER BY e.value ->> 'operation_ref', e.o) AS x))
               ORDER BY p.value #>> '{}' COLLATE "C", k.o), '[]'::jsonb)
      INTO v_maps
      FROM pg_catalog.jsonb_array_elements(v_payers) AS p
     CROSS JOIN LATERAL (SELECT DISTINCT ON (e.value ->> 'capability_key')
                                e.value ->> 'capability_key' AS key, e.o
                           FROM pg_catalog.jsonb_array_elements(v_s.capabilities)
                                WITH ORDINALITY AS e(value, o)
                          WHERE e.value -> 'payer' IS NULL OR e.value -> 'payer' = 'null'::jsonb
                             OR e.value -> 'payer' = p.value
                          ORDER BY e.value ->> 'capability_key', e.o) AS k;
    RETURN pg_catalog.jsonb_build_object(
        'config', pg_catalog.jsonb_build_object(
            'schema', 'd2.config.v1', 'tenant', v_ctx -> 'tenant',
            'environment', 'simulated', 'capabilities', v_caps, 'mappings', v_maps,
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
-- Recovery state of a question at the current revision, from durable rows only (B30):
-- `exhausted` when an open staff item exists for the key (attempt-keyed or not), or a
-- scheduled retry can no longer run before the deadline; `pending` when a retry is scheduled.
CREATE FUNCTION {schema}.av_recovery_state(p_ref uuid, p_rev integer, p_key text) RETURNS text
    LANGUAGE plpgsql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_b record;
BEGIN
    IF EXISTS (SELECT 1 FROM {schema}.m05_av_staff_work AS w
                WHERE w.appointment_ref = p_ref AND w.question_key = p_key
                  AND w.context_revision = p_rev AND w.open) THEN
        RETURN 'exhausted';
    END IF;
    -- budgets are per operation scope: only the budget of the operation in use for this
    -- question (its most recent attempt at this revision) speaks for the question - an
    -- exhausted budget on a superseded operation is not exhaustion while another operation
    -- is routed (Codex ba3ce9f finding 3)
    FOR v_b IN SELECT b.* FROM {schema}.m05_av_retry_budget AS b
                WHERE b.appointment_ref = p_ref AND b.question_key = p_key
                  AND b.context_revision = p_rev
                  AND b.operation_ref = COALESCE(
                        (SELECT a.operation_ref FROM {schema}.m05_av_attempts AS a
                          WHERE a.appointment_ref = p_ref AND a.question_key = p_key
                            AND a.context_revision = p_rev
                          ORDER BY a.created_at DESC, a.attempt_id DESC LIMIT 1),
                        b.operation_ref) LOOP
        IF v_b.exhausted THEN
            RETURN 'exhausted';
        END IF;
        IF v_b.next_due_at IS NOT NULL THEN
            IF v_b.next_due_at > {schema}.av_deadline(p_ref)
               OR (v_b.used > 0 AND {schema}.av_now() > {schema}.av_deadline(p_ref)) THEN
                RETURN 'exhausted';
            END IF;
            IF NOT EXISTS (SELECT 1 FROM {schema}.m05_av_attempts AS a
                            WHERE a.appointment_ref = p_ref AND a.question_key = p_key
                              AND a.context_revision = p_rev AND a.state = 'settled') THEN
                RETURN 'pending';
            END IF;
        END IF;
    END LOOP;
    RETURN NULL;
END;
$body$;
CREATE OR REPLACE FUNCTION {schema}.av_request(p_ref uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
DECLARE
    v_ctx jsonb := {schema}.av_current_context(p_ref);
    v_rev integer := (v_ctx ->> 'appointment_version')::integer;
    v_s record;
    v_ev jsonb;
    v_work jsonb;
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
    SELECT COALESCE(pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object(
               'type', 'verification', 'question_type', q.value -> 'type',
               'scope', q.value -> 'scope', 'state', 'open', 'recovery', r.state)
               ORDER BY q.value ->> 'key' COLLATE "C"), '[]'::jsonb)
      INTO v_work
      FROM pg_catalog.jsonb_array_elements({schema}.av_current_questions(p_ref)) AS q(value)
     CROSS JOIN LATERAL (SELECT {schema}.av_recovery_state(p_ref, v_rev, q.value ->> 'key')
                             AS state) AS r
     WHERE r.state IS NOT NULL;
    RETURN pg_catalog.jsonb_build_object(
        'schema', 'd1.request.v2', 'evaluation_instant', NULL,
        'trigger', pg_catalog.jsonb_build_object('kind', 'timer', 'reason', 'd3a reassessment'),
        'context', v_ctx, 'evidence', v_ev,
        'work', pg_catalog.jsonb_build_object('obligations', v_work,
                                              'dispositions', '[]'::jsonb),
        'snapshots', pg_catalog.jsonb_build_object(
            'policy', v_s.policy,
            'permissions', {schema}.av_permissions(),
            'reference', pg_catalog.jsonb_build_object('currency_scale',
                pg_catalog.jsonb_build_object('USD', 2))));
END;
$body$;
-- Staff work without an attempt, once per open (scope, reason).
CREATE FUNCTION {schema}.av_staff_work_scope(p_ref uuid, p_key text, p_rev integer,
                                             p_reason text, p_now timestamptz) RETURNS void
    LANGUAGE sql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
INSERT INTO {schema}.m05_av_staff_work (appointment_ref, question_key, context_revision,
    attempt_id, reason, created_at)
SELECT p_ref, p_key, p_rev, NULL, p_reason, p_now
 WHERE NOT EXISTS (SELECT 1 FROM {schema}.m05_av_staff_work AS w
                    WHERE w.appointment_ref = p_ref AND w.question_key = p_key
                      AND w.context_revision = p_rev AND w.reason = p_reason
                      AND w.attempt_id IS NULL AND w.open)
$body$;
REVOKE ALL ON FUNCTION {schema}.av_budget_scope_guard(), {schema}.av_request_immutable(),
    {schema}.av_scope_of(text), {schema}.av_scope_budget(uuid, text, integer, text),
    {schema}.av_eligibility_scope(uuid, integer, text, text),
    {schema}.av_question_map(uuid, integer), {schema}.av_type_permission(text),
    {schema}.av_type_capability(text),
    {schema}.av_bound_request(uuid, integer, text, text, timestamptz),
    {schema}.av_recovery_state(uuid, integer, text),
    {schema}.av_staff_work_scope(uuid, text, integer, text, timestamptz)
    FROM PUBLIC;

-- t186:step:grants
REVOKE ALL ON {schema}.m05_av_catalog_answers, {schema}.m05_av_catalog_inputs,
    {schema}.m05_av_findings FROM haloflow_runtime;
GRANT SELECT ON {schema}.m05_av_catalog_answers, {schema}.m05_av_catalog_inputs,
    {schema}.m05_av_findings TO haloflow_m05_owner;
GRANT EXECUTE ON FUNCTION {schema}.av_scope_of(text),
    {schema}.av_scope_budget(uuid, text, integer, text),
    {schema}.av_eligibility_scope(uuid, integer, text, text),
    {schema}.av_question_map(uuid, integer), {schema}.av_type_permission(text),
    {schema}.av_type_capability(text),
    {schema}.av_bound_request(uuid, integer, text, text, timestamptz),
    {schema}.av_recovery_state(uuid, integer, text),
    {schema}.av_staff_work_scope(uuid, text, integer, text, timestamptz)
    TO haloflow_m05_owner;
""".replace("@@DEFAULT_CAPABILITIES@@", _DEFAULT_CAPABILITIES) \
    .replace("@@REASONS@@", sql_list(WORK_REASONS_V3)).replace("@@UNRESOLVED@@", _U) \
    .replace("@@PERMISSION_CASE@@", _PERMISSION_CASE) \
    .replace("@@CAPABILITY_CASE@@", _CAPABILITY_CASE) \
    .replace("@@ANSWERS_ROWS@@", _ANSWERS_ROWS).replace("@@INPUTS_ROWS@@", _INPUTS_ROWS) \
    .replace("@@FINDING_ROWS@@", _FINDING_ROWS)
assert "@@" not in T186_SQL

# --- t187 claim_v3 ------------------------------------------------------------------------
# Derived from the D3a claim (t160): visibility and the key-row lock, then (new) the route
# from the assessed question, the bound request and its digest, step 0 (join an open attempt
# of the scope under any identity), the scope eligibility, then the insert-or-join loop.

_V3_KEYS: Final = ("appointment_ref", "context_revision", "question_key", "worker")
_V3_DECLARE: Final = """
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
    v_q jsonb;
    v_bound record;
    v_refuse text;
"""
_V3_PRE: Final = r"""
    -- step 0 FIRST (Codex ba3ce9f finding 1): already-dispatched or claimed work of this
    -- question at this revision is resolved by its durable id and its own operation /
    -- transport BEFORE any new routing or submission decision - under ANY operation, so a
    -- route withdrawn (pause, revocation) or switched after the dispatch cannot strand an
    -- attempt whose outcome is uncertain, nor let a replacement operation submit beside it.
    SELECT a.attempt_id, a.owner, a.lease_epoch, a.operation_ref, a.request, a.requested_keys,
           a.state
      INTO v_row FROM {schema}.m05_av_attempts AS a
     WHERE a.appointment_ref = v_ref AND a.question_key = v_key AND a.context_revision = v_rev
       AND a.state IN (__UNRESOLVED__)
     ORDER BY a.created_at, a.attempt_id LIMIT 1;
    IF FOUND THEN
        IF v_row.request IS NULL AND v_row.state = 'claimed' THEN
            -- a retained slice-2 row (claimed before t186, nothing bound yet): bind the
            -- compatible payload atomically - the attempt's OWN question only, on the row's
            -- operation, since settlement of such a row accepts the original key alone -
            -- or, when its inputs cannot be built now, cancel it before any submission.
            SELECT * INTO v_bound
              FROM {schema}.av_bound_request(v_ref, v_rev, v_row.operation_ref, v_key, v_now);
            IF v_bound.missing IS NOT NULL THEN
                UPDATE {schema}.m05_av_attempts
                   SET state = 'cancelled', reason = 'missing_input', lease_until = NULL,
                       terminal_owner = owner, terminal_epoch = lease_epoch, updated_at = v_now
                 WHERE attempt_id = v_row.attempt_id AND state = 'claimed';
                PERFORM {schema}.av_staff_work_scope(v_ref, v_key, v_rev, 'missing_input',
                                                     v_now);
                PERFORM {schema}.av_audit('claim_refused', v_worker, v_ref, v_row.attempt_id,
                    v_rev, NULL, pg_catalog.jsonb_build_object('reason', 'missing_input',
                        'operation_ref', v_row.operation_ref, 'cancelled_unbound', true));
                RETURN """ + _out(outcome="'missing_input'",
                                  operation_ref="v_row.operation_ref") + r""";
            END IF;
            v_row.requested_keys := pg_catalog.jsonb_build_array(v_key);
            v_row.request := v_bound.request OPERATOR(pg_catalog.||) pg_catalog.jsonb_build_object(
                'questions', (SELECT COALESCE(pg_catalog.jsonb_agg(q.value), '[]'::jsonb)
                                FROM pg_catalog.jsonb_array_elements(
                                         v_bound.request OPERATOR(pg_catalog.->) 'questions') AS q
                               WHERE q.value OPERATOR(pg_catalog.->>) 'question_key' = v_key));
            UPDATE {schema}.m05_av_attempts
               SET request = v_row.request, requested_keys = v_row.requested_keys,
                   updated_at = v_now
             WHERE attempt_id = v_row.attempt_id AND request IS NULL;
            PERFORM {schema}.av_audit('request_bound', v_worker, v_ref, v_row.attempt_id, v_rev,
                NULL, pg_catalog.jsonb_build_object('requested_keys', v_row.requested_keys,
                                                     'retained_row', true));
        END IF;
        PERFORM {schema}.av_audit('claim_joined', v_worker, v_ref, v_row.attempt_id, v_rev,
            NULL, pg_catalog.jsonb_build_object('owner', v_row.owner, 'scope_join', true,
                                                 'operation_ref', v_row.operation_ref));
        RETURN """ + _out(outcome="'joined'", attempt_id="(v_row.attempt_id)::text",
                          owner="v_row.owner", lease_epoch="v_row.lease_epoch",
                          operation_ref="v_row.operation_ref",
                          request="v_row.request",
                          requested_keys="v_row.requested_keys") + r""";
    END IF;
    v_q := {schema}.av_assessed(v_ref, v_key);
    IF v_q IS NULL OR v_q #>> '{route,availability}' IS DISTINCT FROM 'automatic_available'
       OR v_q #>> '{route,operation_ref}' IS NULL THEN
        PERFORM {schema}.av_audit('claim_refused', v_worker, v_ref, NULL, v_rev, NULL,
            pg_catalog.jsonb_build_object('reason', 'route_unavailable'));
        RETURN """ + _out(outcome="'route_unavailable'") + r""";
    END IF;
    v_op := v_q #>> '{route,operation_ref}';
    SELECT * INTO v_bound FROM {schema}.av_bound_request(v_ref, v_rev, v_op, v_key, v_now);
    IF v_bound.missing IS NOT NULL THEN
        PERFORM {schema}.av_staff_work_scope(v_ref, v_key, v_rev, 'missing_input', v_now);
        PERFORM {schema}.av_audit('claim_refused', v_worker, v_ref, NULL, v_rev, NULL,
            pg_catalog.jsonb_build_object('reason', 'missing_input',
                                          'operation_ref', v_op));
        RETURN """ + _out(outcome="'missing_input'", operation_ref="v_op") + r""";
    END IF;
    -- The operation identity is the SCOPE identity: the t160 formula with the constant
    -- digest every earlier caller used, so a v2 and a v3 claim of one scope are one identity
    -- (one open attempt, one budget row, and the frozen t183/t185 bodies that update the
    -- budget by identity keep hitting the scope's row). What was asked is bound immutably on
    -- the attempt row (`request`, `requested_keys`) and audited; it is not part of the key.
    v_rd := pg_catalog.repeat('0', 64);
    v_identity := pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
        v_setting || '|' || v_key || '|' || (v_rev)::text || '|' || v_op || '|' || v_rd,
        'UTF8')), 'hex');
    v_refuse := {schema}.av_eligibility_scope(v_ref, v_rev, v_op, v_key);
    IF v_refuse = 'retry_deadline_passed' THEN
        UPDATE {schema}.m05_av_retry_budget
           SET exhausted = true, exhausted_reason = 'deadline', updated_at = v_now
         WHERE appointment_ref = v_ref AND question_key = v_key AND context_revision = v_rev
           AND operation_ref = v_op;
        PERFORM {schema}.av_staff_work(x.attempt_id, 'deadline', v_now)
           FROM (SELECT a.attempt_id FROM {schema}.m05_av_attempts AS a
                  WHERE a.appointment_ref = v_ref AND a.question_key = v_key
                    AND a.context_revision = v_rev AND a.operation_ref = v_op
                  ORDER BY a.created_at DESC, a.attempt_id DESC LIMIT 1) AS x;
    END IF;
    IF v_refuse IS NOT NULL THEN
        PERFORM {schema}.av_audit('claim_refused', v_worker, v_ref, NULL, v_rev, NULL,
            pg_catalog.jsonb_build_object('reason', v_refuse, 'operation_ref', v_op));
        RETURN """ + _out(outcome="v_refuse", operation_ref="v_op") + r""";
    END IF;
"""
_V3_INSERT: Final = r"""
        INSERT INTO {schema}.m05_av_attempts (attempt_id, appointment_ref, question_key,
            context_revision, operation_ref, operation_identity, owner, lease_epoch,
            lease_until, state, created_at, updated_at, request, requested_keys)
        VALUES (v_id, v_ref, v_key, v_rev, v_op, v_identity, v_worker, 1,
            v_now OPERATOR(pg_catalog.+) make_interval(secs => __LEASE__), 'claimed', v_now,
            v_now, v_bound.request, v_bound.requested_keys)
        ON CONFLICT (operation_identity) WHERE state IN (__UNRESOLVED__) DO NOTHING;
        IF FOUND THEN
            PERFORM {schema}.av_audit('claim', v_worker, v_ref, v_id, v_rev, NULL,
                pg_catalog.jsonb_build_object('operation_identity', v_identity,
                                              'operation_ref', v_op,
                                              'requested_keys', v_bound.requested_keys));
            RETURN """ + _out(outcome="'inserted'", attempt_id="(v_id)::text", owner="v_worker",
                              lease_epoch="1", operation_ref="v_op", request="v_bound.request",
                              requested_keys="v_bound.requested_keys") + r""";
        END IF;
"""


def _derive_claim_v3(source: str) -> str:
    """t160's body with: the four-key command, no operation_ref / request_digest parsing,
    the route-derived operation and bound request, step 0, the scope eligibility, and the
    bound request on the inserted row and in the outcome."""
    out = source
    # 1. the declared block
    old_declare = """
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
"""
    assert out.count(old_declare) == 1
    out = out.replace(old_declare, _V3_DECLARE)
    # 2. the command's closed key set (alphabetical, as _keys renders it)
    old_keys = ("ARRAY['appointment_ref', 'attribution', 'context_revision', 'operation_ref', "
                "'question_key', 'request_digest', 'schema_version', 'worker']::text[]")
    new_keys = ("ARRAY['appointment_ref', 'attribution', 'context_revision', 'question_key', "
                "'schema_version', 'worker']::text[]")
    assert out.count(old_keys) == 1, "claim key set"
    out = out.replace(old_keys, new_keys)
    # 3. no operation_ref / request_digest fields
    for name, var, pattern in (("operation_ref", "v_op", "'^[A-Za-z0-9._:-]{1,64}$'"),
                               ("request_digest", "v_rd", "'^[0-9a-f]{64}$'")):
        frag = _text_field(name, var, pattern)
        assert out.count(frag) == 1, name
        out = out.replace(frag, "")
    # 4. the identity line becomes the route + bound request + step 0 + eligibility
    old_identity = """    v_identity := pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
        v_setting || '|' || v_key || '|' || (v_rev)::text || '|' || v_op || '|' || v_rd,
        'UTF8')), 'hex');
"""
    assert out.count(old_identity) == 1
    out = out.replace(old_identity, _V3_PRE.replace("__UNRESOLVED__", _U))
    # 5. the insert carries the bound request
    start = out.index("        INSERT INTO {schema}.m05_av_attempts (attempt_id, appointment_ref,")
    end = out.index("        SELECT a.attempt_id, a.owner, a.lease_epoch INTO v_row")
    out = out[:start] + _V3_INSERT.replace("__UNRESOLVED__", _U) + out[end:]
    assert out.count("__LEASE__") == 1
    return out.replace("__LEASE__", str(LEASE_S))


_CLAIM_V3: Final = _derive_claim_v3(_CLAIM)
assert "v_rd text" in _CLAIM_V3 and "'request_digest'" not in _CLAIM_V3

# --- t188 receive_v2 / t189 reconciled_v2: settle v2 -------------------------------------
# Derived from t176 / t178 by replacing the validation and settlement blocks. Every refusal
# keeps the shape: reason (and level) only.

_V2_DECLARE_EXTRA: Final = """
    v_requested jsonb;
    v_map jsonb;
    v_key text;
    v_qtype text;
    v_finding text;
    v_computed text;
    v_has_conditional boolean := false;
    v_cond jsonb;
    v_dims text[];
    v_dim text;
    v_own_kind text;
    v_own_type text;
    v_own_finding text;
    v_cond_obj jsonb;
    v_kind text;
    v_lineage text;
"""


def _refuse2(reason: str, level: str | None = None) -> str:
    detail = f"'reason', '{reason}'" + (f", 'level', '{level}'" if level else "")
    return (r"""
            PERFORM {schema}.av_audit('result_invalid', v_worker, v_ref, v_attempt,
                v_a.context_revision, v_c.generation, pg_catalog.jsonb_build_object("""
            + detail + "));\n            RETURN " + _out(outcome="'result_invalid'") + ";")


_VALIDATE2: Final = (r"""
    v_requested := COALESCE(v_a.requested_keys,
                            pg_catalog.jsonb_build_array((v_a.question_key)::text));
    v_map := {schema}.av_question_map(v_ref, v_a.context_revision);
    v_status := v_result OPERATOR(pg_catalog.->>) 'status';
    IF pg_catalog.jsonb_typeof(v_result OPERATOR(pg_catalog.->) 'status')
          IS DISTINCT FROM 'string'
       OR v_status NOT IN ('answered', 'partial', 'conditional')
       OR pg_catalog.jsonb_typeof(v_result OPERATOR(pg_catalog.->) 'answers')
          IS DISTINCT FROM 'array'
       OR pg_catalog.jsonb_array_length(v_result OPERATOR(pg_catalog.->) 'answers') = 0 THEN
""" + _refuse2("shape") + r"""
    END IF;
    IF (SELECT pg_catalog.array_agg(k ORDER BY k COLLATE "C")
          FROM pg_catalog.jsonb_object_keys(v_result) AS k)
       IS DISTINCT FROM ARRAY['answers', 'status']::text[] THEN
""" + _refuse2("closed_shape", "top") + r"""
    END IF;
    FOR v_answer IN SELECT x.value FROM pg_catalog.jsonb_array_elements(
                        v_result OPERATOR(pg_catalog.->) 'answers') AS x(value) LOOP
        IF pg_catalog.jsonb_typeof(v_answer) IS DISTINCT FROM 'object'
           OR pg_catalog.jsonb_typeof(v_answer OPERATOR(pg_catalog.->) 'finding')
              IS DISTINCT FROM 'string'
           OR pg_catalog.jsonb_typeof(v_answer OPERATOR(pg_catalog.->) 'question_key')
              IS DISTINCT FROM 'string' THEN
""" + _refuse2("shape", "answer") + r"""
        END IF;
        v_key := v_answer OPERATOR(pg_catalog.->>) 'question_key';
        IF NOT (v_requested OPERATOR(pg_catalog.@>) pg_catalog.to_jsonb(v_key)) THEN
""" + _refuse2("answer_unrequested") + r"""
        END IF;
        IF v_answered OPERATOR(pg_catalog.@>) pg_catalog.to_jsonb(v_key) THEN
""" + _refuse2("answer_key") + r"""
        END IF;
        IF EXISTS (SELECT 1 FROM pg_catalog.jsonb_object_keys(v_answer) AS k
                    WHERE k NOT IN ('question_key', 'finding', 'value', 'conditions'))
           OR pg_catalog.jsonb_typeof(v_answer OPERATOR(pg_catalog.->) 'value')
              IS DISTINCT FROM 'object'
           OR (v_answer OPERATOR(pg_catalog.?) 'conditions' AND (
                   pg_catalog.jsonb_typeof(v_answer OPERATOR(pg_catalog.->) 'conditions')
                       IS DISTINCT FROM 'array'
                   OR pg_catalog.jsonb_array_length(v_answer OPERATOR(pg_catalog.->)
                       'conditions') NOT BETWEEN 1 AND 16
                   OR EXISTS (SELECT 1 FROM pg_catalog.jsonb_array_elements(
                                  v_answer OPERATOR(pg_catalog.->) 'conditions') AS c(value)
                               WHERE pg_catalog.jsonb_typeof(c.value) IS DISTINCT FROM 'string'
                                  OR (c.value #>> '{}') OPERATOR(pg_catalog.!~)
                                     '@@CONDITION_RE@@'))) THEN
""" + _refuse2("closed_shape", "answer") + r"""
        END IF;
        v_value := v_answer OPERATOR(pg_catalog.->) 'value';
        IF (SELECT pg_catalog.array_agg(k ORDER BY k COLLATE "C")
              FROM pg_catalog.jsonb_object_keys(v_value) AS k)
           IS DISTINCT FROM ARRAY['kind']::text[]
           OR pg_catalog.jsonb_typeof(v_value OPERATOR(pg_catalog.->) 'kind')
              IS DISTINCT FROM 'string' THEN
""" + _refuse2("closed_shape", "value") + r"""
        END IF;
        v_qtype := v_map OPERATOR(pg_catalog.#>>) ARRAY[v_key, 'type'];
        v_finding := v_answer OPERATOR(pg_catalog.->>) 'finding';
        IF v_finding <> 'inconclusive' AND NOT EXISTS (
               SELECT 1 FROM {schema}.m05_av_findings AS f
                WHERE f.question_type = v_qtype AND f.finding = v_finding) THEN
""" + _refuse2("answer_finding") + r"""
        END IF;
        IF (v_finding = 'conditional') <> (v_answer OPERATOR(pg_catalog.?) 'conditions') THEN
""" + _refuse2("closed_shape", "answer") + r"""
        END IF;
        IF v_finding = 'conditional' THEN
            v_has_conditional := true;
            SELECT pg_catalog.array_agg(pg_catalog.split_part(c.value #>> '{}', '=', 1))
              INTO v_dims
              FROM pg_catalog.jsonb_array_elements(v_answer OPERATOR(pg_catalog.->)
                                                   'conditions') AS c(value);
            IF (SELECT count(*) FROM pg_catalog.unnest(v_dims) AS d)
               <> (SELECT count(DISTINCT d) FROM pg_catalog.unnest(v_dims) AS d) THEN
""" + _refuse2("condition_dimension") + r"""
            END IF;
        END IF;
        v_answered := v_answered OPERATOR(pg_catalog.||) pg_catalog.to_jsonb(v_key);
        v_built := v_built OPERATOR(pg_catalog.||) pg_catalog.jsonb_build_array(
            pg_catalog.jsonb_build_object(
                'question_key', v_answer OPERATOR(pg_catalog.->) 'question_key',
                'finding', v_answer OPERATOR(pg_catalog.->) 'finding',
                'value', pg_catalog.jsonb_build_object(
                    'kind', v_value OPERATOR(pg_catalog.->) 'kind'))
            OPERATOR(pg_catalog.||) CASE WHEN v_answer OPERATOR(pg_catalog.?) 'conditions'
                THEN pg_catalog.jsonb_build_object(
                    'conditions', v_answer OPERATOR(pg_catalog.->) 'conditions')
                ELSE '{}'::jsonb END);
    END LOOP;
    -- status consistency: complete and no conditional -> answered; complete with a
    -- conditional -> conditional; incomplete -> partial (v1r1 section 1)
    IF pg_catalog.jsonb_array_length(v_answered) = pg_catalog.jsonb_array_length(v_requested)
    THEN
        v_computed := CASE WHEN v_has_conditional THEN 'conditional' ELSE 'answered' END;
    ELSE
        v_computed := 'partial';
    END IF;
    IF v_status <> v_computed THEN
""" + _refuse2("status_mismatch") + r"""
    END IF;
    v_result := pg_catalog.jsonb_build_object('status', v_status, 'answers', v_built);
""").replace("@@CONDITION_RE@@", CONDITION_RE)
assert "@@" not in _VALIDATE2

_SETTLE2: Final = r"""
    -- the result is evidence bound to the attempt's own context revision (EXE-08), one row
    -- per answered key with the BOUND question's scope (D1 matches B/N evidence by scope)
    SELECT x.material, x.coverage_version INTO v_ctx FROM {schema}.m05_av_contexts AS x
     WHERE x.appointment_ref = v_ref AND x.revision = v_a.context_revision;
    v_cov_id := v_ctx.material #>> '{coverages,0,coverage_id}';
    FOR v_answer IN SELECT x.value FROM pg_catalog.jsonb_array_elements(
                        v_result OPERATOR(pg_catalog.->) 'answers') AS x(value) LOOP
        v_key := v_answer OPERATOR(pg_catalog.->>) 'question_key';
        v_qtype := COALESCE(v_map OPERATOR(pg_catalog.#>>) ARRAY[v_key, 'type'], 'M');
        v_finding := v_answer OPERATOR(pg_catalog.->>) 'finding';
        v_kind := CASE WHEN v_finding = 'not_participating' THEN 'inconclusive'
                       ELSE v_finding END;
        IF v_key = (v_a.question_key)::text THEN
            v_own_kind := v_kind;
            v_own_type := v_qtype;
            v_own_finding := v_finding;
        END IF;
        v_cond_obj := NULL;
        IF v_answer OPERATOR(pg_catalog.?) 'conditions' THEN
            SELECT pg_catalog.jsonb_object_agg(pg_catalog.split_part(c.value #>> '{}', '=', 1),
                       pg_catalog.split_part(c.value #>> '{}', '=', 2))
              INTO v_cond_obj
              FROM pg_catalog.jsonb_array_elements(v_answer OPERATOR(pg_catalog.->)
                                                   'conditions') AS c(value);
        END IF;
        -- the attempt's own key keeps the slice-1 lineage; additional keys get their own
        v_lineage := 'av:' || (v_attempt)::text
                     || CASE WHEN v_key = (v_a.question_key)::text THEN '' ELSE ':' || v_key END;
        v_got := {schema}.av_append(v_ref, COALESCE(v_ctx.coverage_version, 1),
            v_key, v_qtype, COALESCE(v_cov_id, ''),
            v_ctx.material OPERATOR(pg_catalog.->>) 'patient', v_lineage, 1,
            pg_catalog.jsonb_strip_nulls(pg_catalog.jsonb_build_object(
                'value', pg_catalog.jsonb_strip_nulls(pg_catalog.jsonb_build_object(
                    'kind', v_kind, 'conditions', v_cond_obj)),
                'finding', v_finding,
                'scope', v_map OPERATOR(pg_catalog.#>) ARRAY[v_key, 'scope'],
                'result_status', v_status,
                'observed_at', {schema}.av_iso(v_now), 'source_class', 'payer',
                'environment', 'simulated', 'origin', 'av-' || v_a.operation_ref,
                'upstream_txn', (v_attempt)::text)),
            v_a.context_revision, v_worker);
        v_evidence := v_evidence OPERATOR(pg_catalog.||) pg_catalog.jsonb_build_array(v_got);
    END LOOP;
    UPDATE {schema}.m05_av_attempts
       SET state = 'settled', result = v_result, result_digest = v_digest,
           answered_question_keys = v_answered, reconcile_outcome = v_found, lease_until = NULL,
           terminal_owner = owner, terminal_epoch = lease_epoch, updated_at = v_now
     WHERE attempt_id = v_attempt;
    -- the approved escalation (v1r1 negative N, Codex ba3ce9f finding 3): a NEGATIVE
    -- network answer to the attempt's OWN question - finding `not_participating`, kind
    -- inconclusive - has no automatic loop on this route in this revision: one staff item,
    -- the scope budget exhausted. Any other inconclusive own-question answer settles as
    -- evidence only; the question stays open on its route (the slice-2 disposition).
    IF v_own_kind = 'inconclusive' AND v_own_type = 'N' AND v_own_finding = 'not_participating'
    THEN
        INSERT INTO {schema}.m05_av_retry_budget (operation_identity, appointment_ref,
            question_key, context_revision, operation_ref, updated_at)
        VALUES (v_a.operation_identity, v_ref, v_a.question_key, v_a.context_revision,
                v_a.operation_ref, v_now)
        ON CONFLICT (appointment_ref, question_key, context_revision, operation_ref)
        DO NOTHING;
        UPDATE {schema}.m05_av_retry_budget
           SET exhausted = true, exhausted_reason = 'inconclusive', updated_at = v_now
         WHERE appointment_ref = v_ref AND question_key = v_a.question_key
           AND context_revision = v_a.context_revision AND operation_ref = v_a.operation_ref;
        PERFORM {schema}.av_staff_work(v_attempt, 'inconclusive', v_now);
    END IF;
    PERFORM {schema}.av_audit('settled', v_worker, v_ref, v_attempt, v_a.context_revision,
        v_c.generation, pg_catalog.jsonb_build_object('result_digest', v_digest,
            'via', COALESCE(v_found, 'receive'), 'from_state', v_a.state,
            'evidence', v_evidence, 'answered_question_keys', v_answered));
    RETURN """ + _out(outcome="'settled'") + ";\n"


def _derive_settle_v2(source: str) -> str:
    out = source
    assert out.count(_VALIDATE) == 1 and out.count(_SETTLE_SQL) == 1
    out = out.replace(_VALIDATE, _VALIDATE2).replace(_SETTLE_SQL, _SETTLE2)
    anchor = "    v_built jsonb := '[]'::jsonb;\n"
    assert out.count(anchor) == 1
    return out.replace(anchor, anchor + _V2_DECLARE_EXTRA)


_RECEIVE_V2: Final = _derive_settle_v2(_RECEIVE)
_RECONCILED_V2: Final = _derive_settle_v2(_RECONCILED)

# --- t190 fail_v2: t182 charged to the scope budget -------------------------------------

_FAIL_BUDGET_OLD: Final = """    INSERT INTO {schema}.m05_av_retry_budget (operation_identity, \
appointment_ref, updated_at)
    VALUES (v_a.operation_identity, v_ref, v_now)
    ON CONFLICT (operation_identity) DO NOTHING;
    SELECT b.* INTO v_b FROM {schema}.m05_av_retry_budget AS b
     WHERE b.operation_identity = v_a.operation_identity FOR UPDATE;
"""
_FAIL_BUDGET_NEW: Final = """    INSERT INTO {schema}.m05_av_retry_budget (operation_identity, \
appointment_ref,
        question_key, context_revision, operation_ref, updated_at)
    VALUES (v_a.operation_identity, v_ref, v_a.question_key, v_a.context_revision,
            v_a.operation_ref, v_now)
    ON CONFLICT (appointment_ref, question_key, context_revision, operation_ref) DO NOTHING;
    SELECT b.* INTO v_b FROM {schema}.m05_av_retry_budget AS b
     WHERE b.appointment_ref = v_ref AND b.question_key = v_a.question_key
       AND b.context_revision = v_a.context_revision AND b.operation_ref = v_a.operation_ref
       FOR UPDATE;
"""
_FAIL_WHERE_OLD: Final = "         WHERE operation_identity = v_a.operation_identity;\n"
_FAIL_WHERE_NEW: Final = ("         WHERE appointment_ref = v_ref"
                          " AND question_key = v_a.question_key\n"
                          "           AND context_revision = v_a.context_revision\n"
                          "           AND operation_ref = v_a.operation_ref;\n")


def _derive_fail_v2(source: str) -> str:
    out = source
    assert out.count(_FAIL_BUDGET_OLD) == 1
    out = out.replace(_FAIL_BUDGET_OLD, _FAIL_BUDGET_NEW)
    assert out.count(_FAIL_WHERE_OLD) == 2
    return out.replace(_FAIL_WHERE_OLD, _FAIL_WHERE_NEW)


_FAIL_V2: Final = _derive_fail_v2(_FAIL)

# --- t191 the routing TEST seam (owner-only) -----------------------------------------------

_ROUTING_PARAMS: Final = (("p_config", "jsonb"),)
_ROUTING_BODY: Final = r"""
DECLARE
    v_caps jsonb;
    v_e jsonb;
    v_version integer;
BEGIN
    IF pg_catalog.jsonb_typeof(p_config) IS DISTINCT FROM 'object'
       OR pg_catalog.jsonb_typeof(p_config -> 'capabilities') IS DISTINCT FROM 'array'
       OR EXISTS (SELECT 1 FROM pg_catalog.jsonb_object_keys(p_config) AS k
                   WHERE k NOT IN ('capabilities', 'permissions', 'readiness',
                                   'schema_version', 'attribution')) THEN
        RETURN pg_catalog.jsonb_build_object('schema_version', 1, 'outcome', 'invalid');
    END IF;
    v_caps := p_config -> 'capabilities';
    FOR v_e IN SELECT x.value FROM pg_catalog.jsonb_array_elements(v_caps) AS x(value) LOOP
        IF pg_catalog.jsonb_typeof(v_e) IS DISTINCT FROM 'object'
           OR (v_e ->> 'capability_key') IS NULL
           OR (v_e ->> 'capability_key') NOT IN (@@CAPABILITIES@@)
           OR (v_e ->> 'operation_ref') IS NULL
           OR (v_e ->> 'operation_ref') NOT IN (@@OPERATIONS@@)
           OR NOT EXISTS (SELECT 1 FROM {schema}.m05_av_catalog_answers AS c
                           WHERE c.operation_ref = v_e ->> 'operation_ref'
                             AND c.capability_key = v_e ->> 'capability_key')
           OR (v_e ? 'execution_mode'
               AND (v_e ->> 'execution_mode') NOT IN ('automatic', 'staff_assisted'))
           OR (v_e ? 'payer' AND pg_catalog.jsonb_typeof(v_e -> 'payer') <> 'string')
           OR EXISTS (SELECT 1 FROM pg_catalog.jsonb_object_keys(v_e) AS k
                       WHERE k NOT IN ('capability_key', 'operation_ref', 'payer',
                                       'execution_mode')) THEN
            RETURN pg_catalog.jsonb_build_object('schema_version', 1, 'outcome', 'invalid');
        END IF;
    END LOOP;
    IF p_config ? 'permissions' AND (
           pg_catalog.jsonb_typeof(p_config -> 'permissions') IS DISTINCT FROM 'array'
           OR EXISTS (SELECT 1 FROM pg_catalog.jsonb_array_elements(p_config -> 'permissions')
                          AS x(value)
                       WHERE pg_catalog.jsonb_typeof(x.value) <> 'string'
                          OR (x.value #>> '{}') !~ '^[A-Z_]{1,32}$')) THEN
        RETURN pg_catalog.jsonb_build_object('schema_version', 1, 'outcome', 'invalid');
    END IF;
    IF p_config ? 'readiness'
       AND pg_catalog.jsonb_typeof(p_config -> 'readiness') IS DISTINCT FROM 'object' THEN
        RETURN pg_catalog.jsonb_build_object('schema_version', 1, 'outcome', 'invalid');
    END IF;
    SELECT s.restrictions_version INTO v_version FROM {schema}.m05_av_settings AS s FOR UPDATE;
    UPDATE {schema}.m05_av_settings
       SET capabilities = v_caps,
           permissions = COALESCE(p_config -> 'permissions', permissions),
           readiness = COALESCE(p_config -> 'readiness', readiness),
           restrictions_version = v_version OPERATOR(pg_catalog.+) 1;
    RETURN pg_catalog.jsonb_build_object('schema_version', 1, 'outcome', 'applied',
        'restrictions_version', v_version OPERATOR(pg_catalog.+) 1);
END;
""".replace("@@CAPABILITIES@@", _CAPABILITIES).replace("@@OPERATIONS@@", _OPERATIONS)
assert "@@" not in _ROUTING_BODY

# --- registration -------------------------------------------------------------------------

GATEWAYS: Final = (
    ("t187_m05_av_claim_v3", "m05_av_claim_v3", _CLAIM_V3),
    ("t188_m05_av_receive_v2", "m05_av_receive_v2", _RECEIVE_V2),
    ("t189_m05_av_reconciled_v2", "m05_av_reconciled_v2", _RECONCILED_V2),
    ("t190_m05_av_fail_v2", "m05_av_fail_v2", _FAIL_V2),
)
SEAMS: Final = (
    ("t191_m05_av_test_routing_put", "m05_av_test_routing_put", _ROUTING_PARAMS, _ROUTING_BODY),
)

_ALL: Final[dict[str, str | UnitDefinition]] = {
    MIGRATION_ID: T186_SQL,
    **{mid: _definition(name, "volatile", body, RUNTIME_ROLE) for mid, name, body in GATEWAYS},
    **{mid: _typed(name, params, "jsonb", "volatile", body)
       for mid, name, params, body in SEAMS},
}

D3B3_TENANT_MIGRATIONS: Final[UnitDefinitions] = MappingProxyType(dict(sorted(_ALL.items())))
D3B3_INSTALLED_STATE_PROFILES: Final = MappingProxyType({
    **{mid: _profile(name, "volatile", RUNTIME_ROLE) for mid, name, _body in GATEWAYS},
    **{mid: _typed_profile(name, params, "jsonb", "volatile")
       for mid, name, params, _body in SEAMS},
})
__all__ = ["CLAIM_V3_REFUSALS", "D3B3_INSTALLED_STATE_PROFILES", "D3B3_TENANT_MIGRATIONS",
           "FAILURE_CLASSES", "FINDINGS", "TYPE_PERMISSION", "WORK_REASONS_V3"]
