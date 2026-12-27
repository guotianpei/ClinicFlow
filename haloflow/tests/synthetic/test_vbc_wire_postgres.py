"""vbc G-WIRE CP-R: `vbc_serve` serving the real composition (listener + synthetic voice lifecycle)
on PostgreSQL 17. SYNTHETIC ONLY. RED BY DESIGN (tests first; the production names are the CP-R
skeleton in `haloflow.m05.vbc_runtime`, `vbc_serve.construct_app`, the lifecycle's
`voice_extension` and `vbc_controlled.ControlledGateways`).

Governing: plan claude_vbc-gwire-gops-plan-v1r3-2026-12-24.md sections 1.2-1.3, 4, 5, 6 and 7
(CP-R table W1-W11), section 9 ("CP-R implements NO control host": no socket, no ControlHost, no
`vbc_control_close`, no socket subcommand); Codex ALIGN 2dab45a3; CP-H accepted 6d93bbdb.

Location (declared in the red packet): the plan named `tests/m05/test_vbc_wire_postgres.py`. The
rows need the per-row disposable cluster and the real synthetic installer (b2/b3a/el4 support),
which live in `tests/synthetic` (as the CP-H profile rows do), so the file is here. The CP-R
focused command is therefore
`pytest tests/synthetic/test_vbc_wire_postgres.py tests/m05/test_vbc_serve.py`.

Stops in this file are the lifecycle's own stop. A real child is stopped by SIGTERM through the
vbc_serve SIGNAL BRIDGE (Codex REVISE 9e0fdc8a R-R1; `vbc_runtime` docstring "Signals"): the
default serve replaces uvicorn's handler on the Server instance, so SIGTERM only calls
`lc.request_stop("SIGNAL")` (nothing is captured for re-raise, the exit code stays vbc_serve's);
uvicorn's `should_exit` is set by the supervisor once the lifecycle has left RUNNING, so the
lifecycle's D3 (`b3.stop.http`, budget T_HTTP = 10 s) decides about held requests BEFORE uvicorn's
graceful window (55 s) could cancel them. In process (TestClient), the lifespan exit calls
`lc.request_stop("LIFESPAN")`. None of them is the CLI stop (CP-O).

Harness. This module is ALSO the child script: `python -I <this file> <json>` runs
`vbc_serve.main(argv, environ=<the row's environment>)` with the REAL `construct_app` and the REAL
uvicorn serve, after installing the test seams: `hooks.FAULT` (every hook point is appended to
`<bar>/trace.txt`; the configured point raises), `vb_admin.BODY_HOLD`, `vb_runtime.BOOK_PAUSE` and
`vbc_runtime.TRANSLATOR_PAUSE` (each arrival is traced as `<kind>-<name>#<n>` and writes
`<bar>/<tag>.reached`; an armed name blocks until `<bar>/<tag>.go`), and a recorder on
`VbSchedulerSim.book` (each call traces `sim.book`). `<bar>/probe` makes the child write
`<bar>/probe.json` (loaded vbc modules and the composed adapter / service types). The child's
stdout and stderr go to `<bar>/out.txt`; its exit code is vbc_serve's.

Contract pinned here (CP-R red; module docstring of `vbc_runtime`):
- configuration refusals are `vbc_serve: refused: <CODE>`, exit 2, before any connect;
- the lifecycle is `SyntheticLifecycle(environ, profile="voice-vbc", application_name="vbc-serve",
  config=LifecycleConfig(t_http=10), voice_extension=VbcVoiceExtension(...))`;
- `app.state.lifecycle` and `app.state.vbc` (the extension: `.settings`, `.service`, `.mode`);
- the run-dir lock content `{"lifespan", "pid", "mode"}` while running, cleared after the stop;
- a lifecycle start refusal is `vbc_serve: refused: <CODE>`, exit 2; the final line of a served
  run is `vbc_serve: stopped: <disposition> <lc.stop_code> <result.reason>` (SIGNAL, LIFESPAN or
  RUNTIME_LEASE_LOST); exit 0 iff the disposition is `drained` and the stop code
  RUNTIME_STOPPED, `EXIT_RUNTIME_STOPPED` (1) when the lifecycle stopped itself (lease loss),
  3 when terminal (`fatal: <CODE> <step>`, inherited); never -15 (no re-raised signal).

Child trace lines carry the child's wall clock (`<point>\\t<time.time()>`); `Serve.stamps()`
gives the first stamp per point, so D0 (`b3.stop.watcher`) and D3 (`b3.stop.http`) are measured
against the parent's SIGTERM and exit times. A barrier whose waiter is cancelled traces
`<tag> cancelled` (uvicorn cancellation would show; the inherited terminal exit must not).

Rows -> plan item:
- w1_config_refused_before_any_connect[*] ......... W1 (each malformed vbc variable or file)
- w1_control_valid_config_connects ................ W1 positive control (same recorder, fixture)
- w2_route_token_is_the_rotated_credential ........ W2
- w3_kv_holder_refuses_second_server .............. W3 (+ control: B starts after A stops)
- w4_lease_loss_idle_server_exits ................. W4
- w4_lease_loss_after_b1_no_simulator_write ....... W4 (book_pause after_b1 variant)
- w5_catalog_runtime_keys_protected ............... W5 (12 keys, 11 protected, health not)
- w5_gateway_refusals_no_row_change[*] ............ W5 (wrong tenant, missing capability,
                                                     health-only principal, controlled and
                                                     unknown names: no raw path)
- w5_activation_off_runtime_refused_health_answers[*]  W5 (off, unreadable)
- w6_normal_mode_end_to_end_over_http ............. W6
- w7_each_loop_has_its_database_effect[*] ......... W7 (7 loops, first step on the frozen clock)
- w8_restart_after_terminal_stop .................. W8 (a)-(d), D0/D3 stamps, terminal exit
                                                     inside the D3 window, held requests
                                                     never answered nor cancelled
- w8b_signal_drains_request_released_in_window .... W8 control (R-R1): a held request released
                                                     inside the D3 window is answered, exit 0
- w9_rollback_run_dir_lock_held ................... W9 (run-dir lock)
- w9_rollback_after_start_hook[*] ................. W9 (lifecycle hook points)
- w9_rollback_port_occupied ....................... W9 (listener bind failure)
- w10_normal_mode_has_no_controlled_path .......... W10
- w11_controlled_ops_run_as_controlled_role ....... W11

Expected red outcome against the CP-R skeleton: every row that builds the app fails at
`construct_app` with `NotImplementedError: VBC CP-R skeleton` (in process) or with the child's
traceback naming it (exit 1, no lock content, never running); the W5 catalogue row fails at its
first key assertion (the runtime keys are not composed); W5 gateway rows fail at
`VbcCatalogGateways.call` (skeleton); W7 fails at `SyntheticLifecycle(voice_extension=...)`
(skeleton). Per-row discrimination beyond the first step is a CP-R green obligation (mutants).
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import fcntl
import hashlib
import hmac
import importlib
import json
import os
import socket
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:      # `python -I` (child) does not add the script directory
    sys.path.insert(0, str(HERE))

import b2_support as s  # noqa: E402
import b3a_support as b3  # noqa: E402
import el4_support as e4  # noqa: E402
import pytest  # noqa: E402

pytestmark = pytest.mark.postgres

VOICE_VBC: Final = "voice-vbc"
APP: Final = "vbc-serve"                    # vbc_runtime.APP_NAME, written independently
CLINIC: Final = "syn-voice-clinic"          # vb_fixtures.CLINIC_ID
VISIT_TYPE: Final = "VT-1"                  # vb_fixtures.VISIT_TYPE_ID
CALLER_PHONE: Final = "+15550110001"        # vb_fixtures P1
CALLER_DOB: Final = "1970-01-01"
SECRET: Final = "vbc-wire-synthetic-hmac-key"
ORG: Final = "00000000-0000-4000-8000-00000000a001"
ASSISTANT: Final = "00000000-0000-4000-8000-0000000a5501"
PHONE: Final = "00000000-0000-4000-8000-0000000c5501"
OTHER_TENANT: Final = "00000000-0000-4000-8000-0000000000ff"
LOCK: Final = "vbc_serve.lock"
REFUSED_EXIT: Final = 2
RUNTIME_STOPPED_EXIT: Final = 1
TERMINAL_EXIT: Final = 3
RUNTIME_KEYS: Final = {f"m05.voice.vbc.{n}" for n in (
    "bind", "attach", "end_begin", "end_done", "end_attempt", "report", "claim", "finish",
    "publish_offers", "recovered", "recovery_attempt")}
HEALTH_KEY: Final = "m05.voice.vbc.health"
DISPLAY_MAP: Final = {"providers": {"PR-SYN-1": "Dr. Synthetic Voice"},
                      "locations": {"L-SYN-1": "Synthetic Voice Clinic"}}
SKELETON: Final = "VBC CP-R skeleton"


def _m(name: str) -> Any:
    return importlib.import_module(name if "." in name else f"haloflow.synthetic.{name}")


# =============================================================================== child side

def _atomic(path: Path, value: Any) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, default=str))
    os.replace(tmp, path)


def _child_main() -> None:
    cfg = json.loads(sys.argv[1])
    sys.path.insert(0, cfg["src"])                 # the worktree source, before any haloflow import
    bar = Path(cfg["bar"])
    from haloflow.m05 import vbc_runtime, vbc_serve
    from haloflow.synthetic import hooks, vb_admin, vb_runtime
    from haloflow.synthetic.vb_scheduler_sim import VbSchedulerSim

    lock = threading.Lock()
    trace = (bar / "trace.txt").open("a", buffering=1)

    def note(line: str) -> None:
        with lock:
            trace.write(f"{line}\t{time.time():.6f}\n")

    def fault(point: str, info: Any) -> None:
        note(point)
        if point == cfg.get("fault"):
            raise RuntimeError("W9 injected fault")

    counts: dict[tuple[str, str], int] = {}

    def barrier(kind: str, armed: list[str]) -> Callable[[str], Any]:
        async def hold(name: str) -> None:
            with lock:
                n = counts[(kind, name)] = counts.get((kind, name), 0) + 1
            tag = f"{kind}-{name}#{n}"
            note(tag)
            (bar / f"{tag}.reached").touch()
            if name in armed or f"{name}#{n}" in armed:
                try:
                    while not (bar / f"{tag}.go").exists():
                        await asyncio.sleep(0.02)
                except asyncio.CancelledError:
                    note(f"{tag} cancelled")
                    raise
                (bar / f"{tag}.released").touch()
        return hold

    hooks.FAULT = fault
    vb_admin.BODY_HOLD = barrier("hold", cfg.get("hold", []))
    vb_runtime.BOOK_PAUSE = barrier("book", cfg.get("book_pause", []))
    vbc_runtime.TRANSLATOR_PAUSE = barrier("tpause", cfg.get("tpause", []))

    original_book = VbSchedulerSim.book

    async def book(self: Any, *a: Any, **k: Any) -> Any:
        note("sim.book")
        return await original_book(self, *a, **k)

    VbSchedulerSim.book = book  # type: ignore[method-assign]
    sim_barrier = barrier("sim", cfg.get("sim_hold", []))
    original_get = VbSchedulerSim.get_appointment

    async def get_appointment(self: Any, *a: Any, **k: Any) -> Any:
        await sim_barrier("get_appointment")       # W8: the WRITTEN op's read-back held
        return await original_get(self, *a, **k)

    VbSchedulerSim.get_appointment = get_appointment  # type: ignore[method-assign]

    apps: list[Any] = []
    original_construct = vbc_serve.construct_app

    def construct(plan: Any, **kw: Any) -> Any:
        app = original_construct(plan, **kw)
        apps.append(app)
        return app

    vbc_serve.construct_app = construct  # type: ignore[assignment]

    def prober() -> None:
        while not (bar / "probe").exists():
            time.sleep(0.05)
        out: dict[str, Any] = {"modules": sorted(m for m in sys.modules
                                                 if m.startswith("haloflow.m05.vbc"))}
        if apps:
            st = apps[0].state
            voice = st.lifecycle.voice
            out.update(mode=st.vbc.mode, adapter=type(voice.adapter).__name__,
                       service=type(st.vbc.service).__name__,
                       service_adapter=type(st.vbc.service.vb1.adapter).__name__,
                       recovery_adapter=type(voice.recovery.adapter).__name__,
                       sweepers_adapter=type(voice.sweepers.adapter).__name__,
                       owned=list(voice.owned_names()), lifespan=voice.lifespan,
                       tasks=sorted(voice.tasks))
        _atomic(bar / "probe.json", out)

    threading.Thread(target=prober, daemon=True).start()
    rc = vbc_serve.main(cfg["argv"], environ=cfg["environ"])
    note(f"exit {rc}")
    raise SystemExit(rc)


# =============================================================================== parent side

@pytest.fixture(autouse=True)
def _haloflow_loggers_enabled() -> Iterator[None]:
    """The B3b 5a57ced fixture (as the neighbouring install rows)."""
    import logging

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

    SERVES.clear()
    with s.cluster(tmp_path) as c:
        try:
            yield c
        finally:
            _stop_all()
    s.reap()
    shutil.rmtree(tmp_path / "pg", ignore_errors=True)


@pytest.fixture(autouse=True)
def _seams_reset() -> Iterator[None]:
    yield
    for mod, attr in (("hooks", "FAULT"), ("vb_admin", "BODY_HOLD"), ("vb_runtime", "BOOK_PAUSE"),
                      ("haloflow.m05.vbc_runtime", "TRANSLATOR_PAUSE"),
                      ("haloflow.m05.vbc_runtime", "VOICE_CLOCK")):
        with contextlib.suppress(ModuleNotFoundError, AttributeError):
            setattr(_m(mod), attr, None)


def vbc_install(pg: s.PgCluster, tmp_path: Path) -> b3.Install:
    return e4.install(pg, tmp_path, VOICE_VBC)


def free_port() -> int:
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        return int(sk.getsockname()[1])


def run_dir(tmp_path: Path, name: str = "run") -> Path:
    d = tmp_path / name
    d.mkdir(mode=0o700)
    os.chmod(d, 0o700)
    return d


def write_assistant(path: Path, doc: Any = None, *, raw: bytes | None = None) -> Path:
    if raw is None:
        raw = json.dumps({"schema_version": 1, "assistant_id": ASSISTANT,
                          "phone_number_id": PHONE} if doc is None else doc).encode()
    path.write_bytes(raw)
    return path


def vbc_env(inst: b3.Install, tmp_path: Path, *, rd: Path | None = None,
            **extra: str) -> dict[str, str]:
    """The complete valid environment of one vbc_serve run on `inst`."""
    files = tmp_path / "vbc-files"
    files.mkdir(exist_ok=True)
    dm = files / "display.json"
    dm.write_text(json.dumps(DISPLAY_MAP))
    env = {**inst.env, "VBC_VAPI_HMAC_SECRET": SECRET, "VBC_VAPI_ORG_ID": ORG,
           "VBC_ASSISTANT_FILE": str(write_assistant(files / "assistant.json")),
           "VBC_DISPLAY_MAP": str(dm),
           "VBC_RUN_DIR": str(rd if rd is not None else run_dir(tmp_path))}
    env.update(extra)
    return env


def lock_content(rd: Path) -> dict[str, Any] | None:
    f = rd / LOCK
    if not f.exists():
        return None
    text = f.read_text()
    return dict(json.loads(text)) if text.strip() else None


def lock_free(rd: Path) -> bool:
    """A test-side `flock LOCK_EX|LOCK_NB` on the run-dir lock (released at once)."""
    f = rd / LOCK
    if not f.exists():
        return True
    with f.open("rb") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        fcntl.flock(fh, fcntl.LOCK_UN)
        return True


def k_v_free(inst: b3.Install) -> bool:
    k = s.mod("vb_runtime").K_V_CLASS
    with inst.c.connect("postgres") as a:
        (oid,), = a.execute("SELECT oid::int FROM pg_database WHERE datname = %s",
                            (s.TARGET_DB,)).fetchall()
        got = bool(a.execute("SELECT pg_try_advisory_lock(%s, %s)", (k, oid)).fetchone()[0])  # type: ignore[index]
        if got:
            a.execute("SELECT pg_advisory_unlock(%s, %s)", (k, oid))
        return got


def k_v_holders(inst: b3.Install) -> list[tuple[str, bool]]:
    """pg_locks: the advisory lock (K_V_CLASS, target db oid, objsubid 2) on database `postgres`,
    with the holder's application_name."""
    k = s.mod("vb_runtime").K_V_CLASS
    with inst.c.connect("postgres") as a:
        rows = a.execute(
            "SELECT a.application_name, l.granted FROM pg_locks l"
            " JOIN pg_stat_activity a ON a.pid = l.pid"
            " WHERE l.locktype = 'advisory' AND l.classid = %s::bigint::oid"
            " AND l.objid = (SELECT oid FROM pg_database WHERE datname = %s)"
            " AND l.objsubid = 2"
            " AND l.database = (SELECT oid FROM pg_database WHERE datname = 'postgres')",
            (k, s.TARGET_DB)).fetchall()
    return sorted((str(r[0]), bool(r[1])) for r in rows)


