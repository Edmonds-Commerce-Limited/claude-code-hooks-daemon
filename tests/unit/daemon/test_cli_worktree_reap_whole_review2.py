"""The reviewer's second round on reaping a done worktree whole: A1 pins, the lock, the gitdir.

Plan 00665 DESIGN-done-worktree-reap.md A1, A5 and section 7. Red until the reap is built.
- A1: a second pin for the same name is ``/2`` and never overwrites ``/1``; a pin is a real ref,
  so ``git gc --prune=now`` keeps what it pins; pins are never pushed.
- B: a lock that cannot be TAKEN (an flock error other than "held") refuses, never proceeds.
- E: a worktree record whose gitdir names a path on neither side is refused and named; a local
  path that merely contains other-side text is judged as local.
"""

from __future__ import annotations

import errno
import fcntl
import os
from pathlib import Path

import pytest
from tests.support.done_worktree import (
    NAME,
    add_done_worktree,
    git,
    git_environment,
    line_for,
    make_repo,
    run_reap,
    tree_names,
    write,
)

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_inventory import build_inventory


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_environment(monkeypatch, tmp_path / "home")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path)


def _reflog_only_commit(worktree: Path, text: str) -> str:
    branch = git(worktree, "branch", "--show-current").strip()
    git(worktree, "checkout", "--quiet", "--detach")
    write(worktree / "x.txt", text)
    git(worktree, "add", "x.txt")
    git(worktree, "commit", "-m", "Reflog only")
    pinned = git(worktree, "rev-parse", "HEAD").strip()
    git(worktree, "checkout", "--quiet", branch)
    return pinned


def _pins(repo: Path) -> list[tuple[str, str]]:
    listing = git(repo, "for-each-ref", "--format=%(refname) %(objectname)", "refs/reaped/")
    return [(row.split()[0], row.split()[1]) for row in listing.splitlines()]


