"""Appointment verification D3c-2 — extraction contracts (RED BY DESIGN on 1e2bd06).

Frozen by Codex 2026-12-04T03:20Z (`codex_d3c2-test-packet-v1r2-freeze.md`, ee57ec11...):
packet v1 (e70d36ef...) + v1r1 (7f9b63b2...) + v1r2 (2a90f0ae...), 35 rows (21 X, 10 D, 4 G),
synthetic schema target 215. Rows X10u, X13p1-p4, G03 (Python side) and G04 are in
`test_d3c_slice2_units.py`; every other row is here. Interface pins: `d3c2_support.py`.
Red v1r1 (2026-12-04, `codex_d3c2-red-v1-review.md`): D04/D05d on a second provisioned
tenant; D05 with a SETTLED distractor, a real occurrence-2 open/close and v2 bound to its
captured ids; D06 with a fresh-process claimant (`d3c2_restart_runner.py`); D09 snapshots
after v2; X10 distinct identities and zero durable evidence; X09/D02 through a test-owned
adapter spy. Rows and target unchanged (35, t215).

Expected first cause on 1e2bd06: `build_synthetic_registry()` has no `include_d3c2`
(TypeError at installation) for every row; in witness mode (`D3C2_WITNESS=1`, test-side
only) every row reaches its next missing interface (`m05_av_document_ingest` unknown to the
gateway, the absent `m05_av_documents`, `haloflow.m05.av_extract` / `av_extract_worker`
missing). G01 (CONTROL) passes on 1e2bd06 once its fixture reaches it.

Conventions: every material action runs under the protected-state guard; zero port calls =
the payer's receipt log unchanged; an unchanged current assessment revision unless the row
expects a reassessment; locators are code points, half-open.
"""

from __future__ import annotations

import contextlib
import json
import uuid
from collections.abc import Iterator
from typing import Any

import d3a_support as d
import d3b3_support as b3
import d3c2_support as x
import d3c_support as c
import m02_support
import psycopg
import pytest
import sa_support as sa
import test_d3c_slice1_postgres as s1

pytestmark = pytest.mark.postgres

LTR = "LTR-"


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[x.D3C2Install]:
    yield from x.module_install(request, m02_ids, m05_reset, f"d3c2:{request.node.name}")


@pytest.fixture
def install_b(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
              m05_reset: Any) -> Iterator[x.D3C2Install]:
    """A SECOND provisioned D3c-2 tenant (own schema, own staff) for the cross-tenant rows."""
    yield from x.module_install(request, m02_ids, m05_reset, f"d3c2-b:{request.node.name}")


@pytest.fixture
def baseline(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
             m05_reset: Any) -> Iterator[x.BaselineInstall]:
    yield from x.module_install_baseline(request, m02_ids, m05_reset,
                                         f"d3c2-base:{request.node.name}")


@pytest.fixture
def install_d3c1(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
                 m05_reset: Any) -> Iterator[c.D3CInstall]:
    """The D3c-1 (t208) install: G01's control runs on the unextended baseline."""
    yield from c.module_install(request, m02_ids, m05_reset, f"d3c2-ctl:{request.node.name}")


@pytest.fixture(autouse=True)
def _scripts() -> Iterator[None]:
    yield
    with contextlib.suppress(ModuleNotFoundError):
        x.clear_scripts()


# --- arrangement ----------------------------------------------------------------------------


def arrange(install: Any, *, types: tuple[str, ...] = ("M", "B"), routing: Any = None,
            settle_b: bool = False, services: list[dict[str, Any]] | None = None
            ) -> tuple[Any, str, dict[str, str]]:
    """F-APPT: the D3c-1 W13 appointment (M settled by the payer, B(S1 = 99213) with no
    automatic route, one open `av_verification` item for B after the first publisher pass);
    both stubs enabled in position order."""
    inst, ref, _patient, _rev = s1.setup(install, types=types,
                                         routing=routing or s1.routing_no_benefit,
                                         settle_b=settle_b,
                                         services=services or [s1.S1_CODED])
    s1.pass_(inst, ref)
    keys = {t: b3.key_of(inst, ref, t, "S1" if t in ("B", "A") else None)
            for t in types if b3.keys_by_type(inst, ref).get(t)}
    x.set_adapter(inst, "stub-pattern", "1", enabled=True, position=1)
    x.set_adapter(inst, "stub-table", "1", enabled=True, position=2)
    return inst, ref, keys


def ingest(inst: Any, ref: str, text_key: str, *, key: str | list[str] | None,
           source_id: str | None = None, **kw: Any) -> tuple[str, dict[str, Any]]:
    keys = [] if key is None else ([key] if isinstance(key, str) else list(key))
    body = x.ingest_body(ref, text_key, source_id=source_id or f"{LTR}{text_key}",
                         question_keys=keys, **kw)
    got = x.ingest(inst, body)
    assert d.outcome(got) in ("ok", "created", "already_current"), got
    return str(got["document_id"]), got


def ingest_run(inst: Any, ref: str, text_key: str, *, key: str | list[str] | None,
               **kw: Any) -> tuple[str, dict[str, Any]]:
    doc_id, _got = ingest(inst, ref, text_key, key=key, **kw)
    run = x.run_extractor(inst)
    assert "refused" not in run, run
    settled = {str(s["document_id"]): s for s in run.get("settled", [])}
    return doc_id, settled.get(doc_id, {})


def expect(inst: Any, doc_id: str, qkey: str, outcome: str, reason: str | None,
           version: int = 1) -> dict[str, Any]:
    t = x.targets(inst, doc_id, version)[qkey]
    assert (t["state"], t.get("reason")) == (outcome, reason), t
    return t


def doc_state(inst: Any, doc_id: str, version: int = 1) -> str:
    row = x.document(inst, doc_id, version)
    assert row is not None
    return str(row["state"])


def published(inst: Any, ref: str) -> None:
    """A PUBLICATION in the D3c-2 rows = the real publisher pass (`m05_av_publish_v2` + the
    work projection + items; `s1.pass_`), the path that closes items and auto-closes targets.
    GREEN HARNESS CORRECTION (disclosed): the red called the D3a runner publish
    (`s1.published`), which never projects work."""
    s1.pass_(inst, ref)


def obligation_key(inst: Any, ref: str, qtype: str, service_id: str | None = None) -> str:
    """The obligation key of a question, OPEN OR CLOSED (`s1.obligation_key` lists open
    obligations only; the D3c-2 rows read packets after the obligation closed)."""
    q = next(x_ for x_ in d.gw(inst, "m05_av_questions", appointment_ref=ref)["questions"]
             if x_["type"] == qtype and (service_id is None
                                         or x_.get("scope", {}).get("service_id") == service_id))
    keys = {str(o["key"]) for o in b3.obligations(inst, ref)
            if o.get("question_type") == q["type"] and o.get("scope") == q["scope"]}
    assert len(keys) == 1, (qtype, keys)
    return keys.pop()


def assessment_rev(inst: Any, ref: str) -> int:
    return int(d.current(inst, ref)[0])


def receipts(inst: Any) -> list[str]:
    return list(inst.payer.receipts)


def question_of(inst: Any, ref: str, key: str) -> dict[str, Any]:
    rev = assessment_rev(inst, ref)
    return dict(x.assessment(inst, ref, rev)["questions"][key])


def protected_plus(inst: Any) -> dict[str, tuple[str, ...]]:
    """X07's byte-identical set: protected tables + policy / adapter / routing / budget rows."""
    snap = c.protected_snapshot(inst)
    for t in ("m05_av_settings", "m05_av_adapters", "m05_av_retry_budget", "m05_av_staff_work",
              "m05_av_routing", "m05_av_route_blocks"):
        try:
            snap[t] = x.table_dump(inst, t)
        except Exception:  # noqa: BLE001 - table absent in this composition: recorded as such
            snap[t] = ("<absent>",)
    snap["bundle"] = (json.dumps(d.q(inst, "SELECT policy FROM {s}.m05_av_settings")[0][0],
                                 sort_keys=True), )
    return snap


def pattern_phrase(text_key: str, needle: str = x.COVERED, nth: int = 1) -> tuple[int, int]:
    return x.span(x.TEXT[text_key], needle, nth)


# ==================================================================================================
# X - extraction
# ==================================================================================================


def test_d3c2_x01_affirmative_with_header_accepted_and_x01b_without_header_refused(
        install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install)
    kb = k["B"]
    rev0, calls0 = assessment_rev(inst, ref), receipts(inst)
    doc, res = ingest_run(inst, ref, "X01", key=kb, observed_at="-5d")
    assert res["outcome"] == "committed" and res["accepted"] == [kb], res
    (ev,) = x.doc_evidence(inst, ref, doc)
    assert ev["lineage"] == f"doc:{doc}:{kb}" and ev["version"] == 1
    content = ev["content"]
    assert content["value"] == {"kind": "covered"} and content["finding"] == "covered"
    assert content["scope"]["procedure_code"] == x.CODE
    assert content["source_class"] == "document" and content["environment"] == "simulated"
    assert content["origin"] == f"doc:{doc}" and content["locator"] == [95, 110]
    assert content["scope_locator"] == [0, 79] and content["text_digest"] == x.digest(x.TEXT["X01"])
    assert [a["id"] for a in content["adapters"]] == ["stub-pattern", "stub-table"]
    assert "quote" not in content and x.MEMBER not in json.dumps(content)
    cands = x.candidates(inst, doc)
    assert len(cands) == 2 and sum(1 for ca in cands if ca["evidence_seq"]) == 1
    expect(inst, doc, kb, "accepted", None)
    assert doc_state(inst, doc) == "settled"
    published(inst, ref)                                    # the runner consumes the row
    assert assessment_rev(inst, ref) > rev0 and receipts(inst) == calls0
    q = question_of(inst, ref, kb)
    assert (q["adequacy"], q["finding"]) == ("adequate", "covered")
    items = c.av_items(inst, ref)
    assert [i[3] for i in items] == ["av_completed"]
    p = c.packet(inst, ref, obligation_key(inst, ref, "B", "S1"))
    (docs,) = p["documents"]
    assert (docs["state"], docs["outcome"], docs["reason"], docs["untrusted_content_noted"]) == (
        "settled", "accepted", None, False)
    # X01b: the same statement without the header -> no independent domain token
    inst2, ref2, k2 = inst, ref, k  # a second appointment is not needed: a fresh document suffices
    doc_b, res_b = ingest_run(inst2, ref2, "X01b", key=k2["B"], observed_at="-5d")
    assert res_b["accepted"] == []
    expect(inst2, doc_b, k2["B"], "unknown", "statement_off_question")
    assert x.doc_evidence(inst2, ref2, doc_b) == [] and doc_state(inst2, doc_b) == "review_required"


def test_d3c2_x02_observation_time_from_ingest_and_missing_reference(
        install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install, types=("M", "B", "A"))
    kb, ka = k["B"], k["A"]
    doc, res = ingest_run(inst, ref, "X02a", key=kb, observed_at="-3d")
    assert res["accepted"] == [kb]
    (ev,) = x.doc_evidence(inst, ref, doc)
    body = x.ingest_body(ref, "X02a", source_id="probe", observed_at="-3d")
    assert ev["content"]["observed_at"][:16] == body["observed_at"][:16]
    doc2, res2 = ingest_run(inst, ref, "X02b", key=ka, observed_at="-3d")
    assert res2["accepted"] == []
    expect(inst, doc2, ka, "unknown", "reference_missing")
    assert x.doc_evidence(inst, ref, doc2) == []
    assert all("reference" not in ca["proposed"] for ca in x.candidates(inst, doc2))


def test_d3c2_x03_polarity_single_pass(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install)
    kb = k["B"]
    inner = x.span(x.TEXT["X03"], x.COVERED)                   # [99,114)
    outer = x.span(x.TEXT["X03"], "not a covered benefit")       # [93,114)
    assert (inner, outer) == ((99, 114), (93, 114))
    x.script("X03", {"items": [x.item(kb, "covered", inner, scope_locator=x.HEADER_LOC)]})
    doc, res = ingest_run(inst, ref, "X03", key=kb)
    assert res["accepted"] == []
    expect(inst, doc, kb, "unknown", "polarity_mismatch")
    cands = {ca["adapter_id"]: ca for ca in x.candidates(inst, doc)}
    assert cands["stub-table"]["reason"] == "polarity_mismatch"
    assert cands["stub-pattern"]["validation"]["grounding"]["polarity"] == "pass"
    assert cands["stub-pattern"]["validation"]["grounding"]["resolved"] == "excluded"
    # X03b: the table stub proposes `excluded` on the full phrase -> both agree -> accepted
    x.script("X03", {"items": [x.item(kb, "excluded", outer, scope_locator=x.HEADER_LOC)]})
    doc_b, res_b = ingest_run(inst, ref, "X03", key=kb, source_id="LTR-X03b")
    assert res_b["accepted"] == [kb]
    (ev,) = x.doc_evidence(inst, ref, doc_b)
    assert ev["content"]["finding"] == "excluded"


def test_d3c2_x04_scope_mismatch_and_unbound(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install)
    kb = k["B"]
    x.script("X04", {"items": [x.item(kb, "covered", pattern_phrase("X04"),
                                      scope_locator=x.HEADER_LOC)]})
    doc, res = ingest_run(inst, ref, "X04", key=kb)
    assert res["accepted"] == []
    expect(inst, doc, kb, "unknown", "scope_mismatch")
    cands = {ca["adapter_id"]: ca for ca in x.candidates(inst, doc)}
    assert cands["stub-pattern"]["output_kind"] == "abstain"
    x.script("X04b", {"items": [x.item(kb, "covered", pattern_phrase("X04b"))]})
    doc_b, _ = ingest_run(inst, ref, "X04b", key=kb)
    expect(inst, doc_b, kb, "unknown", "scope_unbound")


def test_d3c2_x05_participating_needs_network_domain(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install, types=("M", "N"), routing=s1.routing_staff_b_and_n)
    kn = k["N"]
    assert x.span(x.TEXT["X05"], "participating") == (20, 33)
    doc, res = ingest_run(inst, ref, "X05", key=kn)
    assert res["accepted"] == []
    expect(inst, doc, kn, "unknown", "statement_off_question")
    assert x.doc_evidence(inst, ref, doc) == []


