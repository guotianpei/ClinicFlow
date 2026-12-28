#!/usr/bin/env bash
# CP2-2a gate reachability harness -- rows 2A-C07..C11 (architecture v4 §6.2).
#
# Evidence label for every row (amended 2026-11-20, Codex ALIGN 3e007128): "separate
# harness invocation in a dedicated reachability job of the same workflow run, at the
# same commit, with the same verified install and PostgreSQL 17 service as the gate job,
# executing the resolved gate commands". This harness never claims that the gate step
# itself observed a specimen. (Before 2026-11-20 it ran as a step of the gate job; the
# full harness had grown past the hosted 6 h job limit, run 44661617305.)
#
# It runs from haloflow/ in each verify-m01-reach matrix job, one --rows group per job:
#
#   scripts/gate-reachability.sh --venv "$VENV" --rows lint-type \
#       --workflow ../.github/workflows/m01.yml --evidence "$RUNNER_TEMP/gate-evidence"
#
# --rows selects one group; every row of that group runs unchanged:
#   lint-type  2A-C07 (ci + make lint) and 2A-C08 (ci + make type), and 2A-F03
#   test-ci    2A-C09 through the resolved CI test command
#   test-make  2A-C09 through `make test`
#   test-unit  2A-C09 through `make test-unit`
#   all        every group above, in this order (the default; local use)
# Command resolution (2A-C10) and the clean-tree checks (2A-C11) run in every group.
#
# --part a|b (only with --rows test-ci or test-make; default full) splits that C09 row
# across two jobs so that no job runs the full gate test command more than twice
# (amended 2026-12-06, P1; run 47611158934 hit the hosted 6 h limit with four runs):
#   a     the clean baseline, then the m02 specimen run
#   b     the m01 specimen run, then the clean post-run
#   full  all four, in this order (the default)
# Every run is still the resolved, unchanged gate command; C10 and C11 run in both parts.
#
# Amendment P2 (2026-12-26, Codex REVISE e0e1e902; run 51930131314 hit the 6 h limit in
# test-make b): --part a1|a2|b1|b2, only with --rows test-make, ONE full Make run each:
#   a1    the clean baseline
#   a2    the m02 specimen run, then the bounded same-environment recovery (P2-R)
#   b1    the m01 specimen run, then the bounded same-environment recovery (P2-R)
#   b2    an independent clean control (NOT a post-run: it does not follow b1)
# P2-R runs the real Make target over RECOVERY_PATHS only; it replaces the same-job full
# post-run of part b with a bounded observation (see RECOVERY_PATHS) whose pass predicate is
# ci/ci_recovery_check.py (v1r2, P2-R3). a, b and full are unchanged; test-ci keeps a/b/full.
#
# Command resolution fails closed (2A-C10). Each gate `run:` line in the
# workflow must be preceded by exactly one marker comment:
#     # gate-reachability: lint | type | test
# A missing marker, a duplicated marker, a marker not followed by a single-line
# `- run:`, or a resolved command that does not start with the expected tool
# makes the harness exit nonzero before it runs any gate.
#
# Specimen bytes are generated at run time and nothing is committed. A trap
# removes every specimen on any exit. `git status --porcelain` must be empty
# before and after the run (2A-C11).
#
# Self-test (2A-C10/C11 negative controls):
#   scripts/gate-reachability.sh --selftest --venv "$VENV" \
#       --workflow ../.github/workflows/m01.yml --evidence DIR

set -uo pipefail

VENV_DIR=""
WORKFLOW=""
EVIDENCE=""
MODE="run"
RESOLVE_ONLY=0
AGREEMENT_ONLY=0
ROWS="all"
PART="full"

while [ $# -gt 0 ]; do
    case "$1" in
        --venv) VENV_DIR="$2"; shift 2 ;;
        --workflow) WORKFLOW="$2"; shift 2 ;;
        --evidence) EVIDENCE="$2"; shift 2 ;;
        --selftest) MODE="selftest"; shift ;;
        --resolve-only) RESOLVE_ONLY=1; shift ;;
        --agreement-only) AGREEMENT_ONLY=1; shift ;;
        --rows) ROWS="$2"; shift 2 ;;
        --part) PART="$2"; shift 2 ;;
        *) echo "gate-reachability: unknown argument $1" >&2; exit 2 ;;
    esac
done

case "$ROWS" in
    all|lint-type|test-ci|test-make|test-unit) ;;
    *) echo "gate-reachability: unknown --rows $ROWS" >&2; exit 2 ;;
esac
case "$PART" in
    full|a|b|a1|a2|b1|b2) ;;
    *) echo "gate-reachability: unknown --part $PART" >&2; exit 2 ;;
