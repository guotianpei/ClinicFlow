"""Voice booking V1 (VB1): booking logic. SYNTHETIC ONLY. CP0 SKELETON.

Governing: consolidated package v1r5 (sections 3 to 5) plus the v1r6 delta; Codex ALIGN for
CP0 (relay 20261206T044448Z). At CP0 every behaviour raises `NotImplementedError('VB1
skeleton')`; the names, types and enumerations below are the contract the frozen tests bind to.

Depends only on `vb_contract` (R16, T31): no `haloflow.synthetic` or vendor import.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any, Final, Protocol

from haloflow.m05.vb_contract import BookRaw, Capabilities, SchedulingAdapter

__all__ = [
    "CANONICAL_VERSION", "RESPONSE_VERSION", "Attribution", "CorrClass", "Disposition",
    "LateDecision", "ListClass", "Normalised", "NormalisedKind", "ObsKind", "OpTerminal",
    "SlotClass", "UnreachableLateInput", "canonical_bytes", "canonical_digest",
    "classify_attribution", "late_rule", "normalise_book",
    "Auth", "GatewayPort", "Reply", "VoiceBookingService", "RecoveryWorker", "Sweepers",
]

SKELETON: Final = "VB1 skeleton"
CANONICAL_VERSION: Final = "vb1-c1"  # v1r5 section 3.2, element 1
RESPONSE_VERSION: Final = "vb1-r1"  # v1r6 A2, key "v"


# --- attribution (v1r5 section 4.3) ----------------------------------------------------------


class SlotClass(Enum):
    OPEN = "OPEN"
    OCC_OURS_A = "OCC_OURS_A"
    OCC_OURS_I = "OCC_OURS_I"
    OCC_OTHER = "OCC_OTHER"
    NF = "NF"
    UNK = "UNK"
    NA = "NA"  # slot_ref_becomes_appointment_ref is false


class ListClass(Enum):
    L0 = "L0"
    L1 = "L1"
    LN = "LN"
    LU = "LU"


class CorrClass(Enum):
    EQ = "EQ"
    NE = "NE"
    CU = "CU"


class Attribution(Enum):
    FOUND = "FOUND"
    ABSENT = "ABSENT"
    UNDETERMINED = "UNDETERMINED"


def classify_attribution(can_read_correlation: bool, s: SlotClass, lst: ListClass,
                         c: CorrClass) -> Attribution:
    """The pure 14-row classifier (every one of the 168 inputs matches exactly one row)."""
    raise NotImplementedError(SKELETON)


# --- normalisation (v1r5 section 4.2) --------------------------------------------------------


class NormalisedKind(Enum):
    BOOKED = "BOOKED"
    CONFLICT = "CONFLICT"
    REJECTED = "REJECTED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class Normalised:
    kind: NormalisedKind
    appointment_ref: str | None = None


def normalise_book(caps: Capabilities, raw: BookRaw) -> Normalised:
    """Map a raw book outcome by the declared conflict signal (distinct or generic)."""
    raise NotImplementedError(SKELETON)


# --- late observations (v1r5 section 5.5, LO1 to LO7) ----------------------------------------


class OpTerminal(Enum):
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"
    UNRESOLVED = "UNRESOLVED"


class ObsKind(Enum):
    BOOKED = "BOOKED"
    CONFLICT = "CONFLICT"
    REJECTED = "REJECTED"
    UNKNOWN = "UNKNOWN"


class Disposition(Enum):
    CONSISTENT = "CONSISTENT"
    KNOWN_UNRESOLVED = "KNOWN_UNRESOLVED"
    LATE_WRITE = "LATE_WRITE"
    DIVERGENT = "DIVERGENT"
    NO_EFFECT = "NO_EFFECT"
    NO_INFO = "NO_INFO"


class UnreachableLateInput(ValueError):
    """VERIFIED without a stored ref, or FAILED with one (v1r5 5.5 reachability)."""


@dataclass(frozen=True)
class LateDecision:
    rule: str  # "LO1" .. "LO7"
    disposition: Disposition
    item_reason: str | None  # late_write_after_resolution | late_result_contradiction | None
    discriminator: str  # the appointment_ref, the op_id, or "" when no item


def late_rule(op_state: OpTerminal, stored_ref: str | None, kind: ObsKind,
              ref: str | None, op_id: str) -> LateDecision:
    """One rule for every late observation; raises UnreachableLateInput on unreachable input."""
    raise NotImplementedError(SKELETON)


# --- canonical request (v1r5 section 3.2) ----------------------------------------------------


def canonical_bytes(elements: tuple[str, ...]) -> bytes:
    """JSON array of the 13 string elements; ensure_ascii, no whitespace, no newline."""
    raise NotImplementedError(SKELETON)


def canonical_digest(elements: tuple[str, ...]) -> str:
    """Lowercase hex SHA-256 of `canonical_bytes`."""
    raise NotImplementedError(SKELETON)


# --- orchestrator (v1r5 sections 5.2 to 5.5; v1r6 A1/A2) --------------------------------------


@dataclass(frozen=True)
class Auth:
    """The authenticated ingress identity (R1): bearer token hash and trusted called line."""

    token_sha256: str
    line_id: str


@dataclass(frozen=True)
class Reply:
    """What a request returns. `body` is the exact response bytes for terminal operation
    responses (v1r6 A2: the stored `response_json`, verbatim) and canonical JSON otherwise."""

    status: int
    kind: str
    body: str


class GatewayPort(Protocol):
    """One committed SECURITY DEFINER gateway call per method call (v1r5 5.1)."""

    async def call(self, gateway: str, command: dict[str, Any]) -> dict[str, Any]: ...


Clock = Callable[[], datetime]
Pause = Callable[[str], Awaitable[None]]  # test seam: named pause points (C1..C4, L, R)


class VoiceBookingService:
    """The request orchestrator: several gateway calls per request, adapter calls between."""

    def __init__(self, gateways: GatewayPort, adapter: SchedulingAdapter, *, worker_id: str,
                 clock: Clock, pause: Pause | None = None) -> None:
        self.gateways = gateways
        self.adapter = adapter
        self.worker_id = worker_id
        self.clock = clock
        self.pause = pause

    async def open_session(self, auth: Auth, provider_call_id: str,
                           body_clinic_id: str | None = None) -> Reply:
        raise NotImplementedError(SKELETON)

    async def identify(self, auth: Auth, session_id: str, phone: str) -> Reply:
        raise NotImplementedError(SKELETON)

    async def verify(self, auth: Auth, session_id: str, verifier_input: dict[str, Any]) -> Reply:
        raise NotImplementedError(SKELETON)

    async def offers(self, auth: Auth, session_id: str, visit_type_id: str,
                     window_days: int = 14) -> Reply:
        raise NotImplementedError(SKELETON)

    async def book(self, auth: Auth, session_id: str, client_op_id: str, offer_handle: str,
                   fields: dict[str, str]) -> Reply:
        raise NotImplementedError(SKELETON)

    async def decline(self, auth: Auth, session_id: str) -> Reply:
        raise NotImplementedError(SKELETON)

    async def handoff(self, auth: Auth, session_id: str, reason: str) -> Reply:
        raise NotImplementedError(SKELETON)

    async def end(self, auth: Auth, session_id: str, kind: str) -> Reply:
        raise NotImplementedError(SKELETON)


class RecoveryWorker:
    """R: claims expired non-terminal operations; never calls `book` (R19)."""

    def __init__(self, gateways: GatewayPort, adapter: SchedulingAdapter, *, worker_id: str,
                 clock: Clock, pause: Pause | None = None) -> None:
        self.gateways = gateways
        self.adapter = adapter
        self.worker_id = worker_id
        self.clock = clock
        self.pause = pause

    async def recover_once(self) -> int:
        raise NotImplementedError(SKELETON)


class Sweepers:
    """SW abandon, SW handoff and SW late (v1r5 5.2, 5.5)."""

    def __init__(self, gateways: GatewayPort, adapter: SchedulingAdapter, *, worker_id: str,
                 clock: Clock, pause: Pause | None = None) -> None:
        self.gateways = gateways
        self.adapter = adapter
        self.worker_id = worker_id
        self.clock = clock
        self.pause = pause

    async def sweep_abandon(self) -> int:
        raise NotImplementedError(SKELETON)

    async def sweep_handoff(self) -> int:
        raise NotImplementedError(SKELETON)

    async def sweep_late(self) -> int:
        raise NotImplementedError(SKELETON)
