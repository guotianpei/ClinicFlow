"""`python -m haloflow.m05.vbc_ops` - the vbc operator CLI (plan v1r3 section 6). SYNTHETIC ONLY.

CP-H allocation (Codex ALIGN 2dab45a3 item 3, frozen at 0db11fb): the `health` subcommand and its
exit contract. The socket subcommands (status, stop, arm-a7, arm-a6b --call-id,
release-attribution, reconcile --op-id --probe-record-id) are CP-O: at CP-O red they are the
SKELETON below (`NotImplementedError("VBC CP-O skeleton")`); the stop client contract is plan
v1r3 section 1.4 (one monotonic deadline; exits NOT_RUNNING 0, STOPPED 0, STOP_TIMEOUT 4,
STOPPED_UNCONFIRMED 5, UNREACHABLE 6; vbc_ops never sends a signal).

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
import json
import re
import sys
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
SKELETON: Final = "VBC CP-O skeleton"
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


def socket_command(sub: str, args: Sequence[str], environ: Mapping[str, str]) -> int:
    """One socket subcommand (CP-O)."""
    raise NotImplementedError(SKELETON)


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
