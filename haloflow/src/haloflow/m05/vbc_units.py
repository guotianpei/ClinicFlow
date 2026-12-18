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
- t240..t252: one typed SECURITY DEFINER gateway per unit, EXECUTE to the runtime role only. At
  the skeleton stage every body raises `P0001 'VBC skeleton'`.
  There is no controlled-test database role yet: `m05_vbc_reconcile` is granted to the runtime
  role like the others (recorded for the red packet; C4s asks for controlled-test authority).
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
    END_DONE,
    LEDGER_STATES,
    TOOLS,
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

GATEWAYS: Final = tuple((f"t{BASELINE_TARGET + 2 + i}_{name}", name, _SKELETON_BODY)
                        for i, name in enumerate(GATEWAY_NAMES))
assert not re.search(r"__[A-Z_]+__", T239_SQL)

_ALL: Final[dict[str, str | UnitDefinition]] = {
    SCHEMA_MIGRATION_ID: T239_SQL,
    **{mid: _definition(name, "volatile", body, RUNTIME_ROLE) for mid, name, body in GATEWAYS},
}
VBC_TENANT_MIGRATIONS: Final[UnitDefinitions] = MappingProxyType(dict(sorted(_ALL.items())))
VBC_INSTALLED_STATE_PROFILES: Final = MappingProxyType({
    mid: _profile(name, "volatile", RUNTIME_ROLE) for mid, name, _body in GATEWAYS})
assert len(VBC_TENANT_MIGRATIONS) == VBC_TARGET - BASELINE_TARGET

__all__ = ["GATEWAYS", "GATEWAY_NAMES", "SCHEMA_MIGRATION_ID", "SKELETON_MESSAGE", "T239_SQL",
           "TABLES", "VBC_INSTALLED_STATE_PROFILES", "VBC_TARGET", "VBC_TENANT_MIGRATIONS"]
