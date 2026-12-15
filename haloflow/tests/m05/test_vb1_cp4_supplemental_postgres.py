"""SUPPLEMENTAL CP4 evidence (NOT a frozen VB1 test): design claude_vb1-cp4-design-v1r1 section 8
and the Codex CP4 implementation pins (ALIGN 876985d6). SYNTHETIC ONLY.

The ORIGINAL rows were written and frozen BEFORE the CP4 product change (commits 3291a4b and
c283dd5). Later additions and changes, made after the product code and disclosed in the packets:
ea4a6ed (no_patient replay expectation; E during BOOKING row), a44c454 (rows strengthened after
the mutation discovery; reference-less success normalisation row), and CP4 v1r1 for Codex F1/F2
(the blocked-poll row's own bounded completion oracle and the 0.5 s slack; the T16 athena loser
contention row). The file must collect and execute on the accepted CP3 source 0c0b57b (no
module-level import of a CP4-only helper). Every row runs on a fresh tenant, asserts at its own
step and mutates the real command or request the code reads.

1. B1 new-attempt guards, each after R8 (replay of an existing operation first, write-free):
   terminal -> SESSION_CLOSED, active -> BOOKING_IN_PROGRESS, OPEN -> NOT_VERIFIED, pending
   reason -> HANDOFF_PENDING (service: H2 then SESSION_CLOSED; H2 fault -> 503), owner-built
   end-only or patient-less VERIFIED -> INVALID_STATE (service: 503); nothing written.
2. B1 claim: row effects, offer consumed, BOOKING, I7; op_ref representation, uniqueness and
   identity with the adapter value; op_ref never in a reply or a log line.
3. R8: terminal / in-flight / changed payload write-free; a real concurrent duplicate
   (RowLockBarrier, pg_blocking_pids) -> one operation, the loser sees IN_FLIGHT.
4. The in-flight wait: PENDING_CONFIRMATION at the 2 s real-time deadline; terminal during the
   wait -> stored bytes; a poll fault or an inner TimeoutError -> 503; a blocked poll ->
   PENDING_CONFIRMATION by the deadline and the surviving call changes nothing; cancellation
   propagates.
5. L: renew, equality renews, one microsecond past refuses, stale owner, terminal op, null
   lease; a stale L in the service makes no book call.
6. B2: BOOKED -> WRITTEN, UNKNOWN, malformed, stale; each F-fail branch with exact bytes and the
   branch precedence; the item seam fires only on (i)/(iii); exhausted retries -> 503 with
   nothing committed and one book call; stale B2 -> PENDING_CONFIRMATION, no resend, no LR.
7. Canonical string encoding: the generated SQL expression equals Python's
   json.dumps(ensure_ascii=True) on the edge corpus; end to end through B2 storage and HTTP;
   NUL and lone surrogates fail closed.
8. Service CP4 steps of rows deferred to CP5: T34, T18, T15a first attempt, T16 athena loser
   (OP_CONFLICT under real two-session slot contention, both winner orders; the winner held at
   after_written).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time
import uuid
from datetime import timedelta
from typing import Any

import pytest
import test_vb1_postgres as base
import vb1_http as http
import vb1_support as v
import vb1_world as w

install, sim, clock, svc = base.install, base.sim, base.clock, base.svc
body, run, verified, offer, book = base.body, base.run, base.verified, base.offer, base.book

pytestmark = pytest.mark.postgres

WAIT_SECONDS = 2.0      # v1r5 5.4 / R8: the in-flight wait, real monotonic time
#: design v1r1 section 8: PENDING_CONFIRMATION within 2 s + 0.5 s wall time. CP4 v1r1 (Codex F1)
#: restores the aligned 0.5 s; the first packet used an undisclosed 1.5 s. The lower bound pins
#: the 2-second deadline exactly (no early answer).
WAIT_SLACK = 0.5


@pytest.fixture
def world(install: v.VB1Install) -> w.World:
    return w.build_world(install)


def _snap(inst: v.VB1Install) -> dict[str, Any]:
    return {c: w.snapshot(inst, c) for c in (v.CLINIC_A, v.CLINIC_B)}


def _owner(inst: v.VB1Install, statement: str, params: tuple[Any, ...] = ()) -> None:
    out = v.as_role(inst, v.OWNER, statement, params)
    assert out["outcome"] == "success", out


def _value(out: dict[str, Any]) -> dict[str, Any]:
    return w.assert_success(out)


def _outcome(out: dict[str, Any]) -> str:
    if out.get("outcome") == "error":
        return f"error {out.get('sqlstate')} {out.get('message')}"
    return str(_value(out).get("outcome"))


def _intent(world: w.World, key: str, cop: str, *, clinic: str = v.CLINIC_A,
            canonical: str | None = None) -> dict[str, Any]:
    """The B1 command for session `key` of the world with client_op_id `cop`."""
    import hashlib

    me = world.clinics[clinic]
    sid, handle = me.sessions[key], me.handles.get(key, "vb1-no-offer-" + key)
    text = canonical if canonical is not None else w.canonical(me.fx, sid, cop, handle)
    return {**w.command(world, "m05_vb_book_intent", clinic), "session_id": sid,
            "client_op_id": cop, "handle_sha256": v.sha(handle), "canonical": text,
            "digest": hashlib.sha256(text.encode()).hexdigest()}


def _gw_names(service: Any) -> list[str]:
    return list(service.gateways.calls)


def _assert_one_lr_after_b2(names: list[str]) -> None:
    """CP6 test correction c3 (disclosed): at CP4 these two rows pinned 'no LR' because late
    receive was CP6 scope. The aligned CP6 contract (design v1r1 'Kept'; freeze rows stale-B2 x12
    and exhausted x4) sends exactly one LR after the last B2 attempt for a stale B2 and for an
    exhausted definitive (REJECTED here) result; the reply, op row, session and items assertions
    of both rows are unchanged."""
    assert names.count("m05_vb_late_receive") == 1, names
    assert "m05_vb_book_record" in names, names
    last_b2 = len(names) - 1 - names[::-1].index("m05_vb_book_record")
    assert names.index("m05_vb_late_receive") > last_b2, names


async def _iv_session(service: Any, s: Any, cop: str = "op-1") -> tuple[str, dict[str, Any], Any]:
    """A VERIFIED session holding one terminal (iv) operation `cop` (REJECTED, retryable)."""
    sid = await verified(service)
    o = await offer(service, sid)
    s.arm("validation_error")
    first = await book(service, sid, o, cop)
    assert body(first)["kind"] == "OP_REJECTED" and body(first)["retryable"], first
    return sid, o, first


def _h1_direct(inst: v.VB1Install, sid: str, reason: str = "staff_request") -> None:
    """H1 alone (committed), H2 not run: the reachable VERIFIED + pending reason state."""
    out = v.gw(inst, "handoff_request", {
        "auth": {"token_sha256": v.sha(v.TOKENS["CRED-A"]), "line_id": "LINE-A1"},
        "now": w.iso(w.NOW), "session_id": sid, "reason": reason})
    assert out["outcome"] == "success", out


# --- 1. B1 new-attempt guards, each preceded by R8 ---------------------------------------------


def test_vb1_cp4_guard_terminal_session_after_replay(install: v.VB1Install,
                                                     world: w.World) -> None:
    before = _snap(install)
    replay = _value(v.gw(install, "book_intent", _intent(world, "term", "world-term")))
    stored = v.q(install, "SELECT response_json FROM {schema}.m05_vb_operations WHERE op_id = %s",
                 (world.clinics[v.CLINIC_A].ops["term"],))[0][0]
    assert (replay.get("outcome"), replay.get("response_json")) == ("REPLAY", stored), replay
    assert _snap(install) == before, "a replay wrote"
    assert _outcome(v.gw(install, "book_intent", _intent(world, "term", "new-op"))) \
        == "SESSION_CLOSED"
    assert _snap(install) == before


def test_vb1_cp4_guard_active_operation_after_replay(install: v.VB1Install,
                                                     world: w.World) -> None:
    before = _snap(install)
    replay = _value(v.gw(install, "book_intent", _intent(world, "book", "world-book")))
    assert (replay.get("outcome"), replay.get("op_id")) == (
        "IN_FLIGHT", world.clinics[v.CLINIC_A].ops["book"]), replay
    assert _snap(install) == before, "an in-flight replay wrote (lease renewal?)"
    assert _outcome(v.gw(install, "book_intent", _intent(world, "book", "new-op"))) \
        == "BOOKING_IN_PROGRESS"
    assert _snap(install) == before


def test_vb1_cp4_guard_open_session_is_not_verified(install: v.VB1Install,
                                                    world: w.World) -> None:
    before = _snap(install)
    assert _outcome(v.gw(install, "book_intent", _intent(world, "open", "new-op"))) \
        == "NOT_VERIFIED"
    assert _snap(install) == before


def test_vb1_cp4_guard_pending_reason_replay_then_h2_then_session_closed(
        install: v.VB1Install, svc: Any, sim: Any) -> None:
    async def go() -> dict[str, Any]:
        sid, _o, first = await _iv_session(svc, sim)
        o2 = await offer(svc, sid, "SLOT-NY-0002")
        _h1_direct(install, sid)
        v.assert_session(install, sid, status="VERIFIED", pending=frozenset({"staff_request"}))
        n = len(_gw_names(svc))
        replay = await book(svc, sid, _o, "op-1")
        replay_calls = _gw_names(svc)[n:]
        mid = (v.session_row(install, sid), v.items(install, sid))
        # armed so that a missing guard ends at its own F-fail reply, not at a later skeleton
        sim.arm("validation_error")
        new = await book(svc, sid, o2, "op-2")
        return {"sid": sid, "first": first, "replay": replay, "replay_calls": replay_calls,
                "mid": mid, "new": new}

    r = run(go())
    sid = r["sid"]
    assert r["replay"].body == r["first"].body, "replay of the existing op is not the stored bytes"
    assert "m05_vb_handoff_process" not in r["replay_calls"], r["replay_calls"]
    assert r["mid"][0]["status"] == "VERIFIED" and r["mid"][1] == set(), "the replay ran H2"
    assert (r["new"].status, body(r["new"])["kind"]) == (409, "SESSION_CLOSED"), r["new"]
    v.assert_session(install, sid, status="PENDING_STAFF", failures=1)
    v.assert_items(install, sid, {("staff_request", "")})
    assert [o["client_op_id"] for o in v.ops_of(install, sid)] == ["op-1"]
    assert sim.calls["book"] == 1


def test_vb1_cp4_guard_pending_reason_h2_fault_is_503_and_keeps_the_marker(
        install: v.VB1Install, svc: Any, sim: Any) -> None:
    async def go() -> tuple[str, Any]:
        sid, _o, _first = await _iv_session(svc, sim)
        o2 = await offer(svc, sid, "SLOT-NY-0002")
        _h1_direct(install, sid)
        v.set_hook(install, "m05_vb_handoff_process", 1)
        return sid, await book(svc, sid, o2, "op-2")

    sid, reply = run(go())
    assert (reply.status, body(reply)["kind"]) == (503, "TEMPORARILY_UNAVAILABLE"), reply
    assert "callback" not in reply.body.lower() or body(reply).get("callback") is None
    v.assert_session(install, sid, status="VERIFIED", failures=1,
                     pending=frozenset({"staff_request"}))
    v.assert_items(install, sid, set())
    assert [o["client_op_id"] for o in v.ops_of(install, sid)] == ["op-1"]


@pytest.mark.parametrize("invalid", ["end_only", "no_patient"])
def test_vb1_cp4_guard_owner_built_invalid_state_is_503_and_writes_nothing(
        install: v.VB1Install, svc: Any, sim: Any, invalid: str) -> None:
    async def go() -> dict[str, Any]:
        sid, o, first = await _iv_session(svc, sim)
        o2 = await offer(svc, sid, "SLOT-NY-0002")
        if invalid == "end_only":
            _owner(install, "UPDATE {schema}.m05_vb_call_sessions SET end_requested = 'done',"
                   " end_requested_at = %s WHERE session_id = %s", (w.NOW, sid))
        else:
            _owner(install, "UPDATE {schema}.m05_vb_call_sessions SET patient_ref = NULL"
                   " WHERE session_id = %s", (sid,))
        before = _snap(install)
        replay = await book(svc, sid, o, "op-1")
        after_replay = _snap(install)
        sim.arm("validation_error")  # a missing guard ends at an F-fail reply, not a skeleton
        new = await book(svc, sid, o2, "op-2")
        return {"first": first, "replay": replay, "new": new, "before": before,
                "after_replay": after_replay, "after": _snap(install)}

    r = run(go())
    if invalid == "end_only":
        assert r["replay"].body == r["first"].body
    else:
        # the session patient is a canonical element (v1r5 3.2): with it cleared the same
        # request is a different payload, which R8 itself answers (before any guard)
        assert (r["replay"].status, body(r["replay"])["kind"]) == (409, "CHANGED_PAYLOAD")
    assert r["after_replay"] == r["before"]
    assert (r["new"].status, body(r["new"])["kind"]) == (503, "TEMPORARILY_UNAVAILABLE"), r["new"]
    assert r["after"] == r["before"], "an invalid-state refusal wrote"
    assert sim.calls["book"] == 1


@pytest.mark.parametrize("invalid", ["end_only", "no_patient"])
def test_vb1_cp4_guard_invalid_state_direct_gateway(install: v.VB1Install, world: w.World,
                                                   invalid: str) -> None:
    sid = world.clinics[v.CLINIC_A].sessions["ver"]
    if invalid == "end_only":
        _owner(install, "UPDATE {schema}.m05_vb_call_sessions SET end_requested = 'declined',"
               " end_requested_at = %s WHERE session_id = %s", (w.NOW, sid))
    else:
        _owner(install, "UPDATE {schema}.m05_vb_call_sessions SET patient_ref = NULL"
               " WHERE session_id = %s", (sid,))
    before = _snap(install)
    assert _outcome(v.gw(install, "book_intent", _intent(world, "ver", "new-op"))) \
        == "INVALID_STATE"
    assert _snap(install) == before


def test_vb1_cp4_guard_pending_reason_direct_gateway_is_write_free(install: v.VB1Install,
                                                                   world: w.World) -> None:
    sid = world.clinics[v.CLINIC_A].sessions["ver"]
    _h1_direct(install, sid)
    before = _snap(install)
    assert _outcome(v.gw(install, "book_intent", _intent(world, "ver", "new-op"))) \
        == "HANDOFF_PENDING"
    assert _snap(install) == before


# --- 2. B1 claim and op_ref ---------------------------------------------------------------------

_HEX32 = re.compile(r"^[0-9a-f]{32}$")


def test_vb1_cp4_claim_effects(install: v.VB1Install, world: w.World) -> None:
    me = world.clinics[v.CLINIC_A]
    sid = me.sessions["ver"]
    other = w.snapshot(install, v.CLINIC_B)
    out = _value(v.gw(install, "book_intent", _intent(world, "ver", "new-op")))
    assert out.get("outcome") == "CLAIMED", out
    op = str(out["op_id"])
    rows = v.q(install, "SELECT state, origin_worker, lease_owner, lease_until, created_at, op_ref,"
               " offer_id::text, client_op_id, canonical, digest, response_json, terminal_at,"
               " appointment_ref FROM {schema}.m05_vb_operations WHERE op_id = %s", (op,))
    assert len(rows) == 1, rows
    (state, origin, owner, until, created, op_ref, offer_id, cop, canon, digest, resp, term,
     appt) = rows[0]
    cmd = _intent(world, "ver", "new-op")
    assert (state, origin, owner, cop) == ("INTENT", w.WORKER, w.WORKER, "new-op")
    assert (until, created) == (w.NOW + timedelta(seconds=30), w.NOW), (until, created)
    assert (canon, digest) == (cmd["canonical"], cmd["digest"])
    assert (resp, term, appt) == (None, None, None)
    assert _HEX32.match(op_ref) and out.get("op_ref") == op_ref, (op_ref, out)
    assert offer_id == me.offers["ver"]
    assert v.q(install, "SELECT consumed_by_op::text FROM {schema}.m05_vb_offers WHERE"
               " offer_id = %s", (offer_id,)) == [(op,)]
    row = v.session_row(install, sid)
    assert (row["status"], row["active_op_id"], row["last_op_id"]) == ("BOOKING", op, op), row
    v.assert_i7_everywhere(install)
    assert w.snapshot(install, v.CLINIC_B) == other


def test_vb1_cp4_op_ref_representation_and_uniqueness(install: v.VB1Install) -> None:
    """200 claims: every op_ref is 32 lowercase hex and distinct, and the positions a naive
    hyphen-stripped UUID would fix (13: version, 17: variant) take more than the fixed values.
    This checks representation and accidental constants, not entropy (Codex pin)."""
    import hashlib

    fx = w.FIXTURES[v.CLINIC_A]
    stmts, cmds = [], []
    for n in range(200):
        sid, oid = str(uuid.uuid4()), str(uuid.uuid4())
        handle = f"vb1-cp4-ref-{n}-{uuid.uuid4().hex}"
        stmts.append(("INSERT INTO {schema}.m05_vb_call_sessions (session_id, clinic_id,"
                      " provider_call_id, line_id, status, patient_ref, opened_at,"
                      " last_activity_at) VALUES (%s,%s,%s,%s,'VERIFIED',%s,%s,%s)",
                      (sid, fx.clinic, f"cp4-ref-{n}-{sid[:8]}", fx.line, fx.patient,
                       w.NOW - timedelta(minutes=1), w.NOW)))
        stmts.append(("INSERT INTO {schema}.m05_vb_offers (offer_id, clinic_id, session_id,"
                      " handle_sha256, patient_ref, visit_type_id, provider_id, department_id,"
                      " location_id, slot_ref, start_utc, end_utc, time_zone, expires_at,"
                      " created_at) VALUES (%s,%s,%s,%s,%s,'VT-1',%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                      (oid, fx.clinic, sid, v.sha(handle), fx.patient, fx.provider, fx.dept,
                       fx.location, fx.slot, fx.start, fx.start + timedelta(minutes=30), fx.tz,
                       w.NOW + timedelta(minutes=10), w.NOW - timedelta(minutes=1))))
        text = w.canonical(fx, sid, "ref-op", handle)
        cmds.append({"auth": {"token_sha256": v.sha(v.TOKENS["CRED-A"]), "line_id": fx.line},
                     "now": w.iso(w.NOW), "session_id": sid, "client_op_id": "ref-op",
                     "handle_sha256": v.sha(handle), "canonical": text,
                     "digest": hashlib.sha256(text.encode()).hexdigest(), "worker_id": w.WORKER})
    w._owner_tx(install, stmts)  # noqa: SLF001 - the world's own owner seam
    refs = []
    for cmd in cmds:
        out = _value(v.gw(install, "book_intent", cmd))
        assert out.get("outcome") == "CLAIMED", out
        refs.append(str(out["op_ref"]))
    stored = {str(r[0]) for r in v.q(install, "SELECT op_ref FROM {schema}.m05_vb_operations"
                                     " WHERE client_op_id = 'ref-op'")}
    assert all(_HEX32.match(r) for r in refs), [r for r in refs if not _HEX32.match(r)]
    assert len(set(refs)) == 200 and stored == set(refs)
    assert len({r[12] for r in refs}) > 1, "position 13 is constant (a UUID version nibble?)"
    assert {r[16] for r in refs} - set("89ab"), "position 17 only takes variant values"
    # every position, not only 13 and 17: a version (1 value) or variant (4 values) nibble kept
    # anywhere shows at most 4 values; a uniform nibble shows fewer than 10 of 16 in 200 draws
    # with probability below 1e-40 (added after the CP4 mutation discovery, probe D11)
    narrow = {i: sorted({r[i] for r in refs}) for i in range(32)
              if len({r[i] for r in refs}) < 10}
    assert not narrow, f"op_ref positions with too few values: {narrow}"


def test_vb1_cp4_op_ref_reaches_the_adapter_and_never_a_reply_or_log(
        install: v.VB1Install, svc: Any, sim: Any, caplog: Any) -> None:
    seen: list[str] = []
    orig = sim.book

    async def spy(b: Any, slot_ref: str, patient_ref: str, visit: Any, op_ref: str) -> Any:
        seen.append(op_ref)
        return await orig(b, slot_ref, patient_ref, visit, op_ref)

    sim.book = spy

    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        sim.arm("validation_error")
        return sid, await book(svc, sid, o)

    with caplog.at_level(logging.DEBUG):
        sid, reply = run(go())
    stored = str(v.q(install, "SELECT op_ref FROM {schema}.m05_vb_operations WHERE session_id"
                     " = %s", (sid,))[0][0])
    assert seen == [stored], (seen, stored)
    assert stored not in reply.body
    assert all(stored not in rec.getMessage() for rec in caplog.records)


# --- 3. R8 --------------------------------------------------------------------------------------


def test_vb1_cp4_r8_changed_payload_is_write_free(install: v.VB1Install, world: w.World) -> None:
    me = world.clinics[v.CLINIC_A]
    good = json.loads(w.canonical(me.fx, me.sessions["book"], "world-book", me.handles["book"]))
    good[10] = "SLOT-NY-0002"
    text = json.dumps(good, ensure_ascii=True, separators=(",", ":"))
    before = _snap(install)
    assert _outcome(v.gw(install, "book_intent",
                         _intent(world, "book", "world-book", canonical=text))) \
        == "CHANGED_PAYLOAD"
    assert _snap(install) == before


def test_vb1_cp4_r8_concurrent_duplicate_one_operation(install: v.VB1Install,
                                                       world: w.World) -> None:
    sid = world.clinics[v.CLINIC_A].sessions["ver"]
    cmd = _intent(world, "ver", "dup-op")

    async def go() -> list[Any]:
        barrier = v.RowLockBarrier(install, sid)
        tasks: list[Any] = []
        try:
            tasks = [asyncio.create_task(asyncio.to_thread(v.gw, install, "book_intent", cmd))
                     for _ in range(2)]
            await barrier.wait_for(2)
            barrier.release()
            return await v.settle(*tasks)
        finally:
            barrier.close()
            await v.settle(*tasks)

    outs = run(go())
    kinds = sorted(_outcome(o) for o in outs)
    assert kinds == ["CLAIMED", "IN_FLIGHT"], outs
    assert v.q(install, "SELECT count(*) FROM {schema}.m05_vb_operations WHERE session_id = %s",
               (sid,)) == [(1,)]


# --- 4. the in-flight wait (real monotonic time) ------------------------------------------------


async def _held_original(service: Any, pauses: v.Pauses, s: Any) -> tuple[str, dict[str, Any],
                                                                          Any]:
    sid = await verified(service)
    o = await offer(service, sid)
    s.arm("validation_error")  # the original ends in F-fail (iv) at CP4 (no read-back needed)
    pauses.hold("after_lease_check")
    task = asyncio.create_task(book(service, sid, o))
    await asyncio.wait_for(pauses.reached("after_lease_check"), 20)
    return sid, o, task


def test_vb1_cp4_wait_deadline_is_pending_confirmation(install: v.VB1Install, sim: Any,
                                                       clock: v.FakeClock) -> None:
    p = v.Pauses()
    s1, s2 = v.service(install, sim, clock, "w1", p), v.service(install, sim, clock, "w2")

    async def go() -> dict[str, Any]:
        sid, o, task = await _held_original(s1, p, sim)
        try:
            before = v.counters(install, sid, sim)
            t0 = time.monotonic()
            dup = await book(s2, sid, o)
            elapsed = time.monotonic() - t0
            after = v.counters(install, sid, sim)
            p.release("after_lease_check")
            first = await asyncio.wait_for(task, 20)
        finally:
            await v.settle(task)
        return {"sid": sid, "dup": dup, "elapsed": elapsed, "before": before, "after": after,
                "first": first, "later": await book(s2, sid, o)}

    r = run(go())
    assert body(r["dup"])["kind"] == "PENDING_CONFIRMATION", r["dup"]
    assert WAIT_SECONDS <= r["elapsed"] < WAIT_SECONDS + WAIT_SLACK, r["elapsed"]
    assert r["after"] == r["before"], "the wait changed state (lease renewal or a write)"
    assert r["later"].body == r["first"].body
    assert sim.calls["book"] == 1 and len(v.ops_of(install, r["sid"])) == 1


def test_vb1_cp4_wait_terminal_during_wait_returns_the_stored_bytes(
        install: v.VB1Install, sim: Any, clock: v.FakeClock) -> None:
    p = v.Pauses()
    s1, s2 = v.service(install, sim, clock, "w1", p), v.service(install, sim, clock, "w2")

    async def go() -> dict[str, Any]:
        sid, o, task = await _held_original(s1, p, sim)
        try:
            t0 = time.monotonic()
            dup_task = asyncio.create_task(book(s2, sid, o))
            while len(_gw_names(s2)) < 2 + 1 and not dup_task.done():  # LOOKUP, B1, >= 1 poll
                await asyncio.sleep(0.01)
            p.release("after_lease_check")
            first = await asyncio.wait_for(task, 20)
            dup = await asyncio.wait_for(dup_task, 20)
            elapsed = time.monotonic() - t0
        finally:
            await v.settle(task)
        return {"sid": sid, "first": first, "dup": dup, "elapsed": elapsed}

    r = run(go())
    assert r["dup"].body == r["first"].body == v.stored_response(
        install, v.op_id_of(install, r["sid"], "op-1"))
    assert r["elapsed"] < WAIT_SECONDS, r["elapsed"]
    assert sim.calls["book"] == 1


class _FaultOnPoll:
    """A GatewayPort that raises `error` on the n-th call of book_intent (a poll)."""

    def __init__(self, inner: Any, error: Exception, nth: int = 2) -> None:
        self.inner, self.error, self.nth, self.n = inner, error, nth, 0
        self.calls = inner.calls

    async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]:
        if gateway == "m05_vb_book_intent":
            self.n += 1
            if self.n == self.nth:
                self.calls.append(gateway)
                raise self.error
        return dict(await self.inner.call(gateway, command))


@pytest.mark.parametrize("fault", ["database", "inner_timeout"])
def test_vb1_cp4_wait_poll_fault_is_503_not_pending(install: v.VB1Install, sim: Any,
                                                    clock: v.FakeClock, fault: str) -> None:
    p = v.Pauses()
    s1, s2 = v.service(install, sim, clock, "w1", p), v.service(install, sim, clock, "w2")
    error: Exception = (v.GatewayError("08006", "connection lost") if fault == "database"
                        else TimeoutError("inner gateway timeout"))
    s2.gateways = _FaultOnPoll(s2.gateways, error)

    async def go() -> tuple[Any, float]:
        sid, o, task = await _held_original(s1, p, sim)
        try:
            t0 = time.monotonic()
            dup = await book(s2, sid, o)
            elapsed = time.monotonic() - t0
            p.release("after_lease_check")
            await asyncio.wait_for(task, 20)
        finally:
            await v.settle(task)
        return dup, elapsed

    dup, elapsed = run(go())
    assert (dup.status, body(dup)["kind"]) == (503, "TEMPORARILY_UNAVAILABLE"), dup
    assert elapsed < WAIT_SECONDS, ("a poll failure waited for the deadline", elapsed)


def test_vb1_cp4_wait_blocked_poll_is_bounded_and_changes_nothing(
        install: v.VB1Install, sim: Any, clock: v.FakeClock) -> None:
    p = v.Pauses()
    s1, s2 = v.service(install, sim, clock, "w1", p), v.service(install, sim, clock, "w2")
    holder: dict[str, Any] = {}

    class _BlockFirstPoll:
        def __init__(self, inner: Any, sid_ref: dict[str, str]) -> None:
            self.inner, self.sid_ref, self.n = inner, sid_ref, 0
            self.calls = inner.calls

        async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]:
            if gateway == "m05_vb_book_intent":
                self.n += 1
                if self.n == 2:  # the first poll: lock the session row first, it blocks
                    holder["barrier"] = v.RowLockBarrier(install, self.sid_ref["sid"])
            return dict(await self.inner.call(gateway, command))

    ref: dict[str, str] = {}
    s2.gateways = _BlockFirstPoll(s2.gateways, ref)

    async def go() -> dict[str, Any]:
        """CP4 v1r1 (Codex F1): the test observes completion itself, bounded, while the barrier
        is still held; nothing on the test side cancels the request (asyncio.wait never
        cancels), so a PENDING_CONFIRMATION can only come from the service's own deadline."""
        sid, o, task = await _held_original(s1, p, sim)
        ref["sid"] = sid
        out: dict[str, Any] = {"completed": False}
        ended: list[float] = []
        dup_task: Any = None
        try:
            before = v.counters(install, sid, sim)
            t0 = time.monotonic()
            dup_task = asyncio.create_task(book(s2, sid, o))
            dup_task.add_done_callback(lambda _t: ended.append(time.monotonic()))
            done, _pending = await asyncio.wait({dup_task}, timeout=WAIT_SECONDS + WAIT_SLACK)
            out["completed"] = dup_task in done
            if out["completed"]:
                out["dup"], out["elapsed"] = dup_task.result(), ended[0] - t0
                barrier = holder["barrier"]
                # the abandoned poll is still blocked on the row lock, its request answered
                out["still_blocked"] = len(await barrier.wait_for(1))
                barrier.release()
                for _ in range(200):  # let the surviving thread finish (bounded)
                    if not barrier.blocked():
                        break
                    await asyncio.sleep(0.05)
                await asyncio.sleep(0.2)
                out["after"], out["before"] = v.counters(install, sid, sim), before
        finally:  # cleanup only: release the barrier and the original, then settle everything
            if "barrier" in holder:
                holder["barrier"].close()
            p.release("after_lease_check")
            await v.settle(task, *([dup_task] if dup_task is not None else []))
        return out

    r = run(go())
    assert r["completed"], (f"the duplicate request did not complete within {WAIT_SECONDS} s +"
                            f" {WAIT_SLACK} s while its poll was blocked on the row lock")
    assert body(r["dup"])["kind"] == "PENDING_CONFIRMATION", r["dup"]
    assert WAIT_SECONDS <= r["elapsed"] < WAIT_SECONDS + WAIT_SLACK, r["elapsed"]
    assert r["still_blocked"] == 1
    assert r["after"] == r["before"], "the abandoned poll changed a row"


