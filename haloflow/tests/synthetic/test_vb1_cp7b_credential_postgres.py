"""VB1 CP7b PostgreSQL rows: K_V, rotation and activation, revocation, guard negatives, F1
concurrency, plaintext absence and commit uncertainty. SYNTHETIC ONLY. RED BY DESIGN.

Design: claude_vb1-cp7b-design-v1r4-2026-12-11.md (ALIGNED, Codex 81e5e05f). Every production
name used here is listed in the CP7b test API contract (cp7b_test_api_contract.md, including
"## Added by helper B"). Production modules are imported inside each row (via the shared
support helpers), so an absent module or profile fails that row in its own body, never the
collection. Each row installs its own voice profile on its own fresh cluster (`pg`).

Rows -> design sections -> mutants discriminated (design 8):
- kv_busy_held_by_session / kv_busy_second_lifecycle (2.1 K_V): VOICE_RUNTIME_BUSY before any
  credential read or write (server trace of the refused lifespan) -> mutant "rotate before
  K_V", "K_V on a non-retained connection".
- rotation_* (2.2): client uuid4 id, t_act, retire-at-t_act without delete,
  replaces_credential_id, history, other lines/multi-line rows untouched -> mutants "delete
  instead of retire", "retire all lines", "server-generated id", "valid_from = now()".
- line_invalid (2.2): VOICE_LINE_INVALID for zero / two lines (A1 seal bypassed in-process,
  see the row) -> mutant "first line wins".
- clock_behind_* (2.2, 2.3, R4): refusal above 5 s, the 5 s boundary accepted, a 30 s
  refusal -> mutants "floor removed", "> vs >=".
- r4_* (2.3, R4): real command paths at an unchanged restart clock and at a 3 s backward base
  without advancing the test clock; revoke at the activation instant; new token valid, every
  older token refused -> mutants "raw base clock for commands", "floor removed".
- revoke_at_stop_* (2.4): end = bump(valid_from + 1us), own id only -> mutants "revoke by
  line", "end = raw clock".
- revoke_skipped_then_retired / revoke_uncertain_commit (2.4, 3.4 commit uncertainty, R3):
  the drain continues, the next start retires -> mutants "revoke failure terminal",
  "deadline not reported".
- guard_refused_at_start / _at_stop (2.2, 2.4, F1): rows unchanged -> mutant "write before
  the guard".
- f1_concurrent_starts_* (F1): two real lifecycles in two threads released together by
  barriers right before their K_V try-locks; exactly one rotation -> mutant "K_V after
  rotate".
- f1_delayed_old_revoke (F1, 2.4): a late L1 revoke never touches L2's row -> mutant "revoke by
  line / without own-id predicate".
- f1_restart_after_crash (F1): a real process death (os._exit) leaves a valid row; the next
  start retires it.
- plaintext_absent (2.4, 6): state dir, logs, server log, every table (sha256 only),
  responses, repr -> mutant "token persisted / logged".
- rotate_commit_uncertain / rotate_deadline_before_sql (2.2, 3.4): STARTUP_FAILED with
  VOICE_CREDENTIAL_UNCERTAIN; the next start retires; a never-committed id is a no-op.
  rotate_commit_uncertain and revoke_uncertain_commit are POST-COMMIT CONTROLS (TAIL_HOLD).
- commit_in_flight_seam_control[before_send|after_ack x short|terminal] (CONTROL, passes at
  RED): the test-side driver seam on a connection with the PRODUCTION server options
  (statement/lock/idle_in_transaction timeouts 2 s, client_connection_check_interval 200 ms);
  the 4 s terminal hold: before_send -> the server terminates the idle in transaction
  session, COMMIT fails, nothing durable; after_ack -> durable, delivered after release.
- rotate_commit_in_flight / revoke_commit_in_flight [after_ack-released | after_ack-terminal |
  before_send-server_rolled_back] (R5, 2.2/2.4/3.4; Codex REVISE 69521b8 F1/F2): after_ack
  is the deciding late-durable path (op pending and K_V excluded until joined, uncertain
  reported, durable after release; terminal retains K_V and K_S, then explicit teardown of
  both). before_send is a PRE-SEND hold (idle in transaction, NOT a server-active COMMIT):
  held until the server terminates the session, then the COMMIT fails, nothing is durable,
  the op ends, uncertain still reported; the next start behaves accordingly -> mutants
  "cancellation inside commit treated as not-committed / closed early", "server-side
  options dropped".
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import b2_support as s
import b3a_support as b3
import b3b_support as bb
import el4_support as e4
import psycopg
import pytest

pytestmark = pytest.mark.postgres

VOICE = "voice"
APP = "cp7b-cred"
CLINIC = "syn-voice-clinic"
SIM_ROUTE = "/synthetic/v1/simulator/voice"
US = timedelta(microseconds=1)
SLACK = 1.0


# ---------------------------------------------------------------------------- fixtures

@pytest.fixture(autouse=True)
def _haloflow_loggers_enabled() -> Iterator[None]:
    manager = logging.Logger.manager
    names = [n for n, lg in list(manager.loggerDict.items())
             if (n == "haloflow" or n.startswith("haloflow."))
             and isinstance(lg, logging.Logger) and lg.disabled]
    for n in names:
        logging.getLogger(n).disabled = False
    try:
        yield
    finally:
        for n in names:
            logging.getLogger(n).disabled = True


@pytest.fixture(autouse=True)
def _seams_reset() -> Iterator[None]:
    """Every test-only seam is None again after each row (absent modules are skipped)."""
    yield
    hooks = sys.modules.get("haloflow.synthetic.hooks")
    if hooks is not None:
        hooks.FAULT = None
        hooks.AFAULT = None
    adm = sys.modules.get("haloflow.synthetic.vb_admin")
    if adm is not None:
        adm.TAIL_HOLD = None
        adm.BODY_HOLD = None
    rt = sys.modules.get("haloflow.synthetic.vb_runtime")
    if rt is not None:
        rt.BOOK_PAUSE = None


@pytest.fixture
def pg(tmp_path: Path) -> Iterator[s.PgCluster]:
    import shutil

    with s.cluster(tmp_path) as c:
        yield c
    s.reap()
    shutil.rmtree(tmp_path / "pg", ignore_errors=True)


# ---------------------------------------------------------------------------- helpers

def _install(pg: s.PgCluster, tmp_path: Path) -> b3.Install:
    return e4.install(pg, tmp_path, VOICE)


def _q(inst: b3.Install, text: str, params: Any = None) -> list[tuple[Any, ...]]:
    return e4.q(inst, text, params)


def _creds(inst: b3.Install) -> list[dict[str, Any]]:
    rows = _q(inst, "SELECT credential_id::text, token_sha256, line_ids, valid_from,"
              " valid_until, replaces_credential_id::text, created_at"
              " FROM {s}.m05_vb_integrations ORDER BY valid_from, credential_id")
    keys = ("credential_id", "token_sha256", "line_ids", "valid_from", "valid_until",
            "replaces_credential_id", "created_at")
    return [dict(zip(keys, r, strict=True)) for r in rows]


def _by_id(inst: b3.Install) -> dict[str, dict[str, Any]]:
    return {r["credential_id"]: r for r in _creds(inst)}


def _line(inst: b3.Install) -> str:
    ((line,),) = _q(inst, "SELECT line_id FROM {s}.m05_vb_lines WHERE clinic_id = %s",
                    (CLINIC,))
    return str(line)


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _target_oid(inst: b3.Install) -> int:
    ((oid,),) = inst.admin("SELECT oid FROM pg_database WHERE datname = %s", (s.TARGET_DB,),
                           db="postgres")
    return int(oid)


def _kv_free(inst: b3.Install) -> bool:
    """True iff a second session can take K_V now (then releases it)."""
    k = s.mod("vb_runtime").K_V_CLASS
    oid = _target_oid(inst)
    with inst.c.connect("postgres") as a:
        got = bool(a.execute("SELECT pg_try_advisory_lock(%s, %s)", (k, oid)).fetchone()[0])  # type: ignore[index]
        if got:
            a.execute("SELECT pg_advisory_unlock(%s, %s)", (k, oid))
    return got


def _names(inst: b3.Install, prefix: str) -> list[str]:
    with inst.c.connect("postgres") as a:
        return sorted(str(r[0]) for r in a.execute(
            "SELECT application_name FROM pg_stat_activity"
            " WHERE starts_with(application_name, %s)", (prefix,)).fetchall())


def _lc(inst: b3.Install, app: str = APP, **kw: Any) -> Any:
    return e4.lifecycle(inst, profile=VOICE, app_name=app, **kw)


def _refused(exc: BaseException) -> str:
    return str(getattr(exc, "code", type(exc).__name__))


async def _start_refused(lc: Any) -> str:
    errors = s.mod("errors")
    try:
        await lc.start()
    except errors.SyntheticRefused as e:
        return str(e.code)
    raise AssertionError("start was not refused")


async def _stop(lc: Any) -> Any:
    if lc.state == "RUNNING":
        lc.request_stop("TEST")
    return await asyncio.wait_for(lc.wait_stopped(), 90)


def _seed_row(inst: b3.Install, line_ids: list[str], *, valid_until_null: bool = True,
              age_s: float = 60) -> str:
    """FIXTURE: a credential row admin-side (synthetic hash; no plaintext exists). Used only
    after the first start, when `m05_vb_integrations` row contents are runtime-mutable."""
    cid = str(uuid.uuid4())
    _q(inst, "INSERT INTO {s}.m05_vb_integrations (credential_id, token_sha256, line_ids,"
       " valid_from, valid_until, replaces_credential_id, created_at) VALUES (%s, %s, %s,"
       " clock_timestamp() - make_interval(secs => %s), CASE WHEN %s THEN NULL ELSE"
       " clock_timestamp() + interval '1 day' END, NULL,"
       " clock_timestamp() - make_interval(secs => %s))",
       (cid, _sha(cid), line_ids, age_s, valid_until_null, age_s))
    return cid


def _first_start(inst: b3.Install) -> None:
    e4.first_start(inst, VOICE)


async def _session_kind(lc: Any, token: str, line: str) -> str:
    """The reply kind of the first ingress step (`session`) for `token` on the lifespan's
    unserved ingress app: SESSION_OPEN for a valid token, UNAUTHENTICATED otherwise."""
    sim = s.mod("vb_simulator")
    call = await sim.run_scripted_call(lc.voice.ingress, "unknown_caller_handoff", token=token,
                                       called_line=line,
                                       caller=sim.SimCaller(phone=bb.syn_phone(1),
                                                            dob="1970-01-01"))
    return call.steps[0].kind if call.steps else "NO_STEP"


async def _served_call(app: Any, script: str = "book_and_confirm",
                       caller: str = "P1") -> bb.Resp:
    tok = await bb.session_token(app)
    return await bb.asgi(app, "POST", SIM_ROUTE, headers=bb.post_headers(tok),
                         body=bb.jbody({"script": script, "caller": caller}))


def _completed(r: bb.Resp) -> None:
    assert r.status == 200, (r.status, r.raw[:300])
    assert r.json["mode"] == "SIMULATED", r.json
    assert r.json["result"] == "COMPLETED", r.json


def _frozen(t: datetime) -> Callable[[], datetime]:
    return lambda: t


def _bump_epoch(inst: b3.Install) -> None:
    guard = s.mod("guard")
    ep = s.mod("dsn").parse_admin_dsn(inst.env["HALOFLOW_SYNTHETIC_ADMIN_DSN"], {})
    guard._takeover(ep, inst.state["nonce"], guard.new_epoch())


def _body_hold(fn: Callable[[str], Awaitable[None]]) -> None:
    s.mod("vb_admin").BODY_HOLD = fn


def _tail_hold(fn: Callable[[str], Awaitable[None]]) -> None:
    s.mod("vb_admin").TAIL_HOLD = fn


_STMT = re.compile(r"^\[(\d+)\] \[([^\]]*)\] LOG:  (?:statement|execute [^:]*): (.*)$")
_UPDATE_INTEGRATIONS = re.compile(r"\bUPDATE\s+(?:\"?\w+\"?\.)?\"?m05_vb_integrations\b", re.I)


def _log_size(inst: b3.Install) -> int:
    return (inst.c.root / "log").stat().st_size


def _stmts_since(inst: b3.Install, offset: int, app: str) -> list[str]:
    """Statements logged (b3.trace_on format) after byte `offset` by backends whose
    application_name is exactly `app` (multi-line statements joined, as b3.trace)."""
    with (inst.c.root / "log").open("rb") as f:
        f.seek(offset)
        text = f.read().decode(errors="replace")
    out: list[str] = []
    joining = False
    for raw in text.splitlines():
        m = _STMT.match(raw)
        if m:
            joining = m.group(2) == app
            if joining:
                out.append(m.group(3).strip())
        elif joining and raw.startswith(("\t", " ")) and "DETAIL:" not in raw:
            out[-1] += " " + raw.strip()
        else:
            joining = False
    return out


def _revoke_events(lc: Any) -> list[str]:
    return [e for e in lc.voice.events
            if e in ("VOICE_REVOKE_SKIPPED", "VOICE_REVOKE_UNCERTAIN")]


# ---------------------------------------------------------------------------- K_V

def test_cp7b_cred_kv_busy_held_by_session(pg: s.PgCluster, tmp_path: Path) -> None:
    """2.1: K_V held by a second session -> VOICE_RUNTIME_BUSY; the refused lifespan issued
    no statement on m05_vb_integrations (server trace) and wrote nothing."""
    inst = _install(pg, tmp_path)
    k = s.mod("vb_runtime").K_V_CLASS
    oid = _target_oid(inst)
    b3.trace_on(inst)
    before = _creds(inst)
    with inst.c.connect("postgres") as holder:
        assert holder.execute("SELECT pg_try_advisory_lock(%s, %s)", (k, oid)).fetchone() \
            == (True,)
        lc = _lc(inst)
        assert asyncio.run(_start_refused(lc)) == "VOICE_RUNTIME_BUSY"
        assert lc.state == "FAILED"
        assert _creds(inst) == before

        def refused_stmts() -> list[str]:
            return [x for st in b3.trace(inst, APP + "/v").values() for x in st]

        # positive control (and log-flush barrier): the refused lifespan's K_V try-lock IS in
        # the trace, so the absence below is observed on a trace that saw this lifespan
        s.wait_for(lambda: [x for x in refused_stmts() if "pg_try_advisory_lock" in x], 10)
        stmts = refused_stmts()
        assert [x for x in stmts if "pg_try_advisory_lock" in x], stmts
        assert not [x for x in stmts if "m05_vb_integrations" in x], stmts
        assert lc.voice is not None and lc.voice.credential_id is None
    s.wait_for(lambda: _names(inst, APP + "/v") == [], 30)
    assert _kv_free(inst)


def test_cp7b_cred_kv_busy_second_lifecycle(pg: s.PgCluster, tmp_path: Path) -> None:
    """2.1 / R3 ordinary: a second voice start while L1 lives -> VOICE_RUNTIME_BUSY, no write;
    L1's token stays valid."""
    inst = _install(pg, tmp_path)
    line = _line(inst)

    async def body() -> None:
        async with e4.running(inst, profile=VOICE, app_name=APP + "1") as (lc1, _app):
            rows = _creds(inst)
            assert len(rows) == 1
            lc2 = _lc(inst, APP + "2")
            assert await _start_refused(lc2) == "VOICE_RUNTIME_BUSY"
            assert _creds(inst) == rows
            assert await _session_kind(lc1, lc1.voice.token, line) == "SESSION_OPEN"
            assert not _kv_free(inst)
            assert _names(inst, APP + "2/") == []

    asyncio.run(body())


