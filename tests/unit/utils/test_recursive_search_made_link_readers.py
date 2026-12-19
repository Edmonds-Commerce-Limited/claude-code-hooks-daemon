"""A link made earlier in a command is followed only by a reader that can reach it (#931).

A reader naming the link itself, or a path below it, passes through it. A reader naming a
directory ABOVE the link reaches it only by descending the tree: a recursive search or a
directory reader does; ``git status``/``git merge`` (which record a link as a link) and
other commands that read no tree do not. A symbolic link's relative target is read from
the directory the link lands in, never from the directory the command started in.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils import recursive_search

_CD = "c" + "d"


@pytest.fixture
def layout(tmp_path: Path) -> Path:
    """``vendored/dirx`` (the target), ``wt1/vendor`` (where links land), a work tree."""
    (tmp_path / "vendored" / "dirx").mkdir(parents=True)
    (tmp_path / "vendored" / "dirx" / "f.txt").write_text("x")
    (tmp_path / "wt1" / "vendor").mkdir(parents=True)
    (tmp_path / "wt1" / "file.txt").write_text("y")
    return tmp_path


def _target(layout: Path) -> str:
    return str(layout / "vendored" / "dirx")


def _roots(command: str, cwd: Path) -> set[str]:
    return {read.root for read in recursive_search.search_reads(command, str(cwd))}


def _made(layout: Path) -> str:
    return f"ln -s {_target(layout)} wt1/vendor/dirx"


@pytest.mark.parametrize(
    "reader",
    [
        "git -C wt1 status",
        "git -C wt1 status --short -b",
        "git -C wt1 merge --no-ff origin/other",
        "git -C wt1 commit -q -m 'a message'",
        "git -C wt1 -C . pull --ff-only",
        "cat wt1/file.txt",
        "ls wt1",
    ],
)
def test_a_reader_above_the_link_that_never_descends_reaches_nothing(
    layout: Path, reader: str
) -> None:
    assert _target(layout) not in _roots(f"{_made(layout)} && {reader}", layout)


@pytest.mark.parametrize(
    "reader",
    [
        "grep -R x wt1",
        "grep -R x .",
        "tar -chf out.tar wt1",
        "cat wt1/vendor/dirx/f.txt",
        "grep x wt1/vendor/dirx/f.txt",
        "git -C wt1/vendor/dirx status",
        "cp -rL wt1 copy",
        "git -C wt1 grep --no-index -e x",
        "git -c alias.st=x -C wt1 status",
        "git -C wt1 my-alias",
        "git -C wt1 merge -s ours origin/other",
        "git -C wt1 log -p",
    ],
)
def test_a_reader_that_reaches_the_link_still_reads_its_target(layout: Path, reader: str) -> None:
    assert _target(layout) in _roots(f"{_made(layout)} && {reader}", layout)


def test_a_relative_target_is_read_from_where_the_link_lands(layout: Path) -> None:
    command = f"{_CD} wt1/vendor && ln -s ../../vendored/dirx dirx && grep -R x .."
    reached = _roots(command, layout)
    assert _target(layout) in reached
    # Placed from the start directory, the text would land at the filesystem root's
    # neighbourhood: every place it is read from is where the link lands, or inside it.
    misplaced = {
        root
        for root in reached
        if root.endswith("vendored/dirx")
        and root != _target(layout)
        and not root.startswith(str(layout / "wt1") + "/")
    }
    assert misplaced == set()


def test_a_relative_target_written_from_the_start_directory_is_placed_from_the_link(
    layout: Path,
) -> None:
    # `ln -s vendored/dirx wt1/vendor/dirx` makes a link whose text is read from wt1/vendor.
    command = "ln -s vendored/dirx wt1/vendor/dirx && grep -R x wt1"
    reached = _roots(command, layout)
    assert str(layout / "wt1" / "vendor" / "vendored" / "dirx") in reached
    assert _target(layout) not in reached


def test_a_hard_link_source_is_placed_from_the_start_directory(layout: Path) -> None:
    command = "ln vendored/dirx/f.txt wt1/vendor/f.txt && grep -R x wt1"
    assert str(layout / "vendored" / "dirx" / "f.txt") in _roots(command, layout)
