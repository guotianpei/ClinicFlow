"""CPO-G1 (Codex REVISE cb067711): the stop client's absolute deadline - deterministic boundary
controls (no database, no server). SYNTHETIC ONLY.

Model: a monotonic clock that advances only when a modelled dependency takes time.
`main -> socket_command -> _stop -> _probe` and every timeout constant are the production ones;
only the run-dir lock, the socket exchange and `psycopg.connect` are modelled. Every modelled
operation takes a declared duration WITHIN the per-operation limit the client passed
(`connect_timeout`, the `statement_timeout` option); an operation longer than its limit fails
the way libpq/PostgreSQL would (OperationalError / QueryCanceled after the limit). So only an
absolute budget across connection, statements and retries can bound the total.

Contract (plan v1r3 section 1.4, pinned here independently of vbc_ops): the probes end by
min(start + 74, lock-free + 12); a confirmation that cannot finish in that budget is
STOPPED_UNCONFIRMED (5) with detail `probe_deadline`, never a late STOPPED; no probe attempt
starts with less than 2 s of the budget left; the lock wait still ends in STOP_TIMEOUT (4) at
start + 63 s. The real-clock rows (stalled response, late lock with a slow probe, retry near
exhaustion, prompt confirmation through the same proxy) are in
tests/synthetic/test_vbc_ops_postgres.py (G1R rows)."""

from __future__ import annotations

import contextlib
import io
import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Final

import psycopg
import pytest

from haloflow.m05 import vbc_ops as vo
from haloflow.synthetic import dsn

PROBE_END_FROM_START_S: Final = 74.0     # start + 75 - 1 (plan 1.4)
PROBE_WINDOW_S: Final = 12.0             # lock-free + 12 (plan 1.4)
MIN_ATTEMPT_S: Final = 2.0               # no attempt starts with less budget than this
STOP_TIMEOUT_AT_S: Final = 63.0
EXCHANGE_S: Final = 0.05


@dataclass
class Model:
    """One scenario: when the lock is freed, how long a connect / a statement takes for an
    attempt that starts at time t, and whether K_V is free at time t."""

    release_at: float
    connect_s: Callable[[float], float]
    statement_s: Callable[[float], float]
    kv_free: Callable[[float], bool] = lambda t: True
    now: float = 0.0
    attempts: list[dict[str, Any]] = field(default_factory=list)

    def advance(self, s: float) -> None:
        self.now += s


class _Conn:
    def __init__(self, m: Model, stmt_s: float, limit_s: float) -> None:
        self.m, self.stmt_s, self.limit_s = m, stmt_s, limit_s

    def __enter__(self) -> _Conn:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def execute(self, sql: str, params: Any = None) -> Any:
        if self.stmt_s > self.limit_s:
            self.m.advance(self.limit_s)
            raise psycopg.errors.QueryCanceled("statement timeout (model)")
        self.m.advance(self.stmt_s)
        if "pg_database" in sql:
            value: tuple[Any, ...] = (123,)
        elif "pg_try_advisory_lock" in sql:
            value = (self.m.kv_free(self.m.now),)
        elif "pg_advisory_unlock" in sql:
            value = (True,)
        else:
            value = (0,)
        return SimpleNamespace(fetchone=lambda: value)


def _statement_limit_s(options: str) -> float:
    found = re.fullmatch(r"-c statement_timeout=(\d+)", options)
    assert found is not None, options
    return int(found.group(1)) / 1000


@contextlib.contextmanager
def _modelled(m: Model) -> Iterator[None]:
    class Lock:
        def __init__(self, run_dir: str) -> None:
            pass

        def held(self) -> bool:
            return m.now < m.release_at

        def lifespan(self) -> str:
            return "modelg1"

    def exchange(path: str, line: bytes, reply_s: float) -> tuple[str, bytes]:
        m.advance(EXCHANGE_S)
        return "reply", b'{"stopping":true}'

    def connect(conninfo: str, **kw: Any) -> _Conn:
        begin = m.now
        limit = float(kw["connect_timeout"])
        took = m.connect_s(begin)
        m.attempts.append({"start": begin, "connect_timeout": limit,
                           "statement_timeout": _statement_limit_s(kw["options"])})
        if took > limit:
            m.advance(limit)
            raise psycopg.OperationalError("connection timeout (model)")
        m.advance(took)
        return _Conn(m, m.statement_s(begin), _statement_limit_s(kw["options"]))

    endpoint = SimpleNamespace(target="haloflow_test_model", conninfo=lambda db: "")
    clock = SimpleNamespace(monotonic=lambda: m.now, sleep=m.advance)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(vo, "time", clock)
        mp.setattr(vo, "_Lock", Lock)
        mp.setattr(vo, "_socket_refusal", lambda p: None)
        mp.setattr(vo, "_exchange", exchange)
        mp.setattr(psycopg, "connect", connect)
        mp.setattr(dsn, "parse_admin_dsn", lambda *a, **k: endpoint)
        yield


def _stop(m: Model) -> tuple[int, dict[str, Any]]:
    buf = io.StringIO()
    with _modelled(m), contextlib.redirect_stdout(buf):
        rc = vo.main(["stop"], environ={"VBC_RUN_DIR": "/nonexistent/model-g1"})
    lines = [ln for ln in buf.getvalue().splitlines() if ln.strip()]
    assert len(lines) == 1, buf.getvalue()
    return rc, dict(json.loads(lines[0]))


