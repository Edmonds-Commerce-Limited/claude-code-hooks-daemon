"""Which scratch a checkout writes to: the main tree's, proven, or its own (Plan 00665 S1).

Take C, the absolute git common dir from the working directory, and M = dirname(C). M's
``untracked/scratch`` is used ONLY when all of these hold:
  1. ``core.bare`` is false;
  2. ``M/.git`` is the same file as C (rules out a ``--separate-git-dir`` clone and a submodule's
     ``.git/modules/<x>``, where dirname(C) is not a tree);
  3. ``git -C M rev-parse --show-toplevel`` prints M;
  4. ``M/untracked`` is writable or can be made.
Any failure falls back to the current checkout's own ``untracked/scratch``, and the reason says why.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import scratch_ttl
from claude_code_hooks_daemon.core.scratch_ttl import scratch_root_for
from claude_code_hooks_daemon.utils import git_repo


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


@pytest.fixture(autouse=True)
def _identity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for key in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(key, "t")
    for key in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(key, "t@example.invalid")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "home" / "gitconfig"))
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / "gitconfig").write_text(
        '[protocol "file"]\n\tallow = always\n', encoding="utf-8"
    )


def _repo(path: Path) -> Path:
    path.mkdir(parents=True)
    _git(path, "init", "-q", "-b", "main")
    (path / "f").write_text("x\n", encoding="utf-8")
    _git(path, "add", "f")
    _git(path, "commit", "-q", "-m", "Initial commit")
    return path


def test_the_main_checkout_uses_its_own_scratch(tmp_path: Path) -> None:
    main = _repo(tmp_path / "main")

    root, reason = scratch_root_for(main)

    assert root == main / "untracked" / "scratch"
    assert reason is None


def test_a_linked_worktree_uses_the_main_trees_scratch(tmp_path: Path) -> None:
    main = _repo(tmp_path / "main")
    linked = tmp_path / "linked"
    _git(main, "worktree", "add", "-q", "-b", "wt", str(linked))
    (linked / "sub").mkdir()

    root, reason = scratch_root_for(linked / "sub")

    assert root == main / "untracked" / "scratch"
    assert reason is None


def test_a_main_tree_reached_through_a_symlinked_parent_is_still_proven(tmp_path: Path) -> None:
    # --git-common-dir need not be canonical while --show-toplevel is: the same tree, two strings.
    real = tmp_path / "real"
    _repo(real / "main")
    (tmp_path / "via").symlink_to(real)
    main = tmp_path / "via" / "main"
    linked = tmp_path / "via" / "linked"
    _git(main, "worktree", "add", "-q", "-b", "wt", str(linked))

    root, reason = scratch_root_for(linked)

    assert reason is None
    assert os.path.realpath(root) == os.path.realpath(main / "untracked" / "scratch")


def test_a_common_dir_given_in_its_linked_spelling_is_still_proven(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # This git prints a canonical common dir, so the case above passes either way; a git that
    # prints the linked spelling is injected here, which only a real-path comparison accepts.
    real = tmp_path / "real"
    _repo(real / "main")
    (tmp_path / "via").symlink_to(real)
    linked = tmp_path / "linked"
    _git(real / "main", "worktree", "add", "-q", "-b", "wt", str(linked))
    real_run_git = git_repo.run_git

    def run_git(cwd: Path, *args: str) -> Any:
        result = real_run_git(cwd, *args)
        if "--git-common-dir" in args:
            result.stdout = str(tmp_path / "via" / "main" / ".git") + "\n"
        return result

    monkeypatch.setattr(scratch_ttl, "run_git", run_git)

    root, reason = scratch_root_for(linked)

    assert reason is None
    assert os.path.realpath(root) == os.path.realpath(real / "main" / "untracked" / "scratch")


class TestTheCache:
    """Every Write, Edit and Bash may ask, so git is spawned once per checkout, not per call."""

    @staticmethod
    def _counting(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
        calls: list[tuple[str, ...]] = []
        real = git_repo.run_git

        def run_git(cwd: Path, *args: str) -> Any:
            calls.append(args)
            return real(cwd, *args)

        monkeypatch.setattr(scratch_ttl, "run_git", run_git)
        return calls

    def test_a_hundred_calls_from_one_worktree_spawn_git_at_most_four_times(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        main = _repo(tmp_path / "main")
        linked = tmp_path / "linked"
        _git(main, "worktree", "add", "-q", "-b", "wt", str(linked))
        calls = self._counting(monkeypatch)

        answers = {scratch_root_for(linked) for _ in range(100)}

        assert answers == {(main / "untracked" / "scratch", None)}
        assert len(calls) <= 4

    def test_a_changed_git_link_is_judged_again(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        main = _repo(tmp_path / "main")
        linked = tmp_path / "linked"
        _git(main, "worktree", "add", "-q", "-b", "wt", str(linked))
        scratch_root_for(linked)
        calls = self._counting(monkeypatch)
        later = os.lstat(linked / ".git").st_mtime + 10
        os.utime(linked / ".git", (later, later))

        scratch_root_for(linked)

        assert calls != []


def test_a_worktree_of_a_bare_repository_falls_back_to_its_own(tmp_path: Path) -> None:
    source = _repo(tmp_path / "source")
    bare = tmp_path / "bare.git"
    _git(tmp_path, "clone", "-q", "--bare", str(source), str(bare))
    linked = tmp_path / "linked"
    _git(bare, "worktree", "add", "-q", "-b", "wt", str(linked))

    root, reason = scratch_root_for(linked)

    assert root == linked / "untracked" / "scratch"
    assert reason is not None and "bare" in reason


def test_a_separate_git_dir_clone_falls_back_to_its_own(tmp_path: Path) -> None:
    source = _repo(tmp_path / "source")
    clone = tmp_path / "clone"
    (tmp_path / "store").mkdir()  # git makes the git dir, never its parent
    _git(
        tmp_path,
        "clone",
        "-q",
        "--separate-git-dir",
        str(tmp_path / "store" / "clone.git"),
        str(source),
        str(clone),
    )

    root, reason = scratch_root_for(clone)

    assert root == clone / "untracked" / "scratch"
    assert reason is not None and "not the main tree's .git" in reason


def test_a_submodule_falls_back_to_its_own(tmp_path: Path) -> None:
    library = _repo(tmp_path / "library")
    outer = _repo(tmp_path / "outer")
    _git(outer, "submodule", "add", "-q", str(library), "lib")

    root, reason = scratch_root_for(outer / "lib")

    assert root == outer / "lib" / "untracked" / "scratch"
    assert reason is not None and "not the main tree's .git" in reason


def test_an_unwritable_main_tree_falls_back_to_its_own(tmp_path: Path) -> None:
    main = _repo(tmp_path / "main")
    linked = tmp_path / "linked"
    _git(main, "worktree", "add", "-q", "-b", "wt", str(linked))

    root, reason = scratch_root_for(linked, writable=lambda path: path != main / "untracked")

    assert root == linked / "untracked" / "scratch"
    assert reason is not None and "cannot be written" in reason
