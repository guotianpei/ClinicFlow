"""SUPPLEMENTAL CP2 v1r1 evidence (NOT a frozen VB1 test), Codex CP2 review F2: the 16 KiB
body cap is enforced on the STREAM with a running count, whatever Content-Length says. The real
ingress router is driven through raw ASGI so the number of `receive` calls is observable; the
service is a stub that records calls (a refused body never reaches it). SYNTHETIC ONLY.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from fastapi import FastAPI

from haloflow.synthetic.vb_wiring import BODY_CAP, CALLED_LINE_HEADER, PREFIX

CHUNK = 8 * 1024


class _Stub:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def open_session(self, *a: Any, **kw: Any) -> Any:
        self.calls.append("open_session")
        from haloflow.m05.vb_booking import Reply

        return Reply(200, "SESSION_OPEN", json.dumps({"kind": "SESSION_OPEN"}))


def _app(stub: _Stub) -> FastAPI:
    from haloflow.synthetic.vb_wiring import create_vb_ingress_router

    app = FastAPI()
    app.include_router(create_vb_ingress_router(stub))
    return app


def _drive(chunks: list[bytes], content_length: int | None) -> tuple[int, int, bytes, _Stub]:
    """POST /session with `chunks` as separate ASGI body messages; returns (status, receive
    calls made, response body, stub)."""
    stub = _Stub()
    app = _app(stub)
    headers = [(b"authorization", b"Bearer CRED-A"), (CALLED_LINE_HEADER.encode(), b"LINE-A1"),
               (b"content-type", b"application/json")]
    if content_length is not None:
        headers.append((b"content-length", str(content_length).encode()))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
             "method": "POST", "scheme": "http", "path": f"{PREFIX}/session",
             "raw_path": f"{PREFIX}/session".encode(), "query_string": b"", "headers": headers,
             "client": ("127.0.0.1", 1), "server": ("vb1.test", 80)}
    received = 0
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        nonlocal received
        received += 1
        if received <= len(chunks):
            return {"type": "http.request", "body": chunks[received - 1],
                    "more_body": received < len(chunks)}
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    out = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return status, received, out, stub


def _valid_padded(size: int) -> bytes:
    """A valid session body of exactly `size` bytes (JSON whitespace padding)."""
    core = json.dumps({"provider_call_id": "call-1"}).encode()
    return core[:-1] + b" " * (size - len(core)) + core[-1:]


@pytest.mark.parametrize("content_length", [None, 10], ids=["no-length", "understated"])
def test_vb1_cp2r1_overflow_stops_before_later_chunks(content_length: int | None) -> None:
    chunks = [b" " * CHUNK for _ in range(8)]  # 64 KiB in 8 KiB chunks
    status, received, out, stub = _drive(chunks, content_length)
    assert status == 413, (status, out)
    # 16 KiB is reached after 2 chunks; the 3rd crosses the cap and nothing more is pulled
    assert received == BODY_CAP // CHUNK + 1, received
    assert stub.calls == []
    assert b"CRED" not in out and b"LINE" not in out and b"   " not in out


@pytest.mark.parametrize("content_length", [None, "exact"], ids=["no-length", "declared"])
def test_vb1_cp2r1_exactly_at_cap_is_accepted(content_length: str | None) -> None:
    data = _valid_padded(BODY_CAP)
    assert len(data) == BODY_CAP
    chunks = [data[i:i + CHUNK] for i in range(0, len(data), CHUNK)]
    status, _received, out, stub = _drive(chunks, None if content_length is None else len(data))
    assert status == 200, (status, out)
    assert stub.calls == ["open_session"]


def test_vb1_cp2r1_one_byte_over_cap_is_refused() -> None:
    data = _valid_padded(BODY_CAP + 1)
    chunks = [data[i:i + CHUNK] for i in range(0, len(data), CHUNK)]
    status, _received, out, stub = _drive(chunks, None)
    assert status == 413, (status, out)
    assert stub.calls == []


def test_vb1_cp2r1_declared_oversize_fast_rejection_reads_nothing() -> None:
    status, received, _out, stub = _drive([b" " * CHUNK], BODY_CAP + 1)
    assert status == 413 and received == 0 and stub.calls == [], (status, received)