def named_backends(inst: b3.Install, prefix: str = APP) -> list[str]:
    with inst.c.connect("postgres") as a:
        return sorted(str(r[0]) for r in a.execute(
            "SELECT application_name FROM pg_stat_activity WHERE application_name LIKE %s",
            (prefix.replace("_", r"\_") + "%",)).fetchall())


def terminate(inst: b3.Install, application_name: str) -> None:
    with inst.c.connect("postgres") as a:
        a.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
                  " WHERE application_name = %s", (application_name,))
    s.wait_for(lambda: application_name not in named_backends(inst, application_name), 30)


def port_open(port: int) -> bool:
    with socket.socket() as sk:
        sk.settimeout(0.5)
        return sk.connect_ex(("127.0.0.1", port)) == 0


def until(pred: Callable[[], Any], timeout: float = 60, what: str = "") -> Any:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = pred()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError(f"not reached within {timeout:.0f} s: {what}")


# ------------------------------------------------------------------ signed provider callbacks

def signed(body: dict[str, Any], *, key: str = SECRET) -> tuple[bytes, dict[str, str]]:
    raw = json.dumps(body).encode()
    ts = str(int(time.time() * 1000))
    sig = hmac.new(key.encode(), ts.encode() + b"." + raw, hashlib.sha256).hexdigest()
    return raw, {"content-type": "application/json", "x-timestamp": ts, "x-signature": sig}


def message(kind: str, call_id: str, **extra: Any) -> dict[str, Any]:
    msg: dict[str, Any] = {
        "type": kind, "timestamp": int(time.time() * 1000),
        "call": {"id": call_id, "orgId": ORG, "assistantId": ASSISTANT, "phoneNumberId": PHONE,
                 "customer": {"number": CALLER_PHONE}},
        "customer": {"number": CALLER_PHONE}}
    msg.update(extra)
    return msg


def tool_calls(call_id: str, *entries: tuple[str, str, dict[str, Any]]) -> dict[str, Any]:
    return message("tool-calls", call_id, toolCallList=[
        {"id": tc, "type": "function", "function": {"name": name, "arguments": args}}
        for tc, name, args in entries])


def post(base: Any, msg: dict[str, Any]) -> tuple[int, Any]:
    """POST one signed callback; `base` is an httpx/TestClient client or a port number."""
    import httpx

    raw, headers = signed({"message": msg})
    if isinstance(base, int):
        r = httpx.post(f"http://127.0.0.1:{base}/vbc/v1/vapi", content=raw, headers=headers,
                       timeout=120)
    else:
        r = base.post("/vbc/v1/vapi", content=raw, headers=headers)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, None


def result_text(reply: Any, tc: str) -> str:
    [entry] = [e for e in reply["results"] if e["toolCallId"] == tc]
    return str(entry["result"])


def calls(inst: b3.Install, call_id: str) -> list[tuple[Any, ...]]:
    return e4.q(inst, "SELECT state, line_id, assistant_id, phone_number_id, session_id"
                      " FROM {s}.m05_vbc_calls WHERE call_id = %s", (call_id,))


def tool_rows(inst: b3.Install, call_id: str) -> dict[str, tuple[str, str]]:
    return {str(r[0]): (str(r[1]), str(r[2])) for r in e4.q(
        inst, "SELECT tool_call_id, tool_name, state FROM {s}.m05_vbc_tool_calls"
              " WHERE call_id = %s", (call_id,))}


def ledger_reply(inst: b3.Install, call_id: str, tc: str) -> str | None:
    """The stored reply of one ledger row (m05_vbc_tool_calls.reply_text)."""
    rows = e4.q(inst, "SELECT reply_text FROM {s}.m05_vbc_tool_calls WHERE call_id = %s"
                      " AND tool_call_id = %s", (call_id, tc))
    return None if not rows else rows[0][0]


#: vb_text.BOOKED_SENTENCE with the display map's names (written independently)
BOOKED_PREFIX: Final = "You're booked with Dr. Synthetic Voice at Synthetic Voice Clinic, "
#: vb_text.UNRESOLVED_TEXT (written independently)
UNRESOLVED_TEXT: Final = "I couldn't confirm whether that time was booked."


def ops(inst: b3.Install) -> list[tuple[Any, ...]]:
    return e4.q(inst, "SELECT op_id, state, appointment_ref, origin_worker"
                      " FROM {s}.m05_vb_operations ORDER BY created_at")


def drive_to_offers(base: Any, inst: b3.Install, call_id: str) -> None:
    """lookup, verify and availability through the listener, each asserted at its own step."""
    code, r = post(base, tool_calls(call_id, ("tc-lookup", "lookup", {})))
    assert code == 200, (code, r)
    assert calls(inst, call_id) and calls(inst, call_id)[0][0] == "BOUND", calls(inst, call_id)
    assert tool_rows(inst, call_id)["tc-lookup"] == ("lookup", "DONE")
    code, r = post(base, tool_calls(call_id, ("tc-verify", "verify", {"dob": CALLER_DOB})))
    assert code == 200, (code, r)
    assert tool_rows(inst, call_id)["tc-verify"] == ("verify", "DONE")
    code, r = post(base, tool_calls(call_id, ("tc-avail", "availability",
                                              {"visit_type": VISIT_TYPE})))
    assert code == 200, (code, r)
    assert tool_rows(inst, call_id)["tc-avail"] == ("availability", "DONE")
    offers = e4.q(inst, "SELECT count(*) FROM {s}.m05_vbc_offer_choices WHERE call_id = %s",
                  (call_id,))
    assert offers[0][0] >= 1, offers


# ----------------------------------------------------------------------- real server children

@dataclass
class Serve:
    proc: subprocess.Popen[bytes]
    bar: Path
    port: int
    rd: Path

    def out(self) -> str:
        f = self.bar / "out.txt"
        return f.read_text(errors="replace") if f.exists() else ""

    def _stamped(self) -> list[tuple[str, float]]:
        f = self.bar / "trace.txt"
        out: list[tuple[str, float]] = []
        for ln in (f.read_text().splitlines() if f.exists() else []):
            point, tab, stamp = ln.rpartition("\t")
            if tab and stamp.count(".") == 1 and stamp.replace(".", "").isdigit():
                out.append((point, float(stamp)))      # a line still being written is skipped
        return out

    def trace(self) -> list[str]:
        return [p for p, _ in self._stamped()]

    def stamps(self) -> dict[str, float]:
        """The child's wall clock at the FIRST arrival of each point."""
        first: dict[str, float] = {}
        for p, t in self._stamped():
            first.setdefault(p, t)
        return first

    def cancelled(self) -> list[str]:
        return [p for p in self.trace() if p.endswith(" cancelled")]

    def running(self, timeout: float = 180) -> str:
        """Lock content present and the port accepting; returns the lifespan."""
        def ok() -> str | None:
            if self.proc.poll() is not None:
                raise AssertionError(f"vbc_serve exited rc={self.proc.returncode}:"
                                     f" {self.out()[-2000:]}")
            content = lock_content(self.rd)
            if content and port_open(self.port):
                return str(content["lifespan"])
            return None
        return str(until(ok, timeout, "vbc_serve running"))

    def reached(self, tag: str, timeout: float = 120) -> None:
        until(lambda: (self.bar / f"{tag}.reached").exists() or self.proc.poll() is not None,
              timeout, tag)
        assert (self.bar / f"{tag}.reached").exists(), (tag, self.out()[-2000:])

    def reached_point(self, point: str, timeout: float = 60) -> None:
        until(lambda: point in self.trace() or self.proc.poll() is not None, timeout, point)
        assert point in self.trace(), (point, self.out()[-2000:])

    def go(self, tag: str) -> None:
        (self.bar / f"{tag}.go").touch()

    def sigterm(self) -> float:
        """SIGTERM (the signal bridge); returns the parent's wall clock just before sending."""
        sent = time.time()
        if self.proc.poll() is None:
            self.proc.terminate()
        return sent

    def wait(self, timeout: float = 120) -> int:
        try:
            return int(self.proc.wait(timeout))
        except subprocess.TimeoutExpired:
            raise AssertionError(f"vbc_serve did not exit within {timeout:.0f} s:"
                                 f" {self.out()[-2000:]}") from None

    def probe(self) -> dict[str, Any]:
        (self.bar / "probe").touch()
        f = self.bar / "probe.json"
        until(lambda: f.exists(), 60, "probe.json")
        return dict(json.loads(f.read_text()))

    def last_line(self) -> str:
        lines = [ln for ln in self.out().splitlines() if ln.startswith("vbc_serve:")]
        return lines[-1] if lines else ""


SERVES: list[Serve] = []


def _stop_all(timeout: float = 90) -> None:
    for sv in SERVES:
        sv.sigterm()
    end = time.monotonic() + timeout
    for sv in SERVES:
        with contextlib.suppress(subprocess.TimeoutExpired):     # s.reap() kills it
            sv.proc.wait(max(0.1, end - time.monotonic()))
    SERVES.clear()


