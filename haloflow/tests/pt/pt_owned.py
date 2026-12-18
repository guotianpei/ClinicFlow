"""Test-only ownership plugin for PT rows (RED r3, Codex fdb8be92 R1/R3). Never loaded by
the gate.

Imported by ``tests/pt/conftest.py`` for every PT row, and loaded with ``-p pt_owned`` in
nested runs that use ``pt_support`` themselves (N5g/h SCENARIO, N6c). For each item it

- records the item's real node id (``request.node.nodeid``) as ``pt_support.CURRENT_NODE``,
  so child evidence is filed under the exact node even when the row rewrites
  ``PYTEST_CURRENT_TEST`` as part of its fault (N1b);
- at teardown, also when the row failed in setup or at a wait before it could hand its
  child to ``finish_spawned``, stops every still-registered child's whole process group,
  verifies it empty, settles its roots, records its output, and fails the row's teardown
  naming each child it had to stop.
"""

from __future__ import annotations

from collections.abc import Iterator

import pt_support as s
import pytest


@pytest.fixture(autouse=True)
def pt_owned_children(request: pytest.FixtureRequest) -> Iterator[None]:
    s.CURRENT_NODE = request.node.nodeid
    yield  # pytest runs the code below whether the row passed, failed or errored in setup
    try:
        reaped = s.reap_owned()
    finally:
        s.CURRENT_NODE = ""
    assert reaped == [], f"children still running at teardown (stopped now): {reaped}"
