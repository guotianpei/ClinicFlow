"""Connected booking P1a (vbc): per-tenant units t239..t252. SYNTHETIC ONLY.

Governing: design `claude_connected-booking-p1-design-v1r3-2026-12-18.md` (C2, C3, C4s and
section 4) and the P1a interface contract. Composed behind `include_vbc` on VB1 (target 252).

- t239 `m05_vbc_schema` (migrator SQL): the four vbc tables, real at the skeleton stage:
  - `m05_vbc_calls`: the global call binding (C2), state BOUND / ENDING / ENDED only;
  - `m05_vbc_tool_calls`: the replay ledger (C3), state CLAIMED / DONE / RECOVERY_PENDING /
    RECOVERED only;
  - `m05_vbc_offer_choices`: the per-call monotonic option mapping (C2 `availability`);
  - `m05_vbc_reconciliations`: evidence linkage for an UNRESOLVED VB1 operation (C4s), unique
    per op_id.
  The runtime role holds no table privilege; the owner holds exact DML.
- t240..t252: one typed SECURITY DEFINER gateway per unit. Green prep: t240..t250 (binding
  lifecycle and replay ledger) have real bodies (conventions, clinic scope, lock order and sweep
  mode are stated above `_BIND_BODY`); t251 / t252 (`m05_vbc_reconcile`,
  `m05_vbc_read_canonical`, design C4s) have real bodies (stated above `_READ_CANONICAL_BODY`).
  EXECUTE: t240..t250 to the runtime role only; t251 / t252 to the controlled-test role
  `haloflow_vbc_controlled` only (alembic 010, red packet section 6), never to the runtime.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from types import MappingProxyType
from typing import Final

from haloflow.m01.provisioning.roles import RUNTIME_ROLE
from haloflow.m01.provisioning.units import UnitDefinition, UnitDefinitions
from haloflow.m05.reminder_units import _definition, _profile
from haloflow.m05.vb_units import VB1_TARGET as BASELINE_TARGET
from haloflow.m05.vbc_contract import (
    BINDING_STATES,
    EARLIEST_LEAD,
    EARLIEST_LEAD_TEXT,
    END_DONE,
    ENDED_TEXT,
    HANDOFF_DONE,
    LATEST_TEXT,
    LEASE_S,
    LEDGER_STATES,
    NO_OFFERS_TEXT,
    TOOLS,
    VBC_BINDING_CONFLICT,
    VBC_FENCED,
    VBC_NOT_COMPLETE,
    VBC_PAYLOAD_MISMATCH,
    VBC_SKELETON,
)

SCHEMA_MIGRATION_ID: Final = "t239_m05_vbc_schema"
VBC_TARGET: Final = 252
SKELETON_MESSAGE: Final = VBC_SKELETON
END_KINDS: Final = ("done", "declined", "disconnect")   # VB1's only end kinds

TABLES: Final = ("m05_vbc_calls", "m05_vbc_tool_calls", "m05_vbc_offer_choices",
                 "m05_vbc_reconciliations")

#: gateway function names in unit order t240..t252
GATEWAY_NAMES: Final = (
    "m05_vbc_bind", "m05_vbc_attach", "m05_vbc_end_begin", "m05_vbc_end_done",
    "m05_vbc_end_attempt", "m05_vbc_report", "m05_vbc_claim", "m05_vbc_finish",
    "m05_vbc_publish_offers", "m05_vbc_recovered", "m05_vbc_recovery_attempt",
    "m05_vbc_reconcile", "m05_vbc_read_canonical",
)


def _in(values: Iterable[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


T239_SQL: Final = (r"""
-- t239:step:tables
CREATE TABLE {schema}.m05_vbc_calls (
    provider varchar(16) NOT NULL CHECK (provider = 'vapi'),
    org_id text NOT NULL CHECK (org_id ~ '^[0-9a-f-]{36}$'),
    call_id text NOT NULL CHECK (call_id ~ '^[0-9a-f-]{36}$'),
    assistant_id text NOT NULL CHECK (assistant_id ~ '^[0-9a-f-]{36}$'),
    phone_number_id text CHECK (phone_number_id ~ '^[0-9a-f-]{36}$'),
    line_id text NOT NULL REFERENCES {schema}.m05_vb_lines (line_id),
    clinic_id text NOT NULL CHECK (char_length(clinic_id) BETWEEN 1 AND 64),
    session_id uuid,
    state varchar(8) NOT NULL DEFAULT 'BOUND' CHECK (state IN (__BINDING_STATES__)),
    end_kind varchar(12) CHECK (end_kind IN (__END_KINDS__)),
    end_result_kind varchar(16) CHECK (end_result_kind IN (__END_DONE__)),
    end_attempts integer NOT NULL DEFAULT 0 CHECK (end_attempts >= 0),
    ended_status_at timestamptz,
    report_kind text,
    report_at timestamptz,
    next_option_no integer NOT NULL DEFAULT 1 CHECK (next_option_no >= 1),
    offer_generation integer NOT NULL DEFAULT 0 CHECK (offer_generation >= 0),
    created_at timestamptz NOT NULL,
    last_event_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (provider, org_id, call_id),
    CONSTRAINT m05_vbc_calls_end_kind CHECK ((state = 'BOUND') = (end_kind IS NULL)),
    CONSTRAINT m05_vbc_calls_ended CHECK ((state = 'ENDED') = (end_result_kind IS NOT NULL)),
    CONSTRAINT m05_vbc_calls_report CHECK ((report_kind IS NULL) = (report_at IS NULL))
);
CREATE TABLE {schema}.m05_vbc_tool_calls (
    provider varchar(16) NOT NULL,
    org_id text NOT NULL,
    call_id text NOT NULL,
    tool_call_id text NOT NULL CHECK (char_length(tool_call_id) BETWEEN 1 AND 128),
    clinic_id text NOT NULL,
    digest char(64) NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$'),
    tool_name varchar(16) NOT NULL CHECK (tool_name IN (__TOOLS__)),
    resolved_payload jsonb,
    state varchar(16) NOT NULL CHECK (state IN (__LEDGER_STATES__)),
    claim_token uuid,
    lease_until timestamptz,
    reply_text text,
    recovery_attempts integer NOT NULL DEFAULT 0 CHECK (recovery_attempts >= 0),
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    finished_at timestamptz,
    PRIMARY KEY (provider, org_id, call_id, tool_call_id),
    FOREIGN KEY (provider, org_id, call_id)
        REFERENCES {schema}.m05_vbc_calls (provider, org_id, call_id),
    CONSTRAINT m05_vbc_tool_calls_payload
        CHECK (resolved_payload IS NULL
               OR (tool_name = 'book' AND jsonb_typeof(resolved_payload) = 'object')),
    CONSTRAINT m05_vbc_tool_calls_reply
        CHECK ((state IN ('DONE', 'RECOVERED')) = (reply_text IS NOT NULL)),
    CONSTRAINT m05_vbc_tool_calls_token
        CHECK ((state IN ('CLAIMED', 'RECOVERY_PENDING')) = (claim_token IS NOT NULL))
);
CREATE TABLE {schema}.m05_vbc_offer_choices (
    provider varchar(16) NOT NULL,
    org_id text NOT NULL,
    call_id text NOT NULL,
    generation integer NOT NULL CHECK (generation >= 1),
    option_no integer NOT NULL CHECK (option_no >= 1),
    handle text NOT NULL,
    fields jsonb NOT NULL CHECK (jsonb_typeof(fields) = 'object'),
    display_text text NOT NULL,
    created_at timestamptz NOT NULL,
    PRIMARY KEY (provider, org_id, call_id, option_no),
    FOREIGN KEY (provider, org_id, call_id)
        REFERENCES {schema}.m05_vbc_calls (provider, org_id, call_id)
);
CREATE TABLE {schema}.m05_vbc_reconciliations (
    op_id uuid PRIMARY KEY REFERENCES {schema}.m05_vb_operations (op_id),
    clinic_id text NOT NULL,
    item_id uuid NOT NULL REFERENCES {schema}.m05_vb_items (item_id),
    appointment_ref text NOT NULL CHECK (char_length(appointment_ref) BETWEEN 1 AND 128),
    attr_digest char(64) NOT NULL CHECK (attr_digest ~ '^[0-9a-f]{64}$'),
    read_at timestamptz NOT NULL,
    probe_record_id text NOT NULL CHECK (char_length(probe_record_id) BETWEEN 1 AND 128),
    created_at timestamptz NOT NULL
);

