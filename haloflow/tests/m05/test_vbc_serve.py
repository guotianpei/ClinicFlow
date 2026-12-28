"""VBC P1a red: the `python -m haloflow.m05.vbc_serve` launch boundary (design v1r3 C1, C4s; Codex
REVISE on 4009923, F1). No listener is opened, no database, no network, no external system:
`plan_launch` is pure, `main` is driven with injected `build` and `serve` spies, and the child
interpreters only plan or are refused before anything is built.

Requirement traceability:
- C1 launch: "started by `python -m haloflow.m05.vbc_serve`, bound to 127.0.0.1 on its own port"
  -> V2 (host always 127.0.0.1, default port 8790), V3 (port option), V4 (no option or variable
  changes the host), V7/V8 (`main` hands exactly that host and port to the server), V10 (the
  `python -m` entry refuses before serving).
- R1 key handling (C1): `VBC_VAPI_HMAC_SECRET` read once at start, UTF-8, never logged or repr'd
  -> V5 (required and non-empty; redacted from repr/str; never in a refusal message or main's
  output; `settings_of` encodes it as UTF-8 for the verifier).
- C4s controlled selection: `build_controlled_test_service` is called only by
  `vbc_serve --controlled-test`, which requires `VBC_CONTROLLED_TEST=1`; the normal builder never
  reaches the staged wrapper -> V2 (normal builder is `vbc_service.build_service`, even with the
  switch set), V6 (gate exact "1"; with it the controlled builder), V7 (main builds with the
  selected plan), V9 (child interpreter: a normal plan and a gated refusal never load
  `vbc_controlled`; control: a controlled plan does).

Rows:
V1  Contract constants and shapes (BIND_HOST, DEFAULT_PORT = VbcSettings defaults, SECRET_ENV,
    CONTROLLED_ENV = vbc_controlled.CONTROLLED_ENV, CONTROLLED_FLAG, EXIT_REFUSED, LaunchPlan
    fields, LaunchRefused is a ValueError, keyword-only main parameters).
    Red: PASSES (constants only).
V2  Normal plan: host 127.0.0.1, port 8790, mode "normal", builder vbc_service.build_service;
    environment decoys (HOST / VBC_HOST / VBC_BIND_HOST = 0.0.0.0, VBC_CONTROLLED_TEST=1 without
    the flag) change nothing.
V3  `--port N` accepted for 1, 8800, 65535 (both spellings); 0, 65536, -1, abc, empty, 8o, 1e3,
    80.5, +80, " 80" refused (LaunchRefused).
V4  `--host 0.0.0.0`, `--host=127.0.0.1`, `--bind`, a positional address, `--controlled` (no
    abbreviation), `--host ::` after a valid port: refused (LaunchRefused).
V5  Secret missing or empty: refused, message names VBC_VAPI_HMAC_SECRET. The secret is not in
    any refusal message; settings_of gives UTF-8 key bytes, host and port of the plan. Redaction
    (v1r19, Codex ab8ad75f F1): neither repr nor str of the plan or of the settings contains the
    key in ANY form (`key_forms`: text, UTF-8 bytes repr, escaped body, hex, ASCII part), so an
    unredacted bytes representation of a non-ASCII key cannot pass; ASCII-key control included.
V5b VbcSettings built directly (UTF-8 and ASCII keys): repr and str never show the key in any form.
    Red: PASSES (VbcSettings exists and already redacts; a production redaction pin).
V6  `--controlled-test` refused (message names VBC_CONTROLLED_TEST) unless the switch is exactly
    "1" (absent, "", "0", "true", "TRUE", "yes", " 1", "1 ", "01"); with "1": mode "controlled",
    builder vbc_controlled.build_controlled_test_service, host 127.0.0.1, port default or given.
V7  main with spies: build called once with the plan, serve called once as
    serve(app, host=..., port=...) exactly, return 0 (normal, --port, controlled). Refusals
    (--host, missing secret, gated controlled, bad port): return 2, neither spy called, one
    "vbc_serve: refused:" line on stderr, no secret in the output.
V8  main defaults: argv from sys.argv[1:], environ from os.environ, and the default serve.
    AMENDED at vbc G-WIRE CP-R red (declared; plan v1r3 section 7 "V8 amendment" and section 5
    "Serving"): the default serve is `uvicorn.Server(uvicorn.Config(app, host="127.0.0.1",
    port=<plan.port>, lifespan="on", timeout_graceful_shutdown=55)).run()`, called once after
    build(plan) (looked up at call time; Config and Server are spies here, so nothing listens;
    uvicorn.run is never called).
V9  Child interpreter import graph: normal plan -> vbc_controlled NOT loaded (vbc_serve and
    vbc_service loaded: not vacuous); `--controlled-test` without the switch -> LaunchRefused and
    vbc_controlled NOT loaded; control: with the switch -> loaded.
V10 `python -m haloflow.m05.vbc_serve` in a child: `--host 0.0.0.0` (secret set) and a missing
    secret each exit 2 with a refusal line and no secret in the output (refused before build or
    serve, so nothing listens).

Red attribution: V1 PASSES (constants only); V5b PASSES (production VbcSettings redaction). Every
other row fails SCAFFOLDING
(`NotImplementedError: VBC skeleton`): in process the skeleton's exception propagates (also
through `pytest.raises(LaunchRefused)`); the child rows report it as
"SCAFFOLDING at red: ... NotImplementedError: VBC skeleton".

Every expected value is written out here, never derived from the code under test.
"""

