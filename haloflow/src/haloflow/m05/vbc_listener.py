"""Connected booking P1 (VBC): the callback-only listener. RED SKELETON.

Governing: `claude_connected-booking-p1-design-v1r3-2026-12-18.md` section C1 (R1) and the P1a
interface contract (`claude_vbc-p1a-red-plan-2026-12-18.md`).

The finished listener is a minimal Starlette app with exactly one route, `POST /vbc/v1/vapi`. It
never imports `haloflow.main`, `haloflow.synthetic.app`, the dashboard or the staff routers.

Exact check, in order (C1):
1. body read with a `MAX_BODY` cap, enforced as the body streams in (413 past the cap, whatever
   the declared Content-Length);
2. `x-timestamp` matches `^[0-9]{13}$` and |now_ms - ts| <= `WINDOW_MS`, else 401;
3. `x-signature` matches `^[0-9a-f]{64}$`, else 401;
4. expected = hmac.new(key, ts.encode("ascii") + b"." + raw, sha256).hexdigest(), compared with
   `hmac.compare_digest`, else 401;
5. only then `parse_strict` (resolved through this module at request time), else 400.
The handler then receives the parsed `message` object; its returned dict is the 200 JSON body.

An absent, empty or repeated `x-timestamp` / `x-signature` header is 401 (L4b). A declared
Content-Length above `MAX_BODY` is 413 before any body chunk is read.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Final, NoReturn

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

__all__ = [
    "MAX_BODY", "ROUTE", "WINDOW_MS", "Handler", "VbcSettings", "build_app", "parse_strict",
    "verify",
]

ROUTE: Final = "/vbc/v1/vapi"
MAX_BODY: Final = 65536
WINDOW_MS: Final = 300_000

_TS_RE: Final = re.compile(r"[0-9]{13}", re.ASCII)
_SIG_RE: Final = re.compile(r"[0-9a-f]{64}", re.ASCII)

Handler = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class VbcSettings:
    """Listener settings. The HMAC key bytes are never repr'd (R1)."""

    hmac_secret: bytes = field(repr=False)
    bind_host: str = "127.0.0.1"
    port: int = 8790

    def __repr__(self) -> str:
        return (
            f"VbcSettings(hmac_secret=<redacted>, bind_host={self.bind_host!r}, port={self.port})"
        )


def verify(key: bytes, ts: str, raw: bytes, sig: str, now_ms: int) -> bool:
    """Steps 2-4 of C1: timestamp shape and window, signature shape, constant-time HMAC."""
    if _TS_RE.fullmatch(ts) is None:
        return False
    if abs(now_ms - int(ts)) > WINDOW_MS:
        return False
    if _SIG_RE.fullmatch(sig) is None:
        return False
    expected = hmac.new(key, ts.encode("ascii") + b"." + raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)


def _reject_constant(name: str) -> NoReturn:
    raise ValueError(f"non-finite JSON constant {name}")


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate JSON key {key!r}")
        out[key] = value
    return out


def parse_strict(raw: bytes) -> dict[str, Any]:
    """Step 5 of C1: strict JSON (no duplicate keys, no NaN/Infinity), a top-level object with
    a `message` object. Raises ValueError on any violation."""
    text = raw.decode("utf-8")  # UnicodeDecodeError is a ValueError
    doc = json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_reject_constant)
    if not isinstance(doc, dict):
        raise ValueError("top level is not an object")
    message = doc.get("message")
    if not isinstance(message, dict):
        raise ValueError("message is missing or not an object")
    return doc


class _TooLarge(Exception):
    pass


async def _read_capped(request: Request) -> bytes:
    """Step 1: read the body, refusing it as soon as it passes MAX_BODY (the stream is not
    drained)."""
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > MAX_BODY:
            raise _TooLarge
    return bytes(buf)


def _single(request: Request, name: str) -> str | None:
    values = request.headers.getlist(name)
    if len(values) != 1 or values[0] == "":
        return None
    return values[0]


def _declared_too_large(request: Request) -> bool:
    values = request.headers.getlist("content-length")
    return any(v.isascii() and v.isdigit() and int(v) > MAX_BODY for v in values)


def build_app(settings: VbcSettings, handler: Handler, *, clock_ms: Callable[[], int]) -> Starlette:
    """The one-route app: POST ROUTE only; every other path is Starlette's 404."""
    key = settings.hmac_secret
    module = sys.modules[__name__]

    async def endpoint(request: Request) -> Response:
        if _declared_too_large(request):
            return Response(status_code=413)
        try:
            raw = await _read_capped(request)
        except _TooLarge:
            return Response(status_code=413)
        ts = _single(request, "x-timestamp")
        sig = _single(request, "x-signature")
        if ts is None or sig is None or not verify(key, ts, raw, sig, clock_ms()):
            return Response(status_code=401)
        parse: Callable[[bytes], dict[str, Any]] = module.parse_strict  # resolved per request
        try:
            doc = parse(raw)
        except ValueError:
            return Response(status_code=400)
        result = await handler(doc["message"])
        return JSONResponse(result)

    return Starlette(routes=[Route(ROUTE, endpoint, methods=["POST"])])