esac
case "$PART" in
    a1|a2|b1|b2)
        if [ "$ROWS" != "test-make" ]; then
            echo "gate-reachability: --part $PART needs --rows test-make" >&2
            exit 2
        fi ;;
esac
if [ "$PART" != "full" ] && [ "$ROWS" != "test-ci" ] && [ "$ROWS" != "test-make" ]; then
    echo "gate-reachability: --part $PART needs --rows test-ci or test-make" >&2
    exit 2
fi
if [ "$MODE" = "selftest" ] && { [ "$ROWS" != "all" ] || [ "$PART" != "full" ]; }; then
    echo "gate-reachability: --selftest takes no --rows or --part" >&2
    exit 2
fi
want() { [ "$ROWS" = "all" ] || [ "$ROWS" = "$1" ]; }
if [ -z "$VENV_DIR" ] || [ -z "$WORKFLOW" ] || [ -z "$EVIDENCE" ]; then
    echo "gate-reachability: --venv, --workflow and --evidence are required" >&2
    exit 2
fi
if [ ! -f "Makefile" ] || [ ! -d "src/haloflow" ]; then
    echo "gate-reachability: run from the haloflow/ directory" >&2
    exit 2
fi

mkdir -p "$EVIDENCE"
LOG="$EVIDENCE/gate-reachability.log"
export VENV="$VENV_DIR"

log() { printf '%s\n' "$*" | tee -a "$LOG"; }
die() { log "FAIL: $*"; exit 1; }

# --- 2A-C10: fail-closed command resolution ---------------------------------

# resolve_gate <workflow> <gate> <expected-prefix>; prints the command.
resolve_gate() {
    local workflow="$1" gate="$2" prefix="$3"
    local marker="# gate-reachability: $gate"
    local count
    count=$(grep -cE "^[[:space:]]*${marker}[[:space:]]*$" "$workflow")
    if [ "$count" != "1" ]; then
        echo "marker '$marker' found $count times" >&2
        return 1
    fi
    local next
    next=$(grep -A1 -E "^[[:space:]]*${marker}[[:space:]]*$" "$workflow" | tail -n 1)
    if ! printf '%s' "$next" | grep -qE '^[[:space:]]*- run: [^>|]'; then
        echo "marker '$marker' is not followed by a single-line '- run:'" >&2
        return 1
    fi
    local command
    command=$(printf '%s' "$next" | sed -E 's/^[[:space:]]*- run: //')
    case "$command" in
        "$prefix"*) printf '%s\n' "$command" ;;
        *) echo "gate '$gate' resolved to a command not starting with '$prefix'" >&2; return 1 ;;
    esac
}

# The expected prefixes are literal `$VENV/...` text from the workflow.
# shellcheck disable=SC2016
resolve_all() {
    local workflow="$1"
    LINT_CMD=$(resolve_gate "$workflow" lint '$VENV/bin/ruff check ') || return 1
    TYPE_CMD=$(resolve_gate "$workflow" type '$VENV/bin/mypy ') || return 1
    TEST_CMD=$(resolve_gate "$workflow" test '$VENV/bin/pytest ') || return 1
}

# --- 2A-C12 (PT): worker-count agreement -------------------------------------
#
# A resolved test line containing `-n <N>` requires HALOFLOW_TEST_WORKERS=<N> for
# --rows test-ci; every other row (and a test line without -n) requires the variable
# ABSENT (absent, not empty). A mismatch is logged as `C12: ...` and exits nonzero before
# any gate command runs. Sets C12_MSG; returns 1 on a mismatch.
check_agreement() {
    local n set=0 value=""
    n=$(printf '%s' "$TEST_CMD" | sed -nE 's/^(.* )?-n ([^ ]+)( .*)?$/\2/p')
    if [ "${HALOFLOW_TEST_WORKERS+x}" = "x" ]; then set=1; value="$HALOFLOW_TEST_WORKERS"; fi
    if [ "$ROWS" = "test-ci" ] && [ -n "$n" ]; then
        if ! printf '%s' "$n" | grep -qE '^[1-9][0-9]*$'; then
            C12_MSG="C12: resolved test line has '-n $n'; a numeric worker count is required"
            return 1
        fi
        if [ "$set" != "1" ]; then
            C12_MSG="C12: resolved test line has '-n $n' but HALOFLOW_TEST_WORKERS is absent; --rows test-ci requires HALOFLOW_TEST_WORKERS=$n"
            return 1
        fi
        if [ "$value" != "$n" ]; then
            C12_MSG="C12: resolved test line has '-n $n' but HALOFLOW_TEST_WORKERS='$value'; --rows test-ci requires HALOFLOW_TEST_WORKERS=$n"
            return 1
        fi
        C12_MSG="C12: agreement ok (--rows test-ci, -n $n, HALOFLOW_TEST_WORKERS=$value)"
        return 0
    fi
    if [ "$set" = "1" ]; then
        C12_MSG="C12: HALOFLOW_TEST_WORKERS must be absent for --rows $ROWS (it is set to '$value'; resolved test line: ${n:+-n $n}${n:-no -n})"
        return 1
    fi
    C12_MSG="C12: agreement ok (--rows $ROWS, HALOFLOW_TEST_WORKERS absent)"
    return 0
}

