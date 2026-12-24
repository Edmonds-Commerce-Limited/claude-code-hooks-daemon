"""``worktree-reap --reap --whole`` and a removal that was cut off part-way (GitHub #1149, #1144).

``git worktree remove`` deletes a tree file by file. Stopped by a time limit, it leaves a folder
git no longer accepts as a worktree: part of its files, often no ``.git``, sometimes no
``.gitignore``. The limit is the long one, the line says what happened, a later run finishes such
a leftover, and one leftover never stops the run. What a person could still need keeps it, as in
a whole worktree. Real repositories; only the cut itself is injected, at the git seam.
"""

from __future__ import annotations

import os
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
    tree_names,
    write,
)

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import whole_worktree_reap
from claude_code_hooks_daemon.core.branch_hygiene_runner import sweep_handed_over
from claude_code_hooks_daemon.core.worktree_reaping import RunGit
from claude_code_hooks_daemon.core.worktree_side import write_origin_marker
from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT, run_git

pytestmark = pytest.mark.usefixtures("default_branch_is_main")

_SECOND = "agent-bbbbbbbb"
_CACHE = ".ansible/collection.bin"


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_environment(monkeypatch, tmp_path)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path)


@pytest.fixture
def worktree(repo: Path) -> Path:
    path = add_done_worktree(repo)
    write(path / _CACHE)
    return path


def _admin(repo: Path, name: str = NAME) -> Path:
    return repo / ".git" / "worktrees" / name


def _listed(repo: Path) -> str:
    return git(repo, "worktree", "list", "--porcelain")


def _cut(worktree: Path, *gone: str) -> None:
    """What a cut-off ``git worktree remove`` leaves: ``gone`` deleted, the rest in place."""
    for name in gone:
        (worktree / name).unlink()


