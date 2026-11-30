"""Appointment verification D3b: per-tenant migration units t174..t178. SYNTHETIC ONLY.

Composed ONLY into the synthetic registry behind `include_d3b` (with `include_d3a`); the
production registry and catalogue are unchanged. Governing: D3 architecture v2 (750fcbe9) as
amended by v2r1 (97594c3e); D3b test packet v1 (050647d7); Codex red acceptance
2026-11-30T02:44:45Z (first slice B01-B06, B15; P1-P4 in tests/m05/d3b_support.py).

- t174 (migrator SQL, additive): the recovery columns on `m05_av_attempts`. No D3a column,
  state or index changes meaning; the `av_attempts_open` predicate is untouched and still
  equals `av_states.UNRESOLVED`.
- t175..t178 runtime gateways (timer workload, jsonb in / jsonb out, closed key sets), each
  fence-first exactly as the D3a attempt gateways (the shared `_FENCE`: appointment key row
  -> m05_av_current -> settings FOR SHARE -> attempt row; owner, epoch and live lease, or
  terminal owner and epoch, before any read of state or any write):
  t175 acknowledge (T13), t176 receive (T14), t177 begin_reconcile (T17),
  t178 reconciled (T18-T20).
- t179 authorize_send (D3a authorize plus the durable sender binding) and t180, the
  owner-only TEST clock-offset seam.

Slice-1 corrections (Codex REVISE 2026-11-30T03:14:30Z; design v1 13a1e491 + v1r1 delta
ebdc589e; red 22a8a1d accepted 2026-11-30T13:57:34Z):
- A send window bound to the ORIGINAL sender. `authorize_send` records, atomically with
  `authorized`, submit_by = av_now() + SEND_WINDOW_S, the sender's transport and its
  guarantees; a trigger refuses any later change to them. `begin_reconcile` defers
  (`send_window_open`) on a bound row until av_now() > submit_by + SKEW_S. Absence
  (`not_received`) closes an attempt only when the binding holds both guarantees, the
  reconciler names the same transport, its lookup is authoritative and the window has
  closed; otherwise it is recorded as `unknown` with audit `absence_not_authoritative`.
- A closed INT-02 result: validated, then CONSTRUCTED from the validated fields before the
  digest, the replay comparison and persistence (T14 and T18). Refusal audits carry the
  reason (and level) only.
- av_now() = clock_timestamp() + the test hook's offset (zero unless the owner-only seam
  sets it). It is read ONLY for the send-window decisions (setting submit_by, the
  begin_reconcile deferral, the absence rule); every other timestamp, the lease fence and
  evidence times keep clock_timestamp(), exactly as D3a.

T14 / T18 settle in one transaction: `response_received` and `normalized` are
transaction-internal (P4); the committed transition is unresolved -> `settled`, with one
evidence row per accepted answer (lineage `av:<attempt_id>`, bound to the attempt's own
context revision, EXE-08). Every accepted answer must name the attempt's own (authorized)
question; an unsolicited or mismatched key makes the whole result `result_invalid`, with no
change (P4). Raw responses are never stored; only the normalized result and its digest.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

from haloflow.m01.provisioning.roles import RUNTIME_ROLE
from haloflow.m01.provisioning.units import UnitDefinition, UnitDefinitions
from haloflow.m05.av_states import TERMINAL, sql_list
from haloflow.m05.av_units import (
    _ATTEMPT_DECLARE,
    _ATTEMPT_PARSE,
    _AUTHORIZE,
    _FENCE,
    _gateway,
    _object_field,
    _terminal,
    _text_field,
)
from haloflow.m05.eligibility_units import _MALFORMED, _typed, _typed_profile
from haloflow.m05.eligibility_worker_units import _out
from haloflow.m05.reminder_units import _definition, _profile

MIGRATION_ID: Final = "t174_m05_av_recovery"
FIRST_VERSION: Final = 174
RECONCILE_OUTCOMES: Final = ("received", "not_received", "unknown")
RESULT_STATUSES: Final = ("answered", "partial", "conditional")
SEND_WINDOW_S: Final = 20
SKEW_S: Final = 5
SEND_GUARANTEES: Final = ("authoritative_absence", "deadline_at_acceptance")
ABSENCE_CAUSES: Final = ("unbound", "guarantee_missing", "transport_changed",
                         "lookup_not_authoritative", "window_open")
_TRANSPORT_RE: Final = "'^[a-z0-9_.-]{1,64}$'"

_T: Final = sql_list(TERMINAL)

# --- t174 migrator ------------------------------------------------------------------------

T174_SQL: Final = r"""
-- t174:step:recovery_columns
ALTER TABLE {schema}.m05_av_attempts
    ADD COLUMN retry_count integer NOT NULL DEFAULT 0 CHECK (retry_count >= 0),
    ADD COLUMN next_due_at timestamptz,
    ADD COLUMN failure_class text CHECK (char_length(failure_class) BETWEEN 1 AND 32),
    ADD COLUMN failure_code text CHECK (char_length(failure_code) BETWEEN 1 AND 64),
    ADD COLUMN reconcile_outcome text CHECK (reconcile_outcome IN (@@OUTCOMES@@)),
    ADD COLUMN answered_question_keys jsonb
        CHECK (pg_catalog.jsonb_typeof(answered_question_keys) = 'array');

