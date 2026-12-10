"""Voice booking V1 (VB1): per-tenant units t220..t238. SYNTHETIC ONLY. CP0 SKELETON.

Governing: consolidated package v1r5 (sections 5, 8, 9) plus the v1r6 delta; Codex ALIGN for
CP0 (relay 20261206T044448Z); structure corrections C1..C4
(`claude_vb1-cp0-structure-corrections-2026-12-05.md`, relay 95ccbb51). Composed behind
`include_vb1` on HX1 (target 238).

- t220 `m05_vb1_schema` (migrator SQL): the VB1 tables with every storage invariant that the
  CP0 tests treat as positive controls:
  - I7 `(active_op_id IS NULL) = (status <> 'BOOKING')` (T61);
  - composite pointer FKs `(session_id, active_op_id)` / `(session_id, last_op_id)` onto
    `(session_id, op_id)` (T61b);
  - the response/state CHECK and terminal_at CHECK, and the write-once trigger raising
    `VB_RESPONSE_IMMUTABLE` (T67);
  - the VB1 items table keyed (session, reason, discriminator) (C3), with composite FKs
    `(session_id, clinic_id)` onto sessions and `(session_id, op_id)` onto operations;
  - the late-observation table with its duplicate-delivery key;
  - the owner-only test hooks (one row per gateway, `item_insert_fail_through_attempt`) read
    by the stateless helper `vb_item_fault(gateway, attempt)` (SECURITY INVOKER, owner-only).
  The runtime role holds no table privilege; the owner holds exact DML; the trigger function
  is closed to PUBLIC.
- t221..t238: one typed SECURITY DEFINER gateway per unit (C1), EXECUTE to the runtime only.
  At CP0 every body raised `P0001 'VB1 skeleton'`. CP2 implements session_open, verify_record,
  handoff_request (H1), handoff_process (H2), session_end (E) and sweep_handoff (SW handoff);
  the other twelve bodies remain the skeleton until their checkpoints.
"""

from __future__ import annotations

import re
from types import MappingProxyType
from typing import Final

from haloflow.m01.provisioning.roles import RUNTIME_ROLE
from haloflow.m01.provisioning.units import UnitDefinition, UnitDefinitions
from haloflow.m05 import vb_text
from haloflow.m05.av_acl_units import HX1_TARGET as BASELINE_TARGET
from haloflow.m05.reminder_units import _definition, _profile
from haloflow.m05.vb_commands import COMMAND_KEYS

SCHEMA_MIGRATION_ID: Final = "t220_m05_vb1_schema"
VB1_TARGET: Final = 238
SKELETON_MESSAGE: Final = "VB1 skeleton"

SESSION_STATUSES: Final = ("OPEN", "VERIFIED", "BOOKING", "BOOKED_VERIFIED", "PENDING_STAFF",
                           "DECLINED", "REFUSED", "ABANDONED")
OP_STATES: Final = ("INTENT", "WRITTEN", "UNKNOWN", "VERIFIED", "FAILED", "UNRESOLVED")
OP_TERMINAL: Final = ("VERIFIED", "FAILED", "UNRESOLVED")
HANDOFF_REASONS: Final = ("unknown_caller", "shared_phone", "verification_failed",
                          "verification_declined", "new_patient", "staff_request")
ITEM_REASONS: Final = (*HANDOFF_REASONS, "retry_limit", "write_unconfirmed_none_found",
                       "write_unconfirmed_ambiguous", "write_unconfirmed_readback",
                       "late_write_after_resolution", "late_result_contradiction")
OBS_KINDS: Final = ("BOOKED", "CONFLICT", "REJECTED", "UNKNOWN")
EVIDENCE: Final = ("NOT_RUN", "MATCHED_ACTIVE", "INACTIVE", "MISMATCH", "NOT_FOUND", "UNKNOWN")
DISPOSITIONS: Final = ("CONSISTENT", "KNOWN_UNRESOLVED", "LATE_WRITE", "DIVERGENT",
                       "NO_EFFECT", "NO_INFO")
TABLES: Final = ("m05_vb_integrations", "m05_vb_lines", "m05_vb_clinic_bindings",
                 "m05_vb_call_sessions", "m05_vb_offers", "m05_vb_operations",
                 "m05_vb_late_observations", "m05_vb_items", "m05_vb_test_hooks")

#: (function name, v1r5 transaction) in unit order t221..t238.
GATEWAY_NAMES: Final = (
    ("m05_vb_session_open", "session open"), ("m05_vb_verify_record", "verify"),
    ("m05_vb_offer_mint", "offers request"), ("m05_vb_book_intent", "B1 claim"),
    ("m05_vb_lease_check", "L"), ("m05_vb_book_record", "B2 with F-fail"),
    ("m05_vb_book_finalize_ok", "F-ok"), ("m05_vb_book_finalize_unresolved", "F-unres"),
    ("m05_vb_handoff_request", "H1"), ("m05_vb_handoff_process", "H2"),
    ("m05_vb_session_end", "E"), ("m05_vb_recover_claim", "R"),
    ("m05_vb_late_receive", "LR"), ("m05_vb_late_claim", "LP-claim"),
    ("m05_vb_late_lease_check", "observation lease check"),
    ("m05_vb_late_finish", "LP-finish"), ("m05_vb_sweep_abandon", "SW abandon"),
    ("m05_vb_sweep_handoff", "SW handoff"),
)


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


T220_SQL: Final = (r"""
-- t220:step:tables
CREATE TABLE {schema}.m05_vb_integrations (
    credential_id uuid PRIMARY KEY,
    token_sha256 char(64) NOT NULL UNIQUE CHECK (token_sha256 ~ '^[0-9a-f]{64}$'),
    line_ids text[] NOT NULL CHECK (cardinality(line_ids) >= 1),
    valid_from timestamptz NOT NULL,
    valid_until timestamptz,
    replaces_credential_id uuid REFERENCES {schema}.m05_vb_integrations (credential_id),
    created_at timestamptz NOT NULL,
    CHECK (valid_until IS NULL OR valid_until > valid_from)
);
CREATE TABLE {schema}.m05_vb_lines (
    line_id text PRIMARY KEY CHECK (char_length(line_id) BETWEEN 1 AND 32),
    clinic_id text NOT NULL CHECK (char_length(clinic_id) BETWEEN 1 AND 64)
);
CREATE TABLE {schema}.m05_vb_clinic_bindings (
    clinic_id text PRIMARY KEY CHECK (char_length(clinic_id) BETWEEN 1 AND 64),
    practice_id text NOT NULL CHECK (char_length(practice_id) BETWEEN 1 AND 64),
    profile varchar(16) NOT NULL CHECK (profile IN ('athena-sim', 'generic-sim')),
    binding jsonb NOT NULL CHECK (jsonb_typeof(binding) = 'object'),
    rules jsonb NOT NULL CHECK (jsonb_typeof(rules) = 'object'),
    callback_text text,
    updated_at timestamptz NOT NULL
);
CREATE TABLE {schema}.m05_vb_call_sessions (
    session_id uuid PRIMARY KEY,
    clinic_id text NOT NULL REFERENCES {schema}.m05_vb_clinic_bindings (clinic_id),
    provider_call_id text NOT NULL CHECK (char_length(provider_call_id) BETWEEN 1 AND 128),
    line_id text NOT NULL REFERENCES {schema}.m05_vb_lines (line_id),
    status varchar(16) NOT NULL CHECK (status IN (__STATUSES__)),
    patient_ref text,
    -- CP2 (Codex ALIGN 74ddd8a8): session-bound digest of the single lookup candidate's DOB;
    -- unverified data, owner-only, never returned or logged (SYNTHETIC VERIFIER FIXTURE)
    verify_digest char(64) CHECK (verify_digest ~ '^[0-9a-f]{64}$'),
    active_op_id uuid,
    last_op_id uuid,
    failures integer NOT NULL DEFAULT 0 CHECK (failures BETWEEN 0 AND 3),
    end_requested varchar(12) CHECK (end_requested IN ('done', 'declined', 'disconnect')),
    end_requested_at timestamptz,
    handoff_reasons text[] NOT NULL DEFAULT '{}',
    handoff_done text[] NOT NULL DEFAULT '{}',
    outcome_mode varchar(12) CHECK (outcome_mode = 'SIMULATED'),
    opened_at timestamptz NOT NULL,
    last_activity_at timestamptz NOT NULL,
    finalized_at timestamptz,
    UNIQUE (clinic_id, provider_call_id),
    UNIQUE (session_id, clinic_id),
    CONSTRAINT m05_vb_call_sessions_i7 CHECK ((active_op_id IS NULL) = (status <> 'BOOKING')),
    CONSTRAINT m05_vb_call_sessions_end
        CHECK ((end_requested IS NULL) = (end_requested_at IS NULL)),
    CONSTRAINT m05_vb_call_sessions_reasons
        CHECK (handoff_reasons <@ ARRAY[__HANDOFF__]::text[]
               AND handoff_done <@ handoff_reasons),
    CONSTRAINT m05_vb_call_sessions_terminal
        CHECK ((status IN (__SESSION_TERMINAL__))
               = (outcome_mode IS NOT NULL AND finalized_at IS NOT NULL))
);
CREATE TABLE {schema}.m05_vb_offers (
    offer_id uuid PRIMARY KEY,
    clinic_id text NOT NULL,
    session_id uuid NOT NULL REFERENCES {schema}.m05_vb_call_sessions (session_id),
    handle_sha256 char(64) NOT NULL UNIQUE CHECK (handle_sha256 ~ '^[0-9a-f]{64}$'),
    patient_ref text NOT NULL,
    visit_type_id text NOT NULL,
    provider_id text NOT NULL,
    department_id text NOT NULL,
    location_id text NOT NULL,
    slot_ref text NOT NULL,
    start_utc timestamptz NOT NULL,
    end_utc timestamptz NOT NULL CHECK (end_utc > start_utc),
    time_zone text NOT NULL,
    expires_at timestamptz NOT NULL,
    consumed_by_op uuid,
    created_at timestamptz NOT NULL,
    UNIQUE (offer_id, session_id),
    CONSTRAINT m05_vb_offers_clinic FOREIGN KEY (session_id, clinic_id)
        REFERENCES {schema}.m05_vb_call_sessions (session_id, clinic_id)
);
CREATE TABLE {schema}.m05_vb_operations (
    op_id uuid PRIMARY KEY,
    clinic_id text NOT NULL,
    session_id uuid NOT NULL REFERENCES {schema}.m05_vb_call_sessions (session_id),
    client_op_id text NOT NULL CHECK (char_length(client_op_id) BETWEEN 1 AND 128),
    offer_id uuid NOT NULL REFERENCES {schema}.m05_vb_offers (offer_id),
    state varchar(12) NOT NULL CHECK (state IN (__OP_STATES__)),
    origin_worker text NOT NULL,
    lease_owner text,
    lease_until timestamptz,
    canonical text NOT NULL,
    digest char(64) NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$'),
    op_ref char(32) NOT NULL UNIQUE CHECK (op_ref ~ '^[0-9a-f]{32}$'),
    appointment_ref text,
    response_json text,
    terminal_at timestamptz,
    book_started_at timestamptz,
    created_at timestamptz NOT NULL,
    UNIQUE (session_id, client_op_id),
    UNIQUE (session_id, op_id),
    CONSTRAINT m05_vb_operations_clinic FOREIGN KEY (session_id, clinic_id)
        REFERENCES {schema}.m05_vb_call_sessions (session_id, clinic_id),
    CONSTRAINT m05_vb_operations_offer FOREIGN KEY (offer_id, session_id)
        REFERENCES {schema}.m05_vb_offers (offer_id, session_id),
    CONSTRAINT m05_vb_operations_response
        CHECK ((state IN (__OP_TERMINAL__)) = (response_json IS NOT NULL)),
    CONSTRAINT m05_vb_operations_terminal_at
        CHECK ((state IN (__OP_TERMINAL__)) = (terminal_at IS NOT NULL)),
    CONSTRAINT m05_vb_operations_written_ref
        CHECK (state NOT IN ('WRITTEN', 'VERIFIED') OR appointment_ref IS NOT NULL),
    CONSTRAINT m05_vb_operations_failed_ref
        CHECK (state <> 'FAILED' OR appointment_ref IS NULL)
);
ALTER TABLE {schema}.m05_vb_call_sessions
    ADD CONSTRAINT m05_vb_call_sessions_active_op_fk FOREIGN KEY (session_id, active_op_id)
        REFERENCES {schema}.m05_vb_operations (session_id, op_id),
    ADD CONSTRAINT m05_vb_call_sessions_last_op_fk FOREIGN KEY (session_id, last_op_id)
        REFERENCES {schema}.m05_vb_operations (session_id, op_id);
CREATE TABLE {schema}.m05_vb_late_observations (
    obs_id uuid PRIMARY KEY,
    clinic_id text NOT NULL,
    session_id uuid NOT NULL,
    op_id uuid NOT NULL,
    kind varchar(12) NOT NULL CHECK (kind IN (__OBS_KINDS__)),
    appointment_ref text,
    received_at timestamptz NOT NULL,
    status varchar(12) NOT NULL CHECK (status IN ('PENDING', 'PROCESSED')),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    lease_owner text,
    lease_until timestamptz,
    evidence varchar(16) NOT NULL DEFAULT 'NOT_RUN' CHECK (evidence IN (__EVIDENCE__)),
    disposition varchar(20) CHECK (disposition IN (__DISPOSITIONS__)),
    processed_at timestamptz,
    FOREIGN KEY (session_id, op_id) REFERENCES {schema}.m05_vb_operations (session_id, op_id),
    CONSTRAINT m05_vb_late_observations_clinic FOREIGN KEY (session_id, clinic_id)
        REFERENCES {schema}.m05_vb_call_sessions (session_id, clinic_id),
    CONSTRAINT m05_vb_late_observations_ref
        CHECK ((kind = 'BOOKED') = (appointment_ref IS NOT NULL)),
    CONSTRAINT m05_vb_late_observations_processed
        CHECK ((status = 'PROCESSED') = (disposition IS NOT NULL AND processed_at IS NOT NULL))
);
CREATE UNIQUE INDEX m05_vb_late_observations_delivery
    ON {schema}.m05_vb_late_observations (op_id, kind, (COALESCE(appointment_ref, '')));
CREATE TABLE {schema}.m05_vb_items (
    item_id uuid PRIMARY KEY,
    clinic_id text NOT NULL,
    session_id uuid NOT NULL REFERENCES {schema}.m05_vb_call_sessions (session_id),
    item_kind varchar(16) NOT NULL DEFAULT 'vb_callback' CHECK (item_kind = 'vb_callback'),
    reason varchar(40) NOT NULL CHECK (reason IN (__ITEM_REASONS__)),
    discriminator text NOT NULL DEFAULT '',
    op_id uuid,
    appointment_ref text,
    may_land_late boolean NOT NULL DEFAULT false,
    callback_text text,
    created_at timestamptz NOT NULL,
    UNIQUE (session_id, reason, discriminator),
    -- C3 (Codex CP0 F1): an item belongs to its session's clinic, and a non-null item operation
    -- belongs to the same session (MATCH SIMPLE: op_id NULL is allowed)
    CONSTRAINT m05_vb_items_clinic FOREIGN KEY (session_id, clinic_id)
        REFERENCES {schema}.m05_vb_call_sessions (session_id, clinic_id),
    CONSTRAINT m05_vb_items_operation FOREIGN KEY (session_id, op_id)
        REFERENCES {schema}.m05_vb_operations (session_id, op_id),
    CONSTRAINT m05_vb_items_discriminator CHECK (CASE reason
        WHEN 'late_write_after_resolution'
            THEN discriminator <> '' AND discriminator IS NOT DISTINCT FROM appointment_ref
        WHEN 'late_result_contradiction'
            THEN op_id IS NOT NULL AND discriminator = op_id::text
        ELSE discriminator = '' END)
);
-- owner-only test seam (synthetic), STATELESS so a rollback cannot undo it (Codex CP0 F3):
-- the item insert of `gateway` fails while the command's attempt number (1-based; in-place
-- retries pass 2 and 3) is <= item_insert_fail_through_attempt. 0 = off. Nothing in the
-- business transaction writes this table; the test arms and clears it from outside.
CREATE TABLE {schema}.m05_vb_test_hooks (
    gateway text PRIMARY KEY,
    item_insert_fail_through_attempt integer NOT NULL DEFAULT 0
        CHECK (item_insert_fail_through_attempt BETWEEN 0 AND 100)
);

-- t220:step:integrity
CREATE FUNCTION {schema}.vb_response_immutable() RETURNS trigger
    LANGUAGE plpgsql SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
BEGIN
    IF OLD.response_json IS NOT NULL
       AND (NEW.response_json IS DISTINCT FROM OLD.response_json
            OR NEW.terminal_at IS DISTINCT FROM OLD.terminal_at
            OR NEW.state IS DISTINCT FROM OLD.state) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_RESPONSE_IMMUTABLE';
    END IF;
    RETURN NEW;
END;
$body$;
REVOKE ALL ON FUNCTION {schema}.vb_response_immutable() FROM PUBLIC;
CREATE TRIGGER m05_vb_operations_response_immutable
    BEFORE UPDATE ON {schema}.m05_vb_operations
    FOR EACH ROW EXECUTE FUNCTION {schema}.vb_response_immutable();
-- every item-inserting gateway calls this immediately before its item insert, inside its own
-- transaction: a raise rolls back the WHOLE business transaction (A1 atomicity)
CREATE FUNCTION {schema}.vb_item_fault(p_gateway text, p_attempt integer) RETURNS void
    LANGUAGE plpgsql SECURITY INVOKER
    SET search_path = pg_catalog, {schema}, pg_temp
    AS $body$
BEGIN
    IF EXISTS (SELECT 1 FROM {schema}.m05_vb_test_hooks h
               WHERE h.gateway = p_gateway
                 AND COALESCE(p_attempt, 1) <= h.item_insert_fail_through_attempt) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_ITEM_FAULT';
    END IF;
END;
$body$;
REVOKE ALL ON FUNCTION {schema}.vb_item_fault(text, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION {schema}.vb_item_fault(text, integer) TO haloflow_m05_owner;

-- t220:step:grants
REVOKE ALL ON {schema}.m05_vb_integrations, {schema}.m05_vb_lines,
    {schema}.m05_vb_clinic_bindings, {schema}.m05_vb_call_sessions, {schema}.m05_vb_offers,
    {schema}.m05_vb_operations, {schema}.m05_vb_late_observations, {schema}.m05_vb_items,
    {schema}.m05_vb_test_hooks FROM haloflow_runtime;
GRANT SELECT ON {schema}.m05_vb_integrations, {schema}.m05_vb_lines,
    {schema}.m05_vb_clinic_bindings, {schema}.m05_vb_test_hooks TO haloflow_m05_owner;
GRANT UPDATE ON {schema}.m05_vb_test_hooks TO haloflow_m05_owner;
GRANT SELECT, INSERT, UPDATE ON {schema}.m05_vb_call_sessions, {schema}.m05_vb_offers,
    {schema}.m05_vb_operations, {schema}.m05_vb_late_observations TO haloflow_m05_owner;
GRANT SELECT, INSERT ON {schema}.m05_vb_items TO haloflow_m05_owner;
""").replace("__STATUSES__", _in(SESSION_STATUSES)) \
    .replace("__SESSION_TERMINAL__", _in(SESSION_STATUSES[3:])) \
    .replace("__HANDOFF__", _in(HANDOFF_REASONS)) \
    .replace("__OP_STATES__", _in(OP_STATES)).replace("__OP_TERMINAL__", _in(OP_TERMINAL)) \
    .replace("__OBS_KINDS__", _in(OBS_KINDS)).replace("__EVIDENCE__", _in(EVIDENCE)) \
    .replace("__DISPOSITIONS__", _in(DISPOSITIONS)) \
    .replace("__ITEM_REASONS__", _in(ITEM_REASONS))

