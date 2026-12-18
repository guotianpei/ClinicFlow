"""vbc P1a binding and lifecycle (design v1r3 C2, section 2b, section 3): E1, E2, B1-B7, N1-N8,
N5b, N9a, N9b. FROZEN CANDIDATE, written tests-first. SYNTHETIC ONLY.

Every case drives the system the way production will: Vapi-shaped `message` dicts (the object
the listener hands to its handler) go into `Translator.handle`, and `end_sweep` / `idle_sweep`
are called directly. Underneath is the REAL, UNCHANGED VB1 `VoiceBookingService` (a subclass here
only RECORDS each request method's reply; it changes nothing) over real committed runtime-role
gateway calls, on a vbc-provisioned tenant (`vbc_support.t_vbc_install`, t252), with the VB1
simulator. Each case asserts at its own step: the binding row (`m05_vbc_calls`: state, end_kind,
end_result_kind, end_attempts, report columns), the ledger row where relevant, the VB1 session
row / items / operations, and the appointment count.

Interface assumptions pinned here (the implementation must satisfy them)
-------------------------------------------------------------------------
- Constructor (P1a contract): `Translator(gateways, vb1, *, settings, display_map, clock,
  pause=None)`.
  - `gateways`: a port with `async call(gateway: str, command: dict) -> dict` whose `gateway` is
    the full SQL name `m05_vbc_<name>`; one committed runtime-role call per method call; a SQL
    error RAISES (here `VbcGatewayError` with `.sqlstate` / `.message`), as VB1's DbGateways.
  - `vb1`: a VB1 `VoiceBookingService` (its public request methods only).
  - `settings`: duck-typed, read on EVERY event (not copied at construction): `settings.org_id`
    (the only accepted `message.call.orgId`) and `settings.assistants`, a mapping of assistant id
    to an object with `line_id`, `clinic_id`, `phone_number_id` (the one number attached to that
    assistant) and `token_sha256` (the VB1 line credential hash used to build `Auth`).
  - `display_map`: `{"providers": {provider_id: name}, "locations": {location_id: name}}`.
  - `clock`: a zero-argument callable returning an aware UTC `datetime` (shared with VB1 here).
  - `pause`: an async callable `pause(name)`; the named points are `VBC_PAUSE_POINTS` below:
    - `before_claim`: bind/attach done, `m05_vbc_claim` not yet called;
    - `after_claim`: `m05_vbc_claim` committed EXECUTE, the VB1 call not yet made;
    - `before_end_begin`: bind done, `m05_vbc_end_begin` not yet called.
- `handle(message)` takes the `message` object. Replies:
  - `tool-calls`: `{"results": [{"toolCallId": id, "result": <flat string>}, ...]}` in list
    order; a VB1 reply becomes the `text` field of VB1's reply body;
  - `status-update`, `end-of-call-report`, and every unlisted type: `{}`.
  - Envelope violation (E2): RAISES `ValueError` (the listener answers 400 as for
    `parse_strict`). Authority refusal (B1, B3, B5) and binding conflict: RAISES an exception
    (any type other than `NotImplementedError`); nothing is created.
- Tool-call entries are `{"id", "type": "function", "function": {"name", "arguments": <object>}}`;
  `lookup` reads `message.customer.number` (also present as `message.call.customer.number`);
  `verify` takes `{"dob": ...}`, `availability` `{"visit_type": "VT-1"}`, `book` `{"option": n}`.
- VB1 `provider_call_id` is `"vapi:" + orgId + ":" + call.id`; the book `client_op_id` is
  `vbc_contract.client_op_id(that provider_call_id, toolCallId)`.
- A book option that is not in the binding's current generation is answered `LATEST_TEXT` with
  no VB1 book call.
- `report_kind` stores the report's `endedReason` verbatim (no case here pins the value stored
  for a MISSING reason); `report_at` is set with it; `ended_status_at` is set by
  `status-update ended`.
- `end_sweep()` re-calls VB1 `end(end_kind)` for each ENDING row last attempted >= 60 s ago and
  returns how many rows it attempted; `idle_sweep()` moves a BOUND row with no event for 30 min
  to ENDING and ends it with `disconnect`, returning how many rows it swept.
- `m05_vbc_end_done` command: `{"provider": "vapi", "org_id", "call_id", "clinic_id", "kind",
  "now"}`.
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
  Red: SEMANTIC (the barrier sees 0 of 2 blocked: the stub never reaches SQL).
- B5 same call, same clinic, a different phoneNumberId: refused; binding phone unchanged; one
  session. Red: SCAFFOLDING.
- B6 tool arguments carrying session_id, call_id, clinic_id, provider_call_id, handle or slot_ref:
  refused with no VB1 call; VB1 state unchanged. Red: SCAFFOLDING.
- B7 calls A and B at one clinic: B cannot reach A's session or options (book(1) on B is
  `LATEST_TEXT`, 0 operations anywhere; A's own book still works). Red: SCAFFOLDING.
- N1 report reasons map to end kinds (done / disconnect), and no other kind ever reaches VB1.
  Red: SCAFFOLDING.
- N2 status-update ended first: ENDING observed while VB1 `end(disconnect)` runs, then ENDED
  with SESSION_ENDED; a later report only sets the report columns; direct SQL
  `state='REPORTED'` violates the CHECK (23514). Red: SCAFFOLDING.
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
  calls nothing; a direct VB1 end now answers BOOKED. Red: SCAFFOLDING.

Not in this file: the N9b takeover-after-crash sentence (covered by the ledger file's R5/T3b).
"""

