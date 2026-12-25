"""vbc (connected booking P1a) test support: a REAL t252 tenant (VB1 t238 plus the vbc unit),
seeded with the VB1 synthetic fixtures, vbc gateway calls as the runtime role, and the ONE shared
test-side statement of the P1a Translator interface contract used by every vbc DB test file.

SYNTHETIC ONLY: every identifier below is invented.

The shared contract (every vbc test file relies on exactly this; nothing restates it differently)
---------------------------------------------------------------------------------------------------
- Constructor: `Translator(gateways, vb1, *, settings, display_map, clock, pause=None)`
  (`translator()` below builds one).
  - `gateways`: the vbc gateway port `VbcGateways`: `async call(gateway, command) -> dict`, where
    `gateway` is the full SQL name `m05_vbc_<name>`; one committed runtime-role call per method
    call; a SQL error RAISES `vb1_support.GatewayError` (`.sqlstate`, `.message`), as VB1's
    DbGateways does; a non-object value is wrapped as `{"value": value}`.
  - `vb1`: a VB1 `VoiceBookingService` (its public request methods only), here over
    `FaultGateways` (one-shot VB1 gateway faults).
  - `settings`: `VbcSettings`, read on EVERY event (not copied at construction): `org_id` (the only
    accepted `message.call.orgId`) and `assistants`, a mapping of assistant id to an
    `AssistantRoute(line_id, clinic_id, phone_number_id, token_sha256)`; `token_sha256` is the VB1
    line credential hash used to build `Auth(token_sha256, line_id)`. `settings()` gives ASSIST_A1
    -> LINE-A1 / clinic A (credential CRED-A) and ASSIST_B1 -> LINE-B1 / clinic B (CRED-B), the
    lines and credentials vb1_support seeds.
  - `display_map`: `{"providers": {provider_id: name}, "locations": {location_id: name}}`
    (`DISPLAY_MAP`).
  - `clock`: a zero-argument callable returning an aware UTC `datetime` (`vb1_support.FakeClock`,
    shared with VB1); the Translator passes its `now` to every gateway, so a lease is
    `now + LEASE_S`.
  - `pause`: an async callable `pause(name)` awaited at each of `vbc_contract.PAUSE_POINTS` (the
    comment on each says where it sits); `VbcPauses` is the test seam (hold / release / kill).
- Messages (provider facts section 1): `handle(message)` takes the `message` object (the body's
  `message` member). Allowed types carry `call: {id, orgId, assistantId, phoneNumberId,
  customer: {number}}` and `customer: {number}`; `message.assistant.id` is the documented
  fallback for `call.assistantId`. `tool-calls` carries `toolCallList: [{"id", "type":
  "function", "function": {"name", "arguments": <object>}}]` (`tool_calls()`); `status-update`
  carries `status` (`status_update()` / `status_ended()`); `end-of-call-report` carries
  `endedReason` when present (`end_report()`).
- Replies: `tool-calls` -> `{"results": [{"name", "toolCallId", "result": <flat string>}, ...]}`
  in list order (`result()` / `only_result()` extract one); every other type -> `{}`.
- Tool arguments (v1r23, Codex 57805b99 F1 / ALIGN 571a1558): lookup `{}`; verify exactly one
  of `{"dob": <str>}`, `{"declined": true}`, `{"new_patient": true}`; availability
  `{"visit_type"}`; book `{"option"}`; decline `{}`; handoff `{"reason"}`. Dispatch to VB1:
  verify passes the object unchanged to VB1 `verify` (VB1 maps declined / new_patient to its
  INTERNAL verify_record result kinds VERIFY_DECLINED / NEW_PATIENT; the public reply is VB1's
  HANDOFF: session PENDING_STAFF, one item with reason verification_declined / new_patient);
  decline is VB1 `decline` (VB1 delegates internally to `end("declined")`: session DECLINED,
  reply SESSION_ENDED with VB1's text); handoff is VB1 `handoff(staff_request)`, the model's
  `reason` string is never forwarded to VB1.
- Caller number (v1r23, F3): `lookup` calls VB1 `identify` with `message.customer.number` when
  it is a non-empty string, else `message.call.customer.number` when that is a non-empty string;
  with neither it calls VB1 `handoff(unknown_caller)` instead (no identify, no adapter patient
  search) and that VB1 reply is the tool's reply. An absent `call.phoneNumberId` binds on the
  assistant's route with `phone_number_id` NULL; a present phoneNumberId that is not the
  assistant's stays refused (B1 / B5).
- VB1 `provider_call_id` is `"vapi:" + orgId + ":" + call.id` (`pcid()`); a book's VB1
  `client_op_id` is `vbc_contract.client_op_id(provider_call_id, toolCallId)`.
- Gateway commands are ONE flat JSON object: the call key `{"provider": "vapi", "org_id",
  "call_id", "clinic_id", "now"}` (`call_key()`), plus `"tool_call_id"` for ledger gateways
  (`tool_key()`), plus per gateway: claim `tool_name`, `digest`; finish `claim_token`,
  `reply_text`; recovered `claim_token`, `kind`, `reply_text`; recovery_attempt `claim_token`;
  end_done `kind`; publish_offers `claim_token`, `offers` (below).
- Offer publication (lead decision on Codex F2, d9d47dc review; `vbc_vapi` docstring rule 7):
  `m05_vbc_publish_offers(jsonb)` with the command
  `{**tool_key, "claim_token": <uuid>, "offers": [{"handle": <raw VB1 handle>, "fields": <VB1's
  seven BOOK_FIELDS of the offer>, "display_text": "<when> <with ...> <at ...>"}, ...]}` (VB1's
  offer order, ZERO or more offers: v1r23 F2). It is ONE transaction under the binding row's
  FOR UPDATE lock
  and the ledger row's token check: option numbers `next_option_no .. next_option_no+n-1` in
  list order, `next_option_no += n`, `offer_generation += 1`, one `m05_vbc_offer_choices` row
  per offer (generation = the new generation, `handle`, `fields`, `display_text` as given), and
  the ledger row CLAIMED -> DONE with `reply_text` = the options joined by one space, each
  "Option {option_no}: {display_text}." (the gateway composes it, because only it knows the
  numbers), `claim_token` NULL. Success returns `{"outcome": "PUBLISHED", "generation": <new>,
  "option_nos": [...], "reply_text": <stored>}`. A stale or foreign token (the row is not
  CLAIMED under that token: re-claimed, RECOVERY_PENDING, DONE or RECOVERED) RETURNS
  `{"outcome": "VBC_FENCED", "reply_text": <stored | null>}` (never raised, the `finish`
  convention) and changes NOTHING: no option row, `next_option_no` and `offer_generation`
  unchanged, the ledger row unchanged. The gateway does not consult VB1 tables (the handle is
  stored as given). For an availability whose VB1 reply is OFFERS, `publish_offers` IS the
  finish: `m05_vbc_finish` is never called for that tool call; a non-OFFERS availability reply
  (e.g. VB1's TEMPORARILY_UNAVAILABLE) is finished by `m05_vbc_finish` with VB1's text and
  publishes nothing (generation and next_option_no unchanged; the current generation's options
  stay eligible).
  EMPTY OFFERS (v1r23, Codex 57805b99 F2 / ALIGN 571a1558): VB1's OFFERS reply with no offer is
  published like any other, by exactly ONE `publish_offers` call with `"offers": []` through
  the same protected transaction (same lock, token fence, rollback and lost-ack rules; no fast
  path): `offer_generation += 1`, `next_option_no` unchanged, no option row, the ledger row
  CLAIMED -> DONE with `reply_text` = `vbc_contract.NO_OFFERS_TEXT` (composed by the gateway),
  `claim_token` NULL; it returns `{"outcome": "PUBLISHED", "generation": <new>, "option_nos":
  [], "reply_text": NO_OFFERS_TEXT}`. Earlier option rows stay as history; a later book of
  one of them is outside the current generation (LATEST_TEXT, no VB1 call). A book already
  claimed keeps its immutable resolved_payload.
  EARLIEST AVAILABILITY (v1r24 C2-E1..E6, Codex ALIGN 6e6e9254; owner decision "option A, plus
  provide the earliest availability"; window, bookability and lead wording owner-approved
  2026-12-22):
  (E1) only when VB1's FIRST `offers(visit_type)` reply is OFFERS with no offer, the same claimed
  execution makes exactly ONE more VB1 call, `offers(visit_type, window_days=
  vbc_contract.EARLIEST_WINDOW_DAYS)` (same session and visit type; VB1 unchanged, its own clock);
  a non-empty first reply and a non-OFFERS first reply make no second call; there is never a
  third call. (E2) If the second reply is OFFERS with at least one offer, the Translator selects
  exactly ONE: the minimum `start_utc` instant (never the display string), a tie resolved by VB1's
  reply order (the first of the tied offers), and publishes it alone, handle and seven book fields
  together as VB1 gave them, by ONE `publish_offers` with the extra member `"lead": "earliest"`
  (`vbc_contract.EARLIEST_LEAD`); the same protected transaction: generation + 1,
  next_option_no + 1, one option row, and the gateway composes `reply_text` = NO_OFFERS_TEXT + " "
  + EARLIEST_LEAD_TEXT + " Option {n}: {display_text}."; it returns `{"outcome": "PUBLISHED",
  "generation", "option_nos": [n], "reply_text"}`. The other minted offers get no mapping. The
  option is an ordinary option of its generation (`book(n)` books it). (E3) A second reply of
  OFFERS with no offer, and (E4) a returned non-OFFERS second reply (e.g. TEMPORARILY_UNAVAILABLE),
  both publish the EMPTY generation above (lead absent, NO_OFFERS_TEXT); E4 invalidates the
  previous list, unlike a non-OFFERS FIRST reply (finish only). (E5) `lead` is optional; absent
  is the behaviour above; `"earliest"` requires exactly one offer; any other supplied value
  (another string, JSON null, a non-string) and `"earliest"` with 0 or 2+ offers raise P0001
  `VBC_COMMAND_MALFORMED` and change nothing; the token fence, lock order, rollback and lost-ack
  rules are unchanged. (E6) The `between_searches` pause sits after the first (empty) reply and
  before the second call; `after_effect` sits after the LAST VB1 call; a death at either leaves
  the row CLAIMED with nothing published and recovery follows the non-book rule (no search is
  repeated); a DONE row replays its stored text with no VB1 call.
- A failed publication call (lead decision on Codex F2, fbf41a4 review; `vbc_vapi` rule 7): the
  Translator never infers rollback from an exception. A KNOWN abort is the port raising
  `vb1_support.GatewayError` for the database's own error response from inside the transaction
  (nothing committed, the row stays CLAIMED; T3d). Any other failure (transport or response
  loss, timeout, any other exception) is AMBIGUOUS: the publication may have committed in full.
  In both cases the request answers HOLDING_TEXT for that tool call and makes no further call
  for it (no reset, republish, re-claim or re-read, recovery or VB1 handoff); a redelivery
  follows the ledger (DONE -> exact replay; CLAIMED -> the lease / non-book rule).
  Lost-acknowledgement seam: `LostAckGateways(inner, name="publish_offers", mode="after")`
  wraps a vbc gateway port (mirrors VB1's `FaultGateways(mode="after")`): the FIRST call of
  `m05_vbc_<name>` runs the REAL call through `inner` (so it commits), records `(gateway,
  command, value)` in `lost`, then raises `ConnectionError(LOST_ACK_MESSAGE)` instead of
  returning the value; every other call passes through. `calls` is `inner.calls`.
- Gateway returned values (the `value` of a successful `gw()` call):
  claim on a DONE row with the same digest `{"outcome": "REPLAY", "reply_text"}`;
  publish_offers `{"outcome": "PUBLISHED", ...}` or `{"outcome": "VBC_FENCED", "reply_text"}`
  (above);
  finish `{"outcome": "FINISHED"}` or `{"outcome": "VBC_FENCED", "reply_text": <stored | null>}`;
  recovered `{"outcome": "RECOVERED" | "NOOP", "reply_text": <stored>}` or
  `{"outcome": "VBC_FENCED", "reply_text": <stored | null>}`;
  recovery_attempt `{"outcome": "ATTEMPTED", "recovery_attempts": <the new count>}` or
  `{"outcome": "VBC_FENCED", "reply_text": <stored | null>}`.
  Raised errors: P0001 `VBC_NOT_COMPLETE` / `VBC_PAYLOAD_MISMATCH` / `VBC_BINDING_CONFLICT`,
  P0002 `VBC_NOT_FOUND`. Other success values are not pinned by these files.
- Recovery ownership is FENCED (`vbc_vapi` docstring rule 6): `recovered` and `recovery_attempt`
  mutate only a RECOVERY_PENDING row whose CURRENT token equals the command's `claim_token`;
  `recovered` then also needs kind `HANDOFF` (else P0001 VBC_NOT_COMPLETE, nothing changed). A
  stale or foreign token RETURNS `VBC_FENCED` (never raised), whatever the kind, and changes
  nothing (state, recovery_attempts, lease_until, claim_token, reply_text). `recovery_attempt`
  with the current token adds 1 to `recovery_attempts` and keeps `claim_token` and `lease_until`.
  The ONE token-independent case: `recovered` on a row already RECOVERED returns `NOOP` with the
  stored reply whatever its token and changes nothing (completion is terminal);
  `recovery_attempt` on a RECOVERED row returns `VBC_FENCED` with the stored reply.
- Request digest: sha256 of canonical JSON `{"arguments", "name"}` (sorted keys, no spaces,
  ASCII) (`request_digest()`).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, Final

import d3c3_support as z
import hx1_support as h
import m02_support
import psycopg
import pytest
import sa_support as sa
import vb1_support as v
from psycopg import sql

from haloflow.m05.vbc_contract import PAUSE_POINTS, VBC_SKELETON

VBC_TARGET: Final = 252
#: G-OPS CP-H (plan v1r3 3.2): t253 ending_since + t254 health, composed with include_vbc_ops
VBC_OPS_TARGET: Final = 254
#: H7 (declared amendment): VBC_TEST_TARGET=254 runs every P1a vbc DB row on a t254 install
TEST_TARGET_ENV: Final = "VBC_TEST_TARGET"
SKELETON: Final = VBC_SKELETON


def vbc_registry() -> Any:
    from haloflow.synthetic.composition import build_synthetic_registry

    return build_synthetic_registry(**z._flags(), include_d3c3=True,  # noqa: SLF001
                                    include_hx1=True, include_vb1=True, include_vbc=True)


def vbc_catalog() -> Any:
    from haloflow.synthetic.composition import build_synthetic_catalog

    return build_synthetic_catalog(**z._flags(), include_d3c3=True,  # noqa: SLF001
                                   include_vb1=True, include_vbc=True)


def vbc_ops_registry() -> Any:
    from haloflow.synthetic.composition import build_synthetic_registry

    return build_synthetic_registry(**z._flags(), include_d3c3=True,  # noqa: SLF001
                                    include_hx1=True, include_vb1=True, include_vbc=True,
                                    include_vbc_ops=True)


def vbc_ops_catalog() -> Any:
    from haloflow.synthetic.composition import build_synthetic_catalog

    return build_synthetic_catalog(**z._flags(), include_d3c3=True,  # noqa: SLF001
                                   include_vb1=True, include_vbc=True, include_vbc_ops=True)


class VbcInstall(v.VB1Install):
    """A synthetic tenant PROVISIONED at the vbc target (t252), seeded with the VB1 fixtures."""

    @property
    def runtime_target(self) -> int:
        return int(vbc_registry().target_version)

    def runtime_registry(self) -> Any:
        return vbc_registry()

    def gateway_names(self) -> tuple[str, ...]:
        """H7 (declared amendment): the m05_vbc_* functions this install must have, exactly."""
        from haloflow.m05.vbc_units import GATEWAY_NAMES

        return tuple(GATEWAY_NAMES)

    def runtime_catalog(self) -> Any:
        return vbc_catalog()

    def require(self) -> None:
        if not self._attempted:
            self._attempted = True
            try:
                import d3c_support as c
                import el2_support as e2
                import sh2_support as sh2
                import si_support as si
                from staff_support import staff_manifest

                from haloflow.m05.av_emr_units import D3C3_TEST_PROFILE_SQL
                from haloflow.m05.av_extract_units import D3C2_TEST_PROFILE_SQL
                from haloflow.m05.av_staff_units import D3C_TEST_PROFILE_SQL

                registry = self.runtime_registry()
                target = self.runtime_target
                assert int(registry.target_version) == target, registry.target_version
                m02_support.provision_sync(self.ids, registry, self.tenant,
                                           supported=frozenset({target}),
                                           manifest=staff_manifest())
                sa.admin(self, sa.SA_TEST_PROFILE_SQL.format(schema=self.schema))
                sa.admin(self, si.si_test_profile_sql().format(schema=self.schema))
                c.apply_e_chain_profiles(self)
                sa.admin(self, D3C_TEST_PROFILE_SQL.format(schema=self.schema))
                sa.admin(self, D3C2_TEST_PROFILE_SQL.format(schema=self.schema))
                sa.admin(self, D3C3_TEST_PROFILE_SQL.format(schema=self.schema))
                sh2.settings_raw(self, clinic_display_name=sh2.CLINIC, clinic_tz=e2.NY)
                sa.admin(self, v.seed_sql(self.profile).replace("{schema}", self.schema))
            except Exception as error:  # noqa: BLE001 - reported in each row's body
                self._error = error
        if self._error is not None:
            code = getattr(self._error, "reason_code", None)
            raise AssertionError(
                f"vbc test installation failed: {type(self._error).__name__}"
                + (f" ({code})" if code else "")) from self._error


class VbcOpsInstall(VbcInstall):
    """A synthetic tenant PROVISIONED at the G-OPS target (t254: t252 plus t253 / t254)."""

    @property
    def runtime_target(self) -> int:
        return int(vbc_ops_registry().target_version)

    def runtime_registry(self) -> Any:
        return vbc_ops_registry()

    def gateway_names(self) -> tuple[str, ...]:
        """H7: t252's gateways plus the t254 health gateway, exactly."""
        from haloflow.m05.vbc_units import GATEWAY_NAMES, HEALTH_GATEWAY

        return (*GATEWAY_NAMES, HEALTH_GATEWAY)

    def runtime_catalog(self) -> Any:
        return vbc_ops_catalog()


