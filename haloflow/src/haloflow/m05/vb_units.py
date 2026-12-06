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
  At CP0 every body raises `P0001 'VB1 skeleton'`.
"""

from __future__ import annotations

import re
from types import MappingProxyType
from typing import Final

from haloflow.m01.provisioning.roles import RUNTIME_ROLE
from haloflow.m01.provisioning.units import UnitDefinition, UnitDefinitions
from haloflow.m05.av_acl_units import HX1_TARGET as BASELINE_TARGET
from haloflow.m05.reminder_units import _definition, _profile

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

GATEWAYS: Final = tuple((f"t{221 + i}_{name}", name, _SKELETON_BODY)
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
