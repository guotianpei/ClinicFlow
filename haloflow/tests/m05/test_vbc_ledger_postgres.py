"""vbc (connected booking P1a) replay ledger: frozen-candidate RED tests, design v1r3 C3 and 2b,
section 3 rows R1-R3, R4, R4b, R4c, R4d, R4d2, R4e, R4f, R4g, R5-R8. SYNTHETIC ONLY.

Every row runs on a REAL vbc-provisioned tenant (t252, `vbc_support.t_vbc_install`) with the REAL,
UNCHANGED VB1 `VoiceBookingService` and the VB1 simulator. Translator rows drive
`Translator.handle` with Vapi-shaped `tool-calls` messages and `Translator.recovery_sweep`;
gateway rows call `m05_vbc_<name>(jsonb)` directly through `vbc_support.gw`. Each row asserts at
its own step BOTH the vbc ledger row (state, recovery_attempts, reply_text, claim_token) AND the
VB1 state (session handoff_reasons / handoff_done, items, verify `failures`, minted offer rows,
operations, simulator appointments).

Crash seam (pinned here): the Translator's `pause` argument is awaited at named points; a test
pause raising `vb1_support.WorkerKilled` (a BaseException) is a worker death there. Points:
- `after_claim`: m05_vbc_claim committed EXECUTE, the VB1 call not yet made;
- `after_effect`: the VB1 call RETURNED (its effects committed), m05_vbc_finish /
  m05_vbc_publish_offers not yet called;
- `after_recovery_pending`: claim moved an expired CLAIMED row to RECOVERY_PENDING, the VB1
  `handoff(staff_request)` call not yet made;
- `after_handoff_return`: VB1 handoff RETURNED, m05_vbc_recovered not yet called.
Lease expiry is the injected `vb1_support.FakeClock` advanced past `LEASE_S` (30 s); the
Translator passes its clock's `now` to every gateway, so `lease_until = now + 30 s`.

Case ids, what each asserts, and the expected red outcome. Translator rows are SCAFFOLDING at
red: `Translator.handle` / `recovery_sweep` raise NotImplementedError("VBC skeleton") at the first
call, before any semantic assertion is reachable. Gateway rows are SEMANTIC at red: the skeleton
gateway raises P0001 "VBC skeleton" where the row expects a specific outcome.
- R1 (Translator): the same toolCallId twice for verify (wrong DOB), availability and book: one
  execution by SQL effects (VB1 failures 1, offer rows n, ops 1, appointments 1), identical reply,
  ledger DONE with that reply and the pinned request digest. Red: SCAFFOLDING (NotImplementedError).
- R1g (gateway): claim on a DONE row with the same digest returns REPLAY with the stored reply and
  changes nothing. Red: SEMANTIC (P0001 VBC skeleton instead of REPLAY).
- R2 (Translator, concurrent): two workers deliver the same toolCallId behind a binding-row lock
  barrier (pg_blocking_pids shows both waiting); exactly one reaches `after_effect`, the other
  WAITs and then returns the same reply; offers minted once. Red: SCAFFOLDING.
- R3 (Translator): same id with other arguments, then with another tool name: PAYLOAD_MISMATCH,
  no execution, ledger row unchanged. Red: SCAFFOLDING.
- R3c (Translator, concurrent): same id, different arguments, both behind the barrier: one
  executes (failures exactly 1), one ledger row. Red: SCAFFOLDING.
- R3g (gateway): claim with another digest on a DONE row raises P0001 VBC_PAYLOAD_MISMATCH, row
  unchanged. Red: SEMANTIC (message "VBC skeleton").
- R4[verify|availability] (Translator): death at `after_effect`; redelivery after the lease does
  NOT re-execute (failures / offer rows unchanged); RECOVERY_PENDING with a new token (observed at
  `after_recovery_pending`), then RECOVERED with VB1's callback text; exactly one item; the dead
  token's finish is FENCED. Red: SCAFFOLDING.
- R4b (Translator): death at `after_recovery_pending`; the replay gets HOLDING_TEXT (no promise);
  recovery_sweep converges: RECOVERED, one reason, one item. Red: SCAFFOLDING.
- R4c[h2_fault] (Translator): H2 item fault armed: the 503 is NOT complete: RECOVERY_PENDING,
  reason recorded, done empty, 0 items, recovery_attempts 1, holding text; a sweep with the fault
  armed: still pending, reason not duplicated; fault cleared, sweep: RECOVERED, 1 item.
  Red: SCAFFOLDING.
- R4c[killed_at_h1] (P-H5 equivalent): VB1 worker killed at `h1_committed` during the recovery
  handoff: RIGHT AFTER the death the committed reason marker is present and the done marker absent,
  0 items, ledger RECOVERY_PENDING; sweep without SW: HANDOFF, RECOVERED, 1 item. Red: SCAFFOLDING.
- R4c[sw_sweep_first] (P-H4 equivalent): as above, then VB1's SW handoff sweep makes the item
  first; the vbc sweep still returns HANDOFF: RECOVERED, still 1 item. Red: SCAFFOLDING.
- R4d (Translator): H1 lost before commit (raised connection error): RECOVERY_PENDING, no reason,
  attempts 1, 0 items; the 10-minute health count shows the row; sweep: RECOVERED, 1 item.
  Red: SCAFFOLDING.
- R4d2 (Translator): a RETURNED refusal (wrong line token, a configuration fault) from handoff in
  the sweep: not complete, attempts rise on each sweep, no reason, no item; the corrected
  configuration then converges. Red: SCAFFOLDING.
- R4e (Translator): death at `after_handoff_return` (VB1 returned HANDOFF, 1 item committed):
  ledger still RECOVERY_PENDING; the next sweep: HANDOFF, RECOVERED, still 1 item. Red: SCAFFOLDING.
- R4f (gateway): m05_vbc_recovered with TEMPORARILY_UNAVAILABLE, HANDOFF_QUEUED (and other
  non-predicate kinds) raises P0001 VBC_NOT_COMPLETE, row byte-unchanged; HANDOFF completes; a
  repeat on RECOVERED is a no-op returning the stored reply. Red: SEMANTIC (message "VBC skeleton").
- R4g (Translator): recovery handoff while a VB1 booking is held at `after_intent`: HANDOFF_QUEUED
  is not complete (RECOVERY_PENDING, attempts 1, 0 items, session BOOKING); after the booking
  finalizes the sweep gets HANDOFF: RECOVERED, exactly 1 item, 1 op, 1 appointment.
  Red: SCAFFOLDING.
- R5 (Translator): book dies at `after_effect` (VB1 booked); redelivery after the lease
  RE-EXECUTES with the stored resolved_payload and the pinned client_op_id; VB1 replays: exactly 1
  operation, 1 appointment, no handoff reason; dead token FENCED. Red: SCAFFOLDING.
- R6[verify|book] (Translator): a live slow claimant held at `after_effect` crosses the lease; a
  redelivery takes over per the tool rule; on release the slow finish is FENCED, its reply is not
  stored, and its caller receives the stored reply. Red: SCAFFOLDING.
- R7 (gateway): finish with a wrong token on CLAIMED, and a repeated finish on DONE: returned
  VBC_FENCED, row unchanged; the right token finishes. Red: SEMANTIC (P0001 VBC skeleton).
- R8 (gateway): clinic B's claim (replay read and new claim), finish and recovered on clinic A's
  ledger rows: P0002 VBC_NOT_FOUND, nothing changed, no row inserted; clinic A's control replays.
  Red: SEMANTIC (P0001 VBC skeleton instead of P0002).

Pinned interface assumptions (the executable freeze reviews these):
- `Translator(gateways, vb1, *, settings, display_map, clock, pause)`; `gateways` is a port with
  `async call(name, command) -> dict` over `m05_vbc_<name>` (raises `GatewayError` on SQL error);
  `vb1` is the VB1 VoiceBookingService; `settings` exposes `org_id` and `assistants`
  (assistant_id -> line_id, token_sha256, phone_number_id).
- `handle(message)` returns `{"results": [{"name", "toolCallId", "result"}]}` in list order.
- Tool arguments: lookup {}, verify {"dob"}, availability {"visit_type"}, book {"option"},
  handoff {"reason"}.
- Request digest: sha256 of canonical JSON {"arguments", "name"} (sorted keys, no spaces, ASCII).
- Gateway commands are flat: provider, org_id, call_id, tool_call_id, clinic_id, now, plus
  claim: tool_name, digest; finish: claim_token, reply_text; recovered: kind, reply_text.
  Returns: claim {"outcome": "REPLAY", "reply_text"}; finish {"outcome": "FINISHED"} or
  {"outcome": "VBC_FENCED", "reply_text": <stored or null>}; recovered {"outcome": "RECOVERED" |
  "NOOP", "reply_text": <stored>}. Errors: P0001 VBC_NOT_COMPLETE / VBC_PAYLOAD_MISMATCH,
  P0002 VBC_NOT_FOUND.
- The vbc health count is the ledger rows in RECOVERY_PENDING with created_at older than 10 min
  of the Translator clock.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final

import m02_support
import psycopg
import pytest
import vb1_support as v
import vbc_support as w
from psycopg import sql

from haloflow.m05.vbc_contract import (
    HOLDING_TEXT,
    LEASE_S,
    VBC_FENCED,
    VBC_NOT_COMPLETE,
    VBC_NOT_FOUND,
    VBC_PAYLOAD_MISMATCH,
    client_op_id,
)

pytestmark = pytest.mark.postgres

ORG: Final = "00000000-0000-4000-8000-0000000e0001"
ASSISTANT_A: Final = "00000000-0000-4000-8000-0000000e0003"
PHONE_ID_A: Final = "00000000-0000-4000-8000-0000000e0004"
P1_PHONE: Final = "+15550100001"
DOB_OK: Final = "1970-01-01"
DOB_WRONG: Final = "1999-09-09"
REASON: Final = "staff_request"
H1, H2 = "m05_vb_handoff_request", "m05_vb_handoff_process"
B1: Final = "m05_vb_book_intent"
#: VB1's own handoff reply text for clinic A (pinned in vb1_support, test-owned)
CALLBACK_TEXT: Final = v.CALLBACK_SENTENCE.format(callback=v.CALLBACK)
VBC_PAUSE_POINTS: Final = ("after_claim", "after_effect", "after_recovery_pending",
                           "after_handoff_return")
NOW: Final = "2027-03-15T13:00:00Z"
LEDGER_COLS: Final = ("state", "recovery_attempts", "reply_text", "claim_token", "tool_name",
                      "digest", "resolved_payload", "lease_until", "clinic_id", "created_at")


# --- settings, pauses, gateways ------------------------------------------------------------------


@dataclass(frozen=True)
class AssistantRoute:
    line_id: str
    token_sha256: str
    phone_number_id: str | None


@dataclass(frozen=True)
class VapiSettings:
    org_id: str
    assistants: Mapping[str, AssistantRoute] = field(default_factory=dict)


def settings(token_sha256: str | None = None) -> VapiSettings:
    tok = token_sha256 if token_sha256 is not None else v.sha(v.TOKENS["CRED-A"])
    return VapiSettings(ORG, {ASSISTANT_A: AssistantRoute("LINE-A1", tok, PHONE_ID_A)})


class VbcPauses(v.Pauses):
    """`vb1_support.Pauses` for the Translator's own pause points (VBC_PAUSE_POINTS)."""

    async def __call__(self, name: str) -> None:
        assert name in VBC_PAUSE_POINTS, name
        self.seen.append(name)
        if name in self._on:
            result = self._on[name]()
            if hasattr(result, "__await__"):
                await result
        if name in self._kill:
            raise v.WorkerKilled(name)
        if name in self._hold:
            self._reached[name].set()
            await self._hold[name].wait()


