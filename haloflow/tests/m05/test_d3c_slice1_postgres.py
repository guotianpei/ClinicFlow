"""Appointment verification D3c-1: staff resolution (RED BY DESIGN on a648c45).

Rows W01-W20 (+W05b, W08a-c), K01-K13, P01-P05, C01-C07 (+C03a-e, C04b), G01, G03-G05g
of the frozen packet (v1 8b6d4d0d... + v1r1 delta 39cd310a... + Codex's freeze ruling
2026-12-03T02:32:59Z). G02 and G05g-upgrade live in `test_d3c_slice1_retained_postgres.py`.
Pins: "D3C-1 INTERFACE PINS" in the `d3c_support` docstring.

Expected first cause on a648c45: `build_synthetic_registry()` has no `include_d3c`
(TypeError at installation) for every row; in witness mode (`D3C_WITNESS=1`, test-side
only) every row reaches its next missing interface (`m05_av_staff_prepare`,
`m05_av_publish_v2`, `m05_create_item_v4` refusing `av_*` at step 1, the absent
`m05_av_work_state`, `AppointmentVerificationPublisher`). Rows marked CONTROL pass on
a648c45 once their fixture reaches them.

Time: `b.advance` moves av_now() and the fixture clock together; no wall clock in any
assertion. Zero port calls = the payer's receipt log is unchanged.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import d3a_support as d
import d3b3_support as b3
import d3b_support as b
import d3c_support as c
import m02_support
import psycopg
import pytest

pytestmark = pytest.mark.postgres

M_OP = b.MEMBERSHIP_OP
S1 = {"service_id": "S1", "category": "consult", "confirmed": True}
S2 = {"service_id": "S2", "category": "consult", "confirmed": True}
S1_CODED = {**S1, "codes": [{"code": "99213", "confirmed": True}]}
LABEL_FORBIDDEN = re.compile(r"(paid|payment|covered by|your insurance|eligible for)", re.I)


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[c.D3CInstall]:
    yield from c.module_install(request, m02_ids, m05_reset, f"d3c1:{request.node.name}")


def at(seconds: float) -> str:
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=seconds)
    return base.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


_TICK = [0]


def later() -> str:
    _TICK[0] += 1
    return at(_TICK[0])


def run(inst: Any, payer: Any, ref: str, key: str, worker: str = d.W1) -> str:
    return asyncio.run(b.run_once(inst, payer, ref, key, worker))


def published(inst: Any, ref: str) -> None:
    assert d.outcome(d.reassess(inst, ref, later())) in ("published", "already_current")


# --- routing fixtures --------------------------------------------------------------------------


def routing_staff_network(inst: Any) -> dict[str, Any]:
    """The common W fixture: M and B automatic, N staff-assisted (PORTAL held)."""
    return b3.routing_put(inst, [
        {"capability_key": "membership", "operation_ref": M_OP},
        {"capability_key": "service_benefit", "operation_ref": b3.B_OP},
        {"capability_key": "network_participation", "operation_ref": b3.N_OP,
         "execution_mode": "staff_assisted"}],
        permissions=[*b3.ALL_PERMISSIONS, "PORTAL"], readiness=b3.readiness_for(b3.B_OP, b3.N_OP))


def routing_no_benefit(inst: Any) -> dict[str, Any]:
    """W13: B has no automatic route at all (no service_benefit capability)."""
    return b3.routing_put(inst, [
        {"capability_key": "membership", "operation_ref": M_OP},
        {"capability_key": "network_participation", "operation_ref": b3.N_OP}],
        permissions=b3.ALL_PERMISSIONS, readiness=b3.readiness_for(b3.N_OP))


def routing_b_via(inst: Any, *ops: str) -> dict[str, Any]:
    """C04b: service_benefit through the given catalogued operations, M on membership."""
    caps = [{"capability_key": "membership", "operation_ref": M_OP}]
    caps += [{"capability_key": "service_benefit", "operation_ref": op} for op in ops]
    return b3.routing_put(inst, caps, permissions=b3.ALL_PERMISSIONS,
                          readiness=b3.readiness_for(*ops))


def setup(install: Any, *, types: tuple[str, ...] = ("M", "B", "N"),
          services: list[dict[str, Any]] | None = None, routing: Any = routing_staff_network,
          days: float = 3, settle_b: bool = True, **cov: Any) -> tuple[Any, str, str, int]:
    """Ready E2, policy, routing, staff, one appointment (default S1, member MEM-0001),
    synced and published; the automatic M (and B, `settle_b`) are settled first so the
    zero-call oracle is attributable to the action under test (Codex W01-W06)."""
    inst = d.ready(install)
    d.set_policy(inst, c.policy_bundle(types))
    assert d.outcome(routing(inst)) == "applied"
    c.seed_staff(inst)
    cov.setdefault("member_id", c.MEMBER_ID)
    ref, patient, _rev = d.appointment(inst, days=days, **cov)
    assert d.outcome(d.services_put(inst, ref, 1, services or [S1])) == "applied"
    rev = int(d.sync(inst, ref)["revision"])
    assert d.outcome(d.reassess(inst, ref, at(-5))) == "published"
    payer = b3.SimPayer3()
    keys = b3.keys_by_type(inst, ref)
    if keys.get("M"):                       # absent while the category is unconfirmed (W16)
        assert run(inst, payer, ref, keys["M"][0]) == "settled"
    if settle_b and keys.get("B") and routing is not routing_no_benefit:
        assert run(inst, payer, ref, b3.key_of(inst, ref, "B", "S1")) == "settled"
    inst.payer = payer  # type: ignore[attr-defined]
    return inst, ref, patient, rev


def pass_(inst: Any, ref: str) -> dict[str, Any]:
    """One real publisher pass (publish_v2 -> observations -> items)."""
    got = c.publish(inst, ref)
    assert "refused" not in got, got
    return got


def key_n(inst: Any, ref: str) -> str:
    return b3.key_of(inst, ref, "N")


def obligation_key(inst: Any, ref: str, qtype: str, service_id: str | None = None) -> str:
    """The open obligation key of a question (from the published assessment)."""
    q = next(x for x in d.gw(inst, "m05_av_questions", appointment_ref=ref)["questions"]
             if x["type"] == qtype and (service_id is None
                                        or x.get("scope", {}).get("service_id") == service_id))
    rows = [o for o in b3.obligations(inst, ref) if o.get("question_type") == q["type"]
            and o.get("scope") == q["scope"] and o.get("state") != "closed"]
    assert len(rows) == 1, (qtype, rows)
    return str(rows[0]["key"])


def ws(inst: Any, ref: str, key: str, occurrence: int = 1) -> dict[str, Any]:
    rows = [w for w in c.work_state(inst, ref)
            if w["obligation_key"] == key and w["occurrence"] == occurrence]
    assert len(rows) == 1, (key, occurrence, c.work_state(inst, ref))
    return rows[0]


def answer(finding: str, channel: str = "payer_phone", **scope: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"kind": "answer", "finding": finding, "observed_at": at(-1),
                            "channel": channel}
    if scope:
        body["scope"] = scope
    return body


def contact(channel: str = "payer_phone", level: str = "sent", awaiting: bool = False,
            **extra: Any) -> dict[str, Any]:
    return {"kind": "contact", "channel": channel, "claim_level": level,
            "awaiting_reply": awaiting, **extra}


def receipts(inst: Any) -> list[str]:
    return list(inst.payer.receipts)


# ==================================================================================================
# W - work and actions
# ==================================================================================================


def test_d3c_w01_packet_fields_and_non_obligation_refused(install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    got = c.staff_prepare(inst, ref, k, "claim")
    p = got["packet"]
    assert p["question"]["type"] == "N" and p["service"]["service_date"]
    assert p["insurance"]["member_last4"] == c.MEMBER_ID[-4:]
    assert c.MEMBER_ID not in json.dumps(got)
    assert [e["question_type"] for e in p["known_evidence"]] == ["M", "B"]
    assert p["prior_attempts"] == [] and p["channel"]["route"] == "staff_only"
    assert p["channel"]["approved_destination"] == "PORTAL"
    assert p["capture"]["required"] == ["finding", "scope.provider", "observed_at", "channel"]
    assert "VERIFY" in p["authorized_actions"]
    assert set(got["token"]) == {"case_version", "context_revision", "assessment_revision",
                                 "obligation_version", "evidence_high_water",
                                 "input_fingerprint", "generation", "occurrence"}
    assert c.code_of(lambda: c.staff_prepare(inst, ref, "0" * 64, "claim")) == "NOT_OPEN"


def test_d3c_w02_staff_answer_closes_the_obligation_with_zero_calls(
        install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    before = receipts(inst)
    got = c.prepare_and_apply(inst, ref, k, "record_evidence",
                              answer("participating", provider="PRV1"), idempotency_key="w02")
    assert got["outcome"] == "ok", got
    (row,) = c.staff_evidence(inst, ref)
    assert row["lineage_key"] == f"staff:{k}:1" and row["source_version"] == 1
    origin = row["content"]["origin"]
    assert (origin["channel"], origin["reference"], origin["author"]) == ("payer_phone",
                                                                            "unavailable", c.ST1)
    assert row["content"]["authority"] == "payer_via_staff"
    assert d.current(inst, ref)[2] is True                     # stale
    pass_(inst, ref)
    w = ws(inst, ref, k)
    assert (w["state"], w["closed_basis"]) == ("closed", "completed")
    (item,) = [i for i in c.av_items(inst, ref) if i[1] == w["source_event_id"]]
    assert item[3] == "av_completed"
    assert receipts(inst) == before


def test_d3c_w03_benefit_answer_without_procedure_scope_is_malformed(
        install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install, routing=routing_no_benefit, settle_b=False)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "B", "S1")
    before = c.table_counts(inst, ("m05_av_evidence", "m05_av_contacts"))
    got = c.prepare_and_apply(inst, ref, k, "record_evidence", answer("covered"))
    assert (got["outcome"], got["fields"]) == ("MALFORMED", ["scope.procedure_code"])
    assert c.table_counts(inst, ("m05_av_evidence", "m05_av_contacts")) == before
    assert c.audit_count(inst, ref, "staff_refused") == 1


def test_d3c_w04_contact_is_a_claim_not_evidence(install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    rev_before = c.indicator(inst, ref)["assessment_revision"]
    got = c.prepare_and_apply(inst, ref, k, "record_evidence",
                              contact("emr_record", "staff_reported_completed"))
    assert got["outcome"] == "ok"
    assert len(c.contacts(inst, ref)) == 1 and c.staff_evidence(inst, ref) == []
    assert c.indicator(inst, ref)["assessment_revision"] == rev_before
    assert ws(inst, ref, k)["state"] == "open"
    got = c.prepare_and_apply(inst, ref, k, "record_evidence",
                              contact("emr_record", "independently_confirmed"))
    assert (got["outcome"], got["fields"]) == ("MALFORMED", ["claim_level"])


def test_d3c_w05_awaiting_reply_waits_then_wakes_once_at_review(install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    before = receipts(inst)
    review_at = at(4 * 3600)
    got = c.prepare_and_apply(inst, ref, k, "record_evidence",
                              contact(awaiting=True, waiting_reason="payer", review_at=review_at))
    assert got["outcome"] == "ok"
    pass_(inst, ref)
    w = ws(inst, ref, k)
    assert (w["state"], w["waiting_reason"]) == ("waiting", "payer")
    (entry,) = [e for e in b3.work_entries(inst, ref) if e.get("question_type") == "N"]
    assert entry["contact"] == "awaiting_reply" and entry["state"] == "waiting"
    (ob,) = [o for o in b3.obligations(inst, ref) if o.get("question_type") == "N"
             and o.get("state") != "closed"]
    acts = [a for a in b3.actions(inst, ref) if a.get("obligation_key") == ob["key"]]
    assert acts[0]["code"] == "WAIT_REPLY" and ob["state"] == "waiting"
    b.advance(inst, inst.payer, 4 * 3600 + 1)
    assert c.review_tick(inst)["woken"] == 1
    assert d.current(inst, ref)[2] is True
    pass_(inst, ref)
    (ob,) = [o for o in b3.obligations(inst, ref) if o.get("question_type") == "N"
             and o.get("state") != "closed"]
    acts = [a for a in b3.actions(inst, ref) if a.get("obligation_key") == ob["key"]]
    assert acts[0]["code"] == "REVIEW_REPLY" and ob["state"] == "ready"
    assert c.review_tick(inst)["woken"] == 0                    # one wake per review_at
    assert c.audit_count(inst, ref, "review_woken") == 1
    assert receipts(inst) == before


def test_d3c_w05b_earlier_review_rearms_and_clearing_waiting_reopens(
        install: c.D3CInstall) -> None:
    """Codex binding W05b: the wake marker clears atomically when review_at changes; exactly
    one wake for the revised schedule, zero on a second tick; time stays monotonic."""
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    first = at(3600)
    assert c.prepare_and_apply(inst, ref, k, "record_evidence", contact(
        awaiting=True, waiting_reason="payer", review_at=first))["outcome"] == "ok"
    b.advance(inst, inst.payer, 3601)
    assert c.review_tick(inst)["woken"] == 1
    pass_(inst, ref)
    # move the review EARLIER than the woken instant, relative to the new now: re-arm
    earlier = at(0)
    assert c.prepare_and_apply(inst, ref, k, "reassign", {
        "queue": "verification", "waiting_reason": "payer",
        "review_at": earlier})["outcome"] == "ok"
    assert ws(inst, ref, k)["review_woken_at"] is None
    b.advance(inst, inst.payer, 2)
    assert c.review_tick(inst)["woken"] == 1
    assert c.review_tick(inst)["woken"] == 0
    # clearing the wait returns the obligation to open and removes WAIT_REPLY
    assert c.prepare_and_apply(inst, ref, k, "record_evidence",
                               contact(awaiting=False))["outcome"] == "ok"
    assert (ws(inst, ref, k)["state"], d.current(inst, ref)[2]) == ("open", True)
    pass_(inst, ref)
    (ob,) = [o for o in b3.obligations(inst, ref) if o.get("question_type") == "N"
             and o.get("state") != "closed"]
    acts = [a for a in b3.actions(inst, ref) if a.get("obligation_key") == ob["key"]]
    assert acts[0]["code"] != "WAIT_REPLY" and ob["state"] == "ready"


def test_d3c_w06_waiting_needs_review_at_and_no_second_item(install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    got = c.prepare_and_apply(inst, ref, k, "reassign",
                              {"queue": "verification", "waiting_reason": "patient"})
    assert (got["outcome"], got["fields"]) == ("MALFORMED", ["review_at"])
    got = c.prepare_and_apply(inst, ref, k, "reassign", {
        "queue": "verification", "waiting_reason": "patient", "review_at": at(86400)})
    assert got["outcome"] == "ok" and ws(inst, ref, k)["version"] == 2
    b.advance(inst, inst.payer, 86401)
    c.review_tick(inst)
    pass_(inst, ref)
    assert len([i for i in c.av_items(inst, ref) if i[2] == "av_verification"]) == 1


@pytest.mark.parametrize("dtype", c.DISPOSITION_TYPES)
def test_d3c_w07_each_owner_approved_disposition_type_is_accepted(
        install: c.D3CInstall, dtype: str) -> None:
    inst, ref, _p, _rev = setup(install, types=("M",), settle_b=False, routing=routing_no_benefit)
    inst.payer.script[(M_OP, 2)] = "negative"
    d.q(inst, "DELETE FROM {s}.m05_av_evidence WHERE appointment_ref = %s", (ref,))
    assert run(inst, inst.payer, ref, b3.key_of(inst, ref, "M"), d.W2) == "settled"
    published(inst, ref)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "M")
    km = b3.key_of(inst, ref, "M")
    got = c.prepare_and_apply(inst, ref, k, "disposition", {
        "type": dtype, "reason": "patient will self-attest",
        "remaining": {km: "accepted_unresolved"}})
    assert got["outcome"] == "ok", got
    assert [r[1] for r in c.dispositions(inst, ref)] == [dtype]


def test_d3c_w07_disposition_type_and_reason_are_validated(install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install, types=("M",), settle_b=False, routing=routing_no_benefit)
    inst.payer.script[(M_OP, 2)] = "negative"
    d.q(inst, "DELETE FROM {s}.m05_av_evidence WHERE appointment_ref = %s", (ref,))
    assert run(inst, inst.payer, ref, b3.key_of(inst, ref, "M"), d.W2) == "settled"
    published(inst, ref)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "M")
    km = b3.key_of(inst, ref, "M")
    p = c.staff_prepare(inst, ref, k, "disposition")["packet"]
    ranked = [a["code"] for a in b3.actions(inst, ref)]
    assert p["authorized_actions"] == [x for x in ranked if x in p["authorized_actions"]]
    assert {"DISPOSE", "HANDOFF_AUTH"} & set(p["authorized_actions"])
    rem = {km: "accepted_unresolved"}
    for body, field in (({"type": "write_off", "reason": "x", "remaining": rem}, "type"),
                        ({"type": "reschedule", "remaining": rem}, "reason"),
                        ({"type": "reschedule", "reason": "   ", "remaining": rem}, "reason")):
        got = c.prepare_and_apply(inst, ref, k, "disposition", body)
        assert (got["outcome"], got["fields"]) == ("MALFORMED", [field]), body
    assert c.dispositions(inst, ref) == []
    # static control: no D3c statement body writes coverage, messages or EHR tables
    from haloflow.m05 import av_staff_units as units  # the D3c-1 module (pin)
    rendered = "\n".join(str(v) for v in vars(units).values() if isinstance(v, str))
    for forbidden in ("m05_el_coverages", "m05_av_contexts SET", "_messages", "patient_contacts"):
        assert not re.search(rf"(INSERT INTO|UPDATE|DELETE FROM)\s+\{{schema\}}\.\w*{forbidden}",
                             rendered), forbidden


def test_d3c_w08_no_path_closes_an_obligation_without_evidence(install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    assert c.prepare_and_apply(inst, ref, k, "record_evidence",
                               contact("emr_record", "staff_reported_completed"))["outcome"] == "ok"
    # W08a unknown action
    assert c.code_of(lambda: c.staff_prepare(inst, ref, k, "close")) == "MALFORMED"
    # W08b recognised action not authorised on this assessment (no DISPOSE for an open N)
    tok = c.staff_prepare(inst, ref, k, "disposition")["token"]
    got = c.staff_apply(inst, ref, k, "disposition", tok, {
        "type": "reschedule", "reason": "x",
        "remaining": {key_n(inst, ref): "accepted_unresolved"}})
    assert got["outcome"] == "ACTION_NOT_AUTHORIZED"
    # W08c v4 resolve on the AV item (t202)
    (item,) = [i for i in c.av_items(inst, ref) if i[1] == ws(inst, ref, k)["source_event_id"]]
    assert v4_code(inst, item[0], "resolve", outcome_code="reached_no_change") == "V5_REQUIRED"
    assert ws(inst, ref, k)["state"] == "open"


def v4_code(inst: Any, item_id: str, action: str, **fields: Any) -> str:
    """A v4 mutation through the real `m05_apply_action_v4` gateway (the E3b entry point)."""
    command = {"schema_version": 1, "item_id": item_id, "client_action_id": str(uuid.uuid4()),
               "expected_version": 1, "type": action, **fields,
               "attribution": {**st_attr(), "principal_kind": "actor"}}
    import sa_support as sa
    return c.code_of(lambda: sa.call(inst, "m05_apply_action_v4", command))


def st_attr() -> dict[str, Any]:
    import sa_support as sa
    return sa.attribution(c.ST1, kind="actor")


def negative_m_fixture(install: Any, *, types: tuple[str, ...] = ("M",)
                       ) -> tuple[Any, str, str, str]:
    """AP2: M answered inactive (negative) -> the assessment opens a `disposition` obligation
    (OBL-BR-RESOLVED-DISPOSITION); returns (inst, ref, obligation key, M question key)."""
    inst, ref, _p, _rev = setup(install, types=types, settle_b=False, routing=routing_no_benefit)
    inst.payer.script[(M_OP, 2)] = "negative"
    d.q(inst, "DELETE FROM {s}.m05_av_evidence WHERE appointment_ref = %s", (ref,))
    assert run(inst, inst.payer, ref, b3.key_of(inst, ref, "M"), d.W2) == "settled"
    published(inst, ref)
    pass_(inst, ref)
    rows = [o for o in b3.obligations(inst, ref) if o.get("state") != "closed"]
    disp = [o for o in rows if o.get("type") == "disposition"]
    assert len(disp) == 1, rows
    return inst, ref, str(disp[0]["key"]), b3.key_of(inst, ref, "M")


def test_d3c_w09_disposition_closes_with_basis_disposition(install: c.D3CInstall) -> None:
    inst, ref, k, km = negative_m_fixture(install)
    (item,) = c.av_items(inst, ref)
    assert item[2] == "av_disposition"                           # derived from the real D1 output
    got = c.prepare_and_apply(inst, ref, k, "disposition", {
        "type": "proceed_clinic_risk", "reason": "patient will self-attest",
        "remaining": {km: "accepted_unresolved"}})
    assert got["outcome"] == "ok", got
    (row,) = c.dispositions(inst, ref)
    assert row[1] == "proceed_clinic_risk" and row[2] == d.digest_of("patient will self-attest")
    assert [t[2] for t in c.staff_text(inst, ref)] == ["reason"]
    pass_(inst, ref)
    (ob,) = [o for o in b3.obligations(inst, ref) if o.get("key") == k]
    assert ob["state"] == "closed" and ob.get("basis") == "disposition"
    ind = c.indicator(inst, ref)
    assert (ind["disposition_based"], ind["verified"], ind["follow_up"]) == (True, False, "no")
    assert ind["negative_findings"] == [{"question_type": "M", "finding": "inactive"}]
    w = ws(inst, ref, k)
    assert (w["state"], w["closed_basis"]) == ("closed", "disposition")
    (item,) = c.av_items(inst, ref)
    assert item[3] == "av_disposition"


def test_d3c_w10_remaining_must_cover_every_open_question(install: c.D3CInstall) -> None:
    inst, ref, k, km = negative_m_fixture(install)
    got = c.prepare_and_apply(inst, ref, k, "disposition", {
        "type": "proceed_clinic_risk", "reason": "x", "remaining": {}})
    assert (got["outcome"], got["fields"]) == ("MALFORMED", [km])
    assert c.dispositions(inst, ref) == [] and c.staff_text(inst, ref) == []


def test_d3c_w11_new_context_revision_keeps_the_historical_closure(install: c.D3CInstall) -> None:
    inst, ref, k, km = negative_m_fixture(install)
    assert c.prepare_and_apply(inst, ref, k, "disposition", {
        "type": "proceed_clinic_risk", "reason": "x",
        "remaining": {km: "accepted_unresolved"}})["outcome"] == "ok"
    pass_(inst, ref)
    assert d.outcome(d.services_put(inst, ref, 2, [S1, S2])) == "applied"
    assert d.outcome(d.sync(inst, ref)) == "created"
    published(inst, ref)
    pass_(inst, ref)
    old = ws(inst, ref, k)
    assert (old["state"], old["closed_basis"]) == ("closed", "disposition")   # not ceased
    new = [w for w in c.work_state(inst, ref) if w["state"] != "closed"]
    assert new and all(w["reopened_from"] == k for w in new if w["reopened_from"])
    assert all(w["occurrence"] == 1 for w in new)
    request = d.snapshot(inst, ref)["request"]
    assert request["work"]["dispositions"] == []                   # revision-bound
    assert not any(e.get("state") == "closed" for e in request["work"]["obligations"])


def test_d3c_w12_correction_after_closure_reopens_as_new_occurrence(
        install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    assert c.prepare_and_apply(inst, ref, k, "record_evidence",
                               answer("participating", provider="PRV1"))["outcome"] == "ok"
    pass_(inst, ref)
    (first,) = c.staff_evidence(inst, ref)
    assert ws(inst, ref, k)["state"] == "closed"
    # Codex W12: a fresh, authorised preparation path for the closed occurrence; the
    # correction binds the superseded lineage row exactly
    tok = c.staff_prepare(inst, ref, k, "correct_evidence", c.ST1, occurrence=1)["token"]
    body = {"kind": "answer", "finding": "not_participating", "observed_at": at(-1),
            "channel": "payer_phone", "scope": {"provider": "PRV1"},
            "supersedes": {"seq": first["seq"], "source_version": 1}}
    for bad in ({**body, "supersedes": {"seq": first["seq"] + 99, "source_version": 1}},
                {**body, "supersedes": {"seq": first["seq"], "source_version": 7}}):
        got = c.staff_apply(inst, ref, k, "correct_evidence", tok, bad, c.ST1)
        assert got["outcome"] == "MALFORMED", got
    assert c.code_of(lambda: c.staff_apply(inst, ref, k, "correct_evidence", tok, body,
                                           c.XT)) == "FORBIDDEN"
    assert len(c.staff_evidence(inst, ref)) == 1
    got = c.staff_apply(inst, ref, k, "correct_evidence", tok, body, c.ST1)
    assert got["outcome"] == "ok", got
    rows = c.staff_evidence(inst, ref)
    assert [r["source_version"] for r in rows] == [1, 2]
    pass_(inst, ref)
    second = ws(inst, ref, k, 2)
    assert second["predecessor_occurrence"] == 1 and second["state"] == "open"
    assert ws(inst, ref, k, 1)["state"] == "closed"
    assert len({i[1] for i in c.av_items(inst, ref)}) == 2
    # closed rows are immutable: ordinary staff actions and direct updates
    assert c.code_of(lambda: c.staff_apply(inst, ref, k, "claim", tok, {}, c.ST1)) in (
        "OCCURRENCE_CLOSED", "CONFLICT")
    with pytest.raises(psycopg.Error, match="OCCURRENCE_CLOSED"):
        import sa_support as sa
        sa.admin(inst, f"UPDATE {inst.schema}.m05_av_work_state SET owner = 'x' WHERE"
                 " appointment_ref = %s AND obligation_key = %s AND occurrence = 1", (ref, k))


def test_d3c_w13_one_item_per_logical_obligation_and_trace(install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install, routing=routing_no_benefit, settle_b=False)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "B", "S1")
    first = c.av_items(inst, ref)
    assert [i[2] for i in first] == ["av_verification"]
    calls = c.publisher_calls()
    got = pass_(inst, ref)                                        # W13a normal replay
    assert got["outcome"] == "already_current" and got.get("creates", 0) == 0
    assert c.av_items(inst, ref) == first and c.publisher_calls() == calls + 1
    w = ws(inst, ref, k)
    got = c.create_item(inst, w["source_event_id"], "av_verification")   # W13b duplicate
    assert (got["created_or_existing"], got["item_id"]) == ("existing", first[0][0])
    p = c.packet(inst, ref, k)
    assert [e["question_type"] for e in p["known_evidence"]] == ["M"]
    assert p["residual_question"]["type"] == "B" and p["queue"] == "verification"
    assert p["owner"] is None and p["due"] is not None
    d.q(inst, "UPDATE {s}.m05_av_contexts SET trace_id = 'trace-at46' WHERE appointment_ref = %s",
        (ref,))


def test_d3c_w14_negative_coverage_with_auth_needs_no_repeated_question(
        install: c.D3CInstall) -> None:
    inst, ref, _k, _km = negative_m_fixture(install, types=("M", "A"))
    before = len(b.attempts_of(inst, ref))
    ind = c.indicator(inst, ref)
    assert ind["follow_up"] == "yes"
    types = sorted(o["type"] for o in b3.obligations(inst, ref) if o.get("state") != "closed")
    assert types == ["disposition", "handoff_auth"]
    codes = [a["code"] for a in b3.actions(inst, ref)]
    assert set(codes) <= {"DISPOSE", "HANDOFF_AUTH"} and codes
    published(inst, ref)
    pass_(inst, ref)
    assert len(b.attempts_of(inst, ref)) == before and len(receipts(inst)) == 1


def test_d3c_w15_documentation_counted_separately_and_ranking_deterministic(
        install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install, settle_b=False)
    inst.payer.script[(b3.B_OP, 1)] = "timeout_not_received"
    assert run(inst, inst.payer, ref, b3.key_of(inst, ref, "B", "S1")) != "settled"
    d.q(inst, "SELECT {s}.m05_av_test_inject_work(%s, %s)",
        (ref, json.dumps({"type": "documentation", "state": "open"})))   # D3c-3 seam
    published(inst, ref)
    pass_(inst, ref)
    ind1 = c.indicator(inst, ref)
    assert ind1["follow_up"] == "yes"
    assert (len(ind1["requires_staff"]), len(ind1["awaiting_automation"]),
            len(ind1["documentation"])) == (1, 1, 1)
    assert all(o["type"] != "documentation" for o in ind1["requires_staff"])
    assert c.indicator(inst, ref)["next_action"] == ind1["next_action"]
    k = obligation_key(inst, ref, "N")
    assert c.prepare_and_apply(inst, ref, k, "record_evidence",
                               answer("participating", provider="PRV1"))["outcome"] == "ok"
    pass_(inst, ref)
    ind2 = c.indicator(inst, ref)
    assert (len(ind2["requires_staff"]), len(ind2["awaiting_automation"]),
            len(ind2["documentation"])) == (0, 1, 1)


def ambiguous_fixture(install: Any) -> tuple[Any, str, str]:
    inst, ref, _p, _rev = setup(install, services=[{**S1, "confirmed": False}],
                                settle_b=False)                 # unconfirmed category
    published(inst, ref)
    pass_(inst, ref)
    rows = [o for o in b3.obligations(inst, ref) if o.get("type") == "clarification"
            and o.get("state") != "closed"]
    assert len(rows) == 1, b3.obligations(inst, ref)        # CLARIFY_CATEGORY (D1 output)
    return inst, ref, str(rows[0]["key"])


def test_d3c_w16_clarification_answer_normalises_from_confirmed_input(
        install: c.D3CInstall) -> None:
    inst, ref, k = ambiguous_fixture(install)
    before = receipts(inst)                     # whatever ran under both readings (disclosed)
    got = c.prepare_and_apply(inst, ref, k, "record_evidence", {
        "kind": "clarification_answer", "dim": "category", "value": "office_visit",
        "channel": "emr_record", "observed_at": at(-1)})
    assert got["outcome"] == "ok", got
    pass_(inst, ref)
    assert ws(inst, ref, k)["closed_basis"] == "completed"
    assert b3.keys_by_type(inst, ref).get("B")                   # B(S1) instantiated
    assert receipts(inst) == before


def test_d3c_w17_no_payment_wording_in_user_facing_labels(install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    p = c.packet(inst, ref, k)
    ind = c.indicator(inst, ref)
    from haloflow.m05.av_staff_labels import LABELS  # the fixed GOV-04 table (pin)
    strings = [*LABELS.values(), str(p["why_required"]), str(p["channel"]["approved_destination"]),
               *(str(x.get("label", "")) for x in p["capture"].get("fields", [])),
               str(p["residual_question"].get("label", "")),
               *(str(v) for v in p["labels"].values()),
               *(str(v) for v in ind.get("labels", {}).values())]
    assert not [s for s in strings if LABEL_FORBIDDEN.search(s)], strings
    assert set(p["labels"]) <= set(LABELS)


def test_d3c_w18_patient_report_cannot_confirm_a_clinical_service(install: c.D3CInstall) -> None:
    inst, ref, k = ambiguous_fixture(install)
    body = {"kind": "clarification_answer", "dim": "category", "value": "office_visit",
            "channel": "patient_provided", "observed_at": at(-1)}
    got = c.prepare_and_apply(inst, ref, k, "record_evidence", body)
    assert (got["outcome"], got["fields"]) == ("MALFORMED", ["channel"])
    assert c.code_of(lambda: c.prepare_and_apply(inst, ref, k, "record_evidence",
                                                 {**body, "clinic_confirmed": True},
                                                 c.ST2)) == "FORBIDDEN"
    assert ws(inst, ref, k)["state"] == "open"
    got = c.prepare_and_apply(inst, ref, k, "record_evidence", {**body, "clinic_confirmed": True},
                              c.ST3)
    assert got["outcome"] == "ok", got
    (row,) = c.staff_evidence(inst, ref)
    assert (row["content"]["authority"], row["content"]["clinic_confirmed_by"]) == ("patient",
                                                                                      c.ST3)
    pass_(inst, ref)
    assert ws(inst, ref, k)["closed_basis"] == "completed"
    # site via patient_provided is accepted without confirmation; an M answer is not
    n = obligation_key(inst, ref, "N")
    got = c.prepare_and_apply(inst, ref, n, "record_evidence", {
        "kind": "clarification_answer", "dim": "site", "value": "SITE1",
        "channel": "patient_provided", "observed_at": at(-1)})
    assert got["outcome"] == "ok" and c.staff_evidence(inst, ref)[-1]["content"][
        "clinic_confirmed_by"] is None
    got = c.prepare_and_apply(inst, ref, n, "record_evidence",
                              answer("active", "patient_provided"))
    assert (got["outcome"], got["fields"]) == ("MALFORMED", ["channel"])


def test_d3c_w19_channel_environment_mismatch_is_rejected_evidence(
        install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    c.set_channel_environment(inst, "payer_portal", "sandbox")
    assert c.prepare_and_apply(inst, ref, k, "record_evidence", answer(
        "participating", "payer_portal", provider="PRV1"))["outcome"] == "ok"
    (row,) = c.staff_evidence(inst, ref)
    assert row["content"]["environment"] == "sandbox"
    pass_(inst, ref)
    assert ws(inst, ref, k)["state"] == "open"
    p = c.packet(inst, ref, k)
    rejected = [e for e in p["known_evidence"] if e["status"] == "rejected"]
    assert rejected and rejected[0]["reason"] == "environment_mismatch"
    assert c.prepare_and_apply(inst, ref, k, "record_evidence", answer(
        "participating", "payer_phone", provider="PRV1"))["outcome"] == "ok"
    pass_(inst, ref)
    assert ws(inst, ref, k)["state"] == "closed"


def test_d3c_w20_other_channel_requires_a_limitation_note(install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    got = c.prepare_and_apply(inst, ref, k, "record_evidence", contact("other"))
    assert (got["outcome"], got["fields"]) == ("MALFORMED", ["limitations"])
    text = "left voicemail with payer rep, no ref"
    got = c.prepare_and_apply(inst, ref, k, "record_evidence", contact("other", limitations=text))
    assert got["outcome"] == "ok"
    assert [t[2:] for t in c.staff_text(inst, ref)] == [("limitations", text)]
    rows = d.q(inst, "SELECT metadata FROM {s}.m02_events WHERE event_type = %s"
               " ORDER BY occurred_at DESC LIMIT 1", (c.EVENT_STAFF_ACTION,))
    assert rows and text not in json.dumps(rows[0][0])
    assert rows[0][0]["limitations_digest"] == d.digest_of(text)


# ==================================================================================================
# K - concurrency, freshness, idempotency
# ==================================================================================================


def test_d3c_k01_newer_evidence_by_another_actor_conflicts(install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    tok1 = c.staff_prepare(inst, ref, k, "claim")["token"]
    assert c.prepare_and_apply(inst, ref, k, "record_evidence", contact("emr_record"),
                               c.ST2)["outcome"] == "ok"
    before = c.table_counts(inst, ("m05_av_evidence", "m05_av_contacts", "m05_av_work_state"))
    got = c.staff_apply(inst, ref, k, "claim", tok1, {"limitations": "secret text"})
    assert got["outcome"] == "CONFLICT"
    assert got["packet"] and got["token"] != tok1
    assert got["submitted_structured"] == {"action": "claim"}
    assert "secret text" not in json.dumps(got)
    assert c.table_counts(inst, ("m05_av_evidence", "m05_av_contacts",
                                 "m05_av_work_state")) == before
    assert c.audit_count(inst, ref, "staff_conflict") == 1


def test_d3c_k02_relevant_evidence_before_reassessment_conflicts(install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    tok1 = c.staff_prepare(inst, ref, k, "claim")["token"]
    fp = d.inputs(inst, ref)["fingerprint"]
    got = d.append(inst, ref, question_key=key_n(inst, ref), lineage_key="payer:w",
                   source_version=1,
                   content={"value": {"kind": "participating"}, "observed_at": at(-1),
                            "source_class": "payer", "environment": "simulated",
                            "scope": {"service_id": "S1", "provider": "PRV1"}})
    assert d.outcome(got) == "appended"
    assert d.inputs(inst, ref)["fingerprint"] == fp and d.current(inst, ref)[2] is True
    got = c.staff_apply(inst, ref, k, "claim", tok1, {"limitations": "x", "reason": "y"})
    assert got["outcome"] == "CONFLICT"
    assert set(got["conflict_fields"]) >= {"evidence_high_water"}
    assert not {"limitations", "reason"} & set(got["submitted_structured"])


@pytest.mark.parametrize("change,fields", [
    ("case_version", ["case_version"]),
    ("input_fingerprint", ["input_fingerprint"]),
    ("context_revision", ["context_revision"]),
    ("publication", ["assessment_revision", "generation"]),
])
def test_d3c_k03_each_freshness_guard_fails_independently(install: c.D3CInstall, change: str,
                                                          fields: list[str]) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    tok = c.staff_prepare(inst, ref, k, "claim")["token"]
    if change == "case_version":
        d.q(inst, "SELECT {s}.m05_av_test_bump_case(%s)", (ref,))     # an E3a case action
    elif change == "input_fingerprint":
        assert d.outcome(b3.routing_put(inst, [
            {"capability_key": "membership", "operation_ref": M_OP},
            {"capability_key": "network_participation", "operation_ref": b3.N_OP,
             "execution_mode": "staff_assisted"}],
            permissions=["CHECK_M", "PORTAL"], readiness=b3.readiness_for(b3.N_OP))) == "applied"
    elif change == "context_revision":
        assert d.outcome(d.services_put(inst, ref, 2, [S1, S2])) == "applied"
        assert d.outcome(d.sync(inst, ref)) == "created"
    else:
        d.q(inst, "UPDATE {s}.m05_av_current SET stale = true WHERE appointment_ref = %s", (ref,))
        published(inst, ref)
    got = c.staff_apply(inst, ref, k, "claim", tok, {})
    assert got["outcome"] == "CONFLICT" and sorted(got["conflict_fields"]) == sorted(fields), got


def test_d3c_k04_two_actors_one_token_serialised_under_the_item_lock(
        install: c.D3CInstall) -> None:
    import sa_support as sa
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    tok = c.staff_prepare(inst, ref, k, "claim")["token"]
    (item_id,) = [i[0] for i in c.av_items(inst, ref)]
    with sa.runtime_conn(inst) as s1, sa.runtime_conn(inst) as s2:
        s1.execute("BEGIN")
        sa.call_in(s1, inst, "m05_av_staff_apply", c.actor_cmd(
            c.ST1, appointment_ref=ref, obligation_key=k, action="claim", token=tok, body={},
            idempotency_key="k04-a"))
        s2.execute("SET lock_timeout = '5s'")
        s2.execute("BEGIN")
        with pytest.raises(psycopg.Error):
            sa.call_in(s2, inst, "m05_av_staff_apply", c.actor_cmd(
                c.ST2, appointment_ref=ref, obligation_key=k, action="claim", token=tok, body={},
                idempotency_key="k04-b"))
        s2.execute("ROLLBACK")
        s1.execute("COMMIT")
    got = c.staff_apply(inst, ref, k, "claim", tok, {}, c.ST2, "k04-c")
    assert got["outcome"] == "CONFLICT" and "obligation_version" in got["conflict_fields"]
    assert ws(inst, ref, k)["owner"] == c.ST1


def test_d3c_k05_unauthorised_actors_get_forbidden_without_a_packet(
        install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    for actor in (c.XT,):
        got = c.code_of(lambda a=actor: c.staff_prepare(inst, ref, k, "claim", a))
        assert got == "FORBIDDEN"
        got = c.code_of(lambda a=actor: c.staff_apply(inst, ref, k, "claim", {}, {}, a))
        assert got == "FORBIDDEN"
    assert d.q(inst, "SELECT count(*) FROM {s}.m05_av_audit WHERE actor = %s", (c.XT,))[0][0] == 0
    # staff of the tenant without the act access value
    import staff_support as st
    reader = "00000000-0000-4000-8000-0000000d3c04"
    st.seed_staff(inst, reader, access=("read",))
    assert c.code_of(lambda: c.staff_prepare(inst, ref, k, "claim", reader)) == "FORBIDDEN"


def test_d3c_k06_token_is_durable_state_across_a_restart(install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    tok = c.staff_prepare(inst, ref, k, "claim")["token"]
    import gc
    gc.collect()                                   # no in-memory state survives by design
    got = c.staff_apply(inst, ref, k, "claim", tok, {})
    assert got["outcome"] == "ok" and ws(inst, ref, k)["owner"] == c.ST1


@pytest.mark.parametrize("action", ["resolve", "close", "log_contact", "claim", "assign",
                                    "reassign", "start_progress"])
def test_d3c_k07_v4_mutations_refused_on_av_items_only(install: c.D3CInstall,
                                                       action: str) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    (item,) = c.av_items(inst, ref)
    extra = {"outcome_code": "reached_no_change"} if action in ("resolve", "close") else (
        {"contact_code": "phone_patient"} if action == "log_contact" else {})
    assert v4_code(inst, item[0], action, **extra) == "V5_REQUIRED"
    assert d.q(inst, "SELECT count(*) FROM {s}.m05_followup_history WHERE item_id = %s",
               (item[0],))[0][0] == 1
    # an eligibility item keeps the E3b behaviour (pinned rows rerun by the E3b suite; here
    # the control is that the same call is NOT V5_REQUIRED)
    el = d.q(inst, "SELECT item_id::text FROM {s}.m05_followup_items WHERE item_kind LIKE"
             " 'eligibility_%%' LIMIT 1")
    if el:
        assert v4_code(inst, el[0][0], action, **extra) != "V5_REQUIRED"


def test_d3c_k08_k09_lost_response_replays_from_the_idempotency_row(
        install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    tok = c.staff_prepare(inst, ref, k, "record_evidence")["token"]
    body = answer("participating", provider="PRV1")
    first = c.staff_apply(inst, ref, k, "record_evidence", tok, body, c.ST1, "k08")
    assert first["outcome"] == "ok"
    again = c.staff_apply(inst, ref, k, "record_evidence", tok, body, c.ST1, "k08")
    assert again == first
    assert len(c.staff_evidence(inst, ref)) == 1 and c.idempotency_rows(inst, ref) == 1
    import gc
    gc.collect()                                                   # K09: restart
    assert c.staff_apply(inst, ref, k, "record_evidence", tok, body, c.ST1, "k08") == first


def test_d3c_k10_same_key_changed_body_is_a_mismatch(install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    tok = c.staff_prepare(inst, ref, k, "record_evidence")["token"]
    assert c.staff_apply(inst, ref, k, "record_evidence", tok,
                         answer("participating", provider="PRV1"), c.ST1, "k10")["outcome"] == "ok"
    before = c.table_counts(inst, ("m05_av_evidence", "m05_av_staff_idempotency"))
    got = c.staff_apply(inst, ref, k, "record_evidence", tok,
                        answer("not_participating", provider="PRV1"), c.ST1, "k10")
    assert got["outcome"] == "IDEMPOTENCY_MISMATCH"
    assert c.table_counts(inst, ("m05_av_evidence", "m05_av_staff_idempotency")) == before


def test_d3c_k11_other_principals_never_see_the_first_result(install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    tok = c.staff_prepare(inst, ref, k, "record_evidence")["token"]
    body = contact("emr_record")
    first = c.staff_apply(inst, ref, k, "record_evidence", tok, body, c.ST1, "k11")
    assert first["outcome"] == "ok"
    got = c.staff_apply(inst, ref, k, "record_evidence", tok, body, c.ST2, "k11")
    assert got["outcome"] in ("ok", "CONFLICT") and got != first
    assert c.code_of(lambda: c.staff_apply(inst, ref, k, "record_evidence", tok, body,
                                           c.XT, "k11")) == "FORBIDDEN"
    (lookups,) = d.q(inst, "SELECT {s}.m05_av_test_counter('idempotency_lookup')")[0]
    assert int(lookups) == 2                                   # ST1 + ST2, never XT


def reopened_fixture(install: Any) -> tuple[Any, str, str, Any, dict[str, Any]]:
    """W12's state: occurrence 1 closed by ST1's answer (idempotency key 'orig'), occurrence 2
    open; returns (inst, ref, key, the occurrence-1 token, the original result)."""
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    tok1 = c.staff_prepare(inst, ref, k, "record_evidence")["token"]
    body = answer("participating", provider="PRV1")
    orig = c.staff_apply(inst, ref, k, "record_evidence", tok1, body, c.ST1, "orig")
    assert orig["outcome"] == "ok"
    pass_(inst, ref)
    (first,) = c.staff_evidence(inst, ref)
    tokc = c.staff_prepare(inst, ref, k, "correct_evidence", c.ST1, occurrence=1)["token"]
    assert c.staff_apply(inst, ref, k, "correct_evidence", tokc, {
        **answer("not_participating", provider="PRV1"),
        "supersedes": {"seq": first["seq"], "source_version": 1}}, c.ST1)["outcome"] == "ok"
    pass_(inst, ref)
    assert ws(inst, ref, k, 2)["state"] == "open"
    return inst, ref, k, tok1, orig


def test_d3c_k12_stale_occurrence_one_token_conflicts_on_occurrence(
        install: c.D3CInstall) -> None:
    inst, ref, k, tok1, _orig = reopened_fixture(install)
    tok2 = c.staff_prepare(inst, ref, k, "claim")["token"]
    assert tok2["occurrence"] == 2
    before = ws(inst, ref, k, 2)
    got = c.staff_apply(inst, ref, k, "claim", tok1, {}, c.ST1, "k12")
    assert got["outcome"] == "CONFLICT" and "occurrence" in got["conflict_fields"]
    assert ws(inst, ref, k, 2) == before


def test_d3c_k13_replay_of_the_original_success_after_reopening(install: c.D3CInstall) -> None:
    inst, ref, k, tok1, orig = reopened_fixture(install)
    before = ws(inst, ref, k, 2)
    got = c.staff_apply(inst, ref, k, "record_evidence", tok1,
                        answer("participating", provider="PRV1"), c.ST1, "orig")
    assert got == orig                                             # replayed before freshness
    assert ws(inst, ref, k, 2) == before
    assert [r["source_version"] for r in c.staff_evidence(inst, ref)] == [1, 2]


# ==================================================================================================
# P - packet, indicator, projection
# ==================================================================================================


def test_d3c_p01_indicator_reads_one_assessment_revision(install: c.D3CInstall) -> None:
    import sa_support as sa
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    r2 = c.indicator(inst, ref)["assessment_revision"]
    with sa.runtime_conn(inst) as held:
        held.execute("BEGIN")
        sa.call_in(held, inst, "m05_av_test_hold_publication", {"schema_version": 1,
                   "appointment_ref": ref, "attribution": sa.attribution(c.W_AV)})
        for _ in range(50):
            ind = c.indicator(inst, ref)
            assert ind["assessment_revision"] == r2
            assert not (ind["verified"] and ind["requires_staff"])
        held.execute("COMMIT")
    assert c.indicator(inst, ref)["assessment_revision"] > r2


def test_d3c_p02_everything_answered_is_verified(install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    assert c.prepare_and_apply(inst, ref, k, "record_evidence",
                               answer("participating", provider="PRV1"))["outcome"] == "ok"
    pass_(inst, ref)
    ind = c.indicator(inst, ref)
    assert (ind["follow_up"], ind["next_action"], ind["verified"],
            ind["disposition_based"]) == ("no", None, True, False)


def test_d3c_p03_counts_match_an_independent_breakdown(install: c.D3CInstall) -> None:
    inst, ref1, _p, _rev = setup(install)
    pass_(inst, ref1)
    refs = [ref1]
    for i in range(3):
        ref, _pt, _r = d.appointment(inst, days=3 + i, member_id=c.MEMBER_ID)
        assert d.outcome(d.services_put(inst, ref, 1, [S1])) == "applied"
        d.sync(inst, ref)
        published(inst, ref)
        run(inst, inst.payer, ref, b3.key_of(inst, ref, "M"))
        pass_(inst, ref)
        refs.append(ref)
    k = obligation_key(inst, refs[1], "N")
    assert c.prepare_and_apply(inst, refs[1], k, "record_evidence", contact(
        awaiting=True, waiting_reason="payer", review_at=at(3600)))["outcome"] == "ok"
    pass_(inst, refs[1])
    for ref in refs:
        ind = c.indicator(inst, ref)
        obs = [o for o in b3.obligations(inst, ref) if o.get("state") != "closed"]
        expect_staff = [o for o in obs if o["mode"] == "staff"
                        and o["state"] in ("ready", "blocked") and o["type"] != "documentation"]
        expect_wait = [o for o in obs if o["state"] == "waiting" and o["mode"] == "staff"]
        expect_auto = [o for o in obs if o["mode"] == "system"]
        assert (len(ind["requires_staff"]), len(ind["waiting"]), len(ind["awaiting_automation"])
                ) == (len(expect_staff), len(expect_wait), len(expect_auto)), ref


def test_d3c_p04_privacy_surfaces(install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    t1, t2 = "limits A: portal down", "limits A: portal down"
    assert c.prepare_and_apply(inst, ref, k, "record_evidence",
                               contact("other", limitations=t1), c.ST1, "p04-a")["outcome"] == "ok"
    assert c.prepare_and_apply(inst, ref, k, "record_evidence",
                               contact("other", limitations=t2), c.ST1, "p04-b")["outcome"] == "ok"
    # P04a: the authorised packet carries the text, linked to the right actions, exact
    p = c.packet(inst, ref, k)
    assert [x["limitations"] for x in p["contacts"]] == [t1, t2]
    assert [x["idempotency_key"] for x in p["contacts"]] == ["p04-a", "p04-b"]
    assert p["insurance"]["member_last4"] == c.MEMBER_ID[-4:]
    # P04b: sanitised surfaces
    refused = c.prepare_and_apply(inst, ref, k, "record_evidence",
                                  {**contact("other", limitations="zzz"), "channel": "bogus"})
    audit = d.q(inst, "SELECT versions::text FROM {s}.m05_av_audit WHERE appointment_ref = %s",
                (ref,))
    idem = d.q(inst, "SELECT result::text FROM {s}.m05_av_staff_idempotency"
               " WHERE appointment_ref = %s", (ref,))
    events = d.q(inst, "SELECT metadata::text FROM {s}.m02_events WHERE event_type = %s",
                 (c.EVENT_STAFF_ACTION,))
    blob = json.dumps(refused) + " ".join(r[0] for r in [*audit, *idem, *events])
    assert t1 not in blob and c.MEMBER_ID not in blob and "zzz" not in blob
    # P04c: the real read gateway denies the wrong tenant and the missing capability
    assert c.code_of(lambda: c.packet(inst, ref, k, c.XT)) == "FORBIDDEN"
    import staff_support as st
    reader = "00000000-0000-4000-8000-0000000d3c05"
    st.seed_staff(inst, reader, access=("read",))
    assert c.code_of(lambda: c.packet(inst, ref, k, reader)) == "FORBIDDEN"
    # P04d: per-event allowlists equal the constants
    from haloflow.m05.av_staff_units import OPENED_METADATA_KEYS, STAFF_ACTION_METADATA_KEYS
    for event_type, keys in ((c.EVENT_OPENED, OPENED_METADATA_KEYS),
                             (c.EVENT_STAFF_ACTION, STAFF_ACTION_METADATA_KEYS)):
        rows = d.q(inst, "SELECT json_path FROM {s}.m02_envelope_path_allowlist WHERE event_type"
                   " = %s AND consumer_module = 'm05'", (event_type,))
        assert sorted(r[0] for r in rows) == sorted(keys), event_type
    assert sorted(OPENED_METADATA_KEYS) == ["appointment_ref", "obligation_key", "obligation_type",
                                            "occurrence", "patient_id"]


def test_d3c_p05_replayed_publication_changes_no_identity(install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    before = (c.work_state(inst, ref), c.av_items(inst, ref),
              c.table_counts(inst, ("m02_events", "m05_followup_items", "m05_av_work_state")))
    got = c.publish(inst, ref)
    assert got.get("outcome") == "already_current" and got.get("opened") == []
    assert (c.work_state(inst, ref), c.av_items(inst, ref),
            c.table_counts(inst, ("m02_events", "m05_followup_items",
                                  "m05_av_work_state"))) == before


# ==================================================================================================
# C - C1 inconclusive cutoff, deadline (R3)
# ==================================================================================================


def c1_setup(install: Any, *, days: float = 3) -> tuple[Any, str, str, int, c.SimPayerC1]:
    """AP8: N automatic on route X; the C1 payer."""
    inst = d.ready(install)
    d.set_policy(inst, c.policy_bundle(("M", "N")))
    assert d.outcome(b3.route_all(inst)) == "applied"
    c.seed_staff(inst)
    ref, _patient, _rev = d.appointment(inst, days=days, member_id=c.MEMBER_ID)
    assert d.outcome(d.services_put(inst, ref, 1, [S1])) == "applied"
    rev = int(d.sync(inst, ref)["revision"])
    assert d.outcome(d.reassess(inst, ref, at(-5))) == "published"
    payer = c.SimPayerC1()
    assert run(inst, payer, ref, b3.key_of(inst, ref, "M")) == "settled"
    assert c.settings(inst)["inconclusive_cap"] == c.INCONCLUSIVE_CAP
    return inst, ref, b3.key_of(inst, ref, "N"), rev, payer


def test_d3c_c01_two_distinct_inconclusive_settles_reach_the_cap(install: c.D3CInstall) -> None:
    inst, ref, n, rev, payer = c1_setup(install)
    payer.script.update({(b3.N_OP, 1): "inconclusive", (b3.N_OP, 2): "inconclusive"})
    assert run(inst, payer, ref, n) == "settled"
    (a1,) = b.attempts_of(inst, ref)
    assert [r[2:] for r in c.inconclusive(inst, ref)] == [(1, [a1[0]], None)]
    assert b3.staff_rows(inst, ref) == []
    assert run(inst, payer, ref, n, d.W2) == "settled"
    (row,) = c.inconclusive(inst, ref)
    assert (row[2], row[4]) == (2, "cap") and len(row[3]) == 2
    assert [(r[0], r[2]) for r in b3.staff_rows(inst, ref)] == [(None, "inconclusive")]
    assert d.outcome(b3.claim_v3(inst, ref, n, rev)) == "inconclusive_exhausted"
    (entry,) = [w for w in b3.work_entries(inst, ref) if w.get("question_type") == "N"]
    assert entry["recovery"] == "exhausted"
    published(inst, ref)
    (ob,) = [o for o in b3.obligations(inst, ref) if o.get("question_type") == "N"
             and o.get("state") != "closed"]
    acts = [a for a in b3.actions(inst, ref) if a.get("obligation_key") == ob["key"]]
    assert (acts[0]["code"], ob["mode"], ob["state"]) == ("VERIFY", "staff", "ready")
    assert len(payer.receipts) == 2


def test_d3c_c02_replayed_settle_counts_once(install: c.D3CInstall) -> None:
    inst, ref, n, _rev, payer = c1_setup(install)
    payer.script[(b3.N_OP, 1)] = "inconclusive"
    assert run(inst, payer, ref, n) == "settled"
    (a,) = b.attempts_of(inst, ref)
    result = payer.receipts[str(a[0])]
    (row,) = d.q(inst, "SELECT lease_epoch FROM {s}.m05_av_attempts WHERE attempt_id = %s", (a[0],))
    got = b3.receive_v2(inst, str(a[0]), d.W1, int(row[0]), result)
    assert d.outcome(got) == "already_settled"
    assert c.inconclusive(inst, ref)[0][2] == 1


def test_d3c_c03a_fresh_scope_just_before_the_deadline_claims(install: c.D3CInstall) -> None:
    inst, ref, n, rev, payer = c1_setup(install, days=(b.DEADLINE_LEAD_S + 1) / 86400)
    assert d.outcome(b3.claim_v3(inst, ref, n, rev)) == "inserted"
    assert c.inconclusive(inst, ref) == [] and b3.staff_rows(inst, ref) == []


def test_d3c_c03b_c03c_deadline_refuses_a_fresh_scope_once(install: c.D3CInstall) -> None:
    inst, ref, n, rev, payer = c1_setup(install, days=b.DEADLINE_LEAD_S / 86400)
    got = b3.claim_v3(inst, ref, n, rev)
    assert d.outcome(got) == "deadline_passed", got                          # >= at the deadline
    assert [r[2:] for r in c.inconclusive(inst, ref)] == [(0, [], "deadline")]
    assert [(r[0], r[2]) for r in b3.staff_rows(inst, ref)] == [(None, "deadline")]
    assert b.attempts_of(inst, ref) == [] and payer.receipts == {}
    b.advance(inst, payer, 3600)                                              # C03c
    assert d.outcome(b3.claim_v3(inst, ref, n, rev)) == "deadline_passed"
    assert len(b3.staff_rows(inst, ref)) == 1 and payer.receipts == {}


def test_d3c_c03d_open_dispatched_attempt_is_joined_past_the_deadline(
        install: c.D3CInstall) -> None:
    inst, ref, n, rev, payer = c1_setup(install, days=(b.DEADLINE_LEAD_S + 60) / 86400)
    payer.script[(b3.N_OP, 1)] = "timeout_after_accept"
    assert run(inst, payer, ref, n).startswith(("crashed", "failed", "reconciling", "timeout"))
    b.advance(inst, payer, 120)
    got = b3.claim_v3(inst, ref, n, rev)
    assert d.outcome(got) == "joined", got
    assert len(payer.receipts) == 1
    assert not any(r[2] == "deadline" for r in b3.staff_rows(inst, ref))


def test_d3c_c03e_genuinely_fresh_after_deadline_scope_escalates_durably(
        install: c.D3CInstall) -> None:
    inst, ref, n, rev, payer = c1_setup(install, days=(b.DEADLINE_LEAD_S - 60) / 86400)
    assert d.outcome(b3.claim_v3(inst, ref, n, rev)) == "deadline_passed"
    with psycopg.connect(inst.ids.admin) as fresh:                           # fresh connection
        rows = fresh.execute(f"SELECT reason FROM {inst.schema}.m05_av_staff_work WHERE"
                             " appointment_ref = %s", (ref,)).fetchall()
        assert [r[0] for r in rows] == ["deadline"]
        (state,) = fresh.execute(f"SELECT {inst.schema}.av_recovery_state(%s, %s, %s)",
                                 (ref, rev, n)).fetchone()
        assert state == "exhausted"


def test_d3c_c04_restart_joins_and_reconciles_then_cap_refuses_only_new_claims(
        install: c.D3CInstall, tmp_path: Any) -> None:
    import os
    import signal
    inst, ref, n, rev, _p = c1_setup(install)
    payer = b3.FileSimPayer(tmp_path / "payer.json")
    payer.script.update({(b3.N_OP, 1): "inconclusive", (b3.N_OP, 2): "inconclusive_reply_lost"})
    assert asyncio.run(b.run_once(inst, payer, ref, n, d.W1)) == "settled"
    assert c.inconclusive(inst, ref)[0][2] == 1
    barrier = tmp_path / "after_accept"
    job = b3.job_file(inst, payer, ref, n, d.W2, barrier=str(barrier), barrier_kind="after_accept")
    proc = b3.spawn_runner(job)
    b3.wait_for(barrier)
    os.kill(proc.pid, signal.SIGKILL)
    proc.wait()
    assert len(payer.receipts) == 2
    got = b3.claim_v3(inst, ref, n, rev, d.W1)
    assert d.outcome(got) == "joined"
    assert asyncio.run(b.run_once(inst, payer, ref, n, d.W1)) == "settled"
    (row,) = c.inconclusive(inst, ref)
    assert (row[2], row[4]) == (2, "cap")
    assert [(r[0], r[2]) for r in b3.staff_rows(inst, ref)] == [(None, "inconclusive")]
    assert d.outcome(b3.claim_v3(inst, ref, n, rev, d.W2)) == "inconclusive_exhausted"
    assert len(payer.receipts) == 2


def test_d3c_c04b_cap_on_one_operation_leaves_the_other_claimable(
        install: c.D3CInstall) -> None:
    """Codex C04b: question B(S1), two catalogued operations - Y = SIM.generic_elig.v1
    (partial service_benefit), X = SIM.benefit.v1 (direct). One unambiguous mapping per
    phase; the real evaluator's route is recorded; a routing change alone does not touch the
    Y scope's durable cap."""
    inst = d.ready(install)
    d.set_policy(inst, c.policy_bundle(("M", "B")))
    assert d.outcome(routing_b_via(inst, b3.G_OP)) == "applied"               # phase Y
    c.seed_staff(inst)
    ref, _pt, _r = d.appointment(inst, days=3, member_id=c.MEMBER_ID)
    assert d.outcome(d.services_put(inst, ref, 1, [S1])) == "applied"
    rev = int(d.sync(inst, ref)["revision"])
    assert d.outcome(d.reassess(inst, ref, at(-5))) == "published"
    payer = c.SimPayerC1()
    assert run(inst, payer, ref, b3.key_of(inst, ref, "M")) == "settled"
    bk = b3.key_of(inst, ref, "B", "S1")
    assert b3.assessed(inst, ref, bk)["route"]["operation_ref"] == b3.G_OP
    payer.script.update({(b3.G_OP, 1): "inconclusive", (b3.G_OP, 2): "inconclusive"})
    assert run(inst, payer, ref, bk) == "settled" and run(inst, payer, ref, bk, d.W2) == "settled"
    assert [(r[1], r[2], r[4]) for r in c.inconclusive(inst, ref)] == [(b3.G_OP, 2, "cap")]
    assert d.outcome(b3.claim_v3(inst, ref, bk, rev)) == "inconclusive_exhausted"
    assert d.outcome(routing_b_via(inst, b3.B_OP)) == "applied"               # phase X
    assert [(r[1], r[2], r[4]) for r in c.inconclusive(inst, ref)] == [(b3.G_OP, 2, "cap")]
    published(inst, ref)
    assert b3.assessed(inst, ref, bk)["route"]["operation_ref"] == b3.B_OP
    assert d.q(inst, "SELECT {s}.av_scope_verdict(%s, %s, %s, %s)",
               (ref, rev, b3.B_OP, bk))[0][0] is None
    assert run(inst, payer, ref, bk, d.W1) == "settled"
    assert len(payer.receipts) == 3
    assert [r for r in payer.requests if r[1]["operation_ref"] == b3.B_OP]
    assert len(c.inconclusive(inst, ref)) == 1 and len(b3.staff_rows(inst, ref)) == 1


