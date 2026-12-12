"""VB1 CP7b R3 takeover rows: TWO REAL PROCESSES L1 and L2 (voice lifecycles on one cluster).
SYNTHETIC ONLY. RED BY DESIGN until CP7b lands (vb_runtime / vb_fixtures absent at RED).

Design: claude_vb1-cp7b-design-v1r4-2026-12-11.md (ALIGNED, Codex 81e5e05f), section 2.1
(naming, K_V, per-book fence, guarantee (a)/(b), stale-positive residual, backend loss before
detection), 3.4 (involuntary loss), 4.3 (taint answers) and 8 "R3 takeover". Every production name
used is in the CP7b test API contract (plus the names under "## Added by helper C").

Harness. This module is ALSO the child script: `python -I <this file> <json>` runs one voice
lifecycle (profile "voice", application name `<app>`, so its backends are `<app>/v<L>...`) and
serves file-barrier commands (`<bar>/cmd/<k>.json` -> `<bar>/res/<k>.json`). The child keeps
serving commands after its lifecycle stopped (reads of its own simulator memory stay answerable
after RUNTIME_LEASE_LOST) until `<bar>/quit` exists; Life.stop() and the row teardown create it.
The child inserts the worktree source (`b2_support.SRC`, passed in the JSON) first on sys.path,
because `python -I` ignores PYTHONPATH (contract, lead decisions). The test-only seam
`vb_runtime.BOOK_PAUSE(point)` is installed in the child: every arrival writes
`<bar>/<point>#<n>.reached`; an armed arrival blocks until `<bar>/<point>#<n>.go`. The hook point
`b3.stop.lease` (hooks.FAULT, unchanged) holds a drain before its lease step. Races use the two
processes and these barriers only; no sleep is a synchronisation.

Rows -> design:
- test_cp7b_takeover_ordinary_busy_while_l1_lives ............ 8 "Ordinary" / 2.1 (a)
- test_cp7b_takeover_ordinary_busy_while_l1_drains_before_lease 8 "Ordinary" / 2.1 (a), 3.1 item 4
- test_cp7b_takeover_all_backend_loss_l1_generic_and_stops ... 8 "All-backend loss" / 2.1
  "Backend loss before detection" (stop within lease_check_s + FENCE_S, from the book's fence
  or the watcher's kv check); L2 starts and is not required to stop
- test_cp7b_takeover_l1_reconnect_between_l2_samples ......... 8 "L1 reconnection" / 2.1 (b)
- test_cp7b_takeover_inflight_kill_at_pause[after_b1|after_taint|after_fence]
  ............................................................. 8 "Multiple in-flight" / 2.1 (b),
  L2 books the SAME slots (adapter book -> OCCUPIED, no L2 write) and a different slot (booked),
  stale-positive residual (after_fence), accepted branches, immutable responses, no resend
- test_cp7b_takeover_kill_before_fence_reaches_server ........ 8 "Both sides" (negative side)
- test_cp7b_takeover_kill_after_positive_fence_residual ...... 8 "Both sides" (residual side)
- test_cp7b_takeover_l2_taint_after_l1_b1_commit_occupied ... 8 "Both sides" (L2 taint after B1)
- test_cp7b_takeover_l2_taint_before_l1_b1_commit_l2_writes . 8 "Both sides" (L2 taint before B1)

Mutants (design 8 "R3 takeover"):
- M1 fence check removed AND per-book taint made one-time (startup only): DECIDING via
  test_cp7b_takeover_l2_taint_after_l1_b1_commit_occupied. In that row L2 starts (startup taint
  read) BEFORE L1's B1 for X; under M1 neither lifespan re-reads the taint nor fences, so L2
  inserts X when released and L1 (pool reconnected, B1 committed, its watcher at 30 s) inserts
  X too -> the row's "L2 refuses" assertion and "no slot active in both simulators" fail (the
  model's double-write control trace, 9 R3b, is the same shape). Not claimed for the other rows:
  l2_taint_before_* also fails under M1, but possibly at its `after_taint` barrier (a mutant may
  drop that seam call with the read), and the inflight rows commit L1's B1 before L2's startup
  read, so L2 refuses and no double write is reachable there.
- M2 fence check removed ALONE: NON-DECIDING for the safety property. The per-book taint read
  is independently sufficient (write-then-read, 2.1 (b) argument 1): every L1 write is preceded
  by its committed B1 and a fresh read, and L1's killed `taint` session answers Unknown
  (GENERIC, no write), so no row can observe a double write. Recorded: the fence's own
  assertions in kill_before_fence_reaches_server (taint already read clean before the kill, so
  without the fence L1 writes) DO move under M2; that pins the fence's behaviour, not (b).
  all_backend_loss is unaffected (its stop may come from the watcher's kv check either way).
- M3 per-book taint removed ALONE (startup taint kept): NON-DECIDING. The fence plus the
  successor's taint is independently sufficient (2.1 (b) argument 2): a positive fence precedes
  L2's acquisition, and every L2 read follows it, so L2 refuses the slot. Recorded with reason.
- M4 the fence treating an ERROR as success: DECIDING via
  test_cp7b_takeover_kill_before_fence_reaches_server (the fence SELECT runs on a terminated
  `kv` backend, which gives an error, not a deadline; the mutant lets L1 write after the loss;
  the row asserts no L1 write and RUNTIME_LEASE_LOST). The fence treating a DEADLINE as success
  is not reachable here (a killed backend never yields a deadline); it is DECIDING via
  test_vb1_cp7b_lifecycle_postgres.py::test_cp7b_lc_f1_kv_poisoned_held_until_lease_step
  (BODY_HOLD delays the fence past FENCE_S).
- M5 the taint read reusing an older snapshot (stale retained read): DECIDING via
  test_cp7b_takeover_l2_taint_after_l1_b1_commit_occupied (L2's in-book read must see L1's
  INTENT committed after L2's startup read; a stale snapshot lets L2 insert while L1's op
  stands -> the row's "L2 refuses" assertion fails).
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import json
import os
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:      # `python -I` (child) does not add the script directory
    sys.path.insert(0, str(HERE))

import b2_support as s  # noqa: E402
import b3a_support as b3  # noqa: E402
import pytest  # noqa: E402

pytestmark = pytest.mark.postgres

CLINIC = "syn-voice-clinic"
NO_WRITE_KINDS = frozenset({"OP_CONFLICT", "OP_UNRESOLVED", "OP_REJECTED",
                            "PENDING_CONFIRMATION", "TEMPORARILY_UNAVAILABLE"})
ACCEPTED_KINDS = NO_WRITE_KINDS | {"OP_BOOKED"}
OP_STATES = ("INTENT", "WRITTEN", "UNKNOWN", "VERIFIED", "FAILED", "UNRESOLVED")


def _m(name: str) -> Any:
    return importlib.import_module(f"haloflow.synthetic.{name}")


# =============================================================================== child side

def _atomic(path: Path, value: Any) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, default=str))
    os.replace(tmp, path)


async def _child(cfg: dict[str, Any]) -> dict[str, Any]:
    import httpx
    import psycopg

    bar = Path(cfg["bar"])
    (bar / "cmd").mkdir(parents=True, exist_ok=True)
    (bar / "res").mkdir(parents=True, exist_ok=True)
    armed = set(cfg.get("pause", []))
    counts: dict[str, int] = {}
    vb_runtime = _m("vb_runtime")
    hooks = _m("hooks")

    async def book_pause(point: str) -> None:
        counts[point] = counts.get(point, 0) + 1
        tag = f"{point}#{counts[point]}"
        _atomic(bar / f"{tag}.reached", {"t": time.time(), "pid": os.getpid()})
        if tag in armed:
            deadline = time.time() + 120          # bounded: a mutant cannot strand the row
            while not (bar / f"{tag}.go").exists():
                if time.time() > deadline:
                    os._exit(98)
                await asyncio.sleep(0.02)
            _atomic(bar / f"{tag}.released", {"t": time.time()})

    vb_runtime.BOOK_PAUSE = book_pause
    hold = cfg.get("fault_pause", "")

    def fault(point: str, info: Any) -> None:
        if point == hold:
            _atomic(bar / f"{point}.reached", {"t": time.time()})
            deadline = time.time() + 120
            while not (bar / f"{point}.go").exists():
                if time.time() > deadline:
                    os._exit(98)
                time.sleep(0.02)   # blocks the loop on purpose: the drain is held mid-way

    hooks.FAULT = fault
    crash = cfg.get("crash_at", "")
    if crash:
        # test-side process death (os._exit(97)) placed on the REAL simulator: "write" = after
        # the in-memory insert returned SUCCESS, before B2; "readback" = at the first
        # read-back after B2 committed WRITTEN. Used by the taint rows (R1).
        sim_mod = importlib.import_module("haloflow.synthetic.vb_scheduler_sim")
        real_book = sim_mod.VbSchedulerSim.book
        real_get = sim_mod.VbSchedulerSim.get_appointment

        async def book(self: Any, *a: Any, **kw: Any) -> Any:
            raw = await real_book(self, *a, **kw)
            if crash == "write" and raw.kind.name == "SUCCESS":
                _atomic(bar / "crash.reached", {"t": time.time()})
                os._exit(97)
            return raw

        async def get_appointment(self: Any, *a: Any, **kw: Any) -> Any:
            if crash == "readback":
                _atomic(bar / "crash.reached", {"t": time.time()})
                os._exit(97)
            return await real_get(self, *a, **kw)

        sim_mod.VbSchedulerSim.book = book  # type: ignore[method-assign]
        sim_mod.VbSchedulerSim.get_appointment = get_appointment  # type: ignore[method-assign]
    lifecycle = _m("lifecycle")
    config = lifecycle.LifecycleConfig(lease_check_s=int(cfg.get("lease_check_s", 30)))
    fatal: list[Any] = []
    lc = lifecycle.SyntheticLifecycle(cfg["environ"], application_name=cfg["app"],
                                      profile="voice", config=config,
                                      fatal_exit=lambda *a: fatal.append(a))
    try:
        await lc.start()
    except Exception as e:  # noqa: BLE001 - reported to the parent row
        voice = getattr(lc, "voice", None)
        out = {"started": False, "type": type(e).__name__, "code": getattr(e, "code", None),
               "lifespan": getattr(voice, "lifespan", None), "state": lc.state}
        _atomic(bar / "start.json", out)
        return out
    voice = lc.voice
    state = json.loads((Path(cfg["environ"]["HALOFLOW_SYNTHETIC_STATE"]) / "state.json")
                       .read_text())
    with psycopg.connect(cfg["environ"]["HALOFLOW_SYNTHETIC_ADMIN_DSN"], autocommit=True) as a:
        line = a.execute(f'SELECT line_id FROM "{state["schema_key"]}".m05_vb_lines'
                         " WHERE clinic_id = %s", (CLINIC,)).fetchone()[0]  # type: ignore[index]
        bind_row = a.execute(f'SELECT practice_id, binding FROM "{state["schema_key"]}"'
                             ".m05_vb_clinic_bindings WHERE clinic_id = %s",
                             (CLINIC,)).fetchone()
    _atomic(bar / "start.json", {"started": True, "lifespan": voice.lifespan,
                                 "worker_id": voice.worker_id, "t": time.time()})
    fixtures = _m("vb_fixtures")
    prefix = _m("vb_wiring").PREFIX
    header = _m("vb_wiring").CALLED_LINE_HEADER
    book_fields = ("visit_type_id", "provider_id", "department_id", "location_id", "slot_ref",
                   "start_utc", "end_utc")
    headers = {"authorization": "Bearer " + str(voice.token), header: line}

    async def post(route: str, body: dict[str, Any]) -> dict[str, Any]:
        transport = httpx.ASGITransport(app=voice.ingress)
        async with httpx.AsyncClient(transport=transport, base_url="http://vb1.sim") as cl:
            r = await cl.post(f"{prefix}/{route}", json=body, headers=headers)
        try:
            data = r.json()
        except ValueError:
            data = None
        return {"status": r.status_code, "kind": data.get("kind") if isinstance(data, dict)
                else None, "body": data}

    async def offers(caller: str) -> dict[str, Any]:
        who = fixtures.sim_caller(caller)
        o = await post("session", {"provider_call_id": "sim-" + uuid.uuid4().hex})
        sid = str(o["body"]["session_id"])
        await post("lookup", {"session_id": sid, "phone": who.phone})
        await post("verify", {"session_id": sid, "dob": who.dob})
        av = await post("availability", {"session_id": sid, "visit_type_id": who.visit_type_id})
        got = av["body"].get("offers", []) if isinstance(av["body"], dict) else []
        return {"session_id": sid, "status": av["status"], "kind": av["kind"],
                "offers": [{k: x.get(k) for k in ("handle", *book_fields)} for x in got]}

    def sim_state() -> dict[str, Any]:
        sim = voice.sim
        return {"t": time.time(), "book_calls": int(sim.calls["book"]),
                "active": [{"ref": a.appointment_ref, "patient": a.patient_ref,
                            "key": [a.start_utc.isoformat(), a.department_id, a.provider_id]}
                           for a in sim.active_appointments(CLINIC)]}

    def binding() -> Any:
        c = importlib.import_module("haloflow.m05.vb_contract")
        practice, raw = bind_row  # type: ignore[misc]
        return c.ClinicBinding(
            CLINIC, practice,
            tuple(c.DepartmentBinding(d, tz) for d, tz in sorted(raw["departments"].items())),
            tuple(c.VisitBinding(v, vv) for v, vv in sorted(raw["visit_types"].items())))

    async def adapter_book(cmd: dict[str, Any]) -> dict[str, Any]:
        """The adapter-level book (same call as the taint rows): slot_ref + patient_ref."""
        b = binding()
        raw = await voice.adapter.book(b, cmd["slot_ref"], fixtures.PATIENTS[cmd["patient"]],
                                       b.visit(cmd["visit_type_id"]), uuid.uuid4().hex)
        return {"kind": raw.kind.name}

    async def run(cmd: dict[str, Any]) -> dict[str, Any]:
        op = cmd["op"]
        if op == "adapter_book":
            return await adapter_book(cmd)
        if op == "offers":
            return await offers(cmd["caller"])
        if op == "book":
            o = cmd["offer"]
            return await post("book", {"session_id": cmd["session_id"],
                                       "client_op_id": cmd.get("client_op_id")
                                       or str(uuid.uuid4()),
                                       "offer_handle": o["handle"],
                                       **{k: o[k] for k in book_fields}})
        if op == "sim":
            return sim_state()
        if op == "run_once":
            await voice.run_once(cmd["loop"])
            return {"ok": True}
        if op == "arm":
            voice.sim.arm(cmd["fault"])
            return {"ok": True}
        raise ValueError(op)

    async def serve(k: int, cmd: dict[str, Any]) -> None:
        try:
            out = await run(cmd)
        except Exception as e:  # noqa: BLE001 - reported to the parent row
            out = {"error": type(e).__name__}
        _atomic(bar / "res" / f"{k}.json", out)

    async def watch() -> dict[str, Any]:
        while lc.state == "RUNNING" and not (bar / "stop").exists():
            await asyncio.sleep(0.02)
        _atomic(bar / "stopping.json", {"t": time.time(), "stop_code": lc.stop_code,
                                        "state": lc.state})
        if lc.state == "RUNNING":
            lc.request_stop("TEST")
        r = await lc.wait_stopped()
        res = {"disposition": r.disposition, "code": r.code, "step": r.step, "reason": r.reason,
               "fatal": [list(map(str, f)) for f in fatal]}
        _atomic(bar / "result.json", res)
        return res

    watcher = asyncio.create_task(watch())
    tasks: list[asyncio.Task[None]] = []
    k = 1
    # Serve until `<bar>/quit`, NOT until the watcher ends: after RUNTIME_LEASE_LOST the row
    # still reads this lifespan's simulator memory and collects paused books' replies.
    while not (bar / "quit").exists():
        f = bar / "cmd" / f"{k}.json"
        if f.exists():
            tasks.append(asyncio.create_task(serve(k, json.loads(f.read_text()))))
            k += 1
            continue
        await asyncio.sleep(0.02)
    (bar / "stop").touch()                         # quit before stop (teardown): drain first
    res = await watcher
    for t in tasks:
        t.cancel()
    return res


def _child_main() -> None:
    cfg = json.loads(sys.argv[1])
    sys.path.insert(0, cfg["src"])                 # the worktree source, before any haloflow import
    try:
        out = asyncio.run(_child(cfg))
    except Exception as e:  # noqa: BLE001 - reported to the parent row
        out = {"started": False, "type": type(e).__name__, "code": getattr(e, "code", None),
               "msg": str(e)[:200] if isinstance(e, ImportError) else ""}
        _atomic(Path(cfg["bar"]) / "start.json", out)
    print("CP7BCHILD " + json.dumps(out, default=str), flush=True)


# =============================================================================== parent side

@pytest.fixture
def pg(tmp_path: Path) -> Iterator[s.PgCluster]:
    import shutil

    LIVES.clear()
    with s.cluster(tmp_path) as c:
        try:
            yield c
        finally:
            _quit_all()
    s.reap()
    shutil.rmtree(tmp_path / "pg", ignore_errors=True)


def _install(c: s.PgCluster, tmp_path: Path) -> b3.Install:
    st_dir = s.state_dir(tmp_path)
    r = _m("provision").init(s.environ_for(c, st_dir), attest_flag=True, profile="voice")
    assert r.phase == "ready", r
    return b3.Install(c, st_dir, tmp_path)


def _wait_file(proc: subprocess.Popen[str], f: Path, timeout: float = 120) -> dict[str, Any]:
    end = time.time() + timeout
    while time.time() < end:
        if f.exists():
            return dict(json.loads(f.read_text()))
        if proc.poll() is not None and not f.exists():
            out = proc.stdout.read() if proc.stdout else ""
            raise AssertionError(f"child exited before {f.name}: rc={proc.returncode}"
                                 f" {out[-1500:]}")
        time.sleep(0.02)
    raise AssertionError(f"{f.name} not reached")


@dataclass
class Life:
    proc: subprocess.Popen[str]
    bar: Path
    app: str
    k: int = 0
    info: dict[str, Any] = field(default_factory=dict)

    def start_info(self) -> dict[str, Any]:
        self.info = _wait_file(self.proc, self.bar / "start.json")
        return self.info

    @property
    def lifespan(self) -> str:
        return str(self.info["lifespan"])

    @property
    def names(self) -> str:
        return f"{self.app}/v{self.lifespan}"

    def send(self, op: str, **kw: Any) -> int:
        self.k += 1
        _atomic(self.bar / "cmd" / f"{self.k}.json", {"op": op, **kw})
        return self.k

    def res(self, k: int, timeout: float = 120) -> dict[str, Any]:
        return _wait_file(self.proc, self.bar / "res" / f"{k}.json", timeout)

    def do(self, op: str, **kw: Any) -> dict[str, Any]:
        return self.res(self.send(op, **kw))

    def reached(self, tag: str) -> dict[str, Any]:
        return _wait_file(self.proc, self.bar / f"{tag}.reached")

    def go(self, tag: str) -> None:
        (self.bar / f"{tag}.go").touch()

    def stopping(self, timeout: float = 60) -> dict[str, Any]:
        return _wait_file(self.proc, self.bar / "stopping.json", timeout)

    def is_stopping(self) -> bool:
        return (self.bar / "stopping.json").exists()

    def stop(self, timeout: float = 120) -> dict[str, Any]:
        (self.bar / "stop").touch()
        try:
            return _wait_file(self.proc, self.bar / "result.json", timeout)
        finally:
            self.quit()

    def quit(self) -> None:
        """End command service (the child otherwise serves after its lifecycle stopped)."""
        (self.bar / "quit").touch()


LIVES: list[Life] = []


def _quit_all(timeout: float = 30) -> None:
    """Row teardown: every child gets `quit` (and so `stop`); bounded wait, then s.reap()."""
    for life in LIVES:
        life.quit()
    end = time.time() + timeout
    for life in LIVES:
        with contextlib.suppress(subprocess.TimeoutExpired):   # s.reap() kills it
            life.proc.wait(max(0.1, end - time.time()))
    LIVES.clear()


def spawn(inst: b3.Install, name: str, *, pause: tuple[str, ...] = (), fault_pause: str = "",
          lease_check_s: int = 30, crash_at: str = "") -> Life:
    bar = inst.tmp / f"bar-{name}"
    (bar / "cmd").mkdir(parents=True)
    (bar / "res").mkdir(parents=True)
    payload = json.dumps({"bar": str(bar), "environ": inst.env, "app": name,
                          "src": str(s.SRC), "pause": list(pause), "fault_pause": fault_pause,
                          "lease_check_s": lease_check_s, "crash_at": crash_at})
    env = {"PATH": os.environ.get("PATH", ""), "LC_ALL": os.environ.get("LC_ALL") or "C"}
    proc = subprocess.Popen([sys.executable, "-I", str(Path(__file__).resolve()), payload],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    s.CHILDREN.append(proc)
    life = Life(proc, bar, name)
    LIVES.append(life)
    return life


def started(life: Life) -> Life:
    info = life.start_info()
    assert info.get("started") is True, info
    return life


def kill_all(inst: b3.Install, life: Life) -> int:
    """pg_terminate_backend on EVERY `<app>/v<L>%` backend; waits until none remains."""
    pat = life.names.replace("_", r"\_") + "%"
    with inst.c.connect("postgres") as a:
        n = len(a.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
                          " WHERE application_name LIKE %s", (pat,)).fetchall())
    for suffix in ("/kv", "/taint", "/lease", "/adm"):
        s.wait_for(lambda sfx=suffix: b3.backends(inst, life.names + sfx) == [], 30)
    return n


def kv_free(inst: b3.Install) -> bool:
    k_v = _m("vb_runtime").K_V_CLASS
    with inst.c.connect("postgres") as a:
        (oid,) = a.execute("SELECT oid FROM pg_database WHERE datname = %s",
                           (s.TARGET_DB,)).fetchone()  # type: ignore[misc]
        got = bool(a.execute("SELECT pg_try_advisory_lock(%s, %s)",
                             (k_v, int(oid))).fetchone()[0])  # type: ignore[index]
        if got:
            a.execute("SELECT pg_advisory_unlock(%s, %s)", (k_v, int(oid)))
        return got


def ops(inst: b3.Install, worker: str | None = None) -> list[tuple[Any, ...]]:
    """[(op_id, state, origin_worker, appointment_ref, response_json, slot_ref)]."""
    q = (f"SELECT op_id::text, state, origin_worker, appointment_ref, response_json,"
         f" (canonical::jsonb ->> 10) FROM {inst.schema}.m05_vb_operations"
         f" WHERE clinic_id = %s" + (" AND origin_worker = %s" if worker else "")
         + " ORDER BY created_at, op_id")
    return inst.admin(q, (CLINIC, worker) if worker else (CLINIC,))


def integrations(inst: b3.Install) -> list[tuple[Any, ...]]:
    return inst.admin(f"SELECT credential_id::text, valid_from, valid_until"
                      f" FROM {inst.schema}.m05_vb_integrations ORDER BY created_at")


def keys(sim: dict[str, Any]) -> set[tuple[str, ...]]:
    return {tuple(a["key"]) for a in sim["active"]}


def offer_key(o: dict[str, Any]) -> tuple[str, ...]:
    from datetime import datetime

    start = datetime.fromisoformat(str(o["start_utc"]).replace("Z", "+00:00"))
    return (start.isoformat(), str(o["department_id"]), str(o["provider_id"]))


def assert_no_double(l1: Life, l2: Life) -> tuple[dict[str, Any], dict[str, Any]]:
    a, b = l1.do("sim"), l2.do("sim")
    assert not keys(a) & keys(b), ("slot active in both simulators", keys(a) & keys(b))
    return a, b


def terminal_responses(inst: b3.Install, worker: str) -> dict[str, str]:
    return {r[0]: r[4] for r in ops(inst, worker) if r[4] is not None}


# =============================================================================== rows

def test_cp7b_takeover_ordinary_busy_while_l1_lives(pg: s.PgCluster, tmp_path: Path) -> None:
    """8 Ordinary: a second start while L1 lives -> VOICE_RUNTIME_BUSY, no write."""
    inst = _install(pg, tmp_path)
    l1 = started(spawn(inst, "tk-a1"))
    before_int, before_ops = integrations(inst), ops(inst)
    l2 = spawn(inst, "tk-a2")
    out = l2.start_info()
    assert out.get("started") is False and out.get("code") == "VOICE_RUNTIME_BUSY", out
    assert integrations(inst) == before_int          # no credential row, no retirement
    assert ops(inst) == before_ops
    assert not kv_free(inst)                         # L1 still holds K_V
    assert not l1.is_stopping()
    assert l1.stop()["disposition"] == "drained"


def test_cp7b_takeover_ordinary_busy_while_l1_drains_before_lease(
        pg: s.PgCluster, tmp_path: Path) -> None:
    """8 Ordinary: L1 draining, held before its lease step -> VOICE_RUNTIME_BUSY, no write;
    after L1's lease step a start succeeds (control: the refusal was K_V)."""
    inst = _install(pg, tmp_path)
    l1 = started(spawn(inst, "tk-b1", fault_pause="b3.stop.lease"))
    (l1.bar / "stop").touch()
    l1.reached("b3.stop.lease")
    before_int = integrations(inst)
    l2 = spawn(inst, "tk-b2")
    out = l2.start_info()
    assert out.get("started") is False and out.get("code") == "VOICE_RUNTIME_BUSY", out
    assert integrations(inst) == before_int
    assert not kv_free(inst)
    l1.go("b3.stop.lease")
    assert _wait_file(l1.proc, l1.bar / "result.json")["disposition"] == "drained"
    s.wait_for(lambda: kv_free(inst), 30)
    l3 = started(spawn(inst, "tk-b3"))
    assert l3.stop()["disposition"] == "drained"


