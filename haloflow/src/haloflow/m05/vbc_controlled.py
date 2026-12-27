"""Connected booking P1a (vbc): controlled-test staging for A6b and A7 (design C4s).
SYNTHETIC / TEST ONLY.

The signatures are the P1a interface contract (pinned by `tests/m05/test_vbc_staging_postgres.py`,
S1-S6).

- `StagedAdapter(inner)` wraps any `SchedulingAdapter`. Only `build_controlled_test_service`
  constructs one, and that builder refuses unless `VBC_CONTROLLED_TEST=1` in `environ`.
- The normal builder `build_service` lives in `vbc_service` (never imports this module); it has
  no staging parameter (no `**kwargs`) and no code path that reaches `StagedAdapter` (S6).
- The controlled-test service's `control_gateways` is the vbc gateway port of the controlled-test
  role: the only port that calls `m05_vbc_read_canonical` and `m05_vbc_reconcile`.

The reconcile driver `service.reconcile(*, clinic_id, op_id, probe_record_id)` (C4s steps 2-5):
read_canonical through `control_gateways`; an independent inner `list_patient_appointments` in
the op's window; VB1's `r10_match` (vb_booking.py) applied to EVERY returned record against the
stored canonical; `m05_vbc_reconcile` only when EXACTLY ONE record is a MATCH (whatever the raw
list length; non-matching records are ignored, never counted) -> "LINKED"; zero or several MATCHes
-> "UNKNOWN" with no reconcile call.

`attr_digest` (the reconcile command's evidence digest): the lowercase hex SHA-256 of the UTF-8
bytes of `json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)`, where `obj`
is the dict of the MATCHED record's attributes that r10_match checked, keys `ATTR_DIGEST_KEYS`:
appointment_ref, status, practice_id, patient_ref, provider_id, department_id, location_id,
vendor_visit_type_id (the binding's vendor id for the op's internal visit type, the one found in
the record's visit_type_ids), start_utc and end_utc (each "%Y-%m-%dT%H:%M:%SZ" in UTC); every
value is a string.

Green-prep details (where the design is silent):
- The ClinicBinding the driver passes to the inner adapter and to `r10_match` is the one
  `m05_vbc_read_canonical` returns under `binding` (VB1's own LOOKUP `binding` shape, read in the
  same clinic scope as the op). A read_canonical answer that is not an UNRESOLVED op with its
  staff item, an unparsable canonical, or an unknown / failed inner list is "UNKNOWN" with no
  reconcile call. A reconcile refusal from the gateway propagates (it is not "UNKNOWN").
- vbc G-OPS CP-O: a read_canonical refused P0002 `VBC_NOT_FOUND` (no such op in this clinic) is
  "UNKNOWN" with no reconcile call; any other read error propagates. `between_ops` (optional) is
  awaited right after read_canonical returned, before the inner list (the control host's
  `reconcile.between_ops` pause).
- A7: when the inner `book` raises, the staged `book` still discards it, closes the attribution
  latch and returns `BookRaw(TIMEOUT)` (`book_error` records it: the attempt is inconclusive,
  C4s).
- A6b: the book latch is keyed to the COMMITTED end: the controlled service observes its own
  Translator's `m05_vbc_end_done` call for the armed call and releases only when that committed
  call returned the binding ENDED with `end_result_kind = END_RECORDED`. The deadline runs on the
  injected `clock` from the moment the hold began; the latch polls in wall time
  (`_POLL_S`).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from typing import Any, Final

from haloflow.m05.vb_booking import Clock, GatewayPort, R10Match, VoiceBookingService, r10_match
from haloflow.m05.vb_contract import (
    Appointment,
    BookRaw,
    BookRawKind,
    Candidate,
    Capabilities,
    ClinicBinding,
    DepartmentBinding,
    HoldRaw,
    NotFound,
    PatientCriteria,
    SchedulingAdapter,
    Slot,
    SlotState,
    SlotStateKind,
    Unknown,
    VisitBinding,
    Window,
)
from haloflow.m05.vbc_service import VbcService
from haloflow.m05.vbc_vapi import Translator

#: the environment switch the controlled builder requires (exactly "1")
CONTROLLED_ENV: Final = "VBC_CONTROLLED_TEST"
#: A6b: the book latch releases anyway this many seconds (injected clock) after it closed
A6B_DEADLINE_S: Final = 10.0
#: the keys of the attr_digest object (module docstring), in sorted (serialisation) order
ATTR_DIGEST_KEYS: Final = ("appointment_ref", "department_id", "end_utc", "location_id",
                           "patient_ref", "practice_id", "provider_id", "start_utc", "status",
                           "vendor_visit_type_id")
#: the wall-time poll of a held latch (pacing only; no deadline is decided by the wall clock)
_POLL_S: Final = 0.01
_STAGED: Final = "staged"
#: G-WIRE CP-R (plan v1r3 5 "Controlled identity"): the controlled role, the two statements it
#: may run (no catalogue key), the backend suffix (`<app>/v<L>/ctl`) and the per-op budget
CONTROLLED_ROLE: Final = "haloflow_vbc_controlled"
CONTROLLED_STATEMENTS: Final = ("m05_vbc_read_canonical", "m05_vbc_reconcile")
CTL_SUFFIX: Final = "ctl"
CTL_OP_S: Final = 5.0
_Z: Final = "%Y-%m-%dT%H:%M:%SZ"


class StagedAdapter:
    """Wraps any `SchedulingAdapter`, with the `attribution_hold` (A7) and `book_hold` (A6b)
    latches. Every method not staged forwards to `inner` unchanged."""

    def __init__(self, inner: SchedulingAdapter) -> None:
        self.inner = inner
        self._a7_armed = False
        self._attribution_closed = False
        self._book_gate: Callable[[], Awaitable[None]] | None = None
        self._book_held = False
        #: the exception of an A7-staged inner `book` that raised (no response: inconclusive)
        self.book_error: BaseException | None = None

    # --- controls --------------------------------------------------------------------------------

    def arm_a7(self) -> None:
        """The next `book` forwards, discards the response, returns `BookRaw(TIMEOUT)` and closes
        the attribution latch."""
        self._a7_armed = True

    @property
    def a7_armed(self) -> bool:
        """True while `arm_a7` waits for the next `book` (vbc G-OPS CP-O status latch)."""
        return self._a7_armed

    @property
    def attribution_closed(self) -> bool:
        return self._attribution_closed

    def release_attribution(self) -> None:
        self._attribution_closed = False

    def hold_next_book(self, gate: Callable[[], Awaitable[None]]) -> None:
        """A6b: the next `book` awaits `gate()` BEFORE it reaches the inner adapter."""
        self._book_gate = gate

    @property
    def book_held(self) -> bool:
        """True while an A6b hold is in force."""
        return self._book_held

    @property
    def book_pending(self) -> bool:
        """True while an A6b hold is armed and the next `book` has not consumed it (CP-O)."""
        return self._book_gate is not None

    # --- the staged methods ----------------------------------------------------------------------

    async def book(self, b: ClinicBinding, slot_ref: str, patient_ref: str, visit: VisitBinding,
                   op_ref: str) -> BookRaw:
        gate, self._book_gate = self._book_gate, None
        if gate is not None:
            self._book_held = True
            try:
                await gate()
            finally:
                self._book_held = False
        if not self._a7_armed:
            return await self.inner.book(b, slot_ref, patient_ref, visit, op_ref)
        self._a7_armed = False
        try:
            await self.inner.book(b, slot_ref, patient_ref, visit, op_ref)  # response discarded
        except Exception as error:  # noqa: BLE001 - no response: inconclusive, still staged
            self.book_error = error
        self._attribution_closed = True
        return BookRaw(BookRawKind.TIMEOUT)

    async def get_appointment(self, b: ClinicBinding,
                              appointment_ref: str) -> Appointment | NotFound | Unknown:
        if self._attribution_closed:
            return Unknown(_STAGED)
        return await self.inner.get_appointment(b, appointment_ref)

    async def list_patient_appointments(self, b: ClinicBinding, patient_ref: str,
                                        window: Window) -> list[Appointment] | Unknown:
        if self._attribution_closed:
            return Unknown(_STAGED)
        return await self.inner.list_patient_appointments(b, patient_ref, window)

    async def read_slot(self, b: ClinicBinding, slot_ref: str) -> SlotState:
        if self._attribution_closed:
            return SlotState(SlotStateKind.UNKNOWN)
        return await self.inner.read_slot(b, slot_ref)

    # --- forwarded unchanged ---------------------------------------------------------------------

    def capabilities(self) -> Capabilities:
        return self.inner.capabilities()

    async def search_patients(self, b: ClinicBinding,
                              criteria: PatientCriteria) -> list[Candidate] | Unknown:
        return await self.inner.search_patients(b, criteria)

    async def search_open_slots(self, b: ClinicBinding, visit: VisitBinding,
                                window: Window) -> list[Slot] | Unknown:
        return await self.inner.search_open_slots(b, visit, window)

    async def hold(self, b: ClinicBinding, slot_ref: str) -> HoldRaw:
        return await self.inner.hold(b, slot_ref)

    async def release(self, b: ClinicBinding, slot_ref: str) -> HoldRaw:
        return await self.inner.release(b, slot_ref)


def _utc_z(t: datetime) -> str:
    return t.astimezone(UTC).strftime(_Z)


def attr_digest(record: Appointment, vendor_visit_type_id: str) -> str:
    """The evidence digest of the matched record (module docstring)."""
    obj = {"appointment_ref": record.appointment_ref, "status": record.status,
           "practice_id": record.practice_id, "patient_ref": record.patient_ref,
           "provider_id": record.provider_id, "department_id": record.department_id,
           "location_id": record.location_id, "vendor_visit_type_id": vendor_visit_type_id,
           "start_utc": _utc_z(record.start_utc), "end_utc": _utc_z(record.end_utc)}
    assert tuple(sorted(obj)) == ATTR_DIGEST_KEYS
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _binding_of(clinic_id: str, raw: object) -> ClinicBinding | None:
    """The ClinicBinding of read_canonical's `binding` (VB1's LOOKUP shape), else None."""
    if not isinstance(raw, dict):
        return None
    practice, depts, visits = raw.get("practice_id"), raw.get("departments"), \
        raw.get("visit_types")
    if not (isinstance(practice, str) and isinstance(depts, dict) and isinstance(visits, dict)):
        return None
    return ClinicBinding(
        clinic_id, practice,
        tuple(DepartmentBinding(str(d), str(tz)) for d, tz in sorted(depts.items())),
        tuple(VisitBinding(str(vt), str(vv)) for vt, vv in sorted(visits.items())))


def _canonical_of(text: object) -> tuple[str, ...] | None:
    """The 13-element B1 canonical tuple of the stored text, else None."""
    if not isinstance(text, str):
        return None
    try:
        elements = json.loads(text)
    except ValueError:
        return None
    if not (isinstance(elements, list) and len(elements) == 13
            and all(isinstance(e, str) for e in elements)):
        return None
    return tuple(elements)


class _EndObserver:
    """The Translator's vbc gateway port, unchanged, that reports each COMMITTED
    `m05_vbc_end_done` result (the call returned) to `on_end_done`."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.on_end_done: Callable[[dict[str, Any]], None] | None = None

    async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = await self.inner.call(gateway, command)
        if gateway == "m05_vbc_end_done" and isinstance(out, dict) \
                and self.on_end_done is not None:
            self.on_end_done(out)
        return out


