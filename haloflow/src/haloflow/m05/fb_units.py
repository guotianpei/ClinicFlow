"""B11 in-context feedback, checkpoint FB-A: per-tenant units t255..t260. SYNTHETIC ONLY.

Governing: contract `claude_b11-feedback-architecture-test-plan-v1r4-2027-01-01.md` (sections
1, 2, 4.1, 5, 6; Codex ALIGN 24309fc5, FB-A red frozen at de76f65). Composed behind
`include_fb` on the voice-vbc chain (t254), target 260.

- t255 `m05_fb_tables` (migrator SQL): `m05_fb_feedback` and `m05_fb_events`, the retention
  CHECK (section 2: reference and workflow columns NULL for the non-diagnostic categories), the
  due CHECK, and the DEFERRABLE INITIALLY DEFERRED constraint trigger that refuses an event of a
  non-diagnostic feedback at COMMIT (SQLSTATE 23514, message naming non-diagnostic). The runtime
  role holds no table privilege; the M05 owner holds SELECT and INSERT only.
- t256 `m05_el_case_view_v2(uuid)` (M05 owner, STABLE, EXECUTE to the runtime): exactly t121's
  body (t121 is untouched) plus `subject` {case_id, case_version, note_cutoff_seq,
  verification_id, attempt_id} computed in the same statement snapshot as the summary.
- t257 `m05_fb_review_due(timestamptz, text)` (migrator SQL, IMMUTABLE SQL helper, owner only):
  23:59 clinic-local on the next Monday-Friday date after the local submission date.
- t258 `m05_fb_receipt_v1(jsonb)` (M05 owner, EXECUTE to the runtime): tenant bound, then the
  (staff, key) advisory lock, then the AUTHORITATIVE standing read in a fresh statement after
  the lock (section 4.1, FBA-R1), then the lookup: new | replayed | conflict.
- t259 `m05_fb_submit_v1(jsonb)` (M05 owner, EXECUTE to the runtime): tenant bound, standing
  re-read, subject relations, retention matrix, due, insert (still under the advisory lock).
- t260 `m05_fb_principal_v1(uuid)` (STAFF owner, VOLATILE, EXECUTE to the M05 owner only): the
  tenant binding (this schema's tenant in shared.tenants equals app.tenant_id; the staff
  owner's alembic 009 read) and the section 4.1 standing predicate over m01_staff /
  m01_staff_followup_access / m01_staff_roles, which the M05 owner cannot read. Unit id
  `t260_m05_fb_execute_closure` is kept (frozen test pin); every FB function closes PUBLIC in
  its own unit, so the closure is this helper: the only path from FB code to staff standing
  and tenant identity. t258/t259 call it at execution (the FX3 t139 -> t140 precedent); no
  tenant runs FB code below 260.
"""

from __future__ import annotations

import hashlib
import re
from types import MappingProxyType
from typing import Final

from haloflow.m01.provisioning.roles import RUNTIME_ROLE
from haloflow.m01.provisioning.units import UnitDefinition, UnitDefinitions
from haloflow.m01.staff import units as staff_units
from haloflow.m02.roles import M05_OWNER_ROLE
from haloflow.m05 import gateways as _gw
from haloflow.m05.eligibility_case_units import _VIEW_BODY as _T121_BODY
from haloflow.m05.intake_units import _definition as _typed
from haloflow.m05.intake_units import _profile as _typed_profile
from haloflow.m05.vbc_units import VBC_OPS_TARGET as BASELINE_TARGET

FB_TARGET: Final = 260
TABLES_ID: Final = "t255_m05_fb_tables"
VIEW_V2_ID: Final = "t256_m05_el_case_view_v2"
REVIEW_DUE_ID: Final = "t257_m05_fb_review_due"
RECEIPT_ID: Final = "t258_m05_fb_receipt_v1"
SUBMIT_ID: Final = "t259_m05_fb_submit_v1"
PRINCIPAL_ID: Final = "t260_m05_fb_execute_closure"

VIEW_V2_NAME: Final = "m05_el_case_view_v2"
RECEIPT_NAME: Final = "m05_fb_receipt_v1"
SUBMIT_NAME: Final = "m05_fb_submit_v1"
PRINCIPAL_NAME: Final = "m05_fb_principal_v1"

