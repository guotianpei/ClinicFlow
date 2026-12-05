"""Appointment verification D3c-3 — unit rows (RED BY DESIGN on a2c74a6; no database).

Frozen by Codex 2026-12-05T14:47Z. Rows: U01 envelope validator (A1/A3 steps 1 and 6, pure),
U02 finding map, U03 declaration digest + consumed-fields rule, U04 static imports,
S01 / S03 / S04 / S05 JSON Schema 2020-12 sets (import, targeted inquiry, record_evidence,
disposition) with request / response / refusal examples and negative examples. Every row is
class A on a2c74a6: `haloflow.m05.av_emr` does not exist. Interface pins: `d3c3_support.py`.
"""

from __future__ import annotations

import importlib
import json
import re
from pathlib import Path
from typing import Any

import d3c3_support as z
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
        req = validator(m.SCHEMAS["record_evidence.request"])
        chans = m.SCHEMAS["record_evidence.request"]["$defs"]["channel"]["enum"]
        assert set(chans) == {"payer_phone", "payer_portal", "payer_fax", "patient_provided",
                              "emr_record", "other"}
        with pytest.raises(validation_error()):
            req.validate({**m.EXAMPLES["record_evidence.request"][0], "channel": "other"})
    if family == "disposition":
        types = m.SCHEMAS["disposition.request"]["$defs"]["disposition_type"]["enum"]
        assert set(types) == {"proceed_self_pay_acknowledged", "proceed_clinic_risk",
                              "reschedule", "cancel_visit"}
        req = validator(m.SCHEMAS["disposition.request"])
        no_reason = {k: v for k, v in m.EXAMPLES["disposition.request"][0].items()
                     if k != "reason"}
        with pytest.raises(validation_error()):
            req.validate(no_reason)


def test_d3c3_s02_packet_schema_pins_doc_state_enums() -> None:
    m = av_emr()
    schema = m.SCHEMAS["packet.response"]
    validator(schema)
    assert set(schema["$defs"]["doc_state_active"]["enum"]) == set(z.DOC_STATES_ACTIVE)
    assert set(schema["$defs"]["doc_state_history"]["enum"]) == (
        set(z.DOC_STATES_ACTIVE) | set(z.DOC_STATES_TERMINAL))
    assert "delivered" not in json.dumps(schema)