def test_d3c_c05_concurrent_settles_count_exactly_once_each(install: c.D3CInstall) -> None:
    import sa_support as sa
    inst, ref, n, rev, payer = c1_setup(install)
    payer.script.update({(b3.N_OP, 1): "inconclusive", (b3.N_OP, 2): "inconclusive"})
    assert run(inst, payer, ref, n) == "settled"
    (a1,) = b.attempts_of(inst, ref)
    (epoch,) = d.q(inst, "SELECT lease_epoch FROM {s}.m05_av_attempts WHERE attempt_id = %s",
                   (a1[0],))[0]
    result = payer.receipts[str(a1[0])]
    with sa.runtime_conn(inst) as s1, sa.runtime_conn(inst) as s2:
        for s in (s1, s2):
            s.execute("SET lock_timeout = '5s'")
            s.execute("BEGIN")
        r1 = d.outcome(d.gw_in(s1, inst, "m05_av_receive_v2", attempt_id=str(a1[0]), worker=d.W1,
                               lease_epoch=int(epoch), result=result))
        s1.execute("COMMIT")
        r2 = d.outcome(d.gw_in(s2, inst, "m05_av_receive_v2", attempt_id=str(a1[0]), worker=d.W1,
                               lease_epoch=int(epoch), result=result))
        s2.execute("COMMIT")
    assert {r1, r2} <= {"already_settled"} and c.inconclusive(inst, ref)[0][2] == 1
    assert run(inst, payer, ref, n, d.W2) == "settled"
    assert c.inconclusive(inst, ref)[0][2] == 2 and len(b3.staff_rows(inst, ref)) == 1
    assert d.outcome(b3.claim_v3(inst, ref, n, rev)) == "inconclusive_exhausted"
    assert len(payer.receipts) == 2