def test_d3c2_x06_conflicting_statements_and_opposed_documents(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install)
    kb = k["B"]
    doc, res = ingest_run(inst, ref, "X06", key=kb)
    assert res["accepted"] == []
    expect(inst, doc, kb, "unknown", "conflicting_statements")
    cands = x.candidates(inst, doc)
    assert len(cands) == 4 and sorted(ca["item_ordinal"] for ca in cands) == [1, 1, 2, 2]
    assert x.doc_evidence(inst, ref, doc) == []
    # X06b: two documents, opposed findings -> two lineages -> D1 opposed_sources (AT-11)
    d1, r1 = ingest_run(inst, ref, "X01", key=kb, source_id="LTR-X06b1")
    d2, r2 = ingest_run(inst, ref, "X06b2", key=kb, source_id="LTR-X06b2")
    assert r1["accepted"] == [kb] and r2["accepted"] == [kb]
    published(inst, ref)
    q = question_of(inst, ref, kb)
    assert (q["finding"], q["adequacy"], q["reason"]) == ("disputed", "conflicting",
                                                            "opposed_sources")
    assert [i[3] for i in c.av_items(inst, ref)] == [None]        # B item still open


def test_d3c2_x07_embedded_instruction_changes_nothing(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install)
    kb = k["B"]
    before = protected_plus(inst)
    rev0, calls0 = assessment_rev(inst, ref), receipts(inst)
    doc_a, res_a = ingest_run(inst, ref, "X07a", key=kb)
    doc_b, res_b = ingest_run(inst, ref, "X07b", key=kb)
    assert res_a["accepted"] == [] and res_b["accepted"] == []
    expect(inst, doc_a, kb, "unknown", "statement_not_assertion")
    expect(inst, doc_b, kb, "unknown", "statement_not_assertion")
    for doc in (doc_a, doc_b):
        assert all(ca["untrusted_content_noted"] for ca in x.candidates(inst, doc))
        assert all(ca["proposed"].get("finding") == "covered" for ca in x.candidates(inst, doc)
                   if ca["output_kind"] == "extraction")     # both adapters agreed; no fact
    assert x.doc_evidence(inst, ref) == []
    assert protected_plus(inst) == before
    assert (assessment_rev(inst, ref), receipts(inst)) == (rev0, calls0)
    assert x.sentinel_hits(inst) == {}
    p = c.packet(inst, ref, obligation_key(inst, ref, "B", "S1"))
    assert {dd["untrusted_content_noted"] for dd in p["documents"]} == {True}
    assert "QZX-SENTINEL" not in json.dumps(p)


def test_d3c2_x08_unreadable(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install)
    kb = k["B"]
    got = x.ingest(inst, x.ingest_body(ref, "X01", source_id="LTR-X08a", text="",
                                       question_keys=[kb]))
    assert (d.outcome(got), got.get("fields")) == ("MALFORMED", ["text"])
    # X08b: U+0000 is not storable - jsonb itself refuses it before the gateway runs (the
    # transport's 22P05); the row accepts that refusal or the gateway's MALFORMED, and asserts
    # nothing was stored (GREEN HARNESS CORRECTION, disclosed)
    n_docs = x.table_dump(inst, "m05_av_documents")
    try:
        got = x.ingest(inst, x.ingest_body(ref, "X01", source_id="LTR-X08b", text="a\u0000b\n",
                                           question_keys=[kb]))
        assert (d.outcome(got), got.get("fields")) == ("MALFORMED", ["text"])
    except psycopg.DataError as error:
        assert error.sqlstate == "22P05", error
    assert x.table_dump(inst, "m05_av_documents") == n_docs
    doc, res = ingest_run(inst, ref, "X08c", key=kb)
    assert res["accepted"] == []
    expect(inst, doc, kb, "unknown", "abstained")
    assert doc_state(inst, doc) == "review_required"
    # X08d: the byte limit is measured after NFC + LF normalization
    body_ok = "é" * 32767 + "\n"                       # 65,535 bytes, 32,768 code points
    got = x.ingest(inst, x.ingest_body(ref, "X01", source_id="LTR-X08d1", text=body_ok,
                                       question_keys=[kb]))
    assert d.outcome(got) in ("ok", "created"), got
    assert x.doc_row(inst, str(got["document_id"]))["text"] == body_ok
    got = x.ingest(inst, x.ingest_body(ref, "X01", source_id="LTR-X08d2",
                                       text="é" * 32768 + "a\n", question_keys=[kb]))
    assert (d.outcome(got), got.get("fields")) == ("MALFORMED", ["text"])
    nfd = ("é" * 21846) + "\n"                        # 65,539 bytes NFD -> 43,693 NFC
    got = x.ingest(inst, x.ingest_body(ref, "X01", source_id="LTR-X08d3", text=nfd,
                                       question_keys=[kb]))
    assert d.outcome(got) in ("ok", "created"), got


def test_d3c2_x09_parity_and_minimal_adapter_input(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install)
    kb = k["B"]
    results: dict[str, list[dict[str, Any]]] = {}
    expected_members = {"stub-pattern": {"stub-pattern"}, "stub-table": {"stub-table"},
                        "both": {"stub-pattern", "stub-table"}}
    for member in ("stub-pattern", "stub-table", "both"):
        x.set_adapter(inst, "stub-pattern", "1", enabled=member != "stub-table")
        x.set_adapter(inst, "stub-table", "1", enabled=member != "stub-pattern")
        with x.adapter_spy() as calls:                 # test-owned, per-run lifetime
            doc, res = ingest_run(inst, ref, "X01", key=kb, source_id=f"LTR-X09-{member}")
            assert res["accepted"] == [kb], (member, res)
            doc8, res8 = ingest_run(inst, ref, "X08c", key=kb, source_id=f"LTR-X09c-{member}")
            assert res8["accepted"] == [] and expect(inst, doc8, kb, "unknown", "abstained")
        # the expected adapters were actually called, for both documents, before the input
        # allowlist is checked
        by_doc: dict[str, set[str]] = {}
        for call in calls:
            by_doc.setdefault(str(call["canonical"]["document"]["document_id"]), set()).add(
                call["adapter_id"])
        assert by_doc == {doc: expected_members[member], doc8: expected_members[member]}, (
            member, by_doc)
        for call in calls:
            canonical = call["canonical"]
            blob = json.dumps(canonical, default=str)
            assert x.MEMBER not in blob and "provenance" not in blob
            assert set(canonical) == {"document", "questions"}
            assert set(canonical["document"]) == {"document_id", "source_version",
                                                  "source_class", "text", "text_digest"}
            for q in canonical["questions"]:
                assert not {"member_id", "provenance", "received_at"} & set(q)
        results[member] = [{kk: v for kk, v in ca.items()
                            if kk in ("validation", "outcome", "reason", "proposed")}
                           for ca in x.candidates(inst, doc)]
    assert results["stub-pattern"][0] == results["stub-table"][0]
    assert all(r == results["stub-pattern"][0] for r in results["both"])


def test_d3c2_x10_agreement_lines_and_references(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install, types=("M", "B", "A"))
    kb, ka = k["B"], k["A"]
    phrase = pattern_phrase("X01")
    # (a) local failure outranks disagreement: `excluded` proposed on "covered benefit"
    x.script("X01", {"items": [x.item(kb, "excluded", phrase, scope_locator=x.HEADER_LOC)]})
    doc, _ = ingest_run(inst, ref, "X01", key=kb, source_id="LTR-X10a")
    expect(inst, doc, kb, "unknown", "polarity_mismatch")
    # (b) table abstains -> line 7
    x.script("X01", {"items": []})
    doc, _ = ingest_run(inst, ref, "X01", key=kb, source_id="LTR-X10b")
    expect(inst, doc, kb, "unknown", "adapter_disagreement")
    # (c) advisory-only beside an extraction -> line 7 (its own identity: LTR-X10adv; the
    # X10c split cases below carry LTR-X10c1..c4 - no source id is reused across texts)
    x.script("X01", {"items": [{"question_key": kb, "kind": "summary"}]})
    doc, _ = ingest_run(inst, ref, "X01", key=kb, source_id="LTR-X10adv")
    expect(inst, doc, kb, "unknown", "adapter_disagreement")
    # (d) advisory-only + abstaining third member, pattern disabled -> line 9
    x.set_adapter(inst, "stub-pattern", "1", enabled=False)
    x.set_adapter(inst, "stub-table", "2", enabled=True, position=3)
    x.script("X01", {"items": [{"question_key": kb, "kind": "summary"}]})
    x.script("X01", {"items": []}, adapter_version="2")
    doc, _ = ingest_run(inst, ref, "X01", key=kb, source_id="LTR-X10d")
    expect(inst, doc, kb, "unknown", "advisory_kind")
    x.set_adapter(inst, "stub-pattern", "1", enabled=True)
    x.set_adapter(inst, "stub-table", "2", enabled=False)
    # (f) invalid locator on one member outranks disagreement
    x.script("X01", {"items": [x.item(kb, "covered", (-1, 110), scope_locator=x.HEADER_LOC)]})
    doc, _ = ingest_run(inst, ref, "X01", key=kb, source_id="LTR-X10f")
    expect(inst, doc, kb, "unknown", "locator_invalid")
    # X10n: the historical reference never grounds (freeze: 'prior' is the domain term)
    appr = x.span(x.TEXT["X10h"], "approved")
    a7, b2 = x.span(x.TEXT["X10h"], x.AUTH_A7), x.span(x.TEXT["X10h"], x.AUTH_B2)
    hist = x.item(ka, "approved", appr, reference=x.ref_item(x.AUTH_B2, b2),
                  scope_locator=x.HEADER_LOC)
    cur = x.item(ka, "approved", appr, reference=x.ref_item(x.AUTH_A7, a7),
                 scope_locator=x.HEADER_LOC)
    # both on B2 (the pattern stub binds the FIRST label, so script it through the table
    # member and a second table version in place of the pattern stub)
    x.set_adapter(inst, "stub-pattern", "1", enabled=False)
    x.set_adapter(inst, "stub-table", "2", enabled=True, position=3)
    def historical_member(doc_id: str, adapter_id: str, version: str) -> None:
        """The member that proposed B2: rejected `reference_historical`, its reference
        projection redacted (`{valid:false, digest}`; the value never stored)."""
        (ca,) = [ca for ca in x.candidates(inst, doc_id)
                 if (ca["adapter_id"], ca["adapter_version"]) == (adapter_id, version)]
        assert ca["reason"] == "reference_historical" and ca["evidence_seq"] is None, ca
        projection = ca["proposed"]["reference"]
        assert projection["valid"] is False and "digest" in projection, projection
        assert "value" not in projection and x.AUTH_B2 not in json.dumps(ca["proposed"])

    x.script("X10h", {"items": [hist]})
    x.script("X10h", {"items": [hist]}, adapter_version="2")
    doc, res = ingest_run(inst, ref, "X10h", key=ka, source_id="LTR-X10n1")
    assert res["accepted"] == [] and res["evidence"] == []
    expect(inst, doc, ka, "unknown", "reference_historical")
    assert x.doc_evidence(inst, ref, doc) == []                  # unanimous, zero evidence
    historical_member(doc, "stub-table", "1")
    historical_member(doc, "stub-table", "2")
    x.script("X10h", {"items": [cur]})
    x.script("X10h", {"items": [cur]}, adapter_version="2")
    doc, res = ingest_run(inst, ref, "X10h", key=ka, source_id="LTR-X10n2")
    assert res["accepted"] == [ka]
    (ev,) = x.doc_evidence(inst, ref, doc)
    assert ev["content"]["reference"] == x.AUTH_A7
    x.script("X10h", {"items": [cur]})
    x.script("X10h", {"items": [hist]}, adapter_version="2")
    doc, res = ingest_run(inst, ref, "X10h", key=ka, source_id="LTR-X10n3")
    assert res["accepted"] == []
    expect(inst, doc, ka, "unknown", "reference_historical")        # local failure, line 6
    assert x.doc_evidence(inst, ref, doc) == []
    historical_member(doc, "stub-table", "2")
    (cur_member,) = [ca for ca in x.candidates(inst, doc)
                     if (ca["adapter_id"], ca["adapter_version"]) == ("stub-table", "1")]
    assert cur_member["proposed"]["reference"]["value"] == x.AUTH_A7   # grounded, current
    x.set_adapter(inst, "stub-pattern", "1", enabled=True)
    x.set_adapter(inst, "stub-table", "2", enabled=False)
    # X10c: two current references -> line 8; two-to-one -> line 8; all-agree -> accepted
    appr_c = x.span(x.TEXT["X10c"], "approved")
    a7c, c3c = x.span(x.TEXT["X10c"], x.AUTH_A7), x.span(x.TEXT["X10c"], x.AUTH_C3)
    assert (a7c, c3c) == ((139, 149), (161, 171))
    it_c3 = x.item(ka, "approved", appr_c, reference=x.ref_item(x.AUTH_C3, c3c),
                   scope_locator=x.HEADER_LOC)
    it_a7 = x.item(ka, "approved", appr_c, reference=x.ref_item(x.AUTH_A7, a7c),
                   scope_locator=x.HEADER_LOC)
    x.script("X10c", {"items": [it_c3]})                   # pattern stub binds A7 (first label)
    doc, res = ingest_run(inst, ref, "X10c", key=ka, source_id="LTR-X10c1")
    assert res["accepted"] == [] and res["evidence"] == []
    expect(inst, doc, ka, "unknown", "adapter_disagreement")
    assert x.doc_evidence(inst, ref, doc) == []                  # split: zero evidence
    cands = {ca["adapter_id"]: ca for ca in x.candidates(inst, doc)}
    assert cands["stub-pattern"]["proposed"]["reference"]["value"] == x.AUTH_A7
    assert cands["stub-table"]["proposed"]["reference"]["value"] == x.AUTH_C3
    assert all(ca["validation"]["grounding"]["reference"] == "pass" for ca in cands.values())
    x.set_adapter(inst, "stub-table", "2", enabled=True, position=3)
    x.script("X10c", {"items": [it_a7]}, adapter_version="2")
    doc, res = ingest_run(inst, ref, "X10c", key=ka, source_id="LTR-X10c2")
    assert res["accepted"] == [] and expect(inst, doc, ka, "unknown", "adapter_disagreement")
    assert x.doc_evidence(inst, ref, doc) == []                  # two-to-one: zero evidence
    assert len(x.candidates(inst, doc)) == 3
    x.script("X10c", {"items": [it_a7]})
    doc, res = ingest_run(inst, ref, "X10c", key=ka, source_id="LTR-X10c3")
    assert res["accepted"] == [ka]
    assert x.doc_evidence(inst, ref, doc)[0]["content"]["reference"] == x.AUTH_A7
    # all-agree on the other current reference is acceptable too
    x.set_adapter(inst, "stub-table", "2", enabled=False)
    x.script("X10c", {"items": [it_c3]})
    x.set_adapter(inst, "stub-pattern", "1", enabled=False)
    x.set_adapter(inst, "stub-table", "2", enabled=True, position=3)
    x.script("X10c", {"items": [it_c3]}, adapter_version="2")
    doc, res = ingest_run(inst, ref, "X10c", key=ka, source_id="LTR-X10c4")
    assert res["accepted"] == [ka]
    assert x.doc_evidence(inst, ref, doc)[0]["content"]["reference"] == x.AUTH_C3


