"""HX1 (HX-T7): the D3c-3 behaviour rows of `test_d3c_slice3_postgres.py` with `install` and
`install_b` bound to REAL t219 installs. The original module still runs at t218, unchanged.

Excluded rows (target-specific controls; each still runs unchanged at its original target):
- `test_d3c3_w_e5_1_...`, `_w_e5_2_...`, `_w_e5_3_...`, `test_d3c3_e11c_...`: baseline-only (t215)
  witnesses; re-running them adds no t219 coverage.
- `test_d3c3_g03a_baseline_registry_targets_215_and_installs`: the baseline registry target.
- `test_d3c3_g03b_flag_requires_d3c2_and_targets_218`: the D3c-3 flag target.
- `test_d3c3_g05_upgrade_and_permissions`: the 215 -> 218 upgrade and t218 privileges; the t219
  counterparts are HX-T6 and HX-T1.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import d3c3_retained as r
import hx1_support as h
import m02_support
import pytest
import test_d3c_slice3_postgres as original

EXCLUDED: frozenset[str] = frozenset({
    "test_d3c3_w_e5_1_e2_settlement_is_documented_on_the_baseline",
    "test_d3c3_w_e5_2_three_refusals_reach_needs_check_with_one_item",
    "test_d3c3_w_e5_3_manual_with_empty_chart_is_manual_documentation",
    "test_d3c3_e11c_control_two_verifications_one_version_two_entries",
    "test_d3c3_g03a_baseline_registry_targets_215_and_installs",
    "test_d3c3_g03b_flag_requires_d3c2_and_targets_218",
    "test_d3c3_g05_upgrade_and_permissions"})
ROWS = r.rebind(globals(), original, EXCLUDED, frozenset({"install", "install_b"}))


# The tenant keys are the ORIGINAL module's (`<module>:d3c3:<row>`, `<module>:d3c3-b:<row>`):
# E08b's oracle pins the deterministic tenant id its obligation keys derive from, so the t219
# row provisions the same tenant identity (reset before and after, as every row does).
_ORIGINAL = original.__name__


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[Any]:
    yield from h.t219_install(request, m02_ids, m05_reset, "",
                              tenant_key=f"{_ORIGINAL}:d3c3:{request.node.name}")


@pytest.fixture
def install_b(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
              m05_reset: Any) -> Iterator[Any]:
    yield from h.t219_install(request, m02_ids, m05_reset, "",
                              tenant_key=f"{_ORIGINAL}:d3c3-b:{request.node.name}")


def test_hx1_t7_d3c3_rows_recollected() -> None:
    assert len(ROWS) == 31, len(ROWS)
