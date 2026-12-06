"""VB1 voice tool ingress (R1, R2, R14): an unmounted router the synthetic app mounts, mirroring
fax ingress. SYNTHETIC ONLY.

Contract (frozen at CP0):
- `POST /synthetic/v1/voice/tool/<route>` for each route in `ROUTES`.
- `Authorization: Bearer <token>`: only the token's SHA-256 is compared (R1).
- `CALLED_LINE_HEADER`: the trusted called line; the clinic comes from the line, never the body.
- Strict JSON object bodies, at most `BODY_CAP` bytes.
- Every refusal before the service (credential, line, body) creates nothing.

CP0 skeleton: every route returns 501 `{"error": "VB1 skeleton"}` without calling the service.
"""

from __future__ import annotations

from typing import Any, Final

from fastapi import APIRouter, Request
from starlette.responses import JSONResponse, Response

PREFIX: Final = "/synthetic/v1/voice/tool"
ROUTES: Final = ("session", "lookup", "verify", "availability", "book", "decline", "handoff",
                 "end")
CALLED_LINE_HEADER: Final = "x-haloflow-called-line"
BODY_CAP: Final = 16 * 1024
SKELETON: Final = "VB1 skeleton"


def create_vb_ingress_router(service: Any) -> APIRouter:
    """`service` is a `haloflow.m05.vb_booking.VoiceBookingService`."""
    router = APIRouter()

    async def handle(route: str, request: Request) -> Response:
        return JSONResponse({"error": SKELETON}, status_code=501)

    @router.post(PREFIX + "/{route}")
    async def tool(route: str, request: Request) -> Response:
        return await handle(route, request)

    return router
