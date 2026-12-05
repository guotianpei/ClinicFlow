"""Appointment verification D3c-3 — simulated CGM eMDs import, documentation truth, DATA-05,
NFR-02 (RED BY DESIGN on 001c9bb / a2c74a6).

Frozen by Codex 2026-12-05T14:47Z (`codex_d3c3-test-freeze.md`): packet v1 (f77ecf93) + v1r1
(b2627aed) + v1r2 (644c9bca) + baseline witness corrections (339bca61). Synthetic schema target
218. Rows: I01, I01b, I01c, I02–I07 (import), E01–E07, E08a–e, E09–E12 (documentation truth),
S02, S06 (packet-side schema pin and privacy sweep), G01–G05 (controls), W-E5-1..3 (E5 baseline
witnesses on the EXISTING E5 package). Unit rows (S01, S03–S05, G01 Python side, G02 static,
validator / finding map) are in `test_d3c_slice3_units.py`. Interface pins: `d3c3_support.py`.

Expected first cause on a2c74a6: `build_synthetic_registry()` has no `include_d3c3`
(TypeError at installation) for every D3C3Install row; in witness mode (`D3C3_WITNESS=1`,
test-side only) every row reaches its next missing interface (`m05_av_emr_import` unknown to
the gateway; `av_documentation` absent; `haloflow.m05.av_emr` missing). W-E5-1..3 and G03's
baseline half are CONTROLS on the t215 baseline and must pass on a2c74a6.

Conventions: every material action runs under the protected-state guard where the D3c-1
harness provides it; zero payer port calls (receipts unchanged); the E5 op-row digest is
unchanged across every D3c-3 read; an unchanged current assessment revision unless the row
expects a reassessment; `follow_up = 'no'` is asserted only on F-ISO fixtures.
"""

from __future__ import annotations

import asyncio
import json
import threading
import uuid
from collections.abc import Iterator
from typing import Any

import d3a_support as d
import d3b3_support as b3
import d3b_support as b
import d3c2_support as x
import d3c3_support as z
import d3c_support as c
import el1_support as el
import el2_support as e2
import m02_support
import psycopg
import pytest
import sa_support as sa
import test_d3c_slice1_postgres as s1

pytestmark = pytest.mark.postgres

M_OP = b.MEMBERSHIP_OP


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[z.D3C3Install]:
    yield from z.module_install(request, m02_ids, m05_reset, f"d3c3:{request.node.name}")


@pytest.fixture
def install_b(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
              m05_reset: Any) -> Iterator[z.D3C3Install]:
    """A SECOND provisioned D3c-3 tenant (own schema) for the cross-tenant rows."""
    yield from z.module_install(request, m02_ids, m05_reset, f"d3c3-b:{request.node.name}")


@pytest.fixture
def baseline(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
             m05_reset: Any) -> Iterator[z.BaselineInstall]:
    """The t215 baseline (D3c-2 registry): W-E5 witnesses, G03's baseline half, G05's upgrade."""
    yield from z.module_install_baseline(request, m02_ids, m05_reset,
                                         f"d3c3-base:{request.node.name}")


# --- fixtures -------------------------------------------------------------------------------------


def routing_m_only(inst: Any) -> dict[str, Any]:
    return b3.routing_put(inst, [{"capability_key": "membership", "operation_ref": M_OP}],
                          permissions=b3.ALL_PERMISSIONS, readiness=b3.readiness_for())


def arrange(install: Any, *, types: tuple[str, ...] = ("M", "B"), routing: Any = None,
            services: list[dict[str, Any]] | None = None, days: float = 3,
            policy: dict[str, Any] | None = None, **cov: Any) -> tuple[Any, str, str]:
    """The D3c-1 `setup` shape WITHOUT the AV M attempt (`run_m=False`, PC-3): ready E2, policy,
    routing, staff, one appointment (S1, MEM-0001), synced and published. M's only lineage, when
    one exists, is the E2 settlement (`z.settle_e2`). Returns (inst, ref, patient)."""
    inst = d.ready(install)
    d.set_policy(inst, policy or c.policy_bundle(types))
    assert d.outcome((routing or s1.routing_no_benefit)(inst)) == "applied"
    c.seed_staff(inst)
    cov.setdefault("member_id", c.MEMBER_ID)
    ref, patient, _rev = d.appointment(inst, days=days, **cov)
    c.seed_protected(inst, patient)
    assert d.outcome(d.services_put(inst, ref, 1, services or [s1.S1_CODED])) == "applied"
    d.sync(inst, ref)
    assert d.outcome(d.reassess(inst, ref, s1.at(-5))) == "published"
    inst.payer = b3.SimPayer3()  # type: ignore[attr-defined]
    return inst, ref, patient


#: GREEN HARNESS CORRECTION (proposed, D3c-3 green v1) FISO_REASSESS: E2's settlement appends
#: the M evidence and marks the assessment stale; nothing reassesses (`av_runner.reassess_one`
#: is only the publisher), so the stored assessment keeps M's open SYSTEM obligation (CHECK_M)
#: and the aligned v1r2 rule ("undetermined iff open system obligations") yields
#: 'undetermined'. The F-ISO rows that assert follow_up 'no' therefore run the normal runner
#: pass after `settle_e2` (E08d already does), so 'no' is attributable to documentation alone.
def f_iso(install: Any) -> tuple[Any, str, str]:
    """F-ISO: M only — no other staff work can exist (follow_up 'no' is meaningful)."""
    return arrange(install, types=("M",), routing=routing_m_only)


def f_mix(install: Any) -> tuple[Any, str, str]:
    """F-MIX: M + B with no automatic route for B (one open av_verification item after the
    first publisher pass)."""
    inst, ref, patient = arrange(install, types=("M", "B"), routing=s1.routing_no_benefit)
    s1.pass_(inst, ref)
    return inst, ref, patient


def arrange_imported(install: Any, aid: str, *, types: tuple[str, ...] = ("M", "B"),
                     routing: Any = None, policy: dict[str, Any] | None = None,
                     insurance: dict[str, Any] | None = None, days: float = 3,
                     trace_id: str = "trace-at71", protect: bool = False
                     ) -> tuple[Any, str, str]:
    """The appointment under test is CREATED through the importer (A2 creation path, then the
    insurance lookup path), so every later import, assertion and out-of-band E1 update uses
    the importer-bound `appointment_ref` (Codex red review). AV state is then set up on it
    (services, sync, publish, first publisher pass). `protect` (the I cases, v1r5) first seeds
    the G02 protected rows on a separate appointment (`z.seed_protected_surfaces`), before any
    import. Red until t217 exists."""
    inst = d.ready(install)
    d.set_policy(inst, policy or c.policy_bundle(types))
    assert d.outcome((routing or s1.routing_no_benefit)(inst)) == "applied"
    c.seed_staff(inst)
    if protect:
        inst.protected = z.seed_protected_surfaces(inst)  # type: ignore[attr-defined]
    inst.import_responses = {}  # type: ignore[attr-defined]
    ref, patient = z.import_appointment(inst, aid, days=days, insurance=insurance,
                                        trace_id=trace_id,
                                        responses=inst.import_responses)  # type: ignore[attr-defined]
    z.av_setup_on(inst, ref, services=[s1.S1_CODED])
    s1.pass_(inst, ref)
    inst.payer = b3.SimPayer3()  # type: ignore[attr-defined]
    return inst, ref, patient


def published(inst: Any, ref: str) -> None:
    s1.published(inst, ref)
    s1.pass_(inst, ref)


def to_needs_check(inst: Any, ref: str, event_id: str) -> str:
    """E02's path: refused appends until `needs_check` (attempts exhausted) with ONE E5 item;
    every pass arms `fail_next(1)` on its fresh chart, so the pass that only enqueues is
    harmless. Returns item_id."""
    for _ in range(6):
        z.doc_pass(inst, chart_setup=lambda ch: ch.fail_next(1))
        ops = [o for o in z.doc_ops(inst, ref) if o["event_id"] == event_id]
        if ops and ops[0]["state"] == "needs_check":
            break
        if ops:
            z.age_op(inst, event_id)
    op = next(o for o in z.doc_ops(inst, ref) if o["event_id"] == event_id)
    assert (op["state"], op["last_failure"]) == ("needs_check", "attempts_exhausted"), op
    assert op["item_id"], op
    return str(op["item_id"])


def to_confirmed(inst: Any, ref: str, event_id: str) -> None:
    z.doc_pass(inst)
    z.doc_pass(inst)
    op = next(o for o in z.doc_ops(inst, ref) if o["event_id"] == event_id)
    assert op["state"] == "appended", op


def doc_row(inst: Any, ref: str, event_id: str) -> dict[str, Any]:
    rows = [r for r in z.doc(inst, ref) if r["event_id"] == event_id]
    assert len(rows) == 1, (event_id, z.doc(inst, ref))
    return rows[0]


def ind_keys(ind: dict[str, Any]) -> dict[str, Any]:
    return {k: ind.get(k) for k in ("follow_up", "next_action", "requires_staff", "waiting",
                                    "awaiting_automation", "documentation")}


def no_follow_up_change_guard(inst: Any, ref: str) -> str:
    return z.doc_ops_digest(inst, ref)


def _jsonschema() -> Any:
    """A TEST dependency the green adds to the dev extra and locks (DATA-05); missing = a named
    failure, never a skip."""
    import importlib

    try:
        return importlib.import_module("jsonschema")
    except ModuleNotFoundError:
        pytest.fail("jsonschema (test dependency, DATA-05) is not installed")


# ==================================================================================================
# W-E5 — baseline witnesses on the existing E5 package (CONTROLS, t215)
# ==================================================================================================


def test_d3c3_w_e5_1_e2_settlement_is_documented_on_the_baseline(baseline: Any) -> None:
    """CONTROL. The E5 package over the t215 install: one E2 settlement -> enqueue -> append."""
    inst, ref, _p = arrange(baseline, types=("M",), routing=routing_m_only)
    ev = z.settle_e2(inst, ref, "booking")
    assert z.doc_pass(inst)["enqueued"] == 1
    counts = z.doc_pass(inst)
    assert counts["appended"] == 1, counts
    assert [e["event_id"] for e in z.chart_entries(inst, ref)] == [ev["event_id"]]


def test_d3c3_w_e5_2_three_refusals_reach_needs_check_with_one_item(baseline: Any) -> None:
    """CONTROL."""
    inst, ref, _p = arrange(baseline, types=("M",), routing=routing_m_only)
    ev = z.settle_e2(inst, ref, "booking")
    item = to_needs_check(inst, ref, ev["event_id"])
    assert [i["item_id"] for i in z.doc_items(inst, ref)] == [item]
    assert z.chart_entries(inst, ref) == []


def test_d3c3_w_e5_3_manual_with_empty_chart_is_manual_documentation(baseline: Any) -> None:
    """CONTROL."""
    inst, ref, _p = arrange(baseline, types=("M",), routing=routing_m_only)
    ev = z.settle_e2(inst, ref, "booking")
    item = to_needs_check(inst, ref, ev["event_id"])
    version = int(next(i["version"] for i in z.doc_items(inst, ref) if i["item_id"] == item))
    assert z.doc_manual(inst, item, version) == "manual_documentation"
    op = next(o for o in z.doc_ops(inst, ref) if o["event_id"] == ev["event_id"])
    assert op["state"] == "manual_done"


# ==================================================================================================
# I — import ledger and dispatch
# ==================================================================================================


