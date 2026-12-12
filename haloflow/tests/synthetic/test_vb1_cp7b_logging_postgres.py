"""VB1 CP7b logging rows (design section 6) on PostgreSQL 17. SYNTHETIC ONLY. RED BY DESIGN.

Design: claude_vb1-cp7b-design-v1r4-2026-12-11.md (ALIGNED, Codex 81e5e05f) section 6 and 8
("page and logging rows"). Every production name used is in the CP7b test API contract.

Both rows run in an ISOLATED subprocess (`python -I`, explicit environment) so the parent's
logging configuration and any earlier in-process alembic `fileConfig` cannot help or hurt:
the child runs the real installer (provision.init, profile voice), the real voice lifecycle
start, and one served scripted call (POST /synthetic/v1/simulator/voice, book_and_confirm, P1).
Capture is by ONE ancestor handler on the root logger; there is NO re-enable fixture in this
module and the child never writes `Logger.disabled`. The child writes its observations to a
0600 file under the row's tmp_path (never to stdout); the parent asserts.

Row -> design section:
- logging_positive_isolated_subprocess ...... 6 positive: E3 (op_finalized) and E6 (readback)
                                              records of the call present, no E1
                                              (ingress_rejected); forbidden values absent from
                                              every record and the response (token, its sha256,
                                              the runtime repr); no exception channel (exc_info,
                                              exc_text, stack_info; no traceback or "never
                                              retrieved" on stderr); no response body in a
                                              record
- logging_control_fileconfig_disables ........ 6 control: fileConfig(alembic.ini) + the handler
                                              reinstalled WITHOUT re-enable -> the call's
                                              records disappear; the logging state is then
                                              restored (equal snapshot) and records return
Both rows also assert the PARENT's logging state is unchanged by the row.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import b2_support as s
import pytest

pytestmark = pytest.mark.postgres

HERE = Path(__file__).resolve().parent
ALEMBIC_INI = s.HALOFLOW / "alembic.ini"
BOOKING_LOGGER = "haloflow.m05.vb_booking"

CHILD_SOURCE = r'''
"""CP7b logging child (TEST ONLY). argv[1] = JSON {src, here, environ, mode, out, alembic_ini,
app}."""
import asyncio
import json
import logging
import logging.config
import os
import sys

cfg = json.loads(sys.argv[1])
sys.path.insert(0, cfg["here"])
sys.path.insert(0, cfg["src"])          # the worktree source first (python -I ignores PYTHONPATH)

RECORDS = []


class Capture(logging.Handler):
    def emit(self, record):
        RECORDS.append(record)


HANDLER = Capture(level=logging.DEBUG)
ROOT = logging.getLogger()
ROOT.addHandler(HANDLER)
ROOT.setLevel(logging.DEBUG)


def text(record):
    return "\n".join(f"{k}={v!r}" for k, v in sorted(vars(record).items()))


def summary(records):
    return [{"name": r.name, "msg": r.getMessage(), "text": text(r),
             "exc": bool(r.exc_info or r.exc_text or r.stack_info)} for r in records]


def snapshot():
    manager = logging.Logger.manager
    out = {"": [ROOT.level, [id(h) for h in ROOT.handlers], False, True]}
    for name, lg in sorted(manager.loggerDict.items()):
        if isinstance(lg, logging.Logger):
            out[name] = [lg.level, [id(h) for h in lg.handlers], lg.disabled, lg.propagate]
    return out


def saved_state():
    manager = logging.Logger.manager
    loggers = {n: (lg, lg.level, list(lg.handlers), lg.disabled, lg.propagate)
               for n, lg in manager.loggerDict.items() if isinstance(lg, logging.Logger)}
    return ROOT.level, list(ROOT.handlers), loggers


def restore(state):
    level, handlers, loggers = state
    ROOT.setLevel(level)
    ROOT.handlers[:] = handlers
    for _n, (lg, lv, hs, dis, prop) in loggers.items():
        lg.setLevel(lv)
        lg.handlers[:] = hs
        lg.disabled = dis
        lg.propagate = prop


def main():
    from haloflow.synthetic import provision

    env = cfg["environ"]
    r = provision.init(env, attest_flag=True, profile="voice")
    assert r.phase == "ready", r
    import b3b_support as bb
    from haloflow.synthetic.app import create_synthetic_app
    from haloflow.synthetic.lifecycle import SyntheticLifecycle

    out = {"steps": {}}

    async def call(app, tok):
        mark = len(RECORDS)
        resp = await bb.asgi(app, "POST", "/synthetic/v1/simulator/voice",
                             headers=bb.post_headers(tok),
                             body=bb.jbody({"script": "book_and_confirm", "caller": "P1"}))
        return {"status": resp.status, "raw": resp.raw.decode("utf-8", "replace"),
                "label": resp.header(bb.LABEL_HEADER),
                "booking_disabled": logging.getLogger("haloflow.m05.vb_booking").disabled,
                "records": summary(RECORDS[mark:])}

    async def body():
        lc = SyntheticLifecycle(env, application_name=cfg["app"], profile="voice")
        await lc.start()
        try:
            app = create_synthetic_app(lifecycle=lc, bind=bb.BIND)
            tok = await bb.session_token(app)
            out["steps"]["call1"] = await call(app, tok)
            if cfg["mode"] == "control":
                state = saved_state()
                before = snapshot()
                logging.config.fileConfig(cfg["alembic_ini"])
                ROOT.addHandler(HANDLER)              # reinstalled, NO re-enable
                ROOT.setLevel(logging.DEBUG)
                out["steps"]["call2"] = await call(app, tok)
                restore(state)
                # fileConfig may CREATE loggers (alembic, sqlalchemy.engine); compare only the
                # loggers that existed before it, as the parent fixture does.
                after = snapshot()
                out["restored"] = {k: v for k, v in after.items() if k in before} == before
                out["steps"]["call3"] = await call(app, tok)
            out["forbidden"] = {"token": lc.voice.token, "runtime_repr": repr(lc.voice)}
        finally:
            if lc.state == "RUNNING":
                lc.request_stop("TEST")
            if lc.state == "STOPPING":
                out["disposition"] = (await lc.wait_stopped()).disposition

    asyncio.run(body())
    out["all_records"] = summary(RECORDS)
    fd = os.open(cfg["out"], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(out, f)


main()
'''


def _parent_logging_state() -> dict[str, Any]:
    manager = logging.Logger.manager
    root = logging.getLogger()
    out: dict[str, Any] = {"": (root.level, tuple(id(h) for h in root.handlers))}
    for name, lg in list(manager.loggerDict.items()):
        if isinstance(lg, logging.Logger):
            out[name] = (lg.level, tuple(id(h) for h in lg.handlers), lg.disabled, lg.propagate)
    return out


@pytest.fixture(autouse=True)
def _parent_logging_unchanged() -> Iterator[None]:
    """Not a re-enable fixture: it only asserts the row left the parent's logging alone."""
    before = _parent_logging_state()
    yield
    after = _parent_logging_state()
    assert {k: v for k, v in after.items() if k in before} == before


