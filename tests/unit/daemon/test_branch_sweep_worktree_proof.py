"""``branch-sweep --clean --apply`` re-reads a worktree's proof before it removes it (Plan 00646 Task 2.2).

The sweep reads the proof when it plans, and the removal compares it again. A commit
landed in the worktree during the archive step changes the tip, which the blockers
(``git status``, ignored content) cannot see.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.support.scratch_tree import build_git_project, commit_file, git

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_cleanup import (
    CleanupReport,
    ScratchEvacuator,
    _BulkPlan,
    _Outcome,
    _run_batch,
    clean_sweep,
    render,
)

_NAME = "merged-work"
_RELATIVE = f"untracked/worktrees/{_NAME}"


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Test Author")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Test Author")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.com")
    monkeypatch.setenv("HOME", str(tmp_path))


@pytest.fixture
def main(tmp_path: Path) -> Path:
    """A main checkout and a linked worktree whose branch is merged and pushed."""
    project = build_git_project(tmp_path).project
    (project / ".claude" / "hooks-daemon").mkdir(parents=True, exist_ok=True)
    worktree = project / _RELATIVE
    git(project, "worktree", "add", "-q", "-b", _NAME, str(worktree))
    commit_file(worktree, "src/feature.py", "print('feature')\n", "feature")
    git(project, "merge", "-q", "--ff-only", _NAME)
    git(project, "push", "-q", "origin", "main")
    git(project, "fetch", "-q", "origin")
    # One scratch entry, so the sweep archives first and the evacuator runs between
    # the plan and the removal.
    scratch = worktree / "untracked" / "scratch"
    scratch.mkdir(parents=True)
    (scratch / "note.txt").write_text("note\n", encoding="utf-8")
    return project


def _sweep(main: Path, evacuator: ScratchEvacuator) -> CleanupReport:
    return clean_sweep(
        main,
        BranchesConfig(),
        dry_run=False,
        untracked=main / "untracked",
        evacuate=evacuator,
    )


def test_a_commit_landed_after_the_plan_keeps_the_worktree(
    main: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from claude_code_hooks_daemon.core import merged_worktree_disposal

    worktree = main / _RELATIVE
    real = merged_worktree_disposal.dispose_leftovers

    def land_then_dispose(held_by: Path, **kwargs: Any) -> Any:
        git(held_by, "commit", "-q", "--allow-empty", "-m", "late work")
        return real(held_by, **kwargs)

    monkeypatch.setattr(merged_worktree_disposal, "dispose_leftovers", land_then_dispose)

    report = _sweep(main, lambda _b, _p, _d: (True, ()))

    lines = render(report)
    assert worktree.exists(), lines
    assert worktree not in report.removed_worktrees
    assert any("changed while" in line for line in report.skipped), lines


def test_a_plan_with_no_proof_for_a_held_worktree_refuses_the_removal(main: Path) -> None:
    worktree = main / _RELATIVE
    for child in (worktree / "untracked" / "scratch").iterdir():
        child.unlink()
    plan = _BulkPlan(
        repo=main,
        config=BranchesConfig(),
        default="main",
        targets=("main",),
        line_targets=(),
        never_work=(),
        proven=frozenset({_NAME}),
        remote_tips={},
        worktrees={_NAME: worktree},
        proofs={},
    )
    outcome = _Outcome()

    _run_batch(plan, [_NAME], outcome)

    assert worktree.exists()
    assert outcome.removed == []
    assert any("holds no proof" in line for line in outcome.skipped), outcome.skipped


def test_an_unchanged_worktree_is_removed_and_the_report_names_its_proof(main: Path) -> None:
    worktree = main / _RELATIVE

    def archive(_branch: str, path: Path, dry_run: bool) -> tuple[bool, tuple[str, ...]]:
        if not dry_run:
            for child in (path / "untracked" / "scratch").iterdir():
                child.unlink()
        return True, ()

    report = _sweep(main, archive)

    lines = render(report)
    assert not worktree.exists(), lines
    assert any(line.startswith("Removed worktree:") and "(proof: tip " in line for line in lines)
