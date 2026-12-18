"""Connected booking P1 (VBC): the call budget. RED SKELETON.

Governing: `claude_connected-booking-p1-design-v1r3-2026-12-18.md` section C6 (R7).

- Durable reservations: a JSONL reservation ledger written with fsync. Each call needs a
  reservation BEFORE the operator dials. States: RESERVED, COMPLETED, INCONCLUSIVE, UNRESOLVED.
- Single-call policy: an exclusive lock file (`O_CREAT|O_EXCL`) is held while a reservation is
  RESERVED; no second reservation meanwhile.
- Count: every reservation counts toward `MAX_CALLS`, whatever its state; the 11th is refused.
- Bound (Decimal only): fixed charges + for each reservation max(final cost, worst case) when
  COMPLETED with a final cost, otherwise the worst case + the new reservation's worst case.
  Refused if the bound exceeds `CAP`; exactly `CAP` is allowed.
- Worst case: `WORST_CASE_MINUTES` x the sum of per-minute rates (300 s = 5 min). A missing,
  negative, non-finite, non-Decimal or above-ceiling rate refuses.
- Restart: an UNRESOLVED or RESERVED reservation is counted at worst case. No JSON float is ever
  written to the ledger (amounts are decimal strings).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Final

__all__ = [
    "CAP", "MAX_CALLS", "RATE_CEILING_PER_MINUTE", "REFUSE_CAP", "REFUSE_COUNT", "REFUSE_LOCK",
    "WORST_CASE_MINUTES", "WORST_CASE_SECONDS", "Budget", "BudgetRefused", "Rates", "RatesError",
    "Reservation", "ReservationState",
]

CAP: Final = Decimal("50.00")
MAX_CALLS: Final = 10
WORST_CASE_SECONDS: Final = 300
WORST_CASE_MINUTES: Final = Decimal(5)
#: A per-minute rate above this is "unbounded" and refused (C5, absurdly large).
RATE_CEILING_PER_MINUTE: Final = Decimal("10.00")

REFUSE_COUNT: Final = "max_calls"
REFUSE_CAP: Final = "cap"
REFUSE_LOCK: Final = "lock"


class ReservationState(StrEnum):
    RESERVED = "RESERVED"
    COMPLETED = "COMPLETED"
    INCONCLUSIVE = "INCONCLUSIVE"
    UNRESOLVED = "UNRESOLVED"


class RatesError(ValueError):
    """A missing, negative, non-finite, non-Decimal or absurd rate (C5)."""


class BudgetRefused(Exception):
    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason


@dataclass(frozen=True)
class Rates:
    """Per-minute component rates and fixed charges (number rental up to release), all Decimal."""

    per_minute: Mapping[str, Decimal | None]
    fixed: Decimal

    @classmethod
    def parse(cls, per_minute: Mapping[str, object], fixed: object) -> Rates:
        """Validate and build; raises RatesError."""
        raise NotImplementedError("VBC skeleton")


@dataclass(frozen=True)
class Reservation:
    reservation_id: str
    state: ReservationState
    worst_case: Decimal
    final_cost: Decimal | None = None


class Budget:
    """Reservation ledger at `ledger_path`, single-call lock at `lock_path`.

    The constructor validates `rates` (RatesError) and reloads the ledger (restart)."""

    def __init__(self, ledger_path: Path, lock_path: Path, rates: Rates) -> None:
        raise NotImplementedError("VBC skeleton")

    def worst_case(self) -> Decimal:
        """`WORST_CASE_MINUTES` x the sum of per-minute rates."""
        raise NotImplementedError("VBC skeleton")

    def bound(self) -> Decimal:
        """Fixed charges plus every recorded reservation, as in C6 (without a new one)."""
        raise NotImplementedError("VBC skeleton")

    def reserve(self, reservation_id: str) -> Reservation:
        """Durably record a RESERVED reservation and take the lock; raises BudgetRefused."""
        raise NotImplementedError("VBC skeleton")

    def complete(self, reservation_id: str, final_cost: Decimal) -> None:
        """RESERVED -> COMPLETED with a final Decimal cost; releases the lock."""
        raise NotImplementedError("VBC skeleton")

    def mark(self, reservation_id: str, state: ReservationState) -> None:
        """RESERVED -> INCONCLUSIVE or UNRESOLVED; releases the lock."""
        raise NotImplementedError("VBC skeleton")

    def reservations(self) -> list[Reservation]:
        raise NotImplementedError("VBC skeleton")
