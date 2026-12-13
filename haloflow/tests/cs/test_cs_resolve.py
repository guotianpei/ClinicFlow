"""CS resolve rows RS01-RS13, RS06b and diff-parser rows (CS CP0 v1r2 section 3).

Phase A (prove the tested revision) raises ResolveError; phase B (scope) never raises and
degrades to FULL row 5. Fakes record every call so ordering and no-call properties are asserted.
"""

from __future__ import annotations

from typing import Any

import pytest
from cs_support import H2, B, H, M, X, commit_text, res, scope_map


class FakeApi:
    def __init__(self, pulls: list[Any]) -> None:
        self.pulls = list(pulls)  # successive responses (dict) or Exception instances
        self.calls: list[tuple[str, int]] = []

    def get_pull(self, repo: str, number: int) -> dict[str, Any]:
        self.calls.append((repo, number))
        r = self.pulls.pop(0) if len(self.pulls) > 1 else self.pulls[0]
        if isinstance(r, Exception):
            raise r
        out: dict[str, Any] = r
        return out


class FakeGit:
    def __init__(
        self,
        parents: dict[str, list[str]],
        *,
        diff: bytes = b"M\x00haloflow/src/haloflow/m05/a.py\x00",
        merge_base: str | None = "1" * 40,
        fetch_fail: bool = False,
        diff_fail: bool = False,
        deepen_until: int = 0,
    ) -> None:
        self.parents = parents
        self.diff = diff
        self._merge_base = merge_base
        self.fetch_fail = fetch_fail
        self.diff_fail = diff_fail
        self.deepen_until = deepen_until
        self.deepens = 0
        self.calls: list[str] = []

    def fetch(self, *shas: str) -> None:
        self.calls.append("fetch " + " ".join(shas))
        if self.fetch_fail:
            raise res().GitError("fetch failed")

    def commit_text(self, sha: str) -> str:
        self.calls.append("commit_text " + sha)
        if sha not in self.parents:
            raise res().GitError("unknown commit")
        return commit_text(self.parents[sha])

    def merge_base(self, a: str, b: str) -> str | None:
        self.calls.append("merge_base")
        if self.deepens < self.deepen_until:
            return None
        return self._merge_base

    def deepen(self) -> None:
        self.calls.append("deepen")
        self.deepens += 1

    def diff_name_status_z(self, base: str, head: str) -> bytes:
        self.calls.append(f"diff {base} {head}")
        if self.diff_fail:
            raise res().GitError("diff failed")
        return self.diff


def pr_event(
    draft: bool = True, head: str = H, base: str = B, tested: str = M, action: str = "synchronize"
) -> Any:
    payload = {
        "action": action,
        "number": 7,
        "pull_request": {
            "number": 7,
            "draft": draft,
            "head": {"sha": head},
            "base": {"sha": base},
            "labels": [],
        },
    }
    return res().Event(name="pull_request", payload=payload, github_sha=tested, repo="o/r")


def pull(
    head: str = H,
    base: str = B,
    merge: str | None = M,
    mergeable: Any = True,
    draft: bool = True,
    labels: tuple[str, ...] = (),
) -> dict[str, Any]:
    return {
        "number": 7,
        "draft": draft,
        "head": {"sha": head},
        "base": {"sha": base},
        "merge_commit_sha": merge,
        "mergeable": mergeable,
        "labels": [{"name": n} for n in labels],
    }


def dispatch_event(pr: str = "7", head: str = H, github_sha: str = "a" * 40) -> Any:
    return res().Event(
        name="workflow_dispatch",
        payload={"inputs": {"pr": pr, "head": head}},
        github_sha=github_sha,
        repo="o/r",
        inputs_pr=pr,
        inputs_head=head,
    )


def run(event: Any, api: FakeApi, git: FakeGit) -> Any:
    return res().resolve(event, api, git, scope_map())


# --- pull_request ----------------------------------------------------------------------------


def test_cs_rs01_pull_request_valid_merge() -> None:
    r = run(pr_event(), FakeApi([pull()]), FakeGit({M: [B, H]}))
    assert (r.tested_sha, r.head_sha, r.base_sha, tuple(r.tested_parents)) == (M, H, B, (B, H))
    assert (r.mode, r.row, tuple(r.paths), r.event) == ("SCOPED", 7, ("tests/m05",), "pull_request")


