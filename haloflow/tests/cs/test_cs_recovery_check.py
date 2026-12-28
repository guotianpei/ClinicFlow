"""Amendment P2 v1r2 (Codex REVISE ec276723, P2-R3): the P2-R recovery pass predicate.

``ci/ci_recovery_check.py`` reads the recovery invocation's own collect-only output and JUnit
XML and passes only if the executed node set equals the collected node set (no omission or
deselection), every node passed (zero skipped, failed or errored), every node lies under a
required prefix, each required prefix has at least one passing node, and the database binding
variable is set (reported without credentials). A refusal is exit 1 with
``ci_recovery_check: REFUSED: <reason>``. Rows RC01-RC12.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from cs_support import CI

SCRIPT = CI / "ci_recovery_check.py"
GW = "tests/m01/test_gateway_postgres.py"
M2 = "tests/m02/"
URL = "postgresql://haloflow_ci:s3cr3t-pw@127.0.0.1:5432/haloflow_test_ci"
BASE_NODES = [
    "tests/m01/test_gateway_postgres.py::test_provision_isolation",
    "tests/m01/test_gateway_postgres.py::TestReuse::test_reset[p1]",
    "tests/m02/test_lock_postgres.py::test_owner_lock",
    "tests/m02/sub/test_units.py::TestX::test_y",
]


def _case(node: str, outcome: str) -> str:
    path, *rest = node.split("::")
    classname = ".".join([path.removesuffix(".py").replace("/", "."), *rest[:-1]])
    body = {
        "passed": "",
        "skipped": '<skipped type="pytest.skip" message="db">db</skipped>',
        "failed": '<failure message="x">x</failure>',
        "error": '<error message="e">e</error>',
    }[outcome]
    return f'<testcase classname="{classname}" name="{rest[-1]}" time="0.1">{body}</testcase>'


def write(
    tmp: Path,
    executed: list[tuple[str, str]],
    collected: list[str],
) -> tuple[Path, Path]:
    junit = tmp / "junit.xml"
    cases = "".join(_case(n, o) for n, o in executed)
    junit.write_text(
        '<?xml version="1.0" encoding="utf-8"?><testsuites><testsuite name="pytest" '
        f'tests="{len(executed)}">{cases}</testsuite></testsuites>',
        encoding="utf-8",
    )
    coll = tmp / "collected.txt"
    coll.write_text("\n".join([*collected, "", f"{len(collected)} tests collected in 0.1s"]) + "\n")
    return junit, coll


def run(
    tmp: Path,
    junit: Path,
    coll: Path,
    *,
    url: str | None = URL,
    requires: tuple[str, ...] = (GW, M2),
) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "HALOFLOW_TEST_DATABASE_URL"}
    if url is not None:
        env["HALOFLOW_TEST_DATABASE_URL"] = url
    cmd = [sys.executable, "-I", str(SCRIPT), "--junit", str(junit), "--collected", str(coll)]
    for r in requires:
        cmd += ["--require", r]
    cmd += ["--binding-env", "HALOFLOW_TEST_DATABASE_URL", "--out", str(tmp / "record.json")]
    p = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if p.returncode != 0:
        assert p.returncode == 1 and "ci_recovery_check: REFUSED:" in p.stderr, (
            p.returncode,
            p.stdout,
            p.stderr,
        )
        assert not (tmp / "record.json").exists()
    return p


def test_cs_rc01_all_collected_nodes_pass(tmp_path: Path) -> None:
    junit, coll = write(tmp_path, [(n, "passed") for n in BASE_NODES], BASE_NODES)
    p = run(tmp_path, junit, coll)
    assert p.returncode == 0, p.stderr
    rec = json.loads((tmp_path / "record.json").read_text(encoding="utf-8"))
    assert rec["collected"] == rec["passed"] == 4
    assert rec["skipped"] == rec["failed"] == rec["errors"] == 0
    assert rec["per_prefix"] == {GW: 2, M2: 2}
    assert rec["nodes"] == sorted(BASE_NODES)
    assert rec["binding"] == "127.0.0.1:5432/haloflow_test_ci user=haloflow_ci"
    assert "s3cr3t" not in p.stdout + p.stderr + json.dumps(rec)


def test_cs_rc02_empty_result_exit_zero_refused(tmp_path: Path) -> None:
    junit, coll = write(tmp_path, [], [])
    assert "no node" in run(tmp_path, junit, coll).stderr


def test_cs_rc03_database_skipped_refused(tmp_path: Path) -> None:
    executed = [(n, "skipped" if "postgres" in n else "passed") for n in BASE_NODES]
    junit, coll = write(tmp_path, executed, BASE_NODES)
    assert "skipped" in run(tmp_path, junit, coll).stderr


@pytest.mark.parametrize("outcome", ["failed", "error"])
def test_cs_rc04_failed_or_errored_node_refused(tmp_path: Path, outcome: str) -> None:
    executed = [(n, outcome if i == 2 else "passed") for i, n in enumerate(BASE_NODES)]
    junit, coll = write(tmp_path, executed, BASE_NODES)
    assert outcome in run(tmp_path, junit, coll).stderr


def test_cs_rc05_deselected_subset_refused(tmp_path: Path) -> None:
    """Every executed node passes, but one collected node never ran (deselection/omission)."""
    junit, coll = write(tmp_path, [(n, "passed") for n in BASE_NODES[:-1]], BASE_NODES)
    assert "not executed" in run(tmp_path, junit, coll).stderr


def test_cs_rc06_executed_node_not_collected_refused(tmp_path: Path) -> None:
    junit, coll = write(tmp_path, [(n, "passed") for n in BASE_NODES], BASE_NODES[:-1])
    assert "not collected" in run(tmp_path, junit, coll).stderr


def test_cs_rc07_node_outside_required_prefixes_refused(tmp_path: Path) -> None:
    nodes = [*BASE_NODES, "tests/m05/test_other.py::test_z"]
    junit, coll = write(tmp_path, [(n, "passed") for n in nodes], nodes)
    assert "outside" in run(tmp_path, junit, coll).stderr


@pytest.mark.parametrize("missing", [GW, M2])
def test_cs_rc08_required_prefix_without_passing_node_refused(
    tmp_path: Path, missing: str
) -> None:
    nodes = [n for n in BASE_NODES if not n.startswith(missing)]
    junit, coll = write(tmp_path, [(n, "passed") for n in nodes], nodes)
    assert missing in run(tmp_path, junit, coll).stderr


@pytest.mark.parametrize("url", [None, ""])
def test_cs_rc09_database_binding_absent_refused(tmp_path: Path, url: str | None) -> None:
    junit, coll = write(tmp_path, [(n, "passed") for n in BASE_NODES], BASE_NODES)
    assert "HALOFLOW_TEST_DATABASE_URL" in run(tmp_path, junit, coll, url=url).stderr


def test_cs_rc10_malformed_or_missing_junit_refused(tmp_path: Path) -> None:
    junit, coll = write(tmp_path, [(n, "passed") for n in BASE_NODES], BASE_NODES)
    junit.write_text("<testsuites><testsuite>", encoding="utf-8")
    assert "junit" in run(tmp_path, junit, coll).stderr.lower()
    junit.unlink()
    assert "junit" in run(tmp_path, junit, coll).stderr.lower()


def test_cs_rc11_duplicate_executed_node_refused(tmp_path: Path) -> None:
    executed = [(n, "passed") for n in BASE_NODES] + [(BASE_NODES[0], "passed")]
    junit, coll = write(tmp_path, executed, BASE_NODES)
    assert "duplicate" in run(tmp_path, junit, coll).stderr


def test_cs_rc12_collected_count_line_must_agree(tmp_path: Path) -> None:
    """The collect-only summary count must equal the node lines read (a truncated or
    filtered capture cannot pass for the whole collection)."""
    junit, coll = write(tmp_path, [(n, "passed") for n in BASE_NODES], BASE_NODES)
    text = coll.read_text(encoding="utf-8").replace("4 tests collected", "5 tests collected")
    coll.write_text(text, encoding="utf-8")
    assert "count" in run(tmp_path, junit, coll).stderr


# --- P2-R4 (Codex REVISE d718d349): binding input family, no credential ever echoed ----------
# Supported form only: postgresql:// or postgres:// with an authority, an allowlisted host,
# optional numeric port 1-65535, optional plain user, a single plain database name, and no
# query, fragment or params. The password is accepted but never reported. Anything else is a
# fixed REFUSED message that does not quote the value.

MARK = "SYNTHMARK"


def _no_marker(tmp: Path, p: subprocess.CompletedProcess[str]) -> None:
    assert MARK not in p.stdout and MARK not in p.stderr, (p.stdout, p.stderr)
    rec = tmp / "record.json"
    if rec.exists():
        assert MARK not in rec.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("url", "shown"),
    [
        (f"postgresql://haloflow_ci:{MARK}@127.0.0.1:5432/haloflow_test_ci",
         "127.0.0.1:5432/haloflow_test_ci user=haloflow_ci"),
        (f"postgres://haloflow_ci:p%40{MARK}%3A@localhost/haloflow_test_ci",
         "localhost/haloflow_test_ci user=haloflow_ci"),
        (f"postgresql://haloflow_ci:{MARK}@localhost:5432/haloflow_test_ci",
         "localhost:5432/haloflow_test_ci user=haloflow_ci"),
    ],
    ids=["uri-password", "encoded-password", "localhost"],
)
def test_cs_rc13_supported_uri_reports_identity_only(tmp_path: Path, url: str, shown: str) -> None:
    junit, coll = write(tmp_path, [(n, "passed") for n in BASE_NODES], BASE_NODES)
    p = run(tmp_path, junit, coll, url=url)
    assert p.returncode == 0, p.stderr
    rec = json.loads((tmp_path / "record.json").read_text(encoding="utf-8"))
    assert rec["binding"] == shown
    _no_marker(tmp_path, p)


@pytest.mark.parametrize(
    "url",
    [
        f"host=127.0.0.1 port=5432 dbname=haloflow_test user=u password={MARK}",
        f"postgresql://u:{MARK}@127.0.0.1:99999/haloflow_test",
        f"postgresql://u:{MARK}@127.0.0.1:5x32/haloflow_test",
        f"postgresql://u:pw@127.0.0.1:5432/haloflow_test?password={MARK}",
        "postgresql://u:pw@127.0.0.1:5432/haloflow_test?sslmode=require",
        f"postgresql:///haloflow_test?host=/tmp&password={MARK}",
        f"mysql://u:{MARK}@127.0.0.1/haloflow_test",
        f"postgresql://us%40{MARK}:pw@127.0.0.1/haloflow_test",
        f"postgresql://u:pw@127.0.0.1:5432/haloflow_test/{MARK}",
        f"postgresql://u:pw@127.0.0.1:5432/haloflow_test#{MARK}",
        f"postgresql://u:pw@[{MARK}/haloflow_test",
        f"postgresql://u:pw@127.0.0.1:5432/{MARK}%20db",
        "postgresql://u:pw@127.0.0.1:5432/",
    ],
    ids=[
        "keyword-conninfo", "port-out-of-range", "port-not-numeric", "query-password",
        "query-option", "no-authority", "other-scheme", "encoded-user", "extra-path",
        "fragment", "malformed-authority", "encoded-database", "no-database",
    ],
)
def test_cs_rc14_unsupported_binding_refused_without_echo(tmp_path: Path, url: str) -> None:
    junit, coll = write(tmp_path, [(n, "passed") for n in BASE_NODES], BASE_NODES)
    p = run(tmp_path, junit, coll, url=url)
    assert p.returncode == 1
    assert "HALOFLOW_TEST_DATABASE_URL is not a supported postgresql:// URI" in p.stderr
    assert "Traceback" not in p.stderr
    _no_marker(tmp_path, p)