def test_d3c_c06_transient_then_inconclusive_keep_separate_accounts(
        install: c.D3CInstall) -> None:
    inst, ref, n, _rev, payer = c1_setup(install)
    payer.script.update({(b3.N_OP, 1): "transient", (b3.N_OP, 2): "inconclusive"})
    assert run(inst, payer, ref, n) == "failed:transient"
    b.advance(inst, payer, 61)
    assert run(inst, payer, ref, n, d.W2) == "settled"
    assert b3.scope_budget(inst, ref, n, b3.N_OP)["used"] == 1
    assert c.inconclusive(inst, ref)[0][2] == 1


def test_d3c_c07_default_catalog_has_one_automatic_network_operation() -> None:
    """CONTROL (passes on a648c45)."""
    from haloflow.m05.routing.catalog import CATALOG
    ops = [op for op, e in CATALOG.items() if "network_participation" in e["answers"]
           and e["execution_mode"] == "automatic"]
    assert ops == [b3.N_OP]


# ==================================================================================================
# G - controls and the routing proof
# ==================================================================================================


def test_d3c_g01_bundle_permissions_and_parity_unchanged() -> None:
    """CONTROL: the D2 bundle digest, PERMISSIONS and the D1 parity bytes at a648c45."""
    import hashlib

    from haloflow.m05.av_units import DEFAULT_POLICY
    from haloflow.m05.routing.catalog import CATALOG
    bundle = hashlib.sha256(DEFAULT_POLICY.encode()).hexdigest()
    catalog = hashlib.sha256(json.dumps(CATALOG, sort_keys=True).encode()).hexdigest()
    assert (bundle, catalog) == PINNED_DIGESTS, (bundle, catalog)