def serve(env: dict[str, str], tmp_path: Path, name: str, *, port: int | None = None,
          argv: tuple[str, ...] = (), fault: str = "", hold: tuple[str, ...] = (),
          book_pause: tuple[str, ...] = (), tpause: tuple[str, ...] = (),
          sim_hold: tuple[str, ...] = ()) -> Serve:
    """One real `vbc_serve.main` child (module docstring). Armed entries are a seam name (every
    arrival blocks) or `<name>#<n>` (only the n-th arrival blocks)."""
    bar = tmp_path / f"bar-{name}"
    bar.mkdir(parents=True)
    port = free_port() if port is None else port
    payload = json.dumps({"bar": str(bar), "environ": env, "src": str(s.SRC),
                          "argv": ["--port", str(port), *argv], "fault": fault,
                          "hold": list(hold), "book_pause": list(book_pause),
                          "tpause": list(tpause), "sim_hold": list(sim_hold)})
    child_env = {"PATH": os.environ.get("PATH", ""), "LC_ALL": os.environ.get("LC_ALL") or "C"}
    out = (bar / "out.txt").open("wb")
    proc = subprocess.Popen([sys.executable, "-I", str(Path(__file__).resolve()), payload],
                            env=child_env, stdout=out, stderr=subprocess.STDOUT)
    s.CHILDREN.append(proc)
    sv = Serve(proc, bar, port, Path(env["VBC_RUN_DIR"]))
    SERVES.append(sv)
    return sv


SIGNAL_LINE: Final = "vbc_serve: stopped: drained RUNTIME_STOPPED SIGNAL"


def signal_stop(sv: Serve) -> None:
    """SIGTERM through the bridge on an idle server: exit 0 (never -15), the SIGNAL line, the
    lifecycle's stop hooks traced, nothing cancelled."""
    sv.sigterm()
    rc = sv.wait()
    assert rc == 0, (rc, sv.out()[-2000:])
    assert sv.last_line() == SIGNAL_LINE, sv.out()[-2000:]
    assert {"b3.stop.watcher", "b3.stop.http", "b3.stop.lease"} <= set(sv.trace()), sv.trace()
    assert sv.cancelled() == [], sv.cancelled()


def attempt_post(port: int, msg: dict[str, Any]) -> tuple[Any, ...]:
    """One signed POST with a 5 s budget: ("reply", code, body) or ("error", class name)."""
    import httpx

    raw, headers = signed({"message": msg})
    try:
        r = httpx.post(f"http://127.0.0.1:{port}/vbc/v1/vapi", content=raw, headers=headers,
                       timeout=5)
    except httpx.HTTPError as error:
        return ("error", type(error).__name__)
    return ("reply", r.status_code, r.text)


def bg_post(box: dict[str, Any], key: str, port: int, msg: dict[str, Any]) -> threading.Thread:
    """POST in a thread; `box[key]` is ("reply", code, body) or ("error", exception class name)
    (a connection the child dropped without an HTTP response)."""
    def run() -> None:
        try:
            code, body = post(port, msg)
            box[key] = ("reply", code, body)
        except Exception as error:  # noqa: BLE001 - recorded, asserted by the row
            box[key] = ("error", type(error).__name__)
    th = threading.Thread(target=run, daemon=True)
    th.start()
    return th


def stopped_cleanly(inst: b3.Install, sv: Serve) -> None:
    """After a drained stop: no lock content, lock free, K_V free, no named backend, port closed."""
    assert lock_content(sv.rd) is None, lock_content(sv.rd)
    assert lock_free(sv.rd)
    assert k_v_free(inst)
    assert named_backends(inst) == [], named_backends(inst)
    assert not port_open(sv.port)


# ---------------------------------------------------------------- in-process construction

class Recorder:
    """Every connect attempt in this process: psycopg.connect, psycopg.AsyncConnection.connect
    and socket.socket.connect (plan W1)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import psycopg

        self.events: list[str] = []
        events = self.events
        sync_connect = psycopg.connect
        async_connect = psycopg.AsyncConnection.connect.__func__  # type: ignore[attr-defined]
        sock_connect = socket.socket.connect

        def rec_sync(*a: Any, **k: Any) -> Any:
            events.append("psycopg.connect")
            return sync_connect(*a, **k)

        async def rec_async(cls: Any, *a: Any, **k: Any) -> Any:
            events.append("psycopg.AsyncConnection.connect")
            return await async_connect(cls, *a, **k)

        def rec_sock(self_: socket.socket, *a: Any, **k: Any) -> Any:
            events.append("socket.connect")
            return sock_connect(self_, *a, **k)

        monkeypatch.setattr(psycopg, "connect", rec_sync)
        monkeypatch.setattr(psycopg.AsyncConnection, "connect", classmethod(rec_async))
        monkeypatch.setattr(socket.socket, "connect", rec_sock)


def lifespan_serve(box: dict[str, Any]) -> Callable[..., None]:
    """A `serve` for `vbc_serve.main` that runs the app's lifespan (startup, then shutdown)
    in process through starlette's TestClient; nothing listens."""
    def serve_(app: Any, *, host: str, port: int) -> None:
        from starlette.testclient import TestClient

        box["served"] = (host, port)
        box["app"] = app
        with TestClient(app) as client:
            box["lifecycle_state"] = app.state.lifecycle.state
            box.setdefault("client", client)
    return serve_


@contextlib.contextmanager
def running_app(env: dict[str, str], argv: tuple[str, ...] = ()) -> Iterator[tuple[Any, Any]]:
    """The real `construct_app` for `argv`/`env`, its lifespan entered through TestClient."""
    from starlette.testclient import TestClient

    vbc_serve = _m("haloflow.m05.vbc_serve")
    plan = vbc_serve.plan_launch(["--port", str(free_port()), *argv], env)
    app = vbc_serve.construct_app(plan, environ=env)
    with TestClient(app) as client:
        assert app.state.lifecycle.state == "RUNNING", app.state.lifecycle.state
        yield app, client


# =============================================================================== rows
# --------------------------------------------------------------------------------------- W1

def _set(var: str, value: str) -> Callable[[dict[str, str], Path], None]:
    def f(env: dict[str, str], tmp: Path) -> None:
        env[var] = value
    return f


def _del(var: str) -> Callable[[dict[str, str], Path], None]:
    def f(env: dict[str, str], tmp: Path) -> None:
        del env[var]
    return f


def _assistant_raw(raw: bytes) -> Callable[[dict[str, str], Path], None]:
    def f(env: dict[str, str], tmp: Path) -> None:
        write_assistant(Path(env["VBC_ASSISTANT_FILE"]), raw=raw)
    return f


def _assistant(**over: Any) -> Callable[[dict[str, str], Path], None]:
    doc: dict[str, Any] = {"schema_version": 1, "assistant_id": ASSISTANT,
                           "phone_number_id": PHONE}
    for k, v in over.items():
        if v is _DROP:
            doc.pop(k)
        else:
            doc[k] = v
    return _assistant_raw(json.dumps(doc).encode())


_DROP: Final = object()


def _raw_doc(*members: tuple[str, str]) -> bytes:
    """Raw JSON object text from (key, raw value text) pairs, in order: duplicate keys and
    non-standard constants are kept exactly as written."""
    return ("{" + ", ".join(f'"{k}": {v}' for k, v in members) + "}").encode()


def _display(doc: Any) -> Callable[[dict[str, str], Path], None]:
    def f(env: dict[str, str], tmp: Path) -> None:
        Path(env["VBC_DISPLAY_MAP"]).write_text(json.dumps(doc))
    return f


def _to(var: str, make: Callable[[Path], Path]) -> Callable[[dict[str, str], Path], None]:
    def f(env: dict[str, str], tmp: Path) -> None:
        env[var] = str(make(tmp))
    return f


def _symlinked_run_dir(tmp: Path) -> Path:
    real = run_dir(tmp, "run-real")
    link = tmp / "run-link"
    link.symlink_to(real)
    return link


def _run_dir_0750(tmp: Path) -> Path:
    d = run_dir(tmp, "run-0750")
    os.chmod(d, 0o750)
    return d


def _run_dir_file(tmp: Path) -> Path:
    f = tmp / "run-file"
    f.write_text("")
    return f


_A: Final = "VBC_ASSISTANT_FILE"
_D: Final = "VBC_DISPLAY_MAP"
_R: Final = "VBC_RUN_DIR"
_O: Final = "VBC_VAPI_ORG_ID"
W1_CASES: Final = [
    ("org-absent", _del(_O), "VBC_ORG_INVALID"),
    ("org-empty", _set(_O, ""), "VBC_ORG_INVALID"),
    ("org-not-uuid", _set(_O, "org-1"), "VBC_ORG_INVALID"),
    ("org-upper-case", _set(_O, ORG.upper()), "VBC_ORG_INVALID"),
    ("assistant-absent", _del(_A), "VBC_ASSISTANT_FILE_INVALID"),
    ("assistant-relative", _set(_A, "assistant.json"), "VBC_ASSISTANT_FILE_INVALID"),
    ("assistant-missing-file", _to(_A, lambda t: t / "absent.json"),
     "VBC_ASSISTANT_FILE_INVALID"),
    ("assistant-not-json", _assistant_raw(b"{"), "VBC_ASSISTANT_FILE_INVALID"),
    ("assistant-not-utf8", _assistant_raw(b'{"schema_version": 1, "assistant_id": "\xff"}'),
     "VBC_ASSISTANT_FILE_INVALID"),
    ("assistant-duplicate-key", _assistant_raw(
        _raw_doc(("schema_version", "1"), ("assistant_id", f'"{ASSISTANT}"'),
                 ("assistant_id", f'"{ASSISTANT}"'), ("phone_number_id", f'"{PHONE}"'))),
     "VBC_ASSISTANT_FILE_INVALID"),
    ("assistant-extra-key", _assistant(display="x"), "VBC_ASSISTANT_FILE_INVALID"),
    ("assistant-missing-phone", _assistant(phone_number_id=_DROP), "VBC_ASSISTANT_FILE_INVALID"),
    ("assistant-version-2", _assistant(schema_version=2), "VBC_ASSISTANT_FILE_INVALID"),
    ("assistant-version-string", _assistant(schema_version="1"), "VBC_ASSISTANT_FILE_INVALID"),
    ("assistant-version-true", _assistant(schema_version=True), "VBC_ASSISTANT_FILE_INVALID"),
    ("assistant-version-float", _assistant_raw(
        _raw_doc(("schema_version", "1.0"), ("assistant_id", f'"{ASSISTANT}"'),
                 ("phone_number_id", f'"{PHONE}"'))), "VBC_ASSISTANT_FILE_INVALID"),
    ("assistant-id-not-uuid", _assistant(assistant_id="asst-1"), "VBC_ASSISTANT_FILE_INVALID"),
    ("assistant-phone-upper-case", _assistant(phone_number_id=PHONE.replace("c", "C")),
     "VBC_ASSISTANT_FILE_INVALID"),
    ("assistant-list", _assistant_raw(json.dumps([{"schema_version": 1}]).encode()),
     "VBC_ASSISTANT_FILE_INVALID"),
    ("assistant-nan", _assistant_raw(
        _raw_doc(("schema_version", "1"), ("assistant_id", f'"{ASSISTANT}"'),
                 ("phone_number_id", "NaN"))), "VBC_ASSISTANT_FILE_INVALID"),
    ("display-absent", _del(_D), "VBC_DISPLAY_MAP_INVALID"),
    ("display-missing-file", _to(_D, lambda t: t / "absent-display.json"),
     "VBC_DISPLAY_MAP_INVALID"),
    ("display-extra-key", _display({**DISPLAY_MAP, "visit_types": {}}),
     "VBC_DISPLAY_MAP_INVALID"),
    ("run-dir-absent", _del(_R), "VBC_RUN_DIR_INVALID"),
    ("run-dir-relative", _set(_R, "run"), "VBC_RUN_DIR_INVALID"),
    ("run-dir-symlink", _to(_R, _symlinked_run_dir), "VBC_RUN_DIR_INVALID"),
    ("run-dir-mode-0750", _to(_R, _run_dir_0750), "VBC_RUN_DIR_INVALID"),
    ("run-dir-not-a-directory", _to(_R, _run_dir_file), "VBC_RUN_DIR_INVALID"),
]


@pytest.mark.parametrize(("mutate", "code"), [c[1:] for c in W1_CASES],
                         ids=[c[0] for c in W1_CASES])
def test_vbc_w1_config_refused_before_any_connect(
        pg: s.PgCluster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str], mutate: Any, code: str) -> None:
    """W1. One vbc variable or file of a complete, reachable configuration is made malformed
    (the real input). `main()` in process, connect boundary instrumented: exit 2, exactly one
    `vbc_serve: refused: <CODE>` line, zero connect attempts, serve never called, no backend,
    no lock content (pg_stat_activity observer second)."""
    vbc_serve = _m("haloflow.m05.vbc_serve")
    inst = vbc_install(pg, tmp_path)
    env = vbc_env(inst, tmp_path)
    rd = Path(env[_R])
    mutate(env, tmp_path)
    box: dict[str, Any] = {}
    capsys.readouterr()
    rec = Recorder(monkeypatch)
    rc = vbc_serve.main(["--port", str(free_port())], environ=env, serve=lifespan_serve(box))
    events = list(rec.events)
    monkeypatch.undo()
    err = capsys.readouterr().err
    assert events == [], events
    assert rc == REFUSED_EXIT, (rc, err[-1000:])
    assert err.splitlines() == [f"vbc_serve: refused: {code}"], err[-1000:]
    assert SECRET not in err
    assert "served" not in box
    assert named_backends(inst) == []
    assert lock_content(rd) is None