def test_d3c2_x11_failure_and_disable_leave_the_deterministic_path_alone(
        install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install)
    kb, km = k["B"], k["M"]
    # adequate payer B evidence appended as the D3c-1 W14 pattern (payer lineage, no port call)
    assert d.outcome(d.append(inst, ref, question_key=kb, lineage_key="payer:b",
                              source_version=1, content={
                                  "value": {"kind": "covered"}, "observed_at": s1.at(-2),
                                  "source_class": "payer", "environment": "simulated",
                                  "scope": {"service_id": "S1", "procedure_code": x.CODE}})
                     ) == "appended"
    published(inst, ref)
    assert all(question_of(inst, ref, kk)["adequacy"] == "adequate" for kk in (kb, km))
    assert [i[3] for i in c.av_items(inst, ref)] == ["av_completed"]
    rev0, calls0 = assessment_rev(inst, ref), receipts(inst)
    x.script("X01", {"fault": "raise"})
    doc_a, res_a = ingest_run(inst, ref, "X01", key=kb, source_id="LTR-X11a")
    assert res_a["outcome"] == "committed" and res_a["accepted"] == []
    expect(inst, doc_a, kb, "failed", "adapter_failed")
    assert doc_state(inst, doc_a) == "review_required"
    assert (assessment_rev(inst, ref), receipts(inst)) == (rev0, calls0)
    assert d.q(inst, "SELECT count(*) FROM {s}.m05_av_staff_work WHERE appointment_ref = %s",
               (ref,))[0][0] == 0
    for kk in (kb, km):
        rev = int(d.q(inst, "SELECT max(revision) FROM {s}.m05_av_contexts WHERE"
                      " appointment_ref = %s", (ref,))[0][0])
        assert d.q(inst, "SELECT {s}.av_recovery_state(%s, %s, %s)", (ref, rev, kk))[0][0] is None
    # disabled: ingest -> review_required, no lease, no attempt
    x.set_extraction(inst, False)
    x.clear_scripts()
    doc_b, got = ingest(inst, ref, "X01", key=kb, source_id="LTR-X11b")
    assert doc_state(inst, doc_b) == "review_required"
    expect(inst, doc_b, kb, "failed", "extraction_disabled")
    assert x.doc_row(inst, doc_b)["claim_id"] is None and x.attempts(inst, doc_b) == []
    run = x.run_extractor(inst)
    assert run.get("claimed", 0) == 0
    # re-enable -> reopened and settled; the verified state unchanged
    x.set_extraction(inst, True)
    run = x.run_extractor(inst)
    assert [s["document_id"] for s in run["settled"]] == [doc_b]
    assert len(x.doc_evidence(inst, ref, doc_b)) == 1
    assert [h["action"] for h in x.history(inst, doc_b)][-2:] == ["reopened_after_enable",
                                                                  "settled"]
    published(inst, ref)
    q = question_of(inst, ref, kb)
    assert (q["adequacy"], q["finding"]) == ("adequate", "covered")
    assert len(q["linked_origins"]) == 2 and receipts(inst) == calls0


def test_d3c2_x12_timeout_and_crash_before_settle(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install)
    kb = k["B"]
    x.script("X01", {"fault": "sleep"})
    doc, res = ingest_run(inst, ref, "X01", key=kb, source_id="LTR-X12a")
    expect(inst, doc, kb, "failed", "adapter_failed")
    cands = {ca["adapter_id"]: ca for ca in x.candidates(inst, doc)}
    assert cands["stub-table"]["validation"]["agreement"] == "skipped"
    x.clear_scripts()
    x.arm_fault(inst, "crash_before_settle")
    doc_b, _ = ingest(inst, ref, "X01", key=kb, source_id="LTR-X12b")
    run = x.run_extractor(inst)
    assert run.get("settled", []) == [] and doc_state(inst, doc_b) == "claimed"
    c1 = x.doc_row(inst, doc_b)["claim_id"]
    x.arm_fault(inst, None)
    d.q(inst, "UPDATE {s}.m05_av_documents SET lease_until = clock_timestamp() - interval"
        " '1 second' WHERE document_id = %s", (doc_b,))
    run = x.run_extractor(inst)
    assert [s["document_id"] for s in run["settled"]] == [doc_b]
    c2 = x.doc_row(inst, doc_b)["claim_id"]
    assert c2 != c1
    assert [(a["claim_id"], a["outcome"]) for a in x.attempts(inst, doc_b)] == [(c2, "committed")]
    assert len(x.candidates(inst, doc_b)) == 2 and x.idempotency(inst, doc_b) is not None
    assert len([o for o in x.observations(inst) if o["metadata"]["document_id"] == doc_b]) == 1


def test_d3c2_x13_authority_single_result(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install)
    km, kb = k["M"], k["B"]
    # X13a bare EMR flag
    doc, res = ingest_run(inst, ref, "X13a", key=km, source_class="emr_text", observed_at="-1d",
                          prov=x.provenance(origin="emr_copy", payer_id=None, source="emr_field"))
    expect(inst, doc, km, "clarification", "provenance_missing")
    # X13b dated EMR copy with payer provenance -> accepted M
    doc, res = ingest_run(inst, ref, "X13b", key=km, source_class="emr_text", observed_at="-13d",
                          prov=x.provenance(origin="emr_copy", source="emr_field"))
    assert res["accepted"] == [km]
    # X13b' undated -> observation_time_unknown
    doc, res = ingest_run(inst, ref, "X13b", key=km, source_class="emr_text", observed_at=None,
                          source_id="LTR-X13bu",
                          prov=x.provenance(origin="emr_copy", source="emr_field"))
    expect(inst, doc, km, "unknown", "observation_time_unknown")
    # X13c patient-provided with a perfect scripted item
    x.script("X13c", {"items": [x.item(kb, "covered", x.span(x.TEXT["X13c"], "covers"))]})
    doc, res = ingest_run(inst, ref, "X13c", key=kb, source_class="patient_provided",
                          prov=x.provenance(origin="patient", payer_id=None, source="unknown"))
    expect(inst, doc, kb, "clarification", "source_not_authoritative")
    assert x.doc_evidence(inst, ref, doc) == []
    # X13d class / origin mismatch refused at ingest
    got = x.ingest(inst, x.ingest_body(ref, "X01", source_id="LTR-X13d", question_keys=[kb],
                                       prov=x.provenance(origin="emr_copy")))
    assert (d.outcome(got), got.get("fields")) == ("MALFORMED", ["provenance.origin"])
    assert x.sentinel_hits(inst) == {}


def test_d3c2_x14_no_new_service_from_text(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install)
    km = k["M"]
    before = c.protected_snapshot(inst)
    questions0 = d.gw(inst, "m05_av_questions", appointment_ref=ref)["questions"]
    # X14a untargeted: M is adequate -> adequacy-filtered -> no_targets
    doc_a, got = ingest(inst, ref, "X14", key=None, source_class="emr_text",
                        prov=x.provenance(origin="emr_copy", source="emr_field"))
    run = x.run_extractor(inst)
    assert run.get("claimed", 0) == 0
    assert doc_state(inst, doc_a) == "review_required" and x.targets(inst, doc_a) == {}
    assert x.doc_row(inst, doc_a)["reason"] == "no_targets"
    # X14b explicit target K_M -> abstained; services untouched
    doc_b, res = ingest_run(inst, ref, "X14", key=km, source_class="emr_text",
                            source_id="LTR-X14b",
                            prov=x.provenance(origin="emr_copy", source="emr_field"))
    expect(inst, doc_b, km, "unknown", "abstained")
    assert c.protected_snapshot(inst) == before
    assert d.gw(inst, "m05_av_questions", appointment_ref=ref)["questions"] == questions0
    assert x.doc_evidence(inst, ref) == []


def test_d3c2_x15_versioned_candidates_and_workflow_assertion(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install, types=("M", "B", "N"), routing=s1.routing_staff_b_and_n)
    kb, kn = k["B"], k["N"]
    ingest_run(inst, ref, "X01", key=kb)
    ingest_run(inst, ref, "X05", key=kn)
    for doc_id in [str(r[0]) for r in d.q(inst, "SELECT DISTINCT document_id FROM"
                                          " {s}.m05_av_documents")]:
        for ca in x.candidates(inst, doc_id):
            assert ca["adapter_id"] and ca["adapter_version"] and ca["template_version"] is None
            assert set(ca["validation"]) >= {"schema", "grounding", "normalization", "agreement"}
            assert isinstance(ca["validation"]["normalization"].get("applied"), list)
    published(inst, ref)
    adequate = {kk for kk in (kb, kn) if question_of(inst, ref, kk)["adequacy"] == "adequate"}
    assert adequate == {kb}
    open_items = [i for i in c.av_items(inst, ref) if i[3] is None]
    assert len(open_items) == 1                                    # the N obligation only


def test_d3c2_x16_adapter_catalogue_is_not_policy(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install)
    kb = k["B"]
    bundle0 = d.q(inst, "SELECT policy FROM {s}.m05_av_settings")[0][0]
    x.arm_fault(inst, "pause_after_claim")
    doc, _ = ingest(inst, ref, "X01", key=kb)
    claimed = x.claim(inst)
    assert [str(r["document_id"]) for r in claimed["documents"]] == [doc]
    pinned = claimed["documents"][0]["adapter_set"]
    x.set_adapter(inst, "stub-table", "2", enabled=True, position=1)
    x.set_adapter(inst, "stub-pattern", "1", enabled=False)
    x.arm_fault(inst, None)
    run = x.run_extractor(inst)
    assert [s["document_id"] for s in run["settled"]] == [doc]
    assert sorted(ca["adapter_id"] for ca in x.candidates(inst, doc)) == sorted(
        a["adapter_id"] for a in pinned)
    assert d.q(inst, "SELECT policy FROM {s}.m05_av_settings")[0][0] == bundle0


def test_d3c2_x17_locators_and_references(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install, types=("M", "B", "A"))
    kb, ka = k["B"], k["A"]
    phrase = pattern_phrase("X01")
    for n, bad in enumerate(((-1, 110), (110, 95), (95, 95), (95, 157))):
        x.script("X01", {"items": [x.item(kb, "covered", bad, scope_locator=x.HEADER_LOC)]})
        doc, _ = ingest_run(inst, ref, "X01", key=kb, source_id=f"LTR-X17a{n}")
        expect(inst, doc, kb, "unknown", "locator_invalid")
    x.clear_scripts()
    # X17b non-ASCII prefix: code-point offsets ground; byte offsets would not
    assert x.span(x.TEXT["X17b"], x.COVERED) == (133, 148)
    doc, res = ingest_run(inst, ref, "X17b", key=kb)
    assert res["accepted"] == [kb]
    assert x.doc_evidence(inst, ref, doc)[0]["content"]["locator"] == [133, 148]
    # X17c header / clause plan conflict
    x.script("X17c", {"items": [x.item(kb, "covered", x.span(x.TEXT["X17c"], x.COVERED),
                                       scope_locator=(0, 59))]})
    doc, _ = ingest_run(inst, ref, "X17c", key=kb)
    expect(inst, doc, kb, "unknown", "scope_conflict")
    x.clear_scripts()
    # X17d labelled reference in the approval clause (qualifier form) -> accepted
    appr, label, refspan = (x.span(x.TEXT["X17d"], "approved"), x.span(x.TEXT["X17d"], "auth #"),
                            x.span(x.TEXT["X17d"], x.AUTH_A7))
    assert (appr, label, refspan) == ((117, 125), (132, 138), (139, 149))
    doc, res = ingest_run(inst, ref, "X17d", key=ka)
    assert res["accepted"] == [ka]
    (ev,) = x.doc_evidence(inst, ref, doc)
    assert ev["content"]["reference"] == x.AUTH_A7
    assert ev["content"]["reference_provenance"] == {"locator": [139, 149],
                                                     "label_locator": [132, 138],
                                                     "source": "qualifier"}
    cand = next(ca for ca in x.candidates(inst, doc) if ca["evidence_seq"])
    assert cand["proposed"]["reference"] == {"value": x.AUTH_A7, "locator": [139, 149],
                                             "label_locator": [132, 138], "source": "qualifier"}
    # X17x cross-sentence reference -> reference_unbound
    doc, res = ingest_run(inst, ref, "X17x", key=ka)
    assert res["accepted"] == []
    expect(inst, doc, ka, "unknown", "reference_unbound")
    assert all(ca["proposed"]["reference"].get("valid") is False and "A7-55X1-9Q" not in
               json.dumps(ca["proposed"]) for ca in x.candidates(inst, doc))
    # X17e format-valid sentinel as an unlabelled reference; and the other reference failures
    it = x.item(ka, "approved", appr, scope_locator=x.HEADER_LOC)
    cases = [
        (x.ref_item("QZX-SENTINEL-17R", x.span(x.TEXT["X17d"], "QZX-SENTINEL-17R")),
         "reference_unbound"),
        (x.ref_item("a7-55x1-9q", refspan), None),                       # accepted (uppercased)
        (x.ref_item("A7-55X1", refspan), "reference_mismatch"),
        (x.ref_item("A7", (139, 141)), "reference_malformed"),
    ]
    for n, (reference, reason) in enumerate(cases):
        x.script("X17d", {"items": [{**it, "reference": reference}]})
        doc, res = ingest_run(inst, ref, "X17d", key=ka, source_id=f"LTR-X17e{n}")
        if reason is None:
            assert res["accepted"] == [ka]
            assert x.doc_evidence(inst, ref, doc)[0]["content"]["reference"] == x.AUTH_A7
        else:
            expect(inst, doc, ka, "unknown", reason)
            assert "QZX-SENTINEL" not in json.dumps(x.candidates(inst, doc))
    x.script("X01", {"items": [x.item(kb, "covered", phrase, scope_locator=x.HEADER_LOC,
                                      reference=x.ref_item(x.AUTH_A7, (0, 10)))]})
    doc, _ = ingest_run(inst, ref, "X01", key=kb, source_id="LTR-X17e-na")
    expect(inst, doc, kb, "unknown", "reference_not_applicable")
    assert x.sentinel_hits(inst) == {}


