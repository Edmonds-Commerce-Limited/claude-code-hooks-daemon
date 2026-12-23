"""The removal gate keeps a worktree that holds any leftover (Plan 00665 O10).

No environment, cache or build output is deleted unasked: a nested git repository
inside ``.venv/`` or ``node_modules/`` holds commits that may exist nowhere else, and a
runtime store the self-install lists (``untracked/cache-sidecar/``) may hold hand-written
evidence. Any ignored or untracked content keeps the worktree; it is left for
``worktree-reap --reap --whole``.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.branch_cleanup import removal_blockers, removal_regenerable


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


def _worktree(tmp_path: Path, *, tracked: dict[str, str] | None = None) -> Path:
    """A clean linked worktree whose ``untracked/`` and environments are ignored."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    files = {
        ".gitignore": "untracked/\n.venv/\nvenv/\nnode_modules/\n__pycache__/\n",
        **(tracked or {}),
    }
    for relative, text in files.items():
        target = repo / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")
    worktree = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", "-b", "topic", str(worktree))
    return worktree


def _nested_repository(root: Path, git_file: bool = False) -> None:
    """A git repository at ``root`` holding one commit nothing else has."""
    root.mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    (root / "only-copy.txt").write_text("unpushed\n", encoding="utf-8")
    _git(root, "add", "only-copy.txt")
    _git(root, "commit", "-q", "-m", "unpushed work")
    if git_file:
        admin = root.parent / "admin.git"
        (root / ".git").rename(admin)
        (root / ".git").write_text(f"gitdir: {admin}\n", encoding="utf-8")


class TestTheNarrowListIsEmpty:
    def test_nothing_is_disposable_output(self) -> None:
        assert removal_regenerable() == ()


class TestNestedRepositoriesKeepTheWorktree:
    @pytest.mark.parametrize("home", [".venv", "venv", "node_modules"])
    def test_a_repository_inside_a_listed_environment_keeps_it(
        self, tmp_path: Path, home: str
    ) -> None:
        worktree = _worktree(tmp_path)
        _nested_repository(worktree / home / "src" / "lib")
        assert removal_blockers(worktree)

    def test_a_repository_whose_git_is_a_file_keeps_it(self, tmp_path: Path) -> None:
        worktree = _worktree(tmp_path)
        _nested_repository(worktree / ".venv" / "deep" / "er" / "lib", git_file=True)
        assert removal_blockers(worktree)

    def test_environment_output_alone_keeps_it(self, tmp_path: Path) -> None:
        worktree = _worktree(tmp_path)
        (worktree / ".venv" / "lib").mkdir(parents=True)
        (worktree / ".venv" / "lib" / "x.py").write_text("x", encoding="utf-8")
        (worktree / "__pycache__").mkdir()
        (worktree / "__pycache__" / "m.pyc").write_text("c", encoding="utf-8")
        assert removal_blockers(worktree)

    def test_a_lock_pair_does_not_make_a_manager_directory_deletable(self, tmp_path: Path) -> None:
        worktree = _worktree(
            tmp_path, tracked={"package.json": "{}\n", "package-lock.json": "{}\n"}
        )
        (worktree / "node_modules" / "left-pad").mkdir(parents=True)
        (worktree / "node_modules" / "left-pad" / "i.js").write_text("x", encoding="utf-8")
        assert removal_blockers(worktree)

    def test_a_symlink_alone_is_not_followed_and_keeps_it(self, tmp_path: Path) -> None:
        outside = tmp_path / "outside"
        _nested_repository(outside / "lib")
        worktree = _worktree(tmp_path)
        (worktree / "untracked").mkdir()
        (worktree / "untracked" / "link").symlink_to(outside, target_is_directory=True)
        assert removal_blockers(worktree)


class TestSelfInstallRuntimeStoresAreNotLetThrough:
    # ``untracked/bin/`` left this list with GitHub #1006 (coordinator ruling B on owner
    # rule Q44): it is a named daemon runtime directory, regenerable unless it holds a
    # repository or is a symlink (tests/unit/core/test_worktree_daemon_runtime.py).
    @pytest.mark.parametrize(
        "relative",
        [
            "untracked/cache-sidecar/rows.jsonl",
            "untracked/relay-repair/notes.txt",
        ],
    )
    def test_hand_written_files_there_keep_the_worktree(
        self, tmp_path: Path, relative: str
    ) -> None:
        worktree = _worktree(tmp_path, tracked={"src/claude_code_hooks_daemon/__init__.py": "\n"})
        target = worktree / relative
        target.parent.mkdir(parents=True)
        target.write_text("hand written\n", encoding="utf-8")
        found = removal_blockers(worktree)
        assert any(entry.startswith(relative.rsplit("/", 1)[0]) for entry in found), found
