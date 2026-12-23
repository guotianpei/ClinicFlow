"""vbc P1a binding and lifecycle (design v1r3 C2, section 2b, section 3): E1, E2, B1-B7, N1-N8,
N5b, N9a, N9b, N9c, N9d. FROZEN CANDIDATE, written tests-first. SYNTHETIC ONLY.

Every case drives the system the way production will: Vapi-shaped `message` dicts (the object
the listener hands to its handler) go into `Translator.handle`, and `end_sweep` / `idle_sweep`
are called directly. Underneath is the REAL, UNCHANGED VB1 `VoiceBookingService` (a subclass here
only RECORDS each request method's reply; it changes nothing) over real committed runtime-role
gateway calls, on a vbc-provisioned tenant (`vbc_support.t_vbc_install`, t252), with the VB1
simulator. Each case asserts at its own step: the binding row (`m05_vbc_calls`: state, end_kind,
end_result_kind, end_attempts, report columns), the ledger row where relevant, the VB1 session
row / items / operations, and the appointment count.

Interface assumptions
---------------------
The Translator interface (constructor and ports, settings, message and reply shapes, tool
arguments, provider_call_id / client_op_id, gateway command and returned-value shapes) is the ONE
shared contract stated in `vbc_support`'s module docstring and built by its helpers
(`settings`, `tool_calls` / `status_ended` / `end_report`, `result`, `VbcGateways`,
`FaultGateways`, `VbcPauses`, `translator`, `call_key`). The pause points are
`vbc_contract.PAUSE_POINTS`; this file uses `before_claim`, `after_claim`, `after_effect` and
`before_end_begin`.
Additional assumptions specific to this file:
- A VB1 reply becomes the `text` field of VB1's reply body.
- Envelope violation (E2): `handle` RAISES `ValueError` (the listener answers 400 as for
  `parse_strict`). Authority refusal (B1, B3, B5) and binding conflict: RAISES an exception
  (any type other than `NotImplementedError`); nothing is created.
- The caller-number source, the verify / decline / handoff arguments and their VB1 dispatch are
  the shared contract's (v1r23); B8-B10 and V1-V4 pin them.
- A book option that is not in the binding's current generation is answered `LATEST_TEXT` with
  no VB1 book call.
- `report_kind` stores the report's `endedReason` verbatim (no case here pins the value stored
  for a MISSING reason); `report_at` is set with it; `ended_status_at` is set by
  `status-update ended`.
- `end_sweep()` re-calls VB1 `end(end_kind)` for each ENDING row last attempted >= 60 s ago and
  returns how many rows it attempted; `idle_sweep()` moves a BOUND row with no event for 30 min
  to ENDING and ends it with `disconnect`, returning how many rows it swept.
- N5 "wrong line token": injected at the VB1 gateway boundary (the end command's
  `auth.token_sha256` replaced by a hash VB1 does not know), so VB1 RETURNS 401
  `UNAUTHENTICATED` from `end` without depending on whether attach re-opens the session.

Case list (expected red outcome: the Translator stub raises `NotImplementedError("VBC
skeleton")` from `handle`; `handle_` turns that into an explicit `SCAFFOLDING at red` failure)
-----------------------------------------------------------------------------------------------
- E1 unlisted types (`assistant-request`, `transcript`, unknown, missing) answer `{}`, 0
  bindings, 0 sessions, no VB1 call. Red: SCAFFOLDING.
- E2 missing / malformed call.id, orgId, assistant id, malformed phoneNumberId, for each
  allowed type: `ValueError`, nothing created; the `message.assistant.id` fallback is accepted
  (control). Red: SCAFFOLDING (NotImplementedError is not the ValueError refusal).
- B1 wrong orgId, unknown assistantId, phoneNumberId not the assistant's: refused, nothing
  created. Red: SCAFFOLDING.
- B2 the first event of each allowed type creates one binding; all six orders of tool-call,
  status-update ended and report give one binding and one session. Red: SCAFFOLDING.
- B3 same call id presented later with an assistant of ANOTHER clinic: refused; binding
  unchanged; one session in clinic A, none in clinic B. Red: SCAFFOLDING.
- B4 two concurrent conflicting first events held on an uncommitted same-key insert
  (pg_blocking_pids shows both binds waiting): one binding, one refusal, one session total.
  Red: SCAFFOLDING (the barrier sees 0 of 2 blocked: the stub never reaches SQL).
- B5 same call, same clinic, a different phoneNumberId: refused; binding phone unchanged; one
  session. Red: SCAFFOLDING.
- B6 tool arguments carrying session_id, call_id, clinic_id, provider_call_id, handle or slot_ref:
  refused with no VB1 call; VB1 state unchanged. Red: SCAFFOLDING.
- B7 calls A and B at one clinic: B cannot reach A's session or options (book(1) on B is
  `LATEST_TEXT`, 0 operations anywhere; A's own book still works). Red: SCAFFOLDING.
- B8[message-only | call-only | message-empty-falls-back | both-differ | both-differ-reversed]
  (v1r23, Codex 57805b99 F3) `lookup` identifies exactly message.customer.number, else
  message.call.customer.number; the recorded identify argument, one patient search and the
  reply are asserted. Red: SCAFFOLDING.
- B9 (F3) no caller number at all: no identify, no patient search, one VB1
  handoff(unknown_caller), CALLBACK_TEXT, PENDING_STAFF with one unknown_caller item, ledger
  DONE, pure replay. Red: SCAFFOLDING.
- B10 (F3) absent phoneNumberId binds with phone_number_id NULL and serves lookup / verify; a
  later foreign phoneNumberId on that call is still refused. Red: SCAFFOLDING.
- V1 (F1) decline: VB1 decline -> end(declined), DECLINED, SESSION_ENDED text, no item, pure
  replay. Red: SCAFFOLDING.
- V2 (F1) handoff: one H1 with staff_request, the model reason reaches no VB1 command,
  CALLBACK_TEXT, PENDING_STAFF with one staff_request item, pure replay. Red: SCAFFOLDING.
- V3[declined | new_patient] (F1) verify alternatives: internal verify_record kind
  VERIFY_DECLINED / NEW_PATIENT, public HANDOFF + CALLBACK_TEXT, PENDING_STAFF with one item
  (verification_declined / new_patient), no H1, pure replay. Red: SCAFFOLDING.
- V4 (F1) malformed verify / decline arguments (incl. 1 / 1.0 for true) never reach VB1; the
  session stays OPEN; a well-formed verify still works. Red: SCAFFOLDING.
- N1 report reasons map to end kinds (done / disconnect), and no other kind ever reaches VB1.
  Red: SCAFFOLDING.
- N2 status-update ended first: ENDING observed while VB1 `end(disconnect)` runs, then ENDED
  with SESSION_ENDED; a later report only sets the report columns. Red: SCAFFOLDING.
- N2 CHECK (own row, no Translator): direct SQL `state='REPORTED'` on a binding row violates the
  CHECK (23514) and the row is unchanged. CONTROL: passes at red (t239 has the CHECK).
- N3 report first, then a late status-update ended: one VB1 end (`done`), state never moves
  back. Red: SCAFFOLDING.
- N4 duplicate report / duplicate status-update: one VB1 end each. Red: SCAFFOLDING.
- N5 [lost_before, lost_after, pending_h2_fault, refusal_bad_token]: at the fault step the
  binding is ENDING, end_result_kind null, end_attempts 1, VB1 state as P-E1/P-E2/P-E3, and a
  direct `m05_vbc_end_done(TEMPORARILY_UNAVAILABLE)` is refused VBC_NOT_COMPLETE; after the fault
  clears, `end_sweep` gives ENDED with the predicate kind, a terminal VB1 status and exactly one
  item where a reason was pending. Red: SCAFFOLDING.
- N5 direct (no Translator): `m05_vbc_end_done` with each non-predicate kind on an ENDING row is
  refused P0001 VBC_NOT_COMPLETE and the row is unchanged. Red: SEMANTIC (P0001 "VBC skeleton"
  instead of VBC_NOT_COMPLETE).
- N5b repeated end after ENDED (status, report, sweep): no VB1 call, state unchanged. Red:
  SCAFFOLDING.
- N6 no event for 30 min (controlled clock): not swept at 29 min, swept to `disconnect` after
  30 min. Red: SCAFFOLDING.
- N7 tools after end: a new tool after status-ended and after a report is refused
  (`ENDED_TEXT`, stored DONE, no VB1 call); the pre-end DONE key replays; a duplicate post-end
  tool gives the same stored refusal. Red: SCAFFOLDING.
- N8 [end_first, tool_first] concurrent end vs new tool on the binding row (pg_blocking_pids
  shows the FOR UPDATE / FOR SHARE waits): the outcome matches the order. Red: SCAFFOLDING.
- N9a vbc book CLAIMED and held before its VB1 call; end commits first (SESSION_ENDED, ENDED);
  release: VB1 book reply exactly (409, SESSION_CLOSED), 0 VB1 operations, 0 appointments,
  ledger DONE, model reply `ENDED_TEXT`. Red: SCAFFOLDING.
- N9b book held at VB1 `after_intent`; end gives END_RECORDED (binding ENDED with
  END_RECORDED, VB1 BOOKING with end_requested); release: OP_BOOKED, BOOKED_VERIFIED, ledger DONE
  with VB1's text, exactly 1 operation (pinned client_op_id) and 1 appointment; a later report
  calls nothing; a direct VB1 end now answers BOOKED. This is the NO-CRASH control for N9c.
  Red: SCAFFOLDING.
- N9c (the N9b takeover-after-crash sentence; C2 "Tools after end", C3 "Rule for book") the N9b
  interleaving with the book's worker killed at the vbc `after_effect` point (VB1 book returned
  OP_BOOKED after its own finalisation; `m05_vbc_finish` never called). Asserted at each step:
  after B1 and after end as N9b; after the kill the ledger row is CLAIMED with the old token, no
  reply, one operation (pinned client_op_id), one appointment, binding ENDED/END_RECORDED. The
  vbc lease expires on the injected clock (the VB1 operation is terminal: no VB1 lease applies);
  the SAME tool_call_id and arguments are redelivered to a fresh worker: not refused by the
  new-tool end guard (no `ENDED_TEXT`), one VB1 B1 with the same client_op_id and byte-equal
  handle / canonical / digest (no CHANGED_PAYLOAD), VB1's R8 replay (200 OP_BOOKED with the
  stored operation response bytes, `vb_booking.py:1241-1271`), no handoff; still one operation
  and one appointment; ledger DONE with that text and the unchanged stored payload; binding row
  unchanged (ENDED, END_RECORDED); the old token's finish returns VBC_FENCED with the stored
  reply and changes nothing; a further redelivery replays with no VB1 call; a NEW tool_call_id
  is still refused `ENDED_TEXT` (control). Red: SCAFFOLDING.
- N9d (the N9a crash variant) the book's worker killed at `after_claim` (vbc CLAIMED, no VB1
  call); end gives SESSION_ENDED (binding ENDED, VB1 ABANDONED); lease expiry; redelivery of
  the same tool_call_id: the takeover reaches VB1 (one B1 with the pinned client_op_id and the
  stored payload's offer handle), VB1 refuses 409 SESSION_CLOSED; 0 operations, 0
  appointments; ledger DONE `ENDED_TEXT`; binding unchanged; the old token's finish is FENCED.
  Red: SCAFFOLDING.

The ledger file's R5 and the conversation file's T3b cover the book takeover with the binding
still BOUND; the takeover after the binding has ENDED is N9c / N9d here.
"""