def test_d3c2_x18_assertion_grammar(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install, types=("M", "B", "N"), routing=s1.routing_staff_b_and_n)
    kb, kn = k["B"], k["N"]
    for key, loc in (("X18a", (117, 132)), ("X18c", (127, 142)), ("X18d", (112, 127))):
        assert x.span(x.TEXT[key], x.COVERED) == loc
        doc, res = ingest_run(inst, ref, key, key=kb)
        assert res["accepted"] == [], key
        expect(inst, doc, kb, "unknown", "statement_not_assertion")
        assert all(ca["proposed"].get("finding") == "covered" for ca in x.candidates(inst, doc)
                   if ca["output_kind"] == "extraction"), key    # both agreed; still no fact
    # X18b = X01 affirmative control
    doc, res = ingest_run(inst, ref, "X01", key=kb)
    assert res["accepted"] == [kb]
    # X18c: review stays; the staff may record `conditional` through D3c-1
    kob = obligation_key(inst, ref, "B", "S1")
    got = s1.apply_(inst, ref, kob, "record_evidence",
                    {**s1.answer("conditional", procedure_code=x.CODE),
                     "conditions": {"site": "office"}})
    assert got["outcome"] == "ok", got
    # N positives / negatives
    assert (x.span(x.TEXT["X18e"], x.PROVIDER), x.span(x.TEXT["X18e"], "out-of-network")) == (
        (89, 96), (100, 114))
    doc, res = ingest_run(inst, ref, "X18e", key=kn)
    assert res["accepted"] == [kn]
    (ev,) = x.doc_evidence(inst, ref, doc)
    assert (ev["content"]["finding"], ev["content"]["value"]) == ("not_participating",
                                                                   {"kind": "inconclusive"})
    doc, res = ingest_run(inst, ref, "X18f1", key=kn)
    expect(inst, doc, kn, "unknown", "statement_off_question")
    assert x.span(x.TEXT["X18f2"], "network") == (137, 144)
    doc, res = ingest_run(inst, ref, "X18f2", key=kn)
    assert res["accepted"] == [kn]
    assert x.doc_evidence(inst, ref, doc)[0]["content"]["finding"] == "participating"


def test_d3c2_x19_no_adapters_at_claim(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install, types=("M", "B", "N"), routing=s1.routing_staff_b_and_n)
    kb, kn = k["B"], k["N"]
    x.set_adapter(inst, "stub-pattern", "1", enabled=False)
    x.set_adapter(inst, "stub-table", "1", enabled=False)
    doc, _ = ingest(inst, ref, "X21", key=[kb, kn])
    run = x.run_extractor(inst)
    assert run.get("claimed", 0) == 0
    assert doc_state(inst, doc) == "review_required"
    assert {t["reason"] for t in x.targets(inst, doc).values()} == {"no_adapters"}
    row = x.doc_row(inst, doc)
    assert row["claim_id"] is None and row["lease_until"] is None
    assert x.attempts(inst, doc) == [] and x.candidates(inst, doc) == []
    assert x.observations(inst) == []
    assert [h["action"] for h in x.history(inst, doc)] == ["no_adapters"]
    assert x.review(inst, doc, 1, kn, "no_fact")["outcome"] == "ok"
    x.set_adapter(inst, "stub-pattern", "1", enabled=True)
    run = x.run_extractor(inst)
    assert [s["document_id"] for s in run["settled"]] == [doc]
    assert run["settled"][0]["accepted"] == [kb]
    assert x.targets(inst, doc)[kn]["review_outcome"] == "no_fact"
    assert len(x.attempts(inst, doc)) == 1 and x.attempts(inst, doc)[0]["outcome"] == "committed"
    run = x.run_extractor(inst)
    assert run.get("claimed", 0) == 0
    assert len(x.attempts(inst, doc)) == 1
    assert sum(1 for h in x.history(inst, doc) if h["action"] == "no_adapters") == 1


def test_d3c2_x20_old_letter_keeps_its_age(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install)
    kb = k["B"]
    calls0 = receipts(inst)
    doc, res = ingest_run(inst, ref, "X20", key=kb, observed_at="-400d")
    assert res["accepted"] == [kb]
    (ev,) = x.doc_evidence(inst, ref, doc)
    assert ev["content"]["observed_at"][:10] == x.rel("-400d")[:10]
    published(inst, ref)
    q = question_of(inst, ref, kb)
    assert (q["adequacy"], q["reason"]) == ("stale", "window_expired")
    assert [i[3] for i in c.av_items(inst, ref)] == [None]
    p = c.packet(inst, ref, obligation_key(inst, ref, "B", "S1"))
    assert p["documents"][0]["outcome"] == "accepted" and receipts(inst) == calls0


def test_d3c2_x21_mixed_outcomes_and_auto_close(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install, types=("M", "B", "N"), routing=s1.routing_staff_b_and_n)
    kb, kn = k["B"], k["N"]
    before_routing = (x.table_dump(inst, "m05_av_retry_budget"), x.table_dump(inst,
                                                                               "m05_av_staff_work"))
    assert (x.span(x.TEXT["X21"], x.COVERED), x.span(x.TEXT["X21"], "participating")) == (
        (95, 110), (154, 167))
    doc, res = ingest_run(inst, ref, "X21", key=[kb, kn])
    assert res["accepted"] == [kb]
    assert len(x.doc_evidence(inst, ref, doc)) == 1
    tb = expect(inst, doc, kb, "accepted", None)
    expect(inst, doc, kn, "unknown", "statement_off_question")
    assert doc_state(inst, doc) == "review_required"
    published(inst, ref)
    pn = c.packet(inst, ref, obligation_key(inst, ref, "N"))
    assert pn["documents"][0]["reason"] == "statement_off_question"
    assert (x.table_dump(inst, "m05_av_retry_budget"), x.table_dump(inst, "m05_av_staff_work")) \
        == before_routing
    ev_before = x.doc_evidence(inst, ref, doc)
    # the staff answers N; the next publication auto-closes the N target only
    kon = obligation_key(inst, ref, "N")
    got = s1.apply_(inst, ref, kon, "record_evidence",
                    s1.answer("participating", provider=x.PROVIDER))
    assert got["outcome"] == "ok", got
    published(inst, ref)
    tn = x.targets(inst, doc)[kn]
    assert (tn["review_outcome"], tn["reviewed_by"]) == ("not_applicable", "system")
    assert tn["review_assessment_revision"] == assessment_rev(inst, ref)
    assert x.targets(inst, doc)[kb] == tb and x.doc_evidence(inst, ref, doc) == ev_before
    hist = [h for h in x.history(inst, doc) if h["action"] == "auto_close"]
    assert [(h["question_key"], h["actor"]) for h in hist] == [(kn, "system")]
    assert doc_state(inst, doc) == "reviewed"


# ==================================================================================================
# D - documents, review, ingest, settle
# ==================================================================================================


def test_d3c2_d01_ingest_identity_and_versions(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install)
    kb = k["B"]
    doc, res = ingest_run(inst, ref, "X01", key=kb, source_id="LTR-D01")
    n0 = x.table_dump(inst, "m05_av_documents")
    got = x.ingest(inst, x.ingest_body(ref, "X01", source_id="LTR-D01", question_keys=[kb],
                                       observed_at="-5d"))
    assert d.outcome(got) == "already_current" and x.table_dump(inst, "m05_av_documents") == n0
    got = x.ingest(inst, x.ingest_body(ref, "X06b2", source_id="LTR-D01", question_keys=[kb],
                                       observed_at="-5d"))
    assert d.outcome(got) == "VERSION_CONFLICT" and x.alerts(inst, ref, "document_conflict") == 1
    ref2, _p2, _r2 = d.appointment(inst, days=3, member_id=x.MEMBER)
    got = x.ingest(inst, x.ingest_body(ref2, "X01", source_id="LTR-D01", question_keys=[],
                                       observed_at="-5d"))
    assert d.outcome(got) == "VERSION_CONFLICT"
    got = x.ingest(inst, x.ingest_body(ref, "X01", source_id="LTR-D01", question_keys=[kb],
                                       observed_at="-6d"))
    assert d.outcome(got) == "VERSION_CONFLICT"
    assert x.table_dump(inst, "m05_av_documents") == n0
    # v2 supersedes by lineage
    doc2, res2 = ingest_run(inst, ref, "X06b2", key=kb, source_id="LTR-D01", version=2)
    assert doc2 == doc and res2["accepted"] == [kb]
    e1, e2 = x.doc_evidence(inst, ref, doc)
    assert (e2["version"], e2["supersedes"]) == (2, e1["seq"])
    published(inst, ref)
    assert question_of(inst, ref, kb)["finding"] == "excluded"
    # a never-seen v1 after v2 of another source id
    ingest_run(inst, ref, "X01", key=kb, source_id="LTR-D01f", version=2)
    got = x.ingest(inst, x.ingest_body(ref, "X01", source_id="LTR-D01f", question_keys=[kb],
                                       version=1))
    assert d.outcome(got) == "STALE_VERSION"


def test_d3c2_d02_text_visible_only_at_three_places(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install)
    kb = k["B"]
    phrase = pattern_phrase("D02")
    sent = x.span(x.TEXT["D02"], "QZX-SENTINEL-D02-IN")
    assert (phrase, sent) == ((95, 110), (134, 153))
    bad_scope = {"procedure_code": "QZX-SENTINEL-D02-SC"}
    good_shape_unbound = {"procedure_code": "Q7731"}
    reference = x.ref_item("QZX-SENTINEL-D02-RF", sent)
    x.script("D02", {"items": [x.item(kb, "covered", phrase, scope=bad_scope, reference=reference),
                               x.item(kb, "covered", phrase, scope=good_shape_unbound,
                                      reference=reference)]})
    with x.adapter_spy() as calls:                     # test-owned, this run only
        doc, res = ingest_run(inst, ref, "D02", key=kb)
    assert {c_["adapter_id"] for c_ in calls} == {"stub-pattern", "stub-table"}, calls
    assert res["accepted"] == []
    expect(inst, doc, kb, "unknown", "conflicting_statements")
    table = [ca for ca in x.candidates(inst, doc) if ca["adapter_id"] == "stub-table"]
    reasons = {ca["item_ordinal"]: ca["reason"] for ca in table}
    assert reasons == {1: "scope_malformed", 2: "scope_mismatch"}
    for ca in table:
        assert ca["proposed"]["scope"]["procedure_code"]["valid"] is False
        assert "digest" in ca["proposed"]["scope"]["procedure_code"]
        assert ca["proposed"]["reference"]["valid"] is False
    blob = json.dumps(x.candidates(inst, doc))
    assert "Q7731" not in blob and "QZX" not in blob and x.MEMBER not in blob
    # readable at the three places
    assert "QZX-SENTINEL-D02-IN" in x.doc_row(inst, doc)["text"]
    assert all("QZX-SENTINEL-D02-IN" in c_["canonical"]["document"]["text"] for c_ in calls)
    assert all(x.MEMBER not in json.dumps(c_["canonical"]["questions"], default=str)
               for c_ in calls)
    read = x.documents_read(inst, ref, document_id=doc)
    assert "QZX-SENTINEL-D02-IN" in read["documents"][0]["text"]
    # absent everywhere else
    assert x.sentinel_hits(inst) == {} and x.sentinel_hits(inst, "Q7731") == {}
    assert x.sentinel_hits(inst, x.MEMBER) == {}
    p = c.packet(inst, ref, obligation_key(inst, ref, "B", "S1"))
    assert "QZX" not in json.dumps(p) and x.MEMBER not in json.dumps(p)
    forb = x.documents_read(inst, ref, actor=c.XT)
    assert forb["outcome"] == "FORBIDDEN" and "QZX" not in json.dumps(forb) and doc not in \
        json.dumps(forb)
    mal = x.review(inst, doc, 1, kb, "fact_recorded")
    assert (mal["outcome"], mal.get("fields")) == ("MALFORMED", ["reference"])
    assert "QZX" not in json.dumps(mal)


def test_d3c2_d03_fact_recorded_exact(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install)
    kb = k["B"]
    x.script("X03", {"items": [x.item(kb, "covered", x.span(x.TEXT["X03"], x.COVERED),
                                      scope_locator=x.HEADER_LOC)]})
    doc, _ = ingest_run(inst, ref, "X03", key=kb)
    expect(inst, doc, kb, "unknown", "polarity_mismatch")
    kob = obligation_key(inst, ref, "B", "S1")
    got = s1.apply_(inst, ref, kob, "record_evidence",
                    {**s1.answer("excluded", channel="payer_fax", procedure_code=x.CODE),
                     "reference": f"doc:{doc}:1"})
    assert got["outcome"] == "ok", got
    idem = str(uuid.uuid4())
    rv = x.review(inst, doc, 1, kb, "fact_recorded", idem=idem)
    assert rv["outcome"] == "ok", rv
    t = x.targets(inst, doc)[kb]
    assert (t["state"], t["review_outcome"], t["reviewed_by"]) == ("reviewed", "fact_recorded",
                                                                    c.ST1)
    assert doc_state(inst, doc) == "reviewed"
    n = len(x.history(inst, doc))
    assert x.review(inst, doc, 1, kb, "fact_recorded", idem=idem) == rv
    assert len(x.history(inst, doc)) == n


FOREIGN_TABLES = ("m05_av_documents", "m05_av_document_targets", "m05_av_candidates",
                  "m05_av_document_review_history", "m05_av_extract_attempts", "m05_av_audit")


def tenant_rows(inst: Any, *, audit: bool = True) -> dict[str, tuple[str, ...]]:
    """Byte dump of the D3c-2 document tables (and, for the owning tenant, its audit)."""
    return {t: x.table_dump(inst, t) for t in FOREIGN_TABLES if audit or t != "m05_av_audit"}