-- t239:step:grants
REVOKE ALL ON {schema}.m05_vbc_calls, {schema}.m05_vbc_tool_calls,
    {schema}.m05_vbc_offer_choices, {schema}.m05_vbc_reconciliations FROM haloflow_runtime;
GRANT SELECT, INSERT, UPDATE ON {schema}.m05_vbc_calls, {schema}.m05_vbc_tool_calls
    TO haloflow_m05_owner;
GRANT SELECT, INSERT ON {schema}.m05_vbc_offer_choices, {schema}.m05_vbc_reconciliations
    TO haloflow_m05_owner;
""").replace("__BINDING_STATES__", _in(BINDING_STATES)) \
    .replace("__LEDGER_STATES__", _in(LEDGER_STATES)) \
    .replace("__END_KINDS__", _in(END_KINDS)).replace("__END_DONE__", _in(sorted(END_DONE))) \
    .replace("__TOOLS__", _in(TOOLS))

_SKELETON_BODY: Final = (
    "\nBEGIN\n"
    f"    RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = '{SKELETON_MESSAGE}';\n"
    "END;\n")

# --- gateway bodies (green prep: binding lifecycle t240..t245, ledger t246..t250) ---------------
#
# Conventions (the VB1 CP2 conventions, vb_units.py): every vbc / VB1 relation is
# `{schema}`-qualified, built-ins are pg_catalog-qualified, no dynamic SQL; every timestamp written
# is the command's `now`. A command is ONE flat object; its top-level keys must be exactly the
# gateway's required keys plus any of its optional keys, `provider` must be 'vapi' and `now` must
# be present, else P0001 VBC_COMMAND_MALFORMED before anything is read.
#
# Clinic scope: the binding row is always selected by (provider, org_id, call_id) AND the
# command's clinic_id; a row of another clinic is P0002 VBC_NOT_FOUND (only `m05_vbc_bind` looks
# a call up without the clinic, to detect VBC_BINDING_CONFLICT).
#
# Lock order (design C2, everywhere in vbc): binding row, then ledger row, then offer rows. The
# end gateways take the binding FOR UPDATE; claim and finish take it FOR SHARE (so a concurrent
# end and new tool serialise on it, N8); publish_offers takes it FOR UPDATE (it advances the
# counters). No gateway waits on a VB1 row: VB1 calls are made by the Translator outside any vbc
# transaction.
#
# Sweep mode: `m05_vbc_end_begin` (signal 'idle') and `m05_vbc_end_attempt` with the key
# `"sweep": true` and NO call_id take the next due row of the command's (org, clinic) with
# FOR UPDATE SKIP LOCKED and return its call fields (the design names no listing gateway; this
# is the VB1 `m05_vb_sweep_handoff` null-target pattern). For an ENDING row `updated_at` is the
# time of the last end attempt (end_begin, end_attempt, or a sweep take). `m05_vbc_claim` has the
# same sweep mode for the recovery sweep (`_CLAIM_SWEEP`).

_MALFORMED: Final = "RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VBC_COMMAND_MALFORMED';"
_KEY: Final = ("provider", "org_id", "call_id", "clinic_id", "now")
_TOOL_KEY: Final = (*_KEY, "tool_call_id")


def _lit(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _raise(message: str, code: str = "P0001") -> str:
    return f"RAISE EXCEPTION USING ERRCODE = '{code}', MESSAGE = '{message}';"


_DECLARE: Final = r"""
DECLARE
    v_keys text[];
    v_now timestamptz;
    v_org text;
    v_call text;
    v_clinic text;
    v_tc text;
    v_txt text;
    v_kind text;
    v_b record;
    v_t record;
    v_o record;
    v_payload jsonb;
    v_reply text;
    v_n integer := 0;
    v_gen integer;
    v_no integer;
    v_flag boolean := false;
    v_nos jsonb;
"""


def _keys(required: Iterable[str], optional: Iterable[str] = ()) -> str:
    req = sorted(set(required))
    every = sorted(set(req) | set(optional))
    return r"""
    IF pg_catalog.jsonb_typeof(p_command) IS DISTINCT FROM 'object' THEN
        """ + _MALFORMED + r"""
    END IF;
    SELECT pg_catalog.array_agg(k ORDER BY k) INTO v_keys
      FROM pg_catalog.jsonb_object_keys(p_command) AS k;
    v_keys := COALESCE(v_keys, ARRAY[]::text[]);
    IF NOT (v_keys @> ARRAY[""" + _in(req) + r"""]::text[]
            AND v_keys <@ ARRAY[""" + _in(every) + r"""]::text[])
       OR (p_command ->> 'now') IS NULL OR (p_command ->> 'provider') IS DISTINCT FROM 'vapi'
       OR (p_command ->> 'org_id') IS NULL OR (p_command ->> 'clinic_id') IS NULL THEN
        """ + _MALFORMED + r"""
    END IF;
    v_now := (p_command ->> 'now')::timestamptz;
    v_org := p_command ->> 'org_id';
    v_clinic := p_command ->> 'clinic_id';
    v_call := p_command ->> 'call_id';
"""


def _lock_call(mode: str) -> str:
    """The binding row of the command's call AND clinic, locked `mode`; else VBC_NOT_FOUND."""
    return r"""
    IF v_call IS NULL THEN
        """ + _MALFORMED + r"""
    END IF;
    SELECT * INTO v_b FROM {schema}.m05_vbc_calls AS c
     WHERE c.provider = 'vapi' AND c.org_id = v_org AND c.call_id = v_call
       AND c.clinic_id = v_clinic FOR """ + mode + r""";
    IF NOT FOUND THEN
        """ + _raise("VBC_NOT_FOUND", "P0002") + r"""
    END IF;
"""


#: the ledger row of the command's tool call, FOR UPDATE (after the binding row: lock order)
_LOCK_TOOL: Final = r"""
    v_tc := p_command ->> 'tool_call_id';
    IF v_tc IS NULL THEN
        """ + _MALFORMED + r"""
    END IF;
    SELECT * INTO v_t FROM {schema}.m05_vbc_tool_calls AS t
     WHERE t.provider = 'vapi' AND t.org_id = v_org AND t.call_id = v_call
       AND t.tool_call_id = v_tc FOR UPDATE;
"""

_TOOL_NOT_FOUND: Final = r"""
    IF NOT FOUND THEN
        """ + _raise("VBC_NOT_FOUND", "P0002") + r"""
    END IF;
"""

#: the call fields a lifecycle gateway returns (never another clinic's: scope checked above)
_CALL_OUT: Final = (
    "pg_catalog.jsonb_build_object('call_id', v_b.call_id, 'clinic_id', v_b.clinic_id,"
    " 'line_id', v_b.line_id, 'assistant_id', v_b.assistant_id,"
    " 'session_id', v_b.session_id::text, 'state', v_b.state, 'end_kind', v_b.end_kind,"
    " 'end_result_kind', v_b.end_result_kind, 'end_attempts', v_b.end_attempts)")

