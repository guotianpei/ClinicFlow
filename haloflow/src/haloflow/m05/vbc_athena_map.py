"""P1b CP-B / CP-C: pure athenahealth mapping helpers (no I/O). SYNTHETIC / FIXTURES ONLY.

RED SKELETON. Interfaces only; every function raises NotImplementedError until green.

Governing: `claude_p1b-cpbc-plan-v1r4-2026-12-30.md` (Codex ALIGN 88f2a3fb) sections 2.5-2.8:
strict athena ids, local date/time to UTC in the bound department zone (DST gap/fold refused),
duration, status, the slot-reference codec `ath1.<practice>.<department>.<appointmentid>`, the
pagination contract (2.6/2.6a) and the field inventory F01-F39 (2.7).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

#: the four provenance labels of plan 2.7 (exactly one per entry; `export:p<N>` carries a page)
PROVENANCE_KINDS: Final = ("export", "binding", "design", "synthetic fixture / unverified")

#: literal limits and page caps of plan 2.6a (no override)
LIMITS: Final[Mapping[str, tuple[int, int]]] = {
    "open": (500, 10),
    "patients": (50, 2),
    "patient_appointments": (500, 4),
}
#: duration bound of plan 2.7 F38, minutes
MAX_DURATION: Final = 480


@dataclass(frozen=True)
class FieldEntry:
    """One (endpoint, source field) entry of the plan 2.7 inventory."""

    entry_id: str
    endpoint: str
    source: str
    target: str
    provenance: str
    frozen: bool


#: the plan 2.7 inventory F01-F39
FIELD_MAP: Final[tuple[FieldEntry, ...]] = ()


def parse_id(value: object) -> str | None:
    """Strict athena id: str fullmatching [1-9][0-9]{0,9}, or int (not bool) in 1..9999999999."""
    raise NotImplementedError("CP-B red skeleton")


def local_to_utc(date: object, time: object, zone: str) -> datetime | None:
    """`mm/dd/yyyy` + 24 h `HH:MM` in `zone`; None when malformed or in a DST gap or fold."""
    raise NotImplementedError("CP-B red skeleton")


def parse_duration(value: object) -> int | None:
    """Minutes 1..MAX_DURATION from an int (not bool) or a string [1-9][0-9]{0,2}; else None."""
    raise NotImplementedError("CP-B red skeleton")


def map_status(value: object) -> Literal["active", "inactive"] | None:
    """`f` active; `x`, `o`, `2`, `3`, `4` inactive; anything else None (uninterpretable)."""
    raise NotImplementedError("CP-B red skeleton")


def encode_slot_ref(practice_id: str, department_id: str, appointment_id: str) -> str:
    raise NotImplementedError("CP-C red skeleton")


def decode_slot_ref(slot_ref: object) -> tuple[str, str, str] | None:
    """(practice, department, appointment id) or None when it does not fullmatch the codec."""
    raise NotImplementedError("CP-C red skeleton")


__all__ = ["FIELD_MAP", "LIMITS", "MAX_DURATION", "PROVENANCE_KINDS", "FieldEntry",
           "decode_slot_ref", "encode_slot_ref", "local_to_utc", "map_status", "parse_duration",
           "parse_id"]