from __future__ import annotations

import asyncio
import hashlib
import itertools
import json
from collections.abc import Awaitable, Callable, Coroutine, Iterator
from dataclasses import dataclass
from typing import Any, Final

import m02_support
import pytest
import vb1_support as v
import vbc_support as w

from haloflow.m05 import vb_text
from haloflow.m05.vb_booking import Reply, VoiceBookingService
from haloflow.m05.vbc_contract import (
    END_DONE,
    ENDED_TEXT,
    HOLDING_TEXT,
    LATEST_TEXT,
    LEASE_S,
    PAUSE_POINTS,
    VBC_BINDING_CONFLICT,
    VBC_FENCED,
    VBC_NOT_COMPLETE,
    client_op_id,
)
from haloflow.m05.vbc_vapi import Translator

pytestmark = pytest.mark.postgres

# --- synthetic configuration: the shared contract's values (vbc_support) -------------------------

ORG: Final = w.ORG
OTHER_ORG: Final = w.OTHER_ORG
ASSIST_A1: Final = w.ASSIST_A1
ASSIST_B1: Final = w.ASSIST_B1
UNKNOWN_ASSIST: Final = w.UNKNOWN_ASSIST
PHONE_A1: Final = w.PHONE_A1
PHONE_B1: Final = w.PHONE_B1
OTHER_PHONE: Final = w.OTHER_PHONE
DOB_OK: Final = w.DOB_OK
REASON: Final = "staff_request"
H2: Final = "m05_vb_handoff_process"
E: Final = "m05_vb_session_end"
NON_PREDICATE_KINDS: Final = ("TEMPORARILY_UNAVAILABLE", "HANDOFF_QUEUED", "BOOKING_IN_PROGRESS",
                              "VERIFIED", "VERIFY_REQUIRED", "UNAUTHENTICATED", "SESSION_CLOSED")
BINDING_COLS: Final = ("state", "end_kind", "end_result_kind", "end_attempts", "report_kind",
                       "report_at", "ended_status_at", "session_id", "assistant_id", "line_id",
                       "clinic_id", "phone_number_id")
B1_GW: Final = "m05_vb_book_intent"
H1_GW: Final = "m05_vb_handoff_request"
assert {"before_claim", "after_claim", "after_effect", "before_end_begin"} <= set(PAUSE_POINTS)

# --- ports ---------------------------------------------------------------------------------------


class RecordingService(VoiceBookingService):
    """The unchanged VB1 service; each request method's reply is recorded (nothing altered).
    `on_end` (optional) runs just before `end` is delegated, to observe the vbc row there."""

    def __init__(self, *args: Any, **kw: Any) -> None:
        super().__init__(*args, **kw)
        self.replies: list[tuple[str, Reply]] = []
        self.on_end: Callable[[], Any] | None = None
        #: the `phone` argument of every `identify` call, in order (v1r23 B8 / B9)
        self.identified: list[str] = []

    def of(self, method: str) -> list[Reply]:
        return [r for m, r in self.replies if m == method]

    async def open_session(self, auth: Any, provider_call_id: str,
                           body_clinic_id: str | None = None) -> Reply:
        r = await super().open_session(auth, provider_call_id, body_clinic_id)
        self.replies.append(("open_session", r))
        return r

    async def identify(self, auth: Any, session_id: str, phone: str) -> Reply:
        self.identified.append(phone)
        r = await super().identify(auth, session_id, phone)
        self.replies.append(("identify", r))
        return r

    async def verify(self, auth: Any, session_id: str, verifier_input: dict[str, Any]) -> Reply:
        r = await super().verify(auth, session_id, verifier_input)
        self.replies.append(("verify", r))
        return r

    async def offers(self, auth: Any, session_id: str, visit_type_id: str,
                     window_days: int = 14) -> Reply:
        r = await super().offers(auth, session_id, visit_type_id, window_days)
        self.replies.append(("offers", r))
        return r

    async def book(self, auth: Any, session_id: str, client_op_id: str, offer_handle: str,
                   fields: dict[str, str]) -> Reply:
        r = await super().book(auth, session_id, client_op_id, offer_handle, fields)
        self.replies.append(("book", r))
        return r

    async def decline(self, auth: Any, session_id: str) -> Reply:
        r = await super().decline(auth, session_id)   # VB1 delegates to `end` (recorded too)
        self.replies.append(("decline", r))
        return r

    async def handoff(self, auth: Any, session_id: str, reason: str) -> Reply:
        r = await super().handoff(auth, session_id, reason)
        self.replies.append(("handoff", r))
        return r

    async def end(self, auth: Any, session_id: str, kind: str) -> Reply:
        if self.on_end is not None:
            res = self.on_end()
            if hasattr(res, "__await__"):
                await res
        r = await super().end(auth, session_id, kind)
        self.replies.append(("end", r))
        return r


@dataclass
class Rig:
    inst: Any
    sim: Any
    clock: v.FakeClock
    settings: w.VbcSettings
    vb1: RecordingService
    vb1_gws: w.FaultGateways
    vbc_gws: w.VbcGateways
    t: Translator
    pause: w.VbcPauses
    vb1_pause: v.Pauses


def rig(inst: Any, sim: Any, clock: v.FakeClock, settings: w.VbcSettings | None = None,
        worker: str = "w1") -> Rig:
    vb1_pause = v.Pauses()
    gws = w.FaultGateways(inst)
    vb1 = RecordingService(gws, sim, worker_id=worker, clock=clock, pause=vb1_pause)
    pause = w.VbcPauses()
    vbc_gws = w.VbcGateways(inst)
    s = settings if settings is not None else w.settings()
    t = w.translator(vbc_gws, vb1, clock, settings_=s, pause=pause)
    return Rig(inst, sim, clock, s, vb1, gws, vbc_gws, t, pause, vb1_pause)


# --- fixtures ------------------------------------------------------------------------------------


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[w.VbcInstall]:
    yield from w.t_vbc_install(request, m02_ids, m05_reset)


@pytest.fixture
def sim() -> Any:
    return v.simulator("athena-sim")


@pytest.fixture
def clock() -> v.FakeClock:
    return v.FakeClock()


def run(scenario: Callable[[], Coroutine[Any, Any, None]]) -> None:
    asyncio.run(scenario())


# --- Vapi-shaped messages and replies: the shared builders (vbc_support) -------------------------

new_call = w.new_call
pcid = w.pcid
handle_ = w.handle


async def sweep_(fn: Callable[[], Awaitable[int]], label: str) -> int:
    try:
        return await fn()
    except NotImplementedError as error:
        pytest.fail(f"SCAFFOLDING at red: Translator.{label} raised NotImplementedError({error})")


async def refused(t: Translator, message: dict[str, Any], *,
                  exc: type[BaseException] = Exception) -> BaseException:
    try:
        out = await t.handle(message)
    except NotImplementedError as error:
        pytest.fail(f"SCAFFOLDING at red: Translator.handle raised NotImplementedError({error})")
    except Exception as error:  # noqa: BLE001 - the refusal under test
        assert isinstance(error, exc), f"expected {exc.__name__}, got {type(error).__name__}"
        return error
    raise AssertionError(f"expected a refusal, got reply {out!r}")


async def tool(r: Rig, call_id: str, tc: str, name: str, args: dict[str, Any],
               assistant: str = ASSIST_A1) -> str:
    reply = await handle_(r.t, w.tool_calls(call_id, [(tc, name, args)], assistant))
    return w.only_result(reply, tc, name)


async def tool_(r: Rig, call_id: str, tc: str, name: str, args: dict[str, Any],
                **kw: Any) -> str:
    """`tool()` with envelope options (`phone`, `customer`, `call_customer`; vbc_support)."""
    reply = await handle_(r.t, w.tool_calls(call_id, [(tc, name, args)], **kw))
    return w.only_result(reply, tc, name)


async def verified_call(r: Rig, call_id: str) -> str:
    """lookup then verify through the translator; returns the VB1 session id (VERIFIED)."""
    assert await tool(r, call_id, "tc-lookup", "lookup", {}) == vb_text.VERIFY_PROMPT_TEXT
    assert await tool(r, call_id, "tc-verify", "verify", {"dob": DOB_OK}) == \
        vb_text.VERIFIED_TEXT
    b = binding(r.inst, call_id)
    assert b is not None and b["state"] == "BOUND" and b["session_id"] is not None, b
    sid = str(b["session_id"])
    assert v.session_row(r.inst, sid)["status"] == "VERIFIED"
    return sid


async def offered_call(r: Rig, call_id: str) -> str:
    sid = await verified_call(r, call_id)
    text = await tool(r, call_id, "tc-avail", "availability", {"visit_type": "VT-1"})
    assert "1" in text and "handle" not in text.lower(), text
    return sid


# --- database observations -----------------------------------------------------------------------


def binding(inst: Any, call_id: str, org: str = ORG) -> dict[str, Any] | None:
    rows = v.q(inst, "SELECT state, end_kind, end_result_kind, end_attempts, report_kind,"
               " report_at, ended_status_at, session_id::text, assistant_id, line_id, clinic_id,"
               " phone_number_id FROM {schema}.m05_vbc_calls WHERE provider = 'vapi'"
               " AND org_id = %s AND call_id = %s", (org, call_id))
    assert len(rows) <= 1, rows
    return dict(zip(BINDING_COLS, rows[0], strict=True)) if rows else None


def n_bindings(inst: Any) -> int:
    return int(v.q(inst, "SELECT count(*) FROM {schema}.m05_vbc_calls")[0][0])


def n_sessions(inst: Any) -> int:
    return int(v.q(inst, "SELECT count(*) FROM {schema}.m05_vb_call_sessions")[0][0])


def sessions_of(inst: Any, provider_call_id: str) -> list[tuple[str, str]]:
    return [(str(a), str(b)) for a, b in v.q(
        inst, "SELECT session_id::text, clinic_id FROM {schema}.m05_vb_call_sessions"
        " WHERE provider_call_id = %s", (provider_call_id,))]


def n_ops(inst: Any) -> int:
    return int(v.q(inst, "SELECT count(*) FROM {schema}.m05_vb_operations")[0][0])


def ledger(inst: Any, call_id: str, tc: str) -> dict[str, Any] | None:
    rows = v.q(inst, "SELECT state, tool_name, reply_text, resolved_payload IS NOT NULL"
               " FROM {schema}.m05_vbc_tool_calls WHERE provider = 'vapi' AND org_id = %s"
               " AND call_id = %s AND tool_call_id = %s", (ORG, call_id, tc))
    assert len(rows) <= 1, rows
    if not rows:
        return None
    return dict(zip(("state", "tool_name", "reply_text", "has_payload"), rows[0], strict=True))


