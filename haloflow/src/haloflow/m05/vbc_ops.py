"""`python -m haloflow.m05.vbc_ops` - the vbc operator CLI (plan v1r3 section 6). SYNTHETIC ONLY.

CP-H allocation (Codex ALIGN 2dab45a3 item 3, frozen at 0db11fb): the `health` subcommand and its
exit contract. The socket subcommands (status, stop, arm-a7, arm-a6b --call-id,
release-attribution, reconcile --op-id --probe-record-id) are CP-O (contract frozen by the CP-O
red tests, Codex ACCEPT b64dae00 at 26c386c); the stop client contract is plan v1r3 section 1.4
(one monotonic deadline; exits NOT_RUNNING 0, STOPPED 0, STOP_TIMEOUT 4, STOPPED_UNCONFIRMED 5,
UNREACHABLE 6; vbc_ops never sends a signal). Green details: a missing or relative VBC_RUN_DIR
is `{"error":"CONFIG_INVALID","detail":["VBC_RUN_DIR"]}`, exit 2, nothing sent; the probes are
retried within PROBE_WINDOW_S (bounded by the 75 s deadline) because a backend's exit after its
client closed is asynchronous; that budget is absolute over connection, statements and retries
(Codex CPO-G1): confirmation that does not finish by min(start + 74, lock-free + 12) is
STOPPED_UNCONFIRMED (5) with detail `probe_deadline`, never a late STOPPED, and no attempt
starts with less than PROBE_MIN_ATTEMPT_S left; a reply line that is not JSON is UNREACHABLE
`reply_malformed` (stop: reply "malformed").

Socket subcommands (CP-O green contract; VBC_RUN_DIR names the run dir, its lock and socket):
- Request mapping: status -> `{"cmd":"status"}`; stop -> `{"cmd":"stop"}`; arm-a7 ->
  `{"cmd":"arm_a7"}`; arm-a6b --call-id X -> `{"cmd":"arm_a6b","call_id":X}`;
  release-attribution -> `{"cmd":"release","latch":"attribution_hold"}`; reconcile --op-id X
  --probe-record-id Y -> `{"cmd":"reconcile","op_id":X,"probe_record_id":Y}`. Wrong arguments:
  `{"error":"USAGE",...}`, exit 2, nothing sent.
- Every subcommand except stop: lock free at entry -> `{"error":"NOT_RUNNING","detail":[]}`, exit
  2, nothing sent; socket missing or not a uid-owned socket (`os.lstat`: a symlink, a regular
  file or another uid's socket is refused without connecting), connect (CONNECT_S), send (SEND_S),
  or no complete reply line within REPLY_S -> `{"error":"UNREACHABLE","detail":[<phase>]}`, exit
  6 (detail `starting_or_wedged` when the lock is held and the socket is missing). The reply
  bound is REPLY_S for status and COMMAND_REPLY_S for the effectful subcommands (a reconcile is
  held across a stop for up to D3 + T_HTTP). Otherwise the server's reply line is printed
  unchanged: exit 0, or 2 when it is `{"error": ...}`.
- stop: ONE JSON line `{"result": R, "reply": P, "detail": [...], "elapsed_s": <float>}`, R in
  NOT_RUNNING (0), STOPPED (0), STOP_TIMEOUT (4), STOPPED_UNCONFIRMED (5), UNREACHABLE (6); P is
  `null` when nothing was sent, else "stopping", "none", "eof" or "malformed"; `elapsed_s` is
  the client's own monotonic time from its start to the result. With the lock held, a socket
  path that is missing or not the effective uid's AF_UNIX socket (`os.lstat`: a symlink, a
  regular file or another uid's socket) is UNREACHABLE (6) with reply `null`, nothing sent and
  the object left in place. The probes use
  HALOFLOW_SYNTHETIC_ADMIN_DSN and the lifespan read from the lock content at entry.

`health`:
1. Configuration first, with NO I/O: HALOFLOW_SYNTHETIC_ADMIN_DSN, HALOFLOW_SYNTHETIC_STATE,
   HALOFLOW_SYNTHETIC_DISPOSABLE and VBC_VAPI_ORG_ID must be present and non-empty (otherwise
   CONFIG_INVALID naming them); VBC_VAPI_ORG_ID must be a 36-character id; then the B3a A0 rules.
2. Its own SyntheticRuntime, application_name `vbc-ops`: the recorded state must be a ready
   voice-vbc install; reservation, the shared install lease, A1 attestation of the seal (any
   sealed divergence, including the activation records, is STATE_DIVERGED); then the runtime pool
   and ONE READ call of `m05.voice.vbc.health` for (vapi, VBC_VAPI_ORG_ID, the synthetic clinic,
   now = this process's UTC clock). It never writes the runtime marker.
3. Output: ONE JSON line. The health value, or `{"error": <code>, "detail": [...]}`. Exit 0 when
   every count is 0, 3 (STOP ADVISED) when any count is > 0, 2 when refused, misconfigured,
   malformed or unreachable.
"""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
import re
import socket
import stat
import sys
import threading
import time
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Final