def test_cp7b_takeover_all_backend_loss_l1_generic_and_stops(
        pg: s.PgCluster, tmp_path: Path) -> None:
    """8 All-backend loss of a live L1: L1's next book reaches no simulator write (its B1 may
    commit over a reconnected pool connection, but the per-book taint re-read on the terminated
    `taint` session answers Unknown -> GENERIC before any fence, design 2.1), and L1 stops
    RUNTIME_LEASE_LOST within lease_check_s + FENCE_S (+ slack) of the kill: detection is L1's
    next failing check, the book's fence or the watcher's kv check (2.1 "Backend loss before
    detection"); which one is not asserted. L2 starts, books, and is not required to stop."""
    lease_check_s, slack = 1, 2.0
    inst = _install(pg, tmp_path)
    fence_s = float(_m("vb_admin").FENCE_S)
    l1 = started(spawn(inst, "tk-c1", lease_check_s=lease_check_s))
    worker = l1.info["worker_id"]
    o1, o2 = l1.do("offers", caller="P1"), l1.do("offers", caller="P2")
    assert o1["offers"] and o2["offers"], (o1, o2)
    sim0 = l1.do("sim")
    t_kill = time.time()                               # before the first termination
    assert kill_all(inst, l1) >= 1
    r = l1.do("book", session_id=o1["session_id"], offer=o1["offers"][0])
    if not ops(inst, worker) and not l1.is_stopping():  # B1 never committed on a dead pooled conn
        r = l1.do("book", session_id=o2["session_id"], offer=o2["offers"][1])
    l1_ops = ops(inst, worker)
    if l1_ops:                                         # a post-loss book reached B1
        assert r["kind"] in NO_WRITE_KINDS, r
        assert all(op[1] not in ("WRITTEN", "VERIFIED") for op in l1_ops), l1_ops
    else:                                              # the watcher stopped L1 first
        assert l1.is_stopping(), ("no post-loss B1 and no stop", r)
        assert r.get("kind") != "OP_BOOKED", r
    sim1 = l1.do("sim")                                # served after the stop (child quit file)
    assert keys(sim1) == keys(sim0)                    # no simulator write
    st = l1.stopping(timeout=lease_check_s + fence_s + slack + 10)
    assert st["stop_code"] == "RUNTIME_LEASE_LOST", st
    assert st["t"] - t_kill <= lease_check_s + fence_s + slack, (st, t_kill)
    s.wait_for(lambda: kv_free(inst), 30)
    l2 = started(spawn(inst, "tk-c2", lease_check_s=lease_check_s))
    o = l2.do("offers", caller="P2")
    rb = l2.do("book", session_id=o["session_id"], offer=o["offers"][0])
    assert rb["kind"] == "OP_BOOKED", rb
    assert not l2.is_stopping()
    assert l2.stop()["disposition"] == "drained"


