"""HX1: D3c-2 helper EXECUTE closure at t219 (package v1r1 section 5; Codex ALIGN for CP0
42ae3c47). Synthetic only.

HX-T1  runtime EXECUTE set at t219 == the reviewed constant AND == captured t218 - CLOSED_15.
HX-T2  no tenant function has a NULL proacl or a PUBLIC EXECUTE entry at t219.
HX-T3  per closed signature (15 ids): t218 privilege true and the actual runtime call does NOT
       fail with this function's boundary denial; t219 privilege false and the actual runtime
       call fails 42501 with primary message `permission denied for function <name>`.
HX-T4  control: av_doc_text_canon succeeds for runtime at t218 (the call reaches the body).
HX-T5  control: the fault seam fails INSIDE its body at t218 (a table denial, not a function
       denial).
HX-T6  function ACLs identical across fresh t219, upgrade 215 -> 219 and upgrade 218 -> 219.
HX-T9  owner keeps EXECUTE on all 15 and can call one; a real gateway (document ingest, which
       reaches av_doc_text_canon / av_doc_id / av_extract_questions) still applies at t219.
Plus composition rows: include_hx1 defaults off, needs include_d3c3, targets 219.

Every observation for BOTH targets and all 15 identities is gathered and written to
`hx1_acl_evidence.json` (HX1_EVIDENCE_DIR) by the module fixture BEFORE any assertion runs, so a
failing RED assertion never prevents recording the other target's actual call.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import d3a_support as d
import d3c3_support as z
import hx1_support as h
import m02_support
import pytest
import sa_support as sa

pytestmark = pytest.mark.postgres


def _open(gen: Iterator[Any]) -> tuple[Any, Iterator[Any]]:
    return next(gen), gen


def _close(gen: Iterator[Any]) -> None:
    next(gen, None)


@pytest.fixture(scope="module")
def observed(request: pytest.FixtureRequest, m02_ids: m02_support.Identities, m05_reset: Any,
             tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, Any]]:
    before, gen_b = _open(z.module_install(request, m02_ids, m05_reset, "hx1-obs-t218"))
    after, gen_a = _open(h.module_install(request, m02_ids, m05_reset, "hx1-obs-t219"))
    try:
        doc: dict[str, Any] = {"targets": {}}
        for label, inst, expected in (("t218", before, z.D3C3_TARGET),
                                      ("t219", after, h.HX1_TARGET)):
            d.ready(inst)
            doc["targets"][label] = {
                "recorded_version": h.recorded_version(inst), "expected_version": expected,
                **h.observe(inst),
                "runtime_execute_set": sorted(map(list, h.runtime_execute_set(inst))),
                "public_or_null": sorted(map(list, h.public_or_null(inst)))}
        doc["evidence_path"] = str(h.write_evidence(tmp_path_factory.mktemp("hx1"), doc))
        doc["_installs"] = {"t218": before, "t219": after}
        yield doc
    finally:
        _close(gen_a)
        _close(gen_b)


def _fn(observed: dict[str, Any], target: str, name: str) -> dict[str, Any]:
    entry: dict[str, Any] = observed["targets"][target]["functions"][name]
    return entry


def _set(observed: dict[str, Any], target: str, key: str) -> set[tuple[str, str]]:
    return {(str(a), str(b)) for a, b in observed["targets"][target][key]}


# --- composition --------------------------------------------------------------------------------


def test_hx1_c01_flag_defaults_off_requires_d3c3_and_targets_219() -> None:
    from haloflow.synthetic.composition import build_synthetic_registry

    assert int(z.d3c3_registry().target_version) == z.D3C3_TARGET       # default: no HX1
    assert int(h.hx1_registry().target_version) == h.HX1_TARGET
    with pytest.raises(ValueError):
        build_synthetic_registry(**z._flags(), include_hx1=True)  # noqa: SLF001
    from haloflow.m05.av_acl_units import HX1_TENANT_MIGRATIONS

    assert set(HX1_TENANT_MIGRATIONS) == {"t219_m05_av_helper_acl_closure"}


def test_hx1_c02_installs_are_real_targets(observed: dict[str, Any]) -> None:
    for target in ("t218", "t219"):
        t = observed["targets"][target]
        assert t["recorded_version"] == t["expected_version"], (target, t["recorded_version"])


# --- HX-T1 / HX-T2 --------------------------------------------------------------------------------


def test_hx1_t1_runtime_execute_set_equals_reviewed_constant_and_baseline_minus_15(
        observed: dict[str, Any]) -> None:
    got = _set(observed, "t219", "runtime_execute_set")
    base = _set(observed, "t218", "runtime_execute_set")
    intended = set(h.HX1_INTENDED)
    assert got == intended, {"extra": sorted(got - intended), "missing": sorted(intended - got)}
    assert base >= h.CLOSED_15, sorted(h.CLOSED_15 - base)
    expected = base - h.CLOSED_15
    assert got == expected, {"extra": sorted(got - expected), "missing": sorted(expected - got)}


def test_hx1_t2_no_public_or_null_function_acl(observed: dict[str, Any]) -> None:
    assert _set(observed, "t219", "public_or_null") == set()


# --- HX-T3 / HX-T4 / HX-T5 ------------------------------------------------------------------------


@pytest.mark.parametrize("name", [n for n, _a, _t in h.CLOSED])
def test_hx1_t3_function_boundary_denial(observed: dict[str, Any], name: str) -> None:
    b, a = _fn(observed, "t218", name), _fn(observed, "t219", name)
    for target, entry in (("t218", b), ("t219", a)):
        assert entry["oid"] is not None, (target, entry)
        assert entry["arity_conflicts"] == [], (target, entry["arity_conflicts"])
    assert b["runtime_privilege"] is True, b
    assert not h.is_function_denial(b["runtime_call"], name), b["runtime_call"]
    call = a["runtime_call"]
    assert a["runtime_privilege"] is False, {"proacl_t218": b["proacl"],
                                             "proacl_t219": a["proacl"], "t219_call": call}
    assert call.get("sqlstate") == "42501", call
    assert call.get("message") == h.denial_message(name), call


def test_hx1_t3b_other_overload_privilege_unchanged(observed: dict[str, Any]) -> None:
    for key in ("av_doc_history(uuid)",):
        b = observed["targets"]["t218"]["other_overloads"][key]
        a = observed["targets"]["t219"]["other_overloads"][key]
        assert b is not None and a is not None, (b, a)
        assert b["runtime_privilege"] is False and a["runtime_privilege"] is False, (b, a)
        assert b["proacl"] == a["proacl"], (b, a)


def test_hx1_t4_canon_baseline_reaches_the_body_then_is_denied(observed: dict[str, Any]) -> None:
    b = _fn(observed, "t218", "av_doc_text_canon")["runtime_call"]
    assert b == {"outcome": "success", "value": "hx1-x"}, b
    a = _fn(observed, "t219", "av_doc_text_canon")["runtime_call"]
    assert h.is_function_denial(a, "av_doc_text_canon"), a


def test_hx1_t5_fault_seam_baseline_is_a_table_denial_then_a_function_denial(
        observed: dict[str, Any]) -> None:
    b = _fn(observed, "t218", "m05_av_test_extract_fault")["runtime_call"]
    assert (b.get("sqlstate"), b.get("message")) == (
        "42501", "permission denied for table m05_av_extract_test_hooks"), b
    a = _fn(observed, "t219", "m05_av_test_extract_fault")["runtime_call"]
    assert h.is_function_denial(a, "m05_av_test_extract_fault"), a


# --- HX-T6 ----------------------------------------------------------------------------------------


@pytest.fixture
def from_215(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
             m05_reset: Any) -> Iterator[Any]:
    yield from z.module_install_baseline(request, m02_ids, m05_reset,
                                         f"hx1-215:{request.node.name}")


@pytest.fixture
def from_218(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
             m05_reset: Any) -> Iterator[Any]:
    yield from z.module_install(request, m02_ids, m05_reset, f"hx1-218:{request.node.name}")


def test_hx1_t6_fresh_and_upgrade_paths_have_identical_function_acls(
        observed: dict[str, Any], from_215: Any, from_218: Any) -> None:
    fresh = h.acl_rows(observed["_installs"]["t219"])
    up215 = d.ready(from_215)
    assert h.recorded_version(up215) == z.BASELINE_TARGET
    h.upgrade_to_hx1(up215, z.BASELINE_TARGET)
    up218 = d.ready(from_218)
    assert h.recorded_version(up218) == z.D3C3_TARGET
    h.upgrade_to_hx1(up218, z.D3C3_TARGET)
    for label, inst in (("215->219", up215), ("218->219", up218)):
        assert h.recorded_version(inst) == h.HX1_TARGET, label
        got = h.acl_rows(inst)
        assert got == fresh, {"path": label, "only_upgrade": sorted(got - fresh, key=str),
                              "only_fresh": sorted(fresh - got, key=str)}


# --- HX-T9 ----------------------------------------------------------------------------------------


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[Any]:
    yield from h.t219_install(request, m02_ids, m05_reset, f"hx1-t9:{request.node.name}")


def test_hx1_t9a_owner_keeps_execute_and_can_call(observed: dict[str, Any]) -> None:
    for name, _args, _types in h.CLOSED:
        assert _fn(observed, "t219", name)["owner_privilege"] is True, name
    inst = observed["_installs"]["t219"]
    got = h.call_as(inst, h.OWNER, "av_doc_text_canon", ("text",))
    assert got == {"outcome": "success", "value": "hx1-x"}, got


def test_hx1_t9b_gateway_positive_control_document_ingest(install: Any) -> None:
    import test_d3c_slice2_postgres as s2

    inst, ref, _keys = s2.arrange(install)
    doc_id, got = s2.ingest(inst, ref, "X01", key=None, source_id="LTR-HX1-T9B")
    assert doc_id and got["document_id"] == doc_id, got
    assert sa.RUNTIME == "haloflow_runtime"