def test_vbc_w1_control_valid_config_connects(
        pg: s.PgCluster, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    """W1 positive control: the same fixture and recorder with the valid configuration record at
    least one connect attempt (the recorder works and the install is reachable); the lifespan
    reaches RUNNING, drains on exit and leaves nothing (lock free and cleared, K_V free, no
    backend)."""
    vbc_serve = _m("haloflow.m05.vbc_serve")
    inst = vbc_install(pg, tmp_path)
    env = vbc_env(inst, tmp_path)
    rd = Path(env[_R])
    box: dict[str, Any] = {}
    capsys.readouterr()
    rec = Recorder(monkeypatch)
    rc = vbc_serve.main(["--port", str(free_port())], environ=env, serve=lifespan_serve(box))
    events = list(rec.events)
    monkeypatch.undo()
    err = capsys.readouterr().err
    assert rc == 0, (rc, err[-1000:])
    assert box["lifecycle_state"] == "RUNNING", box
    assert {"psycopg.connect", "psycopg.AsyncConnection.connect"} & set(events), events
    assert err.splitlines()[-1:] == ["vbc_serve: stopped: drained RUNTIME_STOPPED LIFESPAN"], \
        err[-1000:]
    assert lock_content(rd) is None and lock_free(rd)
    assert k_v_free(inst)
    assert named_backends(inst) == []


# --------------------------------------------------------------------------------------- W2

def test_vbc_w2_route_token_is_the_rotated_credential(pg: s.PgCluster, tmp_path: Path) -> None:
    """W2 (F3). After a valid start the single route is {voice.line_id, CLINIC, the file's phone,
    sha256(voice.token)}; that hash is the newest m05_vb_integrations row (still valid), and a
    signed callback binds and opens its VB1 session on that line."""
    inst = vbc_install(pg, tmp_path)
    env = vbc_env(inst, tmp_path)
    with running_app(env) as (app, client):
        voice = app.state.lifecycle.voice
        settings = app.state.vbc.settings
        assert settings.org_id == ORG
        assert list(settings.assistants) == [ASSISTANT]
        route = settings.assistants[ASSISTANT]
        token_sha = hashlib.sha256(voice.token.encode()).hexdigest()
        (line,), = e4.q(inst, "SELECT line_id FROM {s}.m05_vb_lines WHERE clinic_id = %s",
                        (CLINIC,))
        assert voice.line_id == line
        assert (route.line_id, route.clinic_id, route.phone_number_id, route.token_sha256) \
            == (line, CLINIC, PHONE, token_sha)
        newest = e4.q(inst, "SELECT token_sha256, valid_until FROM {s}.m05_vb_integrations"
                            " ORDER BY valid_from DESC, created_at DESC LIMIT 1")
        assert newest == [(token_sha, None)], newest
        call_id = str(uuid.uuid4())
        code, reply = post(client, tool_calls(call_id, ("tc-1", "lookup", {})))
        assert code == 200, (code, reply)
        assert calls(inst, call_id)[0][:4] == ("BOUND", line, ASSISTANT, PHONE)
        assert e4.q(inst, "SELECT line_id FROM {s}.m05_vb_call_sessions"
                          " WHERE provider_call_id = %s", (f"vapi:{ORG}:{call_id}",)) == [(line,)]


# --------------------------------------------------------------------------------------- W3

START_PREFIX: Final = ["b3.start.a0", "b3.start.lease", "b3.start.a1", "b3.start.pool",
                       "b3.start.runtime", "hold-kv#1"]


def test_vbc_w3_kv_holder_refuses_second_server(pg: s.PgCluster, tmp_path: Path) -> None:
    """W3 (Q4, F3). A is a real vbc_serve (run dir A); pg_locks shows K_V granted to
    `vbc-serve/v<LA>/kv` on database postgres. B (same install, run dir B) is refused
    VOICE_RUNTIME_BUSY from the voice kv step: its trace has every start hook up to
    `b3.start.runtime`, then `body_hold("kv")` (acquisition entered), and NEVER
    `b3.start.voice.kv`; B leaves no lock content, no listener, no backend, and A still holds
    K_V. Control: after A stops, B starts and fires `b3.start.voice.kv`."""
    inst = vbc_install(pg, tmp_path)
    env_a = vbc_env(inst, tmp_path, rd=run_dir(tmp_path, "run-a"))
    env_b = {**env_a, _R: str(run_dir(tmp_path, "run-b"))}
    a = serve(env_a, tmp_path, "a")
    la = a.running()
    assert k_v_holders(inst) == [(f"{APP}/v{la}/kv", True)], k_v_holders(inst)
    b = serve(env_b, tmp_path, "b")
    rc = b.wait(180)
    assert rc == REFUSED_EXIT, (rc, b.out()[-2000:])
    assert b.last_line() == "vbc_serve: refused: VOICE_RUNTIME_BUSY", b.out()[-2000:]
    trace = b.trace()
    starts = [t for t in trace if t.startswith(("b3.start.", "hold-"))]
    assert "hold-kv#1" in starts, starts
    assert starts[:starts.index("hold-kv#1") + 1] == START_PREFIX, starts
    assert "b3.start.voice.kv" not in trace, trace
    assert lock_content(b.rd) is None and lock_free(b.rd)
    assert not port_open(b.port)
    assert k_v_holders(inst) == [(f"{APP}/v{la}/kv", True)]
    assert [n for n in named_backends(inst) if not n.startswith(f"{APP}/v{la}")] == []
    signal_stop(a)
    stopped_cleanly(inst, a)
    b2 = serve(env_b, tmp_path, "b2")
    lb = b2.running()
    assert "b3.start.voice.kv" in b2.trace()
    assert k_v_holders(inst) == [(f"{APP}/v{lb}/kv", True)]
    signal_stop(b2)
    stopped_cleanly(inst, b2)


# --------------------------------------------------------------------------------------- W4

LEASE_LOST_LINE: Final = "vbc_serve: stopped: drained RUNTIME_LEASE_LOST RUNTIME_LEASE_LOST"


def test_vbc_w4_lease_loss_idle_server_exits(pg: s.PgCluster, tmp_path: Path) -> None:
    """W4. The kv backend of a running vbc_serve is terminated: the watcher's lease check fails,
    the lifecycle stops itself (disposition `drained`: the K_S lease was not lost, so its cleanup
    is not `gone`/`terminated`; stop code and reason RUNTIME_LEASE_LOST), the supervisor ends
    uvicorn, the process exits EXIT_RUNTIME_STOPPED within lease_check_s + FENCE_S + T_drain,
    and nothing is left."""
    inst = vbc_install(pg, tmp_path)
    sv = serve(vbc_env(inst, tmp_path), tmp_path, "a")
    la = sv.running()
    t0 = time.monotonic()
    terminate(inst, f"{APP}/v{la}/kv")
    rc = sv.wait(90)
    elapsed = time.monotonic() - t0
    assert rc == RUNTIME_STOPPED_EXIT, (rc, sv.out()[-2000:])
    assert sv.last_line() == LEASE_LOST_LINE, sv.out()[-2000:]
    assert elapsed < 5 + 1 + 54, elapsed
    stopped_cleanly(inst, sv)


def test_vbc_w4_lease_loss_after_b1_no_simulator_write(pg: s.PgCluster, tmp_path: Path) -> None:
    """W4 variant between B1 and the effect: a book over HTTP is held at
    `book_pause("after_b1")` (its INTENT op committed), the kv backend is terminated, the book is
    released: the fence is false, there is NO `sim.book` call, the op never reaches WRITTEN or
    VERIFIED, the request is answered, and the server stops itself and exits."""
    inst = vbc_install(pg, tmp_path)
    sv = serve(vbc_env(inst, tmp_path), tmp_path, "a", book_pause=("after_b1",))
    la = sv.running()
    call_id = str(uuid.uuid4())
    drive_to_offers(sv.port, inst, call_id)
    box: dict[str, Any] = {}
    th = threading.Thread(target=lambda: box.update(r=post(sv.port, tool_calls(
        call_id, ("tc-book", "book", {"option": 1})))), daemon=True)
    th.start()
    sv.reached("book-after_b1#1")
    [(op_id, state, ref, _)] = ops(inst)
    assert (state, ref) == ("INTENT", None)
    terminate(inst, f"{APP}/v{la}/kv")
    sv.go("book-after_b1#1")
    th.join(120)
    assert not th.is_alive()
    code, reply = box["r"]
    assert code == 200, (code, reply)
    assert "sim.book" not in sv.trace()
    rc = sv.wait(90)
    assert rc == RUNTIME_STOPPED_EXIT, (rc, sv.out()[-2000:])
    assert sv.last_line() == LEASE_LOST_LINE, sv.out()[-2000:]
    [(op_after, state_after, ref_after, _)] = ops(inst)
    assert op_after == op_id
    assert state_after not in ("WRITTEN", "VERIFIED") and ref_after is None, state_after
    assert "sim.book" not in sv.trace()
    stopped_cleanly(inst, sv)


# --------------------------------------------------------------------------------------- W5

W5_WORKLOAD: Final = "00000000-0000-4000-8000-00000005c0f1"


def now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def admin_exec(inst: b3.Install, text: str, params: tuple[Any, ...] = ()) -> None:
    """FIXTURE: one statement as the cluster superuser in the target database (committed)."""
    with inst.c.connect(s.TARGET_DB) as a:
        a.execute(text.replace("{s}", f'"{inst.schema}"'), params)


def bind_command(inst: b3.Install, call_id: str) -> dict[str, Any]:
    """The Translator's `m05_vbc_bind` command shape (vbc_vapi._bind) for the installed line."""
    (line,), = e4.q(inst, "SELECT line_id FROM {s}.m05_vb_lines WHERE clinic_id = %s", (CLINIC,))
    return {"provider": "vapi", "org_id": ORG, "call_id": call_id, "clinic_id": CLINIC,
            "now": now_iso(), "assistant_id": ASSISTANT, "phone_number_id": PHONE,
            "line_id": line}


def health_command() -> dict[str, Any]:
    return {"provider": "vapi", "org_id": ORG, "clinic_id": CLINIC, "now": now_iso()}


async def fetch_as(rt: Any, tenant: str, caps: frozenset[str], key: str,
                   command: dict[str, Any]) -> Any:
    """One composed-catalogue statement through the M01 gateway for an explicit principal
    (tenant, capabilities): the platform boundary the vbc port must rely on."""
    from psycopg.types.json import Jsonb

    from haloflow.m01.context import CorrelationSource, Principal, PrincipalKind, TrustedSource

    context = await rt.resolver.resolve(
        principal=Principal(kind=PrincipalKind.WORKLOAD, id=W5_WORKLOAD,
                            auth_method="synthetic_vbc_wire_test",
                            authorized_tenant_ids=frozenset({tenant}), capabilities=caps),
        tenant_hint=tenant, purpose="operations", capabilities=caps,
        source=TrustedSource.WORKER, execution_id=uuid.uuid4(), correlation_id=uuid.uuid4(),
        correlation_source=CorrelationSource.TRUSTED_INFRASTRUCTURE)

    async def body(handle: Any) -> Any:
        row = await handle.fetch_one(key, {"command": Jsonb(command)})
        return None if row is None else row[0]

    return await rt.gateway.with_tenant_transaction(context, body)


def test_vbc_w5_catalog_runtime_keys_protected() -> None:
    """W5 / plan 4. catalog(voice-vbc) has exactly 12 vbc keys: the 11 runtime keys (WRITE,
    capability m05.voice.vbc), all activation-protected, and the health key (READ, its own
    capability), NOT protected. The voice catalogue has none (pin)."""
    p = _m("profiles")
    compiled = p.catalog(VOICE_VBC)
    cat = compiled.catalog
    keys = list(cat.keys())
    vbc = {k for k in keys if k.startswith("m05.voice.vbc.")}
    assert vbc == RUNTIME_KEYS | {HEALTH_KEY}, sorted(vbc ^ (RUNTIME_KEYS | {HEALTH_KEY}))
    for key in sorted(RUNTIME_KEYS):
        st = cat.resolve(key)
        assert (st.mode.name, st.required_capability) == ("WRITE", "m05.voice.vbc"), key
    st = cat.resolve(HEALTH_KEY)
    assert (st.mode.name, st.required_capability) == ("READ", HEALTH_KEY)
    assert compiled.activation_protected & vbc == RUNTIME_KEYS
    voice_keys = list(p.catalog("voice").catalog.keys())
    assert not {k for k in voice_keys if k.startswith("m05.voice.vbc")}


W5_CAPS: Final = {"missing-capability": frozenset({"m05.voice.booking"}),
                  "health-only-principal": frozenset({HEALTH_KEY})}
#: the M01 refusal each case must reach UNCHANGED (vbc_runtime docstring: M01 refusals are not
#: GatewayError): the resolver for an unregistered tenant, the statement boundary otherwise
W5_REFUSAL: Final = {"wrong-tenant": ("TenantDenied", "TENANT_NOT_AUTHORIZED"),
                     "missing-capability": ("CapabilityDenied", "STATEMENT_CAPABILITY_DENIED"),
                     "health-only-principal": ("CapabilityDenied",
                                               "STATEMENT_CAPABILITY_DENIED")}


@pytest.mark.parametrize("case", ["wrong-tenant", "missing-capability",
                                  "health-only-principal"])
def test_vbc_w5_gateway_refusals_no_row_change(pg: s.PgCluster, tmp_path: Path,
                                               case: str) -> None:
    """W5. On the running composition: a vbc port for another tenant, a principal without the
    vbc capability (the VB1 one), and the health-only principal are each refused a real
    `m05.voice.vbc.bind` with no row written; the health-only principal still reads health.
    Control in the same row: the SAME command through the composed port binds exactly once."""
    inst = vbc_install(pg, tmp_path)
    with running_app(vbc_env(inst, tmp_path)) as (app, client):
        gw = app.state.vbc.gateways
        rt, tenant = gw.rt, gw.tenant_id
        assert tenant == inst.state["tenant_id"]
        refused = str(uuid.uuid4())

        async def attempt() -> Any:
            if case == "wrong-tenant":
                return await type(gw)(rt, OTHER_TENANT).call("m05_vbc_bind",
                                                             bind_command(inst, refused))
            return await fetch_as(rt, tenant, W5_CAPS[case], "m05.voice.vbc.bind",
                                  bind_command(inst, refused))

        with pytest.raises(Exception) as caught:
            client.portal.call(attempt)
        want_type, want_code = W5_REFUSAL[case]                 # R-R2: the intended refusal
        assert (type(caught.value).__name__, getattr(caught.value, "reason_code", None)) \
            == (want_type, want_code), repr(caught.value)
        assert type(caught.value).__module__ == "haloflow.m01.errors", type(caught.value)
        assert calls(inst, refused) == []
        if case == "health-only-principal":
            value = client.portal.call(lambda: fetch_as(rt, tenant, W5_CAPS[case], HEALTH_KEY,
                                                        health_command()))
            assert isinstance(value, dict) and value.get("threshold_s") == 600, value
        ok = str(uuid.uuid4())
        out = client.portal.call(gw.call, "m05_vbc_bind", bind_command(inst, ok))
        assert out["state"] == "BOUND", out
        assert len(calls(inst, ok)) == 1


W5_PROBE: contextvars.ContextVar[str | None] = contextvars.ContextVar("w5_probe", default=None)


def instrument_m01(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str]]:
    """Class-level wrappers on the three M01 I/O boundaries a vbc call must cross: the
    resolver (`TenantResolver.resolve`), the tenant transaction
    (`TenantTransactionGateway.with_tenant_transaction`) and the statement boundary
    (`TenantRepositoryHandle._resolve_statement`). Only calls made inside a `probed` call are
    recorded (a context variable; the server's own loops are not counted):
    (boundary, probed name, statement key or "")."""
    from haloflow.m01.gateway import TenantRepositoryHandle, TenantTransactionGateway
    from haloflow.m01.resolver import TenantResolver

    hits: list[tuple[str, str, str]] = []
    resolve = TenantResolver.resolve
    transact = TenantTransactionGateway.with_tenant_transaction
    statement = TenantRepositoryHandle._resolve_statement

    async def resolve_(self: Any, *a: Any, **k: Any) -> Any:
        if (tag := W5_PROBE.get()) is not None:
            hits.append(("resolve", tag, ""))
        return await resolve(self, *a, **k)

    async def transact_(self: Any, *a: Any, **k: Any) -> Any:
        if (tag := W5_PROBE.get()) is not None:
            hits.append(("transaction", tag, ""))
        return await transact(self, *a, **k)

    def statement_(self: Any, key: str) -> Any:
        if (tag := W5_PROBE.get()) is not None:
            hits.append(("statement", tag, key))
        return statement(self, key)

    monkeypatch.setattr(TenantResolver, "resolve", resolve_)
    monkeypatch.setattr(TenantTransactionGateway, "with_tenant_transaction", transact_)
    monkeypatch.setattr(TenantRepositoryHandle, "_resolve_statement", statement_)
    return hits


