"""B11 FB-A PostgreSQL support: a REAL tenant at the FB target (voice-vbc t254 + t255..t260),
eligibility cases seeded through the existing E1/E2/E3a paths, and the feedback service on a
composed tenant runtime. SYNTHETIC ONLY.

Contract: Work Session 2026-12-29 `claude_b11-feedback-architecture-test-plan-v1r4-2027-01-01.md`
(sections 1, 2, 4.1, 5, 6). Baseline main 0bc16a3.

PINNED INTERFACE (beyond `haloflow.m05.feedback` as pinned in test_fb_a_units.py):

  haloflow.synthetic.composition
    build_synthetic_registry(..., include_fb: bool = False)   t255..t260, chained on vbc_ops
    build_synthetic_catalog(..., include_fb: bool = False)    adds the FB statement keys
  haloflow.synthetic.profiles
    FB = "fb"; TARGETS[FB] == 260; registry(FB) / catalog(FB) == the voice-vbc flags + include_fb
  haloflow.m05.fb_units
    FB_TARGET = 260
    FB_TENANT_MIGRATIONS: ids t255_m05_fb_tables, t256_m05_el_case_view_v2,
        t257_m05_fb_review_due, t258_m05_fb_receipt_v1, t259_m05_fb_submit_v1,
        t260_m05_fb_execute_closure
    tables m05_fb_feedback, m05_fb_events (owner role; no runtime privileges)
    functions m05_el_case_view_v2(uuid) -> jsonb, m05_fb_review_due(timestamptz, text)
        -> timestamptz (immutable), m05_fb_receipt_v1(jsonb) -> jsonb,
        m05_fb_submit_v1(jsonb) -> jsonb; runtime EXECUTE only on view_v2, receipt, submit
  statement keys (fb_statements.py): "m05.el.case_view_v2", "m05.fb.receipt", "m05.fb.submit"
  haloflow.m05.feedback
    FeedbackService(gateway, *, signer: TokenSigner, app_version: str,
                    clock: Callable[[], datetime] | None = None)
      async render(ctx, item_id: uuid.UUID) -> Rendered(view: dict, token: str)
          one m05.el.case_view_v2 read; the token is minted from view["subject"] with the
          context's tenant_id / principal id and clock() as rendered_at
      async submit(ctx, body: object) -> dict  {"status": "received" | "replayed",
          "ack": "review_within_one_business_day" (category wrong) | "received"}
          refusals raise FeedbackRefused(code); after mark(): FeedbackCommitUnknown
  m05_el_case_view_v2(item) == m05_el_case_view(item) plus key "subject":
      {case_id, case_version, note_cutoff_seq, verification_id, attempt_id}
  m05_fb_feedback columns asserted here: feedback_id, staff_id, staff_role, submission_key,
      content_digest, category, comment, entry_point, screen, app_version, submitted_at,
      subject_label, workflow_type, workflow_step, reason_code, item_id, case_id,
      verification_id, attempt_id, note_cutoff_seq, context_state ('bound' | 'expired' |
      'none'), reference_state ('available' | 'unavailable' | 'none'), review_due_at,
      due_state ('scheduled' | 'no_zone' | NULL), status ('new')
  m05_fb_events columns: feedback_id, ord (1..5), seq, kind, class, reason, created_at
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import d3c3_support as z
import el3a_support as e3
import m02_support
import sa_support as sa
import vbc_support as vbc
from psycopg import sql

FB_TARGET: Final = 260
VBC_OPS_TARGET: Final = 254
SECRET: Final = bytes(range(32))
APP_VERSION: Final = "fb-a-test-build"
SUBMIT: Final = "m05.feedback.submit"
ELIGIBILITY_LABEL: Final = "Eligibility verification · Assessment result"

REF_COLS: Final = ("item_id", "case_id", "verification_id", "attempt_id", "note_cutoff_seq")
WORKFLOW_COLS: Final = ("workflow_type", "workflow_step", "reason_code")
FEEDBACK_COLS: Final = ("feedback_id", "staff_id", "staff_role", "submission_key",
                        "content_digest", "category", "comment", "entry_point", "screen",
                        "app_version", "submitted_at", "subject_label", *WORKFLOW_COLS,
                        *REF_COLS, "context_state", "reference_state", "review_due_at",
                        "due_state", "status")
EVENT_COLS: Final = ("feedback_id", "ord", "seq", "kind", "class", "reason", "created_at")


def fb_registry() -> Any:
    from haloflow.synthetic.composition import build_synthetic_registry

    return build_synthetic_registry(**z._flags(), include_d3c3=True,  # noqa: SLF001
                                    include_hx1=True, include_vb1=True, include_vbc=True,
                                    include_vbc_ops=True, include_fb=True)


def fb_catalog() -> Any:
    from haloflow.synthetic.composition import build_synthetic_catalog

    return build_synthetic_catalog(**z._flags(), include_d3c3=True,  # noqa: SLF001
                                   include_vb1=True, include_vbc=True, include_vbc_ops=True,
                                   include_fb=True)


class FbInstall(vbc.VbcOpsInstall):
    """A synthetic tenant PROVISIONED at the FB target (t260), with the voice-vbc fixtures."""

    @property
    def runtime_target(self) -> int:
        return FB_TARGET

    def runtime_registry(self) -> Any:
        return fb_registry()

    def runtime_catalog(self) -> Any:
        return fb_catalog()


def fresh(request: Any, ids: m02_support.Identities,
          reset: Callable[[tuple[str, str]], None], *, fb: bool = True,
          label: str = "") -> Iterator[Any]:
    """A fresh install per row (every PG row runs on its own database state). `fb=False` gives
    the voice-vbc install at t254 (the positive controls and the retained-upgrade source)."""
    tenant = m02_support.tenant_for(f"{request.module.__name__}:{label}:{request.node.name}")
    reset(tenant)
    try:
        inst = FbInstall(ids, tenant) if fb else vbc.VbcOpsInstall(ids, tenant)
        inst.profile = "athena-sim"
        inst.require()
        e3.ready(inst)
        yield inst
    finally:
        reset(tenant)


# --- eligibility subjects through the EXISTING E1/E2/E3a paths ----------------------------

def start() -> datetime:
    return datetime.now(UTC) + timedelta(days=10)


def el_item(inst: Any, cls: str = "inactive", reason: str = "coverage_inactive"
            ) -> tuple[str, uuid.UUID, str]:
    """One open eligibility case and item from an E2 booking settlement, applied. Returns
    (appointment_ref, item_id, verification_id)."""
    ref, _, vid = e3.payer(inst, start(), cls, reason)
    e3.drain(inst)
    (case,) = [c for c in e3.cases(inst, ref) if c["state"] == "open"]
    return ref, uuid.UUID(case["item_id"]), vid


SOURCE_SENTINEL: Final = "FBSRC-TXN-7731-NEVER-COPY"


def el_item_summary(inst: Any, plan: str = "Plan A", copay: str = "25.00"
                    ) -> tuple[str, uuid.UUID, str]:
    """v1r3 (FBA-R2/R3): an open case whose answer carries summary fields (so t121 / v2 show a
    NONEMPTY summary) and a source-only sentinel in txn_ref (never summarised, never copied)."""
    ref, _, vid = e3.payer(inst, start(), "inactive", "coverage_inactive",
                           payer_name="Synthetic Payer", plan=plan, copay=copay,
                           txn_ref=SOURCE_SENTINEL)
    e3.drain(inst)
    (case,) = [c for c in e3.cases(inst, ref) if c["state"] == "open"]
    return ref, uuid.UUID(case["item_id"]), vid


def close_case(inst: Any, item_id: uuid.UUID) -> None:
    """Close an open eligibility case through the EXISTING staff chain (StaffServiceV4
    claim_and_resolve, el_self_pay), on this install's runtime."""
    import sd_support as sd
    from el3b_support import Staff

    sd.prepare(inst)

    async def go() -> None:
        async with runtime(inst) as rt:
            staff = Staff(inst, rt)
            token = await staff.token(item_id)
            got = await staff.resolve(item_id, 1, "el_self_pay", token, kind="claim_and_resolve")
            assert got.outcome == "applied", got

    asyncio.run(go())


