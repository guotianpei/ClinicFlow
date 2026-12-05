"""Appointment verification D3c-3 — unit rows (RED BY DESIGN on a2c74a6; no database).

Frozen by Codex 2026-12-05T14:47Z. Rows: U01 envelope validator (A1/A3 steps 1 and 6, pure),
U02 finding map, U03 declaration digest + consumed-fields rule, U04 static imports,
S01 / S03 / S04 / S05 JSON Schema 2020-12 sets (import, targeted inquiry, record_evidence,
disposition) with request / response / refusal examples and negative examples. Every row is
class A on a2c74a6: `haloflow.m05.av_emr` does not exist. Interface pins: `d3c3_support.py`.
v1r6 (Codex red v1r5 review): the S04/S05 request negatives mutate the real command BODY;
`test_d3c3_s04_s05_negative_construction_control` is a CONTROL that passes on the baseline.
"""

from __future__ import annotations

import importlib
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import d3c3_support as z
import d3c_support as c
import pytest


def av_emr() -> Any:
    return importlib.import_module("haloflow.m05.av_emr")


def jsonschema_module() -> Any:
    """`jsonschema` is a TEST dependency the green adds to the dev extra and the locks
    (DATA-05: schemas are validated in tests only). Missing = a named failure, never a skip."""
    try:
        return importlib.import_module("jsonschema")
    except ModuleNotFoundError:
        pytest.fail("jsonschema (test dependency, DATA-05) is not installed")


def validator(schema: dict[str, Any]) -> Any:
    js = jsonschema_module()
    js.Draft202012Validator.check_schema(schema)
    return js.Draft202012Validator(schema)


def validation_error() -> type[Exception]:
    return jsonschema_module().ValidationError  # type: ignore[no-any-return]


def env(entity: str, fields: dict[str, Any], **kw: Any) -> dict[str, Any]:
    return z.env(entity, fields, appointment_id="APT-1", source_id=f"{entity}-1", **kw)


# --- U01 envelope validator -----------------------------------------------------------------------


def test_d3c3_u01_validator_accepts_declared_envelopes() -> None:
    m = av_emr()
    for e in (env("appointment", z.appointment_fields("APT-1", "p", "2026-12-09T14:00:00Z")),
              env("insurance", z.insurance_fields()),
              env("insurance", z.insurance_fields(state="none")),
              env("order", z.order_fields("ORD-1")),
              env("order", z.order_fields("ORD-2", procedure_code=None)),
              env("eligibility_evidence", z.evidence_fields("EV-1")),
              env("eligibility_evidence", z.evidence_fields("EV-2", status="pending",
                                                            finding=None))):
        assert m.validate_envelope(e) is None, e


@pytest.mark.parametrize(("mutate", "code", "path"), [
    (lambda e: e["fields"].update(group_number="x"), "UNDECLARED_FIELD", z.UNDECLARED_PATH),
    (lambda e: e["fields"].update({"QZX ☠": "x"}), "UNDECLARED_FIELD", z.UNDECLARED_PATH),
    (lambda e: e["fields"].pop("payer_id"), "MALFORMED", "/fields/payer_id"),
    (lambda e: e.update(trace_id="has space"), "MALFORMED", "/trace_id"),
    (lambda e: e["source"].update(source_version=0), "MALFORMED", "/source/source_version"),
    (lambda e: e.update(declaration_version=2), "DECLARATION_VERSION", None),
    (lambda e: e.update(extra=1), "UNDECLARED_FIELD", "/<undeclared>"),
    (lambda e: e["provenance"].update(author="payer"), "MALFORMED", "/provenance/author"),
])
def test_d3c3_u01_validator_refuses_with_fixed_pointers(mutate: Any, code: str,
                                                        path: str | None) -> None:
    m = av_emr()
    e = env("insurance", z.insurance_fields())
    mutate(e)
    r = m.validate_envelope(e)
    assert r is not None and r.code == code, (code, r)
    if path is not None:
        assert r.path == path
    text = json.dumps(r.detail())
    assert "group_number" not in text and "QZX" not in text and "has space" not in text
    assert set(r.detail()) <= {"path", "count", "installed"}


def test_d3c3_u01_validator_counts_unknown_keys_and_never_names_them() -> None:
    m = av_emr()
    e = env("insurance", {**z.insurance_fields(), "qzx_patient_name_s06": "v1",
                          "another_one": "v2"})
    r = m.validate_envelope(e)
    assert (r.code, r.path, r.count) == ("UNDECLARED_FIELD", z.UNDECLARED_PATH, 2)
    assert r.detail() == {"path": z.UNDECLARED_PATH, "count": 2}