def test_cp7b_takeover_l1_reconnect_between_l2_samples(pg: s.PgCluster, tmp_path: Path) -> None:
    """8 L1 reconnection: after the loss and L2's acquisition, L1's pool reconnects and commits
    B1 for slot X -> no L1 simulator write; L2's taint covers X (never offered, no L2 write)."""
    inst = _install(pg, tmp_path)
    l1 = started(spawn(inst, "tk-d1", pause=("after_b1#1",)))
    o1 = l1.do("offers", caller="P1")
    x = o1["offers"][0]
    kill_all(inst, l1)
    s.wait_for(lambda: kv_free(inst), 30)
    l2 = started(spawn(inst, "tk-d2"))
    k = l1.send("book", session_id=o1["session_id"], offer=x)
    l1.reached("after_b1#1")                           # L1's B1 committed over a new connection
    l1_ops = ops(inst, l1.info["worker_id"])
    assert [op[1] for op in l1_ops] == ["INTENT"] and l1_ops[0][5] == x["slot_ref"], l1_ops
    l1.go("after_b1#1")
    r = l1.res(k)
    assert r["kind"] in NO_WRITE_KINDS, r
    assert offer_key(x) not in keys(l1.do("sim"))
    o2 = l2.do("offers", caller="P2")
    assert x["slot_ref"] not in {o["slot_ref"] for o in o2["offers"]}
    assert offer_key(x) not in keys(l2.do("sim"))
    assert_no_double(l1, l2)
    l2.stop()


