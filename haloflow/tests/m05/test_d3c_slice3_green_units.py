"""Appointment verification D3c-3 GREEN v1r1: focused unit regressions for Codex's GREEN v1
review (`codex_d3c3-green-v1-review.md`), no database.

F2 (Python / JSON Schema side): a missing, JSON-null or wrong-typed `source.source_id` /
`source.source_version` is MALFORMED at its fixed pointer in `validate_envelope` and invalid
under `import.request`. The SQL side is in `test_d3c_slice3_green_postgres.py`.

F4 (DATA-05): the staff command, prepare and packet schemas describe the EXISTING t196 / t209 /
t218 contracts: one closed record_evidence variant per gateway kind (answer, contact,
clarification_answer), a channel for every kind, the gateway's enums and bounds, a closed
disposition body whose `remaining` maps question keys to WRK-07 treatments, and a closed t218
packet. Codex's seven reproduced counterexamples (`codex_d3c3-green-v1-probe.py`) are pinned
invalid; the W16 clarification body is pinned valid.
"""

from __future__ import annotations

import copy
import importlib
import inspect
from collections.abc import Callable
from typing import Any

import d3c3_support as z
import pytest
import test_d3c_slice1_postgres as s1


def av_emr() -> Any:
    return importlib.import_module("haloflow.m05.av_emr")


def ok(name: str) -> Callable[[Any], bool]:
    js = importlib.import_module("jsonschema")
    schema = av_emr().SCHEMAS[name]
    js.Draft202012Validator.check_schema(schema)
    return js.Draft202012Validator(schema).is_valid  # type: ignore[no-any-return]


def staff_cmd(action: str, body: dict[str, Any]) -> dict[str, Any]:
    cmd = copy.deepcopy(av_emr().EXAMPLES[f"{action}.request"][0])
    cmd["body"] = body
    return cmd


# --- F2: nested source fields -------------------------------------------------------------------

SOURCE_CASES = [
    ("source_id", "omitted", None),
    ("source_id", "json_null", None),
    ("source_id", "wrong_type", 7),
    ("source_id", "empty", ""),
    ("source_version", "omitted", None),
    ("source_version", "json_null", None),
    ("source_version", "wrong_type", "1"),
    ("source_version", "zero", 0),
]


def mutated_source(key: str, how: str, value: Any) -> dict[str, Any]:
    e = z.env("order", z.order_fields("ORD-1"), appointment_id="APT-1", source_id="ORD-1")
    if how == "omitted":
        del e["source"][key]
    else:
        e["source"][key] = value
    return e


@pytest.mark.parametrize(("key", "how", "value"), SOURCE_CASES)
def test_d3c3_v1r1_f2_source_fields_python_and_json_schema(key: str, how: str,
                                                           value: Any) -> None:
    m = av_emr()
    e = mutated_source(key, how, value)
    got = m.validate_envelope(e)
    assert got is not None and (got.code, got.path) == ("MALFORMED", f"/source/{key}"), got
    assert not ok("import.request")(e)
    fixed = mutated_source(key, "set", "ORD-1" if key == "source_id" else 1)
    assert m.validate_envelope(fixed) is None
    assert ok("import.request")(fixed)


# --- F4: Codex's reproduced counterexamples -------------------------------------------------------


def test_d3c3_v1r1_f4_codex_probe_counterexamples_are_closed() -> None:
    """The seven cases of `codex_d3c3-green-v1-probe.py`, verbatim in substance."""
    m = av_emr()
    rec, disp, pkt = ok("record_evidence.request"), ok("disposition.request"), \
        ok("packet.response")
    bare = staff_cmd("record_evidence", {"kind": "answer", "finding": "participating"})
    assert not rec(bare)                                            # no channel / observed_at
    assert not rec(staff_cmd("record_evidence", {"kind": "no_answer"}))
    good = s1.answer("covered", procedure_code="99213")
    assert rec(staff_cmd("record_evidence", good))                  # control
    assert not rec(staff_cmd("record_evidence", {**good, "channel": "not_a_channel"}))
    assert not rec(staff_cmd("record_evidence", {**good, "limitations": "x" * 501}))
    assert rec(staff_cmd("record_evidence", {**good, "limitations": "x" * 500}))
    clar = {"kind": "clarification_answer", "dim": "category", "value": "consult",
            "channel": "emr_record", "observed_at": s1.at(-60)}
    assert rec(staff_cmd("record_evidence", clar))                  # W16 body is supported
    packet = copy.deepcopy(m.EXAMPLES["packet.response"][0])
    packet.update({"evidence": "not-an-array", "dispositions": 7, "documents": False,
                   "zzz_extra": "arbitrary"})
    assert not pkt(packet)
    request = copy.deepcopy(m.EXAMPLES["disposition.request"][0])
    request["body"]["remaining"] = {"not_a_question_key": "made_up_treatment"}
    assert not disp(request)