_LEASE: Final = f"interval '{LEASE_S} seconds'"
_IDLE: Final = "interval '30 minutes'"
_END_RETRY: Final = "interval '60 seconds'"

# t240: first writer wins (C2 steps 1-3)
_BIND_BODY: Final = "".join((_DECLARE, "BEGIN", _keys(
    (*_KEY, "assistant_id", "phone_number_id", "line_id")), r"""
    v_txt := p_command ->> 'line_id';
    IF v_call IS NULL OR v_txt IS NULL OR (p_command ->> 'assistant_id') IS NULL THEN
        """ + _MALFORMED + r"""
    END IF;
    IF NOT EXISTS (SELECT 1 FROM {schema}.m05_vb_lines AS l
                    WHERE l.line_id = v_txt AND l.clinic_id = v_clinic) THEN
        """ + _raise(VBC_BINDING_CONFLICT) + r"""
    END IF;
    INSERT INTO {schema}.m05_vbc_calls AS c (provider, org_id, call_id, assistant_id,
        phone_number_id, line_id, clinic_id, created_at, last_event_at, updated_at)
    VALUES ('vapi', v_org, v_call, p_command ->> 'assistant_id',
            p_command ->> 'phone_number_id', v_txt, v_clinic, v_now, v_now, v_now)
    ON CONFLICT (provider, org_id, call_id) DO NOTHING
    RETURNING * INTO v_b;
    v_flag := FOUND;
    IF NOT v_flag THEN
        SELECT * INTO v_b FROM {schema}.m05_vbc_calls AS c
         WHERE c.provider = 'vapi' AND c.org_id = v_org AND c.call_id = v_call FOR UPDATE;
        IF v_b.assistant_id IS DISTINCT FROM (p_command ->> 'assistant_id')
           OR v_b.line_id IS DISTINCT FROM v_txt OR v_b.clinic_id IS DISTINCT FROM v_clinic
           OR (v_b.phone_number_id IS NOT NULL AND (p_command ->> 'phone_number_id') IS NOT NULL
               AND v_b.phone_number_id IS DISTINCT FROM (p_command ->> 'phone_number_id')) THEN
            """ + _raise(VBC_BINDING_CONFLICT) + r"""
        END IF;
        UPDATE {schema}.m05_vbc_calls AS c
           SET last_event_at = GREATEST(c.last_event_at, v_now)
         WHERE c.provider = v_b.provider AND c.org_id = v_b.org_id AND c.call_id = v_b.call_id
        RETURNING * INTO v_b;
    END IF;
    RETURN """ + _CALL_OUT + r""" || pg_catalog.jsonb_build_object('created', v_flag);
END;
"""))

# t241: session attach (set once, else equal)
_ATTACH_BODY: Final = "".join((_DECLARE, "BEGIN", _keys((*_KEY, "session_id")),
                               _lock_call("UPDATE"), r"""
    v_txt := p_command ->> 'session_id';
    IF v_txt IS NULL
       OR v_txt !~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' THEN
        """ + _MALFORMED + r"""
    END IF;
    IF v_b.session_id IS NULL THEN
        UPDATE {schema}.m05_vbc_calls AS c SET session_id = v_txt::uuid
         WHERE c.provider = v_b.provider AND c.org_id = v_b.org_id AND c.call_id = v_b.call_id
        RETURNING * INTO v_b;
    ELSIF v_b.session_id <> v_txt::uuid THEN
        """ + _raise(VBC_BINDING_CONFLICT) + r"""
    END IF;
    RETURN """ + _CALL_OUT + r""";
END;
"""))

# t242: the first end signal BOUND -> ENDING (any later signal: NOOP, calls nothing); a status
# signal records ended_status_at once. Sweep mode (signal 'idle', "sweep": true, no call_id): the
# next BOUND row of the clinic with no event for 30 minutes.
_END_BEGIN_BODY: Final = "".join((_DECLARE, "BEGIN", _keys(
    ("provider", "org_id", "clinic_id", "now", "kind", "signal"), ("call_id", "sweep")), r"""
    v_kind := p_command ->> 'kind';
    v_txt := p_command ->> 'signal';
    IF v_kind IS NULL OR NOT (v_kind = ANY (ARRAY[""" + _in(END_KINDS) + r"""]))
       OR v_txt IS NULL OR NOT (v_txt = ANY (ARRAY['status', 'report', 'idle']))
       OR ((v_txt = 'idle') IS DISTINCT FROM (v_call IS NULL))
       OR ((p_command -> 'sweep') IS NOT NULL) IS DISTINCT FROM (v_call IS NULL)
       OR ((p_command -> 'sweep') IS NOT NULL
           AND (p_command -> 'sweep') IS DISTINCT FROM 'true'::jsonb) THEN
        """ + _MALFORMED + r"""
    END IF;
    IF v_call IS NULL THEN
        SELECT * INTO v_b FROM {schema}.m05_vbc_calls AS c
         WHERE c.provider = 'vapi' AND c.org_id = v_org AND c.clinic_id = v_clinic
           AND c.state = 'BOUND' AND c.last_event_at <= v_now - """ + _IDLE + r"""
         ORDER BY c.last_event_at, c.call_id LIMIT 1 FOR UPDATE SKIP LOCKED;
        IF NOT FOUND THEN
            RETURN pg_catalog.jsonb_build_object('outcome', 'NONE');
        END IF;
    ELSE""" + _lock_call("UPDATE").replace("\n", "\n    ") + r"""
    END IF;
    IF v_b.state = 'BOUND' THEN
        UPDATE {schema}.m05_vbc_calls AS c
           SET state = 'ENDING', end_kind = v_kind, updated_at = v_now,
               ended_status_at = CASE WHEN v_txt = 'status'
                                      THEN COALESCE(c.ended_status_at, v_now)
                                      ELSE c.ended_status_at END
         WHERE c.provider = v_b.provider AND c.org_id = v_b.org_id AND c.call_id = v_b.call_id
        RETURNING * INTO v_b;
        v_flag := true;
    ELSIF v_txt = 'status' AND v_b.ended_status_at IS NULL THEN
        UPDATE {schema}.m05_vbc_calls AS c SET ended_status_at = v_now
         WHERE c.provider = v_b.provider AND c.org_id = v_b.org_id AND c.call_id = v_b.call_id
        RETURNING * INTO v_b;
    END IF;
    RETURN """ + _CALL_OUT + r""" || pg_catalog.jsonb_build_object(
        'outcome', CASE WHEN v_flag THEN 'BEGUN' ELSE 'NOOP' END);
END;
"""))

# t243: ENDING -> ENDED ONLY with an end-predicate kind (section 2b); ENDED: NOOP
_END_DONE_BODY: Final = "".join((_DECLARE, "BEGIN", _keys((*_KEY, "kind")),
                                 _lock_call("UPDATE"), r"""
    v_kind := p_command ->> 'kind';
    IF v_kind IS NULL OR NOT (v_kind = ANY (ARRAY[""" + _in(sorted(END_DONE)) + r"""])) THEN
        """ + _raise(VBC_NOT_COMPLETE) + r"""
    END IF;
    IF v_b.state = 'ENDING' THEN
        UPDATE {schema}.m05_vbc_calls AS c
           SET state = 'ENDED', end_result_kind = v_kind, updated_at = v_now
         WHERE c.provider = v_b.provider AND c.org_id = v_b.org_id AND c.call_id = v_b.call_id
        RETURNING * INTO v_b;
        RETURN """ + _CALL_OUT + r""" || pg_catalog.jsonb_build_object('outcome', 'ENDED');
    ELSIF v_b.state = 'ENDED' THEN
        RETURN """ + _CALL_OUT + r""" || pg_catalog.jsonb_build_object('outcome', 'NOOP');
    END IF;
    """ + _raise("VBC_INVALID_STATE") + r"""
END;
"""))