def test_vb1_cp4_wait_cancellation_propagates(install: v.VB1Install, sim: Any,
                                              clock: v.FakeClock) -> None:
    p = v.Pauses()
    s1, s2 = v.service(install, sim, clock, "w1", p), v.service(install, sim, clock, "w2")

    async def go() -> bool:
        sid, o, task = await _held_original(s1, p, sim)
        dup_task = asyncio.create_task(book(s2, sid, o))
        try:
            while len(_gw_names(s2)) < 3 and not dup_task.done():
                await asyncio.sleep(0.01)
            assert not dup_task.done(), dup_task
            dup_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await dup_task
            cancelled = dup_task.cancelled()
            p.release("after_lease_check")
            await asyncio.wait_for(task, 20)
        finally:
            await v.settle(task, dup_task)
        return cancelled

    assert run(go()) is True


# --- 5. L ---------------------------------------------------------------------------------------


def _l_cmd(world: w.World, now: str, worker: str = w.WORKER, key: str = "book") -> dict[str, Any]:
    return {**w.command(world, "m05_vb_lease_check", v.CLINIC_A), "now": now, "worker_id": worker,
            "op_id": world.clinics[v.CLINIC_A].ops[key]}


def _lease(inst: v.VB1Install, op: str) -> tuple[Any, Any]:
    return tuple(v.q(inst, "SELECT lease_owner, lease_until FROM {schema}.m05_vb_operations"
                     " WHERE op_id = %s", (op,))[0])


