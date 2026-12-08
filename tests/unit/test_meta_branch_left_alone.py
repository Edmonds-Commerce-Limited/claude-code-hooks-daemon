"""No sweep, slate or delete proof judges or offers the `plans` meta branch (Plan 00649, 2.2 d)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import worktree_side
from claude_code_hooks_daemon.core.release_slate import CiRunState, collect_slate
from claude_code_hooks_daemon.core.worktree_side import is_meta_branch
from claude_code_hooks_daemon.daemon.branch_safety import REFUSAL_PROTECTED, classify_branch
from claude_code_hooks_daemon.utils.git_repo import meta_branch_for_checkout
from tests.support.git_fixtures import git_setup_timeout


def git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, timeout=git_setup_timeout()
    )


def _config(repo: Path, storage: str) -> None:
    config = repo / ".claude" / "hooks-daemon.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(f"version: '2.0'\nplan_workflow:\n  storage: {storage}\n")


@pytest.fixture
def hybrid_repo(tmp_git_repo: Path) -> Path:
    _config(tmp_git_repo, "hybrid")
    git(tmp_git_repo, "branch", "plans")
    git(tmp_git_repo, "branch", "feature")
    return tmp_git_repo


@pytest.fixture
def tree_repo(tmp_git_repo: Path) -> Path:
    _config(tmp_git_repo, "tree")
    git(tmp_git_repo, "branch", "plans")
    return tmp_git_repo


class TestIsMetaBranch:
    def test_true_for_the_meta_branch_in_hybrid(self, hybrid_repo: Path) -> None:
        assert is_meta_branch(hybrid_repo, "plans") is True

    def test_false_for_a_work_branch(self, hybrid_repo: Path) -> None:
        assert is_meta_branch(hybrid_repo, "feature") is False

    def test_false_in_tree_storage(self, tree_repo: Path) -> None:
        assert is_meta_branch(tree_repo, "plans") is False


class TestBranchSafety:
    def test_the_meta_branch_is_refused_as_protected(self, hybrid_repo: Path) -> None:
        verdict = classify_branch(hybrid_repo, "plans")
        assert verdict.refusal == REFUSAL_PROTECTED

    def test_a_work_branch_is_not_refused_as_protected(self, hybrid_repo: Path) -> None:
        assert classify_branch(hybrid_repo, "feature").refusal != REFUSAL_PROTECTED

    def test_tree_storage_judges_a_plans_branch_as_before(self, tree_repo: Path) -> None:
        assert classify_branch(tree_repo, "plans").refusal != REFUSAL_PROTECTED


def _run_git(cwd: Path, *args: str, **_: object) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
        check=False,
    )


def _green(sha: str) -> CiRunState:
    return CiRunState(sha=sha, status="completed", conclusion="success")


def _commit_on(repo: Path, branch: str) -> None:
    git(repo, "checkout", "-q", branch)
    (repo / f"{branch}.txt").write_text("x")
    git(repo, "add", f"{branch}.txt")
    git(repo, "commit", "-q", "-m", branch)
    git(repo, "checkout", "-q", "-")


def _slate_branches(repo: Path) -> list[str]:
    git(repo, "branch", "-M", "main")
    report = collect_slate(
        repo_root=repo,
        plan_root=repo / "CLAUDE" / "Plan",
        archive_dir_names=frozenset({"Completed"}),
        run_fn=_run_git,
        ci_lookup=_green,
    )
    return [branch.name for branch in report.branches_ahead]


def _count_meta_lookups(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Count how often the config is consulted for the meta branch."""
    calls: list[Path] = []

    def counting(checkout: Path) -> str | None:
        calls.append(checkout)
        return meta_branch_for_checkout(checkout)

    monkeypatch.setattr(worktree_side, "meta_branch_for_checkout", counting)
    return calls


class TestMetaBranchResolvedOnce:
    def test_slate_resolves_once_for_many_branches(
        self, hybrid_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        git(hybrid_repo, "branch", "other")
        _commit_on(hybrid_repo, "plans")
        _commit_on(hybrid_repo, "feature")
        _commit_on(hybrid_repo, "other")
        calls = _count_meta_lookups(monkeypatch)
        assert sorted(_slate_branches(hybrid_repo)) == ["feature", "other"]
        assert len(calls) == 1

    def test_classify_with_a_resolved_meta_branch_does_not_look_again(
        self, hybrid_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        resolved = worktree_side.resolve_meta_branch(hybrid_repo)
        calls = _count_meta_lookups(monkeypatch)
        assert classify_branch(hybrid_repo, "plans", meta_branch=resolved).refusal == (
            REFUSAL_PROTECTED
        )
        assert classify_branch(hybrid_repo, "feature", meta_branch=resolved).refusal != (
            REFUSAL_PROTECTED
        )
        assert calls == []


class TestReleaseSlate:
    def test_hybrid_slate_leaves_the_meta_branch_out(self, hybrid_repo: Path) -> None:
        _commit_on(hybrid_repo, "plans")
        _commit_on(hybrid_repo, "feature")
        assert _slate_branches(hybrid_repo) == ["feature"]

    def test_tree_slate_still_lists_a_plans_branch(self, tree_repo: Path) -> None:
        _commit_on(tree_repo, "plans")
        assert _slate_branches(tree_repo) == ["plans"]