def test_vbc_w5_no_raw_path(pg: s.PgCluster, tmp_path: Path,
                            monkeypatch: pytest.MonkeyPatch) -> None:
    """W5 "no raw path". The composed vbc port has one public operation, `call`; the controlled
    gateways, the health gateway, VB1 names and malformed names have no runtime key and are
    refused (KeyError) with ZERO attempts at the resolver, transaction and statement boundaries
    (R-R2 instrument) and no row change. Positive control in the same row and instrument: a
    valid `m05_vbc_bind` crosses all three (statement key `m05.voice.vbc.bind`) and binds."""
    inst = vbc_install(pg, tmp_path)
    with running_app(vbc_env(inst, tmp_path)) as (app, client):
        gw = app.state.vbc.gateways
        public = {n for n in dir(type(gw)) if not n.startswith("_")}
        assert public == {"call"}, public
        hits = instrument_m01(monkeypatch)

        async def probed(name: str, command: dict[str, Any]) -> Any:
            token = W5_PROBE.set(name)
            try:
                return await gw.call(name, command)
            finally:
                W5_PROBE.reset(token)

        before = e4.q(inst, "SELECT (SELECT count(*) FROM {s}.m05_vbc_calls),"
                            " (SELECT count(*) FROM {s}.m05_vbc_reconciliations)")
        for name in ("m05_vbc_reconcile", "m05_vbc_read_canonical", "m05_vbc_health",
                     "m05_vb_book_intent", "bind", "m05_vbc_bind;", "M05_VBC_BIND"):
            with pytest.raises(KeyError):
                client.portal.call(probed, name, bind_command(inst, str(uuid.uuid4())))
            assert [h for h in hits if h[1] == name] == [], (name, hits)
        assert e4.q(inst, "SELECT (SELECT count(*) FROM {s}.m05_vbc_calls),"
                          " (SELECT count(*) FROM {s}.m05_vbc_reconciliations)") == before
        ok = str(uuid.uuid4())
        out = client.portal.call(probed, "m05_vbc_bind", bind_command(inst, ok))
        assert out["state"] == "BOUND", out
        seen = {(h[0], h[2]) for h in hits if h[1] == "m05_vbc_bind"}
        assert {("resolve", ""), ("transaction", ""),
                ("statement", "m05.voice.vbc.bind")} <= seen, hits
        assert len(calls(inst, ok)) == 1


W5_ACTIVATION: Final = {
    # a deactivation: a revoke record appended (the immutability trigger allows INSERT)
    "off": ("INSERT INTO {s}.m05_activation_records (record_id, change, actor_id,"
            " ticket_reference, reason, created_at) VALUES (gen_random_uuid(), 'revoke',"
            " gen_random_uuid(), 'SYN-W5', 'synthetic deactivation', clock_timestamp())",
            "M05_NOT_ACTIVATED"),
    # the probe made unreadable (renamed) while the server runs
    "unreadable": ("ALTER FUNCTION {s}.m05_activation_probe() RENAME TO m05_activation_probe_w5",
                   "M05_ACTIVATION_UNREADABLE"),
}


@pytest.mark.parametrize("mode", sorted(W5_ACTIVATION))
def test_vbc_w5_activation_off_runtime_refused_health_answers(pg: s.PgCluster, tmp_path: Path,
                                                              mode: str) -> None:
    """W5. Activation turned off (or made unreadable) while the server runs: a real runtime
    `bind` through the composed port is refused with the activation code and writes nothing;
    the health read (not protected) still answers. Control: the same port bound before the
    change."""
    inst = vbc_install(pg, tmp_path)
    with running_app(vbc_env(inst, tmp_path)) as (app, client):
        gw = app.state.vbc.gateways
        before = str(uuid.uuid4())
        assert client.portal.call(gw.call, "m05_vbc_bind",
                                  bind_command(inst, before))["state"] == "BOUND"
        text, code = W5_ACTIVATION[mode]
        admin_exec(inst, text)
        refused = str(uuid.uuid4())
        with pytest.raises(Exception) as caught:
            client.portal.call(gw.call, "m05_vbc_bind", bind_command(inst, refused))
        assert getattr(caught.value, "reason_code", None) == code, repr(caught.value)
        assert calls(inst, refused) == []
        value = client.portal.call(lambda: fetch_as(gw.rt, gw.tenant_id, frozenset({HEALTH_KEY}),
                                                    HEALTH_KEY, health_command()))
        assert isinstance(value, dict) and value.get("threshold_s") == 600, value


# --------------------------------------------------------------------------------------- W6

def test_vbc_w6_normal_mode_end_to_end_over_http(pg: s.PgCluster, tmp_path: Path) -> None:
    """W6. A real vbc_serve (real uvicorn, real socket) in normal mode: binding, the ledger rows
    DONE, offers published, then a book with exactly ONE simulator write, the op VERIFIED by
    this lifespan's worker and the VB1 session BOOKED_VERIFIED, each asserted in the database
    at its own step; the caller hears the verified booking sentence (provider and location from
    the display map), equal to the stored ledger reply; a provider retry of the same toolCallId
    is answered from the ledger with the same text and no second write. Stop: SIGTERM through
    the bridge, exit 0, the SIGNAL line, nothing left."""
    inst = vbc_install(pg, tmp_path)
    sv = serve(vbc_env(inst, tmp_path), tmp_path, "a")
    la = sv.running()
    assert sv.probe()["mode"] == "normal"
    call_id = str(uuid.uuid4())
    drive_to_offers(sv.port, inst, call_id)
    [(_, _, _, _, session)] = calls(inst, call_id)
    assert session is not None
    assert ops(inst) == []
    assert sv.trace().count("sim.book") == 0
    code, reply = post(sv.port, tool_calls(call_id, ("tc-book", "book", {"option": 1})))
    assert code == 200, (code, reply)
    assert tool_rows(inst, call_id)["tc-book"] == ("book", "DONE")
    [(_, state, ref, origin)] = ops(inst)
    assert (state, ref is not None, origin) == ("VERIFIED", True, f"vb1sim-{la}")
    assert sv.trace().count("sim.book") == 1
    assert e4.q(inst, "SELECT status FROM {s}.m05_vb_call_sessions WHERE session_id = %s",
                (session,)) == [("BOOKED_VERIFIED",)]
    text = result_text(reply, "tc-book")                       # R-R3: the caller-facing reply
    assert text.startswith(BOOKED_PREFIX), text
    assert text == ledger_reply(inst, call_id, "tc-book"), (text, ledger_reply(inst, call_id,
                                                                               "tc-book"))
    code, again = post(sv.port, tool_calls(call_id, ("tc-book", "book", {"option": 1})))
    assert (code, again) == (200, reply)
    assert result_text(again, "tc-book") == text
    assert sv.trace().count("sim.book") == 1
    signal_stop(sv)
    stopped_cleanly(inst, sv)


# --------------------------------------------------------------------------------------- W7

W7_LOOPS: Final = ("recover", "abandon", "handoff", "late", "vbc_end", "vbc_idle",
                   "vbc_recovery")
#: CP-O amendment A-O1 (plan v1r3 1.3 row 12 / 1.5): CP-O adds the voice task
#: `vbc_control_close` (D2 closes the control acceptance), so `voice.tasks` is the seven loops
#: plus it. W7_LOOPS stays the seven loops with a database effect (W7 is parametrized by it).
VOICE_TASKS: Final = (*W7_LOOPS, "vbc_control_close")
PATIENT: Final = "P-SYN-1"                  # vb_fixtures P1
PROVIDER: Final = "PR-SYN-1"
DEPARTMENT: Final = "D-SYN"
LOCATION: Final = "L-SYN-1"
TIME_ZONE: Final = "America/New_York"


def admin_tx(inst: b3.Install, stmts: list[tuple[str, tuple[Any, ...]]]) -> None:
    """FIXTURE: statements as the cluster superuser in ONE transaction with
    session_replication_role = replica (FKs and user triggers skipped; CHECKs still apply)."""
    with inst.c.connect(s.TARGET_DB) as a:
        a.execute("SET session_replication_role = replica")
        with a.transaction():
            for text, params in stmts:
                a.execute(text.replace("{s}", f'"{inst.schema}"'), params)


def line_of(inst: b3.Install) -> str:
    (line,), = e4.q(inst, "SELECT line_id FROM {s}.m05_vb_lines WHERE clinic_id = %s", (CLINIC,))
    return str(line)


def zulu(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def vb1_session(inst: b3.Install, t0: datetime, status: str, *, reasons: tuple[str, ...] = (),
                last: datetime | None = None,
                terminal: bool = False) -> tuple[str, tuple[str, tuple[Any, ...]]]:
    sid = str(uuid.uuid4())
    last = t0 if last is None else last
    return sid, ("INSERT INTO {s}.m05_vb_call_sessions (session_id, clinic_id, provider_call_id,"
                 " line_id, status, patient_ref, handoff_reasons, handoff_done, outcome_mode,"
                 " finalized_at, opened_at, last_activity_at)"
                 " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                 (sid, CLINIC, f"w7-{sid[:8]}", line_of(inst), status, PATIENT, list(reasons),
                  list(reasons) if terminal else [], "SIMULATED" if terminal else None,
                  t0 - timedelta(minutes=1) if terminal else None, last - timedelta(minutes=1),
                  last))