@pytest.mark.parametrize(("offset", "renews"), [(10.0, True), (30.0, True), (30.000001, False)],
                         ids=["inside", "equality", "one-microsecond-past"])
def test_vb1_cp4_l_expiry_boundary(install: v.VB1Install, world: w.World, offset: float,
                                   renews: bool) -> None:
    op = world.clinics[v.CLINIC_A].ops["book"]
    now = w.NOW + timedelta(seconds=offset)
    stamp = now.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    before = _snap(install)
    out = v.gw(install, "lease_check", _l_cmd(world, stamp))
    if renews:
        assert _outcome(out) == "RENEWED", out
        assert _lease(install, op) == (w.WORKER, now + timedelta(seconds=30))
    else:
        w.assert_stale_lease(out)
        assert _snap(install) == before


@pytest.mark.parametrize("case", ["stale_owner", "terminal_op", "null_lease"])
def test_vb1_cp4_l_refusals_write_nothing(install: v.VB1Install, world: w.World,
                                          case: str) -> None:
    op = world.clinics[v.CLINIC_A].ops["book"]
    if case == "null_lease":
        _owner(install, "UPDATE {schema}.m05_vb_operations SET lease_until = NULL WHERE op_id"
               " = %s", (op,))
    if case == "terminal_op":
        # the terminal op otherwise also fails the owner / lease clauses: give it the caller's
        # live lease so only the state clause can refuse (mutation discovery, probe D15)
        _owner(install, "UPDATE {schema}.m05_vb_operations SET lease_owner = %s, lease_until"
               " = %s WHERE op_id = %s",
               (w.WORKER, w.NOW + timedelta(seconds=30), world.clinics[v.CLINIC_A].ops["term"]))
    cmd = (_l_cmd(world, w.iso(w.NOW), "w9") if case == "stale_owner"
           else _l_cmd(world, w.iso(w.NOW), key="term") if case == "terminal_op"
           else _l_cmd(world, w.iso(w.NOW)))
    before = _snap(install)
    w.assert_stale_lease(v.gw(install, "lease_check", cmd))
    assert _snap(install) == before


