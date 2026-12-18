"""CS selector rows S01-S29, M01-M02 (CS CP0 v1r2 section 2; plan v2 section 2.2/2.3).

Each row asserts the mode, the deciding plan-2.2 row number and the reason code; SCOPED rows
also assert the exact sorted path list. Precedence (first match wins):
  PR events: pr_read_failed (5) -> superseded (0, STALE) -> label (3) -> not draft (4) ->
  row 5 checks -> docs-only (6) -> scoped (7).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from cs_support import scope_map, sel

M05 = "haloflow/src/haloflow/m05/a.py"
DOC = "documentation/a/b.md"
B2_SUPPORT = "haloflow/tests/synthetic/b2_support.py"

ALWAYS_FULL = [
    "haloflow/src/haloflow/m01/**",
    "haloflow/src/haloflow/platform/**",
    "haloflow/src/haloflow/composition.py",
    "haloflow/src/haloflow/startup.py",
    "haloflow/tests/conftest.py",
    "haloflow/alembic/**",
    "haloflow/ci/**",
    "haloflow/scripts/**",
    "haloflow/locks/**",
    "haloflow/pyproject.toml",
    "haloflow/Makefile",
    "haloflow/alembic.ini",
    ".github/**",
    # PT GREEN (Codex 19765cc5 R2): shared PostgreSQL-cluster support used by every PT and
    # synthetic gated suite; PT CP0 classifies a change to it as FULL.
    B2_SUPPORT,
]

PINNED_MAP: dict[str, Any] = {
    "schema": 1,
    "max_files": 3000,
    "docs_allowlist": [
        "documentation/**/*.md",
        "documentation/**/*.png",
        "documentation/**/*.jpg",
        "documentation/**/*.svg",
        "*.md",
    ],
    "docs_denylist": ["CLAUDE.md", "AGENTS.md"],
    "always_full": ALWAYS_FULL,
    "scoped": [
        {
            "paths": ["haloflow/src/haloflow/m05/**", "haloflow/tests/m05/**"],
            "targets": ["tests/m05"],
        },
        {
            "paths": ["haloflow/src/haloflow/m02/**", "haloflow/tests/m02/**"],
            "targets": ["tests/m02", "tests/m05"],
        },
        {
            "paths": ["haloflow/src/haloflow/synthetic/**", "haloflow/tests/synthetic/**"],
            "targets": ["tests/m05", "tests/synthetic"],
        },
        {"paths": ["haloflow/tests/platform/**"], "targets": ["tests/platform"]},
    ],
}


def ch(status: str, *paths: str) -> Any:
    return sel().Change(status=status, paths=tuple(paths))


def pr(
    changes: list[Any] | None,
    *,
    action: str = "synchronize",
    draft: bool = True,
    labels: tuple[str, ...] = (),
    payload_draft: bool | None = None,
    flags: frozenset[str] = frozenset(),
    superseded: bool = False,
) -> Any:
    return sel().Ctx(
        event="pull_request",
        action=action,
        payload_draft=draft if payload_draft is None else payload_draft,
        api_draft=draft,
        api_labels=labels,
        changes=None if changes is None else tuple(changes),
        flags=flags,
        superseded=superseded,
    )


def decide(ctx: Any) -> Any:
    return sel().select_mode(ctx, scope_map())


def expect(
    d: Any, mode: str, row: int, reason: str | None = None, paths: tuple[str, ...] | None = None
) -> None:
    assert (d.mode, d.row) == (mode, row), d
    if reason is not None:
        assert d.reason == reason, d
    if paths is not None:
        assert tuple(d.paths) == paths, d
    if mode != "SCOPED":
        assert tuple(d.paths) == (), d


# --- rows 1-2: push and dispatch -------------------------------------------------------------


@pytest.mark.parametrize("ref", ["refs/heads/main", "refs/heads/feature/m01-tenant-context"])
def test_cs_s01_s02_push_protected_branch_full(ref: str) -> None:
    expect(decide(sel().Ctx(event="push", ref=ref)), "FULL", 1, "push_protected")


@pytest.mark.parametrize(
    "ctx",
    [
        {"event": "push", "ref": "refs/heads/other"},
        {"event": "schedule"},
        {"event": "pull_request_target"},
    ],
)
def test_cs_s03_unexpected_event_full(ctx: dict[str, Any]) -> None:
    expect(decide(sel().Ctx(**ctx)), "FULL", 5, "unexpected_event")


def test_cs_s04_dispatch_full() -> None:
    expect(decide(sel().Ctx(event="workflow_dispatch")), "FULL", 2, "dispatch")


# --- row 3: label -----------------------------------------------------------------------------


def test_cs_s05a_labeled_full_ci_full() -> None:
    expect(
        decide(pr([ch("M", M05)], action="labeled", labels=("full-ci",))),
        "FULL",
        3,
        "label_full_ci",
    )


def test_cs_s05b_label_retained_on_push_full() -> None:
    expect(decide(pr([ch("M", M05)], labels=("x", "full-ci"))), "FULL", 3, "label_full_ci")


def test_cs_s05c_unlabeled_back_to_scoped() -> None:
    expect(
        decide(pr([ch("M", M05)], action="unlabeled", labels=("x",))),
        "SCOPED",
        7,
        "scoped",
        ("tests/m05",),
    )


def test_cs_s05d_api_snapshot_decides_labels() -> None:
    # payload labels are not an input at all; only the API snapshot reaches Ctx.
    expect(decide(pr([ch("M", M05)], labels=())), "SCOPED", 7, "scoped", ("tests/m05",))
    expect(decide(pr([ch("M", M05)], labels=("full-ci",))), "FULL", 3, "label_full_ci")


def test_cs_s05f_label_precedes_not_draft() -> None:
    """GREEN delta (CS GREEN mutation S-a survived the frozen rows): row 3 is checked before
    row 4, so a labelled non-draft PR reports row 3, on every PR action."""
    for action in ("opened", "synchronize", "labeled", "ready_for_review"):
        d = decide(pr([ch("M", M05)], action=action, draft=False, labels=("full-ci",)))
        expect(d, "FULL", 3, "label_full_ci")
    expect(
        decide(pr([ch("M", M05)], draft=True, payload_draft=False, labels=("full-ci",))),
        "FULL",
        3,
        "label_full_ci",
    )


def test_cs_s05e_label_name_exact() -> None:
    for name in ("Full-CI", "full_ci", "full-ci ", "fullci"):
        expect(decide(pr([ch("M", M05)], labels=(name,))), "SCOPED", 7, "scoped", ("tests/m05",))


# --- row 4: not draft -------------------------------------------------------------------------


@pytest.mark.parametrize("action", ["opened", "reopened", "synchronize", "ready_for_review"])
def test_cs_s06_non_draft_full(action: str) -> None:
    expect(decide(pr([ch("M", M05)], action=action, draft=False)), "FULL", 4, "not_draft")


def test_cs_s06b_draft_requires_both_payload_and_api() -> None:
    expect(decide(pr([ch("M", M05)], draft=True, payload_draft=False)), "FULL", 4, "not_draft")
    ctx = sel().Ctx(
        event="pull_request",
        action="synchronize",
        payload_draft=True,
        api_draft=False,
        api_labels=(),
        changes=(ch("M", M05),),
    )
    expect(decide(ctx), "FULL", 4, "not_draft")


# --- row 7: scoped ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "targets"),
    [
        ("haloflow/src/haloflow/m05/x.py", ("tests/m05",)),  # S07
        ("haloflow/tests/m05/deep/test_x.py", ("tests/m05",)),
        ("haloflow/tests/m02/test_x.py", ("tests/m02", "tests/m05")),  # S08
        ("haloflow/src/haloflow/m02/x.py", ("tests/m02", "tests/m05")),
        ("haloflow/src/haloflow/synthetic/x.py", ("tests/m05", "tests/synthetic")),  # S09
        ("haloflow/tests/synthetic/fixtures/a.json", ("tests/m05", "tests/synthetic")),
        ("haloflow/tests/platform/test_x.py", ("tests/platform",)),  # S10
    ],
)
def test_cs_s07_s10_scope_map_targets(path: str, targets: tuple[str, ...]) -> None:
    expect(decide(pr([ch("M", path)])), "SCOPED", 7, "scoped", targets)


def test_cs_s11_union_sorted_dedup_docs_contribute_nothing() -> None:
    d = decide(
        pr(
            [
                ch("M", "haloflow/src/haloflow/synthetic/x.py"),
                ch("M", M05),
                ch("A", "haloflow/tests/m05/t.py"),
                ch("M", DOC),
            ]
        )
    )
    expect(d, "SCOPED", 7, "scoped", ("tests/m05", "tests/synthetic"))


# --- row 5: always-full, unmapped, invalid ---------------------------------------------------


def _example(glob: str) -> str:
    return glob.replace("**", "deep/x.py") if glob.endswith("**") else glob


@pytest.mark.parametrize("glob", ALWAYS_FULL)
def test_cs_s12_each_always_full_entry(glob: str) -> None:
    path = _example(glob)
    expect(decide(pr([ch("M", path)])), "FULL", 5, "always_full_path")
    # also when mixed with a scoped path and docs
    expect(decide(pr([ch("M", M05), ch("M", path), ch("M", DOC)])), "FULL", 5, "always_full_path")


def test_cs_s12b_every_map_entry_is_exercised() -> None:
    assert list(scope_map().always_full) == ALWAYS_FULL


def test_cs_s12c_b2_support_only_draft_is_full() -> None:
    """PT GREEN (Codex 19765cc5 R2): a draft PR that changes only b2_support.py is FULL (row 5),
    although the path also matches the scoped tests/synthetic/** entry; a sibling file under
    tests/synthetic stays SCOPED, so the exception is exactly this one file."""
    expect(decide(pr([ch("M", B2_SUPPORT)])), "FULL", 5, "always_full_path")
    d = decide(pr([ch("M", "haloflow/tests/synthetic/test_other.py")]))
    assert (d.mode, d.row) == ("SCOPED", 7), d


@pytest.mark.parametrize(
    "path",
    [
        "haloflow/README.md",
        "haloflow/src/haloflow/m03/x.py",
        "haloflow/src/haloflow/config.py",
        "haloflow/tests/cs/test_x.py",
        "haloflow/tests/rf/test_x.py",
        "other/x.py",
        "Makefile",
    ],
)
def test_cs_s13_unmapped_path_full(path: str) -> None:
    expect(decide(pr([ch("M", path)])), "FULL", 5, "unmapped_path")
    expect(decide(pr([ch("M", M05), ch("M", path)])), "FULL", 5, "unmapped_path")


# --- row 6: docs only ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "documentation/a/b.md",
        "documentation/a.md",
        "README.md",
        "documentation/x.png",
        "documentation/i/x.jpg",
        "documentation/x.svg",
    ],
)
def test_cs_s14_docs_only_none(path: str) -> None:
    expect(decide(pr([ch("M", path)])), "NONE", 6, "docs_only")


def test_cs_s14b_several_docs_none() -> None:
    expect(
        decide(pr([ch("M", DOC), ch("A", "README.md"), ch("D", "documentation/x.svg")])),
        "NONE",
        6,
        "docs_only",
    )


@pytest.mark.parametrize("path", ["CLAUDE.md", "AGENTS.md"])
def test_cs_s15_root_agent_docs_full(path: str) -> None:
    expect(decide(pr([ch("M", path)])), "FULL", 5, "unmapped_path")


@pytest.mark.parametrize(
    "path",
    [
        "documentation/x.txt",
        "Documentation/x.md",
        "docs/x.md",
        "haloflow/x.md",
        "x.png",
        "documentation/x.MD",
        "documentation/x.md.py",
        "README.md/x.py",
    ],
)
def test_cs_s16_docs_negatives_full(path: str) -> None:
    expect(decide(pr([ch("M", path)])), "FULL", 5, "unmapped_path")


# --- renames, copies, deletions ---------------------------------------------------------------


def test_cs_s17_rename_old_name_counts_scoped() -> None:
    expect(
        decide(pr([ch("R100", M05, "documentation/a.md")])), "SCOPED", 7, "scoped", ("tests/m05",)
    )


def test_cs_s18_rename_from_always_full_full() -> None:
    expect(
        decide(pr([ch("R090", "haloflow/src/haloflow/m01/a.py", M05)])),
        "FULL",
        5,
        "always_full_path",
    )
    expect(
        decide(pr([ch("R090", M05, "haloflow/src/haloflow/m01/a.py")])),
        "FULL",
        5,
        "always_full_path",
    )


def test_cs_s19_deletions() -> None:
    expect(decide(pr([ch("D", "haloflow/src/haloflow/m01/x.py")])), "FULL", 5, "always_full_path")
    expect(decide(pr([ch("D", DOC)])), "NONE", 6, "docs_only")


def test_cs_s20_copy_and_type_change() -> None:
    expect(
        decide(pr([ch("C075", M05, "haloflow/src/haloflow/m02/b.py")])),
        "SCOPED",
        7,
        "scoped",
        ("tests/m02", "tests/m05"),
    )
    expect(decide(pr([ch("T", "documentation/x.md")])), "NONE", 6, "docs_only")
    expect(decide(pr([ch("T", "haloflow/src/haloflow/m01/x.py")])), "FULL", 5, "always_full_path")


# --- row 5: list integrity and phase B flags --------------------------------------------------


def test_cs_s21_empty_list_full() -> None:
    expect(decide(pr([])), "FULL", 5, "empty_diff")


def test_cs_s21b_no_list_full() -> None:
    expect(decide(pr(None)), "FULL", 5, "diff_failed")


def test_cs_s22_file_count_boundary() -> None:
    many = [ch("M", f"haloflow/tests/m05/t{i}.py") for i in range(3001)]
    expect(decide(pr(many)), "FULL", 5, "too_many_files")
    expect(decide(pr(many[:3000])), "SCOPED", 7, "scoped", ("tests/m05",))


@pytest.mark.parametrize(
    "flag", ["base_missing", "merge_base_missing", "diff_failed", "diff_parse_failed"]
)
def test_cs_s23_phase_b_flags_full(flag: str) -> None:
    expect(decide(pr([ch("M", M05)], flags=frozenset({flag}))), "FULL", 5, flag)


def test_cs_s23b_pr_read_failed_full() -> None:
    ctx = sel().Ctx(
        event="pull_request",
        action="synchronize",
        payload_draft=True,
        api_draft=None,
        api_labels=None,
        changes=(ch("M", M05),),
        flags=frozenset({"pr_read_failed"}),
    )
    expect(decide(ctx), "FULL", 5, "pr_read_failed")


@pytest.mark.parametrize(
    "path",
    [
        "",
        "/haloflow/src/haloflow/m05/a.py",
        "./documentation/a.md",
        "../documentation/a.md",
        "haloflow/src/../src/haloflow/m05/a.py",
        "haloflow\\src\\haloflow\\m05\\a.py",
        "documentation/a\x01.md",
        "documentation/a\x7f.md",
        "documentation/a\ndoc.md",
        "documentation/\udcff.md",
        "documentation/dir/",
    ],
)
def test_cs_s24_invalid_path_content_full(path: str) -> None:
    expect(decide(pr([ch("M", path)])), "FULL", 5, "invalid_path")
    expect(decide(pr([ch("M", DOC), ch("M", path)])), "FULL", 5, "invalid_path")


# --- precedence ------------------------------------------------------------------------------


def test_cs_s25_docs_only_non_draft_full_row4() -> None:
    expect(decide(pr([ch("M", DOC)], draft=False)), "FULL", 4, "not_draft")


def test_cs_s26_docs_only_with_label_full_row3() -> None:
    expect(decide(pr([ch("M", DOC)], labels=("full-ci",))), "FULL", 3, "label_full_ci")


def test_cs_s27_always_full_plus_docs_not_none() -> None:
    expect(
        decide(pr([ch("M", ".github/workflows/m01.yml"), ch("M", DOC)])),
        "FULL",
        5,
        "always_full_path",
    )


def test_cs_s28_selector_internal_fault_is_not_swallowed_into_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A fault inside select_mode propagates (the resolve CLI turns it into FULL, C14); the
    selector itself never returns a reduced scope from a failed lookup."""
    s = sel()
    sm = scope_map()

    def boom(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("injected")

    monkeypatch.setattr(sm, "classify", boom, raising=True)
    with pytest.raises(RuntimeError):
        s.select_mode(pr([ch("M", M05)]), sm)


def test_cs_s29_superseded_head_stale_precedes_label_and_ready() -> None:
    for kw in ({}, {"labels": ("full-ci",)}, {"draft": False}):
        expect(decide(pr([ch("M", M05)], superseded=True, **kw)), "STALE", 0, "superseded_head")


def test_cs_s29b_push_and_dispatch_never_stale() -> None:
    expect(decide(sel().Ctx(event="push", ref="refs/heads/main", superseded=True)), "FULL", 1)
    expect(decide(sel().Ctx(event="workflow_dispatch", superseded=True)), "FULL", 2)


# --- scope map -------------------------------------------------------------------------------


def test_cs_m01_shipped_scope_map_is_pinned() -> None:
    raw = json.loads(Path(sel().DEFAULT_SCOPE_MAP).read_text(encoding="utf-8"))
    assert raw == PINNED_MAP


@pytest.mark.parametrize(
    "mutation",
    [
        lambda m: m.update(extra=1),
        lambda m: m.pop("always_full"),
        lambda m: m.update(always_full="haloflow/ci/**"),
        lambda m: m["scoped"][0].update(targets=[]),
        lambda m: m["scoped"][0].update(paths=[]),
        lambda m: m["scoped"][0].update(other=1),
        lambda m: m.update(schema=2),
        lambda m: m.update(max_files="3000"),
    ],
)
def test_cs_m02_bad_scope_map_rejected(tmp_path: Path, mutation: Any) -> None:
    m = json.loads(json.dumps(PINNED_MAP))
    mutation(m)
    p = tmp_path / "scope-map.json"
    p.write_text(json.dumps(m), encoding="utf-8")
    with pytest.raises(sel().ScopeMapError):
        sel().load_scope_map(p)


def test_cs_m02b_duplicate_key_rejected(tmp_path: Path) -> None:
    text = json.dumps(PINNED_MAP)
    p = tmp_path / "scope-map.json"
    p.write_text(text[:-1] + ', "schema": 1}', encoding="utf-8")
    with pytest.raises(sel().ScopeMapError):
        sel().load_scope_map(p)
