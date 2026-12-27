"""vbc G-WIRE CP-R green mutation campaign (plan v1r3 9.6; Codex CP-R red v1r1 acceptance
b20e298f and the v1r4 section 7 list). SYNTHETIC ONLY.

usage: python3 ci/vbc_gwire_cpr_mutants.py <worktree> --out <dir> [--family NAME ... |
                                           --mutant ID ... | --all] [--python PATH] [--dry]

The mechanism is the CP-H runner's (`ci/vbc_gwire_mutants.py`, imported, not changed): each
mutant is a predeclared exact-text change of source files in a full scratch copy of
`haloflow/`, its target rows run from that copy in a per-mutant venv (import origin checked),
and a mutant is KILLED only when its declared WITNESS matches (a target row FAILS IN ITS CALL
PHASE at the declared test-file frame or with the declared message). A control run over EVERY
target row, unmutated, must pass first. Output: <out>/results.json and <out>/RESULTS.md.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Final

_spec = importlib.util.spec_from_file_location(
    "vbc_gwire_mutants", Path(__file__).with_name("vbc_gwire_mutants.py"))
assert _spec is not None and _spec.loader is not None
cph = importlib.util.module_from_spec(_spec)
sys.modules["vbc_gwire_mutants"] = cph       # dataclasses resolve the module by name
_spec.loader.exec_module(cph)
_m = cph._m

W: Final = "tests/synthetic/test_vbc_wire_postgres.py"
F: Final = "test_vbc_wire_postgres.py:"
RTM: Final = "haloflow/m05/vbc_runtime.py"
SRV: Final = "haloflow/m05/vbc_serve.py"
CTL: Final = "haloflow/m05/vbc_controlled.py"
STM: Final = "haloflow/m05/vbc_statements.py"
VBR: Final = "haloflow/synthetic/vb_runtime.py"
CMP: Final = "haloflow/synthetic/composition.py"


def row(name: str) -> str:
    return f"{W}::{name}"


W1_TRUE = row("test_vbc_w1_config_refused_before_any_connect[assistant-version-true]")
W1_MODE = row("test_vbc_w1_config_refused_before_any_connect[run-dir-mode-0750]")
W2 = row("test_vbc_w2_route_token_is_the_rotated_credential")
W3 = row("test_vbc_w3_kv_holder_refuses_second_server")
W4_IDLE = row("test_vbc_w4_lease_loss_idle_server_exits")
W4_B1 = row("test_vbc_w4_lease_loss_after_b1_no_simulator_write")
W5_CAT = row("test_vbc_w5_catalog_runtime_keys_protected")
W5_REF = row("test_vbc_w5_gateway_refusals_no_row_change")
W5_RAW = row("test_vbc_w5_no_raw_path")
W5_OFF = row("test_vbc_w5_activation_off_runtime_refused_health_answers[off]")
W7 = row("test_vbc_w7_each_loop_has_its_database_effect")
W8 = row("test_vbc_w8_restart_after_terminal_stop")
W8B = row("test_vbc_w8b_signal_drains_request_released_in_window")
W9_A0 = row("test_vbc_w9_rollback_after_start_hook[b3.start.a0]")
W9_PORT = row("test_vbc_w9_rollback_port_occupied")
W10 = row("test_vbc_w10_normal_mode_has_no_controlled_path")
W11 = row("test_vbc_w11_controlled_ops_run_as_controlled_role")
W11P = row("test_vbc_w11p_controlled_role_is_read_live")
_W9C = "test_vbc_w9c_failure_after_start_stops_before_unlock"
W9C_FTR = row(f"{_W9C}[ftruncate]")
W9C_PWE = row(f"{_W9C}[pwrite-error]")
W9C_PWS = row(f"{_W9C}[pwrite-short]")
W9C_FSY = row(f"{_W9C}[fsync]")
W9C_SUP = row(f"{_W9C}[supervisor]")
W9C_CTL = row(f"{_W9C}[control]")
_RG1_TRY = ("            supervisor: asyncio.Task[None] | None = None\n"
            "            serving = False\n"
            "            try:\n")
_RG1_WRITE = ("                lock.write({\"lifespan\": lc.voice.lifespan, \"pid\": os.getpid(),\n"
              "                            \"mode\": plan.mode})\n")
_RG1_SUP = ("                supervisor = asyncio.get_running_loop().create_task("
            "_supervise(app, lc))\n")
_RG1_SHORT = ("        if written != len(data):\n"
              "            raise OSError(f\"run-dir lock metadata short write ({written} of"
              " {len(data)} bytes)\")\n")
_RG1_CLEAR = ("            if self._content is None and self._publishing:\n"
              "                os.ftruncate(fd, 0)\n"
              "                os.fsync(fd)\n"
              "            elif self._content is not None:\n")

_GW_EXCEPT = ("        except psycopg.Error as error:\n"
              "            raise GatewayError(error.sqlstate, error.diag.message_primary) from None\n"  # noqa: E501 - exact source text
              "        return value if isinstance(value, dict) else {\"value\": value}\n\n\n"
              "# --------------------------------------------------------------------------- extension")  # noqa: E501 - exact source text
_KEY_LINE = ("        key = RUNTIME_KEYS[gateway[len(GATEWAY_PREFIX):]]"
             "    # KeyError before any I/O\n")
_BODY = "        async def body(handle: Any) -> Any:\n            row = await handle.fetch_one(key"
_CTL_STMT = ("                    sql.Identifier(self._schema), sql.Identifier(gateway)),"
             " (Jsonb(command),))\n")
_CTL_OUT = "                out = await cur.fetchone()\n                await conn.commit()\n"
_LOOPS_RET = ("        return {name: (steps[name], LOOP_CADENCE_S[name])"
              " for name in LOOP_CADENCE_S}\n")


def _vbc_loop_removed(name: str) -> Any:
    return _m(f"W7-loop-removed-{name}", "loops", f"the {name} loop is not started", RTM,
              [(_LOOPS_RET, _LOOPS_RET.replace(" for name in LOOP_CADENCE_S}",
                                               f" for name in LOOP_CADENCE_S if name != {name!r}}}"))],  # noqa: E501
              [f"{W7}[{name}]"], witness=[(f"{W7}[{name}]", F + "1492")])


def _vb1_loop_removed(name: str) -> Any:
    return _m(f"W7-loop-removed-{name}", "loops", f"the VB1 {name} loop is not started", VBR,
              [("        for name in LOOPS:\n            self.tasks[name] = loop.create_task(",
                f"        for name in (n for n in LOOPS if n != {name!r}):\n"
                "            self.tasks[name] = loop.create_task(")],
              [f"{W7}[{name}]"], witness=[(f"{W7}[{name}]", F + "1492")])


MUTANTS: Final = (
    # --- Codex b20e298f: the declared CP-R faults
    _m("CR-bridge-missing", "signals", "no signal bridge: uvicorn's own handle_exit", SRV,
       [("    server.handle_exit = handle_exit  # type: ignore[method-assign]\n", "")],
       # discovery (7ea4f55): uvicorn re-raises the signal, the process is gone (-15) while D3
       # should still be draining: the row's own liveness step 1637
       # (which post-signal step fails first is timing-dependent: 1637 process gone, 1641 the
       # held request answered 500 by the cancelled app); every witness is a post-signal step
       [W8B], witness=[(W8B, F + n) for n in ("1636", "1637", "1641", "1645", "1646", "1647")]),
    _m("CR-supervisor-no-exit", "signals", "the supervisor never sets should_exit", RTM,
       [("    if server is not None:\n        server.should_exit = True\n",
         "    if server is not None:\n        pass                                  # MUTANT\n")],
       [W4_IDLE], witness=[(W4_IDLE, F + "1001"), (W4_IDLE, F + "1003")]),
    _m("CR-m01-refusal-wrapped", "gateways", "an M01 refusal is re-raised as GatewayError", RTM,
       [(_GW_EXCEPT, _GW_EXCEPT.replace(
           "        except psycopg.Error as error:\n"
           "            raise GatewayError(error.sqlstate, error.diag.message_primary) from None\n",
           "        except Exception as error:                    # MUTANT\n"
           "            raise GatewayError(getattr(error, \"sqlstate\", \"XX000\"), str(error))"
           " from None\n"))],
       # discovery (7ea4f55): the W5 refusal rows do not reach the port's transaction (the
       # resolver refuses first; the capability cases use the platform boundary directly), so
       # the in-transaction M01 refusal is the activation one (W5 off, reason_code at 1270)
       [W5_OFF], witness=[(W5_OFF, F + "1270")]),
    _m("CR-m01-resolve-wrapped", "gateways", "the resolver's M01 refusal is re-raised as"
       " GatewayError", RTM,
       [("        context = await self.rt.resolver.resolve(\n",
         "        try:                                              # MUTANT\n"
         "            context = await self.rt.resolver.resolve(\n"),
        ("            correlation_source=CorrelationSource.TRUSTED_INFRASTRUCTURE)\n\n"
         "        async def body(",
         "            correlation_source=CorrelationSource.TRUSTED_INFRASTRUCTURE)\n"
         "        except Exception as error:                        # MUTANT\n"
         "            raise GatewayError(\"XX000\", str(error)) from None\n\n"
         "        async def body(")],
       [f"{W5_REF}[wrong-tenant]"], witness=[(W5_REF, F + "1148")]),
    _m("CR-keyerror-after-resolve", "gateways", "the runtime-key lookup moved after resolve",
       RTM, [(_KEY_LINE, ""), (_BODY, "        key = RUNTIME_KEYS[gateway[len(GATEWAY_PREFIX):]]"
                                      "  # MUTANT\n\n" + _BODY)],
       [W5_RAW], witness=[(W5_RAW, F + "1228")]),
    _m("CR-reconcile-not-linked", "controlled", "the reconcile reaches the body with another"
       " item id (not LINKED)", CTL,
       [(_CTL_STMT, _CTL_STMT.replace(
           "(Jsonb(command),))",
           "(Jsonb({**command, **({\"item_id\": \"00000000-0000-4000-8000-00000000dead\"}"
           " if gateway == \"m05_vbc_reconcile\" else {})}),))"))],
       [W11], witness=[(W11, F + "1946"), (W11, F + "1950")]),
    _m("CR-obligation-touched", "controlled", "the reconcile also updates the VB1 item row",
       CTL, [(_CTL_OUT, "                out = await cur.fetchone()\n"
                        "                if gateway == \"m05_vbc_reconcile\":   # MUTANT\n"
                        "                    await conn.execute(\"RESET ROLE\")\n"
                        # discovery (7ea4f55): a discriminator value violates its CHECK
                        # (23514); the timestamp change is a valid write of the obligation
                        "                    await conn.execute(sql.SQL(\"UPDATE {}.m05_vb_items SET"  # noqa: E501 - exact mutant text
                        " created_at = created_at + interval '1 second'"
                        " WHERE item_id = %s\").format(\n"
                        "                        sql.Identifier(self._schema)),"
                        " (command[\"item_id\"],))\n"
                        "                await conn.commit()\n")],
       [W11], witness=[(W11, F + "1955")]),
    _m("CR-roles-constant", "controlled", "roles records the constant, not the live"
       " current_user", CTL,
       [("                self.roles.append(str(row[0]) if row is not None else \"\")\n",
         "                self.roles.append(CONTROLLED_ROLE)      # MUTANT\n")],
       [W11P], witness=[(W11P, F + "2012")]),
    _m("CR-reply-not-from-ledger", "gateways", "the gateway result loses the stored reply_text",
       RTM, [(_GW_EXCEPT, _GW_EXCEPT.replace(
           "        return value if isinstance(value, dict) else {\"value\": value}\n",
           "        if isinstance(value, dict):                   # MUTANT\n"
           "            value = {k: v for k, v in value.items() if k != \"reply_text\"}\n"
           "        return value if isinstance(value, dict) else {\"value\": value}\n"))],
       [W8], witness=[(W8, F + "1599"), (W8, F + "1614")]),
    # --- v1r4 section 7
    _m("S7-route-stale-token", "route", "the route token is not the rotated credential's", RTM,
       [("token_sha256=hashlib.sha256(voice.token.encode()).hexdigest())",
         "token_sha256=hashlib.sha256((voice.token + \"-stale\").encode()).hexdigest())")],
       [W2], witness=[(W2, F + "930")]),
    _m("S7-kv-hook-before-acquire", "ownership", "b3.start.voice.kv fires before K_V acquire",
       VBR, [("        self.kv = await acquire(self.ops, \"kv\", self._connect_kv, ADMIN_OP_S,"
              " kind=\"kv\",\n                                on_poison=lambda:"
              " request_stop(LEASE_LOST))\n        fire(\"b3.start.voice.kv\", {})\n",
              "        fire(\"b3.start.voice.kv\", {})                 # MUTANT\n"
              "        self.kv = await acquire(self.ops, \"kv\", self._connect_kv, ADMIN_OP_S,"
              " kind=\"kv\",\n                                on_poison=lambda:"
              " request_stop(LEASE_LOST))\n")],
       [W3], witness=[(W3, F + "969"), (W3, F + "970")]),
    _m("S7-fence-skipped", "ownership", "the per-book kv fence is skipped", VBR,
       [("        if not await self._voice.fence():\n            return BookRaw(BookRawKind.GENERIC)\n",  # noqa: E501
         "        if False:                                     # MUTANT\n"
         "            return BookRaw(BookRawKind.GENERIC)\n")],
       [W4_B1], witness=[(W4_B1, F + "1032")]),
    _m("S7-runtime-key-unprotected", "catalog", "runtime keys not activation-protected", CMP,
       [("        protected = protected | VBC_RUNTIME_PROTECTED\n",
         "        protected = protected                       # MUTANT\n")],
       [W5_CAT, W5_OFF], witness=[(W5_CAT, F + "1108"), (W5_OFF, F + "1270")]),
    _m("S7-runtime-key-wrong-capability", "catalog", "runtime keys need the health capability",
       STM, [("    key: (StatementMode.WRITE, RUNTIME_CAPABILITY,",
              "    key: (StatementMode.WRITE, HEALTH_CAPABILITY,")],
       [W5_CAT, f"{W5_REF}[health-only-principal]"],
       witness=[(W5_CAT, F + "1105"), (W5_REF, "DID NOT RAISE")]),
    _m("S7-tenant-not-bound", "catalog", "the port uses the first tenant it saw, not its own",
       RTM, [("                                authorized_tenant_ids=frozenset({self.tenant_id}),\n",  # noqa: E501
              "                                authorized_tenant_ids=frozenset("
              "{_T.setdefault(\"t\", self.tenant_id)}),\n"),
             ("            tenant_hint=self.tenant_id, purpose=PURPOSE,",
              "            tenant_hint=_T[\"t\"], purpose=PURPOSE,")],
       [f"{W5_REF}[wrong-tenant]"], append="\n_T: dict[str, str] = {}   # MUTANT\n",
       witness=[(W5_REF, "DID NOT RAISE")]),
    _m("S7-wrap-not-recovery", "adapter", "RecoveryWorker gets the unwrapped adapter", VBR,
       [("        self.recovery = RecoveryWorker(self.gateways, adapter,",
         "        self.recovery = RecoveryWorker(self.gateways, self.adapter,")],
       [W11], witness=[(W11, F + "1937")]),
    _m("S7-wrap-not-sweepers", "adapter", "Sweepers get the unwrapped adapter", VBR,
       [("        self.sweepers = Sweepers(self.gateways, adapter,",
         "        self.sweepers = Sweepers(self.gateways, self.adapter,")],
       [W11], witness=[(W11, F + "1937")]),
    *(_vbc_loop_removed(n) for n in ("vbc_end", "vbc_idle", "vbc_recovery")),
    *(_vb1_loop_removed(n) for n in ("abandon", "handoff", "recover", "late")),
    _m("S7-ctl-not-owned", "quiesce", "/ctl dropped from the owned names", VBR,
       [("        extra = () if self._extension is None else tuple(",
         "        extra = () if True else tuple(                  # MUTANT")],
       [W10], witness=[(W10, F + "1877")]),
    _m("S7-lock-not-released", "lock", "the run-dir lock is not released", RTM,
       [("        finally:\n            lock.release()\n",
         "        finally:\n            pass                                # MUTANT\n")],
       [W9_A0, W9_PORT], witness=[(W9_A0, F + "1721"), (W9_PORT, F + "1747")]),
    # discovery (7ea4f55): an unreferenced unclosed connection is closed by its finalizer, so
    # "not closed" alone survived; the pooled fault keeps ONE controlled connection for reuse
    _m("S7-ctl-pooled", "controlled", "one controlled connection kept and reused (pooled)",
       CTL, [("            conn = await admin_op_connect(self._endpoint, self._budget,"
              " read_only=False,\n"
              "                                          application_name=self._voice.name("
              "CTL_SUFFIX))\n",
              "            conn = getattr(self, \"_pooled\", None)          # MUTANT\n"
              "            if conn is None or conn.closed:\n"
              "                conn = await admin_op_connect(self._endpoint, self._budget,"
              " read_only=False,\n"
              "                                              application_name=self._voice.name("
              "CTL_SUFFIX))\n"
              "                self._pooled = conn\n"
              "            else:\n"
              "                await conn.rollback()\n"),
             # returned to the pool as a pool would: rolled back (so the server's
             # idle_in_transaction timeout does not end it), kept open
             ("            finally:\n                await conn.close()\n",
              "            except BaseException:\n"
              "                await conn.rollback()           # MUTANT: back to the pool\n"
              "                raise\n")],
       [W11], witness=[(W11, "no /ctl backend")]),
    _m("S7-role-not-set", "controlled", "no SET LOCAL ROLE in the controlled transaction", CTL,
       [("                await conn.execute(sql.SQL(\"SET LOCAL ROLE {}\").format(\n"
         "                    sql.Identifier(CONTROLLED_ROLE)))\n", "")],
       [W11], witness=[(W11, F + "1940")]),
    _m("S7-config-version-bool", "config", "schema_version accepts JSON true", RTM,
       [("        if type(version) is not int or version != 1:",
         "        if not isinstance(version, int) or version != 1:")],
       [W1_TRUE], witness=[(W1_TRUE, F + "875"), (W1_TRUE, F + "876")]),
    _m("S7-config-run-dir-mode", "config", "the run directory accepts group access", RTM,
       [("            or stat.S_IMODE(st.st_mode) != 0o700:",
         "            or stat.S_IMODE(st.st_mode) & 0o007:")],
       [W1_MODE], witness=[(W1_MODE, F + "875"), (W1_MODE, F + "876")]),
    # --- Codex 945bef9e R-G1 (accepted c4e65d20): each fault reverts one part of the fix
    _m("RG1-write-before-try", "rg1", "lock metadata published outside the stop-owning try",
       RTM, [(_RG1_TRY + _RG1_WRITE,
              _RG1_WRITE.replace("                ", "            ", 1)
              .replace("\n                            ", "\n                        ")
              + _RG1_TRY)],
       # the lifecycle stays RUNNING past the failed start: the process ends on the terminal
       # path (worker crash under xdist); credited only by the direct run's fatal line
       [W9C_FTR, W9C_PWE, W9C_FSY], witness=[]),
    _m("RG1-supervisor-before-try", "rg1", "supervisor created outside the stop-owning try",
       RTM, [(_RG1_TRY + _RG1_WRITE, _RG1_SUP.replace("                ", "            ", 1)
              + _RG1_TRY + _RG1_WRITE),
             ("                    lc.request_stop(SIGNAL_REASON)\n" + _RG1_SUP,
              "                    lc.request_stop(SIGNAL_REASON)\n")],
       [W9C_SUP], witness=[]),
    _m("RG1-short-write-unchecked", "rg1", "a short metadata write is not a failure", RTM,
       [(_RG1_SHORT, "")],
       [W9C_PWS], witness=[(W9C_PWS, F + "1842")]),
    _m("RG1-partial-not-cleared", "rg1", "a partial publication is left in the lock on release",
       RTM, [(_RG1_CLEAR, "            if self._content is not None:\n")],
       [W9C_PWS, W9C_FSY], witness=[(W9C_PWS, F + "1852"), (W9C_FSY, F + "1852")]),
)

CONTROL_ROWS: Final = (W5_CAT,)

#: Mutants whose fault ends the PROCESS through the inherited terminal path before pytest can
#: record the row's own failing step (the in-process app's stop runs `os._exit`): the xdist
#: worker crashes. For these only, a crashed run is re-run directly (no xdist, `-s`, stderr
#: kept) and credited KILLED_TERMINAL when stderr carries exactly this fatal line. Reported as
#: its own verdict, never as KILLED. S7-ctl-pooled: the kept `/ctl` connection is an owned
#: backend, so D6 quiescence refuses the stop (W10 pins `/ctl` among the owned names).
TERMINAL_WITNESS: Final = {"S7-ctl-pooled": "fatal: POOL_NOT_QUIESCENT quiesce",
                           # R-G1 reverts (pinned from discovery run 2 at d1c44d3): the start
                           # failure leaves the lifecycle RUNNING with no lifespan stop, so the
                           # later stop cannot drain the pool; green W9c never goes terminal
                           "RG1-write-before-try": "fatal: POOL_NOT_QUIESCENT pool",
                           "RG1-supervisor-before-try": "fatal: POOL_NOT_QUIESCENT pool"}


#: Loaded only into the direct run. A row that uses `capsys` captures the terminal path's
#: `fatal:` line even under `-s`, and `os._exit` drops the capture buffer with the process.
#: Just before `os._exit`, this copies the captured stderr (only when sys.stderr is a capture
#: buffer, so nothing is ever printed twice) verbatim to the real stderr. Behaviour unchanged.
FATAL_REPLAY: Final = '''import os
import sys

_real_exit = os._exit


def _exit(rc):
    try:
        value = getattr(sys.stderr, "getvalue", None)
        if callable(value):
            sys.__stderr__.write("--- captured stderr replayed before os._exit\\n")
            sys.__stderr__.write(value()[-8000:])
            sys.__stderr__.flush()
    finally:
        _real_exit(rc)


os._exit = _exit
'''


def run_direct(src: Path, m: Any, out: Path, pg_bin: str) -> dict[str, Any]:
    plug = out / "cf_direct_plugins"
    plug.mkdir(exist_ok=True)
    (plug / "cf_fatal_replay.py").write_text(FATAL_REPLAY)
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("PYTEST_", "CI_PYTEST_", "HALOFLOW_"))}
    env.update(PYTHONPATH=f"{src}{os.pathsep}{plug}", HALOFLOW_SYNTHETIC_PG_BIN=pg_bin,
               HALOFLOW_TEST_DISPOSABLE_CLUSTER="1", PYTHONDONTWRITEBYTECODE="1")
    base = Path("/tmp/vbct") / ("gd" + cph.hashlib.sha256(str(out).encode()).hexdigest()[:8])
    py = str(out / "venv" / "bin" / "python")
    cmd = [py, "-B", "-P", "-m", "pytest", *m.rows, "-p", "cf_fatal_replay", "-p", "no:xdist",
           "-s", "-q", "-rA",
           "-p", "no:randomly", "-p", "no:cacheprovider", f"--basetemp={base}"]
    # the terminal path (`os._exit`) skips the row's cluster teardown: bounded_run stops what
    # it left on every exit path (normal, crash, timeout) before deleting base, and keeps base
    # (reported) when a stop failed
    rc, stdout, stderr, timed_out, pgid, cleanup = cph.bounded_run(
        cmd, cwd=src.parent, env=env, base=base, pg_bin=pg_bin, timeout=cph.MUTANT_TIMEOUT_S)
    log = out / "direct.log"
    log.write_text(f"command {' '.join(cmd)}\nexit {rc}\ntimed_out {timed_out} after "
                   f"{cph.MUTANT_TIMEOUT_S}s\n{cph.cleanup_line(cleanup)}\n--- stdout\n{stdout}\n"
                   f"--- stderr\n{stderr}")
    return {"exit": rc, "timed_out": timed_out, "pgid": pgid, "cleanup": cleanup,
            "stderr_tail": stderr[-1000:],
            "log_sha256": cph.hashlib.sha256(log.read_bytes()).hexdigest()}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("worktree", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--family", action="append", default=[])
    ap.add_argument("--mutant", action="append", default=[])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--pg-bin", default=os.environ.get("HALOFLOW_SYNTHETIC_PG_BIN", ""))
    a = ap.parse_args(argv)
    chosen = [m for m in MUTANTS if a.all or m.family in a.family or m.mid in a.mutant]
    if not chosen:
        ap.error("no mutant selected (--all, --family or --mutant)")
    assert len({m.mid for m in MUTANTS}) == len(MUTANTS)
    wt: Path = a.worktree.resolve()
    head = subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"], capture_output=True,
                          text=True).stdout.strip()
    status = subprocess.run(["git", "-C", str(wt), "status", "--porcelain"],
                            capture_output=True, text=True).stdout
    a.out.mkdir(parents=True, exist_ok=True)
    if a.dry:
        for m in chosen:
            src = cph.scratch(wt, a.out / "dry")
            cph.apply(src, m)
            for path in {m.path, *(p for p, _, _ in m.also)}:
                compile((src / path).read_text(), path, "exec")
            print("ok", m.mid, flush=True)
        shutil.rmtree(a.out / "dry", ignore_errors=True)
        return 0
    if not a.pg_bin:
        ap.error("HALOFLOW_SYNTHETIC_PG_BIN or --pg-bin is required")
    res: dict[str, Any] = {"head": head, "status": status, "mutants": []}
    ctl_out = a.out / "control"
    ctl_src = cph.scratch(wt, ctl_out)
    rows = tuple(sorted({r for m in chosen for r in m.rows} | set(CONTROL_ROWS)))
    ctl = cph.run_rows(wt, ctl_src, rows, ctl_out, a.python, a.pg_bin)
    res["control"] = ctl
    print("control exit", ctl["exit"], ctl["tail"], flush=True)
    if failed := cph.cleanup_failures(ctl):
        (a.out / "results.json").write_text(json.dumps(res, indent=1))
        print("CLEANUP FAILED (campaign stopped; stop these by hand)", failed, flush=True)
        return int(cph.CLEANUP_FAILED_EXIT)
    ctl_bad = [o["row"] for o in ctl["outcomes"] if o["outcome"] != "PASSED"]
    if ctl["exit"] != 0 or ctl_bad or not str(ctl["origin"]).startswith(str(ctl_src)):
        (a.out / "results.json").write_text(json.dumps(res, indent=1))
        print("CONTROL FAILED", ctl_bad, flush=True)
        return 2
    shutil.rmtree(ctl_src.parent)
    for m in chosen:
        mout = a.out / m.mid
        src = cph.scratch(wt, mout)
        edits = cph.apply(src, m)
        r = cph.run_rows(wt, src, m.rows, mout, a.python, a.pg_bin)
        verdict, hits = cph.verdict_for(m, r, str(r["origin"]).startswith(str(src)))
        direct: dict[str, Any] = {}
        if verdict == "SETUP_ERROR" and m.mid in TERMINAL_WITNESS and any(
                "crashed" in o["message"] for o in r["outcomes"]):
            direct = run_direct(src, m, mout, a.pg_bin)
            line = TERMINAL_WITNESS[m.mid]
            if direct["exit"] == 3 and line in direct["stderr_tail"].splitlines():
                verdict, hits = "KILLED_TERMINAL", [f"direct run exit 3: {line}"]
        res["mutants"].append({
            "direct": direct,
            "mutant": m.mid, "family": m.family, "change": m.change, "path": m.path,
            "edits": [{"old": o, "new": n} for o, n in m.edits], "append": m.append,
            "applied": edits, "rows": list(m.rows), "witness": [list(w) for w in m.witness],
            "verdict": verdict, "witness_hits": hits, **r})
        print(m.mid, verdict, hits[:2], r["tail"], flush=True)
        shutil.rmtree(src.parent)
        (a.out / "results.json").write_text(json.dumps(res, indent=1))
        if failed := cph.cleanup_failures(r, direct):
            print("CLEANUP FAILED (campaign stopped; stop these by hand)", failed, flush=True)
            return int(cph.CLEANUP_FAILED_EXIT)
    lines = ["| Mutant | Family | Change | Verdict | Witness hit | Non-passing rows"
             " (phase, crash frame, message) |", "|---|---|---|---|---|---|"]
    for rec in res["mutants"]:
        fails = "; ".join(f"{o['outcome']} {o['row'].split('::')[-1]} @ {o['crash']} -"
                          f" {o['message'][:100]}" for o in rec["outcomes"]
                          if o["outcome"] != "PASSED")
        lines.append(f"| {rec['mutant']} | {rec['family']} | {rec['change']} | {rec['verdict']}"
                     f" | {'; '.join(rec['witness_hits'])} | {fails.replace('|', '/')} |")
    killed = sum(1 for rec in res["mutants"] if rec["verdict"] in ("KILLED", "KILLED_TERMINAL"))
    terminal = sum(1 for rec in res["mutants"] if rec["verdict"] == "KILLED_TERMINAL")
    lines.append(f"\n{killed}/{len(res['mutants'])} killed ({terminal} KILLED_TERMINAL);"
                 f" control exit {ctl['exit']} at head {head}")
    (a.out / "RESULTS.md").write_text("\n".join(lines) + "\n")
    print(f"{killed}/{len(res['mutants'])} killed", flush=True)
    return 0 if killed == len(res["mutants"]) else 1


if __name__ == "__main__":
    sys.exit(main())
