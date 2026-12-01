"""Appointment verification D3b slice 3: B16-B30 (RED BY DESIGN on 69fc9a5).

Results, routing beyond membership, pause / cancellation, worker restart, the INT-07
adapter variants and ranked actions after recovery. Pins: "SLICE 3 INTERFACE PINS" in the
`d3b3_support` docstring (design v1 8463632c, v1r1 delta 30e2031f, Codex rulings
`codex_slice3-design-and-tracker-review.md` and the v1r1 ruling).

Expected red causes on 69fc9a5 (baseline witness, Work Session 2026-12-01):
`m05_av_claim_v3`, `m05_av_test_routing_put`, the t186 columns and `include_d3b3` do not
exist; settle refuses any non-own key (`answer_key`) and accepts any finding; the worker
sends the membership operation for every key; `av_inputs` carries no `work.obligations`.
Rows marked CONTROL pass on 69fc9a5 once their fixture reaches them; they are kept so the
slice's green cannot regress them.

Time: as slice 2 (`b.advance` moves av_now() and the fixture clock together).
"""

from __future__ import annotations

import asyncio
import os
import signal
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import d3a_support as d
import d3b3_support as b3
import d3b_support as b
import el2_support as e2
import m02_support
import pytest
import sa_support as sa

pytestmark = pytest.mark.postgres

M_OP = b.MEMBERSHIP_OP
S1 = {"service_id": "S1", "category": "consult", "confirmed": True}
S2 = {"service_id": "S2", "category": "consult", "confirmed": True}
S1_CODED = {**S1, "codes": [{"code": "99213", "confirmed": True}]}


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[b.D3BInstall]:
    yield from b.module_install(request, m02_ids, m05_reset, f"d3bs3:{request.node.name}")


def at(seconds: float) -> str:
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=seconds)
    return base.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


_TICK = [0]


def later() -> str:
    """A strictly later evaluation instant (publication order is instant-monotonic), after
    any evidence settled a moment ago (the freshness rule reads observed_at <= instant)."""
    _TICK[0] += 1
    return at(_TICK[0])


def setup3(install: d.D3AInstall, *, types: tuple[str, ...] = ("M", "B", "N"),
           services: list[dict[str, Any]] | None = None, routing: Any = b3.route_all,
           days: float = 4, **cov: Any) -> tuple[d.D3AInstall, str, str, int]:
    """Ready E2, the policy with `types` on the consult template, the slice-3 routing, one
    appointment with `services` (default S1), synced and published. Returns
    (install, ref, patient, revision)."""
    inst = d.ready(install)
    d.set_policy(inst, b3.policy_bundle(types))
    assert d.outcome(routing(inst)) == "applied"
    ref, patient, _rev = d.appointment(inst, days=days, **cov)
    assert d.outcome(d.services_put(inst, ref, 1, services or [S1])) == "applied"
    got = d.sync(inst, ref)
    rev = int(got["revision"])
    assert d.outcome(d.reassess(inst, ref, at(-5))) == "published"
    return inst, ref, patient, rev


def emr(kind: str, observed_at: str, **scope: Any) -> dict[str, Any]:
    """EMR evidence content; B/N evidence must carry the question's scope (service_id,
    provider/site) or D1 rejects it as `service_scope_unknown`."""
    return {"value": {"kind": kind}, "observed_at": observed_at, "source_class": "emr",
            "environment": "simulated", "scope": scope}


def run(inst: d.D3AInstall, payer: Any, ref: str, key: str, worker: str = d.W1) -> str:
    return asyncio.run(b.run_once(inst, payer, ref, key, worker))


def published(inst: d.D3AInstall, ref: str, seconds: float | None = None) -> None:
    instant = later() if seconds is None else at(seconds)
    assert d.outcome(d.reassess(inst, ref, instant)) in ("published", "already_current")


def obligation_for(inst: d.D3AInstall, ref: str, key: str) -> dict[str, Any]:
    """The open obligation of a question (matched by its type and scope, as the evaluator
    publishes them) with its ranked action joined in as `action` (public obligations carry
    `key, type, question_type, scope, rule_ref, state, mode, queue`; the action code lives
    on the ranked action that names the obligation's key)."""
    q = next(x for x in d.gw(inst, "m05_av_questions", appointment_ref=ref)["questions"]
             if x["key"] == key)
    rows = [o for o in b3.obligations(inst, ref)
            if o.get("question_type") == q["type"] and o.get("scope") == q["scope"]
            and o.get("state") != "closed"]
    assert len(rows) == 1, (key, rows, b3.obligations(inst, ref))
    ob = dict(rows[0])
    acts = [a for a in b3.actions(inst, ref) if a.get("obligation_key") == ob["key"]]
    ob["action"] = acts[0]["code"] if acts else None
    ob["question_key"] = key
    return ob


def action_codes(inst: d.D3AInstall, ref: str) -> list[tuple[str, str, str]]:
    return [(str(a["code"]), str(a["mode"]), str(a["state"])) for a in b3.actions(inst, ref)]


def routing_generic(inst: d.D3AInstall) -> dict[str, Any]:
    """B16: membership AND service_benefit through SIM.generic_elig.v1; N on its own."""
    return b3.routing_put(inst, [
        {"capability_key": "membership", "operation_ref": b3.G_OP},
        {"capability_key": "service_benefit", "operation_ref": b3.G_OP},
        {"capability_key": "network_participation", "operation_ref": b3.N_OP}],
        permissions=b3.ALL_PERMISSIONS, readiness=b3.readiness_for(b3.G_OP, b3.N_OP))


def routing_staff_benefit(inst: d.D3AInstall) -> dict[str, Any]:
    """B22: the benefit operation declared staff-assisted for this clinic (D2 record
    override); PORTAL held so the staff channel resolves."""
    return b3.routing_put(inst, [
        {"capability_key": "membership", "operation_ref": M_OP},
        {"capability_key": "service_benefit", "operation_ref": b3.B_OP,
         "execution_mode": "staff_assisted"},
        {"capability_key": "network_participation", "operation_ref": b3.N_OP}],
        permissions=[*b3.ALL_PERMISSIONS, "PORTAL"], readiness=b3.readiness_for(b3.B_OP, b3.N_OP))


# --- adapter controls: the fixture's outcomes, demonstrated directly (no database) ----------

def _req(op: str, questions: list[tuple[str, str]], submit_by: str) -> dict[str, Any]:
    return {"attempt_id": "a", "operation_ref": op, "question_key": questions[0][0],
            "submit_by": submit_by,
            "request": {"operation_ref": op, "context_revision": 1,
                        "questions": [{"question_key": k, "type": t} for k, t in questions],
                        "inputs": {}}}


@pytest.mark.parametrize("payer_kind", ["memory", "file"])
def test_d3b_adapter_controls_payer_outcomes(tmp_path: Path, payer_kind: str) -> None:
    """CONTROL (fixture only): both payers give one deterministic INT-02 result per script
    kind, type-aware, keyed to the bound request (Codex 5d9ec39 review, point 2)."""
    script = {(b3.B_OP, 1): "ok", (b3.B_OP, 2): "negative", (b3.B_OP, 3): "missing",
              (b3.N_OP, 1): "negative", (b3.G_OP, 1): "partial:M1,B1",
              (b3.A_OP, 1): "conditional:procedure_code=99214",
              (b3.G_OP, 2): "extra:B9", (b3.B_OP, 4): "scope_mismatch"}
    payer: Any = b3.SimPayer3(script) if payer_kind == "memory" \
        else b3.FileSimPayer(tmp_path / "p.json", script)
    sb = at(60)

    def go(aid: str, req: dict[str, Any]) -> dict[str, Any]:
        req = {**req, "attempt_id": aid}
        return dict(asyncio.run(payer.submit(aid, req)))

    r1 = go("a1", _req(b3.B_OP, [("B1", "B")], sb))
    assert r1 == {"status": "answered", "answers": [
        {"question_key": "B1", "finding": "covered", "value": {"kind": "covered"}}]}
    r2 = go("a2", _req(b3.B_OP, [("B1", "B")], sb))
    assert r2["answers"][0]["finding"] == "excluded"
    r3 = go("a3", _req(b3.B_OP, [("B1", "B")], sb))
    assert r3 == {"status": "error", "error": {"class": "permanent", "code": "answer_absent"}}
    r4 = go("a4", _req(b3.N_OP, [("N1", "N")], sb))
    assert r4["answers"][0]["finding"] == "not_participating"
    r5 = go("a5", _req(b3.G_OP, [("M1", "M"), ("B1", "B"), ("B2", "B")], sb))
    assert r5["status"] == "partial"
    assert [(a["question_key"], a["finding"]) for a in r5["answers"]] == [
        ("M1", "active"), ("B1", "covered")]
    r6 = go("a6", _req(b3.A_OP, [("A1", "A")], sb))
    assert r6 == {"status": "conditional", "answers": [
        {"question_key": "A1", "finding": "conditional", "value": {"kind": "conditional"},
         "conditions": ["procedure_code=99214"]}]}
    r7 = go("a7", _req(b3.G_OP, [("M1", "M")], sb))
    assert [a["question_key"] for a in r7["answers"]] == ["M1", "B9"]       # unrequested
    r8 = go("a8", _req(b3.B_OP, [("B1", "B")], sb))
    assert r8 == {"status": "error", "error": {"class": "scope_mismatch",
                                                "code": "sim_scope_mismatch"}}
    assert list(payer.receipts) == [f"a{i}" for i in range(1, 9)]       # ordered receipts
    assert payer.submits == list(payer.receipts)
    # lookup answers from the same log
    assert asyncio.run(payer.lookup("a3")) == {"found": "received", "result": r3}
    assert asyncio.run(payer.lookup("zz")) == {"found": "not_received"}