def view_v1(inst: Any, item_id: uuid.UUID) -> dict[str, Any]:
    return e3.view(inst, str(item_id))


def view_v2(inst: Any, item_id: uuid.UUID) -> dict[str, Any]:
    """t256 as the runtime role (its EXECUTE grant is part of what is tested)."""
    with sa.runtime_conn(inst) as conn, conn.transaction():
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (inst.tenant_id,))
        row = conn.execute(sql.SQL("SELECT {}.m05_el_case_view_v2(%s::uuid)").format(
            sql.Identifier(inst.schema)), (str(item_id),)).fetchone()
    assert row is not None
    return dict(row[0])


# --- staff standing (section 4.1 table) ---------------------------------------------------

STANDINGS: Final = {
    # name: (active, access, roles)
    "active-nothing": (True, (), ()),
    "act-without-read": (True, ("act",), ()),
    "read": (True, ("read",), ()),
    "act": (True, ("read", "act"), ()),
    "sup-no-act": (True, ("read",), ("supervisor",)),
    "sup-act": (True, ("read", "act"), ("supervisor",)),
    "sup-only": (True, (), ("supervisor",)),
    "admin-only": (True, (), ("clinic_admin",)),
    "admin-act": (True, ("read", "act"), ("clinic_admin",)),
    "everything": (True, ("read", "act"), ("supervisor", "clinic_admin")),
    "inactive": (False, ("read", "act"), ("supervisor", "clinic_admin")),
}
SUBMITS: Final = frozenset({"read", "act", "sup-no-act", "sup-act", "sup-only", "admin-only",
                            "admin-act", "everything"})


