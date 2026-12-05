"""D3c-3 GREEN v1r1 F5: every retained D3c-1 PostgreSQL row of `test_d3c_slice1_postgres.py`
on a REAL t218 install with the matching t218 runtime (`d3c3_retained`). The original module
still runs at t208 as the original-target control.

Excluded rows (each still runs, unchanged, at t208 in the original module):
- `test_d3c_g05f_execute_allowlist_by_signature_and_no_table_privilege`: its frozen expected
  set IS "captured t191 grants + the D3c-1 delta", i.e. the t208 surface by definition; at
  t218 the D3c-2 delta (t209-t215) and the t217 gateway are legitimately present. Its t218
  counterpart is `test_d3c_slice3_green_postgres.py::test_d3c3_v1r1_f5_runtime_execute_
  allowlist_at_t218` (captured t215 set + exactly t217 - the closed t209 packet helper).
- `test_d3c_w15_documentation_counted_separately_and_ranking_deterministic`: it counts
  `documentation` through the D3c-1 placeholder seam `m05_av_test_inject_work` (an injected
  documentation WORK row, commented "D3c-3 seam"). D3c-3 replaces that by design: the t218
  indicator overlay derives `documentation[]` from live E5 truth only (architecture C3, test
  pins in `d3c3_support.py`), so an injected work row is no longer counted (measured: counts
  (1, 1, 0) instead of (1, 1, 1); `requires_staff` / `awaiting_automation` unchanged). The same
  property on real E5 rows is covered at t218 by slice-3 E08a, E08b and E09.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import d3c3_retained as r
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
    yield from r.t218_install(request, m02_ids, m05_reset, f"d3c1@218:{request.node.name}")


def test_d3c3_v1r1_f5_d3c1_rows_recollected() -> None:
    assert len(ROWS) >= 60, ROWS
