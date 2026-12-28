"""CS identity rows ID01-ID31 (CS CP0 v1r2 section 4), except ID13/ID14 (the aggregate's
pre-checkout shell step, in test_cs_workflow.py).

``ci_identity.check(directory, resolved, results, run_id, attempt) -> list[str]`` (empty = pass);
``directory`` holds one subdirectory per downloaded artifact (named as the artifact) containing
``identity.json``. ``resolved`` = {"tested_sha", "head_sha", "base_sha", "tested_parents"}.
``stage`` is exercised through its CLI against real git repositories, including a depth-1 clone.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from cs_support import CI, ident

T = "d" * 40
HD = "c" * 40
BS = "b" * 40
RUN = "4242"
FULL = [
    ("verify-m01", None, None),
    ("verify-m01-reach", "lint-type", "full"),
    ("verify-m01-reach", "test-ci", "a"),
    ("verify-m01-reach", "test-ci", "b"),
    # amendment P2 (2026-12-26): four single-run Make parts replace test-make a/b
    ("verify-m01-reach", "test-make", "a1"),
    ("verify-m01-reach", "test-make", "a2"),
    ("verify-m01-reach", "test-make", "b1"),
    ("verify-m01-reach", "test-make", "b2"),
    ("verify-m01-reach", "test-unit", "full"),
    ("verify-m01-mutation", None, None),
    ("verify-m01-b2-mutation", None, None),
]
MAKE_PARTS = [("verify-m01-reach", "test-make", p) for p in ("a1", "a2", "b1", "b2")]
RESULTS = {
    "resolve": "success",
    "verify-m01": "success",
    "verify-m01-reach": "success",
    "verify-m01-mutation": "success",
    "verify-m01-b2-mutation": "success",
}
RESOLVED = {"tested_sha": T, "head_sha": HD, "base_sha": BS, "tested_parents": [BS, HD]}


def record(
    job: str,
    rows: str | None,
    part: str | None,
    *,
    kind: str = "full",
    attempt: str = "1",
    run_id: str = RUN,
    **over: Any,
) -> dict[str, Any]:
    r: dict[str, Any] = {
        "schema": 1,
        "kind": kind,
        "job": job,
        "rows": rows,
        "part": part,
        "tested_sha": T,
        "head_sha": HD,
        "base_sha": BS,
        "parents": [BS, HD],
        "run_id": run_id,
        "run_attempt": attempt,
    }
    r.update(over)
    return r


def put(d: Path, rec: dict[str, Any], name: str | None = None) -> None:
    if name is None:
        name = ident().artifact_name(
            rec["kind"], rec["job"], rec["rows"], rec["part"], rec["run_id"], rec["run_attempt"]
        )
    (d / name).mkdir(parents=True)
    (d / name / "identity.json").write_text(json.dumps(rec), encoding="utf-8")


def full_set(d: Path, attempt: str = "1", **over: Any) -> None:
    for j, r, p in FULL:
        put(d, record(j, r, p, attempt=attempt, **over))


def check(
    d: Path,
    *,
    resolved: dict[str, Any] | None = None,
    results: dict[str, str] | None = None,
    attempt: int = 1,
) -> list[str]:
    problems: list[str] = ident().check(d, resolved or RESOLVED, results or RESULTS, RUN, attempt)
    return problems


# --- inventory and names ---------------------------------------------------------------------


def test_cs_id00_inventory_and_names() -> None:
    i = ident()
    assert [tuple(e) for e in i.FULL_INVENTORY] == FULL
    assert tuple(i.ADVISORY) == ("verify-m01-scoped", None, None)
    assert (
        i.artifact_name("full", "verify-m01", None, None, RUN, "1")
        == f"cs-full-identity-verify-m01---{RUN}-1"
    )
    assert (
        i.artifact_name("full", "verify-m01-reach", "test-ci", "a", RUN, "2")
        == f"cs-full-identity-verify-m01-reach-test-ci-a-{RUN}-2"
    )
    assert (
        i.artifact_name("advisory", "verify-m01-scoped", None, None, RUN, "1")
        == f"cs-advisory-identity-verify-m01-scoped-{RUN}-1"
    )


# --- check: positive and ID01-ID12 -----------------------------------------------------------


def test_cs_id01_all_match_resolve_pass(tmp_path: Path) -> None:
    full_set(tmp_path)
    assert check(tmp_path) == []


@pytest.mark.parametrize(
    ("field", "value"), [("tested_sha", "e" * 40), ("head_sha", "e" * 40), ("base_sha", "e" * 40)]
)
def test_cs_id02_id04_one_job_differs_fails(tmp_path: Path, field: str, value: str) -> None:
    for j, r, p in FULL:
        over = {field: value} if (j, r, p) == ("verify-m01-reach", "test-make", "b1") else {}
        put(tmp_path, record(j, r, p, **over))
    problems = check(tmp_path)
    assert problems and any("test-make" in x and field in x for x in problems), problems


def test_cs_id05_missing_required_job_fails(tmp_path: Path) -> None:
    for j, r, p in FULL:
        if j != "verify-m01-mutation":
            put(tmp_path, record(j, r, p))
    problems = check(tmp_path)
    assert any("verify-m01-mutation" in x for x in problems), problems


def test_cs_id06_malformed_identity_file_fails(tmp_path: Path) -> None:
    full_set(tmp_path)
    name = ident().artifact_name("full", "verify-m01", None, None, RUN, "1")
    (tmp_path / name / "identity.json").write_text("{not json", encoding="utf-8")
    assert check(tmp_path)


@pytest.mark.parametrize("job", list(RESULTS))
@pytest.mark.parametrize("bad", ["skipped", "cancelled", "failure", ""])
def test_cs_id07_non_success_result_fails(tmp_path: Path, job: str, bad: str) -> None:
    full_set(tmp_path)
    problems = check(tmp_path, results={**RESULTS, job: bad})
    assert any(job in x for x in problems), problems


def test_cs_id07b_missing_result_fails(tmp_path: Path) -> None:
    full_set(tmp_path)
    r = dict(RESULTS)
    del r["verify-m01-b2-mutation"]
    assert check(tmp_path, results=r)


def test_cs_id10_all_agree_on_tuple_other_than_resolve_fails(tmp_path: Path) -> None:
    full_set(tmp_path, tested_sha="e" * 40)
    assert check(tmp_path)


def test_cs_id11_parents_differ_from_resolve_fails(tmp_path: Path) -> None:
    full_set(tmp_path, parents=[HD, BS])
    assert check(tmp_path)


@pytest.mark.parametrize(
    "over",
    [
        {"tested_sha": "d" * 39},
        {"head_sha": "C" * 40},
        {"base_sha": "x" * 40},
        {"parents": ["b" * 39, HD]},
        {"parents": "bb"},
        {"extra": 1},
        {"schema": 2},
        {"schema": "1"},
        {"run_attempt": 1},
        {"run_id": "0"},
        {"kind": "other"},
        {"rows": 3},
    ],
)
def test_cs_id12_schema_violations_fail(tmp_path: Path, over: dict[str, Any]) -> None:
    for j, r, p in FULL:
        rec = record(j, r, p)
        if j == "verify-m01":
            rec.update(over)
            put(tmp_path, rec, ident().artifact_name("full", j, r, p, RUN, "1"))
        else:
            put(tmp_path, rec)
    assert check(tmp_path)


def test_cs_id12b_missing_key_fails(tmp_path: Path) -> None:
    for j, r, p in FULL:
        rec = record(j, r, p)
        if j == "verify-m01":
            del rec["parents"]
        put(tmp_path, rec, ident().artifact_name("full", j, r, p, RUN, "1"))
    assert check(tmp_path)


# --- ID15-ID25 --------------------------------------------------------------------------------


def test_cs_id15_one_reach_entry_missing_fails(tmp_path: Path) -> None:
    for j, r, p in FULL:
        if (r, p) != ("test-unit", "full"):
            put(tmp_path, record(j, r, p))
    problems = check(tmp_path)
    assert any("test-unit" in x for x in problems), problems


def test_cs_id16_duplicate_record_same_attempt_fails(tmp_path: Path) -> None:
    full_set(tmp_path)
    put(
        tmp_path,
        record("verify-m01-reach", "test-ci", "a"),
        "dup-" + ident().artifact_name("full", "verify-m01-reach", "test-ci", "a", RUN, "1"),
    )
    assert check(tmp_path)


def test_cs_id17_misattributed_record_fails(tmp_path: Path) -> None:
    for j, r, p in FULL:
        if (r, p) == ("test-ci", "b"):
            # the file claims test-ci/a, the artifact name says test-ci/b
            put(
                tmp_path,
                record(j, "test-ci", "a"),
                ident().artifact_name("full", j, r, p, RUN, "1"),
            )
        else:
            put(tmp_path, record(j, r, p))
    assert check(tmp_path)


def test_cs_id18_advisory_or_unknown_entry_in_full_dir_fails(tmp_path: Path) -> None:
    full_set(tmp_path)
    adv = record("verify-m01-scoped", None, None, kind="advisory")
    put(tmp_path, adv, ident().artifact_name("full", "verify-m01-scoped", None, None, RUN, "1"))
    assert check(tmp_path)
    other = tmp_path / "o"
    other.mkdir()
    full_set(other)
    put(other, record("verify-m01-reach", "test-foo", "a"))
    assert check(other)


def test_cs_id19_partial_rerun_selects_highest_attempt_pass(tmp_path: Path) -> None:
    full_set(tmp_path)
    put(tmp_path, record("verify-m01-reach", "test-ci", "b", attempt="2"))
    assert check(tmp_path, attempt=2) == []


def test_cs_id20_selected_attempt_differs_from_resolve_fails(tmp_path: Path) -> None:
    full_set(tmp_path)
    put(tmp_path, record("verify-m01-reach", "test-ci", "b", attempt="2", tested_sha="e" * 40))
    assert check(tmp_path, attempt=2)


def test_cs_id21_foreign_run_record_fails(tmp_path: Path) -> None:
    full_set(tmp_path)
    put(tmp_path, record("verify-m01", None, None, run_id="999", attempt="1"))
    assert check(tmp_path)


def test_cs_id21b_foreign_run_record_alone_fails(tmp_path: Path) -> None:
    """GREEN delta (CS GREEN mutation I-d survived ID21, which the duplicate rule also
    catches): the only record for an entry comes from another run, matching in every other
    respect. Only the run_id rule can reject it."""
    for j, r, p in FULL:
        if j != "verify-m01":
            put(tmp_path, record(j, r, p))
    put(tmp_path, record("verify-m01", None, None, run_id="999", attempt="1"))
    problems = check(tmp_path)
    assert any("run_id" in x for x in problems), problems


def test_cs_id22_future_attempt_fails(tmp_path: Path) -> None:
    full_set(tmp_path)
    put(tmp_path, record("verify-m01", None, None, attempt="3"))
    assert check(tmp_path, attempt=2)


def test_cs_id24_retained_advisory_history_excluded_by_pattern(tmp_path: Path) -> None:
    """The run holds an attempt-1 advisory artifact and eleven attempt-2 FULL artifacts; only
    names matching the workflow's actual download pattern reach the checker."""
    from fnmatch import fnmatchcase

    import gh_expr
    from test_cs_workflow import aggregate_download_pattern

    pattern = gh_expr.render(aggregate_download_pattern(), {"github": {"run_id": RUN}})
    staging = tmp_path / "all"
    staging.mkdir()
    put(staging, record("verify-m01-scoped", None, None, kind="advisory"))
    full_set(staging, attempt="2")
    chosen = tmp_path / "chosen"
    chosen.mkdir()
    for sub in sorted(staging.iterdir()):
        if fnmatchcase(sub.name, pattern):
            sub.rename(chosen / sub.name)
    assert not any("advisory" in s.name for s in chosen.iterdir())
    assert len(list(chosen.iterdir())) == 11
    assert check(chosen, attempt=2) == []


