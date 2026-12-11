"""VB1 simulator driver page (v1r5 section 8, CP7): scripted synthetic calls driven in process
through the VB1 ingress, every result labelled SIMULATED. No audio, no live voice provider.
SYNTHETIC ONLY.

CP7a (design claude_vb1-cp7a-design-v1r2 section 4, Codex ALIGN; test freeze r1): each script is
a fixed list of (route, expected status, expected kind). After every response the driver
compares and, on any difference, records the step and stops (STOPPED_UNEXPECTED) with no further
request, so no book can follow a failed verify or availability. The transcript keeps only
closed codes, HTTP statuses and the canonical session UUID: never a request or response body,
an offer, a token or a caller value.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Final, Literal

import httpx

from haloflow.m05.vb_booking import BOOK_FIELDS
from haloflow.synthetic.vb_wiring import CALLED_LINE_HEADER, PREFIX

SCRIPTS: Final = ("book_and_confirm", "unknown_caller_handoff", "decline")
RESULTS: Final = ("COMPLETED", "STOPPED_UNEXPECTED", "STOPPED_NO_OFFER", "STOPPED_TRANSPORT")
#: every reply kind the service and the router emit; anything else is recorded as UNEXPECTED
KNOWN_KINDS: Final = frozenset({
    "SESSION_OPEN", "VERIFY_REQUIRED", "VERIFIED", "HANDOFF", "HANDOFF_QUEUED", "OFFERS",
    "OP_BOOKED", "OP_CONFLICT", "OP_REJECTED", "OP_UNRESOLVED", "BOOKED", "SESSION_ENDED",
    "END_RECORDED", "PENDING_CONFIRMATION", "BOOKING_IN_PROGRESS", "NOT_VERIFIED",
    "VISIT_TYPE_UNBOUND", "OFFER_INVALID", "RULE_FAILED", "CHANGED_PAYLOAD", "SESSION_CLOSED",
    "UNAUTHENTICATED", "UNKNOWN_LINE", "LINE_NOT_PERMITTED", "CLINIC_MISMATCH",
    "SESSION_NOT_FOUND", "TEMPORARILY_UNAVAILABLE", "BAD_REQUEST", "NOT_FOUND"})
UNEXPECTED: Final = "UNEXPECTED"
MODE: Final = "SIMULATED"
_BASE_URL: Final = "http://vb1.sim"

_OPEN: Final = ("session", 200, "SESSION_OPEN")
_LOOKUP: Final = ("lookup", 200, "VERIFY_REQUIRED")
_VERIFIED: Final = ("verify", 200, "VERIFIED")
_OFFERS: Final = ("availability", 200, "OFFERS")
#: design 4.3 (measured at 016b1d4 on both scheduling profiles)
_SCRIPT_STEPS: Final[dict[str, tuple[tuple[str, int, str], ...]]] = {
    "book_and_confirm": (_OPEN, _LOOKUP, _VERIFIED, _OFFERS, ("book", 200, "OP_BOOKED"),
                         ("end", 200, "BOOKED")),
    "unknown_caller_handoff": (_OPEN, ("lookup", 200, "HANDOFF"), ("end", 200, "HANDOFF")),
    "decline": (_OPEN, _LOOKUP, _VERIFIED, _OFFERS, ("decline", 200, "SESSION_ENDED")),
}
assert tuple(_SCRIPT_STEPS) == SCRIPTS


@dataclass(frozen=True)
class SimCaller:
    """The synthetic caller (input only; never copied into the result)."""

    phone: str
    dob: str
    visit_type_id: str = "VT-1"
    offer_index: int = 0


@dataclass(frozen=True)
class Step:
    """One request: its route, the HTTP status, and the reply kind if it is a known code."""

    route: str
    status: int
    kind: str


@dataclass(frozen=True)
class ScriptedCall:
    """The transcript of one scripted call: closed codes, statuses and the session UUID only."""

    script: str
    steps: tuple[Step, ...]
    session_id: str | None
    result: str
    mode: Literal["SIMULATED"]


def _known_kind(raw: object) -> str:
    """The reply kind if it is exactly a str in KNOWN_KINDS (type checked first), else
    UNEXPECTED; a non-str value is never formatted, hashed or compared."""
    return raw if type(raw) is str and raw in KNOWN_KINDS else UNEXPECTED


def _canonical_session_id(raw: object) -> str | None:
    """The session id only in the canonical lowercase dashed UUID form, else None."""
    if type(raw) is not str or len(raw) != 36:
        return None
    try:
        return raw if str(uuid.UUID(raw)) == raw else None
    except ValueError:
        return None


def _usable_offer(offer: object) -> dict[str, str] | None:
    """The book body fields of one returned offer (its handle and the seven offer-bound
    fields), or None when the offer is not usable."""
    if not isinstance(offer, dict):
        return None
    keys = ("handle", *BOOK_FIELDS)
    values = [offer.get(k) for k in keys]
    if not all(type(x) is str and x for x in values):
        return None
    return {k: str(x) for k, x in zip(keys, values, strict=True)}


async def run_scripted_call(ingress_app: Any, script: str, *, token: str, called_line: str,
                            caller: SimCaller) -> ScriptedCall:
    """Drive one scripted call (`script` in SCRIPTS) through `ingress_app` (an ASGI app that
    mounts the VB1 ingress router) with fresh synthetic identifiers. Returns the labelled
    transcript; an unknown script raises ValueError before any request."""
    if type(script) is not str or script not in _SCRIPT_STEPS:
        raise ValueError("unknown VB1 simulator script")
    expected_steps = _SCRIPT_STEPS[script]
    provider_call_id = "sim-" + uuid.uuid4().hex
    client_op_id = str(uuid.uuid4())
    headers = {"authorization": "Bearer " + token, CALLED_LINE_HEADER: called_line}
    steps: list[Step] = []
    session_id: str | None = None
    offer: dict[str, str] | None = None  # held only for the book step, never in the result

    def done(result: str) -> ScriptedCall:
        return ScriptedCall(script, tuple(steps), session_id, result, MODE)

    def body(route: str) -> dict[str, str]:
        sid = session_id or ""
        if route == "session":
            return {"provider_call_id": provider_call_id}
        if route == "lookup":
            return {"session_id": sid, "phone": caller.phone}
        if route == "verify":
            return {"session_id": sid, "dob": caller.dob}
        if route == "availability":
            return {"session_id": sid, "visit_type_id": caller.visit_type_id}
        if route == "book":
            assert offer is not None  # only reached after a usable offer was selected
            return {"session_id": sid, "client_op_id": client_op_id,
                    "offer_handle": offer["handle"], **{k: offer[k] for k in BOOK_FIELDS}}
        if route == "decline":
            return {"session_id": sid}
        return {"session_id": sid, "kind": "done"}  # end

    transport = httpx.ASGITransport(app=ingress_app)
    async with httpx.AsyncClient(transport=transport, base_url=_BASE_URL) as client:
        for route, want_status, want_kind in expected_steps:
            try:
                resp = await client.post(f"{PREFIX}/{route}", json=body(route), headers=headers)
            except httpx.RequestError:  # transport (or decoding) failure: no step recorded
                return done("STOPPED_TRANSPORT")
            try:
                data: object = resp.json()
            except ValueError:
                data = None
            reply = data if isinstance(data, dict) else {}
            kind = _known_kind(reply.get("kind"))
            steps.append(Step(route, resp.status_code, kind))
            if route == "session":
                session_id = _canonical_session_id(reply.get("session_id"))
            if resp.status_code != want_status or kind != want_kind:
                return done("STOPPED_UNEXPECTED")
            if route == "session" and session_id is None:
                return done("STOPPED_UNEXPECTED")  # no usable session id: fail closed
            if route == "availability":
                offers = reply.get("offers")
                index = caller.offer_index
                if (not isinstance(offers, list) or type(index) is not int
                        or not 0 <= index < len(offers)):
                    return done("STOPPED_NO_OFFER")
                offer = _usable_offer(offers[index])
                if offer is None:
                    return done("STOPPED_NO_OFFER")
    return done("COMPLETED")
