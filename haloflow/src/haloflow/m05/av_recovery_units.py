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
    _FENCE,
    _gateway,
    _object_field,
    _terminal,
    _text_field,
)
from haloflow.m05.eligibility_units import _MALFORMED
from haloflow.m05.eligibility_worker_units import _out
from haloflow.m05.reminder_units import _definition, _profile

MIGRATION_ID: Final = "t174_m05_av_recovery"
FIRST_VERSION: Final = 174
RECONCILE_OUTCOMES: Final = ("received", "not_received", "unknown")
RESULT_STATUSES: Final = ("answered", "partial", "conditional")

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
""".replace("@@OUTCOMES@@", sql_list(RECONCILE_OUTCOMES))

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

_SETTLE: Final = r"""
    -- INT-02: status answered|partial|conditional; a non-empty answers array; every answer
    -- names the attempt's own authorized question exactly once (P4)
    v_status := v_result OPERATOR(pg_catalog.->>) 'status';
    IF v_status IS NULL OR v_status NOT IN (@@STATUSES@@)
       OR pg_catalog.jsonb_typeof(v_result OPERATOR(pg_catalog.->) 'answers')
          IS DISTINCT FROM 'array'
       OR pg_catalog.jsonb_array_length(v_result OPERATOR(pg_catalog.->) 'answers') = 0 THEN
        PERFORM {schema}.av_audit('result_invalid', v_worker, v_ref, v_attempt,
            v_a.context_revision, v_c.generation, pg_catalog.jsonb_build_object(
                'reason', 'shape'));
        RETURN """ + _out(outcome="'result_invalid'") + r""";
    END IF;
    FOR v_answer IN SELECT x.value FROM pg_catalog.jsonb_array_elements(
                        v_result OPERATOR(pg_catalog.->) 'answers') AS x(value) LOOP
        IF pg_catalog.jsonb_typeof(v_answer) IS DISTINCT FROM 'object'
           OR pg_catalog.jsonb_typeof(v_answer OPERATOR(pg_catalog.->) 'finding')
              IS DISTINCT FROM 'string'
           OR (v_answer OPERATOR(pg_catalog.->>) 'question_key') IS DISTINCT FROM
              (v_a.question_key)::text
           OR v_answered OPERATOR(pg_catalog.?) (v_a.question_key)::text THEN
            PERFORM {schema}.av_audit('result_invalid', v_worker, v_ref, v_attempt,
                v_a.context_revision, v_c.generation, pg_catalog.jsonb_build_object(
                    'reason', 'answer_key'));
            RETURN """ + _out(outcome="'result_invalid'") + r""";
        END IF;
        v_answered := v_answered
            OPERATOR(pg_catalog.||) pg_catalog.to_jsonb((v_a.question_key)::text);
    END LOOP;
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
_SETTLE_SQL: Final = _SETTLE.replace("@@STATUSES@@", sql_list(RESULT_STATUSES))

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
    _FENCE.replace("__CALL__", "receive") + _SETTLE_REPLAY + r"""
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
    UPDATE {schema}.m05_av_attempts SET state = 'reconciling', updated_at = v_now
     WHERE attempt_id = v_attempt;
    PERFORM {schema}.av_audit('reconcile_begun', v_worker, v_ref, v_attempt,
        v_a.context_revision, v_c.generation, pg_catalog.jsonb_build_object(
            'lease_epoch', v_epoch, 'from_state', v_a.state));
    RETURN """ + _out(outcome="'reconciling'") + ";").replace("__TERMINAL__", _T)

# --- t178 reconciled (T18-T20) ------------------------------------------------------------

_FOUND_PARSE: Final = _text_field("found", "v_found",
                                  "'^(received|not_received|unknown)$'") + r"""
    IF v_found = 'received' THEN
""" + _object_field("result", "v_result").replace("\n    ", "\n        ") + r"""
    ELSIF p_command OPERATOR(pg_catalog.?) 'result' THEN
        """ + _MALFORMED + r"""
    END IF;
"""

_RECONCILED_KEYS: Final = ("attempt_id", "attribution", "found", "lease_epoch", "schema_version",
                            "worker")
_WITH_RESULT: Final = ", ".join(f"'{k}'" for k in sorted((*_RECONCILED_KEYS, "result")))
_WITHOUT_RESULT: Final = ", ".join(f"'{k}'" for k in sorted(_RECONCILED_KEYS))

_RECONCILED_RAW: Final = (_gateway(
    ("attempt_id", "found", "lease_epoch", "result", "worker"),
    _ATTEMPT_DECLARE + _SETTLE_DECLARE + "    v_found text;\n",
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
""" + _SETTLE_REPLAY.replace("    IF v_a.state = 'settled'", "    IF false")
    + _SETTLE_SQL).replace("__TERMINAL__", _T))
# `result` is present exactly when found = received (enforced by _FOUND_PARSE): the closed
# key set therefore admits the two exact sets, and nothing else.
_RECONCILED: Final = _RECONCILED_RAW.replace(
    f"IF v_keys IS DISTINCT FROM ARRAY[{_WITH_RESULT}]::text[] THEN",
    f"IF v_keys IS DISTINCT FROM ARRAY[{_WITH_RESULT}]::text[]\n"
    f"       AND v_keys IS DISTINCT FROM ARRAY[{_WITHOUT_RESULT}]::text[] THEN", 1)
assert _RECONCILED != _RECONCILED_RAW

# --- registration -------------------------------------------------------------------------

GATEWAYS: Final = (
    ("t175_m05_av_acknowledge", "m05_av_acknowledge", _ACKNOWLEDGE),
    ("t176_m05_av_receive", "m05_av_receive", _RECEIVE),
    ("t177_m05_av_begin_reconcile", "m05_av_begin_reconcile", _BEGIN_RECONCILE),
    ("t178_m05_av_reconciled", "m05_av_reconciled", _RECONCILED),
)

_ALL: Final[dict[str, str | UnitDefinition]] = {
    MIGRATION_ID: T174_SQL,
    **{mid: _definition(name, "volatile", body, RUNTIME_ROLE) for mid, name, body in GATEWAYS},
}

D3B_TENANT_MIGRATIONS: Final[UnitDefinitions] = MappingProxyType(dict(sorted(_ALL.items())))
D3B_INSTALLED_STATE_PROFILES: Final = MappingProxyType({
    mid: _profile(name, "volatile", RUNTIME_ROLE) for mid, name, _body in GATEWAYS})
