"""VB1 pure units (no database): T40, the late-observation rule, T62, normalisation, T31.

Governing: v1r5 sections 3.2, 4.2, 4.3, 5.5 and 7; v1r6 A5 (5: unreachable inputs are fed
to the REAL classifier and must raise). The oracles below are written out independently of
the implementation; each `*_control` test runs the SAME checking function against a hand-built
reference and against a one-entry mutation, to show the assertion is live (v1r5 9.4).
"""

from __future__ import annotations

import ast
import hashlib
import itertools
import json
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from haloflow.m05 import vb_booking as vb
from haloflow.m05.vb_contract import Appointment, BookRaw, BookRawKind, Capabilities

# --- T40: attribution oracle (v1r5 4.3), 2 x 7 x 4 x 3 = 168 inputs --------------------------

_ANY = None
_ROWS: tuple[tuple[int, set[bool] | None, set[str], set[str] | None, set[str] | None, str],
             ...] = (
    (1, {True}, {"OCC_OURS_A"}, _ANY, {"EQ"}, "FOUND"),
    (2, {True}, {"OCC_OURS_A"}, _ANY, {"NE", "CU"}, "UNDETERMINED"),
    (3, {False}, {"OCC_OURS_A"}, _ANY, _ANY, "UNDETERMINED"),
    (4, _ANY, {"OCC_OURS_I"}, _ANY, _ANY, "UNDETERMINED"),
    (5, _ANY, {"OPEN"}, {"L0"}, _ANY, "ABSENT"),
    (6, _ANY, {"OPEN"}, {"L1", "LN", "LU"}, _ANY, "UNDETERMINED"),
    (7, _ANY, {"OCC_OTHER"}, {"L0"}, _ANY, "ABSENT"),
    (8, _ANY, {"OCC_OTHER"}, {"L1", "LN", "LU"}, _ANY, "UNDETERMINED"),
    (9, _ANY, {"NF", "UNK"}, _ANY, _ANY, "UNDETERMINED"),
    (10, {True}, {"NA"}, {"L1"}, {"EQ"}, "FOUND"),
    (11, {True}, {"NA"}, {"L1"}, {"NE", "CU"}, "UNDETERMINED"),
    (12, {False}, {"NA"}, {"L1"}, _ANY, "UNDETERMINED"),
    (13, _ANY, {"NA"}, {"L0"}, _ANY, "ABSENT"),
    (14, _ANY, {"NA"}, {"LN", "LU"}, _ANY, "UNDETERMINED"),
)
_INPUTS = list(itertools.product((True, False), vb.SlotClass, vb.ListClass, vb.CorrClass))
Classifier = Callable[[bool, vb.SlotClass, vb.ListClass, vb.CorrClass], vb.Attribution]


def _expected_attribution(a: bool, s: vb.SlotClass, lst: vb.ListClass,
                          c: vb.CorrClass) -> vb.Attribution:
    hits = [r for r in _ROWS
            if (r[1] is None or a in r[1]) and s.value in r[2]
            and (r[3] is None or lst.value in r[3]) and (r[4] is None or c.value in r[4])]
    assert len(hits) == 1, (a, s, lst, c, [h[0] for h in hits])  # the oracle is a partition
    return vb.Attribution(hits[0][5])


def _check_attribution(classify: Classifier) -> None:
    assert len(_INPUTS) == 168
    for a, s, lst, c in _INPUTS:
        got = classify(a, s, lst, c)
        want = _expected_attribution(a, s, lst, c)
        assert got is want, f"input A={a} S={s.value} L={lst.value} C={c.value}: " \
                            f"expected {want.value}, got {got.value}"
        assert not (not a and got is vb.Attribution.FOUND)  # FOUND needs correlation reading


def test_vb1_t40_attribution_all_168_inputs() -> None:
    _check_attribution(vb.classify_attribution)