# t244: a not-complete end attempt on an ENDING row (+1, attempt time); ENDED/BOUND: NOOP.
# Sweep mode ("sweep": true, no call_id): take the next ENDING row last attempted >= 60 s ago.
_END_ATTEMPT_BODY: Final = "".join((_DECLARE, "BEGIN", _keys(
    ("provider", "org_id", "clinic_id", "now"), ("call_id", "sweep")), r"""
    IF ((p_command -> 'sweep') IS NOT NULL) IS DISTINCT FROM (v_call IS NULL)
       OR ((p_command -> 'sweep') IS NOT NULL
           AND (p_command -> 'sweep') IS DISTINCT FROM 'true'::jsonb) THEN
        """ + _MALFORMED + r"""
    END IF;
    IF v_call IS NULL THEN
        SELECT * INTO v_b FROM {schema}.m05_vbc_calls AS c
         WHERE c.provider = 'vapi' AND c.org_id = v_org AND c.clinic_id = v_clinic
           AND c.state = 'ENDING' AND c.updated_at <= v_now - """ + _END_RETRY + r"""
         ORDER BY c.updated_at, c.call_id LIMIT 1 FOR UPDATE SKIP LOCKED;
        IF NOT FOUND THEN
            RETURN pg_catalog.jsonb_build_object('outcome', 'NONE');
        END IF;
        UPDATE {schema}.m05_vbc_calls AS c SET updated_at = v_now
         WHERE c.provider = v_b.provider AND c.org_id = v_b.org_id AND c.call_id = v_b.call_id
        RETURNING * INTO v_b;
        RETURN """ + _CALL_OUT + r""" || pg_catalog.jsonb_build_object('outcome', 'TAKEN');
    END IF;""" + _lock_call("UPDATE") + r"""
    IF v_b.state = 'ENDING' THEN
        UPDATE {schema}.m05_vbc_calls AS c
           SET end_attempts = LEAST(c.end_attempts + 1, 1000000), updated_at = v_now
         WHERE c.provider = v_b.provider AND c.org_id = v_b.org_id AND c.call_id = v_b.call_id
        RETURNING * INTO v_b;
        v_flag := true;
    END IF;
    RETURN """ + _CALL_OUT + r""" || pg_catalog.jsonb_build_object(
        'outcome', CASE WHEN v_flag THEN 'ATTEMPTED' ELSE 'NOOP' END);
END;
"""))

# t245: the report is data, set once by the first end-of-call-report, in any state
_REPORT_BODY: Final = "".join((_DECLARE, "BEGIN", _keys((*_KEY, "report_kind")),
                               _lock_call("UPDATE"), r"""
    IF pg_catalog.jsonb_typeof(p_command -> 'report_kind') IS DISTINCT FROM 'string' THEN
        """ + _MALFORMED + r"""
    END IF;
    IF v_b.report_at IS NULL THEN
        UPDATE {schema}.m05_vbc_calls AS c
           SET report_kind = p_command ->> 'report_kind', report_at = v_now
         WHERE c.provider = v_b.provider AND c.org_id = v_b.org_id AND c.call_id = v_b.call_id
        RETURNING * INTO v_b;
        v_flag := true;
    END IF;
    RETURN """ + _CALL_OUT + r""" || pg_catalog.jsonb_build_object('recorded', v_flag);
END;
"""))

_INSERT_TOOL: Final = r"""
            INSERT INTO {schema}.m05_vbc_tool_calls AS t (provider, org_id, call_id,
                tool_call_id, clinic_id, digest, tool_name, resolved_payload, state, claim_token,
                lease_until, reply_text, created_at, updated_at, finished_at)
            VALUES ('vapi', v_org, v_call, v_tc, v_clinic, p_command ->> 'digest',
                    p_command ->> 'tool_name', v_payload, __STATE__, __TOKEN__, __LEASE__,
                    v_reply, v_now, v_now, __FINISHED__)
            ON CONFLICT (provider, org_id, call_id, tool_call_id) DO NOTHING
            RETURNING * INTO v_t;"""

_EXECUTE_OUT: Final = (
    "pg_catalog.jsonb_build_object('outcome', 'EXECUTE', 'claim_token', v_t.claim_token::text,"
    " 'resolved_payload', v_t.resolved_payload, 'takeover', v_flag)")

#: claim sweep mode (vbc_vapi rule 5): `"sweep": true` and NO call_id / tool_call_id / tool_name /
#: digest / option takes the next RECOVERY_PENDING row of the command's (org, clinic) whose
#: recovery lease has expired, as rule 2 does (new token, `lease_until = now + LEASE_S`, the
#: previous token fenced). Lock order: the binding row FOR SHARE SKIP LOCKED, then the ledger row
#: FOR UPDATE SKIP LOCKED, re-checked after the lock. Returns the call fields plus `tool_call_id`,
#: `claim_token` and outcome RECOVER, or outcome NONE.
_CLAIM_SWEEP: Final = r"""
    IF (p_command -> 'sweep') IS NOT NULL THEN
        IF (p_command -> 'sweep') IS DISTINCT FROM 'true'::jsonb OR v_call IS NOT NULL
           OR (p_command -> 'tool_call_id') IS NOT NULL OR (p_command -> 'tool_name') IS NOT NULL
           OR (p_command -> 'digest') IS NOT NULL OR (p_command -> 'option') IS NOT NULL THEN
            """ + _MALFORMED + r"""
        END IF;
        FOR v_o IN
            SELECT t.call_id, t.tool_call_id
              FROM {schema}.m05_vbc_tool_calls AS t
              JOIN {schema}.m05_vbc_calls AS c
                ON c.provider = t.provider AND c.org_id = t.org_id AND c.call_id = t.call_id
             WHERE t.provider = 'vapi' AND t.org_id = v_org AND t.clinic_id = v_clinic
               AND c.clinic_id = v_clinic AND t.state = 'RECOVERY_PENDING'
               AND t.lease_until < v_now
             ORDER BY t.lease_until, t.call_id, t.tool_call_id
             LIMIT 1000
        LOOP
            SELECT * INTO v_b FROM {schema}.m05_vbc_calls AS c
             WHERE c.provider = 'vapi' AND c.org_id = v_org AND c.call_id = v_o.call_id
               AND c.clinic_id = v_clinic FOR SHARE SKIP LOCKED;
            CONTINUE WHEN NOT FOUND;
            SELECT * INTO v_t FROM {schema}.m05_vbc_tool_calls AS t
             WHERE t.provider = 'vapi' AND t.org_id = v_org AND t.call_id = v_o.call_id
               AND t.tool_call_id = v_o.tool_call_id FOR UPDATE SKIP LOCKED;
            CONTINUE WHEN NOT FOUND;
            CONTINUE WHEN v_t.state <> 'RECOVERY_PENDING' OR v_t.lease_until >= v_now;
            UPDATE {schema}.m05_vbc_tool_calls AS t
               SET claim_token = pg_catalog.gen_random_uuid(),
                   lease_until = v_now + """ + _LEASE + r""", updated_at = v_now
             WHERE t.provider = v_t.provider AND t.org_id = v_t.org_id
               AND t.call_id = v_t.call_id AND t.tool_call_id = v_t.tool_call_id
            RETURNING * INTO v_t;
            RETURN """ + _CALL_OUT + r""" || pg_catalog.jsonb_build_object(
                'outcome', 'RECOVER', 'tool_call_id', v_t.tool_call_id,
                'claim_token', v_t.claim_token::text);
        END LOOP;
        RETURN pg_catalog.jsonb_build_object('outcome', 'NONE');
    END IF;
    IF v_call IS NULL OR (p_command -> 'tool_call_id') IS NULL
       OR (p_command -> 'tool_name') IS NULL OR (p_command -> 'digest') IS NULL THEN
        """ + _MALFORMED + r"""
    END IF;
"""

