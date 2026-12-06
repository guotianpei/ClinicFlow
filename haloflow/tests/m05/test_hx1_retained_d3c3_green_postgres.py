"""HX1 (HX-T7): the D3c-3 GREEN regression rows of `test_d3c_slice3_green_postgres.py` with
`install` bound to a REAL t219 install. The original module still runs at t218, unchanged.

Excluded row (a target-specific control; it still runs unchanged at t218):
- `test_d3c3_v1r1_f5_runtime_execute_allowlist_at_t218`: its frozen `base - got ==
  {av_staff_packet}` is the t218 surface by definition; the t219 counterpart is HX-T1.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import d3c3_retained as r
import hx1_support as h
import m02_support
import pytest
import test_d3c_slice3_green_postgres as original

EXCLUDED: frozenset[str] = frozenset({"test_d3c3_v1r1_f5_runtime_execute_allowlist_at_t218"})
ROWS = r.rebind(globals(), original, EXCLUDED, frozenset({"install"}))


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[Any]:
    yield from h.t219_install(request, m02_ids, m05_reset, f"d3c3g@219:{request.node.name}")


def test_hx1_t7_d3c3_green_rows_recollected() -> None:
    assert len(ROWS) == 13, len(ROWS)
