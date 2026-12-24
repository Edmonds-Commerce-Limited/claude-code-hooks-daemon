"""``worktree-reap``: ownership is read just before each removal, never once for the run.

Removing one worktree takes time, more so on a slow host with many of them. An agent that
claims a clean merged worktree (a work-queue record, a git lock, a process inside it) while an
earlier one is being removed must keep it, and so must one that has only just been given a
worktree and committed nothing yet. Every test uses a real repository and real removals.
"""

from __future__ import annotations

import argparse
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.support.done_worktree import (
    LATER,
    NAME,
    add_done_worktree,
    git,
    git_environment,
    line_for,
    make_repo,
    run_reap,
    worktree_of,
    write,
)

from claude_code_hooks_daemon.core import agent_ownership
from claude_code_hooks_daemon.core.agent_ownership import RunningHolds
from claude_code_hooks_daemon.daemon.cli import cmd_worktree_reap
from claude_code_hooks_daemon.utils.git_repo import run_git

pytestmark = pytest.mark.usefixtures("default_branch_is_main")

FIRST = "agent-a-first"
SECOND = "agent-b-second"
#: Past the quiet period (60 minutes), inside ``branches.unstarted_grace_hours`` (24).
TWO_HOURS = 2 * 3600.0


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_environment(monkeypatch, tmp_path)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path)


def _plain_reap(
    repo: Path,
    *,
    process_cwds: Callable[[], dict[int, Path]] | None = None,
    run_fn: Callable[..., subprocess.CompletedProcess[str]] = run_git,
    reap_branches: bool = False,
) -> int:
    elsewhere = {1: Path("/x")}
    return cmd_worktree_reap(
        argparse.Namespace(
            project_root=str(repo),
            base_branch="main",
            reap=True,
            only=None,
            reap_branches=reap_branches,
        ),
        run_fn=run_fn,
        age_fn=lambda _p: 999_999.0,
        process_cwds_fn=process_cwds if process_cwds is not None else (lambda: elsewhere),
    )


def _claim_when(monkeypatch: pytest.MonkeyPatch, branch: str, when: Callable[[], bool]) -> None:
    """A ``running`` work-queue hold on ``branch`` that exists only once ``when`` is true."""

    def read(_untracked: Path, _root: Path | None = None) -> RunningHolds:
        held = frozenset({branch}) if when() else frozenset()
        return RunningHolds(branches=held, worktrees=frozenset())

    monkeypatch.setattr(agent_ownership, "read_running_holds", read)


