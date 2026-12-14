"""PT I4 consumer (group wA, first module). Collected only by the nested I4/I4f runs
(``-o python_files=consumer_*.py``), never by the gate. Frozen with the PT tests."""

import pytest

from i4_observe import observe, rendezvous

pytestmark = pytest.mark.xdist_group("wA")


def test_use_1(migrated_database: str, role_logins: dict[str, str],
               shared_fixture_setups: dict[str, int]) -> None:
    rendezvous("wA")
    observe(__name__, "test_use_1", migrated_database, shared_fixture_setups)


def test_use_2(migrated_database: str, role_logins: dict[str, str],
               shared_fixture_setups: dict[str, int]) -> None:
    observe(__name__, "test_use_2", migrated_database, shared_fixture_setups)


def test_use_3(migrated_database: str, role_logins: dict[str, str],
               shared_fixture_setups: dict[str, int]) -> None:
    observe(__name__, "test_use_3", migrated_database, shared_fixture_setups)