def staff(inst: Any, standing: str = "act") -> str:
    """A new staff member with the named standing. Access goes through the admin gateway; roles
    are fixture rows (the `ensure_admin` escape hatch pattern). Returns the staff id."""
    import staff_support as st

    active, access, roles = STANDINGS[standing]
    sid = str(uuid.uuid4())
    st.ensure_admin(inst)
    st.seed_staff(inst, sid, name=f"FB {standing}", access=access, active=True)
    for role in roles:
        grant_role(inst, sid, role)
    if not active:
        deactivate(inst, sid)
    return sid


def grant_role(inst: Any, sid: str, role: str) -> None:
    import staff_support as st

    st.admin_rows(inst, sql.SQL(
        "INSERT INTO {}.m01_staff_roles (staff_id, role, granted_by, granted_at)"
        " VALUES (%s, %s, 'fixture', clock_timestamp())").format(
            sql.Identifier(inst.schema)), (sid, role))


def remove_role(inst: Any, sid: str, role: str) -> None:
    import staff_support as st

    st.admin_rows(inst, sql.SQL("DELETE FROM {}.m01_staff_roles WHERE staff_id = %s AND role = %s"
                                ).format(sql.Identifier(inst.schema)), (sid, role))


def deactivate(inst: Any, sid: str) -> None:
    import staff_support as st

    st.admin_op(inst, st.admin_command("deactivate", sid))


def revoke(inst: Any, sid: str, access: str) -> None:
    import staff_support as st

    st.admin_op(inst, st.admin_command("revoke", sid, access=access))


# --- the feedback service on a composed runtime -------------------------------------------