def t_vbc_install(request: Any, ids: m02_support.Identities,
                  reset: Callable[[tuple[str, str]], None], label: str = "",
                  profile: str = "athena-sim", *,
                  ops: bool | None = None) -> Iterator[VbcInstall]:
    """A fresh install per row. `ops=None` follows TEST_TARGET_ENV (H7: "254" -> t254), True
    forces t254, False forces t252."""
    import os

    tenant = m02_support.tenant_for(f"{request.module.__name__}:{label}:{request.node.name}")
    reset(tenant)
    use_ops = (os.environ.get(TEST_TARGET_ENV) == str(VBC_OPS_TARGET)) if ops is None else ops
    try:
        inst: VbcInstall = VbcOpsInstall(ids, tenant) if use_ops else VbcInstall(ids, tenant)
        inst.profile = profile
        inst.require()
        assert h.recorded_version(inst) == inst.runtime_target, h.recorded_version(inst)
        yield inst
    finally:
        reset(tenant)


def upgrade_to_ops(inst: Any) -> None:
    """The M01 runner + lifecycle upgrade t252 -> t254 of a VbcInstall (H4)."""
    from staff_support import staff_manifest

    from haloflow.m01.provisioning import TenantMigrationRunner
    from haloflow.m01.provisioning.upgrader import TenantUpgrader, UpgradeRequest

    registry = vbc_ops_registry()
    migrator = m02_support._connection_factory(inst.ids.logins[sa.MIGRATOR])  # noqa: SLF001
    runner = TenantMigrationRunner(migrator, registry, manifest=staff_manifest())
    asyncio.run(runner.apply(tenant_id=inst.tenant_id, schema_key=inst.schema))
    upgrader = TenantUpgrader(
        m02_support._connection_factory(inst.ids.logins["haloflow_provisioner"]),  # noqa: SLF001
        migrator, runner, supported_schema_versions=frozenset({VBC_OPS_TARGET}),
        manifest=staff_manifest())
    outcome = asyncio.run(upgrader.upgrade(UpgradeRequest(
        tenant_id=inst.tenant_id, schema_key=inst.schema, actor_id="vbc-h4",
        execution_id=uuid.uuid4())))
    assert (outcome.from_version, outcome.to_version, outcome.published) == (
        VBC_TARGET, VBC_OPS_TARGET, True), outcome