EXIT_CLEAN: Final = 0
EXIT_REFUSED: Final = 2
EXIT_ADVISED: Final = 3
APPLICATION_NAME: Final = "vbc-ops"
REQUIRED_ENV: Final = ("HALOFLOW_SYNTHETIC_ADMIN_DSN", "HALOFLOW_SYNTHETIC_STATE",
                       "HALOFLOW_SYNTHETIC_DISPOSABLE", "VBC_VAPI_ORG_ID")
COUNT_KEYS: Final = ("ending_aged", "ending_since_unknown", "recovery_pending_aged")
HEALTH_KEYS: Final = frozenset((*COUNT_KEYS, "threshold_s", "as_of"))
THRESHOLD_S: Final = 600
SYN_VBC_OPS_WORKLOAD: Final = "00000000-0000-4000-8000-00000005b0c2"
_ORG_ID: Final = re.compile(r"[0-9a-f-]{36}")

# CP-O socket client (plan v1r3 section 1.4)
SOCKET_NAME: Final = "vbc-control.sock"          # vbc_control.SOCKET_NAME
LOCK_NAME: Final = "vbc_serve.lock"              # vbc_runtime.LOCK_NAME
SOCKET_SUBCOMMANDS: Final = ("status", "stop", "arm-a7", "arm-a6b", "release-attribution",
                             "reconcile")
CONNECT_S: Final = 2.0
SEND_S: Final = 1.0
REPLY_S: Final = 5.0
COMMAND_REPLY_S: Final = 30.0
LOCK_WAIT_S: Final = 63.0          # start + 63 s: STOP_TIMEOUT (probes not run)
STOP_DEADLINE_S: Final = 75.0      # the overall bound of the success path, probes included
PROBE_CONNECT_S: Final = 5
PROBE_STATEMENT_S: Final = 2
EXIT_NOT_RUNNING: Final = 0
EXIT_STOPPED: Final = 0
EXIT_STOP_TIMEOUT: Final = 4
EXIT_STOPPED_UNCONFIRMED: Final = 5
EXIT_UNREACHABLE: Final = 6


_ARG_SPEC: Final = {"status": (), "stop": (), "arm-a7": (), "arm-a6b": ("--call-id",),
                    "release-attribution": (), "reconcile": ("--op-id", "--probe-record-id")}
_EFFECTFUL: Final = frozenset({"arm-a7", "arm-a6b", "release-attribution", "reconcile"})
_COMMAND: Final = {"status": "status", "stop": "stop", "arm-a7": "arm_a7", "arm-a6b": "arm_a6b",
                   "release-attribution": "release", "reconcile": "reconcile"}
#: the lock poll of the stop client's lock wait, and the probes' retry (pacing only)
_POLL_S: Final = 0.02
_PROBE_RETRY_S: Final = 0.2
#: no probe attempt starts with less of the budget left (libpq's smallest connect
#: timeout is 2 s); the budget then ends with `probe_deadline`
PROBE_MIN_ATTEMPT_S: Final = 2.0
#: the probes' share of the 75 s bound (plan 1.4: 12 s)
PROBE_WINDOW_S: Final = 12.0
#: the application name prefix of every vbc_serve backend (vbc_runtime.APP_NAME)
SERVE_APP: Final = "vbc-serve"