# ---------------------------------------------------------------------------- rotation

def test_cp7b_cred_rotation_first_start_row(pg: s.PgCluster, tmp_path: Path) -> None:
    """2.2: the first start writes exactly one row: client-side uuid4 id recorded on the
    VbRuntime, sha256 of the token, the clinic's single line, valid_from = created_at = t_act,
    valid_until NULL, no predecessor."""
    inst = _install(pg, tmp_path)
    line = _line(inst)
    assert _creds(inst) == []                          # the installer writes no credential

    async def body() -> None:
        async with e4.running(inst, profile=VOICE, app_name=APP) as (lc, _app):
            v = lc.voice
            assert isinstance(v.credential_id, uuid.UUID) and v.credential_id.version == 4
            (row,) = _creds(inst)
            assert row["credential_id"] == str(v.credential_id)
            assert row["token_sha256"] == _sha(v.token)
            assert row["line_ids"] == [line]
            assert row["valid_from"] == row["created_at"]
            assert row["valid_until"] is None and row["replaces_credential_id"] is None
            assert row["valid_from"] <= v.clock()

    asyncio.run(body())


def test_cp7b_cred_rotation_retires_valid_rows_history_and_other_lines(
        pg: s.PgCluster, tmp_path: Path) -> None:
    """2.2 + F1: previous still-valid rows of the line are retired with valid_until = t_act
    (no delete; replaces_credential_id set); a row already ended stays as it was (history);
    another line's row and a multi-line row are untouched."""
    inst = _install(pg, tmp_path)
    line = _line(inst)
    _first_start(inst)
    (ended,) = _creds(inst)
    assert ended["valid_until"] is not None                    # revoked at the first stop
    crashed = _seed_row(inst, [line])                           # a crash leaves it valid
    other = _seed_row(inst, ["L-OTHER-1"])
    multi = _seed_row(inst, [line, "L-OTHER-2"])
    before = _by_id(inst)

    async def body() -> None:
        async with e4.running(inst, profile=VOICE, app_name=APP) as (lc, _app):
            now = _by_id(inst)
            new = now[str(lc.voice.credential_id)]
            t_act = new["valid_from"]
            assert set(now) == set(before) | {new["credential_id"]}       # nothing deleted
            assert now[crashed]["valid_until"] == t_act
            assert new["replaces_credential_id"] == crashed
            assert now[ended["credential_id"]] == before[ended["credential_id"]]
            assert now[other] == before[other]
            assert now[multi] == before[multi]
            assert new["valid_until"] is None and new["created_at"] == t_act
            assert t_act >= ended["valid_from"] + US

    asyncio.run(body())


