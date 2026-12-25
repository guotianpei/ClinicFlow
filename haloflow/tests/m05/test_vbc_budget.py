"""VBC P1a red: the call budget (design v1r3 section C6, rows C1-C6). No database.

Every case uses its own tmp_path ledger and lock file. Amounts are Decimal literals chosen so
float arithmetic would give a different answer (C6).

C1  Ten reservations (each completed) are accepted far below the cap; the 11th is refused with
    reason max_calls, also after a restart, and no 11th row is written. Every state counts.
    Red: SCAFFOLDING (Budget / Rates.parse raise NotImplementedError).
C2  After a restart, RESERVED and UNRESOLVED (and INCONCLUSIVE) reservations count at worst
    case and a COMPLETED one at max(final, worst); the reloaded bound is exact; a reservation
    that would cross the cap after restart is refused with reason cap.
    Red: SCAFFOLDING.
C3  Two Budget instances over the same files race through a threading.Barrier: exactly one
    reservation, the other refused with reason lock. Sequentially, a second reservation while
    one is RESERVED is refused (also after a restart); after completion the next is accepted.
    Red: SCAFFOLDING.
C4  Fixed 5.00 + 10 x 4.50 = 50.00 exactly: the 10th is accepted. Fixed 5.01 makes the 10th
    50.01: refused with reason cap, not recorded, lock not left held.
    Red: SCAFFOLDING.
C5  Rates.parse and Budget refuse missing (empty map, None value), negative, NaN, sNaN,
    Infinity, -Infinity, float, string, above-ceiling and absurd rates, and a missing,
    negative, non-finite or float fixed charge. The ceiling itself is accepted.
    Red: SCAFFOLDING.
C6  300 s = 5 min; the worst case of 0.1 + 0.2 per minute is exactly Decimal("1.5") (float
    gives 1.5000000000000002); bounds are Decimal; the ledger holds no JSON float; a float
    final cost is refused.
    Red: the constants test passes; the rest SCAFFOLDING.
C7  v1r29 (Codex 68b10df8 R2): the cap decision is exact whatever the caller's Decimal
    context (precision, rounding, traps): a mathematically over-cap total is refused "cap"
    (default precision with a 1E-27 excess; 50.10 at precision 2; 50.005 at precision 3
    with ROUND_FLOOR or a trapped Inexact), exactly the cap is accepted, and bound() and
    worst_case() are exact; accumulated reservations and a reload stay exact at precision 3.
    Red: SCAFFOLDING.
C7b v1r30 (Codex c31db959 R2): the cap boundary is exact for operands wider than any fixed
    internal precision (scales 1E-110, 1E-1000, 1E-3000): exactly 50 is accepted and
    50 + 1E-k refused, by an independent Fraction oracle, under default and precision-2
    ambient contexts; an exact-cap total reached through accumulation and reload is accepted
    and the next is refused. Red: SCAFFOLDING.
C6d Durability (review F1 on d9d47dc; the durability rule in vbc_budget's module docstring).
    The ledger `write` and `fsync` seams are injected (IORecorder); the lock file is observed on
    the filesystem at every write and fsync. reserve: lock created < write(full RESERVED line)
    < fsync(ledger fd, the line on disk) < return. complete (final above the worst case) and
    mark: write(transition) < fsync < lock unlink; a reload counts the durable final exactly.
    A write or fsync failure in reserve / complete / mark: BudgetRefused("undurable"), no
    Reservation, lock retained, the instance poisoned (later reserve / complete / mark refused
    "undurable" with no write or fsync), in-memory bound conservative (worst case; max(final,
    worst) for complete), and a new instance refuses "lock" and reloads whatever reached disk.
    Rule A (F1 on fbf41a4): a short write (IORecorder.short = 0 or 12, a REAL partial write)
    in reserve / complete (0.73 above worst) / mark is that same failure: one write, no retry,
    no fsync, prior bytes kept as a prefix; restart: short0 -> "lock", short12 -> torn.
    Rule B: a torn ledger (incomplete final record or malformed line; with and without a lock
    file) -> the constructor succeeds, reserve / complete / mark / bound refuse "ledger_torn"
    with no I/O and no lock change, reservations() is the valid prefix, torn_tail the exact bad
    bytes, the file unchanged. Rule C: directory fsync after the lock / ledger creation and
    before the first write (fresh and existing ledger); a directory fsync failure is undurable.
    Record schema (F1 on ee0aab8): a syntactically valid JSON line with an invalid amount
    (negative incl. "-0", NaN / sNaN / +-Infinity, a JSON number, bool, null, array, object,
    non-decimal string, missing) or an invalid final_cost / state pairing is malformed: the
    same rule B assertions, with and without the lock; finite non-negative amounts ("0",
    "0.00", "12.345") are an intact control with an exact bound.
    Amount grammar (lead 2026-12-18): strings Decimal would parse but the grammar refuses
    (" 1", "1_000", "1E+2", "+0.5", "01.5", "1.", ".5") as a RESERVED worst_case or a COMPLETED
    final_cost are malformed; writers render with format(d, "f") (worst case 5E+1 -> "50",
    final 7.3E-1 -> "0.73"). Transition records: a transition for an unknown id or before its
    RESERVED record, a second transition, or a worst_case string differing from the RESERVED
    record's ("0.60", "0.5" vs "0.50") is malformed. Rule E: complete() with a final cost of
    Decimal("-0.01"), NaN, Infinity, -0 or a float raises ValueError before any I/O; the lock,
    ledger and instance are unchanged and a valid complete then succeeds.
    Red: SCAFFOLDING.
C1d Reservation identity (rule D, F2 on ee0aab8): reserve() with an id already recorded in any
    state (COMPLETED, INCONCLUSIVE, UNRESOLVED; same instance and after a restart; the active
    RESERVED one with its lock held) refuses "duplicate_id" with no write / fsync, no lock
    created or removed, bound and reservations unchanged; a fresh id then succeeds; at the
    ten/eleven boundary a fresh 11th refuses max_calls and a reused id refuses duplicate_id;
    eleven reserve/complete cycles of one id (Codex's counterexample) stop at the 2nd reserve;
    a ledger with a second RESERVED record for one id reloads as torn. Stale views (lead
    2026-12-18): an instance loaded before another instance recorded the id refuses
    duplicate_id with no write and no lock left; when the other instance records the id (or
    tears the ledger) between the in-view check and the lock creation, the under-lock re-read
    refuses duplicate_id (or ledger_torn) and removes the lock it created.
    Red: SCAFFOLDING.
C6f Rule F (lead 2026-12-18): complete / mark on an unknown id or on a COMPLETED, INCONCLUSIVE
    or UNRESOLVED id (same instance; for complete also after a restart) while another
    reservation holds the lock refuses "not_reserved" with no write / fsync, no lock open or
    removal, ledger bytes, bound and reservations unchanged, the instance not poisoned (the
    active reservation then completes and a fresh id reserves). mark with RESERVED or
    COMPLETED raises ValueError before any I/O. Order: rule E's ValueError precedes the torn
    and the poison checks (a torn ledger or a poisoned instance + an invalid final cost ->
    ValueError, then a valid final cost -> ledger_torn / undurable).
    Red: SCAFFOLDING.
C6g Rule G (lead 2026-12-18, review F1 on e4bf2cf): completion authority is the instance's own
    successful reserve plus the lock file still carrying the identity it created. For complete
    (0.20), mark(INCONCLUSIVE) and mark(UNRESOLVED): B loaded on A's files refuses "not_owner"
    for A's still-RESERVED "a", for a stale RESERVED view after A finished "a", and for that
    stale view while A's newer "second" holds the lock - no write / fsync by B, no lock event,
    ledger bytes and lock identity (inode, mtime, bytes) unchanged, B not poisoned, a fresh
    reserve refused "lock" while A's lock is held; A (the owner) then finishes durably and a
    fresh reserve succeeds. After A's persistence failure (write -> not_owner, fsync -> the
    COMPLETED line is on disk -> not_reserved, short12 -> ledger_torn), a new instance can
    neither finish "a" nor reserve ("lock" / "ledger_torn"), with no I/O and the lock untouched.
    A lock replaced (other inode) or removed under the owner: the owner's complete / mark
    refuses "not_owner" without writing, without touching the new lock, without creating one.
    Control: B exists but does nothing, A finishes durably, B then reserves.
    Red: SCAFFOLDING.
C1h Rule H (lead 2026-12-19, review F1 on 087ffdd and F1 on b500fd4): reserve() with "", None, 0,
    True, b"r1", ["r1"], {"r1": 1}, or a str containing a surrogate code point (lone high
    "a\\ud800b", lone low "a\\udc00b", reversed pair "\\ude00\\ud83d", adjacent pair
    "\\ud83d\\ude00", that pair inside text) raises ValueError with no write / fsync, no lock open
    or removal, ledger bytes, lock identity, bound and reservations unchanged, not poisoned - both
    when the lock is free (a valid reserve then succeeds and reloads intact) and while another
    reservation holds it (ValueError, not "lock"; the holder then completes). Order: ValueError
    before ledger_torn (torn ledger), undurable (poisoned instance) and max_calls (ten recorded),
    each followed by the valid-id refusal it pins. Round trip: ids " ", " r 1 ", non-ASCII, the
    scalar emoji U+1F600 alone and inside text, U+D7FF / U+E000 (the scalars next to the surrogate
    block), quote and backslash, newline, tab, NUL and U+2028 reserve, complete and reload with
    torn_tail None, the identical id (equal str and length), one physical line per record, and the
    id is then a duplicate. Adjacent pair vs scalar: with U+1F600 recorded,
    reserve("\\ud83d\\ude00") is ValueError (not duplicate_id), before and after a restart, with no
    I/O; on an empty ledger the refused pair records nothing and the scalar then reserves, completes
    and reloads as the one-code-point id. Record schema: a ledger line whose id decodes to a lone /
    reversed surrogate, or holds raw surrogate bytes (invalid UTF-8), is malformed (rule B, with and
    without the lock); a line with the escaped pair is intact and is the scalar id. complete /
    mark (lead 2026-12-19, F1 on 53d5da6): every BAD_IDS value, unhashable list / dict included,
    refuses "not_reserved" (never TypeError / ValueError) for complete, mark(INCONCLUSIVE) and
    mark(UNRESOLVED) with no I/O, no lock event and nothing changed, the owner then finishing;
    order kept: invalid final cost / mark state -> ValueError, torn ledger -> ledger_torn,
    poisoned -> undurable, whatever the id. Exact str only (lead 2026-12-19, F1 on 9fe3bcb):
    BAD_IDS also holds a hashable and an unhashable str subclass, both with the content "r1"
    (the lock holder / the RESERVED id): reserve raises ValueError (not duplicate_id, not
    TypeError) and complete / mark refuse not_reserved (r1 untouched, then finished by its owner
    with the ordinary str); accepted ids are returned and reloaded as exact str.
    Red: SCAFFOLDING.
"""

from __future__ import annotations

import decimal
import functools
import json
import os
import stat
import threading
from collections.abc import Callable
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

from haloflow.m05 import vbc_budget
from haloflow.m05.vbc_budget import (
    Budget,
    BudgetRefused,
    Rates,
    RatesError,
    ReservationState,
)

CAP = Decimal("50.00")


def _paths(tmp_path: Path) -> tuple[Path, Path]:
    return tmp_path / "reservations.jsonl", tmp_path / "call.lock"


def _rates(per_minute: dict[str, Decimal], fixed: str) -> Rates:
    return Rates.parse(per_minute, Decimal(fixed))


def _budget(tmp_path: Path, rates: Rates) -> Budget:
    ledger, lock = _paths(tmp_path)
    return Budget(ledger, lock, rates)


def _ledger_lines(tmp_path: Path) -> list[str]:
    ledger, _ = _paths(tmp_path)
    return [ln for ln in ledger.read_text(encoding="utf-8").splitlines() if ln.strip()]


# ---------------------------------------------------------------- C1


def test_c1_eleventh_reservation_refused(tmp_path: Path) -> None:
    rates = _rates({"platform": Decimal("0.10")}, "1.00")  # worst case 0.50; 10 calls -> 6.00
    b = _budget(tmp_path, rates)
    for i in range(10):
        b.reserve(f"r{i}")
        b.complete(f"r{i}", Decimal("0.01"))
    assert len(b.reservations()) == 10
    assert b.bound() == Decimal("6.00")
    lines_before = _ledger_lines(tmp_path)
    with pytest.raises(BudgetRefused) as exc:
        b.reserve("r10")
    assert exc.value.reason == "max_calls"
    assert _ledger_lines(tmp_path) == lines_before
    restarted = _budget(tmp_path, rates)
    with pytest.raises(BudgetRefused) as exc2:
        restarted.reserve("r10")
    assert exc2.value.reason == "max_calls"
    assert len(restarted.reservations()) == 10


def test_c1_every_state_counts_toward_the_maximum(tmp_path: Path) -> None:
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b = _budget(tmp_path, rates)
    finals = [ReservationState.INCONCLUSIVE, ReservationState.UNRESOLVED]
    for i in range(10):
        b.reserve(f"r{i}")
        if i % 3 == 0:
            b.complete(f"r{i}", Decimal("0.01"))
        else:
            b.mark(f"r{i}", finals[i % 2])
    with pytest.raises(BudgetRefused) as exc:
        b.reserve("r10")
    assert exc.value.reason == "max_calls"


# ---------------------------------------------------------------- C2


def test_c2_restart_counts_reserved_and_unresolved_at_worst_case(tmp_path: Path) -> None:
    rates = _rates({"platform": Decimal("0.50"), "voice": Decimal("0.40")}, "5.00")  # worst 4.50
    b = _budget(tmp_path, rates)
    b.reserve("done-low")
    b.complete("done-low", Decimal("1.25"))  # counts at worst 4.50
    b.reserve("done-high")
    b.complete("done-high", Decimal("6.10"))  # counts at final 6.10
    b.reserve("inconclusive")
    b.mark("inconclusive", ReservationState.INCONCLUSIVE)
    b.reserve("unresolved")
    b.mark("unresolved", ReservationState.UNRESOLVED)
    b.reserve("open")  # left RESERVED, as at a crash
    expected = Decimal("5.00") + Decimal("4.50") + Decimal("6.10") + 3 * Decimal("4.50")
    assert b.bound() == expected  # 29.10

    restarted = _budget(tmp_path, rates)
    states = {r.reservation_id: r.state for r in restarted.reservations()}
    assert states == {
        "done-low": ReservationState.COMPLETED,
        "done-high": ReservationState.COMPLETED,
        "inconclusive": ReservationState.INCONCLUSIVE,
        "unresolved": ReservationState.UNRESOLVED,
        "open": ReservationState.RESERVED,
    }
    assert restarted.bound() == expected
    assert isinstance(restarted.bound(), Decimal)


def test_c2_restart_worst_case_refuses_a_reservation_that_would_cross_the_cap(
    tmp_path: Path,
) -> None:
    # worst case 12.00; fixed 2.00. Three UNRESOLVED: 2 + 36 = 38.00; a 4th -> 50.00 (allowed);
    # one more UNRESOLVED then a 5th -> 62.00 (refused for cap, not count).
    rates = _rates({"platform": Decimal("2.40")}, "2.00")
    b = _budget(tmp_path, rates)
    for i in range(3):
        b.reserve(f"u{i}")
        b.mark(f"u{i}", ReservationState.UNRESOLVED)
    restarted = _budget(tmp_path, rates)
    assert restarted.bound() == Decimal("38.00")
    restarted.reserve("u3")
    restarted.mark("u3", ReservationState.UNRESOLVED)
    again = _budget(tmp_path, rates)
    assert again.bound() == CAP
    with pytest.raises(BudgetRefused) as exc:
        again.reserve("u4")
    assert exc.value.reason == "cap"


# ---------------------------------------------------------------- C3