# --- B16 / B16n partial results (EXE-07, AT-24) --------------------------------------------

def test_d3b_b16_partial_credits_only_answered_requested_keys(install: b.D3BInstall) -> None:
    """Requested {M, B:S1, B:S2} on SIM.generic_elig.v1; the payer answers M and B:S1.
    Evidence for those two only; B:S2 and N stay open with automatic routes."""
    inst, ref, _p, rev = setup3(install, services=[S1, S2], routing=routing_generic)
    m, b1, b2 = (b3.key_of(inst, ref, "M"), b3.key_of(inst, ref, "B", "S1"),
                 b3.key_of(inst, ref, "B", "S2"))
    n = b3.key_of(inst, ref, "N")
    got = b3.claim_v3(inst, ref, m, rev)
    assert d.outcome(got) == "inserted" and got["operation_ref"] == b3.G_OP, got
    assert sorted(got["requested_keys"]) == sorted([m, b1, b2])
    request, keys = b3.bound(inst, str(got["attempt_id"]))
    assert sorted(keys) == sorted([m, b1, b2]) and request["operation_ref"] == b3.G_OP
    assert request["context_revision"] == rev
    assert {q["question_key"] for q in request["questions"]} == {m, b1, b2}
    assert "member" in request["inputs"] and "M000001" not in str(request)   # digest only
    # release the direct claim so the worker's own claim runs the same path
    d.q(inst, "UPDATE {s}.m05_av_attempts SET state = 'cancelled', reason = 'test',"
        " lease_until = NULL WHERE attempt_id = %s", (got["attempt_id"],))
    payer = b3.SimPayer3({(b3.G_OP, 1): f"partial:{m},{b1}"})
    assert run(inst, payer, ref, m) == "settled"
    (_x, row) = b.attempts_of(inst, ref)
    rec = b.recovery(inst, str(row[0]))
    assert sorted(rec["answered_question_keys"]) == sorted([m, b1])
    assert b3.evidence_kinds(inst, ref, m) == [(rev, "active", "active")]
    assert b3.evidence_kinds(inst, ref, b1) == [(rev, "covered", "covered")]
    assert b3.evidence_kinds(inst, ref, b2) == [] and b3.evidence_kinds(inst, ref, n) == []
    assert list(payer.receipts) == [str(row[0])]
    published(inst, ref)
    assert b3.assessed(inst, ref, m)["adequacy"] == "adequate"
    assert b3.assessed(inst, ref, b1)["adequacy"] == "adequate"
    for key, op in ((b2, b3.G_OP), (n, b3.N_OP)):
        q = b3.assessed(inst, ref, key)
        assert q["adequacy"] != "adequate"
        assert q["route"]["availability"] == "automatic_available", q["route"]
        assert q["route"]["operation_ref"] == op
    codes = [c for c, _m, _s in action_codes(inst, ref)]
    assert "CHECK_B" in codes and "CHECK_N" in codes and "CHECK_M" not in codes


def test_d3b_b16n_unrequested_same_type_service_acquires_no_evidence(
        install: b.D3BInstall) -> None:
    """B:S2 is closed by adequate EMR evidence, so it is NOT authorized; the payer answers it
    anyway -> the whole result is refused `answer_unrequested`; no evidence for any key."""
    inst, ref, _p, rev = setup3(install, services=[S1, S2], routing=routing_generic)
    m, b1, b2 = (b3.key_of(inst, ref, "M"), b3.key_of(inst, ref, "B", "S1"),
                 b3.key_of(inst, ref, "B", "S2"))
    d.append(inst, ref, question_key=b2, lineage_key=f"emr:{ref}:b2", source_version=1,
             content=emr("covered", at(-30), service_id="S2"))
    published(inst, ref)
    assert b3.assessed(inst, ref, b2)["adequacy"] == "adequate", b3.assessed(inst, ref, b2)
    got = b3.claim_v3(inst, ref, m, rev)
    assert d.outcome(got) == "inserted" and sorted(got["requested_keys"]) == sorted([m, b1])
    a1, epoch = str(got["attempt_id"]), int(got["lease_epoch"])
    assert d.outcome(b.authorize_send_v2(inst, a1, d.W1, epoch, rev)) == "authorized"
    result = b3.result_for(f"extra:{b2}", {"operation_ref": b3.G_OP, "question_key": m,
                                           "request": b3.bound(inst, a1)[0]})
    assert {a["question_key"] for a in result["answers"]} == {m, b1, b2}
    rec = b3.receive_v2(inst, a1, d.W1, epoch, result)
    assert d.outcome(rec) == "result_invalid"
    assert b.audit_rows(inst, a1)[-1] == ("result_invalid", {"reason": "answer_unrequested"})
    assert b3.evidence_kinds(inst, ref, m) == [] and b3.evidence_kinds(inst, ref, b1) == []
    assert len(b3.evidence_kinds(inst, ref, b2)) == 1          # the EMR row, untouched
    failed = b3.fail_v2(inst, a1, d.W1, epoch, "malformed", "result_invalid")
    assert d.outcome(failed) == "failed"


def test_d3b_b21n_permission_restricted_secondary_key_is_not_requested(
        install: b.D3BInstall) -> None:
    """CHECK_B revoked before the claim: the M attempt binds [M] only; an answer for B:S1 is
    `answer_unrequested`; zero evidence; the revocation row is intact."""
    inst, ref, _p, rev = setup3(install, services=[S1], routing=routing_generic)
    m, b1 = b3.key_of(inst, ref, "M"), b3.key_of(inst, ref, "B", "S1")
    assert d.outcome(b.revoke(inst, "CHECK_B")) == "applied"
    published(inst, ref)
    got = b3.claim_v3(inst, ref, m, rev)
    assert d.outcome(got) == "inserted" and list(got["requested_keys"]) == [m], got
    a1, epoch = str(got["attempt_id"]), int(got["lease_epoch"])
    assert d.outcome(b.authorize_send_v2(inst, a1, d.W1, epoch, rev)) == "authorized"
    result = b3.result_for(f"extra:{b1}", {"operation_ref": b3.G_OP, "question_key": m,
                                           "request": b3.bound(inst, a1)[0]})
    assert d.outcome(b3.receive_v2(inst, a1, d.W1, epoch, result)) == "result_invalid"
    assert b.audit_rows(inst, a1)[-1] == ("result_invalid", {"reason": "answer_unrequested"})
    assert b3.evidence_kinds(inst, ref, m) == [] and b3.evidence_kinds(inst, ref, b1) == []
    (row,) = d.q(inst, "SELECT count(*) FROM {s}.m05_av_restrictions WHERE kind = 'revocation'"
                 " AND operation_ref = 'CHECK_B'")
    assert int(row[0]) == 1


def test_d3b_b21r_secondary_permission_revoked_after_claim_cancels_the_bound_request(
        install: b.D3BInstall) -> None:
    """Two permitted keys bound at claim ({M, B:S1}); CHECK_B revoked between claim and
    authorize. Authorization re-checks EVERY bound key: cancelled(permission), zero
    submissions carrying B:S1. The next claim binds a new request without B:S1 (its own
    digest) and settles on M alone."""
    inst, ref, _p, rev = setup3(install, services=[S1], routing=routing_generic)
    m, b1 = b3.key_of(inst, ref, "M"), b3.key_of(inst, ref, "B", "S1")
    got = b3.claim_v3(inst, ref, m, rev)
    assert d.outcome(got) == "inserted" and sorted(got["requested_keys"]) == sorted([m, b1])
    a1, epoch = str(got["attempt_id"]), int(got["lease_epoch"])
    first_request, _keys = b3.bound(inst, a1)
    assert d.outcome(b.revoke(inst, "CHECK_B")) == "applied"
    auth = b.authorize_send_v2(inst, a1, d.W1, epoch, rev)
    assert (auth["outcome"], auth["reason"]) == ("cancelled", "permission"), auth
    payer = b3.SimPayer3()
    published(inst, ref)
    assert run(inst, payer, ref, m, d.W2) == "settled"
    rows = b.attempts_of(inst, ref)
    assert [r[1] for r in rows] == ["cancelled", "settled"]
    second_request, keys = b3.bound(inst, str(rows[1][0]))
    assert list(keys) == [m] and second_request != first_request
    assert [q["question_key"] for q in second_request["questions"]] == [m]
    for _aid, req in payer.requests:
        assert b1 not in str(req)
    assert b3.evidence_kinds(inst, ref, m) == [(rev, "active", "active")]
    assert b3.evidence_kinds(inst, ref, b1) == []