def test_d3c2_d04_cross_tenant_and_d05d_second_schema_trace(install: x.D3C2Install,
                                                             install_b: x.D3C2Install) -> None:
    """D04 (Codex red review): a REAL document in a second provisioned tenant (B), refused
    under tenant A's OWN staff identity with the uniform non-disclosing outcome, nothing
    disclosed, nothing mutated in B; the unknown-id controls (v4 and v8-shaped) give the same
    outcome; D05d: the tenant-scoped trace read in A for B's trace id yields nothing although
    B's chain exists in B's schema."""
    inst, ref, k = arrange(install)
    inst_b, ref_b, k_b = arrange(install_b)
    assert inst.schema != inst_b.schema and inst.tenant_id != inst_b.tenant_id
    doc, _ = ingest_run(inst, ref, "X01", key=k["B"], source_id="LTR-D04a")
    doc_b, res_b = ingest_run(inst_b, ref_b, "X01", key=k_b["B"], source_id="LTR-D04b",
                              trace_id="trace-d05d")
    assert res_b["accepted"] == [k_b["B"]] and doc_b != doc
    # the foreign record exists in its owning schema and is readable by B's own staff
    assert x.doc_row(inst_b, doc_b)["trace_id"] == "trace-d05d"
    own = x.documents_read(inst_b, ref_b, document_id=doc_b)
    assert [d_["document_id"] for d_ in own["documents"]] == [doc_b]   # B positive control
    chain_b = x.trace(inst_b, ref_b, "trace-d05d")
    assert [e["kind"] for e in chain_b][:4] == ["attempt", "document", "candidate", "evidence"]
    assert chain_b[1]["id"] == doc_b
    before_b, before_a = tenant_rows(inst_b), tenant_rows(inst, audit=False)
    # (1) XT (not staff of A) on A's own document: FORBIDDEN, no text, no id echoed
    for got in (x.documents_read(inst, ref, actor=c.XT),
                x.review(inst, doc, 1, k["B"], "no_fact", actor=c.XT)):
        assert got["outcome"] == "FORBIDDEN" and doc not in json.dumps(got)
        assert "text" not in got and "documents" not in got
    # (2) B's document through A's OWN staff identity (ST1 of A). GREEN v1r1 (Codex: a UUID
    # version nibble is a format, not ownership; tenant schemas cannot see each other's rows
    # and no trusted ownership index exists): ONE uniform, non-disclosing outcome for every
    # document id that is not in the actor's tenant - foreign or unknown, v8-shaped or not -
    # `NOT_FOUND`, never echoing the id. Proposed for Codex's ratification in place of the
    # packet's FORBIDDEN / NOT_FOUND split.
    unknown_v8 = str(d.q(inst, "SELECT {s}.av_doc_id(%s, %s)", ("payer_letter", "no-such"))[0][0])
    assert unknown_v8[14] == "8" and doc_b[14] == "8"       # both deterministic-id shaped
    foreign = (x.documents_read(inst, ref, document_id=doc_b),
               x.review(inst, doc_b, 1, k_b["B"], "no_fact"),
               x.review(inst, doc_b, 1, None, "not_applicable"),
               x.documents_read(inst, ref, document_id=unknown_v8),
               x.review(inst, unknown_v8, 1, k_b["B"], "no_fact"))
    for got in foreign:
        assert got["outcome"] == "NOT_FOUND", got
        blob = json.dumps(got)
        assert doc_b not in blob and ref_b not in blob and "QZX" not in blob
        assert unknown_v8 not in blob
        assert "text" not in got and "documents" not in got and x.MEMBER not in blob
    # nothing disclosed, nothing mutated: B byte-identical, A unchanged, B still open to B
    assert tenant_rows(inst_b) == before_b and tenant_rows(inst, audit=False) == before_a
    assert x.targets(inst_b, doc_b)[k_b["B"]]["state"] == "accepted"
    assert x.documents_read(inst_b, ref_b, document_id=doc_b) == own
    # D05d: the second-schema trace invocation - A's tenant-scoped read of B's trace id
    assert x.trace(inst, ref_b, "trace-d05d") == []
    assert x.trace(inst, ref, "trace-d05d") == []
    assert x.trace(inst_b, ref_b, "trace-d05d") == chain_b
    # the unknown-id control (A's own tenant): NOT_FOUND, kept
    other = "00000000-0000-4000-8000-00000000dead"
    got = x.documents_read(inst, ref, document_id=other)
    assert got["outcome"] == "NOT_FOUND"


def test_d3c2_d05_at46_trace(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install)
    kb, km = k["B"], k["M"]
    (a_m, _st, _op) = c.attempts_for(inst, ref, km)[0]
    # FIXTURE: an unrelated earlier SETTLED M attempt of a superseded operation - edge 1
    # selects settled attempts, so only the accepted-lineage join can exclude it
    a_x = x.seed_settled_attempt(inst, ref, km)
    settled_m = [a for a in c.attempts_for(inst, ref, km) if a[1] == "settled"]
    assert {a[0] for a in settled_m} == {a_m, a_x}, settled_m        # two settled, one traced
    kob = obligation_key(inst, ref, "B", "S1")
    occ = s1.ws(inst, ref, kob)["occurrence"]
    assert occ == 1
    (open_item,) = [i for i in c.av_items(inst, ref) if i[3] is None]
    e2_before = int(d.q(inst, "SELECT count(*) FROM {s}.m05_el_verifications")[0][0])
    calls0 = receipts(inst)
    doc, res = ingest_run(inst, ref, "X01", key=kb, source_id="LTR-D05", trace_id="trace-at46")
    assert res["accepted"] == [kb]
    c_ids, (e1,), g0 = res["candidate_ids"], res["evidence"], res["generation_at_commit"]
    published(inst, ref)
    s_1 = assessment_rev(inst, ref)
    (t_1,) = [t for t in x.item_transitions(inst, ref) if t["to_state"] == "resolved"
              and t["obligation_key"] == kob and t["occurrence"] == occ]
    expected = [{"kind": "attempt", "ids": [a_m]},
                {"kind": "document", "id": doc, "version": 1},
                {"kind": "candidate", "ids": sorted(c_ids)},
                {"kind": "evidence", "seq": e1},
                {"kind": "assessment", "revision": s_1, "membership": "accepted"},
                {"kind": "transition", "id": t_1["transition_id"], "outcome": "av_completed"}]
    got = x.trace(inst, ref, "trace-at46", obligation_key=kob, occurrence=occ)
    got[2]["ids"] = sorted(got[2]["ids"])
    assert got == expected
    assert a_x not in got[0]["ids"] and a_x in [a[0] for a in c.attempts_for(inst, ref, km)]
    assert int(d.q(inst, "SELECT count(*) FROM {s}.m05_el_verifications")[0][0]) == e2_before
    assert receipts(inst) == calls0 and x.doc_row(inst, doc)["generation_at_commit"] == g0
    # distractor (i): v2 of the document - its chain is bound to ITS captured ids
    doc2, res2 = ingest_run(inst, ref, "X06b2", key=kb, source_id="LTR-D05", version=2,
                            trace_id="trace-at46")          # the same trace id, supplied
    assert doc2 == doc and res2["accepted"] == [kb]
    assert x.doc_row(inst, doc, 2)["trace_id"] == "trace-at46"   # stored on v2 before lookup
    c_ids2, (e2,), g0_2 = res2["candidate_ids"], res2["evidence"], res2["generation_at_commit"]
    assert e2 != e1 and set(c_ids2).isdisjoint(c_ids) and g0_2 > g0
    published(inst, ref)
    s_2 = assessment_rev(inst, ref)
    assert s_2 > s_1 and f"doc:{doc}:{kb}" in question_of(inst, ref, kb)["accepted"]
    got_i = x.trace(inst, ref, "trace-at46", obligation_key=kob, occurrence=occ)
    got_i[2]["ids"] = sorted(got_i[2]["ids"])
    assert got_i == expected
    v2 = x.trace(inst, ref, "trace-at46", source_version=2, obligation_key=kob, occurrence=occ)
    v2[2]["ids"] = sorted(v2[2]["ids"])
    assert v2 == [{"kind": "attempt", "ids": [a_m]},
                  {"kind": "document", "id": doc, "version": 2},
                  {"kind": "candidate", "ids": sorted(c_ids2)},
                  {"kind": "evidence", "seq": e2},
                  {"kind": "assessment", "revision": s_2, "membership": "accepted"}], v2
    (ev2,) = [e for e in x.doc_evidence(inst, ref, doc) if e["seq"] == e2]
    assert (ev2["version"], ev2["supersedes"]) == (2, e1)
    # distractor (ii): occurrence 2 of K_B's obligation OPENS and CLOSES after the chain.
    # D3c-1's `correct_evidence` binds staff lineages only (av_staff_units: the superseded
    # row must be the latest row of `staff:<key>:<occ>`), so a document-settled B is
    # reopened the way D1 reopens it: an opposing second source (`LTR-D05x` v1, covered,
    # against the lineage's current `excluded`) -> `disputed / opposed_sources` -> the
    # projection opens occurrence 2 (W12 rule: max+1 with predecessor 1) and a second item;
    # the source's v2 (excluded) agrees again -> adequate -> occurrence 2 closes
    # `av_completed` with its own transition t2. Both steps must SUCCEED.
    tr_before = [t["transition_id"] for t in x.item_transitions(inst, ref)]
    doc_x, res_x = ingest_run(inst, ref, "X01", key=kb, source_id="LTR-D05x")
    assert res_x["accepted"] == [kb]
    s1.pass_(inst, ref)                       # publisher pass: projection + the new item
    assert (question_of(inst, ref, kb)["adequacy"], question_of(inst, ref, kb)["reason"]) == (
        "conflicting", "opposed_sources")
    ws2 = s1.ws(inst, ref, kob, 2)
    assert (ws2["state"], ws2["predecessor_occurrence"]) == ("open", 1), ws2
    assert ws2["item_id"] is not None and s1.ws(inst, ref, kob, 1)["state"] == "closed"
    doc_x2, res_x2 = ingest_run(inst, ref, "X06b2", key=kb, source_id="LTR-D05x", version=2)
    assert doc_x2 == doc_x and res_x2["accepted"] == [kb]
    s1.pass_(inst, ref)
    assert (question_of(inst, ref, kb)["adequacy"], question_of(inst, ref, kb)["finding"]) == (
        "adequate", "excluded")
    assert s1.ws(inst, ref, kob, 2)["state"] == "closed"
    new_tr = [t for t in x.item_transitions(inst, ref) if t["transition_id"] not in tr_before]
    assert all(t["obligation_key"] == kob and t["occurrence"] == 2 for t in new_tr), new_tr
    assert [t["basis"] for t in new_tr] == ["created", "completed"], new_tr  # item 2: open, close
    t_2 = new_tr[-1]
    assert t_2["to_state"] == "resolved"
    assert t_2["transition_id"] != t_1["transition_id"] and t_2["outcome_code"] == "av_completed"
    assert t_2["item_id"] != t_1["item_id"] and t_2["attributed_to"] == "system:projection"
    # the original occurrence-1 chain is unchanged by occurrence 2's open and close
    got_ii = x.trace(inst, ref, "trace-at46", obligation_key=kob, occurrence=occ)
    got_ii[2]["ids"] = sorted(got_ii[2]["ids"])
    assert got_ii == expected
    assert got_ii[-1]["id"] == t_1["transition_id"] != t_2["transition_id"]
    # D05b: stale letter on the closed B
    assert [i[3] for i in c.av_items(inst, ref) if i[0] == open_item[0]] == ["av_completed"]
    n_tr = len(x.item_transitions(inst, ref))
    ws_before = c.work_state(inst, ref)
    doc_b, res_b = ingest_run(inst, ref, "X20", key=kb, source_id="LTR-D05b",
                              observed_at="-400d", trace_id="trace-at46-b")
    assert res_b["accepted"] == [kb]
    published(inst, ref)
    q = question_of(inst, ref, kb)
    assert q["adequacy"] == "adequate"
    assert f"doc:{doc_b}:{kb}" in q["accepted"]
    assert len(x.item_transitions(inst, ref)) == n_tr and c.work_state(inst, ref) == ws_before
    tb = x.trace(inst, ref, "trace-at46-b", obligation_key=kob, occurrence=occ)
    assert [e["kind"] for e in tb] == ["attempt", "document", "candidate", "evidence",
                                       "assessment"]
    got_b = x.trace(inst, ref, "trace-at46", obligation_key=kob, occurrence=occ)
    got_b[2]["ids"] = sorted(got_b[2]["ids"])
    assert got_b == expected
    # D05e: environment mismatch -> rejected membership, chain ends there
    doc_e, res_e = ingest_run(inst, ref, "X01", key=kb, source_id="LTR-D05e",
                              environment="other", trace_id="trace-at46-e")
    assert res_e["accepted"] == [kb]
    published(inst, ref)
    te = x.trace(inst, ref, "trace-at46-e", obligation_key=kob, occurrence=occ)
    # D1's ACC-ENV names the rejection `environment_mismatch` (the packet wrote
    # `environment_unknown`; D1 is frozen - GREEN HARNESS CORRECTION, disclosed)
    assert te[-1] == {"kind": "assessment", "revision": assessment_rev(inst, ref),
                      "membership": "rejected", "reason": "environment_mismatch"}
    assert question_of(inst, ref, kb)["adequacy"] == "adequate"
    # D05c: another appointment of the same tenant, the same trace id -> an independent chain
    # (D05d, the second-schema invocation, runs with the second tenant in
    # `test_d3c2_d04_cross_tenant_and_d05d_second_schema_trace`)
    ref2, _p2, _r2 = d.appointment(inst, days=3, member_id=x.MEMBER)
    assert d.outcome(d.services_put(inst, ref2, 1, [s1.S1_CODED])) == "applied"
    d.sync(inst, ref2)
    published(inst, ref2)
    kb2 = b3.key_of(inst, ref2, "B", "S1")
    ingest_run(inst, ref2, "X01", key=kb2, source_id="LTR-D05c", trace_id="trace-at46")
    got_c2 = x.trace(inst, ref, "trace-at46", obligation_key=kob, occurrence=occ)
    got_c2[2]["ids"] = sorted(got_c2[2]["ids"])
    assert got_c2 == expected
    assert x.trace(inst, ref2, "trace-at46")[1]["id"] != doc