def test_c3_concurrent_reservation_refused_by_the_lock(tmp_path: Path) -> None:
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    a = _budget(tmp_path, rates)
    b = _budget(tmp_path, rates)
    barrier = threading.Barrier(2)
    outcomes: dict[str, object] = {}

    def attempt(name: str, budget: Budget) -> None:
        barrier.wait(timeout=10)
        try:
            budget.reserve(name)
            outcomes[name] = "reserved"
        except BudgetRefused as e:
            outcomes[name] = e.reason
        except BaseException as e:  # surfaced below, never swallowed
            outcomes[name] = e

    threads = [threading.Thread(target=attempt, args=(n, x)) for n, x in (("a", a), ("b", b))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    for v in outcomes.values():
        if isinstance(v, BaseException):
            raise v
    assert sorted(map(str, outcomes.values())) == ["lock", "reserved"], outcomes
    reserved = _budget(tmp_path, rates).reservations()
    assert len(reserved) == 1
    assert reserved[0].state == ReservationState.RESERVED


def test_c3_second_reservation_while_one_is_reserved_refused(tmp_path: Path) -> None:
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b = _budget(tmp_path, rates)
    b.reserve("first")
    _, lock = _paths(tmp_path)
    assert lock.exists(), "the exclusive lock file must exist while a reservation is RESERVED"
    with pytest.raises(BudgetRefused) as exc:
        b.reserve("second")
    assert exc.value.reason == "lock"
    restarted = _budget(tmp_path, rates)
    with pytest.raises(BudgetRefused) as exc2:
        restarted.reserve("second")
    assert exc2.value.reason == "lock"
    b.complete("first", Decimal("0.20"))
    assert not lock.exists()
    b.reserve("second")
    assert [r.reservation_id for r in b.reservations()] == ["first", "second"]


# ---------------------------------------------------------------- C4


def test_c4_exactly_the_cap_is_accepted(tmp_path: Path) -> None:
    rates = _rates({"platform": Decimal("0.50"), "voice": Decimal("0.40")}, "5.00")  # 4.50 each
    b = _budget(tmp_path, rates)
    for i in range(9):
        b.reserve(f"r{i}")
        b.complete(f"r{i}", Decimal("0.00"))
    assert b.bound() == Decimal("45.50")
    r = b.reserve("r9")  # 45.50 + 4.50 = 50.00 exactly
    assert r.state == ReservationState.RESERVED
    assert b.bound() == CAP


def test_c4_one_cent_over_the_cap_is_refused(tmp_path: Path) -> None:
    rates = _rates({"platform": Decimal("0.50"), "voice": Decimal("0.40")}, "5.01")
    b = _budget(tmp_path, rates)
    for i in range(9):
        b.reserve(f"r{i}")
        b.complete(f"r{i}", Decimal("0.00"))
    assert b.bound() == Decimal("45.51")
    lines_before = _ledger_lines(tmp_path)
    with pytest.raises(BudgetRefused) as exc:
        b.reserve("r9")  # 50.01
    assert exc.value.reason == "cap"
    assert _ledger_lines(tmp_path) == lines_before
    _, lock = _paths(tmp_path)
    assert not lock.exists(), "a refused reservation must not leave the lock held"


# ---------------------------------------------------------------- C5

BAD_RATES: list[tuple[str, dict[str, object], object]] = [
    ("empty", {}, Decimal("1.00")),
    ("none-value", {"platform": None}, Decimal("1.00")),
    ("negative", {"platform": Decimal("-0.01")}, Decimal("1.00")),
    ("nan", {"platform": Decimal("NaN")}, Decimal("1.00")),
    ("snan", {"platform": Decimal("sNaN")}, Decimal("1.00")),
    ("infinity", {"platform": Decimal("Infinity")}, Decimal("1.00")),
    ("neg-infinity", {"platform": Decimal("-Infinity")}, Decimal("1.00")),
    ("float", {"platform": 0.10}, Decimal("1.00")),
    ("string", {"platform": "0.10"}, Decimal("1.00")),
    ("absurd", {"platform": Decimal("1000000")}, Decimal("1.00")),
    ("just-over-ceiling", {"platform": Decimal("10.01")}, Decimal("1.00")),
    ("fixed-negative", {"platform": Decimal("0.10")}, Decimal("-1.00")),
    ("fixed-nan", {"platform": Decimal("0.10")}, Decimal("NaN")),
    ("fixed-infinity", {"platform": Decimal("0.10")}, Decimal("Infinity")),
    ("fixed-float", {"platform": Decimal("0.10")}, 1.0),
    ("fixed-missing", {"platform": Decimal("0.10")}, None),
]


@pytest.mark.parametrize("case", BAD_RATES, ids=lambda c: c[0])
def test_c5_invalid_rates_refused_by_parse(case: tuple[str, dict[str, object], object]) -> None:
    _, per_minute, fixed = case
    with pytest.raises(RatesError):
        Rates.parse(per_minute, fixed)


@pytest.mark.parametrize("case", BAD_RATES, ids=lambda c: c[0])
def test_c5_invalid_rates_refused_by_budget(
    tmp_path: Path, case: tuple[str, dict[str, object], object]
) -> None:
    """A Rates built directly (bypassing parse) is still refused, and nothing is written."""
    _, per_minute, fixed = case
    raw = Rates(per_minute=per_minute, fixed=fixed)  # type: ignore[arg-type]
    ledger, lock = _paths(tmp_path)
    with pytest.raises(RatesError):
        Budget(ledger, lock, raw)
    assert not ledger.exists() or ledger.read_text(encoding="utf-8") == ""
    assert not lock.exists()


def test_c5_ceiling_itself_is_accepted() -> None:
    r = Rates.parse({"platform": Decimal("10.00")}, Decimal("0"))
    assert r.per_minute["platform"] == Decimal("10.00")


# ---------------------------------------------------------------- C6


def test_c6_unit_constants() -> None:
    """Passes at red (constants are real in the skeleton)."""
    assert vbc_budget.WORST_CASE_SECONDS == 300
    assert Decimal(vbc_budget.WORST_CASE_SECONDS) / 60 == vbc_budget.WORST_CASE_MINUTES
    assert vbc_budget.CAP == CAP
    assert vbc_budget.MAX_CALLS == 10
    assert vbc_budget.REFUSE_DUPLICATE_ID == "duplicate_id"
    assert vbc_budget.REFUSE_NOT_RESERVED == "not_reserved"
    assert "REFUSE_NOT_RESERVED" in vbc_budget.__all__
    assert vbc_budget.REFUSE_NOT_OWNER == "not_owner"
    assert "REFUSE_NOT_OWNER" in vbc_budget.__all__


def test_c6_worst_case_is_exact_decimal(tmp_path: Path) -> None:
    rates = _rates({"model": Decimal("0.1"), "voice": Decimal("0.2")}, "0.7")
    b = _budget(tmp_path, rates)
    wc = b.worst_case()
    assert isinstance(wc, Decimal)
    assert wc == Decimal("1.5")
    assert b.bound() == Decimal("0.7")
    r = b.reserve("r0")
    assert r.worst_case == Decimal("1.5")
    assert b.bound() == Decimal("2.2")
    assert isinstance(b.bound(), Decimal)


def test_c6_ledger_holds_no_json_float(tmp_path: Path) -> None:
    rates = _rates({"model": Decimal("0.1"), "voice": Decimal("0.2")}, "0.7")
    b = _budget(tmp_path, rates)
    b.reserve("r0")
    b.complete("r0", Decimal("0.30"))
    b.reserve("r1")
    b.mark("r1", ReservationState.UNRESOLVED)

    def no_float(text: str) -> Decimal:
        raise AssertionError(f"JSON float in the reservation ledger: {text}")

    lines = _ledger_lines(tmp_path)
    assert lines, "the reservation ledger is empty"
    for ln in lines:
        json.loads(ln, parse_float=no_float)
    restarted = _budget(tmp_path, rates)
    assert restarted.bound() == Decimal("0.7") + Decimal("1.5") + Decimal("1.5")


def test_c6_final_cost_must_be_decimal(tmp_path: Path) -> None:
    rates = _rates({"model": Decimal("0.1")}, "0")
    b = _budget(tmp_path, rates)
    b.reserve("r0")
    with pytest.raises(ValueError):  # rule E: ValueError for every invalid final cost
        b.complete("r0", 0.3)  # type: ignore[arg-type]


# ---------------------------------------------------------------- C6d (durability, F1)

UNDURABLE = "undurable"


class IORecorder:
    """Injected `write` / `fsync` (the persistence port). Both perform the real os call and
    record an event; `fail = "write"` raises an injected OSError instead of writing,
    `fail = "fsync"` raises instead of fsyncing the LEDGER fd (the bytes were already written),
    `fail = "dirfsync"` raises instead of fsyncing the ledger's parent DIRECTORY fd (rule C).
    `short = k` makes the NEXT write a real partial write: os.write of the first k bytes only,
    returning k (k = 0 writes nothing and returns 0); it applies once, so a retry of the rest
    would succeed and be observable. Every call, failed or not, is recorded, so "no further
    write or fsync" is observable.

    Events: ("write", data, lock_exists, fd_is_ledger) and
    ("fsync", ledger_bytes_at_fsync, lock_exists, fd_is_ledger, kind, ledger_exists) where
    kind is "ledger", "dir" (the ledger's parent directory: fstat S_ISDIR and the same inode),
    "other-dir" or "other"; `mark(label)` adds (label,)."""

    def __init__(self, ledger: Path, lock: Path) -> None:
        self.ledger = ledger
        self.lock = lock
        self.fail: str | None = None
        self.short: int | None = None
        self.events: list[tuple[object, ...]] = []

    def _is_ledger(self, fd: int) -> bool:
        st = os.fstat(fd)
        try:
            lt = self.ledger.stat()
        except FileNotFoundError:
            return False
        return (st.st_dev, st.st_ino) == (lt.st_dev, lt.st_ino)

    def _kind(self, fd: int) -> str:
        st = os.fstat(fd)
        if stat.S_ISDIR(st.st_mode):
            dt = self.ledger.parent.stat()
            return "dir" if (st.st_dev, st.st_ino) == (dt.st_dev, dt.st_ino) else "other-dir"
        return "ledger" if self._is_ledger(fd) else "other"

    def write(self, fd: int, data: bytes) -> int:
        self.events.append(("write", bytes(data), self.lock.exists(), self._is_ledger(fd)))
        if self.fail == "write":
            raise OSError(5, "injected ledger write failure")
        if self.short is not None:
            k, self.short = self.short, None
            written = os.write(fd, bytes(data)[:k])  # a REAL partial write
            assert written == k
            return k
        return os.write(fd, data)

    def fsync(self, fd: int) -> None:
        on_disk = self.ledger.read_bytes() if self.ledger.exists() else b""
        kind = self._kind(fd)
        self.events.append(
            ("fsync", on_disk, self.lock.exists(), self._is_ledger(fd), kind, self.ledger.exists())
        )
        if self.fail == "fsync" and kind == "ledger":
            raise OSError(5, "injected ledger fsync failure")
        if self.fail == "dirfsync" and kind == "dir":
            raise OSError(5, "injected directory fsync failure")
        os.fsync(fd)

    def mark(self, label: str) -> None:
        self.events.append((label,))

    def io_calls(self) -> int:
        return sum(1 for e in self.events if e[0] in ("write", "fsync"))


def _io_budget(tmp_path: Path, rates: Rates) -> tuple[Budget, IORecorder]:
    ledger, lock = _paths(tmp_path)
    io = IORecorder(ledger, lock)
    return Budget(ledger, lock, rates, write=io.write, fsync=io.fsync), io


def _line(data: object) -> dict[str, object]:
    """`data` is exactly one full JSONL line (one object, one trailing newline)."""
    assert isinstance(data, bytes)
    assert data.endswith(b"\n") and data.count(b"\n") == 1, data
    obj = json.loads(data.decode("utf-8"))
    assert isinstance(obj, dict)
    return obj


def _assert_write_fsync_order(
    events: list[tuple[object, ...]],
    rid: str,
    state: str,
    *,
    lock_at_fsync: bool = True,
    dir_sync: str = "none",
) -> None:
    """Exactly one write (the full `state` line for `rid`, lock held, on the ledger fd) followed
    by exactly one fsync of the ledger fd whose on-disk bytes already end with that line, with
    the lock still held; nothing persisted after that fsync before the operation returned.

    Directory fsyncs (rule C): no fsync on any fd other than the ledger and its parent
    directory; no directory fsync at or after the write. `dir_sync="none"`: no directory fsync
    at all (complete / mark; the unlink is not directory-fsynced). `"lock"`: at least one
    directory fsync before the write, the last one after the lock file was created.
    `"lock+ledger"`: as "lock", and the last one also after the ledger file was created."""
    calls = [e for e in events if e[0] in ("write", "fsync")]
    for e in calls:
        if e[0] == "fsync":
            assert e[4] in ("ledger", "dir"), f"fsync on an unexpected fd: {e}"
    ledger_calls = [(i, e) for i, e in enumerate(calls) if e[0] == "write" or e[4] == "ledger"]
    assert [e[0] for _, e in ledger_calls] == ["write", "fsync"], events
    (wi, w), (_, f) = ledger_calls
    dirs_before = [e for e in calls[:wi] if e[0] == "fsync" and e[4] == "dir"]
    dirs_after = [e for e in calls[wi:] if e[0] == "fsync" and e[4] == "dir"]
    assert not dirs_after, "a directory fsync ran at or after the ledger write"
    if dir_sync == "none":
        assert not dirs_before, "unexpected directory fsync"
    else:
        assert dirs_before, "no directory fsync before the first ledger write (rule C)"
        assert dirs_before[-1][2] is True, "the directory fsync ran before the lock was created"
        if dir_sync == "lock+ledger":
            assert dirs_before[-1][5] is True, (
                "the directory fsync ran before the ledger file was created"
            )
    line = _line(w[1])
    assert (line["reservation_id"], line["state"]) == (rid, state), line
    assert w[2] is True, "the ledger line was written before the lock file existed"
    assert w[3] is True, "the line was not written to the ledger fd"
    assert f[3] is True, "the fsync was not on the ledger fd"
    assert isinstance(f[1], bytes) and isinstance(w[1], bytes)
    assert f[1].endswith(w[1]), "fsync ran before the line was written"
    assert f[2] is lock_at_fsync, "the lock file state at fsync is wrong"
    assert events[-1] == ("returned",), "the operation persisted after it should have returned"


def test_c6d_reserve_returns_only_after_the_reserved_line_is_fsynced(tmp_path: Path) -> None:
    """Control row, fresh directory (no ledger, no lock): lock create and ledger create <
    directory fsync < write(full RESERVED line) < fsync(ledger fd) < return (rule C)."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    assert not lock.exists()
    assert not ledger.exists() or ledger.read_bytes() == b""
    r = b.reserve("r0")
    io.mark("returned")
    assert r.state == ReservationState.RESERVED
    _assert_write_fsync_order(io.events, "r0", "RESERVED", dir_sync="lock+ledger")
    assert lock.exists()
    assert [x.reservation_id for x in _budget(tmp_path, rates).reservations()] == ["r0"]


def test_c6d_second_reserve_fsyncs_the_directory_after_the_new_lock(tmp_path: Path) -> None:
    """Control row, existing ledger: the lock is created anew on each reserve, so lock create <
    directory fsync < write(full RESERVED line) < fsync(ledger fd) < return (rule C)."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    b.reserve("r0")
    b.complete("r0", Decimal("0.20"))
    assert ledger.exists() and not lock.exists()
    io.events.clear()
    r = b.reserve("r1")
    io.mark("returned")
    assert r.state == ReservationState.RESERVED
    _assert_write_fsync_order(io.events, "r1", "RESERVED", dir_sync="lock")
    assert lock.exists()


@pytest.mark.parametrize("state", [ReservationState.INCONCLUSIVE, ReservationState.UNRESOLVED])
def test_c6d_mark_is_durable_before_the_lock_is_released(
    tmp_path: Path, state: ReservationState
) -> None:
    """Control row: write(transition line) < fsync (lock still held) < lock unlink < return."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    _, lock = _paths(tmp_path)
    b.reserve("r0")
    io.events.clear()
    b.mark("r0", state)
    io.mark("returned")
    _assert_write_fsync_order(io.events, "r0", state.value)
    assert not lock.exists(), "the lock was not released after the durable transition"
    states = {x.reservation_id: x.state for x in _budget(tmp_path, rates).reservations()}
    assert states == {"r0": state}


def test_c6d_complete_above_worst_case_is_durable_and_reloads_at_the_final(
    tmp_path: Path,
) -> None:
    """Control row: worst case 0.50, final 0.73. write(COMPLETED) < fsync (lock held) < unlink;
    the in-process bound and a NEW instance's reloaded bound are 1.00 + 0.73 exactly."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    _, lock = _paths(tmp_path)
    b.reserve("r0")
    io.events.clear()
    b.complete("r0", Decimal("0.73"))
    io.mark("returned")
    _assert_write_fsync_order(io.events, "r0", "COMPLETED")
    assert not lock.exists()
    assert b.bound() == Decimal("1.73")
    reloaded = _budget(tmp_path, rates)
    assert reloaded.bound() == Decimal("1.73")
    assert isinstance(reloaded.bound(), Decimal)
    (only,) = reloaded.reservations()
    assert (only.state, only.final_cost) == (ReservationState.COMPLETED, Decimal("0.73"))


def _assert_poisoned(b: Budget, io: IORecorder, tmp_path: Path, rid: str) -> None:
    """Every later reserve / complete / mark on `b` is refused "undurable" with no write or
    fsync attempted and no ledger change."""
    ledger, _ = _paths(tmp_path)
    before_bytes = ledger.read_bytes() if ledger.exists() else b""
    before_calls = io.io_calls()
    io.fail = None  # the seams work again: the refusal must come from the poison, not from I/O
    io.short = None
    attempts: list[Callable[[], object]] = [
        lambda: b.reserve("later"),
        lambda: b.complete(rid, Decimal("0.10")),
        lambda: b.mark(rid, ReservationState.UNRESOLVED),
        lambda: b.reserve("later-2"),
    ]
    for attempt in attempts:
        with pytest.raises(BudgetRefused) as exc:
            attempt()
        assert exc.value.reason == UNDURABLE
    assert io.io_calls() == before_calls, "a poisoned instance attempted a ledger write or fsync"
    assert (ledger.read_bytes() if ledger.exists() else b"") == before_bytes


def _assert_restart_refuses_lock(tmp_path: Path, rates: Rates) -> Budget:
    restarted = _budget(tmp_path, rates)
    with pytest.raises(BudgetRefused) as exc:
        restarted.reserve("after-restart")
    assert exc.value.reason == "lock"
    return restarted


@pytest.mark.parametrize("fail", ["write", "fsync"])
def test_c6d_reserve_persistence_failure_is_refused_and_poisons(
    tmp_path: Path, fail: str
) -> None:
    """worst case 0.50, fixed 1.00; r0 completed at 0.20 (bound 1.50). A failed write / fsync
    of r1's RESERVED line: "undurable", lock retained, poisoned, in-memory bound >= 2.00; a new
    instance refuses "lock" and reloads 1.50 (write: nothing on disk) or 2.00 (fsync: the line
    reached disk and counts at worst case)."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    _, lock = _paths(tmp_path)
    b.reserve("r0")
    b.complete("r0", Decimal("0.20"))
    bound_before = b.bound()
    assert bound_before == Decimal("1.50")
    io.events.clear()
    io.fail = fail
    with pytest.raises(BudgetRefused) as exc:
        b.reserve("r1")
    assert exc.value.reason == UNDURABLE
    assert vbc_budget.REFUSE_UNDURABLE == UNDURABLE
    assert io.events and io.events[-1][0] == fail, "the failing call was not attempted"
    assert lock.exists(), "the lock was released after a persistence failure"
    assert b.bound() >= bound_before + Decimal("0.50")
    _assert_poisoned(b, io, tmp_path, "r1")
    assert lock.exists()
    restarted = _assert_restart_refuses_lock(tmp_path, rates)
    expected = {"write": Decimal("1.50"), "fsync": Decimal("2.00")}[fail]
    assert restarted.bound() == expected


@pytest.mark.parametrize("fail", ["write", "fsync"])
def test_c6d_complete_persistence_failure_keeps_the_lock_and_counts_the_final(
    tmp_path: Path, fail: str
) -> None:
    """worst case 0.50, fixed 1.00, final 0.73. A failed write / fsync of the COMPLETED line:
    "undurable", lock retained, poisoned, in-memory bound 1.00 + max(0.73, 0.50) = 1.73; a new
    instance refuses "lock" and reloads 1.50 (write: still RESERVED) or 1.73 (fsync: the
    COMPLETED line reached disk)."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    _, lock = _paths(tmp_path)
    b.reserve("r0")
    io.events.clear()
    io.fail = fail
    with pytest.raises(BudgetRefused) as exc:
        b.complete("r0", Decimal("0.73"))
    assert exc.value.reason == UNDURABLE
    assert io.events and io.events[-1][0] == fail, "the failing call was not attempted"
    assert lock.exists(), "the lock was released although the completion is not durable"
    assert b.bound() == Decimal("1.73")
    _assert_poisoned(b, io, tmp_path, "r0")
    assert b.bound() == Decimal("1.73")
    assert lock.exists()
    restarted = _assert_restart_refuses_lock(tmp_path, rates)
    expected = {"write": Decimal("1.50"), "fsync": Decimal("1.73")}[fail]
    assert restarted.bound() == expected


@pytest.mark.parametrize("fail", ["write", "fsync"])
def test_c6d_mark_persistence_failure_keeps_the_lock_and_counts_worst_case(
    tmp_path: Path, fail: str
) -> None:
    """worst case 0.50, fixed 1.00. A failed write / fsync of the UNRESOLVED line: "undurable",
    lock retained, poisoned, in-memory bound 1.50; a new instance refuses "lock", bound 1.50."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    _, lock = _paths(tmp_path)
    b.reserve("r0")
    io.events.clear()
    io.fail = fail
    with pytest.raises(BudgetRefused) as exc:
        b.mark("r0", ReservationState.UNRESOLVED)
    assert exc.value.reason == UNDURABLE
    assert io.events and io.events[-1][0] == fail, "the failing call was not attempted"
    assert lock.exists(), "the lock was released although the transition is not durable"
    assert b.bound() == Decimal("1.50")
    _assert_poisoned(b, io, tmp_path, "r0")
    assert lock.exists()
    restarted = _assert_restart_refuses_lock(tmp_path, rates)
    assert restarted.bound() == Decimal("1.50")


@pytest.mark.parametrize("ledger_existed", [False, True], ids=["fresh", "existing"])
def test_c6d_reserve_directory_fsync_failure_is_refused_and_poisons(
    tmp_path: Path, ledger_existed: bool
) -> None:
    """Rule C: a failed directory fsync in reserve is a persistence failure: "undurable", the
    RESERVED line is never written (the directory fsync precedes the write), lock retained (it
    may exist on disk), poisoned, in-memory bound >= before + worst case 0.50; a new instance
    refuses "lock" and reloads the bound before (nothing written)."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    if ledger_existed:
        b.reserve("r0")
        b.complete("r0", Decimal("0.20"))
    bound_before = b.bound()
    assert bound_before == (Decimal("1.50") if ledger_existed else Decimal("1.00"))
    before = ledger.read_bytes() if ledger.exists() else b""
    io.events.clear()
    io.fail = "dirfsync"
    with pytest.raises(BudgetRefused) as exc:
        b.reserve("r1")
    assert exc.value.reason == UNDURABLE
    assert io.events and io.events[-1][0] == "fsync" and io.events[-1][4] == "dir", io.events
    assert not [e for e in io.events if e[0] == "write"], "a line was written before the dir fsync"
    assert lock.exists(), "the lock was released after a directory fsync failure"
    assert b.bound() >= bound_before + Decimal("0.50")
    _assert_poisoned(b, io, tmp_path, "r1")
    assert lock.exists()
    assert (ledger.read_bytes() if ledger.exists() else b"") == before
    restarted = _assert_restart_refuses_lock(tmp_path, rates)
    assert restarted.bound() == bound_before


# ---------------------------------------------------------------- C6d short writes (rule A)

SHORTS = [0, 12]
TORN = "ledger_torn"
Row = tuple[str, ReservationState, Decimal | None]


def _rows(b: Budget) -> list[Row]:
    return [(r.reservation_id, r.state, r.final_cost) for r in b.reservations()]


def _assert_short_write(io: IORecorder, tmp_path: Path, before: bytes, k: int) -> bytes:
    """Exactly one write was attempted, carrying the full line (no retry of the rest, no
    re-write), nothing persisted after it (no fsync), and the file is `before` + the first k
    bytes of that line (prior ledger bytes preserved as a prefix). Returns the attempted line."""
    writes = [e for e in io.events if e[0] == "write"]
    assert len(writes) == 1, f"the remaining bytes were retried or re-written: {io.events}"
    assert io.events[-1][0] == "write", "persisted after the short write"
    line = writes[0][1]
    assert isinstance(line, bytes)
    _line(line)
    ledger, _ = _paths(tmp_path)
    after = ledger.read_bytes()
    assert after.startswith(before), "the prior ledger bytes were not preserved"
    assert after[len(before):] == line[:k]
    return line


def _assert_restart_after_short(
    tmp_path: Path, rates: Rates, k: int, before: bytes, line: bytes, bound: Decimal,
    rows: list[Row],
) -> None:
    """k = 0: the ledger is intact, a new instance refuses "lock" and reloads `bound` / `rows`.
    k > 0: the partial line tore the ledger; torn (rule B) takes precedence over the lock."""
    ledger, lock = _paths(tmp_path)
    if k == 0:
        assert ledger.read_bytes() == before
        restarted = _assert_restart_refuses_lock(tmp_path, rates)
        assert restarted.bound() == bound
        assert _rows(restarted) == rows
        assert restarted.torn_tail is None
    else:
        _assert_torn(tmp_path, rates, rows, line[:k], lock_present=True)
    assert lock.exists()


@pytest.mark.parametrize("k", SHORTS, ids=lambda k: f"short{k}")
def test_c6d_reserve_short_write_is_refused_and_poisons(tmp_path: Path, k: int) -> None:
    """worst case 0.50, fixed 1.00; r0 completed at 0.20 (bound 1.50). r1's RESERVED write
    returns k < len(line): "undurable", no Reservation, lock retained, poisoned, in-memory bound
    >= 2.00; restart: short0 -> "lock", 1.50; short12 -> torn."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    b.reserve("r0")
    b.complete("r0", Decimal("0.20"))
    assert b.bound() == Decimal("1.50")
    before = ledger.read_bytes()
    io.events.clear()
    io.short = k
    with pytest.raises(BudgetRefused) as exc:
        b.reserve("r1")
    assert exc.value.reason == UNDURABLE
    line = _assert_short_write(io, tmp_path, before, k)
    assert lock.exists(), "the lock was released after a short write"
    assert b.bound() >= Decimal("2.00")
    _assert_poisoned(b, io, tmp_path, "r1")
    assert lock.exists()
    rows: list[Row] = [("r0", ReservationState.COMPLETED, Decimal("0.20"))]
    _assert_restart_after_short(tmp_path, rates, k, before, line, Decimal("1.50"), rows)


@pytest.mark.parametrize("k", SHORTS, ids=lambda k: f"short{k}")
def test_c6d_complete_short_write_keeps_the_lock_and_counts_the_final(
    tmp_path: Path, k: int
) -> None:
    """worst case 0.50, fixed 1.00, final 0.73 above worst. The COMPLETED write returns k:
    "undurable", not completed, lock retained, poisoned, in-memory bound 1.73; restart: short0
    -> "lock", 1.50, still RESERVED; short12 -> torn."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    b.reserve("r0")
    before = ledger.read_bytes()
    io.events.clear()
    io.short = k
    with pytest.raises(BudgetRefused) as exc:
        b.complete("r0", Decimal("0.73"))
    assert exc.value.reason == UNDURABLE
    line = _assert_short_write(io, tmp_path, before, k)
    assert lock.exists(), "the lock was released although the completion is not durable"
    assert b.bound() == Decimal("1.73")
    _assert_poisoned(b, io, tmp_path, "r0")
    assert b.bound() == Decimal("1.73")
    assert lock.exists()
    rows: list[Row] = [("r0", ReservationState.RESERVED, None)]
    _assert_restart_after_short(tmp_path, rates, k, before, line, Decimal("1.50"), rows)


@pytest.mark.parametrize("k", SHORTS, ids=lambda k: f"short{k}")
def test_c6d_mark_short_write_keeps_the_lock_and_counts_worst_case(
    tmp_path: Path, k: int
) -> None:
    """worst case 0.50, fixed 1.00. The UNRESOLVED write returns k: "undurable", not marked,
    lock retained, poisoned, in-memory bound 1.50; restart: short0 -> "lock", 1.50, still
    RESERVED; short12 -> torn."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    b.reserve("r0")
    before = ledger.read_bytes()
    io.events.clear()
    io.short = k
    with pytest.raises(BudgetRefused) as exc:
        b.mark("r0", ReservationState.UNRESOLVED)
    assert exc.value.reason == UNDURABLE
    line = _assert_short_write(io, tmp_path, before, k)
    assert lock.exists(), "the lock was released although the transition is not durable"
    assert b.bound() == Decimal("1.50")
    _assert_poisoned(b, io, tmp_path, "r0")
    assert lock.exists()
    rows: list[Row] = [("r0", ReservationState.RESERVED, None)]
    _assert_restart_after_short(tmp_path, rates, k, before, line, Decimal("1.50"), rows)


# ---------------------------------------------------------------- C6d torn ledger (rule B)


def _assert_torn(
    tmp_path: Path, rates: Rates, rows: list[Row], tail: bytes, *, lock_present: bool
) -> None:
    """Rule B on the files as they are: the constructor does not raise; torn_tail is exactly
    `tail`; reservations() is exactly the valid prefix `rows`; reserve / complete / mark (on every
    prefix id and on a fresh id) raise "ledger_torn" with no write or fsync and no lock change;
    bound() raises "ledger_torn"; the ledger bytes are unchanged (non-destructive)."""
    ledger, lock = _paths(tmp_path)
    data = ledger.read_bytes()
    assert lock.exists() is lock_present
    assert vbc_budget.REFUSE_LEDGER_TORN == TORN
    b, io = _io_budget(tmp_path, rates)
    assert b.torn_tail == tail
    assert _rows(b) == rows
    ids = [rid for rid, _, _ in rows] + ["r1"]
    attempts: list[Callable[[], object]] = [lambda: b.reserve("next")]
    for rid in ids:
        attempts.append(functools.partial(b.complete, rid, Decimal("0.10")))
        attempts.append(functools.partial(b.mark, rid, ReservationState.UNRESOLVED))
    attempts.append(lambda: b.reserve("next-2"))
    for attempt in attempts:
        with pytest.raises(BudgetRefused) as exc:
            attempt()
        assert exc.value.reason == TORN
        assert lock.exists() is lock_present, "a torn-ledger refusal changed the lock"
    with pytest.raises(BudgetRefused) as exc_bound:
        b.bound()
    assert exc_bound.value.reason == TORN
    assert io.io_calls() == 0, "a write or fsync was attempted on a torn ledger"
    assert ledger.read_bytes() == data, "the torn ledger was modified"
    assert b.torn_tail == tail
    assert _rows(b) == rows


def _torn_reserved_half(tmp_path: Path, rates: Rates) -> tuple[list[Row], bytes]:
    """(i) r0 completed at 0.20, then r1's RESERVED line cut in half (no newline)."""
    ledger, _ = _paths(tmp_path)
    b = _budget(tmp_path, rates)
    b.reserve("r0")
    b.complete("r0", Decimal("0.20"))
    prefix = ledger.read_bytes()
    b.reserve("r1")
    data = ledger.read_bytes()
    cut = len(prefix) + (len(data) - len(prefix)) // 2
    ledger.write_bytes(data[:cut])
    return [("r0", ReservationState.COMPLETED, Decimal("0.20"))], data[len(prefix):cut]


def _torn_completed(tmp_path: Path, rates: Rates, drop: str) -> tuple[list[Row], bytes]:
    """(ii) r0 RESERVED, then its COMPLETED line with final 0.73 (above worst 0.50) torn:
    `drop="newline"` keeps the whole JSON object but not its "\\n"; `"half"` keeps half."""
    ledger, _ = _paths(tmp_path)
    b = _budget(tmp_path, rates)
    b.reserve("r0")
    prefix = ledger.read_bytes()
    b.complete("r0", Decimal("0.73"))
    data = ledger.read_bytes()
    assert data.endswith(b"\n")
    cut = len(data) - 1 if drop == "newline" else len(prefix) + (len(data) - len(prefix)) // 2
    ledger.write_bytes(data[:cut])
    return [("r0", ReservationState.RESERVED, None)], data[len(prefix):cut]


def _torn_middle(tmp_path: Path, rates: Rates, bad: bytes) -> tuple[list[Row], bytes]:
    """(iii) r0 completed at 0.20, a malformed line, then r1's valid RESERVED + COMPLETED."""
    ledger, _ = _paths(tmp_path)
    b = _budget(tmp_path, rates)
    b.reserve("r0")
    b.complete("r0", Decimal("0.20"))
    prefix = ledger.read_bytes()
    b.reserve("r1")
    b.complete("r1", Decimal("0.73"))
    rest = ledger.read_bytes()[len(prefix):]
    ledger.write_bytes(prefix + bad + rest)
    return [("r0", ReservationState.COMPLETED, Decimal("0.20"))], bad + rest


TORN_CASES: dict[str, Callable[[Path, Rates], tuple[list[Row], bytes]]] = {
    "reserved-half": _torn_reserved_half,
    "completed-above-worst-no-newline": lambda p, r: _torn_completed(p, r, "newline"),
    "completed-above-worst-half": lambda p, r: _torn_completed(p, r, "half"),
    "middle-not-json": lambda p, r: _torn_middle(p, r, b"{not json\n"),
    "middle-not-a-record": lambda p, r: _torn_middle(p, r, b'{"state": "COMPLETED"}\n'),
}


@pytest.mark.parametrize("lock_present", [False, True], ids=["no-lock", "lock"])
@pytest.mark.parametrize("case", sorted(TORN_CASES))
def test_c6d_torn_ledger_fails_closed_without_repair(
    tmp_path: Path, case: str, lock_present: bool
) -> None:
    """Rule B at the constructor / reserve boundary, with and without a pre-existing lock file
    (the torn check comes first). Worst case 0.50, fixed 1.00."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    rows, tail = TORN_CASES[case](tmp_path, rates)
    assert tail
    _, lock = _paths(tmp_path)
    if lock_present and not lock.exists():
        lock.write_bytes(b"")
    if not lock_present and lock.exists():
        lock.unlink()
    _assert_torn(tmp_path, rates, rows, tail, lock_present=lock_present)


def test_c6d_intact_ledger_has_no_torn_tail(tmp_path: Path) -> None:
    """Control row for rule B: an absent and an intact ledger have torn_tail None and an
    authoritative bound; a new instance on the intact ledger reserves normally."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b = _budget(tmp_path, rates)
    assert b.torn_tail is None
    b.reserve("r0")
    b.complete("r0", Decimal("0.73"))
    b.reserve("r1")
    b.mark("r1", ReservationState.INCONCLUSIVE)
    assert b.torn_tail is None
    reloaded = _budget(tmp_path, rates)
    assert reloaded.torn_tail is None
    assert reloaded.bound() == Decimal("1.00") + Decimal("0.73") + Decimal("0.50")
    assert reloaded.reserve("r2").state == ReservationState.RESERVED


# ---------------------------------------------------------------- C6d record schema (F1 on ee0aab8)

_MISSING = object()  # the key is removed from the record


def _rec(rid: str, state: str, worst_case: object, final_cost: object) -> bytes:
    """One ledger line of the record schema, written directly (not through Budget)."""
    obj = {"reservation_id": rid, "state": state, "worst_case": worst_case,
           "final_cost": final_cost}
    return (json.dumps(obj) + "\n").encode("utf-8")


_NEG_NONFINITE: list[tuple[str, object]] = [
    ("neg-100", "-100"), ("neg-0.01", "-0.01"), ("neg-zero", "-0"), ("nan", "NaN"),
    ("snan", "sNaN"), ("inf", "Infinity"), ("neg-inf", "-Infinity"),
]
_WRONG_TYPE: list[tuple[str, object]] = [
    ("json-float", 0.5), ("json-int", 1), ("bool", True), ("list", ["0.50"]),
    ("object", {"amount": "0.50"}), ("not-decimal", "abc"),
]
# (line kind the invalid record replaces, field, value id, value)
AmountCase = tuple[str, str, str, object]
BAD_AMOUNTS: list[AmountCase] = (
    [("RESERVED", "worst_case", i, v) for i, v in _NEG_NONFINITE + _WRONG_TYPE]
    + [("RESERVED", "worst_case", "null", None), ("RESERVED", "worst_case", "missing", _MISSING)]
    + [("COMPLETED", "worst_case", i, v) for i, v in _NEG_NONFINITE if i != "neg-0.01"]
    + [("COMPLETED", "worst_case", "json-float", 0.5), ("COMPLETED", "worst_case", "missing",
                                                       _MISSING)]
    + [("COMPLETED", "final_cost", i, v) for i, v in _NEG_NONFINITE + _WRONG_TYPE]
    + [("COMPLETED", "final_cost", "json-float-0.73", 0.73)]
    + [("COMPLETED", "final_cost", "null", None),
       ("COMPLETED", "final_cost", "missing", _MISSING)]
    + [("RESERVED", "final_cost", "non-null", "0.20"),
       ("RESERVED", "final_cost", "missing", _MISSING),
       ("INCONCLUSIVE", "final_cost", "non-null", "0.20"),
       ("UNRESOLVED", "final_cost", "non-null", "0.20"),
       ("UNRESOLVED", "final_cost", "missing", _MISSING)]
)


def _malformed_amount(tmp_path: Path, rates: Rates, case: AmountCase) -> tuple[list[Row], bytes]:
    """A valid prefix (r0 RESERVED + COMPLETED at 0.20; for a transition kind also r1's valid
    RESERVED line), then r1's `kind` line as Budget wrote it with `field` replaced by `value`
    (or removed): a syntactically valid JSON object with an invalid amount / pairing."""
    kind, field, _, value = case
    ledger, _ = _paths(tmp_path)
    b = _budget(tmp_path, rates)
    b.reserve("r0")
    b.complete("r0", Decimal("0.20"))
    rows: list[Row] = [("r0", ReservationState.COMPLETED, Decimal("0.20"))]
    if kind == "RESERVED":
        prefix = ledger.read_bytes()
        b.reserve("r1")
    else:
        b.reserve("r1")
        prefix = ledger.read_bytes()
        rows.append(("r1", ReservationState.RESERVED, None))
        if kind == "COMPLETED":
            b.complete("r1", Decimal("0.73"))
        else:
            b.mark("r1", ReservationState(kind))
    obj = json.loads(ledger.read_bytes()[len(prefix):].decode("utf-8"))
    assert isinstance(obj, dict) and (obj["reservation_id"], obj["state"]) == ("r1", kind), obj
    if value is _MISSING:
        obj.pop(field, None)
    else:
        obj[field] = value
    bad = (json.dumps(obj) + "\n").encode("utf-8")
    ledger.write_bytes(prefix + bad)
    return rows, bad


@pytest.mark.parametrize("lock_present", [False, True], ids=["no-lock", "lock"])
@pytest.mark.parametrize(
    "case", BAD_AMOUNTS, ids=lambda c: f"{c[0].lower()}-{c[1]}-{c[2]}"
)
def test_c6d_invalid_amount_record_is_a_malformed_ledger(
    tmp_path: Path, case: AmountCase, lock_present: bool
) -> None:
    """Record schema (F1 on ee0aab8): an invalid amount or final_cost / state pairing in an
    otherwise valid JSON line is malformed (rule B): constructor ok, torn_tail = that line,
    reservations() = the valid prefix, reserve / complete / mark / bound -> "ledger_torn" with
    no write, fsync or lock change, the file unchanged. Worst case 0.50, fixed 1.00."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    rows, tail = _malformed_amount(tmp_path, rates, case)
    _, lock = _paths(tmp_path)
    if lock_present and not lock.exists():
        lock.write_bytes(b"")
    if not lock_present and lock.exists():
        lock.unlink()
    _assert_torn(tmp_path, rates, rows, tail, lock_present=lock_present)


def test_c6d_finite_non_negative_amounts_are_intact(tmp_path: Path) -> None:
    """Control row for the record schema: "0", "0.00", "12.345", "0.50", "1.25" are valid
    amounts and null final_cost is valid on non-COMPLETED states; the ledger is intact, the
    reloaded bound is exact and a fresh id reserves normally."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    ledger, lock = _paths(tmp_path)
    ledger.write_bytes(
        _rec("a", "RESERVED", "0", None) + _rec("a", "COMPLETED", "0", "0.00")
        + _rec("b", "RESERVED", "12.345", None) + _rec("b", "COMPLETED", "12.345", "0")
        + _rec("c", "RESERVED", "0.00", None) + _rec("c", "UNRESOLVED", "0.00", None)
        + _rec("d", "RESERVED", "0.50", None) + _rec("d", "COMPLETED", "0.50", "1.25")
        + _rec("e", "RESERVED", "0.50", None) + _rec("e", "INCONCLUSIVE", "0.50", None)
    )
    b = _budget(tmp_path, rates)
    assert b.torn_tail is None
    assert _rows(b) == [
        ("a", ReservationState.COMPLETED, Decimal("0.00")),
        ("b", ReservationState.COMPLETED, Decimal("0")),
        ("c", ReservationState.UNRESOLVED, None),
        ("d", ReservationState.COMPLETED, Decimal("1.25")),
        ("e", ReservationState.INCONCLUSIVE, None),
    ]
    expected = Decimal("1.00") + Decimal("12.345") + Decimal("1.25") + Decimal("0.50")
    assert b.bound() == expected  # 15.095
    assert isinstance(b.bound(), Decimal)
    assert b.reserve("f").state == ReservationState.RESERVED
    assert b.bound() == expected + Decimal("0.50")
    assert lock.exists()


# ------------------------------------------------------ C6d amount grammar (lead 2026-12-18)

# Strings Decimal() parses but the amount grammar ^(0|[1-9][0-9]*)(\.[0-9]+)?$ refuses.
_GRAMMAR: list[tuple[str, str]] = [
    ("space-1", " 1"), ("underscore-1_000", "1_000"), ("exponent-1E+2", "1E+2"),
    ("plus-0.5", "+0.5"), ("leading-zero-01.5", "01.5"), ("trailing-point-1.", "1."),
    ("leading-point-.5", ".5"),
]
_GRAMMAR_NO_LOCK = ("exponent-1E+2", "leading-zero-01.5")
GRAMMAR_CASES: list[tuple[AmountCase, bool]] = (
    [(("RESERVED", "worst_case", i, v), True) for i, v in _GRAMMAR]
    + [(("COMPLETED", "final_cost", i, v), True) for i, v in _GRAMMAR]
    + [(("RESERVED", "worst_case", i, v), False) for i, v in _GRAMMAR if i in _GRAMMAR_NO_LOCK]
    + [(("COMPLETED", "final_cost", i, v), False) for i, v in _GRAMMAR if i in _GRAMMAR_NO_LOCK]
)


@pytest.mark.parametrize(
    "case_lock",
    GRAMMAR_CASES,
    ids=lambda c: f"{c[0][0].lower()}-{c[0][1]}-{c[0][2]}-{'lock' if c[1] else 'no-lock'}",
)
def test_c6d_amount_outside_the_grammar_is_a_malformed_ledger(
    tmp_path: Path, case_lock: tuple[AmountCase, bool]
) -> None:
    """Amount grammar: a RESERVED worst_case or a COMPLETED final_cost that Decimal() would
    parse but the grammar refuses makes the line malformed (rule B, the same assertions as the
    record-schema rows). Worst case 0.50, fixed 1.00."""
    case, lock_present = case_lock
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    rows, tail = _malformed_amount(tmp_path, rates, case)
    _, lock = _paths(tmp_path)
    if lock_present and not lock.exists():
        lock.write_bytes(b"")
    if not lock_present and lock.exists():
        lock.unlink()
    _assert_torn(tmp_path, rates, rows, tail, lock_present=lock_present)


def test_c6d_amounts_are_written_in_the_grammar(tmp_path: Path) -> None:
    """Control row: writers render with format(d, "f"). Rate Decimal("1E+1") (the ceiling),
    fixed 0: the worst case 5 x 1E+1 = Decimal("5E+1") is written "50" (str() would give
    "5E+1"); final Decimal("6E+1") is written "60". The reload is intact at 0 + max(60, 50)."""
    rates = Rates.parse({"platform": Decimal("1E+1")}, Decimal("0"))
    b = _budget(tmp_path, rates)
    assert b.worst_case() == Decimal("50")
    b.reserve("r0")  # 0 + 50 = CAP exactly
    b.complete("r0", Decimal("6E+1"))
    lines = [json.loads(ln) for ln in _ledger_lines(tmp_path)]
    assert [(o["state"], o["worst_case"], o["final_cost"]) for o in lines] == [
        ("RESERVED", "50", None),
        ("COMPLETED", "50", "60"),
    ]
    reloaded = _budget(tmp_path, rates)
    assert reloaded.torn_tail is None
    assert _rows(reloaded) == [("r0", ReservationState.COMPLETED, Decimal("60"))]
    assert reloaded.bound() == Decimal("60")


# ---------------------------------------------------------------- C6d rule E (lead 2026-12-18)

BAD_FINALS: list[tuple[str, object]] = [
    ("neg-0.01", Decimal("-0.01")), ("nan", Decimal("NaN")), ("inf", Decimal("Infinity")),
    ("neg-zero", Decimal("-0")), ("float-0.73", 0.73),
]


@pytest.mark.parametrize("case", BAD_FINALS, ids=lambda c: c[0])
def test_c6d_complete_refuses_an_invalid_final_cost_before_any_io(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: tuple[str, object]
) -> None:
    """Rule E: complete("r0", bad) raises ValueError (every case, the float included) with no
    write / fsync and no lock open or removal; the ledger, the lock file (same inode / mtime),
    bound 1.50 and reservations are unchanged; the instance is not poisoned (a second reserve
    refuses "lock", not "undurable"); complete("r0", 0.73) then succeeds and reloads at 1.73."""
    _, bad = case
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    b.reserve("r0")
    before = ledger.read_bytes()
    st = lock.stat()
    io.events.clear()
    spy = _lock_spy(monkeypatch, lock)
    with pytest.raises(ValueError):
        b.complete("r0", bad)  # type: ignore[arg-type]
    assert io.io_calls() == 0, "an invalid final cost reached the ledger write or fsync"
    assert spy == [], f"an invalid final cost changed the lock: {spy}"
    assert ledger.read_bytes() == before
    assert lock.exists()
    st2 = lock.stat()
    assert (st2.st_ino, st2.st_mtime_ns) == (st.st_ino, st.st_mtime_ns)
    assert b.torn_tail is None
    assert b.bound() == Decimal("1.50")
    assert _rows(b) == [("r0", ReservationState.RESERVED, None)]
    with pytest.raises(BudgetRefused) as exc:
        b.reserve("r1")
    assert exc.value.reason == "lock", "the instance was poisoned by an invalid argument"
    b.complete("r0", Decimal("0.73"))
    assert not lock.exists()
    assert b.bound() == Decimal("1.73")
    assert _rows(_budget(tmp_path, rates)) == [
        ("r0", ReservationState.COMPLETED, Decimal("0.73"))
    ]


# ---------------------------------------------------------------- C1d reservation identity (F2)

DUP = "duplicate_id"


def _lock_spy(monkeypatch: pytest.MonkeyPatch, lock: Path) -> list[str]:
    """Record every os.open / os.unlink / os.remove of the lock path (lock creation or removal,
    even a transient create-then-remove that leaves no trace on the filesystem)."""
    events: list[str] = []
    target = os.fspath(lock)
    real_open, real_unlink, real_remove = os.open, os.unlink, os.remove

    def spy_open(path: object, flags: int, *args: object, **kwargs: object) -> int:
        if isinstance(path, (str, os.PathLike)) and os.fspath(path) == target:
            events.append("open")
        return real_open(path, flags, *args, **kwargs)  # type: ignore[arg-type]

    def spy_unlink(path: object, *args: object, **kwargs: object) -> None:
        if isinstance(path, (str, os.PathLike)) and os.fspath(path) == target:
            events.append("unlink")
        real_unlink(path, *args, **kwargs)  # type: ignore[arg-type]

    def spy_remove(path: object, *args: object, **kwargs: object) -> None:
        if isinstance(path, (str, os.PathLike)) and os.fspath(path) == target:
            events.append("remove")
        real_remove(path, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "open", spy_open)
    monkeypatch.setattr(os, "unlink", spy_unlink)
    monkeypatch.setattr(os, "remove", spy_remove)
    return events


def _assert_duplicate(b: Budget, rid: str, io: IORecorder | None, spy: list[str]) -> None:
    """reserve(rid) refuses "duplicate_id" with no write / fsync and no lock open / removal."""
    calls = io.io_calls() if io is not None else 0
    seen = len(spy)
    with pytest.raises(BudgetRefused) as exc:
        b.reserve(rid)
    assert exc.value.reason == DUP
    assert vbc_budget.REFUSE_DUPLICATE_ID == DUP
    if io is not None:
        assert io.io_calls() == calls, "a duplicate-id refusal wrote or fsynced"
    assert spy[seen:] == [], f"a duplicate-id refusal created or removed the lock: {spy[seen:]}"


@pytest.mark.parametrize("restart", [False, True], ids=["same-instance", "after-restart"])
@pytest.mark.parametrize("final", ["COMPLETED", "INCONCLUSIVE", "UNRESOLVED"])
def test_c1d_reserving_a_recorded_id_again_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, final: str, restart: bool
) -> None:
    """Rule D: r0 reserved then COMPLETED (0.73) / INCONCLUSIVE / UNRESOLVED; reserve("r0")
    again (same instance, or a new instance after a restart) -> "duplicate_id": no write or
    fsync, no lock created or removed, ledger bytes, bound and reservations unchanged; again
    after a further restart; a fresh id then reserves normally."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    b.reserve("r0")
    if final == "COMPLETED":
        b.complete("r0", Decimal("0.73"))
    else:
        b.mark("r0", ReservationState(final))
    if restart:
        b, io = _io_budget(tmp_path, rates)
    assert not lock.exists()
    before = ledger.read_bytes()
    bound_before = b.bound()
    assert bound_before == (Decimal("1.73") if final == "COMPLETED" else Decimal("1.50"))
    rows_before = _rows(b)
    assert rows_before == [
        ("r0", ReservationState(final), Decimal("0.73") if final == "COMPLETED" else None)
    ]
    spy = _lock_spy(monkeypatch, lock)
    _assert_duplicate(b, "r0", io, spy)
    assert not lock.exists(), "a duplicate-id refusal left a lock"
    assert ledger.read_bytes() == before
    assert b.bound() == bound_before
    assert _rows(b) == rows_before
    _assert_duplicate(b, "r0", io, spy)  # still refused, still nothing changed
    _assert_duplicate(_budget(tmp_path, rates), "r0", None, spy)
    assert ledger.read_bytes() == before
    assert not lock.exists()
    r = b.reserve("r1")  # fresh-id control after the refusals
    assert r.state == ReservationState.RESERVED
    assert _rows(b) == rows_before + [("r1", ReservationState.RESERVED, None)]
    assert lock.exists()


@pytest.mark.parametrize("restart", [False, True], ids=["same-instance", "after-restart"])
def test_c1d_reserving_the_active_id_again_is_duplicate_not_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restart: bool
) -> None:
    """Rule D: r0 RESERVED with its lock held; reserve("r0") again -> "duplicate_id" (the
    duplicate check precedes the lock check), the lock file untouched (same inode, mtime and
    bytes, never opened or removed), no write / fsync, bound and reservations unchanged; r0
    then completes and a fresh id reserves."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    owner, io = _io_budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    owner.reserve("r0")
    assert lock.exists()
    st = lock.stat()
    lock_bytes = lock.read_bytes()
    b = owner
    if restart:
        b, io = _io_budget(tmp_path, rates)
    before = ledger.read_bytes()
    assert b.bound() == Decimal("1.50")
    spy = _lock_spy(monkeypatch, lock)
    _assert_duplicate(b, "r0", io, spy)
    assert lock.exists(), "a duplicate-id refusal removed the active reservation's lock"
    st2 = lock.stat()
    assert (st2.st_ino, st2.st_mtime_ns) == (st.st_ino, st.st_mtime_ns)
    assert lock.read_bytes() == lock_bytes
    assert ledger.read_bytes() == before
    assert b.bound() == Decimal("1.50")
    assert _rows(b) == [("r0", ReservationState.RESERVED, None)]
    owner.complete("r0", Decimal("0.20"))
    assert not lock.exists()
    _assert_duplicate(owner, "r0", None, spy)
    assert owner.reserve("r1").state == ReservationState.RESERVED


