# vbc_serve operator runbook (connected booking, synthetic)

SYNTHETIC ONLY. This runbook covers the local `vbc_serve` process of connected booking P1a: start,
health, status, the operator stop and what to do when a stop does not finish. It does not cover
production, real patient data or a live telephony account.

Governing: plan `claude_vbc-gwire-gops-plan-v1r3-2026-12-24.md` sections 1.4 (stop protocol), 6
(operator surface) and 7 (O7). Code: `haloflow.m05.vbc_serve`, `haloflow.m05.vbc_ops`,
`haloflow.m05.vbc_control`.

## How this file is tested

Every fenced block tagged `vbc-exec` is run, in document order, by
`tests/synthetic/test_vbc_ops_postgres.py::test_cpo_o7_runbook_exec_blocks` with
`bash -euo pipefail`, from `haloflow/`, on a synthetic voice-vbc install. Blocks tagged
`vbc-manual` are steps for a person; the test never runs them.

## Environment

Run every command from `haloflow/`. The environment must hold the synthetic install's variables
(`HALOFLOW_SYNTHETIC_ADMIN_DSN`, `HALOFLOW_SYNTHETIC_STATE`, `HALOFLOW_SYNTHETIC_DISPOSABLE`) and
the vbc variables:

| Variable | Meaning |
|---|---|
| `VBC_VAPI_HMAC_SECRET` | the webhook signing secret (never logged) |
| `VBC_VAPI_ORG_ID` | the provider organisation id (lower-case UUID) |
| `VBC_ASSISTANT_FILE` | absolute path of the assistant file |
| `VBC_DISPLAY_MAP` | absolute path of the display map |
| `VBC_RUN_DIR` | absolute path of a directory owned by you with mode 0700: it holds the lock `vbc_serve.lock` and the control socket `vbc-control.sock` |
| `VBC_PYTHON` | the haloflow environment's interpreter, e.g. `.venv/bin/python` (default `python`, which is right only inside the activated environment; a `python` without the project packages fails with `ModuleNotFoundError`) |

`python -P` keeps the current directory off `sys.path` (from `haloflow/`, the `alembic/`
directory would otherwise shadow the alembic package).

## 1. Health before start

The health check reads the database only. Exit 0: every count is 0. Exit 3: something needs a
look (an ENDING call or a recovery row older than 10 minutes). Exit 2: refused or unreachable.

```vbc-exec
PY="${VBC_PYTHON:-python}"
"$PY" -P -m haloflow.m05.vbc_ops health
```

## 2. Start

`vbc_serve` binds 127.0.0.1 only. It takes the run-dir lock, starts the lifecycle and, once it
is RUNNING, opens the control socket (mode 0600). The block starts it in the background with its
output in the run directory, then polls `vbc_ops status` until it answers. A new poll starts
only while less than 180 s have elapsed (shell `SECONDS`), so the block gives up at most one
status call (8 s: connect 2, send 1, reply 5) after 180 s.

```vbc-exec
PY="${VBC_PYTHON:-python}"
PORT="${VBC_PORT:-$("$PY" -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')}"
nohup "$PY" -P -m haloflow.m05.vbc_serve --port "$PORT" > "$VBC_RUN_DIR/vbc_serve.out" 2>&1 < /dev/null &
GIVE_UP=$((SECONDS + 180))
while [ "$SECONDS" -lt "$GIVE_UP" ]; do
  if "$PY" -P -m haloflow.m05.vbc_ops status > /dev/null 2>&1; then
    exit 0
  fi
  sleep 0.5
done
echo "vbc_serve did not answer status within 180 s" >&2
tail -n 40 "$VBC_RUN_DIR/vbc_serve.out" >&2
exit 1
```

While the server starts, `vbc_ops status` and `vbc_ops stop` answer UNREACHABLE (exit 6, detail
`starting_or_wedged`): the lock is held but the socket does not exist yet. Wait and retry.

## 3. Status and health while running

```vbc-exec
PY="${VBC_PYTHON:-python}"
"$PY" -P -m haloflow.m05.vbc_ops status
"$PY" -P -m haloflow.m05.vbc_ops health
```

`status` prints `{"lifespan": ..., "mode": "normal", "state": "RUNNING"}`.

## 4. Operator stop

`vbc_ops stop` asks the server to stop over the control socket and waits for the run-dir lock to
be released, then checks the database: the voice lease can be taken and no backend of this
lifespan remains. It never sends a signal.

```vbc-exec
PY="${VBC_PYTHON:-python}"
"$PY" -P -m haloflow.m05.vbc_ops stop
```

Outcomes (one JSON line `{"result", "reply", "detail", "elapsed_s"}`):

| result | exit | meaning | what to do |
|---|---|---|---|
| `NOT_RUNNING` | 0 | the lock was free: nothing to stop | nothing |
| `STOPPED` | 0 | the server stopped and both database checks passed | nothing |
| `STOP_TIMEOUT` | 4 | the lock was still held 63 s after the request | section 5 |
| `STOPPED_UNCONFIRMED` | 5 | the server stopped, but the database could not be checked or a check failed (`detail`; `probe_deadline` = the checks did not finish within the 75 s bound) | run `vbc_ops health`; if the database is reachable, run `vbc_ops stop` again after a minute (it answers `NOT_RUNNING` and does not repeat the checks), then check that no `vbc-serve/v<lifespan>` backend is left |
| `UNREACHABLE` | 6 | the socket is missing (`starting_or_wedged`), not a socket you own, or connect/send failed; nothing was sent | if the server is still starting, wait and retry; otherwise section 5 |

The server's own last line is `vbc_serve: stopped: drained RUNTIME_STOPPED OPERATOR_STOP`
(exit 0) after an operator stop. `fatal: ...` with exit 3 means the stop did not finish in time
and the process ended itself; the next start takes over.

## 5. When a stop does not finish (manual escalation)

`STOP_TIMEOUT` with reply `none` means the request was probably never processed: the process is
blocked or suspended. Nothing exits on its own in that case. Find the process (the lock content
names its pid), then:

```vbc-manual
cat "$VBC_RUN_DIR/vbc_serve.lock"            # {"lifespan": ..., "mode": ..., "pid": N}
ps -o pid,stat,etime,command -p N            # stat T = suspended (SIGSTOP)
kill -CONT N                                 # a suspended process resumes and processes the stop
"${VBC_PYTHON:-python}" -P -m haloflow.m05.vbc_ops stop   # again; expect STOPPED within 75 s
kill -TERM N                                 # if still running: the signal requests a stop
kill -KILL N                                 # last resort, if it has not exited 60 s later
```

After `kill -KILL` the lock content and the socket file stay behind. The next start takes both
over (it holds the lock, then replaces a socket file you own). Open booking operations of the
killed lifespan are resolved by the recovery sweep of the next start; check `vbc_ops health`
afterwards.

## 6. Detaching the provider

Before stopping for longer than a few minutes, stop the provider sending calls to this server.
This is done in the provider's dashboard, not by a command here.

```vbc-manual
1. In the provider dashboard, open the assistant named in VBC_ASSISTANT_FILE.
2. Remove (or point elsewhere) its server URL, then save.
3. Place one test call: it must not reach vbc_serve (no new line in vbc_serve.out).
4. Stop vbc_serve (section 4).
```
