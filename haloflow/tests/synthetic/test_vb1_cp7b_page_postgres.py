"""VB1 CP7b simulator page and routes on PostgreSQL 17 (one disposable cluster per row, the real
voice installer, lifecycle, gate and app). SYNTHETIC ONLY. RED BY DESIGN (tests only).

Design: claude_vb1-cp7b-design-v1r4-2026-12-11.md (ALIGNED, Codex 81e5e05f) section 5 (page and
routes) and 0 D7 (metric). Every production name used here is in the CP7b test API contract
(`vb_sim_page.read_metric` is added there under "Added by helper A"). Production modules are
imported inside each row. Every negative mutates the real request body or headers sent to the
served app; "zero ingress calls" is observed twice, independently: a TEST-SIDE spy on
`VoiceBookingService.open_session` (the first service call of every script) and the
`m05_vb_call_sessions` row count. Each refusal row ends with a positive control on the same
app, so the spy is never vacuous.

Row -> design section:
- page_json_valid_call_simulated ................ 5 (POST {"script","caller"}, SIMULATED)
- page_json_scripts_and_callers ................. 5 (S in SCRIPTS, C in {P1, P2, UNKNOWN})
- page_json_closed_validation_bad_request ....... 5 (extra/unknown keys, non-str, > 1 KiB ->
                                                    400 BAD_REQUEST, no echo, zero ingress)
- page_json_unknown_values_refused .............. 5 (S / C outside the closed sets)
- page_json_gate_negatives ...................... 5 (CSRF, origin, loopback Host)
- page_json_admission_and_drain ................. 5 (admission closed -> 503; in-flight call
                                                    drained before the stop completes)
- page_staff_page_get_simulated ................. 5 (staff page, SIMULATED, restart banner)
- page_form_post_positive ....................... 5 (UI_FORM_ROUTE += voice form)
- page_form_negatives ........................... 5 (same closed validation; CSRF, origin,
                                                    loopback, media)
- page_form_admission_closed .................... 5 (admission / drain)
- page_private_tool_prefix_absent ............... 0 D5, 5 (private ingress unserved)
- page_voice_routes_absent_other_profiles[*] .... 5 (absent from default/eligibility/fax)
- page_metric_scoped_schema_and_clinic .......... 0 D7 (attested schema + configured clinic;
                                                    rendered data-metric DOM values; stripped-page
                                                    control fails extraction)
- page_metric_unavailable_on_failed_read ........ 0 D7 (data-metric="unavailable", no counts)
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import b2_support as s
import b3a_support as b3
import b3b_support as bb
import b4_support as b4
import el4_support as e4
import pytest

pytestmark = pytest.mark.postgres

VOICE = "voice"
CLINIC = "syn-voice-clinic"
SIM_ROUTE = "/synthetic/v1/simulator/voice"
PAGE = "/synthetic/simulator/voice"
FORM = "/synthetic/simulator/ui/voice"
TOOL_PREFIX = "/synthetic/v1/voice/tool"
BAD = {"code": "BAD_REQUEST", "simulated": True}
CANARY = "ECHOCANARY7Q"
GOOD = {"script": "book_and_confirm", "caller": "P1"}


@pytest.fixture(autouse=True)
def _haloflow_loggers_enabled() -> Iterator[None]:
    manager = logging.Logger.manager
    names = [n for n, lg in list(manager.loggerDict.items())
             if (n == "haloflow" or n.startswith("haloflow."))
             and isinstance(lg, logging.Logger) and lg.disabled]
    for n in names:
        logging.getLogger(n).disabled = False
    try:
        yield
    finally:
        for n in names:
            logging.getLogger(n).disabled = True


@pytest.fixture
def pg(tmp_path: Path) -> Iterator[s.PgCluster]:
    import shutil

    with s.cluster(tmp_path) as c:
        yield c
    s.reap()
    shutil.rmtree(tmp_path / "pg", ignore_errors=True)


def run(coro: Any) -> Any:
    return asyncio.run(coro)


class IngressSpy:
    """TEST-SIDE spy: counts VoiceBookingService.open_session calls (behaviour unchanged)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from haloflow.m05 import vb_booking

        self.calls = 0
        real = vb_booking.VoiceBookingService.open_session
        spy = self

        async def open_session(svc: Any, *a: Any, **k: Any) -> Any:
            spy.calls += 1
            return await real(svc, *a, **k)

        monkeypatch.setattr(vb_booking.VoiceBookingService, "open_session", open_session)


def sessions(inst: b3.Install) -> int:
    return int(e4.q(inst, "SELECT count(*) FROM {s}.m05_vb_call_sessions")[0][0])


def voice_install(pg: s.PgCluster, tmp_path: Path) -> b3.Install:
    return e4.install(pg, tmp_path, VOICE)


async def post_json(app: Any, tok: str, raw: bytes, **kw: Any) -> bb.Resp:
    return await bb.asgi(app, "POST", SIM_ROUTE, headers=bb.post_headers(tok, **kw), body=raw)