# --- amendment P2: single-run Make parts (ID31p-ID35p) ----------------------------------------


@pytest.mark.parametrize("omit", MAKE_PARTS, ids=lambda e: e[2])
def test_cs_id31p_each_make_part_omitted_fails(tmp_path: Path, omit: tuple[str, ...]) -> None:
    for j, r, p in FULL:
        if (j, r, p) != omit:
            put(tmp_path, record(j, r, p))
    problems = check(tmp_path)
    assert any("test-make" in x and omit[2] in x for x in problems), problems


def test_cs_id32p_old_make_a_b_cannot_replace_parts(tmp_path: Path) -> None:
    """Records for the retired test-make a/b entries (well-formed, right tuple, right run) do
    not satisfy the four new parts: they are unknown entries and the parts are missing."""
    for j, r, p in FULL:
        if (j, r, p) not in MAKE_PARTS:
            put(tmp_path, record(j, r, p))
    put(tmp_path, record("verify-m01-reach", "test-make", "a"))
    put(tmp_path, record("verify-m01-reach", "test-make", "b"))
    problems = check(tmp_path)
    for part in ("a1", "a2", "b1", "b2"):
        assert any("test-make" in x and part in x for x in problems), (part, problems)


@pytest.mark.parametrize("target", MAKE_PARTS, ids=lambda e: e[2])
@pytest.mark.parametrize("field", ["tested_sha", "head_sha", "base_sha"])
def test_cs_id33p_make_part_wrong_tuple_fails(
    tmp_path: Path, target: tuple[str, ...], field: str
) -> None:
    for j, r, p in FULL:
        put(tmp_path, record(j, r, p, **({field: "e" * 40} if (j, r, p) == target else {})))
    problems = check(tmp_path)
    assert any(target[2] in x and field in x for x in problems), problems


