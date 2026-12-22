"""vbc (connected booking P1a) conversation: frozen-candidate RED tests, design v1r3 C2 (the
conversational tools, availability with monotonic option numbers and `offer_generation`, atomic
`m05_vbc_publish_offers`, `book(option)` resolved at claim into the immutable `resolved_payload`,
replay, the model reply, several tool calls in one request and the 15 s request-wide budget, the
display map) and C3 (crash rules), section 3 rows T1, T2, T3, T3b, T3c, T3d, T3e, T3f, T3g, T4, T5,
T6.
SYNTHETIC ONLY.

Effect oracle (v1r17, F-C1: lead self-report 20261221T030707Z-claude-to-codex-75e1ac91, Codex
ALIGN a3e08f11, `Work Session 2026-12-06/codex_vbc-p1a-self-report-75e1ac91-review.md`).
`FaultGateways.commands` records every VB1 gateway command a worker attempts, before delegation
or an injected fault. `Worker.effects()` is that raw list in order, duplicates kept, restricted
to `EFFECT_GWS`, minus exactly the LOOKUP reads: commands to `m05_vb_verify_record` whose
`result.kind` is the str "LOOKUP" (`is_lookup_read`). Unchanged VB1 makes one such read-only
LOOKUP (`VoiceBookingService._lookup`; its SQL branch writes nothing) before every identify,
verify, offers and book, so it is not an effect attempt. Every other verify_record command
(CANDIDATES, DOB_CHECK, an absent or malformed result or kind) stays an effect. `Worker.lookups()`
counts exactly the commands `effects()` drops; rows observe it separately (one per offers / book
of an isolated worker; zero, together with an empty raw command list, wherever a pure replay or
an unstarted / WAITing budget entry must make no VB1 call). T1 is the non-LOOKUP control: from the
raw recorder (not through the predicate) the setup made LOOKUP, CANDIDATES, LOOKUP, DOB_CHECK, and
`effects()` keeps the two records; synthetic malformed commands are never LOOKUP reads.

Every row drives `Translator.handle` with Vapi-shaped `tool-calls` messages (the shared builders of
`vbc_support`) over the REAL, UNCHANGED VB1 `VoiceBookingService` and the VB1 simulator, on a
vbc-provisioned tenant (`vbc_support.t_vbc_install`, t252). At each step a row asserts the vbc
binding row (`next_option_no`, `offer_generation`), the ledger row (`m05_vbc_tool_calls`: state,
reply_text, resolved_payload, claim_token), the option mapping (`m05_vbc_offer_choices`: option_no,
generation, fields; the raw handle never reaches the model), the VB1 state (session status, minted
offer rows, operations with the pinned client_op_id, the booked offer) and the simulator
appointments, and the EXACT model-facing string. No reply carries an id: provider and location are
spoken by their `DISPLAY_MAP` names, an unmapped id as "with a clinician" / "at the clinic".

Seams: worker death is `vbc_support.VbcPauses.kill("after_effect")` (the VB1 call returned, its
effects committed, finish / publish not yet called); lease expiry and the request budget run on
the injected `vb1_support.FakeClock` only (no row waits 15 s or 30 s in real time). The T5 request
is bounded by a 10 s REAL timeout after the injected clock passes the budget, so a budget measured
in real time fails the row instead of passing slowly. T3d/T3e add a TEST-INSTALLED PostgreSQL
trigger (created by the admin login, scoped by WHEN to the row's call, dropped by the row; never
part of the product schema) as the in-transaction publication fault / barrier seam.

Case ids, what each asserts, and the expected red outcome. Every row except the T3f gateway row is
SCAFFOLDING at red: `Translator.handle` raises NotImplementedError("VBC skeleton") at the first
call (reported by `vbc_support.handle` as "SCAFFOLDING at red"), before any semantic assertion is
reachable. The `m05_vbc_publish_offers` command shape is now pinned in the shared contract
(`vbc_support`, lead decision on Codex F2), so the T3f gateway row calls it directly and is
SQL_SKELETON at red. Claim-time option resolution stays Translator-level.
- T1 lookup -> VERIFY_PROMPT_TEXT, verify -> VERIFIED_TEXT (session VERIFIED), availability ->
  options 1-3 (generation 1, next_option_no 4, fields = the minted VB1 offers' book fields, the
  exact option text, no handle or id in the reply), book(2) -> exactly the slot of option 2 (the
  operation's offer is option 2's handle, pinned client_op_id, one appointment at that time,
  session BOOKED_VERIFIED, VB1's own booked text; ledger DONE with an immutable resolved_payload
  that carries option 2's handle). Non-LOOKUP control: after lookup + verify the raw
  verify_record kinds are [LOOKUP, CANDIDATES, LOOKUP, DOB_CHECK], effects() == [verify_record,
  verify_record], lookups() == 2, and the synthetic filter check passes; at the end the reused
  worker shows effects() == [verify_record, verify_record, MINT, B1], lookups() == 4.
  Red: SCAFFOLDING.
- T2 availability replay (same toolCallId, another worker): the same reply bytes, generation,
  next_option_no and mapping rows unchanged, no new VB1 mint and no adapter search, and the
  replaying worker made no VB1 call at all (effects [], lookups 0, raw commands []); a book after
  the replay (option 3) books option 3's slot. Red: SCAFFOLDING.
- T3 two lists with different slots (options 1-3, then 4-6; generation 1 rows kept, never
  renumbered); a delayed book(2) from list A answers LATEST_TEXT with no VB1 book call (0 ops, 0
  appointments; ledger DONE LATEST_TEXT, no resolved_payload); book(5) books list B's second slot.
  Red: SCAFFOLDING.
- T3b book dies at `after_effect` (VB1 booked: 1 op, 1 appointment; ledger CLAIMED with a
  resolved_payload); a NEW availability (generation 2, options 4-5); then after the lease the
  redelivered book re-executes with the STORED payload: the B1 command carries the same handle
  hash and digest, VB1 REPLAYs (the reply is the op's stored text, never CHANGED_PAYLOAD or
  LATEST_TEXT); exactly 1 op and 1 appointment; resolved_payload byte-unchanged; no handoff.
  Red: SCAFFOLDING.
- T3c availability dies at `after_effect` (VB1 minted 3 offers): no mapping row, generation 0,
  next_option_no 1, ledger CLAIMED with no reply; the redelivery after the lease does NOT
  re-execute (no mint, no search) and follows the non-book rule: RECOVERY_PENDING then VB1
  handoff(staff_request) -> RECOVERED with VB1's callback text, one item; still no mapping, so a
  later book(1) is LATEST_TEXT with no VB1 book call. T3c is the BEFORE-publication crash case
  only; T3d-T3f cover the publication itself (Codex F2). Red: SCAFFOLDING.
- T3d[fault_on_ledger_reply | fault_on_second_option] the publication fails AFTER some of its
  writes (a test-installed trigger raises on (a) the ledger DONE/reply write, (b) the 2nd option
  row): the request answers HOLDING_TEXT; zero option rows, (1, 0), ledger CLAIMED with NULL
  reply, VB1's minted offers as VB1 left them; publish_offers attempted, finish never called;
  effects() == [MINT] with one LOOKUP read; after the trigger is dropped the redelivery
  converges as T3c. Variant (a) is M27's
  distinguishing assertion (a split publish-then-finish leaves options and counters committed);
  (b) kills a per-row-committed publication (M27b). T3d is rule 7's KNOWN abort (a): the port
  raises the database's own error (GatewayError P0001) from inside the transaction; it is the
  pre-commit control of T3g. Red: SCAFFOLDING.
- T3e successful publication with an atomic-visibility barrier (a test trigger parks the ledger
  DONE write on an advisory lock the test holds): a concurrent reader sees none of it; after
  release, options 1-3, (4, 1) and ledger DONE + reply together; one publish_offers call and no
  finish. Red: SCAFFOLDING.
- T3f gateway: publish_offers with a stale token on a row re-claimed by another token returns
  VBC_FENCED and changes nothing; the current-token control publishes; the stale token on the
  DONE row is fenced with the stored reply. Red: SQL_SKELETON (the first publish_offers call
  reaches the P0001 skeleton body).
- T3f Translator: worker A held at `after_effect` past the lease, B takes the row over
  (RECOVERED); A's publication is fenced: A answers the stored reply, options / counters / B's
  ledger row equal B's snapshot exactly. Red: SCAFFOLDING.
- T3g[immediate | after_lease] rule 7's AMBIGUOUS case (b) (Codex F2, fbf41a4 review): the
  publication COMMITS, then its acknowledgement is lost (`vbc_support.LostAckGateways(
  mode="after")` raises ConnectionError after the real call returned PUBLISHED). The request
  answers HOLDING_TEXT and makes no further vbc call (one publish, one claim, no finish /
  recovery) and VB1 saw one mint (effects() == [MINT], one LOOKUP read); in fresh sessions
  options 1-3, (4, 1), ledger DONE with the wrapper-captured reply, token NULL, no handoff. The
  redelivery (fresh Translator, immediately or after the lease) replays the stored reply exactly:
  no VB1 call at all (effects [], lookups 0, raw commands []), no search, no publish /
  finish / recovery; options, counters and the full ledger row byte-identical. It differs from
  T3d only in whether the publication committed. Red: SCAFFOLDING.
- T4 one request with four entries [availability (VB1 mint lost before commit), availability,
  book with an injected slot_ref, book(2)]: results in list order keyed by toolCallId with names;
  the failed availability answers VB1's unavailable text and publishes nothing, the next one
  publishes options 1-3 (generation 1), the injected book is refused with no VB1 call, book(2)
  books option 2's slot; VB1 effects ran in list order (effects() == [MINT, MINT, B1], the first
  MINT the lost-before attempt, and three LOOKUP reads); a redelivery of the whole request
  replays every result with no VB1 call (effects [], lookups 0, raw commands []).
  Red: SCAFFOLDING.
- T5 request budget: worker A holds a live claim on tc-1 (availability) at `after_effect`;
  worker B's request [tc-1, tc-2 book(1), tc-3 availability] WAITs on tc-1 (claim re-called);
  the injected clock passes 15 s: tc-1 answers HOLDING_TEXT (A's row untouched), tc-2 and tc-3
  answer BUDGET_TEXT with NO ledger row and B made no VB1 call (effects [], lookups 0, raw
  commands []); A finishes; a re-ask replays tc-1 and executes tc-2 (one booking) and tc-3
  (generation 2) once (effects() == [B1, MINT], two LOOKUP reads); a second re-ask is pure
  replay (effects [], lookups 0, raw commands []). Red: SCAFFOLDING.
- T6 display: the same list spoken with the full DISPLAY_MAP, a provider-only map and an empty
  map: mapped names, "with a clinician", "at the clinic"; no provider, location, department,
  slot, visit type, clinic, session or handle id in any reply. Red: SCAFFOLDING.
- T7a-T7f (v1r23, Codex 57805b99 F2 / ALIGN 571a1558; shared contract "EMPTY OFFERS") VB1's
  genuine empty availability is published as an EMPTY generation by exactly one publish_offers
  (generation + 1, next_option_no unchanged, no option row, ledger DONE NO_OFFERS_TEXT, token
  NULL): T7a initial empty, then book(1) LATEST_TEXT; T7b replacement empty, the delayed
  book(2) of list A refused LATEST_TEXT, then list 4-6 as generation 3 and book(5); T7c the
  TEMPORARILY_UNAVAILABLE control (finish only, nothing published, a prior option still
  books); T7d exact replay; T7e the gateway with `offers: []` (fence, PUBLISHED shape, the
  unchanged counter); T7f lost acknowledgement of the empty publication (the common rule 7
  path, no fast path). NO_OFFERS_TEXT is PENDING OWNER APPROVAL (K5). Red: SCAFFOLDING, T7e
  SQL_SKELETON. v1r24 (C2-E1/E3): with every slot cleared BOTH searches are empty, so T7a / T7b
  / T7d / T7f also pin exactly two simulator searches per empty availability, the first over
  VB1's default 14 days and the second over EARLIEST_WINDOW_DAYS (`track_searches`), one more
  LOOKUP read per VB1 offers invocation (lookup totals from the executed path) and a publish
  command without `lead`; T7b's third availability (a non-empty first reply) and T7c (a
  non-OFFERS first reply) pin that no second search is made.
- T8a-T8h (v1r24, C2-E1..E6, Codex ALIGN 6e6e9254; owner decision "option A, plus provide the
  earliest availability"; window and lead wording PENDING OWNER CONFIRMATION, K6) the EARLIEST
  option after an empty two-week search: T8a[plus30_plus45_reversed | tie_natural |
  tie_reversed] exactly one option (the minimum start_utc, a tie resolved by VB1's reply order,
  read from the recorded VB1 reply), its full payload, the composed reply, (2, 1), and book(1)
  books exactly it; T8b[mint_lost_before | mint_lost_after] (E4) the second search fails: one
  EMPTY generation, no extended handle exposed, the older list invalidated, exact replay; T8c an
  earliest option after a list (option 4, generation 2), the delayed old book refused, exact
  replay, book(4); T8d the gateway `lead` (1 offer publishes; 0 / 2 offers, unknown string,
  null, number, boolean, list, wrong case refused P0001 VBC_COMMAND_MALFORMED with every row
  unchanged; stale token fenced before and after); T8e death at `between_searches` (CLAIMED,
  nothing published, recovery without either search); T8f death at `after_effect` after the
  second search (same); T8g lost acknowledgement of the earliest publication (rule 7 (b)); T8h
  publication fault in the earliest publication (rule 7 (a)). Red: SCAFFOLDING, T8d
  SQL_SKELETON.

Interface assumptions (beyond the shared contract in `vbc_support`'s docstring; the executable
freeze reviews these):
- A VB1 reply reaches the model as the `text` of VB1's reply body; `lookup` is VB1 `identify`.
- The availability reply is pinned here: one line per option in option_no order, joined by one
  space, no preface: `OPTION_LINE` = "Option {n}: {day} at {time} {with} {at}." where day/time
  are the slot's local wall time in its department's zone in VB1's confirmation style
  ("Monday March 15", "10:30"), {with} is "with <provider name>" or "with a clinician", {at} is
  "at <location name>" or "at the clinic".
- `m05_vbc_offer_choices.fields` is exactly VB1's seven BOOK_FIELDS of the offer, as VB1's offer
  reply gives them; `handle` is the raw VB1 handle (its sha256 is a minted `m05_vb_offers` row).
- `resolved_payload` (shape otherwise unpinned) contains the raw handle and every field value of
  the resolved option.
- A book option outside the current generation is stored like N7's refusal: ledger DONE with
  LATEST_TEXT and no resolved_payload.
- A RETURNED non-OFFERS availability reply publishes nothing (generation and next_option_no
  unchanged); its ledger row is DONE with VB1's text. An OFFERS reply with no offer is NOT
  that case: it publishes an empty generation (shared contract, v1r23; T7).
- WAIT re-calls `m05_vbc_claim` (so B's claim count rises while it waits); a WAIT entry whose
  claimant is still working when the budget runs out answers HOLDING_TEXT.
- T6 builds the Translator directly with the shared constructor and another `display_map`.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import m02_support
import pytest
import sa_support as sa
import vb1_support as v
import vbc_support as w
from psycopg import sql

from haloflow.m05 import vb_text
from haloflow.m05.vb_booking import BOOK_FIELDS, VoiceBookingService
from haloflow.m05.vb_contract import Slot
from haloflow.m05.vbc_contract import (
    BUDGET_S,
    BUDGET_TEXT,
    EARLIEST_LEAD,
    EARLIEST_LEAD_TEXT,
    EARLIEST_WINDOW_DAYS,
    HOLDING_TEXT,
    LATEST_TEXT,
    LEASE_S,
    NO_OFFERS_TEXT,
    PAUSE_POINTS,
    client_op_id,
)

pytestmark = pytest.mark.postgres

ORG: Final = w.ORG
DOB_OK: Final = w.DOB_OK
VT1: Final = {"visit_type": "VT-1"}
REASON: Final = "staff_request"
MINT: Final = "m05_vb_offer_mint"
B1: Final = "m05_vb_book_intent"
H1: Final = "m05_vb_handoff_request"
VERIFY: Final = "m05_vb_verify_record"
#: the VB1 gateways that carry an effect (an execution), as opposed to session attach / reads.
#: `m05_vb_verify_record` stays listed: only its read-only LOOKUP command (`is_lookup_read`) is
#: a read; every other kind (CANDIDATES, DOB_CHECK, ...) records a result and is an effect.
EFFECT_GWS: Final = frozenset({MINT, B1, H1, "m05_vb_handoff_process", VERIFY,
                               "m05_vb_session_end"})
CALLBACK_TEXT: Final = v.CALLBACK_SENTENCE.format(callback=v.CALLBACK)
assert "after_effect" in PAUSE_POINTS

# --- the pinned option text (interface assumption, see the module docstring) ---------------------

OPTION_LINE: Final = "Option {n}: {when} {with_} {at}."
GENERIC_WITH: Final = "with a clinician"
GENERIC_AT: Final = "at the clinic"
#: each slot's spoken local time, written out by hand (independent of any formatter):
#: NY is EDT (-04:00) after 2027-03-14, AZ is MST (-07:00)
WHEN: Final = {
    "SLOT-NY-0001": "Monday March 15 at 10:30",      # 14:30Z
    "SLOT-NY-0002": "Monday March 15 at 11:00",      # 15:00Z
    "SLOT-AZ-0001": "Monday March 15 at 10:00",      # 17:00Z
    "SLOT-NY-0101": "Tuesday March 16 at 10:00",     # 14:00Z (T3 list B)
    "SLOT-NY-0102": "Tuesday March 16 at 11:00",     # 15:00Z
    "SLOT-NY-0103": "Tuesday March 16 at 12:00",     # 16:00Z
    # v1r24 T8: beyond VB1's 14-day window, inside EARLIEST_WINDOW_DAYS
    "SLOT-NY-0201": "Wednesday April 14 at 10:00",   # 14:00Z (+30 days)
    "SLOT-NY-0202": "Thursday April 29 at 10:00",    # 14:00Z (+45 days)
    "SLOT-NY-0301": "Wednesday April 14 at 13:00",   # 17:00Z (tie)
    "SLOT-AZ-0301": "Wednesday April 14 at 10:00",   # 17:00Z (tie, MST)
}
#: clinic A's offerable slots at the FakeClock start (PR-2 ineligible, fold slots outside hours)
LIST_A: Final = frozenset({"SLOT-NY-0001", "SLOT-NY-0002", "SLOT-AZ-0001"})
#: T3's second list: three different slots that replace list A's in the simulator
LIST_B_SLOTS: Final = {
    ref: Slot(ref, v.PRACTICE_A, datetime(2027, 3, 16, hh, 0, tzinfo=UTC),
              datetime(2027, 3, 16, hh, 30, tzinfo=UTC), "D-NY", "PR-1", "L-1", ("VVT-1",))
    for ref, hh in (("SLOT-NY-0101", 14), ("SLOT-NY-0102", 15), ("SLOT-NY-0103", 16))}
#: identifiers that must never be spoken
NEVER_SPOKEN: Final = ("PR-1", "PR-2", "L-1", "D-NY", "D-AZ", "SLOT-", "VVT-1", "VT-1",
                       v.CLINIC_A, v.PRACTICE_A, "handle", "vapi:")

new_call = w.new_call
pcid = w.pcid


# --- workers over the shared ports (vbc_support) -------------------------------------------------


def is_lookup_read(gateway: str, command: Any) -> bool:
    """VB1's read-only LOOKUP (`VoiceBookingService._lookup`: `m05_vb_verify_record` with
    result {"kind": "LOOKUP"}; its SQL branch writes nothing). Exactly that: another gateway, an
    absent / non-object command or result, an absent kind or any kind other than the str
    "LOOKUP" is NOT a lookup read (it stays an effect attempt)."""
    if gateway != VERIFY or not isinstance(command, dict):
        return False
    result = command.get("result")
    if not isinstance(result, dict):
        return False
    kind = result.get("kind")
    return type(kind) is str and kind == "LOOKUP"


def effects_of(commands: list[tuple[str, Any]]) -> list[str]:
    """Every attempted command to an EFFECT_GWS gateway, in order (duplicates kept), except the
    LOOKUP reads (`is_lookup_read`)."""
    return [g for g, c in commands if g in EFFECT_GWS and not is_lookup_read(g, c)]


def lookups_of(commands: list[tuple[str, Any]]) -> int:
    """How many of the attempted commands are LOOKUP reads (exactly those `effects_of` drops)."""
    return sum(1 for g, c in commands if is_lookup_read(g, c))


@dataclass
class Worker:
    t: Any
    vb1_gws: w.FaultGateways
    vbc_gws: w.VbcGateways | w.LostAckGateways

    def effects(self) -> list[str]:
        """The effect-carrying VB1 gateway commands this worker attempted, in order, without
        VB1's read-only LOOKUP (recorded by `FaultGateways` before delegation or a fault)."""
        return effects_of(self.vb1_gws.commands)

    def lookups(self) -> int:
        """The LOOKUP reads this worker attempted (the commands `effects()` leaves out)."""
        return lookups_of(self.vb1_gws.commands)

    def b1_commands(self) -> list[dict[str, Any]]:
        return [c for g, c in self.vb1_gws.commands if g == B1]