from __future__ import annotations

import asyncio
import itertools
import json
import uuid
from collections.abc import Awaitable, Callable, Coroutine, Iterator
from dataclasses import dataclass
from typing import Any, Final

import m02_support
import psycopg
import pytest
import vb1_support as v
import vbc_support as w
from psycopg import sql

from haloflow.m05 import vb_text
from haloflow.m05.vb_booking import Reply, VoiceBookingService
from haloflow.m05.vbc_contract import (
    END_DONE,
    ENDED_TEXT,
    LATEST_TEXT,
    VBC_NOT_COMPLETE,
    client_op_id,
)
from haloflow.m05.vbc_vapi import Translator

pytestmark = pytest.mark.postgres

# --- synthetic configuration (invented identifiers) ----------------------------------------------

ORG: Final = "00000000-0000-4000-8000-00000000a001"
OTHER_ORG: Final = "00000000-0000-4000-8000-00000000a0ff"
ASSIST_A1: Final = "00000000-0000-4000-8000-00000000b0a1"
ASSIST_B1: Final = "00000000-0000-4000-8000-00000000b0b1"
UNKNOWN_ASSIST: Final = "00000000-0000-4000-8000-00000000b0ff"
PHONE_A1: Final = "00000000-0000-4000-8000-00000000c0a1"
PHONE_B1: Final = "00000000-0000-4000-8000-00000000c0b1"
OTHER_PHONE: Final = "00000000-0000-4000-8000-00000000c0ff"
CALLER: Final = "+15550100001"  # synthetic patient P1 of clinic A (vb1_support.PATIENTS_A)
DOB_OK: Final = "1970-01-01"
REASON: Final = "staff_request"
H2: Final = "m05_vb_handoff_process"
E: Final = "m05_vb_session_end"
VBC_PAUSE_POINTS: Final = ("before_claim", "after_claim", "before_end_begin")
NON_PREDICATE_KINDS: Final = ("TEMPORARILY_UNAVAILABLE", "HANDOFF_QUEUED", "BOOKING_IN_PROGRESS",
                              "VERIFIED", "VERIFY_REQUIRED", "UNAUTHENTICATED", "SESSION_CLOSED")
BINDING_COLS: Final = ("state", "end_kind", "end_result_kind", "end_attempts", "report_kind",
                       "report_at", "ended_status_at", "session_id", "assistant_id", "line_id",
                       "clinic_id", "phone_number_id")


@dataclass
class AssistantRoute:
    line_id: str
    clinic_id: str
    phone_number_id: str
    token_sha256: str


@dataclass
class VbcTestSettings:
    org_id: str
    assistants: dict[str, AssistantRoute]


def settings_() -> VbcTestSettings:
    return VbcTestSettings(ORG, {
        ASSIST_A1: AssistantRoute("LINE-A1", v.CLINIC_A, PHONE_A1, v.sha(v.TOKENS["CRED-A"])),
        ASSIST_B1: AssistantRoute("LINE-B1", v.CLINIC_B, PHONE_B1, v.sha(v.TOKENS["CRED-B"])),
    })


DISPLAY_MAP: Final = {"providers": {"PR-1": v.PROVIDER_DISPLAY, "PR-B": "Dr. Synthetic B"},
                      "locations": {"L-1": v.LOCATION_DISPLAY, "L-B": "Synthetic Clinic B"}}

# --- ports ---------------------------------------------------------------------------------------


