"""A commit only a HEAD reflog holds is saved when its patch is already on the default (#832).

The stop guard and worktree-reap flag a reflog-only commit and advise a branch for it. A
commit whose patch-id is already on the default branch or a declared integration line
holds nothing a removal would lose, so neither flags it and neither gives that advice.
Each test first proves the commit IS flagged while its patch is unique, then lands the
same patch on the default through a cherry-pick (a different commit, the same patch-id).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_stop_guard, scratch_worktree_release
from claude_code_hooks_daemon.core.branch_inventory import build_inventory
from claude_code_hooks_daemon.core.branch_stop_guard import StopCheck, StopFinding, judge_stop
from claude_code_hooks_daemon.core.scratch_worktree_release import unlanded_commits
from claude_code_hooks_daemon.core.worktree_reaping import collect_worktree_states
from claude_code_hooks_daemon.utils.git_repo import run_git
from tests.support.git_fixtures import git_setup_timeout


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True, timeout=git_setup_timeout()
    )
    return done.stdout.strip()


@pytest.fixture
def detached(tmp_path: Path) -> tuple[Path, Path, str]:
    """A detached worktree whose HEAD reflog alone holds a commit of unique work."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    git(repo, "config", "commit.gpgsign", "false")
    (repo / "f.txt").write_text("base\n")
    git(repo, "add", "f.txt")
    git(repo, "commit", "-q", "-m", "base")
    base = git(repo, "rev-parse", "HEAD")
    tree = repo / "untracked" / "worktrees" / "det"
    git(repo, "worktree", "add", "-q", "--detach", str(tree), base)
    (tree / "work.txt").write_text("work\n")
    git(tree, "add", "work.txt")
    git(tree, "commit", "-q", "-m", "work")
    lost = git(tree, "rev-parse", "HEAD")
    git(tree, "checkout", "-q", "--detach", base)
    return repo, tree, lost


def _land_the_patch(repo: Path, commit: str) -> None:
    """Land ``commit``'s patch on main as a DIFFERENT commit (main moves first, so the
    cherry-pick cannot reproduce the same object)."""
    git(repo, "commit", "-q", "--allow-empty", "-m", "unrelated work on main")
    git(repo, "cherry-pick", commit)
    assert git(repo, "rev-parse", "HEAD") != commit


def _flagged(repo: Path) -> list[StopFinding]:
    config = BranchesConfig(default="main")
    judgement = judge_stop(
        repo, build_inventory(repo, config), config, session_id="s-landed", agent_id=None
    )
    return [f for f in judgement.findings if f.check == StopCheck.DETACHED_REFLOG_ONLY]


def _unheld(repo: Path, tree: Path) -> str | None:
    states = collect_worktree_states(repo, "main")
    return next(item for item in states if item.path.resolve() == tree.resolve()).reflog_unheld


def test_the_stop_guard_does_not_flag_a_commit_whose_patch_is_on_the_default(
    detached: tuple[Path, Path, str],
) -> None:
    repo, _, lost = detached
    assert [f.tip for f in _flagged(repo)] == [lost]
    _land_the_patch(repo, lost)
    assert _flagged(repo) == []


def test_worktree_reap_does_not_keep_a_commit_whose_patch_is_on_the_base(
    detached: tuple[Path, Path, str],
) -> None:
    repo, tree, lost = detached
    assert _unheld(repo, tree) == lost
    _land_the_patch(repo, lost)
    assert _unheld(repo, tree) == ""


def test_a_patch_comparison_git_cannot_read_leaves_the_commit_at_risk(
    detached: tuple[Path, Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, tree, lost = detached
    _land_the_patch(repo, lost)
    monkeypatch.setattr(scratch_worktree_release, "unlanded_commits", lambda *_a, **_k: None)
    monkeypatch.setattr(branch_stop_guard, "unlanded_commits", lambda *_a, **_k: None)
    assert _flagged(repo) == []
    config = BranchesConfig(default="main")
    findings = judge_stop(
        repo, build_inventory(repo, config), config, session_id="s-landed", agent_id=None
    ).findings
    assert len([f for f in findings if f.check == StopCheck.DETACHED_UNCHECKED]) == 1
    assert _unheld(repo, tree) is None


def test_a_merge_commit_in_the_reflog_is_never_landed(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    git(repo, "config", "commit.gpgsign", "false")
    (repo / "f.txt").write_text("base\n")
    git(repo, "add", "f.txt")
    git(repo, "commit", "-q", "-m", "base")
    base = git(repo, "rev-parse", "HEAD")
    for branch, name in (("side", "b.txt"), ("other", "a.txt")):
        git(repo, "switch", "-q", "-c", branch, base)
        (repo / name).write_text(f"{name}\n")
        git(repo, "add", name)
        git(repo, "commit", "-q", "-m", name)
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "side")
    merge = git(repo, "rev-parse", "HEAD")
    git(repo, "switch", "-q", "main")
    _land_the_patch(repo, git(repo, "rev-parse", "side"))
    _land_the_patch(repo, git(repo, "rev-parse", "other^"))
    unlanded = unlanded_commits(lambda *argv: run_git(repo, *argv), merge, [merge], ["main"])
    assert unlanded == [merge]