def test_vb1_cp4_stale_l_in_the_service_makes_no_book_call(install: v.VB1Install, sim: Any,
                                                           clock: v.FakeClock) -> None:
    p = v.Pauses()
    s1 = v.service(install, sim, clock, "w1", p)

    async def go() -> tuple[str, Any]:
        sid = await verified(s1)
        o = await offer(s1, sid)
        sim.arm("validation_error")  # a carried-on book ends at its F-fail reply (probe D49)
        p.hold("before_lease_check")
        task = asyncio.create_task(book(s1, sid, o))
        try:
            await asyncio.wait_for(p.reached("before_lease_check"), 20)
            clock.advance(seconds=31)  # the command clock passes lease_until: L refuses
            p.release("before_lease_check")
            return sid, await asyncio.wait_for(task, 20)
        finally:
            await v.settle(task)

    sid, reply = run(go())
    assert body(reply)["kind"] == "PENDING_CONFIRMATION", reply
    assert sim.calls["book"] == 0
    (op,) = v.ops_of(install, sid)
    assert op["state"] == "INTENT" and op["response_json"] is None


# --- 6. B2 ---------------------------------------------------------------------------------------


def _b2_cmd(world: w.World, kind: str, ref: str | None = None, *, worker: str = w.WORKER,
            attempt: int = 1, key: str = "book") -> dict[str, Any]:
    return {**w.command(world, "m05_vb_book_record", v.CLINIC_A), "worker_id": worker,
            "attempt": attempt, "op_id": world.clinics[v.CLINIC_A].ops[key],
            "normalised": {"kind": kind, "appointment_ref": ref}}


