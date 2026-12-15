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
- test_cp7b_takeover_old_token_new_request_refused_after_rotation  2.1 rotation (R1 independent)
- test_cp7b_takeover_inflight_kill_at_pause[after_b1|after_taint|after_fence]
  ............................................................. 8 "Multiple in-flight" / 2.1 (b),
  L2 books the SAME slots (adapter book -> OCCUPIED, no L2 write) and a different slot (booked),
  stale-positive residual (after_fence), accepted branches settled by L2's R + late after a
  labelled lease-age FIXTURE, immutable responses/outcomes, no resend
- test_cp7b_takeover_kill_before_fence_reaches_server ........ 8 "Both sides" (negative side)
- test_cp7b_takeover_kill_after_positive_fence_residual ...... 8 "Both sides" (residual side)
- test_cp7b_takeover_l2_taint_after_l1_b1_commit_occupied ... 8 "Both sides" (L2 taint after B1)
- test_cp7b_takeover_l2_taint_before_l1_b1_commit_l2_writes . 8 "Both sides" (L2 taint before B1)

Post-takeover B1 ordering (R1). L2's rotation ends L1's credential, so a NEW L1 request after it
is refused at `_lookup` (own row). The reconnect and both l2_taint rows therefore admit L1's book
BEFORE L2 exists and hold it inside its B1 transaction with the contract seam
`vb_runtime.GATEWAY_COMMIT_PAUSE("m05_vb_book_intent")` (both authentication points passed, COMMIT
not sent). Only L1's named retained backends are terminated (`/kv`; plus `/taint`, `/lease` in the
reconnect row); the pool backend `<app>/v<L1>` that is 'idle in transaction' is asserted alive.
L2 then starts (rotation; its initial taint read cannot see the uncommitted INTENT) and the rows
release the commit at the stated barrier, proving the order server-side (op visibility) first.

