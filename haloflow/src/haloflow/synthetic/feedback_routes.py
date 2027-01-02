"""B11 FB-A: the synthetic feedback submission route. SYNTHETIC ONLY.

    POST /synthetic/v1/feedback    JSON body = the client submission (contract v1r4 section 2)

Order (contract 4.3 / 5.0): the app's `LocalGate` (Host, Origin, Sec-Fetch, JSON media type,
CSRF) runs first; then the fresh two-step standing resolve of the install's ONE fixed principal
(`fax_staff_routes.staff_context`, route requirement `feedback_submit`); without
`m05.feedback.submit` the answer is 403 and the service is never called. Then exactly one
`services.feedback.submit` call.

Mapping (red decision 5, aligned; pinned by the FB-A route rows): 200 {"status", "ack",
"simulated": true}; FeedbackRefused -> 400 {"code"} for MALFORMED / SENSITIVE_TEXT /
COMMENT_INVALID / TOKEN_INVALID / SUBJECT_INVALID, 403 {"code": "STANDING_REFUSED"}, 409
{"code": "KEY_CONFLICT"}; FeedbackCommitUnknown -> 503 exactly {"status": "uncertain"} (no
receipt, no exception text). Those refusal bodies are exactly as pinned (the gate still adds
the SIMULATED header). Anything else: production's closed map, labelled.

The route is served only while `lifecycle.services.feedback` is set (profile fb); otherwise, and
for every GET, 404 NOT_FOUND. There is no staff read route. Neither the comment nor the token is
ever logged.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Final

from fastapi import FastAPI
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from haloflow.m05.feedback import FeedbackCommitUnknown, FeedbackRefused, FeedbackUnavailable
from haloflow.platform.http import body, error_response
from haloflow.synthetic.fax_staff_routes import staff_context
from haloflow.synthetic.labels import internal, labelled, refusal, relabel

LOGGER: Final = logging.getLogger("haloflow.synthetic.feedback_routes")
ROUTE: Final = "/synthetic/v1/feedback"
REQUIREMENT: Final = "feedback_submit"
# 500 code points of comment (up to 4 UTF-8 bytes each, or 6 escaped), the token, the keys.
MAX_BODY: Final = 8192
BAD_REQUEST: Final = frozenset({"MALFORMED", "SENSITIVE_TEXT", "COMMENT_INVALID",
                                "TOKEN_INVALID", "SUBJECT_INVALID"})


class _Malformed(Exception):
    pass


async def _json(request: Request) -> object:
    raw = bytearray()
    async for chunk in request.stream():
        if len(chunk) > MAX_BODY - len(raw):
            raise _Malformed()
        raw += chunk
    try:
        return json.loads(bytes(raw).decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise _Malformed() from None


def _failure(error: BaseException) -> Response:
    if isinstance(error, _Malformed):
        return JSONResponse({"code": "MALFORMED"}, status_code=400)
    if isinstance(error, FeedbackRefused):
        if error.code in BAD_REQUEST:
            return JSONResponse({"code": error.code}, status_code=400)
        if error.code == "STANDING_REFUSED":
            return JSONResponse({"code": error.code}, status_code=403)
        if error.code == "KEY_CONFLICT":
            return JSONResponse({"code": error.code}, status_code=409)
        return relabel(body("UNAVAILABLE"))
    if isinstance(error, FeedbackCommitUnknown):
        return JSONResponse({"status": "uncertain"}, status_code=503)
    if isinstance(error, FeedbackUnavailable):
        return relabel(body("UNAVAILABLE"))
    try:
        return relabel(error_response(error))
    except Exception:  # noqa: BLE001
        return internal()


async def serve(lifecycle: Any, request: Request) -> Response:
    services = lifecycle.services
    service = getattr(services, "feedback", None) if services is not None else None
    if service is None:
        return refusal(404, "NOT_FOUND")
    try:
        context = await staff_context(services, REQUIREMENT)                  # step 2
        if context is None:
            return relabel(body("FORBIDDEN"))
        submission = await _json(request)
        receipt = await service.submit(context, submission)                   # steps 3-9
    except Exception as error:  # noqa: BLE001 - the closed map above
        LOGGER.info("feedback route refused (%s)", type(error).__name__)
        return _failure(error)
    try:
        return labelled({"status": receipt["status"], "ack": receipt["ack"]})
    except Exception as error:  # noqa: BLE001
        return _failure(error)


def install_feedback_routes(app: FastAPI, lifecycle: Any) -> None:
    async def post(request: Request) -> Response:
        return await serve(lifecycle, request)

    async def get(_request: Request) -> Response:
        return refusal(404, "NOT_FOUND")       # no staff read route (FB-A)

    app.add_api_route(ROUTE, post, methods=["POST"], response_class=Response,
                      include_in_schema=False)
    app.add_api_route(ROUTE, get, methods=["GET"], response_class=Response,
                      include_in_schema=False)


__all__ = ["ROUTE", "install_feedback_routes", "serve"]