@dataclass
class OffersCall:
    """One VB1 `offers` invocation as the Translator made it (v1r24 recorder)."""
    window_days: Any
    kind: str
    offers: Any                       # the reply body's `offers` member (None if absent)


def record_offers(vb1: VoiceBookingService, log: list[OffersCall]) -> None:
    """Wrap the instance's `offers` (VB1 itself unchanged): every invocation is delegated with
    exactly the arguments given and recorded with the window it asked for and VB1's reply."""
    inner = vb1.offers

    async def offers(auth: Any, session_id: str, visit_type_id: str, *args: Any,
                     **kwargs: Any) -> Any:
        days = args[0] if args else kwargs.get("window_days", 14)
        reply = await inner(auth, session_id, visit_type_id, *args, **kwargs)
        body = json.loads(reply.body)
        log.append(OffersCall(days, reply.kind,
                              body.get("offers") if isinstance(body, dict) else None))
        return reply

    setattr(vb1, "offers", offers)    # noqa: B010 - an instance attribute, not the method


def worker(inst: Any, sim: Any, clock: v.FakeClock, *, name: str = "w1", pause: Any = None,
           display_map: dict[str, Any] | None = None,
           wrap_vbc: Callable[[w.VbcGateways], w.LostAckGateways] | None = None,
           offers_log: list[OffersCall] | None = None) -> Worker:
    vb1_gws = w.FaultGateways(inst)
    vbc_gws: w.VbcGateways | w.LostAckGateways = w.VbcGateways(inst)
    if wrap_vbc is not None:
        vbc_gws = wrap_vbc(vbc_gws)
    vb1 = VoiceBookingService(vb1_gws, sim, worker_id=name, clock=clock)
    if offers_log is not None:
        record_offers(vb1, offers_log)
    if display_map is None:
        t = w.translator(vbc_gws, vb1, clock, pause=pause)
    else:
        from haloflow.m05.vbc_vapi import Translator

        t = Translator(vbc_gws, vb1, settings=w.settings(), display_map=display_map,
                       clock=clock, pause=pause)
    return Worker(t, vb1_gws, vbc_gws)


async def call_tool(wk: Worker, call_id: str, tc: str, name: str, args: dict[str, Any]) -> str:
    reply = await w.handle(wk.t, w.tool_calls(call_id, [(tc, name, args)]))
    return w.only_result(reply, tc, name)


async def verified(wk: Worker, call_id: str) -> str:
    """lookup then verify; returns the VB1 session id (VERIFIED)."""
    assert await call_tool(wk, call_id, "tc-lookup", "lookup", {}) == vb_text.VERIFY_PROMPT_TEXT
    sid = sid_of(wk.vb1_gws.inst, call_id)
    assert v.session_row(wk.vb1_gws.inst, sid)["status"] == "OPEN"
    assert await call_tool(wk, call_id, "tc-verify", "verify", {"dob": DOB_OK}) == \
        vb_text.VERIFIED_TEXT
    assert v.session_row(wk.vb1_gws.inst, sid)["status"] == "VERIFIED"
    return sid


async def reach(p: w.VbcPauses, name: str, *tasks: asyncio.Task[Any],
                timeout: float = 20.0) -> None:
    """Wait until pause `name` is reached; if a task ends first, re-raise its outcome (so the
    skeleton's SCAFFOLDING failure surfaces at once instead of after the timeout)."""
    waiter = asyncio.ensure_future(p.reached(name))
    done, _ = await asyncio.wait({waiter, *tasks}, timeout=timeout,
                                 return_when=asyncio.FIRST_COMPLETED)
    if waiter in done:
        return
    waiter.cancel()
    for t in tasks:
        if t in done:
            t.result()
    raise AssertionError(f"pause {name!r} not reached")