def test_vb1_t40_attribution_control() -> None:
    """Live control: the checker passes a correct reference and catches a one-row mutation
    and a shuffled-rule-order variant that changes one result."""
    _check_attribution(_expected_attribution)

    def mutated(a: bool, s: vb.SlotClass, lst: vb.ListClass, c: vb.CorrClass) -> vb.Attribution:
        if (s, lst) == (vb.SlotClass.OPEN, vb.ListClass.L1):  # row 6 -> ABSENT (wrong)
            return vb.Attribution.ABSENT
        return _expected_attribution(a, s, lst, c)

    with pytest.raises(AssertionError, match="S=OPEN L=L1"):
        _check_attribution(mutated)

    def first_match_shuffled(a: bool, s: vb.SlotClass, lst: vb.ListClass,
                             c: vb.CorrClass) -> vb.Attribution:
        # first-match over a reordered, over-broad table (row 13 widened to every L) must be
        # caught: NA + L1 + EQ would return ABSENT instead of FOUND
        if s is vb.SlotClass.NA:
            return vb.Attribution.ABSENT
        return _expected_attribution(a, s, lst, c)

    with pytest.raises(AssertionError, match="S=NA"):
        _check_attribution(first_match_shuffled)


# --- late-observation rule (v1r5 5.5; probe 2; v1r6 A5.5) ------------------------------------

_OP = "00000000-0000-4000-8000-0000000000aa"
_LATE_OBS: tuple[tuple[vb.ObsKind, str | None], ...] = (
    (vb.ObsKind.BOOKED, "R1"), (vb.ObsKind.BOOKED, "R2"), (vb.ObsKind.CONFLICT, None),
    (vb.ObsKind.REJECTED, None), (vb.ObsKind.UNKNOWN, None))


def _reachable(op: vb.OpTerminal, st: str | None) -> bool:
    if op is vb.OpTerminal.VERIFIED:
        return st is not None
    if op is vb.OpTerminal.FAILED:
        return st is None
    return True


_LATE_ALL = [(op, st, k, r) for op in vb.OpTerminal for st in (None, "R1")
             for k, r in _LATE_OBS]
_LATE_REACHABLE = [x for x in _LATE_ALL if _reachable(x[0], x[1])]
_LATE_UNREACHABLE = [x for x in _LATE_ALL if not _reachable(x[0], x[1])]


def _expected_late(op: vb.OpTerminal, st: str | None, kind: vb.ObsKind,
                   ref: str | None) -> tuple[str, vb.Disposition, str | None, str]:
    """(rule, disposition, item reason, discriminator), written from the v1r5 5.5 table."""
    verified = op is vb.OpTerminal.VERIFIED
    if kind is vb.ObsKind.BOOKED:
        assert ref is not None
        if ref == st:
            if verified:
                return "LO1", vb.Disposition.CONSISTENT, None, ""
            return "LO2", vb.Disposition.KNOWN_UNRESOLVED, None, ""
        if verified:
            return "LO4", vb.Disposition.DIVERGENT, "late_write_after_resolution", ref
        return "LO3", vb.Disposition.LATE_WRITE, "late_write_after_resolution", ref
    if kind in (vb.ObsKind.CONFLICT, vb.ObsKind.REJECTED):
        if verified:
            return "LO5", vb.Disposition.DIVERGENT, "late_result_contradiction", _OP
        return "LO6", vb.Disposition.NO_EFFECT, None, ""
    return "LO7", vb.Disposition.NO_INFO, None, ""


LateRule = Callable[[vb.OpTerminal, str | None, vb.ObsKind, str | None, str], vb.LateDecision]


def _check_late(rule: LateRule) -> None:
    assert len(_LATE_REACHABLE) == 20 and len(_LATE_UNREACHABLE) == 10
    for op, st, kind, ref in _LATE_REACHABLE:
        got = rule(op, st, kind, ref, _OP)
        want = _expected_late(op, st, kind, ref)
        assert (got.rule, got.disposition, got.item_reason, got.discriminator) == want, \
            f"op={op.value} st={st} obs={kind.value}:{ref}: expected {want}, got {got}"
        if kind is vb.ObsKind.BOOKED:  # an item exactly when ref differs from the stored ref
            assert (got.item_reason is not None) == (ref != st)
    for op, st, kind, ref in _LATE_UNREACHABLE:
        with pytest.raises(vb.UnreachableLateInput):
            rule(op, st, kind, ref, _OP)


