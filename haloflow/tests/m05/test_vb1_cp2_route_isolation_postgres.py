"""SUPPLEMENTAL CP2 evidence (NOT a frozen VB1 test; Codex CP2 design ALIGN 74ddd8a8, F2): HTTP
route isolation for the CP2 routes while the five frozen
`test_vb1_ingress_postgres.py::test_vb1_t27_http_clinic_b_credential_with_clinic_a_ids` rows stay
SKELETON-BLOCKED until CP3 (their setup needs a real offer). This file does not claim those rows
passed and does not replace them.

Per route (lookup, verify, decline, handoff, end): a clinic A session reached over HTTP (open,
lookup, verify; no offer needed); the route-valid body naming it is sent with clinic B's
credential and line -> 404 SESSION_NOT_FOUND, zero adapter calls, and no clinic A or clinic B row
changes; then the identical body with clinic A's credential (positive control) -> 200.
Availability and book (authentication gate live from CP2): the clinic B request is 404 with no
change; the own-clinic request gets PAST the gate (not 401/403/404; 501 until CP3/CP4).
SYNTHETIC ONLY.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
import test_vb1_postgres as base
import vb1_http as http
import vb1_support as v
import vb1_world as w

pytestmark = pytest.mark.postgres

install, sim, clock, svc = base.install, base.sim, base.clock, base.svc

_CP2_ROUTES = ("lookup", "verify", "decline", "handoff", "end")
_GATED_LATER = ("availability", "book")
_OFFER = {"handle": "h" * 43, "visit_type_id": "VT-1", "provider_id": "PR-1",
          "department_id": "D-NY", "location_id": "L-1", "slot_ref": "SLOT-NY-0001",
          "start_utc": "2027-03-15T14:30:00Z", "end_utc": "2027-03-15T15:00:00Z"}


async def _verified_over_http(app: Any) -> str:
    r = await http.apost(app, "session", http.payload("session", ""))
    assert r.status_code == 200, r.text
    sid = str(r.json()["session_id"])
    for route in ("lookup", "verify"):
        r = await http.apost(app, route, http.payload(route, sid))
        assert r.status_code == 200, (route, r.text)
    assert r.json()["kind"] == "VERIFIED", r.text
    return sid


def _snap(inst: Any) -> dict[str, Any]:
    return {c: w.snapshot(inst, c) for c in (v.CLINIC_A, v.CLINIC_B)}


@pytest.mark.parametrize("route", _CP2_ROUTES + _GATED_LATER)
def test_vb1_cp2_supplemental_route_isolation(install: v.VB1Install, svc: Any, sim: Any,
                                              route: str) -> None:
    async def go() -> tuple[httpx.Response, httpx.Response]:
        app = http.app_for(svc)
        sid_a = await _verified_over_http(app)
        body_a = http.payload(route, sid_a, _OFFER)
        before, calls = _snap(install), dict(sim.calls)
        foreign = await http.apost(app, route, body_a, cred="CRED-B", line="LINE-B1")
        assert _snap(install) == before, f"{route} with CRED-B changed rows"
        assert dict(sim.calls) == calls, f"{route} with CRED-B reached the adapter"
        own = await http.apost(app, route, body_a)
        return foreign, own

    foreign, own = asyncio.run(go())
    assert http.kind(foreign) == (404, "SESSION_NOT_FOUND"), foreign.text
    if route in _CP2_ROUTES:
        assert own.status_code == 200, own.text
    else:  # past the gate: the route's own work is a later checkpoint
        assert own.status_code not in (401, 403, 404), own.text
