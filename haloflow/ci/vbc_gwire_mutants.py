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
MUTANT_TIMEOUT_S; a hang is TIMEOUT, never KILLED.

Outcomes come from pytest's JUnit record (complete node ids, phase, message, test-file frames).
A mutant is KILLED only when its declared WITNESS matches: a target row FAILS IN ITS CALL
PHASE at the reviewed asserting step (frame) or with the reviewed message. Otherwise it is
SETUP_ERROR (setup/teardown/collection error), OFF_TARGET (failed elsewhere), SURVIVED, or
PRESTEP_FAILED (a re-measure or effect probe failed). Mutants whose fault changes an install
pin re-measure the profile in the scratch tree first, so the pin cannot stand in for the
oracle; catalogue mutants run an effect probe on the real capture row shape. A control run
over EVERY target row (no change, same scratch mechanism) must pass first. Output:
<out>/results.json and <out>/RESULTS.md.

Requires HALOFLOW_SYNTHETIC_PG_BIN (PostgreSQL 17 binaries) in the environment or --pg-bin.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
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
from typing import Any, Final
from xml.etree import ElementTree as ET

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
    # (row id prefix, needle): credit only when a target row whose id starts with the prefix
    # FAILS IN ITS CALL PHASE and one of its test-file frames ("<file>.py:<line>") or its
    # message contains the needle. Empty: discovery only, never KILLED.
    witness: tuple[tuple[str, str], ...] = ()
    remeasure: str = ""      # profile re-measured in the scratch tree after the edit (pins)
    probe: str = ""          # python run in the mutant venv; exit 0 = the edit's effect shown
    also: tuple[tuple[str, str, str], ...] = ()   # (path, old, new) edits in other files


def _m(mid: str, family: str, change: str, path: str, edits: list[tuple[str, str]],
       rows: list[str], append: str = "", *, witness: list[tuple[str, str]] | None = None,
       remeasure: str = "", probe: str = "",
       also: list[tuple[str, str, str]] | None = None) -> Mutant:
    return Mutant(mid, family, change, path, tuple(edits), tuple(rows), append,
                  tuple(witness or ()), remeasure, probe, tuple(also or ()))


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


def _mutant_invoker_profile() -> object:
    import dataclasses
    return dataclasses.replace(VBC_OPS_INSTALLED_STATE_PROFILES[HEALTH_MIGRATION_ID],
                               security_definer=False)


# the installed-state profile agrees with the template and policy (H-G1): composition accepts
# the invoker gateway, so H5 reads the installed function instead of refusing in setup
VBC_OPS_INSTALLED_STATE_PROFILES = MappingProxyType(  # type: ignore[misc]
    {**VBC_OPS_INSTALLED_STATE_PROFILES, HEALTH_MIGRATION_ID: _mutant_invoker_profile()})