CATEGORIES: Final = ("wrong", "difficult", "automate", "missing", "works", "other")
DIAGNOSTIC: Final = ("wrong", "difficult", "automate")
ENTRY_POINTS: Final = ("header", "contextual")
SCREENS: Final = ("items_list", "item_view", "fax_list", "fax_view", "el_item_view")
SUBJECT_LABEL: Final = "Eligibility verification · Assessment result"
WORKFLOW_TYPE: Final = "eligibility"
WORKFLOW_STEP: Final = "assessment_result"
MAX_EVENTS: Final = 5
#: the refusal the deferred trigger raises at COMMIT (contract v1r4 section 2)
EVENT_REFUSAL: Final = "fb event for non-diagnostic feedback"
TENANT_MISMATCH: Final = "tenant mismatch"


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


# --- t255 tables ---------------------------------------------------------------------------

T255_SQL: Final = r"""
-- t255:step:tables
CREATE TABLE {schema}.m05_fb_feedback (
    feedback_id uuid PRIMARY KEY,
    -- canonical lowercase UUID text (the context principal id, exactly as the service has it)
    staff_id text NOT NULL
        CHECK (staff_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'),
    staff_role text NOT NULL CHECK (staff_role IN ('staff', 'supervisor', 'clinic_admin')),
    submission_key uuid NOT NULL,
    content_digest char(64) NOT NULL CHECK (content_digest ~ '^[0-9a-f]{64}$'),
    category text NOT NULL CHECK (category IN (__CATEGORIES__)),
    comment text CHECK (comment IS NULL OR char_length(comment) <= 500),
    entry_point text NOT NULL CHECK (entry_point IN (__ENTRY_POINTS__)),
    screen text NOT NULL CHECK (screen IN (__SCREENS__)),
    app_version text NOT NULL CHECK (char_length(app_version) BETWEEN 1 AND 64),
    submitted_at timestamptz NOT NULL,
    subject_label text CHECK (subject_label IS NULL OR subject_label = '__LABEL__'),
    workflow_type text CHECK (workflow_type IS NULL OR workflow_type = '__WTYPE__'),
    workflow_step text CHECK (workflow_step IS NULL OR workflow_step = '__WSTEP__'),
    reason_code text CHECK (reason_code IS NULL OR char_length(reason_code) BETWEEN 1 AND 64),
    item_id uuid,
    case_id uuid,
    verification_id uuid,
    attempt_id uuid,
    note_cutoff_seq integer CHECK (note_cutoff_seq IS NULL OR note_cutoff_seq >= 1),
    context_state text NOT NULL CHECK (context_state IN ('bound', 'expired', 'none')),
    reference_state text NOT NULL
        CHECK (reference_state IN ('available', 'unavailable', 'none')),
    review_due_at timestamptz,
    due_state text CHECK (due_state IS NULL OR due_state IN ('scheduled', 'no_zone')),
    status text NOT NULL CHECK (status IN ('new')),
    CONSTRAINT m05_fb_feedback_key UNIQUE (staff_id, submission_key),
    -- section 2: the three non-diagnostic categories keep no reference and no workflow detail
    CONSTRAINT m05_fb_feedback_retention CHECK (
        category IN (__DIAGNOSTIC__)
        OR (item_id IS NULL AND case_id IS NULL AND verification_id IS NULL
            AND attempt_id IS NULL AND note_cutoff_seq IS NULL AND workflow_type IS NULL
            AND workflow_step IS NULL AND reason_code IS NULL)),
    -- section 5.4: only Something is wrong has a due; scheduled iff a due time exists
    CONSTRAINT m05_fb_feedback_due CHECK (
        CASE WHEN category = 'wrong'
             THEN due_state IS NOT NULL AND (due_state = 'scheduled') = (review_due_at IS NOT NULL)
             ELSE due_state IS NULL AND review_due_at IS NULL END)
);
CREATE TABLE {schema}.m05_fb_events (
    feedback_id uuid NOT NULL REFERENCES {schema}.m05_fb_feedback (feedback_id),
    ord integer NOT NULL CHECK (ord BETWEEN 1 AND 5),
    seq integer NOT NULL CHECK (seq >= 1),
    kind text NOT NULL,
    class text,
    reason text,
    created_at timestamptz NOT NULL,
    PRIMARY KEY (feedback_id, ord)
);

-- t255:step:trigger
CREATE FUNCTION {schema}.m05_fb_events_guard() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM {schema}.m05_fb_feedback AS f
                    WHERE f.feedback_id = NEW.feedback_id
                      AND f.category IN (__DIAGNOSTIC__)) THEN
        RAISE EXCEPTION USING ERRCODE = '23514', MESSAGE = '__EVENT_REFUSAL__';
    END IF;
    RETURN NULL;
END;
$body$;
REVOKE ALL ON FUNCTION {schema}.m05_fb_events_guard() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER m05_fb_events_diagnostic
    AFTER INSERT OR UPDATE ON {schema}.m05_fb_events
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION {schema}.m05_fb_events_guard();

-- t255:step:grants
REVOKE ALL ON {schema}.m05_fb_feedback, {schema}.m05_fb_events FROM haloflow_runtime;
GRANT SELECT, INSERT ON {schema}.m05_fb_feedback, {schema}.m05_fb_events TO haloflow_m05_owner;
""".replace("__CATEGORIES__", _in(CATEGORIES)).replace("__DIAGNOSTIC__", _in(DIAGNOSTIC)) \
    .replace("__ENTRY_POINTS__", _in(ENTRY_POINTS)).replace("__SCREENS__", _in(SCREENS)) \
    .replace("__LABEL__", SUBJECT_LABEL).replace("__WTYPE__", WORKFLOW_TYPE) \
    .replace("__WSTEP__", WORKFLOW_STEP).replace("__EVENT_REFUSAL__", EVENT_REFUSAL)