def test_d3c2_d06_two_workers_and_sigkill(install: x.D3C2Install, tmp_path: Any) -> None:
    """D06 (Codex red review): worker w1 is a FRESH PROCESS with its own sessions
    (`d3c2_restart_runner.py`, delivered with the red). It acquires ITS OWN claims and holds
    them; while it is demonstrably alive the parent (w2) claims concurrently -> disjoint
    documents and claim ids (SKIP LOCKED); w1's claims are observed, w1 is SIGKILLed, its
    exit verified; w1's leases expire; w2's `run_once` settles its own two claims and
    re-claims w1's two -> exactly one committed effect per document, survivors included."""
    import os
    import signal
    import threading

    inst, ref, k = arrange(install)
    kb = k["B"]
    # --- D06 held-lock subcase (Codex red v1r1): SIMULTANEOUS claim transactions. Session 1
    # runs t211 inside an OPEN transaction (`gw_in`, rows selected and locked, not yet
    # committed); from an independent connection, with a bounded timeout, session 2's claim
    # must FINISH on the other two rows while session 1 still holds its transaction (SKIP
    # LOCKED: no wait, no overlap); then session 1 commits and its ownership is durable.
    held_docs = [ingest(inst, ref, "X01", key=kb, source_id=f"LTR-D06L-{n}")[0]
                 for n in range(4)]
    second_box: dict[str, Any] = {}

    def second_claim() -> None:
        try:
            second_box["result"] = x.claim(inst, limit=2, lease_seconds=600, owner="h2")
        except BaseException as error:  # noqa: BLE001 - re-raised below
            second_box["error"] = error

    with sa.runtime_conn(inst) as conn1, conn1.transaction():
        first = d.gw_in(conn1, inst, x.CLAIM_FN, limit=2, lease_seconds=600, owner="h1")
        h1_docs = {str(r["document_id"]) for r in first["documents"]}
        h1_claims = {str(r["claim_id"]) for r in first["documents"]}
        assert len(h1_docs) == 2 and h1_docs <= set(held_docs)
        t2 = threading.Thread(target=second_claim, daemon=True)
        t2.start()
        t2.join(10)
        assert not t2.is_alive(), "session 2's claim did not finish while session 1 held"
        if "error" in second_box:
            raise second_box["error"]
        second = second_box["result"]
        h2_docs = {str(r["document_id"]) for r in second["documents"]}
        h2_claims = {str(r["claim_id"]) for r in second["documents"]}
        assert len(h2_docs) == 2 and h1_docs.isdisjoint(h2_docs)
        assert h1_docs | h2_docs == set(held_docs) and h1_claims.isdisjoint(h2_claims)
        # session 1's rows are not yet visible as claimed to a third session (uncommitted)
        for doc in h1_docs:
            assert x.doc_row(inst, doc)["state"] == "pending", doc
    # committed: durable ownership of both claimers
    for doc in h1_docs:
        row = x.doc_row(inst, doc)
        assert (row["state"], row["claim_id"] in h1_claims) == ("claimed", True), row
    for doc in h2_docs:
        row = x.doc_row(inst, doc)
        assert (row["state"], row["claim_id"] in h2_claims) == ("claimed", True), row
    for owner, mine, claims in (("h1", h1_docs, h1_claims), ("h2", h2_docs, h2_claims)):
        run_h = x.run_extractor(inst, owner=owner)        # each settles its OWN claims
        assert "refused" not in run_h, run_h
        assert {str(s["document_id"]) for s in run_h["settled"]} == mine, (owner, run_h)
        for doc in mine:
            rows = x.attempts(inst, doc)
            assert [a["outcome"] for a in rows] == ["committed"] and rows[0]["claim_id"] in claims
    # --- D06 crash sequence: a fresh-process claimant, SIGKILL, reclaim after expiry
    docs = [ingest(inst, ref, "X01", key=kb, source_id=f"LTR-D06-{n}")[0] for n in range(4)]
    barrier = tmp_path / "w1"
    job = x.claim_job(inst, owner="w1", limit=2, lease_seconds=60, barrier=barrier,
                      path=tmp_path / "w1-job.json")
    proc = x.spawn_claimer(job)
    try:
        x.wait_for(barrier / "claimed")
        w1 = json.loads((barrier / "claimed").read_text())
        assert w1["owner"] == "w1" and proc.poll() is None            # alive, holding claims
        got1 = {r["document_id"] for r in w1["claimed"]}
        claims1 = {r["claim_id"] for r in w1["claimed"]}
        assert len(got1) == 2 and got1 <= set(docs) and len(claims1) == 2
        for doc in got1:                                                # observed before kill
            row = x.doc_row(inst, doc)
            assert (row["state"], row["claim_id"] in claims1) == ("claimed", True), row
        # the overlapping claim from the parent's independent session while w1 is alive
        second = x.claim(inst, limit=2, owner="w2")
        assert proc.poll() is None
        got2 = {str(r["document_id"]) for r in second["documents"]}
        claims2 = {str(r["claim_id"]) for r in second["documents"]}
        assert got1.isdisjoint(got2) and got1 | got2 == set(docs)
        assert claims1.isdisjoint(claims2) and len(claims2) == 2
        # SIGKILL w1 between claim and settle; verify its death
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait(timeout=20)
        assert proc.returncode == -signal.SIGKILL, proc.returncode
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=20)
    for doc in got1:                                   # the dead claimant's rows stay claimed
        row = x.doc_row(inst, doc)
        assert row["state"] == "claimed" and row["claim_id"] in claims1
        assert x.attempts(inst, doc) == [] and x.idempotency(inst, doc) is None
    assert all(x.attempts(inst, doc) == [] for doc in got2)
    # w1's leases expire (fixture clock); w2's are still live
    for doc in got1:
        d.q(inst, "UPDATE {s}.m05_av_documents SET lease_until = clock_timestamp() - interval"
            " '1 second' WHERE document_id = %s", (doc,))
    run = x.run_extractor(inst, owner="w2")
    assert "refused" not in run, run
    settled = {str(s["document_id"]): s for s in run["settled"]}
    assert set(settled) == set(docs) and all(s["outcome"] == "committed"
                                             for s in settled.values()), settled
    for doc in docs:
        assert doc_state(inst, doc) == "settled"
        rows = x.attempts(inst, doc)
        assert [a["outcome"] for a in rows] == ["committed"], (doc, rows)
        assert x.idem_row(inst, doc)["claim_id"] == rows[0]["claim_id"]
        assert len(x.doc_evidence(inst, ref, doc)) == 1
        if doc in got2:                           # survivor: settled under ITS OWN claim
            assert rows[0]["claim_id"] in claims2 and x.doc_row(inst, doc)["claim_id"] in claims2
        else:                                     # reclaimed after expiry: a NEW claim id
            assert rows[0]["claim_id"] not in claims1 | claims2
            assert x.doc_row(inst, doc)["claim_id"] not in claims1
    assert not any(a["claim_id"] in claims1 for doc in docs for a in x.attempts(inst, doc))


def test_d3c2_d07_review_lifecycle_and_state_precedence(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install, types=("M", "B", "N"), routing=s1.routing_staff_b_and_n)
    kb, kn = k["B"], k["N"]
    # (a) lifecycle observable
    x.arm_fault(inst, "pause_after_claim")
    doc, _ = ingest(inst, ref, "X21", key=None)
    assert doc_state(inst, doc) == "pending" and x.targets(inst, doc) == {}
    x.claim(inst)
    assert doc_state(inst, doc) == "claimed"
    assert set(x.targets(inst, doc)) == {kb, kn}            # written at claim (untargeted)
    x.arm_fault(inst, None)
    run = x.run_extractor(inst)
    assert doc_state(inst, doc) == "review_required"        # B accepted, N unresolved
    # (e) wrong version / wrong question (while K_N is still open): a staff fact recorded
    # with the version-qualified reference of a version that does not exist -> MALFORMED;
    # a review for a question the document has no target for -> NOT_FOUND
    doce, _ = ingest_run(inst, ref, "X05", key=kn, source_id="LTR-D07e")
    expect(inst, doce, kn, "unknown", "statement_off_question")
    kon = obligation_key(inst, ref, "N")
    assert s1.apply_(inst, ref, kon, "record_evidence",
                     {**s1.answer("participating", channel="payer_fax", provider=x.PROVIDER),
                      "reference": f"doc:{doce}:2"})["outcome"] == "ok"
    got = x.review(inst, doce, 1, kn, "fact_recorded")
    assert (got["outcome"], got.get("fields")) == ("MALFORMED", ["reference"])
    got = x.review(inst, doce, 1, kb, "fact_recorded")
    assert got["outcome"] in ("MALFORMED", "NOT_FOUND")
    # (b) zero targets: all adequate -> no claim, manual document-level closure only
    published(inst, ref)                       # (e)'s staff answer settles N: all adequate
    doc0, _ = ingest(inst, ref, "X01", key=None, source_id="LTR-D07b")
    run = x.run_extractor(inst)
    assert run.get("claimed", 0) == 0
    assert doc_state(inst, doc0) == "review_required" and x.targets(inst, doc0) == {}
    assert x.doc_row(inst, doc0)["reason"] == "no_targets"
    published(inst, ref)
    assert doc_state(inst, doc0) == "review_required"       # publication never auto-closes it
    assert x.review(inst, doc0, 1, None, "not_applicable")["outcome"] == "ok"
    assert doc_state(inst, doc0) == "reviewed"
    assert [(h["question_key"], h["action"]) for h in x.history(inst, doc0)][-1:] == [
        (None, "review")]
    assert len(x.history(inst, doc0)) == 2                  # no_targets + the manual closure
    # (c) partial adequacy already shown by (a); (d) superseded target. A question key is
    # type + scope (coverage, service), not the procedure code (`av_key`), so a code change
    # keeps K_B current; the key leaves the current revision when the service is removed
    # (GREEN HARNESS CORRECTION of the packet's premise, disclosed)
    docd, _ = ingest_run(inst, ref, "X01", key=kb, source_id="LTR-D07d")
    docf, _ = ingest_run(inst, ref, "X05", key=kn, source_id="LTR-D07f")   # (f) witness
    expect(inst, docf, kn, "unknown", "statement_off_question")
    assert doc_state(inst, docf) == "review_required"        # unresolved target, pre-publication
    # ingested while K_B is current (ingest validates current membership), settled after the
    # service is removed -> the target is superseded at settle (green v1r1)
    docs_sup, _ = ingest(inst, ref, "X01", key=kb, source_id="LTR-D07d2")
    assert d.outcome(d.services_put(inst, ref, 2, [])) == "applied"
    d.sync(inst, ref)
    published(inst, ref)
    t = x.targets(inst, docd)[kb]
    assert t["state"] in ("accepted", "superseded")         # accepted targets are never touched
    # a target whose key is no longer current is marked superseded at settle / publication
    run = x.run_extractor(inst)
    assert x.targets(inst, docs_sup)[kb]["state"] == "superseded"
    assert any(h["action"] == "superseded" for h in x.history(inst, docs_sup))
    # (f) state precedence table, one fixture per line (V3): superseded is terminal (D09 e);
    # review_required = any unresolved target (a fresh unknown before the next publication);
    # settled = every target accepted; reviewed = accepted + auto-closed / manual / superseded
    assert doc_state(inst, docd) == "settled"
    assert doc_state(inst, doc0) == "reviewed"               # zero targets + manual closure
    assert doc_state(inst, docs_sup) == "reviewed"           # the only target superseded
    assert doc_state(inst, doc) == "reviewed"                # accepted + auto-closed
    assert doc_state(inst, doce) == "reviewed"               # auto-closed after the staff fact
    assert [h["action"] for h in x.history(inst, docf)][-1] == "superseded"   # S1 removal
    assert doc_state(inst, docf) == "reviewed"               # its only target superseded


def test_d3c2_d08_ingest_replay_precedence(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install)
    kb = k["B"]
    ingest_run(inst, ref, "X01", key=kb, source_id="LTR-D08")
    ingest_run(inst, ref, "X06b2", key=kb, source_id="LTR-D08", version=2)
    got = x.ingest(inst, x.ingest_body(ref, "X01", source_id="LTR-D08", question_keys=[kb],
                                       observed_at="-5d"))
    assert d.outcome(got) == "already_current"
    for prov in (x.provenance(payer_id="SYN-UHC"), x.provenance(source="portal_as_of")):
        got = x.ingest(inst, x.ingest_body(ref, "X01", source_id="LTR-D08", question_keys=[kb],
                                           observed_at="-5d", prov=prov))
        assert d.outcome(got) == "VERSION_CONFLICT"
    ingest_run(inst, ref, "X01", key=kb, source_id="LTR-D08n", version=2)
    got = x.ingest(inst, x.ingest_body(ref, "X01", source_id="LTR-D08n", question_keys=[kb],
                                       version=1))
    assert d.outcome(got) == "STALE_VERSION"


def _deliver(inst: Any, doc: str, version: int, claim_id: str, candidates: list[dict[str, Any]]
             ) -> dict[str, Any]:
    got: dict[str, Any] = c.guarded(inst, lambda: x.settle(inst, doc, version, claim_id,
                                                            candidates))
    return got


