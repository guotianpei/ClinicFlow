"""B11 FB-A route rows through the REAL synthetic ASGI app (RED BY DESIGN).

Contract v1r2 sections 4.3 and 5.0 steps 1-2, rows FBA-14 (route), FBA-16 (route 404) and the
route error mapping. Same harness as test_el3b_routes_postgres: the actual
`create_synthetic_app` (Host, Origin, media type, CSRF guards) over a TEST lifecycle whose
services are the real FB tenant runtime (fb_a_support.FbInstall, t260).

Additional pins (synthetic only):
- `SyntheticServices` gains `feedback: Any = None` (the FB profile's FeedbackService; every
  other profile: None). With `feedback=None` the feedback route is not served (404).
- `POST /synthetic/v1/feedback`, JSON body = the client submission (section 2). Route step 2
  is the fresh two-step standing resolve of `services.staff_id`; without
  `m05.feedback.submit` -> 403 and the service is never called.
- Responses: 200 {"status", "ack", "simulated": true}; FeedbackRefused(code) -> 400
  {"code": code} for MALFORMED / SENSITIVE_TEXT / COMMENT_INVALID / TOKEN_INVALID /
  SUBJECT_INVALID, 403 {"code": "STANDING_REFUSED"}, 409 {"code": "KEY_CONFLICT"};
  FeedbackCommitUnknown -> 503 {"status": "uncertain"}.
- No staff read route: GET /synthetic/v1/feedback and GET /synthetic/v1/feedback/<uuid> -> 404.

Red class: A. Every FB row installs through fb.fresh (include_fb absent at the baseline).
"""

from __future__ import annotations

import json
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import fb_a_support as fb
import pytest

_SYNTHETIC = Path(__file__).resolve().parents[1] / "synthetic"
if str(_SYNTHETIC) not in sys.path:
    sys.path.insert(0, str(_SYNTHETIC))

import b3b_support as bb  # noqa: E402

pytestmark = pytest.mark.postgres

TOKEN = "t" * 48
ROUTE = "/synthetic/v1/feedback"


@pytest.fixture
def inst(request: Any, m02_ids: Any, m05_reset: Any) -> Iterator[Any]:
    yield from fb.fresh(request, m02_ids, m05_reset, label="routes")


class _Lifecycle:
    state = "RUNNING"
    admission_open = True
    stop_code = None
    csrf_token = TOKEN

    def __init__(self, services: Any) -> None:
        self.services = services

    def http_enter(self) -> bool:
        return True

    def http_leave(self) -> None:
        return None


class _Spy:
    """Wraps the FeedbackService: counts calls (the 'service never called' oracle)."""

    def __init__(self, inner: Any) -> None:
        self.inner, self.calls = inner, 0

    async def submit(self, ctx: Any, body: Any) -> Any:
        self.calls += 1
        return await self.inner.submit(ctx, body)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


def _app(inst: Any, rt: Any, sid: str, *, feedback: Any) -> Any:
    from haloflow.m01.staff.service import StaffService
    from haloflow.synthetic.app import create_synthetic_app
    from haloflow.synthetic.wiring import SyntheticServices

    services = SyntheticServices(resolver=rt.resolver, staff=StaffService(rt.gateway), m05=None,
                                 gateway=rt.gateway, tenant_id=inst.tenant_id, staff_id=sid,
                                 feedback=feedback)
    return create_synthetic_app(lifecycle=_Lifecycle(services), bind=bb.BIND)  # type: ignore[arg-type]


def _call(inst: Any, sid: str, method: str, target: str, body: Any = None, *,
          feedback: bool = True, headers: Any = None) -> tuple[Any, int]:
    async def go() -> tuple[Any, int]:
        async with fb.runtime(inst) as rt:
            spy = _Spy(fb.service(rt)) if feedback else None
            app = _app(inst, rt, sid, feedback=spy)
            if method == "GET":
                got = await bb.asgi(app, "GET", target, headers=bb.get_headers())
            else:
                got = await bb.asgi(app, "POST", target,
                                    headers=headers or bb.post_headers(TOKEN),
                                    body=json.dumps(body).encode())
            return got, (spy.calls if spy is not None else 0)

    result: tuple[Any, int] = fb.run(go())
    return result