class VbcGatewayError(Exception):
    def __init__(self, sqlstate: str | None, message: str | None) -> None:
        super().__init__(f"{sqlstate}: {message}")
        self.sqlstate = sqlstate
        self.message = message


class VbcDbGateways:
    """The vbc gateway port over real committed runtime-role calls (one transaction per call)."""

    def __init__(self, inst: Any) -> None:
        self.inst = inst
        self.calls: list[str] = []

    async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(gateway)
        out = await asyncio.to_thread(w.gw, self.inst, gateway.removeprefix("m05_vbc_"), command)
        if out["outcome"] != "success":
            raise VbcGatewayError(out.get("sqlstate"), out.get("message"))
        value = out["value"]
        return value if isinstance(value, dict) else {"value": value}


class FaultGateways(v.DbGateways):
    """VB1 gateways with one-shot faults per gateway: "before" raises a connection error without
    calling (nothing committed); "after" makes the real committed call, then loses the response;
    "bad_token" makes the real call with an unknown credential hash (VB1 refuses it)."""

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


class RecordingService(VoiceBookingService):
    """The unchanged VB1 service; each request method's reply is recorded (nothing altered).
    `on_end` (optional) runs just before `end` is delegated, to observe the vbc row there."""

    def __init__(self, *args: Any, **kw: Any) -> None:
        super().__init__(*args, **kw)
        self.replies: list[tuple[str, Reply]] = []
        self.on_end: Callable[[], Any] | None = None

    def of(self, method: str) -> list[Reply]:
        return [r for m, r in self.replies if m == method]

    async def open_session(self, auth: Any, provider_call_id: str,
                           body_clinic_id: str | None = None) -> Reply:
        r = await super().open_session(auth, provider_call_id, body_clinic_id)
        self.replies.append(("open_session", r))
        return r

    async def identify(self, auth: Any, session_id: str, phone: str) -> Reply:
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


class VbcPauses:
    """The Translator pause seam: `hold(name)` blocks there until `release(name)`; `kill(name)`
    raises `v.WorkerKilled` there. `seen` records every point reached."""

    def __init__(self) -> None:
        self.seen: list[str] = []
        self._kill: set[str] = set()
        self._hold: dict[str, asyncio.Event] = {}
        self._reached: dict[str, asyncio.Event] = {}

    def hold(self, name: str) -> None:
        assert name in VBC_PAUSE_POINTS, name
        self._hold[name] = asyncio.Event()
        self._reached[name] = asyncio.Event()

    async def reached(self, name: str) -> None:
        await self._reached[name].wait()

    def release(self, name: str) -> None:
        ev = self._hold.pop(name, None)
        if ev is not None:
            ev.set()

    def release_all(self) -> None:
        for name in list(self._hold):
            self.release(name)

    async def __call__(self, name: str) -> None:
        assert name in VBC_PAUSE_POINTS, f"unpinned vbc pause point {name!r}"
        self.seen.append(name)
        if name in self._kill:
            raise v.WorkerKilled(name)
        if name in self._hold:
            self._reached[name].set()
            await self._hold[name].wait()


@dataclass
class Rig:
    inst: Any
    sim: Any
    clock: v.FakeClock
    settings: VbcTestSettings
    vb1: RecordingService
    vb1_gws: FaultGateways
    vbc_gws: VbcDbGateways
    t: Translator
    pause: VbcPauses
    vb1_pause: v.Pauses


def rig(inst: Any, sim: Any, clock: v.FakeClock, settings: VbcTestSettings | None = None,
        worker: str = "w1") -> Rig:
    vb1_pause = v.Pauses()
    gws = FaultGateways(inst)
    vb1 = RecordingService(gws, sim, worker_id=worker, clock=clock, pause=vb1_pause)
    pause = VbcPauses()
    vbc_gws = VbcDbGateways(inst)
    s = settings if settings is not None else settings_()
    t = Translator(vbc_gws, vb1, settings=s, display_map=DISPLAY_MAP, clock=clock, pause=pause)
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


# --- Vapi-shaped messages ------------------------------------------------------------------------


def new_call() -> str:
    return str(uuid.uuid4())


def envelope(kind: str | None, call_id: str, assistant: str = ASSIST_A1, *,
             org: str = ORG, phone: str | None = PHONE_A1) -> dict[str, Any]:
    call: dict[str, Any] = {"id": call_id, "orgId": org, "assistantId": assistant,
                            "customer": {"number": CALLER}}
    if phone is not None:
        call["phoneNumberId"] = phone
    msg: dict[str, Any] = {"call": call, "customer": {"number": CALLER},
                           "timestamp": 1_800_000_000_000}
    if kind is not None:
        msg["type"] = kind
    return msg


