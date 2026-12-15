"""UC1 part B (M05) fixtures.

The session database fixtures come from tests/conftest.py. M05 reuses the M02
harness (`m02_support`: identities, provisioning, tenant reset) by putting
tests/m02 on the import path; nothing in tests/m02 is modified.

B1..B4 installed M05 through a TEST registry (part A units + the M05 units) and a
TEST provisioning manifest (production + the M05 owner at USAGE+CREATE) until every
M05 route existed (Codex 20261031T190524Z). B5 composes M05 and the staff directory
into production (target 25, both owners at USAGE+CREATE); the isolated target-20
M05 registry stays as an explicit test fixture (harness migration H2).

Installation is deferred into the test body (`M05Install.require()`), never fixture
setup, so a missing M05 implementation makes each row FAIL in its own body rather
than ERROR in setup (the class-B red rule from part A, Codex packet-v1 review P1).
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from types import ModuleType

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "m02"))

import m02_support  # noqa: E402
import m05_support  # noqa: E402
import sa_support  # noqa: E402
import sb_support  # noqa: E402
from m05_harness import M05Install  # noqa: E402
from staff_support import StaffInstall  # noqa: E402

#: VB1 loggers (CP7a R13 emitters). Only these are re-enabled by the fixture below.
_VB1_LOGGERS = ("haloflow.m05.vb_booking", "haloflow.synthetic.vb_wiring")


@pytest.fixture(autouse=True)
def _vb1_loggers_enabled() -> Iterator[None]:
    """Re-enable the two VB1 loggers if an earlier in-process alembic run disabled them.

    alembic/env.py calls `fileConfig(alembic.ini)`, whose default disable_existing_loggers=True
    disables every logger that already exists when a migration runs. Since CP7a the VB1
    modules create their loggers at import, so every install after that import silences them,
    and a positive log row (CP7a LG/SIM rows, the T26 capture control) fails while a negative
    one would pass vacuously. This is the established precedent (test_sj_postgres J12,
    tests/synthetic test_b3b/test_b4/test_el4 `_haloflow_loggers_enabled`), narrowed to the
    two VB1 loggers. The previous state is restored on exit. It changes no production code."""
    loggers = [logging.getLogger(n) for n in _VB1_LOGGERS]
    before = [lg.disabled for lg in loggers]
    for lg in loggers:
        lg.disabled = False
    try:
        yield
    finally:
        for lg, was in zip(loggers, before, strict=True):
            lg.disabled = was


@pytest.fixture
def m05() -> ModuleType:
    return m05_support


@pytest.fixture
def m02() -> ModuleType:
    return m02_support


@pytest.fixture(scope="session")
def m02_ids(migrated_database: str, role_logins: dict[str, str]) -> m02_support.Identities:
    return m02_support.Identities(admin=migrated_database, logins=role_logins)


@pytest.fixture(scope="session")
def m05_reset(
    reset_tenants: Callable[[str, Sequence[str], Sequence[str]], None],
    m02_ids: m02_support.Identities,
) -> Callable[[tuple[str, str]], None]:
    def _reset(tenant: tuple[str, str]) -> None:
        reset_tenants(m02_ids.admin, [tenant[0]], [tenant[1]])

    return _reset


@pytest.fixture(scope="module")
def m05_install(
    request: pytest.FixtureRequest,
    m02_ids: m02_support.Identities,
    m05_reset: Callable[[tuple[str, str]], None],
) -> Iterator[M05Install]:
    """One synthetic tenant per module, removed before and after; installed lazily."""

    tenant = m02_support.tenant_for(f"{request.module.__name__}:m05")
    m05_reset(tenant)
    try:
        yield M05Install(m02_ids, tenant)
    finally:
        m05_reset(tenant)


@pytest.fixture(scope="module")
def staff_install(
    request: pytest.FixtureRequest,
    m02_ids: m02_support.Identities,
    m05_reset: Callable[[tuple[str, str]], None],
) -> Iterator[StaffInstall]:
    """MA-10: one synthetic tenant per module, installed through the staff test
    registry (target 25 since B3b); removed before and after; installed lazily."""

    tenant = m02_support.tenant_for(f"{request.module.__name__}:staff")
    m05_reset(tenant)
    try:
        yield StaffInstall(m02_ids, tenant)
    finally:
        m05_reset(tenant)


@pytest.fixture(scope="module")
def staff_foreign_install(
    request: pytest.FixtureRequest,
    m02_ids: m02_support.Identities,
    m05_reset: Callable[[tuple[str, str]], None],
) -> Iterator[StaffInstall]:
    """A second clinic, for other-tenant ids (DR-01, MA-10d)."""

    tenant = m02_support.tenant_for(f"{request.module.__name__}:staff:foreign")
    m05_reset(tenant)
    try:
        yield StaffInstall(m02_ids, tenant)
    finally:
        m05_reset(tenant)


# L-1S package S-A: one tenant per module, installed through the S-A TEST registry
# (target 42) lazily in the row body; a second tenant for cross-tenant rows.
@pytest.fixture(scope="module")
def sa_install(
    request: pytest.FixtureRequest,
    m02_ids: m02_support.Identities,
    m05_reset: Callable[[tuple[str, str]], None],
) -> Iterator[sa_support.SAInstall]:
    yield from sa_support.module_install(request, m02_ids, m05_reset, "sa")


@pytest.fixture(scope="module")
def sa_other_install(
    request: pytest.FixtureRequest,
    m02_ids: m02_support.Identities,
    m05_reset: Callable[[tuple[str, str]], None],
) -> Iterator[sa_support.SAInstall]:
    yield from sa_support.module_install(request, m02_ids, m05_reset, "sa:other")


@pytest.fixture(scope="module")
def sa_bare_install(
    request: pytest.FixtureRequest,
    m02_ids: m02_support.Identities,
    m05_reset: Callable[[tuple[str, str]], None],
) -> Iterator[sa_support.SAInstall]:
    """S-A units WITHOUT the test profile: what the units alone install."""

    yield from sa_support.module_install(request, m02_ids, m05_reset, "sa:bare", profile=False)


# L-1S package S-B: S-A install shape through the S-B TEST registry (target 45).
@pytest.fixture(scope="module")
def sb_install(
    request: pytest.FixtureRequest,
    m02_ids: m02_support.Identities,
    m05_reset: Callable[[tuple[str, str]], None],
) -> Iterator[sb_support.SBInstall]:
    yield from sb_support.module_install(request, m02_ids, m05_reset, "sb")


@pytest.fixture(scope="module")
def sb_other_install(
    request: pytest.FixtureRequest,
    m02_ids: m02_support.Identities,
    m05_reset: Callable[[tuple[str, str]], None],
) -> Iterator[sb_support.SBInstall]:
    yield from sb_support.module_install(request, m02_ids, m05_reset, "sb:other")


SA_CALL_FAILED = pytest.StashKey[bool]()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> Iterator[None]:
    """Record a failed call phase, so `sa_guard` does not add a teardown ERROR to a
    row whose body already FAILED (the mutation checker judges assertion-level
    failures; a body failure plus a teardown error would read as a setup/teardown
    error). A swallowed forbidden use in a PASSING body still fails at teardown."""

    outcome = yield
    report = outcome.get_result()  # type: ignore[attr-defined]
    if report.when == "call" and report.failed:
        item.stash[SA_CALL_FAILED] = True


@pytest.fixture
def sa_guard(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Iterator[list[str]]:
    """R-SA-10: active for every S-A PostgreSQL row (pytestmark usefixtures); fails
    the row at teardown on any forbidden use, even one the code swallowed (unless the
    body already failed: see pytest_runtest_makereport)."""

    calls = sa_support.install_guard(monkeypatch)
    yield calls
    if not request.node.stash.get(SA_CALL_FAILED, False):
        assert calls == [], f"S-A side effect attempted: {calls}"