def _budget_end(m: Model) -> float:
    return min(PROBE_END_FROM_START_S, m.release_at + PROBE_WINDOW_S)


def test_g1d_late_lock_slow_first_probe_is_unconfirmed() -> None:
    """Codex G1 case 1: lock freed at start + 62.9; one connect takes 4.9 s (< 5) and each of
    the four statements 1.99 s (< 2): the attempt ends at 75.76 > 74. Result: no late STOPPED
    - STOPPED_UNCONFIRMED (5), detail `probe_deadline`."""
    m = Model(release_at=62.9, connect_s=lambda t: 4.9, statement_s=lambda t: 1.99)
    rc, out = _stop(m)
    assert (rc, out["result"]) == (vo.EXIT_STOPPED_UNCONFIRMED, "STOPPED_UNCONFIRMED"), out
    assert "probe_deadline" in out["detail"], out
    assert out["reply"] == "stopping", out
    for a in m.attempts:
        assert a["connect_timeout"] <= 5 and a["statement_timeout"] <= 2, a


def test_g1d_retry_near_exhaustion_starts_no_late_attempt() -> None:
    """Codex G1 case 2: lock freed at 62.9; attempts fail fast (K_V held) until 73.5, then a
    connect takes 4.9 s and statements 1.99 s each with K_V free (unmodelled: a final attempt
    at 73.7 would end at 86.56). Result: STOPPED_UNCONFIRMED (5), never STOPPED; no attempt
    starts with less than 2 s of the budget (74) left."""
    slow_from = 73.5
    m = Model(release_at=62.9,
              connect_s=lambda t: 4.9 if t >= slow_from else 0.01,
              statement_s=lambda t: 1.99 if t >= slow_from else 0.01,
              kv_free=lambda t: t >= slow_from)
    rc, out = _stop(m)
    assert (rc, out["result"]) == (vo.EXIT_STOPPED_UNCONFIRMED, "STOPPED_UNCONFIRMED"), out
    assert out["detail"], out
    late = [a for a in m.attempts if a["start"] > _budget_end(m) - MIN_ATTEMPT_S]
    assert late == [], late
    assert m.attempts, "no probe attempt at all"


def test_g1d_retry_window_after_early_release_is_bounded() -> None:
    """Lock freed at 1.0 (budget end 13.0 = lock-free + 12): attempts fail fast until 9.0,
    then every attempt is slow (connect 4.9, statements 1.99, K_V free) and would end at
    ~21.9. Result: STOPPED_UNCONFIRMED (5) with `probe_deadline`; no attempt starts after
    13.0 - 2."""
    slow_from = 9.0
    m = Model(release_at=1.0,
              connect_s=lambda t: 4.9 if t >= slow_from else 0.01,
              statement_s=lambda t: 1.99 if t >= slow_from else 0.01,
              kv_free=lambda t: t >= slow_from)
    rc, out = _stop(m)
    assert (rc, out["result"]) == (vo.EXIT_STOPPED_UNCONFIRMED, "STOPPED_UNCONFIRMED"), out
    assert "probe_deadline" in out["detail"], out
    late = [a for a in m.attempts if a["start"] > _budget_end(m) - MIN_ATTEMPT_S]
    assert late == [], late


def test_g1d_prompt_confirmation_is_stopped() -> None:
    """Control: lock freed at 1.0, fast connect and statements, K_V free -> STOPPED (0),
    detail [], one attempt, elapsed well inside the budget."""
    m = Model(release_at=1.0, connect_s=lambda t: 0.01, statement_s=lambda t: 0.01)
    rc, out = _stop(m)
    assert (rc, out["result"], out["detail"]) == (vo.EXIT_STOPPED, "STOPPED", []), out
    assert len(m.attempts) == 1, m.attempts
    assert out["elapsed_s"] < 2.0, out


def test_g1d_confirmation_just_inside_budget_is_stopped() -> None:
    """Control at the boundary: lock freed at 62.9, an attempt of 4.9 + 4 x 1.5 = 10.9 s ends
    at 73.8 < 74 -> STOPPED (0). The budget refuses only what does not fit."""
    m = Model(release_at=62.9, connect_s=lambda t: 4.9, statement_s=lambda t: 1.5)
    rc, out = _stop(m)
    assert (rc, out["result"], out["detail"]) == (vo.EXIT_STOPPED, "STOPPED", []), out


def test_g1d_lock_never_free_is_stop_timeout_at_63() -> None:
    """Control: the lock is never freed -> STOP_TIMEOUT (4) at start + 63 s, no probe."""
    m = Model(release_at=float("inf"), connect_s=lambda t: 0.01, statement_s=lambda t: 0.01)
    rc, out = _stop(m)
    assert (rc, out["result"]) == (vo.EXIT_STOP_TIMEOUT, "STOP_TIMEOUT"), out
    assert STOP_TIMEOUT_AT_S <= m.now < STOP_TIMEOUT_AT_S + 0.1, m.now
    assert m.attempts == [], m.attempts