def _request(sub: str, values: Mapping[str, str]) -> dict[str, str]:
    """The request mapping of the module docstring."""
    out = {"cmd": _COMMAND[sub]}
    if sub == "arm-a6b":
        out["call_id"] = values["--call-id"]
    elif sub == "release-attribution":
        out["latch"] = "attribution_hold"
    elif sub == "reconcile":
        out["op_id"] = values["--op-id"]
        out["probe_record_id"] = values["--probe-record-id"]
    return out


def _parse_args(sub: str, args: Sequence[str]) -> dict[str, str] | None:
    names = _ARG_SPEC[sub]
    if len(args) != 2 * len(names):
        return None
    values: dict[str, str] = {}
    for i in range(0, len(args), 2):
        name, value = args[i], args[i + 1]
        if name not in names or name in values or not value:
            return None
        values[name] = value
    return values


class _Lock:
    """The run-dir lock as seen by a client: held or free (`flock LOCK_SH|LOCK_NB`), and the
    lifespan named by its content."""

    def __init__(self, run_dir: str) -> None:
        self.path = os.path.join(run_dir, LOCK_NAME)

    def held(self) -> bool:
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return False
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        finally:
            os.close(fd)        # closing the descriptor releases a lock we took
        return False

    def lifespan(self) -> str | None:
        try:
            with open(self.path, "rb") as fh:
                content = json.loads(fh.read(65536).decode() or "null")
        except (OSError, ValueError):
            return None
        value = content.get("lifespan") if isinstance(content, dict) else None
        return value if isinstance(value, str) and value else None


def _socket_refusal(path: str) -> str | None:
    """None when `path` is the effective uid's AF_UNIX socket, else the refusal detail. It is
    examined with `os.lstat`, so a symlink, a regular file or another uid's socket is refused
    without connecting."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return "starting_or_wedged"
    except OSError:
        return "socket_unreadable"
    if not stat.S_ISSOCK(st.st_mode) or st.st_uid != os.geteuid():
        return "socket_not_owned"
    return None


def _exchange(path: str, line: bytes, reply_s: float) -> tuple[str, bytes | None]:
    """connect (CONNECT_S), send (SEND_S), then one reply line within `reply_s`. Returns
    (phase, line): "connect" / "send" on failure; "reply" with the line (without its newline);
    "eof" (closed before a newline) or "none" (no line in time)."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sk:
        sk.settimeout(CONNECT_S)
        try:
            sk.connect(path)
        except OSError:
            return "connect", None
        sk.settimeout(SEND_S)
        try:
            sk.sendall(line)
        except OSError:
            return "send", None
        deadline = time.monotonic() + reply_s
        buf = b""
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                return "none", None
            sk.settimeout(left)
            try:
                chunk = sk.recv(4096)
            except TimeoutError:
                return "none", None
            except OSError:
                return "eof", None
            if not chunk:
                return "eof", None
            buf += chunk
            end = buf.find(b"\n")
            if end >= 0:
                return "reply", buf[:end]


def _probe_attempts(endpoint: Any, prefix: str, deadline: float, box: dict[str, Any]) -> None:
    """The probe attempts of `_probe`, run in its worker thread. Stores each attempt's failures
    in box["last"] and the final ones in box["failed"]. An attempt starts only with at least
    PROBE_MIN_ATTEMPT_S of the budget left (libpq's smallest connect timeout). The per-operation
    timeouts stay PROBE_CONNECT_S / PROBE_STATEMENT_S; they do not bound the total (a stalled
    response is not covered by the server-side statement_timeout), the caller's join does."""
    import psycopg

    from haloflow.synthetic.vb_runtime import K_V_CLASS

    while True:
        left = deadline - time.monotonic()
        if left < PROBE_MIN_ATTEMPT_S:
            box["failed"] = [*box.get("last", []), "probe_deadline"]
            return
        failed: list[str] = []
        try:
            with psycopg.connect(endpoint.conninfo("postgres"), autocommit=True,
                                 connect_timeout=PROBE_CONNECT_S,
                                 options=f"-c statement_timeout={PROBE_STATEMENT_S * 1000}",
                                 application_name=APPLICATION_NAME) as conn:
                row = conn.execute("SELECT oid::int FROM pg_catalog.pg_database"
                                   " WHERE datname = %s", (endpoint.target,)).fetchone()
                if row is None:
                    failed.append("target_unknown")
                else:
                    got = conn.execute(
                        "SELECT pg_catalog.pg_try_advisory_lock(%s::int4, %s::int4)",
                        (K_V_CLASS, row[0])).fetchone()
                    if got is not None and got[0] is True:
                        conn.execute("SELECT pg_catalog.pg_advisory_unlock(%s::int4, %s::int4)",
                                     (K_V_CLASS, row[0]))
                    else:
                        failed.append("k_v_held")
                count = conn.execute(
                    "SELECT count(*)::int FROM pg_catalog.pg_stat_activity"
                    " WHERE starts_with(application_name, %s)", (prefix,)).fetchone()
                if count is None or count[0] != 0:
                    failed.append("backend_left")
        except psycopg.Error:
            failed = ["database_unavailable"]
        box["last"] = failed
        if not failed:
            box["failed"] = []
            return
        if failed == ["database_unavailable"] or time.monotonic() + _PROBE_RETRY_S >= deadline:
            box["failed"] = failed
            return
        time.sleep(_PROBE_RETRY_S)


