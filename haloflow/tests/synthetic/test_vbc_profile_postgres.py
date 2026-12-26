"""vbc G-WIRE/G-OPS CP-H: the `voice-vbc` install profile, its seal, the P1-P11 integration
points and `vbc_ops health` on PostgreSQL 17 (one disposable cluster per row, the real installer,
lifecycle and seal). SYNTHETIC ONLY. RED BY DESIGN (tests only).

Governing: plan claude_vbc-gwire-gops-plan-v1r3-2026-12-24.md sections 3.1-3.3, 6 and 7 (H6, H8,
H9), Codex ALIGN 2dab45a3 item 3: the health subcommand and its exit-code rows are allocated to
CP-H and frozen before the behaviour exists; every socket subcommand and ControlHost behaviour is
CP-O. Production modules are imported inside each row, so an absent module or name fails that row
and never the collection.

Row -> plan item:
- h6_install_voice_vbc_target_254_and_starts ..... H6 control; P1, P6, P7, P8 (binding + line)
- h6_cli_init_profile_voice_vbc .................. H6; P10
- h6_profile_request_refused[*] .................. H6 (PROFILE_MISMATCH both ways; a 238
                                                   database claiming voice-vbc refused)
- h6_seal_tamper_refused[*] ...................... H6 (t254 dropped / altered / rebound grant /
                                                   rebound config; trigger dropped / disabled /
                                                   rebound; trigger function altered), after the
                                                   first start (reduced seal) and two before it
- h6_voice_vbc_profile_pin_equals_measurement .... H6 / P6 (generated module equals a fresh
                                                   measurement)
- h8_budget_refused_before_io .................... H8 / P2 (H-F3: in-process I/O recorder over
                                                   lc.start(), zero events; positive control on
                                                   the same recorder)
- h8_concurrent_first_marker_starts .............. H8 / P3, P4, P5
- h8_vbc_rows_mutable_after_first_start .......... H8 / P9 (row contents of all four tables)
- h8_vbc_definition_change_refused[*] ............ H8 / P9 (definitions stay sealed)
- h8_serve_refused_on_voice_vbc .................. H8 / P11
- h9_health_clean_exit_0 ......................... H9 control; O5-lite exit 0
- h9_health_count_exit_3[*] ...................... O5-lite exit 3 for each count
- h9_health_scope_other_org_exit_0 ............... O5-lite scope
- h9_activation_tamper_state_diverged_exit_2[*] .. H9
- h9_health_config_refused_before_io[*] .......... O5-lite (H-F3: one variable removed from a
                                                   reachable valid fixture; recorder zero; full
                                                   environment positive control, same path)

Integration dependency (ALIGN item 3, declared): these rows run `vbc_ops health` against a
STOPPED install only. Health with the server running and with the server SIGSTOPped needs the
CP-R vbc_serve composition and stays in O5 at CP-O. CP-H does not claim it.

Expected red outcome against the CP-H skeleton (profiles.VOICE_VBC and has_voice exist, but
voice-vbc is not in PROFILES; no installed_profile_voice_vbc; vbc_ops.main raises
NotImplementedError): every row except the pin row refuses at its first step, `init(...,
profile="voice-vbc")` -> PROFILE_INVALID (SEMANTIC: the profile does not exist yet). The CLI row
fails at argparse (exit 2, invalid choice). The pin row fails because the measurement script has
no voice-vbc target (exit != 0).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import subprocess
import sys
import threading
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Final

import b2_support as s
import b3a_support as b3
import el4_support as e4
import pytest

pytestmark = pytest.mark.postgres

VOICE_VBC: Final = "voice-vbc"
TARGET: Final = 254
CLINIC: Final = "syn-voice-clinic"        # vb_fixtures.CLINIC_ID, written independently
ORG: Final = "00000000-0000-4000-8000-00000000a001"
ORG_OTHER: Final = "00000000-0000-4000-8000-00000000a0ff"
ASSISTANT: Final = "00000000-0000-4000-8000-0000000a5501"
APP: Final = "vbc-cph"
HEALTH_KEYS: Final = {"ending_aged", "ending_since_unknown", "recovery_pending_aged",
                      "threshold_s", "as_of"}
COUNTS: Final = ("ending_aged", "ending_since_unknown", "recovery_pending_aged")
TRIGGER: Final = "m05_vbc_calls_ending_since"
VBC_TABLES: Final = ("m05_vbc_calls", "m05_vbc_tool_calls", "m05_vbc_offer_choices",
                     "m05_vbc_reconciliations")


@pytest.fixture(autouse=True)
def _haloflow_loggers_enabled() -> Iterator[None]:
    """The B3b 5a57ced fixture (as the neighbouring install rows)."""
    import logging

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


@pytest.fixture
def pg(tmp_path: Path) -> Iterator[s.PgCluster]:
    import shutil

    with s.cluster(tmp_path) as c:
        yield c
    s.reap()
    shutil.rmtree(tmp_path / "pg", ignore_errors=True)


@pytest.fixture(autouse=True)
def _hooks_reset() -> Iterator[None]:
    yield
    with contextlib.suppress(ModuleNotFoundError):
        s.mod("hooks").FAULT = None
    with contextlib.suppress(ModuleNotFoundError):
        s.mod("vb_admin").BODY_HOLD = None


RUN_BOUND_S: Final = 300.0     # a row's coroutine; the slowest row needs well under 60 s
RUN_CLEANUP_S: Final = 60.0    # asyncio.run's task cancellation after the coroutine returned


def run(coro: Any) -> Any:
    """asyncio.run(coro), bounded, in a daemon thread (declared amendment after 6cba8ec). The
    lifecycle drain is shielded by design (a cancellation stops the waiting, never the drain), so
    a defect that leaves a drain unable to finish made asyncio.run's task cancellation wait
    forever and hid the row's own failure. The row now fails at its own step: the coroutine's
    exception is re-raised as soon as it is known, and a coroutine or cleanup that does not end
    within its bound is a failure, never a hang."""
    box: dict[str, Any] = {}
    finished = threading.Event()

    async def watched() -> Any:
        try:
            return await coro
        except BaseException as e:
            box["error"] = e
            raise
        finally:
            finished.set()

    def target() -> None:
        try:
            box["value"] = asyncio.run(watched())
        except BaseException as e:  # noqa: BLE001 - recorded, re-raised on the test thread
            box.setdefault("error", e)
        finally:
            finished.set()

    t = threading.Thread(target=target, name="vbc-row-loop", daemon=True)
    t.start()
    if not finished.wait(RUN_BOUND_S):
        raise AssertionError(f"row coroutine did not finish within {RUN_BOUND_S:.0f} s")
    t.join(RUN_CLEANUP_S)
    if "error" in box:
        raise box["error"]
    if t.is_alive():
        raise AssertionError("asyncio.run cleanup (task cancellation) did not finish within"
                             f" {RUN_CLEANUP_S:.0f} s after the coroutine returned")
    return box["value"]


def refused_detail(fn: Callable[[], Any]) -> tuple[str, tuple[str, ...]]:
    errors = s.mod("errors")
    try:
        fn()
    except errors.SyntheticRefused as e:
        return e.code, tuple(e.detail)
    raise AssertionError("not refused")


def vbc_install(pg: s.PgCluster, tmp_path: Path) -> b3.Install:
    return e4.install(pg, tmp_path, VOICE_VBC)


async def start_stop(inst: b3.Install, app_name: str = APP) -> Any:
    """One voice-vbc generation: start, the voice runtime is registered, stop, drained."""
    lc = e4.lifecycle(inst, profile=VOICE_VBC, app_name=app_name)
    await lc.start()
    try:
        assert lc.voice is not None, "voice runtime not registered on a voice-vbc start"
    finally:
        if lc.state == "RUNNING":
            lc.request_stop("TEST")
    return await lc.wait_stopped()


def k_v_free(inst: b3.Install) -> bool:
    """A second session's pg_try_advisory_lock(K_V_CLASS, target db oid) (released at once)."""
    k = s.mod("vb_runtime").K_V_CLASS
    with inst.c.connect("postgres") as a:
        (oid,), = a.execute("SELECT oid::int FROM pg_database WHERE datname = %s",
                            (s.TARGET_DB,)).fetchall()
        got = bool(a.execute("SELECT pg_try_advisory_lock(%s, %s)", (k, oid)).fetchone()[0])  # type: ignore[index]
        if got:
            a.execute("SELECT pg_advisory_unlock(%s, %s)", (k, oid))
        return got