_SKELETON_BODY: Final = (
    "\nBEGIN\n"
    f"    RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = '{SKELETON_MESSAGE}';\n"
    "END;\n")

# --- CP2 gateway bodies (design claude_vb1-cp2-design + v1r1 delta; Codex ALIGN 74ddd8a8) -----
#
# Conventions shared by every CP2 body:
# - every VB1 relation and helper is `{schema}`-qualified (T30e static + dynamic shadows);
#   built-ins resolve through the pinned path (pg_catalog first); no dynamic SQL;
# - a command whose top-level keys differ from `vb_commands.COMMAND_KEYS` is refused P0001
#   VB_COMMAND_MALFORMED before anything is read (T30c's `{}` probe reaches the body);
# - REQUEST_PATH: credential (token hash valid at `now`) -> line known -> line in the
#   credential's set -> (session_open) body clinic -> session of the line's clinic. Each auth
#   refusal is a distinct P0002 message; foreign, unknown and malformed session ids are the one
#   scope refusal P0002 VB_NOT_FOUND. A refusal raises, so nothing persists;
# - the session row is locked FOR UPDATE first (lock order session -> op -> obs, v1r5 5.1);
# - every timestamp written is the command's `now` (deterministic; shadow equivalence);
# - the internal scope output (2.1) is never forwarded in a reply (the orchestrator filters).

_REQUEST_DECLARE: Final = r"""
DECLARE
    v_keys text[];
    v_now timestamptz;
    v_lines text[];
    v_line text;
    v_clinic text;
    v_txt text;
    v_sid uuid;
    v_s record;
    v_b record;
    v_result jsonb;
    v_kind text;
    v_reason text;
    v_digest text;
    v_n integer := 0;
    v_recorded boolean := false;
    v_verified boolean := false;
    v_created boolean := false;
"""

_WORKER_DECLARE: Final = r"""
DECLARE
    v_keys text[];
    v_now timestamptz;
    v_clinic text;
    v_txt text;
    v_sid uuid;
    v_s record;
    v_cb text;
    v_attempt integer;
    v_n integer := 0;
    v_processed boolean := false;
"""


def _keys_check(gateway: str) -> str:
    want = ", ".join(f"'{k}'" for k in sorted(COMMAND_KEYS[gateway]))
    return r"""
    IF pg_catalog.jsonb_typeof(p_command) IS DISTINCT FROM 'object' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
    SELECT pg_catalog.array_agg(k ORDER BY k) INTO v_keys
      FROM pg_catalog.jsonb_object_keys(p_command) AS k;
    IF v_keys IS DISTINCT FROM ARRAY[""" + want + r"""]::text[]
       OR (p_command ->> 'now') IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
    v_now := (p_command ->> 'now')::timestamptz;
"""


_AUTH: Final = r"""
    IF pg_catalog.jsonb_typeof(p_command -> 'auth') IS DISTINCT FROM 'object' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
    SELECT c.line_ids INTO v_lines FROM {schema}.m05_vb_integrations AS c
     WHERE c.token_sha256 = (p_command -> 'auth' ->> 'token_sha256')
       AND c.valid_from <= v_now AND (c.valid_until IS NULL OR v_now < c.valid_until);
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'VB_UNAUTHENTICATED';
    END IF;
    v_line := p_command -> 'auth' ->> 'line_id';
    SELECT l.clinic_id INTO v_clinic FROM {schema}.m05_vb_lines AS l WHERE l.line_id = v_line;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'VB_UNKNOWN_LINE';
    END IF;
    IF NOT (v_line = ANY (v_lines)) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'VB_LINE_NOT_PERMITTED';
    END IF;
"""

_UUID_RE: Final = "'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'"

_SESSION_ID: Final = r"""
    v_txt := p_command ->> 'session_id';
    IF v_txt IS NULL OR v_txt !~ """ + _UUID_RE + r""" THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'VB_NOT_FOUND';
    END IF;
    v_sid := v_txt::uuid;
"""

#: request path: the session of the authenticated line's clinic, locked
_LOCK_SESSION: Final = _SESSION_ID + r"""
    SELECT * INTO v_s FROM {schema}.m05_vb_call_sessions AS s
     WHERE s.session_id = v_sid AND s.clinic_id = v_clinic FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'VB_NOT_FOUND';
    END IF;
"""

#: 2.1 internal scope (additive output): never forwarded in a reply, never logged
_SCOPE: Final = r"""
    SELECT * INTO v_b FROM {schema}.m05_vb_clinic_bindings AS b WHERE b.clinic_id = v_s.clinic_id;
    v_result := pg_catalog.jsonb_build_object(
        'session_id', v_s.session_id::text, 'clinic_id', v_s.clinic_id, 'status', v_s.status,
        'patient_ref', v_s.patient_ref, 'active_op_id', v_s.active_op_id::text,
        'pending', pg_catalog.to_jsonb(ARRAY(
            SELECT r FROM pg_catalog.unnest(v_s.handoff_reasons) AS r
            EXCEPT SELECT d FROM pg_catalog.unnest(v_s.handoff_done) AS d ORDER BY 1)),
        'done', pg_catalog.to_jsonb(v_s.handoff_done),
        'binding', pg_catalog.jsonb_build_object('practice_id', v_b.practice_id,
                                                 'profile', v_b.profile) || v_b.binding,
        'rules', v_b.rules, 'callback_text', v_b.callback_text);
"""

#: H1 effect: add one reason (never erased, R9), on the locked session row
_ADD_REASON: Final = r"""
    UPDATE {schema}.m05_vb_call_sessions AS s
       SET handoff_reasons = CASE WHEN v_reason = ANY (s.handoff_reasons) THEN s.handoff_reasons
                                  ELSE pg_catalog.array_append(s.handoff_reasons, v_reason) END,
           last_activity_at = v_now
     WHERE s.session_id = v_s.session_id RETURNING * INTO v_s;
    v_recorded := true;
"""

_SESSION_OPEN_BODY: Final = "".join((_REQUEST_DECLARE, "BEGIN", _keys_check("m05_vb_session_open"),
                                     _AUTH, r"""
    IF (p_command ->> 'body_clinic_id') IS NOT NULL
       AND (p_command ->> 'body_clinic_id') IS DISTINCT FROM v_clinic THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'VB_CLINIC_MISMATCH';
    END IF;
    v_txt := p_command ->> 'provider_call_id';
    IF v_txt IS NULL OR pg_catalog.char_length(v_txt) NOT BETWEEN 1 AND 128 THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
    INSERT INTO {schema}.m05_vb_call_sessions AS s (session_id, clinic_id, provider_call_id,
        line_id, status, opened_at, last_activity_at)
    VALUES (pg_catalog.gen_random_uuid(), v_clinic, v_txt, v_line, 'OPEN', v_now, v_now)
    ON CONFLICT (clinic_id, provider_call_id) DO NOTHING
    RETURNING * INTO v_s;
    v_created := FOUND;
    IF NOT v_created THEN  -- the same call opened again: its existing session (idempotent)
        SELECT * INTO v_s FROM {schema}.m05_vb_call_sessions AS s
         WHERE s.clinic_id = v_clinic AND s.provider_call_id = v_txt FOR UPDATE;
    END IF;
""", _SCOPE, r"""
    RETURN v_result || pg_catalog.jsonb_build_object('created', v_created);
END;
"""))

#: verify_record result kinds (vb_commands amendment, CP2): LOOKUP (read-only scope check),
#: CANDIDATES (single candidate hint + verify digest, unverified), DOB_CHECK (SYNTHETIC VERIFIER
#: FIXTURE: digest equality, verifies the stored hint), the trusted internal VERIFIED, and the
#: five reason-committing kinds (H1 effect only: no item, no finalisation here).
_REASON_OF_KIND: Final = (("UNKNOWN_CALLER", "unknown_caller"), ("SHARED_PHONE", "shared_phone"),
                          ("VERIFY_FAILED", "verification_failed"),
                          ("VERIFY_DECLINED", "verification_declined"),
                          ("NEW_PATIENT", "new_patient"))
