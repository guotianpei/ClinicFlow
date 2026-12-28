"""CS concurrency rows CG00-CG08 (CS CP0 v1r2 section 6; C1 ALIGN).

The actual ``concurrency.group`` / ``cancel-in-progress`` expressions of every execution job
are evaluated with the strict subset evaluator over constructed contexts; no row inspects
key text alone.
"""

from __future__ import annotations

from typing import Any

import gh_expr
import pytest
from cs_support import jobs, workflow
from test_cs_workflow import ADVISORY_JOB, EXEC_JOBS, FULL_JOBS, ctx, matrix_entries


def group_and_cancel(job: str, c: dict[str, Any]) -> tuple[str, bool]:
    conc = jobs()[job]["concurrency"]
    group = gh_expr.render(conc["group"], c)
    cancel = gh_expr.truthy(gh_expr.evaluate(conc["cancel-in-progress"], c))
    return group, cancel


def full_groups(**kw: Any) -> dict[tuple[str, Any, Any], tuple[str, bool]]:
    out = {}
    for j in FULL_JOBS:
        for rows, part in matrix_entries(j):
            out[(j, rows, part)] = group_and_cancel(j, ctx(mode="FULL", rows=rows, part=part, **kw))
    return out


def test_cs_cg00_expressions_in_subset() -> None:
    assert "concurrency" not in workflow()
    for j in EXEC_JOBS:
        conc = jobs()[j]["concurrency"]
        gh_expr.check_supported(conc["group"])
        gh_expr.evaluate(conc["cancel-in-progress"], ctx())


def test_cs_cg01_eleven_distinct_groups_in_one_full_run() -> None:
    # amendment P2 (2026-12-26): eleven FULL entries (was nine)
    groups = full_groups()
    assert len(groups) == 11
    assert len({g for g, _ in groups.values()}) == 11
    assert all(g for g, _ in groups.values())


def test_cs_cg02_full_and_scoped_same_pr_independent() -> None:
    scoped, _ = group_and_cancel(ADVISORY_JOB, ctx(mode="SCOPED", run_id="200"))
    for g, _ in full_groups(run_id="100").values():
        assert g != scoped


def test_cs_cg03_successive_full_runs_replace_one_for_one() -> None:
    a = full_groups(run_id="100")
    b = full_groups(run_id="101")
    for key in a:
        assert a[key][0] == b[key][0], key
        assert a[key][1] is True and b[key][1] is True


def test_cs_cg04_successive_scoped_runs_share_group() -> None:
    g1, c1 = group_and_cancel(ADVISORY_JOB, ctx(mode="SCOPED", run_id="100"))
    g2, c2 = group_and_cancel(ADVISORY_JOB, ctx(mode="SCOPED", run_id="101"))
    assert g1 == g2 and c1 and c2


@pytest.mark.parametrize(
    ("event", "attempt"), [("push", "1"), ("workflow_dispatch", "1"), ("pull_request", "2")]
)
def test_cs_cg05_cg07_unique_non_cancelling(event: str, attempt: str) -> None:
    a = full_groups(event=event, attempt=attempt, run_id="100")
    b = full_groups(event=event, attempt=attempt, run_id="101")
    pr_groups = {g for g, _ in full_groups(run_id="102").values()}
    for key in a:
        assert a[key][0] != b[key][0], key
        assert a[key][1] is False and b[key][1] is False
        assert a[key][0] not in pr_groups
    assert len({g for g, _ in a.values()}) == 11  # amendment P2 (was 9)


def test_cs_cg07b_rerun_attempts_distinct() -> None:
    a = full_groups(attempt="2", run_id="100")
    b = full_groups(attempt="3", run_id="100")
    for key in a:
        assert a[key][0] != b[key][0]


def test_cs_cg08_different_prs_differ() -> None:
    a = full_groups(pr="7")
    b = full_groups(pr="8")
    for key in a:
        assert a[key][0] != b[key][0]
