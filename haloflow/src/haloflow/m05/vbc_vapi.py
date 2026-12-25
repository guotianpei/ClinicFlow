"""Connected booking P1a (vbc): Vapi tool translation, binding and replay (design C2, C3).
SYNTHETIC / TEST ONLY.

Green prep: `handle` (envelope, binding authority, session attach, tool calls through the replay
ledger, the end lifecycle), `end_sweep`, `idle_sweep`, `recovery_sweep` (through the
`m05_vbc_claim` sweep mode, `vbc_units._CLAIM_SWEEP`) and `load_display_map` are implemented. The
signatures are the P1a interface contract.

Refusals: an envelope violation RAISES `ValueError` (the listener's 400); an authority refusal
(org, assistant, phone) or a binding conflict RAISES `VbcRefused`; nothing is created by either.
A tool entry with an unknown name or arguments outside the tool's exact shape (design C2: no
session, call, clinic, handle or slot fields; an extra or missing key is refused) is answered
`INVALID_TEXT` (the approved BUDGET_TEXT wording, as MISMATCH_TEXT) with no ledger row and no VB1
call.

Model reply of a VB1 reply: the `text` of VB1's reply body; without a text, `SESSION_CLOSED`
answers ENDED_TEXT, `PENDING_CONFIRMATION` / `BOOKING_IN_PROGRESS` answer HOLDING_TEXT, anything
else VB1's own no-promise TEMPORARILY_UNAVAILABLE text. A book whose VB1 reply is
PENDING_CONFIRMATION is NOT finished (the row stays CLAIMED, so a redelivery after the lease
re-executes it with the stored payload and VB1 answers from its operation).

RECOVERY_PENDING replay rule (lead decision on Codex F1, e2ce091 review; refines design C3):
1. A RECOVERY_PENDING row carries a RECOVERY LEASE in its `claim_token` and `lease_until` (length
   `LEASE_S`, no renewal while held). The claim that moves an expired CLAIMED row to
   RECOVERY_PENDING gives the current request the new token and `lease_until = now + LEASE_S`;
   that request then calls VB1 `handoff(staff_request)`.
2. `m05_vbc_claim` on a RECOVERY_PENDING row with the same digest: recovery lease LIVE -> WAIT;
   recovery lease EXPIRED -> the current request takes the recovery (a new token, `lease_until =
   now + LEASE_S`; the previous token is fenced) and calls VB1 `handoff(staff_request)` itself,
   ONCE.
3. One recovery attempt: HANDOFF -> `m05_vbc_recovered` -> RECOVERED, and the reply is VB1's
   callback text. Not complete (TEMPORARILY_UNAVAILABLE, HANDOFF_QUEUED, a returned refusal, or a
   raised error) -> the row stays RECOVERY_PENDING, `recovery_attempts` + 1, the recovery lease is
   NOT released early (the next attempt is eligible only after it expires), and that request
   returns HOLDING_TEXT immediately: no further waiting and no second attempt in the same request.
   RECOVERY_PENDING is never replayed as a success or a handoff promise.
4. WAIT: the Translator re-calls `m05_vbc_claim` every `WAIT_POLL_S` until the request budget
   `BUDGET_S`, measured from receipt on the INJECTED clock (`clock()`), is exhausted, then returns
   HOLDING_TEXT with no effect. The poll pacing may await `asyncio.sleep(WAIT_POLL_S)`, but no
   deadline, budget or timeout anywhere is decided by the wall clock. `BUDGET_S` (15 s) <
   `LEASE_S` (30 s): a replay arriving when the recovery lease was just taken exhausts its budget
   before that lease expires.
5. `recovery_sweep` attempts only RECOVERY_PENDING rows whose recovery lease has expired, taking
   the token as in 2; each attempt follows 3.
6. Recovery ownership is FENCED at both recovery mutations (lead decision on Codex F1, 5829988
   review). The attempt that took the recovery passes ITS token to the gateway that ends the
   attempt: `m05_vbc_recovered(key, claim_token, kind, reply_text)` on HANDOFF, otherwise
   `m05_vbc_recovery_attempt(key, claim_token)`. Each mutates the row only when it is
   RECOVERY_PENDING AND `claim_token` is the row's CURRENT token; `m05_vbc_recovered` then also
   requires kind `HANDOFF` (else P0001 VBC_NOT_COMPLETE, nothing changed). A stale or foreign
   token (an attempt whose lease expired and was taken over under 2 or 5) RETURNS the status
   `VBC_FENCED` (never raised; the `m05_vbc_finish` convention) whatever the kind, and changes
   NOTHING: state, `recovery_attempts`, `lease_until`, `claim_token` and `reply_text` keep the new
   owner's values. The fenced request's reply is the row's stored reply when the row is terminal,
   otherwise HOLDING_TEXT; it is never stored. The ONLY token-independent case: a repeat
   `m05_vbc_recovered` on a row that is already RECOVERED returns `NOOP` with the stored reply
   whatever token it carries and changes nothing (completion is terminal and monotonic; this is
   not recovery-worker fencing). `m05_vbc_recovery_attempt` on a RECOVERED row is VBC_FENCED.
   VB1's own `handoff` is idempotent per session and reason; fencing protects the vbc row only.

7. Offer publication is ATOMIC (lead decision on Codex F2, d9d47dc review; design C2). An
   availability whose VB1 reply is OFFERS ends with exactly ONE gateway call,
   `m05_vbc_publish_offers(key, claim_token, offers)` (command shape in the `vbc_support`
   contract): in one transaction, under the binding row lock and the ledger token check, it
   inserts the option rows, advances `next_option_no` and `offer_generation` and moves the
   ledger row to DONE with the composed reply. It IS that tool call's finish: the Translator
   never calls `m05_vbc_finish` for it (a non-OFFERS availability reply is finished by
   `m05_vbc_finish` and publishes nothing). A stale or foreign token RETURNS `VBC_FENCED`
   (never raised) and changes nothing; the fenced request answers as in 6 (the stored reply
   when the row is terminal, otherwise HOLDING_TEXT).
   Earliest availability (v1r24 C2-E1..E6, Codex ALIGN 6e6e9254): when the FIRST VB1 offers
   reply is OFFERS with no offer, the same execution makes exactly ONE more VB1 offers call over
   `EARLIEST_WINDOW_DAYS` (pause `between_searches` before it, `after_effect` after it). Its
   earliest offer (minimum start_utc instant, VB1 order on a tie) is published alone with
   `"lead": "earliest"`; an empty or non-OFFERS second reply publishes the empty generation.
   A failed publication call (lead decision on Codex F2, fbf41a4 review): the Translator NEVER
   infers rollback, or any other database state, from an exception. Two cases:
   (a) a KNOWN transaction abort: the gateway's own error response for that call, an error
       outcome with a SQLSTATE returned by the database from inside the transaction (a
       `vb1_support.GatewayError`-style raise of the port, e.g. the T3d trigger fault). Nothing
       of the publication is committed; the row stays CLAIMED with its token.
   (b) an AMBIGUOUS failure: transport or response loss, connection drop, timeout, or any other
       exception after which the commit outcome is unknown (the publication may have committed
       in full). The database state is whatever the gateway left: options, counters, DONE and
       the stored reply included.
   In BOTH cases the request answers HOLDING_TEXT for that tool call, stored nowhere, and the
   Translator does nothing more for it in that request: it writes nothing, resets nothing,
   does not republish, does not re-claim or re-read the row, and does not start a recovery or a
   VB1 handoff. (Recovering the authoritative reply in the same request is deliberately NOT
   done: an implementation that answers the published reply after an ambiguous failure is a
   mutant, killed by T3g's HOLDING_TEXT assertion.) A redelivery of the same tool call then
   follows the ledger: DONE -> the stored reply exactly (the R1 replay rule: no VB1 effect, no
   mint, no publication, no generation increment, no handoff), whatever the lease; CLAIMED (a
   known abort) -> C3's non-book crash rule after the lease (RECOVERY_PENDING, then VB1
   handoff; T3d).

Payload mismatch (Codex F3): when `m05_vbc_claim` raises VBC_PAYLOAD_MISMATCH the model-facing
result is `vbc_contract.MISMATCH_TEXT`, never the row's stored reply; no VB1 call is made and the
stored row is unchanged.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final
from zoneinfo import ZoneInfo

from haloflow.m05 import vb_text
from haloflow.m05.vb_booking import BOOK_FIELDS, Auth
from haloflow.m05.vbc_contract import (
    ALLOWED_EVENTS,
    BUDGET_S,
    BUDGET_TEXT,
    EARLIEST_LEAD,
    EARLIEST_WINDOW_DAYS,
    END_DONE,
    ENDED_TEXT,
    HANDOFF_DONE,
    HOLDING_TEXT,
    MISMATCH_TEXT,
    VBC_BINDING_CONFLICT,
    VBC_FENCED,
    VBC_PAYLOAD_MISMATCH,
    WAIT_POLL_S,
    client_op_id,
    end_kind_for_report,
)

_ID_RE: Final = re.compile(r"[0-9a-f-]{36}", re.ASCII)
#: the model-facing reply of a refused tool entry (unknown tool, arguments outside the shape)
INVALID_TEXT: Final = BUDGET_TEXT
#: the only VB1 handoff reason vbc sends (design C3 F4); the model's free-text reason is not a
#: VB1 reason and is never forwarded
STAFF_REQUEST: Final = "staff_request"
_SWEEP_MAX: Final = 1000
_GW: Final = "m05_vbc_"


class VbcRefused(Exception):
    """An authority refusal or a binding conflict: nothing was created or changed."""


def load_display_map(path: str | Path) -> dict[str, Any]:
    """The `VBC_DISPLAY_MAP` file: provider_id and location_id to a spoken name."""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or set(doc) != {"providers", "locations"}:
        raise ValueError("display map: exactly `providers` and `locations` objects")
    for section in ("providers", "locations"):
        names = doc[section]
        if not isinstance(names, dict) or not all(
                isinstance(k, str) and isinstance(n, str) and k and n.strip()
                for k, n in names.items()):
            raise ValueError(f"display map: `{section}` maps ids to non-empty names")
    return {"providers": dict(doc["providers"]), "locations": dict(doc["locations"])}


@dataclass(frozen=True)
class _Call:
    """One bound call: the key, the stored line / clinic / session, and the VB1 credential."""

    org: str
    call_id: str
    clinic: str
    line: str
    token_sha256: str
    session_id: str | None
    state: str

    def key(self, now: str) -> dict[str, Any]:
        return {"provider": "vapi", "org_id": self.org, "call_id": self.call_id,
                "clinic_id": self.clinic, "now": now}

    @property
    def auth(self) -> Auth:
        return Auth(self.token_sha256, self.line)

    @property
    def provider_call_id(self) -> str:
        return f"vapi:{self.org}:{self.call_id}"


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def request_digest(name: str, args: dict[str, Any]) -> str:
    """C3: sha256 of the canonical JSON of name plus arguments."""
    canonical = json.dumps({"arguments": args, "name": name}, sort_keys=True,
                           separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


def _is_id(value: object) -> bool:
    return isinstance(value, str) and _ID_RE.fullmatch(value) is not None


def _valid_args(name: object, args: object) -> bool:
    """The exact argument shape of each tool (design C2)."""
    if not isinstance(args, dict):
        return False
    if name in ("lookup", "decline"):
        return args == {}
    if name == "verify":
        if len(args) != 1:
            return False
        [(key, value)] = args.items()
        if key == "dob":
            return isinstance(value, str) and bool(value)
        return key in ("declined", "new_patient") and value is True  # JSON true only
    if name == "availability":
        return set(args) == {"visit_type"} and isinstance(args["visit_type"], str) \
            and bool(args["visit_type"])
    if name == "book":
        option = args.get("option")
        return set(args) == {"option"} and type(option) is int and 1 <= option < 2**31
    if name == "handoff":
        return set(args) == {"reason"} and isinstance(args["reason"], str)
    return False


def _gw_error(error: Exception) -> tuple[str, str]:
    return str(getattr(error, "sqlstate", "")), str(getattr(error, "message", ""))


def _body(reply: Any) -> dict[str, Any]:
    try:
        body = json.loads(reply.body)
    except (TypeError, ValueError):
        return {}
    return body if isinstance(body, dict) else {}


def _earliest(offers: list[Any]) -> Any:
    """C2-E2: the offer with the minimum start_utc INSTANT (VB1's canonical UTC form), the first
    in VB1's reply order on a tie."""
    def instant(i: int) -> tuple[datetime, int]:
        return (datetime.strptime(str(offers[i]["start_utc"]), "%Y-%m-%dT%H:%M:%SZ"), i)

    return offers[min(range(len(offers)), key=instant)]


def reply_text(reply: Any) -> str:
    """The model-facing flat string of a VB1 reply (module docstring)."""
    text = _body(reply).get("text")
    if isinstance(text, str) and text:
        return text
    if reply.kind == "SESSION_CLOSED":
        return ENDED_TEXT
    if reply.kind in ("PENDING_CONFIRMATION", "BOOKING_IN_PROGRESS"):
        return HOLDING_TEXT
    return vb_text.temporarily_unavailable_text()


class Translator:
    """One Vapi server message in, one reply out, through the vbc gateways and VB1."""

    def __init__(self, gateways: Any, vb1: Any, *, settings: Any, display_map: dict[str, Any],
                 clock: Callable[[], Any], pause: Any = None) -> None:
        self.gateways = gateways
        self.vb1 = vb1
        self.settings = settings
        self.display_map = display_map
        self.clock = clock
        self.pause = pause

    # --- helpers -------------------------------------------------------------------------------

    def _now(self) -> str:
        return _iso(self.clock())

    async def _pause(self, name: str) -> None:
        if self.pause is not None:
            await self.pause(name)

    async def _gw(self, name: str, command: dict[str, Any]) -> dict[str, Any]:
        out = await self.gateways.call(_GW + name, command)
        return out if isinstance(out, dict) else {"value": out}

    def _elapsed(self, received: datetime) -> float:
        return float((self.clock() - received).total_seconds())

    # --- envelope and binding (C2) ------------------------------------------------------------

    @staticmethod
    def _envelope(message: dict[str, Any]) -> tuple[str, str, str, str | None]:
        """(orgId, call.id, assistant id, phoneNumberId or None); ValueError on a violation."""
        call = message.get("call")
        if not isinstance(call, dict):
            raise ValueError("message.call is missing")
        call_id, org = call.get("id"), call.get("orgId")
        assistant = call.get("assistantId")
        if assistant is None and isinstance(message.get("assistant"), dict):
            assistant = message["assistant"].get("id")
        phone = call.get("phoneNumberId")
        if not (_is_id(call_id) and _is_id(org) and _is_id(assistant)) or (
                phone is not None and not _is_id(phone)):
            raise ValueError("malformed or missing call envelope identifier")
        assert isinstance(call_id, str) and isinstance(org, str) and isinstance(assistant, str)
        return org, call_id, assistant, phone

    @staticmethod
    def _tool_list(message: dict[str, Any]) -> list[dict[str, Any]]:
        entries = message.get("toolCallList")
        if not isinstance(entries, list):
            raise ValueError("toolCallList is not a list")
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) \
                    or not 1 <= len(entry["id"]) <= 128:
                raise ValueError("a toolCallList entry has no usable id")
        return entries

    async def _bind(self, org: str, call_id: str, assistant: str,
                    phone: str | None) -> _Call:
        settings = self.settings  # read on every event (not copied at construction)
        if org != settings.org_id:
            raise VbcRefused("orgId is not the configured organisation")
        route = settings.assistants.get(assistant)
        if route is None:
            raise VbcRefused("assistantId is not configured")
        if phone is not None and phone != route.phone_number_id:
            raise VbcRefused("phoneNumberId is not the assistant's number")
        command = {"provider": "vapi", "org_id": org, "call_id": call_id,
                   "clinic_id": route.clinic_id, "now": self._now(), "assistant_id": assistant,
                   "phone_number_id": phone, "line_id": route.line_id}
        try:
            out = await self._gw("bind", command)
        except Exception as error:
            if _gw_error(error) == ("P0001", VBC_BINDING_CONFLICT):
                raise VbcRefused(VBC_BINDING_CONFLICT) from error
            raise
        call = _Call(org, call_id, str(out["clinic_id"]), str(out["line_id"]),
                     route.token_sha256, out.get("session_id"), str(out["state"]))
        if call.session_id is None:
            call = await self._attach(call)
        return call

    async def _attach(self, call: _Call) -> _Call:
        """VB1 `open_session` with the STORED line, then `m05_vbc_attach` (C2 session attach).
        A VB1 refusal leaves the binding without a session (retried by the next event)."""
        opened = await self.vb1.open_session(call.auth, call.provider_call_id)
        sid = _body(opened).get("session_id")
        if opened.kind != "SESSION_OPEN" or not isinstance(sid, str):
            return call
        try:
            out = await self._gw("attach", {**call.key(self._now()), "session_id": sid})
        except Exception as error:
            if _gw_error(error) == ("P0001", VBC_BINDING_CONFLICT):
                raise VbcRefused(VBC_BINDING_CONFLICT) from error
            raise
        return replace(call, session_id=out.get("session_id"), state=str(out["state"]))

    def _route_token(self, assistant: object, line: str, clinic: str) -> str | None:
        assistants = self.settings.assistants
        route = assistants.get(assistant) if isinstance(assistant, str) else None
        if route is None or route.line_id != line or route.clinic_id != clinic:
            route = next((r for r in assistants.values()
                          if r.line_id == line and r.clinic_id == clinic), None)
        return None if route is None else str(route.token_sha256)

    # --- the one entry point -------------------------------------------------------------------

    async def handle(self, message: dict[str, Any]) -> dict[str, Any]:
        kind = message.get("type") if isinstance(message, dict) else None
        if kind not in ALLOWED_EVENTS:
            return {}
        received = self.clock()
        org, call_id, assistant, phone = self._envelope(message)
        entries = self._tool_list(message) if kind == "tool-calls" else []
        call = await self._bind(org, call_id, assistant, phone)
        if kind == "tool-calls":
            return await self._tool_calls(call, message, entries, received)
        if kind == "status-update":
            if message.get("status") == "ended":
                await self._end_signal(call, "disconnect", "status")
            return {}
        reason = message.get("endedReason")
        reason_text = reason if isinstance(reason, str) else None
        await self._gw("report", {**call.key(self._now()), "report_kind": reason_text or ""})
        await self._end_signal(call, end_kind_for_report(reason_text), "report")
        return {}

    # --- lifecycle (C2, section 2b) -------------------------------------------------------------

    async def _end_signal(self, call: _Call, kind: str, signal: str) -> None:
        await self._pause("before_end_begin")
        out = await self._gw("end_begin", {**call.key(self._now()), "kind": kind,
                                           "signal": signal})
        if out.get("outcome") != "BEGUN":  # a second end signal: recorded, calls nothing
            return
        await self._end_attempt(replace(call, session_id=out.get("session_id")), kind)

    async def _end_attempt(self, call: _Call, kind: str) -> None:
        """One VB1 `end(kind)`; ENDED only on an end-predicate kind (section 2b), otherwise the
        row stays ENDING with one more attempt (a raised error is not complete either)."""
        if call.session_id is None:
            call = await self._attach(call)
        reply = None
        if call.session_id is not None:
            try:
                reply = await self.vb1.end(call.auth, call.session_id, kind)
            except Exception:  # noqa: BLE001 - not complete; the end sweep retries
                reply = None
        if reply is not None and reply.kind in END_DONE:
            await self._gw("end_done", {**call.key(self._now()), "kind": reply.kind})
        else:
            await self._gw("end_attempt", call.key(self._now()))

    async def _sweep(self, gateway: str, extra: dict[str, Any]) -> int:
        n = 0
        for clinic in sorted({str(r.clinic_id) for r in self.settings.assistants.values()}):
            for _ in range(_SWEEP_MAX):
                out = await self._gw(gateway, {"provider": "vapi",
                                               "org_id": self.settings.org_id,
                                               "clinic_id": clinic, "now": self._now(),
                                               "sweep": True, **extra})
                if out.get("outcome") not in ("TAKEN", "BEGUN"):
                    break
                n += 1
                line = str(out["line_id"])
                token = self._route_token(out.get("assistant_id"), line, clinic)
                call = _Call(self.settings.org_id, str(out["call_id"]), clinic, line,
                             token or "", out.get("session_id"), str(out["state"]))
                try:
                    if token is None:  # no configured credential for the line: not complete
                        await self._gw("end_attempt", call.key(self._now()))
                    else:
                        await self._end_attempt(call, str(out["end_kind"]))
                except Exception:  # noqa: BLE001, S112 - one row never stops the pass
                    continue
        return n

    async def end_sweep(self) -> int:
        """Re-call VB1 `end(end_kind)` for each ENDING row last attempted >= 60 s ago; returns
        how many rows it attempted."""
        return await self._sweep("end_attempt", {})

    async def idle_sweep(self) -> int:
        """A BOUND row with no event for 30 minutes goes to ENDING and is ended `disconnect`;
        returns how many rows it swept."""
        return await self._sweep("end_begin", {"kind": "disconnect", "signal": "idle"})

    async def recovery_sweep(self) -> int:
        """Rule 5: for each configured clinic, `m05_vbc_claim` in sweep mode takes the next
        RECOVERY_PENDING row whose recovery lease has expired (new token, as in rule 2) and that
        row gets ONE attempt under rule 3; returns how many rows it attempted."""
        n = 0
        for clinic in sorted({str(r.clinic_id) for r in self.settings.assistants.values()}):
            for _ in range(_SWEEP_MAX):
                out = await self._gw("claim", {"provider": "vapi",
                                               "org_id": self.settings.org_id,
                                               "clinic_id": clinic, "now": self._now(),
                                               "sweep": True})
                if out.get("outcome") != "RECOVER":
                    break
                n += 1
                line = str(out["line_id"])
                token = self._route_token(out.get("assistant_id"), line, clinic)
                call = _Call(self.settings.org_id, str(out["call_id"]), clinic, line,
                             token or "", out.get("session_id"), str(out["state"]))
                tc, claim_token = str(out["tool_call_id"]), str(out["claim_token"])
                try:
                    if token is None:  # no configured credential for the line: not complete
                        await self._gw("recovery_attempt", {
                            **call.key(self._now()), "tool_call_id": tc,
                            "claim_token": claim_token})
                    else:
                        await self._recover(call, tc, claim_token)
                except Exception:  # noqa: BLE001, S112 - one row never stops the pass
                    continue
        return n

    # --- tool calls (C2, C3) --------------------------------------------------------------------

    async def _tool_calls(self, call: _Call, message: dict[str, Any],
                          entries: list[dict[str, Any]], received: datetime) -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        for entry in entries:
            function = entry.get("function")
            function = function if isinstance(function, dict) else {}
            name, args = function.get("name"), function.get("arguments")
            if self._elapsed(received) >= BUDGET_S:
                text = BUDGET_TEXT  # not started: no ledger row, no execution
            else:
                try:
                    text = await self._tool(call, message, entry["id"], name, args, received)
                except Exception:  # noqa: BLE001 - one failing entry never skips the next
                    text = HOLDING_TEXT
            results.append({"name": name if isinstance(name, str) else "",
                            "toolCallId": entry["id"], "result": text})
        return {"results": results}

    async def _tool(self, call: _Call, message: dict[str, Any], tc: str, name: object,
                    args: object, received: datetime) -> str:
        if not isinstance(name, str) or not _valid_args(name, args):
            return INVALID_TEXT
        assert isinstance(args, dict)
        await self._pause("before_claim")
        command: dict[str, Any] = {"tool_call_id": tc, "tool_name": name,
                                   "digest": request_digest(name, args)}
        if name == "book":
            command["option"] = args["option"]
        while True:
            try:
                out = await self._gw("claim", {**call.key(self._now()), **command})
            except Exception as error:
                if _gw_error(error) == ("P0001", VBC_PAYLOAD_MISMATCH):
                    return MISMATCH_TEXT  # never the stored reply; no VB1 call
                raise
            outcome = out.get("outcome")
            if outcome in ("REPLAY", "ENDED", "LATEST"):
                return str(out["reply_text"])
            if outcome == "EXECUTE":
                return await self._execute(call, message, tc, name, args,
                                           str(out["claim_token"]), out.get("resolved_payload"))
            if outcome == "RECOVER":
                return await self._recover(call, tc, str(out["claim_token"]))
            if outcome != "WAIT":
                return HOLDING_TEXT
            # WAIT (rule 4): re-claim every WAIT_POLL_S until the injected-clock budget is spent
            if self._elapsed(received) >= BUDGET_S:
                return HOLDING_TEXT
            await asyncio.sleep(WAIT_POLL_S)
            if self._elapsed(received) >= BUDGET_S:
                return HOLDING_TEXT

    async def _vb1_call(self, call: _Call, message: dict[str, Any], tc: str, name: str,
                        args: dict[str, Any], payload: Any) -> Any:
        sid, auth = call.session_id, call.auth
        assert sid is not None
        if name == "lookup":
            customer = message.get("customer")
            number = customer.get("number") if isinstance(customer, dict) else None
            if not isinstance(number, str) or not number:
                env_customer = message["call"].get("customer")
                number = env_customer.get("number") if isinstance(env_customer, dict) else None
            if not isinstance(number, str) or not number:
                return await self.vb1.handoff(auth, sid, "unknown_caller")
            return await self.vb1.identify(auth, sid, number)
        if name == "verify":
            return await self.vb1.verify(auth, sid, args)
        if name == "availability":
            return await self.vb1.offers(auth, sid, args["visit_type"])
        if name == "book":
            return await self.vb1.book(auth, sid, client_op_id(call.provider_call_id, tc),
                                       str(payload["handle"]), dict(payload["fields"]))
        if name == "decline":
            return await self.vb1.decline(auth, sid)
        return await self.vb1.handoff(auth, sid, STAFF_REQUEST)

    async def _execute(self, call: _Call, message: dict[str, Any], tc: str, name: str,
                       args: dict[str, Any], token: str, payload: Any) -> str:
        await self._pause("after_claim")
        tool_key = {**call.key(self._now()), "tool_call_id": tc}
        if call.session_id is None:
            text = vb_text.temporarily_unavailable_text()
            await self._pause("after_effect")
            return await self._finish(call, tc, token, text)
        reply = await self._vb1_call(call, message, tc, name, args, payload)
        offers = _body(reply).get("offers") if name == "availability" else None
        if reply.kind == "OFFERS" and isinstance(offers, list):  # empty too: v1r23 F2
            command: dict[str, Any] = {**tool_key, "claim_token": token}
            if offers:
                command["offers"] = [self._offer(o) for o in offers]
            else:
                # v1r24 C2-E1..E4: exactly ONE more VB1 offers call over the extended window;
                # its earliest offer is published alone, anything else is the empty generation
                await self._pause("between_searches")
                second = await self.vb1.offers(call.auth, call.session_id, args["visit_type"],
                                               window_days=EARLIEST_WINDOW_DAYS)
                later = _body(second).get("offers")
                command["offers"] = []
                if second.kind == "OFFERS" and isinstance(later, list) and later:
                    command["offers"] = [self._offer(_earliest(later))]
                    command["lead"] = EARLIEST_LEAD
            await self._pause("after_effect")
            try:
                out = await self._gw("publish_offers", command)
            except Exception:  # noqa: BLE001 - rule 7: known abort or ambiguous: HOLDING, stop
                return HOLDING_TEXT
            published_text = out.get("reply_text")  # PUBLISHED, or FENCED: the stored reply
            return published_text if isinstance(published_text, str) else HOLDING_TEXT
        await self._pause("after_effect")
        if name == "book" and reply.kind == "PENDING_CONFIRMATION":
            return HOLDING_TEXT  # left CLAIMED: the takeover re-executes with the stored payload
        return await self._finish(call, tc, token, reply_text(reply))

    async def _finish(self, call: _Call, tc: str, token: str, text: str) -> str:
        try:
            out = await self._gw("finish", {**call.key(self._now()), "tool_call_id": tc,
                                            "claim_token": token, "reply_text": text})
        except Exception:  # noqa: BLE001 - commit outcome unknown: no outcome claim
            return HOLDING_TEXT
        if out.get("outcome") == "FINISHED":
            return text
        stored = out.get("reply_text")  # VBC_FENCED: the stored reply, never ours
        return stored if isinstance(stored, str) else HOLDING_TEXT

    def _offer(self, offer: dict[str, Any]) -> dict[str, Any]:
        """One published option: the raw handle, VB1's seven book fields and the display text."""
        return {"handle": str(offer["handle"]),
                "fields": {k: str(offer[k]) for k in BOOK_FIELDS},
                "display_text": self._display(offer)}

    def _display(self, offer: dict[str, Any]) -> str:
        """'<Day Month D> at <HH:MM> with <provider> at <location>' in the slot's own zone;
        an unmapped id is spoken generically, never as an id (design C2)."""
        start = datetime.strptime(str(offer["start_utc"]), "%Y-%m-%dT%H:%M:%SZ")
        local = start.replace(tzinfo=UTC).astimezone(ZoneInfo(str(offer["time_zone"])))
        when = (f"{vb_text.DAY_NAMES[local.weekday()]} {vb_text.MONTH_NAMES[local.month - 1]}"
                f" {local.day} at {local.hour:02d}:{local.minute:02d}")
        providers = self.display_map.get("providers") or {}
        locations = self.display_map.get("locations") or {}
        provider = providers.get(offer.get("provider_id"))
        location = locations.get(offer.get("location_id"))
        with_ = f"with {provider}" if isinstance(provider, str) and provider else \
            "with a clinician"
        at = f"at {location}" if isinstance(location, str) and location else "at the clinic"
        return f"{when} {with_} {at}"

    async def _recover(self, call: _Call, tc: str, token: str) -> str:
        """Rules 1-3 and 6: ONE VB1 `handoff(staff_request)` for the recovery this request took;
        RECOVERED only on HANDOFF, otherwise one more attempt and HOLDING_TEXT at once."""
        await self._pause("after_recovery_pending")
        reply = None
        if call.session_id is not None:
            try:
                reply = await self.vb1.handoff(call.auth, call.session_id, STAFF_REQUEST)
            except Exception:  # noqa: BLE001 - not complete
                reply = None
        await self._pause("after_handoff_return")
        tool_key = {**call.key(self._now()), "tool_call_id": tc, "claim_token": token}
        try:
            if reply is not None and reply.kind in HANDOFF_DONE:
                out = await self._gw("recovered", {**tool_key, "kind": reply.kind,
                                                   "reply_text": reply_text(reply)})
            else:
                out = await self._gw("recovery_attempt", tool_key)
        except Exception:  # noqa: BLE001 - commit outcome unknown: no outcome claim
            return HOLDING_TEXT
        stored = out.get("reply_text")
        if out.get("outcome") in ("RECOVERED", "NOOP", VBC_FENCED) and isinstance(stored, str):
            return stored
        return HOLDING_TEXT


__all__ = ["INVALID_TEXT", "Translator", "VbcRefused", "load_display_map", "reply_text",
           "request_digest"]