def vb1_op(sid: str, t0: datetime, state: str, *,
           lease_until: datetime | None) -> tuple[str, list[tuple[str, tuple[Any, ...]]]]:
    """An offer and one op of session `sid` by a FOREIGN worker (the canonical request of
    vb1_world, written out for the synthetic clinic)."""
    oid, op = str(uuid.uuid4()), str(uuid.uuid4())
    handle = f"w7-handle-{uuid.uuid4().hex}"
    start = (t0 + timedelta(days=2)).replace(minute=0, second=0, microsecond=0)
    slot = f"SLOT-W7-{uuid.uuid4().hex[:8]}"
    canon = json.dumps(["vb1-c1", CLINIC, sid, "w7-op", hashlib.sha256(handle.encode())
                        .hexdigest(), PATIENT, VISIT_TYPE, PROVIDER, DEPARTMENT, LOCATION, slot,
                        zulu(start), zulu(start + timedelta(minutes=30))],
                       ensure_ascii=True, separators=(",", ":"))
    terminal = state == "UNRESOLVED"
    response = json.dumps({"v": "vb1-r1", "kind": "OP_UNRESOLVED", "op_id": op,
                           "client_op_id": "w7-op", "retryable": False,
                           "session_after": "PENDING_STAFF", "callback": None, "text": "w7"},
                          separators=(",", ":")) if terminal else None
    return op, [
        ("INSERT INTO {s}.m05_vb_offers (offer_id, clinic_id, session_id, handle_sha256,"
         " patient_ref, visit_type_id, provider_id, department_id, location_id, slot_ref,"
         " start_utc, end_utc, time_zone, expires_at, created_at, consumed_by_op)"
         " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
         (oid, CLINIC, sid, hashlib.sha256(handle.encode()).hexdigest(), PATIENT, VISIT_TYPE,
          PROVIDER, DEPARTMENT, LOCATION, slot, start, start + timedelta(minutes=30), TIME_ZONE,
          t0 + timedelta(minutes=10), t0 - timedelta(minutes=3), op)),
        ("INSERT INTO {s}.m05_vb_operations (op_id, clinic_id, session_id, client_op_id,"
         " offer_id, state, origin_worker, lease_owner, lease_until, canonical, digest, op_ref,"
         " appointment_ref, response_json, terminal_at, book_started_at, created_at)"
         " VALUES (%s,%s,%s,'w7-op',%s,%s,'vb1sim-foreign',%s,%s,%s,%s,%s,NULL,%s,%s,%s,%s)",
         (op, CLINIC, sid, oid, state, None if terminal else "vb1sim-foreign", lease_until,
          canon, hashlib.sha256(canon.encode()).hexdigest(), uuid.uuid4().hex, response,
          t0 - timedelta(minutes=1) if terminal else None, t0 - timedelta(minutes=2),
          t0 - timedelta(minutes=2))),
    ]


_VBC_CALL: Final = ("INSERT INTO {s}.m05_vbc_calls (provider, org_id, call_id, assistant_id,"
                    " phone_number_id, line_id, clinic_id, state, end_kind, created_at,"
                    " last_event_at, updated_at) VALUES ('vapi',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)")


def w7_seed(inst: b3.Install, loop: str, t0: datetime) -> Callable[[], bool]:
    """Seeds ONLY `loop`'s precondition (timestamps relative to the frozen clock t0) and returns
    the predicate of that loop's first-step database effect."""
    if loop == "abandon":
        sid, stmt = vb1_session(inst, t0, "VERIFIED", last=t0 - timedelta(minutes=40))
        admin_tx(inst, [stmt])
        return lambda: e4.q(inst, "SELECT status FROM {s}.m05_vb_call_sessions"
                                  " WHERE session_id = %s", (sid,)) == [("ABANDONED",)]
    if loop == "handoff":
        sid, stmt = vb1_session(inst, t0, "VERIFIED", reasons=("staff_request",))
        admin_tx(inst, [stmt])
        return lambda: e4.q(inst, "SELECT status, handoff_done FROM {s}.m05_vb_call_sessions"
                                  " WHERE session_id = %s", (sid,)) \
            == [("PENDING_STAFF", ["staff_request"])]
    if loop == "recover":
        sid, stmt = vb1_session(inst, t0, "VERIFIED")
        op, op_stmts = vb1_op(sid, t0, "INTENT", lease_until=t0 - timedelta(seconds=5))
        admin_tx(inst, [stmt, *op_stmts,
                        ("UPDATE {s}.m05_vb_call_sessions SET status = 'BOOKING',"
                         " active_op_id = %s, last_op_id = %s WHERE session_id = %s",
                         (op, op, sid))])
        return lambda: e4.q(inst, "SELECT state FROM {s}.m05_vb_operations WHERE op_id = %s",
                            (op,)) == [("UNRESOLVED",)]
    if loop == "late":
        sid, stmt = vb1_session(inst, t0, "PENDING_STAFF", terminal=True)
        op, op_stmts = vb1_op(sid, t0, "UNRESOLVED", lease_until=None)
        obs = str(uuid.uuid4())
        admin_tx(inst, [stmt, *op_stmts,
                        ("UPDATE {s}.m05_vb_call_sessions SET last_op_id = %s"
                         " WHERE session_id = %s", (op, sid)),
                        ("INSERT INTO {s}.m05_vb_late_observations (obs_id, clinic_id,"
                         " session_id, op_id, kind, appointment_ref, received_at, status,"
                         " attempts, lease_owner, lease_until) VALUES (%s,%s,%s,%s,'CONFLICT',"
                         " NULL,%s,'PENDING',0,NULL,NULL)",
                         (obs, CLINIC, sid, op, t0 - timedelta(seconds=30)))])
        return lambda: e4.q(inst, "SELECT status FROM {s}.m05_vb_late_observations"
                                  " WHERE obs_id = %s", (obs,)) == [("PROCESSED",)]
    cid = str(uuid.uuid4())
    if loop == "vbc_idle":
        admin_tx(inst, [(_VBC_CALL, (ORG, cid, ASSISTANT, PHONE, line_of(inst), CLINIC, "BOUND",
                                     None, t0 - timedelta(minutes=50),
                                     t0 - timedelta(minutes=40), t0 - timedelta(minutes=40)))])
        # green amendment G-A3: the idle step begins the end (ENDING, disconnect, ending_since
        # set by the t253 trigger) and, the call attaching to VB1, completes it in the same step
        # (ENDED keeps end_kind and ending_since); both are that loop's effect
        return lambda: [r[:2] for r in e4.q(
            inst, "SELECT state, end_kind, ending_since FROM {s}.m05_vbc_calls"
                  " WHERE call_id = %s AND ending_since IS NOT NULL", (cid,))] \
            in ([("ENDING", "disconnect")], [("ENDED", "disconnect")])
    if loop == "vbc_end":
        seeded = t0 - timedelta(minutes=2)
        admin_tx(inst, [(_VBC_CALL, (ORG, cid, ASSISTANT, PHONE, line_of(inst), CLINIC,
                                     "ENDING", "disconnect", t0 - timedelta(minutes=10),
                                     seeded, seeded))])
        return lambda: bool(e4.q(
            inst, "SELECT 1 FROM {s}.m05_vbc_calls WHERE call_id = %s"
                  " AND (updated_at > %s OR end_attempts > 0 OR state = 'ENDED')",
            (cid, seeded)))
    assert loop == "vbc_recovery", loop
    token = str(uuid.uuid4())
    admin_tx(inst, [
        (_VBC_CALL, (ORG, cid, ASSISTANT, PHONE, line_of(inst), CLINIC, "BOUND", None,
                     t0 - timedelta(minutes=5), t0, t0)),
        ("INSERT INTO {s}.m05_vbc_tool_calls (provider, org_id, call_id, tool_call_id, clinic_id,"
         " digest, tool_name, state, claim_token, lease_until, created_at, updated_at)"
         " VALUES ('vapi',%s,%s,'tc-w7',%s,%s,'lookup','RECOVERY_PENDING',%s,%s,%s,%s)",
         (ORG, cid, CLINIC, "0" * 64, token, t0 - timedelta(minutes=1),
          t0 - timedelta(minutes=3), t0 - timedelta(minutes=1)))])
    return lambda: bool(e4.q(
        inst, "SELECT 1 FROM {s}.m05_vbc_tool_calls WHERE call_id = %s AND tool_call_id = 'tc-w7'"
              " AND (state = 'RECOVERED' OR claim_token IS DISTINCT FROM %s::uuid"
              " OR recovery_attempts > 0)", (cid, token)))


@pytest.mark.parametrize("loop", W7_LOOPS)
def test_vbc_w7_each_loop_has_its_database_effect(pg: s.PgCluster, tmp_path: Path,
                                                  loop: str) -> None:
    """W7. Only `loop`'s precondition is seeded (relative to the frozen voice clock t0, through
    the test seam `vbc_runtime.VOICE_CLOCK`); the composition starts exactly the 7 loops in
    `voice.tasks`, and that loop's first step (run at once by `run_loop`) produces its database
    effect. A mutation removing the loop is killed by its row (CP-R green campaign)."""
    inst = vbc_install(pg, tmp_path)
    e4.first_start(inst, VOICE_VBC)   # green amendment G-A1: seed after the runtime marker
    t0 = datetime.now(UTC)
    effect = w7_seed(inst, loop, t0)
    assert not effect(), f"{loop}: the seed already shows the effect"
    _m("haloflow.m05.vbc_runtime").VOICE_CLOCK = lambda: t0
    with running_app(vbc_env(inst, tmp_path)) as (app, _client):
        voice = app.state.lifecycle.voice
        assert sorted(voice.tasks) == sorted(VOICE_TASKS), sorted(voice.tasks)
        until(effect, 30, f"{loop} effect")


# --------------------------------------------------------------------------------------- W8