# --- B17 / B17n conditional (EXE-07, AT-15) -------------------------------------------------

def test_d3b_b17_conditional_answer_keeps_its_condition(install: b.D3BInstall) -> None:
    """An A answer conditional on `procedure_code=99214` (not the confirmed code, unknown to
    the context): status conditional, evidence kind conditional with the parsed condition,
    the question stays insufficient with the clarify-dimension obligation."""
    inst, ref, _p, rev = setup3(install, types=("M", "B", "N", "A"), services=[S1_CODED])
    a_key = b3.key_of(inst, ref, "A")
    assert b3.assessed(inst, ref, a_key)["route"]["operation_ref"] == b3.A_OP
    payer = b3.SimPayer3({(b3.A_OP, 1): "conditional:procedure_code=99214"})
    assert run(inst, payer, ref, a_key) == "settled"
    (row,) = [r for r in b.attempts_of(inst, ref) if r[1] == "settled"]
    rec = b.recovery(inst, str(row[0]))
    assert rec["answered_question_keys"] == [a_key]
    (aid, res) = next(iter(payer.receipts.items()))
    assert res["status"] == "conditional" and aid == str(row[0])
    (ev,) = d.q(inst, "SELECT content FROM {s}.m05_av_evidence WHERE lineage_key = %s",
                (f"av:{row[0]}",))                      # the attempt's own key: slice-1 lineage
    assert ev[0]["value"] == {"kind": "conditional", "conditions": {"procedure_code": "99214"}}
    assert ev[0]["result_status"] == "conditional"
    published(inst, ref)
    q = b3.assessed(inst, ref, a_key)
    assert (q["finding"], q["adequacy"]) == ("conditional", "insufficient")
    ob = obligation_for(inst, ref, a_key)
    assert ob["rule_ref"] and ob["rule_ref"][0] == "OBL-BR-CLARIFY-DIMENSION", ob


def test_d3b_b17n_repeated_condition_dimension_is_refused(install: b.D3BInstall) -> None:
    inst, ref, _p, rev = setup3(install, types=("M", "B", "N", "A"), services=[S1_CODED])
    a_key = b3.key_of(inst, ref, "A")
    got = b3.claim_v3(inst, ref, a_key, rev)
    assert d.outcome(got) == "inserted"
    a1, epoch = str(got["attempt_id"]), int(got["lease_epoch"])
    assert d.outcome(b.authorize_send_v2(inst, a1, d.W1, epoch, rev)) == "authorized"
    result = {"status": "conditional", "answers": [{
        "question_key": a_key, "finding": "conditional", "value": {"kind": "conditional"},
        "conditions": ["site=A", "site=B"]}]}
    assert d.outcome(b3.receive_v2(inst, a1, d.W1, epoch, result)) == "result_invalid"
    assert b.audit_rows(inst, a1)[-1] == ("result_invalid", {"reason": "condition_dimension"})
    assert b3.evidence_kinds(inst, ref, a_key) == []


@pytest.mark.parametrize("status,answers_of,reason", [
    ("answered", lambda m, b1: [m], "status_mismatch"),            # incomplete but 'answered'
    ("partial", lambda m, b1: [m, b1], "status_mismatch"),         # complete but 'partial'
])
def test_d3b_b16_status_must_agree_with_answers(install: b.D3BInstall, status: str,
                                                answers_of: Any, reason: str) -> None:
    inst, ref, _p, rev = setup3(install, services=[S1], routing=routing_generic)
    m, b1 = b3.key_of(inst, ref, "M"), b3.key_of(inst, ref, "B", "S1")
    got = b3.claim_v3(inst, ref, m, rev)
    assert d.outcome(got) == "inserted" and sorted(got["requested_keys"]) == sorted([m, b1])
    a1, epoch = str(got["attempt_id"]), int(got["lease_epoch"])
    assert d.outcome(b.authorize_send_v2(inst, a1, d.W1, epoch, rev)) == "authorized"
    finding = {m: "active", b1: "covered"}
    result = {"status": status, "answers": [
        {"question_key": k, "finding": finding[k], "value": {"kind": finding[k]}}
        for k in answers_of(m, b1)]}
    assert d.outcome(b3.receive_v2(inst, a1, d.W1, epoch, result)) == "result_invalid"
    assert b.audit_rows(inst, a1)[-1] == ("result_invalid", {"reason": reason})


# --- B18 / B19 late, stale and replayed results (EXE-08, AT-23) -----------------------------

def _reput(inst: d.D3AInstall, ref: str, patient: str, **fields: Any) -> None:
    import si_support as si
    cov = fields.pop("coverage", e2.el.present())
    body = si.appointment3(ref, patient, e2.future(4), department_tz=e2.NY, **fields)
    body["coverage"] = cov
    got = sa.call(inst, "m05_directory_v4", {"schema_version": 1, "op": "appointment_put",
                                             **body,
                                             "attribution": sa.attribution(sa.W_DIRECTORY)})
    assert got["outcome"] in ("applied", "existing"), got


def test_d3b_b18a_late_result_binds_to_its_original_revision(install: b.D3BInstall) -> None:
    """N dispatched at revision r; the provider changes (r+1); the result arrives late.
    Evidence binds to r with the old provider scope; the r+1 N question is not credited."""
    inst, ref, patient, rev = setup3(install)
    n = b3.key_of(inst, ref, "N")
    got = b3.claim_v3(inst, ref, n, rev)
    assert d.outcome(got) == "inserted" and got["operation_ref"] == b3.N_OP
    a1, epoch = str(got["attempt_id"]), int(got["lease_epoch"])
    assert d.outcome(b.authorize_send_v2(inst, a1, d.W1, epoch, rev)) == "authorized"
    _reput(inst, ref, patient, provider_ref="PROVIDER-2")
    assert int(d.sync(inst, ref)["revision"]) == rev + 1
    late = b3.result_for("ok", {"operation_ref": b3.N_OP, "question_key": n,
                                "request": b3.bound(inst, a1)[0]})
    assert d.outcome(b3.receive_v2(inst, a1, d.W1, epoch, late)) == "settled"
    assert b3.evidence_kinds(inst, ref, n) == [(rev, "participating", "participating")]
    published(inst, ref)
    n2 = b3.key_of(inst, ref, "N")                     # the r+1 question (new provider scope)
    assert n2 != n
    assert b3.assessed(inst, ref, n2)["adequacy"] != "adequate"
    assert b3.assessed(inst, ref, n2)["route"]["availability"] == "automatic_available"
    assert b.attempts_of(inst, ref)[0][1] == "settled"       # history intact


def test_d3b_b18b_stale_same_scope_evidence_keeps_the_question_open(
        install: b.D3BInstall) -> None:
    """CONTROL (freshness rule): an M evidence row older than the freshness window at the
    same scope is retained and reported stale; the question stays open with its automatic
    route; a fresh inquiry is what the assessment asks for."""
    from haloflow.m05.av_units import MAX_AGE_S
    inst, ref, _p, rev = setup3(install)
    m = b3.key_of(inst, ref, "M")
    d.append(inst, ref, question_key=m, lineage_key=f"emr:{ref}:old", source_version=1,
             content=d.active_evidence(at(-(MAX_AGE_S + 3600))))
    published(inst, ref)
    q = b3.assessed(inst, ref, m)
    assert q["adequacy"] != "adequate" and q["route"]["availability"] == "automatic_available"
    assert len(b3.evidence_kinds(inst, ref, m)) == 1
    assert ("CHECK_M", "system", "ready") in action_codes(inst, ref)