# t246: the replay ledger claim (C3; vbc_vapi docstring rules 1-2; C2 "Tools after end": a NEW
# tool_call_id executes only on a BOUND binding, otherwise it is stored DONE ENDED_TEXT; a book is
# resolved here against the binding's CURRENT generation, else stored DONE LATEST_TEXT); sweep
# mode above (rule 5)
_CLAIM_BODY: Final = "".join((_DECLARE, "BEGIN", _keys(
    ("provider", "org_id", "clinic_id", "now"),
    ("call_id", "tool_call_id", "tool_name", "digest", "option", "sweep")),
                              _CLAIM_SWEEP, _lock_call("SHARE"), r"""
    IF (p_command ->> 'tool_name') IS NULL
       OR NOT ((p_command ->> 'tool_name') = ANY (ARRAY[""" + _in(TOOLS) + r"""]))
       OR (p_command ->> 'digest') IS NULL OR (p_command ->> 'digest') !~ '^[0-9a-f]{64}$'
       OR ((p_command ->> 'tool_name') = 'book')
          IS DISTINCT FROM COALESCE(pg_catalog.jsonb_typeof(p_command -> 'option') = 'number',
                                    false) THEN
        """ + _MALFORMED + r"""
    END IF;""" + _LOCK_TOOL + r"""
    IF NOT FOUND THEN
        IF v_b.state <> 'BOUND' THEN
            v_reply := """ + _lit(ENDED_TEXT) + r""";
        ELSIF (p_command ->> 'tool_name') = 'book' THEN
            SELECT * INTO v_o FROM {schema}.m05_vbc_offer_choices AS o
             WHERE o.provider = 'vapi' AND o.org_id = v_org AND o.call_id = v_call
               AND o.generation = v_b.offer_generation
               AND o.option_no::numeric = (p_command ->> 'option')::numeric;
            IF FOUND THEN
                v_payload := pg_catalog.jsonb_build_object(
                    'option_no', v_o.option_no, 'generation', v_o.generation,
                    'handle', v_o.handle, 'fields', v_o.fields);
            ELSE
                v_reply := """ + _lit(LATEST_TEXT) + r""";
            END IF;
        END IF;
        IF v_reply IS NOT NULL THEN""" + _INSERT_TOOL.replace("__STATE__", "'DONE'")
                             .replace("__TOKEN__", "NULL").replace("__LEASE__", "NULL")
                             .replace("__FINISHED__", "v_now") + r"""
            IF FOUND THEN
                RETURN pg_catalog.jsonb_build_object(
                    'outcome', CASE WHEN v_b.state <> 'BOUND' THEN 'ENDED' ELSE 'LATEST' END,
                    'reply_text', v_reply);
            END IF;
        ELSE""" + _INSERT_TOOL.replace("__STATE__", "'CLAIMED'")
                             .replace("__TOKEN__", "pg_catalog.gen_random_uuid()")
                             .replace("__LEASE__", "v_now + " + _LEASE)
                             .replace("__FINISHED__", "NULL") + r"""
            IF FOUND THEN
                RETURN """ + _EXECUTE_OUT + r""";
            END IF;
        END IF;
        -- a concurrent first claim of the same key committed first: decide on its row
        SELECT * INTO v_t FROM {schema}.m05_vbc_tool_calls AS t
         WHERE t.provider = 'vapi' AND t.org_id = v_org AND t.call_id = v_call
           AND t.tool_call_id = v_tc FOR UPDATE;""" + _TOOL_NOT_FOUND + r"""
    END IF;
    IF v_t.digest <> (p_command ->> 'digest') OR v_t.tool_name <> (p_command ->> 'tool_name') THEN
        """ + _raise(VBC_PAYLOAD_MISMATCH) + r"""
    END IF;
    IF v_t.state IN ('DONE', 'RECOVERED') THEN
        RETURN pg_catalog.jsonb_build_object('outcome', 'REPLAY', 'reply_text', v_t.reply_text);
    END IF;
    IF v_t.lease_until >= v_now THEN
        RETURN pg_catalog.jsonb_build_object('outcome', 'WAIT');
    END IF;
    IF v_t.state = 'CLAIMED' AND v_t.tool_name = 'book' THEN
        -- C3 rule for book: re-executed with the STORED resolved_payload under a new token
        UPDATE {schema}.m05_vbc_tool_calls AS t
           SET claim_token = pg_catalog.gen_random_uuid(), lease_until = v_now + """ + _LEASE
                              + r""", updated_at = v_now
         WHERE t.provider = v_t.provider AND t.org_id = v_t.org_id AND t.call_id = v_t.call_id
           AND t.tool_call_id = v_t.tool_call_id
        RETURNING * INTO v_t;
        v_flag := true;
        RETURN """ + _EXECUTE_OUT + r""";
    END IF;
    -- non-book CLAIMED (expired) or RECOVERY_PENDING (recovery lease expired): take the recovery
    UPDATE {schema}.m05_vbc_tool_calls AS t
       SET state = 'RECOVERY_PENDING', claim_token = pg_catalog.gen_random_uuid(),
           lease_until = v_now + """ + _LEASE + r""", updated_at = v_now
     WHERE t.provider = v_t.provider AND t.org_id = v_t.org_id AND t.call_id = v_t.call_id
       AND t.tool_call_id = v_t.tool_call_id
    RETURNING * INTO v_t;
    RETURN pg_catalog.jsonb_build_object('outcome', 'RECOVER',
                                         'claim_token', v_t.claim_token::text);
END;
"""))

_FENCED_OUT: Final = (
    "pg_catalog.jsonb_build_object('outcome', '" + VBC_FENCED + "', 'reply_text', v_t.reply_text)")
_TOKEN_OK: Final = "v_t.claim_token::text IS NOT DISTINCT FROM (p_command ->> 'claim_token')"

# t247: finish (token-checked); anything else RETURNS VBC_FENCED with the stored reply
_FINISH_BODY: Final = "".join((_DECLARE, "BEGIN", _keys((*_TOOL_KEY, "claim_token", "reply_text")),
                               _lock_call("SHARE"), r"""
    IF pg_catalog.jsonb_typeof(p_command -> 'reply_text') IS DISTINCT FROM 'string' THEN
        """ + _MALFORMED + r"""
    END IF;""" + _LOCK_TOOL + _TOOL_NOT_FOUND + r"""
    IF v_t.state <> 'CLAIMED' OR NOT (""" + _TOKEN_OK + r""") THEN
        RETURN """ + _FENCED_OUT + r""";
    END IF;
    UPDATE {schema}.m05_vbc_tool_calls AS t
       SET state = 'DONE', reply_text = p_command ->> 'reply_text', claim_token = NULL,
           lease_until = NULL, updated_at = v_now, finished_at = v_now
     WHERE t.provider = v_t.provider AND t.org_id = v_t.org_id AND t.call_id = v_t.call_id
       AND t.tool_call_id = v_t.tool_call_id;
    RETURN pg_catalog.jsonb_build_object('outcome', 'FINISHED');
END;
"""))

