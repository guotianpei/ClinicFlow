"""SUPPLEMENTAL CP5 evidence (NOT a frozen VB1 test). SYNTHETIC ONLY.

Written and frozen BEFORE the CP5 product change, for the Codex freeze review and the later CP5
mutation analysis. Governing: design claude_vb1-cp5-design-v1r1-2026-12-09 (sections 3-10) as
amended by claude_vb1-cp5-design-v1r2-amendment-2026-12-09 (which replaces v1r1 3.4(c2), 3.4(g)
and the matching parts of section 10), and the Codex rulings codex_vb1-cp5-design-review and
codex_vb1-cp5-design-v1r1-review. Every phone, patient, slot, credential and display string is
invented; nothing here is approved patient- or staff-facing wording.

The file collects and executes on the accepted CP4 head 8b1bc41: no module-level import of a
CP5-only name (vb_text.confirmation_text is imported inside its row). At 8b1bc41 most rows fail by
running (the skeleton after B2 WRITTEN / UNKNOWN, the P0001 'VB1 skeleton' finalizers, LOOKUP
still locking); none fails at collection.

Ground rules (design section 10): every row is labelled, runs on a fresh tenant (per-test install
fixture), asserts at its own step (a blocking row records done / blocked / state WHILE the
barrier is held, before release; bounded non-cancelling `asyncio.wait`), and negative rows mutate
the real command or request the gateway reads. Cleanup (`finally`) only releases and settles; it
never decides an outcome. Test-side wrappers (`_GatewayTap`, `_AdapterTap`) are defined here; the
simulator and the product are unchanged.

1. L1 lock-free LOOKUP (v1r1 3.4, v1r2 B): L-LOOKUP; B1 / E / H1 still block; D-<kind> lock
   discriminators x8 on a VERIFIED session; E-<kind> OPEN effect controls x8; cross-clinic;
   no-write.
2. F1 (v1r2 A): S-race service row (MF1-both); O-seam direct row (MF1-offer). The canonical-only
   mutant is decided by the accepted CP3 row (bytes unchanged), not here.
3. R10 per clause beyond T22/T23; wrong returned ref; single read-back.
4. F2 confirmation through the gateway: instant offsets, connection TimeZone independence,
   English words, exact escaping, Python/gateway sentence parity, P0001 / P0003 refusals.
5. F-ok effects, item seam, item fault exhaustion (503), stale lease.
6. F-unres cause/state pairings, effects, exhaustion (T25c CP5 half).
7. Request-path attribution: one row per reachable classifier outcome per profile, read
   failures never ABSENT, L before every read, stale L, cancellation, attribution-to-WRITTEN B2.
8. T57 ordering: the finalizer is the first backend blocked after `before_finalize`.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import psycopg
import pytest
import sa_support as sa
import test_vb1_postgres as base
import vb1_support as v
import vb1_world as w
from psycopg import sql

from haloflow.m05.vb_contract import Appointment, SlotState, SlotStateKind, Unknown

install, sim, clock, svc = base.install, base.sim, base.clock, base.svc
body, run, verified, offer, book = base.body, base.run, base.verified, base.offer, base.book

pytestmark = pytest.mark.postgres

A: Final = v.CLINIC_A
#: v1r2 B.2: the bounded, non-cancelling observation window while the barrier is held
OBSERVE_SECONDS: Final = 1.0
#: L-LOOKUP: a non-blocking LOOKUP must complete within this bound while the barrier is held
LOOKUP_BOUND_SECONDS: Final = 5.0
BOUND: Final = 20.0
GW_L: Final = "m05_vb_lease_check"
GW_B2: Final = "m05_vb_book_record"
GW_FOK: Final = "m05_vb_book_finalize_ok"
GW_FUNRES: Final = "m05_vb_book_finalize_unresolved"
CAUSES: Final = ("write_unconfirmed_readback", "write_unconfirmed_none_found",
                 "write_unconfirmed_ambiguous")
READBACK, NONE_FOUND, AMBIGUOUS = CAUSES
_BIND: Final = {"departments": {"D-NY": v.NY, "D-AZ": v.AZ}, "visit_types": {"VT-1": "VVT-1"}}
WORLD_REF: Final = f"APPT-{A}-W"  # the world's WRITTEN op appointment_ref


@pytest.fixture
def world(install: v.VB1Install) -> w.World:
    return w.build_world(install)


# --- shared helpers ------------------------------------------------------------------------------


def _snap(inst: v.VB1Install) -> dict[str, Any]:
    return {c: w.snapshot(inst, c) for c in (v.CLINIC_A, v.CLINIC_B)}


def _owner(inst: v.VB1Install, statement: str, params: tuple[Any, ...] = ()) -> None:
    out = v.as_role(inst, v.OWNER, statement, params)
    assert out["outcome"] == "success", out


def _outcome(out: dict[str, Any]) -> str:
    if out.get("outcome") == "error":
        return f"error {out.get('sqlstate')} {out.get('message')}"
    return str(w.assert_success(out).get("outcome"))


def _full(inst: v.VB1Install, sid: str) -> str:
    """The WHOLE session row (to_jsonb), including last_activity_at and verify_digest."""
    rows = v.q(inst, "SELECT to_jsonb(s)::text FROM {schema}.m05_vb_call_sessions s"
               " WHERE s.session_id = %s", (sid,))
    assert len(rows) == 1, rows
    return str(rows[0][0])


def _set_binding(inst: v.VB1Install, binding: dict[str, Any]) -> None:
    v.admin(inst, "UPDATE {schema}.m05_vb_clinic_bindings SET binding = '"
            + json.dumps(binding).replace("'", "''") + f"'::jsonb WHERE clinic_id = '{A}'")


def _no_callback(inst: v.VB1Install) -> None:
    v.admin(inst, "UPDATE {schema}.m05_vb_clinic_bindings SET callback_text = NULL"
            f" WHERE clinic_id = '{A}'")


def _stale(inst: v.VB1Install, op_id: str) -> None:
    """Owner seam: another worker now owns the lease (the caller's next gateway gets P0003)."""
    _owner(inst, "UPDATE {schema}.m05_vb_operations SET lease_owner = 'r9' WHERE op_id = %s",
           (op_id,))


def _cause_items(inst: v.VB1Install, sid: str) -> list[tuple[Any, ...]]:
    return [tuple(r) for r in v.q(
        inst, "SELECT reason, appointment_ref, may_land_late FROM {schema}.m05_vb_items"
        " WHERE session_id = %s AND reason = ANY (%s) ORDER BY reason", (sid, list(CAUSES)))]


def _finalized(inst: v.VB1Install, sid: str) -> tuple[Any, ...]:
    return tuple(v.q(inst, "SELECT outcome_mode, finalized_at FROM {schema}.m05_vb_call_sessions"
                     " WHERE session_id = %s", (sid,))[0])


def _gw_tz(inst: v.VB1Install, name: str, command: dict[str, Any], tz: str, *,
           rollback: bool = False) -> dict[str, Any]:
    """`v.gw` with the runtime connection's TimeZone set to `tz` first (proved by SHOW)."""
    statement = sql.SQL("SELECT {}.{}(%s::jsonb)").format(
        sql.Identifier(inst.schema), sql.Identifier(f"m05_vb_{name}"))
    with psycopg.connect(inst.ids.logins[sa.RUNTIME], autocommit=True) as conn:
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(sa.RUNTIME)))
        conn.execute(sql.SQL("SET TimeZone = {}").format(sql.Literal(tz)))
        shown = conn.execute("SHOW TimeZone").fetchone()
        assert shown is not None and shown[0] == tz, shown
        try:
            with conn.transaction(force_rollback=rollback):
                conn.execute("SELECT set_config('app.tenant_id', %s, true)", (inst.tenant_id,))
                row = conn.execute(statement, (json.dumps(command),)).fetchone()
            return {"outcome": "success", "value": None if row is None else row[0]}
        except psycopg.Error as error:
            return {"outcome": "error", "sqlstate": error.sqlstate,
                    "message": error.diag.message_primary}


def _backend_query(inst: v.VB1Install, pid: int) -> str:
    with psycopg.connect(inst.ids.admin, autocommit=True) as conn:
        row = conn.execute("SELECT query FROM pg_stat_activity WHERE pid = %s", (pid,)).fetchone()
    return "" if row is None else str(row[0])


def _confirmation(s: Any, start_local: str = "2027-03-15T10:30:00-04:00") -> dict[str, str]:
    (appt,) = s.active_appointments(A)
    return {"appointment_ref": appt.appointment_ref, "start_local": start_local,
            "time_zone": v.NY, "provider_display": v.PROVIDER_DISPLAY,
            "location_display": v.LOCATION_DISPLAY}


def _booked_bytes(op: str, cop: str, callback: str | None, conf: dict[str, str]) -> str:
    """Python's canonical encoding of the expected OP_BOOKED response (test-owned)."""
    text = v.expected_text(kind="OP_BOOKED", retryable=False, session_after="BOOKED_VERIFIED",
                           callback=callback, confirmation=conf)
    return json.dumps({"v": "vb1-r1", "kind": "OP_BOOKED", "op_id": op, "client_op_id": cop,
                       "retryable": False, "session_after": "BOOKED_VERIFIED",
                       "callback": callback, "text": text, "confirmation": conf},
                      ensure_ascii=True, separators=(",", ":"))


Hook = Callable[[str, dict[str, Any], Counter[str]], None]


class _GatewayTap:
    """Test-side GatewayPort wrapper: logs every call as "gw:<name>" into `log` (shared with an
    `_AdapterTap`), counts calls per gateway, and runs `hook(gateway, command, counts)` BEFORE
    forwarding; a hook may raise to simulate a failure with nothing committed."""

    def __init__(self, inner: Any, log: list[str], hook: Hook | None = None) -> None:
        self.inner, self.log, self.hook = inner, log, hook
        self.calls = inner.calls
        self.counts: Counter[str] = Counter()

    async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]:
        self.counts[gateway] += 1
        self.log.append("gw:" + gateway)
        if self.hook is not None:
            self.hook(gateway, command, self.counts)
        return dict(await self.inner.call(gateway, command))


Override = Callable[..., Awaitable[Any]]