PINNED_DIGESTS = ("cba0eccc594abdf6df0302e61b4302c72e5a960944c4bd85ee5cfd611a357242",
                  "a2d86100a1c62404259e61e5a22054dfe0151066dfc2202759a8106c151e0137")  # a648c45


def test_d3c_g03_rendered_constants_and_the_f6_vector(install: c.D3CInstall) -> None:
    assert str(c.NS_AV) == c.NS_AV_EXPECTED
    schema, ref, key, occ, expected = c.F6_VECTOR
    assert c.det_id(schema, ref, key, occ) == expected                    # Python side (CONTROL)
    inst = d.ready(install)
    (got,) = d.q(inst, "SELECT {s}.av_uuid_det({s}.av_obligation_canon(%s, %s::uuid, %s, %s))"
                 "::text", (schema, ref, key, occ))[0]
    assert got == expected                                               # SQL side
    from haloflow.m05 import av_staff_units as units
    assert tuple(units.AV_KINDS) == c.AV_KINDS and tuple(units.AV_OUTCOMES) == c.AV_OUTCOMES
    assert tuple(units.DISPOSITION_TYPES) == c.DISPOSITION_TYPES
    assert tuple(units.CHANNELS) == c.CHANNELS
    expected_caps = frozenset({"m05.verification.worker", c.PUBLISH_CAPABILITY,
                               c.APPEND_CAPABILITY})
    assert expected_caps == units.PUBLISH_CAPABILITIES
    body = units.T192_SQL
    assert re.search(r"'\\x[0-9a-f]{32}'::bytea", body)                   # 16 raw namespace bytes
    assert "convert_to(p_name" in body and "convert_to(" not in body.split("::bytea")[0][-200:]
    assert c.settings(inst)["inconclusive_cap"] == 2
    for name, expected_list in (("m05_intake_map_item_kind_check", c.AV_KINDS),
                                ("m05_followup_items_item_kind_check", c.AV_KINDS)):
        definition = c.check_constraint(inst, name)
        assert all(k in definition for k in expected_list) and "eligibility_doc_check" in definition


