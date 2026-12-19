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

Durability rule (lead decision answering review F1 on d9d47dc; C6 "written with fsync"):

- Persistence port. `Budget` takes two keyword-only seams, defaulting to the real os functions:
  `write: Callable[[int, bytes], int] = os.write` and `fsync: Callable[[int], None] = os.fsync`.
  Every ledger line goes through `write(ledger_fd, line)` as ONE call carrying the full line
  (one JSON object with at least "reservation_id" and "state", UTF-8, terminated by exactly one
  "\\n"); the ledger fd is opened with O_APPEND. A short write (fewer bytes than the line) is a
  write failure. Every ledger fsync goes through `fsync(ledger_fd)` on that same fd. The lock
  file is created with `os.open(lock_path, O_CREAT|O_EXCL|...)` and released with `os.unlink`
  (not seamed: tests observe it on the filesystem at each write and fsync).
- reserve(id): take the lock -> write the full RESERVED line -> fsync the ledger fd -> only then
  return the Reservation. A Reservation is usable (the operator may dial) only after that fsync
  completed. Count / cap refusals happen before any write and release the lock (C1, C4).
- complete(id, final_cost) and mark(id, state): write the transition line -> fsync -> only then
  release (unlink) the lock.
- Persistence failure. If the write or the fsync raises (or the write is short) during reserve,
  complete or mark: raise `BudgetRefused(REFUSE_UNDURABLE)` (never a success, no Reservation),
  do NOT release the lock, and POISON the instance: every later reserve / complete / mark on it
  raises `BudgetRefused(REFUSE_UNDURABLE)` without writing or fsyncing. In-memory `bound()` of a
  poisoned instance counts the failed operation conservatively: a failed reserve at worst case,
  a failed complete at max(final_cost, worst case) (never less than the attempted final), a
  failed mark at worst case.
- Rationale. A failed fsync does not prove that no bytes reached disk. The retained lock file
  makes any restarted process refuse with REFUSE_LOCK until an operator resolves it, and on
  reload a RESERVED line that did reach disk counts at worst case (the restart rule), while a
  transition line that did reach disk counts as recorded. So a lost or torn completion can never
  silently undercount the bound or free the single-call slot.
- A durable COMPLETED line whose final cost exceeds the worst case is reloaded by a new instance
  at the final cost (max(final, worst)), not at the worst case.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Final

__all__ = [
    "CAP", "MAX_CALLS", "RATE_CEILING_PER_MINUTE", "REFUSE_CAP", "REFUSE_COUNT", "REFUSE_LOCK",
    "REFUSE_UNDURABLE", "WORST_CASE_MINUTES", "WORST_CASE_SECONDS", "Budget", "BudgetRefused",
    "Rates", "RatesError", "Reservation", "ReservationState",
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
#: A ledger write or fsync failed; the instance is poisoned and the lock retained (durability rule).
REFUSE_UNDURABLE: Final = "undurable"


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

    The constructor validates `rates` (RatesError) and reloads the ledger (restart). `write` and
    `fsync` are the persistence port of the module docstring's durability rule."""

    def __init__(
        self,
        ledger_path: Path,
        lock_path: Path,
        rates: Rates,
        *,
        write: Callable[[int, bytes], int] = os.write,
        fsync: Callable[[int], None] = os.fsync,
    ) -> None:
        raise NotImplementedError("VBC skeleton")

    def worst_case(self) -> Decimal:
        """`WORST_CASE_MINUTES` x the sum of per-minute rates."""
        raise NotImplementedError("VBC skeleton")

    def bound(self) -> Decimal:
        """Fixed charges plus every recorded reservation, as in C6 (without a new one)."""
        raise NotImplementedError("VBC skeleton")

    def reserve(self, reservation_id: str) -> Reservation:
        """Take the lock, write + fsync the RESERVED line, then return; raises BudgetRefused
        (REFUSE_UNDURABLE on a persistence failure: lock retained, instance poisoned)."""
        raise NotImplementedError("VBC skeleton")

    def complete(self, reservation_id: str, final_cost: Decimal) -> None:
        """RESERVED -> COMPLETED with a final Decimal cost: write + fsync, then release the lock
        (REFUSE_UNDURABLE on a persistence failure: lock retained, instance poisoned)."""
        raise NotImplementedError("VBC skeleton")

    def mark(self, reservation_id: str, state: ReservationState) -> None:
        """RESERVED -> INCONCLUSIVE or UNRESOLVED: write + fsync, then release the lock
        (REFUSE_UNDURABLE on a persistence failure: lock retained, instance poisoned)."""
        raise NotImplementedError("VBC skeleton")

    def reservations(self) -> list[Reservation]:
        raise NotImplementedError("VBC skeleton")