# --- t256 case view v2 (t121 body plus the subject, same snapshot) -------------------------


def _v2_body() -> str:
    body = _T121_BODY
    pairs = (
        ("    v_notes jsonb;\nBEGIN",
         "    v_notes jsonb;\n    v_attempt uuid;\n    v_cutoff integer;\nBEGIN"),
        ("        SELECT a.answer INTO v_answer FROM {schema}.m05_el_attempts AS a",
         "        SELECT a.answer, a.attempt_id INTO v_answer, v_attempt"
         " FROM {schema}.m05_el_attempts AS a"),
        ("    RETURN pg_catalog.jsonb_build_object('schema_version', 1,\n        'item_id',",
         "    SELECT pg_catalog.max(n.seq) INTO v_cutoff\n"
         "      FROM {schema}.m05_el_case_notes AS n WHERE n.case_id = v_case.case_id;\n"
         "    RETURN pg_catalog.jsonb_build_object('schema_version', 1,\n        'item_id',"),
        ("'summary', v_summary, 'notes', v_notes);",
         "'summary', v_summary, 'notes', v_notes,\n"
         "        'subject', pg_catalog.jsonb_build_object(\n"
         "            'case_id', v_case.case_id::text, 'case_version', v_case.case_version,\n"
         "            'note_cutoff_seq', v_cutoff, 'verification_id', v_vid::text,\n"
         "            'attempt_id', v_attempt::text));"),
    )
    for old, new in pairs:
        assert body.count(old) == 1, old
        body = body.replace(old, new)
    return body


VIEW_V2_BODY: Final = _v2_body()
_VIEW_PARAMS: Final = (("p_item_id", "uuid"),)

# --- t257 review due ----------------------------------------------------------------------

T257_SQL: Final = r"""
-- t257:step:function
CREATE FUNCTION {schema}.m05_fb_review_due(p_submitted timestamptz, p_zone text)
    RETURNS timestamptz
    LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SECURITY INVOKER
    SET search_path = pg_catalog, pg_temp
    AS $body$
    SELECT pg_catalog.timezone(p_zone, (d.next_day + time '23:59')::timestamp)
      FROM (SELECT l.local_day + CASE pg_catalog.date_part('isodow', l.local_day)::integer
                                     WHEN 5 THEN 3 WHEN 6 THEN 2 ELSE 1 END AS next_day
              FROM (SELECT (pg_catalog.timezone(p_zone, p_submitted))::date AS local_day) AS l
           ) AS d
$body$;
REVOKE ALL ON FUNCTION {schema}.m05_fb_review_due(timestamptz, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION {schema}.m05_fb_review_due(timestamptz, text) TO haloflow_m05_owner;
"""

# --- t260 principal helper (staff owner) ---------------------------------------------------