def test_vbc_w8_restart_after_terminal_stop(pg: s.PgCluster, tmp_path: Path,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    """W8 (F3 corrected). Run 1 (a real vbc_serve) is stopped while call A's book is held after
    its simulator write (op WRITTEN, ledger row CLAIMED, read-back held) and call B's lookup is
    held after its claim (ledger row CLAIMED). SIGTERM through the bridge: D0 and D3 are stamped
    after the signal; a new request after D0 is not admitted (no row); D3 cannot drain, so
    `fatal: HTTP_NOT_DRAINED http` and exit 3 come 10..12.5 s after D3 (the T_HTTP window, well
    before uvicorn's 55 s graceful cancellation); neither held request is released, cancelled or
    answered (both clients see the connection drop). Run 2 (in process, voice clock 2 min ahead
    so the run-1 leases are expired):
    (a) VB1 refuses Auth(old token hash, line) and accepts the new route's Auth;
    (b) a new signed call binds with the new route and its offers exclude run 1's tainted slot;
    (c) (green amendment G-A2) B's non-book row is still CLAIMED (the recovery sweep takes only
        RECOVERY_PENDING rows, P1a rule 5); the provider's retry of B's toolCallId takes it to
        RECOVERED (rule 1) and answers the stored ledger reply;
    (d) VB1 recovery resolves the old op UNRESOLVED (no false confirmation); the provider's
        retry of A's toolCallId then re-executes the stored book payload and the caller hears
        the unresolved text (never a booking sentence), equal to the stored ledger reply; a
        further retry gets the same text; run 2 makes NO simulator write."""
    inst = vbc_install(pg, tmp_path)
    env = vbc_env(inst, tmp_path)
    run1 = serve(env, tmp_path, "run1", sim_hold=("get_appointment",),
                 tpause=("after_claim#5",))
    run1.running()
    old_token = e4.q(inst, "SELECT token_sha256 FROM {s}.m05_vb_integrations"
                           " WHERE valid_until IS NULL")[0][0]
    call_a, call_b = str(uuid.uuid4()), str(uuid.uuid4())
    drive_to_offers(run1.port, inst, call_a)                 # after_claim #1..#3
    box: dict[str, Any] = {}
    ta = bg_post(box, "a", run1.port, tool_calls(call_a, ("tc-book", "book", {"option": 1})))
    run1.reached("sim-get_appointment#1")                    # after_claim #4 passed
    [(op_id, state, ref, _)] = ops(inst)
    assert state == "WRITTEN" and ref is not None, state
    assert run1.trace().count("sim.book") == 1
    assert tool_rows(inst, call_a)["tc-book"] == ("book", "CLAIMED")
    tainted_slot = e4.q(inst, "SELECT o.slot_ref FROM {s}.m05_vb_operations p"
                              " JOIN {s}.m05_vb_offers o ON o.offer_id = p.offer_id"
                              " WHERE p.op_id = %s", (op_id,))[0][0]
    tb = bg_post(box, "b", run1.port, tool_calls(call_b, ("tc-b", "lookup", {})))
    run1.reached("tpause-after_claim#5")
    assert tool_rows(inst, call_b)["tc-b"] == ("lookup", "CLAIMED")
    sent = run1.sigterm()                                     # R-R1: through the bridge
    run1.reached_point("b3.stop.http")
    stamps = run1.stamps()
    d0, d3 = stamps["b3.stop.watcher"], stamps["b3.stop.http"]
    assert sent <= d0 <= d3 <= sent + 5, (sent, d0, d3)
    late = str(uuid.uuid4())                                  # admission closed after D0
    outcome = attempt_post(run1.port, tool_calls(late, ("tc-late", "lookup", {})))
    assert outcome[0] == "error" or outcome[1] != 200, outcome
    assert calls(inst, late) == []
    assert run1.wait(120) == TERMINAL_EXIT, run1.out()[-2000:]
    exited = time.time()
    assert 10 <= exited - d3 <= 12.5, (exited - d3, d3)       # inside D3, before uvicorn's 55 s
    assert "fatal: HTTP_NOT_DRAINED http" in run1.out(), run1.out()[-2000:]
    assert not any(ln.startswith("vbc_serve: stopped:") for ln in run1.out().splitlines())
    assert run1.cancelled() == [], run1.cancelled()           # never cancelled by uvicorn
    assert not (run1.bar / "sim-get_appointment#1.released").exists()
    assert not (run1.bar / "tpause-after_claim#5.released").exists()
    ta.join(30)
    tb.join(30)
    assert box["a"][0] == "error" and box["b"][0] == "error", box   # no HTTP response at all
    assert tool_rows(inst, call_a)["tc-book"] == ("book", "CLAIMED")
    assert tool_rows(inst, call_b)["tc-b"] == ("lookup", "CLAIMED")
    s.wait_for(lambda: named_backends(inst) == [], 60)        # the server notices the exit

    sim_books: list[str] = []
    sim = _m("vb_scheduler_sim").VbSchedulerSim
    original_book = sim.book

    async def counting_book(self: Any, *a: Any, **k: Any) -> Any:
        sim_books.append("book")
        return await original_book(self, *a, **k)

    monkeypatch.setattr(sim, "book", counting_book)
    ahead = datetime.now(UTC) + timedelta(minutes=2)
    _m("haloflow.m05.vbc_runtime").VOICE_CLOCK = lambda: ahead
    vb_booking = _m("haloflow.m05.vb_booking")
    with running_app(env) as (app, client):
        voice = app.state.lifecycle.voice
        route = app.state.vbc.settings.assistants[ASSISTANT]
        assert route.token_sha256 != old_token
        old = client.portal.call(voice.service.open_session,
                                 vb_booking.Auth(old_token, route.line_id), "vapi:w8-old")
        new = client.portal.call(voice.service.open_session,
                                 vb_booking.Auth(route.token_sha256, route.line_id), "vapi:w8-new")
        assert old.status >= 400 and new.status == 200, (old, new)            # (a)
        call_c = str(uuid.uuid4())
        drive_to_offers(client, inst, call_c)                                   # (b)
        assert calls(inst, call_c)[0][1] == route.line_id
        slots = {str(r[0]) for r in e4.q(
            inst, "SELECT o.slot_ref FROM {s}.m05_vb_offers o JOIN {s}.m05_vb_call_sessions c"
                  " ON c.session_id = o.session_id WHERE c.provider_call_id = %s",
            (f"vapi:{ORG}:{call_c}",))}
        assert slots and tainted_slot not in slots, (tainted_slot, slots)
        # (c) green amendment G-A2 (P1a rules 1 and 5): the sweep never takes a CLAIMED row;
        # the provider's retry of B's toolCallId after the lease moves it to RECOVERY_PENDING,
        # calls VB1 handoff once and answers the recovered (callback) reply from the ledger
        assert tool_rows(inst, call_b)["tc-b"] == ("lookup", "CLAIMED")
        code, b_reply = post(client, tool_calls(call_b, ("tc-b", "lookup", {})))
        assert code == 200, (code, b_reply)
        assert tool_rows(inst, call_b)["tc-b"] == ("lookup", "RECOVERED")
        assert result_text(b_reply, "tc-b") == ledger_reply(inst, call_b, "tc-b"), b_reply
        until(lambda: ops(inst)[0][1] == "UNRESOLVED", 60, "old op resolved")  # (d)
        [(op_after, state_after, _, _)] = ops(inst)
        assert (op_after, state_after) == (op_id, "UNRESOLVED")
        assert e4.q(inst, "SELECT count(*) FROM {s}.m05_vb_items WHERE op_id = %s"
                          " AND reason LIKE 'write_unconfirmed%%'", (op_id,))[0][0] == 1
        code, reply = post(client, tool_calls(call_a, ("tc-book", "book", {"option": 1})))
        assert code == 200, (code, reply)
        assert tool_rows(inst, call_a)["tc-book"] == ("book", "DONE")
        text = result_text(reply, "tc-book")              # R-R3: what the caller hears
        assert text.startswith(UNRESOLVED_TEXT), text
        assert "You're booked" not in text, text
        assert text == ledger_reply(inst, call_a, "tc-book"), (text, ledger_reply(
            inst, call_a, "tc-book"))
        code, again = post(client, tool_calls(call_a, ("tc-book", "book", {"option": 1})))
        assert code == 200 and result_text(again, "tc-book") == text, (code, again)
        assert ops(inst)[0][1] == "UNRESOLVED"
        assert sim_books == []


def test_vbc_w8b_signal_drains_request_released_in_window(pg: s.PgCluster,
                                                         tmp_path: Path) -> None:
    """W8 control (R-R1 bounded release). One lookup is held after its claim; SIGTERM through
    the bridge; D3 (`b3.stop.http`) starts; the hold is released 3 s into the 10 s window. The
    held request is answered 200 with its ledger row DONE, nothing is cancelled, the process
    exits 0 with the SIGNAL line before D3 + T_HTTP, and nothing is left."""
    inst = vbc_install(pg, tmp_path)
    sv = serve(vbc_env(inst, tmp_path), tmp_path, "a", tpause=("after_claim#1",))
    sv.running()
    call_id = str(uuid.uuid4())
    box: dict[str, Any] = {}
    th = bg_post(box, "r", sv.port, tool_calls(call_id, ("tc-held", "lookup", {})))
    sv.reached("tpause-after_claim#1")
    assert tool_rows(inst, call_id)["tc-held"] == ("lookup", "CLAIMED")
    sent = sv.sigterm()
    sv.reached_point("b3.stop.http")
    d3 = sv.stamps()["b3.stop.http"]
    assert sent <= sv.stamps()["b3.stop.watcher"] <= d3, (sent, sv.stamps())
    assert sv.proc.poll() is None
    time.sleep(max(0.0, d3 + 3 - time.time()))
    sv.go("tpause-after_claim#1")
    th.join(30)
    assert box.get("r", ("missing",))[:2] == ("reply", 200), box
    assert tool_rows(inst, call_id)["tc-held"] == ("lookup", "DONE")
    rc = sv.wait(60)
    exited = time.time()
    assert rc == 0, (rc, sv.out()[-2000:])
    assert exited - d3 < 10, exited - d3
    assert sv.last_line() == SIGNAL_LINE, sv.out()[-2000:]
    assert "fatal:" not in sv.out(), sv.out()[-2000:]
    assert sv.cancelled() == [], sv.cancelled()
    assert (sv.bar / "tpause-after_claim#1.released").exists()
    stopped_cleanly(inst, sv)


# --------------------------------------------------------------------------------------- W9

def test_vbc_w9_rollback_run_dir_lock_held(pg: s.PgCluster, tmp_path: Path,
                                           monkeypatch: pytest.MonkeyPatch,
                                           capsys: pytest.CaptureFixture[str]) -> None:
    """W9 (run-dir lock). Another holder has the run-dir lock: VBC_ALREADY_RUNNING, exit 2,
    zero connect attempts, the holder's content untouched, no backend."""
    vbc_serve = _m("haloflow.m05.vbc_serve")
    inst = vbc_install(pg, tmp_path)
    env = vbc_env(inst, tmp_path)
    rd = Path(env[_R])
    holder = (rd / LOCK).open("a+")
    os.chmod(rd / LOCK, 0o600)
    fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        holder.write(json.dumps({"lifespan": "holder", "pid": 1, "mode": "normal"}))
        holder.flush()
        box: dict[str, Any] = {}
        capsys.readouterr()
        rec = Recorder(monkeypatch)
        rc = vbc_serve.main(["--port", str(free_port())], environ=env,
                            serve=lifespan_serve(box))
        events = list(rec.events)
        monkeypatch.undo()
        err = capsys.readouterr().err
        assert events == [], events
        assert rc == REFUSED_EXIT, (rc, err[-1000:])
        assert err.splitlines()[-1:] == ["vbc_serve: refused: VBC_ALREADY_RUNNING"], err
        assert lock_content(rd) == {"lifespan": "holder", "pid": 1, "mode": "normal"}
        assert named_backends(inst) == []
    finally:
        fcntl.flock(holder, fcntl.LOCK_UN)
        holder.close()


W9_POINTS: Final = ("b3.start.a0", "b3.start.lease", "b3.start.pool", "b3.start.runtime",
                    "b3.start.voice.kv", "b3.start.voice.rotate", "b3.start.voice.service",
                    "b3.start.voice.vbc", "b3.start.wiring", "b3.start.watcher")


@pytest.mark.parametrize("point", W9_POINTS)
def test_vbc_w9_rollback_after_start_hook(pg: s.PgCluster, tmp_path: Path,
                                          capsys: pytest.CaptureFixture[str],
                                          point: str) -> None:
    """W9 (lifecycle hook points; `b3.start.voice.vbc` fires after the extension's loops are in
    `voice.tasks`). The start fails at `point`: `vbc_serve: failed: start`, exit 1; nothing
    remains: lock content cleared and the lock free, no backend, K_V and K_S free, every voice
    task done."""
    vbc_serve = _m("haloflow.m05.vbc_serve")
    inst = vbc_install(pg, tmp_path)
    env = vbc_env(inst, tmp_path)
    rd = Path(env[_R])
    seen: list[str] = []

    def fault(p: str, info: Any) -> None:
        seen.append(p)
        if p == point:
            raise RuntimeError("W9 injected fault")

    s.mod("hooks").FAULT = fault
    box: dict[str, Any] = {}
    capsys.readouterr()
    rc = vbc_serve.main(["--port", str(free_port())], environ=env, serve=lifespan_serve(box))
    err = capsys.readouterr().err
    assert point in seen, seen
    assert rc == 1, (rc, err[-1000:])
    assert err.splitlines()[-1:] == ["vbc_serve: failed: start"], err[-1000:]
    assert lock_content(rd) is None and lock_free(rd)
    assert named_backends(inst) == []
    assert k_v_free(inst) and b3.ks_free(inst)
    lc = box["app"].state.lifecycle
    assert lc.state == "FAILED", lc.state
    if lc.voice is not None:
        assert all(t.done() for t in lc.voice.tasks.values()), lc.voice.tasks


def test_vbc_w9_rollback_port_occupied(pg: s.PgCluster, tmp_path: Path) -> None:
    """W9 (listener bind failure). The port is occupied: uvicorn's lifespan startup completed
    (the lifecycle reached its watcher hook), then the bind fails, the lifespan shutdown drains,
    the process exits non-zero, and nothing remains (lock, backends, K_V)."""
    inst = vbc_install(pg, tmp_path)
    env = vbc_env(inst, tmp_path)
    with socket.socket() as occupant:
        occupant.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
        occupant.bind(("127.0.0.1", 0))
        occupant.listen(1)
        port = int(occupant.getsockname()[1])
        sv = serve(env, tmp_path, "a", port=port)
        rc = sv.wait(180)
        assert rc != 0, sv.out()[-2000:]
        assert "address already in use" in sv.out().lower(), sv.out()[-2000:]
        assert "Traceback" not in sv.out(), sv.out()[-2000:]
        assert "b3.start.watcher" in sv.trace(), sv.trace()
        assert lock_content(sv.rd) is None and lock_free(sv.rd)
        assert named_backends(inst) == []
        assert k_v_free(inst)


class _LockOsFault:
    """W9c fault (Codex REVISE 945bef9e, R-G1): stands in for `vbc_runtime.os` and forwards
    everything, except that the FIRST call of the targeted function (which is the one inside
    `RunDirLock.write`, after `lc.start()` has succeeded) fails: `ftruncate`, `pwrite-error` and
    `fsync` raise OSError(EIO); `pwrite-short` writes only the first half of the metadata and
    returns the short count (a partial publication that raises nothing)."""

    def __init__(self, real: Any, point: str) -> None:
        self._real = real
        self._point = point
        self.fired = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)

    def _arm(self, name: str) -> bool:
        if self._point == name and not self.fired:
            self.fired = True
            return True
        return False

    def ftruncate(self, fd: int, length: int) -> None:
        if self._arm("ftruncate"):
            raise OSError(5, "W9c injected ftruncate failure")
        self._real.ftruncate(fd, length)

    def pwrite(self, fd: int, data: bytes, offset: int) -> int:
        if self._arm("pwrite-error"):
            raise OSError(5, "W9c injected pwrite failure")
        if self._arm("pwrite-short"):
            return int(self._real.pwrite(fd, data[: len(data) // 2], offset))
        return int(self._real.pwrite(fd, data, offset))

    def fsync(self, fd: int) -> None:
        if self._arm("fsync"):
            raise OSError(5, "W9c injected fsync failure")
        self._real.fsync(fd)


W9C_POINTS: Final = ("ftruncate", "pwrite-error", "pwrite-short", "fsync", "supervisor",
                     "control")


@pytest.mark.parametrize("point", W9C_POINTS)
def test_vbc_w9c_failure_after_start_stops_before_unlock(pg: s.PgCluster, tmp_path: Path,
                                                         monkeypatch: pytest.MonkeyPatch,
                                                         capsys: pytest.CaptureFixture[str],
                                                         point: str) -> None:
    """W9c (Codex REVISE 945bef9e, R-G1; additive). `lc.start()` succeeds (the real lifecycle
    holds its pool, K_V/K_S leases and workers), then the start fails in the window before
    serving: while publishing the run-dir lock metadata (truncate, write error, a SHORT write =
    partial publication, fsync) or creating the supervisor. Required: `vbc_serve: failed: start`,
    exit 1; the lifespan requested the stop and awaited it, so at the moment the run-dir lock
    is released the lifecycle is already STOPPED (drained, reason LIFESPAN) and release is the
    last step; afterwards the lock content is cleared (including a partial publication) and the
    lock is free, no named backend, K_V and K_S free, every voice task done. `control`: no
    fault, the same in-process lifespan exits 0 with the same stop-before-unlock order."""
    vbc_serve = _m("haloflow.m05.vbc_serve")
    vbc_runtime = _m("haloflow.m05.vbc_runtime")
    inst = vbc_install(pg, tmp_path)
    env = vbc_env(inst, tmp_path)
    rd = Path(env[_R])
    box: dict[str, Any] = {}
    order: list[tuple[str, str]] = []
    fault: _LockOsFault | None = None
    if point in ("ftruncate", "pwrite-error", "pwrite-short", "fsync"):
        fault = _LockOsFault(vbc_runtime.os, point)
        monkeypatch.setattr(vbc_runtime, "os", fault)
    elif point == "supervisor":
        def no_supervisor(app: Any, lc: Any) -> Any:
            order.append(("supervisor", lc.state))
            raise RuntimeError("W9c injected supervisor failure")
        monkeypatch.setattr(vbc_runtime, "_supervise", no_supervisor)
    real_release = vbc_runtime.RunDirLock.release

    def release(self: Any) -> None:
        order.append(("release", box["app"].state.lifecycle.state))
        real_release(self)

    monkeypatch.setattr(vbc_runtime.RunDirLock, "release", release)
    capsys.readouterr()
    rc = vbc_serve.main(["--port", str(free_port())], environ=env, serve=lifespan_serve(box))
    err = capsys.readouterr().err
    monkeypatch.undo()
    lc = box["app"].state.lifecycle
    if fault is not None:
        assert fault.fired, point
    if point == "control":
        assert rc == 0, (rc, err[-1000:])
    else:
        assert rc == 1, (rc, err[-1000:])
        assert err.splitlines()[-1:] == ["vbc_serve: failed: start"], err[-1000:]
    if point == "supervisor":
        assert order[0] == ("supervisor", "RUNNING"), order
    assert order[-1] == ("release", "STOPPED"), order       # stopped before unlock; last step
    assert [o for o in order if o[0] == "release"] == [("release", "STOPPED")], order
    result = box["app"].state.vbc_result
    assert result is not None and (result.disposition, result.reason) == ("drained",
                                                                          "LIFESPAN"), result
    assert lc.state == "STOPPED", lc.state
    assert lock_content(rd) is None and lock_free(rd)
    assert named_backends(inst) == []
    assert k_v_free(inst) and b3.ks_free(inst)
    assert lc.voice is not None and all(t.done() for t in lc.voice.tasks.values()), \
        lc.voice.tasks


# --------------------------------------------------------------------------------------- W10

def test_vbc_w10_normal_mode_has_no_controlled_path(pg: s.PgCluster, tmp_path: Path) -> None:
    """W10. A real normal-mode vbc_serve: `vbc_controlled` never imported; the service,
    RecoveryWorker and Sweepers all use the TaintedAdapter (no StagedAdapter); quiescence owns
    `/ctl` and no `/ctl` backend exists. The runtime login really cannot SET ROLE to the
    controlled role nor execute t251/t252 (42501)."""
    inst = vbc_install(pg, tmp_path)
    sv = serve(vbc_env(inst, tmp_path), tmp_path, "a")
    la = sv.running()
    probe = sv.probe()
    assert "haloflow.m05.vbc_controlled" not in probe["modules"], probe["modules"]
    assert {"haloflow.m05.vbc_serve", "haloflow.m05.vbc_runtime",
            "haloflow.m05.vbc_service"} <= set(probe["modules"])
    assert probe["mode"] == "normal"
    assert (probe["adapter"], probe["service"], probe["service_adapter"],
            probe["recovery_adapter"], probe["sweepers_adapter"]) \
        == ("TaintedAdapter", "VbcService", "TaintedAdapter", "TaintedAdapter", "TaintedAdapter")
    assert f"{APP}/v{la}/ctl" in probe["owned"], probe["owned"]
    assert sorted(probe["tasks"]) == sorted(VOICE_TASKS)
    assert [n for n in named_backends(inst) if n.endswith("/ctl")] == []
    import psycopg

    with psycopg.connect(b3.runtime_conninfo(inst), autocommit=True) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SET ROLE haloflow_vbc_controlled")
        for fn in ("m05_vbc_read_canonical", "m05_vbc_reconcile"):
            with pytest.raises(psycopg.Error) as caught:
                conn.execute(f'SELECT "{inst.schema}".{fn}(%s::jsonb)', ("{}",))
            assert caught.value.sqlstate == "42501", (fn, caught.value.sqlstate)
    signal_stop(sv)
    stopped_cleanly(inst, sv)


# --------------------------------------------------------------------------------------- W11

CONTROLLED_ROLE: Final = "haloflow_vbc_controlled"


def w11_obligation(inst: b3.Install, op: str, item: str, sid: str) -> list[Any]:
    """The VB1 obligation rows a reconcile must leave as they are: the op, its item and its
    session (whole rows, as jsonb)."""
    return [e4.q(inst, "SELECT to_jsonb(t) FROM {s}." + table + " AS t WHERE " + col + " = %s",
                 (key,)) for table, col, key in (("m05_vb_operations", "op_id", op),
                                                 ("m05_vb_items", "item_id", item),
                                                 ("m05_vb_call_sessions", "session_id", sid))]


def test_vbc_w11_controlled_ops_run_as_controlled_role(pg: s.PgCluster, tmp_path: Path) -> None:
    """W11 (real 010 graph). Controlled mode: the service, RecoveryWorker and Sweepers use one
    StagedAdapter; `read_canonical` and `reconcile` through the composed ControlledGateways each
    run as `haloflow_vbc_controlled` (current_user recorded per op) and reach the function body:
    the read returns the op and its item; the reconcile returns exactly LINKED, its evidence row
    reads back with every submitted value, and the VB1 op, item and session rows are unchanged
    (R-R2); a malformed read is the body's own refusal, `GatewayError(P0001,
    VBC_COMMAND_MALFORMED)`. A failed controlled op closes its connection: no `/ctl` backend is
    left and the next runtime call (a vbc bind, which the controlled role may not execute)
    succeeds. (Green obligation, R-R2: a mutant recording a constant instead of the live
    `current_user` is killed.)"""
    inst = vbc_install(pg, tmp_path)
    e4.first_start(inst, VOICE_VBC)   # green amendment G-A1: seed after the runtime marker
    t0 = datetime.now(UTC)
    sid, stmt = vb1_session(inst, t0, "PENDING_STAFF", terminal=True)
    op, op_stmts = vb1_op(sid, t0, "UNRESOLVED", lease_until=None)
    item = str(uuid.uuid4())
    admin_tx(inst, [stmt, *op_stmts,
                    ("UPDATE {s}.m05_vb_call_sessions SET last_op_id = %s WHERE session_id = %s",
                     (op, sid)),
                    ("INSERT INTO {s}.m05_vb_items (item_id, clinic_id, session_id, reason,"
                     " discriminator, op_id, created_at) VALUES (%s,%s,%s,"
                     "'write_unconfirmed_ambiguous','',%s,%s)", (item, CLINIC, sid, op, t0))])
    env = vbc_env(inst, tmp_path, VBC_CONTROLLED_TEST="1")
    with running_app(env, ("--controlled-test",)) as (app, client):
        ext = app.state.vbc
        voice = app.state.lifecycle.voice
        assert ext.mode == "controlled"
        staged = ext.service.vb1.adapter
        assert type(staged).__name__ == "StagedAdapter"
        assert voice.recovery.adapter is staged and voice.sweepers.adapter is staged
        ctl = ext.service.control_gateways
        assert type(ctl).__name__ == "ControlledGateways"
        read = client.portal.call(ctl.call, "m05_vbc_read_canonical",
                                  {"clinic_id": CLINIC, "op_id": op, "now": now_iso()})
        assert read.get("state") == "UNRESOLVED" and read.get("item_id") == item, read
        assert ctl.roles == [CONTROLLED_ROLE]
        obligation = w11_obligation(inst, op, item, sid)
        probe_record = str(uuid.uuid4())
        linked = client.portal.call(ctl.call, "m05_vbc_reconcile", {
            "clinic_id": CLINIC, "op_id": op, "item_id": item,
            "appointment_ref": "APPT-W11-PROBE", "attr_digest": "0" * 64,
            "read_at": now_iso(), "probe_record_id": probe_record, "now": now_iso()})
        assert linked == {"outcome": "LINKED"}, linked                   # R-R2: the outcome
        assert ctl.roles == [CONTROLLED_ROLE, CONTROLLED_ROLE]
        assert e4.q(inst, "SELECT op_id::text, clinic_id, item_id::text, appointment_ref,"
                          " attr_digest, probe_record_id FROM {s}.m05_vbc_reconciliations") \
            == [(op, CLINIC, item, "APPT-W11-PROBE", "0" * 64, probe_record)]
        assert w11_obligation(inst, op, item, sid) == obligation         # VB1 rows untouched
        with pytest.raises(Exception) as caught:
            client.portal.call(ctl.call, "m05_vbc_read_canonical", {"clinic_id": CLINIC})
        assert (type(caught.value).__name__, getattr(caught.value, "sqlstate", None),
                getattr(caught.value, "message", None)) \
            == ("GatewayError", "P0001", "VBC_COMMAND_MALFORMED"), repr(caught.value)
        assert ctl.roles == [CONTROLLED_ROLE] * 3
        until(lambda: [n for n in named_backends(inst) if n.endswith("/ctl")] == [], 10,
              "no /ctl backend")
        ok = str(uuid.uuid4())
        assert client.portal.call(ext.gateways.call, "m05_vbc_bind",
                                  bind_command(inst, ok))["state"] == "BOUND"


class _RoleReset:
    """W11p fault: forwards to the real controlled connection, but right after the code's
    `SET LOCAL ROLE` it issues `RESET ROLE`, so the DATABASE then reports the login role as
    `current_user` while the code believes the controlled role is in effect."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    async def execute(self, query: Any, params: Any = None, **kw: Any) -> Any:
        cur = await self._conn.execute(query, params, **kw)
        text = query if isinstance(query, str) else query.as_string(self._conn)
        if text.startswith("SET LOCAL ROLE"):
            await self._conn.execute("RESET ROLE")
        return cur


def test_vbc_w11p_controlled_role_is_read_live(pg: s.PgCluster, tmp_path: Path,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """W11p (CP-R green, ADDITIVE provenance probe; R-R2 "live current_user"). With the
    database reverting the role inside the controlled transaction (fault `_RoleReset`), the
    recorded role is the LOGIN role the database reports, the op is refused (PermissionError)
    before its statement, no evidence row is written and no `/ctl` backend remains. Control in
    the same row, fault removed: the same port records the controlled role and reaches the body
    (a malformed read is the body's P0001 VBC_COMMAND_MALFORMED). A mutant that records a
    constant (or skips the live read) is killed at the first `roles` assertion."""
    inst = vbc_install(pg, tmp_path)
    env = vbc_env(inst, tmp_path, VBC_CONTROLLED_TEST="1")
    vb_admin = _m("haloflow.synthetic.vb_admin")
    real_connect = vb_admin.admin_op_connect
    with running_app(env, ("--controlled-test",)) as (app, client):
        ctl = app.state.vbc.service.control_gateways
        login_role = app.state.lifecycle.runtime.state["logins"]["migrator"]["role"]
        assert login_role != CONTROLLED_ROLE

        async def reset_connect(*a: Any, **k: Any) -> Any:
            return _RoleReset(await real_connect(*a, **k))

        monkeypatch.setattr(vb_admin, "admin_op_connect", reset_connect)
        with pytest.raises(Exception) as caught:
            client.portal.call(ctl.call, "m05_vbc_read_canonical", {"clinic_id": CLINIC})
        assert ctl.roles == [login_role], ctl.roles                       # the live value
        assert type(caught.value).__name__ == "PermissionError", repr(caught.value)
        assert e4.q(inst, "SELECT count(*) FROM {s}.m05_vbc_reconciliations") == [(0,)]
        until(lambda: [n for n in named_backends(inst) if n.endswith("/ctl")] == [], 10,
              "no /ctl backend")
        monkeypatch.setattr(vb_admin, "admin_op_connect", real_connect)
        with pytest.raises(Exception) as control:
            client.portal.call(ctl.call, "m05_vbc_read_canonical", {"clinic_id": CLINIC})
        assert (type(control.value).__name__, getattr(control.value, "sqlstate", None),
                getattr(control.value, "message", None)) \
            == ("GatewayError", "P0001", "VBC_COMMAND_MALFORMED"), repr(control.value)
        assert ctl.roles == [login_role, CONTROLLED_ROLE], ctl.roles


if __name__ == "__main__":
    _child_main()