def named_backends(inst: b3.Install, prefix: str) -> list[str]:
    with inst.c.connect("postgres") as a:
        return [str(r[0]) for r in a.execute(
            "SELECT application_name FROM pg_stat_activity WHERE application_name LIKE %s",
            (prefix + "%",)).fetchall()]


def vb_line(inst: b3.Install) -> str:
    (line,), = e4.q(inst, "SELECT line_id FROM {s}.m05_vb_lines WHERE clinic_id = %s", (CLINIC,))
    return str(line)


def admin_session(inst: b3.Install, stmts: list[tuple[str, tuple[Any, ...]]], *,
                  replica: bool = False) -> None:
    """FIXTURE: statements as the cluster superuser in ONE session. `replica` sets
    session_replication_role = replica for that session only (user triggers and FK checks are
    skipped), used to write rows whose shape no gateway produces (a NULL `ending_since` on an
    ENDING row; reconciliation rows without their VB1 parents)."""
    with inst.c.connect(s.TARGET_DB) as a:
        if replica:
            a.execute("SET session_replication_role = replica")
        for text, params in stmts:
            a.execute(text.replace("{s}", f'"{inst.schema}"'), params)


_CALL: Final = ("INSERT INTO {s}.m05_vbc_calls (provider, org_id, call_id, assistant_id, line_id,"
                " clinic_id, state, end_kind, created_at, last_event_at, updated_at) VALUES"
                " ('vapi', %s, %s, %s, %s, %s, %s, %s,"
                " clock_timestamp() - make_interval(secs => %s),"
                " clock_timestamp() - make_interval(secs => %s),"
                " clock_timestamp() - make_interval(secs => %s))")
