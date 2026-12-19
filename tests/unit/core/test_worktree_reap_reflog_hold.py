"""#677: worktree-reap keeps a detached worktree whose commits only its HEAD reflog holds.

``git worktree remove`` deletes the worktree's record, and its HEAD reflog with it.
A detached worktree whose HEAD has moved back onto the base passes the reap's
``<base>..HEAD`` and ``git cherry`` checks while a commit it made is held by
nothing but that reflog, so the reap lost the commit. The reap now asks the
scratch sweep's own reflog question (``unheld_reflog_commit``) of every
detached worktree and keeps one whose reflog holds a commit no shared ref holds.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_worktree_release import unheld_reflog_commit
from claude_code_hooks_daemon.core.worktree_reaping import (
    MINIMUM_AGE_SECONDS,
    WorktreeState,
    collect_worktree_states,
    reap_refusal_reason,
)
from claude_code_hooks_daemon.core.worktree_verdict import KeepReason
from claude_code_hooks_daemon.utils.git_repo import run_git

_OLD_ENOUGH = float(MINIMUM_AGE_SECONDS + 1)
_IDENTITY = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")


def _git(cwd: Path, *argv: str) -> str:
    done = subprocess.run(
        ["git", *_IDENTITY, *argv], cwd=cwd, check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "f").write_text("a\n", encoding="utf-8")
    _git(root, "add", "f")
    _git(root, "commit", "-qm", "base")
    return root


def _detached_worktree_with_work(repo: Path) -> tuple[Path, str]:
    """A detached worktree that made one commit no ref holds; returns it and the commit."""
    worktree = repo / "untracked" / "worktrees" / "wt"
    _git(repo, "worktree", "add", "-q", "--detach", str(worktree), "main")
    (worktree / "f").write_text("work\n", encoding="utf-8")
    _git(worktree, "commit", "-qam", "unique work")
    return worktree, _git(worktree, "rev-parse", "HEAD")


def _state_of(repo: Path, name: str) -> WorktreeState:
    states = collect_worktree_states(
        repo, "main", process_cwds_fn=dict, age_fn=lambda _path: _OLD_ENOUGH
    )
    (state,) = [state for state in states if state.path.name == name]
    return state


class TestTheReapKeepsReflogOnlyCommits:
    def test_a_commit_only_the_reflog_holds_keeps_the_worktree(self, repo: Path) -> None:
        worktree, lost = _detached_worktree_with_work(repo)
        _git(worktree, "checkout", "-q", "--detach", "main")
        assert _git(repo, "for-each-ref", "--contains", lost) == ""

        refusal = reap_refusal_reason(_state_of(repo, "wt"))

        assert refusal is not None
        assert lost[:12] in refusal
        assert "HEAD reflog" in refusal

    def test_the_refusal_is_an_unmerged_keep(self, repo: Path) -> None:
        from claude_code_hooks_daemon.core.worktree_reaping import reap_problems

        worktree, _lost = _detached_worktree_with_work(repo)
        _git(worktree, "checkout", "-q", "--detach", "main")

        reasons = {problem.reason for problem in reap_problems(_state_of(repo, "wt"))}

        assert reasons == {KeepReason.UNMERGED}

    def test_once_a_ref_holds_the_commit_the_worktree_is_reapable(self, repo: Path) -> None:
        worktree, lost = _detached_worktree_with_work(repo)
        _git(worktree, "checkout", "-q", "--detach", "main")
        _git(repo, "branch", "keep", lost)

        assert reap_refusal_reason(_state_of(repo, "wt")) is None

    def test_a_detached_worktree_that_made_nothing_stays_reapable(self, repo: Path) -> None:
        _git(repo, "worktree", "add", "-q", "--detach", str(repo / "untracked/worktrees/wt"))

        assert reap_refusal_reason(_state_of(repo, "wt")) is None

    def test_an_unreadable_reflog_keeps_the_worktree(self) -> None:
        state = WorktreeState(
            name="wt",
            path=Path("/nonexistent/wt"),
            branch=None,
            uncommitted_paths=(),
            commits_ahead_of_base=0,
            unlanded_patches=0,
            live_process_pids=(),
            age_seconds=_OLD_ENOUGH,
            reflog_unheld=None,
        )

        refusal = reap_refusal_reason(state)

        assert refusal is not None
        assert "HEAD reflog could not be read" in refusal


class TestTheSharedReflogQuestion:
    def test_names_the_commit_only_the_reflog_holds(self, repo: Path) -> None:
        worktree, lost = _detached_worktree_with_work(repo)
        _git(worktree, "checkout", "-q", "--detach", "main")

        assert unheld_reflog_commit(lambda *argv: run_git(worktree, *argv)) == lost

    def test_answers_empty_when_every_reflog_commit_is_held(self, repo: Path) -> None:
        worktree, lost = _detached_worktree_with_work(repo)
        _git(repo, "branch", "keep", lost)

        assert unheld_reflog_commit(lambda *argv: run_git(worktree, *argv)) == ""