def test_d3b_b19_replay_and_conflict(install: b.D3BInstall) -> None:
    """CONTROL on a benefit attempt: same digest -> already_settled; different ->
    result_conflict, earlier result kept."""
    inst, ref, _p, rev = setup3(install)
    b1 = b3.key_of(inst, ref, "B", "S1")
    payer = b3.SimPayer3()
    assert run(inst, payer, ref, b1) == "settled"
    (row,) = b.attempts_of(inst, ref)
    a1 = str(row[0])
    (aid, res) = next(iter(payer.receipts.items()))
    assert aid == a1
    assert d.outcome(b3.receive_v2(inst, a1, d.W1, 1, res)) == "already_settled"
    other = b3.result_for("negative", {"operation_ref": b3.B_OP, "question_key": b1,
                                       "request": b3.bound(inst, a1)[0]})
    assert d.outcome(b3.receive_v2(inst, a1, d.W1, 1, other)) == "result_conflict"
    assert b3.evidence_kinds(inst, ref, b1) == [(rev, "covered", "covered")]


# --- B20-B22 routing (EXE-01/02/09, AT-20) -------------------------------------------------

def test_d3b_b20_distinct_operations_and_permissions_per_question(
        install: b.D3BInstall) -> None:
    inst, ref, _p, rev = setup3(install)
    b1, n = b3.key_of(inst, ref, "B", "S1"), b3.key_of(inst, ref, "N")
    payer = b3.SimPayer3()
    assert run(inst, payer, ref, b1) == "settled"
    assert run(inst, payer, ref, n, d.W2) == "settled"
    rows = b.attempts_of(inst, ref)
    ops = {str(r[0]): d.q(inst, "SELECT operation_ref FROM {s}.m05_av_attempts"
                         " WHERE attempt_id = %s", (r[0],))[0][0] for r in rows}
    assert sorted(ops.values()) == sorted([b3.B_OP, b3.N_OP])
    sent = {aid: req["operation_ref"] for aid, req in payer.requests}
    assert sent == ops
    for aid, req in payer.requests:
        assert req["request"]["operation_ref"] == ops[aid]
        assert [q["question_key"] for q in req["request"]["questions"]] in ([b1], [n])
    assert b3.evidence_kinds(inst, ref, b1) == [(rev, "covered", "covered")]
    assert b3.evidence_kinds(inst, ref, n) == [(rev, "participating", "participating")]


def test_d3b_b21_revoked_check_n_refuses_n_and_leaves_b_unaffected(
        install: b.D3BInstall) -> None:
    inst, ref, _p, rev = setup3(install)
    b1, n = b3.key_of(inst, ref, "B", "S1"), b3.key_of(inst, ref, "N")
    assert d.outcome(b.revoke(inst, "CHECK_N")) == "applied"
    published(inst, ref)                                          # D2 withholds the route
    payer = b3.SimPayer3()
    assert run(inst, payer, ref, n) == "route_unavailable"
    assert b.attempts_of(inst, ref) == [] and payer.submits == []
    assert b3.assessed(inst, ref, n)["route"]["availability"] != "automatic_available"
    assert run(inst, payer, ref, b1) == "settled"
    assert len(payer.receipts) == 1
    assert b3.evidence_kinds(inst, ref, b1) == [(rev, "covered", "covered")]


def test_d3b_b22_staff_only_route_makes_staff_work_and_no_claim(install: b.D3BInstall) -> None:
    """The benefit operation is staff-assisted for this clinic: D2 `staff_only`, zero
    attempts and receipts; the assessment's staff obligation is retrievable and stays ONE
    across a repeated publication."""
    inst, ref, _p, rev = setup3(install, routing=routing_staff_benefit)
    b1 = b3.key_of(inst, ref, "B", "S1")
    q = b3.assessed(inst, ref, b1)
    assert (q["route"]["availability"], q["route"]["operation_ref"]) == ("staff_only", b3.B_OP)
    assert d.outcome(b3.claim_v3(inst, ref, b1, rev)) == "route_unavailable"
    payer = b3.SimPayer3()
    assert run(inst, payer, ref, b1) == "route_unavailable"
    assert b.attempts_of(inst, ref) == [] and payer.submits == []
    ob = obligation_for(inst, ref, b1)
    assert (ob["mode"], ob["state"], ob["action"]) == ("staff", "ready", "VERIFY"), ob
    assert ob["rule_ref"][0] == "OBL-BR-STAFF-VERIFY"
    key = ob["key"]
    (version,) = d.q(inst, "SELECT version FROM {s}.m05_av_obligations WHERE appointment_ref"
                     " = %s AND obligation_key = %s", (ref, key))[0]
    published(inst, ref)
    ob2 = obligation_for(inst, ref, b1)
    (version2,) = d.q(inst, "SELECT version FROM {s}.m05_av_obligations WHERE appointment_ref"
                      " = %s AND obligation_key = %s", (ref, key))[0]
    assert (ob2["key"], version2) == (key, version)
    assert len([o for o in b3.obligations(inst, ref)
                if o.get("question_type") == "B" and o.get("state") != "closed"]) == 1
    assert action_codes(inst, ref)[0] == ("VERIFY", "staff", "ready")


def routing_benefit_proc(inst: d.D3AInstall) -> dict[str, Any]:
    """B20m: the benefit route is the procedure-level operation (needs a procedure code)."""
    return b3.routing_put(inst, [
        {"capability_key": "membership", "operation_ref": M_OP},
        {"capability_key": "service_benefit", "operation_ref": "SIM.benefit_proc.v1"},
        {"capability_key": "network_participation", "operation_ref": b3.N_OP}],
        permissions=b3.ALL_PERMISSIONS,
        readiness=b3.readiness_for("SIM.benefit_proc.v1", b3.N_OP))


def test_d3b_b20m_missing_route_input_is_staff_work_with_zero_claims(
        install: b.D3BInstall) -> None:
    """The benefit route needs a procedure code and S1 has none: D2 needs_input ->
    staff_only (missing_inputs = [procedure_code]); VERIFY staff/ready; claim_v3 refuses
    `route_unavailable`; zero attempts, zero receipts; nothing is guessed (AT-20)."""
    inst, ref, _p, rev = setup3(install, routing=routing_benefit_proc)
    b1 = b3.key_of(inst, ref, "B", "S1")
    q = b3.assessed(inst, ref, b1)
    assert q["route"]["availability"] == "staff_only", q["route"]
    assert d.outcome(b3.claim_v3(inst, ref, b1, rev)) == "route_unavailable"
    ob = obligation_for(inst, ref, b1)
    assert (ob["mode"], ob["state"], ob["action"]) == ("staff", "ready", "VERIFY")
    assert b.attempts_of(inst, ref) == []


def test_d3b_b20m2_member_absent_at_claim_is_missing_input(install: b.D3BInstall) -> None:
    """The coverage has no member id: the claim's request cannot be built -> `missing_input`,
    zero rows, audited; nothing is guessed (EXE-02)."""
    inst, ref, _p, rev = setup3(install, member_id=None)
    m = b3.key_of(inst, ref, "M")
    got = b3.claim_v3(inst, ref, m, rev)
    assert d.outcome(got) == "missing_input", got
    assert b.attempts_of(inst, ref) == []
    (row,) = d.q(inst, "SELECT count(*) FROM {s}.m05_av_audit WHERE appointment_ref = %s"
                 " AND kind = 'claim_refused'", (ref,))
    assert int(row[0]) == 1
    # the staff-visible disposition (Codex ruling 4): one staff-work row without an attempt,
    # `exhausted` in the inputs, VERIFY staff/ready from the actual evaluator; the worker
    # reports missing_input and never submits
    assert [(r[0], r[1], r[2]) for r in b3.staff_rows(inst, ref)] == [(None, m, "missing_input")]
    (entry,) = [w for w in b3.work_entries(inst, ref) if w.get("question_type") == "M"]
    assert entry["recovery"] == "exhausted"
    published(inst, ref)
    ob = obligation_for(inst, ref, m)
    assert (ob["action"], ob["mode"], ob["state"]) == ("VERIFY", "staff", "ready"), ob
    assert ob["rule_ref"][0] == "OBL-BR-RECOVERY-EXHAUSTED"
    assert action_codes(inst, ref)[0] == ("VERIFY", "staff", "ready")
    payer = b3.SimPayer3()
    assert run(inst, payer, ref, m) == "missing_input"
    assert b.attempts_of(inst, ref) == [] and payer.submits == []
    assert len(b3.staff_rows(inst, ref)) == 1                      # not duplicated


# --- B23-B27 pause, resume, cancellation (EXE-03/10, NFR-08) --------------------------------

def test_d3b_b23_pause_before_authorize_cancels_with_zero_receipts(
        install: b.D3BInstall) -> None:
    inst, ref, _p, rev = setup3(install)
    b1 = b3.key_of(inst, ref, "B", "S1")
    got = b3.claim_v3(inst, ref, b1, rev)
    assert d.outcome(got) == "inserted"
    a1, epoch = str(got["attempt_id"]), int(got["lease_epoch"])
    assert d.outcome(d.restrict(inst, b3.B_OP)) == "applied"          # pause
    auth = b.authorize_send_v2(inst, a1, d.W1, epoch, rev)
    assert (auth["outcome"], auth["reason"]) == ("cancelled", "restricted"), auth
    assert d.attempt_row(inst, a1)[0] == "cancelled"