def test_d3c3_u01_typed_evidence_result() -> None:
    m = av_emr()
    bad = env("eligibility_evidence", z.evidence_fields("EV-1", finding=None))
    r = m.validate_envelope(bad)
    assert (r.code, r.path) == ("MALFORMED", "/fields/result/finding")
    bad = env("eligibility_evidence", z.evidence_fields("EV-1", status="failed",
                                                        finding="active"))
    r = m.validate_envelope(bad)
    assert (r.code, r.path) == ("MALFORMED", "/fields/result/finding")
    bad = env("eligibility_evidence", z.evidence_fields("EV-1", status="maybe", finding=None))
    r = m.validate_envelope(bad)
    assert (r.code, r.path) == ("MALFORMED", "/fields/result/status")


# --- U02 finding map ----------------------------------------------------------------------------


def test_d3c3_u02_finding_map_reuses_findings() -> None:
    m = av_emr()
    from haloflow.m05.av_slice3_units import FINDINGS

    for qtype, findings in FINDINGS.items():
        for f in findings:
            assert m.finding_kind(qtype, f) == f
    with pytest.raises(ValueError):
        m.finding_kind("M", "covered")
    with pytest.raises(ValueError):
        m.finding_kind("Z", "active")


# --- U03 declaration ---


def test_d3c3_u03_declaration_is_consumed_fields_only_and_digest_matches_file() -> None:
    m = av_emr()
    decl = m.DECLARATION
    assert decl["declaration_version"] == 1 and decl["connector"] == z.CONNECTOR
    assert decl["environment"] == "simulated" and decl["writes"] == "none"
    assert tuple(decl["gap_register"]) == z.GAP_REGISTER
    got = {e: {f: bool(s.get("required")) for f, s in spec["fields"].items()}
           for e, spec in decl["entities"].items()}
    assert got == z.DECLARED
    assert decl["entities"]["eligibility_evidence"]["readability"] == "unconfirmed"
    assert decl["write_back"]["executed"] is False
    path = Path(m.__file__).resolve().parents[3] / "documentation" / "integrations" / \
        "cgm-emds-simulated-declaration-v1.schema.json"
    doc = json.loads(path.read_text())
    assert z.digest(doc["declaration"]) == m.declaration_digest() == z.digest(decl)
    validator(doc["envelope_schema"])


# --- U04 static -----------------------------------------------------------------------------------


def test_d3c3_u04_static_boundaries() -> None:
    m = av_emr()
    src = Path(m.__file__).read_text()
    for forbidden in ("psycopg", "subprocess", "importlib", "socket", "eval(", "exec(",
                      "av_units", "av_statements", "gateways"):
        assert forbidden not in src, forbidden
    units = importlib.import_module("haloflow.m05.av_emr_units")
    sql = "".join(str(getattr(units, n)) for n in dir(units) if n.endswith("_SQL"))
    assert re.search(r"(INSERT INTO|UPDATE|DELETE FROM)\s+\{schema\}\.m05_el_doc_ops", sql) is None
    assert "sim_chart" not in sql
    for table in ("m05_av_emr_declarations", "m05_av_emr_fields", "m05_av_emr_identity",
                  "m05_av_emr_intake", "m05_av_emr_orders", "m05_av_emr_imports",
                  "m05_av_emr_attempts"):
        assert f"CREATE TABLE {{schema}}.{table}" in sql, table
    assert "CREATE TABLE {schema}.m05_av_emr_snapshot" not in sql
    statements = importlib.import_module("haloflow.m05.av_statements")
    assert z.IMPORT_KEY in statements.D3C3_STATEMENTS


# --- S01 / S03 / S04 / S05 schema sets ---


def test_d3c3_s01_import_schemas_and_examples() -> None:
    m = av_emr()
    req, resp, ref = (validator(m.SCHEMAS[k]) for k in
                      ("import.request", "import.response", "import.refusal"))
    for e in m.EXAMPLES["import.request"]:
        req.validate(e)
    for e in m.EXAMPLES["import.response"]:
        resp.validate(e)
    for e in m.EXAMPLES["import.refusal"]:
        ref.validate(e)
        assert set(e["detail"]) <= {"path", "count", "installed", "dependency", "reason"}
        assert "value" not in json.dumps(e["detail"])
    assert any(e["outcome"] == "UNDECLARED_FIELD" and e["detail"] == {
        "path": z.UNDECLARED_PATH, "count": 1} for e in m.EXAMPLES["import.refusal"])
    with pytest.raises(validation_error()):
        req.validate({**m.EXAMPLES["import.request"][0], "extra": 1})
    long_member = json.loads(json.dumps(m.EXAMPLES["import.request"][1]))
    long_member["fields"]["member_id"] = "x" * 64
    req.validate(long_member)
    long_member["fields"]["member_id"] = "x" * 65
    with pytest.raises(validation_error()):
        req.validate(long_member)
    with pytest.raises(validation_error()):
        ref.validate({"schema_version": 1, "outcome": "UNDECLARED_FIELD",
                      "detail": {"path": "/fields/group_number"}})