# --- self-test -------------------------------------------------------------

if [ "$MODE" = "selftest" ]; then
    : > "$LOG"
    tmp=$(mktemp -d)
    trap 'rm -rf "$tmp"' EXIT
    resolve_all "$WORKFLOW" || die "selftest: the real workflow does not resolve"
    log "selftest: real workflow resolves (positive control)"

    # C10a missing marker, C10b duplicated marker, C10c wrong tool.
    grep -vE '# gate-reachability: lint' "$WORKFLOW" > "$tmp/missing.yml"
    sed -E 's/(# gate-reachability: type)/\1\n      \1/' "$WORKFLOW" > "$tmp/duplicate.yml"
    # shellcheck disable=SC2016
    sed -E 's#\$VENV/bin/mypy #$VENV/bin/true #' "$WORKFLOW" > "$tmp/wrongtool.yml"
    for case in missing duplicate wrongtool; do
        if resolve_all "$tmp/$case.yml" 2>>"$LOG"; then
            die "selftest C10 $case: resolution did not fail closed"
        fi
        log "selftest C10 $case: failed closed (expected)"
    done

    # C11 injected failure: the trap must remove the specimen, and git status
    # must stay clean.
    before=$(git status --porcelain)
    [ -z "$before" ] || die "selftest C11: working tree not clean before"
    # PT: the C11 run is pinned to --rows lint-type with HALOFLOW_TEST_WORKERS unset, so the
    # C12 agreement check (which a parallel gate line would trip first) cannot stand in for
    # the injected failure; the injected failure itself must be in the log.
    env -u HALOFLOW_TEST_WORKERS GATE_HARNESS_INJECT_FAILURE=after-first-specimen \
        "$0" --rows lint-type --venv "$VENV_DIR" --workflow "$WORKFLOW" \
        --evidence "$tmp/inject" >>"$LOG" 2>&1
    rc=$?
    [ "$rc" != "0" ] || die "selftest C11: injected failure did not fail the harness"
    grep -q "injected failure after writing" "$tmp/inject/gate-reachability.log" \
        || die "selftest C11: the injected failure was not reached"
    after=$(git status --porcelain)
    [ -z "$after" ] || die "selftest C11: specimen left behind: $after"
    for leftover in src/haloflow/m02/_c07_specimen.py src/haloflow/m01/_c07_twin.py \
        src/haloflow/m02/_c08_specimen.py src/haloflow/m01/_c08_twin.py \
        tests/m02/test_c09_specimen.py tests/m01/test_c09_twin.py; do
        [ ! -e "$leftover" ] || die "selftest C11: $leftover remains"
    done
    log "selftest C11: injected failure exited $rc; trap removed specimens; tree clean"

    # P1 part argument. Positive control: each C09 part is accepted and recorded
    # (--resolve-only runs no gate). Negative controls: an unknown part, or a part with a
    # non-C09 row, is refused (exit 2) with its own message before anything runs; a
    # generic "unknown argument" refusal does not count.
    for args in "--rows test-ci --part a" "--rows test-ci --part b" \
        "--rows test-make --part a" "--rows test-make --part b" \
        "--rows test-make --part a1" "--rows test-make --part a2" \
        "--rows test-make --part b1" "--rows test-make --part b2"; do
        rm -rf "$tmp/part-ok"
        # shellcheck disable=SC2086
        "$0" $args --resolve-only --venv "$VENV_DIR" --workflow "$WORKFLOW" \
            --evidence "$tmp/part-ok" >>"$LOG" 2>&1
        rc=$?
        [ "$rc" = "0" ] || die "selftest P1 '$args': not accepted (exit $rc)"
        grep -qx "part: ${args##* }" "$tmp/part-ok/gate-reachability.log" \
            || die "selftest P1 '$args': part not recorded"
        log "selftest P1 '$args': accepted and recorded (positive control)"
    done
    for case in "--rows test-ci --part c|unknown --part c" \
        "--rows test-unit --part a|--part a needs --rows test-ci or test-make" \
        "--rows lint-type --part b|--part b needs --rows test-ci or test-make" \
        "--rows all --part a|--part a needs --rows test-ci or test-make" \
        "--rows test-unit --part a1|--part a1 needs --rows test-make" \
        "--rows test-ci --part a2|--part a2 needs --rows test-make" \
        "--rows test-ci --part b2|--part b2 needs --rows test-make" \
        "--rows test-make --part b3|unknown --part b3"; do
        args="${case%%|*}"; want_msg="${case#*|}"
        # shellcheck disable=SC2086
        msg=$("$0" $args --venv "$VENV_DIR" --workflow "$WORKFLOW" \
            --evidence "$tmp/part" 2>&1)
        rc=$?
        printf '%s\n' "$msg" >> "$LOG"
        [ "$rc" = "2" ] || die "selftest P1 '$args': expected exit 2, got $rc"
        printf '%s' "$msg" | grep -qF -- "$want_msg" \
            || die "selftest P1 '$args': refused without the part message"
        log "selftest P1 '$args': refused (exit 2, '$want_msg')"
    done
    # P2 phase selection (PS) and cleanup (CL) (amendment P2 v1r1, Codex REVISE e0e1e902).
    # A bounded execution fixture: a PATH shim `make` records every invocation as
    # "<target> <kind>" (kind: clean, m02, m01, or recovery-<specimen present> when TEST_PATHS
    # is overridden), prints `FAILED <node>` and exits 1 while a C09 specimen exists, else
    # prints "3 passed" and exits 0. With TEST_PATHS overridden (the P2-R recovery) the shim
    # honours the recovery invocation's own reporting (amendment P2 v1r2, Codex REVISE ec276723
    # P2-R3): PYTEST_ADDOPTS=--collect-only prints node lines and the pytest count line (kind
    # collect-<specimen present>); PYTEST_ADDOPTS=--junitxml=<file> writes that JUnit file
    # (kind recovery-<specimen present>). SHIM_MODE: ok; miss (specimen run passes); recfail
    # (recovery exits 1); recempty (exit 0, nothing collected or run); recskip (exit 0, the
    # database node skipped); recsubset (exit 0, a collected node not executed); recnom02
    # (exit 0, only the M01 harness node); nodb (ok, but HALOFLOW_TEST_DATABASE_URL unset).
    # No real suite runs here.
    mkdir -p "$tmp/bin"
    cat > "$tmp/bin/make" <<'SHIM'
