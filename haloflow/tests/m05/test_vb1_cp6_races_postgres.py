"""SUPPLEMENTAL CP6 evidence, part B: concurrency and lock-order rows (NOT a frozen VB1 test).
SYNTHETIC ONLY.

Written and frozen BEFORE the CP6 product change. Governing (later supersedes earlier where it
says so): design claude_vb1-cp6-design (base), v1r1 (sections 1, 2), v1r2 (sections 1-5), v1r3
(F2 P4 protocol, P5 fixture, harness pins), and the Codex rulings codex_vb1-cp6-design-v1r1 /
-v1r2 / -v1r3-review (v1r3 pins 3 and 4 are binding). Part A (non-race rows) is
test_vb1_cp6_supplemental_postgres.py; nothing is imported from it.

Rows: W1-W3 (explicit targets MUST wait, then re-evaluate), N1-N3 (null targets must NOT wait),
RR (two explicit recover_claim), P1-P5 (LR / LP-finish lock-order proof rows, v1r2 3 + v1r3).

Harness rules (Codex v1r2 'freeze pins', v1r3 pins 3-4), enforced by `_Rig` / `_Part`:
- every participant is its own connection in an EXPLICIT transaction (BEGIN, no automatic
  commit on return) driven from one worker thread; runtime-role participants call the REAL
  generated SECURITY DEFINER gateways (FKs active); the owner role is used only for setup,
  the hook-row holder (HOOK) and the NOWAIT probe (PROBE);
- every participant runs with lock_timeout 20 s and statement_timeout 30 s; every barrier is a
  bounded poll of pg_blocking_pids (<= 5 s at 50 ms); every await is bounded (10 s);
- a barrier that is not reached raises AssertionError("BARRIER-NOT-REACHED: <edge>") from the
  row itself; a bounded await that expires raises "UNREACHED-WAIT: ..."; both are kept apart from
  behavioural failures. A participant that FINISHED before its barrier is reported first with its
  own result (e.g. the CP6 skeleton error), never as BARRIER-NOT-REACHED;
- explicit transactions are committed in the documented order; no row awaits a statement whose
  blocker is waiting for that same await (the settle loop commits each participant as soon as its
  statement returns);
- cleanup (`_Rig.close`, always run) first cancels every running statement, settles it (bounded;
  pg_terminate_backend as the last resort), and only then rolls back and closes the connections.
  Cleanup never decides an outcome;
- W rows use the waiting barrier; N rows never do (Codex v1r1 R2/Q7): they assert completion
  within the bound and that the call never appeared in pg_blocking_pids.

RED at e0c1062: the six CP6 gateways answer P0001 'VB1 skeleton' at once. Every row reaches its
first CP6 gateway call before any CP6-dependent barrier and fails with "<participant> failed:
('error', 'P0001', 'VB1 skeleton')" (the barrier helper checks a finished participant's result
first).

Result shapes used beyond part A: R `{"claimed": false}` exactly (no ids); SW abandon
`{"abandoned": false}` exactly; LR duplicate delivery `{"terminal": false}`; LP-claim not
claimed: `claimed` false with an int `aged_pending` and no `obs_id`. H1 / H2 / F-ok / F-unres
shapes are the accepted CP2-CP5 ones.
"""

from __future__ import annotations

import concurrent.futures as cf
import contextlib
import hashlib
import json
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, Final

import psycopg
import pytest
import sa_support as sa
import test_vb1_postgres as base
import vb1_support as v
import vb1_world as w
from psycopg import sql

from haloflow.m05.vb_commands import COMMAND_KEYS

install, sim, clock, run = base.install, base.sim, base.clock, base.run

pytestmark = pytest.mark.postgres

A: Final = v.CLINIC_A
NOW: Final = w.NOW
#: barrier poll bound and interval (Codex v1r3 pin 3: shorter than lock / statement timeouts)
BARRIER_SECONDS: Final = 5.0
POLL_SECONDS: Final = 0.05
#: bounded await of a participant's statement (P1: 'each bounded by 10 s')
AWAIT_SECONDS: Final = 10.0
#: bounded settle of a cancelled statement during cleanup
CLEANUP_SECONDS: Final = 10.0

GW_FOK: Final = "m05_vb_book_finalize_ok"
GW_FUNRES: Final = "m05_vb_book_finalize_unresolved"
GW_H1: Final = "m05_vb_handoff_request"
GW_H2: Final = "m05_vb_handoff_process"
GW_R: Final = "m05_vb_recover_claim"
GW_LR: Final = "m05_vb_late_receive"
GW_LC: Final = "m05_vb_late_claim"
GW_LF: Final = "m05_vb_late_finish"
GW_SA: Final = "m05_vb_sweep_abandon"
NONE_FOUND: Final = "write_unconfirmed_none_found"
LATE_WRITE: Final = "late_write_after_resolution"
STAFF: Final = "staff_request"

#: the v1r2 section 2 pause anchor: the hook row of LR, held FOR UPDATE by the owner (HOOK)
HOOK_FOR_UPDATE: Final = ("SELECT gateway FROM {schema}.m05_vb_test_hooks WHERE gateway = %s"
                          " FOR UPDATE")
#: v1r3 P5 probe statement: schema-qualified table, the real column obs_id
NOWAIT_PROBE: Final = ("SELECT 1 FROM {schema}.m05_vb_late_observations WHERE obs_id = %s"
                       " FOR UPDATE NOWAIT")
#: F-unres's own session writes (vb_units _FINALIZE_UNRESOLVED_BODY)
FUNRES_SESSION_WRITES: Final = frozenset({"status", "active_op_id", "handoff_done",
                                          "outcome_mode", "finalized_at", "last_activity_at"})
FINALIZER_OP_WRITES: Final = frozenset({"state", "response_json", "terminal_at"})

Res = tuple[Any, ...]
Query = bytes | sql.SQL | sql.Composed


@pytest.fixture
def world(install: v.VB1Install) -> w.World:
    return w.build_world(install)


# --- participants and the observer ---------------------------------------------------------------


