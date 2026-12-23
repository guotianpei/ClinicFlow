"""VBC P1a red: the callback-only listener (design v1r3 section C1, rows L1-L7). No database.

The app is driven at the ASGI level (a hand-written receive/send pair), so the body stream, the
declared Content-Length and the number of chunks pulled are all under the test's control. The
handler is a spy standing in for the translator: "nothing created" is "the handler was never
called" (the DB-count proxy at this layer).

L1  The route table is exactly one POST route at /vbc/v1/vapi. Then, after a control step (a
    valid signed POST to the route is 200), GET and POST /, /docs, /openapi.json,
    /synthetic/v1/voice/tool/book, /dashboard and /vbc/v1/vapi/x are each 404.
    Red: SEMANTIC. The skeleton app has no route (0 != 1; the control POST is 404, not 200).
L2  A child interpreter imports vbc_listener and BUILDS the app; the built app has exactly
    [ROUTE] (so the probe is not vacuous) and no main / synthetic app / dashboard / staff
    module is loaded. Control: importing haloflow.synthetic.app is detected.
    Red: SEMANTIC ([] != [ROUTE]). The control passes at red (it checks the detector).
L3  Known-answer HMAC vector (literal key, ts, body and hex): accepted through the app (200,
    handler called once with the message) and by verify().
    Red: app SEMANTIC (404 != 200); verify() SCAFFOLDING (NotImplementedError). The constants
    self-check passes at red.
L4  Wrong key, one changed byte, uppercase signature, signature with leading or trailing
    space, signature of another timestamp: 401; the parser spy is not called; the handler is
    not called.
    Red: SEMANTIC (404 != 401).
L5  Timestamps now +/- 300,000 ms and now accepted (200); +/- 300,001 refused (401); a
    10-digit seconds value, non-digit, signed, padded and decimal values refused (401).
    Red: SEMANTIC (404 != 200 / 401).
L6  A streamed 200 KiB body with Content-Length 10: 413, and the stream is not fully read (at
    most 64 + 2 chunks of 1 KiB pulled). Boundary: exactly 64 KiB passes the cap (200).
    Red: SEMANTIC (404 != 413 / 200).
L7  After a valid HMAC: duplicate key (top level and nested), NaN, Infinity, -Infinity, a
    top-level array, a missing or non-object `message`, non-JSON: 400, parse ran exactly once
    and the handler was not called. A valid minimal body: 200, the handler called once with the
    message, and the handler's dict is the response body.
    Red: SEMANTIC (404 != 400 / 200).

L3's known-answer constants are literals computed by separate helpers (see the L3 comment);
the other cases sign with the standard library `hmac`. Nothing is ever signed with the code
under test.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import subprocess
import sys
from collections.abc import Iterator
from typing import Any

import pytest
from starlette.applications import Starlette
from starlette.routing import Route

from haloflow.m05 import vbc_listener
from haloflow.m05.vbc_listener import VbcSettings, build_app, verify

# Literal contract values (not imported from vbc_contract by design).
ROUTE = "/vbc/v1/vapi"
MAX_BODY = 65536
WINDOW_MS = 300_000

KEY = b"vbc-listener-test-key-synthetic"
NOW_MS = 1766059200000
MINIMAL = b'{"message":{"type":"status-update","status":"ended","call":{"id":"call-1"}}}'

# L3 known-answer vector. The expected hex was computed outside the code under test over the
# exact bytes TS + b"." + BODY (91 bytes), by two separate standard-library helpers
# (/tmp/vbc_l3_vec/hm.py and /tmp/cf-tools/l3_check.py, both: hmac.new(key, msg, sha256)).
# Independent openssl cross-check (2026-12-18, OpenSSL, same 91-byte file), identical hex:
#   openssl dgst -sha256 -hmac 'vbc-l3-known-answer-key' /tmp/vbc_l3_vec/msg.bin
#   HMAC-SHA2-256(/tmp/vbc_l3_vec/msg.bin)=
#   6b8c44c80c80834fca9df4ac19dedd16b424bcef5b45ee76ebf26095b43d06d4
L3_KEY = b"vbc-l3-known-answer-key"
L3_TS = "1766059200000"
L3_BODY = b'{"message":{"type":"status-update","status":"ended","call":{"id":"call-l3"}}}'
L3_HEX = "6b8c44c80c80834fca9df4ac19dedd16b424bcef5b45ee76ebf26095b43d06d4"


class Spy:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    async def __call__(self, message: dict[str, Any]) -> dict[str, Any]:
        self.messages.append(message)
        return {"results": []}


class Result:
    def __init__(self, status: int, body: bytes, pulled: int, total: int) -> None:
        self.status = status
        self.body = body
        self.pulled = pulled
        self.total = total


def _sign(key: bytes, ts: str, body: bytes) -> str:
    return hmac.new(key, ts.encode("ascii") + b"." + body, hashlib.sha256).hexdigest()


def _headers(ts: str, sig: str, length: int | None) -> list[tuple[bytes, bytes]]:
    h = [
        (b"content-type", b"application/json"),
        (b"x-timestamp", ts.encode("latin-1")),
        (b"x-signature", sig.encode("latin-1")),
    ]
    if length is not None:
        h.append((b"content-length", str(length).encode("ascii")))
    return h


async def _asgi(
    app: Starlette,
    method: str,
    path: str,
    headers: list[tuple[bytes, bytes]],
    chunks: list[bytes],
) -> Result:
    """Drive the app once. Chunks are handed out lazily, one per receive()."""
    state = {"i": 0}
    status: list[int] = []
    body: list[bytes] = []

    async def receive() -> dict[str, Any]:
        i = state["i"]
        if i >= len(chunks):
            return {"type": "http.disconnect"}
        state["i"] = i + 1
        return {"type": "http.request", "body": chunks[i], "more_body": i + 1 < len(chunks)}

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            status.append(message["status"])
        elif message["type"] == "http.response.body":
            body.append(message.get("body", b""))

    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
        "scheme": "http", "path": path, "raw_path": path.encode("ascii"), "query_string": b"",
        "root_path": "", "headers": headers, "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8790),
    }
    await app(scope, receive, send)
    assert status, "the app sent no response"
    return Result(status[0], b"".join(body), state["i"], len(chunks))


async def _post_signed(
    app: Starlette, body: bytes, *, ts: str = str(NOW_MS), key: bytes = KEY, sig: str | None = None
) -> Result:
    s = _sign(key, ts, body) if sig is None else sig
    return await _asgi(app, "POST", ROUTE, _headers(ts, s, len(body)), [body])


@pytest.fixture
def spy() -> Spy:
    return Spy()


@pytest.fixture
def app(spy: Spy) -> Starlette:
    return build_app(VbcSettings(hmac_secret=KEY), spy, clock_ms=lambda: NOW_MS)


@pytest.fixture
def parse_spy(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[bytes]]:
    """Wraps vbc_listener.parse_strict; the app must resolve it through the module."""
    calls: list[bytes] = []
    real = vbc_listener.parse_strict

    def spy_parse(raw: bytes) -> dict[str, Any]:
        calls.append(raw)
        return real(raw)

    monkeypatch.setattr(vbc_listener, "parse_strict", spy_parse)
    yield calls


# ---------------------------------------------------------------- L1


def test_l1_route_table_has_exactly_one_post_route(app: Starlette) -> None:
    routes = list(app.routes)
    paths = [getattr(r, "path", r) for r in routes]
    assert len(routes) == 1, f"expected exactly one route, got {paths}"
    route = routes[0]
    assert isinstance(route, Route)
    assert route.path == ROUTE
    assert route.methods == {"POST"}


@pytest.mark.parametrize("method", ["GET", "POST"])
@pytest.mark.parametrize(
    "path",
    ["/", "/docs", "/openapi.json", "/synthetic/v1/voice/tool/book", "/dashboard",
     "/vbc/v1/vapi/x"],
)
async def test_l1_every_other_path_is_404(app: Starlette, spy: Spy, method: str, path: str) -> None:
    control = await _post_signed(app, MINIMAL)
    assert control.status == 200, f"control: the real route must answer 200, got {control.status}"
    calls_before = len(spy.messages)
    body = MINIMAL if method == "POST" else b""
    r = await _asgi(app, method, path, _headers(str(NOW_MS), _sign(KEY, str(NOW_MS), body),
                                                len(body)), [body])
    assert r.status == 404, f"{method} {path}: {r.status}"
    assert len(spy.messages) == calls_before


# ---------------------------------------------------------------- L2

FORBIDDEN = (
    "haloflow.main", "haloflow.synthetic.app", "haloflow.synthetic.staff_routes",
    "haloflow.synthetic.fax_staff_routes", "haloflow.synthetic.ui", "haloflow.synthetic.sim_ui",
)
FORBIDDEN_PREFIXES = ("haloflow.modules.",)  # the dashboard routers live there

_DETECT = f"""
import json, sys
FORBIDDEN = {FORBIDDEN!r}
PREFIXES = {FORBIDDEN_PREFIXES!r}
def loaded():
    return sorted(m for m in sys.modules if m in FORBIDDEN or m.startswith(PREFIXES))