_TOOL: Final = ("INSERT INTO {s}.m05_vbc_tool_calls (provider, org_id, call_id, tool_call_id,"
                " clinic_id, digest, tool_name, state, claim_token, created_at, updated_at) VALUES"
                " ('vapi', %s, %s, 'tc-1', %s, %s, 'lookup', 'RECOVERY_PENDING',"
                " gen_random_uuid(), clock_timestamp() - make_interval(secs => %s),"
                " clock_timestamp() - make_interval(secs => %s))")


def call(inst: b3.Install, state: str, age_s: float, *, org: str = ORG,
         replica: bool = False) -> str:
    """One synthetic call row aged `age_s` seconds (created, last event and updated)."""
    cid = str(uuid.uuid4())
    end_kind = None if state == "BOUND" else "disconnect"
    admin_session(inst, [(_CALL, (org, cid, ASSISTANT, vb_line(inst), CLINIC, state, end_kind,
                                  age_s, age_s, age_s))], replica=replica)
    return cid


def pending_tool(inst: b3.Install, age_s: float, *, org: str = ORG) -> str:
    """One RECOVERY_PENDING ledger row aged `age_s` under its own fresh BOUND parent."""
    cid = call(inst, "BOUND", 0, org=org)
    admin_session(inst, [(_TOOL, (org, cid, CLINIC, "0" * 64, age_s, age_s))])
    return cid


def health_cli(inst: b3.Install, tmp_path: Path, **extra: str) -> tuple[int, list[str]]:
    """`python -m haloflow.m05.vbc_ops health` in a fresh process with the install's variables and
    VBC_VAPI_ORG_ID (the isolated B2 CLI environment)."""
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(s.SRC), **inst.env,
           "VBC_VAPI_ORG_ID": ORG, **extra}
    done = subprocess.run([sys.executable, "-m", "haloflow.m05.vbc_ops", "health"],
                          cwd=tmp_path, env=env, capture_output=True, text=True, timeout=180,
                          check=False)
    return done.returncode, done.stdout.splitlines()


def health_value(code: int, lines: list[str]) -> dict[str, Any]:
    assert len(lines) == 1, (code, lines)
    value = json.loads(lines[0])
    assert isinstance(value, dict), value
    return value


# =========================================================================== H6 install

def test_vbc_h6_install_voice_vbc_target_254_and_starts(pg: s.PgCluster, tmp_path: Path) -> None:
    """H6 control (P1, P6-P8). `init` with voice-vbc reaches 254, records the profile, applies
    every registry(voice-vbc) migration including t253/t254, seeds the voice binding and line and
    no credential; status attests and seals; the first start registers the voice runtime and
    drains, with K_V free and no named backend afterwards."""
    profiles = s.mod("profiles")
    inst = vbc_install(pg, tmp_path)
    assert e4.installed_target(inst) == TARGET
    assert inst.state.get(e4.STATE_FIELD) == VOICE_VBC
    st = s.mod("provision").status(inst.env)
    assert (st["install_profile"], st["target_version"]) == (VOICE_VBC, TARGET), st
    assert st["attested"] is True and st["sealed"] is True, st
    applied = {str(r[0]) for r in inst.admin("SELECT migration_id FROM shared.schema_migrations"
                                             " WHERE state = 'applied'")}
    want = set(profiles.registry(VOICE_VBC).migration_ids)
    assert {"t253_m05_vbc_ending_since", "t254_m05_vbc_health"} <= want <= applied, \
        sorted(want - applied)
    tables = {str(r[0]) for r in inst.admin(
        "SELECT tablename FROM pg_tables WHERE schemaname = %s", (inst.schema,))}
    assert set(VBC_TABLES) <= tables
    assert [str(r[0]) for r in e4.q(inst, "SELECT clinic_id FROM {s}.m05_vb_clinic_bindings")] \
        == [CLINIC]
    assert e4.q(inst, "SELECT count(*) FROM {s}.m05_vb_integrations") == [(0,)]
    first = run(start_stop(inst, APP + "-1"))
    assert first.disposition == "drained", first
    assert inst.state["runtime"]
    assert k_v_free(inst)
    assert named_backends(inst, APP + "-1") == []


def test_vbc_h6_cli_init_profile_voice_vbc(pg: s.PgCluster, tmp_path: Path) -> None:
    """P10: `python -m haloflow.synthetic init --profile voice-vbc` exits 0 with phase ready and
    records the profile."""
    st_dir = s.state_dir(tmp_path)
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(s.SRC),
           **s.environ_for(pg, st_dir)}
    done = subprocess.run([sys.executable, "-m", "haloflow.synthetic", "init",
                           "--i-attest-disposable-cluster", "--profile", VOICE_VBC],
                          cwd=tmp_path, env=env, capture_output=True, text=True,
                          timeout=900, check=False)
    assert done.returncode == 0, (done.returncode, done.stderr[-500:])
    assert json.loads(done.stdout) == {"phase": "ready"}
    assert s.read_state(st_dir).get(e4.STATE_FIELD) == VOICE_VBC


