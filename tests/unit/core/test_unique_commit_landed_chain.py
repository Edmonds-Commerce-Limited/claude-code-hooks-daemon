"""``unique_commit_reason`` judges EVERY unheld commit by patch, not only the ones the record names (#832).

A detached worktree whose HEAD reflog names only the tip T over an older commit X holds X
only through T. T's patch landing on the default saves T and nothing beneath it, so X
must be judged on its own. The landing targets are also filtered: a stale tracking ref, a
commit id nothing holds and an unreadable id save nothing.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.scratch_worktree_release import PATCH_COMPARISONS
from claude_code_hooks_daemon.core.worktree_side import unique_commit_reason
from tests.support.git_fixtures import git_setup_timeout

_MAIN = "refs/heads/main"
_OWN_RECORD = "held only by its own record"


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


def _write_commit(repo: Path, name: str) -> str:
    """Commit a new file ``name`` on the current HEAD and return the new commit."""
    (repo / name).write_text(f"{name}\n")
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", name)
    return git(repo, "rev-parse", "HEAD")


def _land(repo: Path, *commits: str) -> None:
    """Land each commit's patch on main as a DIFFERENT commit (main moves first)."""
    git(repo, "checkout", "-q", "main")
    git(repo, "commit", "-q", "--allow-empty", "-m", "unrelated work on main")
    for commit in commits:
        git(repo, "cherry-pick", commit)


def _reason(repo: Path, tree: Path, landed_on: list[str]) -> str | None:
    return unique_commit_reason(
        repo,
        tree,
        timeout=Timeout.GIT_WORKTREE,
        live_heads_fn=lambda _remote: {},
        landed_on=landed_on,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    git(repo, "config", "commit.gpgsign", "false")
    _write_commit(repo, "base.txt")
    return repo


def _detach_at(repo: Path, tip: str, *, drop: tuple[str, ...]) -> Path:
    """A detached worktree at ``tip`` (its reflog names only ``tip``); ``drop`` branches deleted."""
    tree = repo / "untracked" / "worktrees" / "det"
    git(repo, "worktree", "add", "-q", "--detach", str(tree), tip)
    for branch in drop:
        git(repo, "branch", "-q", "-D", branch)
    return tree


@pytest.fixture
def chain(repo: Path) -> tuple[Path, str, str]:
    """A detached worktree at T over X, both held by nothing but the worktree's record."""
    git(repo, "checkout", "-q", "-b", "work")
    x = _write_commit(repo, "x.txt")
    t = _write_commit(repo, "t.txt")
    git(repo, "checkout", "-q", "main")
    return _detach_at(repo, t, drop=("work",)), x, t


def test_a_landed_tip_over_an_unlanded_parent_keeps_the_worktree(
    repo: Path, chain: tuple[Path, str, str]
) -> None:
    tree, x, t = chain
    _land(repo, t)
    reason = _reason(repo, tree, [_MAIN])
    assert reason is not None
    assert x in reason


def test_a_whole_chain_that_landed_is_removable(repo: Path, chain: tuple[Path, str, str]) -> None:
    tree, x, t = chain
    _land(repo, x, t)
    assert _reason(repo, tree, [_MAIN]) is None


def test_without_targets_the_chain_is_kept(repo: Path, chain: tuple[Path, str, str]) -> None:
    tree, _x, _t = chain
    reason = _reason(repo, tree, [])
    assert reason is not None
    assert _OWN_RECORD in reason


def _landed_long_chain(repo: Path, length: int) -> Path:
    """A detached worktree at the tip of ``length`` commits, each one's patch landed on main."""
    git(repo, "checkout", "-q", "-b", "work")
    base = git(repo, "rev-parse", "main")
    for index in range(length):
        _write_commit(repo, f"chain-{index}.txt")
    tip = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    tree = _detach_at(repo, tip, drop=("work",))
    git(repo, "commit", "-q", "--allow-empty", "-m", "unrelated work on main")
    git(repo, "cherry-pick", f"{base}..{tip}")
    return tree


def test_a_landed_chain_at_the_comparison_cap_is_removable(repo: Path) -> None:
    tree = _landed_long_chain(repo, PATCH_COMPARISONS)
    assert _reason(repo, tree, [_MAIN]) is None


def test_a_landed_chain_over_the_comparison_cap_is_kept(repo: Path) -> None:
    tree = _landed_long_chain(repo, PATCH_COMPARISONS + 1)
    reason = _reason(repo, tree, [_MAIN])
    assert reason is not None
    assert _OWN_RECORD in reason


@pytest.fixture
def merged(repo: Path) -> tuple[Path, str, str, str]:
    """A detached worktree at a clean merge M of P (over A) and Q; returns (tree, A, P, Q)."""
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "p", base)
    a = _write_commit(repo, "a.txt")
    p = _write_commit(repo, "p.txt")
    git(repo, "checkout", "-q", "-b", "q", base)
    q = _write_commit(repo, "q.txt")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", p)
    merge = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    return _detach_at(repo, merge, drop=("p", "q")), a, p, q


