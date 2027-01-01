"""B11 FB-A green corrections (Codex REVISE 7f605c8d, FBA-G1 and FBA-G2). RED AT 774d6fe.

Review: Work Session 2026-12-29 `codex_b11-fba-green-v1r0-review.md`.

- FBA-G1: the case view v2 read (`m05.el.case_view_v2`, used by `FeedbackService.render`) keeps
  the existing eligibility read capability `m05.followup.read`. A context resolved from the
  real two-step `staff_context(..., "feedback_submit")` holds only `m05.feedback.submit`: it
  submits General feedback, but neither the direct statement nor the render reads the case.
  A context resolved for a read route (`get`) of a read-standing member renders (control).
- FBA-G2: a stored-receipt replay reaches the transaction marker (contract v1r4 section 5.0
  step 6 -> step 9), so a commit fault on an already-stored key is the closed uncertain
  outcome (service: FeedbackCommitUnknown; HTTP: 503 {"status": "uncertain"}), the stored row
  is unchanged, and an identical healthy retry is replayed.

Each row runs on its own fresh tenant; observation is through the admin connection.
"""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import fb_a_support as fb
import pytest

pytestmark = pytest.mark.postgres

READ_CAPABILITY = "m05.followup.read"


@pytest.fixture
def inst(request: Any, m02_ids: Any, m05_reset: Any) -> Iterator[Any]:
    yield from fb.fresh(request, m02_ids, m05_reset, label="corr")


def _services(rt: Any, inst: Any, sid: str) -> Any:
    from haloflow.m01.staff.service import StaffService

    return SimpleNamespace(resolver=rt.resolver, staff=StaffService(rt.gateway),
                           tenant_id=inst.tenant_id, staff_id=sid)


# --- FBA-G1: the render keeps the eligibility read boundary ------------------------------

def test_fbag1_view_v2_statement_requires_the_eligibility_read_capability() -> None:
    from haloflow.m05.eligibility_statements import CASE_VIEW_KEY, EL3A_STATEMENTS
    from haloflow.m05.fb_statements import FB_STATEMENTS, RECEIPT_KEY, SUBMIT_KEY, VIEW_V2_KEY

    assert FB_STATEMENTS[VIEW_V2_KEY][1] == READ_CAPABILITY
    assert FB_STATEMENTS[VIEW_V2_KEY][1] == EL3A_STATEMENTS[CASE_VIEW_KEY][1]
    assert FB_STATEMENTS[RECEIPT_KEY][1] == fb.SUBMIT
    assert FB_STATEMENTS[SUBMIT_KEY][1] == fb.SUBMIT


@pytest.mark.parametrize("standing", ["admin-only", "sup-only", "read"])
def test_fbag1_submit_context_cannot_read_the_case(inst: Any, standing: str) -> None:
    """Role-only (and read) staff with the real feedback_submit context: the direct v2
    statement and the render are both refused at the capability boundary, each at its own
    step; General submission with the same context is stored."""
    from haloflow.m01.errors import CapabilityDenied
    from haloflow.m05.fb_statements import VIEW_V2_KEY
    from haloflow.synthetic.fax_staff_routes import staff_context

    _, item, _ = fb.el_item_summary(inst)
    sid = fb.staff(inst, standing)

    async def go() -> dict[str, Any]:
        async with fb.runtime(inst) as rt:
            ctx = await staff_context(_services(rt, inst, sid), "feedback_submit")
            assert ctx is not None
            assert READ_CAPABILITY not in ctx.capabilities

            async def direct(handle: Any) -> Any:
                return await handle.fetch_all(VIEW_V2_KEY, {"item_id": item})

            with pytest.raises(CapabilityDenied):                     # step 1: statement
                await rt.gateway.with_tenant_transaction(ctx, direct)
            with pytest.raises(CapabilityDenied):                     # step 2: service
                await fb.service(rt).render(ctx, item)
            out: dict[str, Any] = await fb.service(rt).submit(ctx, fb.body("works"))
            return out                                                # step 3: General

    assert fb.run(go())["status"] == "received"
    row = fb.feedback(inst)[0]
    assert (row["staff_id"], row["category"], row["item_id"]) == (sid, "works", None)