def ledger_claim(inst: Any, call_id: str, tc: str) -> dict[str, Any]:
    """The ledger row's claim columns (state, token, lease, payload, reply) for the takeover
    rows N9c / N9d."""
    rows = v.q(inst, "SELECT state, claim_token::text, lease_until, resolved_payload, reply_text"
               " FROM {schema}.m05_vbc_tool_calls WHERE provider = 'vapi' AND org_id = %s"
               " AND call_id = %s AND tool_call_id = %s", (ORG, call_id, tc))
    assert len(rows) == 1, rows
    return dict(zip(("state", "claim_token", "lease_until", "resolved_payload", "reply_text"),
                    rows[0], strict=True))


def b1_commands(r: Rig) -> list[dict[str, Any]]:
    """Every VB1 B1 (book intent) command this rig's VB1 attempted."""
    return [c for g, c in r.vb1_gws.commands if g == B1_GW]


def string_leaves(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from string_leaves(item)
    elif isinstance(value, list):
        for item in value:
            yield from string_leaves(item)


def old_token_finish_is_fenced(inst: Any, call_id: str, tc: str, dead_token: str,
                               stored: str) -> None:
    """The dead claimant's late finish: FENCED, returns the stored reply, overwrites nothing."""
    before = ledger_claim(inst, call_id, tc)
    late = w.gw(inst, "finish", {**w.tool_key(call_id, tc), "claim_token": dead_token,
                                 "reply_text": "late reply of the dead claimant"})
    assert late["outcome"] == "success", late
    assert late["value"] == {"outcome": VBC_FENCED, "reply_text": stored}, late
    assert ledger_claim(inst, call_id, tc) == before
    assert before["reply_text"] == stored


def appointments(sim: Any) -> int:
    return sum(len(sim.active_appointments(c)) for c in (v.CLINIC_A, v.CLINIC_B))


def assert_binding(inst: Any, call_id: str, **want: Any) -> dict[str, Any]:
    b = binding(inst, call_id)
    assert b is not None, f"no binding for {call_id}"
    got = {k: b[k] for k in want}
    assert got == want, f"binding {call_id}: expected {want}, got {got}"
    return b


def end_done(inst: Any, call_id: str, kind: str, clinic: str = v.CLINIC_A) -> dict[str, Any]:
    return w.gw(inst, "end_done", {**w.call_key(call_id, clinic), "kind": kind})


def vb1_end_kinds(r: Rig) -> list[str]:
    return [str(c["kind"]) for g, c in r.vb1_gws.commands if g == E]


LockBarrier = w.LockBarrier
binding_lock = w.binding_lock


# =================================================================================================
# E1, E2: recognised events and envelope validation
# =================================================================================================


def test_e1_unlisted_types_answer_empty_and_create_nothing(install: Any, sim: Any,
                                                           clock: Any) -> None:
    """E1. Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        for kind in ("assistant-request", "transcript", "vbc-unknown-type", None):
            reply = await handle_(r.t, w.envelope(kind, new_call()))
            assert reply == {}, f"{kind!r}: {reply!r}"
            assert (n_bindings(install), n_sessions(install)) == (0, 0), kind
            assert r.vb1.replies == [] and r.vb1_gws.calls == [], kind

    run(scenario)


def test_e2_envelope_violations_are_400_and_create_nothing(install: Any, sim: Any,
                                                           clock: Any) -> None:
    """E2. Red: SCAFFOLDING (NotImplementedError is not the ValueError refusal)."""
    def drop(path: tuple[str, ...]) -> Callable[[dict[str, Any]], None]:
        def f(m: dict[str, Any]) -> None:
            node = m
            for key in path[:-1]:
                node = node[key]
            node.pop(path[-1])
        return f

    def put(path: tuple[str, ...], value: str) -> Callable[[dict[str, Any]], None]:
        def f(m: dict[str, Any]) -> None:
            m[path[0]][path[1]] = value
        return f

    mutations: dict[str, Callable[[dict[str, Any]], None]] = {
        "no call.id": drop(("call", "id")),
        "no orgId": drop(("call", "orgId")),
        "no assistant id": drop(("call", "assistantId")),
        "malformed call.id": put(("call", "id"), "call-1"),
        "uppercase call.id": put(("call", "id"), "ABCDEF00-0000-4000-8000-0000000000AB"),
        "malformed orgId": put(("call", "orgId"), "org-1"),
        "malformed assistantId": put(("call", "assistantId"), ASSIST_A1[:-1]),
        "malformed phoneNumberId": put(("call", "phoneNumberId"), "+15550100001"),
    }
    builders: dict[str, Callable[[str], dict[str, Any]]] = {
        "tool-calls": lambda c: w.tool_calls(c, [("tc-1", "lookup", {})]),
        "status-update": lambda c: w.status_ended(c),
        "end-of-call-report": lambda c: w.end_report(c, "customer-ended-call"),
    }

    async def scenario() -> None:
        r = rig(install, sim, clock)
        for (kind, build), (label, mutate) in itertools.product(builders.items(),
                                                                mutations.items()):
            m = build(new_call())
            mutate(m)
            await refused(r.t, m, exc=ValueError)
            assert (n_bindings(install), n_sessions(install)) == (0, 0), (kind, label)
            assert r.vb1.replies == [], (kind, label)
        # control: the documented fallback message.assistant.id is accepted
        c = new_call()
        m = w.status_update(c, "in-progress")
        m["call"].pop("assistantId")
        m["assistant"] = {"id": ASSIST_A1}
        assert await handle_(r.t, m) == {}
        assert_binding(install, c, assistant_id=ASSIST_A1, clinic_id=v.CLINIC_A)

    run(scenario)


# =================================================================================================
# B1-B7: binding authority
# =================================================================================================


def test_b1_wrong_org_unknown_assistant_foreign_phone_refused(install: Any, sim: Any,
                                                              clock: Any) -> None:
    """B1. Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        cases = {
            "wrong orgId": w.tool_calls(new_call(), [("tc-1", "lookup", {})], org=OTHER_ORG),
            "unknown assistantId": w.tool_calls(new_call(), [("tc-1", "lookup", {})],
                                            UNKNOWN_ASSIST),
            "phone of another assistant": w.tool_calls(new_call(), [("tc-1", "lookup", {})],
                                                   phone=PHONE_B1),
            "unknown phone": w.status_ended(new_call(), phone=OTHER_PHONE),
        }
        for label, m in cases.items():
            await refused(r.t, m)
            assert (n_bindings(install), n_sessions(install)) == (0, 0), label
            assert r.vb1.replies == [], label

    run(scenario)


def test_b2_first_event_of_each_type_binds_once_in_any_order(install: Any, sim: Any,
                                                             clock: Any) -> None:
    """B2. Red: SCAFFOLDING."""
    events: dict[str, Callable[[str], dict[str, Any]]] = {
        "tool": lambda c: w.tool_calls(c, [(f"tc-{c[:4]}", "lookup", {})]),
        "status": lambda c: w.status_ended(c),
        "report": lambda c: w.end_report(c, "customer-ended-call"),
    }

    async def scenario() -> None:
        r = rig(install, sim, clock)
        for order in itertools.permutations(events):
            c = new_call()
            for i, name in enumerate(order):
                await handle_(r.t, events[name](c))
                b = assert_binding(install, c, assistant_id=ASSIST_A1, line_id="LINE-A1",
                                   clinic_id=v.CLINIC_A, phone_number_id=PHONE_A1)
                if i == 0:
                    assert b["session_id"] is not None, (order, b)
                    assert sessions_of(install, pcid(c)) == [(b["session_id"], v.CLINIC_A)]
            assert len(sessions_of(install, pcid(c))) == 1, order
        assert n_bindings(install) == 6 and n_sessions(install) == 6

    run(scenario)


def test_b3_same_call_with_another_clinics_assistant_conflicts(install: Any, sim: Any,
                                                               clock: Any) -> None:
    """B3. Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        c = new_call()
        assert await tool(r, c, "tc-1", "lookup", {}) == vb_text.VERIFY_PROMPT_TEXT
        before = binding(install, c)
        assert before is not None and before["clinic_id"] == v.CLINIC_A
        n_vb1 = len(r.vb1.replies)
        await refused(r.t, w.tool_calls(c, [("tc-2", "lookup", {})], ASSIST_B1, phone=PHONE_B1))
        await refused(r.t, w.status_ended(c, assistant=ASSIST_B1, phone=PHONE_B1))
        assert binding(install, c) == before
        assert sessions_of(install, pcid(c)) == [(before["session_id"], v.CLINIC_A)]
        assert v.q(install, "SELECT count(*) FROM {schema}.m05_vb_call_sessions"
                   " WHERE clinic_id = %s", (v.CLINIC_B,)) == [(0,)]
        assert len(r.vb1.replies) == n_vb1, "a conflicting event reached VB1"
        assert ledger(install, c, "tc-2") is None

    run(scenario)


@pytest.mark.parametrize("first_phone,second_phone", [("first-phone", None), (None, None)],
                         ids=["second-no-phone", "both-no-phone"])
def test_b3b_other_clinic_without_phone_number_id_conflicts(
        install: Any, sim: Any, clock: Any, first_phone: str | None,
        second_phone: str | None) -> None:
    """B3b (v1r27, green fault campaign M07a: B3-B5 always carry a conflicting phoneNumberId, so
    a binding that compared only the phone passed them). The same call from ANOTHER clinic's
    assistant WITHOUT call.phoneNumberId is still refused at the binding (VBC_BINDING_CONFLICT),
    whether or not the first event carried a phone; nothing changes and nothing reaches VB1."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        c = new_call()
        phone1 = PHONE_A1 if first_phone else None
        assert await tool_(r, c, "tc-1", "lookup", {}, phone=phone1) == vb_text.VERIFY_PROMPT_TEXT
        before = binding(install, c)
        assert before is not None and before["clinic_id"] == v.CLINIC_A
        assert before["phone_number_id"] == phone1
        n_vb1 = len(r.vb1.replies)
        error = await refused(r.t, w.tool_calls(c, [("tc-2", "lookup", {})], ASSIST_B1,
                                               phone=second_phone))
        assert str(error) == VBC_BINDING_CONFLICT, error
        assert binding(install, c) == before
        error = await refused(r.t, w.status_ended(c, assistant=ASSIST_B1, phone=second_phone))
        assert str(error) == VBC_BINDING_CONFLICT, error
        assert binding(install, c) == before
        assert sessions_of(install, pcid(c)) == [(before["session_id"], v.CLINIC_A)]
        assert len(r.vb1.replies) == n_vb1, "a conflicting event reached VB1"
        assert ledger(install, c, "tc-2") is None

    run(scenario)


def test_b4_concurrent_conflicting_first_events_one_binding(install: Any, sim: Any,
                                                            clock: Any) -> None:
    """B4. An uncommitted same-key insert on the admin login holds both binds (pg_blocking_pids
    shows 2 waiting); ROLLBACK lets them race; exactly one wins. Red: SCAFFOLDING (the stub
    Translator raises NotImplementedError before any bind reaches the database, so the barrier
    reports 0 of 2 blocked)."""
    async def scenario() -> None:
        c = new_call()
        ra, rb = rig(install, sim, clock, worker="wa"), rig(install, sim, clock, worker="wb")
        barrier = LockBarrier(
            install, "INSERT INTO {schema}.m05_vbc_calls (provider, org_id, call_id,"
            " assistant_id, line_id, clinic_id, created_at, last_event_at, updated_at)"
            " VALUES ('vapi', %s, %s, %s, 'LINE-A1', %s, now(), now(), now())",
            (ORG, c, ASSIST_A1, v.CLINIC_A), rollback=True)
        tasks: list[asyncio.Task[Any]] = []
        try:
            tasks = [asyncio.create_task(ra.t.handle(w.tool_calls(c, [("tc-a", "lookup", {})]))),
                     asyncio.create_task(rb.t.handle(w.tool_calls(c, [("tc-b", "lookup", {})],
                                                              ASSIST_B1, phone=PHONE_B1)))]
            try:
                await barrier.wait_for(2, timeout=10.0)
            except AssertionError:
                # a bind that already ended never blocked: surface its own error as the cause
                for t in tasks:
                    exc = t.exception() if t.done() and not t.cancelled() else None
                    if exc is not None:
                        raise exc from None
                raise
        finally:
            barrier.release()
        outs = await v.settle(*tasks)
        for o in outs:
            assert not isinstance(o, NotImplementedError), f"SCAFFOLDING at red: {o!r}"
        ok = [o for o in outs if isinstance(o, dict)]
        bad = [o for o in outs if isinstance(o, BaseException)]
        assert (len(ok), len(bad)) == (1, 1), outs
        b = binding(install, c)
        assert b is not None and b["clinic_id"] in (v.CLINIC_A, v.CLINIC_B), b
        assert n_bindings(install) == 1
        assert sessions_of(install, pcid(c)) == [(b["session_id"], b["clinic_id"])]
        assert n_sessions(install) == 1

    run(scenario)


def test_b5_same_call_same_clinic_other_phone_refused(install: Any, sim: Any,
                                                      clock: Any) -> None:
    """B5. Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        c = new_call()
        await handle_(r.t, w.tool_calls(c, [("tc-1", "lookup", {})]))
        before = assert_binding(install, c, phone_number_id=PHONE_A1)
        n_vb1 = len(r.vb1.replies)
        await refused(r.t, w.tool_calls(c, [("tc-2", "lookup", {})], phone=OTHER_PHONE))
        await refused(r.t, w.end_report(c, "customer-ended-call", phone=OTHER_PHONE))
        assert binding(install, c) == before
        assert len(sessions_of(install, pcid(c))) == 1 and n_sessions(install) == 1
        assert len(r.vb1.replies) == n_vb1

    run(scenario)


def test_b6_tool_arguments_with_identity_fields_refused(install: Any, sim: Any,
                                                        clock: Any) -> None:
    """B6. Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        c = new_call()
        sid = await offered_call(r, c)
        before = v.session_row(install, sid)
        injected: list[tuple[str, str, dict[str, Any]]] = [
            ("tc-x1", "availability", {"visit_type": "VT-1", "session_id": sid}),
            ("tc-x2", "lookup", {"call_id": c}),
            ("tc-x3", "verify", {"dob": DOB_OK, "clinic_id": v.CLINIC_B}),
            ("tc-x4", "lookup", {"provider_call_id": pcid(c)}),
            ("tc-x5", "book", {"option": 1, "handle": "h-synthetic"}),
            ("tc-x6", "book", {"option": 1, "slot_ref": "SLOT-NY-0001"}),
        ]
        for tc, name, args in injected:
            n_vb1, n_gw = len(r.vb1.replies), len(r.vb1_gws.calls)
            text = await tool(r, c, tc, name, args)
            assert (len(r.vb1.replies), len(r.vb1_gws.calls)) == (n_vb1, n_gw), \
                f"{tc} {name}{args} reached VB1"
            for echoed in (sid, c, pcid(c), v.CLINIC_B, "h-synthetic", "SLOT-NY-0001"):
                assert echoed not in text, f"{tc}: the refusal echoes {echoed!r}"
            assert text not in (vb_text.VERIFIED_TEXT, vb_text.VERIFY_PROMPT_TEXT), (tc, text)
        assert v.session_row(install, sid) == before
        assert n_ops(install) == 0 and appointments(sim) == 0

    run(scenario)


def test_b7_cross_call_cannot_reach_another_calls_session_or_options(install: Any, sim: Any,
                                                                     clock: Any) -> None:
    """B7. Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        ca, cb = new_call(), new_call()
        sid_a = await offered_call(r, ca)
        sid_b = await verified_call(r, cb)
        assert sid_a != sid_b
        assert binding(install, cb) is not None
        for option in (1, 2, 3):
            assert await tool(r, cb, f"tc-b-book-{option}", "book", {"option": option}) == \
                LATEST_TEXT
        assert n_ops(install) == 0 and appointments(sim) == 0
        assert v.session_row(install, sid_a)["status"] == "VERIFIED"
        assert v.session_row(install, sid_b)["status"] == "VERIFIED"
        # B's own availability does not disturb A's options; A's book books in A's session
        await tool(r, cb, "tc-b-avail", "availability", {"visit_type": "VT-1"})
        await tool(r, ca, "tc-a-book", "book", {"option": 1})
        assert [o["client_op_id"] for o in v.ops_of(install, sid_a)] == \
            [client_op_id(pcid(ca), "tc-a-book")]
        assert v.ops_of(install, sid_b) == []

    run(scenario)


# =================================================================================================
# v1r23 (Codex 57805b99 F1 / F3, ALIGN 571a1558): caller-number source, absent phoneNumberId,
# decline, handoff, verify declined / new_patient, argument shapes
# =================================================================================================

CALLBACK_TEXT: Final = v.CALLBACK_SENTENCE.format(callback=v.CALLBACK)
UNKNOWN_PHONE: Final = v.UNKNOWN_PHONE
VERIFY_GW: Final = "m05_vb_verify_record"


def h1_reasons(r: Rig) -> list[str]:
    """The `reason` of every VB1 H1 (handoff request) command this rig attempted."""
    return [str(c["reason"]) for g, c in r.vb1_gws.commands if g == H1_GW]


def verify_kinds(r: Rig) -> list[str]:
    """The result kind of every VB1 verify_record command (LOOKUP reads included), in order."""
    return [str(c["result"]["kind"]) for g, c in r.vb1_gws.commands if g == VERIFY_GW]


def item_reasons(inst: Any, sid: str) -> list[str]:
    return sorted(reason for reason, _d in v.items(inst, sid))


def session_id_of(inst: Any, call_id: str) -> str:
    b = binding(inst, call_id)
    assert b is not None and b["session_id"] is not None, b
    return str(b["session_id"])


async def replay_is_pure(inst: Any, sim: Any, clock: Any, call_id: str, tc: str, name: str,
                         args: dict[str, Any], stored: str, **kw: Any) -> None:
    """A redelivery of (tc, name, args) on a FRESH rig returns `stored` exactly, with no VB1
    call at all (no reply, no gateway command) and the ledger row unchanged."""
    before = ledger_claim(inst, call_id, tc)
    r2 = rig(inst, sim, clock, worker="w-replay")
    reply = await handle_(r2.t, w.tool_calls(call_id, [(tc, name, args)], **kw))
    assert w.only_result(reply, tc, name) == stored
    assert r2.vb1.replies == [] and r2.vb1_gws.commands == [], "a replay invoked VB1"
    assert ledger_claim(inst, call_id, tc) == before


@pytest.mark.parametrize("label,customer,call_customer,expected", [
    ("message-only", w.CALLER, None, w.CALLER),
    ("call-only", None, w.CALLER, w.CALLER),
    ("message-empty-falls-back", "", w.CALLER, w.CALLER),
    ("both-differ", w.CALLER, UNKNOWN_PHONE, w.CALLER),
    ("both-differ-reversed", UNKNOWN_PHONE, w.CALLER, UNKNOWN_PHONE),
])
def test_b8_lookup_caller_number_source_and_precedence(install: Any, sim: Any, clock: Any,
                                                        label: str, customer: str | None,
                                                        call_customer: str | None,
                                                        expected: str) -> None:
    """B8 (v1r23 F3). `lookup` calls VB1 `identify` with exactly `expected`:
    message.customer.number when it is a non-empty string, else message.call.customer.number.
    Single-source controls (message-only, call-only), the empty-string fallback, and both
    present with DIFFERENT numbers in both directions (the reversed case identifies the unknown
    number, so a call-first reader fails both directions). Asserted: the recorded identify
    argument, one adapter patient search, no handoff request, and the reply (P1 is clinic A's
    single candidate: VERIFY_PROMPT_TEXT, session OPEN; the unknown number: VB1's
    unknown-caller handoff, CALLBACK_TEXT, one unknown_caller item). Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        c = new_call()
        out = await tool_(r, c, "tc-lookup", "lookup", {}, customer=customer,
                          call_customer=call_customer)
        assert r.vb1.identified == [expected], (label, r.vb1.identified)
        assert sim.calls["search_patients"] == 1, label
        sid = session_id_of(install, c)
        if expected == w.CALLER:
            assert out == vb_text.VERIFY_PROMPT_TEXT, (label, out)
            assert v.session_row(install, sid)["status"] == "OPEN"
            assert h1_reasons(r) == [] and item_reasons(install, sid) == []
        else:
            assert out == CALLBACK_TEXT, (label, out)
            assert v.session_row(install, sid)["status"] == "PENDING_STAFF"
            assert item_reasons(install, sid) == ["unknown_caller"]
        row = ledger(install, c, "tc-lookup")
        assert row == {"state": "DONE", "tool_name": "lookup", "reply_text": out,
                       "has_payload": False}, row

    run(scenario)


def test_b9_lookup_without_caller_number_hands_off_unknown_caller(install: Any, sim: Any,
                                                                  clock: Any) -> None:
    """B9 (v1r23 F3). Neither message.customer nor message.call.customer: `lookup` makes NO
    identify call and NO adapter patient search; it calls VB1 `handoff(unknown_caller)` (one H1
    with that reason) and answers VB1's reply (CALLBACK_TEXT); VB1 session PENDING_STAFF with
    exactly one item, reason unknown_caller; the vbc ledger row is DONE with that reply; a
    redelivery on a fresh rig replays it with no VB1 call and nothing changes. Red:
    SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        c = new_call()
        out = await tool_(r, c, "tc-lookup", "lookup", {}, customer=None, call_customer=None)
        assert r.vb1.identified == [] and sim.calls["search_patients"] == 0
        assert h1_reasons(r) == ["unknown_caller"], h1_reasons(r)
        assert [m for m, _r in r.vb1.replies if m != "open_session"] == ["handoff"], \
            r.vb1.replies
        assert r.vb1.of("handoff")[0].kind == "HANDOFF"
        assert out == CALLBACK_TEXT, out
        sid = session_id_of(install, c)
        assert v.session_row(install, sid)["status"] == "PENDING_STAFF"
        assert item_reasons(install, sid) == ["unknown_caller"]
        assert ledger(install, c, "tc-lookup") == {"state": "DONE", "tool_name": "lookup",
                                                   "reply_text": CALLBACK_TEXT,
                                                   "has_payload": False}
        await replay_is_pure(install, sim, clock, c, "tc-lookup", "lookup", {}, CALLBACK_TEXT,
                             customer=None, call_customer=None)
        assert item_reasons(install, sid) == ["unknown_caller"]
        assert sim.calls["search_patients"] == 0

    run(scenario)


def test_b10_absent_phone_number_id_binds_null_and_serves_tools(install: Any, sim: Any,
                                                                clock: Any) -> None:
    """B10 (v1r23 F3). A first event with NO call.phoneNumberId binds on the assistant's route:
    binding row phone_number_id NULL, assistant / line / clinic A, one VB1 session; a normal
    tool call (lookup, then verify) works on it; a later event on that call carrying ANOTHER
    assistant's phoneNumberId is still refused and changes nothing. Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        c = new_call()
        assert await tool_(r, c, "tc-lookup", "lookup", {}, phone=None) == \
            vb_text.VERIFY_PROMPT_TEXT
        b = assert_binding(install, c, assistant_id=ASSIST_A1, line_id="LINE-A1",
                           clinic_id=v.CLINIC_A, phone_number_id=None, state="BOUND")
        assert sessions_of(install, pcid(c)) == [(b["session_id"], v.CLINIC_A)]
        assert await tool_(r, c, "tc-verify", "verify", {"dob": DOB_OK}, phone=None) == \
            vb_text.VERIFIED_TEXT
        assert v.session_row(install, str(b["session_id"]))["status"] == "VERIFIED"
        before, n_vb1 = binding(install, c), len(r.vb1.replies)
        await refused(r.t, w.tool_calls(c, [("tc-x", "lookup", {})], phone=PHONE_B1))
        assert binding(install, c) == before and len(r.vb1.replies) == n_vb1
        assert ledger(install, c, "tc-x") is None and n_sessions(install) == 1

    run(scenario)


def test_v1_decline_ends_the_vb1_session_declined(install: Any, sim: Any, clock: Any) -> None:
    """V1 (v1r23 F1). `decline {}` on a VERIFIED call: VB1 `decline` (one VB1 end command, kind
    declined; no H1), session DECLINED, no item; the reply is VB1's SESSION_ENDED text
    (vb_text.ENDED_TEXT, not the vbc ENDED_TEXT); ledger DONE with it; a redelivery replays it
    with no VB1 call. Kills a decline dispatched to handoff (HANDOFF / PENDING_STAFF / an item)
    or to anything else. Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        c = new_call()
        sid = await verified_call(r, c)
        out = await tool(r, c, "tc-decline", "decline", {})
        assert vb1_end_kinds(r) == ["declined"] and h1_reasons(r) == []
        assert [m for m, _r in r.vb1.replies[-2:]] == ["end", "decline"], r.vb1.replies
        assert r.vb1.of("decline")[0].kind == "SESSION_ENDED"
        assert out == vb_text.ENDED_TEXT and out != ENDED_TEXT, out
        assert v.session_row(install, sid)["status"] == "DECLINED"
        assert item_reasons(install, sid) == []
        assert ledger(install, c, "tc-decline") == {"state": "DONE", "tool_name": "decline",
                                                    "reply_text": out, "has_payload": False}
        await replay_is_pure(install, sim, clock, c, "tc-decline", "decline", {}, out)

    run(scenario)


def test_v2_handoff_requests_staff_request_never_the_model_reason(install: Any, sim: Any,
                                                                  clock: Any) -> None:
    """V2 (v1r23 F1). `handoff {"reason": <free model text>}`: exactly one VB1 H1 with reason
    staff_request; the model's text reaches no VB1 command; reply CALLBACK_TEXT; session
    PENDING_STAFF with exactly one item, reason staff_request; ledger DONE; a redelivery replays
    with no VB1 call. Kills forwarding the model reason (VB1 refuses an unlisted reason) and a
    handoff dispatched elsewhere. Red: SCAFFOLDING."""
    model_reason = "caller wants a person about SLOT-NY-0001"

    async def scenario() -> None:
        r = rig(install, sim, clock)
        c = new_call()
        sid = await verified_call(r, c)
        args = {"reason": model_reason}
        out = await tool(r, c, "tc-handoff", "handoff", args)
        assert h1_reasons(r) == [REASON], h1_reasons(r)
        for g, cmd in r.vb1_gws.commands:
            assert model_reason not in set(string_leaves(cmd)), f"{g} carries the model reason"
        assert r.vb1.of("handoff")[0].kind == "HANDOFF"
        assert out == CALLBACK_TEXT, out
        assert v.session_row(install, sid)["status"] == "PENDING_STAFF"
        assert item_reasons(install, sid) == [REASON]
        assert ledger(install, c, "tc-handoff") == {"state": "DONE", "tool_name": "handoff",
                                                    "reply_text": out, "has_payload": False}
        await replay_is_pure(install, sim, clock, c, "tc-handoff", "handoff", args, out)

    run(scenario)


@pytest.mark.parametrize("arg,internal,reason", [
    ({"declined": True}, "VERIFY_DECLINED", "verification_declined"),
    ({"new_patient": True}, "NEW_PATIENT", "new_patient"),
])
def test_v3_verify_declined_or_new_patient_hands_off(install: Any, sim: Any, clock: Any,
                                                     arg: dict[str, Any], internal: str,
                                                     reason: str) -> None:
    """V3 (v1r23 F1). After lookup (session OPEN), verify with the alternative argument: the
    INTERNAL boundary is VB1's verify_record result kind (`internal`; the raw kinds are
    [LOOKUP, CANDIDATES, LOOKUP, internal]); the PUBLIC boundary is VB1's reply kind HANDOFF and
    the model reply CALLBACK_TEXT; session PENDING_STAFF with exactly one item (`reason`); no H1
    (the reason is recorded by verify_record); ledger DONE; a redelivery replays with no VB1
    call. Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        c = new_call()
        assert await tool(r, c, "tc-lookup", "lookup", {}) == vb_text.VERIFY_PROMPT_TEXT
        sid = session_id_of(install, c)
        out = await tool(r, c, "tc-verify", "verify", arg)
        assert verify_kinds(r) == ["LOOKUP", "CANDIDATES", "LOOKUP", internal], verify_kinds(r)
        assert r.vb1.of("verify")[0].kind == "HANDOFF"
        assert out == CALLBACK_TEXT, out
        assert h1_reasons(r) == []
        assert v.session_row(install, sid)["status"] == "PENDING_STAFF"
        assert item_reasons(install, sid) == [reason]
        assert ledger(install, c, "tc-verify") == {"state": "DONE", "tool_name": "verify",
                                                   "reply_text": out, "has_payload": False}
        await replay_is_pure(install, sim, clock, c, "tc-verify", "verify", arg, out)

    run(scenario)


