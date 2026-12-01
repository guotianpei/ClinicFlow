"""Appointment verification D3b slice 2: classified recovery, t181..t184. SYNTHETIC ONLY.

Composed only behind `include_d3b` (with the slice-1 units t174..t180). Governing: D3
architecture v2 section 8 (EXE-06, EXE-11), D3b test packet v1 section 3 (T15/T16); slice-2
pins v1 (31bb53d2) as accepted by Codex 2026-11-30T14:37:30Z with his additions
(`codex_d3b-slice2-interface-review.md`); red ca99b6a accepted 2026-11-30T14:56:22Z.

- t181 (migrator, additive): retry settings on `m05_av_settings` (backoff [60, 300, 900],
  max 3, deadline lead 7200 s); `m05_av_attempts.failed_at`; the durable retry budget keyed
  by the claim's operation identity (it spans attempt ids and restarts); staff work (one per
  attempt); route blocks; connection issues; `resume` as a restriction kind; the shared
  eligibility function; a BEFORE INSERT guard (RETRY_NOT_ELIGIBLE) so no claim path - the
  unchanged D3a claim included - can create an ineligible attempt; a claimed -> dispatched
  guard (CONNECTION_ISSUE) so an attempt claimed before a denial cannot be dispatched by the
  unchanged D3a authorize either.
- t182 `m05_av_fail` (T15/T16), t183 `m05_av_claim_v2`, t184 `m05_av_resume`.
- t185 `m05_av_authorize_send_v2` (Codex 2026-11-30T18:52:08Z): t179 - unchanged, as merged
  in #125 - plus a clean cancel for `connection_issue` and `retry_deadline_passed` (a retry
  claimed in time and authorized after the deadline: budget exhausted, staff work once).
  Earlier callers (t179, D3a authorize) are covered by the shared dispatch guard, which
  raises CONNECTION_ISSUE or RETRY_DEADLINE_PASSED.
- Settings are validated at write by a guard on `m05_av_settings` (RETRY_SETTINGS_INVALID):
  retry_backoff_s an array of at least max_retries numbers in [0, 604800]; max_retries 0..10.

Time: eligibility and the retry arithmetic read av_now() (the slice-1 test seam); `failed_at`
is that anchored instant. Audit and every other timestamp keep clock_timestamp().
Payer connection = tenant schema + coverage payer_id + operation_ref: `av_routing` builds
exactly one capability record per (payer, operation), so there is one connection per pair.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

from haloflow.m01.provisioning.roles import RUNTIME_ROLE
from haloflow.m01.provisioning.units import UnitDefinition, UnitDefinitions
from haloflow.m05.av_recovery_units import _AUTHORIZE_SEND
from haloflow.m05.av_states import TERMINAL, UNRESOLVED, sql_list
from haloflow.m05.av_units import (
    _ATTEMPT_DECLARE,
    _ATTEMPT_PARSE,
    _CLAIM,
    _FENCE,
    _gateway,
    _terminal,
    _text_field,
)
from haloflow.m05.eligibility_worker_units import _out
from haloflow.m05.reminder_units import _definition, _profile

MIGRATION_ID: Final = "t181_m05_av_classify"
FAILURE_CLASSES: Final = ("transient", "permanent", "unsupported", "access_denied", "malformed",
                          "scope_mismatch")
WORK_REASONS: Final = ("budget", "deadline", "permanent", "unsupported", "access_denied",
                       "malformed", "scope_mismatch")
REFUSALS: Final = ("route_blocked", "connection_issue", "retry_exhausted",
                   "retry_deadline_passed", "retry_not_due")
_T: Final = sql_list(TERMINAL)
_U: Final = sql_list(UNRESOLVED)

T181_SQL: Final = r"""
-- t181:step:settings
ALTER TABLE {schema}.m05_av_settings
    ADD COLUMN retry_backoff_s jsonb NOT NULL DEFAULT '[60, 300, 900]'::jsonb
        CHECK (pg_catalog.jsonb_typeof(retry_backoff_s) = 'array'),
    ADD COLUMN max_retries integer NOT NULL DEFAULT 3 CHECK (max_retries BETWEEN 0 AND 10),
    ADD COLUMN deadline_lead_s integer NOT NULL DEFAULT 7200 CHECK (deadline_lead_s >= 0);
ALTER TABLE {schema}.m05_av_attempts ADD COLUMN failed_at timestamptz;