def tool_msg(call_id: str, entries: list[tuple[str, str, dict[str, Any]]],
             assistant: str = ASSIST_A1, **kw: Any) -> dict[str, Any]:
    msg = envelope("tool-calls", call_id, assistant, **kw)
    msg["toolCallList"] = [{"id": tc, "type": "function",
                            "function": {"name": name, "arguments": args}}
                           for tc, name, args in entries]
    return msg


def status_msg(call_id: str, status: str = "ended", assistant: str = ASSIST_A1,
               **kw: Any) -> dict[str, Any]:
    msg = envelope("status-update", call_id, assistant, **kw)
    msg["status"] = status
    return msg


def report_msg(call_id: str, reason: str | None, assistant: str = ASSIST_A1,
               **kw: Any) -> dict[str, Any]:
    msg = envelope("end-of-call-report", call_id, assistant, **kw)
    if reason is not None:
        msg["endedReason"] = reason
    return msg


def pcid(call_id: str, org: str = ORG) -> str:
    return f"vapi:{org}:{call_id}"


async def handle_(t: Translator, message: dict[str, Any]) -> dict[str, Any]:
    try:
        return await t.handle(message)
    except NotImplementedError as error:
        pytest.fail(f"SCAFFOLDING at red: Translator.handle raised NotImplementedError({error})")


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


def result(reply: dict[str, Any], tool_call_id: str) -> str:
    entries = [e for e in reply.get("results", []) if e.get("toolCallId") == tool_call_id]
    assert len(entries) == 1, f"expected one result for {tool_call_id}, got {reply!r}"
    text = entries[0].get("result")
    assert isinstance(text, str), f"result for {tool_call_id} is not a flat string: {text!r}"
    return text


async def tool(r: Rig, call_id: str, tc: str, name: str, args: dict[str, Any],
               assistant: str = ASSIST_A1) -> str:
    return result(await handle_(r.t, tool_msg(call_id, [(tc, name, args)], assistant)), tc)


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


def appointments(sim: Any) -> int:
    return sum(len(sim.active_appointments(c)) for c in (v.CLINIC_A, v.CLINIC_B))


def assert_binding(inst: Any, call_id: str, **want: Any) -> dict[str, Any]:
    b = binding(inst, call_id)
    assert b is not None, f"no binding for {call_id}"
    got = {k: b[k] for k in want}
    assert got == want, f"binding {call_id}: expected {want}, got {got}"
    return b


def end_done(inst: Any, call_id: str, kind: str, clinic: str = v.CLINIC_A) -> dict[str, Any]:
    return w.gw(inst, "end_done", {"provider": "vapi", "org_id": ORG, "call_id": call_id,
                                   "clinic_id": clinic, "kind": kind,
                                   "now": "2027-03-15T13:00:00Z"})


def vb1_end_kinds(r: Rig) -> list[str]:
    return [str(c["kind"]) for g, c in r.vb1_gws.commands if g == E]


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
    return LockBarrier(inst, "SELECT 1 FROM {schema}.m05_vbc_calls WHERE provider = 'vapi'"
                       " AND org_id = %s AND call_id = %s FOR UPDATE", (ORG, call_id),
                       expect_row=True)


# =================================================================================================
# E1, E2: recognised events and envelope validation
# =================================================================================================


