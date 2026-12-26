"""Expired scratch entries the sweep leaves for a git repository are named to a session (#1113)."""

import os
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import scratch_kept_clones
from claude_code_hooks_daemon.core.scratch_kept_clones import (
    MAX_NAMED,
    kept_clones,
    kept_clones_line,
    kept_worktrees,
    kept_worktrees_line,
)
from claude_code_hooks_daemon.handlers.session_start.scratch_sweep import ScratchSweepHandler

_NOW = 1_800_000_000.0
_HOUR = 3600
_DAY = 24 * _HOUR


def _entry(root: Path, folder: str, age: float, name: str, git: str | None = ".git") -> Path:
    entry = root / folder / f"{int(_NOW - age)}-{name}"
    entry.mkdir(parents=True)
    if git is not None:
        (entry / git).mkdir(parents=True)
    return entry


def test_an_expired_entry_with_a_repository_is_found(tmp_path: Path) -> None:
    old = _entry(tmp_path, "ttl-24h", 5 * _DAY, "old")
    nested = _entry(tmp_path, "ttl-1m", 2 * _HOUR, "nested", "c/.git")
    assert kept_clones(tmp_path, now=_NOW) == ((old, 5.0 * _DAY), (nested, 2.0 * _HOUR))


def test_a_bare_repository_is_found(tmp_path: Path) -> None:
    entry = _entry(tmp_path, "ttl-24h", 2 * _DAY, "bare", None)
    for name in ("HEAD", "objects", "refs"):
        (entry / "r.git" / name).mkdir(parents=True)
    assert [path for path, _age in kept_clones(tmp_path, now=_NOW)] == [entry]


def _worktree(place: Path, gitdir: str = "/main/.git/worktrees/tree") -> Path:
    place.mkdir(parents=True, exist_ok=True)
    (place / ".git").write_text(f"gitdir: {gitdir}\n")
    return place


def test_a_linked_worktree_is_no_clone_and_is_named_by_itself(tmp_path: Path) -> None:
    whole = _worktree(_entry(tmp_path, "ttl-24h", 2 * _DAY, "tree", None))
    below = _worktree(_entry(tmp_path, "ttl-24h", 3 * _DAY, "holder", None) / "wt")
    assert kept_clones(tmp_path, now=_NOW) == ()
    assert kept_clones_line(tmp_path, now=_NOW) is None
    assert kept_worktrees(tmp_path, now=_NOW) == ((below, 3.0 * _DAY), (whole, 2.0 * _DAY))


def test_what_is_no_kept_worktree(tmp_path: Path) -> None:
    _worktree(_entry(tmp_path, "ttl-24h", _DAY - 5, "within", None))
    _worktree(_entry(tmp_path, "ttl-24h", 9 * _DAY, "module", None), "/main/.git/modules/m")
    _entry(tmp_path, "ttl-24h", 9 * _DAY, "clone")
    assert kept_worktrees(tmp_path, now=_NOW) == ()
    assert kept_worktrees_line(tmp_path, now=_NOW) is None


def test_the_worktree_line_says_how_one_goes(tmp_path: Path) -> None:
    place = _worktree(_entry(tmp_path, "ttl-24h", 2 * _DAY, "tree", None))
    line = kept_worktrees_line(tmp_path, now=_NOW) or ""
    assert "At least 1 linked worktree is in scratch past" in line
    assert "the oldest 2 days old" in line
    assert str(place) in line
    assert "its branch stays" in line
    assert "vote" not in line
    assert "git worktree remove" in line


def test_what_the_sweep_has_not_come_to_yet_is_not_kept(tmp_path: Path) -> None:
    _entry(tmp_path, "ttl-24h", _DAY - 5, "within")
    _entry(tmp_path, "ttl-24h", _DAY + _HOUR - 5, "just-past")
    _entry(tmp_path, "ttl-24h", 9 * _DAY, "plain", None)
    (tmp_path / "ttl-24h" / "unstamped" / ".git").mkdir(parents=True)
    (tmp_path / "ttl-24h" / f"{int(_NOW - 9 * _DAY)}-file").write_text("x")
    assert kept_clones(tmp_path, now=_NOW) == ()
    assert kept_clones_line(tmp_path, now=_NOW) is None


def _unsorted(root: Path, name: str, age: float, git: str = ".git") -> Path:
    """An entry directly in scratch, last used ``age`` ago."""
    entry = root / name
    (entry / git).mkdir(parents=True)
    head = entry / git / "HEAD"
    head.write_text("ref: refs/heads/main\n")
    for path in (head, entry):
        os.utime(path, (_NOW - age, _NOW - age))
    return entry