@pytest.mark.parametrize("signal", ["distinct", "generic"])
@pytest.mark.parametrize("ref", [None, ""], ids=["none", "empty"])
def test_vb1_cp4_normalise_success_without_reference_is_unknown(signal: str,
                                                                ref: str | None) -> None:
    """A success with no appointment reference cannot be recorded as WRITTEN: UNKNOWN (fail
    closed) on either conflict signal; with a reference it is BOOKED (added after the CP4
    mutation discovery, probe D55: the frozen normalise table has no reference-less success)."""
    from haloflow.m05.vb_booking import NormalisedKind, normalise_book
    from haloflow.m05.vb_contract import BookRaw, BookRawKind, Capabilities

    caps = Capabilities(slot_ref_becomes_appointment_ref=False, can_send_correlation=True,
                        can_read_correlation=True, conflict_signal=signal,  # type: ignore[arg-type]
                        supports_hold=False)
    got = normalise_book(caps, BookRaw(BookRawKind.SUCCESS, ref))
    assert (got.kind, got.appointment_ref) == (NormalisedKind.UNKNOWN, None), got
    ok = normalise_book(caps, BookRaw(BookRawKind.SUCCESS, "APPT-1"))
    assert (ok.kind, ok.appointment_ref) == (NormalisedKind.BOOKED, "APPT-1"), ok


def test_vb1_cp4_b2_booked_is_written(install: v.VB1Install, world: w.World) -> None:
    me = world.clinics[v.CLINIC_A]
    out = _value(v.gw(install, "book_record", _b2_cmd(world, "BOOKED", "APPT-CP4-1")))
    assert out.get("outcome") == "WRITTEN", out
    row = v.op_row(install, me.ops["book"])
    assert (row["state"], row["appointment_ref"], row["response_json"]) == (
        "WRITTEN", "APPT-CP4-1", None)
    assert v.session_row(install, me.sessions["book"])["status"] == "BOOKING"


def test_vb1_cp4_b2_unknown_is_unknown(install: v.VB1Install, world: w.World) -> None:
    me = world.clinics[v.CLINIC_A]
    out = _value(v.gw(install, "book_record", _b2_cmd(world, "UNKNOWN")))
    assert out.get("outcome") == "UNKNOWN", out
    assert v.op_row(install, me.ops["book"])["state"] == "UNKNOWN"
    assert v.session_row(install, me.sessions["book"])["status"] == "BOOKING"


