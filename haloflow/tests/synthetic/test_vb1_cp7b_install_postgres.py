"""VB1 CP7b voice install, seal and pin rows on PostgreSQL 17 (one disposable cluster per row,
the real installer, lifecycle and seal). SYNTHETIC ONLY. RED BY DESIGN (tests only).

Design: claude_vb1-cp7b-design-v1r4-2026-12-11.md (ALIGNED, Codex 81e5e05f). Every production
name used here is in the CP7b test API contract. Production modules are imported inside each
row, so an absent module or name fails that row and never the collection.

Row -> design section:
- install_voice_profile_recorded_target_238 ........ 0 D1 (voice = target 238), 1.4 (install)
- install_voice_registry_applied_no_fx ............... 0 D1 (EL + d3* + hx1 + vb1, no FX)
- install_voice_binding_and_line_no_credential ...... 7 provision.py (binding + line from
                                                       vb_fixtures; no credential)
- install_cli_profile_voice .......................... 7 provision.py / __main__ (init --profile)
- install_voice_first_start_stop_restart ............ 8 "seal (install, first start,
                                                       stop/restart)"; 2.1 K_V released at stop
- install_seal_pre_first_start_tamper_refused[*] .... 8 seal tamper; 7 seal_scope.py (bindings
                                                       and lines sealed; integrations row
                                                       contents mutable only after first start)
- install_seal_post_first_start_tamper_refused[*] ... 8 seal tamper (after the marker)
- install_seal_integrations_definition_change ....... 7 seal_scope.py (row contents mutable,
                                                       definition sealed)
- install_seal_wrong_pinned_voice_digest ............ 7 installed_profile_voice.py (pin enforced)
- install_profile_request_refused[*] ................ 0 D1 (profile request checks as the
                                                       existing E4 rows: PROFILE_MISMATCH /
                                                       PROFILE_TARGET_MISMATCH, no pool)
- install_other_profiles_unaffected[*] .............. 0 D1, 7 "default, eligibility and fax
                                                       behaviour unchanged" (CONTROL: passes at
                                                       RED and must keep passing)
- install_voice_profile_pin_equals_measurement ...... 1.4 (voice generation, `--check`)
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import b2_support as s
import b3a_support as b3
import el4_support as e4
import pytest

pytestmark = pytest.mark.postgres

VOICE = "voice"
VOICE_TARGET = 238
CLINIC = "syn-voice-clinic"           # vb_fixtures.CLINIC_ID (contract), written independently
APP = "cp7b-install"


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


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def refused_detail(fn: Callable[[], Any]) -> tuple[str, tuple[str, ...]]:
    errors = s.mod("errors")
    try:
        fn()
    except errors.SyntheticRefused as e:
        return e.code, tuple(e.detail)
    raise AssertionError("not refused")


def voice_install(pg: s.PgCluster, tmp_path: Path) -> b3.Install:
    return e4.install(pg, tmp_path, VOICE)


async def start_stop(inst: b3.Install, app_name: str = APP) -> Any:
    """One voice generation: start, the runtime is registered, stop, drained."""
    lc = e4.lifecycle(inst, profile=VOICE, app_name=app_name)
    await lc.start()
    try:
        assert lc.voice is not None, "voice runtime not registered on a voice start"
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


def _function_tamper(inst: b3.Install) -> str:
    """CREATE OR REPLACE of one installed VB1 gateway function with its own identity arguments
    and result type, body replaced (the OID is kept, so only a semantic digest catches it)."""
    (args, result), = inst.admin(
        "SELECT pg_get_function_identity_arguments(p.oid), pg_get_function_result(p.oid)"
        " FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
        " WHERE n.nspname = %s AND p.proname = 'm05_vb_session_open'", (inst.schema,))
    return (f'CREATE OR REPLACE FUNCTION "{inst.schema}".m05_vb_session_open({args})'
            f" RETURNS {result} LANGUAGE sql AS $$ SELECT NULL::{result} $$")


TAMPER: dict[str, Callable[[b3.Install], str]] = {
    "staff": lambda i: f'UPDATE "{i.schema}".m01_staff SET display_name = \'Someone Else\'',
    "binding": lambda i: (f'UPDATE "{i.schema}".m05_vb_clinic_bindings'
                          " SET practice_id = 'syn-other-practice'"),
    "line": lambda i: f'UPDATE "{i.schema}".m05_vb_lines SET clinic_id = \'syn-other-clinic\'',
    "function": _function_tamper,
    "credential_row": lambda i: (
        f'INSERT INTO "{i.schema}".m05_vb_integrations (credential_id, token_sha256, line_ids,'
        " valid_from, valid_until, replaces_credential_id, created_at) SELECT"
        " gen_random_uuid(), repeat('a', 64), ARRAY[l.line_id], clock_timestamp(), NULL, NULL,"
        f' clock_timestamp() FROM "{i.schema}".m05_vb_lines l'),
}


# =========================================================================== install

def test_cp7b_install_voice_profile_recorded_target_238(pg: s.PgCluster, tmp_path: Path) -> None:
    """A. `init` with profile voice reaches target 238 and records install_profile "voice";
    status reports both, attested and sealed."""
    profiles = s.mod("profiles")
    assert profiles.TARGETS[VOICE] == VOICE_TARGET
    inst = voice_install(pg, tmp_path)
    assert e4.installed_target(inst) == VOICE_TARGET
    assert inst.state.get(e4.STATE_FIELD) == VOICE
    st = s.mod("provision").status(inst.env)
    assert (st["install_profile"], st["target_version"]) == (VOICE, VOICE_TARGET), st
    assert st["attested"] is True and st["sealed"] is True, st


def test_cp7b_install_voice_registry_applied_no_fx(pg: s.PgCluster, tmp_path: Path) -> None:
    """A. Every migration of registry("voice") is applied; no FX-only migration is applied."""
    profiles = s.mod("profiles")
    inst = voice_install(pg, tmp_path)
    applied = {str(r[0]) for r in inst.admin("SELECT migration_id FROM shared.schema_migrations"
                                             " WHERE state = 'applied'")}
    want = set(profiles.registry(VOICE).migration_ids)
    assert want <= applied, sorted(want - applied)
    fx_only = set(profiles.registry("fax").migration_ids) \
        - set(profiles.registry("eligibility").migration_ids)
    assert fx_only and not fx_only & applied, sorted(fx_only & applied)
    tables = {str(r[0]) for r in inst.admin(
        "SELECT tablename FROM pg_tables WHERE schemaname = %s", (inst.schema,))}
    assert {"m05_vb_integrations", "m05_vb_lines", "m05_vb_clinic_bindings",
            "m05_vb_call_sessions", "m05_vb_operations"} <= tables


def test_cp7b_install_voice_binding_and_line_no_credential(pg: s.PgCluster,
                                                           tmp_path: Path) -> None:
    """A. The installer writes exactly the binding and the single line of syn-voice-clinic (from
    vb_fixtures) and NO credential row."""
    fx = s.mod("vb_fixtures")
    assert fx.CLINIC_ID == CLINIC
    inst = voice_install(pg, tmp_path)
    bindings = e4.q(inst, "SELECT clinic_id FROM {s}.m05_vb_clinic_bindings")
    assert [str(r[0]) for r in bindings] == [CLINIC], bindings
    lines = e4.q(inst, "SELECT line_id, clinic_id FROM {s}.m05_vb_lines")
    assert [str(r[1]) for r in lines] == [CLINIC], lines
    assert e4.q(inst, "SELECT count(*) FROM {s}.m05_vb_integrations") == [(0,)]
    assert e4.q(inst, "SELECT count(*) FROM {s}.m05_vb_call_sessions") == [(0,)]


def test_cp7b_install_cli_profile_voice(pg: s.PgCluster, tmp_path: Path) -> None:
    """A. `python -m haloflow.synthetic init --profile voice` (exit 0, phase ready, profile
    recorded), in the isolated B2 CLI environment (as EL4-P01a)."""
    st_dir = s.state_dir(tmp_path)
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(s.SRC),
           **s.environ_for(pg, st_dir)}
    done = subprocess.run([sys.executable, "-m", "haloflow.synthetic", "init",
                           "--i-attest-disposable-cluster", "--profile", VOICE],
                          cwd=tmp_path, env=env, capture_output=True, text=True,
                          timeout=600, check=False)
    assert done.returncode == 0, (done.returncode, done.stderr[-500:])
    assert json.loads(done.stdout) == {"phase": "ready"}
    assert s.read_state(st_dir).get(e4.STATE_FIELD) == VOICE


def test_cp7b_install_voice_first_start_stop_restart(pg: s.PgCluster, tmp_path: Path) -> None:
    """A (seal: first start, stop/restart). The first voice start writes the runtime marker and
    drains; status attests and `init` re-runs `ready` with the marker unchanged; a second start
    drains again. After each stop K_V is free and no `<app>/v<L>` backend remains."""
    inst = voice_install(pg, tmp_path)
    assert "runtime" not in inst.state
    first = run(start_stop(inst, APP + "-1"))
    assert first.disposition == "drained", first
    marker = inst.state["runtime"]
    assert marker
    assert k_v_free(inst), "K_V still held after a drained stop"
    assert named_backends(inst, APP + "-1") == []
    st = s.mod("provision").status(inst.env)
    assert (st["sealed"], st["attested"]) == (True, True), st
    assert s.mod("provision").init(inst.env, attest_flag=True, profile=VOICE).phase == "ready"
    assert inst.state["runtime"] == marker
    second = run(start_stop(inst, APP + "-2"))
    assert second.disposition == "drained", second
    assert k_v_free(inst)
    assert named_backends(inst, APP + "-2") == []
    # the rotation at each start left one row valid at most, none deleted (history kept)
    rows = e4.q(inst, "SELECT count(*), count(*) FILTER (WHERE valid_until IS NULL)"
                " FROM {s}.m05_vb_integrations")
    assert rows == [(2, 0)], rows


@pytest.mark.parametrize("kind", ["staff", "binding", "line", "function", "credential_row"])
def test_cp7b_install_seal_pre_first_start_tamper_refused(pg: s.PgCluster, tmp_path: Path,
                                                          kind: str,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """A. Before the first start (full seal) a sealed tamper on a voice install refuses the
    voice start with STATE_DIVERGED: no pool constructed, no marker, K_V never taken. A
    credential row is runtime-mutable only after the first start, so before it the row is a
    divergence too (as B3a SC4d)."""
    inst = voice_install(pg, tmp_path)
    inst.admin(TAMPER[kind](inst))
    pools = e4.PoolCounter(monkeypatch)
    lc = e4.lifecycle(inst, profile=VOICE, app_name=APP)
    assert refused_detail(lambda: run(lc.start()))[0] == "STATE_DIVERGED"
    assert (pools.constructed, pools.opened) == (0, 0)
    assert "runtime" not in inst.state
    assert k_v_free(inst)


@pytest.mark.parametrize("kind", ["staff", "binding", "line", "function"])
def test_cp7b_install_seal_post_first_start_tamper_refused(pg: s.PgCluster, tmp_path: Path,
                                                           kind: str) -> None:
    """A. After the first voice start (reduced seal) the same sealed tampers refuse the voice
    start and the voice `init` with STATE_DIVERGED."""
    inst = voice_install(pg, tmp_path)
    assert run(start_stop(inst)).disposition == "drained"
    assert "runtime" in inst.state
    inst.admin(TAMPER[kind](inst))
    lc = e4.lifecycle(inst, profile=VOICE, app_name=APP + "-again")
    assert refused_detail(lambda: run(lc.start()))[0] == "STATE_DIVERGED"
    assert refused_detail(lambda: s.mod("provision").init(
        inst.env, attest_flag=True, profile=VOICE))[0] == "STATE_DIVERGED"


def test_cp7b_install_seal_integrations_definition_change_refused(pg: s.PgCluster,
                                                                  tmp_path: Path) -> None:
    """A. After the first start the m05_vb_integrations ROW contents are mutable (the restart
    row above), but its definition is sealed: an added column refuses the next start."""
    inst = voice_install(pg, tmp_path)
    assert run(start_stop(inst)).disposition == "drained"
    inst.admin(f'ALTER TABLE "{inst.schema}".m05_vb_integrations ADD COLUMN zz int')
    lc = e4.lifecycle(inst, profile=VOICE, app_name=APP + "-again")
    assert refused_detail(lambda: run(lc.start()))[0] == "STATE_DIVERGED"


def test_cp7b_install_seal_wrong_pinned_voice_digest(pg: s.PgCluster, tmp_path: Path,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    """A (the B3a SC10 pattern for voice). After a valid first start, the reduced seal compares
    the live sealed digest with installed_profile_voice.SEALED_READY_DIGEST: one altered hex
    digit refuses start and `init` with STATE_DIVERGED ("profile",); restored, both pass."""
    inst = voice_install(pg, tmp_path)
    assert run(start_stop(inst)).disposition == "drained"
    prof = s.mod("installed_profile_voice")
    true = prof.SEALED_READY_DIGEST
    wrong = ("0" if true[0] != "0" else "1") + true[1:]
    monkeypatch.setattr(prof, "SEALED_READY_DIGEST", wrong)
    want = ("STATE_DIVERGED", ("profile",))
    lc = e4.lifecycle(inst, profile=VOICE, app_name=APP + "-pin")
    assert refused_detail(lambda: run(lc.start())) == want
    assert refused_detail(lambda: s.mod("provision").init(
        inst.env, attest_flag=True, profile=VOICE)) == want
    monkeypatch.setattr(prof, "SEALED_READY_DIGEST", true)
    assert run(start_stop(inst, APP + "-pin2")).disposition == "drained"
    assert s.mod("provision").init(inst.env, attest_flag=True, profile=VOICE).phase == "ready"


# =========================================================================== profile requests

def _refused_before_pool(inst: b3.Install, profile: str, code: str,
                         monkeypatch: pytest.MonkeyPatch) -> None:
    """As EL4 `_refused_before_pool`: the refusal constructs and opens no pool, leaves the
    state file's bytes and mtime unchanged, and (voice) never takes K_V."""
    before = e4.state_stat(inst)
    app_name = f"cp7b-refuse-{profile}"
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


