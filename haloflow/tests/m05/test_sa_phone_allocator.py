"""Step A (SH-H1 M3 unrelated failure): `sa_support.fresh_phone` uniqueness, no database.

Proposal: Work Session 2026-12-06/claude_stepA-shh1-m3-proposal-v1r2-2026-12-18.md (Codex
REVISE cbfac73d, a993a6f8). `fresh_patient` promises "a new patient on a new unique phone (rows
stay independent within a module)"; at 99373af `fresh_phone` returns the first 7 decimal digits of
a uuid4 integer, so two draws sharing that prefix give the same phone (a fixture-isolation
defect). The historical CI failure is CONSISTENT WITH that defect; it is not proven to be it.

- T-A1   the real `fresh_phone`, both draw seams patched (baseline uuid4, fixed secrets.randbelow):
         two consecutive results are distinct and in the allocator range. RED at baseline on the
         distinctness assertion (equal outputs), GREEN with the fix. No global reset.
- T-A2b  `PhoneAllocator` on its own scripted instance: duplicate and out-of-range draws rejected,
         bounded exhaustion. RED at baseline: scaffolding (the class does not exist yet).
- T-A3a  fixed-phone inventory: no ordinary fixture literal or pattern family in the allocator
         range; only the audited isolated exceptions, each held to its isolation kind
         (no_database / own_tenant); plus negative controls for both. Passes at baseline.
- T-A3b  the allocator's default bounds equal the reserved range. RED at baseline: scaffolding.
- T-A4   supplementary stress: 300,000 default draws are distinct and in range. RED at baseline.
"""

from __future__ import annotations

import ast
import re
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import sa_support as sa

#: the reserved suffix range for generated phones (+1555 followed by 7 digits)
LOW = 2_000_000
HIGH = 4_999_999
IN_RANGE = re.compile(r"^\+1555[2-4]\d{6}$")

_HALOFLOW = Path(__file__).resolve().parents[2]
_SCAN_ROOTS = ("tests", "scripts", "src")
#: source, fixture and data files that can carry a phone (scenario JSON, SQL seeds, configs)
_SCAN_SUFFIXES = frozenset({".py", ".json", ".sql", ".yml", ".yaml", ".toml"})
#: audited isolated exceptions: files allowed to hold fixed literals inside the reserved range,
#: each with the isolation property that makes that safe (both asserted in T-A3a):
#: - "no_database": the file never reaches a database (no postgres mark, no database fixture),
#:   so its literals cannot meet a row; it may exercise the default allocator in-process.
#: - "own_tenant": the file's rows live in its own module-derived tenant schema and it never
#:   calls the default allocator, so no generated phone enters that schema.
_EXCEPTION_KINDS = {
    "tests/m05/test_sa_phone_allocator.py": "no_database",
    "tests/m05/test_sa_phone_collision_postgres.py": "own_tenant",
}
_ISOLATED_EXCEPTIONS = tuple(_EXCEPTION_KINDS)
_DATABASE_FIXTURES = frozenset({"sa_install", "module_install", "install", "db", "conn",
                                "pg_conn", "postgres_dsn"})
#: the one file allowed to build phones dynamically over the whole suffix space: the allocator
_ALLOCATOR_FILE = "tests/m05/sa_support.py"
_DEFAULT_ALLOCATOR_CALLS = frozenset({"fresh_phone", "fresh_patient"})

_LITERAL = re.compile(r"""["']\+1555(\d{7})["']""")
#: an f-string or concatenation that builds a +1555 number from a shorter digit prefix
_DYNAMIC = re.compile(r"""(?:f["']\+1555(\d{0,6})\{|["']\+1555(\d{0,6})["']\s*\+)""")


def _suffix_range(prefix: str) -> tuple[int, int]:
    width = 7 - len(prefix)
    base = int(prefix) * 10 ** width if prefix else 0
    return base, base + 10 ** width - 1


def _overlaps(lo: int, hi: int) -> bool:
    return not (hi < LOW or lo > HIGH)


