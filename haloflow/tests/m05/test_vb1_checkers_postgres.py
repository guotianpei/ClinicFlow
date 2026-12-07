"""VB1 CP0 live controls for the shared deciding checkers and the test seams (v1r5 9.4: a
skeleton-blocked test's deciding assertion must be shown live against hand-built state).

Every skeleton-blocked row in test_vb1_postgres / _recovery_ / _late_ / _replay_ decides
through one or more of: `assert_session`, `assert_items`, `assert_i7_everywhere`,
`assert_op_response`, `counters`; and the seams `set_hook` + `vb_item_fault` (F3),
`RowLockBarrier` (F5) and `Pauses`. Each is run here against owner-built rows: it PASSES on the
correct state and FAILS, with the behavioural message, on a one-field-wrong state.
Classification: (c) mutation controls / (d) positive controls; all pass at CP0.
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Iterator
from typing import Any

import m02_support
import psycopg
import pytest
import sa_support as sa
import vb1_support as v
import vb1_world as w
from psycopg import sql

from haloflow.m05.vb_commands import ITEM_FAULT_MESSAGE, ITEM_INSERTING

pytestmark = pytest.mark.postgres


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[v.VB1Install]:
    yield from v.t238_install(request, m02_ids, m05_reset)


def test_vb1_ctl_assert_session_and_items(install: v.VB1Install) -> None:
    sid = v.owner_insert_session(install, "PENDING_STAFF", reasons=("staff_request",),
                                 done=("staff_request",))
    v.owner_insert_item(install, sid, "staff_request")
    v.assert_session(install, sid, status="PENDING_STAFF")
    v.assert_items(install, sid, {("staff_request", "")})
    with pytest.raises(AssertionError, match="expected session status DECLINED"):
        v.assert_session(install, sid, status="DECLINED")
    with pytest.raises(AssertionError, match="expected items"):
        v.assert_items(install, sid, {("staff_request", ""), ("retry_limit", "")})
    with pytest.raises(AssertionError, match="expected failures 1"):
        v.assert_session(install, sid, status="PENDING_STAFF", failures=1)
    pending = v.owner_insert_session(install, "VERIFIED", reasons=("staff_request",))
    with pytest.raises(AssertionError, match="expected pending"):
        v.assert_session(install, pending, status="VERIFIED")
    v.assert_session(install, pending, status="VERIFIED", pending=frozenset({"staff_request"}))


def test_vb1_ctl_assert_i7_everywhere(install: v.VB1Install) -> None:
    v.owner_insert_session(install, "VERIFIED")
    v.assert_i7_everywhere(install)
    v.owner_insert_session(install, "VERIFIED", reasons=("staff_request",))
    with pytest.raises(AssertionError, match="pending reason"):
        v.assert_i7_everywhere(install, no_pending=True)


def test_vb1_ctl_i7_pointer_to_a_terminal_op_is_caught(install: v.VB1Install) -> None:
    """Codex CP0 F7: a BOOKING session whose pointer names a TERMINAL op satisfies the schema
    CHECK (pointer non-null, status BOOKING) but must fail the non-terminal-pointer clause."""
    world = w.build_world(install)
    v.assert_i7_everywhere(install)
    op = world.clinics[v.CLINIC_A].ops["book"]
    out = v.as_role(install, v.OWNER, "UPDATE {schema}.m05_vb_operations SET state = 'FAILED',"
                    " response_json = '{}', terminal_at = now() WHERE op_id = %s", (op,))
    assert out["outcome"] == "success", out
    with pytest.raises(AssertionError, match="names FAILED op"):
        v.assert_i7_everywhere(install)


# --- F3: the stateless item-fault seam, live at transaction level ---------------------------


def _business_tx(inst: Any, sid: str, gateway: str, attempt: int) -> dict[str, Any]:
    """As the OWNER (the role every gateway body runs as): change business state, then call
    the seam exactly where a gateway inserts its item, then insert the item. One transaction."""
    with psycopg.connect(inst.ids.admin, autocommit=True) as conn:
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(v.OWNER)))
        try:
            with conn.transaction():
                conn.execute(f"UPDATE {inst.schema}.m05_vb_call_sessions SET failures ="
                             " failures + 1 WHERE session_id = %s", (sid,))
                conn.execute(f"SELECT {inst.schema}.vb_item_fault(%s, %s)", (gateway, attempt))
                conn.execute(f"INSERT INTO {inst.schema}.m05_vb_items (item_id, clinic_id,"
                             " session_id, reason, created_at) VALUES (gen_random_uuid(), %s,"
                             " %s, 'retry_limit', now())", (v.CLINIC_A, sid))
            return {"outcome": "success"}
        except psycopg.Error as error:
            return {"outcome": "error", "sqlstate": error.sqlstate,
                    "message": error.diag.message_primary}


def test_vb1_ctl_item_fault_seam_rolls_back_attempt_1_and_commits_attempt_2(
        install: v.VB1Install) -> None:
    """F3 live control: armed through attempt 1, the attempt-1 transaction raises at the item
    insert and NOTHING it changed survives (observed from another committed connection);
    attempt 2 commits; the seam is stateless (the rolled-back attempt does not disarm it, a
    repeat of attempt 1 still fails); 0 disarms."""
    sid = v.owner_insert_session(install, "VERIFIED")
    gateway = "m05_vb_book_record"
    v.set_hook(install, gateway, 1)
    out = _business_tx(install, sid, gateway, 1)
    assert (out["outcome"], out.get("sqlstate"), out.get("message")) == (
        "error", "P0001", ITEM_FAULT_MESSAGE), out
    assert v.session_row(install, sid)["failures"] == 0
    assert v.items(install, sid) == set()
    assert _business_tx(install, sid, gateway, 1)["outcome"] == "error"  # stateless
    assert _business_tx(install, sid, gateway, 2) == {"outcome": "success"}
    assert v.session_row(install, sid)["failures"] == 1
    assert v.items(install, sid) == {("retry_limit", "")}
    sid2 = v.owner_insert_session(install, "VERIFIED")
    v.set_hook(install, gateway, 0)
    assert _business_tx(install, sid2, gateway, 1) == {"outcome": "success"}
    # another gateway's arming does not affect this one
    v.set_hook(install, "m05_vb_late_finish", 3)
    sid3 = v.owner_insert_session(install, "VERIFIED")
    assert _business_tx(install, sid3, gateway, 1) == {"outcome": "success"}


def test_vb1_ctl_item_fault_seam_is_owner_only(install: v.VB1Install) -> None:
    """The runtime can neither arm the seam nor call the helper; the owner cannot add rows;
    every item-inserting gateway has a seeded row."""
    seeded = dict(v.q(install, "SELECT gateway, item_insert_fail_through_attempt FROM"
                      " {schema}.m05_vb_test_hooks"))
    assert len(seeded) == 18 and set(seeded.values()) == {0}, seeded
    assert set(ITEM_INSERTING) <= set(seeded)
    for statement in ("UPDATE {schema}.m05_vb_test_hooks SET item_insert_fail_through_attempt"
                      " = 1", "SELECT {schema}.vb_item_fault('m05_vb_book_record', 1)"):
        out = v.as_role(install, sa.RUNTIME, statement)
        assert (out["outcome"], out.get("sqlstate")) == ("error", "42501"), (statement, out)
    out = v.as_role(install, v.OWNER, "INSERT INTO {schema}.m05_vb_test_hooks (gateway)"
                    " VALUES ('x')")
    assert (out["outcome"], out.get("sqlstate")) == ("error", "42501"), out


# --- F5: the contention seam ----------------------------------------------------------------


def test_vb1_ctl_row_lock_barrier_blocks_and_orders_contenders(install: v.VB1Install) -> None:
    """F5 live control: two committed transactions that lock the session row first both
    block behind the barrier (seen in pg_blocking_pids), and commit in queue order."""
    sid = v.owner_insert_session(install, "VERIFIED")
    order: list[str] = []
    lock = threading.Lock()

    def contender(tag: str) -> None:
        with psycopg.connect(install.ids.admin, autocommit=True) as conn, conn.transaction():
            conn.execute(f"SELECT 1 FROM {install.schema}.m05_vb_call_sessions WHERE"
                         " session_id = %s FOR UPDATE", (sid,))
            with lock:
                order.append(tag)

    async def main(first: str, second: str) -> None:
        barrier = v.RowLockBarrier(install, sid)
        done_before = len(order)
        try:
            t1 = asyncio.create_task(asyncio.to_thread(contender, first))
            await barrier.wait_for(1)
            t2 = asyncio.create_task(asyncio.to_thread(contender, second))
            await barrier.wait_for(2)
            assert len(order) == done_before, "a contender passed the barrier"
            barrier.release()
            await v.settle(t1, t2)
        finally:
            barrier.close()

    asyncio.run(main("x", "y"))
    asyncio.run(main("y", "x"))
    assert order == ["x", "y", "y", "x"], order


def test_vb1_ctl_row_lock_barrier_times_out_when_nobody_blocks(install: v.VB1Install) -> None:
    sid = v.owner_insert_session(install, "VERIFIED")

    async def main() -> None:
        barrier = v.RowLockBarrier(install, sid)
        try:
            await barrier.wait_for(1, timeout=0.5)
        finally:
            barrier.close()

    with pytest.raises(AssertionError, match="only 0 of 1 blocked"):
        asyncio.run(main())


def test_vb1_ctl_pauses_hold_reached_release_and_kill() -> None:
    async def main() -> list[str]:
        p = v.Pauses()
        p.hold("after_lease_check")
        task = asyncio.create_task(p("after_lease_check"))
        await asyncio.wait_for(p.reached("after_lease_check"), 2)
        assert not task.done()
        p.release("after_lease_check")
        await asyncio.wait_for(task, 2)
        p.kill("after_intent")
        with pytest.raises(v.WorkerKilled):
            await p("after_intent")
        with pytest.raises(AssertionError):
            await p("not_a_pause_point")
        return p.seen

    assert asyncio.run(main()) == ["after_lease_check", "after_intent"]


def test_vb1_ctl_admin_configuration_seam(install: v.VB1Install) -> None:
    """(d) positive control for the T13/T14/T17d/T25/T66 configuration changes (admin seam)."""
    v.admin(install, "UPDATE {schema}.m05_vb_clinic_bindings SET callback_text = NULL,"
            " rules = jsonb_set(rules, '{horizon_days}', '0')"
            f" WHERE clinic_id = '{v.CLINIC_A}'")
    assert v.q(install, "SELECT callback_text, rules->>'horizon_days' FROM"
               " {schema}.m05_vb_clinic_bindings WHERE clinic_id = %s",
               (v.CLINIC_A,)) == [(None, "0")]


# --- F4: the exact response checker -------------------------------------------------------------


def _enc(d: dict[str, Any]) -> str:
    return json.dumps(d, ensure_ascii=True, separators=(",", ":"))


def test_vb1_ctl_assert_op_response() -> None:
    good = {"v": "vb1-r1", "kind": "OP_CONFLICT", "op_id": "o1", "client_op_id": "c1",
            "retryable": True, "session_after": "VERIFIED", "callback": None,
            "text": "That time was just taken. I can look for other times."}
    ok = {"kind": "OP_CONFLICT", "retryable": True, "session_after": "VERIFIED",
          "callback": None, "op_id": "o1", "client_op_id": "c1"}
    v.assert_op_response(_enc(good), **ok)  # type: ignore[arg-type]
    wrong: list[tuple[str, dict[str, Any], dict[str, Any]]] = [
        ("expected keys", {**good, "offers": []}, ok),
        ("expected ids", good, {**ok, "op_id": "o2"}),
        ("expected ids", good, {**ok, "client_op_id": "c2"}),
        ("expected callback", {**good, "callback": v.CALLBACK}, ok),
        ("expected text", {**good, "text": "That time is gone."}, ok),
        ("expected", good, {**ok, "retryable": False, "session_after": "PENDING_STAFF"}),
    ]
    for match, data, kwargs in wrong:
        with pytest.raises(AssertionError, match=match):
            v.assert_op_response(_enc(data), **kwargs)
    with pytest.raises(AssertionError, match="canonically encoded"):
        v.assert_op_response(json.dumps(good), **ok)  # type: ignore[arg-type]
    conf = {"appointment_ref": "SLOT-NY-0001", "start_local": "2027-03-15T10:30:00-04:00",
            "time_zone": v.NY, "provider_display": v.PROVIDER_DISPLAY,
            "location_display": v.LOCATION_DISPLAY}
    booked = {**good, "kind": "OP_BOOKED", "retryable": False,
              "session_after": "BOOKED_VERIFIED", "confirmation": conf,
              "text": f"You're booked with {v.PROVIDER_DISPLAY} at {v.LOCATION_DISPLAY},"
                      " Monday March 15 at 10:30."}
    bk = {**ok, "kind": "OP_BOOKED", "retryable": False, "session_after": "BOOKED_VERIFIED"}
    v.assert_op_response(_enc(booked), **bk, confirmation=conf)
    with pytest.raises(AssertionError, match="expected confirmation"):
        v.assert_op_response(_enc({**booked, "confirmation": {**conf, "provider_display":
                                                              "PR-1"}}),
                             **bk, confirmation=conf)


def test_vb1_ctl_stored_response(install: v.VB1Install) -> None:
    """v1r2 (R7): live control for `stored_response`, the byte oracle of every T66 row: it
    returns the stored text verbatim (no reserialisation: key order and spacing survive),
    and refuses an op with no stored response and an unknown op."""
    import uuid

    sid = v.owner_insert_session(install, "VERIFIED")
    offer_id, op, op2 = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    text = '{"v":"vb1-r1","kind":"OP_REJECTED","z":1,"a":2}'
    statements = [
        ("INSERT INTO {schema}.m05_vb_offers (offer_id, clinic_id, session_id, handle_sha256,"
         " patient_ref, visit_type_id, provider_id, department_id, location_id, slot_ref,"
         " start_utc, end_utc, time_zone, expires_at, created_at) VALUES (%s, %s, %s,"
         " repeat('a', 64), 'P1', 'VT-1', 'PR-1', 'D-NY', 'L-1', 'S', now(),"
         " now() + interval '20 minutes', 'America/New_York', now(), now())",
         (offer_id, v.CLINIC_A, sid)),
        ("INSERT INTO {schema}.m05_vb_operations (op_id, clinic_id, session_id, client_op_id,"
         " offer_id, state, origin_worker, canonical, digest, op_ref, response_json, terminal_at,"
         " created_at) VALUES (%s, %s, %s, 'c', %s, 'FAILED', 'w1', 'x', repeat('b', 64),"
         " repeat('c', 32), %s, now(), now())", (op, v.CLINIC_A, sid, offer_id, text)),
        ("INSERT INTO {schema}.m05_vb_operations (op_id, clinic_id, session_id, client_op_id,"
         " offer_id, state, origin_worker, canonical, digest, op_ref, created_at) VALUES"
         " (%s, %s, %s, 'c2', %s, 'INTENT', 'w1', 'x', repeat('d', 64), repeat('e', 32), now())",
         (op2, v.CLINIC_A, sid, offer_id)),
    ]
    for statement, params in statements:
        out = v.as_role(install, v.OWNER, statement, params)
        assert out["outcome"] == "success", out
    assert v.stored_response(install, op) == text  # verbatim, not json.dumps(json.loads())
    with pytest.raises(AssertionError, match="has no stored response"):
        v.stored_response(install, op2)
    with pytest.raises(AssertionError, match="has no stored response"):
        v.stored_response(install, str(uuid.uuid4()))


def test_vb1_ctl_http_byte_return() -> None:
    """v1r2 (Codex CP0 v1r1 R7): live control for the T66 HTTP deciding assertion
    `response.content == stored.encode()`, over the same httpx ASGI transport the HTTP rows
    use. A route returning the stored bytes verbatim passes; a route that re-serialises the
    parsed JSON (Starlette JSONResponse: ensure_ascii=False) changes the bytes of a stored
    response carrying an escaped non-ASCII display value and is caught."""
    import asyncio

    import httpx
    from fastapi import FastAPI, Response
    from fastapi.responses import JSONResponse

    stored = _enc({"v": "vb1-r1", "kind": "OP_BOOKED", "op_id": "o1", "client_op_id": "c1",
                   "retryable": False, "session_after": "BOOKED_VERIFIED", "callback": None,
                   "text": "t", "confirmation": {"provider_display": "Dr. José"}})
    assert "\\u00e9" in stored  # canonical ensure_ascii=True encoding
    app = FastAPI()

    @app.post("/verbatim")
    async def verbatim() -> Response:
        return Response(content=stored.encode("utf-8"), media_type="application/json")

    @app.post("/reserialised")
    async def reserialised() -> Response:
        return JSONResponse(json.loads(stored))

    async def get(path: str) -> bytes:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://vb1.test") as c:
            return (await c.post(path)).content

    good, bad = asyncio.run(get("/verbatim")), asyncio.run(get("/reserialised"))
    assert good == stored.encode("utf-8")
    assert json.loads(bad) == json.loads(stored)  # same JSON value ...
    assert bad != stored.encode("utf-8")  # ... different bytes: the assertion catches it


#: v1r3 (Codex CP0 v1r2 R6): every pinned non-booked shape, spelled out literally here (not
#: built from vb1_support's table), so the control also checks the table itself.
#: (kind, retryable, session_after, callback, exact pinned text)
_OTHER_CALLBACK = "by 5 pm today"
_PINNED_SHAPES: list[tuple[str, bool, str, str | None, str]] = [
    ("OP_UNRESOLVED", False, "PENDING_STAFF", v.CALLBACK,
     "I couldn't confirm whether that time was booked. A staff member will call you back"
     " within one business day."),
    ("OP_UNRESOLVED", False, "PENDING_STAFF", _OTHER_CALLBACK,
     "I couldn't confirm whether that time was booked. A staff member will call you back"
     " by 5 pm today."),
    ("OP_UNRESOLVED", False, "PENDING_STAFF", None,
     "I couldn't confirm whether that time was booked. A staff member will call you back."),
    ("OP_CONFLICT", False, "PENDING_STAFF", v.CALLBACK,
     "I couldn't book that time. A staff member will call you back within one business day."),
    ("OP_REJECTED", False, "PENDING_STAFF", v.CALLBACK,
     "I couldn't book that time. A staff member will call you back within one business day."),
    ("OP_CONFLICT", False, "DECLINED", None, "I couldn't book that time."),
    ("OP_REJECTED", False, "ABANDONED", None, "I couldn't book that time."),
    ("OP_CONFLICT", True, "VERIFIED", None,
     "That time was just taken. I can look for other times."),
    ("OP_REJECTED", True, "VERIFIED", None,
     "I couldn't book that time. I can look for other times."),
]


def _shape(kind: str, retryable: bool, after: str, callback: str | None,
           text: str) -> tuple[dict[str, Any], dict[str, Any]]:
    data = {"v": "vb1-r1", "kind": kind, "op_id": "o1", "client_op_id": "c1",
            "retryable": retryable, "session_after": after, "callback": callback, "text": text}
    want = {"kind": kind, "retryable": retryable, "session_after": after, "callback": callback,
            "op_id": "o1", "client_op_id": "c1"}
    return data, want


@pytest.mark.parametrize(("kind", "retryable", "after", "callback", "text"), _PINNED_SHAPES)
def test_vb1_ctl_pinned_text_accepts_each_shape(kind: str, retryable: bool, after: str,
                                                callback: str | None, text: str) -> None:
    """v1r3 R6 positive: each pinned shape passes the full response assertion, including the
    configured-callback interpolation (another clinic's callback text), the no-time variant
    for a clinic without callback_text, and the negated 'couldn't confirm' wording (which the
    v1r2 keyword oracle wrongly rejected)."""
    data, want = _shape(kind, retryable, after, callback, text)
    v.assert_op_response(_enc(data), **want)


#: Wrong texts, each checked through the SAME full assertion the scenario rows use.
#: (label, kind, retryable, session_after, callback, wrong text, expected failure)
_WRONG_TEXT: list[tuple[str, str, bool, str, str | None, str, str]] = [
    ("codex_false_schedule_claim", "OP_UNRESOLVED", False, "PENDING_STAFF", v.CALLBACK,
     "We have scheduled your appointment. Staff will follow up within one business day.",
     "expected text"),
    ("codex_promise_with_callback_null", "OP_REJECTED", False, "DECLINED", None,
     "A staff member will call you tomorrow.", "expected text"),
    ("v1r1_confirmed_and_booked", "OP_UNRESOLVED", False, "PENDING_STAFF", v.CALLBACK,
     "Your appointment is confirmed and booked.", "expected text"),
    ("promise_on_abandoned", "OP_CONFLICT", False, "ABANDONED", None,
     "I couldn't book that time. A staff member will call you back.", "expected text"),
    ("default_callback_not_interpolated", "OP_UNRESOLVED", False, "PENDING_STAFF",
     _OTHER_CALLBACK, "I couldn't confirm whether that time was booked. A staff member will"
     " call you back within one business day.", "expected text"),
    ("no_time_although_configured", "OP_REJECTED", False, "PENDING_STAFF", v.CALLBACK,
     "I couldn't book that time. A staff member will call you back.", "expected text"),
    ("callback_promise_missing", "OP_CONFLICT", False, "PENDING_STAFF", v.CALLBACK,
     "I couldn't book that time.", "expected text"),
    ("retry_text_promises", "OP_REJECTED", True, "VERIFIED", None,
     "I couldn't book that time. A staff member will call you back.", "expected text"),
    ("unpinned_callback_on_declined", "OP_REJECTED", False, "DECLINED", v.CALLBACK,
     f"I couldn't book that time. A staff member will call you back {v.CALLBACK}.",
     "no pinned synthetic text"),
    ("unpinned_retryable_pending", "OP_CONFLICT", True, "PENDING_STAFF", None,
     "That time was just taken. I can look for other times.", "no pinned synthetic text"),
]


@pytest.mark.parametrize(("label", "kind", "retryable", "after", "callback", "text", "match"),
                         _WRONG_TEXT, ids=[w[0] for w in _WRONG_TEXT])
def test_vb1_ctl_pinned_text_rejects_wrong_text(label: str, kind: str, retryable: bool,
                                                after: str, callback: str | None, text: str,
                                                match: str) -> None:
    """v1r3 R6 negative: Codex's two v1r2 counterexamples (false 'scheduled' claim with a
    callback; a callback promise with callback null on F-fail (ii)), the v1r1 counterexample,
    a promise on a no-item branch, a callback not interpolated from the configuration, a
    missing promise, and shapes the table does not pin are all rejected."""
    data, want = _shape(kind, retryable, after, callback, text)
    with pytest.raises(AssertionError, match=match):
        v.assert_op_response(_enc(data), **want)


def test_vb1_ctl_pinned_booked_text_and_callback() -> None:
    """v1r3 R6 OP_BOOKED: the pinned confirmation sentence from the read-back confirmation
    object (local wall time of start_local), plus the callback sentence exactly when callback
    is set (F-ok with a committed pending item)."""
    conf = {"appointment_ref": "A1", "start_local": "2027-11-07T01:30:00-05:00",
            "time_zone": v.NY, "provider_display": "Dr. Readback Only",
            "location_display": "Readback Suite 9"}
    base = "You're booked with Dr. Readback Only at Readback Suite 9, Sunday November 7 at 01:30."
    with_cb = f"{base} A staff member will also call you back {v.CALLBACK}."
    for callback, good, bad in ((None, base, with_cb), (v.CALLBACK, with_cb, base)):
        data, want = _shape("OP_BOOKED", False, "BOOKED_VERIFIED", callback, good)
        v.assert_op_response(_enc({**data, "confirmation": conf}), **want, confirmation=conf)
        with pytest.raises(AssertionError, match="expected text"):
            v.assert_op_response(_enc({**data, "text": bad, "confirmation": conf}), **want,
                                 confirmation=conf)
    data, want = _shape("OP_BOOKED", False, "BOOKED_VERIFIED", None,
                        base.replace("01:30", "06:30"))  # UTC wall time, not local
    with pytest.raises(AssertionError, match="expected text"):
        v.assert_op_response(_enc({**data, "confirmation": conf}), **want, confirmation=conf)


def test_vb1_ctl_counters_detect_every_change(install: v.VB1Install) -> None:
    """(c) `counters` changes when any one of its parts changes (replay interval oracle)."""
    sim = v.simulator("athena-sim")
    sid = v.owner_insert_session(install, "VERIFIED")
    base = v.counters(install, sid, sim)
    assert v.counters(install, sid, sim) == base
    sim.calls["book"] += 1
    assert v.counters(install, sid, sim) != base
    base = v.counters(install, sid, sim)
    sim.external_book(v.CLINIC_A, "SLOT-NY-0002", "P2")
    assert v.counters(install, sid, sim) != base
    base = v.counters(install, sid, sim)
    v.owner_insert_item(install, sid, "staff_request")
    assert v.counters(install, sid, sim) != base
    base = v.counters(install, sid, sim)
    assert v.as_role(install, v.OWNER, "UPDATE {schema}.m05_vb_call_sessions SET failures = 1"
                     " WHERE session_id = %s", (sid,))["outcome"] == "success"
    assert v.counters(install, sid, sim) != base
    # v1r2 (Codex CP0 v1r1 R7): the op and observation components, including a field outside
    # op_row and observation changes that keep the observation count
    import uuid

    offer_id, op, obs = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    for statement, params in (
        ("INSERT INTO {schema}.m05_vb_offers (offer_id, clinic_id, session_id, handle_sha256,"
         " patient_ref, visit_type_id, provider_id, department_id, location_id, slot_ref,"
         " start_utc, end_utc, time_zone, expires_at, created_at) VALUES (%s, %s, %s,"
         " repeat('a', 64), 'P1', 'VT-1', 'PR-1', 'D-NY', 'L-1', 'S', now(),"
         " now() + interval '20 minutes', 'America/New_York', now(), now())",
         (offer_id, v.CLINIC_A, sid)),
        ("INSERT INTO {schema}.m05_vb_operations (op_id, clinic_id, session_id, client_op_id,"
         " offer_id, state, origin_worker, canonical, digest, op_ref, response_json, terminal_at,"
         " created_at) VALUES (%s, %s, %s, 'c', %s, 'FAILED', 'w1', 'x', repeat('b', 64),"
         " repeat('c', 32), '{}', now(), now())", (op, v.CLINIC_A, sid, offer_id)),
        ("INSERT INTO {schema}.m05_vb_late_observations (obs_id, clinic_id, session_id, op_id,"
         " kind, received_at, status) VALUES (%s, %s, %s, %s, 'CONFLICT', now(), 'PENDING')",
         (obs, v.CLINIC_A, sid, op)),
    ):
        assert v.as_role(install, v.OWNER, statement, params)["outcome"] == "success"
    for statement, key in (
        ("UPDATE {schema}.m05_vb_operations SET book_started_at = now()"
         " WHERE op_id = %s", op),                                  # not in op_row
        ("UPDATE {schema}.m05_vb_late_observations SET attempts = 1 WHERE obs_id = %s", obs),
        ("UPDATE {schema}.m05_vb_late_observations SET lease_owner = 's1', lease_until ="
         " now() WHERE obs_id = %s", obs),                          # count unchanged
    ):
        base = v.counters(install, sid, sim)
        assert v.as_role(install, v.OWNER, statement, (key,))["outcome"] == "success"
        assert v.counters(install, sid, sim) != base, statement