@pytest.mark.parametrize(
    ("claimed", "named"), [("a1", "a2"), ("a2", "b1"), ("b1", "b2"), ("b2", "a1")]
)
def test_cs_id34p_make_part_misattributed_fails(tmp_path: Path, claimed: str, named: str) -> None:
    for j, r, p in FULL:
        if (r, p) == ("test-make", named):
            put(tmp_path, record(j, r, claimed), ident().artifact_name("full", j, r, p, RUN, "1"))
        else:
            put(tmp_path, record(j, r, p))
    assert check(tmp_path)


def test_cs_id25_unselected_older_record_not_tuple_bound(tmp_path: Path) -> None:
    for j, r, p in FULL:
        if (r, p) == ("test-ci", "b"):
            put(tmp_path, record(j, r, p, attempt="1", tested_sha="e" * 40))
            put(tmp_path, record(j, r, p, attempt="2"))
        else:
            put(tmp_path, record(j, r, p))
    assert check(tmp_path, attempt=2) == []


def test_cs_id25b_unselected_older_record_still_schema_checked(tmp_path: Path) -> None:
    for j, r, p in FULL:
        if (r, p) == ("test-ci", "b"):
            put(tmp_path, record(j, r, p, attempt="1", tested_sha="nothex"))
            put(tmp_path, record(j, r, p, attempt="2"))
        else:
            put(tmp_path, record(j, r, p))
    assert check(tmp_path, attempt=2)