def test_d3b_b24_b25_pause_after_dispatch_then_resume_without_duplicate(
        install: b.D3BInstall) -> None:
    inst, ref, _p, rev = setup3(install)
    b1 = b3.key_of(inst, ref, "B", "S1")
    got = b3.claim_v3(inst, ref, b1, rev)
    a1, epoch = str(got["attempt_id"]), int(got["lease_epoch"])
    assert d.outcome(b.authorize_send_v2(inst, a1, d.W1, epoch, rev)) == "authorized"
    assert d.outcome(d.restrict(inst, b3.B_OP)) == "applied"          # pause after dispatch
    payer = b3.SimPayer3()
    result = asyncio.run(payer.submit(a1, {"attempt_id": a1, "operation_ref": b3.B_OP,
                                           "question_key": b1, "submit_by": at(60),
                                           "request": b3.bound(inst, a1)[0]}))
    assert d.outcome(b3.receive_v2(inst, a1, d.W1, epoch, result)) == "settled"   # into history
    assert list(payer.receipts) == [a1]
    # a second question on the paused operation: no new attempt
    published(inst, ref)
    n = b3.key_of(inst, ref, "N")
    assert b3.assessed(inst, ref, b1)["adequacy"] == "adequate"
    d.append(inst, ref, question_key=b1, lineage_key=f"emr:{ref}:x", source_version=1,
             content=emr("excluded", at(-10), service_id="S1"))   # conflict -> open
    published(inst, ref)
    assert d.outcome(b3.claim_v3(inst, ref, b1, rev)) == "route_unavailable"
    assert d.outcome(b3.claim_v3(inst, ref, n, rev)) == "inserted"           # N not paused
    # B25 resume: one new benefit attempt is possible; receipts across pause/resume = effects
    assert d.outcome(b.resume(inst, b3.B_OP)) == "resumed"
    published(inst, ref)
    assert run(inst, payer, ref, b1, d.W2) in ("settled", "skip:adequate_evidence",
                                               "route_unavailable", "cancelled:route_unavailable")
    assert len(payer.receipts) <= 2 and len({*payer.submits}) == len(payer.submits)


def test_d3b_b26_supersession_cancels_claimed_and_keeps_dispatched(
        install: b.D3BInstall) -> None:
    """CONTROL (T11) on benefit attempts: a new context revision cancels the claimed attempt
    (`superseded_context`, zero receipts); the dispatched one completes into history."""
    inst, ref, patient, rev = setup3(install, services=[S1, S2])
    b1, b2 = b3.key_of(inst, ref, "B", "S1"), b3.key_of(inst, ref, "B", "S2")
    c1 = b3.claim_v3(inst, ref, b1, rev)
    c2 = b3.claim_v3(inst, ref, b2, rev)
    a1, e1 = str(c1["attempt_id"]), int(c1["lease_epoch"])
    a2 = str(c2["attempt_id"])
    assert d.outcome(b.authorize_send_v2(inst, a1, d.W1, e1, rev)) == "authorized"
    _reput(inst, ref, patient, provider_ref="PROVIDER-2")
    assert int(d.sync(inst, ref)["revision"]) == rev + 1
    published(inst, ref)                       # T11 runs in the publication transaction
    row2 = d.attempt_row(inst, a2)
    assert (row2[0], row2[3]) == ("cancelled", "superseded_context")
    assert d.attempt_row(inst, a1)[0] == "dispatched"
    late = b3.result_for("ok", {"operation_ref": b3.B_OP, "question_key": b1,
                                "request": b3.bound(inst, a1)[0]})
    assert d.outcome(b3.receive_v2(inst, a1, d.W1, e1, late)) == "settled"
    assert b3.evidence_kinds(inst, ref, b1) == [(rev, "covered", "covered")]


def test_d3b_b27_evidence_between_claim_and_authorize_cancels(install: b.D3BInstall) -> None:
    inst, ref, _p, rev = setup3(install)
    b1 = b3.key_of(inst, ref, "B", "S1")
    got = b3.claim_v3(inst, ref, b1, rev)
    a1, epoch = str(got["attempt_id"]), int(got["lease_epoch"])
    d.append(inst, ref, question_key=b1, lineage_key=f"emr:{ref}:b1", source_version=1,
             content=emr("covered", at(-10), service_id="S1"))
    auth = b.authorize_send_v2(inst, a1, d.W1, epoch, rev)
    assert (auth["outcome"], auth["reason"]) == ("cancelled", "reassessment_pending"), auth
    published(inst, ref)
    assert d.outcome(b3.claim_v3(inst, ref, b1, rev)) in ("deferred", "not_found") or \
        d.outcome(d.advise(inst, ref, b1)) == "skip"


# --- B28 worker PROCESS restart (NFR-05) ---------------------------------------------------

def _snapshot(inst: d.D3AInstall, ref: str, payer: Any) -> dict[str, Any]:
    rows = b.attempts_of(inst, ref)
    return {
        "attempts": [(r[1], r[2], b.failure(inst, str(r[0])).get("failure_class"),
                      b.recovery(inst, str(r[0]))["retry_count"]) for r in rows],
        "gaps": [float((b.failure(inst, str(r[0]))["next_due_at"]
                        - b.failure(inst, str(r[0]))["failed_at"]).total_seconds())
                 for r in rows if r[1] == "failed"
                 and b.failure(inst, str(r[0]))["next_due_at"] is not None],
        "receipt_count": len(payer.receipts), "submit_count": len(payer.submits),
        "receipts_match_attempts": list(payer.receipts) == [str(r[0]) for r in rows],
        "evidence": [b3.evidence_kinds(inst, ref, k)
                     for k in sorted({str(x[0]) for x in d.q(
                         inst, "SELECT DISTINCT question_key FROM {s}.m05_av_evidence"
                         " WHERE appointment_ref = %s", (ref,))})],
        "staff_work": [(r[1], r[2]) for r in b.staff_work(inst, ref)],
        "budget": {k: v for k, v in b.budget(inst, ref).items() if k != "next_due_at"},
        "obligations": sorted((o["question_type"], o["mode"], o["state"],
                               tuple(o.get("rule_ref") or ()))
                              for o in b3.obligations(inst, ref)),
        "actions": [(a["code"], a["mode"], a["state"]) for a in b3.actions(inst, ref)],
    }


def test_d3b_b28a_process_restart_after_durable_failure(install: b.D3BInstall,
                                                        tmp_path: Path) -> None:
    """Process 1: transient failure (durable), then SIGKILL. Process 2 (fresh connections,
    same database, same file-backed oracle): the retry settles. Equal to the in-process
    control row for row."""
    inst, ref, _p, rev = setup3(install)
    b1 = b3.key_of(inst, ref, "B", "S1")
    payer = b3.FileSimPayer(tmp_path / "payer.json", {(b3.B_OP, 1): "transient"})
    job = b3.job_file(inst, payer, ref, b1, d.W1, path=tmp_path / "j1.json", hold_s=30)
    p1 = b3.spawn_runner(job)
    b3.wait_for(job.with_suffix(".out"), 90)
    assert job.with_suffix(".out").read_text() == "failed:transient"
    assert p1.poll() is None
    os.kill(p1.pid, signal.SIGKILL)
    p1.wait(10)
    b.advance(inst, payer, 60)
    job2 = b3.job_file(inst, payer, ref, b1, d.W2, path=tmp_path / "j2.json", hold_s=0)
    p2 = b3.spawn_runner(job2)
    _out, err = p2.communicate(timeout=180)
    assert p2.returncode == 0, err[-2000:]
    assert job2.with_suffix(".out").read_text() == "settled"
    published(inst, ref)
    restarted = _snapshot(inst, ref, payer)
    # control: the same sequence in this process on a second appointment
    ref_c, _pc, _rc = d.appointment(inst)
    assert d.outcome(d.services_put(inst, ref_c, 1, [S1])) == "applied"
    d.sync(inst, ref_c)
    published(inst, ref_c)
    b1c = b3.key_of(inst, ref_c, "B", "S1")
    control_payer = b3.SimPayer3({(b3.B_OP, 1): "transient"})
    control_payer.clock.db_offset = payer.clock.db_offset - 60
    b.set_db_offset(inst, control_payer.clock.db_offset)
    assert run(inst, control_payer, ref_c, b1c) == "failed:transient"
    b.advance(inst, control_payer, 60)
    assert run(inst, control_payer, ref_c, b1c, d.W2) == "settled"
    published(inst, ref_c)
    control = _snapshot(inst, ref_c, control_payer)
    assert restarted == control, (restarted, control)