_HEX64_RE: Final = "'^[0-9a-f]{64}$'"

#: CP5 amendment L1 (design claude_vb1-cp5-design-v1r1 section 3, Codex ALIGN): the kind is read
#: from the COMMAND before the session select (session data cannot steer the prelude); LOOKUP
#: reads the session of the line's clinic WITHOUT a row lock (read-only, advisory; B1 rechecks
#: under its own lock). Every other kind keeps FOR UPDATE on the session row first.
_VERIFY_PRELUDE: Final = _SESSION_ID + r"""
    v_kind := CASE WHEN pg_catalog.jsonb_typeof(p_command -> 'result') = 'object'
                   THEN p_command -> 'result' ->> 'kind' END;
    IF v_kind = 'LOOKUP' THEN
        SELECT * INTO v_s FROM {schema}.m05_vb_call_sessions AS s
         WHERE s.session_id = v_sid AND s.clinic_id = v_clinic;
    ELSE
        SELECT * INTO v_s FROM {schema}.m05_vb_call_sessions AS s
         WHERE s.session_id = v_sid AND s.clinic_id = v_clinic FOR UPDATE;
    END IF;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'VB_NOT_FOUND';
    END IF;
"""

_VERIFY_RECORD_BODY: Final = "".join((_REQUEST_DECLARE, "BEGIN",
                                      _keys_check("m05_vb_verify_record"), _AUTH, _VERIFY_PRELUDE,
                                      r"""
    IF pg_catalog.jsonb_typeof(p_command -> 'result') IS DISTINCT FROM 'object' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
    v_kind := p_command -> 'result' ->> 'kind';
    v_reason := CASE v_kind """ + " ".join(f"WHEN '{k}' THEN '{r}'" for k, r in _REASON_OF_KIND)
                                      + r""" END;
    IF v_kind = 'LOOKUP' THEN
        NULL;  -- read-only, unlocked (L1): nothing is written (not even last_activity_at)
    ELSIF v_kind = 'CANDIDATES' THEN
        v_txt := p_command -> 'result' ->> 'patient_ref';
        v_digest := p_command -> 'result' ->> 'verify_digest';
        IF v_txt IS NULL OR pg_catalog.char_length(v_txt) NOT BETWEEN 1 AND 128
           OR (v_digest IS NOT NULL AND v_digest !~ """ + _HEX64_RE + r""") THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
        END IF;
        IF v_s.status = 'OPEN' THEN  -- an UNVERIFIED hint; never a verified identity
            UPDATE {schema}.m05_vb_call_sessions AS s
               SET patient_ref = v_txt, verify_digest = v_digest, last_activity_at = v_now
             WHERE s.session_id = v_s.session_id RETURNING * INTO v_s;
            v_recorded := true;
        END IF;
    ELSIF v_kind = 'DOB_CHECK' THEN
        v_digest := p_command -> 'result' ->> 'digest';
        IF v_digest IS NULL OR v_digest !~ """ + _HEX64_RE + r""" THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
        END IF;
        IF v_s.status = 'OPEN' THEN
            IF v_s.patient_ref IS NOT NULL AND v_s.verify_digest IS NOT NULL
               AND v_s.verify_digest = v_digest THEN
                UPDATE {schema}.m05_vb_call_sessions AS s
                   SET status = 'VERIFIED', verify_digest = NULL, last_activity_at = v_now
                 WHERE s.session_id = v_s.session_id RETURNING * INTO v_s;
                v_recorded := true;
                v_verified := true;
            ELSE
                v_reason := 'verification_failed';
""" + _ADD_REASON + r"""
            END IF;
        END IF;
    ELSIF v_kind = 'VERIFIED' THEN  -- trusted internal result (direct-gateway contract)
        v_txt := p_command -> 'result' ->> 'patient_ref';
        IF v_txt IS NULL OR pg_catalog.char_length(v_txt) NOT BETWEEN 1 AND 128 THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
        END IF;
        IF v_s.status = 'OPEN' THEN
            UPDATE {schema}.m05_vb_call_sessions AS s
               SET status = 'VERIFIED', patient_ref = v_txt, verify_digest = NULL,
                   last_activity_at = v_now
             WHERE s.session_id = v_s.session_id RETURNING * INTO v_s;
            v_recorded := true;
            v_verified := true;
        END IF;
    ELSIF v_reason IS NOT NULL THEN
        IF v_s.status = 'OPEN' THEN
""" + _ADD_REASON + r"""
        END IF;
    ELSE
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
""", _SCOPE, r"""
    RETURN v_result || pg_catalog.jsonb_build_object('result', v_kind, 'recorded', v_recorded,
                                                     'verified', v_verified);
END;
"""))

_HANDOFF_REQUEST_BODY: Final = "".join((_REQUEST_DECLARE, "BEGIN",
                                        _keys_check("m05_vb_handoff_request"), _AUTH,
                                        _LOCK_SESSION, r"""
    v_reason := p_command ->> 'reason';
    IF v_reason IS NULL OR NOT (v_reason = ANY (ARRAY[""" + _in(HANDOFF_REASONS) + r"""])) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
    -- H1 (v1r5 5.2: precondition ANY session state; R9; Codex CP2 F1): commit the reason only,
    -- in every state. The status, outcome and finalized_at are never touched here, so a
    -- terminal outcome (DECLINED, REFUSED, ABANDONED, ...) stays as it is; H2 / SW handoff
    -- create the deduplicated item and leave a terminal status unchanged.
""" + _ADD_REASON + r"""
""", _SCOPE, r"""
    RETURN v_result || pg_catalog.jsonb_build_object('recorded', v_recorded);
END;
"""))

_SESSION_END_BODY: Final = "".join((_REQUEST_DECLARE, "BEGIN", _keys_check("m05_vb_session_end"),
                                    _AUTH, _LOCK_SESSION, r"""
    v_kind := p_command ->> 'kind';
    IF v_kind IS NULL OR v_kind NOT IN ('done', 'declined', 'disconnect') THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
    -- E (v1r5 5.2): terminal no-op; BOOKING records the request for the finalizer; OPEN or
    -- VERIFIED with a pending reason is a no-op (H2 or SW handoff finalises); otherwise close.
    IF v_s.status = 'BOOKING' THEN
        UPDATE {schema}.m05_vb_call_sessions AS s
           SET end_requested = COALESCE(s.end_requested, v_kind),
               end_requested_at = COALESCE(s.end_requested_at, v_now), last_activity_at = v_now
         WHERE s.session_id = v_s.session_id RETURNING * INTO v_s;
        v_recorded := true;
    ELSIF v_s.status IN ('OPEN', 'VERIFIED') AND v_s.handoff_reasons <@ v_s.handoff_done THEN
        UPDATE {schema}.m05_vb_call_sessions AS s
           SET status = CASE WHEN v_kind = 'disconnect' THEN 'ABANDONED' ELSE 'DECLINED' END,
               outcome_mode = 'SIMULATED', finalized_at = v_now, last_activity_at = v_now
         WHERE s.session_id = v_s.session_id RETURNING * INTO v_s;
        v_recorded := true;
    END IF;
""", _SCOPE, r"""
    RETURN v_result || pg_catalog.jsonb_build_object('recorded', v_recorded);
END;
"""))


def _h2(gateway: str) -> str:
    """H2 on the locked session `v_s`: rechecked under the lock (pointer null, reasons
    pending); then the item seam, the deduplicated item inserts, the done reasons and the
    finalisation of OPEN / VERIFIED only, all in this one transaction (an item fault rolls all
    of it back and the committed marker stays)."""
    return r"""
    IF v_s.active_op_id IS NULL AND NOT (v_s.handoff_reasons <@ v_s.handoff_done) THEN
        SELECT b.callback_text INTO v_cb FROM {schema}.m05_vb_clinic_bindings AS b
         WHERE b.clinic_id = v_s.clinic_id;
        PERFORM {schema}.vb_item_fault('""" + gateway + r"""', v_attempt);
        INSERT INTO {schema}.m05_vb_items AS i (item_id, clinic_id, session_id, reason,
            discriminator, callback_text, created_at)
        SELECT pg_catalog.gen_random_uuid(), v_s.clinic_id, v_s.session_id, r, '', v_cb, v_now
          FROM pg_catalog.unnest(v_s.handoff_reasons) AS r
         WHERE NOT (r = ANY (v_s.handoff_done))
        ON CONFLICT (session_id, reason, discriminator) DO NOTHING;
        GET DIAGNOSTICS v_n = ROW_COUNT;
        UPDATE {schema}.m05_vb_call_sessions AS s
           SET handoff_done = s.handoff_reasons,
               status = CASE WHEN s.status IN ('OPEN', 'VERIFIED') THEN 'PENDING_STAFF'
                             ELSE s.status END,
               outcome_mode = CASE WHEN s.status IN ('OPEN', 'VERIFIED') THEN 'SIMULATED'
                                   ELSE s.outcome_mode END,
               finalized_at = CASE WHEN s.status IN ('OPEN', 'VERIFIED') THEN v_now
                                   ELSE s.finalized_at END
         WHERE s.session_id = v_s.session_id RETURNING * INTO v_s;
        v_processed := true;
    ELSE
        SELECT b.callback_text INTO v_cb FROM {schema}.m05_vb_clinic_bindings AS b
         WHERE b.clinic_id = v_s.clinic_id;
    END IF;
    RETURN pg_catalog.jsonb_build_object(
        'session_id', v_s.session_id::text, 'status', v_s.status, 'processed', v_processed,
        'items', v_n, 'active_op_id', v_s.active_op_id::text,
        'pending', pg_catalog.to_jsonb(ARRAY(
            SELECT r FROM pg_catalog.unnest(v_s.handoff_reasons) AS r
            EXCEPT SELECT d FROM pg_catalog.unnest(v_s.handoff_done) AS d ORDER BY 1)),
        'done', pg_catalog.to_jsonb(v_s.handoff_done), 'callback_text', v_cb);
END;
"""


_WORKER_HEAD: Final = r"""
    v_clinic := p_command ->> 'clinic_id';
    v_attempt := (p_command ->> 'attempt')::integer;
    IF v_clinic IS NULL OR (p_command ->> 'worker_id') IS NULL OR v_attempt IS NULL
       OR v_attempt < 1 THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
"""

_WORKER_LOCK: Final = _SESSION_ID + r"""
    SELECT * INTO v_s FROM {schema}.m05_vb_call_sessions AS s
     WHERE s.session_id = v_sid AND s.clinic_id = v_clinic FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'VB_NOT_FOUND';
    END IF;
"""

_HANDOFF_PROCESS_BODY: Final = "".join((_WORKER_DECLARE, "BEGIN",
                                        _keys_check("m05_vb_handoff_process"), _WORKER_HEAD,
                                        _WORKER_LOCK, _h2("m05_vb_handoff_process")))

_SWEEP_HANDOFF_BODY: Final = "".join((_WORKER_DECLARE, "BEGIN",
                                      _keys_check("m05_vb_sweep_handoff"), _WORKER_HEAD, r"""
    IF (p_command ->> 'session_id') IS NULL THEN
        -- null target: the next eligible candidate of THIS clinic only (R14)
        SELECT * INTO v_s FROM {schema}.m05_vb_call_sessions AS s
         WHERE s.clinic_id = v_clinic AND s.active_op_id IS NULL
           AND NOT (s.handoff_reasons <@ s.handoff_done)
         ORDER BY s.last_activity_at, s.session_id
         LIMIT 1 FOR UPDATE SKIP LOCKED;
        IF NOT FOUND THEN
            RETURN pg_catalog.jsonb_build_object('session_id', NULL, 'processed', false,
                                                 'items', 0);
        END IF;
    ELSE""", _WORKER_LOCK.replace("\n", "\n    "), r"""
    END IF;
""", _h2("m05_vb_sweep_handoff")))

# --- CP3 gateway bodies (design claude_vb1-cp3-design + Codex ALIGN b2b160b4 pins) -----------
#
# One R6 rule predicate (design section 4), written once and inlined into offer_mint and
# book_intent. It reads the CURRENT binding and rules (v_bind, v_r: read after the
# session lock, so a configuration change committed before that read is observed; see
# _READ_CONFIG) and the department's IANA zone from the binding. Every guard is a nested
# IF, so a missing, null, wrong-type or malformed rule key, malformed hours, an out-of-range limit
# or an unknown zone leaves v_ok false and can never raise or fall through three-valued logic.
# Lead time and horizon are fixed UTC durations (minutes; days x 86400 s), and the local reading
# uses AT TIME ZONE with the binding zone, so the connection TimeZone cannot change the result.
# Mirrored by `vb_booking.rule_allows` (the prefilter; this predicate is authoritative).

_CP3_DECLARE: Final = r"""
    v_bind jsonb;
    v_r jsonb;
    v_o jsonb;
    v_c jsonb;
    v_hours jsonb;
    v_rtz text;
    v_tz text;
    v_vt text;
    v_h text;
    v_cop text;
    v_ok boolean;
    v_start timestamptz;
    v_end timestamptz;
    v_ttl integer;
    v_off record;
    v_minted text[] := '{}';
    v_dropped integer := 0;
"""

_HHMM_RE: Final = "'^([01][0-9]|2[0-3]):[0-5][0-9]$'"
_UTC_Z_RE: Final = "'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$'"
_UTC_Z_FMT: Final = "'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"'"


def _str_array(path: str) -> str:
    return (f"NOT EXISTS (SELECT 1 FROM pg_catalog.jsonb_array_elements({path}) AS e "
            "WHERE pg_catalog.jsonb_typeof(e) <> 'string')")


