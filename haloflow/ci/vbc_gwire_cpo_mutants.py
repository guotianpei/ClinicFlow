"""vbc G-OPS CP-O green mutation campaign (plan v1r3 7 and 9.6; Codex CP-O red v2 acceptance
b64dae00: "planned mutation campaign with clean controls, including the new timing (R1/R2) and
socket authority (R3) fault coverage"). SYNTHETIC ONLY.

usage: python3 ci/vbc_gwire_cpo_mutants.py <worktree> --out <dir> [--family NAME ... |
                                           --mutant ID ... | --all] [--python PATH] [--dry]

The mechanism and the campaign loop are the CP-R runner's (`ci/vbc_gwire_cpr_mutants.py`, which
itself uses the CP-H runner), imported and NOT changed: only its mutant list, control rows and
terminal witnesses are replaced by the CP-O ones below before its `main` runs. Each mutant is a
predeclared exact-text change in a full scratch copy of `haloflow/`; a control run over EVERY
target row, unmutated, must pass first; a mutant is KILLED only when its declared WITNESS
matches (a target row FAILS IN ITS CALL PHASE at the declared test-file frame or message).
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any, Final

_spec = importlib.util.spec_from_file_location(
    "vbc_gwire_cpr_mutants", Path(__file__).with_name("vbc_gwire_cpr_mutants.py"))
assert _spec is not None and _spec.loader is not None
cpr = importlib.util.module_from_spec(_spec)
sys.modules["vbc_gwire_cpr_mutants"] = cpr
_spec.loader.exec_module(cpr)
_m = cpr._m

CONTROL_FILE: Final = "tests/synthetic/test_vbc_control.py"
OPS_FILE: Final = "tests/synthetic/test_vbc_ops_postgres.py"
FC: Final = "test_vbc_control.py:"
FO: Final = "test_vbc_ops_postgres.py:"
CTL: Final = "haloflow/m05/vbc_control.py"
OPS: Final = "haloflow/m05/vbc_ops.py"
RTM: Final = "haloflow/m05/vbc_runtime.py"


def c(name: str) -> str:
    return f"{CONTROL_FILE}::{name}"


def o(name: str) -> str:
    return f"{OPS_FILE}::{name}"


_O2 = "test_cpo_o2_refused_without_effect"
O2_EXTRA = c(f"{_O2}[controlled-arm_a7-extra-key]")
O2_STATUS_EXTRA = c(f"{_O2}[normal-status-extra-key]")
O2_DUP = c(f"{_O2}[controlled-duplicate-key]")
O2_DUP_ARM = c(f"{_O2}[controlled-arm_a7-duplicate-key]")
O2_D0 = c("test_cpo_o2_effectful_after_d0_is_stopping")
O2_DEADLINE = c("test_cpo_o2_size_boundary_and_read_deadline[controlled]")
O1_NONSOCK = c("test_cpo_o1_non_socket_path_refused_and_kept")
O1_OTHER = c("test_cpo_o1_stale_socket_other_owner_injected_kept")
O1_MODE = c("test_cpo_o1_socket_mode_owner_under_permissive_umask")
O1_COMPETE = c("test_cpo_o1_competing_starts_loser_keeps_winner_socket")
O1_STALE = c("test_cpo_o1_stale_lock_and_stale_socket_taken_over")
O6A = c("test_cpo_o6a_idle_stop")
O6B1 = c("test_cpo_o6b1_stop_while_reconcile_held")
O6B3_KILL = c("test_cpo_o6b3_disconnect_keeps_command_and_count[client_sigkill]")
O6B3_CANCEL = c("test_cpo_o6b3_disconnect_keeps_command_and_count[server_cancel]")
O6B4 = c("test_cpo_o6b4_partial_reader_cancelled_at_d2")
O6B5 = c("test_cpo_o6b5_busy_then_stopping_then_idempotent_stop")
O6D_TERMINAL = c("test_cpo_o6d_late_ctl_backend_holds_d6[terminal]")
O6D_LATE = c("test_cpo_o6d_late_ctl_backend_holds_d6[late_completion]")
O6E = c("test_cpo_o6e_armed_wedge_watchdog")
O6F = c("test_cpo_o6f_pre_stop_wedge_stop_timeout")
O6G = c("test_cpo_o6g_sigstop_stop_timeout")
O6I = c("test_cpo_o6i_stop_during_starting_unreachable")
O6K = c("test_cpo_o6k_count_and_slot_released_exactly_once")
O6K2 = c("test_cpo_o6k2_precondition_refusals_release_the_count")
O1_REPLACED = c("test_cpo_o1_replaced_socket_kept_at_close")
_O6H = "test_cpo_o6h_client_edges"
O6H_KV = o(f"{_O6H}[k_v_held_at_probe]")
O6H_DB = o(f"{_O6H}[db_down_at_probe]")
O6H_BACKEND = o(f"{_O6H}[backend_left_at_probe]")
_AUTH = "test_cpo_o6h_client_socket_authority"
AUTH_OTHER = o(f"{_AUTH}[other_owner_injected]")
AUTH_SYMLINK = o(f"{_AUTH}[symlink_to_live_socket]")
AUTH_FILE = o(f"{_AUTH}[regular_file]")
G1R_STALL = o("test_cpo_g1r_stalled_probe_unconfirmed_by_deadline")
G1R_LATE = o("test_cpo_g1r_late_lock_slow_probe_within_75")
DEADLINE_FILE: Final = "tests/m05/test_vbc_ops_stop_deadline.py"
FD: Final = "test_vbc_ops_stop_deadline.py:"
G1D_LATE = f"{DEADLINE_FILE}::test_g1d_late_lock_slow_first_probe_is_unconfirmed"
G1D_EARLY = f"{DEADLINE_FILE}::test_g1d_retry_window_after_early_release_is_bounded"
G1D_RETRY = f"{DEADLINE_FILE}::test_g1d_retry_near_exhaustion_starts_no_late_attempt"

_SHIELD = "            result = await asyncio.shield(admitted)\n"
_CREATE = "        task = asyncio.get_running_loop().create_task(self._run(request))\n"
_REGISTER = "        self.commands.add(task)\n        task.add_done_callback(self._command_done)\n"
_TAKEOVER = "            if not (stat.S_ISSOCK(st.st_mode) and st.st_uid == os.geteuid()):\n"
_START_HOST = "                    host = await _start_host(app, lc, extension, config, plan)\n"
_EARLY = "await _start_host(app, lc, extension, config, plan)  # MUTANT: before RUNNING\n"
_CLIENT_AUTH = "    if not stat.S_ISSOCK(st.st_mode) or st.st_uid != os.geteuid():\n"
_CLIENT_LSTAT = ("    try:\n        st = os.lstat(path)\n    except FileNotFoundError:\n"
                 "        return \"starting_or_wedged\"\n")

MUTANTS: Final = (
    # --- protocol (plan 7: "a control command accepting an extra key")
    _m("CO-extra-key-accepted", "protocol", "a request with an extra key is accepted", CTL,
       [("    if set(obj) != {\"cmd\", *names}:\n",
         "    if not {\"cmd\", *names} <= set(obj):              # MUTANT\n")],
       [O2_EXTRA, O2_STATUS_EXTRA],
       witness=[(O2_EXTRA, FC + "435"), (O2_STATUS_EXTRA, FC + "435")]),
    _m("CO-duplicate-key-accepted", "protocol", "duplicate JSON keys are accepted (last wins)",
       CTL, [("object_pairs_hook=_no_duplicates, ", "")], [O2_DUP, O2_DUP_ARM],
       witness=[(O2_DUP, FC + "435"), (O2_DUP_ARM, FC + "435")]),
    _m("CO-read-deadline-extended", "protocol", "the request line deadline is 4x READ_DEADLINE_S",
       CTL, [("    deadline = time.monotonic() + READ_DEADLINE_S\n",
              "    deadline = time.monotonic() + READ_DEADLINE_S * 4        # MUTANT\n")],
       [O2_DEADLINE], witness=[(O2_DEADLINE, FC + "461")]),
    # --- admission and ownership (plan 7 and v1r3 additions)
    _m("CO-not-counted", "admission", "an effectful command never calls http_enter", CTL,
       [("        if not self.lc.http_enter():\n",
         "        if False:                                        # MUTANT: not counted\n")],
       [O2_D0, O6B1], witness=[(O2_D0, FC + "529"), (O6B1, FC + "581")]),
    _m("CO-busy-unchecked", "admission", "a second effectful command is not refused BUSY", CTL,
       [("        if self.slot is not None:\n            self.lc.http_leave()\n",
         "        if False:                                        # MUTANT\n"
         "            self.lc.http_leave()\n")],
       [O6B5], witness=[(O6B5, FC + "843")]),
    _m("CO-precondition-leaks-count", "admission", "a precondition refusal keeps the count", CTL,
       [("        if refusal is not None:\n            self.lc.http_leave()\n",
         "        if refusal is not None:                          # MUTANT: count kept\n")],
       # discovery d1: O6k alone never meets a refusal (SURVIVED) -> additive O6k2 (A-O6)
       [O6K, O6K2], witness=[(O6K2, FC + "1269")]),
    _m("CO-command-inline", "ownership", "the effectful command runs inline in the connection"
       " task", CTL,
       [(_CREATE, "        task = asyncio.current_task()                    # MUTANT: inline\n"),
        (_SHIELD, "            result = await self._run(request)    # MUTANT: inline\n")],
       [O6B1], witness=[(O6B1, FC + "672")]),
    _m("CO-command-in-voice-tasks", "ownership", "the command task is placed in voice.tasks",
       CTL, [(_REGISTER, _REGISTER + "        self.lc.voice.tasks[f\"ctl-{id(task)}\"] = task"
                         "  # MUTANT\n")],
       [O6B1], witness=[(O6B1, FC + "674")]),
    _m("CO-stop-behind-slot", "ownership", "stop waits for the effect slot", CTL,
       [("        elif request.cmd == \"stop\":\n            self._stop(writer)\n",
         "        elif request.cmd == \"stop\":\n"
         "            while self.slot is not None:                 # MUTANT\n"
         "                await asyncio.sleep(0.05)\n"
         "            self._stop(writer)\n")],
       [O6B1], witness=[(O6B1, FC + "677")]),
    _m("CO-count-in-connection", "ownership", "the count is released when the connection ends,"
       " not in the command's done-callback", CTL,
       [(_SHIELD, "            try:                                         # MUTANT\n"
                  "                result = await asyncio.shield(admitted)\n"
                  "            finally:\n"
                  "                self.lc.http_leave()\n"),
        ("        self.lc.http_leave()\n        self.commands.discard(task)\n",
         "        self.commands.discard(task)                      # MUTANT\n")],
       # discovery d1: client_sigkill passes (the connection task does not end on a peer
       # close while it awaits the command); server_cancel is the discriminating variant
       [O6B3_KILL, O6B3_CANCEL], witness=[(O6B3_CANCEL, FC + "780")]),
    _m("CO-acceptance-not-closed", "ownership", "vbc_control_close does not close acceptance",
       RTM, [("        finally:\n            host.close_acceptance()\n",
              "        finally:\n            pass                                  # MUTANT\n")],
       [O6B4], witness=[(O6B4, FC + "821")]),
    _m("CO-close-task-missing", "ownership", "vbc_control_close is not in voice.tasks", RTM,
       [("        loops[CONTROL_CLOSE_TASK] = (self.control_close, CONTROL_CLOSE_S)\n", "")],
       [O6B1, O6B4], witness=[(O6B1, FC + "674"), (O6B4, FC + "821")]),
    # plan v1r3 7: "owned_suffixes dropped, killed by O6d" (Codex REVISE cb067711 CPO-G2): D6
    # no longer owns the /ctl backend, so the stop does not wait for it; r3 at d54fdf5: with
    # ops.pending == 0 asserted at :947, the /ctl backend is already gone 0.3 s into D6 (the
    # stop went on and its process ended the deferred connection), the backend assertion :949
    _m("CO-owned-suffix-dropped", "ownership", "the /ctl suffix is not owned at D6", RTM,
       [("OWNED_SUFFIXES: Final = (\"ctl\",)\n",
         "OWNED_SUFFIXES: Final = ()                               # MUTANT\n")],
       [O6D_TERMINAL, O6D_LATE],
       witness=[(O6D_TERMINAL, FC + "949"), (O6D_LATE, FC + "949")]),
    # --- start order (plan 7: "the socket served before RUNNING", "unlinked without the lock")
    _m("CO-served-before-running", "start", "the control host starts before lc.start()", RTM,
       [("            lock.acquire()\n            try:\n                await lc.start()\n",
         "            lock.acquire()\n            _early = " + _EARLY
         + "            try:\n                await lc.start()\n"),
        (_START_HOST, "                    host = _early                        # MUTANT\n")],
       [O6I], witness=[(O6I, FC + "1140")]),
    # discovery d1: a host started before the lock crashed the start (a traceback, not the
    # race), so the plan's "socket unlinked without the lock" is modelled directly: a start
    # refused by the run-dir lock removes the control socket
    _m("CO-refused-start-unlinks-socket", "start", "a start refused by the run-dir lock removes"
       " the control socket (unlinked without the lock)", RTM,
       [("            lock.acquire()\n            try:\n                await lc.start()\n",
         "            try:                                         # MUTANT\n"
         "                lock.acquire()\n"
         "            except BaseException:\n"
         "                with contextlib.suppress(OSError):\n"
         "                    os.unlink(config.run_dir / \"vbc-control.sock\")\n"
         "                raise\n"
         "            try:\n                await lc.start()\n")],
       [O1_COMPETE], witness=[(O1_COMPETE, FC + n) for n in ("359", "365", "366")]),
    # --- R3 socket authority, server side
    _m("R3-socket-mode-unpinned", "authority", "umask 022 at bind and no mode check", CTL,
       [("        old = os.umask(SOCKET_UMASK)\n",
         "        old = os.umask(0o022)                            # MUTANT\n"),
        ("                    and stat.S_IMODE(st.st_mode) == 0o600):\n",
         "                    ):                                   # MUTANT\n")],
       [O1_MODE], witness=[(O1_MODE, "vbc_cpo_support.py:358")]),
    _m("R3-takeover-any-owner", "authority", "a stale socket of another uid is unlinked", CTL,
       [(_TAKEOVER, "            if not stat.S_ISSOCK(st.st_mode):               # MUTANT\n")],
       [O1_OTHER], witness=[(O1_OTHER, FC + "321")]),
    _m("R3-takeover-non-socket", "authority", "an existing non-socket path is unlinked", CTL,
       [(_TAKEOVER, "            if not st.st_uid == os.geteuid():               # MUTANT\n")],
       [O1_NONSOCK], witness=[(O1_NONSOCK, FC + "180")]),
    _m("R3-unlink-any-inode", "authority", "close unlinks the socket path whatever its inode",
       CTL, [("            if stat.S_ISSOCK(st.st_mode) and st.st_ino == inode:\n",
              "            if stat.S_ISSOCK(st.st_mode):                    # MUTANT\n")],
       # discovery d1: SURVIVED the frozen rows -> additive O1 replaced-socket row (A-O6)
       [O1_REPLACED, O1_COMPETE, O1_STALE, O6A],
       witness=[(O1_REPLACED, FC + "1294")]),
    # --- R3 socket authority, client side
    _m("R3-client-owner-unchecked", "authority", "the client connects to another uid's socket",
       OPS, [(_CLIENT_AUTH, "    if not stat.S_ISSOCK(st.st_mode):                   # MUTANT\n")],
       [AUTH_OTHER], witness=[(AUTH_OTHER, FO + "536")]),
    _m("R3-client-follows-symlink", "authority", "the client examines the path with os.stat",
       OPS, [(_CLIENT_LSTAT, _CLIENT_LSTAT.replace("os.lstat(path)", "os.stat(path)  # MUTANT"))],
       [AUTH_SYMLINK, AUTH_FILE], witness=[(AUTH_SYMLINK, FO + "536")]),
    # --- stop outcome (plan 7: "stop reporting STOPPED without the K_V probe")
    _m("CO-stopped-without-probe", "stop", "STOPPED reported without the K_V/backend probes",
       OPS, [("    failed = _probe(environ, lifespan,\n",
              "    failed = [] if True else _probe(environ, lifespan,  # MUTANT\n")],
       [O6H_KV, O6H_DB, O6H_BACKEND],
       witness=[(r, FO + "446") for r in (O6H_KV, O6H_DB, O6H_BACKEND)]),
    # --- G1 (Codex REVISE cb067711 CPO-G1): one absolute probe budget
    _m("G1-probe-join-unbounded", "stop", "the caller waits for the probe worker without the"
       " budget", OPS,
       [("    worker.join(max(0.0, deadline - time.monotonic()))\n",
         "    worker.join()                                          # MUTANT\n")],
       [G1R_STALL, G1R_LATE],
       witness=[(G1R_STALL, FO + "838"), (G1R_LATE, FO + "894")]),
    _m("G1-late-success-accepted", "stop", "a confirmation completed after the budget is"
       " STOPPED", OPS,
       [("    if not failed and time.monotonic() > deadline:\n"
         "        return [\"probe_deadline\"]\n", "")],
       [G1D_LATE, G1D_EARLY],
       witness=[(G1D_LATE, FD + "151"), (G1D_EARLY, FD + "187")]),
    _m("G1-attempt-without-budget", "stop", "a probe attempt starts with any budget left", OPS,
       [("PROBE_MIN_ATTEMPT_S: Final = 2.0\n", "PROBE_MIN_ATTEMPT_S: Final = 0.0\n")],
       # r3 at d54fdf5: without the rule an attempt starts at 73.48 with 0.52 s left; in this
       # model it happens to finish at 73.52 (STOPPED), so the row fails at its result
       # assertion :169 before the no-late-attempt assertion :172
       [G1D_RETRY], witness=[(G1D_RETRY, FD + "169")]),
    # --- R1 timing: the stop reply must leave before a wedge (O6e)
    _m("R1-stop-reply-deferred", "timing", "the stop reply goes through transport.write only",
       CTL, [("        _write_now(writer, _line({\"stopping\": True}))\n",
              "        writer.write(_line({\"stopping\": True}))        # MUTANT\n")],
       [O6E], witness=[(O6E, FC + "1034")]),
    # --- R2 timing: the 63 s lock wait (O6f, O6g)
    _m("R2-lock-wait-62", "timing", "STOP_TIMEOUT at start + 62 s", OPS,
       [("LOCK_WAIT_S: Final = 63.0", "LOCK_WAIT_S: Final = 62.0")], [O6F, O6G],
       witness=[(r, "vbc_cpo_support.py:268") for r in (O6F, O6G)]),
    _m("R2-lock-wait-64", "timing", "STOP_TIMEOUT at start + 64 s", OPS,
       [("LOCK_WAIT_S: Final = 63.0", "LOCK_WAIT_S: Final = 64.0")], [O6F, O6G],
       witness=[(r, "vbc_cpo_support.py:268") for r in (O6F, O6G)]),
)

CONTROL_ROWS: Final = (O6A,)
TERMINAL_WITNESS: Final[dict[str, str]] = {}


def main(argv: list[str] | None = None) -> int:
    # the CP-R loop reads these module globals; replaced before its main runs
    vars(cpr).update(MUTANTS=MUTANTS, CONTROL_ROWS=CONTROL_ROWS,
                     TERMINAL_WITNESS=TERMINAL_WITNESS)
    rc: Any = cpr.main(argv)
    return int(rc)


if __name__ == "__main__":
    sys.exit(main())