def test_d3b_b28b_process_killed_between_dispatch_and_submit(install: b.D3BInstall,
                                                             tmp_path: Path) -> None:
    """Process 1 is SIGKILLed at the before_submit barrier (dispatched committed, zero
    submits). After the send window and lease, process 2 reconciles `not_received`, claims
    a fresh attempt and submits once: one receipt for the scope (the slice-1 B03 contract
    across real processes)."""
    inst, ref, _p, rev = setup3(install)
    b1 = b3.key_of(inst, ref, "B", "S1")
    payer = b3.FileSimPayer(tmp_path / "payer.json")
    barrier = tmp_path / "barrier"
    barrier.mkdir()
    job = b3.job_file(inst, payer, ref, b1, d.W1, path=tmp_path / "j1.json", barrier=barrier,
                      hold_s=0)
    p1 = b3.spawn_runner(job)
    b3.wait_for(barrier / "dispatched", 90)
    os.kill(p1.pid, signal.SIGKILL)
    p1.wait(10)
    (row,) = b.attempts_of(inst, ref)
    a1 = str(row[0])
    assert row[1] == "dispatched" and payer.submits == []
    b.advance(inst, payer, b.SEND_WINDOW_S + b.SKEW_S + 1)
    d.expire_lease(inst, a1)                     # the D3a lease runs on the wall clock
    job2 = b3.job_file(inst, payer, ref, b1, d.W2, path=tmp_path / "j2.json", hold_s=0)
    p2 = b3.spawn_runner(job2)
    _out, err = p2.communicate(timeout=180)
    assert p2.returncode == 0, err[-2000:]
    assert job2.with_suffix(".out").read_text() == "not_received"
    row1 = d.attempt_row(inst, a1)
    assert (row1[0], row1[3]) == ("failed", "not_received")
    job3 = b3.job_file(inst, payer, ref, b1, d.W2, path=tmp_path / "j3.json", hold_s=0)
    p3 = b3.spawn_runner(job3)
    _out, err = p3.communicate(timeout=180)
    assert p3.returncode == 0, err[-2000:]
    assert job3.with_suffix(".out").read_text() == "settled"
    rows = b.attempts_of(inst, ref)
    assert [r[1] for r in rows] == ["failed", "settled"]
    assert list(payer.receipts) == [str(rows[1][0])] and payer.lookups == [a1]


# --- B29 the nine adapter variants (INT-02/03/07) ------------------------------------------

@pytest.mark.parametrize("kind,outcome,evidence,staff,cls", [
    ("ok", "settled", [("covered", "covered")], 0, None),                          # positive
    ("negative", "settled", [("excluded", "excluded")], 0, None),                  # negative
    ("missing", "failed:permanent", [], 1, ("permanent", "answer_absent")),        # missing
    ("malformed", "failed:malformed", [], 1, ("malformed", "result_invalid")),     # malformed
    ("scope_mismatch", "failed:scope_mismatch", [], 1,
     ("scope_mismatch", "sim_scope_mismatch")),                                     # scope
    ("timeout_before_send", "not_sent", [], 0, None),                              # timeout a
])
def test_d3b_b29_adapter_variant_maps_to_one_outcome(install: b.D3BInstall, kind: str,
                                                     outcome: str, evidence: list[Any],
                                                     staff: int, cls: Any) -> None:
    inst, ref, _p, rev = setup3(install)
    b1 = b3.key_of(inst, ref, "B", "S1")
    payer = b3.SimPayer3({(b3.B_OP, 1): kind})
    assert run(inst, payer, ref, b1) == outcome
    (row,) = b.attempts_of(inst, ref)
    assert b3.evidence_kinds(inst, ref, b1) == [(rev, k, f) for k, f in evidence]
    assert len(b.staff_work(inst, ref)) == staff
    if cls is not None:
        f = b.failure(inst, str(row[0]))
        assert (f["failure_class"], f["failure_code"]) == cls
        assert f["next_due_at"] is None
    assert len(payer.receipts) == (0 if kind == "timeout_before_send" else 1)


def test_d3b_b29_timeout_after_accept_reconciles_to_one_receipt(install: b.D3BInstall) -> None:
    inst, ref, _p, rev = setup3(install)
    b1 = b3.key_of(inst, ref, "B", "S1")
    payer = b3.SimPayer3({(b3.B_OP, 1): "timeout_after_accept"})
    assert run(inst, payer, ref, b1) == "ambiguous"
    b.advance(inst, payer, b.SEND_WINDOW_S + b.SKEW_S + 1)
    assert run(inst, payer, ref, b1) == "settled"
    (row,) = b.attempts_of(inst, ref)
    assert list(payer.receipts) == [str(row[0])] and payer.submits == [str(row[0])]
    assert b3.evidence_kinds(inst, ref, b1) == [(rev, "covered", "covered")]


def test_d3b_b29_timeout_not_received_allows_a_fresh_claim(install: b.D3BInstall) -> None:
    inst, ref, _p, rev = setup3(install)
    b1 = b3.key_of(inst, ref, "B", "S1")
    payer = b3.SimPayer3({(b3.B_OP, 1): "timeout_not_received"})
    assert run(inst, payer, ref, b1) == "ambiguous"
    b.advance(inst, payer, b.SEND_WINDOW_S + b.SKEW_S + 1)
    assert run(inst, payer, ref, b1) == "not_received"
    assert run(inst, payer, ref, b1) == "settled"
    rows = b.attempts_of(inst, ref)
    assert [r[1] for r in rows] == ["failed", "settled"]
    assert list(payer.receipts) == [str(rows[1][0])]


def test_d3b_b29_negative_network_stays_unresolved(install: b.D3BInstall) -> None:
    """Finding `not_participating` is stored as sent; evidence kind inconclusive; the N
    question stays unresolved; its disposition is the bundle's recovery-exhausted staff
    obligation once no automatic answer remains (pinned from the evaluator at red)."""
    inst, ref, _p, rev = setup3(install)
    n = b3.key_of(inst, ref, "N")
    payer = b3.SimPayer3({(b3.N_OP, 1): "negative"})
    assert run(inst, payer, ref, n) == "settled"
    (row,) = b.attempts_of(inst, ref)
    assert b3.evidence_kinds(inst, ref, n) == [(rev, "inconclusive", "not_participating")]
    # stable disposition without an automatic loop (Codex ruling 4): one staff-work row
    # (reason inconclusive), the scope budget exhausted, `exhausted` in the inputs, VERIFY
    # staff/ready from the evaluator, and a second run refused with no new attempt
    assert [(r[0], r[2]) for r in b3.staff_rows(inst, ref)] == [(str(row[0]), "inconclusive")]
    assert b3.scope_budget(inst, ref, n, b3.N_OP)["exhausted"] is True
    (entry,) = [w for w in b3.work_entries(inst, ref) if w.get("question_type") == "N"]
    assert entry["recovery"] == "exhausted"
    published(inst, ref)
    q = b3.assessed(inst, ref, n)
    assert q["adequacy"] != "adequate"
    ob = obligation_for(inst, ref, n)
    assert (ob["action"], ob["mode"], ob["state"]) == ("VERIFY", "staff", "ready"), ob
    assert ob["rule_ref"][0] == "OBL-BR-RECOVERY-EXHAUSTED"
    assert run(inst, payer, ref, n, d.W2) == "retry_exhausted"
    assert len(b.attempts_of(inst, ref)) == 1 and list(payer.receipts) == [str(row[0])]


def test_d3b_b29_finding_outside_the_type_set_is_refused(install: b.D3BInstall) -> None:
    """WITNESS-A inverse: a membership finding on a benefit question is `answer_finding`."""
    inst, ref, _p, rev = setup3(install)
    b1 = b3.key_of(inst, ref, "B", "S1")
    got = b3.claim_v3(inst, ref, b1, rev)
    a1, epoch = str(got["attempt_id"]), int(got["lease_epoch"])
    assert d.outcome(b.authorize_send_v2(inst, a1, d.W1, epoch, rev)) == "authorized"
    result = {"status": "answered", "answers": [{"question_key": b1, "finding": "active",
                                                  "value": {"kind": "active"}}]}
    assert d.outcome(b3.receive_v2(inst, a1, d.W1, epoch, result)) == "result_invalid"
    assert b.audit_rows(inst, a1)[-1] == ("result_invalid", {"reason": "answer_finding"})
    assert b3.evidence_kinds(inst, ref, b1) == []


# --- B30 ranked actions after recovery (FLOW-05, AT-66/69) -----------------------------------