@asynccontextmanager
async def runtime(inst: Any, *, pool_class: Any = None) -> AsyncIterator[Any]:
    """The tenant runtime on the install's own registry, catalogue and target (FbInstall: the
    FB ones, target 260; the t254 base: voice-vbc). `pool_class` swaps
    the pool for the lost-response rows (test_m05_service_postgres._faulting_pool)."""
    import service_support as sv

    from haloflow.m01.activation import ActivationPolicy
    from haloflow.m01.control_store import PsycopgControlStore
    from haloflow.m01.pool import TenantPool
    from haloflow.m01.runtime import TenantRuntimeDependencies, compose_tenant_runtime

    cls = pool_class or TenantPool
    pool = cls(inst.ids.logins[sa.RUNTIME], min_size=1, max_size=4)
    await pool.open()
    try:
        yield compose_tenant_runtime(
            TenantRuntimeDependencies(
                pool=pool, control_store=PsycopgControlStore(pool),
                migrator_connect=sv._factory(inst.ids.logins[sa.MIGRATOR]),  # noqa: SLF001
                provisioner_connect=sv._factory(  # noqa: SLF001
                    inst.ids.logins["haloflow_provisioner"])),
            registry=inst.runtime_registry(), catalog=inst.runtime_catalog(),
            supported_schema_versions=frozenset({inst.runtime_target}),
            activation_policy=ActivationPolicy.ENFORCE)
    finally:
        await pool.close()


class Clock:
    def __init__(self, now: datetime | None = None) -> None:
        self.now = now or datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.now


def service(rt: Any, *, secret: bytes = SECRET, clock: Clock | None = None,
            gateway: Any = None) -> Any:
    import haloflow.m05.feedback as fb

    return fb.FeedbackService(gateway or rt.gateway, signer=fb.TokenSigner(secret),
                              app_version=APP_VERSION, clock=clock)


async def ctx(rt: Any, inst: Any, sid: str, caps: frozenset[str] = frozenset({SUBMIT})) -> Any:
    """A TenantContext for `sid` with `caps`, resolved directly (bypassing the route: the SQL
    standing check is what decides in these rows)."""
    import service_support as sv

    return await sv.context(rt, inst, sid, caps)


def body(category: str = "works", comment: str | None = None, *, token: str | None = None,
         screen: str | None = None, key: str | None = None, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "category": category, "comment": comment,
        "entry_point": "contextual" if token is not None else "header",
        "screen": screen or ("el_item_view" if token is not None else "items_list"),
        "submission_key": key or str(uuid.uuid4())}
    if token is not None:
        out["subject_token"] = token
    out.update(extra)
    return out


FEEDBACK_LOGGERS: Final = ("haloflow.m05.feedback", "haloflow.synthetic.feedback_routes")


def enable_feedback_logs(caplog: Any) -> None:
    """v1r3 (FBA-R3): the M01 Alembic run disables loggers that existed before it
    (disable_existing_loggers); re-enable the feedback loggers, capture at DEBUG, and prove
    capture with a positive control at each logger before any absence assertion."""
    import logging

    caplog.set_level(logging.DEBUG)
    for name in FEEDBACK_LOGGERS:
        logger = logging.getLogger(name)
        logger.disabled = False
        logger.setLevel(logging.DEBUG)
        marker = f"FB-CAPTURE-CONTROL {name}"
        logger.debug(marker)
        assert marker in caplog.text, f"log capture is not active for {name}"


def refused(code: str, thunk: Callable[[], Any]) -> None:
    import haloflow.m05.feedback as fb

    try:
        thunk()
    except fb.FeedbackRefused as error:
        assert error.code == code, (error.code, code)
        return
    raise AssertionError(f"expected FeedbackRefused({code})")


def run(coro: Any) -> Any:
    return asyncio.run(coro)


# --- observation (admin connection, i.e. independent of the service's transaction) --------

def feedback(inst: Any, where: str = "true", params: Any = None) -> list[dict[str, Any]]:
    cols = sql.SQL(", ").join(sql.Identifier(c) for c in FEEDBACK_COLS)
    got = sa.admin(inst, sql.SQL("SELECT {} FROM {}.m05_fb_feedback WHERE " + where
                                 + " ORDER BY submitted_at, feedback_id").format(
                                     cols, sql.Identifier(inst.schema)), params)
    return [dict(zip(FEEDBACK_COLS, r, strict=True)) for r in got]


def events(inst: Any, feedback_id: Any) -> list[dict[str, Any]]:
    cols = sql.SQL(", ").join(sql.Identifier(c) for c in EVENT_COLS)
    got = sa.admin(inst, sql.SQL("SELECT {} FROM {}.m05_fb_events WHERE feedback_id = %s"
                                 " ORDER BY ord").format(cols, sql.Identifier(inst.schema)),
                   (feedback_id,))
    return [dict(zip(EVENT_COLS, r, strict=True)) for r in got]