from __future__ import annotations

import inspect
import json
import os
import subprocess
import sys
from dataclasses import fields
from typing import Any

import pytest

from haloflow.m05 import vbc_serve
from haloflow.m05.vbc_serve import LaunchPlan, LaunchRefused, main, plan_launch, settings_of

SECRET = "vbc-serve-synthetic-secret-Ω"   # synthetic; the Omega makes UTF-8 != ASCII
ENV: dict[str, str] = {"VBC_VAPI_HMAC_SECRET": SECRET}
ENV_CONTROLLED: dict[str, str] = {**ENV, "VBC_CONTROLLED_TEST": "1"}
HOST = "127.0.0.1"
ASCII_SECRET = "vbc-serve-ascii-control-key"   # synthetic ASCII control: bytes repr == text


def key_forms(key: str) -> list[str]:
    """Every textual form in which the key could leak through a representation: the text, the
    UTF-8 bytes' repr (b'...\\xce\\xa9'), the escaped body without the b'' wrapper, the hex form,
    and the longest ASCII-only part of the text."""
    raw = key.encode("utf-8")
    escaped = repr(raw)[2:-1]
    ascii_part = max("".join(c if c.isascii() else "\0" for c in key).split("\0"), key=len)
    return [key, repr(raw), escaped, raw.hex(), ascii_part]


def assert_key_redacted(obj: object, key: str) -> None:
    for text in (repr(obj), str(obj)):
        for form in key_forms(key):
            assert form not in text, (form, text)
PORT = 8790


def _normal_builder() -> Any:
    from haloflow.m05.vbc_service import build_service

    return build_service


def _controlled_builder() -> Any:
    from haloflow.m05.vbc_controlled import build_controlled_test_service

    return build_controlled_test_service


def refused(argv: list[str], environ: dict[str, str]) -> str:
    """plan_launch must refuse with LaunchRefused; the message never carries the secret."""
    with pytest.raises(LaunchRefused) as info:
        plan_launch(argv, environ)
    message = str(info.value)
    assert SECRET not in message, message
    return message


class Spy:
    def __init__(self, result: Any = None) -> None:
        self.calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self.result = result

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.calls.append((args, kwargs))
        return self.result


# --- V1: constants (PASS at red) ---