@pytest.mark.parametrize(
    ("parents", "rid"),
    [([X, H], "RS02"), ([B, X], "RS03"), ([B], "RS04"), ([H, B], "RS03b"), ([B, H, X], "RS04b")],
)
def test_cs_rs02_rs04_pull_request_parent_mismatch_fails(parents: list[str], rid: str) -> None:
    git = FakeGit({M: parents})
    with pytest.raises(res().ResolveError):
        run(pr_event(), FakeApi([pull()]), git)
    assert not any(c.startswith("diff") for c in git.calls), rid


def test_cs_rs04c_pull_request_tested_unavailable_fails() -> None:
    with pytest.raises(res().ResolveError):
        run(pr_event(), FakeApi([pull()]), FakeGit({M: [B, H]}, fetch_fail=True))


# --- workflow_dispatch -----------------------------------------------------------------------


def test_cs_rs05_dispatch_head_mismatch_fails() -> None:
    with pytest.raises(res().ResolveError):
        run(dispatch_event(head=H), FakeApi([pull(head=H2)]), FakeGit({M: [B, H]}))


def test_cs_rs06_dispatch_fetched_parent_differs_from_input_fails() -> None:
    with pytest.raises(res().ResolveError):
        run(dispatch_event(head=H), FakeApi([pull(head=H)]), FakeGit({M: [B, H2]}))


def test_cs_rs06b_head_moves_after_resolution_pinned_pair_valid() -> None:
    api = FakeApi([pull(head=H, merge=M), pull(head=H2, merge=X)])  # later reads see the move
    r = run(dispatch_event(head=H), api, FakeGit({M: [B, H]}))
    assert (r.tested_sha, r.head_sha, r.base_sha, r.mode, r.row) == (M, H, B, "FULL", 2)
    assert len(api.calls) == 1  # exactly one API read in phase A for a dispatch


@pytest.mark.parametrize("merge", [None, "", "abc", M.upper()])
def test_cs_rs07_dispatch_bad_merge_commit_sha_fails(merge: Any) -> None:
    with pytest.raises(res().ResolveError):
        run(dispatch_event(), FakeApi([pull(merge=merge)]), FakeGit({M: [B, H]}))


@pytest.mark.parametrize("mergeable", [False, None, "true"])
def test_cs_rs08_dispatch_not_mergeable_fails(mergeable: Any) -> None:
    with pytest.raises(res().ResolveError):
        run(dispatch_event(), FakeApi([pull(mergeable=mergeable)]), FakeGit({M: [B, H]}))


def test_cs_rs09_dispatch_first_parent_not_base_from_same_response_fails() -> None:
    with pytest.raises(res().ResolveError):
        run(dispatch_event(), FakeApi([pull(base=B)]), FakeGit({M: [X, H]}))


def test_cs_rs10_dispatch_valid() -> None:
    r = run(dispatch_event(github_sha="a" * 40), FakeApi([pull()]), FakeGit({M: [B, H]}))
    assert (r.tested_sha, r.head_sha, r.base_sha, tuple(r.tested_parents)) == (M, H, B, (B, H))
    assert (r.mode, r.row, r.reason, tuple(r.paths)) == ("FULL", 2, "dispatch", ())


def test_cs_rs11_push() -> None:
    ev = res().Event(
        name="push",
        payload={"ref": "refs/heads/main", "before": B, "after": H},
        github_sha=H,
        repo="o/r",
    )
    api = FakeApi([RuntimeError("no API for push")])
    r = run(ev, api, FakeGit({H: [B]}))
    assert (r.tested_sha, r.head_sha, r.base_sha, tuple(r.tested_parents)) == (H, H, B, (B,))
    assert (r.mode, r.row) == ("FULL", 1)
    assert api.calls == []


@pytest.mark.parametrize(
    ("pr", "head"),
    [
        ("0", H),
        ("-1", H),
        ("7a", H),
        ("", H),
        ("7", H[:-1]),
        ("7", H.upper()),
        ("7", "g" * 40),
        ("7", ""),
    ],
)
def test_cs_rs12_dispatch_bad_inputs_fail_before_api(pr: str, head: str) -> None:
    api = FakeApi([pull()])
    git = FakeGit({M: [B, H]})
    with pytest.raises(res().ResolveError):
        run(dispatch_event(pr=pr, head=head), api, git)
    assert api.calls == [] and git.calls == []


def test_cs_rs12b_dispatch_api_error_fails() -> None:
    with pytest.raises(res().ResolveError):
        run(dispatch_event(), FakeApi([res().ApiError("boom")]), FakeGit({M: [B, H]}))


# --- phase B never raises; degrades to FULL --------------------------------------------------


