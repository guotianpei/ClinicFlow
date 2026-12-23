"""vbc (connected booking P1a) replay ledger: frozen-candidate RED tests, design v1r3 C3 and 2b,
section 3 rows R1-R3, R4, R4b, R4c, R4d, R4d2, R4e, R4h, R4i, R4f, R4g, R5-R8. SYNTHETIC ONLY.

RECOVERY_PENDING replay rule (lead decision on Codex F1; stated in full in the `vbc_vapi` module
docstring): a RECOVERY_PENDING row carries a recovery lease (`claim_token`, `lease_until = now +
LEASE_S`). A claim on it with the same digest WAITs while that lease is live; once it has expired
the request takes the recovery (new token, lease renewed, previous token fenced) and calls VB1
`handoff(staff_request)` ONCE. HANDOFF -> RECOVERED with VB1's callback text; not complete ->
still RECOVERY_PENDING, `recovery_attempts` + 1, lease kept, HOLDING_TEXT at once (no waiting, no
second attempt in the request). A WAIT re-claims every WAIT_POLL_S until BUDGET_S has passed on
the INJECTED clock, then HOLDING_TEXT with no effect; nothing is decided by the wall clock.
`recovery_sweep` attempts only rows whose recovery lease has expired. BUDGET_S (15 s) < LEASE_S
(30 s), so a replay that starts as the lease is taken exhausts its budget inside the lease.
Recovery ownership is fenced (rule 6, Codex F1 on 5829988): `m05_vbc_recovered` and
`m05_vbc_recovery_attempt` carry the attempt's `claim_token` and mutate only a RECOVERY_PENDING
row holding that CURRENT token; a stale token RETURNS VBC_FENCED and changes nothing. The only
token-independent case is a repeat `recovered` on a RECOVERED row (NOOP, stored reply).
Rows observe WAIT through the gateway spy (`VbcGateways.calls`: at least two `m05_vbc_claim`
calls while the task is still running), then advance the FakeClock past BUDGET_S; GUARD_S and
PROMPT_S are real-time hang guards, never contract timings.

Payload mismatch (Codex F3): the model-facing reply is `vbc_contract.MISMATCH_TEXT` (the approved
BUDGET_TEXT wording), never the stored reply; no VB1 call; stored row unchanged.

Every row runs on a REAL vbc-provisioned tenant (t252, `vbc_support.t_vbc_install`) with the REAL,
UNCHANGED VB1 `VoiceBookingService` and the VB1 simulator. Translator rows drive
`Translator.handle` with Vapi-shaped `tool-calls` messages and `Translator.recovery_sweep`;
gateway rows call `m05_vbc_<name>(jsonb)` directly through `vbc_support.gw`. Each row asserts at
its own step BOTH the vbc ledger row (state, recovery_attempts, reply_text, claim_token) AND the
VB1 state (session status, handoff_reasons / handoff_done, items, `failures`, minted offer rows,
operations, simulator appointments).

v1r16 verify oracle (Codex review of self-report 213efa3c, findings 1-4; file
`codex_vbc-p1a-self-report-213efa3c-review.md`). VB1's REAL effect of a wrong-DOB verify on an
OPEN session (vb_units DOB_CHECK mismatch -> `_ADD_REASON`; then `VoiceBookingService.verify` ->
`_after_record` -> H2) is `WRONG_DOB_FX`: reason `verification_failed`, ONE `verification_failed`
item, that reason done, status OPEN -> PENDING_STAFF (terminal for verify: a later verify cannot
restore VERIFIED and `offers` refuses it), reply VB1's HANDOFF text. `failures` is the booking
F-fail counter (vb_units 1195 / 1239); it stays 0 here and is asserted only as that invariant,
never as an execution counter (v1r15 wrongly asserted `failures == 1` and empty reasons). After
a completed recovery `handoff(staff_request)` the session is `RECOVERED_FX` (both reasons done,
both items, still PENDING_STAFF); the existing `verification_failed` item stays whenever a later
staff_request handoff is pending or fails (`H1_ONLY_FX` when H1 committed and H2 did not).
Because VB1 deduplicates reasons (`_ADD_REASON`) and items (UNIQUE(session_id, reason,
discriminator), H2 ON CONFLICT DO NOTHING, pending reasons only), those SQL effects cannot tell
one verify execution from two. Every row therefore also asserts an INDEPENDENT invocation count
at the service boundary: each worker's VB1 service is `CountingService`, the binding file's
recorder pattern (a subclass of the real, unchanged `VoiceBookingService` that only records and
delegates), which records every `verify` invocation at ENTRY, so an invocation that returns early
(LOOKUP on a terminal session), raises or dies is counted too. `verifies(...)` is asserted at the
initial execution (exactly 1), on replay, for a concurrent loser and in recovery (0 more). A
double-invocation mutant of the Translator's verify path fails those assertions while every SQL
effect assertion still holds.

Crash seam: the Translator's `pause` argument is awaited at the named points of
`vbc_contract.PAUSE_POINTS` (each documented there); this file uses `after_effect`,
`after_recovery_pending` and `after_handoff_return`. A `vbc_support.VbcPauses` raising
`vb1_support.WorkerKilled` (a BaseException) is a worker death there. Lease expiry is the injected
`vb1_support.FakeClock` advanced past `LEASE_S` (30 s); the Translator passes its clock's `now` to
every gateway, so `lease_until = now + 30 s`.

Case ids, what each asserts, and the expected red outcome. Translator rows are SCAFFOLDING at
red: `Translator.handle` / `recovery_sweep` raise NotImplementedError("VBC skeleton") at the first
call, before any semantic assertion is reachable. Gateway rows are SEMANTIC at red: the skeleton
gateway raises P0001 "VBC skeleton" where the row expects a specific outcome.
- R1 (Translator): the same toolCallId twice for verify (wrong DOB), availability and book: one
  execution, identical reply, ledger DONE with that reply (and for verify the pinned request
  digest). verify: one VB1 verify invocation (recorder) at the execution and none on replay,
  `WRONG_DOB_FX` at each step (reply VB1's HANDOFF text), the wrong-DOB session pinned terminal
  PENDING_STAFF and NOT reused. availability and book run on an INDEPENDENTLY initialised call
  verified with DOB_OK (v1r16, Codex 213efa3c finding 3): offer rows n, ops 1, appointments 1,
  pinned client_op_id, unchanged on replay. Red: SCAFFOLDING (NotImplementedError).
- R1g (gateway): claim on a DONE row with the same digest returns REPLAY with the stored reply and
  changes nothing. Red: SEMANTIC (P0001 VBC skeleton instead of REPLAY).
- R2 (Translator, concurrent): two workers deliver the same toolCallId behind a binding-row lock
  barrier (pg_blocking_pids shows both waiting); exactly one reaches `after_effect`, the other
  WAITs and then returns the same reply; offers minted once (the DOB_OK setup verify: exactly one
  VB1 verify invocation). Red: SCAFFOLDING.
- R3 (Translator): same id with other arguments, then with another tool name: the reply is
  MISMATCH_TEXT and not the stored reply, no VB1 call, no execution, ledger row unchanged; control:
  the identical payload replays exactly the stored reply. VB1 state `WRONG_DOB_FX` after the one
  execution and unchanged after; one VB1 verify invocation in total. Red: SCAFFOLDING.
- R3c (Translator, concurrent): same id, different arguments, both behind the barrier: exactly
  one VB1 verify invocation across both workers (the loser makes none), `WRONG_DOB_FX`, one DONE
  ledger row; its digest names the winner, whose request got the stored reply; the loser got
  MISMATCH_TEXT, not the winner's text. Red: SCAFFOLDING.
- R3g (gateway): claim with another digest on a DONE row raises P0001 VBC_PAYLOAD_MISMATCH, row
  unchanged. Red: SEMANTIC (message "VBC skeleton").
- R4[verify|availability] (Translator): death at `after_effect` (verify: one VB1 verify
  invocation, `WRONG_DOB_FX`; availability: offers minted, no reason); redelivery after the lease
  does NOT re-execute (no verify invocation, offer rows unchanged); RECOVERY_PENDING with a new
  token (observed at `after_recovery_pending`, reasons still the execution's), then RECOVERED with
  VB1's callback text; exactly one staff_request item added (verify: `RECOVERED_FX`); the dead
  token's finish is FENCED; a later replay invokes nothing. Red: SCAFFOLDING.
- R4b[redelivery|sweep] (Translator): death at `after_recovery_pending` (recovery lease live,
  lease_until = death time + LEASE_S); a healthy replay WAITs (>= 2 claims, no handoff), and after
  the injected clock passes BUDGET_S returns HOLDING_TEXT (no promise) with the lease columns
  unchanged; a sweep inside the lease returns 0 with no handoff; after the lease the redelivery
  (or the sweep) calls handoff once: RECOVERED with VB1's text, `RECOVERED_FX`; an
  ordinary finish with the dead recovery token on the completed row is FENCED (stored reply); the
  dead token's `recovered` is the terminal NOOP (stored reply, nothing changed) and its
  `recovery_attempt` is FENCED, nothing changed; a later replay returns the stored text. The
  crashed execution made one VB1 verify invocation; no later worker makes any. VB1 state is
  `WRONG_DOB_FX` until the convergence. Red: SCAFFOLDING.
- R4c[h2_fault] (Translator): H2 item fault armed: the 503 is NOT complete: HOLDING_TEXT at once,
  one handoff call, RECOVERY_PENDING, lease kept, staff_request recorded but not done, no new item
  (`H1_ONLY_FX`: the verification_failed item stays), recovery_attempts 1; a replay inside that
  lease WAITs then HOLDING_TEXT after the injected budget, no handoff; lease expired, fault armed:
  sweep -> attempts 2, then replay -> HOLDING_TEXT at once, attempts 3, reason never duplicated;
  fault cleared, lease expired, sweep: RECOVERED, `RECOVERED_FX`. No recovery worker invokes VB1
  verify. Red: SCAFFOLDING.
- R4c[killed_at_h1] (P-H5 equivalent): VB1 worker killed at `h1_committed` during the recovery
  handoff: RIGHT AFTER the death the staff_request marker is present and not done, no
  staff_request item (`H1_ONLY_FX`), ledger RECOVERY_PENDING; sweep without SW: HANDOFF,
  RECOVERED, `RECOVERED_FX`. Red: SCAFFOLDING.
- R4c[sw_sweep_first] (P-H4 equivalent): as above, then VB1's SW handoff sweep makes the
  staff_request item first; the vbc sweep still returns HANDOFF: RECOVERED, still exactly the two
  items. Red: SCAFFOLDING.
- R4d (Translator): H1 lost before commit (raised connection error): HOLDING_TEXT at once after
  one handoff call, RECOVERY_PENDING, no staff_request reason (`WRONG_DOB_FX` unchanged), attempts
  1; the 10-minute health count shows the row; sweep: RECOVERED, `RECOVERED_FX`.
  Red: SCAFFOLDING.
- R4d2 (Translator): a RETURNED refusal (wrong line token, a configuration fault) from handoff in
  the sweep: not complete, attempts rise on each sweep, no staff_request reason or item
  (`WRONG_DOB_FX` unchanged); the corrected configuration then converges: RECOVERED,
  `RECOVERED_FX` (v1r16: the v1r15 final expectation of one item only was latent-wrong).
  Red: SCAFFOLDING.
- R4e (Translator): death at `after_handoff_return` (VB1 returned HANDOFF, staff_request item
  committed: `RECOVERED_FX`): ledger still RECOVERY_PENDING; the next sweep: HANDOFF, RECOVERED,
  still `RECOVERED_FX`. Red: SCAFFOLDING.
- R4h (Translator, F1 control): a not-complete attempt (H1 lost before commit, one-shot) returns
  HOLDING_TEXT at once after ONE handoff call, lease not released; a healthy replay inside the
  lease never calls handoff, is still WAITing after BUDGET_S + 1 s of REAL time (no wall-clock
  budget) and returns HOLDING_TEXT only after the injected clock passes BUDGET_S; after the lease
  a healthy replay converges: one handoff, RECOVERED, `RECOVERED_FX`; no verify invocation after
  the crashed execution. Red: SCAFFOLDING.
- R4i[complete|not_complete] (Translator, concurrent, F1 fencing): recovery worker A takes the
  recovery (token tA) and is HELD at `after_handoff_return` (its handoff returned HANDOFF, or for
  not_complete raised: H1 lost before commit); A's lease expires on the FakeClock; worker B takes
  the recovery (tB != tA, new lease) and is HELD there too, so the row is still RECOVERY_PENDING.
  A resumes: its `m05_vbc_recovered` (complete) / `m05_vbc_recovery_attempt` (not_complete) is
  FENCED: A gets HOLDING_TEXT, B's row unchanged (RECOVERY_PENDING, attempts 0, B's lease_until,
  claim_token tB, reply NULL); then tA calls of BOTH gateways directly return VBC_FENCED and
  change nothing, all BEFORE B is terminal. Current-token control: B resumes and completes with tB:
  RECOVERED with VB1's text, `RECOVERED_FX` (while A is held: complete `RECOVERED_FX`,
  not_complete `WRONG_DOB_FX`); neither recovery worker invokes VB1 verify. Red: SCAFFOLDING.
- R4f (gateway): with the row's CURRENT token, m05_vbc_recovered with TEMPORARILY_UNAVAILABLE,
  HANDOFF_QUEUED (and other non-predicate kinds) raises P0001 VBC_NOT_COMPLETE, row
  byte-unchanged; a STALE token returns VBC_FENCED (reply null) for recovered (HANDOFF and a
  non-predicate kind) and for recovery_attempt, row byte-unchanged; current-token controls:
  recovery_attempt ATTEMPTED (attempts 1, token and lease kept), then HANDOFF completes; a repeat
  on RECOVERED with the old or a foreign token is a NOOP returning the stored reply, and
  recovery_attempt there is VBC_FENCED with the stored reply, nothing changed.
  Red: SEMANTIC (message "VBC skeleton").
- R4g (Translator): recovery handoff while a VB1 booking is held at `after_intent`: HANDOFF_QUEUED
  is not complete (HOLDING_TEXT at once after one handoff call, RECOVERY_PENDING, attempts 1,
  0 items, session BOOKING); after the booking
  finalizes the sweep gets HANDOFF: RECOVERED, exactly 1 item, 1 op, 1 appointment. The verify
  here is DOB_OK on a VERIFIED session (no verification_failed effect, v1r16 finding 4): the
  crashed execution is exactly one VB1 verify invocation (an early return on the non-OPEN
  session), the recovery workers make none. Red: SCAFFOLDING.
- R5 (Translator): book dies at `after_effect` (VB1 booked); redelivery after the lease
  RE-EXECUTES with the stored resolved_payload and the pinned client_op_id; VB1 replays: exactly 1
  operation, 1 appointment, no handoff reason; dead token FENCED. Red: SCAFFOLDING.
- R6[verify|book] (Translator): a live slow claimant held at `after_effect` crosses the lease; a
  redelivery takes over per the tool rule; on release the slow finish is FENCED, its reply is not
  stored, and its caller receives the stored reply. verify: the slow claimant made the one VB1
  verify invocation, the takeover none; final `RECOVERED_FX`. Red: SCAFFOLDING.
- R7 (gateway): finish with a wrong token on CLAIMED, and a repeated finish on DONE: returned
  VBC_FENCED, row unchanged; the right token finishes. Red: SEMANTIC (P0001 VBC skeleton).
- R8 (gateway): clinic B's claim (replay read and new claim), finish, recovered and
  recovery_attempt (each with the row's real token) on clinic A's ledger rows: P0002
  VBC_NOT_FOUND, nothing changed, no row inserted; clinic A's control replays.
  Red: SEMANTIC (P0001 VBC skeleton instead of P0002).

Interface assumptions (the executable freeze reviews these):
- The Translator interface (constructor and ports, settings, message and reply shapes, tool
  arguments, provider_call_id / client_op_id, request digest, flat gateway command shapes and the
  returned claim / finish / recovered values) is the ONE shared contract stated in
  `vbc_support`'s module docstring and built by its helpers (`settings`, `tool_calls`,
  `only_result`, `request_digest`, `tool_key`, `seed_binding`, `VbcGateways`, `FaultGateways`,
  `VbcPauses`, `translator`, `binding_lock`); the pause points are `vbc_contract.PAUSE_POINTS`.
- The vbc health count is the ledger rows in RECOVERY_PENDING with created_at older than 10 min
  of the Translator clock.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

import m02_support
import pytest
import vb1_support as v
import vbc_support as w

from haloflow.m05.vb_booking import Reply, VoiceBookingService
from haloflow.m05.vbc_contract import (
    BUDGET_S,
    HOLDING_TEXT,
    LEASE_S,
    MISMATCH_TEXT,
    PAUSE_POINTS,
    VBC_FENCED,
    VBC_NOT_COMPLETE,
    VBC_NOT_FOUND,
    VBC_PAYLOAD_MISMATCH,
    client_op_id,
)

pytestmark = pytest.mark.postgres

ORG: Final = w.ORG
DOB_OK: Final = w.DOB_OK
DOB_WRONG: Final = "1999-09-09"
REASON: Final = "staff_request"
H1, H2 = "m05_vb_handoff_request", "m05_vb_handoff_process"
B1: Final = "m05_vb_book_intent"
#: VB1's own handoff reply text for clinic A (pinned in vb1_support, test-owned)
CALLBACK_TEXT: Final = v.CALLBACK_SENTENCE.format(callback=v.CALLBACK)
NOW: Final = w.NOW
LEDGER_COLS: Final = ("state", "recovery_attempts", "reply_text", "claim_token", "tool_name",
                      "digest", "resolved_payload", "lease_until", "clinic_id", "created_at")
assert {"after_effect", "after_recovery_pending", "after_handoff_return"} <= set(PAUSE_POINTS)

# --- VB1's real verify effects (v1r16 oracle, module docstring) ---------------------------------

VF: Final = "verification_failed"
#: a wrong-DOB verify on an OPEN session: DOB_CHECK mismatch -> _ADD_REASON (the SQL record);
#: the service's _after_record -> H2: the item, the done marker, OPEN -> PENDING_STAFF.
#: `failures` (booking F-fail only) stays 0: an invariant, not an execution counter
WRONG_DOB_FX: Final = {"status": "PENDING_STAFF", "failures": 0, "reasons": [VF], "done": [VF],
                       "items": [(VF, "")]}
#: then a recovery handoff(staff_request) whose H1 committed but whose H2 did not
H1_ONLY_FX: Final = {**WRONG_DOB_FX, "reasons": [VF, REASON]}
#: then a completed recovery handoff(staff_request): both reasons done, both items
RECOVERED_FX: Final = {"status": "PENDING_STAFF", "failures": 0, "reasons": [VF, REASON],
                       "done": [VF, REASON], "items": [(REASON, ""), (VF, "")]}


# --- workers over the shared ports (vbc_support) -------------------------------------------------

VbcPauses = w.VbcPauses
request_digest = w.request_digest
provider_call_id = w.pcid
new_call = w.new_call


class CountingService(VoiceBookingService):
    """The real, UNCHANGED VB1 service (the binding file's `RecordingService` pattern: a subclass
    that only records and delegates). Every `verify` invocation is recorded at ENTRY, before it
    is delegated, so an invocation that returns early (LOOKUP on a terminal session), raises or
    dies is counted too; this is the independent execution count the deduplicating VB1 SQL
    effects cannot give (Codex 213efa3c finding 2). `replies` records each completed reply."""

    def __init__(self, *args: Any, **kw: Any) -> None:
        super().__init__(*args, **kw)
        self.verify_inputs: list[dict[str, Any]] = []
        self.replies: list[tuple[str, Reply]] = []

    async def verify(self, auth: Any, session_id: str, verifier_input: dict[str, Any]) -> Reply:
        self.verify_inputs.append(json.loads(json.dumps(verifier_input)))
        r = await super().verify(auth, session_id, verifier_input)
        self.replies.append(("verify", r))
        return r


@dataclass
class Worker:
    t: Any
    vb1_gws: w.FaultGateways
    vbc_gws: w.VbcGateways
    vb1: CountingService


def worker(inst: Any, sim: Any, clock: v.FakeClock, *, name: str = "w1", pause: Any = None,
           vb1_pause: Any = None, token_sha256: str | None = None) -> Worker:
    vb1_gws, vbc_gws = w.FaultGateways(inst), w.VbcGateways(inst)
    vb1 = CountingService(vb1_gws, sim, worker_id=name, clock=clock, pause=vb1_pause)
    t = w.translator(vbc_gws, vb1, clock, settings_=w.settings(token_a=token_sha256),
                     pause=pause)
    return Worker(t, vb1_gws, vbc_gws, vb1)


def verifies(*wks: Worker) -> int:
    """VB1 `verify` invocations made by these workers (the service-boundary recorder)."""
    return sum(len(wk.vb1.verify_inputs) for wk in wks)


# --- messages ------------------------------------------------------------------------------------


async def call_tool(wk: Worker, call_id: str, tc: str, name: str,
                    args: dict[str, Any]) -> str:
    reply = await w.handle(wk.t, w.tool_calls(call_id, [(tc, name, args)]))
    return w.only_result(reply, tc, name)


#: real-time hang guard for a request the rule says returns WITHOUT waiting (rule 3) or right after
#: its injected-clock budget is exhausted (rule 4); a guard only, never a contract timing
GUARD_S: Final = 30.0
#: a WAIT ended by the injected clock must return within a few polls; well under BUDGET_S, so a
#: wall-clock budget started at receipt cannot meet it
PROMPT_S: Final = BUDGET_S / 3


def handoff_calls(wk: Worker) -> int:
    """VB1 handoff attempts (H1 commands, including ones lost before commit) by this worker."""
    return sum(1 for gateway, _ in wk.vb1_gws.commands if gateway == H1)


def claims(wk: Worker) -> int:
    """`m05_vbc_claim` calls made by this worker (the gateway spy)."""
    return wk.vbc_gws.calls.count("m05_vbc_claim")


async def immediate(wk: Worker, call_id: str, tc: str, name: str, args: dict[str, Any]) -> str:
    """A request that must not WAIT (rule 3: an attempt that is not complete returns HOLDING_TEXT
    at once; an eligible retry converges at once); GUARD_S only turns a hang into a failure."""
    return await asyncio.wait_for(call_tool(wk, call_id, tc, name, args), GUARD_S)


async def polling(wk: Worker, task: asyncio.Task[str], n: int = 2) -> None:
    """Until the request has made `n` claim calls (it is WAIT-polling); a request that ended
    first surfaces its own outcome or failure."""
    while claims(wk) < n:
        if task.done():
            await task
            raise AssertionError(f"the request returned before WAIT-polling: {task.result()!r}")
        await asyncio.sleep(0.02)


async def wait_out_budget(wk: Worker, call_id: str, tc: str, name: str, args: dict[str, Any],
                          clock: v.FakeClock) -> str:
    """Rule 4: start the request as a task, observe it WAIT-polling (at least two claim calls,
    still running, no VB1 handoff), then advance the INJECTED clock past BUDGET_S; the request
    returns within PROMPT_S of real time."""
    task = asyncio.create_task(call_tool(wk, call_id, tc, name, args))
    try:
        await asyncio.wait_for(polling(wk, task), 20)
        assert not task.done(), "WAIT ended before the injected budget was exhausted"
        assert handoff_calls(wk) == 0, "a handoff while the recovery lease is live"
        clock.advance(seconds=BUDGET_S + 1)
        return await asyncio.wait_for(task, PROMPT_S)
    finally:
        if not task.done():
            task.cancel()


def held(row: dict[str, Any]) -> tuple[Any, ...]:
    """The recovery-lease columns a WAIT, a refused sweep or a live-lease replay must not move."""
    return (row["state"], row["recovery_attempts"], row["reply_text"], row["claim_token"],
            row["lease_until"])


async def verified(wk: Worker, call_id: str) -> None:
    await call_tool(wk, call_id, "tc-lookup", "lookup", {})
    before = verifies(wk)
    await call_tool(wk, call_id, "tc-verify-ok", "verify", {"dob": DOB_OK})
    assert verifies(wk) == before + 1, wk.vb1.verify_inputs   # one invocation per execution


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


def assert_vb1(inst: Any, sid: str, sim: Any, expected: dict[str, Any]) -> None:
    """The VB1 session effects named in `expected` (status, failures, reasons, done, items)."""
    fx = effects(inst, sid, sim)
    assert {k: fx[k] for k in expected} == expected, fx


def health_pending(inst: Any, now: datetime) -> int:
    rows = w.q(inst, "SELECT count(*) FROM {schema}.m05_vbc_tool_calls WHERE state ="
               " 'RECOVERY_PENDING' AND created_at < %s", (now - timedelta(minutes=10),))
    return int(rows[0][0])


#: the vbc binding row held FOR UPDATE: m05_vbc_claim takes it FOR SHARE first, so every claim of
#: the call blocks behind it until `release()`
BindingBarrier = w.binding_lock


# --- gateway-level seeding (owner DML; the gateways under test are the subject) -----------------


def seed_call(inst: Any, call_id: str, clinic: str = v.CLINIC_A, line: str = w.LINE_A1) -> None:
    w.seed_binding(inst, call_id, clinic=clinic, line=line)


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
    return w.tool_key(call_id, tc, clinic)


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
    """R1. SCAFFOLDING at red (Translator.handle raises NotImplementedError at the first call,
    before any assertion below is reachable).

    v1r16 (Codex 213efa3c findings 1-3): the verify replay is observed by VB1's real effect
    (`WRONG_DOB_FX`) AND the service-boundary invocation count; the wrong-DOB session is pinned
    terminal (PENDING_STAFF) and not reused; the availability and book replay controls run on an
    independently initialised call verified with DOB_OK."""
    async def scenario() -> None:
        wk, call = worker(install, sim, clock), new_call()
        await call_tool(wk, call, "tc-lookup", "lookup", {})
        sid = sid_of(install, call)
        # verify (wrong DOB): VB1's reason / item / done / status and ONE verify invocation
        r1 = await call_tool(wk, call, "tc-v", "verify", {"dob": DOB_WRONG})
        assert r1 == CALLBACK_TEXT, r1                            # VB1's HANDOFF reply
        assert_vb1(install, sid, sim, WRONG_DOB_FX)
        # the SQL effects above are deduplicated; the invocation count is the execution count
        assert verifies(wk) == 1, wk.vb1.verify_inputs           # the initial execution
        r2 = await call_tool(wk, call, "tc-v", "verify", {"dob": DOB_WRONG})
        assert r2 == r1
        assert_vb1(install, sid, sim, WRONG_DOB_FX)
        assert verifies(wk) == 1, wk.vb1.verify_inputs           # replay: no invocation
        row = must_ledger(install, call, "tc-v")
        assert (row["state"], row["reply_text"], row["claim_token"]) == ("DONE", r1, None)
        assert row["digest"] == request_digest("verify", {"dob": DOB_WRONG})
        # the wrong-DOB session is terminal for verify / availability: pinned, never reused
        assert effects(install, sid, sim)["status"] == "PENDING_STAFF"
        # availability and book: an independently initialised, DOB_OK-verified call
        wk2, call2 = worker(install, sim, clock, name="w2"), new_call()
        await verified(wk2, call2)
        sid2 = sid_of(install, call2)
        assert sid2 != sid
        assert_vb1(install, sid2, sim, {"status": "VERIFIED", "failures": 0, "reasons": [],
                                        "done": [], "items": []})
        # availability: minted offer rows are the SQL effect
        a1 = await available(wk2, call2)
        minted = effects(install, sid2, sim)["offers"]
        assert minted >= 1
        a2 = await available(wk2, call2)
        assert a2 == a1 and effects(install, sid2, sim)["offers"] == minted
        assert must_ledger(install, call2, "tc-avail")["reply_text"] == a1
        # book: operation rows and appointments are the SQL / simulator effect
        b1 = await call_tool(wk2, call2, "tc-book", "book", {"option": 1})
        e = effects(install, sid2, sim)
        assert (e["ops"], e["appointments"]) == (1, 1), e
        b2 = await call_tool(wk2, call2, "tc-book", "book", {"option": 1})
        assert b2 == b1
        e2 = effects(install, sid2, sim)
        assert (e2["ops"], e2["appointments"]) == (1, 1), e2
        assert v.ops_of(install, sid2)[0]["client_op_id"] == client_op_id(
            provider_call_id(call2), "tc-book")
        assert must_ledger(install, call2, "tc-book")["state"] == "DONE"
        assert verifies(wk2) == 1                                  # only the setup verify
        # the wrong-DOB call is untouched by the second call
        assert_vb1(install, sid, sim, WRONG_DOB_FX)
        assert effects(install, sid, sim)["ops"] == 0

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
    """R3. SCAFFOLDING at red (Translator.handle raises NotImplementedError).

    F3: a changed payload gets MISMATCH_TEXT, never the stored reply, with no VB1 call; the
    identical-payload control replays exactly the stored reply."""
    async def scenario() -> None:
        wk, call = worker(install, sim, clock), new_call()
        await call_tool(wk, call, "tc-lookup", "lookup", {})
        sid = sid_of(install, call)
        first = await call_tool(wk, call, "tc-x", "verify", {"dob": DOB_WRONG})
        assert first != MISMATCH_TEXT, first     # the rows below can tell the two apart
        before_row, before_fx = ledger_json(install, call), effects(install, sid, sim)
        assert_vb1(install, sid, sim, WRONG_DOB_FX)
        assert verifies(wk) == 1, wk.vb1.verify_inputs      # the one execution
        vb1_before = len(wk.vb1_gws.commands)
        other_args = await call_tool(wk, call, "tc-x", "verify", {"dob": "1988-08-08"})
        assert other_args == MISMATCH_TEXT, other_args
        assert other_args != first                # not the stored reply
        assert len(wk.vb1_gws.commands) == vb1_before   # no VB1 call
        assert verifies(wk) == 1
        assert ledger_json(install, call) == before_row
        assert effects(install, sid, sim) == before_fx
        other_name = await call_tool(wk, call, "tc-x", "availability", {"visit_type": "VT-1"})
        assert other_name == MISMATCH_TEXT, other_name
        assert other_name != first
        assert len(wk.vb1_gws.commands) == vb1_before
        assert verifies(wk) == 1
        assert ledger_json(install, call) == before_row
        assert effects(install, sid, sim) == before_fx   # no mint, no second verify
        assert must_ledger(install, call, "tc-x")["reply_text"] == first
        # control: the identical payload replays exactly the stored reply, still no VB1 call
        same = await call_tool(wk, call, "tc-x", "verify", {"dob": DOB_WRONG})
        assert same == first, same
        assert len(wk.vb1_gws.commands) == vb1_before
        assert verifies(wk) == 1                          # replay: no invocation
        assert ledger_json(install, call) == before_row
        assert effects(install, sid, sim) == before_fx

    asyncio.run(scenario())


def test_vbc_r3c_concurrent_mismatched_payload_one_executes(install: Any, sim: Any,
                                                            clock: v.FakeClock) -> None:
    """R3 concurrent. SCAFFOLDING at red (Translator.handle raises NotImplementedError).

    F3: the stored digest names the winner; the winner's request got the stored execution reply,
    the loser got MISMATCH_TEXT (not the winner's text) and made no verify call."""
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
        assert_vb1(install, sid, sim, WRONG_DOB_FX)
        # exactly one execution: ONE VB1 verify invocation across both workers (the
        # deduplicated reason / item above cannot show that on their own)
        assert verifies(a, b) == 1, (a.vb1.verify_inputs, b.vb1.verify_inputs)
        rows = w.q(install, "SELECT state, digest, reply_text FROM {schema}.m05_vbc_tool_calls"
                   " WHERE call_id = %s AND tool_call_id = 'tc-m'", (call,))
        assert len(rows) == 1 and rows[0][0] == "DONE", rows
        digests = [request_digest("verify", {"dob": DOB_WRONG}),
                   request_digest("verify", {"dob": "1988-08-08"})]
        assert rows[0][1] in digests, rows
        win = digests.index(rows[0][1])          # task order: a (DOB_WRONG), b (1988-08-08)
        lose = 1 - win
        stored = rows[0][2]
        assert isinstance(stored, str) and stored != MISMATCH_TEXT, rows
        assert outs[win] == stored, (win, outs, stored)     # the winner's execution reply
        assert outs[lose] == MISMATCH_TEXT, (lose, outs)    # the loser is refused ...
        assert outs[lose] != outs[win]                       # ... not given the winner's text
        assert "m05_vb_verify_record" not in (a, b)[lose].vb1_gws.calls
        assert verifies((a, b)[lose]) == 0 and verifies((a, b)[win]) == 1   # the loser: none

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
        wa = worker(install, sim, clock, name="wa", pause=dying)
        with pytest.raises(v.WorkerKilled):
            await call_tool(wa, call, "tc-c", name, args)
        row = must_ledger(install, call, "tc-c")
        assert (row["state"], row["reply_text"]) == ("CLAIMED", None)
        assert row["lease_until"] == t0 + timedelta(seconds=LEASE_S)
        dead_token = row["claim_token"]
        assert dead_token is not None
        fx = effects(install, sid, sim)
        base_reasons: list[str]
        base_items: list[tuple[str, str]]
        if tool == "verify":
            assert_vb1(install, sid, sim, WRONG_DOB_FX)
            assert verifies(wa) == 1, wa.vb1.verify_inputs    # the initial execution
            base_reasons, base_items = [VF], [(VF, "")]
        else:
            assert fx["offers"] >= 1
            assert verifies(wa) == 0
            base_reasons, base_items = [], []
        assert (fx["reasons"], fx["done"], fx["items"]) == (base_reasons, base_reasons,
                                                            base_items)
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
            # handoff not yet called: the reasons are still the execution's
            assert effects(install, sid, sim)["reasons"] == base_reasons
        finally:
            rp.release("after_recovery_pending")
        result = (await v.settle(task))[0]
        assert result == CALLBACK_TEXT, result
        row = must_ledger(install, call, "tc-c")
        assert (row["state"], row["reply_text"], row["claim_token"]) == (
            "RECOVERED", CALLBACK_TEXT, None)
        after = effects(install, sid, sim)
        assert (after["failures"], after["offers"]) == (0, fx["offers"])
        assert (after["reasons"], after["done"]) == (base_reasons + [REASON],
                                                     base_reasons + [REASON])
        assert after["items"] == sorted([*base_items, (REASON, "")])   # one staff_request item
        if tool == "verify":
            assert_vb1(install, sid, sim, RECOVERED_FX)
        assert H1 in redeliver.vb1_gws.calls
        # the redelivery made no verify record and no mint: only the handoff gateways
        assert not {"m05_vb_verify_record", "m05_vb_offer_mint"} & set(redeliver.vb1_gws.calls)
        assert verifies(redeliver) == 0                          # recovery: no invocation
        fenced = w.gw(install, "finish", {**key(call, "tc-c"), "claim_token": dead_token,
                                          "reply_text": "late reply"})
        assert fenced["outcome"] == "success" and fenced["value"]["outcome"] == VBC_FENCED, fenced
        assert must_ledger(install, call, "tc-c")["reply_text"] == CALLBACK_TEXT
        wc = worker(install, sim, clock, name="wc")
        again = await call_tool(wc, call, "tc-c", name, args)
        assert again == CALLBACK_TEXT
        assert verifies(wc) == 0                                 # replay: no invocation
        assert effects(install, sid, sim) == after

    asyncio.run(scenario())


async def crashed_verify(install: Any, sim: Any, clock: v.FakeClock) -> tuple[str, str]:
    """A lookup, then a wrong-DOB verify that dies at `after_effect` after exactly ONE VB1 verify
    invocation with VB1's real effect (`WRONG_DOB_FX`); the lease then expires."""
    call = new_call()
    await call_tool(worker(install, sim, clock, name="w0"), call, "tc-lookup", "lookup", {})
    sid = sid_of(install, call)
    dying = VbcPauses()
    dying.kill("after_effect")
    wa = worker(install, sim, clock, name="wa", pause=dying)
    with pytest.raises(v.WorkerKilled):
        await call_tool(wa, call, "tc-c", "verify", {"dob": DOB_WRONG})
    assert must_ledger(install, call, "tc-c")["state"] == "CLAIMED"
    assert_vb1(install, sid, sim, WRONG_DOB_FX)
    assert verifies(wa) == 1, wa.vb1.verify_inputs        # the initial execution
    clock.advance(seconds=LEASE_S + 1)
    return call, sid


VERIFY_WRONG: Final = ("verify", {"dob": DOB_WRONG})


@pytest.mark.parametrize("converge", ["redelivery", "sweep"])
def test_vbc_r4b_crash_after_recovery_pending_waits_then_converges(
        install: Any, sim: Any, clock: v.FakeClock, converge: str) -> None:
    """R4b[redelivery|sweep]. SCAFFOLDING at red (Translator.handle raises NotImplementedError).

    F1 rule (vbc_vapi docstring): the dead worker holds a live RECOVERY lease. A healthy replay
    WAITs (no handoff), and after the injected-clock budget returns HOLDING_TEXT with no effect; a
    sweep inside the lease attempts nothing. After the lease, the eligible retry (a redelivery or
    the sweep) calls handoff once and converges: RECOVERED, one staff_request reason and one
    staff_request item added, two items in total with the verification_failed item
    (`RECOVERED_FX`)."""
    async def scenario() -> None:
        call, sid = await crashed_verify(install, sim, clock)
        dying = VbcPauses()
        dying.kill("after_recovery_pending")
        t1 = clock()
        wb = worker(install, sim, clock, name="wb", pause=dying)
        with pytest.raises(v.WorkerKilled):
            await call_tool(wb, call, "tc-c", *VERIFY_WRONG)
        assert verifies(wb) == 0                                    # recovery: no invocation
        row = must_ledger(install, call, "tc-c")
        assert (row["state"], row["recovery_attempts"], row["reply_text"]) == (
            "RECOVERY_PENDING", 0, None)
        assert row["claim_token"] is not None                       # the recovery lease
        assert row["lease_until"] == t1 + timedelta(seconds=LEASE_S)
        lease, dead_token = held(row), row["claim_token"]
        assert_vb1(install, sid, sim, WRONG_DOB_FX)
        # the recovery lease is live: a healthy replay WAITs, then HOLDING_TEXT after the budget
        wc = worker(install, sim, clock, name="wc")
        replay = await wait_out_budget(wc, call, "tc-c", *VERIFY_WRONG, clock)
        assert replay == HOLDING_TEXT, replay          # never a handoff promise
        assert handoff_calls(wc) == 0                   # no retry while the lease is live
        assert verifies(wc) == 0
        assert clock() < t1 + timedelta(seconds=LEASE_S)
        assert held(must_ledger(install, call, "tc-c")) == lease
        assert_vb1(install, sid, sim, WRONG_DOB_FX)
        # a sweep inside the recovery lease attempts nothing
        early = worker(install, sim, clock, name="ws0")
        assert await early.t.recovery_sweep() == 0
        assert handoff_calls(early) == 0
        assert verifies(early) == 0
        assert held(must_ledger(install, call, "tc-c")) == lease
        assert_vb1(install, sid, sim, WRONG_DOB_FX)
        # the recovery lease has expired: the eligible retry calls handoff once and converges
        clock.advance(seconds=LEASE_S + 1)
        if converge == "redelivery":
            wd = worker(install, sim, clock, name="wd")
            out = await immediate(wd, call, "tc-c", *VERIFY_WRONG)
            assert out == CALLBACK_TEXT, out
            assert handoff_calls(wd) == 1
            assert verifies(wd) == 0
        else:
            ws = worker(install, sim, clock, name="ws")
            assert await ws.t.recovery_sweep() == 1
            assert handoff_calls(ws) == 1
            assert verifies(ws) == 0
        row = must_ledger(install, call, "tc-c")
        assert (row["state"], row["reply_text"], row["claim_token"]) == (
            "RECOVERED", CALLBACK_TEXT, None)
        assert_vb1(install, sid, sim, RECOVERED_FX)
        after = effects(install, sid, sim)
        # an ordinary finish on the completed recovery row is FENCED (this is not the recovery
        # mutation boundary: R4f / R4i fence those)
        completed = ledger_json(install, call)
        fenced = w.gw(install, "finish", {**key(call, "tc-c"), "claim_token": dead_token,
                                          "reply_text": "late reply"})
        assert fenced["outcome"] == "success" and fenced["value"]["outcome"] == VBC_FENCED, fenced
        assert must_ledger(install, call, "tc-c")["reply_text"] == CALLBACK_TEXT
        assert ledger_json(install, call) == completed
        # the dead recovery worker's own completion on the RECOVERED row: the documented terminal
        # case (rule 6), the stored reply whatever the token, nothing changed
        late = w.gw(install, "recovered", {**key(call, "tc-c"), "claim_token": dead_token,
                                           "kind": "HANDOFF", "reply_text": "late reply"})
        assert late["outcome"] == "success", late
        assert late["value"] == {"outcome": "NOOP", "reply_text": CALLBACK_TEXT}, late
        assert ledger_json(install, call) == completed
        # its failed-attempt update is FENCED and changes nothing either
        late_attempt = w.gw(install, "recovery_attempt", {**key(call, "tc-c"),
                                                          "claim_token": dead_token})
        assert late_attempt["outcome"] == "success", late_attempt
        assert late_attempt["value"] == {"outcome": VBC_FENCED,
                                         "reply_text": CALLBACK_TEXT}, late_attempt
        assert ledger_json(install, call) == completed
        # a later replay returns the stored text with no further handoff
        we = worker(install, sim, clock, name="we")
        assert await immediate(we, call, "tc-c", *VERIFY_WRONG) == CALLBACK_TEXT
        assert handoff_calls(we) == 0
        assert verifies(we) == 0                         # replay: no invocation
        assert effects(install, sid, sim) == after

    asyncio.run(scenario())


@pytest.mark.parametrize("variant", ["h2_fault", "killed_at_h1", "sw_sweep_first"])
def test_vbc_r4c_h1_committed_h2_not_done_is_not_complete(install: Any, sim: Any,
                                                          clock: v.FakeClock,
                                                          variant: str) -> None:
    """R4c (and the P-H5 / P-H4 equivalents). SCAFFOLDING at red (NotImplementedError).

    h2_fault under the F1 rule (vbc_vapi docstring): the not-complete attempt returns HOLDING_TEXT
    at once (one handoff call, lease kept); a replay inside that lease WAITs with no handoff and
    returns HOLDING_TEXT after the injected-clock budget; after each lease expiry, with the fault
    still armed, one attempt (a sweep, then a replay) leaves it pending with attempts rising and
    no duplicate reason; fault cleared and lease expired: HANDOFF, RECOVERED, exactly one
    staff_request item added, two items in total with the verification_failed item
    (`RECOVERED_FX`)."""
    async def scenario() -> None:
        call, sid = await crashed_verify(install, sim, clock)
        if variant == "h2_fault":
            v.set_hook(install, H2, 1)
            t1 = clock()
            wb = worker(install, sim, clock, name="wb")
            out = await immediate(wb, call, "tc-c", *VERIFY_WRONG)
            assert out == HOLDING_TEXT, out            # the returned 503 is not complete
            assert handoff_calls(wb) == 1              # one attempt in this request
            row = must_ledger(install, call, "tc-c")
            assert (row["state"], row["recovery_attempts"], row["reply_text"]) == (
                "RECOVERY_PENDING", 1, None)
            assert row["lease_until"] == t1 + timedelta(seconds=LEASE_S)   # lease kept
            lease = held(row)
            # staff_request committed, not done, no new item; the verification_failed item stays
            assert_vb1(install, sid, sim, H1_ONLY_FX)
            # a replay while that recovery lease is live: WAIT, no handoff, then HOLDING_TEXT
            wc = worker(install, sim, clock, name="wc")
            replay = await wait_out_budget(wc, call, "tc-c", *VERIFY_WRONG, clock)
            assert replay == HOLDING_TEXT, replay
            assert handoff_calls(wc) == 0
            assert held(must_ledger(install, call, "tc-c")) == lease
            assert_vb1(install, sid, sim, H1_ONLY_FX)
            # lease expired, fault still armed: the sweep attempts once; still pending, the
            # reason is not duplicated
            clock.advance(seconds=LEASE_S + 1)
            ws1 = worker(install, sim, clock, name="ws1")
            await ws1.t.recovery_sweep()
            assert handoff_calls(ws1) == 1
            row = must_ledger(install, call, "tc-c")
            assert (row["state"], row["recovery_attempts"]) == ("RECOVERY_PENDING", 2)
            assert_vb1(install, sid, sim, H1_ONLY_FX)
            # lease expired again, fault still armed: a replay attempts once and returns
            # HOLDING_TEXT at once
            clock.advance(seconds=LEASE_S + 1)
            wd = worker(install, sim, clock, name="wd")
            again = await immediate(wd, call, "tc-c", *VERIFY_WRONG)
            assert again == HOLDING_TEXT, again
            assert handoff_calls(wd) == 1
            row = must_ledger(install, call, "tc-c")
            assert (row["state"], row["recovery_attempts"], row["reply_text"]) == (
                "RECOVERY_PENDING", 3, None)
            assert_vb1(install, sid, sim, H1_ONLY_FX)
            assert verifies(wb, wc, ws1, wd) == 0              # no recovery worker verifies
            v.set_hook(install, H2, 0)
        else:
            vb1_dying = v.Pauses()
            vb1_dying.kill("h1_committed")
            wb = worker(install, sim, clock, name="wb", vb1_pause=vb1_dying)
            with pytest.raises(v.WorkerKilled):
                await call_tool(wb, call, "tc-c", *VERIFY_WRONG)
            assert verifies(wb) == 0
            # P-H5: right after the death, the staff_request marker is present and not done,
            # no staff_request item (the verification_failed item stays)
            assert_vb1(install, sid, sim, H1_ONLY_FX)
            row = must_ledger(install, call, "tc-c")
            assert (row["state"], row["reply_text"]) == ("RECOVERY_PENDING", None)
            if variant == "sw_sweep_first":
                await v.sweepers(install, sim, clock).sweep_handoff()
                assert effects(install, sid, sim)["items"] == [(REASON, ""), (VF, "")]
                assert must_ledger(install, call, "tc-c")["state"] == "RECOVERY_PENDING"
        clock.advance(seconds=LEASE_S + 1)
        ws2 = worker(install, sim, clock, name="ws2")
        assert await ws2.t.recovery_sweep() == 1
        assert handoff_calls(ws2) == 1
        assert verifies(ws2) == 0
        row = must_ledger(install, call, "tc-c")
        assert (row["state"], row["reply_text"]) == ("RECOVERED", CALLBACK_TEXT)
        assert_vb1(install, sid, sim, RECOVERED_FX)

    asyncio.run(scenario())


def test_vbc_r4d_h1_lost_before_commit_stays_pending_then_recovers(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """R4d. SCAFFOLDING at red (Translator.handle raises NotImplementedError)."""
    async def scenario() -> None:
        call, sid = await crashed_verify(install, sim, clock)
        wb = worker(install, sim, clock, name="wb")
        wb.vb1_gws.plan[H1] = "before"
        out = await immediate(wb, call, "tc-c", *VERIFY_WRONG)
        assert out == HOLDING_TEXT, out
        assert H1 + ":lost-before" in wb.vb1_gws.calls
        # one attempt per request: the fault is one-shot, so a second attempt would succeed
        assert handoff_calls(wb) == 1
        row = must_ledger(install, call, "tc-c")
        assert (row["state"], row["recovery_attempts"], row["reply_text"]) == (
            "RECOVERY_PENDING", 1, None)
        assert_vb1(install, sid, sim, WRONG_DOB_FX)       # no staff_request reason
        assert verifies(wb) == 0
        assert health_pending(install, clock()) == 0
        clock.advance(minutes=11)
        assert health_pending(install, clock()) == 1     # the 10-minute health count
        ws = worker(install, sim, clock, name="ws")
        await ws.t.recovery_sweep()
        assert verifies(ws) == 0
        row = must_ledger(install, call, "tc-c")
        assert (row["state"], row["reply_text"]) == ("RECOVERED", CALLBACK_TEXT)
        assert_vb1(install, sid, sim, RECOVERED_FX)
        assert health_pending(install, clock()) == 0

    asyncio.run(scenario())


def test_vbc_r4d2_returned_refusal_from_handoff_is_not_complete(install: Any, sim: Any,
                                                                clock: v.FakeClock) -> None:
    """R4d2. SCAFFOLDING at red (Translator.handle raises NotImplementedError).

    v1r16 (Codex 213efa3c finding 4): the refused attempts leave VB1 at `WRONG_DOB_FX`; the final
    convergence is `RECOVERED_FX` (the v1r15 final `items == [(staff_request, "")]` was a latent
    wrong expectation, unreached while recovery_sweep was unimplemented)."""
    async def scenario() -> None:
        call, sid = await crashed_verify(install, sim, clock)
        dying = VbcPauses()
        dying.kill("after_recovery_pending")
        wb = worker(install, sim, clock, name="wb", pause=dying)
        with pytest.raises(v.WorkerKilled):
            await call_tool(wb, call, "tc-c", *VERIFY_WRONG)
        assert verifies(wb) == 0
        bad_token = v.sha("vbc-misconfigured-line-token")
        for attempt in (1, 2):
            clock.advance(seconds=LEASE_S + 1)
            misconfigured = worker(install, sim, clock, name=f"wbad{attempt}",
                                   token_sha256=bad_token)
            await misconfigured.t.recovery_sweep()
            assert H1 in misconfigured.vb1_gws.calls     # handoff was called and refused
            assert verifies(misconfigured) == 0
            row = must_ledger(install, call, "tc-c")
            assert (row["state"], row["recovery_attempts"], row["reply_text"]) == (
                "RECOVERY_PENDING", attempt, None)
            assert_vb1(install, sid, sim, WRONG_DOB_FX)   # no staff_request reason or item
        clock.advance(seconds=LEASE_S + 1)
        fixed = worker(install, sim, clock, name="wfixed")
        await fixed.t.recovery_sweep()
        assert verifies(fixed) == 0
        row = must_ledger(install, call, "tc-c")
        assert (row["state"], row["reply_text"]) == ("RECOVERED", CALLBACK_TEXT)
        assert_vb1(install, sid, sim, RECOVERED_FX)

    asyncio.run(scenario())


def test_vbc_r4e_crash_after_handoff_returned_before_recovered(install: Any, sim: Any,
                                                               clock: v.FakeClock) -> None:
    """R4e. SCAFFOLDING at red (Translator.handle raises NotImplementedError)."""
    async def scenario() -> None:
        call, sid = await crashed_verify(install, sim, clock)
        dying = VbcPauses()
        dying.kill("after_handoff_return")
        wb = worker(install, sim, clock, name="wb", pause=dying)
        with pytest.raises(v.WorkerKilled):
            await call_tool(wb, call, "tc-c", *VERIFY_WRONG)
        assert verifies(wb) == 0
        row = must_ledger(install, call, "tc-c")
        assert (row["state"], row["reply_text"]) == ("RECOVERY_PENDING", None)
        assert_vb1(install, sid, sim, RECOVERED_FX)       # VB1's handoff completed
        clock.advance(seconds=LEASE_S + 1)
        ws = worker(install, sim, clock, name="ws")
        assert await ws.t.recovery_sweep() == 1
        assert verifies(ws) == 0
        row = must_ledger(install, call, "tc-c")
        assert (row["state"], row["reply_text"]) == ("RECOVERED", CALLBACK_TEXT)
        assert_vb1(install, sid, sim, RECOVERED_FX)

    asyncio.run(scenario())


def test_vbc_r4h_no_handoff_while_recovery_lease_live_and_no_wall_clock_budget(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """R4h (F1 control). SCAFFOLDING at red (Translator.handle raises NotImplementedError).

    A not-complete attempt (H1 lost before commit, one-shot) returns HOLDING_TEXT at once after ONE
    handoff call and keeps its recovery lease. A healthy replay inside that lease never calls
    handoff: it WAITs, real time beyond BUDGET_S does not end the WAIT (no wall-clock budget), and
    only the injected clock passing BUDGET_S does (HOLDING_TEXT, nothing changed). After the lease
    expires a healthy replay is eligible: one handoff, RECOVERED, one staff_request item added,
    two items in total with the verification_failed item (`RECOVERED_FX`)."""
    async def scenario() -> None:
        call, sid = await crashed_verify(install, sim, clock)
        t1 = clock()
        wb = worker(install, sim, clock, name="wb")
        wb.vb1_gws.plan[H1] = "before"
        out = await immediate(wb, call, "tc-c", *VERIFY_WRONG)
        assert out == HOLDING_TEXT, out
        assert handoff_calls(wb) == 1        # a second attempt would have succeeded
        row = must_ledger(install, call, "tc-c")
        assert (row["state"], row["recovery_attempts"], row["reply_text"]) == (
            "RECOVERY_PENDING", 1, None)
        assert row["lease_until"] == t1 + timedelta(seconds=LEASE_S)   # not released early
        lease = held(row)
        assert_vb1(install, sid, sim, WRONG_DOB_FX)       # no staff_request reason
        assert verifies(wb) == 0
        # a healthy replay inside the live recovery lease: WAIT, never a handoff
        wc = worker(install, sim, clock, name="wc")
        task = asyncio.create_task(call_tool(wc, call, "tc-c", *VERIFY_WRONG))
        try:
            await asyncio.wait_for(polling(wc, task), 20)
            done, _ = await asyncio.wait({task}, timeout=BUDGET_S + 1)   # REAL time only
            assert not done, "the WAIT ended on the wall clock (the injected clock is unmoved)"
            assert claims(wc) > 2                  # still polling
            assert handoff_calls(wc) == 0
            assert held(must_ledger(install, call, "tc-c")) == lease
            clock.advance(seconds=BUDGET_S + 1)
            replay = await asyncio.wait_for(task, PROMPT_S)
        finally:
            if not task.done():
                task.cancel()
        assert replay == HOLDING_TEXT, replay
        assert handoff_calls(wc) == 0
        assert verifies(wc) == 0
        assert held(must_ledger(install, call, "tc-c")) == lease
        assert_vb1(install, sid, sim, WRONG_DOB_FX)
        # the recovery lease has expired (t1 + BUDGET_S + 1 + LEASE_S): eligible, converges
        clock.advance(seconds=LEASE_S)
        assert clock() > t1 + timedelta(seconds=LEASE_S)
        wd = worker(install, sim, clock, name="wd")
        assert await immediate(wd, call, "tc-c", *VERIFY_WRONG) == CALLBACK_TEXT
        assert handoff_calls(wd) == 1
        assert verifies(wd) == 0
        row = must_ledger(install, call, "tc-c")
        assert (row["state"], row["reply_text"], row["claim_token"]) == (
            "RECOVERED", CALLBACK_TEXT, None)
        assert_vb1(install, sid, sim, RECOVERED_FX)

    asyncio.run(scenario())


# --- R4i -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("variant", ["complete", "not_complete"])
def test_vbc_r4i_stale_recovery_worker_is_fenced_before_the_new_owner_completes(
        install: Any, sim: Any, clock: v.FakeClock, variant: str) -> None:
    """R4i[complete|not_complete] (Codex F1 on 5829988, rule 6). SCAFFOLDING at red
    (Translator.handle raises NotImplementedError).

    Recovery worker A takes the recovery (token tA) and is HELD at `after_handoff_return` (its
    VB1 handoff returned HANDOFF, or for not_complete raised: H1 lost before commit). A's recovery
    lease expires on the injected clock; worker B takes the recovery (tB) and is HELD at the same
    point, so the row stays RECOVERY_PENDING under B. A resumes: the gateway that ends its attempt
    (`recovered` / `recovery_attempt`) is FENCED, A's caller gets HOLDING_TEXT, and B's row is
    unchanged; tA at BOTH gateways directly is FENCED with nothing changed. All of that is
    asserted BEFORE B is terminal. Current-token control: B resumes and completes with tB."""
    async def scenario() -> None:
        call, sid = await crashed_verify(install, sim, clock)
        pa, pb = VbcPauses(), VbcPauses()
        pa.hold("after_handoff_return")
        pb.hold("after_handoff_return")
        a = worker(install, sim, clock, name="wrec-a", pause=pa)
        b = worker(install, sim, clock, name="wrec-b", pause=pb)
        if variant == "not_complete":
            a.vb1_gws.plan[H1] = "before"         # A's handoff raises; nothing committed
        tasks: list[asyncio.Task[str]] = []
        try:
            # worker A takes the recovery and is held after its handoff
            t1 = clock()
            tasks.append(asyncio.create_task(call_tool(a, call, "tc-c", *VERIFY_WRONG)))
            await asyncio.wait_for(pa.reached("after_handoff_return"), 20)
            assert handoff_calls(a) == 1
            row = must_ledger(install, call, "tc-c")
            assert (row["state"], row["recovery_attempts"], row["reply_text"]) == (
                "RECOVERY_PENDING", 0, None)
            assert row["lease_until"] == t1 + timedelta(seconds=LEASE_S)
            token_a = row["claim_token"]
            assert token_a is not None
            assert_vb1(install, sid, sim,
                       RECOVERED_FX if variant == "complete" else WRONG_DOB_FX)
            # A's recovery lease expires while A is held; worker B takes the recovery
            clock.advance(seconds=LEASE_S + 1)
            t2 = clock()
            tasks.append(asyncio.create_task(call_tool(b, call, "tc-c", *VERIFY_WRONG)))
            await asyncio.wait_for(pb.reached("after_handoff_return"), 20)
            assert handoff_calls(b) == 1
            row = must_ledger(install, call, "tc-c")
            assert (row["state"], row["recovery_attempts"], row["reply_text"]) == (
                "RECOVERY_PENDING", 0, None)
            token_b = row["claim_token"]
            assert token_b not in (None, token_a)
            assert row["lease_until"] == t2 + timedelta(seconds=LEASE_S)
            owner_b, owner_json = held(row), ledger_json(install, call)
            # A resumes: the gateway ending its attempt is FENCED; B's row is unchanged
            pa.release("after_handoff_return")
            out_a = await asyncio.wait_for(tasks[0], GUARD_S)
            assert out_a == HOLDING_TEXT, out_a           # never stored, never a promise
            ending = "m05_vbc_recovered" if variant == "complete" else "m05_vbc_recovery_attempt"
            assert ending in a.vbc_gws.calls, a.vbc_gws.calls
            assert handoff_calls(a) == 1                  # no second attempt in A's request
            assert held(must_ledger(install, call, "tc-c")) == owner_b
            assert ledger_json(install, call) == owner_json
            assert not tasks[1].done()                    # B is still held: not terminal
            # tA at BOTH recovery gateways directly: FENCED (returned), nothing changed
            stale_key = w.tool_key(call, "tc-c", now=clock().isoformat())
            for gateway, extra in (("recovered", {"kind": "HANDOFF",
                                                  "reply_text": "stale completion"}),
                                   ("recovery_attempt", {})):
                out = w.gw(install, gateway, {**stale_key, "claim_token": token_a, **extra})
                assert out["outcome"] == "success", (gateway, out)
                assert out["value"] == {"outcome": VBC_FENCED, "reply_text": None}, (gateway, out)
                assert held(must_ledger(install, call, "tc-c")) == owner_b, gateway
                assert ledger_json(install, call) == owner_json, gateway
            assert not tasks[1].done()
            # current-token control: B resumes and completes with tB
            pb.release("after_handoff_return")
            out_b = await asyncio.wait_for(tasks[1], GUARD_S)
        finally:
            pa.release_all()
            pb.release_all()
            for t in tasks:
                if not t.done():
                    t.cancel()
        assert out_b == CALLBACK_TEXT, out_b
        row = must_ledger(install, call, "tc-c")
        assert (row["state"], row["recovery_attempts"], row["reply_text"], row["claim_token"]) == (
            "RECOVERED", 0, CALLBACK_TEXT, None)
        assert_vb1(install, sid, sim, RECOVERED_FX)
        assert handoff_calls(a) + handoff_calls(b) == 2
        assert verifies(a, b) == 0                         # recovery: no verify invocation

    asyncio.run(scenario())


# --- R4f -----------------------------------------------------------------------------------------


def test_vbc_r4f_recovered_refuses_non_predicate_kinds_and_repeat_is_noop(install: Any) -> None:
    """R4f at the gateway. SEMANTIC at red (message "VBC skeleton" instead of VBC_FENCED /
    VBC_NOT_COMPLETE).

    F1 (rule 6): both recovery mutations carry the attempt's token. A stale token is a RETURNED
    VBC_FENCED with nothing changed, whatever the kind; with the current token the predicate
    still refuses non-HANDOFF kinds; the current-token controls mutate; a repeat on RECOVERED is
    the one token-independent case (NOOP, stored reply)."""
    call, token, stale = new_call(), str(uuid.uuid4()), str(uuid.uuid4())
    seed_call(install, call)
    seed_tool(install, call, "tc-rp", "RECOVERY_PENDING", token=token)
    before = ledger_json(install, call)
    seeded = must_ledger(install, call, "tc-rp")
    # a stale token: completion with HANDOFF is FENCED (returned, not raised), nothing changed
    fenced = w.gw(install, "recovered", {**key(call, "tc-rp"), "claim_token": stale,
                                         "kind": "HANDOFF", "reply_text": "stale completion"})
    assert fenced["outcome"] == "success", fenced
    assert fenced["value"] == {"outcome": VBC_FENCED, "reply_text": None}, fenced
    assert ledger_json(install, call) == before
    # the fence is checked whatever the kind
    fenced_kind = w.gw(install, "recovered", {**key(call, "tc-rp"), "claim_token": stale,
                                              "kind": "TEMPORARILY_UNAVAILABLE",
                                              "reply_text": "not a promise"})
    assert fenced_kind["outcome"] == "success", fenced_kind
    assert fenced_kind["value"] == {"outcome": VBC_FENCED, "reply_text": None}, fenced_kind
    assert ledger_json(install, call) == before
    # a stale token's failed-attempt update is FENCED: attempts, lease and token unchanged
    stale_attempt = w.gw(install, "recovery_attempt", {**key(call, "tc-rp"),
                                                       "claim_token": stale})
    assert stale_attempt["outcome"] == "success", stale_attempt
    assert stale_attempt["value"] == {"outcome": VBC_FENCED, "reply_text": None}, stale_attempt
    assert ledger_json(install, call) == before
    # the current token: the handoff predicate still refuses every non-HANDOFF kind
    for kind in ("TEMPORARILY_UNAVAILABLE", "HANDOFF_QUEUED", "VERIFIED", "SESSION_ENDED",
                 "BOOKING_IN_PROGRESS"):
        out = w.gw(install, "recovered", {**key(call, "tc-rp"), "claim_token": token,
                                          "kind": kind, "reply_text": "not a promise"})
        assert (out["outcome"], out.get("sqlstate"), out.get("message")) == (
            "error", "P0001", VBC_NOT_COMPLETE), (kind, out)
        assert ledger_json(install, call) == before, kind
    # current-token control: a failed attempt adds 1 and keeps the recovery lease
    attempt = w.gw(install, "recovery_attempt", {**key(call, "tc-rp"), "claim_token": token})
    assert attempt["outcome"] == "success", attempt
    assert attempt["value"] == {"outcome": "ATTEMPTED", "recovery_attempts": 1}, attempt
    row = must_ledger(install, call, "tc-rp")
    assert (row["state"], row["recovery_attempts"], row["reply_text"], row["claim_token"],
            row["lease_until"]) == ("RECOVERY_PENDING", 1, None, token, seeded["lease_until"])
    # current-token control: HANDOFF completes
    done = w.gw(install, "recovered", {**key(call, "tc-rp"), "claim_token": token,
                                       "kind": "HANDOFF", "reply_text": CALLBACK_TEXT})
    assert done["outcome"] == "success", done
    assert done["value"] == {"outcome": "RECOVERED", "reply_text": CALLBACK_TEXT}, done
    row = must_ledger(install, call, "tc-rp")
    assert (row["state"], row["reply_text"], row["claim_token"]) == (
        "RECOVERED", CALLBACK_TEXT, None)
    after = ledger_json(install, call)
    # the terminal case: a repeat with the old or a foreign token is a NOOP with the stored reply
    for repeat_token in (token, stale):
        repeat = w.gw(install, "recovered", {**key(call, "tc-rp"), "claim_token": repeat_token,
                                             "kind": "HANDOFF", "reply_text": "another text"})
        assert repeat["outcome"] == "success", repeat
        assert repeat["value"] == {"outcome": "NOOP", "reply_text": CALLBACK_TEXT}, repeat
        assert ledger_json(install, call) == after
    # a failed-attempt update on the completed row is FENCED, nothing changed
    late = w.gw(install, "recovery_attempt", {**key(call, "tc-rp"), "claim_token": token})
    assert late["outcome"] == "success", late
    assert late["value"] == {"outcome": VBC_FENCED, "reply_text": CALLBACK_TEXT}, late
    assert ledger_json(install, call) == after


# --- R4g -----------------------------------------------------------------------------------------


def test_vbc_r4g_handoff_queued_while_booking_then_recovered_after_finalization(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """R4g. SCAFFOLDING at red (Translator.handle raises NotImplementedError).

    v1r16 (Codex 213efa3c finding 4): DOB_OK on a VERIFIED session, so no verification_failed
    expectation; the recorder pins one verify invocation for the crashed execution (VB1 returns
    early on the non-OPEN session) and none for the recovery workers."""
    async def scenario() -> None:
        call = new_call()
        w0 = worker(install, sim, clock, name="w0")
        await verified(w0, call)
        await available(w0, call)
        sid = sid_of(install, call)
        dying = VbcPauses()
        dying.kill("after_effect")
        wa = worker(install, sim, clock, name="wa", pause=dying)
        with pytest.raises(v.WorkerKilled):
            await call_tool(wa, call, "tc-c", "verify", {"dob": DOB_OK})
        assert_vb1(install, sid, sim, {"status": "VERIFIED", "failures": 0, "reasons": [],
                                       "done": [], "items": []})
        assert verifies(wa) == 1, wa.vb1.verify_inputs     # the initial execution
        clock.advance(seconds=LEASE_S + 1)
        vb1_hold = v.Pauses()
        vb1_hold.hold("after_intent")
        booker = worker(install, sim, clock, name="wbook", vb1_pause=vb1_hold)
        book = asyncio.create_task(call_tool(booker, call, "tc-book", "book", {"option": 1}))
        try:
            await asyncio.wait_for(vb1_hold.reached("after_intent"), 20)
            assert effects(install, sid, sim)["status"] == "BOOKING"
            wb = worker(install, sim, clock, name="wb")
            out = await immediate(wb, call, "tc-c", "verify", {"dob": DOB_OK})
            assert out == HOLDING_TEXT, out          # HANDOFF_QUEUED is not complete
            assert handoff_calls(wb) == 1            # returned at once, one attempt
            assert verifies(wb) == 0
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
        ws = worker(install, sim, clock, name="ws")
        await ws.t.recovery_sweep()
        assert verifies(ws) == 0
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


def test_vbc_r5b_stale_finish_during_a_live_book_takeover_is_fenced(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """R5b (v1r27, green fault campaign M53: every other stale-finish row reaches the fence
    through the row's STATE, so a takeover that kept the old claim token passed them). A book
    takeover of an expired CLAIMED row takes a NEW token; while the takeover is live (held at
    `after_claim`, row still CLAIMED) the dead worker's finish with the OLD token returns
    VBC_FENCED and changes nothing; the takeover then completes the row."""
    async def scenario() -> None:
        call = new_call()
        w0 = worker(install, sim, clock, name="w0")
        await verified(w0, call)
        await available(w0, call)
        dying = VbcPauses()
        dying.kill("after_effect")
        with pytest.raises(v.WorkerKilled):
            await call_tool(worker(install, sim, clock, name="wa", pause=dying), call, "tc-bk",
                            "book", {"option": 1})
        dead_token = must_ledger(install, call, "tc-bk")["claim_token"]
        clock.advance(seconds=LEASE_S + 1)
        held = VbcPauses()
        held.hold("after_claim")
        wb = worker(install, sim, clock, name="wb", pause=held)
        task = asyncio.create_task(call_tool(wb, call, "tc-bk", "book", {"option": 1}))
        try:
            await asyncio.wait_for(held.reached("after_claim"), 20)
            live = must_ledger(install, call, "tc-bk")
            assert live["state"] == "CLAIMED", live                               # (a)
            assert live["claim_token"] is not None and live["claim_token"] != dead_token, live
            before = ledger_json(install, call)
            stale = w.gw(install, "finish", {**key(call, "tc-bk"), "claim_token": dead_token,
                                             "reply_text": "late"})
            assert stale["outcome"] == "success", stale                           # (b)
            assert stale["value"] == {"outcome": VBC_FENCED, "reply_text": None}, stale
            assert ledger_json(install, call) == before                          # (c)
        finally:
            held.release("after_claim")
        out = (await v.settle(task))[0]
        row = must_ledger(install, call, "tc-bk")
        assert (row["state"], row["reply_text"]) == ("DONE", out), (row, out)   # (d)

    asyncio.run(scenario())


# --- R6 ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("tool", ["verify", "book"])
def test_vbc_r6_slow_claimant_crosses_lease_and_is_fenced(install: Any, sim: Any,
                                                          clock: v.FakeClock, tool: str) -> None:
    """R6. SCAFFOLDING at red (Translator.handle raises NotImplementedError)."""
    async def scenario() -> None:
        call = new_call()
        w0 = worker(install, sim, clock, name="w0")
        args: dict[str, Any]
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
        wslow = worker(install, sim, clock, name="wslow", pause=slow_p)
        wfast = worker(install, sim, clock, name="wfast")
        slow = asyncio.create_task(call_tool(wslow, call, "tc-s", name, args))
        try:
            await asyncio.wait_for(slow_p.reached("after_effect"), 20)
            slow_token = must_ledger(install, call, "tc-s")["claim_token"]
            if tool == "verify":
                assert_vb1(install, sid, sim, WRONG_DOB_FX)
                assert verifies(wslow) == 1, wslow.vb1.verify_inputs   # the execution
            clock.advance(seconds=LEASE_S + 1)           # the live claimant crosses its lease
            taken = await call_tool(wfast, call, "tc-s", name, args)
            assert verifies(wfast) == 0                  # the takeover never verifies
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
            assert_vb1(install, sid, sim, RECOVERED_FX)
            assert verifies(wslow, wfast) == 1           # one invocation in total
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
    rp_token = str(uuid.uuid4())
    seed_tool(install, call, "tc-rp", "RECOVERY_PENDING", token=rp_token)
    before = ledger_json(install, call)
    attempts = {
        "claim-replay": ("claim", {**key(call, "tc-done", v.CLINIC_B), "tool_name": "verify",
                                   "digest": digest}),
        "claim-new": ("claim", {**key(call, "tc-new", v.CLINIC_B), "tool_name": "verify",
                                "digest": digest}),
        "finish": ("finish", {**key(call, "tc-claimed", v.CLINIC_B), "claim_token": token,
                              "reply_text": "clinic B"}),
        "recovered": ("recovered", {**key(call, "tc-rp", v.CLINIC_B), "claim_token": rp_token,
                                    "kind": "HANDOFF", "reply_text": "clinic B"}),
        "recovery_attempt": ("recovery_attempt", {**key(call, "tc-rp", v.CLINIC_B),
                                                  "claim_token": rp_token}),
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
