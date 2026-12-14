"""VB1 CP7b restart taint (R1) rows on a real server, real installer and real voice lifecycles.
SYNTHETIC ONLY. RED BY DESIGN until CP7b lands (vb_runtime / vb_fixtures absent at RED).

Design: claude_vb1-cp7b-design-v1r4-2026-12-11.md (ALIGNED, Codex 81e5e05f), sections 4.1
(fixtures, slot identity, refs), 4.2 (adapter, optional taint provider), 4.3 (taint selection,
keys, refresh, answers, effects), 3.4 (`taint` retained connection: a failed read answers the
Unknown classes, the next read reconnects) and 8 "R1 and R4" (R1). Every production name used is
in the CP7b test API contract (plus "## Added by helper C").

Foreign operations are produced by a REAL first lifespan (book, then stop; or a real process death
at a named point of the real simulator, through the takeover module's child), never by raw
INSERTs. Two FIXTURES are explicit: the lease expiry of a crashed op is aged by UPDATE (the E2
`make_due` pattern; it changes no state), and a malformed canonical is written by UPDATE because
no gateway accepts one. Late observations are recorded through the real `m05_vb_late_receive`
gateway as the op's origin worker (the m05 late-test path).

Canonical elements (0-based, vb_booking.canonical_bytes): 5 patient_ref, 7 provider_id,
8 department_id, 10 slot_ref, 11 start_utc, 12 end_utc. Slot key = (11, 8, 7); patient interval =
(5, 11, 12).

Rows -> design:
- test_cp7b_taint_foreign_booked_slot_answers ......... 4.3 answers (search, read_slot, book,
  get_appointment for tainted ref / athena slot ref / foreign-L generic ref, list overlap) and
  own-lifespan controls (own ops NOT tainted)
- test_cp7b_taint_selection_any_state[...] ............ 4.3 ops of any state / any ref (VERIFIED,
  NULL-ref UNRESOLVED terminal at the first start, NULL-ref FAILED); a different caller cannot
  obtain or book the slot
- test_cp7b_taint_crash_after_write_recovery_then_second_restart  8 R1 crash after the adapter
  write before B2; R: foreign INTENT -> write_unconfirmed_ambiguous; a SECOND restart still taints
- test_cp7b_taint_r_foreign_written_readback ........... 4.3 effects: foreign WRITTEN ->
  write_unconfirmed_readback
- test_cp7b_taint_late_observation_refs_pending_and_processed  4.3 observations (BOOKED refs,
  PENDING and PROCESSED)
- test_cp7b_taint_read_failure_unknown_classes[op] ..... 4.3 read failure, one start per adapter
  operation (search/list/get Unknown, read_slot UNKNOWN, book GENERIC, no write); 3.4 lazy
  reconnect: the NEXT read reconnects (new backend pid), killed again -> same class; booking control
- test_cp7b_taint_malformed_canonical_midrun_unknown ... 4.3 malformed -> read malformed -> Unknown
- test_cp7b_taint_initial_read_failure_refuses_start ... 4.3 VOICE_TAINT_UNAVAILABLE at start

Mutants, one per selection predicate (each DECIDING via the named row):
- clinic = syn-voice-clinic dropped -> no change in a one-clinic install: NON-DECIDING by
  construction (the voice install binds exactly one clinic; recorded, not claimed);
- origin_worker <> own replaced by "any worker" -> own_controls in foreign_booked_slot_answers
  (own slot read UNKNOWN / own ref Unknown);
- "any state" narrowed to non-terminal -> selection_any_state[verified|unresolved|failed];
- "any ref" narrowed to ref IS NOT NULL -> selection_any_state[unresolved|failed] (NULL refs);
- observations dropped -> late_observation_refs (both statuses);
- observation status narrowed to PENDING -> late_observation_refs (PROCESSED ref);
- slot key from wrong canonical elements (e.g. 10 alone, or 7/8 swapped) ->
  foreign_booked_slot_answers (search/read_slot/book on the tainted slot);
- patient interval from wrong elements -> foreign_booked_slot_answers (list overlap / no-overlap
  control).
"""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import b2_support as s
import b3a_support as b3
import el4_support as e4
import psycopg
import pytest
from psycopg import sql

pytestmark = pytest.mark.postgres

CLINIC = "syn-voice-clinic"
CHILD = Path(__file__).resolve().with_name("test_vb1_cp7b_takeover_postgres.py")
BOOK_FIELDS = ("visit_type_id", "provider_id", "department_id", "location_id", "slot_ref",
               "start_utc", "end_utc")