@pytest.mark.parametrize("family", ["inquiry", "record_evidence", "disposition"])
def test_d3c3_s03_s05_staff_schema_sets(family: str) -> None:
    m = av_emr()
    for kind in ("request", "response", "refusal"):
        v = validator(m.SCHEMAS[f"{family}.{kind}"])
        examples = m.EXAMPLES[f"{family}.{kind}"]
        assert examples, (family, kind)
        for e in examples:
            v.validate(e)
        with pytest.raises(validation_error()):
            v.validate({**examples[0], "zzz_extra": 1})
    if family == "record_evidence":
        chans = m.SCHEMAS["record_evidence.request"]["$defs"]["channel"]["enum"]
        assert set(chans) == {"payer_phone", "payer_portal", "payer_fax", "patient_provided",
                              "emr_record", "other"}
    if family == "disposition":
        types = m.SCHEMAS["disposition.request"]["$defs"]["disposition_type"]["enum"]
        assert set(types) == {"proceed_self_pay_acknowledged", "proceed_clinic_risk",
                              "reschedule", "cancel_visit"}
    if family in STAFF_NEGATIVE_FAMILIES:          # v1r6: negatives on the real command BODY
        req = validator(m.SCHEMAS[f"{family}.request"])
        check_staff_request_negatives(family, m.EXAMPLES[f"{family}.request"][0], req.is_valid)


# --- S04 / S05 command-body negatives (v1r6; Codex red v1r5 review) ---------------------------
#
# The real staff command nests the action payload: {schema_version, appointment_ref,
# obligation_key, action, token, body, idempotency_key, attribution} (`c.actor_cmd`, the PG
# captures in test_d3c_slice3_postgres S03/S05, `av_staff.py`). Negatives deep-copy the valid
# command and change ONLY the body location under test; no flat request format exists.

STAFF_NEGATIVE_FAMILIES = ("record_evidence", "disposition")
#: The record_evidence contact body the gateway requires limitation text for (`s1.contact`).
OTHER_CONTACT = {"kind": "contact", "channel": "other", "claim_level": "sent",
                 "awaiting_reply": False, "limitations": "synthetic limitation text"}


def _paths(a: Any, b: Any, at: str = "") -> set[str]:
    """JSON-pointer locations where `a` and `b` differ."""
    if isinstance(a, dict) and isinstance(b, dict):
        out: set[str] = set()
        for k in set(a) | set(b):
            if k not in a or k not in b:
                out.add(f"{at}/{k}")
            else:
                out |= _paths(a[k], b[k], f"{at}/{k}")
        return out
    return set() if a == b else {at}


def staff_request_cases(family: str, valid: dict[str, Any]
                        ) -> list[tuple[str, dict[str, Any], dict[str, Any], set[str]]]:
    """(label, valid control, negative, the ONLY differing location) for one family, built
    from the family's valid command-shaped request example."""
    assert isinstance(valid.get("body"), dict) and valid.get("action") == family, valid
    cases: list[tuple[str, dict[str, Any], dict[str, Any], set[str]]] = []
    if family == "disposition":
        assert valid["body"].get("reason"), valid             # the control carries a reason
        neg = json.loads(json.dumps(valid))
        del neg["body"]["reason"]
        cases.append(("disposition body.reason absent", valid, neg, {"/body/reason"}))
        neg = json.loads(json.dumps(valid))
        neg["body"]["type"] = "not_a_type"
        cases.append(("disposition body.type outside the enum", valid, neg, {"/body/type"}))
    elif family == "record_evidence":
        control = json.loads(json.dumps(valid))
        control["body"] = dict(OTHER_CONTACT)                  # channel other WITH limitations
        neg = json.loads(json.dumps(control))
        del neg["body"]["limitations"]
        cases.append(("record_evidence body.channel other without body.limitations", control,
                      neg, {"/body/limitations"}))
        neg = json.loads(json.dumps(control))
        neg["body"]["channel"] = "carrier_pigeon"
        cases.append(("record_evidence body.channel outside the enum", control, neg,
                      {"/body/channel"}))
    else:
        raise AssertionError(family)
    return cases


