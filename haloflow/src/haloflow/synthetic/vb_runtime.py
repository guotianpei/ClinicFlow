"""The voice runtime of the synthetic simulator (VB1 CP7b, design v1r4 2-4). SYNTHETIC ONLY.

- `EffectiveClock` (2.3): one monotone activation clock per lifespan, `max(base(), last)`,
  starting at the rotation floor; every command, lease, slot and credential time uses it.
- `VoiceStop` (3.3): the voice producer's stop, joining the SAME task objects across attempts.
- `run_loop` (3.2): the recover / abandon / handoff / late loops on one stop event.
- `CatalogGateways` (D5): the VB1 `GatewayPort` over the composed catalogue, one guarded,
  tenant-scoped runtime transaction per gateway call on the runtime pool.
- `TaintSet` / `TaintedAdapter` (4.3): the restart taint over the per-lifespan simulator.
- `VbRuntime`: the lifecycle's voice state (`lifecycle.voice`), registered before anything is
  acquired (3.1), so a partial start is always cleaned up by the normal drain. Its start runs
  the 3.1 acquisition points in order (kv, credential, rotate, taint, taint_read, adapter,
  service, ingress, the four loops), each followed by `b3.start.voice.<point>`.

The plaintext token lives only on the VbRuntime (never in a repr, a log, a response, the state
file or an exception). `BOOK_PAUSE` and `GATEWAY_COMMIT_PAUSE` are test-only seams (None in
every non-test process).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import re
import secrets
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from haloflow.m05.vb_contract import (
    Appointment,
    BookRaw,
    BookRawKind,
    ClinicBinding,
    NotFound,
    Slot,
    SlotState,
    SlotStateKind,
    Unknown,
    VisitBinding,
    Window,
)
from haloflow.synthetic import vb_fixtures
from haloflow.synthetic.errors import SyntheticRefused
from haloflow.synthetic.vb_admin import (
    ADMIN_OP_S,
    FENCE_S,
    TAINT_READ_S,
    AdminDeadline,
    Op,
    OpSupervisor,
    RetainedConn,
    acquire,
    admin_op_connect,
    body_hold,
    check_driver,
    tail_hold,
)

#: the K_V advisory-lock class (objid = the target database oid, objsubid 2): one voice
#: lifespan per installed database.
K_V_CLASS: Final = 0x5642_3156                     # "VB1V"
LOOP_CADENCE_S: Final = {"recover": 2.0, "handoff": 5.0, "late": 5.0, "abandon": 10.0}
LOOPS: Final = ("recover", "abandon", "handoff", "late")
ONE_US: Final = timedelta(microseconds=1)
CLOCK_BEHIND_S: Final = 5.0
LEASE_LOST: Final = "RUNTIME_LEASE_LOST"
SYN_VOICE_WORKLOAD: Final = "00000000-0000-4000-8000-00000005b0c1"
PURPOSE: Final = "operations"
RESTARTED: Final = "simulator_restarted"
TAINT_UNAVAILABLE: Final = "taint_unavailable"
#: canonical elements (vb_booking.canonical_bytes): 5 patient, 7 provider, 8 department,
#: 10 slot_ref, 11 start, 12 end
_C_PATIENT, _C_PROVIDER, _C_DEPT, _C_SLOT, _C_START, _C_END = 5, 7, 8, 10, 11, 12
_GENERIC_REF: Final = re.compile(r"^APPT-(?P<clinic>.+)-(?P<tag>[0-9a-f]{12})-[0-9]{4,}$")

# Test-only seams (None in production; never assigned by any src module).
BOOK_PAUSE: Callable[[str], Awaitable[None]] | None = None
GATEWAY_COMMIT_PAUSE: Callable[[str], Awaitable[None]] | None = None


async def book_pause(point: str) -> None:
    hook = BOOK_PAUSE
    if hook is not None:
        await hook(point)


async def gateway_commit_pause(name: str) -> None:
    hook = GATEWAY_COMMIT_PAUSE
    if hook is not None:
        await hook(name)


def lifespan_id() -> str:
    return uuid.uuid4().hex[:12]


def _utc_now() -> datetime:
    return datetime.now(UTC)


class EffectiveClock:
    """`max(base(), last)`, never below the floor and never moving backwards (2.3)."""

    def __init__(self, base: Callable[[], datetime], floor: datetime) -> None:
        self._base = base
        self._last = floor

    def __call__(self) -> datetime:
        now = self._base()
        if now > self._last:
            self._last = now
        return self._last

    def bump(self, at_least: datetime) -> datetime:
        self()
        if at_least > self._last:
            self._last = at_least
        return self._last

    def __repr__(self) -> str:
        return "EffectiveClock()"


class VoiceStopIncomplete(Exception):
    """A voice loop task did not end within the producer budget (closed, no detail)."""


class VoiceStop:
    """The voice producer's stop (3.3). Each attempt always sets `stop`; with no task created it
    returns at once. Otherwise: grace `0.5 B` (first attempt only), cancel the remaining, join
    `0.4 B`, raise `VoiceStopIncomplete` if any task is left. A cancelled attempt cancels its
    children and re-raises; the retry skips the grace and joins the SAME tasks."""

    def __init__(self, stop: asyncio.Event, tasks: Callable[[], Sequence[asyncio.Task[Any]]],
                 budget: float) -> None:
        self._stop = stop
        self._tasks_fn = tasks
        self._tasks: list[asyncio.Task[Any]] | None = None
        self._budget = float(budget)
        self._attempted = False

    async def __call__(self) -> None:
        self._stop.set()
        if self._tasks is None:
            self._tasks = list(self._tasks_fn())
        tasks = self._tasks
        if not tasks:
            return None
        first = not self._attempted
        self._attempted = True
        try:
            if first:
                await asyncio.wait(tasks, timeout=0.5 * self._budget)
            remaining = [t for t in tasks if not t.done()]
            for t in remaining:
                t.cancel()
            if remaining:
                await asyncio.wait(remaining, timeout=0.4 * self._budget)
        except asyncio.CancelledError:
            for t in tasks:
                if not t.done():
                    t.cancel()
            raise
        if any(not t.done() for t in tasks):
            raise VoiceStopIncomplete()
        return None


async def run_loop(name: str, step: Callable[[], Awaitable[Any]], interval: float,
                   stop: asyncio.Event, request_stop: Callable[[str], Any]) -> None:
    """One voice loop (3.2). A step's Exception is caught; the cadence wait is bounded and a
    cadence timeout is not a crash; a task ending while `stop` is unset requests the stop."""
    try:
        while not stop.is_set():
            with contextlib.suppress(Exception):
                await step()
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(interval):
                    await stop.wait()
    finally:
        if not stop.is_set():
            request_stop("VOICE_WORKER_FAILED")


# ---------------------------------------------------------------------------- gateways

class CatalogGateways:
    """`GatewayPort` (D5): each call is ONE composed-catalogue VB1 statement in its own guarded,
    tenant-scoped runtime transaction on the runtime pool (the M01 gateway: activation, search
    path, guard per outermost transaction). No privileged substitute exists."""

    def __init__(self, rt: Any, tenant_id: str) -> None:
        self._rt = rt
        self._tenant_id = tenant_id

    async def _context(self) -> Any:
        from haloflow.m01.context import (
            CorrelationSource,
            Principal,
            PrincipalKind,
            TrustedSource,
        )
        from haloflow.m05.vb_statements import VOICE_CAPABILITY

        caps = frozenset({VOICE_CAPABILITY})
        return await self._rt.resolver.resolve(
            principal=Principal(kind=PrincipalKind.WORKLOAD, id=SYN_VOICE_WORKLOAD,
                                auth_method="synthetic_voice",
                                authorized_tenant_ids=frozenset({self._tenant_id}),
                                capabilities=caps),
            tenant_hint=self._tenant_id, purpose=PURPOSE, capabilities=caps,
            source=TrustedSource.WORKER, execution_id=uuid.uuid4(),
            correlation_id=uuid.uuid4(),
            correlation_source=CorrelationSource.TRUSTED_INFRASTRUCTURE)

    async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]:
        from haloflow.m05.vb_statements import KEYS

        key = KEYS[gateway.removeprefix("m05_vb_")]
        context = await self._context()

        async def body(handle: Any) -> Any:
            row = await handle.fetch_one(key, {"command": Jsonb(command)})
            await gateway_commit_pause(gateway)     # test seam: returned, not yet committed
            return None if row is None else row[0]

        try:
            value = await self._rt.gateway.with_tenant_transaction(context, body)
        except psycopg.Error as error:
            # the service maps refusals by the EXACT (SQLSTATE, primary message) pair; psycopg
            # carries the message in diag only. Detail/hint/context never leave this frame.
            raise GatewayError(error.sqlstate, error.diag.message_primary) from None
        return value if isinstance(value, dict) else {"value": value}


class GatewayError(Exception):
    """A gateway statement's database error, reduced to its SQLSTATE and primary message (the
    pair the VB1 service maps); no detail, hint, context or parameters."""

    def __init__(self, sqlstate: str | None, message: str | None) -> None:
        super().__init__(f"{sqlstate}")
        self.sqlstate = sqlstate
        self.message = message


# ---------------------------------------------------------------------------- taint

@dataclass(frozen=True)
class TaintSet:
    """The foreign keys of one fresh taint read (4.3)."""

    slots: frozenset[tuple[datetime, str, str]]
    intervals: tuple[tuple[str, datetime, datetime], ...]
    refs: frozenset[str]


def _z(text: object) -> datetime:
    if not isinstance(text, str):
        raise ValueError("instant")
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def parse_taint(rows: Sequence[tuple[Any, ...]]) -> TaintSet | None:
    """rows: ("op", appointment_ref, canonical) and ("obs", appointment_ref, None). A malformed
    canonical makes the whole read malformed (None: the Unknown classes)."""
    slots: set[tuple[datetime, str, str]] = set()
    intervals: list[tuple[str, datetime, datetime]] = []
    refs: set[str] = set()
    try:
        for kind, ref, canonical in rows:
            if ref is not None:
                refs.add(str(ref))
            if kind != "op":
                continue
            elements = json.loads(canonical)
            if not (isinstance(elements, list) and len(elements) == 13
                    and all(isinstance(e, str) for e in elements)):
                return None
            start, end = _z(elements[_C_START]), _z(elements[_C_END])
            slots.add((start, elements[_C_DEPT], elements[_C_PROVIDER]))
            intervals.append((elements[_C_PATIENT], start, end))
            refs.add(elements[_C_SLOT])
    except (ValueError, TypeError):
        return None
    return TaintSet(frozenset(slots), tuple(intervals), frozenset(refs))


def _key(slot: Slot) -> tuple[datetime, str, str]:
    return (slot.start_utc, slot.department_id, slot.provider_id)


class TaintedAdapter:
    """The per-lifespan adapter (4.2/4.3): the simulator with a fresh taint read before every
    read and, for a book, a fresh taint read and the per-book kv fence (2.1) after the committed
    B1 and before the simulator's book, which then guards occupancy and insertion. This
    placement relies on the simulator having no suspension from the returned positive fence
    through insertion (BOOK_PAUSE, delay_gate and contention unset); a yielding simulator or
    another writer taking the slot guard requires revisiting it (F3, Codex d989d6f4)."""

    def __init__(self, voice: VbRuntime, sim: Any) -> None:
        self._voice = voice
        self._sim = sim

    def capabilities(self) -> Any:
        return self._sim.capabilities()

    async def search_patients(self, b: ClinicBinding, criteria: Any) -> Any:
        return await self._sim.search_patients(b, criteria)

    def _slot(self, b: ClinicBinding, slot_ref: str) -> Slot | None:
        clinic = self._sim.clinics.get(b.clinic_id)
        return None if clinic is None else clinic.slots.get(slot_ref)

    async def search_open_slots(self, b: ClinicBinding, visit: VisitBinding,
                                window: Window) -> list[Slot] | Unknown:
        ts = await self._voice.taint_read()
        if ts is None:
            return Unknown(TAINT_UNAVAILABLE)
        found = await self._sim.search_open_slots(b, visit, window)
        if isinstance(found, Unknown):
            return found
        return [s for s in found if _key(s) not in ts.slots and s.slot_ref not in ts.refs]

    async def read_slot(self, b: ClinicBinding, slot_ref: str) -> SlotState:
        ts = await self._voice.taint_read()
        if ts is None:
            return SlotState(SlotStateKind.UNKNOWN)
        slot = self._slot(b, slot_ref)
        if slot_ref in ts.refs or (slot is not None and _key(slot) in ts.slots):
            return SlotState(SlotStateKind.UNKNOWN)
        state: SlotState = await self._sim.read_slot(b, slot_ref)
        return state

    async def book(self, b: ClinicBinding, slot_ref: str, patient_ref: str,
                   visit: VisitBinding, op_ref: str) -> BookRaw:
        """After the own B1 commit (the service calls book only then): a fresh taint read, then
        the kv fence, then the simulator's book. A refusal never reaches the simulator (no
        scheduler call, no write). The checks run per book, outside the simulator's slot guard,
        so concurrent books of one lifespan each pass their own read and fence; the simulator's
        slot guard still decides occupancy between them."""
        await book_pause("after_b1")
        ts = await self._voice.taint_read()
        if ts is None:
            return BookRaw(BookRawKind.GENERIC)
        slot = self._slot(b, slot_ref)
        if slot_ref in ts.refs or (slot is not None and _key(slot) in ts.slots):
            return BookRaw(BookRawKind.OCCUPIED)
        await book_pause("after_taint")
        if not await self._voice.fence():
            return BookRaw(BookRawKind.GENERIC)
        await book_pause("after_fence")
        raw: BookRaw = await self._sim.book(b, slot_ref, patient_ref, visit, op_ref)
        return raw

    def _foreign_ref(self, ref: str) -> bool:
        m = _GENERIC_REF.match(ref)
        return m is not None and m.group("tag") != self._voice.lifespan

    async def get_appointment(self, b: ClinicBinding,
                              appointment_ref: str) -> Appointment | NotFound | Unknown:
        ts = await self._voice.taint_read()
        if ts is None:
            return Unknown(TAINT_UNAVAILABLE)
        if self._foreign_ref(appointment_ref):        # another lifespan's generic ref
            return Unknown(RESTARTED)
        slot = self._slot(b, appointment_ref)
        tainted = appointment_ref in ts.refs or (slot is not None and _key(slot) in ts.slots)
        got: Appointment | NotFound | Unknown = await self._sim.get_appointment(
            b, appointment_ref)
        # The simulator is fresh per lifespan, so an Appointment it holds was written by THIS
        # lifespan and is reliable even when a foreign op also names the slot. What a tainted
        # key must never yield is NotFound: a foreign lifespan may have written it in a
        # simulator that is gone.
        if tainted and not isinstance(got, Appointment):
            return Unknown(RESTARTED)
        return got

    async def list_patient_appointments(self, b: ClinicBinding, patient_ref: str,
                                        window: Window) -> list[Appointment] | Unknown:
        ts = await self._voice.taint_read()
        if ts is None:
            return Unknown(TAINT_UNAVAILABLE)
        for patient, start, end in ts.intervals:
            if patient == patient_ref and start < window.end_utc and window.start_utc < end:
                return Unknown(RESTARTED)
        got: list[Appointment] | Unknown = await self._sim.list_patient_appointments(
            b, patient_ref, window)
        return got

    async def hold(self, b: ClinicBinding, slot_ref: str) -> Any:
        return await self._sim.hold(b, slot_ref)

    async def release(self, b: ClinicBinding, slot_ref: str) -> Any:
        return await self._sim.release(b, slot_ref)


# ---------------------------------------------------------------------------- runtime

class VbRuntime:
    """The voice state of one lifecycle (`lifecycle.voice`). Created holding nothing; every
    acquisition is recorded on it by the statement that acquires it (3.1)."""

    def __init__(self, *, application_name: str, lifespan: str | None = None) -> None:
        self.lifespan = lifespan or lifespan_id()
        self.base_name = application_name
        self.application_name = f"{application_name}/v{self.lifespan}"
        self.worker_id = f"vb1sim-{self.lifespan}"
        self.credential_id: uuid.UUID | None = None
        self._token: str | None = None
        self.valid_from: datetime | None = None
        self.clock: EffectiveClock | None = None
        self._base: Callable[[], datetime] = _utc_now
        self.ops = OpSupervisor()
        self.kv: RetainedConn[Any] | None = None
        self.taint: RetainedConn[Any] | None = None
        # serialises the lazy `taint` reconnect: one replacement connection, never two (3.4)
        self._taint_gate = asyncio.Lock()
        self.tasks: dict[str, asyncio.Task[Any]] = {}
        self.stop = asyncio.Event()
        self.events: list[str] = []
        self.service: Any = None
        self.recovery: Any = None
        self.sweepers: Any = None
        self.adapter: Any = None
        self.sim: Any = None
        self.ingress: Any = None
        self.gateways: Any = None
        self.target_oid: int | None = None
        self.line_id: str | None = None
        self._endpoint: Any = None
        self._expected: str | None = None
        self._schema: str | None = None
        self._request_stop: Callable[[str], Any] = lambda _reason: None
        self._extension: Any = None

    @classmethod
    def for_test(cls, *, token: str | None = None, application_name: str = "test"
                 ) -> VbRuntime:
        runtime = cls(application_name=application_name)
        runtime._token = token
        return runtime

    @property
    def token(self) -> str | None:
        return self._token

    @property
    def endpoint(self) -> Any:
        """The admin endpoint of this start (vbc controlled ops log in through it)."""
        return self._endpoint

    @property
    def expected(self) -> str | None:
        """The install guard value of this start."""
        return self._expected

    @property
    def schema(self) -> str | None:
        """The tenant schema of this start."""
        return self._schema

    def name(self, suffix: str = "") -> str:
        return self.application_name + (f"/{suffix}" if suffix else "")

    def owned_names(self) -> tuple[str, ...]:
        """The backends quiescence waits for (3.4); `/kv` is the lease step's, not listed. A vbc
        extension adds its own suffixes (plan v1r3 1.3 row 8: `/ctl`)."""
        extra = () if self._extension is None else tuple(
            self.name(s) for s in self._extension.owned_suffixes())
        return (self.application_name, self.name("adm"), self.name("taint"), *extra)

    def __repr__(self) -> str:
        return (f"VbRuntime(lifespan={self.lifespan!r}, credential="
                f"{'set' if self.credential_id is not None else 'none'})")

    __str__ = __repr__

    # -- start (3.1) ---------------------------------------------------------------------

    async def start(self, *, endpoint: Any, expected: str, schema: str, target_oid: int,
                    tenant_id: str, rt: Any, base: Callable[[], datetime] | None,
                    request_stop: Callable[[str], Any],
                    fire: Callable[[str, dict[str, Any]], Any], extension: Any = None) -> None:
        """The voice start (3.1). `extension` (vbc G-WIRE CP-R, plan v1r3 5; None keeps the VB1
        behaviour): `wrap_adapter(tainted)` gives the adapter of the service, RecoveryWorker and
        Sweepers (`self.adapter` stays the TaintedAdapter); `owned_suffixes()` extends
        `owned_names`; after the VB1 loops, `start(self, rt=, tenant_id=)` returns
        `{name: (step, interval)}`, each started in `self.tasks` by `run_loop` (so D2's VoiceStop
        joins them), then `b3.start.voice.vbc` fires."""
        from fastapi import FastAPI

        from haloflow.m05.vb_booking import RecoveryWorker, Sweepers, VoiceBookingService
        from haloflow.synthetic.vb_scheduler_sim import VbSchedulerSim
        from haloflow.synthetic.vb_wiring import create_vb_ingress_router

        self._endpoint = endpoint
        self._expected = expected
        self._schema = schema
        self.target_oid = int(target_oid)
        self._request_stop = request_stop
        self._extension = extension
        if base is not None:
            self._base = base
        check_driver()
        self.kv = await acquire(self.ops, "kv", self._connect_kv, ADMIN_OP_S, kind="kv",
                                on_poison=lambda: request_stop(LEASE_LOST))
        fire("b3.start.voice.kv", {})
        self.credential_id = uuid.uuid4()
        self._token = secrets.token_urlsafe(48)
        fire("b3.start.voice.credential", {})
        await self._rotate()
        fire("b3.start.voice.rotate", {})
        self.taint = await acquire(self.ops, "taint", self._connect_taint, ADMIN_OP_S,
                                   kind="taint")
        fire("b3.start.voice.taint", {})
        if await self.taint_read(ADMIN_OP_S) is None:
            raise SyntheticRefused("VOICE_TAINT_UNAVAILABLE")
        fire("b3.start.voice.taint_read", {})
        clock = self.clock
        assert clock is not None
        self.sim = VbSchedulerSim(vb_fixtures.SIM_PROFILE,
                                  {vb_fixtures.CLINIC_ID: vb_fixtures.sim_clinic(clock())},
                                  ref_tag=self.lifespan)
        self.adapter = TaintedAdapter(self, self.sim)
        fire("b3.start.voice.adapter", {})
        self.gateways = CatalogGateways(rt, tenant_id)

        adapter = self.adapter if extension is None else extension.wrap_adapter(self.adapter)
        self.service = VoiceBookingService(self.gateways, adapter, worker_id=self.worker_id,
                                           clock=clock)
        self.recovery = RecoveryWorker(self.gateways, adapter, worker_id=self.worker_id,
                                       clinic_id=vb_fixtures.CLINIC_ID, clock=clock)
        self.sweepers = Sweepers(self.gateways, adapter, worker_id=self.worker_id,
                                 clinic_id=vb_fixtures.CLINIC_ID, clock=clock)
        fire("b3.start.voice.service", {})
        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
        # The router's own routes, flat (FastAPI 0.141 nests an included router as one
        # path-less route; the private tool paths stay inspectable on `ingress.router`).
        app.router.routes.extend(create_vb_ingress_router(self.service).routes)
        self.ingress = app
        fire("b3.start.voice.ingress", {})
        loop = asyncio.get_running_loop()
        for name in LOOPS:
            self.tasks[name] = loop.create_task(run_loop(
                name, self._step(name), LOOP_CADENCE_S[name], self.stop, request_stop))
            fire(f"b3.start.voice.{name}", {})
        if extension is not None:
            for name, (step, interval) in extension.start(self, rt=rt,
                                                          tenant_id=tenant_id).items():
                if name in self.tasks:
                    raise ValueError("duplicate voice loop")
                self.tasks[name] = loop.create_task(run_loop(
                    name, step, interval, self.stop, request_stop))
            fire("b3.start.voice.vbc", {})

    def _step(self, name: str) -> Callable[[], Awaitable[Any]]:
        if name == "recover":
            return lambda: self.recovery.recover_once()
        if name == "abandon":
            return lambda: self.sweepers.sweep_abandon()
        if name == "handoff":
            return lambda: self.sweepers.sweep_handoff()
        return lambda: self.sweepers.sweep_late()

    async def run_once(self, name: str) -> Any:
        if name not in LOOPS:
            raise ValueError("unknown voice loop")
        return await self._step(name)()

    # -- operation bodies ------------------------------------------------------------------

    async def _connect_kv(self, op: Op) -> Any:
        conn = await admin_op_connect(self._endpoint, ADMIN_OP_S, read_only=True,
                                      application_name=self.name("kv"), db="postgres")
        try:
            await body_hold("kv")
            cur = await conn.execute("SELECT pg_catalog.pg_try_advisory_lock(%s::int4, %s::int4)",
                                     (K_V_CLASS, self.target_oid))
            row = await cur.fetchone()
            await tail_hold("kv")
        except BaseException:
            await conn.close()
            raise
        if row is None or row[0] is not True:
            await conn.close()
            raise SyntheticRefused("VOICE_RUNTIME_BUSY")
        return conn

    async def _connect_taint(self, op: Op) -> Any:
        conn = await admin_op_connect(self._endpoint, TAINT_READ_S, read_only=True,
                                      application_name=self.name("taint"))
        try:
            await body_hold("taint")
        except BaseException:
            await conn.close()
            raise
        return conn

    def _ident(self, table: str) -> sql.Composable:
        assert self._schema is not None
        return sql.Identifier(self._schema, table)

    async def read_statuses(self, clinic_id: str) -> list[str]:
        """D7: one supervised read-only admin SELECT of `m05_vb_call_sessions.status` in the
        ATTESTED schema (schema-qualified; never search_path) for `clinic_id`. No commit.
        Raises on refusal, error or deadline (the page shows "unavailable")."""
        if self._endpoint is None or self._schema is None:
            raise SyntheticRefused("VOICE_WORKER_FAILED")

        async def body(op: Op) -> list[str]:
            conn = await admin_op_connect(self._endpoint, ADMIN_OP_S, read_only=True,
                                          application_name=self.name("adm"))
            try:
                await body_hold("metric")
                if op.abandoned:
                    raise AdminDeadline("metric")
                cur = await conn.execute(sql.SQL(
                    "SELECT status FROM {} WHERE clinic_id = %s").format(
                    self._ident("m05_vb_call_sessions")), (clinic_id,))
                rows = await cur.fetchall()
                await tail_hold("metric")
            finally:
                await conn.close()
            return [r[0] for r in rows]

        return await self.ops.run("metric", body, ADMIN_OP_S)

    async def _rotate(self) -> None:
        """2.2: one supervised read-write operation, one transaction, one COMMIT. A deadline
        (possibly during COMMIT) is VOICE_CREDENTIAL_UNCERTAIN; the task stays owned."""
        assert self.credential_id is not None and self._token is not None
        cid, token_sha = self.credential_id, hashlib.sha256(self._token.encode()).hexdigest()
        committing = [False]

        async def body(op: Op) -> None:
            conn = await admin_op_connect(self._endpoint, ADMIN_OP_S, read_only=False,
                                          application_name=self.name("adm"))
            try:
                await body_hold("rotate")
                if op.abandoned:
                    return None
                from haloflow.synthetic.guard import guard_async

                await conn.set_autocommit(False)
                await guard_async(conn, str(self._expected), shared=True)
                cur = await conn.execute(sql.SQL(
                    "SELECT line_id FROM {} WHERE clinic_id = %s").format(
                    self._ident("m05_vb_lines")), (vb_fixtures.CLINIC_ID,))
                lines = await cur.fetchall()
                if len(lines) != 1:
                    raise SyntheticRefused("VOICE_LINE_INVALID")
                line = str(lines[0][0])
                cur = await conn.execute(sql.SQL(
                    "SELECT credential_id, valid_from FROM {} WHERE line_ids = ARRAY[%s]::text[]"
                    " ORDER BY valid_from DESC FOR UPDATE").format(
                    self._ident("m05_vb_integrations")), (line,))
                existing = await cur.fetchall()
                now = self._base()
                floor = existing[0][1] + ONE_US if existing else now
                if (floor - now).total_seconds() > CLOCK_BEHIND_S:
                    raise SyntheticRefused("VOICE_CLOCK_BEHIND")
                clock = EffectiveClock(self._base, floor)
                t_act = clock()
                cur = await conn.execute(sql.SQL(
                    "UPDATE {} SET valid_until = %s WHERE line_ids = ARRAY[%s]::text[]"
                    " AND (valid_until IS NULL OR valid_until > %s)"
                    " RETURNING credential_id, valid_from").format(
                    self._ident("m05_vb_integrations")), (t_act, line, t_act))
                retired = sorted(await cur.fetchall(), key=lambda r: (r[1], str(r[0])))
                # the new row replaces the newest row it retired (history rows stay unlinked)
                replaces = retired[-1][0] if retired else None
                await conn.execute(sql.SQL(
                    "INSERT INTO {} (credential_id, token_sha256, line_ids, valid_from,"
                    " valid_until, replaces_credential_id, created_at)"
                    " VALUES (%s, %s, ARRAY[%s]::text[], %s, NULL, %s, %s)").format(
                    self._ident("m05_vb_integrations")),
                    (cid, token_sha, line, t_act, replaces, t_act))
                self.clock, self.valid_from, self.line_id = clock, t_act, line
                committing[0] = True
                await conn.commit()
                await tail_hold("rotate")
            finally:
                await conn.close()
            return None

        try:
            await self.ops.run("rotate", body, ADMIN_OP_S)
        except asyncio.CancelledError:
            raise
        except AdminDeadline:
            raise SyntheticRefused("VOICE_CREDENTIAL_UNCERTAIN") from None
        except SyntheticRefused:
            raise
        except Exception:
            # 2.2(3): a COMMIT that failed (the connection lost during it) has an unknown outcome
            if committing[0]:
                raise SyntheticRefused("VOICE_CREDENTIAL_UNCERTAIN") from None
            raise

    async def revoke(self) -> None:
        """2.4 at the pool step (after the HTTP drain). Refused, failed or deadline: the closed
        event VOICE_REVOKE_SKIPPED / VOICE_REVOKE_UNCERTAIN; the drain continues and the next
        start retires the row. An unfinished task is joined at quiesce."""
        if self.credential_id is None:
            return
        if self.clock is not None and self.valid_from is not None:
            end = self.clock.bump(self.valid_from + ONE_US)
        else:
            end = self._base()
        cid = self.credential_id
        committing = [False]

        async def body(_op: Op) -> None:
            conn = await admin_op_connect(self._endpoint, ADMIN_OP_S, read_only=False,
                                          application_name=self.name("adm"))
            try:
                await body_hold("revoke")
                # No early return on `op.abandoned` (F1, delayed old revoke): a revoke body still
                # running after its deadline completes its UPDATE, which names ONLY this
                # lifespan's own credential id, so it can never end a successor's row. A body the
                # deadline's cancel reaches writes nothing. The connection's server timeouts
                # (ADMIN_OP_S) still bound every statement. The task stays owned until quiesce.
                from haloflow.synthetic.guard import guard_async

                await conn.set_autocommit(False)
                await guard_async(conn, str(self._expected), shared=True)
                await conn.execute(sql.SQL(
                    "UPDATE {} SET valid_until = %s WHERE credential_id = %s"
                    " AND (valid_until IS NULL OR valid_until > %s)").format(
                    self._ident("m05_vb_integrations")), (end, cid, end))
                committing[0] = True
                await conn.commit()
                await tail_hold("revoke")
            finally:
                await conn.close()
            return None

        try:
            await self.ops.run("revoke", body, ADMIN_OP_S)
        except asyncio.CancelledError:
            raise
        except AdminDeadline:
            # the body may still be running and may still write: the outcome is not known
            self.events.append("VOICE_REVOKE_UNCERTAIN")
        except Exception:  # noqa: BLE001 - recorded as a closed event, never a detail
            self.events.append("VOICE_REVOKE_UNCERTAIN" if committing[0]
                               else "VOICE_REVOKE_SKIPPED")

    # -- retained uses ---------------------------------------------------------------------

    async def _fence_body(self, conn: Any, op: Op) -> bool:
        await body_hold("fence")
        if op.abandoned:
            return False
        cur = await conn.execute(
            "SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_locks WHERE locktype = 'advisory'"
            " AND pid = pg_catalog.pg_backend_pid() AND classid = %s::oid AND objid = %s::oid"
            " AND objsubid = 2 AND granted)", (K_V_CLASS, self.target_oid))
        row = await cur.fetchone()
        await tail_hold("fence")
        return bool(row is not None and row[0] is True)

    async def fence(self) -> bool:
        """2.1: the per-book fence (also the watcher's kv check). False, error or deadline ->
        False and request_stop(RUNTIME_LEASE_LOST); every one of them poisons kv (sticky, so a
        later check answers False at once without touching the session). An error or deadline
        poisons in `RetainedConn.use`; a completed check that observed the lock not held poisons
        here. kv is not closed early: the lease step closes it."""
        rc = self.kv
        ok = False
        if rc is not None:
            try:
                ok = bool(await rc.use("fence", self._fence_body, FENCE_S))
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - fail closed
                ok = False
            if not ok:
                rc.invalidate()
        if not ok:
            self._request_stop(LEASE_LOST)
        return ok

    async def lease_check(self) -> bool:
        """The watcher's kv check: the same operation and rules as `fence()`."""
        return await self.fence()

    async def _taint_body(self, conn: Any, op: Op) -> list[tuple[Any, ...]]:
        await body_hold("taint_read")
        if op.abandoned:
            raise AdminDeadline("taint_read")
        ops_t, obs_t = self._ident("m05_vb_operations"), self._ident("m05_vb_late_observations")
        cur = await conn.execute(sql.SQL(
            "SELECT 'op', o.appointment_ref, o.canonical FROM {ops} o"
            " WHERE o.clinic_id = %(c)s AND o.origin_worker <> %(w)s"
            " UNION ALL SELECT 'obs', l.appointment_ref, NULL FROM {obs} l JOIN {ops} o"
            " ON o.op_id = l.op_id WHERE l.kind = 'BOOKED' AND l.status IN ('PENDING',"
            " 'PROCESSED') AND o.clinic_id = %(c)s AND o.origin_worker <> %(w)s").format(
            ops=ops_t, obs=obs_t), {"c": vb_fixtures.CLINIC_ID, "w": self.worker_id})
        rows = list(await cur.fetchall())
        await tail_hold("taint_read")
        return rows

    async def taint_read(self, budget: float = TAINT_READ_S) -> TaintSet | None:
        """4.3: one fresh read on the retained `taint` (None = the Unknown classes). A poisoned
        taint whose use still runs answers None at once; once its use ended it is closed and
        the read reconnects (lazy reconnect, 3.4). Concurrent readers share one reconnect: the
        gate is taken within the budget and `taint` is re-read under it."""
        entry = time.monotonic()
        try:
            rc = self.taint
            if rc is None or rc.poisoned or rc.closed:
                rc = await self._taint_reconnect(entry, budget)
                if rc is None:
                    return None
            rows = await rc.use("taint_read", self._taint_body,
                                budget - (time.monotonic() - entry))
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - fail closed (Unknown)
            return None
        return parse_taint(rows)

    async def _taint_reconnect(self, entry: float, budget: float) -> RetainedConn[Any] | None:
        """Under `_taint_gate`: dispose of an unusable `taint` (None while its use still runs)
        and acquire the replacement; a reader that waited finds the replacement already set."""
        await asyncio.wait_for(self._taint_gate.acquire(),
                               max(0.0, budget - (time.monotonic() - entry)))
        try:
            rc = self.taint
            if rc is not None and (rc.poisoned or rc.closed):
                if rc.busy:
                    return None
                await rc.close_owned()
                rc = None
            if rc is None:
                rc = await acquire(self.ops, "taint", self._connect_taint,
                                   budget - (time.monotonic() - entry), kind="taint")
                self.taint = rc
            return rc
        finally:
            self._taint_gate.release()

    # -- stop pieces -------------------------------------------------------------------------

    async def close_taint(self) -> None:
        """Pool step: `taint` holds no lock; an active use is left to end and closed then
        (owned, joined at quiesce)."""
        rc = self.taint
        if rc is None or rc.closed:
            return
        if rc.busy:
            self.ops.track("taint-close", rc.close_owned)
        else:
            await rc.close_owned()

    async def close_kv(self) -> None:
        """The lease step only (after quiesce): the session end releases K_V. A direct close,
        not a supervised operation: kv is an unpooled `AsyncConnection.connect` connection, whose
        close finishes libpq locally without an await (F6, Codex d989d6f4). Revisit this if
        kv ever comes from a pool or a driver whose close can yield or wait on remote I/O."""
        rc = self.kv
        if rc is not None and not rc.closed:
            await rc.lease_close()
