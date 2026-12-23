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
        git(repo, "branch", "-D", NAME)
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