def _rule_check(prov: str, dept: str, loc: str, start: str) -> str:
    """v_ok := the R6 predicate for one offer (explicitly true or false, never null)."""
    return r"""
    v_ok := false;
    IF pg_catalog.jsonb_typeof(v_bind -> 'departments' -> """ + dept + r""") = 'string'
       AND pg_catalog.jsonb_typeof(v_r -> 'eligible_providers') = 'array'
       AND pg_catalog.jsonb_typeof(v_r -> 'departments') = 'array'
       AND pg_catalog.jsonb_typeof(v_r -> 'locations') = 'array'
       AND pg_catalog.jsonb_typeof(v_r -> 'lead_time_minutes') = 'number'
       AND pg_catalog.jsonb_typeof(v_r -> 'horizon_days') = 'number'
       AND pg_catalog.jsonb_typeof(v_r -> 'open_hours') = 'object'
       AND pg_catalog.jsonb_typeof(v_r -> 'open_hours' -> """ + dept + r""") = 'array' THEN
        v_rtz := v_bind -> 'departments' ->> """ + dept + r""";
        v_hours := v_r -> 'open_hours' -> """ + dept + r""";
        IF pg_catalog.jsonb_array_length(v_hours) = 2
           AND pg_catalog.jsonb_typeof(v_hours -> 0) = 'string'
           AND pg_catalog.jsonb_typeof(v_hours -> 1) = 'string'
           AND (v_hours ->> 0) ~ """ + _HHMM_RE + r"""
           AND (v_hours ->> 1) ~ """ + _HHMM_RE + r"""
           AND (v_r ->> 'lead_time_minutes') ~ '^[0-9]{1,6}$'
           AND (v_r ->> 'horizon_days') ~ '^[0-9]{1,4}$'
           AND """ + _str_array("v_r -> 'eligible_providers'") + r"""
           AND """ + _str_array("v_r -> 'departments'") + r"""
           AND """ + _str_array("v_r -> 'locations'") + r"""
           AND EXISTS (SELECT 1 FROM pg_catalog.pg_timezone_names AS z WHERE z.name = v_rtz) THEN
            v_ok := COALESCE(
                (v_r -> 'eligible_providers') ? """ + prov + r"""
                AND (v_r -> 'departments') ? """ + dept + r"""
                AND (v_r -> 'locations') ? """ + loc + r"""
                AND """ + start + r""" >= v_now + pg_catalog.make_interval(
                        mins => (v_r ->> 'lead_time_minutes')::integer)
                AND """ + start + r""" <= v_now + pg_catalog.make_interval(
                        secs => (v_r ->> 'horizon_days')::integer * 86400)
                AND (""" + start + r""" AT TIME ZONE v_rtz)::time >= (v_hours ->> 0)::time
                AND (""" + start + r""" AT TIME ZONE v_rtz)::time < (v_hours ->> 1)::time,
                false);
        END IF;
    END IF;
"""


#: the current binding and rules (Codex CP3 pin: never a cached LOOKUP rules object). Read
#: point: this one statement, executed after the session row lock is granted; under READ
#: COMMITTED it sees every configuration change committed before it starts. The configuration
#: row is NOT locked (the owner role has SELECT only on it, by the frozen t220 grants), so a
#: change committing while this transaction runs is ordered after it and applies to the next call.
_READ_CONFIG: Final = r"""
    SELECT b.binding, b.rules INTO v_bind, v_r FROM {schema}.m05_vb_clinic_bindings AS b
     WHERE b.clinic_id = v_s.clinic_id;
"""

#: a UTC-second-Z instant from text: format, then a cast inside its own block (a malformed
#: date never raises out of the gateway), then the exact round trip (no coercion such as 24:00)
def _utc_z_parse(src: str, dest: str) -> str:
    return r"""
    """ + dest + r""" := NULL;
    IF """ + src + r""" ~ """ + _UTC_Z_RE + r""" THEN
        BEGIN
            """ + dest + r""" := (""" + src + r""")::timestamptz;
        EXCEPTION WHEN invalid_datetime_format OR datetime_field_overflow THEN
            """ + dest + r""" := NULL;
        END;
        IF """ + dest + r""" IS NOT NULL
           AND pg_catalog.to_char(""" + dest + r""" AT TIME ZONE 'UTC', """ + _UTC_Z_FMT + r""")
               IS DISTINCT FROM """ + src + r""" THEN
            """ + dest + r""" := NULL;
        END IF;
    END IF;
"""


_OFFER_KEYS: Final = ("department_id", "end_utc", "handle_sha256", "location_id", "provider_id",
                      "slot_ref", "start_utc", "time_zone")

_OFFER_MINT_BODY: Final = "".join((_REQUEST_DECLARE, _CP3_DECLARE, "BEGIN",
                                   _keys_check("m05_vb_offer_mint"), _AUTH, _LOCK_SESSION, r"""
    IF pg_catalog.jsonb_typeof(p_command -> 'offers') IS DISTINCT FROM 'array'
       OR pg_catalog.jsonb_typeof(p_command -> 'visit_type_id') IS DISTINCT FROM 'string' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
    -- the patient is the session's, never the command's; nothing is written on a refusal.
    -- CP5 amendment L2 (frozen T36, R18): a BOOKED_VERIFIED session is still a verified
    -- patient's session (R4 holds); its offers are inert, since B1 answers SESSION_CLOSED to
    -- any new client_op_id before it reads an offer
    IF v_s.status NOT IN ('VERIFIED', 'BOOKED_VERIFIED') OR v_s.patient_ref IS NULL THEN
        RETURN pg_catalog.jsonb_build_object('outcome', 'NOT_VERIFIED');
    END IF;
""", _READ_CONFIG, r"""
    v_vt := p_command ->> 'visit_type_id';
    IF pg_catalog.jsonb_typeof(v_bind -> 'visit_types' -> v_vt) IS DISTINCT FROM 'string' THEN
        RETURN pg_catalog.jsonb_build_object('outcome', 'VISIT_TYPE_UNBOUND');
    END IF;
    v_ttl := NULL;
    IF pg_catalog.jsonb_typeof(v_r -> 'offer_ttl_seconds') = 'number'
       AND (v_r ->> 'offer_ttl_seconds') ~ '^[0-9]{1,6}$' THEN
        v_ttl := (v_r ->> 'offer_ttl_seconds')::integer;
    END IF;
    FOR v_o IN SELECT e.value FROM pg_catalog.jsonb_array_elements(p_command -> 'offers')
                                   WITH ORDINALITY AS e (value, n) ORDER BY e.n LOOP
        v_ok := false;
        v_start := NULL;
        v_end := NULL;
        IF v_ttl IS NOT NULL AND v_ttl > 0 AND pg_catalog.jsonb_typeof(v_o) = 'object' THEN
            SELECT pg_catalog.array_agg(k ORDER BY k) INTO v_keys
              FROM pg_catalog.jsonb_object_keys(v_o) AS k;
            IF v_keys IS NOT DISTINCT FROM ARRAY[""" + _in(_OFFER_KEYS) + r"""]::text[]
               AND NOT EXISTS (SELECT 1 FROM pg_catalog.jsonb_each(v_o) AS f
                                WHERE pg_catalog.jsonb_typeof(f.value) <> 'string'
                                   OR pg_catalog.char_length(f.value #>> '{}')
                                      NOT BETWEEN 1 AND 256)
               AND (v_o ->> 'handle_sha256') ~ """ + _HEX64_RE + r"""
               AND (v_o ->> 'time_zone') IS NOT DISTINCT FROM
                   (v_bind -> 'departments' ->> (v_o ->> 'department_id')) THEN
""" + _utc_z_parse("(v_o ->> 'start_utc')", "v_start").replace("\n", "\n        ") + r"""
""" + _utc_z_parse("(v_o ->> 'end_utc')", "v_end").replace("\n", "\n        ") + r"""
                IF v_start IS NOT NULL AND v_end IS NOT NULL AND v_end > v_start THEN
""" + _rule_check("(v_o ->> 'provider_id')", "(v_o ->> 'department_id')",
                  "(v_o ->> 'location_id')", "v_start").replace("\n", "\n            ") + r"""
                END IF;
            END IF;
        END IF;
        IF v_ok THEN
            INSERT INTO {schema}.m05_vb_offers AS o (offer_id, clinic_id, session_id,
                handle_sha256, patient_ref, visit_type_id, provider_id, department_id,
                location_id, slot_ref, start_utc, end_utc, time_zone, expires_at, created_at)
            VALUES (pg_catalog.gen_random_uuid(), v_s.clinic_id, v_s.session_id,
                v_o ->> 'handle_sha256', v_s.patient_ref, v_vt, v_o ->> 'provider_id',
                v_o ->> 'department_id', v_o ->> 'location_id', v_o ->> 'slot_ref', v_start,
                v_end, v_o ->> 'time_zone', v_now + pg_catalog.make_interval(secs => v_ttl),
                v_now)
            ON CONFLICT (handle_sha256) DO NOTHING;
            IF FOUND THEN
                v_minted := pg_catalog.array_append(v_minted, v_o ->> 'handle_sha256');
            ELSE
                v_dropped := v_dropped + 1;
            END IF;
        ELSE
            v_dropped := v_dropped + 1;
        END IF;
    END LOOP;
""", _SCOPE, r"""
    RETURN v_result || pg_catalog.jsonb_build_object(
        'outcome', 'MINTED', 'minted', pg_catalog.to_jsonb(v_minted), 'dropped', v_dropped);
END;
"""))

# --- CP4 (design claude_vb1-cp4-design-v1r1, Codex ALIGN 876985d6) -----------------------------
#
# The frozen T30a pins the VB1 function set to the gateways plus two helpers, so the canonical
# response encoder is NOT a SQL function: `_json_str_sql` generates one inlined expression.
# Every function reference in it is pg_catalog-qualified (T30e). It reproduces Python's
# json.dumps(s, ensure_ascii=True) for every string PostgreSQL text can hold: the short escapes,
# \u00XX for the other C0 controls, \uXXXX (lowercase) for U+007F..U+FFFF (DEL included, as
# ensure_ascii escapes everything outside 0x20..0x7E), a surrogate pair above U+FFFF; the empty
# string is two quotes and SQL NULL stays NULL. NUL and lone surrogates cannot be stored in
# PostgreSQL text and are refused earlier (jsonb input), never encoded.

_SESSION_TERMINAL_SQL: Final = _in(SESSION_STATUSES[3:])
_OP_TERMINAL_SQL: Final = _in(OP_TERMINAL)


def _sql_lit(text: str) -> str:
    """A standard-conforming SQL string literal of constant text (build time only)."""
    return "'" + text.replace("'", "''") + "'"


def _json_str_sql(expr: str) -> str:
    """SQL expression: the canonical JSON string encoding of the text expression `expr`
    (evaluated per character; `expr` must be side-effect free)."""
    code = "pg_catalog.ascii(vb_ch.c)"
    return (
        "(CASE WHEN (" + expr + ") IS NULL THEN NULL ELSE '\"' || COALESCE((SELECT "
        "pg_catalog.string_agg(CASE"
        " WHEN vb_ch.c = '\"' THEN '\\\"'"
        " WHEN vb_ch.c = '\\' THEN '\\\\'"
        " WHEN vb_ch.c = pg_catalog.chr(8) THEN '\\b'"
        " WHEN vb_ch.c = pg_catalog.chr(12) THEN '\\f'"
        " WHEN vb_ch.c = pg_catalog.chr(10) THEN '\\n'"
        " WHEN vb_ch.c = pg_catalog.chr(13) THEN '\\r'"
        " WHEN vb_ch.c = pg_catalog.chr(9) THEN '\\t'"
        f" WHEN {code} < 32 OR {code} BETWEEN 127 AND 65535"
        f" THEN '\\u' || pg_catalog.lpad(pg_catalog.to_hex({code}), 4, '0')"
        f" WHEN {code} > 65535 THEN '\\u' || pg_catalog.to_hex(55296 + ({code} - 65536) / 1024)"
        f" || '\\u' || pg_catalog.to_hex(56320 + pg_catalog.mod({code} - 65536, 1024))"
        " ELSE vb_ch.c END, '' ORDER BY vb_g.i)"
        " FROM pg_catalog.generate_series(1, pg_catalog.char_length(" + expr + ")) AS vb_g (i)"
        " CROSS JOIN LATERAL (SELECT pg_catalog.substr(" + expr + ", vb_g.i, 1) AS c) AS vb_ch),"
        " '') || '\"' END)")


_CB_HEAD, _CB_TAIL = vb_text.CALLBACK_SENTENCE.split("{callback}")


def _response_sql(not_booked: str = vb_text.NOT_BOOKED_TEXT) -> str:
    """v1r6 A2 F-fail response text, built in the terminalizing transaction from v_rkind,
    v_retry, v_status, v_cbout (callback, NULL unless an item committed) and the operation
    row v_op; keys in the fixed order; never a jsonb round trip. CP5: F-unres passes its own
    not-booked sentence (the B2 body is generated byte-identically with the default)."""
    text = (
        "CASE WHEN v_retry THEN CASE v_rkind WHEN 'OP_CONFLICT' THEN "
        + _sql_lit(vb_text.CONFLICT_RETRY_TEXT) + " ELSE " + _sql_lit(vb_text.REJECTED_RETRY_TEXT)
        + " END WHEN v_status = 'PENDING_STAFF' THEN " + _sql_lit(not_booked + " ")
        + " || CASE WHEN v_cbout IS NULL THEN " + _sql_lit(vb_text.NO_TIME_SENTENCE) + " ELSE "
        + _sql_lit(_CB_HEAD) + " || v_cbout || " + _sql_lit(_CB_TAIL) + " END ELSE "
        + _sql_lit(not_booked) + " END")
    return (
        r"""
        v_txt := """ + text + r""";
        v_resp := '{"v":"vb1-r1","kind":' || """ + _json_str_sql("v_rkind") + r"""
            || ',"op_id":' || """ + _json_str_sql("v_op.op_id::text") + r"""
            || ',"client_op_id":' || """ + _json_str_sql("v_op.client_op_id") + r"""
            || ',"retryable":' || CASE WHEN v_retry THEN 'true' ELSE 'false' END
            || ',"session_after":' || """ + _json_str_sql("v_status") + r"""
            || ',"callback":' || COALESCE(""" + _json_str_sql("v_cbout") + r""", 'null')
            || ',"text":' || """ + _json_str_sql("v_txt") + r""" || '}';
""")


