"""HX1 (HX-T7): every retained D3c-1 PostgreSQL row of `test_d3c_slice1_postgres.py` on a REAL
t219 install (`hx1_support.t219_install`). The original module still runs at t208, and
`test_d3c_slice3_retained_d3c1_postgres.py` still runs the same rows at t218; neither changes.

Excluded rows (the same two as the accepted t218 harness; each still runs unchanged at t208):
- `test_d3c_g05f_execute_allowlist_by_signature_and_no_table_privilege`: its frozen expected
  set IS the t208 surface; the t219 counterpart is HX-T1.
- `test_d3c_w15_documentation_counted_separately_and_ranking_deterministic`: the D3c-1
  placeholder seam is replaced by design at t218 (see the t218 harness docstring).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import d3c3_retained as r
import hx1_support as h
import m02_support
import pytest
import test_d3c_slice1_postgres as original

EXCLUDED: frozenset[str] = frozenset({
    "test_d3c_g05f_execute_allowlist_by_signature_and_no_table_privilege",
    "test_d3c_w15_documentation_counted_separately_and_ranking_deterministic"})
ROWS = r.rebind(globals(), original, EXCLUDED, frozenset({"install"}))


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[Any]:
    yield from h.t219_install(request, m02_ids, m05_reset, f"d3c1@219:{request.node.name}")


def test_hx1_t7_d3c1_rows_recollected() -> None:
    assert len(ROWS) == 67, len(ROWS)