def test_cp7b_cred_rotation_three_lifespans_history(pg: s.PgCluster, tmp_path: Path) -> None:
    """2.2: three lifespans -> three rows, each ended at its own stop, none deleted or
    rewritten by a later start; only the last token is valid."""
    inst = _install(pg, tmp_path)
    line = _line(inst)
    tokens: list[str] = []
    snapshots: list[dict[str, dict[str, Any]]] = []

    async def body() -> None:
        for n in range(3):
            async with e4.running(inst, profile=VOICE, app_name=f"{APP}{n}") as (lc, _app):
                for old in tokens:
                    assert await _session_kind(lc, old, line) == "UNAUTHENTICATED"
                assert await _session_kind(lc, lc.voice.token, line) == "SESSION_OPEN"
                tokens.append(lc.voice.token)
            snapshots.append(_by_id(inst))

    asyncio.run(body())
    assert [len(x) for x in snapshots] == [1, 2, 3]
    for earlier, later in zip(snapshots, snapshots[1:], strict=False):
        for cid, row in earlier.items():
            assert later[cid] == row                               # history preserved
    assert all(r["valid_until"] is not None for r in snapshots[-1].values())


@pytest.mark.parametrize("shape", ["zero_lines", "two_lines"])
def test_cp7b_cred_line_invalid(pg: s.PgCluster, tmp_path: Path, shape: str,
                                monkeypatch: pytest.MonkeyPatch) -> None:
    """2.2: not exactly one m05_vb_lines row for syn-voice-clinic -> VOICE_LINE_INVALID, no
    credential row. The lines table is install-sealed, so A1 would refuse first
    (STATE_DIVERGED); this row bypasses A1 in-process (test-only) to reach the rotate check."""
    inst = _install(pg, tmp_path)
    line = _line(inst)
    if shape == "zero_lines":
        _q(inst, "DELETE FROM {s}.m05_vb_lines WHERE line_id = %s", (line,))
    else:
        _q(inst, "INSERT INTO {s}.m05_vb_lines (line_id, clinic_id) VALUES ('L-SECOND', %s)",
           (CLINIC,))
    monkeypatch.setattr(s.mod("runtime").SyntheticRuntime, "attest", lambda self: None)
    lc = _lc(inst)
    assert asyncio.run(_start_refused(lc)) == "VOICE_LINE_INVALID"
    assert _creds(inst) == []
    s.wait_for(lambda: _names(inst, APP + "/v") == [], 30)
    assert _kv_free(inst) and b3.ks_free(inst)


# ---------------------------------------------------------------------------- clock (R4)

def _l1_at(inst: b3.Install, t0: datetime) -> dict[str, Any]:
    """A completed lifespan at the frozen clock t0; returns its row and token."""
    out: dict[str, Any] = {}

    async def body() -> None:
        async with e4.running(inst, profile=VOICE, app_name=APP + "1",
                              voice_clock=_frozen(t0)) as (lc, _app):
            out["token"] = lc.voice.token
            out["id"] = str(lc.voice.credential_id)

    asyncio.run(body())
    out["row"] = _by_id(inst)[out["id"]]
    return out


@pytest.mark.parametrize("back_s,accepted", [(5.0, True), (5.001, False), (30.0, False)])
def test_cp7b_cred_clock_behind_floor(pg: s.PgCluster, tmp_path: Path, back_s: float,
                                      accepted: bool) -> None:
    """2.2/2.3/R4: floor = max(valid_from) + 1us; floor - base > 5 s -> VOICE_CLOCK_BEHIND
    (rows unchanged, K_V free); exactly 5 s is accepted at t_act = floor."""
    inst = _install(pg, tmp_path)
    t0 = datetime.now(UTC).replace(microsecond=0)
    l1 = _l1_at(inst, t0)
    floor = l1["row"]["valid_from"] + US
    base = floor - timedelta(seconds=back_s)
    before = _creds(inst)
    lc = _lc(inst, APP + "2", voice_clock=_frozen(base))

    async def body() -> Any:
        if not accepted:
            return await _start_refused(lc)
        await lc.start()
        try:
            return _by_id(inst)[str(lc.voice.credential_id)]["valid_from"]
        finally:
            await _stop(lc)

    got = asyncio.run(body())
    if accepted:
        assert got == floor
    else:
        assert got == "VOICE_CLOCK_BEHIND"
        assert _creds(inst) == before
        s.wait_for(lambda: _names(inst, APP + "2/") == [], 30)
        assert _kv_free(inst)


@pytest.mark.parametrize("back_s", [0.0, 3.0])
def test_cp7b_cred_r4_restart_clock_real_commands(pg: s.PgCluster, tmp_path: Path,
                                                  back_s: float) -> None:
    """R4: L1 at the frozen clock t0 (revoke at the activation instant: valid_until =
    valid_from + 1us); L2 at an UNCHANGED (0 s) or 3 s backward base, never advanced: t_act =
    floor; a real served call completes at that clock; L2's token is valid at the ingress and
    L1's is refused. Mutants: the raw base clock for commands; the floor removed."""
    inst = _install(pg, tmp_path)
    line = _line(inst)
    t0 = datetime.now(UTC).replace(microsecond=0)
    l1 = _l1_at(inst, t0)
    assert l1["row"]["valid_from"] == t0
    assert l1["row"]["valid_until"] == t0 + US                  # revoke at activation instant
    base = t0 - timedelta(seconds=back_s)

    async def body() -> None:
        async with e4.running(inst, profile=VOICE, app_name=APP + "2",
                              voice_clock=_frozen(base)) as (lc, app):
            new = _by_id(inst)[str(lc.voice.credential_id)]
            assert new["valid_from"] == t0 + US                  # floor, not the base
            assert lc.voice.clock() == t0 + US
            _completed(await _served_call(app))                  # every command of a call
            assert await _session_kind(lc, lc.voice.token, line) == "SESSION_OPEN"
            assert await _session_kind(lc, l1["token"], line) == "UNAUTHENTICATED"
            assert _by_id(inst)[l1["id"]]["valid_until"] == t0 + US

    asyncio.run(body())


# ---------------------------------------------------------------------------- revoke at stop

def test_cp7b_cred_revoke_at_stop_own_id_only(pg: s.PgCluster, tmp_path: Path) -> None:
    """2.4: stop revokes the own row with end = bump(valid_from + 1us) (> valid_from, not in
    the future of the stop); other lines' and multi-line rows are unchanged; a same-line row
    still open and a same-line row already ended (both seeded AFTER the start, so the rotation
    never saw them) are unchanged -> mutants "revoke by line", "end = raw clock". The base clock
    is frozen at the row's start, so the effective clock at the stop is t_act = valid_from
    and bump(valid_from + 1us) is exactly valid_from + 1us; the drain is clean."""
    inst = _install(pg, tmp_path)
    line = _line(inst)
    _first_start(inst)
    other = _seed_row(inst, ["L-OTHER-1"])
    multi = _seed_row(inst, [line, "L-OTHER-2"])
    base = datetime.now(UTC)

    async def body() -> tuple[str, list[str], Any, datetime]:
        lc = _lc(inst, voice_clock=_frozen(base))
        await lc.start()
        cid = str(lc.voice.credential_id)
        same_open = _seed_row(inst, [line])
        same_ended = _seed_row(inst, [line], valid_until_null=False)
        before = _by_id(inst)
        assert before[same_open]["valid_until"] is None
        assert before[same_ended]["valid_until"] is not None
        res = await _stop(lc)
        return cid, [same_open, same_ended], (before, res), datetime.now(UTC)

    cid, seeded, (before, res), after_stop = asyncio.run(body())
    assert res.disposition == "drained", res
    now = _by_id(inst)
    own = now[cid]
    assert own["valid_from"] >= base
    assert own["valid_until"] == own["valid_from"] + US          # bump(valid_from + 1us)
    assert own["valid_until"] <= after_stop
    for k in (other, multi, *seeded):
        assert now[k] == before[k], k
    assert {k for k in now if now[k] != before[k]} == {cid}