def gw(inst: Any, name: str, command: dict[str, Any], *, rollback: bool = False) -> dict[str, Any]:
    """One call of `m05_vbc_<name>(jsonb)` as the runtime role (committed unless `rollback`).
    Returns {"outcome": "success", "value": <jsonb>} or {"outcome": "error", sqlstate, message}."""
    statement = sql.SQL("SELECT {}.{}(%s::jsonb)").format(
        sql.Identifier(inst.schema), sql.Identifier(f"m05_vbc_{name}"))
    with psycopg.connect(inst.ids.logins[sa.RUNTIME], autocommit=True) as conn:
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(sa.RUNTIME)))
        try:
            with conn.transaction(force_rollback=rollback):
                conn.execute("SELECT set_config('app.tenant_id', %s, true)", (inst.tenant_id,))
                row = conn.execute(statement, (json.dumps(command),)).fetchone()
            return {"outcome": "success", "value": None if row is None else row[0]}
        except psycopg.Error as error:
            return {"outcome": "error", "sqlstate": error.sqlstate,
                    "message": error.diag.message_primary}


def is_skeleton(outcome: dict[str, Any]) -> bool:
    return (outcome.get("outcome") == "error" and outcome.get("sqlstate") == "P0001"
            and outcome.get("message") == SKELETON)