def test_v4_malformed_verify_and_decline_arguments_never_reach_vb1(install: Any, sim: Any,
                                                                   clock: Any) -> None:
    """V4 (v1r23 F1, the argument contract). verify must be exactly one of {"dob": str},
    {"declined": true}, {"new_patient": true}; decline must be {}. Each malformed shape is
    refused with no VB1 call (no reply, no gateway command), and the session stays OPEN with no
    item. Control: a well-formed verify afterwards still verifies. Red: SCAFFOLDING."""
    bad: list[tuple[str, str, dict[str, Any]]] = [
        ("tc-b1", "verify", {"declined": False}),
        ("tc-b2", "verify", {"new_patient": "yes"}),
        ("tc-b3", "verify", {"declined": True, "new_patient": True}),
        ("tc-b4", "verify", {"dob": DOB_OK, "declined": True}),
        ("tc-b5", "verify", {}),
        ("tc-b6", "verify", {"dob": 19700101}),
        ("tc-b7", "decline", {"reason": "not now"}),
        ("tc-b8", "verify", {"new_patient": 1}),      # 1 == True in Python; JSON true only
        ("tc-b9", "verify", {"declined": 1.0}),
    ]

    async def scenario() -> None:
        r = rig(install, sim, clock)
        c = new_call()
        assert await tool(r, c, "tc-lookup", "lookup", {}) == vb_text.VERIFY_PROMPT_TEXT
        sid = session_id_of(install, c)
        for tc, name, args in bad:
            n_vb1, n_cmd = len(r.vb1.replies), len(r.vb1_gws.commands)
            text = await tool(r, c, tc, name, args)
            assert (len(r.vb1.replies), len(r.vb1_gws.commands)) == (n_vb1, n_cmd), \
                f"{tc} {name}{args} reached VB1"
            assert text not in (CALLBACK_TEXT, vb_text.ENDED_TEXT, vb_text.VERIFIED_TEXT), tc
            assert v.session_row(install, sid)["status"] == "OPEN", tc
            assert item_reasons(install, sid) == [], tc
        assert await tool(r, c, "tc-verify", "verify", {"dob": DOB_OK}) == vb_text.VERIFIED_TEXT

    run(scenario)