def assert_simulated_ok(r: bb.Resp) -> None:
    assert r.status == 200, (r.status, r.raw[:300])
    bb.assert_labelled(r)
    assert r.json.get("mode") == "SIMULATED", r.json


def assert_refused(r: bb.Resp, status: int, code: str, *, canary: str = CANARY) -> None:
    assert r.status == status, (status, r.status, r.raw[:300])
    assert r.header(bb.LABEL_HEADER) == ["true"], r.headers
    assert canary.encode() not in r.raw, "refusal echoed the request"
    if r.raw[:1] == b"{":
        assert r.json.get("code") == code, r.json


async def positive_control(inst: b3.Install, app: Any, tok: str, spy: IngressSpy) -> None:
    """The same app, a valid body: exactly one ingress call and one session row (the spy and
    the row count observe the real path)."""
    calls, rows = spy.calls, sessions(inst)
    assert_simulated_ok(await post_json(app, tok, bb.jbody(GOOD)))
    assert (spy.calls, sessions(inst)) == (calls + 1, rows + 1)


# =========================================================================== JSON route

def test_cp7b_page_json_valid_call_simulated(pg: s.PgCluster, tmp_path: Path,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    """A. A valid body runs one scripted call in process through the private ingress: 200,
    labelled, mode SIMULATED, boundary restart; one session row finalized with outcome_mode
    SIMULATED; neither the voice token nor its hash appears in the response."""
    import hashlib

    inst = voice_install(pg, tmp_path)
    spy = IngressSpy(monkeypatch)

    async def body() -> None:
        async with e4.running(inst, profile=VOICE, app_name="cp7b-page-ok") as (lc, app):
            tok = await e4.token(app)
            r = await post_json(app, tok, bb.jbody(GOOD))
            assert_simulated_ok(r)
            assert r.json.get("boundary") == "restart", r.json
            assert spy.calls == 1
            rows = e4.q(inst, "SELECT clinic_id, outcome_mode FROM {s}.m05_vb_call_sessions")
            assert rows == [(CLINIC, "SIMULATED")], rows
            token = lc.voice.token
            assert type(token) is str and token
            assert token.encode() not in r.raw
            assert hashlib.sha256(token.encode()).hexdigest().encode() not in r.raw

    run(body())


def test_cp7b_page_json_scripts_and_callers(pg: s.PgCluster, tmp_path: Path,
                                           monkeypatch: pytest.MonkeyPatch) -> None:
    """A. Every script of vb_simulator.SCRIPTS with a caller of the closed set is accepted and
    labelled SIMULATED (the caller is resolved server-side; the body never names a phone)."""
    sim = s.mod("vb_simulator")
    inst = voice_install(pg, tmp_path)
    spy = IngressSpy(monkeypatch)
    pairs = [("book_and_confirm", "P2"), ("unknown_caller_handoff", "UNKNOWN"),
             ("decline", "P1")]
    assert sorted(p for p, _c in pairs) == sorted(sim.SCRIPTS)

    async def body() -> None:
        async with e4.running(inst, profile=VOICE, app_name="cp7b-page-scripts") as (_lc, app):
            tok = await e4.token(app)
            for n, (script, caller) in enumerate(pairs, start=1):
                r = await post_json(app, tok, bb.jbody({"script": script, "caller": caller}))
                assert_simulated_ok(r)
                assert spy.calls == n, (script, caller, spy.calls)

    run(body())


def _bad_bodies() -> list[tuple[str, bytes]]:
    big = json.dumps(GOOD).encode() + b" " * 1100           # valid JSON, only the size is wrong
    return [
        ("extra_key", bb.jbody({**GOOD, "x": CANARY})),
        ("unknown_key", bb.jbody({"script": "book_and_confirm", CANARY: "P1"})),
        ("missing_caller", bb.jbody({"script": "book_and_confirm"})),
        ("missing_script", bb.jbody({"caller": "P1"})),
        ("script_int", bb.jbody({"script": 1, "caller": "P1"})),
        ("script_null", bb.jbody({"script": None, "caller": "P1"})),
        ("caller_list", bb.jbody({"script": "book_and_confirm", "caller": ["P1", CANARY]})),
        ("caller_object", bb.jbody({"script": "book_and_confirm", "caller": {"p": CANARY}})),
        ("caller_bool", bb.jbody({"script": "book_and_confirm", "caller": True})),
        ("over_1kib", big),
        ("array", bb.jbody(["book_and_confirm", "P1", CANARY])),
        ("string", bb.jbody(CANARY)),
        ("not_json", b'{"script": "book_and_confirm", "caller": ' + CANARY.encode()),
        ("empty", b""),
    ]


def test_cp7b_page_json_closed_validation_bad_request(pg: s.PgCluster, tmp_path: Path,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    """A. Exactly {"script","caller"}: every extra / unknown / missing key, non-str value,
    non-object or > 1 KiB body -> 400 {"code":"BAD_REQUEST","simulated":true}, the request
    never echoed, zero ingress calls and zero session rows. Each case asserts at its own step;
    a valid body on the same app then makes exactly one call."""
    inst = voice_install(pg, tmp_path)
    spy = IngressSpy(monkeypatch)
    assert len(_bad_bodies()[9][1]) > 1024

    async def body() -> None:
        async with e4.running(inst, profile=VOICE, app_name="cp7b-page-bad") as (_lc, app):
            tok = await e4.token(app)
            for name, raw in _bad_bodies():
                r = await post_json(app, tok, raw)
                assert (r.status, r.json) == (400, BAD), (name, r.status, r.raw[:200])
                assert r.header(bb.LABEL_HEADER) == ["true"], name
                assert CANARY.encode() not in r.raw, name
                assert (spy.calls, sessions(inst)) == (0, 0), name
            await positive_control(inst, app, tok, spy)

    run(body())


def test_cp7b_page_json_unknown_values_refused(pg: s.PgCluster, tmp_path: Path,
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    """A. A script outside SCRIPTS or a caller outside {P1, P2, UNKNOWN} (the right keys and
    types) is refused 4xx before any ingress call, without echo. (The design fixes the 400 for
    keys / types / size; for an unknown VALUE it fixes only the closed sets, so this row pins a
    client refusal, not the exact status.)"""
    inst = voice_install(pg, tmp_path)
    spy = IngressSpy(monkeypatch)
    cases = [{"script": CANARY, "caller": "P1"}, {"script": "book_and_confirm", "caller": CANARY},
             {"script": "BOOK_AND_CONFIRM", "caller": "P1"},
             {"script": "book_and_confirm", "caller": "p1"},
             {"script": "book_and_confirm", "caller": "+15555550101"}]

    async def body() -> None:
        async with e4.running(inst, profile=VOICE, app_name="cp7b-page-vals") as (_lc, app):
            tok = await e4.token(app)
            for case in cases:
                r = await post_json(app, tok, bb.jbody(case))
                assert 400 <= r.status < 500, (case, r.status)
                bb.assert_labelled(r)
                assert CANARY.encode() not in r.raw and b"+15555550101" not in r.raw, case
                assert (spy.calls, sessions(inst)) == (0, 0), case
            await positive_control(inst, app, tok, spy)

    run(body())


def test_cp7b_page_json_gate_negatives(pg: s.PgCluster, tmp_path: Path,
                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """A. The served voice route sits behind the local gate: CSRF missing / wrong -> 403
    CSRF_REFUSED; Origin foreign / missing -> 403 ORIGIN_REFUSED; a non-loopback Host -> 421
    HOST_REFUSED; a form media type -> 415. Zero ingress calls each; then the positive control."""
    inst = voice_install(pg, tmp_path)
    spy = IngressSpy(monkeypatch)
    raw = bb.jbody(GOOD)

    async def body() -> None:
        async with e4.running(inst, profile=VOICE, app_name="cp7b-page-gate") as (_lc, app):
            tok = await e4.token(app)
            no_csrf = [h for h in bb.post_headers(tok) if h[0] != bb.CSRF_HEADER]
            cases: list[tuple[str, list[tuple[str, str]], int, str]] = [
                ("csrf_missing", no_csrf, 403, "CSRF_REFUSED"),
                ("csrf_wrong", bb.post_headers(tok[:-1] + ("A" if tok[-1] != "A" else "B")),
                 403, "CSRF_REFUSED"),
                ("origin_foreign", bb.post_headers(tok, origin="http://evil.example"), 403,
                 "ORIGIN_REFUSED"),
                ("origin_missing", bb.post_headers(tok, origin=None), 403, "ORIGIN_REFUSED"),
                ("host_not_loopback", bb.post_headers(tok, host="evil.example:8765",
                                                      origin="http://evil.example:8765"),
                 421, "HOST_REFUSED"),
                ("form_media", bb.post_headers(tok, ctype=b4.FORM_CTYPE), 415,
                 "UNSUPPORTED_MEDIA"),
            ]
            for name, headers, status, code in cases:
                r = await bb.asgi(app, "POST", SIM_ROUTE, headers=headers, body=raw)
                assert (r.status, r.json.get("code")) == (status, code), (name, r.raw[:200])
                assert (spy.calls, sessions(inst)) == (0, 0), name
            await positive_control(inst, app, tok, spy)

    run(body())


def test_cp7b_page_json_admission_and_drain(pg: s.PgCluster, tmp_path: Path,
                                           monkeypatch: pytest.MonkeyPatch) -> None:
    """A. A voice call in flight (its response body held) is drained: after the stop request a
    new voice request is refused 503 with no ingress call, the held call then completes 200
    SIMULATED, and the lifecycle stops `drained`."""
    inst = voice_install(pg, tmp_path)
    spy = IngressSpy(monkeypatch)
    calls: list[tuple[Any, ...]] = []

    async def body() -> None:
        # F4 (PT GREEN, Codex 599b40ff): a row-local HTTP drain budget (bound [1, 10]) and a
        # recording fatal_exit, so a missed budget fails this row instead of ending the process.
        lc = e4.lifecycle(inst, profile=VOICE, app_name="cp7b-page-drain",
                          config=s.mod("lifecycle").LifecycleConfig(t_http=10),
                          fatal_exit=lambda *a: calls.append(a))
        await lc.start()
        app = s.mod("app").create_synthetic_app(lifecycle=lc, bind=bb.BIND)
        try:
            tok = await e4.token(app)
            hold = asyncio.Event()
            held = asyncio.create_task(bb.asgi(app, "POST", SIM_ROUTE,
                                               headers=bb.post_headers(tok),
                                               body=bb.jbody(GOOD), hold_body=hold))
            await asyncio.wait_for(_until(lambda: spy.calls == 1), 60)
            lc.request_stop("TEST")
            late = await post_json(app, tok, bb.jbody(GOOD))
            assert late.status == 503, (late.status, late.raw[:200])
            assert late.header(bb.LABEL_HEADER) == ["true"]
            assert spy.calls == 1
            assert lc.state == "STOPPING"
            hold.set()
            assert_simulated_ok(await held)
            result = await lc.wait_stopped()
            assert calls == [], calls
            assert result.disposition == "drained", result
        finally:
            if lc.state == "RUNNING":
                lc.request_stop("TEST")
            if lc.state == "STOPPING":
                await lc.wait_stopped()

    run(body())


async def _until(pred: Any) -> None:
    while not pred():
        await asyncio.sleep(0.02)


# =========================================================================== staff page + form

async def _page(app: Any) -> tuple[bb.Resp, b4.Page]:
    return await e4.page(app, PAGE)


def _data_boundaries(raw: str) -> list[str]:
    """Every `data-boundary` attribute value in the page (parsed, not matched as text)."""
    from html.parser import HTMLParser

    found: list[str] = []

    class _P(HTMLParser):
        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            found.extend(v or "" for k, v in attrs if k == "data-boundary")

    p = _P()
    p.feed(raw)
    p.close()
    return found


def _assert_simulated_html(r: bb.Resp, pg_: b4.Page) -> None:
    assert r.status == 200, (r.status, r.raw[:300])
    assert r.header(bb.LABEL_HEADER) == ["true"], r.headers
    (ctype,) = r.header("content-type")
    assert ctype.startswith("text/html"), ctype
    assert pg_.title.startswith("SIMULATED"), pg_.title
    assert "SIMULATED" in pg_.text
    assert pg_.scripts == 0 and pg_.inline_styles == 0


def test_cp7b_page_staff_page_get_simulated(pg: s.PgCluster, tmp_path: Path) -> None:
    """A. GET /synthetic/simulator/voice: an HTML page labelled SIMULATED (header, title,
    text), the restart boundary marked on the banner (data-boundary="restart"; wording not
    pinned), one form posting to the voice form route with the lifespan's CSRF token as a
    hidden field; the voice token is never rendered."""
    inst = voice_install(pg, tmp_path)

    async def body() -> None:
        async with e4.running(inst, profile=VOICE, app_name="cp7b-page-get") as (lc, app):
            tok = await e4.token(app)
            r, pg_ = await _page(app)
            _assert_simulated_html(r, pg_)
            # restart boundary: a non-wording observable only (banner wording is owner wording)
            assert "restart" in _data_boundaries(pg_.raw), pg_.raw[:400]
            form = b4.form_of(pg_, FORM)
            assert form.method == "post"
            assert form.hidden("csrf") == tok
            assert lc.voice.token not in pg_.raw

    run(body())


def _form_fields(tok: str, **over: str | None) -> list[tuple[str, str]]:
    base: dict[str, str | None] = {"csrf": tok, "script": "book_and_confirm", "caller": "P1"}
    base.update(over)
    return [(k, v) for k, v in base.items() if v is not None]


def test_cp7b_page_form_post_positive(pg: s.PgCluster, tmp_path: Path,
                                     monkeypatch: pytest.MonkeyPatch) -> None:
    """A. The voice form route is a registered UI form route (ui.UI_FORM_ROUTE fully matches it)
    and a valid form post (csrf, script, caller) runs exactly one scripted call; the answer is
    labelled (a 303 back to the page or a SIMULATED HTML page)."""
    assert s.mod("ui").UI_FORM_ROUTE.fullmatch(FORM) is not None
    inst = voice_install(pg, tmp_path)
    spy = IngressSpy(monkeypatch)

    async def body() -> None:
        async with e4.running(inst, profile=VOICE, app_name="cp7b-form-ok") as (_lc, app):
            tok = await e4.token(app)
            r = await e4.post_form(app, FORM, _form_fields(tok))
            assert r.status in (200, 303), (r.status, r.raw[:300])
            assert r.header(bb.LABEL_HEADER) == ["true"]
            if r.status == 303:
                assert b4.location(r).startswith(PAGE), b4.location(r)
            assert (spy.calls, sessions(inst)) == (1, 1)

    run(body())


def test_cp7b_page_form_negatives(pg: s.PgCluster, tmp_path: Path,
                                 monkeypatch: pytest.MonkeyPatch) -> None:
    """A. The form applies the same closed validation and the B4 form checks, each before any
    ingress call: CSRF missing / wrong -> 403; an extra or unknown field -> 400; an unknown
    script or caller -> refused 4xx; an oversize body -> refused 4xx; a foreign Origin -> 403;
    a non-loopback Host -> 421; a JSON media type -> 415. No echo; then the positive control."""
    inst = voice_install(pg, tmp_path)
    spy = IngressSpy(monkeypatch)

    async def body() -> None:
        async with e4.running(inst, profile=VOICE, app_name="cp7b-form-bad") as (_lc, app):
            tok = await e4.token(app)
            wrong = tok[:-1] + ("A" if tok[-1] != "A" else "B")
            cases: list[tuple[str, list[tuple[str, str]], list[tuple[str, str]], int | None]] = [
                ("csrf_missing", _form_fields(tok, csrf=None), b4.form_headers(), 403),
                ("csrf_wrong", _form_fields(wrong), b4.form_headers(), 403),
                ("extra_field", _form_fields(tok) + [("x", CANARY)], b4.form_headers(), 400),
                ("unknown_field", _form_fields(tok, caller=None) + [(CANARY, "P1")],
                 b4.form_headers(), 400),
                ("unknown_script", _form_fields(tok, script=CANARY), b4.form_headers(), None),
                ("unknown_caller", _form_fields(tok, caller=CANARY), b4.form_headers(), None),
                ("oversize", _form_fields(tok, caller="P1" + CANARY * 1000), b4.form_headers(),
                 None),
                ("origin_foreign", _form_fields(tok), b4.form_headers(origin="http://evil.example"),
                 403),
                ("host_not_loopback", _form_fields(tok),
                 b4.form_headers(host="evil.example:8765", origin="http://evil.example:8765"),
                 421),
                ("json_media", _form_fields(tok), b4.form_headers(ctype="application/json"), 415),
            ]
            for name, fields, headers, status in cases:
                r = await bb.asgi(app, "POST", FORM, headers=headers, body=b4.form_body(fields))
                if status is None:
                    assert 400 <= r.status < 500, (name, r.status)
                else:
                    assert r.status == status, (name, r.status, r.raw[:200])
                assert r.header(bb.LABEL_HEADER) == ["true"], name
                assert CANARY.encode() not in r.raw, name
                assert (spy.calls, sessions(inst)) == (0, 0), name
            ok = await e4.post_form(app, FORM, _form_fields(tok))
            assert ok.status in (200, 303), (ok.status, ok.raw[:200])
            assert (spy.calls, sessions(inst)) == (1, 1)

    run(body())


def test_cp7b_page_form_admission_closed(pg: s.PgCluster, tmp_path: Path,
                                        monkeypatch: pytest.MonkeyPatch) -> None:
    """A. After the stop request the voice page and the voice form answer 503 (admission
    closed), labelled, with no ingress call; the stop completes `drained`."""
    inst = voice_install(pg, tmp_path)
    spy = IngressSpy(monkeypatch)

    async def body() -> None:
        async with e4.running(inst, profile=VOICE, app_name="cp7b-form-adm") as (lc, app):
            tok = await e4.token(app)
            r, _pg = await _page(app)
            assert r.status == 200
            lc.request_stop("TEST")
            r = await e4.post_form(app, FORM, _form_fields(tok))
            assert r.status == 503, (r.status, r.raw[:200])
            assert r.header(bb.LABEL_HEADER) == ["true"]
            r = await bb.asgi(app, "GET", PAGE, headers=bb.get_headers())
            assert r.status == 503, (r.status, r.raw[:200])
            assert spy.calls == 0
            assert (await lc.wait_stopped()).disposition == "drained"

    run(body())


# =========================================================================== served inventory

def test_cp7b_page_private_tool_prefix_absent(pg: s.PgCluster, tmp_path: Path,
                                             monkeypatch: pytest.MonkeyPatch) -> None:
    """A (D5). The VB1 tool ingress exists only in process (lc.voice.ingress, unserved): no
    served route path starts with /synthetic/v1/voice/tool, and a gate-valid POST there with the
    live bearer token and called line -> labelled 404, zero service calls."""
    inst = voice_install(pg, tmp_path)
    spy = IngressSpy(monkeypatch)
    wiring = s.mod("vb_wiring")
    assert wiring.PREFIX == TOOL_PREFIX

    async def body() -> None:
        async with e4.running(inst, profile=VOICE, app_name="cp7b-page-tool") as (lc, app):
            served = [getattr(r, "path", "") for r in app.router.routes]
            assert not [p for p in served if p.startswith(TOOL_PREFIX)], served
            private = [getattr(r, "path", "") for r in lc.voice.ingress.router.routes]
            assert any(p.startswith(TOOL_PREFIX) for p in private), private
            tok = await e4.token(app)
            line = str(e4.q(inst, "SELECT line_id FROM {s}.m05_vb_lines")[0][0])
            for route in wiring.ROUTES:
                r = await bb.asgi(app, "POST", f"{TOOL_PREFIX}/{route}",
                                  headers=bb.post_headers(tok, extra=[
                                      ("authorization", "Bearer " + lc.voice.token),
                                      (wiring.CALLED_LINE_HEADER, line)]),
                                  body=bb.jbody({"provider_call_id": "sim-x"}))
                assert r.status == 404, (route, r.status, r.raw[:200])
                assert r.header(bb.LABEL_HEADER) == ["true"]
            assert (spy.calls, sessions(inst)) == (0, 0)

    run(body())


@pytest.mark.parametrize("profile", ["default", "eligibility", "fax"])
def test_cp7b_page_voice_routes_absent_other_profiles(pg: s.PgCluster, tmp_path: Path,
                                                     profile: str) -> None:
    """A. On a default / eligibility / fax app there is no voice runtime (lc.voice is None) and
    the voice page, JSON route, form route and tool prefix are all labelled 404 (gate-valid
    requests: the form path passes the gate as a registered form route, then is not routed)."""
    inst = e4.install(pg, tmp_path, profile)

    async def body() -> None:
        async with e4.running(inst, profile=profile, app_name=f"cp7b-absent-{profile}") as (
                lc, app):
            assert lc.voice is None
            tok = await e4.token(app)
            got = [
                await bb.asgi(app, "GET", PAGE, headers=bb.get_headers()),
                await post_json(app, tok, bb.jbody(GOOD)),
                await e4.post_form(app, FORM, _form_fields(tok)),
                await bb.asgi(app, "POST", f"{TOOL_PREFIX}/session",
                              headers=bb.post_headers(tok),
                              body=bb.jbody({"provider_call_id": "sim-x"})),
            ]
            assert [r.status for r in got] == [404, 404, 404, 404], \
                [(r.status, r.raw[:120]) for r in got]
            assert all(r.header(bb.LABEL_HEADER) == ["true"] for r in got)

    run(body())


# =========================================================================== D7 metric

def _seed_metric_rows(inst: b3.Install) -> None:
    """FIXTURE (admin): sessions of the configured clinic in the attested schema (2 DECLINED,
    1 OPEN); 4 OPEN sessions of ANOTHER clinic in the same schema (its own binding and line);
    and a `public.m05_vb_call_sessions` shadow table holding 7 REFUSED rows for the configured
    clinic (an unqualified or search_path-dependent read would count them)."""
    sch = f'"{inst.schema}"'
    (line,), = inst.admin(f"SELECT line_id FROM {sch}.m05_vb_lines WHERE clinic_id = %s",
                          (CLINIC,))
    inst.admin(f"INSERT INTO {sch}.m05_vb_clinic_bindings (clinic_id, practice_id, profile,"
               " binding, rules, callback_text, updated_at) VALUES ('syn-other-clinic',"
               " 'syn-other-practice', 'generic-sim', '{}', '{}', NULL, clock_timestamp())")
    inst.admin(f"INSERT INTO {sch}.m05_vb_lines (line_id, clinic_id) VALUES ('L-OTHER-9',"
               " 'syn-other-clinic')")

    def put(clinic: str, line_id: str, status: str, n: int) -> None:
        terminal = status not in ("OPEN", "VERIFIED", "BOOKING")
        for i in range(n):
            inst.admin(
                f"INSERT INTO {sch}.m05_vb_call_sessions (session_id, clinic_id,"
                " provider_call_id, line_id, status, outcome_mode, opened_at, last_activity_at,"
                " finalized_at) VALUES (gen_random_uuid(), %s, %s, %s, %s, %s,"
                " clock_timestamp(), clock_timestamp(),"
                " CASE WHEN %s THEN clock_timestamp() END)",
                (clinic, f"seed-{status}-{clinic}-{i}", line_id, status,
                 "SIMULATED" if terminal else None, terminal))

    for status, n in SEED_TERMINAL.items():
        put(CLINIC, str(line), status, n)
    put(CLINIC, str(line), "OPEN", SEED_OPEN)
    put("syn-other-clinic", "L-OTHER-9", "OPEN", 4)
    put("syn-other-clinic", "L-OTHER-9", "DECLINED", 6)
    put("syn-other-clinic", "L-OTHER-9", "REFUSED", 9)
    inst.admin("CREATE TABLE public.m05_vb_call_sessions (clinic_id text, status text)")
    inst.admin("INSERT INTO public.m05_vb_call_sessions SELECT %s, 'REFUSED'"
               " FROM generate_series(1, 7)", (CLINIC,))
    inst.admin("INSERT INTO public.m05_vb_call_sessions SELECT %s, 'OPEN'"
               " FROM generate_series(1, 8)", (CLINIC,))


#: configured-clinic seed counts, pairwise distinct (a swapped status/element is visible); REFUSED
#: is 0 here but 9 in the other clinic and 7 in the public shadow, OPEN is 1 here but 4 / 8 there
SEED_TERMINAL = {"BOOKED_VERIFIED": 3, "PENDING_STAFF": 5, "DECLINED": 2, "REFUSED": 0,
                 "ABANDONED": 11}
SEED_OPEN = 1
POPULATION = f"{CLINIC}:terminal"
_VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
                   "source", "track", "wbr"})


class _MetricDom:
    """Parsed D7 metric observables (contract "RED round 2 decisions"): every element carrying
    `data-metric` (kind, data-outcome, its text, whether inside a population container) and
    every `data-metric-population` value. Parsed with html.parser; wording is never matched."""

    def __init__(self, raw: str) -> None:
        from html.parser import HTMLParser

        self.elements: list[dict[str, Any]] = []
        self.populations: list[str] = []
        dom = self
        open_: list[dict[str, Any]] = []      # elements still collecting text
        stack: list[bool] = []                # per open tag: is it a population container

        class _P(HTMLParser):
            def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
                a = {k: (v or "") for k, v in attrs}
                is_pop = "data-metric-population" in a
                if is_pop:
                    dom.populations.append(a["data-metric-population"])
                if "data-metric" in a:
                    el = {"kind": a["data-metric"], "outcome": a.get("data-outcome"),
                          "text": "", "in_population": any(stack) or is_pop,
                          "depth": len(stack)}
                    dom.elements.append(el)
                    if tag not in _VOID:
                        open_.append(el)
                if tag not in _VOID:
                    stack.append(is_pop)

            def handle_startendtag(self, tag: str,
                                   attrs: list[tuple[str, str | None]]) -> None:
                a = {k: (v or "") for k, v in attrs}
                if "data-metric-population" in a:
                    dom.populations.append(a["data-metric-population"])
                if "data-metric" in a:
                    dom.elements.append({"kind": a["data-metric"],
                                         "outcome": a.get("data-outcome"), "text": "",
                                         "in_population": any(stack), "depth": len(stack)})

            def handle_endtag(self, tag: str) -> None:
                if tag in _VOID or not stack:
                    return
                stack.pop()
                while open_ and open_[-1]["depth"] >= len(stack):
                    open_.pop()

            def handle_data(self, data: str) -> None:
                for el in open_:
                    el["text"] += data

        p = _P()
        p.feed(raw)
        p.close()

    def kind(self, k: str) -> list[dict[str, Any]]:
        return [e for e in self.elements if e["kind"] == k]


def _int_text(el: dict[str, Any]) -> int:
    t = str(el["text"]).strip()
    assert t.isascii() and t.isdigit(), ("metric element text is not an integer", el)
    return int(t)


def _extract_metric(raw: str) -> tuple[dict[str, int], int, list[str]]:
    """STRICT extraction: exactly one `data-metric="outcome"` element per TERMINAL_OUTCOMES status
    (no other outcome values), exactly one `data-metric="open"`, each inside a
    `data-metric-population` container, integer text. Returns (terminal, open, populations).
    Raises AssertionError on any missing/duplicate/non-integer element."""
    from haloflow.m05 import vb_booking

    dom = _MetricDom(raw)
    outcomes = dom.kind("outcome")
    seen = [e["outcome"] for e in outcomes]
    assert sorted(map(str, seen)) == sorted(vb_booking.TERMINAL_OUTCOMES), seen
    opens = dom.kind("open")
    assert len(opens) == 1, opens
    for el in (*outcomes, *opens):
        assert el["in_population"], ("metric element outside the population container", el)
    assert dom.populations, "no data-metric-population container"
    return ({str(e["outcome"]): _int_text(e) for e in outcomes}, _int_text(opens[0]),
            dom.populations)


def _strip_metric(raw: str) -> str:
    """TEST-SIDE control: the fetched page re-emitted WITHOUT its `data-metric` elements (and
    their contents); everything else is kept verbatim."""
    from html.parser import HTMLParser

    out: list[str] = []
    skip: list[int] = []                    # depth counter while inside a stripped element

    class _P(HTMLParser):
        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            void = tag in _VOID
            if skip:
                if not void:
                    skip[-1] += 1
                return
            if any(k == "data-metric" for k, _v in attrs):
                if not void:
                    skip.append(1)
                return
            out.append(self.get_starttag_text() or "")

        def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            if skip or any(k == "data-metric" for k, _v in attrs):
                return
            out.append(self.get_starttag_text() or "")

        def handle_endtag(self, tag: str) -> None:
            if tag in _VOID:
                return
            if skip:
                skip[-1] -= 1
                if skip[-1] == 0:
                    skip.pop()
                return
            out.append(f"</{tag}>")

        def handle_data(self, data: str) -> None:
            if not skip:
                out.append(data)

        def handle_entityref(self, name: str) -> None:
            if not skip:
                out.append(f"&{name};")

        def handle_charref(self, name: str) -> None:
            if not skip:
                out.append(f"&#{name};")

        def handle_decl(self, decl: str) -> None:
            out.append(f"<!{decl}>")

    p = _P(convert_charrefs=False)
    p.feed(raw)
    p.close()
    return "".join(out)


def test_cp7b_page_metric_scoped_schema_and_clinic(pg: s.PgCluster, tmp_path: Path) -> None:
    """A (D7). The metric is outcome_metric over m05_vb_call_sessions.status of the ATTESTED
    schema and the CONFIGURED clinic only: equal to the independent admin computation
    (SEED_TERMINAL, SEED_OPEN), never counting the other clinic's 4 OPEN / 6 DECLINED / 9 REFUSED
    or the public shadow's 7 REFUSED / 8 OPEN. The page RENDERS it (parsed DOM, contract data
    attributes): one integer element per TERMINAL_OUTCOMES status equal to the seeded count, the
    open count, the `<clinic>:terminal` population, and no unavailable marker. Control: the same
    page with its metric elements stripped fails the extraction helper (not vacuous)."""
    from haloflow.m05 import vb_booking

    page_mod = s.mod("vb_sim_page")
    inst = voice_install(pg, tmp_path)

    async def body() -> None:
        async with e4.running(inst, profile=VOICE, app_name="cp7b-metric") as (lc, app):
            _seed_metric_rows(inst)
            statuses = [str(r[0]) for r in e4.q(
                inst, "SELECT status FROM {s}.m05_vb_call_sessions WHERE clinic_id = %s",
                (CLINIC,))]
            want = vb_booking.outcome_metric(statuses)
            assert want.terminal == {k: SEED_TERMINAL[k] for k in vb_booking.TERMINAL_OUTCOMES}
            assert want.open == SEED_OPEN
            got = await page_mod.read_metric(lc)
            assert got == want, (got, want)
            r, pg_ = await _page(app)
            _assert_simulated_html(r, pg_)
            terminal, open_count, pops = _extract_metric(pg_.raw)
            assert terminal == want.terminal, (terminal, want.terminal)
            assert open_count == want.open, (open_count, want.open)
            assert pops == [POPULATION], pops
            assert _MetricDom(pg_.raw).kind("unavailable") == []
            # missing-render control: the extraction helper rejects a page without the elements
            stripped = _strip_metric(pg_.raw)
            assert stripped != pg_.raw and _MetricDom(stripped).elements == []
            assert "restart" in _data_boundaries(stripped)       # the rest of the page survives
            with pytest.raises(AssertionError):
                _extract_metric(stripped)

    run(body())


def test_cp7b_page_metric_unavailable_on_failed_read(pg: s.PgCluster, tmp_path: Path) -> None:
    """A (D7). A failed metric read (the sessions table held ACCESS EXCLUSIVE by a test session,
    so the supervised read misses its budget) answers None and the page still renders, labelled
    SIMULATED, with the `data-metric="unavailable"` marker and NO count elements (parsed DOM;
    wording not pinned), within a bounded time; released, the counts are rendered again."""
    page_mod = s.mod("vb_sim_page")
    inst = voice_install(pg, tmp_path)

    async def body() -> None:
        async with e4.running(inst, profile=VOICE, app_name="cp7b-metric-fail") as (lc, app):
            with inst.c.connect(s.TARGET_DB) as blocker:
                blocker.autocommit = False
                blocker.execute(f'LOCK TABLE "{inst.schema}".m05_vb_call_sessions'
                                " IN ACCESS EXCLUSIVE MODE")
                t0 = time.monotonic()
                assert await page_mod.read_metric(lc) is None
                r, pg_ = await _page(app)
                elapsed = time.monotonic() - t0
                _assert_simulated_html(r, pg_)
                dom = _MetricDom(pg_.raw)
                assert len(dom.kind("unavailable")) == 1, dom.elements
                assert dom.kind("outcome") == [] and dom.kind("open") == [], dom.elements
                with pytest.raises(AssertionError):
                    _extract_metric(pg_.raw)
                assert elapsed < 15, elapsed
                blocker.rollback()
            want = await page_mod.read_metric(lc)
            assert want is not None
            r, pg_ = await _page(app)
            terminal, open_count, pops = _extract_metric(pg_.raw)
            assert (terminal, open_count) == (want.terminal, want.open)
            assert pops == [POPULATION], pops
            assert _MetricDom(pg_.raw).kind("unavailable") == []

    run(body())