def test_d3c_g04_direct_write_paths_absent_supplementary() -> None:
    import importlib
    import inspect
    mod = importlib.import_module("haloflow.m05.av_staff")
    src = inspect.getsource(mod)
    assert not re.search(r"\b(extraction|emr_client|ehr)\b", src)


def four_kinds_fixture(install: Any) -> tuple[Any, list[str]]:
    """G05a: appointments whose assessments open staff-mode obligations of all four kinds.
    AP11a: unconfirmed category (clarification) with N staff-only (verification); AP11b:
    negative M with A auth-required (disposition + handoff_auth) and N staff-only. If AP11a
    alone opens all four, attempt i; otherwise attempt ii on both. The D1 output per
    appointment is disclosed in the red packet. Returns (inst, [refs])."""
    inst = d.ready(install)
    d.set_policy(inst, c.policy_bundle(("M", "B", "N", "A")))
    assert d.outcome(routing_staff_network(inst)) == "applied"
    c.seed_staff(inst)
    payer = b3.SimPayer3()
    inst.payer = payer  # type: ignore[attr-defined]
    ref_a, _pt, _r = d.appointment(inst, days=3, member_id=c.MEMBER_ID)
    assert d.outcome(d.services_put(inst, ref_a, 1, [{**S1, "confirmed": False}])) == "applied"
    d.sync(inst, ref_a)
    assert d.outcome(d.reassess(inst, ref_a, at(-5))) == "published"
    keys = b3.keys_by_type(inst, ref_a)
    if keys.get("M"):
        run(inst, payer, ref_a, keys["M"][0])
        published(inst, ref_a)

    def staff_kinds(ref: str) -> set[str]:
        return {str(o["type"]) for o in b3.obligations(inst, ref)
                if o.get("mode") == "staff" and o.get("state") != "closed"}

    if staff_kinds(ref_a) == set(k[3:] for k in c.AV_KINDS):
        return inst, [ref_a]                                         # attempt i
    ref_b, _pt2, _r2 = d.appointment(inst, days=4, member_id=c.MEMBER_ID)
    assert d.outcome(d.services_put(inst, ref_b, 1, [S1_CODED])) == "applied"
    d.sync(inst, ref_b)
    assert d.outcome(d.reassess(inst, ref_b, at(-4))) == "published"
    payer.script[(M_OP, payer._per_op.get(M_OP, 0) + 1)] = "negative"  # noqa: SLF001
    assert run(inst, payer, ref_b, b3.key_of(inst, ref_b, "M"), d.W2) == "settled"
    a_key = b3.key_of(inst, ref_b, "A")                   # auth required, nothing approved
    assert d.outcome(d.append(inst, ref_b, question_key=a_key, lineage_key="payer:a",
                              source_version=1, content={
                                  "value": {"kind": "required"}, "observed_at": at(-2),
                                  "source_class": "payer", "environment": "simulated",
                                  "scope": {"service_id": "S1", "procedure_code": "99213"}}
                              )) == "appended"
    published(inst, ref_b)
    assert staff_kinds(ref_a) | staff_kinds(ref_b) == set(k[3:] for k in c.AV_KINDS), (
        staff_kinds(ref_a), staff_kinds(ref_b))
    return inst, [ref_a, ref_b]