def _probe(environ: Mapping[str, str], lifespan: str | None, deadline: float) -> list[str]:
    """Plan 1.4 probes on database `postgres` (connect PROBE_CONNECT_S, statement_timeout
    PROBE_STATEMENT_S): K_V can be taken (and is released at once) and no backend whose
    application name starts with `<app>/v<L>` remains. Retried until both pass or the budget
    ends (a backend's exit after its client closed is asynchronous). [] when both pass, else
    the failure details.

    `deadline` is ONE absolute monotonic budget over connection, statements and retries (Codex
    CPO-G1): the attempts run in a daemon worker thread and the caller waits for it only until
    `deadline`. A worker still running then is abandoned (its connection ends with this
    process) and the result is the last failures plus `probe_deadline`; a success that
    completes after `deadline` is `probe_deadline` too - never a late STOPPED."""
    from haloflow.synthetic.dsn import parse_admin_dsn
    from haloflow.synthetic.errors import SyntheticRefused

    if lifespan is None:
        return ["lifespan_unknown"]
    try:
        endpoint = parse_admin_dsn(environ.get("HALOFLOW_SYNTHETIC_ADMIN_DSN", ""), environ)
    except SyntheticRefused:
        return ["database_unavailable"]
    box: dict[str, Any] = {}
    worker = threading.Thread(target=_probe_attempts,
                              args=(endpoint, f"{SERVE_APP}/v{lifespan}", deadline, box),
                              name="vbc-ops-probe", daemon=True)
    worker.start()
    worker.join(max(0.0, deadline - time.monotonic()))
    if worker.is_alive():
        return [*box.get("last", []), "probe_deadline"]
    failed = list(box.get("failed", ["probe_deadline"]))
    if not failed and time.monotonic() > deadline:
        return ["probe_deadline"]
    return failed


def _stop(run_dir: str, environ: Mapping[str, str], start: float) -> int:
    """Plan 1.4: one monotonic deadline from `start` (module docstring)."""
    lock = _Lock(run_dir)

    def done(result: str, reply: str | None, detail: Sequence[str], code: int) -> int:
        _emit({"result": result, "reply": reply, "detail": list(detail),
               # truncated, never rounded up: the report must not exceed the time observed
               # around main (CPO-R2; a rounded 63.039 > 63.0389 failed O6f at 55ec17f)
               "elapsed_s": int((time.monotonic() - start) * 1000) / 1000})
        return code

    if not lock.held():
        return done("NOT_RUNNING", None, [], EXIT_NOT_RUNNING)
    lifespan = lock.lifespan()
    path = os.path.join(run_dir, SOCKET_NAME)
    refused = _socket_refusal(path)
    if refused is not None:
        return done("UNREACHABLE", None, [refused], EXIT_UNREACHABLE)
    phase, data = _exchange(path, b'{"cmd":"stop"}\n', REPLY_S)
    if phase in ("connect", "send"):
        return done("UNREACHABLE", None, [phase], EXIT_UNREACHABLE)
    reply = phase                                        # "none" or "eof"
    if phase == "reply":
        try:
            value = json.loads((data or b"").decode())
        except (UnicodeDecodeError, ValueError):
            value = None
        reply = "stopping" if value == {"stopping": True} else "malformed"
    wait_until = start + LOCK_WAIT_S
    while lock.held():
        if time.monotonic() >= wait_until:
            return done("STOP_TIMEOUT", reply, ["lock_held"], EXIT_STOP_TIMEOUT)
        time.sleep(_POLL_S)
    failed = _probe(environ, lifespan,
                    min(start + STOP_DEADLINE_S - 1.0, time.monotonic() + PROBE_WINDOW_S))
    if failed:
        return done("STOPPED_UNCONFIRMED", reply, failed, EXIT_STOPPED_UNCONFIRMED)
    return done("STOPPED", reply, [], EXIT_STOPPED)


