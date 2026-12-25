"""Connected booking P1 (VBC): the call budget.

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
  (one JSON object of the record schema below, UTF-8, terminated by exactly one "\\n"); the
  ledger fd is opened with O_APPEND. Every ledger fsync goes through
  `fsync(ledger_fd)` on that same fd. Every directory fsync (rule C) goes through the same
  `fsync` seam, on a directory fd opened with `os.open(directory, os.O_RDONLY)`. The lock file is
  created with `os.open(lock_path, O_CREAT|O_EXCL|...)` and released with `os.unlink` (not
  seamed: tests observe it on the filesystem at each write and fsync).
- reserve(id): take the lock -> fsync the lock's parent directory (rule C) -> [if the ledger
  file is created now: fsync its parent directory] -> write the full RESERVED line -> fsync the
  ledger fd -> only then return the Reservation. A Reservation is usable (the operator may dial)
  only after that ledger fsync completed. Count / cap refusals happen before any write and
  release the lock (C1, C4). Refusal check order in reserve: torn (rule B) -> poison ->
  duplicate id in the instance's view (rule D) -> lock -> under the lock, on a re-read of the
  ledger file: torn, then duplicate id (rule D, stale views) -> count -> cap; the first that
  applies is the reason.
- complete(id, final_cost) and mark(id, state): write the transition line -> fsync -> only then
  release (unlink) the lock.
- Persistence failure. If the write, the ledger fsync or a directory fsync raises, or the write
  is short (rule A), during reserve, complete or mark: raise `BudgetRefused(REFUSE_UNDURABLE)`
  (never a success, no Reservation), do NOT release the lock, and POISON the instance: every
  later reserve / complete / mark on it raises `BudgetRefused(REFUSE_UNDURABLE)` without writing
  or fsyncing. In-memory `bound()` of a poisoned instance counts the failed operation
  conservatively: a failed reserve at worst case, a failed complete at max(final_cost, worst
  case) (never less than the attempted final), a failed mark at worst case.
- Rationale. A failed fsync does not prove that no bytes reached disk. The retained lock file
  makes any restarted process refuse with REFUSE_LOCK until an operator resolves it, and on
  reload a RESERVED line that did reach disk counts at worst case (the restart rule), while a
  transition line that did reach disk counts as recorded. A partially written line makes the
  ledger torn (rule B), which refuses before the lock check. So a lost or torn completion can
  never silently undercount the bound or free the single-call slot.
- A durable COMPLETED line whose final cost exceeds the worst case is reloaded by a new instance
  at the final cost (max(final, worst)), not at the worst case.

Rule A - short writes (lead decision answering review F1 on fbf41a4). A `write` that returns
fewer bytes than the line length (including 0) is a write failure with exactly the persistence
failure policy above: `BudgetRefused(REFUSE_UNDURABLE)`, no usable success (reserve returns no
Reservation; complete / mark are not done), lock retained, instance poisoned with no further
write or fsync (no ledger fsync after the short write either), conservative in-memory bound.
The remaining bytes are NEVER retried or re-written: there is no retry loop and the line is
written by exactly one `write` call. The bytes that did reach the file stay there (the prior
ledger content is a prefix of the file); a positive partial write leaves a torn ledger (rule B).

Rule B - torn or malformed ledger (fail closed, non-destructive; F1 on fbf41a4). The ledger is
TORN when its content does not end with "\\n" (an incomplete final record) or when any line is
not a valid record (the record schema below, F1 on ee0aab8: not a JSON object, a missing /
invalid "reservation_id" or "state", a missing / invalid amount, or a RESERVED record repeating
an id). An empty or absent ledger is intact. On a torn ledger:
- the constructor does NOT raise (RatesError stays its only raise) and does NOT modify,
  truncate, rename or otherwise repair the ledger, and creates no lock;
- `reserve`, `complete` and `mark` raise `BudgetRefused(REFUSE_LEDGER_TORN)` with no write, no
  fsync and no lock change (no lock taken, none released; the one exception is rule D's
  under-lock re-read, where reserve removes the lock it created itself). This check comes
  before the poison
  check and before the lock check, so a torn ledger with a retained lock refuses
  REFUSE_LEDGER_TORN, not REFUSE_LOCK;
- `bound()` raises `BudgetRefused(REFUSE_LEDGER_TORN)`: an incomplete bound is never presented as
  authoritative;
- read-only inspection: `reservations()` returns the reservations of the complete valid records
  BEFORE the first bad or incomplete one (nothing after it), and `torn_tail` returns the raw
  bytes from the start of the first bad or incomplete record to end of file (`None` when the
  ledger is intact).
Recovery is an operator action outside this code: inspect `reservations()` / `torn_tail` and
the call provider's records, repair the ledger file by hand, then remove the lock file. There is
no automatic repair, no skipping of bad records and no resumption over a torn tail.

Rule C - durability envelope (F1 on fbf41a4). The supported crash model is process crash AND
host crash (power loss) on a POSIX filesystem that honours fsync on files and on directories.
Directory entries are made durable: after the lock file is created (O_CREAT|O_EXCL) the lock's
parent directory is fsynced BEFORE the RESERVED line is written; when the ledger file is created
(it did not exist) its parent directory is fsynced BEFORE the first line is written. Each
directory fsync is `fsync(dir_fd)` through the `fsync` seam on `os.open(directory,
os.O_RDONLY)`. When lock and ledger share a directory the implementation may fsync it once per
operation, provided that fsync follows every creation it covers and precedes the first write. A
directory fsync failure is a persistence failure (REFUSE_UNDURABLE, poison, lock retained; the
lock file may exist on disk). The lock UNLINK is not directory-fsynced: a lost unlink resurrects
the lock after a host crash, which is fail-closed (a restarted process refuses REFUSE_LOCK until
an operator resolves it). No host-crash experiment is part of P1a: host-crash readiness of the
deployed filesystem and storage is a separate gate (connected readiness); the P1a tests pin the
syscall ordering only.

Record schema (lead decision answering review F1 on ee0aab8; part of rule B "valid record").
Every ledger line - the RESERVED line written by reserve and the transition line written by
complete / mark alike - is ONE JSON object carrying all four keys:
- "reservation_id": a non-empty JSON string whose decoded value contains no surrogate code
  point U+D800..U+DFFF (rule H's id domain, lead decision 2026-12-19 answering review F1 on
  b500fd4): an escape that decodes to an unpaired surrogate ("\\ud800", "\\udc00", the
  reversed "\\ude00\\ud83d") makes the line not a valid record, and so does a line that is not
  valid UTF-8 (raw surrogate bytes ED A0 80 included); an escaped PAIR "\\ud83d\\ude00" is
  JSON's spelling of the one scalar U+1F600 and is valid, decoding to that scalar;
- "state": a JSON string, one of the ReservationState values;
- "worst_case": a JSON STRING holding an amount;
- "final_cost": when "state" is "COMPLETED", a JSON STRING holding an amount; for "RESERVED",
  "INCONCLUSIVE" and "UNRESOLVED" the key is PRESENT with the value JSON null.
Amount grammar (lead decision 2026-12-18, closing the lenient-Decimal gap). An amount is a JSON
string matching `^(0|[1-9][0-9]*)(\\.[0-9]+)?$` in full: no sign, no exponent, no whitespace,
no underscores, no leading zeros except a single "0" before the point, and at least one digit
on each side of a point ("0", "0.00", "0.50", "12.345" are valid). Such a string always parses
with `Decimal` to a finite, non-negative value. Writers render an amount `d` as
`format(d, "f")`, which for a finite, not-signed Decimal always yields this form
(Decimal("5E+1") -> "50", Decimal("7.3E-1") -> "0.73"); `str(d)` is NOT a valid rendering
("5E+1"). Invalid, each making the line not a valid record: a missing "worst_case"; a missing
or null "final_cost" on COMPLETED; a missing "final_cost" key or a non-null "final_cost" on
RESERVED / INCONCLUSIVE / UNRESOLVED; an amount that is a JSON number (integer or float), bool,
null (for "worst_case"), array or object; a string Decimal cannot parse ("abc"); "NaN", "sNaN",
"Infinity", "-Infinity"; any negative value ("-100", "-0.01") and negative zero ("-0"); and
strings Decimal WOULD parse but the grammar refuses: " 1", "1_000", "1E+2", "+0.5", "01.5",
"1.", ".5". A RESERVED record whose "reservation_id" already appears in an EARLIER record of
the ledger is also invalid (rule D), so a history in which one id was reserved twice can never
be loaded as one reservation.

Transition records (lead decision 2026-12-18). A COMPLETED, INCONCLUSIVE or UNRESOLVED record
is valid only if (a) an EARLIER record of the ledger is the RESERVED record of the same
"reservation_id" (a transition for an unknown id, or one placed before its RESERVED record, is
invalid); (b) that reservation's latest state before this record is RESERVED: one transition
per reservation, never a transition out of COMPLETED / INCONCLUSIVE / UNRESOLVED (COMPLETED
then COMPLETED and COMPLETED then UNRESOLVED are both invalid); and (c) its "worst_case" string
equals the RESERVED record's "worst_case" string exactly (string equality, not numeric: "0.5"
does not match "0.50"). Otherwise the record is invalid. Extra keys are not pinned by P1a. Any
invalid record makes the ledger malformed with the full rule B behaviour (constructor succeeds;
reserve / complete / mark / bound refuse REFUSE_LEDGER_TORN; reservations() is the valid
prefix; torn_tail is the raw bytes from the first invalid record to end of file; no write, no
fsync, no lock change; the file is not modified).

Rule D - reservation identity (lead decision answering review F2 on ee0aab8; enforces C1's
count). A reservation id is used once. `reserve(reservation_id)` with an id that already
appears in the ledger in ANY state (RESERVED and still active, COMPLETED, INCONCLUSIVE,
UNRESOLVED), whether recorded by this instance or before a restart (the check reads the ledger
records, not only this instance's memory), raises `BudgetRefused(REFUSE_DUPLICATE_ID)` with no
write, no fsync, no lock creation or removal (an active reservation's lock stays exactly as
it is) and no change to accounting (bound() and reservations() unchanged). The check comes
after the torn and poison checks and BEFORE the lock is taken, so a duplicate of the active
reservation refuses REFUSE_DUPLICATE_ID, not REFUSE_LOCK, and when both a duplicate id and the
count limit apply (an 11th attempt reusing an old id) the reason is REFUSE_DUPLICATE_ID. A
refused duplicate does not affect later reservations with fresh ids.

Stale views (lead decision 2026-12-18). The duplicate check above runs on the instance's view
of the ledger records (loaded by the constructor and kept current by its own writes; an
implementation may also re-read the file there) and comes BEFORE the lock, so a duplicate that
is already in the view never touches the lock (the single-instance rows that assert no lock
creation). Another instance may have appended records since the view was taken. The lock
serialises writers across instances, so after creating the lock reserve RE-READS the ledger
file and decides on that re-read:
- the ledger is now torn (rule B): reserve removes (unlinks) the lock it just created and
  raises REFUSE_LEDGER_TORN; the instance adopts the re-read, so rule B applies to its later
  calls (bound() refuses, torn_tail is the bad bytes);
- the id is now recorded, in any state: reserve removes the lock it just created and raises
  REFUSE_DUPLICATE_ID;
- in both cases no write and no fsync; the lock file ends as it was (absent);
- otherwise count and cap are evaluated on the re-read records.

Rule E - the final cost argument (lead decision 2026-12-18). `complete(reservation_id,
final_cost)` first checks its argument: `final_cost` must be a `Decimal` (bool, int, float and
str are refused) that is finite and not signed (Decimal("-0.01"), Decimal("-0"),
Decimal("NaN"), Decimal("sNaN"), Decimal("Infinity") are refused); its rendering
`format(final_cost, "f")` then matches the amount grammar. Anything else raises `ValueError` -
for every case, a non-Decimal type included (not TypeError, not BudgetRefused) - BEFORE any
other check (torn, poison) and before any write or fsync: the lock file, the ledger and the
instance are unchanged (not poisoned; the reservation stays RESERVED; bound() and
reservations() unchanged), and a later complete with a valid final cost succeeds.

Rule F - only a RESERVED reservation transitions (lead decision 2026-12-18). `complete(id,
final_cost)` and `mark(id, state)` require that `id` is in the instance's view of the ledger
records with latest state RESERVED. This is necessary, NEVER sufficient: a cached RESERVED
status grants no authority to transition (rule G adds ownership). Otherwise - an unknown id
(any value that is not a recorded id, a non-str, unhashable or str-subclass one included,
rule H), or an id
whose latest state is already COMPLETED, INCONCLUSIVE or UNRESOLVED (recorded by this
instance or before a restart) -
they raise `BudgetRefused(REFUSE_NOT_RESERVED)` with no write, no fsync and no lock change (no
lock opened, created or removed: another reservation's held lock stays exactly as it is); the
instance is NOT poisoned and accounting is unchanged (bound() and reservations() unchanged), so a
later complete / mark of a RESERVED id and a later reserve of a fresh id proceed normally.
`mark(id, state)` with a `state` other than INCONCLUSIVE or UNRESOLVED (RESERVED, COMPLETED)
raises `ValueError` first, before any other check and before any I/O, with the same no-change
guarantees as rule E.
Check order in complete / mark: argument validation (rule E for complete; the state check for
mark) -> torn (rule B, REFUSE_LEDGER_TORN) -> poison (REFUSE_UNDURABLE) -> not reserved (rule F,
REFUSE_NOT_RESERVED) -> not owner (rule G, REFUSE_NOT_OWNER) -> write the transition line ->
fsync -> unlink the lock; the first that applies is the reason. So an invalid final cost on a
torn ledger or a poisoned instance raises ValueError (not REFUSE_LEDGER_TORN /
REFUSE_UNDURABLE), and a terminal id on a torn ledger or a poisoned instance refuses
REFUSE_LEDGER_TORN / REFUSE_UNDURABLE (not REFUSE_NOT_RESERVED).

Rule G - completion authority is reservation + lock ownership (lead decision 2026-12-18,
answering review F1 on e4bf2cf). Only the Budget instance whose own `reserve(id)` returned
successfully OWNS `id`. When reserve creates the lock (O_CREAT|O_EXCL) it records the lock's
identity, (st_dev, st_ino) from `os.fstat` of the fd it created. Reading records NEVER grants
ownership: not the constructor's load (restart), not rule D's under-lock re-read, not any other
reload. P1a has no ownership transfer: recovery of a retained lock or an orphaned RESERVED
record is explicit operator action outside this code (inspect, repair, remove the lock), as in
rule B.
- `complete(id, ...)` and `mark(id, ...)` require that this instance owns `id` AND that the lock
  file currently exists with the recorded identity (`os.stat(lock_path)` st_dev / st_ino
  equal). Otherwise they raise `BudgetRefused(REFUSE_NOT_OWNER)` with no write, no fsync, no
  lock open, creation or unlink (ledger bytes and the lock file's identity unchanged); the
  instance is NOT poisoned and accounting is unchanged (bound() and reservations() unchanged).
- The check comes after rule F (see the check order above): an id RESERVED in the view that
  another instance reserved is not_owner; a stale view in which the id is still RESERVED although
  its owner already finished it is not_owner (this instance never owned it), whether or not a
  newer reservation holds the lock; an unknown or terminal id in the view stays not_reserved.
- A lock file that was removed, or removed and recreated (another inode), under the owner makes
  the owner's complete / mark refuse not_owner: it neither writes nor removes the new lock nor
  creates one.
- A successful complete / mark ends ownership (a second complete of the same id by the owner is
  not_reserved, rule F). A failed persistence leaves the owner poisoned (the durability rule,
  unchanged): its later calls refuse REFUSE_UNDURABLE. A new instance after that failure cannot
  finish the old record (not_owner if it is still RESERVED in its view, not_reserved if the
  transition line reached disk, ledger_torn if a partial line did) and cannot reserve (REFUSE_LOCK
  on the retained lock, or REFUSE_LEDGER_TORN).

Rule H - the reservation id argument (lead decision 2026-12-19, answering review F1 on
087ffdd). `reserve(reservation_id)` first checks its argument: `reservation_id` must be
EXACTLY a `str` (`type(reservation_id) is str`, lead decision 2026-12-19 answering review F1 on
9fe3bcb) and non-empty. Anything else - "", None, an int, a bool, bytes, a list, and ANY `str`
subclass instance whatever its content or hashability (no subclass is supported: its
`__hash__` / `__eq__` / `__str__` may differ from str's, and the id is never coerced with
`str()`, which would be normalisation) - raises
`ValueError` (not TypeError, not BudgetRefused) BEFORE any other check (torn, poison, duplicate
id, lock, count, cap) and before any I/O: no write, no fsync, no lock open, creation or unlink
(another reservation's held lock stays exactly as it is), the ledger bytes unchanged, the
instance NOT poisoned, accounting unchanged (bound() and reservations() unchanged); a later
reserve with a valid id proceeds normally.
Id domain (lead decision 2026-12-19, answering review F1 on b500fd4). A valid id is a non-empty
`str` of Unicode scalar values: it contains NO surrogate code point U+D800..U+DFFF. A `str`
containing one - unpaired (high "a\\ud800b", low "a\\udc00b"), a reversed pair
("\\ude00\\ud83d"), or an ADJACENT high/low pair ("\\ud83d\\ude00", two code points) - is
refused with the same `ValueError` and the same no-change guarantees and check order as an
empty or non-str id. The adjacent pair is refused, never combined into the scalar it would
spell: JSON (RFC 8259) has no representation that keeps two surrogate code points apart from
that scalar, so accepting it would change the id on reload, and reserve("\\ud83d\\ude00")
with "\\U0001f600" already recorded is ValueError, not REFUSE_DUPLICATE_ID. Every valid id is
otherwise accepted exactly and NOT trimmed, normalised or restricted (whitespace-only,
non-ASCII, astral characters such as "\\U0001f600", the scalars U+D7FF and U+E000 next to the
surrogate block, quotes, backslashes, control characters including newline and NUL, U+2028
are all valid ids). The writer renders the id so that the reader recovers the identical `str`
and the record stays one line (JSON escaping with ASCII output, `json.dumps` with its default
`ensure_ascii=True`, does both for every valid id: a BMP scalar is one escape or character, an
astral scalar is one escaped pair that JSON decodes back to that scalar): a reservation that
reserve() returned always reloads as an intact record with `torn_tail` None and the same id
(equal `str`, equal length), and that id is then a duplicate (rule D). The record schema's
"reservation_id" has the same domain, so a ledger line can only carry an id reserve() could
have accepted. Check order in
reserve: argument validation (rule H) -> torn (rule B) -> poison -> duplicate id (rule D) ->
lock -> under-lock re-read -> count -> cap -> write -> fsync. complete() / mark() get no id
validation of their own (lead decision 2026-12-19, answering review F1 on 53d5da6): their
`reservation_id` argument may be ANY value, and a value that is not a recorded id RESERVED in
the view - an unknown or terminal str, an out-of-domain str (surrogates), "", a non-str
including an unhashable one (None, 0, True, b"r1", ["r1"], {"r1": 1}), or a `str` subclass
instance (hashable or not, even one whose content equals a RESERVED id: a recorded id is always
an exact `str`, so a subclass instance is never one) - is rule F's
`BudgetRefused(REFUSE_NOT_RESERVED)` with rule F's guarantees (no write, no fsync, no lock
open, creation or unlink, not poisoned, accounting unchanged). Never TypeError or ValueError
for the id: the lookup treats any value whose type is not exactly `str` as not recorded (it
never hashes or compares such a value as a key). The check order of complete / mark is
unchanged, so an invalid final cost (rule E) or an invalid mark state still raises ValueError
first, then a torn ledger refuses REFUSE_LEDGER_TORN and a poisoned instance
REFUSE_UNDURABLE, whatever the id.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import (
    MAX_EMAX,
    MIN_EMIN,
    Context,
    Decimal,
    DivisionByZero,
    Inexact,
    InvalidOperation,
    Overflow,
    Rounded,
    localcontext,
)
from enum import StrEnum
from pathlib import Path
from typing import Final, NoReturn

__all__ = [
    "CAP", "MAX_CALLS", "RATE_CEILING_PER_MINUTE", "REFUSE_CAP", "REFUSE_COUNT",
    "REFUSE_DUPLICATE_ID", "REFUSE_LEDGER_TORN", "REFUSE_LOCK", "REFUSE_NOT_OWNER",
    "REFUSE_NOT_RESERVED", "REFUSE_UNDURABLE",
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
#: A ledger write or fsync failed; the instance is poisoned and the lock retained (durability rule).
REFUSE_UNDURABLE: Final = "undurable"
#: The ledger has an incomplete final record or a malformed line (rule B); operator recovery.
REFUSE_LEDGER_TORN: Final = "ledger_torn"
#: reserve() with an id already recorded in the ledger, in any state (rule D).
REFUSE_DUPLICATE_ID: Final = "duplicate_id"
#: complete() / mark() on an id that is not RESERVED in the instance's view (rule F).
REFUSE_NOT_RESERVED: Final = "not_reserved"
#: complete() / mark() by an instance that does not own the reservation, or whose lock is
#: gone or replaced (rule G).
REFUSE_NOT_OWNER: Final = "not_owner"

#: The record schema's amount grammar (lead decision 2026-12-18).
_AMOUNT_RE: Final = re.compile(r"(0|[1-9][0-9]*)(\.[0-9]+)?")
_TERMINAL_MARKS: Final = frozenset({"INCONCLUSIVE", "UNRESOLVED"})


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


def _valid_amount_value(value: object, *, ceiling: Decimal | None) -> bool:
    if not isinstance(value, Decimal) or not value.is_finite() or value.is_signed():
        return False
    return ceiling is None or value <= ceiling


def _validate_rates(per_minute: object, fixed: object) -> None:
    """C5: a non-empty mapping of finite, non-negative Decimal rates up to the ceiling and a
    finite, non-negative Decimal fixed charge; RatesError otherwise."""
    if not isinstance(per_minute, Mapping) or not per_minute:
        raise RatesError("per-minute rates missing")
    if not _valid_amount_value(fixed, ceiling=None):
        raise RatesError("fixed charge must be a finite, non-negative Decimal")
    for name, rate in per_minute.items():
        if not _valid_amount_value(rate, ceiling=RATE_CEILING_PER_MINUTE):
            raise RatesError(f"rate {name!r} missing, invalid or above the ceiling")


@dataclass(frozen=True)
class Rates:
    """Per-minute component rates and fixed charges (number rental up to release), all Decimal."""

    per_minute: Mapping[str, Decimal | None]
    fixed: Decimal

    @classmethod
    def parse(cls, per_minute: Mapping[str, object], fixed: object) -> Rates:
        """Validate and build; raises RatesError."""
        _validate_rates(per_minute, fixed)
        checked: dict[str, Decimal | None] = {}
        for name, rate in per_minute.items():
            assert isinstance(rate, Decimal)  # validated above
            checked[name] = rate
        assert isinstance(fixed, Decimal)
        return cls(checked, fixed)


@dataclass(frozen=True)
class Reservation:
    reservation_id: str
    state: ReservationState
    worst_case: Decimal
    final_cost: Decimal | None = None


class _BadRecord(ValueError):
    """A ledger line that is not a valid record (rule B)."""


def _is_id(value: object) -> bool:
    """Rule H: exactly a str (no subclass), non-empty, no surrogate code point."""
    return (
        type(value) is str
        and value != ""
        and not any(0xD800 <= ord(c) <= 0xDFFF for c in value)
    )


def _reject_float(text: str) -> NoReturn:
    raise _BadRecord(f"JSON number {text!r} is not an amount")


def _reject_constant(text: str) -> NoReturn:
    raise _BadRecord(f"JSON constant {text!r} is not an amount")


def _amount(value: object) -> Decimal:
    """The amount grammar: a JSON string matching _AMOUNT_RE in full."""
    if type(value) is not str or not _AMOUNT_RE.fullmatch(value):
        raise _BadRecord("amount outside the grammar")
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:  # unreachable for a grammar match; fail closed anyway
        raise _BadRecord("amount") from exc
    if not amount.is_finite() or amount.is_signed():
        raise _BadRecord("amount must be finite and not signed")
    return amount


def _exact_sum(terms: list[Decimal]) -> Decimal:
    """The EXACT sum of finite, non-negative Decimal amounts (reviews 68b10df8 R2, c31db959).

    Never uses the caller's ambient context (its precision, rounding or traps could understate a
    sum or raise) and never a fixed precision (any fixed precision rounds some accepted operand,
    and then either an over-cap total is accepted or an exact-cap total refused). The precision
    is derived from the operands: every term is a multiple of 10**low (the smallest exponent)
    and below 10**(high + 1) (the largest adjusted exponent), so the sum of n terms is a
    multiple of 10**low below n * 10**(high + 1), which fits in high - low + 1 + len(str(n))
    digits. Inexact and Rounded are trapped, so a computation that is not exact raises instead
    of returning a rounded value. The size of the arithmetic is set by the digit positions of
    the configured rates, the fixed charge and the recorded ledger amounts themselves."""
    nonzero = [t for t in terms if t]
    if not nonzero:
        return Decimal(0)
    high = max(t.adjusted() for t in nonzero)
    low = min(int(t.as_tuple().exponent) for t in nonzero)
    exact = Context(prec=high - low + 1 + len(str(len(nonzero))), Emax=MAX_EMAX, Emin=MIN_EMIN,
                    traps=[InvalidOperation, DivisionByZero, Overflow, Inexact, Rounded])
    with localcontext(exact):
        total = nonzero[0]
        for term in nonzero[1:]:
            total += term
        return total


def _render(amount: Decimal) -> str:
    """Writers render amounts with format(d, "f") (the grammar form; str() may give "5E+1")."""
    return format(amount, "f")


def _parse_record(segment: bytes) -> tuple[Reservation, str]:
    """(the record, its raw worst_case string); _BadRecord for anything invalid."""
    try:
        text = segment.decode("utf-8")
        obj = json.loads(text, parse_float=_reject_float, parse_int=_reject_float,
                         parse_constant=_reject_constant)
    except ValueError as exc:  # UnicodeDecodeError and JSONDecodeError are ValueErrors
        raise _BadRecord("not a JSON record") from exc
    if not isinstance(obj, dict):
        raise _BadRecord("not a JSON object")
    rid = obj.get("reservation_id")
    if not _is_id(rid):
        raise _BadRecord("reservation_id")
    assert isinstance(rid, str)
    raw_state = obj.get("state")
    if type(raw_state) is not str or raw_state not in ReservationState.__members__:
        raise _BadRecord("state")
    state = ReservationState(raw_state)
    if "worst_case" not in obj or "final_cost" not in obj:
        raise _BadRecord("worst_case / final_cost key missing")
    raw_worst = obj["worst_case"]
    worst = _amount(raw_worst)
    assert isinstance(raw_worst, str)
    final: Decimal | None = None
    if state == ReservationState.COMPLETED:
        final = _amount(obj["final_cost"])
    elif obj["final_cost"] is not None:
        raise _BadRecord("final_cost on a non-COMPLETED record")
    return Reservation(rid, state, worst, final), raw_worst


def _load(path: Path) -> tuple[dict[str, Reservation], bytes | None]:
    """Rule B: (the reservations of the valid prefix, the raw tail from the first bad or
    incomplete record to end of file, or None when the ledger is intact). Read-only."""
    data = path.read_bytes() if path.exists() else b""
    rows: dict[str, Reservation] = {}
    raw_worst: dict[str, str] = {}
    pos = 0
    while pos < len(data):
        nl = data.find(b"\n", pos)
        if nl < 0:
            return rows, data[pos:]  # incomplete final record
        try:
            record, worst = _parse_record(data[pos:nl])
            prev = rows.get(record.reservation_id)
            if record.state == ReservationState.RESERVED:
                if prev is not None:
                    raise _BadRecord("rule D: a RESERVED record repeats an id")
                raw_worst[record.reservation_id] = worst
            else:
                if prev is None or prev.state != ReservationState.RESERVED:
                    raise _BadRecord("transition without an open RESERVED record")
                if worst != raw_worst[record.reservation_id]:
                    raise _BadRecord("transition worst_case differs from the RESERVED record")
        except _BadRecord:
            return rows, data[pos:]
        rows[record.reservation_id] = record
        pos = nl + 1
    return rows, None


class Budget:
    """Reservation ledger at `ledger_path`, single-call lock at `lock_path`.

    The constructor validates `rates` (RatesError, its only raise) and reloads the ledger
    (restart); a torn ledger is recorded, never repaired (rule B). `write` and `fsync` are the
    persistence port of the module docstring's durability rule (`fsync` also serves the
    directory fsyncs of rule C)."""

    def __init__(
        self,
        ledger_path: Path,
        lock_path: Path,
        rates: Rates,
        *,
        write: Callable[[int, bytes], int] = os.write,
        fsync: Callable[[int], None] = os.fsync,
    ) -> None:
        _validate_rates(rates.per_minute, rates.fixed)
        self._ledger = ledger_path
        self._lock = lock_path
        self._rates = rates
        self._write = write
        self._fsync = fsync
        self._poisoned = False
        #: rule G: id -> (st_dev, st_ino) of the lock this instance created for it
        self._owned: dict[str, tuple[int, int]] = {}
        self._rows, self._tail = _load(ledger_path)

    # ------------------------------------------------------------------ read side

    def worst_case(self) -> Decimal:
        """`WORST_CASE_MINUTES` x the sum of per-minute rates, exactly (`_exact_sum` over
        `WORST_CASE_MINUTES` copies of each rate)."""
        terms: list[Decimal] = []
        for rate in self._rates.per_minute.values():
            assert rate is not None  # validated by the constructor
            terms.extend([rate] * int(WORST_CASE_MINUTES))
        return _exact_sum(terms)

    def bound(self) -> Decimal:
        """Fixed charges plus every recorded reservation, as in C6 (without a new one), exactly
        (`_exact_sum`); raises BudgetRefused(REFUSE_LEDGER_TORN) on a torn ledger (rule B)."""
        self._check_torn()
        terms = [self._rates.fixed]
        for r in self._rows.values():
            if r.state == ReservationState.COMPLETED and r.final_cost is not None:
                terms.append(max(r.worst_case, r.final_cost))
            else:
                terms.append(r.worst_case)
        return _exact_sum(terms)

    def _over_cap(self) -> bool:
        """C6: the bound plus the new reservation's worst case exceeds CAP, compared exactly
        (Decimal comparison is exact in every context)."""
        return _exact_sum([self.bound(), self.worst_case()]) > CAP

    def reservations(self) -> list[Reservation]:
        """Recorded reservations; on a torn ledger only those of the complete valid records
        before the first bad one (rule B, read-only)."""
        return list(self._rows.values())

    @property
    def torn_tail(self) -> bytes | None:
        """Raw ledger bytes from the first bad or incomplete record to end of file; None when
        the ledger is intact (rule B, read-only)."""
        return self._tail

    # ------------------------------------------------------------------ write side

    def reserve(self, reservation_id: str) -> Reservation:
        """Take the lock, fsync the directory (rule C), write + fsync the RESERVED line, then
        return; raises ValueError for an id that is not exactly a str (non-str or str
        subclass), is empty, or contains a surrogate code point, before anything else (rule H);
        then BudgetRefused (REFUSE_LEDGER_TORN, rule B; then a poisoned
        instance's REFUSE_UNDURABLE; then REFUSE_DUPLICATE_ID for an already recorded id,
        rule D, before the lock; under the lock, on a re-read of the ledger file,
        REFUSE_LEDGER_TORN / REFUSE_DUPLICATE_ID with the own lock removed, rule D stale views;
        REFUSE_UNDURABLE on a persistence failure or short write: lock retained, instance
        poisoned)."""
        if not _is_id(reservation_id):
            raise ValueError(
                "reservation id must be exactly a non-empty str without surrogate code points"
            )
        rid = reservation_id
        self._check_torn()
        self._check_poison()
        if rid in self._rows:  # rule D on the instance's view, before the lock
            raise BudgetRefused(REFUSE_DUPLICATE_ID)
        try:
            fd = os.open(self._lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            raise BudgetRefused(REFUSE_LOCK) from None
        try:
            st = os.fstat(fd)
        finally:
            os.close(fd)
        identity = (st.st_dev, st.st_ino)
        try:
            # rule D stale views: decide on a re-read of the file under the lock
            self._rows, self._tail = _load(self._ledger)
            self._check_torn()
            if rid in self._rows:
                raise BudgetRefused(REFUSE_DUPLICATE_ID)
            if len(self._rows) >= MAX_CALLS:
                raise BudgetRefused(REFUSE_COUNT)
            if self._over_cap():
                raise BudgetRefused(REFUSE_CAP)
        except BaseException:
            os.unlink(self._lock)
            raise
        reservation = Reservation(rid, ReservationState.RESERVED, self.worst_case())
        try:
            self._append(reservation, lock_created=True)
        except OSError as exc:
            self._fail(reservation, exc)
        self._rows[rid] = reservation
        self._owned[rid] = identity
        return reservation

    def complete(self, reservation_id: str, final_cost: Decimal) -> None:
        """RESERVED -> COMPLETED with a final Decimal cost: write + fsync, then release the lock
        (ValueError for an invalid final_cost before anything else, rule E; then
        REFUSE_LEDGER_TORN, rule B; then a poisoned instance's REFUSE_UNDURABLE; then
        REFUSE_NOT_RESERVED for an id not RESERVED in the view, whatever its value or type,
        rule F / rule H; then REFUSE_NOT_OWNER
        unless this instance reserved the id and the lock keeps its identity, rule G;
        REFUSE_UNDURABLE on a persistence failure or short write: lock retained, instance
        poisoned)."""
        if (
            type(final_cost) is not Decimal
            or not final_cost.is_finite()
            or final_cost.is_signed()
            or not _AMOUNT_RE.fullmatch(_render(final_cost))
        ):
            raise ValueError("final cost must be a finite, not signed Decimal")
        self._finish(reservation_id, ReservationState.COMPLETED, final_cost)

    def mark(self, reservation_id: str, state: ReservationState) -> None:
        """RESERVED -> INCONCLUSIVE or UNRESOLVED: write + fsync, then release the lock
        (ValueError for any other state first, rule F; then REFUSE_LEDGER_TORN, rule B; then a
        poisoned instance's REFUSE_UNDURABLE; then REFUSE_NOT_RESERVED for an id not RESERVED
        in the view, whatever its value or type, rule F / rule H; then REFUSE_NOT_OWNER unless
        this instance reserved the id and the lock keeps its identity, rule G;
        REFUSE_UNDURABLE on a persistence failure or short write: lock retained, instance
        poisoned)."""
        if not isinstance(state, ReservationState) or state.value not in _TERMINAL_MARKS:
            raise ValueError("mark state must be INCONCLUSIVE or UNRESOLVED")
        self._finish(reservation_id, state, None)

    # ------------------------------------------------------------------ internals

    def _check_torn(self) -> None:
        if self._tail is not None:
            raise BudgetRefused(REFUSE_LEDGER_TORN)

    def _check_poison(self) -> None:
        if self._poisoned:
            raise BudgetRefused(REFUSE_UNDURABLE)

    def _lookup(self, reservation_id: object) -> Reservation | None:
        """Rules F / H: a value whose type is not exactly str is never a recorded id; it is
        never hashed or compared as a key."""
        if type(reservation_id) is not str:
            return None
        return self._rows.get(reservation_id)

    def _finish(self, reservation_id: object, state: ReservationState,
                final_cost: Decimal | None) -> None:
        self._check_torn()
        self._check_poison()
        old = self._lookup(reservation_id)
        if old is None or old.state != ReservationState.RESERVED:
            raise BudgetRefused(REFUSE_NOT_RESERVED)
        rid = old.reservation_id
        self._check_owner(rid)
        new = Reservation(rid, state, old.worst_case, final_cost)
        try:
            self._append(new, lock_created=False)
        except OSError as exc:
            self._fail(new, exc)
        self._rows[rid] = new
        del self._owned[rid]  # rule G: ownership ends with the durable transition
        os.unlink(self._lock)

    def _check_owner(self, rid: str) -> None:
        """Rule G: this instance reserved rid AND the lock file still has that identity."""
        identity = self._owned.get(rid)
        if identity is not None:
            try:
                st = os.stat(self._lock)
            except FileNotFoundError:
                pass
            else:
                if (st.st_dev, st.st_ino) == identity:
                    return
        raise BudgetRefused(REFUSE_NOT_OWNER)

    def _sync_dir(self, path: Path) -> None:
        """Rule C: fsync(dir_fd) through the seam on os.open(directory, O_RDONLY)."""
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            self._fsync(dir_fd)
        finally:
            os.close(dir_fd)

    def _append(self, reservation: Reservation, *, lock_created: bool) -> None:
        """One write of the full line, then fsync of the ledger fd; directory fsyncs for every
        entry created in this operation precede the write (rule C). Raises OSError on any
        failure, a short write included (rule A: never retried)."""
        line = (json.dumps({
            "reservation_id": reservation.reservation_id,
            "state": reservation.state.value,
            "worst_case": _render(reservation.worst_case),
            "final_cost": (None if reservation.final_cost is None
                           else _render(reservation.final_cost)),
        }) + "\n").encode("utf-8")
        pending: list[Path] = [self._lock] if lock_created else []
        try:
            fd = os.open(self._ledger, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            fd = os.open(self._ledger, os.O_WRONLY | os.O_APPEND)
        else:
            pending.append(self._ledger)
        try:
            synced: set[Path] = set()
            for path in pending:
                if path.parent not in synced:
                    self._sync_dir(path)
                    synced.add(path.parent)
            written = self._write(fd, line)
            if written != len(line):
                raise OSError(f"short ledger write: {written} of {len(line)} bytes")
            self._fsync(fd)
        finally:
            os.close(fd)

    def _fail(self, conservative: Reservation, exc: OSError) -> NoReturn:
        """Durability rule: poison, keep the lock, count the failed operation conservatively."""
        self._poisoned = True
        self._rows[conservative.reservation_id] = conservative
        raise BudgetRefused(REFUSE_UNDURABLE, str(exc)) from exc
