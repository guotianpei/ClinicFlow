"""The VB1 voice simulator routes and staff page (VB1 CP7b design v1r4 section 5, 0 D7).
SYNTHETIC ONLY. Served on a voice-profile app only (`app.py`).

- `POST /synthetic/v1/simulator/voice` takes exactly `{"script", "caller"}` (script in
  `vb_simulator.SCRIPTS`, caller in `vb_fixtures.CALLERS`, resolved server-side). Any other key,
  a missing key, a non-str value, a non-object, invalid JSON or a body over 1 KiB -> 400
  `{"code":"BAD_REQUEST","simulated":true}`; nothing of the request is echoed and no ingress
  call is made. A valid body runs ONE scripted call in process through the lifespan's private
  (unserved) VB1 ingress and answers mode SIMULATED, the closed result, the closed step codes
  and `"boundary": "restart"`. The gate already enforced Host, Origin, media type and CSRF and
  counts the request in flight (admission and drain).
- `GET /synthetic/simulator/voice`: the staff page, SIMULATED, the restart boundary on its banner
  (`data-boundary="restart"`), the voice form and the D7 metric.
- `POST /synthetic/simulator/ui/voice`: the form twin (a registered UI_FORM_ROUTE: form media
  type at the gate, CSRF in the body), the same closed validation, then 303 back to the page.

The voice token is only passed to the in-process ingress; it never appears in a response.
"""

from __future__ import annotations

import json
from typing import Any, Final

from fastapi import FastAPI
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from haloflow.m05.vb_booking import TERMINAL_OUTCOMES, OutcomeMetric, outcome_metric
from haloflow.synthetic import vb_fixtures, vb_simulator
from haloflow.synthetic.labels import labelled, refusal
from haloflow.synthetic.ui import (
    FormRefused,
    _bounded_body,
    _csrf_ok,
    _error_page,
    _page,
    esc,
    parse_form,
)

SIM_ROUTE: Final = "/synthetic/v1/simulator/voice"
PAGE_ROUTE: Final = "/synthetic/simulator/voice"
FORM_ROUTE: Final = "/synthetic/simulator/ui/voice"
BODY_CAP: Final = 1024
KEYS: Final = frozenset({"script", "caller"})
FORM_FIELDS: Final = frozenset({"csrf", "script", "caller"})
BOUNDARY: Final = "restart"
POPULATION: Final = f"{vb_fixtures.CLINIC_ID}:terminal"

# Staff-facing wording (owner wording; not pinned by tests, listed for owner review).
RESTART_TEXT: Final = ("Simulated voice calls run against an in-memory scheduler that resets"
                       " when the app restarts.")
HEADINGS: Final = ("Run a scripted call", "Call outcomes")
RUN_BUTTON: Final = "Run call"
LAST_RESULT: Final = "Last call result: {result}"
UNAVAILABLE_TEXT: Final = "Outcome counts are unavailable right now."
OPEN_LABEL: Final = "Open (not finished)"


class _Bad(Exception):
    """A body outside the closed shape (never carries the request)."""


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise _Bad
        out[key] = value
    return out


def _reject_constant(_value: str) -> Any:
    raise _Bad


def _closed(value: Any) -> tuple[str, str]:
    """(script, caller) from an exact `{"script","caller"}` object of str values in the closed
    sets; anything else raises _Bad. Types are checked before any comparison."""
    if type(value) is not dict or set(value) != KEYS:
        raise _Bad
    script, caller = value["script"], value["caller"]
    if type(script) is not str or type(caller) is not str:
        raise _Bad
    if script not in vb_simulator.SCRIPTS or caller not in vb_fixtures.CALLERS:
        raise _Bad
    return script, caller


async def _capped(request: Request) -> bytes | None:
    declared = request.headers.getlist("content-length")
    if declared and (len(declared) != 1 or not declared[0].isdigit()
                     or int(declared[0]) > BODY_CAP):
        return None
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > BODY_CAP:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _runtime(lifecycle: Any) -> Any:
    voice = getattr(lifecycle, "voice", None)
    if voice is None or voice.ingress is None or voice.token is None or voice.line_id is None:
        return None
    return voice


async def _run(voice: Any, script: str, caller: str) -> vb_simulator.ScriptedCall:
    return await vb_simulator.run_scripted_call(
        voice.ingress, script, token=voice.token, called_line=voice.line_id,
        caller=vb_fixtures.sim_caller(caller))


# ---------------------------------------------------------------------------- JSON route

async def simulate(lifecycle: Any, request: Request) -> Response:
    raw = await _capped(request)
    try:
        if raw is None:
            raise _Bad
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_duplicates,
                           parse_constant=_reject_constant)
        script, caller = _closed(value)
    except (_Bad, ValueError, UnicodeDecodeError, RecursionError):
        return refusal(400, "BAD_REQUEST")
    voice = _runtime(lifecycle)
    if voice is None:
        return refusal(503, "NOT_RUNNING")
    call = await _run(voice, script, caller)
    return labelled({"mode": call.mode, "result": call.result, "boundary": BOUNDARY,
                     "script": call.script,
                     "steps": [[s.route, s.status, s.kind] for s in call.steps]})


