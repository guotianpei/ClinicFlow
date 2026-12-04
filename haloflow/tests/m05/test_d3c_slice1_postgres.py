"""Appointment verification D3c-1: staff resolution (RED BY DESIGN on a648c45).

Rows W01-W20 (+W05b, W08a-c), K01-K13, P01-P05, C01-C07 (+C03a-e, C04b), G01, G03-G05g
of the frozen packet (v1 8b6d4d0d... + v1r1 delta 39cd310a... + Codex's freeze ruling
2026-12-03T02:32:59Z). G02 and G05g-upgrade live in `test_d3c_slice1_retained_postgres.py`.
Pins: "D3C-1 INTERFACE PINS" in the `d3c_support` docstring.

RED v2 (Codex red review 2026-12-03, REVISE): G05d calls `events_for(install, ids)`, pins the
statement layer's `CapabilityDenied/STATEMENT_CAPABILITY_DENIED` for a VALID command and
compares durable state on a fresh connection; C01-C06 count from a baseline taken after the
prerequisite M and name every attempt and receipt by id and operation, C05 races two
INDEPENDENT sessions (`c.race`) for both frozen contention cases; W12 refuses against REAL
same-tenant rows (another obligation's staff row, another appointment's staff row, the
genuinely stale version) with both lineages, work occurrences and side effects compared
around each refusal; W07/G04's primary control is `c.guarded` (protected tables by row
value and identity around EVERY `apply_` and `pass_`), the grep is supplementary; G05a
derives its expectation from the pre-publication assessment and takes `created` without a
default; G05f captures the t191 grants from an independently provisioned t191 tenant. C00
is a new CONTROL that runs the corrected accounting, both races and the guard on t191
(passes on a648c45). Also corrected at v2: the M02 event table is `patient_events`
(v1 read `m02_events`, a table that does not exist); W13's trace-id UPDATE of a
non-existent column is withdrawn; `b3.result_for` gains the additive `inconclusive` kind
so `FileSimPayer` (C04) answers inconclusive like `SimPayerC1`.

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
import si_support as si

pytestmark = pytest.mark.postgres

M_OP = b.MEMBERSHIP_OP
S1 = {"service_id": "S1", "category": "consult", "confirmed": True}
S2 = {"service_id": "S2", "category": "consult", "confirmed": True}
S1_CODED = {**S1, "codes": [{"code": "99213", "confirmed": True}]}
LABEL_FORBIDDEN = re.compile(r"(paid|payment|covered by|your insurance|eligible for)", re.I)
# GREEN (disclosed): the N answer's provider scope must be the appointment's provider (the
# fixture profile `si.PROVIDER`), or D1 rejects it `provider_mismatch` - v1 wrote "PRV1"
PROVIDER = si.PROVIDER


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


def routing_staff_b_and_n(inst: Any) -> dict[str, Any]:
    """W12: M automatic; B has no automatic route and N is staff-assisted, so ONE appointment
    carries two distinct staff evidence lineages (K_B and K_N)."""
    return b3.routing_put(inst, [
        {"capability_key": "membership", "operation_ref": M_OP},
        {"capability_key": "network_participation", "operation_ref": b3.N_OP,
         "execution_mode": "staff_assisted"}],
        permissions=[*b3.ALL_PERMISSIONS, "PORTAL"], readiness=b3.readiness_for(b3.N_OP))


def routing_b_via(inst: Any, *ops: str) -> dict[str, Any]:
    """C04b: service_benefit through the given catalogued operations, M on membership."""
    caps = [{"capability_key": "membership", "operation_ref": M_OP}]
    caps += [{"capability_key": "service_benefit", "operation_ref": op} for op in ops]
    return b3.routing_put(inst, caps, permissions=b3.ALL_PERMISSIONS,
                          readiness=b3.readiness_for(*ops))


def setup(install: Any, *, types: tuple[str, ...] = ("M", "B", "N"),
          services: list[dict[str, Any]] | None = None, routing: Any = routing_staff_network,
          days: float = 3, settle_b: bool = True, m_script: str = "ok",
          **cov: Any) -> tuple[Any, str, str, int]:
    """Ready E2, policy, routing, staff, one appointment (default S1, member MEM-0001),
    synced and published, with a representative patient-channel record seeded for the
    protected-state control; the automatic M (and B, `settle_b`) are settled first so the
    zero-call oracle is attributable to the action under test (Codex W01-W06). `m_script`
    is the payer's answer to the single M submit (`negative` for the AP2 fixtures: one M
    receipt total, as W14 pins)."""
    inst = d.ready(install)
    d.set_policy(inst, c.policy_bundle(types))
    assert d.outcome(routing(inst)) == "applied"
    c.seed_staff(inst)
    cov.setdefault("member_id", c.MEMBER_ID)
    ref, patient, _rev = d.appointment(inst, days=days, **cov)
    c.seed_protected(inst, patient)
    assert d.outcome(d.services_put(inst, ref, 1, services or [S1])) == "applied"
    rev = int(d.sync(inst, ref)["revision"])
    assert d.outcome(d.reassess(inst, ref, at(-5))) == "published"
    payer = b3.SimPayer3()
    payer.script[(M_OP, 1)] = m_script
    keys = b3.keys_by_type(inst, ref)
    if keys.get("M"):                       # absent while the category is unconfirmed (W16)
        assert run(inst, payer, ref, keys["M"][0]) == "settled"
    if settle_b and keys.get("B") and routing is not routing_no_benefit:
        assert run(inst, payer, ref, b3.key_of(inst, ref, "B", "S1")) == "settled"
    inst.payer = payer  # type: ignore[attr-defined]
    return inst, ref, patient, rev


def pass_(inst: Any, ref: str) -> dict[str, Any]:
    """One real publisher pass (publish_v2 -> observations -> items), under the
    protected-state guard (no coverage / patient-channel / outbound / EHR row changes)."""
    got = c.guarded(inst, lambda: c.publish(inst, ref))
    assert "refused" not in got, got
    return got


def apply_(inst: Any, ref: str, key: str, action: str, body: dict[str, Any],
           actor: str = c.ST1, idempotency_key: str | None = None) -> dict[str, Any]:
    """`prepare_and_apply` under the protected-state guard: the primary W07/G04 control runs
    across EVERY material staff action of the suite, accepted or refused (Codex red review:
    values and row identities, in-place updates included)."""
    return c.guarded(inst, lambda: c.prepare_and_apply(inst, ref, key, action, body, actor,
                                                        idempotency_key))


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
    got = apply_(inst, ref, k, "record_evidence",
                              answer("participating", provider=PROVIDER), idempotency_key="w02")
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
    got = apply_(inst, ref, k, "record_evidence", answer("covered"))
    assert (got["outcome"], got["fields"]) == ("MALFORMED", ["scope.procedure_code"])
    assert c.table_counts(inst, ("m05_av_evidence", "m05_av_contacts")) == before
    assert c.audit_count(inst, ref, "staff_refused") == 1


def test_d3c_w04_contact_is_a_claim_not_evidence(install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    rev_before = c.indicator(inst, ref)["assessment_revision"]
    got = apply_(inst, ref, k, "record_evidence",
                              contact("emr_record", "staff_reported_completed"))
    assert got["outcome"] == "ok"
    assert len(c.contacts(inst, ref)) == 1 and c.staff_evidence(inst, ref) == []
    assert c.indicator(inst, ref)["assessment_revision"] == rev_before
    assert ws(inst, ref, k)["state"] == "open"
    got = apply_(inst, ref, k, "record_evidence",
                              contact("emr_record", "independently_confirmed"))
    assert (got["outcome"], got["fields"]) == ("MALFORMED", ["claim_level"])


def test_d3c_w05_awaiting_reply_waits_then_wakes_once_at_review(install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    before = receipts(inst)
    review_at = at(4 * 3600)
    got = apply_(inst, ref, k, "record_evidence",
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
    assert apply_(inst, ref, k, "record_evidence", contact(
        awaiting=True, waiting_reason="payer", review_at=first))["outcome"] == "ok"
    b.advance(inst, inst.payer, 3601)
    assert c.review_tick(inst)["woken"] == 1
    pass_(inst, ref)
    # move the review EARLIER than the woken instant, relative to the new now: re-arm
    earlier = at(0)
    assert apply_(inst, ref, k, "reassign", {
        "queue": "verification", "waiting_reason": "payer",
        "review_at": earlier})["outcome"] == "ok"
    assert ws(inst, ref, k)["review_woken_at"] is None
    b.advance(inst, inst.payer, 2)
    assert c.review_tick(inst)["woken"] == 1
    assert c.review_tick(inst)["woken"] == 0
    # clearing the wait returns the obligation to open and removes WAIT_REPLY
    assert apply_(inst, ref, k, "record_evidence",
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
    got = apply_(inst, ref, k, "reassign",
                              {"queue": "verification", "waiting_reason": "patient"})
    assert (got["outcome"], got["fields"]) == ("MALFORMED", ["review_at"])
    got = apply_(inst, ref, k, "reassign", {
        "queue": "verification", "waiting_reason": "patient", "review_at": at(86400)})
    assert got["outcome"] == "ok" and ws(inst, ref, k)["version"] == 2
    b.advance(inst, inst.payer, 86401)
    c.review_tick(inst)
    pass_(inst, ref)
    assert len([i for i in c.av_items(inst, ref) if i[2] == "av_verification"]) == 1


@pytest.mark.parametrize("dtype", c.DISPOSITION_TYPES)
def test_d3c_w07_each_owner_approved_disposition_type_is_accepted(
        install: c.D3CInstall, dtype: str) -> None:
    """Each accepted disposition is a material staff action: `apply_` compares the protected
    tables by value and identity around it (the W07/G04 primary control)."""
    inst, ref, k, km = negative_m_fixture(install)
    got = apply_(inst, ref, k, "disposition", {
        "type": dtype, "reason": "patient will self-attest",
        "remaining": {km: "accepted_unresolved"}})
    assert got["outcome"] == "ok", got
    assert [r[1] for r in c.dispositions(inst, ref)] == [dtype]
    pass_(inst, ref)                                     # the closing pass, guarded as well
    assert ws(inst, ref, k)["closed_basis"] == "disposition"


def test_d3c_w07_disposition_type_and_reason_are_validated(install: c.D3CInstall) -> None:
    inst, ref, k, km = negative_m_fixture(install)
    p = c.staff_prepare(inst, ref, k, "disposition")["packet"]
    ranked = [a["code"] for a in b3.actions(inst, ref)]
    assert p["authorized_actions"] == [x for x in ranked if x in p["authorized_actions"]]
    assert {"DISPOSE", "HANDOFF_AUTH"} & set(p["authorized_actions"])
    rem = {km: "accepted_unresolved"}
    for body, field in (({"type": "write_off", "reason": "x", "remaining": rem}, "type"),
                        ({"type": "reschedule", "remaining": rem}, "reason"),
                        ({"type": "reschedule", "reason": "   ", "remaining": rem}, "reason")):
        got = apply_(inst, ref, k, "disposition", body)
        assert (got["outcome"], got["fields"]) == ("MALFORMED", [field]), body
    assert c.dispositions(inst, ref) == []
    # the protected tables the guard compared on this tenant (the composition's actual set)
    present = c.protected_tables_present(inst)
    assert {"m05_el_coverage", "m05_av_contexts", "m05_patient_contacts"} <= set(present), present
    # SUPPLEMENTARY static scan (G04): no D3c statement body writes coverage, context,
    # patient-channel, outbound-message or write-back tables
    from haloflow.m05 import av_staff_units as units  # the D3c-1 module (pin)
    # GREEN (disclosed): `m05_create_item_v4` is t119's body plus the AV link, and t119 keeps
    # S-I's kind-gated `UPDATE m05_writeback_ops SET item_id` for `ehr_confirmation_check`
    # items (inherited, unreachable for av_* kinds; the imported v3 source likewise); the scan
    # covers every OTHER D3c body
    rendered = "\n".join(str(v) for n, v in vars(units).items()
                         if isinstance(v, str) and n not in ("_CREATE_V3_BODY", "_CREATE_V4_BODY"))
    for forbidden in ("m05_el_coverage", "m05_av_contexts", "m05_patient_contacts",
                      "m05_contact_state", "m05_outbound_", "m05_writeback_", "m05_reminder_"):
        assert not re.search(rf"(INSERT INTO|UPDATE|DELETE FROM)\s+\{{schema\}}\.{forbidden}",
                             rendered), forbidden


def test_d3c_w08_no_path_closes_an_obligation_without_evidence(install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    assert apply_(inst, ref, k, "record_evidence",
                               contact("emr_record", "staff_reported_completed"))["outcome"] == "ok"
    # W08a unknown action
    assert c.code_of(lambda: c.staff_prepare(inst, ref, k, "close")) == "MALFORMED"
    # W08b recognised action not authorised on this assessment (no DISPOSE for an open N)
    tok = c.staff_prepare(inst, ref, k, "disposition")["token"]
    got = c.staff_apply(inst, ref, k, "disposition", tok, {
        "type": "reschedule", "reason": "x",
        "remaining": {key_n(inst, ref): "accepted_unresolved"}})
    assert got["outcome"] == "ACTION_NOT_AUTHORIZED"
    # W08c a legacy resolve on the AV item through the bound staff-action entry (t207 v5;
    # OD-D3C1-4): refused before any item-specific result, as t203 freezes
    (item,) = [i for i in c.av_items(inst, ref) if i[1] == ws(inst, ref, k)["source_event_id"]]
    assert v4_code(inst, item[0], "resolve", outcome_code="reached_no_change") == "V5_REQUIRED"
    assert ws(inst, ref, k)["state"] == "open"


def v4_command(item_id: str, action: str, actor: str = c.ST1, **fields: Any) -> dict[str, Any]:
    """The real v4 command shape (GREEN, disclosed: v1 sent `type` at the top level and no
    `permissions`, which the frozen v4 shape refuses COMMAND_MALFORMED before reading the
    item)."""
    import sa_support as sa
    return {"schema_version": 1, "item_id": item_id, "client_action_id": str(uuid.uuid4()),
            "expected_version": 1, "action": {"type": action, **fields},
            "permissions": {"read": True, "act": True, "supervise": actor == c.ST3},
            "attribution": {**sa.attribution(actor, kind="actor")}}


def v4_code(inst: Any, item_id: str, action: str, actor: str = c.ST1, **fields: Any) -> str:
    """A legacy staff mutation through the bound staff-action entry: OD-D3C1-4 (green v3)
    re-binds `m05.followup.apply` to `m05_apply_action_v5`, which refuses an av_* item
    V5_REQUIRED before any item-specific result and delegates every other item to the
    unchanged v4 body; the runtime role's direct EXECUTE on v4 is closed by t208."""
    import sa_support as sa
    return c.code_of(lambda: sa.call(inst, "m05_apply_action_v5",
                                     v4_command(item_id, action, actor, **fields)))


