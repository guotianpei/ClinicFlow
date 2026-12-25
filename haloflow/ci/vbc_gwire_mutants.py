"""vbc G-WIRE/G-OPS CP-H mutation runner (plan v1r3 9.6). SYNTHETIC ONLY.

usage: python3 ci/vbc_gwire_mutants.py <worktree> --out <dir> [--family NAME ... | --all]
                                       [--python PATH] [--dry]

Each mutant is a predeclared exact-text change of one CP-H source file (every `old` text must
occur exactly once). The whole `haloflow/` tree is copied to <out>/<mutant>/haloflow/ (only
`src/` is edited) and its target rows run from that copy, so everything a row resolves from its
own location (b2_support.SRC for PYTHONPATH children, alembic/ from src/.., scripts/) is the
mutant tree. Rows run in a per-mutant venv whose site-packages put the scratch src first (so
`python -I` children import it too). Both origins are recorded and must lie in the scratch copy,
else the verdict is INVALID_ORIGIN. Each run is its own process group bounded by
MUTANT_TIMEOUT_S; a hang is TIMEOUT, never KILLED. A mutant is KILLED when pytest exits
non-zero and at least one target row is reported FAILED or ERROR. A control run (no change,
same scratch mechanism) must pass first. Output: <out>/results.json and <out>/RESULTS.md
(mutant, family, change, rows, verdict, the failing rows with their first message line).

Requires HALOFLOW_SYNTHETIC_PG_BIN (PostgreSQL 17 binaries) in the environment or --pg-bin.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Final

MUTANT_TIMEOUT_S: Final = 900      # per mutant run (the slowest control row is ~75 s)
ROW_FAULTHANDLER_S: Final = 600    # pytest dumps every thread's stack if a row runs this long
HP: Final = "tests/m05/test_vbc_health_postgres.py"
PU: Final = "tests/synthetic/test_vbc_profile_units.py"
PP: Final = "tests/synthetic/test_vbc_profile_postgres.py"
LC: Final = "haloflow/synthetic/lifecycle.py"
RT: Final = "haloflow/synthetic/runtime.py"
PV: Final = "haloflow/synthetic/provision.py"
SS: Final = "haloflow/synthetic/seal_scope.py"
PR: Final = "haloflow/synthetic/profiles.py"
MN: Final = "haloflow/synthetic/__main__.py"
UN: Final = "haloflow/m05/vbc_units.py"
OP: Final = "haloflow/m05/vbc_ops.py"


@dataclass(frozen=True)
class Mutant:
    mid: str
    family: str
    change: str
    path: str
    edits: tuple[tuple[str, str], ...]
    rows: tuple[str, ...]
    append: str = ""


def _m(mid: str, family: str, change: str, path: str, edits: list[tuple[str, str]],
       rows: list[str], append: str = "") -> Mutant:
    return Mutant(mid, family, change, path, tuple(edits), tuple(rows), append)


_BUDGET = ("        if profiles.has_voice(self.profile):        # VB1 CP7b / vbc P2: voice budgets,"
           " before I/O\n            check_voice_budget(self.config)\n")
_READ = ("                wait_s=STATE_WAIT_S if profiles.has_voice(self.profile) else 0.0) as st:"
         "  # P3\n            state = st.read()\n")
_CONNECT = ("        try:                                        # MUTANT: a connection attempt\n"
            "            import psycopg\n"
            "            psycopg.connect(env.get(\"HALOFLOW_SYNTHETIC_ADMIN_DSN\", \"\"),"
            " connect_timeout=2).close()\n"
            "        except Exception:\n            pass\n")
_E_ORG = ("                         WHERE c.provider = 'vapi' AND c.org_id = v_org\n"
          "                           AND c.clinic_id = v_clinic AND c.state = 'ENDING'\n"
          "                           AND c.ending_since <=")
_U_CLINIC = ("                                    AND c.clinic_id = v_clinic AND c.state = 'ENDING'\n"  # noqa: E501 - exact source text
             "                                    AND c.ending_since IS NULL")
_T_CLINIC = ("                                   WHERE t.provider = 'vapi' AND t.org_id = v_org\n"
             "                                     AND t.clinic_id = v_clinic AND")
_INVOKER = '''

# MUTANT t254-invoker: the health gateway as SECURITY INVOKER (template and policy consistent)
def _mutant_invoker() -> object:
    import dataclasses
    import json as _json
    h = VBC_OPS_TENANT_MIGRATIONS[HEALTH_MIGRATION_ID]
    pol = _json.loads(_json.dumps(h.policy))
    pol["functions"][0]["security_definer"] = False
    ver = _json.loads(_json.dumps(h.policy_verification))
    ver["functions"][0]["security_definer"] = False
    return dataclasses.replace(h, template=h.template.replace("SECURITY DEFINER",
                                                              "SECURITY INVOKER"),
                               policy=pol, policy_verification=ver)


VBC_OPS_TENANT_MIGRATIONS = MappingProxyType(  # type: ignore[misc]
    {**VBC_OPS_TENANT_MIGRATIONS, HEALTH_MIGRATION_ID: _mutant_invoker()})
'''
_STATE_FIRST = ("    try:\n        org = check_config(environ)\n",
                "    try:\n        from haloflow.synthetic.state import StateDir   # MUTANT\n"
                "        if environ.get(\"HALOFLOW_SYNTHETIC_STATE\"):\n"
                "            with StateDir(environ[\"HALOFLOW_SYNTHETIC_STATE\"]).locked("
                "wait_s=5.0) as st:\n                st.read()\n"
                "        org = check_config(environ)\n")
_CONNECT_FIRST = ("    try:\n        org = check_config(environ)\n",
                  "    try:\n        try:                                   # MUTANT\n"
                  "            import psycopg\n"
                  "            psycopg.connect(environ.get(\"HALOFLOW_SYNTHETIC_ADMIN_DSN\", \"\"),"
                  " connect_timeout=2).close()\n"
                  "        except Exception:\n            pass\n"
                  "        org = check_config(environ)\n")

MUTANTS: Final[tuple[Mutant, ...]] = (
    # P2..P11: the voice-vbc profile wiring
    _m("P2-budget-voice-only", "profile", "budget check for the voice profile only", LC,
       [("if profiles.has_voice(self.profile):        # VB1 CP7b / vbc P2",
         "if self.profile == profiles.VOICE:        # VB1 CP7b / vbc P2")],
       [f"{PP}::test_vbc_h8_budget_refused_before_io"]),
    _m("MH-F3a", "profile", "budget check moved after the state read", LC,
       [(_BUDGET, ""), (_READ, _READ + _BUDGET)],
       [f"{PP}::test_vbc_h8_budget_refused_before_io"]),
    _m("MH-F3b", "profile", "a connection attempt before the budget check", LC,
       [(_BUDGET, _CONNECT + _BUDGET)],
       [f"{PP}::test_vbc_h8_budget_refused_before_io"]),
    _m("P3-wait-voice-only", "profile", "bounded state wait for the voice profile only", LC,
       [("wait_s=STATE_WAIT_S if profiles.has_voice(self.profile) else 0.0",
         "wait_s=STATE_WAIT_S if self.profile == profiles.VOICE else 0.0")],
       [f"{PP}::test_vbc_h8_concurrent_first_marker_starts"]),
    _m("P4-vbruntime-voice-only", "profile", "VbRuntime registered for the voice profile only",
       LC, [("if profiles.has_voice(installed):", "if installed == profiles.VOICE:")],
       [f"{PP}::test_vbc_h6_install_voice_vbc_target_254_and_starts",
        f"{PP}::test_vbc_h8_concurrent_first_marker_starts"]),
    _m("P5-marker-voice-only", "profile", "runtime marker adoption wait for voice only", RT,
       [("voice = profiles.has_voice(self.profile)", 'voice = self.profile == "voice"')],
       [f"{PP}::test_vbc_h8_concurrent_first_marker_starts"]),
    _m("P6-profile-module", "profile", "voice-vbc reads the default installed profile", PV,
       [("        if profile == profiles.VOICE_VBC:                                   # vbc P6\n"
         "            return importlib.import_module(\"haloflow.synthetic.installed_profile_voice_vbc\")\n",  # noqa: E501 - exact source text
         "")],
       [f"{PU}::test_vbc_u_installed_profile_module",
        f"{PP}::test_vbc_h6_install_voice_vbc_target_254_and_starts"]),
    _m("P7-inventory-missing-table", "profile", "inventory without m05_vbc_reconciliations", PV,
       [("                | VBC_RUNTIME_MUTABLE_TABLES)",
         "                | (VBC_RUNTIME_MUTABLE_TABLES - {\"{tenant}.m05_vbc_reconciliations\"}))")],  # noqa: E501 - exact source text
       [f"{PU}::test_vbc_u_inventory_voice_vbc",
        f"{PP}::test_vbc_h6_install_voice_vbc_target_254_and_starts"]),
    _m("P8-seed-voice-only", "profile", "binding and line seeded for the voice profile only", PV,
       [("if profiles.has_voice(_ACTIVE.get()):", "if _ACTIVE.get() == profiles.VOICE:")],
       [f"{PP}::test_vbc_h6_install_voice_vbc_target_254_and_starts",
        f"{PP}::test_vbc_h9_health_clean_exit_0"]),
    *(_m(f"P9-drop-{t}", "profile", f"{t} rows not runtime-mutable", SS,
         [(f'"{{tenant}}.{t}"', '"{tenant}.m05_vbc_mutant_none"')],
         [f"{PU}::test_vbc_u_seal_scope_vbc_rows_mutable_definitions_sealed",
          f"{PP}::test_vbc_h8_vbc_rows_mutable_after_first_start"])
      for t in ("m05_vbc_calls", "m05_vbc_tool_calls", "m05_vbc_offer_choices",
                "m05_vbc_reconciliations")),
    _m("P9-sealed-view-drops-vbc-catalog", "profile",
       "sealed_view also drops the vbc catalogue entries (triggers, functions)", SS,
       [('if not (k.startswith("rows:") and is_runtime_mutable(k[len("rows:"):]))}',
         'if not ((k.startswith("rows:") and is_runtime_mutable(k[len("rows:"):]))'
         ' or "vbc" in k)}')],
       [f"{PU}::test_vbc_u_seal_scope_vbc_rows_mutable_definitions_sealed",
        f"{PP}::test_vbc_h6_seal_tamper_after_first_start_refused[trigger_disabled]",
        f"{PP}::test_vbc_h6_seal_tamper_after_first_start_refused[health_altered]"]),
    _m("P10-no-cli-choice", "profile", "init --profile has no voice-vbc choice", MN,
       [('"voice", "voice-vbc"),', '"voice"),')],
       [f"{PP}::test_vbc_h6_cli_init_profile_voice_vbc"]),
    _m("P11-serve-accepts-voice-vbc", "profile",
       "a startup request is accepted on any voice-vbc install", PR,
       [("    if valid(installed) != valid(requested):\n",
         "    if valid(installed) != valid(requested) and installed != VOICE_VBC:\n")],
       [f"{PU}::test_vbc_u_check_request_mismatch",
        f"{PP}::test_vbc_h8_serve_refused_on_voice_vbc"]),
    # t253: the ending_since trigger, each branch
    _m("t253-insert-null", "t253", "INSERT never sets ending_since", UN,
       [("NEW.ending_since := CASE WHEN NEW.state = 'ENDING' THEN NEW.updated_at END;",
         "NEW.ending_since := NULL;")],
       [f"{HP}::test_vbc_h2a_insert_ending_takes_updated_at_and_overwrites_a_forged_value"]),
    _m("t253-insert-keeps-supplied", "t253", "INSERT keeps a supplied ending_since", UN,
       [("NEW.ending_since := CASE WHEN NEW.state = 'ENDING' THEN NEW.updated_at END;",
         "NEW.ending_since := NEW.ending_since;")],
       [f"{HP}::test_vbc_h2a_insert_ending_takes_updated_at_and_overwrites_a_forged_value",
        f"{HP}::test_vbc_h2b_insert_bound_has_no_ending_since_even_when_supplied"]),
    _m("t253-existing-overwritable", "t253", "UPDATE may change an existing value", UN,
       [("    ELSIF OLD.ending_since IS NOT NULL THEN\n        NEW.ending_since := OLD.ending_since;",  # noqa: E501 - exact source text
         "    ELSIF OLD.ending_since IS NOT NULL THEN\n        NEW.ending_since := NEW.ending_since;")],  # noqa: E501 - exact source text
       [f"{HP}::test_vbc_h2c_update_cannot_change_an_existing_value",
        f"{HP}::test_vbc_h1_first_transition_sets_ending_since_and_nothing_later_changes_it"]),
    _m("t253-transition-null", "t253", "BOUND->ENDING does not set ending_since", UN,
       [("        NEW.ending_since := NEW.updated_at;\n    ELSE",
         "        NEW.ending_since := NULL;\n    ELSE")],
       [f"{HP}::test_vbc_h1_first_transition_sets_ending_since_and_nothing_later_changes_it",
        f"{HP}::test_vbc_h3c_ending_age_is_the_first_transition_not_created_or_updated"]),
    _m("t253-transition-clock", "t253", "BOUND->ENDING takes clock_timestamp()", UN,
       [("        NEW.ending_since := NEW.updated_at;\n    ELSE",
         "        NEW.ending_since := pg_catalog.clock_timestamp();\n    ELSE")],
       [f"{HP}::test_vbc_h1_first_transition_sets_ending_since_and_nothing_later_changes_it",
        f"{HP}::test_vbc_h3c_ending_age_is_the_first_transition_not_created_or_updated"]),
    _m("t253-transition-any-state", "t253", "any UPDATE to ENDING with no value acquires one",
       UN, [("    ELSIF OLD.state = 'BOUND' AND NEW.state = 'ENDING' THEN",
             "    ELSIF NEW.state = 'ENDING' THEN")],
       [f"{HP}::test_vbc_h2d_ending_row_without_a_value_never_acquires_one"]),
    _m("t253-else-takes-new", "t253", "other UPDATEs keep a supplied value", UN,
       [("    ELSE\n        NEW.ending_since := OLD.ending_since;\n    END IF;",
         "    ELSE\n        NEW.ending_since := NEW.ending_since;\n    END IF;")],
       [f"{HP}::test_vbc_h2d_ending_row_without_a_value_never_acquires_one",
        f"{HP}::test_vbc_h2c_update_cannot_change_an_existing_value"]),
    # t254: m05_vbc_health
    _m("t254-ending-lt", "t254", "ending_aged uses < for <=", UN,
       [("c.ending_since <= v_now", "c.ending_since < v_now")],
       [f"{HP}::test_vbc_h3_health_boundaries[ending_at_600-expected0]"]),
    _m("t254-pending-lt", "t254", "recovery_pending_aged uses < for <=", UN,
       [("t.created_at <= v_now", "t.created_at < v_now")],
       [f"{HP}::test_vbc_h3_health_boundaries[pending_at_600-expected2]"]),
    _m("MH-F1a", "t254", "ENDING age taken from updated_at", UN,
       [("c.ending_since <= v_now", "c.updated_at <= v_now")],
       [f"{HP}::test_vbc_h3c_ending_age_is_the_first_transition_not_created_or_updated"]),
    _m("MH-F1b", "t254", "ENDING age taken from created_at", UN,
       [("c.ending_since <= v_now", "c.created_at <= v_now")],
       [f"{HP}::test_vbc_h3c_ending_age_is_the_first_transition_not_created_or_updated"]),
    _m("MH-F1c", "t254", "pending age taken from updated_at", UN,
       [("t.created_at <= v_now", "t.updated_at <= v_now")],
       [f"{HP}::test_vbc_h3d_pending_age_is_created_at_after_a_real_recovery_retry"]),
    _m("t254-ending-org-dropped", "t254", "org predicate removed from ending_aged", UN,
       [(_E_ORG, _E_ORG.replace(" AND c.org_id = v_org", ""))],
       [f"{HP}::test_vbc_h3s_health_is_scoped_to_provider_org_and_clinic"]),
    _m("t254-ending-clinic-dropped", "t254", "clinic predicate removed from ending_aged", UN,
       [(_E_ORG, _E_ORG.replace("AND c.clinic_id = v_clinic AND ", "AND "))],
       [f"{HP}::test_vbc_h3s_health_is_scoped_to_provider_org_and_clinic"]),
    _m("MH-F2", "t254", "clinic predicate removed from ending_since_unknown only", UN,
       [(_U_CLINIC, _U_CLINIC.replace("AND c.clinic_id = v_clinic AND ", "AND "))],
       [f"{HP}::test_vbc_h3s_health_is_scoped_to_provider_org_and_clinic"]),
    _m("t254-pending-clinic-dropped", "t254", "clinic predicate removed from pending", UN,
       [(_T_CLINIC, _T_CLINIC.replace("\n                                     AND t.clinic_id = v_clinic AND",  # noqa: E501 - exact source text
                                      "\n                                     AND"))],
       [f"{HP}::test_vbc_h3s_health_is_scoped_to_provider_org_and_clinic"]),
    _m("t254-unknown-ignored", "t254", "ending_since_unknown always 0", UN,
       [("AND c.ending_since IS NULL),", "AND false),")],
       [f"{HP}::test_vbc_h3s_health_is_scoped_to_provider_org_and_clinic",
        f"{HP}::test_vbc_h4_upgrade_keeps_pre_existing_ending_rows_unknown"]),
    _m("t254-invoker", "t254", "health gateway SECURITY INVOKER", UN, [],
       [f"{HP}::test_vbc_h5a_health_grants_and_shape",
        f"{HP}::test_vbc_h5b_health_runs_inside_a_read_only_transaction"], append=_INVOKER),
    _m("t254-threshold-value", "t254", "threshold_s reported as 300", UN,
       [("'threshold_s', 600", "'threshold_s', 300")],
       [f"{HP}::test_vbc_h5a_health_grants_and_shape", f"{PP}::test_vbc_h9_health_clean_exit_0"]),
    # the health CLI
    _m("cli-attest-skipped", "cli", "health skips the A1 attestation", OP,
       [("            await asyncio.to_thread(rt.attest)           # A1: the seal, before any pool\n",  # noqa: E501 - exact source text
         "            pass                                         # MUTANT: no A1\n")],
       [f"{PP}::test_vbc_h9_activation_tamper_state_diverged_exit_2"]),
    _m("cli-unknown-not-advised", "cli", "ending_since_unknown ignored in the exit code", OP,
       [("return EXIT_ADVISED if any(counts) else EXIT_CLEAN",
         'return EXIT_ADVISED if (value["ending_aged"] or value["recovery_pending_aged"])'
         " else EXIT_CLEAN")],
       [f"{PU}::test_vbc_u_health_exit_each_count_is_3[ending_since_unknown]",
        f"{PP}::test_vbc_h9_health_count_exit_3[ending_since_unknown]"]),
    _m("cli-malformed-shape-clean", "cli", "a value of the wrong shape read as clean", OP,
       [('        raise ValueError("health value shape")', "        return EXIT_CLEAN")],
       [f"{PU}::test_vbc_u_health_exit_malformed_value_refused"]),
    _m("cli-malformed-count-clean", "cli", "a malformed count read as clean", OP,
       [('        raise ValueError("health count")', "        return EXIT_CLEAN")],
       [f"{PU}::test_vbc_u_health_exit_malformed_value_refused"]),
    _m("MH-F3c-state", "cli", "health reads the state before the config check", OP,
       [_STATE_FIRST], [f"{PP}::test_vbc_h9_health_config_refused_before_io"]),
    _m("MH-F3c-connect", "cli", "health attempts a connection before the config check", OP,
       [_CONNECT_FIRST], [f"{PP}::test_vbc_h9_health_config_refused_before_io"]),
)
CONTROL_ROWS: Final = (PU, f"{HP}::test_vbc_h3_health_boundaries[ending_at_600-expected0]",
                       f"{PP}::test_vbc_h9_health_clean_exit_0")


def apply(src: Path, m: Mutant) -> list[dict[str, str]]:
    """Apply `m` to the scratch tree `src` (the copied haloflow/src). Returns the edit record."""
    target = src / m.path
    text = target.read_text()
    before = hashlib.sha256(text.encode()).hexdigest()
    for old, new in m.edits:
        n = text.count(old)
        if n != 1:
            raise SystemExit(f"{m.mid}: edit text occurs {n} times in {m.path}: {old[:80]!r}")
        text = text.replace(old, new)
    text += m.append
    if hashlib.sha256(text.encode()).hexdigest() == before:
        raise SystemExit(f"{m.mid}: no change")
    target.write_text(text)
    return [{"path": m.path, "before_sha256": before,
             "after_sha256": hashlib.sha256(text.encode()).hexdigest()}]


_ROW: Final = re.compile(r"^(PASSED|FAILED|ERROR) (\S+)(?: - (.*))?$")


def venv_for(src: Path, out: Path, base_python: str) -> Path:
    """A --without-pip venv whose site-packages resolve haloflow from `src` first, then the base
    interpreter's packages: child processes started with `python -I` (CLI, crash children) then
    import the mutated tree, not an installed copy."""
    v = out / "venv"
    subprocess.run([base_python, "-m", "venv", "--without-pip", str(v)], check=True)
    site = subprocess.run([base_python, "-c",
                           "import sysconfig; print(sysconfig.get_paths()['purelib'])"],
                          capture_output=True, text=True, check=True).stdout.strip()
    purelib = subprocess.run([str(v / "bin" / "python"), "-c",
                              "import sysconfig; print(sysconfig.get_paths()['purelib'])"],
                             capture_output=True, text=True, check=True).stdout.strip()
    Path(purelib, "cf_mutant.pth").write_text(f"{src}\n{site}\n")
    for name, entry in (("pytest", "from pytest import main"),
                        ("alembic", "from alembic.config import main")):
        script = v / "bin" / name
        script.write_text(f"#!{v}/bin/python\nimport sys\n{entry}\nsys.exit(main())\n")
        script.chmod(0o755)
    return v / "bin" / "python"


def run_rows(wt: Path, src: Path, rows: tuple[str, ...], out: Path, base_python: str,
             pg_bin: str) -> dict[str, object]:
    hf = src.parent                    # the scratch haloflow/ copy
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("PYTEST_", "CI_PYTEST_", "HALOFLOW_"))}
    env.update(PYTHONPATH=str(src), HALOFLOW_SYNTHETIC_PG_BIN=pg_bin,
               HALOFLOW_TEST_DISPOSABLE_CLUSTER="1", HALOFLOW_TEST_WORKERS="1",
               PYTHONDONTWRITEBYTECODE="1")
    py = str(venv_for(src, out, base_python))
    origin = subprocess.run([py, "-I", "-c", "import haloflow.m05.vbc_ops as m; print(m.__file__)"],
                            cwd="/", capture_output=True, text=True).stdout.strip()
    # the src a PYTHONPATH=s.SRC child (CLI rows) imports: must also be the mutant tree
    child_src = subprocess.run(
        [py, "-I", "-c", "import sys; sys.path.insert(0, 'tests/synthetic'); import b2_support;"
                         " print(b2_support.SRC.resolve())"],
        cwd=hf, capture_output=True, text=True).stdout.strip()
    if not child_src.startswith(str(src.resolve())):
        origin = f"CHILD_SRC_OUTSIDE_MUTANT {child_src} | {origin}"
    # a short basetemp: the cluster socket path must stay under the 104-byte platform limit
    base = Path("/tmp/vbct") / ("gm" + hashlib.sha256(str(out).encode()).hexdigest()[:8])
    base.parent.mkdir(exist_ok=True)
    cmd = [py, "-B", "-P", "-m", "pytest", *rows, "-n", "1", "--dist", "loadfile",
           "--max-worker-restart=0", "-q", "-rA", "-p", "no:randomly", "-p", "no:cacheprovider",
           f"--basetemp={base}",
           "-o", f"faulthandler_timeout={ROW_FAULTHANDLER_S}"]
    t0 = time.time()
    # Own process group, bounded: a mutant that makes a row hang (an unbounded wait in a frozen
    # row) is stopped after MUTANT_TIMEOUT_S and reported as TIMEOUT, never counted as KILLED.
    proc = subprocess.Popen(cmd, cwd=hf, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, start_new_session=True)
    timed_out = False
    try:
        stdout, stderr = proc.communicate(timeout=MUTANT_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        timed_out = True
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        stdout, stderr = proc.communicate()
        for pid_file in base.rglob("postmaster.pid"):
            subprocess.run([str(Path(pg_bin) / "pg_ctl"), "stop", "-D", str(pid_file.parent),
                            "-m", "immediate"], capture_output=True, text=True)
    rc = -9 if timed_out else proc.returncode
    log = out / "pytest.log"
    log.write_text(f"command {' '.join(cmd)}\ncwd {hf}\nimport origin {origin}\n"
                   f"exit {rc}\ntimed_out {timed_out} after {MUTANT_TIMEOUT_S}s\n"
                   f"{stdout}\n{stderr}")
    outcomes: list[dict[str, str]] = []
    for line in stdout.splitlines():
        mo = _ROW.match(line.strip())
        if mo:
            outcomes.append({"outcome": mo.group(1), "row": mo.group(2),
                             "message": (mo.group(3) or "")[:300]})
    shutil.rmtree(base, ignore_errors=True)
    return {"exit": rc, "timed_out": timed_out, "origin": origin, "child_src": child_src,
            "seconds": round(time.time() - t0, 1), "outcomes": outcomes,
            "tail": (stdout.strip().splitlines() or [""])[-1],
            "log_sha256": hashlib.sha256(log.read_bytes()).hexdigest()}


def scratch(wt: Path, out: Path) -> Path:
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    # The whole haloflow/ tree is copied and pytest runs from the copy, so everything a row
    # resolves from its own location (b2_support.SRC for PYTHONPATH children, alembic/ from
    # src/.., scripts/) is the mutant tree. Only src/ is ever edited.
    hf = out / "haloflow"
    shutil.copytree(wt / "haloflow", hf,
                    ignore=shutil.ignore_patterns("__pycache__", "*.egg-info", ".mypy_cache",
                                                  ".ruff_cache", ".pytest_cache", ".venv"))
    return hf / "src"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("worktree", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--family", action="append", default=[])
    ap.add_argument("--mutant", action="append", default=[])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--python", default=sys.executable,
                    help="interpreter that has pytest, xdist, psycopg and alembic installed")
    ap.add_argument("--pg-bin", default=os.environ.get("HALOFLOW_SYNTHETIC_PG_BIN", ""))
    a = ap.parse_args(argv)
    chosen = [m for m in MUTANTS
              if a.all or m.family in a.family or m.mid in a.mutant]
    if not chosen:
        ap.error("no mutant selected (--all, --family or --mutant)")
    wt: Path = a.worktree.resolve()
    head = subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"], capture_output=True,
                          text=True).stdout.strip()
    status = subprocess.run(["git", "-C", str(wt), "status", "--porcelain"],
                            capture_output=True, text=True).stdout
    a.out.mkdir(parents=True, exist_ok=True)
    res: dict[str, object] = {"head": head, "status": status, "mutants": []}
    if a.dry:
        for m in chosen:
            src = scratch(wt, a.out / "dry")
            apply(src, m)
            compile((src / m.path).read_text(), m.path, "exec")
            print("ok", m.mid)
        shutil.rmtree(a.out / "dry", ignore_errors=True)
        return 0
    if not a.pg_bin:
        ap.error("HALOFLOW_SYNTHETIC_PG_BIN or --pg-bin is required")
    ctl_out = a.out / "control"
    ctl_src = scratch(wt, ctl_out)
    rows = sorted({r for m in chosen for r in m.rows} | set(CONTROL_ROWS))
    col = subprocess.run([a.python, "-B", "-P", "-m", "pytest", *rows, "--collect-only", "-q",
                          "-p", "no:cacheprovider"],
                         cwd=ctl_src.parent, capture_output=True, text=True,
                         env={**os.environ, "PYTHONPATH": str(ctl_src)})
    if col.returncode != 0:
        print("COLLECTION FAILED", col.stdout[-2000:], col.stderr[-2000:], flush=True)
        return 2
    ctl = run_rows(wt, ctl_src, CONTROL_ROWS, ctl_out, a.python, a.pg_bin)
    res["control"] = ctl
    print("control exit", ctl["exit"], ctl["tail"], flush=True)
    if ctl["exit"] != 0 or not str(ctl["origin"]).startswith(str(ctl_src)):
        (a.out / "results.json").write_text(json.dumps(res, indent=1))
        print("CONTROL FAILED", flush=True)
        return 2
    shutil.rmtree(ctl_src.parent)
    mutants: list[dict[str, object]] = []
    for m in chosen:
        mout = a.out / m.mid
        src = scratch(wt, mout)
        edits = apply(src, m)
        r = run_rows(wt, src, m.rows, mout, a.python, a.pg_bin)
        outcomes = r["outcomes"]
        assert isinstance(outcomes, list)
        bad = [o for o in outcomes if o["outcome"] in ("FAILED", "ERROR")]
        origin_ok = str(r["origin"]).startswith(str(src))
        if not origin_ok:
            verdict = "INVALID_ORIGIN"
        elif r["timed_out"]:
            verdict = "TIMEOUT"
        elif r["exit"] != 0 and bad:
            verdict = "KILLED"
        else:
            verdict = "SURVIVED"
        rec = {"mutant": m.mid, "family": m.family, "change": m.change, "path": m.path,
               "edits": [{"old": o, "new": n} for o, n in m.edits], "append": m.append,
               "applied": edits, "rows": list(m.rows), "verdict": verdict, **r}
        mutants.append(rec)
        print(m.mid, verdict, r["tail"], flush=True)
        shutil.rmtree(src.parent)
        res["mutants"] = mutants
        (a.out / "results.json").write_text(json.dumps(res, indent=1))
    lines = ["| Mutant | Family | Change | Verdict | Failing rows (first message) |",
             "|---|---|---|---|---|"]
    for rec in mutants:
        oc = rec["outcomes"]
        assert isinstance(oc, list)
        fails = "; ".join(f"{o['outcome']} {o['row'].split('::')[-1]} - {o['message'][:120]}"
                          for o in oc if o["outcome"] != "PASSED")
        lines.append(f"| {rec['mutant']} | {rec['family']} | {rec['change']} | {rec['verdict']}"
                     f" | {fails.replace('|', '/')} |")
    killed = sum(1 for rec in mutants if rec["verdict"] == "KILLED")
    lines.append(f"\n{killed}/{len(mutants)} killed; control exit {ctl['exit']} at head {head}")
    (a.out / "RESULTS.md").write_text("\n".join(lines) + "\n")
    print(f"{killed}/{len(mutants)} killed", flush=True)
    return 0 if killed == len(mutants) else 1


if __name__ == "__main__":
    sys.exit(main())
