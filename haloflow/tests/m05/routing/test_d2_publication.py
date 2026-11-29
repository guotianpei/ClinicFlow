"""D2 publication and inheritance rows P01..P16 (test packet v1r1 §5 "P").

Publication is a pure state machine over revision records (architecture v2 §6). Every
transition returns (new_state, record) and never mutates its inputs; a refusal raises
PublicationRefused(code, changed). Actor ops@halo, non-empty reasons, explicit instants.
"""

from __future__ import annotations

import copy
from typing import Any, cast

import d1_support as s1
import d2_support as s
import pytest

ACTOR = "ops@halo"
T0 = "2026-11-28T15:00:00.000000Z"
T1 = "2026-11-28T16:00:00.000000Z"
DEPS = {"registry": "reg-1", "catalog": "cat-1", "evaluator": "d1.1", "templates": "tpl-1",
        "restrictions": "res-1"}


def state0(pkg: Any) -> dict[str, Any]:
    st = pkg.initial_state(s.config_base(), revision="r1", actor=ACTOR, reason="baseline",
                           at=T0)
    return cast(dict[str, Any], st)


def draft(revision: str = "r2", edit: dict[str, list[str]] | None = None) -> dict[str, Any]:
    cfg = s.config_base()
    s.find_mapping(cfg, "MAP-N")["operations"] = ["SIM.portal_a.v1"]
    for mapping_id, ops in (edit or {}).items():
        s.find_mapping(cfg, mapping_id)["operations"] = ops
    return {"revision": revision, "base": "r1", "config": cfg}


def env() -> dict[str, Any]:
    apkg = s.assessment()
    return {"readiness": s.ready_all(), "restrictions": s.no_restrictions(),
            "permissions": list(s.PERMISSIONS), "zones": s1.zones(apkg)}


def fixture(appointment_id: str, *, product: str = "PROD_A") -> dict[str, Any]:
    apkg = s.assessment()

    def m(req: dict[str, Any]) -> None:
        s1.require(req, "N")
        req["context"]["appointment_id"] = appointment_id
        req["context"]["coverages"][0]["product"] = product

    return s.v2_request(apkg, m)