def test_c1d_eleventh_attempt_fresh_id_is_max_calls_reused_id_is_duplicate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ten fresh reserve / complete cycles succeed (bound 6.00); an 11th fresh id refuses
    max_calls; an 11th attempt reusing r3 or r9 refuses duplicate_id (the duplicate check comes
    first); the same after a restart; no 11th row, no lock left."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b = _budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    for i in range(10):
        assert b.reserve(f"r{i}").state == ReservationState.RESERVED
        b.complete(f"r{i}", Decimal("0.01"))
    assert b.bound() == Decimal("6.00")
    before = ledger.read_bytes()
    spy = _lock_spy(monkeypatch, lock)
    for budget in (b, _budget(tmp_path, rates)):
        with pytest.raises(BudgetRefused) as exc:
            budget.reserve("r10")
        assert exc.value.reason == "max_calls"
        _assert_duplicate(budget, "r3", None, spy)
        _assert_duplicate(budget, "r9", None, spy)
        assert len(budget.reservations()) == 10
        assert budget.bound() == Decimal("6.00")
    assert ledger.read_bytes() == before
    assert not lock.exists()


def test_c1d_one_id_cannot_be_reserved_eleven_times(tmp_path: Path) -> None:
    """Codex's counterexample (F2 on ee0aab8): eleven reserve("same-id") / complete("same-id",
    0.20) cycles. The first succeeds; every later reserve refuses duplicate_id, so a restarted
    instance sees ONE reservation, bound 1.00 + max(0.20, 0.50) = 1.50, and refuses it too."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b = _budget(tmp_path, rates)
    ledger, _ = _paths(tmp_path)
    b.reserve("same-id")
    b.complete("same-id", Decimal("0.20"))
    before = ledger.read_bytes()
    for _ in range(10):
        with pytest.raises(BudgetRefused) as exc:
            b.reserve("same-id")
        assert exc.value.reason == DUP
    assert ledger.read_bytes() == before
    restarted = _budget(tmp_path, rates)
    assert _rows(restarted) == [("same-id", ReservationState.COMPLETED, Decimal("0.20"))]
    assert restarted.bound() == Decimal("1.50")
    with pytest.raises(BudgetRefused) as exc2:
        restarted.reserve("same-id")
    assert exc2.value.reason == DUP


_R0 = _rec("r0", "RESERVED", "0.50", None)
DUPLICATE_HISTORIES: dict[str, tuple[bytes, bytes, list[Row]]] = {
    # name: (valid prefix, invalid tail starting at the repeated RESERVED record, prefix rows)
    "reserved-twice": (_R0, _R0, [("r0", ReservationState.RESERVED, None)]),
    "reserved-again-after-completed": (
        _R0 + _rec("r0", "COMPLETED", "0.50", "0.20"),
        _R0 + _rec("r0", "COMPLETED", "0.50", "0.20"),
        [("r0", ReservationState.COMPLETED, Decimal("0.20"))],
    ),
    "reserved-again-after-unresolved": (
        _R0 + _rec("r0", "UNRESOLVED", "0.50", None),
        _R0,
        [("r0", ReservationState.UNRESOLVED, None)],
    ),
}


@pytest.mark.parametrize("lock_present", [False, True], ids=["no-lock", "lock"])
@pytest.mark.parametrize("case", sorted(DUPLICATE_HISTORIES))
def test_c1d_ledger_reserving_one_id_twice_is_torn(
    tmp_path: Path, case: str, lock_present: bool
) -> None:
    """Rule D on reload: a RESERVED record repeating an earlier record's id is invalid, so an
    overwrite-by-id history is never loaded as one reservation: rule B (torn_tail starts at the
    repeated record, reservations() is the prefix, every operation refuses "ledger_torn")."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    prefix, tail, rows = DUPLICATE_HISTORIES[case]
    ledger, lock = _paths(tmp_path)
    ledger.write_bytes(prefix + tail)
    if lock_present:
        lock.write_bytes(b"")
    _assert_torn(tmp_path, rates, rows, tail, lock_present=lock_present)