"""

_CHILD = _DETECT + """
from haloflow.m05 import vbc_listener as L
async def h(m):
    return {}
app = L.build_app(L.VbcSettings(hmac_secret=b"k"), h, clock_ms=lambda: 0)
paths = [getattr(r, "path", None) for r in app.routes]
print(json.dumps({"paths": paths, "forbidden": loaded()}))
"""

_CONTROL = _DETECT + """
import haloflow.synthetic.app
print(json.dumps({"forbidden": loaded()}))
"""


def _child(code: str) -> dict[str, Any]:
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, f"child failed: {r.stderr[-2000:]}"
    out: dict[str, Any] = json.loads(r.stdout.strip().splitlines()[-1])
    return out


def test_l2_import_graph_excludes_app_dashboard_and_staff_modules() -> None:
    out = _child(_CHILD)
    assert out["paths"] == [ROUTE], f"the built app must be the real one: {out['paths']}"
    assert out["forbidden"] == [], out["forbidden"]


def test_l2_control_detector_sees_the_synthetic_app() -> None:
    """Control (passes at red): the detector reports a forbidden import when there is one."""
    out = _child(_CONTROL)
    assert "haloflow.synthetic.app" in out["forbidden"]
    assert "haloflow.synthetic.staff_routes" in out["forbidden"]


# ---------------------------------------------------------------- L3


def test_l3_vector_constants_are_self_consistent() -> None:
    """Guards the literal constants only (passes at red): the hex is 64 lowercase hex chars and
    the signed message is the 91 bytes the openssl file held."""
    assert len(L3_HEX) == 64
    assert set(L3_HEX) <= set("0123456789abcdef")
    assert len(L3_TS.encode("ascii") + b"." + L3_BODY) == 91


async def test_l3_known_answer_vector_accepted_through_the_app(spy: Spy) -> None:
    app = build_app(VbcSettings(hmac_secret=L3_KEY), spy, clock_ms=lambda: int(L3_TS))
    r = await _asgi(app, "POST", ROUTE, _headers(L3_TS, L3_HEX, len(L3_BODY)), [L3_BODY])
    assert r.status == 200, r.status
    assert spy.messages == [json.loads(L3_BODY)["message"]]


def test_l3_known_answer_vector_accepted_by_verify() -> None:
    """SCAFFOLDING at red: verify() raises NotImplementedError."""
    assert verify(L3_KEY, L3_TS, L3_BODY, L3_HEX, int(L3_TS)) is True


# ---------------------------------------------------------------- L4


def _l4_cases() -> list[tuple[str, str, bytes]]:
    ts = str(NOW_MS)
    good = _sign(KEY, ts, MINIMAL)
    changed = MINIMAL.replace(b"call-1", b"call-2")
    return [
        ("wrong-key", _sign(b"another-key", ts, MINIMAL), MINIMAL),
        ("one-byte-changed", good, changed),
        ("uppercase", good.upper(), MINIMAL),
        ("leading-space", " " + good, MINIMAL),
        ("trailing-space", good + " ", MINIMAL),
        ("other-timestamp", _sign(KEY, str(NOW_MS - 1), MINIMAL), MINIMAL),
        # v1r27 (green fault campaign M01e): only the LAST hex digit differs, so a comparison
        # of any prefix of the signature cannot accept it
        ("last-hex-changed", good[:-1] + ("1" if good[-1] == "0" else "0"), MINIMAL),
    ]


@pytest.mark.parametrize("case", _l4_cases(), ids=lambda c: c[0])
async def test_l4_bad_signature_is_401_without_parse(
    app: Starlette, spy: Spy, parse_spy: list[bytes], case: tuple[str, str, bytes]
) -> None:
    _, sig, body = case
    assert len(body) == len(MINIMAL)
    r = await _post_signed(app, body, sig=sig)
    assert r.status == 401, r.status
    assert parse_spy == [], "parse ran before the HMAC check"
    assert spy.messages == [], "the handler ran on an unauthenticated body"


def _l4b_cases() -> list[tuple[str, list[tuple[bytes, bytes]]]]:
    ts = str(NOW_MS)
    good = _sign(KEY, ts, MINIMAL).encode("ascii")
    ct = (b"content-type", b"application/json")
    cl = (b"content-length", str(len(MINIMAL)).encode("ascii"))
    return [
        ("no-signature", [ct, (b"x-timestamp", ts.encode()), cl]),
        ("no-timestamp", [ct, (b"x-signature", good), cl]),
        ("neither", [ct, cl]),
        ("empty-signature", [ct, (b"x-timestamp", ts.encode()), (b"x-signature", b""), cl]),
        ("empty-timestamp", [ct, (b"x-timestamp", b""), (b"x-signature", good), cl]),
        ("duplicate-signature-bad-first", [ct, (b"x-timestamp", ts.encode()),
                                           (b"x-signature", b"0" * 64), (b"x-signature", good),
                                           cl]),
        ("duplicate-signature-bad-last", [ct, (b"x-timestamp", ts.encode()),
                                          (b"x-signature", good), (b"x-signature", b"0" * 64),
                                          cl]),
        ("duplicate-timestamp", [ct, (b"x-timestamp", ts.encode()), (b"x-timestamp", ts.encode()),
                                 (b"x-signature", good), cl]),
    ]


@pytest.mark.parametrize("case", _l4b_cases(), ids=lambda c: c[0])
async def test_l4b_missing_empty_or_repeated_auth_headers_are_401_without_parse(
    app: Starlette, spy: Spy, parse_spy: list[bytes],
    case: tuple[str, list[tuple[bytes, bytes]]],
) -> None:
    """L4b (Codex 64ad70ea: M01 names missing signatures). A request whose signature or timestamp
    header is absent, empty or repeated is 401; the parser and the handler are never reached.
    The control (the same body, both headers once) must be 200 first, so a missing route fails
    the control. Red cause: the stub app has no route, the control gets 404."""
    control = await _post_signed(app, MINIMAL)
    assert control.status == 200, f"control: the real route must answer 200, got {control.status}"
    parse_spy.clear()
    before = len(spy.messages)
    _, headers = case
    r = await _asgi(app, "POST", ROUTE, headers, [MINIMAL])
    assert r.status == 401, r.status
    assert parse_spy == [], "parse ran before the authentication check"
    assert len(spy.messages) == before, "the handler ran on an unauthenticated body"


# ---------------------------------------------------------------- L5


@pytest.mark.parametrize("delta", [WINDOW_MS, -WINDOW_MS, 0])
async def test_l5_timestamp_inside_window_accepted(app: Starlette, spy: Spy, delta: int) -> None:
    r = await _post_signed(app, MINIMAL, ts=str(NOW_MS + delta))
    assert r.status == 200, r.status
    assert len(spy.messages) == 1


@pytest.mark.parametrize(
    "ts",
    [str(NOW_MS + WINDOW_MS + 1), str(NOW_MS - WINDOW_MS - 1), str(NOW_MS // 1000),
     "17660592000a0", "-766059200000", "+766059200000", " 766059200000", "1766059200000.0"],
)
async def test_l5_timestamp_outside_window_or_malformed_refused(
    app: Starlette, spy: Spy, parse_spy: list[bytes], ts: str
) -> None:
    r = await _post_signed(app, MINIMAL, ts=ts)
    assert r.status == 401, f"{ts!r}: {r.status}"
    assert parse_spy == []
    assert spy.messages == []


# ---------------------------------------------------------------- L6


async def test_l6_oversize_streamed_body_with_understated_length_is_413_early(
    app: Starlette, spy: Spy, parse_spy: list[bytes]
) -> None:
    chunk = b" " * 1024
    chunks = [chunk] * 200  # 200 KiB, declared as 10 bytes
    ts = str(NOW_MS)
    r = await _asgi(app, "POST", ROUTE, _headers(ts, "0" * 64, 10), chunks)
    assert r.status == 413, r.status
    assert r.pulled < r.total, f"the whole stream was read ({r.pulled}/{r.total} chunks)"
    assert r.pulled <= MAX_BODY // len(chunk) + 2, f"read {r.pulled} KiB past a 64 KiB cap"
    assert parse_spy == []
    assert spy.messages == []


async def test_l6_exactly_max_body_is_not_413(app: Starlette, spy: Spy) -> None:
    """Boundary: a signed body of exactly MAX_BODY bytes passes the cap (then strict JSON)."""
    pad = MAX_BODY - len(b'{"message":{"type":"status-update","p":""}}')
    body = b'{"message":{"type":"status-update","p":"' + b"x" * pad + b'"}}'
    assert len(body) == MAX_BODY
    r = await _post_signed(app, body)
    assert r.status == 200, r.status


# ---------------------------------------------------------------- L7


@pytest.mark.parametrize(
    "body",
    [
        b'{"message":{"type":"status-update"},"message":{"type":"tool-calls"}}',
        b'{"message":{"type":"status-update","type":"tool-calls"}}',
        b'{"message":{"type":"status-update","x":NaN}}',
        b'{"message":{"type":"status-update","x":Infinity}}',
        b'{"message":{"type":"status-update","x":-Infinity}}',
        b'[{"message":{"type":"status-update"}}]',
        b'{"other":{"type":"status-update"}}',
        b'{"message":"status-update"}',
        b"not json",
    ],
    ids=["dup-top", "dup-nested", "nan", "inf", "neg-inf", "array", "no-message",
         "message-not-object", "garbage"],
)
async def test_l7_strict_json_after_auth_is_400(
    app: Starlette, spy: Spy, parse_spy: list[bytes], body: bytes
) -> None:
    r = await _post_signed(app, body)
    assert r.status == 400, r.status
    assert parse_spy == [body], "parse must run exactly once, after the HMAC check"
    assert spy.messages == []


async def test_l7_valid_minimal_body_is_200(
    app: Starlette, spy: Spy, parse_spy: list[bytes]
) -> None:
    r = await _post_signed(app, MINIMAL)
    assert r.status == 200, r.status
    assert parse_spy == [MINIMAL]
    assert spy.messages == [json.loads(MINIMAL)["message"]]
    assert json.loads(r.body) == {"results": []}