@pytest.mark.parametrize("point", ["after_b1", "after_taint", "after_fence"])
def test_cp7b_takeover_inflight_kill_at_pause(pg: s.PgCluster, tmp_path: Path,
                                              point: str) -> None:
    """8 Multiple in-flight: two L1 books paused at `point`, all L1 backends killed, L2 starts
    and books the SAME slots (never offered; the adapter-level book on each paused slot answers
    OCCUPIED with no L2 simulator write) and a different slot (booked). No slot is active in
    both simulators; after_fence shows the stale-positive residual (L1's simulator holds neither
    paused slot after L2's acquisition and its refusals, and holds both once released: the
    insert follows the acquisition, and L2 refused those slots); every L1 op resolves through
    accepted branches, terminal responses stay immutable, and nothing is resent."""
    inst = _install(pg, tmp_path)
    l1 = started(spawn(inst, f"tk-e1{point[6]}", pause=(f"{point}#1", f"{point}#2")))
    oa, ob = l1.do("offers", caller="P1"), l1.do("offers", caller="P2")
    a = oa["offers"][0]
    b = next(o for o in ob["offers"] if o["slot_ref"] != a["slot_ref"])
    ka = l1.send("book", session_id=oa["session_id"], offer=a)
    l1.reached(f"{point}#1")
    kb = l1.send("book", session_id=ob["session_id"], offer=b)
    l1.reached(f"{point}#2")
    kill_all(inst, l1)
    s.wait_for(lambda: kv_free(inst), 30)
    l2 = started(spawn(inst, f"tk-e2{point[6]}"))
    o2 = l2.do("offers", caller="P2")
    offered = {o["slot_ref"] for o in o2["offers"]}
    assert a["slot_ref"] not in offered and b["slot_ref"] not in offered, offered
    s2_before = l2.do("sim")
    for x in (a, b):                                   # L2 books L1's paused slots directly
        rx = l2.do("adapter_book", slot_ref=x["slot_ref"], visit_type_id=x["visit_type_id"],
                   patient="P2")
        assert rx.get("kind") == "OCCUPIED", (x["slot_ref"], rx)
    assert keys(l2.do("sim")) == keys(s2_before)       # no L2 simulator write
    d = o2["offers"][0]
    rd = l2.do("book", session_id=o2["session_id"], offer=d)
    assert rd["kind"] == "OP_BOOKED", rd
    l2_calls = int(l2.do("sim")["book_calls"])
    s1_before = l1.do("sim")                           # after L2's acquisition, books paused
    assert not {offer_key(a), offer_key(b)} & keys(s1_before), s1_before
    l1.go(f"{point}#1")
    l1.go(f"{point}#2")
    ra, rb = l1.res(ka), l1.res(kb)
    assert ra["kind"] in ACCEPTED_KINDS and rb["kind"] in ACCEPTED_KINDS, (ra, rb)
    s1, s2 = assert_no_double(l1, l2)
    if point == "after_fence":                        # the stated residual, no double write
        assert {offer_key(a), offer_key(b)} <= keys(s1), s1   # inserted after L2's acquisition
    else:
        assert not {offer_key(a), offer_key(b)} & keys(s1), s1
    assert offer_key(d) in keys(s2) and not {offer_key(a), offer_key(b)} & keys(s2)
    worker = l1.info["worker_id"]
    l1_ops = ops(inst, worker)
    assert len(l1_ops) == 2 and all(op[1] in OP_STATES for op in l1_ops), l1_ops
    refs = {x["ref"] for x in s1["active"]}
    for op in l1_ops:
        if op[1] in ("WRITTEN", "VERIFIED"):
            assert op[3] in refs, op                   # never a fabricated reference
    assert s1["book_calls"] <= len(l1_ops)            # no resend
    frozen = terminal_responses(inst, worker)
    l2.do("run_once", loop="recover")
    l2.do("run_once", loop="late")
    after = terminal_responses(inst, worker)
    assert all(after[k] == v for k, v in frozen.items()), "a stored response changed"
    assert l2.do("sim")["book_calls"] == l2_calls      # R never books (no resend by L2)
    assert_no_double(l1, l2)
    l2.stop()


