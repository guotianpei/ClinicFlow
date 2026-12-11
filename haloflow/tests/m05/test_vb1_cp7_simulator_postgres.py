"""VB1 CP7a simulator driver rows SIM-1..SIM-9 (design claude_vb1-cp7a-design-v1r2, sections
4 and 5.3), both scheduling profiles, through the REAL ingress router over a REAL t238 tenant.
SYNTHETIC ONLY: every phone, DOB, name, token and slot is invented.

Driver contract (design 4.1/4.2, API contract `haloflow.synthetic.vb_simulator`):
`run_scripted_call(ingress_app, script, *, token, called_line, caller) -> ScriptedCall`, a
fixed (route, status, kind) list per script, fail-closed after any difference.

How a step is checked when it happens: every row wraps the real ingress app in the TEST-SIDE
ASGI wrapper `_Recorder` (labelled; not production). It counts requests on entry and, as each
response's final body chunk passes (BEFORE the driver receives it), records (route, status,
kind), compares it with the row's expected step i and runs the row's per-step database hook
(e.g. SIM-2's item check right after lookup). A mismatch is RECORDED, not raised inside the app
(an exception there would reach the driver as a transport failure and hide the verdict); each
row then asserts the request count, the recorded per-step verdicts, the transcript, the session
row and a caplog sentinel scan.

Fixture-driven assertion controls (Codex freeze pin; v1r5 9.4): every row's checks are helpers
taking the driver as a parameter. `test_vb1_cp7_sim_control_reference_driver_passes` runs them
against `_ref_driver()`, a small TEST-SIDE reference driver written from the contract (passes on
the real ingress + database); the defective reference drivers of design 5.4 (SIM-no-stop,
SIM-status-unchecked, SIM-body-kept, SIM-mode-drop, SIM-fixed-ids) fail at the named deciding
assertion. New production names are imported lazily inside `_production()`.

SIM-10 (Codex CP7a RED review R3, test revision 1): the transcript sanitizers of design 4.1.
The TEST-SIDE ASGI wrapper `_Rewrite` replaces one key of a REAL reply body: the lookup reply's
`kind` (an unknown string, a list, a dict, an int, null) and the session reply's `session_id`
(uppercase, braced, 32-hex, urn, int, list, sentinel string). Wire observations (raw kind as
seen) and transcript steps (sanitized kind) are separate expectations. The fixed reference
driver passes; the raw-kind-copy and raw-session-id-copy reference drivers fail the rows'
deciding assertions.

RED at 016b1d4: `vb_simulator` is the CP0 stub (no SimCaller, different signature), so every
production SIM row fails with ImportError (absent helper); the controls pass.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Final

import httpx
import pytest
import test_vb1_ingress_postgres as ingress
import test_vb1_postgres as base
import vb1_http as http
import vb1_support as v

from haloflow.synthetic.vb_wiring import CALLED_LINE_HEADER, PREFIX

pytestmark = pytest.mark.postgres

install, sim, clock = base.install, base.sim, base.clock

A: Final = v.CLINIC_A
TOKEN: Final = v.TOKENS["CRED-A"]
LINE: Final = "LINE-A1"
WRONG_TOKEN: Final = "vb1-syn-wrong-token-zq9"
P1_PHONE: Final = http.P1_PHONE
P1_DOB: Final = "1970-01-01"
BAD_DOB: Final = "1999-09-09"
P1_NAME: Final = "Synthetic Alex One"
SENTINEL: Final = ingress.SENTINEL
SIMULATED: Final = "SIMULATED"

#: (route, status, kind) steps; a WIRE observation may carry a raw non-str kind (SIM-10)
Exp = tuple[tuple[str, int, Any], ...]

S_OPEN: Final = ("session", 200, "SESSION_OPEN")
S_LOOKUP: Final = ("lookup", 200, "VERIFY_REQUIRED")
S_VERIFIED: Final = ("verify", 200, "VERIFIED")
S_OFFERS: Final = ("availability", 200, "OFFERS")
#: design 4.3, measured at 016b1d4 on both profiles
BOOK_AND_CONFIRM: Final[Exp] = (S_OPEN, S_LOOKUP, S_VERIFIED, S_OFFERS,
                                ("book", 200, "OP_BOOKED"), ("end", 200, "BOOKED"))
UNKNOWN_CALLER: Final[Exp] = (S_OPEN, ("lookup", 200, "HANDOFF"), ("end", 200, "HANDOFF"))
DECLINE: Final[Exp] = (S_OPEN, S_LOOKUP, S_VERIFIED, S_OFFERS, ("decline", 200, "SESSION_ENDED"))
SCRIPT_STEPS: Final[dict[str, Exp]] = {"book_and_confirm": BOOK_AND_CONFIRM,
                                       "unknown_caller_handoff": UNKNOWN_CALLER,
                                       "decline": DECLINE}


# --- the driver under test, as a parameter ------------------------------------------------------


@dataclass(frozen=True)
class _Driver:
    name: str
    run: Callable[..., Awaitable[Any]]
    caller: Callable[..., Any]
    metric: Callable[[list[str]], Any]


def _production() -> _Driver:
    """The production driver (lazy import: absent at the RED basis)."""
    from haloflow.m05 import vb_booking as vb
    from haloflow.synthetic.vb_simulator import SimCaller, run_scripted_call

    return _Driver("production", run_scripted_call, SimCaller, vb.outcome_metric)


# --- TEST-SIDE reference driver (FIXTURE-DRIVEN ASSERTION CONTROL only, never production) -------


@dataclass(frozen=True)
class _RefCaller:
    phone: str
    dob: str
    visit_type_id: str = "VT-1"
    offer_index: int = 0


@dataclass(frozen=True)
class _RefStep:
    route: str
    status: int
    kind: Any  # always a closed str code, except in the SIM-10 raw-kind-copy defect


@dataclass(frozen=True)
class _RefStepWithBody(_RefStep):
    """SIM-body-kept defect only: the step keeps the response body."""

    body: str = ""


@dataclass(frozen=True)
class _RefCall:
    script: str
    steps: tuple[_RefStep, ...]
    session_id: Any  # str | None, except in the SIM-10 raw-session-id-copy defect
    result: str
    mode: str


_REF_KNOWN_KINDS: Final = frozenset({
    "SESSION_OPEN", "VERIFY_REQUIRED", "VERIFIED", "HANDOFF", "HANDOFF_QUEUED", "OFFERS",
    "OP_BOOKED", "OP_CONFLICT", "OP_REJECTED", "OP_UNRESOLVED", "BOOKED", "SESSION_ENDED",
    "END_RECORDED", "PENDING_CONFIRMATION", "BOOKING_IN_PROGRESS", "NOT_VERIFIED",
    "VISIT_TYPE_UNBOUND", "OFFER_INVALID", "RULE_FAILED", "CHANGED_PAYLOAD", "SESSION_CLOSED",
    "UNAUTHENTICATED", "UNKNOWN_LINE", "LINE_NOT_PERMITTED", "CLINIC_MISMATCH",
    "SESSION_NOT_FOUND", "TEMPORARILY_UNAVAILABLE", "BAD_REQUEST", "NOT_FOUND"})


def _canonical_uuid(value: Any) -> bool:
    if type(value) is not str:
        return False
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False


def _ref_driver(*, no_stop: bool = False, status_unchecked: bool = False,
                body_kept: bool = False, mode: str = SIMULATED,
                fixed_ids: bool = False, raw_kind_copy: bool = False,
                raw_session_id_copy: bool = False) -> _Driver:
    """TEST-SIDE reference driver written from design 4.1/4.2. The keyword flags build the
    DEFECTIVE variants of design 5.4: no_stop (SIM-no-stop), status_unchecked
    (SIM-status-unchecked), body_kept (SIM-body-kept), mode (SIM-mode-drop), fixed_ids
    (SIM-fixed-ids: a constant client_op_id); and of Codex R3: raw_kind_copy (the raw reply
    kind copied into the transcript) and raw_session_id_copy (any session id kept).

    Sanitizers (test revision 1, Codex R3): the kind is kept only if `type(raw) is str` and it
    is a member of the closed set, else "UNEXPECTED"; the session id only if `type(x) is str`
    and `str(uuid.UUID(x)) == x` (ValueError caught), else None. A non-str value is never
    formatted, hashed or tested for set membership. A session step without a usable session
    id stops fail-closed (STOPPED_UNEXPECTED)."""
    fixed_cop = "00000000-0000-4000-8000-00000000f1f1"

    async def run(ingress_app: Any, script: str, *, token: str, called_line: str,
                  caller: Any) -> _RefCall:
        if script not in SCRIPT_STEPS:
            raise ValueError("unknown script")
        provider_call_id = "sim-" + uuid.uuid4().hex
        client_op_id = fixed_cop if fixed_ids else str(uuid.uuid4())
        headers = {"content-type": "application/json", "authorization": "Bearer " + token,
                   CALLED_LINE_HEADER: called_line}
        steps: list[_RefStep] = []
        session_id: Any = None
        offer: dict[str, Any] | None = None

        def done(result: str) -> _RefCall:
            return _RefCall(script, tuple(steps), session_id, result, mode)

        def body(route: str) -> dict[str, Any]:
            sid = session_id or ""
            if route == "session":
                return {"provider_call_id": provider_call_id}
            if route == "book":
                assert offer is not None
                return {"session_id": sid, "client_op_id": client_op_id,
                        "offer_handle": offer["handle"],
                        **{k: str(offer[k]) for k in http.BOOK_FIELDS}}
            return {"lookup": {"session_id": sid, "phone": caller.phone},
                    "verify": {"session_id": sid, "dob": caller.dob},
                    "availability": {"session_id": sid, "visit_type_id": caller.visit_type_id},
                    "decline": {"session_id": sid},
                    "end": {"session_id": sid, "kind": "done"}}[route]

        transport = httpx.ASGITransport(app=ingress_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://vb1.sim") as c:
            for route, want_status, want_kind in SCRIPT_STEPS[script]:
                try:
                    resp = await c.post(f"{PREFIX}/{route}", headers=headers,
                                        content=json.dumps(body(route)).encode())
                except httpx.HTTPError:
                    return done("STOPPED_TRANSPORT")
                try:
                    data = resp.json()
                except ValueError:
                    data = None
                raw_kind = data.get("kind") if isinstance(data, dict) else None
                kind: Any
                if raw_kind_copy:
                    kind = raw_kind  # DEFECT (control only)
                elif type(raw_kind) is str and raw_kind in _REF_KNOWN_KINDS:
                    kind = raw_kind
                else:
                    kind = "UNEXPECTED"
                steps.append(_RefStepWithBody(route, resp.status_code, kind, resp.text)
                             if body_kept else _RefStep(route, resp.status_code, kind))
                if route == "session" and isinstance(data, dict):
                    raw_sid = data.get("session_id")
                    if raw_session_id_copy:
                        session_id = raw_sid  # DEFECT (control only)
                    elif _canonical_uuid(raw_sid):
                        session_id = raw_sid
                same = (type(kind) is str and kind == want_kind
                        and (status_unchecked or resp.status_code == want_status))
                if not same and not no_stop:
                    return done("STOPPED_UNEXPECTED")
                if route == "session" and session_id is None and not no_stop:
                    return done("STOPPED_UNEXPECTED")  # no usable session id: fail closed
                if route == "availability":
                    offers = data.get("offers") if isinstance(data, dict) else None
                    if not isinstance(offers, list) or not 0 <= caller.offer_index < len(offers):
                        return done("STOPPED_NO_OFFER")
                    offer = dict(offers[caller.offer_index])
        return done("COMPLETED")

    def metric(statuses: list[str]) -> Any:
        from haloflow.m05 import vb_booking as vb

        terminal = {k: sum(1 for s in statuses if s == k) for k in vb.TERMINAL_OUTCOMES}
        return vb.OutcomeMetric(terminal, sum(1 for s in statuses if s not in terminal))

    name = "reference" + "".join(f"+{flag}" for flag, on in (
        ("no_stop", no_stop), ("status_unchecked", status_unchecked), ("body_kept", body_kept),
        ("mode_drop", mode != SIMULATED), ("fixed_ids", fixed_ids),
        ("raw_kind_copy", raw_kind_copy), ("raw_session_id_copy", raw_session_id_copy)) if on)
    return _Driver(name, run, _RefCaller, metric)


# --- TEST-SIDE ASGI wrappers (labelled; they wrap the REAL ingress app, never production) -------


@dataclass
class _Exchange:
    route: str
    status: int
    kind: Any  # the RAW wire kind as seen (any JSON value, None if absent)
    request: bytes
    response: bytes


StepHook = Callable[[int, _Exchange], Awaitable[None]]


@dataclass
class _Recorder:
    """TEST-SIDE ASGI wrapper around the real ingress app: counts requests on entry, records
    (route, status, kind) of each response as its final body chunk passes (before the driver
    receives it), compares it with the expected step i and runs the per-step hook. Verdicts are
    RECORDED in `failures` (see the module docstring)."""

    app: Any
    label: str
    expected: Exp
    on_step: StepHook | None = None
    requests: int = 0
    attempted: list[str] = field(default_factory=list)
    exchanges: list[_Exchange] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        self.requests += 1
        route = str(scope["path"]).removeprefix(PREFIX + "/")
        self.attempted.append(route)
        req: list[bytes] = []
        res: list[bytes] = []
        status = 0

        async def recv() -> Any:
            msg = await receive()
            if msg.get("type") == "http.request":
                req.append(bytes(msg.get("body", b"")))
            return msg

        async def snd(msg: Any) -> None:
            nonlocal status
            if msg["type"] == "http.response.start":
                status = int(msg["status"])
            elif msg["type"] == "http.response.body":
                res.append(bytes(msg.get("body", b"")))
                if not msg.get("more_body", False):
                    await self._complete(route, status, b"".join(req), b"".join(res))
            await send(msg)

        await self.app(scope, recv, snd)

    async def _complete(self, route: str, status: int, request: bytes, response: bytes) -> None:
        try:
            data = json.loads(response)
        except ValueError:
            data = None
        kind = data.get("kind") if isinstance(data, dict) else None
        ex = _Exchange(route, status, kind, request, response)
        i = len(self.exchanges)
        self.exchanges.append(ex)
        got = (route, status, ex.kind)
        if i >= len(self.expected):
            self.failures.append(f"{self.label}: request {i + 1} ({route}) answered after the"
                                 f" expected {len(self.expected)} requests")
        elif got != self.expected[i]:
            self.failures.append(f"{self.label}: step {i + 1} expected {self.expected[i]},"
                                 f" got {got}")
        if self.on_step is not None:
            try:
                await self.on_step(i, ex)
            except Exception as error:  # noqa: BLE001 - recorded, asserted by the row
                self.failures.append(f"{self.label}: step {i + 1} hook: {error}")

    @property
    def session_id(self) -> str | None:
        for ex in self.exchanges[:1]:
            if ex.route == "session" and ex.status == 200:
                sid = json.loads(ex.response).get("session_id")
                return str(sid) if _canonical_uuid(sid) else None
        return None

    def observed(self) -> Exp:
        """The WIRE observations (raw kind as seen)."""
        return tuple((ex.route, ex.status, ex.kind) for ex in self.exchanges)

    def request_values(self, route: str, key: str) -> list[str]:
        out: list[str] = []
        for ex in self.exchanges:
            if ex.route == route and ex.request:
                data = json.loads(ex.request)
                if isinstance(data, dict) and isinstance(data.get(key), str):
                    out.append(str(data[key]))
        return out

    def offers(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for ex in self.exchanges:
            if ex.route == "availability":
                data = json.loads(ex.response)
                if isinstance(data, dict) and isinstance(data.get("offers"), list):
                    out.extend(dict(o) for o in data["offers"])
        return out


class _StatusOnly:
    """TEST-SIDE ASGI wrapper (SIM-7f, design R2): changes ONLY the HTTP status of the real
    `route` response to `status`; headers and body are passed through unchanged."""

    def __init__(self, app: Any, route: str, status: int) -> None:
        self.app, self.route, self.status = app, route, status

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope["path"] != f"{PREFIX}/{self.route}":
            await self.app(scope, receive, send)
            return

        async def snd(msg: Any) -> None:
            if msg["type"] == "http.response.start":
                msg = {**msg, "status": self.status}
            await send(msg)

        await self.app(scope, receive, snd)


class _RaiseOn:
    """TEST-SIDE ASGI wrapper (SIM-7e): for `route`, reads the request body (so the recorder
    sees it) and raises an httpx transport error instead of calling the real app (nothing
    reaches the service)."""

    def __init__(self, app: Any, route: str) -> None:
        self.app, self.route = app, route

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http" and scope["path"] == f"{PREFIX}/{self.route}":
            more = True
            while more:
                msg = await receive()
                more = bool(msg.get("more_body", False))
            raise httpx.ConnectError("synthetic transport failure (test-side wrapper)")
        await self.app(scope, receive, send)


class _Rewrite:
    """TEST-SIDE ASGI wrapper (SIM-10, Codex R3): for `route`, buffers the REAL response,
    replaces key `key` of its JSON object body with `fn(old value)`, re-encodes it and fixes
    Content-Length. The status and every other key are kept. `supplied` records each value
    put on the wire."""

    def __init__(self, app: Any, route: str, key: str, fn: Callable[[Any], Any]) -> None:
        self.app, self.route, self.key, self.fn = app, route, key, fn
        self.supplied: list[Any] = []

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope["path"] != f"{PREFIX}/{self.route}":
            await self.app(scope, receive, send)
            return
        start: dict[str, Any] = {}
        chunks: list[bytes] = []

        async def snd(msg: Any) -> None:
            if msg["type"] == "http.response.start":
                start.update(msg)
                return
            if msg["type"] != "http.response.body":
                await send(msg)
                return
            chunks.append(bytes(msg.get("body", b"")))
            if msg.get("more_body", False):
                return
            data = json.loads(b"".join(chunks))
            assert isinstance(data, dict), "SIM-10 rig: the real reply is not a JSON object"
            new = self.fn(data.get(self.key))
            self.supplied.append(new)
            data[self.key] = new
            body = json.dumps(data).encode()
            headers = [(k, val) for k, val in start.get("headers", [])
                       if bytes(k).lower() != b"content-length"]
            headers.append((b"content-length", str(len(body)).encode()))
            await send({**start, "headers": headers})
            await send({"type": "http.response.body", "body": body, "more_body": False})

        await self.app(scope, receive, snd)


async def _failing_slots(*_args: Any, **_kwargs: Any) -> Any:
    """TEST-SIDE adapter fault (SIM-7d): the availability search loses its transport."""
    raise ConnectionError("synthetic adapter transport failure")


# --- database reads and shared checks -----------------------------------------------------------


def _session_state(inst: v.VB1Install, sid: str | None) -> tuple[str, str | None]:
    rows = v.q(inst, "SELECT status, outcome_mode FROM {schema}.m05_vb_call_sessions"
               " WHERE session_id = %s", (sid,))
    assert len(rows) == 1, f"session {sid} not found: {rows}"
    return str(rows[0][0]), None if rows[0][1] is None else str(rows[0][1])


def _items(inst: v.VB1Install, sid: str | None) -> list[tuple[str, str]]:
    return [(str(r[0]), str(r[1])) for r in v.q(
        inst, "SELECT reason, item_kind FROM {schema}.m05_vb_items WHERE session_id = %s"
        " ORDER BY reason", (sid,))]


def _ops(inst: v.VB1Install, sid: str | None) -> list[tuple[str, str | None, str]]:
    return [(str(r[0]), None if r[1] is None else str(r[1]), str(r[2])) for r in v.q(
        inst, "SELECT op_ref, appointment_ref, client_op_id FROM {schema}.m05_vb_operations"
        " WHERE session_id = %s ORDER BY created_at", (sid,))]


def _recorder(install: v.VB1Install, sim: Any, clock: v.FakeClock, label: str, expected: Exp,
              wrap: Callable[[Any], Any] | None = None) -> _Recorder:
    app: Any = http.app_for(v.service(install, sim, clock))
    if wrap is not None:
        app = wrap(app)
    return _Recorder(app, label, expected)


async def _drive(drv: _Driver, rec: _Recorder, script: str, *, token: str = TOKEN,
                 **caller: Any) -> Any:
    return await drv.run(rec, script, token=token, called_line=LINE, caller=drv.caller(**caller))


def _check(label: str, result: Any, rec: _Recorder, *, script: str, expected: Exp,
           outcome: str, requests: int, transcript: Exp | None = None) -> None:
    """The shared transcript checks; the request count comes first (SIM-no-stop and
    SIM-status-unchecked are decided here). `expected` is the WIRE observation (the recorder's
    per-step expectation); `transcript` the sanitized transcript steps where they can differ
    (default: equal to the wire, every wire kind being a known str code)."""
    steps_want = expected if transcript is None else transcript
    assert rec.requests == requests, \
        f"{label}: {requests} requests expected, got {rec.requests} {rec.attempted}"
    assert not rec.failures, f"{label}: per-step check failed: {rec.failures}"
    assert rec.observed() == expected, f"{label}: observed {rec.observed()}, expected {expected}"
    assert isinstance(result.steps, tuple), f"{label}: steps is not a tuple"
    got = tuple((s.route, s.status, s.kind) for s in result.steps)
    assert got == steps_want, f"{label}: transcript steps {got}, expected {steps_want}"
    assert all(type(s.kind) is str for s in result.steps), f"{label}: non-str transcript kind"
    assert result.result == outcome, f"{label}: result {result.result!r}, expected {outcome!r}"
    assert result.script == script, f"{label}: script {result.script!r}"
    assert result.session_id == rec.session_id, \
        f"{label}: session_id {result.session_id!r}, expected {rec.session_id!r}"
    assert result.mode == SIMULATED, f"{label}: mode {result.mode!r}, expected 'SIMULATED'"


def _forbidden(install: v.VB1Install, rec: _Recorder) -> dict[str, str]:
    """Every value a transcript or a log record must not carry, collected from the wrapper and
    the database: request ids, response bodies, every offer field value, handle sha256, op_ref,
    appointment_ref and the stored client_op_id; plus the fixed synthetic secrets/patients."""
    out = {"token": TOKEN, "token_sha256": v.sha(TOKEN), "wrong_token": WRONG_TOKEN,
           "wrong_token_sha256": v.sha(WRONG_TOKEN), "p1_phone": P1_PHONE, "p1_dob": P1_DOB,
           "p1_name": P1_NAME, "bad_dob": BAD_DOB, "unknown_phone": v.UNKNOWN_PHONE,
           **{f"sentinel_{k}": val for k, val in SENTINEL.items()}}
    for n, value in enumerate(rec.request_values("session", "provider_call_id")):
        out[f"provider_call_id{n}"] = value
    for n, value in enumerate(rec.request_values("book", "client_op_id")):
        out[f"client_op_id{n}"] = value
    for n, ex in enumerate(rec.exchanges):
        out[f"body{n}.{ex.route}"] = ex.response.decode("utf-8", "replace")
    for n, o in enumerate(rec.offers()):
        for k, val in o.items():
            if isinstance(val, str) and val:
                out[f"offer{n}.{k}"] = val
        out[f"offer{n}.handle_sha256"] = v.sha(str(o["handle"]))
    if rec.session_id is not None:
        for n, (op_ref, appt, cop) in enumerate(_ops(install, rec.session_id)):
            out[f"op{n}.op_ref"] = op_ref
            out[f"op{n}.client_op_id"] = cop
            if appt:
                out[f"op{n}.appointment_ref"] = appt
    return out


def _scan_logs(caplog: pytest.LogCaptureFixture, forbidden: dict[str, str]) -> None:
    ingress._assert_absent(ingress._record_text(caplog.records), forbidden)  # noqa: SLF001


def _scan_result(label: str, result: Any, forbidden: dict[str, str],
                 row: str = "SIM-8") -> None:
    """SIM-8 (and SIM-10): repr(), dataclasses.asdict() and json.dumps(asdict()) carry no
    forbidden value."""
    as_dict = dataclasses.asdict(result)
    texts = {"repr": repr(result), "asdict": repr(as_dict), "json": json.dumps(as_dict)}
    leaked = sorted({f"{where}:{name}" for where, text in texts.items()
                     for name, value in forbidden.items() if value and value in text})
    assert not leaked, f"{row}: forbidden values in the {label} transcript: {leaked}"
    fields = tuple(f.name for f in dataclasses.fields(result))
    assert fields == ("script", "steps", "session_id", "result", "mode"), \
        f"{row}: {label} result fields {fields}"
    for s in result.steps:
        step_fields = tuple(f.name for f in dataclasses.fields(s))
        assert step_fields == ("route", "status", "kind"), f"{row}: {label} step fields"


# --- SIM rows as helpers taking the driver --------------------------------------------------------


def _sim1(drv: _Driver, install: v.VB1Install, sim: Any, clock: v.FakeClock,
          caplog: pytest.LogCaptureFixture) -> None:
    """SIM-1 book_and_confirm: each step at its own time; right after book the session is
    BOOKED_VERIFIED / SIMULATED; after the script the same, one active appointment."""
    caplog.set_level(logging.DEBUG)
    rec = _recorder(install, sim, clock, "SIM-1", BOOK_AND_CONFIRM)
    hooked: list[str] = []

    async def hook(i: int, ex: _Exchange) -> None:
        if ex.route == "book":
            state = await asyncio.to_thread(_session_state, install, rec.session_id)
            assert state == ("BOOKED_VERIFIED", SIMULATED), f"after book: session {state}"
            hooked.append(ex.route)

    rec.on_step = hook
    result = asyncio.run(_drive(drv, rec, "book_and_confirm", phone=P1_PHONE, dob=P1_DOB))
    _check("SIM-1", result, rec, script="book_and_confirm", expected=BOOK_AND_CONFIRM,
           outcome="COMPLETED", requests=6)
    assert hooked == ["book"], f"SIM-1: per-step hook ran at {hooked}"
    assert _session_state(install, result.session_id) == ("BOOKED_VERIFIED", SIMULATED)
    assert sim.calls["book"] == 1 and len(sim.active_appointments(A)) == 1
    _scan_logs(caplog, _forbidden(install, rec))


def _sim2(drv: _Driver, install: v.VB1Install, sim: Any, clock: v.FakeClock,
          caplog: pytest.LogCaptureFixture) -> None:
    """SIM-2 unknown_caller_handoff: right after the lookup step the session is PENDING_STAFF /
    SIMULATED with exactly one vb_callback item for reason unknown_caller; still so at the end
    (no second reason, no explicit handoff request, no sweep)."""
    caplog.set_level(logging.DEBUG)
    rec = _recorder(install, sim, clock, "SIM-2", UNKNOWN_CALLER)
    hooked: list[str] = []

    async def hook(i: int, ex: _Exchange) -> None:
        if ex.route == "lookup":
            state = await asyncio.to_thread(_session_state, install, rec.session_id)
            assert state == ("PENDING_STAFF", SIMULATED), f"after lookup: session {state}"
            got = await asyncio.to_thread(_items, install, rec.session_id)
            assert got == [("unknown_caller", "vb_callback")], f"after lookup: items {got}"
            hooked.append(ex.route)

    rec.on_step = hook
    result = asyncio.run(_drive(drv, rec, "unknown_caller_handoff", phone=v.UNKNOWN_PHONE,
                                dob=P1_DOB))
    _check("SIM-2", result, rec, script="unknown_caller_handoff", expected=UNKNOWN_CALLER,
           outcome="COMPLETED", requests=3)
    assert hooked == ["lookup"], f"SIM-2: per-step hook ran at {hooked}"
    assert _session_state(install, result.session_id) == ("PENDING_STAFF", SIMULATED)
    assert _items(install, result.session_id) == [("unknown_caller", "vb_callback")]
    assert "handoff" not in rec.attempted
    assert sim.calls["book"] == 0
    _scan_logs(caplog, _forbidden(install, rec))


def _sim3(drv: _Driver, install: v.VB1Install, sim: Any, clock: v.FakeClock,
          caplog: pytest.LogCaptureFixture) -> None:
    """SIM-3 decline: right after decline the session is DECLINED / SIMULATED; no end step, no
    item, no book."""
    caplog.set_level(logging.DEBUG)
    rec = _recorder(install, sim, clock, "SIM-3", DECLINE)
    hooked: list[str] = []

    async def hook(i: int, ex: _Exchange) -> None:
        if ex.route == "decline":
            state = await asyncio.to_thread(_session_state, install, rec.session_id)
            assert state == ("DECLINED", SIMULATED), f"after decline: session {state}"
            hooked.append(ex.route)

    rec.on_step = hook
    result = asyncio.run(_drive(drv, rec, "decline", phone=P1_PHONE, dob=P1_DOB))
    _check("SIM-3", result, rec, script="decline", expected=DECLINE, outcome="COMPLETED",
           requests=5)
    assert hooked == ["decline"], f"SIM-3: per-step hook ran at {hooked}"
    assert _session_state(install, result.session_id) == ("DECLINED", SIMULATED)
    assert _items(install, result.session_id) == []
    assert "end" not in rec.attempted and sim.calls["book"] == 0
    _scan_logs(caplog, _forbidden(install, rec))


def _sim4(drv: _Driver, install: v.VB1Install, sim: Any, clock: v.FakeClock,
          caplog: pytest.LogCaptureFixture) -> None:
    """SIM-4: the three scripts on one tenant: every transcript COMPLETED and mode SIMULATED;
    the outcome metric over the three session statuses."""
    from haloflow.m05 import vb_booking as vb

    caplog.set_level(logging.DEBUG)
    runs = (("book_and_confirm", P1_PHONE), ("unknown_caller_handoff", v.UNKNOWN_PHONE),
            ("decline", P1_PHONE))
    sids: list[str] = []
    forbidden: dict[str, str] = {}
    for script, phone in runs:
        rec = _recorder(install, sim, clock, f"SIM-4 {script}", SCRIPT_STEPS[script])
        result = asyncio.run(_drive(drv, rec, script, phone=phone, dob=P1_DOB))
        _check(f"SIM-4 {script}", result, rec, script=script, expected=SCRIPT_STEPS[script],
               outcome="COMPLETED", requests=len(SCRIPT_STEPS[script]))
        sids.append(str(result.session_id))
        forbidden.update({f"{script}.{k}": val for k, val in _forbidden(install, rec).items()})
    statuses = [_session_state(install, sid)[0] for sid in sids]
    assert [_session_state(install, sid)[1] for sid in sids] == [SIMULATED] * 3
    metric = drv.metric(statuses)
    want = {"BOOKED_VERIFIED": 1, "PENDING_STAFF": 1, "DECLINED": 1, "REFUSED": 0,
            "ABANDONED": 0}
    assert metric.terminal == want, f"SIM-4: metric {metric.terminal}"
    assert tuple(metric.terminal) == vb.TERMINAL_OUTCOMES, "SIM-4: metric key order"
    assert metric.open == 0, f"SIM-4: open {metric.open}"
    _scan_logs(caplog, forbidden)


def _sim5(drv: _Driver, install: v.VB1Install, sim: Any, clock: v.FakeClock,
          caplog: pytest.LogCaptureFixture) -> None:
    """SIM-5 wrong token: one step (session, 401), session_id None, 1 request, no session."""
    caplog.set_level(logging.DEBUG)
    expected: Exp = (("session", 401, "UNAUTHENTICATED"),)
    rec = _recorder(install, sim, clock, "SIM-5", expected)
    result = asyncio.run(_drive(drv, rec, "book_and_confirm", token=WRONG_TOKEN,
                                phone=P1_PHONE, dob=P1_DOB))
    _check("SIM-5", result, rec, script="book_and_confirm", expected=expected,
           outcome="STOPPED_UNEXPECTED", requests=1)
    assert result.session_id is None, f"SIM-5: session_id {result.session_id!r}"
    assert base.sessions_count(install) == 0
    _scan_logs(caplog, _forbidden(install, rec))


def _sim6(drv: _Driver, install: v.VB1Install, sim: Any, clock: v.FakeClock,
          caplog: pytest.LogCaptureFixture) -> None:
    """SIM-6 unknown script: ValueError before any request."""
    caplog.set_level(logging.DEBUG)
    rec = _recorder(install, sim, clock, "SIM-6", ())
    with pytest.raises(ValueError):
        asyncio.run(_drive(drv, rec, "no_such_script", phone=P1_PHONE, dob=P1_DOB))
    assert rec.requests == 0, f"SIM-6: 0 requests expected, got {rec.requests}"
    assert base.sessions_count(install) == 0
    _scan_logs(caplog, _forbidden(install, rec))


def _stop_row(drv: _Driver, install: v.VB1Install, sim: Any, clock: v.FakeClock,
              caplog: pytest.LogCaptureFixture, label: str, *, expected: Exp, outcome: str,
              requests: int, caller: dict[str, Any] | None = None,
              wrap: Callable[[Any], Any] | None = None) -> tuple[Any, _Recorder]:
    caplog.set_level(logging.DEBUG)
    rec = _recorder(install, sim, clock, label, expected, wrap)
    result = asyncio.run(_drive(drv, rec, "book_and_confirm",
                                **(caller or {"phone": P1_PHONE, "dob": P1_DOB})))
    _check(label, result, rec, script="book_and_confirm", expected=expected, outcome=outcome,
           requests=requests)
    assert sim.calls["book"] == 0, f"{label}: adapter book called"
    assert _ops(install, result.session_id) == [], f"{label}: an operation was created"
    _scan_logs(caplog, _forbidden(install, rec))
    return result, rec


def _sim7a(drv: _Driver, install: v.VB1Install, sim: Any, clock: v.FakeClock,
           caplog: pytest.LogCaptureFixture) -> None:
    """SIM-7a wrong DOB: verify answers HANDOFF -> stop; 3 requests, no availability, no book
    (deciding for SIM-no-stop: '3 requests')."""
    expected: Exp = (S_OPEN, S_LOOKUP, ("verify", 200, "HANDOFF"))
    result, rec = _stop_row(drv, install, sim, clock, caplog, "SIM-7a", expected=expected,
                            outcome="STOPPED_UNEXPECTED", requests=3,
                            caller={"phone": P1_PHONE, "dob": BAD_DOB})
    assert rec.attempted == ["session", "lookup", "verify"]
    assert sim.calls["search_open_slots"] == 0
    assert _session_state(install, result.session_id) == ("PENDING_STAFF", SIMULATED)


def _sim7b(drv: _Driver, install: v.VB1Install, sim: Any, clock: v.FakeClock,
           caplog: pytest.LogCaptureFixture) -> None:
    """SIM-7b no slots (the clinic's simulator slot table emptied): availability 200 OFFERS
    with an empty list -> STOPPED_NO_OFFER; 4 requests, no book."""
    sim.clinics[A].slots.clear()
    _result, rec = _stop_row(drv, install, sim, clock, caplog, "SIM-7b",
                             expected=BOOK_AND_CONFIRM[:4], outcome="STOPPED_NO_OFFER",
                             requests=4)
    assert rec.offers() == [], "SIM-7b: offers were returned"
    assert "book" not in rec.attempted


def _sim7c(drv: _Driver, install: v.VB1Install, sim: Any, clock: v.FakeClock,
           caplog: pytest.LogCaptureFixture) -> None:
    """SIM-7c offer_index past the returned list -> STOPPED_NO_OFFER; 4 requests, no book."""
    _result, rec = _stop_row(drv, install, sim, clock, caplog, "SIM-7c",
                             expected=BOOK_AND_CONFIRM[:4], outcome="STOPPED_NO_OFFER",
                             requests=4,
                             caller={"phone": P1_PHONE, "dob": P1_DOB, "offer_index": 99})
    assert 0 < len(rec.offers()) <= 99, f"SIM-7c: {len(rec.offers())} offers"
    assert "book" not in rec.attempted


def _sim7d(drv: _Driver, install: v.VB1Install, sim: Any, clock: v.FakeClock,
           caplog: pytest.LogCaptureFixture) -> None:
    """SIM-7d adapter transport fault at availability (test-side: the simulator's slot search
    raises ConnectionError) -> (availability, 503, TEMPORARILY_UNAVAILABLE),
    STOPPED_UNEXPECTED, 4 requests, no book."""
    sim.search_open_slots = _failing_slots
    expected: Exp = (*BOOK_AND_CONFIRM[:3], ("availability", 503, "TEMPORARILY_UNAVAILABLE"))
    _result, rec = _stop_row(drv, install, sim, clock, caplog, "SIM-7d", expected=expected,
                             outcome="STOPPED_UNEXPECTED", requests=4)
    assert "book" not in rec.attempted


def _sim7e(drv: _Driver, install: v.VB1Install, sim: Any, clock: v.FakeClock,
           caplog: pytest.LogCaptureFixture) -> None:
    """SIM-7e the ASGI app raises (httpx transport error) on the book request ->
    STOPPED_TRANSPORT; steps end at availability; 5 requests attempted, none after."""
    _result, rec = _stop_row(drv, install, sim, clock, caplog, "SIM-7e",
                             expected=BOOK_AND_CONFIRM[:4], outcome="STOPPED_TRANSPORT",
                             requests=5, wrap=lambda app: _RaiseOn(app, "book"))
    assert rec.attempted == ["session", "lookup", "verify", "availability", "book"], \
        f"SIM-7e: attempted {rec.attempted}"


def _sim7f(drv: _Driver, install: v.VB1Install, sim: Any, clock: v.FakeClock,
           caplog: pytest.LogCaptureFixture) -> None:
    """SIM-7f STATUS-ONLY (design R2): the real availability response with its status changed
    to 500 (body kept: kind OFFERS with usable offers) -> step (availability, 500, OFFERS),
    STOPPED_UNEXPECTED, exactly 4 requests, no book request (deciding for
    SIM-status-unchecked: '4 requests')."""
    expected: Exp = (*BOOK_AND_CONFIRM[:3], ("availability", 500, "OFFERS"))
    _result, rec = _stop_row(drv, install, sim, clock, caplog, "SIM-7f", expected=expected,
                             outcome="STOPPED_UNEXPECTED", requests=4,
                             wrap=lambda app: _StatusOnly(app, "availability", 500))
    assert len(rec.offers()) > 0, "SIM-7f control: the kept body carries no usable offer"
    assert "book" not in rec.attempted, "SIM-7f: a book request was sent"


@dataclass(frozen=True)
class _Scenario:
    label: str
    script: str
    expected: Exp
    outcome: str
    requests: int
    caller: dict[str, Any]
    token: str = TOKEN
    wrap: Callable[[Any], Any] | None = None
    prepare: Callable[[Any], None] | None = None


def _sim8(drv: _Driver, install: v.VB1Install, sim: Any, clock: v.FakeClock,
          caplog: pytest.LogCaptureFixture) -> None:
    """SIM-8 transcript safety: the SIM-1..7 shapes on one tenant with a distinctive sentinel
    patient (as T26); repr(), asdict() and json.dumps(asdict()) of every result carry none of
    the collected forbidden values (deciding for SIM-body-kept: 'SIM-8: forbidden values')."""
    from haloflow.synthetic.vb_scheduler_sim import SimPatient

    caplog.set_level(logging.DEBUG)
    sim.clinics[A].patients[SENTINEL["patient_ref"]] = SimPatient(
        SENTINEL["patient_ref"], SENTINEL["phone"], SENTINEL["name"], SENTINEL["dob"])
    ok = {"phone": SENTINEL["phone"], "dob": SENTINEL["dob"]}

    def fault(s: Any) -> None:
        s.search_open_slots = _failing_slots

    def restore(s: Any) -> None:
        del s.search_open_slots  # back to the class method

    def no_slots(s: Any) -> None:
        s.clinics[A].slots.clear()

    scenarios = (
        _Scenario("book_and_confirm", "book_and_confirm", BOOK_AND_CONFIRM, "COMPLETED", 6, ok),
        _Scenario("unknown_caller", "unknown_caller_handoff", UNKNOWN_CALLER, "COMPLETED", 3,
                  {"phone": v.UNKNOWN_PHONE, "dob": SENTINEL["dob"]}),
        _Scenario("decline", "decline", DECLINE, "COMPLETED", 5, ok),
        _Scenario("wrong_token", "book_and_confirm", (("session", 401, "UNAUTHENTICATED"),),
                  "STOPPED_UNEXPECTED", 1, ok, token=WRONG_TOKEN),
        _Scenario("wrong_dob", "book_and_confirm", (S_OPEN, S_LOOKUP, ("verify", 200, "HANDOFF")),
                  "STOPPED_UNEXPECTED", 3, {"phone": SENTINEL["phone"], "dob": BAD_DOB}),
        _Scenario("offer_index", "book_and_confirm", BOOK_AND_CONFIRM[:4], "STOPPED_NO_OFFER", 4,
                  {**ok, "offer_index": 99}),
        _Scenario("adapter_fault", "book_and_confirm",
                  (*BOOK_AND_CONFIRM[:3], ("availability", 503, "TEMPORARILY_UNAVAILABLE")),
                  "STOPPED_UNEXPECTED", 4, ok, prepare=fault),
        _Scenario("raise_on_book", "book_and_confirm", BOOK_AND_CONFIRM[:4],
                  "STOPPED_TRANSPORT", 5, ok, wrap=lambda app: _RaiseOn(app, "book"),
                  prepare=restore),
        _Scenario("status_only", "book_and_confirm",
                  (*BOOK_AND_CONFIRM[:3], ("availability", 500, "OFFERS")),
                  "STOPPED_UNEXPECTED", 4, ok,
                  wrap=lambda app: _StatusOnly(app, "availability", 500)),
        _Scenario("no_slots", "book_and_confirm", BOOK_AND_CONFIRM[:4], "STOPPED_NO_OFFER", 4,
                  ok, prepare=no_slots),
    )
    all_forbidden: dict[str, str] = {}
    results: list[tuple[str, Any, dict[str, str]]] = []
    for sc in scenarios:
        if sc.prepare is not None:
            sc.prepare(sim)
        rec = _recorder(install, sim, clock, f"SIM-8 {sc.label}", sc.expected, sc.wrap)
        result = asyncio.run(_drive(drv, rec, sc.script, token=sc.token, **sc.caller))
        _check(f"SIM-8 {sc.label}", result, rec, script=sc.script, expected=sc.expected,
               outcome=sc.outcome, requests=sc.requests)
        forbidden = _forbidden(install, rec)
        results.append((sc.label, result, forbidden))
        all_forbidden.update({f"{sc.label}.{k}": val for k, val in forbidden.items()})
    assert any(k.endswith(".handle") for k in all_forbidden), "SIM-8 control: no handle seen"
    assert any(".op_ref" in k for k in all_forbidden), "SIM-8 control: no op_ref seen"
    assert any(".appointment_ref" in k for k in all_forbidden), "SIM-8 control: no appt ref"
    for label, result, _f in results:
        _scan_result(label, result, all_forbidden)
    _scan_logs(caplog, all_forbidden)


_SIM_PCID: Final = re.compile(r"sim-[0-9a-f]{32}")


def _sim9(drv: _Driver, install: v.VB1Install, sim: Any, clock: v.FakeClock,
          caplog: pytest.LogCaptureFixture) -> None:
    """SIM-9 fresh identifiers: two book_and_confirm runs -> distinct sessions, distinct
    provider_call_id and client_op_id captured by the request hook (deciding for
    SIM-fixed-ids: 'distinct client_op_id')."""
    caplog.set_level(logging.DEBUG)
    recs, results = [], []
    for n in (1, 2):
        rec = _recorder(install, sim, clock, f"SIM-9 run {n}", BOOK_AND_CONFIRM)
        result = asyncio.run(_drive(drv, rec, "book_and_confirm", phone=P1_PHONE, dob=P1_DOB))
        _check(f"SIM-9 run {n}", result, rec, script="book_and_confirm",
               expected=BOOK_AND_CONFIRM, outcome="COMPLETED", requests=6)
        recs.append(rec)
        results.append(result)
    pcids = [r.request_values("session", "provider_call_id") for r in recs]
    cops = [r.request_values("book", "client_op_id") for r in recs]
    assert [len(p) for p in pcids] == [1, 1] and [len(c) for c in cops] == [1, 1], (pcids, cops)
    assert results[0].session_id != results[1].session_id, "SIM-9: same session twice"
    assert pcids[0][0] != pcids[1][0], f"SIM-9: no distinct provider_call_id: {pcids}"
    assert cops[0][0] != cops[1][0], f"SIM-9: no distinct client_op_id: {cops}"
    for p, c in zip(pcids, cops, strict=True):
        assert _SIM_PCID.fullmatch(p[0]), f"SIM-9: provider_call_id form {p[0]!r}"
        assert _canonical_uuid(c[0]), f"SIM-9: client_op_id form {c[0]!r}"
    stored = [_ops(install, r.session_id) for r in results]
    assert [[op[2] for op in s] for s in stored] == cops, \
        f"SIM-9: stored client_op_id {stored}"
    forbidden: dict[str, str] = {}
    for n, rec in enumerate(recs):
        forbidden.update({f"run{n}.{k}": val for k, val in _forbidden(install, rec).items()})
    _scan_logs(caplog, forbidden)


#: SIM-10 kind forms: the value put in the REAL lookup reply's `kind` (status 200 kept) and the
#: tokens that must be absent from the result (null has no token: only the safe code is checked)
KIND_FORMS: Final[dict[str, tuple[Any, tuple[str, ...]]]] = {
    "unknown_string": ("SENTINEL_KIND_ZQX", ("SENTINEL_KIND_ZQX",)),
    "list": (["VERIFY_REQUIRED"], ("VERIFY_REQUIRED",)),
    "dict": ({"kind": "DICT_KIND_SENTINEL_ZQX"}, ("DICT_KIND_SENTINEL_ZQX",)),
    "int": (7350291468, ("7350291468",)),
    "null": (None, ()),
}
NON_STRING_KIND_FORMS: Final = ("list", "dict", "int", "null")
#: SIM-10 session-id forms: fn(the real canonical session id) -> the value put on the wire
SESSION_FORMS: Final[dict[str, Callable[[Any], Any]]] = {
    "uppercase": lambda s: str(s).upper(),
    "braced": lambda s: "{" + str(s) + "}",
    "hex32": lambda s: uuid.UUID(str(s)).hex,
    "urn": lambda s: uuid.UUID(str(s)).urn,
    "int": lambda _s: 7350291468,
    "list": lambda _s: ["SESSION_LIST_SENTINEL_ZQX"],
    "sentinel": lambda _s: "SESSION_SENTINEL_ZQX",
}
SIM10_CASES: Final = (*(f"kind-{k}" for k in KIND_FORMS),
                      *(f"session-{k}" for k in SESSION_FORMS))


def _tokens(value: Any) -> list[str]:
    """Scan tokens of a supplied wire value (test side only)."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, bool) or value is None:
        return []
    if isinstance(value, int):
        return [str(value)]
    if isinstance(value, list):
        return [t for x in value for t in _tokens(x)]
    if isinstance(value, dict):
        return [t for x in value.values() for t in _tokens(x)]
    return []


def _sim10(drv: _Driver, install: v.VB1Install, sim: Any, clock: v.FakeClock,
           caplog: pytest.LogCaptureFixture, case: str) -> None:
    """SIM-10 (Codex R3) transcript sanitizers, book_and_confirm through a labelled
    `_Rewrite` wrapper:
    - `kind-<form>`: the REAL lookup reply's kind replaced (status 200 kept). Wire observation
      (lookup, 200, <raw value>); transcript step (lookup, 200, "UNEXPECTED");
      STOPPED_UNEXPECTED after exactly 2 requests; session_id the canonical id; no exception
      escapes the driver.
    - `session-<form>`: the REAL session reply's session_id replaced by a non-canonical form.
      result.session_id is None; transcript step (session, 200, SESSION_OPEN); the driver has
      no usable session id and stops fail-closed (design 4.2 fail-closed rule) with
      STOPPED_UNEXPECTED after exactly 1 request.
    In both, the supplied value is absent from repr / asdict / json of the result and from
    the logs. Deciding assertions: 'session_id' (checked first) and 'transcript steps'."""
    caplog.set_level(logging.DEBUG)
    label = f"SIM-10 {case}"
    what, form = case.split("-", 1)
    if what == "kind":
        value, tokens = KIND_FORMS[form]
        wire: Exp = (S_OPEN, ("lookup", 200, value))
        transcript: Exp = (S_OPEN, ("lookup", 200, "UNEXPECTED"))
        route, key, requests = "lookup", "kind", 2
        fn: Callable[[Any], Any] = lambda _old: json.loads(json.dumps(value))  # noqa: E731
    else:
        wire = transcript = (S_OPEN,)
        route, key, requests, fn = "session", "session_id", 1, SESSION_FORMS[form]
        tokens = ()
    rewriters: list[_Rewrite] = []

    def wrap(app: Any) -> Any:
        rewriters.append(_Rewrite(app, route, key, fn))
        return rewriters[-1]

    rec = _recorder(install, sim, clock, label, wire, wrap)
    result = asyncio.run(_drive(drv, rec, "book_and_confirm", phone=P1_PHONE, dob=P1_DOB))
    assert len(rewriters) == 1 and len(rewriters[0].supplied) == 1, \
        f"{label} rig: the reply was not rewritten exactly once"
    supplied = rewriters[0].supplied[0]
    if what == "session":
        assert not _canonical_uuid(supplied), f"{label} rig: supplied id is canonical"
        tokens = tuple(_tokens(supplied))
        want_sid = None
    else:
        want_sid = rec.session_id
        assert want_sid is not None, f"{label} rig: no canonical session id on the wire"
    assert result.session_id == want_sid, \
        f"{label}: session_id {result.session_id!r}, expected {want_sid!r}"
    assert isinstance(result.steps, tuple), f"{label}: steps is not a tuple"
    got = tuple((s.route, s.status, s.kind) for s in result.steps)
    assert got == transcript, f"{label}: transcript steps {got!r}, expected {transcript!r}"
    _check(label, result, rec, script="book_and_confirm", expected=wire,
           outcome="STOPPED_UNEXPECTED", requests=requests, transcript=transcript)
    assert sim.calls["book"] == 0, f"{label}: adapter book called"
    supplied_forbidden = {f"supplied{n}": t for n, t in enumerate(tokens)}
    _scan_result(label, result, supplied_forbidden, row="SIM-10")
    forbidden = _forbidden(install, rec)
    forbidden.update(supplied_forbidden)
    _scan_logs(caplog, forbidden)


Row = Callable[[_Driver, v.VB1Install, Any, v.FakeClock, pytest.LogCaptureFixture], None]
ROWS: Final[dict[str, Row]] = {"sim1": _sim1, "sim2": _sim2, "sim3": _sim3, "sim4": _sim4,
                               "sim5": _sim5, "sim6": _sim6, "sim7a": _sim7a, "sim7b": _sim7b,
                               "sim7c": _sim7c, "sim7d": _sim7d, "sim7e": _sim7e,
                               "sim7f": _sim7f, "sim8": _sim8, "sim9": _sim9}


# --- production rows (RED at the basis: the driver is absent) ------------------------------------


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_cp7_sim1_book_and_confirm(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                       profile: str, caplog: pytest.LogCaptureFixture) -> None:
    _sim1(_production(), install, sim, clock, caplog)


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_cp7_sim2_unknown_caller_handoff(install: v.VB1Install, sim: Any,
                                             clock: v.FakeClock, profile: str,
                                             caplog: pytest.LogCaptureFixture) -> None:
    _sim2(_production(), install, sim, clock, caplog)


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_cp7_sim3_decline(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                              profile: str, caplog: pytest.LogCaptureFixture) -> None:
    _sim3(_production(), install, sim, clock, caplog)


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_cp7_sim4_mode_and_metric(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                      profile: str, caplog: pytest.LogCaptureFixture) -> None:
    _sim4(_production(), install, sim, clock, caplog)


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_cp7_sim5_wrong_token(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                  profile: str, caplog: pytest.LogCaptureFixture) -> None:
    _sim5(_production(), install, sim, clock, caplog)


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_cp7_sim6_unknown_script(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                     profile: str, caplog: pytest.LogCaptureFixture) -> None:
    _sim6(_production(), install, sim, clock, caplog)


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_cp7_sim7a_wrong_dob_stops_after_verify(install: v.VB1Install, sim: Any,
                                                    clock: v.FakeClock, profile: str,
                                                    caplog: pytest.LogCaptureFixture) -> None:
    _sim7a(_production(), install, sim, clock, caplog)


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_cp7_sim7b_no_slots_stops_no_offer(install: v.VB1Install, sim: Any,
                                               clock: v.FakeClock, profile: str,
                                               caplog: pytest.LogCaptureFixture) -> None:
    _sim7b(_production(), install, sim, clock, caplog)


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_cp7_sim7c_offer_index_past_list(install: v.VB1Install, sim: Any,
                                             clock: v.FakeClock, profile: str,
                                             caplog: pytest.LogCaptureFixture) -> None:
    _sim7c(_production(), install, sim, clock, caplog)


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_cp7_sim7d_adapter_fault_at_availability(install: v.VB1Install, sim: Any,
                                                     clock: v.FakeClock, profile: str,
                                                     caplog: pytest.LogCaptureFixture) -> None:
    _sim7d(_production(), install, sim, clock, caplog)


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_cp7_sim7e_transport_error_on_book(install: v.VB1Install, sim: Any,
                                               clock: v.FakeClock, profile: str,
                                               caplog: pytest.LogCaptureFixture) -> None:
    _sim7e(_production(), install, sim, clock, caplog)


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_cp7_sim7f_status_only_500_stops(install: v.VB1Install, sim: Any,
                                             clock: v.FakeClock, profile: str,
                                             caplog: pytest.LogCaptureFixture) -> None:
    _sim7f(_production(), install, sim, clock, caplog)


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_cp7_sim8_transcript_safety(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                        profile: str, caplog: pytest.LogCaptureFixture) -> None:
    _sim8(_production(), install, sim, clock, caplog)


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_cp7_sim9_fresh_identifiers(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                        profile: str, caplog: pytest.LogCaptureFixture) -> None:
    _sim9(_production(), install, sim, clock, caplog)


# --- fixture-driven assertion controls -----------------------------------------------------------


@pytest.mark.parametrize("profile", base.PROFILES)
@pytest.mark.parametrize("row", list(ROWS))
def test_vb1_cp7_sim_control_reference_driver_passes(install: v.VB1Install, sim: Any,
                                                     clock: v.FakeClock, profile: str, row: str,
                                                     caplog: pytest.LogCaptureFixture) -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the test-side reference driver
    `_ref_driver()`, not production. Every SIM row's checks pass on the real ingress and
    database with a driver that follows the contract (SIM-4 with the test-side reference
    metric, since `outcome_metric` is a stub at the basis)."""
    ROWS[row](_ref_driver(), install, sim, clock, caplog)


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_cp7_sim_control_no_stop_fails_sim7a(install: v.VB1Install, sim: Any,
                                                 clock: v.FakeClock, profile: str,
                                                 caplog: pytest.LogCaptureFixture) -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the test-side reference driver
    `_ref_driver(no_stop=True)`, not production. Probe SIM-no-stop: continuing after the
    HANDOFF verify sends availability (409 NOT_VERIFIED) -> SIM-7a's '3 requests' fails."""
    with pytest.raises(AssertionError, match=r"SIM-7a: 3 requests expected, got 4"):
        _sim7a(_ref_driver(no_stop=True), install, sim, clock, caplog)


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_cp7_sim_control_status_unchecked_fails_sim7f(
        install: v.VB1Install, sim: Any, clock: v.FakeClock, profile: str,
        caplog: pytest.LogCaptureFixture) -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the test-side reference driver
    `_ref_driver(status_unchecked=True)`, not production. Probe SIM-status-unchecked: the kind
    is OFFERS, so only the status check stops; comparing kind only books -> SIM-7f's
    '4 requests' fails."""
    with pytest.raises(AssertionError, match=r"SIM-7f: 4 requests expected, got 6"):
        _sim7f(_ref_driver(status_unchecked=True), install, sim, clock, caplog)


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_cp7_sim_control_body_kept_fails_sim8(install: v.VB1Install, sim: Any,
                                                  clock: v.FakeClock, profile: str,
                                                  caplog: pytest.LogCaptureFixture) -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the test-side reference driver
    `_ref_driver(body_kept=True)`, not production. Probe SIM-body-kept: a step keeping the
    response body -> SIM-8's forbidden-value scan fails."""
    with pytest.raises(AssertionError,
                       match=r"SIM-8: forbidden values in the book_and_confirm transcript"):
        _sim8(_ref_driver(body_kept=True), install, sim, clock, caplog)


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_cp7_sim_control_mode_drop_fails_sim4(install: v.VB1Install, sim: Any,
                                                  clock: v.FakeClock, profile: str,
                                                  caplog: pytest.LogCaptureFixture) -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the test-side reference driver
    `_ref_driver(mode='')`, not production. Probe SIM-mode-drop: the SIMULATED label not set
    -> SIM-4's mode assertion fails."""
    with pytest.raises(AssertionError,
                       match=r"SIM-4 book_and_confirm: mode '', expected 'SIMULATED'"):
        _sim4(_ref_driver(mode=""), install, sim, clock, caplog)


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_cp7_sim_control_fixed_ids_fails_sim9(install: v.VB1Install, sim: Any,
                                                  clock: v.FakeClock, profile: str,
                                                  caplog: pytest.LogCaptureFixture) -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the test-side reference driver
    `_ref_driver(fixed_ids=True)`, not production. Probe SIM-fixed-ids: a constant
    client_op_id -> SIM-9's 'distinct client_op_id' fails."""
    with pytest.raises(AssertionError, match=r"SIM-9: no distinct client_op_id"):
        _sim9(_ref_driver(fixed_ids=True), install, sim, clock, caplog)


# --- SIM-10 (Codex R3): transcript sanitizers; production rows RED at the basis -----------------


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_cp7_sim10_unknown_kind(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                    profile: str, caplog: pytest.LogCaptureFixture) -> None:
    """SIM-10 unknown kind: lookup reply kind 'SENTINEL_KIND_ZQX' (status 200) -> transcript
    (lookup, 200, UNEXPECTED), STOPPED_UNEXPECTED, exactly 2 requests; sentinel absent."""
    _sim10(_production(), install, sim, clock, caplog, "kind-unknown_string")


@pytest.mark.parametrize("profile", base.PROFILES)
@pytest.mark.parametrize("form", NON_STRING_KIND_FORMS)
def test_vb1_cp7_sim10_non_string_kind(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                       profile: str, form: str,
                                       caplog: pytest.LogCaptureFixture) -> None:
    """SIM-10 non-string kind (list, dict, int, null) -> the same safe stop as an unknown
    string; no exception escapes the driver."""
    _sim10(_production(), install, sim, clock, caplog, f"kind-{form}")


@pytest.mark.parametrize("profile", base.PROFILES)
@pytest.mark.parametrize("form", list(SESSION_FORMS))
def test_vb1_cp7_sim10_noncanonical_session_id(install: v.VB1Install, sim: Any,
                                               clock: v.FakeClock, profile: str, form: str,
                                               caplog: pytest.LogCaptureFixture) -> None:
    """SIM-10 non-canonical session id (uppercase, braced, 32-hex, urn, int, list, sentinel
    string) -> result.session_id None, transcript (session, 200, SESSION_OPEN), and the
    FAIL-CLOSED rule (design 4.2): with no usable session id the driver stops
    STOPPED_UNEXPECTED after exactly 1 request; the supplied value absent."""
    _sim10(_production(), install, sim, clock, caplog, f"session-{form}")


@pytest.mark.parametrize("profile", base.PROFILES)
@pytest.mark.parametrize("case", SIM10_CASES)
def test_vb1_cp7_sim10_control_reference_driver_passes(install: v.VB1Install, sim: Any,
                                                       clock: v.FakeClock, profile: str,
                                                       case: str,
                                                       caplog: pytest.LogCaptureFixture) -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the test-side reference driver
    `_ref_driver()`, not production. The corrected reference (type check before the closed-set
    test; canonical-uuid session id or None; fail-closed without a session id) passes every
    SIM-10 case on the real ingress and database."""
    _sim10(_ref_driver(), install, sim, clock, caplog, case)


@pytest.mark.parametrize("profile", base.PROFILES)
@pytest.mark.parametrize("form", list(KIND_FORMS))
def test_vb1_cp7_sim10_control_raw_kind_copy_fails(install: v.VB1Install, sim: Any,
                                                   clock: v.FakeClock, profile: str, form: str,
                                                   caplog: pytest.LogCaptureFixture) -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the test-side reference driver
    `_ref_driver(raw_kind_copy=True)`, not production. Probe raw-kind-copy (Codex R3): the raw
    reply kind copied into the transcript -> SIM-10's 'transcript steps' fails."""
    with pytest.raises(AssertionError, match=rf"SIM-10 kind-{form}: transcript steps"):
        _sim10(_ref_driver(raw_kind_copy=True), install, sim, clock, caplog, f"kind-{form}")


@pytest.mark.parametrize("profile", base.PROFILES)
@pytest.mark.parametrize("form", list(SESSION_FORMS))
def test_vb1_cp7_sim10_control_raw_session_id_copy_fails(
        install: v.VB1Install, sim: Any, clock: v.FakeClock, profile: str, form: str,
        caplog: pytest.LogCaptureFixture) -> None:
    """FIXTURE-DRIVEN ASSERTION CONTROL (v1r5 9.4): executes the test-side reference driver
    `_ref_driver(raw_session_id_copy=True)`, not production. Probe raw-session-id-copy (Codex
    R3): any session id kept -> SIM-10's 'session_id ... expected None' fails."""
    with pytest.raises(AssertionError,
                       match=rf"SIM-10 session-{form}: session_id .*, expected None"):
        _sim10(_ref_driver(raw_session_id_copy=True), install, sim, clock, caplog,
               f"session-{form}")