def _m(name: str) -> Any:
    return importlib.import_module(f"haloflow.synthetic.{name}")


@pytest.fixture
def pg(tmp_path: Path) -> Iterator[s.PgCluster]:
    import shutil

    with s.cluster(tmp_path) as c:
        yield c
    s.reap()
    shutil.rmtree(tmp_path / "pg", ignore_errors=True)


def _install(c: s.PgCluster, tmp_path: Path) -> b3.Install:
    return e4.install(c, tmp_path, "voice")


# ------------------------------------------------------------------------ in-process driver

class Drive:
    """Ingress calls on `lc.voice` (the private, unserved ingress) with a chosen offer."""

    def __init__(self, inst: b3.Install, lc: Any) -> None:
        self.inst, self.lc, self.voice = inst, lc, lc.voice
        (self.line,) = inst.admin(f"SELECT line_id FROM {inst.schema}.m05_vb_lines"
                                  " WHERE clinic_id = %s", (CLINIC,))[0]

    async def post(self, route: str, body: dict[str, Any]) -> dict[str, Any]:
        import httpx

        w = _m("vb_wiring")
        headers = {"authorization": "Bearer " + str(self.voice.token),
                   w.CALLED_LINE_HEADER: self.line}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.voice.ingress),
                                     base_url="http://vb1.sim") as cl:
            r = await cl.post(f"{w.PREFIX}/{route}", json=body, headers=headers)
        data = r.json()
        return {"status": r.status_code, "kind": data.get("kind"), "body": data}

    async def offers(self, caller: str) -> tuple[str, list[dict[str, Any]]]:
        who = _m("vb_fixtures").sim_caller(caller)
        o = await self.post("session", {"provider_call_id": "sim-" + uuid.uuid4().hex})
        sid = str(o["body"]["session_id"])
        await self.post("lookup", {"session_id": sid, "phone": who.phone})
        await self.post("verify", {"session_id": sid, "dob": who.dob})
        av = await self.post("availability", {"session_id": sid,
                                              "visit_type_id": who.visit_type_id})
        return sid, list(av["body"].get("offers", []))

    async def book(self, sid: str, offer: dict[str, Any]) -> dict[str, Any]:
        return await self.post("book", {"session_id": sid, "client_op_id": str(uuid.uuid4()),
                                        "offer_handle": offer["handle"],
                                        **{k: offer[k] for k in BOOK_FIELDS}})

    def binding(self) -> Any:
        c = importlib.import_module("haloflow.m05.vb_contract")
        ((practice, raw),) = self.inst.admin(
            f"SELECT practice_id, binding FROM {self.inst.schema}.m05_vb_clinic_bindings"
            " WHERE clinic_id = %s", (CLINIC,))
        return c.ClinicBinding(
            CLINIC, practice,
            tuple(c.DepartmentBinding(d, tz) for d, tz in sorted(raw["departments"].items())),
            tuple(c.VisitBinding(v, vv) for v, vv in sorted(raw["visit_types"].items())))

    def profile(self) -> str:
        return str(self.inst.admin(f"SELECT profile FROM {self.inst.schema}"
                                   ".m05_vb_clinic_bindings WHERE clinic_id = %s",
                                   (CLINIC,))[0][0])


def _t(v: str) -> datetime:
    return datetime.fromisoformat(str(v).replace("Z", "+00:00"))


def _key(o: dict[str, Any]) -> tuple[datetime, str, str]:
    return (_t(o["start_utc"]), str(o["department_id"]), str(o["provider_id"]))


def _active(voice: Any) -> set[tuple[datetime, str, str]]:
    return {(a.start_utc, a.department_id, a.provider_id)
            for a in voice.sim.active_appointments(CLINIC)}


def _ops(inst: b3.Install) -> list[tuple[Any, ...]]:
    """[(op_id, state, origin_worker, appointment_ref, session_id, slot_ref)]."""
    return inst.admin(f"SELECT op_id::text, state, origin_worker, appointment_ref,"
                      f" session_id::text, canonical::jsonb ->> 10"
                      f" FROM {inst.schema}.m05_vb_operations WHERE clinic_id = %s"
                      " ORDER BY created_at", (CLINIC,))


def _items(inst: b3.Install, op_id: str) -> list[str]:
    return [str(r[0]) for r in inst.admin(
        f"SELECT reason FROM {inst.schema}.m05_vb_items WHERE op_id = %s::uuid", (op_id,))]