# t248: atomic offer publication (vbc_vapi rule 7; vbc_support contract)
_PUBLISH_BODY: Final = "".join((_DECLARE, "BEGIN", _keys((*_TOOL_KEY, "claim_token", "offers"),
                                                          ("lead",)),
                                _lock_call("UPDATE"), _LOCK_TOOL, _TOOL_NOT_FOUND, r"""
    IF v_t.state <> 'CLAIMED' OR NOT (""" + _TOKEN_OK + r""") THEN
        RETURN """ + _FENCED_OUT + r""";
    END IF;
    IF pg_catalog.jsonb_typeof(p_command -> 'offers') IS DISTINCT FROM 'array' THEN
        """ + _MALFORMED + r"""
    END IF;
    IF EXISTS (SELECT 1 FROM pg_catalog.jsonb_array_elements(p_command -> 'offers') AS e
                   WHERE pg_catalog.jsonb_typeof(e -> 'handle') IS DISTINCT FROM 'string'
                      OR pg_catalog.jsonb_typeof(e -> 'fields') IS DISTINCT FROM 'object'
                      OR pg_catalog.jsonb_typeof(e -> 'display_text')
                         IS DISTINCT FROM 'string') THEN
        """ + _MALFORMED + r"""
    END IF;
    -- v1r24 C2-E5: `lead` is optional; when present it is exactly "earliest" with ONE offer
    IF (p_command -> 'lead') IS NOT NULL
       AND ((p_command -> 'lead') IS DISTINCT FROM pg_catalog.to_jsonb(""" + _lit(EARLIEST_LEAD)
                                                                        + r"""::text)
            OR pg_catalog.jsonb_array_length(p_command -> 'offers') <> 1) THEN
        """ + _MALFORMED + r"""
    END IF;
    v_gen := v_b.offer_generation + 1;
    v_no := v_b.next_option_no;
    INSERT INTO {schema}.m05_vbc_offer_choices AS o (provider, org_id, call_id, generation,
        option_no, handle, fields, display_text, created_at)
    SELECT 'vapi', v_org, v_call, v_gen, v_no + (x.ord - 1)::integer, x.e ->> 'handle',
           x.e -> 'fields', x.e ->> 'display_text', v_now
      FROM pg_catalog.jsonb_array_elements(p_command -> 'offers') WITH ORDINALITY AS x(e, ord);
    GET DIAGNOSTICS v_n = ROW_COUNT;
    SELECT pg_catalog.string_agg('Option ' || (v_no + (x.ord - 1)::integer)::text || ': '
                                 || (x.e ->> 'display_text') || '.', ' ' ORDER BY x.ord),
           pg_catalog.jsonb_agg(v_no + (x.ord - 1)::integer ORDER BY x.ord)
      INTO v_reply, v_nos
      FROM pg_catalog.jsonb_array_elements(p_command -> 'offers') WITH ORDINALITY AS x(e, ord);
    -- the earliest option (v1r24 C2-E2): the empty-window sentence, the lead, the one option
    IF (p_command -> 'lead') IS NOT NULL THEN
        v_reply := """ + _lit(NO_OFFERS_TEXT + " " + EARLIEST_LEAD_TEXT + " ") + r""" || v_reply;
    END IF;
    -- an EMPTY generation (v1r23 F2): no option row, the counter unchanged, the fixed reply
    v_reply := COALESCE(v_reply, """ + _lit(NO_OFFERS_TEXT) + r""");
    v_nos := COALESCE(v_nos, '[]'::jsonb);
    UPDATE {schema}.m05_vbc_calls AS c
       SET next_option_no = v_no + v_n, offer_generation = v_gen
     WHERE c.provider = v_b.provider AND c.org_id = v_b.org_id AND c.call_id = v_b.call_id;
    UPDATE {schema}.m05_vbc_tool_calls AS t
       SET state = 'DONE', reply_text = v_reply, claim_token = NULL, lease_until = NULL,
           updated_at = v_now, finished_at = v_now
     WHERE t.provider = v_t.provider AND t.org_id = v_t.org_id AND t.call_id = v_t.call_id
       AND t.tool_call_id = v_t.tool_call_id;
    RETURN pg_catalog.jsonb_build_object('outcome', 'PUBLISHED', 'generation', v_gen,
                                         'option_nos', v_nos, 'reply_text', v_reply);
END;
"""))

# t249: recovery completion, fenced (vbc_vapi rule 6); RECOVERED: token-independent NOOP
_RECOVERED_BODY: Final = "".join((_DECLARE, "BEGIN", _keys(
    (*_TOOL_KEY, "claim_token", "kind", "reply_text")), _lock_call("SHARE"), r"""
    IF pg_catalog.jsonb_typeof(p_command -> 'reply_text') IS DISTINCT FROM 'string'
       OR (p_command ->> 'kind') IS NULL THEN
        """ + _MALFORMED + r"""
    END IF;""" + _LOCK_TOOL + _TOOL_NOT_FOUND + r"""
    IF v_t.state = 'RECOVERED' THEN
        RETURN pg_catalog.jsonb_build_object('outcome', 'NOOP', 'reply_text', v_t.reply_text);
    END IF;
    IF v_t.state <> 'RECOVERY_PENDING' OR NOT (""" + _TOKEN_OK + r""") THEN
        RETURN """ + _FENCED_OUT + r""";
    END IF;
    IF NOT ((p_command ->> 'kind') = ANY (ARRAY[""" + _in(sorted(HANDOFF_DONE)) + r"""])) THEN
        """ + _raise(VBC_NOT_COMPLETE) + r"""
    END IF;
    UPDATE {schema}.m05_vbc_tool_calls AS t
       SET state = 'RECOVERED', reply_text = p_command ->> 'reply_text', claim_token = NULL,
           lease_until = NULL, updated_at = v_now, finished_at = v_now
     WHERE t.provider = v_t.provider AND t.org_id = v_t.org_id AND t.call_id = v_t.call_id
       AND t.tool_call_id = v_t.tool_call_id
    RETURNING * INTO v_t;
    RETURN pg_catalog.jsonb_build_object('outcome', 'RECOVERED', 'reply_text', v_t.reply_text);
END;
"""))

# t250: a not-complete recovery attempt, fenced; token and recovery lease kept (rule 3)
_RECOVERY_ATTEMPT_BODY: Final = "".join((_DECLARE, "BEGIN", _keys((*_TOOL_KEY, "claim_token")),
                                         _lock_call("SHARE"), _LOCK_TOOL, _TOOL_NOT_FOUND, r"""
    IF v_t.state <> 'RECOVERY_PENDING' OR NOT (""" + _TOKEN_OK + r""") THEN
        RETURN """ + _FENCED_OUT + r""";
    END IF;
    UPDATE {schema}.m05_vbc_tool_calls AS t
       SET recovery_attempts = LEAST(t.recovery_attempts + 1, 1000000), updated_at = v_now
     WHERE t.provider = v_t.provider AND t.org_id = v_t.org_id AND t.call_id = v_t.call_id
       AND t.tool_call_id = v_t.tool_call_id
    RETURNING * INTO v_t;
    RETURN pg_catalog.jsonb_build_object('outcome', 'ATTEMPTED',
                                         'recovery_attempts', v_t.recovery_attempts);
END;
"""))

