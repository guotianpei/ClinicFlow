"""Appointment verification D3a — PostgreSQL 17 rows (RED BY DESIGN).

Each row provisions a fresh synthetic tenant at the D3a target in its body, so the intended
red cause is the missing D3a source: `build_synthetic_registry(include_d3a=...)` does not
exist (TypeError at provisioning, reported as "D3a test installation failed"), or
ModuleNotFoundError for a D3a module imported first. A04 is a CONTROL on existing code and
must pass now. Interface pins: the d3a_support docstring.

Sources: D3a test packet v1 (5a93c10a) + v1r1 delta (c65f2222), Codex clearance 03:39Z Nov 29:
- A25: two pre-existing runners both read g -> the loser gets stale_generation; older_instant
  is exercised separately by a caller that read the current generation.
- An older evaluation over genuinely newer inputs is requeued at the current instant.
- A34a: a grant lost before hand-off -> zero receipts, and its replay grants none.
  A34b: the original call was already handed off -> exactly one receipt, no second grant.
  Both against the receipt log, alongside A20a.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import d3a_support as d
import el2_support as e2
import m02_support
import pytest
import sa_support as sa

pytestmark = pytest.mark.postgres


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[d.D3AInstall]:
    yield from d.module_install(request, m02_ids, m05_reset, f"d3a:{request.node.name}")


@pytest.fixture
def e2_install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
               m05_reset: Any) -> Iterator[e2.EL2Install]:
    yield from e2.module_install(request, m02_ids, m05_reset, f"d3a-e2:{request.node.name}")


def at(seconds: float) -> str:
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=seconds)
    return base.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def setup(install: d.D3AInstall, **cov: Any) -> tuple[d.D3AInstall, str, str, int]:
    inst = d.ready(install)
    ref, _patient, rev = d.appointment(inst, **cov)
    return inst, ref, d.membership_key(inst, ref), rev


def claimed(inst: d.D3AInstall, ref: str, key: str, rev: int,
            worker: str = d.W1) -> tuple[str, int]:
    got = d.claim(inst, ref, key, rev, worker)
    assert d.outcome(got) == "inserted", got
    return str(got["attempt_id"]), int(got["lease_epoch"])


def assessed(inst: d.D3AInstall, ref: str) -> None:
    """A current published assessment (Codex 2026-11-29: the gate authorizes nothing without
    one; rows that authorize directly publish first)."""
    assert d.outcome(d.reassess(inst, ref, at(-5))) == "published"


def dispatched(inst: d.D3AInstall, ref: str, key: str, rev: int) -> tuple[str, int]:
    assessed(inst, ref)
    attempt, epoch = claimed(inst, ref, key, rev)
    assert d.outcome(d.authorize(inst, attempt, d.W1, epoch, rev)) == "authorized"
    return attempt, epoch


RESULT = {"class": "active", "reason": "coverage_active"}
OTHER = {"class": "inactive", "reason": "coverage_inactive"}


# --- A04 CONTROL ---------------------------------------------------------------------------

def test_d3a_a04_control_e2_v1_keys(e2_install: e2.EL2Install) -> None:
    inst = e2.ready(e2_install)
    ref, _ = e2.enrol(inst, e2.future(10))
    got = e2.due(inst)
    assert got["created"] == 1 and e2.own_verification(inst, ref, "booking")


# --- A01 tenancy ---------------------------------------------------------------------------

def test_d3a_a01a_foreign_ids_are_not_found(install: d.D3AInstall,
                                            m02_ids: m02_support.Identities,
                                            m05_reset: Any) -> None:
    inst, ref, key, rev = setup(install)
    attempt, epoch = claimed(inst, ref, key, rev)
    other = d.D3AInstall(m02_ids, m02_support.tenant_for("d3a:a01a:T2"))
    m05_reset(other.tenant)
    try:
        d.ready(other)
        assert d.outcome(d.claim(other, ref, key, rev, d.W2)) == "not_found"
        assert d.outcome(d.advise(other, ref, key)) == "not_found"
        assert d.outcome(d.authorize(other, attempt, d.W1, epoch, rev)) == "not_found"
        assert d.outcome(d.complete(other, attempt, d.W1, epoch, RESULT)) == "not_found"
        assert d.outcome(d.take_over(other, attempt, d.W2)) == "not_found"
        assert d.q(other, "SELECT count(*) FROM {s}.m05_av_attempts")[0][0] == 0
    finally:
        m05_reset(other.tenant)
    assert d.attempt_row(inst, attempt)[:3] == ("claimed", d.W1, epoch)


def test_d3a_a01b_identical_local_inputs_are_independent(
        install: d.D3AInstall, m02_ids: m02_support.Identities, m05_reset: Any) -> None:
    inst, ref, key, rev = setup(install)
    other = d.D3AInstall(m02_ids, m02_support.tenant_for("d3a:a01b:T2"))
    m05_reset(other.tenant)
    try:
        d.ready(other)
        ref2, _p, rev2 = d.appointment(other)
        key2 = d.membership_key(other, ref2)
        a = d.claim(inst, ref, key, rev, d.W1)
        b = d.claim(other, ref2, key2, rev2, d.W1)
        assert d.outcome(a) == d.outcome(b) == "inserted"
        ident = "SELECT operation_identity FROM {s}.m05_av_attempts"
        assert d.q(inst, ident) != d.q(other, ident)
        assert d.q(other, "SELECT count(*) FROM {s}.m05_av_attempts")[0][0] == 1
    finally:
        m05_reset(other.tenant)


# --- A02/A03/A09 advisory gate -------------------------------------------------------------

def _answered(inst: d.D3AInstall, ref: str, key: str, instant: str) -> None:
    assert d.outcome(d.append(inst, ref, question_key=key, lineage_key=f"emr:{ref}:1",
                              source_version=1, content=d.active_evidence(at(-3600)))) == \
        "appended"
    assert d.outcome(d.reassess(inst, ref, instant)) == "published"


def test_d3a_a02_complete_evidence_skips_every_trigger(install: d.D3AInstall) -> None:
    inst, ref, key, _rev = setup(install, )
    _answered(inst, ref, key, at(0))
    for name in ("booking", "previsit", "dayof"):
        e2.make_due(inst, ref, name)
    got = d.due_v2(inst)
    assert got["created"] == 0
    trig = e2.triggers(inst, ref)
    assert {t: trig[t][0] for t in trig} == {"booking": "skipped_assessed",
                                             "previsit": "skipped_assessed",
                                             "dayof": "skipped_assessed"}
    assert d.attempt_count(inst, ref) == 0


def test_d3a_a03_withdrawn_evidence_reopens_only_that_question(install: d.D3AInstall) -> None:
    inst, ref, key, _rev = setup(install)
    _answered(inst, ref, key, at(0))
    assert d.outcome(d.advise(inst, ref, key)) == "skip"
    withdrawn = {"value": {"kind": "withdrawn"}, "observed_at": at(-60),
                 "source_class": "emr", "environment": "simulated"}
    assert d.outcome(d.append(inst, ref, question_key=key, lineage_key=f"emr:{ref}:1",
                              source_version=2, content=withdrawn)) == "appended"
    assert d.outcome(d.reassess(inst, ref, at(1))) == "published"
    assert d.outcome(d.advise(inst, ref, key)) == "proceed"


def test_d3a_a09_awaiting_emr_until_deadline(install: d.D3AInstall) -> None:
    inst, ref, key, _rev = setup(install)
    d.q(inst, "UPDATE {s}.m05_av_contexts SET emr_check_deadline = clock_timestamp()"
        " + interval '1 hour' WHERE appointment_ref = %s", (ref,))
    assert d.advise(inst, ref, key)["reason"] == "awaiting_emr"
    d.q(inst, "UPDATE {s}.m05_av_contexts SET emr_check_deadline = clock_timestamp()"
        " - interval '1 second' WHERE appointment_ref = %s", (ref,))
    assert d.outcome(d.advise(inst, ref, key)) == "proceed"


# --- A06/A07/A08 context ------------------------------------------------------------------

def _reput(inst: d.D3AInstall, ref: str, patient: str, **fields: Any) -> None:
    import si_support as si
    cov = fields.pop("coverage", e2.el.present())
    body = si.appointment3(ref, patient, e2.future(4), department_tz=e2.NY, **fields)
    body["coverage"] = cov
    got = sa.call(inst, "m05_directory_v4", {"schema_version": 1, "op": "appointment_put",
                                             **body,
                                             "attribution": sa.attribution(sa.W_DIRECTORY)})
    assert got["outcome"] in ("applied", "existing"), got


def test_d3a_a06_provider_change_marks_stale_in_same_transaction(install: d.D3AInstall) -> None:
    inst = d.ready(install)
    ref, patient, rev = d.appointment(inst)
    key = d.membership_key(inst, ref)
    _answered(inst, ref, key, at(0))
    assert d.current(inst, ref)[2] is False
    _reput(inst, ref, patient, provider_ref="PROVIDER-2")
    with sa.runtime_conn(inst) as conn, conn.transaction():
        changed = d.gw_in(conn, inst, "m05_av_context_sync", appointment_ref=ref)
        assert d.outcome(changed) == "created" and int(changed["revision"]) == rev + 1
        snap = d.gw_in(conn, inst, "m05_av_inputs", appointment_ref=ref)
        assert snap["context_revision"] == rev + 1
    assert d.current(inst, ref)[2] is True


def test_d3a_a07_coverage_change_keeps_evidence_bound(install: d.D3AInstall) -> None:
    inst = d.ready(install)
    ref, patient, _rev = d.appointment(inst)
    key = d.membership_key(inst, ref)
    _answered(inst, ref, key, at(0))
    _reput(inst, ref, patient, coverage=e2.el.present(e2.el.PRIORITY[1]))
    assert d.outcome(d.sync(inst, ref)) == "created"
    bound = d.q(inst, "SELECT DISTINCT coverage_version FROM {s}.m05_av_evidence"
                " WHERE appointment_ref = %s", (ref,))
    assert bound == [(1,)]
    new_key = d.membership_key(inst, ref)
    assert new_key != key
    assert d.outcome(d.reassess(inst, ref, at(1))) == "published"
    assert d.outcome(d.advise(inst, ref, new_key)) == "proceed"


def test_d3a_a08_cosmetic_change_creates_no_revision(install: d.D3AInstall) -> None:
    inst, ref, _key, rev = setup(install)
    got = d.sync(inst, ref)
    assert d.outcome(got) == "unchanged" and int(got["revision"]) == rev


# --- A10-A17 evidence, projection, intake --------------------------------------------------

def test_d3a_a11_correction_supersedes_by_reference(install: d.D3AInstall) -> None:
    inst, ref, key, _rev = setup(install)
    for version in (1, 2):
        assert d.outcome(d.append(inst, ref, question_key=key, lineage_key=f"emr:{ref}:L",
                                  source_version=version,
                                  content=d.active_evidence(at(-version)))) == "appended"
    rows = d.q(inst, "SELECT source_version, supersedes IS NOT NULL FROM {s}.m05_av_evidence"
               " WHERE appointment_ref = %s ORDER BY source_version", (ref,))
    assert rows == [(1, False), (2, True)]


def test_d3a_a14_projection_once_and_replay_noop(install: d.D3AInstall) -> None:
    inst = d.ready(install)
    ref, _ = e2.enrol(inst, e2.future(10))
    d.sync(inst, ref)
    e2.due(inst)
    vb = e2.own_verification(inst, ref, "booking")
    e2.run(inst, vb, [e2.active_result(datetime.now(UTC))])
    lineage = f"e2:{inst.tenant_id}:{vb}"
    count = "SELECT count(*) FROM {s}.m05_av_evidence WHERE lineage_key = %s"
    assert d.q(inst, count, (lineage,))[0][0] == 1
    assert d.outcome(d.backfill(inst, 100)) in ("applied", "complete")
    assert d.q(inst, count, (lineage,))[0][0] == 1


def test_d3a_a16_lineage_conflict_keeps_earlier(install: d.D3AInstall) -> None:
    inst, ref, key, _rev = setup(install)
    first = d.active_evidence(at(-10))
    assert d.outcome(d.append(inst, ref, question_key=key, lineage_key="emr:X",
                              source_version=1, content=first)) == "appended"
    other = dict(first, observed_at=at(-5))
    assert d.outcome(d.append(inst, ref, question_key=key, lineage_key="emr:X",
                              source_version=1, content=other)) == "lineage_conflict"
    assert d.q(inst, "SELECT count(*) FROM {s}.m05_av_evidence WHERE lineage_key = 'emr:X'"
               )[0][0] == 1
    assert d.q(inst, "SELECT count(*) FROM {s}.m05_av_alerts WHERE code = 'lineage_conflict'"
               )[0][0] == 1


def test_d3a_a13_rows_reference_exact_revisions(install: d.D3AInstall) -> None:
    inst, ref, key, rev = setup(install)
    _answered(inst, ref, key, at(0))
    claimed(inst, ref, key, rev)
    assert d.q(inst, "SELECT count(*) FROM {s}.m05_av_assessments WHERE appointment_ref = %s"
               " AND (context_revision IS NULL OR coverage_versions IS NULL)", (ref,))[0][0] == 0
    assert d.q(inst, "SELECT context_revision FROM {s}.m05_av_attempts"
               " WHERE appointment_ref = %s", (ref,)) == [(rev,)]


def test_d3a_a15_backfill_resumes_idempotent_tenant_bounded(install: d.D3AInstall) -> None:
    inst = d.ready(install)
    vids = []
    for days in (10, 11, 12):
        ref, _ = e2.enrol(inst, e2.future(days))
        e2.due(inst)
        vid = e2.own_verification(inst, ref, "booking")
        e2.run(inst, vid, [e2.active_result(datetime.now(UTC))])
        vids.append(vid)
    d.q(inst, "DELETE FROM {s}.m05_av_evidence WHERE lineage_key LIKE 'e2:%%'")
    d.q(inst, "UPDATE {s}.m05_av_backfill_state SET high_water = NULL")
    first = d.backfill(inst, 1)
    assert first["processed"] == 1 and d.outcome(first) == "applied"
    rest = d.backfill(inst, 10)
    assert rest["processed"] == 2
    again = d.backfill(inst, 10)
    assert again["processed"] == 0 and d.outcome(again) == "complete"
    lineages = {r[0] for r in d.q(inst, "SELECT lineage_key FROM {s}.m05_av_evidence"
                                  " WHERE lineage_key LIKE 'e2:%%'")}
    assert lineages == {f"e2:{inst.tenant_id}:{v}" for v in vids}


# --- A05/A10/A12/A17 (red r1) --------------------------------------------------------------

def _policy_with_b(inst: d.D3AInstall) -> None:
    import d1_support as s1
    bundle = s1.base_bundle()
    bundle["templates"][0]["questions"].append({"type": "B", "requiredness": "required",
                                                "depends_on": ["M"]})
    d.set_policy(inst, bundle)


def _key(inst: d.D3AInstall, ref: str, qtype: str) -> str:
    got = d.gw(inst, "m05_av_questions", appointment_ref=ref)
    keys = [q["key"] for q in got["questions"] if q["type"] == qtype]
    assert len(keys) == 1, got
    return str(keys[0])


def test_d3a_a05_dependent_waits_and_inactive_premise_suppresses(
        install: d.D3AInstall) -> None:
    inst = d.ready(install)
    _policy_with_b(inst)
    ref, _p, _rev = d.appointment(inst)
    m_key, b_key = _key(inst, ref, "M"), _key(inst, ref, "B")
    assert d.outcome(d.reassess(inst, ref, at(0))) == "published"
    assert d.advise(inst, ref, b_key) == {"schema_version": 1, "outcome": "skip",
                                          "reason": "awaiting_prerequisite"}
    inactive = {"value": {"kind": "inactive"}, "observed_at": at(-60),
                "source_class": "emr", "environment": "simulated"}
    d.append(inst, ref, question_key=m_key, lineage_key=f"emr:{ref}:M", source_version=1,
             content=inactive)
    assert d.outcome(d.reassess(inst, ref, at(1))) == "published"
    assert d.advise(inst, ref, b_key) == {"schema_version": 1, "outcome": "skip",
                                          "reason": "premise_inactive"}


def _assessed_question(inst: d.D3AInstall, ref: str, key: str) -> dict[str, Any]:
    got = d.q(inst, "SELECT a.result FROM {s}.m05_av_assessments a JOIN {s}.m05_av_current c"
              " ON c.appointment_ref = a.appointment_ref AND c.assessment_revision = a.revision"
              " WHERE a.appointment_ref = %s", (ref,))
    assert len(got) == 1
    questions = [q for q in got[0][0]["questions"] if q["key"] == key]
    assert len(questions) == 1
    result: dict[str, Any] = questions[0]
    return result


def test_d3a_a10_same_scope_conflict_and_scope_separation(install: d.D3AInstall) -> None:
    inst, ref, key, _rev = setup(install)
    inactive = {"value": {"kind": "inactive"}, "observed_at": at(-30),
                "source_class": "payer", "environment": "simulated"}
    d.append(inst, ref, question_key=key, lineage_key="emr:A10:1", source_version=1,
             content=d.active_evidence(at(-60)))
    d.append(inst, ref, question_key=key, lineage_key="payer:A10:2", source_version=1,
             content=inactive)
    other = d.append(inst, ref, question_key=key, lineage_key="emr:A10:v2", source_version=1,
                     content=d.active_evidence(at(-10)), coverage_version=2)
    assert d.outcome(other) == "appended"
    assert d.outcome(d.reassess(inst, ref, at(0))) == "published"
    q = _assessed_question(inst, ref, key)
    assert (q["finding"], q["adequacy"]) == ("disputed", "conflicting")
    assert d.outcome(d.advise(inst, ref, key)) == "proceed"
    assert {"reason": "coverage_version_mismatch"}.items() <= next(
        r for r in q["rejected"] if r["evidence_id"].endswith("A10:v2")).items()


def test_d3a_a12_shared_upstream_counted_once(install: d.D3AInstall) -> None:
    inst = d.ready(install)
    ref, _ = e2.enrol(inst, e2.future(10))
    d.sync(inst, ref)
    key = d.membership_key(inst, ref)
    e2.due(inst)
    vb = e2.own_verification(inst, ref, "booking")
    e2.run(inst, vb, [e2.active_result(datetime.now(UTC))])
    upstream = d.q(inst, "SELECT content->>'upstream_txn' FROM {s}.m05_av_evidence"
                   " WHERE lineage_key = %s", (f"e2:{inst.tenant_id}:{vb}",))[0][0]
    assert upstream
    emr = dict(d.active_evidence(at(-30)), upstream_txn=upstream, origin="emr-sim")
    d.append(inst, ref, question_key=key, lineage_key=f"emr:{ref}:copy", source_version=1,
             content=emr)
    assert d.outcome(d.reassess(inst, ref, at(0))) == "published"
    q = _assessed_question(inst, ref, key)
    assert len(q["accepted"]) == 1 and len(q["linked_origins"]) == 2


def test_d3a_a17_added_in_version_preserved(install: d.D3AInstall) -> None:
    inst, ref, _key, _rev = setup(install)
    s1 = {"service_id": "S1", "category": "consult", "confirmed": True}
    s2 = {"service_id": "S2", "category": "procedure", "confirmed": True}
    for version, services in ((1, [s1]), (2, [s1, s2]), (3, [s1]), (4, [s1, s2])):
        assert d.outcome(d.services_put(inst, ref, version, services)) == "applied"
        d.sync(inst, ref)
    rows = d.q(inst, "SELECT intake_version, services FROM {s}.m05_av_contexts"
               " WHERE appointment_ref = %s AND intake_version IS NOT NULL"
               " ORDER BY revision", (ref,))
    added = [{s["service_id"]: s["added_in_version"] for s in svcs} for _v, svcs in rows]
    assert added == [{"S1": 1}, {"S1": 1, "S2": 2}, {"S1": 1}, {"S1": 1, "S2": 4}]


# --- A18/A25/A33/A35/A36 publication -------------------------------------------------------

def test_d3a_a18_stale_inputs_discarded_and_requeued(install: d.D3AInstall) -> None:
    inst, ref, key, _rev = setup(install)
    snap_old = d.snapshot(inst, ref)
    d.append(inst, ref, question_key=key, lineage_key="emr:A18", source_version=1,
             content=d.active_evidence(at(-60)))
    old = d.publish(inst, ref, d.evaluate(snap_old, at(5)), fingerprint=snap_old["fingerprint"],
                    instant=at(5), generation=int(snap_old["generation"]))
    assert d.outcome(old) == "discarded_stale_inputs" and old["requeue_instant"] is not None
    assert d.outcome(d.reassess(inst, ref, at(6))) == "published"
    assert d.current(inst, ref)[2] is False


def test_d3a_a25_stale_generation_and_older_instant(install: d.D3AInstall) -> None:
    inst, ref, _key, _rev = setup(install)
    snap = d.snapshot(inst, ref)
    g = int(snap["generation"])
    t1, t2 = at(10), at(20)
    # Two pre-existing runners both read g: the first publishes, the loser is stale_generation.
    win = d.publish(inst, ref, d.evaluate(snap, t2), fingerprint=snap["fingerprint"],
                    instant=t2, generation=g)
    lose = d.publish(inst, ref, d.evaluate(snap, t1), fingerprint=snap["fingerprint"],
                     instant=t1, generation=g)
    assert (d.outcome(win), d.outcome(lose)) == ("published", "discarded_stale_generation")
    # older_instant separately: a caller that read the current generation, earlier instant.
    snap2 = d.snapshot(inst, ref)
    older = d.publish(inst, ref, d.evaluate(snap2, t1), fingerprint=snap2["fingerprint"],
                      instant=t1, generation=int(snap2["generation"]))
    assert d.outcome(older) == "discarded_older_instant" and older["requeue_instant"] is None
    assert d.current(inst, ref)[1] == g + 1


def test_d3a_a25b_older_evaluation_with_newer_inputs_requeues_at_current(
        install: d.D3AInstall) -> None:
    inst, ref, key, _rev = setup(install)
    t2 = at(20)
    assert d.outcome(d.reassess(inst, ref, t2)) == "published"
    d.append(inst, ref, question_key=key, lineage_key="emr:A25b", source_version=1,
             content=d.active_evidence(at(-60)))
    snap = d.snapshot(inst, ref)
    got = d.publish(inst, ref, d.evaluate(snap, at(10)), fingerprint=snap["fingerprint"],
                    instant=at(10), generation=int(snap["generation"]))
    assert d.outcome(got) == "discarded_older_instant"
    assert got["requeue_instant"] == t2
    assert d.outcome(d.reassess(inst, ref, t2)) == "published"
    assert d.current(inst, ref)[2] is False


def test_d3a_a33_duplicate_timer(install: d.D3AInstall) -> None:
    inst, ref, _key, _rev = setup(install)
    snap = d.snapshot(inst, ref)
    g, t = int(snap["generation"]), at(30)
    first = d.publish(inst, ref, d.evaluate(snap, t), fingerprint=snap["fingerprint"],
                      instant=t, generation=g)
    second = d.publish(inst, ref, d.evaluate(snap, t), fingerprint=snap["fingerprint"],
                       instant=t, generation=g)
    assert (d.outcome(first), d.outcome(second)) == ("published", "discarded_stale_generation")
    revisions = d.q(inst, "SELECT count(*) FROM {s}.m05_av_assessments"
                    " WHERE appointment_ref = %s", (ref,))[0][0]
    assert d.outcome(d.reassess(inst, ref, t)) == "already_current"
    assert d.q(inst, "SELECT count(*) FROM {s}.m05_av_assessments WHERE appointment_ref = %s",
               (ref,))[0][0] == revisions
    assert d.current(inst, ref)[1] == g + 1

    def corrupt(assessment: dict[str, Any]) -> None:
        assessment["follow_up"] = "fault-injected"

    bad = d.reassess(inst, ref, t, mutate=corrupt)
    assert d.outcome(bad) == "nondeterministic_result"
    assert d.current(inst, ref)[1] == g + 1
    assert d.q(inst, "SELECT count(*) FROM {s}.m05_av_alerts"
               " WHERE code = 'nondeterministic_result'")[0][0] == 1


def test_d3a_a35_equal_instant_new_evidence_publishes(install: d.D3AInstall) -> None:
    inst, ref, key, _rev = setup(install)
    t = at(40)
    assert d.outcome(d.reassess(inst, ref, t)) == "published"
    g = d.current(inst, ref)[1]
    d.append(inst, ref, question_key=key, lineage_key="emr:A35", source_version=1,
             content=d.active_evidence(at(-60)))
    assert d.current(inst, ref)[2] is True
    assert d.outcome(d.reassess(inst, ref, t)) == "published"
    assert d.current(inst, ref)[1:3] == (g + 1, False)
    assert d.outcome(d.advise(inst, ref, key)) == "skip"


def test_d3a_a36_stale_generation_with_changed_inputs(install: d.D3AInstall) -> None:
    inst, ref, key, _rev = setup(install)
    snap_y = d.snapshot(inst, ref)
    assert d.outcome(d.reassess(inst, ref, at(50))) == "published"
    d.append(inst, ref, question_key=key, lineage_key="emr:A36", source_version=1,
             content=d.active_evidence(at(-60)))
    y = d.publish(inst, ref, d.evaluate(snap_y, at(50)), fingerprint=snap_y["fingerprint"],
                  instant=at(50), generation=int(snap_y["generation"]))
    assert d.outcome(y) == "discarded_stale_inputs"
    assert d.outcome(d.reassess(inst, ref, y["requeue_instant"])) == "published"
    assert d.outcome(d.advise(inst, ref, key)) == "skip"


# --- A19/A20a/A21/A34 worker and receipts --------------------------------------------------

async def _worker_run(inst: d.D3AInstall, port: d.ReceiptPort, ref: str, key: str,
                      worker_id: str) -> Any:
    mod = d.worker_module()
    async with d.worker_runtime(inst) as (service, context):
        worker = mod.AppointmentVerificationWorker(service, port, worker_id=worker_id)
        try:
            return await worker.run_question(context, ref, key)
        except e2.Crash:
            return "crashed"


def test_d3a_a19_two_workers_one_inserts_one_joins(install: d.D3AInstall) -> None:
    """Two real sessions overlap on the conflicting uncommitted row: W1's claim is held
    open while W2 claims (W2 must block, then join). The observed joiner is driven first
    (zero receipts), then the observed owner (exactly one receipt, for the shared id)."""
    inst, ref, key, rev = setup(install)
    held = threading.Event()
    release = threading.Event()
    results: dict[str, dict[str, Any]] = {}
    w2_started: list[float] = []
    w2_done: list[float] = []

    def owner() -> None:
        with sa.runtime_conn(inst) as conn, conn.transaction():
            results[d.W1] = d.gw_in(conn, inst, "m05_av_claim", appointment_ref=ref,
                                    question_key=key, context_revision=rev,
                                    operation_ref=d.MEMBERSHIP_OP, request_digest="0" * 64,
                                    worker=d.W1)
            held.set()
            release.wait(10)

    def joiner() -> None:
        held.wait(10)
        import time
        w2_started.append(time.monotonic())
        results[d.W2] = d.claim(inst, ref, key, rev, d.W2)
        w2_done.append(time.monotonic())

    t1 = threading.Thread(target=owner)
    t2 = threading.Thread(target=joiner)
    t1.start()
    t2.start()
    held.wait(10)
    import time
    time.sleep(1.0)
    assert not w2_done, "W2 did not block on W1's uncommitted claim"
    release.set()
    t1.join(15)
    t2.join(15)
    assert d.outcome(results[d.W1]) == "inserted"
    assert d.outcome(results[d.W2]) == "joined"
    assert results[d.W2]["attempt_id"] == results[d.W1]["attempt_id"]
    assert w2_done[0] - w2_started[0] >= 0.9
    assert d.attempt_count(inst, ref) == 1
    shared = str(results[d.W1]["attempt_id"])
    port = d.ReceiptPort()
    assert asyncio.run(_worker_run(inst, port, ref, key, d.W2)) is not None
    assert port.receipts == []                 # the joiner never dispatches
    asyncio.run(_worker_run(inst, port, ref, key, d.W1))
    assert port.receipts == [shared]           # the owner sends exactly once, the shared id


def test_d3a_a20a_crash_before_port_never_resends(install: d.D3AInstall) -> None:
    inst, ref, key, _rev = setup(install)
    port = d.ReceiptPort(crash_before=1)
    assert asyncio.run(_worker_run(inst, port, ref, key, d.W1)) == "crashed"
    (attempt,) = [r[0] for r in d.q(inst, "SELECT attempt_id::text FROM {s}.m05_av_attempts"
                                    " WHERE appointment_ref = %s", (ref,))]
    assert d.attempt_row(inst, attempt)[0] == "dispatched"
    d.expire_lease(inst, attempt)
    port2 = d.ReceiptPort()
    asyncio.run(_worker_run(inst, port2, ref, key, d.W2))
    row = d.attempt_row(inst, attempt)
    assert row[1:3] == (d.W2, 2)
    assert attempt not in port.receipts and attempt not in port2.receipts
    assert len(port.receipts) + len(port2.receipts) <= 1


def test_d3a_a21_duplicate_work_needs_new_justified_need(install: d.D3AInstall) -> None:
    inst, ref, key, rev = setup(install)
    attempt, epoch = dispatched(inst, ref, key, rev)
    assert d.outcome(d.complete(inst, attempt, d.W1, epoch, RESULT)) == "settled"
    assert d.outcome(d.complete(inst, attempt, d.W1, epoch, RESULT)) == "already_settled"
    assert d.outcome(d.reassess(inst, ref, at(60))) == "published"
    # (b) no new justified need: advise skips; a forced claim + authorize is cancelled.
    assert d.advise(inst, ref, key) == {"schema_version": 1, "outcome": "skip",
                                        "reason": "adequate_evidence"}
    forced, f_epoch = claimed(inst, ref, key, rev, d.W2)
    got = d.authorize(inst, forced, d.W2, f_epoch, rev)
    assert (d.outcome(got), got["reason"]) == ("cancelled", "question_closed")
    port = d.ReceiptPort()
    asyncio.run(_worker_run(inst, port, ref, key, d.W2))
    assert port.receipts == []
    # (c) control: a context change opens the question -> one new receipt.
    d.q(inst, "UPDATE {s}.m05_el_coverage SET member_id = 'M000009'"
        " WHERE appointment_ref = %s", (ref,))
    assert d.outcome(d.sync(inst, ref)) == "created"
    asyncio.run(_worker_run(inst, port, ref, key, d.W2))
    assert len(port.receipts) == 1


def test_d3a_a34a_grant_lost_before_handoff(install: d.D3AInstall) -> None:
    inst, ref, key, rev = setup(install)
    assessed(inst, ref)
    attempt, epoch = claimed(inst, ref, key, rev)
    assert d.outcome(d.authorize(inst, attempt, d.W1, epoch, rev)) == "authorized"
    # The response is discarded before anything reached the transport.
    replay = d.authorize(inst, attempt, d.W1, epoch, rev)
    assert d.outcome(replay) == "already_dispatched"
    port = d.ReceiptPort()
    asyncio.run(_worker_run(inst, port, ref, key, d.W1))
    assert attempt not in port.receipts
    assert port.receipts.count(attempt) == 0


def test_d3a_a34b_grant_already_handed_off(install: d.D3AInstall) -> None:
    inst, ref, key, _rev = setup(install)
    port = d.ReceiptPort(crash_after=1)
    assert asyncio.run(_worker_run(inst, port, ref, key, d.W1)) == "crashed"
    (attempt,) = port.receipts
    epoch = int(d.attempt_row(inst, attempt)[2])
    rev = int(d.q(inst, "SELECT context_revision FROM {s}.m05_av_attempts"
                  " WHERE attempt_id = %s", (attempt,))[0][0])
    assert d.outcome(d.authorize(inst, attempt, d.W1, epoch, rev)) == "already_dispatched"
    asyncio.run(_worker_run(inst, port, ref, key, d.W1))
    assert port.receipts == [attempt]


# --- A22/A24 gate guards -------------------------------------------------------------------

def test_d3a_a22_evidence_between_check_and_authorize(install: d.D3AInstall) -> None:
    inst, ref, key, rev = setup(install)
    assert d.outcome(d.reassess(inst, ref, at(0))) == "published"
    attempt, epoch = claimed(inst, ref, key, rev)
    d.append(inst, ref, question_key=key, lineage_key="emr:A22", source_version=1,
             content=d.active_evidence(at(-60)))
    got = d.authorize(inst, attempt, d.W1, epoch, rev)
    assert (d.outcome(got), got["reason"]) == ("cancelled", "reassessment_pending")
    assert d.attempt_row(inst, attempt)[0] == "cancelled"
    assert d.outcome(d.reassess(inst, ref, at(1))) == "published"
    assert d.outcome(d.advise(inst, ref, key)) == "skip"


def test_d3a_a24_restriction_applies_before_reassessment(install: d.D3AInstall) -> None:
    inst, ref, key, rev = setup(install)
    assert d.outcome(d.reassess(inst, ref, at(0))) == "published"
    attempt, epoch = claimed(inst, ref, key, rev)
    d.restrict(inst, d.MEMBERSHIP_OP)
    got = d.authorize(inst, attempt, d.W1, epoch, rev)
    assert (d.outcome(got), got["reason"]) == ("cancelled", "restricted")


# --- A28 and A29-A32 fencing, transitions --------------------------------------------------

def test_d3a_a28_claim_joins_unresolved_and_reopens_after_terminal(
        install: d.D3AInstall) -> None:
    """SQL behaviour, not only index text: a claim joins an attempt in each unresolved state
    and creates a new attempt after each terminal state; the index predicate, the claim
    function and the Python constant agree."""
    inst, ref, key, rev = setup(install)
    attempt, _epoch = claimed(inst, ref, key, rev)
    for state in d.UNRESOLVED:
        d.q(inst, "UPDATE {s}.m05_av_attempts SET state = %s WHERE attempt_id = %s",
            (state, attempt))
        got = d.claim(inst, ref, key, rev, d.W2)
        assert (d.outcome(got), got["attempt_id"]) == ("joined", attempt), state
    for state in d.TERMINAL:
        d.q(inst, "UPDATE {s}.m05_av_attempts SET state = %s WHERE appointment_ref = %s",
            (state, ref))
        got = d.claim(inst, ref, key, rev, d.W2)
        assert d.outcome(got) == "inserted" and got["attempt_id"] != attempt, state
        d.q(inst, "UPDATE {s}.m05_av_attempts SET state = %s WHERE attempt_id = %s",
            (state, got["attempt_id"]))
    idx = d.q(inst, "SELECT pg_get_indexdef(i.indexrelid) FROM pg_index i"
              " JOIN pg_class c ON c.oid = i.indexrelid JOIN pg_namespace n"
              " ON n.oid = c.relnamespace WHERE n.nspname = %s AND c.relname ="
              " 'av_attempts_open'", (inst.schema,))
    assert len(idx) == 1
    assert all(f"'{st}'" in idx[0][0] for st in d.UNRESOLVED)
    assert not any(f"'{st}'" in idx[0][0] for st in d.TERMINAL)
    from haloflow.m05 import av_states
    assert tuple(av_states.UNRESOLVED) == d.UNRESOLVED


def _takeover(inst: d.D3AInstall, attempt: str) -> int:
    d.expire_lease(inst, attempt)
    got = d.take_over(inst, attempt, d.W2)
    assert d.outcome(got) == "taken_over"
    return int(got["lease_epoch"])


def test_d3a_a29_stale_authorize_does_not_touch_new_claim(install: d.D3AInstall) -> None:
    inst, ref, key, rev = setup(install)
    assessed(inst, ref)
    attempt, e1 = claimed(inst, ref, key, rev)
    e2_ = _takeover(inst, attempt)
    assert e2_ == e1 + 1
    assert d.outcome(d.authorize(inst, attempt, d.W1, e1, rev)) == "fenced"
    assert d.attempt_row(inst, attempt)[:4] == ("claimed", d.W2, e2_, None)
    assert d.outcome(d.authorize(inst, attempt, d.W2, e2_, rev)) == "authorized"


def test_d3a_a30_stale_authorize_after_new_dispatch(install: d.D3AInstall) -> None:
    inst, ref, key, rev = setup(install)
    assessed(inst, ref)
    attempt, e1 = claimed(inst, ref, key, rev)
    e2_ = _takeover(inst, attempt)
    assert d.outcome(d.authorize(inst, attempt, d.W2, e2_, rev)) == "authorized"
    assert d.outcome(d.authorize(inst, attempt, d.W1, e1, rev)) == "fenced"
    assert d.attempt_row(inst, attempt)[:3] == ("dispatched", d.W2, e2_)


def test_d3a_a31_stale_completion_and_terminal_replays(install: d.D3AInstall) -> None:
    inst, ref, key, rev = setup(install)
    attempt, e1 = dispatched(inst, ref, key, rev)
    e2_ = _takeover(inst, attempt)
    assert d.outcome(d.complete(inst, attempt, d.W1, e1, RESULT)) == "fenced"
    assert d.attempt_row(inst, attempt)[0] == "dispatched"
    assert d.outcome(d.complete(inst, attempt, d.W2, e2_, RESULT)) == "settled"
    assert d.outcome(d.complete(inst, attempt, d.W1, e1, RESULT)) == "fenced"
    assert d.outcome(d.complete(inst, attempt, d.W2, e2_, RESULT)) == "already_settled"
    assert d.outcome(d.complete(inst, attempt, d.W2, e2_, OTHER)) == "result_conflict"
    assert d.outcome(d.fail_not_sent(inst, attempt, d.W1, e1)) == "fenced"
    assert d.outcome(d.fail_not_sent(inst, attempt, d.W2, e2_)) == "already_settled"
    assert d.outcome(d.authorize(inst, attempt, d.W2, e2_, rev)) == "already_terminal"
    row = d.attempt_row(inst, attempt)
    assert row[0] == "settled" and row[4] == d.digest_of(RESULT)


def test_d3a_a32_claim_retry_bound_and_requeue(install: d.D3AInstall) -> None:
    """Three total tries: contention on the first two loops still inserts on the third;
    contention on all three defers, writes nothing and leaves the trigger due at its
    existing due time."""
    inst, ref, key, rev = setup(install)
    tries = ("SELECT count(*) FROM {s}.m05_av_audit WHERE appointment_ref = %s"
             " AND kind = 'claim_try'")
    d.q(inst, "SELECT {s}.m05_av_test_claim_contention(%s)", (d.CLAIM_RETRY_LIMIT - 1,))
    before = int(d.q(inst, tries, (ref,))[0][0])
    got = d.claim(inst, ref, key, rev, d.W1)
    assert d.outcome(got) == "inserted"
    assert int(d.q(inst, tries, (ref,))[0][0]) - before == d.CLAIM_RETRY_LIMIT
    d.q(inst, "UPDATE {s}.m05_av_attempts SET state = 'cancelled' WHERE appointment_ref = %s",
        (ref,))
    e2.make_due(inst, ref, "booking")
    due_at = d.q(inst, "SELECT due_at FROM {s}.m05_el_triggers WHERE appointment_ref = %s"
                 " AND trigger = 'booking'", (ref,))[0][0]
    d.q(inst, "SELECT {s}.m05_av_test_claim_contention(%s)", (d.CLAIM_RETRY_LIMIT,))
    before = int(d.q(inst, tries, (ref,))[0][0])
    deferred = d.claim(inst, ref, key, rev, d.W1)
    assert (d.outcome(deferred), deferred.get("reason")) == ("deferred", "claim_contention")
    assert int(d.q(inst, tries, (ref,))[0][0]) - before == d.CLAIM_RETRY_LIMIT
    assert d.q(inst, "SELECT count(*) FROM {s}.m05_av_attempts WHERE appointment_ref = %s"
               " AND state <> 'cancelled'", (ref,))[0][0] == 0
    trig = d.q(inst, "SELECT status, due_at FROM {s}.m05_el_triggers"
               " WHERE appointment_ref = %s AND trigger = 'booking'", (ref,))[0]
    assert trig == ("pending", due_at)


# --- A26/A27 skip revisit, A23 audit -------------------------------------------------------

def test_d3a_a26_skip_reopens_when_assessment_changes(install: d.D3AInstall) -> None:
    inst, ref, key, _rev = setup(install)
    _answered(inst, ref, key, at(0))
    e2.make_due(inst, ref, "booking")
    d.due_v2(inst)
    assert e2.triggers(inst, ref)["booking"][0] == "skipped_assessed"
    withdrawn = {"value": {"kind": "withdrawn"}, "observed_at": at(-30),
                 "source_class": "emr", "environment": "simulated"}
    d.append(inst, ref, question_key=key, lineage_key=f"emr:{ref}:1", source_version=2,
             content=withdrawn)
    assert d.outcome(d.reassess(inst, ref, at(1))) == "published"
    assert e2.triggers(inst, ref)["booking"][0] == "pending"


def test_d3a_a27_expired_assessment_reopens_and_dispatches(install: d.D3AInstall) -> None:
    """A skip justified by evidence that expires before the visit: before skip_until the
    trigger stays skipped; after it (evidence genuinely past its freshness window) the E2
    due v2 pass reopens it and the gate authorizes a justified inquiry (one receipt)."""
    inst, ref, key, _rev = setup(install)
    old = (datetime.now(UTC) - timedelta(days=6, hours=23)).strftime(
        "%Y-%m-%dT%H:%M:%S.%fZ")
    d.append(inst, ref, question_key=key, lineage_key=f"emr:{ref}:old", source_version=1,
             content=d.active_evidence(old))
    assert d.outcome(d.reassess(inst, ref, at(0))) == "published"
    e2.make_due(inst, ref, "previsit")
    d.due_v2(inst)
    status, skip_until = d.q(inst, "SELECT status, skip_until FROM {s}.m05_el_triggers"
                             " WHERE appointment_ref = %s AND trigger = 'previsit'", (ref,))[0]
    assert status == "skipped_assessed" and skip_until is not None
    assert skip_until <= datetime.now(UTC) + timedelta(hours=2)   # evidence expires soon
    d.due_v2(inst)
    assert e2.triggers(inst, ref)["previsit"][0] == "skipped_assessed"
    # Time passes the evidence's expiry: move the evidence and skip_until into the past.
    d.q(inst, "UPDATE {s}.m05_el_triggers SET skip_until = clock_timestamp()"
        " - interval '1 second' WHERE appointment_ref = %s AND trigger = 'previsit'", (ref,))
    stale = (datetime.now(UTC) - timedelta(days=8)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    d.q(inst, "UPDATE {s}.m05_av_evidence SET content = jsonb_set(content, '{{observed_at}}',"
        " to_jsonb(%s::text)) WHERE lineage_key = %s", (stale, f"emr:{ref}:old"))
    d.due_v2(inst)
    assert e2.triggers(inst, ref)["previsit"][0] != "skipped_assessed"
    assert d.outcome(d.reassess(inst, ref, at(1))) == "published"
    assert d.outcome(d.advise(inst, ref, key)) == "proceed"
    port = d.ReceiptPort()
    asyncio.run(_worker_run(inst, port, ref, key, d.W1))
    assert len(port.receipts) == 1


def test_d3a_a23_audit_correlates_actor_attempt_and_versions(install: d.D3AInstall) -> None:
    inst, ref, key, rev = setup(install)
    _answered(inst, ref, key, at(0))
    generation = d.current(inst, ref)[1]
    attempt, e1 = claimed(inst, ref, key, rev)
    d.authorize(inst, attempt, d.W2, e1, rev)                       # fenced (wrong owner)
    d.q(inst, "SELECT {s}.m05_av_test_claim_contention(%s)", (d.CLAIM_RETRY_LIMIT,))
    d.q(inst, "UPDATE {s}.m05_av_attempts SET state = 'cancelled' WHERE attempt_id = %s",
        (attempt,))
    d.claim(inst, ref, key, rev, d.W1)                              # deferred
    rows = {r[0]: r[1:] for r in d.q(
        inst, "SELECT kind, actor, attempt_id::text, context_revision, generation"
        " FROM {s}.m05_av_audit WHERE appointment_ref = %s AND kind IN"
        " ('published', 'claim', 'gate_fenced', 'claim_deferred') ORDER BY seq", (ref,))}
    assert rows["published"][2:] == (rev, generation)
    assert rows["claim"][:3] == (d.W1, attempt, rev)
    assert rows["gate_fenced"][:3] == (d.W2, attempt, rev)
    assert rows["claim_deferred"][0] == d.W1 and rows["claim_deferred"][1] is None
    assert rows["claim_deferred"][2] == rev
    appended = d.q(inst, "SELECT actor, versions FROM {s}.m05_av_audit"
                   " WHERE appointment_ref = %s AND kind = 'evidence_appended'", (ref,))
    assert len(appended) == 1 and appended[0][0] == sa.W_TIMER
    assert appended[0][1]["source_version"] == 1


# --- A37/A38 the one authoritative decision on both dispatch paths (Codex 2026-11-29) -------

def _revoke(inst: d.D3AInstall, permission: str) -> None:
    got = d.gw(inst, "m05_av_restrict", operation_ref=permission, kind="revocation")
    assert d.outcome(got) == "applied", got


def _no_m_policy(inst: d.D3AInstall) -> None:
    import d1_support as s1
    bundle = s1.base_bundle()
    bundle["templates"][0]["questions"] = [{"type": "B", "requiredness": "required",
                                            "depends_on": []}]
    d.set_policy(inst, bundle)


def _e2_claimed(inst: d.D3AInstall, ref: str) -> tuple[str, int]:
    e2.make_due(inst, ref, "booking")
    assert e2.due(inst)["created"] == 1
    vid = e2.own_verification(inst, ref, "booking")
    got = e2.claim(inst, vid)
    assert got["outcome"] == "claimed", got
    return vid, int(got["epoch"])


def _dispatch_v2(inst: d.D3AInstall, vid: str, epoch: int) -> dict[str, Any]:
    return d.gw(inst, "m05_el_dispatch_v2", verification_id=vid, epoch=epoch)


def _e2_attempts(inst: d.D3AInstall, vid: str) -> int:
    return int(d.q(inst, "SELECT count(*) FROM {s}.m05_el_attempts WHERE verification_id = %s",
                   (vid,))[0][0])


@pytest.mark.parametrize("case", ["absent_assessment", "stale", "absent_question",
                                  "permission_loss", "route_change", "restricted"])
def test_d3a_a37_dispatch_v2_refuses_without_authority(install: d.D3AInstall,
                                                        case: str) -> None:
    """The real E2 dispatch v2 gateway: no authority -> no dispatch, no E2 attempt row."""
    inst = d.ready(install)
    if case == "absent_question":
        _no_m_policy(inst)
    ref, _patient, _rev = d.appointment(inst, days=10)
    if case != "absent_assessment":
        assert d.outcome(d.reassess(inst, ref, at(-5))) == "published"
    vid, epoch = _e2_claimed(inst, ref)
    expected = {"absent_assessment": "assessment_absent", "stale": "reassessment_pending",
                "absent_question": "question_closed", "permission_loss": "permission",
                "route_change": "route_unavailable", "restricted": "restricted"}[case]
    if case == "stale":
        d.append(inst, ref, question_key=d.membership_key(inst, ref), lineage_key="emr:A37",
                 source_version=1, content={"value": {"kind": "inconclusive"},
                                            "observed_at": at(-60), "source_class": "emr",
                                            "environment": "simulated"})
    elif case == "permission_loss":
        _revoke(inst, "CHECK_M")
    elif case in ("route_change", "restricted"):
        d.restrict(inst, d.MEMBERSHIP_OP)
        if case == "route_change":       # republished: the D2 route is no longer automatic
            assert d.outcome(d.reassess(inst, ref, at(-1))) == "published"
    got = _dispatch_v2(inst, vid, epoch)
    assert (d.outcome(got), got.get("reason")) == ("suppressed", expected), got
    assert _e2_attempts(inst, vid) == 0


def test_d3a_a37_dispatch_v2_permitted_control(install: d.D3AInstall) -> None:
    inst = d.ready(install)
    ref, _patient, _rev = d.appointment(inst, days=10)
    assert d.outcome(d.reassess(inst, ref, at(-5))) == "published"
    vid, epoch = _e2_claimed(inst, ref)
    got = _dispatch_v2(inst, vid, epoch)
    assert d.outcome(got) == "dispatched", got
    assert _e2_attempts(inst, vid) == 1


@pytest.mark.parametrize("case", ["absent_assessment", "inapplicable", "permission_loss",
                                  "route_change"])
def test_d3a_a38_authorize_refuses_without_authority(install: d.D3AInstall,
                                                      case: str) -> None:
    """m05_av_authorize uses the same decision: refused after claim, attempt cancelled."""
    inst = d.ready(install)
    if case == "inapplicable":
        _policy_with_b(inst)
    ref, _patient, rev = d.appointment(inst)
    key = d.membership_key(inst, ref)
    if case == "inapplicable":
        today = datetime.now(UTC).date()
        inactive = {"value": {"kind": "inactive"}, "observed_at": at(-60),
                    "source_class": "emr", "environment": "simulated",
                    "valid_from": str(today - timedelta(days=30)),
                    "valid_to": str(today + timedelta(days=60))}
        d.append(inst, ref, question_key=key, lineage_key=f"emr:{ref}:M", source_version=1,
                 content=inactive)
        key = _key(inst, ref, "B")
    if case != "absent_assessment":
        assert d.outcome(d.reassess(inst, ref, at(-5))) == "published"
    if case == "inapplicable":
        assert _assessed_question(inst, ref, key)["applicability"] != "applicable"
    attempt, epoch = claimed(inst, ref, key, rev)
    expected = {"absent_assessment": "assessment_absent", "inapplicable": "question_closed",
                "permission_loss": "permission", "route_change": "route_unavailable"}[case]
    if case == "permission_loss":
        _revoke(inst, "CHECK_M")
    elif case == "route_change":
        d.restrict(inst, d.MEMBERSHIP_OP)
        assert d.outcome(d.reassess(inst, ref, at(-1))) == "published"
    got = d.authorize(inst, attempt, d.W1, epoch, rev)
    assert (d.outcome(got), got["reason"]) == ("cancelled", expected), got
    assert d.attempt_row(inst, attempt)[0] == "cancelled"


def test_d3a_a38_assessed_route_is_the_d2_instance_decision(install: d.D3AInstall) -> None:
    """The published question carries D2's per-instance route (schema v2 route map)."""
    inst, ref, key, _rev = setup(install)
    assessed(inst, ref)
    q = _assessed_question(inst, ref, key)
    assert q["route"]["availability"] == "automatic_available"
    assert q["route"]["operation_ref"] == d.MEMBERSHIP_OP


