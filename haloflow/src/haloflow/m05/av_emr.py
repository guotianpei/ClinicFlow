"""Appointment verification D3c-3: the simulated CGM eMDs connector declaration, the pure import
envelope validator, the finding map and the DATA-05 JSON Schema 2020-12 sets. SYNTHETIC ONLY.

Governing: D3c-3 architecture v1 as amended by v1r1, v1r2 and the baseline-witness corrections
(frozen with the test packet, `codex_d3c3-test-freeze.md`); red accepted at d2d04db
(`codex_d3c3-red-v1r6-source-review.md`).

The declaration is DATA the importer enforces: t216 loads `DECLARATION` into
`m05_av_emr_declarations` / `m05_av_emr_fields`, and t217 validates every envelope against the
loaded field table with the same rules `validate_envelope` applies here (A1, A3 steps 1 and 6).
Refusal details are fixed shapes: constant pointers from the declared set only - never a key
name, a digest of one, or a value (C2).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

DECLARATION_VERSION: Final = 1
SCHEMA_ID: Final = "d3c3.import.v1"
CONNECTOR: Final = "cgm-emds-simulated"
OWN_NOTE_MARKER: Final = "HALOFLOW-AV"
#: The synthetic connector principal t216 registers (`m05_av_emr_connectors`); the only actor
#: t217 admits. Synthetic registry only.
CONNECTOR_PRINCIPAL: Final = "00000000-0000-4000-8000-0000000d3c30"
UNDECLARED_FIELD_PATH: Final = "/fields/<undeclared>"
UNDECLARED_TOP_PATH: Final = "/<undeclared>"

ENTITIES: Final = ("appointment", "insurance", "order", "eligibility_evidence")
QUESTION_TYPES: Final = ("M", "B", "N", "A")
#: The D3a / D1 findings per question type (`av_slice3_units.FINDINGS`, restated so this module
#: stays free of unit imports; U02 pins the equality).
FINDINGS: Final[dict[str, tuple[str, ...]]] = {
    "M": ("active", "inactive"), "B": ("covered", "excluded"),
    "N": ("participating", "not_participating"),
    "A": ("required", "not_required", "conditional"),
}
RESULT_STATUSES: Final = ("available", "absent", "inaccessible", "pending", "failed")
LEDGER_OUTCOMES: Final = ("applied", "held", "superseded_on_arrival", "evidence_absent",
                          "evidence_inaccessible", "evidence_pending", "evidence_failed")
REFUSAL_CODES: Final = ("VERSION_CONFLICT", "UNDECLARED_FIELD", "MALFORMED",
                        "DECLARATION_VERSION", "IDENTITY_REBOUND", "COVERAGE_UNKNOWN",
                        "DEPENDENCY_MISSING", "DISPATCH_REFUSED", "NOT_FOUND", "FORBIDDEN")
TRANSIENT: Final = ("DEPENDENCY_MISSING", "DISPATCH_REFUSED")

TRACE_RE: Final = r"^[A-Za-z0-9_-]{1,64}$"
INSTANT_RE: Final = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z$"
DATE_RE: Final = r"^\d{4}-\d{2}-\d{2}$"


def _f(kind: str, *, required: bool = True, max_len: int = 64, enum: tuple[str, ...] = (),
       nullable: bool = False, required_when: tuple[str, str] | None = None,
       forbidden_when: tuple[str, str] | None = None) -> dict[str, Any]:
    spec: dict[str, Any] = {"kind": kind, "required": required}
    if kind == "text":
        spec["max_length"] = max_len
    if enum:
        spec["enum"] = list(enum)
    if nullable:
        spec["nullable"] = True
    if required_when is not None:
        spec["required_when"] = {"field": required_when[0], "equals": required_when[1]}
    if forbidden_when is not None:
        spec["forbidden_when"] = {"field": forbidden_when[0], "equals": forbidden_when[1]}
    return spec


_PRESENT = ("state", "present")
_NONE = ("state", "none")
_DEPENDENT = ("relationship", "dependent")

#: The connector declaration (A1): each entity declares exactly the fields an existing
#: HaloFlow path consumes; `writes: none`; the gap register of families never charted.
DECLARATION: Final[dict[str, Any]] = {
    "declaration_version": DECLARATION_VERSION,
    "connector": CONNECTOR,
    "environment": "simulated",
    "writes": "none",
    "entities": {
        "appointment": {
            "consumer": "m05_directory_v4 appointment_put",
            "timing": "snapshot at import",
            "versions": "source_version per appointment",
            "reconciliation": "last writer by source_version; an older revision is recorded"
                              " superseded_on_arrival and changes nothing",
            "fields": {
                "appointment_id": _f("text", max_len=128),
                "patient_ref": _f("text", max_len=128),
                "start_at": _f("instant"),
                "status": _f("enum", enum=("booked", "cancelled", "replaced")),
                "confirmation": _f("enum", enum=("confirmed", "not_confirmed", "unknown")),
                "department_tz": _f("text"),
                "source_status": _f("text"),
                "patient_first_name": _f("text"),
                "provider_ref": _f("text"),
                "department_ref": _f("text"),
            },
        },
        "insurance": {
            "consumer": "m05_el_intake put (E1 coverage block)",
            "timing": "snapshot at import",
            "versions": "source_version per coverage",
            "reconciliation": "as appointment",
            "fields": {
                "coverage_id": _f("text", max_len=128),
                "state": _f("enum", enum=("present", "none")),
                "payer_id": _f("text", required=False, required_when=_PRESENT,
                               forbidden_when=_NONE),
                "member_id": _f("text", required=False, required_when=_PRESENT,
                                forbidden_when=_NONE),
                "relationship": _f("enum", required=False, enum=("self", "dependent"),
                                   required_when=_PRESENT, forbidden_when=_NONE),
                "patient_name": _f("text", required=False, required_when=_PRESENT,
                                   forbidden_when=_NONE),
                "patient_dob": _f("date", required=False, required_when=_PRESENT,
                                  forbidden_when=_NONE),
                "subscriber_name": _f("text", required=False, nullable=True,
                                      required_when=_DEPENDENT, forbidden_when=_NONE),
                "subscriber_dob": _f("date", required=False, nullable=True,
                                     required_when=_DEPENDENT, forbidden_when=_NONE),
                "subscriber_member_id": _f("text", required=False, nullable=True,
                                           required_when=_DEPENDENT, forbidden_when=_NONE),
            },
        },
        "order": {
            "consumer": "m05_av_services_put (one services[] element)",
            "timing": "snapshot at import",
            "versions": "source_version per order",
            "reconciliation": "as appointment; every staged order of the appointment is sent",
            "fields": {
                "order_id": _f("text", max_len=128),
                "service_id": _f("text"),
                "category": _f("text"),
                "confirmed": _f("boolean"),
                "procedure_code": _f("text", required=False, max_len=16),
            },
        },
        "eligibility_evidence": {
            "consumer": "av_append (source_class emr)",
            "timing": "observation at import",
            "versions": "source_version per evidence id",
            "reconciliation": "as appointment; av_append supersedes by highest earlier version",
            "readability": "unconfirmed",
            "fields": {
                "evidence_id": _f("text", max_len=128),
                "coverage_id": _f("text", max_len=128),
                "question_type": _f("enum", enum=QUESTION_TYPES),
                "observed_at": _f("instant"),
                "result": _f("result"),
                "source_note": _f("text", required=False, max_len=1024),
            },
        },
    },
    "result": {"statuses": list(RESULT_STATUSES), "findings": {k: list(v) for k, v in
                                                               FINDINGS.items()}},
    "reconciliation": "identity (entity, source_id) per tenant, bound to one appointment_id;"
                      " a correction is a higher source_version",
    "write_back": {"executed": False, "own_note_marker": OWN_NOTE_MARKER,
                   "contract": ["summary", "source_dates", "unresolved_questions",
                                "disposition", "own_note_marker"]},
    "gap_register": ["av", "staff", "document", "emr", "disposition"],
}


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def declaration_digest() -> str:
    """sha256 of the canonical declaration JSON (G01: Python == JSON file == table)."""
    return hashlib.sha256(canonical(DECLARATION).encode()).hexdigest()


def finding_kind(question_type: str, finding: str) -> str:
    """The evidence value kind for a declared finding (the D3a FINDINGS, unchanged)."""
    if question_type not in FINDINGS or finding not in FINDINGS[question_type]:
        raise ValueError("UNDECLARED_FINDING")
    return finding


# --- the envelope validator (pure; t217 applies the same rules) ---------------------------------


@dataclass(frozen=True)
class Refusal:
    code: str
    path: str | None = None
    count: int | None = None
    installed: int | None = None

    def detail(self) -> dict[str, Any]:
        if self.code == "UNDECLARED_FIELD":
            return {"path": self.path, "count": self.count}
        if self.code == "MALFORMED":
            return {"path": self.path}
        if self.code == "DECLARATION_VERSION":
            return {"installed": self.installed}
        return {}


_TOP: Final = ("schema", "declaration_version", "trace_id", "source", "appointment_id",
               "provenance", "observed_at", "fields")


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _text_ok(v: Any, max_len: int) -> bool:
    return isinstance(v, str) and 1 <= len(v) <= max_len


def _value_ok(spec: Mapping[str, Any], v: Any) -> bool:
    if v is None:
        return bool(spec.get("nullable"))
    kind = spec["kind"]
    if kind == "text":
        return _text_ok(v, int(spec["max_length"]))
    if kind == "enum":
        return isinstance(v, str) and v in spec["enum"]
    if kind == "instant":
        return isinstance(v, str) and re.fullmatch(INSTANT_RE, v) is not None
    if kind == "date":
        return isinstance(v, str) and re.fullmatch(DATE_RE, v) is not None
    if kind == "boolean":
        return isinstance(v, bool)
    return False


def _malformed(path: str) -> Refusal:
    return Refusal("MALFORMED", path=path)


def _result_refusal(question_type: Any, result: Any) -> Refusal | None:
    if not isinstance(result, dict) or set(result) - {"status", "finding"}:
        return _malformed("/fields/result")
    status = result.get("status")
    if not isinstance(status, str) or status not in RESULT_STATUSES:
        return _malformed("/fields/result/status")
    if status == "available":
        finding = result.get("finding")
        if not isinstance(finding, str) or question_type not in FINDINGS \
                or finding not in FINDINGS[question_type]:
            return _malformed("/fields/result/finding")
    elif "finding" in result:
        return _malformed("/fields/result/finding")
    return None


def validate_envelope(env: Any) -> Refusal | None:
    """A1 / A3 step 1 (and the typed `result` of step 6), in this order: envelope object;
    declaration version; undeclared keys (top level, then fields; counted, never named);
    typed envelope members; declared fields in declaration order; the entity's own id. None
    when the envelope is acceptable."""
    if not isinstance(env, dict):
        return _malformed("/")
    if not _is_int(env.get("declaration_version")):
        return _malformed("/declaration_version")
    if env["declaration_version"] != DECLARATION_VERSION:
        return Refusal("DECLARATION_VERSION", installed=DECLARATION_VERSION)
    extra = [k for k in env if k not in _TOP]
    if extra:
        return Refusal("UNDECLARED_FIELD", path=UNDECLARED_TOP_PATH, count=len(extra))
    source = env.get("source")
    entity = source.get("entity") if isinstance(source, dict) else None
    fields = env.get("fields")
    if isinstance(fields, dict) and entity in ENTITIES:
        declared = DECLARATION["entities"][entity]["fields"]
        unknown = [k for k in fields if k not in declared]
        if unknown:
            return Refusal("UNDECLARED_FIELD", path=UNDECLARED_FIELD_PATH, count=len(unknown))
    for key in _TOP:
        if key not in env:
            return _malformed(f"/{key}")
    if env["schema"] != SCHEMA_ID:
        return _malformed("/schema")
    if not isinstance(env["trace_id"], str) or re.fullmatch(TRACE_RE, env["trace_id"]) is None:
        return _malformed("/trace_id")
    if not isinstance(source, dict):
        return _malformed("/source")
    if set(source) - {"entity", "source_id", "source_version"}:
        return Refusal("UNDECLARED_FIELD", path=UNDECLARED_TOP_PATH,
                       count=len(set(source) - {"entity", "source_id", "source_version"}))
    if entity not in ENTITIES:
        return _malformed("/source/entity")
    if not _text_ok(source.get("source_id"), 128):
        return _malformed("/source/source_id")
    sv = source.get("source_version")
    if not _is_int(sv) or not isinstance(sv, int) or not 1 <= sv <= 999_999_999:
        return _malformed("/source/source_version")
    if not _text_ok(env["appointment_id"], 128):
        return _malformed("/appointment_id")
    prov = env["provenance"]
    if not isinstance(prov, dict):
        return _malformed("/provenance")
    if set(prov) - {"author", "marker"}:
        return Refusal("UNDECLARED_FIELD", path=UNDECLARED_TOP_PATH,
                       count=len(set(prov) - {"author", "marker"}))
    if prov.get("author") not in ("emr", "haloflow"):
        return _malformed("/provenance/author")
    if "marker" not in prov or not (prov["marker"] is None or _text_ok(prov["marker"], 64)):
        return _malformed("/provenance/marker")
    observed = env["observed_at"]
    if not isinstance(observed, str) or re.fullmatch(INSTANT_RE, observed) is None:
        return _malformed("/observed_at")
    if not isinstance(fields, dict):
        return _malformed("/fields")
    declared = DECLARATION["entities"][entity]["fields"]
    for name, spec in declared.items():
        path = f"/fields/{name}"
        when = spec.get("required_when")
        never = spec.get("forbidden_when")
        if never is not None and fields.get(never["field"]) == never["equals"]:
            if name in fields:
                return _malformed(path)
            continue
        needed = spec["required"] or (when is not None
                                      and fields.get(when["field"]) == when["equals"])
        if name not in fields:
            if needed:
                return _malformed(path)
            continue
        if spec["kind"] == "result":
            refused = _result_refusal(fields.get("question_type"), fields[name])
            if refused is not None:
                return refused
            continue
        value = fields[name]
        if value is None and needed and when is not None:
            return _malformed(path)
        if not _value_ok(spec, value):
            return _malformed(path)
    if entity == "appointment" and fields["appointment_id"] != env["appointment_id"]:
        return _malformed("/fields/appointment_id")
    return None


# --- DATA-05 schemas (JSON Schema 2020-12) -------------------------------------------------------

_DRAFT: Final = "https://json-schema.org/draft/2020-12/schema"


def _field_schema(spec: Mapping[str, Any]) -> dict[str, Any]:
    kind = spec["kind"]
    out: dict[str, Any]
    if kind == "text":
        out = {"type": "string", "minLength": 1, "maxLength": spec["max_length"]}
    elif kind == "enum":
        out = {"type": "string", "enum": list(spec["enum"])}
    elif kind == "instant":
        out = {"type": "string", "pattern": INSTANT_RE}
    elif kind == "date":
        out = {"type": "string", "pattern": DATE_RE}
    elif kind == "boolean":
        out = {"type": "boolean"}
    else:  # result
        out = {"$ref": "#/$defs/result"}
    if spec.get("nullable"):
        out = {"anyOf": [out, {"type": "null"}]}
    return out


def _entity_fields_schema(entity: str) -> dict[str, Any]:
    declared = DECLARATION["entities"][entity]["fields"]
    schema: dict[str, Any] = {
        "type": "object", "additionalProperties": False,
        "properties": {n: _field_schema(s) for n, s in declared.items()},
        "required": [n for n, s in declared.items() if s["required"]]}
    conds: list[dict[str, Any]] = []
    for name, spec in declared.items():
        when = spec.get("required_when")
        if when is not None:
            then: dict[str, Any] = {"required": [name]}
            if spec.get("nullable"):
                then["properties"] = {name: {"not": {"type": "null"}}}
            conds.append({"if": {"properties": {when["field"]: {"const": when["equals"]}},
                                 "required": [when["field"]]}, "then": then})
        never = spec.get("forbidden_when")
        if never is not None:
            conds.append({"if": {"properties": {never["field"]: {"const": never["equals"]}},
                                 "required": [never["field"]]},
                          "then": {"not": {"required": [name]}}})
    if entity == "eligibility_evidence":
        for qt, findings in FINDINGS.items():
            conds.append({"if": {"properties": {"question_type": {"const": qt}}},
                          "then": {"properties": {"result": {"properties": {
                              "finding": {"enum": list(findings)}}}}}})
    if conds:
        schema["allOf"] = conds
    return schema


ENVELOPE_SCHEMA: Final[dict[str, Any]] = {
    "$schema": _DRAFT,
    "$id": "urn:haloflow:d3c3:import.request:v1",
    "type": "object", "additionalProperties": False, "required": list(_TOP),
    "properties": {
        "schema": {"const": SCHEMA_ID},
        "declaration_version": {"const": DECLARATION_VERSION},
        "trace_id": {"type": "string", "pattern": TRACE_RE},
        "source": {"type": "object", "additionalProperties": False,
                   "required": ["entity", "source_id", "source_version"],
                   "properties": {"entity": {"enum": list(ENTITIES)},
                                  "source_id": {"type": "string", "minLength": 1,
                                                "maxLength": 128},
                                  "source_version": {"type": "integer", "minimum": 1,
                                                     "maximum": 999999999}}},
        "appointment_id": {"type": "string", "minLength": 1, "maxLength": 128},
        "provenance": {"type": "object", "additionalProperties": False,
                       "required": ["author", "marker"],
                       "properties": {"author": {"enum": ["emr", "haloflow"]},
                                      "marker": {"anyOf": [
                                          {"type": "string", "minLength": 1, "maxLength": 64},
                                          {"type": "null"}]}}},
        "observed_at": {"type": "string", "pattern": INSTANT_RE},
        "fields": {"type": "object"},
    },
    "allOf": [{"if": {"properties": {"source": {"properties": {"entity": {"const": e}}}}},
               "then": {"properties": {"fields": {"$ref": f"#/$defs/fields_{e}"}}}}
              for e in ENTITIES],
    "$defs": {
        **{f"fields_{e}": _entity_fields_schema(e) for e in ENTITIES},
        "result": {"type": "object", "additionalProperties": False, "required": ["status"],
                   "properties": {"status": {"enum": list(RESULT_STATUSES)},
                                  "finding": {"type": "string"}},
                   "if": {"properties": {"status": {"const": "available"}}},
                   "then": {"required": ["finding"]},
                   "else": {"not": {"required": ["finding"]}}},
    },
}

_DETAIL_BY_CODE: Final[dict[str, dict[str, Any] | None]] = {
    "UNDECLARED_FIELD": {"type": "object", "additionalProperties": False,
                         "required": ["path", "count"],
                         "properties": {"path": {"enum": [UNDECLARED_FIELD_PATH,
                                                          UNDECLARED_TOP_PATH]},
                                        "count": {"type": "integer", "minimum": 1}}},
    "MALFORMED": {"type": "object", "additionalProperties": False, "required": ["path"],
                  "properties": {"path": {"type": "string", "pattern": r"^/[a-z_/<>]*$"}}},
    "DECLARATION_VERSION": {"type": "object", "additionalProperties": False,
                            "required": ["installed"],
                            "properties": {"installed": {"type": "integer"}}},
    "COVERAGE_UNKNOWN": {"type": "object", "additionalProperties": False,
                         "required": ["reason"],
                         "properties": {"reason": {"enum": ["coverage_id",
                                                            "coverage_replaced"]}}},
    "DEPENDENCY_MISSING": {"type": "object", "additionalProperties": False,
                           "required": ["dependency"],
                           "properties": {"dependency": {"const": "appointment"}}},
    "DISPATCH_REFUSED": {"type": "object", "additionalProperties": False,
                         "required": ["reason"],
                         "properties": {"reason": {"type": "string",
                                                   "pattern": "^[a-z_]{1,40}$"}}},
    "VERSION_CONFLICT": None, "IDENTITY_REBOUND": None, "NOT_FOUND": None, "FORBIDDEN": None,
}


def _refusal_variant(code: str, detail: dict[str, Any] | None) -> dict[str, Any]:
    props: dict[str, Any] = {"schema_version": {"const": 1}, "outcome": {"const": code}}
    required = ["schema_version", "outcome"]
    if detail is not None:
        props["detail"] = detail
        required.append("detail")
    else:
        props["detail"] = {"type": "object", "maxProperties": 0}
    return {"type": "object", "additionalProperties": False, "required": required,
            "properties": props}


IMPORT_RESPONSE_SCHEMA: Final[dict[str, Any]] = {
    "$schema": _DRAFT, "$id": "urn:haloflow:d3c3:import.response:v1",
    "type": "object", "additionalProperties": False,
    "required": ["schema_version", "outcome", "import_id"],
    "properties": {
        "schema_version": {"const": 1},
        "outcome": {"enum": [*LEDGER_OUTCOMES, "replayed"]},
        "import_id": {"type": "string", "format": "uuid"},
        "detail": {"type": "object", "propertyNames": {"pattern": "^[a-z_]{1,32}$"},
                   "additionalProperties": {"type": ["string", "integer", "boolean", "array",
                                                     "null"]}},
    },
}

IMPORT_REFUSAL_SCHEMA: Final[dict[str, Any]] = {
    "$schema": _DRAFT, "$id": "urn:haloflow:d3c3:import.refusal:v1",
    "oneOf": [_refusal_variant(code, detail) for code, detail in _DETAIL_BY_CODE.items()],
}

_DOC_ACTIVE: Final = ["queued", "reconciliation_pending", "failed"]
_DOC_HISTORY: Final = [*_DOC_ACTIVE, "confirmed", "staff_reported_manual_entry"]
_UUID_OR_NULL: Final = {"anyOf": [{"type": "string", "format": "uuid"}, {"type": "null"}]}


def _closed(required: list[str], props: dict[str, Any], sid: str,
            defs: dict[str, Any] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"$schema": _DRAFT, "$id": f"urn:haloflow:d3c3:{sid}:v1",
                           "type": "object", "additionalProperties": False,
                           "required": required, "properties": props}
    if defs:
        out["$defs"] = defs
    return out


_ATTRIBUTION: Final = {"type": "object", "additionalProperties": False,
                       "required": ["principal_kind", "principal_id", "auth_method",
                                    "execution_id", "request_id", "purpose_code"],
                       "properties": {"principal_kind": {"enum": ["actor", "workload"]},
                                      "principal_id": {"type": "string", "format": "uuid"},
                                      "auth_method": {"type": "string"},
                                      "execution_id": {"type": "string", "format": "uuid"},
                                      "request_id": {"type": ["string", "null"]},
                                      "purpose_code": {"type": "string"}}}
_KEY64: Final = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
_REFUSAL_CODE: Final = {"type": "string", "pattern": "^[A-Za-z_]{2,40}$"}


_INT: Final = {"type": "integer", "minimum": 0}
#: The prepare token as the service returns and resends it (av_staff.py; D3b PR-1).
_TOKEN: Final = {"type": "object", "additionalProperties": False,
                 "required": ["assessment_revision", "case_version", "context_revision",
                              "evidence_high_water", "generation", "input_fingerprint",
                              "obligation_version", "occurrence"],
                 "properties": {"assessment_revision": _INT, "case_version": _INT,
                                "context_revision": _INT, "evidence_high_water": _INT,
                                "generation": _INT, "input_fingerprint": _KEY64,
                                "obligation_version": _INT, "occurrence": _INT}}


def _staff_command(action: str, body_ref: str) -> dict[str, Any]:
    return {"schema_version": {"const": 1}, "appointment_ref": {"type": "string",
                                                               "format": "uuid"},
            "obligation_key": _KEY64, "action": {"const": action}, "token": _TOKEN,
            "body": {"$ref": body_ref}, "idempotency_key": {"type": "string", "minLength": 1},
            "attribution": _ATTRIBUTION}


_COMMAND_KEYS: Final = ["schema_version", "appointment_ref", "obligation_key", "action", "token",
                        "body", "idempotency_key", "attribution"]
# The existing staff gateway's vocabularies (t196 `av_staff_units`; restated so this module
# stays free of unit imports; the unit row U-F4 pins equality with the gateway's constants).
CHANNELS: Final = ("payer_phone", "payer_portal", "payer_fax", "patient_provided", "emr_record",
                   "other")
PAYER_FACT_CHANNELS: Final = ("payer_phone", "payer_portal", "payer_fax", "emr_record", "other")
CLAIM_LEVELS: Final = ("suggested", "prepared", "sent", "acknowledged",
                       "staff_reported_completed")
WAITING_REASONS: Final = ("patient", "payer", "clinic")
DISPOSITION_TYPES: Final = ("proceed_self_pay_acknowledged", "proceed_clinic_risk",
                            "reschedule", "cancel_visit")
CLARIFICATION_DIMS: Final = ("category", "site", "provider", "procedure_code")
OBLIGATION_TYPES: Final = ("verification", "clarification", "disposition", "handoff_auth")
WORK_STATES: Final = ("open", "waiting", "closed")
#: The t196 instant (`av_parse_instant`): microseconds and Z, exactly.
STAFF_INSTANT_RE: Final = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$"
#: WRK-07: an explicit treatment per remaining open question.
REMAINING_RE: Final = r"^(accepted_unresolved|cease_to_apply:[a-z][a-z0-9_]{0,63})$"

_STAFF_INSTANT: Final = {"type": "string", "pattern": STAFF_INSTANT_RE}
_LIMITATIONS: Final = {"type": "string", "minLength": 1, "maxLength": 500}
_TEXT: Final = {"type": "string", "minLength": 1, "maxLength": 500}
_OTHER_NEEDS_LIMITATIONS: Final = {"if": {"properties": {"channel": {"const": "other"}},
                                          "required": ["channel"]},
                                   "then": {"required": ["limitations"]}}
#: R6 / OD-D3C2 (t196 `v_dim IN ('category', 'procedure_code') AND v_channel <> 'emr_record'`):
#: a clinical value from any channel but the EMR record needs `clinic_confirmed: true` in the
#: BODY. Whether the actor may confirm is a runtime authority check (FORBIDDEN), not a schema
#: condition; site / provider clarifications carry no confirmation condition.
_CLINICAL_NEEDS_CONFIRMATION: Final = {
    "if": {"properties": {"dim": {"enum": ["category", "procedure_code"]},
                          "channel": {"not": {"const": "emr_record"}}},
           "required": ["dim", "channel"]},
    "then": {"properties": {"clinic_confirmed": {"const": True}},
             "required": ["clinic_confirmed"]}}

#: record_evidence bodies: one CLOSED variant per kind the gateway accepts (t196 lines
#: `v_kind IN ('answer', 'contact', 'clarification_answer')`); a channel is required for every
#: kind; `other` requires limitations (1..500).
_RECORD_EVIDENCE_DEFS: Final[dict[str, Any]] = {
    "instant": _STAFF_INSTANT,
    "limitations": _LIMITATIONS,
    # WRK-02: a nullable source / representative reference; the gateway records an explicit
    # null (or omission) as 'unavailable' (t196 `COALESCE(body ->> 'reference', 'unavailable')`)
    "reference": {"type": ["string", "null"], "minLength": 1, "maxLength": 128},
    "channel": {"enum": list(CHANNELS)},
    "answer": {
        "type": "object", "additionalProperties": False,
        "required": ["kind", "finding", "channel", "observed_at"],
        "properties": {
            "kind": {"const": "answer"},
            "finding": {"type": "string", "pattern": "^[a-z_]{1,40}$"},
            "channel": {"enum": list(PAYER_FACT_CHANNELS)},
            "observed_at": {"$ref": "#/$defs/instant"},
            "scope": {"type": "object", "propertyNames": {"pattern": "^[a-z_]{1,32}$"},
                      "additionalProperties": {"type": "string", "minLength": 1,
                                               "maxLength": 128}},
            "valid_from": {"$ref": "#/$defs/instant"},
            "valid_to": {"$ref": "#/$defs/instant"},
            "conditions": {"type": "array", "minItems": 1, "maxItems": 16,
                           "items": {"type": "string", "minLength": 1, "maxLength": 200}},
            "reference": {"$ref": "#/$defs/reference"},
            "limitations": {"$ref": "#/$defs/limitations"}},
        **_OTHER_NEEDS_LIMITATIONS},
    "contact": {
        "type": "object", "additionalProperties": False,
        "required": ["kind", "channel", "claim_level", "awaiting_reply"],
        "properties": {
            "kind": {"const": "contact"},
            "channel": {"$ref": "#/$defs/channel"},
            "claim_level": {"enum": list(CLAIM_LEVELS)},
            "awaiting_reply": {"type": "boolean"},
            "waiting_reason": {"enum": list(WAITING_REASONS)},
            "review_at": {"$ref": "#/$defs/instant"},
            "limitations": {"$ref": "#/$defs/limitations"}},
        "allOf": [_OTHER_NEEDS_LIMITATIONS,
                  {"if": {"properties": {"awaiting_reply": {"const": True}},
                          "required": ["awaiting_reply"]},
                   "then": {"required": ["waiting_reason", "review_at"]}}]},
    "clarification_answer": {
        "type": "object", "additionalProperties": False,
        "required": ["kind", "dim", "value", "channel", "observed_at"],
        "properties": {
            "kind": {"const": "clarification_answer"},
            "dim": {"enum": list(CLARIFICATION_DIMS)},
            "value": {"type": "string", "pattern": "^[A-Za-z0-9_.-]{1,64}$"},
            "channel": {"$ref": "#/$defs/channel"},
            "observed_at": {"$ref": "#/$defs/instant"},
            "clinic_confirmed": {"type": "boolean"},
            "service_id": {"type": "string", "minLength": 1, "maxLength": 64},
            "reference": {"$ref": "#/$defs/reference"},
            "limitations": {"$ref": "#/$defs/limitations"}},
        "allOf": [_OTHER_NEEDS_LIMITATIONS, _CLINICAL_NEEDS_CONFIRMATION]},
    "body": {"oneOf": [{"$ref": "#/$defs/answer"}, {"$ref": "#/$defs/contact"},
                       {"$ref": "#/$defs/clarification_answer"}]},
}
#: disposition body (t196 + WRK-07): type from the owner-approved list, a non-blank reason of
#: at most 500 characters, and `remaining` mapping each open question KEY to its treatment.
_DISPOSITION_DEFS: Final[dict[str, Any]] = {
    "disposition_type": {"enum": list(DISPOSITION_TYPES)},
    "body": {"type": "object", "additionalProperties": False,
             "required": ["type", "reason", "remaining"],
             "properties": {
                 "type": {"$ref": "#/$defs/disposition_type"},
                 "reason": {"type": "string", "minLength": 1, "maxLength": 500,
                            "pattern": r"\S"},
                 "remaining": {"type": "object",
                               "propertyNames": {"pattern": "^[0-9a-f]{64}$"},
                               "additionalProperties": {"type": "string",
                                                        "pattern": REMAINING_RE}}}},
}

_S: Final = {"type": "string"}
_S_NULL: Final = {"type": ["string", "null"]}
_INT_NULL: Final = {"type": ["integer", "null"]}
_KEY64_NULL: Final = {"anyOf": [{"type": "string", "pattern": "^[0-9a-f]{64}$"},
                                {"type": "null"}]}


def _obj(props: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    """A closed object; every listed property required unless `required` narrows it."""
    return {"type": "object", "additionalProperties": False,
            "required": list(props) if required is None else required, "properties": props}


#: The staff packet as `av_staff_packet` returns it at t218: the D3c-1 body (t196), the D3c-2
#: `documents` (t209) and the D3c-3 overlay (t218: documentation, documentation_history,
#: evidence, dispositions). Every level is closed.
_PACKET_DEFS: Final[dict[str, Any]] = {
    "doc_state_active": {"enum": _DOC_ACTIVE},
    "doc_state_history": {"enum": _DOC_HISTORY},
    "documentation_active": _obj({
        "obligation_key": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
        "event_id": {"type": "string", "format": "uuid"},
        "doc_state": {"$ref": "#/$defs/doc_state_active"},
        "item_id": _UUID_OR_NULL,
        "action": {"const": "DOCUMENT"}, "owner": {"const": "e5_item"},
        "state": {"enum": ["ready", "blocked"]}}),
    "documentation_history": _obj({
        "event_id": {"type": "string", "format": "uuid"},
        "class": _S, "reason": _S, "coverage_version": _INT_NULL,
        "verification_id": _UUID_OR_NULL,
        "doc_state": {"$ref": "#/$defs/doc_state_history"},
        "item_id": _UUID_OR_NULL, "outcome_code": _S_NULL, "created_at": _S}),
    # D1 question / obligation scope (evaluator `_scopes`): {} (policy and non-coverage types),
    # or the coverage pair, plus service_id for service types (B, A, ...), plus provider and
    # site (both, nullable) for N, which is NOT a service type. t196 emits
    # `COALESCE(question.scope, '{}')`, never null.
    "scope": {"type": "object", "additionalProperties": False,
              "properties": {"coverage_id": {"type": "string", "minLength": 1},
                             "coverage_version": {"type": "integer", "minimum": 1},
                             "service_id": {"type": "string", "minLength": 1},
                             "provider": _S_NULL, "site": _S_NULL},
              "dependentRequired": {"coverage_id": ["coverage_version"],
                                    "coverage_version": ["coverage_id"],
                                    "service_id": ["coverage_id"],
                                    "provider": ["coverage_id", "site"],
                                    "site": ["coverage_id", "provider"]}},
    # every key below is ALWAYS emitted by the t196 builder (jsonb_build_object); a value may
    # be null where the source can be absent, so each key is required and nullable explicitly
    "question": _obj({"type": _S_NULL, "key": _KEY64_NULL, "scope": {"$ref": "#/$defs/scope"},
                      "finding": _S_NULL, "adequacy": _S_NULL, "reason": _S_NULL}),
    # one services[] code (the D3c-1 R6 shape, av_emr_service): {code, confirmed}
    "code": _obj({"code": {"type": "string", "minLength": 1},
                  "confirmed": {"type": "boolean"}}),
    "service": _obj({"service_id": _S_NULL, "category": _S_NULL,
                     "confirmed": {"type": ["boolean", "null"]},
                     "codes": {"type": "array", "items": {"$ref": "#/$defs/code"}},
                     "service_date": {"anyOf": [{"type": "string",
                                                 "pattern": r"^\d{4}-\d{2}-\d{2}$"},
                                                {"type": "null"}]},
                     "provider": _S_NULL, "site": _S_NULL}),
    "insurance": _obj({"payer_id": _S_NULL, "product": {"type": "null"},
                       "member_last4": {"type": ["string", "null"], "maxLength": 4}}),
    "known_evidence": _obj({"question_type": _S, "finding": _S_NULL,
                            "status": {"enum": ["accepted", "rejected"]},
                            "reason": _S_NULL, "environment": _S_NULL}),
    "prior_attempt": _obj({"attempt_id": {"type": "string", "format": "uuid"}, "state": _S,
                           "operation_ref": _S, "reason": _S_NULL, "created_at": _S}),
    "channel": _obj({"route": _S, "approved_destination": {"enum": ["PORTAL", None]}}),
    "residual_question": _obj({"type": _S_NULL, "key": _KEY64_NULL, "label": _S_NULL}),
    "capture": _obj({"required": {"type": "array", "items": _S},
                     "optional": {"type": "array", "items": _S},
                     "fields": {"type": "array", "items": _obj({"name": _S,
                                                                "label": _S_NULL})}}),
    # work-state waiting columns: reason NOT NULL (default 'none'), review_at nullable
    "waiting": _obj({"reason": {"enum": ["none", *WAITING_REASONS]}, "review_at": _S_NULL}),
    "contact": _obj({"channel": {"enum": list(CHANNELS)},
                     "claim_level": {"enum": [*CLAIM_LEVELS, "independently_confirmed"]},
                     "awaiting_reply": {"type": "boolean"}, "actor": _S,
                     "idempotency_key": _S, "created_at": _S,
                     "limitations": {"type": ["string", "null"], "maxLength": 500}}),
    "document": _obj({"document_id": {"type": "string", "format": "uuid"},
                      "source_version": {"type": "integer", "minimum": 1},
                      "source_class": _S, "observed_at": _S_NULL, "state": _S,
                      "outcome": _S_NULL, "reason": _S_NULL,
                      "untrusted_content_noted": {"type": "boolean"},
                      "advisory": {"type": "array",
                                   "items": _obj({"kind": _S, "label": _S_NULL})},
                      "reference_hint": {"type": "string",
                                         "pattern": "^doc:[0-9a-f-]{36}:[0-9]+$"}}),
    "evidence": _obj({"seq": {"type": "integer", "minimum": 1}, "question_type": _S,
                      "coverage_version": _INT_NULL, "source_class": _S_NULL,
                      "finding": _S_NULL, "reason": _S_NULL, "environment": _S_NULL,
                      "observed_at": _S_NULL}),
    "disposition": _obj({"type": {"enum": list(DISPOSITION_TYPES)},
                         "obligation_key": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                         "occurrence": {"type": "integer", "minimum": 0}, "created_at": _S}),
}
_PACKET_PROPS: Final[dict[str, Any]] = {
    "schema_version": {"const": 1},
    "obligation_key": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
    "occurrence": {"type": "integer", "minimum": 0},
    "obligation_type": {"enum": list(OBLIGATION_TYPES)},
    "state": {"enum": list(WORK_STATES)},
    "question": {"$ref": "#/$defs/question"},
    "why_required": _S_NULL,
    "service": {"$ref": "#/$defs/service"},
    "insurance": {"$ref": "#/$defs/insurance"},
    "known_evidence": {"type": "array", "items": {"$ref": "#/$defs/known_evidence"}},
    "prior_attempts": {"type": "array", "items": {"$ref": "#/$defs/prior_attempt"}},
    "channel": {"$ref": "#/$defs/channel"},
    "residual_question": {"$ref": "#/$defs/residual_question"},
    "capture": {"$ref": "#/$defs/capture"},
    "authorized_actions": {"type": "array", "items": {"type": "string",
                                                       "pattern": "^[A-Z_]{1,32}$"}},
    "owner": _S_NULL, "queue": _S, "due": _S_NULL,
    "waiting": {"$ref": "#/$defs/waiting"},
    "contacts": {"type": "array", "items": {"$ref": "#/$defs/contact"}},
    "labels": {"type": "object", "additionalProperties": _S_NULL},
    "documents": {"type": "array", "items": {"$ref": "#/$defs/document"}},
    "documentation": {"type": "array", "items": {"$ref": "#/$defs/documentation_active"}},
    "documentation_history": {"type": "array",
                              "items": {"$ref": "#/$defs/documentation_history"}},
    "evidence": {"type": "array", "items": {"$ref": "#/$defs/evidence"}},
    "dispositions": {"type": "array", "items": {"$ref": "#/$defs/disposition"}},
}
#: The packet object itself (embedded in prepare as `packet`).
PACKET_OBJECT: Final[dict[str, Any]] = _obj(_PACKET_PROPS)

PACKET_RESPONSE_SCHEMA: Final[dict[str, Any]] = _closed(
    [*_PACKET_PROPS, "outcome"], {**_PACKET_PROPS, "outcome": {"const": "ok"}},
    "packet.response", _PACKET_DEFS)


_QTYPE: Final = {"enum": ["M", "B", "N", "A"]}
#: S03 the bound simulated-payer request (D3b `bound` request; inputs vary by operation).
_INQUIRY_REQUEST: Final = _closed(
    ["context_revision", "inputs", "operation_ref", "questions"],
    {"context_revision": _INT, "inputs": {"type": "object"},
     "operation_ref": {"type": "string", "minLength": 1},
     "questions": {"type": "array", "minItems": 1, "items": {
         "type": "object", "additionalProperties": False,
         "required": ["question_key", "scope", "type"],
         "properties": {"question_key": _KEY64, "scope": {"type": "object"},
                        "type": _QTYPE}}}},
    "inquiry.request")
#: S03 the settled payer result (the D3b result validator's closed shape, av_slice3_units).
_INQUIRY_RESPONSE: Final = _closed(
    ["answers", "status"],
    {"status": {"enum": ["answered", "partial", "conditional"]},
     "answers": {"type": "array", "minItems": 1, "items": {
         "type": "object", "additionalProperties": False,
         "required": ["question_key", "finding", "value"],
         "properties": {"question_key": _KEY64, "finding": {"type": "string"},
                        "value": {"type": "object", "additionalProperties": False,
                                  "required": ["kind"],
                                  "properties": {"kind": {"type": "string"}}},
                        "conditions": {"type": "array", "minItems": 1, "maxItems": 16,
                                       "items": {"type": "string"}}}}}},
    "inquiry.response")
#: S04 the staff prepare response: the CLOSED t218 packet (the same object packet.response
#: pins) and the token resent on apply.
_PREPARE: Final = _closed(
    ["schema_version", "outcome", "action", "packet", "token"],
    {"schema_version": {"const": 1}, "outcome": {"const": "ok"},
     "action": {"enum": ["record_evidence", "disposition"]},
     "packet": PACKET_OBJECT,
     "token": _TOKEN},
    "record_evidence.prepare", _PACKET_DEFS)
_ACTION_EVENT: Final = {
    "type": "object", "additionalProperties": False,
    "required": ["dedupe_key", "event_id", "event_type", "metadata", "occurred_at",
                 "patient_id"],
    "properties": {
        "dedupe_key": {"type": "string"}, "event_id": {"type": "string", "format": "uuid"},
        "event_type": {"const": "m05_av_staff_action"}, "occurred_at": {"type": "string"},
        "patient_id": {"type": "string", "format": "uuid"},
        "metadata": {"type": "object", "additionalProperties": False,
                     "required": ["action", "appointment_ref", "idempotency_key",
                                  "limitations_digest", "obligation_key", "occurrence",
                                  "reason_digest", "request_digest", "result_code",
                                  "versions"],
                     "properties": {"action": {"type": "string"},
                                    "appointment_ref": {"type": "string", "format": "uuid"},
                                    "idempotency_key": {"type": "string"},
                                    "limitations_digest": {"anyOf": [_KEY64, {"type": "null"}]},
                                    "obligation_key": _KEY64, "occurrence": _INT,
                                    "reason_digest": {"anyOf": [_KEY64, {"type": "null"}]},
                                    "request_digest": _KEY64,
                                    "result_code": {"const": "ok"},
                                    "versions": {
                                        "type": "object", "additionalProperties": False,
                                        "required": ["assessment_revision", "context_revision",
                                                     "obligation_version"],
                                        "properties": {"assessment_revision": _INT_NULL,
                                                       "context_revision": _INT_NULL,
                                                       "obligation_version": _INT}}}}}}


def _staff_response(sid: str, action: str) -> dict[str, Any]:
    """S04 / S05 the staff apply success response (the t196 action result + its event). The
    state is the occurrence's work state AFTER the action: record_evidence leaves it open, or
    `waiting` for an accepted contact with awaiting_reply=true (t196 contact branch), and covers
    nothing; a disposition closes it and covers at least the target occurrence."""
    covered_item = {"type": "object", "additionalProperties": False,
                    "required": ["obligation_key", "occurrence"],
                    "properties": {"obligation_key": _KEY64, "occurrence": _INT}}
    if action == "disposition":
        covered = {"type": "array", "minItems": 1, "items": covered_item}
        state: dict[str, Any] = {"const": "closed"}
    else:
        covered = {"type": "array", "maxItems": 0}
        state = {"enum": ["open", "waiting"]}
    return _closed(
        ["schema_version", "outcome", "action", "covered", "event", "obligation_key",
         "occurrence", "state", "version"],
        {"schema_version": {"const": 1}, "outcome": {"const": "ok"},
         "action": {"const": action}, "covered": covered,
         "event": _ACTION_EVENT, "obligation_key": _KEY64, "occurrence": _INT,
         "state": state, "version": _INT},
        sid)


_TOKEN_FIELDS: Final = ["assessment_revision", "case_version", "context_revision",
                        "evidence_high_water", "generation", "input_fingerprint",
                        "obligation_version", "occurrence"]           # == _TOKEN required
#: t196 `_STRUCTURED_KEYS`: the body keys a CONFLICT echoes back (restated; the unit row pins
#: equality). Free text (reason, limitations, reference, conditions) is never echoed.
STRUCTURED_KEYS: Final = ("kind", "finding", "scope", "channel", "claim_level", "awaiting_reply",
                          "waiting_reason", "review_at", "queue", "type", "dim", "value",
                          "observed_at", "clinic_confirmed", "supersedes", "remaining",
                          "service_id", "owner")


def _staff_refusal(sid: str, *, conflict: bool = False) -> dict[str, Any]:
    """A staff refusal: {schema_version, outcome, fields?} (t196 `_refuse`; MALFORMED names
    the fields). With `conflict`, also the t196 freshness CONFLICT: the changed token fields,
    the fresh packet and token, and the submitted STRUCTURED body keys (never free text)."""
    plain = _obj({"schema_version": {"const": 1},
                  "outcome": {"allOf": [_REFUSAL_CODE, {"not": {"const": "CONFLICT"}}]},
                  "fields": {"type": "array", "items": {"type": "string"}},
                  "reason": {"type": "string"}}, ["schema_version", "outcome"])
    if not conflict:
        return {"$schema": _DRAFT, "$id": f"urn:haloflow:d3c3:{sid}:v1", **plain}
    recovery = _obj({
        "schema_version": {"const": 1}, "outcome": {"const": "CONFLICT"},
        "conflict_fields": {"type": "array", "minItems": 1, "uniqueItems": True,
                            "items": {"enum": _TOKEN_FIELDS}},
        "packet": PACKET_OBJECT, "token": _TOKEN,
        "submitted_structured": {"type": "object", "required": ["action"],
                                 "propertyNames": {"enum": ["action", *STRUCTURED_KEYS]},
                                 "properties": {"action": {"type": "string"}}}})
    return {"$schema": _DRAFT, "$id": f"urn:haloflow:d3c3:{sid}:v1",
            "oneOf": [plain, recovery], "$defs": _PACKET_DEFS}


SCHEMAS: Final[dict[str, dict[str, Any]]] = {
    "import.request": ENVELOPE_SCHEMA,
    "import.response": IMPORT_RESPONSE_SCHEMA,
    "import.refusal": IMPORT_REFUSAL_SCHEMA,
    "inquiry.request": _INQUIRY_REQUEST,
    "inquiry.response": _INQUIRY_RESPONSE,
    "inquiry.refusal": _staff_refusal("inquiry.refusal"),
    "record_evidence.prepare": _PREPARE,
    "record_evidence.request": _closed(_COMMAND_KEYS, _staff_command(
        "record_evidence", "#/$defs/body"), "record_evidence.request", _RECORD_EVIDENCE_DEFS),
    "record_evidence.response": _staff_response("record_evidence.response", "record_evidence"),
    "record_evidence.refusal": _staff_refusal("record_evidence.refusal", conflict=True),
    "disposition.request": _closed(_COMMAND_KEYS, _staff_command(
        "disposition", "#/$defs/body"), "disposition.request", _DISPOSITION_DEFS),
    "disposition.response": _staff_response("disposition.response", "disposition"),
    "disposition.refusal": _staff_refusal("disposition.refusal", conflict=True),
    "packet.response": PACKET_RESPONSE_SCHEMA,
}

_ATTR_EXAMPLE: Final = {"principal_kind": "actor",
                        "principal_id": "00000000-0000-4000-8000-0000000d3c01",
                        "auth_method": "test",
                        "execution_id": "00000000-0000-4000-8000-00000005ae01",
                        "request_id": None, "purpose_code": "operations"}
_REF_EXAMPLE: Final = "00000000-0000-4000-8000-0000000000a1"


_TOKEN_EXAMPLE: Final = {"assessment_revision": 3, "case_version": 0, "context_revision": 2,
                         "evidence_high_water": 2, "generation": 3, "input_fingerprint": "e" * 64,
                         "obligation_version": 1, "occurrence": 1}
_KEY_EXAMPLE: Final = "0" * 64


def _staff_cmd(action: str, body: dict[str, Any]) -> dict[str, Any]:
    return {"schema_version": 1, "appointment_ref": _REF_EXAMPLE,
            "obligation_key": _KEY_EXAMPLE, "action": action, "token": dict(_TOKEN_EXAMPLE),
            "body": body, "idempotency_key": "idem-example", "attribution": dict(_ATTR_EXAMPLE)}


def _staff_resp(action: str, state: str) -> dict[str, Any]:
    return {"schema_version": 1, "outcome": "ok", "action": action,
            "covered": [{"obligation_key": _KEY_EXAMPLE, "occurrence": 1}]
            if action == "disposition" else [],
            "event": {"dedupe_key": "avact:example",
                      "event_id": "00000000-0000-4000-8000-0000000000e1",
                      "event_type": "m05_av_staff_action",
                      "occurred_at": "2026-12-05T12:00:00.000000Z",
                      "patient_id": "00000000-0000-4000-8000-0000000000b1",
                      "metadata": {"action": action, "appointment_ref": _REF_EXAMPLE,
                                   "idempotency_key": "idem-example",
                                   "limitations_digest": None,
                                   "obligation_key": _KEY_EXAMPLE, "occurrence": 1,
                                   "reason_digest": None, "request_digest": "d" * 64,
                                   "result_code": "ok",
                                   "versions": {"assessment_revision": 3,
                                                "context_revision": 2,
                                                "obligation_version": 2}}},
            "obligation_key": _KEY_EXAMPLE, "occurrence": 1, "state": state, "version": 2}


_INSTANT_EXAMPLE: Final = "2026-12-05T11:59:00.000000Z"
_PACKET_EXAMPLE: Final[dict[str, Any]] = {
    "schema_version": 1, "obligation_key": _KEY_EXAMPLE, "occurrence": 1,
    "obligation_type": "verification", "state": "open",
    "question": {"type": "B", "key": "1" * 64, "scope": {"coverage_id": "cov:SYN-ANTHEM",
                                                         "coverage_version": 2},
                 "finding": "unknown", "adequacy": "insufficient", "reason": "no_evidence"},
    "why_required": "Benefit coverage must be confirmed",
    "service": {"service_id": "S1", "category": "consult", "confirmed": True,
                "codes": [{"code": "99213", "confirmed": True}],
                "service_date": "2026-12-09", "provider": "prv-1", "site": "site-1"},
    "insurance": {"payer_id": "SYN-ANTHEM", "product": None, "member_last4": "0001"},
    "known_evidence": [{"question_type": "M", "finding": "active", "status": "accepted",
                        "reason": "payer_answer", "environment": None}],
    "prior_attempts": [], "channel": {"route": "none", "approved_destination": None},
    "residual_question": {"type": "B", "key": "1" * 64, "label": "Benefit"},
    "capture": {"required": ["finding", "observed_at", "channel"], "optional": [],
                "fields": [{"name": "finding", "label": "Finding"}]},
    "authorized_actions": ["RECORD_EVIDENCE"], "owner": None, "queue": "av",
    "due": "2026-12-06T12:00:00.000000Z", "waiting": {"reason": "none", "review_at": None},
    "contacts": [], "labels": {"obligation.verification": "Verification"}, "documents": [],
    "documentation": [], "documentation_history": [],
    "evidence": [{"seq": 1, "question_type": "M", "coverage_version": 2,
                  "source_class": "emr", "finding": "active", "reason": "emr_record",
                  "environment": "simulated", "observed_at": "2026-12-04T12:00:00.000000Z"}],
    "dispositions": []}


def _env_example(entity: str, fields: dict[str, Any], source_id: str) -> dict[str, Any]:
    return {"schema": SCHEMA_ID, "declaration_version": DECLARATION_VERSION,
            "trace_id": "trace-example", "source": {"entity": entity, "source_id": source_id,
                                                    "source_version": 1},
            "appointment_id": "APT-EX", "provenance": {"author": "emr", "marker": None},
            "observed_at": "2026-12-05T12:00:00Z", "fields": fields}


EXAMPLES: Final[dict[str, list[dict[str, Any]]]] = {
    "import.request": [
        _env_example("appointment", {
            "appointment_id": "APT-EX", "patient_ref": "00000000-0000-4000-8000-0000000000b1",
            "start_at": "2026-12-09T14:00:00Z", "status": "booked",
            "confirmation": "not_confirmed", "department_tz": "America/New_York",
            "source_status": "booked", "patient_first_name": "Synthetic",
            "provider_ref": "prv-1", "department_ref": "dept-1"}, "APT-EX"),
        _env_example("insurance", {
            "coverage_id": "COV-EX", "state": "present", "payer_id": "SYN-ANTHEM",
            "member_id": "M000001", "relationship": "self", "patient_name": "Synthetic Patient",
            "patient_dob": "1970-01-01", "subscriber_name": None, "subscriber_dob": None,
            "subscriber_member_id": None}, "COV-EX"),
        _env_example("order", {"order_id": "ORD-EX", "service_id": "S1", "category": "consult",
                               "confirmed": True, "procedure_code": "99213"}, "ORD-EX"),
        _env_example("eligibility_evidence", {
            "evidence_id": "EV-EX", "coverage_id": "COV-EX", "question_type": "M",
            "observed_at": "2026-12-04T12:00:00Z",
            "result": {"status": "available", "finding": "active"}}, "EV-EX"),
    ],
    "import.response": [
        {"schema_version": 1, "outcome": "applied",
         "import_id": "00000000-0000-4000-8000-0000000000c1",
         "detail": {"dispatch": "appointment_put", "gateway": "applied",
                    "coverage_sent": True, "released": []}},
        {"schema_version": 1, "outcome": "evidence_pending",
         "import_id": "00000000-0000-4000-8000-0000000000c2"},
    ],
    "import.refusal": [
        {"schema_version": 1, "outcome": "UNDECLARED_FIELD",
         "detail": {"path": UNDECLARED_FIELD_PATH, "count": 1}},
        {"schema_version": 1, "outcome": "MALFORMED", "detail": {"path": "/fields/payer_id"}},
        {"schema_version": 1, "outcome": "DECLARATION_VERSION", "detail": {"installed": 1}},
        {"schema_version": 1, "outcome": "DEPENDENCY_MISSING",
         "detail": {"dependency": "appointment"}},
        {"schema_version": 1, "outcome": "COVERAGE_UNKNOWN",
         "detail": {"reason": "coverage_replaced"}},
    ],
    "inquiry.request": [{"context_revision": 2, "operation_ref": "SIM.membership.v1",
                         "inputs": {"coverage": {"coverage_id": "cov:SYN-ANTHEM", "version": 1},
                                    "member": "5" * 64},
                         "questions": [{"question_key": "1" * 64, "type": "M",
                                        "scope": {"coverage_id": "cov:SYN-ANTHEM",
                                                  "coverage_version": 1}}]}],
    "inquiry.response": [{"status": "answered",
                          "answers": [{"question_key": "1" * 64, "finding": "active",
                                       "value": {"kind": "active"}}]}],
    "inquiry.refusal": [{"schema_version": 1, "outcome": "not_found"}],
    "record_evidence.prepare": [{"schema_version": 1, "outcome": "ok",
                                 "action": "record_evidence",
                                 "packet": dict(_PACKET_EXAMPLE),
                                 "token": dict(_TOKEN_EXAMPLE)}],
    "record_evidence.request": [
        _staff_cmd("record_evidence", {"kind": "answer", "finding": "participating",
                                       "channel": "payer_phone",
                                       "observed_at": _INSTANT_EXAMPLE}),
        _staff_cmd("record_evidence", {"kind": "contact", "channel": "payer_phone",
                                       "claim_level": "sent", "awaiting_reply": True,
                                       "waiting_reason": "payer",
                                       "review_at": "2026-12-06T12:00:00.000000Z"}),
        _staff_cmd("record_evidence", {"kind": "clarification_answer", "dim": "category",
                                       "value": "consult", "channel": "emr_record",
                                       "observed_at": _INSTANT_EXAMPLE}),
        _staff_cmd("record_evidence", {"kind": "clarification_answer",
                                       "dim": "procedure_code", "value": "99213",
                                       "channel": "patient_provided", "clinic_confirmed": True,
                                       "observed_at": _INSTANT_EXAMPLE, "reference": None}),
    ],
    "record_evidence.response": [_staff_resp("record_evidence", "open"),
                                 _staff_resp("record_evidence", "waiting")],
    "record_evidence.refusal": [
        {"schema_version": 1, "outcome": "MALFORMED", "fields": ["limitations"]},
        {"schema_version": 1, "outcome": "CONFLICT", "conflict_fields": ["evidence_high_water"],
         "packet": dict(_PACKET_EXAMPLE), "token": dict(_TOKEN_EXAMPLE),
         "submitted_structured": {"action": "record_evidence", "kind": "answer",
                                  "finding": "participating", "channel": "payer_phone",
                                  "observed_at": _INSTANT_EXAMPLE}}],
    "disposition.request": [_staff_cmd("disposition", {
        "type": "proceed_clinic_risk", "reason": "synthetic reason",
        "remaining": {"1" * 64: "accepted_unresolved",
                      "2" * 64: "cease_to_apply:service_cancelled"}})],
    "disposition.response": [_staff_resp("disposition", "closed")],
    "disposition.refusal": [{"schema_version": 1, "outcome": "MALFORMED", "fields": ["type"]}],
    "packet.response": [{**_PACKET_EXAMPLE, "outcome": "ok"}],
}

__all__ = ["CONNECTOR", "CONNECTOR_PRINCIPAL", "DECLARATION", "DECLARATION_VERSION", "ENTITIES",
           "EXAMPLES", "OWN_NOTE_MARKER", "SCHEMAS", "Refusal", "declaration_digest",
           "finding_kind", "validate_envelope"]