def _cutting(worktree: Path, *gone: str, code: int = GIT_TIMED_OUT) -> RunGit:
    """A git whose removal of ``worktree`` deletes ``gone`` and is then stopped."""

    def run_fn(cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if args[:2] == ("worktree", "remove") and Path(args[-1]) == worktree:
            _cut(worktree, *gone)
            return subprocess.CompletedProcess(list(args), code, "", "stopped")
        return run_git(cwd, *args, **kwargs)

    return run_fn


class TestTheLimit:
    @pytest.mark.parametrize("directory_gone", [False, True])
    def test_the_removal_gets_the_long_limit(
        self, repo: Path, worktree: Path, directory_gone: bool
    ) -> None:
        if directory_gone:
            write_origin_marker(repo / ".git", NAME, repo)
            subprocess.run(["rm", "-r", str(worktree)], check=True)
        limits: list[float] = []

        def run_fn(cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
            if args[:2] == ("worktree", "remove"):
                limits.append(kwargs["timeout"])
            return run_git(cwd, *args, **kwargs)

        assert run_reap(repo, run_fn=run_fn) == 0
        assert len(limits) == 1
        assert Timeout.GIT_WORKTREE_REMOVE <= limits[0] <= Timeout.GIT_WORKTREE_REMOVE_MAX


#: What the cut had deleted -> the files, by the order git happened to take.
_CUTS = {
    "no-git-file": (".git",),
    "no-git-file-and-no-ignore-rules": (".git", ".gitignore"),
    "no-git-file-and-no-tracked-file": (".git", ".gitignore", "work.txt"),
    "git-file-still-there": ("work.txt",),
    "git-file-there-and-no-ignore-rules": (".gitignore",),
}


class TestALimitHitMidRemoval:
    @pytest.mark.parametrize("cut", _CUTS)
    def test_the_line_says_half_deleted_and_why_and_the_next_run_finishes_it(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str], cut: str
    ) -> None:
        write(worktree / "untracked" / "scratch" / "n.log")

        code = run_reap(repo, run_fn=_cutting(worktree, *_CUTS[cut]))

        line = line_for(capsys.readouterr().out)
        assert code == 1
        assert line.startswith("KEEP"), line
        assert "half deleted" in line
        assert "time limit" in line
        assert "next run" in line
        assert (worktree / _CACHE).is_file()

        assert run_reap(repo) == 0

        out = capsys.readouterr().out
        assert line_for(out).startswith("REAPED"), out
        assert not worktree.exists()
        assert str(worktree) not in _listed(repo)
        moved = list((repo / "untracked" / "scratch" / "ttl-24h").iterdir())
        assert len(moved) == 1

    def test_another_failure_mid_removal_names_gits_own_reason(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        run_reap(repo, run_fn=_cutting(worktree, ".git", code=128))

        line = line_for(capsys.readouterr().out)
        assert "half deleted" in line
        assert "stopped" in line
        assert "time limit" not in line

    def test_a_removal_that_deleted_nothing_leaves_no_trace_of_a_cut(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        run_reap(repo, run_fn=_cutting(worktree, code=1))
        assert "half deleted" not in capsys.readouterr().out

        # A tracked file deleted by a person afterwards is a change like any other.
        _cut(worktree, "work.txt")
        run_reap(repo)

        line = line_for(capsys.readouterr().out)
        assert line.startswith("KEEP"), line
        assert "uncommitted change: work.txt" in line


class TestAnIgnoredFolderWithItsOwnRules:
    """``.venv``, ``.pytest_cache`` and the like carry a ``.gitignore`` with ``*`` in it.

    The file is not in the index, and the cut may have taken it before the files it covers.
    """

    RULES = ".venv/.gitignore"

    @pytest.fixture
    def with_venv(self, worktree: Path) -> Path:
        write(worktree / self.RULES, "*\n")
        write(worktree / ".venv" / "lib" / "big.py")
        return worktree

    def test_with_its_rules_still_there_it_is_finished(
        self, repo: Path, with_venv: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _cut(with_venv, ".git", ".gitignore")

        assert run_reap(repo) == 0, capsys.readouterr().out
        assert not with_venv.exists()

    @pytest.mark.parametrize("others", [(), (".git",), (".git", ".gitignore", "work.txt")])
    def test_with_its_rules_deleted_by_our_own_cut_it_is_finished(
        self,
        repo: Path,
        with_venv: Path,
        capsys: pytest.CaptureFixture[str],
        others: tuple[str, ...],
    ) -> None:
        run_reap(repo, run_fn=_cutting(with_venv, self.RULES, *others))
        assert "half deleted" in line_for(capsys.readouterr().out)

        assert run_reap(repo) == 0, capsys.readouterr().out
        assert not with_venv.exists()

    def test_a_second_cut_is_finished_too(
        self,
        repo: Path,
        with_venv: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _cut(with_venv, ".git")

        def stops(path: Path) -> None:
            _cut(path, self.RULES)
            raise PermissionError(13, "Permission denied", str(path))

        with monkeypatch.context() as patched:
            patched.setattr(whole_worktree_reap, "delete_tree", stops)
            assert run_reap(repo) == 1

        assert run_reap(repo) == 0, capsys.readouterr().out
        assert not with_venv.exists()

    def test_with_its_rules_gone_and_nothing_noted_it_is_kept(
        self, repo: Path, with_venv: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _cut(with_venv, ".git", self.RULES)

        assert run_reap(repo) == 1
        assert "untracked file: .venv/lib/big.py" in line_for(capsys.readouterr().out)
        assert (with_venv / ".venv" / "lib" / "big.py").is_file()

    @pytest.mark.parametrize("deleted", [".venv", "*"])
    def test_deleting_what_the_line_names_but_not_the_folder_lets_the_next_run_finish(
        self, repo: Path, with_venv: Path, capsys: pytest.CaptureFixture[str], deleted: str
    ) -> None:
        """The route the release note gives; a commit only the reflog holds is pinned on it."""
        tip = git(with_venv, "rev-parse", "HEAD").strip()
        git(with_venv, "commit", "--allow-empty", "-m", "Only in the reflog")
        lost = git(with_venv, "rev-parse", "HEAD").strip()
        git(with_venv, "reset", "--soft", tip)
        _cut(with_venv, ".git", ".gitignore", self.RULES)
        assert run_reap(repo) == 1
        assert "untracked file" in line_for(capsys.readouterr().out)

        entries = [str(entry) for entry in with_venv.glob(deleted)]
        subprocess.run(["rm", "-r", *entries], check=True)

        assert run_reap(repo) == 0, capsys.readouterr().out
        assert not with_venv.exists()
        assert not _admin(repo).exists()
        assert git(repo, "for-each-ref", "--format=%(objectname)", "refs/reaped").strip() == lost

    @pytest.mark.parametrize("name", ["notes.txt", ".venv/notes.txt"])
    def test_a_file_that_came_after_the_cut_keeps_it(
        self, repo: Path, with_venv: Path, capsys: pytest.CaptureFixture[str], name: str
    ) -> None:
        run_reap(repo, run_fn=_cutting(with_venv, ".git", self.RULES))
        capsys.readouterr()
        # An old file moved in keeps its old times, so only its name can tell.
        added = write(with_venv / name)
        os.utime(added, (1.0, 1.0))

        assert run_reap(repo) == 1
        assert f"untracked file: {name}" in line_for(capsys.readouterr().out)
        assert added.is_file()


class TestALeftoverFoundOnTheNextRun:
    """One that an earlier version left: no note of the cut, only the missing ``.git``."""

    @pytest.fixture
    def leftover(self, worktree: Path) -> Path:
        _cut(worktree, ".git", ".gitignore")
        return worktree

    def test_it_is_finished_with_its_ignored_files(
        self, repo: Path, leftover: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert run_reap(repo) == 0

        line = line_for(capsys.readouterr().out)
        assert line.startswith("REAPED"), line
        assert "cut off" in line
        assert "1 ignored file removed" in line
        assert not leftover.exists()
        assert not _admin(repo).exists()

    def test_a_detached_one_is_finished(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = repo / "untracked" / "scratch" / "ttl-24h" / "1798125438-x"
        git(repo, "worktree", "add", "--detach", str(path), "origin/main")
        _cut(path, ".git")

        assert run_reap(repo) == 0, capsys.readouterr().out
        assert not path.exists()

    def test_the_dry_count_sees_it_and_changes_nothing(self, repo: Path, leftover: Path) -> None:
        before = tree_names(leftover)

        count = whole_worktree_reap.count_reapable(
            repo, BranchesConfig(), now_fn=lambda: time.time() + LATER
        )

        assert count == 1
        assert tree_names(leftover) == before

    def test_a_commit_only_its_reflog_holds_is_pinned_first(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        tip = git(worktree, "rev-parse", "HEAD").strip()
        write(worktree / "lost.txt")
        git(worktree, "add", "lost.txt")
        git(worktree, "commit", "-m", "Only in the reflog")
        lost = git(worktree, "rev-parse", "HEAD").strip()
        git(worktree, "reset", "--hard", tip)
        _cut(worktree, ".git")

        assert run_reap(repo) == 0

        assert "pinned" in line_for(capsys.readouterr().out)
        assert git(repo, "for-each-ref", "--format=%(objectname)", "refs/reaped").strip() == lost


def _untracked(repo: Path, tree: Path) -> None:
    write(tree / "notes.txt")


def _edited(repo: Path, tree: Path) -> None:
    write(tree / "work.txt", "an edit\n")


def _unlanded(repo: Path, tree: Path) -> None:
    write(tree / "more.txt")
    git(tree, "add", "more.txt")
    git(tree, "commit", "-m", "Not merged")


def _staged(repo: Path, tree: Path) -> None:
    write(tree / "staged.txt")
    git(tree, "add", "staged.txt")


def _locked(repo: Path, tree: Path) -> None:
    git(repo, "worktree", "lock", str(tree))


def _nested_repository(repo: Path, tree: Path) -> None:
    git(tree, "init", "--quiet", str(tree / ".ansible" / "roles"))


def _made_by_the_other_side(repo: Path, tree: Path) -> None:
    write_origin_marker(repo / ".git", tree.name, Path("/other-side-root/repo"))


#: What a leftover still holds -> how it got there, and the words that name it.
_KEPT: dict[str, tuple[Callable[[Path, Path], None], str]] = {
    "an-untracked-file": (_untracked, "notes.txt"),
    "an-edited-file": (_edited, "work.txt"),
    "a-staged-file": (_staged, "staged.txt"),
    "a-commit-not-on-main": (_unlanded, "not an ancestor"),
    "a-lock": (_locked, "locked"),
    "a-repository-inside": (_nested_repository, "nested repository"),
    "the-other-sides-mark": (_made_by_the_other_side, "side"),
}


class TestWhatKeepsALeftover:
    @pytest.mark.parametrize("name", _KEPT)
    def test_it_is_kept_untouched_and_the_reason_is_named(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str], name: str
    ) -> None:
        prepare, words = _KEPT[name]
        prepare(repo, worktree)
        _cut(worktree, ".git")
        before = tree_names(worktree)

        assert run_reap(repo) == 1

        line = line_for(capsys.readouterr().out)
        assert line.startswith("KEEP"), line
        assert words in line
        assert tree_names(worktree) == before
        assert _admin(repo).is_dir()

    @pytest.mark.parametrize("marked", [False, True])
    def test_a_folder_at_the_path_of_the_other_sides_worktree_is_never_touched(
        self,
        repo: Path,
        worktree: Path,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        marked: bool,
    ) -> None:
        # The other side recorded its own path; here that path is an unrelated folder, and
        # the worktree itself is alive at this side's name for it.
        other = tmp_path / "other-root" / worktree.relative_to(repo)
        write(other / "mine.txt")
        (_admin(repo) / "gitdir").write_text(f"{other}/.git\n", encoding="utf-8")
        if marked:
            write_origin_marker(repo / ".git", NAME, repo)
        before = tree_names(worktree)

        assert run_reap(repo) == 1

        line = line_for(capsys.readouterr().out)
        assert line.startswith("KEEP"), line
        assert "side" in line
        assert (other / "mine.txt").is_file()
        assert tree_names(worktree) == before
        assert _admin(repo).is_dir()

    def test_a_file_written_in_the_last_hour_keeps_it(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _cut(worktree, ".git")
        later = time.time() + LATER
        os.utime(worktree / _CACHE, (later, later))

        assert run_reap(repo) == 1
        assert "quiet period" in line_for(capsys.readouterr().out)
        assert (worktree / _CACHE).is_file()

    def test_a_process_inside_keeps_it(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _cut(worktree, ".git")

        assert run_reap(repo, process_cwds={7: worktree}) == 1
        assert "in use" in line_for(capsys.readouterr().out)
        assert (worktree / _CACHE).is_file()

    def test_a_folder_outside_the_repository_that_nothing_proves_ours_is_kept(
        self, repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = add_done_worktree(repo, path=tmp_path / NAME)
        _cut(path, ".git")

        assert run_reap(repo) == 1
        assert "could not verify which side made it" in line_for(capsys.readouterr().out)
        assert (path / "work.txt").is_file()

    def test_outside_the_repository_this_sides_mark_is_proof(
        self, repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = add_done_worktree(repo, path=tmp_path / NAME)
        write_origin_marker(repo / ".git", NAME, repo)
        _cut(path, ".git")

        assert run_reap(repo) == 0, capsys.readouterr().out
        assert not path.exists()


class TestOneLeftoverNeverStopsTheRun:
    def test_a_leftover_and_a_good_worktree_both_go(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        second = add_done_worktree(repo, _SECOND, tracked="second.txt")
        _cut(worktree, ".git")

        assert run_reap(repo) == 0, capsys.readouterr().out
        assert not worktree.exists()
        assert not second.exists()

    def test_a_worktree_that_cannot_be_read_is_kept_and_the_next_one_judged(
        self,
        repo: Path,
        worktree: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        second = add_done_worktree(repo, _SECOND, tracked="second.txt")
        original = whole_worktree_reap.WholeReap._judge

        def judge(self: Any, item: Any, linked: Any) -> Any:
            if item.record.path == worktree:
                raise PermissionError(13, "Permission denied")
            return original(self, item, linked)

        monkeypatch.setattr(whole_worktree_reap.WholeReap, "_judge", judge)

        assert run_reap(repo) == 1

        out = capsys.readouterr().out
        assert line_for(out).startswith("KEEP"), out
        assert "could not be read" in line_for(out)
        assert worktree.is_dir()
        assert not second.exists()

    def test_a_leftover_whose_files_cannot_be_deleted_waits_for_the_next_run(
        self,
        repo: Path,
        worktree: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        second = add_done_worktree(repo, _SECOND, tracked="second.txt")
        _cut(worktree, ".git")

        def fails(path: Path) -> None:
            raise PermissionError(13, "Permission denied", str(path))

        with monkeypatch.context() as patched:
            patched.setattr(whole_worktree_reap, "delete_tree", fails)
            assert run_reap(repo) == 1
        line = line_for(capsys.readouterr().out)
        assert line.startswith("KEEP"), line
        assert "half deleted" in line
        assert not second.exists()
        assert _admin(repo).is_dir()

        assert run_reap(repo) == 0
        assert not worktree.exists()


class TestTheAutomaticCleanup:
    CONFIG = BranchesConfig(default="main")

    def _sweep(self, repo: Path, *open_prs: str) -> Any:
        return sweep_handed_over(
            repo,
            self.CONFIG,
            lambda _repo: frozenset(open_prs),
            live_check=lambda _name, _tree: None,
        )

    @pytest.fixture
    def leftover(self, repo: Path, worktree: Path) -> Path:
        _cut(worktree, ".git", ".gitignore")
        old = time.time() - LATER
        for root in (_admin(repo), worktree):
            for current, _directories, files in os.walk(root):
                for name in files:
                    os.utime(Path(current) / name, (old, old))
        return worktree

    def test_it_finishes_the_leftover_and_says_so(self, repo: Path, leftover: Path) -> None:
        result = self._sweep(repo)

        assert not leftover.exists(), result
        assert leftover in result.worktrees
        assert "cut off" in (result.summary() or "")

    def test_an_open_pull_request_keeps_it(self, repo: Path, leftover: Path) -> None:
        result = self._sweep(repo, NAME)

        assert (leftover / _CACHE).is_file()
        assert any("open pull request" in line for line in result.kept), result.kept

    def test_one_with_work_in_it_stays_and_is_counted_as_kept(
        self, repo: Path, leftover: Path
    ) -> None:
        write(leftover / "notes.txt")

        result = self._sweep(repo)

        assert (leftover / "notes.txt").is_file()
        assert any("notes.txt" in line for line in result.kept), result.kept