def test_cs_rsb1_phase_b_pr_read_failure_full() -> None:
    r = run(pr_event(), FakeApi([res().ApiError("down")]), FakeGit({M: [B, H]}))
    assert (r.tested_sha, r.mode, r.row, r.reason) == (M, "FULL", 5, "pr_read_failed")


def test_cs_rsb2_phase_b_diff_failure_full() -> None:
    r = run(pr_event(), FakeApi([pull()]), FakeGit({M: [B, H]}, diff_fail=True))
    assert (r.mode, r.row, r.reason) == ("FULL", 5, "diff_failed")


def test_cs_rsb3_merge_base_after_deepen_and_bounded() -> None:
    git = FakeGit({M: [B, H]}, deepen_until=3)
    r = run(pr_event(), FakeApi([pull()]), git)
    assert (r.mode, git.deepens) == ("SCOPED", 3)
    git2 = FakeGit({M: [B, H]}, deepen_until=99)
    r2 = run(pr_event(), FakeApi([pull()]), git2)
    assert (r2.mode, r2.row, r2.reason, git2.deepens) == ("FULL", 5, "merge_base_missing", 10)


def test_cs_rsb4_superseded_head_stale() -> None:
    r = run(pr_event(head=H), FakeApi([pull(head=H2)]), FakeGit({M: [B, H]}))
    assert (r.tested_sha, r.head_sha, r.mode, r.row, r.reason) == (
        M,
        H,
        "STALE",
        0,
        "superseded_head",
    )


def test_cs_rsb5_api_labels_and_draft_used() -> None:
    r = run(pr_event(draft=True), FakeApi([pull(labels=("full-ci",))]), FakeGit({M: [B, H]}))
    assert (r.mode, r.row) == ("FULL", 3)
    r = run(pr_event(draft=True), FakeApi([pull(draft=False)]), FakeGit({M: [B, H]}))
    assert (r.mode, r.row) == ("FULL", 4)


def test_cs_rs13_phase_a_runs_before_phase_b() -> None:
    api = FakeApi([pull()])
    git = FakeGit({M: [X, H]})
    with pytest.raises(res().ResolveError):
        run(pr_event(), api, git)
    assert api.calls == [] and "merge_base" not in git.calls


# --- parsers ---------------------------------------------------------------------------------


def test_cs_p01_parse_name_status_z() -> None:
    data = (
        b"M\x00a/x.py\x00R100\x00old/y.py\x00new/y.py\x00C075\x00s.py\x00t.py\x00"
        b"D\x00gone.md\x00A\x00n.py\x00T\x00l.md\x00"
    )
    got = [(c.status, tuple(c.paths)) for c in res().parse_name_status_z(data)]
    assert got == [
        ("M", ("a/x.py",)),
        ("R100", ("old/y.py", "new/y.py")),
        ("C075", ("s.py", "t.py")),
        ("D", ("gone.md",)),
        ("A", ("n.py",)),
        ("T", ("l.md",)),
    ]


def test_cs_p02_parse_keeps_bad_utf8_for_selector() -> None:
    got = res().parse_name_status_z(b"M\x00documentation/\xff.md\x00")
    assert len(got) == 1 and "\udcff" in got[0].paths[0]


@pytest.mark.parametrize(
    "data",
    [
        b"M\x00a.py",
        b"R100\x00a.py\x00",
        b"X\x00a.py\x00",
        b"R\x00a\x00b\x00",
        b"R1000\x00a\x00b\x00",
        b"m\x00a.py\x00",
        b"M\x00",
        b"\x00",
    ],
)
def test_cs_p03_parse_transport_faults(data: bytes) -> None:
    with pytest.raises(res().DiffParseError):
        res().parse_name_status_z(data)


def test_cs_p04_parse_empty_is_empty() -> None:
    assert tuple(res().parse_name_status_z(b"")) == ()


def test_cs_p05_parse_commit_parents() -> None:
    assert res().parse_commit_parents(commit_text([B, H])) == [B, H]
    assert res().parse_commit_parents(commit_text([])) == []
    # a "parent" line in the message body is not a header
    assert res().parse_commit_parents(commit_text([B]) + f"parent {X}\n") == [B]


@pytest.mark.parametrize(
    "text",
    [
        "tree x\nparent abc\n\nm",
        f"tree x\nparent {B.upper()}\n\nm",
        f"tree x\nparent  {B}\n\nm",
        "",
    ],
)
def test_cs_p06_parse_commit_parents_malformed(text: str) -> None:
    with pytest.raises(res().ResolveError):
        res().parse_commit_parents(text)