@pytest.mark.parametrize("kind,recovery,rule,first,second", [
    ("transient", "pending", "OBL-BR-RECOVERY-PENDING",
     ("CHECK_N", "system", "ready"), ("WAIT_AUTO", "system", "waiting")),
    ("permanent", "exhausted", "OBL-BR-RECOVERY-EXHAUSTED",
     ("VERIFY", "staff", "ready"), ("CHECK_N", "system", "ready")),
    ("unsupported", "exhausted", "OBL-BR-RECOVERY-EXHAUSTED",
     ("VERIFY", "staff", "ready"), ("CHECK_N", "system", "ready")),
    ("access_denied", "exhausted", "OBL-BR-RECOVERY-EXHAUSTED",
     ("VERIFY", "staff", "ready"), ("CHECK_N", "system", "ready")),
    ("scope_mismatch", "exhausted", "OBL-BR-RECOVERY-EXHAUSTED",
     ("VERIFY", "staff", "ready"), ("CHECK_N", "system", "ready")),
])
def test_d3b_b30_next_action_from_the_bundle_with_a_competing_action(
        install: b.D3BInstall, kind: str, recovery: str, rule: str,
        first: tuple[str, str, str], second: tuple[str, str, str]) -> None:
    """B on SIM.benefit.v1 fails as `kind`; N stays open with its automatic route (the
    competing CHECK_N). The ACTUAL bundle evaluation decides the obligation and the rank."""
    inst, ref, _p, rev = setup3(install)
    b1, m = b3.key_of(inst, ref, "B", "S1"), b3.key_of(inst, ref, "M")
    assert b3.assessed(inst, ref, b3.key_of(inst, ref, "N"))["route"]["operation_ref"] == b3.N_OP
    payer = b3.SimPayer3({(b3.B_OP, 1): kind})
    assert run(inst, payer, ref, m) == "settled"                 # M resolved; N competes
    assert run(inst, payer, ref, b1) == f"failed:{kind}"
    entries = [w for w in b3.work_entries(inst, ref) if w.get("question_type") == "B"]
    assert len(entries) == 1 and entries[0]["recovery"] == recovery, b3.work_entries(inst, ref)
    assert [w for w in b3.work_entries(inst, ref) if w.get("question_type") == "N"] == []
    published(inst, ref)
    ob = obligation_for(inst, ref, b1)
    assert ob["rule_ref"][0] == rule, ob
    ranked = action_codes(inst, ref)
    assert ranked[:2] == [first, second], ranked
    if kind == "access_denied":
        assert len(b.connection_issues(inst)) == 1
        assert d.outcome(b3.claim_v3(inst, ref, b1, rev)) == "connection_issue"


def test_d3b_b30_not_received_returns_to_the_automatic_route(install: b.D3BInstall) -> None:
    inst, ref, _p, rev = setup3(install)
    b1 = b3.key_of(inst, ref, "B", "S1")
    payer = b3.SimPayer3({(b3.B_OP, 1): "timeout_not_received"})
    assert run(inst, payer, ref, b1) == "ambiguous"
    b.advance(inst, payer, b.SEND_WINDOW_S + b.SKEW_S + 1)
    assert run(inst, payer, ref, b1) == "not_received"
    assert [w for w in b3.work_entries(inst, ref) if w.get("question_type") == "B"] == []
    published(inst, ref)
    ob = obligation_for(inst, ref, b1)
    assert ob["rule_ref"][0] == "OBL-BR-AUTOMATIC" and ob["action"] == "CHECK_B"
    assert ("CHECK_B", "system", "ready") in action_codes(inst, ref)


def test_d3b_b30d_deadline_passage_ends_waiting_without_a_new_attempt(
        install: b.D3BInstall) -> None:
    """Deadline 90 s away; transient -> pending (due +60 s). Nobody runs the retry; at
    +91 s the inputs report `exhausted`, the obligation is VERIFY staff/ready, and a claim
    is `retry_deadline_passed`. WAIT_AUTO cannot persist past the deadline."""
    inst, ref, _p, rev = setup3(install, days=(b.DEADLINE_LEAD_S + 90) / 86400)
    b1 = b3.key_of(inst, ref, "B", "S1")
    payer = b3.SimPayer3({(b3.B_OP, 1): "transient"})
    assert run(inst, payer, ref, b1) == "failed:transient"
    (entry,) = [w for w in b3.work_entries(inst, ref) if w.get("question_type") == "B"]
    assert entry["recovery"] == "pending"
    published(inst, ref)
    assert obligation_for(inst, ref, b1)["action"] == "WAIT_AUTO"
    b.advance(inst, payer, 91)
    (entry,) = [w for w in b3.work_entries(inst, ref) if w.get("question_type") == "B"]
    assert entry["recovery"] == "exhausted"
    published(inst, ref)
    ob = obligation_for(inst, ref, b1)
    assert (ob["action"], ob["mode"], ob["state"]) == ("VERIFY", "staff", "ready")
    assert ob["rule_ref"][0] == "OBL-BR-RECOVERY-EXHAUSTED"
    assert d.outcome(b3.claim_v3(inst, ref, b1, rev)) == "retry_deadline_passed"
    assert len(b.attempts_of(inst, ref)) == 1 and len(b.staff_work(inst, ref)) == 1


# --- Codex review ba3ce9f (2026-12-01): corrections 1-3 -----------------------------------------

def routing_benefit_switched(inst: d.D3AInstall) -> dict[str, Any]:
    """The benefit capability moved from SIM.benefit.v1 to SIM.generic_elig.v1; N unchanged."""
    return b3.routing_put(inst, [
        {"capability_key": "membership", "operation_ref": M_OP},
        {"capability_key": "service_benefit", "operation_ref": b3.G_OP},
        {"capability_key": "network_participation", "operation_ref": b3.N_OP}],
        permissions=b3.ALL_PERMISSIONS, readiness=b3.readiness_for(b3.G_OP, b3.N_OP))


def test_d3b_c1_withdrawn_route_still_reconciles_the_dispatched_attempt(
        install: b.D3BInstall) -> None:
    """Finding 1 (withdrawn): a dispatched B attempt with an uncertain outcome (receipt
    retained at the payer), then the route is paused and republished. The v3 run resolves
    the attempt by its durable id on its original operation: exactly one submission, one
    lookup, durable settlement - no new submission decision while the outcome is unknown."""
    inst, ref, _p, rev = setup3(install)
    b1 = b3.key_of(inst, ref, "B", "S1")
    payer = b3.SimPayer3({(b3.B_OP, 1): "timeout_after_accept"})
    assert run(inst, payer, ref, b1) == "ambiguous"
    (row,) = b.attempts_of(inst, ref)
    a1 = str(row[0])
    assert d.attempt_row(inst, a1)[0] == "dispatched" and list(payer.receipts) == [a1]
    assert d.outcome(d.restrict(inst, b3.B_OP)) == "applied"            # route withdrawn
    published(inst, ref)
    assert b3.assessed(inst, ref, b1)["route"]["availability"] != "automatic_available"
    b.advance(inst, payer, b.SEND_WINDOW_S + b.SKEW_S + 1)
    d.expire_lease(inst, a1)
    assert run(inst, payer, ref, b1, d.W2) == "settled"
    rows = b.attempts_of(inst, ref)
    assert [(str(r[0]), r[1]) for r in rows] == [(a1, "settled")]        # the SAME attempt
    assert payer.submits == [a1] and payer.lookups == [a1] and list(payer.receipts) == [a1]
    assert b3.evidence_kinds(inst, ref, b1) == [(rev, "covered", "covered")]
    # and a fresh claim after the settlement is the route's answer, not a replacement
    assert d.outcome(b3.claim_v3(inst, ref, b1, rev)) == "route_unavailable"


def test_d3b_c1_switched_route_still_reconciles_the_dispatched_attempt(
        install: b.D3BInstall) -> None:
    """Finding 1 (switched): as above, but the benefit route moves to another operation
    before the second run. The dispatched attempt is reconciled on ITS operation; the new
    operation receives no submission while the old outcome is unknown."""
    inst, ref, _p, rev = setup3(install)
    b1 = b3.key_of(inst, ref, "B", "S1")
    payer = b3.SimPayer3({(b3.B_OP, 1): "timeout_after_accept"})
    assert run(inst, payer, ref, b1) == "ambiguous"
    (row,) = b.attempts_of(inst, ref)
    a1 = str(row[0])
    assert d.outcome(routing_benefit_switched(inst)) == "applied"
    published(inst, ref)
    assert b3.assessed(inst, ref, b1)["route"]["operation_ref"] == b3.G_OP
    b.advance(inst, payer, b.SEND_WINDOW_S + b.SKEW_S + 1)
    d.expire_lease(inst, a1)
    assert run(inst, payer, ref, b1, d.W2) == "settled"
    rows = b.attempts_of(inst, ref)
    assert [(str(r[0]), r[1]) for r in rows] == [(a1, "settled")]
    assert payer.submits == [a1] and payer.lookups == [a1]
    assert [r["operation_ref"] for (_a, r) in payer.requests] == [b3.B_OP]        # nothing on G_OP
    assert b3.evidence_kinds(inst, ref, b1) == [(rev, "covered", "covered")]