def test_cp7b_cred_revoke_skipped_then_retired(pg: s.PgCluster, tmp_path: Path) -> None:
    """2.4 + 3.4: the revoke body misses ADMIN_OP_S before its SQL -> VOICE_REVOKE_SKIPPED or
    VOICE_REVOKE_UNCERTAIN recorded, the drain continues (not terminal), the row stays valid;
    the next start retires it at its t_act."""
    inst = _install(pg, tmp_path)
    adm = s.mod("vb_admin")
    calls: list[tuple[Any, ...]] = []

    async def slow(name: str) -> None:
        if name == "revoke":
            await asyncio.sleep(adm.ADMIN_OP_S + 1)

    async def body() -> tuple[str, Any, list[str]]:
        lc = _lc(inst, fatal_exit=lambda *a: calls.append(a))
        await lc.start()
        cid = str(lc.voice.credential_id)
        _body_hold(slow)
        res = await _stop(lc)
        return cid, res, _revoke_events(lc)

    cid, res, events = asyncio.run(body())
    assert calls == [] and res.disposition != "terminal", (calls, res)
    assert events and events[0] in ("VOICE_REVOKE_SKIPPED", "VOICE_REVOKE_UNCERTAIN")
    assert _by_id(inst)[cid]["valid_until"] is None
    s.mod("vb_admin").BODY_HOLD = None

    async def second() -> None:
        async with e4.running(inst, profile=VOICE, app_name=APP + "2") as (lc2, _app):
            rows = _by_id(inst)
            new = rows[str(lc2.voice.credential_id)]
            assert rows[cid]["valid_until"] == new["valid_from"]
            assert new["replaces_credential_id"] == cid

    asyncio.run(second())


def test_cp7b_cred_revoke_uncertain_commit(pg: s.PgCluster, tmp_path: Path) -> None:
    """POST-COMMIT CONTROL (TAIL_HOLD; R5: NOT a commit-in-flight observation - see
    test_cp7b_cred_revoke_commit_in_flight for cancellation during COMMIT).
    3.4 commit uncertainty at revoke: the seam is TAIL_HOLD (contract placement, lead
    decision 2026-12-12: awaited after the operation's SQL and its COMMIT, before its finally
    disposes the connection), here held past ADMIN_OP_S (a cancellable hold, so the tail ends
    at the cancel) -> VOICE_REVOKE_UNCERTAIN recorded, the drain continues and completes; the
    row is ended (the commit was durable); the next start's token is the only valid one."""
    inst = _install(pg, tmp_path)
    line = _line(inst)
    adm = s.mod("vb_admin")
    calls: list[tuple[Any, ...]] = []

    async def tail(name: str) -> None:
        if name == "revoke":
            await asyncio.sleep(adm.ADMIN_OP_S + 1)

    async def body() -> tuple[str, str, Any, list[str]]:
        lc = _lc(inst, fatal_exit=lambda *a: calls.append(a))
        await lc.start()
        cid, tok = str(lc.voice.credential_id), lc.voice.token
        _tail_hold(tail)
        res = await _stop(lc)
        return cid, tok, res, _revoke_events(lc)

    cid, tok, res, events = asyncio.run(body())
    assert calls == [] and res.disposition != "terminal", (calls, res)
    assert events == ["VOICE_REVOKE_UNCERTAIN"], events
    assert _by_id(inst)[cid]["valid_until"] is not None
    s.mod("vb_admin").TAIL_HOLD = None

    async def second() -> None:
        async with e4.running(inst, profile=VOICE, app_name=APP + "2") as (lc2, _app):
            assert await _session_kind(lc2, tok, line) == "UNAUTHENTICATED"
            assert await _session_kind(lc2, lc2.voice.token, line) == "SESSION_OPEN"
            valid = [r for r in _creds(inst) if r["valid_until"] is None]
            assert [r["credential_id"] for r in valid] == [str(lc2.voice.credential_id)]

    asyncio.run(second())


# ---------------------------------------------------------------------------- guard

def test_cp7b_cred_guard_refused_at_start(pg: s.PgCluster, tmp_path: Path) -> None:
    """2.2: an epoch bump before the rotate's guard -> the guard refuses (EPOCH_SUPERSEDED),
    no credential row is written or changed."""
    inst = _install(pg, tmp_path)
    _first_start(inst)
    before = _creds(inst)

    async def bump(name: str) -> None:
        if name == "rotate":
            await asyncio.to_thread(_bump_epoch, inst)

    _body_hold(bump)
    lc = _lc(inst)
    assert asyncio.run(_start_refused(lc)) == "EPOCH_SUPERSEDED"
    assert _creds(inst) == before
    s.wait_for(lambda: _names(inst, APP + "/v") == [], 30)
    assert _kv_free(inst)


def test_cp7b_cred_guard_refused_at_stop(pg: s.PgCluster, tmp_path: Path) -> None:
    """2.4: an epoch bump before the revoke's guard -> revoke refused, recorded
    VOICE_REVOKE_SKIPPED, the row unchanged (valid_until NULL), the drain not terminal."""
    inst = _install(pg, tmp_path)
    calls: list[tuple[Any, ...]] = []

    async def bump(name: str) -> None:
        if name == "revoke":
            await asyncio.to_thread(_bump_epoch, inst)

    async def body() -> tuple[str, dict[str, Any], Any, list[str]]:
        lc = _lc(inst, fatal_exit=lambda *a: calls.append(a))
        await lc.start()
        cid = str(lc.voice.credential_id)
        before = _by_id(inst)[cid]
        _body_hold(bump)
        res = await _stop(lc)
        return cid, before, res, _revoke_events(lc)

    cid, before, res, events = asyncio.run(body())
    assert events == ["VOICE_REVOKE_SKIPPED"], events
    assert _by_id(inst)[cid] == before
    assert calls == [] and res.disposition != "terminal", (calls, res)


# ---------------------------------------------------------------------------- F1 concurrency

def _threaded_starts(inst: b3.Install, apps: tuple[str, str]) -> dict[str, Any]:
    """Two real lifecycles, each in its own thread and event loop. Barrier 1 (hooks.FAULT at
    b3.start.a1, blocking each lifecycle's own thread) aligns the starts; barrier 2 (inside
    the K_V acquisition body, BODY_HOLD "kv", before its try-lock) releases both try-locks
    together, both sessions connected. Returns per app: ("running", lc) | ("refused", code)."""
    a1 = threading.Barrier(2)
    kv = threading.Barrier(2)
    stop = threading.Event()
    out: dict[str, Any] = {}
    hooks = s.mod("hooks")
    adm = s.mod("vb_admin")

    def fault(point: str, _info: Any) -> None:
        if point == "b3.start.a1":
            a1.wait(60)

    async def hold(name: str) -> None:
        if name == "kv":
            await asyncio.to_thread(kv.wait, 10)          # bounded; both starts reach it

    hooks.FAULT = fault
    adm.BODY_HOLD = hold

    def worker(app: str) -> None:
        async def main() -> None:
            lc = _lc(inst, app)
            try:
                await lc.start()
            except Exception as e:  # noqa: BLE001 - reported to the row
                out[app] = ("refused", _refused(e))
                return
            out[app] = ("running", lc)
            await asyncio.to_thread(stop.wait, 120)
            out[app + ":result"] = await _stop(lc)

        asyncio.run(main())

    threads = [threading.Thread(target=worker, args=(a,), daemon=True) for a in apps]
    for t in threads:
        t.start()
    s.wait_for(lambda: all(a in out for a in apps), 120)
    hooks.FAULT = None
    adm.BODY_HOLD = None
    out["_stop"] = stop
    out["_threads"] = threads
    return out


def _finish(out: dict[str, Any]) -> None:
    out["_stop"].set()
    for t in out["_threads"]:
        t.join(120)


@pytest.mark.parametrize("existing", [False, True])
def test_cp7b_cred_f1_concurrent_starts(pg: s.PgCluster, tmp_path: Path,
                                        existing: bool) -> None:
    """F1: concurrent starts released together before K_V: exactly one RUNNING, the other
    VOICE_RUNTIME_BUSY; exactly one new row; with existing rows, the crash-left valid row is
    retired exactly once (valid_until = the winner's t_act) and the ended row is unchanged."""
    inst = _install(pg, tmp_path)
    seeded: str | None = None
    if existing:
        _first_start(inst)
        seeded = _seed_row(inst, [_line(inst)])
    before = _by_id(inst)
    out = _threaded_starts(inst, (APP + "a", APP + "b"))
    try:
        states = sorted(v[0] for k, v in out.items() if k in (APP + "a", APP + "b"))
        assert states == ["refused", "running"], out
        (code,) = [v[1] for k, v in out.items() if k in (APP + "a", APP + "b")
                   and v[0] == "refused"]
        assert code == "VOICE_RUNTIME_BUSY"
        (lc,) = [v[1] for k, v in out.items() if k in (APP + "a", APP + "b")
                 and v[0] == "running"]
        now = _by_id(inst)
        assert set(now) - set(before) == {str(lc.voice.credential_id)}
        new = now[str(lc.voice.credential_id)]
        for cid, row in before.items():
            if cid == seeded:
                assert now[cid]["valid_until"] == new["valid_from"]
                assert new["replaces_credential_id"] == seeded
            else:
                assert now[cid] == row
    finally:
        _finish(out)


