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
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import d3a_support as d
import d3c3_support as z
import d3c_support as c
import el1_support as el
import m02_support
import pytest
import sa_support as sa
import si_support as si
import test_d3c_slice1_postgres as s1
import test_d3c_slice3_postgres as t3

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