def scan(root: Path, rel_roots: tuple[str, ...]) -> tuple[list[tuple[str, int]],
                                                          list[tuple[str, int, int]]]:
    """Every fixed +1555 literal (file, suffix) and every dynamic family (file, lo, hi) under
    the given roots of `root`."""
    literals: list[tuple[str, int]] = []
    dynamic: list[tuple[str, int, int]] = []
    for rel_root in rel_roots:
        base = root / rel_root
        if not base.exists():
            continue
        for path in sorted(p for p in base.rglob("*") if p.suffix in _SCAN_SUFFIXES):
            rel = path.relative_to(root).as_posix()
            text = path.read_text(encoding="utf-8")
            literals.extend((rel, int(m.group(1))) for m in _LITERAL.finditer(text))
            for m in _DYNAMIC.finditer(text):
                lo, hi = _suffix_range(m.group(1) if m.group(1) is not None else m.group(2))
                dynamic.append((rel, lo, hi))
    return literals, dynamic


def _violations(literals: list[tuple[str, int]], dynamic: list[tuple[str, int, int]],
                exceptions: tuple[str, ...], allocator_file: str) -> list[str]:
    bad = [f"{f}: +1555{s:07d}" for f, s in literals
           if LOW <= s <= HIGH and f not in exceptions]
    bad += [f"{f}: dynamic {lo:07d}-{hi:07d}" for f, lo, hi in dynamic
            if _overlaps(lo, hi) and f != allocator_file and f not in exceptions]
    return bad


def _calls_default_allocator(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", None)
            if name in _DEFAULT_ALLOCATOR_CALLS or name == "_PHONES":
                found.add(str(name))
            if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Attribute) \
                    and fn.value.attr == "_PHONES":
                found.add("_PHONES")
    return found