def test_cp7b_cred_f1_delayed_old_revoke(pg: s.PgCluster, tmp_path: Path) -> None:
    """F1 + 2.4: L1 loses its kv backend (involuntary loss) and stops; its revoke is held
    (resisting the cancel) while L2 acquires K_V and rotates; the late L1 revoke then runs its
    UPDATE by L1's OWN id only: L2's row stays valid and L2's token keeps working; L1's row ends
    no later than L2's t_act. Proof the late revoke really ran: the server statement trace
    shows an UPDATE on m05_vb_integrations from `<APP>1/v<L1>/adm` logged after the release,
    and across the release only L1's own row may differ (every other row byte-equal)."""
    inst = _install(pg, tmp_path)
    line = _line(inst)
    b3.trace_on(inst)
    cfg = s.mod("lifecycle").LifecycleConfig(t_quiesce=10)
    release = asyncio.Event()
    entered = asyncio.Event()
    calls: list[tuple[Any, ...]] = []

    async def hold(name: str) -> None:
        if name != "revoke" or release.is_set():
            return
        entered.set()
        while not release.is_set():
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.shield(release.wait())

    async def body() -> None:
        lc1 = _lc(inst, APP + "1", config=cfg, fatal_exit=lambda *a: calls.append(a))
        await lc1.start()
        id1 = str(lc1.voice.credential_id)
        (kv_pid,) = b3.backends(inst, f"{APP}1/v{lc1.voice.lifespan}/kv")
        assert s.terminate_backend(inst.c, kv_pid)
        _body_hold(hold)
        assert await lc1.voice.fence() is False
        assert lc1.stop_code == "RUNTIME_LEASE_LOST"
        await asyncio.wait_for(entered.wait(), 30)
        lc2 = _lc(inst, APP + "2")
        await lc2.start()
        try:
            id2 = str(lc2.voice.credential_id)
            at_release = _by_id(inst)
            t_act2 = at_release[id2]["valid_from"]
            adm_app = f"{APP}1/v{lc1.voice.lifespan}/adm"
            offset = _log_size(inst)
            release.set()
            res1 = await asyncio.wait_for(lc1.wait_stopped(), 60)
            assert calls == [] and res1.disposition != "terminal", (calls, res1)

            def late_updates() -> list[str]:
                return [x for x in _stmts_since(inst, offset, adm_app)
                        if _UPDATE_INTEGRATIONS.search(x)]

            assert await asyncio.to_thread(s.wait_for, late_updates, 10), \
                _stmts_since(inst, offset, adm_app)
            rows = _by_id(inst)
            assert set(rows) == set(at_release)
            assert {k for k in rows if rows[k] != at_release[k]} <= {id1}
            assert rows[id2] == at_release[id2]
            assert rows[id2]["valid_until"] is None
            assert rows[id1]["valid_until"] is not None
            assert rows[id1]["valid_until"] <= t_act2
            assert await _session_kind(lc2, lc2.voice.token, line) == "SESSION_OPEN"
            assert await _session_kind(lc2, lc1.voice.token, line) == "UNAUTHENTICATED"
        finally:
            release.set()
            await _stop(lc2)

    asyncio.run(body())


CRASH_CHILD = r"""
import asyncio, json, os, sys
cfg = json.loads(sys.argv[1])
sys.path.insert(0, cfg["src"])
from haloflow.synthetic import lifecycle

async def main():
    lc = lifecycle.SyntheticLifecycle(cfg["environ"], application_name=cfg["app"],
                                      profile="voice")
    await lc.start()
    print("CP7BCHILD " + json.dumps({"credential_id": str(lc.voice.credential_id),
                                     "token": lc.voice.token}), flush=True)
    os._exit(97)

asyncio.run(main())
"""


def test_cp7b_cred_f1_restart_after_crash(pg: s.PgCluster, tmp_path: Path) -> None:
    """F1: a real process death (os._exit after a successful voice start) leaves its row
    valid; once its backends are gone K_V is free; the next start retires that row at its
    t_act with replaces_credential_id, and the crashed token is refused."""
    inst = _install(pg, tmp_path)
    line = _line(inst)
    payload = json.dumps({"src": str(s.SRC), "environ": inst.env, "app": APP + "c"})
    p = subprocess.run([sys.executable, "-I", "-c", CRASH_CHILD, payload], capture_output=True,
                       text=True, timeout=300, env={"PATH": os.environ.get("PATH", "")},
                       check=False)
    assert p.returncode == 97, (p.returncode, p.stdout[-1500:], p.stderr[-1500:])
    (ln,) = [x for x in p.stdout.splitlines() if x.startswith("CP7BCHILD ")]
    child = json.loads(ln[len("CP7BCHILD "):])
    assert _by_id(inst)[child["credential_id"]]["valid_until"] is None
    s.wait_for(lambda: _names(inst, APP + "c/") == [], 60)
    s.wait_for(lambda: _kv_free(inst), 30)

    async def body() -> None:
        async with e4.running(inst, profile=VOICE, app_name=APP + "2") as (lc, _app):
            rows = _by_id(inst)
            new = rows[str(lc.voice.credential_id)]
            assert rows[child["credential_id"]]["valid_until"] == new["valid_from"]
            assert new["replaces_credential_id"] == child["credential_id"]
            assert await _session_kind(lc, child["token"], line) == "UNAUTHENTICATED"
            assert await _session_kind(lc, lc.voice.token, line) == "SESSION_OPEN"

    asyncio.run(body())


# ---------------------------------------------------------------------------- plaintext

def test_cp7b_cred_plaintext_absent_everywhere(pg: s.PgCluster, tmp_path: Path,
                                               caplog: pytest.LogCaptureFixture) -> None:
    """2.4 / 6: after a start, one served call and a stop, the plaintext token is absent from
    the state directory, every log record, the server log, every table of the target database
    (only its sha256 is stored), the served responses and the runtime repr."""
    caplog.set_level(logging.DEBUG)
    inst = _install(pg, tmp_path)
    b3.trace_on(inst)
    seen: dict[str, Any] = {}

    async def body() -> None:
        async with e4.running(inst, profile=VOICE, app_name=APP) as (lc, app):
            seen["token"] = lc.voice.token
            seen["id"] = str(lc.voice.credential_id)
            seen["repr"] = repr(lc.voice) + str(lc.voice) + repr(lc)
            r = await _served_call(app)
            seen["raw"] = r.raw
            page = await bb.asgi(app, "GET", "/synthetic/simulator/voice",
                                 headers=bb.get_headers())
            seen["page"] = page.raw

    asyncio.run(body())
    token = seen["token"]
    assert isinstance(token, str) and len(token) >= 64
    assert _by_id(inst)[seen["id"]]["token_sha256"] == _sha(token)
    for f in inst.st_dir.rglob("*"):
        if f.is_file():
            assert token.encode() not in f.read_bytes(), f.name
    # positive control: the capture really saw the voice path's records
    vb_records = [r for r in caplog.records if r.name.rsplit(".", 1)[-1].startswith("vb")]
    assert vb_records, sorted({r.name for r in caplog.records})
    assert token not in caplog.text and _sha(token) not in caplog.text
    assert token not in (inst.c.root / "log").read_text(errors="replace")
    assert token not in seen["repr"]
    assert token.encode() not in seen["raw"] and token.encode() not in seen["page"]
    with inst.c.connect() as a:
        tabs = a.execute("SELECT n.nspname, c.relname FROM pg_class c JOIN pg_namespace n"
                         " ON n.oid = c.relnamespace WHERE c.relkind IN ('r','p') AND"
                         " n.nspname NOT IN ('pg_catalog','information_schema')").fetchall()
        for sc, t in tabs:
            q = psycopg.sql.SQL("SELECT count(*) FROM {}.{} AS r WHERE strpos(to_jsonb(r)::text,"
                                " %s) > 0").format(psycopg.sql.Identifier(sc),
                                                    psycopg.sql.Identifier(t))
            assert a.execute(q, (token,)).fetchone() == (0,), f"{sc}.{t}"


# ---------------------------------------------------------------------------- commit uncertainty

def test_cp7b_cred_rotate_commit_uncertain(pg: s.PgCluster, tmp_path: Path) -> None:
    """POST-COMMIT CONTROL (TAIL_HOLD; R5: NOT a commit-in-flight observation - see
    test_cp7b_cred_rotate_commit_in_flight for cancellation during COMMIT).
    2.2 + 3.4: the seam is TAIL_HOLD (contract placement, lead decision 2026-12-12:
    awaited after the operation's SQL and its COMMIT, before its finally disposes the
    connection); the rotate's tail is held there past ADMIN_OP_S (cancellable) -> the start
    fails with VOICE_CREDENTIAL_UNCERTAIN through the STARTUP_FAILED drain (not terminal), K_V
    released after quiesce; the committed row is not valid after the next start, whose token
    is the only valid one."""
    inst = _install(pg, tmp_path)
    line = _line(inst)
    adm = s.mod("vb_admin")
    calls: list[tuple[Any, ...]] = []

    async def tail(name: str) -> None:
        if name == "rotate":
            await asyncio.sleep(adm.ADMIN_OP_S + 1)

    _tail_hold(tail)
    lc = _lc(inst, fatal_exit=lambda *a: calls.append(a))
    assert asyncio.run(_start_refused(lc)) == "VOICE_CREDENTIAL_UNCERTAIN"
    assert calls == [] and lc.state == "FAILED"
    failed_id, failed_token = str(lc.voice.credential_id), lc.voice.token
    assert failed_id in _by_id(inst)                       # the commit was durable
    s.wait_for(lambda: _names(inst, APP + "/v") == [], 30)
    assert _kv_free(inst)
    adm.TAIL_HOLD = None

    async def second() -> None:
        async with e4.running(inst, profile=VOICE, app_name=APP + "2") as (lc2, _app):
            rows = _by_id(inst)
            new = rows[str(lc2.voice.credential_id)]
            ended = rows[failed_id]["valid_until"]
            assert ended is not None and ended <= new["valid_from"]
            assert await _session_kind(lc2, failed_token, line) == "UNAUTHENTICATED"
            assert await _session_kind(lc2, lc2.voice.token, line) == "SESSION_OPEN"

    asyncio.run(second())