class VbcGateways:
    """The vbc gateway port over real committed runtime-role calls of `m05_vbc_<name>`."""

    def __init__(self, inst: Any) -> None:
        self.inst = inst
        self.calls: list[str] = []

    async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(gateway)
        out = await asyncio.to_thread(w.gw, self.inst, gateway.removeprefix("m05_vbc_"), command)
        if out["outcome"] != "success":
            raise v.GatewayError(out.get("sqlstate"), out.get("message"))
        value = out["value"]
        return value if isinstance(value, dict) else {"value": value}


class FaultGateways(v.DbGateways):
    """VB1 gateways with one-shot faults (the probe-proven pattern): "before" raises a connection
    error without calling (nothing committed); "after" commits, then loses the response."""

    def __init__(self, inst: Any) -> None:
        super().__init__(inst)
        self.plan: dict[str, str] = {}

    async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]:
        mode = self.plan.pop(gateway, None)
        if mode == "before":
            self.calls.append(gateway + ":lost-before")
            raise v.GatewayError("08006", "connection failure")
        out = await super().call(gateway, command)
        if mode == "after":
            self.calls.append(gateway + ":lost-after")
            raise v.GatewayError("08006", "connection failure")
        return out


@dataclass
class Worker:
    t: Any
    vb1_gws: FaultGateways
    vbc_gws: VbcGateways


def worker(inst: Any, sim: Any, clock: v.FakeClock, *, name: str = "w1", pause: Any = None,
           vb1_pause: Any = None, token_sha256: str | None = None) -> Worker:
    from haloflow.m05.vb_booking import VoiceBookingService
    from haloflow.m05.vbc_vapi import Translator

    vb1_gws, vbc_gws = FaultGateways(inst), VbcGateways(inst)
    vb1 = VoiceBookingService(vb1_gws, sim, worker_id=name, clock=clock, pause=vb1_pause)
    t = Translator(vbc_gws, vb1, settings=settings(token_sha256), display_map={}, clock=clock,
                   pause=pause)
    return Worker(t, vb1_gws, vbc_gws)


# --- messages ------------------------------------------------------------------------------------


def new_call() -> str:
    return str(uuid.uuid4())