-- t181:step:tables
CREATE TABLE {schema}.m05_av_retry_budget (
    operation_identity text PRIMARY KEY,
    appointment_ref uuid NOT NULL
        REFERENCES {schema}.m05_el_appointments (appointment_ref),
    used integer NOT NULL DEFAULT 0 CHECK (used >= 0),
    next_due_at timestamptz,
    exhausted boolean NOT NULL DEFAULT false,
    exhausted_reason text CHECK (exhausted_reason IN (@@REASONS@@)),
    updated_at timestamptz NOT NULL
);
CREATE TABLE {schema}.m05_av_staff_work (
    work_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    appointment_ref uuid NOT NULL
        REFERENCES {schema}.m05_el_appointments (appointment_ref),
    question_key char(64) NOT NULL,
    context_revision integer NOT NULL,
    attempt_id uuid NOT NULL UNIQUE REFERENCES {schema}.m05_av_attempts (attempt_id),
    reason text NOT NULL CHECK (reason IN (@@REASONS@@)),
    created_at timestamptz NOT NULL,
    open boolean NOT NULL DEFAULT true
);
CREATE TABLE {schema}.m05_av_route_blocks (
    appointment_ref uuid NOT NULL
        REFERENCES {schema}.m05_el_appointments (appointment_ref),
    context_revision integer NOT NULL,
    operation_ref text NOT NULL CHECK (char_length(operation_ref) BETWEEN 1 AND 64),
    attempt_id uuid NOT NULL REFERENCES {schema}.m05_av_attempts (attempt_id),
    created_at timestamptz NOT NULL,
    PRIMARY KEY (appointment_ref, context_revision, operation_ref)
);
CREATE TABLE {schema}.m05_av_connection_issues (
    issue_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    payer_id text NOT NULL CHECK (char_length(payer_id) BETWEEN 1 AND 64),
    operation_ref text NOT NULL CHECK (char_length(operation_ref) BETWEEN 1 AND 64),
    attempt_id uuid NOT NULL REFERENCES {schema}.m05_av_attempts (attempt_id),
    created_at timestamptz NOT NULL,
    cleared_at timestamptz
);
CREATE UNIQUE INDEX av_connection_issues_open ON {schema}.m05_av_connection_issues
    (payer_id, operation_ref) WHERE cleared_at IS NULL;
ALTER TABLE {schema}.m05_av_restrictions DROP CONSTRAINT m05_av_restrictions_kind_check;
ALTER TABLE {schema}.m05_av_restrictions ADD CONSTRAINT m05_av_restrictions_kind_check
    CHECK (kind IN ('pause', 'revocation', 'resume'));

-- t181:step:functions
-- The payer of an appointment's context revision (the D2 routing record key).
CREATE FUNCTION {schema}.av_context_payer(p_ref uuid, p_rev integer) RETURNS text
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT x.material #>> '{coverages,0,payer}' FROM {schema}.m05_av_contexts AS x
 WHERE x.appointment_ref = p_ref AND x.revision = p_rev
$body$;
CREATE FUNCTION {schema}.av_connection_open(p_ref uuid, p_rev integer, p_op text)
    RETURNS boolean
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT EXISTS (SELECT 1 FROM {schema}.m05_av_connection_issues AS i
                WHERE i.cleared_at IS NULL AND i.operation_ref = p_op
                  AND i.payer_id = {schema}.av_context_payer(p_ref, p_rev))
$body$;
CREATE FUNCTION {schema}.av_deadline(p_ref uuid) RETURNS timestamptz
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT k.start_at OPERATOR(pg_catalog.-) make_interval(secs => s.deadline_lead_s)
  FROM {schema}.m05_el_appointments AS k, {schema}.m05_av_settings AS s
 WHERE k.appointment_ref = p_ref
$body$;
-- Why a NEW attempt for this identity may not be created now (NULL when it may). An open
-- attempt is joined, never refused, so callers check for one first.
CREATE FUNCTION {schema}.av_eligibility(p_ref uuid, p_rev integer, p_op text,
                                        p_identity text) RETURNS text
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
    SELECT b.* INTO v_b FROM {schema}.m05_av_retry_budget AS b
     WHERE b.operation_identity = p_identity;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    IF v_b.exhausted THEN
        RETURN 'retry_exhausted';
    END IF;
    IF v_b.used > 0 AND {schema}.av_now() > {schema}.av_deadline(p_ref) THEN
        RETURN 'retry_deadline_passed';            -- a late wake-up cannot authorize
    END IF;
    IF v_b.next_due_at IS NOT NULL AND v_b.next_due_at > {schema}.av_now() THEN
        RETURN 'retry_not_due';
    END IF;
    RETURN NULL;
