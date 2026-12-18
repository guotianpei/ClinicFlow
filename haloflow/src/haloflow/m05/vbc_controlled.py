"""Connected booking P1a (vbc): controlled-test staging for A6b and A7 (design C4s).
SYNTHETIC / TEST ONLY.

SKELETON: every entry point raises NotImplementedError("VBC skeleton"). Only
`build_controlled_test_service` may construct a `StagedAdapter`; `build_service` has no
parameter and no code path that reaches it (pinned by S6 at red).
"""

from __future__ import annotations

from typing import Any

_SKELETON = "VBC skeleton"


class StagedAdapter:
    """Wraps any `SchedulingAdapter`, with the `attribution_hold` and `book_hold` latches."""

    def __init__(self, inner: Any) -> None:
        raise NotImplementedError(_SKELETON)


def build_controlled_test_service(**kwargs: Any) -> Any:
    """The controlled-test service (`vbc_serve --controlled-test`, `VBC_CONTROLLED_TEST=1`)."""
    raise NotImplementedError(_SKELETON)


def build_service(**kwargs: Any) -> Any:
    """The normal service: never constructs a `StagedAdapter`."""
    raise NotImplementedError(_SKELETON)


__all__ = ["StagedAdapter", "build_controlled_test_service", "build_service"]