def _reference_late(op: vb.OpTerminal, st: str | None, kind: vb.ObsKind, ref: str | None,
                    op_id: str) -> vb.LateDecision:
    if not _reachable(op, st):
        raise vb.UnreachableLateInput(f"{op.value} st={st}")
    r, d, item, disc = _expected_late(op, st, kind, ref)
    return vb.LateDecision(r, d, item, disc.replace(_OP, op_id))


def test_vb1_t40_late_rule_reachable_and_unreachable() -> None:
    _check_late(vb.late_rule)


def test_vb1_t40_late_rule_control() -> None:
    _check_late(_reference_late)

    def no_lo2(op: vb.OpTerminal, st: str | None, kind: vb.ObsKind, ref: str | None,
               op_id: str) -> vb.LateDecision:  # LO2 folded into LO3 (would raise an item)
        d = _reference_late(op, st, kind, ref, op_id)
        if d.rule == "LO2":
            return vb.LateDecision("LO3", vb.Disposition.LATE_WRITE,
                                   "late_write_after_resolution", ref or "")
        return d

    with pytest.raises(AssertionError, match="UNRESOLVED st=R1 obs=BOOKED:R1"):
        _check_late(no_lo2)

    def accepts_unreachable(op: vb.OpTerminal, st: str | None, kind: vb.ObsKind,
                            ref: str | None, op_id: str) -> vb.LateDecision:
        if not _reachable(op, st):
            return vb.LateDecision("LO7", vb.Disposition.NO_INFO, None, "")
        return _reference_late(op, st, kind, ref, op_id)

    with pytest.raises(pytest.fail.Exception):
        _check_late(accepts_unreachable)


# --- T62: canonical digest (v1r5 3.2) --------------------------------------------------------

_T62_TUPLE = ("vb1-c1", "syn-clinic-a", "00000000-0000-4000-8000-000000000001", "op-0001",
              "ab" * 32, "P1", "VT-1", "PR-1", "D-NY", "L-1", "SLOT-NY-0001",
              "2027-03-15T14:30:00Z", "2027-03-15T15:00:00Z")
_T62_BYTES = (b'["vb1-c1","syn-clinic-a","00000000-0000-4000-8000-000000000001","op-0001",'
              b'"abababababababababababababababababababababababababababababababab","P1",'
              b'"VT-1","PR-1","D-NY","L-1","SLOT-NY-0001","2027-03-15T14:30:00Z",'
              b'"2027-03-15T15:00:00Z"]')
_T62_SHA = "d8342a0472fc561b16199b1550f4df4d9dff2a72183f52fc511bc553c00ae4ae"
_T62_NONASCII = ("vb1-c1", "clínica-a", "s", "o", "00" * 32, "p", "v", "pr", "d", "l",
                 "sl", "2027-11-07T05:30:00Z", "2027-11-07T06:00:00Z")
_T62_NONASCII_SHA = "7dc4225060d304cdd2543371ec66b637d1540aff3a85b66c23adf5590232c219"

Canon = tuple[Callable[[tuple[str, ...]], bytes], Callable[[tuple[str, ...]], str]]


def _check_canonical(to_bytes: Callable[[tuple[str, ...]], bytes],
                     digest: Callable[[tuple[str, ...]], str]) -> None:
    assert to_bytes(_T62_TUPLE) == _T62_BYTES
    assert digest(_T62_TUPLE) == _T62_SHA
    assert b"\\u00ed" in to_bytes(_T62_NONASCII)  # ensure_ascii escaping
    assert digest(_T62_NONASCII) == _T62_NONASCII_SHA
    for i in range(1, 13):  # every element after the version changes the digest
        changed = tuple(e + "x" if j == i else e for j, e in enumerate(_T62_TUPLE))
        assert digest(changed) != _T62_SHA, f"element {i} does not affect the digest"


def test_vb1_t62_canonical_digest_vector() -> None:
    _check_canonical(vb.canonical_bytes, vb.canonical_digest)