#!/usr/bin/env bash
target=""; rec=0
for a in "$@"; do
    case "$a" in VENV=*) ;; TEST_PATHS=*) rec=1 ;; *) target="$a" ;; esac
done
spec=none
[ -e tests/m02/test_c09_specimen.py ] && spec=m02
[ -e tests/m01/test_c09_twin.py ] && spec=m01
mode="${SHIM_MODE:-ok}"
if [ "$rec" = "1" ]; then
    case "${PYTEST_ADDOPTS:-}" in
        *--collect-only*) kind="collect-$spec" ;;
        *) kind="recovery-$spec" ;;
    esac
elif [ "$spec" = "none" ]; then kind=clean
else kind="$spec"; fi
printf '%s %s\n' "$target" "$kind" >> "$SHIM_LOG"
if [ "$spec" != "none" ] && [ "$rec" = "0" ]; then
    if [ "$mode" = "miss" ]; then echo "3 passed"; exit 0; fi
    node=tests/m02/test_c09_specimen.py
    [ "$spec" = "m01" ] && node=tests/m01/test_c09_twin.py
    echo "FAILED $node::test_specimen - assert 1 == 2"; exit 1
fi
if [ "$rec" = "1" ]; then
    n1=tests/m01/test_gateway_postgres.py::test_db
    n2=tests/m02/test_m02_db.py::test_db
    n3=tests/m02/test_m02_db.py::test_more
    case "$kind" in
        collect-*)
            case "$mode" in
                recempty) echo "no tests collected in 0.01s" ;;
                recsubset) printf '%s\n' "$n1" "$n2" "$n3" "" "3 tests collected in 0.01s" ;;
                recnom02) printf '%s\n' "$n1" "" "1 test collected in 0.01s" ;;
                *) printf '%s\n' "$n1" "$n2" "" "2 tests collected in 0.01s" ;;
            esac
            exit 0 ;;
    esac
    if [ "$mode" = "recfail" ]; then
        echo "FAILED $n2 - injected"; exit 1
    fi
    xml="${PYTEST_ADDOPTS#*--junitxml=}"; xml="${xml%% *}"
    c1='<testcase classname="tests.m01.test_gateway_postgres" name="test_db"/>'
    c2='<testcase classname="tests.m02.test_m02_db" name="test_db"/>'
    c2s='<testcase classname="tests.m02.test_m02_db" name="test_db"><skipped message="db"/></testcase>'
    case "$mode" in
        recempty) cases="" ;;
        recskip) cases="$c1$c2s" ;;
        recnom02) cases="$c1" ;;
        *) cases="$c1$c2" ;;
    esac
    printf '<?xml version="1.0" encoding="utf-8"?><testsuites><testsuite name="pytest">%s</testsuite></testsuites>\n' \
        "$cases" > "$xml"
    echo "shim recovery ($mode)"; exit 0