def test_cp7b_cred_rotate_deadline_before_sql_never_committed(pg: s.PgCluster,
                                                               tmp_path: Path) -> None:
    """2.2 + 3.1: the rotate body misses ADMIN_OP_S before its SQL -> the start fails
    (STARTUP_FAILED drain, not terminal); the recorded id was never committed, so the drain's
    revoke is a no-op: no credential row exists; a later start succeeds."""
    inst = _install(pg, tmp_path)
    adm = s.mod("vb_admin")
    calls: list[tuple[Any, ...]] = []

    async def slow(name: str) -> None:
        if name == "rotate":
            await asyncio.sleep(adm.ADMIN_OP_S + 1)

    _body_hold(slow)
    lc = _lc(inst, fatal_exit=lambda *a: calls.append(a))
    code = asyncio.run(_start_refused(lc))
    assert code == "VOICE_CREDENTIAL_UNCERTAIN", code
    assert calls == [] and _creds(inst) == []
    assert lc.voice.credential_id is not None
    adm.BODY_HOLD = None
    s.wait_for(lambda: _names(inst, APP + "/v") == [], 30)

    async def second() -> None:
        async with e4.running(inst, profile=VOICE, app_name=APP + "2") as (lc2, _app):
            assert [r["credential_id"] for r in _creds(inst)] == [str(lc2.voice.credential_id)]

    asyncio.run(second())


# ------------------------------------------------------- R5 commit-in-flight (driver seam)

# The contract's admin_op_connect server options (budget = ADMIN_OP_S = 2 s): the seam
# controls run their `/adm` connection with exactly these, so the controls establish the seam
# under the PRODUCTION connection contract (Codex REVISE 69521b8 F1). Literal here because the
# CP7b module (vb_admin.ADMIN_OP_S) is absent at RED; the rows themselves use production.
PROD_BUDGET_MS = 2000
PROD_OPTIONS = {"statement_timeout": "2s", "lock_timeout": "2s",
                "idle_in_transaction_session_timeout": "2s",
                "client_connection_check_interval": "200ms",
                "default_transaction_read_only": "off"}
TERMINAL_HOLD_S = 4.0        # a terminal-duration hold: well past the 2 s idle limit
SERVER_ROLLBACK_WAIT_S = 15.0
_CLASS_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# (variant, outcome). after_ack is THE deciding late-durable path (the real COMMIT completed
# at the server; only its result delivery is held), released and terminal. before_send is a
# PRE-SEND hold: the transaction is IDLE IN TRANSACTION (NOT a server-active COMMIT), so with
# idle_in_transaction_session_timeout = ADMIN_OP_S the server terminates the session and rolls
# the transaction back; the row holds until that termination is observed, then releases ->
# "server_rolled_back". A before_send terminal variant is not meaningful once the server has
# rolled back (nothing can become durable later), so it is replaced by that explicit outcome.
COMMIT_CASES = [("after_ack", "released"), ("after_ack", "terminal"),
                ("before_send", "server_rolled_back")]


class _CommitInFlight:
    """TEST-SIDE commit-in-flight driver seam (contract "RED round 2 decisions"; a labelled
    fixture, no production hook): wraps the installed `psycopg.AsyncConnection.commit` for
    the NEXT commit on a connection whose application_name ends with `/adm`.
    - before_send: PRE-SEND hold. The real COMMIT is not yet sent, so the server sees the
      session IDLE IN TRANSACTION (not an active COMMIT); after release the real COMMIT is
      sent. If the server already terminated the session (idle_in_transaction_session_timeout)
      the real COMMIT fails: its driver error is re-raised (`commit_error` = class name) and
      nothing is durable.
    - after_ack: the real COMMIT completes at the server first; delivery of its result is
      held (the session is idle, NOT in a transaction, so no idle timeout applies).
    Both absorb the caller's cancellation while held (as the driver's own cancel path does),
    finish when the test releases, then re-raise the cancellation (or the real COMMIT's
    error). TAIL_HOLD is NOT this: it is the post-COMMIT disposal seam."""

    def __init__(self, variant: str) -> None:
        assert variant in ("before_send", "after_ack")
        self.variant = variant
        self.armed = True
        self.held = asyncio.Event()
        self.release = asyncio.Event()
        self.absorbed = 0
        self.real_commit_done = False
        self.commit_error: str | None = None
        self.app = ""
        self.pid: int | None = None

    async def _absorbing(self, aw: Awaitable[Any]) -> None:
        t = asyncio.ensure_future(aw)
        while not t.done():
            try:
                await asyncio.shield(t)
            except asyncio.CancelledError:
                if t.done() and t.cancelled():
                    raise
                self.absorbed += 1
        t.result()

    async def commit(self, conn: Any, orig: Callable[[Any], Awaitable[None]]) -> None:
        n0 = self.absorbed
        if self.variant == "after_ack":
            await self._absorbing(orig(conn))
            self.real_commit_done = True
        self.held.set()
        await self._absorbing(self.release.wait())
        if self.variant == "before_send":
            try:
                await self._absorbing(orig(conn))
            except psycopg.Error as e:
                self.commit_error = type(e).__name__
                raise
            self.real_commit_done = True
        if self.absorbed > n0:
            raise asyncio.CancelledError()


def _arm_commit_in_flight(monkeypatch: pytest.MonkeyPatch, variant: str) -> _CommitInFlight:
    gate = _CommitInFlight(variant)
    orig = psycopg.AsyncConnection.commit

    async def commit(self: Any) -> None:
        app = self.info.parameter_status("application_name") or ""
        if gate.armed and app.endswith("/adm"):
            gate.armed = False
            gate.app = app
            gate.pid = self.info.backend_pid
            await gate.commit(self, orig)
            return
        await orig(self)

    monkeypatch.setattr(psycopg.AsyncConnection, "commit", commit)
    return gate


def _prefix_of(lc: Any) -> str:
    return f"{lc.application_name}/v{lc.voice.lifespan}"


def _pid_alive(connect: Callable[[], Any], pid: int | None) -> bool:
    with connect() as a:
        return bool(a.execute("SELECT count(*) FROM pg_stat_activity WHERE pid = %s",
                              (pid,)).fetchone()[0])


async def _until_server_terminated(connect: Callable[[], Any], gate: _CommitInFlight,
                                   timeout: float = SERVER_ROLLBACK_WAIT_S) -> bool:
    """Bounded poll: True once the held `/adm` backend (by pid, so a later `/adm` connection of
    the same name cannot mask it) has disappeared from pg_stat_activity."""
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while await asyncio.to_thread(_pid_alive, connect, gate.pid):
        if loop.time() >= end:
            return False
        await asyncio.sleep(0.05)
    return True


async def _release_after_server_rollback(inst: b3.Install, gate: _CommitInFlight, lc: Any,
                                         seen: dict[str, Any]) -> None:
    """before_send rows: hold the pre-send commit until the SERVER has terminated the idle in
    transaction `/adm` session (bounded), record the exclusion observations made while the
    operation is still owned, then release (the real COMMIT then fails)."""
    await asyncio.wait_for(gate.held.wait(), 120)
    seen["r_server_terminated"] = await _until_server_terminated(
        lambda: inst.c.connect("postgres"), gate)
    seen["r_absorbed"] = gate.absorbed
    seen["r_pending"] = len(lc.voice.ops.pending)
    seen["r_kv_free"] = await asyncio.to_thread(_kv_free, inst)
    gate.release.set()


def _class_names_only(errors: Any) -> bool:
    errs = list(errors)
    return bool(errs) and all(isinstance(e, str) and _CLASS_NAME.fullmatch(e) for e in errs)