_CP4_DECLARE: Final = r"""
    v_op record;
    v_opid uuid;
    v_ref text;
    v_u1 text;
    v_u2 text;
    v_worker text;
    v_nkind text;
    v_appt text;
    v_rkind text;
    v_status text;
    v_retry boolean;
    v_pending boolean;
    v_branch text;
    v_cbout text;
    v_resp text;
    v_fail integer;
"""

#: R8 replay (before every new-attempt guard, the offer and the rules; write-free). The digest
#: is recomputed from the submitted canonical text: a different payload, or a command whose
#: digest does not match its own canonical text, is CHANGED_PAYLOAD.
_R8_REPLAY: Final = r"""
    SELECT * INTO v_op FROM {schema}.m05_vb_operations AS o
     WHERE o.session_id = v_s.session_id AND o.client_op_id = v_cop;
    IF FOUND THEN
        v_digest := pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(v_txt, 'UTF8')),
                                      'hex');
        IF v_op.digest IS DISTINCT FROM v_digest
           OR (p_command ->> 'digest') IS DISTINCT FROM v_digest THEN
            RETURN pg_catalog.jsonb_build_object('outcome', 'CHANGED_PAYLOAD');
        ELSIF v_op.state IN (""" + _OP_TERMINAL_SQL + r""") THEN
            RETURN pg_catalog.jsonb_build_object('outcome', 'REPLAY', 'op_id', v_op.op_id::text,
                                                 'response_json', v_op.response_json);
        END IF;
        RETURN pg_catalog.jsonb_build_object('outcome', 'IN_FLIGHT', 'op_id', v_op.op_id::text);
    END IF;
    -- B1 new-attempt guards (v1r5 5.2 B1, R18; v1r6 A2: SESSION_CLOSED only when terminal)
    IF v_s.status IN (""" + _SESSION_TERMINAL_SQL + r""") THEN
        RETURN pg_catalog.jsonb_build_object('outcome', 'SESSION_CLOSED');
    ELSIF v_s.active_op_id IS NOT NULL OR v_s.status = 'BOOKING' THEN
        RETURN pg_catalog.jsonb_build_object('outcome', 'BOOKING_IN_PROGRESS');
    ELSIF v_s.status = 'OPEN' THEN
        RETURN pg_catalog.jsonb_build_object('outcome', 'NOT_VERIFIED');
    ELSIF v_s.status <> 'VERIFIED' THEN
        RETURN pg_catalog.jsonb_build_object('outcome', 'INVALID_STATE');
    ELSIF NOT (v_s.handoff_reasons <@ v_s.handoff_done) THEN
        RETURN pg_catalog.jsonb_build_object('outcome', 'HANDOFF_PENDING');
    ELSIF v_s.end_requested IS NOT NULL OR v_s.patient_ref IS NULL THEN
        -- unreachable through the gateways (design 3.4): an owner-built state, refused
        RETURN pg_catalog.jsonb_build_object('outcome', 'INVALID_STATE');
    END IF;
"""

#: the B1 claim (v1r5 5.2): op INTENT leased to the caller, offer consumed, session BOOKING with
#: both pointers. op_ref: 128 random bits as 32 lowercase hex, from two v4 UUIDs (the 30 fully
#: random nibbles of the first, skipping its version and variant nibbles, and two of the second)
_B1_CLAIM: Final = r"""
    v_worker := p_command ->> 'worker_id';
    IF pg_catalog.char_length(v_worker) NOT BETWEEN 1 AND 128 THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
    v_opid := pg_catalog.gen_random_uuid();
    v_u1 := pg_catalog.replace(pg_catalog.gen_random_uuid()::text, '-', '');
    v_u2 := pg_catalog.replace(pg_catalog.gen_random_uuid()::text, '-', '');
    v_ref := pg_catalog.substr(v_u1, 1, 12) || pg_catalog.substr(v_u1, 14, 3)
             || pg_catalog.substr(v_u1, 18, 15) || pg_catalog.substr(v_u2, 1, 2);
    INSERT INTO {schema}.m05_vb_operations AS o (op_id, clinic_id, session_id, client_op_id,
        offer_id, state, origin_worker, lease_owner, lease_until, canonical, digest, op_ref,
        created_at)
    VALUES (v_opid, v_s.clinic_id, v_s.session_id, v_cop, v_off.offer_id, 'INTENT', v_worker,
        v_worker, v_now + pg_catalog.make_interval(secs => 30), v_txt, p_command ->> 'digest',
        v_ref, v_now);
    UPDATE {schema}.m05_vb_offers AS o SET consumed_by_op = v_opid
     WHERE o.offer_id = v_off.offer_id;
    UPDATE {schema}.m05_vb_call_sessions AS s
       SET status = 'BOOKING', active_op_id = v_opid, last_op_id = v_opid, last_activity_at = v_now
     WHERE s.session_id = v_s.session_id;
    RETURN pg_catalog.jsonb_build_object('outcome', 'CLAIMED', 'op_id', v_opid::text,
                                         'op_ref', v_ref);
"""

#: the 13 canonical elements (v1r5 3.2) as text, 1-based in the comments, 0-based in jsonb
_BOOK_INTENT_BODY: Final = "".join((_REQUEST_DECLARE, _CP3_DECLARE, _CP4_DECLARE, "BEGIN",
                                    _keys_check("m05_vb_book_intent"), _AUTH, _LOCK_SESSION, r"""
    IF pg_catalog.jsonb_typeof(p_command -> 'client_op_id') IS DISTINCT FROM 'string'
       OR pg_catalog.jsonb_typeof(p_command -> 'handle_sha256') IS DISTINCT FROM 'string'
       OR pg_catalog.jsonb_typeof(p_command -> 'canonical') IS DISTINCT FROM 'string'
       OR pg_catalog.jsonb_typeof(p_command -> 'digest') IS DISTINCT FROM 'string'
       OR pg_catalog.jsonb_typeof(p_command -> 'worker_id') IS DISTINCT FROM 'string'
       OR pg_catalog.char_length(p_command ->> 'client_op_id') NOT BETWEEN 1 AND 128 THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
    v_cop := p_command ->> 'client_op_id';
    v_h := p_command ->> 'handle_sha256';
    v_txt := p_command ->> 'canonical';
""", _R8_REPLAY, _READ_CONFIG, r"""
    -- R6 offer checks: any failure is OFFER_INVALID, returned (not raised), nothing written
    v_ok := false;
    v_c := NULL;
    BEGIN
        v_c := v_txt::jsonb;
    EXCEPTION WHEN invalid_text_representation OR untranslatable_character THEN
        v_c := NULL;
    END;
    -- nested: the element functions run only on an array (no evaluation-order assumption)
    IF pg_catalog.jsonb_typeof(v_c) IS DISTINCT FROM 'array' THEN
        v_c := NULL;
    ELSIF pg_catalog.jsonb_array_length(v_c) <> 13
          OR EXISTS (SELECT 1 FROM pg_catalog.jsonb_array_elements(v_c) AS e
                      WHERE pg_catalog.jsonb_typeof(e) <> 'string') THEN
        v_c := NULL;
    END IF;
    IF v_c IS NOT NULL
       AND (p_command ->> 'digest') = pg_catalog.encode(
               pg_catalog.sha256(pg_catalog.convert_to(v_txt, 'UTF8')), 'hex')
       AND (v_c ->> 0) = '""" + "vb1-c1" + r"""'
       AND (v_c ->> 1) IS NOT DISTINCT FROM v_s.clinic_id
       AND (v_c ->> 2) IS NOT DISTINCT FROM v_s.session_id::text
       AND (v_c ->> 3) IS NOT DISTINCT FROM v_cop
       AND (v_c ->> 4) IS NOT DISTINCT FROM v_h
       AND (v_c ->> 5) IS NOT DISTINCT FROM v_s.patient_ref THEN
        SELECT * INTO v_off FROM {schema}.m05_vb_offers AS o
         WHERE o.handle_sha256 = v_h AND o.session_id = v_s.session_id
           AND o.clinic_id = v_s.clinic_id FOR UPDATE;
        IF FOUND AND v_off.expires_at > v_now AND v_off.consumed_by_op IS NULL
           AND v_off.patient_ref IS NOT DISTINCT FROM v_s.patient_ref
           AND (v_c ->> 6) IS NOT DISTINCT FROM v_off.visit_type_id
           AND (v_c ->> 7) IS NOT DISTINCT FROM v_off.provider_id
           AND (v_c ->> 8) IS NOT DISTINCT FROM v_off.department_id
           AND (v_c ->> 9) IS NOT DISTINCT FROM v_off.location_id
           AND (v_c ->> 10) IS NOT DISTINCT FROM v_off.slot_ref
           AND (v_c ->> 11) IS NOT DISTINCT FROM pg_catalog.to_char(
                   v_off.start_utc AT TIME ZONE 'UTC', """ + _UTC_Z_FMT + r""")
           AND (v_c ->> 12) IS NOT DISTINCT FROM pg_catalog.to_char(
                   v_off.end_utc AT TIME ZONE 'UTC', """ + _UTC_Z_FMT + r""")
           -- the binding still binds the visit type and the department, in the offer's zone
           AND pg_catalog.jsonb_typeof(v_bind -> 'visit_types' -> v_off.visit_type_id) = 'string'
           AND (v_bind -> 'departments' ->> v_off.department_id)
               IS NOT DISTINCT FROM v_off.time_zone THEN
            v_ok := true;
        END IF;
    END IF;
    IF NOT v_ok THEN
        RETURN pg_catalog.jsonb_build_object('outcome', 'OFFER_INVALID');
    END IF;
    -- then the current rules (one predicate with offer_mint): RULE_FAILED, nothing written
""" + _rule_check("v_off.provider_id", "v_off.department_id", "v_off.location_id",
                  "v_off.start_utc") + r"""
    IF NOT v_ok THEN
        RETURN pg_catalog.jsonb_build_object('outcome', 'RULE_FAILED');
    END IF;
    -- every R6 check passed: the B1 claim
""", _B1_CLAIM, r"""
END;
"""))

#: worker path (L, B2): the operation of the caller's clinic, then the session row locked
#: first and the operation row second (lock order session -> op, v1r5 5.1)
_OP_SCOPE: Final = r"""
    v_clinic := p_command ->> 'clinic_id';
    v_worker := p_command ->> 'worker_id';
    IF v_clinic IS NULL OR v_worker IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
    v_txt := p_command ->> 'op_id';
    IF v_txt IS NULL OR v_txt !~ """ + _UUID_RE + r""" THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'VB_NOT_FOUND';
    END IF;
    v_opid := v_txt::uuid;
    SELECT o.session_id INTO v_sid FROM {schema}.m05_vb_operations AS o
     WHERE o.op_id = v_opid AND o.clinic_id = v_clinic;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'VB_NOT_FOUND';
    END IF;
    SELECT * INTO v_s FROM {schema}.m05_vb_call_sessions AS s
     WHERE s.session_id = v_sid AND s.clinic_id = v_clinic FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'VB_NOT_FOUND';
    END IF;
    SELECT * INTO v_op FROM {schema}.m05_vb_operations AS o
     WHERE o.op_id = v_opid AND o.session_id = v_s.session_id FOR UPDATE;
"""

_STALE_RAISE: Final = (
    "RAISE EXCEPTION USING ERRCODE = 'P0003', MESSAGE = 'VB_STALE_LEASE';")

#: L (v1r5 5.2, strengthened per design 4 / Codex Q4): op non-terminal, owned by the caller,
#: lease set and not passed (equality renews); renew +30 s from the command's now
_LEASE_CHECK_BODY: Final = "".join((_WORKER_DECLARE, _CP4_DECLARE, "BEGIN",
                                    _keys_check("m05_vb_lease_check"), _OP_SCOPE, r"""
    IF v_op.state NOT IN ('INTENT', 'WRITTEN', 'UNKNOWN')
       OR v_op.lease_owner IS DISTINCT FROM v_worker
       OR v_op.lease_until IS NULL OR v_op.lease_until < v_now THEN
        """ + _STALE_RAISE + r"""
    END IF;
    UPDATE {schema}.m05_vb_operations AS o
       SET lease_until = v_now + pg_catalog.make_interval(secs => 30)
     WHERE o.op_id = v_op.op_id RETURNING * INTO v_op;
    RETURN pg_catalog.jsonb_build_object('outcome', 'RENEWED', 'op_id', v_op.op_id::text,
        'lease_until', pg_catalog.to_char(v_op.lease_until AT TIME ZONE 'UTC',
                                          'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'));
END;
"""))