END;
$body$;
-- A RETRY (the identity's budget has been used) whose deadline has passed.
CREATE FUNCTION {schema}.av_retry_late(p_ref uuid, p_identity text) RETURNS boolean
    LANGUAGE sql STABLE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT EXISTS (SELECT 1 FROM {schema}.m05_av_retry_budget AS b
                WHERE b.operation_identity = p_identity AND b.used > 0)
       AND {schema}.av_now() > {schema}.av_deadline(p_ref)
$body$;
CREATE FUNCTION {schema}.av_settings_guard() RETURNS trigger
    LANGUAGE plpgsql SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
BEGIN
    IF NEW.max_retries IS NULL OR NEW.max_retries NOT BETWEEN 0 AND 10
       OR NEW.deadline_lead_s IS NULL OR NEW.deadline_lead_s < 0
       OR pg_catalog.jsonb_typeof(NEW.retry_backoff_s) IS DISTINCT FROM 'array'
       OR pg_catalog.jsonb_array_length(NEW.retry_backoff_s) < NEW.max_retries
       OR EXISTS (SELECT 1 FROM pg_catalog.jsonb_array_elements(NEW.retry_backoff_s) AS e(v)
                   WHERE pg_catalog.jsonb_typeof(e.v) IS DISTINCT FROM 'number'
                      OR (e.v #>> '{}')::numeric NOT BETWEEN 0 AND 604800) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'RETRY_SETTINGS_INVALID';
    END IF;
    RETURN NEW;
END;
$body$;
CREATE TRIGGER m05_av_settings_retry_guard
    BEFORE INSERT OR UPDATE ON {schema}.m05_av_settings
    FOR EACH ROW EXECUTE FUNCTION {schema}.av_settings_guard();
CREATE FUNCTION {schema}.av_insert_guard() RETURNS trigger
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
    IF {schema}.av_eligibility(NEW.appointment_ref, NEW.context_revision, NEW.operation_ref,
                               NEW.operation_identity) IS NOT NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'RETRY_NOT_ELIGIBLE';
    END IF;
    RETURN NEW;
END;
$body$;
CREATE TRIGGER m05_av_attempts_insert_guard
    BEFORE INSERT ON {schema}.m05_av_attempts
    FOR EACH ROW EXECUTE FUNCTION {schema}.av_insert_guard();
CREATE FUNCTION {schema}.av_dispatch_guard() RETURNS trigger
    LANGUAGE plpgsql SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
BEGIN
    IF OLD.state = 'claimed' AND NEW.state = 'dispatched' THEN
        IF {schema}.av_connection_open(NEW.appointment_ref, NEW.context_revision,
                                       NEW.operation_ref) THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'CONNECTION_ISSUE';
        END IF;
        IF {schema}.av_retry_late(NEW.appointment_ref, NEW.operation_identity) THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'RETRY_DEADLINE_PASSED';
        END IF;
    END IF;
    RETURN NEW;
END;
$body$;
CREATE TRIGGER m05_av_attempts_dispatch_guard
    BEFORE UPDATE OF state ON {schema}.m05_av_attempts
    FOR EACH ROW EXECUTE FUNCTION {schema}.av_dispatch_guard();
-- Staff work for an attempt, once (replays leave one item).
CREATE FUNCTION {schema}.av_staff_work(p_attempt uuid, p_reason text, p_now timestamptz)
    RETURNS void
    LANGUAGE sql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
INSERT INTO {schema}.m05_av_staff_work (appointment_ref, question_key, context_revision,
    attempt_id, reason, created_at)
SELECT a.appointment_ref, a.question_key, a.context_revision, a.attempt_id, p_reason, p_now
  FROM {schema}.m05_av_attempts AS a WHERE a.attempt_id = p_attempt
ON CONFLICT (attempt_id) DO NOTHING
$body$;
REVOKE ALL ON FUNCTION {schema}.av_context_payer(uuid, integer),
    {schema}.av_connection_open(uuid, integer, text), {schema}.av_deadline(uuid),
    {schema}.av_eligibility(uuid, integer, text, text), {schema}.av_insert_guard(),
    {schema}.av_dispatch_guard(), {schema}.av_staff_work(uuid, text, timestamptz),
    {schema}.av_retry_late(uuid, text), {schema}.av_settings_guard()
    FROM PUBLIC;

-- t181:step:grants
REVOKE ALL ON {schema}.m05_av_retry_budget, {schema}.m05_av_staff_work,
    {schema}.m05_av_route_blocks, {schema}.m05_av_connection_issues FROM haloflow_runtime;
GRANT SELECT, INSERT, UPDATE ON {schema}.m05_av_retry_budget, {schema}.m05_av_staff_work,
    {schema}.m05_av_route_blocks, {schema}.m05_av_connection_issues TO haloflow_m05_owner;
GRANT DELETE ON {schema}.m05_av_restrictions TO haloflow_m05_owner;
GRANT EXECUTE ON FUNCTION {schema}.av_context_payer(uuid, integer),
    {schema}.av_connection_open(uuid, integer, text), {schema}.av_deadline(uuid),
    {schema}.av_eligibility(uuid, integer, text, text),
    {schema}.av_staff_work(uuid, text, timestamptz), {schema}.av_retry_late(uuid, text)
    TO haloflow_m05_owner;
""".replace("@@REASONS@@", sql_list(WORK_REASONS)).replace("@@UNRESOLVED@@", _U)

# --- t182 fail (T15/T16) -----------------------------------------------------------------

_FAIL: Final = (_gateway(
    ("attempt_id", "failure_class", "failure_code", "lease_epoch", "worker"),
    _ATTEMPT_DECLARE + """
    v_class text;
    v_code text;
    v_b record;
    v_s record;
    v_failed_at timestamptz;
    v_candidate timestamptz;
    v_next timestamptz;
    v_retry text := 'refused';
    v_work text;
    v_reconciled text;
""", _ATTEMPT_PARSE
    + _text_field("failure_class", "v_class", "'^(" + "|".join(FAILURE_CLASSES) + ")$'")
    + _text_field("failure_code", "v_code", "'^[a-z0-9_.-]{1,64}$'"),
    _FENCE.replace("__CALL__", "fail") + r"""
    IF v_a.state = 'failed' THEN
        RETURN """ + _out(outcome="'already_failed'") + r""";       -- replay: no effect
    END IF;
    IF v_a.state IN (__TERMINAL__) THEN
        RETURN """ + _out(outcome="'already_terminal'") + r""";
    END IF;
    IF v_a.state NOT IN ('dispatched', 'acknowledged', 'reconciling') THEN
        RETURN """ + _out(outcome="'not_dispatched'") + r""";
    END IF;
    v_reconciled := CASE WHEN v_a.state = 'reconciling' THEN 'received' END;
    v_failed_at := {schema}.av_now();                  -- the anchored retry clock
    SELECT s.retry_backoff_s, s.max_retries INTO v_s FROM {schema}.m05_av_settings AS s;
    INSERT INTO {schema}.m05_av_retry_budget (operation_identity, appointment_ref, updated_at)
    VALUES (v_a.operation_identity, v_ref, v_now)
    ON CONFLICT (operation_identity) DO NOTHING;
    SELECT b.* INTO v_b FROM {schema}.m05_av_retry_budget AS b
     WHERE b.operation_identity = v_a.operation_identity FOR UPDATE;
    IF v_class = 'transient' THEN
        IF v_b.used >= v_s.max_retries THEN
            v_work := 'budget';                          -- no fourth backoff element
        ELSE
            v_candidate := v_failed_at OPERATOR(pg_catalog.+) make_interval(secs =>
                ((v_s.retry_backoff_s OPERATOR(pg_catalog.->>) v_b.used))::double precision);
            v_next := v_candidate;
            IF v_candidate <= {schema}.av_deadline(v_ref) THEN
                v_retry := 'scheduled';
            ELSE
                v_work := 'deadline';                    -- the candidate is kept
            END IF;
        END IF;
    ELSE
        v_work := v_class;
    END IF;
    IF v_retry = 'scheduled' THEN
        UPDATE {schema}.m05_av_retry_budget
           SET used = used OPERATOR(pg_catalog.+) 1, next_due_at = v_next, updated_at = v_now
         WHERE operation_identity = v_a.operation_identity;
    ELSE
        UPDATE {schema}.m05_av_retry_budget
           SET exhausted = true, exhausted_reason = v_work, next_due_at = v_next,
               updated_at = v_now
         WHERE operation_identity = v_a.operation_identity;
    END IF;
""" + _terminal("failed", "v_class") + r"""
    UPDATE {schema}.m05_av_attempts
       SET failure_class = v_class, failure_code = v_code, failed_at = v_failed_at,
           next_due_at = v_next, retry_count = v_b.used,
           reconcile_outcome = COALESCE(v_reconciled, reconcile_outcome)
     WHERE attempt_id = v_attempt;
    IF v_class = 'unsupported' THEN
        INSERT INTO {schema}.m05_av_route_blocks (appointment_ref, context_revision,
            operation_ref, attempt_id, created_at)
        VALUES (v_ref, v_a.context_revision, v_a.operation_ref, v_attempt, v_now)
        ON CONFLICT DO NOTHING;
    ELSIF v_class = 'access_denied' THEN
        INSERT INTO {schema}.m05_av_connection_issues (payer_id, operation_ref, attempt_id,
            created_at)
        VALUES ({schema}.av_context_payer(v_ref, v_a.context_revision), v_a.operation_ref,
                v_attempt, v_now)
        ON CONFLICT DO NOTHING;
    END IF;
    IF v_work IS NOT NULL THEN
        PERFORM {schema}.av_staff_work(v_attempt, v_work, v_now);
    END IF;
    PERFORM {schema}.av_audit('failed_classified', v_worker, v_ref, v_attempt,
        v_a.context_revision, v_c.generation, pg_catalog.jsonb_build_object(
            'failure_class', v_class, 'failure_code', v_code, 'retry', v_retry,
            'lease_epoch', v_epoch, 'from_state', v_a.state));
    RETURN """ + _out(outcome="'failed'", retry="v_retry") + ";")
    .replace("__TERMINAL__", _T))

# --- t183 claim_v2 -----------------------------------------------------------------------
# The D3a claim (t160, unchanged) with the eligibility refusals before any insert: an open
# equivalent attempt is still joined; otherwise a refusal returns with NO row.

_CLAIM_ANCHOR: Final = "    SELECT h.claim_contention INTO v_contend"
_CLAIM_DECLARE: Final = "    v_row record;\n"
_ELIGIBLE: Final = r"""    IF NOT EXISTS (SELECT 1 FROM {schema}.m05_av_attempts AS a
                    WHERE a.operation_identity = v_identity
                      AND a.state IN (__UNRESOLVED__)) THEN
        v_refuse := {schema}.av_eligibility(v_ref, v_rev, v_op, v_identity);
        IF v_refuse = 'retry_deadline_passed' THEN
            UPDATE {schema}.m05_av_retry_budget
               SET exhausted = true, exhausted_reason = 'deadline', updated_at = v_now
             WHERE operation_identity = v_identity;
            PERFORM {schema}.av_staff_work(x.attempt_id, 'deadline', v_now)
               FROM (SELECT a.attempt_id FROM {schema}.m05_av_attempts AS a
                      WHERE a.operation_identity = v_identity
                      ORDER BY a.created_at DESC, a.attempt_id DESC LIMIT 1) AS x;
        END IF;
        IF v_refuse IS NOT NULL THEN
            PERFORM {schema}.av_audit('claim_refused', v_worker, v_ref, NULL, v_rev, NULL,
                pg_catalog.jsonb_build_object('reason', v_refuse,
                                              'operation_identity', v_identity));
            RETURN """ + _out(outcome="v_refuse") + r""";
        END IF;
    END IF;
"""


def _derive_claim(source: str) -> str:
    out = source
    for old, new in ((_CLAIM_DECLARE, _CLAIM_DECLARE + "    v_refuse text;\n"),
                     (_CLAIM_ANCHOR, _ELIGIBLE.replace("__UNRESOLVED__", _U) + _CLAIM_ANCHOR)):
        assert out.count(old) == 1, old
        out = out.replace(old, new)
    return out


_CLAIM_V2: Final = _derive_claim(_CLAIM)

# --- t184 resume ------------------------------------------------------------------------
# Clears an earlier PAUSE of the operation only (the pause rows go; a `resume` row records
# it). Revocations and connection issues are never touched.

_RESUME: Final = _gateway(("operation_ref",), """
    v_op text;
    v_version integer;
    v_cleared integer;
""", _text_field("operation_ref", "v_op", "'^[A-Za-z0-9._:-]{1,64}$'"), r"""
    SELECT s.restrictions_version INTO v_version FROM {schema}.m05_av_settings AS s FOR UPDATE;
    DELETE FROM {schema}.m05_av_restrictions AS r
     WHERE r.kind = 'pause' AND r.operation_ref = v_op;
    GET DIAGNOSTICS v_cleared = ROW_COUNT;
    INSERT INTO {schema}.m05_av_restrictions (operation_ref, kind, created_at)
    VALUES (v_op, 'resume', v_now);
    UPDATE {schema}.m05_av_settings
       SET restrictions_version = v_version OPERATOR(pg_catalog.+) 1;
    PERFORM {schema}.av_audit('restriction', v_actor, NULL, NULL, NULL, NULL,
        pg_catalog.jsonb_build_object('operation_ref', v_op, 'kind', 'resume',
            'pauses_cleared', v_cleared,
            'restrictions_version', v_version OPERATOR(pg_catalog.+) 1));
    RETURN """ + _out(outcome="'resumed'", pauses_cleared="v_cleared",
                      restrictions_version="v_version OPERATOR(pg_catalog.+) 1") + ";")

# --- t185 authorize_send_v2 -------------------------------------------------------------
# t179 (unchanged, as merged in #125) with two clean cancels before the dispatch UPDATE.

_SEND_ANCHOR: Final = "    v_submit_by := {schema}.av_now()"
_V2_CANCELS: Final = r"""    IF {schema}.av_connection_open(v_ref, v_a.context_revision,
                                   v_a.operation_ref) THEN
""" + _terminal("cancelled", "'connection_issue'") + r"""
        PERFORM {schema}.av_audit('gate_cancelled', v_worker, v_ref, v_attempt,
            v_a.context_revision, v_c.generation, pg_catalog.jsonb_build_object(
                'reason', 'connection_issue', 'lease_epoch', v_epoch));
        RETURN """ + _out(outcome="'cancelled'", reason="'connection_issue'") + r""";
    END IF;
    IF {schema}.av_retry_late(v_ref, v_a.operation_identity) THEN
""" + _terminal("cancelled", "'retry_deadline_passed'") + r"""
        UPDATE {schema}.m05_av_retry_budget
           SET exhausted = true, exhausted_reason = 'deadline', updated_at = v_now
         WHERE operation_identity = v_a.operation_identity;
        PERFORM {schema}.av_staff_work(v_attempt, 'deadline', v_now);
        PERFORM {schema}.av_audit('gate_cancelled', v_worker, v_ref, v_attempt,
            v_a.context_revision, v_c.generation, pg_catalog.jsonb_build_object(
                'reason', 'retry_deadline_passed', 'lease_epoch', v_epoch));
        RETURN """ + _out(outcome="'cancelled'", reason="'retry_deadline_passed'") + r""";
    END IF;
"""


def _derive_v2(source: str) -> str:
    assert source.count(_SEND_ANCHOR) == 1
    return source.replace(_SEND_ANCHOR, _V2_CANCELS + _SEND_ANCHOR)


_AUTHORIZE_SEND_V2: Final = _derive_v2(_AUTHORIZE_SEND)

# --- registration -------------------------------------------------------------------------

GATEWAYS: Final = (
    ("t182_m05_av_fail", "m05_av_fail", _FAIL),
    ("t183_m05_av_claim_v2", "m05_av_claim_v2", _CLAIM_V2),
    ("t184_m05_av_resume", "m05_av_resume", _RESUME),
    ("t185_m05_av_authorize_send_v2", "m05_av_authorize_send_v2", _AUTHORIZE_SEND_V2),
)

_ALL: Final[dict[str, str | UnitDefinition]] = {
    MIGRATION_ID: T181_SQL,
    **{mid: _definition(name, "volatile", body, RUNTIME_ROLE) for mid, name, body in GATEWAYS},
}

D3B2_TENANT_MIGRATIONS: Final[UnitDefinitions] = MappingProxyType(dict(sorted(_ALL.items())))
D3B2_INSTALLED_STATE_PROFILES: Final = MappingProxyType({
    mid: _profile(name, "volatile", RUNTIME_ROLE) for mid, name, _body in GATEWAYS})
