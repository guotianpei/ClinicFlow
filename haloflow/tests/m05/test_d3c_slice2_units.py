"""D3c-2 pure (no-database) rows: X10u, X13p1-p4, G03 (Python side), G04 (static).

RED BY DESIGN on 1e2bd06: `haloflow.m05.av_extract` does not exist (ModuleNotFoundError is the
expected first cause of every row here). Governing: packet v1 + v1r1 + v1r2 + freeze
(ee57ec11...). Locators are code points, half-open."""

from __future__ import annotations

import ast
import importlib
import pathlib
import re
from typing import Any

import d3c2_support as x
import pytest

SRC = pathlib.Path(__file__).resolve().parents[2] / "src" / "haloflow" / "m05"


def mod() -> Any:
    return importlib.import_module("haloflow.m05.av_extract")


def canonical(questions: list[dict[str, Any]], text_key: str) -> dict[str, Any]:
    text = x.nfc(x.TEXT[text_key])
    return {"document": {"document_id": "00000000-0000-4000-8000-00000000d0c1",
                         "source_version": 1, "source_class": "payer_letter", "text": text,
                         "text_digest": x.digest(text)}, "questions": questions}


def trusted(observed: str | None = "2026-11-26T00:00:00.000000Z", **prov: Any) -> dict[str, Any]:
    return {"source_class": "payer_letter", "observed_at": observed,
            "provenance": x.provenance(**prov) if prov else x.provenance(),
            "environment": "simulated"}


KA: str = "a" * 64
KB: str = "b" * 64
Q_A: dict[str, Any] = {"question_key": KA, "type": "A", "scope": {"procedure_code": x.CODE,
                                                            "coverage_id": "COV-SYN-ANTHEM"},
       "payer_id": x.PAYER, "product": None}
Q_B: dict[str, Any] = {"question_key": KB, "type": "B", "scope": {"procedure_code": x.CODE,
                                                            "coverage_id": "COV-SYN-ANTHEM"},
       "payer_id": x.PAYER, "product": None}


def out(adapter: str, version: str, items: list[dict[str, Any]]) -> dict[str, Any]:
    return {"adapter_id": adapter, "adapter_version": version, "template_version": None,
            "items": items}


def result_for(res: Any, key: str) -> tuple[str, str]:
    q = res["questions"][key]
    return str(q["outcome"]), str(q["reason"]) if q.get("reason") else ""


# --- X10u: the agreement predicate on already-grounded results --------------------------------


def test_d3c2_x10u_agreement_unit() -> None:
    m = mod()
    a7, c3 = x.span(x.TEXT["X10c"], x.AUTH_A7), x.span(x.TEXT["X10c"], x.AUTH_C3)
    appr = x.span(x.TEXT["X10c"], "approved")
    it_a7 = x.item(KA, "approved", appr, reference=x.ref_item(x.AUTH_A7, a7),
                   scope_locator=x.HEADER_LOC)
    it_c3 = x.item(KA, "approved", appr, reference=x.ref_item(x.AUTH_C3, c3),
                   scope_locator=x.HEADER_LOC)
    can = canonical([Q_A], "X10c")
    # differing only in reference.value -> line 8
    res = m.validate_candidates(can, [out("stub-pattern", "1", [it_a7]),
                                      out("stub-table", "1", [it_c3])], trusted=trusted(),
                                now="2026-12-03T00:00:00.000000Z")
    assert result_for(res, KA) == ("unknown", "adapter_disagreement")
    # identical -> accepted
    res = m.validate_candidates(can, [out("stub-pattern", "1", [it_a7]),
                                      out("stub-table", "1", [it_a7])], trusted=trusted(),
                                now="2026-12-03T00:00:00.000000Z")
    assert result_for(res, KA) == ("accepted", "")
    assert res["questions"][KA]["fact"]["reference"] == x.AUTH_A7
    # an extra advisory item beside exactly one extraction does not break agreement
    advisory = {"question_key": KA, "kind": "summary"}
    res = m.validate_candidates(can, [out("stub-pattern", "1", [it_a7, advisory]),
                                      out("stub-table", "1", [it_a7])], trusted=trusted(),
                                now="2026-12-03T00:00:00.000000Z")
    assert result_for(res, KA) == ("accepted", "")
    # two-to-one split -> still line 8, zero facts
    res = m.validate_candidates(can, [out("stub-pattern", "1", [it_a7]),
                                      out("stub-table", "1", [it_c3]),
                                      out("stub-table", "2", [it_a7])], trusted=trusted(),
                                now="2026-12-03T00:00:00.000000Z")
    assert result_for(res, KA) == ("unknown", "adapter_disagreement")
    assert res["questions"][KA].get("fact") is None


