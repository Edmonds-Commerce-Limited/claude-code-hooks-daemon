"""Files git lists for a reader are the tracked ones, unless the command asks for others."""

from pathlib import Path

import pytest

from tests.unit.utils.test_recursive_search import (
    PROTECTED_GLOB,
    PROTECTED_NAME,
    _git,
    _reach,
    tree,
)

__all__ = ["tree"]

_TRACKED_LISTS = [
    "git ls-files | xargs cat",
    "git ls-files | xargs grep -n x",
    "git ls-files -z | xargs -0 grep -n x",
    "git ls-files sub | xargs cat",
    "git ls-files -m | xargs wc -l",
    "git ls-files | sort | head -3 | xargs cat",
    "cd sub && git ls-files | xargs cat",
    "git diff --name-only | xargs cat",
    "git diff --name-only -z | xargs -0 cat",
    "git diff --name-only --diff-filter=ACM HEAD | xargs cat",
    "git diff --cached --name-only --diff-filter=d | xargs cat",
]


@pytest.fixture
def untracked(tree: Path) -> Path:
    """``tree`` with its protected file on disk and in no commit."""
    _git(tree, "rm", "-q", "--cached", f"sub/{PROTECTED_NAME}")
    return tree


@pytest.mark.parametrize("command", _TRACKED_LISTS)
def test_an_untracked_protected_file_is_not_among_them(untracked: Path, command: str) -> None:
    assert _reach(command, untracked) is None


@pytest.mark.parametrize("command", _TRACKED_LISTS)
def test_a_tracked_protected_file_is_among_them(tree: Path, command: str) -> None:
    assert _reach(command, tree) == PROTECTED_GLOB


@pytest.mark.parametrize(
    "command",
    [
        "git ls-files -o | xargs cat",
        "git ls-files --others sub | xargs cat",
        "git ls-files | xargs grep -r x",
        "git ls-files | xargs rg x",
        "git ls-files | xargs -n1 dirname | xargs grep -r x",
        "git ls-files | xargs sh -c 'cat *'",
        "(git ls-files; find .) | xargs cat",
        "GIT_DIR=../o/.git git ls-files | xargs cat",
        "git -C ../o ls-files | xargs cat",
        "git diff --name-only --cached | xargs cat",
        "git diff --name-only HEAD | xargs cat",
        "git diff --name-only --diff-filter=D HEAD | xargs cat",
        "git diff --name-only --diff-filter=ACM main feature | xargs cat",
        "git diff --name-only --no-index a b | xargs cat",
        "git diff --stat | xargs cat",
    ],
)
def test_a_list_that_may_name_an_untracked_file_is_judged_whole(
    untracked: Path, command: str
) -> None:
    assert _reach(command, untracked) == PROTECTED_GLOB


def test_a_tracked_link_to_an_untracked_protected_file_is_reported(untracked: Path) -> None:
    (untracked / "led.txt").symlink_to(untracked / "sub" / PROTECTED_NAME)
    _git(untracked, "add", "led.txt")
    assert _reach("git ls-files | xargs cat", untracked) == PROTECTED_GLOB


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("git ls-files '*.txt' | xargs cat", None),
        ("git ls-files -- '*.txt' '*.md' | xargs cat", None),
        ("git ls-files -o '*.txt' | xargs cat", None),
        ("git ls-files '*.p483vault' | xargs cat", PROTECTED_GLOB),
        ("git ls-files '*' | xargs cat", PROTECTED_GLOB),
        ("git ls-files 's*b' | xargs cat", PROTECTED_GLOB),
        ("git ls-files sub '*.txt' | xargs cat", PROTECTED_GLOB),
        ("git ls-files ':!*.txt' | xargs cat", PROTECTED_GLOB),
    ],
)
def test_a_name_pattern_given_to_git_is_read(
    tree: Path, command: str, expected: str | None
) -> None:
    assert _reach(command, tree) == expected