@pytest.mark.parametrize(("installed", "requested", "rewrite", "code"), [
    (VOICE, "eligibility", None, "PROFILE_MISMATCH"),
    (VOICE, "default", None, "PROFILE_MISMATCH"),
    (VOICE, "fax", None, "PROFILE_MISMATCH"),
    ("eligibility", VOICE, None, "PROFILE_MISMATCH"),
    ("fax", VOICE, VOICE, "PROFILE_TARGET_MISMATCH"),
], ids=["voice-file-eligibility-request", "voice-file-default-request",
        "voice-file-fax-request", "eligibility-file-voice-request",
        "fax-install-claims-voice"])
def test_cp7b_install_profile_request_refused(pg: s.PgCluster, tmp_path: Path,
                                              monkeypatch: pytest.MonkeyPatch, installed: str,
                                              requested: str, rewrite: str | None,
                                              code: str) -> None:
    """A. Changed-profile requests are refused before any pool, as the E4 rows: a voice state
    file with another request (and the reverse) -> PROFILE_MISMATCH; a fax install (target 153)
    whose state file claims voice -> PROFILE_TARGET_MISMATCH."""
    s.mod("profiles").valid(VOICE)                    # absence first: the profile exists
    inst = e4.install(pg, tmp_path, installed)
    if rewrite is not None:
        e4.rewrite_state(inst, install_profile=rewrite)
    _refused_before_pool(inst, requested, code, monkeypatch)
    if VOICE in (installed, requested):
        assert k_v_free(inst)