@pytest.mark.parametrize("hold", ["short", "terminal"])
@pytest.mark.parametrize("variant", ["before_send", "after_ack"])
def test_cp7b_cred_commit_in_flight_seam_control(pg: s.PgCluster, monkeypatch: pytest.MonkeyPatch,
                                                 variant: str, hold: str) -> None:
    """CONTROL (passes at RED; no CP7b code): the driver seam on a plain `/adm`-named
    connection opened with the PRODUCTION server options (PROD_OPTIONS, checked by SHOW).
    While held, a second session sees the row only in after_ack; the caller's cancel is
    absorbed (the task is NOT done); a non-`/adm` commit is not intercepted.
    short (released well inside the 2 s idle limit): durable in both variants, the
    cancellation re-raised after finishing.
    terminal (held TERMINAL_HOLD_S = 4 s): before_send -> the server terminates the idle in
    transaction session (the backend disappears; bounded poll), the real COMMIT then fails
    (driver error, not a cancellation) and NOTHING is durable; after_ack -> the session stays
    (idle, not in a transaction), the row is durable and the result is delivered after the
    release (cancellation re-raised)."""
    with pg.connect() as a:
        a.execute("CREATE TABLE cp7b_seam (v int)")

    def visible() -> int:
        with pg.connect() as a:
            return int(a.execute("SELECT count(*) FROM cp7b_seam").fetchone()[0])  # type: ignore[index]

    opts = " ".join(f"-c {k}={v}" for k, v in PROD_OPTIONS.items())
    expect_show = dict(PROD_OPTIONS)

    async def body() -> None:
        gate = _arm_commit_in_flight(monkeypatch, variant)
        async with await psycopg.AsyncConnection.connect(
                pg.dsn(), application_name="cp7b-seam/other") as o:
            await o.execute("INSERT INTO cp7b_seam VALUES (0)")
            await o.commit()                                    # not intercepted
        assert gate.armed and await asyncio.to_thread(visible) == 1
        conn = await psycopg.AsyncConnection.connect(
            pg.dsn(), application_name="cp7b-seam/adm", options=opts, autocommit=True)
        try:
            for k, want in expect_show.items():                # production options in force
                row = await (await conn.execute(f"SHOW {k}")).fetchone()
                assert row is not None and str(row[0]) == want, (k, row)
            await conn.set_autocommit(False)
            await conn.execute("INSERT INTO cp7b_seam VALUES (1)")
            task = asyncio.get_running_loop().create_task(conn.commit())
            await asyncio.wait_for(gate.held.wait(), 10)
            t_held = time.monotonic()
            assert not gate.armed and gate.app == "cp7b-seam/adm"
            assert gate.pid == conn.info.backend_pid
            assert await asyncio.to_thread(visible) == (2 if variant == "after_ack" else 1)
            task.cancel()
            done, _ = await asyncio.wait({task}, timeout=0.5)
            assert not done and gate.absorbed == 1              # cancel absorbed while held
            if hold == "terminal":
                if variant == "before_send":
                    assert await _until_server_terminated(pg.connect, gate), \
                        "the server did not terminate the idle in transaction session"
                await asyncio.sleep(max(0.0, TERMINAL_HOLD_S - (time.monotonic() - t_held)))
                assert time.monotonic() - t_held >= TERMINAL_HOLD_S
                alive = await asyncio.to_thread(_pid_alive, pg.connect, gate.pid)
                assert alive is (variant == "after_ack"), (variant, alive)
            else:
                assert time.monotonic() - t_held < PROD_BUDGET_MS / 1000 - 0.5
            gate.release.set()
            done, _ = await asyncio.wait({task}, timeout=10)
            assert task in done
            if variant == "before_send" and hold == "terminal":
                assert not task.cancelled()
                exc = task.exception()
                assert isinstance(exc, psycopg.Error), repr(exc)  # the real COMMIT failed
                assert gate.commit_error == type(exc).__name__
                assert not gate.real_commit_done
                assert await asyncio.to_thread(visible) == 1    # rolled back: nothing durable
                print(f"SEAM-CONTROL {variant}/{hold}: server terminated the idle in "
                      f"transaction session; COMMIT failed {gate.commit_error}; not durable")
            else:
                assert task.cancelled()                         # re-raised after finishing
                assert gate.real_commit_done and gate.commit_error is None
                assert await asyncio.to_thread(visible) == 2    # durable
                print(f"SEAM-CONTROL {variant}/{hold}: durable; result delivered after "
                      f"release; cancellation re-raised")
        finally:
            gate.release.set()
            await conn.close()

    asyncio.run(body())


@pytest.mark.parametrize("variant,outcome", COMMIT_CASES)
def test_cp7b_cred_rotate_commit_in_flight(pg: s.PgCluster, tmp_path: Path,
                                           monkeypatch: pytest.MonkeyPatch, variant: str,
                                           outcome: str) -> None:
    """R5 (2.2, 3.4 commit uncertainty WHILE COMMIT is pending; distinct from the post-COMMIT
    TAIL_HOLD control): the rotate's `/adm` commit is held by the driver seam (`variant`)
    past ADMIN_OP_S; the caller's deadline cancel is absorbed inside commit -> the start
    fails VOICE_CREDENTIAL_UNCERTAIN through the STARTUP_FAILED drain.
    after_ack (THE deciding late-durable path; the real COMMIT completed at the server, its
    result delivery held): at quiesce the operation is still pending, K_V excluded
    (second-session try-lock false) and the row already visible.
      released: released at quiesce -> durable row; quiesce completes (not terminal); K_V
      held at the lease step's start and free after the stop.
      terminal: never released -> terminal POOL_NOT_QUIESCENT (recording fatal seam), op
      pending, K_V AND K_S retained; then (F2) explicit, checked teardown of both lease
      resources before any name check or the next start.
    before_send / server_rolled_back (PRE-SEND hold; the transaction is idle in transaction,
    NOT a server-active COMMIT): the hold lasts until the server has terminated the `/adm`
    session (idle_in_transaction_session_timeout = ADMIN_OP_S; bounded poll), NOT a release
    at quiesce (the abort/revoke step in between may take up to ADMIN_OP_S). Until then the
    op is owned and K_V excluded; after release the real COMMIT fails; the op ends (pending
    clears; errors are class names only); no row from that attempt; drained.
    Then: the next start; after_ack retires the late row; before_send has no row from the
    attempt; the attempt's token is refused either way.
    Mutant "cancellation inside commit treated as not-committed / connection closed early"
    -> op not pending or K_V free at quiesce / at release, or the late row left valid;
    mutant "server-side options dropped" -> the before_send session is never terminated."""
    from test_vb1_cp7b_lifecycle_postgres import TEARDOWN_OK, _ks_retained, _terminal_teardown

    inst = _install(pg, tmp_path)
    line = _line(inst)
    calls: list[tuple[Any, ...]] = []
    seen: dict[str, Any] = {}
    lc_ref: list[Any] = []
    td: dict[str, Any] = {}
    gate = _arm_commit_in_flight(monkeypatch, variant)

    def fault(p: str, _info: Any) -> None:
        if not lc_ref or lc_ref[0].voice is None:
            return
        lc = lc_ref[0]
        if p == "b3.stop.quiesce":
            seen["q_held"] = gate.held.is_set() and not gate.release.is_set()
            seen["q_absorbed"] = gate.absorbed
            seen["q_pending"] = len(lc.voice.ops.pending)
            seen["q_kv_free"] = _kv_free(inst)
            seen["q_row"] = str(lc.voice.credential_id) in _by_id(inst)
            if outcome == "released":
                gate.release.set()
        elif p == "b3.stop.lease":
            seen["l_kv_free"] = _kv_free(inst)
            seen["l_row"] = str(lc.voice.credential_id) in _by_id(inst)

    async def body() -> tuple[str, str, str]:
        s.mod("hooks").FAULT = fault
        lc = _lc(inst, fatal_exit=lambda *a: calls.append(a))
        lc_ref.append(lc)
        releaser: asyncio.Task[None] | None = None
        if variant == "before_send":
            releaser = asyncio.get_running_loop().create_task(
                _release_after_server_rollback(inst, gate, lc, seen))
        try:
            code = await asyncio.wait_for(_start_refused(lc), 120)
            assert code == "VOICE_CREDENTIAL_UNCERTAIN", code
            assert lc.state == "FAILED"
            fid = str(lc.voice.credential_id)
            assert seen["q_row"] is (variant == "after_ack"), seen
            if variant == "after_ack":
                assert seen["q_held"] is True and seen["q_absorbed"] >= 1, seen
                assert seen["q_pending"] >= 1 and seen["q_kv_free"] is False, seen
            if outcome == "terminal":
                assert len(calls) == 1 and "POOL_NOT_QUIESCENT" in calls[0], calls
                assert len(lc.voice.ops.pending) >= 1
                assert lc.voice.kv is not None and lc.voice.kv.closed is False
                assert await asyncio.to_thread(_kv_free, inst) is False   # K_V retained
                assert await _ks_retained(inst, lc) is True              # K_S retained
                assert fid in _by_id(inst)                  # committed at the server
            elif outcome == "released":
                assert calls == [], calls
                assert gate.real_commit_done and lc.voice.ops.pending == set()
                assert seen["l_kv_free"] is False and seen["l_row"] is True, seen
                assert fid in _by_id(inst)                  # late durable result
            else:                                           # server_rolled_back
                assert releaser is not None
                await asyncio.wait_for(releaser, 30)
                assert seen["r_server_terminated"] is True, seen
                assert seen["r_absorbed"] >= 1, seen        # deadline cancel absorbed
                assert seen["r_pending"] >= 1 and seen["r_kv_free"] is False, seen
                assert calls == [], calls
                assert await lc.voice.ops.join(5) is True and lc.voice.ops.pending == set()
                assert gate.commit_error is not None and not gate.real_commit_done, gate
                assert _class_names_only(lc.voice.ops.errors), lc.voice.ops.errors
                assert seen["l_kv_free"] is False and seen["l_row"] is False, seen
                assert fid not in _by_id(inst)              # NOT durable
            return fid, str(lc.voice.token), _prefix_of(lc)
        finally:
            if releaser is not None and not releaser.done():
                releaser.cancel()
                await asyncio.wait({releaser}, timeout=5)
            gate.release.set()
            if outcome == "terminal":
                td.update(await _terminal_teardown(inst, lc))
            elif lc.voice is not None:
                await lc.voice.ops.join(5)

    fid, ftok, prefix = asyncio.run(body())
    if outcome == "terminal":
        assert td == TEARDOWN_OK, td
    durable = variant == "after_ack"
    assert (fid in _by_id(inst)) is durable
    s.wait_for(lambda: _names(inst, prefix) == [], 30)
    assert _kv_free(inst) and b3.ks_free(inst)
    s.mod("hooks").FAULT = None

    async def second() -> None:
        async with e4.running(inst, profile=VOICE, app_name=APP + "2") as (lc2, _app):
            rows = _by_id(inst)
            new = rows[str(lc2.voice.credential_id)]
            if durable:
                ended = rows[fid]["valid_until"]
                assert ended is not None and ended <= new["valid_from"]
            else:
                assert fid not in rows                      # no row from that attempt
                valid = [r for r in _creds(inst) if r["valid_until"] is None]
                assert [r["credential_id"] for r in valid] == [str(lc2.voice.credential_id)]
            assert await _session_kind(lc2, ftok, line) == "UNAUTHENTICATED"
            assert await _session_kind(lc2, lc2.voice.token, line) == "SESSION_OPEN"

    asyncio.run(second())


