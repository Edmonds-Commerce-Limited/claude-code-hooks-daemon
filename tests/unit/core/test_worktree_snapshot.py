"""The uncommitted state of a worktree as one commit id a vote can be bound to (GitHub #1199)."""

import os
from collections.abc import Callable
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.worktree_snapshot import SnapshotError, put_back, snapshot
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.scratch_dir import SCRATCH_IGNORE_CONTENT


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


def test_what_only_an_uncommitted_rule_hides_is_in_it(tree: Path) -> None:
    (tree / "hidden").mkdir()
    (tree / "hidden" / "real.txt").write_text("real\n")
    (tree / "run.log").write_text("log\n")
    (tree / ".gitignore").write_text("*.log\nhidden/\n")

    found = snapshot(tree, is_protected=_none)

    assert found.paths == (".gitignore", "hidden/real.txt")
    assert _git(tree, "show", f"{found.commit}:hidden/real.txt") == "real"
    (tree / "hidden" / "late.txt").write_text("late\n")
    assert snapshot(tree, is_protected=_none).commit != found.commit


def test_what_a_new_rule_file_hides_is_in_it(tree: Path) -> None:
    (tree / "sub").mkdir()
    (tree / "sub" / ".gitignore").write_text("real.txt\n")
    (tree / "sub" / "real.txt").write_text("real\n")
    assert snapshot(tree, is_protected=_none).paths == ("sub/.gitignore", "sub/real.txt")


def test_a_protected_file_an_uncommitted_rule_hides_is_never_stored(tree: Path) -> None:
    (tree / ".gitignore").write_text("*.log\nplain.key\n")
    (tree / "plain.key").write_text("x\n")
    with pytest.raises(SnapshotError, match="protected"):
        snapshot(tree, is_protected=lambda path: path == "plain.key")


def test_the_daemons_own_ignore_file_is_no_change(tree: Path) -> None:
    (tree / "untracked").mkdir()
    (tree / "untracked" / ".gitignore").write_text(SCRATCH_IGNORE_CONTENT)
    (tree / "untracked" / "cache.txt").write_text("cache\n")
    (tree / "new.txt").write_text("new\n")
    assert snapshot(tree, is_protected=_none).paths == ("new.txt",)


def test_a_name_that_is_not_text_is_named_as_the_reason(tree: Path) -> None:
    (tree / os.fsdecode(b"n\xff.txt")).write_text("x\n")
    with pytest.raises(SnapshotError, match="not UTF-8"):
        snapshot(tree, is_protected=_none)


def _status(tree: Path) -> str:
    return _git(tree, "status", "--porcelain", "--untracked-files=all")


def test_putting_it_back_leaves_what_head_holds(tree: Path) -> None:
    (tree / "a.txt").write_text("changed\n")
    _git(tree, "add", "a.txt")
    (tree / "b.txt").unlink()
    (tree / "b.txt").mkdir()
    (tree / "b.txt" / "inner.txt").write_text("a folder now\n")
    (tree / "link").symlink_to("a.txt")
    (tree / "deep" / "er").mkdir(parents=True)
    (tree / "deep" / "er" / "new.txt").write_text("new\n")
    (tree / "hidden.txt").write_text("hidden\n")
    (tree / ".gitignore").write_text("*.log\nhidden.txt\n")
    (tree / "run.log").write_text("log\n")

    put_back(tree, snapshot(tree, is_protected=_none))

    assert _status(tree) == ""
    assert (tree / "a.txt").read_text() == "a\n"
    assert (tree / "b.txt").read_text() == "b\n"
    assert not (tree / "deep").exists() and not (tree / "hidden.txt").exists()
    assert (tree / "run.log").exists()


def test_a_folder_that_became_a_file_is_put_back(tree: Path) -> None:
    (tree / "dir").mkdir()
    (tree / "dir" / "x.txt").write_text("x\n")
    _git(tree, "add", "dir")
    _git(tree, "commit", "-q", "-m", "second")
    (tree / "dir" / "x.txt").unlink()
    (tree / "dir").rmdir()
    (tree / "dir").write_text("a file now\n")
    put_back(tree, snapshot(tree, is_protected=_none))
    assert _status(tree) == ""
    assert (tree / "dir" / "x.txt").read_text() == "x\n"


def test_a_file_written_since_is_not_put_back(tree: Path) -> None:
    (tree / "a.txt").write_text("changed\n")
    (tree / "new.txt").write_text("new\n")
    seen = snapshot(tree, is_protected=_none)
    (tree / "a.txt").write_text("later\n")
    (tree / "late.txt").write_text("late\n")
    with pytest.raises(SnapshotError, match="a.txt"):
        put_back(tree, seen)
    assert (tree / "a.txt").read_text() == "later\n"
    assert (tree / "late.txt").exists()


def test_a_deleted_file_made_anew_stays(tree: Path) -> None:
    (tree / "b.txt").unlink()
    seen = snapshot(tree, is_protected=_none)
    (tree / "b.txt").write_text("made anew\n")
    with pytest.raises(SnapshotError, match="b.txt"):
        put_back(tree, seen)
    assert (tree / "b.txt").read_text() == "made anew\n"


def test_nothing_behind_a_link_is_read_or_deleted(tree: Path, tmp_path: Path) -> None:
    (tree / "dir").mkdir()
    (tree / "dir" / "x.txt").write_text("x\n")
    _git(tree, "add", "dir")
    _git(tree, "commit", "-q", "-m", "second")
    outside = tmp_path / "outside"
    (tree / "dir").rename(outside)
    (outside / "x.txt").write_text("not of this worktree\n")
    (tree / "dir").symlink_to(outside)

    put_back(tree, snapshot(tree, is_protected=_none))

    assert _status(tree) == ""
    assert (tree / "dir" / "x.txt").read_text() == "x\n"
    assert (outside / "x.txt").read_text() == "not of this worktree\n"