@pytest.mark.parametrize("case", ["stale_owner", "terminal_op", "written_op"])
def test_vb1_cp4_b2_precondition_refusals_write_nothing(install: v.VB1Install, world: w.World,
                                                        case: str) -> None:
    cmd = (_b2_cmd(world, "REJECTED", worker="w9") if case == "stale_owner"
           else _b2_cmd(world, "REJECTED", key="term") if case == "terminal_op"
           else _b2_cmd(world, "REJECTED", key="writ"))
    before = _snap(install)
    w.assert_stale_lease(v.gw(install, "book_record", cmd))
    assert _snap(install) == before


@pytest.mark.parametrize("normalised", [{"kind": "MAYBE", "appointment_ref": None},
                                        {"kind": "BOOKED", "appointment_ref": None},
                                        {"kind": "BOOKED"}, "BOOKED"],
                         ids=["kind", "booked-no-ref", "missing-ref-key", "not-object"])
def test_vb1_cp4_b2_malformed_normalised_is_refused(install: v.VB1Install, world: w.World,
                                                    normalised: Any) -> None:
    cmd = {**_b2_cmd(world, "BOOKED", "x"), "normalised": normalised}
    before = _snap(install)
    out = v.gw(install, "book_record", cmd)
    assert (out.get("outcome"), out.get("sqlstate"), out.get("message")) == (
        "error", "P0001", "VB_COMMAND_MALFORMED"), out
    assert _snap(install) == before


#: branch -> (session setup SQL fragment, expected session status, items, failures, retryable,
#: callback)
_FFAIL = {
    "i": ("handoff_reasons = ARRAY['staff_request']", "PENDING_STAFF",
          {("staff_request", "")}, 1, False, v.CALLBACK),
    "ii_done": ("end_requested = 'done', end_requested_at = %(now)s", "DECLINED", set(), 1,
                False, None),
    "ii_disconnect": ("end_requested = 'disconnect', end_requested_at = %(now)s", "ABANDONED",
                      set(), 1, False, None),
    "iii": ("failures = 2", "PENDING_STAFF", {("retry_limit", "")}, 3, False, v.CALLBACK),
    "iv": (None, "VERIFIED", set(), 1, True, None),
    "i_over_ii": ("handoff_reasons = ARRAY['staff_request'], end_requested = 'declined',"
                  " end_requested_at = %(now)s", "PENDING_STAFF", {("staff_request", "")}, 1,
                  False, v.CALLBACK),
    "ii_over_iii": ("failures = 2, end_requested = 'done', end_requested_at = %(now)s",
                    "DECLINED", set(), 3, False, None),
    "i_over_iii": ("failures = 2, handoff_reasons = ARRAY['new_patient']", "PENDING_STAFF",
                   {("new_patient", "")}, 3, False, v.CALLBACK),
}


@pytest.mark.parametrize("kind", ["CONFLICT", "REJECTED"])
@pytest.mark.parametrize("branch", sorted(_FFAIL))
def test_vb1_cp4_b2_f_fail_branches_exact(install: v.VB1Install, world: w.World, branch: str,
                                          kind: str) -> None:
    setup, status, items, failures, retryable, callback = _FFAIL[branch]
    me = world.clinics[v.CLINIC_A]
    sid, op = me.sessions["book"], me.ops["book"]
    if setup is not None:
        _owner(install, "UPDATE {schema}.m05_vb_call_sessions SET "
               + setup.replace("%(now)s", "%s") + " WHERE session_id = %s",
               ((w.NOW,) if "%(now)s" in setup else ()) + (sid,))
    other = w.snapshot(install, v.CLINIC_B)
    out = _value(v.gw(install, "book_record", _b2_cmd(world, kind)))
    stored = v.stored_response(install, op)
    resp_kind = "OP_CONFLICT" if kind == "CONFLICT" else "OP_REJECTED"
    v.assert_op_response(stored, kind=resp_kind, retryable=retryable, session_after=status,
                         callback=callback, op_id=op, client_op_id="world-book")
    assert out.get("response_json") == stored, "the returned text differs from the stored bytes"
    row = v.op_row(install, op)
    assert (row["state"], row["appointment_ref"]) == ("FAILED", None)
    assert row["terminal_at"] == w.NOW
    v.assert_session(install, sid, status=status, last_op=op, failures=failures)
    v.assert_items(install, sid, items)
    assert w.snapshot(install, v.CLINIC_B) == other


@pytest.mark.parametrize("branch", ["ii_done", "iv"])
def test_vb1_cp4_b2_item_seam_does_not_fire_without_an_item(install: v.VB1Install,
                                                            world: w.World, branch: str) -> None:
    setup = _FFAIL[branch][0]
    sid = world.clinics[v.CLINIC_A].sessions["book"]
    if setup is not None:
        _owner(install, "UPDATE {schema}.m05_vb_call_sessions SET "
               + setup.replace("%(now)s", "%s") + " WHERE session_id = %s", (w.NOW, sid))
    v.set_hook(install, "m05_vb_book_record", 3)
    out = _value(v.gw(install, "book_record", _b2_cmd(world, "REJECTED")))
    assert "response_json" in out, out


def test_vb1_cp4_b2_item_fault_rolls_back_everything_then_attempt_2_commits_once(
        install: v.VB1Install, world: w.World) -> None:
    sid = world.clinics[v.CLINIC_A].sessions["book"]
    _owner(install, "UPDATE {schema}.m05_vb_call_sessions SET handoff_reasons ="
           " ARRAY['staff_request'] WHERE session_id = %s", (sid,))
    v.set_hook(install, "m05_vb_book_record", 1)
    before = _snap(install)
    out1 = v.gw(install, "book_record", _b2_cmd(world, "REJECTED", attempt=1))
    assert out1["outcome"] == "error", out1
    assert _snap(install) == before, "a faulted B2 left a partial write"
    _value(v.gw(install, "book_record", _b2_cmd(world, "REJECTED", attempt=2)))
    v.assert_session(install, sid, status="PENDING_STAFF", failures=1)
    v.assert_items(install, sid, {("staff_request", "")})
    again = v.gw(install, "book_record", _b2_cmd(world, "REJECTED", attempt=3))
    w.assert_stale_lease(again)  # terminal now: no second transition
    v.assert_session(install, sid, status="PENDING_STAFF", failures=1)


async def _held_with_pending(service: Any, pauses: v.Pauses, inst: v.VB1Install, s: Any,
                             point: str = "after_lease_check") -> tuple[str, Any]:
    sid = await verified(service)
    o = await offer(service, sid)
    pauses.hold(point)
    task = asyncio.create_task(book(service, sid, o))
    await asyncio.wait_for(pauses.reached(point), 20)
    return sid, task


def test_vb1_cp4_b2_retries_exhausted_is_503_nothing_committed_one_book(
        install: v.VB1Install, sim: Any, clock: v.FakeClock) -> None:
    p = v.Pauses()
    s1, s2 = v.service(install, sim, clock, "w1", p), v.service(install, sim, clock, "w2")

    async def go() -> tuple[str, Any]:
        sid, task = await _held_with_pending(s1, p, install, sim)
        try:
            assert (await s2.handoff(v.auth(), sid, "staff_request")).status == 200
            sim.arm("validation_error")
            v.set_hook(install, "m05_vb_book_record", 3)
            p.release("after_lease_check")
            return sid, await asyncio.wait_for(task, 20)
        finally:
            await v.settle(task)

    sid, reply = run(go())
    assert (reply.status, body(reply)["kind"]) == (503, "TEMPORARILY_UNAVAILABLE"), reply
    (op,) = v.ops_of(install, sid)
    assert (op["state"], op["response_json"], op["terminal_at"]) == ("INTENT", None, None)
    v.assert_session(install, sid, status="BOOKING", failures=0,
                     pending=frozenset({"staff_request"}))
    v.assert_items(install, sid, set())
    assert sim.calls["book"] == 1
    assert p.seen.count("before_b2_retry") == 2, p.seen
    _assert_one_lr_after_b2(_gw_names(s1))