def test_v1_contract_constants_and_shapes() -> None:
    """V1. PASSES at red (constants and signatures only)."""
    from haloflow.m05.vbc_controlled import CONTROLLED_ENV
    from haloflow.m05.vbc_listener import VbcSettings

    assert vbc_serve.BIND_HOST == HOST
    assert vbc_serve.DEFAULT_PORT == PORT
    defaults = VbcSettings(hmac_secret=b"x")
    assert (defaults.bind_host, defaults.port) == (HOST, PORT)
    assert vbc_serve.SECRET_ENV == "VBC_VAPI_HMAC_SECRET"
    assert vbc_serve.CONTROLLED_ENV == "VBC_CONTROLLED_TEST" == CONTROLLED_ENV
    assert vbc_serve.CONTROLLED_FLAG == "--controlled-test"
    assert vbc_serve.EXIT_REFUSED == 2
    assert [f.name for f in fields(LaunchPlan)] == ["host", "port", "mode", "builder", "secret"]
    assert issubclass(LaunchRefused, ValueError)
    assert not issubclass(LaunchRefused, NotImplementedError)
    assert tuple(inspect.signature(plan_launch).parameters) == ("argv", "environ")
    params = inspect.signature(main).parameters
    assert tuple(params) == ("argv", "environ", "serve", "build")
    assert [params[n].kind for n in ("environ", "serve", "build")] == \
        [inspect.Parameter.KEYWORD_ONLY] * 3
    assert all(params[n].default is None for n in params)


# --- V2: normal plan ---


@pytest.mark.parametrize("decoys", [{}, {"HOST": "0.0.0.0", "VBC_HOST": "0.0.0.0",
                                         "VBC_BIND_HOST": "0.0.0.0", "VBC_PORT": "9999"},
                                    {"VBC_CONTROLLED_TEST": "1"}],
                         ids=["plain", "host-decoys", "switch-without-flag"])
def test_v2_normal_plan_binds_loopback_with_the_normal_builder(decoys: dict[str, str]) -> None:
    """V2 (C1, C4s). SCAFFOLDING at red."""
    plan = plan_launch([], {**ENV, **decoys})
    assert plan.host == HOST, plan
    assert plan.port == PORT, plan
    assert plan.mode == "normal", plan
    assert plan.builder is _normal_builder(), plan
    assert plan.secret == SECRET


# --- V3: port ---


@pytest.mark.parametrize(("argv", "port"), [(["--port", "1"], 1), (["--port", "8800"], 8800),
                                            (["--port=65535"], 65535)])
def test_v3_port_option_accepted_in_range(argv: list[str], port: int) -> None:
    """V3 (C1 "its own port"). SCAFFOLDING at red."""
    plan = plan_launch(argv, ENV)
    assert (plan.host, plan.port, plan.mode) == (HOST, port, "normal"), plan


@pytest.mark.parametrize("value", ["0", "65536", "-1", "abc", "", "8o", "1e3", "80.5", "+80",
                                   " 80"])
def test_v3_invalid_port_refused(value: str) -> None:
    """V3. SCAFFOLDING at red."""
    refused(["--port", value], ENV)
    refused([f"--port={value}"], ENV)


# --- V4: the host cannot be changed ---


@pytest.mark.parametrize("argv", [["--host", "0.0.0.0"], ["--host=127.0.0.1"],
                                  ["--bind", "0.0.0.0"], ["0.0.0.0"], ["--controlled"],
                                  ["--port", "8790", "--host", "::"]],
                         ids=["host", "host-loopback", "bind", "positional", "abbrev",
                              "host-after-port"])
def test_v4_no_option_changes_or_abbreviates(argv: list[str]) -> None:
    """V4 (C1 "bound to 127.0.0.1"). SCAFFOLDING at red."""
    refused(argv, ENV)
    refused(argv, ENV_CONTROLLED)


# --- V5: the secret ---


