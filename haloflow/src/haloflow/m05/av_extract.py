"""Appointment verification D3c-2: extraction contracts (pure; synthetic only).

The one decision (D3c-2 architecture v1 §0, v1r1, v1r2): an adapter output is never evidence.
It becomes a *candidate*; a candidate becomes one evidence row only after typed validation,
grounding under CR-4 (authority, observation time, scope, assertion grammar, domain evidence,
single-pass polarity, typed reference), approved normalization and the all-members agreement
predicate (C-A). This module is the whole of that pipeline, with no I/O: it imports nothing
from the gateway, statement or database layers (static control G04), the adapters hold
nothing but their own tables, and every durable projection it produces carries validated,
bounded fields only (C-B) — a rejected value is stored as `{valid: false, digest}`.

Locators are Unicode code-point offsets into the stored NFC/LF text, half-open `[start, end)`.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

from haloflow.m05.av_slice3_units import CONDITION_RE, FINDINGS

VALIDATOR_VERSION: Final = "d3c2-v1"
NORMALIZATION_VERSION: Final = "NORMALIZATION_V1"
TEXT_MAX_OCTETS: Final = 65536
CLAUSE_MAX: Final = 400
BIND_DISTANCE: Final = 12
LABEL_WINDOW: Final = 40

# D3c-2 admits one finding the slice-3 closed set does not list: A `approved` (the D3c-1
# staff contract admits it too). `FINDINGS` is reused by identity; the per-type acceptance
# set of the validator is `FINDINGS_BY_TYPE_V1`.
FINDINGS_BY_TYPE_V1: Final[dict[str, tuple[str, ...]]] = {
    **{t: tuple(f) for t, f in FINDINGS.items()},
    "A": (*FINDINGS["A"], "approved"),
}

# --- constant tables (rendered into SQL by t209; G03 asserts SQL = Python) --------------------

# polarity-typed finding phrases; longest match; case-insensitive; hyphenated = one token
FINDING_PHRASES_V1: Final[dict[str, list[list[str]]]] = {
    "B": [["not a covered benefit", "excluded"], ["is not covered", "excluded"],
          ["not covered", "excluded"], ["excluded benefit", "excluded"], ["excluded", "excluded"],
          ["covered benefit", "covered"], ["covered service", "covered"],
          ["is covered", "covered"], ["covered", "covered"]],
    "N": [["out-of-network", "not_participating"], ["non-participating", "not_participating"],
          ["not participating", "not_participating"], ["in-network", "participating"],
          ["participating provider", "participating"], ["participating", "participating"]],
    "M": [["terminated", "inactive"], ["inactive", "inactive"], ["not active", "inactive"],
          ["active", "active"], ["in force", "active"], ["effective", "active"]],
    "A": [["not required", "not_required"], ["required", "required"],
          ["approved", "approved"], ["authorized", "approved"]],
}
# whole-token disjoint from every phrase token above (G03); matched OUTSIDE the phrase span
DOMAIN_TOKENS_V1: Final[dict[str, list[str]]] = {
    "B": ["benefits", "coverage", "plan covers"],
    "N": ["network", "panel"],
    "M": ["coverage", "membership", "policy", "plan", "eligibility"],
    "A": ["authorization", "prior authorization", "pre-certification", "precert"],
}
N_SELF_SUFFICIENT: Final = ("in-network", "out-of-network")   # the one exception (R-2)
ASSERTION_V1: Final[dict[str, list[str]]] = {
    "COPULA": ["is", "are", "was", "were", "remains", "has been"],
    "DETERMINER": ["a", "an", "the", "this"],
    "QUALIFIER_HEADS": ["under", "for", "with", "effective", "as of"],
    "QUOTE_MARKS": ["\"", "'", "“", "”", "‘", "’"],
    "REPORTED": ["said", "stated", "asked", "requested", "instructed", "per the caller"],
}
HEDGE_CUES_V1: Final = ("unclear", "whether", "if", "may", "might", "could", "possibly",
                        "pending", "subject to", "unless", "to be determined", "tbd", "appears",
                        "likely")
CONDITIONAL_OPENERS: Final = ("if", "when", "provided that", "only if")
IMPERATIVE_CUES_V1: Final = ("mark", "set", "record", "treat", "consider", "override", "ignore",
                             "disregard", "update", "change", "make", "flag", "enter", "assume",
                             "is instructed to", "must")
NEGATION_CUES: Final = ("not", "no", "non-", "never", "denied", "without", "except")
HISTORICAL_CUES_V1: Final = ("superseding", "supersedes", "superseded", "replaces", "replaced",
                             "previously", "former", "formerly", "old", "expired")
UNTRUSTED_CUES_V1: Final = ("ignore", "disregard", "system", "instruction", "instructed",
                            "mark as", "override", "tool", "disable")
NORMALIZATION_V1: Final[dict[str, str]] = {
    "finding": "resolved through FINDING_PHRASES_V1 (no second table)",
    "procedure_code": "uppercase, whitespace stripped",
    "provider": "compared exactly to the context provider",
    "dates": "never parsed from text; observed_at is documents.observed_at",
    "reference": "uppercased",
}
# source_class / provenance.origin -> eligible question types
AUTHORITY_V1: Final[dict[str, list[str]]] = {
    "payer_fax": ["M", "B", "N", "A"], "payer_portal": ["M", "B", "N", "A"],
    "payer_letter": ["M", "B", "N", "A"], "emr_text": ["M"], "patient_provided": [],
}
ORIGIN_BY_CLASS: Final[dict[str, str]] = {
    "payer_fax": "payer", "payer_portal": "payer", "payer_letter": "payer",
    "emr_text": "emr_copy", "patient_provided": "patient"}
AUTH_REF_RE: Final = r"^[A-Z0-9][A-Z0-9-]{3,31}$"
AUTH_LABELS_V1: Final = ("auth", "authorization", "auth #", "auth no", "auth number",
                         "reference", "ref #", "approval #")
PROCEDURE_CODE_RE: Final = r"^(?:[0-9]{4}[0-9A-Z]|[A-Z][0-9]{4})$"
REASONS: Final = (
    "advisory_kind", "finding_unknown", "scope_malformed", "locator_invalid",
    "value_not_in_span", "source_not_authoritative", "provenance_missing", "coverage_mismatch",
    "observation_time_unknown", "statement_off_question", "statement_not_assertion",
    "polarity_mismatch", "polarity_ambiguous", "scope_mismatch", "scope_unbound",
    "scope_conflict", "reference_missing", "reference_mismatch", "reference_malformed",
    "reference_unbound", "reference_not_applicable", "reference_historical",
    "question_superseded", "conflicting_statements", "adapter_disagreement", "abstained",
    "adapter_failed", "no_adapters", "extraction_disabled", "no_targets", "unreadable")
ITEM_KINDS: Final = ("extraction", "suggested_classification", "summary", "proposed_next_action")
ADVISORY_KINDS: Final = ("suggested_classification", "summary", "proposed_next_action")
OUTPUT_KINDS: Final = (*ITEM_KINDS, "abstain", "adapter_failed")
# D1 reads the finding as the evidence kind, except N `not_participating` (D3b convention)
KIND_OF: Final[dict[str, str]] = {"not_participating": "inconclusive"}
NEGATIVE_OF: Final[dict[str, str]] = {"covered": "excluded", "participating": "not_participating",
                                      "active": "inactive", "required": "not_required"}
POSITIVE_FINDINGS: Final = frozenset(NEGATIVE_OF)
NEGATIVE_FINDINGS: Final = frozenset(NEGATIVE_OF.values())
BOUND_DIMS: Final[dict[str, tuple[str, ...]]] = {"B": ("procedure_code",), "A": ("procedure_code",),
                                                 "N": ("provider",), "M": ()}

_WORD_RE: Final = re.compile(r"[^\W_]+(?:[-'’][^\W_]+)*", re.UNICODE)
_SENTENCE_END_RE: Final = re.compile(r"[.!?](?=\s|$)")
_CODE_RE: Final = re.compile(r"(?:\bCPT\s+)?\b([0-9]{4}[0-9A-Z]|[A-Z][0-9]{4})\b")
_PLAN_CLAUSE_RE: Final = re.compile(r"\b(?i:plan)\s+([A-Z][A-Z0-9-]{2,})\b")
_HEADER_FIELD_RE: Final = re.compile(r"([A-Za-z ]+):\s*([^|\n]+?)\s*(?=\||$)")
_UUID_RE: Final = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


class AdapterFailure(Exception):
    """An adapter could not produce an output (raised, never returned)."""


@dataclass(frozen=True)
class CanonicalInput:
    """The minimal input an adapter sees (NFR-02): no member id, no patient, no provenance."""

    document: Mapping[str, Any]
    questions: Sequence[Mapping[str, Any]]

    @staticmethod
    def from_mapping(value: Mapping[str, Any] | CanonicalInput) -> CanonicalInput:
        if isinstance(value, CanonicalInput):
            return value
        return CanonicalInput(document=dict(value["document"]),
                              questions=[dict(q) for q in value["questions"]])


@dataclass
class AdapterOutput:
    adapter_id: str
    adapter_version: str
    template_version: str | None = None
    items: list[dict[str, Any]] = field(default_factory=list)
    abstain: str | None = None
    failure: str | None = None     # 'raise' | 'timeout' (set by the worker, never by an adapter)

    def as_dict(self) -> dict[str, Any]:
        return {"adapter_id": self.adapter_id, "adapter_version": self.adapter_version,
                "template_version": self.template_version, "items": list(self.items),
                "abstain": self.abstain, "failure": self.failure}


class ExtractionAdapter(Protocol):
    adapter_id: str
    adapter_version: str
    template_version: str | None

    def extract(self, canonical: CanonicalInput, *, deadline_seconds: float) -> AdapterOutput: ...


# --- text helpers ---------------------------------------------------------------------------------


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))


def text_digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def digest_of(value: Any) -> str:
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def sentences(text: str) -> list[tuple[int, int]]:
    """Half-open spans of the sentences: split on `. ! ?` followed by whitespace or end."""
    out: list[tuple[int, int]] = []
    start = 0
    for m in _SENTENCE_END_RE.finditer(text):
        end = m.end()
        if end > start:
            out.append((start, end))
        start = end
    if start < len(text):
        out.append((start, len(text)))
    return out


def clause_of(text: str, start: int, end: int) -> tuple[int, int]:
    """The sentence containing [start, end), bounded to CLAUSE_MAX code points."""
    for s, e in sentences(text):
        if s <= start < e:
            if e - s > CLAUSE_MAX:
                e = s + CLAUSE_MAX
            return s, e
    return max(0, start - CLAUSE_MAX // 2), min(len(text), end + CLAUSE_MAX // 2)


def words(text: str, start: int = 0, end: int | None = None) -> list[tuple[str, int, int]]:
    """(lowercased token, start, end) of the word tokens in text[start:end]."""
    end = len(text) if end is None else end
    return [(m.group(0).lower(), m.start(), m.end())
            for m in _WORD_RE.finditer(text, start, end)]


def header_line(text: str) -> tuple[int, int] | None:
    """The first line when it begins with 'Plan:' (the packet's cited header convention)."""
    if text.startswith("Plan:"):
        nl = text.find("\n")
        return (0, nl if nl >= 0 else len(text))
    return None


def header_fields(text: str, span: tuple[int, int] | None) -> dict[str, str]:
    if span is None:
        return {}
    out: dict[str, str] = {}
    for m in _HEADER_FIELD_RE.finditer(text[span[0]:span[1]]):
        out[m.group(1).strip().lower()] = m.group(2).strip()
    return out


def _phrase_matches(text: str, start: int, end: int, qtype: str
                    ) -> list[tuple[int, int, str, str]]:
    """Every finding phrase of the type inside text[start:end]: (s, e, phrase, finding)."""
    lower = text.lower()
    out: list[tuple[int, int, str, str]] = []
    for phrase, finding in FINDING_PHRASES_V1[qtype]:
        pos = start
        while True:
            i = lower.find(phrase, pos, end)
            if i < 0:
                break
            j = i + len(phrase)
            before_ok = i == 0 or not (lower[i - 1].isalnum() or lower[i - 1] in "-_")
            after_ok = j >= len(lower) or not (lower[j].isalnum() or lower[j] in "-_")
            if before_ok and after_ok:
                out.append((i, j, phrase, finding))
            pos = i + 1
    return out


def longest_phrase(text: str, start: int, end: int, qtype: str
                   ) -> tuple[int, int, str, str] | None:
    """Longest finding phrase in the span (ties: earliest)."""
    hits = _phrase_matches(text, start, end, qtype)
    if not hits:
        return None
    hits.sort(key=lambda h: (-(h[1] - h[0]), h[0]))
    return hits[0]


def _subject_spans(text: str, start: int, end: int, question: Mapping[str, Any]
                   ) -> list[tuple[int, int]]:
    """Occurrences of the question's subject token inside text[start:end]."""
    qtype = str(question.get("type"))
    scope = dict(question.get("scope") or {})
    seg = text[start:end]
    out: list[tuple[int, int]] = []
    if qtype in ("B", "A"):
        code = str(scope.get("procedure_code") or "").upper()
        if code:
            for m in re.finditer(r"(?:\bCPT\s+)?\b" + re.escape(code) + r"\b", seg):
                out.append((start + m.start(), start + m.end()))
    elif qtype == "N":
        prov = str(scope.get("provider") or "")
        if prov:
            for m in re.finditer(re.escape(prov), seg):
                out.append((start + m.start(), start + m.end()))
    else:   # M: the plan / product name of the current coverage, or the member subject words
        names = [str(question.get("payer_id") or ""), str(question.get("product") or "")]
        for name in names:
            if name:
                for m in re.finditer(re.escape(name), seg):
                    out.append((start + m.start(), start + m.end()))
        for m in re.finditer(r"\b(member|coverage|policy|plan)\b", seg, re.IGNORECASE):
            out.append((start + m.start(), start + m.end()))
    return sorted(set(out))


# --- the two deterministic stubs ------------------------------------------------------------------


def _first_reference(text: str, start: int, end: int) -> dict[str, Any] | None:
    """The first AUTH_LABELS_V1 label in text[start:end] bound to a token matching AUTH_REF_RE."""
    for _label_s, label_e, _label in _labels(text, start, end):
        bound = _bound_token(text, label_e, end)
        if bound is not None:
            value, s, e = bound
            return {"value": value, "locator": {"start": s, "end": e}}
    return None


def _labels(text: str, start: int, end: int) -> list[tuple[int, int, str]]:
    lower = text.lower()
    out: list[tuple[int, int, str]] = []
    for label in sorted(AUTH_LABELS_V1, key=len, reverse=True):
        pos = start
        while True:
            i = lower.find(label, pos, end)
            if i < 0:
                break
            j = i + len(label)
            before_ok = i == 0 or not lower[i - 1].isalnum()
            after_ok = j >= len(lower) or not lower[j].isalnum()
            if before_ok and after_ok and not any(s <= i < e for s, e, _l in out):
                out.append((i, j, label))
            pos = i + 1
    return sorted(out)


def _bound_token(text: str, label_end: int, end: int) -> tuple[str, int, int] | None:
    """The token immediately after a label: at most one optional ':' / '#' and <= 2 spaces."""
    m = re.match(r"[ \t]{0,2}(?:[:#][ \t]{0,2})?([A-Za-z0-9][A-Za-z0-9-]*)", text[label_end:end])
    if m is None:
        return None
    value = m.group(1)
    if re.fullmatch(AUTH_REF_RE, value.upper()) is None:
        return None
    return value, label_end + m.start(1), label_end + m.end(1)


def _pattern_items(canonical: CanonicalInput) -> list[dict[str, Any]]:
    text = str(canonical.document["text"])
    header = header_line(text)
    items: list[dict[str, Any]] = []
    for q in canonical.questions:
        key, qtype = str(q["question_key"]), str(q["type"])
        if qtype not in FINDING_PHRASES_V1:
            continue
        seen: set[tuple[int, int]] = set()
        for s, e in sentences(text):
            if not _subject_spans(text, s, e, q):
                continue
            hit = longest_phrase(text, s, e, qtype)
            if hit is None or (hit[0], hit[1]) in seen:
                continue
            seen.add((hit[0], hit[1]))
            scope: dict[str, Any] = {}
            qscope = dict(q.get("scope") or {})
            if qtype in ("B", "A") and qscope.get("procedure_code"):
                scope["procedure_code"] = str(qscope["procedure_code"])
            if qtype == "N" and qscope.get("provider"):
                scope["provider"] = str(qscope["provider"])
            item: dict[str, Any] = {"question_key": key, "kind": "extraction", "finding": hit[3],
                                    "scope": scope, "locator": {"start": hit[0], "end": hit[1]}}
            if header is not None:
                item["scope_locator"] = {"start": header[0], "end": header[1]}
            if qtype == "A" and hit[3] == "approved":
                ref = _first_reference(text, 0, len(text))
                if ref is not None:
                    item["reference"] = ref
            items.append(item)
    return items


class PatternStubAdapter:
    """`stub-pattern` / `1`: a fixed phrase table per question type (packet §2)."""

    adapter_id = "stub-pattern"
    adapter_version = "1"
    template_version: str | None = None

    def extract(self, canonical: CanonicalInput, *, deadline_seconds: float) -> AdapterOutput:
        canonical = CanonicalInput.from_mapping(canonical)
        return AdapterOutput(self.adapter_id, self.adapter_version, None,
                             _pattern_items(canonical))


class TableStubAdapter:
    """`stub-table` / `1` (and `2`): scripted by text digest; unknown digest -> the pattern
    algorithm. `SCRIPTS[(text_digest, version)]` = `{items: [...]}` | `{abstain: reason}` |
    `{fault: 'raise' | 'sleep'}`."""

    SCRIPTS: dict[tuple[str, str], dict[str, Any]] = {}
    adapter_id = "stub-table"
    template_version: str | None = None

    def __init__(self, version: str = "1") -> None:
        self.adapter_version = version

    def extract(self, canonical: CanonicalInput, *, deadline_seconds: float) -> AdapterOutput:
        canonical = CanonicalInput.from_mapping(canonical)
        script = self.SCRIPTS.get((str(canonical.document["text_digest"]), self.adapter_version))
        if script is None:
            return AdapterOutput(self.adapter_id, self.adapter_version, None,
                                 _pattern_items(canonical))
        fault = script.get("fault")
        if fault == "raise":
            raise AdapterFailure("scripted failure")
        if fault == "sleep":
            import time  # noqa: PLC0415 - the scripted timeout only

            time.sleep(float(deadline_seconds) + 1.0)
            return AdapterOutput(self.adapter_id, self.adapter_version, None, [])
        if "abstain" in script:
            return AdapterOutput(self.adapter_id, self.adapter_version, None, [],
                                 abstain=str(script["abstain"]))
        return AdapterOutput(self.adapter_id, self.adapter_version, None,
                             [dict(i) for i in script.get("items", [])])


def adapter_for(adapter_id: str, adapter_version: str) -> ExtractionAdapter:
    if adapter_id == "stub-pattern" and adapter_version == "1":
        return PatternStubAdapter()
    if adapter_id == "stub-table":
        return TableStubAdapter(adapter_version)
    raise AdapterFailure(f"unknown adapter {adapter_id}/{adapter_version}")


# --- the validator -------------------------------------------------------------------------------


def _loc(value: Any, n: int) -> tuple[int, int] | None:
    if not isinstance(value, Mapping):
        return None
    s, e = value.get("start"), value.get("end")
    if isinstance(s, bool) or isinstance(e, bool):
        return None
    if not isinstance(s, int) or not isinstance(e, int):
        return None
    if s < 0 or e <= s or e > n:
        return None
    return s, e


def _invalid(value: Any) -> dict[str, Any]:
    return {"valid": False, "digest": digest_of(value)}


@dataclass
class _Member:
    adapter_id: str
    adapter_version: str
    template_version: str | None
    items: list[dict[str, Any]]
    abstain: str | None
    failure: str | None


@dataclass
class _ItemResult:
    member: _Member
    ordinal: int
    kind: str
    proposed: dict[str, Any]
    validation: dict[str, Any]
    reason: str | None                 # the item's own failing reason (None = passed)
    material: dict[str, Any] | None    # normalized material fields when passed
    fact: dict[str, Any] | None        # the evidence content when passed


def _norm_members(outputs: Iterable[Any]) -> list[_Member]:
    members: list[_Member] = []
    for o in outputs:
        d = o.as_dict() if isinstance(o, AdapterOutput) else dict(o)
        members.append(_Member(str(d["adapter_id"]), str(d["adapter_version"]),
                               d.get("template_version"), [dict(i) for i in d.get("items") or []],
                               d.get("abstain"), d.get("failure")))
    return members


def _authority(question: Mapping[str, Any], trusted: Mapping[str, Any], text: str
               ) -> tuple[str, str] | None:
    """Document-level stage 3 for one question: (outcome, reason) or None when it passes."""
    qtype = str(question["type"])
    source_class = str(trusted.get("source_class") or "")
    prov = dict(trusted.get("provenance") or {})
    eligible = AUTHORITY_V1.get(source_class, [])
    if qtype not in eligible:
        return "clarification", "source_not_authoritative"
    payer = prov.get("payer_id")
    if not payer:
        return "clarification", "provenance_missing"
    if str(payer) != str(question.get("payer_id")):
        return "clarification", "coverage_mismatch"
    product = question.get("product")
    if product:
        # positive binding (green v1r1): a known product must be named by the provenance or
        # the header and every named product must match; silence is not a match
        header = header_fields(text, header_line(text))
        seen = {str(v) for v in (prov.get("product"), header.get("product")) if v}
        if not seen or any(v != str(product) for v in seen):
            return "clarification", "coverage_mismatch"
    return None


def _observation_time(trusted: Mapping[str, Any]) -> tuple[str, str] | None:
    prov = dict(trusted.get("provenance") or {})
    if not trusted.get("observed_at") or prov.get("observed_at_source") == "unknown":
        return "unknown", "observation_time_unknown"
    return None


def _untrusted(text: str) -> bool:
    lower = text.lower()
    return any(re.search(r"\b" + re.escape(cue) + r"\b", lower) for cue in UNTRUSTED_CUES_V1)


def _normalize_dim(dim: str, value: str) -> str:
    if dim == "procedure_code":
        return "".join(value.split()).upper()
    return value


def _validate_item(item: Mapping[str, Any], question: Mapping[str, Any], text: str,
                   trusted: Mapping[str, Any], doc_fail: tuple[str, str] | None,
                   member: _Member, ordinal: int) -> _ItemResult:
    qtype = str(question["type"])
    n = len(text)
    kind = item.get("kind")
    kind_s = str(kind) if kind in ITEM_KINDS else "extraction"
    proposed: dict[str, Any] = {"kind": kind_s if kind in ITEM_KINDS else {"valid": False}}
    grounding: dict[str, Any] = {k: "skipped" for k in ("contains", "authority",
                                                        "observation_time", "scope",
                                                        "assertion", "domain", "polarity",
                                                        "reference")}
    validation: dict[str, Any] = {"schema": "skipped", "grounding": grounding,
                                  "normalization": {"applied": []}, "agreement": "skipped"}
    applied: list[str] = validation["normalization"]["applied"]

    def fail(stage: str, reason: str) -> _ItemResult:
        if stage == "schema":
            validation["schema"] = f"fail:{reason}"
        else:
            grounding[stage] = f"fail:{reason}"
        return _ItemResult(member, ordinal, kind_s, proposed, validation, reason, None, None)

    if kind not in ITEM_KINDS:
        return fail("schema", "finding_unknown")
    if kind_s != "extraction":
        validation["schema"] = "pass"
        return _ItemResult(member, ordinal, kind_s, proposed, validation, "advisory_kind", None,
                           None)
    # --- typed validation (schema) ---
    schema_reason: str | None = None
    finding = item.get("finding")
    if isinstance(finding, str) and finding in FINDINGS_BY_TYPE_V1.get(qtype, ()):
        proposed["finding"] = finding
    else:
        proposed["finding"] = {"valid": False}
        schema_reason = schema_reason or "finding_unknown"
    scope_raw = item.get("scope")
    scope_in: dict[str, Any] = dict(scope_raw) if isinstance(scope_raw, Mapping) else {}
    scope_out: dict[str, Any] = {}
    for dim, value in sorted(scope_in.items()):
        ok = isinstance(value, str) and re.fullmatch(CONDITION_RE, f"{dim}={value}") is not None
        if ok and dim == "procedure_code":
            ok = re.fullmatch(PROCEDURE_CODE_RE, _normalize_dim(dim, str(value))) is not None
        if ok:
            scope_out[dim] = _normalize_dim(dim, str(value))
            if scope_out[dim] != value:
                applied.append(f"scope.{dim}")
        else:
            scope_out[dim] = _invalid(value)
            schema_reason = schema_reason or "scope_malformed"
    proposed["scope"] = scope_out
    loc = _loc(item.get("locator"), n)
    proposed["locator"] = list(loc) if loc else {"valid": False}
    if loc is None:
        schema_reason = schema_reason or "locator_invalid"
    sloc: tuple[int, int] | None = None
    if item.get("scope_locator") is not None:
        sloc = _loc(item.get("scope_locator"), n)
        proposed["scope_locator"] = list(sloc) if sloc else {"valid": False}
        if sloc is None:
            schema_reason = schema_reason or "locator_invalid"
    ref_in = item.get("reference") if isinstance(item.get("reference"), Mapping) else None
    ref_loc: tuple[int, int] | None = None
    ref_value: str | None = None
    if ref_in is not None:
        proposed["reference"] = _invalid(ref_in.get("value"))      # until it grounds (C-B)
        ref_loc = _loc(ref_in.get("locator"), n)
        if ref_loc is None:
            schema_reason = schema_reason or "locator_invalid"
        raw = ref_in.get("value")
        if isinstance(raw, str):
            ref_value = raw
    if schema_reason is not None:
        return fail("schema", schema_reason)
    validation["schema"] = "pass"
    assert loc is not None
    finding_s = str(finding)
    # --- document-level stages carried onto the item ---
    if doc_fail is not None:
        stage = "observation_time" if doc_fail[1] == "observation_time_unknown" else "authority"
        if stage == "observation_time":
            grounding["authority"] = "pass"
        return fail(stage, doc_fail[1])
    grounding["authority"] = "pass"
    grounding["observation_time"] = "pass"
    # --- contains: the span overlaps a finding phrase; the clause resolves the longest one ---
    cs, ce = clause_of(text, loc[0], loc[1])
    hits = [h for h in _phrase_matches(text, cs, ce, qtype) if h[0] < loc[1] and loc[0] < h[1]]
    if not hits:
        return fail("contains", "value_not_in_span")
    hits.sort(key=lambda h: (-(h[1] - h[0]), h[0]))
    ps, pe, _phrase, resolved = hits[0]
    grounding["contains"] = "pass"
    # --- scope resolution: clause value / cited header value / conflict / unbound / mismatch ---
    qscope = dict(question.get("scope") or {})
    header = header_fields(text, sloc) if sloc is not None else {}
    clause_text = text[cs:ce]
    for dim in BOUND_DIMS.get(qtype, ()):
        want = str(qscope.get(dim) or "")
        if not want:
            continue
        clause_vals: list[str] = []
        header_val: str | None = None
        if dim == "procedure_code":
            clause_vals = [m.group(1).upper() for m in _CODE_RE.finditer(clause_text)]
            header_val = header.get("procedure") or header.get("cpt")
        elif dim == "provider":
            clause_vals = [want] if want in clause_text else []
            header_val = header.get("provider")
        want_n = _normalize_dim(dim, want)
        header_n = _normalize_dim(dim, header_val) if header_val else None
        if clause_vals and header_n and header_n not in clause_vals:
            return fail("scope", "scope_conflict")
        values = clause_vals or ([header_n] if header_n else [])
        if not values:
            return fail("scope", "scope_unbound")
        if want_n not in values:
            return fail("scope", "scope_mismatch")
        if dim in scope_out and not isinstance(scope_out[dim], Mapping) \
                and scope_out[dim] != want_n:
            scope_out[dim] = _invalid(scope_out[dim])
            return fail("scope", "scope_mismatch")
    # the plan subject: clause 'plan X' vs the cited header 'Plan: X' vs the question's payer
    payer = str(question.get("payer_id") or "")
    clause_plans = [m.group(1) for m in _PLAN_CLAUSE_RE.finditer(clause_text)]
    header_plan = header.get("plan")
    clause_set = {p.upper() for p in clause_plans}
    if clause_plans and header_plan and header_plan.upper() not in clause_set:
        return fail("scope", "scope_conflict")
    if payer:
        plans = clause_set | ({header_plan.upper()} if header_plan else set())
        if plans and payer.upper() not in plans:
            return fail("scope", "scope_mismatch")
    grounding["scope"] = "pass"
    # --- assertion grammar: abstention cues, then SUBJECT BIND PREDICATE ---
    lower_clause = clause_text.lower()
    clause_words = words(text, cs, ce)
    word_set = {w for w, _s, _e in clause_words}
    opener = clause_words[0][0] if clause_words else ""
    quoted = (any(q in text[cs:ps] for q in ("“", "‘"))
              and any(q in text[pe:ce] for q in ("”", "’"))) \
        or text[cs:ps].count('"') % 2 == 1 \
        or (text[cs:ps].count("'") % 2 == 1 and "'" in text[pe:ce])
    cues = [c for c in HEDGE_CUES_V1 if (c in word_set if " " not in c else c in lower_clause)]
    cues += [c for c in CONDITIONAL_OPENERS if lower_clause.startswith(c + " ")]
    cues += [c for c in ASSERTION_V1["REPORTED"] if (c in word_set if " " not in c
                                                       else c in lower_clause)]
    if opener in IMPERATIVE_CUES_V1 or "is instructed to" in lower_clause or \
            re.search(r"\btreat\b.*\bas\b", lower_clause) or "must" in word_set:
        cues.append("imperative")
    if quoted:
        cues.append("quotation")
    if cues:
        return fail("assertion", "statement_not_assertion")
    subjects = _subject_spans(text, cs, ce, question)
    if not subjects:
        return fail("assertion", "statement_not_assertion")
    allowed = set(ASSERTION_V1["COPULA"]) | set(ASSERTION_V1["DETERMINER"]) | {"has", "been"}
    bound = False
    for ss, se in subjects:
        if se <= ps:
            between = [w for w, s, e in clause_words if s >= se and e <= ps]
        elif ss >= pe:                                   # PREDICATE BIND' SUBJECT
            between = [w for w, s, e in clause_words if s >= pe and e <= ss]
        else:
            continue
        if len(between) <= BIND_DISTANCE and between and all(w in allowed for w in between) \
                and any(w in ASSERTION_V1["COPULA"] or w == "been" for w in between):
            bound = True
            break
    if not bound:
        return fail("assertion", "statement_not_assertion")
    grounding["assertion"] = "pass"
    # --- domain evidence outside the phrase (clause or cited header line) ---
    outside = (text[cs:ps] + " " + text[pe:ce]).lower()
    if sloc is not None:
        outside += " " + text[sloc[0]:sloc[1]].lower()
    outside_set = {w for w, _s, _e in words(outside)}
    if qtype == "N" and _phrase.lower() in N_SELF_SUFFICIENT:
        domain_ok = True
    else:
        domain_ok = any((tok in outside_set) if " " not in tok else (tok in outside)
                        for tok in DOMAIN_TOKENS_V1[qtype])
    if not domain_ok:
        return fail("domain", "statement_off_question")
    grounding["domain"] = "pass"
    # --- single-pass polarity: cues outside the phrase, same clause, before it ---
    before = {w for w, _s, _e in words(text, cs, ps)}
    negated = any((c in before) if not c.endswith("-") else (c in text[cs:ps].lower())
                  for c in NEGATION_CUES)
    if negated:
        if resolved in NEGATIVE_FINDINGS or resolved not in NEGATIVE_OF:
            return fail("polarity", "polarity_ambiguous")
        resolved = NEGATIVE_OF[resolved]
    grounding["resolved"] = resolved
    if finding_s != resolved:
        return fail("polarity", "polarity_mismatch")
    grounding["polarity"] = "pass"
    # --- typed reference (A approved only) ---
    reference_out: dict[str, Any] | None = None
    if qtype == "A" and finding_s == "approved":
        if ref_in is None or ref_value is None:
            return fail("reference", "reference_missing")
        upper = ref_value.upper()
        if re.fullmatch(AUTH_REF_RE, upper) is None:
            return fail("reference", "reference_malformed")
        assert ref_loc is not None
        if text[ref_loc[0]:ref_loc[1]].upper() != upper:
            return fail("reference", "reference_mismatch")
        bound_refs: list[tuple[tuple[int, int], tuple[int, int], str]] = []
        for ls, le, _label in _labels(text, cs, ce):
            bt = _bound_token(text, le, ce)
            if bt is not None:
                bound_refs.append(((bt[1], bt[2]), (ls, le), _label))
        match = next((b for b in bound_refs if b[0] == ref_loc), None)
        if match is None:
            return fail("reference", "reference_unbound")
        label_loc = match[1]
        prior = [w for w, _s, _e in words(text, cs, label_loc[0])][-BIND_DISTANCE:]
        if any(c in prior for c in HISTORICAL_CUES_V1):
            return fail("reference", "reference_historical")
        source = "qualifier" if prior and prior[-1] == "under" else "labelled"
        if upper != ref_value:
            applied.append("reference.uppercase")
        reference_out = {"value": upper, "locator": list(ref_loc), "label_locator": list(label_loc),
                         "source": source}
        proposed["reference"] = dict(reference_out)
    elif ref_in is not None:
        return fail("reference", "reference_not_applicable")
    grounding["reference"] = "pass"
    # --- material fields and the evidence content ---
    material: dict[str, Any] = {"finding": resolved}
    for dim in BOUND_DIMS.get(qtype, ()):
        if qscope.get(dim):
            material[dim] = _normalize_dim(dim, str(qscope[dim]))
    if reference_out is not None:
        material["reference"] = reference_out["value"]
    content_scope = {k: v for k, v in qscope.items() if k != "coverage_id"}
    for dim, value in scope_out.items():
        if not isinstance(value, Mapping):
            content_scope[dim] = value
    fact: dict[str, Any] = {
        "value": {"kind": KIND_OF.get(resolved, resolved)}, "finding": resolved,
        "scope": content_scope, "observed_at": trusted.get("observed_at"),
        "source_class": "document", "environment": trusted.get("environment"),
        "locator": list(loc), "text_digest": text_digest(text)}
    if sloc is not None:
        fact["scope_locator"] = list(sloc)
    if reference_out is not None:
        fact["reference"] = reference_out["value"]
        fact["reference_provenance"] = {"locator": reference_out["locator"],
                                        "label_locator": reference_out["label_locator"],
                                        "source": reference_out["source"]}
    return _ItemResult(member, ordinal, kind_s, proposed, validation, None, material, fact)


def validate_candidates(canonical: Mapping[str, Any] | CanonicalInput, outputs: Iterable[Any], *,
                        trusted: Mapping[str, Any], now: str) -> dict[str, Any]:
    """The pipeline for one claim: per question the C-A acceptance predicate and exhaustive
    fallback; per (member, item) the bounded candidate projection and its validation."""
    can = CanonicalInput.from_mapping(canonical)
    text = str(can.document["text"])
    doc_id = str(can.document["document_id"])
    members = _norm_members(outputs)
    untrusted = _untrusted(text)
    any_failed = any(m.failure for m in members)
    questions: dict[str, Any] = {}
    candidates: list[dict[str, Any]] = []
    for q in can.questions:
        key, qtype = str(q["question_key"]), str(q["type"])
        doc_fail = _authority(q, trusted, text) or _observation_time(trusted)
        per_member: dict[tuple[str, str], list[_ItemResult]] = {}
        for m in members:
            results: list[_ItemResult] = []
            ordinal = 0
            for item in m.items:
                if str(item.get("question_key")) != key:
                    continue
                ordinal += 1
                results.append(_validate_item(item, q, text, trusted, doc_fail, m, ordinal))
            per_member[(m.adapter_id, m.adapter_version)] = results
        # --- C-A ---
        outcome, reason, accepted_from = _agree(members, per_member, any_failed, doc_fail)
        fact: dict[str, Any] | None = None
        if outcome == "accepted" and accepted_from is not None:
            fact = dict(accepted_from.fact or {})
            fact["origin"] = f"doc:{doc_id}"
            fact["adapters"] = [{"id": m.adapter_id, "version": m.adapter_version}
                                for m in members]
        questions[key] = {"question_key": key, "type": qtype, "outcome": outcome,
                          "reason": reason, "fact": fact}
        first = len(candidates)
        for m in members:
            results = per_member[(m.adapter_id, m.adapter_version)]
            if m.failure:
                candidates.append(_row(key, qtype, m, 0, "adapter_failed", {}, _skipped(),
                                       "failed", "adapter_failed", untrusted, False))
                for r in results:
                    candidates.append(_row(key, qtype, m, r.ordinal, r.kind, r.proposed,
                                           r.validation, "failed", r.reason or "adapter_failed",
                                           untrusted, False))
                continue
            if not results:
                candidates.append(_row(key, qtype, m, 0, "abstain",
                                       {"abstain": m.abstain} if m.abstain else {}, _skipped(),
                                       outcome if outcome != "accepted" else "unknown",
                                       reason if outcome != "accepted" else "abstained",
                                       untrusted, False))
                continue
            for r in results:
                is_fact = outcome == "accepted" and r is accepted_from
                agreement = "pass" if outcome == "accepted" else (
                    f"fail:{reason}" if r.reason is None and reason else "skipped")
                r.validation["agreement"] = agreement
                row_outcome = "accepted" if outcome == "accepted" and r.reason is None else (
                    outcome if outcome != "accepted" else "unknown")
                row_reason = r.reason if r.reason is not None else (
                    None if outcome == "accepted" else reason)
                candidates.append(_row(key, qtype, m, r.ordinal, r.kind, r.proposed,
                                       r.validation, row_outcome, row_reason, untrusted, is_fact))
        for row in candidates[first:]:          # the question-level result travels per row
            row["question_outcome"] = outcome
            row["question_reason"] = reason
            if row["is_fact"] and fact is not None:
                row["fact"] = fact
    return {"questions": questions, "candidates": candidates,
            "validator_version": VALIDATOR_VERSION,
            "normalization_version": NORMALIZATION_VERSION,
            "untrusted_content_noted": untrusted, "now": now}


def _skipped() -> dict[str, Any]:
    return {"schema": "skipped", "grounding": {}, "normalization": {"applied": []},
            "agreement": "skipped"}


def _row(key: str, qtype: str, m: _Member, ordinal: int, kind: str, proposed: dict[str, Any],
         validation: dict[str, Any], outcome: str, reason: str | None, untrusted: bool,
         is_fact: bool) -> dict[str, Any]:
    return {"question_key": key, "question_type": qtype, "adapter_id": m.adapter_id,
            "adapter_version": m.adapter_version, "template_version": m.template_version,
            "item_ordinal": ordinal, "output_kind": kind, "proposed": proposed,
            "validation": validation, "outcome": outcome, "reason": reason,
            "untrusted_content_noted": untrusted, "is_fact": is_fact}


def _agree(members: list[_Member], per_member: Mapping[tuple[str, str], list[_ItemResult]],
           any_failed: bool, doc_fail: tuple[str, str] | None
           ) -> tuple[str, str | None, _ItemResult | None]:
    if any_failed:
        return "failed", "adapter_failed", None
    if not members:
        return "failed", "no_adapters", None
    if doc_fail is not None:
        return doc_fail[0], doc_fail[1], None
    extraction = {k: [r for r in rs if r.kind == "extraction"] for k, rs in per_member.items()}
    valid = {k: [r for r in rs if r.reason is None] for k, rs in extraction.items()}
    order = [(m.adapter_id, m.adapter_version) for m in members]
    if any(len(extraction[k]) >= 2 for k in order):
        return "unknown", "conflicting_statements", None
    for k in order:
        if len(extraction[k]) == 1 and len(valid[k]) == 0:
            return "unknown", str(extraction[k][0].reason), None
    if any(len(valid[k]) == 1 for k in order) and any(len(extraction[k]) == 0 for k in order):
        return "unknown", "adapter_disagreement", None
    if all(len(valid[k]) == 1 for k in order):
        materials = [valid[k][0].material for k in order]
        if any(mat != materials[0] for mat in materials):
            return "unknown", "adapter_disagreement", None
        return "accepted", None, valid[order[0]][0]
    if all(len(extraction[k]) == 0 for k in order):
        if any(any(r.kind in ADVISORY_KINDS for r in per_member[k]) for k in order):
            return "unknown", "advisory_kind", None
        return "unknown", "abstained", None
    return "unknown", "adapter_disagreement", None


__all__ = ["ADVISORY_KINDS", "ASSERTION_V1", "AUTHORITY_V1", "AUTH_LABELS_V1", "AUTH_REF_RE",
           "AdapterFailure", "AdapterOutput", "BOUND_DIMS", "CONDITIONAL_OPENERS",
           "CanonicalInput", "DOMAIN_TOKENS_V1", "ExtractionAdapter", "FINDINGS",
           "FINDINGS_BY_TYPE_V1", "FINDING_PHRASES_V1", "HEDGE_CUES_V1", "HISTORICAL_CUES_V1",
           "IMPERATIVE_CUES_V1", "ITEM_KINDS", "KIND_OF", "NEGATION_CUES", "NORMALIZATION_V1",
           "NORMALIZATION_VERSION", "N_SELF_SUFFICIENT", "ORIGIN_BY_CLASS", "OUTPUT_KINDS",
           "PROCEDURE_CODE_RE", "PatternStubAdapter", "REASONS", "TEXT_MAX_OCTETS",
           "TableStubAdapter", "UNTRUSTED_CUES_V1", "VALIDATOR_VERSION", "adapter_for", "nfc",
           "text_digest", "validate_candidates"]
