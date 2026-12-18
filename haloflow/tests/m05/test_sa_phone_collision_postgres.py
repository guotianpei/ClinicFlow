"""Step A (SH-H1 M3 unrelated failure): the collision mechanism, against the real S-A gateways.

Proposal: Work Session 2026-12-06/claude_stepA-shh1-m3-proposal-v1r2-2026-12-18.md.

This module is an AUDITED ISOLATED EXCEPTION to the fixed-phone inventory rule (T-A3a): it seeds
fixed phones inside the generated range, but only into its own module-derived tenant schema
(`sa_install`, reset before and after the module), and it never calls the default allocator
(`fresh_phone` / `fresh_patient`), so its phones cannot meet a generated one in any schema.

- T-A2a  mechanism: STOP on phone X, then a second patient seeded on the SAME X (the duplicate
         injected at the helper-output boundary), then dispatch for the second patient: P0001
         CONTACT_OPTED_OUT, nothing written. This is the observed CI signature; it documents the
         mechanism and passes before and after the fix (not a regression oracle).
- T-A2c  control: the same steps with the second patient on a distinct phone: dispatch succeeds.
- T-A2d  regression at the database: a scripted allocator instance given a duplicate-then-fresh
         draw yields two distinct phones; STOP on the first; dispatch for the second succeeds.
         RED at baseline: scaffolding (no PhoneAllocator).
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
import sa_support as sa

pytestmark = [pytest.mark.postgres, pytest.mark.usefixtures("sa_guard")]

DISPATCH = "m05_register_dispatch"
PHONE_X = "+15553100001"
PHONE_Y = "+15553100002"


def _stop(install: sa.SAInstall, phone: str) -> None:
    assert sa.inbound(install, sa.new_id(), phone, "stop")["decision"] == "opt_out"


def test_sa_a2a_duplicate_phone_after_stop_refuses_dispatch(sa_install: sa.SAInstall) -> None:
    sa_install.require()
    first = sa.new_id()
    sa.seed_patient(sa_install, first, PHONE_X)
    _stop(sa_install, PHONE_X)
    second = sa.new_id()
    (ref,) = sa.seed_patient(sa_install, second, PHONE_X)  # the injected duplicate
    sa.refused(sa_install, DISPATCH, sa.dispatch_cmd(sa.new_id(), ref), "CONTACT_OPTED_OUT")


def test_sa_a2c_control_distinct_phone_dispatches(sa_install: sa.SAInstall) -> None:
    sa_install.require()
    first = sa.new_id()
    sa.seed_patient(sa_install, first, PHONE_Y)
    _stop(sa_install, PHONE_Y)
    second = sa.new_id()
    (ref,) = sa.seed_patient(sa_install, second, "+15553100003")
    reminder = sa.new_id()
    assert sa.dispatch(sa_install, reminder, ref)["outcome"] == "registered"
    assert sa.window(sa_install, reminder)["state"] == "awaiting"


def _scripted(values: list[int]) -> Iterator[int]:
    yield from values
    raise AssertionError("scripted draw exhausted")


def test_sa_a2d_allocator_duplicate_then_fresh_dispatches(sa_install: sa.SAInstall) -> None:
    sa_install.require()
    cls = getattr(sa, "PhoneAllocator", None)
    if cls is None:
        pytest.fail("SCAFFOLDING: sa_support.PhoneAllocator does not exist yet")
    draws = _scripted([3_200_001, 3_200_001, 3_200_002])
    allocator = cls(lambda: next(draws))
    phone_a, phone_b = allocator.next(), allocator.next()
    assert (phone_a, phone_b) == ("+15553200001", "+15553200002")
    sa.seed_patient(sa_install, sa.new_id(), phone_a)
    _stop(sa_install, phone_a)
    (ref,) = sa.seed_patient(sa_install, sa.new_id(), phone_b)
    reminder = sa.new_id()
    assert sa.dispatch(sa_install, reminder, ref)["outcome"] == "registered"
    assert sa.window(sa_install, reminder)["state"] == "awaiting"
