"""vbc (connected booking P1a) controlled-test staging: frozen-candidate RED tests, design v1r3 C4s
and section 3 rows S1-S6. SYNTHETIC / TEST ONLY.

Every DB row runs on a REAL vbc-provisioned tenant (t252, `vbc_support.t_vbc_install`) with the
REAL, UNCHANGED VB1 `VoiceBookingService` and the VB1 simulator (athena-sim) as the inner adapter.
Staged rows build the service through `vbc_controlled.build_controlled_test_service`; gateway rows
call `m05_vbc_read_canonical` / `m05_vbc_reconcile` directly through this file's controlled-role
port (`ControlGateways`).

Case ids, what each asserts, and the expected red outcome. "SCAFFOLDING at red" means the
controlled builder (or `Translator.handle`) raises NotImplementedError("VBC skeleton") before any
semantic assertion is reachable; "SEMANTIC at red" means a skeleton gateway answers P0001
"VBC skeleton" where the row pins a specific outcome.
- S1 (A7 staging, observed BEFORE release): `staged.arm_a7()`, then VB1 `book`. While the
  attribution latch is still closed: the op is committed UNRESOLVED and terminal with the stored
  response equal to the reply bytes (OP_UNRESOLVED, PENDING_STAFF, clinic A's callback, text
  starting with VB1's `UNRESOLVED_TEXT`); exactly one item `(write_unconfirmed_ambiguous, '')` for
  the op with `may_land_late = true`; session PENDING_STAFF; the inner `book` ran once (the
  appointment exists in the simulator, its response discarded); ZERO inner `get_appointment`,
  `list_patient_appointments` and `read_slot` calls. Red: SCAFFOLDING.
- S2 (A7 reconciliation after release): `staged.release_attribution()`, then
  `svc.reconcile(...)` returns "LINKED"; exactly one `m05_vbc_reconciliations` row linking op_id,
  clinic, the op's item_id and the simulator's one appointment_ref (r10_match MATCH on the stored
  canonical), an attr_digest EQUAL to `expected_attr_digest(appt)` (the vbc_controlled docstring
  definition, computed independently here) and unequal to every one-attribute-changed control and
  to the ref-only / json-defaults serialisations, and the probe record id; adapter `book` count 1;
  the op row is byte-unchanged (still UNRESOLVED, same response bytes); the item row is
  byte-unchanged (evidence linkage only, the obligation stays open). Red: SCAFFOLDING.
- S2g (gateway): on a real VB1 UNRESOLVED op (simulator faults, no staging) the controlled port's
  `m05_vbc_read_canonical` returns the op's state, stored canonical text and item id, and
  `m05_vbc_reconcile` (given the real matched digest) returns {"outcome": "LINKED"} and inserts
  the row with that digest verbatim; VB1 rows unchanged. Red: SEMANTIC (P0001 VBC skeleton).
- S2g-scope[same_clinic|other_clinic] (gateway, F3): read_canonical with clinic B paired with
  clinic A's op is P0002 VBC_NOT_FOUND with no value and no canonical text / item id in the
  answer; control: clinic A gets them. Red: SEMANTIC.
- S3[zero|two] (driver): zero matches (inner book refused before write) and two matching records
  (a duplicate vendor record): `svc.reconcile` returns "UNKNOWN", no row, item unchanged.
  Red: SCAFFOLDING.
- S3m[<r10 clause>] (driver, F2): exactly ONE record reaches the driver (`ScriptedList`, the
  inner adapter's list bypassing the simulator's own filter) and it fails one r10_match clause:
  "UNKNOWN", the controlled port never sends `m05_vbc_reconcile` (spy), no row, VB1 op / item /
  stored response unchanged. Red: SCAFFOLDING.
- S3x[match_first|match_last] (driver, F2): the list holds the match and an unrelated record:
  "LINKED", reconcile sent exactly once with the match's ref and digest, one row. Red: SCAFFOLDING.
- S3g[other_clinic|not_unresolved|foreign_item] (gateway): reconcile with clinic B, on a VERIFIED
  op with ITS OWN item (VB1 LO5 `late_result_contradiction`, so only the UNRESOLVED predicate can
  refuse), or with an item of another session: P0002 VBC_NOT_FOUND, no row. S3g[duplicate]: a
  second link for the same op_id is refused and the first row stays. Red: SEMANTIC.
- S4 (latch open): with nothing armed, a VB1 booking through the staged adapter is OP_BOOKED with
  the exact read-back confirmation; reads through the staged adapter equal the inner adapter's and
  reach it. Red: SCAFFOLDING.
- S5[no_report|delayed_report|unknown_keeps_item] (A6b): `svc.arm_a6b(call)`; the book tool call
  is held before the inner `book`; `status-update ended` is handled; at the moment the inner
  `book` is finally called (snapshot taken inside the inner adapter) the vbc binding is ENDED with
  `end_result_kind = END_RECORDED` and the VB1 session is BOOKING with `end_requested =
  disconnect`; `a6b_result == "END_RECORDED"`. Then the finaliser closes per VB1 (BOOKED_VERIFIED,
  op VERIFIED) and the appointment count from an independent simulator read is 1; the delayed
  report only sets `report_kind` and changes no VB1 state; with an UNKNOWN outcome (timeout after
  write, attribution reads failing) the op is UNRESOLVED and the item stays. Red: SCAFFOLDING.
- S5b (A6b deadline): no end signal; the hold persists in wall time; the injected clock advanced
  11 s releases it with `a6b_result == "INCONCLUSIVE"`, the binding still BOUND at the inner book;
  the booking completes normally (OP VERIFIED, BOOKED_VERIFIED, 1 appointment). Red: SCAFFOLDING.
- S6a (signature): `build_service` has exactly the normal parameters, keyword-only, no
  `**kwargs`/`*args`, nothing staging-like; its source never names `StagedAdapter`. The controlled
  builder takes `inner` and `environ`. PASSES at red by design (the signatures are pinned now).
- S6b (import graph): a child interpreter importing the normal-path modules (vbc_contract,
  vbc_vapi, vbc_listener, vbc_units, vbc_serve) has no `haloflow.m05.vbc_controlled` in
  `sys.modules`; control: importing vbc_controlled shows it. PASSES at red (no module imports it).
- S6c (refusal): the controlled builder raises a non-NotImplementedError naming
  VBC_CONTROLLED_TEST for environ {}, "0", "true"; "1" builds a service whose `staged` is a
  `StagedAdapter` over the given inner adapter. Red: SCAFFOLDING.
- S6d (build_service): builds a service whose VB1 adapter IS the given adapter (no wrapper) and that
  exposes no `staged`. Red: SCAFFOLDING.
- S6e (grant): `m05_vbc_reconcile` and `m05_vbc_read_canonical` are NOT executable by
  haloflow_runtime and ARE executable by the controlled-test role `haloflow_vbc_controlled`;
  control: `m05_vbc_claim` stays runtime-executable. Red: SEMANTIC - FAILS naming the recorded
  correction (the role does not exist; both functions are granted to the runtime role).

Interface assumptions (new in this file; the executable freeze reviews these):
- `build_controlled_test_service(*, vb1_gateways, vbc_gateways, control_gateways, inner, settings,
  display_map, clock, worker_id, environ=None, pause=None)` returns a service with `.vb1` (the VB1
  `VoiceBookingService` over the staged adapter), `.translator` (a `Translator` over `.vb1`),
  `.staged` (the `StagedAdapter`), `.arm_a6b(call_id, *, deadline_s=A6B_DEADLINE_S)`,
  `.a6b_result` (None, "END_RECORDED" or "INCONCLUSIVE") and
  `async .reconcile(*, clinic_id, op_id, probe_record_id) -> "LINKED" | "UNKNOWN"` (the driver:
  read_canonical through `control_gateways`, an independent inner `list_patient_appointments` in
  the op's window, VB1's `r10_match`, then `m05_vbc_reconcile` only on exactly one MATCH).
- `StagedAdapter(inner)`: `.inner`; `.arm_a7()` (the next `book` forwards, discards the response,
  returns `BookRaw(TIMEOUT)` and closes the attribution latch); `.attribution_closed`;
  `.release_attribution()`; `.book_held` (True while an A6b hold is in force).
- The A6b deadline runs on the service's injected `clock`; the latch polls in wall time.
- `vbc_service.build_service(*, vb1_gateways, vbc_gateways, adapter, settings, display_map,
  clock, worker_id)` (normal path; `vbc_controlled` holds only the staging wrapper and the
  controlled builder) returns a service with `.vb1` and `.translator`.
- Gateway commands: read_canonical `{"clinic_id", "op_id", "now"}` -> `{"op_id", "state",
  "canonical" (the stored text), "item_id"}`; reconcile `{"clinic_id", "op_id", "item_id",
  "appointment_ref", "attr_digest", "read_at", "probe_record_id", "now"}` -> `{"outcome":
  "LINKED"}`; refusals P0002 `VBC_NOT_FOUND`.
- `ControlGateways` acts as `haloflow_vbc_controlled` (admin login, SET ROLE) when that role exists;
  until the recorded correction creates it, as the runtime role (the current grant), so S2/S2g/S3g
  exercise the linkage either way while S6e carries the authority check.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import subprocess
import sys
import uuid
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, timedelta
from typing import Any, Final

import m02_support
import psycopg
import pytest
import sa_support as sa
import vb1_support as v
import vbc_support as w
from psycopg import sql

from haloflow.m05 import vb_text

pytestmark = pytest.mark.postgres

CONTROLLED_ROLE: Final = "haloflow_vbc_controlled"
RUNTIME: Final = sa.RUNTIME
ENV_ON: Final = {"VBC_CONTROLLED_TEST": "1"}
P1_PHONE: Final = v.PATIENTS_A[0][1]
DOB_OK: Final = {"dob": v.PATIENTS_A[0][3]}
PATIENT: Final = v.PATIENTS_A[0][0]
FIELDS: Final = ("visit_type_id", "provider_id", "department_id", "location_id", "slot_ref",
                 "start_utc", "end_utc")
READS: Final = ("get_appointment", "list_patient_appointments", "read_slot")
CAUSE: Final = "write_unconfirmed_ambiguous"
WAIT_S: Final = 20.0
CORRECTION: Final = (
    "RECORDED CORRECTION NEEDED (design C4s / S6): create NOLOGIN role haloflow_vbc_controlled"
    " at platform level (new Alembic revision 010 on the 005/008 pattern, plus its"
    " provisioning.json role profile, migrator edge and tenant-schema USAGE), then grant"
    " m05_vbc_reconcile and m05_vbc_read_canonical (vbc_units t251/t252) to it instead of"
    " haloflow_runtime")


# --- the controlled-test role's gateway port ------------------------------------------------------


def _control_role(inst: Any) -> str:
    rows = v.q(inst, "SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = %s", (CONTROLLED_ROLE,))
    return CONTROLLED_ROLE if rows else RUNTIME


def cgw(inst: Any, name: str, command: dict[str, Any]) -> dict[str, Any]:
    """One committed call of `m05_vbc_<name>(jsonb)` as the controlled-test role (see the module
    docstring for the pre-correction fallback). Same result shape as `vbc_support.gw`."""
    statement = sql.SQL("SELECT {}.{}(%s::jsonb)").format(
        sql.Identifier(inst.schema), sql.Identifier(f"m05_vbc_{name}"))
    role = _control_role(inst)
    conninfo = inst.ids.admin if role == CONTROLLED_ROLE else inst.ids.logins[RUNTIME]
    with psycopg.connect(conninfo, autocommit=True) as conn:
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
        try:
            with conn.transaction():
                conn.execute("SELECT set_config('app.tenant_id', %s, true)", (inst.tenant_id,))
                row = conn.execute(statement, (json.dumps(command),)).fetchone()
            return {"outcome": "success", "value": None if row is None else row[0]}
        except psycopg.Error as error:
            return {"outcome": "error", "sqlstate": error.sqlstate,
                    "message": error.diag.message_primary}


class ControlGateways:
    """The `control_gateways` port: `async call(gateway, command)` over `cgw`; a SQL error raises
    `vb1_support.GatewayError`."""

    def __init__(self, inst: Any) -> None:
        self.inst = inst
        self.calls: list[str] = []
        #: the spy: every (gateway without the m05_vbc_ prefix, command) in call order
        self.commands: list[tuple[str, dict[str, Any]]] = []

    def called(self, name: str) -> list[dict[str, Any]]:
        """The commands sent to `m05_vbc_<name>`, in order."""
        return [c for g, c in self.commands if g == name]

    async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(gateway)
        self.commands.append((gateway.removeprefix("m05_vbc_"), dict(command)))
        out = await asyncio.to_thread(cgw, self.inst, gateway.removeprefix("m05_vbc_"), command)
        if out["outcome"] != "success":
            raise v.GatewayError(out.get("sqlstate"), out.get("message"))
        value = out["value"]
        return value if isinstance(value, dict) else {"value": value}


# --- builders ------------------------------------------------------------------------------------


def controlled(inst: Any, inner: Any, clock: v.FakeClock, *,
               environ: dict[str, str] | None = None,
               control: ControlGateways | None = None) -> Any:
    from haloflow.m05.vbc_controlled import build_controlled_test_service

    try:
        return build_controlled_test_service(
            vb1_gateways=w.FaultGateways(inst), vbc_gateways=w.VbcGateways(inst),
            control_gateways=ControlGateways(inst) if control is None else control,
            inner=inner, settings=w.settings(),
            display_map=w.DISPLAY_MAP, clock=clock, worker_id="w1",
            environ=ENV_ON if environ is None else environ)
    except NotImplementedError as error:
        pytest.fail("SCAFFOLDING at red: build_controlled_test_service raised"
                    f" NotImplementedError({error})")


def run(coro: Any) -> Any:
    return asyncio.run(coro)


async def wait_until(pred: Callable[[], bool], what: str, timeout: float = WAIT_S) -> None:
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not pred():
        if loop.time() > end:
            raise AssertionError(f"timed out waiting for {what}")
        await asyncio.sleep(0.01)


# --- VB1 request helpers (the VB1 public methods, unchanged) -------------------------------------


def body(reply: Any) -> dict[str, Any]:
    data = json.loads(reply.body)
    assert isinstance(data, dict)
    return data


async def verified(vb1: Any) -> str:
    reply = await vb1.open_session(v.auth(), f"call-{uuid.uuid4().hex[:12]}")
    assert reply.status == 200, reply
    sid = str(body(reply)["session_id"])
    await vb1.identify(v.auth(), sid, P1_PHONE)
    assert body(await vb1.verify(v.auth(), sid, DOB_OK))["kind"] == "VERIFIED"
    return sid


async def offer(vb1: Any, sid: str, slot: str = "SLOT-NY-0001") -> dict[str, Any]:
    offers = body(await vb1.offers(v.auth(), sid, "VT-1"))["offers"]
    return dict(next(o for o in offers if o["slot_ref"] == slot))


async def book(vb1: Any, sid: str, o: dict[str, Any], cop: str = "op-1") -> Any:
    return await vb1.book(v.auth(), sid, cop, o["handle"], {k: str(o[k]) for k in FIELDS})


def reads(sim: Any) -> dict[str, int]:
    return {k: int(sim.calls[k]) for k in READS}


def p1_active(sim: Any) -> list[Any]:
    """The independent read: the simulator store itself, never through VB1."""
    return [a for a in sim.active_appointments(v.CLINIC_A) if a.patient_ref == PATIENT]


# --- database reads ------------------------------------------------------------------------------


def item_rows(inst: Any, sid: str) -> list[dict[str, Any]]:
    rows = v.q(inst, "SELECT item_id::text, reason, discriminator, op_id::text, may_land_late,"
               " to_jsonb(i)::text FROM {schema}.m05_vb_items i WHERE session_id = %s"
               " ORDER BY item_id", (sid,))
    return [dict(zip(("item_id", "reason", "discriminator", "op_id", "may_land_late", "json"), r,
                     strict=True)) for r in rows]


def op_json(inst: Any, op_id: str) -> str:
    return str(v.q(inst, "SELECT to_jsonb(o)::text FROM {schema}.m05_vb_operations o"
                   " WHERE op_id = %s", (op_id,))[0][0])


def recon_rows(inst: Any, op_id: str | None = None) -> list[dict[str, Any]]:
    where, params = ("WHERE op_id = %s", (op_id,)) if op_id else ("", ())
    rows = v.q(inst, "SELECT op_id::text, clinic_id, item_id::text, appointment_ref, attr_digest,"
               " probe_record_id FROM {schema}.m05_vbc_reconciliations " + where, params)
    return [dict(zip(("op_id", "clinic_id", "item_id", "appointment_ref", "attr_digest",
                      "probe_record_id"), r, strict=True)) for r in rows]


def binding_row(inst: Any, call_id: str) -> dict[str, Any] | None:
    rows = v.q(inst, "SELECT state, end_kind, end_result_kind, report_kind"
               " FROM {schema}.m05_vbc_calls WHERE provider = 'vapi' AND org_id = %s"
               " AND call_id = %s", (w.ORG, call_id))
    assert len(rows) <= 1, rows
    return dict(zip(("state", "end_kind", "end_result_kind", "report_kind"), rows[0],
                    strict=True)) if rows else None


def sid_of(inst: Any, call_id: str) -> str:
    rows = v.q(inst, "SELECT session_id::text FROM {schema}.m05_vb_call_sessions"
               " WHERE provider_call_id = %s", (w.pcid(call_id),))
    assert len(rows) == 1, f"expected one VB1 session for the call, got {rows}"
    return str(rows[0][0])


def stored_canonical(inst: Any, op_id: str) -> str:
    return str(v.q(inst, "SELECT canonical FROM {schema}.m05_vb_operations WHERE op_id = %s",
                   (op_id,))[0][0])


# --- an inner adapter that snapshots the database when `book` finally reaches it ----------------


class BookSnapshot:
    """Delegates every adapter method to `inner`; on `book` it first records the vbc binding row
    and the VB1 session row (the A6b ordering proof: what was committed when the latch let the
    book through)."""

    def __init__(self, inner: Any, inst: Any) -> None:
        self._inner = inner
        self._inst = inst
        self.call_id: str | None = None
        self.at_book: list[dict[str, Any]] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def book(self, *args: Any, **kwargs: Any) -> Any:
        assert self.call_id is not None
        snap = {"binding": await asyncio.to_thread(binding_row, self._inst, self.call_id),
                "session": await asyncio.to_thread(
                    v.session_row, self._inst,
                    await asyncio.to_thread(sid_of, self._inst, self.call_id))}
        self.at_book.append(snap)
        return await self._inner.book(*args, **kwargs)


class ScriptedList:
    """The reconcile driver's input seam (F2): delegates every adapter method to `inner`; once
    `script` is set, `list_patient_appointments` returns EXACTLY those records (the simulator's
    own patient/clinic/window filter is bypassed, so a deliberately wrong record really reaches
    the driver) and records each call in `list_calls`."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.script: list[Any] | None = None
        self.list_calls: list[tuple[Any, ...]] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def list_patient_appointments(self, *args: Any, **kwargs: Any) -> Any:
        if self.script is None:
            return await self._inner.list_patient_appointments(*args, **kwargs)
        self.list_calls.append((args, kwargs))
        return list(self.script)