#: B2 (v1r5 5.2 + v1r6 A1/A2): owner and state checked under the lock; BOOKED -> WRITTEN,
#: UNKNOWN -> UNKNOWN, CONFLICT / REJECTED -> F-fail in this one transaction with its first
#: matching branch, items, the stored canonical response and terminal_at. An item fault (seam)
#: rolls all of it back; the worker retries in place with the same result.
_BOOK_RECORD_BODY: Final = "".join((_WORKER_DECLARE, _CP4_DECLARE, "BEGIN",
                                    _keys_check("m05_vb_book_record"), _WORKER_HEAD, r"""
    IF pg_catalog.jsonb_typeof(p_command -> 'normalised') IS DISTINCT FROM 'object' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
    SELECT pg_catalog.array_agg(k ORDER BY k) INTO v_keys
      FROM pg_catalog.jsonb_object_keys(p_command -> 'normalised') AS k;
    v_nkind := p_command -> 'normalised' ->> 'kind';
    v_appt := p_command -> 'normalised' ->> 'appointment_ref';
    IF v_keys IS DISTINCT FROM ARRAY['appointment_ref', 'kind']::text[]
       OR v_nkind IS NULL OR v_nkind NOT IN ('BOOKED', 'CONFLICT', 'REJECTED', 'UNKNOWN')
       OR (v_nkind = 'BOOKED' AND (pg_catalog.jsonb_typeof(p_command -> 'normalised'
                                       -> 'appointment_ref') IS DISTINCT FROM 'string'
                                   OR pg_catalog.char_length(v_appt) NOT BETWEEN 1 AND 256))
       OR (v_nkind <> 'BOOKED' AND v_appt IS NOT NULL) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
""", _OP_SCOPE, r"""
    IF v_op.lease_owner IS DISTINCT FROM v_worker OR v_op.state NOT IN ('INTENT', 'UNKNOWN') THEN
        """ + _STALE_RAISE + r"""
    END IF;
    IF v_nkind = 'BOOKED' THEN
        UPDATE {schema}.m05_vb_operations AS o SET state = 'WRITTEN', appointment_ref = v_appt
         WHERE o.op_id = v_op.op_id;
        RETURN pg_catalog.jsonb_build_object('outcome', 'WRITTEN', 'op_id', v_op.op_id::text);
    ELSIF v_nkind = 'UNKNOWN' THEN
        UPDATE {schema}.m05_vb_operations AS o SET state = 'UNKNOWN' WHERE o.op_id = v_op.op_id;
        RETURN pg_catalog.jsonb_build_object('outcome', 'UNKNOWN', 'op_id', v_op.op_id::text);
    END IF;
    -- F-fail (v1r5 5.2): the first matching branch
    v_fail := v_s.failures + 1;
    v_pending := NOT (v_s.handoff_reasons <@ v_s.handoff_done);
    v_rkind := CASE v_nkind WHEN 'CONFLICT' THEN 'OP_CONFLICT' ELSE 'OP_REJECTED' END;
    v_retry := false;
    v_cbout := NULL;
    IF v_pending THEN
        v_branch := 'i';
        v_status := 'PENDING_STAFF';
    ELSIF v_s.end_requested IS NOT NULL THEN
        v_branch := 'ii';
        v_status := CASE WHEN v_s.end_requested = 'disconnect' THEN 'ABANDONED' ELSE 'DECLINED' END;
    ELSIF v_fail >= 3 THEN
        v_branch := 'iii';
        v_status := 'PENDING_STAFF';
    ELSE
        v_branch := 'iv';
        v_status := 'VERIFIED';
        v_retry := true;
    END IF;
    IF v_branch IN ('i', 'iii') THEN
        SELECT b.callback_text INTO v_cb FROM {schema}.m05_vb_clinic_bindings AS b
         WHERE b.clinic_id = v_s.clinic_id;
        PERFORM {schema}.vb_item_fault('m05_vb_book_record', v_attempt);
        IF v_branch = 'i' THEN
            INSERT INTO {schema}.m05_vb_items AS i (item_id, clinic_id, session_id, reason,
                discriminator, callback_text, created_at)
            SELECT pg_catalog.gen_random_uuid(), v_s.clinic_id, v_s.session_id, r, '', v_cb, v_now
              FROM pg_catalog.unnest(v_s.handoff_reasons) AS r
             WHERE NOT (r = ANY (v_s.handoff_done))
            ON CONFLICT (session_id, reason, discriminator) DO NOTHING;
        ELSE
            INSERT INTO {schema}.m05_vb_items AS i (item_id, clinic_id, session_id, reason,
                discriminator, op_id, callback_text, created_at)
            VALUES (pg_catalog.gen_random_uuid(), v_s.clinic_id, v_s.session_id, 'retry_limit',
                '', v_op.op_id, v_cb, v_now)
            ON CONFLICT (session_id, reason, discriminator) DO NOTHING;
        END IF;
        v_cbout := v_cb;
    END IF;
""", _response_sql(), r"""
    UPDATE {schema}.m05_vb_operations AS o
       SET state = 'FAILED', response_json = v_resp, terminal_at = v_now
     WHERE o.op_id = v_op.op_id RETURNING o.response_json INTO v_resp;
    UPDATE {schema}.m05_vb_call_sessions AS s
       SET status = v_status, failures = v_fail, active_op_id = NULL,
           handoff_done = CASE WHEN v_branch = 'i' THEN s.handoff_reasons ELSE s.handoff_done END,
           outcome_mode = CASE WHEN v_status = 'VERIFIED' THEN s.outcome_mode
                               ELSE 'SIMULATED' END,
           finalized_at = CASE WHEN v_status = 'VERIFIED' THEN s.finalized_at ELSE v_now END,
           last_activity_at = v_now
     WHERE s.session_id = v_s.session_id;
    RETURN pg_catalog.jsonb_build_object('outcome', 'FAILED', 'op_id', v_op.op_id::text,
                                         'session_after', v_status, 'response_json', v_resp);
END;
"""))

# --- CP5 (design claude_vb1-cp5-design-v1r1 sections 7-9 + v1r2, Codex ALIGN) ------------------
#
# F-ok and F-unres lock the session row, then the operation row (_OP_SCOPE), check the owner and
# state under the lock (P0003 VB_STALE_LEASE), and terminalize in ONE transaction: items, the
# stored canonical response (fixed key order, inlined encoder) and terminal_at; the response is
# returned verbatim from RETURNING. The item seam runs before the inserts (F-ok: only when it
# inserts items). Neither changes `failures`; F-ok keeps end_requested.

_CP5_DECLARE: Final = r"""
    v_rb jsonb;
    v_t timestamptz;
    v_z text;
    v_local timestamp;
    v_secs integer;
    v_sl text;
    v_cause text;
"""

#: the five unchanged readback command keys (vb_commands), sorted as jsonb_object_keys aggregates
_READBACK_KEYS: Final = tuple(sorted(("appointment_ref", "start_utc", "time_zone",
                                      "provider_display", "location_display")))
_UNRESOLVED_CAUSES: Final = ("write_unconfirmed_readback", "write_unconfirmed_none_found",
                             "write_unconfirmed_ambiguous")

#: the pending-reason items of the locked session v_s (callback_text copied), deduplicated
_PENDING_ITEMS: Final = r"""
        INSERT INTO {schema}.m05_vb_items AS i (item_id, clinic_id, session_id, reason,
            discriminator, callback_text, created_at)
        SELECT pg_catalog.gen_random_uuid(), v_s.clinic_id, v_s.session_id, r, '', v_cb, v_now
          FROM pg_catalog.unnest(v_s.handoff_reasons) AS r
         WHERE NOT (r = ANY (v_s.handoff_done))
        ON CONFLICT (session_id, reason, discriminator) DO NOTHING;
"""


def _format_sql(template: str, exprs: dict[str, str]) -> str:
    """SQL text expression of a `str.format` template whose fields are SQL text expressions;
    the constant parts become literals at build time."""
    parts = re.split(r"\{(\w+)\}", template)
    out = [_sql_lit(p) if i % 2 == 0 else exprs[p] for i, p in enumerate(parts)]
    return " || ".join(x for x in out if x != "''")


_BCB_HEAD, _BCB_TAIL = vb_text.BOOKED_CALLBACK_SENTENCE.split("{callback}")
#: v1r6 A2 OP_BOOKED text from the read-back values and the local wall time v_local
_BOOKED_TEXT_SQL: Final = _format_sql(vb_text.BOOKED_SENTENCE, {
    "provider": "(v_rb ->> 'provider_display')", "location": "(v_rb ->> 'location_display')",
    "day": "pg_catalog.to_char(v_local, 'FMDay FMMonth FMDD')",
    "time": "pg_catalog.to_char(v_local, 'HH24:MI')"})

_FINALIZE_OK_BODY: Final = "".join((_WORKER_DECLARE, _CP4_DECLARE, _CP5_DECLARE, "BEGIN",
                                    _keys_check("m05_vb_book_finalize_ok"), _WORKER_HEAD, r"""
    v_rb := p_command -> 'readback';
    IF pg_catalog.jsonb_typeof(v_rb) IS DISTINCT FROM 'object' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
    SELECT pg_catalog.array_agg(k ORDER BY k) INTO v_keys
      FROM pg_catalog.jsonb_object_keys(v_rb) AS k;
    IF v_keys IS DISTINCT FROM ARRAY[""" + _in(_READBACK_KEYS) + r"""]::text[]
       OR EXISTS (SELECT 1 FROM pg_catalog.jsonb_each(v_rb) AS e
                   WHERE pg_catalog.jsonb_typeof(e.value) <> 'string'
                      OR (e.value #>> '{}') = '') THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
""" + _utc_z_parse("(v_rb ->> 'start_utc')", "v_t") + r"""
    v_z := v_rb ->> 'time_zone';
    IF v_t IS NULL OR NOT EXISTS (SELECT 1 FROM pg_catalog.pg_timezone_names AS z
                                   WHERE z.name = v_z) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
""", _OP_SCOPE, r"""
    IF v_op.lease_owner IS DISTINCT FROM v_worker OR v_op.state IS DISTINCT FROM 'WRITTEN' THEN
        """ + _STALE_RAISE + r"""
    END IF;
    -- the read-back must be the record of the stored reference (design 5, wrong returned ref)
    IF (v_rb ->> 'appointment_ref') IS DISTINCT FROM v_op.appointment_ref THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
    -- start_local (design 8): the wall time of THIS instant in the zone, and the instant's own
    -- offset (local minus UTC of the same instant); independent of the connection TimeZone
    v_local := v_t AT TIME ZONE v_z;
    v_secs := pg_catalog.date_part('epoch', v_local - (v_t AT TIME ZONE 'UTC'))::integer;
    IF pg_catalog.mod(v_secs, 60) <> 0 THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
    v_sl := pg_catalog.to_char(v_local, 'YYYY-MM-DD"T"HH24:MI:SS')
        || CASE WHEN v_secs >= 0 THEN '+' ELSE '-' END
        || pg_catalog.lpad((pg_catalog.abs(v_secs) / 3600)::text, 2, '0') || ':'
        || pg_catalog.lpad((pg_catalog.mod(pg_catalog.abs(v_secs), 3600) / 60)::text, 2, '0');
    v_pending := NOT (v_s.handoff_reasons <@ v_s.handoff_done);
    v_cbout := NULL;
    IF v_pending THEN
        SELECT b.callback_text INTO v_cb FROM {schema}.m05_vb_clinic_bindings AS b
         WHERE b.clinic_id = v_s.clinic_id;
        PERFORM {schema}.vb_item_fault('m05_vb_book_finalize_ok', v_attempt);
""" + _PENDING_ITEMS + r"""
        GET DIAGNOSTICS v_n = ROW_COUNT;
        IF v_n > 0 THEN
            v_cbout := v_cb;  -- a callback only when this transaction inserted an item
        END IF;
    END IF;
    v_txt := """ + _BOOKED_TEXT_SQL + r"""
        || CASE WHEN v_cbout IS NULL THEN '' ELSE ' ' || """ + _sql_lit(_BCB_HEAD)
    + r""" || v_cbout || """ + _sql_lit(_BCB_TAIL) + r""" END;
    v_resp := '{"v":"vb1-r1","kind":"OP_BOOKED","op_id":' || """ + _json_str_sql("v_op.op_id::text")
    + r"""
        || ',"client_op_id":' || """ + _json_str_sql("v_op.client_op_id") + r"""
        || ',"retryable":false,"session_after":"BOOKED_VERIFIED","callback":'
        || COALESCE(""" + _json_str_sql("v_cbout") + r""", 'null')
        || ',"text":' || """ + _json_str_sql("v_txt") + r"""
        || ',"confirmation":{"appointment_ref":' || """
    + _json_str_sql("(v_rb ->> 'appointment_ref')") + r"""
        || ',"start_local":' || """ + _json_str_sql("v_sl") + r"""
        || ',"time_zone":' || """ + _json_str_sql("v_z") + r"""
        || ',"provider_display":' || """ + _json_str_sql("(v_rb ->> 'provider_display')") + r"""
        || ',"location_display":' || """ + _json_str_sql("(v_rb ->> 'location_display')")
    + r""" || '}}';
    UPDATE {schema}.m05_vb_operations AS o
       SET state = 'VERIFIED', response_json = v_resp, terminal_at = v_now
     WHERE o.op_id = v_op.op_id RETURNING o.response_json INTO v_resp;
    UPDATE {schema}.m05_vb_call_sessions AS s
       SET status = 'BOOKED_VERIFIED', active_op_id = NULL,
           handoff_done = CASE WHEN v_pending THEN s.handoff_reasons ELSE s.handoff_done END,
           outcome_mode = 'SIMULATED', finalized_at = v_now, last_activity_at = v_now
     WHERE s.session_id = v_s.session_id;
    RETURN pg_catalog.jsonb_build_object('outcome', 'VERIFIED', 'op_id', v_op.op_id::text,
                                         'session_after', 'BOOKED_VERIFIED',
                                         'response_json', v_resp);
END;
"""))