# --- t251 / t252: controlled-test evidence linkage (design C4s) ---------------------------------
#
# The two gateways of the controlled-test reconcile driver (`vbc_controlled`). Commands are flat
# objects keyed by clinic and VB1 op (no vapi call key): the top-level keys must be exactly the
# gateway's keys, else P0001 VBC_COMMAND_MALFORMED before anything is read. Clinic scope: the op
# is selected by op_id AND the command's clinic_id; another clinic's op is P0002 VBC_NOT_FOUND
# with nothing of it in the answer. VB1 rows are only read (no lock, no write): UNRESOLVED is
# terminal in VB1 (design C4s step 5), so the predicate cannot change under the insert.

_UUID_RE: Final = "'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'"
_HEX64_RE: Final = "'^[0-9a-f]{64}$'"
#: VB1's F-unres causes (vb_units `_UNRESOLVED_CAUSES`): the staff item of an UNRESOLVED op
_UNRESOLVED_CAUSES: Final = ("write_unconfirmed_readback", "write_unconfirmed_none_found",
                             "write_unconfirmed_ambiguous")

_OP_DECLARE: Final = r"""
DECLARE
    v_keys text[];
    v_now timestamptz;
    v_read timestamptz;
    v_clinic text;
    v_op record;
    v_item uuid;
"""


def _op_keys(keys: Iterable[str]) -> str:
    """Exactly `keys` at the top level, every value a JSON string; op_id a canonical uuid."""
    want = sorted(set(keys))
    return r"""
    IF pg_catalog.jsonb_typeof(p_command) IS DISTINCT FROM 'object' THEN
        """ + _MALFORMED + r"""
    END IF;
    SELECT pg_catalog.array_agg(k ORDER BY k) INTO v_keys
      FROM pg_catalog.jsonb_object_keys(p_command) AS k;
    IF v_keys IS DISTINCT FROM ARRAY[""" + _in(want) + r"""]::text[]
       OR EXISTS (SELECT 1 FROM pg_catalog.jsonb_each(p_command) AS e
                   WHERE pg_catalog.jsonb_typeof(e.value) IS DISTINCT FROM 'string')
       OR (p_command ->> 'op_id') !~ """ + _UUID_RE + r"""
       OR pg_catalog.char_length(p_command ->> 'clinic_id') NOT BETWEEN 1 AND 64 THEN
        """ + _MALFORMED + r"""
    END IF;
    v_now := (p_command ->> 'now')::timestamptz;
    v_clinic := p_command ->> 'clinic_id';
"""


#: the op of the command's clinic (a canonical uuid text compares as the uuid)
_OP_OF_CLINIC: Final = (
    "SELECT o.op_id, o.session_id, o.clinic_id, o.state, o.canonical INTO v_op"
    " FROM {schema}.m05_vb_operations AS o"
    " WHERE o.op_id = (p_command ->> 'op_id')::uuid AND o.clinic_id = v_clinic")

# t252: the op's state, stored canonical text, F-unres item and clinic binding (read only)
_READ_CANONICAL_BODY: Final = "".join((_OP_DECLARE, "BEGIN", _op_keys(
    ("clinic_id", "op_id", "now")), r"""
    """ + _OP_OF_CLINIC + r""";
    IF NOT FOUND THEN
        """ + _raise("VBC_NOT_FOUND", "P0002") + r"""
    END IF;
    SELECT i.item_id INTO v_item FROM {schema}.m05_vb_items AS i
     WHERE i.op_id = v_op.op_id AND i.session_id = v_op.session_id
       AND i.clinic_id = v_op.clinic_id AND i.reason IN (""" + _in(_UNRESOLVED_CAUSES) + r""")
     ORDER BY i.created_at, i.item_id LIMIT 1;
    RETURN pg_catalog.jsonb_build_object(
        'op_id', v_op.op_id::text, 'state', v_op.state, 'canonical', v_op.canonical,
        'item_id', v_item::text,
        'binding', (SELECT pg_catalog.jsonb_build_object('practice_id', b.practice_id,
                                                         'profile', b.profile) || b.binding
                      FROM {schema}.m05_vb_clinic_bindings AS b
                     WHERE b.clinic_id = v_op.clinic_id));
END;
"""))

# t251: one evidence row for an UNRESOLVED op and ITS item; unique per op_id (a second link is
# refused by the primary key, the first row stays)
_RECONCILE_BODY: Final = "".join((_OP_DECLARE, "BEGIN", _op_keys(
    ("clinic_id", "op_id", "item_id", "appointment_ref", "attr_digest", "read_at",
     "probe_record_id", "now")), r"""
    IF (p_command ->> 'item_id') !~ """ + _UUID_RE + r"""
       OR (p_command ->> 'attr_digest') !~ """ + _HEX64_RE + r"""
       OR pg_catalog.char_length(p_command ->> 'appointment_ref') NOT BETWEEN 1 AND 128
       OR pg_catalog.char_length(p_command ->> 'probe_record_id') NOT BETWEEN 1 AND 128 THEN
        """ + _MALFORMED + r"""
    END IF;
    v_read := (p_command ->> 'read_at')::timestamptz;
    """ + _OP_OF_CLINIC + r""" AND o.state = 'UNRESOLVED';
    IF NOT FOUND THEN
        """ + _raise("VBC_NOT_FOUND", "P0002") + r"""
    END IF;
    SELECT i.item_id INTO v_item FROM {schema}.m05_vb_items AS i
     WHERE i.item_id = (p_command ->> 'item_id')::uuid AND i.op_id = v_op.op_id
       AND i.session_id = v_op.session_id AND i.clinic_id = v_op.clinic_id;
    IF NOT FOUND THEN
        """ + _raise("VBC_NOT_FOUND", "P0002") + r"""
    END IF;
    INSERT INTO {schema}.m05_vbc_reconciliations (op_id, clinic_id, item_id, appointment_ref,
        attr_digest, read_at, probe_record_id, created_at)
    VALUES (v_op.op_id, v_op.clinic_id, v_item, p_command ->> 'appointment_ref',
            p_command ->> 'attr_digest', v_read, p_command ->> 'probe_record_id', v_now);
    RETURN pg_catalog.jsonb_build_object('outcome', 'LINKED');
END;
"""))

_BODIES: Final = {
    "m05_vbc_bind": _BIND_BODY, "m05_vbc_attach": _ATTACH_BODY,
    "m05_vbc_end_begin": _END_BEGIN_BODY, "m05_vbc_end_done": _END_DONE_BODY,
    "m05_vbc_end_attempt": _END_ATTEMPT_BODY, "m05_vbc_report": _REPORT_BODY,
    "m05_vbc_claim": _CLAIM_BODY, "m05_vbc_finish": _FINISH_BODY,
    "m05_vbc_publish_offers": _PUBLISH_BODY, "m05_vbc_recovered": _RECOVERED_BODY,
    "m05_vbc_recovery_attempt": _RECOVERY_ATTEMPT_BODY,
    "m05_vbc_reconcile": _RECONCILE_BODY, "m05_vbc_read_canonical": _READ_CANONICAL_BODY,
}
assert set(_BODIES) <= set(GATEWAY_NAMES)
for _body in _BODIES.values():
    assert not re.search(r"__[A-Z_]+__", _body)

GATEWAYS: Final = tuple((f"t{BASELINE_TARGET + 2 + i}_{name}", name,
                         _BODIES.get(name, _SKELETON_BODY))
                        for i, name in enumerate(GATEWAY_NAMES))
assert not re.search(r"__[A-Z_]+__", T239_SQL)