'''
# H-G2: sealed_view filters INSIDE the nested catalogue lists (rows are lists of normalised
# strings; index 1 is the relation name for triggers and the function name for functions)
_SV_OLD = ("    return {k: v for k, v in normalised.items()\n"
           "            if not (k.startswith(\"rows:\") and is_runtime_mutable(k[len(\"rows:\"):]))}")  # noqa: E501 - exact source text
_SV_TRIGGERS = (
    "    return {k: ([r for r in v if not str(r[1]).startswith(\"m05_vbc\")]  # MUTANT\n"
    "                if k == \"triggers\" else v) for k, v in normalised.items()\n"
    "            if not (k.startswith(\"rows:\") and is_runtime_mutable(k[len(\"rows:\"):]))}")
_SV_FUNCTIONS = (
    "    return {k: ([r for r in v if not (str(r[1]).startswith(\"m05_vbc\")  # MUTANT\n"
    "                                      or str(r[1]) == \"vbc_ending_since\")]\n"
    "                if k == \"functions\" else v) for k, v in normalised.items()\n"
    "            if not (k.startswith(\"rows:\") and is_runtime_mutable(k[len(\"rows:\"):]))}")
# effect probes on the real capture row shape (view._CATALOG column order)
_PROBE_HEAD = (
    "from haloflow.synthetic.seal_scope import sealed_view\n"
    "trg = ['<SCHEMA>', 'm05_vbc_calls', 'vbc_calls_ending_since', 'O', 'CREATE TRIGGER ...']\n"
    "trg_other = ['<SCHEMA>', 'm05_outbound', 'other_tr', 'O', 'CREATE TRIGGER ...']\n"
    "fn = ['<SCHEMA>', 'm05_vbc_health', 'p_command jsonb', 'jsonb', 'f', 'plpgsql', 'x',"
    " 'true', 's', 'false', 'false', '', '', 'haloflow_m05_owner']\n"
    "fn_trg = ['<SCHEMA>', 'vbc_ending_since', '', 'trigger', 'f', 'plpgsql', 'x', 'false',"
    " 'v', 'false', 'false', '', '', 'haloflow_m05_owner']\n"
    "fn_other = ['<SCHEMA>', 'm05_reminder_decision', 'p_command jsonb', 'jsonb', 'f',"
    " 'plpgsql', 'x', 'true', 's', 'false', 'false', '', '', 'haloflow_m05_owner']\n"
    "v = sealed_view({'triggers': [trg, trg_other], 'functions': [fn, fn_trg, fn_other],"
    " 'relations': [['<SCHEMA>', 'm05_vbc_calls']]})\n"
    "print(v)\n")
_PROBE_TRIGGERS = _PROBE_HEAD + (
    "assert v['triggers'] == [trg_other], 'vbc trigger entry still sealed'\n"
    "assert v['functions'] == [fn, fn_trg, fn_other]\n")
_PROBE_FUNCTIONS = _PROBE_HEAD + (
    "assert v['functions'] == [fn_other], 'vbc function entries still sealed'\n"
    "assert v['triggers'] == [trg, trg_other]\n")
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

_DECLARED: Final[tuple[Mutant, ...]] = (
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
        f"{PP}::test_vbc_h9_health_clean_exit_0"],
       # the profile is re-measured under the mutant, so the install pin accepts the unseeded
       # install and the seed assertion itself is the witness (H-G1, P8)
       remeasure="voice-vbc"),
    *(_m(f"P9-drop-{t}", "profile", f"{t} rows not runtime-mutable", SS,
         [(f'"{{tenant}}.{t}"', '"{tenant}.m05_vbc_mutant_none"')],
         [f"{PU}::test_vbc_u_seal_scope_vbc_rows_mutable_definitions_sealed",
          f"{PP}::test_vbc_h8_vbc_rows_mutable_after_first_start"])
      for t in ("m05_vbc_calls", "m05_vbc_tool_calls", "m05_vbc_offer_choices",
                "m05_vbc_reconciliations")),
    # H-G2: effective catalogue omissions, re-measured so the ready pin (SEALED_READY_DIGEST)
    # is the mutant's own and the first start succeeds; the tamper refusal is the oracle. The
    # other category's tamper rows are carried as controls (they must still be refused).
    _m("P9-sealed-view-drops-vbc-triggers", "profile",
       "sealed_view drops the vbc trigger entries", SS, [(_SV_OLD, _SV_TRIGGERS)],
       [f"{PP}::test_vbc_h6_seal_tamper_after_first_start_refused[trigger_disabled]",
        f"{PP}::test_vbc_h6_seal_tamper_after_first_start_refused[trigger_dropped]",
        f"{PP}::test_vbc_h6_seal_tamper_after_first_start_refused[trigger_rebound]",
        f"{PP}::test_vbc_h6_seal_tamper_after_first_start_refused[health_altered]"],
       remeasure="voice-vbc", probe=_PROBE_TRIGGERS),
    _m("P9-sealed-view-drops-vbc-functions", "profile",
       "sealed_view drops the vbc function entries (t239-t254 gateways, t253 trigger function)",
       SS, [(_SV_OLD, _SV_FUNCTIONS)],
       [f"{PP}::test_vbc_h6_seal_tamper_after_first_start_refused[health_altered]",
        f"{PP}::test_vbc_h6_seal_tamper_after_first_start_refused[health_dropped]",
        f"{PP}::test_vbc_h6_seal_tamper_after_first_start_refused[trigger_function_altered]",
        f"{PP}::test_vbc_h6_seal_tamper_after_first_start_refused[trigger_disabled]"],
       remeasure="voice-vbc", probe=_PROBE_FUNCTIONS),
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
    # H-G1: the platform install policy itself refuses a non-definer typed function
    # (function_policy: security_definer required), so that guard is relaxed in the scratch
    # copy too; the invoker gateway is then INSTALLED and H5 must catch it at its own step.
    _m("t254-invoker", "t254",
       "health gateway SECURITY INVOKER (template, policy, verification and installed-state"
       " profile consistent; platform definer guard relaxed)", UN, [],
       [f"{HP}::test_vbc_h5a_health_grants_and_shape",
        f"{HP}::test_vbc_h5b_health_runs_inside_a_read_only_transaction"], append=_INVOKER,
       also=[("haloflow/m01/provisioning/function_policy.py",
              "        _require(f['security_definer'] and f['volatility'] in",
              "        _require(f['volatility'] in")]),
    # H-G1: the direct health boundary row asserts threshold_s == HEALTH_THRESHOLD_S (600) at
    # its own read; the synthetic H9 row is not used (its install pin rejects the changed body)
    _m("t254-threshold-value", "t254", "threshold_s reported as 300", UN,
       [("'threshold_s', 600", "'threshold_s', 300")],
       [f"{HP}::test_vbc_h3_health_boundaries[ending_at_600-expected0]",
        f"{HP}::test_vbc_h3_health_boundaries[bound_old-expected4]"]),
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
_P = "test_vbc_profile_postgres.py:"
_H = "test_vbc_health_postgres.py:"
_U = "test_vbc_profile_units.py:"
_H6I = f"{PP}::test_vbc_h6_install_voice_vbc_target_254_and_starts"
_H8M = f"{PP}::test_vbc_h8_concurrent_first_marker_starts"
_H8B = f"{PP}::test_vbc_h8_budget_refused_before_io"
_TAMPER = f"{PP}::test_vbc_h6_seal_tamper_after_first_start_refused"
_H3C = f"{HP}::test_vbc_h3c_ending_age_is_the_first_transition_not_created_or_updated"
_H3S = f"{HP}::test_vbc_h3s_health_is_scoped_to_provider_org_and_clinic"
_CFG = f"{PP}::test_vbc_h9_health_config_refused_before_io"
_MALF = f"{PU}::test_vbc_u_health_exit_malformed_value_refused"
# The intended witness of each mutant (reviewed against the discovery run at the exact source):
# (row id prefix, test-file frame of the asserting step, or message text). Line numbers are the
# frozen modules' at 0db11fb plus amendment 2 (6c92ab9).
WITNESSES: Final[dict[str, list[tuple[str, str]]]] = {
    "P2-budget-voice-only": [(_H8B, _P + "526")],            # start not refused
    "MH-F3a": [(_H8B, _P + "527")],                          # recorder saw state access
    "MH-F3b": [(_H8B, _P + "527")],                          # recorder saw a connection
    "P3-wait-voice-only": [(_H8M, _P + "598")],              # states != [refused, running]
    "P4-vbruntime-voice-only": [(_H6I, _P + "301"), (_H8M, _P + "598")],
    "P5-marker-voice-only": [(_H8M, _P + "598")],
    "P6-profile-module": [(f"{PU}::test_vbc_u_installed_profile_module", _U + "141")],
    "P7-inventory-missing-table": [(f"{PU}::test_vbc_u_inventory_voice_vbc", _U + "117")],
    "P8-seed-voice-only": [(_H6I, _P + "298")],              # no seeded clinic binding
    **{f"P9-drop-{t}": [(f"{PU}::test_vbc_u_seal_scope_vbc_rows_mutable_definitions_sealed",
                         _U + "124")]
       for t in ("m05_vbc_calls", "m05_vbc_tool_calls", "m05_vbc_offer_choices",
                 "m05_vbc_reconciliations")},
    "P9-sealed-view-drops-vbc-triggers": [(f"{_TAMPER}[trigger_disabled]", _P + "420")],
    "P9-sealed-view-drops-vbc-functions": [(f"{_TAMPER}[health_altered]", _P + "420"),
                                           (f"{_TAMPER}[trigger_function_altered]", _P + "420")],
    "P10-no-cli-choice": [(f"{PP}::test_vbc_h6_cli_init_profile_voice_vbc", _P + "318")],
    "P11-serve-accepts-voice-vbc": [(f"{PU}::test_vbc_u_check_request_mismatch", _U + "158"),
                                    (f"{PP}::test_vbc_h8_serve_refused_on_voice_vbc",
                                     "serve lifespan started on a voice-vbc install")],
    "t253-insert-null": [(f"{HP}::test_vbc_h2a_insert", _H + "176")],
    "t253-insert-keeps-supplied": [(f"{HP}::test_vbc_h2a_insert", _H + "176"),
                                   (f"{HP}::test_vbc_h2b_insert", _H + "187")],
    "t253-existing-overwritable": [(f"{HP}::test_vbc_h2c_update", _H + "197")],
    "t253-transition-null": [(f"{HP}::test_vbc_h1_first_transition", _H + "132"),
                             (_H3C, _H + "341")],
    "t253-transition-clock": [(f"{HP}::test_vbc_h1_first_transition", _H + "132"),
                              (_H3C, _H + "341")],
    "t253-transition-any-state": [(f"{HP}::test_vbc_h2d_ending_row", _H + "217")],
    "t253-else-takes-new": [(f"{HP}::test_vbc_h2d_ending_row", _H + "217")],
    "t254-ending-lt": [(f"{HP}::test_vbc_h3_health_boundaries[ending_at_600", _H + "278")],
    "t254-pending-lt": [(f"{HP}::test_vbc_h3_health_boundaries[pending_at_600", _H + "278")],
    "MH-F1a": [(_H3C, _H + "343")],
    "MH-F1b": [(_H3C, _H + "343")],
    "MH-F1c": [(f"{HP}::test_vbc_h3d_pending_age", _H + "374")],
    "t254-ending-org-dropped": [(_H3S, _H + "310")],
    "t254-ending-clinic-dropped": [(_H3S, _H + "310")],
    "MH-F2": [(_H3S, _H + "310")],
    "t254-pending-clinic-dropped": [(_H3S, _H + "310")],
    "t254-unknown-ignored": [(_H3S, _H + "311"),
                             (f"{HP}::test_vbc_h4_upgrade", _H + "390")],
    "t254-invoker": [(f"{HP}::test_vbc_h5a_health_grants_and_shape", _H + "401"),
                     (f"{HP}::test_vbc_h5b_health_runs", _H + "424")],
    "t254-threshold-value": [(f"{HP}::test_vbc_h3_health_boundaries", "'threshold_s': 300")],
    "cli-attest-skipped": [(f"{PP}::test_vbc_h9_activation_tamper", _P + "806")],
    "cli-unknown-not-advised": [(f"{PU}::test_vbc_u_health_exit_each_count_is_3", _U + "180"),
                                (f"{PP}::test_vbc_h9_health_count_exit_3", _P + "709")],
    "cli-malformed-shape-clean": [(_MALF, _U + "193")],
    "cli-malformed-count-clean": [(_MALF, _U + "193")],
    "MH-F3c-state": [(_CFG, _P + "772")],
    "MH-F3c-connect": [(_CFG, _P + "772")],
}
assert set(WITNESSES) == {m.mid for m in _DECLARED}, set(WITNESSES) ^ {m.mid for m in _DECLARED}
MUTANTS: Final = tuple(dataclasses.replace(m, witness=tuple(WITNESSES[m.mid])) for m in _DECLARED)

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
    record = [{"path": m.path, "before_sha256": before,
               "after_sha256": hashlib.sha256(text.encode()).hexdigest()}]
    for path, old, new in m.also:
        other = src / path
        body = other.read_text()
        was = hashlib.sha256(body.encode()).hexdigest()
        if body.count(old) != 1:
            raise SystemExit(f"{m.mid}: also-edit text occurs {body.count(old)} times in {path}")
        body = body.replace(old, new)
        other.write_text(body)
        record.append({"path": path, "before_sha256": was,
                       "after_sha256": hashlib.sha256(body.encode()).hexdigest()})
    return record


_FRAME: Final = re.compile(r"^(tests/\S+\.py):(\d+): ", re.M)


def junit_outcomes(path: Path) -> list[dict[str, Any]]:
    """Structured per-row outcomes from pytest's own JUnit record (complete node ids, including
    parameters with spaces). outcome: PASSED, FAILED (call phase), ERROR (setup/teardown or
    collection) or SKIPPED; for a non-pass the message, the test-file frames
    ("<file>.py:<line>", outermost first) and the crash frame (innermost)."""
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for tc in ET.parse(path).getroot().iter("testcase"):
        file = tc.get("file") or (tc.get("classname", "").replace(".", "/") + ".py")
        row = f"{file}::{tc.get('name', '')}"
        outcome, message, text = "PASSED", "", ""
        for child in tc:
            if child.tag in ("failure", "error", "skipped"):
                outcome = {"failure": "FAILED", "error": "ERROR", "skipped": "SKIPPED"}[child.tag]
                message = child.get("message", "") or ""
                text = child.text or ""
                break
        if outcome == "ERROR" and "failed on teardown" in message:
            outcome = "ERROR_TEARDOWN"
        frames = [f"{m.group(1)}:{m.group(2)}" for m in _FRAME.finditer(text)]
        rows.append({"outcome": outcome, "row": row, "message": message[:500],
                     "frames": frames, "crash": frames[-1] if frames else ""})
    return rows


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


#: Bound on one `pg_ctl stop -m immediate` of a leftover cluster.
STOP_TIMEOUT_S = 120


def stop_clusters(base: Path, pg_bin: str) -> dict[str, Any]:
    """Stop every PostgreSQL cluster whose postmaster.pid lies under `base`. pg_ctl starts the
    postmaster in its own session, so killing the run's process group never reaches it. A stop
    that exits non-zero, times out, or leaves its postmaster.pid behind is a FAILED cleanup:
    that data directory is reported (Codex CPR-F1)."""
    stopped = 0
    failed: list[str] = []
    for pid_file in sorted(base.rglob("postmaster.pid")):
        try:
            p = subprocess.run([str(Path(pg_bin) / "pg_ctl"), "stop", "-D", str(pid_file.parent),
                                "-m", "immediate"], capture_output=True, text=True,
                               timeout=STOP_TIMEOUT_S)
            ok = p.returncode == 0 and not pid_file.exists()
        except subprocess.TimeoutExpired:
            ok = False
        stopped += ok
        if not ok:
            failed.append(str(pid_file.parent))
    return {"ok": not failed, "stopped": stopped, "failed": failed}


def bounded_run(cmd: list[str], *, cwd: Path, env: dict[str, str], base: Path, pg_bin: str,
                timeout: float) -> tuple[int, str, str, bool, int, dict[str, Any]]:
    """Run `cmd` in its own process group, bounded by `timeout`. Whatever way it ends (normal
    exit, crashed worker, timeout, or an exception here) the group is killed, then the clusters
    left under `base` are stopped, and only then is `base` deleted: the discovery paths must
    outlive the stop. If any stop failed, `base` is KEPT (the paths are what a manual stop
    needs) and the failure is reported. Returns (exit or -9 on timeout, stdout, stderr,
    timed_out, pgid, cleanup) with cleanup = {ok, stopped, failed, base_kept}."""
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, start_new_session=True)
    timed_out = False
    stdout = stderr = ""
    cleanup: dict[str, Any] = {"ok": False, "stopped": 0, "failed": [], "base_kept": True}
    try:
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            stdout, stderr = proc.communicate()
    finally:
        # stragglers in the group (an orphaned xdist worker) go too; the leader is reaped
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
        if proc.poll() is None:
            proc.wait()
        cleanup = {**stop_clusters(base, pg_bin), "base_kept": True}
        if cleanup["ok"]:
            shutil.rmtree(base, ignore_errors=True)
            cleanup["base_kept"] = False
    return (-9 if timed_out else proc.returncode), stdout, stderr, timed_out, proc.pid, cleanup


#: Campaign exit code when a run's cluster cleanup failed: the campaign stops, so leftover
#: clusters do not accumulate across mutants (Codex CPR-F1).
CLEANUP_FAILED_EXIT = 4


def cleanup_failures(*runs: dict[str, Any]) -> list[str]:
    """The data directories whose stop failed, over the given run records."""
    return [d for r in runs if r and "cleanup" in r for d in r["cleanup"]["failed"]]


def cleanup_line(cleanup: dict[str, Any]) -> str:
    """One log line for a run's cluster cleanup."""
    if cleanup["ok"]:
        return f"cleanup ok: {cleanup['stopped']} cluster(s) stopped, basetemp removed"
    return (f"cleanup FAILED: data dirs not stopped {cleanup['failed']}; basetemp kept for a"
            " manual stop")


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
           f"--basetemp={base}", f"--junitxml={out / 'junit.xml'}", "-o", "junit_family=xunit1",
           "-o", f"faulthandler_timeout={ROW_FAULTHANDLER_S}"]
    t0 = time.time()
    # Own process group, bounded: a mutant that makes a row hang (an unbounded wait in a frozen
    # row) is stopped after MUTANT_TIMEOUT_S and reported as TIMEOUT, never counted as KILLED.
    # Clusters a crashed worker left are stopped on every exit path, before base goes.
    rc, stdout, stderr, timed_out, pgid, cleanup = bounded_run(
        cmd, cwd=hf, env=env, base=base, pg_bin=pg_bin, timeout=MUTANT_TIMEOUT_S)
    log = out / "pytest.log"
    log.write_text(f"command {' '.join(cmd)}\ncwd {hf}\nimport origin {origin}\n"
                   f"exit {rc}\ntimed_out {timed_out} after {MUTANT_TIMEOUT_S}s\n"
                   f"{cleanup_line(cleanup)}\n{stdout}\n{stderr}")
    outcomes = junit_outcomes(out / "junit.xml")
    return {"exit": rc, "timed_out": timed_out, "pgid": pgid, "cleanup": cleanup,
            "origin": origin,
            "child_src": child_src,
            "seconds": round(time.time() - t0, 1), "outcomes": outcomes,
            "tail": (stdout.strip().splitlines() or [""])[-1],
            "log_sha256": hashlib.sha256(log.read_bytes()).hexdigest()}


def verdict_for(m: Mutant, r: dict[str, Any], origin_ok: bool) -> tuple[str, list[str]]:
    """KILLED only with the declared witness: a target row FAILED in its call phase at the
    expected frame/message. Setup/teardown/collection errors and failures elsewhere never earn
    credit (H-G1). Returns (verdict, the witnesses that matched)."""
    if not origin_ok:
        return "INVALID_ORIGIN", []
    if r["timed_out"]:
        return "TIMEOUT", []
    outcomes: list[dict[str, Any]] = r["outcomes"]
    hits = [f"{o['row'].split('::')[-1]} @ {needle}" for prefix, needle in m.witness
            for o in outcomes
            if o["outcome"] == "FAILED" and o["row"].startswith(prefix)
            and (any(needle in f for f in o["frames"]) or needle in o["message"])]
    if hits:
        return "KILLED", hits
    if any(o["outcome"].startswith("ERROR") for o in outcomes):
        return "SETUP_ERROR", []
    if any(o["outcome"] == "FAILED" for o in outcomes):
        return ("OFF_TARGET" if m.witness else "UNWITNESSED"), []
    return "SURVIVED", []


def remeasure(src: Path, out: Path, profile: str, pg_bin: str) -> dict[str, Any]:
    """Re-measure `profile` in the scratch tree with the mutant interpreter, so the install
    pins (POINTS, SEALED_READY_DIGEST) are the mutant's own and an install mismatch cannot
    stand in for the row's oracle. Records the pins before and after."""
    hf = src.parent
    target = src / "haloflow" / "synthetic" / f"installed_profile_{profile.replace('-', '_')}.py"

    def pins() -> dict[str, str]:
        text = target.read_text()
        return {k: (re.search(rf'^{k}: Final = "([0-9a-f]+)"', text, re.M) or ["", ""])[1]
                for k in ("PROFILE_ID", "SEALED_READY_DIGEST")} | {
            "sha256": hashlib.sha256(text.encode()).hexdigest()}

    before = pins()
    env = {"PATH": "/usr/bin:/bin", "PYTHONPATH": str(src), "HALOFLOW_SYNTHETIC_PG_BIN": pg_bin,
           "PYTHONDONTWRITEBYTECODE": "1"}
    py = out / "venv" / "bin" / "python"
    t0 = time.time()
    p = subprocess.run([str(py), "-B", str(hf / "scripts" / "b2_measure_profile.py"),
                        "--profile", profile], cwd=hf / "scripts", env=env, capture_output=True,
                       text=True, timeout=MUTANT_TIMEOUT_S)
    (out / "remeasure.log").write_text(f"exit {p.returncode}\n{p.stdout}\n{p.stderr}")
    return {"profile": profile, "exit": p.returncode, "seconds": round(time.time() - t0, 1),
            "before": before, "after": pins(), "tail": (p.stdout.strip().splitlines() or [""])[-1]}


def run_probe(out: Path, code: str) -> dict[str, Any]:
    py = out / "venv" / "bin" / "python"
    p = subprocess.run([str(py), "-I", "-c", code], cwd="/", capture_output=True, text=True)
    (out / "probe.log").write_text(f"exit {p.returncode}\n{p.stdout}\n{p.stderr}")
    return {"exit": p.returncode, "stdout": p.stdout[-2000:], "stderr": p.stderr[-2000:]}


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
    # the control runs EVERY target row unmutated (each witness row must pass without the fault)
    ctl = run_rows(wt, ctl_src, tuple(rows), ctl_out, a.python, a.pg_bin)
    res["control"] = ctl
    print("control exit", ctl["exit"], ctl["tail"], flush=True)
    if failed := cleanup_failures(ctl):
        (a.out / "results.json").write_text(json.dumps(res, indent=1))
        print("CLEANUP FAILED (campaign stopped; stop these by hand)", failed, flush=True)
        return CLEANUP_FAILED_EXIT
    ctl_bad = [o["row"] for o in ctl["outcomes"] if o["outcome"] != "PASSED"]  # type: ignore[attr-defined]
    if ctl["exit"] != 0 or ctl_bad or not str(ctl["origin"]).startswith(str(ctl_src)):
        (a.out / "results.json").write_text(json.dumps(res, indent=1))
        print("CONTROL FAILED", flush=True)
        return 2
    shutil.rmtree(ctl_src.parent)
    mutants: list[dict[str, object]] = []
    for m in chosen:
        mout = a.out / m.mid
        src = scratch(wt, mout)
        edits = apply(src, m)
        extra: dict[str, Any] = {}
        if m.remeasure or m.probe:
            venv_for(src, mout, a.python)
        if m.probe:
            extra["probe"] = run_probe(mout, m.probe)
        if m.remeasure:
            extra["remeasure"] = remeasure(src, mout, m.remeasure, a.pg_bin)
        hits: list[str] = []
        r: dict[str, Any]
        if (m.probe and extra["probe"]["exit"] != 0) or (
                m.remeasure and extra["remeasure"]["exit"] != 0):
            verdict, r = "PRESTEP_FAILED", {"outcomes": [], "tail": "prestep failed"}
        else:
            r = run_rows(wt, src, m.rows, mout, a.python, a.pg_bin)
            verdict, hits = verdict_for(m, r, str(r["origin"]).startswith(str(src)))
        rec = {"mutant": m.mid, "family": m.family, "change": m.change, "path": m.path,
               "edits": [{"old": o, "new": n} for o, n in m.edits], "append": m.append,
               "applied": edits, "rows": list(m.rows),
               "witness": [list(w) for w in m.witness], "verdict": verdict,
               "witness_hits": hits, **extra, **r}
        mutants.append(rec)
        print(m.mid, verdict, hits[:2], r["tail"], flush=True)
        shutil.rmtree(src.parent)
        res["mutants"] = mutants
        (a.out / "results.json").write_text(json.dumps(res, indent=1))
        if failed := cleanup_failures(r):
            print("CLEANUP FAILED (campaign stopped; stop these by hand)", failed, flush=True)
            return CLEANUP_FAILED_EXIT
    lines = ["| Mutant | Family | Change | Verdict | Witness hit | Non-passing rows"
             " (phase, crash frame, message) |", "|---|---|---|---|---|---|"]
    for rec in mutants:
        oc = rec["outcomes"]
        assert isinstance(oc, list)
        fails = "; ".join(f"{o['outcome']} {o['row'].split('::')[-1]} @ {o['crash']} -"
                          f" {o['message'][:100]}" for o in oc if o["outcome"] != "PASSED")
        hit = "; ".join(rec["witness_hits"])  # type: ignore[arg-type]
        lines.append(f"| {rec['mutant']} | {rec['family']} | {rec['change']} | {rec['verdict']}"
                     f" | {hit} | {fails.replace('|', '/')} |")
    killed = sum(1 for rec in mutants if rec["verdict"] == "KILLED")
    lines.append(f"\n{killed}/{len(mutants)} killed; control exit {ctl['exit']} at head {head}")
    (a.out / "RESULTS.md").write_text("\n".join(lines) + "\n")
    print(f"{killed}/{len(mutants)} killed", flush=True)
    return 0 if killed == len(mutants) else 1


if __name__ == "__main__":
    sys.exit(main())