# --- X13p: product binding on the pure validator (the DB fixture has NULL product) -------------


def _b_with_product(product: str | None) -> dict[str, Any]:
    return {**Q_B, "product": product}


def _header_text(product: str) -> str:
    return (f"Plan: SYN-ANTHEM | Product: {product} | Coverage: COV-SYN-ANTHEM | Benefit summary\n"
            "CPT 99213 is a covered benefit under plan SYN-ANTHEM, effective 01/01/2026.\n")


@pytest.mark.parametrize(("row", "header_product", "prov_product", "expected"), [
    ("p1", "SYN-GOLD", "SYN-GOLD", ("accepted", "")),
    ("p2", "SYN-SILVER", "SYN-SILVER", ("clarification", "coverage_mismatch")),
    ("p3", "SYN-GOLD", None, ("accepted", "")),
    ("p4", "SYN-SILVER", "SYN-GOLD", ("clarification", "coverage_mismatch")),
    ("p5", None, None, ("clarification", "coverage_mismatch")),   # green v1r1: positive binding
])
def test_d3c2_x13p_product_binding(row: str, header_product: str | None, prov_product: str | None,
                                   expected: tuple[str, str]) -> None:
    m = mod()
    text = x.nfc(_header_text(header_product) if header_product else x.TEXT["X01"])
    header_end = text.index("\n")
    phrase = (text.index(x.COVERED), text.index(x.COVERED) + len(x.COVERED))
    q = _b_with_product("SYN-GOLD")
    can = {"document": {"document_id": "00000000-0000-4000-8000-00000000d0c2",
                        "source_version": 1, "source_class": "payer_letter", "text": text,
                        "text_digest": x.digest(text)}, "questions": [q]}
    it = x.item(str(q["question_key"]), "covered", phrase, scope_locator=(0, header_end))
    res = m.validate_candidates(
        can, [out("stub-pattern", "1", [it]), out("stub-table", "1", [it])],
        trusted=trusted(product=prov_product) if prov_product else trusted(),
        now="2026-12-03T00:00:00.000000Z")
    assert result_for(res, str(q["question_key"])) == expected, row


def test_d3c2_x13_provenance_precedence_unit() -> None:
    """Undated EMR copy WITH payer provenance -> observation_time_unknown; without payer
    provenance -> provenance_missing (authority decides first); patient text ->
    source_not_authoritative even with a perfect item."""
    m = mod()
    KM = "c" * 64  # noqa: N806
    q_m: dict[str, Any] = {"question_key": KM, "type": "M", "payer_id": x.PAYER,
                           "scope": {"coverage_id": "COV-SYN-ANTHEM"}, "product": None}
    text = x.nfc(x.TEXT["X13b"])
    it = x.item(KM, "active", x.span(text, "active"), scope={})
    can = {"document": {"document_id": "00000000-0000-4000-8000-00000000d0c3",
                        "source_version": 1, "source_class": "emr_text", "text": text,
                        "text_digest": x.digest(text)}, "questions": [q_m]}
    outs = [out("stub-pattern", "1", [it]), out("stub-table", "1", [it])]
    res = m.validate_candidates(can, outs, trusted={
        "source_class": "emr_text", "observed_at": None, "environment": "simulated",
        "provenance": x.provenance(origin="emr_copy", payer_id=x.PAYER, source="emr_field")},
        now="2026-12-03T00:00:00.000000Z")
    assert result_for(res, KM) == ("unknown", "observation_time_unknown")
    res = m.validate_candidates(can, outs, trusted={
        "source_class": "emr_text", "observed_at": "2026-11-20T00:00:00.000000Z",
        "environment": "simulated",
        "provenance": x.provenance(origin="emr_copy", payer_id=None, source="emr_field")},
        now="2026-12-03T00:00:00.000000Z")
    assert result_for(res, KM) == ("clarification", "provenance_missing")
    res = m.validate_candidates(can, outs, trusted={
        "source_class": "patient_provided", "observed_at": "2026-11-20T00:00:00.000000Z",
        "environment": "simulated",
        "provenance": x.provenance(origin="patient", payer_id=None, source="unknown")},
        now="2026-12-03T00:00:00.000000Z")
    assert result_for(res, KM) == ("clarification", "source_not_authoritative")


