"""VB1 HTTP ingress (R1, R2, R14) through the REAL unmounted router over a REAL t238 tenant:
T01, T01b, T02, T02b, T02c, T03 at the routes, T27 (routes part), strict JSON and body cap,
bad credential on every route, and T26 log safety through the real ingress (Codex CP0 F7).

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
import logging
import uuid
from typing import Any

import httpx
import pytest
import test_vb1_postgres as base
import vb1_http as http
import vb1_support as v
from fastapi import FastAPI

from haloflow.synthetic.vb_wiring import BODY_CAP, CALLED_LINE_HEADER, PREFIX, ROUTES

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


@pytest.mark.parametrize(("line", "status", "kind"), [
    (None, 401, "UNKNOWN_LINE"), ("LINE-UNKNOWN", 401, "UNKNOWN_LINE"),
    ("LINE-B1", 403, "LINE_NOT_PERMITTED"), ("LINE-A2", 403, "LINE_NOT_PERMITTED")])
def test_vb1_t02b_t02c_http_line(install: v.VB1Install, svc: Any, line: str | None,
                                 status: int, kind: str) -> None:
    """Codex CP0 section 6 item 2: one mapping per case."""
    resp = _call(svc, "session", {"provider_call_id": "call-h02b"}, line=line)
    assert _kind(resp) == (status, kind), resp.text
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


@pytest.mark.parametrize("route", ROUTES)
def test_vb1_http_bad_credential_on_every_route_creates_nothing(install: v.VB1Install,
                                                                svc: Any, route: str) -> None:
    """Codex CP0 F1: all eight routes, route-valid bodies, wrong bearer: 401, no row change."""
    import vb1_world as w

    sid = v.owner_insert_session(install, "VERIFIED")
    offer = {"handle": "h" * 43, "visit_type_id": "VT-1", "provider_id": "PR-1",
             "department_id": "D-NY", "location_id": "L-1", "slot_ref": "SLOT-NY-0001",
             "start_utc": "2027-03-15T14:30:00Z", "end_utc": "2027-03-15T15:00:00Z"}
    before = w.snapshot(install, v.CLINIC_A)
    resp = _call(svc, route, http.payload(route, sid, offer), cred="not-a-token")
    assert _kind(resp) == (401, "UNAUTHENTICATED"), resp.text
    assert w.snapshot(install, v.CLINIC_A) == before


@pytest.mark.parametrize("route", [r for r in ROUTES if r != "session"])
def test_vb1_t27_http_clinic_b_credential_with_clinic_a_ids(install: v.VB1Install, svc: Any,
                                                            route: str) -> None:
    """Codex CP0 F1 / section 6 item 2: every session route incl. decline, a ROUTE-VALID body
    naming clinic A's real session (and, for book, its real live offer). With CRED-B: 404
    SESSION_NOT_FOUND and no clinic A row changes. Then the identical body with CRED-A (the
    positive control) is accepted."""
    import vb1_world as w

    async def go() -> tuple[httpx.Response, dict[str, list[str]], httpx.Response]:
        app = http.app_for(svc)
        sid_a, offer = await http.averified_with_offer(app)
        body_a = http.payload(route, sid_a, offer)
        before = w.snapshot(install, v.CLINIC_A)
        foreign = await http.apost(app, route, body_a, cred="CRED-B", line="LINE-B1")
        after = w.snapshot(install, v.CLINIC_A)
        assert after == before, f"{route} with CRED-B changed clinic A rows"
        own = await http.apost(app, route, body_a)
        return foreign, before, own

    foreign, _before, own = asyncio.run(go())
    assert _kind(foreign) == (404, "SESSION_NOT_FOUND"), foreign.text
    assert own.status_code == 200, own.text


# --- T26 (CP7): logs through the REAL ingress carry none of the R13 values ----------------------

#: distinctive synthetic sentinel patient (added to clinic A's simulator data for T26 only)
SENTINEL = {"patient_ref": "PREF-SENTINEL-7Q2", "phone": "+15550100777",
            "name": "Synthetic Sentinel Zqx", "dob": "1966-06-06"}
#: request-body sentinel: a provider_call_id value that must never be logged verbatim
CALL_SENTINEL = "call-sentinel-body-9xq"


def _record_text(records: list[logging.LogRecord]) -> str:
    """Everything a handler could emit: message, args, and every extra attribute."""
    return "\n".join(f"{r.getMessage()} {r.args!r} {r.__dict__!r}" for r in records)


def _assert_absent(text: str, forbidden: dict[str, str]) -> None:
    leaked = sorted(name for name, value in forbidden.items() if value and value in text)
    assert not leaked, f"forbidden values in logs: {leaked}"


def test_vb1_t26_control(caplog: pytest.LogCaptureFixture) -> None:
    """(c) capture + scanner control: a sentinel INJECTED through the loggers the ingress and
    booking paths use is captured by caplog at the level T26 sets, and the scanner reports it
    (message args, extras); a permitted UUID is not reported."""
    caplog.set_level(logging.DEBUG)
    forbidden = {"phone": SENTINEL["phone"], "op_ref": "f" * 32, "call": CALL_SENTINEL}
    logging.getLogger("haloflow.synthetic.vb_wiring").info("call %s", CALL_SENTINEL)
    logging.getLogger("haloflow.m05.vb_booking").debug("x", extra={"op": "f" * 32})
    logging.getLogger("haloflow.m05.vb_booking").warning("p %s", SENTINEL["phone"])
    with pytest.raises(AssertionError, match=r"\['call', 'op_ref', 'phone'\]"):
        _assert_absent(_record_text(caplog.records), forbidden)
    caplog.clear()
    logging.getLogger("haloflow.m05.vb_booking").info("session %s", uuid.uuid4())
    _assert_absent(_record_text(caplog.records), forbidden)


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_t26_logs_carry_no_forbidden_values(install: v.VB1Install, sim: Any,
                                                clock: v.FakeClock, profile: str,
                                                caplog: pytest.LogCaptureFixture) -> None:
    """R13 through HTTP: the raw bearer, the request body (incl. its sentinel call id), the
    handle, op_ref, patient values and the response body never reach a log record. Logging
    itself is not required (R13 permits codes/UUIDs); the capture is proven by the control."""
    from haloflow.synthetic.vb_scheduler_sim import SimPatient

    sim.clinics[v.CLINIC_A].patients[SENTINEL["patient_ref"]] = SimPatient(
        SENTINEL["patient_ref"], SENTINEL["phone"], SENTINEL["name"], SENTINEL["dob"])
    caplog.set_level(logging.DEBUG)
    service = v.service(install, sim, clock)

    async def go() -> tuple[str, dict[str, Any], httpx.Response]:
        app = http.app_for(service)
        r = await http.apost(app, "session", {"provider_call_id": CALL_SENTINEL})
        assert r.status_code == 200, r.text
        sid = str(r.json()["session_id"])
        await http.apost(app, "lookup", {"session_id": sid, "phone": SENTINEL["phone"]})
        r = await http.apost(app, "verify", {"session_id": sid, "dob": SENTINEL["dob"]})
        assert r.json()["kind"] == "VERIFIED", r.text
        r = await http.apost(app, "availability", http.payload("availability", sid))
        o = dict(r.json()["offers"][0])
        booked = await http.apost(app, "book", http.payload("book", sid, o))
        await http.apost(app, "handoff", http.payload("handoff", sid))
        await http.apost(app, "end", http.payload("end", sid))
        await v.sweepers(install, sim, clock).sweep_handoff()
        return sid, o, booked

    sid, o, booked = asyncio.run(go())
    op = v.ops_of(install, sid)[0]
    ref = str(v.q(install, "SELECT op_ref FROM {schema}.m05_vb_operations WHERE op_id = %s",
                  (op["op_id"],))[0][0])
    forbidden = {**SENTINEL, "call": CALL_SENTINEL, "handle": o["handle"],
                 "handle_sha256": v.sha(o["handle"]), "op_ref": ref,
                 "credential": v.TOKENS["CRED-A"],
                 "credential_sha256": v.sha(v.TOKENS["CRED-A"]),
                 "appointment_ref": str(op["appointment_ref"] or ""),
                 "body": booked.text}
    _assert_absent(_record_text(caplog.records), forbidden)
