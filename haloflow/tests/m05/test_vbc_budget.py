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
"""

from __future__ import annotations

import json
import threading
from decimal import Decimal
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
    with pytest.raises((TypeError, ValueError)):
        b.complete("r0", 0.3)  # type: ignore[arg-type]
