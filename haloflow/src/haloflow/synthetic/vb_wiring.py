"""VB1 voice tool ingress (R1, R2, R14): an unmounted router the synthetic app mounts, mirroring
fax ingress. SYNTHETIC ONLY.

Contract (frozen at CP0):
- `POST /synthetic/v1/voice/tool/<route>` for each route in `ROUTES`.
- `Authorization: Bearer <token>`: only the token's SHA-256 is compared (R1).
- `CALLED_LINE_HEADER`: the trusted called line; the clinic comes from the line, never the body.
- Strict JSON object bodies, at most `BODY_CAP` bytes.
- Every refusal before the service (credential, line, body) creates nothing.

CP2: the body is validated locally first (cap 413, strict JSON object with exactly the route's
keys and types 400 BAD_REQUEST); then the route's ONE service method runs, which authenticates
in the gateway (401/403/404 by exact code/message pair). The raw token, the request body and
the reply body are never logged; no database detail is ever put in a reply. CP7a (design
claude_vb1-cp7a-design-v1r2 2.3): every local rejection and every service exception logs one
closed-code E1 `INGRESS_REJECTED` record (reason ROUTE_UNKNOWN, BODY_TOO_LARGE, BAD_REQUEST or
SERVICE_ERROR; no body is parsed for diagnostics, no exception detail is logged); ANY service
exception (NotImplementedError included) answers 503 `{"kind":"TEMPORARILY_UNAVAILABLE"}`
(fail closed; the CP0 501 skeleton handler is gone).
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any, Final

from fastapi import APIRouter, Request
from starlette.responses import JSONResponse, Response

from haloflow.m05.vb_booking import VbEvent, VbLog

PREFIX: Final = "/synthetic/v1/voice/tool"
ROUTES: Final = ("session", "lookup", "verify", "availability", "book", "decline", "handoff",
                 "end")
CALLED_LINE_HEADER: Final = "x-haloflow-called-line"
BODY_CAP: Final = 16 * 1024
#: E1 emitter (logger `haloflow.synthetic.vb_wiring`, unbound: the router logs no clinic id)
_LOG: Final = VbLog(logging.getLogger(__name__), clinic_id=None)

_BOOK_FIELDS: Final = ("visit_type_id", "provider_id", "department_id", "location_id",
                       "slot_ref", "start_utc", "end_utc")
#: route -> (required string keys, optional string keys)
_STRING_KEYS: Final[dict[str, tuple[frozenset[str], frozenset[str]]]] = {
    "session": (frozenset({"provider_call_id"}), frozenset({"clinic_id"})),
    "lookup": (frozenset({"session_id", "phone"}), frozenset()),
    "availability": (frozenset({"session_id", "visit_type_id"}), frozenset()),
    "book": (frozenset({"session_id", "client_op_id", "offer_handle", *_BOOK_FIELDS}),
             frozenset()),
    "decline": (frozenset({"session_id"}), frozenset()),
    "handoff": (frozenset({"session_id", "reason"}), frozenset()),
    "end": (frozenset({"session_id", "kind"}), frozenset()),
}
_MAX_VALUE: Final = 256


class _BadRequest(Exception):
    pass


def _bad(status: int = 400) -> Response:
    return JSONResponse({"kind": "BAD_REQUEST"}, status_code=status)


def _rejected(reason: str) -> None:
    """E1: one closed reason code; nothing about the request or an exception is logged."""
    _LOG.emit(VbEvent.INGRESS_REJECTED, reason=reason)


def _no_constants(name: str) -> Any:
    raise _BadRequest(name)


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise _BadRequest("duplicate key")
        out[key] = value
    return out


def _parse(route: str, raw: bytes) -> dict[str, Any]:
    """Strict JSON object with exactly the route's keys; every value a bounded string, except
    the verify route's single verifier field (dob string, or declined / new_patient true)."""
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_duplicates,
                          parse_constant=_no_constants)
    except (UnicodeDecodeError, ValueError, _BadRequest) as error:
        raise _BadRequest("not json") from error
    if not isinstance(data, dict):
        raise _BadRequest("not an object")
    if route == "verify":
        keys = set(data)
        extra = keys - {"session_id"}
        if "session_id" not in keys or len(extra) != 1:
            raise _BadRequest("verify keys")
        (field,) = extra
        value = data[field]
        if not ((field == "dob" and isinstance(value, str) and len(value) <= _MAX_VALUE)
                or (field in ("declined", "new_patient") and value is True)):
            raise _BadRequest("verify field")
        if not isinstance(data["session_id"], str) or len(data["session_id"]) > _MAX_VALUE:
            raise _BadRequest("session_id")
        return data
    required, optional = _STRING_KEYS[route]
    if not required <= set(data) <= required | optional:
        raise _BadRequest("keys")
    if not all(isinstance(val, str) and 0 < len(val) <= _MAX_VALUE for val in data.values()):
        raise _BadRequest("values")
    return data