def socket_command(sub: str, args: Sequence[str], environ: Mapping[str, str]) -> int:
    """One socket subcommand (module docstring)."""
    start = time.monotonic()
    values = _parse_args(sub, args)
    if values is None:
        _emit({"error": "USAGE", "detail": [sub, *_ARG_SPEC[sub]]})
        return EXIT_REFUSED
    run_dir = environ.get("VBC_RUN_DIR", "")
    if not run_dir or not os.path.isabs(run_dir):
        _emit({"error": "CONFIG_INVALID", "detail": ["VBC_RUN_DIR"]})
        return EXIT_REFUSED
    if sub == "stop":
        return _stop(run_dir, environ, start)
    if not _Lock(run_dir).held():
        _emit({"error": "NOT_RUNNING", "detail": []})
        return EXIT_REFUSED
    path = os.path.join(run_dir, SOCKET_NAME)
    refused = _socket_refusal(path)
    if refused is not None:
        _emit({"error": "UNREACHABLE", "detail": [refused]})
        return EXIT_UNREACHABLE
    line = json.dumps(_request(sub, values), separators=(",", ":")).encode() + b"\n"
    phase, data = _exchange(path, line, COMMAND_REPLY_S if sub in _EFFECTFUL else REPLY_S)
    if phase != "reply" or data is None:
        _emit({"error": "UNREACHABLE", "detail": [phase]})
        return EXIT_UNREACHABLE
    try:
        text = data.decode()
        value = json.loads(text)
    except (UnicodeDecodeError, ValueError):
        _emit({"error": "UNREACHABLE", "detail": ["reply_malformed"]})
        return EXIT_UNREACHABLE
    sys.stdout.write(text + "\n")                        # the server's line, unchanged
    sys.stdout.flush()
    return EXIT_REFUSED if isinstance(value, dict) and "error" in value else EXIT_CLEAN


class OpsRefused(Exception):
    def __init__(self, code: str, detail: Sequence[str] = ()) -> None:
        super().__init__(code)
        self.code = code
        self.detail = list(detail)


def health_exit(value: Any) -> int:
    """The exit code of one health value: 0 when every count is 0, 3 when any is > 0. A value that
    is not exactly the five-key contract raises ValueError."""
    if not isinstance(value, dict) or set(value) != HEALTH_KEYS:
        raise ValueError("health value shape")
    counts = [value[k] for k in COUNT_KEYS]
    if any(type(c) is not int or c < 0 for c in counts):
        raise ValueError("health count")
    if type(value["threshold_s"]) is not int or value["threshold_s"] != THRESHOLD_S:
        raise ValueError("health threshold")
    return EXIT_ADVISED if any(counts) else EXIT_CLEAN


def check_config(environ: Mapping[str, str]) -> str:
    """No I/O. Returns the org id, or raises OpsRefused."""
    missing = [k for k in REQUIRED_ENV if not environ.get(k)]
    if missing:
        raise OpsRefused("CONFIG_INVALID", missing)
    org = environ["VBC_VAPI_ORG_ID"]
    if not _ORG_ID.fullmatch(org):
        raise OpsRefused("CONFIG_INVALID", ["VBC_VAPI_ORG_ID"])
    from haloflow.synthetic.attest import check_a0
    from haloflow.synthetic.errors import SyntheticRefused

    try:
        check_a0(environ, attest_flag=True)
    except SyntheticRefused as e:
        raise OpsRefused(e.code, e.detail) from None
    return org