@pytest.mark.parametrize("environ", [{}, {"VBC_VAPI_HMAC_SECRET": ""},
                                     {"VBC_CONTROLLED_TEST": "1"}],
                         ids=["missing", "empty", "missing-controlled"])
def test_v5_secret_required(environ: dict[str, str]) -> None:
    """V5 (R1). SCAFFOLDING at red."""
    argv = ["--controlled-test"] if environ.get("VBC_CONTROLLED_TEST") else []
    assert "VBC_VAPI_HMAC_SECRET" in refused(argv, environ)


def test_v5_secret_redacted_and_utf8_for_the_verifier() -> None:
    """V5 (R1: never repr'd; UTF-8 key bytes). SCAFFOLDING at red."""
    for plan in (plan_launch([], ENV), plan_launch(["--controlled-test"], ENV_CONTROLLED)):
        assert_key_redacted(plan, SECRET)
        assert plan.secret == SECRET
    plan = plan_launch(["--port", "8801"], ENV)
    settings = settings_of(plan)
    assert settings.hmac_secret == SECRET.encode("utf-8")
    assert settings.hmac_secret == b"vbc-serve-synthetic-secret-\xce\xa9"
    assert (settings.bind_host, settings.port) == (HOST, 8801)
    assert_key_redacted(settings, SECRET)
    # ASCII-key control: the same boundary with a key whose bytes repr equals its text
    ascii_settings = settings_of(plan_launch([], {"VBC_VAPI_HMAC_SECRET": ASCII_SECRET}))
    assert ascii_settings.hmac_secret == ASCII_SECRET.encode("ascii")
    assert_key_redacted(ascii_settings, ASCII_SECRET)


@pytest.mark.parametrize("key", [SECRET, ASCII_SECRET], ids=["utf8", "ascii"])
def test_v5b_vbc_settings_repr_and_str_never_show_the_key(key: str) -> None:
    """V5b (R1, Codex ab8ad75f F1): VbcSettings itself, built directly (no launcher), never shows
    the key bytes in repr or str in any representation: the text, the bytes repr, the escaped
    form, the hex form, or its ASCII part. PASSES at red: VbcSettings exists in vbc_listener and
    already redacts the field (a production redaction pin, not a launcher row)."""
    from haloflow.m05.vbc_listener import VbcSettings

    assert_key_redacted(VbcSettings(hmac_secret=key.encode("utf-8")), key)


# --- V6: controlled-test selection and gate ---


@pytest.mark.parametrize("switch", [None, "", "0", "true", "TRUE", "yes", " 1", "1 ", "01"])
def test_v6_controlled_flag_refused_without_the_exact_switch(switch: str | None) -> None:
    """V6 (C4s). SCAFFOLDING at red."""
    environ = dict(ENV) if switch is None else {**ENV, "VBC_CONTROLLED_TEST": switch}
    assert "VBC_CONTROLLED_TEST" in refused(["--controlled-test"], environ)


@pytest.mark.parametrize(("argv", "port"), [(["--controlled-test"], PORT),
                                            (["--controlled-test", "--port", "8791"], 8791)])
def test_v6_controlled_flag_with_switch_selects_the_controlled_builder(argv: list[str],
                                                                       port: int) -> None:
    """V6 (C4s). SCAFFOLDING at red."""
    plan = plan_launch(argv, ENV_CONTROLLED)
    assert (plan.host, plan.port, plan.mode) == (HOST, port, "controlled"), plan
    assert plan.builder is _controlled_builder(), plan
    assert plan.builder is not _normal_builder()


# --- V7: main with injected build and serve ---


@pytest.mark.parametrize(("argv", "environ", "port", "mode"),
                         [([], ENV, PORT, "normal"), (["--port", "8802"], ENV, 8802, "normal"),
                          (["--controlled-test"], ENV_CONTROLLED, PORT, "controlled")],
                         ids=["normal", "port", "controlled"])