def test_d3c_g05a_four_creates_through_the_real_publisher(install: c.D3CInstall) -> None:
    inst, refs = four_kinds_fixture(install)
    seen: set[str] = set()
    for ref in refs:
        got = pass_(inst, ref)
        opened = got["opened"]
        assert opened, got
        for o in opened:
            expected = c.det_id(inst.schema, ref, o["obligation_key"], o["occurrence"])
            assert o["source_event_id"] == expected, o
            w = ws(inst, ref, o["obligation_key"], o["occurrence"])
            assert w["item_id"] is not None and w["source_event_id"] == expected
            seen.add(f"av_{o['obligation_type']}")
        ids = [o["source_event_id"] for o in opened]
        events = c.events_for(inst, ids)
        assert len(events) == len(ids)
        for e in events:
            assert e["event_type"] == c.EVENT_OPENED
            assert e["producer_dedupe_key"] == c.dedupe_key(e["event_id"])
            assert e["workload_id"] == c.W_AV and e["correlation_id"] == ref
            (patient,) = d.q(inst, "SELECT patient_id::text FROM {s}.m05_el_appointments"
                             " WHERE appointment_ref = %s", (ref,))[0]
            assert e["patient_id"] == patient
        items = {i[1]: i for i in c.av_items(inst, ref)}
        assert set(items) == set(ids)
        assert got.get("created", len(ids)) == len(ids)
    assert seen == set(c.AV_KINDS)