class ControlledTestService(VbcService):
    """The controlled-test service: `.vb1` over `.staged`, `.translator`, the A6b latch
    (`arm_a6b`, `a6b_result`) and the A7 reconcile driver (`reconcile`)."""

    def __init__(self, vb1: VoiceBookingService, translator: Translator, staged: StagedAdapter,
                 control_gateways: Any, clock: Clock) -> None:
        super().__init__(vb1, translator)
        self.staged = staged
        self.control_gateways = control_gateways
        self.clock = clock
        self.a6b_result: str | None = None
        self._a6b_call: str | None = None
        self._a6b_ended = False

    # --- A6b -------------------------------------------------------------------------------------

    def note_end_done(self, out: dict[str, Any]) -> None:
        """A committed `m05_vbc_end_done` result of this service's Translator (A6b latch)."""
        if (self._a6b_call is not None and out.get("call_id") == self._a6b_call
                and out.get("state") == "ENDED" and out.get("end_result_kind") == "END_RECORDED"):
            self._a6b_ended = True

    def arm_a6b(self, call_id: str, *, deadline_s: float = A6B_DEADLINE_S) -> None:
        """Hold the next inner `book` until the call's binding is committed ENDED with
        END_RECORDED ("END_RECORDED"), or until `deadline_s` on the injected clock after the
        hold began ("INCONCLUSIVE")."""
        self._a6b_call, self._a6b_ended, self.a6b_result = call_id, False, None

        async def gate() -> None:
            closed_at = self.clock()
            while True:
                if self._a6b_ended:
                    self.a6b_result = "END_RECORDED"
                    return
                if (self.clock() - closed_at).total_seconds() >= deadline_s:
                    self.a6b_result = "INCONCLUSIVE"
                    return
                await asyncio.sleep(_POLL_S)

        self.staged.hold_next_book(gate)

    # --- A7 reconcile driver (C4s steps 2-5) -----------------------------------------------------

    def _now(self) -> str:
        return self.clock().astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

    async def reconcile(self, *, clinic_id: str, op_id: str, probe_record_id: str,
                        between_ops: Callable[[], Awaitable[None]] | None = None) -> str:
        from haloflow.synthetic.vb_runtime import GatewayError

        try:
            read = await self.control_gateways.call("m05_vbc_read_canonical", {
                "clinic_id": clinic_id, "op_id": op_id, "now": self._now()})
        except GatewayError as error:
            if (error.sqlstate, error.message) == ("P0002", "VBC_NOT_FOUND"):
                return "UNKNOWN"          # no such op of this clinic: no evidence (CP-O)
            raise
        if between_ops is not None:
            await between_ops()
        canon = _canonical_of(read.get("canonical"))
        binding = _binding_of(clinic_id, read.get("binding"))
        item_id = read.get("item_id")
        if (read.get("state") != "UNRESOLVED" or not isinstance(item_id, str) or canon is None
                or binding is None):
            return "UNKNOWN"
        visit = binding.visit(canon[6])
        if visit is None:
            return "UNKNOWN"
        try:
            window = Window(datetime.strptime(canon[11], _Z).replace(tzinfo=UTC),
                            datetime.strptime(canon[12], _Z).replace(tzinfo=UTC))
        except ValueError:
            return "UNKNOWN"
        read_at = self._now()
        try:
            found = await self.staged.inner.list_patient_appointments(binding, canon[5], window)
        except Exception:  # noqa: BLE001 - a failed independent read is no evidence
            return "UNKNOWN"
        if isinstance(found, Unknown):
            return "UNKNOWN"
        matches = [r for r in found
                   if r10_match(r, binding=binding, canonical=canon, appointment_ref=None)
                   is R10Match.MATCH]
        if len(matches) != 1:
            return "UNKNOWN"
        (match,) = matches
        out = await self.control_gateways.call("m05_vbc_reconcile", {
            "clinic_id": clinic_id, "op_id": op_id, "item_id": item_id,
            "appointment_ref": match.appointment_ref,
            "attr_digest": attr_digest(match, visit.vendor_visit_type_id),
            "read_at": read_at, "probe_record_id": probe_record_id, "now": self._now()})
        return "LINKED" if out.get("outcome") == "LINKED" else "UNKNOWN"


