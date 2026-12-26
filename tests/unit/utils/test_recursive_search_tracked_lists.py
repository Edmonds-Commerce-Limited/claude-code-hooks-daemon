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


@pytest.mark.parametrize(
    "command",
    [
        "git add -A && git ls-files | xargs cat",
        "git add -A; git ls-files sub | xargs cat",
        "git add -A\ngit ls-files | xargs cat",
        "git add . && git diff --name-only --cached --diff-filter=d | xargs cat",
        "git add -N . && git diff --name-only | xargs cat",
        "git stage . && git ls-files | xargs cat",
        "git -C . add -A && git ls-files | xargs cat",
        "git update-index --add sub/x && git ls-files | xargs cat",
        "bash -c 'git add -A' && git ls-files | xargs cat",
        "bash -c 'git add -A && git ls-files | xargs cat'",
        "(git add -A); git ls-files | xargs cat",
        "if true; then git add -A; fi; git ls-files | xargs cat",
        "x=$(git add -A) && git ls-files | xargs cat",
        "echo $(git add -A) && git ls-files | xargs cat",
        "for i in 1 2; do git ls-files | xargs cat; git add -A; done",
        "while true; do git ls-files | xargs cat; git add -A; done",
        "find . -type f | xargs git add; git ls-files | xargs cat",
        "./stage.sh && git ls-files | xargs cat",
        "find . -name x.sh -exec {} ';' ; git ls-files | xargs cat",
        "echo x | xargs ./stage.sh && git ls-files | xargs cat",
        "echo x | xargs sh -c 'git add -A' && git ls-files | xargs cat",
        "make && git diff --name-only | xargs cat",
        "git commit -m x && git ls-files | xargs cat",
    ],
)
def test_a_list_made_after_the_index_may_have_changed_is_judged_whole(
    untracked: Path, command: str
) -> None:
    assert _reach(command, untracked) == PROTECTED_GLOB


@pytest.mark.parametrize(
    "command",
    [
        "git status --short && git ls-files | xargs cat",
        "git --no-pager log -1; git diff --name-only | xargs cat",
        "git fetch -q && git ls-files | xargs cat",
        "git -C sub status && git ls-files | xargs cat",
        "find src -name '*.txt' | tr a b; jq .a x.json && git ls-files | xargs cat",
        "echo start; mkdir -p out; git ls-files | xargs cat",
        "set -e; x=1; git ls-files | xargs cat && git add -A",
        "git ls-files | xargs wc -l; git ls-files | sort | head -3",
        "git add -A && git ls-files '*.txt' | xargs cat",
        "git ls-files '*.txt' | xargs grep x; git diff --name-only | xargs cat",
        "git ls-files '*.txt' | xargs -n 1 wc -l && git ls-files | xargs cat",
        "./x.sh; git grep x",
        "git commit -qm x && git grep x",
    ],
)
def test_a_command_that_leaves_the_index_alone_changes_nothing(
    untracked: Path, command: str
) -> None:
    assert _reach(command, untracked) is None


_AFTER_AN_ADD = [
    "git add -A && git grep x",
    "git stage .; git grep x -- sub",
    "bash -c 'git add -A' && git grep x",
    "git add -A && git ls-files | xargs cat",
    "ls | xargs git add; git grep x",
    "git -C . add -A && git grep -h x",
    "git -c core.fileMode=false add -A && git grep x",
    "while git add -A; do git grep x; done",
]


@pytest.mark.parametrize("command", _AFTER_AN_ADD)
def test_git_add_makes_an_untracked_file_a_tracked_one(untracked: Path, command: str) -> None:
    assert _reach(command, untracked) == PROTECTED_GLOB


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("git add -A && git grep x", None),
        ("git --no-pager add . && git ls-files | xargs cat", None),
        ("git add -Af . && git grep x", PROTECTED_GLOB),
        ("git add --force . && git ls-files | xargs cat", PROTECTED_GLOB),
        ("git add -f . && git add -A && git grep x", PROTECTED_GLOB),
        ("git -C . add -Af . && git grep x", PROTECTED_GLOB),
        ("rm .gitignore && git add -A && git grep x", PROTECTED_GLOB),
        ("git rm -q .gitignore; git add . && git ls-files | xargs cat", PROTECTED_GLOB),
        ("echo x > .gitignore; git add . && git ls-files | xargs cat", PROTECTED_GLOB),
        ("cat .gitignore && git add -A && git grep x", None),
        ("git add .gitignore && git grep x", None),
        ("git add -A && ./x.sh && git ls-files | xargs cat", PROTECTED_GLOB),
    ],
)
def test_git_add_leaves_out_what_git_ignores_unless_forced(
    untracked: Path, command: str, expected: str | None
) -> None:
    (untracked / ".gitignore").write_text(f"{PROTECTED_NAME}\n")
    assert _reach(command, untracked) == expected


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