Mutants (design 8 "R3 takeover"):
- M1 fence check removed AND per-book taint made one-time (startup only): DECIDING via
  test_cp7b_takeover_l2_taint_after_l1_b1_commit_occupied. There L1's B1 for X is admitted before
  L2 exists and commits after L2's B1 (L2 paused at after_b1), both startup taint reads missing it.
  Under M1 neither lifespan re-reads the taint nor fences: L2 inserts X when released, and L1
  (B1 committed, watcher at 30 s) inserts X too -> "L2 refuses", "L1 refuses" and "no slot active
  in both simulators" fail (the model's double-write trace, 9 R3b). Not claimed elsewhere:
  l2_taint_before_* may fail at its `after_taint` barrier (a mutant may drop that seam call with
  the read); the reconnect row's L1 has no taint session and a dead kv either way; the inflight
  rows commit L1's B1 before L2's startup read, so L2 refuses there.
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
  test_cp7b_takeover_l2_taint_after_l1_b1_commit_occupied (L2's in-book read follows L1's B1
  COMMIT, which follows L2's startup read and L2's own B1, order asserted at the barriers; a
  stale snapshot lets L2 insert while L1's op stands -> the row's "L2 refuses" assertion fails;
  L1 is still refused by its negative fence, so the failure is L2's write alone).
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
    commit_armed = set(cfg.get("commit_pause", []))
    commit_counts: dict[str, int] = {}

    async def commit_pause(fn: str) -> None:
        """Contract seam GATEWAY_COMMIT_PAUSE(fn): inside the guarded gateway transaction, after
        `fn` returned and BEFORE its COMMIT. Files `commit-<fn>#<n>.reached|.go|.released`."""
        commit_counts[fn] = commit_counts.get(fn, 0) + 1
        tag = f"commit-{fn}#{commit_counts[fn]}"
        if tag in commit_armed:
            _atomic(bar / f"{tag}.reached", {"t": time.time(), "pid": os.getpid()})
            deadline = time.time() + 120
            while not (bar / f"{tag}.go").exists():
                if time.time() > deadline:
                    os._exit(98)
                await asyncio.sleep(0.02)
            _atomic(bar / f"{tag}.released", {"t": time.time()})   # just before COMMIT

    vb_runtime.GATEWAY_COMMIT_PAUSE = commit_pause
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

    def halt(self, timeout: float = 120) -> dict[str, Any]:
        """Stop the lifecycle but keep command service (its simulator memory stays readable)."""
        (self.bar / "stop").touch()
        return _wait_file(self.proc, self.bar / "result.json", timeout)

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
          lease_check_s: int = 30, crash_at: str = "",
          commit_pause: tuple[str, ...] = ()) -> Life:
    bar = inst.tmp / f"bar-{name}"
    (bar / "cmd").mkdir(parents=True)
    (bar / "res").mkdir(parents=True)
    payload = json.dumps({"bar": str(bar), "environ": inst.env, "app": name,
                          "src": str(s.SRC), "pause": list(pause), "fault_pause": fault_pause,
                          "commit_pause": list(commit_pause),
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


B1_FN = "m05_vb_book_intent"
B1_HELD = f"commit-{B1_FN}#1"


def kill_named(inst: b3.Install, life: Life, suffixes: tuple[str, ...]) -> None:
    """pg_terminate_backend on the EXACT names `<app>/v<L><sfx>` only (never the pool `<app>/v<L>`
    backend holding the paused B1 transaction); waits until none of them remains."""
    names = [life.names + sfx for sfx in suffixes]
    with inst.c.connect("postgres") as a:
        a.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
                  " WHERE application_name = ANY(%s)", (names,))
    for n in names:
        s.wait_for(lambda n=n: b3.backends(inst, n) == [], 30)


def b1_holder(inst: b3.Install, life: Life) -> list[int]:
    """Pool backends of L1 (`<app>/v<L>` exactly) sitting 'idle in transaction': the B1 held at
    GATEWAY_COMMIT_PAUSE (the gateway function returned; COMMIT not yet sent)."""
    with inst.c.connect("postgres") as a:
        return [int(r[0]) for r in a.execute(
            "SELECT pid FROM pg_stat_activity WHERE datname = %s"
            " AND application_name LIKE 'haloflow:%%' AND state = 'idle in transaction'"
            " AND query LIKE %s ORDER BY pid", (s.TARGET_DB, f"%{B1_FN}%")).fetchall()]


def _l1_b1_held(inst: b3.Install, tag: str, kill: tuple[str, ...],
                l2_pause: tuple[str, ...] = ()) -> tuple[Life, Life, dict[str, Any],
                                                         dict[str, Any], int]:
    """L1 books X with its ORIGINAL credential: both authentication points (_lookup, B1) pass and
    B1 is held inside its transaction at GATEWAY_COMMIT_PAUSE (uncommitted). Then only `kill`
    backends die (not the B1 holder), K_V frees and L2 starts (rotation ends L1's credential; L2's
    initial taint read cannot see the uncommitted INTENT). Returns (l1, l2, l1 offers, X, k1)."""
    l1 = started(spawn(inst, f"tk-{tag}1", commit_pause=(B1_HELD,)))
    w1 = l1.info["worker_id"]
    o1 = l1.do("offers", caller="P1")
    assert o1["offers"], o1
    x = o1["offers"][0]
    k1 = l1.send("book", session_id=o1["session_id"], offer=x)
    l1.reached(B1_HELD)
    assert ops(inst, w1) == []                         # B1 not committed: invisible to others
    holder = b1_holder(inst, l1)
    assert len(holder) == 1, holder
    kill_named(inst, l1, kill)
    assert b1_holder(inst, l1) == holder               # the B1 transaction survived the kills
    s.wait_for(lambda: kv_free(inst), 30)
    before = integrations(inst)
    l2 = started(spawn(inst, f"tk-{tag}2", pause=l2_pause))
    after = integrations(inst)
    assert len(after) == len(before) + 1, (before, after)     # L2 rotated
    old = {r[0]: r for r in after}[before[-1][0]]
    assert old[2] is not None, old                     # L1's credential has an end
    assert ops(inst, w1) == [] and b1_holder(inst, l1) == holder   # still held, uncommitted
    return l1, l2, o1, x, k1


def wait_l1_commit(inst: b3.Install, l1: Life, x: dict[str, Any]) -> tuple[Any, ...]:
    """Release the held B1 and wait until its INTENT is visible (committed) server-side."""
    w1 = l1.info["worker_id"]
    l1.go(B1_HELD)
    s.wait_for(lambda: len(ops(inst, w1)) == 1, 30)
    (op,) = ops(inst, w1)
    assert op[5] == x["slot_ref"], op
    return op


# ----------------------------------------------------------------- settlement (R6) helpers

def op_rows(inst: b3.Install, worker: str) -> list[dict[str, Any]]:
    cols = ("op_id", "session_id", "state", "appointment_ref", "response_json", "lease_owner")
    rows = inst.admin(f"SELECT op_id::text, session_id::text, state, appointment_ref,"
                      f" response_json, lease_owner FROM {inst.schema}.m05_vb_operations"
                      f" WHERE clinic_id = %s AND origin_worker = %s ORDER BY created_at, op_id",
                      (CLINIC, worker))
    return [dict(zip(cols, r, strict=True)) for r in rows]


def session_of(inst: b3.Install, sid: str) -> dict[str, Any]:
    cols = ("status", "active_op_id", "last_op_id", "outcome_mode", "finalized_at")
    (r,) = inst.admin(f"SELECT status, active_op_id::text, last_op_id::text, outcome_mode,"
                      f" finalized_at FROM {inst.schema}.m05_vb_call_sessions"
                      f" WHERE session_id = %s", (sid,))
    return dict(zip(cols, r, strict=True))


#: one COMPLETE item payload: (reason, discriminator, op_id, appointment_ref, may_land_late,
#: callback_text) - every staff-facing field the committed gateways write (vb_units.py items)
Item = tuple[str, str, Any, Any, bool, Any]


def items_of(inst: b3.Install, sid: str) -> set[Item]:
    return {(str(r[0]), str(r[1]), r[2], r[3], bool(r[4]), r[5]) for r in inst.admin(
        f"SELECT reason, discriminator, op_id::text, appointment_ref, may_land_late,"
        f" callback_text FROM {inst.schema}.m05_vb_items WHERE session_id = %s", (sid,))}


def binding_callback(inst: b3.Install) -> Any:
    (r,) = inst.admin(f"SELECT callback_text FROM {inst.schema}.m05_vb_clinic_bindings"
                      f" WHERE clinic_id = %s", (CLINIC,))
    return r[0]


def obs_of(inst: b3.Install, op_id: str) -> list[tuple[Any, ...]]:
    return inst.admin(f"SELECT kind, appointment_ref, status, disposition"
                      f" FROM {inst.schema}.m05_vb_late_observations WHERE op_id = %s"
                      f" ORDER BY obs_id", (op_id,))


def settle_snapshot(inst: b3.Install, worker: str) -> dict[str, Any]:
    """Whole rows a later transition must not change: L1's ops, their sessions, items, LOs."""
    out: dict[str, Any] = {}
    for op in op_rows(inst, worker):
        sid = op["session_id"]
        out[op["op_id"]] = {
            "op": inst.admin(f"SELECT to_jsonb(o)::text FROM {inst.schema}.m05_vb_operations o"
                             f" WHERE op_id = %s", (op["op_id"],)),
            "session": inst.admin(f"SELECT to_jsonb(s)::text FROM"
                                  f" {inst.schema}.m05_vb_call_sessions s WHERE session_id = %s",
                                  (sid,)),
            "items": sorted(map(str, items_of(inst, sid))), "obs": obs_of(inst, op["op_id"])}
    return out


def lease_age_fixture(inst: b3.Install, worker: str) -> None:
    """FIXTURE (labelled, R6): age every non-terminal lease of `worker`'s ops and every PENDING
    late observation of them into the past, so the successor's R and late loops are ELIGIBLE now
    (instead of waiting 30 s plus backoff). Applied only after L1 is stopped (quiescent)."""
    inst.admin(f"UPDATE {inst.schema}.m05_vb_operations SET lease_until = now() - interval"
               f" '1 day' WHERE origin_worker = %s AND state IN ('INTENT', 'UNKNOWN', 'WRITTEN')",
               (worker,))
    inst.admin(f"UPDATE {inst.schema}.m05_vb_late_observations AS b SET lease_until = now()"
               f" - interval '1 day' FROM {inst.schema}.m05_vb_operations AS o"
               f" WHERE b.op_id = o.op_id AND o.origin_worker = %s AND b.status = 'PENDING'",
               (worker,))


def run_ok(life: Life, loop: str) -> None:
    r = life.do("run_once", loop=loop)
    assert r == {"ok": True}, (loop, r)                # the child returns {"error": ...} on raise


SETTLE_S = 30.0


def await_settled(inst: b3.Install, worker: str) -> None:
    """Delta-2 D1: after the lease-age FIXTURE, L2's own `recover` loop (2 s cadence) and `late`
    loop may claim an L1 op or observation concurrently with the rows' explicit run_once
    commands; run_once then finds nothing and returns while the loop is still resolving. Wait
    (bounded; the claimant runs in the L2 PROCESS, so a blocking poll does not starve it) until
    every op of `worker` is terminal and none of its observations is PENDING, then assert as
    before. SETTLE_S is a test allowance, not a runtime SLA; noncompletion fails."""
    def settled() -> bool:
        ops_open = inst.admin(
            f"SELECT count(*) FROM {inst.schema}.m05_vb_operations WHERE origin_worker = %s"
            " AND state NOT IN ('VERIFIED', 'FAILED', 'UNRESOLVED')", (worker,))[0][0]
        obs_open = inst.admin(
            f"SELECT count(*) FROM {inst.schema}.m05_vb_late_observations AS b"
            f" JOIN {inst.schema}.m05_vb_operations AS o ON o.op_id = b.op_id"
            " WHERE o.origin_worker = %s AND b.status = 'PENDING'", (worker,))[0][0]
        return int(ops_open) == 0 and int(obs_open) == 0

    try:
        s.wait_for(settled, SETTLE_S)
    except AssertionError:
        raise AssertionError(
            f"L1 ops/observations of {worker} not settled within {SETTLE_S} s") from None


def lo_expect(state: str, op_ref: Any, op_id: str, kind: str,
              obs_ref: Any) -> tuple[str, tuple[str, str] | None]:
    """test_vb1_late_postgres.py::LO_ROWS (LO1-LO7) -> (disposition, item)."""
    if kind == "UNKNOWN":
        return "NO_INFO", None
    if kind in ("CONFLICT", "REJECTED"):
        return ("DIVERGENT", ("late_result_contradiction", op_id)) if state == "VERIFIED" \
            else ("NO_EFFECT", None)
    assert kind == "BOOKED", kind
    if obs_ref == op_ref and state == "VERIFIED":
        return "CONSISTENT", None
    if obs_ref == op_ref and op_ref is not None:      # UNRESOLVED from WRITTEN
        return "KNOWN_UNRESOLVED", None
    return ("DIVERGENT" if state == "VERIFIED" else "LATE_WRITE"), \
        ("late_write_after_resolution", str(obs_ref))


def assert_settled(inst: b3.Install, op: dict[str, Any], w1: str, w2: str,
                   l1_refs: set[str]) -> None:
    """The concrete accepted final form of one L1 op after L1 stopped and L2's R + late ran
    (committed m05: F-unres -> UNRESOLVED / OP_UNRESOLVED / PENDING_STAFF; F-ok -> VERIFIED /
    OP_BOOKED / BOOKED_VERIFIED; design 4.3: foreign INTENT/UNKNOWN -> write_unconfirmed_ambiguous,
    foreign WRITTEN -> write_unconfirmed_readback)."""
    op_id, sid, state, ref = op["op_id"], op["session_id"], op["state"], op["appointment_ref"]
    assert state in ("UNRESOLVED", "VERIFIED"), op
    assert op["response_json"] is not None, op
    resp = json.loads(op["response_json"])
    assert resp["op_id"] == op_id, resp
    assert resp["kind"] == ("OP_BOOKED" if state == "VERIFIED" else "OP_UNRESOLVED"), resp
    sess = session_of(inst, sid)
    assert sess["status"] == ("BOOKED_VERIFIED" if state == "VERIFIED" else "PENDING_STAFF"), sess
    assert sess["active_op_id"] is None and sess["last_op_id"] == op_id, sess
    assert sess["outcome_mode"] == "SIMULATED" and sess["finalized_at"] is not None, sess
    if state == "VERIFIED":                            # only L1 can read its own generic ref
        assert ref in l1_refs, op
    assert_items(op, w1, w2, items_of(inst, sid), obs_of(inst, op_id), binding_callback(inst))


def item_oracle(op: dict[str, Any], w1: str, w2: str, obs: list[tuple[Any, ...]],
                cb: Any) -> list[set[Item]]:
    """The accepted COMPLETE item sets of one settled op (any one of them must equal the
    session's items exactly). Contract (committed vb_units.py, v1r6 A5.4, VB-R19):
    - F-unres item (m05_vb_book_finalize_unresolved): reason = the cause, discriminator '',
      op_id = the op, appointment_ref = the op's stored ref for write_unconfirmed_readback
      (cause only from WRITTEN) and NULL for write_unconfirmed_ambiguous / _none_found (only
      from INTENT / UNKNOWN), may_land_late = true, callback_text = the clinic binding's;
    - LO3 / LO4 (m05_vb_late_finish): late_write_after_resolution, discriminator =
      appointment_ref = the LATE observation's ref, op_id = the op, may_land_late = false;
    - LO5: late_result_contradiction, discriminator = op_id, appointment_ref NULL,
      may_land_late = false; LO1 / LO2 / LO6 / LO7 add no item (LO2 relies on the existing
      write_unconfirmed_readback item, which carries the known ref)."""
    op_id, state, ref, owner = op["op_id"], op["state"], op["appointment_ref"], op["lease_owner"]
    late: set[Item] = set()
    for kind, obs_ref, status, disposition in obs:
        want_d, item = lo_expect(state, ref, op_id, str(kind), obs_ref)
        assert (status, disposition) == ("PROCESSED", want_d), (op, kind, obs_ref, disposition)
        if item is not None:
            reason, disc = item
            iref = obs_ref if reason == "late_write_after_resolution" else None
            late.add((reason, disc, op_id, iref, False, cb))
    if state == "VERIFIED":
        assert owner == w1, op
        return [late]
    assert state == "UNRESOLVED", op
    if ref is not None:                                # from WRITTEN: the known ref is carried
        causes: tuple[str, ...] = ("write_unconfirmed_readback",)
    elif owner == w2:                                  # L2's R on a foreign INTENT / UNKNOWN
        causes = ("write_unconfirmed_ambiguous",)
    else:                                              # L1 resolved it in-request
        assert owner == w1, op
        causes = ("write_unconfirmed_ambiguous", "write_unconfirmed_none_found")
    return [late | {(c, "", op_id, ref, True, cb)} for c in causes]


def assert_items(op: dict[str, Any], w1: str, w2: str, items: set[Item],
                 obs: list[tuple[Any, ...]], cb: Any) -> None:
    options = item_oracle(op, w1, w2, obs, cb)
    assert items in options, ("item payloads", op, sorted(map(str, items)), options)


def test_cp7b_settled_item_oracle_controls() -> None:
    """CONTROL (labelled, hand-built state, pure; needs no CP7b code): the settlement item
    oracle accepts the contract's complete payload and REJECTS a missing reference, an
    unrelated reference, a wrong reason and a wrong may_land_late (Codex F3)."""
    w1, w2, cb = "w-l1", "w-l2", "CB-TEXT"
    # foreign WRITTEN recovered by L2 -> UNRESOLVED, with a processed LO2 observation
    lo2 = {"op_id": "op-a", "state": "UNRESOLVED", "appointment_ref": "APPT-1",
           "lease_owner": w2}
    lo2_obs = [("BOOKED", "APPT-1", "PROCESSED", "KNOWN_UNRESOLVED")]

    def rb(ref: Any, reason: str = "write_unconfirmed_readback", late: bool = True) -> set[Item]:
        return {(reason, "", "op-a", ref, late, cb)}

    assert_items(lo2, w1, w2, rb("APPT-1"), lo2_obs, cb)                   # accepted
    for bad in (rb(None), rb("APPT-OTHER"), rb("APPT-1", "write_unconfirmed_ambiguous"),
                rb("APPT-1", late=False), set()):
        with pytest.raises(AssertionError):                                 # rejected
            assert_items(lo2, w1, w2, bad, lo2_obs, cb)
    # lost result: foreign INTENT recovered by L2 (NULL stored ref), LO3 late write APPT-9
    lo3 = {"op_id": "op-b", "state": "UNRESOLVED", "appointment_ref": None, "lease_owner": w2}
    lo3_obs = [("BOOKED", "APPT-9", "PROCESSED", "LATE_WRITE")]
    amb: Item = ("write_unconfirmed_ambiguous", "", "op-b", None, True, cb)

    def lw(ref: Any) -> Item:
        return ("late_write_after_resolution", "APPT-9", "op-b", ref, False, cb)

    assert_items(lo3, w1, w2, {amb, lw("APPT-9")}, lo3_obs, cb)            # accepted
    for bad in ({amb, lw(None)}, {amb, lw("APPT-OTHER")}, {amb},
                {("write_unconfirmed_ambiguous", "", "op-b", "APPT-9", True, cb), lw("APPT-9")},
                {("write_unconfirmed_none_found", "", "op-b", None, True, cb), lw("APPT-9")}):
        with pytest.raises(AssertionError):                                 # rejected
            assert_items(lo3, w1, w2, bad, lo3_obs, cb)
    # LO4: L1's VERIFIED op, a divergent late BOOKED ref -> the item carries the LATE ref
    lo4 = {"op_id": "op-c", "state": "VERIFIED", "appointment_ref": "APPT-1", "lease_owner": w1}
    lo4_obs = [("BOOKED", "APPT-2", "PROCESSED", "DIVERGENT")]
    def lw4(ref: Any) -> Item:
        return ("late_write_after_resolution", "APPT-2", "op-c", ref, False, cb)

    assert_items(lo4, w1, w2, {lw4("APPT-2")}, lo4_obs, cb)                # accepted
    for ref4 in ("APPT-1", None):
        with pytest.raises(AssertionError):                                 # rejected
            assert_items(lo4, w1, w2, {lw4(ref4)}, lo4_obs, cb)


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
    """8 L1 reconnection: L1's book for X is admitted (both authentication points passed) and held
    inside B1 before COMMIT (GATEWAY_COMMIT_PAUSE); L1's `/kv`, `/taint`, `/lease` die (the pool
    backend holding B1 survives); L2 acquires and rotates. Released, L1's B1 commits AFTER L2's
    acquisition -> no L1 simulator write (its taint session is gone and its fence is negative;
    which check refuses first is not pinned) and L1 stops RUNTIME_LEASE_LOST; L2's per-call taint
    now covers X: not offered, and L2's adapter book of X answers OCCUPIED with no L2 write."""
    inst = _install(pg, tmp_path)
    fence_s = float(_m("vb_admin").FENCE_S)
    l1, l2, o1, x, k1 = _l1_b1_held(inst, "d", ("/kv", "/taint", "/lease"))
    w1 = l1.info["worker_id"]
    calls1 = int(l1.do("sim")["book_calls"])
    s2_before = l2.do("sim")
    op = wait_l1_commit(inst, l1, x)                   # B1 committed after L2's acquisition
    assert op[1] in ("INTENT", "UNKNOWN", "UNRESOLVED"), op
    r = l1.res(k1)
    assert r["kind"] in NO_WRITE_KINDS, r
    s1 = l1.do("sim")
    assert offer_key(x) not in keys(s1) and int(s1["book_calls"]) == calls1, s1
    assert all(q[1] not in ("WRITTEN", "VERIFIED") for q in ops(inst, w1)), ops(inst, w1)
    st = l1.stopping(timeout=30 + fence_s + 10)        # default lease_check_s (30) + FENCE_S
    assert st["stop_code"] == "RUNTIME_LEASE_LOST", st
    o2 = l2.do("offers", caller="P2")
    assert x["slot_ref"] not in {o["slot_ref"] for o in o2["offers"]}, o2
    rx = l2.do("adapter_book", slot_ref=x["slot_ref"], visit_type_id=x["visit_type_id"],
               patient="P2")
    assert rx.get("kind") == "OCCUPIED", rx            # L2's per-book taint sees L1's INTENT
    s2 = l2.do("sim")
    assert keys(s2) == keys(s2_before) and s2["book_calls"] == s2_before["book_calls"], s2
    assert_no_double(l1, l2)
    assert not l2.is_stopping()
    l2.stop()


def test_cp7b_takeover_old_token_new_request_refused_after_rotation(
        pg: s.PgCluster, tmp_path: Path) -> None:
    """R1 independent row: after L2's rotation ends L1's credential, a NEW L1 book with the old
    token is refused at authentication (_lookup: 401 UNAUTHENTICATED), with no B1 (no new
    m05_vb_operations row) and no simulator call."""
    inst = _install(pg, tmp_path)
    l1 = started(spawn(inst, "tk-o1"))
    o1 = l1.do("offers", caller="P1")
    assert o1["offers"], o1
    kill_named(inst, l1, ("/kv",))
    s.wait_for(lambda: kv_free(inst), 30)
    before = integrations(inst)
    l2 = started(spawn(inst, "tk-o2"))
    after = integrations(inst)
    assert len(after) == len(before) + 1, (before, after)
    ended = {row[0]: row for row in after}[before[-1][0]][2]
    assert ended is not None, after                    # L1's credential ended by the rotation
    ops_before, s1_before = ops(inst), l1.do("sim")
    r = l1.do("book", session_id=o1["session_id"], offer=o1["offers"][0])
    assert (r["status"], r["kind"]) == (401, "UNAUTHENTICATED"), r
    assert ops(inst) == ops_before                     # no B1
    s1 = l1.do("sim")
    assert s1["book_calls"] == s1_before["book_calls"] and keys(s1) == keys(s1_before), s1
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
    w1, w2 = l1.info["worker_id"], l2.info["worker_id"]
    l1.halt()                                          # L1 quiescent; its simulator still served
    s1 = l1.do("sim")
    l1_calls = int(s1["book_calls"])
    want_calls = int(s1_before["book_calls"]) + (2 if point == "after_fence" else 0)
    assert l1_calls == want_calls, (s1, s1_before)     # one book per residual op, else none
    l1_ops = op_rows(inst, w1)
    assert len(l1_ops) == 2, l1_ops
    assert {op["op_id"] for op in l1_ops} == {r[0] for r in ops(inst, w1)}
    refs = {x["ref"] for x in s1["active"]}
    for op in l1_ops:
        if op["appointment_ref"] is not None:
            assert op["appointment_ref"] in refs, op   # never a fabricated reference
    lease_age_fixture(inst, w1)                        # FIXTURE: R and late eligible now
    run_ok(l2, "recover")
    run_ok(l2, "recover")                              # a second pass: one op per claim at most
    run_ok(l2, "late")
    await_settled(inst, w1)                            # D1: either claimant (L2 loop or run_once)
    l1_ops = op_rows(inst, w1)
    for op in l1_ops:
        if point != "after_fence":
            assert op["appointment_ref"] is None, op   # no L1 write existed to record
        assert_settled(inst, op, w1, w2, refs)
    frozen = terminal_responses(inst, w1)
    assert len(frozen) == 2, frozen                    # NONEMPTY: both ops terminal and stored
    snap = settle_snapshot(inst, w1)
    for loop in ("recover", "late", "abandon"):        # later transitions change nothing
        run_ok(l2, loop)
    assert terminal_responses(inst, w1) == frozen, "a stored response changed"
    assert settle_snapshot(inst, w1) == snap, "an outcome, pointer, item or LO changed"
    assert int(l1.do("sim")["book_calls"]) == l1_calls    # no resend on L1's lifespan
    assert int(l2.do("sim")["book_calls"]) == l2_calls    # R never books (no resend by L2)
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
    (l1_ref,) = [a["ref"] for a in s1["active"] if tuple(a["key"]) == offer_key(x)]
    w1, w2 = l1.info["worker_id"], l2.info["worker_id"]
    # BRANCH (design 2.1): L1's B2 / read-back may commit over a reconnected pool connection or
    # fail. Observed from durable state right after L1's book returned, BEFORE any recovery: a
    # stored ref exists only if B2 committed (a simulator write is no proof of a committed B2).
    (op,) = ops(inst, w1)
    post_state, post_ref = op[1], op[3]
    if post_ref is not None:
        branch = "durable_b2"                          # B2 committed L1's simulator ref
        assert post_ref == l1_ref, (op, l1_ref)
        assert post_state in ("WRITTEN", "VERIFIED", "UNRESOLVED"), op
        assert (r["kind"] == "OP_BOOKED") == (post_state == "VERIFIED"), (r, op)
    else:
        branch = "lost_result"                         # B2's result lost: no stored ref
        assert post_state in ("INTENT", "UNKNOWN", "UNRESOLVED"), op
        assert r["kind"] != "OP_BOOKED", (r, op)       # never a booked claim without B2
    print(f"CP7b residual branch: {branch} (post-return state {post_state})")
    assert_no_double(l1, l2)
    # R6: settle through the accepted branches and prove immutability (as the in-flight row)
    l1.halt()
    s1 = l1.do("sim")
    l1_calls = int(s1["book_calls"])
    l2_calls = int(l2.do("sim")["book_calls"])
    refs = {a["ref"] for a in s1["active"]}
    lease_age_fixture(inst, w1)                        # FIXTURE: R and late eligible now
    run_ok(l2, "recover")
    run_ok(l2, "recover")
    run_ok(l2, "late")
    await_settled(inst, w1)                            # D1: either claimant (L2 loop or run_once)
    (op_row,) = op_rows(inst, w1)
    assert op_row["appointment_ref"] == post_ref, (branch, op_row)   # never fabricated/changed
    for kind, obs_ref, _st, _disp in obs_of(inst, op_row["op_id"]):
        if kind == "BOOKED":                           # the only write that exists is L1's
            assert obs_ref == l1_ref, (branch, kind, obs_ref, l1_ref)
    if branch == "durable_b2":
        if post_state == "WRITTEN":                    # L2's R: foreign WRITTEN -> readback item
            assert (op_row["state"], op_row["lease_owner"]) == ("UNRESOLVED", w2), op_row
        else:                                          # L1 already terminal: R leaves it
            assert (op_row["state"], op_row["lease_owner"]) == (post_state, w1), op_row
        want_unres = {("write_unconfirmed_readback", "", op_row["op_id"], l1_ref, True,
                       binding_callback(inst))} if op_row["state"] == "UNRESOLVED" else set()
    else:
        assert op_row["state"] == "UNRESOLVED", op_row
        if post_state in ("INTENT", "UNKNOWN"):        # L2's R: foreign effects ambiguous
            assert op_row["lease_owner"] == w2, op_row
            want_unres = {("write_unconfirmed_ambiguous", "", op_row["op_id"], None, True,
                           binding_callback(inst))}
        else:                                          # L1 resolved it in-request, NULL ref
            assert op_row["lease_owner"] == w1, op_row
            want_unres = {i for i in items_of(inst, op_row["session_id"])
                          if i[0].startswith("write_unconfirmed")}
            assert len(want_unres) == 1 and next(iter(want_unres))[3] is None, want_unres
    got_unres = {i for i in items_of(inst, op_row["session_id"])
                 if i[0].startswith("write_unconfirmed")}
    assert got_unres == want_unres, (branch, got_unres, want_unres)
    assert_settled(inst, op_row, w1, w2, refs)         # complete payloads incl. LO items
    frozen = terminal_responses(inst, w1)
    assert len(frozen) == 1, frozen                    # NONEMPTY
    snap = settle_snapshot(inst, w1)
    for loop in ("recover", "late", "abandon"):
        run_ok(l2, loop)
    assert terminal_responses(inst, w1) == frozen, "a stored response changed"
    assert settle_snapshot(inst, w1) == snap, "an outcome, pointer, item or LO changed"
    assert int(l1.do("sim")["book_calls"]) == l1_calls
    assert int(l2.do("sim")["book_calls"]) == l2_calls
    assert_no_double(l1, l2)
    l2.stop()


def _l2_on_l1_held_slot(inst: b3.Install, tag: str, l2_pause: str) -> tuple[
        Life, Life, dict[str, Any], int, dict[str, Any], int]:
    """L1's B1 for X held uncommitted (only `/kv` killed: L1's taint session stays alive); L2
    starts, X is still offered to L2 (its taint cannot see the uncommitted INTENT), and L2 books
    X up to `l2_pause` (L2's B1 COMMITTED). Server-side order evidence: L2's INTENT visible,
    L1's not. Returns (l1, l2, X, k1, X as offered to L2, k2)."""
    l1, l2, _o1, x, k1 = _l1_b1_held(inst, tag, ("/kv",), (l2_pause,))
    o2 = l2.do("offers", caller="P2")
    x2 = next((q for q in o2["offers"] if q["slot_ref"] == x["slot_ref"]), None)
    assert x2 is not None, ("X not offered to L2 while L1's B1 is uncommitted", o2)
    k2 = l2.send("book", session_id=o2["session_id"], offer=x2)
    l2.reached(l2_pause)
    l2_ops = ops(inst, l2.info["worker_id"])
    assert [(q[1], q[5]) for q in l2_ops] == [("INTENT", x["slot_ref"])], l2_ops
    assert ops(inst, l1.info["worker_id"]) == []       # L1's B1 still uncommitted
    return l1, l2, x, k1, x2, k2


def test_cp7b_takeover_l2_taint_after_l1_b1_commit_occupied(
        pg: s.PgCluster, tmp_path: Path) -> None:
    """8 Both sides (L2 taint AFTER L1's B1 commit). Order, proven server-side before outcomes:
    L2's B1 commits (L2 paused at after_b1) -> L1's held B1 commits (visible) -> L2 released, so
    L2's per-book taint read follows L1's commit -> L2 OCCUPIED, no L2 write. L1 (taint session
    alive, or reconnected) sees L2's committed INTENT and its fence is negative -> no L1 write.
    No slot is active in both simulators. Deciding for M1 and M5 (module docstring)."""
    inst = _install(pg, tmp_path)
    l1, l2, x, k1, x2, k2 = _l2_on_l1_held_slot(inst, "h", "after_b1#1")
    s1_0, s2_0 = l1.do("sim"), l2.do("sim")
    wait_l1_commit(inst, l1, x)                        # L1's INTENT now visible (committed)
    assert not (l2.bar / "after_b1#1.released").exists()   # L2 still before its taint read
    t_commit = float(json.loads((l1.bar / f"{B1_HELD}.released").read_text())["t"])
    l2.go("after_b1#1")
    t_l2 = float(_wait_file(l2.proc, l2.bar / "after_b1#1.released")["t"])
    assert t_commit < t_l2, (t_commit, t_l2)           # barrier order: L1 commit, then L2 taint
    r2 = l2.res(k2)
    assert r2["kind"] in NO_WRITE_KINDS, r2
    r1 = l1.res(k1)
    assert r1["kind"] in NO_WRITE_KINDS, r1
    s1, s2 = assert_no_double(l1, l2)
    assert offer_key(x) not in keys(s1) and offer_key(x2) not in keys(s2), (s1, s2)
    assert s1["book_calls"] == s1_0["book_calls"] and s2["book_calls"] == s2_0["book_calls"]
    for w in (l1.info["worker_id"], l2.info["worker_id"]):
        assert all(q[1] not in ("WRITTEN", "VERIFIED") for q in ops(inst, w)), ops(inst, w)
    l2.stop()


def test_cp7b_takeover_l2_taint_before_l1_b1_commit_l2_writes(
        pg: s.PgCluster, tmp_path: Path) -> None:
    """8 Both sides (L2 taint BEFORE L1's B1 commit; control for the row above): L2's B1 commits
    and its taint reads clean (L2 paused at after_taint) -> L1's held B1 commits -> L1's taint
    sees L2's INTENT -> OCCUPIED, no L1 write -> L2 released: fence positive, L2 writes X."""
    inst = _install(pg, tmp_path)
    l1, l2, x, k1, x2, k2 = _l2_on_l1_held_slot(inst, "i", "after_taint#1")
    s1_0 = l1.do("sim")
    wait_l1_commit(inst, l1, x)
    r1 = l1.res(k1)
    assert r1["kind"] in NO_WRITE_KINDS, r1
    s1 = l1.do("sim")
    assert offer_key(x) not in keys(s1) and s1["book_calls"] == s1_0["book_calls"], s1
    assert not (l2.bar / "after_taint#1.released").exists()   # L2 held throughout
    l2.go("after_taint#1")
    r2 = l2.res(k2)
    assert r2["kind"] == "OP_BOOKED", r2
    assert offer_key(x2) in keys(l2.do("sim"))
    (op2,) = ops(inst, l2.info["worker_id"])
    assert op2[1] == "VERIFIED", op2
    assert all(q[1] not in ("WRITTEN", "VERIFIED") for q in ops(inst, l1.info["worker_id"]))
    assert_no_double(l1, l2)
    l2.stop()


if __name__ == "__main__":
    _child_main()