# --- F4: every real record_evidence branch, positive and negative ------------------------------

POSITIVE_BODIES: list[dict[str, Any]] = [
    s1.answer("covered", procedure_code="99213"),
    s1.answer("participating", provider="prv-1"),
    s1.answer("active", channel="emr_record"),
    {**s1.answer("covered", channel="other"), "limitations": "rep could not confirm dates"},
    {**s1.answer("covered"), "valid_from": s1.at(-86400), "valid_to": s1.at(86400),
     "conditions": ["referral on file"], "reference": "call-123"},
    s1.contact(),
    s1.contact("payer_portal", "acknowledged"),
    s1.contact("payer_phone", "sent", True, waiting_reason="payer", review_at=s1.at(3600)),
    s1.contact("other", limitations="synthetic limitation text"),
    s1.contact("patient_provided", "suggested"),
    s1.clarification(),
    s1.clarification(channel="payer_phone", clinic_confirmed=True, service_id="S1"),
    {"kind": "clarification_answer", "dim": "site", "value": "site-1",
     "channel": "patient_provided", "observed_at": s1.at(-1)},
    {"kind": "clarification_answer", "dim": "procedure_code", "value": "99213",
     "channel": "emr_record", "observed_at": s1.at(-1), "service_id": "S1"},
]


@pytest.mark.parametrize("body", POSITIVE_BODIES, ids=lambda b: f"{b['kind']}-{b['channel']}")
def test_d3c3_v1r1_f4_record_evidence_positive_branches(body: dict[str, Any]) -> None:
    assert ok("record_evidence.request")(staff_cmd("record_evidence", body))


def _without(body: dict[str, Any], key: str) -> dict[str, Any]:
    return {k: v for k, v in body.items() if k != key}


NEGATIVE_BODIES: list[tuple[str, dict[str, Any]]] = [
    ("answer-no-channel", _without(s1.answer("covered"), "channel")),
    ("answer-no-finding", _without(s1.answer("covered"), "finding")),
    ("answer-no-observed", _without(s1.answer("covered"), "observed_at")),
    ("answer-patient-channel", s1.answer("covered", channel="patient_provided")),
    ("answer-other-no-limitations", s1.answer("covered", channel="other")),
    ("answer-bad-instant", {**s1.answer("covered"), "observed_at": "2026-12-05T12:00:00Z"}),
    ("answer-limitations-int", {**s1.answer("covered"), "limitations": 5}),
    ("answer-empty-limitations", {**s1.answer("covered"), "limitations": ""}),
    ("answer-undeclared-key", {**s1.answer("covered"), "zzz": 1}),
    ("answer-supersedes", {**s1.answer("covered"), "supersedes": {"seq": 1,
                                                                 "source_version": 1}}),
    ("answer-scope-not-object", {**s1.answer("covered"), "scope": "S1"}),
    ("contact-no-channel", _without(s1.contact(), "channel")),
    ("contact-bad-level", s1.contact(level="independently_confirmed")),
    ("contact-awaiting-not-bool", {**s1.contact(), "awaiting_reply": "no"}),
    ("contact-awaiting-no-review", s1.contact(awaiting=True, waiting_reason="payer")),
    ("contact-awaiting-no-reason", s1.contact(awaiting=True, review_at=s1.at(60))),
    ("contact-bad-waiting", s1.contact(awaiting=True, waiting_reason="nobody",
                                       review_at=s1.at(60))),
    ("contact-other-no-limitations", s1.contact("other")),
    ("clar-no-channel", _without(s1.clarification(), "channel")),
    ("clar-bad-channel", s1.clarification(channel="fax")),
    ("clar-bad-dim", {**s1.clarification(), "dim": "payer"}),
    ("clar-bad-value", s1.clarification(value="consult visit")),
    ("clar-no-observed", _without(s1.clarification(), "observed_at")),
    ("clar-confirmed-not-bool", s1.clarification(clinic_confirmed="yes")),
    ("no-kind", _without(s1.answer("covered"), "kind")),
    ("unknown-kind", {**s1.answer("covered"), "kind": "no_answer"}),
]


@pytest.mark.parametrize(("label", "body"), NEGATIVE_BODIES, ids=[n for n, _ in NEGATIVE_BODIES])
def test_d3c3_v1r1_f4_record_evidence_negative_mutations(label: str,
                                                         body: dict[str, Any]) -> None:
    assert not ok("record_evidence.request")(staff_cmd("record_evidence", body)), label


# --- F4: disposition ---------------------------------------------------------------------------