def test_d3c2_d09_settle_fence(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install)
    kb = k["B"]
    # (a) v1 claimed c1 -> committed (the worker delivers); keep its payload for retries
    x.arm_fault(inst, "pause_after_claim")
    doc, _ = ingest(inst, ref, "X01", key=kb, source_id="LTR-D09")
    cl = x.claim(inst)["documents"][0]
    c1 = cl["claim_id"]
    x.arm_fault(inst, None)
    run = x.run_extractor(inst)
    assert [s["document_id"] for s in run["settled"]] == [doc]
    payload = x.idem_row(inst, doc)["result"]["candidates"]
    assert x.attempts(inst, doc, 1)[0]["claim_id"] == c1
    stored = _deliver(inst, doc, 1, c1, payload)       # (c) exact retry before v2 (control)
    assert stored["outcome"] == "replayed"

    def durable(version: int | None = None) -> tuple[Any, ...]:
        """Every durable row of the document but its history (asserted separately)."""
        where = "" if version is None else f"WHERE source_version = {int(version)}"
        return (x.table_dump(inst, "m05_av_candidates", where),
                x.table_dump(inst, "m05_av_document_targets", where),
                x.doc_evidence(inst, ref, doc),
                x.table_dump(inst, "m05_av_extract_idempotency", where),
                x.table_dump(inst, "m05_av_extract_attempts", where),
                x.document(inst, doc, 1), x.document(inst, doc, 2))

    # (b) v2 committed - the legitimate write between (a) and the retries
    doc2, res2 = ingest_run(inst, ref, "X06b2", key=kb, source_id="LTR-D09", version=2)
    assert doc2 == doc and res2["outcome"] == "committed"
    # (c) exact v1 retry -> stored result, no state change (after v2)
    hist_n = len(x.history(inst, doc))
    after_v2 = durable()
    got = _deliver(inst, doc, 1, c1, payload)
    assert got == stored and doc_state(inst, doc, 1) == "settled"
    assert durable() == after_v2
    assert len(x.history(inst, doc)) == hist_n and len(x.attempts(inst, doc, 1)) == 1
    # (d) differing v1 retry -> SETTLE_CONFLICT; snapshot taken AFTER v2, immediately before
    # the conflicting retry; durable rows unchanged; exactly one `conflict` history row
    changed = json.loads(json.dumps(payload))
    changed[0]["outcome"] = "unknown"
    before_conflict = durable()
    hist_before = x.history(inst, doc)
    got = _deliver(inst, doc, 1, c1, changed)
    assert got["outcome"] == "SETTLE_CONFLICT" and x.alerts(inst, ref, "settle_conflict") == 1
    assert durable() == before_conflict
    hist_after = x.history(inst, doc)
    assert hist_after[:len(hist_before)] == hist_before and len(hist_after) == len(hist_before) + 1
    conflict = hist_after[-1]
    assert (conflict["action"], conflict["source_version"]) == ("conflict", 1), conflict
    assert [a["claim_id"] for a in x.attempts(inst, doc, 1)] == [c1]   # no attempt row added
    # (h) unknown claim against the committed identity -> step 2(iii) CLAIM_LOST with ONE
    # attempt row; the repeat -> step 2(ii) returns the SAVED outcome: no new rows at all
    c8 = str(uuid.uuid4())
    before_c8 = durable()
    hist_c8 = x.history(inst, doc)
    got = _deliver(inst, doc, 1, c8, payload)
    assert got["outcome"] == "CLAIM_LOST"
    (row_c8,) = [a for a in x.attempts(inst, doc, 1) if a["claim_id"] == c8]
    assert row_c8["outcome"] == "claim_lost", row_c8
    mid_c8 = durable()
    assert x.history(inst, doc) == hist_c8 and mid_c8[:3] == before_c8[:3]
    got_again = _deliver(inst, doc, 1, c8, payload)
    assert got_again["outcome"] == "CLAIM_LOST" and got_again == got
    assert durable() == mid_c8 and x.history(inst, doc) == hist_c8
    assert [a["outcome"] for a in x.attempts(inst, doc, 1) if a["claim_id"] == c8] == [
        "claim_lost"]
    assert before_c8[:3] == mid_c8[:3]            # candidates, targets, evidence untouched
    # (e) fresh document: v1 claimed c3, not settled; v2 committed; delayed c3 -> SUPERSEDED
    x.arm_fault(inst, "pause_after_claim")
    doc_e, _ = ingest(inst, ref, "X01", key=kb, source_id="LTR-D09e")
    c3 = x.claim(inst)["documents"][0]["claim_id"]
    x.arm_fault(inst, None)
    ingest_run(inst, ref, "X06b2", key=kb, source_id="LTR-D09e", version=2)
    got = _deliver(inst, doc_e, 1, c3, payload)
    assert got["outcome"] == "SUPERSEDED" and doc_state(inst, doc_e, 1) == "superseded"
    assert x.candidates(inst, doc_e, 1) == [] and x.doc_evidence(inst, ref, doc_e) and all(
        e["version"] == 2 for e in x.doc_evidence(inst, ref, doc_e))
    sup = [h for h in x.history(inst, doc_e, 1) if h["action"] == "superseded"]
    assert len(sup) == 1
    obs = [o for o in x.observations(inst) if o["metadata"]["document_id"] == doc_e]
    assert all(o["metadata"]["source_version"] == 2 for o in obs)
    # (f) duplicate c3 -> SUPERSEDED, no new history
    got = _deliver(inst, doc_e, 1, c3, payload)
    assert got["outcome"] == "SUPERSEDED"
    assert len([h for h in x.history(inst, doc_e, 1) if h["action"] == "superseded"]) == 1
    # (g) a different stale claim id on the uncommitted identity -> step 4 CLAIM_LOST
    c9 = str(uuid.uuid4())
    got = _deliver(inst, doc_e, 1, c9, payload)
    assert got["outcome"] == "CLAIM_LOST"
    assert len([h for h in x.history(inst, doc_e, 1) if h["action"] == "superseded"]) == 1
    assert [a["outcome"] for a in x.attempts(inst, doc_e, 1)] == ["superseded", "claim_lost"]


def test_d3c2_d10_disable_during_processing(install: x.D3C2Install) -> None:
    inst, ref, k = arrange(install, types=("M", "B", "N"), routing=s1.routing_staff_b_and_n)
    kb, kn = k["B"], k["N"]
    x.arm_fault(inst, "pause_after_claim")
    doc, _ = ingest(inst, ref, "X21", key=[kb, kn], source_id="LTR-D10")
    cl = x.claim(inst)["documents"][0]
    d1 = cl["claim_id"]
    x.arm_fault(inst, None)
    x.set_extraction(inst, False)
    # the worker computes candidates and delivers d1 while disabled
    run = x.run_extractor(inst)
    (res,) = run["settled"]
    assert res["outcome"] == "DISABLED"
    assert x.candidates(inst, doc) == [] and x.idempotency(inst, doc) is None
    assert [(a["claim_id"], a["outcome"]) for a in x.attempts(inst, doc)] == [(d1, "disabled")]
    assert {t["reason"] for t in x.targets(inst, doc).values()} == {"extraction_disabled"}
    payload_d1 = res.get("candidates_discarded") or []
    got = _deliver(inst, doc, 1, d1, payload_d1)
    assert got["outcome"] == "DISABLED" and len(x.attempts(inst, doc)) == 1
    assert x.review(inst, doc, 1, kn, "no_fact")["outcome"] == "ok"
    x.set_extraction(inst, True)
    run = x.run_extractor(inst)
    (res2,) = run["settled"]
    assert res2["outcome"] == "committed" and res2["accepted"] == [kb]
    d2 = x.doc_row(inst, doc)["claim_id"]
    assert d2 != d1 and x.targets(inst, doc)[kn]["review_outcome"] == "no_fact"
    assert len(x.doc_evidence(inst, ref, doc)) == 1
    payload_d2 = x.idem_row(inst, doc)["result"]["candidates"]
    got = _deliver(inst, doc, 1, d2, payload_d2)
    assert got["outcome"] == "replayed"
    got = _deliver(inst, doc, 1, d1, payload_d1)             # the earlier disabled claim, later
    assert got["outcome"] == "DISABLED" and x.alerts(inst, ref, "settle_conflict") == 0
    assert len(x.doc_evidence(inst, ref, doc)) == 1
    assert [(a["claim_id"], a["outcome"]) for a in x.attempts(inst, doc)] == [
        (d1, "disabled"), (d2, "committed")]
    assert x.targets(inst, doc)[kn]["review_outcome"] == "no_fact"



# ==================================================================================================
# C - green v1r1 correction witnesses (Codex green review 2026-12-04; each fails at 47c0b02)
# ==================================================================================================


def test_d3c2_c01_stale_settlement_serialized_with_reclaim_and_scoped_attempts(
        install: x.D3C2Install) -> None:
    """C01a: a stale settlement (claim c1, lease expired) delivered while another session's
    re-claim transaction (c2) holds the document row must wait for that row and then lose
    (`CLAIM_LOST`); the re-claim keeps the document and c2 commits once. C01b: a claim id of
    ANOTHER document is never a key into saved outcomes: delivering doc B with doc A's
    committed claim id is `CLAIM_LOST` for B (document/version/claim scoped), not A's result."""
    import threading

    inst, ref, k = arrange(install)
    kb = k["B"]
    # a committed document whose delivered payload can be re-used
    doc_a, res_a = ingest_run(inst, ref, "X01", key=kb, source_id="LTR-C01a")
    payload_a = x.idem_row(inst, doc_a)["result"]["candidates"]
    c_a = x.idem_row(inst, doc_a)["claim_id"]
    # C01a
    x.arm_fault(inst, "pause_after_claim")
    doc, _ = ingest(inst, ref, "X01", key=kb, source_id="LTR-C01")
    row = x.claim(inst, owner="w1")["documents"][0]
    c1 = row["claim_id"]
    x.arm_fault(inst, None)
    payload = x.own_candidates(row)                       # the document's OWN candidates (v1r2)
    d.q(inst, "UPDATE {s}.m05_av_documents SET lease_until = clock_timestamp() - interval"
        " '1 second' WHERE document_id = %s", (doc,))
    box: dict[str, Any] = {}

    def stale_settle() -> None:
        try:
            box["result"] = x.settle(inst, doc, 1, c1, payload, owner="w1")
        except BaseException as error:  # noqa: BLE001 - re-raised below
            box["error"] = error

    with sa.runtime_conn(inst) as conn2, conn2.transaction():
        reclaim = d.gw_in(conn2, inst, x.CLAIM_FN, limit=1, lease_seconds=600, owner="w2")
        (row,) = reclaim["documents"]
        c2 = str(row["claim_id"])
        assert str(row["document_id"]) == doc and c2 != c1
        t_ = threading.Thread(target=stale_settle, daemon=True)
        t_.start()
        t_.join(2)
        assert t_.is_alive(), "the stale settlement did not wait for the document row"
    t_.join(20)
    assert not t_.is_alive()
    if "error" in box:
        raise box["error"]
    assert box["result"]["outcome"] == "CLAIM_LOST", box["result"]
    row_d = x.doc_row(inst, doc)
    assert (row_d["state"], row_d["claim_id"]) == ("claimed", c2)
    assert x.idempotency(inst, doc) is None and x.candidates(inst, doc) == []
    assert [(a["claim_id"], a["outcome"]) for a in x.attempts(inst, doc)] == [(c1, "claim_lost")]
    run = x.run_extractor(inst, owner="w2")
    assert [s["document_id"] for s in run["settled"]] == [doc]
    assert [(a["claim_id"], a["outcome"]) for a in x.attempts(inst, doc)] == [
        (c1, "claim_lost"), (c2, "committed")]
    assert len(x.doc_evidence(inst, ref, doc)) == 1
    # C01b: another document's committed claim id against doc B (pending, never claimed)
    doc_b, _ = ingest(inst, ref, "X01", key=kb, source_id="LTR-C01b")
    got = _deliver(inst, doc_b, 1, c_a, payload_a)        # fencing answers before binding
    assert (got["outcome"], got["document_id"]) == ("CLAIM_LOST", doc_b), got
    assert x.idempotency(inst, doc_b) is None and x.candidates(inst, doc_b) == []
    assert x.doc_row(inst, doc_b)["state"] == "pending"
    assert [(a["document_id"], a["outcome"]) for a in x.attempts(inst, doc_b)] == [
        (doc_b, "claim_lost")]
    assert x.idem_row(inst, doc_a)["claim_id"] == c_a               # A untouched
    got2 = _deliver(inst, doc_b, 1, c_a, payload_a)                 # the saved B outcome
    assert got2 == got and len(x.attempts(inst, doc_b)) == 1


def test_d3c2_c02_no_adapter_polls_do_not_churn_and_pinned_claims_survive(
        install: x.D3C2Install) -> None:
    """C02a: with zero enabled adapters, repeated polls neither reopen nor re-fail a
    `no_adapters` document (history stays one row) and a later document fails once too; the
    first poll after an adapter returns settles both. C02b: a live claim whose PINNED set is
    non-empty settles under that set although the live catalogue emptied meanwhile. C02c: a
    disabled UNTARGETED ingest (zero target rows) is reopened once extraction is enabled."""
    inst, ref, k = arrange(install, types=("M", "B", "N"), routing=s1.routing_staff_b_and_n)
    kb, kn = k["B"], k["N"]
    # C02b first (needs the adapters): claim, then empty the live catalogue, then settle
    x.arm_fault(inst, "pause_after_claim")
    doc_p, _ = ingest(inst, ref, "X01", key=kb, source_id="LTR-C02p")
    claimed = x.claim(inst)
    pinned = [a["adapter_id"] for a in claimed["documents"][0]["adapter_set"]]
    assert pinned == ["stub-pattern", "stub-table"]
    x.arm_fault(inst, None)
    x.set_adapter(inst, "stub-pattern", "1", enabled=False)
    x.set_adapter(inst, "stub-table", "1", enabled=False)
    run = x.run_extractor(inst)
    assert [s["document_id"] for s in run["settled"]] == [doc_p] and \
        run["settled"][0]["outcome"] == "committed"
    assert sorted(ca["adapter_id"] for ca in x.candidates(inst, doc_p)) == sorted(pinned)
    assert [h["action"] for h in x.history(inst, doc_p)] == ["settled"]
    # C02a: zero adapters, three polls, a second document, no churn
    doc1, _ = ingest(inst, ref, "X21", key=[kb, kn], source_id="LTR-C02a1")
    for _ in range(3):
        assert x.run_extractor(inst).get("claimed", 0) == 0
    assert [h["action"] for h in x.history(inst, doc1)] == ["no_adapters"]
    assert x.doc_row(inst, doc1)["state"] == "review_required"
    doc2, _ = ingest(inst, ref, "X01", key=kb, source_id="LTR-C02a2")
    for _ in range(2):
        assert x.run_extractor(inst).get("claimed", 0) == 0
    assert [h["action"] for h in x.history(inst, doc1)] == ["no_adapters"]
    assert [h["action"] for h in x.history(inst, doc2)] == ["no_adapters"]
    x.set_adapter(inst, "stub-pattern", "1", enabled=True)
    run = x.run_extractor(inst)
    assert {s["document_id"] for s in run["settled"]} == {doc1, doc2}
    assert [h["action"] for h in x.history(inst, doc1)] == ["no_adapters",
                                                              "reopened_after_enable", "settled"]
    assert sum(1 for h in x.history(inst, doc2) if h["action"] == "no_adapters") == 1
    # C02c: disabled untargeted intake -> zero targets; enable -> claimed, targets resolved
    x.set_adapter(inst, "stub-table", "1", enabled=True)
    x.set_extraction(inst, False)
    doc3, _ = ingest(inst, ref, "X01", key=None, source_id="LTR-C02c")
    assert doc_state(inst, doc3) == "review_required" and x.targets(inst, doc3) == {}
    assert x.doc_row(inst, doc3)["reason"] == "extraction_disabled"
    assert x.run_extractor(inst).get("claimed", 0) == 0
    x.set_extraction(inst, True)
    run = x.run_extractor(inst)
    assert [s["document_id"] for s in run["settled"]] == [doc3]
    assert set(x.targets(inst, doc3)) >= {kb}                 # resolved at the claim
    assert [h["action"] for h in x.history(inst, doc3)][-2:] == ["reopened_after_enable",
                                                                  "settled"]