class _Part:
    """One participant: its own connection (runtime role unless `runtime=False`, then the owner
    role), lock_timeout 20 s, statement_timeout 30 s, an EXPLICIT open transaction, and one
    worker thread that runs its statements. Results are ('ok', rows) or
    ('error', sqlstate, message_primary)."""

    def __init__(self, inst: v.VB1Install, name: str, *, runtime: bool) -> None:
        self.inst, self.name = inst, name
        self.conn: psycopg.Connection[Any] = psycopg.connect(
            inst.ids.logins[sa.RUNTIME] if runtime else inst.ids.admin, autocommit=True)
        self.ex = cf.ThreadPoolExecutor(1, thread_name_prefix=f"cp6b-{name}")
        self.fut: cf.Future[Res] | None = None
        self.what = ""
        self.conn.execute(sql.SQL("SET ROLE {}").format(
            sql.Identifier(sa.RUNTIME if runtime else v.OWNER)))
        self.conn.execute("SET lock_timeout = '20s'")
        self.conn.execute("SET statement_timeout = '30s'")
        row = self.conn.execute("SELECT pg_backend_pid()").fetchone()
        assert row is not None
        self.pid = int(row[0])
        self.conn.execute("BEGIN")
        if runtime:
            self.conn.execute("SELECT set_config('app.tenant_id', %s, true)", (inst.tenant_id,))

    def _run(self, query: Query, params: tuple[Any, ...]) -> Res:
        try:
            cur = self.conn.execute(query, params)
            return ("ok", cur.fetchall() if cur.description else [])
        except psycopg.Error as error:
            return ("error", error.sqlstate, error.diag.message_primary)

    def start(self, query: Query, params: tuple[Any, ...], what: str) -> None:
        assert not self.running(), f"{self.name} is busy with {self.what}"
        self.what = what
        self.fut = self.ex.submit(self._run, query, params)

    def start_gw(self, gateway: str, command: dict[str, Any]) -> None:
        assert set(command) == set(COMMAND_KEYS[gateway]), (gateway, sorted(command))
        query = sql.SQL("SELECT {}.{}(%s::jsonb)").format(sql.Identifier(self.inst.schema),
                                                          sql.Identifier(gateway))
        self.start(query, (json.dumps(command),), gateway)

    def start_sql(self, text: str, params: tuple[Any, ...]) -> None:
        self.start(text.replace("{schema}", self.inst.schema).encode(), params, text)

    def running(self) -> bool:
        return self.fut is not None and not self.fut.done()

    def done(self) -> bool:
        return self.fut is not None and self.fut.done()

    def result(self, timeout: float = AWAIT_SECONDS) -> Res:
        assert self.fut is not None, f"{self.name} has no statement"
        try:
            return self.fut.result(timeout)
        except cf.TimeoutError:
            raise AssertionError(f"UNREACHED-WAIT: {self.name} ({self.what}) did not return"
                                 f" within {timeout}s") from None

    def call_gw(self, gateway: str, command: dict[str, Any]) -> Res:
        self.start_gw(gateway, command)
        return self.result()

    def call_sql(self, text: str, params: tuple[Any, ...] = ()) -> Res:
        self.start_sql(text, params)
        return self.result()

    def commit(self) -> None:
        self.start(sql.SQL("COMMIT"), (), "COMMIT")
        res = self.result()
        assert res[0] == "ok", f"{self.name} COMMIT: {res}"

    def rollback(self) -> None:
        self.start(sql.SQL("ROLLBACK"), (), "ROLLBACK")
        res = self.result()
        assert res[0] == "ok", f"{self.name} ROLLBACK: {res}"

    def cancel(self) -> None:
        with contextlib.suppress(Exception):
            self.conn.cancel_safe(timeout=5.0)

    def settle(self, timeout: float) -> None:
        if self.fut is not None:
            with contextlib.suppress(Exception):
                self.fut.result(timeout)

    def close(self) -> None:
        if not self.running():
            with contextlib.suppress(Exception):
                self.conn.execute("ROLLBACK")
        with contextlib.suppress(Exception):
            self.conn.close()
        self.ex.shutdown(wait=False)


def _value(res: Res, who: str) -> dict[str, Any]:
    """The jsonb object a gateway call returned; any error (the CP6 skeleton included) fails
    here with the participant's own result."""
    if res[0] != "ok":
        raise AssertionError(f"{who} failed: {res}")
    rows = res[1]
    assert len(rows) == 1, (who, rows)
    value = rows[0][0]
    assert isinstance(value, dict), f"{who} returned {value!r}, expected a jsonb object"
    return value


class _Rig:
    """The participants of one row plus an observer connection (admin) for pg_blocking_pids and
    pg_locks. Used as a context manager: `close` always runs (cancel -> settle -> rollback ->
    close)."""

    def __init__(self, inst: v.VB1Install) -> None:
        self.inst = inst
        self.parts: list[_Part] = []
        self.obs: psycopg.Connection[Any] = psycopg.connect(inst.ids.admin, autocommit=True)

    def __enter__(self) -> _Rig:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def part(self, name: str, *, runtime: bool = True) -> _Part:
        p = _Part(self.inst, name, runtime=runtime)
        self.parts.append(p)
        return p

    def names(self, pids: set[int]) -> list[str]:
        by_pid = {p.pid: p.name for p in self.parts}
        return sorted(by_pid.get(pid, f"pid{pid}") for pid in pids)

    def blockers(self, p: _Part) -> set[int]:
        row = self.obs.execute("SELECT pg_blocking_pids(%s)", (p.pid,)).fetchone()
        return {int(x) for x in (row[0] if row is not None else [])}

    def ungranted(self, p: _Part) -> list[tuple[Any, ...]]:
        return list(self.obs.execute(
            "SELECT locktype, relation::regclass::text, mode, transactionid::text FROM"
            " pg_catalog.pg_locks WHERE pid = %s AND NOT granted", (p.pid,)).fetchall())

    def _finished(self, p: _Part, edge: str) -> None:
        res = p.result(0)
        if res[0] == "error":
            raise AssertionError(f"{p.name} failed before the barrier {edge}: {res}")
        raise AssertionError(f"{p.name} completed without waiting ({edge}): {res}")

    def until(self, p: _Part, edge: str, cond: Callable[[], bool]) -> None:
        """Bounded poll (<= 5 s at 50 ms) while `p` keeps running until `cond()` holds. A
        finished `p` is reported with its own result first."""
        deadline = time.monotonic() + BARRIER_SECONDS
        while True:
            if p.done():
                self._finished(p, edge)
            if cond() and not p.done():
                return
            if time.monotonic() >= deadline:
                if p.done():
                    self._finished(p, edge)
                raise AssertionError(f"BARRIER-NOT-REACHED: {edge} (blocked by"
                                     f" {self.names(self.blockers(p))})")
            time.sleep(POLL_SECONDS)

    def barrier(self, p: _Part, want: list[_Part], edge: str) -> None:
        """pg_blocking_pids(p) == exactly the pids of `want`."""
        pids = {x.pid for x in want}
        self.until(p, edge, lambda: self.blockers(p) == pids)

    def prompt(self, p: _Part, what: str) -> Res:
        """N rows (non-waiting): `p` must finish within the bound and never appear in
        pg_blocking_pids. Not a barrier: no wait is a success prerequisite."""
        deadline = time.monotonic() + BARRIER_SECONDS
        seen: list[list[str]] = []
        while not p.done():
            b = self.blockers(p)
            if b:
                seen.append(self.names(b))
            if time.monotonic() >= deadline and not p.done():
                raise AssertionError(f"NON-WAITING VIOLATED: {what} still running after"
                                     f" {BARRIER_SECONDS}s (blocked by {self.names(b)})")
            time.sleep(POLL_SECONDS)
        res = p.result(0)
        if res[0] == "ok":
            assert not seen, f"NON-WAITING VIOLATED: {what} appeared blocked: {seen}"
        return res

    def settle(self, ps: list[_Part]) -> tuple[dict[str, Res], list[str]]:
        """Await the running statements of `ps` (bounded); each one is committed (success) or
        rolled back (error) AS SOON AS it returns, so no await depends on a later commit.
        Returns the outcomes and the completion order."""
        pending = list(ps)
        out: dict[str, Res] = {}
        order: list[str] = []
        deadline = time.monotonic() + AWAIT_SECONDS
        while pending:
            for p in list(pending):
                if p.done():
                    res = p.result(0)
                    out[p.name] = res
                    order.append(p.name)
                    pending.remove(p)
                    if res[0] == "ok":
                        p.commit()
                    else:
                        p.rollback()
            if pending:
                if time.monotonic() >= deadline:
                    raise AssertionError(f"UNREACHED-WAIT: {[p.name for p in pending]} still"
                                         f" running after {AWAIT_SECONDS}s; outcomes {out}")
                time.sleep(POLL_SECONDS)
        return out, order

    def close(self) -> None:
        running = [p for p in self.parts if p.running()]
        for p in running:
            p.cancel()
        for p in running:
            p.settle(CLEANUP_SECONDS)
        for p in self.parts:
            if p.running():
                with contextlib.suppress(Exception):
                    self.obs.execute("SELECT pg_terminate_backend(%s)", (p.pid,))
                p.settle(CLEANUP_SECONDS)
        for p in self.parts:
            p.close()
        with contextlib.suppress(Exception):
            self.obs.close()


