"""What a cut-off worktree removal left, as git's own record and the files say (GitHub #1149)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import half_removed_worktree
from claude_code_hooks_daemon.core.half_removed_worktree import (
    begin_removal,
    clear_removal_mark,
    cut_off_worktrees,
    find_half_removed,
    other_side_reason,
)
from claude_code_hooks_daemon.core.worktree_side import read_origin_marker, write_origin_marker
from claude_code_hooks_daemon.utils.git_repo import GitResult, run_git
from tests.support.done_worktree import (
    NAME,
    add_done_worktree,
    git,
    git_environment,
    make_repo,
    write,
)


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_environment(monkeypatch, tmp_path)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path)


@pytest.fixture
def tree(repo: Path) -> Path:
    return add_done_worktree(repo)


@pytest.fixture
def admin(repo: Path, tree: Path) -> Path:
    return repo / ".git" / "worktrees" / NAME


class TestWhichIsHalfRemoved:
    def test_a_whole_worktree_is_not(self, tree: Path, admin: Path) -> None:
        assert find_half_removed(tree, admin, run_git) is None

    def test_one_without_its_git_file_is(self, tree: Path, admin: Path) -> None:
        (tree / ".git").unlink()
        assert find_half_removed(tree, admin, run_git) is not None

    def test_a_missing_tracked_file_alone_is_a_persons_change(
        self, tree: Path, admin: Path
    ) -> None:
        (tree / "work.txt").unlink()
        assert find_half_removed(tree, admin, run_git) is None

    def test_a_missing_tracked_file_after_a_begun_removal_is(
        self, repo: Path, tree: Path, admin: Path
    ) -> None:
        begin_removal(admin, repo, ())
        assert find_half_removed(tree, admin, run_git) is None
        (tree / "work.txt").unlink()
        assert find_half_removed(tree, admin, run_git) is not None

    def test_the_note_of_a_begun_removal_ends_with_a_new_commit(
        self, repo: Path, tree: Path, admin: Path
    ) -> None:
        begin_removal(admin, repo, ())
        write(tree / "more.txt")
        git(tree, "add", "more.txt")
        git(tree, "commit", "-m", "Work went on")
        (tree / "work.txt").unlink()
        assert find_half_removed(tree, admin, run_git) is None

    def test_a_note_with_no_commit_in_it_counts_for_nothing(
        self, tree: Path, admin: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        write(admin / "hooks-daemon-removing", "")
        (tree / "work.txt").unlink()
        # A HEAD git cannot read is empty text too; the two must not agree.
        monkeypatch.setattr(half_removed_worktree, "_head_text", lambda _admin: "")
        assert find_half_removed(tree, admin, run_git) is None

    def test_a_cleared_note_counts_for_nothing(self, repo: Path, tree: Path, admin: Path) -> None:
        begin_removal(admin, repo, ())
        clear_removal_mark(admin)
        (tree / "work.txt").unlink()
        assert find_half_removed(tree, admin, run_git) is None


class TestTheNote:
    def test_a_noted_ignored_file_that_is_gone_is_a_cut_too(
        self, repo: Path, tree: Path, admin: Path
    ) -> None:
        cache = write(tree / ".ansible" / "x")
        begin_removal(admin, repo, (".ansible/x",))
        assert find_half_removed(tree, admin, run_git) is None
        cache.unlink()
        assert find_half_removed(tree, admin, run_git) is not None

    def test_it_also_records_whose_worktree_it_is(self, repo: Path, admin: Path) -> None:
        begin_removal(admin, repo, ())
        assert read_origin_marker(repo / ".git", NAME) == repo

    def test_an_existing_record_of_that_is_left(self, repo: Path, admin: Path) -> None:
        write_origin_marker(repo / ".git", NAME, Path("/other-side-root/repo"))
        begin_removal(admin, repo, ())
        assert read_origin_marker(repo / ".git", NAME) == Path("/other-side-root/repo")

    def test_a_folder_that_cannot_be_written_does_not_stop_the_removal(
        self, repo: Path, tmp_path: Path
    ) -> None:
        begin_removal(tmp_path / "no-such-entry", repo, ())
        clear_removal_mark(tmp_path / "no-such-entry")


class TestWhoseItIs:
    def test_inside_this_checkout_it_is_ours(self, repo: Path, tree: Path) -> None:
        (tree / ".git").unlink()
        assert other_side_reason(tree, NAME, repo, repo / ".git") is None

    def test_a_bare_repository_proves_nothing(self, repo: Path, tree: Path) -> None:
        (tree / ".git").unlink()
        reason = other_side_reason(tree, NAME, None, repo / ".git")
        assert reason is not None
        assert "side" in reason


class TestTheFilesLeft:
    @pytest.mark.parametrize("failing", ["status", "ls-files", "checkout-index", "check-ignore"])
    def test_git_that_cannot_answer_keeps_it(self, tree: Path, admin: Path, failing: str) -> None:
        (tree / ".git").unlink()
        write(tree / ".ansible" / "x")
        half = find_half_removed(tree, admin, run_git)
        assert half is not None

        def run_fn(cwd: Path, *args: str, **kwargs: Any) -> GitResult:
            if failing in args:
                return GitResult(["git", *args], 128, "", "fatal: injected")
            return run_git(cwd, *args, **kwargs)

        reason, _ignored = half.files_left(run_fn)
        assert reason is not None
        assert "could not be read" in reason

    def test_a_name_with_a_newline_is_read_whole(self, tree: Path, admin: Path) -> None:
        (tree / ".git").unlink()
        write(tree / ".ansible" / "two\nlines")
        half = find_half_removed(tree, admin, run_git)
        assert half is not None
        assert half.files_left(run_git) == (None, (".ansible/two\nlines",))

    def test_nested_ignore_rules_count_after_their_file_is_gone(
        self, repo: Path, tree: Path, admin: Path
    ) -> None:
        write(tree / "part" / ".gitignore", "*.made\n")
        git(tree, "add", "part/.gitignore")
        git(tree, "commit", "-m", "Rules of a part")
        write(tree / "part" / "x.made")
        for gone in (".git", ".gitignore", "part/.gitignore"):
            (tree / gone).unlink()
        half = find_half_removed(tree, admin, run_git)
        assert half is not None
        assert half.files_left(run_git) == (None, ("part/x.made",))


class TestTheCutOffOnesOfARepository:
    def test_only_those_are_listed(self, repo: Path, tree: Path) -> None:
        assert cut_off_worktrees(repo) == ()
        second = add_done_worktree(repo, "agent-two", tracked="two.txt")
        (tree / ".git").unlink()
        begin_removal(repo / ".git" / "worktrees" / "agent-two", repo, ())
        assert {record.path for record in cut_off_worktrees(repo)} == {tree}
        (second / "two.txt").unlink()
        assert {record.path for record in cut_off_worktrees(repo)} == {tree, second}

    def test_a_folder_that_is_gone_is_not_one(self, repo: Path, tree: Path) -> None:
        tree.rename(repo.parent / "away")
        assert cut_off_worktrees(repo) == ()