#: the controlled-test execution role (alembic 010, design C4s, red packet section 6): NOLOGIN,
#: reachable only through the migrator's SET-only edge; EXECUTE on t251 / t252 and nothing else
CONTROLLED_ROLE: Final = "haloflow_vbc_controlled"
CONTROLLED_GATEWAYS: Final = frozenset({"m05_vbc_reconcile", "m05_vbc_read_canonical"})
assert CONTROLLED_GATEWAYS.issubset(GATEWAY_NAMES)


def _grantee(name: str) -> str:
    """t251 / t252 to the controlled-test role only; every other gateway to the runtime."""
    return CONTROLLED_ROLE if name in CONTROLLED_GATEWAYS else RUNTIME_ROLE


_ALL: Final[dict[str, str | UnitDefinition]] = {
    SCHEMA_MIGRATION_ID: T239_SQL,
    **{mid: _definition(name, "volatile", body, _grantee(name)) for mid, name, body in GATEWAYS},
}
VBC_TENANT_MIGRATIONS: Final[UnitDefinitions] = MappingProxyType(dict(sorted(_ALL.items())))
VBC_INSTALLED_STATE_PROFILES: Final = MappingProxyType({
    mid: _profile(name, "volatile", _grantee(name)) for mid, name, _body in GATEWAYS})
assert len(VBC_TENANT_MIGRATIONS) == VBC_TARGET - BASELINE_TARGET

# --- G-OPS CP-H (plan v1r3 section 3.2, Codex ALIGN 2dab45a3): forward units t253 / t254 ---------
#
# Composed only with `include_vbc_ops` (on top of `include_vbc`); t239..t252 are unchanged, so a
# t252 install stays distinguishable and the M01 runner can move it forward to t254.
# - t253 `m05_vbc_ending_since` (migrator SQL): `m05_vbc_calls.ending_since`, the time of the
#   row's FIRST transition into ENDING (t242's `v_now`, written as `updated_at` at the
#   transition), kept by the BEFORE INSERT OR UPDATE trigger `m05_vbc_calls_ending_since`:
#   INSERT: `updated_at` when the row is inserted ENDING, else NULL (a supplied value is
#   overwritten); UPDATE: an existing value is kept; BOUND -> ENDING sets `NEW.updated_at`;
#   anything else keeps `OLD.ending_since` (so a pre-existing ENDING row keeps NULL: unknown).
# - t254 `m05_vbc_health` (typed SECURITY DEFINER STABLE gateway, EXECUTE to the runtime only):
#   keys exactly {provider, org_id, clinic_id, now}; returns {"ending_aged",
#   "ending_since_unknown", "recovery_pending_aged", "threshold_s": 600, "as_of"} for the
#   (provider, org, clinic): ENDING with ending_since <= now - 600 s; ENDING with ending_since
#   NULL; RECOVERY_PENDING with created_at <= now - 600 s (whole-row age while pending).
# RED SKELETON: the trigger function returns NEW unchanged and t254 raises the skeleton error.

OPS_SCHEMA_MIGRATION_ID: Final = "t253_m05_vbc_ending_since"
HEALTH_GATEWAY: Final = "m05_vbc_health"
HEALTH_MIGRATION_ID: Final = "t254_m05_vbc_health"
VBC_OPS_TARGET: Final = 254
HEALTH_THRESHOLD_S: Final = 600
HEALTH_KEYS: Final = ("ending_aged", "ending_since_unknown", "recovery_pending_aged",
                      "threshold_s", "as_of")
ENDING_SINCE_TRIGGER: Final = "m05_vbc_calls_ending_since"
ENDING_SINCE_FUNCTION: Final = "vbc_ending_since"

_ENDING_SINCE_BODY: Final = r"""
BEGIN
    IF TG_OP = 'INSERT' THEN
        NEW.ending_since := CASE WHEN NEW.state = 'ENDING' THEN NEW.updated_at END;
    ELSIF OLD.ending_since IS NOT NULL THEN
        NEW.ending_since := OLD.ending_since;
    ELSIF OLD.state = 'BOUND' AND NEW.state = 'ENDING' THEN
        NEW.ending_since := NEW.updated_at;
    ELSE
        NEW.ending_since := OLD.ending_since;
    END IF;
    RETURN NEW;
END;
"""

T253_SQL: Final = r"""
-- t253:step:column
ALTER TABLE {schema}.m05_vbc_calls ADD COLUMN ending_since timestamptz;

-- t253:step:trigger
CREATE FUNCTION {schema}.vbc_ending_since() RETURNS trigger
    LANGUAGE plpgsql SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$""" + _ENDING_SINCE_BODY + r"""$body$;
REVOKE ALL ON FUNCTION {schema}.vbc_ending_since() FROM PUBLIC;
CREATE TRIGGER m05_vbc_calls_ending_since
    BEFORE INSERT OR UPDATE ON {schema}.m05_vbc_calls
    FOR EACH ROW EXECUTE FUNCTION {schema}.vbc_ending_since();
"""

_HEALTH_BODY: Final = "".join((_DECLARE, "BEGIN", _keys(
    ("provider", "org_id", "clinic_id", "now")), r"""
    RETURN pg_catalog.jsonb_build_object(
        'ending_aged', (SELECT pg_catalog.count(*) FROM {schema}.m05_vbc_calls AS c
                         WHERE c.provider = 'vapi' AND c.org_id = v_org
                           AND c.clinic_id = v_clinic AND c.state = 'ENDING'
                           AND c.ending_since <= v_now - interval '600 seconds'),
        'ending_since_unknown', (SELECT pg_catalog.count(*) FROM {schema}.m05_vbc_calls AS c
                                  WHERE c.provider = 'vapi' AND c.org_id = v_org
                                    AND c.clinic_id = v_clinic AND c.state = 'ENDING'
                                    AND c.ending_since IS NULL),
        'recovery_pending_aged', (SELECT pg_catalog.count(*) FROM {schema}.m05_vbc_tool_calls AS t
                                   WHERE t.provider = 'vapi' AND t.org_id = v_org
                                     AND t.clinic_id = v_clinic AND t.state = 'RECOVERY_PENDING'
                                     AND t.created_at <= v_now - interval '600 seconds'),
        'threshold_s', 600, 'as_of', v_now);
END;
"""))

VBC_OPS_TENANT_MIGRATIONS: Final[UnitDefinitions] = MappingProxyType({
    OPS_SCHEMA_MIGRATION_ID: T253_SQL,
    HEALTH_MIGRATION_ID: _definition(HEALTH_GATEWAY, "stable", _HEALTH_BODY, RUNTIME_ROLE),
})
VBC_OPS_INSTALLED_STATE_PROFILES: Final = MappingProxyType({
    HEALTH_MIGRATION_ID: _profile(HEALTH_GATEWAY, "stable", RUNTIME_ROLE)})
assert len(VBC_OPS_TENANT_MIGRATIONS) == VBC_OPS_TARGET - VBC_TARGET

__all__ = ["CONTROLLED_GATEWAYS", "CONTROLLED_ROLE", "ENDING_SINCE_FUNCTION",
           "ENDING_SINCE_TRIGGER", "GATEWAYS", "GATEWAY_NAMES", "HEALTH_GATEWAY", "HEALTH_KEYS",
           "HEALTH_MIGRATION_ID", "HEALTH_THRESHOLD_S", "OPS_SCHEMA_MIGRATION_ID",
           "SCHEMA_MIGRATION_ID", "SKELETON_MESSAGE", "T239_SQL", "T253_SQL",
           "TABLES", "VBC_INSTALLED_STATE_PROFILES", "VBC_OPS_INSTALLED_STATE_PROFILES",
           "VBC_OPS_TARGET", "VBC_OPS_TENANT_MIGRATIONS", "VBC_TARGET", "VBC_TENANT_MIGRATIONS"]
