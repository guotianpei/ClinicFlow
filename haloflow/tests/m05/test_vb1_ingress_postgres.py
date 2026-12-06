"""VB1 HTTP ingress (R1, R2, R14) through the REAL unmounted router over a REAL t238 tenant:
T01, T01b, T02, T02b, T02c, T03 at the routes, T27 (routes part), strict JSON and body cap.

Path note: v1r5 section 8 names `tests/synthetic/test_vb1_ingress_postgres.py`; the row lives
in tests/m05 because the VB1 install fixtures (`m02_ids`, `m05_reset`) are tests/m05 conftest
fixtures. Disclosed in the CP0 packet.

CP0 classification: every row is SKELETON-BLOCKED (the router returns 501). Deciding
assertions: the HTTP status and `kind`, and `sessions_count` / `assert_session` (live: the
control below and test_vb1_checkers_postgres.py).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import httpx
import pytest
import test_vb1_postgres as base
import vb1_support as v
from fastapi import FastAPI

from haloflow.synthetic.vb_wiring import BODY_CAP, CALLED_LINE_HEADER, PREFIX

pytestmark = pytest.mark.postgres

install, sim, clock, svc = base.install, base.sim, base.clock, base.svc
P1_PHONE, sessions_count = base.P1_PHONE, base.sessions_count


def _call(service: Any, route: str, payload: Any, *, cred: str | None = "CRED-A",
          line: str | None = "LINE-A1", raw: bytes | None = None) -> httpx.Response:
    from haloflow.synthetic.vb_wiring import create_vb_ingress_router

    app = FastAPI()
    app.include_router(create_vb_ingress_router(service))
    headers = {"content-type": "application/json"}
    if cred is not None:
        headers["authorization"] = "Bearer " + v.TOKENS.get(cred, cred)
    if line is not None:
        headers[CALLED_LINE_HEADER] = line
    content = raw if raw is not None else json.dumps(payload).encode()

    async def go() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://vb1.test") as c:
            return await c.post(f"{PREFIX}/{route}", content=content, headers=headers)

    return asyncio.run(go())


def _kind(resp: httpx.Response) -> tuple[int, str]:
    data = resp.json()
    return resp.status_code, str(data.get("kind", data.get("error")))


def _open(service: Any, cred: str = "CRED-A", line: str = "LINE-A1") -> str:
    resp = _call(service, "session", {"provider_call_id": f"call-{uuid.uuid4().hex[:12]}"},
                 cred=cred, line=line)
    assert resp.status_code == 200, resp.text
    return str(resp.json()["session_id"])


def test_vb1_ctl_ingress_harness_and_sessions_count(install: v.VB1Install, svc: Any) -> None:
    """(d)/(c) control: the HTTP harness reaches the router (a non-route is 404 or 405, not
    501), and `sessions_count` moves with real rows."""
    from haloflow.synthetic.vb_wiring import create_vb_ingress_router

    app = FastAPI()
    app.include_router(create_vb_ingress_router(svc))

    async def go() -> int:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://vb1.test") as c:
            return (await c.get(f"{PREFIX}/session")).status_code

    assert asyncio.run(go()) in (404, 405)
    assert sessions_count(install) == 0
    v.owner_insert_session(install, "VERIFIED")
    assert sessions_count(install) == 1


@pytest.mark.parametrize("which", ["none", "wrong", "expired", "rotated_out"])
def test_vb1_t01_http_bad_credential_is_401(install: v.VB1Install, svc: Any,
                                            clock: v.FakeClock, which: str) -> None:
    cred: str | None = {"none": None, "wrong": "not-a-token", "expired": "CRED-A-OLD",
                        "rotated_out": "CRED-A-OLD"}[which]
    line = "LINE-A2" if which == "rotated_out" else "LINE-A1"
    if which in ("expired", "rotated_out"):
        clock.now = clock.now.replace(year=2027, month=7)
    resp = _call(svc, "session", {"provider_call_id": "call-h01"}, cred=cred, line=line)
    assert _kind(resp) == (401, "UNAUTHENTICATED"), resp.text
    assert sessions_count(install) == 0


def test_vb1_t01b_http_previous_credential_before_expiry(install: v.VB1Install,
                                                         svc: Any) -> None:
    resp = _call(svc, "session", {"provider_call_id": "call-h01b"}, cred="CRED-A-OLD",
                 line="LINE-A2")
    assert resp.status_code == 200, resp.text
    assert sessions_count(install) == 1


def test_vb1_t02_http_body_clinic_differs(install: v.VB1Install, svc: Any) -> None:
    resp = _call(svc, "session", {"provider_call_id": "call-h02", "clinic_id": v.CLINIC_B})
    assert _kind(resp) == (403, "CLINIC_MISMATCH"), resp.text
    assert sessions_count(install) == 0


@pytest.mark.parametrize("line", [None, "LINE-UNKNOWN", "LINE-B1", "LINE-A2"])
def test_vb1_t02b_t02c_http_line(install: v.VB1Install, svc: Any, line: str | None) -> None:
    resp = _call(svc, "session", {"provider_call_id": "call-h02b"}, line=line)
    assert resp.status_code in (401, 403) and _kind(resp)[1] in (
        "UNKNOWN_LINE", "LINE_NOT_PERMITTED"), resp.text
    assert sessions_count(install) == 0


@pytest.mark.parametrize("which", ["foreign", "unknown", "malformed"])
def test_vb1_t03_http_session(install: v.VB1Install, svc: Any, which: str) -> None:
    other = _open(svc, "CRED-B", "LINE-B1")
    sid = {"foreign": other, "unknown": str(uuid.uuid4()), "malformed": "not-a-uuid"}[which]
    resp = _call(svc, "lookup", {"session_id": sid, "phone": P1_PHONE})
    assert _kind(resp) == (404, "SESSION_NOT_FOUND"), resp.text
    v.assert_session(install, other, status="OPEN")


@pytest.mark.parametrize("problem", ["not_json", "not_object", "too_large", "unknown_key"])
def test_vb1_http_strict_json_and_body_cap(install: v.VB1Install, svc: Any,
                                           problem: str) -> None:
    raw = {"not_json": b"{nope", "not_object": b"[1, 2]",
           "too_large": json.dumps({"provider_call_id": "x" * (BODY_CAP + 1)}).encode(),
           "unknown_key": b'{"provider_call_id": "call-h", "extra": 1}'}[problem]
    resp = _call(svc, "session", None, raw=raw)
    want = 413 if problem == "too_large" else 400
    assert resp.status_code == want and _kind(resp)[1] == "BAD_REQUEST", resp.text
    assert sessions_count(install) == 0


@pytest.mark.parametrize("route", ["lookup", "verify", "availability", "book", "handoff",
                                   "end"])
def test_vb1_t27_http_clinic_b_credential_with_clinic_a_ids(install: v.VB1Install, svc: Any,
                                                            route: str) -> None:
    sid_a = _open(svc)
    before = v.session_row(install, sid_a)
    payload: dict[str, Any] = {"session_id": sid_a, "phone": P1_PHONE, "dob": "1970-01-01",
                               "visit_type_id": "VT-1", "client_op_id": "op-x",
                               "offer_handle": "h" * 32, "slot_ref": "SLOT-NY-0001",
                               "reason": "staff_request", "kind": "done"}
    resp = _call(svc, route, payload, cred="CRED-B", line="LINE-B1")
    assert _kind(resp) == (404, "SESSION_NOT_FOUND"), resp.text
    assert v.session_row(install, sid_a) == before  # clinic A rows unchanged
    v.assert_items(install, sid_a, set())