async def _health(environ: Mapping[str, str], org: str) -> dict[str, Any]:
    from psycopg.types.json import Jsonb

    from haloflow.m01.context import CorrelationSource, Principal, PrincipalKind, TrustedSource
    from haloflow.m05.vbc_statements import HEALTH_CAPABILITY, HEALTH_KEY
    from haloflow.synthetic import profiles, vb_fixtures
    from haloflow.synthetic.dsn import parse_admin_dsn
    from haloflow.synthetic.errors import SyntheticRefused
    from haloflow.synthetic.provision import check_state, recorded_profile
    from haloflow.synthetic.runtime import SyntheticRuntime
    from haloflow.synthetic.state import StateDir

    try:
        endpoint = parse_admin_dsn(environ["HALOFLOW_SYNTHETIC_ADMIN_DSN"], environ)
        with StateDir(environ["HALOFLOW_SYNTHETIC_STATE"]).locked(wait_s=5.0) as st:
            state = st.read()
        if state is None:
            raise SyntheticRefused("STATE_MISSING")
        check_state(state)
        if state["phase"] != "ready":
            raise SyntheticRefused("STATE_CORRUPT", ("phase_not_ready",))
        profiles.check_request(recorded_profile(state), profiles.VOICE_VBC)
        rt = SyntheticRuntime(endpoint, state, application_name=APPLICATION_NAME,
                              profile=profiles.VOICE_VBC)
        await asyncio.to_thread(rt.read_reservation)
        await asyncio.to_thread(rt.acquire_lease)
        try:
            await asyncio.to_thread(rt.attest)           # A1: the seal, before any pool
            await rt.open_pool()
            tenant_runtime = rt.compose()
            tenant = str(state["tenant_id"])
            caps = frozenset({HEALTH_CAPABILITY})
            context = await tenant_runtime.resolver.resolve(
                principal=Principal(kind=PrincipalKind.WORKLOAD, id=SYN_VBC_OPS_WORKLOAD,
                                    auth_method="synthetic_vbc_ops",
                                    authorized_tenant_ids=frozenset({tenant}),
                                    capabilities=caps),
                tenant_hint=tenant, purpose="operations", capabilities=caps,
                source=TrustedSource.WORKER, execution_id=uuid.uuid4(),
                correlation_id=uuid.uuid4(),
                correlation_source=CorrelationSource.TRUSTED_INFRASTRUCTURE)
            command = {"provider": "vapi", "org_id": org, "clinic_id": vb_fixtures.CLINIC_ID,
                       "now": datetime.now(UTC).isoformat().replace("+00:00", "Z")}

            async def body(handle: Any) -> Any:
                row = await handle.fetch_one(HEALTH_KEY, {"command": Jsonb(command)})
                return None if row is None else row[0]

            value = await tenant_runtime.gateway.with_tenant_transaction(context, body)
        finally:
            await rt.close()
    except SyntheticRefused as e:
        raise OpsRefused(e.code, e.detail) from None
    if not isinstance(value, dict):
        raise OpsRefused("HEALTH_MALFORMED")
    return value


def _emit(obj: Mapping[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, sort_keys=True, default=str) + "\n")
    sys.stdout.flush()


def health(environ: Mapping[str, str]) -> int:
    try:
        org = check_config(environ)
        value = asyncio.run(_health(environ, org))
    except OpsRefused as e:
        _emit({"error": e.code, "detail": e.detail})
        return EXIT_REFUSED
    except Exception as e:  # noqa: BLE001 - unreachable / unexpected: one line, exit 2
        _emit({"error": "HEALTH_UNAVAILABLE", "detail": [type(e).__name__]})
        return EXIT_REFUSED
    try:
        code = health_exit(value)
    except ValueError:
        _emit({"error": "HEALTH_MALFORMED", "detail": []})
        return EXIT_REFUSED
    _emit(value)
    return code


def main(argv: Sequence[str] | None = None, *, environ: Mapping[str, str] | None = None) -> int:
    import os

    args = list(sys.argv[1:] if argv is None else argv)
    env = dict(os.environ) if environ is None else dict(environ)
    if args == ["health"]:
        return health(env)
    if args and args[0] in SOCKET_SUBCOMMANDS:
        return socket_command(args[0], args[1:], env)
    _emit({"error": "USAGE", "detail": ["health"]})
    return EXIT_REFUSED


if __name__ == "__main__":
    raise SystemExit(main())