#: F-unres (design 7): a cause agrees with the state (readback only from WRITTEN; none_found and
#: ambiguous only from INTENT or UNKNOWN); any other cause, temporarily_unavailable included
#: (transient, never stored, v1r5 5.4), is malformed
_FINALIZE_UNRESOLVED_BODY: Final = "".join((
    _WORKER_DECLARE, _CP4_DECLARE, _CP5_DECLARE, "BEGIN",
    _keys_check("m05_vb_book_finalize_unresolved"), _WORKER_HEAD, r"""
    v_cause := p_command ->> 'cause';
    IF pg_catalog.jsonb_typeof(p_command -> 'cause') IS DISTINCT FROM 'string'
       OR NOT (v_cause = ANY (ARRAY[""" + _in(_UNRESOLVED_CAUSES) + r"""])) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
""", _OP_SCOPE, r"""
    IF v_op.lease_owner IS DISTINCT FROM v_worker
       OR (v_cause = 'write_unconfirmed_readback' AND v_op.state IS DISTINCT FROM 'WRITTEN')
       OR (v_cause <> 'write_unconfirmed_readback'
           AND v_op.state NOT IN ('INTENT', 'UNKNOWN')) THEN
        """ + _STALE_RAISE + r"""
    END IF;
    v_pending := NOT (v_s.handoff_reasons <@ v_s.handoff_done);
    SELECT b.callback_text INTO v_cb FROM {schema}.m05_vb_clinic_bindings AS b
     WHERE b.clinic_id = v_s.clinic_id;
    PERFORM {schema}.vb_item_fault('m05_vb_book_finalize_unresolved', v_attempt);
    INSERT INTO {schema}.m05_vb_items AS i (item_id, clinic_id, session_id, reason,
        discriminator, op_id, appointment_ref, may_land_late, callback_text, created_at)
    VALUES (pg_catalog.gen_random_uuid(), v_s.clinic_id, v_s.session_id, v_cause, '', v_op.op_id,
        CASE WHEN v_op.state = 'WRITTEN' THEN v_op.appointment_ref END, true, v_cb, v_now)
    ON CONFLICT (session_id, reason, discriminator) DO NOTHING;
    IF v_pending THEN
""" + _PENDING_ITEMS + r"""
    END IF;
    v_rkind := 'OP_UNRESOLVED';
    v_retry := false;
    v_status := 'PENDING_STAFF';
    v_cbout := v_cb;
""", _response_sql(vb_text.UNRESOLVED_TEXT), r"""
    UPDATE {schema}.m05_vb_operations AS o
       SET state = 'UNRESOLVED', response_json = v_resp, terminal_at = v_now
     WHERE o.op_id = v_op.op_id RETURNING o.response_json INTO v_resp;
    UPDATE {schema}.m05_vb_call_sessions AS s
       SET status = 'PENDING_STAFF', active_op_id = NULL, handoff_done = s.handoff_reasons,
           outcome_mode = 'SIMULATED', finalized_at = v_now, last_activity_at = v_now
     WHERE s.session_id = v_s.session_id;
    RETURN pg_catalog.jsonb_build_object('outcome', 'UNRESOLVED', 'op_id', v_op.op_id::text,
                                         'session_after', 'PENDING_STAFF',
                                         'response_json', v_resp);
END;
"""))

# --- CP6 (design claude_vb1-cp6-design base + v1r1 + v1r2 + v1r3, Codex ALIGN 794cd062; test
# freeze r0 + r1, Codex ALIGN 30a4796d) ------------------------------------------------------------
#
# Lock graph (v1r1 1.2): config -> session -> offer -> operation -> observation; no body requests
# a lock on an earlier class while holding a later one, the FK checks of its own inserts
# included. R and SW abandon lock the session FOR UPDATE first (SKIP LOCKED on a null target);
# LR takes the session FOR KEY SHARE, then the op FOR SHARE (v1r1 1.4); LP-claim and the late
# lease check lock only the observation; LP-finish reads the observation's immutable
# (session_id, op_id) without a lock, then session KEY SHARE, op SHARE, observation FOR UPDATE
# (v1r1 1.5). Every predicate that decides is evaluated AFTER the locks are held.

_CP6_DECLARE: Final = r"""
    v_obs record;
    v_obsid uuid;
    v_okind text;
    v_ev text;
    v_aged integer;
    v_rule text;
    v_disp text;
    v_ireason text;
    v_disc text;
    v_iref text;
"""

#: the late-retry backoff on the STORED attempts of observation alias `o` (v1r3 F1: guards on
#: `attempts` directly, capped before exponentiation, no `attempts + 1`); equals
#: vb_booking.late_backoff_seconds(attempts + 1)
_LATE_BACKOFF_SQL: Final = ("(CASE WHEN o.attempts <= 2 THEN 0 WHEN o.attempts >= 7 THEN 900"
                            " ELSE 60 * 2 ^ (o.attempts - 3) END)")

#: LP-claim eligibility of observation `o` with its operation `op` (base 2.3, v1r3 F1: no
#: attempts cutoff; strict `now > lease_until + backoff`)
_LATE_ELIGIBLE_SQL: Final = (
    "o.status = 'PENDING' AND op.state IN (" + _in(OP_TERMINAL) + ")"
    " AND (o.lease_owner IS NULL"
    " OR v_now > o.lease_until + pg_catalog.make_interval(secs => " + _LATE_BACKOFF_SQL + "))")

_WORKER_IDS: Final = r"""
    v_clinic := p_command ->> 'clinic_id';
    v_worker := p_command ->> 'worker_id';
    IF v_clinic IS NULL OR v_worker IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
"""

_OP_ID: Final = r"""
    v_txt := p_command ->> 'op_id';
    IF v_txt IS NULL OR v_txt !~ """ + _UUID_RE + r""" THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'VB_NOT_FOUND';
    END IF;
    v_opid := v_txt::uuid;
"""

_OBS_ID: Final = r"""
    v_txt := p_command ->> 'obs_id';
    IF v_txt IS NULL OR v_txt !~ """ + _UUID_RE + r""" THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'VB_NOT_FOUND';
    END IF;
    v_obsid := v_txt::uuid;
"""

#: the clinic binding in the CP2 LOOKUP `_SCOPE` shape, read without a lock (config)
_BINDING_SQL: Final = (
    "(SELECT pg_catalog.jsonb_build_object('practice_id', b.practice_id, 'profile', b.profile)"
    " || b.binding FROM {schema}.m05_vb_clinic_bindings AS b WHERE b.clinic_id = v_clinic)")

#: R (base 2.1, v1r1 2.4): session FOR UPDATE (SKIP LOCKED on a null target), then op FOR UPDATE;
#: the full predicate is evaluated after both locks. Effect: the lease only.
_RECOVER_CLAIM_BODY: Final = "".join((_WORKER_DECLARE, _CP4_DECLARE, "BEGIN",
                                      _keys_check("m05_vb_recover_claim"), _WORKER_IDS, r"""
    IF (p_command ->> 'op_id') IS NULL THEN
        -- null target: a pick of this clinic only (R14); BOOKING sessions whose active
        -- operation is non-terminal with an expired lease, oldest lease first
        SELECT s.* INTO v_s FROM {schema}.m05_vb_call_sessions AS s
          JOIN {schema}.m05_vb_operations AS o
            ON o.op_id = s.active_op_id AND o.session_id = s.session_id
         WHERE s.clinic_id = v_clinic AND s.status = 'BOOKING'
           AND o.state IN ('INTENT', 'WRITTEN', 'UNKNOWN') AND o.lease_until < v_now
         ORDER BY o.lease_until, o.op_id
         LIMIT 1 FOR UPDATE OF s SKIP LOCKED;
        IF NOT FOUND THEN
            RETURN pg_catalog.jsonb_build_object('claimed', false);
        END IF;
        v_opid := v_s.active_op_id;
    ELSE""", _OP_ID.replace("\n", "\n    "), r"""
        SELECT o.session_id INTO v_sid FROM {schema}.m05_vb_operations AS o
         WHERE o.op_id = v_opid AND o.clinic_id = v_clinic;
        IF NOT FOUND THEN
            RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'VB_NOT_FOUND';
        END IF;
        SELECT * INTO v_s FROM {schema}.m05_vb_call_sessions AS s
         WHERE s.session_id = v_sid AND s.clinic_id = v_clinic FOR UPDATE;
        IF NOT FOUND THEN
            RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'VB_NOT_FOUND';
        END IF;
    END IF;
    SELECT * INTO v_op FROM {schema}.m05_vb_operations AS o
     WHERE o.op_id = v_opid AND o.session_id = v_s.session_id AND o.clinic_id = v_clinic
       FOR UPDATE;
    -- the deciding predicate, evaluated once both locks are held (v1r1 2.4): the session pick
    -- was only a pick, and a finalizer may have committed before our session lock was granted
    IF v_s.status IS DISTINCT FROM 'BOOKING' OR v_s.active_op_id IS DISTINCT FROM v_opid THEN
        RETURN pg_catalog.jsonb_build_object('claimed', false);
    END IF;
    -- DEFENSIVE operation-level re-check (v1r1 2.4, row DR1): every op mutator holds the session
    -- first, so with the session lock held this is not reachable in production
    IF v_op.op_id IS NULL OR v_op.state NOT IN ('INTENT', 'WRITTEN', 'UNKNOWN')
       OR v_op.lease_until IS NULL OR NOT (v_op.lease_until < v_now) THEN
        RETURN pg_catalog.jsonb_build_object('claimed', false);
    END IF;
    UPDATE {schema}.m05_vb_operations AS o
       SET lease_owner = v_worker, lease_until = v_now + pg_catalog.make_interval(secs => 30)
     WHERE o.op_id = v_op.op_id RETURNING * INTO v_op;
    RETURN pg_catalog.jsonb_build_object(
        'claimed', true, 'op_id', v_op.op_id::text, 'session_id', v_s.session_id::text,
        'clinic_id', v_clinic, 'state', v_op.state, 'op_ref', v_op.op_ref,
        'client_op_id', v_op.client_op_id, 'appointment_ref', v_op.appointment_ref,
        'canonical', v_op.canonical, 'patient_ref', v_s.patient_ref,
        'binding', """ + _BINDING_SQL + r""");
END;
"""))

#: LR (base 2.2 as revised by v1r1 1.4 and v1r2 2): session FOR KEY SHARE, op FOR SHARE, the
#: test-only pause anchor, then the observation insert (duplicate delivery: nothing). No item,
#: no change to op, session, outcome or response.
_LATE_RECEIVE_BODY: Final = "".join((_WORKER_DECLARE, _CP4_DECLARE, _CP6_DECLARE, "BEGIN",
                                     _keys_check("m05_vb_late_receive"), _WORKER_IDS,
                                     _SESSION_ID, _OP_ID, r"""
    SELECT * INTO v_s FROM {schema}.m05_vb_call_sessions AS s
     WHERE s.session_id = v_sid AND s.clinic_id = v_clinic FOR KEY SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'VB_NOT_FOUND';
    END IF;
    SELECT * INTO v_op FROM {schema}.m05_vb_operations AS o
     WHERE o.op_id = v_opid AND o.session_id = v_sid AND o.clinic_id = v_clinic FOR SHARE;
    IF NOT FOUND OR v_op.origin_worker IS DISTINCT FROM v_worker THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'VB_NOT_FOUND';
    END IF;
    v_okind := p_command ->> 'kind';
    v_appt := p_command ->> 'appointment_ref';
    IF pg_catalog.jsonb_typeof(p_command -> 'kind') IS DISTINCT FROM 'string'
       OR v_okind NOT IN (""" + _in(OBS_KINDS) + r""")
       OR (v_okind = 'BOOKED' AND (pg_catalog.jsonb_typeof(p_command -> 'appointment_ref')
                                       IS DISTINCT FROM 'string'
                                   OR pg_catalog.char_length(v_appt) NOT BETWEEN 1 AND 256))
       OR (v_okind <> 'BOOKED' AND v_appt IS NOT NULL) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
    -- TEST-ONLY PAUSE ANCHOR (v1r2 2): one uncontended primary-key read in production (nothing
    -- holds a hook row FOR UPDATE outside the lock-order proof rows); placed after the op lock
    -- and before the insert
    PERFORM 1 FROM {schema}.m05_vb_test_hooks AS h
     WHERE h.gateway = 'm05_vb_late_receive' FOR KEY SHARE;
    INSERT INTO {schema}.m05_vb_late_observations AS lo (obs_id, clinic_id, session_id, op_id,
        kind, appointment_ref, received_at, status)
    VALUES (pg_catalog.gen_random_uuid(), v_clinic, v_sid, v_opid, v_okind, v_appt, v_now,
            'PENDING')
    ON CONFLICT (op_id, kind, (COALESCE(appointment_ref, ''))) DO NOTHING;
    IF v_op.state IN (""" + _in(OP_TERMINAL) + r""") THEN
        RETURN pg_catalog.jsonb_build_object('terminal', true,
                                             'response_json', v_op.response_json);
    END IF;
    RETURN pg_catalog.jsonb_build_object('terminal', false);
END;
"""))