class _AdapterTap:
    """Test-side SchedulingAdapter wrapper over the unchanged simulator: logs book and the three
    resolution reads as "ad:<name>"; an override replaces one method (it calls the simulator
    itself when it needs the real answer). Everything else is delegated."""

    def __init__(self, inner: Any, log: list[str], overrides: dict[str, Override]) -> None:
        self.inner, self.log, self.overrides = inner, log, overrides

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def capabilities(self) -> Any:
        return self.inner.capabilities()

    async def _run(self, name: str, *args: Any, **kwargs: Any) -> Any:
        self.log.append("ad:" + name)
        fn = self.overrides.get(name)
        if fn is not None:
            return await fn(*args, **kwargs)
        return await getattr(self.inner, name)(*args, **kwargs)

    async def book(self, *args: Any, **kwargs: Any) -> Any:
        return await self._run("book", *args, **kwargs)

    async def read_slot(self, *args: Any, **kwargs: Any) -> Any:
        return await self._run("read_slot", *args, **kwargs)

    async def get_appointment(self, *args: Any, **kwargs: Any) -> Any:
        return await self._run("get_appointment", *args, **kwargs)

    async def list_patient_appointments(self, *args: Any, **kwargs: Any) -> Any:
        return await self._run("list_patient_appointments", *args, **kwargs)


def _tapped(service: Any, s: Any, hook: Hook | None = None,
            overrides: dict[str, Override] | None = None, **named: Override) -> list[str]:
    """Install both taps on `service` (one shared log). Overrides by keyword, or by a dict
    when the method name is a parameter."""
    log: list[str] = []
    service.gateways = _GatewayTap(service.gateways, log, hook)
    service.adapter = _AdapterTap(s, log, {**(overrides or {}), **named})
    return log


def _assert_unresolved(inst: v.VB1Install, sid: str, reply: Any, cause: str, *,
                       written: bool, cop: str = "op-1",
                       callback: str | None = v.CALLBACK) -> str:
    """OP_UNRESOLVED / PENDING_STAFF with exactly one cause item: may_land_late true, the
    item appointment_ref = the stored op ref when WRITTEN, else null; failures 0."""
    op = v.op_id_of(inst, sid, cop)
    v.assert_op_response(reply.body, kind="OP_UNRESOLVED", retryable=False,
                         session_after="PENDING_STAFF", callback=callback, op_id=op,
                         client_op_id=cop)
    assert v.stored_response(inst, op) == reply.body, "reply is not the stored bytes"
    row = v.op_row(inst, op)
    assert row["state"] == "UNRESOLVED", row
    assert (row["appointment_ref"] is not None) == written, row
    v.assert_session(inst, sid, status="PENDING_STAFF", failures=0, last_op=op)
    v.assert_items(inst, sid, {(cause, "")})
    assert _cause_items(inst, sid) == [(cause, row["appointment_ref"], True)], \
        _cause_items(inst, sid)
    return op


# --- 1. L1: lock-free LOOKUP (v1r1 3.4, v1r2 B) -------------------------------------------------


async def _probe_held(inst: v.VB1Install, sid: str, call: Callable[[], dict[str, Any]],
                      state: Callable[[], Any], *, observe: float = OBSERVE_SECONDS,
                      expect_block: bool = True) -> dict[str, Any]:
    """Hold the session row (RowLockBarrier), start `call` in a thread, observe it with a
    bounded NON-cancelling `asyncio.wait`, then (if it is not done and a block is expected) poll
    `pg_blocking_pids` until it is blocked, bounded. The deciding values (done, blocked count,
    state) are recorded WHILE the barrier is held; only then is it released and the call awaited
    (bounded, non-cancelling). Cleanup only closes and settles."""
    out: dict[str, Any] = {"before": state()}
    barrier = v.RowLockBarrier(inst, sid)
    task: asyncio.Task[dict[str, Any]] | None = None
    try:
        task = asyncio.create_task(asyncio.to_thread(call))
        await asyncio.wait({task}, timeout=observe)
        if expect_block and not task.done():
            loop = asyncio.get_running_loop()
            deadline = loop.time() + BOUND
            while not task.done() and loop.time() < deadline:
                if await asyncio.to_thread(barrier.blocked):
                    break
                await asyncio.sleep(0.05)
        out["held_done"] = task.done()
        out["held_blocked"] = len(await asyncio.to_thread(barrier.blocked))
        out["held_state"] = state()
        barrier.release()
        done, _pending = await asyncio.wait({task}, timeout=BOUND)
        out["completed"] = task in done
        out["result"] = task.result() if task in done else None
        out["after_state"] = state()
    finally:
        barrier.close()
        if task is not None:
            await v.settle(task)
    return out


def _vr_cmd(world: w.World, key: str, result: dict[str, Any], *,
            clinic: str = A, target: str = A, now: datetime = w.NOW) -> dict[str, Any]:
    return {**w.command(world, "m05_vb_verify_record", clinic, target),
            "session_id": world.clinics[target].sessions[key], "result": result,
            "now": w.iso(now)}


def test_vb1_cp5_l1_lookup_does_not_block(install: v.VB1Install, world: w.World) -> None:
    """CP5 L-LOOKUP (v1r1 3.4(a), v1r2 B.2): with the session row held, a LOOKUP completes
    within a bounded wait WHILE the barrier is held, with 0 blocked backends and the row
    unchanged. Discriminates MF3-lookup-locked (LOOKUP regains FOR UPDATE: not done)."""
    sid = world.clinics[A].sessions["ver"]
    cmd = _vr_cmd(world, "ver", {"kind": "LOOKUP"})
    r = run(_probe_held(install, sid, functools.partial(v.gw, install, "verify_record", cmd),
                        functools.partial(_full, install, sid),
                        observe=LOOKUP_BOUND_SECONDS, expect_block=False))
    assert r["held_done"], "LOOKUP did not complete while the session row was held"
    assert r["held_blocked"] == 0, r["held_blocked"]
    assert r["held_state"] == r["before"]
    value = w.assert_success(r["result"])
    assert (value["status"], value["recorded"], value["verified"]) == ("VERIFIED", False, False)
    assert r["after_state"] == r["before"]


def _b1_cmd(world: w.World) -> dict[str, Any]:
    return w.command(world, "m05_vb_book_intent", A)


@pytest.mark.parametrize("gateway", ["b1", "e", "h1"])
def test_vb1_cp5_l1_session_gateways_still_block(install: v.VB1Install, world: w.World,
                                                 gateway: str) -> None:
    """CP5 L1-B1 / L1-E / L1-H1 (v1r1 3.4(b),(c)): each stays on the session-first path. While
    held: not done, exactly 1 blocked backend, both clinics byte-identical. After release: its
    effect (B1 claims; E closes DECLINED; H1 adds the reason). RETAINED blocking/effect CONTROL
    (Codex freeze ruling 29226354): these gateways are unchanged by CP5 and their mutating
    fixtures could also block at a later write, so this row is not a discriminator of their
    initial SELECT lock; the D-<kind> rows discriminate the dispatch CP5 changes."""
    me = world.clinics[A]
    sid = me.sessions["ver"]
    name, cmd = {
        "b1": ("book_intent", _b1_cmd(world)),
        "e": ("session_end", w.command(world, "m05_vb_session_end", A)),
        "h1": ("handoff_request", w.command(world, "m05_vb_handoff_request", A)),
    }[gateway]
    r = run(_probe_held(install, sid, functools.partial(v.gw, install, name, cmd),
                        functools.partial(_snap, install)))
    assert not r["held_done"], f"{gateway} completed while the session row was held"
    assert r["held_blocked"] == 1, r["held_blocked"]
    assert r["held_state"] == r["before"], f"{gateway} changed state while held"
    assert r["completed"], f"{gateway} did not complete after release"
    value = w.assert_success(r["result"])
    row = v.session_row(install, sid)
    if gateway == "b1":
        assert value.get("outcome") == "CLAIMED", value
        assert row["status"] == "BOOKING" and row["active_op_id"] == value["op_id"], row
    elif gateway == "e":
        assert value["recorded"] is True and row["status"] == "DECLINED", (value, row)
    else:
        assert value["recorded"] is True and "staff_request" in row["handoff_reasons"], row


_KINDS: Final = ("CANDIDATES", "DOB_CHECK", "VERIFIED", "UNKNOWN_CALLER", "SHARED_PHONE",
                 "VERIFY_FAILED", "VERIFY_DECLINED", "NEW_PATIENT")
_REASON_OF: Final = {"UNKNOWN_CALLER": "unknown_caller", "SHARED_PHONE": "shared_phone",
                     "VERIFY_FAILED": "verification_failed",
                     "VERIFY_DECLINED": "verification_declined", "NEW_PATIENT": "new_patient"}


def _kind_result(kind: str, patient: str) -> dict[str, Any]:
    if kind == "CANDIDATES":
        return {"kind": kind, "patient_ref": patient, "verify_digest": "1" * 64}
    if kind == "DOB_CHECK":
        return {"kind": kind, "digest": "a" * 64}
    if kind == "VERIFIED":
        return {"kind": kind, "patient_ref": patient}
    return {"kind": kind}


@pytest.mark.parametrize("kind", _KINDS)
def test_vb1_cp5_l1_verify_kind_lock_discriminator(install: v.VB1Install, world: w.World,
                                                   kind: str) -> None:
    """CP5 D-<kind> (v1r2 B.2; Codex v1r1 F3): a VALID command of the kind on a VERIFIED
    session, where the OPEN-only branches perform no DML, so the initial session read is the
    only statement that can wait on the barrier. Before release: NOT done, exactly 1 blocked,
    row byte-identical. After release: recorded false, verified false, row byte-identical (not
    even last_activity_at; the command clock is later than the row's). Discriminates MF3-all
    and MF3-<kind> (the unlocked read finishes while held)."""
    sid = world.clinics[A].sessions["ver"]
    cmd = _vr_cmd(world, "ver", _kind_result(kind, "P2"), now=w.NOW + timedelta(minutes=5))
    r = run(_probe_held(install, sid, functools.partial(v.gw, install, "verify_record", cmd),
                        functools.partial(_full, install, sid)))
    assert not r["held_done"], f"{kind} completed while the session row was held (unlocked)"
    assert r["held_blocked"] == 1, r["held_blocked"]
    assert r["held_state"] == r["before"]
    assert r["completed"], f"{kind} did not complete after release"
    value = w.assert_success(r["result"])
    assert (value["recorded"], value["verified"]) == (False, False), value
    assert r["after_state"] == r["before"], f"{kind} wrote on a VERIFIED session"


def _open_fields(inst: v.VB1Install, sid: str) -> tuple[Any, ...]:
    return tuple(v.q(inst, "SELECT status, patient_ref, verify_digest, handoff_reasons FROM"
                     " {schema}.m05_vb_call_sessions WHERE session_id = %s", (sid,))[0])