# --- the attr_digest oracle (F2), computed independently of the implementation ------------------

#: the vendor visit type the clinic-A binding maps VT-1 to (the one r10_match finds)
VENDOR_VT: Final = "VVT-1"
#: the matched attributes of vb_booking.r10_match's clauses, plus the appointment ref
DIGEST_KEYS: Final = ("appointment_ref", "status", "practice_id", "patient_ref", "provider_id",
                      "department_id", "location_id", "vendor_visit_type_id", "start_utc",
                      "end_utc")


def _z(instant: Any) -> str:
    return str(instant.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))


def attr_evidence(appt: Any, vendor_visit_type_id: str = VENDOR_VT) -> dict[str, str]:
    """The matched-attribute object of the vbc_controlled docstring, from the matched record."""
    out = {"appointment_ref": appt.appointment_ref, "status": appt.status,
           "practice_id": appt.practice_id, "patient_ref": appt.patient_ref,
           "provider_id": appt.provider_id, "department_id": appt.department_id,
           "location_id": appt.location_id, "vendor_visit_type_id": vendor_visit_type_id,
           "start_utc": _z(appt.start_utc), "end_utc": _z(appt.end_utc)}
    assert tuple(sorted(out)) == tuple(sorted(DIGEST_KEYS))
    return out