# ---------------------------------------------------------------------------- metric (D7)

async def read_metric(lifecycle: Any) -> OutcomeMetric | None:
    """The D7 metric of the configured clinic in the attested schema, or None on any failed
    read (refused, error, deadline, unknown status)."""
    voice = getattr(lifecycle, "voice", None)
    if voice is None:
        return None
    try:
        return outcome_metric(await voice.read_statuses(vb_fixtures.CLINIC_ID))
    except Exception:  # noqa: BLE001 - fail closed: shown as "unavailable", no detail
        return None


def _metric_html(metric: OutcomeMetric | None) -> str:
    if metric is None:
        return f'<p data-metric="unavailable">{esc(UNAVAILABLE_TEXT)}</p>'
    rows = "".join(
        f'<tr><td>{esc(status)}</td><td data-metric="outcome" data-outcome="{esc(status)}">'
        f"{int(metric.terminal[status])}</td></tr>" for status in TERMINAL_OUTCOMES)
    rows += (f'<tr><td>{esc(OPEN_LABEL)}</td><td data-metric="open">{int(metric.open)}</td>'
             "</tr>")
    return (f'<div data-metric-population="{esc(POPULATION)}"><table>'
            f"<tr><th>Outcome</th><th>Calls</th></tr>{rows}</table></div>")


# ---------------------------------------------------------------------------- page + form

def _options(name: str, values: tuple[str, ...]) -> str:
    inner = "".join(f'<option value="{esc(v)}">{esc(v)}</option>' for v in values)
    return f'<p><label>{esc(name)} <select name="{esc(name)}">{inner}</select></label></p>'


async def page(lifecycle: Any, request: Request) -> Response:
    voice = _runtime(lifecycle)
    csrf = getattr(lifecycle, "csrf_token", None)
    if voice is None or csrf is None:
        return _error_page(503)
    parts = [f'<p class="banner" data-boundary="{BOUNDARY}">{esc(RESTART_TEXT)}</p>']
    result = request.query_params.get("r")
    if result in vb_simulator.RESULTS:
        parts.append(f'<p class="message">{esc(LAST_RESULT.format(result=result))}</p>')
    parts.append(f"<h2>{esc(HEADINGS[0])}</h2>")
    parts.append(f'<form method="post" action="{esc(FORM_ROUTE)}">'
                 f'<input type="hidden" name="csrf" value="{esc(csrf)}">'
                 f"{_options('script', vb_simulator.SCRIPTS)}"
                 f"{_options('caller', vb_fixtures.CALLERS)}"
                 f'<button type="submit">{esc(RUN_BUTTON)}</button></form>')
    parts.append(f"<h2>{esc(HEADINGS[1])}</h2>")
    parts.append(_metric_html(await read_metric(lifecycle)))
    return _page("".join(parts))


async def form(lifecycle: Any, request: Request) -> Response:
    try:
        raw = await _bounded_body(request)
        if len(raw) > BODY_CAP:
            raise FormRefused(413)
        fields = parse_form(raw, allowed=FORM_FIELDS, max_fields=len(FORM_FIELDS))
    except FormRefused as refused:
        return _error_page(refused.status)
    if not _csrf_ok(fields.get("csrf"), getattr(lifecycle, "csrf_token", None)):
        return _error_page(403)
    try:
        script, caller = _closed({k: v for k, v in fields.items() if k != "csrf"})
    except _Bad:
        return _error_page(400)
    voice = _runtime(lifecycle)
    if voice is None:
        return _error_page(503)
    call = await _run(voice, script, caller)
    return RedirectResponse(f"{PAGE_ROUTE}?r={call.result}", status_code=303)


def install_vb_sim_page(app: FastAPI, lifecycle: Any) -> None:
    async def simulate_endpoint(request: Request) -> Response:
        return await simulate(lifecycle, request)

    async def page_endpoint(request: Request) -> Response:
        return await page(lifecycle, request)

    async def form_endpoint(request: Request) -> Response:
        return await form(lifecycle, request)

    app.add_api_route(SIM_ROUTE, simulate_endpoint, methods=["POST"], response_class=Response,
                      include_in_schema=False)
    app.add_api_route(PAGE_ROUTE, page_endpoint, methods=["GET"], response_class=Response,
                      include_in_schema=False)
    app.add_api_route(FORM_ROUTE, form_endpoint, methods=["POST"], response_class=Response,
                      include_in_schema=False)


__all__ = ["FORM_ROUTE", "PAGE_ROUTE", "SIM_ROUTE", "install_vb_sim_page", "read_metric"]