# the VB1 database helpers apply unchanged to a vbc tenant
as_role = v.as_role
q = v.q
OWNER: Final = v.OWNER


# =================================================================================================
# The shared Translator contract (see the module docstring)
# =================================================================================================

# --- synthetic configuration (invented identifiers; lines and credentials seeded by vb1_support) -

ORG: Final = "00000000-0000-4000-8000-00000000a001"
OTHER_ORG: Final = "00000000-0000-4000-8000-00000000a0ff"
ASSIST_A1: Final = "00000000-0000-4000-8000-00000000b0a1"
ASSIST_B1: Final = "00000000-0000-4000-8000-00000000b0b1"
UNKNOWN_ASSIST: Final = "00000000-0000-4000-8000-00000000b0ff"
PHONE_A1: Final = "00000000-0000-4000-8000-00000000c0a1"
PHONE_B1: Final = "00000000-0000-4000-8000-00000000c0b1"
OTHER_PHONE: Final = "00000000-0000-4000-8000-00000000c0ff"
LINE_A1: Final = "LINE-A1"
LINE_B1: Final = "LINE-B1"
CALLER: Final = v.PATIENTS_A[0][1]  # synthetic patient P1 of clinic A
DOB_OK: Final = v.PATIENTS_A[0][3]
NOW: Final = "2027-03-15T13:00:00Z"  # vb1_support.FakeClock's start, as a gateway `now`
assert v.LINES[LINE_A1] == v.CLINIC_A and v.LINES[LINE_B1] == v.CLINIC_B