def test_d3c3_i01_exact_first_import(install: Any) -> None:
    """B. Clean witness (the appointment under test is clean; a SEPARATE protected appointment
    carries the G02 rows, v1r5): appointment -> pending v1 (never omitted);
    insurance -> v2 present; orders compose (sibling preserved, correction); appointment v2 with
    coverage omitted preserves v2 and moves start_at; evidence -> one emr: row -> M active.
    No D3c-3 table holds member_id / patient_name / patient_dob / patient_first_name."""
    inst = d.ready(install)
    d.set_policy(inst, c.policy_bundle(("M", "B")))
    assert d.outcome(s1.routing_no_benefit(inst)) == "applied"
    c.seed_staff(inst)
    z.seed_protected_surfaces(inst)          # v1r5: separate protected appointment, chart init
    aid, patient = "APT-9", sa.new_id()
    start = z.now_z(4 * 86400)
    before_digest = z.doc_ops_digest(inst, "00000000-0000-0000-0000-000000000000")
    # (a)
    got = z.gimp(inst, z.env("appointment", z.appointment_fields(aid, patient, start),
                            appointment_id=aid, source_id=aid))
    assert got["outcome"] == "applied", got
    assert got["detail"]["gateway"] == "applied" and got["detail"]["dispatch"] == "appointment_put"
    ref = z.appointment_ref_for(inst, aid)
    assert z.el_appointment(inst, ref) is not None
    assert (z.el_appointment(inst, ref)["coverage_state"],
            z.el_appointment(inst, ref)["coverage_version"]) == ("pending", 1)
    assert [(r["coverage_version"], r["state"]) for r in z.el_coverage(inst, ref)] == [
        (1, "pending")]
    # (b)
    got = z.gimp(inst, z.env("insurance", z.insurance_fields("COV-9", member_id="M000009"),
                            appointment_id=aid, source_id="COV-9"))
    assert got["outcome"] == "applied" and got["detail"]["dispatch"] == "el_intake_put", got
    assert (z.el_appointment(inst, ref)["coverage_state"],
            z.el_appointment(inst, ref)["coverage_version"]) == ("present", 2)
    assert z.intake(inst, aid)["coverage_version"] == 2
    assert z.intake(inst, aid)["coverage_id"] == "COV-9"
    # (b') identical block again -> unchanged, still v2
    got = z.gimp(inst, z.env("insurance", z.insurance_fields("COV-9", member_id="M000009"),
                            appointment_id=aid, source_id="COV-9", version=2))
    assert got["outcome"] == "applied" and got["detail"]["gateway"] == "unchanged", got
    assert z.el_appointment(inst, ref)["coverage_version"] == 2
    # (c)(d)(e) orders
    # GREEN HARNESS CORRECTION (proposed, D3c-3 green v1): the orders carry the category of the
    # fixture policy's only template (`consult`, `av_units.DEFAULT_POLICY`); with the support
    # default `office_visit` no template matches (`av_units.py` question expansion), D1 yields
    # only the `policy` question and (g) can never see an M question.
    cat = "consult"
    assert z.gimp(inst, z.env("order", z.order_fields("ORD-1", category=cat), appointment_id=aid,
                             source_id="ORD-1"))["outcome"] == "applied"
    iv, svc = z.services(inst, ref)
    assert iv == 1 and [s["service_id"] for s in svc] == ["S1"]
    assert z.gimp(inst, z.env("order", z.order_fields("ORD-2", service_id="S2",
                                                     procedure_code="71046", category=cat),
                             appointment_id=aid, source_id="ORD-2"))["outcome"] == "applied"
    iv, svc = z.services(inst, ref)
    assert iv == 2 and sorted(s["service_id"] for s in svc) == ["S1", "S2"]
    got = z.gimp(inst, z.env("order", z.order_fields("ORD-1", procedure_code="99214",
                                                    category=cat),
                            appointment_id=aid, source_id="ORD-1", version=2))
    assert got["outcome"] == "applied", got
    iv, svc = z.services(inst, ref)
    assert iv == 3 and {s["service_id"]: s for s in svc}["S1"]["codes"][0]["code"] == "99214"
    assert len(svc) == 2
    # (f) appointment v2: coverage omitted, start moved, coverage preserved at v2
    start2 = z.now_z(4 * 86400 + 7200)
    got = z.gimp(inst, z.env("appointment", z.appointment_fields(aid, patient, start2),
                            appointment_id=aid, source_id=aid, version=2))
    assert got["outcome"] == "applied" and got["detail"].get("coverage_sent") is False, got
    row = z.el_appointment(inst, ref)
    assert (row["coverage_state"], row["coverage_version"]) == ("present", 2)
    assert d.q(inst, "SELECT start_at = %s::timestamptz FROM {s}.m05_el_appointments WHERE"
               " appointment_ref = %s", (start2, ref)) == [(True,)]
    # (g) evidence
    assert not z.stale(inst, ref)
    got = z.gimp(inst, z.env("eligibility_evidence",
                            z.evidence_fields("EV-1", coverage_id="COV-9",
                                              source_note="QZX-SENTINEL-I01"),
                            appointment_id=aid, source_id="EV-1"))
    assert got["outcome"] == "applied", got
    ev = z.emr_evidence(inst, ref)
    assert len(ev) == 1
    assert ev[0]["lineage_key"] == f"emr:{inst.tenant[0]}:eligibility_evidence:EV-1"
    content = ev[0]["content"]
    assert content["value"] == {"kind": "active"} and content["source_class"] == "emr"
    assert content["environment"] == "simulated" and content["reason"] == "emr_record"
    assert content["origin"]["connector"] == z.CONNECTOR and "source_note" not in content
    assert z.stale(inst, ref)
    c.runner_pass(inst, ref)
    (m,) = [q for q in x.qmap(x.assessment(inst, ref, int(d.current(inst, ref)[0]))).values()
            if q["type"] == "M"]
    assert m["finding"] == "active"
    # privacy: no D3c-3 table holds the E1-only values
    for needle in ("M000009", "Synthetic Patient", "1970-01-01", "QZX-SENTINEL-I01"):
        hits = z.sentinel_hits(inst, needle)
        assert all(hits[t] == 0 for t in hits if t.startswith("m05_av_emr")), (needle, hits)
    assert z.sentinel_hits(inst, "QZX-SENTINEL-I01") == {
        k: 0 for k in z.sentinel_hits(inst, "QZX-SENTINEL-I01")}
    # E5 idle throughout
    assert z.chart_entries(inst, ref) == [] and z.doc_ops(inst, ref) == []
    del before_digest


def test_d3c3_i01b_early_arrival_dependency_missing_and_held_orders(install: Any) -> None:
    """B. insurance first -> DEPENDENCY_MISSING (transient, no payload); order first -> held
    (staged, ledger row before any E1 row); appointment -> applied + release; the identical
    insurance request resubmitted -> applied (attempt_count 2, terminal)."""
    inst = d.ready(install)
    d.set_policy(inst, c.policy_bundle(("M", "B")))
    assert d.outcome(s1.routing_no_benefit(inst)) == "applied"
    z.seed_protected_surfaces(inst)          # v1r5: separate protected appointment, chart init
    aid, patient = "APT-8", sa.new_id()
    ins = z.env("insurance", z.insurance_fields("COV-8", member_id="QZX-MEM-I01B"),
                appointment_id=aid, source_id="COV-8")
    got = z.gimp(inst, ins)
    assert got["outcome"] == "DEPENDENCY_MISSING" and got["detail"] == {
        "dependency": "appointment"}, got
    (att,) = z.attempts(inst, z.request_digest(ins))
    assert (att["outcome"], att["terminal"], att["attempt_count"]) == (
        "DEPENDENCY_MISSING", False, 1)
    assert z.ledger(inst, "insurance", "COV-8") == []
    assert z.identity(inst, "insurance", "COV-8") == []          # unprocessed: not reserved
    assert all(v == 0 for v in z.sentinel_hits(inst, "QZX-MEM-I01B").values())
    got = z.gimp(inst, z.env("order", z.order_fields("ORD-8"), appointment_id=aid,
                            source_id="ORD-8"))
    assert got["outcome"] == "held", got
    (led,) = z.ledger(inst, "order", "ORD-8")
    assert led["appointment_ref"] is None and led["import_id"]
    assert [o["order_id"] for o in z.staged_orders(inst, aid)] == ["ORD-8"]
    assert z.intake(inst, aid) is None or z.intake(inst, aid)["appointment_ref"] is None
    got = z.gimp(inst, z.env("appointment", z.appointment_fields(aid, patient, z.now_z(3 * 86400)),
                            appointment_id=aid, source_id=aid))
    assert got["outcome"] == "applied" and got["detail"]["released"] == [led["import_id"]], got
    ref = z.appointment_ref_for(inst, aid)
    iv, svc = z.services(inst, ref)
    assert iv == 1 and [s["service_id"] for s in svc] == ["S1"]
    (led2,) = z.ledger(inst, "order", "ORD-8")
    assert led2["appointment_ref"] == ref
    got = z.gimp(inst, ins)                                       # same request digest
    assert got["outcome"] == "applied", got
    (att,) = z.attempts(inst, z.request_digest(ins))
    assert (att["outcome"], att["terminal"], att["attempt_count"]) == ("applied", True, 2)
    assert (z.el_appointment(inst, ref)["coverage_state"],
            z.el_appointment(inst, ref)["coverage_version"]) == ("present", 2)