def n_feedback(inst: Any) -> int:
    return int(sa.admin(inst, sql.SQL("SELECT count(*) FROM {}.m05_fb_feedback").format(
        sql.Identifier(inst.schema)))[0][0])


def n_events(inst: Any) -> int:
    return int(sa.admin(inst, sql.SQL("SELECT count(*) FROM {}.m05_fb_events").format(
        sql.Identifier(inst.schema)))[0][0])


def whole_rows(inst: Any, table: str, where: str = "true", params: Any = None
               ) -> list[dict[str, Any]]:
    """v1r3 (FBA-R3): COMPLETE rows as stored (to_jsonb of the whole row), so an extra column
    or a copied value is observed, never hidden by a projection."""
    got = sa.admin(inst, sql.SQL("SELECT to_jsonb(t) FROM {}.{} AS t WHERE " + where).format(
        sql.Identifier(inst.schema), sql.Identifier(table)), params)
    return [dict(r[0]) for r in got]


def clone_feedback(inst: Any, feedback_id: Any, **override: Any) -> None:
    """FIXTURE (escape hatch, admin connection; FBA-R3 storage-constraint rows): insert a copy
    of a stored feedback row with a new id and key and `override` applied. The database must
    refuse what the retention matrix forbids, whatever the service does."""
    import json

    patch = {"feedback_id": str(uuid.uuid4()), "submission_key": str(uuid.uuid4()), **override}
    s = sql.Identifier(inst.schema)
    sa.admin(inst, sql.SQL(
        "INSERT INTO {s}.m05_fb_feedback SELECT (pg_catalog.jsonb_populate_record("
        "NULL::{s}.m05_fb_feedback, pg_catalog.to_jsonb(t) || %s::jsonb)).*"
        " FROM {s}.m05_fb_feedback AS t WHERE t.feedback_id = %s").format(s=s),
        (json.dumps(patch, default=str), feedback_id))


def event_write_stages(inst: Any, feedback_id: Any, ord_: int, seq: int) -> dict[str, Any]:
    """FIXTURE (v1r4, FBA-R3a): one m05_fb_events row in ONE explicit transaction (admin
    connection), with the stages observed separately:
    inserted      - the INSERT statement itself succeeded;
    visible_in_tx - rows for (feedback_id, ord) seen INSIDE the transaction after the INSERT;
    stage         - "insert" (refused at the INSERT), "commit" (refused at COMMIT: the
                    deferred trigger) or "committed";
    sqlstate / message of the refusal (None when committed)."""
    import psycopg

    s = sql.Identifier(inst.schema)
    out: dict[str, Any] = {"inserted": False, "visible_in_tx": 0, "stage": "insert",
                           "sqlstate": None, "message": None}
    with psycopg.connect(inst.ids.admin) as conn:          # autocommit off: one transaction
        try:
            conn.execute(sql.SQL(
                "INSERT INTO {}.m05_fb_events (feedback_id, ord, seq, kind, class, reason,"
                " created_at) VALUES (%s, %s, %s, 'note_only', NULL, 'coverage_inactive',"
                " clock_timestamp())").format(s), (feedback_id, ord_, seq))
        except psycopg.Error as error:
            conn.rollback()
            return {**out, "sqlstate": error.sqlstate, "message": str(error)}
        out["inserted"] = True
        row = conn.execute(sql.SQL("SELECT count(*) FROM {}.m05_fb_events WHERE feedback_id"
                                   " = %s AND ord = %s").format(s), (feedback_id, ord_)).fetchone()
        out["visible_in_tx"] = int(row[0]) if row else 0
        try:
            conn.commit()
        except psycopg.Error as error:
            return {**out, "stage": "commit", "sqlstate": error.sqlstate, "message": str(error)}
    return {**out, "stage": "committed"}


