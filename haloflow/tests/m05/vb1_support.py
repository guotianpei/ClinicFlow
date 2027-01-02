"""VB1 test support: a REAL t238 tenant, synthetic fixtures (v1r5 section 10), gateway calls as
the runtime role, owner-role DML for the storage controls, and the simulator clinics.

SYNTHETIC ONLY: every phone, name, DOB, patient, credential and slot below is invented.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import d3c3_support as z
import hx1_support as h
import m02_support
import psycopg
import sa_support as sa
from psycopg import sql

from haloflow.m05.vb_contract import ClinicBinding, DepartmentBinding, Slot, VisitBinding
from haloflow.m05.vb_units import GATEWAY_NAMES
from haloflow.synthetic.vb_scheduler_sim import SimClinic, SimPatient, VbSchedulerSim

VB1_TARGET: Final = 238
OWNER: Final = "haloflow_m05_owner"
SKELETON: Final = "VB1 skeleton"

# --- synthetic fixtures (v1r5 section 10) ------------------------------------------------------

CLINIC_A: Final = "syn-clinic-a"
CLINIC_B: Final = "syn-clinic-b"
PRACTICE_A: Final = "SYN-PA"
PRACTICE_B: Final = "SYN-PB"
NY: Final = "America/New_York"
AZ: Final = "America/Phoenix"
LINES: Final = {"LINE-A1": CLINIC_A, "LINE-A2": CLINIC_A, "LINE-B1": CLINIC_B}
#: raw synthetic bearer tokens (test-only); only their SHA-256 is stored (R1)
TOKENS: Final = {"CRED-A": "vb1-syn-token-a-" + "a1" * 24, "CRED-A-OLD": "vb1-syn-token-a-old-"
                 + "a0" * 22, "CRED-B": "vb1-syn-token-b-" + "b1" * 24}
CRED_IDS: Final = {"CRED-A": "00000000-0000-4000-8000-0000000c0001",
                   "CRED-A-OLD": "00000000-0000-4000-8000-0000000c0000",
                   "CRED-B": "00000000-0000-4000-8000-0000000c0002"}
PROVIDER_DISPLAY: Final = "Dr. Synthetic Rivera"
LOCATION_DISPLAY: Final = "Synthetic Clinic A, Suite 2"
PATIENTS_A: Final = (("P1", "+15550100001", "Synthetic Alex One", "1970-01-01"),
                     ("P2", "+15550100002", "Synthetic Blair Two", "1971-02-02"),
                     ("P3", "+15550100002", "Synthetic Casey Three", "1972-03-03"))
PATIENTS_B: Final = (("P9", "+15550100009", "Synthetic Drew Nine", "1979-09-09"),)
UNKNOWN_PHONE: Final = "+15550100099"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _utc(y: int, mo: int, d: int, hh: int, mm: int) -> datetime:
    return datetime(y, mo, d, hh, mm, tzinfo=UTC)


def _slots(clinic: str) -> dict[str, Slot]:
    """Ordinary day, spring-forward, fall-back (both 01:30 instants) and D-AZ slots."""
    if clinic == CLINIC_B:
        return {"SLOT-B-0001": Slot("SLOT-B-0001", PRACTICE_B, _utc(2027, 3, 15, 15, 0),
                                    _utc(2027, 3, 15, 15, 30), "D-B", "PR-B", "L-B",
                                    ("VVT-1",))}
    spec = (
        ("SLOT-NY-0001", 2027, 3, 15, 14, 30, "D-NY", "PR-1"),   # 10:30 EDT ordinary day
        ("SLOT-NY-0002", 2027, 3, 15, 15, 0, "D-NY", "PR-1"),
        ("SLOT-NY-0003", 2027, 3, 15, 14, 30, "D-NY", "PR-2"),   # PR-2 not eligible
        ("SLOT-NY-SPRING", 2027, 3, 14, 14, 0, "D-NY", "PR-1"),  # spring-forward day
        ("SLOT-NY-FOLD1", 2027, 11, 7, 5, 30, "D-NY", "PR-1"),   # 01:30 EDT (-04:00)
        ("SLOT-NY-FOLD2", 2027, 11, 7, 6, 30, "D-NY", "PR-1"),   # 01:30 EST (-05:00)
        ("SLOT-AZ-0001", 2027, 3, 15, 17, 0, "D-AZ", "PR-1"),    # 10:00 MST, no DST
    )
    return {ref: Slot(ref, PRACTICE_A, _utc(y, mo, d, hh, mm),
                      _utc(y, mo, d, hh, mm) + timedelta(minutes=30), dept, prov, "L-1",
                      ("VVT-1",))
            for ref, y, mo, d, hh, mm, dept, prov in spec}


def sim_clinics() -> dict[str, SimClinic]:
    a = SimClinic(CLINIC_A, PRACTICE_A, _slots(CLINIC_A),
                  {p: SimPatient(p, ph, n, dob) for p, ph, n, dob in PATIENTS_A},
                  provider_display={"PR-1": PROVIDER_DISPLAY, "PR-2": "Dr. Synthetic Second"},
                  location_display={"L-1": LOCATION_DISPLAY})
    b = SimClinic(CLINIC_B, PRACTICE_B, _slots(CLINIC_B),
                  {p: SimPatient(p, ph, n, dob) for p, ph, n, dob in PATIENTS_B},
                  provider_display={"PR-B": "Dr. Synthetic B"},
                  location_display={"L-B": "Synthetic Clinic B"})
    return {CLINIC_A: a, CLINIC_B: b}


def simulator(profile: str) -> VbSchedulerSim:
    assert profile in ("athena-sim", "generic-sim")
    return VbSchedulerSim(profile, sim_clinics())  # type: ignore[arg-type]


def binding(clinic: str = CLINIC_A) -> ClinicBinding:
    if clinic == CLINIC_B:
        return ClinicBinding(CLINIC_B, PRACTICE_B, (DepartmentBinding("D-B", NY),),
                             (VisitBinding("VT-1", "VVT-1"),))
    return ClinicBinding(CLINIC_A, PRACTICE_A,
                         (DepartmentBinding("D-NY", NY), DepartmentBinding("D-AZ", AZ)),
                         (VisitBinding("VT-1", "VVT-1"),))


RULES_A: Final = {"open_hours": {"D-NY": ["08:00", "17:00"], "D-AZ": ["08:00", "17:00"]},
                  "lead_time_minutes": 60, "horizon_days": 400,
                  "eligible_providers": ["PR-1"], "departments": ["D-NY", "D-AZ"],
                  "locations": ["L-1"], "offer_ttl_seconds": 600}


def seed_sql(profile: str = "athena-sim") -> str:
    """Admin-applied synthetic configuration: bindings, lines, credentials (hashes only)."""
    now = "2027-01-01T00:00:00Z"
    b_a = {"departments": {"D-NY": NY, "D-AZ": AZ}, "visit_types": {"VT-1": "VVT-1"}}
    b_b = {"departments": {"D-B": NY}, "visit_types": {"VT-1": "VVT-1"}}
    rules_b = {**RULES_A, "eligible_providers": ["PR-B"], "departments": ["D-B"],
               "locations": ["L-B"], "open_hours": {"D-B": ["08:00", "17:00"]}}

    def j(v: object) -> str:
        return json.dumps(v, sort_keys=True).replace("'", "''")

    rows = [
        "INSERT INTO {schema}.m05_vb_clinic_bindings (clinic_id, practice_id, profile, binding,"
        f" rules, callback_text, updated_at) VALUES ('{CLINIC_A}', '{PRACTICE_A}', '{profile}',"
        f" '{j(b_a)}'::jsonb, '{j(RULES_A)}'::jsonb, 'within one business day', '{now}'),"
        f" ('{CLINIC_B}', '{PRACTICE_B}', '{profile}', '{j(b_b)}'::jsonb,"
        f" '{j(rules_b)}'::jsonb, NULL, '{now}');",
        "INSERT INTO {schema}.m05_vb_lines (line_id, clinic_id) VALUES "
        + ", ".join(f"('{line}', '{clinic}')" for line, clinic in LINES.items()) + ";",
        "INSERT INTO {schema}.m05_vb_integrations (credential_id, token_sha256, line_ids,"
        " valid_from, valid_until, replaces_credential_id, created_at) VALUES"
        f" ('{CRED_IDS['CRED-A-OLD']}', '{sha(TOKENS['CRED-A-OLD'])}', ARRAY['LINE-A1','LINE-A2'],"
        f" '2026-06-01T00:00:00Z', '2027-06-01T00:00:00Z', NULL, '{now}'),"
        f" ('{CRED_IDS['CRED-A']}', '{sha(TOKENS['CRED-A'])}', ARRAY['LINE-A1'],"
        f" '2026-12-01T00:00:00Z', NULL, '{CRED_IDS['CRED-A-OLD']}', '{now}'),"
        f" ('{CRED_IDS['CRED-B']}', '{sha(TOKENS['CRED-B'])}', ARRAY['LINE-B1'],"
        f" '2026-12-01T00:00:00Z', NULL, NULL, '{now}');",
        # one zero row per gateway: the owner may only UPDATE the seam (t220 grants)
        "INSERT INTO {schema}.m05_vb_test_hooks (gateway) SELECT g FROM unnest(ARRAY["
        + ", ".join(f"'{name}'" for name, _t in GATEWAY_NAMES) + "]) AS g;",
    ]
    return "\n".join(rows) + "\n"


def admin(inst: Any, statement: str) -> None:
    """Admin-applied configuration change (the same seam as the seed), `{schema}` replaced."""
    sa.admin(inst, statement.replace("{schema}", inst.schema))


def set_hook(inst: Any, gateway: str, through_attempt: int) -> None:
    """Arm the STATELESS item-insert fault seam of one gateway (owner UPDATE of its seeded
    row, committed outside any business transaction): the gateway's item insert fails for
    every command whose `attempt` <= `through_attempt`; 0 disarms (Codex CP0 F3)."""
    out = as_role(inst, OWNER, "UPDATE {schema}.m05_vb_test_hooks SET"
                  " item_insert_fail_through_attempt = %s WHERE gateway = %s",
                  (through_attempt, gateway))
    assert out["outcome"] == "success" and out["rows"] == [], out
    got = q(inst, "SELECT item_insert_fail_through_attempt FROM {schema}.m05_vb_test_hooks"
            " WHERE gateway = %s", (gateway,))
    assert got == [(through_attempt,)], got


# --- composition and installs ------------------------------------------------------------------


def vb1_registry() -> Any:
    from haloflow.synthetic.composition import build_synthetic_registry

    return build_synthetic_registry(**z._flags(), include_d3c3=True,  # noqa: SLF001
                                    include_hx1=True, include_vb1=True)


def vb1_catalog() -> Any:
    from haloflow.synthetic.composition import build_synthetic_catalog

    return build_synthetic_catalog(**z._flags(), include_d3c3=True,  # noqa: SLF001
                                   include_vb1=True)


class VB1Install(h.HX1Install):
    """A synthetic tenant PROVISIONED at the VB1 target (t238), seeded with the fixtures."""

    profile: str = "athena-sim"

    @property
    def runtime_target(self) -> int:
        return int(vb1_registry().target_version)

    def runtime_registry(self) -> Any:
        return vb1_registry()

    def runtime_catalog(self) -> Any:
        return vb1_catalog()

    def require(self) -> None:
        if not self._attempted:
            self._attempted = True
            try:
                import d3c_support as c
                import el2_support as e2
                import sh2_support as sh2
                import si_support as si
                from staff_support import staff_manifest

                from haloflow.m05.av_emr_units import D3C3_TEST_PROFILE_SQL
                from haloflow.m05.av_extract_units import D3C2_TEST_PROFILE_SQL
                from haloflow.m05.av_staff_units import D3C_TEST_PROFILE_SQL

                registry = vb1_registry()
                assert int(registry.target_version) == VB1_TARGET, registry.target_version
                m02_support.provision_sync(self.ids, registry, self.tenant,
                                           supported=frozenset({VB1_TARGET}),
                                           manifest=staff_manifest())
                sa.admin(self, sa.SA_TEST_PROFILE_SQL.format(schema=self.schema))
                sa.admin(self, si.si_test_profile_sql().format(schema=self.schema))
                c.apply_e_chain_profiles(self)
                sa.admin(self, D3C_TEST_PROFILE_SQL.format(schema=self.schema))
                sa.admin(self, D3C2_TEST_PROFILE_SQL.format(schema=self.schema))
                sa.admin(self, D3C3_TEST_PROFILE_SQL.format(schema=self.schema))
                sh2.settings_raw(self, clinic_display_name=sh2.CLINIC, clinic_tz=e2.NY)
                sa.admin(self, seed_sql(self.profile).replace("{schema}", self.schema))
            except Exception as error:  # noqa: BLE001 - reported in each row's body
                self._error = error
        if self._error is not None:
            code = getattr(self._error, "reason_code", None)
            raise AssertionError(
                f"VB1 test installation failed: {type(self._error).__name__}"
                + (f" ({code})" if code else "")) from self._error


def t238_install(request: Any, ids: m02_support.Identities,
                 reset: Callable[[tuple[str, str]], None], label: str = "",
                 profile: str = "athena-sim") -> Iterator[VB1Install]:
    tenant = m02_support.tenant_for(f"{request.module.__name__}:{label}:{request.node.name}")
    reset(tenant)
    try:
        inst = VB1Install(ids, tenant)
        inst.profile = profile
        inst.require()
        assert h.recorded_version(inst) == VB1_TARGET, h.recorded_version(inst)
        yield inst
    finally:
        reset(tenant)


# --- database access -----------------------------------------------------------------------------


def gw(inst: Any, name: str, command: dict[str, Any], *, rollback: bool = False) -> dict[str, Any]:
    """One call of `m05_vb_<name>(jsonb)` as the runtime role (committed unless `rollback`).
    Returns {"outcome": "success", "value": <jsonb>} or {"outcome": "error", sqlstate, message}."""
    statement = sql.SQL("SELECT {}.{}(%s::jsonb)").format(
        sql.Identifier(inst.schema), sql.Identifier(f"m05_vb_{name}"))
    with psycopg.connect(inst.ids.logins[sa.RUNTIME], autocommit=True) as conn:
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(sa.RUNTIME)))
        try:
            with conn.transaction(force_rollback=rollback):
                conn.execute("SELECT set_config('app.tenant_id', %s, true)", (inst.tenant_id,))
                row = conn.execute(statement, (json.dumps(command),)).fetchone()
            return {"outcome": "success", "value": None if row is None else row[0]}
        except psycopg.Error as error:
            return {"outcome": "error", "sqlstate": error.sqlstate,
                    "message": error.diag.message_primary}


def as_role(inst: Any, role: str, statement: str, params: tuple[Any, ...] = ()) -> dict[str, Any]:
    """Run one statement (with `{schema}` replaced) as `role` from the admin login, committed."""
    text = statement.replace("{schema}", inst.schema)
    with psycopg.connect(inst.ids.admin, autocommit=True) as conn:
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
        try:
            with conn.transaction():
                cur = conn.execute(text.encode("utf-8"), params)
                rows = cur.fetchall() if cur.description else []
            return {"outcome": "success", "rows": rows}
        except psycopg.Error as error:
            return {"outcome": "error", "sqlstate": error.sqlstate,
                    "message": error.diag.message_primary}


def q(inst: Any, statement: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    import d3a_support as d

    return list(d.q(inst, statement.replace("{schema}", inst.schema), params))


def is_skeleton(outcome: dict[str, Any]) -> bool:
    return (outcome.get("outcome") == "error" and outcome.get("sqlstate") == "P0001"
            and outcome.get("message") == SKELETON)


# --- orchestrator wiring for the behaviour tests -------------------------------------------------


class GatewayError(Exception):
    def __init__(self, sqlstate: str | None, message: str | None) -> None:
        super().__init__(f"{sqlstate}: {message}")
        self.sqlstate = sqlstate
        self.message = message


class DbGateways:
    """`GatewayPort` over real committed runtime-role calls (one transaction per call)."""

    def __init__(self, inst: Any) -> None:
        self.inst = inst
        self.calls: list[str] = []
        self._threads: set[threading.Event] = set()

    async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]:
        import asyncio

        self.calls.append(gateway)
        done = threading.Event()
        self._threads.add(done)

        def work() -> dict[str, Any]:
            try:
                return gw(self.inst, gateway.removeprefix("m05_vb_"), command)
            finally:
                done.set()

        out = await asyncio.to_thread(work)
        if out["outcome"] != "success":
            raise GatewayError(out.get("sqlstate"), out.get("message"))
        value = out["value"]
        return value if isinstance(value, dict) else {"value": value}

    async def drain(self, timeout: float = 30.0) -> int:
        """Wait until every gateway call this port started has finished in its thread, and
        return how many were still running. Cancelling an awaiting coroutine (e.g. the R8
        `wait_for` deadline cancelling a B1 poll) does NOT stop its thread: the committed-call
        transaction keeps its session lock until the thread returns, and a following null-target
        R (`FOR UPDATE ... SKIP LOCKED`) would skip that session. Rows that act on the DB right
        after such a reply drain first, so they do not race that leftover transaction."""
        import asyncio

        pending = [e for e in self._threads if not e.is_set()]
        ok = await asyncio.to_thread(lambda: all(e.wait(timeout) for e in pending))
        assert ok, f"{len(pending)} gateway call(s) still running after {timeout} s"
        self._threads = {e for e in self._threads if not e.is_set()}
        return len(pending)


#: bounded absence window for the R4 contention proof: the loser's path from "entry" to
#: "boundary" is pure in-process simulator code (no I/O), so an unsafe guard reaches the
#: boundary within a few event-loop turns; 0.5 s is a generous bound, not a timing race.
CONTENTION_ABSENCE_SECONDS = 0.5


async def drive_slot_contention(c: Any, win: str, lose: str, timeout: float = 20) -> None:
    """The R4 deciding sequence (Codex CP0 v1r1 R4), shared by T16 and its simulator control.
    Precondition: `c.hold("entry")` and `c.hold("boundary")` were set and both book calls
    started. (1) BOTH contenders are proven inside `book` before either moves; (2) the winner
    is released to the check/write boundary and HELD there (it holds the slot guard); (3) the
    loser is released and must NOT reach the boundary while the winner is held there; (4) the
    winner is released to write. The caller awaits both calls and calls `c.release_all()` in
    `finally` (bounded cleanup)."""
    await asyncio.wait_for(asyncio.gather(c.reached("entry", win), c.reached("entry", lose)),
                           timeout)
    c.release("entry", win)
    await asyncio.wait_for(c.reached("boundary", win), timeout)
    c.release("entry", lose)
    try:
        await asyncio.wait_for(c.reached("boundary", lose), CONTENTION_ABSENCE_SECONDS)
    except TimeoutError:
        pass
    else:
        raise AssertionError("both contenders reached the slot check/write boundary at once")
    c.release("boundary", win)


class FakeClock:
    def __init__(self, start: datetime = datetime(2027, 3, 15, 13, 0, tzinfo=UTC)) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw: float) -> None:
        self.now = self.now + timedelta(**kw)


def auth(cred: str = "CRED-A", line: str = "LINE-A1") -> Any:
    from haloflow.m05.vb_booking import Auth

    return Auth(sha(TOKENS[cred]), line)


def service(inst: Any, sim: VbSchedulerSim, clock: FakeClock, worker: str = "w1",
            pause: Any = None) -> Any:
    from haloflow.m05.vb_booking import VoiceBookingService

    return VoiceBookingService(DbGateways(inst), sim, worker_id=worker, clock=clock, pause=pause)


def recovery(inst: Any, sim: VbSchedulerSim, clock: FakeClock, worker: str = "r1",
             pause: Any = None, clinic: str = CLINIC_A) -> Any:
    from haloflow.m05.vb_booking import RecoveryWorker

    return RecoveryWorker(DbGateways(inst), sim, worker_id=worker, clinic_id=clinic, clock=clock,
                          pause=pause)


def sweepers(inst: Any, sim: VbSchedulerSim, clock: FakeClock, worker: str = "s1",
             pause: Any = None, clinic: str = CLINIC_A) -> Any:
    from haloflow.m05.vb_booking import Sweepers

    return Sweepers(DbGateways(inst), sim, worker_id=worker, clinic_id=clinic, clock=clock,
                    pause=pause)


class WorkerKilled(BaseException):
    """Raised at a pause point to simulate the worker dying there (not caught as Exception)."""


class Pauses:
    """Test seam for `PAUSE_POINTS`: `kill(name)` dies there; `hold(name)` blocks there until
    `release(name)`; `on(name, fn)` runs a callback there. `seen` records every point reached."""

    def __init__(self) -> None:
        import asyncio

        self._asyncio = asyncio
        self.seen: list[str] = []
        self._kill: set[str] = set()
        self._hold: dict[str, Any] = {}
        self._reached: dict[str, Any] = {}
        self._on: dict[str, Any] = {}

    def kill(self, name: str) -> None:
        self._kill.add(name)

    def hold(self, name: str) -> None:
        self._hold[name] = self._asyncio.Event()
        self._reached[name] = self._asyncio.Event()

    def on(self, name: str, fn: Any) -> None:
        self._on[name] = fn

    async def reached(self, name: str) -> None:
        await self._reached[name].wait()

    def release(self, name: str) -> None:
        self._hold.pop(name).set()

    async def __call__(self, name: str) -> None:
        from haloflow.m05.vb_booking import PAUSE_POINTS

        assert name in PAUSE_POINTS, name
        self.seen.append(name)
        if name in self._on:
            result = self._on[name]()
            if hasattr(result, "__await__"):
                await result
        if name in self._kill:
            raise WorkerKilled(name)
        if name in self._hold:
            self._reached[name].set()
            await self._hold[name].wait()


# --- deciding checkers (each one has a live control in test_vb1_checkers_postgres.py) ----------

SESSION_COLS: Final = ("status", "active_op_id", "last_op_id", "failures", "end_requested",
                       "handoff_reasons", "handoff_done", "clinic_id")


def session_row(inst: Any, session_id: str) -> dict[str, Any]:
    rows = q(inst, "SELECT status, active_op_id::text, last_op_id::text, failures, end_requested,"
             " handoff_reasons, handoff_done, clinic_id FROM {schema}.m05_vb_call_sessions"
             " WHERE session_id = %s", (session_id,))
    assert len(rows) == 1, f"session {session_id} not found"
    return dict(zip(SESSION_COLS, rows[0], strict=True))


def assert_session(inst: Any, session_id: str, *, status: str, last_op: str | None = None,
                   failures: int | None = None, pending: frozenset[str] = frozenset()) -> None:
    row = session_row(inst, session_id)
    assert row["status"] == status, f"expected session status {status}, got {row['status']}"
    assert (row["active_op_id"] is None) == (status != "BOOKING"), \
        f"I7 violated: status {row['status']} with pointer {row['active_op_id']}"
    if last_op is not None:
        assert row["last_op_id"] == last_op, \
            f"expected last_op_id {last_op}, got {row['last_op_id']}"
    if failures is not None:
        assert row["failures"] == failures, f"expected failures {failures}, got {row['failures']}"
    got_pending = frozenset(row["handoff_reasons"]) - frozenset(row["handoff_done"])
    assert got_pending == pending, f"expected pending {sorted(pending)}, got {sorted(got_pending)}"


def items(inst: Any, session_id: str) -> set[tuple[str, str]]:
    return {(str(r[0]), str(r[1])) for r in q(
        inst, "SELECT reason, discriminator FROM {schema}.m05_vb_items WHERE session_id = %s",
        (session_id,))}


def assert_items(inst: Any, session_id: str, expected: set[tuple[str, str]]) -> None:
    got = items(inst, session_id)
    assert got == expected, f"expected items {sorted(expected)}, got {sorted(got)}"


def assert_i7_everywhere(inst: Any, *, no_pending: bool = False) -> None:
    """I7 on every session; each non-null pointer names a NON-terminal op of the same
    session (v1r6 A5.3); optionally no pending reasons anywhere (T48)."""
    rows = q(inst, "SELECT s.session_id::text, s.status, s.active_op_id::text, o.state,"
             " o.session_id::text, cardinality(ARRAY(SELECT unnest(s.handoff_reasons) EXCEPT"
             " SELECT unnest(s.handoff_done))) FROM {schema}.m05_vb_call_sessions s"
             " LEFT JOIN {schema}.m05_vb_operations o ON o.op_id = s.active_op_id")
    for sid, status, ptr, op_state, op_session, n_pending in rows:
        assert (ptr is None) == (status != "BOOKING"), f"I7 violated on {sid}: {status}/{ptr}"
        if ptr is not None:
            assert op_session == sid and op_state in ("INTENT", "WRITTEN", "UNKNOWN"), \
                f"pointer of {sid} names {op_state} op of {op_session}"
        if no_pending:
            assert n_pending == 0, f"session {sid} has {n_pending} pending reason(s)"


def op_row(inst: Any, op_id: str) -> dict[str, Any]:
    rows = q(inst, "SELECT state, appointment_ref, response_json, terminal_at, client_op_id"
             " FROM {schema}.m05_vb_operations WHERE op_id = %s", (op_id,))
    assert len(rows) == 1, f"operation {op_id} not found"
    return dict(zip(("state", "appointment_ref", "response_json", "terminal_at",
                     "client_op_id"), rows[0], strict=True))


def ops_of(inst: Any, session_id: str) -> list[dict[str, Any]]:
    rows = q(inst, "SELECT op_id::text FROM {schema}.m05_vb_operations WHERE session_id = %s"
             " ORDER BY created_at", (session_id,))
    return [{"op_id": r[0], **op_row(inst, r[0])} for r in rows]


RESPONSE_KEYS: Final = ("v", "kind", "op_id", "client_op_id", "retryable", "session_after",
                        "callback", "text")


CALLBACK: Final = "within one business day"  # clinic A's configured callback_text (seed)


#: v1r3 (Codex CP0 v1r2 R6): PINNED synthetic response texts, a finite set per branch and
#: callback state, owned by the tests and written independently of the implementation formatter
#: (vb_text). The implementation must produce exactly these bytes. This replaces the v1r2
#: keyword oracle, which accepted false booking claims / callback promises it did not list and
#: rejected negated wording. SYNTHETIC DRAFT ONLY: none of this is approved patient-facing
#: wording; real wording stays an owner decision before any live use.
#: Semantics the table encodes (A2, I3), branch by branch (v1r4, Codex CP0 v1r3 note):
#: only OP_BOOKED claims a booking. PENDING_STAFF (a staff item has committed) always promises
#: follow-up: with the clinic's configured callback text interpolated when `callback` is set,
#: or the no-time promise when `callback` is null (no configured time). OP_BOOKED adds the
#: callback sentence only when `callback` is set. A branch with no item (retryable (iv), F-fail
#: (ii) DECLINED / ABANDONED) promises nothing, whatever `callback` holds.
RETRY_TEXT: Final = {
    "OP_CONFLICT": "That time was just taken. I can look for other times.",
    "OP_REJECTED": "I couldn't book that time. I can look for other times.",
}
NOT_BOOKED_TEXT: Final = {
    "OP_UNRESOLVED": "I couldn't confirm whether that time was booked.",
    "OP_CONFLICT": "I couldn't book that time.",
    "OP_REJECTED": "I couldn't book that time.",
}
CALLBACK_SENTENCE: Final = "A staff member will call you back {callback}."
NO_TIME_SENTENCE: Final = "A staff member will call you back."
BOOKED_SENTENCE: Final = "You're booked with {provider} at {location}, {day} at {time}."
BOOKED_CALLBACK_SENTENCE: Final = "A staff member will also call you back {callback}."
#: session_after values on which the session holds a committed pending item (a promise is due)
PENDING_AFTER: Final = frozenset({"PENDING_STAFF"})
#: terminal session_after values of the F-fail (ii) branch: no item, so no promise
NO_ITEM_AFTER: Final = frozenset({"DECLINED", "ABANDONED"})


def expected_text(*, kind: str, retryable: bool, session_after: str, callback: str | None,
                  confirmation: dict[str, str] | None) -> str:
    """The pinned text for one response shape; AssertionError for a shape the table does not
    pin (so a new branch cannot slip past with unchecked wording)."""
    if kind == "OP_BOOKED":
        assert confirmation is not None, "OP_BOOKED needs the expected confirmation"
        local = datetime.fromisoformat(confirmation["start_local"])
        text = BOOKED_SENTENCE.format(
            provider=confirmation["provider_display"], location=confirmation["location_display"],
            day=f"{local:%A %B} {local.day}", time=f"{local:%H:%M}")
        if callback is not None:
            text += " " + BOOKED_CALLBACK_SENTENCE.format(callback=callback)
        return text
    if retryable:
        assert session_after == "VERIFIED" and callback is None and kind in RETRY_TEXT, \
            f"no pinned synthetic text for retryable {kind}/{session_after}/{callback!r}"
        return RETRY_TEXT[kind]
    assert kind in NOT_BOOKED_TEXT, f"no pinned synthetic text for {kind}"
    base = NOT_BOOKED_TEXT[kind]
    if session_after in PENDING_AFTER:
        if callback is not None:
            return f"{base} {CALLBACK_SENTENCE.format(callback=callback)}"
        return f"{base} {NO_TIME_SENTENCE}"  # clinic without callback_text (T25)
    assert session_after in NO_ITEM_AFTER and callback is None, \
        f"no pinned synthetic text for {kind}/{session_after}/{callback!r}"
    return base


def assert_op_response(body: str, *, kind: str, retryable: bool, session_after: str,
                       callback: str | None, op_id: str, client_op_id: str,
                       confirmation: dict[str, str] | None = None) -> dict[str, Any]:
    """v1r6 A2, exact values (Codex CP0 F4): fixed key order, canonical encoding, the actual
    op_id / client_op_id, the exact callback (the configured text or null), the exact PINNED
    synthetic text for every branch (`expected_text`, v1r3 R6), and for OP_BOOKED the exact
    read-back confirmation object."""
    from haloflow.m05.vb_text import CONFIRMATION_KEYS

    data = json.loads(body)
    keys = tuple(data)
    want_keys = RESPONSE_KEYS + (("confirmation",) if kind == "OP_BOOKED" else ())
    assert keys == want_keys, f"expected keys {want_keys}, got {keys}"
    assert body == json.dumps(data, ensure_ascii=True, separators=(",", ":")), \
        "response is not canonically encoded"
    assert (data["v"], data["kind"], data["retryable"], data["session_after"]) == (
        "vb1-r1", kind, retryable, session_after), \
        f"expected {(kind, retryable, session_after)}, got " \
        f"{(data['kind'], data['retryable'], data['session_after'])}"
    assert (data["op_id"], data["client_op_id"]) == (op_id, client_op_id), \
        f"expected ids {(op_id, client_op_id)}, got {(data['op_id'], data['client_op_id'])}"
    assert data["callback"] == callback, f"expected callback {callback!r}, got " \
        f"{data['callback']!r}"
    text = expected_text(kind=kind, retryable=retryable, session_after=session_after,
                         callback=callback, confirmation=confirmation)
    assert data["text"] == text, f"expected text {text!r}, got {data['text']!r}"
    if kind == "OP_BOOKED":
        assert confirmation is not None, "OP_BOOKED needs the expected confirmation"
        assert tuple(confirmation) == CONFIRMATION_KEYS
        assert data["confirmation"] == confirmation, \
            f"expected confirmation {confirmation}, got {data['confirmation']}"
        assert tuple(data["confirmation"]) == CONFIRMATION_KEYS, "confirmation key order"
    for banned in ("offers", "alternatives", "handle"):
        assert banned not in body, f"stored response carries {banned}"
    return data


def op_id_of(inst: Any, session_id: str, client_op_id: str) -> str:
    rows = q(inst, "SELECT op_id::text FROM {schema}.m05_vb_operations WHERE session_id = %s"
             " AND client_op_id = %s", (session_id, client_op_id))
    assert len(rows) == 1, f"no single operation {client_op_id} in {session_id}: {rows}"
    return str(rows[0][0])


def stored_response(inst: Any, op_id: str) -> str:
    rows = q(inst, "SELECT response_json FROM {schema}.m05_vb_operations WHERE op_id = %s",
             (op_id,))
    assert rows and rows[0][0] is not None, f"operation {op_id} has no stored response"
    return str(rows[0][0])


def counters(inst: Any, session_id: str, sim: Any) -> dict[str, Any]:
    """Everything a replay must not change (Codex CP0 F4): session row, every op row of the
    session, item set, observations, adapter call counts and appointments. v1r2 (Codex CP0
    v1r1 R7): ops and observations are compared as WHOLE rows (to_jsonb: lease owner/until,
    attempts, status ...), not a subset or a count."""
    return {"session": session_row(inst, session_id), "ops": ops_of(inst, session_id),
            "op_rows": [r[0] for r in q(inst, "SELECT to_jsonb(o)::text FROM"
                                        " {schema}.m05_vb_operations o WHERE session_id = %s"
                                        " ORDER BY op_id", (session_id,))],
            "items": sorted(items(inst, session_id)),
            "obs": [r[0] for r in q(inst, "SELECT to_jsonb(b)::text FROM"
                                    " {schema}.m05_vb_late_observations b WHERE session_id = %s"
                                    " ORDER BY obs_id", (session_id,))],
            "adapter": dict(sim.calls),
            "appointments": sorted(a.appointment_ref for c in sim.clinics
                                   for a in sim.active_appointments(c))}


# --- real database contention (Codex CP0 F5) -----------------------------------------------------


class RowLockBarrier:
    """An observable contention seam. The admin connection holds `SELECT ... FOR UPDATE` on one
    session row, so every gateway that locks that row first (v1r5 5.1: all session gateways)
    BLOCKS inside its own open transaction. `wait_for(n)` polls `pg_blocking_pids` until
    exactly n backends are blocked by the holder (bounded), which proves every contender
    reached the contested boundary. `release()` commits; PostgreSQL grants the row lock in
    queue order, so the contender that queued first commits first. Always use in try/finally
    (`close()` is idempotent)."""

    def __init__(self, inst: Any, session_id: str) -> None:
        self.conn = psycopg.connect(inst.ids.admin)
        self.pid = int(self.conn.execute("SELECT pg_backend_pid()").fetchone()[0])  # type: ignore[index]
        row = self.conn.execute(sql.SQL("SELECT 1 FROM {}.m05_vb_call_sessions WHERE session_id"
                                        " = %s FOR UPDATE").format(sql.Identifier(inst.schema)),
                                (session_id,)).fetchone()
        assert row is not None, f"barrier: session {session_id} not found"
        self.inst = inst

    def blocked(self) -> list[int]:
        """Backends blocked by the holder DIRECTLY OR TRANSITIVELY: the first waiter on a row
        lock waits on the holder, later waiters queue on the first waiter's tuple lock."""
        with psycopg.connect(self.inst.ids.admin, autocommit=True) as probe:
            rows = probe.execute("SELECT pid, pg_blocking_pids(pid) FROM pg_stat_activity"
                                 " WHERE cardinality(pg_blocking_pids(pid)) > 0"
                                 " ORDER BY query_start").fetchall()
        reached, changed = {self.pid}, True
        while changed:
            changed = False
            for pid, blockers in rows:
                if int(pid) not in reached and reached & {int(b) for b in blockers}:
                    reached.add(int(pid))
                    changed = True
        return [int(pid) for pid, _b in rows if int(pid) in reached - {self.pid}]

    async def wait_for(self, n: int, timeout: float = 20.0) -> list[int]:
        import asyncio

        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            pids = await asyncio.to_thread(self.blocked)
            if len(pids) >= n:
                assert len(pids) == n, f"barrier: {len(pids)} blocked, expected {n}"
                return pids
            assert loop.time() < deadline, f"barrier: only {len(pids)} of {n} blocked"
            await asyncio.sleep(0.05)

    def release(self) -> None:
        if not self.conn.closed:
            self.conn.commit()
            self.conn.close()

    close = release