async def _first_lifespan(inst: b3.Install, app: str, *, caller: str = "P1",
                          arm: str = "") -> tuple[str, dict[str, Any], dict[str, Any]]:
    """A real lifespan books one slot (optionally with a simulator fault armed), then stops.
    Returns (its lifespan id, the booked offer, the book reply)."""
    async with e4.running(inst, profile="voice", app_name=app) as (lc, _app):
        d = Drive(inst, lc)
        sid, offers = await d.offers(caller)
        if arm:
            lc.voice.sim.arm(arm)
        reply = await d.book(sid, offers[0])
        return str(lc.voice.lifespan), offers[0], reply


async def _assert_slot_tainted(d: Drive, offer: dict[str, Any], *, caller: str = "P2") -> None:
    """A different caller cannot obtain the slot (search excludes it), read_slot is UNKNOWN,
    and book is OCCUPIED with no write."""
    c = importlib.import_module("haloflow.m05.vb_contract")
    _sid, offers = await d.offers(caller)
    assert offer["slot_ref"] not in {o["slot_ref"] for o in offers}
    b = d.binding()
    state = await d.voice.adapter.read_slot(b, offer["slot_ref"])
    assert state.kind is c.SlotStateKind.UNKNOWN, state
    before = _active(d.voice)
    patient = _m("vb_fixtures").PATIENTS["P2"]
    raw = await d.voice.adapter.book(b, offer["slot_ref"], patient,
                                     b.visit(offer["visit_type_id"]), uuid.uuid4().hex)
    assert raw.kind is c.BookRawKind.OCCUPIED, raw
    assert _active(d.voice) == before                  # no write


# ------------------------------------------------------------------------ child (crash rows)