def _refused_before_pool(inst: b3.Install, profile: str, code: str,
                         monkeypatch: pytest.MonkeyPatch) -> None:
    """As the CP7b helper: the refusal constructs and opens no pool, leaves the state file's
    bytes and mtime unchanged, and never takes K_V."""
    before = e4.state_stat(inst)
    app_name = f"vbc-refuse-{profile}"
    pools = e4.PoolCounter(monkeypatch)

    async def body() -> None:
        lc = e4.lifecycle(inst, profile=profile, app_name=app_name)
        try:
            with pytest.raises(s.mod("errors").SyntheticRefused) as err:
                await lc.start()
        finally:
            if lc.state == "RUNNING":
                lc.request_stop("TEST")
            if lc.state == "STOPPING":
                await lc.wait_stopped()
        assert err.value.code == code, err.value.code

    run(body())
    assert (pools.constructed, pools.opened) == (0, 0)
    assert e4.pool_backends(inst, app_name) == 0
    assert e4.state_stat(inst) == before
    assert k_v_free(inst)


@pytest.mark.parametrize(("installed", "requested", "rewrite", "code"), [
    ("voice", VOICE_VBC, None, "PROFILE_MISMATCH"),
    (VOICE_VBC, "voice", None, "PROFILE_MISMATCH"),
    (VOICE_VBC, "eligibility", None, "PROFILE_MISMATCH"),
    ("voice", VOICE_VBC, VOICE_VBC, "PROFILE_TARGET_MISMATCH"),
], ids=["voice-file-voice-vbc-request", "voice-vbc-file-voice-request",
        "voice-vbc-file-eligibility-request", "voice-238-database-claims-voice-vbc"])
def test_vbc_h6_profile_request_refused(pg: s.PgCluster, tmp_path: Path,
                                        monkeypatch: pytest.MonkeyPatch, installed: str,
                                        requested: str, rewrite: str | None, code: str) -> None:
    """H6 / 3.2 'old installs': changed-profile requests are refused before any pool; a voice
    (238) database whose state file claims voice-vbc is PROFILE_TARGET_MISMATCH."""
    s.mod("profiles").valid(VOICE_VBC)                # absence first: the profile exists
    inst = e4.install(pg, tmp_path, installed)
    if rewrite is not None:
        e4.rewrite_state(inst, install_profile=rewrite)
    _refused_before_pool(inst, requested, code, monkeypatch)


def _identity(inst: b3.Install, name: str) -> tuple[str, str]:
    (args, result), = inst.admin(
        "SELECT pg_get_function_identity_arguments(p.oid), pg_get_function_result(p.oid)"
        " FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
        " WHERE n.nspname = %s AND p.proname = %s", (inst.schema, name))
    return str(args), str(result)


def _health_fn(inst: b3.Install) -> str:
    args, _ = _identity(inst, "m05_vbc_health")
    return f'"{inst.schema}".m05_vbc_health({args})'


def _tbl(inst: b3.Install) -> str:
    return f'"{inst.schema}".m05_vbc_calls'


TAMPER: dict[str, Callable[[b3.Install], list[str]]] = {
    "health_dropped": lambda i: [f"DROP FUNCTION {_health_fn(i)}"],
    "health_altered": lambda i: [
        f"CREATE OR REPLACE FUNCTION {_health_fn(i)} RETURNS {_identity(i, 'm05_vbc_health')[1]}"
        f" LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, \"{i.schema}\","
        " pg_temp AS $$ SELECT '{}'::jsonb $$"],
    "health_grant_rebound": lambda i: [f"GRANT EXECUTE ON FUNCTION {_health_fn(i)} TO PUBLIC"],
    "health_config_rebound": lambda i: [
        f"ALTER FUNCTION {_health_fn(i)} SET search_path = public, pg_temp"],
    "trigger_dropped": lambda i: [f"DROP TRIGGER {TRIGGER} ON {_tbl(i)}"],
    "trigger_disabled": lambda i: [f"ALTER TABLE {_tbl(i)} DISABLE TRIGGER {TRIGGER}"],
    "trigger_rebound": lambda i: [
        f"DROP TRIGGER {TRIGGER} ON {_tbl(i)}",
        f"CREATE TRIGGER {TRIGGER} BEFORE INSERT ON {_tbl(i)} FOR EACH ROW"
        f' EXECUTE FUNCTION "{i.schema}".vbc_ending_since()'],
    "trigger_function_altered": lambda i: [
        f'CREATE OR REPLACE FUNCTION "{i.schema}".vbc_ending_since() RETURNS trigger'
        " LANGUAGE plpgsql SECURITY INVOKER"
        f' SET search_path = pg_catalog, "{i.schema}", pg_temp'
        " AS $$ BEGIN NEW.ending_since := NULL; RETURN NEW; END; $$"],
}


