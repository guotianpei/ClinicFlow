"""HX1 (HX-T7): every retained D3c-2 PostgreSQL row of `test_d3c_slice2_postgres.py` with
`install` and `install_b` bound to REAL t219 installs (`hx1_support.t219_install`). The original
module still runs at t215 and `test_d3c_slice3_retained_d3c2_postgres.py` at t218, unchanged.
Rows whose fixtures are `baseline` / `install_d3c1` keep their original targets by design; they
are original-target controls, not t219 behaviour coverage.

Excluded rows: none (no ACL assertion in the original module: no has_function_privilege,
execute_set, proacl, 42501 or permission-denied assertion).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import d3c3_retained as r
import hx1_support as h
import m02_support
import pytest
import test_d3c_slice2_postgres as original

EXCLUDED: frozenset[str] = frozenset()
ROWS = r.rebind(globals(), original, EXCLUDED, frozenset({"install", "install_b"}))


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[Any]:
    yield from h.t219_install(request, m02_ids, m05_reset, f"d3c2@219:{request.node.name}")


@pytest.fixture
def install_b(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
              m05_reset: Any) -> Iterator[Any]:
    yield from h.t219_install(request, m02_ids, m05_reset, f"d3c2b@219:{request.node.name}")


def test_hx1_t7_d3c2_rows_recollected() -> None:
    assert len(ROWS) == 39, len(ROWS)
