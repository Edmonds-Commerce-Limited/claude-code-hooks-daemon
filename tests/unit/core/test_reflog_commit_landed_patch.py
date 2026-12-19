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
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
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


@pytest.fixture
def merged(tmp_path: Path) -> tuple[Path, str, str, str]:
    """A repo on main with two side branches merged cleanly into ``other``.

    Returns (repo, merge commit, side tip, other tip); main holds none of them yet.
    """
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
    other_tip = git(repo, "rev-parse", "HEAD")
    side_tip = git(repo, "rev-parse", "side")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "side")
    merge = git(repo, "rev-parse", "HEAD")
    git(repo, "switch", "-q", "main")
    return repo, merge, side_tip, other_tip


def _saved(repo: Path, tip: str, candidates: list[str]) -> list[str] | None:
    return unlanded_commits(lambda *argv: run_git(repo, *argv), tip, candidates, ["main"])


def test_a_clean_merge_of_two_landed_parents_is_saved(merged: tuple[Path, str, str, str]) -> None:
    repo, merge, side_tip, other_tip = merged
    assert _saved(repo, merge, [merge]) == [merge]
    _land_the_patch(repo, side_tip)
    _land_the_patch(repo, other_tip)
    assert _saved(repo, merge, [merge]) == []


def test_a_merge_with_a_parent_not_held_is_not_saved(merged: tuple[Path, str, str, str]) -> None:
    repo, merge, side_tip, _ = merged
    _land_the_patch(repo, side_tip)
    assert _saved(repo, merge, [merge]) == [merge]


def test_a_merge_whose_parent_is_an_ancestor_of_the_target_is_saved(
    merged: tuple[Path, str, str, str],
) -> None:
    repo, merge, side_tip, other_tip = merged
    git(repo, "merge", "-q", "--ff-only", other_tip)
    _land_the_patch(repo, side_tip)
    assert _saved(repo, merge, [merge]) == []


def test_a_merge_with_a_nested_saved_merge_parent_is_saved(
    merged: tuple[Path, str, str, str],
) -> None:
    repo, _merge, side_tip, other_tip = merged
    git(repo, "switch", "-q", "-c", "third", git(repo, "merge-base", "main", "side"))
    (repo / "c.txt").write_text("c\n")
    git(repo, "add", "c.txt")
    git(repo, "commit", "-q", "-m", "c")
    third_tip = git(repo, "rev-parse", "HEAD")
    git(repo, "switch", "-q", "other")
    git(repo, "merge", "-q", "--no-ff", "-m", "outer", "third")
    outer = git(repo, "rev-parse", "HEAD")
    git(repo, "switch", "-q", "main")
    for tip in (side_tip, other_tip, third_tip):
        _land_the_patch(repo, tip)
    assert _saved(repo, outer, [outer]) == []


def test_a_merge_whose_tree_differs_from_the_clean_merge_is_not_saved(
    merged: tuple[Path, str, str, str],
) -> None:
    repo, _, side_tip, other_tip = merged
    git(repo, "switch", "-q", "--detach", other_tip)
    git(repo, "merge", "-q", "--no-ff", "--no-commit", side_tip)
    (repo / "evil.txt").write_text("smuggled\n")
    git(repo, "add", "evil.txt")
    git(repo, "commit", "-q", "-m", "evil merge")
    evil = git(repo, "rev-parse", "HEAD")
    git(repo, "switch", "-q", "main")
    _land_the_patch(repo, side_tip)
    _land_the_patch(repo, other_tip)
    assert _saved(repo, evil, [evil]) == [evil]


def test_a_conflicted_merge_resolved_by_hand_is_not_saved(tmp_path: Path) -> None:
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
    tips = []
    for branch, text in (("left", "left\n"), ("right", "right\n")):
        git(repo, "switch", "-q", "-c", branch, base)
        (repo / "f.txt").write_text(text)
        git(repo, "commit", "-q", "-am", branch)
        tips.append(git(repo, "rev-parse", "HEAD"))
    merge = subprocess.run(
        ["git", "merge", "--no-ff", "-m", "m", "left"], cwd=repo, capture_output=True, text=True
    )
    assert merge.returncode == 1
    (repo / "f.txt").write_text("resolved\n")
    git(repo, "commit", "-q", "-am", "resolved")
    resolved = git(repo, "rev-parse", "HEAD")
    git(repo, "switch", "-q", "main")
    git(repo, "merge", "-q", "--ff-only", tips[0])
    other = subprocess.run(
        ["git", "merge", "--no-ff", "-m", "m2", tips[1]], cwd=repo, capture_output=True, text=True
    )
    assert other.returncode == 1
    (repo / "f.txt").write_text("resolved differently\n")
    git(repo, "commit", "-q", "-am", "main resolution")
    # Both parents are now held by main, yet the conflicted merge is not a clean one.
    assert _saved(repo, resolved, [resolved]) == [resolved]


def test_an_octopus_merge_is_never_saved(merged: tuple[Path, str, str, str]) -> None:
    repo, _, side_tip, other_tip = merged
    base = git(repo, "merge-base", "side", "other")
    git(repo, "switch", "-q", "-c", "third", base)
    (repo / "c.txt").write_text("c\n")
    git(repo, "add", "c.txt")
    git(repo, "commit", "-q", "-m", "c")
    third_tip = git(repo, "rev-parse", "HEAD")
    git(repo, "switch", "-q", "--detach", base)
    git(repo, "merge", "-q", "--no-ff", "-m", "octopus", side_tip, other_tip, third_tip)
    octopus = git(repo, "rev-parse", "HEAD")
    assert len(git(repo, "rev-list", "--parents", "-n1", octopus).split()) == 4
    git(repo, "switch", "-q", "main")
    for tip in (side_tip, other_tip, third_tip):
        _land_the_patch(repo, tip)
    assert _saved(repo, octopus, [octopus]) == [octopus]


def test_a_merge_tree_failure_is_unreadable(merged: tuple[Path, str, str, str]) -> None:
    repo, merge, side_tip, other_tip = merged
    _land_the_patch(repo, side_tip)
    _land_the_patch(repo, other_tip)

    def failing(*argv: str) -> subprocess.CompletedProcess[str]:
        if argv[0] == "merge-tree":
            return subprocess.CompletedProcess(argv, 128, "", "fatal")
        return run_git(repo, *argv)

    assert unlanded_commits(failing, merge, [merge], ["main"]) is None
