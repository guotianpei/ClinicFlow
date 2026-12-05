"""D3c-3 red harness PREMISE CONTROLS on the t215 baseline (CONTROL class: pass on a2c74a6).

Codex `codex_d3c3-red-v1r1-source-review.md` asked for baseline controls for the existing
staff/token, packet-key, document-target and authorized-text premises before the red rows are
corrected against them. Each control pins ONE existing contract the D3c-3 rows depend on:

- PR-1 prepare returns {outcome, action, packet, token}; apply takes the TOKEN (the whole
  prepare response is CONFLICT).
- PR-2 the staff packet read is keyed by an OBLIGATION key of a work occurrence; a question
  key raises NOT_OPEN; on an M-only fixture with no staff occurrence there is no packet.
- PR-3 D3c-2 document targets are QUESTION keys; an obligation key is MALFORMED(question_keys).
- PR-4 the authorized packet exposes a recorded contact's `limitations` text in
  `contacts[].limitations` (and nowhere else in the packet); the indicator never carries it.
- PR-5 after a successful disposition, a second prepare on the same obligation raises
  NOT_OPEN (the refusal is an exception, not a dict).
- PR-7 `m05_av_work_state.obligation_type` exists and a direct count of documentation rows is
  0 on an F-MIX fixture (the E01/E02 oracle; `d3c_support.work_state` does not project it);
  `protected_surface_digests` reads every protected surface on the baseline (G02 oracle).
- PR-6 the published assessment's representation of an UNANSWERED M question (the shape I03's
  non-answer assertions use): adequacy `missing`, no accepted lineage, reason `answer_absent`.
- PR-8 the per-call guard `z.gimp` detects strict-surface and case-event violations (v1r4).
- PR-9 on the actual I fixture (`z.seed_protected_surfaces`), a status-specific in-place update
  of existing rows of any one protected surface is caught for each non-answer status (v1r5).
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import d3a_support as d
import d3b3_support as b3
import d3c2_support as x
import d3c3_support as z
import d3c_support as c
import m02_support
import pytest
import test_d3c_slice1_postgres as s1

pytestmark = pytest.mark.postgres


@pytest.fixture
def baseline(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
             m05_reset: Any) -> Iterator[z.BaselineInstall]:
    yield from z.module_install_baseline(request, m02_ids, m05_reset,
                                         f"d3c3-prem:{request.node.name}")


def test_d3c3_pr1_prepare_shape_and_token(baseline: Any) -> None:
    inst, ref, _p, _rev = s1.setup(baseline)
    s1.pass_(inst, ref)
    k_n = s1.obligation_key(inst, ref, "N")
    prep = c.staff_prepare(inst, ref, k_n, "record_evidence")
    assert set(prep) >= {"outcome", "action", "packet", "token"} and prep["outcome"] == "ok"
    body = s1.answer("participating", provider=s1.PROVIDER)
    whole = c.staff_apply(inst, ref, k_n, "record_evidence", prep, body)
    assert whole["outcome"] == "CONFLICT", whole      # the whole response is not a token
    tok = c.staff_prepare(inst, ref, k_n, "record_evidence")["token"]
    got = c.staff_apply(inst, ref, k_n, "record_evidence", tok, body)
    assert got["outcome"] == "ok", got


def test_d3c3_pr2_packet_is_keyed_by_obligation_key(baseline: Any) -> None:
    inst, ref, _p, _rev = s1.setup(baseline, types=("M", "B"), routing=s1.routing_no_benefit,
                                   settle_b=False)
    s1.pass_(inst, ref)
    k_b = s1.obligation_key(inst, ref, "B")
    q_b = b3.key_of(inst, ref, "B", "S1")
    assert k_b != q_b
    pk = c.packet(inst, ref, k_b)
    assert pk["outcome"] == "ok" and "documents" in pk or pk["outcome"] == "ok"
    assert c.code_of(lambda: c.packet(inst, ref, q_b)) == "NOT_OPEN"
    assert c.code_of(lambda: c.packet(inst, ref, b3.key_of(inst, ref, "M"))) == "NOT_OPEN"
    # M-only fixture: no staff occurrence -> no packet for any key
    inst2 = inst
    ref2, _p2, _ = d.appointment(inst2, days=5)
    d.sync(inst2, ref2)
    assert d.outcome(d.reassess(inst2, ref2, s1.at(-5))) == "published"
    assert c.work_state(inst2, ref2) == []
    assert c.code_of(lambda: c.packet(inst2, ref2, b3.key_of(inst2, ref2, "M"))) == "NOT_OPEN"


def test_d3c3_pr3_document_targets_are_question_keys(baseline: Any) -> None:
    inst, ref, _p, _rev = s1.setup(baseline, types=("M", "B"), routing=s1.routing_no_benefit,
                                   settle_b=False)
    s1.pass_(inst, ref)
    k_b = s1.obligation_key(inst, ref, "B")
    q_b = b3.key_of(inst, ref, "B", "S1")
    x.set_adapter(inst, "stub-pattern", "1", enabled=True, position=1)
    bad = x.ingest(inst, x.ingest_body(ref, "X01", source_id="LTR-PR3a", question_keys=[k_b]))
    assert (bad["outcome"], bad.get("fields")) == ("MALFORMED", ["question_keys"]), bad
    good = x.ingest(inst, x.ingest_body(ref, "X01", source_id="LTR-PR3b", question_keys=[q_b]))
    assert d.outcome(good) in ("ok", "created") and good.get("document_id"), good


def test_d3c3_pr4_authorized_contact_text_in_packet_only(baseline: Any) -> None:
    inst, ref, _p, _rev = s1.setup(baseline)
    s1.pass_(inst, ref)
    k_n = s1.obligation_key(inst, ref, "N")
    got = s1.apply_(inst, ref, k_n, "record_evidence",
                    s1.contact("other", limitations="QZX-LIM-PR4"))
    assert got["outcome"] == "ok", got
    s1.pass_(inst, ref)
    pk = c.packet(inst, ref, k_n)
    (contact,) = [ct for ct in pk.get("contacts", []) if ct.get("limitations")]
    assert contact["limitations"] == "QZX-LIM-PR4"
    rest = {k: v for k, v in pk.items() if k != "contacts"}
    assert "QZX-LIM-PR4" not in json.dumps(rest)
    assert "QZX-LIM-PR4" not in json.dumps(c.indicator(inst, ref))
    hits = z.sentinel_hits(inst, "QZX-LIM-PR4", strict=False)
    assert {t for t, n in hits.items() if n} == {"m05_av_staff_text"}, hits


def test_d3c3_pr5_second_prepare_after_disposition_raises_not_open(baseline: Any) -> None:
    inst, ref, k_disp, km = s1.negative_m_fixture(baseline)
    remaining = {k: "accepted_unresolved" for ks in b3.keys_by_type(inst, ref).values()
                 for k in ks}
    assert km in remaining
    bad = s1.apply_(inst, ref, k_disp, "disposition",
                    {"type": "not_a_type", "reason": "x", "remaining": remaining})
    assert bad["outcome"] == "MALFORMED", bad                      # refusal while still open
    good = s1.apply_(inst, ref, k_disp, "disposition",
                     {"type": "proceed_clinic_risk", "reason": "patient will self-attest",
                      "remaining": remaining})
    assert good["outcome"] == "ok", good
    assert c.code_of(lambda: c.staff_prepare(inst, ref, k_disp, "disposition")) == "NOT_OPEN"


def test_d3c3_pr6_unanswered_m_representation(baseline: Any) -> None:
    inst = d.ready(baseline)
    d.set_policy(inst, c.policy_bundle(("M",)))
    assert d.outcome(b3.routing_put(
        inst, [{"capability_key": "membership", "operation_ref": s1.M_OP}],
        permissions=b3.ALL_PERMISSIONS, readiness=b3.readiness_for())) == "applied"
    ref, _p, _rev = d.appointment(inst, days=3)
    d.sync(inst, ref)
    assert d.outcome(d.reassess(inst, ref, s1.at(-5))) == "published"
    result = x.assessment(inst, ref, int(d.current(inst, ref)[0]))
    (m,) = [q for q in x.qmap(result).values() if q["type"] == "M"]
    print("PREMISE PR6 M:", json.dumps({k: m.get(k) for k in (
        "adequacy", "finding", "reason", "accepted", "rejected", "requiredness")}, default=str))
    assert m["adequacy"] == "missing" and not m.get("accepted")
    assert m.get("finding") in (None, "unknown")
    assert z.m_tuple(inst, ref) == z.UNANSWERED_M                  # the I03 oracle (v1r4)


def test_d3c3_pr7_documentation_work_oracle_and_protected_digests(baseline: Any) -> None:
    inst, ref, _p, _rev = s1.setup(baseline, types=("M", "B"), routing=s1.routing_no_benefit,
                                   settle_b=False)
    s1.pass_(inst, ref)
    assert c.work_state(inst, ref)                                  # the B work row exists
    assert z.documentation_work_rows(inst, ref) == 0
    z.ensure_sim_chart(inst)
    before = z.protected_surface_digests(inst)
    assert set(before) == {"sim_chart.entries", "sim_chart.permits", "m05_el_doc_ops",
                           "m05_followup_items", "m05_av_work_state", "m05_av_dispositions",
                           "m05_el_case_events"}
    assert z.protected_surface_digests(inst) == before             # stable across reads
    ev = z.settle_e2(inst, ref, "booking")                          # a real change is seen
    after = z.protected_surface_digests(inst)
    assert after["m05_el_case_events"] != before["m05_el_case_events"]
    assert after["m05_av_work_state"] == before["m05_av_work_state"]
    assert ev["event_id"]


def test_d3c3_pr8_gimp_protection_detects_violations(baseline: Any) -> None:
    """CONTROL (v1r4). The per-call guard `z.gimp` used by every I case detects (a) a strict
    surface change (work state) inside a call, (b) a case-event change on a non-dispatch
    outcome, (c) an in-place change of an EXISTING case event even on a relaxed applied
    insurance dispatch; and (d) passes a call that changes nothing. Fake calls stand in for
    the absent t217 on 215; nothing else of gimp is replaced."""
    inst, ref, _p, _rev = s1.setup(baseline, types=("M", "B"), routing=s1.routing_no_benefit,
                                   settle_b=False)
    s1.pass_(inst, ref)
    z.ensure_sim_chart(inst)
    z.settle_e2(inst, ref, "booking")
    assert c.work_state(inst, ref) and z.case_events(inst, ref)
    env_ev = z.env("eligibility_evidence", z.evidence_fields("EV-P8"), appointment_id="APT-P8",
                   source_id="EV-P8")
    env_ins = z.env("insurance", z.insurance_fields("COV-P8"), appointment_id="APT-P8",
                    source_id="COV-P8")

    def noop(_i: Any, _e: dict[str, Any], **_k: Any) -> dict[str, Any]:
        return {"outcome": "evidence_absent"}

    def touch_work(i: Any, _e: dict[str, Any], **_k: Any) -> dict[str, Any]:
        d.q(i, "UPDATE {s}.m05_av_work_state SET scope = scope ||"
            " jsonb_build_object('probe', 1) WHERE appointment_ref = %s", (ref,))
        return {"outcome": "evidence_absent"}

    def touch_event(outcome: str) -> Any:
        def f(i: Any, _e: dict[str, Any], **_k: Any) -> dict[str, Any]:
            d.q(i, "UPDATE {s}.m05_el_case_events SET created_at = created_at"
                " + interval '1 microsecond' WHERE appointment_ref = %s", (ref,))
            return {"outcome": outcome}
        return f

    assert z.gimp(inst, env_ev, call=noop) == {"outcome": "evidence_absent"}       # (d)
    with pytest.raises(AssertionError):                                             # (a)
        z.gimp(inst, env_ev, call=touch_work)
    with pytest.raises(AssertionError):                                             # (b)
        z.gimp(inst, env_ev, call=touch_event("evidence_absent"))
    with pytest.raises(AssertionError, match="case event changed or removed"):     # (c)
        z.gimp(inst, env_ins, call=touch_event("applied"))


NON_ANSWER_STATUSES = ("absent", "inaccessible", "pending", "failed")


def test_d3c3_pr9_seeded_fixture_status_specific_existing_row_updates(baseline: Any) -> None:
    """CONTROL (v1r5; Codex red v1r4 review, finding 1). On the ACTUAL I fixture
    (`z.seed_protected_surfaces` in an I03-shaped M-only tenant, chart initialized by it), an
    import double that updates EXISTING rows of one protected surface in place (row counts
    unchanged) and ONLY for one non-answer status is caught by `z.gimp` for every (status,
    surface) pair; the double records the rows it touched, so a pass on an empty surface cannot
    hide behind it. The same double called with a different status writes nothing and passes.
    Fake calls stand in for the absent t217 on 215; nothing else of gimp is replaced."""
    inst = d.ready(baseline)
    d.set_policy(inst, c.policy_bundle(("M",)))
    assert d.outcome(b3.routing_put(
        inst, [{"capability_key": "membership", "operation_ref": s1.M_OP}],
        permissions=b3.ALL_PERMISSIONS, readiness=b3.readiness_for())) == "applied"
    seeded = z.seed_protected_surfaces(inst)
    assert set(seeded["counts"]) == set(z.PROTECTED_SURFACES)
    assert all(n > 0 for n in seeded["counts"].values()), seeded["counts"]

    def envelope(status: str) -> dict[str, Any]:
        return z.env("eligibility_evidence",
                     z.evidence_fields(f"EV-P9-{status}", status=status, finding=None),
                     appointment_id="APT-P9", source_id=f"EV-P9-{status}")

    def double(target: str, surface: str, touched: list[int]) -> Any:
        def f(i: Any, e: dict[str, Any], **_k: Any) -> dict[str, Any]:
            status = e["fields"]["result"]["status"]
            if status == target:
                touched.append(z.mutate_existing(i, surface))
            return {"outcome": f"evidence_{status}"}
        return f

    for n, target in enumerate(NON_ANSWER_STATUSES):
        other = NON_ANSWER_STATUSES[(n + 1) % len(NON_ANSWER_STATUSES)]
        for surface in z.PROTECTED_SURFACES:
            touched: list[int] = []
            call = double(target, surface, touched)
            assert z.gimp(inst, envelope(other), call=call) == {
                "outcome": f"evidence_{other}"}, (target, surface)
            assert touched == [], (target, surface)
            try:
                z.gimp(inst, envelope(target), call=call)
            except AssertionError as error:
                assert surface in str(error), (target, surface, str(error)[:300])
            else:
                pytest.fail(f"gimp missed an in-place update of {surface} on {target}"
                            f" (rows touched: {touched})")
            assert touched and touched[0] >= 1, (target, surface, touched)
    assert z.protected_surface_counts(inst) == seeded["counts"]     # in place: counts unchanged