def test_cs_id31_advisory_prefixed_artifact_in_full_dir_fails(tmp_path: Path) -> None:
    full_set(tmp_path)
    put(tmp_path, record("verify-m01-scoped", None, None, kind="advisory"))
    assert check(tmp_path)


def _needs(results: dict[str, str]) -> str:
    """The aggregate's ``--needs`` value: GitHub's ``toJSON(needs)`` shape (outputs are strings)."""
    need: dict[str, Any] = {j: {"result": results[j], "outputs": {}} for j in results}
    need["resolve"]["outputs"] = {
        "tested_sha": T,
        "head_sha": HD,
        "base_sha": BS,
        "tested_parents": json.dumps([BS, HD]),
        "mode": "FULL",
    }
    return json.dumps(need, indent=2)


def test_cs_idcli_check_cli_reads_needs(tmp_path: Path) -> None:
    """CLI: ``check --dir D --needs <toJSON(needs)> --run-id R --attempt A``; the resolved tuple
    and every result are taken from ``needs`` (Codex RED R1: no separately supplied values)."""
    full_set(tmp_path)

    def run(results: dict[str, str], tested: str = T) -> subprocess.CompletedProcess[str]:
        needs = _needs(results).replace(T, tested)
        return subprocess.run(
            [
                sys.executable,
                "-I",
                str(CI / "ci_identity.py"),
                "check",
                "--dir",
                str(tmp_path),
                "--needs",
                needs,
                "--run-id",
                RUN,
                "--attempt",
                "1",
            ],
            capture_output=True,
            text=True,
        )

    p = run(RESULTS)
    assert p.returncode == 0, p.stderr
    for job in RESULTS:
        p = run({**RESULTS, job: "skipped"})
        assert p.returncode == 1 and "ci_identity: REFUSED" in p.stderr, (p.returncode, p.stderr)
        assert job in p.stderr
    p = run(RESULTS, tested="e" * 40)  # records disagree with needs.resolve.outputs
    assert p.returncode == 1 and "ci_identity: REFUSED" in p.stderr, (p.returncode, p.stderr)