def test_vb1_t62_canonical_digest_control() -> None:
    def ref_bytes(t: tuple[str, ...]) -> bytes:
        return json.dumps(list(t), ensure_ascii=True, separators=(",", ":")).encode("utf-8")

    def ref_digest(t: tuple[str, ...]) -> str:
        return hashlib.sha256(ref_bytes(t)).hexdigest()

    _check_canonical(ref_bytes, ref_digest)

    def spaced(t: tuple[str, ...]) -> bytes:  # default separators add whitespace
        return json.dumps(list(t), ensure_ascii=True).encode("utf-8")

    with pytest.raises(AssertionError):
        _check_canonical(spaced, lambda t: hashlib.sha256(spaced(t)).hexdigest())

    def ignores_slot(t: tuple[str, ...]) -> str:  # correct on the vectors, blind to slot_ref
        if t[10] == _T62_TUPLE[10] + "x":
            t = t[:10] + (_T62_TUPLE[10],) + t[11:]
        return ref_digest(t)

    with pytest.raises(AssertionError, match="element 10"):
        _check_canonical(ref_bytes, ignores_slot)


# --- normalisation (v1r5 4.2) ----------------------------------------------------------------

_ATHENA = Capabilities(True, True, True, "distinct", True)
_GENERIC = Capabilities(False, False, False, "generic", False)
_NORM: tuple[tuple[BookRawKind, str, str], ...] = (  # (raw, athena-sim, generic-sim)
    (BookRawKind.SUCCESS, "BOOKED", "BOOKED"),
    (BookRawKind.OCCUPIED, "CONFLICT", "UNKNOWN"),
    (BookRawKind.VALIDATION, "REJECTED", "REJECTED"),
    (BookRawKind.GENERIC, "UNKNOWN", "UNKNOWN"),
    (BookRawKind.TIMEOUT, "UNKNOWN", "UNKNOWN"),
)
Normalise = Callable[[Capabilities, BookRaw], vb.Normalised]


def _check_normalise(normalise: Normalise) -> None:
    for raw_kind, athena, generic in _NORM:
        raw = BookRaw(raw_kind, "APPT-1" if raw_kind is BookRawKind.SUCCESS else None)
        for caps, want in ((_ATHENA, athena), (_GENERIC, generic)):
            got = normalise(caps, raw)
            assert got.kind.value == want, \
                f"{raw_kind.value} on {caps.conflict_signal}: expected {want}, got {got.kind.value}"
            assert got.appointment_ref == ("APPT-1" if want == "BOOKED" else None)


def test_vb1_normalise_table() -> None:
    _check_normalise(vb.normalise_book)


def test_vb1_normalise_control() -> None:
    table = {(r, s): (a if s == "distinct" else g) for r, a, g in _NORM
             for s in ("distinct", "generic")}

    def ref(caps: Capabilities, raw: BookRaw) -> vb.Normalised:
        kind = vb.NormalisedKind(table[(raw.kind, caps.conflict_signal)])
        return vb.Normalised(kind, raw.appointment_ref if kind is vb.NormalisedKind.BOOKED
                             else None)

    _check_normalise(ref)

    def generic_conflict(caps: Capabilities, raw: BookRaw) -> vb.Normalised:
        if raw.kind is BookRawKind.OCCUPIED:  # treats a generic occupied error as definitive
            return vb.Normalised(vb.NormalisedKind.CONFLICT)
        return ref(caps, raw)

    with pytest.raises(AssertionError, match="occupied_slot_error on generic"):
        _check_normalise(generic_conflict)


# --- T29: the outcome metric (R12): terminal sessions only, open counted separately ---------

_T29_INPUT = ("OPEN", "VERIFIED", "BOOKING", "BOOKED_VERIFIED", "BOOKED_VERIFIED",
              "PENDING_STAFF", "DECLINED", "ABANDONED", "VERIFIED")
_T29_WANT = ({"BOOKED_VERIFIED": 2, "PENDING_STAFF": 1, "DECLINED": 1, "REFUSED": 0,
              "ABANDONED": 1}, 4)