def test_v7_main_builds_the_plan_and_serves_on_loopback(argv: list[str], environ: dict[str, str],
                                                        port: int, mode: str) -> None:
    """V7 (C1, C4s). SCAFFOLDING at red."""
    app = object()
    build, serve = Spy(app), Spy()
    assert main(argv, environ=environ, serve=serve, build=build) == 0
    ((plan,), build_kwargs), = build.calls
    assert build_kwargs == {}, build_kwargs
    assert (plan.host, plan.port, plan.mode) == (HOST, port, mode), plan
    expected = _controlled_builder() if mode == "controlled" else _normal_builder()
    assert plan.builder is expected, plan
    assert serve.calls == [((app,), {"host": HOST, "port": port})], serve.calls


@pytest.mark.parametrize(("argv", "environ"),
                         [(["--host", "0.0.0.0"], ENV), ([], {}),
                          (["--controlled-test"], ENV), (["--port", "0"], ENV)],
                         ids=["host", "no-secret", "gated", "bad-port"])
def test_v7_main_refuses_before_build_and_serve(argv: list[str], environ: dict[str, str],
                                                capsys: pytest.CaptureFixture[str]) -> None:
    """V7. SCAFFOLDING at red."""
    build, serve = Spy(object()), Spy()
    assert main(argv, environ=environ, serve=serve, build=build) == 2
    assert build.calls == [] and serve.calls == []
    out = capsys.readouterr()
    assert out.out == "", out.out
    lines = out.err.splitlines()
    assert len(lines) == 1 and lines[0].startswith("vbc_serve: refused: "), out.err
    assert SECRET not in out.err


# --- V8: main defaults ---


def test_v8_main_defaults_read_argv_environ_and_use_uvicorn(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """V8 (C1), AMENDED at vbc G-WIRE CP-R red (declared; plan v1r3 7 and 5 "Serving").
    uvicorn.Config and uvicorn.Server are replaced by spies: nothing listens. argv and environ
    default to sys.argv[1:] and os.environ; build(plan) runs first, then exactly
    Config(app, host="127.0.0.1", port=8803, lifespan="on", timeout_graceful_shutdown=55),
    Server(config) and one Server.run(), with `handle_exit` replaced on that Server instance
    before run() (the signal bridge, Codex REVISE 9e0fdc8a R-R1; its behaviour is pinned by the
    real-signal rows W3/W6/W8/W8b/W10); uvicorn.run is never called."""
    import uvicorn

    events: list[tuple[str, Any]] = []
    bridged: list[bool] = []

    class ConfigSpy:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            events.append(("config", (args, kwargs)))

    class ServerSpy:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            events.append(("server", (args, kwargs)))

        def run(self, *args: Any, **kwargs: Any) -> None:
            events.append(("run", (args, kwargs)))
            # R-R1 signal bridge: uvicorn's handler replaced ON THE INSTANCE before run()
            bridged.append(callable(vars(self).get("handle_exit")))

    run = Spy()
    monkeypatch.setattr(uvicorn, "Config", ConfigSpy)
    monkeypatch.setattr(uvicorn, "Server", ServerSpy)
    monkeypatch.setattr(uvicorn, "run", run)
    monkeypatch.setattr(sys, "argv", ["vbc_serve", "--port", "8803"])
    monkeypatch.setenv("VBC_VAPI_HMAC_SECRET", SECRET)
    monkeypatch.delenv("VBC_CONTROLLED_TEST", raising=False)
    app = object()

    def build(plan: Any, **kwargs: Any) -> Any:
        events.append(("build", (plan, kwargs)))
        return app

    assert main(build=build) == 0
    assert [kind for kind, _ in events] == ["build", "config", "server", "run"], events
    plan, build_kwargs = events[0][1]
    assert build_kwargs == {}, build_kwargs
    assert (plan.host, plan.port, plan.mode, plan.secret) == (HOST, 8803, "normal", SECRET)
    config_args, config_kwargs = events[1][1]
    assert config_args == (app,), config_args
    assert config_kwargs == {"host": HOST, "port": 8803, "lifespan": "on",
                             "timeout_graceful_shutdown": 55}, config_kwargs
    server_args, server_kwargs = events[2][1]
    assert len(server_args) == 1 and isinstance(server_args[0], ConfigSpy), server_args
    assert server_kwargs == {}, server_kwargs
    assert events[3][1] == ((), {}), events[3]
    assert bridged == [True], bridged
    assert run.calls == [], run.calls


# --- V9: import graph in a child interpreter (S6b pattern) ---


def _child_plan(argv: list[str], environ: dict[str, str]) -> dict[str, Any]:
    code = ("import json, sys\n"
            "from haloflow.m05 import vbc_serve\n"
            "out = {}\n"
            "try:\n"
            f"    plan = vbc_serve.plan_launch({argv!r}, {environ!r})\n"
            "    out['mode'] = plan.mode\n"
            "except Exception as error:\n"
            "    out['error'] = type(error).__name__ + ': ' + str(error)\n"
            "out['loaded'] = sorted(k for k in sys.modules if k.startswith('haloflow.m05.vbc'))\n"
            "print(json.dumps(out))")
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          timeout=120, check=False)
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert isinstance(out, dict)
    if str(out.get("error", "")).startswith("NotImplementedError"):
        pytest.fail(f"SCAFFOLDING at red: plan_launch raised {out['error']}")
    return out


