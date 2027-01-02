"""B11 in-context product feedback, checkpoint FB-A: the submission service. SYNTHETIC ONLY.

Contract: Work Session 2026-12-29 `claude_b11-feedback-architecture-test-plan-v1r4-2027-01-01.md`
(sections 1, 2, 4.1, 5.0-5.2). Business design `codex_B11_Feedback_Business_Design_2026-12-31.md`.

Pure parts (no database): the exact-key command parse and closed values (`parse_submission`),
the content digest, the comment checks, and the render-time subject token (`TokenSigner`,
HMAC-SHA256 under a per-lifecycle 32-byte secret).

`FeedbackService` follows the section 5.0 order: parse (3), digest (4), then ONE tenant
transaction with `run_with_marker`: `m05.fb.receipt` (5: tenant bound, the (staff, key)
advisory lock, the authoritative standing read after it, the lookup), the decision (6:
replayed / KEY_CONFLICT / new), on the NEW path only the token and comment checks (7) and
`m05.fb.submit` (8), and `mark()` as the last act (9). After `mark()` any failure is
`FeedbackCommitUnknown` (the outcome is unknown, not committed).

Neither the comment text nor the raw token is ever logged, stored in an exception message, or
carried as an exception cause.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import psycopg
from psycopg.types.json import Jsonb

from haloflow.m01.staff.service import fetch_rows, run_with_marker, sqlstate_and_message
from haloflow.m05.fb_statements import RECEIPT_KEY, SUBMIT_KEY, VIEW_V2_KEY

LOGGER: Final = logging.getLogger("haloflow.m05.feedback")

CATEGORIES: Final = ("wrong", "difficult", "automate", "missing", "works", "other")
DIAGNOSTIC: Final = frozenset({"wrong", "difficult", "automate"})
ENTRY_POINTS: Final = ("header", "contextual")
SCREENS: Final = ("items_list", "item_view", "fax_list", "fax_view", "el_item_view")
MAX_COMMENT: Final = 500
TOKEN_TTL_S: Final = 43200
TOKEN_SKEW_S: Final = 60
SURFACE: Final = "el_result"
TOKEN_VERSION: Final = 1
SCHEMA_VERSION: Final = 1
ACK_REVIEW: Final = "review_within_one_business_day"
ACK_RECEIVED: Final = "received"

# The codes `FeedbackRefused` carries (contract 4.3 / 5.0). ITEM_NOT_FOUND is render-only.
REFUSAL_CODES: Final = frozenset({"MALFORMED", "SENSITIVE_TEXT", "COMMENT_INVALID",
                                  "TOKEN_INVALID", "SUBJECT_INVALID", "STANDING_REFUSED",
                                  "KEY_CONFLICT"})
# The P0001 messages the FB functions raise that the service passes on as refusals.
_SQL_REFUSALS: Final = frozenset({"MALFORMED", "SUBJECT_INVALID", "STANDING_REFUSED",
                                  "KEY_CONFLICT"})

_KEY: Final = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
_B64URL: Final = re.compile(r"[A-Za-z0-9_-]+")
_RENDERED: Final = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z")
_RENDERED_FORMAT: Final = "%Y-%m-%dT%H:%M:%S.%fZ"
_BASE_KEYS: Final = frozenset({"category", "comment", "entry_point", "screen", "submission_key"})
_TOKEN_KEYS: Final = ("v", "tenant_id", "staff_id", "surface", "item_id", "case_id",
                      "case_version", "verification_id", "attempt_id", "note_cutoff_seq",
                      "rendered_at")

# Illustrative sensitive-text patterns (D6: detection is not guaranteed).
_SENSITIVE: Final = (
    re.compile(r"[0-9]{6,}"),                                              # long digit run
    re.compile(r"\(?[0-9]{3}\)?[ .-]*[0-9]{3}[ .-][0-9]{4}"),              # US phone
    re.compile(r"[0-9]{3}-[0-9]{2}-[0-9]{4}"),                             # SSN
    re.compile(r"[0-9]{1,2}/[0-9]{1,2}/[0-9]{2,4}"),                       # m/d/y date
    re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+"),                               # e-mail
    re.compile(r"\b(?:mrn|member[\s_-]*id|dob)\b", re.IGNORECASE),         # keywords
)


class FeedbackRefused(Exception):
    """A closed refusal; `.code` is one of REFUSAL_CODES (ITEM_NOT_FOUND from render)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class FeedbackCommitUnknown(Exception):
    """The transaction reached `mark()`; whether it committed is unknown."""

    def __init__(self) -> None:
        super().__init__("feedback outcome unknown")