Metric = Callable[[tuple[str, ...]], vb.OutcomeMetric]


def _check_metric(metric: Metric) -> None:
    got = metric(_T29_INPUT)
    assert (got.terminal, got.open) == _T29_WANT, \
        f"expected terminal/open {_T29_WANT}, got {(got.terminal, got.open)}"
    empty = metric(())
    assert (empty.terminal, empty.open) == (dict.fromkeys(vb.TERMINAL_OUTCOMES, 0), 0)


def test_vb1_t29_outcome_metric() -> None:
    _check_metric(vb.outcome_metric)


def test_vb1_t29_control() -> None:
    def ref(statuses: tuple[str, ...]) -> vb.OutcomeMetric:
        terminal = {k: sum(1 for s in statuses if s == k) for k in vb.TERMINAL_OUTCOMES}
        return vb.OutcomeMetric(terminal, sum(1 for s in statuses if s not in terminal))

    _check_metric(ref)

    def counts_open_as_outcomes(statuses: tuple[str, ...]) -> vb.OutcomeMetric:
        base = ref(statuses)
        return vb.OutcomeMetric({**base.terminal, "OPEN": base.open}, base.open)

    with pytest.raises(AssertionError, match="expected terminal/open"):
        _check_metric(counts_open_as_outcomes)


# --- T31: booking logic imports no simulator or vendor module (R16) --------------------------

_FORBIDDEN_PREFIXES = ("haloflow.synthetic", "haloflow.ehr", "haloflow.modules", "httpx",
                       "requests", "aiohttp")


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


def _check_no_forbidden(path: Path) -> None:
    bad = sorted(n for n in _imports(path) if n.startswith(_FORBIDDEN_PREFIXES))
    assert not bad, f"{path.name} imports {bad}"


def test_vb1_t31_booking_imports_only_the_contract() -> None:
    import haloflow.m05.vb_booking as mod  # noqa: PLC0415

    assert mod.__file__ is not None
    _check_no_forbidden(Path(mod.__file__))


def test_vb1_t31_control(tmp_path: Path) -> None:
    bad = tmp_path / "bad.py"
    bad.write_text("from haloflow.synthetic import vb_scheduler_sim\n", encoding="utf-8")
    with pytest.raises(AssertionError, match="haloflow.synthetic"):
        _check_no_forbidden(bad)


# --- T14: local-time boundaries (Codex CP0 F2): pure oracles with a zoneinfo reference -------

_NY = "America/New_York"
_GAP_ROWS = (("2027-03-14", "02:30", True), ("2027-03-14", "02:00", True),
             ("2027-03-14", "01:59", False), ("2027-03-14", "03:00", False),
             ("2027-11-07", "01:30", False), ("2027-03-15", "02:30", False))
_HOURS_ROWS = (  # (UTC instant, from, to, tz, expected)
    (datetime(2027, 11, 7, 5, 30, tzinfo=UTC), "00:00", "23:59", _NY, True),   # 01:30 EDT
    (datetime(2027, 11, 7, 6, 30, tzinfo=UTC), "00:00", "23:59", _NY, True),   # 01:30 EST
    (datetime(2027, 11, 7, 6, 30, tzinfo=UTC), "08:00", "17:00", _NY, False),
    (datetime(2027, 3, 15, 14, 30, tzinfo=UTC), "08:00", "17:00", _NY, True),  # 10:30 EDT
    (datetime(2027, 3, 15, 21, 0, tzinfo=UTC), "08:00", "17:00", _NY, False),  # 17:00 end-excl
    (datetime(2027, 3, 15, 15, 0, tzinfo=UTC), "08:00", "17:00", "America/Phoenix", True),
    (datetime(2027, 3, 15, 14, 59, tzinfo=UTC), "08:00", "17:00", "America/Phoenix", False),
)


def _check_gap(fn: Callable[[str, str, str], bool]) -> None:
    for day, hhmm, want in _GAP_ROWS:
        assert fn(day, hhmm, _NY) is want, f"nonexistent_local({day} {hhmm}) expected {want}"


