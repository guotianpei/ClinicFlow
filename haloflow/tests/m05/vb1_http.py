"""VB1 HTTP test helpers: the REAL unmounted router over a real service, route-valid payloads
for all eight routes (Codex CP0 section 6 item 2: negatives must use route-valid payloads) and
an HTTP walk to a VERIFIED session with a live offer. SYNTHETIC ONLY."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any, Final

import httpx
import vb1_support as v
from fastapi import FastAPI

from haloflow.synthetic.vb_wiring import CALLED_LINE_HEADER, PREFIX, ROUTES

P1_PHONE: Final = "+15550100001"
BOOK_FIELDS: Final = ("visit_type_id", "provider_id", "department_id", "location_id",
                      "slot_ref", "start_utc", "end_utc")


def app_for(service: Any) -> FastAPI:
    from haloflow.synthetic.vb_wiring import create_vb_ingress_router

    app = FastAPI()
    app.include_router(create_vb_ingress_router(service))
    return app


def headers(cred: str | None = "CRED-A", line: str | None = "LINE-A1") -> dict[str, str]:
    out = {"content-type": "application/json"}
    if cred is not None:
        out["authorization"] = "Bearer " + v.TOKENS.get(cred, cred)
    if line is not None:
        out[CALLED_LINE_HEADER] = line
    return out


async def apost(app: FastAPI, route: str, payload: Any, *, cred: str | None = "CRED-A",
                line: str | None = "LINE-A1", raw: bytes | None = None) -> httpx.Response:
    content = raw if raw is not None else json.dumps(payload).encode()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://vb1.test") as c:
        return await c.post(f"{PREFIX}/{route}", content=content, headers=headers(cred, line))


def post(service: Any, route: str, payload: Any, **kw: Any) -> httpx.Response:
    return asyncio.run(apost(app_for(service), route, payload, **kw))


def kind(resp: httpx.Response) -> tuple[int, str]:
    data = resp.json()
    return resp.status_code, str(data.get("kind", data.get("error")))


def payload(route: str, session_id: str, offer: dict[str, Any] | None = None,
            client_op_id: str = "op-1") -> dict[str, Any]:
    """A ROUTE-VALID body for `route` (exactly the route's keys)."""
    assert route in ROUTES, route
    if route == "session":
        return {"provider_call_id": f"call-{uuid.uuid4().hex[:12]}"}
    if route == "book":
        assert offer is not None, "book needs an offer"
        return {"session_id": session_id, "client_op_id": client_op_id,
                "offer_handle": offer["handle"], **{k: str(offer[k]) for k in BOOK_FIELDS}}
    return {"lookup": {"session_id": session_id, "phone": P1_PHONE},
            "verify": {"session_id": session_id, "dob": "1970-01-01"},
            "availability": {"session_id": session_id, "visit_type_id": "VT-1"},
            "decline": {"session_id": session_id},
            "handoff": {"session_id": session_id, "reason": "staff_request"},
            "end": {"session_id": session_id, "kind": "done"}}[route]


async def averified_with_offer(app: FastAPI, slot: str = "SLOT-NY-0001",
                               cred: str = "CRED-A", line: str = "LINE-A1"
                               ) -> tuple[str, dict[str, Any]]:
    """Open, look up P1, verify, ask for times, all over HTTP; return (session_id, offer)."""
    r = await apost(app, "session", payload("session", ""), cred=cred, line=line)
    assert r.status_code == 200, r.text
    sid = str(r.json()["session_id"])
    for route in ("lookup", "verify"):
        r = await apost(app, route, payload(route, sid), cred=cred, line=line)
        assert r.status_code == 200, (route, r.text)
    assert r.json()["kind"] == "VERIFIED", r.text
    r = await apost(app, "availability", payload("availability", sid), cred=cred, line=line)
    assert r.status_code == 200, r.text
    offer = next(o for o in r.json()["offers"] if o["slot_ref"] == slot)
    return sid, dict(offer)


__all__ = ["BOOK_FIELDS", "apost", "app_for", "averified_with_offer", "headers", "kind",
           "payload", "post"]