def call(pkg: Any, fn_name: str, *args: Any, **kw: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """Call one transition and assert purity (inputs unchanged)."""
    before = copy.deepcopy((args, kw))
    out = getattr(pkg, fn_name)(*args, **kw)
    assert (args, kw) == before, f"{fn_name} mutated its input"
    new_state, record = out
    assert record["actor"] == ACTOR and record["reason"]
    return new_state, record


def through_approval(pkg: Any, st: dict[str, Any], d: dict[str, Any],
                     deps: dict[str, Any] = DEPS) -> dict[str, Any]:
    st, _ = call(pkg, "validate_draft", st, d, deps, actor=ACTOR, reason="check", at=T0)
    st, _ = call(pkg, "preview", st, d, deps, env(), [fixture("A1")], actor=ACTOR,
                 reason="preview", at=T0)
    st, _ = call(pkg, "approve", st, d, deps, actor=ACTOR, reason="ok", at=T0)
    return st


def refused(pkg: Any, fn: Any) -> tuple[str, list[str]]:
    caught = None
    try:
        fn()
    except pkg.PublicationRefused as exc:
        caught = exc
    assert caught is not None, "expected PublicationRefused"
    return caught.code, list(caught.changed)


# ------------------------------------------------------------------ P01-P05


def test_p01_full_publication_path() -> None:
    pkg = s.routing()
    st = state0(pkg)
    d = draft()
    st, v = call(pkg, "validate_draft", st, d, DEPS, actor=ACTOR, reason="check", at=T0)
    st, p = call(pkg, "preview", st, d, DEPS, env(), [fixture("A1")], actor=ACTOR,
                 reason="preview", at=T0)
    st, a = call(pkg, "approve", st, d, DEPS, actor=ACTOR, reason="ok", at=T0)
    st, act = call(pkg, "activate", st, d, DEPS, expected_active="r1", actor=ACTOR,
                   reason="go", at=T1)
    assert st["active"] == "r2"
    assert "r1" in st["revisions"]
    for rec in (v, p, a, act):
        assert rec["effective_at"] in (T0, T1)
        assert set(DEPS) | {"draft"} <= set(rec["bound"])


def test_p02_rollback_and_history() -> None:
    pkg = s.routing()
    st = through_approval(pkg, state0(pkg), draft())
    st, _ = call(pkg, "activate", st, draft(), DEPS, expected_active="r1", actor=ACTOR,
                 reason="go", at=T1)
    st, _ = call(pkg, "rollback", st, "r1", expected_active="r2", actor=ACTOR,
                 reason="back", at=T1)
    assert st["active"] == "r1"
    assert [(h["kind"], h["revision"]) for h in st["history"] if h["kind"] in (
        "initial", "activate", "rollback")] == [("initial", "r1"), ("activate", "r2"),
                                               ("rollback", "r1")]
    st, ret = call(pkg, "retire", st, "r2", actor=ACTOR, reason="unused", at=T1)
    assert st["revisions"]["r2"]["status"] == "retired" and ret["kind"] == "retire"


def test_p03_preview_diffs_with_zero_effects() -> None:
    pkg = s.routing()
    fixtures = [fixture("A1"), fixture("A2"), fixture("A3")]
    _, rec = call(pkg, "preview", state0(pkg), draft(), DEPS, env(), fixtures, actor=ACTOR,
                  reason="preview", at=T0)
    assert rec["effects"] == s.ZERO_EFFECTS
    assert [a["appointment_id"] for a in rec["appointments"]] == ["A1", "A2", "A3"]
    apkg = s.assessment()
    for appt, fx in zip(rec["appointments"], fixtures, strict=True):
        assert set(appt["changes"]) == {"questions", "routes", "obligations", "follow_up",
                                        "actions"}
        n_key = [i["key"] for i in apkg.question_instances(fx) if i["type"] == "N"]
        assert appt["appointment_version"] == fx["context"]["appointment_version"]
        # Exactly one route change: N moves from the automatic network inquiry to the
        # staff portal; no other question's route changes.
        assert appt["changes"]["routes"] == [{
            "question_key": n_key[0], "question_type": "N",
            "before": {"availability": "automatic_available",
                       "operation_ref": "SIM.network.v1"},
            "after": {"availability": "staff_only", "operation_ref": "SIM.portal_a.v1"}}]
        assert appt["trace"]


def test_p04a_exact_widening_is_reported_as_broadened() -> None:
    pkg = s.routing()
    d = draft()
    s.find_mapping(d["config"], "MAP-M")["match"]["product"] = s.exact("PROD_A", "PROD_B")
    _, rec = call(pkg, "preview", state0(pkg), d, DEPS, env(),
                  [fixture("A1"), fixture("A2", product="PROD_B")], actor=ACTOR,
                  reason="preview", at=T0)
    broadened = [p for p in rec["problems"] if p["code"] == "broadened"]
    assert broadened == [{"code": "broadened", "mapping_id": "MAP-M",
                          "added": {"product": ["PROD_B"]}, "newly_matched": ["A2"]}]
    st = state0(pkg)
    st, _ = call(pkg, "validate_draft", st, d, DEPS, actor=ACTOR, reason="check", at=T0)
    st, _ = call(pkg, "preview", st, d, DEPS, env(), [fixture("A1")], actor=ACTOR,
                 reason="preview", at=T0)
    code, _ = refused(pkg, lambda: pkg.activate(st, d, DEPS, expected_active="r1",
                                                actor=ACTOR, reason="go", at=T1))
    assert code == "approval_required"


def test_p04b_removed_dimension_is_no_longer_matches() -> None:
    pkg = s.routing()
    d = draft()
    s.find_mapping(d["config"], "MAP-M")["match"].pop("product")
    _, rec = call(pkg, "preview", state0(pkg), d, DEPS, env(), [fixture("A1")], actor=ACTOR,
                  reason="preview", at=T0)
    codes = {(p["code"], p.get("mapping_id")) for p in rec["problems"]}
    assert ("no_longer_matches", "MAP-M") in codes
    assert ("broadened", "MAP-M") not in codes


def test_p05_impact_set() -> None:
    pkg = s.routing()
    appts = [fixture(f"A{i}", product="PROD_B" if i in (2, 4) else "PROD_A")
             for i in range(1, 6)]
    candidate = s.config_base()
    s.find_mapping(candidate, "MAP-M")["match"]["product"] = s.exact("PROD_A", "PROD_B")
    before = copy.deepcopy(appts)
    out = pkg.impact(s.config_base(), candidate, appts, env())
    assert appts == before
    assert out == [{"appointment_id": "A2", "appointment_version": 1},
                   {"appointment_id": "A4", "appointment_version": 1}]


# ------------------------------------------------------------------ P06-P09 merge


def layer(name: str, values: dict[str, Any], *, version: int = 1,
          scope: dict[str, Any] | None = None, permits_remove: tuple[str, ...] = (),
          locked: tuple[str, ...] = ()) -> dict[str, Any]:
    return {"layer": name, "version": version, "scope": scope or {}, "values": values,
            "permits_remove": list(permits_remove), "locked": list(locked)}


def explicit(value: Any) -> dict[str, Any]:
    return {"op": "explicit", "value": value}


PROTECTED = layer("protected", {"allow_submission_for_inquiry": explicit(False)},
                  locked=("allow_submission_for_inquiry",))


def test_p06_override_conflict() -> None:
    pkg = s.routing()
    scope = {"capability_key": "service_benefit"}
    layers = [PROTECTED, layer("default", {"review_days": explicit(3)}),
              layer("override", {"review_days": explicit(1)}, scope=scope),
              layer("override", {"review_days": explicit(2)}, scope=scope)]
    code, _ = s.rejected(pkg, lambda: pkg.merge(layers))
    assert code == "override_conflict"


def test_p07_origin_and_shadowed() -> None:
    pkg = s.routing()
    out = pkg.merge([PROTECTED, layer("default", {"review_days": explicit(3)}),
                     layer("clinic", {"review_days": explicit(2)})])
    assert out["review_days"]["value"] == 2
    assert out["review_days"]["origin"] == "clinic"
    assert out["review_days"]["shadowed"] == [{"layer": "default", "version": 1, "value": 3}]
    # A new default version does not change the active clinic snapshot until published.
    st = state0(pkg)
    snap = pkg.effective_snapshot(st)
    pkg.merge([PROTECTED, layer("default", {"review_days": explicit(5)}, version=2),
               layer("clinic", {"review_days": explicit(2)})])
    assert pkg.effective_snapshot(st) == snap


def test_p08_protected_control_cannot_be_weakened() -> None:
    pkg = s.routing()
    layers = [PROTECTED, layer("override", {"allow_submission_for_inquiry": explicit(True)},
                               scope={"capability_key": "auth_requirement"})]
    code, _ = s.rejected(pkg, lambda: pkg.merge(layers))
    assert code == "protected_control_weakened"


def test_p09_merge_operations() -> None:
    pkg = s.routing()
    default = layer("default", {"a": explicit(1), "b": explicit(2), "c": explicit(3),
                                "d": explicit(4)}, permits_remove=("c",))
    clinic = layer("clinic", {"a": {"op": "inherit"}, "b": explicit(20),
                              "c": {"op": "remove"}, "d": {"op": "not_applicable"}})
    out = pkg.merge([PROTECTED, default, clinic])
    assert (out["a"]["value"], out["a"]["origin"]) == (1, "default")
    assert (out["b"]["value"], out["b"]["origin"]) == (20, "clinic")
    assert (out["c"]["value"], out["c"]["origin"], out["c"].get("removed")) == (
        None, "clinic", True)
    assert (out["d"]["value"], out["d"]["origin"]) == ("not_applicable", "clinic")
    bad = layer("clinic", {"a": {"op": "remove"}})
    code, _ = s.rejected(pkg, lambda: pkg.merge([PROTECTED, default, bad]))
    assert code == "remove_not_permitted"


# ------------------------------------------------------------------ P10-P16 guards


def test_p10_stale_validation() -> None:
    pkg = s.routing()
    st = through_approval(pkg, state0(pkg), draft())
    edited = draft(edit={"MAP-M": ["SIM.portal_a.v1"]})
    code, changed = refused(pkg, lambda: pkg.activate(st, edited, DEPS, expected_active="r1",
                                                      actor=ACTOR, reason="go", at=T1))
    assert (code, changed) == ("stale_validation", ["draft"])


def test_p11_stale_preview_after_dependency_change() -> None:
    pkg = s.routing()
    st = through_approval(pkg, state0(pkg), draft())
    deps2 = dict(DEPS, registry="reg-2")
    st, _ = call(pkg, "validate_draft", st, draft(), deps2, actor=ACTOR, reason="re",
                 at=T1)
    code, changed = refused(pkg, lambda: pkg.activate(st, draft(), deps2,
                                                      expected_active="r1", actor=ACTOR,
                                                      reason="go", at=T1))
    assert (code, changed) == ("stale_preview", ["registry"])


def test_p12_stale_approval_until_new_approval() -> None:
    pkg = s.routing()
    st = through_approval(pkg, state0(pkg), draft())
    edited = draft(edit={"MAP-M": ["SIM.portal_a.v1"]})
    st, _ = call(pkg, "validate_draft", st, edited, DEPS, actor=ACTOR, reason="re", at=T1)
    st, _ = call(pkg, "preview", st, edited, DEPS, env(), [fixture("A1")], actor=ACTOR,
                 reason="re", at=T1)
    code, changed = refused(pkg, lambda: pkg.activate(st, edited, DEPS,
                                                      expected_active="r1", actor=ACTOR,
                                                      reason="go", at=T1))
    assert (code, changed) == ("stale_approval", ["draft"])
    st, _ = call(pkg, "approve", st, edited, DEPS, actor=ACTOR, reason="ok", at=T1)
    st, _ = call(pkg, "activate", st, edited, DEPS, expected_active="r1", actor=ACTOR,
                 reason="go", at=T1)
    assert st["active"] == "r2"


def test_p13_stale_editor() -> None:
    pkg = s.routing()
    st = through_approval(pkg, state0(pkg), draft())
    st, _ = call(pkg, "activate", st, draft(), DEPS, expected_active="r1", actor=ACTOR,
                 reason="go", at=T1)
    d3 = dict(draft("r3"), base="r2")
    st = through_approval(pkg, st, d3)
    st, _ = call(pkg, "activate", st, d3, DEPS, expected_active="r2", actor=ACTOR,
                 reason="go", at=T1)
    d4 = dict(draft("r4"), base="r1")
    st4 = through_approval(pkg, st, d4)
    snap = pkg.effective_snapshot(st4)
    code, _ = refused(pkg, lambda: pkg.activate(st4, d4, DEPS, expected_active="r1",
                                                actor=ACTOR, reason="go", at=T1))
    assert code == "stale_editor"
    assert pkg.effective_snapshot(st4) == snap and st4["active"] == "r3"


def test_p14_rollback_keeps_restrictions() -> None:
    pkg = s.routing()
    st = through_approval(pkg, state0(pkg), draft())
    st, _ = call(pkg, "activate", st, draft(), DEPS, expected_active="r1", actor=ACTOR,
                 reason="go", at=T1)
    st, _ = call(pkg, "add_restriction", st, {"pause_operation": "SIM.network.v1"},
                 actor=ACTOR, reason="pause", at=T1)
    st, _ = call(pkg, "rollback", st, "r1", expected_active="r2", actor=ACTOR,
                 reason="back", at=T1)
    assert "SIM.network.v1" in pkg.effective_snapshot(st)["restrictions"][
        "paused_operations"]


def test_p15_activation_enables_nothing() -> None:
    pkg = s.routing()
    e = env()
    readiness_before = copy.deepcopy(e["readiness"])
    st = through_approval(pkg, state0(pkg), draft())
    st, rec = call(pkg, "activate", st, draft(), DEPS, expected_active="r1", actor=ACTOR,
                   reason="go", at=T1)
    assert e["readiness"] == readiness_before
    snap = pkg.effective_snapshot(st)
    assert "readiness" not in snap and snap.get("connections_enabled", []) == []
    assert "readiness" not in rec


@pytest.mark.parametrize("limit", ["layers", "preview_fixtures", "overrides_per_clinic"])
def test_p16_limits(limit: str) -> None:
    pkg = s.routing()
    n = s.LIMITS[limit]

    def attempt(count: int) -> Any:
        if limit == "layers":
            # Non-override layer entries (protected, chained defaults, clinic); override
            # entries are counted by overrides_per_clinic instead.
            names = ["protected", "default", "default", "clinic", "clinic"]
            layers = [layer(names[i], {f"k{i}": explicit(i)}, version=i + 1)
                      for i in range(count)]
            return lambda: pkg.merge(layers)
        if limit == "overrides_per_clinic":
            layers = [PROTECTED] + [layer("override", {f"k{i}": explicit(i)}, scope={"n": i})
                                    for i in range(count)]
            return lambda: pkg.merge(layers)
        fixtures = [fixture(f"A{i}") for i in range(count)]
        return lambda: pkg.preview(state0(pkg), draft(), DEPS, env(), fixtures, actor=ACTOR,
                                   reason="p", at=T0)

    attempt(n)()
    caught = None
    try:
        attempt(n + 1)()
    except (pkg.ConfigRejected, pkg.PublicationRefused) as exc:
        caught = exc
    assert caught is not None and caught.code == f"limit_exceeded:{limit}"