def _check_hours(fn: Callable[[datetime, str, str, str], bool]) -> None:
    for instant, start, end, tz, want in _HOURS_ROWS:
        assert fn(instant, start, end, tz) is want, \
            f"in_open_hours({instant.isoformat()}, {start}-{end}, {tz}) expected {want}"


def _ref_gap(day: str, hhmm: str, tz: str) -> bool:
    naive = datetime.fromisoformat(f"{day}T{hhmm}:00")
    zone = ZoneInfo(tz)
    round_trip = naive.replace(tzinfo=zone).astimezone(UTC).astimezone(zone)
    return round_trip.replace(tzinfo=None) != naive


def _ref_hours(instant: datetime, start: str, end: str, tz: str) -> bool:
    local = instant.astimezone(ZoneInfo(tz)).strftime("%H:%M")
    return start <= local < end


def test_vb1_t14_nonexistent_local_time() -> None:
    _check_gap(vb.nonexistent_local)


def test_vb1_t14_in_open_hours() -> None:
    _check_hours(vb.in_open_hours)


def test_vb1_t14_control() -> None:
    """The zoneinfo reference passes both oracles; a converter that ignores the gap, and one
    that reads open hours in UTC, are caught."""
    _check_gap(_ref_gap)
    _check_hours(_ref_hours)
    with pytest.raises(AssertionError, match="nonexistent_local"):
        _check_gap(lambda day, hhmm, tz: False)
    with pytest.raises(AssertionError, match="in_open_hours"):
        _check_hours(lambda i, s, e, tz: s <= i.strftime("%H:%M") < e)


# --- SW late backoff (v1r5 5.2 SW late; Codex CP0 F7) -----------------------------------------

_BACKOFF_WANT = {1: 0, 2: 0, 3: 0, 4: 60, 5: 120, 6: 240, 7: 480, 8: 900, 9: 900, 50: 900}


def _check_backoff(fn: Callable[[int], int]) -> None:
    for attempt, want in _BACKOFF_WANT.items():
        assert fn(attempt) == want, f"backoff({attempt}) expected {want}, got {fn(attempt)}"


def test_vb1_late_backoff_schedule() -> None:
    assert (vb.LATE_BACKOFF_BASE_SECONDS, vb.LATE_BACKOFF_CAP_SECONDS) == (60, 900)
    _check_backoff(vb.late_backoff_seconds)


def test_vb1_late_backoff_control() -> None:
    def ref(n: int) -> int:
        return 0 if n <= 3 else min(60 * 2 ** (n - 4), 900)

    _check_backoff(ref)
    with pytest.raises(AssertionError, match="backoff"):
        _check_backoff(lambda n: 0 if n <= 3 else 60 * 2 ** (n - 4))  # uncapped
    with pytest.raises(AssertionError, match="backoff"):
        _check_backoff(lambda n: 60 * n)  # backs off from the first attempt


# --- item-inserting seam inventory (v1r5 5.2; Codex CP0 v1r1 R1) ------------------------------

#: written independently from the v1r5 section 5.2 transaction table, NOT from ITEM_INSERTING:
#: B2 (F-fail i/iii), F-ok (pending reasons), F-unres (write_unconfirmed_* + pending), H2,
#: LP-finish (LO rule item), SW handoff (= H2). SW abandon inserts nothing by its precondition
#: (no pending reasons) but carries `attempt` and calls the seam; it is a tolerated superset.
_ITEM_INSERTERS_BY_CONTRACT = frozenset({
    "m05_vb_book_record", "m05_vb_book_finalize_ok", "m05_vb_book_finalize_unresolved",
    "m05_vb_handoff_process", "m05_vb_late_finish", "m05_vb_sweep_handoff"})
_SEAM_SUPERSET_ALLOWED = frozenset({"m05_vb_sweep_abandon"})