def _database_reach(path: Path) -> set[str]:
    """Evidence that a file reaches a database: a `postgres` mark or a database fixture
    parameter on any function."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "postgres" \
                and isinstance(node.value, ast.Attribute) and node.value.attr == "mark":
            found.add("mark.postgres")
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            found.update(a.arg for a in node.args.args if a.arg in _DATABASE_FIXTURES)
    return found


def _exception_breaches(root: Path) -> list[str]:
    bad: list[str] = []
    for rel, kind in _EXCEPTION_KINDS.items():
        path = root / rel
        if not path.exists():
            continue
        if kind == "no_database" and _database_reach(path):
            bad.append(f"{rel}: no_database but reaches {sorted(_database_reach(path))}")
        if kind == "own_tenant" and _calls_default_allocator(path):
            bad.append(f"{rel}: own_tenant but calls {sorted(_calls_default_allocator(path))}")
    return bad


# --- T-A1 -------------------------------------------------------------------------------------


def _scripted(values: list[int]) -> Iterator[int]:
    yield from values
    raise AssertionError("scripted draw exhausted")


def test_sa_a1_fresh_phone_rejects_a_duplicate_draw(monkeypatch: pytest.MonkeyPatch) -> None:
    # Baseline seam: two uuid4 integers sharing their leading 7 decimal digits.
    ints = iter((10**38 + 1, 10**38 + 2))
    fake_uuid = types.SimpleNamespace(uuid4=lambda: types.SimpleNamespace(int=next(ints)))
    monkeypatch.setattr(sa, "uuid", fake_uuid)
    # Fixed seam: secrets.randbelow returns an offset into [LOW, HIGH]; script a duplicate, then
    # a fresh value. Offsets are chosen free of the process's issued set when that state exists
    # (it never does at baseline); the set is never reset.
    issued: set[int] = set(getattr(getattr(sa, "_PHONES", None), "issued", set()))
    free = [o for o in range(0, HIGH - LOW + 1) if LOW + o not in issued][:2]
    draws = _scripted([free[0], free[0], free[1]])
    monkeypatch.setattr(sa, "secrets", types.SimpleNamespace(randbelow=lambda _n: next(draws)),
                        raising=False)
    first, second = sa.fresh_phone(), sa.fresh_phone()
    assert first != second, f"fresh_phone returned the same phone twice: {first}"
    assert IN_RANGE.fullmatch(first) and IN_RANGE.fullmatch(second), (first, second)


# --- T-A2b ------------------------------------------------------------------------------------


def _allocator_class() -> Any:
    cls = getattr(sa, "PhoneAllocator", None)
    if cls is None:
        pytest.fail("SCAFFOLDING: sa_support.PhoneAllocator does not exist yet")
    return cls


def test_sa_a2b_allocator_rejects_duplicates_and_out_of_range() -> None:
    cls = _allocator_class()
    dup = _scripted([2_000_000, 2_000_000, 2_000_001])
    allocator = cls(lambda: next(dup))
    assert allocator.next() == "+15552000000"
    assert allocator.next() == "+15552000001"
    edge = _scripted([1_999_999, 5_000_000, 4_999_999])
    allocator = cls(lambda: next(edge))
    assert allocator.next() == "+15554999999"


def test_sa_a2b_allocator_exhaustion_is_bounded() -> None:
    cls = _allocator_class()
    allocator = cls(lambda: 3_000_000)
    assert allocator.next() == "+15553000000"
    with pytest.raises(RuntimeError, match="phone allocator exhausted"):
        allocator.next()


# --- T-A3 -------------------------------------------------------------------------------------


def test_sa_a3a_fixed_phone_inventory_is_outside_the_reserved_range() -> None:
    literals, dynamic = scan(_HALOFLOW, _SCAN_ROOTS)
    assert literals, "the scan found no fixed phone literals: the scanner is broken"
    assert _violations(literals, dynamic, _ISOLATED_EXCEPTIONS, _ALLOCATOR_FILE) == []
    assert _exception_breaches(_HALOFLOW) == []


def test_sa_a3a_negative_control_detects_an_ordinary_in_range_fixture(tmp_path: Path) -> None:
    ordinary = tmp_path / "tests" / "m05" / "test_ordinary_postgres.py"
    ordinary.parent.mkdir(parents=True)
    ordinary.write_text('PHONE = "+15553000000"\nOTHER = f"+15552{n:06d}"\n', encoding="utf-8")
    (ordinary.parent / "scenario.json").write_text('{"phone": "+15554000000"}\n', encoding="utf-8")
    literals, dynamic = scan(tmp_path, ("tests",))
    bad = _violations(literals, dynamic, _ISOLATED_EXCEPTIONS, _ALLOCATOR_FILE)
    assert bad == ["tests/m05/scenario.json: +15554000000",
                   "tests/m05/test_ordinary_postgres.py: +15553000000",
                   "tests/m05/test_ordinary_postgres.py: dynamic 2000000-2999999"]
    # each exception kind's breach is detected
    own = tmp_path / "tests" / "m05" / "test_sa_phone_collision_postgres.py"
    own.write_text("import sa_support as sa\nsa.fresh_patient(None)\n", encoding="utf-8")
    nodb = tmp_path / "tests" / "m05" / "test_sa_phone_allocator.py"
    nodb.write_text("import pytest\npytestmark = pytest.mark.postgres\n"
                    "def test_x(sa_install):\n    pass\n", encoding="utf-8")
    assert _exception_breaches(tmp_path) == [
        "tests/m05/test_sa_phone_allocator.py: no_database but reaches "
        "['mark.postgres', 'sa_install']",
        "tests/m05/test_sa_phone_collision_postgres.py: own_tenant but calls ['fresh_patient']"]


def test_sa_a3b_allocator_bounds_equal_the_reserved_range() -> None:
    cls = _allocator_class()
    default = getattr(sa, "_PHONES", None)
    assert isinstance(default, cls), "SCAFFOLDING: sa_support._PHONES missing"
    assert (default.low, default.high) == (LOW, HIGH)


# --- T-A4 (supplementary) ---------------------------------------------------------------------


def test_sa_a4_stress_default_draws_are_distinct() -> None:
    phones = [sa.fresh_phone() for _ in range(300_000)]
    assert len(set(phones)) == len(phones), f"{len(phones) - len(set(phones))} duplicates"
    assert all(IN_RANGE.fullmatch(p) for p in phones[:1000])
