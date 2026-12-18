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

Red skeleton: `verify` and `parse_strict` raise NotImplementedError; `build_app` returns a
Starlette app with NO route (so the route-table and status assertions fail semantically).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Final

from starlette.applications import Starlette

__all__ = [
    "MAX_BODY", "ROUTE", "WINDOW_MS", "Handler", "VbcSettings", "build_app", "parse_strict",
    "verify",
]

ROUTE: Final = "/vbc/v1/vapi"
MAX_BODY: Final = 65536
WINDOW_MS: Final = 300_000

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
    raise NotImplementedError("VBC skeleton")


def parse_strict(raw: bytes) -> dict[str, Any]:
    """Step 5 of C1: strict JSON (no duplicate keys, no NaN/Infinity), a top-level object with
    a `message` object. Raises ValueError on any violation."""
    raise NotImplementedError("VBC skeleton")


def build_app(settings: VbcSettings, handler: Handler, *, clock_ms: Callable[[], int]) -> Starlette:
    """The one-route app. RED SKELETON: an app with no route."""
    return Starlette(routes=[])