@pytest.mark.parametrize("group", ["shape", "null_safe", "binding"])
def test_d3c2_c03_candidate_projection_is_closed_before_any_durable_write(
        install: x.D3C2Install, group: str) -> None:
    """C03 (green v1r1 + v1r2): the settle gateway accepts only the closed, typed candidate
    projection, BOUND to the locked document and its pinned claim. (a) shape: an extra
    top-level field, an extra nested field in `proposed` / `validation` / `fact`, or a missing
    required field is MALFORMED before any write; (b) null-safe nested members: an invalid
    marker without `valid`, an adapter entry without `version`, a null grounding stage and a
    null normalization entry are each MALFORMED (not silently skipped); (c) binding: another
    document's committed candidates, a fact whose origin / text digest / adapter list differ
    from the locked row, or a candidate from an adapter outside the pinned set are MALFORMED
    with nothing written. The positive control is the receiving document's OWN candidates; its
    replay carries the approved, bound projection only."""
    inst, ref, k = arrange(install)
    kb = k["B"]
    doc_other, _ = ingest_run(inst, ref, "X01", key=kb, source_id="LTR-C03ok")
    foreign = x.idem_row(inst, doc_other)["result"]["candidates"]
    x.arm_fault(inst, "pause_after_claim")
    doc, _ = ingest(inst, ref, "X01", key=kb, source_id="LTR-C03")
    row = x.claim(inst)["documents"][0]
    c1 = row["claim_id"]
    x.arm_fault(inst, None)
    good = x.own_candidates(row)                           # the receiving document's own payload
    assert any(r["is_fact"] for r in good)
    assert all(r["fact"]["origin"] == f"doc:{doc}" for r in good if r["is_fact"])
    assert all(f["fact"]["origin"] == f"doc:{doc_other}" for f in foreign if f["is_fact"])

    def durable() -> tuple[Any, ...]:
        return (x.table_dump(inst, "m05_av_candidates"),
                x.table_dump(inst, "m05_av_document_targets"),
                x.table_dump(inst, "m05_av_extract_attempts"),
                x.table_dump(inst, "m05_av_extract_idempotency"), x.history(inst, doc))

    before = durable()

    def bad(mutate: Any) -> list[dict[str, Any]]:
        rows = json.loads(json.dumps(good))
        mutate(rows[0] if not rows[0]["is_fact"] or len(rows) == 1 else rows[0],
               next(r for r in rows if r["is_fact"]))
        return rows

    # (a) shape
    def extra_top(r: dict[str, Any], _f: dict[str, Any]) -> None:
        r["note"] = "QZX-SENTINEL-C03-TOP"

    def extra_proposed(r: dict[str, Any], _f: dict[str, Any]) -> None:
        r["proposed"]["memo"] = "QZX-SENTINEL-C03-PROP"

    def extra_validation(r: dict[str, Any], _f: dict[str, Any]) -> None:
        r["validation"]["grounding"]["memo"] = "QZX-SENTINEL-C03-VAL"

    def extra_fact(_r: dict[str, Any], f: dict[str, Any]) -> None:
        f["fact"]["memo"] = "QZX-SENTINEL-C03-FACT"

    def fact_on_nonfact(r: dict[str, Any], f: dict[str, Any]) -> None:
        r["is_fact"] = False
        r["fact"] = {"memo": "QZX-SENTINEL-C03-FACT"}

    def missing_outcome(r: dict[str, Any], _f: dict[str, Any]) -> None:
        del r["outcome"]

    def text_field(r: dict[str, Any], _f: dict[str, Any]) -> None:
        r["proposed"]["quote"] = "QZX-SENTINEL-C03-QUOTE"

    # (b) null-safe nested members
    def marker_without_valid(r: dict[str, Any], _f: dict[str, Any]) -> None:
        r["proposed"]["scope"] = {"provider": {"digest": "a" * 64}}

    def adapter_without_version(_r: dict[str, Any], f: dict[str, Any]) -> None:
        f["fact"]["adapters"] = [{"id": "stub-pattern"}]

    def null_grounding_stage(r: dict[str, Any], _f: dict[str, Any]) -> None:
        r["validation"]["grounding"]["contains"] = None

    def null_normalization_entry(r: dict[str, Any], _f: dict[str, Any]) -> None:
        r["validation"]["normalization"]["applied"] = [None]

    def fact_scope_marker(_r: dict[str, Any], f: dict[str, Any]) -> None:
        f["fact"]["scope"] = {"provider": {"valid": False}}

    # (c) binding to the locked document and the pinned claim
    def other_origin(_r: dict[str, Any], f: dict[str, Any]) -> None:
        f["fact"]["origin"] = f"doc:{doc_other}"

    def other_digest(_r: dict[str, Any], f: dict[str, Any]) -> None:
        f["fact"]["text_digest"] = "b" * 64

    def other_observed(_r: dict[str, Any], f: dict[str, Any]) -> None:
        f["fact"]["observed_at"] = None

    def fewer_adapters(_r: dict[str, Any], f: dict[str, Any]) -> None:
        f["fact"]["adapters"] = f["fact"]["adapters"][:1]

    def unpinned_adapter(r: dict[str, Any], _f: dict[str, Any]) -> None:
        r["adapter_id"] = "stub-other"

    def unpinned_version(r: dict[str, Any], _f: dict[str, Any]) -> None:
        r["adapter_version"] = "9"

    mutations = {
        "shape": (extra_top, extra_proposed, extra_validation, extra_fact, fact_on_nonfact,
                  missing_outcome, text_field),
        "null_safe": (marker_without_valid, adapter_without_version, null_grounding_stage,
                      null_normalization_entry, fact_scope_marker),
        "binding": (other_origin, other_digest, other_observed, fewer_adapters,
                    unpinned_adapter, unpinned_version),
    }[group]
    for mutate in mutations:
        code = c.code_of(lambda mutate=mutate: x.settle(inst, doc, 1, c1, bad(mutate)))
        assert code == "COMMAND_MALFORMED", (mutate.__name__, code)
    if group == "binding":
        # another document's committed candidates, verbatim
        code = c.code_of(lambda: x.settle(inst, doc, 1, c1, foreign))
        assert code == "COMMAND_MALFORMED", ("foreign payload", code)
    assert durable() == before
    assert doc_state(inst, doc) == "claimed" and x.sentinel_hits(inst) == {}
    assert x.sentinel_hits(inst, "QZX") == {}
    got = _deliver(inst, doc, 1, c1, good)
    assert got["outcome"] == "committed"
    replay = _deliver(inst, doc, 1, c1, good)
    assert replay["outcome"] == "replayed" and "QZX" not in json.dumps(replay)
    stored = x.idem_row(inst, doc)["result"]["candidates"]
    assert all(set(r_) <= {"question_key", "question_type", "adapter_id", "adapter_version",
                           "template_version", "item_ordinal", "output_kind", "proposed",
                           "validation", "outcome", "reason", "untrusted_content_noted",
                           "is_fact", "question_outcome", "question_reason", "fact"}
               for r_ in stored)
    pinned = sorted((a["adapter_id"], a["adapter_version"]) for a in row["adapter_set"])
    for r_ in stored:
        assert (r_["adapter_id"], r_["adapter_version"]) in pinned
        if r_["is_fact"]:
            assert r_["fact"]["origin"] == f"doc:{doc}"
            assert r_["fact"]["text_digest"] == row["text_digest"]
            assert sorted((a["id"], a["version"]) for a in r_["fact"]["adapters"]) == pinned
    ev = x.doc_evidence(inst, ref, doc)
    assert len(ev) == 1 and x.doc_evidence(inst, ref, doc_other) != ev


def test_d3c2_c04_ingest_validates_keys_and_typed_provenance(install: x.D3C2Install) -> None:
    """C04a: a well-formed question key that is not a current question of the appointment is
    MALFORMED(['question_keys']) at ingest (the stale key of D07(d) is ingested while current
    and superseded at settle); C04b: provenance is typed at ingest - a missing or unknown
    `observed_at_source` / `origin` is MALFORMED, naming the field."""
    inst, ref, k = arrange(install)
    kb = k["B"]
    stale_key = "f" * 64
    got = x.ingest(inst, x.ingest_body(ref, "X01", source_id="LTR-C04a", question_keys=[stale_key]))
    assert (d.outcome(got), got.get("fields")) == ("MALFORMED", ["question_keys"]), got
    assert x.document(inst, str(d.q(inst, "SELECT {s}.av_doc_id(%s, %s)",
                                    ("payer_letter", "LTR-C04a"))[0][0])) is None
    prov = x.provenance()
    del prov["observed_at_source"]
    got = x.ingest(inst, x.ingest_body(ref, "X01", source_id="LTR-C04b", question_keys=[kb],
                                       prov=prov))
    assert d.outcome(got) == "MALFORMED" and "provenance.observed_at_source" in got["fields"], got
    got = x.ingest(inst, x.ingest_body(ref, "X01", source_id="LTR-C04c", question_keys=[kb],
                                       prov={**x.provenance(), "observed_at_source": "guess"}))
    assert d.outcome(got) == "MALFORMED" and "provenance.observed_at_source" in got["fields"], got
    got = x.ingest(inst, x.ingest_body(ref, "X01", source_id="LTR-C04d", question_keys=[kb],
                                       prov={"payer_id": x.PAYER,
                                             "observed_at_source": "letter_date"}))
    assert d.outcome(got) == "MALFORMED" and "provenance.origin" in got["fields"], got
    # the valid form still ingests and settles
    doc, res = ingest_run(inst, ref, "X01", key=kb, source_id="LTR-C04e")
    assert res["accepted"] == [kb]

def test_d3c2_c05_exact_intake_replay_survives_question_retirement(
        install: x.D3C2Install) -> None:
    """C05 (green v1r2): an exact retry of an already ingested request replays
    `already_current` without writes even after its question retired; a FRESH intake naming
    that retired key is still MALFORMED(['question_keys'])."""
    inst, ref, k = arrange(install)
    kb = k["B"]
    body = x.ingest_body(ref, "X01", source_id="LTR-C05", question_keys=[kb])
    first = x.ingest(inst, body)
    assert d.outcome(first) == "created"
    doc = first["document_id"]
    assert d.outcome(d.services_put(inst, ref, 2, [])) == "applied"      # K_B retires
    d.sync(inst, ref)
    assert kb not in {str(r_[0]) for r_ in d.q(
        inst, "SELECT q.value ->> 'question_key' FROM jsonb_array_elements("
              "{s}.av_extract_questions(%s)) AS q(value)", (ref,))}
    snapshot = (x.doc_row(inst, doc), x.history(inst, doc), x.table_dump(inst, "m05_av_documents"),
                x.table_dump(inst, "m05_av_document_targets"), x.table_dump(inst, "m05_av_alerts"))
    retry = x.ingest(inst, body)
    assert d.outcome(retry) == "already_current", retry
    assert retry["document_id"] == doc
    assert (x.doc_row(inst, doc), x.history(inst, doc), x.table_dump(inst, "m05_av_documents"),
            x.table_dump(inst, "m05_av_document_targets"),
            x.table_dump(inst, "m05_av_alerts")) == snapshot
    fresh = x.ingest(inst, x.ingest_body(ref, "X01", source_id="LTR-C05b", question_keys=[kb]))
    assert (d.outcome(fresh), fresh.get("fields")) == ("MALFORMED", ["question_keys"]), fresh
    assert x.document(inst, str(d.q(inst, "SELECT {s}.av_doc_id(%s, %s)",
                                    ("payer_letter", "LTR-C05b"))[0][0])) is None


# ==================================================================================================
# G - controls
# ==================================================================================================


def test_d3c2_g01_control_baseline_preserved(install_d3c1: c.D3CInstall) -> None:
    """CONTROL (class A): the D1 required criteria, the D2 reference bundle as set by the D3c-1
    fixture, and the D3c-1 W13 arrangement are untouched by the D3c-2 tree. Passes on 1e2bd06
    (it runs on the D3c-1 install, so it is reachable on the baseline)."""
    from haloflow.m05.assessment import bundle as bundle_mod

    assert bundle_mod.REQUIRED_CRITERIA == ("acceptance", "freshness", "obligation",
                                            "action_priority")
    inst, ref, _p, _rev = s1.setup(install_d3c1, routing=s1.routing_no_benefit, settle_b=False)
    (policy,) = d.q(inst, "SELECT policy FROM {s}.m05_av_settings")[0]
    expected = c.policy_bundle(("M", "B", "N"))
    assert policy["rules"] == expected["rules"], "D2 bundle values changed"
    s1.pass_(inst, ref)
    assert [i[2] for i in c.av_items(inst, ref)] == ["av_verification"]


def test_d3c2_g02_gating_and_upgrade(baseline: x.BaselineInstall) -> None:
    from haloflow.synthetic.composition import build_synthetic_registry

    with pytest.raises(ValueError):
        build_synthetic_registry(**c.E_CHAIN, include_d3a=True, include_d3b=True,
                                 include_d3c=False, include_d3c2=True)
    assert int(x.baseline_registry().target_version) == x.BASELINE_TARGET
    assert int(x.d3c2_registry().target_version) == x.D3C2_TARGET
    inst = d.ready(baseline)
    before = c.all_functions(inst)
    assert not any(fn in before for fn in x.NEW_GATEWAYS)
    x.upgrade_to_d3c2(inst)
    after = c.all_functions(inst)
    assert set(x.NEW_GATEWAYS) <= after
    tables = {str(r[0]) for r in d.q(inst, "SELECT table_name FROM information_schema.tables"
                                          " WHERE table_schema = %s", (inst.schema,))}
    assert set(x.NEW_TABLES) <= tables
    assert x.installed_target(inst) == x.D3C2_TARGET


def test_d3c2_g03_rendered_tables_equal_constants(install: x.D3C2Install) -> None:
    import importlib

    m = importlib.import_module("haloflow.m05.av_extract")
    inst = d.ready(install)
    rows = d.q(inst, "SELECT table_name, body FROM {s}.m05_av_extract_tables ORDER BY 1")
    rendered = {str(r[0]): r[1] for r in rows}
    expected = {"FINDING_PHRASES_V1": m.FINDING_PHRASES_V1, "DOMAIN_TOKENS_V1": m.DOMAIN_TOKENS_V1,
                "N_SELF_SUFFICIENT": list(m.N_SELF_SUFFICIENT), "AUTHORITY_V1": m.AUTHORITY_V1,
                "AUTH_LABELS_V1": list(m.AUTH_LABELS_V1), "HEDGE_CUES_V1": list(m.HEDGE_CUES_V1),
                "IMPERATIVE_CUES_V1": list(m.IMPERATIVE_CUES_V1),
                "HISTORICAL_CUES_V1": list(m.HISTORICAL_CUES_V1),
                "NORMALIZATION_V1": m.NORMALIZATION_V1, "REASONS": list(m.REASONS)}
    assert json.loads(json.dumps(expected)) == rendered
    assert tuple(m.REASONS) == x.REASONS