def _check_item_inventory(inserting: tuple[str, ...], keys: dict[str, tuple[str, ...]]) -> None:
    got = set(inserting)
    missing = _ITEM_INSERTERS_BY_CONTRACT - got
    assert not missing, f"item-inserting inventory misses {sorted(missing)}"
    extra = got - _ITEM_INSERTERS_BY_CONTRACT - _SEAM_SUPERSET_ALLOWED
    assert not extra, f"item-inserting inventory names non-inserting gateways {sorted(extra)}"
    lacking = sorted(g for g in got if "attempt" not in keys[g])
    assert not lacking, f"item-inserting gateways lack the attempt key {lacking}"
    carrying = {g for g, k in keys.items() if "attempt" in k}
    assert carrying == got, f"attempt-carrying gateways {sorted(carrying ^ got)} differ"


def test_vb1_item_inserting_inventory() -> None:
    from haloflow.m05.vb_commands import COMMAND_KEYS, ITEM_INSERTING

    _check_item_inventory(ITEM_INSERTING, dict(COMMAND_KEYS))


def test_vb1_item_inserting_inventory_control() -> None:
    from haloflow.m05.vb_commands import COMMAND_KEYS, ITEM_INSERTING

    keys = dict(COMMAND_KEYS)
    v1r1 = tuple(g for g in ITEM_INSERTING if g != "m05_vb_book_finalize_ok")  # the R1 defect
    with pytest.raises(AssertionError, match="misses.*m05_vb_book_finalize_ok"):
        _check_item_inventory(v1r1, keys)
    with pytest.raises(AssertionError, match="non-inserting.*m05_vb_late_receive"):
        _check_item_inventory((*ITEM_INSERTING, "m05_vb_late_receive"), keys)
    no_attempt = {**keys, "m05_vb_book_finalize_ok": ("clinic_id", "now", "op_id")}
    with pytest.raises(AssertionError, match="lack the attempt key"):
        _check_item_inventory(ITEM_INSERTING, no_attempt)


# --- T08: the confirmation formatter reads the READ-BACK only (R10; Codex CP0 F7) -------------

_READ_BACK = Appointment(
    appointment_ref="APPT-T08", practice_id="SYN-PA", patient_ref="P1", status="active",
    start_utc=datetime(2027, 3, 15, 14, 30, tzinfo=UTC),
    end_utc=datetime(2027, 3, 15, 15, 0, tzinfo=UTC), department_id="D-NY",
    provider_id="PR-1", location_id="L-1", visit_type_ids=("VVT-1",),
    provider_display="Dr. Readback Only", location_display="Readback Suite 9",
    correlation_ref=None)
#: what the REQUEST / offer would have said; none of it may reach the spoken confirmation
_REQUEST_SIDE = ("Dr. Synthetic Rivera", "Synthetic Clinic A, Suite 2", "PR-1", "L-1",
                 "SLOT-NY-0001", "14:30")


def _check_confirmation(fn: Callable[[Appointment, str], str]) -> None:
    text = fn(_READ_BACK, _NY)
    for want in ("Dr. Readback Only", "Readback Suite 9", "10:30"):
        assert want in text, f"confirmation lacks read-back value {want!r}: {text!r}"
    for banned in _REQUEST_SIDE:
        assert banned not in text, f"confirmation uses request-side value {banned!r}: {text!r}"


def test_vb1_t08_confirmation_text_from_read_back() -> None:
    from haloflow.m05.vb_text import confirmation_text

    _check_confirmation(confirmation_text)


def test_vb1_t08_control() -> None:
    def ref(a: Appointment, tz: str) -> str:
        local = a.start_utc.astimezone(ZoneInfo(tz))
        return (f"You're booked with {a.provider_display} at {a.location_display},"
                f" {local:%A %B} {local.day} at {local:%H:%M}.")

    _check_confirmation(ref)

    def from_request(a: Appointment, tz: str) -> str:  # wrong source: the offer's display
        return ref(replace(a, provider_display="Dr. Synthetic Rivera"), tz)

    with pytest.raises(AssertionError, match="read-back value"):
        _check_confirmation(from_request)

    def utc_time(a: Appointment, tz: str) -> str:
        return f"{a.provider_display} {a.location_display} {a.start_utc:%H:%M}"

    with pytest.raises(AssertionError, match="10:30"):
        _check_confirmation(utc_time)