fi
echo "3 passed"; exit 0
SHIM
    chmod +x "$tmp/bin/make"
    # ps_run <part> <mode> -> sets PS_RC, PS_SEQ (invocations joined by ';'), PS_OUT
    ps_run() {
        local db=(HALOFLOW_TEST_DATABASE_URL="postgresql://shim@127.0.0.1:1/haloflow_test_shim")
        [ "$2" = "nodb" ] && db=(-u HALOFLOW_TEST_DATABASE_URL)
        rm -rf "$tmp/ps" "$tmp/ps.log"; : > "$tmp/ps.log"
        PS_OUT=$(env -u HALOFLOW_TEST_WORKERS "${db[@]}" PATH="$tmp/bin:$PATH" \
            SHIM_LOG="$tmp/ps.log" SHIM_MODE="$2" "$0" --rows test-make --part "$1" \
            --venv "$VENV_DIR" --workflow "$WORKFLOW" --evidence "$tmp/ps" 2>&1)
        PS_RC=$?
        PS_SEQ=$(paste -sd ';' "$tmp/ps.log")
        printf '%s\n' "$PS_OUT" >> "$LOG"
    }
    for case in "a1|test clean" "a2|test m02;test collect-none;test recovery-none" \
        "b1|test m01;test collect-none;test recovery-none" "b2|test clean" \
        "a|test clean;test m02" "b|test m01;test clean" \
        "full|test clean;test m02;test m01;test clean"; do
        part="${case%%|*}"; want_seq="${case#*|}"
        ps_run "$part" ok
        [ "$PS_RC" = "0" ] || die "selftest PS '$part': harness exited $PS_RC"
        [ "$PS_SEQ" = "$want_seq" ] \
            || die "selftest PS '$part': invocations '$PS_SEQ', expected '$want_seq'"
        grep -qx "PASS (test-make, part $part)" "$tmp/ps/gate-reachability.log" \
            || die "selftest PS '$part': no PASS line"
        case "$part" in
            a2|b1) grep -q "recovery clean (collected 2, passed 2, skipped 0" \
                       "$tmp/ps/gate-reachability.log" \
                       || die "selftest PS '$part': no recovery node record in the log" ;;
        esac
        [ -z "$(git status --porcelain)" ] || die "selftest PS '$part': tree not clean"
        log "selftest PS '$part': invocations '$PS_SEQ' (positive control)"
    done
    for case in "a2|miss|specimen not detected|test m02" \
        "b1|miss|specimen not detected|test m01" \
        "a2|recfail|recovery run exited|test m02;test collect-none;test recovery-none" \
        "b1|recfail|recovery run exited|test m01;test collect-none;test recovery-none" \
        "a2|recempty|no node|test m02;test collect-none;test recovery-none" \
        "b1|recempty|no node|test m01;test collect-none;test recovery-none" \
        "a2|recskip|skipped|test m02;test collect-none;test recovery-none" \
        "b1|recskip|skipped|test m01;test collect-none;test recovery-none" \
        "a2|recsubset|not executed|test m02;test collect-none;test recovery-none" \
        "b1|recnom02|tests/m02/|test m01;test collect-none;test recovery-none" \
        "a2|nodb|HALOFLOW_TEST_DATABASE_URL|test m02;test collect-none;test recovery-none"; do
        IFS='|' read -r part mode want_msg want_seq <<< "$case"
        ps_run "$part" "$mode"
        [ "$PS_RC" != "0" ] || die "selftest PS '$part' $mode: fault accepted"
        grep -q "FAIL: .*$want_msg" "$tmp/ps/gate-reachability.log" \
            || die "selftest PS '$part' $mode: no '$want_msg' failure"
        [ "$PS_SEQ" = "$want_seq" ] \
            || die "selftest PS '$part' $mode: invocations '$PS_SEQ', expected '$want_seq'"
        [ -z "$(git status --porcelain)" ] || die "selftest CL '$part' $mode: tree not clean"
        log "selftest PS/CL '$part' $mode: refused at '$want_msg', tree clean (negative control)"
    done
    for part in a2 b1; do
        rm -rf "$tmp/cl"
        env -u HALOFLOW_TEST_WORKERS PATH="$tmp/bin:$PATH" SHIM_LOG="$tmp/cl.log" \
            GATE_HARNESS_INJECT_FAILURE=after-first-specimen "$0" --rows test-make \
            --part "$part" --venv "$VENV_DIR" --workflow "$WORKFLOW" \
            --evidence "$tmp/cl" >>"$LOG" 2>&1
        rc=$?
        [ "$rc" != "0" ] || die "selftest CL '$part': injected failure did not fail"
        grep -q "injected failure after writing" "$tmp/cl/gate-reachability.log" \
            || die "selftest CL '$part': the injected failure was not reached"
        [ -z "$(git status --porcelain)" ] || die "selftest CL '$part': specimen left behind"
        log "selftest CL '$part': injected failure exited $rc; specimen removed; tree clean"
    done
    # C12 agreement (PT). A parallel copy of the workflow's test line (`-n 2` added when
    # the line has none) and a serial copy (any `-n <N>` removed). Each case runs the real
    # harness with --agreement-only (resolution and C12 only; no gate command runs).
    # shellcheck disable=SC2016
    sed -E '/# gate-reachability: test/{n;s/ -n [^ ]+//;s/$/ -n 2/;}' "$WORKFLOW" > "$tmp/par.yml"
    # shellcheck disable=SC2016
    sed -E '/# gate-reachability: test/{n;s/ -n [^ ]+//;}' "$WORKFLOW" > "$tmp/ser.yml"
    for case in "par.yml|test-ci|2|0" "par.yml|test-ci|-|1" "par.yml|test-ci|3|1" \
        "par.yml|test-ci||1" "par.yml|test-make|2|1" "par.yml|test-unit|-|0" \
        "ser.yml|test-ci|2|1" "ser.yml|test-ci|-|0" "ser.yml|lint-type||1"; do
        IFS='|' read -r wf rows workers want_fail <<< "$case"
        if [ "$workers" = "-" ]; then
            shown="<absent>"
            msg=$(env -u HALOFLOW_TEST_WORKERS "$0" --rows "$rows" --agreement-only \
                --venv "$VENV_DIR" --workflow "$tmp/$wf" --evidence "$tmp/c12" 2>&1)
        else
            shown="'$workers'"
            msg=$(HALOFLOW_TEST_WORKERS="$workers" "$0" --rows "$rows" --agreement-only \
                --venv "$VENV_DIR" --workflow "$tmp/$wf" --evidence "$tmp/c12" 2>&1)
        fi
        rc=$?
        printf '%s\n' "$msg" >> "$LOG"
        label="$wf --rows $rows HALOFLOW_TEST_WORKERS=$shown"
        if [ "$want_fail" = "1" ]; then
            [ "$rc" != "0" ] || die "selftest C12 $label: mismatch accepted"
            printf '%s' "$msg" | grep -q "C12: " || die "selftest C12 $label: no C12 message"
            if printf '%s' "$msg" | grep -q "C12: agreement ok"; then
                die "selftest C12 $label: refused and accepted at once"
            fi
            log "selftest C12 $label: refused (exit $rc, expected)"
        else
            [ "$rc" = "0" ] || die "selftest C12 $label: agreement refused (exit $rc)"
            printf '%s' "$msg" | grep -q "C12: agreement ok" \
                || die "selftest C12 $label: no agreement line"
            log "selftest C12 $label: accepted (positive control)"
        fi
    done
    log "SELFTEST PASS"
    exit 0