def test_d3c3_v1r1_f4_disposition_body() -> None:
    v = ok("disposition.request")
    k1, k2 = "a" * 64, "b" * 64

    def body(**over: Any) -> dict[str, Any]:
        return {"type": "proceed_clinic_risk", "reason": "patient will self-attest",
                "remaining": {k1: "accepted_unresolved"}, **over}

    for good in (body(), body(remaining={}),
                 body(remaining={k1: "accepted_unresolved", k2: "cease_to_apply:cancelled"}),
                 *(body(type=t) for t in av_emr().DISPOSITION_TYPES),
                 body(reason="r" * 500)):
        assert v(staff_cmd("disposition", good)), good
    for label, bad in (
            ("type", body(type="not_a_type")), ("no-type", _without(body(), "type")),
            ("blank-reason", body(reason="   ")), ("empty-reason", body(reason="")),
            ("long-reason", body(reason="r" * 501)), ("reason-int", body(reason=5)),
            ("no-remaining", _without(body(), "remaining")),
            ("remaining-array", body(remaining=[k1])),
            ("remaining-key", body(remaining={"not_a_question_key": "accepted_unresolved"})),
            ("remaining-treatment", body(remaining={k1: "made_up_treatment"})),
            ("remaining-cease-empty", body(remaining={k1: "cease_to_apply:"})),
            ("remaining-not-string", body(remaining={k1: True})),
            ("extra", {**body(), "zzz": 1})):
        assert not v(staff_cmd("disposition", bad)), label


# --- F4: the closed t218 packet (packet.response and prepare.packet) ------------------------------


def test_d3c3_v1r1_f4_packet_is_closed_at_every_level() -> None:
    m = av_emr()
    pkt, prep = ok("packet.response"), ok("record_evidence.prepare")
    good = copy.deepcopy(m.EXAMPLES["packet.response"][0])
    assert pkt(good)
    good_prep = copy.deepcopy(m.EXAMPLES["record_evidence.prepare"][0])
    assert prep(good_prep)

    def mutated(path: list[Any], value: Any, *, delete: bool = False) -> dict[str, Any]:
        p = copy.deepcopy(good)
        node = p
        for step in path[:-1]:
            node = node[step]
        if delete:
            del node[path[-1]]
        else:
            node[path[-1]] = value
        return p

    cases = [
        (["evidence"], "not-an-array"), (["dispositions"], 7), (["documents"], False),
        (["zzz_extra"], "arbitrary"), (["evidence", 0, "zzz"], 1),
        (["evidence", 0, "seq"], "1"), (["insurance", "member_id"], "M000001"),
        (["insurance", "member_last4"], "000001"), (["state"], "done"),
        (["obligation_type"], "documentation"), (["question", "subject"], "x"),
        (["capture", "fields", 0, "zzz"], 1), (["contacts"], [{"channel": "fax"}]),
        (["dispositions"], [{"type": "not_a_type", "obligation_key": "0" * 64,
                             "occurrence": 1, "created_at": "x"}]),
        (["documentation"], [{"obligation_key": "0" * 64}]),
        (["outcome"], "CONFLICT"),
    ]
    for path, value in cases:
        assert not pkt(mutated(path, value)), path
    for key in ("evidence", "dispositions", "documents", "documentation",
                "documentation_history", "question", "capture", "authorized_actions"):
        assert not pkt(mutated([key], None, delete=True)), key
        bad_prep = copy.deepcopy(good_prep)
        del bad_prep["packet"][key]
        assert not prep(bad_prep), key
    bad_prep = copy.deepcopy(good_prep)
    bad_prep["packet"]["zzz"] = 1
    assert not prep(bad_prep)


# --- F4: the schema vocabularies ARE the gateway's ---------------------------------------------


def test_d3c3_v1r1_f4_vocabularies_equal_the_gateway_constants() -> None:
    from haloflow.m05 import av_staff_units as u
    from haloflow.m05 import av_units

    m = av_emr()
    assert m.CHANNELS == u.CHANNELS
    assert m.PAYER_FACT_CHANNELS == u.PAYER_FACT_CHANNELS
    assert m.CLAIM_LEVELS == u.CLAIM_LEVELS
    assert m.WAITING_REASONS == u.WAITING_REASONS
    assert m.DISPOSITION_TYPES == u.DISPOSITION_TYPES
    assert m.OBLIGATION_TYPES == u.AV_TYPES
    assert "('answer', 'contact', 'clarification_answer')" in u._APPLY_BODY  # noqa: SLF001
    assert "('category', 'site', 'provider', 'procedure_code')" in u._APPLY_BODY  # noqa: SLF001
    assert "BETWEEN 1 AND 500" in u._APPLY_BODY  # noqa: SLF001
    instant = m.STAFF_INSTANT_RE
    assert f"p !~ '{instant}'" in inspect.getsource(av_units), instant
    for b in POSITIVE_BODIES:
        assert set(b) <= set(av_emr().SCHEMAS["record_evidence.request"]["$defs"][b["kind"]]
                             ["properties"])