@dataclass(frozen=True)
class AssistantRoute:
    line_id: str
    clinic_id: str
    phone_number_id: str | None
    token_sha256: str


@dataclass(frozen=True)
class VbcSettings:
    org_id: str
    assistants: dict[str, AssistantRoute]


def settings(*, token_a: str | None = None) -> VbcSettings:
    """The two test assistants; `token_a` replaces assistant A1's credential hash (a
    misconfigured line token)."""
    tok_a = token_a if token_a is not None else v.sha(v.TOKENS["CRED-A"])
    return VbcSettings(ORG, {
        ASSIST_A1: AssistantRoute(LINE_A1, v.CLINIC_A, PHONE_A1, tok_a),
        ASSIST_B1: AssistantRoute(LINE_B1, v.CLINIC_B, PHONE_B1, v.sha(v.TOKENS["CRED-B"])),
    })


DISPLAY_MAP: Final = {"providers": {"PR-1": v.PROVIDER_DISPLAY, "PR-B": "Dr. Synthetic B"},
                      "locations": {"L-1": v.LOCATION_DISPLAY, "L-B": "Synthetic Clinic B"}}


# --- Vapi-shaped messages (provider facts section 1) ---------------------------------------------


def new_call() -> str:
    return str(uuid.uuid4())


def pcid(call_id: str, org: str = ORG) -> str:
    """The VB1 provider_call_id of a vbc call."""
    return f"vapi:{org}:{call_id}"