class TestThePlainReap:
    def test_a_worktree_claimed_while_an_earlier_one_is_removed_is_kept(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        first = add_done_worktree(repo, FIRST, tracked="a.txt")
        second = add_done_worktree(repo, SECOND, tracked="b.txt")
        _claim_when(monkeypatch, SECOND, lambda: not first.exists())

        rc = _plain_reap(repo)

        out = capsys.readouterr().out
        assert not first.exists(), out
        assert second.is_dir(), out
        assert line_for(out, SECOND).startswith("KEEP"), out
        assert "running" in line_for(out, SECOND)
        assert rc == 1

    def test_a_worktree_claimed_after_the_run_first_read_the_queue_is_kept(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The first removal counts too: judging the others came before it."""
        path = add_done_worktree(repo)
        reads: list[int] = []

        def claimed_on_the_second_read() -> bool:
            reads.append(1)
            return len(reads) > 1

        _claim_when(monkeypatch, NAME, claimed_on_the_second_read)

        _plain_reap(repo)

        out = capsys.readouterr().out
        assert path.is_dir(), out
        assert line_for(out).startswith("KEEP"), out

    def test_a_worktree_locked_while_an_earlier_one_is_removed_is_kept_as_locked(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        first = add_done_worktree(repo, FIRST, tracked="a.txt")
        second = add_done_worktree(repo, SECOND, tracked="b.txt")

        def locks_the_second(
            cwd: Path, *args: str, **kwargs: Any
        ) -> subprocess.CompletedProcess[str]:
            if {"worktree", "remove", str(first)} <= set(args):
                git(repo, "worktree", "lock", str(second))
            return run_git(cwd, *args, **kwargs)

        _plain_reap(repo, run_fn=locks_the_second)

        out = capsys.readouterr().out
        assert not first.exists(), out
        assert second.is_dir(), out
        assert line_for(out, SECOND).startswith("KEEP"), out
        assert "locked" in line_for(out, SECOND)

    def test_a_worktree_a_process_enters_while_an_earlier_one_is_removed_is_kept(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        first = add_done_worktree(repo, FIRST, tracked="a.txt")
        second = add_done_worktree(repo, SECOND, tracked="b.txt")

        _plain_reap(
            repo,
            process_cwds=lambda: {7: Path("/x") if first.exists() else second},
        )

        out = capsys.readouterr().out
        assert not first.exists(), out
        assert second.is_dir(), out
        assert line_for(out, SECOND).startswith("KEEP"), out

    def test_an_orphan_branch_claimed_while_a_worktree_is_removed_is_not_pruned(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        first = add_done_worktree(repo, FIRST, tracked="a.txt")
        git(repo, "branch", SECOND, "main")
        _claim_when(monkeypatch, SECOND, lambda: not first.exists())

        _plain_reap(repo, reap_branches=True)

        out = capsys.readouterr().out
        assert not first.exists(), out
        assert SECOND in git(repo, "branch", "--list", SECOND), out
        assert "running work-queue agent" in line_for(out, SECOND)

    def test_an_orphan_branch_claimed_while_an_earlier_orphan_is_pruned_is_kept(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        git(repo, "branch", FIRST, "main")
        git(repo, "branch", SECOND, "main")
        _claim_when(monkeypatch, SECOND, lambda: not git(repo, "branch", "--list", FIRST).strip())

        _plain_reap(repo, reap_branches=True)

        out = capsys.readouterr().out
        assert not git(repo, "branch", "--list", FIRST).strip(), out
        assert SECOND in git(repo, "branch", "--list", SECOND), out


class TestTheWholeReap:
    def test_a_worktree_claimed_after_it_was_judged_is_kept(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = add_done_worktree(repo)
        claimed: list[Path] = []
        _claim_when(monkeypatch, NAME, lambda: bool(claimed))

        run_reap(repo, before_reread=claimed.append)

        out = capsys.readouterr().out
        assert path.is_dir(), out
        assert line_for(out).startswith("KEEP"), out
        assert "a running work-queue agent owns it" in line_for(out)

    def test_a_worktree_locked_after_it_was_judged_is_kept_as_locked(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = add_done_worktree(repo)

        def lock_it(judged: Path) -> None:
            git(repo, "worktree", "lock", str(judged))

        run_reap(repo, before_reread=lock_it)

        out = capsys.readouterr().out
        assert path.is_dir(), out
        assert "locked (`git worktree unlock` first)" in line_for(out), out

    def test_a_worktree_locked_while_an_earlier_one_is_removed_keeps_its_scratch_in_place(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        add_done_worktree(repo, FIRST, tracked="a.txt")
        second = add_done_worktree(repo, SECOND, tracked="b.txt")
        note = write(second / "untracked" / "scratch" / "n.log", "note\n")

        def lock_the_second(path: Path) -> None:
            if path.name == FIRST:
                git(repo, "worktree", "lock", str(second))

        run_reap(repo, before_reread=lock_the_second)

        out = capsys.readouterr().out
        assert note.is_file(), out
        assert "locked (`git worktree unlock` first)" in line_for(out, SECOND), out

    @pytest.mark.parametrize("detached", [False, True], ids=["branch", "detached"])
    def test_a_fresh_worktree_with_no_commit_of_its_own_is_kept_until_the_grace_passes(
        self, repo: Path, detached: bool, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """An agent that has only read files or run tests so far writes nothing for an hour."""
        path = worktree_of(repo)
        how = ["--detach", str(path), "main"] if detached else ["-b", NAME, str(path), "main"]
        git(repo, "worktree", "add", *how)
        write(path / "__pycache__" / "x.pyc", "x\n")

        rc = run_reap(repo, now=lambda: time.time() + TWO_HOURS)

        out = capsys.readouterr().out
        assert path.is_dir(), out
        assert line_for(out).startswith("KEEP"), out
        assert "branches.unstarted_grace_hours" in line_for(out)
        assert rc == 1

        run_reap(repo, now=lambda: time.time() + LATER)

        out = capsys.readouterr().out
        assert line_for(out).startswith("REAPED"), out
        assert not path.exists()

    def test_a_merged_worktree_that_did_commit_is_reaped_inside_the_grace(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = add_done_worktree(repo)

        run_reap(repo, now=lambda: time.time() + TWO_HOURS)

        out = capsys.readouterr().out
        assert line_for(out).startswith("REAPED"), out
        assert not path.exists()
