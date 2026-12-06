"""VB1 CP0 live controls for the shared deciding checkers (v1r5 9.4: a skeleton-blocked test's
deciding assertion must be shown live against hand-built database state).

Every skeleton-blocked row in test_vb1_postgres / _recovery_ / _late_ decides through one or
more of: `assert_session`, `assert_items`, `assert_i7_everywhere`, `assert_op_response`. Each
is run here against owner-built rows: it PASSES on the correct state and FAILS, with the
behavioural message, on a one-field-wrong state. Classification: (c) mutation controls.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import m02_support
import pytest
import vb1_support as v

pytestmark = pytest.mark.postgres


@pytest.fixture
def install(request: pytest.FixtureRequest, m02_ids: m02_support.Identities,
            m05_reset: Any) -> Iterator[v.VB1Install]:
    yield from v.t238_install(request, m02_ids, m05_reset)


def test_vb1_ctl_assert_session_and_items(install: v.VB1Install) -> None:
    sid = v.owner_insert_session(install, "PENDING_STAFF", reasons=("staff_request",),
                                 done=("staff_request",))
    v.owner_insert_item(install, sid, "staff_request")
    v.assert_session(install, sid, status="PENDING_STAFF")
    v.assert_items(install, sid, {("staff_request", "")})
    with pytest.raises(AssertionError, match="expected session status DECLINED"):
        v.assert_session(install, sid, status="DECLINED")
    with pytest.raises(AssertionError, match="expected items"):
        v.assert_items(install, sid, {("staff_request", ""), ("retry_limit", "")})
    with pytest.raises(AssertionError, match="expected failures 1"):
        v.assert_session(install, sid, status="PENDING_STAFF", failures=1)
    pending = v.owner_insert_session(install, "VERIFIED", reasons=("staff_request",))
    with pytest.raises(AssertionError, match="expected pending"):
        v.assert_session(install, pending, status="VERIFIED")
    v.assert_session(install, pending, status="VERIFIED", pending=frozenset({"staff_request"}))


def test_vb1_ctl_assert_i7_everywhere(install: v.VB1Install) -> None:
    v.owner_insert_session(install, "VERIFIED")
    v.assert_i7_everywhere(install)
    v.owner_insert_session(install, "VERIFIED", reasons=("staff_request",))
    with pytest.raises(AssertionError, match="pending reason"):
        v.assert_i7_everywhere(install, no_pending=True)


def test_vb1_ctl_assert_op_response(install: v.VB1Install) -> None:
    good = {"v": "vb1-r1", "kind": "OP_CONFLICT", "op_id": "o", "client_op_id": "c",
            "retryable": True, "session_after": "VERIFIED", "callback": None, "text": "t"}
    body = json.dumps(good, ensure_ascii=True, separators=(",", ":"))
    v.assert_op_response(body, kind="OP_CONFLICT", retryable=True, session_after="VERIFIED",
                         callback=False)
    with pytest.raises(AssertionError, match="expected keys"):
        v.assert_op_response(json.dumps({**good, "offers": []}, separators=(",", ":")),
                             kind="OP_CONFLICT", retryable=True, session_after="VERIFIED",
                             callback=False)
    with pytest.raises(AssertionError, match="canonically encoded"):
        v.assert_op_response(json.dumps(good), kind="OP_CONFLICT", retryable=True,
                             session_after="VERIFIED", callback=False)
    with pytest.raises(AssertionError, match="expected"):
        v.assert_op_response(body, kind="OP_CONFLICT", retryable=False,
                             session_after="PENDING_STAFF", callback=False)