# =================================================================================================
# N1-N8, N5b: lifecycle
# =================================================================================================


def test_n1_report_reasons_map_to_done_or_disconnect_only(install: Any, sim: Any,
                                                          clock: Any) -> None:
    """N1. Red: SCAFFOLDING."""
    table = {"customer-ended-call": "done", "assistant-ended-call": "done",
             "silence-timed-out": "disconnect", "vbc-unknown-reason": "disconnect",
             None: "disconnect"}

    async def scenario() -> None:
        r = rig(install, sim, clock)
        for reason, kind in table.items():
            c = new_call()
            await tool(r, c, "tc-1", "lookup", {})
            n_end = len(vb1_end_kinds(r))
            assert await handle_(r.t, w.end_report(c, reason)) == {}
            assert vb1_end_kinds(r)[n_end:] == [kind], reason
            want_status = "ABANDONED" if kind == "disconnect" else "DECLINED"
            b = assert_binding(install, c, state="ENDED", end_kind=kind,
                               end_result_kind="SESSION_ENDED")
            assert v.session_row(install, str(b["session_id"]))["status"] == want_status
        assert set(vb1_end_kinds(r)) <= {"done", "disconnect"}

    run(scenario)


def test_n2_status_ended_first_then_report_records_only(install: Any, sim: Any,
                                                        clock: Any) -> None:
    """N2. Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        c = new_call()
        sid = await verified_call(r, c)
        seen: list[dict[str, Any] | None] = []
        r.vb1.on_end = lambda: seen.append(binding(install, c))
        assert await handle_(r.t, w.status_ended(c)) == {}
        assert len(seen) == 1 and seen[0] is not None, seen
        assert (seen[0]["state"], seen[0]["end_kind"], seen[0]["end_result_kind"]) == \
            ("ENDING", "disconnect", None), seen[0]
        assert vb1_end_kinds(r) == ["disconnect"]
        assert [x.kind for x in r.vb1.of("end")] == ["SESSION_ENDED"]
        b = assert_binding(install, c, state="ENDED", end_kind="disconnect",
                           end_result_kind="SESSION_ENDED", report_kind=None, report_at=None)
        assert b["ended_status_at"] is not None
        assert v.session_row(install, sid)["status"] == "ABANDONED"
        clock.advance(seconds=5)
        assert await handle_(r.t, w.end_report(c, "customer-ended-call")) == {}
        assert vb1_end_kinds(r) == ["disconnect"], "a later report called VB1 end"
        b2 = assert_binding(install, c, state="ENDED", end_kind="disconnect",
                            end_result_kind="SESSION_ENDED", report_kind="customer-ended-call")
        assert b2["report_at"] is not None
        assert_reported_is_not_a_state(install, c)

    run(scenario)


def assert_reported_is_not_a_state(inst: Any, call_id: str) -> None:
    before = binding(inst, call_id)
    assert before is not None, call_id
    out = v.as_role(inst, v.OWNER, "UPDATE {schema}.m05_vbc_calls SET state = 'REPORTED'"
                    " WHERE provider = 'vapi' AND org_id = %s AND call_id = %s", (ORG, call_id))
    assert out["outcome"] == "error" and out["sqlstate"] == "23514", out
    assert binding(inst, call_id) == before


def test_n2_reported_is_not_a_binding_state_check(install: Any) -> None:
    """N2 CHECK (no Translator): the binding row N2 ends with (ENDED, SESSION_ENDED, report
    recorded), seeded by owner DML; `state = 'REPORTED'` violates the CHECK (23514), row
    unchanged. CONTROL: passes at red (t239 has the state CHECK)."""
    c = new_call()
    w.seed_binding(install, c, state="ENDED", end_kind="disconnect",
                   end_result_kind="SESSION_ENDED", end_attempts=1,
                   report_kind="customer-ended-call")
    assert_binding(install, c, state="ENDED", end_result_kind="SESSION_ENDED",
                   report_kind="customer-ended-call")
    assert_reported_is_not_a_state(install, c)


def test_n3_report_first_then_late_status_never_moves_back(install: Any, sim: Any,
                                                           clock: Any) -> None:
    """N3. Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        c = new_call()
        sid = await verified_call(r, c)
        assert await handle_(r.t, w.end_report(c, "customer-ended-call")) == {}
        assert vb1_end_kinds(r) == ["done"]
        b = assert_binding(install, c, state="ENDED", end_kind="done",
                           end_result_kind="SESSION_ENDED", report_kind="customer-ended-call")
        assert v.session_row(install, sid)["status"] == "DECLINED"
        clock.advance(seconds=3)
        assert await handle_(r.t, w.status_ended(c)) == {}
        assert vb1_end_kinds(r) == ["done"], "the late status-update called VB1 end"
        b2 = assert_binding(install, c, state="ENDED", end_kind="done",
                            end_result_kind="SESSION_ENDED", report_kind="customer-ended-call",
                            report_at=b["report_at"], end_attempts=b["end_attempts"])
        assert b2["ended_status_at"] is not None
        assert v.session_row(install, sid)["status"] == "DECLINED"

    run(scenario)