class ControlledGateways:
    """vbc G-WIRE CP-R red skeleton (plan v1r3 5, "Controlled identity"). Each call is one `/ctl`
    op (`voice.ops`): a fresh login as the install's migrator, BEGIN, the guard,
    `SET LOCAL ROLE haloflow_vbc_controlled`, `set_config('app.tenant_id')`, a check that
    `current_user` is the controlled role (appended to `roles`), the ONE fixed statement
    (`m05_vbc_read_canonical` or `m05_vbc_reconcile` only), COMMIT, close. Never pooled, never a
    fallback; any failure closes the connection. A database error is
    `vb_runtime.GatewayError(sqlstate, message)` (a body refusal keeps its SQLSTATE and primary
    message, e.g. P0001 VBC_COMMAND_MALFORMED); `roles` records the live `current_user` read
    inside the transaction, never a constant."""

    def __init__(self, voice: Any, *, endpoint: Any, schema: str, tenant_id: str,
                 expected: str, login: Mapping[str, str], budget: float = CTL_OP_S) -> None:
        import dataclasses

        self.roles: list[str] = []
        self._voice = voice
        self._schema = schema
        self._tenant_id = tenant_id
        self._expected = expected
        self._budget = budget
        # the install's migrator login (member of the controlled role with SET, no INHERIT)
        self._endpoint = dataclasses.replace(endpoint, user=login["role"],
                                             password=login["password"])

    async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]:
        if gateway not in CONTROLLED_STATEMENTS:
            raise KeyError(gateway)
        import psycopg
        from psycopg import sql
        from psycopg.types.json import Jsonb

        from haloflow.synthetic.guard import guard_async
        from haloflow.synthetic.vb_admin import Op, admin_op_connect
        from haloflow.synthetic.vb_runtime import GatewayError

        async def body(op: Op) -> Any:
            conn = await admin_op_connect(self._endpoint, self._budget, read_only=False,
                                          application_name=self._voice.name(CTL_SUFFIX))
            try:
                if op.abandoned:
                    return None
                await conn.set_autocommit(False)
                await guard_async(conn, self._expected, shared=True)
                await conn.execute(sql.SQL("SET LOCAL ROLE {}").format(
                    sql.Identifier(CONTROLLED_ROLE)))
                await conn.execute("SELECT pg_catalog.set_config('app.tenant_id', %s, true)",
                                   (self._tenant_id,))
                cur = await conn.execute("SELECT current_user")
                row = await cur.fetchone()
                # the live observation of this transaction, recorded before the statement runs
                self.roles.append(str(row[0]) if row is not None else "")
                if row is None or row[0] != CONTROLLED_ROLE:
                    raise PermissionError("controlled role not in effect")
                cur = await conn.execute(sql.SQL("SELECT {}.{}(%s)").format(
                    sql.Identifier(self._schema), sql.Identifier(gateway)), (Jsonb(command),))
                out = await cur.fetchone()
                await conn.commit()
                return None if out is None else out[0]
            finally:
                await conn.close()

        try:
            value = await self._voice.ops.run(CTL_SUFFIX, body, self._budget)
        except psycopg.Error as error:
            raise GatewayError(error.sqlstate, error.diag.message_primary) from None
        return value if isinstance(value, dict) else {"value": value}