def envelope(kind: str | None, call_id: str, assistant: str = ASSIST_A1, *,
             org: str = ORG, phone: str | None = PHONE_A1, customer: str | None = CALLER,
             call_customer: str | None = CALLER) -> dict[str, Any]:
    """`phone`, `customer` (`message.customer.number`) and `call_customer`
    (`message.call.customer.number`): None OMITS that member (its whole `customer` object)."""
    call: dict[str, Any] = {"id": call_id, "orgId": org, "assistantId": assistant}
    if call_customer is not None:
        call["customer"] = {"number": call_customer}
    if phone is not None:
        call["phoneNumberId"] = phone
    msg: dict[str, Any] = {"call": call}
    if customer is not None:
        msg["customer"] = {"number": customer}
    msg["timestamp"] = 1_800_000_000_000
    if kind is not None:
        msg["type"] = kind
    return msg


def tool_calls(call_id: str, entries: list[tuple[str, str, dict[str, Any]]],
               assistant: str = ASSIST_A1, **kw: Any) -> dict[str, Any]:
    """A `tool-calls` message; `entries` are (toolCallId, tool name, arguments) in list order."""
    msg = envelope("tool-calls", call_id, assistant, **kw)
    msg["toolCallList"] = [{"id": tc, "type": "function",
                            "function": {"name": name, "arguments": args}}
                           for tc, name, args in entries]
    return msg


def status_update(call_id: str, status: str, assistant: str = ASSIST_A1,
                  **kw: Any) -> dict[str, Any]:
    msg = envelope("status-update", call_id, assistant, **kw)
    msg["status"] = status
    return msg


def status_ended(call_id: str, assistant: str = ASSIST_A1, **kw: Any) -> dict[str, Any]:
    return status_update(call_id, "ended", assistant, **kw)


def end_report(call_id: str, ended_reason: str | None, assistant: str = ASSIST_A1,
               **kw: Any) -> dict[str, Any]:
    """An `end-of-call-report`; `ended_reason=None` omits `endedReason`."""
    msg = envelope("end-of-call-report", call_id, assistant, **kw)
    if ended_reason is not None:
        msg["endedReason"] = ended_reason
    return msg


