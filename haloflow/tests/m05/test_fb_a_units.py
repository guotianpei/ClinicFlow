"""B11 in-context feedback, checkpoint FB-A: pure rows (no database). RED BY DESIGN.

Governing records (Shared Workspace, `Work Session 2026-12-29/`):
- business design `codex_B11_Feedback_Business_Design_2026-12-31.md` (D1-D7, Rachel confirmed)
- owner decision `claude_owner-decision-b11-review-clock-2026-12-31.md` (Q-B11-1, Q-B11-2)
- contract `claude_b11-feedback-architecture-test-plan-v1r4-2027-01-01.md` (sections 1, 2, 5.0)
Baseline main 0bc16a3. Synthetic only.

Red class: A (absence). Every row imports `haloflow.m05.feedback` in its own body, so at the
baseline it fails there with ModuleNotFoundError at the documented entry point.

PINNED INTERFACE `haloflow.m05.feedback` (contract v1r4):
  CATEGORIES = ("wrong", "difficult", "automate", "missing", "works", "other")
  DIAGNOSTIC = frozenset({"wrong", "difficult", "automate"})
  ENTRY_POINTS = ("header", "contextual")
  SCREENS = ("items_list", "item_view", "fax_list", "fax_view", "el_item_view")
  MAX_COMMENT = 500                       (Unicode code points)
  TOKEN_TTL_S = 43200                     (12 h)
  TOKEN_SKEW_S = 60                       (rendered_at may be at most 60 s in the future)
  class FeedbackRefused(Exception): .code (str) - MALFORMED | SENSITIVE_TEXT | COMMENT_INVALID
                                     | TOKEN_INVALID | SUBJECT_INVALID | STANDING_REFUSED
                                     | KEY_CONFLICT
  class FeedbackCommitUnknown(Exception)
  @dataclass(frozen=True) Submission(category, comment: str | None, entry_point, screen,
                                     submission_key: str, subject_token: str | None)
  parse_submission(body: object) -> Submission
      body must be a dict whose keys are exactly {category, comment, entry_point, screen,
      submission_key} plus subject_token iff entry_point == "contextual"; values: category in
      CATEGORIES; comment str or None; entry_point in ENTRY_POINTS; screen in SCREENS;
      submission_key canonical lowercase UUIDv4 text; subject_token non-empty str. Anything
      else -> FeedbackRefused("MALFORMED"). (No comment-pattern or token checks here.)
  content_digest(s: Submission) -> str
      lowercase hex sha256 of the UTF-8 of json.dumps({"category", "comment", "entry_point",
      "screen", "subject_token"}, sort_keys=True, separators=(",", ":"), ensure_ascii=False).
  check_comment(category: str, comment: str | None) -> None
      COMMENT_INVALID: len(comment) > MAX_COMMENT; category "other" with None/blank/whitespace.
      SENSITIVE_TEXT: any of the illustrative patterns (6+ digit run; US phone; SSN; m/d/y
      date; e-mail; the words MRN, member id, DOB, case-insensitive). Detection is not
      guaranteed (D6); the patterns are pinned here only so the server check is testable.
  @dataclass(frozen=True) Subject(item_id, case_id, case_version: int,
                                  verification_id: str | None, attempt_id: str | None,
                                  note_cutoff_seq: int)
  class TokenSigner(secret: bytes)            (secret: exactly 32 bytes, else ValueError)
      mint(subject, *, tenant_id, staff_id, rendered_at: datetime) -> str
          "<b64url(payload)>.<b64url(hmac_sha256(secret, b64url(payload)))>", unpadded;
          payload = compact JSON with exactly the keys v (=1), tenant_id, staff_id,
          surface (="el_result"), item_id, case_id, case_version, verification_id,
          attempt_id, note_cutoff_seq, rendered_at ("YYYY-MM-DDTHH:MM:SS.ffffffZ").
      verify(token, *, tenant_id, staff_id, now: datetime) -> Subject | None
          FeedbackRefused("TOKEN_INVALID"): malformed, bad MAC (constant-time compare), other
          key set, v != 1, surface != "el_result", tenant_id or staff_id != the caller's,
          rendered_at more than TOKEN_SKEW_S in the future. None: rendered_at older than
          TOKEN_TTL_S (expired: accepted without context, never re-inferred).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

TENANT = "00000000-0000-4000-8000-0000000b1101"
OTHER_TENANT = "00000000-0000-4000-8000-0000000b1102"
STAFF = "00000000-0000-4000-8000-0000000b1201"
OTHER_STAFF = "00000000-0000-4000-8000-0000000b1202"
SECRET = bytes(range(32))
OTHER_SECRET = bytes(range(1, 33))
NOW = datetime(2026, 12, 31, 15, 0, 0, tzinfo=UTC)


def fb() -> Any:
    import haloflow.m05.feedback as module  # red: ModuleNotFoundError at the baseline

    return module


def body(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"category": "works", "comment": None, "entry_point": "header",
                            "screen": "items_list", "submission_key": str(uuid.uuid4())}
    base.update(overrides)
    return base


def subject(**overrides: Any) -> Any:
    values: dict[str, Any] = {
        "item_id": "00000000-0000-4000-8000-0000000b1301",
        "case_id": "00000000-0000-4000-8000-0000000b1302", "case_version": 2,
        "verification_id": "00000000-0000-4000-8000-0000000b1303",
        "attempt_id": "00000000-0000-4000-8000-0000000b1304", "note_cutoff_seq": 3}
    values.update(overrides)
    return fb().Subject(**values)


def refused_code(call: Any) -> str:
    with pytest.raises(Exception) as caught:
        call()
    assert type(caught.value).__name__ == "FeedbackRefused", repr(caught.value)
    return str(caught.value.code)


# --- constants -------------------------------------------------------------------------------


def test_fba_constants_are_the_contract_literals() -> None:
    m = fb()
    assert m.CATEGORIES == ("wrong", "difficult", "automate", "missing", "works", "other")
    diagnostic = frozenset({"wrong", "difficult", "automate"})
    assert diagnostic == m.DIAGNOSTIC
    assert m.ENTRY_POINTS == ("header", "contextual")
    assert m.SCREENS == ("items_list", "item_view", "fax_list", "fax_view", "el_item_view")
    assert (m.MAX_COMMENT, m.TOKEN_TTL_S, m.TOKEN_SKEW_S) == (500, 43200, 60)


# --- FBA-11 / FBA-11b: exact keys and closed values --------------------------------------------


def test_fba11_general_body_parses() -> None:
    raw = body()
    parsed = fb().parse_submission(raw)
    assert (parsed.category, parsed.comment, parsed.entry_point, parsed.screen,
            parsed.submission_key, parsed.subject_token) == (
        "works", None, "header", "items_list", raw["submission_key"], None)


def test_fba11_contextual_body_parses_with_token() -> None:
    parsed = fb().parse_submission(body(entry_point="contextual", screen="el_item_view",
                                        category="wrong", subject_token="t.k"))
    assert (parsed.entry_point, parsed.subject_token) == ("contextual", "t.k")


@pytest.mark.parametrize("extra", ["events", "attempt_id", "staff_id", "tenant_id",
                                   "review_due_at", "app_version", "case_id"])
def test_fba11_prohibited_extra_key_is_malformed(extra: str) -> None:
    assert refused_code(lambda: fb().parse_submission(body(**{extra: "x"}))) == "MALFORMED"


@pytest.mark.parametrize("missing", ["category", "comment", "entry_point", "screen",
                                     "submission_key"])
def test_fba11_missing_key_is_malformed(missing: str) -> None:
    raw = body()
    del raw[missing]
    assert refused_code(lambda: fb().parse_submission(raw)) == "MALFORMED"


@pytest.mark.parametrize(("field", "value"), [
    ("category", "bug"), ("category", "Works"), ("entry_point", "footer"),
    ("screen", "free text about Jane Doe"), ("screen", "el_item_view "),
    # green correction (CI 53203809271, xdist): a fixed uppercase v4 literal, so every
    # worker collects the same node id (was str(uuid.uuid4()).upper(), random per process)
    ("submission_key", "not-a-uuid"), ("submission_key", "2FE77F68-C24F-4701-B9F4-805B37CCCBC1"),
    ("submission_key", "00000000-0000-1000-8000-000000000001"),  # not version 4
    ("comment", 12), ("category", None)])
def test_fba11b_closed_values(field: str, value: Any) -> None:
    assert refused_code(lambda: fb().parse_submission(body(**{field: value}))) == "MALFORMED"


def test_fba11b_header_with_subject_token_is_malformed() -> None:
    assert refused_code(lambda: fb().parse_submission(body(subject_token="t.k"))) == "MALFORMED"


def test_fba11b_contextual_without_token_is_malformed() -> None:
    raw = body(entry_point="contextual")
    assert refused_code(lambda: fb().parse_submission(raw)) == "MALFORMED"


@pytest.mark.parametrize("bad", [None, [], "x", 3, {"category": "works"}])
def test_fba11_non_dict_or_partial_body_is_malformed(bad: Any) -> None:
    assert refused_code(lambda: fb().parse_submission(bad)) == "MALFORMED"


def test_fba11_parse_does_not_apply_comment_patterns() -> None:
    # step 3 of the order (contract 5.0) carries no comment-pattern check
    parsed = fb().parse_submission(body(comment="member id 123456789"))
    assert parsed.comment == "member id 123456789"


# --- digest (contract 5.0 step 4) ----------------------------------------------------------


def _expected_digest(category: str, comment: str | None, entry: str, screen: str,
                     token: str | None) -> str:
    text = json.dumps({"category": category, "comment": comment, "entry_point": entry,
                       "screen": screen, "subject_token": token},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_fba12_digest_is_the_pinned_canonical_form() -> None:
    m = fb()
    s = m.parse_submission(body(category="wrong", comment="Résultat faux", entry_point="contextual",
                                screen="el_item_view", subject_token="a.b"))
    assert m.content_digest(s) == _expected_digest("wrong", "Résultat faux", "contextual",
                                                   "el_item_view", "a.b")


@pytest.mark.parametrize("change", [{"category": "other", "comment": "x"},
                                    {"comment": "different"}, {"screen": "item_view"}])
def test_fba12_digest_covers_every_content_field(change: dict[str, Any]) -> None:
    m = fb()
    key = str(uuid.uuid4())
    a = m.parse_submission(body(submission_key=key, comment="same"))
    b = m.parse_submission(body(submission_key=key, **{"comment": "same", **change}))
    assert m.content_digest(a) != m.content_digest(b)


def test_fba12_digest_covers_the_raw_token_and_not_the_key() -> None:
    m = fb()
    a = m.parse_submission(body(entry_point="contextual", subject_token="a.b"))
    b = m.parse_submission(body(entry_point="contextual", subject_token="a.c"))
    c = m.parse_submission(body(entry_point="contextual", subject_token="a.b"))
    assert m.content_digest(a) != m.content_digest(b)
    assert m.content_digest(a) == m.content_digest(c)  # different keys, same content


# --- FBA-10: comment checks -------------------------------------------------------------------

SENTINELS = {
    "digit_run": "Patient 123456789 wrong",
    "member_id": "member id ABC12 looks off",
    "mrn": "see MRN on the chart",
    "dob_word": "DOB was wrong",
    "phone": "call (540) 555-0101 back",
    "phone_plain": "number 540-555-0101",
    "ssn": "ssn 123-45-6789",
    "date": "born 3/14/1961",
    "email": "write jane.doe@example.com",
}


@pytest.mark.parametrize("name", sorted(SENTINELS))
def test_fba10_sensitive_sentinel_is_refused(name: str) -> None:
    assert refused_code(lambda: fb().check_comment("wrong", SENTINELS[name])) == "SENSITIVE_TEXT"


def test_fba10_safe_500_character_comment_is_accepted() -> None:
    text = ("Eligibility answer looked fine but took two tries; saved 10 minutes. " * 8)[:500]
    assert len(text) == 500
    assert fb().check_comment("works", text) is None


def test_fba10_501_characters_is_refused() -> None:
    assert refused_code(lambda: fb().check_comment("works", "a" * 501)) == "COMMENT_INVALID"


def test_fba10_500_code_points_not_bytes() -> None:
    assert fb().check_comment("works", "é" * 500) is None


@pytest.mark.parametrize("comment", [None, "", "   ", "\n\t "])
def test_fba10_other_needs_nonblank_text(comment: str | None) -> None:
    assert refused_code(lambda: fb().check_comment("other", comment)) == "COMMENT_INVALID"


@pytest.mark.parametrize("category", ["wrong", "difficult", "automate", "missing", "works"])
def test_fba10_comment_optional_except_other(category: str) -> None:
    assert fb().check_comment(category, None) is None
    assert fb().check_comment(category, "") is None


# --- FBA-07 / FBA-08: subject token -----------------------------------------------------------


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _forge(payload: dict[str, Any], secret: bytes = SECRET) -> str:
    head = _b64(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    mac = hmac.new(secret, head.encode("ascii"), hashlib.sha256).digest()
    return f"{head}.{_b64(mac)}"


def _payload(**overrides: Any) -> dict[str, Any]:
    p: dict[str, Any] = {
        "v": 1, "tenant_id": TENANT, "staff_id": STAFF, "surface": "el_result",
        "item_id": "00000000-0000-4000-8000-0000000b1301",
        "case_id": "00000000-0000-4000-8000-0000000b1302", "case_version": 2,
        "verification_id": "00000000-0000-4000-8000-0000000b1303",
        "attempt_id": "00000000-0000-4000-8000-0000000b1304", "note_cutoff_seq": 3,
        "rendered_at": "2026-12-31T14:00:00.000000Z"}
    p.update(overrides)
    return p


def test_fba07_secret_must_be_32_bytes() -> None:
    with pytest.raises(ValueError):
        fb().TokenSigner(b"short")


def test_fba07_mint_verify_round_trip() -> None:
    m = fb()
    signer = m.TokenSigner(SECRET)
    token = signer.mint(subject(), tenant_id=TENANT, staff_id=STAFF,
                        rendered_at=NOW - timedelta(minutes=5))
    assert signer.verify(token, tenant_id=TENANT, staff_id=STAFF, now=NOW) == subject()


def test_fba07_minted_token_is_the_pinned_format() -> None:
    m = fb()
    token = m.TokenSigner(SECRET).mint(subject(), tenant_id=TENANT, staff_id=STAFF,
                                       rendered_at=datetime(2026, 12, 31, 14, 0, tzinfo=UTC))
    assert token == _forge(_payload())


def test_fba07_null_identities_round_trip() -> None:
    m = fb()
    signer = m.TokenSigner(SECRET)
    s = subject(verification_id=None, attempt_id=None)
    token = signer.mint(s, tenant_id=TENANT, staff_id=STAFF, rendered_at=NOW)
    assert signer.verify(token, tenant_id=TENANT, staff_id=STAFF, now=NOW) == s


@pytest.mark.parametrize("case", ["other_secret", "tampered_payload", "tampered_mac",
                                  "other_tenant", "other_staff", "v2", "other_surface",
                                  "extra_key", "missing_key", "garbage", "future"])
def test_fba07_token_invalid(case: str) -> None:
    m = fb()
    signer = m.TokenSigner(SECRET)
    good = _forge(_payload())
    tokens = {
        "other_secret": _forge(_payload(), OTHER_SECRET),
        "tampered_payload": _forge(_payload(case_id="00000000-0000-4000-8000-0000000b13ff"),
                                   OTHER_SECRET).split(".")[0] + "." + good.split(".")[1],
        "tampered_mac": good[:-2] + ("AA" if good[-2:] != "AA" else "BB"),
        "other_tenant": _forge(_payload(tenant_id=OTHER_TENANT)),
        "other_staff": _forge(_payload(staff_id=OTHER_STAFF)),
        "v2": _forge(_payload(v=2)),
        "other_surface": _forge(_payload(surface="fax_result")),
        "extra_key": _forge({**_payload(), "patient": "x"}),
        "missing_key": _forge({k: v for k, v in _payload().items() if k != "attempt_id"}),
        "garbage": "not-a-token",
        "future": _forge(_payload(rendered_at="2026-12-31T15:01:01.000000Z")),
    }
    assert refused_code(lambda: signer.verify(tokens[case], tenant_id=TENANT, staff_id=STAFF,
                                              now=NOW)) == "TOKEN_INVALID"


def test_fba07_caller_mismatch_is_invalid_even_with_valid_mac() -> None:
    m = fb()
    signer = m.TokenSigner(SECRET)
    token = signer.mint(subject(), tenant_id=TENANT, staff_id=STAFF, rendered_at=NOW)
    assert refused_code(lambda: signer.verify(token, tenant_id=TENANT, staff_id=OTHER_STAFF,
                                              now=NOW)) == "TOKEN_INVALID"
    assert refused_code(lambda: signer.verify(token, tenant_id=OTHER_TENANT, staff_id=STAFF,
                                              now=NOW)) == "TOKEN_INVALID"


def test_fba08_expired_token_verifies_to_none() -> None:
    m = fb()
    signer = m.TokenSigner(SECRET)
    token = signer.mint(subject(), tenant_id=TENANT, staff_id=STAFF,
                        rendered_at=NOW - timedelta(seconds=43201))
    assert signer.verify(token, tenant_id=TENANT, staff_id=STAFF, now=NOW) is None


def test_fba08_token_at_exactly_ttl_is_still_valid() -> None:
    m = fb()
    signer = m.TokenSigner(SECRET)
    token = signer.mint(subject(), tenant_id=TENANT, staff_id=STAFF,
                        rendered_at=NOW - timedelta(seconds=43200))
    assert signer.verify(token, tenant_id=TENANT, staff_id=STAFF, now=NOW) == subject()


def test_fba12_restart_secret_cannot_verify_old_token() -> None:
    # contract 5.0 trace 2: a NEW submission with a pre-restart token is TOKEN_INVALID
    m = fb()
    token = m.TokenSigner(SECRET).mint(subject(), tenant_id=TENANT, staff_id=STAFF,
                                       rendered_at=NOW)
    assert refused_code(lambda: m.TokenSigner(OTHER_SECRET).verify(
        token, tenant_id=TENANT, staff_id=STAFF, now=NOW)) == "TOKEN_INVALID"



# === v1r3 additions (Codex REVISE 263186c3, FBA-R4): the PUBLIC profile path ===============

FB_KEYS = ("m05.el.case_view_v2", "m05.fb.receipt", "m05.fb.submit")


def test_fba16p_fb_profile_is_public_and_targets_260() -> None:
    from haloflow.synthetic import profiles

    assert profiles.FB == "fb"
    assert profiles.FB in profiles.PROFILES and profiles.valid(profiles.FB) == profiles.FB
    assert profiles.TARGETS[profiles.FB] == 260
    assert profiles.registry(profiles.FB).target_version == 260
    assert profiles.schedulers(profiles.FB) == profiles.schedulers(profiles.VOICE_VBC)


def test_fba16p_fb_registry_is_voice_vbc_plus_six_units() -> None:
    from haloflow.synthetic import profiles

    vbc = list(profiles.registry(profiles.VOICE_VBC).migration_ids)
    got = list(profiles.registry(profiles.FB).migration_ids)
    assert got[:len(vbc)] == vbc                  # contiguous chain on top of t254
    assert len(got) == len(vbc) + 6


def test_fba16p_fb_catalog_is_voice_vbc_plus_the_fb_keys() -> None:
    from haloflow.synthetic import profiles

    vbc = set(profiles.catalog(profiles.VOICE_VBC).catalog.keys())
    got = set(profiles.catalog(profiles.FB).catalog.keys())
    assert vbc < got and set(FB_KEYS) <= got - vbc
    assert not set(FB_KEYS) & vbc


def test_fba16p_capability_predicates() -> None:
    from haloflow.synthetic import profiles

    assert profiles.has_feedback(profiles.FB) is True
    assert profiles.has_eligibility(profiles.FB) and profiles.has_voice(profiles.FB)
    for other in (p for p in profiles.PROFILES if p != profiles.FB):
        assert profiles.has_feedback(other) is False, other
    assert profiles.has_feedback(None) is False and profiles.has_feedback("FB") is False
