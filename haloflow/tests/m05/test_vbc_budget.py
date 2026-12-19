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
    Red: SCAFFOLDING.
"""

from __future__ import annotations

import functools
import json
import os
import stat
import threading
from collections.abc import Callable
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