#: LP-claim (base 2.3, v1r3 F1): the observation only, FOR UPDATE (SKIP LOCKED on a null target);
#: the terminal op is only read. Saturating attempts; always carries aged_pending.
_LATE_CLAIM_BODY: Final = "".join((_WORKER_DECLARE, _CP4_DECLARE, _CP6_DECLARE, "BEGIN",
                                   _keys_check("m05_vb_late_claim"), _WORKER_IDS, r"""
    SELECT pg_catalog.count(*)::integer INTO v_aged FROM {schema}.m05_vb_late_observations AS o
     WHERE o.clinic_id = v_clinic AND o.status = 'PENDING'
       AND o.received_at < v_now - pg_catalog.make_interval(mins => 15);
    IF (p_command ->> 'obs_id') IS NULL THEN
        SELECT o.* INTO v_obs FROM {schema}.m05_vb_late_observations AS o
          JOIN {schema}.m05_vb_operations AS op
            ON op.op_id = o.op_id AND op.session_id = o.session_id
         WHERE o.clinic_id = v_clinic AND """ + _LATE_ELIGIBLE_SQL + r"""
         ORDER BY o.received_at, o.obs_id
         LIMIT 1 FOR UPDATE OF o SKIP LOCKED;
        IF NOT FOUND THEN
            RETURN pg_catalog.jsonb_build_object('claimed', false, 'aged_pending', v_aged);
        END IF;
    ELSE""", _OBS_ID.replace("\n", "\n    "), r"""
        PERFORM 1 FROM {schema}.m05_vb_late_observations AS o
         WHERE o.obs_id = v_obsid AND o.clinic_id = v_clinic;
        IF NOT FOUND THEN
            RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'VB_NOT_FOUND';
        END IF;
        SELECT o.* INTO v_obs FROM {schema}.m05_vb_late_observations AS o
         WHERE o.obs_id = v_obsid AND o.clinic_id = v_clinic FOR UPDATE;
    END IF;
    -- the eligibility, evaluated on the locked observation row
    PERFORM 1 FROM {schema}.m05_vb_late_observations AS o
      JOIN {schema}.m05_vb_operations AS op
        ON op.op_id = o.op_id AND op.session_id = o.session_id
     WHERE o.obs_id = v_obs.obs_id AND """ + _LATE_ELIGIBLE_SQL + r""";
    IF NOT FOUND THEN
        RETURN pg_catalog.jsonb_build_object('claimed', false, 'aged_pending', v_aged);
    END IF;
    UPDATE {schema}.m05_vb_late_observations AS o
       SET attempts = CASE WHEN o.attempts < 2147483647 THEN o.attempts + 1
                           ELSE 2147483647 END,
           lease_owner = v_worker,
           lease_until = v_now + pg_catalog.make_interval(secs => 30)
     WHERE o.obs_id = v_obs.obs_id RETURNING * INTO v_obs;
    SELECT * INTO v_op FROM {schema}.m05_vb_operations AS o
     WHERE o.op_id = v_obs.op_id AND o.session_id = v_obs.session_id;
    SELECT * INTO v_s FROM {schema}.m05_vb_call_sessions AS s
     WHERE s.session_id = v_obs.session_id AND s.clinic_id = v_clinic;
    RETURN pg_catalog.jsonb_build_object(
        'claimed', true, 'aged_pending', v_aged, 'obs_id', v_obs.obs_id::text,
        'kind', v_obs.kind, 'appointment_ref', v_obs.appointment_ref,
        'attempts', v_obs.attempts, 'op_id', v_op.op_id::text, 'op_state', v_op.state,
        'op_appointment_ref', v_op.appointment_ref, 'canonical', v_op.canonical,
        'session_id', v_s.session_id::text, 'patient_ref', v_s.patient_ref,
        'binding', """ + _BINDING_SQL + r""");
END;
"""))

#: the observation lease checks (v1r1 4.1) on the locked observation v_obs
_OBS_STALE: Final = r"""
    IF v_obs.lease_owner IS DISTINCT FROM v_worker OR v_obs.lease_until IS NULL
       OR v_obs.lease_until < v_now OR v_obs.status IS DISTINCT FROM 'PENDING' THEN
        """ + _STALE_RAISE + r"""
    END IF;
"""

#: late lease check (base 2.4, v1r1 4.1): the observation only; renews like L
_LATE_LEASE_CHECK_BODY: Final = "".join((_WORKER_DECLARE, _CP4_DECLARE, _CP6_DECLARE, "BEGIN",
                                         _keys_check("m05_vb_late_lease_check"), _WORKER_IDS,
                                         _OBS_ID, r"""
    SELECT o.* INTO v_obs FROM {schema}.m05_vb_late_observations AS o
     WHERE o.obs_id = v_obsid AND o.clinic_id = v_clinic FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'VB_NOT_FOUND';
    END IF;
""", _OBS_STALE, r"""
    UPDATE {schema}.m05_vb_late_observations AS o
       SET lease_until = v_now + pg_catalog.make_interval(secs => 30)
     WHERE o.obs_id = v_obs.obs_id RETURNING * INTO v_obs;
    RETURN pg_catalog.jsonb_build_object('outcome', 'RENEWED', 'obs_id', v_obs.obs_id::text,
        'lease_until', pg_catalog.to_char(v_obs.lease_until AT TIME ZONE 'UTC',
                                          'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'));
END;
"""))

#: LP-finish (base 2.5, v1r1 1.5 / 4.1, D2): unlocked immutable ids, session KEY SHARE, op SHARE,
#: observation FOR UPDATE with an equality re-check; stale -> P0003; non-terminal op -> P0001;
#: the LO1-LO7 rule (the same table as vb_booking.late_rule), the item (fault seam first,
#: deduplicated on (session, reason, discriminator)) and PROCESSED, in one transaction.
_LATE_FINISH_BODY: Final = "".join((_WORKER_DECLARE, _CP4_DECLARE, _CP6_DECLARE, "BEGIN",
                                    _keys_check("m05_vb_late_finish"), _WORKER_HEAD, r"""
    v_worker := p_command ->> 'worker_id';
    v_ev := p_command ->> 'evidence';
    IF pg_catalog.jsonb_typeof(p_command -> 'evidence') IS DISTINCT FROM 'string'
       OR v_ev NOT IN (""" + _in(EVIDENCE) + r""") THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_COMMAND_MALFORMED';
    END IF;
""", _OBS_ID, r"""
    -- (session_id, op_id) of an observation never change: read without a lock (v1r1 1.5)
    SELECT o.session_id, o.op_id INTO v_sid, v_opid FROM {schema}.m05_vb_late_observations AS o
     WHERE o.obs_id = v_obsid AND o.clinic_id = v_clinic;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'VB_NOT_FOUND';
    END IF;
    SELECT * INTO v_s FROM {schema}.m05_vb_call_sessions AS s
     WHERE s.session_id = v_sid AND s.clinic_id = v_clinic FOR KEY SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'VB_NOT_FOUND';
    END IF;
    SELECT * INTO v_op FROM {schema}.m05_vb_operations AS o
     WHERE o.op_id = v_opid AND o.session_id = v_sid AND o.clinic_id = v_clinic FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'VB_NOT_FOUND';
    END IF;
    SELECT o.* INTO v_obs FROM {schema}.m05_vb_late_observations AS o
     WHERE o.obs_id = v_obsid AND o.clinic_id = v_clinic AND o.session_id = v_sid
       AND o.op_id = v_opid FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'VB_NOT_FOUND';
    END IF;
""", _OBS_STALE, r"""
    IF v_op.state NOT IN (""" + _in(OP_TERMINAL) + r""") THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VB_OP_NOT_TERMINAL';
    END IF;
    -- LO1-LO7 (v1r5 5.5; vb_booking.late_rule): VERIFIED carries its stored ref, FAILED none
    -- (table CHECKs), so every stored input is reachable
    v_ireason := NULL;
    v_disc := '';
    v_iref := NULL;
    IF v_obs.kind = 'BOOKED' THEN
        IF v_obs.appointment_ref IS NOT DISTINCT FROM v_op.appointment_ref THEN
            IF v_op.state = 'VERIFIED' THEN
                v_rule := 'LO1'; v_disp := 'CONSISTENT';
            ELSE
                v_rule := 'LO2'; v_disp := 'KNOWN_UNRESOLVED';
            END IF;
        ELSE
            IF v_op.state = 'VERIFIED' THEN
                v_rule := 'LO4'; v_disp := 'DIVERGENT';
            ELSE
                v_rule := 'LO3'; v_disp := 'LATE_WRITE';
            END IF;
            v_ireason := 'late_write_after_resolution';
            v_disc := v_obs.appointment_ref;
            v_iref := v_obs.appointment_ref;
        END IF;
    ELSIF v_obs.kind IN ('CONFLICT', 'REJECTED') THEN
        IF v_op.state = 'VERIFIED' THEN
            v_rule := 'LO5'; v_disp := 'DIVERGENT';
            v_ireason := 'late_result_contradiction';
            v_disc := v_op.op_id::text;
        ELSE
            v_rule := 'LO6'; v_disp := 'NO_EFFECT';
        END IF;
    ELSE
        v_rule := 'LO7'; v_disp := 'NO_INFO';
    END IF;
    IF v_ireason IS NOT NULL THEN
        SELECT b.callback_text INTO v_cb FROM {schema}.m05_vb_clinic_bindings AS b
         WHERE b.clinic_id = v_s.clinic_id;
        PERFORM {schema}.vb_item_fault('m05_vb_late_finish', v_attempt);
        INSERT INTO {schema}.m05_vb_items AS i (item_id, clinic_id, session_id, reason,
            discriminator, op_id, appointment_ref, callback_text, created_at)
        VALUES (pg_catalog.gen_random_uuid(), v_s.clinic_id, v_s.session_id, v_ireason, v_disc,
                v_op.op_id, v_iref, v_cb, v_now)
        ON CONFLICT (session_id, reason, discriminator) DO NOTHING;
        GET DIAGNOSTICS v_n = ROW_COUNT;
    END IF;
    UPDATE {schema}.m05_vb_late_observations AS o
       SET status = 'PROCESSED', disposition = v_disp, evidence = v_ev, processed_at = v_now
     WHERE o.obs_id = v_obs.obs_id;
    RETURN pg_catalog.jsonb_build_object(
        'processed', true, 'status', 'PROCESSED', 'obs_id', v_obs.obs_id::text, 'rule', v_rule,
        'disposition', v_disp, 'evidence', v_ev, 'item_reason', v_ireason, 'items', v_n);
END;
"""))

#: SW abandon (base 2.6, v1r1 2.2 / 2.3): idle OPEN / VERIFIED session without pending reasons
#: or an active op; the predicate is evaluated on the locked row; the item seam is kept (no item)
_ABANDON_ELIGIBLE: Final = (
    "s.status IN ('OPEN', 'VERIFIED')"
    " AND s.last_activity_at < v_now - pg_catalog.make_interval(mins => 30)"
    " AND s.handoff_reasons <@ s.handoff_done AND s.active_op_id IS NULL")

_SWEEP_ABANDON_BODY: Final = "".join((_WORKER_DECLARE, "BEGIN",
                                      _keys_check("m05_vb_sweep_abandon"), _WORKER_HEAD, r"""
    IF (p_command ->> 'session_id') IS NULL THEN
        -- null target: the next idle candidate of THIS clinic only (R14)
        SELECT * INTO v_s FROM {schema}.m05_vb_call_sessions AS s
         WHERE s.clinic_id = v_clinic AND """ + _ABANDON_ELIGIBLE + r"""
         ORDER BY s.last_activity_at, s.session_id
         LIMIT 1 FOR UPDATE SKIP LOCKED;
        IF NOT FOUND THEN
            RETURN pg_catalog.jsonb_build_object('abandoned', false);
        END IF;
    ELSE""", _WORKER_LOCK.replace("\n", "\n    "), r"""
    END IF;
    -- the deciding predicate on the locked row (W2: a reason committed by H1 refuses it)
    PERFORM 1 FROM {schema}.m05_vb_call_sessions AS s
     WHERE s.session_id = v_s.session_id AND """ + _ABANDON_ELIGIBLE + r""";
    IF NOT FOUND THEN
        RETURN pg_catalog.jsonb_build_object('abandoned', false);
    END IF;
    PERFORM {schema}.vb_item_fault('m05_vb_sweep_abandon', v_attempt);
    UPDATE {schema}.m05_vb_call_sessions AS s
       SET status = 'ABANDONED', outcome_mode = 'SIMULATED', finalized_at = v_now
     WHERE s.session_id = v_s.session_id;
    RETURN pg_catalog.jsonb_build_object('abandoned', true, 'session_id', v_s.session_id::text);
END;
"""))

_CP2_BODIES: Final = {
    "m05_vb_offer_mint": _OFFER_MINT_BODY,
    "m05_vb_book_intent": _BOOK_INTENT_BODY,
    "m05_vb_session_open": _SESSION_OPEN_BODY,
    "m05_vb_verify_record": _VERIFY_RECORD_BODY,
    "m05_vb_handoff_request": _HANDOFF_REQUEST_BODY,
    "m05_vb_handoff_process": _HANDOFF_PROCESS_BODY,
    "m05_vb_session_end": _SESSION_END_BODY,
    "m05_vb_sweep_handoff": _SWEEP_HANDOFF_BODY,
    "m05_vb_lease_check": _LEASE_CHECK_BODY,
    "m05_vb_book_record": _BOOK_RECORD_BODY,
    "m05_vb_book_finalize_ok": _FINALIZE_OK_BODY,
    "m05_vb_book_finalize_unresolved": _FINALIZE_UNRESOLVED_BODY,
    "m05_vb_recover_claim": _RECOVER_CLAIM_BODY,
    "m05_vb_late_receive": _LATE_RECEIVE_BODY,
    "m05_vb_late_claim": _LATE_CLAIM_BODY,
    "m05_vb_late_lease_check": _LATE_LEASE_CHECK_BODY,
    "m05_vb_late_finish": _LATE_FINISH_BODY,
    "m05_vb_sweep_abandon": _SWEEP_ABANDON_BODY,
}

GATEWAYS: Final = tuple((f"t{221 + i}_{name}", name, _CP2_BODIES.get(name, _SKELETON_BODY))
                        for i, (name, _tx) in enumerate(GATEWAY_NAMES))
assert not re.search(r"__[A-Z_]+__", T220_SQL)

_ALL: Final[dict[str, str | UnitDefinition]] = {
    SCHEMA_MIGRATION_ID: T220_SQL,
    **{mid: _definition(name, "volatile", body, RUNTIME_ROLE) for mid, name, body in GATEWAYS},
}
VB1_TENANT_MIGRATIONS: Final[UnitDefinitions] = MappingProxyType(dict(sorted(_ALL.items())))
VB1_INSTALLED_STATE_PROFILES: Final = MappingProxyType({
    mid: _profile(name, "volatile", RUNTIME_ROLE) for mid, name, _body in GATEWAYS})
assert len(VB1_TENANT_MIGRATIONS) == VB1_TARGET - BASELINE_TARGET

__all__ = ["GATEWAYS", "GATEWAY_NAMES", "ITEM_REASONS", "SCHEMA_MIGRATION_ID", "T220_SQL",
           "TABLES", "VB1_INSTALLED_STATE_PROFILES", "VB1_TARGET", "VB1_TENANT_MIGRATIONS"]