def test_vb1_cp4_b2_stale_is_pending_confirmation_no_resend(install: v.VB1Install, sim: Any,
                                                            clock: v.FakeClock) -> None:
    p = v.Pauses()
    s1 = v.service(install, sim, clock, "w1", p)

    async def go() -> tuple[str, Any]:
        sid, task = await _held_with_pending(s1, p, install, sim, "after_book_return")
        try:
            (op,) = v.ops_of(install, sid)
            _owner(install, "UPDATE {schema}.m05_vb_operations SET lease_owner = 'r9' WHERE"
                   " op_id = %s", (op["op_id"],))
            p.release("after_book_return")
            return sid, await asyncio.wait_for(task, 20)
        finally:
            await v.settle(task)

    sim.arm("validation_error")
    sid, reply = run(go())
    assert body(reply)["kind"] == "PENDING_CONFIRMATION", reply
    (op,) = v.ops_of(install, sid)
    assert (op["state"], op["response_json"]) == ("INTENT", None)
    assert sim.calls["book"] == 1
    _assert_one_lr_after_b2(_gw_names(s1))
    assert "before_b2_retry" not in p.seen, "a P0003 refusal was retried"


# --- 7. canonical string encoding ---------------------------------------------------------------

_CORPUS = ["", "a", "\"", "\\", "\"\\\"", "\x7f", "\x80", "é", "中", "￿",
           "\U00010000", "\U0010ffff", "\x01\x1f", "\b\f\n\r\t", "  ", "</script>",
           "a\"b\\c\x7fd\x80e\U0001f600f"]


def test_vb1_cp4_sql_string_encoder_equals_python(install: v.VB1Install) -> None:
    from haloflow.m05.vb_units import _json_str_sql  # CP4 helper: imported here, not at top

    expr = _json_str_sql("t.x")
    bad = []
    for s in _CORPUS:
        got = v.q(install, f"SELECT {expr} FROM (SELECT %s::text AS x) AS t", (s,))[0][0]
        want = json.dumps(s, ensure_ascii=True)
        if got != want:
            bad.append((s, got, want))
    assert bad == [], bad
    assert v.q(install, f"SELECT {expr} FROM (SELECT NULL::text AS x) AS t")[0][0] is None


@pytest.mark.parametrize("callback", ["within one business day", "", None,
                                      "q\"b\\s\x7f\x80￿\U00010000\U0010ffff\n"],
                         ids=["seed", "empty", "absent", "edge"])
def test_vb1_cp4_response_bytes_end_to_end(install: v.VB1Install, sim: Any, clock: v.FakeClock,
                                           callback: str | None) -> None:
    """F-fail (i) with a client_op_id and a callback_text carrying every escape class: the stored
    bytes, the original reply and an HTTP replay equal Python's canonical encoding."""
    import sa_support as sa  # the admin configuration seam (bindings are not owner-writable)

    sa.admin(install, ("UPDATE " + install.schema + ".m05_vb_clinic_bindings SET callback_text"
                       " = %s WHERE clinic_id = %s").encode("utf-8"), (callback, v.CLINIC_A))
    assert v.q(install, "SELECT callback_text FROM {schema}.m05_vb_clinic_bindings WHERE"
               " clinic_id = %s", (v.CLINIC_A,)) == [(callback,)]
    cop = "c\"o\\p\x7fé\U0001f600"
    p = v.Pauses()
    s1, s2 = v.service(install, sim, clock, "w1", p), v.service(install, sim, clock, "w2")

    async def go() -> dict[str, Any]:
        sid = await verified(s1)
        o = await offer(s1, sid)
        p.hold("after_lease_check")
        task = asyncio.create_task(book(s1, sid, o, cop))
        try:
            await asyncio.wait_for(p.reached("after_lease_check"), 20)
            assert (await s2.handoff(v.auth(), sid, "staff_request")).status == 200
            sim.arm("validation_error")
            p.release("after_lease_check")
            first = await asyncio.wait_for(task, 20)
        finally:
            await v.settle(task)
        app = http.app_for(s2)
        replay = await http.apost(app, "book", http.payload("book", sid, o, cop))
        return {"sid": sid, "first": first, "replay": replay}

    r = run(go())
    op = v.op_id_of(install, r["sid"], cop)
    stored = v.stored_response(install, op)
    v.assert_op_response(stored, kind="OP_REJECTED", retryable=False,
                         session_after="PENDING_STAFF", callback=callback, op_id=op,
                         client_op_id=cop)
    assert r["first"].body == stored
    assert r["replay"].status_code == 200 and r["replay"].content == stored.encode("ascii")


@pytest.mark.parametrize("cop", ["nul\x00x", "lone\ud800x"], ids=["nul", "lone-surrogate"])
def test_vb1_cp4_unrepresentable_client_op_id_fails_closed(install: v.VB1Install, svc: Any,
                                                           sim: Any, cop: str) -> None:
    async def go() -> tuple[str, Any]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        return sid, await book(svc, sid, o, cop)

    sid, reply = run(go())
    assert reply.status != 200, reply
    assert v.ops_of(install, sid) == [] and sim.calls["book"] == 0


# --- 8. CP4 steps of rows deferred to CP5 -------------------------------------------------------


def test_vb1_cp4_step_t34_booking_in_progress(install: v.VB1Install, sim: Any,
                                              clock: v.FakeClock) -> None:
    p = v.Pauses()
    s1, s2 = v.service(install, sim, clock, "w1", p), v.service(install, sim, clock, "w2")

    async def go() -> tuple[str, Any]:
        sid = await verified(s1)
        oa, ob = await offer(s1, sid), await offer(s1, sid, "SLOT-NY-0002")
        sim.arm("validation_error")
        p.hold("after_lease_check")
        task = asyncio.create_task(book(s1, sid, oa, "op-a"))
        try:
            await asyncio.wait_for(p.reached("after_lease_check"), 20)
            other = await book(s2, sid, ob, "op-b")
            p.release("after_lease_check")
            await asyncio.wait_for(task, 20)
        finally:
            await v.settle(task)
        return sid, other

    sid, other = run(go())
    assert (other.status, body(other)["kind"]) == (409, "BOOKING_IN_PROGRESS"), other
    assert [o["client_op_id"] for o in v.ops_of(install, sid)] == ["op-a"]
    assert sim.calls["book"] == 1


def test_vb1_cp4_end_during_booking_is_recorded_with_a_goodbye(install: v.VB1Install, sim: Any,
                                                               clock: v.FakeClock) -> None:
    """Added after the first implementation run (frozen T66 HTTP (ii) rows: E during BOOKING
    answered 409 BOOKING_IN_PROGRESS). E only records the request; the reply is 200 with no
    outcome claim and no promise; the booking's F-fail (ii) then closes the session."""
    p = v.Pauses()
    s1, s2 = v.service(install, sim, clock, "w1", p), v.service(install, sim, clock, "w2")

    async def go() -> tuple[str, Any, dict[str, Any], Any]:
        sid = await verified(s1)
        o = await offer(s1, sid)
        sim.arm("validation_error")
        p.hold("after_lease_check")
        task = asyncio.create_task(book(s1, sid, o))
        try:
            await asyncio.wait_for(p.reached("after_lease_check"), 20)
            ended = await s2.end(v.auth(), sid, "done")
            mid = v.session_row(install, sid)
            p.release("after_lease_check")
            first = await asyncio.wait_for(task, 20)
        finally:
            await v.settle(task)
        return sid, ended, mid, first

    sid, ended, mid, first = run(go())
    assert (ended.status, body(ended)["kind"]) == (200, "END_RECORDED"), ended
    assert "callback" not in body(ended) and "book" not in body(ended).get("text", "").lower()
    assert (mid["status"], mid["end_requested"]) == ("BOOKING", "done"), mid
    assert body(first)["session_after"] == "DECLINED", first
    v.assert_session(install, sid, status="DECLINED", failures=1)


