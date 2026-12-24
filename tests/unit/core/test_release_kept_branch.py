"""A kept merged worktree gives up its merged branch: HEAD detaches at the same commit.

A merged worktree the whole reap refuses for good (a nested repository, say) stays, and
its merged branch would stay checked out and counted. When the branch is proven merged
into the remote default, the worktree is not live and its tree is clean, the worktree's HEAD
is detached at the branch tip, the branch is deleted by the normal path, and the kept
worktree is reported with the one command that removes it. Nothing is ever touched.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_cleanup
from claude_code_hooks_daemon.core.branch_cleanup import (
    LeftoverOutcome,
    reap_leftovers,
    release_kept_branch,
    removal_blockers,
)
from claude_code_hooks_daemon.core.branch_delete_decision import DeleteDecision
from claude_code_hooks_daemon.core.whole_worktree_reap import AutomaticWholeReap, OpenFiles
from claude_code_hooks_daemon.daemon.branch_safety import DeletionReport

_ELSEWHERE = {1: Path("/")}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Test Author")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Test Author")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.com")
    monkeypatch.setenv("HOME", str(tmp_path))


class _Setup:
    """A clone, its remote, and a linked worktree on ``topic`` that holds a venv."""

    def __init__(self, tmp_path: Path, *, merge_into: str | None) -> None:
        origin = tmp_path / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
        self.repo = tmp_path / "repo"
        subprocess.run(["git", "clone", "-q", str(origin), str(self.repo)], check=True)
        _git(self.repo, "checkout", "-q", "-b", "main")
        (self.repo / ".gitignore").write_text("untracked/\n.venv/\n.tox/\n", encoding="utf-8")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", "init")
        _git(self.repo, "push", "-q", "-u", "origin", "main")
        self.worktree = tmp_path / "wt"
        _git(self.repo, "worktree", "add", "-q", "-b", "topic", str(self.worktree))
        (self.worktree / "topic.txt").write_text("work\n", encoding="utf-8")
        _git(self.worktree, "add", "topic.txt")
        _git(self.worktree, "commit", "-q", "-m", "work")
        if merge_into is not None:
            _git(self.worktree, "push", "-q", "origin", f"topic:{merge_into}")
            _git(self.repo, "fetch", "-q", "origin")
        (self.worktree / ".venv" / "lib").mkdir(parents=True)
        (self.worktree / ".venv" / "lib" / "x.py").write_text("x\n", encoding="utf-8")
        self.config = BranchesConfig(integration_lines=["release/*"])
        self.tip = _git(self.worktree, "rev-parse", "HEAD")

    def release(
        self, process_cwds: Callable[[], Mapping[int, Path]] = lambda: _ELSEWHERE
    ) -> str | None:
        return release_kept_branch(
            self.repo,
            self.worktree,
            config=self.config,
            default="main",
            process_cwds=process_cwds,
        )

    def branches(self) -> str:
        return _git(self.repo, "branch", "--list", "topic")


class TestAKeptMergedWorktreeIsDetached:
    def test_detached_at_the_same_commit_branch_gone_worktree_and_venv_intact(
        self, tmp_path: Path
    ) -> None:
        s = _Setup(tmp_path, merge_into="main")
        note = s.release()
        assert note is not None and "topic" in note
        assert _git(s.worktree, "rev-parse", "HEAD") == s.tip
        assert (
            subprocess.run(
                ["git", "-C", str(s.worktree), "symbolic-ref", "-q", "HEAD"], capture_output=True
            ).returncode
            == 1
        )
        assert s.branches() == ""
        assert (s.worktree / ".venv" / "lib" / "x.py").read_text(encoding="utf-8") == "x\n"
        assert (s.worktree / "topic.txt").exists()

    def test_merged_into_a_pushed_declared_line_is_detached_too(self, tmp_path: Path) -> None:
        """A merge into a declared integration line finishes the branch (owner ruling Q33)."""
        s = _Setup(tmp_path, merge_into="release/x")
        note = s.release()
        assert note is not None and "topic" in note
        assert _git(s.worktree, "rev-parse", "HEAD") == s.tip
        assert s.branches() == ""
        assert (s.worktree / ".venv" / "lib" / "x.py").read_text(encoding="utf-8") == "x\n"

    def test_the_report_carries_the_one_command_that_removes_it(self, tmp_path: Path) -> None:
        s = _Setup(tmp_path, merge_into="main")
        note = s.release()
        assert note is not None
        assert f"git worktree remove {s.worktree}" in note

    def _leftovers(self, s: _Setup) -> LeftoverOutcome:
        blockers = removal_blockers(s.worktree)
        assert blockers
        return reap_leftovers(
            s.repo,
            s.worktree,
            blockers,
            reaper=AutomaticWholeReap(
                s.repo,
                s.config,
                "main",
                process_cwds=lambda: _ELSEWHERE,
                open_files_fn=OpenFiles,
            ),
            config=s.config,
            default="main",
            process_cwds=lambda: _ELSEWHERE,
        )

    def test_the_cleanup_does_it_when_the_whole_reap_refuses_for_good(self, tmp_path: Path) -> None:
        s = _Setup(tmp_path, merge_into="main")
        _git(s.worktree, "init", "-q", ".venv/nested")
        outcome = self._leftovers(s)
        assert outcome.kept is not None and "nested repository" in outcome.kept
        assert not outcome.waits
        assert s.branches() == ""
        assert _git(s.worktree, "rev-parse", "HEAD") == s.tip

    def test_the_cleanup_leaves_the_branch_of_one_that_only_waits(self, tmp_path: Path) -> None:
        """Without its branch no later run of the merged-branch cleanup would find it."""
        s = _Setup(tmp_path, merge_into="main")
        outcome = self._leftovers(s)
        assert outcome.kept is not None and "quiet period" in outcome.kept
        assert outcome.waits
        assert s.branches() != ""


class TestAFailureAfterTheDetachPutsTheWorktreeBack:
    """Every failure after the detach re-attaches the worktree and says so (GitHub #833)."""

    def _on_topic(self, s: _Setup) -> None:
        assert _git(s.worktree, "symbolic-ref", "-q", "HEAD") == "refs/heads/topic"
        assert s.branches() != ""
        assert _git(s.worktree, "rev-parse", "HEAD") == s.tip

    def test_a_failed_recheck_puts_it_back_and_reports_the_reason(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        s = _Setup(tmp_path, merge_into="main")
        real = branch_cleanup.decide_local_batch
        calls: list[int] = []

        def refuses_the_second_time(*args: Any, **kwargs: Any) -> dict[str, DeleteDecision]:
            calls.append(1)
            decisions = real(*args, **kwargs)
            if len(calls) == 1:
                return decisions
            return {k: replace(v, allowed=False) for k, v in decisions.items()}

        monkeypatch.setattr(branch_cleanup, "decide_local_batch", refuses_the_second_time)
        note = s.release()
        assert note is not None
        assert "changed after it, so nothing was deleted" in note
        assert "was put back on topic" in note
        self._on_topic(s)

    def test_a_refused_delete_puts_it_back_and_reports_the_blockers(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        s = _Setup(tmp_path, merge_into="main")
        monkeypatch.setattr(
            branch_cleanup,
            "delete_decided",
            lambda *_a: DeletionReport(refused=True, blockers=("git said no",)),
        )
        note = s.release()
        assert note is not None
        assert "branch topic kept: git said no" in note
        assert "was put back on topic" in note
        self._on_topic(s)

    def test_a_failed_undo_is_in_the_report(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        s = _Setup(tmp_path, merge_into="main")

        def moves_on(*_a: Any) -> DeletionReport:
            _git(s.worktree, "commit", "-q", "--allow-empty", "-m", "made while detached")
            return DeletionReport(refused=True, blockers=("git said no",))

        monkeypatch.setattr(branch_cleanup, "delete_decided", moves_on)
        note = s.release()
        assert note is not None
        assert "git said no" in note
        assert "moved on after the detach, so it was left as it is" in note
        assert (
            subprocess.run(
                ["git", "-C", str(s.worktree), "symbolic-ref", "-q", "HEAD"], capture_output=True
            ).returncode
            == 1
        )


class TestNothingIsTouchedWhenAProofFails:
    def _untouched(self, s: _Setup) -> None:
        assert _git(s.worktree, "symbolic-ref", "-q", "HEAD") == "refs/heads/topic"
        assert s.branches() != ""
        assert _git(s.worktree, "rev-parse", "HEAD") == s.tip

    def test_a_live_worktree(self, tmp_path: Path) -> None:
        s = _Setup(tmp_path, merge_into="main")
        assert s.release(lambda: {4242: s.worktree / "sub"}) is None
        self._untouched(s)

    def test_a_dirty_worktree(self, tmp_path: Path) -> None:
        s = _Setup(tmp_path, merge_into="main")
        (s.worktree / "topic.txt").write_text("changed\n", encoding="utf-8")
        assert s.release() is None
        self._untouched(s)

    def test_an_untracked_file_even_when_the_repository_hides_untracked(
        self, tmp_path: Path
    ) -> None:
        s = _Setup(tmp_path, merge_into="main")
        _git(s.worktree, "config", "status.showUntrackedFiles", "no")
        (s.worktree / "new.txt").write_text("never added\n", encoding="utf-8")
        assert s.release() is None
        self._untouched(s)

    def test_a_staged_file(self, tmp_path: Path) -> None:
        s = _Setup(tmp_path, merge_into="main")
        (s.worktree / "new.txt").write_text("staged\n", encoding="utf-8")
        _git(s.worktree, "add", "new.txt")
        assert s.release() is None
        self._untouched(s)

    def test_merged_only_into_an_undeclared_line(self, tmp_path: Path) -> None:
        s = _Setup(tmp_path, merge_into="release/x")
        s.config = BranchesConfig()
        assert s.release() is None
        self._untouched(s)

    def test_not_merged_at_all(self, tmp_path: Path) -> None:
        s = _Setup(tmp_path, merge_into=None)
        assert s.release() is None
        self._untouched(s)

    def test_the_tip_moved_between_the_proof_and_the_detach(self, tmp_path: Path) -> None:
        s = _Setup(tmp_path, merge_into="main")

        def moves_the_tip() -> Mapping[int, Path]:
            _git(s.worktree, "commit", "-q", "--allow-empty", "-m", "late work")
            return _ELSEWHERE

        assert s.release(moves_the_tip) is None
        assert _git(s.worktree, "symbolic-ref", "-q", "HEAD") == "refs/heads/topic"
        assert s.branches() != ""

    def test_the_main_checkout_is_never_detached(self, tmp_path: Path) -> None:
        s = _Setup(tmp_path, merge_into="main")
        _git(s.repo, "checkout", "-q", "-b", "other")
        assert (
            release_kept_branch(
                s.repo, s.repo, config=s.config, default="main", process_cwds=lambda: _ELSEWHERE
            )
            is None
        )
        assert _git(s.repo, "symbolic-ref", "-q", "HEAD") == "refs/heads/other"