class TestTheA1Pins:
    def test_a_second_worktree_of_the_same_name_gets_slash_2_and_slash_1_is_kept(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        first = _reflog_only_commit(add_done_worktree(repo), "first\n")
        run_reap(repo)
        assert NAME not in git(repo, "branch", "--list", NAME)
        second = _reflog_only_commit(add_done_worktree(repo, tracked="again.txt"), "second\n")
        capsys.readouterr()

        run_reap(repo)

        assert line_for(capsys.readouterr().out).startswith("REAPED")
        assert _pins(repo) == [
            (f"refs/reaped/{NAME}/1", first),
            (f"refs/reaped/{NAME}/2", second),
        ]

    def test_a_pinned_commit_survives_gc_prune_now(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        pinned = _reflog_only_commit(add_done_worktree(repo), "keep me\n")
        run_reap(repo)
        assert line_for(capsys.readouterr().out).startswith("REAPED")

        git(repo, "reflog", "expire", "--expire=now", "--all")
        git(repo, "gc", "--quiet", "--prune=now")

        assert git(repo, "cat-file", "-t", pinned).strip() == "commit"

    def test_a_pin_is_never_pushed(self, repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
        _reflog_only_commit(add_done_worktree(repo), "local only\n")
        run_reap(repo)
        assert line_for(capsys.readouterr().out).startswith("REAPED")
        assert len(_pins(repo)) == 1

        remote = git(repo, "ls-remote", "origin", "refs/reaped/*")

        assert remote.strip() == ""


class TestTheLockCannotBeTaken:
    def test_an_flock_error_other_than_held_refuses_with_nothing_moved(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        worktree = add_done_worktree(repo)
        before = tree_names(worktree)

        def broken_flock(_fd: int, _operation: int) -> None:
            raise OSError(errno.ENOLCK, "No locks available")

        monkeypatch.setattr(fcntl, "flock", broken_flock)

        run_reap(repo)

        out = capsys.readouterr().out
        assert "could not take the reap lock" in out
        assert worktree.is_dir()
        assert tree_names(worktree) == before


class TestTheGitdirRecord:
    def test_a_gitdir_on_neither_side_is_refused_and_named(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        worktree = add_done_worktree(repo)
        admin = repo / ".git" / "worktrees" / NAME / "gitdir"
        admin.write_text("/nowhere-known/elsewhere/.git\n", encoding="utf-8")
        before = tree_names(worktree)

        run_reap(repo)

        verdict = line_for(capsys.readouterr().out)
        assert not verdict.startswith("REAPED")
        assert "gitdir names an unknown path" in verdict
        assert tree_names(worktree) == before

    def test_a_local_path_that_contains_other_side_text_is_judged_as_local(
        self, repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        where = repo / ".claude" / "worktrees" / "other-side-root-notes"
        add_done_worktree(repo, "other-side-root-notes", path=where)

        run_reap(repo)

        verdict = line_for(capsys.readouterr().out, "other-side-root-notes")
        assert verdict.startswith("REAPED"), verdict
        assert "foreign-side" not in verdict


def _moved(repo: Path) -> list[str]:
    folder = repo / "untracked" / "scratch" / "ttl-24h"
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


class TestTheRealReread:
    """The window between the scratch move and the removal: the REAL re-read must catch a change.

    ``before_reread`` is the only seam, a no-op in production; the re-read itself is not replaced.
    """

    @pytest.fixture
    def worktree(self, repo: Path) -> Path:
        path = add_done_worktree(repo)
        write(path / "untracked" / "scratch" / "n.log", "note\n")
        return path

    def _kept_after_the_move(self, repo: Path, worktree: Path, out: str, reason: str) -> None:
        verdict = line_for(out)
        assert verdict.startswith("KEEP"), out
        assert "changed after its scratch was moved" in verdict
        assert reason in verdict
        assert worktree.is_dir()
        assert len(_moved(repo)) == 1

    def test_a_new_untracked_file_in_the_window_keeps_it(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        def change(path: Path) -> None:
            write(path / "late.md", "written in the window\n")

        run_reap(repo, before_reread=change)

        self._kept_after_the_move(repo, worktree, capsys.readouterr().out, "late.md")
        assert (worktree / "late.md").read_text(encoding="utf-8") == "written in the window\n"

    def test_a_tip_moved_by_one_commit_in_the_window_keeps_it(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        def change(path: Path) -> None:
            write(path / "more.txt", "one more commit\n")
            git(path, "add", "more.txt")
            git(path, "commit", "-m", "One more")

        run_reap(repo, before_reread=change)

        self._kept_after_the_move(repo, worktree, capsys.readouterr().out, "tip moved")
        assert NAME in git(repo, "branch", "--list", NAME)

    def test_a_process_arriving_in_the_window_keeps_it(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        cwds: dict[int, Path] = {1: Path("/x")}

        def change(path: Path) -> None:
            cwds[4242] = path

        run_reap(repo, process_cwds=cwds, before_reread=change)

        self._kept_after_the_move(repo, worktree, capsys.readouterr().out, "in use")


class TestTheLockHome:
    def test_the_lock_is_one_file_in_the_git_common_dir(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        add_done_worktree(repo)

        run_reap(repo)

        capsys.readouterr()
        assert (repo / ".git" / "hooks-daemon-reap.lock").is_file()
        assert not (repo / "untracked" / "scratch-hold").exists()

    def test_a_reap_from_a_linked_worktree_contends_on_the_same_lock_as_main(
        self, repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        worktree = add_done_worktree(repo)
        other = tmp_path / "other-checkout"
        git(repo, "worktree", "add", "-q", "-b", "elsewhere", str(other))
        before = tree_names(worktree)
        descriptor = os.open(repo / ".git" / "hooks-daemon-reap.lock", os.O_RDWR | os.O_CREAT)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            run_reap(other)
        finally:
            os.close(descriptor)

        assert "another reap holds the lock" in capsys.readouterr().out
        assert tree_names(worktree) == before


class TestThePinsAreNotBranches:
    def test_the_branch_inventory_never_counts_a_pin(self, repo: Path) -> None:
        tip = git(repo, "rev-parse", "HEAD").strip()
        git(repo, "update-ref", f"refs/reaped/{NAME}/1", tip)

        inventory = build_inventory(repo, BranchesConfig(), cache_path=None)

        assert not [name for name in inventory.records if "reaped" in name]