PRINCIPAL_BODY: Final = r"""
DECLARE
    v_setting text;
    v_tenant text;
    v_status text;
    v_read boolean;
    v_supervisor boolean;
    v_admin boolean;
BEGIN
    v_setting := pg_catalog.current_setting('app.tenant_id', true);
    SELECT t.tenant_id INTO v_tenant FROM shared.tenants AS t WHERE t.schema_key = '{schema}';
    IF NOT FOUND OR v_setting IS NULL OR v_tenant IS DISTINCT FROM v_setting THEN
        RETURN pg_catalog.jsonb_build_object('tenant_bound', false, 'submit', false,
                                             'role', NULL);
    END IF;
    IF p_staff_id IS NULL THEN
        RETURN pg_catalog.jsonb_build_object('tenant_bound', true, 'submit', false,
                                             'role', NULL);
    END IF;
    SELECT s.status INTO v_status FROM {schema}.m01_staff AS s WHERE s.staff_id = p_staff_id;
    SELECT EXISTS (SELECT 1 FROM {schema}.m01_staff_followup_access AS a
                    WHERE a.staff_id = p_staff_id AND a.access = 'read') INTO v_read;
    SELECT EXISTS (SELECT 1 FROM {schema}.m01_staff_roles AS r
                    WHERE r.staff_id = p_staff_id AND r.role = 'supervisor') INTO v_supervisor;
    SELECT EXISTS (SELECT 1 FROM {schema}.m01_staff_roles AS r
                    WHERE r.staff_id = p_staff_id AND r.role = 'clinic_admin') INTO v_admin;
    IF v_status IS DISTINCT FROM 'active' OR NOT (v_read OR v_supervisor OR v_admin) THEN
        RETURN pg_catalog.jsonb_build_object('tenant_bound', true, 'submit', false,
                                             'role', NULL);
    END IF;
    RETURN pg_catalog.jsonb_build_object('tenant_bound', true, 'submit', true,
        'role', CASE WHEN v_admin THEN 'clinic_admin' WHEN v_supervisor THEN 'supervisor'
                     ELSE 'staff' END);
END;
"""
_PRINCIPAL_PARAMS: Final = (("p_staff_id", "uuid"),)

# --- shared fragments for t258 / t259 ------------------------------------------------------

_UUID_RE: Final = "^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
_ANY_UUID_RE: Final = "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
_OPT_UUID_RE: Final = "^([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})?$"

# First statement of both gateways: the tenant binding, before any read or write.
_TENANT_BOUND: Final = r"""
    IF NOT ({schema}.m05_fb_principal_v1(NULL::uuid)
            OPERATOR(pg_catalog.->>) 'tenant_bound')::boolean THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = '""" + TENANT_MISMATCH + r"""';
    END IF;
"""


def _refuse(code: str) -> str:
    return f"RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = '{code}';"


_KEY_FIELDS: Final = r"""
    IF pg_catalog.jsonb_typeof(p_command) IS DISTINCT FROM 'object'
       OR (p_command OPERATOR(pg_catalog.->) 'schema_version') IS DISTINCT FROM '1'::jsonb
       OR pg_catalog.jsonb_typeof(p_command OPERATOR(pg_catalog.->) 'staff_id')
          IS DISTINCT FROM 'string'
       OR (p_command OPERATOR(pg_catalog.->>) 'staff_id') OPERATOR(pg_catalog.!~) '""" \
    + _ANY_UUID_RE + r"""'
       OR pg_catalog.jsonb_typeof(p_command OPERATOR(pg_catalog.->) 'submission_key')
          IS DISTINCT FROM 'string'
       OR (p_command OPERATOR(pg_catalog.->>) 'submission_key') OPERATOR(pg_catalog.!~) '""" \
    + _UUID_RE + r"""'
       OR pg_catalog.jsonb_typeof(p_command OPERATOR(pg_catalog.->) 'content_digest')
          IS DISTINCT FROM 'string'
       OR (p_command OPERATOR(pg_catalog.->>) 'content_digest')
          OPERATOR(pg_catalog.!~) '^[0-9a-f]{64}$' THEN
        """ + _refuse("MALFORMED") + r"""
    END IF;
    v_staff := (p_command OPERATOR(pg_catalog.->>) 'staff_id')::uuid;
    v_key := (p_command OPERATOR(pg_catalog.->>) 'submission_key')::uuid;
    v_digest := p_command OPERATOR(pg_catalog.->>) 'content_digest';
"""

_LOCK: Final = r"""
    PERFORM pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(
        'm05_fb_receipt:' OPERATOR(pg_catalog.||) v_staff::text
        OPERATOR(pg_catalog.||) ':' OPERATOR(pg_catalog.||) v_key::text, 0));
"""