@pytest.fixture
def pg(tmp_path: Path) -> Iterator[s.PgCluster]:
    import shutil

    with s.cluster(tmp_path) as c:
        yield c
    s.reap()
    shutil.rmtree(tmp_path / "pg", ignore_errors=True)


def run_child(pg: s.PgCluster, tmp_path: Path, mode: str) -> tuple[dict[str, Any], str]:
    child = tmp_path / "cp7b_log_child.py"
    child.write_text(CHILD_SOURCE)
    out = tmp_path / "cp7b_log_out.json"
    st_dir = s.state_dir(tmp_path)
    payload = json.dumps({"src": str(s.SRC), "here": str(HERE),
                          "environ": s.environ_for(pg, st_dir), "mode": mode,
                          "out": str(out), "alembic_ini": str(ALEMBIC_INI),
                          "app": f"cp7b-log-{mode}"})
    done = subprocess.run([sys.executable, "-I", str(child), payload],
                          env={"PATH": os.environ.get("PATH", "")}, capture_output=True,
                          text=True, timeout=600, check=False)
    assert done.returncode == 0 and out.exists(), (done.returncode, done.stderr[-3000:])
    return json.loads(out.read_text()), done.stderr


def vb_events(step: dict[str, Any]) -> list[str]:
    loggers = (BOOKING_LOGGER, "haloflow.synthetic.vb_wiring")
    return [r["msg"].split(" ")[1] for r in step["records"]
            if r["name"] in loggers and r["msg"].startswith("vb ")]


def assert_call_ok(step: dict[str, Any]) -> None:
    assert step["status"] == 200, (step["status"], step["raw"][:300])
    assert step["label"] == ["true"]
    assert json.loads(step["raw"]).get("mode") == "SIMULATED"


def test_cp7b_logging_positive_isolated_subprocess(pg: s.PgCluster, tmp_path: Path) -> None:
    """A (6 positive). Real installer + voice start + one call in an isolated child, captured by
    one root handler with no re-enable anywhere."""
    got, stderr = run_child(pg, tmp_path, "positive")
    call = got["steps"]["call1"]
    # step 1: the call itself
    assert_call_ok(call)
    assert call["booking_disabled"] is False
    # step 2: the call's E3 / E6 records are present, and no E1
    events = vb_events(call)
    assert "op_finalized" in events and "readback" in events, events
    assert "ingress_rejected" not in events, events
    # step 3: forbidden values absent from every record of the whole run and the response
    token = got["forbidden"]["token"]
    assert type(token) is str and len(token) >= 32
    forbidden = {"token": token,
                 "token_sha256": hashlib.sha256(token.encode()).hexdigest(),
                 "runtime_repr": got["forbidden"]["runtime_repr"]}
    every = got["all_records"]
    assert every, "no record captured at all"
    for label, value in forbidden.items():
        assert not [r["name"] for r in every if value in r["text"]], label
        assert value not in call["raw"], label
        assert value not in stderr, label
    # step 4: no exception channel and no response body in any record
    assert not [r["name"] for r in every if r["exc"]], "a record carries exc/stack info"
    assert "Traceback" not in stderr and "never retrieved" not in stderr, stderr[-1500:]
    assert not [r["name"] for r in every if call["raw"] in r["text"]], "response body logged"
    assert got.get("disposition") == "drained", got.get("disposition")


def test_cp7b_logging_control_fileconfig_disables(pg: s.PgCluster, tmp_path: Path) -> None:
    """C/A (6 control). In the same kind of child: call 1 is logged; after
    fileConfig(alembic.ini) and the SAME handler reinstalled on the root WITHOUT re-enabling,
    call 2 completes but its vb records disappear (the capture is not vacuous: the positive
    row's records would be lost to an earlier fileConfig); the saved logging state is then
    restored (equal snapshot) and call 3 is logged again."""
    got, _stderr = run_child(pg, tmp_path, "control")
    one, two, three = (got["steps"][k] for k in ("call1", "call2", "call3"))
    assert_call_ok(one)
    assert "op_finalized" in vb_events(one), vb_events(one)
    assert_call_ok(two)
    assert two["booking_disabled"] is True
    assert vb_events(two) == [], vb_events(two)
    assert got["restored"] is True
    assert_call_ok(three)
    assert three["booking_disabled"] is False
    assert "op_finalized" in vb_events(three), vb_events(three)