@pytest.fixture
def base(request: Any, m02_ids: Any, m05_reset: Any) -> Iterator[Any]:
    yield from fb.fresh(request, m02_ids, m05_reset, fb=False, label="routes-base")


def test_fba_cr0_harness_control_on_t254(base: Any) -> None:
    """CONTROL (passes at red): the same lifecycle / app / gate over the t254 install with the
    EXISTING SyntheticServices fields; the session route serves, the feedback route is absent."""
    from haloflow.m01.staff.service import StaffService
    from haloflow.synthetic.app import create_synthetic_app
    from haloflow.synthetic.wiring import SyntheticServices

    sid = fb.staff(base, "act")

    async def go() -> tuple[int, int]:
        async with fb.runtime(base) as rt:
            services = SyntheticServices(resolver=rt.resolver, staff=StaffService(rt.gateway),
                                         m05=None, gateway=rt.gateway,
                                         tenant_id=base.tenant_id, staff_id=sid)
            app = create_synthetic_app(lifecycle=_Lifecycle(services),  # type: ignore[arg-type]
                                       bind=bb.BIND)
            session = await bb.asgi(app, "GET", "/synthetic/session", headers=bb.get_headers())
            post = await bb.asgi(app, "POST", ROUTE, headers=bb.post_headers(TOKEN),
                                 body=json.dumps(fb.body("works")).encode())
            return session.status, post.status

    assert fb.run(go()) == (200, 404)


@pytest.mark.parametrize("standing", sorted(fb.STANDINGS))
def test_fba14r_route_standing(inst: Any, standing: str) -> None:
    sid = fb.staff(inst, standing)
    got, calls = _call(inst, sid, "POST", ROUTE, fb.body("works"))
    if standing in fb.SUBMITS:
        assert got.status == 200, (got.status, got.raw[:200])
        assert (got.json["status"], got.json["simulated"]) == ("received", True)
        assert fb.n_feedback(inst) == 1 and calls == 1
    else:
        assert got.status == 403, (got.status, got.raw[:200])
        assert calls == 0 and fb.n_feedback(inst) == 0


def test_fba14r_unknown_principal_403(inst: Any) -> None:
    got, calls = _call(inst, str(uuid.uuid4()), "POST", ROUTE, fb.body("works"))
    assert got.status == 403 and calls == 0 and fb.n_feedback(inst) == 0


def test_fba14r_csrf_missing_403_service_not_called(inst: Any) -> None:
    sid = fb.staff(inst, "act")
    headers = [h for h in bb.post_headers(TOKEN) if h[0] != bb.CSRF_HEADER]
    got, calls = _call(inst, sid, "POST", ROUTE, fb.body("works"), headers=headers)
    assert got.status == 403 and calls == 0 and fb.n_feedback(inst) == 0


@pytest.mark.parametrize("target", [ROUTE, f"{ROUTE}/{uuid.uuid4()}"])
def test_fba14r_no_staff_read_route(inst: Any, target: str) -> None:
    sid = fb.staff(inst, "everything")
    got, _ = _call(inst, sid, "GET", target)
    assert got.status == 404, (got.status, got.raw[:200])


def test_fba16r_route_404_without_feedback_service(inst: Any) -> None:
    sid = fb.staff(inst, "act")
    got, _ = _call(inst, sid, "POST", ROUTE, fb.body("works"), feedback=False)
    assert got.status == 404 and fb.n_feedback(inst) == 0


def test_fba_route_error_mapping(inst: Any) -> None:
    sid = fb.staff(inst, "act")
    bad = {**fb.body("works"), "events": []}
    got, _ = _call(inst, sid, "POST", ROUTE, bad)
    assert (got.status, got.json["code"]) == (400, "MALFORMED")
    key = str(uuid.uuid4())
    first, _ = _call(inst, sid, "POST", ROUTE, fb.body("works", key=key))
    assert first.status == 200
    again, _ = _call(inst, sid, "POST", ROUTE, fb.body("works", key=key))
    assert (again.status, again.json["status"]) == (200, "replayed")
    conflict, _ = _call(inst, sid, "POST", ROUTE, fb.body("missing", key=key))
    assert (conflict.status, conflict.json["code"]) == (409, "KEY_CONFLICT")
    assert fb.n_feedback(inst) == 1