def test_n4_duplicate_report_and_duplicate_status_end_once(install: Any, sim: Any,
                                                           clock: Any) -> None:
    """N4. Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        cx, cy = new_call(), new_call()
        await tool(r, cx, "tc-1", "lookup", {})
        await tool(r, cy, "tc-1", "lookup", {})
        for _ in range(2):
            assert await handle_(r.t, w.end_report(cx, "assistant-ended-call")) == {}
        assert vb1_end_kinds(r) == ["done"]
        bx = assert_binding(install, cx, state="ENDED", end_kind="done",
                            end_result_kind="SESSION_ENDED",
                            report_kind="assistant-ended-call")
        for _ in range(2):
            assert await handle_(r.t, w.status_ended(cy)) == {}
        assert vb1_end_kinds(r) == ["done", "disconnect"]
        assert_binding(install, cy, state="ENDED", end_kind="disconnect",
                       end_result_kind="SESSION_ENDED", report_kind=None)
        assert binding(install, cx) == bx

    run(scenario)


N5_VARIANTS: Final = {
    # variant: (fault step VB1 reply, VB1 status at the fault, end_result_kind, final VB1
    # status, final items)
    "lost_before": ((503, "TEMPORARILY_UNAVAILABLE"), "VERIFIED", "SESSION_ENDED", "ABANDONED",
                    set()),
    "lost_after": ((503, "TEMPORARILY_UNAVAILABLE"), "ABANDONED", "SESSION_ENDED", "ABANDONED",
                   set()),
    "pending_h2_fault": ((503, "TEMPORARILY_UNAVAILABLE"), "VERIFIED", "HANDOFF",
                         "PENDING_STAFF", {(REASON, "")}),
    "refusal_bad_token": ((401, "UNAUTHENTICATED"), "VERIFIED", "SESSION_ENDED", "ABANDONED",
                          set()),
}


@pytest.mark.parametrize("variant", list(N5_VARIANTS))
def test_n5_end_not_complete_stays_ending_then_sweep_completes(install: Any, sim: Any,
                                                               clock: Any, variant: str) -> None:
    """N5 (four variants). Red: SCAFFOLDING."""
    first, fault_status, result_kind, final_status, final_items = N5_VARIANTS[variant]

    async def scenario() -> None:
        r = rig(install, sim, clock)
        c = new_call()
        sid = await verified_call(r, c)
        if variant == "pending_h2_fault":
            v.set_hook(install, H2, 1)
            pre = await r.vb1.handoff(v.auth(), sid, REASON)  # a committed, pending reason
            assert pre.kind == "TEMPORARILY_UNAVAILABLE", pre
        else:
            r.vb1_gws.plan[E] = {"lost_before": "before", "lost_after": "after",
                                 "refusal_bad_token": "bad_token"}[variant]
        assert await handle_(r.t, w.status_ended(c)) == {}
        # --- the fault step: NOT complete
        ends = r.vb1.of("end")
        assert [(x.status, x.kind) for x in ends] == [first], ends
        assert first[1] not in END_DONE
        assert_binding(install, c, state="ENDING", end_kind="disconnect", end_result_kind=None,
                       end_attempts=1)
        assert v.session_row(install, sid)["status"] == fault_status
        assert v.items(install, sid) == set()
        refused_ = end_done(install, c, "TEMPORARILY_UNAVAILABLE")
        assert (refused_.get("sqlstate"), refused_.get("message")) == ("P0001",
                                                                       VBC_NOT_COMPLETE), refused_
        assert_binding(install, c, state="ENDING", end_result_kind=None, end_attempts=1)
        # --- the fault clears; the sweep re-calls end until the predicate holds
        if variant == "pending_h2_fault":
            v.set_hook(install, H2, 0)
        clock.advance(seconds=61)
        assert await sweep_(r.t.end_sweep, "end_sweep") == 1
        assert vb1_end_kinds(r) == ["disconnect", "disconnect"]
        assert r.vb1.of("end")[-1].kind == result_kind
        b = assert_binding(install, c, state="ENDED", end_kind="disconnect",
                           end_result_kind=result_kind)
        assert b["end_attempts"] >= 1
        assert v.session_row(install, sid)["status"] == final_status
        assert v.items(install, sid) == final_items
        clock.advance(seconds=61)
        assert await sweep_(r.t.end_sweep, "end_sweep") == 0
        assert len(vb1_end_kinds(r)) == 2

    run(scenario)


@pytest.mark.parametrize("kind", NON_PREDICATE_KINDS)
def test_n5_end_done_refuses_non_predicate_kinds_in_sql(install: Any, kind: str) -> None:
    """N5 (SQL predicate, no Translator). Red: SEMANTIC (P0001 'VBC skeleton', not
    VBC_NOT_COMPLETE)."""
    c = new_call()
    w.seed_binding(install, c, state="ENDING", end_kind="disconnect", end_attempts=1)
    before = binding(install, c)
    got = end_done(install, c, kind)
    assert (got.get("outcome"), got.get("sqlstate"), got.get("message")) == (
        "error", "P0001", VBC_NOT_COMPLETE), got
    assert binding(install, c) == before


def test_n5c_end_done_on_an_ended_binding_is_noop_in_sql(install: Any) -> None:
    """N5c (v1r27, green fault campaign M13b: the Translator never sends end_done for an ENDED
    row except in a sweep / request race, so no row pinned it). At the gateway: the first
    end-predicate kind ends the ENDING row; a second end_done with ANOTHER end-predicate kind
    returns NOOP and leaves the binding (end_result_kind included) unchanged."""
    c = new_call()
    w.seed_binding(install, c, state="ENDING", end_kind="disconnect", end_attempts=1)
    first = end_done(install, c, "SESSION_ENDED")
    assert first.get("outcome") == "success" and first["value"]["outcome"] == "ENDED", first
    ended = binding(install, c)
    assert ended is not None
    assert (ended["state"], ended["end_result_kind"]) == ("ENDED", "SESSION_ENDED"), ended
    again = end_done(install, c, "END_RECORDED")
    assert again.get("outcome") == "success" and again["value"]["outcome"] == "NOOP", again
    assert again["value"]["end_result_kind"] == "SESSION_ENDED", again
    assert binding(install, c) == ended


def test_n5b_repeated_end_after_ended_calls_nothing(install: Any, sim: Any,
                                                    clock: Any) -> None:
    """N5b. Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        c = new_call()
        sid = await verified_call(r, c)
        assert await handle_(r.t, w.status_ended(c)) == {}
        b = assert_binding(install, c, state="ENDED", end_result_kind="SESSION_ENDED")
        session = v.session_row(install, sid)
        n_vb1 = len(r.vb1_gws.calls)
        assert await handle_(r.t, w.status_ended(c)) == {}
        clock.advance(seconds=61)
        assert await sweep_(r.t.end_sweep, "end_sweep") == 0
        assert len(r.vb1_gws.calls) == n_vb1, "a repeated end reached VB1"
        assert binding(install, c) == b
        assert await handle_(r.t, w.end_report(c, "silence-timed-out")) == {}
        assert len(r.vb1_gws.calls) == n_vb1
        assert_binding(install, c, state=b["state"], end_kind=b["end_kind"],
                       end_result_kind=b["end_result_kind"], end_attempts=b["end_attempts"],
                       report_kind="silence-timed-out")
        assert v.session_row(install, sid) == session

    run(scenario)