@pytest.mark.parametrize("variant,outcome", COMMIT_CASES)
def test_cp7b_cred_revoke_commit_in_flight(pg: s.PgCluster, tmp_path: Path,
                                           monkeypatch: pytest.MonkeyPatch, variant: str,
                                           outcome: str) -> None:
    """R5 (2.4, 3.4; distinct from the post-COMMIT TAIL_HOLD control): the revoke's `/adm`
    commit is held by the driver seam past ADMIN_OP_S; the caller's deadline cancel is
    absorbed inside commit -> VOICE_REVOKE_UNCERTAIN recorded and the drain continues.
    after_ack (THE deciding late-durable path): at quiesce the operation is still pending,
    K_V excluded and the end already visible.
      released: released at quiesce -> durable end, drained, K_V held at the lease step's
      start, free after.
      terminal: never released -> terminal POOL_NOT_QUIESCENT (recording fatal seam), op
      pending, K_V AND K_S retained; then (F2) explicit, checked teardown of both lease
      resources before any name check or the next start.
    before_send / server_rolled_back (PRE-SEND hold, idle in transaction, NOT a server-active
    COMMIT): held until the server has terminated the `/adm` session (bounded poll), then
    released; until then the op is owned and K_V excluded; the real COMMIT fails; the op ends
    (pending clears; errors are class names only); the revocation is NOT applied; drained;
    the row is retired at the next start.
    Either way the next start's token is the only valid one and the old token is refused.
    Mutant "cancellation inside commit treated as not-committed / closed early" -> caught by
    the pending / K_V assertions at quiesce / at release."""
    from test_vb1_cp7b_lifecycle_postgres import TEARDOWN_OK, _ks_retained, _terminal_teardown

    inst = _install(pg, tmp_path)
    line = _line(inst)
    calls: list[tuple[Any, ...]] = []
    seen: dict[str, Any] = {}
    gates: list[_CommitInFlight] = []
    td: dict[str, Any] = {}

    def ended(cid: str) -> bool:
        return _by_id(inst)[cid]["valid_until"] is not None

    async def body() -> tuple[str, str, str]:
        lc = _lc(inst, fatal_exit=lambda *a: calls.append(a))
        await lc.start()
        cid, tok = str(lc.voice.credential_id), str(lc.voice.token)

        def fault(p: str, _info: Any) -> None:
            if p == "b3.stop.quiesce":
                seen["q_events"] = _revoke_events(lc)
                seen["q_held"] = gates[0].held.is_set() and not gates[0].release.is_set()
                seen["q_absorbed"] = gates[0].absorbed
                seen["q_pending"] = len(lc.voice.ops.pending)
                seen["q_kv_free"] = _kv_free(inst)
                seen["q_ended"] = ended(cid)
                if outcome == "released":
                    gates[0].release.set()
            elif p == "b3.stop.lease":
                seen["l_kv_free"] = _kv_free(inst)
                seen["l_ended"] = ended(cid)

        gates.append(_arm_commit_in_flight(monkeypatch, variant))
        s.mod("hooks").FAULT = fault
        releaser: asyncio.Task[None] | None = None
        if variant == "before_send":
            releaser = asyncio.get_running_loop().create_task(
                _release_after_server_rollback(inst, gates[0], lc, seen))
        try:
            res = await _stop(lc)
            assert seen["q_events"] == ["VOICE_REVOKE_UNCERTAIN"], seen
            assert seen["q_ended"] is (variant == "after_ack"), seen
            if variant == "after_ack":
                assert seen["q_held"] is True and seen["q_absorbed"] >= 1, seen
                assert seen["q_pending"] >= 1 and seen["q_kv_free"] is False, seen
            if outcome == "terminal":
                assert res.disposition == "terminal" and res.code == "POOL_NOT_QUIESCENT", res
                assert len(calls) == 1 and "POOL_NOT_QUIESCENT" in calls[0], calls
                assert len(lc.voice.ops.pending) >= 1
                assert lc.voice.kv is not None and lc.voice.kv.closed is False
                assert await asyncio.to_thread(_kv_free, inst) is False   # K_V retained
                assert await _ks_retained(inst, lc) is True              # K_S retained
                assert ended(cid)                           # committed at the server
            elif outcome == "released":
                assert calls == [] and res.disposition == "drained", (calls, res)
                assert _revoke_events(lc) == ["VOICE_REVOKE_UNCERTAIN"]
                assert gates[0].real_commit_done and lc.voice.ops.pending == set()
                assert seen["l_kv_free"] is False and seen["l_ended"] is True, seen
            else:                                           # server_rolled_back
                assert releaser is not None
                await asyncio.wait_for(releaser, 30)
                assert seen["r_server_terminated"] is True, seen
                assert seen["r_absorbed"] >= 1, seen
                assert seen["r_pending"] >= 1 and seen["r_kv_free"] is False, seen
                assert calls == [] and res.disposition == "drained", (calls, res)
                assert _revoke_events(lc) == ["VOICE_REVOKE_UNCERTAIN"]   # still reported
                assert lc.voice.ops.pending == set()
                assert gates[0].commit_error is not None and not gates[0].real_commit_done
                assert _class_names_only(lc.voice.ops.errors), lc.voice.ops.errors
                assert seen["l_kv_free"] is False and seen["l_ended"] is False, seen
                assert not ended(cid)                       # revocation NOT applied
            return cid, tok, _prefix_of(lc)
        finally:
            if releaser is not None and not releaser.done():
                releaser.cancel()
                await asyncio.wait({releaser}, timeout=5)
            for g in gates:
                g.release.set()
            if outcome == "terminal":
                td.update(await _terminal_teardown(inst, lc))
            else:
                await lc.voice.ops.join(5)

    cid, tok, prefix = asyncio.run(body())
    if outcome == "terminal":
        assert td == TEARDOWN_OK, td
    durable = variant == "after_ack"
    assert ended(cid) is durable
    s.wait_for(lambda: _names(inst, prefix) == [], 30)
    assert _kv_free(inst) and b3.ks_free(inst)
    s.mod("hooks").FAULT = None

    async def second() -> None:
        async with e4.running(inst, profile=VOICE, app_name=APP + "2") as (lc2, _app):
            rows = _by_id(inst)
            new = rows[str(lc2.voice.credential_id)]
            if not durable:                                 # retired at the next start
                assert rows[cid]["valid_until"] is not None
                assert rows[cid]["valid_until"] <= new["valid_from"]
            assert await _session_kind(lc2, tok, line) == "UNAUTHENTICATED"
            assert await _session_kind(lc2, lc2.voice.token, line) == "SESSION_OPEN"
            valid = [r for r in _creds(inst) if r["valid_until"] is None]
            assert [r["credential_id"] for r in valid] == [str(lc2.voice.credential_id)]

    asyncio.run(second())