def check_staff_request_negatives(family: str, valid: dict[str, Any],
                                  accepts: Callable[[dict[str, Any]], bool]) -> None:
    """Every valid control is accepted; every negative differs from its control ONLY at the
    intended body location and is rejected. The top-level extra-property negative stays a
    SEPARATE check (`zzz_extra` above), so these cannot pass on it."""
    for label, control, neg, where in staff_request_cases(family, valid):
        assert _paths(control, neg) == where, (label, _paths(control, neg))
        assert set(neg) == set(control), label                 # no top-level change
        assert accepts(control), f"valid control rejected: {label}"
        assert not accepts(neg), f"negative accepted: {label}"


def _command(action: str, body: dict[str, Any]) -> dict[str, Any]:
    """The real command shape (`c.actor_cmd`), synthetic values."""
    return c.actor_cmd(c.ST1, appointment_ref="00000000-0000-0000-0000-0000000000a1",
                       obligation_key="0" * 64, action=action, token={"version": 1},
                       body=body, idempotency_key="idem-synthetic")


def _acceptor(*, reason: bool = True, types: bool = True, limitations: bool = True,
              channels: bool = True) -> Callable[[dict[str, Any]], bool]:
    """A validation DOUBLE for the control below: rejects top-level extras always, and each
    body requirement unless switched off."""
    def accepts(cmd: dict[str, Any]) -> bool:
        if set(cmd) - {"schema_version", "appointment_ref", "obligation_key", "action",
                       "token", "body", "idempotency_key", "attribution"}:
            return False
        body = cmd["body"]
        if cmd["action"] == "disposition":
            if reason and not body.get("reason"):
                return False
            if types and body.get("type") not in ("proceed_self_pay_acknowledged",
                                                  "proceed_clinic_risk", "reschedule",
                                                  "cancel_visit"):
                return False
        if cmd["action"] == "record_evidence" and body.get("kind") == "contact":
            if channels and body.get("channel") not in OTHER_CHANNELS:
                return False
            if limitations and body.get("channel") == "other" and not body.get("limitations"):
                return False
        return True
    return accepts


OTHER_CHANNELS = ("payer_phone", "payer_portal", "payer_fax", "patient_provided", "emr_record",
                  "other")


def test_d3c3_s04_s05_negative_construction_control() -> None:
    """CONTROL (v1r6; passes on the baseline: no av_emr, no jsonschema). On command-shaped
    examples (`c.actor_cmd`, body nested as the PG captures send it): a validator double with
    every body requirement accepts each valid control and rejects each negative; a double
    missing ANY single requirement (body.reason, body.type enum, limitations for `other`,
    body.channel enum) is CAUGHT by `check_staff_request_negatives`; and a double that only
    rejects top-level extras is caught too. Pins Codex red v1r5 review, finding P2."""
    examples = {
        "disposition": _command("disposition", {"type": "proceed_clinic_risk",
                                                "reason": "synthetic reason", "remaining": {}}),
        "record_evidence": _command("record_evidence",
                                    {"kind": "answer", "finding": "participating"}),
    }
    for family, valid in examples.items():
        check_staff_request_negatives(family, valid, _acceptor())
    defective = {"disposition": ("reason", "types"),
                 "record_evidence": ("limitations", "channels")}
    for family, switches in defective.items():
        for switch in switches:
            with pytest.raises(AssertionError, match="negative accepted"):
                check_staff_request_negatives(family, examples[family],
                                              _acceptor(**{switch: False}))
        with pytest.raises(AssertionError, match="negative accepted"):
            check_staff_request_negatives(family, examples[family],
                                          _acceptor(**{s: False for s in switches}))
    with pytest.raises(AssertionError):                        # a flat command is refused
        staff_request_cases("disposition", {"action": "disposition",
                                            "type": "proceed_clinic_risk", "reason": "r"})


def test_d3c3_s02_packet_schema_pins_doc_state_enums() -> None:
    m = av_emr()
    schema = m.SCHEMAS["packet.response"]
    validator(schema)
    assert set(schema["$defs"]["doc_state_active"]["enum"]) == set(z.DOC_STATES_ACTIVE)
    assert set(schema["$defs"]["doc_state_history"]["enum"]) == (
        set(z.DOC_STATES_ACTIVE) | set(z.DOC_STATES_TERMINAL))
    assert "delivered" not in json.dumps(schema)