def request_digest(name: str, args: dict[str, Any]) -> str:
    canonical = json.dumps({"arguments": args, "name": name}, sort_keys=True,
                           separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


# --- replies -------------------------------------------------------------------------------------


def result(reply: dict[str, Any], tool_call_id: str, name: str | None = None) -> str:
    """The flat `result` string of the one `results` entry for `tool_call_id` (and, when given,
    its `name`)."""
    assert set(reply) == {"results"}, f"a tool-calls reply has only `results`: {reply!r}"
    entries = [e for e in reply["results"] if e.get("toolCallId") == tool_call_id]
    assert len(entries) == 1, f"expected one result for {tool_call_id}, got {reply!r}"
    if name is not None:
        assert entries[0].get("name") == name, f"result {tool_call_id}: {entries[0]!r}"
    text = entries[0].get("result")
    assert isinstance(text, str), f"result for {tool_call_id} is not a flat string: {text!r}"
    return text


def only_result(reply: dict[str, Any], tool_call_id: str, name: str) -> str:
    """`result()` for a single-entry request: the reply has exactly that one entry."""
    assert set(reply) == {"results"}, reply
    assert [e.get("toolCallId") for e in reply["results"]] == [tool_call_id], reply
    return result(reply, tool_call_id, name)


async def handle(t: Any, message: dict[str, Any]) -> dict[str, Any]:
    """`t.handle(message)`, with the skeleton's NotImplementedError reported as SCAFFOLDING."""
    try:
        out = await t.handle(message)
    except NotImplementedError as error:
        pytest.fail(f"SCAFFOLDING at red: Translator.handle raised NotImplementedError({error})")
    assert isinstance(out, dict), out
    return out


# --- gateway commands ----------------------------------------------------------------------------


def call_key(call_id: str, clinic: str = v.CLINIC_A, *, org: str = ORG,
             now: str = NOW) -> dict[str, Any]:
    return {"provider": "vapi", "org_id": org, "call_id": call_id, "clinic_id": clinic,
            "now": now}


def tool_key(call_id: str, tool_call_id: str, clinic: str = v.CLINIC_A, *, org: str = ORG,
             now: str = NOW) -> dict[str, Any]:
    return {**call_key(call_id, clinic, org=org, now=now), "tool_call_id": tool_call_id}


def seed_binding(inst: Any, call_id: str, *, state: str = "BOUND", clinic: str = v.CLINIC_A,
                 line: str = LINE_A1, assistant: str = ASSIST_A1,
                 phone: str | None = PHONE_A1, end_kind: str | None = None,
                 end_result_kind: str | None = None, end_attempts: int = 0,
                 report_kind: str | None = None) -> None:
    """A binding row by owner DML (gateway rows: the gateway under test is the subject)."""
    out = as_role(inst, OWNER,
                  "INSERT INTO {schema}.m05_vbc_calls (provider, org_id, call_id, assistant_id,"
                  " phone_number_id, line_id, clinic_id, state, end_kind, end_result_kind,"
                  " end_attempts, report_kind, report_at, created_at, last_event_at, updated_at)"
                  " VALUES ('vapi', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,"
                  " CASE WHEN %s::text IS NULL THEN NULL ELSE %s::timestamptz END, %s, %s, %s)",
                  (ORG, call_id, assistant, phone, line, clinic, state, end_kind, end_result_kind,
                   end_attempts, report_kind, report_kind, NOW, NOW, NOW, NOW))
    assert out["outcome"] == "success", out


# --- ports and seams -----------------------------------------------------------------------------


class VbcGateways:
    """The vbc gateway port over real committed runtime-role calls of `m05_vbc_<name>` (one
    transaction per call); a SQL error raises `vb1_support.GatewayError`."""

    def __init__(self, inst: Any) -> None:
        self.inst = inst
        self.calls: list[str] = []
        #: every (gateway, command) attempted, a deep copy (v1r24: the publish `lead` member)
        self.commands: list[tuple[str, dict[str, Any]]] = []

    async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(gateway)
        self.commands.append((gateway, json.loads(json.dumps(command))))
        out = await asyncio.to_thread(gw, self.inst, gateway.removeprefix("m05_vbc_"), command)
        if out["outcome"] != "success":
            raise v.GatewayError(out.get("sqlstate"), out.get("message"))
        value = out["value"]
        return value if isinstance(value, dict) else {"value": value}


LOST_ACK_MESSAGE: Final = "simulated lost acknowledgement"


class LostAckGateways:
    """A vbc gateway port wrapper with a one-shot LOST ACKNOWLEDGEMENT (the vbc mirror of VB1's
    `FaultGateways(mode="after")`): the first call of `m05_vbc_<name>` makes the REAL committed
    call through `inner`, records `(gateway, command, value)` in `lost`, then raises
    `ConnectionError(LOST_ACK_MESSAGE)` (a transport-style failure, not a `GatewayError`: the
    commit outcome is unknown to the caller). Later calls of any gateway pass through unchanged.
    `calls` is `inner.calls` (every gateway attempted, in order)."""

    def __init__(self, inner: VbcGateways, *, name: str = "publish_offers",
                 mode: str = "after") -> None:
        assert mode == "after", f"unsupported lost-ack mode {mode!r}"
        self.inner = inner
        self.inst = inner.inst
        self.gateway = f"m05_vbc_{name}"
        self.mode = mode
        self.armed = True
        self.lost: list[tuple[str, dict[str, Any], dict[str, Any]]] = []

    @property
    def calls(self) -> list[str]:
        return self.inner.calls

    @property
    def commands(self) -> list[tuple[str, dict[str, Any]]]:
        return self.inner.commands

    async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]:
        snapshot = json.loads(json.dumps(command))
        value = await self.inner.call(gateway, command)
        if self.armed and gateway == self.gateway:
            self.armed = False
            self.lost.append((gateway, snapshot, value))
            raise ConnectionError(LOST_ACK_MESSAGE)
        return value