class FeedbackUnavailable(Exception):
    """A database or contract failure before `mark()`: nothing was stored."""

    def __init__(self) -> None:
        super().__init__("feedback unavailable")


@dataclass(frozen=True)
class Submission:
    category: str
    comment: str | None
    entry_point: str
    screen: str
    submission_key: str
    subject_token: str | None


@dataclass(frozen=True)
class Subject:
    item_id: str
    case_id: str
    case_version: int
    verification_id: str | None
    attempt_id: str | None
    note_cutoff_seq: int


@dataclass(frozen=True)
class Rendered:
    view: dict[str, Any]
    token: str


# --- pure parts --------------------------------------------------------------------------------

def _closed(value: object, allowed: tuple[str, ...]) -> bool:
    return type(value) is str and value in allowed


def parse_submission(body: object) -> Submission:
    """Section 2: exact keys and closed values. No comment-pattern or token checks here."""
    if type(body) is not dict:
        raise FeedbackRefused("MALFORMED")
    entry = body.get("entry_point")
    if not _closed(entry, ENTRY_POINTS):
        raise FeedbackRefused("MALFORMED")
    expected = _BASE_KEYS | ({"subject_token"} if entry == "contextual" else set())
    if set(body) != expected:
        raise FeedbackRefused("MALFORMED")
    category, comment, screen = body["category"], body["comment"], body["screen"]
    key, token = body["submission_key"], body.get("subject_token")
    if (not _closed(category, CATEGORIES) or not _closed(screen, SCREENS)
            or (comment is not None and type(comment) is not str)
            or type(key) is not str or not _KEY.fullmatch(key)
            or (entry == "contextual" and (type(token) is not str or not token))):
        raise FeedbackRefused("MALFORMED")
    return Submission(category, comment, str(entry), screen, key, token)