SUBJECT_PREDICATES: Final = ("item_case", "attempt_verification", "verification_appointment",
                             "case_version", "cutoff")


def subject_truth(inst: Any, subject: dict[str, Any]) -> dict[str, bool]:
    """FIXTURE oracle (v1r4, FBA-R2a; Codex's probe query): each subject relation evaluated on
    the fixture's own eligibility rows (admin connection), independent of any FB code."""
    s = sql.Identifier(inst.schema)
    got = sa.admin(inst, sql.SQL(
        "SELECT c.item_id::text = %s, a.verification_id::text = %s,"
        " v.appointment_ref = c.appointment_ref, %s <= c.case_version,"
        " %s <= (SELECT max(n.seq) FROM {s}.m05_el_case_notes n WHERE n.case_id = c.case_id)"
        " FROM {s}.m05_el_cases c CROSS JOIN {s}.m05_el_verifications v"
        " CROSS JOIN {s}.m05_el_attempts a"
        " WHERE c.case_id = %s AND v.verification_id = %s AND a.attempt_id = %s").format(s=s),
        (subject["item_id"], subject["verification_id"], subject["case_version"],
         subject["note_cutoff_seq"], subject["case_id"], subject["verification_id"],
         subject["attempt_id"]))
    assert len(got) == 1, got
    return dict(zip(SUBJECT_PREDICATES, (bool(v) for v in got[0]), strict=True))


def all_fb_text(inst: Any) -> str:
    """Every row of every fb relation as text (the sentinel-absence oracle)."""
    out = []
    for table in ("m05_fb_feedback", "m05_fb_events"):
        out += [str(r[0]) for r in sa.admin(inst, sql.SQL(
            "SELECT to_jsonb(t)::text FROM {}.{} AS t").format(
                sql.Identifier(inst.schema), sql.Identifier(table)))]
    return "\n".join(out)


def case_notes(inst: Any, case_id: str) -> list[dict[str, Any]]:
    return e3.notes(inst, case_id)


def add_notes(inst: Any, case_id: str, n: int) -> list[int]:
    """FIXTURE (escape hatch, admin connection): append `n` applied note_only case events and
    their case notes to an existing case, exactly the shape the applier writes (an appointment
    reaches at most 3 notes through its booking / previsit / dayof verifications, and FBA-06
    needs more). Returns the new seqs."""
    s = sql.Identifier(inst.schema)
    ((ref, reason, coverage),) = sa.admin(inst, sql.SQL(
        "SELECT e.appointment_ref, e.reason, e.coverage_version FROM {}.m05_el_case_events e"
        " JOIN {}.m05_el_cases c ON c.appointment_ref = e.appointment_ref"
        " WHERE c.case_id = %s ORDER BY e.seq DESC LIMIT 1").format(s, s), (case_id,))
    out = []
    for _ in range(n):
        ((seq,),) = sa.admin(inst, sql.SQL(   # the key row's counter, as m05_el_settle does
            "UPDATE {}.m05_el_appointments SET next_seq = next_seq + 1,"
            " updated_at = clock_timestamp() WHERE appointment_ref = %s RETURNING next_seq - 1"
            ).format(s), (ref,))
        event = str(uuid.uuid4())
        sa.admin(inst, sql.SQL(
            "INSERT INTO {}.m05_el_case_events (event_id, appointment_ref, seq, coverage_version,"
            " kind, class, reason, created_at, applied_at, evidence_event_id, effect)"
            " VALUES (%s, %s, %s, %s, 'note_only', NULL, %s, clock_timestamp(),"
            " clock_timestamp(), %s, 'noted')").format(s),
            (event, ref, seq, coverage, reason, str(uuid.uuid4())))
        sa.admin(inst, sql.SQL(
            "INSERT INTO {}.m05_el_case_notes (note_id, case_id, case_event_id, seq, kind, class,"
            " reason, created_at) VALUES (%s, %s, %s, %s, 'note_only', NULL, %s,"
            " clock_timestamp())").format(s), (str(uuid.uuid4()), case_id, event, seq, reason))
        out.append(int(seq))
    return out