@pytest.mark.parametrize("kind", _KINDS)
def test_vb1_cp5_l1_verify_kind_open_effect_control(install: v.VB1Install, world: w.World,
                                                    kind: str) -> None:
    """CP5 E-<kind> (v1r2 B.2, labelled EFFECT CONTROL, not a lock discriminator): the same kind
    on the OPEN session (DOB_CHECK with a stored hint). While held: blocked, row unchanged.
    After release: the intended effect (hint + digest; VERIFIED with patient_ref; the reason)."""
    sid = world.clinics[A].sessions["open"]
    if kind == "DOB_CHECK":
        _owner(install, "UPDATE {schema}.m05_vb_call_sessions SET patient_ref = 'P1',"
               " verify_digest = %s WHERE session_id = %s", ("a" * 64, sid))
    cmd = _vr_cmd(world, "open", _kind_result(kind, "P1"))
    r = run(_probe_held(install, sid, functools.partial(v.gw, install, "verify_record", cmd),
                        functools.partial(_full, install, sid)))
    assert not r["held_done"] and r["held_blocked"] == 1, (r["held_done"], r["held_blocked"])
    assert r["held_state"] == r["before"]
    value = w.assert_success(r["result"])
    fields: tuple[Any, ...]
    if kind == "CANDIDATES":
        fields, verified_flag = ("OPEN", "P1", "1" * 64, []), False
    elif kind in ("DOB_CHECK", "VERIFIED"):
        fields, verified_flag = ("VERIFIED", "P1", None, []), True
    else:
        fields, verified_flag = ("OPEN", None, None, [_REASON_OF[kind]]), False
    assert _open_fields(install, sid) == fields, _open_fields(install, sid)
    assert (value["recorded"], value["verified"]) == (True, verified_flag), value


def test_vb1_cp5_l1_lookup_cross_clinic_is_not_found(install: v.VB1Install,
                                                     world: w.World) -> None:
    """CP5 L1-X (v1r1 3.4(e)): clinic B's credential naming clinic A's session gets P0002 and
    every row of both clinics is unchanged; the own-clinic LOOKUP of that session succeeds."""
    before = _snap(install)
    foreign = _vr_cmd(world, "ver", {"kind": "LOOKUP"}, clinic=v.CLINIC_B, target=A)
    w.assert_not_found(v.gw(install, "verify_record", foreign))
    assert _snap(install) == before
    own = _vr_cmd(world, "ver", {"kind": "LOOKUP"})
    assert w.assert_success(v.gw(install, "verify_record", own))["status"] == "VERIFIED"
    assert _snap(install) == before


def test_vb1_cp5_l1_lookup_writes_nothing(install: v.VB1Install, world: w.World) -> None:
    """CP5 L1-NW (v1r1 3.4(f)): a LOOKUP with a later command clock leaves the VERIFIED session
    row byte-identical, last_activity_at included, and every other row unchanged."""
    sid = world.clinics[A].sessions["ver"]
    row, before = _full(install, sid), _snap(install)
    cmd = _vr_cmd(world, "ver", {"kind": "LOOKUP"}, now=w.NOW + timedelta(hours=1))
    value = w.assert_success(v.gw(install, "verify_record", cmd))
    assert (value["recorded"], value["verified"]) == (False, False)
    assert _full(install, sid) == row and _snap(install) == before


# --- 2. F1: the stale LOOKUP against B1's locked R6 comparison (v1r2 A) ------------------------