# --- stage against real repositories (ID09, ID23, ID26-ID30) ----------------------------------

GIT_ENV = {
    "GIT_AUTHOR_NAME": "cs",
    "GIT_AUTHOR_EMAIL": "cs@example.invalid",
    "GIT_COMMITTER_NAME": "cs",
    "GIT_COMMITTER_EMAIL": "cs@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}


def git(cwd: Path, *args: str) -> str:
    env = {**os.environ, **GIT_ENV}
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.fixture(scope="module")
def merge_repo(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    root = tmp_path_factory.mktemp("cs-git")
    src = root / "src"
    src.mkdir()
    git(src, "init", "-q", "-b", "main")
    git(src, "commit", "-q", "--allow-empty", "-m", "root")
    git(src, "checkout", "-q", "-b", "side")
    git(src, "commit", "-q", "--allow-empty", "-m", "head")
    h = git(src, "rev-parse", "HEAD")
    git(src, "checkout", "-q", "main")
    git(src, "commit", "-q", "--allow-empty", "-m", "base")
    b = git(src, "rev-parse", "HEAD")
    git(src, "merge", "-q", "--no-ff", "side", "-m", "merge")
    m = git(src, "rev-parse", "HEAD")
    shallow = root / "shallow"
    git(root, "clone", "-q", "--depth", "1", "file://" + str(src), str(shallow))
    return {"src": src, "shallow": shallow, "B": b, "H": h, "M": m}


def stage(
    cwd: Path,
    out: Path,
    *,
    kind: str = "full",
    tested: str,
    head: str,
    base: str,
    parents: list[str],
    job: str = "verify-m01",
    rows: str = "-",
    part: str = "-",
) -> int:
    cmd = [
        sys.executable,
        "-I",
        str(CI / "ci_identity.py"),
        "stage",
        "--kind",
        kind,
        "--tested",
        tested,
        "--head",
        head,
        "--base",
        base,
        "--expect-parents",
        json.dumps(parents),
        "--job",
        job,
        "--rows",
        rows,
        "--part",
        part,
        "--run-id",
        RUN,
        "--attempt",
        "1",
        "--out",
        str(out),
    ]
    env = {**os.environ, **GIT_ENV}
    p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
    # A refusal is exit exactly 1 with the pinned diagnostic; any other non-zero exit (a missing
    # script, a crash, argparse exit 2) is not a refusal and fails the row.
    if p.returncode != 0:
        assert p.returncode == 1 and "ci_identity: REFUSED" in p.stderr, (p.returncode, p.stderr)
    return p.returncode


def test_cs_id26_shallow_clone_records_real_parents(
    merge_repo: dict[str, Any], tmp_path: Path
) -> None:
    r = merge_repo
    sh = r["shallow"]
    assert git(sh, "rev-parse", "HEAD") == r["M"]
    # precondition: the boundary is real - traversal shows no parents here
    assert git(sh, "rev-list", "--parents", "-n", "1", "HEAD").split()[1:] == []
    out = tmp_path / "identity.json"
    assert stage(sh, out, tested=r["M"], head=r["H"], base=r["B"], parents=[r["B"], r["H"]]) == 0
    rec = json.loads(out.read_text(encoding="utf-8"))
    assert rec["parents"] == [r["B"], r["H"]]
    assert set(rec) == {
        "schema",
        "kind",
        "job",
        "rows",
        "part",
        "tested_sha",
        "head_sha",
        "base_sha",
        "parents",
        "run_id",
        "run_attempt",
    }
    assert (rec["kind"], rec["job"], rec["rows"], rec["part"]) == ("full", "verify-m01", None, None)


@pytest.mark.parametrize("which", ["wrong", "swapped", "single"])
def test_cs_id27_id28_wrong_expected_parents_refused(
    merge_repo: dict[str, Any], tmp_path: Path, which: str
) -> None:
    r = merge_repo
    parents = {"wrong": [r["B"], "f" * 40], "swapped": [r["H"], r["B"]], "single": [r["B"]]}[which]
    out = tmp_path / "identity.json"
    assert stage(r["shallow"], out, tested=r["M"], head=r["H"], base=r["B"], parents=parents) != 0
    assert not out.exists()


def test_cs_id29_head_mismatch_refused(merge_repo: dict[str, Any], tmp_path: Path) -> None:
    r = merge_repo
    out = tmp_path / "identity.json"
    assert (
        stage(r["shallow"], out, tested=r["H"], head=r["H"], base=r["B"], parents=[r["B"], r["H"]])
        != 0
    )
    assert not out.exists()


def test_cs_id23_advisory_stage_positive(merge_repo: dict[str, Any], tmp_path: Path) -> None:
    r = merge_repo
    out = tmp_path / "identity.json"
    assert (
        stage(
            r["src"],
            out,
            kind="advisory",
            job="verify-m01-scoped",
            tested=r["M"],
            head=r["H"],
            base=r["B"],
            parents=[r["B"], r["H"]],
        )
        == 0
    )
    rec = json.loads(out.read_text(encoding="utf-8"))
    assert (rec["kind"], rec["job"], rec["rows"], rec["part"]) == (
        "advisory",
        "verify-m01-scoped",
        None,
        None,
    )


@pytest.mark.parametrize(
    ("kind", "job", "rows", "part"),
    [
        ("full", "verify-m01-scoped", "-", "-"),
        ("advisory", "verify-m01", "-", "-"),
        ("advisory", "verify-m01-scoped", "test-ci", "a"),
        ("full", "verify-m01-reach", "-", "-"),
        ("full", "verify-m01-reach", "test-ci", "c"),
        ("full", "verify-m01", "test-ci", "a"),
        ("other", "verify-m01", "-", "-"),
        # amendment P2: the retired Make parts and the new part names on other rows
        ("full", "verify-m01-reach", "test-make", "a"),
        ("full", "verify-m01-reach", "test-make", "b"),
        ("full", "verify-m01-reach", "test-ci", "a1"),
        ("full", "verify-m01-reach", "test-unit", "b2"),
    ],
)
def test_cs_id30_invalid_kind_job_combination_refused(
    merge_repo: dict[str, Any], tmp_path: Path, kind: str, job: str, rows: str, part: str
) -> None:
    r = merge_repo
    out = tmp_path / "identity.json"
    assert (
        stage(
            r["src"],
            out,
            kind=kind,
            job=job,
            rows=rows,
            part=part,
            tested=r["M"],
            head=r["H"],
            base=r["B"],
            parents=[r["B"], r["H"]],
        )
        != 0
    )
    assert not out.exists()


def test_cs_id30b_reach_entry_stage_positive(merge_repo: dict[str, Any], tmp_path: Path) -> None:
    r = merge_repo
    out = tmp_path / "identity.json"
    assert (
        stage(
            r["src"],
            out,
            job="verify-m01-reach",
            rows="test-ci",
            part="b",
            tested=r["M"],
            head=r["H"],
            base=r["B"],
            parents=[r["B"], r["H"]],
        )
        == 0
    )
    rec = json.loads(out.read_text(encoding="utf-8"))
    assert (rec["rows"], rec["part"]) == ("test-ci", "b")


@pytest.mark.parametrize("part", ["a1", "a2", "b1", "b2"])
def test_cs_id35p_make_part_stage_positive(
    merge_repo: dict[str, Any], tmp_path: Path, part: str
) -> None:
    """Amendment P2: each new single-run Make part stages and records its own part."""
    r = merge_repo
    out = tmp_path / "identity.json"
    assert (
        stage(
            r["src"],
            out,
            job="verify-m01-reach",
            rows="test-make",
            part=part,
            tested=r["M"],
            head=r["H"],
            base=r["B"],
            parents=[r["B"], r["H"]],
        )
        == 0
    )
    rec = json.loads(out.read_text(encoding="utf-8"))
    assert (rec["kind"], rec["job"], rec["rows"], rec["part"]) == (
        "full",
        "verify-m01-reach",
        "test-make",
        part,
    )