# --- G03 (Python side): table disjointness, the N exception, reasons, FINDINGS reuse ----------


def test_d3c2_g03_constant_tables() -> None:
    m = mod()
    from haloflow.m05.av_slice3_units import FINDINGS

    assert m.FINDINGS is FINDINGS
    phrases = {p for t in m.FINDING_PHRASES_V1 for (p, _f) in m.FINDING_PHRASES_V1[t]}
    phrase_tokens = {tok for p in phrases for tok in p.split()}
    domain = {tok for t in m.DOMAIN_TOKENS_V1 for tok in m.DOMAIN_TOKENS_V1[t]}
    assert not (domain & phrase_tokens), domain & phrase_tokens   # whole-token disjoint
    assert set(m.N_SELF_SUFFICIENT) == {"in-network", "out-of-network"}
    assert tuple(m.REASONS) == x.REASONS
    # GREEN CORRECTION (disclosed, 2026-12-04): the packet's §1.1 lists A `approved` among the
    # findings "reused from av_slice3_units.FINDINGS", but that frozen constant is
    # ('required', 'not_required', 'conditional') and may not change (t186 renders it). The
    # validator's per-type set is therefore `FINDINGS_BY_TYPE_V1` = FINDINGS by identity plus
    # A `approved` (the finding the D3c-1 staff contract already admits) - pinned exactly.
    assert set(m.FINDINGS_BY_TYPE_V1) == set(FINDINGS)
    for t in FINDINGS:
        extra = tuple(f for f in m.FINDINGS_BY_TYPE_V1[t] if f not in FINDINGS[t])
        assert extra == (("approved",) if t == "A" else ()), (t, extra)
    for t, entries in m.FINDING_PHRASES_V1.items():
        for _p, finding in entries:
            assert finding in m.FINDINGS_BY_TYPE_V1[t], (t, finding)
    assert "prior authorization" in {p.lower() for p in m.DOMAIN_TOKENS_V1["A"]} \
        or "authorization" in m.DOMAIN_TOKENS_V1["A"]
    assert "prior" not in {c.lower() for c in m.HISTORICAL_CUES_V1}   # freeze: 'prior' is domain
    assert re.fullmatch(m.AUTH_REF_RE, x.AUTH_A7) and not re.fullmatch(m.AUTH_REF_RE, "A7")


# --- G04: static controls on the new module(s) ---------------------------------------------------


FORBIDDEN_IMPORTS = {"haloflow.m05.av_units", "haloflow.m05.av_statements", "psycopg",
                     "subprocess", "importlib", "os", "socket", "sys"}
FORBIDDEN_CALLS = {"eval", "exec", "compile", "__import__"}


def test_d3c2_g04_static_controls() -> None:
    path = SRC / "av_extract.py"
    assert path.exists(), "haloflow/m05/av_extract.py is missing"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    calls: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            calls.add(node.func.id)
    assert not (imported & FORBIDDEN_IMPORTS), imported & FORBIDDEN_IMPORTS
    assert not any(i.startswith("haloflow.m05.av_") and i != "haloflow.m05.av_slice3_units"
                   for i in imported), imported
    assert not (calls & FORBIDDEN_CALLS), calls & FORBIDDEN_CALLS
    # an adapter output with code-shaped text is a string in a {valid:false} projection only
    m = mod()
    text = x.nfc(x.TEXT["X01"])
    q = Q_B
    bad = x.item(str(q["question_key"]), "__import__('os')", x.span(text, x.COVERED),
                 scope_locator=x.HEADER_LOC)
    res = m.validate_candidates(canonical([q], "X01"), [out("stub-pattern", "1", [bad]),
                                                         out("stub-table", "1", [bad])],
                                trusted=trusted(), now="2026-12-03T00:00:00.000000Z")
    cand = res["candidates"][0]
    assert cand["proposed"]["finding"] == {"valid": False}
    assert "__import__" not in repr(cand)
    assert result_for(res, str(q["question_key"])) == ("unknown", "finding_unknown")