# The authoritative standing read: a fresh statement (the helper is VOLATILE, so under READ
# COMMITTED it sees every commit that happened while this transaction waited on the lock).
_STANDING: Final = r"""
    v_principal := {schema}.m05_fb_principal_v1(v_staff);
    IF NOT (v_principal OPERATOR(pg_catalog.->>) 'tenant_bound')::boolean THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = '""" + TENANT_MISMATCH + r"""';
    END IF;
    IF NOT (v_principal OPERATOR(pg_catalog.->>) 'submit')::boolean THEN
        """ + _refuse("STANDING_REFUSED") + r"""
    END IF;
"""

# --- t258 receipt -------------------------------------------------------------------------

RECEIPT_BODY: Final = r"""
DECLARE
    v_staff uuid;
    v_key uuid;
    v_digest text;
    v_principal jsonb;
    v_row record;
BEGIN""" + _TENANT_BOUND + r"""
    IF (SELECT pg_catalog.array_agg(k ORDER BY k)
          FROM pg_catalog.jsonb_object_keys(
              CASE WHEN pg_catalog.jsonb_typeof(p_command) = 'object' THEN p_command
                   ELSE '{}'::jsonb END) AS k)
       IS DISTINCT FROM ARRAY['content_digest', 'schema_version', 'staff_id',
                              'submission_key']::text[] THEN
        """ + _refuse("MALFORMED") + r"""
    END IF;""" + _KEY_FIELDS + _LOCK + _STANDING + r"""
    SELECT f.content_digest, f.category INTO v_row
      FROM {schema}.m05_fb_feedback AS f
     WHERE f.staff_id = v_staff::text AND f.submission_key = v_key;
    IF NOT FOUND THEN
        RETURN pg_catalog.jsonb_build_object('schema_version', 1, 'outcome', 'new');
    END IF;
    IF v_row.content_digest = v_digest THEN
        RETURN pg_catalog.jsonb_build_object('schema_version', 1, 'outcome', 'replayed',
                                             'category', v_row.category);
    END IF;
    RETURN pg_catalog.jsonb_build_object('schema_version', 1, 'outcome', 'conflict');
END;
"""

# --- t259 submit --------------------------------------------------------------------------

_SUBMIT_KEYS: Final = ("app_version", "category", "comment", "content_digest", "context_state",
                       "entry_point", "schema_version", "screen", "staff_id", "subject",
                       "submission_key")
_SUBJECT_KEYS: Final = ("attempt_id", "case_id", "case_version", "item_id", "note_cutoff_seq",
                        "verification_id")