fi

# --- run -------------------------------------------------------------------

: > "$LOG"
log "evidence label: separate harness invocation in a dedicated reachability job of the same workflow run, same commit, same verified install and PostgreSQL 17 service, executing the resolved gate commands"
log "rows: $ROWS"
log "part: $PART"
resolve_all "$WORKFLOW" 2>>"$LOG" || die "C10: gate command resolution failed closed"
log "commit: $(git rev-parse HEAD 2>/dev/null || echo unknown)"
log "resolved lint: $LINT_CMD"
log "resolved type: $TYPE_CMD"
log "resolved test: $TEST_CMD"
log "python: $("$VENV/bin/python" --version 2>&1)"
log "ruff: $("$VENV/bin/ruff" --version 2>&1)"
log "mypy: $("$VENV/bin/mypy" --version 2>&1)"
log "pytest: $("$VENV/bin/pytest" --version 2>&1 | head -n 1)"
if [ "$RESOLVE_ONLY" = "1" ]; then
    exit 0
fi
check_agreement || die "$C12_MSG"
log "$C12_MSG"
if [ "$AGREEMENT_ONLY" = "1" ]; then
    exit 0
fi

SPECIMENS=()
cleanup() {
    local path
    for path in "${SPECIMENS[@]:-}"; do
        [ -n "$path" ] && rm -f "$path"
    done
}
trap cleanup EXIT