@pytest.mark.parametrize("kind", sorted(TAMPER))
def test_vbc_h6_seal_tamper_after_first_start_refused(pg: s.PgCluster, tmp_path: Path,
                                                      kind: str) -> None:
    """H6 (reduced seal). After a drained first start, each t253/t254 catalogue tamper refuses
    the next voice-vbc start and the voice-vbc `init` with STATE_DIVERGED. The vbc tables are
    runtime-mutable for ROW contents only; their triggers and functions stay sealed."""
    inst = vbc_install(pg, tmp_path)
    assert run(start_stop(inst)).disposition == "drained"
    for stmt in TAMPER[kind](inst):
        inst.admin(stmt)
    lc = e4.lifecycle(inst, profile=VOICE_VBC, app_name=APP + "-again")
    assert refused_detail(lambda: run(lc.start()))[0] == "STATE_DIVERGED"
    assert refused_detail(lambda: s.mod("provision").init(
        inst.env, attest_flag=True, profile=VOICE_VBC))[0] == "STATE_DIVERGED"
    assert k_v_free(inst)


@pytest.mark.parametrize("kind", ["health_dropped", "trigger_disabled"])
def test_vbc_h6_seal_tamper_before_first_start_refused(pg: s.PgCluster, tmp_path: Path,
                                                       kind: str,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    """H6 (full seal). Before the first start a tamper refuses the start with STATE_DIVERGED: no
    pool constructed, no marker, K_V never taken."""
    inst = vbc_install(pg, tmp_path)
    for stmt in TAMPER[kind](inst):
        inst.admin(stmt)
    pools = e4.PoolCounter(monkeypatch)
    lc = e4.lifecycle(inst, profile=VOICE_VBC, app_name=APP)
    assert refused_detail(lambda: run(lc.start()))[0] == "STATE_DIVERGED"
    assert (pools.constructed, pools.opened) == (0, 0)
    assert "runtime" not in inst.state
    assert k_v_free(inst)


def test_vbc_h6_voice_vbc_profile_pin_equals_measurement() -> None:
    """H6 / P6 (the CP7b pin pattern): the committed installed_profile_voice_vbc.py (target 254)
    equals a fresh measurement."""
    r = subprocess.run([sys.executable, str(s.HALOFLOW / "scripts" / "b2_measure_profile.py"),
                        "--check", "--profile", VOICE_VBC], capture_output=True, text=True,
                       timeout=1500, env={"PATH": os.environ.get("PATH", ""),
                                          "PYTHONPATH": str(s.SRC),
                                          "HALOFLOW_SYNTHETIC_PG_BIN": str(s.pg_bin())})
    assert (r.returncode, r.stdout.strip().splitlines()[-1:]) == (0, ["profile pin MATCHES"]), \
        r.stdout[-2000:] + r.stderr[-2000:]


# =========================================================================== H8 P1-P11

class IoRecorder:
    """H-F3 (Codex a84466aa): records, in THIS process, every attempt to open a database
    connection through the entry points the synthetic stack uses (`psycopg.connect` for the
    synchronous installer / attestation / admin paths, `psycopg.Connection.connect`, and
    `psycopg.AsyncConnection.connect`, which TenantPool / psycopg_pool and SyntheticRuntime use)
    and every state-directory access (`StateDir.locked`, `LockedState.read`). Pass-through: the
    real call still runs, so the same recorder witnesses a reachable positive control."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import psycopg

        self.events: list[str] = []
        rec = self
        real_sync = psycopg.Connection.connect.__func__  # type: ignore[attr-defined]
        real_async = psycopg.AsyncConnection.connect.__func__  # type: ignore[attr-defined]
        real_module = psycopg.connect

        def sync(cls: Any, *a: Any, **k: Any) -> Any:
            rec.events.append("connect:sync")
            return real_sync(cls, *a, **k)

        async def async_(cls: Any, *a: Any, **k: Any) -> Any:
            rec.events.append("connect:async")
            return await real_async(cls, *a, **k)

        def module(*a: Any, **k: Any) -> Any:
            rec.events.append("connect:module")
            return real_module(*a, **k)

        monkeypatch.setattr(psycopg.Connection, "connect", classmethod(sync))
        monkeypatch.setattr(psycopg.AsyncConnection, "connect", classmethod(async_))
        monkeypatch.setattr(psycopg, "connect", module)
        state = s.mod("state")
        real_locked = state.StateDir.locked
        real_read = state.LockedState.read

        def locked(self_: Any, *a: Any, **k: Any) -> Any:
            rec.events.append("state:locked")
            return real_locked(self_, *a, **k)

        def read(self_: Any, *a: Any, **k: Any) -> Any:
            rec.events.append("state:read")
            return real_read(self_, *a, **k)

        monkeypatch.setattr(state.StateDir, "locked", locked)
        monkeypatch.setattr(state.LockedState, "read", read)

    def reset(self) -> None:
        self.events.clear()

    def kinds(self) -> set[str]:
        return {e.split(":")[0] for e in self.events}


def test_vbc_h8_budget_refused_before_io(pg: s.PgCluster, tmp_path: Path,
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """P2 (H-F3 corrected). The recorder is installed AFTER the install fixture, then brackets
    only `lc.start()`. The 56 s custom configuration (accepted for eligibility) is refused for a
    voice-vbc start with BUDGET_TOTAL_EXCEEDED and the recorder saw NO connection attempt and NO
    state access; no named backend, no credential row, K_S and K_V free. Positive control on the
    SAME recorder: a default-config voice-vbc start records state access and connection attempts
    (then stops, drained). Kills (green): the budget check moved after the state read or after
    any connect."""
    inst = vbc_install(pg, tmp_path)
    lcm = s.mod("lifecycle")
    cfg = lcm.LifecycleConfig(t_lease=23)
    assert cfg.t_total + 2 * cfg.eligibility_stop_timeout_s == 56
    lc = e4.lifecycle(inst, profile=VOICE_VBC, app_name=APP + "-budget", config=cfg)
    rec = IoRecorder(monkeypatch)
    assert refused_detail(lambda: run(lc.start()))[0] == "BUDGET_TOTAL_EXCEEDED"
    assert rec.events == [], rec.events
    assert named_backends(inst, APP + "-budget") == []
    assert e4.q(inst, "SELECT count(*) FROM {s}.m05_vb_integrations") == [(0,)]
    assert b3.ks_free(inst) and k_v_free(inst)
    rec.reset()                                                   # positive control
    assert run(start_stop(inst, APP + "-control")).disposition == "drained"
    assert {"state", "connect"} <= rec.kinds(), rec.events


def test_vbc_h8_concurrent_first_marker_starts(pg: s.PgCluster, tmp_path: Path,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """P3-P5 (the CP7b F1 harness on voice-vbc). Two real lifecycles on a fresh install (no
    marker yet), each in its own thread and loop, aligned at b3.start.a1 and released together
    inside the K_V acquisition body: exactly one RUNNING with a voice runtime, the other
    VOICE_RUNTIME_BUSY; the state file receives exactly ONE marker write and holds
    {"first_epoch": <the epoch>}."""
    inst = vbc_install(pg, tmp_path)
    assert "runtime" not in inst.state
    state_mod = s.mod("state")
    real_write = state_mod.LockedState.write
    marker_writes: list[dict[str, Any]] = []

    def counting_write(self: Any, value: dict[str, Any]) -> None:
        if "runtime" in value:
            marker_writes.append(dict(value["runtime"]))
        real_write(self, value)

    monkeypatch.setattr(state_mod.LockedState, "write", counting_write)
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
            await asyncio.to_thread(kv.wait, 10)

    hooks.FAULT = fault
    adm.BODY_HOLD = hold
    apps = (APP + "a", APP + "b")

    def worker(app: str) -> None:
        async def main() -> None:
            lc = e4.lifecycle(inst, profile=VOICE_VBC, app_name=app)
            try:
                await lc.start()
            except Exception as e:  # noqa: BLE001 - reported to the row
                out[app] = ("refused", str(getattr(e, "code", type(e).__name__)))
                return
            out[app] = ("running", lc)
            await asyncio.to_thread(stop.wait, 120)
            if lc.state == "RUNNING":
                lc.request_stop("TEST")
            out[app + ":result"] = await asyncio.wait_for(lc.wait_stopped(), 90)

        asyncio.run(main())

    threads = [threading.Thread(target=worker, args=(a,), daemon=True) for a in apps]
    for t in threads:
        t.start()
    try:
        s.wait_for(lambda: all(a in out for a in apps), 120)
        hooks.FAULT = None
        adm.BODY_HOLD = None
        states = sorted(out[a][0] for a in apps)
        assert states == ["refused", "running"], out
        (code,) = [out[a][1] for a in apps if out[a][0] == "refused"]
        assert code == "VOICE_RUNTIME_BUSY"
        (lc,) = [out[a][1] for a in apps if out[a][0] == "running"]
        assert lc.voice is not None
        assert len(marker_writes) == 1, marker_writes
        assert inst.state["runtime"] == marker_writes[0]
        assert set(marker_writes[0]) == {"first_epoch"}
    finally:
        stop.set()
        for t in threads:
            t.join(120)


_ROW_CHANGES: Final = [
    ("INSERT INTO {s}.m05_vbc_offer_choices (provider, org_id, call_id, generation, option_no,"
     " handle, fields, display_text, created_at) VALUES ('vapi', %s, %s, 1, 1, 'h-1', '{}'::jsonb,"
     " 'synthetic option', clock_timestamp())", "offer"),
    ("INSERT INTO {s}.m05_vbc_reconciliations (op_id, clinic_id, item_id, appointment_ref,"
     " attr_digest, read_at, probe_record_id, created_at) VALUES (gen_random_uuid(), %s,"
     " gen_random_uuid(), 'appt-syn-1', repeat('0', 64), clock_timestamp(), 'probe-syn-1',"
     " clock_timestamp())", "reconciliation"),
]


def test_vbc_h8_vbc_rows_mutable_after_first_start(pg: s.PgCluster, tmp_path: Path) -> None:
    """P9. After the first start, row changes in ALL FOUR vbc tables (a call inserted and
    updated, a ledger row, an offer choice, a reconciliation) do not refuse the next start (the
    reduced seal passes, drained) nor `init` (ready). Each table is touched, so dropping any one of
    them from VBC_RUNTIME_MUTABLE_TABLES refuses this row."""
    inst = vbc_install(pg, tmp_path)
    assert run(start_stop(inst, APP + "-1")).disposition == "drained"
    cid = pending_tool(inst, 5)                                   # calls + tool_calls
    admin_session(inst, [("UPDATE {s}.m05_vbc_calls SET last_event_at = clock_timestamp()"
                          " WHERE call_id = %s", (cid,))])
    offer, recon = _ROW_CHANGES
    admin_session(inst, [(offer[0], (ORG, cid))])
    admin_session(inst, [(recon[0], (CLINIC,))], replica=True)  # no VB1 parents (fixture)
    counts = {t: e4.q(inst, f"SELECT count(*) FROM {{s}}.{t}")[0][0] for t in VBC_TABLES}
    assert counts == dict.fromkeys(VBC_TABLES, 1), counts
    again = run(start_stop(inst, APP + "-2"))
    assert again.disposition == "drained", again
    assert s.mod("provision").init(inst.env, attest_flag=True,
                                   profile=VOICE_VBC).phase == "ready"


@pytest.mark.parametrize("table", VBC_TABLES)
def test_vbc_h8_vbc_definition_change_refused(pg: s.PgCluster, tmp_path: Path,
                                              table: str) -> None:
    """P9. After the first start, a vbc table DEFINITION change (an added column) refuses the
    next start with STATE_DIVERGED: row contents are mutable, definitions are sealed."""
    inst = vbc_install(pg, tmp_path)
    assert run(start_stop(inst)).disposition == "drained"
    inst.admin(f'ALTER TABLE "{inst.schema}".{table} ADD COLUMN zz int')
    lc = e4.lifecycle(inst, profile=VOICE_VBC, app_name=APP + "-again")
    assert refused_detail(lambda: run(lc.start()))[0] == "STATE_DIVERGED"


def test_vbc_h8_serve_refused_on_voice_vbc(pg: s.PgCluster, tmp_path: Path,
                                           monkeypatch: pytest.MonkeyPatch) -> None:
    """P11. The `serve` app (create_synthetic_app over the install's variables, exactly as
    __main__._serve builds it) refuses a voice-vbc install in its lifespan with
    PROFILE_MISMATCH: no pool, state file unchanged, K_V free."""
    inst = vbc_install(pg, tmp_path)
    before = e4.state_stat(inst)
    pools = e4.PoolCounter(monkeypatch)
    app = s.mod("app").create_synthetic_app(inst.env)

    async def body() -> None:
        async with app.router.lifespan_context(app):
            raise AssertionError("serve lifespan started on a voice-vbc install")

    assert refused_detail(lambda: run(body()))[0] == "PROFILE_MISMATCH"
    assert (pools.constructed, pools.opened) == (0, 0)
    assert e4.state_stat(inst) == before
    assert k_v_free(inst)


# =========================================================================== H9 / O5-lite

def test_vbc_h9_health_clean_exit_0(pg: s.PgCluster, tmp_path: Path) -> None:
    """H9 control / O5-lite. After a drained first start, with one FRESH ending call (10 s) and
    one fresh pending ledger row (10 s), `vbc_ops health` prints one JSON line with exactly the
    five keys, all counts 0, threshold 600, and exits 0. Its own runtime reaches the database."""
    inst = vbc_install(pg, tmp_path)
    assert run(start_stop(inst)).disposition == "drained"
    call(inst, "ENDING", 10)
    pending_tool(inst, 10)
    code, lines = health_cli(inst, tmp_path)
    value = health_value(code, lines)
    assert set(value) == HEALTH_KEYS, value
    assert tuple(value[k] for k in COUNTS) == (0, 0, 0) and value["threshold_s"] == 600, value
    assert code == 0, (code, value)


@pytest.mark.parametrize("count", COUNTS)
def test_vbc_h9_health_count_exit_3(pg: s.PgCluster, tmp_path: Path, count: str) -> None:
    """O5-lite. Each count alone (an ENDING call aged 700 s; an ENDING call with no
    `ending_since`, written with triggers off; a RECOVERY_PENDING row aged 700 s) gives that
    count = 1, the others 0, and exit 3 (STOP ADVISED)."""
    inst = vbc_install(pg, tmp_path)
    assert run(start_stop(inst)).disposition == "drained"
    if count == "ending_aged":
        call(inst, "ENDING", 700)
    elif count == "ending_since_unknown":
        call(inst, "ENDING", 5, replica=True)
    else:
        pending_tool(inst, 700)
    code, lines = health_cli(inst, tmp_path)
    value = health_value(code, lines)
    assert {k: value[k] for k in COUNTS} == {k: int(k == count) for k in COUNTS}, value
    assert code == 3, (code, value)


def test_vbc_h9_health_scope_other_org_exit_0(pg: s.PgCluster, tmp_path: Path) -> None:
    """O5-lite scope. Aged rows of ANOTHER org (all three kinds) are not counted for the
    configured VBC_VAPI_ORG_ID: exit 0. The same CLI run with VBC_VAPI_ORG_ID set to that other
    org counts them (exit 3), so the rows are real."""
    inst = vbc_install(pg, tmp_path)
    assert run(start_stop(inst)).disposition == "drained"
    call(inst, "ENDING", 700, org=ORG_OTHER)
    call(inst, "ENDING", 5, org=ORG_OTHER, replica=True)
    pending_tool(inst, 700, org=ORG_OTHER)
    code, lines = health_cli(inst, tmp_path)
    value = health_value(code, lines)
    assert tuple(value[k] for k in COUNTS) == (0, 0, 0) and code == 0, (code, value)
    code2, lines2 = health_cli(inst, tmp_path, VBC_VAPI_ORG_ID=ORG_OTHER)
    value2 = health_value(code2, lines2)
    assert tuple(value2[k] for k in COUNTS) == (1, 1, 1) and code2 == 3, (code2, value2)


HEALTH_VARS: Final = ("HALOFLOW_SYNTHETIC_ADMIN_DSN", "HALOFLOW_SYNTHETIC_STATE",
                      "HALOFLOW_SYNTHETIC_DISPOSABLE", "VBC_VAPI_ORG_ID")


def _health_in_process(env: dict[str, str]) -> tuple[int, list[str]]:
    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        code = _ops().main(["health"], environ=env)
    return code, buf.getvalue().splitlines()


def _ops() -> Any:
    import importlib

    return importlib.import_module("haloflow.m05.vbc_ops")


@pytest.mark.parametrize("missing", HEALTH_VARS)
def test_vbc_h9_health_config_refused_before_io(pg: s.PgCluster, tmp_path: Path,
                                                monkeypatch: pytest.MonkeyPatch,
                                                missing: str) -> None:
    """O5-lite (H-F3 corrected). From a REACHABLE, valid voice-vbc install (drained first start)
    and the full valid health environment, exactly ONE required variable is removed. In-process
    `vbc_ops.main(["health"], environ=...)` prints one JSON line {"error": "CONFIG_INVALID",
    "detail": [...]} naming that variable and exits 2, and the recorder (installed after the
    fixture, bracketing only the call) saw no connection attempt and no state access. Positive
    control on the SAME recorder and path: the full environment exits 0 and the recorder saw a
    connection attempt and state access. Kills (green): connect or state read before the config
    check."""
    inst = vbc_install(pg, tmp_path)
    assert run(start_stop(inst)).disposition == "drained"
    full = {**inst.env, "VBC_VAPI_ORG_ID": ORG}
    assert set(HEALTH_VARS) <= set(full)
    env = {k: v for k, v in full.items() if k != missing}
    rec = IoRecorder(monkeypatch)
    code, lines = _health_in_process(env)
    value = health_value(code, lines)
    assert value.get("error") == "CONFIG_INVALID" and missing in value.get("detail", []), value
    assert set(value) == {"error", "detail"}, value
    assert code == 2, (code, value)
    assert rec.events == [], rec.events
    rec.reset()                                                   # positive control
    code, lines = _health_in_process(full)
    value = health_value(code, lines)
    assert code == 0 and tuple(value[k] for k in COUNTS) == (0, 0, 0), (code, value)
    assert {"state", "connect"} <= rec.kinds(), rec.events


_ACTIVATION_TAMPER: Final = {
    # a deactivation: a revoke record appended (the immutability trigger allows INSERT)
    "revoke_appended": ("INSERT INTO {s}.m05_activation_records (record_id, change, actor_id,"
                        " ticket_reference, reason, created_at) VALUES (gen_random_uuid(),"
                        " 'revoke', gen_random_uuid(), 'SYN-TAMPER', 'synthetic tamper',"
                        " clock_timestamp())", False),
    # an in-place UPDATE (the immutability trigger is skipped in replica mode)
    "grant_updated": ("UPDATE {s}.m05_activation_records SET reason = 'synthetic tamper'", True),
}


@pytest.mark.parametrize("kind", sorted(_ACTIVATION_TAMPER))
def test_vbc_h9_activation_tamper_state_diverged_exit_2(pg: s.PgCluster, tmp_path: Path,
                                                        kind: str) -> None:
    """H9. A drained first start, then an activation-record tamper, then a FRESH `vbc_ops health`
    prints one JSON line {"error": "STATE_DIVERGED", "detail": [...]} and exits 2 (no
    exemption, no attestation bypass). The tamper is real: the next voice-vbc start refuses
    too. The untampered sequence is the exit-0 control row above."""
    inst = vbc_install(pg, tmp_path)
    assert run(start_stop(inst)).disposition == "drained"
    text, replica = _ACTIVATION_TAMPER[kind]
    before = e4.q(inst, "SELECT count(*), max(reason) FROM {s}.m05_activation_records")
    admin_session(inst, [(text, ())], replica=replica)
    assert e4.q(inst, "SELECT count(*), max(reason) FROM {s}.m05_activation_records") != before
    code, lines = health_cli(inst, tmp_path)
    value = health_value(code, lines)
    assert set(value) == {"error", "detail"} and value["error"] == "STATE_DIVERGED", value
    assert isinstance(value["detail"], list), value
    assert code == 2, (code, value)
    lc = e4.lifecycle(inst, profile=VOICE_VBC, app_name=APP + "-after")
    assert refused_detail(lambda: run(lc.start()))[0] == "STATE_DIVERGED"