# ------------------------------------------------- C6d transition records (lead 2026-12-18)

_C0 = _rec("r0", "COMPLETED", "0.50", "0.20")
_U0 = _rec("r0", "UNRESOLVED", "0.50", None)
TRANSITION_HISTORIES: dict[str, tuple[bytes, bytes, list[Row]]] = {
    # name: (valid prefix, invalid tail starting at the bad transition record, prefix rows)
    "unknown-id-completed": (
        _R0, _rec("zz", "COMPLETED", "0.50", "0.20"), [("r0", ReservationState.RESERVED, None)]
    ),
    "unknown-id-unresolved": (
        _R0, _rec("zz", "UNRESOLVED", "0.50", None), [("r0", ReservationState.RESERVED, None)]
    ),
    "completed-before-its-reserved": (b"", _C0 + _R0, []),
    "completed-then-completed": (
        _R0 + _C0, _rec("r0", "COMPLETED", "0.50", "0.30"),
        [("r0", ReservationState.COMPLETED, Decimal("0.20"))],
    ),
    "completed-then-unresolved": (
        _R0 + _C0, _U0, [("r0", ReservationState.COMPLETED, Decimal("0.20"))]
    ),
    "unresolved-then-completed": (_R0 + _U0, _C0, [("r0", ReservationState.UNRESOLVED, None)]),
    "worst-case-differs-0.60": (
        _R0, _rec("r0", "COMPLETED", "0.60", "0.20"), [("r0", ReservationState.RESERVED, None)]
    ),
    "worst-case-same-value-other-string-0.5": (
        _R0, _rec("r0", "COMPLETED", "0.5", "0.20"), [("r0", ReservationState.RESERVED, None)]
    ),
}