def test_cp7b_takeover_kill_before_fence_reaches_server(pg: s.PgCluster, tmp_path: Path) -> None:
    """8 Both sides, negative: the kill lands after L1's taint read and before its fence SELECT
    reaches the server -> fence negative, GENERIC, no write, RUNTIME_LEASE_LOST."""
    inst = _install(pg, tmp_path)
    l1 = started(spawn(inst, "tk-f1", pause=("after_taint#1",), lease_check_s=30))
    o = l1.do("offers", caller="P1")
    x = o["offers"][0]
    k = l1.send("book", session_id=o["session_id"], offer=x)
    l1.reached("after_taint#1")
    t_kill = time.time()
    kill_all(inst, l1)
    l1.go("after_taint#1")
    r = l1.res(k)
    assert r["kind"] in NO_WRITE_KINDS, r
    assert offer_key(x) not in keys(l1.do("sim"))
    (op,) = ops(inst, l1.info["worker_id"])
    assert op[1] not in ("WRITTEN", "VERIFIED"), op
    st = l1.stopping(timeout=20)
    assert st["stop_code"] == "RUNTIME_LEASE_LOST" and st["t"] - t_kill < 20, st


def test_cp7b_takeover_kill_after_positive_fence_residual(pg: s.PgCluster, tmp_path: Path) -> None:
    """8 Both sides, residual: the positive fence result is delivered, then every L1 backend is
    killed and L2 acquires; L1 then inserts (allowed), L2 never offers that slot and never writes
    it; L1's op resolves through an accepted branch."""
    inst = _install(pg, tmp_path)
    l1 = started(spawn(inst, "tk-g1", pause=("after_fence#1",)))
    o = l1.do("offers", caller="P1")
    x = o["offers"][0]
    k = l1.send("book", session_id=o["session_id"], offer=x)
    l1.reached("after_fence#1")
    kill_all(inst, l1)
    s.wait_for(lambda: kv_free(inst), 30)
    l2 = started(spawn(inst, "tk-g2"))
    assert x["slot_ref"] not in {q["slot_ref"] for q in l2.do("offers", caller="P2")["offers"]}
    assert offer_key(x) not in keys(l1.do("sim"))      # after L2's acquisition, not yet inserted
    l1.go("after_fence#1")
    r = l1.res(k)
    assert r["kind"] in ACCEPTED_KINDS, r
    s1 = l1.do("sim")
    assert offer_key(x) in keys(s1)                    # the insert followed L2's acquisition
    (op,) = ops(inst, l1.info["worker_id"])
    assert op[1] in OP_STATES and op[1] != "FAILED", op
    assert_no_double(l1, l2)
    l2.stop()


