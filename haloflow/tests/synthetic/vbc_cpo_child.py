"""CP-O child bootstrap (Codex CPO-D1): `python -B -P vbc_cpo_child.py <json>`.

Runs the REAL `vbc_serve.main` through the UNCHANGED CP-R child (`test_vbc_wire_postgres.
_child_main`: its seams, recorder and prober), and adds the CP-O observation and test seams.
Order, so nothing CP-R installs replaces a CP-O callback:
1. the worktree source (`cfg["src"]`) is put first on sys.path BEFORE any haloflow import, and
   the import origins of haloflow, vbc_control and vbc_ops are written to `<bar>/origins.json`;
2. `vbc_serve.main` is wrapped; CP-R's `_child_main` then assigns its own `hooks.FAULT` and seams
   and calls `vbc_serve.main`, i.e. the wrapper;
3. the wrapper (running AFTER CP-R's assignments, BEFORE any lifecycle code) wraps CP-R's FAULT
   callback (which it keeps and calls), installs `vbc_control.COMMAND_PAUSE` / `TRACE`, the
   OpSupervisor / gateway / connect wraps and the loop-block thread, then calls the original main.

Every CP-O observation goes to `<bar>/mtrace.txt`: `<event>\\t<time.monotonic()>\\t<json info>`
(monotonic: comparable with the parent's `time.monotonic()` on the same host; CP-R's wall-clock
`trace.txt` is kept as supplementary context). Seams observe real state (the lifecycle's
`http_in_flight`, `voice.ops.pending`, task ids and `cancelled()`); they never decide an outcome.

CP-O config (`cfg["cpo"]`):
- `cpause`: COMMAND_PAUSE names (or `<name>#<n>`) that block until `<bar>/cpause-<name>#<n>.go`;
- `fault_block`: a hook point at which the FAULT callback blocks the event loop synchronously
  until `<bar>/unblock` (O6e);
- `loop_block`: true -> a thread blocks the loop synchronously as soon as `<bar>/block` exists,
  until `<bar>/unblock` (O6f);
- `ctl_cancel_ignore`: true -> the first `/ctl` op waits on `<bar>/ctl.go` before its real body
  and swallows the first cancellation (an abandoned op stays in `voice.ops.pending`; O6c);
- `ctl_close_hold`: true -> the first `/ctl` connection's close is deferred until
  `<bar>/ctl_close.go` while the op itself completes (a real `/ctl` backend with
  `voice.ops.pending` empty; O6d);
- `cancel_conn`: true -> when `<bar>/cancel_conn` exists, every connection task of the control
  host that is awaiting a command is cancelled from the server side (O6b3).
- `block_on`: event names (CP-O trace or hook events, e.g. `ctl.stop.replied`,
  `hook b3.stop.watcher`): at the FIRST occurrence the thread that records the event blocks
  synchronously, in place, until `<bar>/unblock` (CPO-R1: an armed wedge with the drain still
  pending, no polling race);
- `socket_owner_inject`: true -> `os.lstat` of the control socket path reports another uid
  (INJECTED input; CPO-R3);
- `start_gate`: a path -> `vbc_serve.main` (so `plan_launch` and the lock) waits until it exists
  (O1 competing starts);
Always on (observational): `sim.read <method>` for every simulator read; `<bar>/sim_dup.json`
(`{"clinic_id","slot_ref","patient_ref"}`) -> one `external_book` on the live simulator, noted
`sim.external_book` (O3's two-match fixture: another appointment in the same slot).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any


def main() -> None:
    cfg = json.loads(sys.argv[1])
    src = cfg["src"]
    sys.path.insert(0, src)                          # 1: before any haloflow import
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(1, here)
    bar = Path(cfg["bar"])
    cpo: dict[str, Any] = cfg.get("cpo", {})

    import haloflow
    from haloflow.m05 import vbc_control, vbc_ops, vbc_serve

    origins = {"haloflow": haloflow.__file__, "vbc_control": vbc_control.__file__,
               "vbc_ops": vbc_ops.__file__, "vbc_serve": vbc_serve.__file__,
               "executable": sys.executable, "flags_safe_path": bool(sys.flags.safe_path),
               "flags_isolated": bool(sys.flags.isolated)}
    # Atomic publish (write a temp file, then os.replace): the parent's child_origins() polls
    # for existence and then parses, so a plain write_text could be observed empty (CI
    # 52421705656, test_cpo_o4_a6b_deadline_inconclusive: JSONDecodeError at char 0).
    tmp = bar / "origins.json.tmp"
    tmp.write_text(json.dumps(origins))
    os.replace(tmp, bar / "origins.json")
    if not str(Path(haloflow.__file__).resolve()).startswith(str(Path(src).resolve())):
        raise SystemExit(f"CP-O child: haloflow imported from outside {src}: {haloflow.__file__}")

    import test_vbc_wire_postgres as w

    from haloflow.m05 import vbc_controlled
    from haloflow.synthetic import hooks, vb_admin

    lock = threading.Lock()
    mfile = (bar / "mtrace.txt").open("a", buffering=1)

    block_on = set(cpo.get("block_on", []))
    blocked_once: set[str] = set()

    def note(event: str, **info: Any) -> None:
        with lock:
            mfile.write(f"{event}\t{time.monotonic():.6f}\t{json.dumps(info, default=str)}\n")
            hit = event in block_on and event not in blocked_once
            if hit:
                blocked_once.add(event)
        if hit:                                      # CPO-R1: block synchronously, in place
            spin_until(bar / "unblock", "loopblock")

    apps: list[Any] = []
    loops: list[asyncio.AbstractEventLoop] = []
    hosts: list[Any] = []

    def lc() -> Any:
        return apps[0].state.lifecycle if apps else None

    def counter() -> Any:
        life = lc()
        return None if life is None else getattr(life, "http_in_flight", None)

    def pending() -> Any:
        life = lc()
        voice = None if life is None else getattr(life, "voice", None)
        return None if voice is None else len(voice.ops.pending)

    def spin_until(flag: Path, what: str) -> None:
        note(f"{what}.enter")
        while not flag.exists():
            time.sleep(0.02)
        note(f"{what}.exit")

    # construct_app is wrapped first, so CP-R's own wrapper (installed later) calls this one
    original_construct = vbc_serve.construct_app

    def construct(plan: Any, **kw: Any) -> Any:
        app = original_construct(plan, **kw)
        apps.append(app)
        return app

    vbc_serve.construct_app = construct  # type: ignore[assignment]

    original_init = vbc_control.ControlHost.__init__

    def host_init(self: Any, *a: Any, **k: Any) -> None:
        original_init(self, *a, **k)
        hosts.append(self)

    vbc_control.ControlHost.__init__ = host_init  # type: ignore[method-assign]

    counts: dict[str, int] = {}

    async def command_pause(name: str) -> None:
        with lock:
            n = counts[name] = counts.get(name, 0) + 1
        tag = f"cpause-{name}#{n}"
        note(tag, counter=counter())
        (bar / f"{tag}.reached").touch()
        if name in cpo.get("cpause", []) or f"{name}#{n}" in cpo.get("cpause", []):
            try:
                while not (bar / f"{tag}.go").exists():
                    await asyncio.sleep(0.02)
            except asyncio.CancelledError:
                note(f"{tag} cancelled")
                raise
            note(f"{tag}.released", counter=counter())

    def control_trace(event: str, info: dict[str, Any]) -> None:
        note(f"ctl.{event}", counter=counter(), **info)

    def wrap_spawn() -> None:
        original_spawn = vb_admin.OpSupervisor.spawn
        state = {"ignored": False}

        def spawn(self: Any, name: str, body: Any) -> Any:
            if name != vbc_controlled.CTL_SUFFIX:
                return original_spawn(self, name, body)
            note("spawn ctl", counter=counter(), pending=len(self.pending))
            if cpo.get("ctl_cancel_ignore") and not state["ignored"]:
                state["ignored"] = True

                async def held(op: Any) -> Any:
                    note("ctl.op.held")
                    gate = bar / "ctl.go"
                    swallowed = False
                    while not gate.exists():
                        try:
                            await asyncio.sleep(0.02)
                        except asyncio.CancelledError:
                            if swallowed:
                                raise
                            swallowed = True
                            note("ctl.op.cancel_ignored", abandoned=op.abandoned)
                    note("ctl.op.resumed", abandoned=op.abandoned)
                    return await body(op)
                return original_spawn(self, name, held)
            return original_spawn(self, name, body)

        vb_admin.OpSupervisor.spawn = spawn  # type: ignore[method-assign]

    def wrap_connect() -> None:
        original_connect = vb_admin.admin_op_connect
        state = {"held": False}

        async def connect(endpoint: Any, budget: Any, **kw: Any) -> Any:
            conn = await original_connect(endpoint, budget, **kw)
            app = str(kw.get("application_name", ""))
            if not (cpo.get("ctl_close_hold") and app.endswith("/" + vbc_controlled.CTL_SUFFIX)
                    and not state["held"]):
                return conn
            state["held"] = True
            real_close = conn.close

            async def deferred() -> None:
                gate = bar / "ctl_close.go"
                while not gate.exists():
                    await asyncio.sleep(0.02)
                note("ctl.close.released")
                await real_close()

            async def close() -> None:           # the op completes; the backend stays
                note("ctl.close.deferred", application_name=app)
                asyncio.get_running_loop().create_task(deferred())

            conn.close = close
            return conn

        vb_admin.admin_op_connect = connect  # type: ignore[assignment]

    def wrap_gateway() -> None:
        original_call = vbc_controlled.ControlledGateways.call

        async def call(self: Any, gateway: str, command: dict[str, Any]) -> Any:
            note("gw.issue", gateway=gateway, counter=counter())
            try:
                out = await original_call(self, gateway, command)
            except BaseException as error:
                note("gw.raised", gateway=gateway, error=type(error).__name__)
                raise
            note("gw.done", gateway=gateway)
            return out

        vbc_controlled.ControlledGateways.call = call  # type: ignore[method-assign]

    if cpo.get("socket_owner_inject"):
        # CPO-R3: INJECTED ownership input for the control socket path only: os.lstat of
        # `<run dir>/vbc-control.sock` reports another uid; every other path and field is real.
        rd_sock = str(Path(json.loads(sys.argv[1])["environ"]["VBC_RUN_DIR"])
                      / vbc_control.SOCKET_NAME)
        real_lstat = os.lstat

        def lstat(path: Any, *a: Any, **k: Any) -> os.stat_result:
            st = real_lstat(path, *a, **k)
            if os.fspath(path) != rd_sock:
                return st
            note("inject.socket_lstat")
            fields = list(st)
            fields[4] = os.geteuid() + 1
            return os.stat_result(fields)

        os.lstat = lstat  # type: ignore[assignment]

    sims: list[Any] = []

    def wrap_sim() -> None:
        """Observational: every simulator READ is noted (`sim.read <name>`), and the instance is
        kept for the `sim_dup` trigger."""
        from haloflow.synthetic.vb_scheduler_sim import VbSchedulerSim

        original_sim_init = VbSchedulerSim.__init__

        def sim_init(self: Any, *a: Any, **k: Any) -> None:
            original_sim_init(self, *a, **k)
            sims.append(self)

        VbSchedulerSim.__init__ = sim_init  # type: ignore[method-assign]
        for name in ("get_appointment", "list_patient_appointments", "read_slot"):
            original = getattr(VbSchedulerSim, name)

            async def read(self: Any, *a: Any, _o: Any = original, _n: str = name,
                           **k: Any) -> Any:
                note(f"sim.read {_n}")
                return await _o(self, *a, **k)

            setattr(VbSchedulerSim, name, read)

    wrap_sim()

    def watcher() -> None:
        blocked = cancelled = False
        dup_done = False
        while True:
            time.sleep(0.02)
            if not loops:
                continue
            loop = loops[0]
            dup = bar / "sim_dup.json"
            if not dup_done and dup.exists() and sims:
                dup_done = True
                spec = json.loads(dup.read_text())

                def external(spec: dict[str, Any] = spec) -> None:
                    # CP-O amendment A-O4: the A7 booking already holds this slot, and
                    # `external_book` enforces one active booking per slot (RuntimeError, so
                    # the note never fired). A second record that R10 matches must carry the
                    # same slot attributes, so the seam places a copy of the existing active
                    # record under a new ref (a vendor double-booking); with no such record
                    # it books the slot as before.
                    import dataclasses
                    sim = sims[0]
                    clinic = sim.clinics[spec["clinic_id"]]
                    slot = clinic.slots[spec["slot_ref"]]
                    held = [a for a in clinic.appointments.values()
                            if a.status == "active" and a.patient_ref == spec["patient_ref"]
                            and (a.start_utc, a.department_id, a.provider_id)
                            == (slot.start_utc, slot.department_id, slot.provider_id)]
                    if held:
                        ref = f"{held[0].appointment_ref}-DUP"
                        clinic.appointments[ref] = dataclasses.replace(
                            held[0], appointment_ref=ref, correlation_ref=None)
                    else:
                        ref = sim.external_book(spec["clinic_id"], spec["slot_ref"],
                                                spec["patient_ref"]).appointment_ref
                    note("sim.external_book", appointment_ref=ref, duplicate=bool(held))
                loop.call_soon_threadsafe(external)
            if cpo.get("loop_block") and not blocked and (bar / "block").exists():
                blocked = True
                loop.call_soon_threadsafe(spin_until, bar / "unblock", "loopblock")
            if cpo.get("cancel_conn") and not cancelled and (bar / "cancel_conn").exists():
                cancelled = True

                def cancel_connections() -> None:
                    targets = [t for h in hosts for t in list(h.connections) if not t.done()]
                    note("cancel_conn", tasks=[id(t) for t in targets])
                    for t in targets:
                        t.cancel()
                loop.call_soon_threadsafe(cancel_connections)

    original_main = vbc_serve.main

    def main_wrapped(argv: Any = None, *, environ: Any = None, **kw: Any) -> int:
        inner = hooks.FAULT                          # CP-R's callback, kept and called

        def fault(point: str, info: Any) -> None:
            if not loops:
                with contextlib.suppress(RuntimeError):
                    loops.append(asyncio.get_running_loop())
            note(f"hook {point}", counter=counter(), pending=pending())
            if point == cpo.get("fault_block"):
                spin_until(bar / "unblock", "faultblock")
            if inner is not None:
                inner(point, info)

        hooks.FAULT = fault
        vbc_control.COMMAND_PAUSE = command_pause
        vbc_control.TRACE = control_trace
        wrap_spawn()
        wrap_connect()
        wrap_gateway()
        threading.Thread(target=watcher, daemon=True).start()
        note("child.main", argv=argv)
        if cpo.get("start_gate"):                    # O1: competing starts released together
            spin_until(Path(cpo["start_gate"]), "startgate")
        return int(original_main(argv, environ=environ, **kw))

    vbc_serve.main = main_wrapped  # type: ignore[assignment]
    w._child_main()                                  # 2: CP-R child, unchanged


if __name__ == "__main__":
    main()
