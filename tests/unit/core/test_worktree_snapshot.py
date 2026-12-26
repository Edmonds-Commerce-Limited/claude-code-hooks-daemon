"""The uncommitted state of a worktree as one commit id a vote can be bound to (GitHub #1199)."""

import os
from collections.abc import Callable
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.worktree_snapshot import SnapshotError, snapshot
from claude_code_hooks_daemon.utils.git_repo import run_git


def _git(at: Path, *args: str) -> str:
    done = run_git(at, "-c", "user.name=t", "-c", "user.email=t@example.com", *args)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """A detached linked worktree with two tracked files and an ignore rule."""
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    (main / "a.txt").write_text("a\n")
    (main / "b.txt").write_text("b\n")
    (main / ".gitignore").write_text("*.log\n")
    _git(main, "add", ".")
    _git(main, "commit", "-q", "-m", "first")
    _git(main, "worktree", "add", "-q", "--detach", str(tmp_path / "done"))
    return tmp_path / "done"


def _none(_: str) -> bool:
    return False


def test_it_holds_changed_deleted_and_untracked_files(tree: Path) -> None:
    (tree / "a.txt").write_text("changed\n")
    (tree / "b.txt").unlink()
    (tree / "new.txt").write_text("new\n")
    found = snapshot(tree, is_protected=_none)
    assert found.paths == ("a.txt", "b.txt", "new.txt")
    assert _git(tree, "show", f"{found.commit}:a.txt") == "changed"
    assert _git(tree, "show", f"{found.commit}:new.txt") == "new"
    assert found.head == _git(tree, "rev-parse", "HEAD")
    assert _git(tree, "rev-parse", f"{found.commit}^") == found.head
    assert "b.txt" not in _git(tree, "ls-tree", "--name-only", found.commit)


def test_it_changes_neither_the_worktree_nor_its_index(tree: Path) -> None:
    (tree / "a.txt").write_text("changed\n")
    (tree / "new.txt").write_text("new\n")
    before = _git(tree, "status", "--porcelain")
    snapshot(tree, is_protected=_none)
    assert _git(tree, "status", "--porcelain") == before


def test_the_same_state_gives_the_same_id(tree: Path) -> None:
    (tree / "a.txt").write_text("changed\n")
    first = snapshot(tree, is_protected=_none)
    os.utime(tree / "a.txt", (1, 1))
    assert snapshot(tree, is_protected=_none) == first


def _edited(tree: Path) -> None:
    (tree / "a.txt").write_text("changed again\n")


def _added(tree: Path) -> None:
    (tree / "late.txt").write_text("late\n")


def _staged(tree: Path) -> None:
    _git(tree, "add", "a.txt")


def _executable(tree: Path) -> None:
    (tree / "a.txt").chmod(0o755)


def _put_back(tree: Path) -> None:
    (tree / "a.txt").write_text("a\n")


def _line_ends_that_git_drops(tree: Path) -> None:
    _git(tree, "config", "core.autocrlf", "input")
    (tree / "a.txt").write_bytes(b"changed\r\n")


@pytest.mark.parametrize(
    "change", [_edited, _added, _staged, _executable, _put_back, _line_ends_that_git_drops]
)
def test_any_later_change_gives_another_id(tree: Path, change: Callable[[Path], None]) -> None:
    (tree / "a.txt").write_text("changed\n")
    (tree / "new.txt").write_text("new\n")
    first = snapshot(tree, is_protected=_none)
    change(tree)
    assert snapshot(tree, is_protected=_none).commit != first.commit


def test_what_only_the_index_holds_is_shown_too(tree: Path) -> None:
    (tree / "a.txt").write_text("only staged\n")
    _git(tree, "add", "a.txt")
    (tree / "a.txt").write_text("a\n")
    found = snapshot(tree, is_protected=_none)
    assert _git(tree, "show", f"{found.commit}^:a.txt") == "only staged"
    assert _git(tree, "rev-parse", f"{found.commit}^^") == found.head


def test_a_protected_file_is_never_stored(tree: Path) -> None:
    (tree / "keep.private").write_text("not for a vote\n")
    with pytest.raises(SnapshotError, match="protected"):
        snapshot(tree, is_protected=lambda path: path.endswith(".private"))
    blob = _git(tree, "hash-object", "keep.private")
    assert run_git(tree, "cat-file", "-e", blob).returncode != 0


def test_a_repository_inside_is_refused(tree: Path) -> None:
    inner = tree / "inner"
    inner.mkdir()
    _git(inner, "init", "-q")
    (inner / "x").write_text("x\n")
    _git(inner, "add", "x")
    _git(inner, "commit", "-q", "-m", "x")
    with pytest.raises(SnapshotError, match="repository"):
        snapshot(tree, is_protected=_none)


def test_a_clean_worktree_has_nothing_to_judge(tree: Path) -> None:
    (tree / "x.log").write_text("ignored\n")
    with pytest.raises(SnapshotError, match="no uncommitted"):
        snapshot(tree, is_protected=_none)


def test_a_path_that_is_no_worktree_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(SnapshotError):
        snapshot(tmp_path, is_protected=_none)
