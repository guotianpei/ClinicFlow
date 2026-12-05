"""D3c-3 GREEN v1r1 F5: every retained D3c-2 PostgreSQL row of `test_d3c_slice2_postgres.py`
on a REAL t218 install with the matching t218 runtime (`d3c3_retained`); `install` and
`install_b` are both t218 tenants. The `baseline` (t205/t208 upgrade source) and
`install_d3c1` (G01's unextended control) fixtures keep their original targets by design. The
original module still runs at t215 as the original-target control.

Excluded rows: none at present - see `EXCLUDED`.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import d3c3_retained as r
import m02_support
import pytest
import test_d3c_slice2_postgres as original

EXCLUDED: frozenset[str] = frozenset()
ROWS = r.rebind(globals(), original, EXCLUDED, frozenset({"install", "install_b"}))


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[Any]:
    yield from r.t218_install(request, m02_ids, m05_reset, f"d3c2@218:{request.node.name}")


@pytest.fixture
def install_b(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
              m05_reset: Any) -> Iterator[Any]:
    yield from r.t218_install(request, m02_ids, m05_reset, f"d3c2b@218:{request.node.name}")


def test_d3c3_v1r1_f5_d3c2_rows_recollected() -> None:
    assert len(ROWS) >= 20, ROWS