status=$(git status --porcelain)
[ -z "$status" ] || die "C11: working tree not clean before the run: $status"

# run_capture <label> <command...>; sets OUT and RC, never swallows the status.
run_capture() {
    local label="$1"; shift
    local t0=$SECONDS
    OUT=$("$@" 2>&1)
    RC=$?
    printf '%s\n' "--- $label (exit $RC, $((SECONDS - t0))s) ---" "$OUT" >> "$LOG"
}

write_specimen() {
    local path="$1" content="$2"
    [ ! -e "$path" ] || die "specimen path already exists: $path"
    SPECIMENS+=("$path")
    printf '%s' "$content" > "$path"
    if [ "${GATE_HARNESS_INJECT_FAILURE:-}" = "after-first-specimen" ]; then
        log "injected failure after writing $path"
        exit 3
    fi
}

remove_specimen() { rm -f "$1"; }

expect_clean() {
    local label="$1"; shift
    run_capture "$label" "$@"
    [ "$RC" = "0" ] || die "$label: clean run exited $RC"
    log "$label: clean (exit 0)"
}

expect_detect() {
    local label="$1" needle1="$2" needle2="$3"; shift 3
    run_capture "$label" "$@"
    [ "$RC" != "0" ] || die "$label: specimen not detected (exit 0)"
    printf '%s' "$OUT" | grep -qF -- "$needle1" || die "$label: output lacks '$needle1'"
    printf '%s' "$OUT" | grep -qF -- "$needle2" || die "$label: output lacks '$needle2'"
    log "$label: detected (exit $RC; '$needle1'; '$needle2')"
}

expect_test_failure() {
    local label="$1" node="$2"; shift 2
    run_capture "$label" "$@"
    [ "$RC" != "0" ] || die "$label: specimen not detected (exit 0)"
    printf '%s' "$OUT" | grep -qF -- "FAILED $node" || die "$label: '$node' not reported failed"
    if printf '%s' "$OUT" | grep -qE "ERROR collecting|errors? during collection"; then
        die "$label: a collection error, not an assertion failure"
    fi
    log "$label: '$node' failed on its assertion (exit $RC)"
}

# P2-R (amendment P2, parts a2/b1): after the specimen run and its removal, the same Make
# recipe runs in the SAME job, on the same service, over the bounded path set below (only the
# path list is narrowed, through Make's command-line override). It is NOT the full-suite
# post-run: a leftover only a test outside this set would see is not caught, and the M01/M02
# fixtures reset the schemas/tenants they own before testing, so state they reset is not
# observed either. Pass predicate (v1r2, Codex REVISE ec276723 P2-R3): the recovery
# invocation's own reporting, through PYTEST_ADDOPTS only (the specimen gate command is
# unchanged), is checked by ci/ci_recovery_check.py: collected == executed node set, zero
# skipped/failed/errored, passing nodes in the M01 gateway harness and in tests/m02, and the
# database binding set (reported without credentials). The node record stays in the evidence.
RECOVERY_PATHS="tests/m01/test_gateway_postgres.py tests/m02"
RECOVERY_REQUIRE=(--require tests/m01/test_gateway_postgres.py --require tests/m02/)

expect_recovery() {
    local label="$1" spec="$2" target="$3" paths="$4" rdir msg t0
    [ ! -e "$spec" ] || die "$label: specimen $spec still present before recovery"
    rdir="$EVIDENCE/recovery-${spec//\//_}"
    mkdir -p "$rdir" || die "$label: cannot create $rdir"
    t0=$SECONDS
    run_capture "$label collect" env PYTEST_ADDOPTS="--collect-only" \
        make VENV="$VENV" "$target" TEST_PATHS="$paths"
    printf '%s\n' "$OUT" > "$rdir/collected.txt"
    [ "$RC" = "0" ] || die "$label: recovery collection exited $RC"
    run_capture "$label" env PYTEST_ADDOPTS="--junitxml=$rdir/junit.xml" \
        make VENV="$VENV" "$target" TEST_PATHS="$paths"
    [ "$RC" = "0" ] || die "$label: recovery run exited $RC"
    msg=$(python3 -I ci/ci_recovery_check.py --junit "$rdir/junit.xml" \
        --collected "$rdir/collected.txt" "${RECOVERY_REQUIRE[@]}" \
        --binding-env HALOFLOW_TEST_DATABASE_URL --out "$rdir/record.json" 2>&1)
    local rc=$?
    printf '%s\n' "--- $label check (exit $rc) ---" "$msg" >> "$LOG"
    [ "$rc" = "0" ] || die "$label: recovery check refused: $(printf '%s' "$msg" | tr '\n' ' ')"
    log "$label: recovery clean ($msg; $((SECONDS - t0))s)"
}