-- t174:step:send_binding
ALTER TABLE {schema}.m05_av_attempts
    ADD COLUMN submit_by timestamptz,
    ADD COLUMN send_transport text
        CHECK (send_transport OPERATOR(pg_catalog.~) @@TRANSPORT@@),
    ADD COLUMN send_guarantees jsonb
        CHECK (pg_catalog.jsonb_typeof(send_guarantees) = 'array');
ALTER TABLE {schema}.m05_av_test_hooks
    ADD COLUMN clock_offset_ms bigint NOT NULL DEFAULT 0;
CREATE FUNCTION {schema}.av_send_binding_immutable() RETURNS trigger
    LANGUAGE plpgsql SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
BEGIN
    -- Once bound, the sender's deadline, transport and guarantees never change.
    IF (OLD.submit_by IS NOT NULL AND NEW.submit_by IS DISTINCT FROM OLD.submit_by)
       OR (OLD.send_transport IS NOT NULL
           AND NEW.send_transport IS DISTINCT FROM OLD.send_transport)
       OR (OLD.send_guarantees IS NOT NULL
           AND NEW.send_guarantees IS DISTINCT FROM OLD.send_guarantees) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'SEND_BINDING_IMMUTABLE';
    END IF;
    RETURN NEW;
END;
$body$;
CREATE TRIGGER m05_av_send_binding_immutable
    BEFORE UPDATE ON {schema}.m05_av_attempts
    FOR EACH ROW EXECUTE FUNCTION {schema}.av_send_binding_immutable();
CREATE FUNCTION {schema}.av_now() RETURNS timestamptz
    LANGUAGE sql VOLATILE SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
SELECT pg_catalog.clock_timestamp() OPERATOR(pg_catalog.+) make_interval(
           secs => (h.clock_offset_ms)::double precision / 1000.0)
  FROM {schema}.m05_av_test_hooks AS h
$body$;
REVOKE ALL ON FUNCTION {schema}.av_send_binding_immutable(), {schema}.av_now() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION {schema}.av_now() TO haloflow_m05_owner;
""".replace("@@OUTCOMES@@", sql_list(RECONCILE_OUTCOMES)).replace("@@TRANSPORT@@", _TRANSPORT_RE)

# --- shared settle fragment (T14 / T18) ---------------------------------------------------
# Expects v_a (the fenced attempt row), v_c, v_ref, v_attempt, v_worker, v_now, v_result,
# v_digest and v_found (NULL for receive, 'received' for reconcile). Returns.

_SETTLE_DECLARE: Final = """
    v_result jsonb;
    v_digest text;
    v_status text;
    v_answer jsonb;
    v_answered jsonb := '[]'::jsonb;
    v_ctx record;
    v_cov_id text;
    v_type text;
    v_got jsonb;
    v_evidence jsonb := '[]'::jsonb;
    v_value jsonb;
    v_built jsonb := '[]'::jsonb;