async def until(pred: Callable[[], bool], *tasks: asyncio.Task[Any], what: str,
                timeout: float = 20.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not pred():
        for t in tasks:
            if t.done():
                t.result()
                raise AssertionError(f"request finished before {what}")
        assert loop.time() < deadline, f"timed out waiting for {what}"
        await asyncio.sleep(0.02)


# --- database reads ------------------------------------------------------------------------------


def sid_of(inst: Any, call_id: str) -> str:
    rows = w.q(inst, "SELECT session_id::text FROM {schema}.m05_vb_call_sessions"
               " WHERE provider_call_id = %s", (pcid(call_id),))
    assert len(rows) == 1, f"expected one VB1 session for the call, got {rows}"
    return str(rows[0][0])


def options_state(inst: Any, call_id: str) -> tuple[int, int]:
    """(next_option_no, offer_generation) of the binding row."""
    rows = w.q(inst, "SELECT next_option_no, offer_generation FROM {schema}.m05_vbc_calls"
               " WHERE provider = 'vapi' AND org_id = %s AND call_id = %s", (ORG, call_id))
    assert len(rows) == 1, f"expected one binding row, got {rows}"
    return int(rows[0][0]), int(rows[0][1])


def choices(inst: Any, call_id: str) -> list[dict[str, Any]]:
    rows = w.q(inst, "SELECT option_no, generation, handle, fields"
               " FROM {schema}.m05_vbc_offer_choices WHERE provider = 'vapi' AND org_id = %s"
               " AND call_id = %s ORDER BY option_no", (ORG, call_id))
    return [{"option_no": int(n), "generation": int(g), "handle": str(h), "fields": f}
            for n, g, h, f in rows]


def choice(inst: Any, call_id: str, option_no: int) -> dict[str, Any]:
    found = [c for c in choices(inst, call_id) if c["option_no"] == option_no]
    assert len(found) == 1, f"option {option_no} not mapped: {choices(inst, call_id)}"
    return found[0]


def ledger(inst: Any, call_id: str, tc: str) -> dict[str, Any] | None:
    rows = w.q(inst, "SELECT state, reply_text, resolved_payload, claim_token::text, tool_name"
               " FROM {schema}.m05_vbc_tool_calls WHERE provider = 'vapi' AND org_id = %s"
               " AND call_id = %s AND tool_call_id = %s", (ORG, call_id, tc))
    assert len(rows) <= 1, rows
    if not rows:
        return None
    return dict(zip(("state", "reply_text", "resolved_payload", "claim_token", "tool_name"),
                    rows[0], strict=True))


def must_ledger(inst: Any, call_id: str, tc: str) -> dict[str, Any]:
    row = ledger(inst, call_id, tc)
    assert row is not None, f"no ledger row for {tc}"
    return row


def minted(inst: Any, sid: str) -> dict[str, dict[str, Any]]:
    """VB1's minted offers of the session, by handle_sha256."""
    rows = w.q(inst, "SELECT handle_sha256, visit_type_id, provider_id, department_id,"
               " location_id, slot_ref, start_utc, end_utc FROM {schema}.m05_vb_offers"
               " WHERE session_id = %s", (sid,))
    return {str(r[0]): dict(zip(("visit_type_id", "provider_id", "department_id", "location_id",
                                 "slot_ref", "start_utc", "end_utc"), r[1:], strict=True))
            for r in rows}


def booked(inst: Any, sid: str) -> list[dict[str, Any]]:
    """Each VB1 operation of the session with the offer it booked."""
    rows = w.q(inst, "SELECT op.op_id::text, op.client_op_id, op.state, o.handle_sha256,"
               " o.slot_ref FROM {schema}.m05_vb_operations op JOIN {schema}.m05_vb_offers o"
               " ON o.offer_id = op.offer_id WHERE op.session_id = %s ORDER BY op.created_at",
               (sid,))
    return [dict(zip(("op_id", "client_op_id", "state", "handle_sha256", "slot_ref"), r,
                     strict=True)) for r in rows]


def n_ops(inst: Any) -> int:
    return int(w.q(inst, "SELECT count(*) FROM {schema}.m05_vb_operations")[0][0])


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def utc_z(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- oracles -------------------------------------------------------------------------------------


def assert_lookup_filter_exact() -> None:
    """Synthetic commands: an absent / malformed result or kind, another spelling or another kind
    of `m05_vb_verify_record` stays an effect and is never counted as a LOOKUP read; a LOOKUP
    result on another gateway is that gateway's effect."""
    not_reads: list[tuple[str, Any]] = [
        (VERIFY, None), (VERIFY, {}), (VERIFY, {"kind": "LOOKUP"}), (VERIFY, {"result": None}),
        (VERIFY, {"result": "LOOKUP"}), (VERIFY, {"result": ["LOOKUP"]}),
        (VERIFY, {"result": {}}), (VERIFY, {"result": {"kind": None}}),
        (VERIFY, {"result": {"kind": "lookup"}}), (VERIFY, {"result": {"kind": "LOOKUP "}}),
        (VERIFY, {"result": {"kind": ["LOOKUP"]}}), (VERIFY, {"result": {"kind": "DOB_CHECK"}})]
    assert effects_of(not_reads) == [VERIFY] * len(not_reads), effects_of(not_reads)
    assert lookups_of(not_reads) == 0
    read = {"result": {"kind": "LOOKUP"}}
    assert effects_of([(VERIFY, read), (MINT, read), (VERIFY, read)]) == [MINT]
    assert lookups_of([(VERIFY, read), (MINT, read), (VERIFY, read)]) == 2


def expected_options(rows: list[dict[str, Any]],
                     display: dict[str, Any] | None = None) -> str:
    """The pinned availability reply for mapping rows (option_no order)."""
    d = display if display is not None else w.DISPLAY_MAP
    lines = []
    for r in sorted(rows, key=lambda r: r["option_no"]):
        f = r["fields"]
        prov, loc = d["providers"].get(f["provider_id"]), d["locations"].get(f["location_id"])
        lines.append(OPTION_LINE.format(
            n=r["option_no"], when=WHEN[f["slot_ref"]],
            with_=f"with {prov}" if prov is not None else GENERIC_WITH,
            at=f"at {loc}" if loc is not None else GENERIC_AT))
    return " ".join(lines)


def assert_mapping(inst: Any, call_id: str, sid: str, *, generation: int, numbers: list[int],
                   slots: frozenset[str]) -> list[dict[str, Any]]:
    """The rows of `generation` are exactly `numbers`, each a minted VB1 offer of the session
    (raw handle -> handle_sha256) carrying exactly that offer's book fields, over `slots`."""
    rows = [c for c in choices(inst, call_id) if c["generation"] == generation]
    assert [c["option_no"] for c in rows] == numbers, rows
    offers = minted(inst, sid)
    for c in rows:
        f = c["fields"]
        assert isinstance(f, dict) and set(f) == set(BOOK_FIELDS), f
        o = offers.get(sha(c["handle"]))
        assert o is not None, f"option {c['option_no']}: handle is not a minted VB1 offer"
        assert f == {**{k: o[k] for k in ("visit_type_id", "provider_id", "department_id",
                                          "location_id", "slot_ref")},
                     "start_utc": utc_z(o["start_utc"]), "end_utc": utc_z(o["end_utc"])}, (f, o)
    assert {c["fields"]["slot_ref"] for c in rows} == slots, rows
    return rows


def assert_not_exposed(inst: Any, call_id: str, text: str, *extra: str) -> None:
    for c in choices(inst, call_id):
        assert c["handle"] not in text, "a raw VB1 handle reached the model"
    for ident in (*NEVER_SPOKEN, call_id, *extra):
        assert ident not in text, f"the reply exposes {ident!r}: {text!r}"


def assert_booked_option(inst: Any, sim: Any, call_id: str, sid: str, tc: str, option_no: int,
                         reply: str, slots: dict[str, Slot]) -> dict[str, Any]:
    """Exactly one operation, which booked option `option_no`'s handle (pinned client_op_id);
    one appointment at that slot's time; the model reply is VB1's stored text."""
    opt = choice(inst, call_id, option_no)
    ops = booked(inst, sid)
    assert len(ops) == 1, ops
    assert ops[0]["client_op_id"] == client_op_id(pcid(call_id), tc), ops
    assert ops[0]["handle_sha256"] == sha(opt["handle"]), "booked another option's offer"
    assert ops[0]["slot_ref"] == opt["fields"]["slot_ref"], ops
    slot = slots[opt["fields"]["slot_ref"]]
    appts = sim.active_appointments(v.CLINIC_A)
    assert [(a.start_utc, a.provider_id, a.department_id) for a in appts] == [
        (slot.start_utc, slot.provider_id, slot.department_id)], appts
    stored = json.loads(v.stored_response(inst, ops[0]["op_id"]))
    assert stored["kind"] == "OP_BOOKED", stored
    assert reply == stored["text"], (reply, stored["text"])
    assert reply.startswith(vb_text.BOOKED_SENTENCE.format(
        provider=v.PROVIDER_DISPLAY, location=v.LOCATION_DISPLAY,
        day=WHEN[slot.slot_ref].split(" at ")[0], time=WHEN[slot.slot_ref].split(" at ")[1])), \
        reply
    assert v.session_row(inst, sid)["status"] == "BOOKED_VERIFIED"
    row = must_ledger(inst, call_id, tc)
    assert (row["state"], row["reply_text"], row["claim_token"]) == ("DONE", reply, None), row
    payload = row["resolved_payload"]
    assert isinstance(payload, dict), payload
    blob = json.dumps(payload)
    assert opt["handle"] in blob, "resolved_payload does not carry the option's handle"
    assert all(str(val) in blob for val in opt["fields"].values()), payload
    return ops[0]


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


def slots_a(sim: Any) -> dict[str, Slot]:
    return dict(sim.clinics[v.CLINIC_A].slots)


# --- T1 ------------------------------------------------------------------------------------------


def test_vbc_t1_conversation_books_exactly_option_two(install: Any, sim: Any,
                                                      clock: v.FakeClock) -> None:
    """T1. SCAFFOLDING at red (Translator.handle raises NotImplementedError)."""
    async def scenario() -> None:
        wk, call = worker(install, sim, clock), new_call()
        sid = await verified(wk, call)
        # non-LOOKUP control (Codex 75e1ac91 point 4), read from the RAW recorder, not through
        # `is_lookup_read`: VB1's identify and verify each make one LOOKUP read and then record
        # a result (CANDIDATES, DOB_CHECK) through the same gateway; those records are effects
        raw_kinds = [c["result"]["kind"] for g, c in wk.vb1_gws.commands if g == VERIFY]
        assert raw_kinds == ["LOOKUP", "CANDIDATES", "LOOKUP", "DOB_CHECK"], raw_kinds
        assert wk.effects() == [VERIFY, VERIFY], wk.effects()
        assert wk.lookups() == 2
        assert_lookup_filter_exact()
        assert must_ledger(install, call, "tc-lookup")["reply_text"] == vb_text.VERIFY_PROMPT_TEXT
        assert options_state(install, call) == (1, 0)
        text = await call_tool(wk, call, "tc-avail", "availability", VT1)
        rows = assert_mapping(install, call, sid, generation=1, numbers=[1, 2, 3], slots=LIST_A)
        assert options_state(install, call) == (4, 1)
        assert text == expected_options(rows), text
        assert_not_exposed(install, call, text, sid)
        row = must_ledger(install, call, "tc-avail")
        assert (row["state"], row["reply_text"], row["resolved_payload"]) == ("DONE", text, None)
        assert (n_ops(install), sim.calls["book"]) == (0, 0)
        out = await call_tool(wk, call, "tc-book", "book", {"option": 2})
        assert_booked_option(install, sim, call, sid, "tc-book", 2, out, slots_a(sim))
        assert f"Option 2: {WHEN[choice(install, call, 2)['fields']['slot_ref']]} " in text
        assert_not_exposed(install, call, out, sid)
        assert sim.calls["book"] == 1
        assert options_state(install, call) == (4, 1)     # a book publishes nothing
        # the reused worker: its setup (2 reads, 2 records), then one read before each of the
        # mint and the book
        assert wk.effects() == [VERIFY, VERIFY, MINT, B1], wk.effects()
        assert wk.lookups() == 4

    asyncio.run(scenario())


# --- T2 ------------------------------------------------------------------------------------------


def test_vbc_t2_availability_replay_keeps_reply_generation_and_numbers(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """T2. SCAFFOLDING at red (Translator.handle raises NotImplementedError)."""
    async def scenario() -> None:
        call = new_call()
        w0 = worker(install, sim, clock, name="w0")
        sid = await verified(w0, call)
        first = await call_tool(w0, call, "tc-avail", "availability", VT1)
        mapping, state = choices(install, call), options_state(install, call)
        offers, searches = minted(install, sid), sim.calls["search_open_slots"]
        assert state == (4, 1) and len(offers) == 3
        w1 = worker(install, sim, clock, name="w1")
        again = await call_tool(w1, call, "tc-avail", "availability", VT1)
        assert again == first
        assert choices(install, call) == mapping
        assert options_state(install, call) == state
        assert minted(install, sid) == offers and sim.calls["search_open_slots"] == searches
        assert MINT not in w1.effects() and w1.effects() == []
        assert w1.lookups() == 0 and w1.vb1_gws.commands == []   # a replay never invokes VB1
        assert must_ledger(install, call, "tc-avail")["reply_text"] == first
        out = await call_tool(w1, call, "tc-book", "book", {"option": 3})
        assert_booked_option(install, sim, call, sid, "tc-book", 3, out, slots_a(sim))

    asyncio.run(scenario())


# --- T3 ------------------------------------------------------------------------------------------


def test_vbc_t3_delayed_book_from_earlier_list_refused_later_option_books(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """T3. SCAFFOLDING at red (Translator.handle raises NotImplementedError)."""
    async def scenario() -> None:
        wk, call = worker(install, sim, clock), new_call()
        sid = await verified(wk, call)
        text_a = await call_tool(wk, call, "tc-avail-a", "availability", VT1)
        rows_a = assert_mapping(install, call, sid, generation=1, numbers=[1, 2, 3],
                                slots=LIST_A)
        assert text_a == expected_options(rows_a)
        # the clinic's open slots change: list B has three different slots
        clinic = sim.clinics[v.CLINIC_A]
        all_slots = {**clinic.slots, **LIST_B_SLOTS}
        for ref in LIST_A:
            del clinic.slots[ref]
        clinic.slots.update(LIST_B_SLOTS)
        text_b = await call_tool(wk, call, "tc-avail-b", "availability", VT1)
        rows_b = assert_mapping(install, call, sid, generation=2, numbers=[4, 5, 6],
                                slots=frozenset(LIST_B_SLOTS))
        assert text_b == expected_options(rows_b), text_b
        assert text_b.startswith("Option 4: ")
        assert options_state(install, call) == (7, 2)
        assert [c for c in choices(install, call) if c["generation"] == 1] == rows_a  # kept
        # the delayed book(2) from list A: refused at claim, no VB1 book call
        stale = await call_tool(wk, call, "tc-book-old", "book", {"option": 2})
        assert stale == LATEST_TEXT, stale
        assert wk.b1_commands() == [] and n_ops(install) == 0
        assert sim.calls["book"] == 0 and sim.active_appointments(v.CLINIC_A) == []
        row = must_ledger(install, call, "tc-book-old")
        assert (row["state"], row["reply_text"], row["resolved_payload"]) == (
            "DONE", LATEST_TEXT, None), row
        assert v.session_row(install, sid)["status"] == "VERIFIED"
        # book(5): list B's second slot
        out = await call_tool(wk, call, "tc-book-new", "book", {"option": 5})
        op = assert_booked_option(install, sim, call, sid, "tc-book-new", 5, out, all_slots)
        assert op["slot_ref"] == rows_b[1]["fields"]["slot_ref"]
        assert f"Option 5: {WHEN[op['slot_ref']]} " in text_b
        assert len(wk.b1_commands()) == 1

    asyncio.run(scenario())


# --- T3b -----------------------------------------------------------------------------------------


def test_vbc_t3b_book_takeover_uses_stored_payload_after_new_list(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """T3b. SCAFFOLDING at red (Translator.handle raises NotImplementedError)."""
    async def scenario() -> None:
        call = new_call()
        w0 = worker(install, sim, clock, name="w0")
        sid = await verified(w0, call)
        await call_tool(w0, call, "tc-avail", "availability", VT1)
        opt2 = choice(install, call, 2)
        dying = w.VbcPauses()
        dying.kill("after_effect")
        wa = worker(install, sim, clock, name="wa", pause=dying)
        with pytest.raises(v.WorkerKilled):
            await call_tool(wa, call, "tc-book", "book", {"option": 2})
        row = must_ledger(install, call, "tc-book")
        assert (row["state"], row["reply_text"]) == ("CLAIMED", None), row
        payload, dead_token = row["resolved_payload"], row["claim_token"]
        assert isinstance(payload, dict) and opt2["handle"] in json.dumps(payload), payload
        [first_b1] = wa.b1_commands()
        assert first_b1["handle_sha256"] == sha(opt2["handle"])
        assert first_b1["client_op_id"] == client_op_id(pcid(call), "tc-book")
        ops = booked(install, sid)
        assert len(ops) == 1 and ops[0]["slot_ref"] == opt2["fields"]["slot_ref"], ops
        assert len(sim.active_appointments(v.CLINIC_A)) == 1
        # a NEW availability: generation 2, options 4-5 (the booked slot is taken)
        w1 = worker(install, sim, clock, name="w1")
        text_b = await call_tool(w1, call, "tc-avail-2", "availability", VT1)
        rows_b = assert_mapping(install, call, sid, generation=2, numbers=[4, 5],
                                slots=LIST_A - {opt2["fields"]["slot_ref"]})
        assert text_b == expected_options(rows_b)
        assert options_state(install, call) == (6, 2)
        # the redelivery after the lease: takeover with the STORED payload
        clock.advance(seconds=LEASE_S + 1)
        wb = worker(install, sim, clock, name="wb")
        out = await call_tool(wb, call, "tc-book", "book", {"option": 2})
        [again_b1] = wb.b1_commands()
        assert (again_b1["handle_sha256"], again_b1["digest"], again_b1["client_op_id"]) == (
            first_b1["handle_sha256"], first_b1["digest"], first_b1["client_op_id"])
        assert out not in (LATEST_TEXT, HOLDING_TEXT, CALLBACK_TEXT), out
        assert H1 not in wb.effects()
        assert sim.calls["book"] == 1
        op = assert_booked_option(install, sim, call, sid, "tc-book", 2, out, slots_a(sim))
        assert op["op_id"] == ops[0]["op_id"]
        assert must_ledger(install, call, "tc-book")["resolved_payload"] == payload  # immutable
        fenced = w.gw(install, "finish", {**w.tool_key(call, "tc-book"),
                                          "claim_token": dead_token, "reply_text": "late"})
        assert fenced["outcome"] == "success" and fenced["value"]["outcome"] == "VBC_FENCED", \
            fenced
        assert must_ledger(install, call, "tc-book")["reply_text"] == out
        assert v.session_row(install, sid)["handoff_reasons"] in (None, [])

    asyncio.run(scenario())


# --- T3c -----------------------------------------------------------------------------------------


def test_vbc_t3c_availability_crash_before_publish_leaves_no_mapping(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """T3c. SCAFFOLDING at red (Translator.handle raises NotImplementedError)."""
    async def scenario() -> None:
        call = new_call()
        sid = await verified(worker(install, sim, clock, name="w0"), call)
        dying = w.VbcPauses()
        dying.kill("after_effect")
        with pytest.raises(v.WorkerKilled):
            await call_tool(worker(install, sim, clock, name="wa", pause=dying), call,
                            "tc-avail", "availability", VT1)
        offers, searches = minted(install, sid), sim.calls["search_open_slots"]
        assert len(offers) == 3                          # VB1 minted ...
        assert choices(install, call) == []              # ... but nothing was published
        assert options_state(install, call) == (1, 0)
        row = must_ledger(install, call, "tc-avail")
        assert (row["state"], row["reply_text"]) == ("CLAIMED", None), row
        clock.advance(seconds=LEASE_S + 1)
        wb = worker(install, sim, clock, name="wb")
        out = await call_tool(wb, call, "tc-avail", "availability", VT1)
        assert out == CALLBACK_TEXT, out                  # the non-book rule: handoff
        assert MINT not in wb.effects() and H1 in wb.effects()
        assert minted(install, sid) == offers and sim.calls["search_open_slots"] == searches
        assert choices(install, call) == [] and options_state(install, call) == (1, 0)
        row = must_ledger(install, call, "tc-avail")
        assert (row["state"], row["reply_text"], row["claim_token"]) == (
            "RECOVERED", CALLBACK_TEXT, None), row
        s = v.session_row(install, sid)
        assert (s["handoff_reasons"], s["handoff_done"]) == ([REASON], [REASON]), s
        assert v.items(install, sid) == {(REASON, "")}
        # the lost list cannot be booked from: no mapping exists
        stale = await call_tool(wb, call, "tc-book", "book", {"option": 1})
        assert stale == LATEST_TEXT, stale
        assert wb.b1_commands() == [] and n_ops(install) == 0

    asyncio.run(scenario())


# --- T3d / T3e / T3f: atomic offer publication (Codex F2, d9d47dc review) ----------------------
#
# Fault seam: a TEST-INSTALLED trigger, created by the admin login (the fixture seam the m05 fault
# rows already use, e.g. test_fx1_x01) on the tenant's vbc table and dropped by the row; never part
# of the product schema. It is scoped by WHEN to this row's call (and tool call), and created
# BEFORE the first Translator call so its setup runs (and must succeed) at red. Its function runs
# inside the SECURITY DEFINER gateway as the m05 owner, which holds SELECT on the vbc tables.

PUBLISH: Final = "m05_vbc_publish_offers"
FINISH: Final = "m05_vbc_finish"
FAULT_MESSAGE: Final = "VBC_TEST_PUBLICATION_FAULT"
BARRIER_KEY: Final = 7_252_001          # the T3e advisory-lock key


def add_trigger(inst: Any, name: str, table: str, event: str, when: sql.Composable,
                body: str) -> None:
    """CREATE FUNCTION {name}_fn (plpgsql `body`, `{s}` = the schema) and a BEFORE `event`
    FOR EACH ROW trigger `name` on `table` WHEN (`when`)."""
    s = sql.Identifier(inst.schema)
    fn = sql.SQL("{}.{}").format(s, sql.Identifier(f"{name}_fn"))
    sa.admin(inst, sql.SQL("CREATE FUNCTION {fn}() RETURNS trigger LANGUAGE plpgsql AS {body}")
             .format(fn=fn, body=sql.Literal(body.replace("{s}", f'"{inst.schema}"'))))
    sa.admin(inst, sql.SQL("CREATE TRIGGER {t} BEFORE " + event + " ON {s}.{tab} FOR EACH ROW"
                           " WHEN ({when}) EXECUTE FUNCTION {fn}()").format(
        t=sql.Identifier(name), s=s, tab=sql.Identifier(table), when=when, fn=fn))
    found = w.q(inst, "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid"
                " JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = %s"
                " AND c.relname = %s AND t.tgname = %s", (inst.schema, table, name))
    assert found == [(1,)], f"fault seam {name} not installed: {found}"


def drop_trigger(inst: Any, name: str, table: str) -> None:
    s = sql.Identifier(inst.schema)
    sa.admin(inst, sql.SQL("DROP TRIGGER IF EXISTS {} ON {}.{}").format(
        sql.Identifier(name), s, sql.Identifier(table)))
    sa.admin(inst, sql.SQL("DROP FUNCTION IF EXISTS {}.{}()").format(
        s, sql.Identifier(f"{name}_fn")))


_RAISE: Final = (f"BEGIN RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = '{FAULT_MESSAGE}';"
                 " END")


def fault_on_ledger_reply(inst: Any, call_id: str, tc: str) -> tuple[str, str]:
    """Variant (a): the ledger row of (`call_id`, `tc`) becoming DONE (its reply write) raises."""
    add_trigger(inst, "vbc_t3d_fault_a", "m05_vbc_tool_calls", "INSERT OR UPDATE",
                sql.SQL("NEW.call_id = {} AND NEW.tool_call_id = {} AND NEW.state = 'DONE'")
                .format(sql.Literal(call_id), sql.Literal(tc)), _RAISE)
    return "vbc_t3d_fault_a", "m05_vbc_tool_calls"


def fault_on_second_option(inst: Any, call_id: str, tc: str) -> tuple[str, str]:
    """Variant (b): the 2nd option row of a generation of `call_id` raises (the 1st row of that
    generation is already written in the same publication), in any insert order or form."""
    del tc
    add_trigger(inst, "vbc_t3d_fault_b", "m05_vbc_offer_choices", "INSERT",
                sql.SQL("NEW.call_id = {}").format(sql.Literal(call_id)),
                "BEGIN IF EXISTS (SELECT 1 FROM {s}.m05_vbc_offer_choices c"
                " WHERE c.provider = NEW.provider AND c.org_id = NEW.org_id"
                " AND c.call_id = NEW.call_id AND c.generation = NEW.generation) THEN "
                + _RAISE.removeprefix("BEGIN ").removesuffix(" END")
                + " END IF; RETURN NEW; END")
    return "vbc_t3d_fault_b", "m05_vbc_offer_choices"


def ledger_full(inst: Any, call_id: str, tc: str) -> tuple[Any, ...]:
    """Every mutable column of one ledger row (byte-for-byte comparison)."""
    rows = w.q(inst, "SELECT state, claim_token::text, lease_until, reply_text, resolved_payload,"
               " recovery_attempts, updated_at, finished_at FROM {schema}.m05_vbc_tool_calls"
               " WHERE provider = 'vapi' AND org_id = %s AND call_id = %s AND tool_call_id = %s",
               (ORG, call_id, tc))
    assert len(rows) == 1, rows
    return tuple(rows[0])


def publication_snapshot(inst: Any, call_id: str, tc: str) -> tuple[Any, ...]:
    """(option rows with display_text, (next_option_no, offer_generation), the full ledger row)."""
    rows = w.q(inst, "SELECT option_no, generation, handle, fields, display_text"
               " FROM {schema}.m05_vbc_offer_choices WHERE provider = 'vapi' AND org_id = %s"
               " AND call_id = %s ORDER BY option_no", (ORG, call_id))
    return ([tuple(r) for r in rows], options_state(inst, call_id), ledger_full(inst, call_id, tc))


@pytest.mark.parametrize("fault", [fault_on_ledger_reply, fault_on_second_option],
                         ids=["fault_on_ledger_reply", "fault_on_second_option"])
def test_vbc_t3d_publication_fault_after_partial_writes_commits_nothing(
        install: Any, sim: Any, clock: v.FakeClock,
        fault: Callable[[Any, str, str], tuple[str, str]]) -> None:
    """T3d. The publication itself fails AFTER some of its writes: (a) the ledger DONE/reply
    write raises (the option rows and counters are already written in that transaction), (b) the
    2nd option row raises (the 1st is written). Rule 7's KNOWN abort (a), the pre-commit control
    of T3g (lost ack after commit). Pinned outcome (`vbc_vapi` rule 7): the request
    answers HOLDING_TEXT; in fresh sessions there are zero option rows, (next_option_no,
    offer_generation) = (1, 0) as before, the ledger row still CLAIMED with its token and NULL
    reply, VB1's three minted offers as VB1 left them; the Translator attempted
    `m05_vbc_publish_offers` and never `m05_vbc_finish` for the availability. Then (trigger
    dropped) the redelivery after the lease converges exactly as T3c (RECOVERED, CALLBACK_TEXT,
    still no mapping).
    M27 distinguishing assertion: a split implementation (publish commits mapping/counters, then
    finishes the ledger in a separate call) leaves option rows and counters committed under
    variant (a) -> `choices == []` / `(1, 0)` fail. M27b: a publication that commits per option
    row leaves option 1 under (b). SCAFFOLDING at red (the trigger is installed first and must
    succeed at red)."""
    async def scenario() -> None:
        call = new_call()
        name, table = fault(install, call, "tc-avail")
        try:
            sid = await verified(worker(install, sim, clock, name="w0"), call)
            assert options_state(install, call) == (1, 0)
            wa = worker(install, sim, clock, name="wa")
            out = await call_tool(wa, call, "tc-avail", "availability", VT1)
            assert out == HOLDING_TEXT, out
            assert PUBLISH in wa.vbc_gws.calls and FINISH not in wa.vbc_gws.calls, \
                wa.vbc_gws.calls
            assert wa.effects() == [MINT], wa.effects()
            assert wa.lookups() == 1                     # VB1 offers' LOOKUP before the mint
            # fresh sessions (each read is its own connection): nothing of the publication
            assert choices(install, call) == []
            assert options_state(install, call) == (1, 0)
            row = must_ledger(install, call, "tc-avail")
            assert (row["state"], row["reply_text"], row["resolved_payload"]) == (
                "CLAIMED", None, None), row
            assert row["claim_token"] is not None
            offers = minted(install, sid)
            assert len(offers) == 3 and {o["slot_ref"] for o in offers.values()} == LIST_A
            assert n_ops(install) == 0
        finally:
            drop_trigger(install, name, table)
        # recovery converges as T3c: the non-book rule, no re-execution, no mapping
        clock.advance(seconds=LEASE_S + 1)
        wb = worker(install, sim, clock, name="wb")
        again = await call_tool(wb, call, "tc-avail", "availability", VT1)
        assert again == CALLBACK_TEXT, again
        assert MINT not in wb.effects() and H1 in wb.effects()
        assert PUBLISH not in wb.vbc_gws.calls
        assert minted(install, sid) == offers
        assert choices(install, call) == [] and options_state(install, call) == (1, 0)
        row = must_ledger(install, call, "tc-avail")
        assert (row["state"], row["reply_text"], row["claim_token"]) == (
            "RECOVERED", CALLBACK_TEXT, None), row

    asyncio.run(scenario())


def test_vbc_t3e_successful_publication_visible_all_or_nothing(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """T3e. Successful publication control with an atomic-visibility barrier: a test trigger makes
    the ledger DONE write of tc-avail wait on an advisory lock the test holds, so the publication
    transaction is parked mid-way (pg_blocking_pids proves it). A concurrent reader then sees NONE
    of it: no option row, (1, 0), ledger CLAIMED with NULL reply. After release it sees ALL
    together: options 1-3 (generation 1, the minted offers' fields, display_text = the option
    text), (4, 1), ledger DONE with the exact reply, token NULL. The availability request made
    exactly one `m05_vbc_publish_offers` call and no `m05_vbc_finish` (kills a Translator that
    finishes separately); a split publish-then-finish shows committed options at the barrier
    (M27). SCAFFOLDING at red (the trigger is installed first)."""
    async def scenario() -> None:
        call = new_call()
        add_trigger(install, "vbc_t3e_barrier", "m05_vbc_tool_calls", "UPDATE",
                    sql.SQL("NEW.call_id = {} AND NEW.tool_call_id = 'tc-avail'"
                            " AND NEW.state = 'DONE'").format(sql.Literal(call)),
                    f"BEGIN PERFORM pg_advisory_xact_lock({BARRIER_KEY}); RETURN NEW; END")
        sid = await verified(worker(install, sim, clock, name="w0"), call)
        wa = worker(install, sim, clock, name="wa")
        barrier = w.LockBarrier(install, "SELECT pg_advisory_xact_lock(%s)", (BARRIER_KEY,))
        task: asyncio.Task[Any] | None = None
        try:
            task = asyncio.create_task(call_tool(wa, call, "tc-avail", "availability", VT1))
            await until(lambda: len(barrier.blocked()) == 1, task,
                        what="the publication parked at the ledger DONE write")
            assert choices(install, call) == []
            assert options_state(install, call) == (1, 0)
            row = must_ledger(install, call, "tc-avail")
            assert (row["state"], row["reply_text"]) == ("CLAIMED", None), row
        finally:
            barrier.release()
        assert task is not None
        text = await asyncio.wait_for(task, 20)
        rows = assert_mapping(install, call, sid, generation=1, numbers=[1, 2, 3], slots=LIST_A)
        assert options_state(install, call) == (4, 1)
        assert text == expected_options(rows), text
        stored = w.q(install, "SELECT option_no, display_text FROM {schema}.m05_vbc_offer_choices"
                     " WHERE org_id = %s AND call_id = %s ORDER BY option_no", (ORG, call))
        assert " ".join(f"Option {n}: {d}." for n, d in stored) == text, stored
        row = must_ledger(install, call, "tc-avail")
        assert (row["state"], row["reply_text"], row["claim_token"]) == ("DONE", text, None), row
        assert wa.vbc_gws.calls.count(PUBLISH) == 1 and FINISH not in wa.vbc_gws.calls, \
            wa.vbc_gws.calls
        drop_trigger(install, "vbc_t3e_barrier", "m05_vbc_tool_calls")

    asyncio.run(scenario())


def _offer(ref: str, start: str, end: str) -> dict[str, Any]:
    fields = {"visit_type_id": "VT-1", "provider_id": "PR-1", "department_id": "D-NY",
              "location_id": "L-1", "slot_ref": ref, "start_utc": start, "end_utc": end}
    assert set(fields) == set(BOOK_FIELDS)
    return {"handle": f"vbc-t3f-synthetic-handle-{ref}", "fields": fields,
            "display_text": f"{WHEN[ref]} with {v.PROVIDER_DISPLAY} at {v.LOCATION_DISPLAY}"}


def test_vbc_t3f_publish_gateway_stale_token_fenced_changes_nothing(install: Any) -> None:
    """T3f (gateway). A CLAIMED availability row re-claimed by token B (owner DML): publish_offers
    with the stale token A RETURNS VBC_FENCED (reply_text null) and changes nothing (no option
    row, (1, 0), the full ledger row byte-equal); the current-token control publishes options 1-2
    (generation 1, (3, 1), DONE, the composed reply, token NULL); the stale token on the now DONE
    row is VBC_FENCED with the stored reply and changes nothing. Kills: stale-token publish not
    fenced; a fenced publish that still writes counters or option rows. SQL_SKELETON at red."""
    call, tc = new_call(), "tc-avail"
    w.seed_binding(install, call)
    token_a, token_b = str(uuid.uuid4()), str(uuid.uuid4())
    out = w.as_role(install, w.OWNER,
                    "INSERT INTO {schema}.m05_vbc_tool_calls (provider, org_id, call_id,"
                    " tool_call_id, clinic_id, digest, tool_name, state, claim_token,"
                    " lease_until, created_at, updated_at) VALUES ('vapi', %s, %s, %s, %s, %s,"
                    " 'availability', 'CLAIMED', %s::uuid,"
                    " %s::timestamptz + interval '30 seconds', %s, %s)",
                    (ORG, call, tc, v.CLINIC_A, w.request_digest("availability", VT1), token_b,
                     w.NOW, w.NOW, w.NOW))
    assert out["outcome"] == "success", out
    offers = [_offer("SLOT-NY-0001", "2027-03-15T14:30:00Z", "2027-03-15T15:00:00Z"),
              _offer("SLOT-NY-0002", "2027-03-15T15:00:00Z", "2027-03-15T15:30:00Z")]
    before = publication_snapshot(install, call, tc)
    assert before[0] == [] and before[1] == (1, 0)
    stale = w.gw(install, "publish_offers", {**w.tool_key(call, tc), "claim_token": token_a,
                                             "offers": offers})
    assert stale["outcome"] == "success", stale
    assert stale["value"] == {"outcome": "VBC_FENCED", "reply_text": None}, stale
    assert publication_snapshot(install, call, tc) == before
    # control: the current token publishes everything together
    ok = w.gw(install, "publish_offers", {**w.tool_key(call, tc), "claim_token": token_b,
                                          "offers": offers})
    assert ok["outcome"] == "success", ok
    rows = choices(install, call)
    assert [(c["option_no"], c["generation"], c["handle"], c["fields"]) for c in rows] == [
        (n, 1, o["handle"], o["fields"]) for n, o in ((1, offers[0]), (2, offers[1]))], rows
    reply = expected_options(rows)
    assert reply == " ".join(f"Option {n}: {o['display_text']}." for n, o in
                             ((1, offers[0]), (2, offers[1])))
    assert ok["value"] == {"outcome": "PUBLISHED", "generation": 1, "option_nos": [1, 2],
                           "reply_text": reply}, ok
    assert options_state(install, call) == (3, 1)
    row = must_ledger(install, call, tc)
    assert (row["state"], row["reply_text"], row["claim_token"]) == ("DONE", reply, None), row
    # the stale token on the DONE row: fenced with the stored reply, nothing changed
    after = publication_snapshot(install, call, tc)
    late = w.gw(install, "publish_offers", {**w.tool_key(call, tc), "claim_token": token_a,
                                            "offers": offers})
    assert late == {"outcome": "success",
                    "value": {"outcome": "VBC_FENCED", "reply_text": reply}}, late
    assert publication_snapshot(install, call, tc) == after


def test_vbc_t3f_translator_stale_publication_fenced(install: Any, sim: Any,
                                                    clock: v.FakeClock) -> None:
    """T3f (Translator). List 1 is published (tc-avail-0: options 1-3, (4, 1)). Worker A's
    availability tc-avail-1 is held at `after_effect` (VB1 minted) past the lease; worker B's
    redelivery takes the row over (non-book rule: RECOVERED, CALLBACK_TEXT). A is released: its
    `m05_vbc_publish_offers` carries the stale token and is fenced; A answers the row's stored
    reply (CALLBACK_TEXT, rule 6/7); the option rows, (4, 1) and B's full ledger row are exactly
    B's snapshot (no generation 2, no options 4-6). Kills: stale-token publish not fenced; a fenced
    publish that still writes counters. SCAFFOLDING at red."""
    async def scenario() -> None:
        call = new_call()
        w0 = worker(install, sim, clock, name="w0")
        sid = await verified(w0, call)
        await call_tool(w0, call, "tc-avail-0", "availability", VT1)
        assert_mapping(install, call, sid, generation=1, numbers=[1, 2, 3], slots=LIST_A)
        assert options_state(install, call) == (4, 1)
        pa = w.VbcPauses()
        pa.hold("after_effect")
        wa = worker(install, sim, clock, name="wa", pause=pa)
        task_a = asyncio.create_task(call_tool(wa, call, "tc-avail-1", "availability", VT1))
        try:
            await reach(pa, "after_effect", task_a)
            token_a = must_ledger(install, call, "tc-avail-1")["claim_token"]
            assert token_a is not None
            clock.advance(seconds=LEASE_S + 1)
            wb = worker(install, sim, clock, name="wb")
            out_b = await call_tool(wb, call, "tc-avail-1", "availability", VT1)
            assert out_b == CALLBACK_TEXT, out_b
            snap_b = publication_snapshot(install, call, "tc-avail-1")
            assert snap_b[1] == (4, 1) and snap_b[2][0] == "RECOVERED", snap_b
        finally:
            pa.release_all()
        out_a = (await v.settle(task_a))[0]
        assert out_a == CALLBACK_TEXT, out_a
        assert PUBLISH in wa.vbc_gws.calls and FINISH not in wa.vbc_gws.calls, wa.vbc_gws.calls
        assert publication_snapshot(install, call, "tc-avail-1") == snap_b
        assert [c["generation"] for c in choices(install, call)] == [1, 1, 1]

    asyncio.run(scenario())


# --- T3g: lost acknowledgement after a COMMITTED publication (Codex F2, fbf41a4 review) ----------

RECOVERY_GWS: Final = ("m05_vbc_recovered", "m05_vbc_recovery_attempt")
CLAIM: Final = "m05_vbc_claim"


@pytest.mark.parametrize("redelivery", ["immediate", "after_lease"])
def test_vbc_t3g_lost_ack_after_committed_publication_replays_stored_reply(
        install: Any, sim: Any, clock: v.FakeClock, redelivery: str) -> None:
    """T3g. The AMBIGUOUS case of rule 7 (b): `m05_vbc_publish_offers` COMMITS in full, then its
    acknowledgement is lost (`vbc_support.LostAckGateways(mode="after")` raises ConnectionError
    after the real call returned PUBLISHED). T3d is the opposite control, the KNOWN abort (a):
    same request, same Translator path, the only difference is whether the publication
    committed. Pinned outcome:
    - the request answers HOLDING_TEXT exactly (no re-read: answering the published reply in
      that request is a mutant); the wrapper shows ONE real publish that returned PUBLISHED
      (generation 1, options [1, 2, 3]); after it the Translator made NO further vbc call (no
      finish, reset, republish, re-claim, recovery) and VB1 saw exactly one mint (no handoff);
    - in fresh sessions everything of the publication is committed and coherent: options 1-3
      with the minted offers' fields and display_text, (next_option_no, offer_generation) = (4,
      1), ledger DONE with reply_text == the wrapper-captured reply (== the pinned option text),
      token NULL; no VB1 handoff reason or item;
    - a redelivery of the SAME tool call (a fresh Translator without the wrapper; `immediate`,
      or `after_lease` = the FakeClock past LEASE_S, so lease state cannot matter for a DONE row)
      answers exactly the stored reply with no VB1 effect (no mint), no search, no publish /
      finish / recovery call; options, counters and the full ledger row are byte-identical to
      the snapshot after the first request; still no handoff.
    Kills: lost ack treated as an abort (reset to CLAIMED / delete options), republish in the
    same request, forced handoff / RECOVERY_PENDING, answering the published reply without a
    re-read rule, a DONE redelivery that re-mints / republishes / bumps the generation.
    SCAFFOLDING at red (the first Translator call raises NotImplementedError)."""
    async def scenario() -> None:
        call, tc = new_call(), "tc-avail"
        sid = await verified(worker(install, sim, clock, name="w0"), call)
        assert options_state(install, call) == (1, 0)
        seam: list[w.LostAckGateways] = []

        def lost_ack(inner: w.VbcGateways) -> w.LostAckGateways:
            seam.append(w.LostAckGateways(inner, name="publish_offers", mode="after"))
            return seam[0]

        wa = worker(install, sim, clock, name="wa", wrap_vbc=lost_ack)
        out = await call_tool(wa, call, tc, "availability", VT1)
        assert out == HOLDING_TEXT, out
        [lost] = seam[0].lost
        gateway, command, value = lost
        assert gateway == PUBLISH and command["tool_call_id"] == tc, lost
        assert value["outcome"] == "PUBLISHED", value
        assert (value["generation"], value["option_nos"]) == (1, [1, 2, 3]), value
        published = value["reply_text"]
        assert isinstance(published, str) and published != HOLDING_TEXT, value
        calls = wa.vbc_gws.calls
        assert calls.count(PUBLISH) == 1 and FINISH not in calls, calls
        assert calls[calls.index(PUBLISH) + 1:] == [], f"a call after the lost ack: {calls}"
        assert calls.count(CLAIM) == 1, calls
        assert not set(RECOVERY_GWS) & set(calls), calls
        assert wa.effects() == [MINT], wa.effects()
        assert wa.lookups() == 1                         # VB1 offers' LOOKUP before the mint
        # fresh sessions: the publication is committed in full and coherent
        rows = assert_mapping(install, call, sid, generation=1, numbers=[1, 2, 3], slots=LIST_A)
        assert options_state(install, call) == (4, 1)
        assert published == expected_options(rows), published
        stored = w.q(install, "SELECT option_no, display_text FROM {schema}.m05_vbc_offer_choices"
                     " WHERE org_id = %s AND call_id = %s ORDER BY option_no", (ORG, call))
        assert " ".join(f"Option {n}: {d}." for n, d in stored) == published, stored
        row = must_ledger(install, call, tc)
        assert (row["state"], row["reply_text"], row["resolved_payload"], row["claim_token"]) \
            == ("DONE", published, None, None), row
        s = v.session_row(install, sid)
        assert s["handoff_reasons"] in (None, []), s
        assert v.items(install, sid) == set()
        snap = publication_snapshot(install, call, tc)
        offers, searches = minted(install, sid), sim.calls["search_open_slots"]
        # redelivery of the SAME tool call follows the ledger: DONE -> exact replay
        if redelivery == "after_lease":
            clock.advance(seconds=LEASE_S + 1)
        wb = worker(install, sim, clock, name="wb")
        again = await call_tool(wb, call, tc, "availability", VT1)
        assert again == published, again
        assert wb.effects() == [], wb.effects()
        assert wb.lookups() == 0 and wb.vb1_gws.commands == []   # a replay never invokes VB1
        assert minted(install, sid) == offers and sim.calls["search_open_slots"] == searches
        assert PUBLISH not in wb.vbc_gws.calls and FINISH not in wb.vbc_gws.calls, \
            wb.vbc_gws.calls
        assert not set(RECOVERY_GWS) & set(wb.vbc_gws.calls), wb.vbc_gws.calls
        assert publication_snapshot(install, call, tc) == snap
        s = v.session_row(install, sid)
        assert s["handoff_reasons"] in (None, []), s
        assert v.items(install, sid) == set()

    asyncio.run(scenario())


# --- T4 ------------------------------------------------------------------------------------------


def test_vbc_t4_several_tool_calls_in_order_failure_does_not_skip(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """T4. SCAFFOLDING at red (Translator.handle raises NotImplementedError)."""
    async def scenario() -> None:
        call = new_call()
        sid = await verified(worker(install, sim, clock, name="w0"), call)
        wk = worker(install, sim, clock, name="w4")
        wk.vb1_gws.plan[MINT] = "before"                 # the first mint is lost before commit
        entries: list[tuple[str, str, dict[str, Any]]] = [
            ("tc-a", "availability", VT1),
            ("tc-b", "availability", VT1),
            ("tc-x", "book", {"option": 1, "slot_ref": "SLOT-NY-0001"}),
            ("tc-c", "book", {"option": 2}),
        ]
        reply = await w.handle(wk.t, w.tool_calls(call, entries))
        assert [(e.get("toolCallId"), e.get("name")) for e in reply["results"]] == [
            (tc, name) for tc, name, _a in entries], reply
        out = {tc: w.result(reply, tc, name) for tc, name, _a in entries}
        # tc-a: VB1 returned its unavailable reply; nothing published
        assert out["tc-a"] == vb_text.temporarily_unavailable_text()
        row = must_ledger(install, call, "tc-a")
        assert (row["state"], row["reply_text"]) == ("DONE", out["tc-a"]), row
        # tc-b: the next entry ran: options 1-3, generation 1
        rows = assert_mapping(install, call, sid, generation=1, numbers=[1, 2, 3], slots=LIST_A)
        assert out["tc-b"] == expected_options(rows)
        assert options_state(install, call) == (4, 1)
        # tc-x: refused without reaching VB1; tc-c still ran
        assert "SLOT-NY-0001" not in out["tc-x"] and out["tc-x"] != out["tc-c"]
        assert len(wk.b1_commands()) == 1
        assert_booked_option(install, sim, call, sid, "tc-c", 2, out["tc-c"], slots_a(sim))
        assert wk.effects() == [MINT, MINT, B1], wk.effects()   # list order
        assert wk.lookups() == 3          # one LOOKUP before each of the two mints and the B1
        assert wk.vb1_gws.calls.count(MINT + ":lost-before") == 1
        # the whole request redelivered: every result replays, no VB1 effect
        wr = worker(install, sim, clock, name="w4r")
        again = await w.handle(wr.t, w.tool_calls(call, entries))
        assert again == reply
        assert wr.effects() == [] and n_ops(install) == 1 and sim.calls["book"] == 1
        assert wr.lookups() == 0 and wr.vb1_gws.commands == []   # a replay never invokes VB1
        assert options_state(install, call) == (4, 1)

    asyncio.run(scenario())


# --- T5 ------------------------------------------------------------------------------------------


def test_vbc_t5_request_budget_unstarted_entries_get_budget_text_no_row(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """T5. SCAFFOLDING at red (Translator.handle raises NotImplementedError)."""
    async def scenario() -> None:
        call = new_call()
        sid = await verified(worker(install, sim, clock, name="w0"), call)
        pa = w.VbcPauses()
        pa.hold("after_effect")
        wa = worker(install, sim, clock, name="wa", pause=pa)
        wb = worker(install, sim, clock, name="wb")
        entries: list[tuple[str, str, dict[str, Any]]] = [
            ("tc-1", "availability", VT1), ("tc-2", "book", {"option": 1}),
            ("tc-3", "availability", VT1)]
        task_a = asyncio.create_task(call_tool(wa, call, "tc-1", "availability", VT1))
        tasks: list[asyncio.Task[Any]] = [task_a]
        try:
            await reach(pa, "after_effect", task_a)
            row = must_ledger(install, call, "tc-1")
            assert row["state"] == "CLAIMED", row
            token_a, searches = row["claim_token"], sim.calls["search_open_slots"]
            task_b = asyncio.create_task(w.handle(wb.t, w.tool_calls(call, entries)))
            tasks.append(task_b)
            # B WAITs on A's live claim: it re-calls claim and does not finish
            await until(lambda: wb.vbc_gws.calls.count("m05_vbc_claim") >= 2, task_b,
                        what="B re-polling the claim of tc-1")
            assert not task_b.done()
            assert ledger(install, call, "tc-2") is None and ledger(install, call, "tc-3") is None
            clock.advance(seconds=BUDGET_S + 1)          # the injected clock passes the budget
            reply_b = await asyncio.wait_for(task_b, 10)  # never 15 s of real time
            assert [e.get("toolCallId") for e in reply_b["results"]] == ["tc-1", "tc-2", "tc-3"]
            assert w.result(reply_b, "tc-1", "availability") == HOLDING_TEXT
            assert w.result(reply_b, "tc-2", "book") == BUDGET_TEXT
            assert w.result(reply_b, "tc-3", "availability") == BUDGET_TEXT
            assert ledger(install, call, "tc-2") is None and ledger(install, call, "tc-3") is None
            row = must_ledger(install, call, "tc-1")
            assert (row["state"], row["claim_token"], row["reply_text"]) == (
                "CLAIMED", token_a, None), row
            assert wb.effects() == [] and sim.calls["search_open_slots"] == searches
            assert wb.lookups() == 0 and wb.vb1_gws.commands == []   # WAIT / budget: no VB1
            assert n_ops(install) == 0 and options_state(install, call) == (1, 0)
        finally:
            pa.release_all()
        a_out = (await v.settle(*tasks))[0]
        assert isinstance(a_out, str), a_out
        rows = assert_mapping(install, call, sid, generation=1, numbers=[1, 2, 3], slots=LIST_A)
        assert a_out == expected_options(rows)
        assert must_ledger(install, call, "tc-1")["reply_text"] == a_out
        # the re-ask: tc-1 replays, tc-2 and tc-3 execute once each
        wc = worker(install, sim, clock, name="wc")
        reply_c = await w.handle(wc.t, w.tool_calls(call, entries))
        assert w.result(reply_c, "tc-1", "availability") == a_out
        assert_booked_option(install, sim, call, sid, "tc-2", 1,
                             w.result(reply_c, "tc-2", "book"), slots_a(sim))
        rows_2 = assert_mapping(install, call, sid, generation=2, numbers=[4, 5],
                                slots=LIST_A - {choice(install, call, 1)["fields"]["slot_ref"]})
        assert w.result(reply_c, "tc-3", "availability") == expected_options(rows_2)
        assert wc.effects() == [B1, MINT], wc.effects()
        assert wc.lookups() == 2                 # one LOOKUP before the B1 and before the mint
        state, offers = options_state(install, call), minted(install, sid)
        # a second re-ask is pure replay
        wd = worker(install, sim, clock, name="wd")
        reply_d = await w.handle(wd.t, w.tool_calls(call, entries))
        assert reply_d == reply_c
        assert wd.effects() == [] and n_ops(install) == 1 and sim.calls["book"] == 1
        assert wd.lookups() == 0 and wd.vb1_gws.commands == []   # a replay never invokes VB1
        assert options_state(install, call) == state and minted(install, sid) == offers

    asyncio.run(scenario())


# --- T6 ------------------------------------------------------------------------------------------

PROVIDER_ONLY: Final = {"providers": {"PR-1": v.PROVIDER_DISPLAY}, "locations": {}}
EMPTY_MAP: Final = {"providers": {}, "locations": {}}


@pytest.mark.parametrize("display", [w.DISPLAY_MAP, PROVIDER_ONLY, EMPTY_MAP],
                         ids=["full", "provider_only", "empty"])
def test_vbc_t6_option_text_uses_display_map_never_ids(install: Any, sim: Any,
                                                       clock: v.FakeClock,
                                                       display: dict[str, Any]) -> None:
    """T6. SCAFFOLDING at red (Translator.handle raises NotImplementedError)."""
    async def scenario() -> None:
        wk, call = worker(install, sim, clock, display_map=display), new_call()
        sid = await verified(wk, call)
        text = await call_tool(wk, call, "tc-avail", "availability", VT1)
        rows = assert_mapping(install, call, sid, generation=1, numbers=[1, 2, 3], slots=LIST_A)
        assert text == expected_options(rows, display), text
        lines = text.split("Option ")[1:]
        assert len(lines) == 3, text
        for line in lines:
            if display["providers"]:
                assert f"with {v.PROVIDER_DISPLAY} " in line, line
            else:
                assert f" {GENERIC_WITH} " in line, line
            if display["locations"]:
                assert line.rstrip().endswith(f"at {v.LOCATION_DISPLAY}."), line
            else:
                assert line.rstrip().endswith(f"{GENERIC_AT}."), line
        assert_not_exposed(install, call, text, sid)
        assert must_ledger(install, call, "tc-avail")["reply_text"] == text

    asyncio.run(scenario())


# --- T7 (v1r23, Codex 57805b99 F2 / ALIGN 571a1558): empty availability ---------------------------


def _clear_slots(sim: Any) -> dict[str, Slot]:
    """Remove every open slot of clinic A (VB1 then answers OFFERS with no offer: its genuine
    empty availability, `vb_booking.py` offers); returns them for `_restore_slots`."""
    clinic = sim.clinics[v.CLINIC_A]
    saved = dict(clinic.slots)
    clinic.slots.clear()
    return saved


def _restore_slots(sim: Any, saved: dict[str, Slot]) -> None:
    sim.clinics[v.CLINIC_A].slots.update(saved)


D14: Final = timedelta(days=14)
D_EARLIEST: Final = timedelta(days=EARLIEST_WINDOW_DAYS)


def track_searches(sim: Any, *, reverse: bool = False) -> list[timedelta]:
    """Record the window length of every later `search_open_slots` of the simulator instance
    (the window VB1 actually searched; `sim.calls` still counts). `reverse=True` makes the
    simulator list its slots latest first, so VB1's reply order is the reverse of time order
    (the tie / first-offer seam of T8a; VB1 mints and replies in the adapter's order)."""
    windows: list[timedelta] = []
    inner = sim.search_open_slots

    async def search(b: Any, visit: Any, window: Any) -> Any:
        windows.append(window.end_utc - window.start_utc)
        found = await inner(b, visit, window)
        return list(reversed(found)) if reverse and isinstance(found, list) else found

    setattr(sim, "search_open_slots", search)   # noqa: B010 - an instance attribute
    return windows


def test_vbc_t7a_initial_empty_availability_publishes_an_empty_generation(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """T7a (F2, initial empty). VERIFIED, clinic A has no open slot: availability answers
    NO_OFFERS_TEXT through exactly ONE publish_offers and no finish (the common publication
    path); (next_option_no, offer_generation) (1, 0) -> (1, 1); no option row; ledger DONE with
    NO_OFFERS_TEXT, no resolved_payload, token NULL; VB1 made no mint (effects [VERIFY, VERIFY],
    one more LOOKUP read, one slot search). A later book(1) is outside the (empty) current
    generation: LATEST_TEXT with no VB1 book call. Kills: no generation bump (M81), empty
    answered with the unavailable text / finished without publication (M83). Red:
    SCAFFOLDING."""
    async def scenario() -> None:
        wk, call = worker(install, sim, clock), new_call()
        sid = await verified(wk, call)
        _clear_slots(sim)
        windows = track_searches(sim)
        start = len(wk.vbc_gws.calls)
        out = await call_tool(wk, call, "tc-avail", "availability", VT1)
        assert out == NO_OFFERS_TEXT, out
        # v1r24 E1/E3: both searches empty: exactly two, the second with the extended window
        assert windows == [D14, D_EARLIEST], windows
        new = wk.vbc_gws.calls[start:]
        assert new.count(PUBLISH) == 1 and FINISH not in new, new
        assert options_state(install, call) == (1, 1)
        assert choices(install, call) == []
        row = must_ledger(install, call, "tc-avail")
        assert (row["state"], row["reply_text"], row["resolved_payload"], row["claim_token"]) \
            == ("DONE", NO_OFFERS_TEXT, None, None), row
        # totals: verified() made 2 LOOKUP reads; each VB1 offers invocation makes one more
        assert wk.effects() == [VERIFY, VERIFY] and wk.lookups() == 4, wk.effects()
        assert sim.calls["search_open_slots"] == 2 and minted(install, sid) == {}
        [pub] = [c for g, c in wk.vbc_gws.commands if g == PUBLISH]
        assert pub["offers"] == [] and "lead" not in pub, pub
        stale = await call_tool(wk, call, "tc-book", "book", {"option": 1})
        assert stale == LATEST_TEXT, stale
        assert wk.b1_commands() == [] and n_ops(install) == 0 and sim.calls["book"] == 0
        assert options_state(install, call) == (1, 1)

    asyncio.run(scenario())


def test_vbc_t7b_replacement_empty_then_delayed_old_selection_refused(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """T7b (F2, replacement empty). List A is published (options 1-3, (4, 1)); the slots go
    away; a second availability publishes an EMPTY generation: NO_OFFERS_TEXT, (4, 2) (the
    counter unchanged, the generation bumped), the generation-1 rows kept byte-equal as history,
    no generation-2 row. The delayed book(2) from list A is refused LATEST_TEXT with no VB1 book
    call (ledger DONE LATEST_TEXT, no payload, 0 operations). The slots return: a third
    availability publishes options 4-6 as generation 3, (7, 3); book(5) books its second slot.
    Kills M81 (no bump: the old book(2) would book). Red: SCAFFOLDING."""
    async def scenario() -> None:
        wk, call = worker(install, sim, clock), new_call()
        sid = await verified(wk, call)
        await call_tool(wk, call, "tc-avail-a", "availability", VT1)
        rows_a = assert_mapping(install, call, sid, generation=1, numbers=[1, 2, 3],
                                slots=LIST_A)
        assert options_state(install, call) == (4, 1)
        saved = _clear_slots(sim)
        windows = track_searches(sim)
        start = len(wk.vbc_gws.calls)
        out = await call_tool(wk, call, "tc-avail-empty", "availability", VT1)
        assert out == NO_OFFERS_TEXT, out
        assert windows == [D14, D_EARLIEST], windows
        new = wk.vbc_gws.calls[start:]
        assert new.count(PUBLISH) == 1 and FINISH not in new, new
        assert options_state(install, call) == (4, 2)
        assert choices(install, call) == rows_a                      # history, unchanged
        row = must_ledger(install, call, "tc-avail-empty")
        assert (row["state"], row["reply_text"], row["claim_token"]) == (
            "DONE", NO_OFFERS_TEXT, None), row
        stale = await call_tool(wk, call, "tc-book-old", "book", {"option": 2})
        assert stale == LATEST_TEXT, stale
        assert wk.b1_commands() == [] and n_ops(install) == 0 and sim.calls["book"] == 0
        row = must_ledger(install, call, "tc-book-old")
        assert (row["state"], row["reply_text"], row["resolved_payload"]) == (
            "DONE", LATEST_TEXT, None), row
        assert v.session_row(install, sid)["status"] == "VERIFIED"
        _restore_slots(sim, saved)
        text_c = await call_tool(wk, call, "tc-avail-c", "availability", VT1)
        rows_c = assert_mapping(install, call, sid, generation=3, numbers=[4, 5, 6],
                                slots=LIST_A)
        assert text_c == expected_options(rows_c) and text_c.startswith("Option 4: "), text_c
        # a non-empty FIRST reply makes no second call (v1r24 E1)
        assert windows == [D14, D_EARLIEST, D14], windows
        assert options_state(install, call) == (7, 3)
        booked_out = await call_tool(wk, call, "tc-book-new", "book", {"option": 5})
        assert_booked_option(install, sim, call, sid, "tc-book-new", 5, booked_out,
                             slots_a(sim))
        assert len(wk.b1_commands()) == 1

    asyncio.run(scenario())


def test_vbc_t7c_unavailable_publishes_nothing_prior_option_still_books(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """T7c (F2, unavailable control). List A is published ((4, 1)); the next availability's
    VB1 mint is lost before commit, so VB1 answers its TEMPORARILY_UNAVAILABLE text: finished by
    exactly one finish and NO publish_offers, generation and counter unchanged (4, 1), option
    rows unchanged, ledger DONE with VB1's text. A prior option (2, valid and unexpired: the
    FakeClock has not moved) still books its slot. A redelivery of the unavailable tool call
    replays its text with no VB1 call. Kills: unavailable publishing an empty generation (M82:
    (4, 2) and book(2) refused LATEST_TEXT). Red: SCAFFOLDING."""
    async def scenario() -> None:
        wk, call = worker(install, sim, clock), new_call()
        sid = await verified(wk, call)
        await call_tool(wk, call, "tc-avail-a", "availability", VT1)
        rows_a = assert_mapping(install, call, sid, generation=1, numbers=[1, 2, 3],
                                slots=LIST_A)
        wk.vb1_gws.plan[MINT] = "before"
        windows = track_searches(sim)
        start = len(wk.vbc_gws.calls)
        out = await call_tool(wk, call, "tc-unavail", "availability", VT1)
        assert out == vb_text.temporarily_unavailable_text(), out
        assert out != NO_OFFERS_TEXT
        assert windows == [D14], windows       # a non-OFFERS FIRST reply: no second call (E1)
        new = wk.vbc_gws.calls[start:]
        assert PUBLISH not in new and new.count(FINISH) == 1, new
        assert wk.vb1_gws.calls.count(MINT + ":lost-before") == 1
        assert options_state(install, call) == (4, 1)
        assert choices(install, call) == rows_a
        row = must_ledger(install, call, "tc-unavail")
        assert (row["state"], row["reply_text"], row["claim_token"]) == ("DONE", out, None), row
        booked_out = await call_tool(wk, call, "tc-book", "book", {"option": 2})
        assert_booked_option(install, sim, call, sid, "tc-book", 2, booked_out, slots_a(sim))
        wr = worker(install, sim, clock, name="wr")
        assert await call_tool(wr, call, "tc-unavail", "availability", VT1) == out
        assert wr.vb1_gws.commands == [] and wr.lookups() == 0
        assert PUBLISH not in wr.vbc_gws.calls and FINISH not in wr.vbc_gws.calls
        assert options_state(install, call) == (4, 1)

    asyncio.run(scenario())


def test_vbc_t7d_empty_generation_replays_exactly(install: Any, sim: Any,
                                                   clock: v.FakeClock) -> None:
    """T7d (F2, exact replay). After list A and an empty replacement ((4, 2), NO_OFFERS_TEXT), a
    redelivery of the empty availability on a fresh worker returns NO_OFFERS_TEXT exactly with
    no VB1 call (no command, no LOOKUP read, no slot search), no publish / finish, and the
    option rows, counters and full ledger row byte-identical. Red: SCAFFOLDING."""
    async def scenario() -> None:
        wk, call = worker(install, sim, clock), new_call()
        await verified(wk, call)
        await call_tool(wk, call, "tc-avail-a", "availability", VT1)
        _clear_slots(sim)
        windows = track_searches(sim)
        assert await call_tool(wk, call, "tc-avail-empty", "availability", VT1) == \
            NO_OFFERS_TEXT
        assert windows == [D14, D_EARLIEST], windows
        snap = publication_snapshot(install, call, "tc-avail-empty")
        assert snap[1] == (4, 2)
        searches = sim.calls["search_open_slots"]
        wb = worker(install, sim, clock, name="wb")
        again = await call_tool(wb, call, "tc-avail-empty", "availability", VT1)
        assert again == NO_OFFERS_TEXT, again
        assert wb.vb1_gws.commands == [] and wb.lookups() == 0
        assert sim.calls["search_open_slots"] == searches
        assert windows == [D14, D_EARLIEST], windows
        assert PUBLISH not in wb.vbc_gws.calls and FINISH not in wb.vbc_gws.calls, \
            wb.vbc_gws.calls
        assert publication_snapshot(install, call, "tc-avail-empty") == snap

    asyncio.run(scenario())


def _seed_claimed(inst: Any, call: str, tc: str, token: str) -> None:
    """An availability ledger row CLAIMED under `token` (owner DML, as T3f)."""
    out = w.as_role(inst, w.OWNER,
                    "INSERT INTO {schema}.m05_vbc_tool_calls (provider, org_id, call_id,"
                    " tool_call_id, clinic_id, digest, tool_name, state, claim_token,"
                    " lease_until, created_at, updated_at) VALUES ('vapi', %s, %s, %s, %s, %s,"
                    " 'availability', 'CLAIMED', %s::uuid,"
                    " %s::timestamptz + interval '30 seconds', %s, %s)",
                    (ORG, call, tc, v.CLINIC_A, w.request_digest("availability", VT1), token,
                     w.NOW, w.NOW, w.NOW))
    assert out["outcome"] == "success", out


def test_vbc_t7e_publish_gateway_empty_offers(install: Any) -> None:
    """T7e (F2, gateway). `m05_vbc_publish_offers` with `"offers": []`: a stale token RETURNS
    VBC_FENCED (reply null) and changes nothing; the current token returns PUBLISHED with the new
    generation, option_nos [] and reply NO_OFFERS_TEXT; (1, 0) -> (1, 1), no option row, ledger
    DONE NO_OFFERS_TEXT, token NULL. The stale token on the DONE empty row is fenced with the
    stored reply. A following non-empty publication on another CLAIMED row numbers from the
    UNCHANGED counter: options 1-2 as generation 2, (3, 2). SQL_SKELETON at red."""
    call, tc, tc2 = new_call(), "tc-avail-empty", "tc-avail-next"
    w.seed_binding(install, call)
    token_a, token_b, token_c = (str(uuid.uuid4()) for _ in range(3))
    _seed_claimed(install, call, tc, token_b)
    before = publication_snapshot(install, call, tc)
    assert before[0] == [] and before[1] == (1, 0)
    stale = w.gw(install, "publish_offers", {**w.tool_key(call, tc), "claim_token": token_a,
                                             "offers": []})
    assert stale == {"outcome": "success",
                     "value": {"outcome": "VBC_FENCED", "reply_text": None}}, stale
    assert publication_snapshot(install, call, tc) == before
    ok = w.gw(install, "publish_offers", {**w.tool_key(call, tc), "claim_token": token_b,
                                          "offers": []})
    assert ok == {"outcome": "success",
                  "value": {"outcome": "PUBLISHED", "generation": 1, "option_nos": [],
                            "reply_text": NO_OFFERS_TEXT}}, ok
    assert options_state(install, call) == (1, 1) and choices(install, call) == []
    row = must_ledger(install, call, tc)
    assert (row["state"], row["reply_text"], row["claim_token"]) == (
        "DONE", NO_OFFERS_TEXT, None), row
    after = publication_snapshot(install, call, tc)
    late = w.gw(install, "publish_offers", {**w.tool_key(call, tc), "claim_token": token_a,
                                            "offers": []})
    assert late == {"outcome": "success",
                    "value": {"outcome": "VBC_FENCED", "reply_text": NO_OFFERS_TEXT}}, late
    assert publication_snapshot(install, call, tc) == after
    _seed_claimed(install, call, tc2, token_c)
    offers = [_offer("SLOT-NY-0001", "2027-03-15T14:30:00Z", "2027-03-15T15:00:00Z"),
              _offer("SLOT-NY-0002", "2027-03-15T15:00:00Z", "2027-03-15T15:30:00Z")]
    nxt = w.gw(install, "publish_offers", {**w.tool_key(call, tc2), "claim_token": token_c,
                                           "offers": offers})
    assert nxt["outcome"] == "success", nxt
    assert (nxt["value"]["generation"], nxt["value"]["option_nos"]) == (2, [1, 2]), nxt
    assert options_state(install, call) == (3, 2)
    assert [(c["option_no"], c["generation"]) for c in choices(install, call)] == [
        (1, 2), (2, 2)]


def test_vbc_t7f_empty_publication_lost_ack_follows_the_common_rule(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """T7f (F2, same protected path). The EMPTY publication commits and its acknowledgement is
    lost (`LostAckGateways(mode="after")`, as T3g): the request answers HOLDING_TEXT and makes
    no further vbc call; the wrapper saw PUBLISHED (generation 1, option_nos [], NO_OFFERS_TEXT);
    in fresh sessions (1, 1), no option row, ledger DONE NO_OFFERS_TEXT; the redelivery replays
    NO_OFFERS_TEXT with no VB1 call. Kills an empty fast path that bypasses publish_offers (the
    seam never fires: NO_OFFERS_TEXT instead of HOLDING_TEXT). Red: SCAFFOLDING."""
    async def scenario() -> None:
        call, tc = new_call(), "tc-avail"
        await verified(worker(install, sim, clock, name="w0"), call)
        _clear_slots(sim)
        windows = track_searches(sim)
        seam: list[w.LostAckGateways] = []

        def lost_ack(inner: w.VbcGateways) -> w.LostAckGateways:
            seam.append(w.LostAckGateways(inner, name="publish_offers", mode="after"))
            return seam[0]

        wa = worker(install, sim, clock, name="wa", wrap_vbc=lost_ack)
        out = await call_tool(wa, call, tc, "availability", VT1)
        assert out == HOLDING_TEXT, out
        assert len(seam[0].lost) == 1, seam[0].lost
        gateway, command, value = seam[0].lost[0]
        assert gateway == PUBLISH and command["offers"] == [], seam[0].lost
        assert "lead" not in command, command
        assert windows == [D14, D_EARLIEST], windows
        assert wa.effects() == [] and wa.lookups() == 2      # two VB1 offers, no mint
        assert value == {"outcome": "PUBLISHED", "generation": 1, "option_nos": [],
                         "reply_text": NO_OFFERS_TEXT}, value
        calls = wa.vbc_gws.calls
        assert calls[calls.index(PUBLISH) + 1:] == [] and FINISH not in calls, calls
        assert options_state(install, call) == (1, 1) and choices(install, call) == []
        row = must_ledger(install, call, tc)
        assert (row["state"], row["reply_text"], row["claim_token"]) == (
            "DONE", NO_OFFERS_TEXT, None), row
        wb = worker(install, sim, clock, name="wb")
        assert await call_tool(wb, call, tc, "availability", VT1) == NO_OFFERS_TEXT
        assert wb.vb1_gws.commands == [] and wb.lookups() == 0
        assert windows == [D14, D_EARLIEST], windows          # the replay searched nothing

    asyncio.run(scenario())


# --- T8 (v1r24, C2-E1..E6, Codex ALIGN 6e6e9254): the earliest option after an empty search ------


def _slot(ref: str, dept: str, start: datetime) -> Slot:
    return Slot(ref, v.PRACTICE_A, start, start + timedelta(minutes=30), dept, "PR-1", "L-1",
                ("VVT-1",))


#: VB1's default window from the FakeClock start ends 2027-03-29 13:00Z; these are after it and
#: inside EARLIEST_WINDOW_DAYS, in their department's open hours
E30: Final = _slot("SLOT-NY-0201", "D-NY", datetime(2027, 4, 14, 14, 0, tzinfo=UTC))
E45: Final = _slot("SLOT-NY-0202", "D-NY", datetime(2027, 4, 29, 14, 0, tzinfo=UTC))
#: two offers at the SAME instant with different booking identities (department, slot, zone)
TIE_NY: Final = _slot("SLOT-NY-0301", "D-NY", datetime(2027, 4, 14, 17, 0, tzinfo=UTC))
TIE_AZ: Final = _slot("SLOT-AZ-0301", "D-AZ", datetime(2027, 4, 14, 17, 0, tzinfo=UTC))
#: +100 days: beyond EARLIEST_WINDOW_DAYS, never searched for, never minted
LATE: Final = _slot("SLOT-NY-0401", "D-NY", datetime(2027, 6, 23, 14, 0, tzinfo=UTC))


def _extended(sim: Any, *slots: Slot) -> dict[str, Slot]:
    """Clinic A keeps exactly `slots` (none within VB1's default 14 days)."""
    _clear_slots(sim)
    found = {s.slot_ref: s for s in slots}
    _restore_slots(sim, found)
    return found


def earliest_text(rows: list[dict[str, Any]]) -> str:
    """The pinned earliest reply (C2-E2) for the ONE mapping row of the earliest publication."""
    assert len(rows) == 1, rows
    return f"{NO_OFFERS_TEXT} {EARLIEST_LEAD_TEXT} {expected_options(rows)}"


def _instant(offer: dict[str, Any]) -> datetime:
    return datetime.strptime(str(offer["start_utc"]), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def assert_earliest(inst: Any, call_id: str, sid: str, log: list[OffersCall], *,
                    generation: int, number: int, expect: str) -> list[dict[str, Any]]:
    """The execution made exactly two VB1 offers calls (the first OFFERS with no offer over the
    default window, the second over EARLIEST_WINDOW_DAYS with offers) and published exactly ONE
    option: the second reply's minimum start_utc INSTANT, the first such offer in VB1's reply
    order on a tie (`expect` states that slot independently), with that offer's raw handle and
    seven book fields together; every other offer of that reply was minted by VB1 and has no
    mapping row at all."""
    assert [(c.window_days, c.kind) for c in log] == [
        (14, "OFFERS"), (EARLIEST_WINDOW_DAYS, "OFFERS")], log
    assert log[0].offers == [] and isinstance(log[1].offers, list) and log[1].offers, log
    listed = log[1].offers
    first = min(range(len(listed)), key=lambda i: (_instant(listed[i]), i))
    selected = listed[first]
    assert selected["slot_ref"] == expect, (selected, listed)
    rows = assert_mapping(inst, call_id, sid, generation=generation, numbers=[number],
                          slots=frozenset({expect}))
    assert rows[0]["handle"] == selected["handle"], "published another offer's handle"
    assert rows[0]["fields"] == {k: selected[k] for k in BOOK_FIELDS}, (rows, selected)
    offers = minted(inst, sid)
    mapped = {c["handle"] for c in choices(inst, call_id)}
    for other in listed[:first] + listed[first + 1:]:
        assert sha(other["handle"]) in offers, "VB1 did not mint an offer it listed"
        assert other["handle"] not in mapped, f"an unselected offer is mapped: {other}"
    return rows


T8A_CASES: Final = {
    # case: (clinic slots, simulator order reversed, VB1's listed order, the expected selection)
    "plus30_plus45_reversed": ((E30, E45, LATE), True, ["SLOT-NY-0202", "SLOT-NY-0201"],
                               "SLOT-NY-0201"),
    "tie_natural": ((TIE_NY, TIE_AZ, E45), False,
                    ["SLOT-AZ-0301", "SLOT-NY-0301", "SLOT-NY-0202"], "SLOT-AZ-0301"),
    "tie_reversed": ((TIE_NY, TIE_AZ, E45), True,
                     ["SLOT-NY-0202", "SLOT-NY-0301", "SLOT-AZ-0301"], "SLOT-NY-0301"),
}


@pytest.mark.parametrize("case", list(T8A_CASES))
def test_vbc_t8a_earliest_option_published_alone_and_books(install: Any, sim: Any,
                                                           clock: v.FakeClock,
                                                           case: str) -> None:
    """T8a (C2-E1/E2). VERIFIED; no slot within 14 days. The availability makes exactly two VB1
    offers calls (recorded: 14 days then EARLIEST_WINDOW_DAYS; the simulator searched exactly
    those two windows; no third), VB1 lists its offers in the case's order (`track_searches`
    reverse seam; asserted from the recorded reply) and exactly ONE option is published: the
    minimum start_utc instant, a tie resolved by VB1's reply order (both orders of the same tied
    pair select different slots), never the first listed offer as such, never the +100-day slot.
    One publish_offers with `lead` "earliest" and that one offer, no finish; reply = the pinned
    composition; (2, 1); ledger DONE; VB1 minted every listed offer, only the selected one is
    mapped; effects [VERIFY, VERIFY, MINT], LOOKUP total 4. book(1) books exactly that slot with
    its full payload. Kills M92 (14-day second window), M93 (all offers), M94 (first listed /
    last tied), M95 (lead text missing), M99 (finish instead of publish). Red: SCAFFOLDING."""
    slots, reverse, listed_order, expect = T8A_CASES[case]

    async def scenario() -> None:
        log: list[OffersCall] = []
        wk, call = worker(install, sim, clock, offers_log=log), new_call()
        sid = await verified(wk, call)
        ext = _extended(sim, *slots)
        windows = track_searches(sim, reverse=reverse)
        start = len(wk.vbc_gws.calls)
        out = await call_tool(wk, call, "tc-avail", "availability", VT1)
        assert windows == [D14, D_EARLIEST], windows
        assert len(log) == 2 and [o["slot_ref"] for o in log[1].offers or []] == listed_order, log
        rows = assert_earliest(install, call, sid, log, generation=1, number=1, expect=expect)
        assert out == earliest_text(rows), out
        assert out.startswith(f"{NO_OFFERS_TEXT} {EARLIEST_LEAD_TEXT} Option 1: "), out
        assert options_state(install, call) == (2, 1)
        new = wk.vbc_gws.calls[start:]
        assert new.count(PUBLISH) == 1 and FINISH not in new, new
        [pub] = [c for g, c in wk.vbc_gws.commands[start:] if g == PUBLISH]
        assert pub["lead"] == EARLIEST_LEAD and len(pub["offers"]) == 1, pub
        assert pub["offers"][0]["handle"] == rows[0]["handle"], pub
        row = must_ledger(install, call, "tc-avail")
        assert (row["state"], row["reply_text"], row["resolved_payload"], row["claim_token"]) \
            == ("DONE", out, None, None), row
        assert wk.effects() == [VERIFY, VERIFY, MINT] and wk.lookups() == 4, wk.effects()
        assert len(minted(install, sid)) == len(listed_order)
        assert_not_exposed(install, call, out, sid)
        booked_out = await call_tool(wk, call, "tc-book", "book", {"option": 1})
        assert_booked_option(install, sim, call, sid, "tc-book", 1, booked_out, ext)
        [b1] = wk.b1_commands()
        assert b1["handle_sha256"] == sha(rows[0]["handle"]), b1
        assert len(log) == 2                       # the book made no offers call

    asyncio.run(scenario())


@pytest.mark.parametrize("mode", ["before", "after"], ids=["mint_lost_before", "mint_lost_after"])
def test_vbc_t8b_second_search_fails_publishes_the_empty_generation(
        install: Any, sim: Any, clock: v.FakeClock, mode: str) -> None:
    """T8b (C2-E4). List A is published ((4, 1)). No slot within 14 days, two later slots; the
    SECOND search's VB1 mint is lost before commit (`before`: nothing minted) or committed with
    its reply lost (`after`: VB1 minted both, the Translator never saw a handle). VB1 answers
    non-OFFERS; the Translator publishes the EMPTY generation: NO_OFFERS_TEXT, one publish_offers
    without `lead` and with no offer, no finish, (4, 2), no generation-2 row, list A kept as
    history; no extended handle is mapped or spoken; the delayed book(2) of list A is
    LATEST_TEXT with no VB1 book call; a redelivery replays NO_OFFERS_TEXT with no VB1 call and
    no search, every row unchanged. Kills M98 (the unavailable text answered / finished, list A
    still bookable). Red: SCAFFOLDING."""
    async def scenario() -> None:
        log: list[OffersCall] = []
        wk, call = worker(install, sim, clock, offers_log=log), new_call()
        sid = await verified(wk, call)
        await call_tool(wk, call, "tc-avail-a", "availability", VT1)
        rows_a = assert_mapping(install, call, sid, generation=1, numbers=[1, 2, 3],
                                slots=LIST_A)
        assert options_state(install, call) == (4, 1)
        minted_a = minted(install, sid)
        _extended(sim, E30, E45)
        windows = track_searches(sim)
        log.clear()
        wk.vb1_gws.plan[MINT] = mode
        start = len(wk.vbc_gws.calls)
        out = await call_tool(wk, call, "tc-avail-e4", "availability", VT1)
        assert out == NO_OFFERS_TEXT, out
        assert windows == [D14, D_EARLIEST], windows
        assert len(log) == 2 and (log[0].window_days, log[0].kind) == (14, "OFFERS"), log
        assert log[0].offers == [] and log[1].window_days == EARLIEST_WINDOW_DAYS, log
        assert log[1].kind != "OFFERS" and log[1].offers is None, log
        assert wk.vb1_gws.calls.count(f"{MINT}:lost-{mode}") == 1
        new = wk.vbc_gws.calls[start:]
        assert new.count(PUBLISH) == 1 and FINISH not in new, new
        [pub] = [c for g, c in wk.vbc_gws.commands[start:] if g == PUBLISH]
        assert pub["offers"] == [] and "lead" not in pub, pub
        assert options_state(install, call) == (4, 2)
        assert choices(install, call) == rows_a                  # history, no generation 2
        row = must_ledger(install, call, "tc-avail-e4")
        assert (row["state"], row["reply_text"], row["resolved_payload"], row["claim_token"]) \
            == ("DONE", NO_OFFERS_TEXT, None, None), row
        extended = {h: o for h, o in minted(install, sid).items() if h not in minted_a}
        assert {o["slot_ref"] for o in extended.values()} == (
            set() if mode == "before" else {"SLOT-NY-0201", "SLOT-NY-0202"}), extended
        assert not {sha(c["handle"]) for c in choices(install, call)} & set(extended)
        assert_not_exposed(install, call, out, sid)
        snap = publication_snapshot(install, call, "tc-avail-e4")
        stale = await call_tool(wk, call, "tc-book-old", "book", {"option": 2})
        assert stale == LATEST_TEXT, stale
        assert wk.b1_commands() == [] and n_ops(install) == 0 and sim.calls["book"] == 0
        wr = worker(install, sim, clock, name="wr", offers_log=log)
        again = await call_tool(wr, call, "tc-avail-e4", "availability", VT1)
        assert again == NO_OFFERS_TEXT, again
        assert wr.vb1_gws.commands == [] and wr.lookups() == 0 and len(log) == 2
        assert windows == [D14, D_EARLIEST], windows
        assert PUBLISH not in wr.vbc_gws.calls and FINISH not in wr.vbc_gws.calls
        assert publication_snapshot(install, call, "tc-avail-e4") == snap

    asyncio.run(scenario())


def test_vbc_t8c_earliest_after_a_list_numbers_on_old_list_refused_replays_and_books(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """T8c (C2-E2, E3 inheritance). List A is published (options 1-3, (4, 1)); then no slot
    within 14 days: the earliest option is option 4 of generation 2, (5, 2), list A kept as
    history; the delayed book(2) of list A is LATEST_TEXT with no VB1 book call; a redelivery of
    the earliest availability replays its reply exactly with no VB1 call and no search, every
    row unchanged; book(4) books the earliest slot. Red: SCAFFOLDING."""
    async def scenario() -> None:
        log: list[OffersCall] = []
        wk, call = worker(install, sim, clock, offers_log=log), new_call()
        sid = await verified(wk, call)
        await call_tool(wk, call, "tc-avail-a", "availability", VT1)
        rows_a = assert_mapping(install, call, sid, generation=1, numbers=[1, 2, 3],
                                slots=LIST_A)
        ext = _extended(sim, E30, E45)
        windows = track_searches(sim, reverse=True)
        log.clear()
        out = await call_tool(wk, call, "tc-avail-e", "availability", VT1)
        assert windows == [D14, D_EARLIEST], windows
        rows = assert_earliest(install, call, sid, log, generation=2, number=4,
                               expect="SLOT-NY-0201")
        assert out == earliest_text(rows) and " Option 4: " in out, out
        assert options_state(install, call) == (5, 2)
        assert choices(install, call) == rows_a + rows
        stale = await call_tool(wk, call, "tc-book-old", "book", {"option": 2})
        assert stale == LATEST_TEXT, stale
        assert wk.b1_commands() == [] and n_ops(install) == 0
        snap = publication_snapshot(install, call, "tc-avail-e")
        wr = worker(install, sim, clock, name="wr", offers_log=log)
        again = await call_tool(wr, call, "tc-avail-e", "availability", VT1)
        assert again == out, again
        assert wr.vb1_gws.commands == [] and wr.lookups() == 0 and len(log) == 2
        assert windows == [D14, D_EARLIEST], windows
        assert PUBLISH not in wr.vbc_gws.calls and FINISH not in wr.vbc_gws.calls
        assert publication_snapshot(install, call, "tc-avail-e") == snap
        booked_out = await call_tool(wk, call, "tc-book-new", "book", {"option": 4})
        assert_booked_option(install, sim, call, sid, "tc-book-new", 4, booked_out, ext)

    asyncio.run(scenario())


T8D_ONE: Final = [_offer("SLOT-NY-0201", "2027-04-14T14:00:00Z", "2027-04-14T14:30:00Z")]
T8D_TWO: Final = [*T8D_ONE, _offer("SLOT-NY-0202", "2027-04-29T14:00:00Z",
                                   "2027-04-29T14:30:00Z")]
T8D_MALFORMED: Final = {
    "earliest_zero_offers": (EARLIEST_LEAD, []),
    "earliest_two_offers": (EARLIEST_LEAD, T8D_TWO),
    "unknown_string": ("latest", T8D_ONE),
    "wrong_case": ("EARLIEST", T8D_ONE),
    "empty_string": ("", T8D_ONE),
    "json_null": (None, T8D_ONE),
    "number": (1, T8D_ONE),
    "boolean": (True, T8D_ONE),
    "list": ([EARLIEST_LEAD], T8D_ONE),
    "object": ({"lead": EARLIEST_LEAD}, T8D_ONE),
}
MALFORMED: Final = {"outcome": "error", "sqlstate": "P0001", "message": "VBC_COMMAND_MALFORMED"}


def _t8d_reply() -> str:
    return f"{NO_OFFERS_TEXT} {EARLIEST_LEAD_TEXT} Option 1: {T8D_ONE[0]['display_text']}."


@pytest.mark.parametrize("label", list(T8D_MALFORMED))
def test_vbc_t8d_publish_gateway_malformed_lead_refused(install: Any, label: str) -> None:
    """T8d (C2-E5, refusals). On a CLAIMED availability row with the CURRENT token, a `lead` that
    is not exactly "earliest" with exactly one offer raises P0001 VBC_COMMAND_MALFORMED and
    changes nothing (option rows, (1, 0) and the full ledger row equal the snapshot); the same row
    then publishes the valid earliest command (the refusal did not consume it). Kills M97.
    SQL_SKELETON at red."""
    lead, offers = T8D_MALFORMED[label]
    call, tc, token = new_call(), "tc-avail-earliest", str(uuid.uuid4())
    w.seed_binding(install, call)
    _seed_claimed(install, call, tc, token)
    before = publication_snapshot(install, call, tc)
    assert before[0] == [] and before[1] == (1, 0)
    out = w.gw(install, "publish_offers", {**w.tool_key(call, tc), "claim_token": token,
                                           "offers": offers, "lead": lead})
    assert out == MALFORMED, (label, out)
    assert publication_snapshot(install, call, tc) == before, label
    ok = w.gw(install, "publish_offers", {**w.tool_key(call, tc), "claim_token": token,
                                          "offers": T8D_ONE, "lead": EARLIEST_LEAD})
    assert ok == {"outcome": "success",
                  "value": {"outcome": "PUBLISHED", "generation": 1, "option_nos": [1],
                            "reply_text": _t8d_reply()}}, ok


def test_vbc_t8d_publish_gateway_earliest_publishes_one_and_fences(install: Any) -> None:
    """T8d (C2-E5, success and fence). A stale token with a valid earliest command RETURNS
    VBC_FENCED (reply null) and changes nothing; the current token publishes exactly one option
    (generation 1, option_nos [1], the composed reply NO_OFFERS_TEXT + " " + EARLIEST_LEAD_TEXT
    + " Option 1: <display_text>."), (2, 1), one option row with the given handle and fields,
    ledger DONE with that reply, token NULL; the stale token on the DONE row is fenced with the
    stored reply and changes nothing. SQL_SKELETON at red."""
    call, tc = new_call(), "tc-avail-earliest"
    w.seed_binding(install, call)
    token_a, token_b = str(uuid.uuid4()), str(uuid.uuid4())
    _seed_claimed(install, call, tc, token_b)
    before = publication_snapshot(install, call, tc)
    command = {**w.tool_key(call, tc), "offers": T8D_ONE, "lead": EARLIEST_LEAD}
    stale = w.gw(install, "publish_offers", {**command, "claim_token": token_a})
    assert stale == {"outcome": "success",
                     "value": {"outcome": "VBC_FENCED", "reply_text": None}}, stale
    assert publication_snapshot(install, call, tc) == before
    ok = w.gw(install, "publish_offers", {**command, "claim_token": token_b})
    reply = _t8d_reply()
    assert ok == {"outcome": "success",
                  "value": {"outcome": "PUBLISHED", "generation": 1, "option_nos": [1],
                            "reply_text": reply}}, ok
    assert options_state(install, call) == (2, 1)
    assert [(c["option_no"], c["generation"], c["handle"], c["fields"])
            for c in choices(install, call)] == [
        (1, 1, T8D_ONE[0]["handle"], T8D_ONE[0]["fields"])]
    row = must_ledger(install, call, tc)
    assert (row["state"], row["reply_text"], row["claim_token"]) == ("DONE", reply, None), row
    after = publication_snapshot(install, call, tc)
    late = w.gw(install, "publish_offers", {**command, "claim_token": token_a})
    assert late == {"outcome": "success",
                    "value": {"outcome": "VBC_FENCED", "reply_text": reply}}, late
    assert publication_snapshot(install, call, tc) == after


async def _converges_as_t3c(inst: Any, sim: Any, clock: v.FakeClock, call: str, sid: str,
                            log: list[OffersCall], windows: list[timedelta]) -> None:
    """After the lease the redelivery follows the non-book rule (RECOVERY_PENDING, VB1
    handoff(staff_request), RECOVERED with CALLBACK_TEXT): neither search is re-executed (no
    VB1 offers call, no simulator search, no mint), nothing is published; book(1) is then
    LATEST_TEXT with no VB1 book call."""
    calls_before, windows_before, offers = len(log), list(windows), minted(inst, sid)
    clock.advance(seconds=LEASE_S + 1)
    wb = worker(inst, sim, clock, name="wb", offers_log=log)
    out = await call_tool(wb, call, "tc-avail", "availability", VT1)
    assert out == CALLBACK_TEXT, out
    assert len(log) == calls_before and windows == windows_before, (log, windows)
    assert MINT not in wb.effects() and H1 in wb.effects(), wb.effects()
    assert PUBLISH not in wb.vbc_gws.calls, wb.vbc_gws.calls
    assert minted(inst, sid) == offers
    assert choices(inst, call) == [] and options_state(inst, call) == (1, 0)
    row = must_ledger(inst, call, "tc-avail")
    assert (row["state"], row["reply_text"], row["claim_token"]) == (
        "RECOVERED", CALLBACK_TEXT, None), row
    s = v.session_row(inst, sid)
    assert (s["handoff_reasons"], s["handoff_done"]) == ([REASON], [REASON]), s
    stale = await call_tool(wb, call, "tc-book", "book", {"option": 1})
    assert stale == LATEST_TEXT, stale
    assert wb.b1_commands() == [] and n_ops(inst) == 0


def test_vbc_t8e_death_between_searches_leaves_claimed_and_recovers_without_search(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """T8e (C2-E6, Codex: the boundary between the first empty reply and the second call). The
    worker dies at `between_searches`: exactly ONE VB1 offers call was made (OFFERS, no offer,
    14 days; one simulator search, no mint, one LOOKUP read), `after_effect` was never reached,
    nothing is published ((1, 0), no option row), no publish / finish was attempted, the ledger
    row is CLAIMED with its token and no reply. The redelivery after the lease converges as T3c
    without either search. Red: SCAFFOLDING."""
    async def scenario() -> None:
        call, log = new_call(), []
        sid = await verified(worker(install, sim, clock, name="w0"), call)
        _extended(sim, E30, E45)
        windows = track_searches(sim)
        dying = w.VbcPauses()
        dying.kill("between_searches")
        wa = worker(install, sim, clock, name="wa", pause=dying, offers_log=log)
        with pytest.raises(v.WorkerKilled):
            await call_tool(wa, call, "tc-avail", "availability", VT1)
        assert "between_searches" in dying.seen and "after_effect" not in dying.seen, dying.seen
        assert [(c.window_days, c.kind, c.offers) for c in log] == [(14, "OFFERS", [])], log
        assert windows == [D14], windows
        assert wa.effects() == [] and wa.lookups() == 1, wa.effects()
        assert PUBLISH not in wa.vbc_gws.calls and FINISH not in wa.vbc_gws.calls
        assert minted(install, sid) == {}
        assert choices(install, call) == [] and options_state(install, call) == (1, 0)
        row = must_ledger(install, call, "tc-avail")
        assert (row["state"], row["reply_text"]) == ("CLAIMED", None), row
        assert row["claim_token"] is not None
        await _converges_as_t3c(install, sim, clock, call, sid, log, windows)

    asyncio.run(scenario())


def test_vbc_t8f_death_after_second_search_leaves_claimed_and_recovers_without_search(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """T8f (C2-E6). The worker dies at `after_effect`, which comes after the SECOND search
    (`between_searches` was passed first): two VB1 offers calls, VB1 minted both extended offers,
    nothing is published, no publish / finish attempted, ledger CLAIMED with no reply. The
    redelivery after the lease converges as T3c without either search and without a mint. Kills
    an `after_effect` placed after the first search. Red: SCAFFOLDING."""
    async def scenario() -> None:
        call, log = new_call(), []
        sid = await verified(worker(install, sim, clock, name="w0"), call)
        _extended(sim, E30, E45)
        windows = track_searches(sim)
        dying = w.VbcPauses()
        dying.kill("after_effect")
        wa = worker(install, sim, clock, name="wa", pause=dying, offers_log=log)
        with pytest.raises(v.WorkerKilled):
            await call_tool(wa, call, "tc-avail", "availability", VT1)
        assert dying.seen[-2:] == ["between_searches", "after_effect"], dying.seen
        assert [(c.window_days, c.kind) for c in log] == [
            (14, "OFFERS"), (EARLIEST_WINDOW_DAYS, "OFFERS")], log
        assert windows == [D14, D_EARLIEST], windows
        assert wa.effects() == [MINT] and wa.lookups() == 2, wa.effects()
        assert PUBLISH not in wa.vbc_gws.calls and FINISH not in wa.vbc_gws.calls
        assert {o["slot_ref"] for o in minted(install, sid).values()} == {
            "SLOT-NY-0201", "SLOT-NY-0202"}
        assert choices(install, call) == [] and options_state(install, call) == (1, 0)
        row = must_ledger(install, call, "tc-avail")
        assert (row["state"], row["reply_text"]) == ("CLAIMED", None), row
        await _converges_as_t3c(install, sim, clock, call, sid, log, windows)

    asyncio.run(scenario())


def test_vbc_t8g_earliest_publication_lost_ack_follows_the_common_rule(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """T8g (C2-E2 under rule 7 (b), as T3g / T7f). The earliest publication commits and its
    acknowledgement is lost: HOLDING_TEXT, the wrapper saw one PUBLISHED (generation 1,
    option_nos [1], the composed reply) for a command with `lead` "earliest" and one offer, no
    further vbc call, one claim, no recovery; in fresh sessions (2, 1), the one earliest row,
    ledger DONE with the captured reply; the redelivery replays it exactly with no VB1 call and
    no search, every row unchanged. Red: SCAFFOLDING."""
    async def scenario() -> None:
        call, tc, log = new_call(), "tc-avail", []
        sid = await verified(worker(install, sim, clock, name="w0"), call)
        _extended(sim, E30, E45)
        windows = track_searches(sim)
        seam: list[w.LostAckGateways] = []

        def lost_ack(inner: w.VbcGateways) -> w.LostAckGateways:
            seam.append(w.LostAckGateways(inner, name="publish_offers", mode="after"))
            return seam[0]

        wa = worker(install, sim, clock, name="wa", wrap_vbc=lost_ack, offers_log=log)
        out = await call_tool(wa, call, tc, "availability", VT1)
        assert out == HOLDING_TEXT, out
        [(gateway, command, value)] = seam[0].lost
        assert gateway == PUBLISH and command["lead"] == EARLIEST_LEAD, command
        assert len(command["offers"]) == 1, command
        assert (value["outcome"], value["generation"], value["option_nos"]) == (
            "PUBLISHED", 1, [1]), value
        calls = wa.vbc_gws.calls
        assert calls[calls.index(PUBLISH) + 1:] == [] and FINISH not in calls, calls
        assert calls.count(CLAIM) == 1 and not set(RECOVERY_GWS) & set(calls), calls
        assert wa.effects() == [MINT] and wa.lookups() == 2, wa.effects()
        assert windows == [D14, D_EARLIEST], windows
        rows = assert_earliest(install, call, sid, log, generation=1, number=1,
                               expect="SLOT-NY-0201")
        assert value["reply_text"] == earliest_text(rows), value
        assert options_state(install, call) == (2, 1)
        row = must_ledger(install, call, tc)
        assert (row["state"], row["reply_text"], row["claim_token"]) == (
            "DONE", value["reply_text"], None), row
        snap = publication_snapshot(install, call, tc)
        wb = worker(install, sim, clock, name="wb", offers_log=log)
        again = await call_tool(wb, call, tc, "availability", VT1)
        assert again == value["reply_text"], again
        assert wb.vb1_gws.commands == [] and wb.lookups() == 0 and len(log) == 2
        assert windows == [D14, D_EARLIEST], windows
        assert PUBLISH not in wb.vbc_gws.calls and FINISH not in wb.vbc_gws.calls
        assert publication_snapshot(install, call, tc) == snap

    asyncio.run(scenario())


def test_vbc_t8h_earliest_publication_fault_commits_nothing(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """T8h (C2-E2 under rule 7 (a), as T3d variant (a)). The earliest publication's ledger DONE
    write raises (test trigger): HOLDING_TEXT; publish_offers attempted (with `lead`), finish
    never; nothing of the publication committed ((1, 0), no option row, ledger CLAIMED with NULL
    reply); VB1's two minted offers as VB1 left them. After the trigger is dropped the
    redelivery converges as T3c without either search. Red: SCAFFOLDING (the trigger is
    installed first and must succeed at red)."""
    async def scenario() -> None:
        call, log = new_call(), []
        name, table = fault_on_ledger_reply(install, call, "tc-avail")
        try:
            sid = await verified(worker(install, sim, clock, name="w0"), call)
            _extended(sim, E30, E45)
            windows = track_searches(sim)
            wa = worker(install, sim, clock, name="wa", offers_log=log)
            out = await call_tool(wa, call, "tc-avail", "availability", VT1)
            assert out == HOLDING_TEXT, out
            assert PUBLISH in wa.vbc_gws.calls and FINISH not in wa.vbc_gws.calls, \
                wa.vbc_gws.calls
            [pub] = [c for g, c in wa.vbc_gws.commands if g == PUBLISH]
            assert pub["lead"] == EARLIEST_LEAD and len(pub["offers"]) == 1, pub
            assert wa.effects() == [MINT] and wa.lookups() == 2, wa.effects()
            assert windows == [D14, D_EARLIEST], windows
            assert choices(install, call) == [] and options_state(install, call) == (1, 0)
            row = must_ledger(install, call, "tc-avail")
            assert (row["state"], row["reply_text"]) == ("CLAIMED", None), row
            assert len(minted(install, sid)) == 2
        finally:
            drop_trigger(install, name, table)
        await _converges_as_t3c(install, sim, clock, call, sid, log, windows)

    asyncio.run(scenario())