ci() { bash -c "$1"; }
mk() { make VENV="$VENV" "$1"; }

LINT_SPECIMEN=$'import os\n'
TYPE_SPECIMEN=$'x: int = "s"\n'
TEST_SPECIMEN=$'def test_specimen() -> None:\n    assert 1 == 2\n'

# --- 2A-C07: lint ------------------------------------------------------------
want lint-type && for path in ci:"$LINT_CMD" mk:lint; do
    kind="${path%%:*}"; target="${path#*:}"
    runner=( ci "$target" ); [ "$kind" = "mk" ] && runner=( mk "$target" )
    row="2A-C07${kind}"
    expect_clean "$row baseline" "${runner[@]}"
    for spec in src/haloflow/m02/_c07_specimen.py src/haloflow/m01/_c07_twin.py; do
        write_specimen "$spec" "$LINT_SPECIMEN"
        expect_detect "$row $spec" "$spec" "F401" "${runner[@]}"
        remove_specimen "$spec"
    done
    expect_clean "$row post-run" "${runner[@]}"
done

# --- 2A-C08: type ------------------------------------------------------------
want lint-type && for path in ci:"$TYPE_CMD" mk:type; do
    kind="${path%%:*}"; target="${path#*:}"
    runner=( ci "$target" ); [ "$kind" = "mk" ] && runner=( mk "$target" )
    row="2A-C08${kind}"
    expect_clean "$row baseline" "${runner[@]}"
    for spec in src/haloflow/m02/_c08_specimen.py src/haloflow/m01/_c08_twin.py; do
        write_specimen "$spec" "$TYPE_SPECIMEN"
        expect_detect "$row $spec" "$spec" "[assignment]" "${runner[@]}"
        printf '%s' "$OUT" | grep -qF "Incompatible types in assignment" \
            || die "$row $spec: mypy message missing"
        remove_specimen "$spec"
    done
    expect_clean "$row post-run" "${runner[@]}"
done

# --- 2A-C09: test ------------------------------------------------------------
for path in ci:"$TEST_CMD" mk:test mu:test-unit; do
    kind="${path%%:*}"; target="${path#*:}"
    case "$kind" in
        ci) want test-ci || continue ;;
        mk) want test-make || continue ;;
        mu) want test-unit || continue ;;
    esac
    runner=( ci "$target" ); [ "$kind" != "ci" ] && runner=( mk "$target" )
    row="2A-C09${kind}"
    case "$PART" in
        a|a2) specs=( tests/m02/test_c09_specimen.py ) ;;
        b|b1) specs=( tests/m01/test_c09_twin.py ) ;;
        a1|b2) specs=() ;;
        *) specs=( tests/m02/test_c09_specimen.py tests/m01/test_c09_twin.py ) ;;
    esac
    case "$PART" in full|a|a1) expect_clean "$row baseline" "${runner[@]}" ;; esac
    for spec in ${specs[@]+"${specs[@]}"}; do
        write_specimen "$spec" "$TEST_SPECIMEN"
        expect_test_failure "$row $spec" "$spec::test_specimen" "${runner[@]}"
        remove_specimen "$spec"
        case "$PART" in
            a2|b1) expect_recovery "$row $spec recovery" "$spec" "$target" "$RECOVERY_PATHS" ;;
        esac
    done
    case "$PART" in
        full|b) expect_clean "$row post-run" "${runner[@]}" ;;
        b2) expect_clean "$row independent clean control" "${runner[@]}" ;;
    esac
done

# --- 2A-F03 (via the C07 path lists): tests/conftest.py is in both lint scopes
if want lint-type; then
    printf '%s' "$LINT_CMD" | grep -qE '(^| )tests/conftest\.py( |$)' \
        || die "2A-F03: tests/conftest.py is not in the CI lint command"
    grep -E '^LINT_PATHS[[:space:]]*=' Makefile | grep -qE '(^| )tests/conftest\.py( |$)' \
        || die "2A-F03: tests/conftest.py is not in Makefile LINT_PATHS"
    log "2A-F03: tests/conftest.py is in the CI lint command and Makefile LINT_PATHS"
fi

status=$(git status --porcelain)
[ -z "$status" ] || die "C11: working tree not clean after the run: $status"
log "C11: working tree clean before and after"
log "PASS ($ROWS, part $PART)"