def test_d3c3_i01c_concurrency_and_cross_appointment_binding(install: Any) -> None:
    """B. Identical concurrent requests apply once; different concurrent orders both apply;
    an identity reused at another appointment -> IDENTITY_REBOUND; concurrent FIRST claims of
    one identity at two appointments (versions 1 and 2) serialize to one binding; independent
    appointments do not block each other."""
    inst = d.ready(install)
    d.set_policy(inst, c.policy_bundle(("M", "B")))
    assert d.outcome(s1.routing_no_benefit(inst)) == "applied"
    z.seed_protected_surfaces(inst)          # v1r5: separate protected appointment, chart init
    refs: dict[str, str] = {}
    for aid in ("APT-1", "APT-2", "APT-7"):
        assert z.gimp(inst, z.env("appointment", z.appointment_fields(aid, sa.new_id(),
                                                                     z.now_z(3 * 86400)),
                                 appointment_id=aid, source_id=aid))["outcome"] == "applied"
        refs[aid] = z.appointment_ref_for(inst, aid)

    def run_pair(a: dict[str, Any], b_: dict[str, Any]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = [{}, {}]

        def go(i: int, e: dict[str, Any]) -> None:
            try:
                out[i] = z.imp(inst, e)
            except psycopg.Error as err:
                out[i] = {"outcome": str(getattr(err, "diag", err).message_primary
                                         if hasattr(err, "diag") else err).split(":")[0]}
        before = z.protected_surface_digests(inst)                  # G02 protection (v1r4)
        ts = [threading.Thread(target=go, args=(0, a)), threading.Thread(target=go, args=(1, b_))]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        assert z.protected_surface_digests(inst) == before, out    # orders only: all strict
        return out
    # (i) identical
    e = z.env("order", z.order_fields("ORD-3"), appointment_id="APT-1", source_id="ORD-3")
    outs = run_pair(e, e)
    assert sorted(o["outcome"] for o in outs) == ["applied", "replayed"], outs
    assert len({o.get("import_id") for o in outs}) == 1
    assert z.services(inst, refs["APT-1"])[0] == 1
    # (ii) different
    outs = run_pair(z.env("order", z.order_fields("ORD-4", service_id="S4"),
                          appointment_id="APT-1", source_id="ORD-4"),
                    z.env("order", z.order_fields("ORD-5", service_id="S5"),
                          appointment_id="APT-1", source_id="ORD-5"))
    assert [o["outcome"] for o in outs] == ["applied", "applied"], outs
    iv, svc = z.services(inst, refs["APT-1"])
    assert iv == 3 and sorted(s["service_id"] for s in svc) == ["S1", "S4", "S5"]
    # (iii) rebound
    got = z.gimp(inst, z.env("order", z.order_fields("ORD-4"), appointment_id="APT-7",
                            source_id="ORD-4", version=2))
    assert got["outcome"] == "IDENTITY_REBOUND" and got.get("detail", {}) == {}, got
    assert z.services(inst, refs["APT-7"])[0] is None
    # (iv) independent appointments concurrently
    outs = run_pair(z.env("order", z.order_fields("ORD-7"), appointment_id="APT-7",
                          source_id="ORD-7"),
                    z.env("order", z.order_fields("ORD-6"), appointment_id="APT-1",
                          source_id="ORD-6"))
    assert [o["outcome"] for o in outs] == ["applied", "applied"]
    assert z.services(inst, refs["APT-7"])[0] == 1 and z.services(inst, refs["APT-1"])[0] == 4
    # (v) concurrent first claims of ONE new identity at two appointments, versions 1 and 2
    outs = run_pair(z.env("order", z.order_fields("ORD-9"), appointment_id="APT-1",
                          source_id="ORD-9", version=1),
                    z.env("order", z.order_fields("ORD-9"), appointment_id="APT-2",
                          source_id="ORD-9", version=2))
    assert sorted(o["outcome"] for o in outs) == ["IDENTITY_REBOUND", "applied"], outs
    (idrow,) = z.identity(inst, "order", "ORD-9")
    assert idrow["appointment_id"] in ("APT-1", "APT-2")
    assert len(z.ledger(inst, "order", "ORD-9")) == 1


def test_d3c3_i02_refusals_are_fixed_shape_and_do_not_poison(install: Any) -> None:
    """B/A. UNDECLARED_FIELD with a constant pointer (sensitive key names never echoed);
    MALFORMED pointers only from the declared set; DECLARATION_VERSION; a trace_id outside its
    pattern; an entity id disagreeing with the envelope; refusals reserve no identity; then the
    same (insurance, COV-2, 1) corrected applies."""
    inst, ref, p = arrange_imported(install, "APT-I02", protect=True)
    aid = "APT-I02"
    base = z.insurance_fields("COV-2", member_id="M000222")
    cases = [
        ({**base, "group_number": "QZX-S-I02"}, "UNDECLARED_FIELD",
         {"path": z.UNDECLARED_PATH, "count": 1}),
        ({**base, "qzx_patient_name_s06": "QZX-VAL-S06"}, "UNDECLARED_FIELD",
         {"path": z.UNDECLARED_PATH, "count": 1}),
        ({**base, "QZX KEY ☠ I02": "x"}, "UNDECLARED_FIELD",
         {"path": z.UNDECLARED_PATH, "count": 1}),
        ({**base, "a_unknown": 1, "b_unknown": 2}, "UNDECLARED_FIELD",
         {"path": z.UNDECLARED_PATH, "count": 2}),
        ({k: v for k, v in base.items() if k != "payer_id"}, "MALFORMED",
         {"path": "/fields/payer_id"}),
    ]
    for fields, code, detail in cases:
        got = z.gimp(inst, z.env("insurance", fields, appointment_id=aid, source_id="COV-2"))
        assert (got["outcome"], got.get("detail")) == (code, detail), (fields, got)
    got = z.gimp(inst, z.env("insurance", base, appointment_id=aid, source_id="COV-2",
                            declaration_version=2))
    assert (got["outcome"], got["detail"]) == ("DECLARATION_VERSION", {"installed": 1}), got
    got = z.gimp(inst, z.env("insurance", base, appointment_id=aid, source_id="COV-2",
                            trace_id="QZX S I02"))
    assert (got["outcome"], got["detail"]) == ("MALFORMED", {"path": "/trace_id"}), got
    got = z.gimp(inst, z.env("appointment", z.appointment_fields("OTHER", p, z.now_z(86400)),
                            appointment_id=aid, source_id=aid, version=3))
    assert (got["outcome"], got["detail"]) == ("MALFORMED", {"path": "/fields/appointment_id"})
    for needle in ("QZX-S-I02", "qzx_patient_name_s06", "QZX-VAL-S06", "QZX KEY", "group_number",
                   "a_unknown", "M000222"):
        assert all(v == 0 for v in z.sentinel_hits(inst, needle).values()), needle
    assert z.ledger(inst, "insurance", "COV-2") == []
    assert z.identity(inst, "insurance", "COV-2") == []           # refusals reserve nothing
    assert all(a["terminal"] for a in z.attempts(inst))
    got = z.gimp(inst, z.env("insurance", base, appointment_id=aid, source_id="COV-2"))
    assert got["outcome"] == "applied", got                      # refusal did not poison v1
    assert z.el_appointment(inst, ref)["coverage_version"] == 3


def test_d3c3_i03_typed_evidence_conditions(install: Any) -> None:
    """B. absent / inaccessible / pending / failed -> four ledger outcomes; PER STATUS (Codex
    red v1r3 review, finding 1): zero evidence rows, no stale mark and the revision captured
    immediately before the import unchanged after it; then a deliberate reassessment leaves M
    at the PR-6 unanswered tuple ('missing', 'unknown', 'answer_absent', []). Every import runs
    under the G02 full-row protection. available without finding / pending with finding ->
    MALFORMED at the typed location."""
    inst, ref, _p = arrange_imported(install, "APT-I03", types=("M",), routing=routing_m_only,
                                     protect=True)
    aid = "APT-I03"
    for n, status in enumerate(("absent", "inaccessible", "pending", "failed"), start=1):
        rev_before = d.current(inst, ref)
        stale_before = z.stale(inst, ref)
        assert not stale_before, status
        got = z.gimp(inst, z.env("eligibility_evidence",
                                 z.evidence_fields(f"EV-{n}",
                                                   coverage_id=f"COV-{aid}", status=status,
                                                   finding=None),
                                 appointment_id=aid, source_id=f"EV-{n}"))
        assert got["outcome"] == f"evidence_{status}", got
        assert z.emr_evidence(inst, ref) == [], status
        assert not z.stale(inst, ref), status
        assert d.current(inst, ref) == rev_before, status
        c.runner_pass(inst, ref)                                   # deliberate reassessment
        assert z.m_tuple(inst, ref) == z.UNANSWERED_M, (status, z.m_tuple(inst, ref))
        assert not z.stale(inst, ref), status
    got = z.gimp(inst, z.env("eligibility_evidence",
                             z.evidence_fields("EV-5", coverage_id=f"COV-{aid}", finding=None),
                             appointment_id=aid, source_id="EV-5"))
    assert (got["outcome"], got["detail"]) == ("MALFORMED", {"path": "/fields/result/finding"})
    got = z.gimp(inst, z.env("eligibility_evidence",
                             z.evidence_fields("EV-6", coverage_id=f"COV-{aid}", status="pending",
                                               finding="active"),
                             appointment_id=aid, source_id="EV-6"))
    assert (got["outcome"], got["detail"]) == ("MALFORMED", {"path": "/fields/result/finding"})
    assert z.emr_evidence(inst, ref) == []
    assert z.m_tuple(inst, ref) == z.UNANSWERED_M
    ind = z.indicator(inst, ref)
    assert ind["documentation"] == [] and ind["requires_staff"] == []


def test_d3c3_i04_replay_versus_older_versus_material(install: Any) -> None:
    """B. exact replay -> replayed; v2 -> applied with supersedes; same v1 MATERIAL under a new
    request digest -> replayed (no ledger write); never-seen EV-9 v1 after its v2 ->
    superseded_on_arrival; watermark = 2."""
    inst, ref, _p = arrange_imported(install, "APT-I04", types=("M",), routing=routing_m_only,
                                     protect=True)
    aid = "APT-I04"
    v1 = z.env("eligibility_evidence", z.evidence_fields("EV-1", coverage_id=f"COV-{aid}"),
               appointment_id=aid, source_id="EV-1", observed_at=z.now_z(-100))
    assert z.gimp(inst, v1)["outcome"] == "applied"
    got = z.gimp(inst, v1)
    assert got["outcome"] == "replayed", got
    v2 = z.env("eligibility_evidence", z.evidence_fields("EV-1", finding="inactive",
                                                         coverage_id=f"COV-{aid}"),
               appointment_id=aid, source_id="EV-1", version=2, observed_at=z.now_z(-50))
    assert z.gimp(inst, v2)["outcome"] == "applied"
    rows = z.emr_evidence(inst, ref)
    assert [r["source_version"] for r in rows] == [1, 2] and rows[1]["supersedes"] == rows[0]["seq"]
    v1_again = {**v1, "trace_id": "trace-other"}                 # new request digest
    assert z.request_digest(v1_again) != z.request_digest(v1)
    got = z.gimp(inst, v1_again)
    assert got["outcome"] == "replayed", got
    assert len(z.emr_evidence(inst, ref)) == 2
    v9b = z.env("eligibility_evidence", z.evidence_fields("EV-9", coverage_id=f"COV-{aid}"),
                appointment_id=aid, source_id="EV-9", version=2)
    assert z.gimp(inst, v9b)["outcome"] == "applied"
    got = z.gimp(inst, z.env("eligibility_evidence", z.evidence_fields("EV-9", finding="inactive",
                                                                      coverage_id=f"COV-{aid}"),
                            appointment_id=aid, source_id="EV-9", version=1))
    assert got["outcome"] == "superseded_on_arrival", got
    assert len(z.emr_evidence(inst, ref)) == 3
    assert max(r["source_version"] for r in z.ledger(inst, "eligibility_evidence", "EV-1")) == 2
    c.runner_pass(inst, ref)


def test_d3c3_i05_version_conflict(install: Any) -> None:
    """B. Same identity and version, different material -> VERSION_CONFLICT + alert; rows
    byte-identical."""
    inst, ref, _p = arrange_imported(install, "APT-I05", types=("M",), routing=routing_m_only,
                                     protect=True)
    aid = "APT-I05"
    assert z.gimp(inst, z.env("eligibility_evidence", z.evidence_fields("EV-1",
                                                                       coverage_id=f"COV-{aid}"),
                             appointment_id=aid, source_id="EV-1"))["outcome"] == "applied"
    before = (z.ledger(inst), z.emr_evidence(inst, ref))
    got = z.gimp(inst, z.env("eligibility_evidence", z.evidence_fields("EV-1", finding="inactive",
                                                                      coverage_id=f"COV-{aid}"),
                            appointment_id=aid, source_id="EV-1"))
    assert (got["outcome"], got.get("detail", {})) == ("VERSION_CONFLICT", {}), got
    assert z.alerts(inst, ref, "emr_version_conflict") == 1
    assert (z.ledger(inst), z.emr_evidence(inst, ref)) == before


def test_d3c3_i06_ownership_binding_and_uniform_refusals(install: Any, install_b: Any) -> None:
    """B/A. (a) foreign tenant's imported appointment id -> DEPENDENCY_MISSING identical to (e)
    nonexistent; (b) same tenant, identity reused at another imported appointment ->
    IDENTITY_REBOUND; (c) coverage_id mismatch -> COVERAGE_UNKNOWN; (d) replay of (a) -> same,
    reserves nothing; (f) coverage replaced out of band on the importer-bound ref ->
    COVERAGE_UNKNOWN{coverage_replaced}, re-import rebinds; (g) insurance lookup for the
    foreign id -> DEPENDENCY_MISSING byte-identical to nonexistent; no effects in A."""
    inst, ref, p = arrange_imported(install, "APT-I06", types=("M",), routing=routing_m_only,
                                    protect=True)
    aid = "APT-I06"
    inst_b = d.ready(install_b)
    d.set_policy(inst_b, c.policy_bundle(("M",)))
    assert d.outcome(routing_m_only(inst_b)) == "applied"
    z.seed_protected_surfaces(inst_b)        # v1r5: B's protected rows exist (watched/target)
    assert all(n > 0 for n in z.protected_surface_counts(inst).values())
    ref_b, _pb = z.import_appointment(inst_b, "APT-B1")            # B's own appointment
    ev1 = z.env("eligibility_evidence", z.evidence_fields("EV-1", coverage_id=f"COV-{aid}"),
                appointment_id=aid, source_id="EV-1")
    assert z.gimp(inst, ev1)["outcome"] == "applied"
    snap_a = (z.ledger(inst), z.attempts(inst), z.identity(inst, "eligibility_evidence", "EV-2"))
    # (a) from tenant B: A's external id is unknown to B; (e) nonexistent under B
    foreign = z.env("eligibility_evidence", z.evidence_fields("EV-2", coverage_id=f"COV-{aid}"),
                    appointment_id=aid, source_id="EV-2")
    nonexist = z.env("eligibility_evidence", z.evidence_fields("EV-2", coverage_id=f"COV-{aid}"),
                     appointment_id="APT-NOPE", source_id="EV-2")
    got_a, got_e = z.gimp(inst_b, foreign, watch=(inst,)), z.gimp(inst_b, nonexist, watch=(inst,))
    assert got_a == got_e and got_a["outcome"] == "DEPENDENCY_MISSING", (got_a, got_e)
    assert aid not in json.dumps(got_a) and ref not in json.dumps(got_a)
    # (g) insurance lookup, same comparison
    got_g = z.gimp(inst_b, z.env("insurance", z.insurance_fields("COV-9"), appointment_id=aid,
                                source_id="COV-9"), watch=(inst,))
    got_g2 = z.gimp(inst_b, z.env("insurance", z.insurance_fields("COV-9"),
                                 appointment_id="APT-NOPE", source_id="COV-9"), watch=(inst,))
    assert got_g == got_g2 and got_g["outcome"] == "DEPENDENCY_MISSING"
    # (d) replay of (a): same, and B reserved nothing; A untouched
    assert z.gimp(inst_b, foreign, watch=(inst,)) == got_a
    assert z.identity(inst_b, "eligibility_evidence", "EV-2") == []
    assert (z.ledger(inst), z.attempts(inst), z.identity(inst, "eligibility_evidence", "EV-2")) \
        == snap_a
    assert z.el_appointment(inst_b, ref_b)["coverage_version"] == 2   # B's own rows unchanged
    # (b) same tenant, identity reused at another imported appointment
    z.import_appointment(inst, "APT-I06b")
    got = z.gimp(inst, z.env("eligibility_evidence", z.evidence_fields("EV-1",
                                                                      coverage_id=f"COV-{aid}"),
                            appointment_id="APT-I06b", source_id="EV-1", version=2))
    assert got["outcome"] == "IDENTITY_REBOUND", got
    # (c) coverage mismatch
    got = z.gimp(inst, z.env("eligibility_evidence",
                            z.evidence_fields("EV-3", coverage_id="COV-OTHER"),
                            appointment_id=aid, source_id="EV-3"))
    assert (got["outcome"], got["detail"]) == ("COVERAGE_UNKNOWN", {"reason": "coverage_id"})
    # (f) coverage replaced out of band on the importer-bound appointment
    start = d.q(inst, "SELECT start_at FROM {s}.m05_el_appointments WHERE appointment_ref = %s",
                (ref,))[0][0]
    el.put(inst, ref, p, start, coverage=el.present(member_id="M000555"))
    assert z.el_appointment(inst, ref)["coverage_version"] == 3
    got = z.gimp(inst, z.env("eligibility_evidence", z.evidence_fields("EV-4",
                                                                      coverage_id=f"COV-{aid}"),
                            appointment_id=aid, source_id="EV-4"))
    assert (got["outcome"], got["detail"]) == ("COVERAGE_UNKNOWN",
                                               {"reason": "coverage_replaced"}), got
    got = z.gimp(inst, z.env("insurance", z.insurance_fields(f"COV-{aid}", member_id="M000555"),
                            appointment_id=aid, source_id=f"COV-{aid}", version=2))
    assert got["outcome"] == "applied", got
    assert z.intake(inst, aid)["coverage_version"] == \
        z.el_appointment(inst, ref)["coverage_version"]
    got = z.gimp(inst, z.env("eligibility_evidence", z.evidence_fields("EV-4",
                                                                      coverage_id=f"COV-{aid}"),
                            appointment_id=aid, source_id="EV-4", trace_id="trace-f"))
    assert got["outcome"] == "applied", got


def test_d3c3_i07_own_note_by_provenance_only(install: Any) -> None:
    """B. provenance {author:'haloflow', marker} -> applied own_note: no composition, no
    dispatch, no evidence, no documentation change, and the AV state is untouched in BOTH
    precondition states: (a) clean (reassessed after the E2 settlement, stale false) and
    (b) stale (a second settlement left stale true) — stale/current revision/evidence are
    compared before and after; author 'emr' with the marker as TEXT is not suppressed."""
    inst, ref, _p = arrange_imported(install, "APT-I07", types=("M",), routing=routing_m_only,
                                     protect=True)
    aid = "APT-I07"
    ev = z.settle_e2(inst, ref, "booking")                          # av_project -> stale
    to_confirmed(inst, ref, ev["event_id"])
    assert z.stale(inst, ref)
    c.runner_pass(inst, ref)                                       # clean precondition
    assert not z.stale(inst, ref)

    def av_state() -> tuple[Any, ...]:
        return (z.stale(inst, ref), d.current(inst, ref), z.emr_evidence(inst, ref),
                z.doc(inst, ref), z.intake(inst, aid), z.doc_ops_digest(inst, ref),
                c.publisher_calls())
    before = av_state()
    got = z.gimp(inst, z.env("eligibility_evidence",
                            z.evidence_fields("NOTE-1", coverage_id=f"COV-{aid}"),
                            appointment_id=aid, source_id=f"note:{ev['event_id']}",
                            author="haloflow", marker=z.MARKER))
    assert got["outcome"] == "applied" and got["detail"] == {"own_note": True}, got
    assert av_state() == before and not z.stale(inst, ref)
    # (b) stale precondition: a second settlement marks stale; suppression preserves it
    ev2 = z.settle_e2(inst, ref, "dayof")
    assert z.stale(inst, ref)
    before = av_state()
    got = z.gimp(inst, z.env("eligibility_evidence",
                            z.evidence_fields("NOTE-2", coverage_id=f"COV-{aid}"),
                            appointment_id=aid, source_id=f"note:{ev2['event_id']}",
                            author="haloflow", marker=z.MARKER))
    assert got["outcome"] == "applied" and got["detail"] == {"own_note": True}, got
    assert av_state() == before and z.stale(inst, ref)
    # text is never read: an EMR-authored envelope carrying the marker as text is NOT suppressed
    got = z.gimp(inst, z.env("eligibility_evidence",
                            z.evidence_fields("EV-7", source_note=z.MARKER,
                                              coverage_id=f"COV-{aid}"),
                            appointment_id=aid, source_id="EV-7", author="emr"))
    assert got["outcome"] == "applied" and got.get("detail", {}).get("own_note") is not True
    assert len(z.emr_evidence(inst, ref)) == 1


# ==================================================================================================
# E — documentation truth
# ==================================================================================================


def test_d3c3_e01_confirmed_documentation(install: Any) -> None:
    """A/B. queued before any op; confirmed after append; indicator empty; history keeps the
    row; carried closed into D1; no m05_av_work_state row of type documentation."""
    inst, ref, _p = f_mix(install)
    ev = z.settle_e2(inst, ref, "booking")
    row = doc_row(inst, ref, ev["event_id"])
    assert (row["doc_state"], row["item_id"], row["verification_id"]) == (
        "queued", None, ev["verification_id"])
    guard = no_follow_up_change_guard(inst, ref)
    assert z.doc_pass(inst)["enqueued"] == 1
    assert z.doc_pass(inst)["appended"] == 1
    row = doc_row(inst, ref, ev["event_id"])
    assert row["doc_state"] == "confirmed" and len(z.chart_entries(inst, ref)) == 1
    ind = z.indicator(inst, ref)
    assert ind["documentation"] == []
    k_b = s1.obligation_key(inst, ref, "B")                          # PR-2: an obligation key
    hist = z.packet(inst, ref, k_b)["documentation_history"]
    assert [(h["event_id"], h["doc_state"]) for h in hist] == [(ev["event_id"], "confirmed")]
    c.runner_pass(inst, ref)
    docs = [o for o in b3.obligations(inst, ref) if o["type"] == "documentation"]
    assert [(o["state"], o["scope"].get("doc_event")) for o in docs] == [
        ("closed", ev["event_id"])]
    assert z.documentation_work_rows(inst, ref) == 0                # PR-7 oracle
    del guard


def test_d3c3_e02_failed_documentation_is_actionable_via_the_e5_item(install: Any) -> None:
    """A/B. needs_check -> failed with item_id; documentation only; requires_staff excludes it;
    follow_up yes; survives a fresh observer; D1 carries it open (ready)."""
    inst, ref, _p = f_mix(install)
    ev = z.settle_e2(inst, ref, "booking")
    item = to_needs_check(inst, ref, ev["event_id"])
    guard = z.doc_ops_digest(inst, ref)
    row = doc_row(inst, ref, ev["event_id"])
    assert (row["doc_state"], row["item_id"]) == ("failed", item)
    ind = z.indicator(inst, ref)
    assert [(dd["doc_state"], dd["item_id"], dd["action"], dd["owner"])
            for dd in ind["documentation"]] == [("failed", item, "DOCUMENT", "e5_item")]
    assert all(o["type"] != "documentation" for o in ind["requires_staff"])
    assert len(ind["requires_staff"]) == 1 and ind["follow_up"] == "yes"
    ind2 = z.indicator(inst, ref)                                  # fresh connection re-read
    assert ind2 == ind
    assert z.doc_ops_digest(inst, ref) == guard
    c.runner_pass(inst, ref)
    docs = [o for o in b3.obligations(inst, ref) if o["type"] == "documentation"]
    assert [(o["state"], o["mode"], o["queue"]) for o in docs] == [("ready", "staff", "chart")]
    assert z.chart_entries(inst, ref) == []
    assert z.documentation_work_rows(inst, ref) == 0                # PR-7 oracle


def test_d3c3_e03_crash_after_mark_sent_reconciles_to_one_entry(install: Any) -> None:
    """A/B (Codex §3). after_mark_sent crash -> reconciliation_pending (durable, fresh
    observer); recovery on a fresh worker: reconciling -> absent -> close -> absent ->
    definitive -> retry_wait (queued) -> appended once; delivered never emitted."""
    from haloflow.m05.eligibility_doc import SimulatedCrash

    inst, ref, _p = f_iso(install)
    ev = z.settle_e2(inst, ref, "booking")
    c.runner_pass(inst, ref)        # GREEN HARNESS CORRECTION (proposed): see FISO_REASSESS
    eid = ev["event_id"]
    z.doc_pass(inst)

    def crash() -> None:
        raise SimulatedCrash()
    assert z.doc_pass(inst, hooks={"after_mark_sent": crash}) == {"crashed": True}
    op = next(o for o in z.doc_ops(inst, ref) if o["event_id"] == eid)
    assert (op["state"], op["permit_sent"]) == ("claimed", True)
    assert doc_row(inst, ref, eid)["doc_state"] == "reconciliation_pending"   # fresh reader
    ind = z.indicator(inst, ref)
    assert [dd["doc_state"] for dd in ind["documentation"]] == ["reconciliation_pending"]
    assert ind["follow_up"] == "no"
    z.expire_doc_lease(inst, eid)
    counts = z.doc_pass(inst)                                    # fresh worker: recovered
    assert counts["reconciling"] == 1, counts
    op = next(o for o in z.doc_ops(inst, ref) if o["event_id"] == eid)
    assert (op["state"], op["last_failure"]) == ("reconciling", "lease_expired_sent")
    assert doc_row(inst, ref, eid)["doc_state"] == "reconciliation_pending"
    z.age_op(inst, eid)
    z.doc_pass(inst)                                             # read absent -> close -> read
    op = next(o for o in z.doc_ops(inst, ref) if o["event_id"] == eid)
    assert (op["state"], op["last_failure"]) == ("retry_wait", "absent_after_close"), op
    assert doc_row(inst, ref, eid)["doc_state"] == "queued"
    z.age_op(inst, eid)
    assert z.doc_pass(inst)["appended"] == 1
    assert doc_row(inst, ref, eid)["doc_state"] == "confirmed"
    op = next(o for o in z.doc_ops(inst, ref) if o["event_id"] == eid)
    assert len(op["issued_permits"]) == 2 and len(z.chart_entries(inst, ref)) == 1
    # F-ISO has no staff occurrence, hence no packet (PR-2): the durable derivation is read
    assert doc_row(inst, ref, eid)["doc_state"] == "confirmed"
    assert "delivered" not in {r["doc_state"] for r in z.doc(inst, ref)}


def test_d3c3_e04_lost_acknowledgement_reconciles_by_read_back(install: Any) -> None:
    """A/B (Codex §3, PC-1). unknown_next(1): append commits, ack lost -> reconciling ->
    reconciliation_pending -> read match -> appended -> confirmed; one entry; one append."""
    inst, ref, _p = f_iso(install)
    ev = z.settle_e2(inst, ref, "booking")
    c.runner_pass(inst, ref)        # GREEN HARNESS CORRECTION (proposed): see FISO_REASSESS
    eid = ev["event_id"]
    z.doc_pass(inst)
    counts = z.doc_pass(inst, chart_setup=lambda ch: ch.unknown_next(1))
    assert counts["reconciling"] == 1, counts
    op = next(o for o in z.doc_ops(inst, ref) if o["event_id"] == eid)
    assert (op["state"], op["last_failure"]) == ("reconciling", "unknown")
    assert doc_row(inst, ref, eid)["doc_state"] == "reconciliation_pending"
    assert z.indicator(inst, ref)["follow_up"] == "no"
    assert len(z.chart_entries(inst, ref)) == 1
    z.age_op(inst, eid)
    counts = z.doc_pass(inst)
    assert counts["appended"] == 1, counts
    assert doc_row(inst, ref, eid)["doc_state"] == "confirmed"
    assert len(z.chart_entries(inst, ref)) == 1


def test_d3c3_e05_two_staff_surfaces_never_touch_each_other(install: Any) -> None:
    """A/B (INT-08, AT-48). Inconclusive E2 -> E5 confirmed; AV M item open; record_evidence
    leaves m05_el_doc_ops untouched; the E5 item path leaves m05_av_work_state untouched."""
    inst, ref, _p = f_mix(install)
    ev = z.settle_e2(inst, ref, "booking", cls="inconclusive", reason="payer_unavailable")
    to_confirmed(inst, ref, ev["event_id"])
    published(inst, ref)
    assert doc_row(inst, ref, ev["event_id"])["doc_state"] == "confirmed"
    ind = z.indicator(inst, ref)
    assert ind["documentation"] == []
    # the AV staff surface: B's open item (M inconclusive once stays automation-owned under the
    # D3c-1 inconclusive cap; the row's subject is the independence of the two surfaces)
    assert len(ind["requires_staff"]) == 1 and ind["follow_up"] == "yes"
    ops_before = z.doc_ops_digest(inst, ref)
    k_b = s1.obligation_key(inst, ref, "B")
    got = s1.apply_(inst, ref, k_b, "record_evidence",
                    s1.answer("covered", procedure_code="99213"))
    assert got["outcome"] == "ok", got
    assert z.doc_ops_digest(inst, ref) == ops_before
    ws_before = z.digest(c.work_state(inst, ref))
    ev2 = z.settle_e2(inst, ref, "dayof")
    item = to_needs_check(inst, ref, ev2["event_id"])
    assert z.digest(c.work_state(inst, ref)) == ws_before
    assert item not in {w.get("item_id") for w in c.work_state(inst, ref)}


def test_d3c3_e06_manual_action_two_terminal_outcomes(install: Any) -> None:
    """A/B. manual with empty chart -> manual_documentation -> staff_reported_manual_entry;
    manual with the entry present -> entry_confirmed -> confirmed; history keeps both."""
    inst, ref, _p = f_iso(install)
    ev = z.settle_e2(inst, ref, "booking")
    c.runner_pass(inst, ref)        # GREEN HARNESS CORRECTION (proposed): see FISO_REASSESS
    item = to_needs_check(inst, ref, ev["event_id"])
    version = int(next(i["version"] for i in z.doc_items(inst, ref) if i["item_id"] == item))
    assert z.doc_manual(inst, item, version) == "manual_documentation"
    assert doc_row(inst, ref, ev["event_id"])["doc_state"] == "staff_reported_manual_entry"
    ev2 = z.settle_e2(inst, ref, "dayof")
    item2 = needs_check_with_entry(inst, ref, ev2["event_id"])
    assert z.doc_manual(inst, item2, item_version(inst, ref, item2)) == "entry_confirmed"
    assert doc_row(inst, ref, ev2["event_id"])["doc_state"] == "confirmed"
    rows = z.doc(inst, ref)                                          # PR-2: no packet on F-ISO
    assert sorted((r["doc_state"], r["outcome_code"]) for r in rows) == [
        ("confirmed", "entry_confirmed"), ("staff_reported_manual_entry", "manual_documentation")]
    ind = z.indicator(inst, ref)
    assert ind["documentation"] == [] and ind["follow_up"] == "no"


def test_d3c3_e07_e1_manual_routing_row_without_verification(install: Any) -> None:
    """A/B (Codex ruling). no_coverage routing: a documentation row with verification_id NULL
    and an empty evidence join; queued -> confirmed; carried waiting? No: queued is live-only,
    then closed after the append."""
    inst = d.ready(install)
    d.set_policy(inst, c.policy_bundle(("M",)))
    assert d.outcome(routing_m_only(inst)) == "applied"
    c.seed_staff(inst)
    ref2, _p2, eid = z.manual_routing_appointment(inst)
    d.sync(inst, ref2)
    assert d.outcome(d.reassess(inst, ref2, s1.at(-5))) == "published"
    row = doc_row(inst, ref2, eid)
    assert (row["verification_id"], row["lineage"], row["class"], row["doc_state"]) == (
        None, None, "manual_required", "queued")
    assert [dd["doc_state"] for dd in z.indicator(inst, ref2)["documentation"]] == ["queued"]
    docs = [o for o in b3.obligations(inst, ref2) if o["type"] == "documentation"]
    assert docs == []                                              # queued is not carried
    z.doc_pass(inst)
    assert z.doc_pass(inst)["appended"] == 1
    assert doc_row(inst, ref2, eid)["doc_state"] == "confirmed"
    body = d.q(inst, "SELECT body ->> 'text' FROM sim_chart.entries WHERE event_id = %s",
               (eid,))[0][0]
    assert body == "Insurance needs manual check — No insurance on file; no payer check was made."
    assert z.indicator(inst, ref2)["documentation"] == []


def needs_check_with_entry(inst: Any, ref: str, event_id: str) -> str:
    """E06b's path: the append commits with a lost acknowledgement, then three unavailable
    reads exhaust reconciliation -> needs_check with the entry PRESENT; returns item_id."""
    z.doc_pass(inst)
    counts = z.doc_pass(inst, chart_setup=lambda ch: ch.unknown_next(1))
    assert counts["reconciling"] == 1, counts
    for _ in range(3):
        z.age_op(inst, event_id)
        z.doc_pass(inst, chart_setup=lambda ch: ch.reads_unavailable(1))
    op = next(o for o in z.doc_ops(inst, ref) if o["event_id"] == event_id)
    assert op["state"] == "needs_check", op
    assert len(z.chart_entries(inst, ref)) == 1
    return str(op["item_id"])


def item_version(inst: Any, ref: str, item: str) -> int:
    return int(next(i["version"] for i in z.doc_items(inst, ref) if i["item_id"] == item))


def test_d3c3_e08a_failed_documentation_is_the_only_actionable_item(install: Any) -> None:
    """A/B (C3). F-ISO at needs_check: primary DOCUMENT/K_D live and after reassessment; after
    the manual close (entry_confirmed path) WITHOUT reassessment: none; then agreement."""
    inst, ref, _p = f_iso(install)
    ev = z.settle_e2(inst, ref, "booking")
    c.runner_pass(inst, ref)                                       # M answered by E2
    item = needs_check_with_entry(inst, ref, ev["event_id"])
    c.runner_pass(inst, ref)
    docs = [o for o in b3.obligations(inst, ref) if o["type"] == "documentation"
            and o["state"] != "closed"]
    assert len(docs) == 1, "D3c-3: failed documentation must be carried into D1 as open"
    k_d = docs[0]["key"]
    ind = z.indicator(inst, ref)
    assert (ind["next_action"], ind["follow_up"], ind["requires_staff"]) == ("DOCUMENT", "yes", [])
    assert [(dd["obligation_key"], dd["item_id"]) for dd in ind["documentation"]] == [(k_d, item)]
    assert b3.actions(inst, ref)[0]["code"] == "DOCUMENT"
    assert z.doc_manual(inst, item, item_version(inst, ref, item)) == "entry_confirmed"
    ind = z.indicator(inst, ref)
    assert (ind["next_action"], ind["follow_up"], ind["documentation"]) == (None, "no", [])
    assert b3.actions(inst, ref)[0]["code"] == "DOCUMENT"         # stored revision untouched
    c.runner_pass(inst, ref)
    assert z.indicator(inst, ref)["next_action"] is None
    assert b3.actions(inst, ref) == []


E08B_REF = "62b2a727-aedd-5948-a53d-32e59cb08010"          # pinned (uuid5 'd3c3-e08b-ref-1')
E08B_EVENT = "10530d76-9fff-5eb3-aa9b-a945f1f5f016"        # pinned (uuid5 'd3c3-e08b-event-1')
E08B_K_B = "903f8f3115e4ee897bff432ce4316fd7f8739aada07173239d0262fa95e1ccb5"
E08B_K_D = "2ddff33a7a7ab98c4adee385f1e8738c529193bb5102ddd5f883f40f1f5b2143"


def arrange_with_ref(install: Any, ref: str, *, types: tuple[str, ...] = ("M", "B"),
                     routing: Any = None) -> tuple[Any, str]:
    """F-MIX on a PINNED appointment ref (E1 put with a present coverage, then the D3a setup)."""
    inst = d.ready(install)
    d.set_policy(inst, c.policy_bundle(types))
    assert d.outcome((routing or s1.routing_no_benefit)(inst)) == "applied"
    c.seed_staff(inst)
    patient = sa.new_id()
    el.put(inst, ref, patient, e2.future(3), coverage=el.present(member_id=c.MEMBER_ID))
    c.seed_protected(inst, patient)
    assert d.outcome(d.services_put(inst, ref, 1, [s1.S1_CODED])) == "applied"
    d.sync(inst, ref)
    assert d.outcome(d.reassess(inst, ref, s1.at(-5))) == "published"
    inst.payer = b3.SimPayer3()  # type: ignore[attr-defined]
    s1.pass_(inst, ref)
    return inst, patient


def test_d3c3_e08b_action_priority_beats_key_order(install: Any) -> None:
    """B (C3). Stable identities: the tenant is deterministic per test name, the appointment
    ref and the E2 event id are PINNED, so both obligation keys are computed offline by the D1
    key rule and verified in-test independently of any new code (precondition: K_D < K_B,
    i.e. key order OPPOSITE to the configured action order VERIFY < DOCUMENT). The op fails
    AFTER the assessment; primary stays VERIFY/K_B live and after reassessment; D only in
    documentation[]; follow_up yes."""
    inst, _patient = arrange_with_ref(install, E08B_REF)
    tenant = inst.tenant[0]
    assert tenant == "clinic-m5e694390", tenant                    # deterministic per test name
    k_b = s1.obligation_key(inst, E08B_REF, "B")
    assert k_b == E08B_K_B == z.obligation_key_for(
        tenant, E08B_REF, "verification", "B",
        {"service_id": "S1", "coverage_id": "cov:SYN-ANTHEM", "coverage_version": 1})
    ev = z.settle_e2(inst, E08B_REF, "booking")
    assert ev["coverage_version"] == 1
    z.pin_event(inst, ev["event_id"], E08B_EVENT)
    k_d = z.obligation_key_for(tenant, E08B_REF, "documentation", "M",
                               {"coverage_id": "cov:SYN-ANTHEM", "coverage_version": 1,
                                "doc_event": E08B_EVENT})
    assert k_d == E08B_K_D and k_d < k_b                           # independent precondition
    z.doc_pass(inst)
    c.runner_pass(inst, E08B_REF)
    assert z.indicator(inst, E08B_REF)["next_action"] == "VERIFY"
    item = to_needs_check(inst, E08B_REF, E08B_EVENT)
    ind = z.indicator(inst, E08B_REF)
    assert [(dd["obligation_key"], dd["doc_state"], dd["item_id"])
            for dd in ind["documentation"]] == [(k_d, "failed", item)], \
        "D3c-3: live failed documentation must be listed under its D1 key"
    assert (ind["next_action"], ind["follow_up"]) == ("VERIFY", "yes")
    assert [o["obligation_key"] for o in ind["requires_staff"]] == [k_b]
    c.runner_pass(inst, E08B_REF)
    acts = b3.actions(inst, E08B_REF)
    assert [(a["code"], a["obligation_key"]) for a in acts[:2]] == [
        ("VERIFY", k_b), ("DOCUMENT", k_d)]
    assert z.indicator(inst, E08B_REF)["next_action"] == "VERIFY"


def test_d3c3_e08c_waiting_staff_preserved_wait_reply_then_document(install: Any) -> None:
    """A/B (C3, witness W2). W05 waiting fixture: primary WAIT_REPLY, follow_up yes,
    waiting=[N]; D queued is live-only (not in waiting); op -> needs_check without
    reassessment -> primary DOCUMENT/K_D; after reassessment identical and actions =
    [(DOCUMENT,staff,ready),(WAIT_REPLY,staff,waiting)]."""
    inst, ref, _p, _rev = s1.setup(install)
    s1.pass_(inst, ref)
    k_n = s1.obligation_key(inst, ref, "N")
    got = s1.apply_(inst, ref, k_n, "record_evidence",
                    s1.contact(awaiting=True, waiting_reason="payer", review_at=s1.at(4 * 3600)))
    assert got["outcome"] == "ok"
    ev = z.settle_e2(inst, ref, "booking")
    z.doc_pass(inst)                                               # op ready -> queued
    published(inst, ref)
    ind = z.indicator(inst, ref)
    assert (ind["next_action"], ind["follow_up"]) == ("WAIT_REPLY", "yes")
    assert [w["question_type"] for w in ind["waiting"]] == ["N"]
    assert [dd["doc_state"] for dd in ind["documentation"]] == ["queued"], \
        "D3c-3: queued documentation is live-only in documentation[]"
    assert ind["requires_staff"] == []
    item = to_needs_check(inst, ref, ev["event_id"])
    ind = z.indicator(inst, ref)
    assert ind["next_action"] == "DOCUMENT" and ind["follow_up"] == "yes"
    assert [w["question_type"] for w in ind["waiting"]] == ["N"]
    assert [(dd["doc_state"], dd["item_id"]) for dd in ind["documentation"]] == [("failed", item)]
    k_d = ind["documentation"][0]["obligation_key"]
    c.runner_pass(inst, ref)
    ind2 = z.indicator(inst, ref)
    assert ind_keys(ind2)["next_action"] == "DOCUMENT" and ind2["follow_up"] == "yes"
    assert [(a["code"], a["mode"], a["state"]) for a in b3.actions(inst, ref)] == [
        ("DOCUMENT", "staff", "ready"), ("WAIT_REPLY", "staff", "waiting")]
    assert b3.actions(inst, ref)[0]["obligation_key"] == k_d


def test_d3c3_e08d_configuration_exception_suppresses_primary(install: Any) -> None:
    """A/B (C3). A policy whose documentation carry rule conflicts (two rules, same criterion
    and priority, different outputs): before reassessment the live overlay still ranks the
    failed row (no exception in the stored assessment yet); after reassessment the evaluator
    records the exception, actions are suppressed, primary is None / blocked, the failed row
    stays listed with its item, follow_up yes."""
    bundle = c.policy_bundle(("M",))
    (carry,) = [r for r in bundle["rules"] if r["rule_id"] == "OBL-CARRY-DOCUMENTATION"]
    dup = json.loads(json.dumps(carry))
    dup["rule_id"] = "OBL-CARRY-DOCUMENTATION-DUP"
    dup["then"]["obligation"]["queue"] = "clinic"
    bundle["rules"] = [*bundle["rules"], dup]
    inst, ref, _p = arrange(install, types=("M",), routing=routing_m_only, policy=bundle)
    ev = z.settle_e2(inst, ref, "booking")
    c.runner_pass(inst, ref)                                       # M answered; no exception yet
    assert b3.actions(inst, ref) == []
    item = to_needs_check(inst, ref, ev["event_id"])
    ind = z.indicator(inst, ref)
    assert ind["next_action"] == "DOCUMENT", "D3c-3: live failed documentation must rank"
    assert [(dd["doc_state"], dd["item_id"]) for dd in ind["documentation"]] == [("failed", item)]
    c.runner_pass(inst, ref)
    result = x.assessment(inst, ref, int(d.current(inst, ref)[0]))
    # GREEN HARNESS CORRECTION (proposed): D1 publishes the conflict as
    # `configuration_exception` (assessment/evaluator.py result shape); no `exception` key exists
    assert result.get("configuration_exception") and result["primary"] is None
    assert result["primary_state"] == "blocked" and result["actions"] == []
    ind = z.indicator(inst, ref)
    assert (ind["next_action"], ind.get("primary_state"), ind["follow_up"]) == (
        None, "blocked", "yes")
    assert [(dd["doc_state"], dd["item_id"]) for dd in ind["documentation"]] == [("failed", item)]


def routing_m_only_no_document(inst: Any) -> dict[str, Any]:
    return b3.routing_put(inst, [{"capability_key": "membership", "operation_ref": M_OP}],
                          permissions=[p for p in b3.ALL_PERMISSIONS if p != "DOCUMENT"],
                          readiness=b3.readiness_for())


def test_d3c3_e08e_document_outside_permissions_is_blocked(install: Any) -> None:
    """A/B (C3). DOCUMENT removed from the clinic permissions (m05_av_settings): the live row is
    blocked and never primary; the primary is the assessment's first permitted action; D1
    carries D blocked after reassessment (evaluator.py:967-970)."""
    inst, ref, _p = arrange(install, types=("M",), routing=routing_m_only_no_document)
    ev = z.settle_e2(inst, ref, "booking")
    c.runner_pass(inst, ref)                                       # M answered by E2
    item = to_needs_check(inst, ref, ev["event_id"])
    acts0 = b3.actions(inst, ref)
    ind = z.indicator(inst, ref)
    assert ind["next_action"] != "DOCUMENT"
    assert ind["next_action"] == (acts0[0]["code"] if acts0 else None)
    assert [(dd["doc_state"], dd["item_id"], dd.get("state")) for dd in ind["documentation"]] == [
        ("failed", item, "blocked")], "D3c-3: live failed documentation (blocked) must be listed"
    assert ind["follow_up"] == "yes"
    c.runner_pass(inst, ref)
    docs = [o for o in b3.obligations(inst, ref) if o["type"] == "documentation"]
    assert [o["state"] for o in docs] == ["blocked"]
    assert all(a["code"] != "DOCUMENT" for a in b3.actions(inst, ref))
    assert z.indicator(inst, ref)["next_action"] != "DOCUMENT"


def test_d3c3_e09_follow_up_from_live_states(install: Any) -> None:
    """A/B (Q2). Three F-ISO appointments on one tenant, built sequentially so each E5 state is
    attributable: b reconciliation_pending (lost ack; next read 60 s away), c failed
    (needs_check), a queued (settled, no op yet). follow_up: no / no / yes."""
    inst, ref_a, _p = f_iso(install)
    ref_b, _pb, _ = d.appointment(inst, days=5)
    ref_c, _pc, _ = d.appointment(inst, days=6)
    for r in (ref_b, ref_c):
        d.sync(inst, r)
        assert d.outcome(d.reassess(inst, r, s1.at(-5))) == "published"
    ev_b = z.settle_e2(inst, ref_b, "booking")
    c.runner_pass(inst, ref_b)      # GREEN HARNESS CORRECTION (proposed): see FISO_REASSESS
    z.doc_pass(inst)
    assert z.doc_pass(inst, chart_setup=lambda ch: ch.unknown_next(1))["reconciling"] == 1
    ev_c = z.settle_e2(inst, ref_c, "booking")
    c.runner_pass(inst, ref_c)      # GREEN HARNESS CORRECTION (proposed): see FISO_REASSESS
    to_needs_check(inst, ref_c, ev_c["event_id"])
    ev_a = z.settle_e2(inst, ref_a, "booking")
    c.runner_pass(inst, ref_a)      # GREEN HARNESS CORRECTION (proposed): see FISO_REASSESS
    assert doc_row(inst, ref_a, ev_a["event_id"])["doc_state"] == "queued"
    assert doc_row(inst, ref_b, ev_b["event_id"])["doc_state"] == "reconciliation_pending"
    assert doc_row(inst, ref_c, ev_c["event_id"])["doc_state"] == "failed"
    for r, expected in ((ref_a, "no"), (ref_b, "no"), (ref_c, "yes")):
        ind = z.indicator(inst, r)
        assert ind["requires_staff"] == [] and len(ind["documentation"]) == 1
        assert ind["follow_up"] == expected, (r, ind)


def test_d3c3_e10_permit_fence_reconciles_before_a_second_permit(install: Any) -> None:
    """A/B (AT-34 duplicate). Held append after a committed sent marker; a second worker
    recovers the expired sent claim by reconciling (no new permit), closes permit 1; the held
    append then returns PERMIT_CLOSED and its settle is fenced at the stale epoch (DocFailed);
    the next deliver uses permit 2; one entry. Waits are bounded; release/join in finally."""
    from haloflow.m05.eligibility_doc import DocFailed

    inst, ref, _p = f_iso(install)
    ev = z.settle_e2(inst, ref, "booking")
    eid = ev["event_id"]
    z.doc_pass(inst)
    released = threading.Event()
    result: dict[str, Any] = {}

    def held_pass() -> None:
        async def body() -> None:
            async with z.doc_runtime(inst) as (svc, chart, ctx, _st):
                chart.port_timeout_override = 120.0
                chart.hold_commits()
                task = asyncio.ensure_future(svc.run_pass(await ctx()))
                for _ in range(2400):                             # bounded: ≤ 120 s
                    if released.is_set():
                        break
                    await asyncio.sleep(0.05)
                chart.release_commits()
                try:
                    result["counts"] = dict(await asyncio.wait_for(task, 60))
                except DocFailed as error:
                    result["error"], result["code"] = "DocFailed", error.code
                except Exception as error:  # noqa: BLE001 - propagated by the main thread
                    result["unexpected"] = repr(error)
        try:
            asyncio.run(body())
        except Exception as error:  # noqa: BLE001
            result["unexpected"] = repr(error)
    t = threading.Thread(target=held_pass, daemon=True)
    t.start()
    try:
        op: dict[str, Any] = {}
        for _ in range(400):                                      # ≤ 20 s for the sent marker
            op = next((o for o in z.doc_ops(inst, ref) if o["event_id"] == eid), {})
            if op.get("permit_sent"):
                break
            threading.Event().wait(0.05)
        assert op.get("permit_sent") and op["state"] == "claimed", op
        z.expire_doc_lease(inst, eid)
        counts = z.doc_pass(inst)                                # second worker: recovered
        assert counts["reconciling"] == 1, counts
        op = next(o for o in z.doc_ops(inst, ref) if o["event_id"] == eid)
        assert (op["state"], op["last_failure"], len(op["issued_permits"])) == (
            "reconciling", "lease_expired_sent", 1)
        z.age_op(inst, eid)
        z.doc_pass(inst)                                         # read absent, close p1, absent
        op = next(o for o in z.doc_ops(inst, ref) if o["event_id"] == eid)
        assert (op["state"], op["last_failure"]) == ("retry_wait", "absent_after_close")
        (p1,) = op["issued_permits"]
        assert d.q(inst, "SELECT state FROM sim_chart.permits WHERE permit_id = %s",
                   (p1,)) == [("closed",)]
    finally:
        released.set()
        t.join(timeout=90)
    assert not t.is_alive(), "held worker did not terminate"
    assert "unexpected" not in result, result
    # the held append was fenced: nothing written, its settle refused at the stale epoch
    assert z.chart_entries(inst, ref) == []
    assert result.get("error") == "DocFailed", result
    assert d.q(inst, "SELECT state FROM sim_chart.permits WHERE permit_id = %s",
               (p1,)) == [("closed",)]
    z.age_op(inst, eid)
    assert z.doc_pass(inst)["appended"] == 1
    op = next(o for o in z.doc_ops(inst, ref) if o["event_id"] == eid)
    assert len(op["issued_permits"]) == 2 and len(z.chart_entries(inst, ref)) == 1
    assert doc_row(inst, ref, eid)["doc_state"] == "confirmed"


def test_d3c3_e11c_control_two_verifications_one_version_two_entries(baseline: Any) -> None:
    """CONTROL (t215). The E11 premise on the existing packages: booking+previsit attach to ONE
    verification V1; dayof creates a DISTINCT V2 on the same coverage version; both settle;
    E5 appends both -> two chart entries, one per event."""
    inst, ref, _p = arrange(baseline, types=("M",), routing=routing_m_only)
    v1 = z.settle_e2(inst, ref, "booking", "previsit")
    v2 = z.settle_e2(inst, ref, "dayof")
    assert v1["verification_id"] != v2["verification_id"]
    assert v1["coverage_version"] == v2["coverage_version"]
    assert z.doc_pass(inst)["enqueued"] == 2
    assert z.doc_pass(inst)["appended"] == 2
    assert sorted(e["event_id"] for e in z.chart_entries(inst, ref)) == sorted(
        [v1["event_id"], v2["event_id"]])


def test_d3c3_e11_trace_paths_bound_by_exact_identities(install: Any) -> None:
    """A/B (AT-46/71, C4). On the importer-bound appointment: a prior-version verification V0
    settled on cv2; the traced insurance import makes cv3 and supersedes nothing settled; V1
    (booking+previsit) and V2 (dayof) distinct on cv3, both documented and charted; the
    traced B evidence import -> assessment -> the captured B obligation's transition
    (av_completed); a D3c-2 document with the same trace -> evidence edge; negatives: V0,
    another appointment with the same numeric cv, V2's entry never under V1, an N transition."""
    tr = "trace-at71"
    inst, ref, _p = arrange_imported(install, "APT-E11", types=("M", "B", "N"),
                                     routing=s1.routing_staff_b_and_n, trace_id="trace-pre")
    aid = "APT-E11"
    assert z.el_appointment(inst, ref)["coverage_version"] == 2
    v0 = z.settle_e2(inst, ref, "booking")                       # settled on cv2 (prior)
    assert v0["coverage_version"] == 2
    got = z.imp(inst, z.env("insurance", z.insurance_fields(f"COV-{aid}", member_id="M000321"),
                            appointment_id=aid, source_id=f"COV-{aid}", version=2, trace_id=tr))
    assert got["outcome"] == "applied"
    cv = int(got["detail"]["coverage_version"])
    assert cv == 3 == z.el_appointment(inst, ref)["coverage_version"]
    # premise at runtime: two DISTINCT verifications on cv
    v1 = z.settle_e2(inst, ref, "booking", "previsit")
    v2 = z.settle_e2(inst, ref, "dayof")
    assert v1["verification_id"] != v2["verification_id"] != v0["verification_id"]
    assert v1["coverage_version"] == v2["coverage_version"] == cv
    # GREEN HARNESS CORRECTION (proposed): the AV context and assessment are brought onto cv
    # (the normal sync + runner pass) BEFORE the B obligation is captured; otherwise k_b is the
    # cv2 obligation, which ceases when the context moves to cv (obligation keys carry the
    # coverage version), and cv evidence must not answer a cv2 question (witness ruling 1).
    d.sync(inst, ref)
    c.runner_pass(inst, ref)
    # P-ev: the traced B evidence answers the OPEN B question; the captured B obligation then
    # resolves av_completed at the next publication (the transition bound to that question)
    k_b = s1.obligation_key(inst, ref, "B")
    occ = s1.ws(inst, ref, k_b)["occurrence"]
    got = z.imp(inst, z.env("eligibility_evidence",
                            z.evidence_fields("EV-1", question_type="B", finding="covered",
                                              coverage_id=f"COV-{aid}"),
                            appointment_id=aid, source_id="EV-1", trace_id=tr))
    assert got["outcome"] == "applied", got
    c.runner_pass(inst, ref)
    s1.pass_(inst, ref)
    assert s1.ws(inst, ref, k_b, occ)["state"] == "closed"
    k_n = s1.obligation_key(inst, ref, "N")
    tok = c.staff_prepare(inst, ref, k_n, "claim")["token"]                       # PR-1
    assert c.staff_apply(inst, ref, k_n, "claim", tok, {})["outcome"] == "ok"   # unrelated
    # P-doc: a D3c-2 document with the same trace, accepted for B (second lineage)
    x.set_adapter(inst, "stub-pattern", "1", enabled=True, position=1)
    x.set_adapter(inst, "stub-table", "1", enabled=True, position=2)
    q_b = b3.key_of(inst, ref, "B", "S1")                            # PR-3: a QUESTION key
    got_ing = x.ingest(inst, x.ingest_body(ref, "X01", source_id="LTR-E11", question_keys=[q_b],
                                           trace_id=tr))
    assert d.outcome(got_ing) in ("ok", "created") and got_ing.get("document_id"), got_ing
    x.run_extractor(inst)
    # E5 for both events of cv
    z.doc_pass(inst)
    counts = z.doc_pass(inst)
    assert counts["appended"] >= 2, counts
    assert {doc_row(inst, ref, v1["event_id"])["doc_state"],
            doc_row(inst, ref, v2["event_id"])["doc_state"]} == {"confirmed"}
    # another appointment whose coverage version is numerically cv
    ref_z, p_z = z.import_appointment(inst, "APT-E11Z")
    el.put(inst, ref_z, p_z, e2.future(7), coverage=el.present(member_id="M000999"))
    assert z.el_appointment(inst, ref_z)["coverage_version"] == cv
    vz = z.settle_e2(inst, ref_z, "booking")
    paths = z.trace_paths(inst, ref, tr, verification_ids=[
        v0["verification_id"], v1["verification_id"], v2["verification_id"],
        vz["verification_id"]], obligation_key=k_b, occurrence=occ)
    assert paths["coverage_version"] == cv
    branches = {bb["verification"]: bb for bb in paths["ins"]}
    assert set(branches) == {v1["verification_id"], v2["verification_id"]}
    for v in (v1, v2):
        bb = branches[v["verification_id"]]
        assert (bb["e2_event"], bb["documentation"], bb["chart_entry"]) == (
            v["event_id"], "confirmed", v["event_id"])
    assert branches[v1["verification_id"]]["chart_entry"] != v2["event_id"]
    ev_p = paths["ev"]
    assert ev_p["assessment"] is not None
    assert ev_p["staff_action"] == {"transition": ev_p["staff_action"]["transition"],
                                    "outcome": "av_completed"}
    (tkey,) = d.q(inst, "SELECT obligation_key FROM {s}.m05_av_item_transitions WHERE"
                  " transition_id = %s", (ev_p["staff_action"]["transition"],))[0]
    assert tkey == k_b                                             # not the N transition
    assert any(e.get("kind") == "evidence" for e in paths["doc"]), paths["doc"]


def test_d3c3_e12_gap_register_nothing_else_is_charted(install: Any) -> None:
    """A/B. staff record_evidence (payer_phone), a disposition and an av: answer (second
    appointment, negative M), an emr: row: exactly one m05_el_doc_ops row on ref after each
    and none on the second appointment; the packet shows them under evidence/dispositions,
    never documentation."""
    inst, ref, _p = arrange_imported(install, "APT-E12")
    aid = "APT-E12"
    ev = z.settle_e2(inst, ref, "booking")
    to_confirmed(inst, ref, ev["event_id"])
    assert len(z.doc_ops(inst, ref)) == 1
    k_b = s1.obligation_key(inst, ref, "B")
    assert s1.apply_(inst, ref, k_b, "record_evidence",
                     s1.answer("covered", procedure_code="99213"))["outcome"] == "ok"
    assert len(z.doc_ops(inst, ref)) == 1
    ref2, k_disp, km = s1.negative_m_fixture_on(inst)                # av: answer (inactive)
    assert z.doc_ops(inst, ref2) == []
    remaining = {k: "accepted_unresolved" for ks in b3.keys_by_type(inst, ref2).values()
                 for k in ks}
    assert km in remaining
    got = s1.apply_(inst, ref2, k_disp, "disposition", {
        "type": "proceed_clinic_risk", "reason": "patient will self-attest",
        "remaining": remaining})
    assert got["outcome"] == "ok", got
    assert z.doc_ops(inst, ref2) == [] and len(z.doc_ops(inst, ref)) == 1
    assert z.imp(inst, z.env("eligibility_evidence", z.evidence_fields("EV-1",
                                                                       coverage_id=f"COV-{aid}"),
                             appointment_id=aid, source_id="EV-1"))["outcome"] == "applied"
    assert len(z.doc_ops(inst, ref)) == 1
    s1.pass_(inst, ref)
    s1.pass_(inst, ref2)
    pk = z.packet(inst, ref, k_b)
    assert {h["event_id"] for h in pk["documentation_history"]} == {ev["event_id"]}
    assert pk["documentation"] == []
    assert any(e.get("source_class") == "emr" for e in pk.get("evidence", []))
    pk2 = z.packet(inst, ref2, k_disp)
    assert pk2["documentation"] == [] and pk2["documentation_history"] == []
    assert pk2.get("dispositions")


# ==================================================================================================
# S — packet-side schema pin and privacy sweep
# ==================================================================================================


def test_d3c3_s02_real_payloads_validate_and_delivered_is_impossible(install: Any) -> None:
    """A. Captured E02/E12 packets validate against the packet schema; doc_state enums:
    active {queued, reconciliation_pending, failed}, history adds the two terminals; a packet
    with 'delivered' or an extra property is rejected."""
    from haloflow.m05.av_emr import SCHEMAS

    jsonschema = _jsonschema()

    inst, ref, _p = f_mix(install)
    ev = z.settle_e2(inst, ref, "booking")
    to_needs_check(inst, ref, ev["event_id"])
    pk = z.packet(inst, ref, s1.obligation_key(inst, ref, "B"))        # PR-2
    schema = SCHEMAS["packet.response"]
    jsonschema.Draft202012Validator(schema).validate(pk)
    active = schema["$defs"]["doc_state_active"]["enum"]
    hist = schema["$defs"]["doc_state_history"]["enum"]
    assert set(active) == set(z.DOC_STATES_ACTIVE) and "delivered" not in hist
    assert set(hist) == set(z.DOC_STATES_ACTIVE) | set(z.DOC_STATES_TERMINAL)
    bad = json.loads(json.dumps(pk))
    bad["documentation"][0]["doc_state"] = "delivered"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.Draft202012Validator(schema).validate(bad)
    bad2 = json.loads(json.dumps(pk))
    bad2["documentation"][0]["value"] = "x"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.Draft202012Validator(schema).validate(bad2)


def test_d3c3_s06_privacy_sweep_with_unique_inputs(install: Any, caplog: Any) -> None:
    """A/B (NFR-02, AT-40). Unique inputs per location on the importer-bound appointment:
    member_id only in E1's two columns; source_note nowhere; an undeclared regex-valid key and
    its value nowhere (constant pointer only); trace_id only in trace columns; limitations only
    in the staff text store. Every surface must be READABLE (strict scan: a scan error fails
    the row), and captured logs and returned payloads are swept too. The D3c-2 authorized
    document read is demonstrated separately."""
    import logging

    caplog.set_level(logging.DEBUG)
    returned: dict[str, Any] = {}
    inst, ref, _p = arrange_imported(
        install, "APT-S06", insurance=z.insurance_fields("COV-1", member_id="QZX-MEM-S06"),
        trace_id="QZXTRACES06")
    aid = "APT-S06"
    returned["refusal"] = z.imp(inst, z.env(
        "insurance", {**z.insurance_fields(f"COV-{aid}", member_id="QZX-MEM-S06"),
                      "qzx_key_s06": "QZX-KEYVAL-S06"},
        appointment_id=aid, source_id=f"COV-{aid}", version=2))
    assert returned["refusal"] == {"schema_version": 1, "outcome": "UNDECLARED_FIELD",
                                   "detail": {"path": z.UNDECLARED_PATH, "count": 1}}
    returned["evidence"] = z.imp(inst, z.env(
        "eligibility_evidence", z.evidence_fields("EV-1", source_note="QZX-NOTE-S06",
                                                  coverage_id=f"COV-{aid}"),
        appointment_id=aid, source_id="EV-1", trace_id="QZXTRACES06"))
    assert returned["evidence"]["outcome"] == "applied"
    c.runner_pass(inst, ref)
    k_b = s1.obligation_key(inst, ref, "B")
    returned["record_evidence"] = s1.apply_(inst, ref, k_b, "record_evidence",
                                            s1.contact("other", limitations="QZX-LIM-S06"))
    assert returned["record_evidence"]["outcome"] == "ok"
    s1.pass_(inst, ref)
    returned["packet"] = z.packet(inst, ref, k_b)
    returned["indicator"] = z.indicator(inst, ref)
    logs = {"caplog": caplog.text}
    # tables (strict: every surface readable)
    hits = z.sentinel_hits(inst, "QZX-MEM-S06")
    assert {t for t, n in hits.items() if n} == {"m05_el_coverage"}, hits
    assert z.coverage_cols_with(inst, ref, "QZX-MEM-S06") == {"member_id", "block"}
    for needle in ("QZX-NOTE-S06", "qzx_key_s06", "QZX-KEYVAL-S06"):
        assert all(n == 0 for n in z.sentinel_hits(inst, needle).values()), needle
    hits = z.sentinel_hits(inst, "QZXTRACES06")
    assert {t for t, n in hits.items() if n} == {"m05_av_emr_imports", "m05_av_emr_attempts"}
    hits = z.sentinel_hits(inst, "QZX-LIM-S06")
    assert {t for t, n in hits.items() if n} == {"m05_av_staff_text"}, hits
    # logs and returned payloads (incl. the captured appointment/insurance import responses)
    returned.update(inst.import_responses)  # type: ignore[attr-defined]
    for needle in ("QZX-MEM-S06", "QZX-NOTE-S06", "qzx_key_s06", "QZX-KEYVAL-S06"):
        assert z.text_hits(logs, needle) == [], needle
        assert z.text_hits(returned, needle) == [], (needle, z.text_hits(returned, needle))
    # PR-4: the recorded contact's limitations text is AUTHORIZED in the staff packet's
    # contacts[].limitations (positive control) and appears on no other surface
    (contact,) = [ct for ct in returned["packet"].get("contacts", []) if ct.get("limitations")]
    assert contact["limitations"] == "QZX-LIM-S06"
    rest = {k: v for k, v in returned["packet"].items() if k != "contacts"}
    others = {k: v for k, v in returned.items() if k != "packet"}
    assert "QZX-LIM-S06" not in json.dumps(rest)
    assert z.text_hits(others, "QZX-LIM-S06") == [] and z.text_hits(logs, "QZX-LIM-S06") == []
    # the authorized D3c-2 document read still returns text
    x.set_adapter(inst, "stub-pattern", "1", enabled=True, position=1)
    got_ing = x.ingest(inst, x.ingest_body(ref, "X01", source_id="LTR-S06",
                                           question_keys=[b3.key_of(inst, ref, "B", "S1")]))
    assert got_ing.get("document_id"), got_ing                     # PR-3
    doc_id = str(got_ing["document_id"])
    read = x.documents_read(inst, ref, document_id=doc_id)
    assert "covered benefit" in json.dumps(read)


def test_d3c3_s03_s05_real_gateway_payloads_validate(install: Any) -> None:
    """A (DATA-05). Real captured payloads validate against the frozen schema sets: S03 the D3b
    bound payer request / result and a claim refusal; S04 the ACTUAL record_evidence prepare
    response, the ACTUAL apply command (token + idempotency_key, as the service sends it,
    av_staff.py:55), its success response and a MALFORMED refusal; S05 the disposition
    command/response and a refusal captured WHILE the occurrence is still open (PR-5: after
    success, prepare raises NOT_OPEN); the packet response (S02). Every capture and staff
    success is asserted BEFORE the schema module is imported, so on the baseline the staff
    sequences are proven independently of the missing module (PR-1 tokens)."""
    captured: dict[str, Any] = {}
    inst, ref, _p, _rev = s1.setup(install)                       # M run by the payer
    s1.pass_(inst, ref)
    rows = d.q(inst, "SELECT attempt_id::text, result FROM {s}.m05_av_attempts WHERE"
               " appointment_ref = %s AND state = 'settled' ORDER BY created_at LIMIT 1", (ref,))
    assert rows, "no settled attempt"
    attempt_id, captured["inquiry.response"] = str(rows[0][0]), rows[0][1]
    captured["inquiry.request"], _keys = b3.bound(inst, attempt_id)
    stale = d.gw(inst, "m05_av_claim_v3", appointment_ref=ref,
                 question_key=b3.key_of(inst, ref, "M"),
                 context_revision=int(d.current(inst, ref)[1]) + 5, worker=d.W1)
    assert stale["outcome"] == "not_found", stale                 # a non-current revision
    captured["inquiry.refusal"] = stale
    k_n = s1.obligation_key(inst, ref, "N")
    body = s1.answer("participating", provider=s1.PROVIDER)
    prep = c.staff_prepare(inst, ref, k_n, "record_evidence")
    assert prep["outcome"] == "ok" and prep.get("token"), prep
    captured["record_evidence.prepare"] = prep
    idem = str(uuid.uuid4())
    captured["record_evidence.request"] = c.actor_cmd(
        c.ST1, appointment_ref=ref, obligation_key=k_n, action="record_evidence",
        token=prep["token"], body=body, idempotency_key=idem)
    resp = c.staff_apply(inst, ref, k_n, "record_evidence", prep["token"], body, c.ST1, idem)
    assert resp["outcome"] == "ok", resp
    captured["record_evidence.response"] = resp
    bad = s1.apply_(inst, ref, k_n, "record_evidence", s1.contact("other"))
    assert bad["outcome"] == "MALFORMED", bad
    captured["record_evidence.refusal"] = bad
    ref2, k_disp, km = s1.negative_m_fixture_on(inst)
    remaining = {k: "accepted_unresolved" for ks in b3.keys_by_type(inst, ref2).values()
                 for k in ks}
    bad = s1.apply_(inst, ref2, k_disp, "disposition",
                    {"type": "not_a_type", "reason": "x", "remaining": remaining})
    assert bad["outcome"] == "MALFORMED", bad                     # refusal while still open
    captured["disposition.refusal"] = bad
    dbody = {"type": "proceed_clinic_risk", "reason": "patient will self-attest",
             "remaining": remaining}
    prep = c.staff_prepare(inst, ref2, k_disp, "disposition")
    idem2 = str(uuid.uuid4())
    captured["disposition.request"] = c.actor_cmd(
        c.ST1, appointment_ref=ref2, obligation_key=k_disp, action="disposition",
        token=prep["token"], body=dbody, idempotency_key=idem2)
    resp = c.staff_apply(inst, ref2, k_disp, "disposition", prep["token"], dbody, c.ST1, idem2)
    assert resp["outcome"] == "ok", resp
    captured["disposition.response"] = resp
    assert c.code_of(lambda: c.staff_prepare(inst, ref2, k_disp, "disposition")) == "NOT_OPEN"
    captured["packet.response"] = z.packet(inst, ref, k_n)
    # --- the schema module (missing on the baseline) ---
    from haloflow.m05.av_emr import SCHEMAS

    js = _jsonschema()
    for name, payload in captured.items():
        js.Draft202012Validator(SCHEMAS[name]).validate(payload)


# ==================================================================================================
# G — controls
# ==================================================================================================


def test_d3c3_g01_declaration_three_way_same_projection(install: Any) -> None:
    """A. Full declaration canonical digest: Python == JSON file == m05_av_emr_declarations;
    field projection: Python == m05_av_emr_fields; gap register exact."""
    from pathlib import Path

    from haloflow.m05 import av_emr

    inst = d.ready(install)
    py = av_emr.declaration_digest()
    path = Path(av_emr.__file__).resolve().parents[3] / "documentation" / "integrations" / \
        "cgm-emds-simulated-declaration-v1.schema.json"
    file_decl = json.loads(path.read_text())["declaration"]
    assert z.digest(file_decl) == py
    (row,) = d.q(inst, "SELECT digest, document FROM {s}.m05_av_emr_declarations WHERE"
                 " declaration_version = %s", (z.DECLARATION_VERSION,))
    assert row[0] == py and z.digest(row[1]) == py
    fields = d.q(inst, "SELECT entity, field, required FROM {s}.m05_av_emr_fields WHERE"
                 " declaration_version = %s ORDER BY entity, field", (z.DECLARATION_VERSION,))
    expected = sorted((e, f, bool(spec.get("required")))
                      for e, fs in av_emr.DECLARATION["entities"].items()
                      for f, spec in fs["fields"].items())
    assert [tuple(r) for r in fields] == expected
    assert {(e, f) for e, f, _ in expected} == {(e, f) for e, fs in z.DECLARED.items() for f in fs}
    assert tuple(av_emr.DECLARATION["gap_register"]) == z.GAP_REGISTER
    assert av_emr.DECLARATION["writes"] == "none"


def protected_rows(inst: Any, ref: str) -> tuple[Any, ...]:
    """Full ordered rows (identities AND values) of the surfaces D3c-3 must never write."""
    return (z.chart_entries(inst, ref), z.doc_ops(inst, ref), z.doc_items(inst, ref),
            c.work_state(inst, ref),
            d.q(inst, "SELECT item_id::text, state, outcome_code, version FROM"
                " {s}.m05_followup_items ORDER BY item_id"))


def test_d3c3_g02_durable_effects_with_e5_idle(install: Any) -> None:
    """A/B. Representative protected rows are seeded on a SEEDED appointment (E2 settlement
    documented by E5 -> chart entry + permits + doc op; a second event at needs_check -> E5
    item; the B work-state row), then canonical FULL-row digests of the tenant's protected
    surfaces (chart entries/permits tenant-filtered, doc ops, follow-up items, work state,
    dispositions, case events — every column, every appointment) are compared around EVERY
    frozen import path on NEW appointments with E5 idle: creation (pending), insurance
    success, held order before its appointment and its release, order applied, evidence
    applied / replayed / VERSION_CONFLICT / superseded_on_arrival, UNDECLARED_FIELD,
    DEPENDENCY_MISSING, IDENTITY_REBOUND, COVERAGE_UNKNOWN, own-note, evidence_pending. Each
    outcome is asserted. The importer's SQL write set ⊆ the five D3c-3 tables (supplemental).

    Coverage map (Codex red v1r3 review, finding 2): the frozen I cases are ALSO protected in
    place — every import in I01, I01b, I01c, I02, I03, I04, I05, I06 and I07 goes through
    `z.gimp` (full-row digests of every protected surface before/after each call; the I06
    foreign-tenant calls also watch tenant A; I01c's concurrent pairs are guarded as a pair).
    So: absent / inaccessible / pending / failed and both MALFORMED cases (I03); UNDECLARED_FIELD,
    MALFORMED, DECLARATION_VERSION, trace and entity-mismatch refusals and the corrected apply
    (I02); DEPENDENCY_MISSING and its same-byte retry, held and release (I01b); appointment
    updates and insurance unchanged (I01); replay / older / superseded (I04); VERSION_CONFLICT
    (I05); foreign / missing / rebound / coverage mismatch / coverage_replaced and re-bind
    (I06); own-note in clean and stale states (I07). Only E1's own case events may be appended
    by an applied appointment/insurance dispatch, on that appointment, with E1 kinds.

    Populated rows for every guarded I call (v1r5, Codex red v1r4 review, finding 1): before its
    first import, every I case seeds `z.seed_protected_surfaces` in its tenant — a SEPARATE
    protected appointment with chart entries and permits, E5 doc ops (appended and needs_check)
    and the E5 item, an AV work-state row, a disposition and E2 case events; the helper asserts
    each surface non-empty (I01, I01b, I01c directly; I02-I07 through
    `arrange_imported(protect=True)`; I06 seeds BOTH tenants, so the foreign-tenant calls run
    with rows present in the target tenant B and the watched tenant A). The same helper
    initializes the shared chart before the first snapshot (finding 2). PR-9 proves, on the
    actual fixture, that an in-place update of an existing row of any one surface performed for
    one non-answer status only is caught for each of the four statuses."""
    inst, ref, _p = f_mix(install)                                 # seeded protected rows
    z.ensure_sim_chart(inst)
    ev1 = z.settle_e2(inst, ref, "booking")
    to_confirmed(inst, ref, ev1["event_id"])
    ev2 = z.settle_e2(inst, ref, "dayof")
    to_needs_check(inst, ref, ev2["event_id"])
    assert len(z.chart_entries(inst, ref)) == 1 and len(z.doc_items(inst, ref)) == 1
    assert c.work_state(inst, ref)
    snap = z.protected_surface_digests(inst)
    assert all(v for v in snap.values())
    a1, a2, pat = "APT-G02", "APT-G02-LATE", sa.new_id()
    steps: list[tuple[dict[str, Any], str]] = [
        (z.env("order", z.order_fields("ORD-9"), appointment_id=a2, source_id="ORD-9"), "held"),
        (z.env("insurance", z.insurance_fields(f"COV-{a2}"), appointment_id=a2,
               source_id=f"COV-{a2}"), "DEPENDENCY_MISSING"),
        (z.env("appointment", z.appointment_fields(a1, pat, z.now_z(3 * 86400)),
               appointment_id=a1, source_id=a1), "applied"),
        (z.env("insurance", z.insurance_fields(f"COV-{a1}"), appointment_id=a1,
               source_id=f"COV-{a1}"), "applied"),
        (z.env("appointment", z.appointment_fields(a2, sa.new_id(), z.now_z(4 * 86400)),
               appointment_id=a2, source_id=a2), "applied"),             # releases ORD-9
        (z.env("order", z.order_fields("ORD-1"), appointment_id=a1, source_id="ORD-1"),
         "applied"),
        (z.env("order", z.order_fields("ORD-1"), appointment_id=a2, source_id="ORD-1",
               version=2), "IDENTITY_REBOUND"),
        (z.env("eligibility_evidence", z.evidence_fields("EV-1", coverage_id=f"COV-{a1}"),
               appointment_id=a1, source_id="EV-1"), "applied"),
        (z.env("eligibility_evidence", z.evidence_fields("EV-1", coverage_id=f"COV-{a1}"),
               appointment_id=a1, source_id="EV-1"), "replayed"),
        (z.env("eligibility_evidence",
               z.evidence_fields("EV-1", finding="inactive", coverage_id=f"COV-{a1}"),
               appointment_id=a1, source_id="EV-1"), "VERSION_CONFLICT"),
        (z.env("eligibility_evidence", z.evidence_fields("EV-3", coverage_id=f"COV-{a1}"),
               appointment_id=a1, source_id="EV-3", version=2), "applied"),
        (z.env("eligibility_evidence", z.evidence_fields("EV-3", coverage_id=f"COV-{a1}"),
               appointment_id=a1, source_id="EV-3", version=1), "superseded_on_arrival"),
        (z.env("eligibility_evidence", z.evidence_fields("EV-4", coverage_id="COV-OTHER"),
               appointment_id=a1, source_id="EV-4"), "COVERAGE_UNKNOWN"),
        (z.env("insurance", {**z.insurance_fields(f"COV-{a1}"), "zzz": 1},
               appointment_id=a1, source_id=f"COV-{a1}", version=2), "UNDECLARED_FIELD"),
        (z.env("eligibility_evidence", z.evidence_fields("NOTE-1", coverage_id=f"COV-{a1}"),
               appointment_id=a1, source_id="note:x", author="haloflow", marker=z.MARKER),
         "applied"),
        (z.env("eligibility_evidence",
               z.evidence_fields("EV-2", coverage_id=f"COV-{a1}", status="pending",
                                 finding=None), appointment_id=a1, source_id="EV-2"),
         "evidence_pending"),
    ]
    for envelope, expected in steps:
        got = z.imp(inst, envelope)
        assert got["outcome"] == expected, (expected, got)
        assert z.protected_surface_digests(inst) == snap, expected
    ref1 = z.appointment_ref_for(inst, a1)
    assert z.services(inst, z.appointment_ref_for(inst, a2))[1]      # ORD-9 released
    assert len(z.emr_evidence(inst, ref1)) == 2
    (body,) = d.q(inst, "SELECT pg_get_functiondef(p.oid) FROM pg_proc p JOIN pg_namespace n ON"
                  " n.oid = p.pronamespace WHERE n.nspname = %s AND p.proname = %s",
                  (inst.schema, z.IMPORT_FN))[0]
    text = str(body).lower()
    import re
    writes = set(re.findall(r"(?:insert\s+into|update|delete\s+from)\s+[a-z_\.\"]*?(m05_[a-z_]+)",
                            text))
    assert writes <= {"m05_av_emr_imports", "m05_av_emr_attempts", "m05_av_emr_identity",
                      "m05_av_emr_intake", "m05_av_emr_orders"}, writes
    for forbidden in ("m05_el_doc_ops", "sim_chart", "m05_followup_items", "m05_av_work_state"):
        assert forbidden not in text


def test_d3c3_g03a_baseline_registry_targets_215_and_installs(baseline: Any) -> None:
    """CONTROL. The t215 baseline registry installs and records 215 (D3c-2 retained)."""
    inst = d.ready(baseline)
    assert x.installed_target(inst) == z.BASELINE_TARGET
    assert int(z.baseline_registry().target_version) == 215


def test_d3c3_g03b_flag_requires_d3c2_and_targets_218() -> None:
    """A. `include_d3c3` without `include_d3c2` is refused at composition; with it, 218.
    (The byte-identical `pg_dump --schema-only` comparison of the 215 schema with
    include_d3c3=False against the D3c-2 install runs in the green packet with the retained
    D3c-1 and D3c-2 suites, as G02 of D3c-2 did.)"""
    from haloflow.synthetic.composition import build_synthetic_registry

    with pytest.raises(ValueError):
        build_synthetic_registry(**c.E_CHAIN, include_d3a=True, include_d3b=True,
                                 include_d3c=True, include_d3c2=False, include_d3c3=True)
    assert int(z.d3c3_registry().target_version) == z.D3C3_TARGET


def test_d3c3_g04_av_documentation_uses_selection_sql_verbatim(install: Any) -> None:
    """A. The installed helper body contains `selection_sql(schema)` verbatim (with `p_ref`
    restriction) and joins the immutable event row."""
    from haloflow.m05.eligibility_doc_rules import selection_sql

    inst = d.ready(install)
    rows = d.q(inst, "SELECT pg_get_functiondef(p.oid) FROM pg_proc p JOIN pg_namespace n ON"
               " n.oid = p.pronamespace WHERE n.nspname = %s AND p.proname = %s",
               (inst.schema, z.DOC_FN))
    assert rows, f"{z.DOC_FN} is not installed"
    (body,) = rows[0]
    sel = selection_sql(inst.schema)
    core = sel.split(" WHERE ", 1)[1]
    assert core in str(body), "selection predicate must be rendered verbatim"
    assert "m05_el_case_events" in str(body) and "m05_el_doc_ops" in str(body)
    assert "m05_followup_items" in str(body)


def test_d3c3_g05_upgrade_and_permissions(baseline: Any, install_b: Any) -> None:
    """A/B. 215 -> 218 on a live tenant via the M01 lifecycle; runtime holds EXECUTE on the t217
    gateway ONLY and cannot reach the t216 helpers / tables or the t218 helpers directly
    (technical correction accepted by Codex, GREEN v1 review G05: this REPLACES the original
    impossible assertion "runtime cannot call t217"); a staff actor without m05.publish ->
    FORBIDDEN (gateway authorization); tenant
    boundary through the LOOKUP paths: tenant A imports an appointment, tenant B's insurance /
    evidence lookups for A's external id and for an absent id are byte-identical
    DEPENDENCY_MISSING with no effect in A; owner grants as §5."""
    inst = d.ready(baseline)
    assert x.installed_target(inst) == z.BASELINE_TARGET

    def grants_of(i: Any, table: str) -> set[tuple[str, str]]:
        return {(str(r[0]), str(r[1])) for r in d.q(
            i, "SELECT grantee, privilege_type FROM information_schema.role_table_grants"
               " WHERE table_schema = %s AND table_name = %s", (i.schema, table))}
    grants_before = {t: grants_of(inst, t) for t in ("m05_el_doc_ops", "m05_followup_items",
                                                     "m05_el_case_events")}
    z.upgrade_to_d3c3(inst)
    assert x.installed_target(inst) == z.D3C3_TARGET
    (n,) = d.q(inst, "SELECT count(*) FROM {s}.m05_av_emr_declarations")[0]
    assert int(n) == 1
    # GREEN HARNESS CORRECTION (accepted, Codex GREEN v1 review): t217 is the runtime
    # GATEWAY - `imp` itself calls it
    # as haloflow_runtime (`sa.call`), and the test login INHERITS haloflow_runtime, so "runtime
    # cannot call t217" contradicts every import row. The direct paths that must be closed to
    # runtime are the t216 owner helpers and tables (and t218, below); runtime's only t217
    # privilege is EXECUTE on the gateway itself.
    assert d.q(inst, "SELECT has_function_privilege('haloflow_runtime', %s, 'EXECUTE'),"
               " has_function_privilege('haloflow_runtime', %s, 'EXECUTE'),"
               " has_table_privilege('haloflow_runtime', %s, 'SELECT')",
               (f"{inst.schema}.{z.IMPORT_FN}(jsonb)", f"{inst.schema}.av_emr_validate(jsonb)",
                f"{inst.schema}.m05_av_emr_imports")) == [(True, False, False)]
    with psycopg.connect(inst.ids.logins[sa.RUNTIME], autocommit=True) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(f"SELECT {inst.schema}.av_emr_validate('{{}}'::jsonb)")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(f"SELECT count(*) FROM {inst.schema}.m05_av_emr_imports")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(f"SELECT * FROM {inst.schema}.{z.DOC_FN}(gen_random_uuid())")
    d.set_policy(inst, c.policy_bundle(("M",)))
    assert d.outcome(routing_m_only(inst)) == "applied"
    c.seed_staff(inst)
    aid = "APT-G05"
    e = z.env("appointment", z.appointment_fields(aid, sa.new_id(), z.now_z(3 * 86400)),
              appointment_id=aid, source_id=aid)
    assert z.imp_code(inst, e, actor=c.ST1) == "FORBIDDEN"          # staff: no m05.publish
    assert z.attempts(inst) == []                                   # authorization before audit
    ref_a, _pa = z.import_appointment(inst, aid)
    snap_a = (z.ledger(inst), z.attempts(inst), z.el_coverage(inst, ref_a))
    inst_b = d.ready(install_b)
    for entity, fields, sid in (("insurance", z.insurance_fields("COV-7"), "COV-7"),
                                ("eligibility_evidence", z.evidence_fields("EV-7"), "EV-7")):
        got_known = z.imp(inst_b, z.env(entity, fields, appointment_id=aid, source_id=sid))
        got_absent = z.imp(inst_b, z.env(entity, fields, appointment_id="APT-NOPE",
                                         source_id=sid))
        assert got_known == got_absent and got_known["outcome"] == "DEPENDENCY_MISSING", (
            entity, got_known, got_absent)
    assert (z.ledger(inst), z.attempts(inst), z.el_coverage(inst, ref_a)) == snap_a
    assert z.ledger(inst_b) == []
    # exact grants: the upgrade adds nothing to the owner's privileges on E5's / the item tables
    assert grants_of(inst, "m05_el_doc_ops") == grants_before["m05_el_doc_ops"]
    assert grants_of(inst, "m05_followup_items") == grants_before["m05_followup_items"]
    assert grants_of(inst, "m05_el_case_events") == grants_before["m05_el_case_events"]
    assert "SELECT" in {g for _r, g in grants_of(inst, "m05_followup_items")
                        if _r == "haloflow_m05_owner"}