def test_vb1_cp5_f1_s_race_stale_lookup_patient_is_offer_invalid(
        install: v.VB1Install, svc: Any, sim: Any) -> None:
    """CP5 S-race (v1r2 A; service): book()'s unlocked LOOKUP reads patient P1; a gateway-call
    wrapper then changes the SESSION patient to P2 (owner seam, one disclosed write) just before
    B1 is forwarded. Canonical P1 / offer P1 / locked session P2: OFFER_INVALID 409, zero book
    calls, no op row, offer unconsumed, session unchanged apart from the owner's update.
    Discriminates the COMPOUND mutant MF1-both; a positive refusal control (not a
    discriminator) for either single-conjunct mutant."""
    async def go() -> dict[str, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        before = json.loads(_full(install, sid))

        def hook(gateway: str, _command: dict[str, Any], counts: Counter[str]) -> None:
            if gateway == "m05_vb_book_intent" and counts[gateway] == 1:
                _owner(install, "UPDATE {schema}.m05_vb_call_sessions SET patient_ref = 'P2'"
                       " WHERE session_id = %s", (sid,))

        log = _tapped(svc, sim, hook)
        reply = await book(svc, sid, o)
        return {"sid": sid, "o": o, "before": before, "reply": reply, "log": log}

    r = run(go())
    sid = r["sid"]
    gws = [e for e in r["log"] if e.startswith("gw:")]
    assert gws[:2] == ["gw:m05_vb_verify_record", "gw:m05_vb_book_intent"], gws
    assert (r["reply"].status, body(r["reply"])["kind"]) == (409, "OFFER_INVALID"), r["reply"]
    assert sim.calls["book"] == 0
    assert v.ops_of(install, sid) == []
    assert v.q(install, "SELECT consumed_by_op FROM {schema}.m05_vb_offers WHERE"
               " handle_sha256 = %s", (v.sha(r["o"]["handle"]),)) == [(None,)]
    assert json.loads(_full(install, sid)) == {**r["before"], "patient_ref": "P2"}


def test_vb1_cp5_f1_o_seam_offer_patient_is_offer_invalid(install: v.VB1Install,
                                                          world: w.World) -> None:
    """CP5 O-seam (v1r2 A; direct gateway): one disclosed owner-seam write changes the OFFER
    patient to P2 before B1; canonical and locked session agree on P1, so P-canon cannot mask
    it. OFFER_INVALID, nothing written. Discriminates MF1-offer."""
    me = world.clinics[A]
    cmd = _b1_cmd(world)
    assert json.loads(cmd["canonical"])[5] == "P1"
    assert v.q(install, "SELECT patient_ref FROM {schema}.m05_vb_call_sessions WHERE"
               " session_id = %s", (me.sessions["ver"],)) == [("P1",)]
    _owner(install, "UPDATE {schema}.m05_vb_offers SET patient_ref = 'P2' WHERE offer_id = %s",
           (me.offers["ver"],))
    before = _snap(install)
    assert _outcome(v.gw(install, "book_intent", cmd)) == "OFFER_INVALID"
    assert _snap(install) == before


# --- 3. R10 per clause (v1r1 section 5), wrong returned ref, single read-back ------------------


def _readback_override(s: Any, seen: list[Appointment],
                       change: Callable[[Appointment], Appointment]) -> Override:
    """A test-side get_appointment: the simulator's real record, then `change` (recorded)."""
    async def get(*args: Any, **kwargs: Any) -> Any:
        got = await s.get_appointment(*args, **kwargs)
        assert isinstance(got, Appointment), got
        seen.append(got)
        return change(got)
    return get


@pytest.mark.parametrize("case", ["equal-but-unbound-at-lookup", "unbound-department-id"])
def test_vb1_cp5_r10_department_outside_the_binding(install: v.VB1Install, svc: Any, sim: Any,
                                                    case: str) -> None:
    """CP5 R10-DEPT (v1r1 5: department equals element 9 AND is bound). 'equal-but-unbound':
    the binding lacks D-NY when book()'s LOOKUP reads it (admin seam) and is restored by a
    gateway-call wrapper just before B1 is forwarded, so B1 claims while the worker's binding
    does not bind D-NY; the read-back record's department is D-NY (= element 9), so only the
    'bound' sub-clause can refuse. 'unbound-department-id': an adapter wrapper returns an
    otherwise identical record in department D-UNBOUND. Each -> F-unres readback (OP_UNRESOLVED,
    item ref = stored ref, failures 0), never OP_BOOKED. Discriminates dropping the bound
    sub-clause / the department clause."""
    seen: list[Appointment] = []

    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        if case == "equal-but-unbound-at-lookup":
            _set_binding(install, {**_BIND, "departments": {"D-AZ": v.AZ}})

            def hook(gateway: str, _c: dict[str, Any], counts: Counter[str]) -> None:
                if gateway == "m05_vb_book_intent" and counts[gateway] == 1:
                    _set_binding(install, _BIND)

            _tapped(svc, sim, hook, get_appointment=_readback_override(sim, seen, lambda a: a))
        else:
            _tapped(svc, sim, get_appointment=_readback_override(
                sim, seen, lambda a: replace(a, department_id="D-UNBOUND")))
        return sid, await book(svc, sid, o)

    sid, reply = run(go())
    assert len(seen) == 1 and seen[0].department_id == "D-NY", seen
    _assert_unresolved(install, sid, reply, READBACK, written=True)
    assert sim.calls["book"] == 1


@pytest.mark.parametrize(("ids", "booked"), [(("VVT-1",), True), (("VVT-2",), False),
                                             (("VT-1",), False)],
                         ids=["vendor-match", "vendor-other", "internal-id-only"])
def test_vb1_cp5_r10_vendor_visit_id_mapping(install: v.VB1Install, svc: Any, sim: Any,
                                             ids: tuple[str, ...], booked: bool) -> None:
    """CP5 R10-VT (v1r1 5, F2): the visit type is compared through
    binding.visit('VT-1').vendor_visit_type_id ('VVT-1') against the record's vendor ids.
    vendor-match -> F-ok OP_BOOKED (the record carries VVT-1, not the internal VT-1);
    vendor-other / internal-id-only -> F-unres readback. Discriminates 'compare the internal
    id' (vendor-match then fails, internal-id-only books) and dropping the clause."""
    seen: list[Appointment] = []

    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        _tapped(svc, sim, get_appointment=_readback_override(
            sim, seen, lambda a: replace(a, visit_type_ids=ids)))
        return sid, await book(svc, sid, o)

    sid, reply = run(go())
    assert len(seen) == 1 and seen[0].visit_type_ids == ("VVT-1",), seen
    if booked:
        op = v.op_id_of(install, sid, "op-1")
        v.assert_op_response(reply.body, kind="OP_BOOKED", retryable=False,
                             session_after="BOOKED_VERIFIED", callback=None, op_id=op,
                             client_op_id="op-1", confirmation=_confirmation(sim))
        v.assert_session(install, sid, status="BOOKED_VERIFIED", failures=0)
        v.assert_items(install, sid, set())
    else:
        _assert_unresolved(install, sid, reply, READBACK, written=True)


def test_vb1_cp5_r10_unbound_visit_type_never_reaches_book(install: v.VB1Install, svc: Any,
                                                           sim: Any) -> None:
    """CP5 R10-VTU (REACHABILITY CONTROL, not a CP5 discriminator): the worker holds one binding
    (book()'s LOOKUP). With VT-1 unbound at the LOOKUP and restored before B1 (wrapper), B1
    claims but the accepted CP4 step refuses before the adapter call (vb_booking.py:823-825):
    503, zero book and read-back calls, no OP_BOOKED. The R10 'unbound visit fails closed'
    clause is therefore not reachable through the service with the existing seams."""
    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        _set_binding(install, {**_BIND, "visit_types": {"VT-2": "VVT-2"}})

        def hook(gateway: str, _c: dict[str, Any], counts: Counter[str]) -> None:
            if gateway == "m05_vb_book_intent" and counts[gateway] == 1:
                _set_binding(install, _BIND)

        _tapped(svc, sim, hook)
        return sid, await book(svc, sid, o)

    sid, reply = run(go())
    assert (reply.status, body(reply)["kind"]) == (503, "TEMPORARILY_UNAVAILABLE"), reply
    assert (sim.calls["book"], sim.calls["get_appointment"]) == (0, 0)
    assert all(o["state"] != "VERIFIED" for o in v.ops_of(install, sid))


def test_vb1_cp5_r10_inactive_record_with_every_field_equal(install: v.VB1Install, svc: Any,
                                                            sim: Any) -> None:
    """CP5 R10-ACT: the real record with ONLY status changed to inactive (every other field
    equal, asserted) -> F-unres readback, item ref = stored ref. Discriminates dropping the
    active clause."""
    seen: list[Appointment] = []
    returned: list[Appointment] = []

    def inactive(a: Appointment) -> Appointment:
        out = replace(a, status="inactive")
        returned.append(out)
        return out

    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        _tapped(svc, sim, get_appointment=_readback_override(sim, seen, inactive))
        return sid, await book(svc, sid, o)

    sid, reply = run(go())
    assert len(seen) == 1 and seen[0].status == "active"
    assert replace(returned[0], status="active") == seen[0]
    _assert_unresolved(install, sid, reply, READBACK, written=True)


WRONG_REF: Final = "APPT-CP5-WRONG-REF-7f3a"


@pytest.mark.parametrize("profile", base.PROFILES)
def test_vb1_cp5_r10_wrong_returned_ref_is_unresolved(install: v.VB1Install, svc: Any, sim: Any,
                                                      profile: str) -> None:
    """CP5 R10-REF (v1r1 5, Q9; v1r2 C placement): a TEST-SIDE adapter wrapper (simulator
    unchanged) returns an otherwise fully matching active record carrying a different
    appointment_ref -> OP_UNRESOLVED / PENDING_STAFF, item ref = the STORED ref, no OP_BOOKED,
    and the different ref appears in no row of either clinic nor in the reply. Discriminates
    the worker substituting the stored ref for the returned one before R10, and dropping the
    ref clause."""
    seen: list[Appointment] = []

    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        _tapped(svc, sim, get_appointment=_readback_override(
            sim, seen, lambda a: replace(a, appointment_ref=WRONG_REF)))
        return sid, await book(svc, sid, o)

    sid, reply = run(go())
    assert len(seen) == 1 and seen[0].appointment_ref != WRONG_REF
    op = _assert_unresolved(install, sid, reply, READBACK, written=True)
    assert v.op_row(install, op)["appointment_ref"] == seen[0].appointment_ref
    assert WRONG_REF not in json.dumps(_snap(install)) and WRONG_REF not in reply.body


@pytest.mark.parametrize("finalizer", ["f_ok", "f_unres"])
def test_vb1_cp5_single_read_back_on_finalize_retry(install: v.VB1Install, sim: Any,
                                                    clock: v.FakeClock, finalizer: str) -> None:
    """CP5 R10-1READ (v1r1 5 / 9): the finalizer's item insert is faulted on attempt 1; the
    in-place retry reuses the in-memory read-back: exactly one get_appointment and one
    before_finalize_retry. f_ok: a pending staff_request (H1 while held after L) so F-ok
    inserts an item; f_unres: readback_mismatch:provider (fires once, so a second read would
    MATCH and book). Discriminates 'a second read-back on retry'."""
    p = v.Pauses()
    s1, s2 = v.service(install, sim, clock, "w1", p), v.service(install, sim, clock, "w2")

    async def go() -> tuple[str, Any]:
        sid = await verified(s1)
        o = await offer(s1, sid)
        p.hold("after_lease_check")
        task = asyncio.create_task(book(s1, sid, o))
        try:
            await asyncio.wait_for(p.reached("after_lease_check"), BOUND)
            if finalizer == "f_ok":
                assert (await s2.handoff(v.auth(), sid, "staff_request")).status == 200
                v.set_hook(install, GW_FOK, 1)
            else:
                sim.arm("readback_mismatch:provider")
                v.set_hook(install, GW_FUNRES, 1)
            p.release("after_lease_check")
            done, _p = await asyncio.wait({task}, timeout=BOUND)
            assert task in done, "the booking did not finish"
            return sid, task.result()
        finally:
            with contextlib.suppress(KeyError):
                p.release("after_lease_check")
            await v.settle(task)

    sid, reply = run(go())
    assert sim.calls["get_appointment"] == 1, ("a second read-back", dict(sim.calls))
    assert p.seen.count("before_finalize_retry") == 1, p.seen
    op = v.op_id_of(install, sid, "op-1")
    if finalizer == "f_ok":
        v.assert_op_response(reply.body, kind="OP_BOOKED", retryable=False,
                             session_after="BOOKED_VERIFIED", callback=v.CALLBACK, op_id=op,
                             client_op_id="op-1", confirmation=_confirmation(sim))
        v.assert_items(install, sid, {("staff_request", "")})
    else:
        _assert_unresolved(install, sid, reply, READBACK, written=True)
    assert sim.calls["book"] == 1


# --- 4. F2: confirmation built by the F-ok gateway (v1r1 sections 5, 8) ------------------------


def _fok_cmd(world: w.World, *, key: str = "writ", worker: str = w.WORKER, attempt: int = 1,
             **readback: Any) -> dict[str, Any]:
    """The real F-ok command on the world's WRITTEN op (or `key`), readback fields replaced;
    a value of `_DROP` removes that key."""
    cmd = w.command(world, GW_FOK, A)
    rb = {k: x for k, x in {**cmd["readback"], **readback}.items() if x is not _DROP}
    return {**cmd, "op_id": world.clinics[A].ops[key], "worker_id": worker, "attempt": attempt,
            "readback": rb}


_DROP: Final = object()

#: case -> (start_utc, zone, expected start_local, expected "<day words> at <HH:MM>")
_TZ_CASES: Final = {
    "ny-fold1": ("2027-11-07T05:30:00Z", v.NY, "2027-11-07T01:30:00-04:00",
                 "Sunday November 7 at 01:30"),
    "ny-fold2": ("2027-11-07T06:30:00Z", v.NY, "2027-11-07T01:30:00-05:00",
                 "Sunday November 7 at 01:30"),
    "phoenix": ("2027-03-15T17:00:00Z", v.AZ, "2027-03-15T10:00:00-07:00",
                "Monday March 15 at 10:00"),
    "kolkata": ("2027-03-15T14:30:00Z", "Asia/Kolkata", "2027-03-15T20:00:00+05:30",
                "Monday March 15 at 20:00"),
}
#: two connection TimeZone settings; neither equals any case zone, so an offset taken from the
#: connection (or from local wall time only) cannot produce the expected bytes
_CONN_TZ: Final = ("UTC", "Pacific/Chatham")
PROV_EDGE: Final = "Dr. \"Q\" \\ Back\x01\x1f\x7f é 中 \U0001f600"
LOC_EDGE: Final = "Suite\t2\n  ﻿ \U00010000\U0010ffff"


def _world_conf(start_local: str, zone: str, provider: str = "Dr. World",
                location: str = "World Suite") -> dict[str, str]:
    return {"appointment_ref": WORLD_REF, "start_local": start_local, "time_zone": zone,
            "provider_display": provider, "location_display": location}


@pytest.mark.parametrize("conn_tz", _CONN_TZ)
@pytest.mark.parametrize("case", sorted(_TZ_CASES))
def test_vb1_cp5_f2_start_local_offset_and_english_words(install: v.VB1Install, world: w.World,
                                                         case: str, conn_tz: str) -> None:
    """CP5 F2-TZ (v1r1 8): start_local carries the read-back INSTANT's own offset (both NY
    fold instants 01:30-04:00 / 01:30-05:00, Phoenix -07:00, Kolkata +05:30), with English day
    and month words, independent of the connection TimeZone: the stored bytes equal Python's
    canonical encoding under `conn_tz`, and a rolled-back call of the same command under the
    other setting returned byte-identical bytes. Discriminates offset-from-wall-time (fold2),
    offset-from-connection-TimeZone, and locale-dependent words."""
    start, zone, local, words = _TZ_CASES[case]
    other_tz = next(z for z in _CONN_TZ if z != conn_tz)
    op = world.clinics[A].ops["writ"]
    cmd = _fok_cmd(world, start_utc=start, time_zone=zone)
    before = _snap(install)
    probe = _gw_tz(install, "book_finalize_ok", cmd, other_tz, rollback=True)
    assert _snap(install) == before, "the rolled-back probe left a write"
    out = w.assert_success(_gw_tz(install, "book_finalize_ok", cmd, conn_tz))
    stored = v.stored_response(install, op)
    conf = _world_conf(local, zone)
    data = v.assert_op_response(stored, kind="OP_BOOKED", retryable=False,
                                session_after="BOOKED_VERIFIED", callback=None, op_id=op,
                                client_op_id="world-writ", confirmation=conf)
    assert stored == _booked_bytes(op, "world-writ", None, conf)
    assert words + "." in data["text"], data["text"]
    assert out.get("response_json") == stored, "the returned bytes differ from the stored bytes"
    assert w.assert_success(probe).get("response_json") == stored, \
        f"the connection TimeZone changed the bytes ({other_tz} vs {conn_tz})"


def test_vb1_cp5_f2_display_strings_are_encoded_exactly(install: v.VB1Install,
                                                        world: w.World) -> None:
    """CP5 F2-ESC (v1r1 8): display strings with a quote, backslash, controls, DEL, non-ASCII,
    a line separator, a BOM and astral characters: the stored response equals
    json.dumps(ensure_ascii=True, separators=(",", ":")) of the expected object, byte for
    byte. Discriminates an unescaped display string."""
    op = world.clinics[A].ops["writ"]
    cmd = _fok_cmd(world, provider_display=PROV_EDGE, location_display=LOC_EDGE)
    w.assert_success(v.gw(install, "book_finalize_ok", cmd))
    stored = v.stored_response(install, op)
    conf = _world_conf("2027-03-15T10:30:00-04:00", v.NY, PROV_EDGE, LOC_EDGE)
    v.assert_op_response(stored, kind="OP_BOOKED", retryable=False,
                         session_after="BOOKED_VERIFIED", callback=None, op_id=op,
                         client_op_id="world-writ", confirmation=conf)
    assert stored == _booked_bytes(op, "world-writ", None, conf)
    assert stored.isascii()


@pytest.mark.parametrize("case", [*sorted(_TZ_CASES), "escapes"])
def test_vb1_cp5_f2_python_text_equals_gateway_text(install: v.VB1Install, world: w.World,
                                                    case: str) -> None:
    """CP5 F2-PARITY (v1r1 5 / 10): vb_text.confirmation_text(read_back, time_zone) (imported
    here: CP5-only) equals the gateway's stored base sentence for the same inputs (no callback,
    so the text is the base sentence alone)."""
    from haloflow.m05.vb_text import confirmation_text

    start, zone, _local, _words = _TZ_CASES.get(case, _TZ_CASES["ny-fold2"])
    prov, loc = (PROV_EDGE, LOC_EDGE) if case == "escapes" else ("Dr. World", "World Suite")
    w.assert_success(v.gw(install, "book_finalize_ok", _fok_cmd(
        world, start_utc=start, time_zone=zone, provider_display=prov, location_display=loc)))
    text = json.loads(v.stored_response(install, world.clinics[A].ops["writ"]))["text"]
    t0 = datetime.fromisoformat(start.replace("Z", "+00:00")).astimezone(UTC)
    appt = Appointment(WORLD_REF, v.PRACTICE_A, "P1", "active", t0, t0 + timedelta(minutes=30),
                       "D-NY", "PR-1", "L-1", ("VVT-1",), prov, loc, None)
    assert confirmation_text(appt, zone) == text


_FOK_BAD: Final[dict[str, dict[str, Any]]] = {
    "other-ref": {"appointment_ref": f"APPT-{A}-OTHER"},
    "start-offset-form": {"start_utc": "2027-03-15T14:30:00+00:00"},
    "start-space": {"start_utc": "2027-03-15 14:30:00Z"},
    "start-fraction": {"start_utc": "2027-03-15T14:30:00.000Z"},
    "start-invalid-date": {"start_utc": "2027-02-30T10:00:00Z"},
    "start-empty": {"start_utc": ""},
    "start-number": {"start_utc": 0},
    "zone-unknown": {"time_zone": "Not/AZone"},
    "zone-empty": {"time_zone": ""},
    "provider-empty": {"provider_display": ""},
    "location-null": {"location_display": None},
    "provider-missing": {"provider_display": _DROP},
    "ref-missing": {"appointment_ref": _DROP},
}


@pytest.mark.parametrize("bad", sorted(_FOK_BAD))
def test_vb1_cp5_f_ok_malformed_readback_is_p0001_write_free(install: v.VB1Install,
                                                             world: w.World, bad: str) -> None:
    """CP5 F2-BAD (v1r1 5 / 8): a readback ref different from the stored ref, a start_utc not
    in the exact Z form or not a real instant, an unknown or empty zone, an empty / null /
    missing value -> P0001, nothing written (both clinics byte-identical). Discriminates
    dropping the gateway ref backstop and each validation."""
    before = _snap(install)
    out = v.gw(install, "book_finalize_ok", _fok_cmd(world, **_FOK_BAD[bad]))
    assert (out.get("outcome"), out.get("sqlstate")) == ("error", "P0001"), out
    assert out.get("message") != v.SKELETON, "the CP5 F-ok body is not implemented"
    assert _snap(install) == before


def _isolate_state(install: v.VB1Install, world: w.World, key: str) -> None:
    """Give op `key` the caller's live lease and the readback ref, so only its STATE can
    refuse (as CP4 probe D15)."""
    _owner(install, "UPDATE {schema}.m05_vb_operations SET lease_owner = %s, lease_until = %s,"
           " appointment_ref = %s WHERE op_id = %s",
           (w.WORKER, w.NOW + timedelta(seconds=30), WORLD_REF, world.clinics[A].ops[key]))


@pytest.mark.parametrize("case", ["stale_owner", "intent_op", "terminal_op"])
def test_vb1_cp5_f_ok_precondition_refusals_are_p0003(install: v.VB1Install, world: w.World,
                                                      case: str) -> None:
    """CP5 F-OK-PRE (v1r1 8): another worker, an INTENT op, a terminal op (each isolated so only
    the named clause fails) -> P0003 VB_STALE_LEASE, nothing written."""
    if case != "stale_owner":
        _isolate_state(install, world, "book" if case == "intent_op" else "term")
    cmd = (_fok_cmd(world, worker="w9") if case == "stale_owner"
           else _fok_cmd(world, key="book" if case == "intent_op" else "term"))
    before = _snap(install)
    w.assert_stale_lease(v.gw(install, "book_finalize_ok", cmd))
    assert _snap(install) == before


# --- 5. F-ok effects (v1r1 section 8) ------------------------------------------------------------

_FOK_EFFECTS: Final = ("plain", "pending", "pending-no-callback", "reason-already-done",
                       "end-requested", "failures-2")


@pytest.mark.parametrize("case", _FOK_EFFECTS)
def test_vb1_cp5_f_ok_effects(install: v.VB1Install, world: w.World, case: str) -> None:
    """CP5 F-OK-FX (v1r1 8): op VERIFIED (ref kept, terminal_at = now); session BOOKED_VERIFIED,
    SIMULATED, finalized_at = now, pointer null, last_op kept; failures and end_requested
    KEPT; an item for every PENDING reason (handoff_done = reasons) and callback = the clinic's
    callback_text only when this transaction inserted an item (else null, no callback
    sentence); returned bytes = stored bytes; clinic B unchanged. Discriminates: F-ok clears
    end_requested; F-ok without the pending-reason items; callback set with no item (plain,
    reason-already-done, pending-no-callback); failures changed."""
    me = world.clinics[A]
    sid, op = me.sessions["writ"], me.ops["writ"]
    sets = {"pending": "handoff_reasons = ARRAY['staff_request']",
            "pending-no-callback": "handoff_reasons = ARRAY['staff_request']",
            "reason-already-done": "handoff_reasons = ARRAY['staff_request'],"
                                   " handoff_done = ARRAY['staff_request']",
            "end-requested": "end_requested = 'done', end_requested_at = %s",
            "failures-2": "failures = 2"}.get(case)
    if sets is not None:
        params: tuple[Any, ...] = (w.NOW, sid) if "%s" in sets else (sid,)
        _owner(install, "UPDATE {schema}.m05_vb_call_sessions SET " + sets
               + " WHERE session_id = %s", params)
    if case == "pending-no-callback":
        _no_callback(install)
    other = w.snapshot(install, v.CLINIC_B)
    out = w.assert_success(v.gw(install, "book_finalize_ok", _fok_cmd(world)))
    item = case in ("pending", "pending-no-callback")
    callback = v.CALLBACK if case == "pending" else None
    stored = v.stored_response(install, op)
    v.assert_op_response(stored, kind="OP_BOOKED", retryable=False,
                         session_after="BOOKED_VERIFIED", callback=callback, op_id=op,
                         client_op_id="world-writ",
                         confirmation=_world_conf("2027-03-15T10:30:00-04:00", v.NY))
    assert out.get("response_json") == stored
    row = v.op_row(install, op)
    assert (row["state"], row["appointment_ref"], row["terminal_at"]) == (
        "VERIFIED", WORLD_REF, w.NOW), row
    srow = v.session_row(install, sid)
    v.assert_session(install, sid, status="BOOKED_VERIFIED", last_op=op,
                     failures=2 if case == "failures-2" else 0)
    assert srow["end_requested"] == ("done" if case == "end-requested" else None), srow
    assert _finalized(install, sid) == ("SIMULATED", w.NOW)
    v.assert_items(install, sid, {("staff_request", "")} if item else set())
    if item:
        assert srow["handoff_done"] == ["staff_request"], srow
        assert v.q(install, "SELECT callback_text FROM {schema}.m05_vb_items WHERE"
                   " session_id = %s", (sid,)) == [(callback,)]
    assert w.snapshot(install, v.CLINIC_B) == other


def test_vb1_cp5_f_ok_item_seam_fires_only_with_items(install: v.VB1Install,
                                                      world: w.World) -> None:
    """CP5 F-OK-SEAM (v1r1 8): with the F-ok item seam armed through attempt 3, a session with a
    pending reason is refused on attempts 1-3 with nothing written; a session without one
    (no item to insert) commits on attempt 1."""
    me = world.clinics[A]
    v.set_hook(install, GW_FOK, 3)
    _owner(install, "UPDATE {schema}.m05_vb_call_sessions SET handoff_reasons ="
           " ARRAY['staff_request'] WHERE session_id = %s", (me.sessions["writ"],))
    before = _snap(install)
    for attempt in (1, 2, 3):
        out = v.gw(install, "book_finalize_ok", _fok_cmd(world, attempt=attempt))
        assert (out.get("outcome"), out.get("sqlstate"), out.get("message")) == (
            "error", "P0001", "VB_ITEM_FAULT"), out
        assert _snap(install) == before, f"a faulted F-ok attempt {attempt} wrote"
    _owner(install, "UPDATE {schema}.m05_vb_call_sessions SET handoff_reasons = '{}'"
           " WHERE session_id = %s", (me.sessions["writ"],))
    w.assert_success(v.gw(install, "book_finalize_ok", _fok_cmd(world)))
    assert v.op_row(install, me.ops["writ"])["state"] == "VERIFIED"


async def _held_after_l_with_h1(s1: Any, s2: Any, p: v.Pauses, sid: str,
                                o: dict[str, Any]) -> Any:
    p.hold("after_lease_check")
    task = asyncio.create_task(book(s1, sid, o))
    await asyncio.wait_for(p.reached("after_lease_check"), BOUND)
    assert (await s2.handoff(v.auth(), sid, "staff_request")).status == 200
    return task


def test_vb1_cp5_f_ok_item_fault_on_every_attempt_is_503(install: v.VB1Install, sim: Any,
                                                         clock: v.FakeClock) -> None:
    """CP5 F-OK-EXH (v1r1 9): H1 staff_request while the booking is held after L; the F-ok item
    insert faulted on attempts 1-3 -> 503 TEMPORARILY_UNAVAILABLE; the op stays WRITTEN with no
    response, the pointer is kept, no item, failures 0, one book and one read-back, two
    before_finalize_retry. Discriminates exhaustion answered PENDING_CONFIRMATION / a stored
    response / a second read."""
    p = v.Pauses()
    s1, s2 = v.service(install, sim, clock, "w1", p), v.service(install, sim, clock, "w2")

    async def go() -> tuple[str, Any]:
        sid = await verified(s1)
        o = await offer(s1, sid)
        task = await _held_after_l_with_h1(s1, s2, p, sid, o)
        try:
            v.set_hook(install, GW_FOK, 3)
            p.release("after_lease_check")
            done, _p = await asyncio.wait({task}, timeout=BOUND)
            assert task in done, "the booking did not finish"
            return sid, task.result()
        finally:
            with contextlib.suppress(KeyError):
                p.release("after_lease_check")
            await v.settle(task)

    sid, reply = run(go())
    assert (reply.status, body(reply)["kind"]) == (503, "TEMPORARILY_UNAVAILABLE"), reply
    op = v.op_id_of(install, sid, "op-1")
    row = v.op_row(install, op)
    assert (row["state"], row["response_json"], row["terminal_at"]) == ("WRITTEN", None, None)
    v.assert_session(install, sid, status="BOOKING", failures=0,
                     pending=frozenset({"staff_request"}))
    v.assert_items(install, sid, set())
    assert (sim.calls["book"], sim.calls["get_appointment"]) == (1, 1), dict(sim.calls)
    assert p.seen.count("before_finalize_retry") == 2 and "after_finalize" not in p.seen, p.seen


@pytest.mark.parametrize("finalizer", ["f_ok", "f_unres"])
def test_vb1_cp5_finalizer_stale_lease_is_pending_confirmation(
        install: v.VB1Install, sim: Any, clock: v.FakeClock, finalizer: str) -> None:
    """CP5 F-STALE (v1r1 9): held at before_finalize, another worker takes the lease (owner
    seam); the finalizer's P0003 -> 200 PENDING_CONFIRMATION, nothing written (op WRITTEN, no
    response, no item, session BOOKING), no retry. Discriminates the stale case answered 503
    or retried."""
    p = v.Pauses()
    s1 = v.service(install, sim, clock, "w1", p)

    async def go() -> tuple[str, Any]:
        sid = await verified(s1)
        o = await offer(s1, sid)
        if finalizer == "f_unres":
            sim.arm("readback_fail")
        p.hold("before_finalize")
        task = asyncio.create_task(book(s1, sid, o))
        try:
            await asyncio.wait_for(p.reached("before_finalize"), BOUND)
            _stale(install, v.op_id_of(install, sid, "op-1"))
            p.release("before_finalize")
            done, _p = await asyncio.wait({task}, timeout=BOUND)
            assert task in done, "the booking did not finish"
            return sid, task.result()
        finally:
            with contextlib.suppress(KeyError):
                p.release("before_finalize")
            await v.settle(task)

    sid, reply = run(go())
    assert (reply.status, body(reply)["kind"]) == (200, "PENDING_CONFIRMATION"), reply
    row = v.op_row(install, v.op_id_of(install, sid, "op-1"))
    assert (row["state"], row["response_json"]) == ("WRITTEN", None), row
    v.assert_session(install, sid, status="BOOKING", failures=0)
    v.assert_items(install, sid, set())
    assert "before_finalize_retry" not in p.seen and sim.calls["book"] == 1


# --- 6. F-unres gateway (v1r1 section 7) ---------------------------------------------------------


def _funres_target(install: v.VB1Install, world: w.World, state: str) -> tuple[str, str, str]:
    """(op_id, session_id, client_op_id) of a world op in `state`, leased to w1; UNKNOWN is
    reached through the real B2 UNKNOWN on the INTENT op."""
    me = world.clinics[A]
    if state == "WRITTEN":
        return me.ops["writ"], me.sessions["writ"], "world-writ"
    if state == "UNKNOWN":
        out = w.assert_success(v.gw(install, "book_record", {
            **w.command(world, GW_B2, A),
            "normalised": {"kind": "UNKNOWN", "appointment_ref": None}}))
        assert out.get("outcome") == "UNKNOWN", out
    assert v.op_row(install, me.ops["book"])["state"] == state
    return me.ops["book"], me.sessions["book"], "world-book"


def _funres_cmd(world: w.World, op: str, cause: Any, *, worker: str = w.WORKER,
                attempt: int = 1) -> dict[str, Any]:
    return {**w.command(world, GW_FUNRES, A), "op_id": op, "worker_id": worker,
            "attempt": attempt, "cause": cause}


_ACCEPTED: Final = (("WRITTEN", READBACK), ("INTENT", NONE_FOUND), ("INTENT", AMBIGUOUS),
                    ("UNKNOWN", NONE_FOUND), ("UNKNOWN", AMBIGUOUS))


@pytest.mark.parametrize(("state", "cause"), _ACCEPTED)
def test_vb1_cp5_f_unres_cause_state_accepted(install: v.VB1Install, world: w.World, state: str,
                                              cause: str) -> None:
    """CP5 F-UNRES-OK (v1r1 7): readback only from WRITTEN; none_found / ambiguous only from
    INTENT or UNKNOWN. Effects: op UNRESOLVED (terminal_at = now); session PENDING_STAFF,
    SIMULATED, finalized_at = now, pointer null, last_op kept, failures unchanged (0); one cause
    item with may_land_late TRUE and appointment_ref = the op's ref when WRITTEN, else NULL;
    OP_UNRESOLVED with the configured callback; returned = stored. Discriminates may_land_late
    false and the item ref dropped / always set."""
    op, sid, cop = _funres_target(install, world, state)
    other = w.snapshot(install, v.CLINIC_B)
    out = w.assert_success(v.gw(install, "book_finalize_unresolved", _funres_cmd(world, op, cause)))
    stored = v.stored_response(install, op)
    v.assert_op_response(stored, kind="OP_UNRESOLVED", retryable=False,
                         session_after="PENDING_STAFF", callback=v.CALLBACK, op_id=op,
                         client_op_id=cop)
    assert out.get("response_json") == stored
    row = v.op_row(install, op)
    assert (row["state"], row["terminal_at"]) == ("UNRESOLVED", w.NOW), row
    v.assert_session(install, sid, status="PENDING_STAFF", last_op=op, failures=0)
    assert _finalized(install, sid) == ("SIMULATED", w.NOW)
    ref = WORLD_REF if state == "WRITTEN" else None
    assert _cause_items(install, sid) == [(cause, ref, True)], _cause_items(install, sid)
    v.assert_items(install, sid, {(cause, "")})
    assert w.snapshot(install, v.CLINIC_B) == other


_REFUSED: Final = (("WRITTEN", NONE_FOUND), ("WRITTEN", AMBIGUOUS), ("INTENT", READBACK),
                   ("UNKNOWN", READBACK))


@pytest.mark.parametrize(("state", "cause"), _REFUSED)
def test_vb1_cp5_f_unres_cause_state_refused(install: v.VB1Install, world: w.World, state: str,
                                             cause: str) -> None:
    """CP5 F-UNRES-PAIR (v1r1 7: 'a wrong state gives P0003'): a valid cause from the wrong
    state -> P0003 VB_STALE_LEASE, nothing written. Discriminates dropping the cause/state
    check."""
    op, _sid, _cop = _funres_target(install, world, state)
    before = _snap(install)
    w.assert_stale_lease(v.gw(install, "book_finalize_unresolved", _funres_cmd(world, op, cause)))
    assert _snap(install) == before


@pytest.mark.parametrize("case", ["stale_owner", "terminal_op"])
def test_vb1_cp5_f_unres_owner_and_terminal_refused(install: v.VB1Install, world: w.World,
                                                    case: str) -> None:
    """CP5 F-UNRES-PRE (v1r1 7): another worker on the WRITTEN op, or a terminal op given the
    caller's live lease (only the state clause can refuse) -> P0003, nothing written."""
    me = world.clinics[A]
    if case == "terminal_op":
        _isolate_state(install, world, "term")
        cmd = _funres_cmd(world, me.ops["term"], READBACK)
    else:
        cmd = _funres_cmd(world, me.ops["writ"], READBACK, worker="w9")
    before = _snap(install)
    w.assert_stale_lease(v.gw(install, "book_finalize_unresolved", cmd))
    assert _snap(install) == before


@pytest.mark.parametrize(("state", "cause"), [
    ("WRITTEN", "temporarily_unavailable"), ("INTENT", "temporarily_unavailable"),
    ("UNKNOWN", "temporarily_unavailable"), ("WRITTEN", "retry_limit"), ("WRITTEN", ""),
    ("WRITTEN", "WRITE_UNCONFIRMED_READBACK"), ("WRITTEN", 7), ("WRITTEN", None)])
def test_vb1_cp5_f_unres_invalid_cause_is_p0001(install: v.VB1Install, world: w.World,
                                                state: str, cause: Any) -> None:
    """CP5 F-UNRES-CAUSE (v1r1 7, Q6): any cause other than the three, including
    temporarily_unavailable (transient, never stored), from an otherwise valid owner and state
    -> P0001, nothing written. Discriminates temporarily_unavailable accepted."""
    op, _sid, _cop = _funres_target(install, world, state)
    before = _snap(install)
    out = v.gw(install, "book_finalize_unresolved", _funres_cmd(world, op, cause))
    assert (out.get("outcome"), out.get("sqlstate")) == ("error", "P0001"), out
    assert out.get("message") != v.SKELETON, "the CP5 F-unres body is not implemented"
    assert _snap(install) == before


@pytest.mark.parametrize("case", ["pending", "no-callback", "failures-2"])
def test_vb1_cp5_f_unres_effects(install: v.VB1Install, world: w.World, case: str) -> None:
    """CP5 F-UNRES-FX (v1r1 7): pending reasons plus the cause item (handoff_done = reasons,
    callback_text copied); no configured callback -> callback null and the no-time sentence;
    failures 2 stays 2 (no retry_limit item). Discriminates F-unres incrementing failures and
    F-unres without the pending-reason items."""
    me = world.clinics[A]
    sid, op = me.sessions["writ"], me.ops["writ"]
    if case == "pending":
        _owner(install, "UPDATE {schema}.m05_vb_call_sessions SET handoff_reasons ="
               " ARRAY['staff_request'] WHERE session_id = %s", (sid,))
    elif case == "no-callback":
        _no_callback(install)
    else:
        _owner(install, "UPDATE {schema}.m05_vb_call_sessions SET failures = 2 WHERE"
               " session_id = %s", (sid,))
    w.assert_success(v.gw(install, "book_finalize_unresolved", _funres_cmd(world, op, READBACK)))
    callback = None if case == "no-callback" else v.CALLBACK
    v.assert_op_response(v.stored_response(install, op), kind="OP_UNRESOLVED", retryable=False,
                         session_after="PENDING_STAFF", callback=callback, op_id=op,
                         client_op_id="world-writ")
    v.assert_session(install, sid, status="PENDING_STAFF", last_op=op,
                     failures=2 if case == "failures-2" else 0)
    want = {(READBACK, "")} | ({("staff_request", "")} if case == "pending" else set())
    v.assert_items(install, sid, want)
    assert _cause_items(install, sid) == [(READBACK, WORLD_REF, True)]
    if case == "pending":
        assert v.session_row(install, sid)["handoff_done"] == ["staff_request"]
        assert v.q(install, "SELECT callback_text FROM {schema}.m05_vb_items WHERE"
                   " session_id = %s AND reason = 'staff_request'", (sid,)) == [(v.CALLBACK,)]


def test_vb1_cp5_f_unres_exhausted_is_503_op_stays_written(install: v.VB1Install, sim: Any,
                                                           clock: v.FakeClock) -> None:
    """CP5 F-UNRES-EXH (T25c CP5 half; v1r1 9): readback_fail and the F-unres item insert
    faulted on attempts 1-3 -> 503; op WRITTEN, no response, pointer kept, no item, failures 0,
    two before_finalize_retry, one book and one read-back. R resolves it at CP6."""
    p = v.Pauses()
    s1 = v.service(install, sim, clock, "w1", p)

    async def go() -> tuple[str, Any]:
        sid = await verified(s1)
        o = await offer(s1, sid)
        sim.arm("readback_fail")
        v.set_hook(install, GW_FUNRES, 3)
        return sid, await book(s1, sid, o)

    sid, reply = run(go())
    assert (reply.status, body(reply)["kind"]) == (503, "TEMPORARILY_UNAVAILABLE"), reply
    row = v.op_row(install, v.op_id_of(install, sid, "op-1"))
    assert (row["state"], row["response_json"], row["terminal_at"]) == ("WRITTEN", None, None)
    v.assert_session(install, sid, status="BOOKING", failures=0)
    v.assert_items(install, sid, set())
    assert p.seen.count("before_finalize_retry") == 2, p.seen
    assert (sim.calls["book"], sim.calls["get_appointment"]) == (1, 1), dict(sim.calls)


# --- 7. request-path attribution (v1r1 section 6) -----------------------------------------------


def _setup_attribution(s: Any, setup: str) -> None:
    """Simulator seams only (applied after the offer is minted)."""
    if setup in ("error_before_write", "timeout_after_write", "ack_lost_after_commit"):
        s.arm(setup)
    elif setup == "ours_ne":  # our patient's appointment in the slot, no correlation
        s.external_book(A, "SLOT-NY-0001", "P1")
        s.arm("error_before_write")
    elif setup == "other":  # another patient's appointment in the slot
        s.external_book(A, "SLOT-NY-0001", "P2")
        s.arm("error_before_write")
    elif setup == "other_occupied":  # generic: the occupied-slot error is UNKNOWN (T15g)
        s.external_book(A, "SLOT-NY-0001", "P2")
    elif setup == "ln":
        s.arm("timeout_after_write")
    elif setup == "lu":
        s.arm("error_before_write")
        s.arm("attribution_read_fail")
    else:
        raise AssertionError(setup)


def _ln_override(s: Any) -> Override:
    """TEST-SIDE adapter wrapper (no simulator seam yields two matching active records for one
    slot): the real single matching record plus a copy under another ref -> LN."""
    async def lst(*args: Any, **kwargs: Any) -> Any:
        got = await s.list_patient_appointments(*args, **kwargs)
        assert isinstance(got, list) and len(got) == 1, got
        return [*got, replace(got[0], appointment_ref=got[0].appointment_ref + "-DUP")]
    return lst


#: id -> (profile, setup, expected: "BOOKED" or the F-unres cause, pinned list calls or None)
_ATTR: Final[dict[str, tuple[str, str, str, int | None]]] = {
    "athena-open-l0": ("athena-sim", "error_before_write", NONE_FOUND, 1),
    "athena-occ-ours-a-eq-timeout": ("athena-sim", "timeout_after_write", "BOOKED", 0),
    "athena-occ-ours-a-eq-ack-lost": ("athena-sim", "ack_lost_after_commit", "BOOKED", 0),
    "athena-occ-ours-a-ne": ("athena-sim", "ours_ne", AMBIGUOUS, None),
    "athena-occ-other-l0": ("athena-sim", "other", NONE_FOUND, 1),
    "athena-unk": ("athena-sim", "lu", AMBIGUOUS, None),
    "generic-na-l0-error": ("generic-sim", "error_before_write", NONE_FOUND, 1),
    "generic-na-l0-occupied": ("generic-sim", "other_occupied", NONE_FOUND, 1),
    "generic-na-l1": ("generic-sim", "timeout_after_write", AMBIGUOUS, 1),
    "generic-na-ln": ("generic-sim", "ln", AMBIGUOUS, 1),
    "generic-na-lu": ("generic-sim", "lu", AMBIGUOUS, 1),
}


@pytest.mark.parametrize(("profile", "path"), [(p, k) for k, (p, *_r) in _ATTR.items()],
                         ids=list(_ATTR))
def test_vb1_cp5_attribution_outcome(install: v.VB1Install, svc: Any, sim: Any, profile: str,
                                     path: str) -> None:
    """CP5 ATTR-<path> (v1r1 6): one row per reachable classifier outcome per profile, B2
    UNKNOWN first. athena: OPEN/L0 -> ABSENT none_found; OCC_OURS_A + EQ (timeout or lost ack
    after the write) -> FOUND -> B2 WRITTEN -> read-back -> F-ok OP_BOOKED; OCC_OURS_A + NE ->
    UNDETERMINED ambiguous; OCC_OTHER/L0 -> ABSENT; read_slot UNK -> UNDETERMINED. generic: NA/L0
    (error before write, or the generic occupied error) -> ABSENT; NA/L1 -> UNDETERMINED (no
    readable correlation); NA/LN (test-side list wrapper, disclosed) -> UNDETERMINED; LU ->
    UNDETERMINED. generic never calls read_slot; book == 1; get_appointment only after FOUND.
    Discriminates FOUND without the read-back, generic calling read_slot / taking its UNKNOWN as
    S, and the request path calling book again."""
    _profile, setup, expect, list_calls = _ATTR[path]

    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        _setup_attribution(sim, setup)
        if setup == "ln":
            _tapped(svc, sim, list_patient_appointments=_ln_override(sim))
        return sid, await book(svc, sid, o)

    sid, reply = run(go())
    athena = profile == "athena-sim"
    assert sim.calls["book"] == 1, dict(sim.calls)
    assert sim.calls["read_slot"] == (1 if athena else 0), dict(sim.calls)
    if list_calls is not None:
        assert sim.calls["list_patient_appointments"] == list_calls, dict(sim.calls)
    if expect == "BOOKED":
        op = v.op_id_of(install, sid, "op-1")
        v.assert_op_response(reply.body, kind="OP_BOOKED", retryable=False,
                             session_after="BOOKED_VERIFIED", callback=None, op_id=op,
                             client_op_id="op-1", confirmation=_confirmation(sim))
        row = v.op_row(install, op)
        assert (row["state"], row["appointment_ref"]) == (
            "VERIFIED", _confirmation(sim)["appointment_ref"]), row
        v.assert_session(install, sid, status="BOOKED_VERIFIED", failures=0)
        v.assert_items(install, sid, set())
        assert sim.calls["get_appointment"] == 1, "FOUND without its own read-back"
    else:
        _assert_unresolved(install, sid, reply, expect, written=False)
        assert sim.calls["get_appointment"] == 0, dict(sim.calls)


def _failing(s: Any, name: str, mode: str) -> Override:
    """TEST-SIDE read failure (counted on the simulator): an Unknown answer or a raise."""
    async def fail(*_args: Any, **_kwargs: Any) -> Any:
        s.calls[name] += 1
        if mode == "raise":
            raise ConnectionError("synthetic transport failure")
        if mode == "timeout":
            raise TimeoutError("synthetic read timeout")
        return SlotState(SlotStateKind.UNKNOWN) if name == "read_slot" else Unknown("probe")
    return fail


_READFAIL: Final[dict[str, tuple[str, str, str]]] = {
    "athena-slot-unknown": ("athena-sim", "read_slot", "unknown"),
    "athena-slot-raise": ("athena-sim", "read_slot", "raise"),
    "athena-list-unknown": ("athena-sim", "list_patient_appointments", "unknown"),
    "athena-list-raise": ("athena-sim", "list_patient_appointments", "raise"),
    "generic-list-unknown": ("generic-sim", "list_patient_appointments", "unknown"),
    "generic-list-raise": ("generic-sim", "list_patient_appointments", "raise"),
    "generic-list-timeout": ("generic-sim", "list_patient_appointments", "timeout"),
}


@pytest.mark.parametrize(("profile", "case"), [(p, k) for k, (p, *_r) in _READFAIL.items()],
                         ids=list(_READFAIL))
def test_vb1_cp5_attribution_read_failure_is_never_absent(install: v.VB1Install, svc: Any,
                                                          sim: Any, profile: str,
                                                          case: str) -> None:
    """CP5 ATTR-RF (v1r1 6, Q5): error before write, so the true answer would be ABSENT
    (OPEN/L0 or NA/L0); one attribution read answers Unknown or raises a transport error /
    timeout (test-side wrapper). -> UNDETERMINED (write_unconfirmed_ambiguous), never
    none_found. Discriminates 'an attribution read failure is classified as absence'."""
    _p, name, mode = _READFAIL[case]

    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        sim.arm("error_before_write")
        _tapped(svc, sim, overrides={name: _failing(sim, name, mode)})
        return sid, await book(svc, sid, o)

    sid, reply = run(go())
    assert sim.calls[name] == 1, dict(sim.calls)
    _assert_unresolved(install, sid, reply, AMBIGUOUS, written=False)
    assert sim.calls["book"] == 1


_READS: Final = ("ad:read_slot", "ad:list_patient_appointments", "ad:get_appointment")


@pytest.mark.parametrize(("profile", "setup", "reads"), [
    ("athena-sim", "error_before_write", ["ad:read_slot", "ad:list_patient_appointments"]),
    ("athena-sim", "timeout_after_write", ["ad:read_slot", "ad:get_appointment"]),
    ("athena-sim", "none", ["ad:get_appointment"]),
    ("generic-sim", "error_before_write", ["ad:list_patient_appointments"]),
    ("generic-sim", "timeout_after_write", ["ad:list_patient_appointments"]),
], ids=["athena-open-l0", "athena-found", "athena-written", "generic-l0", "generic-l1"])
def test_vb1_cp5_attribution_l_before_every_read(install: v.VB1Install, svc: Any, sim: Any,
                                                 profile: str, setup: str,
                                                 reads: list[str]) -> None:
    """CP5 ATTR-L (v1r1 4 / 6): in the combined gateway + adapter call log, every
    operation-resolution read after book (read_slot, list, get_appointment) is immediately
    preceded by its own L (the last gateway call before it is m05_vb_lease_check, not consumed
    by an earlier read); the reads are exactly `reads`. Discriminates L skipped before list /
    read_slot / the read-back."""
    async def go() -> list[str]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        if setup != "none":
            sim.arm(setup)
        log = _tapped(svc, sim)
        await book(svc, sid, o)
        return log

    log = run(go())
    assert log.count("ad:book") == 1, log
    tail = log[log.index("ad:book") + 1:]
    assert [e for e in tail if e in _READS] == reads, tail
    last_gw: str | None = None
    for e in tail:
        if e.startswith("gw:"):
            last_gw = e
        elif e in _READS:
            assert last_gw == "gw:" + GW_L, f"{e} not preceded by its own L: {tail}"
            last_gw = None


@pytest.mark.parametrize(("profile", "nth_l"), [("athena-sim", 1), ("athena-sim", 2),
                                                ("generic-sim", 1)],
                         ids=["athena-before-read-slot", "athena-before-list",
                              "generic-before-list"])
def test_vb1_cp5_attribution_stale_lease_before_a_read(install: v.VB1Install, svc: Any,
                                                       sim: Any, profile: str,
                                                       nth_l: int) -> None:
    """CP5 ATTR-STALE (v1r1 6): after B2 UNKNOWN, another worker takes the lease just before the
    nth L (gateway wrapper + owner seam) -> 200 PENDING_CONFIRMATION with ZERO further adapter
    calls, op still UNKNOWN, nothing written. Discriminates L skipped and a stale L answered
    503 or ignored."""
    seen: dict[str, Any] = {}

    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        sim.arm("error_before_write")

        def hook(gateway: str, command: dict[str, Any], counts: Counter[str]) -> None:
            if gateway == GW_L and counts[GW_B2] >= 1:
                seen["n"] = seen.get("n", 0) + 1
                if seen["n"] == nth_l:
                    _stale(install, str(command["op_id"]))
                    seen["calls"] = dict(sim.calls)

        _tapped(svc, sim, hook)
        return sid, await book(svc, sid, o)

    sid, reply = run(go())
    assert "calls" in seen, f"no L number {nth_l} after B2: {seen}"
    assert (reply.status, body(reply)["kind"]) == (200, "PENDING_CONFIRMATION"), reply
    assert dict(sim.calls) == seen["calls"], "adapter calls after the stale L"
    if nth_l == 2:
        assert seen["calls"].get("read_slot") == 1
    row = v.op_row(install, v.op_id_of(install, sid, "op-1"))
    assert (row["state"], row["response_json"]) == ("UNKNOWN", None), row
    v.assert_session(install, sid, status="BOOKING", failures=0)
    v.assert_items(install, sid, set())
    assert sim.calls["book"] == 1


@pytest.mark.parametrize(("profile", "name"), [("athena-sim", "read_slot"),
                                               ("generic-sim", "list_patient_appointments")])
def test_vb1_cp5_attribution_cancellation_propagates(install: v.VB1Install, svc: Any, sim: Any,
                                                     profile: str, name: str) -> None:
    """CP5 ATTR-CANCEL (v1r1 6): the request is cancelled while blocked inside an attribution
    read (test-side wrapper waiting on an event): the task ends CANCELLED (no blanket catch
    turns it into a reply), nothing is finalized (op UNKNOWN, no item)."""
    async def go() -> tuple[str, bool]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        sim.arm("error_before_write")
        entered, never = asyncio.Event(), asyncio.Event()

        async def blocked(*_args: Any, **_kwargs: Any) -> Any:
            entered.set()
            await never.wait()
            raise AssertionError("unreachable")

        _tapped(svc, sim, overrides={name: blocked})
        task = asyncio.create_task(book(svc, sid, o))
        try:
            await asyncio.wait_for(entered.wait(), BOUND)
            assert not task.done(), task
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            return sid, task.cancelled()
        finally:
            await v.settle(task)

    sid, cancelled = run(go())
    assert cancelled is True
    row = v.op_row(install, v.op_id_of(install, sid, "op-1"))
    assert (row["state"], row["response_json"]) == ("UNKNOWN", None), row
    v.assert_items(install, sid, set())


@pytest.mark.parametrize("case", ["retry", "exhausted", "stale"])
def test_vb1_cp5_attribution_to_written_b2(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                           case: str) -> None:
    """CP5 ATTR-B2 (v1r1 6): athena FOUND (timeout after the write) -> the second B2
    (BOOKED(ref)). The item seam does not apply (no item on WRITTEN), so a TEST-SIDE gateway
    wrapper fails that B2 without forwarding it (nothing committed). retry: one failure ->
    before_b2_retry once, then WRITTEN -> read-back -> OP_BOOKED. exhausted: three failures ->
    503, op stays UNKNOWN, no read-back. stale: another worker takes the lease before it ->
    PENDING_CONFIRMATION, op UNKNOWN, no retry, no read-back. book == 1 throughout (no
    resend). Discriminates exhaustion answered PENDING_CONFIRMATION and stale answered 503."""
    p = v.Pauses()
    s1 = v.service(install, sim, clock, "w1", p)

    def hook(gateway: str, command: dict[str, Any], counts: Counter[str]) -> None:
        if gateway != GW_B2 or counts[GW_B2] < 2:
            return
        if case == "stale":
            if counts[GW_B2] == 2:
                _stale(install, str(command["op_id"]))
        elif case == "exhausted" or counts[GW_B2] == 2:
            raise v.GatewayError("08006", "synthetic connection lost")

    async def go() -> tuple[str, Any]:
        sid = await verified(s1)
        o = await offer(s1, sid)
        sim.arm("timeout_after_write")
        _tapped(s1, sim, hook)
        return sid, await book(s1, sid, o)

    sid, reply = run(go())
    assert sim.calls["book"] == 1 and sim.calls["read_slot"] == 1, dict(sim.calls)
    op = v.op_id_of(install, sid, "op-1")
    row = v.op_row(install, op)
    if case == "retry":
        v.assert_op_response(reply.body, kind="OP_BOOKED", retryable=False,
                             session_after="BOOKED_VERIFIED", callback=None, op_id=op,
                             client_op_id="op-1", confirmation=_confirmation(sim))
        assert p.seen.count("before_b2_retry") == 1, p.seen
        assert sim.calls["get_appointment"] == 1
        return
    want = (503, "TEMPORARILY_UNAVAILABLE") if case == "exhausted" else (
        200, "PENDING_CONFIRMATION")
    assert (reply.status, body(reply)["kind"]) == want, reply
    assert (row["state"], row["appointment_ref"], row["response_json"]) == (
        "UNKNOWN", None, None), row
    assert p.seen.count("before_b2_retry") == (2 if case == "exhausted" else 0), p.seen
    assert sim.calls["get_appointment"] == 0
    v.assert_session(install, sid, status="BOOKING", failures=0)
    v.assert_items(install, sid, set())


# --- 8. T57 ordering (v1r1 section 4) -----------------------------------------------------------


@pytest.mark.parametrize("finalizer", ["f_ok", "f_unres"])
def test_vb1_cp5_t57_finalizer_is_first_blocked_after_before_finalize(
        install: v.VB1Install, sim: Any, clock: v.FakeClock, finalizer: str) -> None:
    """CP5 T57-ORDER (v1r1 4): held at before_finalize, the session row is locked
    (RowLockBarrier) and the pause released; the FIRST backend blocked on the barrier is the
    finalizer itself (its pg_stat_activity query names it) and it is the only gateway called
    since the pause (no L in between). Recorded while held; then released -> OP_BOOKED /
    OP_UNRESOLVED. Discriminates `before_finalize` placed before the read-back's L."""
    p = v.Pauses()
    s1 = v.service(install, sim, clock, "w1", p)
    want = GW_FOK if finalizer == "f_ok" else GW_FUNRES

    async def go() -> tuple[str, dict[str, Any]]:
        sid = await verified(s1)
        o = await offer(s1, sid)
        if finalizer == "f_unres":
            sim.arm("readback_fail")
        log = _tapped(s1, sim)
        p.hold("before_finalize")
        task = asyncio.create_task(book(s1, sid, o))
        out: dict[str, Any] = {}
        barrier: v.RowLockBarrier | None = None
        try:
            await asyncio.wait_for(p.reached("before_finalize"), BOUND)
            barrier = v.RowLockBarrier(install, sid)
            n = len(log)
            p.release("before_finalize")
            pids = await barrier.wait_for(1)
            out["since"] = [e for e in log[n:] if e.startswith("gw:")]
            out["query"] = _backend_query(install, pids[0])
            out["held_done"] = task.done()
            barrier.release()
            done, _p = await asyncio.wait({task}, timeout=BOUND)
            out["reply"] = task.result() if task in done else None
        finally:
            if barrier is not None:
                barrier.close()
            with contextlib.suppress(KeyError):
                p.release("before_finalize")
            await v.settle(task)
        return sid, out

    sid, r = run(go())
    assert r["since"] == ["gw:" + want], r["since"]
    assert want in r["query"], r["query"]
    assert not r["held_done"]
    assert r["reply"] is not None, "the booking did not finish after release"
    kind = "OP_BOOKED" if finalizer == "f_ok" else "OP_UNRESOLVED"
    assert body(r["reply"])["kind"] == kind, r["reply"]
    assert sim.calls["get_appointment"] == 1