def content_digest(s: Submission) -> str:
    text = json.dumps({"category": s.category, "comment": s.comment,
                       "entry_point": s.entry_point, "screen": s.screen,
                       "subject_token": s.subject_token},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def check_comment(category: str, comment: str | None) -> None:
    if comment is None:
        if category == "other":
            raise FeedbackRefused("COMMENT_INVALID")
        return
    if len(comment) > MAX_COMMENT or (category == "other" and not comment.strip()):
        raise FeedbackRefused("COMMENT_INVALID")
    if any(p.search(comment) for p in _SENSITIVE):
        raise FeedbackRefused("SENSITIVE_TEXT")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    if not _B64URL.fullmatch(text):
        raise ValueError("not base64url")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _format_rendered(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("rendered_at must be timezone-aware")
    return value.astimezone(UTC).strftime(_RENDERED_FORMAT)


def _opt_str(value: object) -> bool:
    return value is None or type(value) is str


class TokenSigner:
    """The render-time subject token (section 1 item 2)."""

    __slots__ = ("__secret",)

    def __init__(self, secret: bytes) -> None:
        if type(secret) is not bytes or len(secret) != 32:
            raise ValueError("the token secret must be exactly 32 bytes")
        self.__secret = secret

    def __repr__(self) -> str:
        return "TokenSigner(<secret>)"

    def _mac(self, head: str) -> str:
        return _b64(hmac.new(self.__secret, head.encode("ascii"), hashlib.sha256).digest())

    def mint(self, subject: Subject, *, tenant_id: str, staff_id: str,
             rendered_at: datetime) -> str:
        payload = {"v": TOKEN_VERSION, "tenant_id": tenant_id, "staff_id": staff_id,
                   "surface": SURFACE, "item_id": subject.item_id, "case_id": subject.case_id,
                   "case_version": subject.case_version,
                   "verification_id": subject.verification_id,
                   "attempt_id": subject.attempt_id,
                   "note_cutoff_seq": subject.note_cutoff_seq,
                   "rendered_at": _format_rendered(rendered_at)}
        head = _b64(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        return f"{head}.{self._mac(head)}"

    def verify(self, token: str, *, tenant_id: str, staff_id: str,
               now: datetime) -> Subject | None:
        """TOKEN_INVALID for anything but a well-formed token of THIS secret, version,
        surface, tenant and staff member, rendered at most TOKEN_SKEW_S in the future.
        None when it is older than TOKEN_TTL_S (expired)."""
        payload = self._payload(token)
        if (payload is None or set(payload) != set(_TOKEN_KEYS)
                or type(payload["v"]) is not int or payload["v"] != TOKEN_VERSION
                or payload["surface"] != SURFACE
                or type(payload["tenant_id"]) is not str or payload["tenant_id"] != tenant_id
                or type(payload["staff_id"]) is not str or payload["staff_id"] != staff_id
                or type(payload["item_id"]) is not str or type(payload["case_id"]) is not str
                or type(payload["case_version"]) is not int
                or type(payload["note_cutoff_seq"]) is not int
                or not _opt_str(payload["verification_id"])
                or not _opt_str(payload["attempt_id"])
                or type(payload["rendered_at"]) is not str
                or not _RENDERED.fullmatch(payload["rendered_at"])):
            raise FeedbackRefused("TOKEN_INVALID")
        try:
            rendered = datetime.strptime(payload["rendered_at"], _RENDERED_FORMAT).replace(
                tzinfo=UTC)
        except ValueError:
            rendered = None
        if rendered is None or rendered - now > timedelta(seconds=TOKEN_SKEW_S):
            raise FeedbackRefused("TOKEN_INVALID")
        if now - rendered > timedelta(seconds=TOKEN_TTL_S):
            return None
        return Subject(item_id=payload["item_id"], case_id=payload["case_id"],
                       case_version=payload["case_version"],
                       verification_id=payload["verification_id"],
                       attempt_id=payload["attempt_id"],
                       note_cutoff_seq=payload["note_cutoff_seq"])

    def _payload(self, token: object) -> dict[str, Any] | None:
        if type(token) is not str or token.count(".") != 1:
            return None
        head, mac = token.split(".")
        if not _B64URL.fullmatch(head) or not hmac.compare_digest(
                self._mac(head).encode("ascii"), mac.encode("utf-8", "replace")):
            return None
        try:
            value = json.loads(_unb64(head).decode("utf-8"))
        except (ValueError, UnicodeDecodeError, binascii.Error, RecursionError):
            return None
        return value if type(value) is dict else None


# --- the service -------------------------------------------------------------------------------

def _classify(error: psycopg.Error) -> Exception:
    """A P0001 refusal the FB functions raise -> FeedbackRefused(code); anything else
    (the 42501 tenant refusal, lock or statement timeouts, ...) -> FeedbackUnavailable."""
    sqlstate, message = sqlstate_and_message(error)
    if sqlstate == "P0001" and message in _SQL_REFUSALS:
        return FeedbackRefused(message)
    LOGGER.warning("feedback statement failed (sqlstate %s)", sqlstate)
    return FeedbackUnavailable()


def _single(rows: list[Any]) -> dict[str, Any]:
    if len(rows) != 1 or len(rows[0]) != 1 or type(rows[0][0]) is not dict:
        raise FeedbackUnavailable()
    return dict(rows[0][0])


def _receipt(status: str, category: object) -> dict[str, str]:
    return {"status": status, "ack": ACK_REVIEW if category == "wrong" else ACK_RECEIVED}


class FeedbackService:
    """Render (the v2 read plus the token) and submit (section 5.0 steps 3-9)."""

    def __init__(self, gateway: Any, *, signer: TokenSigner, app_version: str,
                 clock: Callable[[], datetime] | None = None) -> None:
        if type(app_version) is not str or not app_version:
            raise ValueError("app_version must be a non-empty string")
        self._gateway = gateway
        self._signer = signer
        self.app_version = app_version
        self._clock = clock or (lambda: datetime.now(UTC))

    async def render(self, ctx: Any, item_id: uuid.UUID) -> Rendered:
        async def read(handle: Any) -> list[Any]:
            return await fetch_rows(handle, VIEW_V2_KEY, {"item_id": item_id}, _classify)

        rows = await self._gateway.with_tenant_transaction(ctx, read)
        if len(rows) != 1 or len(rows[0]) != 1:
            raise FeedbackUnavailable()
        view = rows[0][0]
        if view is None:
            raise FeedbackRefused("ITEM_NOT_FOUND")
        subject = view.get("subject") if type(view) is dict else None
        if type(subject) is not dict:
            raise FeedbackUnavailable()
        token = self._signer.mint(
            Subject(item_id=str(item_id), case_id=subject["case_id"],
                    case_version=subject["case_version"],
                    verification_id=subject["verification_id"],
                    attempt_id=subject["attempt_id"],
                    note_cutoff_seq=subject["note_cutoff_seq"]),
            tenant_id=str(ctx.tenant_id), staff_id=str(ctx.principal.id),
            rendered_at=self._clock())
        return Rendered(view=dict(view), token=token)

    async def submit(self, ctx: Any, body: object) -> dict[str, str]:
        submission = parse_submission(body)                                   # step 3
        digest = content_digest(submission)                                   # step 4
        tenant_id, staff_id = str(ctx.tenant_id), str(ctx.principal.id)
        key = {"schema_version": SCHEMA_VERSION, "staff_id": staff_id,
               "submission_key": submission.submission_key, "content_digest": digest}

        async def work(handle: Any, mark: Callable[[], None]) -> dict[str, str]:
            found = _single(await fetch_rows(handle, RECEIPT_KEY,             # step 5
                                             {"command": Jsonb(key)}, _classify))
            outcome = found.get("outcome")                                    # step 6
            if outcome == "replayed":                                         # step 6 -> 9
                out = _receipt("replayed", found.get("category"))
                mark()       # Codex REVISE 7f605c8d FBA-G2: a replay commits after the marker
                return out
            if outcome == "conflict":
                raise FeedbackRefused("KEY_CONFLICT")
            if outcome != "new":
                raise FeedbackUnavailable()
            context_state, subject = "none", None                             # step 7
            if submission.subject_token is not None:
                bound = self._signer.verify(submission.subject_token, tenant_id=tenant_id,
                                            staff_id=staff_id, now=self._clock())
                context_state = "expired" if bound is None else "bound"
                if bound is not None:
                    subject = {"item_id": bound.item_id, "case_id": bound.case_id,
                               "case_version": bound.case_version,
                               "verification_id": bound.verification_id,
                               "attempt_id": bound.attempt_id,
                               "note_cutoff_seq": bound.note_cutoff_seq}
            check_comment(submission.category, submission.comment)
            command = {**key, "category": submission.category,                # step 8
                       "comment": submission.comment, "entry_point": submission.entry_point,
                       "screen": submission.screen, "app_version": self.app_version,
                       "context_state": context_state, "subject": subject}
            stored = _single(await fetch_rows(handle, SUBMIT_KEY,
                                              {"command": Jsonb(command)}, _classify))
            if stored.get("outcome") == "stored":
                out = _receipt("received", submission.category)
            elif stored.get("outcome") == "replayed":
                out = _receipt("replayed", stored.get("category"))
            else:
                raise FeedbackUnavailable()
            mark()                                                            # step 9
            return out

        try:
            result = await run_with_marker(self._gateway, ctx, work, FeedbackCommitUnknown)
        except FeedbackRefused as refusal:
            LOGGER.info("feedback refused (%s)", refusal.code)
            raise
        except FeedbackCommitUnknown:
            LOGGER.warning("feedback outcome unknown after mark")
            raise
        LOGGER.info("feedback %s (category %s)", result["status"], submission.category)
        return result


__all__ = ["CATEGORIES", "DIAGNOSTIC", "ENTRY_POINTS", "MAX_COMMENT", "SCREENS", "TOKEN_SKEW_S",
           "TOKEN_TTL_S", "FeedbackCommitUnknown", "FeedbackRefused", "FeedbackService",
           "FeedbackUnavailable", "Rendered", "Submission", "Subject", "TokenSigner",
           "check_comment", "content_digest", "parse_submission"]