def test_d3c_g05b_replay_and_duplicate_create(install: c.D3CInstall) -> None:
    inst, refs = four_kinds_fixture(install)
    for ref in refs:
        pass_(inst, ref)
        before = (c.work_state(inst, ref), c.av_items(inst, ref))
        got = pass_(inst, ref)
        assert got["outcome"] == "already_current" and got["opened"] == []
        assert (c.work_state(inst, ref), c.av_items(inst, ref)) == before
        for w in c.work_state(inst, ref):
            got = c.create_item(inst, w["source_event_id"], f"av_{kind_of(inst, ref, w)}")
            assert (got["created_or_existing"], got["item_id"]) == ("existing", w["item_id"])


def kind_of(inst: Any, ref: str, w: dict[str, Any]) -> str:
    (ob,) = [o for o in b3.obligations(inst, ref) if o.get("key") == w["obligation_key"]]
    return str(ob["type"])


def test_d3c_g05c_i_late_create_refusal_rolls_the_whole_transaction_back(
        install: c.D3CInstall) -> None:
    inst, refs = four_kinds_fixture(install)
    ref = refs[-1]
    kinds = sorted(o["type"] for o in b3.obligations(inst, ref)
                   if o.get("mode") == "staff" and o.get("state") != "closed")
    assert len(kinds) >= 2
    last = kinds[-1]                                       # opened[] is ordered by type text
    d.q(inst, "DELETE FROM {s}.m05_intake_map WHERE item_kind = %s", (f"av_{last}",))
    before = c.table_counts(inst, ("m05_av_work_state", "m02_events", "m05_followup_items",
                                   "m05_av_obligations"))
    cur = d.current(inst, ref)
    got = c.publish(inst, ref)
    assert got.get("refused") == "SOURCE_NOT_ELIGIBLE", got
    (creates,) = d.q(inst, "SELECT {s}.m05_av_test_counter('creates_before_refusal')")[0]
    assert int(creates) == len(kinds) - 1
    with psycopg.connect(inst.ids.admin) as fresh:
        for t, n in before.items():
            (cnt,) = fresh.execute(f"SELECT count(*) FROM {inst.schema}.{t}").fetchone()
            assert cnt == n, t
    assert d.current(inst, ref)[:2] == cur[:2]
    import sa_support as sa
    sa.admin(inst, f"INSERT INTO {inst.schema}.m05_intake_map (source_event_type,"
             " source_contract_version, discriminator_path, discriminator_value, item_kind,"
             " producer_workload_id, active_in_production) VALUES (%s, 1, 'obligation_type',"
             " %s, %s, %s, false)", (c.EVENT_OPENED, last, f"av_{last}", c.W_AV))
    pass_(inst, ref)
    assert len(c.av_items(inst, ref)) == len(kinds)