def test_a_merge_whose_parent_has_an_unlanded_ancestor_keeps_the_worktree(
    repo: Path, merged: tuple[Path, str, str, str]
) -> None:
    tree, _a, p, q = merged
    _land(repo, p, q)
    reason = _reason(repo, tree, [_MAIN])
    assert reason is not None
    assert _OWN_RECORD in reason


def test_a_merge_whose_parents_and_their_ancestors_landed_is_removable(
    repo: Path, merged: tuple[Path, str, str, str]
) -> None:
    tree, a, p, q = merged
    _land(repo, a, p, q)
    assert _reason(repo, tree, [_MAIN]) is None


@pytest.fixture
def single(repo: Path) -> tuple[Path, str]:
    """A detached worktree at one commit T; returns (tree, T)."""
    git(repo, "checkout", "-q", "-b", "work")
    t = _write_commit(repo, "t.txt")
    git(repo, "checkout", "-q", "main")
    return _detach_at(repo, t, drop=("work",)), t


def test_a_stale_tracking_ref_target_saves_nothing(repo: Path, single: tuple[Path, str]) -> None:
    tree, t = single
    _land(repo, t)
    landed = git(repo, "rev-parse", "main")
    git(repo, "remote", "add", "origin", str(repo))
    git(repo, "update-ref", "refs/remotes/origin/main", landed)
    target = ["refs/remotes/origin/main"]
    live = unique_commit_reason(
        repo,
        tree,
        timeout=Timeout.GIT_WORKTREE,
        live_heads_fn=lambda _remote: {"main": landed},
        landed_on=target,
    )
    assert live is None
    stale = unique_commit_reason(
        repo,
        tree,
        timeout=Timeout.GIT_WORKTREE,
        live_heads_fn=lambda _remote: {"main": git(repo, "rev-parse", "main~1")},
        landed_on=target,
    )
    assert stale is not None
    assert _OWN_RECORD in stale


def _dangling_landing(repo: Path, t: str) -> str:
    """A commit carrying T's patch that no ref holds."""
    _land(repo, t)
    landed = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "--detach", "HEAD")
    git(repo, "update-ref", "refs/heads/main", "HEAD~2")
    return landed


def test_a_commit_id_target_nothing_holds_saves_nothing(
    repo: Path, single: tuple[Path, str]
) -> None:
    tree, t = single
    landed = _dangling_landing(repo, t)
    reason = _reason(repo, tree, [landed])
    assert reason is not None
    assert _OWN_RECORD in reason


def test_a_commit_id_target_a_ref_holds_saves_the_commit(
    repo: Path, single: tuple[Path, str]
) -> None:
    tree, t = single
    landed = _dangling_landing(repo, t)
    git(repo, "branch", "holder", landed)
    assert _reason(repo, tree, [landed]) is None


def test_a_commit_id_target_whose_holders_cannot_be_read_saves_nothing(
    repo: Path, single: tuple[Path, str]
) -> None:
    tree, _t = single
    reason = _reason(repo, tree, ["0" * 40])
    assert reason is not None
    assert _OWN_RECORD in reason