def test_d3b_c1_claimed_attempt_under_a_withdrawn_or_switched_route_never_submits(
        install: b.D3BInstall) -> None:
    """Finding 1 (claimed, not yet sent): a claimed B attempt is joined first and the gate,
    authoritative at dispatch, cancels it (route_unavailable) - zero submissions, no second
    attempt beside it. After a route switch the next run claims on the NEW operation."""
    inst, ref, _p, rev = setup3(install)
    b1 = b3.key_of(inst, ref, "B", "S1")
    got = b3.claim_v3(inst, ref, b1, rev)
    assert d.outcome(got) == "inserted"
    a1 = str(got["attempt_id"])
    assert d.outcome(d.restrict(inst, b3.B_OP)) == "applied"
    published(inst, ref)
    payer = b3.SimPayer3()
    assert run(inst, payer, ref, b1, d.W1) == "cancelled:route_unavailable"   # joins its own
    assert [(str(r[0]), r[1]) for r in b.attempts_of(inst, ref)] == [(a1, "cancelled")]
    assert payer.submits == []
    # switched: a second claimed attempt on the old operation, then the route moves
    assert d.outcome(b.resume(inst, b3.B_OP)) == "resumed"
    published(inst, ref)
    got2 = b3.claim_v3(inst, ref, b1, rev)
    assert d.outcome(got2) == "inserted"
    a2 = str(got2["attempt_id"])
    assert d.outcome(routing_benefit_switched(inst)) == "applied"
    published(inst, ref)
    assert run(inst, payer, ref, b1, d.W1) == "cancelled:route_unavailable"
    assert d.attempt_row(inst, a2)[0] == "cancelled" and payer.submits == []
    assert run(inst, payer, ref, b1, d.W1) == "settled"                 # now on G_OP
    rows = b.attempts_of(inst, ref)
    assert [r[1] for r in rows] == ["cancelled", "cancelled", "settled"]
    assert [r["operation_ref"] for (_a, r) in payer.requests] == [b3.G_OP]
    assert payer.submits == [str(rows[2][0])]


def _bound_request(inst: d.D3AInstall, ref: str, rev: int, op: str, key: str) -> dict[str, Any]:
    (row,) = d.q(inst, "SELECT missing, request, requested_keys FROM"
                 " {s}.av_bound_request(%s, %s, %s, %s, {s}.av_now())", (ref, rev, op, key))
    return {"missing": row[0], "request": row[1], "requested_keys": row[2]}


@pytest.mark.parametrize("codes", [("99213", "99214"), ("99214", "99213")])
def test_d3b_c2_two_confirmed_codes_bind_nothing(install: b.D3BInstall,
                                                 codes: tuple[str, str]) -> None:
    """Finding 2: a service with two different confirmed codes, in both orders. D1 leaves
    the question's procedure code unknown, D2 needs the input (staff_only), claim_v3 refuses
    without a row, and `av_bound_request` itself reports `procedure_code` missing - it never
    picks one of the codes. Zero submissions; staff VERIFY from the evaluator."""
    s1 = {**S1, "codes": [{"code": c, "confirmed": True} for c in codes]}
    inst, ref, _p, rev = setup3(install, services=[s1], routing=routing_benefit_proc)
    b1 = b3.key_of(inst, ref, "B", "S1")
    q = b3.assessed(inst, ref, b1)
    assert q["scope"].get("procedure_code") in (None, "unknown"), q["scope"]
    assert q["route"]["availability"] == "staff_only", q["route"]
    bound = _bound_request(inst, ref, rev, "SIM.benefit_proc.v1", b1)
    assert bound["missing"] == "procedure_code" and bound["request"] is None
    assert d.outcome(b3.claim_v3(inst, ref, b1, rev)) == "route_unavailable"
    payer = b3.SimPayer3()
    assert run(inst, payer, ref, b1) == "route_unavailable"
    assert b.attempts_of(inst, ref) == [] and payer.submits == []
    ob = obligation_for(inst, ref, b1)
    assert (ob["mode"], ob["state"], ob["action"]) == ("staff", "ready", "VERIFY")


def test_d3b_c2_the_single_confirmed_code_is_the_one_sent(install: b.D3BInstall) -> None:
    """Finding 2 control: one confirmed code (another unconfirmed) -> exactly that code is
    bound and appears in the outbound request's inputs."""
    s1 = {**S1, "codes": [{"code": "99213", "confirmed": True},
                          {"code": "99215", "confirmed": False}]}
    inst, ref, _p, rev = setup3(install, services=[s1], routing=routing_benefit_proc)
    b1 = b3.key_of(inst, ref, "B", "S1")
    assert b3.assessed(inst, ref, b1)["route"]["operation_ref"] == "SIM.benefit_proc.v1"
    bound = _bound_request(inst, ref, rev, "SIM.benefit_proc.v1", b1)
    assert bound["missing"] is None and bound["request"]["inputs"]["procedure_code"] == "99213"
    payer = b3.SimPayer3()
    assert run(inst, payer, ref, b1) == "settled"
    (row,) = b.attempts_of(inst, ref)
    sent = dict(payer.requests)[str(row[0])]["request"]
    assert sent["inputs"]["procedure_code"] == "99213"


def test_d3b_c3_inconclusive_escalation_is_the_negative_network_case_only(
        install: b.D3BInstall) -> None:
    """Finding 3: (a) an ORDINARY inconclusive own-question answer (finding `inconclusive`,
    accepted for every type) settles as evidence only - no staff item, no budget row, the
    question stays open and its automatic route stays eligible (a second run is a fresh
    attempt that settles): the slice-2 disposition, unchanged. (b) The negative-N escalation
    stands (B29) and is the case where no further automatic route remains - pinned from the
    operation catalog."""
    inst, ref, _p, rev = setup3(install)
    b1, n = b3.key_of(inst, ref, "B", "S1"), b3.key_of(inst, ref, "N")
    got = b3.claim_v3(inst, ref, b1, rev)
    a1, epoch = str(got["attempt_id"]), int(got["lease_epoch"])
    assert d.outcome(b.authorize_send_v2(inst, a1, d.W1, epoch, rev)) == "authorized"
    odd = {"status": "answered", "answers": [{"question_key": b1, "finding": "inconclusive",
                                               "value": {"kind": "inconclusive"}}]}
    assert d.outcome(b3.receive_v2(inst, a1, d.W1, epoch, odd)) == "settled"
    assert b3.evidence_kinds(inst, ref, b1) == [(rev, "inconclusive", "inconclusive")]
    assert b3.staff_rows(inst, ref) == []
    assert d.q(inst, "SELECT count(*) FROM {s}.m05_av_retry_budget WHERE appointment_ref = %s",
               (ref,))[0][0] == 0
    published(inst, ref)
    assert b3.assessed(inst, ref, b1)["adequacy"] != "adequate"
    assert b3.assessed(inst, ref, b1)["route"]["availability"] == "automatic_available"
    payer = b3.SimPayer3({(b3.N_OP, 1): "negative"})
    assert run(inst, payer, ref, b1, d.W2) == "settled"                 # eligible again
    assert b3.evidence_kinds(inst, ref, b1)[-1] == (rev, "covered", "covered")
    assert b3.staff_rows(inst, ref) == []
    # (b) negative N on N_OP: the approved escalation. The catalog holds no other AUTOMATIC
    # operation answering network_participation (the only other answerer is the
    # staff-assisted portal), so "no further automatic route remains" holds for N by
    # construction - pinned from the catalog, not assumed.
    from haloflow.m05.routing.catalog import CATALOG

    automatic_n = sorted(op for op, spec in CATALOG.items()
                         if "network_participation" in spec["answers"]
                         and spec["execution_mode"] == "automatic")
    assert automatic_n == [b3.N_OP], automatic_n
    assert run(inst, payer, ref, n) == "settled"
    assert b3.evidence_kinds(inst, ref, n) == [(rev, "inconclusive", "not_participating")]
    assert b3.scope_budget(inst, ref, n, b3.N_OP)["exhausted"] is True
    assert [(r[1], r[2]) for r in b3.staff_rows(inst, ref)] == [(n, "inconclusive")]
    (entry,) = [w for w in b3.work_entries(inst, ref) if w.get("question_type") == "N"]
    assert entry["recovery"] == "exhausted"
    assert all(w.get("recovery") is None for w in b3.work_entries(inst, ref)
               if w.get("question_type") == "B")                   # B: no escalation
    assert [r["operation_ref"] for (_a, r) in payer.requests] == [b3.B_OP, b3.N_OP]