def test_n6_idle_binding_swept_to_disconnect_after_30_minutes(install: Any, sim: Any,
                                                              clock: Any) -> None:
    """N6. Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        c = new_call()
        await tool(r, c, "tc-1", "lookup", {})
        sid = str(assert_binding(install, c, state="BOUND")["session_id"])
        clock.advance(minutes=29)
        assert await sweep_(r.t.idle_sweep, "idle_sweep") == 0
        assert_binding(install, c, state="BOUND", end_kind=None)
        assert vb1_end_kinds(r) == []
        clock.advance(minutes=1, seconds=1)
        assert await sweep_(r.t.idle_sweep, "idle_sweep") == 1
        assert vb1_end_kinds(r) == ["disconnect"]
        assert_binding(install, c, state="ENDED", end_kind="disconnect",
                       end_result_kind="SESSION_ENDED", report_kind=None)
        assert v.session_row(install, sid)["status"] == "ABANDONED"
        assert await sweep_(r.t.idle_sweep, "idle_sweep") == 0

    run(scenario)


def test_n6b_idle_threshold_is_inclusive_at_exactly_30_minutes(install: Any, sim: Any,
                                                              clock: Any) -> None:
    """N6b (v1r27, green fault campaign M14b: N6 checks 29:00 and 30:01 only). A BOUND row whose
    last event is EXACTLY 30 minutes old is idle: the idle sweep takes it (`last_event_at <=
    now - 30 minutes`, design C2 "no event for 30 minutes")."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        c = new_call()
        await tool(r, c, "tc-1", "lookup", {})
        assert_binding(install, c, state="BOUND")
        last = v.q(install, "SELECT last_event_at FROM {schema}.m05_vbc_calls"
                   " WHERE provider = 'vapi' AND call_id = %s", (c,))[0][0]
        assert last == clock(), (last, clock())
        clock.advance(minutes=30)
        assert await sweep_(r.t.idle_sweep, "idle_sweep") == 1
        assert vb1_end_kinds(r) == ["disconnect"]
        assert_binding(install, c, state="ENDED", end_kind="disconnect")

    run(scenario)


def test_n7_tools_after_end_refused_and_stored(install: Any, sim: Any, clock: Any) -> None:
    """N7. Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        # after status-update ended
        c = new_call()
        first = await tool(r, c, "tc-1", "lookup", {})
        assert first == vb_text.VERIFY_PROMPT_TEXT
        assert await handle_(r.t, w.status_ended(c)) == {}
        n_vb1 = len(r.vb1_gws.calls)
        assert await tool(r, c, "tc-2", "verify", {"dob": DOB_OK}) == ENDED_TEXT
        assert ledger(install, c, "tc-2") == {"state": "DONE", "tool_name": "verify",
                                              "reply_text": ENDED_TEXT, "has_payload": False}
        assert await tool(r, c, "tc-1", "lookup", {}) == first  # pre-end DONE key replays
        assert await tool(r, c, "tc-2", "verify", {"dob": DOB_OK}) == ENDED_TEXT
        assert len(r.vb1_gws.calls) == n_vb1, "a tool after end reached VB1"
        assert v.q(install, "SELECT count(*) FROM {schema}.m05_vbc_tool_calls WHERE"
                   " call_id = %s", (c,)) == [(2,)]
        # after an end-of-call-report
        d = new_call()
        await tool(r, d, "tc-1", "lookup", {})
        assert await handle_(r.t, w.end_report(d, "customer-ended-call")) == {}
        n_vb1 = len(r.vb1_gws.calls)
        assert await tool(r, d, "tc-3", "availability", {"visit_type": "VT-1"}) == ENDED_TEXT
        assert ledger(install, d, "tc-3") == {"state": "DONE", "tool_name": "availability",
                                              "reply_text": ENDED_TEXT, "has_payload": False}
        assert len(r.vb1_gws.calls) == n_vb1

    run(scenario)


@pytest.mark.parametrize("order", ["end_first", "tool_first"])
def test_n8_concurrent_end_and_new_tool_serialise_on_binding(install: Any, sim: Any,
                                                             clock: Any, order: str) -> None:
    """N8. The admin login holds the binding row FOR UPDATE; each side is released from its vbc
    pause in turn and proven blocked (pg_blocking_pids) before the next, so the row-lock queue
    order is the test's order. Red: SCAFFOLDING."""
    async def scenario() -> None:
        r_end = rig(install, sim, clock, worker="w-end")
        r_tool = rig(install, sim, clock, worker="w-tool")
        c = new_call()
        await tool(r_end, c, "tc-0", "lookup", {})
        sid = str(assert_binding(install, c, state="BOUND")["session_id"])
        r_end.pause.hold("before_end_begin")
        r_tool.pause.hold("before_claim")
        if order == "tool_first":
            r_tool.pause.hold("after_claim")
        end_task = asyncio.create_task(r_end.t.handle(w.status_ended(c)))
        tool_task = asyncio.create_task(r_tool.t.handle(w.tool_calls(c, [("tc-n", "lookup", {})])))
        barrier: LockBarrier | None = None
        try:
            await asyncio.wait_for(asyncio.gather(r_end.pause.reached("before_end_begin"),
                                                  r_tool.pause.reached("before_claim")), 20)
            barrier = binding_lock(install, c)
            first, second = ((r_end, "before_end_begin"), (r_tool, "before_claim"))
            if order == "tool_first":
                first, second = second, first
            first[0].pause.release(first[1])
            await barrier.wait_for(1)
            second[0].pause.release(second[1])
            await barrier.wait_for(2)
            barrier.release()
            if order == "tool_first":
                await asyncio.wait_for(r_tool.pause.reached("after_claim"), 20)
                assert ledger(install, c, "tc-n") is not None
                assert ledger(install, c, "tc-n")["state"] == "CLAIMED"  # type: ignore[index]
                assert await asyncio.wait_for(end_task, 30) == {}
                assert_binding(install, c, state="ENDED", end_result_kind="SESSION_ENDED")
                r_tool.pause.release("after_claim")
        finally:
            if barrier is not None:
                barrier.release()
            r_end.pause.release_all()
            r_tool.pause.release_all()
        outs = await v.settle(end_task, tool_task)
        for o in outs:
            assert not isinstance(o, NotImplementedError), f"SCAFFOLDING at red: {o!r}"
        assert outs[0] == {}, outs
        text = w.result(outs[1], "tc-n", "lookup")
        assert_binding(install, c, state="ENDED", end_kind="disconnect",
                       end_result_kind="SESSION_ENDED")
        assert v.session_row(install, sid)["status"] == "ABANDONED"
        if order == "end_first":
            assert text == ENDED_TEXT
            assert r_tool.vb1.replies == [] and r_tool.vb1_gws.calls == []
            assert ledger(install, c, "tc-n") == {"state": "DONE", "tool_name": "lookup",
                                                  "reply_text": ENDED_TEXT,
                                                  "has_payload": False}
        else:
            # claimed while BOUND, so executed: VB1 answers from its closed session
            assert [x.kind for x in r_tool.vb1.of("identify")] == ["SESSION_ENDED"]
            assert text == vb_text.ENDED_TEXT
            assert ledger(install, c, "tc-n") == {"state": "DONE", "tool_name": "lookup",
                                                  "reply_text": vb_text.ENDED_TEXT,
                                                  "has_payload": False}

    run(scenario)


# =================================================================================================
# N9a, N9b: a vbc book claim is not a VB1 booking claim
# =================================================================================================


def test_n9a_end_before_vb1_b1_book_refused_session_closed(install: Any, sim: Any,
                                                           clock: Any) -> None:
    """N9a. Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        c = new_call()
        sid = await offered_call(r, c)
        r.pause.hold("after_claim")
        book = asyncio.create_task(
            r.t.handle(w.tool_calls(c, [("tc-book", "book", {"option": 1})])))
        try:
            await asyncio.wait_for(r.pause.reached("after_claim"), 20)
            assert ledger(install, c, "tc-book") == {"state": "CLAIMED", "tool_name": "book",
                                                     "reply_text": None, "has_payload": True}
            assert r.vb1.of("book") == [] and n_ops(install) == 0
            assert v.session_row(install, sid)["status"] == "VERIFIED"
            # end commits first
            assert await handle_(r.t, w.status_ended(c)) == {}
            assert [x.kind for x in r.vb1.of("end")] == ["SESSION_ENDED"]
            assert_binding(install, c, state="ENDED", end_kind="disconnect",
                           end_result_kind="SESSION_ENDED")
            assert v.session_row(install, sid)["status"] == "ABANDONED"
            assert ledger(install, c, "tc-book")["state"] == "CLAIMED"  # type: ignore[index]
        finally:
            r.pause.release_all()
        (out,) = await v.settle(book)
        assert not isinstance(out, BaseException), f"book raised {out!r}"
        assert [(x.status, x.kind) for x in r.vb1.of("book")] == [(409, "SESSION_CLOSED")]
        assert n_ops(install) == 0 and v.ops_of(install, sid) == []
        assert appointments(sim) == 0
        assert ledger(install, c, "tc-book") == {"state": "DONE", "tool_name": "book",
                                                 "reply_text": ENDED_TEXT, "has_payload": True}
        assert w.result(out, "tc-book", "book") == ENDED_TEXT
        assert v.session_row(install, sid)["status"] == "ABANDONED"
        assert_binding(install, c, state="ENDED", end_result_kind="SESSION_ENDED")

    run(scenario)


def test_n9b_end_after_vb1_b1_recorded_and_booking_finalises(install: Any, sim: Any,
                                                             clock: Any) -> None:
    """N9b. Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        ender = rig(install, sim, clock, worker="w-end")
        c = new_call()
        sid = await offered_call(r, c)
        r.vb1_pause.hold("after_intent")
        book = asyncio.create_task(
            r.t.handle(w.tool_calls(c, [("tc-book", "book", {"option": 1})])))
        try:
            await asyncio.wait_for(r.vb1_pause.reached("after_intent"), 20)
            s = v.session_row(install, sid)
            assert s["status"] == "BOOKING" and s["active_op_id"] is not None, s
            assert ledger(install, c, "tc-book") == {"state": "CLAIMED", "tool_name": "book",
                                                     "reply_text": None, "has_payload": True}
            assert await handle_(ender.t, w.status_ended(c)) == {}
            assert [x.kind for x in ender.vb1.of("end")] == ["END_RECORDED"]
            assert_binding(install, c, state="ENDED", end_kind="disconnect",
                           end_result_kind="END_RECORDED")
            s = v.session_row(install, sid)
            assert (s["status"], s["end_requested"]) == ("BOOKING", "disconnect"), s
        finally:
            r.vb1_pause.release("after_intent")
        (out,) = await v.settle(book)
        assert not isinstance(out, BaseException), f"book raised {out!r}"
        books = r.vb1.of("book")
        assert [x.kind for x in books] == ["OP_BOOKED"], books
        s = v.session_row(install, sid)
        assert (s["status"], s["active_op_id"], s["end_requested"]) == (
            "BOOKED_VERIFIED", None, "disconnect"), s
        ops = v.ops_of(install, sid)
        assert len(ops) == 1 and n_ops(install) == 1, ops
        assert ops[0]["client_op_id"] == client_op_id(pcid(c), "tc-book")
        assert appointments(sim) == 1
        text = json.loads(books[0].body)["text"]
        assert w.result(out, "tc-book", "book") == text
        assert ledger(install, c, "tc-book") == {"state": "DONE", "tool_name": "book",
                                                 "reply_text": text, "has_payload": True}
        b = assert_binding(install, c, state="ENDED", end_result_kind="END_RECORDED")
        # a repeated end signal calls nothing (N5b); VB1 itself would now answer BOOKED
        n_end = len(vb1_end_kinds(r)) + len(vb1_end_kinds(ender))
        assert await handle_(ender.t, w.end_report(c, "customer-ended-call")) == {}
        assert len(vb1_end_kinds(r)) + len(vb1_end_kinds(ender)) == n_end
        assert_binding(install, c, state="ENDED", end_kind=b["end_kind"],
                       end_result_kind="END_RECORDED", report_kind="customer-ended-call")
        again = await ender.vb1.end(v.auth(), sid, "disconnect")
        assert again.kind == "BOOKED" and again.kind in END_DONE, again
        assert len(v.ops_of(install, sid)) == 1 and appointments(sim) == 1

    run(scenario)