def test_a_clone_directly_in_scratch_counts_by_its_last_use(tmp_path: Path) -> None:
    old = _unsorted(tmp_path, "old", 9 * _DAY)
    nested = _unsorted(tmp_path, "holder", 4 * _DAY, "c/.git")
    _unsorted(tmp_path, "in-use", _DAY)
    (tmp_path / "plain").mkdir()
    os.utime(tmp_path / "plain", (_NOW - 9 * _DAY, _NOW - 9 * _DAY))
    assert kept_clones(tmp_path, now=_NOW) == ((old, 9.0 * _DAY), (nested, 4.0 * _DAY))
    assert str(old) in (kept_clones_line(tmp_path, now=_NOW) or "")


def test_no_link_is_followed(tmp_path: Path) -> None:
    target = tmp_path / "target"
    (target / ".git").mkdir(parents=True)
    folder = tmp_path / "root" / "ttl-24h"
    folder.mkdir(parents=True)
    (folder / f"{int(_NOW - 9 * _DAY)}-link").symlink_to(target)
    holder = folder / f"{int(_NOW - 9 * _DAY)}-holder"
    holder.mkdir()
    (holder / "c").symlink_to(target)
    assert kept_clones(tmp_path / "root", now=_NOW) == ()


def test_no_scratch_at_all(tmp_path: Path) -> None:
    assert kept_clones(tmp_path / "none", now=_NOW) == ()


def test_an_unreadable_entry_is_passed_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    closed = _entry(tmp_path, "ttl-24h", 5 * _DAY, "closed", "c/.git")
    readable = _entry(tmp_path, "ttl-24h", 4 * _DAY, "open", "c/.git")
    scandir = os.scandir

    def refusing(directory: Path) -> object:
        if Path(directory) == closed:
            raise PermissionError(13, "Permission denied", str(directory))
        return scandir(directory)

    monkeypatch.setattr(os, "scandir", refusing)
    assert [path for path, _age in kept_clones(tmp_path, now=_NOW)] == [readable]


@pytest.mark.parametrize("question", ["last_git_write", "holds_repository_here"])
def test_a_repository_that_may_not_be_read_hides_no_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, question: str
) -> None:
    closed = _unsorted(tmp_path, "closed", 9 * _DAY)
    readable = _unsorted(tmp_path, "open", 4 * _DAY)
    asked = getattr(scratch_kept_clones, question)

    def refusing(place: Path) -> object:
        if closed in (place, place.parent):
            raise PermissionError(13, "Permission denied", str(place))
        return asked(place)

    monkeypatch.setattr(scratch_kept_clones, question, refusing)
    assert [path for path, _age in kept_clones(tmp_path, now=_NOW)] == [readable]


def test_a_worktree_that_may_not_be_read_hides_no_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    closed = _worktree(_entry(tmp_path, "ttl-24h", 5 * _DAY, "closed", None))
    readable = _worktree(_entry(tmp_path, "ttl-24h", 4 * _DAY, "open", None))
    asked = scratch_kept_clones.is_linked_worktree

    def refusing(place: Path) -> bool:
        if place == closed:
            raise PermissionError(13, "Permission denied", str(place))
        return asked(place)

    monkeypatch.setattr(scratch_kept_clones, "is_linked_worktree", refusing)
    assert [path for path, _age in kept_worktrees(tmp_path, now=_NOW)] == [readable]


def test_the_line_says_how_many_how_old_and_what_to_do(tmp_path: Path) -> None:
    old = _entry(tmp_path, "ttl-24h", 5 * _DAY, "old")
    _entry(tmp_path, "ttl-24h", 2 * _DAY, "newer")
    line = kept_clones_line(tmp_path, now=_NOW) or ""
    assert "At least 2 scratch entries are past" in line
    assert "the oldest 5 days old" in line
    assert str(old) in line
    assert "git repository" in line
    assert "scratch remove-clone" in line


def test_one_young_entry_reads_well(tmp_path: Path) -> None:
    _entry(tmp_path, "ttl-1m", 2 * _HOUR, "one")
    line = kept_clones_line(tmp_path, now=_NOW) or ""
    assert "At least 1 scratch entry is past" in line
    assert "less than a day old" in line


def test_a_long_list_is_cut(tmp_path: Path) -> None:
    for number in range(MAX_NAMED + 2):
        _entry(tmp_path, "ttl-24h", (3 + number) * _DAY, f"n{number}")
    line = kept_clones_line(tmp_path, now=_NOW) or ""
    assert line.count(str(tmp_path)) == MAX_NAMED
    assert "and 2 more" in line


def test_the_session_start_names_them(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    handler = ScratchSweepHandler()
    monkeypatch.setattr(handler, "_get_project_root", lambda: tmp_path)
    start = {"session_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "cwd": str(tmp_path)}
    assert "git repository" not in "\n".join(handler.handle(start).context)
    clone = tmp_path / "untracked" / "scratch" / "ttl-24h" / "1750000000-clone"
    (clone / ".git").mkdir(parents=True)
    tree = _worktree(clone.parent / "1750000001-tree")
    shown = handler.handle(start).context
    assert [line for line in shown if str(clone) in line and "git repository" in line]
    assert [line for line in shown if str(tree) in line and "linked worktree" in line]