def test_v9_normal_plan_never_loads_vbc_controlled() -> None:
    """V9 (C4s). SCAFFOLDING at red."""
    out = _child_plan([], ENV)
    assert out.get("mode") == "normal", out
    assert {"haloflow.m05.vbc_serve", "haloflow.m05.vbc_service"} <= set(out["loaded"]), out
    assert "haloflow.m05.vbc_controlled" not in out["loaded"], out


def test_v9_gated_refusal_happens_before_vbc_controlled_is_imported() -> None:
    """V9 (C4s: refused before importing vbc_controlled). SCAFFOLDING at red."""
    out = _child_plan(["--controlled-test"], {**ENV, "VBC_CONTROLLED_TEST": "true"})
    assert str(out.get("error", "")).startswith("LaunchRefused: "), out
    assert "haloflow.m05.vbc_controlled" not in out["loaded"], out


def test_v9_control_controlled_plan_loads_vbc_controlled() -> None:
    """V9 control (the probe sees the module when the controlled builder is selected).
    SCAFFOLDING at red."""
    out = _child_plan(["--controlled-test"], ENV_CONTROLLED)
    assert out.get("mode") == "controlled", out
    assert "haloflow.m05.vbc_controlled" in out["loaded"], out


# --- V10: the python -m entry point refuses before serving ---


@pytest.mark.parametrize(("argv", "with_secret"), [(["--host", "0.0.0.0"], True), ([], False)],
                         ids=["host", "no-secret"])
def test_v10_python_m_entry_refuses_before_serving(argv: list[str], with_secret: bool) -> None:
    """V10 (C1 "started by python -m haloflow.m05.vbc_serve"). SCAFFOLDING at red."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("VBC_")}
    if with_secret:
        env["VBC_VAPI_HMAC_SECRET"] = SECRET
    proc = subprocess.run([sys.executable, "-m", "haloflow.m05.vbc_serve", *argv], env=env,
                          capture_output=True, text=True, timeout=60, check=False)
    if "NotImplementedError: VBC skeleton" in proc.stderr:
        pytest.fail("SCAFFOLDING at red: python -m haloflow.m05.vbc_serve raised"
                    " NotImplementedError: VBC skeleton")
    assert proc.returncode == 2, (proc.returncode, proc.stderr[-2000:])
    assert proc.stderr.startswith("vbc_serve: refused: "), proc.stderr[-2000:]
    assert SECRET not in proc.stdout + proc.stderr