# =================================================================================================
# N9c, N9d: a CLAIMED book keeps its takeover after the binding has ENDED (C2 "Tools after end",
# C3 "Rule for book"); the new-tool end guard applies to NEW tool_call_ids only
# =================================================================================================


def test_n9c_crash_after_b1_and_end_takeover_replays_vb1_operation(install: Any, sim: Any,
                                                                   clock: Any) -> None:
    """N9c (the N9b crash sentence). The N9b interleaving, but the book's worker dies at the vbc
    `after_effect` point (VB1 `book` RETURNED, its booking finalised by VB1's own rules,
    `m05_vbc_finish` never called). The vbc lease expires on the injected clock (the VB1
    operation is terminal, so no VB1 lease is involved); the SAME tool_call_id is redelivered
    to a fresh worker: the takeover is NOT refused by the new-tool end guard, re-executes VB1
    `book` with the same client_op_id and the stored payload, and gets VB1's R8 replay of the
    stored operation response. Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        ender = rig(install, sim, clock, worker="w-end")
        c = new_call()
        coid = client_op_id(pcid(c), "tc-book")
        sid = await offered_call(r, c)
        r.pause.kill("after_effect")
        r.vb1_pause.hold("after_intent")
        book = asyncio.create_task(
            r.t.handle(w.tool_calls(c, [("tc-book", "book", {"option": 1})])))
        try:
            # --- B1 committed, held at VB1 after_intent (as N9b)
            await asyncio.wait_for(r.vb1_pause.reached("after_intent"), 20)
            s = v.session_row(install, sid)
            assert s["status"] == "BOOKING" and s["active_op_id"] is not None, s
            assert ledger(install, c, "tc-book") == {"state": "CLAIMED", "tool_name": "book",
                                                     "reply_text": None, "has_payload": True}
            claimed = ledger_claim(install, c, "tc-book")
            dead_token, payload = claimed["claim_token"], claimed["resolved_payload"]
            assert dead_token is not None and isinstance(payload, dict), claimed
            [first_b1] = b1_commands(r)
            assert first_b1["client_op_id"] == coid, first_b1
            # --- end: END_RECORDED, binding ENDED (as N9b), on a concurrent worker
            assert await handle_(ender.t, w.status_ended(c)) == {}
            assert [x.kind for x in ender.vb1.of("end")] == ["END_RECORDED"]
            ended = assert_binding(install, c, state="ENDED", end_kind="disconnect",
                                   end_result_kind="END_RECORDED")
            s = v.session_row(install, sid)
            assert (s["status"], s["end_requested"]) == ("BOOKING", "disconnect"), s
            assert ledger_claim(install, c, "tc-book") == claimed
        finally:
            r.vb1_pause.release("after_intent")
        # --- VB1 finalises; the vbc worker dies before m05_vbc_finish
        (out,) = await v.settle(book)
        assert isinstance(out, v.WorkerKilled), f"expected the worker to die, got {out!r}"
        assert "after_effect" in r.pause.seen
        books = r.vb1.of("book")
        assert [(x.status, x.kind) for x in books] == [(200, "OP_BOOKED")], books
        ops = v.ops_of(install, sid)
        assert len(ops) == 1 and n_ops(install) == 1 and ops[0]["client_op_id"] == coid, ops
        op_id = str(ops[0]["op_id"])
        stored = v.stored_response(install, op_id)
        assert books[0].body == stored  # VB1 answers with the stored bytes (v1r6 A2)
        booked_text = json.loads(stored)["text"]
        assert appointments(sim) == 1
        s = v.session_row(install, sid)
        assert (s["status"], s["active_op_id"], s["end_requested"]) == (
            "BOOKED_VERIFIED", None, "disconnect"), s
        assert ledger_claim(install, c, "tc-book") == claimed  # CLAIMED, old token, no reply
        assert binding(install, c) == ended
        # --- the vbc lease expires on the injected clock
        clock.advance(seconds=LEASE_S + 1)
        assert claimed["lease_until"] < clock(), (claimed["lease_until"], clock())
        # --- redelivery of the SAME tool_call_id and arguments to a fresh worker
        take = rig(install, sim, clock, worker="w-take")
        text = w.only_result(await handle_(
            take.t, w.tool_calls(c, [("tc-book", "book", {"option": 1})])), "tc-book", "book")
        assert text not in (ENDED_TEXT, vb_text.ENDED_TEXT, LATEST_TEXT, HOLDING_TEXT), \
            f"the takeover was refused or held: {text!r}"
        # VB1 saw the same client_op_id and the same payload: R8 replay, never CHANGED_PAYLOAD
        [again_b1] = b1_commands(take)
        assert again_b1["client_op_id"] == coid
        assert (again_b1["handle_sha256"], again_b1["canonical"], again_b1["digest"]) == (
            first_b1["handle_sha256"], first_b1["canonical"], first_b1["digest"])
        took = take.vb1.of("book")
        assert [(x.status, x.kind, x.body) for x in took] == [(200, "OP_BOOKED", stored)], took
        assert H1_GW not in take.vb1_gws.calls and vb1_end_kinds(take) == []
        assert text == booked_text
        # exactly one VB1 operation (the same one) and one appointment
        ops = v.ops_of(install, sid)
        assert [str(o["op_id"]) for o in ops] == [op_id] and n_ops(install) == 1, ops
        assert appointments(sim) == 1
        # ledger DONE with VB1's replay; the stored payload is unchanged
        assert ledger(install, c, "tc-book") == {"state": "DONE", "tool_name": "book",
                                                 "reply_text": text, "has_payload": True}
        done = ledger_claim(install, c, "tc-book")
        assert done["resolved_payload"] == payload and done["claim_token"] != dead_token, done
        # the binding stays ENDED (END_RECORDED); the VB1 session is unchanged
        assert binding(install, c) == ended
        s = v.session_row(install, sid)
        assert (s["status"], s["end_requested"]) == ("BOOKED_VERIFIED", "disconnect"), s
        # the dead claimant's late finish is FENCED and overwrites nothing
        old_token_finish_is_fenced(install, c, "tc-book", dead_token, text)
        # a further redelivery replays the stored reply with no VB1 call
        n_gw = len(take.vb1_gws.calls)
        assert await tool(take, c, "tc-book", "book", {"option": 1}) == text
        assert len(take.vb1_gws.calls) == n_gw
        # control: the end guard still refuses a NEW tool_call_id (N7)
        assert await tool(take, c, "tc-book-new", "book", {"option": 1}) == ENDED_TEXT
        assert len(take.vb1_gws.calls) == n_gw
        assert ledger(install, c, "tc-book-new") == {"state": "DONE", "tool_name": "book",
                                                     "reply_text": ENDED_TEXT,
                                                     "has_payload": False}
        assert n_ops(install) == 1 and appointments(sim) == 1
        assert binding(install, c) == ended

    run(scenario)


def test_n9d_crash_before_b1_and_end_takeover_refused_session_closed(install: Any, sim: Any,
                                                                     clock: Any) -> None:
    """N9d (the N9a crash variant). The book's worker dies at the vbc `after_claim` point (vbc
    CLAIMED, VB1 `book` never called); the end then closes the VERIFIED session (SESSION_ENDED,
    binding ENDED); the vbc lease expires; the SAME tool_call_id is redelivered: the takeover is
    NOT refused by the new-tool end guard, it re-executes VB1 `book` with the same client_op_id
    and the stored payload, and VB1 refuses 409 SESSION_CLOSED (as N9a). Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        ender = rig(install, sim, clock, worker="w-end")
        c = new_call()
        coid = client_op_id(pcid(c), "tc-book")
        sid = await offered_call(r, c)
        r.pause.kill("after_claim")
        # --- the vbc book is CLAIMED and its worker dies before calling VB1
        (out,) = await v.settle(asyncio.create_task(
            r.t.handle(w.tool_calls(c, [("tc-book", "book", {"option": 1})]))))
        assert isinstance(out, v.WorkerKilled), f"expected the worker to die, got {out!r}"
        assert ledger(install, c, "tc-book") == {"state": "CLAIMED", "tool_name": "book",
                                                 "reply_text": None, "has_payload": True}
        claimed = ledger_claim(install, c, "tc-book")
        dead_token, payload = claimed["claim_token"], claimed["resolved_payload"]
        assert dead_token is not None and isinstance(payload, dict), claimed
        assert r.vb1.of("book") == [] and b1_commands(r) == [] and n_ops(install) == 0
        assert v.session_row(install, sid)["status"] == "VERIFIED"
        # --- end: SESSION_ENDED, binding ENDED (as N9a)
        assert await handle_(ender.t, w.status_ended(c)) == {}
        assert [x.kind for x in ender.vb1.of("end")] == ["SESSION_ENDED"]
        ended = assert_binding(install, c, state="ENDED", end_kind="disconnect",
                               end_result_kind="SESSION_ENDED")
        assert v.session_row(install, sid)["status"] == "ABANDONED"
        assert ledger_claim(install, c, "tc-book") == claimed
        # --- the vbc lease expires; redelivery of the SAME tool_call_id and arguments
        clock.advance(seconds=LEASE_S + 1)
        assert claimed["lease_until"] < clock(), (claimed["lease_until"], clock())
        take = rig(install, sim, clock, worker="w-take")
        text = w.only_result(await handle_(
            take.t, w.tool_calls(c, [("tc-book", "book", {"option": 1})])), "tc-book", "book")
        # the takeover REACHED VB1 (the new-tool guard would make no VB1 call) with the pinned
        # client_op_id and the stored payload's offer handle
        [b1] = b1_commands(take)
        assert b1["client_op_id"] == coid, b1
        hashes = {hashlib.sha256(s.encode("utf-8")).hexdigest() for s in string_leaves(payload)}
        assert b1["handle_sha256"] in hashes, (b1["handle_sha256"], payload)
        assert [(x.status, x.kind) for x in take.vb1.of("book")] == [(409, "SESSION_CLOSED")]
        assert H1_GW not in take.vb1_gws.calls and vb1_end_kinds(take) == []
        assert text == ENDED_TEXT
        assert n_ops(install) == 0 and v.ops_of(install, sid) == [] and appointments(sim) == 0
        assert ledger(install, c, "tc-book") == {"state": "DONE", "tool_name": "book",
                                                 "reply_text": ENDED_TEXT, "has_payload": True}
        done = ledger_claim(install, c, "tc-book")
        assert done["resolved_payload"] == payload and done["claim_token"] != dead_token, done
        assert binding(install, c) == ended
        assert v.session_row(install, sid)["status"] == "ABANDONED"
        old_token_finish_is_fenced(install, c, "tc-book", dead_token, ENDED_TEXT)

    run(scenario)