def test_e1_unlisted_types_answer_empty_and_create_nothing(install: Any, sim: Any,
                                                           clock: Any) -> None:
    """E1. Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        for kind in ("assistant-request", "transcript", "vbc-unknown-type", None):
            reply = await handle_(r.t, envelope(kind, new_call()))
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
        "tool-calls": lambda c: tool_msg(c, [("tc-1", "lookup", {})]),
        "status-update": lambda c: status_msg(c),
        "end-of-call-report": lambda c: report_msg(c, "customer-ended-call"),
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
        m = status_msg(c, status="in-progress")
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
            "wrong orgId": tool_msg(new_call(), [("tc-1", "lookup", {})], org=OTHER_ORG),
            "unknown assistantId": tool_msg(new_call(), [("tc-1", "lookup", {})],
                                            UNKNOWN_ASSIST),
            "phone of another assistant": tool_msg(new_call(), [("tc-1", "lookup", {})],
                                                   phone=PHONE_B1),
            "unknown phone": status_msg(new_call(), phone=OTHER_PHONE),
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
        "tool": lambda c: tool_msg(c, [(f"tc-{c[:4]}", "lookup", {})]),
        "status": lambda c: status_msg(c),
        "report": lambda c: report_msg(c, "customer-ended-call"),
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
        await refused(r.t, tool_msg(c, [("tc-2", "lookup", {})], ASSIST_B1, phone=PHONE_B1))
        await refused(r.t, status_msg(c, assistant=ASSIST_B1, phone=PHONE_B1))
        assert binding(install, c) == before
        assert sessions_of(install, pcid(c)) == [(before["session_id"], v.CLINIC_A)]
        assert v.q(install, "SELECT count(*) FROM {schema}.m05_vb_call_sessions"
                   " WHERE clinic_id = %s", (v.CLINIC_B,)) == [(0,)]
        assert len(r.vb1.replies) == n_vb1, "a conflicting event reached VB1"
        assert ledger(install, c, "tc-2") is None

    run(scenario)


def test_b4_concurrent_conflicting_first_events_one_binding(install: Any, sim: Any,
                                                            clock: Any) -> None:
    """B4. An uncommitted same-key insert on the admin login holds both binds (pg_blocking_pids
    shows 2 waiting); ROLLBACK lets them race; exactly one wins. Red: SEMANTIC (0 of 2 blocked)."""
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
            tasks = [asyncio.create_task(ra.t.handle(tool_msg(c, [("tc-a", "lookup", {})]))),
                     asyncio.create_task(rb.t.handle(tool_msg(c, [("tc-b", "lookup", {})],
                                                              ASSIST_B1, phone=PHONE_B1)))]
            await barrier.wait_for(2, timeout=10.0)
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
        await handle_(r.t, tool_msg(c, [("tc-1", "lookup", {})]))
        before = assert_binding(install, c, phone_number_id=PHONE_A1)
        n_vb1 = len(r.vb1.replies)
        await refused(r.t, tool_msg(c, [("tc-2", "lookup", {})], phone=OTHER_PHONE))
        await refused(r.t, report_msg(c, "customer-ended-call", phone=OTHER_PHONE))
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
        injected = [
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
            assert await handle_(r.t, report_msg(c, reason)) == {}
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
        assert await handle_(r.t, status_msg(c)) == {}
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
        assert await handle_(r.t, report_msg(c, "customer-ended-call")) == {}
        assert vb1_end_kinds(r) == ["disconnect"], "a later report called VB1 end"
        b2 = assert_binding(install, c, state="ENDED", end_kind="disconnect",
                            end_result_kind="SESSION_ENDED", report_kind="customer-ended-call")
        assert b2["report_at"] is not None
        out = v.as_role(install, v.OWNER, "UPDATE {schema}.m05_vbc_calls SET state = 'REPORTED'"
                        " WHERE provider = 'vapi' AND org_id = %s AND call_id = %s", (ORG, c))
        assert out["outcome"] == "error" and out["sqlstate"] == "23514", out
        assert binding(install, c) == b2

    run(scenario)


def test_n3_report_first_then_late_status_never_moves_back(install: Any, sim: Any,
                                                           clock: Any) -> None:
    """N3. Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        c = new_call()
        sid = await verified_call(r, c)
        assert await handle_(r.t, report_msg(c, "customer-ended-call")) == {}
        assert vb1_end_kinds(r) == ["done"]
        b = assert_binding(install, c, state="ENDED", end_kind="done",
                           end_result_kind="SESSION_ENDED", report_kind="customer-ended-call")
        assert v.session_row(install, sid)["status"] == "DECLINED"
        clock.advance(seconds=3)
        assert await handle_(r.t, status_msg(c)) == {}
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
            assert await handle_(r.t, report_msg(cx, "assistant-ended-call")) == {}
        assert vb1_end_kinds(r) == ["done"]
        bx = assert_binding(install, cx, state="ENDED", end_kind="done",
                            end_result_kind="SESSION_ENDED",
                            report_kind="assistant-ended-call")
        for _ in range(2):
            assert await handle_(r.t, status_msg(cy)) == {}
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
        assert await handle_(r.t, status_msg(c)) == {}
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
    out = v.as_role(install, v.OWNER, "INSERT INTO {schema}.m05_vbc_calls (provider, org_id,"
                    " call_id, assistant_id, phone_number_id, line_id, clinic_id, state,"
                    " end_kind, end_attempts, created_at, last_event_at, updated_at) VALUES"
                    " ('vapi', %s, %s, %s, %s, 'LINE-A1', %s, 'ENDING', 'disconnect', 1, now(),"
                    " now(), now())", (ORG, c, ASSIST_A1, PHONE_A1, v.CLINIC_A))
    assert out["outcome"] == "success", out
    before = binding(install, c)
    got = end_done(install, c, kind)
    assert (got.get("outcome"), got.get("sqlstate"), got.get("message")) == (
        "error", "P0001", VBC_NOT_COMPLETE), got
    assert binding(install, c) == before