"""

_SETTLE_REPLAY: Final = r"""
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
    IF v_a.state IN (__TERMINAL__) THEN
        RETURN """ + _out(outcome="'already_terminal'") + r""";
    END IF;
"""

def _refuse(reason: str, level: str | None = None) -> str:
    """A closed-shape refusal: reason (and level) only - never a field name or value."""
    detail = f"'reason', '{reason}'" + (f", 'level', '{level}'" if level else "")
    return (r"""
            PERFORM {schema}.av_audit('result_invalid', v_worker, v_ref, v_attempt,
                v_a.context_revision, v_c.generation, pg_catalog.jsonb_build_object("""
            + detail + "));\n            RETURN " + _out(outcome="'result_invalid'") + ";")


# Validate, then CONSTRUCT (Codex 2026-11-30T03:14:30Z finding 2; 13:21Z point 3). On entry
# v_result is the caller's result; on success it is replaced by the closed normalized form
# built only from validated fields, so the digest, the replay comparison and persistence
# all see that form. Existing refusals keep their reasons (shape, answer_key).
_VALIDATE: Final = (r"""
    v_status := v_result OPERATOR(pg_catalog.->>) 'status';
    IF pg_catalog.jsonb_typeof(v_result OPERATOR(pg_catalog.->) 'status')
          IS DISTINCT FROM 'string'
       OR v_status NOT IN (@@STATUSES@@)
       OR pg_catalog.jsonb_typeof(v_result OPERATOR(pg_catalog.->) 'answers')
          IS DISTINCT FROM 'array'
       OR pg_catalog.jsonb_array_length(v_result OPERATOR(pg_catalog.->) 'answers') = 0 THEN
""" + _refuse("shape") + r"""
    END IF;
    IF (SELECT pg_catalog.array_agg(k ORDER BY k COLLATE "C")
          FROM pg_catalog.jsonb_object_keys(v_result) AS k)
       IS DISTINCT FROM ARRAY['answers', 'status']::text[] THEN
""" + _refuse("closed_shape", "top") + r"""
    END IF;
    FOR v_answer IN SELECT x.value FROM pg_catalog.jsonb_array_elements(
                        v_result OPERATOR(pg_catalog.->) 'answers') AS x(value) LOOP
        IF pg_catalog.jsonb_typeof(v_answer) IS DISTINCT FROM 'object'
           OR pg_catalog.jsonb_typeof(v_answer OPERATOR(pg_catalog.->) 'finding')
              IS DISTINCT FROM 'string'
           OR pg_catalog.jsonb_typeof(v_answer OPERATOR(pg_catalog.->) 'question_key')
              IS DISTINCT FROM 'string'
           OR (v_answer OPERATOR(pg_catalog.->>) 'question_key') IS DISTINCT FROM
              (v_a.question_key)::text
           OR v_answered OPERATOR(pg_catalog.?) (v_a.question_key)::text THEN
""" + _refuse("answer_key") + r"""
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
                                  OR pg_catalog.char_length(c.value #>> '{}')
                                     NOT BETWEEN 1 AND 128))) THEN
""" + _refuse("closed_shape", "answer") + r"""
        END IF;
        v_value := v_answer OPERATOR(pg_catalog.->) 'value';
        IF (SELECT pg_catalog.array_agg(k ORDER BY k COLLATE "C")
              FROM pg_catalog.jsonb_object_keys(v_value) AS k)
           IS DISTINCT FROM ARRAY['kind']::text[]
           OR pg_catalog.jsonb_typeof(v_value OPERATOR(pg_catalog.->) 'kind')
              IS DISTINCT FROM 'string' THEN