def test_vb1_cp4_step_t18_changed_payload_after_rejected(install: v.VB1Install, svc: Any,
                                                         sim: Any) -> None:
    async def go() -> tuple[str, Any]:
        sid, _o, _first = await _iv_session(svc, sim)
        o2 = await offer(svc, sid, "SLOT-NY-0002")
        return sid, await book(svc, sid, o2, "op-1")

    sid, reply = run(go())
    assert (reply.status, body(reply)["kind"]) == (409, "CHANGED_PAYLOAD"), reply
    assert sim.calls["book"] == 1 and len(v.ops_of(install, sid)) == 1


def test_vb1_cp4_step_t15a_first_attempt_conflict(install: v.VB1Install, svc: Any,
                                                  sim: Any) -> None:
    async def go() -> tuple[str, Any, list[dict[str, Any]]]:
        sid = await verified(svc)
        o = await offer(svc, sid)
        sim.external_book(v.CLINIC_A, "SLOT-NY-0001", "P2")
        reply = await book(svc, sid, o)
        return sid, reply, list(body(await svc.offers(v.auth(), sid, "VT-1"))["offers"])

    sid, reply, fresh = run(go())
    v.assert_op_response(reply.body, kind="OP_CONFLICT", retryable=True,
                         session_after="VERIFIED", callback=None,
                         op_id=v.op_id_of(install, sid, "op-1"), client_op_id="op-1")
    assert fresh and all(o["slot_ref"] != "SLOT-NY-0001" for o in fresh), fresh
    v.assert_session(install, sid, status="VERIFIED", failures=1)


@pytest.mark.parametrize("profile", ["athena-sim"])
@pytest.mark.parametrize("winner", ["first", "second"])
def test_vb1_cp4_step_t16_athena_loser_conflict_under_contention(
        install: v.VB1Install, sim: Any, clock: v.FakeClock, profile: str, winner: str) -> None:
    """CP4 step of the deferred T16 (design v1r1 section 8; added in CP4 v1r1 for Codex F2, after
    the product code). Two real sessions book the same slot through the simulator's
    SlotContention seam (keyed by op_ref) with the shared `drive_slot_contention` sequence, both
    winner orders. The winner is HELD at `after_written` (its B2 committed WRITTEN; F-ok is CP5
    and is not claimed here). While it is held, the loser's own reply and rows are asserted:
    OP_CONFLICT stored bytes, retryable, VERIFIED, failures 1, both pointers cleared/kept, two
    book calls and one appointment. The held winner is then released and its outcome is
    collected explicitly in cleanup. The frozen T16 row is not edited or bypassed.
    CP5 evolution (disclosed in the CP5 packet): the cleanup outcome was the CP5 skeleton at CP4;
    with F-ok implemented the released winner's reply is OP_BOOKED (assertions on the loser and
    on the held state are unchanged)."""
    from haloflow.synthetic.vb_scheduler_sim import SlotContention

    pa, pb = v.Pauses(), v.Pauses()
    s1, s2 = v.service(install, sim, clock, "w1", pa), v.service(install, sim, clock, "w2", pb)
    c = SlotContention()
    sim.contention = c
    c.hold("entry")
    c.hold("boundary")
    pa.hold("after_written")
    pb.hold("after_written")

    async def go() -> dict[str, Any]:
        a_sid, b_sid = await verified(s1), await verified(s2)
        oa, ob = await offer(s1, a_sid), await offer(s2, b_sid)
        ta = asyncio.create_task(book(s1, a_sid, oa))
        tb = asyncio.create_task(book(s2, b_sid, ob))
        out: dict[str, Any] = {}
        try:
            async def op_ref(sid: str) -> str:
                while True:  # B1 commits before book is entered; bounded by wait_for
                    rows = v.q(install, "SELECT op_ref FROM {schema}.m05_vb_operations WHERE"
                               " session_id = %s AND client_op_id = 'op-1'", (sid,))
                    if rows:
                        return str(rows[0][0])
                    await asyncio.sleep(0.01)

            ref = {sid: await asyncio.wait_for(op_ref(sid), 20) for sid in (a_sid, b_sid)}
            await asyncio.wait_for(asyncio.gather(c.reached("entry", ref[a_sid]),
                                                  c.reached("entry", ref[b_sid])), 20)
            out["book_calls_at_entry"] = sim.calls["book"]
            (tw, w_sid, pw), (tl, l_sid) = (((ta, a_sid, pa), (tb, b_sid)) if winner == "first"
                                            else ((tb, b_sid, pb), (ta, a_sid)))
            await v.drive_slot_contention(c, ref[w_sid], ref[l_sid])
            # the winner commits WRITTEN and is held; the loser finishes on its own
            await asyncio.wait_for(pw.reached("after_written"), 20)
            done, _pending = await asyncio.wait({tl}, timeout=20)
            out["loser_done"] = tl in done
            out["loser"] = (tl.exception() or tl.result()) if tl in done else None
            out["w_sid"], out["l_sid"] = w_sid, l_sid
            out["winner_held_done"] = tw.done()
            out["winner_session"] = v.session_row(install, w_sid)
            out["winner_op"] = v.op_row(install, v.op_id_of(install, w_sid, "op-1"))
            out["loser_session"] = v.session_row(install, l_sid)
            out["loser_op"] = v.op_row(install, v.op_id_of(install, l_sid, "op-1"))
            out["book_calls"], out["appointments"] = sim.calls["book"], base.n_appointments(sim)
            pw.release("after_written")  # explicit cleanup of the held winner (CP5 skeleton)
            out["winner_result"] = (await v.settle(tw))[0]
        finally:
            c.release_all()
            for p in (pa, pb):
                with contextlib.suppress(KeyError):
                    p.release("after_written")
            await v.settle(ta, tb)
        return out

    r = run(go())
    assert r["book_calls_at_entry"] == 2, "both contenders must be inside book"
    assert r["loser_done"], "the loser did not finish while the winner was held at after_written"
    assert not isinstance(r["loser"], BaseException), f"the loser raised: {r['loser']!r}"
    loser_op_id = v.op_id_of(install, r["l_sid"], "op-1")
    v.assert_op_response(r["loser"].body, kind="OP_CONFLICT", retryable=True,
                         session_after="VERIFIED", callback=None, op_id=loser_op_id,
                         client_op_id="op-1")
    assert r["loser"].body == r["loser_op"]["response_json"], "reply is not the stored bytes"
    assert r["loser_op"]["state"] == "FAILED" and r["loser_op"]["terminal_at"] is not None
    ls = r["loser_session"]
    assert (ls["status"], ls["failures"], ls["active_op_id"], ls["last_op_id"]) == (
        "VERIFIED", 1, None, loser_op_id), ls
    assert r["book_calls"] == 2 and r["appointments"] == 1, (r["book_calls"], r["appointments"])
    assert not r["winner_held_done"], "the winner finished while held"
    ws, wop = r["winner_session"], r["winner_op"]
    winner_op_id = v.op_id_of(install, r["w_sid"], "op-1")
    assert (ws["status"], ws["active_op_id"], ws["failures"]) == ("BOOKING", winner_op_id, 0), ws
    assert wop["state"] == "WRITTEN" and wop["appointment_ref"], wop
    # cleanup outcome (CP5 evolution): the released winner completes the read-back and F-ok
    assert not isinstance(r["winner_result"], BaseException), r["winner_result"]
    assert (r["winner_result"].status, r["winner_result"].kind) == (200, "OP_BOOKED"), \
        r["winner_result"]
    v.assert_items(install, r["l_sid"], set())
