"""A voted delete waits for a slow ``git status`` and never calls a timeout a dirty tree (GitHub #1116).

The check of the worktree that holds the branch had five seconds and read a timeout as "dirty or
unreadable". On a loaded host the status of a clean worktree took eight. The switches of the
detach and of its undo had the same limit, and one that is cut leaves a worktree half way.
"""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import branch_delete_decision, scratch_archive_facts
from claude_code_hooks_daemon.core.branch_delete_decision import (
    HolderJudgement,
    detach_worktree_at,
    judge_worktree_holder,
    reattach_worktree,
)
from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT, run_git


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@test.invalid", *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=Timeout.QA_TEST_TIMEOUT,
    ).stdout.strip()


@pytest.fixture
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A clean checkout on ``main`` that no process works in."""
    root = tmp_path / "tree"
    root.mkdir()
    _git(root, "init", "--quiet", "--initial-branch=main")
    _git(root, "commit", "--quiet", "--allow-empty", "-m", "one")
    monkeypatch.setattr(
        scratch_archive_facts,
        "entry_holders",
        lambda *_a, **_k: scratch_archive_facts.EntryHolders(),
    )
    return root


class _Slow:
    """``run_git`` where ``verb`` needs ``seconds``: a shorter limit times out."""

    def __init__(self, verb: str, seconds: float) -> None:
        self._verb = verb
        self._seconds = seconds

    def __call__(self, cwd: Path, *args: str, **options: Any) -> subprocess.CompletedProcess[str]:
        limit = options.get("timeout", Timeout.GIT_CONTEXT)
        if args[0] == self._verb and limit < self._seconds:
            return subprocess.CompletedProcess(args, GIT_TIMED_OUT, "", "timed out")
        return run_git(cwd, *args, **options)


def _slow(monkeypatch: pytest.MonkeyPatch, verb: str, seconds: float) -> None:
    monkeypatch.setattr(branch_delete_decision, "run_git", _Slow(verb, seconds))


def test_a_clean_tree_with_a_slow_status_is_judged_clean(
    tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _slow(monkeypatch, "status", Timeout.GIT_CONTEXT + 3)
    assert judge_worktree_holder(tree, tree).refusal is None


def test_a_changed_tree_with_a_slow_status_is_refused_as_dirty(
    tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tree / "new.txt").write_text("x")
    _slow(monkeypatch, "status", Timeout.GIT_CONTEXT + 3)
    assert "is dirty" in str(judge_worktree_holder(tree, tree).refusal)


def test_a_status_that_never_answers_is_refused_as_timed_out(
    tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _slow(monkeypatch, "status", 10_000)
    refusal = str(judge_worktree_holder(tree, tree).refusal)
    assert "timed out" in refusal
    assert f"{Timeout.GIT_WORKTREE_STATUS_RETRY} seconds" in refusal
    assert "dirty" not in refusal


def test_a_status_that_fails_gives_the_reason_of_git(tmp_path: Path) -> None:
    judgement = judge_worktree_holder(tmp_path, tmp_path)
    assert isinstance(judgement, HolderJudgement)
    assert "not a git repository" in str(judgement.refusal)
    assert "dirty" not in str(judgement.refusal)


def test_a_slow_switch_is_not_cut_in_the_detach_or_the_undo(
    tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tip = _git(tree, "rev-parse", "HEAD")
    _slow(monkeypatch, "switch", Timeout.GIT_CONTEXT + 3)
    assert detach_worktree_at(tree, "main", tip) is None
    assert _git(tree, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"
    assert reattach_worktree(tree, "main", tip) is None
    assert _git(tree, "rev-parse", "--abbrev-ref", "HEAD") == "main"