def _l2_with_offer_on_l1_slot(inst: b3.Install, tag: str,
                              l2_pause: str) -> tuple[Life, Life, dict[str, Any], dict[str, Any],
                                                      dict[str, Any]]:
    """L1 holds an offer for X; all L1 backends die; L2 starts (no L1 op yet, so X is offered to
    L2 too). Returns (l1, l2, l1 offers, l2 offers, X as offered to L2)."""
    l1 = started(spawn(inst, f"tk-{tag}1", pause=("after_b1#1",)))
    o1 = l1.do("offers", caller="P1")
    kill_all(inst, l1)
    s.wait_for(lambda: kv_free(inst), 30)
    l2 = started(spawn(inst, f"tk-{tag}2", pause=(l2_pause,)))
    o2 = l2.do("offers", caller="P2")
    x2 = next(q for q in o2["offers"] if q["slot_ref"] == o1["offers"][0]["slot_ref"])
    return l1, l2, o1, o2, x2


def test_cp7b_takeover_l2_taint_after_l1_b1_commit_occupied(
        pg: s.PgCluster, tmp_path: Path) -> None:
    """8 Both sides: L2's in-book taint read AFTER L1's B1 commit sees L1's INTENT -> L2
    OCCUPIED (no write); L1 (dead taint session or L2's intent) does not write either."""
    inst = _install(pg, tmp_path)
    l1, l2, o1, o2, x2 = _l2_with_offer_on_l1_slot(inst, "h", "after_b1#1")
    k2 = l2.send("book", session_id=o2["session_id"], offer=x2)
    l2.reached("after_b1#1")                           # L2's B1 committed, taint not yet read
    k1 = l1.send("book", session_id=o1["session_id"], offer=o1["offers"][0])
    l1.reached("after_b1#1")                           # L1's B1 committed after L2's
    l2.go("after_b1#1")
    r2 = l2.res(k2)
    assert r2["kind"] in NO_WRITE_KINDS, r2
    assert offer_key(x2) not in keys(l2.do("sim"))
    l1.go("after_b1#1")
    r1 = l1.res(k1)
    assert r1["kind"] in NO_WRITE_KINDS, r1
    assert offer_key(x2) not in keys(l1.do("sim"))
    assert_no_double(l1, l2)
    l2.stop()


def test_cp7b_takeover_l2_taint_before_l1_b1_commit_l2_writes(
        pg: s.PgCluster, tmp_path: Path) -> None:
    """8 Both sides: L2's in-book taint read BEFORE L1's B1 commit is clean -> L2 writes X; L1
    then commits B1 and must not write X (control for the after-commit row)."""
    inst = _install(pg, tmp_path)
    l1, l2, o1, o2, x2 = _l2_with_offer_on_l1_slot(inst, "i", "after_taint#1")
    k2 = l2.send("book", session_id=o2["session_id"], offer=x2)
    l2.reached("after_taint#1")
    k1 = l1.send("book", session_id=o1["session_id"], offer=o1["offers"][0])
    l1.reached("after_b1#1")
    l2.go("after_taint#1")
    r2 = l2.res(k2)
    assert r2["kind"] == "OP_BOOKED", r2
    assert offer_key(x2) in keys(l2.do("sim"))
    l1.go("after_b1#1")
    r1 = l1.res(k1)
    assert r1["kind"] in NO_WRITE_KINDS, r1
    assert offer_key(x2) not in keys(l1.do("sim"))
    assert_no_double(l1, l2)
    l2.stop()


if __name__ == "__main__":
    _child_main()