def test_d3c_g05c_ii_fault_after_append_and_lost_commit_ack(install: c.D3CInstall) -> None:
    inst, refs = four_kinds_fixture(install)
    ref = refs[-1]
    kinds = [o for o in b3.obligations(inst, ref) if o.get("mode") == "staff"
             and o.get("state") != "closed"]
    k = len(kinds)
    assert k >= 2
    ids = [c.det_id(inst.schema, ref, o["key"], 1) for o in kinds]
    # fault after the append of observation 2, before its create
    c.arm_fault(inst, "after_append_before_create")
    got = c.publish(inst, ref)
    assert "refused" in got
    with psycopg.connect(inst.ids.admin) as fresh:
        (cnt,) = fresh.execute(f"SELECT count(*) FROM {inst.schema}.m02_events WHERE event_id ="
                               " ANY(%s::uuid[])", (ids,)).fetchone()
        assert cnt == 0                                             # {0, k}: nothing durable
    c.arm_fault(inst, None)
    pass_(inst, ref)
    links = {w["source_event_id"]: w["item_id"] for w in c.work_state(inst, ref)}
    assert set(links) == set(ids) and len(set(links.values())) == k
    assert len(c.events_for(inst, ids)) == k
    # lost commit acknowledgement on a FIRST state-changing commit: a pristine appointment
    ref2, _pt, _r = d.appointment(inst, days=5, member_id=c.MEMBER_ID)
    assert d.outcome(d.services_put(inst, ref2, 1, [S1])) == "applied"
    d.sync(inst, ref2)
    assert d.outcome(d.reassess(inst, ref2, at(-3))) == "published"
    run(inst, inst.payer, ref2, b3.key_of(inst, ref2, "M"))
    published(inst, ref2)
    expected = [c.det_id(inst.schema, ref2, o["key"], 1) for o in b3.obligations(inst, ref2)
                if o.get("mode") == "staff" and o.get("state") != "closed"]
    assert expected
    c.arm_fault(inst, "lose_commit_ack")
    got = c.publish(inst, ref2)
    assert got.get("error") == "LostCommitAck", got
    c.arm_fault(inst, None)
    with psycopg.connect(inst.ids.admin) as fresh:
        (cnt,) = fresh.execute(f"SELECT count(*) FROM {inst.schema}.m02_events WHERE event_id ="
                               " ANY(%s::uuid[])", (expected,)).fetchone()
        assert cnt == len(expected)                                 # committed despite the client
    links2 = {w["source_event_id"]: w["item_id"] for w in c.work_state(inst, ref2)}
    before = (c.table_counts(inst, ("m02_events", "m05_followup_items")), links2)
    got = pass_(inst, ref2)
    assert got["outcome"] == "already_current"
    assert (c.table_counts(inst, ("m02_events", "m05_followup_items")),
            {w["source_event_id"]: w["item_id"] for w in c.work_state(inst, ref2)}) == before


def test_d3c_g05c_iii_zero_row_link_refuses_and_linked_replay_returns_the_item(
        install: c.D3CInstall) -> None:
    inst, refs = four_kinds_fixture(install)
    ref = refs[0]
    pass_(inst, ref)
    # (1) a valid opened-observation with no matching unlinked occurrence
    orphan = str(uuid.uuid4())
    async def append_orphan() -> None:
        from haloflow.m02.observation import Observation
        async with c.publisher_runtime(inst) as (_pub, svc, ctx):
            foundation = svc._AppointmentVerificationService__foundation  # noqa: SLF001
            patient = d.q(inst, "SELECT patient_id FROM {s}.m05_el_appointments WHERE"
                          " appointment_ref = %s", (ref,))[0][0]
            obs = Observation(event_id=uuid.UUID(orphan), event_type=c.EVENT_OPENED,
                              contract_version=1, correlation_id=uuid.UUID(ref),
                              producer_dedupe_key=c.dedupe_key(orphan), links=(),
                              metadata={"appointment_ref": ref, "obligation_key": "f" * 64,
                                        "occurrence": 1, "obligation_type": "verification",
                                        "patient_id": str(patient)},
                              patient_id=patient, occurred_at=datetime.now(UTC),
                              source_time_quality="trusted")
            context = await ctx()

            async def body(binding: Any) -> None:
                await foundation.append_observation_in(binding, obs)
            await foundation.run_in_transaction(context, body)
    asyncio.run(append_orphan())
    before = c.table_counts(inst, ("m05_followup_items", "m05_followup_history"))
    assert c.code_of(lambda: c.create_item(inst, orphan, "av_verification")
                     ) == "SOURCE_NOT_ELIGIBLE"
    assert c.table_counts(inst, ("m05_followup_items", "m05_followup_history")) == before
    # (2) a linked item replayed returns the same item and leaves the link alone
    w = c.work_state(inst, ref)[0]
    got = c.create_item(inst, w["source_event_id"], f"av_{kind_of(inst, ref, w)}")
    assert (got["created_or_existing"], got["item_id"]) == ("existing", w["item_id"])
    assert ws(inst, ref, w["obligation_key"], w["occurrence"])["item_id"] == w["item_id"]


def test_d3c_g05d_entry_points_and_capabilities(install: c.D3CInstall) -> None:
    from haloflow.m05.av_statements import WORKER_CAPABILITY
    inst, refs = four_kinds_fixture(install)
    ref = refs[0]
    calls = c.publisher_calls()
    got = c.runner_pass(inst, ref)                                  # (a) the normal runner
    assert got and c.publisher_calls() == calls + 1
    for e in c.events_for([w["source_event_id"] for w in c.work_state(inst, ref)]):
        assert e["workload_id"] == c.W_AV
    worker_only = frozenset({WORKER_CAPABILITY})

    async def entry_points() -> tuple[str, str, str, str]:
        async with c.publisher_runtime(inst, caps=worker_only) as (pub, svc, ctx):
            context = await ctx()
            try:
                await svc.call(context, "publish_v2", appointment_ref=ref)
                b_ = "ok"
            except Exception as error:  # noqa: BLE001
                b_ = str(getattr(error, "code", error))
            try:
                await pub.publish(context, uuid.UUID(ref))
                c_ = "ok"
            except Exception as error:  # noqa: BLE001
                c_ = str(getattr(error, "code", error))
            try:
                async def direct(binding: Any) -> Any:
                    return await binding.handle.fetch_all("m05.verification.publish_v2",
                                                          {"command": {}})
                foundation = svc._AppointmentVerificationService__foundation  # noqa: SLF001
                await foundation.run_in_transaction(context, direct)
                e_ = "ok"
            except Exception as error:  # noqa: BLE001
                e_ = type(error).__name__
        async with c.publisher_runtime(inst, kind="actor") as (pub, _svc, ctx):
            try:
                await pub.publish(await ctx(), uuid.UUID(ref))
                d_ = "ok"
            except Exception as error:  # noqa: BLE001
                d_ = str(getattr(error, "code", error))
        return b_, c_, d_, e_
    b_, c_, d_, e_ = asyncio.run(entry_points())
    assert b_ == "FUNCTION_UNKNOWN"                                 # closed name set first
    assert c_ == "CAPABILITIES_INVALID" and d_ == "PRINCIPAL_NOT_WORKLOAD"
    assert e_ != "ok"                                               # statement capability denied
    (statements,) = d.q(inst, "SELECT {s}.m05_av_test_counter('statements_after_refusal')")[0]
    assert int(statements) == 0
    # (f) command variants through the publisher context (create_item)
    w = c.work_state(inst, ref)[0]
    sid = w["source_event_id"]
    assert c.code_of(lambda: c.create_item(inst, sid, "av_verification", principal=c.ST1,
                                           principal_kind="actor")) == "SOURCE_NOT_ELIGIBLE"
    import sa_support as sa
    assert c.code_of(lambda: c.create_item(inst, sid, "av_verification",
                                           principal=sa.W_INGRESS)) == "SOURCE_NOT_ELIGIBLE"
    wrong = next(k for k in c.AV_KINDS if k != f"av_{kind_of(inst, ref, w)}")
    assert c.code_of(lambda: c.create_item(inst, sid, wrong)) == "KIND_MISMATCH"
    assert c.code_of(lambda: c.create_item(inst, sid, "bogus")) == "COMMAND_MALFORMED"


def test_d3c_g05e_eligibility_control_holds_on_v4_and_v3(install: c.D3CInstall) -> None:
    """The E3a-P24 row set rerun against v4 and v3: an evidence event that opened nothing is
    not an eligible source; a wrong kind is KIND_MISMATCH; an existing case replays."""
    import el3a_support as e3
    inst = e3.ready(install)
    start = datetime.now(UTC) + timedelta(days=2)
    ref, _ = e3.manual(inst, start)
    e3.drain(inst)
    (case,) = e3.cases(inst, ref)
    ref2, _, _ = e3.payer(inst, start, "active", "coverage_active")
    e3.drain(inst)
    (ev,) = e3.evidence(inst, ref2)
    for create in (c.create_item, c.v3_create_item):
        got = create(inst, case["source_event_id"], "eligibility_manual")
        assert (got["created_or_existing"], got["item_id"]) == ("existing", case["item_id"])
        assert c.code_of(lambda cr=create: cr(inst, ev["event_id"], "eligibility_manual")
                         ) == "SOURCE_NOT_ELIGIBLE"
        assert c.code_of(lambda cr=create: cr(inst, case["source_event_id"],
                                              "eligibility_inactive")) == "KIND_MISMATCH"
    assert len(e3.el_items(inst)) == 1


def test_d3c_g05f_execute_allowlist_by_signature_and_no_table_privilege(
        install: c.D3CInstall) -> None:
    inst = d.ready(install)
    from haloflow.m05.av_staff_units import BASELINE_RUNTIME_GATEWAYS  # the t191 set (pin)
    expected = set(BASELINE_RUNTIME_GATEWAYS) | {(g, "p_command jsonb") for g in c.NEW_GATEWAYS}
    got = c.execute_set(inst)
    assert got == expected, (got ^ expected)
    for helper in c.HELPERS:
        assert helper in c.all_functions(inst)
    for helper in (*c.HELPERS, *c.EXISTING_HELPERS):
        assert not any(name == helper for name, _args in got), helper
    for table in c.PRIVATE_TABLES:
        assert c.table_privilege(inst, table) is False, table


def test_d3c_g05g_doc_kind_preserved_and_not_creatable_through_the_gateway(
        install: c.D3CInstall) -> None:
    inst = d.ready(install)
    definition = c.check_constraint(inst, "m05_followup_items_item_kind_check")
    assert "eligibility_doc_check" in definition and "av_verification" in definition
    assert c.code_of(lambda: c.create_item(inst, str(uuid.uuid4()), "eligibility_doc_check")
                     ) == "COMMAND_MALFORMED"