class FaultGateways(v.DbGateways):
    """VB1 gateways with one-shot faults per gateway (the P1 completion-probe pattern): "before"
    raises a connection error without calling (nothing committed); "after" makes the real
    committed call, then loses the response; "bad_token" makes the real call with an unknown
    credential hash (VB1 refuses it). `commands` records every (gateway, command) attempted."""

    def __init__(self, inst: Any) -> None:
        super().__init__(inst)
        self.plan: dict[str, str] = {}
        self.commands: list[tuple[str, dict[str, Any]]] = []

    async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]:
        self.commands.append((gateway, json.loads(json.dumps(command))))
        mode = self.plan.pop(gateway, None)
        if mode == "before":
            self.calls.append(gateway + ":lost-before")
            raise v.GatewayError("08006", "connection failure")
        if mode == "bad_token":
            command = {**command, "auth": {**command["auth"],
                                           "token_sha256": v.sha("vbc-wrong-line-token")}}
        out = await super().call(gateway, command)
        if mode == "after":
            self.calls.append(gateway + ":lost-after")
            raise v.GatewayError("08006", "connection failure")
        return out


class VbcPauses(v.Pauses):
    """`vb1_support.Pauses` for the Translator's own seam (`vbc_contract.PAUSE_POINTS`):
    `hold(name)` blocks there until `release(name)`; `kill(name)` raises `v.WorkerKilled` there;
    `on(name, fn)` runs a callback there. `seen` records every point reached. `release` of a point
    not held is a no-op, so cleanup can call `release_all()`."""

    def hold(self, name: str) -> None:
        assert name in PAUSE_POINTS, f"unpinned vbc pause point {name!r}"
        super().hold(name)

    def kill(self, name: str) -> None:
        assert name in PAUSE_POINTS, f"unpinned vbc pause point {name!r}"
        super().kill(name)

    def release(self, name: str) -> None:
        ev = self._hold.pop(name, None)
        if ev is not None:
            ev.set()

    def release_all(self) -> None:
        for name in list(self._hold):
            self.release(name)

    async def __call__(self, name: str) -> None:
        assert name in PAUSE_POINTS, f"unpinned vbc pause point {name!r}"
        self.seen.append(name)
        if name in self._on:
            res = self._on[name]()
            if hasattr(res, "__await__"):
                await res
        if name in self._kill:
            raise v.WorkerKilled(name)
        if name in self._hold:
            self._reached[name].set()
            await self._hold[name].wait()


def translator(gateways: Any, vb1: Any, clock: Callable[[], Any], *,
               settings_: VbcSettings | None = None, pause: Any = None) -> Any:
    """A Translator under the shared contract (default `settings()` and `DISPLAY_MAP`)."""
    from haloflow.m05.vbc_vapi import Translator

    return Translator(gateways, vb1, settings=settings_ if settings_ is not None else settings(),
                      display_map=DISPLAY_MAP, clock=clock, pause=pause)


class LockBarrier(v.RowLockBarrier):
    """`v.RowLockBarrier` over an arbitrary lock-taking statement on the admin login, held in an
    open transaction; `rollback=True` ends it with ROLLBACK (an uncommitted same-key insert)."""

    def __init__(self, inst: Any, statement: str, params: tuple[Any, ...] = (), *,
                 rollback: bool = False, expect_row: bool = False) -> None:
        self.conn = psycopg.connect(inst.ids.admin)
        self.pid = int(self.conn.execute("SELECT pg_backend_pid()").fetchone()[0])  # type: ignore[index]
        cur = self.conn.execute(sql.SQL(statement.replace("{schema}", inst.schema)), params)  # type: ignore[arg-type]
        if expect_row:
            assert cur.fetchone() is not None, "barrier: row not found"
        self.inst = inst
        self._rollback = rollback

    def release(self) -> None:
        if not self.conn.closed:
            if self._rollback:
                self.conn.rollback()
            else:
                self.conn.commit()
            self.conn.close()

    close = release


def binding_lock(inst: Any, call_id: str) -> LockBarrier:
    """The binding row held FOR UPDATE: every m05_vbc_claim (FOR SHARE) and end (FOR UPDATE) of
    the call blocks behind it until `release()`."""
    return LockBarrier(inst, "SELECT 1 FROM {schema}.m05_vbc_calls WHERE provider = 'vapi'"
                       " AND org_id = %s AND call_id = %s FOR UPDATE", (ORG, call_id),
                       expect_row=True)