def build_controlled_test_service(*, vb1_gateways: GatewayPort, vbc_gateways: Any,
                                  control_gateways: Any, inner: SchedulingAdapter,
                                  settings: Any, display_map: dict[str, Any], clock: Clock,
                                  worker_id: str, environ: Mapping[str, str] | None = None,
                                  pause: Any = None) -> ControlledTestService:
    """The controlled-test service (`vbc_serve --controlled-test`): a `StagedAdapter` over
    `inner`, the unchanged VB1 `VoiceBookingService` over it, and a `Translator`. Refuses unless
    `environ` (default `os.environ`) has `VBC_CONTROLLED_TEST=1`."""
    env = os.environ if environ is None else environ
    if env.get(CONTROLLED_ENV) != "1":
        raise PermissionError(f"the controlled-test service requires {CONTROLLED_ENV}=1")
    staged = StagedAdapter(inner)
    vb1 = VoiceBookingService(vb1_gateways, staged, worker_id=worker_id, clock=clock)
    observed = _EndObserver(vbc_gateways)
    translator = Translator(observed, vb1, settings=settings, display_map=display_map,
                            clock=clock, pause=pause)
    service = ControlledTestService(vb1, translator, staged, control_gateways, clock)
    observed.on_end_done = service.note_end_done
    return service