SUBMIT_BODY: Final = (r"""
DECLARE
    v_staff uuid;
    v_key uuid;
    v_digest text;
    v_principal jsonb;
    v_category text;
    v_comment text;
    v_entry text;
    v_screen text;
    v_version text;
    v_context text;
    v_subject jsonb;
    v_item uuid;
    v_case_id uuid;
    v_case_version integer;
    v_vid uuid;
    v_attempt uuid;
    v_cutoff integer;
    v_case record;
    v_max integer;
    v_ref text;
    v_label text;
    v_wtype text;
    v_wstep text;
    v_reason text;
    v_zone text;
    v_due timestamptz;
    v_due_state text;
    v_now timestamptz;
    v_id uuid;
    v_row record;
    v_keep_refs boolean;
BEGIN""" + _TENANT_BOUND + r"""
    IF (SELECT pg_catalog.array_agg(k ORDER BY k)
          FROM pg_catalog.jsonb_object_keys(
              CASE WHEN pg_catalog.jsonb_typeof(p_command) = 'object' THEN p_command
                   ELSE '{}'::jsonb END) AS k)
       IS DISTINCT FROM ARRAY[__SUBMIT_KEYS__]::text[] THEN
        """ + _refuse("MALFORMED") + r"""
    END IF;""" + _KEY_FIELDS + r"""
    v_category := p_command OPERATOR(pg_catalog.->>) 'category';
    v_comment := p_command OPERATOR(pg_catalog.->>) 'comment';
    v_entry := p_command OPERATOR(pg_catalog.->>) 'entry_point';
    v_screen := p_command OPERATOR(pg_catalog.->>) 'screen';
    v_version := p_command OPERATOR(pg_catalog.->>) 'app_version';
    v_context := p_command OPERATOR(pg_catalog.->>) 'context_state';
    v_subject := p_command OPERATOR(pg_catalog.->) 'subject';
    IF v_category IS NULL OR v_category NOT IN (__CATEGORIES__)
       OR v_entry IS NULL OR v_entry NOT IN (__ENTRY_POINTS__)
       OR v_screen IS NULL OR v_screen NOT IN (__SCREENS__)
       OR v_version IS NULL OR v_context IS NULL OR v_context NOT IN ('bound', 'expired', 'none')
       OR pg_catalog.jsonb_typeof(p_command OPERATOR(pg_catalog.->) 'comment')
          NOT IN ('string', 'null')
       OR (v_context = 'bound') IS DISTINCT FROM
          (pg_catalog.jsonb_typeof(v_subject) = 'object')
       OR (v_context = 'bound' AND v_entry <> 'contextual')
       OR (v_context = 'expired' AND v_entry <> 'contextual')
       OR (v_context = 'none' AND v_entry <> 'header') THEN
        """ + _refuse("MALFORMED") + r"""
    END IF;""" + _STANDING + r"""
    v_label := CASE WHEN v_entry = 'contextual' THEN '__LABEL__' END;
    v_ref := 'none';
    v_keep_refs := v_category IN (__DIAGNOSTIC__);
    IF v_context = 'bound' THEN
        IF (SELECT pg_catalog.array_agg(k ORDER BY k)
              FROM pg_catalog.jsonb_object_keys(v_subject) AS k)
           IS DISTINCT FROM ARRAY[__SUBJECT_KEYS__]::text[]
           OR pg_catalog.jsonb_typeof(v_subject OPERATOR(pg_catalog.->) 'item_id')
              IS DISTINCT FROM 'string'
           OR pg_catalog.jsonb_typeof(v_subject OPERATOR(pg_catalog.->) 'case_id')
              IS DISTINCT FROM 'string'
           OR pg_catalog.jsonb_typeof(v_subject OPERATOR(pg_catalog.->) 'case_version')
              IS DISTINCT FROM 'number'
           OR pg_catalog.jsonb_typeof(v_subject OPERATOR(pg_catalog.->) 'note_cutoff_seq')
              IS DISTINCT FROM 'number'
           OR pg_catalog.jsonb_typeof(v_subject OPERATOR(pg_catalog.->) 'verification_id')
              NOT IN ('string', 'null')
           OR pg_catalog.jsonb_typeof(v_subject OPERATOR(pg_catalog.->) 'attempt_id')
              NOT IN ('string', 'null')
           OR (v_subject OPERATOR(pg_catalog.->>) 'item_id') OPERATOR(pg_catalog.!~) '""" \
    + _ANY_UUID_RE + r"""'
           OR (v_subject OPERATOR(pg_catalog.->>) 'case_id') OPERATOR(pg_catalog.!~) '""" \
    + _ANY_UUID_RE + r"""'
           OR COALESCE(v_subject OPERATOR(pg_catalog.->>) 'verification_id', '')
              OPERATOR(pg_catalog.!~) '""" + _OPT_UUID_RE + r"""'
           OR COALESCE(v_subject OPERATOR(pg_catalog.->>) 'attempt_id', '')
              OPERATOR(pg_catalog.!~) '""" + _OPT_UUID_RE + r"""'
           OR (v_subject OPERATOR(pg_catalog.->>) 'case_version') OPERATOR(pg_catalog.!~)
              '^[0-9]{1,9}$'
           OR (v_subject OPERATOR(pg_catalog.->>) 'note_cutoff_seq') OPERATOR(pg_catalog.!~)
              '^[0-9]{1,9}$' THEN
            """ + _refuse("SUBJECT_INVALID") + r"""
        END IF;
        v_item := (v_subject OPERATOR(pg_catalog.->>) 'item_id')::uuid;
        v_case_id := (v_subject OPERATOR(pg_catalog.->>) 'case_id')::uuid;
        v_case_version := (v_subject OPERATOR(pg_catalog.->>) 'case_version')::integer;
        v_vid := (v_subject OPERATOR(pg_catalog.->>) 'verification_id')::uuid;
        v_attempt := (v_subject OPERATOR(pg_catalog.->>) 'attempt_id')::uuid;
        v_cutoff := (v_subject OPERATOR(pg_catalog.->>) 'note_cutoff_seq')::integer;
        -- section 1 item 3: the subject is real in THIS schema (another clinic's item is not
        -- found here); each relation is checked on its own
        -- the token's case (every later relation is evaluated on it), then item -> case alone
        SELECT c.case_id, c.item_id, c.appointment_ref, c.case_version INTO v_case
          FROM {schema}.m05_el_cases AS c WHERE c.case_id = v_case_id;
        IF NOT FOUND OR v_case.item_id IS DISTINCT FROM v_item THEN
            """ + _refuse("SUBJECT_INVALID") + r"""
        END IF;
        IF v_case_version < 1 OR v_case_version > v_case.case_version THEN
            """ + _refuse("SUBJECT_INVALID") + r"""
        END IF;
        SELECT pg_catalog.max(n.seq) INTO v_max
          FROM {schema}.m05_el_case_notes AS n WHERE n.case_id = v_case_id;
        IF v_max IS NULL OR v_cutoff < 1 OR v_cutoff > v_max THEN
            """ + _refuse("SUBJECT_INVALID") + r"""
        END IF;
        IF v_vid IS NOT NULL AND NOT EXISTS (
               SELECT 1 FROM {schema}.m05_el_verifications AS v
                WHERE v.verification_id = v_vid
                  AND v.appointment_ref = v_case.appointment_ref) THEN
            """ + _refuse("SUBJECT_INVALID") + r"""
        END IF;
        IF v_attempt IS NOT NULL AND (v_vid IS NULL OR NOT EXISTS (
               SELECT 1 FROM {schema}.m05_el_attempts AS a
                WHERE a.attempt_id = v_attempt AND a.verification_id = v_vid)) THEN
            """ + _refuse("SUBJECT_INVALID") + r"""
        END IF;
        IF v_keep_refs THEN
            v_ref := CASE WHEN v_vid IS NOT NULL AND v_attempt IS NOT NULL
                          THEN 'available' ELSE 'unavailable' END;
            v_wtype := '__WTYPE__';
            v_wstep := '__WSTEP__';
            -- section 1 item 4a: the reason of the latest bound-case note at or before the
            -- cutoff (the note the displayed result was read from), never the latest case state
            SELECT n.reason INTO v_reason
              FROM {schema}.m05_el_case_notes AS n
             WHERE n.case_id = v_case_id AND n.seq <= v_cutoff
             ORDER BY n.seq DESC LIMIT 1;
        END IF;
    END IF;
    v_now := pg_catalog.clock_timestamp();
    IF v_category = 'wrong' THEN
        SELECT s.clinic_tz INTO v_zone FROM {schema}.m05_reminder_settings AS s LIMIT 1;
        IF v_zone IS NULL THEN
            v_due := NULL;
            v_due_state := 'no_zone';
        ELSE
            v_due := {schema}.m05_fb_review_due(v_now, v_zone);
            v_due_state := 'scheduled';
        END IF;
    END IF;
    v_id := pg_catalog.gen_random_uuid();
    INSERT INTO {schema}.m05_fb_feedback (feedback_id, staff_id, staff_role, submission_key,
        content_digest, category, comment, entry_point, screen, app_version, submitted_at,
        subject_label, workflow_type, workflow_step, reason_code, item_id, case_id,
        verification_id, attempt_id, note_cutoff_seq, context_state, reference_state,
        review_due_at, due_state, status)
    VALUES (v_id, v_staff::text, v_principal OPERATOR(pg_catalog.->>) 'role', v_key, v_digest,
        v_category, v_comment, v_entry, v_screen, v_version, v_now, v_label,
        CASE WHEN v_ref <> 'none' THEN v_wtype END, CASE WHEN v_ref <> 'none' THEN v_wstep END,
        CASE WHEN v_ref <> 'none' THEN v_reason END,
        CASE WHEN v_ref <> 'none' THEN v_item END, CASE WHEN v_ref <> 'none' THEN v_case_id END,
        CASE WHEN v_ref <> 'none' THEN v_vid END, CASE WHEN v_ref <> 'none' THEN v_attempt END,
        CASE WHEN v_ref <> 'none' THEN v_cutoff END, v_context, v_ref, v_due, v_due_state, 'new')
    ON CONFLICT (staff_id, submission_key) DO NOTHING;
    IF NOT FOUND THEN
        -- defence only (the advisory lock serializes the key): the stored row decides
        SELECT f.content_digest, f.category INTO v_row FROM {schema}.m05_fb_feedback AS f
         WHERE f.staff_id = v_staff::text AND f.submission_key = v_key;
        IF v_row.content_digest = v_digest THEN
            RETURN pg_catalog.jsonb_build_object('schema_version', 1, 'outcome', 'replayed',
                                                 'category', v_row.category);
        END IF;
        """ + _refuse("KEY_CONFLICT") + r"""
    END IF;
    IF v_ref <> 'none' THEN
        -- section 1 item 4: this case's notes up to the cutoff, newest first, at most 5; safe
        -- metadata only; other cases and later notes are excluded by relation
        INSERT INTO {schema}.m05_fb_events (feedback_id, ord, seq, kind, class, reason,
                                            created_at)
        SELECT v_id, pg_catalog.row_number() OVER (ORDER BY n.seq DESC), n.seq, n.kind,
               n.class, n.reason, n.created_at
          FROM (SELECT * FROM {schema}.m05_el_case_notes AS x
                 WHERE x.case_id = v_case_id AND x.seq <= v_cutoff
                 ORDER BY x.seq DESC LIMIT 5) AS n;
    END IF;
    RETURN pg_catalog.jsonb_build_object('schema_version', 1, 'outcome', 'stored',
                                         'category', v_category);
END;
""").replace("__SUBMIT_KEYS__", _in(_SUBMIT_KEYS)).replace("__SUBJECT_KEYS__", _in(_SUBJECT_KEYS)) \
    .replace("__CATEGORIES__", _in(CATEGORIES)).replace("__DIAGNOSTIC__", _in(DIAGNOSTIC)) \
    .replace("__ENTRY_POINTS__", _in(ENTRY_POINTS)).replace("__SCREENS__", _in(SCREENS)) \
    .replace("__LABEL__", SUBJECT_LABEL).replace("__WTYPE__", WORKFLOW_TYPE) \
    .replace("__WSTEP__", WORKFLOW_STEP)