@pytest.mark.parametrize("with_b", [False, True])
def test_d3a_a39_sql_question_keys_match_d1(install: d.D3AInstall, with_b: bool) -> None:
    """Parity: the SQL question set (m05_av_questions) equals D1 question_instances over the
    snapshot request (keys, types, scopes)."""
    from haloflow.m05.assessment import question_instances
    inst = d.ready(install)
    if with_b:
        _policy_with_b(inst)
    ref, _patient, _rev = d.appointment(inst)
    sql = d.gw(inst, "m05_av_questions", appointment_ref=ref)["questions"]
    snap = d.snapshot(inst, ref)
    py = question_instances(dict(snap["request"], evaluation_instant=at(0)))
    def norm(items: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
        return sorted((i["key"], i["type"], repr(sorted(i["scope"].items()))) for i in items)
    assert norm(sql) == norm(py)


# --- A40 a tenant-wide revocation serialises with both dispatch paths (Codex r3 review) ----

def _held_revocation_then(inst: d.D3AInstall, grant: Any) -> tuple[dict[str, Any], float]:
    """Writer W holds an uncommitted CHECK_M revocation (m05_av_restrict keeps the settings
    row FOR UPDATE); `grant()` runs in a second session meanwhile. The grant must block on
    the settings row, then see the committed revocation. Returns (grant result, block s)."""
    import time
    held, release = threading.Event(), threading.Event()
    out: dict[str, Any] = {}
    timing: list[float] = []

    def writer() -> None:
        with sa.runtime_conn(inst) as conn, conn.transaction():
            got = d.gw_in(conn, inst, "m05_av_restrict", operation_ref="CHECK_M",
                          kind="revocation")
            assert d.outcome(got) == "applied", got
            held.set()
            release.wait(10)

    def granter() -> None:
        held.wait(10)
        started = time.monotonic()
        out.update(grant())
        timing.append(time.monotonic() - started)

    tw, tg = threading.Thread(target=writer), threading.Thread(target=granter)
    tw.start()
    tg.start()
    held.wait(10)
    time.sleep(1.0)
    assert not timing, "the grant did not wait for the in-flight revocation"
    release.set()
    tw.join(15)
    tg.join(15)
    return out, timing[0]


def test_d3a_a40_revocation_in_flight_wins_over_authorize(install: d.D3AInstall) -> None:
    inst, ref, key, rev = setup(install)
    assessed(inst, ref)
    attempt, epoch = claimed(inst, ref, key, rev)
    got, blocked = _held_revocation_then(
        inst, lambda: d.authorize(inst, attempt, d.W1, epoch, rev))
    assert (d.outcome(got), got["reason"]) == ("cancelled", "permission"), got
    assert blocked >= 0.9
    assert d.attempt_row(inst, attempt)[0] == "cancelled"


def test_d3a_a40_revocation_in_flight_wins_over_dispatch_v2(install: d.D3AInstall) -> None:
    inst = d.ready(install)
    ref, _patient, _rev = d.appointment(inst, days=10)
    assert d.outcome(d.reassess(inst, ref, at(-5))) == "published"
    vid, epoch = _e2_claimed(inst, ref)
    got, blocked = _held_revocation_then(inst, lambda: _dispatch_v2(inst, vid, epoch))
    assert (d.outcome(got), got.get("reason")) == ("suppressed", "permission"), got
    assert blocked >= 0.9
    assert _e2_attempts(inst, vid) == 0