def compose_controlled(voice: Any, staged: StagedAdapter, *, vbc_gateways: Any,
                       control_gateways: Any, settings: Any, display_map: dict[str, Any],
                       environ: Mapping[str, str] | None = None,
                       pause: Any = None) -> ControlledTestService:
    """vbc G-WIRE CP-R (plan v1r3 5): the controlled-test service over the EXISTING voice
    composition (`voice.service` already runs over `staged`, the extension's `wrap_adapter`).
    Refuses unless `environ` (default `os.environ`) has `VBC_CONTROLLED_TEST=1`.
    `build_controlled_test_service` is unchanged (S6)."""
    env = os.environ if environ is None else environ
    if env.get(CONTROLLED_ENV) != "1":
        raise PermissionError(f"the controlled-test service requires {CONTROLLED_ENV}=1")
    observed = _EndObserver(vbc_gateways)
    translator = Translator(observed, voice.service, settings=settings, display_map=display_map,
                            clock=voice.clock, pause=pause)
    service = ControlledTestService(voice.service, translator, staged, control_gateways,
                                    voice.clock)
    observed.on_end_done = service.note_end_done
    return service


__all__ = ["A6B_DEADLINE_S", "ATTR_DIGEST_KEYS", "CONTROLLED_ENV", "CONTROLLED_ROLE",
           "CONTROLLED_STATEMENTS", "CTL_OP_S", "CTL_SUFFIX", "ControlledGateways",
           "ControlledTestService", "StagedAdapter", "attr_digest",
           "build_controlled_test_service", "compose_controlled"]