_JSONB: Final = (("p_command", "jsonb"),)


def _sha(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


_ALL: Final[dict[str, str | UnitDefinition]] = {
    TABLES_ID: T255_SQL,
    VIEW_V2_ID: _gw._definition(VIEW_V2_NAME, _VIEW_PARAMS, "stable", VIEW_V2_BODY,
                                _sha(VIEW_V2_BODY)),
    REVIEW_DUE_ID: T257_SQL,
    RECEIPT_ID: _typed(RECEIPT_NAME, _JSONB, "volatile", RECEIPT_BODY, True),
    SUBMIT_ID: _typed(SUBMIT_NAME, _JSONB, "volatile", SUBMIT_BODY, True),
    PRINCIPAL_ID: staff_units._definition(
        PRINCIPAL_NAME, _PRINCIPAL_PARAMS, "jsonb", "volatile", M05_OWNER_ROLE, PRINCIPAL_BODY,
        _sha(PRINCIPAL_BODY)),
}

FB_TENANT_MIGRATIONS: Final[UnitDefinitions] = MappingProxyType(dict(sorted(_ALL.items())))
FB_INSTALLED_STATE_PROFILES: Final = MappingProxyType({
    VIEW_V2_ID: _gw._profile(VIEW_V2_NAME, _VIEW_PARAMS, "stable"),
    RECEIPT_ID: _typed_profile(RECEIPT_NAME, _JSONB, "volatile", True),
    SUBMIT_ID: _typed_profile(SUBMIT_NAME, _JSONB, "volatile", True),
    PRINCIPAL_ID: staff_units._profile(PRINCIPAL_NAME, _PRINCIPAL_PARAMS, "jsonb", "volatile",
                                       M05_OWNER_ROLE),
})
assert len(FB_TENANT_MIGRATIONS) == FB_TARGET - BASELINE_TARGET
# every template placeholder was substituted (a `.replace` binds to one literal only)
assert not any(re.search(r"__[A-Z_]+__", b) for b in (
    T255_SQL, VIEW_V2_BODY, T257_SQL, RECEIPT_BODY, SUBMIT_BODY, PRINCIPAL_BODY))
assert RUNTIME_ROLE == "haloflow_runtime"

__all__ = ["CATEGORIES", "DIAGNOSTIC", "ENTRY_POINTS", "EVENT_REFUSAL",
           "FB_INSTALLED_STATE_PROFILES", "FB_TARGET", "FB_TENANT_MIGRATIONS", "MAX_EVENTS",
           "PRINCIPAL_BODY", "PRINCIPAL_ID",
           "PRINCIPAL_NAME", "RECEIPT_BODY", "RECEIPT_ID", "RECEIPT_NAME", "REVIEW_DUE_ID",
           "SCREENS", "SUBJECT_LABEL", "SUBMIT_BODY", "SUBMIT_ID", "SUBMIT_NAME", "T255_SQL",
           "T257_SQL", "TABLES_ID", "TENANT_MISMATCH", "VIEW_V2_BODY", "VIEW_V2_ID",
           "VIEW_V2_NAME", "WORKFLOW_STEP", "WORKFLOW_TYPE"]