def _auth(request: Request) -> Any:
    from haloflow.m05.vb_booking import Auth

    header = request.headers.get("authorization", "")
    token = header[len("Bearer "):] if header.startswith("Bearer ") else ""
    token_sha256 = hashlib.sha256(token.encode("utf-8")).hexdigest() if token else ""
    return Auth(token_sha256, request.headers.get(CALLED_LINE_HEADER, ""))


async def _dispatch(service: Any, route: str, auth: Any, data: dict[str, Any]) -> Any:
    sid = data.get("session_id", "")
    if route == "session":
        return await service.open_session(auth, data["provider_call_id"], data.get("clinic_id"))
    if route == "lookup":
        return await service.identify(auth, sid, data["phone"])
    if route == "verify":
        return await service.verify(auth, sid, {k: v for k, v in data.items()
                                                if k != "session_id"})
    if route == "availability":
        return await service.offers(auth, sid, data["visit_type_id"])
    if route == "book":
        return await service.book(auth, sid, data["client_op_id"], data["offer_handle"],
                                  {k: data[k] for k in _BOOK_FIELDS})
    if route == "decline":
        return await service.decline(auth, sid)
    if route == "handoff":
        return await service.handoff(auth, sid, data["reason"])
    return await service.end(auth, sid, data["kind"])


async def _read_capped(request: Request) -> bytes | None:
    """The body with a running byte count (Codex CP2 F2): None as soon as the count passes
    BODY_CAP, before any further chunk is received, whatever Content-Length said (absent or
    understated). Nothing about the request is echoed."""
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > BODY_CAP:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def create_vb_ingress_router(service: Any) -> APIRouter:
    """`service` is a `haloflow.m05.vb_booking.VoiceBookingService`."""
    router = APIRouter()

    async def handle(route: str, request: Request) -> Response:
        if route not in ROUTES:
            _rejected("ROUTE_UNKNOWN")
            return JSONResponse({"kind": "NOT_FOUND"}, status_code=404)
        declared = request.headers.get("content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > BODY_CAP):
            _rejected("BODY_TOO_LARGE")
            return _bad(413)
        raw = await _read_capped(request)
        if raw is None:
            _rejected("BODY_TOO_LARGE")
            return _bad(413)
        try:
            data = _parse(route, raw)
        except _BadRequest:
            _rejected("BAD_REQUEST")
            return _bad(400)
        try:
            reply = await _dispatch(service, route, _auth(request), data)
        except Exception:  # noqa: BLE001 - fail closed: no detail leaves the process or the log
            _rejected("SERVICE_ERROR")
            return JSONResponse({"kind": "TEMPORARILY_UNAVAILABLE"}, status_code=503)
        return Response(content=reply.body, status_code=reply.status,
                        media_type="application/json")

    @router.post(PREFIX + "/{route}")
    async def tool(route: str, request: Request) -> Response:
        return await handle(route, request)

    return router