# --- setup helpers (owner-role seams, disclosed per row) -----------------------------------------


def _owner(inst: v.VB1Install, statement: str, params: tuple[Any, ...] = ()) -> list[Any]:
    out = v.as_role(inst, v.OWNER, statement, params)
    assert out["outcome"] == "success", out
    return list(out["rows"])


def _row(inst: v.VB1Install, table: str, key: str, value: str) -> dict[str, Any]:
    rows = v.q(inst, f"SELECT to_jsonb(t)::text FROM {{schema}}.{table} t WHERE t.{key} = %s",
               (value,))
    assert len(rows) == 1, (table, value, rows)
    data = json.loads(str(rows[0][0]))
    assert isinstance(data, dict)
    return data


def _op_full(inst: v.VB1Install, op: str) -> dict[str, Any]:
    return _row(inst, "m05_vb_operations", "op_id", op)


def _session_full(inst: v.VB1Install, sid: str) -> dict[str, Any]:
    return _row(inst, "m05_vb_call_sessions", "session_id", sid)


def _changed(before: dict[str, Any], after: dict[str, Any]) -> set[str]:
    return {k for k in set(before) | set(after) if before.get(k) != after.get(k)}


def _parse(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


OBS_COLS: Final = ("obs_id", "kind", "appointment_ref", "status", "attempts", "lease_owner",
                   "lease_until", "evidence", "disposition", "received_at", "processed_at")


def _obs(inst: v.VB1Install, op: str) -> list[dict[str, Any]]:
    rows = v.q(inst, "SELECT obs_id::text, kind, appointment_ref, status, attempts, lease_owner,"
               " lease_until, evidence, disposition, received_at, processed_at FROM"
               " {schema}.m05_vb_late_observations WHERE op_id = %s ORDER BY received_at, obs_id",
               (op,))
    return [dict(zip(OBS_COLS, r, strict=True)) for r in rows]


def _one_obs(inst: v.VB1Install, op: str, obs_id: str) -> dict[str, Any]:
    got = [o for o in _obs(inst, op) if o["obs_id"] == obs_id]
    assert len(got) == 1, (obs_id, got)
    return got[0]


def _own_session(inst: v.VB1Install, status: str, last_activity: datetime) -> str:
    """Owner seam: an idle session of clinic A (no reasons)."""
    sid = str(uuid.uuid4())
    _owner(inst, "INSERT INTO {schema}.m05_vb_call_sessions (session_id, clinic_id,"
           " provider_call_id, line_id, status, patient_ref, handoff_reasons, opened_at,"
           " last_activity_at) VALUES (%s, %s, %s, 'LINE-A1', %s, 'P1', %s, %s, %s)",
           (sid, A, f"cp6b-{sid[:8]}", status, [], last_activity - timedelta(minutes=1),
            last_activity))
    return sid


_FX: Final = w.FIXTURES[A]


def _own_terminal_unresolved(inst: v.VB1Install) -> tuple[str, str]:
    """Owner seam (v1r3 P5 fixture): a terminal UNRESOLVED op from INTENT (stored ref null) on
    its own PENDING_STAFF session, origin worker w1; one owner transaction. Returns (sid, op)."""
    sid, offer_id, op = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    handle = f"cp6b-handle-{uuid.uuid4().hex}"
    canon = w.canonical(_FX, sid, "cp6b-op", handle)
    response = json.dumps({"v": "vb1-r1", "kind": "OP_UNRESOLVED", "op_id": op,
                           "client_op_id": "cp6b-op", "retryable": False,
                           "session_after": "PENDING_STAFF", "callback": None, "text": "cp6b"},
                          separators=(",", ":"))
    w._owner_tx(inst, [
        ("INSERT INTO {schema}.m05_vb_call_sessions (session_id, clinic_id, provider_call_id,"
         " line_id, status, patient_ref, opened_at, last_activity_at, outcome_mode,"
         " finalized_at) VALUES (%s,%s,%s,'LINE-A1','PENDING_STAFF','P1',%s,%s,'SIMULATED',%s)",
         (sid, A, f"cp6b-term-{sid[:8]}", NOW - timedelta(minutes=5),
          NOW - timedelta(minutes=1), NOW - timedelta(minutes=1))),
        ("INSERT INTO {schema}.m05_vb_offers (offer_id, clinic_id, session_id, handle_sha256,"
         " patient_ref, visit_type_id, provider_id, department_id, location_id, slot_ref,"
         " start_utc, end_utc, time_zone, expires_at, created_at) VALUES"
         " (%s,%s,%s,%s,'P1','VT-1',%s,%s,%s,%s,%s,%s,%s,%s,%s)",
         (offer_id, A, sid, v.sha(handle), _FX.provider, _FX.dept, _FX.location, _FX.slot,
          _FX.start, _FX.start + timedelta(minutes=30), _FX.tz, NOW + timedelta(minutes=10),
          NOW - timedelta(minutes=4))),
        ("INSERT INTO {schema}.m05_vb_operations (op_id, clinic_id, session_id, client_op_id,"
         " offer_id, state, origin_worker, canonical, digest, op_ref, appointment_ref,"
         " response_json, terminal_at, book_started_at, created_at) VALUES"
         " (%s,%s,%s,'cp6b-op',%s,'UNRESOLVED','w1',%s,%s,%s,NULL,%s,%s,%s,%s)",
         (op, A, sid, offer_id, canon, hashlib.sha256(canon.encode()).hexdigest(),
          uuid.uuid4().hex, response, NOW - timedelta(minutes=1), NOW - timedelta(minutes=3),
          NOW - timedelta(minutes=3))),
        ("UPDATE {schema}.m05_vb_offers SET consumed_by_op = %s WHERE offer_id = %s",
         (op, offer_id)),
        ("UPDATE {schema}.m05_vb_call_sessions SET last_op_id = %s WHERE session_id = %s",
         (op, sid)),
    ])
    return sid, op


def _own_obs(inst: v.VB1Install, sid: str, op: str, kind: str, ref: str | None,
             received_at: datetime, *, attempts: int = 0, lease_owner: str | None = None,
             lease_until: datetime | None = None) -> str:
    obs = str(uuid.uuid4())
    _owner(inst, "INSERT INTO {schema}.m05_vb_late_observations (obs_id, clinic_id, session_id,"
           " op_id, kind, appointment_ref, received_at, status, attempts, lease_owner,"
           " lease_until) VALUES (%s, %s, %s, %s, %s, %s, %s, 'PENDING', %s, %s, %s)",
           (obs, A, sid, op, kind, ref, received_at, attempts, lease_owner, lease_until))
    return obs


# --- commands (real gateway command shapes, vb_commands.COMMAND_KEYS) ---------------------------


def _h1(world: w.World, sid: str, at: datetime) -> dict[str, Any]:
    return {**w.command(world, GW_H1, A), "session_id": sid, "now": w.iso(at),
            "reason": STAFF}


def _h2(world: w.World, sid: str) -> dict[str, Any]:
    return {**w.command(world, GW_H2, A), "session_id": sid}


def _r(op: str | None, worker: str, at: datetime) -> dict[str, Any]:
    return {"clinic_id": A, "now": w.iso(at), "op_id": op, "worker_id": worker}


def _sa(sid: str | None, at: datetime) -> dict[str, Any]:
    return {"clinic_id": A, "now": w.iso(at), "session_id": sid, "worker_id": "s1",
            "attempt": 1}


def _lr(sid: str, op: str, ref: str, at: datetime) -> dict[str, Any]:
    return {"clinic_id": A, "session_id": sid, "op_id": op, "worker_id": w.WORKER,
            "kind": "BOOKED", "appointment_ref": ref, "now": w.iso(at)}


def _funres(world: w.World, op: str) -> dict[str, Any]:
    return {**w.command(world, GW_FUNRES, A), "op_id": op, "worker_id": w.WORKER,
            "attempt": 1, "cause": NONE_FOUND}


def _fresh_ref(tag: str) -> str:
    return f"APPT-{tag}-{uuid.uuid4().hex[:8]}"


# --- W rows: explicit targets wait, then re-evaluate (v1r1 2.2) ----------------------------------


def test_vb1_cp6_race_w1_recover_claim_waits_on_fok(install: v.VB1Install,
                                                    world: w.World) -> None:
    """CP6 W1 (v1r1 2.2 W1, 2.4; v1r2 5 mutant R-no-postlock-eval; Codex v1r1 R2/Q7). The world's
    WRITTEN op O (leased to w1 until NOW+30 s): F-ok runs as w1 in an open transaction (session
    FOR UPDATE held). recover_claim(explicit O, r1, now NOW+60 s: the lease has expired, so O
    would be eligible without the post-lock evaluation) must wait: pg_blocking_pids(R) == {F-ok}.
    F-ok commits -> R returns exactly {"claimed": false}; O is VERIFIED with only F-ok's writes
    (state, response_json, terminal_at); lease_owner w1 and lease_until unchanged; session
    BOOKED_VERIFIED."""
    me = world.clinics[A]
    sid, op = me.sessions["writ"], me.ops["writ"]
    before = _op_full(install, op)
    with _Rig(install) as rig:
        fok, rc = rig.part("F-ok"), rig.part("R")
        out = _value(fok.call_gw(GW_FOK, w.command(world, GW_FOK, A)), "F-ok")
        assert out.get("outcome") == "VERIFIED", out
        rc.start_gw(GW_R, _r(op, "r1", NOW + timedelta(seconds=60)))
        rig.barrier(rc, [fok], "R -> F-ok (session)")
        fok.commit()
        value = _value(rc.result(), "R")
        rc.commit()
    assert value == {"claimed": False}, f"R claimed a terminal op: {value}"
    after = _op_full(install, op)
    assert _changed(before, after) == FINALIZER_OP_WRITES, _changed(before, after)
    assert (after["state"], after["lease_owner"], after["lease_until"]) == (
        "VERIFIED", w.WORKER, before["lease_until"]), after
    v.assert_session(install, sid, status="BOOKED_VERIFIED")


def test_vb1_cp6_race_w2_abandon_waits_on_h1_then_not_abandoned(install: v.VB1Install,
                                                                 world: w.World) -> None:
    """CP6 W2 (v1r1 2.2 W2; v1r2 4 'W2': H1's command now = the session's last_activity_at - 1 s,
    so H1's refresh leaves the session idle and the PENDING REASON ALONE refuses; Codex v1r1
    'W2 must not be masked'; v1r2 5 mutant abandon-ignores-pending). The world's idle VERIFIED
    session S: H1 (staff_request) runs in an open transaction; sweep_abandon(explicit S, now NOW)
    must wait: pg_blocking_pids(SW) == {H1}. H1 commits -> exactly {"abandoned": false}; S stays
    VERIFIED, last activity = the H1 time (still > 30 min idle), pending {staff_request}. Then the
    real H2 -> PENDING_STAFF with exactly one item (staff_request)."""
    sid = world.clinics[A].sessions["idle"]
    last = _parse(_session_full(install, sid)["last_activity_at"])
    h1_at = last - timedelta(seconds=1)
    assert h1_at < NOW - timedelta(minutes=30), (h1_at, NOW)
    with _Rig(install) as rig:
        h1, sw = rig.part("H1"), rig.part("SW-abandon")
        rec = _value(h1.call_gw(GW_H1, _h1(world, sid, h1_at)), "H1")
        assert rec.get("recorded") is True, rec
        sw.start_gw(GW_SA, _sa(sid, NOW))
        rig.barrier(sw, [h1], "SW abandon -> H1 (session)")
        h1.commit()
        value = _value(sw.result(), "SW abandon")
        sw.commit()
    assert value == {"abandoned": False}, f"abandoned a session with a pending reason: {value}"
    row = _session_full(install, sid)
    assert _parse(row["last_activity_at"]) == h1_at, row
    v.assert_session(install, sid, status="VERIFIED", pending=frozenset({STAFF}))
    out = w.assert_success(v.gw(install, "handoff_process", _h2(world, sid)))
    assert (out.get("status"), out.get("processed"), out.get("items")) == (
        "PENDING_STAFF", True, 1), out
    v.assert_session(install, sid, status="PENDING_STAFF")
    v.assert_items(install, sid, {(STAFF, "")})


def test_vb1_cp6_race_w3_h1_waits_on_abandon_then_item(install: v.VB1Install,
                                                       world: w.World) -> None:
    """CP6 W3 (v1r1 2.2 W3; base 5.6 'abandon first'). sweep_abandon(explicit idle S, now NOW)
    runs in an open transaction -> {"abandoned": true, "session_id": S}. H1 (staff_request,
    now NOW) must wait: pg_blocking_pids(H1) == {SW}. SW commits -> H1 records the reason on the
    terminal session (recorded true, status ABANDONED). The real H2 then inserts exactly one
    item (staff_request); the outcome stays ABANDONED / SIMULATED with finalized_at = NOW; I7
    holds everywhere."""
    sid = world.clinics[A].sessions["idle"]
    with _Rig(install) as rig:
        sw, h1 = rig.part("SW-abandon"), rig.part("H1")
        value = _value(sw.call_gw(GW_SA, _sa(sid, NOW)), "SW abandon")
        assert value.get("abandoned") is True and value.get("session_id") == sid, value
        h1.start_gw(GW_H1, _h1(world, sid, NOW))
        rig.barrier(h1, [sw], "H1 -> SW abandon (session)")
        sw.commit()
        rec = _value(h1.result(), "H1")
        h1.commit()
    assert (rec.get("recorded"), rec.get("status")) == (True, "ABANDONED"), rec
    v.assert_session(install, sid, status="ABANDONED", pending=frozenset({STAFF}))
    out = w.assert_success(v.gw(install, "handoff_process", _h2(world, sid)))
    assert (out.get("status"), out.get("processed"), out.get("items")) == (
        "ABANDONED", True, 1), out
    v.assert_session(install, sid, status="ABANDONED")
    row = _session_full(install, sid)
    assert (row["outcome_mode"], _parse(row["finalized_at"])) == ("SIMULATED", NOW), row
    v.assert_items(install, sid, {(STAFF, "")})
    v.assert_i7_everywhere(install)


# --- N rows: null targets never wait (v1r1 2.3; Codex v1r1 R2/Q7: no barrier prerequisite) -------


def test_vb1_cp6_race_n1_recover_claim_null_skips_locked(install: v.VB1Install,
                                                         world: w.World) -> None:
    """CP6 N1 (v1r1 2.3 N1; base 2.1 null target FOR UPDATE OF s SKIP LOCKED). Owner seam: the
    world's 'book' op lease -> NOW-10 s, so clinic A has two eligible expired ops, 'book' first
    by (lease_until, op_id), then 'exp'. The 'book' session is held FOR UPDATE by a real H1 left
    open. recover_claim(null, r1, NOW) finishes within 5 s, never in pg_blocking_pids, and claims
    'exp' (op_id, session_id, state INTENT; lease r1 until NOW+30 s). A second call while still
    held: exactly {"claimed": false}, also prompt. 'book' unchanged; clinic B unchanged."""
    me = world.clinics[A]
    book_sid, book_op = me.sessions["book"], me.ops["book"]
    exp_sid, exp_op = me.sessions["exp"], me.ops["exp"]
    _owner(install, "UPDATE {schema}.m05_vb_operations SET lease_until = %s WHERE op_id = %s",
           (NOW - timedelta(seconds=10), book_op))
    book_before, b_before = _op_full(install, book_op), w.snapshot(install, v.CLINIC_B)
    with _Rig(install) as rig:
        hold = rig.part("H1-hold")
        _value(hold.call_gw(GW_H1, _h1(world, book_sid, NOW)), "H1 holder")
        r1 = rig.part("R-null-1")
        r1.start_gw(GW_R, _r(None, "r1", NOW))
        first = _value(rig.prompt(r1, "recover_claim(null) #1"), "recover_claim(null) #1")
        r1.commit()
        r2 = rig.part("R-null-2")
        r2.start_gw(GW_R, _r(None, "r2", NOW))
        second = _value(rig.prompt(r2, "recover_claim(null) #2"), "recover_claim(null) #2")
        r2.commit()
        hold.rollback()
    assert first.get("claimed") is True, first
    assert (first.get("op_id"), first.get("session_id"), first.get("state")) == (
        exp_op, exp_sid, "INTENT"), first
    assert second == {"claimed": False}, second
    row = _op_full(install, exp_op)
    assert (row["state"], row["lease_owner"], _parse(row["lease_until"])) == (
        "INTENT", "r1", NOW + timedelta(seconds=30)), row
    assert _op_full(install, book_op) == book_before
    assert w.snapshot(install, v.CLINIC_B) == b_before


def test_vb1_cp6_race_n2_sweep_abandon_null_skips_locked(install: v.VB1Install,
                                                         world: w.World) -> None:
    """CP6 N2 (v1r1 2.3 N2; base 2.6 null target SKIP LOCKED). Two eligible idle sessions in
    clinic A: the world's 'idle' (40 min) and an owner-built VERIFIED one (35 min). 'idle' is
    held FOR UPDATE by a real H1 left open (the candidate order is not pinned by the design, so
    the second call is the order-independent skip proof). sweep_abandon(null, NOW) finishes
    within 5 s, never in pg_blocking_pids, and abandons the other one; a second call while still
    held: exactly {"abandoned": false}, also prompt. 'idle' unchanged; clinic B unchanged."""
    idle = world.clinics[A].sessions["idle"]
    other = _own_session(install, "VERIFIED", NOW - timedelta(minutes=35))
    idle_before, b_before = _session_full(install, idle), w.snapshot(install, v.CLINIC_B)
    with _Rig(install) as rig:
        hold = rig.part("H1-hold")
        _value(hold.call_gw(GW_H1, _h1(world, idle, NOW)), "H1 holder")
        s1 = rig.part("SW-null-1")
        s1.start_gw(GW_SA, _sa(None, NOW))
        first = _value(rig.prompt(s1, "sweep_abandon(null) #1"), "sweep_abandon(null) #1")
        s1.commit()
        s2 = rig.part("SW-null-2")
        s2.start_gw(GW_SA, _sa(None, NOW))
        second = _value(rig.prompt(s2, "sweep_abandon(null) #2"), "sweep_abandon(null) #2")
        s2.commit()
        hold.rollback()
    assert first.get("abandoned") is True and first.get("session_id") == other, first
    assert second == {"abandoned": False}, second
    v.assert_session(install, other, status="ABANDONED")
    assert _session_full(install, idle) == idle_before
    assert w.snapshot(install, v.CLINIC_B) == b_before


def test_vb1_cp6_race_n3_late_claim_null_skips_locked(install: v.VB1Install,
                                                      world: w.World) -> None:
    """CP6 N3 (v1r1 2.3 N3; base 2.3 selection FOR UPDATE SKIP LOCKED by (received_at, id)).
    Owner seam: a PENDING UNKNOWN observation on the world's terminal op, received NOW-60 s, so
    clinic A has two eligible observations: it first, then the world's free CONFLICT one. An
    owner connection holds the first FOR UPDATE (left open). LP-claim(null, s1, NOW) finishes
    within 5 s, never in pg_blocking_pids, and claims the free one (attempts 1, lease s1 until
    NOW+30 s); a second call while still held: claimed false with an int aged_pending and no
    obs_id, also prompt. The held one unchanged; clinic B unchanged."""
    me = world.clinics[A]
    sid, op = me.sessions["term"], me.ops["term"]
    held = _own_obs(install, sid, op, "UNKNOWN", None, NOW - timedelta(seconds=60))
    b_before = w.snapshot(install, v.CLINIC_B)

    def claim(at: datetime) -> dict[str, Any]:
        return {"clinic_id": A, "now": w.iso(at), "obs_id": None, "worker_id": "s1"}

    with _Rig(install) as rig:
        hold = rig.part("OBS-hold", runtime=False)
        got = hold.call_sql("SELECT obs_id::text FROM {schema}.m05_vb_late_observations"
                            " WHERE obs_id = %s FOR UPDATE", (held,))
        assert got == ("ok", [(held,)]), got
        c1 = rig.part("LP-claim-null-1")
        c1.start_gw(GW_LC, claim(NOW))
        first = _value(rig.prompt(c1, "late_claim(null) #1"), "late_claim(null) #1")
        c1.commit()
        c2 = rig.part("LP-claim-null-2")
        c2.start_gw(GW_LC, claim(NOW))
        second = _value(rig.prompt(c2, "late_claim(null) #2"), "late_claim(null) #2")
        c2.commit()
        hold.rollback()
    assert first.get("claimed") is True and first.get("obs_id") == me.obs_free, first
    assert isinstance(first.get("aged_pending"), int), first
    assert second.get("claimed") is False and isinstance(second.get("aged_pending"), int), second
    assert "obs_id" not in second, second
    a = _one_obs(install, op, me.obs_free)
    assert (a["status"], a["attempts"], a["lease_owner"], a["lease_until"]) == (
        "PENDING", 1, "s1", NOW + timedelta(seconds=30)), a
    h = _one_obs(install, op, held)
    assert (h["status"], h["attempts"], h["lease_owner"], h["lease_until"]) == (
        "PENDING", 0, None, None), h
    assert w.snapshot(install, v.CLINIC_B) == b_before


# --- RR: two explicit recover_claim on one expired op (base 4 'R against R', v1r1 6) -------------


def test_vb1_cp6_race_rr_two_explicit_recover_claims_one_claim(install: v.VB1Install,
                                                               world: w.World) -> None:
    """CP6 RR (base 4 'R against R', 5.2; v1r1 6 'R/R on one explicit op: the second waits, then
    claimed false'). The world's expired INTENT op O. R1 (r1) claims O in an open transaction
    (claimed true, op_id O). R2 (r2, same now) must wait: pg_blocking_pids(R2) == {R1}. R1
    commits -> R2 returns exactly {"claimed": false}. Exactly one claim: O INTENT, lease r1
    until NOW+30 s; session unchanged."""
    me = world.clinics[A]
    sid, op = me.sessions["exp"], me.ops["exp"]
    session_before = _session_full(install, sid)
    with _Rig(install) as rig:
        r1, r2 = rig.part("R1"), rig.part("R2")
        first = _value(r1.call_gw(GW_R, _r(op, "r1", NOW)), "R1")
        assert first.get("claimed") is True and first.get("op_id") == op, first
        r2.start_gw(GW_R, _r(op, "r2", NOW))
        rig.barrier(r2, [r1], "R2 -> R1 (session)")
        r1.commit()
        second = _value(r2.result(), "R2")
        r2.commit()
    assert second == {"claimed": False}, f"two claims on one op: {second}"
    row = _op_full(install, op)
    assert (row["state"], row["lease_owner"], _parse(row["lease_until"])) == (
        "INTENT", "r1", NOW + timedelta(seconds=30)), row
    assert _session_full(install, sid) == session_before


# --- P rows: LR / LP-finish lock order (v1r2 3, v1r3 F2 + P5) ------------------------------------


def _p_end_state(install: v.VB1Install, sim: Any, clock: v.FakeClock, sid: str, op: str,
                 ref: str, lr_at: datetime,
                 before: tuple[dict[str, Any], dict[str, Any]]) -> None:
    """The shared P1/P2/P3 end state, then one sweep_late: exactly one observation (BOOKED, the
    fresh ref, PENDING, attempts 0, NOT_RUN, received_at = LR's now); op UNRESOLVED with only the
    finalizer's op writes and its stored response; session PENDING_STAFF with only F-unres's
    session writes (LR changed no op or session column); items = the none_found item. After
    sweep_late: the observation PROCESSED LATE_WRITE (LO3) with the one new
    late_write_after_resolution(ref) item; op and session unchanged by the sweep."""
    got = [(o["kind"], o["appointment_ref"], o["status"], o["attempts"], o["evidence"],
            o["disposition"], o["received_at"]) for o in _obs(install, op)]
    assert got == [("BOOKED", ref, "PENDING", 0, "NOT_RUN", None, lr_at)], got
    op_after, s_after = _op_full(install, op), _session_full(install, sid)
    assert op_after["state"] == "UNRESOLVED", op_after
    assert _changed(before[0], op_after) == FINALIZER_OP_WRITES, _changed(before[0], op_after)
    assert _changed(before[1], s_after) <= FUNRES_SESSION_WRITES, _changed(before[1], s_after)
    v.assert_session(install, sid, status="PENDING_STAFF")
    v.assert_items(install, sid, {(NONE_FOUND, "")})
    clock.now = NOW + timedelta(minutes=2)
    run(v.sweepers(install, sim, clock, "s1").sweep_late())
    (o,) = _obs(install, op)
    assert (o["status"], o["disposition"]) == ("PROCESSED", "LATE_WRITE"), o
    v.assert_items(install, sid, {(NONE_FOUND, ""), (LATE_WRITE, ref)})
    assert (_op_full(install, op), _session_full(install, sid)) == (op_after, s_after)


def test_vb1_cp6_race_p1_lr_order_paused_lr_vs_funres(install: v.VB1Install, world: w.World,
                                                      sim: Any, clock: v.FakeClock) -> None:
    """CP6 P1, LR ORDER (deciding row; v1r2 3 P1 and 2 pause anchor; v1r2 1 S1; v1r2 5 mutants
    LR-op-first and LR-no-session-lock; Codex v1r1 P1 item 1, Codex v1r2 'closed findings').
    HOOK (owner) holds the m05_vb_late_receive hook row FOR UPDATE. LR (real body, w1, fresh
    BOOKED ref, now NOW+5 s) on the world's 'book' op (INTENT, leased to w1) must wait at the
    anchor: pg_blocking_pids(LR) == {HOOK}. FIN (real F-unres none_found, w1) on the same op must
    wait on LR: pg_blocking_pids(FIN) == {LR} (the ungranted lock is printed: control waits at
    the session, mutant at the op). HOOK commits; both statements are settled (bounded 10 s),
    each committed as soon as it returns. Deciding assertion: no 40P01 in either participant
    (the mutants deadlock: either one is the victim). Control: LR {"terminal": false} and
    committed first; FIN UNRESOLVED after; then the shared end state and LO3 after a sweep."""
    me = world.clinics[A]
    sid, op = me.sessions["book"], me.ops["book"]
    ref, lr_at = _fresh_ref("P1"), NOW + timedelta(seconds=5)
    before = (_op_full(install, op), _session_full(install, sid))
    with _Rig(install) as rig:
        hook, lr, fin = rig.part("HOOK", runtime=False), rig.part("LR"), rig.part("FIN")
        assert hook.call_sql(HOOK_FOR_UPDATE, (GW_LR,)) == ("ok", [(GW_LR,)])
        lr.start_gw(GW_LR, _lr(sid, op, ref, lr_at))
        rig.barrier(lr, [hook], "LR -> HOOK (pause anchor)")
        fin.start_gw(GW_FUNRES, _funres(world, op))
        rig.barrier(fin, [lr], "FIN -> LR")
        fin_wait = rig.ungranted(fin)
        print(f"P1 FIN waits on LR with ungranted locks {fin_wait}", flush=True)
        hook.commit()
        out, order = rig.settle([lr, fin])
    dead = {name: res for name, res in out.items() if res[0] == "error" and res[1] == "40P01"}
    assert not dead, f"no 40P01 in either participant: {dead} (FIN waited on {fin_wait})"
    lr_v, fin_v = _value(out["LR"], "LR"), _value(out["FIN"], "FIN")
    assert lr_v == {"terminal": False}, lr_v
    assert fin_v.get("outcome") == "UNRESOLVED", fin_v
    assert order == ["LR", "FIN"], f"FIN completed before LR committed: {order}"
    assert fin_v.get("response_json") == v.stored_response(install, op)
    _p_end_state(install, sim, clock, sid, op, ref, lr_at, before)


#: CP6 test addition c4 P1b probe: the session row of LR's command, FOR UPDATE NOWAIT
SESSION_NOWAIT_PROBE: Final = ("SELECT 1 FROM {schema}.m05_vb_call_sessions WHERE session_id = %s"
                               " FOR UPDATE NOWAIT")
OP_FOR_UPDATE: Final = "SELECT 1 FROM {schema}.m05_vb_operations WHERE op_id = %s FOR UPDATE"


def test_vb1_cp6_race_p1b_lr_holds_session_while_waiting_on_op(install: v.VB1Install,
                                                               world: w.World) -> None:
    """CP6 P1b, LR ORDER discriminator (CP6 test addition c4, disclosed). P1 pauses LR AFTER both
    of its locks, so an LR that locks op before session holds the same set at the pause and P1
    cannot separate the orders (mutation discovery 2026-12-11: LR-op-first survived P1). P1b
    observes LR BETWEEN its two locks, like P5 for LP-finish: OPH (owner) holds the world's
    'book' op row FOR UPDATE; LR (real body, w1, fresh BOOKED ref) must wait on it:
    pg_blocking_pids(LR) == {OPH}. PROBE (owner): `SELECT 1 FROM <schema>.m05_vb_call_sessions
    WHERE session_id = :sid FOR UPDATE NOWAIT` must FAIL with 55P03 (deciding: LR already holds
    the session FOR KEY SHARE while it waits on the op; the op-first mutant holds nothing on the
    session and the probe succeeds); PROBE rolls back. OPH commits (no change) -> LR returns
    {"terminal": false}; LR commits; exactly one PENDING BOOKED observation (ref)."""
    me = world.clinics[A]
    sid, op = me.sessions["book"], me.ops["book"]
    ref = _fresh_ref("P1b")
    with _Rig(install) as rig:
        oph = rig.part("OPH", runtime=False)
        lr, probe = rig.part("LR"), rig.part("PROBE", runtime=False)
        assert oph.call_sql(OP_FOR_UPDATE, (op,)) == ("ok", [(1,)])
        lr.start_gw(GW_LR, _lr(sid, op, ref, NOW + timedelta(seconds=5)))
        rig.barrier(lr, [oph], "LR -> OPH (operation)")
        nowait = probe.call_sql(SESSION_NOWAIT_PROBE, (sid,))
        probe.rollback()
        assert nowait[0] == "error" and nowait[1] == "55P03", (
            f"LR must hold the session while waiting on the operation: PROBE got {nowait}")
        oph.commit()
        lr_v = _value(lr.result(), "LR")
        lr.commit()
    assert lr_v == {"terminal": False}, lr_v
    got = [(o["kind"], o["appointment_ref"], o["status"]) for o in _obs(install, op)]
    assert got == [("BOOKED", ref, "PENDING")], got


def test_vb1_cp6_race_p2_funres_first_lr_terminal(install: v.VB1Install, world: w.World,
                                                  sim: Any, clock: v.FakeClock) -> None:
    """CP6 P2, finalizer first (COMPLETION CONTROL; v1r2 3 P2; base 5.3). FIN (real F-unres
    none_found) runs on the world's 'book' op in an open transaction. LR (real body, fresh
    BOOKED ref) must wait on it: pg_blocking_pids(LR) == {FIN}. FIN commits -> LR returns
    {"terminal": true, "response_json": <FIN's stored bytes>}; LR commits. Then the shared end
    state (one PENDING observation, LR changed nothing) and LO3 after a sweep."""
    me = world.clinics[A]
    sid, op = me.sessions["book"], me.ops["book"]
    ref, lr_at = _fresh_ref("P2"), NOW + timedelta(seconds=5)
    before = (_op_full(install, op), _session_full(install, sid))
    with _Rig(install) as rig:
        fin, lr = rig.part("FIN"), rig.part("LR")
        fin_v = _value(fin.call_gw(GW_FUNRES, _funres(world, op)), "FIN")
        assert fin_v.get("outcome") == "UNRESOLVED", fin_v
        lr.start_gw(GW_LR, _lr(sid, op, ref, lr_at))
        rig.barrier(lr, [fin], "LR -> FIN (session)")
        fin.commit()
        lr_v = _value(lr.result(), "LR")
        lr.commit()
    stored = v.stored_response(install, op)
    assert fin_v.get("response_json") == stored
    assert lr_v == {"terminal": True, "response_json": stored}, lr_v
    _p_end_state(install, sim, clock, sid, op, ref, lr_at, before)


def test_vb1_cp6_race_p3_lr_first_unpaused_completion_control(install: v.VB1Install,
                                                              world: w.World, sim: Any,
                                                              clock: v.FakeClock) -> None:
    """CP6 P3, LR first without pause (COMPLETION CONTROL, NON-DISCRIMINATING for lock order;
    v1r2 3 P3, the former O1; Codex v1r1 P1 'O1 does not discriminate'). LR (real body, fresh
    BOOKED ref) completes in an open transaction -> {"terminal": false}. FIN (real F-unres) must
    wait on it: pg_blocking_pids(FIN) == {LR}. LR commits -> FIN completes UNRESOLVED; FIN
    commits. The end state is as in P1, then LO3 after a sweep."""
    me = world.clinics[A]
    sid, op = me.sessions["book"], me.ops["book"]
    ref, lr_at = _fresh_ref("P3"), NOW + timedelta(seconds=5)
    before = (_op_full(install, op), _session_full(install, sid))
    with _Rig(install) as rig:
        lr, fin = rig.part("LR"), rig.part("FIN")
        lr_v = _value(lr.call_gw(GW_LR, _lr(sid, op, ref, lr_at)), "LR")
        assert lr_v == {"terminal": False}, lr_v
        fin.start_gw(GW_FUNRES, _funres(world, op))
        rig.barrier(fin, [lr], "FIN -> LR")
        lr.commit()
        fin_v = _value(fin.result(), "FIN")
        fin.commit()
    assert fin_v.get("outcome") == "UNRESOLVED", fin_v
    assert fin_v.get("response_json") == v.stored_response(install, op)
    _p_end_state(install, sim, clock, sid, op, ref, lr_at, before)


def test_vb1_cp6_race_p4_duplicate_lr_commit_gate(install: v.VB1Install,
                                                  world: w.World) -> None:
    """CP6 P4, duplicate LR behind a queued finalizer (v1r3 F2 protocol; Codex v1r2 F2; Codex
    v1r3 pin 3). (1) HOOK holds the LR hook row. (2) LRa starts; LRa -> {HOOK}. (3) FIN (real
    F-unres) starts; FIN -> {LRa} (session). (4) LRb, the identical delivery, starts;
    LRb -> {HOOK}. (5) HOOK commits. (6) Whichever LR returns first (bounded) is the WINNER; it
    succeeded ({"terminal": false}); its transaction stays OPEN; the other is the DUPLICATE. (7)
    With the winner uncommitted, bounded poll until pg_blocking_pids(duplicate) == {winner} AND
    pg_locks holds an UNGRANTED transactionid lock of the duplicate whose transactionid equals
    the winner's xid (pg_current_xact_id_if_assigned() of the winner, xid8, cast to the
    pg_locks column type xid; also the winner's granted ExclusiveLock transactionid); FIN's
    blocking set contains the winner. (8) FIN has not completed. (9) COMMIT winner. (10) The
    duplicate returns {"terminal": false} (no-op); while it is uncommitted FIN is still running
    and pg_blocking_pids(FIN) contains it; COMMIT duplicate. (11) FIN returns UNRESOLVED; COMMIT.
    No 40P01 anywhere; exactly one observation (BOOKED, ref, PENDING); FIN's item; the op
    response_json is FIN's."""
    me = world.clinics[A]
    sid, op = me.sessions["book"], me.ops["book"]
    ref, lr_at = _fresh_ref("P4"), NOW + timedelta(seconds=5)
    cmd = _lr(sid, op, ref, lr_at)
    with _Rig(install) as rig:
        hook = rig.part("HOOK", runtime=False)
        lra, fin, lrb = rig.part("LRa"), rig.part("FIN"), rig.part("LRb")
        assert hook.call_sql(HOOK_FOR_UPDATE, (GW_LR,)) == ("ok", [(GW_LR,)])
        lra.start_gw(GW_LR, cmd)
        rig.barrier(lra, [hook], "LRa -> HOOK (pause anchor)")
        fin.start_gw(GW_FUNRES, _funres(world, op))
        rig.barrier(fin, [lra], "FIN -> LRa (session)")
        lrb.start_gw(GW_LR, cmd)
        rig.barrier(lrb, [hook], "LRb -> HOOK (pause anchor)")
        hook.commit()
        assert lra.fut is not None and lrb.fut is not None
        done, _ = cf.wait([lra.fut, lrb.fut], timeout=AWAIT_SECONDS,
                          return_when=cf.FIRST_COMPLETED)
        if not done:
            raise AssertionError(f"UNREACHED-WAIT: neither LR returned within {AWAIT_SECONDS}s"
                                 " after the hook release")
        winner, dup = (lra, lrb) if lra.fut in done else (lrb, lra)
        win_v = _value(winner.result(0), f"winner {winner.name}")
        assert win_v == {"terminal": False}, win_v
        xres = winner.call_sql("SELECT pg_current_xact_id_if_assigned()::xid::text,"
                               " pg_typeof(pg_current_xact_id_if_assigned())::text")
        assert xres[0] == "ok", xres
        ((xid, xid_type),) = xres[1]
        assert xid is not None and xid_type == "xid8", xres
        col = rig.obs.execute("SELECT format_type(atttypid, atttypmod) FROM pg_attribute WHERE"
                              " attrelid = 'pg_catalog.pg_locks'::regclass AND"
                              " attname = 'transactionid'").fetchone()
        assert col is not None and col[0] == "xid", col
        own = rig.obs.execute("SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_locks l WHERE"
                              " l.pid = %s AND l.locktype = 'transactionid' AND l.granted AND"
                              " l.mode = 'ExclusiveLock' AND l.transactionid = %s::xid)",
                              (winner.pid, xid)).fetchone()
        assert own is not None and own[0] is True, f"winner xid {xid} is not its own lock"

        def dup_waits_on_winner_xid() -> bool:
            row = rig.obs.execute("SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_locks l WHERE"
                                  " l.pid = %s AND l.locktype = 'transactionid' AND NOT"
                                  " l.granted AND l.transactionid = %s::xid)",
                                  (dup.pid, xid)).fetchone()
            return (rig.blockers(dup) == {winner.pid} and row is not None
                    and row[0] is True)

        rig.until(dup, f"{dup.name} -> {winner.name} (transactionid {xid})",
                  dup_waits_on_winner_xid)
        # CP6 test correction c1 (disclosed): FIN queued at step 3 behind LRa's session KEY SHARE
        # and PostgreSQL keeps it waiting on THAT transaction until it ends, whichever LR won;
        # the frozen 'contains the winner' held only when LRa won (dev run d1: LRb won, FIN ->
        # {LRa}). Order-independent form: FIN is blocked by exactly LRa here.
        assert rig.blockers(fin) == {lra.pid}, (
            f"FIN's blockers {rig.names(rig.blockers(fin))} are not exactly LRa"
            f" (winner {winner.name})")
        assert not fin.done(), f"FIN completed while both LRs held the session: {fin.result(0)}"
        winner.commit()
        dup_v = _value(dup.result(), f"duplicate {dup.name}")
        assert dup_v == {"terminal": False}, dup_v
        rig.until(fin, f"FIN -> {dup.name} (session) after the winner's commit",
                  lambda: dup.pid in rig.blockers(fin))
        dup.commit()
        fin_v = _value(fin.result(), "FIN")
        fin.commit()
    assert fin_v.get("outcome") == "UNRESOLVED", fin_v
    got = [(o["kind"], o["appointment_ref"], o["status"]) for o in _obs(install, op)]
    assert got == [("BOOKED", ref, "PENDING")], got
    row = v.op_row(install, op)
    assert (row["state"], row["response_json"]) == ("UNRESOLVED", fin_v.get("response_json"))
    v.assert_session(install, sid, status="PENDING_STAFF")
    v.assert_items(install, sid, {(NONE_FOUND, "")})


def test_vb1_cp6_race_p5_lp_finish_nowait_discriminator(install: v.VB1Install,
                                                        world: w.World) -> None:
    """CP6 P5, LP-finish order discriminator (v1r2 3 P5, v1r3 P5 fixture; Codex v1r1 P1 item 2,
    Codex v1r2 'P5 pin'; v1r2 5 mutant LP-finish-obs-first). Owner setup (LO3): a terminal
    UNRESOLVED op from INTENT (stored ref null) and a PENDING BOOKED observation with a fresh
    ref, claimed by s1 (attempts 1, lease until NOW+30 s). H1 (real, staff_request) runs on the
    terminal session in an open transaction. LP-finish (real, s1, attempt 1, NOT_RUN, now NOW)
    must wait on it: pg_blocking_pids(LP-finish) == {H1}. PROBE (owner):
    `SELECT 1 FROM <schema>.m05_vb_late_observations WHERE obs_id = :obs FOR UPDATE NOWAIT`
    must SUCCEED (deciding: the observation is not yet locked while LP-finish waits on the
    session; the mutant gets 55P03); PROBE rolls back. H1 commits -> LP-finish completes
    PROCESSED LATE_WRITE (attempts 1, lease kept, processed_at NOW) with exactly one
    late_write_after_resolution(ref) item; the op row unchanged."""
    sid, op = _own_terminal_unresolved(install)
    ref = _fresh_ref("P5")
    lease = NOW + timedelta(seconds=30)
    obs_id = _own_obs(install, sid, op, "BOOKED", ref, NOW - timedelta(minutes=1), attempts=1,
                      lease_owner="s1", lease_until=lease)
    op_before = _op_full(install, op)
    finish = {"clinic_id": A, "now": w.iso(NOW), "obs_id": obs_id, "worker_id": "s1",
              "attempt": 1, "evidence": "NOT_RUN"}
    with _Rig(install) as rig:
        h1, lf = rig.part("H1"), rig.part("LP-finish")
        probe = rig.part("PROBE", runtime=False)
        rec = _value(h1.call_gw(GW_H1, _h1(world, sid, NOW)), "H1")
        assert rec.get("recorded") is True, rec
        lf.start_gw(GW_LF, finish)
        rig.barrier(lf, [h1], "LP-finish -> H1 (session)")
        nowait = probe.call_sql(NOWAIT_PROBE, (obs_id,))
        probe.rollback()
        assert nowait == ("ok", [(1,)]), (
            f"observation must not be locked while waiting on the session: PROBE got {nowait}")
        h1.commit()
        _value(lf.result(), "LP-finish")  # a jsonb object; no key pinned (part A)
        lf.commit()
    o = _one_obs(install, op, obs_id)
    assert (o["status"], o["disposition"], o["evidence"], o["attempts"], o["lease_owner"],
            o["lease_until"], o["processed_at"]) == (
        "PROCESSED", "LATE_WRITE", "NOT_RUN", 1, "s1", lease, NOW), o
    v.assert_items(install, sid, {(LATE_WRITE, ref)})
    assert _op_full(install, op) == op_before
    v.assert_session(install, sid, status="PENDING_STAFF", pending=frozenset({STAFF}))
