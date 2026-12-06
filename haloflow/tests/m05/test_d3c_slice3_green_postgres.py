"""Appointment verification D3c-3 GREEN v1r1: focused PostgreSQL regressions for Codex's GREEN v1
review (`codex_d3c3-green-v1-review.md`, F1-F3). Synthetic only.

F1 - the importer takes the SHARED E1 appointment row lock (the `_LOCK_KEY` protocol) before
any coverage / context / evidence read and holds it through the append and the ledger write.
Deterministic held-lock interleavings (`sa.held` / `sa.Waiter`, SA-TIME-1: polling observes a
lock wait, assertions never depend on timing). Each row first pins Codex's premise (the AV
context is already on the bound coverage version, so t155 is NOT called), and asserts the
blocked side is queued on the E1 appointment ROW (`queued_on`). Measured on the f3d53c1 source:
the evidence INSERT's foreign-key KEY SHARE lock on the parent appointment row already made
the importer queue on that row, but only AFTER its binding and coverage reads; so (a) returned
'applied' (cv2 evidence appended after cv3 committed) and is the discriminating row, while
(b)-(d) pin the serialization and freshness outcomes, which held on both sources.
  (a) a coverage replacement holds the row; the evidence import WAITS, then revalidates and
      refuses COVERAGE_UNKNOWN{coverage_replaced} with no evidence, ledger or identity effect;
  (b) the evidence import holds the row; the coverage replacement WAITS; the appended evidence
      is entirely the bound version's (coverage version, coverage id and member subject of cv2,
      never cv3's);
  (c) a staff apply prepared before the import WAITS behind the held import and is refused
      CONFLICT (evidence_high_water) - no staff evidence appended on a stale token;
  (d) a staff apply holds the row; the import WAITS, then applies on the same bound version.
F2 - missing / JSON-null / wrong-typed `source.source_id` and `source.source_version` are
      MALFORMED at the fixed pointer through the real gateway, with a durable terminal attempt,
      no identity / ledger / dispatch effect, and the corrected retry applies.
F3 - replaying a terminal refusal reserves nothing: two identical COVERAGE_UNKNOWN refusals leave
      no identity and no ledger row; the same source identity then binds to another
      appointment and applies.

GREEN v1r2 (Codex v1r1 review `codex_d3c3-green-v1r1-review.md`):
R1  - an existing-appointment import and an ordinary directory put on the same appointment
      follow ONE lock order (contact_state -> m05_appointments -> E1). Gated (an admin row lock
      on m05_appointments lines both gateways up), with and without contact_state locks: on
      5e538ff the import held the E1 row first and the pair deadlocked (the import caught it as
      DISPATCH_REFUSED{directory_refused}); corrected, the E1 row is free while both wait and
      both updates apply in order.
R2  - the DATA-05 schema-to-gateway matrix against REAL t196 / t218 responses: (a) the
      clinical-confirmation body condition equals the gateway's MALFORMED{channel} decision on
      every dim x channel x confirmation case, authority stays runtime; (b) a null reference is
      applied and recorded 'unavailable'; (c) real B / N / disposition / clarification /
      waiting packets validate and every one-field mutation is rejected; (d) the waiting
      success and the CONFLICT recovery validate, free text never echoes.

GREEN v1r3 (Codex v1r2 review `codex_d3c3-green-v1r2-review.md`, R1 enrollment freshness):
the first-put pending coverage must never replace coverage installed while the appointment
import waited. (a) importer-only: T1's enrolment + insurance commit while T2 waits on the
source-identity insert (wait captured before T1 commits); (b) ordinary directory: a directory
enrolment with present coverage commits while the import waits inside m05_directory_v4. On
2642db0 both sent pending over present; corrected, (a) re-reads existence after the importer
waits and (b) is caught by E1 under its row lock and redone without coverage.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import d3a_support as d
import d3c3_support as z
import d3c_support as c
import el1_support as el
import m02_support
import psycopg
import pytest
import sa_support as sa
import si_support as si
import test_d3c_slice1_postgres as s1
import test_d3c_slice3_postgres as t3
from psycopg import sql

pytestmark = pytest.mark.postgres

APPLY_FN = "m05_av_staff_apply"


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[z.D3C3Install]:
    yield from z.module_install(request, m02_ids, m05_reset, f"d3c3g:{request.node.name}")


@pytest.fixture
def baseline(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
             m05_reset: Any) -> Iterator[z.BaselineInstall]:
    yield from z.module_install_baseline(request, m02_ids, m05_reset,
                                         f"d3c3g-base:{request.node.name}")


def import_cmd(envelope: dict[str, Any]) -> dict[str, Any]:
    return c.actor_cmd(z.W_IMPORT, envelope=envelope,
                       idempotency_key=z.request_digest(envelope))


def evidence(aid: str, sid: str, **kw: Any) -> dict[str, Any]:
    kw.setdefault("coverage_id", f"COV-{aid}")
    return z.env("eligibility_evidence", z.evidence_fields(sid, **kw), appointment_id=aid,
                 source_id=sid)


def replace_coverage_cmd(inst: Any, ref: str, patient: str) -> dict[str, Any]:
    """The E1 coverage replacement (`el.put`'s command): a different payer AND member."""
    start = d.q(inst, "SELECT start_at FROM {s}.m05_el_appointments WHERE appointment_ref = %s",
                (ref,))[0][0]
    fields = si.appointment3(ref, patient, start, status="booked", department_tz=el.NY)
    fields["coverage"] = el.present(el.PRIORITY[1], member_id="M000555")
    return {"schema_version": 1, "op": "appointment_put", **fields,
            "attribution": sa.attribution(sa.W_DIRECTORY)}


def bound_identity(inst: Any, ref: str, cv: int) -> tuple[str, str]:
    """(coverage_id, subject) as av_append must record them for coverage version `cv`."""
    (row,) = d.q(inst, "SELECT {s}.av_coverage_id(cv.payer_id), a.patient_id::text || ':' ||"
                 " {s}.av_member_digest(a.appointment_ref, cv.member_id)"
                 " FROM {s}.m05_el_coverage AS cv JOIN {s}.m05_el_appointments AS a"
                 " ON a.appointment_ref = cv.appointment_ref"
                 " WHERE cv.appointment_ref = %s AND cv.coverage_version = %s", (ref, cv))
    return str(row[0]), str(row[1])


def emr_rows(inst: Any, ref: str) -> list[tuple[Any, ...]]:
    return [tuple(r) for r in d.q(
        inst, "SELECT coverage_version, coverage_id, subject, question_key FROM"
        " {s}.m05_av_evidence WHERE appointment_ref = %s AND lineage_key LIKE 'emr:%%'"
        " ORDER BY seq", (ref,))]


def staff_rows(inst: Any, ref: str) -> int:
    return int(d.q(inst, "SELECT count(*) FROM {s}.m05_av_evidence WHERE appointment_ref = %s"
                   " AND lineage_key LIKE 'staff:%%'", (ref,))[0][0])


def context_matches_binding(inst: Any, ref: str, aid: str) -> bool:
    """Codex's F1 premise: the latest AV context is ALREADY on the bound coverage version, so
    the importer skips t155 and its only route to the E1 row lock is its own `_LOCK_KEY`."""
    rows = d.q(inst, "SELECT coverage_version FROM {s}.m05_av_contexts WHERE appointment_ref"
                     " = %s ORDER BY revision DESC LIMIT 1", (ref,))
    bound = z.intake(inst, aid)
    return bool(rows and bound and int(rows[0][0]) == int(bound["coverage_version"]))


def queued_on(inst: Any, waiter: sa.Waiter) -> set[str]:
    """The relations whose ROW the blocked waiter is queued on: a backend waiting for a row
    lock holds the heavyweight tuple lock of that row while it waits for the holder's xid.
    The F1 rows assert the queue is the E1 appointment row (the shared key-row lock), not some
    other row both paths happen to touch (e.g. the m05_av_current stale flag)."""
    return {str(r[0]) for r in d.q(
        inst, "SELECT c.relname FROM pg_stat_activity AS a JOIN pg_locks AS l ON l.pid = a.pid"
        " JOIN pg_class AS c ON c.oid = l.relation WHERE a.application_name = %s"
        " AND l.locktype = 'tuple'", (waiter.name,))}


def apply_cmd(ref: str, key: str, token: Any, body: dict[str, Any], idem: str
              ) -> dict[str, Any]:
    return c.actor_cmd(c.ST1, appointment_ref=ref, obligation_key=key,
                       action="record_evidence", token=token, body=body,
                       idempotency_key=idem)


# --- F5 companion: the t218 runtime EXECUTE allowlist -------------------------------------------


T216_T218_HELPERS = ("av_emr_malformed", "av_emr_value_ok", "av_emr_is_int", "av_emr_text_ok",
                     "av_emr_validate", "av_emr_ref", "av_emr_workload", "av_emr_alert",
                     "av_emr_service", "av_emr_attempt", "av_documentation", "av_doc_scope",
                     "av_doc_key", "av_doc_live", "av_doc_history", "av_request",
                     "av_staff_indicator", "av_staff_packet", "av_request_d3c2",
                     "av_staff_indicator_d3c2", "av_staff_packet_d3c2")
T216_TABLES = ("m05_av_emr_declarations", "m05_av_emr_fields", "m05_av_emr_connectors",
               "m05_av_emr_identity", "m05_av_emr_intake", "m05_av_emr_orders",
               "m05_av_emr_imports", "m05_av_emr_attempts")


def test_d3c3_v1r1_f5_runtime_execute_allowlist_at_t218(install: Any, baseline: Any) -> None:
    """The t218 counterpart of retained G05f (whose frozen expectation IS the t208 set): runtime
    EXECUTE at t218 == the set CAPTURED from an installed t215 tenant, plus exactly the t217
    gateway, minus the t209 packet helper the t218 replacement no longer exposes (the renamed
    D3c-2 bodies keep owner-only EXECUTE); no t216 / t218 helper and no t216 table reachable."""
    base = c.execute_set(d.ready(baseline))
    assert ("av_staff_packet", "p_ref uuid, p_key text, p_occurrence integer") in base
    got = c.execute_set(d.ready(install))
    assert got - base == {(z.IMPORT_FN, "p_command jsonb")}, got - base
    assert base - got == {("av_staff_packet", "p_ref uuid, p_key text, p_occurrence integer")}
    for name, args in got:      # a same-named D3c-2 overload (av_doc_history(p_doc uuid, ...))
        assert name not in T216_T218_HELPERS or (name, args) in base, (name, args)
    assert ("av_doc_history", "p_ref uuid") not in got
    assert ("av_staff_packet_d3c2", "p_ref uuid, p_key text, p_occurrence integer") not in got
    for table in T216_TABLES:
        assert c.table_privilege(install, table) is False, table


# --- F1 ------------------------------------------------------------------------------------------


def test_d3c3_v1r1_f1a_coverage_replacement_first_import_waits_then_refuses(
        install: Any) -> None:
    inst, ref, patient = t3.arrange_imported(install, "APT-F1A", types=("M",),
                                             routing=t3.routing_m_only)
    assert z.el_appointment(inst, ref)["coverage_version"] == 2
    assert context_matches_binding(inst, ref, "APT-F1A")
    ev = evidence("APT-F1A", "EV-1")
    with sa.held(inst, "m05_directory_v4", replace_coverage_cmd(inst, ref, patient)) as got:
        assert got["outcome"] == "applied", got
        waiter = sa.Waiter(inst, z.IMPORT_FN, import_cmd(ev)).start_and_block()
        assert queued_on(inst, waiter) == {"m05_el_appointments"}
    out = waiter.join()
    assert (out["outcome"], out.get("detail")) == ("COVERAGE_UNKNOWN",
                                                   {"reason": "coverage_replaced"}), out
    assert z.el_appointment(inst, ref)["coverage_version"] == 3
    assert emr_rows(inst, ref) == []
    assert z.ledger(inst, "eligibility_evidence", "EV-1") == []
    assert z.identity(inst, "eligibility_evidence", "EV-1") == []
    (att,) = z.attempts(inst, z.request_digest(ev))
    assert (att["outcome"], att["terminal"]) == ("COVERAGE_UNKNOWN", True), att


def test_d3c3_v1r1_f1b_import_first_replacement_waits_evidence_is_one_version(
        install: Any) -> None:
    inst, ref, patient = t3.arrange_imported(install, "APT-F1B", types=("M",),
                                             routing=t3.routing_m_only)
    cv2 = bound_identity(inst, ref, 2)
    assert context_matches_binding(inst, ref, "APT-F1B")
    with sa.held(inst, z.IMPORT_FN, import_cmd(evidence("APT-F1B", "EV-1"))) as got:
        assert got["outcome"] == "applied", got
        waiter = sa.Waiter(inst, "m05_directory_v4",
                           replace_coverage_cmd(inst, ref, patient)).start_and_block()
        assert queued_on(inst, waiter) == {"m05_el_appointments"}
    assert waiter.join()["outcome"] == "applied"
    assert z.el_appointment(inst, ref)["coverage_version"] == 3
    cv3 = bound_identity(inst, ref, 3)
    assert cv3[0] != cv2[0] and cv3[1] != cv2[1]              # the versions are distinguishable
    ((cv, coverage_id, subject, _key),) = emr_rows(inst, ref)
    assert (cv, coverage_id, subject) == (2, *cv2)            # all of cv2, nothing of cv3


def test_d3c3_v1r1_f1c_stale_staff_apply_waits_behind_import_then_conflicts(
        install: Any) -> None:
    inst, ref, _p = t3.arrange_imported(install, "APT-F1C")
    k_b = s1.obligation_key(inst, ref, "B")
    prep = c.staff_prepare(inst, ref, k_b, "record_evidence")
    assert prep["outcome"] == "ok", prep
    body = s1.answer("covered", procedure_code="99213")
    assert context_matches_binding(inst, ref, "APT-F1C")
    with sa.held(inst, z.IMPORT_FN, import_cmd(evidence("APT-F1C", "EV-1"))) as got:
        assert got["outcome"] == "applied", got
        waiter = sa.Waiter(inst, APPLY_FN, apply_cmd(ref, k_b, prep["token"], body,
                                                     "idem-f1c")).start_and_block()
        assert queued_on(inst, waiter) == {"m05_el_appointments"}
    out = waiter.join()
    assert out["outcome"] == "CONFLICT", out
    assert "evidence_high_water" in out["conflict_fields"], out
    assert staff_rows(inst, ref) == 0
    assert len(emr_rows(inst, ref)) == 1
    fresh = c.staff_prepare(inst, ref, k_b, "record_evidence")    # a fresh token then applies
    assert c.staff_apply(inst, ref, k_b, "record_evidence", fresh["token"], body)["outcome"] \
        == "ok"
    assert staff_rows(inst, ref) == 1


def test_d3c3_v1r1_f1d_staff_apply_first_import_waits_then_applies(install: Any) -> None:
    inst, ref, _p = t3.arrange_imported(install, "APT-F1D")
    k_b = s1.obligation_key(inst, ref, "B")
    prep = c.staff_prepare(inst, ref, k_b, "record_evidence")
    body = s1.answer("covered", procedure_code="99213")
    cv2 = bound_identity(inst, ref, 2)
    assert context_matches_binding(inst, ref, "APT-F1D")
    with sa.held(inst, APPLY_FN, apply_cmd(ref, k_b, prep["token"], body, "idem-f1d")) as got:
        assert got["outcome"] == "ok", got
        waiter = sa.Waiter(inst, z.IMPORT_FN,
                           import_cmd(evidence("APT-F1D", "EV-1"))).start_and_block()
        assert queued_on(inst, waiter) == {"m05_el_appointments"}
    out = waiter.join()
    assert out["outcome"] == "applied", out
    assert staff_rows(inst, ref) == 1
    ((cv, coverage_id, subject, _key),) = emr_rows(inst, ref)
    assert (cv, coverage_id, subject) == (2, *cv2)


# --- v1r2 R1: appointment import vs ordinary directory put (lock order) -------------------------


@contextmanager
def row_held(inst: Any, table: str, ref: str) -> Iterator[None]:
    """FIXTURE gate: an admin transaction holding ONE row lock (no gateway logic), so the two
    real gateways can be lined up at the same point deterministically; commits on exit."""
    with psycopg.connect(inst.ids.admin) as conn, conn.transaction():
        conn.execute(sql.SQL("SELECT 1 FROM {}.{} WHERE appointment_ref = %s FOR UPDATE").format(
            sql.Identifier(inst.schema), sql.Identifier(table)), (ref,))
        yield


def e1_row_free(inst: Any, ref: str) -> bool:
    """Is the E1 appointment row lockable right now (NOWAIT probe, released immediately)?"""
    try:
        d.q(inst, "SELECT 1 FROM {s}.m05_el_appointments WHERE appointment_ref = %s"
                  " FOR UPDATE NOWAIT", (ref,))
    except psycopg.errors.LockNotAvailable:
        return False
    return True


def deadlocks(inst: Any) -> int:
    """pg_stat_database.deadlocks for this database (diagnostic only: reported in the failure
    message so an old-source run shows WHY the import was refused; never asserted, since the
    cumulative statistics are flushed asynchronously)."""
    return int(d.q(inst, "SELECT deadlocks FROM pg_stat_database"
                         " WHERE datname = current_database()")[0][0])


def settle(waiter: sa.Waiter) -> dict[str, Any]:
    """The waiter's result, or its database error as {'error': sqlstate, 'message': ...}."""
    try:
        return waiter.join()
    except psycopg.Error as error:
        return {"error": error.sqlstate, "message": error.diag.message_primary}


@pytest.mark.parametrize("with_contact", [False, True], ids=["no_contact", "contact_state"])
def test_d3c3_v1r2_r1_appointment_import_and_directory_put_follow_one_lock_order(
        install: Any, with_contact: bool) -> None:
    """Codex v1r1 R1. The ordinary directory put locks contact_state rows (sorted), then the
    m05_appointments row, then the E1 row (m05_el_intake put). Gate: hold the m05_appointments
    row; the ordinary put D queues on it (after its contact_state locks, if any); the existing-
    appointment import I then starts. On 5e538ff I takes the E1 row first (unconditional F1
    lock) and queues behind D on the contact_state/m05_appointments row, so releasing the gate
    lets D reach E1 and wait on I: a deadlock (D aborted 40P01, or I's dispatch caught as
    DISPATCH_REFUSED). Corrected, I takes no shared business-row lock before its directory
    dispatch: while both wait the E1 row is FREE, and both valid updates apply in order."""
    inst, ref, patient = t3.arrange_imported(install, "APT-R1")
    phones = [str(r[0]) for r in d.q(inst, "SELECT phone FROM {s}.m05_patient_contacts"
                                           " WHERE patient_id = %s", (patient,))]
    if with_contact and not phones:
        phones = [sa.fresh_phone()]
        got = sa.call(inst, "m05_directory_v4", sa.directory_cmd(
            "contact_put", phone=phones[0], patient_id=patient))
        assert got["outcome"] in ("applied", "existing"), got
    if not with_contact:                     # no contact_state lock in either lock set
        for phone in phones:
            got = sa.call(inst, "m05_directory_v4", sa.directory_cmd(
                "contact_remove", phone=phone, patient_id=patient))
            assert got["outcome"] == "applied", got
    assert bool(d.q(inst, "SELECT count(*) FROM {s}.m05_patient_contacts WHERE patient_id = %s",
                    (patient,))[0][0]) is with_contact
    start = d.q(inst, "SELECT start_at FROM {s}.m05_el_appointments WHERE appointment_ref = %s",
                (ref,))[0][0]
    d_start, i_start = z.now_z(5 * 86400), z.now_z(6 * 86400)
    d_cmd = {"schema_version": 1, "op": "appointment_put",
             **si.appointment3(ref, patient, d_start, status="booked", department_tz=el.NY),
             "attribution": sa.attribution(sa.W_DIRECTORY)}
    i_env = z.env("appointment", z.appointment_fields("APT-R1", patient, i_start),
                  appointment_id="APT-R1", source_id="APT-R1", version=2)
    assert start is not None and z.el_appointment(inst, ref)["coverage_version"] == 2
    queue = "m05_contact_state" if with_contact else "m05_appointments"
    before = deadlocks(inst)
    with row_held(inst, "m05_appointments", ref):
        w_dir = sa.Waiter(inst, "m05_directory_v4", d_cmd).start_and_block()
        assert queued_on(inst, w_dir) == {"m05_appointments"}
        w_imp = sa.Waiter(inst, z.IMPORT_FN, import_cmd(i_env)).start_and_block()
        assert queued_on(inst, w_imp) == {queue}
        free = e1_row_free(inst, ref)
    # settle BOTH sides before asserting, so a failing run records the actual cycle outcome
    dir_out, imp_out = settle(w_dir), settle(w_imp)
    seen = (dir_out, imp_out, f"deadlocks counted: {deadlocks(inst) - before}")
    assert dir_out == {"schema_version": 1, "outcome": "applied"}, seen
    assert (imp_out.get("outcome"), imp_out.get("detail", {}).get("dispatch")) == (
        "applied", "appointment_put"), seen
    assert free, "the import held the E1 row ahead of the directory put"
    # both applied, directory first then the import: the import's start is the final value
    assert d.q(inst, "SELECT start_at = %s::timestamptz FROM {s}.m05_appointments"
                     " WHERE appointment_ref = %s", (i_start, ref))[0][0] is True
    assert d.q(inst, "SELECT start_at = %s::timestamptz FROM {s}.m05_el_appointments"
                     " WHERE appointment_ref = %s", (i_start, ref))[0][0] is True
    assert z.el_appointment(inst, ref)["coverage_version"] == 2     # coverage untouched (W1d)
    assert sorted((r["source_version"], r["outcome"])
                  for r in z.ledger(inst, "appointment", "APT-R1")) == [(1, "applied"),
                                                                       (2, "applied")]


# --- v1r3 R1 freshness: the first-put enrolment decision vs concurrent enrolment ----------------


def ready_for_import(install: Any) -> Any:
    """`t3.arrange_imported`'s tenant preparation WITHOUT importing the appointment under test
    (it must still be absent when the race starts)."""
    inst = d.ready(install)
    d.set_policy(inst, c.policy_bundle(("M",)))
    assert d.outcome(t3.routing_m_only(inst)) == "applied"
    c.seed_staff(inst)
    return inst


def ungranted(inst: Any, waiter: sa.Waiter) -> set[str]:
    """The lock types the blocked waiter is queued for (a unique-index wait on an uncommitted
    conflicting row is a 'transactionid' wait on the inserting transaction)."""
    return {str(r[0]) for r in d.q(
        inst, "SELECT l.locktype FROM pg_stat_activity AS a JOIN pg_locks AS l ON l.pid = a.pid"
        " WHERE a.application_name = %s AND NOT l.granted", (waiter.name,))}


def test_d3c3_v1r3_r1_importer_enrolment_committed_during_identity_wait_is_seen(
        install: Any) -> None:
    """Codex v1r2 review R1, the exact T1/T2 sequence. T1 imports appointment A v1 (fresh
    enrolment, pending coverage v1) and keeps its transaction open. T2 imports A v2: A is not
    yet visible (its ownership read is false) and it queues on the source-identity insert T1
    holds - captured BEFORE T1 commits. In the same open T1 transaction A's insurance is
    imported (present coverage v2, importer binding v2); T1 commits. On 2642db0 T2 kept the
    pre-wait 'absent' result and sent coverage {state: pending}: E1 coverage v3 pending, the
    binding still named v2, evidence then refused coverage_replaced. Corrected, T2 re-reads
    existence after the importer waits and omits coverage (W1d)."""
    inst = ready_for_import(install)
    aid, patient = "APT-RACE", sa.new_id()
    start = z.now_z(3 * 86400)
    v1 = z.env("appointment", z.appointment_fields(aid, patient, start), appointment_id=aid,
               source_id=aid, version=1)
    v2 = z.env("appointment", z.appointment_fields(aid, patient, z.now_z(4 * 86400)),
               appointment_id=aid, source_id=aid, version=2)
    ins = z.env("insurance", z.insurance_fields(f"COV-{aid}"), appointment_id=aid,
                source_id=f"COV-{aid}")
    with sa.runtime_conn(inst) as t1, t1.transaction():
        got = z.imp_in(t1, inst, v1)
        assert (got["outcome"], got["detail"]["coverage_sent"]) == ("applied", True), got
        t2 = sa.Waiter(inst, z.IMPORT_FN, import_cmd(v2)).start_and_block()
        # the identity wait, before T1 commits: T2 is queued on T1's transaction and
        # nothing of A is committed yet
        assert ungranted(inst, t2) == {"transactionid"}, ungranted(inst, t2)
        assert z.identity(inst, "appointment", aid) == []
        assert d.q(inst, "SELECT count(*) FROM {s}.m05_el_appointments WHERE"
                         " appointment_ref = {s}.av_emr_ref(%s, %s)",
                   (inst.tenant_id, aid))[0][0] == 0
        got = z.imp_in(t1, inst, ins)
        assert got["outcome"] == "applied", got
    out = settle(t2)
    ref = z.appointment_ref_for(inst, aid)
    seen = (out, z.el_coverage(inst, ref), z.intake(inst, aid))
    assert out.get("outcome") == "applied", seen
    assert out["detail"]["coverage_sent"] is False, seen
    # final E1 coverage: still the insurance's present version 2 (no pending v3)
    assert z.el_appointment(inst, ref)["coverage_state"] == "present", seen
    assert z.el_appointment(inst, ref)["coverage_version"] == 2, seen
    assert [(r["coverage_version"], r["state"]) for r in z.el_coverage(inst, ref)] == [
        (1, "pending"), (2, "present")], seen
    # the importer insurance binding is unchanged and still matches E1
    bound = z.intake(inst, aid)
    assert bound is not None
    assert (bound["coverage_version"], bound["coverage_id"]) == (2, f"COV-{aid}"), bound
    # T2's own update applied (start moved), and both appointment versions are ledgered applied
    assert d.q(inst, "SELECT start_at > %s::timestamptz FROM {s}.m05_el_appointments"
                     " WHERE appointment_ref = %s", (start, ref))[0][0] is True
    assert sorted((r["source_version"], r["outcome"])
                  for r in z.ledger(inst, "appointment", aid)) == [(1, "applied"),
                                                                  (2, "applied")]
    # imported evidence on the bound coverage is usable
    z.av_setup_on(inst, ref, services=[s1.S1_CODED])
    s1.pass_(inst, ref)
    ev = z.imp(inst, evidence(aid, "EV-1"))
    assert ev["outcome"] == "applied", ev
    ((cv, coverage_id, subject, _key),) = emr_rows(inst, ref)
    assert (cv, coverage_id, subject) == (2, *bound_identity(inst, ref, 2))


def test_d3c3_v1r3_r1_ordinary_enrolment_while_import_waits_in_the_directory(
        install: Any) -> None:
    """The ordinary-directory enrolment interleaving (Codex v1r2 review R1, 'address or bound
    it with evidence'). An ordinary directory put enrols A with PRESENT coverage and holds its
    transaction. The import of A v1 starts: A is invisible at every importer read (ownership
    and the post-advisory re-read are both 'absent'), so it builds the first put with
    pending coverage and queues INSIDE the directory, on the m05_appointments row. The
    directory put commits. On 2642db0 the import's pending block then replaced the present
    coverage (E1 v2 pending). Corrected, E1 - under its row lock, inside the directory's own
    lock order - reports the row as existing (version != 1 after the put), the attempt rolls
    back to its savepoint and is redone without coverage: E1 keeps present v1, one coverage
    row, and the import applies with coverage_sent false."""
    inst = ready_for_import(install)
    aid, patient = "APT-DIR", sa.new_id()
    ref = str(d.q(inst, "SELECT {s}.av_emr_ref(%s, %s)", (inst.tenant_id, aid))[0][0])
    d_cmd = {"schema_version": 1, "op": "appointment_put",
             **si.appointment3(ref, patient, z.now_z(3 * 86400), status="booked",
                               department_tz=el.NY),
             "attribution": sa.attribution(sa.W_DIRECTORY)}
    d_cmd["coverage"] = el.present(el.PRIORITY[0], member_id="M000777")
    v1 = z.env("appointment", z.appointment_fields(aid, patient, z.now_z(4 * 86400)),
               appointment_id=aid, source_id=aid, version=1)
    with sa.held(inst, "m05_directory_v4", d_cmd) as got:
        assert got["outcome"] == "applied", got
        w_imp = sa.Waiter(inst, z.IMPORT_FN, import_cmd(v1)).start_and_block()
        assert ungranted(inst, w_imp) & {"transactionid", "tuple"}, ungranted(inst, w_imp)
        assert z.ledger(inst, "appointment", aid) == []        # not past the directory yet
    out = settle(w_imp)
    seen = (out, z.el_coverage(inst, ref))
    assert out.get("outcome") == "applied", seen
    assert out["detail"]["coverage_sent"] is False, seen
    assert z.el_appointment(inst, ref)["coverage_state"] == "present", seen
    assert [(r["coverage_version"], r["state"], r["member_id"])
            for r in z.el_coverage(inst, ref)] == [(1, "present", "M000777")], seen
    assert z.intake(inst, aid) is not None and z.appointment_ref_for(inst, aid) == ref
    assert [(r["source_version"], r["outcome"])
            for r in z.ledger(inst, "appointment", aid)] == [(1, "applied")]


# --- v1r2 R2: the DATA-05 schema-to-gateway matrix (the real gateway is the oracle) -------------


def valid(name: str, payload: Any) -> bool:
    import jsonschema

    from haloflow.m05.av_emr import SCHEMAS

    return bool(jsonschema.Draft202012Validator(SCHEMAS[name]).is_valid(payload))


def why(name: str, payload: Any) -> list[str]:
    """The validation errors (path: message), for assertion messages."""
    import jsonschema

    from haloflow.m05.av_emr import SCHEMAS

    return [f"{list(e.absolute_path)}: {e.message[:200]}"
            for e in jsonschema.Draft202012Validator(SCHEMAS[name]).iter_errors(payload)]


def apply_capture(inst: Any, ref: str, key: str, body: dict[str, Any], actor: str = c.ST1,
                  token: Any = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """(the command exactly as the staff service sends it, the gateway's response); a raised
    refusal is returned as {'raised': CODE}."""
    if token is None:
        token = c.staff_prepare(inst, ref, key, "record_evidence", actor)["token"]
    idem = str(uuid.uuid4())
    cmd = c.actor_cmd(actor, appointment_ref=ref, obligation_key=key, action="record_evidence",
                      token=token, body=body, idempotency_key=idem)
    try:
        out = c.staff_apply(inst, ref, key, "record_evidence", token, body, actor, idem)
    except psycopg.Error as error:
        out = {"raised": str(error.diag.message_primary).split(":")[0]}
    return cmd, out


CLINICAL = ("category", "procedure_code")
DIM_VALUES = {"category": "consult", "procedure_code": "99213", "site": "SITE1",
              "provider": s1.PROVIDER}


def test_d3c3_v1r2_r2a_clinical_confirmation_schema_equals_gateway(install: Any) -> None:
    """R2(a). Every dim x {patient_provided, emr_record} x clinic_confirmed {absent, false,
    true} through the REAL gateway: the schema rejects a command exactly when t196 refuses
    the body-only condition (MALFORMED naming `channel`). Actor authority stays a runtime
    check: the schema-valid confirmed body is FORBIDDEN for a read+act actor and applies for
    clinic_admin (ST4). Site / provider carry no condition."""
    inst, ref, k = s1.ambiguous_fixture(install)
    rows = []
    for dim in DIM_VALUES:
        for channel in ("patient_provided", "emr_record"):
            for confirmed in ("absent", False, True):
                body = {"kind": "clarification_answer", "dim": dim, "value": DIM_VALUES[dim],
                        "channel": channel, "observed_at": s1.at(-1)}
                if confirmed != "absent":
                    body["clinic_confirmed"] = confirmed
                cmd, out = apply_capture(inst, ref, k, body)
                refused = out.get("outcome") == "MALFORMED" and "channel" in out.get("fields", [])
                rows.append((dim, channel, confirmed, valid("record_evidence.request", cmd),
                             refused, out.get("outcome", out.get("raised"))))
    assert [r for r in rows if r[3] == r[4]] == [], rows        # schema-valid == not refused
    assert {r[:3] for r in rows if not r[3]} == {
        (dim, "patient_provided", conf) for dim in CLINICAL for conf in ("absent", False)}, rows
    assert {r[5] for r in rows if r[0] in CLINICAL and r[1] == "patient_provided"
            and r[2] is True} == {"FORBIDDEN"}, rows             # authority: runtime only
    body = {"kind": "clarification_answer", "dim": "procedure_code", "value": "99213",
            "channel": "patient_provided", "clinic_confirmed": True, "observed_at": s1.at(-1)}
    cmd, out = apply_capture(inst, ref, k, body, actor=c.ST4)
    assert valid("record_evidence.request", cmd) and out.get("outcome") == "ok", out
    assert valid("record_evidence.response", out), out
    assert c.staff_evidence(inst, ref)[-1]["content"]["clinic_confirmed_by"] == c.ST4
    pk = z.packet(inst, ref, k)                                   # the clarification packet
    assert pk["obligation_type"] == "clarification" and valid("packet.response", pk), pk


def test_d3c3_v1r2_r2b_null_reference_through_schema_and_gateway(install: Any) -> None:
    """R2(b) WRK-02. A JSON-null reference is a declared value: schema-valid on the answer and
    clarification variants and applied by the gateway, which records it as 'unavailable'; a
    string reference is recorded verbatim. Empty, over-long and non-string references are
    schema-invalid (deliberately stricter than the gateway's COALESCE; documented)."""
    inst, ref, _p, _rev = s1.setup(install)
    s1.pass_(inst, ref)
    k_n = s1.obligation_key(inst, ref, "N")
    answer = s1.answer("participating", provider=s1.PROVIDER)
    clar = {"kind": "clarification_answer", "dim": "site", "value": "SITE1",
            "channel": "patient_provided", "observed_at": s1.at(-1)}
    for body, recorded in (({**answer, "reference": None}, "unavailable"),
                           ({**answer, "reference": "REF-123"}, "REF-123"),
                           ({**clar, "reference": None}, "unavailable"),
                           (answer, "unavailable")):
        cmd, out = apply_capture(inst, ref, k_n, body)
        assert valid("record_evidence.request", cmd), body
        assert out.get("outcome") == "ok", (body, out)
        assert valid("record_evidence.response", out), out
        assert c.staff_evidence(inst, ref)[-1]["content"]["origin"]["reference"] == recorded
    for bad in ("", "R" * 129, 7, ["REF"]):
        cmd = c.actor_cmd(c.ST1, appointment_ref=ref, obligation_key=k_n,
                          action="record_evidence", token=c.staff_prepare(
                              inst, ref, k_n, "record_evidence")["token"],
                          body={**answer, "reference": bad}, idempotency_key="idem-r2b")
        assert not valid("record_evidence.request", cmd), bad


def test_d3c3_v1r2_r2d_waiting_success_and_conflict_recovery_validate(install: Any) -> None:
    """R2(d). Captured from the real gateway: an accepted contact with awaiting_reply=true
    returns state `waiting` (valid; `closed` for a record_evidence result is not), the waiting
    packet validates, and a stale-token apply returns the CONFLICT recovery (changed token
    fields, fresh packet and token, structured keys only) which validates as a refusal. Free
    text never appears in submitted_structured, and the schema rejects it there."""
    inst, ref, _p, _rev = s1.setup(install)
    s1.pass_(inst, ref)
    k_n = s1.obligation_key(inst, ref, "N")
    stale = c.staff_prepare(inst, ref, k_n, "record_evidence")
    assert valid("record_evidence.prepare", stale), why("record_evidence.prepare", stale)
    waiting = s1.contact("payer_phone", awaiting=True, waiting_reason="payer",
                         review_at=s1.at(3600))
    cmd, out = apply_capture(inst, ref, k_n, waiting)
    assert (out.get("outcome"), out.get("state"), out.get("covered")) == ("ok", "waiting", [])
    assert valid("record_evidence.request", cmd) and valid("record_evidence.response", out)
    assert not valid("record_evidence.response", {**out, "state": "closed"})
    pk = z.packet(inst, ref, k_n)
    assert pk["state"] == "waiting" and pk["waiting"]["reason"] == "payer" and pk["contacts"]
    assert valid("packet.response", pk), pk
    body = {**s1.answer("participating", provider=s1.PROVIDER), "reference": "QZX-REF-R2D",
            "limitations": "QZX-LIM-R2D"}
    _cmd, conflict = apply_capture(inst, ref, k_n, body, token=stale["token"])
    assert conflict.get("outcome") == "CONFLICT", conflict
    assert "QZX" not in json.dumps(conflict["submitted_structured"]), conflict
    assert conflict["submitted_structured"]["action"] == "record_evidence"
    assert valid("record_evidence.refusal", conflict), conflict
    assert not valid("record_evidence.response", conflict)
    for mutate in (lambda x: x["submitted_structured"].update(limitations="x"),
                   lambda x: x["submitted_structured"].update(reference="x"),
                   lambda x: x["submitted_structured"].update(reason="x"),
                   lambda x: x["submitted_structured"].pop("action"),
                   lambda x: x.pop("packet"), lambda x: x.pop("token"),
                   lambda x: x.update(conflict_fields=[]),
                   lambda x: x.update(conflict_fields=["not_a_token_field"]),
                   lambda x: x.update(outcome="MALFORMED"),
                   lambda x: x["packet"]["question"]["scope"].update(coverage_version=[]),
                   lambda x: x.update(extra=1)):
        bad = json.loads(json.dumps(conflict))
        mutate(bad)
        assert not valid("record_evidence.refusal", bad), bad


def packet_mutations(pk: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """One-field mutations of a REAL packet: every key of every nested object deleted (each
    is always emitted by the builder), an undeclared key added to every object, and Codex's
    v1r1 counterexamples. `labels` is a free label map; `question.scope` has optional keys
    with dependencies and is mutated separately."""
    out: list[tuple[str, dict[str, Any]]] = []

    def walk(node: Any, path: tuple[Any, ...]) -> None:
        if isinstance(node, dict):
            if path[-1:] not in (("labels",), ("scope",)):
                for key in node:
                    out.append((f"del {path + (key,)}", _mutated(pk, path, lambda n, k=key:
                                                                    n.pop(k))))
            if path[-1:] != ("labels",):
                out.append((f"add {path}", _mutated(pk, path, lambda n: n.update(zz_extra=1))))
            for key, value in node.items():
                walk(value, path + (key,))
        elif isinstance(node, list):
            for i, value in enumerate(node[:1]):
                walk(value, path + (i,))

    walk(pk, ())
    scope = pk["question"]["scope"]
    if "coverage_id" in scope:
        out.append(("scope without coverage_version", _mutated(
            pk, ("question", "scope"), lambda n: n.pop("coverage_version"))))
        out.append(("scope coverage_version=[]", _mutated(
            pk, ("question", "scope"), lambda n: n.update(coverage_version=[]))))
    out += [("codes [{code: [], confirmed: 'yes'}]", _mutated(
                pk, ("service",), lambda n: n.update(codes=[{"code": [], "confirmed": "yes"}]))),
            ("question {}", _mutated(pk, (), lambda n: n.update(question={}))),
            ("service {}", _mutated(pk, (), lambda n: n.update(service={}))),
            ("insurance {}", _mutated(pk, (), lambda n: n.update(insurance={})))]
    return out


def _mutated(pk: dict[str, Any], path: tuple[Any, ...], change: Any) -> dict[str, Any]:
    copy = json.loads(json.dumps(pk))
    node = copy
    for step in path:
        node = node[step]
    change(node)
    return copy


def nulled(pk: dict[str, Any]) -> dict[str, Any]:
    """The same packet with every builder-nullable value null (no matched service, no member,
    no question key / finding, no review time): still valid - nullable is not optional."""
    copy = json.loads(json.dumps(pk))
    copy["service"] = {"service_id": None, "category": None, "confirmed": None, "codes": [],
                       "service_date": None, "provider": None, "site": None}
    copy["insurance"].update(payer_id=None, member_last4=None)
    copy["question"].update(type=None, key=None, finding=None, adequacy=None, reason=None)
    copy["residual_question"].update(type=None, key=None, label=None)
    copy["waiting"]["review_at"] = None
    copy.update(why_required=None, owner=None, due=None)
    return copy


def test_d3c3_v1r2_r2c_real_packet_branches_and_one_field_mutations(install: Any) -> None:
    """R2(c). Real packets of the B (service scope + codes), N (provider/site scope) and
    disposition branches validate as packet.response and inside the prepare response; the
    all-nullable variant stays valid; every one-field mutation (each nested key deleted, an
    undeclared key added anywhere, Codex's scope / code / empty-object counterexamples) is
    rejected by BOTH packet.response and prepare."""
    inst, ref, _p, _rev = s1.setup(install, services=[s1.S1_CODED], settle_b=False)
    s1.pass_(inst, ref)
    packets: dict[str, dict[str, Any]] = {}
    for qtype in ("B", "N"):
        key = s1.obligation_key(inst, ref, qtype)
        prep = c.staff_prepare(inst, ref, key, "record_evidence")
        assert valid("record_evidence.prepare", prep), why("record_evidence.prepare", prep)
        packets[qtype] = z.packet(inst, ref, key)
    assert packets["B"]["service"]["codes"] == [{"code": "99213", "confirmed": True}]
    assert {"coverage_id", "coverage_version", "service_id"} <= set(
        packets["B"]["question"]["scope"])
    assert {"provider", "site"} <= set(packets["N"]["question"]["scope"])
    ref2, k_disp, _km = s1.negative_m_fixture_on(inst)
    prep = c.staff_prepare(inst, ref2, k_disp, "disposition")
    assert valid("record_evidence.prepare", prep), why("record_evidence.prepare", prep)
    packets["disposition"] = z.packet(inst, ref2, k_disp)
    assert packets["disposition"]["obligation_type"] == "disposition"
    counted = 0
    for name, pk in packets.items():
        assert valid("packet.response", pk), (name, why("packet.response", pk))
        assert valid("packet.response", nulled(pk)), (name, why("packet.response", nulled(pk)))
        base_prep = {"schema_version": 1, "outcome": "ok", "action": "record_evidence",
                     "token": prep["token"]}
        assert valid("record_evidence.prepare", {     # the positive control of the sweep
            **base_prep, "packet": {k: v for k, v in pk.items() if k != "outcome"}}), name
        for label, bad in packet_mutations(pk):
            assert not valid("packet.response", bad), (name, label)
            counted += 1
            if label == "del ('outcome',)":           # the response wrapper, not the packet
                continue
            body = {k: v for k, v in bad.items() if k != "outcome"}
            assert not valid("record_evidence.prepare", {**base_prep, "packet": body}), (
                name, label)
    print(f"R2c packet mutations rejected (packet.response; prepare also): {counted}")
    assert counted > 150, counted


# --- F2 ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("key", "how", "value"), [
    ("source_id", "omitted", None), ("source_id", "json_null", None),
    ("source_id", "wrong_type", 7),
    ("source_version", "omitted", None), ("source_version", "json_null", None),
    ("source_version", "wrong_type", "1")])
def test_d3c3_v1r1_f2_nested_source_fields_malformed_through_the_gateway(
        install: Any, key: str, how: str, value: Any) -> None:
    inst = d.ready(install)
    d.set_policy(inst, c.policy_bundle(("M",)))
    assert d.outcome(t3.routing_m_only(inst)) == "applied"
    ref, _p = z.import_appointment(inst, "APT-F2")
    identities = d.q(inst, "SELECT count(*) FROM {s}.m05_av_emr_identity")[0][0]
    ledger_rows = len(z.ledger(inst))
    services_before = z.services(inst, ref)
    good = z.env("order", z.order_fields("ORD-F2", category="consult"), appointment_id="APT-F2",
                 source_id="ORD-F2")
    bad = z.env("order", z.order_fields("ORD-F2", category="consult"), appointment_id="APT-F2",
                source_id="ORD-F2")
    if how == "omitted":
        del bad["source"][key]
    else:
        bad["source"][key] = value
    got = z.imp(inst, bad)
    assert (got["outcome"], got.get("detail")) == ("MALFORMED", {"path": f"/source/{key}"}), got
    (att,) = z.attempts(inst, z.request_digest(bad))
    assert (att["outcome"], att["terminal"], att["detail"]) == (
        "MALFORMED", True, {"path": f"/source/{key}"}), att
    assert d.q(inst, "SELECT count(*) FROM {s}.m05_av_emr_identity")[0][0] == identities
    assert len(z.ledger(inst)) == ledger_rows
    assert z.services(inst, ref) == services_before and z.staged_orders(inst, "APT-F2") == []
    assert z.imp(inst, bad)["outcome"] == "MALFORMED"              # replay: same, still nothing
    assert d.q(inst, "SELECT count(*) FROM {s}.m05_av_emr_identity")[0][0] == identities
    got = z.imp(inst, good)
    assert got["outcome"] == "applied", got                        # the corrected retry
    assert [o["order_id"] for o in z.staged_orders(inst, "APT-F2")] == ["ORD-F2"]


# --- F3 ------------------------------------------------------------------------------------------


def test_d3c3_v1r1_f3_replayed_refusal_reserves_nothing(install: Any) -> None:
    inst, ref_a, _p = t3.arrange_imported(install, "APT-F3A", types=("M",),
                                          routing=t3.routing_m_only)
    wrong = evidence("APT-F3A", "EV-X", coverage_id="COV-UNKNOWN")
    for n in (1, 2):
        got = z.imp(inst, wrong)
        assert (got["outcome"], got.get("detail")) == ("COVERAGE_UNKNOWN",
                                                       {"reason": "coverage_id"}), (n, got)
        assert z.identity(inst, "eligibility_evidence", "EV-X") == [], n
        assert z.ledger(inst, "eligibility_evidence", "EV-X") == [], n
    (att,) = z.attempts(inst, z.request_digest(wrong))
    assert (att["outcome"], att["terminal"], att["attempt_count"]) == ("COVERAGE_UNKNOWN", True,
                                                                       2), att
    ref_b, _pb = z.import_appointment(inst, "APT-F3B")
    z.av_setup_on(inst, ref_b, services=[s1.S1_CODED])
    got = z.imp(inst, evidence("APT-F3B", "EV-X"))                 # same identity, other appt
    assert got["outcome"] == "applied", got
    assert [r["appointment_id"] for r in z.identity(inst, "eligibility_evidence", "EV-X")] \
        == ["APT-F3B"]
    assert len(emr_rows(inst, ref_b)) == 1 and emr_rows(inst, ref_a) == []