@pytest.mark.parametrize(("profile", "target"), [("default", 97), ("eligibility", 135),
                                                 ("fax", 153)])
def test_cp7b_install_other_profiles_unaffected(pg: s.PgCluster, tmp_path: Path, profile: str,
                                                target: int) -> None:
    """C (passes at RED and after): default, eligibility and fax installs keep their targets,
    have no VB1 table and record their own profile only."""
    assert s.mod("profiles").TARGETS[profile] == target
    inst = e4.install(pg, tmp_path, profile)
    assert e4.installed_target(inst) == target
    vb = inst.admin("SELECT tablename FROM pg_tables WHERE schemaname = %s"
                    " AND tablename LIKE 'm05\\_vb\\_%%'", (inst.schema,))
    assert vb == [], vb
    assert inst.state.get(e4.STATE_FIELD, "default") == profile


def test_cp7b_install_voice_profile_pin_equals_measurement() -> None:
    """A (1.4; the EL4-P01f pattern): the committed voice installed-state profile
    (installed_profile_voice.py, target 238) equals a fresh measurement."""
    r = subprocess.run([sys.executable, str(s.HALOFLOW / "scripts" / "b2_measure_profile.py"),
                        "--check", "--profile", VOICE], capture_output=True, text=True,
                       timeout=1500, env={"PATH": os.environ.get("PATH", ""),
                                          "PYTHONPATH": str(s.SRC),
                                          "HALOFLOW_SYNTHETIC_PG_BIN": str(s.pg_bin())})
    assert (r.returncode, r.stdout.strip().splitlines()[-1:]) == (0, ["profile pin MATCHES"]), \
        r.stdout[-2000:] + r.stderr[-2000:]