def provider_call_id(call_id: str) -> str:
    return f"vapi:{ORG}:{call_id}"


def message(call_id: str, *entries: tuple[str, str, dict[str, Any]]) -> dict[str, Any]:
    """A Vapi `tool-calls` server message (provider facts section 1)."""
    return {"type": "tool-calls",
            "call": {"id": call_id, "orgId": ORG, "assistantId": ASSISTANT_A,
                     "phoneNumberId": PHONE_ID_A, "customer": {"number": P1_PHONE}},
            "assistant": {"id": ASSISTANT_A},
            "toolCallList": [{"id": tc, "type": "function",
                              "function": {"name": name, "arguments": args}}
                             for tc, name, args in entries]}


def request_digest(name: str, args: dict[str, Any]) -> str:
    canonical = json.dumps({"arguments": args, "name": name}, sort_keys=True,
                           separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


async def call_tool(wk: Worker, call_id: str, tc: str, name: str,
                    args: dict[str, Any]) -> str:
    reply = await wk.t.handle(message(call_id, (tc, name, args)))
    assert set(reply) == {"results"}, reply
    results = reply["results"]
    assert [r["toolCallId"] for r in results] == [tc], results
    assert results[0]["name"] == name, results
    result = results[0]["result"]
    assert isinstance(result, str), results
    return result


async def verified(wk: Worker, call_id: str) -> None:
    await call_tool(wk, call_id, "tc-lookup", "lookup", {})
    await call_tool(wk, call_id, "tc-verify-ok", "verify", {"dob": DOB_OK})


async def available(wk: Worker, call_id: str, tc: str = "tc-avail") -> str:
    return await call_tool(wk, call_id, tc, "availability", {"visit_type": "VT-1"})


# --- database reads ------------------------------------------------------------------------------


def ledger(inst: Any, call_id: str, tc: str) -> dict[str, Any] | None:
    rows = w.q(inst, "SELECT state, recovery_attempts, reply_text, claim_token::text, tool_name,"
               " digest, resolved_payload, lease_until, clinic_id, created_at"
               " FROM {schema}.m05_vbc_tool_calls WHERE provider = 'vapi' AND org_id = %s"
               " AND call_id = %s AND tool_call_id = %s", (ORG, call_id, tc))
    assert len(rows) <= 1, rows
    return dict(zip(LEDGER_COLS, rows[0], strict=True)) if rows else None


def must_ledger(inst: Any, call_id: str, tc: str) -> dict[str, Any]:
    row = ledger(inst, call_id, tc)
    assert row is not None, f"no ledger row for {tc}"
    return row


def ledger_json(inst: Any, call_id: str) -> list[str]:
    return [r[0] for r in w.q(inst, "SELECT to_jsonb(t)::text FROM {schema}.m05_vbc_tool_calls t"
                              " WHERE call_id = %s ORDER BY tool_call_id", (call_id,))]


def sid_of(inst: Any, call_id: str) -> str:
    rows = w.q(inst, "SELECT session_id::text FROM {schema}.m05_vb_call_sessions"
               " WHERE provider_call_id = %s", (provider_call_id(call_id),))
    assert len(rows) == 1, f"expected one VB1 session for the call, got {rows}"
    return str(rows[0][0])


def effects(inst: Any, sid: str, sim: Any) -> dict[str, Any]:
    """The VB1 effects a re-execution would change, read from SQL and the simulator."""
    s = v.session_row(inst, sid)
    offers = w.q(inst, "SELECT count(*) FROM {schema}.m05_vb_offers WHERE session_id = %s",
                 (sid,))[0][0]
    return {"status": s["status"], "failures": s["failures"], "offers": int(offers),
            "ops": len(v.ops_of(inst, sid)), "reasons": list(s["handoff_reasons"] or []),
            "done": list(s["handoff_done"] or []), "items": sorted(v.items(inst, sid)),
            "appointments": len(sim.active_appointments(v.CLINIC_A))}


def health_pending(inst: Any, now: datetime) -> int:
    rows = w.q(inst, "SELECT count(*) FROM {schema}.m05_vbc_tool_calls WHERE state ="
               " 'RECOVERY_PENDING' AND created_at < %s", (now - timedelta(minutes=10),))
    return int(rows[0][0])


class BindingBarrier(v.RowLockBarrier):
    """`RowLockBarrier` on the vbc binding row: m05_vbc_claim takes it FOR SHARE first, so every
    claim of the call blocks behind this FOR UPDATE until `release()`."""

    def __init__(self, inst: Any, call_id: str) -> None:
        self.conn = psycopg.connect(inst.ids.admin)
        self.pid = int(self.conn.execute("SELECT pg_backend_pid()").fetchone()[0])  # type: ignore[index]
        row = self.conn.execute(sql.SQL("SELECT 1 FROM {}.m05_vbc_calls WHERE provider = 'vapi'"
                                        " AND org_id = %s AND call_id = %s FOR UPDATE").format(
            sql.Identifier(inst.schema)), (ORG, call_id)).fetchone()
        assert row is not None, f"barrier: binding {call_id} not found"
        self.inst = inst


# --- gateway-level seeding (owner DML; the gateways under test are the subject) -----------------


def seed_call(inst: Any, call_id: str, clinic: str = v.CLINIC_A, line: str = "LINE-A1") -> None:
    out = w.as_role(inst, w.OWNER,
                    "INSERT INTO {schema}.m05_vbc_calls (provider, org_id, call_id, assistant_id,"
                    " line_id, clinic_id, state, created_at, last_event_at, updated_at)"
                    " VALUES ('vapi', %s, %s, %s, %s, %s, 'BOUND', %s, %s, %s)",
                    (ORG, call_id, ASSISTANT_A, line, clinic, NOW, NOW, NOW))
    assert out["outcome"] == "success", out


def seed_tool(inst: Any, call_id: str, tc: str, state: str, *, token: str | None = None,
              reply: str | None = None, digest: str | None = None,
              clinic: str = v.CLINIC_A) -> None:
    out = w.as_role(inst, w.OWNER,
                    "INSERT INTO {schema}.m05_vbc_tool_calls (provider, org_id, call_id,"
                    " tool_call_id, clinic_id, digest, tool_name, state, claim_token,"
                    " lease_until, reply_text, created_at, updated_at)"
                    " VALUES ('vapi', %s, %s, %s, %s, %s, 'verify', %s, %s::uuid,"
                    " %s::timestamptz + interval '30 seconds', %s, %s, %s)",
                    (ORG, call_id, tc, clinic,
                     digest or request_digest("verify", {"dob": DOB_WRONG}), state, token,
                     NOW, reply, NOW, NOW))
    assert out["outcome"] == "success", out


def key(call_id: str, tc: str, clinic: str = v.CLINIC_A) -> dict[str, Any]:
    return {"provider": "vapi", "org_id": ORG, "call_id": call_id, "tool_call_id": tc,
            "clinic_id": clinic, "now": NOW}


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


# --- R1 ------------------------------------------------------------------------------------------


def test_vbc_r1_same_tool_call_id_twice_executes_once(install: Any, sim: Any,
                                                      clock: v.FakeClock) -> None:
    """R1. SCAFFOLDING at red (Translator.handle raises NotImplementedError)."""
    async def scenario() -> None:
        wk, call = worker(install, sim, clock), new_call()
        await call_tool(wk, call, "tc-lookup", "lookup", {})
        sid = sid_of(install, call)
        # verify (wrong DOB): the VB1 failures counter is the SQL effect
        r1 = await call_tool(wk, call, "tc-v", "verify", {"dob": DOB_WRONG})
        assert effects(install, sid, sim)["failures"] == 1
        r2 = await call_tool(wk, call, "tc-v", "verify", {"dob": DOB_WRONG})
        assert r2 == r1 and effects(install, sid, sim)["failures"] == 1
        row = must_ledger(install, call, "tc-v")
        assert (row["state"], row["reply_text"], row["claim_token"]) == ("DONE", r1, None)
        assert row["digest"] == request_digest("verify", {"dob": DOB_WRONG})
        await call_tool(wk, call, "tc-v-ok", "verify", {"dob": DOB_OK})
        # availability: minted offer rows are the SQL effect
        a1 = await available(wk, call)
        minted = effects(install, sid, sim)["offers"]
        assert minted >= 1
        a2 = await available(wk, call)
        assert a2 == a1 and effects(install, sid, sim)["offers"] == minted
        assert must_ledger(install, call, "tc-avail")["reply_text"] == a1
        # book: operation rows and appointments are the SQL / simulator effect
        b1 = await call_tool(wk, call, "tc-book", "book", {"option": 1})
        e = effects(install, sid, sim)
        assert (e["ops"], e["appointments"]) == (1, 1), e
        b2 = await call_tool(wk, call, "tc-book", "book", {"option": 1})
        assert b2 == b1
        e2 = effects(install, sid, sim)
        assert (e2["ops"], e2["appointments"]) == (1, 1), e2
        assert v.ops_of(install, sid)[0]["client_op_id"] == client_op_id(
            provider_call_id(call), "tc-book")
        assert must_ledger(install, call, "tc-book")["state"] == "DONE"

    asyncio.run(scenario())


def test_vbc_r1g_claim_on_done_row_replays_and_changes_nothing(install: Any) -> None:
    """R1 at the gateway. SEMANTIC at red (skeleton P0001 instead of REPLAY)."""
    call = new_call()
    seed_call(install, call)
    seed_tool(install, call, "tc-1", "DONE", reply="stored reply")
    before = ledger_json(install, call)
    out = w.gw(install, "claim", {**key(call, "tc-1"), "tool_name": "verify",
                                  "digest": request_digest("verify", {"dob": DOB_WRONG})})
    assert out["outcome"] == "success", out
    assert out["value"]["outcome"] == "REPLAY", out
    assert out["value"]["reply_text"] == "stored reply", out
    assert ledger_json(install, call) == before


# --- R2 ------------------------------------------------------------------------------------------


def test_vbc_r2_concurrent_duplicates_execute_once_second_waits(install: Any, sim: Any,
                                                                clock: v.FakeClock) -> None:
    """R2. SCAFFOLDING at red (Translator.handle raises NotImplementedError)."""
    async def scenario() -> None:
        call = new_call()
        await verified(worker(install, sim, clock, name="w0"), call)
        sid = sid_of(install, call)
        p = VbcPauses()
        p.hold("after_effect")
        a = worker(install, sim, clock, name="wa", pause=p)
        b = worker(install, sim, clock, name="wb", pause=p)
        barrier = BindingBarrier(install, call)
        tasks: list[asyncio.Task[str]] = []
        try:
            tasks.append(asyncio.create_task(available(a, call, "tc-dup")))
            await barrier.wait_for(1)
            tasks.append(asyncio.create_task(available(b, call, "tc-dup")))
            await barrier.wait_for(2)            # both claims wait on the binding row
            assert ledger(install, call, "tc-dup") is None
            barrier.release()
            await asyncio.wait_for(p.reached("after_effect"), 20)
            await asyncio.sleep(1.0)
            assert p.seen.count("after_effect") == 1, p.seen   # exactly one execution
            row = must_ledger(install, call, "tc-dup")
            assert row["state"] == "CLAIMED" and row["reply_text"] is None
            minted = effects(install, sid, sim)["offers"]
            assert minted >= 1
            assert sum(t.done() for t in tasks) == 0     # the duplicate is WAITing
            p.release("after_effect")
            r_a, r_b = await v.settle(*tasks)
        finally:
            barrier.close()
            for t in tasks:
                t.cancel()
        assert isinstance(r_a, str) and r_a == r_b, (r_a, r_b)
        assert effects(install, sid, sim)["offers"] == minted
        row = must_ledger(install, call, "tc-dup")
        assert (row["state"], row["reply_text"]) == ("DONE", r_a)

    asyncio.run(scenario())


# --- R3 ------------------------------------------------------------------------------------------


def test_vbc_r3_same_id_other_arguments_or_name_is_payload_mismatch(install: Any, sim: Any,
                                                                    clock: v.FakeClock) -> None:
    """R3. SCAFFOLDING at red (Translator.handle raises NotImplementedError)."""
    async def scenario() -> None:
        wk, call = worker(install, sim, clock), new_call()
        await call_tool(wk, call, "tc-lookup", "lookup", {})
        sid = sid_of(install, call)
        first = await call_tool(wk, call, "tc-x", "verify", {"dob": DOB_WRONG})
        before_row, before_fx = ledger_json(install, call), effects(install, sid, sim)
        assert before_fx["failures"] == 1
        other_args = await call_tool(wk, call, "tc-x", "verify", {"dob": "1988-08-08"})
        assert isinstance(other_args, str)
        assert ledger_json(install, call) == before_row
        assert effects(install, sid, sim) == before_fx
        other_name = await call_tool(wk, call, "tc-x", "availability", {"visit_type": "VT-1"})
        assert isinstance(other_name, str)
        assert ledger_json(install, call) == before_row
        assert effects(install, sid, sim) == before_fx   # no mint, no second verify
        assert must_ledger(install, call, "tc-x")["reply_text"] == first

    asyncio.run(scenario())


def test_vbc_r3c_concurrent_mismatched_payload_one_executes(install: Any, sim: Any,
                                                            clock: v.FakeClock) -> None:
    """R3 concurrent. SCAFFOLDING at red (Translator.handle raises NotImplementedError)."""
    async def scenario() -> None:
        call = new_call()
        await call_tool(worker(install, sim, clock, name="w0"), call, "tc-lookup", "lookup", {})
        sid = sid_of(install, call)
        a = worker(install, sim, clock, name="wa")
        b = worker(install, sim, clock, name="wb")
        barrier = BindingBarrier(install, call)
        tasks: list[asyncio.Task[str]] = []
        try:
            tasks.append(asyncio.create_task(
                call_tool(a, call, "tc-m", "verify", {"dob": DOB_WRONG})))
            await barrier.wait_for(1)
            tasks.append(asyncio.create_task(
                call_tool(b, call, "tc-m", "verify", {"dob": "1988-08-08"})))
            await barrier.wait_for(2)
            barrier.release()
            outs = await v.settle(*tasks)
        finally:
            barrier.close()
        assert all(isinstance(o, str) for o in outs), outs
        assert effects(install, sid, sim)["failures"] == 1     # exactly one execution
        rows = w.q(install, "SELECT state, digest FROM {schema}.m05_vbc_tool_calls"
                   " WHERE call_id = %s AND tool_call_id = 'tc-m'", (call,))
        assert len(rows) == 1 and rows[0][0] == "DONE", rows
        assert rows[0][1] in {request_digest("verify", {"dob": DOB_WRONG}),
                              request_digest("verify", {"dob": "1988-08-08"})}

    asyncio.run(scenario())


def test_vbc_r3g_claim_with_other_digest_raises_payload_mismatch(install: Any) -> None:
    """R3 at the gateway. SEMANTIC at red (message "VBC skeleton")."""
    call = new_call()
    seed_call(install, call)
    seed_tool(install, call, "tc-1", "DONE", reply="stored reply")
    before = ledger_json(install, call)
    for name, args in (("verify", {"dob": "1988-08-08"}), ("availability", {"visit_type": "VT-1"})):
        out = w.gw(install, "claim", {**key(call, "tc-1"), "tool_name": name,
                                      "digest": request_digest(name, args)})
        assert (out["outcome"], out.get("sqlstate"), out.get("message")) == (
            "error", "P0001", VBC_PAYLOAD_MISMATCH), out
        assert ledger_json(install, call) == before


# --- R4 ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("tool", ["verify", "availability"])
def test_vbc_r4_crash_after_effect_recovers_by_handoff_without_reexecution(
        install: Any, sim: Any, clock: v.FakeClock, tool: str) -> None:
    """R4. SCAFFOLDING at red (Translator.handle raises NotImplementedError)."""
    async def scenario() -> None:
        call = new_call()
        if tool == "verify":
            await call_tool(worker(install, sim, clock, name="w0"), call, "tc-lookup",
                            "lookup", {})
            name, args = "verify", {"dob": DOB_WRONG}
        else:
            await verified(worker(install, sim, clock, name="w0"), call)
            name, args = "availability", {"visit_type": "VT-1"}
        sid = sid_of(install, call)
        dying = VbcPauses()
        dying.kill("after_effect")
        t0 = clock()
        with pytest.raises(v.WorkerKilled):
            await call_tool(worker(install, sim, clock, name="wa", pause=dying), call, "tc-c",
                            name, args)
        row = must_ledger(install, call, "tc-c")
        assert (row["state"], row["reply_text"]) == ("CLAIMED", None)
        assert row["lease_until"] == t0 + timedelta(seconds=LEASE_S)
        dead_token = row["claim_token"]
        assert dead_token is not None
        fx = effects(install, sid, sim)
        if tool == "verify":
            assert fx["failures"] == 1
        else:
            assert fx["offers"] >= 1
        assert (fx["reasons"], fx["items"]) == ([], [])
        clock.advance(seconds=LEASE_S + 1)
        rp = VbcPauses()
        rp.hold("after_recovery_pending")
        redeliver = worker(install, sim, clock, name="wb", pause=rp)
        task = asyncio.create_task(call_tool(redeliver, call, "tc-c", name, args))
        try:
            await asyncio.wait_for(rp.reached("after_recovery_pending"), 20)
            row = must_ledger(install, call, "tc-c")
            assert row["state"] == "RECOVERY_PENDING" and row["reply_text"] is None
            assert row["claim_token"] not in (None, dead_token)
            assert effects(install, sid, sim)["reasons"] == []     # handoff not yet called
        finally:
            rp.release("after_recovery_pending")
        result = (await v.settle(task))[0]
        assert result == CALLBACK_TEXT, result
        row = must_ledger(install, call, "tc-c")
        assert (row["state"], row["reply_text"], row["claim_token"]) == (
            "RECOVERED", CALLBACK_TEXT, None)
        after = effects(install, sid, sim)
        assert (after["failures"], after["offers"]) == (fx["failures"], fx["offers"])
        assert (after["reasons"], after["done"]) == ([REASON], [REASON])
        assert after["items"] == [(REASON, "")]
        assert H1 in redeliver.vb1_gws.calls
        # the redelivery made no verify record and no mint: only the handoff gateways
        assert not {"m05_vb_verify_record", "m05_vb_offer_mint"} & set(redeliver.vb1_gws.calls)
        fenced = w.gw(install, "finish", {**key(call, "tc-c"), "claim_token": dead_token,
                                          "reply_text": "late reply"})
        assert fenced["outcome"] == "success" and fenced["value"]["outcome"] == VBC_FENCED, fenced
        assert must_ledger(install, call, "tc-c")["reply_text"] == CALLBACK_TEXT
        again = await call_tool(worker(install, sim, clock, name="wc"), call, "tc-c", name, args)
        assert again == CALLBACK_TEXT
        assert effects(install, sid, sim) == after

    asyncio.run(scenario())


async def crashed_verify(install: Any, sim: Any, clock: v.FakeClock) -> tuple[str, str]:
    """A lookup, then a wrong-DOB verify that dies at `after_effect`; the lease then expires."""
    call = new_call()
    await call_tool(worker(install, sim, clock, name="w0"), call, "tc-lookup", "lookup", {})
    dying = VbcPauses()
    dying.kill("after_effect")
    with pytest.raises(v.WorkerKilled):
        await call_tool(worker(install, sim, clock, name="wa", pause=dying), call, "tc-c",
                        "verify", {"dob": DOB_WRONG})
    assert must_ledger(install, call, "tc-c")["state"] == "CLAIMED"
    clock.advance(seconds=LEASE_S + 1)
    return call, sid_of(install, call)


VERIFY_WRONG: Final = ("verify", {"dob": DOB_WRONG})


def test_vbc_r4b_crash_after_recovery_pending_then_sweep(install: Any, sim: Any,
                                                         clock: v.FakeClock) -> None:
    """R4b. SCAFFOLDING at red (Translator.handle raises NotImplementedError)."""
    async def scenario() -> None:
        call, sid = await crashed_verify(install, sim, clock)
        dying = VbcPauses()
        dying.kill("after_recovery_pending")
        with pytest.raises(v.WorkerKilled):
            await call_tool(worker(install, sim, clock, name="wb", pause=dying), call, "tc-c",
                            *VERIFY_WRONG)
        row = must_ledger(install, call, "tc-c")
        assert (row["state"], row["recovery_attempts"], row["reply_text"]) == (
            "RECOVERY_PENDING", 0, None)
        fx = effects(install, sid, sim)
        assert (fx["failures"], fx["reasons"], fx["items"]) == (1, [], [])
        replay = await asyncio.wait_for(call_tool(worker(install, sim, clock, name="wc"), call,
                                                  "tc-c", *VERIFY_WRONG), 30)
        assert replay == HOLDING_TEXT, replay          # never a handoff promise
        assert must_ledger(install, call, "tc-c")["state"] == "RECOVERY_PENDING"
        assert effects(install, sid, sim)["items"] == []
        clock.advance(seconds=LEASE_S + 1)
        swept = await worker(install, sim, clock, name="ws").t.recovery_sweep()
        assert swept == 1, swept
        row = must_ledger(install, call, "tc-c")
        assert (row["state"], row["reply_text"]) == ("RECOVERED", CALLBACK_TEXT)
        fx = effects(install, sid, sim)
        assert (fx["failures"], fx["reasons"], fx["done"], fx["items"]) == (
            1, [REASON], [REASON], [(REASON, "")])

    asyncio.run(scenario())


@pytest.mark.parametrize("variant", ["h2_fault", "killed_at_h1", "sw_sweep_first"])
def test_vbc_r4c_h1_committed_h2_not_done_is_not_complete(install: Any, sim: Any,
                                                          clock: v.FakeClock,
                                                          variant: str) -> None:
    """R4c (and the P-H5 / P-H4 equivalents). SCAFFOLDING at red (NotImplementedError)."""
    async def scenario() -> None:
        call, sid = await crashed_verify(install, sim, clock)
        if variant == "h2_fault":
            v.set_hook(install, H2, 1)
            out = await call_tool(worker(install, sim, clock, name="wb"), call, "tc-c",
                                  *VERIFY_WRONG)
            assert out == HOLDING_TEXT, out            # the returned 503 is not complete
            row = must_ledger(install, call, "tc-c")
            assert (row["state"], row["recovery_attempts"], row["reply_text"]) == (
                "RECOVERY_PENDING", 1, None)
            fx = effects(install, sid, sim)
            assert (fx["reasons"], fx["done"], fx["items"]) == ([REASON], [], [])
            # a retry with the fault still armed: still pending, the reason is not duplicated
            clock.advance(seconds=LEASE_S + 1)
            await worker(install, sim, clock, name="ws1").t.recovery_sweep()
            row = must_ledger(install, call, "tc-c")
            assert (row["state"], row["recovery_attempts"]) == ("RECOVERY_PENDING", 2)
            fx = effects(install, sid, sim)
            assert (fx["reasons"], fx["done"], fx["items"]) == ([REASON], [], [])
            replay = await asyncio.wait_for(call_tool(worker(install, sim, clock, name="wc"),
                                                      call, "tc-c", *VERIFY_WRONG), 30)
            assert replay == HOLDING_TEXT, replay
            v.set_hook(install, H2, 0)
        else:
            vb1_dying = v.Pauses()
            vb1_dying.kill("h1_committed")
            with pytest.raises(v.WorkerKilled):
                await call_tool(worker(install, sim, clock, name="wb", vb1_pause=vb1_dying),
                                call, "tc-c", *VERIFY_WRONG)
            # P-H5: right after the death, the committed reason marker is present, done absent
            fx = effects(install, sid, sim)
            assert (fx["reasons"], fx["done"], fx["items"]) == ([REASON], [], [])
            row = must_ledger(install, call, "tc-c")
            assert (row["state"], row["reply_text"]) == ("RECOVERY_PENDING", None)
            if variant == "sw_sweep_first":
                await v.sweepers(install, sim, clock).sweep_handoff()
                assert effects(install, sid, sim)["items"] == [(REASON, "")]
                assert must_ledger(install, call, "tc-c")["state"] == "RECOVERY_PENDING"
        clock.advance(seconds=LEASE_S + 1)
        await worker(install, sim, clock, name="ws2").t.recovery_sweep()
        row = must_ledger(install, call, "tc-c")
        assert (row["state"], row["reply_text"]) == ("RECOVERED", CALLBACK_TEXT)
        fx = effects(install, sid, sim)
        assert (fx["reasons"], fx["done"], fx["items"]) == ([REASON], [REASON], [(REASON, "")])
        assert fx["failures"] == 1

    asyncio.run(scenario())


def test_vbc_r4d_h1_lost_before_commit_stays_pending_then_recovers(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """R4d. SCAFFOLDING at red (Translator.handle raises NotImplementedError)."""
    async def scenario() -> None:
        call, sid = await crashed_verify(install, sim, clock)
        wb = worker(install, sim, clock, name="wb")
        wb.vb1_gws.plan[H1] = "before"
        out = await call_tool(wb, call, "tc-c", *VERIFY_WRONG)
        assert out == HOLDING_TEXT, out
        assert H1 + ":lost-before" in wb.vb1_gws.calls
        row = must_ledger(install, call, "tc-c")
        assert (row["state"], row["recovery_attempts"], row["reply_text"]) == (
            "RECOVERY_PENDING", 1, None)
        fx = effects(install, sid, sim)
        assert (fx["reasons"], fx["done"], fx["items"]) == ([], [], [])
        assert health_pending(install, clock()) == 0
        clock.advance(minutes=11)
        assert health_pending(install, clock()) == 1     # the 10-minute health count
        await worker(install, sim, clock, name="ws").t.recovery_sweep()
        row = must_ledger(install, call, "tc-c")
        assert (row["state"], row["reply_text"]) == ("RECOVERED", CALLBACK_TEXT)
        assert effects(install, sid, sim)["items"] == [(REASON, "")]
        assert health_pending(install, clock()) == 0

    asyncio.run(scenario())


def test_vbc_r4d2_returned_refusal_from_handoff_is_not_complete(install: Any, sim: Any,
                                                                clock: v.FakeClock) -> None:
    """R4d2. SCAFFOLDING at red (Translator.handle raises NotImplementedError)."""
    async def scenario() -> None:
        call, sid = await crashed_verify(install, sim, clock)
        dying = VbcPauses()
        dying.kill("after_recovery_pending")
        with pytest.raises(v.WorkerKilled):
            await call_tool(worker(install, sim, clock, name="wb", pause=dying), call, "tc-c",
                            *VERIFY_WRONG)
        bad_token = v.sha("vbc-misconfigured-line-token")
        for attempt in (1, 2):
            clock.advance(seconds=LEASE_S + 1)
            misconfigured = worker(install, sim, clock, name=f"wbad{attempt}",
                                   token_sha256=bad_token)
            await misconfigured.t.recovery_sweep()
            assert H1 in misconfigured.vb1_gws.calls     # handoff was called and refused
            row = must_ledger(install, call, "tc-c")
            assert (row["state"], row["recovery_attempts"], row["reply_text"]) == (
                "RECOVERY_PENDING", attempt, None)
            fx = effects(install, sid, sim)
            assert (fx["reasons"], fx["items"]) == ([], [])
        clock.advance(seconds=LEASE_S + 1)
        await worker(install, sim, clock, name="wfixed").t.recovery_sweep()
        row = must_ledger(install, call, "tc-c")
        assert (row["state"], row["reply_text"]) == ("RECOVERED", CALLBACK_TEXT)
        assert effects(install, sid, sim)["items"] == [(REASON, "")]

    asyncio.run(scenario())


def test_vbc_r4e_crash_after_handoff_returned_before_recovered(install: Any, sim: Any,
                                                               clock: v.FakeClock) -> None:
    """R4e. SCAFFOLDING at red (Translator.handle raises NotImplementedError)."""
    async def scenario() -> None:
        call, sid = await crashed_verify(install, sim, clock)
        dying = VbcPauses()
        dying.kill("after_handoff_return")
        with pytest.raises(v.WorkerKilled):
            await call_tool(worker(install, sim, clock, name="wb", pause=dying), call, "tc-c",
                            *VERIFY_WRONG)
        row = must_ledger(install, call, "tc-c")
        assert (row["state"], row["reply_text"]) == ("RECOVERY_PENDING", None)
        fx = effects(install, sid, sim)
        assert (fx["reasons"], fx["done"], fx["items"]) == ([REASON], [REASON], [(REASON, "")])
        clock.advance(seconds=LEASE_S + 1)
        assert await worker(install, sim, clock, name="ws").t.recovery_sweep() == 1
        row = must_ledger(install, call, "tc-c")
        assert (row["state"], row["reply_text"]) == ("RECOVERED", CALLBACK_TEXT)
        fx = effects(install, sid, sim)
        assert (fx["reasons"], fx["done"], fx["items"]) == ([REASON], [REASON], [(REASON, "")])

    asyncio.run(scenario())


# --- R4f -----------------------------------------------------------------------------------------


def test_vbc_r4f_recovered_refuses_non_predicate_kinds_and_repeat_is_noop(install: Any) -> None:
    """R4f at the gateway. SEMANTIC at red (message "VBC skeleton" instead of VBC_NOT_COMPLETE)."""
    call = new_call()
    seed_call(install, call)
    seed_tool(install, call, "tc-rp", "RECOVERY_PENDING", token=str(uuid.uuid4()))
    before = ledger_json(install, call)
    for kind in ("TEMPORARILY_UNAVAILABLE", "HANDOFF_QUEUED", "VERIFIED", "SESSION_ENDED",
                 "BOOKING_IN_PROGRESS"):
        out = w.gw(install, "recovered", {**key(call, "tc-rp"), "kind": kind,
                                          "reply_text": "not a promise"})
        assert (out["outcome"], out.get("sqlstate"), out.get("message")) == (
            "error", "P0001", VBC_NOT_COMPLETE), (kind, out)
        assert ledger_json(install, call) == before, kind
    done = w.gw(install, "recovered", {**key(call, "tc-rp"), "kind": "HANDOFF",
                                       "reply_text": CALLBACK_TEXT})
    assert done["outcome"] == "success", done
    assert done["value"] == {"outcome": "RECOVERED", "reply_text": CALLBACK_TEXT}, done
    row = must_ledger(install, call, "tc-rp")
    assert (row["state"], row["reply_text"], row["claim_token"]) == (
        "RECOVERED", CALLBACK_TEXT, None)
    after = ledger_json(install, call)
    repeat = w.gw(install, "recovered", {**key(call, "tc-rp"), "kind": "HANDOFF",
                                         "reply_text": "another text"})
    assert repeat["outcome"] == "success", repeat
    assert repeat["value"] == {"outcome": "NOOP", "reply_text": CALLBACK_TEXT}, repeat
    assert ledger_json(install, call) == after


# --- R4g -----------------------------------------------------------------------------------------


def test_vbc_r4g_handoff_queued_while_booking_then_recovered_after_finalization(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """R4g. SCAFFOLDING at red (Translator.handle raises NotImplementedError)."""
    async def scenario() -> None:
        call = new_call()
        w0 = worker(install, sim, clock, name="w0")
        await verified(w0, call)
        await available(w0, call)
        sid = sid_of(install, call)
        dying = VbcPauses()
        dying.kill("after_effect")
        with pytest.raises(v.WorkerKilled):
            await call_tool(worker(install, sim, clock, name="wa", pause=dying), call, "tc-c",
                            "verify", {"dob": DOB_OK})
        clock.advance(seconds=LEASE_S + 1)
        vb1_hold = v.Pauses()
        vb1_hold.hold("after_intent")
        booker = worker(install, sim, clock, name="wbook", vb1_pause=vb1_hold)
        book = asyncio.create_task(call_tool(booker, call, "tc-book", "book", {"option": 1}))
        try:
            await asyncio.wait_for(vb1_hold.reached("after_intent"), 20)
            assert effects(install, sid, sim)["status"] == "BOOKING"
            out = await call_tool(worker(install, sim, clock, name="wb"), call, "tc-c",
                                  "verify", {"dob": DOB_OK})
            assert out == HOLDING_TEXT, out          # HANDOFF_QUEUED is not complete
            row = must_ledger(install, call, "tc-c")
            assert (row["state"], row["recovery_attempts"], row["reply_text"]) == (
                "RECOVERY_PENDING", 1, None)
            fx = effects(install, sid, sim)
            assert (fx["status"], fx["reasons"], fx["items"], fx["ops"]) == (
                "BOOKING", [REASON], [], 1)
        finally:
            vb1_hold.release("after_intent")
        await v.settle(book)
        assert must_ledger(install, call, "tc-book")["state"] == "DONE"
        fx = effects(install, sid, sim)
        assert fx["status"] not in ("OPEN", "VERIFIED", "BOOKING"), fx
        clock.advance(seconds=LEASE_S + 1)
        await worker(install, sim, clock, name="ws").t.recovery_sweep()
        row = must_ledger(install, call, "tc-c")
        assert row["state"] == "RECOVERED" and row["reply_text"] is not None
        fx = effects(install, sid, sim)
        assert (fx["reasons"], fx["done"], fx["items"]) == ([REASON], [REASON], [(REASON, "")])
        assert (fx["ops"], fx["appointments"]) == (1, 1)

    asyncio.run(scenario())


# --- R5 ------------------------------------------------------------------------------------------


def test_vbc_r5_book_crash_reexecutes_with_same_client_op_id(install: Any, sim: Any,
                                                             clock: v.FakeClock) -> None:
    """R5. SCAFFOLDING at red (Translator.handle raises NotImplementedError)."""
    async def scenario() -> None:
        call = new_call()
        w0 = worker(install, sim, clock, name="w0")
        await verified(w0, call)
        await available(w0, call)
        sid = sid_of(install, call)
        dying = VbcPauses()
        dying.kill("after_effect")
        with pytest.raises(v.WorkerKilled):
            await call_tool(worker(install, sim, clock, name="wa", pause=dying), call, "tc-bk",
                            "book", {"option": 1})
        row = must_ledger(install, call, "tc-bk")
        assert row["state"] == "CLAIMED" and isinstance(row["resolved_payload"], dict)
        payload, dead_token = row["resolved_payload"], row["claim_token"]
        coid = client_op_id(provider_call_id(call), "tc-bk")
        ops = v.ops_of(install, sid)
        assert len(ops) == 1 and ops[0]["client_op_id"] == coid, ops
        assert effects(install, sid, sim)["appointments"] == 1
        clock.advance(seconds=LEASE_S + 1)
        wb = worker(install, sim, clock, name="wb")
        out = await call_tool(wb, call, "tc-bk", "book", {"option": 1})
        assert B1 in wb.vb1_gws.calls and H1 not in wb.vb1_gws.calls   # re-executed, no handoff
        op = v.ops_of(install, sid)
        assert len(op) == 1 and op[0]["client_op_id"] == coid, op
        assert out == json.loads(v.stored_response(install, op[0]["op_id"]))["text"]
        fx = effects(install, sid, sim)
        assert (fx["ops"], fx["appointments"], fx["reasons"]) == (1, 1, [])
        row = must_ledger(install, call, "tc-bk")
        assert (row["state"], row["reply_text"], row["resolved_payload"]) == ("DONE", out, payload)
        fenced = w.gw(install, "finish", {**key(call, "tc-bk"), "claim_token": dead_token,
                                          "reply_text": "late"})
        assert fenced["outcome"] == "success" and fenced["value"]["outcome"] == VBC_FENCED, fenced
        assert must_ledger(install, call, "tc-bk")["reply_text"] == out

    asyncio.run(scenario())


# --- R6 ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("tool", ["verify", "book"])
def test_vbc_r6_slow_claimant_crosses_lease_and_is_fenced(install: Any, sim: Any,
                                                          clock: v.FakeClock, tool: str) -> None:
    """R6. SCAFFOLDING at red (Translator.handle raises NotImplementedError)."""
    async def scenario() -> None:
        call = new_call()
        w0 = worker(install, sim, clock, name="w0")
        if tool == "verify":
            await call_tool(w0, call, "tc-lookup", "lookup", {})
            name, args = "verify", {"dob": DOB_WRONG}
        else:
            await verified(w0, call)
            await available(w0, call)
            name, args = "book", {"option": 1}
        sid = sid_of(install, call)
        slow_p = VbcPauses()
        slow_p.hold("after_effect")
        slow = asyncio.create_task(call_tool(worker(install, sim, clock, name="wslow",
                                                    pause=slow_p), call, "tc-s", name, args))
        try:
            await asyncio.wait_for(slow_p.reached("after_effect"), 20)
            slow_token = must_ledger(install, call, "tc-s")["claim_token"]
            clock.advance(seconds=LEASE_S + 1)           # the live claimant crosses its lease
            taken = await call_tool(worker(install, sim, clock, name="wfast"), call, "tc-s",
                                    name, args)
            row = must_ledger(install, call, "tc-s")
            if tool == "verify":
                assert taken == CALLBACK_TEXT
                assert (row["state"], row["reply_text"]) == ("RECOVERED", CALLBACK_TEXT)
            else:
                assert (row["state"], row["reply_text"]) == ("DONE", taken)
            assert row["claim_token"] != slow_token
        finally:
            slow_p.release("after_effect")
        slow_out = (await v.settle(slow))[0]
        assert slow_out == taken, (slow_out, taken)       # FENCED: the caller gets the stored reply
        row = must_ledger(install, call, "tc-s")
        assert row["reply_text"] == taken
        fx = effects(install, sid, sim)
        if tool == "verify":
            assert (fx["failures"], fx["items"]) == (1, [(REASON, "")])
        else:
            assert (fx["ops"], fx["appointments"], fx["reasons"]) == (1, 1, [])

    asyncio.run(scenario())


# --- R7 ------------------------------------------------------------------------------------------


def test_vbc_r7_stale_finish_with_wrong_token_is_fenced(install: Any) -> None:
    """R7 at the gateway. SEMANTIC at red (P0001 VBC skeleton instead of a returned status)."""
    call, token = new_call(), str(uuid.uuid4())
    seed_call(install, call)
    seed_tool(install, call, "tc-1", "CLAIMED", token=token)
    before = ledger_json(install, call)
    wrong = w.gw(install, "finish", {**key(call, "tc-1"), "claim_token": str(uuid.uuid4()),
                                     "reply_text": "stale"})
    assert wrong["outcome"] == "success", wrong
    assert wrong["value"] == {"outcome": VBC_FENCED, "reply_text": None}, wrong
    assert ledger_json(install, call) == before
    ok = w.gw(install, "finish", {**key(call, "tc-1"), "claim_token": token,
                                  "reply_text": "the reply"})
    assert ok["outcome"] == "success" and ok["value"] == {"outcome": "FINISHED"}, ok
    row = must_ledger(install, call, "tc-1")
    assert (row["state"], row["reply_text"], row["claim_token"]) == ("DONE", "the reply", None)
    after = ledger_json(install, call)
    again = w.gw(install, "finish", {**key(call, "tc-1"), "claim_token": token,
                                     "reply_text": "overwrite"})
    assert again["outcome"] == "success", again
    assert again["value"] == {"outcome": VBC_FENCED, "reply_text": "the reply"}, again
    assert ledger_json(install, call) == after


# --- R8 ------------------------------------------------------------------------------------------


def test_vbc_r8_other_clinic_cannot_claim_read_or_finish(install: Any) -> None:
    """R8 at the gateway. SEMANTIC at red (P0001 VBC skeleton instead of P0002 VBC_NOT_FOUND)."""
    call, token = new_call(), str(uuid.uuid4())
    digest = request_digest("verify", {"dob": DOB_WRONG})
    seed_call(install, call)
    seed_tool(install, call, "tc-done", "DONE", reply="clinic A reply")
    seed_tool(install, call, "tc-claimed", "CLAIMED", token=token)
    seed_tool(install, call, "tc-rp", "RECOVERY_PENDING", token=str(uuid.uuid4()))
    before = ledger_json(install, call)
    attempts = {
        "claim-replay": ("claim", {**key(call, "tc-done", v.CLINIC_B), "tool_name": "verify",
                                   "digest": digest}),
        "claim-new": ("claim", {**key(call, "tc-new", v.CLINIC_B), "tool_name": "verify",
                                "digest": digest}),
        "finish": ("finish", {**key(call, "tc-claimed", v.CLINIC_B), "claim_token": token,
                              "reply_text": "clinic B"}),
        "recovered": ("recovered", {**key(call, "tc-rp", v.CLINIC_B), "kind": "HANDOFF",
                                    "reply_text": "clinic B"}),
    }
    for label, (gateway, command) in attempts.items():
        out = w.gw(install, gateway, command)
        assert (out["outcome"], out.get("sqlstate"), out.get("message")) == (
            "error", "P0002", VBC_NOT_FOUND), (label, out)
        assert "clinic A reply" not in json.dumps(out), label
        assert ledger_json(install, call) == before, label
    control = w.gw(install, "claim", {**key(call, "tc-done"), "tool_name": "verify",
                                      "digest": digest})
    assert control["outcome"] == "success", control
    assert control["value"] == {"outcome": "REPLAY", "reply_text": "clinic A reply"}, control