def expected_attr_digest(appt: Any, vendor_visit_type_id: str = VENDOR_VT) -> str:
    """lowercase hex SHA-256 of the UTF-8 canonical JSON (sorted keys, compact separators,
    ensure_ascii False) of `attr_evidence`."""
    text = json.dumps(attr_evidence(appt, vendor_visit_type_id), sort_keys=True,
                      separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def wrong_digests(appt: Any) -> dict[str, str]:
    """Controls: the digest with ONE attribute changed (each key), plus the two near-miss
    serialisations (ref alone; non-compact/unsorted json.dumps defaults)."""
    later = timedelta(minutes=5)
    changed = {"appointment_ref": replace(appt, appointment_ref=appt.appointment_ref + "-X"),
               "status": replace(appt, status="inactive"),
               "practice_id": replace(appt, practice_id=v.PRACTICE_B),
               "patient_ref": replace(appt, patient_ref="P2"),
               "provider_id": replace(appt, provider_id="PR-2"),
               "department_id": replace(appt, department_id="D-AZ"),
               "location_id": replace(appt, location_id="L-2"),
               "start_utc": replace(appt, start_utc=appt.start_utc + later),
               "end_utc": replace(appt, end_utc=appt.end_utc + later)}
    out = {k: expected_attr_digest(a) for k, a in changed.items()}
    out["vendor_visit_type_id"] = expected_attr_digest(appt, "VVT-2")
    assert set(out) == set(DIGEST_KEYS)
    out["ref_only"] = hashlib.sha256(appt.appointment_ref.encode("utf-8")).hexdigest()
    out["json_defaults"] = hashlib.sha256(
        json.dumps(attr_evidence(appt)).encode("utf-8")).hexdigest()
    return out


def assert_digest(recorded: str, appt: Any) -> None:
    assert len(recorded) == 64 and set(recorded) <= set("0123456789abcdef"), recorded
    assert recorded == expected_attr_digest(appt), (recorded, attr_evidence(appt))
    for what, other in wrong_digests(appt).items():
        assert other != recorded, f"the recorded digest equals the {what} control"


# --- fixtures ------------------------------------------------------------------------------------


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[w.VbcInstall]:
    yield from w.t_vbc_install(request, m02_ids, m05_reset)


@pytest.fixture
def sim() -> Any:
    return v.simulator("athena-sim")


@pytest.fixture
def clock() -> v.FakeClock:
    return v.FakeClock()


# --- S1 / S2: A7 staging and reconciliation ------------------------------------------------------


async def _a7_staged(install: Any, sim: Any, svc: Any) -> tuple[str, str, Any]:
    """S1's scenario: returns (session, op, reply) with the attribution latch still closed."""
    sid = await verified(svc.vb1)
    o = await offer(svc.vb1, sid)
    before = reads(sim)
    svc.staged.arm_a7()
    reply = await book(svc.vb1, sid, o)
    assert svc.staged.attribution_closed, "the attribution latch must still be closed"
    assert reads(sim) == before, f"inner reads while the latch is closed: {before} -> {reads(sim)}"
    return sid, v.op_id_of(install, sid, "op-1"), reply


def _assert_s1_state(install: Any, sim: Any, sid: str, op: str, reply: Any) -> None:
    data = v.assert_op_response(reply.body, kind="OP_UNRESOLVED", retryable=False,
                                session_after="PENDING_STAFF", callback=v.CALLBACK, op_id=op,
                                client_op_id="op-1")
    assert str(data["text"]).startswith(vb_text.UNRESOLVED_TEXT), data["text"]
    row = v.op_row(install, op)
    assert row["state"] == "UNRESOLVED" and row["terminal_at"] is not None, row
    assert row["response_json"] == reply.body, "stored response differs from the reply bytes"
    items = item_rows(install, sid)
    assert [(i["reason"], i["discriminator"], i["op_id"], i["may_land_late"]) for i in items] \
        == [(CAUSE, "", op, True)], items
    v.assert_session(install, sid, status="PENDING_STAFF", failures=0)
    assert sim.calls["book"] == 1 and len(p1_active(sim)) == 1, \
        (sim.calls["book"], p1_active(sim))


def test_vbc_s1_a7_unresolved_committed_before_release(install: Any, sim: Any,
                                                       clock: v.FakeClock) -> None:
    """S1. SCAFFOLDING at red (build_controlled_test_service raises NotImplementedError)."""
    svc = controlled(install, sim, clock)

    async def go() -> None:
        sid, op, reply = await _a7_staged(install, sim, svc)
        _assert_s1_state(install, sim, sid, op, reply)   # observed while the latch is closed
        assert svc.staged.attribution_closed
        assert reads(sim) == dict.fromkeys(READS, 0), reads(sim)

    run(go())


def test_vbc_s1b_closed_latch_answers_every_attribution_read_unknown(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """v1r28 (green fault campaign M35c). While the A7 attribution latch is closed, EACH of the
    three attribution reads called directly on the staged adapter (get_appointment,
    list_patient_appointments, read_slot) answers unknown and none reaches the inner adapter;
    after release_attribution the same three calls reach the inner once each (control)."""
    from haloflow.m05.vb_contract import SlotStateKind, Unknown, Window

    svc = controlled(install, sim, clock)

    async def go() -> None:
        await _a7_staged(install, sim, svc)
        assert svc.staged.attribution_closed
        (appt,) = p1_active(sim)
        b = v.binding()
        win = Window(appt.start_utc, appt.end_utc)
        before = reads(sim)
        got = await svc.staged.get_appointment(b, appt.appointment_ref)
        assert isinstance(got, Unknown) and reads(sim) == before, (got, reads(sim))
        listed = await svc.staged.list_patient_appointments(b, PATIENT, win)
        assert isinstance(listed, Unknown) and reads(sim) == before, (listed, reads(sim))
        slot = await svc.staged.read_slot(b, "SLOT-NY-0001")
        assert slot.kind is SlotStateKind.UNKNOWN and reads(sim) == before, (slot, reads(sim))
        svc.staged.release_attribution()
        await svc.staged.get_appointment(b, appt.appointment_ref)
        await svc.staged.list_patient_appointments(b, PATIENT, win)
        await svc.staged.read_slot(b, "SLOT-NY-0001")
        assert reads(sim) == {k: n + 1 for k, n in before.items()}, (before, reads(sim))

    run(go())


def test_vbc_s2_release_then_reconcile_links_one_appointment(install: Any, sim: Any,
                                                             clock: v.FakeClock) -> None:
    """S2. SCAFFOLDING at red."""
    svc = controlled(install, sim, clock)

    async def go() -> None:
        sid, op, reply = await _a7_staged(install, sim, svc)
        _assert_s1_state(install, sim, sid, op, reply)
        op_before, items_before = op_json(install, op), item_rows(install, sid)
        svc.staged.release_attribution()
        assert not svc.staged.attribution_closed
        out = await svc.reconcile(clinic_id=v.CLINIC_A, op_id=op, probe_record_id="probe-s2-1")
        assert out == "LINKED", out
        (appt,) = p1_active(sim)
        rows = recon_rows(install)
        assert len(rows) == 1, rows
        r = rows[0]
        assert (r["op_id"], r["clinic_id"], r["item_id"], r["appointment_ref"],
                r["probe_record_id"]) == (op, v.CLINIC_A, items_before[0]["item_id"],
                                          appt.appointment_ref, "probe-s2-1"), r
        assert len(r["attr_digest"]) == 64 and set(r["attr_digest"]) <= set("0123456789abcdef")
        assert_digest(r["attr_digest"], appt)   # F2: the matched-attribute digest, with controls
        assert sim.calls["book"] == 1
        assert op_json(install, op) == op_before, "the VB1 op changed (it must stay UNRESOLVED)"
        assert v.stored_response(install, op) == reply.body
        assert item_rows(install, sid) == items_before, "the staff item changed (must stay open)"
        v.assert_session(install, sid, status="PENDING_STAFF", failures=0)

    run(go())


# --- gateway-level linkage on a real VB1 UNRESOLVED op (no staging) -------------------------------


async def _unresolved_plain(install: Any, sim: Any, clock: v.FakeClock, cop: str = "op-1",
                            slot: str = "SLOT-NY-0001") -> tuple[str, str]:
    """A real VB1 UNRESOLVED op without staging: timeout after the write and both attribution
    reads failing give UNDETERMINED, so F-unres `write_unconfirmed_ambiguous`."""
    svc = v.service(install, sim, clock)
    sid = await verified(svc)
    o = await offer(svc, sid, slot)
    sim.arm("timeout_after_write")
    sim.arm("attribution_read_fail")
    await book(svc, sid, o, cop)
    op = v.op_id_of(install, sid, cop)
    assert v.op_row(install, op)["state"] == "UNRESOLVED", v.op_row(install, op)
    return sid, op


def _reconcile_cmd(op: str, item_id: str, appt: Any, clinic: str = v.CLINIC_A) -> dict[str, Any]:
    """The driver's command for `appt`, with the REAL attr_digest over its matched attributes
    (the gateway stores the digest the caller supplies; S2g pins that it is stored verbatim)."""
    return {"clinic_id": clinic, "op_id": op, "item_id": item_id,
            "appointment_ref": appt.appointment_ref, "attr_digest": expected_attr_digest(appt),
            "read_at": w.NOW, "probe_record_id": "probe-gw-1", "now": w.NOW}


def test_vbc_s2g_read_canonical_and_reconcile_gateways(install: Any, sim: Any,
                                                       clock: v.FakeClock) -> None:
    """S2g. SEMANTIC at red (the skeleton gateways raise P0001 'VBC skeleton')."""
    sid, op = run(_unresolved_plain(install, sim, clock))
    (item,) = item_rows(install, sid)
    (appt,) = p1_active(sim)
    op_before = op_json(install, op)
    read = cgw(install, "read_canonical", {"clinic_id": v.CLINIC_A, "op_id": op, "now": w.NOW})
    assert read["outcome"] == "success", f"read_canonical: {read}"
    val = read["value"]
    assert (val["op_id"], val["state"], val["canonical"], val["item_id"]) == (
        op, "UNRESOLVED", stored_canonical(install, op), item["item_id"]), val
    out = cgw(install, "reconcile", _reconcile_cmd(op, item["item_id"], appt))
    assert out == {"outcome": "success", "value": {"outcome": "LINKED"}}, out
    rows = recon_rows(install, op)
    assert [(r["item_id"], r["appointment_ref"]) for r in rows] == [
        (item["item_id"], appt.appointment_ref)], rows
    assert_digest(rows[0]["attr_digest"], appt)   # stored verbatim, the real matched digest
    assert op_json(install, op) == op_before and item_rows(install, sid) == [item]


@pytest.mark.parametrize("case", ["same_clinic", "other_clinic"])
def test_vbc_s2g_read_canonical_is_clinic_scoped(install: Any, sim: Any, clock: v.FakeClock,
                                                 case: str) -> None:
    """S2g-scope (F3). SEMANTIC at red (P0001 'VBC skeleton'): clinic B paired with clinic A's
    op is refused P0002 VBC_NOT_FOUND and returns no canonical/item data; control: clinic A
    returns them."""
    sid, op = run(_unresolved_plain(install, sim, clock))
    (item,) = item_rows(install, sid)
    canonical = stored_canonical(install, op)
    clinic = v.CLINIC_A if case == "same_clinic" else v.CLINIC_B
    out = cgw(install, "read_canonical", {"clinic_id": clinic, "op_id": op, "now": w.NOW})
    if case == "same_clinic":
        assert out["outcome"] == "success", out
        val = out["value"]
        assert (val["op_id"], val["state"], val["canonical"], val["item_id"]) == (
            op, "UNRESOLVED", canonical, item["item_id"]), val
        return
    assert (out.get("sqlstate"), out.get("message")) == ("P0002", "VBC_NOT_FOUND"), out
    assert "value" not in out, out
    leaked = json.dumps(out)
    assert canonical not in leaked and item["item_id"] not in leaked, out


# --- S3: no linkage on zero / two matches, and gateway refusals ----------------------------------


@pytest.mark.parametrize("case", ["zero", "two"])
def test_vbc_s3_zero_or_two_matches_link_nothing(install: Any, sim: Any, clock: v.FakeClock,
                                                 case: str) -> None:
    """S3. SCAFFOLDING at red."""
    svc = controlled(install, sim, clock)

    async def go() -> None:
        sid = await verified(svc.vb1)
        o = await offer(svc.vb1, sid)
        if case == "zero":
            sim.arm("error_before_write")   # the inner book writes nothing (response discarded)
        svc.staged.arm_a7()
        await book(svc.vb1, sid, o)
        op = v.op_id_of(install, sid, "op-1")
        assert v.op_row(install, op)["state"] == "UNRESOLVED"
        if case == "two":
            (appt,) = p1_active(sim)
            dup = replace(appt, appointment_ref=appt.appointment_ref + "-DUP")
            sim.clinics[v.CLINIC_A].appointments[dup.appointment_ref] = dup
            assert len(p1_active(sim)) == 2
        else:
            assert p1_active(sim) == []
        items_before = item_rows(install, sid)
        svc.staged.release_attribution()
        out = await svc.reconcile(clinic_id=v.CLINIC_A, op_id=op, probe_record_id="probe-s3")
        assert out == "UNKNOWN", out
        assert recon_rows(install) == []
        assert item_rows(install, sid) == items_before
        assert v.op_row(install, op)["state"] == "UNRESOLVED"

    run(go())


def _nonmatch(appt: Any, clause: str) -> Any:
    """`appt` (the real MATCH) with exactly one r10_match clause broken (vb_booking.py:782-791)."""
    later = timedelta(minutes=5)
    return {"status": lambda: replace(appt, status="inactive"),
            "practice": lambda: replace(appt, practice_id=v.PRACTICE_B),
            "patient": lambda: replace(appt, patient_ref="P2"),
            "department_other_bound": lambda: replace(appt, department_id="D-AZ"),
            "department_unbound": lambda: replace(appt, department_id="D-XX"),
            "provider": lambda: replace(appt, provider_id="PR-2"),
            "location": lambda: replace(appt, location_id="L-2"),
            "visit_type": lambda: replace(appt, visit_type_ids=("VVT-2",)),
            "start": lambda: replace(appt, start_utc=appt.start_utc + later),
            "end": lambda: replace(appt, end_utc=appt.end_utc + later)}[clause]()


#: one id per r10_match clause (vb_booking.py:782-791); the ref clause is skipped by the driver
#: (it has no expected ref), `binding.department(...)` is implied by department equality with a
#: bound canonical department, and the tz-aware check is implied by instant equality
R10_CLAUSES: Final = ("status", "practice", "patient", "department_other_bound",
                      "department_unbound", "provider", "location", "visit_type", "start", "end")


@pytest.mark.parametrize("clause", R10_CLAUSES)
def test_vbc_s3m_sole_nonmatching_record_links_nothing(install: Any, sim: Any,
                                                       clock: v.FakeClock, clause: str) -> None:
    """S3m (F2). SCAFFOLDING at red. Exactly ONE record reaches the driver, failing one
    r10_match clause: "UNKNOWN", the reconcile gateway is never called, no row, and the VB1 op,
    item and stored response are unchanged."""
    src = ScriptedList(sim)
    control = ControlGateways(install)
    svc = controlled(install, src, clock, control=control)

    async def go() -> None:
        sid, op, reply = await _a7_staged(install, sim, svc)
        _assert_s1_state(install, sim, sid, op, reply)
        (appt,) = p1_active(sim)
        op_before, items_before = op_json(install, op), item_rows(install, sid)
        src.script = [_nonmatch(appt, clause)]
        svc.staged.release_attribution()
        out = await svc.reconcile(clinic_id=v.CLINIC_A, op_id=op, probe_record_id="probe-s3m")
        assert out == "UNKNOWN", out
        assert src.list_calls, "the scripted record never reached the driver"
        assert control.called("reconcile") == [], control.commands
        assert recon_rows(install) == []
        assert op_json(install, op) == op_before
        assert v.stored_response(install, op) == reply.body
        assert item_rows(install, sid) == items_before
        assert sim.calls["book"] == 1

    run(go())


@pytest.mark.parametrize("order", ["match_first", "match_last"])
def test_vbc_s3x_one_match_among_unrelated_links_that_one(install: Any, sim: Any,
                                                         clock: v.FakeClock, order: str) -> None:
    """S3x (F2). SCAFFOLDING at red. The raw list has TWO entries: the real match and an
    unrelated record of the same patient (another day, another ref, so it fails the start/end
    clauses). Exactly one MATCH: "LINKED", reconcile called once with the match's ref and its
    digest, one row."""
    src = ScriptedList(sim)
    control = ControlGateways(install)
    svc = controlled(install, src, clock, control=control)

    async def go() -> None:
        sid, op, reply = await _a7_staged(install, sim, svc)
        _assert_s1_state(install, sim, sid, op, reply)
        (appt,) = p1_active(sim)
        day = timedelta(days=1)
        other = replace(appt, appointment_ref=appt.appointment_ref + "-OTHER",
                        start_utc=appt.start_utc + day, end_utc=appt.end_utc + day)
        op_before, items_before = op_json(install, op), item_rows(install, sid)
        src.script = [appt, other] if order == "match_first" else [other, appt]
        svc.staged.release_attribution()
        out = await svc.reconcile(clinic_id=v.CLINIC_A, op_id=op, probe_record_id="probe-s3x")
        assert out == "LINKED", out
        assert src.list_calls and len(src.script) == 2
        sent = control.called("reconcile")
        assert [(c["appointment_ref"], c["attr_digest"]) for c in sent] == [
            (appt.appointment_ref, expected_attr_digest(appt))], sent
        rows = recon_rows(install)
        assert [(r["op_id"], r["item_id"], r["appointment_ref"]) for r in rows] == [
            (op, items_before[0]["item_id"], appt.appointment_ref)], rows
        assert_digest(rows[0]["attr_digest"], appt)
        assert rows[0]["attr_digest"] != expected_attr_digest(other)
        assert op_json(install, op) == op_before
        assert v.stored_response(install, op) == reply.body
        assert item_rows(install, sid) == items_before

    run(go())


@pytest.mark.parametrize("case", ["other_clinic", "not_unresolved", "foreign_item", "duplicate"])
def test_vbc_s3g_reconcile_gateway_refusals(install: Any, sim: Any, clock: v.FakeClock,
                                            case: str) -> None:
    """S3g. SEMANTIC at red (P0001 'VBC skeleton' instead of the pinned outcome)."""
    sid, op = run(_unresolved_plain(install, sim, clock))
    (item,) = item_rows(install, sid)
    (appt,) = p1_active(sim)
    good = _reconcile_cmd(op, item["item_id"], appt)
    if case == "duplicate":
        first = cgw(install, "reconcile", good)
        assert first == {"outcome": "success", "value": {"outcome": "LINKED"}}, first
        rows = recon_rows(install)
        again = cgw(install, "reconcile", {**good, "probe_record_id": "probe-gw-2"})
        assert again["outcome"] != "success", f"a second link for one op_id: {again}"
        assert recon_rows(install) == rows
        return
    if case == "other_clinic":
        cmd = {**good, "clinic_id": v.CLINIC_B}
    elif case == "not_unresolved":
        # F3: a COHERENT fixture - a VERIFIED op with ITS OWN item (same op, same session, same
        # clinic), produced by unchanged VB1 (late CONFLICT on a VERIFIED op is LO5:
        # `late_result_contradiction` for that op), so only the UNRESOLVED predicate can refuse
        svc = v.service(install, sim, clock)

        async def booked() -> tuple[str, str]:
            s2 = await verified(svc)
            await book(svc, s2, await offer(svc, s2, "SLOT-NY-0002"), "op-ok")
            ok = v.op_id_of(install, s2, "op-ok")
            lr = v.gw(install, "late_receive", {
                "clinic_id": v.CLINIC_A, "session_id": s2, "op_id": ok, "worker_id": "w1",
                "kind": "CONFLICT", "appointment_ref": None, "now": "2027-03-15T13:05:00Z"})
            assert lr["outcome"] == "success", lr
            await v.sweepers(install, sim, clock).sweep_late()
            return s2, ok

        s2, ok_op = run(booked())
        ok_row = v.op_row(install, ok_op)
        assert ok_row["state"] == "VERIFIED", ok_row
        (ok_item,) = item_rows(install, s2)
        assert (ok_item["reason"], ok_item["op_id"]) == ("late_result_contradiction", ok_op), \
            ok_item
        (ok_appt,) = [a for a in p1_active(sim) if a.appointment_ref == ok_row["appointment_ref"]]
        cmd = {**_reconcile_cmd(ok_op, ok_item["item_id"], ok_appt),
               "probe_record_id": good["probe_record_id"]}
    else:
        s3, _op3 = run(_unresolved_plain(install, sim, clock, "op-3", "SLOT-NY-0002"))
        (other_item,) = item_rows(install, s3)
        cmd = {**good, "item_id": other_item["item_id"]}
    out = cgw(install, "reconcile", cmd)
    assert (out.get("sqlstate"), out.get("message")) == ("P0002", "VBC_NOT_FOUND"), out
    assert recon_rows(install) == []


# --- S4: a positive read with the latch open is not altered --------------------------------------


def test_vbc_s4_open_latch_reads_are_not_altered(install: Any, sim: Any,
                                                 clock: v.FakeClock) -> None:
    """S4. SCAFFOLDING at red."""
    svc = controlled(install, sim, clock)

    async def go() -> tuple[str, Any]:
        sid = await verified(svc.vb1)
        return sid, await book(svc.vb1, sid, await offer(svc.vb1, sid))

    sid, reply = run(go())
    (appt,) = p1_active(sim)
    v.assert_op_response(reply.body, kind="OP_BOOKED", retryable=False,
                         session_after="BOOKED_VERIFIED", callback=None,
                         op_id=v.op_id_of(install, sid, "op-1"), client_op_id="op-1",
                         confirmation={"appointment_ref": appt.appointment_ref,
                                       "start_local": "2027-03-15T10:30:00-04:00",
                                       "time_zone": v.NY,
                                       "provider_display": v.PROVIDER_DISPLAY,
                                       "location_display": v.LOCATION_DISPLAY})
    assert not svc.staged.attribution_closed

    async def direct() -> None:
        from haloflow.m05.vb_contract import Window

        b = v.binding()
        win = Window(appt.start_utc, appt.end_utc)
        before = reads(sim)
        staged = (await svc.staged.get_appointment(b, appt.appointment_ref),
                  await svc.staged.list_patient_appointments(b, PATIENT, win),
                  await svc.staged.read_slot(b, "SLOT-NY-0001"))
        assert reads(sim) == {k: n + 1 for k, n in before.items()}, "reads must reach the inner"
        inner = (await sim.get_appointment(b, appt.appointment_ref),
                 await sim.list_patient_appointments(b, PATIENT, win),
                 await sim.read_slot(b, "SLOT-NY-0001"))
        assert staged == inner, (staged, inner)

    run(direct())


# --- S5 / S5b: A6b -------------------------------------------------------------------------------


async def _tool(t: Any, call: str, tc: str, name: str, args: dict[str, Any]) -> str:
    return w.only_result(await w.handle(t, w.tool_calls(call, [(tc, name, args)])), tc, name)


async def _to_book_ready(t: Any, call: str) -> None:
    await _tool(t, call, "tc-lookup", "lookup", {})
    await _tool(t, call, "tc-verify", "verify", {"dob": w.DOB_OK})
    await _tool(t, call, "tc-avail", "availability", {"visit_type": "VT-1"})


@pytest.mark.parametrize("variant", ["no_report", "delayed_report", "unknown_keeps_item"])
def test_vbc_s5_a6b_end_recorded_before_release(install: Any, sim: Any, clock: v.FakeClock,
                                                variant: str) -> None:
    """S5. SCAFFOLDING at red."""
    inner = BookSnapshot(sim, install)
    svc = controlled(install, inner, clock)
    call = w.new_call()
    inner.call_id = call

    async def go() -> None:
        t = svc.translator
        await _to_book_ready(t, call)
        if variant == "unknown_keeps_item":
            sim.arm("timeout_after_write")
            sim.arm("attribution_read_fail")
        svc.arm_a6b(call)
        task = asyncio.create_task(_tool(t, call, "tc-book", "book", {"option": 1}))
        try:
            await wait_until(lambda: bool(svc.staged.book_held) or task.done(), "the book hold")
            assert not task.done() and sim.calls["book"] == 0, "the book was not held"
            assert await w.handle(t, w.status_ended(call)) == {}
            await asyncio.wait_for(task, WAIT_S)
        finally:
            if not task.done():
                task.cancel()
        assert svc.a6b_result == "END_RECORDED", svc.a6b_result
        (snap,) = inner.at_book
        assert snap["binding"] is not None and (
            snap["binding"]["state"], snap["binding"]["end_kind"],
            snap["binding"]["end_result_kind"]) == ("ENDED", "disconnect", "END_RECORDED"), snap
        assert (snap["session"]["status"], snap["session"]["end_requested"]) == (
            "BOOKING", "disconnect"), snap["session"]
        sid = sid_of(install, call)
        (op,) = v.ops_of(install, sid)
        assert sim.calls["book"] == 1 and len(p1_active(sim)) == 1, p1_active(sim)
        if variant == "unknown_keeps_item":
            assert op["state"] == "UNRESOLVED", op
            v.assert_session(install, sid, status="PENDING_STAFF")
            assert [(i["reason"], i["op_id"]) for i in item_rows(install, sid)] == [
                (CAUSE, op["op_id"])]
            return
        assert op["state"] == "VERIFIED", op
        v.assert_session(install, sid, status="BOOKED_VERIFIED")
        assert v.session_row(install, sid)["end_requested"] == "disconnect"
        if variant == "delayed_report":
            session_before = v.session_row(install, sid)
            assert await w.handle(t, w.end_report(call, "customer-ended-call")) == {}
            row = binding_row(install, call)
            assert row is not None and row["report_kind"] is not None, row
            assert (row["state"], row["end_result_kind"]) == ("ENDED", "END_RECORDED"), row
            assert v.session_row(install, sid) == session_before
            assert sim.calls["book"] == 1 and len(p1_active(sim)) == 1

    run(go())


def test_vbc_s5b_a6b_deadline_is_inconclusive_and_booking_completes(
        install: Any, sim: Any, clock: v.FakeClock) -> None:
    """S5b. SCAFFOLDING at red."""
    inner = BookSnapshot(sim, install)
    svc = controlled(install, inner, clock)
    call = w.new_call()
    inner.call_id = call

    async def go() -> None:
        t = svc.translator
        await _to_book_ready(t, call)
        svc.arm_a6b(call)
        task = asyncio.create_task(_tool(t, call, "tc-book", "book", {"option": 1}))
        try:
            await wait_until(lambda: bool(svc.staged.book_held) or task.done(), "the book hold")
            await asyncio.sleep(0.5)   # wall time passes; the injected clock does not
            assert svc.staged.book_held and not task.done() and sim.calls["book"] == 0
            clock.advance(seconds=11)
            await asyncio.wait_for(task, WAIT_S)
        finally:
            if not task.done():
                task.cancel()
        assert svc.a6b_result == "INCONCLUSIVE", svc.a6b_result
        (snap,) = inner.at_book
        assert snap["binding"] is not None and snap["binding"]["state"] == "BOUND", snap
        sid = sid_of(install, call)
        (op,) = v.ops_of(install, sid)
        assert op["state"] == "VERIFIED", op
        v.assert_session(install, sid, status="BOOKED_VERIFIED")
        assert sim.calls["book"] == 1 and len(p1_active(sim)) == 1

    run(go())


@pytest.mark.parametrize("variant", ["other_result_kind", "other_call"])
def test_vbc_s5c_a6b_latch_ignores_an_end_that_is_not_this_calls_end_recorded(
        install: Any, sim: Any, clock: v.FakeClock, variant: str) -> None:
    """v1r28 (green fault campaign M38c, M38d). The A6b latch releases as END_RECORDED only for
    a committed end_done result of THE ARMED call that is ENDED with END_RECORDED. A committed
    result of the armed call that is ENDED with another end_result_kind (SESSION_ENDED), or an
    ENDED / END_RECORDED result of ANOTHER call, reported through the observer hook
    (`note_end_done`), leaves the book held: no inner book, and only the injected-clock deadline
    releases it, as INCONCLUSIVE."""
    inner = BookSnapshot(sim, install)
    svc = controlled(install, inner, clock)
    call = w.new_call()
    inner.call_id = call
    other = w.new_call()
    result = ({"call_id": call, "state": "ENDED", "end_result_kind": "SESSION_ENDED"}
              if variant == "other_result_kind"
              else {"call_id": other, "state": "ENDED", "end_result_kind": "END_RECORDED"})

    async def go() -> None:
        t = svc.translator
        await _to_book_ready(t, call)
        svc.arm_a6b(call)
        task = asyncio.create_task(_tool(t, call, "tc-book", "book", {"option": 1}))
        try:
            await wait_until(lambda: bool(svc.staged.book_held) or task.done(), "the book hold")
            svc.note_end_done(result)
            await asyncio.sleep(0.5)   # wall time passes; the injected clock does not
            assert svc.staged.book_held and not task.done() and sim.calls["book"] == 0, (
                f"{variant}: the latch released on {result}")
            assert svc.a6b_result is None, svc.a6b_result
            clock.advance(seconds=11)
            await asyncio.wait_for(task, WAIT_S)
        finally:
            if not task.done():
                task.cancel()
        assert svc.a6b_result == "INCONCLUSIVE", svc.a6b_result
        (snap,) = inner.at_book
        assert snap["binding"] is not None and snap["binding"]["state"] == "BOUND", snap
        sid = sid_of(install, call)
        (op,) = v.ops_of(install, sid)
        assert op["state"] == "VERIFIED", op
        assert sim.calls["book"] == 1 and len(p1_active(sim)) == 1

    run(go())


# --- S6: builder isolation and controlled-test authority ------------------------------------------


NORMAL_PARAMS: Final = ("vb1_gateways", "vbc_gateways", "adapter", "settings", "display_map",
                        "clock", "worker_id")
NORMAL_MODULES: Final = ("haloflow.m05.vbc_contract", "haloflow.m05.vbc_vapi",
                         "haloflow.m05.vbc_listener", "haloflow.m05.vbc_units",
                         "haloflow.m05.vbc_serve", "haloflow.m05.vbc_service")


def test_vbc_s6a_build_service_signature_has_no_staging() -> None:
    """S6a. PASSES at red by design (the signatures are pinned in vbc_service and
    vbc_controlled; the normal builder lives in vbc_service, never in vbc_controlled)."""
    from haloflow.m05 import vbc_controlled as c
    from haloflow.m05 import vbc_service as s

    assert not hasattr(c, "build_service")
    params = inspect.signature(s.build_service).parameters
    assert tuple(params) == NORMAL_PARAMS, tuple(params)
    assert all(p.kind is inspect.Parameter.KEYWORD_ONLY for p in params.values()), params
    for name in params:
        assert not any(bad in name for bad in ("stag", "control", "hold", "latch", "environ")), \
            name
    assert "StagedAdapter" not in inspect.getsource(s.build_service).split('"""')[-1]
    controlled_params = inspect.signature(c.build_controlled_test_service).parameters
    assert {"inner", "environ", "control_gateways"} <= set(controlled_params), controlled_params
    assert "adapter" not in controlled_params


def _child_modules(imports: tuple[str, ...]) -> list[str]:
    code = ("import importlib, json, sys\n"
            f"for m in {list(imports)!r}:\n"
            "    importlib.import_module(m)\n"
            "print(json.dumps(sorted(k for k in sys.modules if k.startswith('haloflow.m05.vbc'))))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         timeout=120, check=False)
    assert out.returncode == 0, out.stderr[-2000:]
    loaded = json.loads(out.stdout.strip().splitlines()[-1])
    assert isinstance(loaded, list)
    return [str(m) for m in loaded]


def test_vbc_s6b_normal_path_never_imports_vbc_controlled() -> None:
    """S6b. PASSES at red (no normal-path module imports vbc_controlled)."""
    loaded = _child_modules(NORMAL_MODULES)
    assert set(NORMAL_MODULES) <= set(loaded), loaded
    assert "haloflow.m05.vbc_controlled" not in loaded, loaded
    # control: the probe does see the module when it is imported
    assert "haloflow.m05.vbc_controlled" in _child_modules(("haloflow.m05.vbc_controlled",))


@pytest.mark.parametrize("environ", [{}, {"VBC_CONTROLLED_TEST": "0"},
                                     {"VBC_CONTROLLED_TEST": "true"}])
def test_vbc_s6c_controlled_builder_refuses_without_switch(install: Any, sim: Any,
                                                           clock: v.FakeClock,
                                                           environ: dict[str, str]) -> None:
    """S6c. SCAFFOLDING at red (NotImplementedError instead of the refusal)."""
    from haloflow.m05.vbc_controlled import build_controlled_test_service

    try:
        build_controlled_test_service(
            vb1_gateways=w.FaultGateways(install), vbc_gateways=w.VbcGateways(install),
            control_gateways=ControlGateways(install), inner=sim, settings=w.settings(),
            display_map=w.DISPLAY_MAP, clock=clock, worker_id="w1", environ=environ)
    except NotImplementedError as error:
        pytest.fail(f"SCAFFOLDING at red: build_controlled_test_service raised"
                    f" NotImplementedError({error})")
    except Exception as error:  # noqa: BLE001 - the refusal type is not pinned, its text is
        assert "VBC_CONTROLLED_TEST" in str(error), error
    else:
        pytest.fail(f"the controlled builder built a service with environ {environ!r}")
    sim_calls = dict(sim.calls)
    assert sim_calls == {}, sim_calls


def test_vbc_s6c_controlled_builder_with_switch_wraps_inner(install: Any, sim: Any,
                                                            clock: v.FakeClock) -> None:
    """S6c control. SCAFFOLDING at red."""
    from haloflow.m05.vbc_controlled import StagedAdapter

    svc = controlled(install, sim, clock, environ=ENV_ON)
    assert isinstance(svc.staged, StagedAdapter) and svc.staged.inner is sim
    assert svc.vb1.adapter is svc.staged


def test_vbc_s6d_build_service_uses_the_adapter_unwrapped(install: Any, sim: Any,
                                                         clock: v.FakeClock) -> None:
    """S6d. SCAFFOLDING at red."""
    from haloflow.m05.vbc_controlled import StagedAdapter
    from haloflow.m05.vbc_service import build_service

    try:
        svc = build_service(vb1_gateways=w.FaultGateways(install),
                            vbc_gateways=w.VbcGateways(install), adapter=sim,
                            settings=w.settings(), display_map=w.DISPLAY_MAP, clock=clock,
                            worker_id="w1")
    except NotImplementedError as error:
        pytest.fail(f"SCAFFOLDING at red: build_service raised NotImplementedError({error})")
    assert svc.vb1.adapter is sim and not isinstance(svc.vb1.adapter, StagedAdapter)
    assert not hasattr(svc, "staged")


def _can_execute(inst: Any, role: str, fn: str) -> bool:
    rows = v.q(inst, "SELECT pg_catalog.has_function_privilege(%s, p.oid, 'EXECUTE')"
               " FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n"
               " ON n.oid = p.pronamespace WHERE n.nspname = %s AND p.proname = %s",
               (role, inst.schema, fn))
    assert len(rows) == 1, f"{fn}: {rows}"
    return bool(rows[0][0])


def test_vbc_s6e_reconcile_executable_only_by_the_controlled_role(install: Any) -> None:
    """S6e. SEMANTIC at red: fails naming the recorded correction (no controlled-test role; both
    functions are granted to haloflow_runtime)."""
    assert _can_execute(install, RUNTIME, "m05_vbc_claim"), "control: claim is a runtime gateway"
    problems: list[str] = []
    role_exists = _control_role(install) == CONTROLLED_ROLE
    if not role_exists:
        problems.append(f"role {CONTROLLED_ROLE} does not exist")
    for fn in ("m05_vbc_reconcile", "m05_vbc_read_canonical"):
        if _can_execute(install, RUNTIME, fn):
            problems.append(f"{fn} is executable by {RUNTIME}")
        if role_exists and not _can_execute(install, CONTROLLED_ROLE, fn):
            problems.append(f"{fn} is not executable by {CONTROLLED_ROLE}")
    assert not problems, "; ".join(problems) + ". " + CORRECTION