async def settle(*tasks: Any, timeout: float = 30.0) -> list[Any]:
    """Await tasks with a bound; on timeout or error cancel every unfinished one (no task may
    outlive its test)."""
    import asyncio

    try:
        return list(await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True),
                                           timeout))
    finally:
        for t in tasks:
            if not t.done():
                t.cancel()


def owner_insert_session(inst: Any, status: str = "VERIFIED", clinic: str = CLINIC_A,
                         line: str = "LINE-A1", reasons: tuple[str, ...] = (),
                         done: tuple[str, ...] = ()) -> str:
    """Hand-built state for checker controls and storage rows (privileged setup only)."""
    import uuid

    sid = str(uuid.uuid4())
    terminal = status in ("BOOKED_VERIFIED", "PENDING_STAFF", "DECLINED", "REFUSED", "ABANDONED")
    out = as_role(inst, OWNER,
                  "INSERT INTO {schema}.m05_vb_call_sessions (session_id, clinic_id,"
                  " provider_call_id, line_id, status, patient_ref, handoff_reasons,"
                  " handoff_done, outcome_mode, opened_at, last_activity_at, finalized_at)"
                  " VALUES (%s, %s, %s, %s, %s, 'P1', %s, %s, %s, now(), now(), %s)",
                  (sid, clinic, f"call-{sid[:8]}", line, status, list(reasons), list(done),
                   "SIMULATED" if terminal else None, datetime.now(UTC) if terminal else None))
    assert out["outcome"] == "success", out
    return sid


def owner_insert_item(inst: Any, session_id: str, reason: str, discriminator: str = "",
                      appointment_ref: str | None = None, op_id: str | None = None) -> None:
    import uuid

    out = as_role(inst, OWNER,
                  "INSERT INTO {schema}.m05_vb_items (item_id, clinic_id, session_id, reason,"
                  " discriminator, appointment_ref, op_id, created_at) VALUES"
                  " (%s, %s, %s, %s, %s, %s, %s, now())",
                  (str(uuid.uuid4()), CLINIC_A, session_id, reason, discriminator,
                   appointment_ref, op_id))
    assert out["outcome"] == "success", out


__all__ = ["CLINIC_A", "CLINIC_B", "CRED_IDS", "LINES", "OWNER", "TOKENS", "VB1_TARGET",
           "Pauses", "VB1Install", "WorkerKilled", "as_role", "binding", "gw", "is_skeleton",
           "q", "seed_sql", "set_hook", "sha", "sim_clinics", "simulator", "t238_install",
           "vb1_catalog", "vb1_registry"]