def _spawn_crash(inst: b3.Install, name: str, crash_at: str) -> tuple[subprocess.Popen[str], Path]:
    bar = inst.tmp / f"bar-{name}"
    (bar / "cmd").mkdir(parents=True)
    (bar / "res").mkdir(parents=True)
    # `src`: the child inserts the worktree source first on sys.path (`python -I` ignores
    # PYTHONPATH; the venv's editable install may point at another checkout).
    payload = json.dumps({"bar": str(bar), "environ": inst.env, "app": name,
                          "src": str(s.SRC), "pause": [],
                          "fault_pause": "", "lease_check_s": 30, "crash_at": crash_at})
    env = {"PATH": os.environ.get("PATH", ""), "LC_ALL": os.environ.get("LC_ALL") or "C"}
    proc = subprocess.Popen([sys.executable, "-I", str(CHILD), payload], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    s.CHILDREN.append(proc)
    return proc, bar


def _child_wait(proc: subprocess.Popen[str], f: Path, timeout: float = 120) -> dict[str, Any]:
    end = time.time() + timeout
    while time.time() < end:
        if f.exists():
            return dict(json.loads(f.read_text()))
        if proc.poll() is not None and not f.exists():
            raise AssertionError(f"child exited before {f.name}: rc={proc.returncode}"
                                 f" {(proc.stdout.read() if proc.stdout else '')[-1500:]}")
        time.sleep(0.02)
    raise AssertionError(f"{f.name} not reached")


def _crashed_lifespan(inst: b3.Install, name: str, crash_at: str) -> tuple[str, dict[str, Any]]:
    """A real lifespan in its own process dies (os._exit(97)) at `crash_at` during one book.
    Returns (the dead lifespan's worker id, the offer it was booking)."""
    proc, bar = _spawn_crash(inst, name, crash_at)
    info = _child_wait(proc, bar / "start.json")
    assert info.get("started") is True, info
    (bar / "cmd" / "1.json").write_text(json.dumps({"op": "offers", "caller": "P1"}))
    o = _child_wait(proc, bar / "res" / "1.json")
    offer = o["offers"][0]
    (bar / "cmd" / "2.json").write_text(json.dumps({"op": "book", "session_id": o["session_id"],
                                                    "offer": offer}))
    _child_wait(proc, bar / "crash.reached")
    assert proc.wait(60) == 97
    s.wait_for(lambda: not [r for r in inst.admin(
        "SELECT 1 FROM pg_stat_activity WHERE application_name LIKE %s",
        (f"{name}/v%",))], 30)
    return str(info["worker_id"]), offer


def _age_lease(inst: b3.Install, op_id: str) -> None:
    """FIXTURE (E2 make_due pattern): the crashed op's lease is expired; no state changes."""
    inst.admin(f"UPDATE {inst.schema}.m05_vb_operations SET lease_until = clock_timestamp()"
               " - interval '1 second' WHERE op_id = %s::uuid", (op_id,))


def _late_receive(inst: b3.Install, op: tuple[Any, ...], ref: str) -> None:
    """The real LR gateway as the op's origin worker (runtime role, tenant-scoped)."""
    cmd = {"clinic_id": CLINIC, "session_id": op[4], "op_id": op[0], "worker_id": op[2],
           "kind": "BOOKED", "appointment_ref": ref,
           "now": datetime.now(UTC).isoformat().replace("+00:00", "Z")}
    with psycopg.connect(b3.runtime_conninfo(inst), autocommit=True) as conn:
        conn.execute("SET ROLE haloflow_runtime")
        with conn.transaction():
            conn.execute("SELECT set_config('app.tenant_id', %s, true)",
                         (str(inst.state["tenant_id"]),))
            conn.execute(sql.SQL("SELECT {}.m05_vb_late_receive(%s::jsonb)").format(
                sql.Identifier(inst.schema)), (json.dumps(cmd),))


# ------------------------------------------------------- delta-2 D1: yielding bounded waits
# The running lifespan's own `recover` / `late` loop (run_loop steps at once, then on its
# cadence) may claim the item the row drives with `run_once`; whichever claimant wins, the
# row's observable is the resolution. The wait YIELDS to the event loop between reads (a
# synchronous sleep would starve a same-loop claimant), targets one exact row, and fails
# when the bound passes. COMPLETION_S is a test allowance, not a runtime recovery SLA.

COMPLETION_S = 30.0


async def _await_value(read: Any, want: Any, what: str, timeout: float = COMPLETION_S) -> None:
    deadline = time.monotonic() + timeout
    while True:
        got = read()
        if got == want:
            return
        if time.monotonic() >= deadline:
            raise AssertionError(f"{what}: {want!r} not reached within {timeout} s (last {got!r})")
        await asyncio.sleep(0.05)


def _op_state(inst: b3.Install, op_id: str) -> Any:
    rows = inst.admin(f"SELECT state FROM {inst.schema}.m05_vb_operations"
                      " WHERE op_id = %s::uuid", (op_id,))
    return rows[0][0] if rows else None


def _obs_status(inst: b3.Install, ref: str) -> Any:
    rows = inst.admin(f"SELECT status FROM {inst.schema}.m05_vb_late_observations"
                      " WHERE appointment_ref = %s", (ref,))
    return rows[0][0] if len(rows) == 1 else rows


async def _await_op_state(inst: b3.Install, op_id: str, want: str) -> None:
    await _await_value(lambda: _op_state(inst, op_id), want, f"op {op_id} state")


async def _await_obs_status(inst: b3.Install, ref: str, want: str) -> None:
    await _await_value(lambda: _obs_status(inst, ref), want, f"observation {ref} status")


def test_cp7b_taint_d1_wait_yields_to_same_loop_claimant() -> None:
    """D1 helper, background-claim path: the value is set by ANOTHER task on the same event loop
    after the wait has started; the yielding wait lets it run and returns (a synchronous sleep
    loop would never let that task run)."""
    box = {"v": "WRITTEN"}

    async def claimant() -> None:
        await asyncio.sleep(0.2)
        box["v"] = "UNRESOLVED"

    async def main() -> float:
        t = asyncio.create_task(claimant())
        t0 = time.monotonic()
        await _await_value(lambda: box["v"], "UNRESOLVED", "box", timeout=5)
        await t
        return time.monotonic() - t0

    assert 0.15 < asyncio.run(main()) < 2.0


def test_cp7b_taint_d1_wait_explicit_path_returns_at_once() -> None:
    """D1 helper, explicit run_once path: the value is already reached; no wait."""

    async def main() -> float:
        t0 = time.monotonic()
        await _await_value(lambda: "UNRESOLVED", "UNRESOLVED", "box", timeout=5)
        return time.monotonic() - t0

    assert asyncio.run(main()) < 0.05


def test_cp7b_taint_d1_wait_noncompletion_fails_bounded() -> None:
    """D1 helper, negative control: a value that never arrives fails at the bound."""

    async def main() -> None:
        await _await_value(lambda: "WRITTEN", "UNRESOLVED", "box", timeout=0.3)

    t0 = time.monotonic()
    with pytest.raises(AssertionError, match="not reached within 0.3 s"):
        asyncio.run(main())
    assert time.monotonic() - t0 < 2.0


# ------------------------------------------------------------------------ rows

def test_cp7b_taint_foreign_booked_slot_answers(pg: s.PgCluster, tmp_path: Path) -> None:
    """4.3 answers for a foreign VERIFIED booking, and the own-lifespan controls."""
    inst = _install(pg, tmp_path)
    c = importlib.import_module("haloflow.m05.vb_contract")

    async def body() -> None:
        l1, a, reply = await _first_lifespan(inst, "tt-a1")
        assert reply["kind"] == "OP_BOOKED", reply
        ((_op, state, _w, ref_a, _sid, _slot),) = _ops(inst)
        assert state == "VERIFIED" and ref_a
        async with e4.running(inst, profile="voice", app_name="tt-a2") as (lc, _app):
            d = Drive(inst, lc)
            assert lc.voice.lifespan != l1
            await _assert_slot_tainted(d, a)
            b = d.binding()
            got = await lc.voice.adapter.get_appointment(b, ref_a)
            assert got == c.Unknown("simulator_restarted"), got
            if d.profile() == "athena-sim":
                got = await lc.voice.adapter.get_appointment(b, a["slot_ref"])
                assert got == c.Unknown("simulator_restarted"), got
            got = await lc.voice.adapter.get_appointment(b, f"APPT-{CLINIC}-{l1}-0001")
            assert got == c.Unknown("simulator_restarted"), got
            p1 = _m("vb_fixtures").PATIENTS["P1"]
            start, end = _t(a["start_utc"]), _t(a["end_utc"])
            overlap = c.Window(start + timedelta(minutes=1), end + timedelta(hours=1))
            got = await lc.voice.adapter.list_patient_appointments(b, p1, overlap)
            assert isinstance(got, c.Unknown), got
            clear = c.Window(end, end + timedelta(hours=1))           # touches, no overlap
            got = await lc.voice.adapter.list_patient_appointments(b, p1, clear)
            assert got == [], got
            # own-lifespan controls: the successor's own booking is NOT tainted
            sid, offers = await d.offers("P2")
            own = next(o for o in offers if o["slot_ref"] != a["slot_ref"])
            r = await d.book(sid, own)
            assert r["kind"] == "OP_BOOKED", r
            (own_ref,) = [op[3] for op in _ops(inst) if op[2] == lc.voice.worker_id]
            got = await lc.voice.adapter.get_appointment(b, own_ref)
            assert isinstance(got, c.Appointment), got
            if d.profile() == "athena-sim":
                st = await lc.voice.adapter.read_slot(b, own["slot_ref"])
                assert st.kind is c.SlotStateKind.OCCUPIED, st
            p2 = _m("vb_fixtures").PATIENTS["P2"]
            got = await lc.voice.adapter.list_patient_appointments(
                b, p2, c.Window(_t(own["start_utc"]), _t(own["end_utc"])))
            assert isinstance(got, list) and len(got) == 1, got

    asyncio.run(body())


@pytest.mark.parametrize(("arm", "state"), [("", "VERIFIED"),
                                            ("error_before_write", "UNRESOLVED"),
                                            ("validation_error", "FAILED")],
                         ids=["verified", "unresolved", "failed"])
def test_cp7b_taint_selection_any_state(pg: s.PgCluster, tmp_path: Path, arm: str,
                                        state: str) -> None:
    """4.3 any state / any ref: a foreign op of each terminal class (NULL-ref UNRESOLVED is
    terminal at the FIRST start) taints its slot; a different caller cannot obtain or book it."""
    inst = _install(pg, tmp_path)

    async def body() -> None:
        _l1, a, _reply = await _first_lifespan(inst, f"tt-b1{state[0]}", arm=arm)
        ((_op, got_state, _w, ref, _sid, slot),) = _ops(inst)
        assert got_state == state and slot == a["slot_ref"]
        if state != "VERIFIED":
            assert ref is None                         # the NULL-ref cases
        async with e4.running(inst, profile="voice", app_name=f"tt-b2{state[0]}") as (lc, _a):
            await _assert_slot_tainted(Drive(inst, lc), a)

    asyncio.run(body())


def test_cp7b_taint_crash_after_write_recovery_then_second_restart(
        pg: s.PgCluster, tmp_path: Path) -> None:
    """8 R1: process death after the adapter write and before B2 leaves a foreign INTENT; the
    successor taints the slot, its R resolves the op to UNRESOLVED (write_unconfirmed_ambiguous),
    and a SECOND restart still taints the slot."""
    inst = _install(pg, tmp_path)
    dead, a = _crashed_lifespan(inst, "tt-c1", "write")
    ((op_id, state, worker, ref, _sid, slot),) = _ops(inst)
    assert (state, worker, ref, slot) == ("INTENT", dead, None, a["slot_ref"])
    _age_lease(inst, op_id)

    async def body() -> None:
        async with e4.running(inst, profile="voice", app_name="tt-c2") as (lc, _app):
            await _assert_slot_tainted(Drive(inst, lc), a)
            await lc.voice.run_once("recover")
            await _await_op_state(inst, op_id, "UNRESOLVED")   # D1: either claimant
            assert _ops(inst)[0][1] == "UNRESOLVED"
            assert _items(inst, op_id) == ["write_unconfirmed_ambiguous"]
        async with e4.running(inst, profile="voice", app_name="tt-c3") as (lc, _app):
            await _assert_slot_tainted(Drive(inst, lc), a)

    asyncio.run(body())


def test_cp7b_taint_r_foreign_written_readback(pg: s.PgCluster, tmp_path: Path) -> None:
    """4.3 effects: a foreign WRITTEN op (death at its first read-back) -> R's read-back through
    the tainted adapter is Unknown -> write_unconfirmed_readback; the slot stays tainted."""
    inst = _install(pg, tmp_path)
    dead, a = _crashed_lifespan(inst, "tt-d1", "readback")
    ((op_id, state, worker, ref, _sid, _slot),) = _ops(inst)
    assert (state, worker) == ("WRITTEN", dead) and ref
    _age_lease(inst, op_id)

    async def body() -> None:
        async with e4.running(inst, profile="voice", app_name="tt-d2") as (lc, _app):
            await lc.voice.run_once("recover")
            await _await_op_state(inst, op_id, "UNRESOLVED")   # D1: either claimant
            assert _ops(inst)[0][1] == "UNRESOLVED"
            assert _items(inst, op_id) == ["write_unconfirmed_readback"]
            await _assert_slot_tainted(Drive(inst, lc), a)

    asyncio.run(body())


def test_cp7b_taint_late_observation_refs_pending_and_processed(
        pg: s.PgCluster, tmp_path: Path) -> None:
    """4.3 observations: BOOKED observation refs of foreign ops are tainted in BOTH statuses."""
    inst = _install(pg, tmp_path)
    c = importlib.import_module("haloflow.m05.vb_contract")
    processed, pending = "OBS-REF-PROCESSED-1", "OBS-REF-PENDING-1"

    async def body() -> None:
        async with e4.running(inst, profile="voice", app_name="tt-e1") as (lc, _app):
            d = Drive(inst, lc)
            sid, offers = await d.offers("P1")
            assert (await d.book(sid, offers[0]))["kind"] == "OP_BOOKED"
            (op,) = _ops(inst)
            _late_receive(inst, op, processed)
            await lc.voice.run_once("late")
            await _await_obs_status(inst, processed, "PROCESSED")   # D1: either claimant
        _late_receive(inst, op, pending)
        status = dict(inst.admin(f"SELECT appointment_ref, status FROM {inst.schema}"
                                 ".m05_vb_late_observations WHERE kind = 'BOOKED'"))
        assert status == {processed: "PROCESSED", pending: "PENDING"}, status
        async with e4.running(inst, profile="voice", app_name="tt-e2") as (lc, _app):
            b = Drive(inst, lc).binding()
            for ref in (processed, pending):
                got = await lc.voice.adapter.get_appointment(b, ref)
                assert got == c.Unknown("simulator_restarted"), (ref, got)

    asyncio.run(body())


def test_cp7b_taint_obs_own_lifespan_not_tainted(pg: s.PgCluster, tmp_path: Path) -> None:
    """Delta-2 D3 (design 4.3, the observation branch's origin predicate): a BOOKED late
    observation of the READING lifespan's own op is not in its taint; a foreign op's is.
    Both refs are observation-only (never written to any simulator, not a generic ref, not a
    slot ref, not an op appointment_ref), so only the observation branch can select them.
    Oracles: the fresh taint set, and get_appointment on the neutral ref (own: the simulator's
    NotFound; foreign: Unknown(simulator_restarted)). Mutant obs-origin (predicate dropped) puts
    the own ref in the taint -> Unknown instead of NotFound."""
    c = importlib.import_module("haloflow.m05.vb_contract")
    foreign_ref, own_ref = "OBS-FOREIGN-NEUTRAL-1", "OBS-OWN-NEUTRAL-1"

    async def body() -> None:
        async with e4.running(inst, profile="voice", app_name="tt-g1") as (lc, _app):
            d = Drive(inst, lc)
            sid, offers = await d.offers("P1")
            assert (await d.book(sid, offers[0]))["kind"] == "OP_BOOKED"
        (f_op,) = _ops(inst)
        _late_receive(inst, f_op, foreign_ref)          # foreign (to the next lifespan) BOOKED obs
        async with e4.running(inst, profile="voice", app_name="tt-g2") as (lc, _app):
            d = Drive(inst, lc)
            sid, offers = await d.offers("P2")
            assert (await d.book(sid, offers[0]))["kind"] == "OP_BOOKED"
            own = [op for op in _ops(inst) if op[0] != f_op[0]]
            assert len(own) == 1 and own[0][2] == lc.voice.worker_id, own
            _late_receive(inst, own[0], own_ref)        # own BOOKED obs, real LR gateway
            # isolation: neither ref is selectable by any other taint rule
            op_refs = {op[3] for op in _ops(inst)}
            slot_refs = {o["slot_ref"] for o in offers} | {op[5] for op in _ops(inst)}
            b = d.binding()
            for ref in (foreign_ref, own_ref):
                assert ref not in op_refs, ref           # not via the op branch
                assert not ref.startswith("APPT-"), ref  # not a generic ref (foreign-ref rule)
                assert ref not in slot_refs, ref         # not a slot (canonical-slot rule)
            ts = await lc.voice.taint_read()
            assert ts is not None
            assert foreign_ref in ts.refs                # control: foreign obs selected
            assert own_ref not in ts.refs                # own obs not selected
            got_foreign = await lc.voice.adapter.get_appointment(b, foreign_ref)
            assert got_foreign == c.Unknown("simulator_restarted"), got_foreign
            got_own = await lc.voice.adapter.get_appointment(b, own_ref)
            assert isinstance(got_own, c.NotFound), got_own

    inst = _install(pg, tmp_path)
    asyncio.run(body())


READ_FAILURE_OPS = ("search_open_slots", "read_slot", "get_appointment",
                    "list_patient_appointments", "book")


@pytest.mark.parametrize("op", READ_FAILURE_OPS)
def test_cp7b_taint_read_failure_unknown_classes(pg: s.PgCluster, tmp_path: Path,
                                                 op: str) -> None:
    """4.3 / 3.4, one independent start per adapter operation: a failing in-call taint read (the
    retained `taint` backend terminated) answers the operation's Unknown class (search Unknown,
    never a partial list; read_slot UNKNOWN; get_appointment / list Unknown; book GENERIC with
    no simulator write and no WRITTEN op). Lazy reconnect (3.4): the failed connection is
    disposed and the NEXT read reconnects; the failing call is NOT required to reconnect. A
    successful read control then observes a NEW taint backend, which is killed and the same
    operation fails the same way again (a second cycle). Final control: a real booking."""
    inst = _install(pg, tmp_path)
    c = importlib.import_module("haloflow.m05.vb_contract")
    app = f"tt-f-{READ_FAILURE_OPS.index(op)}"

    async def body() -> None:
        async with e4.running(inst, profile="voice", app_name=app) as (lc, _app):
            d = Drive(inst, lc)
            b = d.binding()
            sid, offers = await d.offers("P1")       # availability -> a taint read succeeded
            x = offers[0]
            taint_app = f"{app}/v{lc.voice.lifespan}/taint"
            visit = b.visit(x["visit_type_id"])
            window = c.Window(_t(x["start_utc"]), _t(x["end_utc"]))
            p1 = _m("vb_fixtures").PATIENTS["P1"]

            def kill() -> int:
                """Terminate the ONE live retained taint backend; returns its pid."""
                pids = b3.backends(inst, taint_app)
                assert len(pids) == 1, ("expected one live retained taint backend", pids)
                assert s.terminate_backend(inst.c, pids[0])
                s.wait_for(lambda: b3.backends(inst, taint_app) == [], 30)
                return pids[0]

            async def failing_call() -> None:
                ops_before = _ops(inst)
                active_before = _active(lc.voice)
                got: Any
                if op == "search_open_slots":
                    got = await lc.voice.adapter.search_open_slots(b, visit, window)
                    assert isinstance(got, c.Unknown), got          # never a partial list
                elif op == "read_slot":
                    got = await lc.voice.adapter.read_slot(b, x["slot_ref"])
                    assert got.kind is c.SlotStateKind.UNKNOWN, got
                elif op == "get_appointment":
                    got = await lc.voice.adapter.get_appointment(b, "APPT-none")
                    assert isinstance(got, c.Unknown), got
                elif op == "list_patient_appointments":
                    got = await lc.voice.adapter.list_patient_appointments(b, p1, window)
                    assert isinstance(got, c.Unknown), got
                else:
                    got = await lc.voice.adapter.book(b, x["slot_ref"], p1, visit,
                                                      uuid.uuid4().hex)
                    assert got.kind is c.BookRawKind.GENERIC, got
                assert _active(lc.voice) == active_before               # no simulator write
                assert _ops(inst) == ops_before                         # no op row, no WRITTEN
                assert not [o for o in _ops(inst) if o[1] == "WRITTEN"]

            async def reconnect_control() -> int:
                """A successful read on the next call (lazy reconnect); returns the new pid."""
                got = await lc.voice.adapter.search_open_slots(b, visit, window)
                assert isinstance(got, list), got
                assert x["slot_ref"] in {sl.slot_ref for sl in got}, got
                pids = b3.backends(inst, taint_app)
                assert len(pids) == 1, ("the next read must leave one retained backend", pids)
                return pids[0]

            first = kill()
            await failing_call()
            second = await reconnect_control()
            assert second != first, (first, second)                 # a NEW backend
            assert kill() == second
            await failing_call()                                    # the same class again
            third = await reconnect_control()
            assert third not in (first, second), (first, second, third)
            # final control: the slot is bookable through the real ingress
            r = await d.book(sid, x)
            assert r["kind"] == "OP_BOOKED", r
            assert _key(x) in _active(lc.voice)

    asyncio.run(body())


def test_cp7b_taint_malformed_canonical_midrun_unknown(pg: s.PgCluster, tmp_path: Path) -> None:
    """4.3: a malformed foreign canonical makes the read malformed -> the Unknown classes mid-run
    (book GENERIC, no write); search answers Unknown, never a partial list."""
    inst = _install(pg, tmp_path)
    c = importlib.import_module("haloflow.m05.vb_contract")

    async def body() -> None:
        await _first_lifespan(inst, "tt-g1")
        async with e4.running(inst, profile="voice", app_name="tt-g2") as (lc, _app):
            d = Drive(inst, lc)
            b = d.binding()
            sid, offers = await d.offers("P2")
            x = offers[0]
            inst.admin(f"UPDATE {inst.schema}.m05_vb_operations SET canonical = %s"
                       " WHERE origin_worker <> %s", ('["vb1-c1"]', lc.voice.worker_id))
            visit = b.visit(x["visit_type_id"])
            window = c.Window(_t(x["start_utc"]), _t(x["end_utc"]))
            got: Any = await lc.voice.adapter.search_open_slots(b, visit, window)
            assert isinstance(got, c.Unknown), got
            before = _active(lc.voice)
            p2 = _m("vb_fixtures").PATIENTS["P2"]
            got = await lc.voice.adapter.book(b, x["slot_ref"], p2, visit, uuid.uuid4().hex)
            assert got.kind is c.BookRawKind.GENERIC, got
            assert _active(lc.voice) == before
            r = await d.book(sid, x)
            assert r["kind"] != "OP_BOOKED", r

    asyncio.run(body())


def test_cp7b_taint_initial_read_failure_refuses_start(pg: s.PgCluster, tmp_path: Path) -> None:
    """4.3: the initial taint read must succeed; a malformed foreign canonical refuses the start
    with VOICE_TAINT_UNAVAILABLE, and the refused start leaves K_V free (a later start, after
    the fixture is undone, succeeds)."""
    inst = _install(pg, tmp_path)
    errors = _m("errors")

    async def body() -> None:
        await _first_lifespan(inst, "tt-h1")
        ((op_id, _s, _w, _r, _sid, _slot),) = _ops(inst)
        (good,) = inst.admin(f"SELECT canonical FROM {inst.schema}.m05_vb_operations"
                             " WHERE op_id = %s::uuid", (op_id,))[0]
        inst.admin(f"UPDATE {inst.schema}.m05_vb_operations SET canonical = %s"
                   " WHERE op_id = %s::uuid", ("not json", op_id))
        lc = e4.lifecycle(inst, profile="voice", app_name="tt-h2")
        with pytest.raises(errors.SyntheticRefused) as e:
            await lc.start()
        assert e.value.code == "VOICE_TAINT_UNAVAILABLE"
        assert lc.state != "RUNNING"
        inst.admin(f"UPDATE {inst.schema}.m05_vb_operations SET canonical = %s"
                   " WHERE op_id = %s::uuid", (good, op_id))
        async with e4.running(inst, profile="voice", app_name="tt-h3") as (lc3, _app):
            assert lc3.state == "RUNNING"

    asyncio.run(body())