def test_fbag1_read_route_context_renders_the_case(inst: Any) -> None:
    """Control: a read-standing member's context for the read route `get` holds the
    eligibility read; the render returns the nonempty summary and the subject."""
    from haloflow.synthetic.fax_staff_routes import staff_context

    _, item, _ = fb.el_item_summary(inst)
    sid = fb.staff(inst, "read")

    async def go() -> Any:
        async with fb.runtime(inst) as rt:
            ctx = await staff_context(_services(rt, inst, sid), "get")
            assert ctx is not None and READ_CAPABILITY in ctx.capabilities
            return await fb.service(rt).render(ctx, item)

    got = fb.run(go())
    assert got.view["summary"]["plan"] == "Plan A"
    assert got.view["subject"]["case_id"]
    assert isinstance(got.token, str) and got.token


# --- FBA-G2: replay of a stored receipt reaches the marker --------------------------------

def _replay_with_pool(inst: Any, sid: str, payload: dict[str, Any], pool_class: Any) -> Any:
    async def go() -> Any:
        async with fb.runtime(inst, pool_class=pool_class) as rt:
            return await fb.service(rt).submit(await fb.ctx(rt, inst, sid), payload)

    return fb.run(go())


def _submit(inst: Any, sid: str, payload: dict[str, Any]) -> dict[str, Any]:
    async def go() -> dict[str, Any]:
        async with fb.runtime(inst) as rt:
            out: dict[str, Any] = await fb.service(rt).submit(await fb.ctx(rt, inst, sid),
                                                              payload)
            return out

    result: dict[str, Any] = fb.run(go())
    return result


@pytest.mark.parametrize("mode", ["commit_then_raise", "raise_no_commit"])
def test_fbag2_service_replay_commit_fault_is_unknown(inst: Any, mode: str) -> None:
    from test_m05_service_postgres import _faulting_pool

    import haloflow.m05.feedback as m

    sid = fb.staff(inst, "act")
    payload = fb.body("works")
    assert _submit(inst, sid, payload)["status"] == "received"          # stored
    before = fb.feedback(inst)
    assert len(before) == 1
    fired: list[str] = []
    with pytest.raises(m.FeedbackCommitUnknown):                          # replay + fault
        _replay_with_pool(inst, sid, dict(payload), _faulting_pool(mode, fired))
    assert fired == [mode]
    assert fb.feedback(inst) == before                                    # row unchanged
    assert _submit(inst, sid, dict(payload))["status"] == "replayed"      # healthy retry
    assert fb.feedback(inst) == before


@pytest.mark.parametrize("mode", ["commit_then_raise", "raise_no_commit"])
def test_fbag2_route_replay_commit_fault_is_503_uncertain(inst: Any, mode: str) -> None:
    from test_fb_a_routes_postgres import ROUTE, _call
    from test_m05_service_postgres import _faulting_pool

    sid = fb.staff(inst, "act")
    payload = fb.body("works")
    first, _ = _call(inst, sid, "POST", ROUTE, payload)
    assert (first.status, first.json["status"]) == (200, "received")
    before = fb.feedback(inst)
    fired: list[str] = []
    got, calls = _call(inst, sid, "POST", ROUTE, dict(payload),
                       service_pool=_faulting_pool(mode, fired))
    assert fired == [mode] and calls == 1
    assert (got.status, got.json) == (503, {"status": "uncertain"}), (got.status, got.raw)
    assert fb.feedback(inst) == before
    again, _ = _call(inst, sid, "POST", ROUTE, dict(payload))
    assert (again.status, again.json["status"]) == (200, "replayed")
    assert fb.feedback(inst) == before