""" + _refuse("closed_shape", "value") + r"""
        END IF;
        v_answered := v_answered
            OPERATOR(pg_catalog.||) pg_catalog.to_jsonb((v_a.question_key)::text);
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
    v_result := pg_catalog.jsonb_build_object('status', v_status, 'answers', v_built);
""").replace("@@STATUSES@@", sql_list(RESULT_STATUSES))
assert "@@" not in _VALIDATE

_SETTLE: Final = r"""
    -- the result is evidence bound to the attempt's own context revision (EXE-08)
    SELECT x.material, x.coverage_version INTO v_ctx FROM {schema}.m05_av_contexts AS x
     WHERE x.appointment_ref = v_ref AND x.revision = v_a.context_revision;
    v_cov_id := v_ctx.material #>> '{coverages,0,coverage_id}';
    SELECT q.value OPERATOR(pg_catalog.->>) 'type' INTO v_type
      FROM pg_catalog.jsonb_array_elements({schema}.av_questions(
           v_ctx.material OPERATOR(pg_catalog.||) pg_catalog.jsonb_build_object(
               'appointment_version', v_a.context_revision),
           (SELECT st.policy FROM {schema}.m05_av_settings AS st))) AS q(value)
     WHERE q.value OPERATOR(pg_catalog.->>) 'key' = (v_a.question_key)::text
     LIMIT 1;
    FOR v_answer IN SELECT x.value FROM pg_catalog.jsonb_array_elements(
                        v_result OPERATOR(pg_catalog.->) 'answers') AS x(value) LOOP
        v_got := {schema}.av_append(v_ref, COALESCE(v_ctx.coverage_version, 1),
            v_a.question_key, COALESCE(v_type, 'M'), COALESCE(v_cov_id, ''),
            v_ctx.material OPERATOR(pg_catalog.->>) 'patient', 'av:' || (v_attempt)::text, 1,
            pg_catalog.jsonb_strip_nulls(pg_catalog.jsonb_build_object(
                'value', pg_catalog.jsonb_build_object('kind',
                    CASE v_answer OPERATOR(pg_catalog.->>) 'finding'
                         WHEN 'active' THEN 'active' WHEN 'inactive' THEN 'inactive'
                         ELSE 'inconclusive' END),
                'conditions', v_answer OPERATOR(pg_catalog.->) 'conditions',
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
    PERFORM {schema}.av_audit('settled', v_worker, v_ref, v_attempt, v_a.context_revision,
        v_c.generation, pg_catalog.jsonb_build_object('result_digest', v_digest,
            'via', COALESCE(v_found, 'receive'), 'from_state', v_a.state,
            'evidence', v_evidence));
    RETURN """ + _out(outcome="'settled'") + ";\n"
_SETTLE_SQL: Final = _SETTLE

# --- t175 acknowledge (T13) ---------------------------------------------------------------

_ACKNOWLEDGE: Final = _gateway(
    ("attempt_id", "lease_epoch", "worker"), _ATTEMPT_DECLARE, _ATTEMPT_PARSE,
    _FENCE.replace("__CALL__", "acknowledge") + r"""
    IF v_a.state IN (__TERMINAL__) THEN
        RETURN """ + _out(outcome="'already_terminal'") + r""";
    END IF;
    IF v_a.state = 'acknowledged' THEN
        RETURN """ + _out(outcome="'already_acknowledged'") + r""";
    END IF;
    IF v_a.state <> 'dispatched' THEN
        RETURN """ + _out(outcome="'not_dispatched'") + r""";
    END IF;
    UPDATE {schema}.m05_av_attempts SET state = 'acknowledged', updated_at = v_now
     WHERE attempt_id = v_attempt;
    PERFORM {schema}.av_audit('acknowledged', v_worker, v_ref, v_attempt,
        v_a.context_revision, v_c.generation, pg_catalog.jsonb_build_object(
            'lease_epoch', v_epoch));
    RETURN """ + _out(outcome="'acknowledged'") + ";").replace("__TERMINAL__", _T)

# --- t176 receive (T14) -------------------------------------------------------------------

_RECEIVE: Final = _gateway(
    ("attempt_id", "lease_epoch", "result", "worker"),
    _ATTEMPT_DECLARE + _SETTLE_DECLARE + "    v_found text := NULL;\n",
    _ATTEMPT_PARSE + _object_field("result", "v_result"),
    _FENCE.replace("__CALL__", "receive") + _VALIDATE + _SETTLE_REPLAY + r"""
    IF v_a.state NOT IN ('dispatched', 'acknowledged') THEN
        RETURN """ + _out(outcome="'not_dispatched'") + r""";
    END IF;
""" + _SETTLE_SQL).replace("__TERMINAL__", _T)

# --- t177 begin_reconcile (T17) -----------------------------------------------------------

_BEGIN_RECONCILE: Final = _gateway(
    ("attempt_id", "lease_epoch", "worker"), _ATTEMPT_DECLARE, _ATTEMPT_PARSE,
    _FENCE.replace("__CALL__", "begin_reconcile") + r"""
    IF v_a.state IN (__TERMINAL__) THEN
        RETURN """ + _out(outcome="'already_terminal'") + r""";
    END IF;
    IF v_a.state = 'reconciling' THEN
        RETURN """ + _out(outcome="'already_reconciling'") + r""";
    END IF;
    IF v_a.state NOT IN ('dispatched', 'acknowledged') THEN
        RETURN """ + _out(outcome="'not_dispatched'") + r""";
    END IF;
    -- A bound sender may still deliver until its window (plus the allowed skew) has closed:
    -- before then nobody can tell a live sender from a dead one, so nothing is reconciled.
    IF v_a.submit_by IS NOT NULL AND {schema}.av_now() <= v_a.submit_by
           OPERATOR(pg_catalog.+) make_interval(secs => __SKEW__) THEN
        PERFORM {schema}.av_audit('reconcile_deferred', v_worker, v_ref, v_attempt,
            v_a.context_revision, v_c.generation, pg_catalog.jsonb_build_object(
                'lease_epoch', v_epoch, 'submit_by', {schema}.av_iso(v_a.submit_by)));
        RETURN """ + _out(outcome="'send_window_open'") + r""";
    END IF;
    UPDATE {schema}.m05_av_attempts SET state = 'reconciling', updated_at = v_now
     WHERE attempt_id = v_attempt;
    PERFORM {schema}.av_audit('reconcile_begun', v_worker, v_ref, v_attempt,
        v_a.context_revision, v_c.generation, pg_catalog.jsonb_build_object(
            'lease_epoch', v_epoch, 'from_state', v_a.state));
    RETURN """ + _out(outcome="'reconciling'") + ";").replace("__TERMINAL__", _T) \
    .replace("__SKEW__", str(SKEW_S))

# --- t178 reconciled (T18-T20) ------------------------------------------------------------

_FOUND_PARSE: Final = _text_field("found", "v_found",
                                  "'^(received|not_received|unknown)$'") + _text_field(
    "send_transport", "v_transport", _TRANSPORT_RE) + r"""
    IF pg_catalog.jsonb_typeof(p_command OPERATOR(pg_catalog.->) 'authoritative')
          IS DISTINCT FROM 'boolean' THEN
        """ + _MALFORMED + r"""
    END IF;
    v_auth := (p_command OPERATOR(pg_catalog.->>) 'authoritative')::boolean;""" + r"""
    IF v_found = 'received' THEN
""" + _object_field("result", "v_result").replace("\n    ", "\n        ") + r"""
    ELSIF p_command OPERATOR(pg_catalog.?) 'result' THEN
        """ + _MALFORMED + r"""
    END IF;
"""

_RECONCILED_KEYS: Final = ("attempt_id", "attribution", "authoritative", "found", "lease_epoch",
                            "schema_version", "send_transport", "worker")
_WITH_RESULT: Final = ", ".join(f"'{k}'" for k in sorted((*_RECONCILED_KEYS, "result")))
_WITHOUT_RESULT: Final = ", ".join(f"'{k}'" for k in sorted(_RECONCILED_KEYS))

_RECONCILED_RAW: Final = (_gateway(
    ("attempt_id", "authoritative", "found", "lease_epoch", "result", "send_transport",
     "worker"),
    _ATTEMPT_DECLARE + _SETTLE_DECLARE
    + "    v_found text;\n    v_transport text;\n    v_auth boolean;\n    v_cause text;\n",
    _ATTEMPT_PARSE + _FOUND_PARSE,
    _FENCE.replace("__CALL__", "reconciled") + r"""
    IF v_a.state IN (__TERMINAL__) THEN
        RETURN """ + _out(outcome="'already_terminal'") + r""";
    END IF;
    IF v_a.state <> 'reconciling' THEN
        RETURN """ + _out(outcome="'not_reconciling'") + r""";
    END IF;
    IF v_found = 'unknown' THEN
        -- T20: the attempt stays reconciling, open and joinable; no dispatch
        UPDATE {schema}.m05_av_attempts SET reconcile_outcome = 'unknown', updated_at = v_now
         WHERE attempt_id = v_attempt;
        PERFORM {schema}.av_audit('reconcile_unknown', v_worker, v_ref, v_attempt,
            v_a.context_revision, v_c.generation, pg_catalog.jsonb_build_object(
                'lease_epoch', v_epoch));
        RETURN """ + _out(outcome="'reconciling'") + r""";
    END IF;
    IF v_found = 'not_received' THEN
        -- Absence is definite only under the ORIGINAL sender's guarantees, through the same
        -- transport, from an authoritative lookup, after the window and skew (Codex 13:21Z).
        v_cause := CASE
            WHEN v_a.submit_by IS NULL OR v_a.send_transport IS NULL THEN 'unbound'
            WHEN NOT (v_a.send_guarantees OPERATOR(pg_catalog.@>)
                      '["authoritative_absence", "deadline_at_acceptance"]'::jsonb)
                THEN 'guarantee_missing'
            WHEN v_transport IS DISTINCT FROM v_a.send_transport THEN 'transport_changed'
            WHEN NOT v_auth THEN 'lookup_not_authoritative'
            WHEN {schema}.av_now() <= v_a.submit_by
                     OPERATOR(pg_catalog.+) make_interval(secs => __SKEW__)
                THEN 'window_open'
        END;
        IF v_cause IS NOT NULL THEN
            UPDATE {schema}.m05_av_attempts SET reconcile_outcome = 'unknown',
                   updated_at = v_now
             WHERE attempt_id = v_attempt;
            PERFORM {schema}.av_audit('absence_not_authoritative', v_worker, v_ref, v_attempt,
                v_a.context_revision, v_c.generation, pg_catalog.jsonb_build_object(
                    'cause', v_cause, 'lease_epoch', v_epoch));
            RETURN """ + _out(outcome="'reconciling'") + r""";
        END IF;
        -- T19: confirmed not received; a fresh attempt id may be claimed
""" + _terminal("failed", "'not_received'") + r"""
        UPDATE {schema}.m05_av_attempts SET reconcile_outcome = 'not_received'
         WHERE attempt_id = v_attempt;
        PERFORM {schema}.av_audit('reconciled_not_received', v_worker, v_ref, v_attempt,
            v_a.context_revision, v_c.generation, pg_catalog.jsonb_build_object(
                'lease_epoch', v_epoch));
        RETURN """ + _out(outcome="'failed'", reason="'not_received'") + r""";
    END IF;
    -- T18: received by the ORIGINAL attempt id -> settle once
""" + _VALIDATE + _SETTLE_REPLAY.replace("    IF v_a.state = 'settled'", "    IF false")
    + _SETTLE_SQL).replace("__TERMINAL__", _T).replace("__SKEW__", str(SKEW_S)))
# `result` is present exactly when found = received (enforced by _FOUND_PARSE): the closed
# key set therefore admits the two exact sets, and nothing else.
_RECONCILED: Final = _RECONCILED_RAW.replace(
    f"IF v_keys IS DISTINCT FROM ARRAY[{_WITH_RESULT}]::text[] THEN",
    f"IF v_keys IS DISTINCT FROM ARRAY[{_WITH_RESULT}]::text[]\n"
    f"       AND v_keys IS DISTINCT FROM ARRAY[{_WITHOUT_RESULT}]::text[] THEN", 1)
assert _RECONCILED != _RECONCILED_RAW

# --- t179 authorize_send ------------------------------------------------------------------
# Derived from the D3a authorize body (t161, unchanged): same fence, gate and outcomes; on
# `authorized` the SAME transaction binds the sender's deadline, transport and guarantees.

_D3A_AUTH_KEYS: Final = ("ARRAY['attempt_id', 'attribution', 'expected_context_revision', "
                         "'lease_epoch', 'schema_version', 'worker']::text[]")
_SEND_KEYS: Final = ("ARRAY['attempt_id', 'attribution', 'expected_context_revision', "
                     "'lease_epoch', 'schema_version', 'send_guarantees', 'send_transport', "
                     "'worker']::text[]")
_SEND_PARSE: Final = (_text_field("send_transport", "v_transport", _TRANSPORT_RE) + r"""
    IF pg_catalog.jsonb_typeof(p_command OPERATOR(pg_catalog.->) 'send_guarantees')
          IS DISTINCT FROM 'array'
       OR pg_catalog.jsonb_array_length(p_command OPERATOR(pg_catalog.->) 'send_guarantees')
          > 2
       OR EXISTS (SELECT 1 FROM pg_catalog.jsonb_array_elements(
                      p_command OPERATOR(pg_catalog.->) 'send_guarantees') AS g(value)
                   WHERE pg_catalog.jsonb_typeof(g.value) IS DISTINCT FROM 'string'
                      OR (g.value #>> '{}') NOT IN (@@GUARANTEES@@))
       OR (SELECT pg_catalog.count(DISTINCT g.value) FROM pg_catalog.jsonb_array_elements(
               p_command OPERATOR(pg_catalog.->) 'send_guarantees') AS g(value))
          <> pg_catalog.jsonb_array_length(p_command OPERATOR(pg_catalog.->) 'send_guarantees')
       THEN
        """ + _MALFORMED + r"""
    END IF;
    v_guarantees := COALESCE((SELECT pg_catalog.jsonb_agg(g.value ORDER BY
                                  (g.value #>> '{}') COLLATE "C")
                                FROM pg_catalog.jsonb_array_elements(p_command
                                     OPERATOR(pg_catalog.->) 'send_guarantees') AS g(value)),
                             '[]'::jsonb);
""").replace("@@GUARANTEES@@", sql_list(SEND_GUARANTEES))
_D3A_DISPATCH: Final = ("    UPDATE {schema}.m05_av_attempts SET state = 'dispatched',"
                        " updated_at = v_now\n")
# Slice 2 (Codex 2026-11-30T14:53:44Z): an attempt claimed before a connection denial on its
# payer/operation is cancelled here, never dispatched (av_connection_open is created by the
# slice-2 migrator t181; every D3b tenant is at a target that includes it).
_SEND_CONNECTION: Final = r"""    IF {schema}.av_connection_open(v_ref, v_a.context_revision,
                                   v_a.operation_ref) THEN
""" + _terminal("cancelled", "'connection_issue'").replace("\n    ", "\n        ") + r"""
        PERFORM {schema}.av_audit('gate_cancelled', v_worker, v_ref, v_attempt,
            v_a.context_revision, v_c.generation, pg_catalog.jsonb_build_object(
                'reason', 'connection_issue', 'lease_epoch', v_epoch));
        RETURN """ + _out(outcome="'cancelled'", reason="'connection_issue'") + r""";
    END IF;
"""
_SEND_DISPATCH: Final = _SEND_CONNECTION + (
    "    v_submit_by := {schema}.av_now() OPERATOR(pg_catalog.+) make_interval(secs => "
    + str(SEND_WINDOW_S) + ");\n"
    "    UPDATE {schema}.m05_av_attempts SET state = 'dispatched', updated_at = v_now,\n"
    "           submit_by = v_submit_by, send_transport = v_transport,\n"
    "           send_guarantees = v_guarantees\n")
_D3A_AUTHORIZED: Final = ("'outcome', 'authorized', 'operation_ref', v_a.operation_ref, "
                          "'context_revision', v_a.context_revision)")
_SEND_AUTHORIZED: Final = ("'outcome', 'authorized', 'operation_ref', v_a.operation_ref, "
                           "'context_revision', v_a.context_revision, "
                           "'submit_by', {schema}.av_iso(v_submit_by))")
_D3A_ACTOR: Final = "    v_actor := v_attr OPERATOR(pg_catalog.->>) 'principal_id';\n"
_D3A_DECLARE_TAIL: Final = "    v_expected integer;\n    v_reason text;\n"


def _derive_send(source: str) -> str:
    out = source
    for old, new in ((_D3A_AUTH_KEYS, _SEND_KEYS),
                     (_D3A_DECLARE_TAIL, _D3A_DECLARE_TAIL + "    v_transport text;\n"
                      "    v_guarantees jsonb;\n    v_submit_by timestamptz;\n"),
                     (_D3A_ACTOR, _D3A_ACTOR + _SEND_PARSE),
                     (_D3A_DISPATCH, _SEND_DISPATCH),
                     (_D3A_AUTHORIZED, _SEND_AUTHORIZED)):
        assert out.count(old) == 1, old
        out = out.replace(old, new)
    return out


_AUTHORIZE_SEND: Final = _derive_send(_AUTHORIZE)

# --- t180 owner-only TEST seam: the database clock offset read by av_now() ---------------

_CLOCK_PARAMS: Final = (("p_ms", "int8"),)
_CLOCK_BODY: Final = r"""
BEGIN
    UPDATE {schema}.m05_av_test_hooks SET clock_offset_ms = p_ms;
    RETURN true;
END;
"""

# --- registration -------------------------------------------------------------------------

GATEWAYS: Final = (
    ("t175_m05_av_acknowledge", "m05_av_acknowledge", _ACKNOWLEDGE),
    ("t176_m05_av_receive", "m05_av_receive", _RECEIVE),
    ("t177_m05_av_begin_reconcile", "m05_av_begin_reconcile", _BEGIN_RECONCILE),
    ("t178_m05_av_reconciled", "m05_av_reconciled", _RECONCILED),
    ("t179_m05_av_authorize_send", "m05_av_authorize_send", _AUTHORIZE_SEND),
)
SEAMS: Final = (
    ("t180_m05_av_test_clock_offset", "m05_av_test_clock_offset", _CLOCK_PARAMS, _CLOCK_BODY),
)

_ALL: Final[dict[str, str | UnitDefinition]] = {
    MIGRATION_ID: T174_SQL,
    **{mid: _definition(name, "volatile", body, RUNTIME_ROLE) for mid, name, body in GATEWAYS},
    **{mid: _typed(name, params, "bool", "volatile", body)
       for mid, name, params, body in SEAMS},
}

D3B_TENANT_MIGRATIONS: Final[UnitDefinitions] = MappingProxyType(dict(sorted(_ALL.items())))
D3B_INSTALLED_STATE_PROFILES: Final = MappingProxyType({
    **{mid: _profile(name, "volatile", RUNTIME_ROLE) for mid, name, _body in GATEWAYS},
    **{mid: _typed_profile(name, params, "bool", "volatile")
       for mid, name, params, _body in SEAMS},
})