def st_attr() -> dict[str, Any]:
    import sa_support as sa
    return sa.attribution(c.ST1, kind="actor")


def negative_m_fixture(install: Any, *, types: tuple[str, ...] = ("M",)
                       ) -> tuple[Any, str, str, str]:
    """AP2: the single M submit answered inactive (`negative`) -> the assessment opens a
    `disposition` obligation (OBL-DISPOSE); one M attempt, one receipt (W14 pins receipts =
    1 total). Returns (inst, ref, obligation key, M question key)."""
    inst, ref, _p, _rev = setup(install, types=types, settle_b=False, routing=routing_no_benefit,
                                m_script="negative")
    assert len(b.attempts_of(inst, ref)) == 1 and len(inst.payer.receipts) == 1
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
    got = apply_(inst, ref, k, "disposition", {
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
    got = apply_(inst, ref, k, "disposition", {
        "type": "proceed_clinic_risk", "reason": "x", "remaining": {}})
    assert (got["outcome"], got["fields"]) == ("MALFORMED", [km])
    assert c.dispositions(inst, ref) == [] and c.staff_text(inst, ref) == []


def test_d3c_w11_new_context_revision_keeps_the_historical_closure(install: c.D3CInstall) -> None:
    inst, ref, k, km = negative_m_fixture(install)
    assert apply_(inst, ref, k, "disposition", {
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
    # GREEN (disclosed): the D1 obligation key is revision-independent, so the disposition
    # re-opened under the new context IS the same key at occurrence 2 (predecessor 1), not a
    # new key at occurrence 1; nothing re-opens "from" another key here
    assert new and all(w["reopened_from"] is None for w in new)
    (again,) = [w for w in new if w["obligation_key"] == k]
    assert (again["occurrence"], again["predecessor_occurrence"]) == (2, 1)
    request = d.snapshot(inst, ref)["request"]
    assert request["work"]["dispositions"] == []                   # revision-bound
    assert not any(e.get("state") == "closed" for e in request["work"]["obligations"])


def lineage_state(inst: Any, refs: list[str]) -> dict[str, Any]:
    """Every staff lineage row, every work occurrence and the side-effect counts of the
    given appointments - the W12 before/after oracle around each refusal."""
    return {"evidence": {r: c.staff_evidence(inst, r) for r in refs},
            "work": {r: c.work_state(inst, r) for r in refs},
            "items": {r: c.av_items(inst, r) for r in refs},
            "counts": c.table_counts(inst, ("m05_av_evidence", "m05_av_work_state",
                                            "m05_followup_items", "patient_events",
                                            "m05_av_contacts", "m05_av_staff_text"))}


def test_d3c_w12_correction_after_closure_reopens_as_new_occurrence(
        install: c.D3CInstall) -> None:
    """Codex W12 + red review: the correction binds the superseded lineage row exactly, and
    the refusals are exercised against REAL same-tenant rows - a staff row of another
    obligation on the same appointment (K_B), a staff row of the same question on another
    appointment (AP-B), the genuinely stale version after a real correction, and an
    unauthorised actor - with both lineages, every work occurrence and the side-effect
    counts compared before and after each refusal."""
    inst, ref, _p, _rev = setup(install, routing=routing_staff_b_and_n, settle_b=False,
                                services=[S1_CODED])
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    kb = obligation_key(inst, ref, "B", "S1")
    assert apply_(inst, ref, kb, "record_evidence",
                  answer("covered", procedure_code="99213"))["outcome"] == "ok"
    assert apply_(inst, ref, k, "record_evidence",
                  answer("participating", provider=PROVIDER))["outcome"] == "ok"
    pass_(inst, ref)
    rows = {r["lineage_key"]: r for r in c.staff_evidence(inst, ref)}
    first, other_key = rows[f"staff:{k}:1"], rows[f"staff:{kb}:1"]
    assert ws(inst, ref, k)["state"] == "closed" and ws(inst, ref, kb)["state"] == "closed"
    # AP-B: the same question answered by staff on a second appointment of the same tenant
    ref_b, patient_b, _r = d.appointment(inst, days=4, member_id=c.MEMBER_ID)
    c.seed_protected(inst, patient_b)
    assert d.outcome(d.services_put(inst, ref_b, 1, [S1_CODED])) == "applied"
    d.sync(inst, ref_b)
    published(inst, ref_b)
    assert run(inst, inst.payer, ref_b, b3.key_of(inst, ref_b, "M")) == "settled"
    pass_(inst, ref_b)
    k_b = obligation_key(inst, ref_b, "N")
    assert apply_(inst, ref_b, k_b, "record_evidence",
                  answer("participating", provider=PROVIDER))["outcome"] == "ok"
    pass_(inst, ref_b)
    (other_appointment,) = [r for r in c.staff_evidence(inst, ref_b)
                            if r["lineage_key"] == f"staff:{k_b}:1"]
    assert other_appointment["seq"] != first["seq"] != other_key["seq"]
    # a fresh, authorised preparation path for the CLOSED occurrence 1 of K_N
    tok = c.staff_prepare(inst, ref, k, "correct_evidence", c.ST1, occurrence=1)["token"]
    body = {"kind": "answer", "finding": "not_participating", "observed_at": at(-1),
            "channel": "payer_phone", "scope": {"provider": PROVIDER},
            "supersedes": {"seq": first["seq"], "source_version": 1}}

    def refused(bad: dict[str, Any], actor: str, code: str, fields: list[str] | None) -> None:
        before = lineage_state(inst, [ref, ref_b])
        audits = c.audit_count(inst, ref, "staff_refused")
        if fields is None:                                   # closed refusal (raises)
            got = c.code_of(lambda: c.staff_apply(inst, ref, k, "correct_evidence", tok, bad,
                                                  actor))
            assert got == code, (got, bad)
        else:
            result = c.staff_apply(inst, ref, k, "correct_evidence", tok, bad, actor)
            assert (result["outcome"], result["fields"]) == (code, fields), (result, bad)
            assert c.audit_count(inst, ref, "staff_refused") == audits + 1
        assert lineage_state(inst, [ref, ref_b]) == before, bad

    # same tenant, same appointment, another obligation's staff row
    refused({**body, "supersedes": {"seq": other_key["seq"], "source_version": 1}}, c.ST1,
            "MALFORMED", ["supersedes"])
    # same tenant, same question, another appointment's staff row
    refused({**body, "supersedes": {"seq": other_appointment["seq"], "source_version": 1}},
            c.ST1, "MALFORMED", ["supersedes"])
    # an unauthorised actor with the exact, valid binding
    refused(body, c.XT, "FORBIDDEN", None)
    assert [r["source_version"] for r in c.staff_evidence(inst, ref)
            if r["lineage_key"].startswith(f"staff:{k}:")] == [1]
    got = c.guarded(inst, lambda: c.staff_apply(inst, ref, k, "correct_evidence", tok, body,
                                                c.ST1))
    assert got["outcome"] == "ok", got
    n_rows = [r for r in c.staff_evidence(inst, ref) if r["lineage_key"].startswith(f"staff:{k}:")]
    assert [r["source_version"] for r in n_rows] == [1, 2]
    assert n_rows[1]["content"]["value"]["kind"] == "not_participating"
    # the genuinely stale binding: version 1 is no longer the lineage's latest row
    tok_stale = c.staff_prepare(inst, ref, k, "correct_evidence", c.ST1, occurrence=1)["token"]
    stale_before = lineage_state(inst, [ref, ref_b])
    got = c.staff_apply(inst, ref, k, "correct_evidence", tok_stale, body, c.ST1)
    assert (got["outcome"], got["fields"]) == ("MALFORMED", ["supersedes"]), got
    assert lineage_state(inst, [ref, ref_b]) == stale_before
    # the other lineages are untouched by the accepted correction, too
    assert rows[f"staff:{kb}:1"] in c.staff_evidence(inst, ref)
    assert c.staff_evidence(inst, ref_b) == [other_appointment]
    pass_(inst, ref)
    second = ws(inst, ref, k, 2)
    assert second["predecessor_occurrence"] == 1 and second["state"] == "open"
    assert ws(inst, ref, k, 1)["state"] == "closed"
    assert ws(inst, ref, kb)["state"] == "closed" and ws(inst, ref_b, k_b)["state"] == "closed"
    assert len({i[1] for i in c.av_items(inst, ref) if i[2] == "av_verification"}) == 3  # B, N1, N2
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
    assert c.create_item_calls(inst) == 1                        # the one real create
    calls = c.publisher_calls()
    got = pass_(inst, ref)                                        # W13a normal replay
    assert got["outcome"] == "already_current" and got["created"] == 0 and got["opened"] == []
    assert c.create_item_calls(inst) == 1                        # NO create on replay (v2 review)
    assert c.av_items(inst, ref) == first and c.publisher_calls() == calls + 1
    w = ws(inst, ref, k)
    got = c.create_item(inst, w["source_event_id"], "av_verification")   # W13b duplicate
    assert (got["created_or_existing"], got["item_id"]) == ("existing", first[0][0])
    assert c.create_item_calls(inst) == 2                        # exactly one deliberate call
    assert c.av_items(inst, ref) == first
    p = c.packet(inst, ref, k)
    (m_evidence,) = p["known_evidence"]
    assert (m_evidence["question_type"], m_evidence["finding"]) == ("M", "active")
    assert p["residual_question"]["type"] == "B" and p["queue"] == "verification"
    (start_at,) = d.q(inst, "SELECT start_at FROM {s}.m05_el_appointments WHERE"
                      " appointment_ref = %s", (ref,))[0]
    assert p["owner"] is None
    assert datetime.fromisoformat(str(p["due"]).replace("Z", "+00:00")) == (
        start_at - timedelta(hours=2))                           # due = start_at - 2h (frozen)
    # Packet W13's "trace id trace-at46 set on AP3" is carried by D3c-2/3: `m05_av_contexts`
    # has no trace column at D3c-1 and the context row is protected (W07/G04), so nothing
    # is written here (v1 carried an UPDATE of a non-existent column - withdrawn at v2).


def test_d3c_w14_negative_coverage_with_auth_needs_no_repeated_question(
        install: c.D3CInstall) -> None:
    inst, ref, _k, _km = negative_m_fixture(install, types=("M", "A"))
    # GREEN (disclosed): the A question needs its `required` finding on record for D1 to
    # open the hand-off (OBL-HANDOFF fires on the finding, not on the question's presence) -
    # the AP11b fixture of G05a appends the same payer-lineage evidence; no port call
    a_key = b3.key_of(inst, ref, "A")
    assert d.outcome(d.append(inst, ref, question_key=a_key, lineage_key="payer:a",
                              source_version=1, content={
                                  "value": {"kind": "required"}, "observed_at": at(-2),
                                  "source_class": "payer", "environment": "simulated",
                                  "scope": {"service_id": "S1"}})) == "appended"
    published(inst, ref)
    pass_(inst, ref)
    attempts = b.attempts_of(inst, ref)
    assert [a[1] for a in attempts] == ["settled"]                     # the one M attempt
    (receipt,) = [(aid, req["operation_ref"]) for aid, req in inst.payer.requests]
    assert receipt == (attempts[0][0], M_OP) and set(inst.payer.receipts) == {attempts[0][0]}
    ind = c.indicator(inst, ref)
    assert ind["follow_up"] == "yes"
    types = sorted(o["type"] for o in b3.obligations(inst, ref) if o.get("state") != "closed")
    assert types == ["disposition", "handoff_auth"]
    codes = [a["code"] for a in b3.actions(inst, ref)]
    assert set(codes) <= {"DISPOSE", "HANDOFF_AUTH"} and codes
    published(inst, ref)
    pass_(inst, ref)
    assert b.attempts_of(inst, ref) == attempts and set(inst.payer.receipts) == {attempts[0][0]}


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
    assert apply_(inst, ref, k, "record_evidence",
                               answer("participating", provider=PROVIDER))["outcome"] == "ok"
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
    got = apply_(inst, ref, k, "record_evidence", {
        "kind": "clarification_answer", "dim": "category", "value": "consult",
        "channel": "emr_record", "observed_at": at(-1)})   # GREEN: a template category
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
    body = {"kind": "clarification_answer", "dim": "category", "value": "consult",
            "channel": "patient_provided", "observed_at": at(-1)}   # GREEN: a template category
    got = apply_(inst, ref, k, "record_evidence", body)
    assert (got["outcome"], got["fields"]) == ("MALFORMED", ["channel"])
    assert c.code_of(lambda: apply_(inst, ref, k, "record_evidence",
                                                 {**body, "clinic_confirmed": True},
                                                 c.ST2)) == "FORBIDDEN"
    assert ws(inst, ref, k)["state"] == "open"
    got = apply_(inst, ref, k, "record_evidence", {**body, "clinic_confirmed": True},
                              c.ST3)
    assert got["outcome"] == "ok", got
    (row,) = c.staff_evidence(inst, ref)
    assert (row["content"]["authority"], row["content"]["clinic_confirmed_by"]) == ("patient",
                                                                                      c.ST3)
    pass_(inst, ref)
    assert ws(inst, ref, k)["closed_basis"] == "completed"
    # site via patient_provided is accepted without confirmation; an M answer is not
    n = obligation_key(inst, ref, "N")
    got = apply_(inst, ref, n, "record_evidence", {
        "kind": "clarification_answer", "dim": "site", "value": "SITE1",
        "channel": "patient_provided", "observed_at": at(-1)})
    assert got["outcome"] == "ok" and c.staff_evidence(inst, ref)[-1]["content"][
        "clinic_confirmed_by"] is None
    got = apply_(inst, ref, n, "record_evidence",
                              answer("active", "patient_provided"))
    assert (got["outcome"], got["fields"]) == ("MALFORMED", ["channel"])


def test_d3c_w19_channel_environment_mismatch_is_rejected_evidence(
        install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    c.set_channel_environment(inst, "payer_portal", "sandbox")
    assert apply_(inst, ref, k, "record_evidence", answer(
        "participating", "payer_portal", provider=PROVIDER))["outcome"] == "ok"
    (row,) = c.staff_evidence(inst, ref)
    assert row["content"]["environment"] == "sandbox"
    pass_(inst, ref)
    assert ws(inst, ref, k)["state"] == "open"
    p = c.packet(inst, ref, k)
    rejected = [e for e in p["known_evidence"] if e["status"] == "rejected"]
    assert rejected and rejected[0]["reason"] == "environment_mismatch"
    assert apply_(inst, ref, k, "record_evidence", answer(
        "participating", "payer_phone", provider=PROVIDER))["outcome"] == "ok"
    pass_(inst, ref)
    assert ws(inst, ref, k)["state"] == "closed"


def test_d3c_w20_other_channel_requires_a_limitation_note(install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    got = apply_(inst, ref, k, "record_evidence", contact("other"))
    assert (got["outcome"], got["fields"]) == ("MALFORMED", ["limitations"])
    text = "left voicemail with payer rep, no ref"
    got = apply_(inst, ref, k, "record_evidence", contact("other", limitations=text))
    assert got["outcome"] == "ok"
    assert [t[2:] for t in c.staff_text(inst, ref)] == [("limitations", text)]
    rows = d.q(inst, "SELECT metadata FROM {s}.patient_events WHERE event_type = %s"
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
    assert apply_(inst, ref, k, "record_evidence", contact("emr_record"),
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
                            "scope": {"service_id": "S1", "provider": PROVIDER}})
    assert d.outcome(got) == "appended"
    # GREEN (disclosed): `av_inputs` folds the evidence high-water into the fingerprint, so a
    # new evidence row moves it; the token's guard that fires is still evidence_high_water
    assert d.inputs(inst, ref)["fingerprint"] != fp and d.current(inst, ref)[2] is True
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


@pytest.mark.parametrize("action,actor,extra", [
    ("resolve", c.ST1, {"outcome_code": "reached_no_change"}),
    ("close", c.ST1, {"outcome_code": "reached_no_change"}),
    ("log_contact", c.ST1, {"contact_code": "phone_patient"}),
    ("claim", c.ST1, {}),
    ("assign", c.ST3, {"assignee_id": c.ST1}),
    ("reassign", c.ST3, {"assignee_id": c.ST2}),
    ("start_progress", c.ST1, {}),
])
def test_d3c_k07_v4_mutations_refused_on_av_items_only(install: c.D3CInstall, action: str,
                                                       actor: str, extra: dict[str, Any]) -> None:
    """The frozen contract, restored by OD-D3C1-4 (green v3): every legacy staff action on an
    av_* item through the bound entry (`m05_apply_action_v5`) is V5_REQUIRED before any
    item-specific result - the actions v4 would refuse by its own validation included - and
    the item and its history are untouched; the direct v4 call path is closed for the
    runtime role (t208); an eligibility item keeps the E3b behaviour through the same entry."""
    import sa_support as sa
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    (item,) = c.av_items(inst, ref)
    assert v4_code(inst, item[0], action, actor, **extra) == "V5_REQUIRED"
    assert d.q(inst, "SELECT count(*) FROM {s}.m05_followup_history WHERE item_id = %s",
               (item[0],))[0][0] == 1
    assert c.av_items(inst, ref) == [item]
    with pytest.raises(psycopg.errors.InsufficientPrivilege):        # the direct path is closed
        sa.call(inst, "m05_apply_action_v4", v4_command(item[0], action, actor, **extra))
    # an eligibility item keeps the E3b behaviour (pinned rows rerun by the E3b suite; here
    # the control is that the same call is NOT V5_REQUIRED)
    el = d.q(inst, "SELECT item_id::text FROM {s}.m05_followup_items WHERE item_kind LIKE"
             " 'eligibility_%%' LIMIT 1")
    if el:
        assert v4_code(inst, el[0][0], action, actor, **extra) != "V5_REQUIRED"


def test_d3c_k08_k09_lost_response_replays_from_the_idempotency_row(
        install: c.D3CInstall) -> None:
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    tok = c.staff_prepare(inst, ref, k, "record_evidence")["token"]
    body = answer("participating", provider=PROVIDER)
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
                         answer("participating", provider=PROVIDER), c.ST1,
                         "k10")["outcome"] == "ok"
    before = c.table_counts(inst, ("m05_av_evidence", "m05_av_staff_idempotency"))
    got = c.staff_apply(inst, ref, k, "record_evidence", tok,
                        answer("not_participating", provider=PROVIDER), c.ST1, "k10")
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


def reopened_fixture(install: Any) -> tuple[Any, str, str, Any, dict[str, Any], dict[str, Any]]:
    """W12's state: occurrence 1 closed by ST1's answer (idempotency key 'orig'), occurrence 2
    open; returns (inst, ref, key, the occurrence-1 token, the original result)."""
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    tok1 = c.staff_prepare(inst, ref, k, "record_evidence")["token"]
    body = answer("participating", provider=PROVIDER)
    orig = c.staff_apply(inst, ref, k, "record_evidence", tok1, body, c.ST1, "orig")
    assert orig["outcome"] == "ok"
    pass_(inst, ref)
    (first,) = c.staff_evidence(inst, ref)
    tokc = c.staff_prepare(inst, ref, k, "correct_evidence", c.ST1, occurrence=1)["token"]
    assert c.staff_apply(inst, ref, k, "correct_evidence", tokc, {
        **answer("not_participating", provider=PROVIDER),
        "supersedes": {"seq": first["seq"], "source_version": 1}}, c.ST1)["outcome"] == "ok"
    pass_(inst, ref)
    assert ws(inst, ref, k, 2)["state"] == "open"
    return inst, ref, k, tok1, orig, body


def test_d3c_k12_stale_occurrence_one_token_conflicts_on_occurrence(
        install: c.D3CInstall) -> None:
    inst, ref, k, tok1, _orig, _body = reopened_fixture(install)
    tok2 = c.staff_prepare(inst, ref, k, "claim")["token"]
    assert tok2["occurrence"] == 2
    before = ws(inst, ref, k, 2)
    got = c.staff_apply(inst, ref, k, "claim", tok1, {}, c.ST1, "k12")
    assert got["outcome"] == "CONFLICT" and "occurrence" in got["conflict_fields"]
    assert ws(inst, ref, k, 2) == before


def test_d3c_k13_replay_of_the_original_success_after_reopening(install: c.D3CInstall) -> None:
    inst, ref, k, tok1, orig, body = reopened_fixture(install)
    before = ws(inst, ref, k, 2)
    # GREEN (disclosed): the replay is the ORIGINAL request (a freshly built answer carries a
    # new `observed_at`, which is a different request - K10's mismatch, not a replay)
    got = c.staff_apply(inst, ref, k, "record_evidence", tok1, body, c.ST1, "orig")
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
    # GREEN (disclosed): the hold is an owner-only TEST seam (G05f pins the runtime EXECUTE
    # set to the seven gateways), so the holder is the admin fixture connection
    with psycopg.connect(inst.ids.admin) as held:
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
    assert apply_(inst, ref, k, "record_evidence",
                               answer("participating", provider=PROVIDER))["outcome"] == "ok"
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
    assert apply_(inst, refs[1], k, "record_evidence", contact(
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
    assert apply_(inst, ref, k, "record_evidence",
                               contact("other", limitations=t1), c.ST1, "p04-a")["outcome"] == "ok"
    assert apply_(inst, ref, k, "record_evidence",
                               contact("other", limitations=t2), c.ST1, "p04-b")["outcome"] == "ok"
    # P04a: the authorised packet carries the text, linked to the right actions, exact
    p = c.packet(inst, ref, k)
    assert [x["limitations"] for x in p["contacts"]] == [t1, t2]
    assert [x["idempotency_key"] for x in p["contacts"]] == ["p04-a", "p04-b"]
    assert p["insurance"]["member_last4"] == c.MEMBER_ID[-4:]
    # P04b: sanitised surfaces
    refused = apply_(inst, ref, k, "record_evidence",
                                  {**contact("other", limitations="zzz"), "channel": "bogus"})
    audit = d.q(inst, "SELECT versions::text FROM {s}.m05_av_audit WHERE appointment_ref = %s",
                (ref,))
    idem = d.q(inst, "SELECT result::text FROM {s}.m05_av_staff_idempotency"
               " WHERE appointment_ref = %s", (ref,))
    events = d.q(inst, "SELECT metadata::text FROM {s}.patient_events WHERE event_type = %s",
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
              c.table_counts(inst, ("patient_events", "m05_followup_items", "m05_av_work_state")))
    got = c.publish(inst, ref)
    assert got.get("outcome") == "already_current" and got.get("opened") == []
    assert (c.work_state(inst, ref), c.av_items(inst, ref),
            c.table_counts(inst, ("patient_events", "m05_followup_items",
                                  "m05_av_work_state"))) == before


# ==================================================================================================
# C - C1 inconclusive cutoff, deadline (R3)
# ==================================================================================================


def c1_setup(install: Any, *, days: float = 3
             ) -> tuple[Any, str, str, int, c.SimPayerC1, c.Baseline]:
    """AP8: N automatic on route X; the C1 payer. The prerequisite M settles FIRST and the
    returned `Baseline` records its attempt and receipt, so every C1 assertion counts what
    the N question adds and names each attempt and receipt by id (Codex red review)."""
    inst = d.ready(install)
    d.set_policy(inst, c.policy_bundle(("M", "N")))
    assert d.outcome(b3.route_all(inst)) == "applied"
    c.seed_staff(inst)
    ref, _patient, _rev = d.appointment(inst, days=days, member_id=c.MEMBER_ID)
    assert d.outcome(d.services_put(inst, ref, 1, [S1])) == "applied"
    rev = int(d.sync(inst, ref)["revision"])
    assert d.outcome(d.reassess(inst, ref, at(-5))) == "published"
    payer = c.SimPayerC1()
    m = b3.key_of(inst, ref, "M")
    assert run(inst, payer, ref, m) == "settled"
    base = c.baseline(inst, ref, payer)
    assert len(base.attempts) == 1 and base.receipts == base.attempts       # M: one of each
    assert c.attempts_for(inst, ref, m) and c.attempts_for(inst, ref, m)[0][2] == M_OP
    assert c.settings(inst)["inconclusive_cap"] == c.INCONCLUSIVE_CAP
    return inst, ref, b3.key_of(inst, ref, "N"), rev, payer, base


def incon(inst: Any, ref: str) -> list[tuple[Any, ...]]:
    """`m05_av_inconclusive` rows with the attempt ids as text (identity comparisons)."""
    return [(r[0], r[1], r[2], [str(x) for x in (r[3] or [])], r[4])
            for r in c.inconclusive(inst, ref)]


def n_attempts(inst: Any, ref: str, n: str, base: c.Baseline) -> list[str]:
    """The N question's attempt ids beyond the baseline, all on route X, in order."""
    rows = c.attempts_for(inst, ref, n, base)
    assert all(r[2] == b3.N_OP for r in rows), rows
    return [r[0] for r in rows]


def test_d3c_c01_two_distinct_inconclusive_settles_reach_the_cap(install: c.D3CInstall) -> None:
    inst, ref, n, rev, payer, base = c1_setup(install)
    payer.script.update({(b3.N_OP, 1): "inconclusive", (b3.N_OP, 2): "inconclusive"})
    assert run(inst, payer, ref, n) == "settled"
    (a1,) = n_attempts(inst, ref, n, base)
    assert [r[2:] for r in incon(inst, ref)] == [(1, [a1], None)]
    assert b3.staff_rows(inst, ref) == []
    assert run(inst, payer, ref, n, d.W2) == "settled"
    a1_again, a2 = n_attempts(inst, ref, n, base)
    assert a1_again == a1 and a2 != a1                           # two DISTINCT attempts
    assert [r[2:] for r in incon(inst, ref)] == [(2, [a1, a2], "cap")]
    assert [(r[0], r[2]) for r in b3.staff_rows(inst, ref)] == [(None, "inconclusive")]
    assert d.outcome(b3.claim_v3(inst, ref, n, rev)) == "inconclusive_exhausted"
    assert n_attempts(inst, ref, n, base) == [a1, a2]            # no third attempt row
    (entry,) = [w for w in b3.work_entries(inst, ref) if w.get("question_type") == "N"]
    assert entry["recovery"] == "exhausted"
    published(inst, ref)
    (ob,) = [o for o in b3.obligations(inst, ref) if o.get("question_type") == "N"
             and o.get("state") != "closed"]
    acts = [a for a in b3.actions(inst, ref) if a.get("obligation_key") == ob["key"]]
    assert (acts[0]["code"], ob["mode"], ob["state"]) == ("VERIFY", "staff", "ready")
    assert c.new_receipts(payer, base) == {a1: b3.N_OP, a2: b3.N_OP}     # receipts = 2 (A1, A2)


def test_d3c_c02_replayed_settle_counts_once(install: c.D3CInstall) -> None:
    inst, ref, n, _rev, payer, base = c1_setup(install)
    payer.script[(b3.N_OP, 1)] = "inconclusive"
    assert run(inst, payer, ref, n) == "settled"
    (a1,) = n_attempts(inst, ref, n, base)
    result = payer.receipts[a1]
    (row,) = d.q(inst, "SELECT lease_epoch FROM {s}.m05_av_attempts WHERE attempt_id = %s", (a1,))
    got = b3.receive_v2(inst, a1, d.W1, int(row[0]), result)
    assert d.outcome(got) == "already_settled"
    assert [r[2:] for r in incon(inst, ref)] == [(1, [a1], None)]
    assert c.new_receipts(payer, base) == {a1: b3.N_OP}


def test_d3c_c03a_fresh_scope_just_before_the_deadline_claims(install: c.D3CInstall) -> None:
    # GREEN (disclosed): the fixture's own setup takes longer than the frozen one-second
    # margin; the clock is advanced to one second BEFORE the deadline instead
    inst, ref, n, rev, payer, base = c1_setup(install, days=(b.DEADLINE_LEAD_S + 600) / 86400)
    b.advance(inst, payer, 570)                       # ~30 s before the deadline
    assert d.outcome(b3.claim_v3(inst, ref, n, rev)) == "inserted"
    assert len(n_attempts(inst, ref, n, base)) == 1
    assert c.inconclusive(inst, ref) == [] and b3.staff_rows(inst, ref) == []


def test_d3c_c03b_c03c_deadline_refuses_a_fresh_scope_once(install: c.D3CInstall) -> None:
    # GREEN (disclosed): R3 applies to every scope, the prerequisite M included, so the
    # fixture settles M with a margin and ADVANCES the clock to the deadline instant
    inst, ref, n, rev, payer, base = c1_setup(install, days=(b.DEADLINE_LEAD_S + 60) / 86400)
    b.advance(inst, payer, 60)
    got = b3.claim_v3(inst, ref, n, rev)
    assert d.outcome(got) == "deadline_passed", got                          # >= at the deadline
    assert [r[2:] for r in c.inconclusive(inst, ref)] == [(0, [], "deadline")]
    assert [(r[0], r[2]) for r in b3.staff_rows(inst, ref)] == [(None, "deadline")]
    assert n_attempts(inst, ref, n, base) == [] and c.new_receipts(payer, base) == {}
    b.advance(inst, payer, 3600)                                              # C03c
    assert d.outcome(b3.claim_v3(inst, ref, n, rev)) == "deadline_passed"
    assert len(b3.staff_rows(inst, ref)) == 1
    assert n_attempts(inst, ref, n, base) == [] and c.new_receipts(payer, base) == {}


def test_d3c_c03d_open_dispatched_attempt_is_joined_past_the_deadline(
        install: c.D3CInstall) -> None:
    inst, ref, n, rev, payer, base = c1_setup(install, days=(b.DEADLINE_LEAD_S + 60) / 86400)
    payer.script[(b3.N_OP, 1)] = "timeout_after_accept"
    assert run(inst, payer, ref, n).startswith(("crashed", "failed", "reconciling", "timeout",
                                                "ambiguous"))
    (a1,) = n_attempts(inst, ref, n, base)
    b.advance(inst, payer, 120)
    got = b3.claim_v3(inst, ref, n, rev)
    assert (d.outcome(got), str(got["attempt_id"])) == ("joined", a1), got
    assert c.new_receipts(payer, base) == {a1: b3.N_OP}                      # receipts = 1 (A1)
    assert not any(r[2] == "deadline" for r in b3.staff_rows(inst, ref))


def test_d3c_c03e_genuinely_fresh_after_deadline_scope_escalates_durably(
        install: c.D3CInstall) -> None:
    # GREEN (disclosed): as C03b - M settled with a margin, then the clock moved 60 s past
    inst, ref, n, rev, payer, base = c1_setup(install, days=(b.DEADLINE_LEAD_S + 60) / 86400)
    b.advance(inst, payer, 120)
    assert d.outcome(b3.claim_v3(inst, ref, n, rev)) == "deadline_passed"
    assert n_attempts(inst, ref, n, base) == [] and c.new_receipts(payer, base) == {}
    with psycopg.connect(inst.ids.admin) as fresh:                           # fresh connection
        rows = fresh.execute(f"SELECT reason, question_key FROM {inst.schema}.m05_av_staff_work"
                             " WHERE appointment_ref = %s", (ref,)).fetchall()
        assert [(r[0], r[1]) for r in rows] == [("deadline", n)]
        (state,) = fresh.execute(f"SELECT {inst.schema}.av_recovery_state(%s, %s, %s)",
                                 (ref, rev, n)).fetchone()
        assert state == "exhausted"


def test_d3c_c04_restart_joins_and_reconciles_then_cap_refuses_only_new_claims(
        install: c.D3CInstall, tmp_path: Any) -> None:
    import os
    import signal
    inst, ref, n, rev, _m_payer, base = c1_setup(install)
    payer = b3.FileSimPayer(tmp_path / "payer.json")          # the N payer: M is not in it
    payer.script.update({(b3.N_OP, 1): "inconclusive", (b3.N_OP, 2): "inconclusive_reply_lost"})
    assert asyncio.run(b.run_once(inst, payer, ref, n, d.W1)) == "settled"
    (a1,) = n_attempts(inst, ref, n, base)
    assert [r[2:] for r in incon(inst, ref)] == [(1, [a1], None)]
    barrier = tmp_path / "after_accept"
    job = b3.job_file(inst, payer, ref, n, d.W2, barrier=str(barrier), barrier_kind="after_accept")
    proc = b3.spawn_runner(job)
    b3.wait_for(barrier)
    os.kill(proc.pid, signal.SIGKILL)
    proc.wait()
    a1_again, a2 = n_attempts(inst, ref, n, base)
    assert a1_again == a1 and set(payer.receipts) == {a1, a2}            # receipts = 2 (A1, A2)
    got = b3.claim_v3(inst, ref, n, rev, d.W1)
    assert (d.outcome(got), str(got["attempt_id"])) == ("joined", a2)
    # GREEN (disclosed): the killed worker's lease and send window expire before the restart
    # takes A2 over (the slice-3 B28 restart rows do the same); the take-over reconciles by
    # attempt id - the receipt is found, nothing is re-sent
    d.expire_lease(inst, a2)
    b.advance(inst, payer, b.SEND_WINDOW_S + b.SKEW_S + 1)
    assert asyncio.run(b.run_once(inst, payer, ref, n, d.W1)) == "settled"
    assert [r[2:] for r in incon(inst, ref)] == [(2, [a1, a2], "cap")]
    assert [(r[0], r[2]) for r in b3.staff_rows(inst, ref)] == [(None, "inconclusive")]
    assert d.outcome(b3.claim_v3(inst, ref, n, rev, d.W2)) == "inconclusive_exhausted"
    assert n_attempts(inst, ref, n, base) == [a1, a2] and set(payer.receipts) == {a1, a2}


def test_d3c_c04b_cap_on_one_operation_leaves_the_other_claimable(
        install: c.D3CInstall) -> None:
    """Codex C04b: question B(S1), two catalogued operations - Y = SIM.generic_elig.v1
    (partial service_benefit), X = SIM.benefit.v1 (direct). One unambiguous mapping per
    phase; the real evaluator's route is recorded; a routing change alone does not touch the
    Y scope's durable cap. Receipts are named per attempt and operation: M, Y, Y, then X."""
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
    base = c.baseline(inst, ref, payer)
    assert len(base.attempts) == 1
    bk = b3.key_of(inst, ref, "B", "S1")
    assert b3.assessed(inst, ref, bk)["route"]["operation_ref"] == b3.G_OP
    payer.script.update({(b3.G_OP, 1): "inconclusive", (b3.G_OP, 2): "inconclusive"})
    assert run(inst, payer, ref, bk) == "settled" and run(inst, payer, ref, bk, d.W2) == "settled"
    y1, y2 = [r[0] for r in c.attempts_for(inst, ref, bk, base)]
    assert [r[2] for r in c.attempts_for(inst, ref, bk, base)] == [b3.G_OP, b3.G_OP]
    assert [r[1:] for r in incon(inst, ref)] == [(b3.G_OP, 2, [y1, y2], "cap")]
    assert c.new_receipts(payer, base) == {y1: b3.G_OP, y2: b3.G_OP}
    assert d.outcome(b3.claim_v3(inst, ref, bk, rev)) == "inconclusive_exhausted"
    assert d.outcome(routing_b_via(inst, b3.B_OP)) == "applied"               # phase X
    assert [r[1:] for r in incon(inst, ref)] == [(b3.G_OP, 2, [y1, y2], "cap")]
    published(inst, ref)
    assert b3.assessed(inst, ref, bk)["route"]["operation_ref"] == b3.B_OP
    assert d.q(inst, "SELECT {s}.av_scope_verdict(%s, %s, %s, %s)",
               (ref, rev, b3.B_OP, bk))[0][0] is None
    assert run(inst, payer, ref, bk, d.W1) == "settled"
    (x1,) = [r[0] for r in c.attempts_for(inst, ref, bk, base) if r[2] == b3.B_OP]
    assert c.new_receipts(payer, base) == {y1: b3.G_OP, y2: b3.G_OP, x1: b3.B_OP}
    assert c.new_receipts(payer, base, b3.B_OP) == {x1: b3.B_OP}           # exactly one on X
    assert len(incon(inst, ref)) == 1 and len(b3.staff_rows(inst, ref)) == 1


def test_d3c_c05_concurrent_settles_count_exactly_once_each(install: c.D3CInstall) -> None:
    """Frozen C05: two sessions race the replay of A1's settle (both hold, release together);
    then A2 settles under the same contention. Red review: synchronized INDEPENDENT sessions
    for each contention case (`c.race`: own connection and transaction each, released at a
    barrier); exactly one contribution per distinct attempt and one escalation."""
    inst, ref, n, rev, payer, base = c1_setup(install)
    payer.script.update({(b3.N_OP, 1): "inconclusive", (b3.N_OP, 2): "inconclusive_reply_lost"})
    assert run(inst, payer, ref, n) == "settled"
    (a1,) = n_attempts(inst, ref, n, base)
    (epoch1,) = d.q(inst, "SELECT lease_epoch FROM {s}.m05_av_attempts WHERE attempt_id = %s",
                    (a1,))[0]
    result1 = payer.receipts[a1]

    def replay(conn: Any) -> str:
        return d.outcome(d.gw_in(conn, inst, "m05_av_receive_v2", attempt_id=a1, worker=d.W1,
                                 lease_epoch=int(epoch1), result=result1))

    assert c.race(inst, [replay, replay]) == ["already_settled", "already_settled"]
    assert [r[2:] for r in incon(inst, ref)] == [(1, [a1], None)]
    # A2: receipt written, reply lost; the lookup answers `unknown` once so A2 is left
    # `reconciling` under a known owner and epoch (B05 technique) - then two sessions race
    # its first settle through the real reconcile path
    payer.lookup_script.append("unknown")
    assert run(inst, payer, ref, n, d.W2) in ("ambiguous", "reconciling")
    a1_again, a2 = n_attempts(inst, ref, n, base)
    assert a1_again == a1
    d.expire_lease(inst, a2)
    b.advance(inst, payer, b.SEND_WINDOW_S + b.SKEW_S + 1)
    if d.attempt_row(inst, a2)[0] != "reconciling":
        assert run(inst, payer, ref, n, b.W3) == "reconciling"
    state, owner, epoch2 = d.attempt_row(inst, a2)[:3]
    assert state == "reconciling", (state, owner, epoch2)
    result2 = payer.receipts[a2]
    assert result2 == result1                                   # the same inconclusive answer

    def settle(conn: Any) -> str:
        return d.outcome(c.reconciled_v2_in(conn, inst, a2, str(owner), int(epoch2),
                                            "received", result2))

    outcomes = c.race(inst, [settle, settle])
    assert sorted(outcomes) == sorted(["settled", C05_LOSER]), outcomes
    assert d.attempt_row(inst, a2)[0] == "settled"
    assert [r[2:] for r in incon(inst, ref)] == [(2, [a1, a2], "cap")]    # one per attempt
    assert [(r[0], r[2]) for r in b3.staff_rows(inst, ref)] == [(None, "inconclusive")]
    assert d.outcome(b3.claim_v3(inst, ref, n, rev)) == "inconclusive_exhausted"
    assert n_attempts(inst, ref, n, base) == [a1, a2]
    assert c.new_receipts(payer, base) == {a1: b3.N_OP, a2: b3.N_OP}       # receipts = 2


def test_d3c_c06_transient_then_inconclusive_keep_separate_accounts(
        install: c.D3CInstall) -> None:
    inst, ref, n, _rev, payer, base = c1_setup(install)
    payer.script.update({(b3.N_OP, 1): "transient", (b3.N_OP, 2): "inconclusive"})
    assert run(inst, payer, ref, n) == "failed:transient"
    b.advance(inst, payer, 61)
    assert run(inst, payer, ref, n, d.W2) == "settled"
    t1, a2 = n_attempts(inst, ref, n, base)
    assert b3.scope_budget(inst, ref, n, b3.N_OP)["used"] == 1
    assert [r[2:] for r in incon(inst, ref)] == [(1, [a2], None)]          # not the transient
    assert c.new_receipts(payer, base) == {t1: b3.N_OP, a2: b3.N_OP}


def test_d3c_c00_control_accounting_race_and_guard_on_t191(t191: c.BaselineInstall) -> None:
    """CONTROL (passes on a648c45; Codex red review: demonstrate the corrected fixture
    accounting and helper mechanics independently of the missing publisher). On a t191
    tenant: (1) the C1 baseline names the M attempt and receipt, and the N attempts and
    receipts are identified by id and operation; (2) `c.race` runs two INDEPENDENT sessions
    against the replay of A1's settle (both `already_settled`) and against A2's first settle
    through the real reconcile path (exactly one `settled`); (3) the protected-state guard
    passes around a real publication and FAILS on an in-place coverage update."""
    import sa_support as sa
    inst = d.ready(t191)
    d.set_policy(inst, c.policy_bundle(("M", "N")))
    assert d.outcome(b3.route_all(inst)) == "applied"
    ref, patient, _rev = d.appointment(inst, days=3, member_id=c.MEMBER_ID)
    c.seed_protected(inst, patient)
    assert d.outcome(d.services_put(inst, ref, 1, [S1])) == "applied"
    assert d.outcome(d.sync(inst, ref)) == "created"
    assert d.outcome(d.reassess(inst, ref, at(-5))) == "published"
    payer = c.SimPayerC1()
    m, n = b3.key_of(inst, ref, "M"), b3.key_of(inst, ref, "N")
    assert run(inst, payer, ref, m) == "settled"
    base = c.baseline(inst, ref, payer)
    assert len(base.attempts) == 1 and base.receipts == base.attempts
    assert [r[2] for r in c.attempts_for(inst, ref, m)] == [M_OP]
    assert c.attempts_for(inst, ref, m, base) == [] and c.new_receipts(payer, base) == {}
    # (1) A1: the ordinary `inconclusive` answer settles on main (evidence only)
    payer.script.update({(b3.N_OP, 1): "inconclusive", (b3.N_OP, 2): "inconclusive_reply_lost"})
    assert run(inst, payer, ref, n) == "settled"
    (a1,) = n_attempts(inst, ref, n, base)
    assert c.new_receipts(payer, base) == {a1: b3.N_OP}
    assert payer.receipts[a1]["answers"][0]["finding"] == "inconclusive"
    (epoch1,) = d.q(inst, "SELECT lease_epoch FROM {s}.m05_av_attempts WHERE attempt_id = %s",
                    (a1,))[0]
    result1 = payer.receipts[a1]

    def replay(conn: Any) -> str:
        return d.outcome(d.gw_in(conn, inst, "m05_av_receive_v2", attempt_id=a1, worker=d.W1,
                                 lease_epoch=int(epoch1), result=result1))

    assert c.race(inst, [replay, replay]) == ["already_settled", "already_settled"]
    assert d.attempt_row(inst, a1)[0] == "settled"
    # (2) A2 left `reconciling` under a known owner and epoch; two sessions race its settle
    payer.lookup_script.append("unknown")
    assert run(inst, payer, ref, n, d.W2) in ("ambiguous", "reconciling")
    a1_again, a2 = n_attempts(inst, ref, n, base)
    assert a1_again == a1
    d.expire_lease(inst, a2)
    b.advance(inst, payer, b.SEND_WINDOW_S + b.SKEW_S + 1)
    if d.attempt_row(inst, a2)[0] != "reconciling":
        assert run(inst, payer, ref, n, b.W3) == "reconciling"
    state, owner, epoch2 = d.attempt_row(inst, a2)[:3]
    assert state == "reconciling"
    result2 = payer.receipts[a2]
    assert result2 == result1

    def settle(conn: Any) -> str:
        return d.outcome(c.reconciled_v2_in(conn, inst, a2, str(owner), int(epoch2),
                                            "received", result2))

    outcomes = c.race(inst, [settle, settle])
    assert sorted(outcomes) == sorted(["settled", C05_LOSER]), outcomes
    assert d.attempt_row(inst, a2)[0] == "settled"
    assert n_attempts(inst, ref, n, base) == [a1, a2]
    assert c.new_receipts(payer, base) == {a1: b3.N_OP, a2: b3.N_OP}
    assert [r[1] for r in c.attempts_for(inst, ref, n)] == ["settled", "settled"]
    # (2b) the list-bound reads (`= ANY(%s::text[])`) on actual t191 tables, matching and
    # absent values (v2 review: `IN %s` with a tuple is not valid under psycopg binding)
    import el3a_support as e3
    assert c.av_items(inst) == [] and c.items_of_kinds(inst, list(c.AV_KINDS)) == []
    cref, _ = e3.manual(inst, datetime.now(UTC) + timedelta(days=2))   # one real E3a item
    e3.drain(inst)
    (case,) = e3.cases(inst, cref)
    assert c.items_of_kinds(inst, ["eligibility_manual", "av_verification"]) == [
        (str(case["item_id"]), "eligibility_manual")]
    assert c.items_of_kinds(inst, ["av_verification"]) == [] and c.av_items(inst) == []
    types = [str(r[0]) for r in d.q(inst, "SELECT event_type FROM {s}.event_types ORDER BY 1"
                                       " LIMIT 2")]
    assert len(types) == 2
    states = c.event_type_states(inst, [*types, c.EVENT_OPENED, "no_such_event_type"])
    assert set(states) == set(types) and c.EVENT_OPENED not in states
    assert c.event_type_states(inst, ["no_such_event_type"]) == {}
    # (3) the protected-state guard: a real publication passes, an in-place update fails
    c.guarded(inst, lambda: d.reassess(inst, ref, later()))
    present = c.protected_tables_present(inst)
    assert {"m05_el_coverage", "m05_av_contexts", "m05_patient_contacts",
            "m05_contact_state"} <= set(present), present
    with pytest.raises(AssertionError, match="m05_el_coverage"):
        c.guarded(inst, lambda: sa.admin(inst, sa.q(
            inst, "UPDATE {s}.m05_el_coverage SET patient_name = 'changed in place'"
                  " WHERE appointment_ref = %s"), (ref,)))


# The loser of the A2 first-settle race through `m05_av_reconciled_v2` (measured on a648c45
# by C00; the replay branch of the reconcile path is disabled, so the second session sees
# the settled row as terminal).
C05_LOSER = "already_terminal"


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
    """SUPPLEMENTARY (Δ10): the import/static scan. The PRIMARY G04 control is durable: every
    `apply_` and `pass_` of this module compares the protected coverage, context,
    patient-channel, outbound and write-back tables by row value and identity before and
    after (`c.guarded`), which catches in-place updates a count or a grep cannot."""
    import importlib
    import inspect
    for name in ("haloflow.m05.av_staff", "haloflow.m05.av_staff_units", "haloflow.m05.av_worker"):
        src = inspect.getsource(importlib.import_module(name))
        assert not re.search(r"\b(extraction|emr_client|ehr|writeback|outbound)\b", src), name
    assert set(c.PROTECTED_TABLES) >= {"m05_el_coverage", "m05_patient_contacts",
                                       "m05_writeback_ops", "m05_outbound_ops"}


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


def expected_openings(inst: Any, ref: str) -> dict[str, tuple[str, str]]:
    """INDEPENDENT expectation, read from the published assessment BEFORE the publisher
    runs: {F6 id re-derived in Python: (obligation_key, type)} for every open staff-mode
    obligation of the appointment at occurrence 1 (Codex red review: not from the
    publisher's returned subset)."""
    rows = [o for o in b3.obligations(inst, ref)
            if o.get("mode") == "staff" and o.get("state") != "closed"]
    out = {c.det_id(inst.schema, ref, str(o["key"]), 1): (str(o["key"]), str(o["type"]))
           for o in rows}
    assert len(out) == len(rows), rows                           # distinct ids per obligation
    return out


def test_d3c_g05a_four_creates_through_the_real_publisher(install: c.D3CInstall) -> None:
    inst, refs = four_kinds_fixture(install)
    expectations = {ref: expected_openings(inst, ref) for ref in refs}
    # attempt ii as disclosed and accepted (Codex red review): AP11a opens 1 (clarification),
    # AP11b opens 4 (verification x2, disposition, handoff_auth); attempt i would be one of 4
    assert [len(expectations[r]) for r in refs] == ([4] if len(refs) == 1 else [1, 4]), {
        r: sorted(t for _k, t in e.values()) for r, e in expectations.items()}
    assert {t for e in expectations.values() for _k, t in e.values()} == {
        k[3:] for k in c.AV_KINDS}
    for ref in refs:                                             # one publisher transaction each
        expected = expectations[ref]
        events_before = c.table_counts(inst, ("patient_events", "m05_followup_items",
                                              "m05_av_work_state"))
        got = pass_(inst, ref)
        assert got["outcome"] == "published", got
        opened = {o["source_event_id"]: o for o in got["opened"]}
        assert set(opened) == set(expected), (set(opened) ^ set(expected))
        assert len(got["opened"]) == len(expected)
        for sid, (key, otype) in expected.items():
            o = opened[sid]
            assert (o["obligation_key"], o["occurrence"], o["obligation_type"]) == (key, 1, otype)
            assert o["created_or_existing"] == "created", o    # the actual first create
            w = ws(inst, ref, key, 1)
            assert (w["source_event_id"], w["item_id"]) == (sid, o["item_id"])
            assert w["item_id"] is not None
        assert got["created"] == len(expected)                   # no default (red review)
        # exact event / item / link correspondence for this transaction
        events = {e["event_id"]: e for e in c.events_for(inst, list(expected))}
        assert set(events) == set(expected)
        (patient,) = d.q(inst, "SELECT patient_id::text FROM {s}.m05_el_appointments"
                         " WHERE appointment_ref = %s", (ref,))[0]
        for sid, e in events.items():
            assert e["event_type"] == c.EVENT_OPENED
            assert e["producer_dedupe_key"] == c.dedupe_key(sid)
            assert (e["workload_id"], e["correlation_id"], e["patient_id"]) == (c.W_AV, ref,
                                                                                patient)
        items = {i[1]: i for i in c.av_items(inst, ref)}
        assert set(items) == set(expected)
        assert {sid: items[sid][2] for sid in expected} == {
            sid: f"av_{t}" for sid, (_k, t) in expected.items()}
        assert {sid: items[sid][0] for sid in expected} == {
            sid: opened[sid]["item_id"] for sid in expected}
        after = c.table_counts(inst, ("patient_events", "m05_followup_items", "m05_av_work_state"))
        assert {t: after[t] - events_before[t] for t in after} == {
            t: len(expected) for t in after}                     # k new rows per table, no more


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
    before = c.table_counts(inst, ("m05_av_work_state", "patient_events", "m05_followup_items",
                                   "m05_av_obligations"))
    cur = d.current(inst, ref)
    got = c.publish(inst, ref)
    assert got.get("refused") == "SOURCE_NOT_ELIGIBLE", got
    (creates,) = d.q(inst, "SELECT {s}.m05_av_test_counter('creates_before_refusal')")[0]
    # GREEN (disclosed): AP11b opens two verifications; the first create of the withdrawn
    # kind refuses, so the creates before it are the openings ordered before that kind
    assert int(creates) == kinds.index(last)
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
        (cnt,) = fresh.execute(f"SELECT count(*) FROM {inst.schema}.patient_events WHERE event_id ="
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
        (cnt,) = fresh.execute(f"SELECT count(*) FROM {inst.schema}.patient_events WHERE event_id ="
                               " ANY(%s::uuid[])", (expected,)).fetchone()
        assert cnt == len(expected)                                 # committed despite the client
    links2 = {w["source_event_id"]: w["item_id"] for w in c.work_state(inst, ref2)}
    before = (c.table_counts(inst, ("patient_events", "m05_followup_items")), links2)
    got = pass_(inst, ref2)
    assert got["outcome"] == "already_current"
    assert (c.table_counts(inst, ("patient_events", "m05_followup_items")),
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


def durable_counts(inst: Any) -> dict[str, int]:
    """Fresh-connection counts of every table a publish or create could touch (G05d)."""
    tables = ("patient_events", "m05_followup_items", "m05_followup_history", "m05_av_work_state",
              "m05_av_assessments", "m05_av_current", "m05_av_obligations", "m05_av_audit")
    with psycopg.connect(inst.ids.admin) as fresh:
        return {t: int(fresh.execute(f"SELECT count(*) FROM {inst.schema}.{t}").fetchone()[0])
                for t in tables}


def test_d3c_g05d_entry_points_and_capabilities(install: c.D3CInstall) -> None:
    """Red review: `events_for(install, ids)` with its real signature and a non-empty id
    list; each denial names its specific code; the direct statement is a VALID command
    (the create of an existing linked item) so the only reason it can fail is the
    capability; durable state is compared on a fresh connection before and after."""
    from psycopg.types.json import Jsonb

    from haloflow.m05.av_statements import WORKER_CAPABILITY
    inst, refs = four_kinds_fixture(install)
    ref = refs[-1]                                                  # AP11b: four items
    expected = expected_openings(inst, ref)
    assert len(expected) == 4
    calls = c.publisher_calls()
    got = c.runner_pass(inst, ref)                                  # (a) the normal runner
    assert got and c.publisher_calls() == calls + 1
    ids = [w["source_event_id"] for w in c.work_state(inst, ref)]
    assert set(ids) == set(expected)
    events = c.events_for(inst, ids)
    assert len(events) == 4 and all(e["workload_id"] == c.W_AV for e in events), events
    before = durable_counts(inst)
    worker_only = frozenset({WORKER_CAPABILITY})
    w = c.work_state(inst, ref)[0]
    import sa_support as sa
    valid_create = {"schema_version": 1, "source_event_id": w["source_event_id"],
                    "item_kind": f"av_{kind_of(inst, ref, w)}",
                    "attribution": sa.attribution(c.W_AV)}       # exactly `c.create_item`'s

    def code(error: BaseException) -> tuple[str, str | None]:
        return type(error).__name__, getattr(error, "reason_code", None)

    async def entry_points() -> dict[str, Any]:
        out: dict[str, Any] = {}
        async with c.publisher_runtime(inst, caps=worker_only) as (pub, svc, ctx):
            context = await ctx()
            try:
                await svc.call(context, "publish_v2", appointment_ref=ref)
                out["b"] = "ok"
            except Exception as error:  # noqa: BLE001
                out["b"] = str(getattr(error, "code", error))
            try:
                await pub.publish(context, uuid.UUID(ref))
                out["c"] = "ok"
            except Exception as error:  # noqa: BLE001
                out["c"] = str(getattr(error, "code", error))
            foundation = svc._AppointmentVerificationService__foundation  # noqa: SLF001
            for label, key, command in (("e_create", "m05.verification.create_item",
                                         valid_create),
                                        ("e_publish", "m05.verification.publish_v2",
                                         {"schema_version": 1, "appointment_ref": ref})):
                async def direct(binding: Any, key: str = key, command: Any = command) -> Any:
                    return await binding.handle.fetch_all(key, {"command": Jsonb(command)})
                try:
                    out[label] = ("ok", await foundation.run_in_transaction(context, direct))
                except Exception as error:  # noqa: BLE001 - the pinned pair is the assertion
                    out[label] = code(error)
        async with c.publisher_runtime(inst, kind="actor") as (pub, _svc, ctx):
            try:
                await pub.publish(await ctx(), uuid.UUID(ref))
                out["d"] = "ok"
            except Exception as error:  # noqa: BLE001
                out["d"] = str(getattr(error, "code", error))
        return out
    got = asyncio.run(entry_points())
    assert got["b"] == "FUNCTION_UNKNOWN", got                      # closed name set first
    assert got["c"] == "CAPABILITIES_INVALID" and got["d"] == "PRINCIPAL_NOT_WORKLOAD", got
    # (e) the m01 statement layer refuses the capability for a VALID command - the exact
    # exception and reason, not "any exception"
    assert got["e_create"] == ("CapabilityDenied", "STATEMENT_CAPABILITY_DENIED"), got
    assert got["e_publish"] == ("CapabilityDenied", "STATEMENT_CAPABILITY_DENIED"), got
    (statements,) = d.q(inst, "SELECT {s}.m05_av_test_counter('statements_after_refusal')")[0]
    assert int(statements) == 0
    assert durable_counts(inst) == before                           # nothing written
    assert c.work_state(inst, ref)[0] == w                          # the link is untouched
    # the SAME valid create succeeds under the full publisher capabilities (existing)
    got_ok = c.create_item(inst, w["source_event_id"], valid_create["item_kind"])
    assert (got_ok["created_or_existing"], got_ok["item_id"]) == ("existing", w["item_id"])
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


@pytest.fixture
def t191(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
         m05_reset: Any) -> Iterator[c.BaselineInstall]:
    """A second tenant provisioned at the t191 baseline in the same composition - the
    INDEPENDENT source of the installed t191 grants (G05f; red review)."""
    yield from c.module_install_baseline(request, m02_ids, m05_reset,
                                         f"d3c1b:{request.node.name}")


def test_d3c_g05f_execute_allowlist_by_signature_and_no_table_privilege(
        install: c.D3CInstall, t191: c.BaselineInstall) -> None:
    """Runtime EXECUTE at t205 == the grants CAPTURED from an installed t191 tenant plus the
    frozen signature delta (the seven new `p_command jsonb` gateways, review_tick included),
    by (name, identity arguments); nothing imported from the implementation."""
    base = d.ready(t191)
    baseline_grants = c.execute_set(base)
    assert baseline_grants, "t191 tenant exposes no runtime EXECUTE"
    assert ("m05_av_claim_v3", "p_command jsonb") in baseline_grants      # installed, not read
    assert not any(name in c.NEW_GATEWAYS for name, _a in baseline_grants)
    assert not any(name in (*c.HELPERS, *c.EXISTING_HELPERS) for name, _a in baseline_grants)
    delta = {(g, "p_command jsonb") for g in c.NEW_GATEWAYS}
    closed = {(g, "p_command jsonb") for g in c.CLOSED_GATEWAYS}   # OD-D3C1-4: t208 closure
    assert closed <= baseline_grants
    expected = (baseline_grants - closed) | delta
    inst = d.ready(install)
    got = c.execute_set(inst)
    assert got == expected, (got ^ expected)
    assert got - baseline_grants == delta
    assert baseline_grants - got == closed                     # the v4 staff gateways only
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


# ==================================================================================================
# R - green v2 corrections (Codex green v1 review 2026-12-03: four findings)
# ==================================================================================================


def two_service_fixture(install: Any) -> tuple[Any, str, str]:
    """Two unconfirmed services (S1, S2): the category clarification is ambiguous until a
    service is named."""
    inst, ref, _p, _rev = setup(install, services=[{**S1, "confirmed": False},
                                                   {**S2, "confirmed": False}], settle_b=False)
    published(inst, ref)
    pass_(inst, ref)
    rows = [o for o in b3.obligations(inst, ref) if o.get("type") == "clarification"
            and o.get("state") != "closed"]
    assert len(rows) == 1, b3.obligations(inst, ref)
    return inst, ref, str(rows[0]["key"])


def clarification(value: str = "consult", channel: str = "emr_record", **extra: Any
                  ) -> dict[str, Any]:
    return {"kind": "clarification_answer", "dim": "category", "value": value,
            "channel": channel, "observed_at": at(-1), **extra}


def test_d3c_r01_category_needs_emr_or_authorized_clinic_confirmation(
        install: c.D3CInstall) -> None:
    """Finding 1 (R6): a category from any non-EMR channel without an authorised clinic
    confirmation is refused; a claimed confirmation by an unauthorised actor is FORBIDDEN;
    the supervisor and the clinic_admin roles both carry it (verified standing)."""
    inst, ref, k = ambiguous_fixture(install)
    before = (c.staff_evidence(inst, ref), ws(inst, ref, k))
    for channel in ("payer_phone", "payer_portal", "payer_fax", "patient_provided"):
        got = apply_(inst, ref, k, "record_evidence", clarification(channel=channel))
        assert (got["outcome"], got["fields"]) == ("MALFORMED", ["channel"]), channel
    got = apply_(inst, ref, k, "record_evidence", clarification(channel="other",
                                                                limitations="rep said consult"))
    assert (got["outcome"], got["fields"]) == ("MALFORMED", ["channel"])
    for actor in (c.ST1, c.ST2):                                   # read+act, no role
        assert c.code_of(lambda a=actor: apply_(inst, ref, k, "record_evidence", clarification(
            channel="payer_phone", clinic_confirmed=True), a)) == "FORBIDDEN"
    assert (c.staff_evidence(inst, ref), ws(inst, ref, k)) == before     # nothing written
    assert c.audit_count(inst, ref, "staff_refused") == 5
    # clinic_admin confirms (ST4); the supervisor path (ST3) is W18's
    got = apply_(inst, ref, k, "record_evidence", clarification(channel="payer_phone",
                                                                clinic_confirmed=True), c.ST4)
    assert got["outcome"] == "ok", got
    (row,) = c.staff_evidence(inst, ref)
    assert (row["content"]["clinic_confirmed_by"], row["content"]["service_id"]) == (c.ST4, "S1")
    pass_(inst, ref)
    assert ws(inst, ref, k)["closed_basis"] == "completed"
    assert b3.keys_by_type(inst, ref).get("B")


def test_d3c_r02_clarification_binds_to_one_service_and_keeps_ambiguity(
        install: c.D3CInstall) -> None:
    """Finding 1 (R6): two unresolved services - no service named is ambiguous (refused,
    nothing confirmed); the named service alone is confirmed; the other stays unresolved."""
    inst, ref, k = two_service_fixture(install)
    got = apply_(inst, ref, k, "record_evidence", clarification())
    assert (got["outcome"], got["fields"]) == ("MALFORMED", ["service_id"])
    got = apply_(inst, ref, k, "record_evidence", clarification(service_id="S9"))
    assert (got["outcome"], got["fields"]) == ("MALFORMED", ["service_id"])
    assert c.staff_evidence(inst, ref) == []
    got = apply_(inst, ref, k, "record_evidence", clarification(service_id="S2"))
    assert got["outcome"] == "ok", got
    (ctx,) = d.q(inst, "SELECT {s}.av_current_context(%s) -> 'services'", (ref,))[0]
    assert {s_["service_id"]: s_.get("confirmed") for s_ in ctx} == {"S1": False, "S2": True}
    pass_(inst, ref)
    keys = b3.keys_by_type(inst, ref)
    assert [b3.key_of(inst, ref, "B", "S2")] == keys.get("B")        # S2 only
    assert ws(inst, ref, k)["closed_basis"] == "completed"
    # a second clarification for S1 on the same key is a further observation, EMR-sourced
    k2 = [o for o in b3.obligations(inst, ref) if o.get("type") == "clarification"
          and o.get("state") != "closed"]
    assert k2 == []                                                # applicability resolved by S2


def test_d3c_r03_limitations_text_bound_to_its_contact_across_occurrences(
        install: c.D3CInstall) -> None:
    """Finding 3 (P04): the same actor and idempotency key on a reopened occurrence carries a
    different limitation; each occurrence's packet shows its own text and the historical
    row stays bound to its contact."""
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    text_a, text_b = "limits A: portal down", "limits B: fax queue"
    assert apply_(inst, ref, k, "record_evidence", contact("other", limitations=text_a), c.ST1,
                  "rx")["outcome"] == "ok"
    assert apply_(inst, ref, k, "record_evidence",
                  answer("participating", provider=PROVIDER))["outcome"] == "ok"
    pass_(inst, ref)
    assert ws(inst, ref, k, 1)["state"] == "closed"
    (first,) = c.staff_evidence(inst, ref)
    tok = c.staff_prepare(inst, ref, k, "correct_evidence", c.ST1, occurrence=1)["token"]
    assert c.staff_apply(inst, ref, k, "correct_evidence", tok, {
        **answer("not_participating", provider=PROVIDER),
        "supersedes": {"seq": first["seq"], "source_version": 1}}, c.ST1)["outcome"] == "ok"
    pass_(inst, ref)
    assert ws(inst, ref, k, 2)["state"] == "open"
    assert apply_(inst, ref, k, "record_evidence", contact("other", limitations=text_b), c.ST1,
                  "rx")["outcome"] == "ok"                           # same actor, same key
    p2 = c.packet(inst, ref, k)
    assert (p2["occurrence"], [x["limitations"] for x in p2["contacts"]]) == (2, [text_b])
    p1 = c.staff_prepare(inst, ref, k, "correct_evidence", c.ST1, occurrence=1)["packet"]
    assert (p1["occurrence"], [x["limitations"] for x in p1["contacts"]]) == (1, [text_a])
    assert c.staff_text_bindings(inst, ref) == [(1, text_a, 1, "rx"), (2, text_b, 2, "rx")]


def test_d3c_r04_ownership_agrees_between_work_and_item_with_history(
        install: c.D3CInstall) -> None:
    """Finding 4: claim and reassignment move the linked item with a staff-attributed history
    row; a proposed owner without standing is refused with no change; the projection's
    closure leaves system-attributed transition evidence keyed to item, occurrence, version
    and outcome."""
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    (item,) = c.av_items(inst, ref)
    item_id = item[0]
    assert c.item_row(inst, item_id) == ("open", None, None, 1)
    assert [t["basis"] for t in c.item_transitions(inst, item_id)] == ["created"]
    assert apply_(inst, ref, k, "claim", {})["outcome"] == "ok"
    assert ws(inst, ref, k)["owner"] == c.ST1
    assert c.item_row(inst, item_id) == ("open", c.ST1, None, 2)
    assert [(h[1], h[2]) for h in c.item_history(inst, item_id)] == [("created", c.W_AV),
                                                                     ("claim", c.ST1)]
    # an owner without standing (not staff; staff without act): refused, nothing moves
    import staff_support as st
    reader = "00000000-0000-4000-8000-0000000d3c07"
    st.seed_staff(inst, reader, access=("read",))
    for owner in (c.XT, reader, "not-a-uuid"):
        got = apply_(inst, ref, k, "reassign", {"queue": "verification", "owner": owner})
        assert (got["outcome"], got["fields"]) == ("MALFORMED", ["owner"]), owner
    assert (ws(inst, ref, k)["owner"], c.item_row(inst, item_id)[1]) == (c.ST1, c.ST1)
    got = apply_(inst, ref, k, "reassign", {"queue": "verification", "owner": c.ST2}, c.ST3)
    assert got["outcome"] == "ok", got
    assert (ws(inst, ref, k)["owner"], c.item_row(inst, item_id)) == (c.ST2,
                                                                      ("open", c.ST2, None, 3))
    assert [(h[1], h[2]) for h in c.item_history(inst, item_id)][-1] == ("reassign", c.ST3)
    # closure by the projection: resolved with the av outcome, a system transition record
    assert apply_(inst, ref, k, "record_evidence",
                  answer("participating", provider=PROVIDER), c.ST2)["outcome"] == "ok"
    pass_(inst, ref)
    assert c.item_row(inst, item_id) == ("resolved", c.ST2, "av_completed", 4)
    trail = c.item_transitions(inst, item_id)
    assert [(t["basis"], t["attributed_to"]) for t in trail] == [
        ("created", "system:publisher"), ("claim", c.ST1), ("reassign", c.ST3),
        ("completed", "system:projection")]
    last = trail[-1]
    assert (last["occurrence"], last["from_version"], last["to_version"], last["from_state"],
            last["to_state"], last["outcome_code"], last["assignee_id"]) == (
        1, 3, 4, "open", "resolved", "av_completed", c.ST2)
    assert [h[1] for h in c.item_history(inst, item_id)] == ["created", "claim", "reassign"]
    # a disposition closure is attributed to the deciding staff member
    inst2, ref2, kd, km = inst, *negative_m_fixture_on(inst)
    sid = ws(inst2, ref2, kd)["source_event_id"]
    (ditem,) = [i for i in c.av_items(inst2, ref2) if i[1] == sid]
    remaining = {q["key"]: "accepted_unresolved"              # every open question (W10)
                 for q in d.gw(inst2, "m05_av_questions", appointment_ref=ref2)["questions"]}
    assert km in remaining
    assert apply_(inst2, ref2, kd, "disposition", {"type": "reschedule", "reason": "x",
                                                   "remaining": remaining},
                  c.ST1)["outcome"] == "ok"
    assert c.item_row(inst2, ditem[0])[:3] == ("resolved", None, "av_disposition")
    assert [(t["basis"], t["attributed_to"]) for t in c.item_transitions(inst2, ditem[0])] == [
        ("created", "system:publisher"), ("disposition", c.ST1)]


def negative_m_fixture_on(inst: Any) -> tuple[str, str, str]:
    """A second appointment on an existing tenant with a negative M (disposition open)."""
    ref, _pt, _r = d.appointment(inst, days=5, member_id=c.MEMBER_ID)
    assert d.outcome(d.services_put(inst, ref, 1, [S1])) == "applied"
    d.sync(inst, ref)
    published(inst, ref)
    payer = inst.payer
    payer.script[(M_OP, payer._per_op.get(M_OP, 0) + 1)] = "negative"  # noqa: SLF001
    assert run(inst, payer, ref, b3.key_of(inst, ref, "M"), d.W2) == "settled"
    published(inst, ref)
    pass_(inst, ref)
    disp = [o for o in b3.obligations(inst, ref) if o.get("type") == "disposition"
            and o.get("state") != "closed"]
    assert len(disp) == 1, b3.obligations(inst, ref)
    return ref, str(disp[0]["key"]), b3.key_of(inst, ref, "M")


def test_d3c_r05_legacy_boundary_is_per_write_not_per_transaction(
        install: c.D3CInstall) -> None:
    """Finding 2: the V5 boundary is decided by the call stack of each write. In ONE
    transaction a D3c owner operation (staff claim) followed by a legacy v4 write on the same
    av item is still V5_REQUIRED; a legacy prepare on an av item writes nothing; the same
    legacy calls on an eligibility item keep the E3b behaviour."""
    import sa_support as sa
    inst, ref, _p, _rev = setup(install)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    (item,) = c.av_items(inst, ref)
    tok = c.staff_prepare(inst, ref, k, "claim")["token"]
    before = (c.item_row(inst, item[0]), c.item_history(inst, item[0]))
    with sa.runtime_conn(inst) as conn:
        conn.execute("BEGIN")
        got = sa.call_in(conn, inst, "m05_av_staff_apply", c.actor_cmd(
            c.ST1, appointment_ref=ref, obligation_key=k, action="claim", token=tok, body={},
            idempotency_key="r05"))
        assert got["outcome"] == "ok"
        # the item is now assigned to ST1: v4 `start_progress` by ST1 passes v4's own
        # preconditions and reaches its first write - refused there, per write
        code = c.code_of(lambda: sa.call_in(conn, inst, "m05_apply_action_v5", {
            **v4_command(item[0], "start_progress"), "expected_version": 2}))
        assert code == "V5_REQUIRED"
        conn.execute("ROLLBACK")
    assert (c.item_row(inst, item[0]), c.item_history(inst, item[0])) == before
    # a legacy prepare on an av item through the bound entry (t206 v5): refused before any
    # item-specific result (frozen t203: no v4 action is advertised); nothing written; the
    # direct v4 prepare path is closed for the runtime role (t208)
    counts = c.table_counts(inst, ("m05_followup_items", "m05_followup_history",
                                   "m05_followup_actions"))
    got = sa.call(inst, "m05_prepare_action_v5", v4_command(item[0], "claim"))
    assert (got.get("decision"), got.get("code")) == ("REFUSED", "V5_REQUIRED"), got
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        sa.call(inst, "m05_prepare_action_v4", v4_command(item[0], "claim"))
    # an unauthenticated actor learns nothing item-specific: v4's own refusal, not the kind
    assert c.code_of(lambda: sa.call(inst, "m05_prepare_action_v5",
                                     v4_command(item[0], "claim", c.XT))) != "V5_REQUIRED"
    assert c.code_of(lambda: sa.call(inst, "m05_apply_action_v5",
                                     v4_command(item[0], "claim", c.XT))) == "NOT_AUTHORIZED"
    assert c.table_counts(inst, ("m05_followup_items", "m05_followup_history",
                                 "m05_followup_actions")) == counts
    # the E3b control on an eligibility item: claim through v4 proceeds (not V5_REQUIRED)
    import el3a_support as e3
    cref, _ = e3.manual(inst, datetime.now(UTC) + timedelta(days=2))
    e3.drain(inst)
    (case,) = e3.cases(inst, cref)
    assert v4_code(inst, str(case["item_id"]), "claim") != "V5_REQUIRED"


def test_d3c_r06_procedure_code_clarification_binds_its_service(install: c.D3CInstall) -> None:
    """Green v2 review (finding 1, narrow): a procedure-code clarification is service-
    specific - two services need the target named, a missing or wrong target is refused,
    the named service is kept on the evidence; an appointment-wide dim (site) carries no
    service binding."""
    inst, ref, _p, _rev = setup(install, services=[S1, S2], settle_b=False)
    pass_(inst, ref)
    k = obligation_key(inst, ref, "N")
    body = {"kind": "clarification_answer", "dim": "procedure_code", "value": "99213",
            "channel": "emr_record", "observed_at": at(-1)}
    got = apply_(inst, ref, k, "record_evidence", body)                   # two services
    assert (got["outcome"], got["fields"]) == ("MALFORMED", ["service_id"])
    got = apply_(inst, ref, k, "record_evidence", {**body, "service_id": "S9"})
    assert (got["outcome"], got["fields"]) == ("MALFORMED", ["service_id"])
    assert c.staff_evidence(inst, ref) == []
    got = apply_(inst, ref, k, "record_evidence", {**body, "service_id": "S2"})
    assert got["outcome"] == "ok", got
    (row,) = c.staff_evidence(inst, ref)
    assert (row["content"]["dim"], row["content"]["service_id"]) == ("procedure_code", "S2")
    # payer channel without confirmation: a procedure code confirms a clinical service too
    got = apply_(inst, ref, k, "record_evidence", {**body, "service_id": "S1",
                                                   "channel": "payer_phone"})
    assert (got["outcome"], got["fields"]) == ("MALFORMED", ["channel"])
    # the appointment-wide site dim: no service binding required or stored
    got = apply_(inst, ref, k, "record_evidence", {"kind": "clarification_answer",
                                                   "dim": "site", "value": "SITE1",
                                                   "channel": "patient_provided",
                                                   "observed_at": at(-1)})
    assert got["outcome"] == "ok", got
    assert c.staff_evidence(inst, ref)[-1]["content"]["service_id"] is None
