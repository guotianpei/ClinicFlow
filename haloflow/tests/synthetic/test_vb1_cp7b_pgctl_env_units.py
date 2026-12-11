"""VB1 CP7b D2: `pg_ctl start` child environment (test support, no database).

Pins the aligned D2 delta in `b2_support.pg_ctl_start_env`. An absent or empty LC_ALL becomes "C",
a nonempty LC_ALL is preserved, and every other variable is copied unchanged. The input mapping
(and so the parent `os.environ`) is never mutated.
"""

from __future__ import annotations

import os

import b2_support as s
import pytest


@pytest.mark.parametrize("given", [None, ""], ids=["absent", "empty"])
def test_cp7b_d2_lc_all_fallback_is_c(given: str | None) -> None:
    base = {"PATH": "/x", "HALOFLOW_SYNTHETIC_PG_BIN": "/pg"}
    if given is not None:
        base["LC_ALL"] = given
    before = dict(base)
    env = s.pg_ctl_start_env(base)
    assert env == {**before, "LC_ALL": "C"}
    assert base == before


def test_cp7b_d2_nonempty_lc_all_preserved() -> None:
    base = {"PATH": "/x", "LC_ALL": "en_US.UTF-8", "LANG": "fr_FR.UTF-8"}
    before = dict(base)
    env = s.pg_ctl_start_env(base)
    assert env == before
    assert env is not base
    assert base == before


def test_cp7b_d2_parent_environment_untouched(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LC_ALL", raising=False)
    env = s.pg_ctl_start_env(os.environ)
    assert env["LC_ALL"] == "C"
    assert "LC_ALL" not in os.environ
