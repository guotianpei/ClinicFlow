"""Self-test of the strict expression evaluator (test support for WF/CG rows). Passes on the
baseline by design: it characterises the evaluator, not the workflow."""

from __future__ import annotations

from typing import Any

import gh_expr
import pytest

CTX: dict[str, Any] = {
    "github": {
        "event_name": "pull_request",
        "run_attempt": "1",
        "run_id": "9",
        "event": {"pull_request": {"number": 7}},
    },
    "needs": {"resolve": {"outputs": {"mode": "FULL"}}},
}


@pytest.mark.parametrize(
    ("expr", "want"),
    [
        ("github.event_name == 'pull_request'", True),
        ("github.event_name == 'PULL_REQUEST'", True),  # case-insensitive string equality
        ("github.run_attempt == '1' && 'a' || 'b'", "a"),
        ("github.run_attempt == '2' && 'a' || 'b'", "b"),
        ("needs.resolve.outputs.mode != 'FULL'", False),
        ("!(needs.resolve.outputs.mode == 'SCOPED')", True),
        (
            "format('x-{0}-{1}', github.event.pull_request.number, needs.resolve.outputs.mode)",
            "x-7-FULL",
        ),
        ("format('{{literal}}-{0}', 'v')", "{literal}-v"),
        ("missing.path", None),
        ("format('{0}', missing.path)", ""),
        ("'it''s'", "it's"),
        ("always()", True),
        ("github.run_attempt == 1", True),
    ],
)
def test_cs_ge01_evaluate(expr: str, want: Any) -> None:
    assert gh_expr.evaluate(expr, CTX) == want
    assert gh_expr.evaluate("${{ " + expr + " }}", CTX) == want


def test_cs_ge01b_tojson_of_context() -> None:
    import json

    assert json.loads(gh_expr.evaluate("toJSON(needs)", CTX)) == CTX["needs"]


def test_cs_ge02_render() -> None:
    assert gh_expr.render("a-${{ github.run_id }}-${{ github.run_attempt }}", CTX) == "a-9-1"


@pytest.mark.parametrize(
    "expr",
    [
        "contains(github.event_name, 'pull')",
        "fromJSON('[1]')",
        "github.event['x']",
        "github.run_id > 3",
        "toJSON('literal')",
        "cancelled()",
        "a ? b : c",
        "'unterminated",
    ],
)
def test_cs_ge03_unsupported_refused(expr: str) -> None:
    with pytest.raises(gh_expr.Unsupported):
        gh_expr.evaluate(expr, CTX)
    with pytest.raises(gh_expr.Unsupported):
        gh_expr.check_supported("${{ " + expr + " }}")