@pytest.mark.parametrize("lock_present", [False, True], ids=["no-lock", "lock"])
@pytest.mark.parametrize("case", sorted(TRANSITION_HISTORIES))
def test_c6d_invalid_transition_record_is_a_malformed_ledger(
    tmp_path: Path, case: str, lock_present: bool
) -> None:
    """Transition records: a COMPLETED / INCONCLUSIVE / UNRESOLVED record needs an earlier
    RESERVED record of its id whose latest state is still RESERVED, and the identical worst_case
    string; otherwise the ledger is malformed (rule B: torn_tail starts at the bad transition,
    reservations() is the prefix, every operation refuses "ledger_torn")."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    prefix, tail, rows = TRANSITION_HISTORIES[case]
    ledger, lock = _paths(tmp_path)
    ledger.write_bytes(prefix + tail)
    if lock_present:
        lock.write_bytes(b"")
    _assert_torn(tmp_path, rates, rows, tail, lock_present=lock_present)


# ---------------------------------------------------------------- C1d stale views (lead 2026-12-18)


def test_c1d_stale_view_duplicate_is_refused_and_leaves_no_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B is loaded before A reserves and completes "x" on the same files. B.reserve("x") ->
    "duplicate_id" with no write / fsync by B, the ledger unchanged and no lock left (B may
    have created and removed its own lock: the spy shows nothing or open + unlink); B then
    reserves a fresh id on the current records (bound 1.00 + 0.50 + 0.50)."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    a = _budget(tmp_path, rates)
    b, io = _io_budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    a.reserve("x")
    a.complete("x", Decimal("0.20"))
    before = ledger.read_bytes()
    spy = _lock_spy(monkeypatch, lock)
    with pytest.raises(BudgetRefused) as exc:
        b.reserve("x")
    assert exc.value.reason == DUP
    assert io.io_calls() == 0, "a stale-view duplicate wrote or fsynced"
    assert spy in ([], ["open", "unlink"], ["open", "remove"]), spy
    assert not lock.exists(), "a stale-view duplicate left the lock"
    assert ledger.read_bytes() == before
    assert b.reserve("y").state == ReservationState.RESERVED
    assert b.bound() == Decimal("2.00")
    assert [r.reservation_id for r in _budget(tmp_path, rates).reservations()] == ["x", "y"]


def _race_at_lock_creation(
    monkeypatch: pytest.MonkeyPatch, lock: Path, action: Callable[[], None]
) -> tuple[list[str], list[int]]:
    """Spy on the lock path (as _lock_spy) and run `action` (another instance's writes) once,
    at the first os.open of the lock path: after reserve's in-view checks, before its lock
    exists. Returns (spy events, [spy length when the action ran])."""
    spy = _lock_spy(monkeypatch, lock)
    inner = os.open
    target = os.fspath(lock)
    fired: list[int] = []

    def racing_open(path: object, flags: int, *args: object, **kwargs: object) -> int:
        if not fired and isinstance(path, (str, os.PathLike)) and os.fspath(path) == target:
            fired.append(len(spy))
            action()
        return inner(path, flags, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "open", racing_open)
    return spy, fired


def test_c1d_id_recorded_between_view_check_and_lock_is_refused_under_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rule D stale views: A reserves and completes "x" after B's in-view check and before B
    creates the lock. B re-reads under its lock: "duplicate_id", B removes the lock it created
    (last lock event an unlink, no lock left), no write / fsync by B, the ledger holds only A's
    two lines; B's view is the re-read (bound 1.50) and a fresh id then reserves."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    a = _budget(tmp_path, rates)
    b, io = _io_budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    after_a: list[bytes] = []

    def other_instance() -> None:
        a.reserve("x")
        a.complete("x", Decimal("0.20"))
        after_a.append(ledger.read_bytes())

    spy, fired = _race_at_lock_creation(monkeypatch, lock, other_instance)
    with pytest.raises(BudgetRefused) as exc:
        b.reserve("x")
    assert fired, "reserve never tried to create the lock"
    assert exc.value.reason == DUP
    assert io.io_calls() == 0, "B wrote or fsynced a duplicate"
    assert spy[-1] in ("unlink", "remove"), f"B did not remove the lock it created: {spy}"
    assert not lock.exists()
    assert ledger.read_bytes() == after_a[0]
    assert _rows(b) == [("x", ReservationState.COMPLETED, Decimal("0.20"))]
    assert b.bound() == Decimal("1.50")
    assert b.reserve("y").state == ReservationState.RESERVED


def test_c1d_ledger_torn_between_view_check_and_lock_is_refused_under_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rule D stale views: another writer leaves a half RESERVED line after B's in-view check
    and before B creates the lock. B re-reads under its lock: "ledger_torn", B removes the lock
    it created, no write / fsync by B, the file is unchanged after the half line, and B adopts
    the torn view (torn_tail is the half line, bound() refuses, reservations() the prefix)."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    ledger, lock = _paths(tmp_path)
    a = _budget(tmp_path, rates)
    a.reserve("r0")
    a.complete("r0", Decimal("0.20"))
    b, io = _io_budget(tmp_path, rates)
    prefix = ledger.read_bytes()
    half = _rec("r1", "RESERVED", "0.50", None)[:20]

    def other_writer() -> None:
        with ledger.open("ab") as f:
            f.write(half)

    spy, fired = _race_at_lock_creation(monkeypatch, lock, other_writer)
    with pytest.raises(BudgetRefused) as exc:
        b.reserve("r2")
    assert fired, "reserve never tried to create the lock"
    assert exc.value.reason == TORN
    assert io.io_calls() == 0, "B wrote or fsynced over a torn ledger"
    assert spy[-1] in ("unlink", "remove"), f"B did not remove the lock it created: {spy}"
    assert not lock.exists()
    assert ledger.read_bytes() == prefix + half
    assert b.torn_tail == half
    assert _rows(b) == [("r0", ReservationState.COMPLETED, Decimal("0.20"))]
    with pytest.raises(BudgetRefused) as exc_bound:
        b.bound()
    assert exc_bound.value.reason == TORN


# ---------------------------------------------------------------- C6f rule F (lead 2026-12-18)

NOT_RESERVED = "not_reserved"
# (operation, target, after_restart): target "unknown" is an id never recorded; otherwise r0's
# terminal state. The restart variants are pinned for complete on the three terminal ids.
NOT_RESERVED_CASES: list[tuple[str, str, bool]] = [
    (op, target, False)
    for op in ("complete", "mark")
    for target in ("unknown", "COMPLETED", "INCONCLUSIVE", "UNRESOLVED")
] + [("complete", target, True) for target in ("COMPLETED", "INCONCLUSIVE", "UNRESOLVED")]


@pytest.mark.parametrize(
    "case",
    NOT_RESERVED_CASES,
    ids=lambda c: f"{c[0]}-{c[1]}" + ("-after_restart" if c[2] else ""),
)
def test_c6f_complete_or_mark_on_a_non_reserved_id_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: tuple[str, str, bool]
) -> None:
    """Rule F: r0 is reserved and moved to COMPLETED (0.73) / INCONCLUSIVE / UNRESOLVED (or
    never exists: target id "zz"), then r1 is reserved and holds the lock. complete(target,
    0.10) / mark(target, UNRESOLVED) -> "not_reserved": no write or fsync, the lock never
    opened or removed (r1's lock file same inode / mtime), ledger bytes, bound and
    reservations unchanged; the instance is not poisoned: r1 then completes durably (lock
    released) and a fresh id r2 reserves. after_restart: the refusing instance is a new one
    loaded after r1 was reserved; r1's owner completes r1, then the new instance reserves r2."""
    op, target, restart = case
    rates = _rates({"platform": Decimal("0.10")}, "1.00")  # worst case 0.50
    owner, owner_io = _io_budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    rows: list[Row] = []
    rid = "zz"
    if target != "unknown":
        rid = "r0"
        owner.reserve("r0")
        if target == "COMPLETED":
            owner.complete("r0", Decimal("0.73"))
        else:
            owner.mark("r0", ReservationState(target))
        final = Decimal("0.73") if target == "COMPLETED" else None
        rows.append(("r0", ReservationState(target), final))
    owner.reserve("r1")
    rows.append(("r1", ReservationState.RESERVED, None))
    assert lock.exists()
    b, io = _io_budget(tmp_path, rates) if restart else (owner, owner_io)
    expected_bound = Decimal("1.00") + Decimal("0.50") + (
        Decimal("0") if target == "unknown"
        else Decimal("0.73") if target == "COMPLETED" else Decimal("0.50")
    )
    assert b.bound() == expected_bound
    assert _rows(b) == rows
    before = ledger.read_bytes()
    st = lock.stat()
    io.events.clear()
    spy = _lock_spy(monkeypatch, lock)
    attempt: Callable[[], object] = (
        functools.partial(b.complete, rid, Decimal("0.10")) if op == "complete"
        else functools.partial(b.mark, rid, ReservationState.UNRESOLVED)
    )
    for _ in range(2):  # refused again: the first refusal changed nothing
        with pytest.raises(BudgetRefused) as exc:
            attempt()
        assert exc.value.reason == NOT_RESERVED
    assert vbc_budget.REFUSE_NOT_RESERVED == NOT_RESERVED
    assert io.io_calls() == 0, "a not_reserved refusal wrote or fsynced"
    assert spy == [], f"a not_reserved refusal opened or removed the lock: {spy}"
    assert ledger.read_bytes() == before, "a not_reserved refusal wrote a transition"
    assert lock.exists(), "a not_reserved refusal released another reservation's lock"
    st2 = lock.stat()
    assert (st2.st_ino, st2.st_mtime_ns) == (st.st_ino, st.st_mtime_ns)
    assert b.torn_tail is None
    assert b.bound() == expected_bound
    assert _rows(b) == rows
    owner.complete("r1", Decimal("0.20"))  # not poisoned (same instance) / owner unaffected
    assert not lock.exists()
    r2 = b.reserve("r2")  # not poisoned: a fresh reserve succeeds
    assert r2.state == ReservationState.RESERVED
    assert [r.reservation_id for r in _budget(tmp_path, rates).reservations()] == (
        [x[0] for x in rows] + ["r2"]
    )


@pytest.mark.parametrize("state", [ReservationState.RESERVED, ReservationState.COMPLETED])
def test_c6f_mark_refuses_a_non_terminal_state_before_any_io(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: ReservationState
) -> None:
    """Rule F: mark("r0", RESERVED / COMPLETED) on the RESERVED r0 raises ValueError with no
    write / fsync and no lock open or removal; ledger, bound 1.50 and reservations unchanged;
    not poisoned: mark("r0", INCONCLUSIVE) then succeeds and releases the lock."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    b.reserve("r0")
    before = ledger.read_bytes()
    io.events.clear()
    spy = _lock_spy(monkeypatch, lock)
    with pytest.raises(ValueError):
        b.mark("r0", state)
    assert io.io_calls() == 0
    assert spy == [], spy
    assert ledger.read_bytes() == before
    assert lock.exists()
    assert b.bound() == Decimal("1.50")
    assert _rows(b) == [("r0", ReservationState.RESERVED, None)]
    b.mark("r0", ReservationState.INCONCLUSIVE)
    assert not lock.exists()
    assert _rows(_budget(tmp_path, rates)) == [("r0", ReservationState.INCONCLUSIVE, None)]


def test_c6f_invalid_final_cost_on_a_torn_ledger_is_value_error(tmp_path: Path) -> None:
    """Order (rule E before rule B): on a torn ledger (r0's COMPLETED line half written) every
    invalid final cost of BAD_FINALS raises ValueError, not "ledger_torn", with no write or
    fsync and the file unchanged; a valid final cost then refuses "ledger_torn"."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    _, tail = _torn_completed(tmp_path, rates, "half")
    ledger, _ = _paths(tmp_path)
    data = ledger.read_bytes()
    b, io = _io_budget(tmp_path, rates)
    assert b.torn_tail == tail
    for _, bad in BAD_FINALS:
        with pytest.raises(ValueError):
            b.complete("r0", bad)  # type: ignore[arg-type]
    assert io.io_calls() == 0
    assert ledger.read_bytes() == data
    with pytest.raises(BudgetRefused) as exc:
        b.complete("r0", Decimal("0.10"))
    assert exc.value.reason == TORN


def test_c6f_invalid_final_cost_on_a_poisoned_instance_is_value_error(tmp_path: Path) -> None:
    """Order (rule E before the poison check): after a failed complete write poisoned the
    instance, every invalid final cost of BAD_FINALS raises ValueError, not "undurable", with
    no write or fsync; a valid final cost then refuses "undurable"."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    b.reserve("r0")
    io.fail = "write"
    with pytest.raises(BudgetRefused) as exc0:
        b.complete("r0", Decimal("0.73"))
    assert exc0.value.reason == UNDURABLE
    io.fail = None
    before = ledger.read_bytes()
    calls = io.io_calls()
    for _, bad in BAD_FINALS:
        with pytest.raises(ValueError):
            b.complete("r0", bad)  # type: ignore[arg-type]
    assert io.io_calls() == calls
    assert ledger.read_bytes() == before
    assert lock.exists()
    with pytest.raises(BudgetRefused) as exc:
        b.complete("r0", Decimal("0.10"))
    assert exc.value.reason == UNDURABLE


# ---------------------------------------------------------------- C6g rule G (lead 2026-12-18)

NOT_OWNER = "not_owner"
OWNER_OPS = ["complete", "mark-INCONCLUSIVE", "mark-UNRESOLVED"]
_OP_STATE = {
    "complete": "COMPLETED", "mark-INCONCLUSIVE": "INCONCLUSIVE", "mark-UNRESOLVED": "UNRESOLVED"
}


def _finish(b: Budget, op: str, rid: str) -> None:
    """complete(rid, 0.20) or mark(rid, INCONCLUSIVE / UNRESOLVED)."""
    if op == "complete":
        b.complete(rid, Decimal("0.20"))
    else:
        b.mark(rid, ReservationState(_OP_STATE[op]))


def _lock_identity(lock: Path) -> tuple[int, int, int, bytes] | None:
    """(st_dev, st_ino, st_mtime_ns, bytes) of the lock file; None when it is absent."""
    if not lock.exists():
        return None
    st = lock.stat()
    return (st.st_dev, st.st_ino, st.st_mtime_ns, lock.read_bytes())


def _assert_refused_unchanged(
    b: Budget,
    op: str,
    rid: str,
    reason: str,
    io: IORecorder,
    spy: list[str],
    tmp_path: Path,
) -> None:
    """b.op(rid) refuses `reason` twice (the first refusal changed nothing and did not poison):
    no write / fsync through b's seams, no lock open / unlink / remove, ledger bytes, lock
    identity, bound (or the torn view) and reservations unchanged."""
    ledger, lock = _paths(tmp_path)
    before = ledger.read_bytes()
    lock_before = _lock_identity(lock)
    rows_before = _rows(b)
    torn_before = b.torn_tail
    bound_before = b.bound() if torn_before is None else None
    calls = io.io_calls()
    seen = len(spy)
    for _ in range(2):
        with pytest.raises(BudgetRefused) as exc:
            _finish(b, op, rid)
        assert exc.value.reason == reason, (op, rid, exc.value.reason)
    assert io.io_calls() == calls, f"a {reason} refusal wrote or fsynced"
    assert spy[seen:] == [], f"a {reason} refusal opened or removed the lock: {spy[seen:]}"
    assert ledger.read_bytes() == before, f"a {reason} refusal wrote a transition"
    assert _lock_identity(lock) == lock_before, f"a {reason} refusal changed the lock file"
    assert _rows(b) == rows_before
    assert b.torn_tail == torn_before
    if bound_before is not None:
        assert b.bound() == bound_before


def _assert_reserve_refused_lock(tmp_path: Path, rates: Rates, rid: str) -> None:
    _, lock = _paths(tmp_path)
    held = _lock_identity(lock)
    with pytest.raises(BudgetRefused) as exc:
        _budget(tmp_path, rates).reserve(rid)
    assert exc.value.reason == "lock"
    assert _lock_identity(lock) == held


@pytest.mark.parametrize("op", OWNER_OPS)
def test_c6g_foreign_reserved_target_is_not_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, op: str
) -> None:
    """Rule G: A reserves "a"; B is constructed on the same files (its view: "a" RESERVED).
    B.op("a") -> "not_owner" with no I/O by B, no lock event, ledger and lock identity
    unchanged; a fresh C.reserve refuses "lock" while A holds it; A then finishes "a" durably
    (write < fsync < unlink) and C reserves; B is not poisoned (it reserves after C finishes)."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    a, a_io = _io_budget(tmp_path, rates)
    _, lock = _paths(tmp_path)
    a.reserve("a")
    b, b_io = _io_budget(tmp_path, rates)
    assert _rows(b) == [("a", ReservationState.RESERVED, None)]
    assert b.bound() == Decimal("1.50")
    spy = _lock_spy(monkeypatch, lock)
    _assert_refused_unchanged(b, op, "a", NOT_OWNER, b_io, spy, tmp_path)
    assert vbc_budget.REFUSE_NOT_OWNER == NOT_OWNER
    assert lock.exists(), "a not_owner refusal released the owner's lock"
    _assert_reserve_refused_lock(tmp_path, rates, "c")
    a_io.events.clear()
    _finish(a, op, "a")  # owner control
    a_io.mark("returned")
    _assert_write_fsync_order(a_io.events, "a", _OP_STATE[op])
    assert not lock.exists()
    c = _budget(tmp_path, rates)
    assert c.reserve("c").state == ReservationState.RESERVED
    c.complete("c", Decimal("0.20"))
    assert b.reserve("b").state == ReservationState.RESERVED  # B not poisoned
    assert _rows(_budget(tmp_path, rates)) == [
        ("a", ReservationState(_OP_STATE[op]), Decimal("0.20") if op == "complete" else None),
        ("c", ReservationState.COMPLETED, Decimal("0.20")),
        ("b", ReservationState.RESERVED, None),
    ]


@pytest.mark.parametrize("op", OWNER_OPS)
def test_c6g_stale_view_after_the_owner_finished_is_not_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, op: str
) -> None:
    """Rule G: A reserves "a", B loads ("a" RESERVED), A finishes "a" (lock gone). B's view still
    says RESERVED; B.op("a") -> "not_owner" (B never owned it): no I/O by B, no lock event,
    the ledger holds only A's two lines, no lock created; B then reserves a fresh id."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    a = _budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    a.reserve("a")
    b, b_io = _io_budget(tmp_path, rates)
    _finish(a, op, "a")
    assert not lock.exists()
    assert len(ledger.read_bytes().splitlines()) == 2
    assert _rows(b) == [("a", ReservationState.RESERVED, None)]  # B's stale view
    spy = _lock_spy(monkeypatch, lock)
    _assert_refused_unchanged(b, op, "a", NOT_OWNER, b_io, spy, tmp_path)
    assert not lock.exists(), "a not_owner refusal created a lock"
    assert _budget(tmp_path, rates).torn_tail is None
    assert b.reserve("b").state == ReservationState.RESERVED  # fresh-reserve control
    assert [r.reservation_id for r in _budget(tmp_path, rates).reservations()] == ["a", "b"]


@pytest.mark.parametrize("op", OWNER_OPS)
def test_c6g_stale_view_while_a_newer_reservation_holds_the_lock_is_not_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, op: str
) -> None:
    """Rule G: A reserves "a", B loads, A finishes "a" and reserves "second". B.op("a") ->
    "not_owner": second's lock identity (inode, mtime, bytes) unchanged, ledger unchanged, no
    I/O by B; a fresh C.reserve refuses "lock"; A completes "second" (control) and B, not
    poisoned, then reserves."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    a = _budget(tmp_path, rates)
    _, lock = _paths(tmp_path)
    a.reserve("a")
    b, b_io = _io_budget(tmp_path, rates)
    _finish(a, op, "a")
    a.reserve("second")
    assert lock.exists()
    assert _rows(b) == [("a", ReservationState.RESERVED, None)]
    spy = _lock_spy(monkeypatch, lock)
    _assert_refused_unchanged(b, op, "a", NOT_OWNER, b_io, spy, tmp_path)
    assert lock.exists(), "a stale finisher removed the newer reservation's lock"
    _assert_reserve_refused_lock(tmp_path, rates, "c")
    a.complete("second", Decimal("0.20"))
    assert not lock.exists()
    assert b.reserve("b").state == ReservationState.RESERVED
    reloaded = _budget(tmp_path, rates)
    assert reloaded.torn_tail is None
    assert [r.reservation_id for r in reloaded.reservations()] == ["a", "second", "b"]


# fail -> (expected reason for the new instance's complete / mark of "a", the reason its
# fresh reserve refuses): nothing reached disk -> "a" is RESERVED in its view -> not_owner,
# retained lock; the COMPLETED line reached disk -> "a" is terminal -> not_reserved, retained
# lock; a 12-byte partial line -> torn ledger -> ledger_torn first (rule B).
RETAINED_CASES: dict[str, tuple[str, str]] = {
    "write_fail": (NOT_OWNER, "lock"),
    "fsync_fail": (NOT_RESERVED, "lock"),
    "short12": (TORN, TORN),
}


@pytest.mark.parametrize("case", sorted(RETAINED_CASES))
def test_c6g_new_instance_cannot_finish_after_the_owner_failed_to_persist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    """Rules B / D / F / G: A reserves "a" and its complete(0.73) fails (write / fsync / short
    write of 12 bytes): "undurable", lock retained, A poisoned. A new instance N on the same
    files: N.complete("a") and N.mark("a", UNRESOLVED) refuse the pinned reason with no I/O, no
    lock event, ledger and lock identity unchanged; N.reserve of a fresh id refuses "lock" (or
    "ledger_torn") leaving the lock as it was; A stays poisoned."""
    reason, reserve_reason = RETAINED_CASES[case]
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    a, a_io = _io_budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    a.reserve("a")
    if case == "short12":
        a_io.short = 12
    else:
        a_io.fail = case.removesuffix("_fail")
    with pytest.raises(BudgetRefused) as exc0:
        a.complete("a", Decimal("0.73"))
    assert exc0.value.reason == UNDURABLE
    a_io.fail = None
    assert lock.exists()
    n, n_io = _io_budget(tmp_path, rates)
    expected_rows = {
        "write_fail": [("a", ReservationState.RESERVED, None)],
        "fsync_fail": [("a", ReservationState.COMPLETED, Decimal("0.73"))],
        "short12": [("a", ReservationState.RESERVED, None)],
    }[case]
    assert _rows(n) == expected_rows
    assert (n.torn_tail is not None) is (case == "short12")
    spy = _lock_spy(monkeypatch, lock)
    held = _lock_identity(lock)
    before = ledger.read_bytes()
    for op in ("complete", "mark-UNRESOLVED"):
        _assert_refused_unchanged(n, op, "a", reason, n_io, spy, tmp_path)
    with pytest.raises(BudgetRefused) as exc:
        n.reserve("n")
    assert exc.value.reason == reserve_reason
    assert n_io.io_calls() == 0, "the new instance wrote or fsynced"
    assert _lock_identity(lock) == held
    assert ledger.read_bytes() == before
    with pytest.raises(BudgetRefused) as exc_a:
        a.complete("a", Decimal("0.20"))
    assert exc_a.value.reason == UNDURABLE  # the owner stays poisoned


def _replace_lock(tmp_path: Path) -> None:
    """Simulate an operator or another process replacing the lock file: a new file (created
    while the old one still exists, so its inode differs) renamed over the lock path."""
    _, lock = _paths(tmp_path)
    other = tmp_path / "replacement.lock"
    other.write_bytes(b"replacement")
    os.replace(other, lock)


@pytest.mark.parametrize("change", ["replaced", "removed"])
@pytest.mark.parametrize("op", OWNER_OPS)
def test_c6g_owner_whose_lock_was_replaced_or_removed_is_not_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, op: str, change: str
) -> None:
    """Rule G: A reserves "a"; the test replaces the lock file (another inode) or removes it.
    A.op("a") -> "not_owner": no write / fsync, no lock open / unlink, ledger unchanged, the
    replacement lock untouched (inode, mtime, bytes) or no lock created; A is not poisoned:
    once the lock path is clear again A reserves a fresh id."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    a, a_io = _io_budget(tmp_path, rates)
    _, lock = _paths(tmp_path)
    a.reserve("a")
    original = _lock_identity(lock)
    assert original is not None
    if change == "replaced":
        _replace_lock(tmp_path)
        now = _lock_identity(lock)
        assert now is not None and now[1] != original[1], "the replacement kept the inode"
    else:
        lock.unlink()
    spy = _lock_spy(monkeypatch, lock)
    _assert_refused_unchanged(a, op, "a", NOT_OWNER, a_io, spy, tmp_path)
    if change == "replaced":
        assert lock.read_bytes() == b"replacement"
        lock.unlink()  # the operator clears the path
    else:
        assert not lock.exists(), "a not_owner refusal created a lock"
    assert _rows(a) == [("a", ReservationState.RESERVED, None)]
    assert a.reserve("b").state == ReservationState.RESERVED  # not poisoned


@pytest.mark.parametrize("op", OWNER_OPS)
def test_c6g_owner_finishes_while_another_instance_exists(
    tmp_path: Path, op: str
) -> None:
    """Control (rule G): B is loaded on the same files and does nothing; the owner A finishes
    "a" durably (write < fsync < unlink, nothing by B) and B then reserves a fresh id."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    a, a_io = _io_budget(tmp_path, rates)
    _, lock = _paths(tmp_path)
    a.reserve("a")
    b, b_io = _io_budget(tmp_path, rates)
    a_io.events.clear()
    _finish(a, op, "a")
    a_io.mark("returned")
    _assert_write_fsync_order(a_io.events, "a", _OP_STATE[op])
    assert b_io.io_calls() == 0
    assert not lock.exists()
    assert b.reserve("b").state == ReservationState.RESERVED
    assert [r.reservation_id for r in _budget(tmp_path, rates).reservations()] == ["a", "b"]


# ---------------------------------------------------------------- C1h rule H (lead 2026-12-19)

SCALAR = chr(0x1F600)  # one code point
PAIR = chr(0xD83D) + chr(0xDE00)  # two code points, the UTF-16 spelling of SCALAR
_HI, _LO = chr(0xD800), chr(0xDC00)

BAD_IDS: list[tuple[str, object]] = [
    ("empty", ""), ("none", None), ("int-0", 0), ("bool-true", True), ("bytes", b"r1"),
    ("list", ["r1"]), ("dict", {"r1": 1}),
    # F1 on b500fd4: a str containing a surrogate code point is outside the id domain.
    ("lone-high-surrogate", "a" + _HI + "b"), ("lone-low-surrogate", "a" + _LO + "b"),
    ("reversed-pair", PAIR[1] + PAIR[0]), ("adjacent-pair", PAIR),
    ("adjacent-pair-in-text", "r-" + PAIR + "-1"),
]
assert [len(v) for _, v in BAD_IDS[7:] if isinstance(v, str)] == [3, 3, 2, 2, 6]


class _SubStr(str):
    """A hashable str subclass: same hash and equality as its content."""


class _UnhashableStr(str):
    """A str subclass with valid scalar content whose instances are unhashable."""

    __hash__ = None  # type: ignore[assignment]


# F1 on 9fe3bcb: only an exact str is an id. Both subclasses carry the content "r1", which is
# the RESERVED id of the not_reserved rows and the lock holder of the lock-held reserve rows, so
# a hash / equality based acceptance would find, complete or duplicate it.
BAD_IDS += [("str-subclass", _SubStr("r1")), ("unhashable-str-subclass", _UnhashableStr("r1"))]
assert [type(v) for _, v in BAD_IDS[-2:]] == [_SubStr, _UnhashableStr]
assert all(v == "r1" for _, v in BAD_IDS[-2:])


def _assert_bad_id_unchanged(
    b: Budget, bad: object, io: IORecorder, spy: list[str], tmp_path: Path
) -> None:
    """b.reserve(bad) raises ValueError twice (the first changed nothing and did not poison):
    no write / fsync, no lock open / unlink / remove, ledger bytes, lock identity, torn view,
    bound and reservations unchanged."""
    ledger, lock = _paths(tmp_path)
    before = ledger.read_bytes() if ledger.exists() else b""
    lock_before = _lock_identity(lock)
    rows_before = _rows(b)
    torn_before = b.torn_tail
    calls = io.io_calls()
    seen = len(spy)
    for _ in range(2):
        with pytest.raises(ValueError):
            b.reserve(bad)  # type: ignore[arg-type]
    assert io.io_calls() == calls, f"reserve({bad!r}) wrote or fsynced"
    assert spy[seen:] == [], f"reserve({bad!r}) opened or removed the lock: {spy[seen:]}"
    assert (ledger.read_bytes() if ledger.exists() else b"") == before
    assert _lock_identity(lock) == lock_before, f"reserve({bad!r}) changed the lock file"
    assert _rows(b) == rows_before
    assert b.torn_tail == torn_before


@pytest.mark.parametrize("lock_held", [False, True], ids=["lock-free", "lock-held"])
@pytest.mark.parametrize("case", BAD_IDS, ids=lambda c: c[0])
def test_c1h_reserve_refuses_an_invalid_id_before_any_io(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: tuple[str, object], lock_held: bool
) -> None:
    """Rule H: r0 reserved and completed at 0.20; with lock_held, r1 reserved (its lock held).
    reserve(bad) -> ValueError (not "lock" while r1 holds the lock) with nothing changed and
    bound exact; not poisoned. Control: lock-free -> reserve("r2") succeeds; lock-held -> r1
    completes durably, then reserve("r2") succeeds; a fresh instance reloads every record
    intact (torn_tail None) with exactly the valid ids."""
    _, bad = case
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    b.reserve("r0")
    b.complete("r0", Decimal("0.20"))
    expected: list[Row] = [("r0", ReservationState.COMPLETED, Decimal("0.20"))]
    if lock_held:
        b.reserve("r1")
        expected.append(("r1", ReservationState.RESERVED, None))
        assert lock.exists()
    else:
        assert not lock.exists()
    bound = b.bound()
    assert bound == (Decimal("2.00") if lock_held else Decimal("1.50"))
    io.events.clear()
    spy = _lock_spy(monkeypatch, lock)
    _assert_bad_id_unchanged(b, bad, io, spy, tmp_path)
    assert b.bound() == bound
    assert _rows(b) == expected
    assert lock.exists() is lock_held
    if lock_held:
        b.complete("r1", Decimal("0.20"))  # the holder is unaffected
        expected[1] = ("r1", ReservationState.COMPLETED, Decimal("0.20"))
    assert b.reserve("r2").state == ReservationState.RESERVED  # not poisoned
    expected.append(("r2", ReservationState.RESERVED, None))
    reloaded = _budget(tmp_path, rates)
    assert reloaded.torn_tail is None
    assert _rows(reloaded) == expected


def test_c1h_invalid_id_on_a_torn_ledger_is_value_error(tmp_path: Path) -> None:
    """Order (rule H before rule B): on a torn ledger (r0's COMPLETED line half written) every
    BAD_IDS value raises ValueError, not "ledger_torn", with no write / fsync and the file and
    torn_tail unchanged; a valid fresh id then refuses "ledger_torn"."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    _, tail = _torn_completed(tmp_path, rates, "half")
    ledger, _ = _paths(tmp_path)
    data = ledger.read_bytes()
    b, io = _io_budget(tmp_path, rates)
    assert b.torn_tail == tail
    for _, bad in BAD_IDS:
        with pytest.raises(ValueError):
            b.reserve(bad)  # type: ignore[arg-type]
    assert io.io_calls() == 0
    assert ledger.read_bytes() == data
    assert b.torn_tail == tail
    with pytest.raises(BudgetRefused) as exc:
        b.reserve("r1")
    assert exc.value.reason == TORN


def test_c1h_invalid_id_on_a_poisoned_instance_is_value_error(tmp_path: Path) -> None:
    """Order (rule H before the poison check): after a failed complete write poisoned the
    instance, every BAD_IDS value raises ValueError, not "undurable", with no write / fsync,
    the ledger and the retained lock unchanged; a valid fresh id then refuses "undurable"."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    b.reserve("r0")
    io.fail = "write"
    with pytest.raises(BudgetRefused) as exc0:
        b.complete("r0", Decimal("0.73"))
    assert exc0.value.reason == UNDURABLE
    io.fail = None
    before = ledger.read_bytes()
    held = _lock_identity(lock)
    calls = io.io_calls()
    for _, bad in BAD_IDS:
        with pytest.raises(ValueError):
            b.reserve(bad)  # type: ignore[arg-type]
    assert io.io_calls() == calls
    assert ledger.read_bytes() == before
    assert _lock_identity(lock) == held
    with pytest.raises(BudgetRefused) as exc:
        b.reserve("r1")
    assert exc.value.reason == UNDURABLE


def test_c1h_invalid_id_at_the_call_limit_is_value_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Order (rule H before lock and count): ten reservations recorded (each completed); every
    BAD_IDS value raises ValueError, not "max_calls", with no write / fsync and no lock open or
    removal; a valid fresh id then refuses "max_calls" and a recorded id "duplicate_id"."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    for i in range(10):
        b.reserve(f"r{i}")
        b.complete(f"r{i}", Decimal("0.20"))
    before = ledger.read_bytes()
    io.events.clear()
    spy = _lock_spy(monkeypatch, lock)
    for _, bad in BAD_IDS:
        with pytest.raises(ValueError):
            b.reserve(bad)  # type: ignore[arg-type]
    assert io.io_calls() == 0
    assert spy == [], spy
    assert ledger.read_bytes() == before
    assert not lock.exists()
    with pytest.raises(BudgetRefused) as exc:
        b.reserve("r10")
    assert exc.value.reason == "max_calls"
    with pytest.raises(BudgetRefused) as exc2:
        b.reserve("r3")
    assert exc2.value.reason == DUP


ODD_IDS: list[tuple[str, str]] = [
    ("space", " "), ("padded", "  r 1 "), ("non-ascii", "caf\u00e9-r\u00f6"),
    ("emoji", SCALAR), ("emoji-in-text", "r-" + SCALAR + "-1"),
    ("bmp-edges", chr(0xD7FF) + chr(0xE000)), ("quote-backslash", 'q"b\\s'),
    ("newline", "line\nbreak"), ("tab", "a\tb"), ("nul", "a\x00b"), ("u2028", "a\u2028b"),
]


def _ids(b: Budget) -> list[str]:
    return [r.reservation_id for r in b.reservations()]


@pytest.mark.parametrize("case", ODD_IDS, ids=lambda c: c[0])
def test_c1h_every_valid_id_round_trips(
    tmp_path: Path, case: tuple[str, str]
) -> None:
    """Rule H round trip (writer and schema agree): reserve(odd) succeeds and is not trimmed
    or normalised; the RESERVED line is one physical line; complete(odd, 0.20) succeeds; a
    fresh instance reloads with torn_tail None, the identical id (equal str and equal length,
    checked after each step) and exact bound 1.50, refuses reserve(odd) as "duplicate_id" and
    reserves a fresh id."""
    _, rid = case
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    ledger, _ = _paths(tmp_path)
    r = b.reserve(rid)
    assert r.reservation_id == rid and len(r.reservation_id) == len(rid)
    assert type(r.reservation_id) is str
    data = ledger.read_bytes()
    assert data.endswith(b"\n") and data.count(b"\n") == 1, data
    assert _line(data)["reservation_id"] == rid
    reloaded = _budget(tmp_path, rates)
    assert reloaded.torn_tail is None
    assert _rows(reloaded) == [(rid, ReservationState.RESERVED, None)]
    assert [len(i) for i in _ids(reloaded)] == [len(rid)]
    assert [type(i) for i in _ids(reloaded)] == [str]
    b.complete(rid, Decimal("0.20"))
    data = ledger.read_bytes()
    assert data.count(b"\n") == 2, data
    reloaded = _budget(tmp_path, rates)
    assert reloaded.torn_tail is None
    assert _rows(reloaded) == [(rid, ReservationState.COMPLETED, Decimal("0.20"))]
    assert [len(i) for i in _ids(reloaded)] == [len(rid)]
    assert reloaded.bound() == Decimal("1.50")  # 1.00 + max(0.20, worst 0.50)
    with pytest.raises(BudgetRefused) as exc:
        reloaded.reserve(rid)
    assert exc.value.reason == DUP
    assert reloaded.reserve("fresh").state == ReservationState.RESERVED


def test_c1h_adjacent_surrogate_pair_is_refused_not_the_scalar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F1 on b500fd4 (Codex's counterexample). SCALAR reserved and completed at 0.20. Each step
    asserted where it happens: reserve(PAIR) -> ValueError (not "duplicate_id": the pair is not
    combined into SCALAR) with no write / fsync, no lock event, ledger bytes, bound and
    reservations unchanged; reserve(SCALAR) -> "duplicate_id". After a restart the reload is
    intact with the one-code-point id SCALAR, reserve(PAIR) is still ValueError with no I/O,
    reserve(SCALAR) "duplicate_id", and a fresh id reserves."""
    assert len(SCALAR) == 1 and len(PAIR) == 2 and SCALAR != PAIR
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    assert b.reserve(SCALAR).reservation_id == SCALAR
    b.complete(SCALAR, Decimal("0.20"))
    expected: list[Row] = [(SCALAR, ReservationState.COMPLETED, Decimal("0.20"))]
    assert b.bound() == Decimal("1.50")
    io.events.clear()
    spy = _lock_spy(monkeypatch, lock)
    _assert_bad_id_unchanged(b, PAIR, io, spy, tmp_path)
    assert _rows(b) == expected
    assert b.bound() == Decimal("1.50")
    with pytest.raises(BudgetRefused) as exc:
        b.reserve(SCALAR)
    assert exc.value.reason == DUP
    reloaded, io2 = _io_budget(tmp_path, rates)
    assert reloaded.torn_tail is None
    assert _rows(reloaded) == expected
    assert _ids(reloaded) == [SCALAR] and len(_ids(reloaded)[0]) == 1
    _assert_bad_id_unchanged(reloaded, PAIR, io2, spy, tmp_path)
    with pytest.raises(BudgetRefused) as exc2:
        reloaded.reserve(SCALAR)
    assert exc2.value.reason == DUP
    assert reloaded.reserve("fresh").state == ReservationState.RESERVED


def test_c1h_refused_pair_records_nothing_then_the_scalar_reserves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Empty ledger: reserve(PAIR) -> ValueError with no ledger file, no lock and no I/O; then
    reserve(SCALAR) succeeds (not "duplicate_id"), the line carries SCALAR, complete(SCALAR)
    succeeds, and a fresh instance reloads the one-code-point id SCALAR, not PAIR."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    spy = _lock_spy(monkeypatch, lock)
    _assert_bad_id_unchanged(b, PAIR, io, spy, tmp_path)
    assert not ledger.exists() and not lock.exists()
    assert _rows(b) == []
    r = b.reserve(SCALAR)
    assert r.reservation_id == SCALAR and len(r.reservation_id) == 1
    assert _line(ledger.read_bytes())["reservation_id"] == SCALAR
    b.complete(SCALAR, Decimal("0.20"))
    reloaded = _budget(tmp_path, rates)
    assert reloaded.torn_tail is None
    assert _ids(reloaded) == [SCALAR]
    assert _ids(reloaded) != [PAIR]


# (case id, the bad RESERVED line's bytes for id "r1") - F1 on b500fd4, the schema side of the
# id domain. json.dumps escapes a lone surrogate as \\udXXX; the raw bytes are invalid UTF-8.
_SURR_LINE_RAW = (
    b'{"reservation_id": "r1-\xed\xa0\x80", "state": "RESERVED", "worst_case": "0.50", '
    b'"final_cost": null}\n'
)
SURROGATE_ID_LINES: list[tuple[str, bytes]] = [
    ("escaped-lone-high", _rec("r1-" + _HI, "RESERVED", "0.50", None)),
    ("escaped-lone-low", _rec("r1-" + _LO, "RESERVED", "0.50", None)),
    ("escaped-reversed-pair", _rec(PAIR[1] + PAIR[0], "RESERVED", "0.50", None)),
    ("raw-surrogate-bytes", _SURR_LINE_RAW),
]


@pytest.mark.parametrize("lock_present", [False, True], ids=["no-lock", "lock"])
@pytest.mark.parametrize("case", SURROGATE_ID_LINES, ids=lambda c: c[0])
def test_c1h_surrogate_id_record_is_a_malformed_ledger(
    tmp_path: Path, case: tuple[str, bytes], lock_present: bool
) -> None:
    """Record schema = rule H's id domain: after a valid prefix (r0 RESERVED + COMPLETED at
    0.20), a RESERVED line whose id decodes to an unpaired or reversed surrogate, or carries
    raw surrogate bytes, is malformed (rule B): constructor ok, torn_tail = that line,
    reservations() = the prefix, reserve / complete / mark / bound -> "ledger_torn" with no
    write, fsync or lock change, the file unchanged."""
    _, bad = case
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    ledger, lock = _paths(tmp_path)
    ledger.write_bytes(
        _rec("r0", "RESERVED", "0.50", None) + _rec("r0", "COMPLETED", "0.50", "0.20") + bad
    )
    if lock_present:
        lock.write_bytes(b"")
    rows: list[Row] = [("r0", ReservationState.COMPLETED, Decimal("0.20"))]
    _assert_torn(tmp_path, rates, rows, bad, lock_present=lock_present)


def test_c1h_escaped_pair_record_is_the_scalar_id(tmp_path: Path) -> None:
    """Control for the schema rows: a line whose id is the escaped pair "\\ud83d\\ude00" (as
    json.dumps writes SCALAR) is intact and loads as the one-code-point SCALAR; reserve(SCALAR)
    is "duplicate_id", reserve(PAIR) ValueError, and a fresh id reserves."""
    line = _rec(SCALAR, "RESERVED", "0.50", None) + _rec(SCALAR, "COMPLETED", "0.50", "0.20")
    assert b"\\ud83d\\ude00" in line
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    ledger, _ = _paths(tmp_path)
    ledger.write_bytes(line)
    b = _budget(tmp_path, rates)
    assert b.torn_tail is None
    assert _rows(b) == [(SCALAR, ReservationState.COMPLETED, Decimal("0.20"))]
    assert len(_ids(b)[0]) == 1
    with pytest.raises(BudgetRefused) as exc:
        b.reserve(SCALAR)
    assert exc.value.reason == DUP
    with pytest.raises(ValueError):
        b.reserve(PAIR)
    assert ledger.read_bytes() == line
    assert b.reserve("fresh").state == ReservationState.RESERVED


# ------------------------------- C1h complete / mark with any non-recorded id value (F1 on 53d5da6)


def _finish_any(b: Budget, op: str, rid: object, final: object = None) -> None:
    """complete(rid, final or 0.20) / mark(rid, INCONCLUSIVE / UNRESOLVED) with an untyped id."""
    if op == "complete":
        b.complete(rid, Decimal("0.20") if final is None else final)  # type: ignore[arg-type]
    else:
        b.mark(rid, ReservationState(_OP_STATE[op]))  # type: ignore[arg-type]


@pytest.mark.parametrize("op", OWNER_OPS)
@pytest.mark.parametrize("case", BAD_IDS, ids=lambda c: c[0])
def test_c1h_complete_or_mark_with_a_non_recorded_id_value_is_not_reserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: tuple[str, object], op: str
) -> None:
    """Rules F / H (F1 on 53d5da6): r0 completed at 0.20, r1 reserved by the same instance (its
    lock held). complete / mark(INCONCLUSIVE) / mark(UNRESOLVED) with each BAD_IDS value - "",
    None, 0, True, bytes, an unhashable list or dict, surrogate strs - raise
    BudgetRefused("not_reserved") (never TypeError / ValueError), twice, with no write / fsync,
    no lock event, ledger bytes, lock identity, torn view, bound 2.00 and reservations
    unchanged; not poisoned: the owner then finishes r1 with the same operation (durable, lock
    released) and a fresh id reserves."""
    _, bad = case
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    b.reserve("r0")
    b.complete("r0", Decimal("0.20"))
    b.reserve("r1")
    rows: list[Row] = [("r0", ReservationState.COMPLETED, Decimal("0.20")),
                       ("r1", ReservationState.RESERVED, None)]
    assert b.bound() == Decimal("2.00")
    before = ledger.read_bytes()
    held = _lock_identity(lock)
    io.events.clear()
    spy = _lock_spy(monkeypatch, lock)
    for _ in range(2):
        with pytest.raises(BudgetRefused) as exc:
            _finish_any(b, op, bad)
        assert exc.value.reason == NOT_RESERVED, f"{op}({bad!r})"
    assert io.io_calls() == 0, f"{op}({bad!r}) wrote or fsynced"
    assert spy == [], f"{op}({bad!r}) opened or removed the lock: {spy}"
    assert ledger.read_bytes() == before
    assert _lock_identity(lock) == held
    assert b.torn_tail is None
    assert b.bound() == Decimal("2.00")
    assert _rows(b) == rows
    _finish(b, op, "r1")  # not poisoned: the owner's transition proceeds
    assert not lock.exists()
    assert b.reserve("r2").state == ReservationState.RESERVED
    reloaded = _budget(tmp_path, rates)
    assert reloaded.torn_tail is None
    assert [r.reservation_id for r in reloaded.reservations()] == ["r0", "r1", "r2"]


def test_c1h_non_recorded_id_value_keeps_the_complete_mark_check_order(tmp_path: Path) -> None:
    """Order for complete / mark is unchanged whatever the id value (each call asserted where it
    happens, no write / fsync anywhere): with r0 RESERVED (lock held), for every BAD_IDS value
    complete(bad, Decimal("-0.01")) and mark(bad, RESERVED / COMPLETED) raise ValueError (rule
    E / the mark state check first), and complete(bad, 0.20) / mark(bad, terminal) refuse
    "not_reserved"; the ledger and the lock are unchanged and r0 then completes."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    b.reserve("r0")
    before = ledger.read_bytes()
    held = _lock_identity(lock)
    io.events.clear()
    for _, bad in BAD_IDS:
        with pytest.raises(ValueError):
            b.complete(bad, Decimal("-0.01"))  # type: ignore[arg-type]
        for state in (ReservationState.RESERVED, ReservationState.COMPLETED):
            with pytest.raises(ValueError):
                b.mark(bad, state)  # type: ignore[arg-type]
        for op in OWNER_OPS:
            with pytest.raises(BudgetRefused) as exc:
                _finish_any(b, op, bad)
            assert exc.value.reason == NOT_RESERVED, f"{op}({bad!r})"
        assert io.io_calls() == 0
    assert ledger.read_bytes() == before
    assert _lock_identity(lock) == held
    b.complete("r0", Decimal("0.20"))
    assert not lock.exists()


def test_c1h_non_recorded_id_value_on_a_torn_ledger_is_ledger_torn(tmp_path: Path) -> None:
    """Order (rule B before rule F, whatever the id): on a torn ledger (r0's COMPLETED line half
    written) complete / mark with every BAD_IDS value refuse "ledger_torn" (not not_reserved,
    not TypeError) with no write / fsync, the file and torn_tail unchanged."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    _, tail = _torn_completed(tmp_path, rates, "half")
    ledger, _ = _paths(tmp_path)
    data = ledger.read_bytes()
    b, io = _io_budget(tmp_path, rates)
    assert b.torn_tail == tail
    for _, bad in BAD_IDS:
        for op in OWNER_OPS:
            with pytest.raises(BudgetRefused) as exc:
                _finish_any(b, op, bad)
            assert exc.value.reason == TORN, f"{op}({bad!r})"
    assert io.io_calls() == 0
    assert ledger.read_bytes() == data
    assert b.torn_tail == tail


def test_c1h_non_recorded_id_value_on_a_poisoned_instance_is_undurable(tmp_path: Path) -> None:
    """Order (the poison check before rule F, whatever the id): after a failed complete write
    poisoned the instance, complete / mark with every BAD_IDS value refuse "undurable" (not
    not_reserved, not TypeError) with no write / fsync, the ledger and the retained lock
    unchanged."""
    rates = _rates({"platform": Decimal("0.10")}, "1.00")
    b, io = _io_budget(tmp_path, rates)
    ledger, lock = _paths(tmp_path)
    b.reserve("r0")
    io.fail = "write"
    with pytest.raises(BudgetRefused) as exc0:
        b.complete("r0", Decimal("0.73"))
    assert exc0.value.reason == UNDURABLE
    io.fail = None
    before = ledger.read_bytes()
    held = _lock_identity(lock)
    calls = io.io_calls()
    for _, bad in BAD_IDS:
        for op in OWNER_OPS:
            with pytest.raises(BudgetRefused) as exc:
                _finish_any(b, op, bad)
            assert exc.value.reason == UNDURABLE, f"{op}({bad!r})"
    assert io.io_calls() == calls
    assert ledger.read_bytes() == before
    assert _lock_identity(lock) == held


# ---------------------------------------------------------------- C7 (v1r29, Codex 68b10df8 R2)

#: Expected values are computed in this exact context, never in the ambient one under test.
_EXACT = decimal.Context(prec=200, traps=[decimal.Inexact, decimal.Rounded])

#: (fixed, per-minute rate, ambient context, accepted) - the mathematical total is
#: fixed + 5 x rate.
CAP_CONTEXT_CASES = pytest.mark.parametrize(
    ("fixed", "rate", "context", "accepted"),
    [
        ("50", "0", decimal.Context(), True),
        ("50", "0", decimal.Context(prec=2), True),
        ("49.80", "0.04", decimal.Context(prec=2), True),
        ("50.01", "0", decimal.Context(), False),
        ("50.000000000000000000000000001", "0", decimal.Context(), False),
        ("49.9", "0.04", decimal.Context(prec=2), False),
        ("49.99", "0.003", decimal.Context(prec=3, rounding=decimal.ROUND_FLOOR), False),
        ("49.99", "0.003", decimal.Context(prec=3, traps=[decimal.Inexact]), False),
    ],
    ids=["exact-cap-default", "exact-cap-prec2", "exact-cap-sum-prec2", "cent-over-default",
         "tiny-over-default-prec28", "total-50.10-prec2", "total-50.005-floor-prec3",
         "total-50.005-inexact-trapped-prec3"],
)


@CAP_CONTEXT_CASES
def test_c7_cap_decision_is_exact_whatever_the_ambient_decimal_context(
    tmp_path: Path, fixed: str, rate: str, context: decimal.Context, accepted: bool
) -> None:
    """SCAFFOLDING at red: Budget / Rates.parse raise NotImplementedError. C6 refuses when the
    MATHEMATICAL fixed + reservations + worst case exceeds the cap; the caller's Decimal context
    (precision, rounding, traps) never changes the decision. Under the ambient context, each at
    its own step: bound() and worst_case() are exact; an over-cap reservation is refused "cap"
    with no ledger line, no recorded reservation and the lock released; exactly the cap is
    accepted and recorded at the exact worst case."""
    worst = _EXACT.multiply(Decimal(rate), 5)
    assert (_EXACT.add(Decimal(fixed), worst) <= CAP) == accepted  # the case is what it claims
    ledger, lock = _paths(tmp_path)
    with decimal.localcontext(context):
        rates = _rates({"platform": Decimal(rate)}, fixed)
        b = _budget(tmp_path, rates)
        assert b.bound() == Decimal(fixed)
        assert b.worst_case() == worst
        if accepted:
            r = b.reserve("r0")
            assert r.state == ReservationState.RESERVED
            assert r.worst_case == worst
            assert len(_ledger_lines(tmp_path)) == 1
            assert lock.exists()
        else:
            with pytest.raises(BudgetRefused) as exc:
                b.reserve("r0")
            assert exc.value.reason == "cap"
            assert not ledger.exists() or _ledger_lines(tmp_path) == []
            assert not lock.exists(), "a refused reservation must not leave the lock held"
            assert b.reservations() == []
    assert decimal.getcontext().prec == 28, "the test must not leak its context"


def test_c7_accumulated_reservations_and_reload_are_exact_at_low_precision(
    tmp_path: Path,
) -> None:
    """SCAFFOLDING at red: Budget / Rates.parse raise NotImplementedError. Under an ambient
    context of precision 3 (ROUND_HALF_EVEN): fixed 45.0 and worst case 5 x 0.201 = 1.005.
    Each step asserts the exact running bound (45 + n x 1.005) and the exact recorded worst case
    "1.005" in the ledger; after four completed reservations the bound is 49.020 and a fifth
    (mathematically 50.025) is refused "cap" with no new line and the lock released. A reloaded
    instance under the same context reports the same exact bound and refuses the same way."""
    ledger, lock = _paths(tmp_path)
    with decimal.localcontext(decimal.Context(prec=3)):
        rates = _rates({"platform": Decimal("0.201")}, "45.0")
        b = _budget(tmp_path, rates)
        assert b.worst_case() == Decimal("1.005")
        for i in range(4):
            r = b.reserve(f"r{i}")
            assert r.worst_case == Decimal("1.005")
            running = _EXACT.add(Decimal("45.0"), _EXACT.multiply(i + 1, Decimal("1.005")))
            assert b.bound() == running
            b.complete(f"r{i}", Decimal("0"))
            assert json.loads(_ledger_lines(tmp_path)[-1])["worst_case"] == "1.005"
        assert b.bound() == Decimal("49.020")
        lines_before = _ledger_lines(tmp_path)
        with pytest.raises(BudgetRefused) as exc:
            b.reserve("r4")
        assert exc.value.reason == "cap"
        assert _ledger_lines(tmp_path) == lines_before
        assert not lock.exists()
        reloaded = _budget(tmp_path, rates)
        assert reloaded.bound() == Decimal("49.020")
        with pytest.raises(BudgetRefused) as exc2:
            reloaded.reserve("r4")
        assert exc2.value.reason == "cap"
        assert _ledger_lines(tmp_path) == lines_before
        assert not lock.exists()


# ---------------------------------------------------------------- C7b (v1r30, Codex c31db959 R2)

#: Operands are built in this wide exact context (both traps set, so construction never
#: rounds), then used OUTSIDE it; the oracle below is an independent Fraction computation.
_WIDE = decimal.Context(prec=5000, traps=[decimal.Inexact, decimal.Rounded])


def _near(base: str, delta: str, sign: int) -> str:
    """format(base + sign x delta, "f"), computed exactly in `_WIDE`."""
    op = _WIDE.add if sign > 0 else _WIDE.subtract
    return format(op(Decimal(base), Decimal(delta)), "f")


#: (fixed, per-minute rate, ambient context, accepted). The mathematical total is
#: fixed + 5 x rate. At scale 1E-110 the operands exceed cb0e135's 100-digit internal
#: precision; at 1E-1000 and 1E-3000 they exceed any small fixed precision bump.
HIGH_PRECISION_CASES = pytest.mark.parametrize(
    ("fixed", "rate", "context", "accepted"),
    [
        (_near("49", "5E-110", 1), _near("0.2", "1E-110", -1), decimal.Context(), True),
        (_near("49", "6E-110", 1), _near("0.2", "1E-110", -1), decimal.Context(), False),
        (_near("49", "4E-110", 1), _near("0.2", "1E-110", -1), decimal.Context(), True),
        (_near("49", "5E-110", 1), _near("0.2", "1E-110", -1), decimal.Context(prec=2), True),
        (_near("49", "6E-110", 1), _near("0.2", "1E-110", -1), decimal.Context(prec=2), False),
        (_near("49", "5E-1000", 1), _near("0.2", "1E-1000", -1), decimal.Context(), True),
        (_near("49", "6E-1000", 1), _near("0.2", "1E-1000", -1), decimal.Context(), False),
        (_near("49", "5E-3000", 1), _near("0.2", "1E-3000", -1), decimal.Context(), True),
        (_near("49", "6E-3000", 1), _near("0.2", "1E-3000", -1), decimal.Context(), False),
    ],
    ids=["hp110-exact-cap", "hp110-over-by-1e-110", "hp110-under-by-1e-110",
         "hp110-exact-cap-prec2", "hp110-over-prec2", "hp1000-exact-cap", "hp1000-over",
         "hp3000-exact-cap", "hp3000-over"],
)


def _fraction_total(fixed: str, rate: str) -> Fraction:
    return Fraction(Decimal(fixed)) + 5 * Fraction(Decimal(rate))


@HIGH_PRECISION_CASES
def test_c7b_high_precision_cap_boundary_is_exact(
    tmp_path: Path, fixed: str, rate: str, context: decimal.Context, accepted: bool
) -> None:
    """SCAFFOLDING at red: Budget / Rates.parse raise NotImplementedError. C6 at operands wider
    than any fixed internal precision: exactly 50 is accepted and the neighbouring 50 + 1E-k is
    refused, whatever the ambient context. The independent Fraction oracle first pins each
    case (== 50, > 50 or < 50). Then, under the ambient context, each at its own step: bound()
    and worst_case() equal the oracle exactly; an exact-cap or under-cap reservation is
    accepted, recorded at the exact worst case (ledger string = format(worst, "f")) and holds
    the lock; an over-cap one is refused "cap" with no ledger line and the lock released."""
    total = _fraction_total(fixed, rate)
    assert (total <= Fraction(CAP)) == accepted
    worst_fraction = 5 * Fraction(Decimal(rate))
    ledger, lock = _paths(tmp_path)
    with decimal.localcontext(context):
        rates = _rates({"platform": Decimal(rate)}, fixed)
        b = _budget(tmp_path, rates)
        assert Fraction(b.bound()) == Fraction(Decimal(fixed))
        assert Fraction(b.worst_case()) == worst_fraction
        if accepted:
            r = b.reserve("r0")
            assert r.state == ReservationState.RESERVED
            assert Fraction(r.worst_case) == worst_fraction
            lines = _ledger_lines(tmp_path)
            assert len(lines) == 1
            assert Fraction(Decimal(json.loads(lines[0])["worst_case"])) == worst_fraction
            assert Fraction(b.bound()) == total
            assert lock.exists()
        else:
            with pytest.raises(BudgetRefused) as exc:
                b.reserve("r0")
            assert exc.value.reason == "cap"
            assert not ledger.exists() or _ledger_lines(tmp_path) == []
            assert not lock.exists(), "a refused reservation must not leave the lock held"
            assert b.reservations() == []
    assert decimal.getcontext().prec == 28, "the test must not leak its context"


def test_c7b_high_precision_exact_cap_through_accumulation_and_reload(tmp_path: Path) -> None:
    """SCAFFOLDING at red: Budget / Rates.parse raise NotImplementedError. Rate 0.2 - 1E-110
    (worst case 1 - 5E-110) and fixed 48 + 1E-109: two reservations reach EXACTLY 50 (Fraction
    oracle). Each step: r0 accepted; completed at 0, it counts at its exact worst case; a
    reloaded instance reads the same exact bound from the ledger strings; r1 (total exactly 50)
    is accepted on the reloaded instance and the bound is exactly 50; after completing r1, a
    second reload reports exactly 50 and r2 is refused "cap" with the ledger unchanged and the
    lock released."""
    rate = _near("0.2", "1E-110", -1)
    fixed = _near("48", "1E-109", 1)
    worst = 5 * Fraction(Decimal(rate))
    assert Fraction(Decimal(fixed)) + 2 * worst == Fraction(CAP)
    _, lock = _paths(tmp_path)
    rates = _rates({"platform": Decimal(rate)}, fixed)
    b = _budget(tmp_path, rates)
    b.reserve("r0")
    b.complete("r0", Decimal("0"))
    assert Fraction(b.bound()) == Fraction(Decimal(fixed)) + worst
    reloaded = _budget(tmp_path, rates)
    assert Fraction(reloaded.bound()) == Fraction(Decimal(fixed)) + worst
    r1 = reloaded.reserve("r1")
    assert Fraction(r1.worst_case) == worst
    assert Fraction(reloaded.bound()) == Fraction(CAP)
    reloaded.complete("r1", Decimal("0"))
    again = _budget(tmp_path, rates)
    assert Fraction(again.bound()) == Fraction(CAP)
    for line in _ledger_lines(tmp_path):
        assert Fraction(Decimal(json.loads(line)["worst_case"])) == worst
    lines_before = _ledger_lines(tmp_path)
    with pytest.raises(BudgetRefused) as exc:
        again.reserve("r2")
    assert exc.value.reason == "cap"
    assert _ledger_lines(tmp_path) == lines_before
    assert not lock.exists()
