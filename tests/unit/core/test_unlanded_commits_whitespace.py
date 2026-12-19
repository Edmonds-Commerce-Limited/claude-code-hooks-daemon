"""A patch that differs from the landed one only in whitespace is NOT landed.

``git log --cherry-pick`` compares patch ids that ignore whitespace, and in Python
indentation changes behaviour: ``ret2`` at top level and ``    ret2`` inside an ``if`` are
different programs. A commit is saved only when a target commit carries a
whitespace-exact copy of its patch; a git failure or too many candidates is not saved.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.scratch_worktree_release import (
    PATCH_COMPARISONS,
    unlanded_commits,
)
from claude_code_hooks_daemon.core.worktree_side import unique_commit_reason
from claude_code_hooks_daemon.utils.git_repo import GitResult, run_git
from tests.support.git_fixtures import git_setup_timeout

_MAIN = "refs/heads/main"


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


def _commit_file(repo: Path, content: str, message: str) -> str:
    (repo / "f.py").write_text(content)
    git(repo, "commit", "-q", "-am", message)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    git(repo, "config", "commit.gpgsign", "false")
    (repo / "f.py").write_text("if x:\n    pass\nret1\n")
    git(repo, "add", "f.py")
    git(repo, "commit", "-q", "-m", "base")
    return repo


def _run(repo: Path) -> Callable[..., GitResult]:
    def run(*argv: str) -> GitResult:
        return run_git(repo, *argv, timeout=Timeout.GIT_WORKTREE)

    return run


def _indented_on_main(repo: Path) -> str:
    """``ret2`` at top level on ``side``; the same line indented inside the ``if`` on main."""
    git(repo, "checkout", "-q", "-b", "side")
    side = _commit_file(repo, "if x:\n    pass\nret2\n", "side")
    git(repo, "checkout", "-q", "main")
    _commit_file(repo, "if x:\n    pass\n    ret2\n", "main indented")
    return side


def test_an_indentation_only_difference_is_not_landed(repo: Path) -> None:
    side = _indented_on_main(repo)
    assert unlanded_commits(_run(repo), side, [side], [_MAIN]) == [side]


def test_a_whitespace_exact_cherry_pick_is_landed(repo: Path) -> None:
    git(repo, "checkout", "-q", "-b", "side")
    side = _commit_file(repo, "if x:\n    pass\nret2\n", "side")
    git(repo, "checkout", "-q", "main")
    git(repo, "commit", "-q", "--allow-empty", "-m", "main moves")
    git(repo, "cherry-pick", side)
    assert unlanded_commits(_run(repo), side, [side], [_MAIN]) == []


def test_a_commit_a_target_reaches_is_landed(repo: Path) -> None:
    head = git(repo, "rev-parse", "HEAD")
    assert unlanded_commits(_run(repo), head, [head], [_MAIN]) == []


def test_two_side_commits_with_one_patch_do_not_vouch_for_each_other(repo: Path) -> None:
    """The whitespace-exact twin must be on the TARGET side, not elsewhere on the tip's line."""
    git(repo, "checkout", "-q", "-b", "side")
    first = _commit_file(repo, "if x:\n    pass\nret2\n", "first")
    _commit_file(repo, "if x:\n    pass\nret1\n", "revert")
    second = _commit_file(repo, "if x:\n    pass\nret2\n", "second")
    git(repo, "checkout", "-q", "main")
    _commit_file(repo, "if x:\n    pass\n    ret2\n", "main indented")
    assert unlanded_commits(_run(repo), second, [first, second], [_MAIN]) == [first, second]


@pytest.mark.parametrize("failing", ["log", "show"])
def test_a_failed_exactness_read_is_not_landed(repo: Path, failing: str) -> None:
    git(repo, "checkout", "-q", "-b", "side")
    side = _commit_file(repo, "if x:\n    pass\nret2\n", "side")
    git(repo, "checkout", "-q", "main")
    git(repo, "commit", "-q", "--allow-empty", "-m", "main moves")
    git(repo, "cherry-pick", side)
    real = _run(repo)

    def run(*argv: str) -> GitResult:
        if argv[0] == failing and ("--cherry-mark" in argv or failing == "show"):
            return GitResult(128, "", "boom")
        return real(*argv)

    assert unlanded_commits(run, side, [side], [_MAIN]) == [side]


def test_more_equivalents_than_the_comparison_cap_is_not_landed(repo: Path) -> None:
    git(repo, "checkout", "-q", "-b", "side")
    side = _commit_file(repo, "if x:\n    pass\nret2\n", "side")
    git(repo, "checkout", "-q", "main")
    git(repo, "commit", "-q", "--allow-empty", "-m", "main moves")
    git(repo, "cherry-pick", side)
    real = _run(repo)
    many = "".join(f"= {index:040x}\n" for index in range(1, PATCH_COMPARISONS + 2))

    def run(*argv: str) -> GitResult:
        if argv[0] == "log" and "--cherry-mark" in argv:
            return GitResult(0, many, "")
        return real(*argv)

    assert unlanded_commits(run, side, [side], [_MAIN]) == [side]


def test_a_detached_worktree_holding_an_indentation_variant_is_kept(repo: Path) -> None:
    side = _indented_on_main(repo)
    tree = repo / "untracked" / "worktrees" / "det"
    git(repo, "worktree", "add", "-q", "--detach", str(tree), side)
    git(repo, "branch", "-q", "-D", "side")
    reason = unique_commit_reason(
        repo,
        tree,
        timeout=Timeout.GIT_WORKTREE,
        live_heads_fn=lambda _remote: {},
        landed_on=[_MAIN],
    )
    assert reason is not None
    assert side in reason