def test_n5b_repeated_end_after_ended_calls_nothing(install: Any, sim: Any,
                                                    clock: Any) -> None:
    """N5b. Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        c = new_call()
        sid = await verified_call(r, c)
        assert await handle_(r.t, status_msg(c)) == {}
        b = assert_binding(install, c, state="ENDED", end_result_kind="SESSION_ENDED")
        session = v.session_row(install, sid)
        n_vb1 = len(r.vb1_gws.calls)
        assert await handle_(r.t, status_msg(c)) == {}
        clock.advance(seconds=61)
        assert await sweep_(r.t.end_sweep, "end_sweep") == 0
        assert len(r.vb1_gws.calls) == n_vb1, "a repeated end reached VB1"
        assert binding(install, c) == b
        assert await handle_(r.t, report_msg(c, "silence-timed-out")) == {}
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


def test_n7_tools_after_end_refused_and_stored(install: Any, sim: Any, clock: Any) -> None:
    """N7. Red: SCAFFOLDING."""
    async def scenario() -> None:
        r = rig(install, sim, clock)
        # after status-update ended
        c = new_call()
        first = await tool(r, c, "tc-1", "lookup", {})
        assert first == vb_text.VERIFY_PROMPT_TEXT
        assert await handle_(r.t, status_msg(c)) == {}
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
        assert await handle_(r.t, report_msg(d, "customer-ended-call")) == {}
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
        end_task = asyncio.create_task(r_end.t.handle(status_msg(c)))
        tool_task = asyncio.create_task(r_tool.t.handle(tool_msg(c, [("tc-n", "lookup", {})])))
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
        text = result(outs[1], "tc-n")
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
        book = asyncio.create_task(r.t.handle(tool_msg(c, [("tc-book", "book", {"option": 1})])))
        try:
            await asyncio.wait_for(r.pause.reached("after_claim"), 20)
            assert ledger(install, c, "tc-book") == {"state": "CLAIMED", "tool_name": "book",
                                                     "reply_text": None, "has_payload": True}
            assert r.vb1.of("book") == [] and n_ops(install) == 0
            assert v.session_row(install, sid)["status"] == "VERIFIED"
            # end commits first
            assert await handle_(r.t, status_msg(c)) == {}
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
        assert result(out, "tc-book") == ENDED_TEXT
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
        book = asyncio.create_task(r.t.handle(tool_msg(c, [("tc-book", "book", {"option": 1})])))
        try:
            await asyncio.wait_for(r.vb1_pause.reached("after_intent"), 20)
            s = v.session_row(install, sid)
            assert s["status"] == "BOOKING" and s["active_op_id"] is not None, s
            assert ledger(install, c, "tc-book") == {"state": "CLAIMED", "tool_name": "book",
                                                     "reply_text": None, "has_payload": True}
            assert await handle_(ender.t, status_msg(c)) == {}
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
        assert result(out, "tc-book") == text
        assert ledger(install, c, "tc-book") == {"state": "DONE", "tool_name": "book",
                                                 "reply_text": text, "has_payload": True}
        b = assert_binding(install, c, state="ENDED", end_result_kind="END_RECORDED")
        # a repeated end signal calls nothing (N5b); VB1 itself would now answer BOOKED
        n_end = len(vb1_end_kinds(r)) + len(vb1_end_kinds(ender))
        assert await handle_(ender.t, report_msg(c, "customer-ended-call")) == {}
        assert len(vb1_end_kinds(r)) + len(vb1_end_kinds(ender)) == n_end
        assert_binding(install, c, state="ENDED", end_kind=b["end_kind"],
                       end_result_kind="END_RECORDED", report_kind="customer-ended-call")
        again = await ender.vb1.end(v.auth(), sid, "disconnect")
        assert again.kind == "BOOKED" and again.kind in END_DONE, again
        assert len(v.ops_of(install, sid)) == 1 and appointments(sim) == 1

    run(scenario)
