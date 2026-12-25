"""Exclusion pathspecs as git reads them (GitHub #840)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils.git_pathspec import (
    exclusion_of,
    is_exclusion,
    pathspecs_are_redefined,
)

_FILES = ("a/keep.md", "a/x-mark.md", "x-mark.md", "mark/deep/one.md", "b/mark", "b/marks/two.md")


@pytest.mark.parametrize(
    "word",
    [
        ":!*mark*",
        ":^*mark*",
        ":!:*mark*",
        ":(exclude)*mark*",
        ":!a",
        ":!a/",
        ":!mark",
        ":!*mark",
        ":!*.md",
        ":!b/mark",
        ":!a/*.md",
        ":(exclude,glob)**/x-mark.md",
        ":(glob,exclude)**/*mark*",
    ],
)
def test_an_understood_exclusion_leaves_out_nothing_git_would_read(
    tmp_path: Path, word: str
) -> None:
    """Each file the reader calls excluded is one git leaves out, and no pattern is idle."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for name in _FILES:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("word\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    listed = subprocess.run(
        ["git", "-C", str(tmp_path), "grep", "-l", "word", "--", word],
        check=False,
        capture_output=True,
        text=True,
    ).stdout.split()
    exclusion = exclusion_of(word)
    assert exclusion is not None
    left_out = {name for name in _FILES if exclusion.leaves_out(name, is_dir=False)}
    assert left_out
    assert left_out == set(_FILES) - set(listed)


@pytest.mark.parametrize(
    "word",
    [
        "a",
        ":a",
        ":/a",
        ":(glob)a",
        ":!/a",
        ":!",
        ":(exclude,top)a",
        ":(exclude,attr:x)a",
        ":(exclude,glob)a/*",
        ":(exclude,glob)**/a/b",
        r":!a\*b",
    ],
)
def test_what_is_not_surely_understood_excludes_nothing(word: str) -> None:
    assert exclusion_of(word) is None


def test_a_folder_is_left_out_only_when_everything_below_it_is() -> None:
    named = exclusion_of(":!mark")
    wild = exclusion_of(":!*mark")
    assert named is not None and named.leaves_out("mark", is_dir=True)
    assert wild is not None and not wild.leaves_out("mark", is_dir=True)


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        (":!a", True),
        (":^a", True),
        (":(exclude,top)a", True),
        (":(top,exclude)a", True),
        (":(top)a", False),
        (":/a", False),
        ("a", False),
        ("!a", False),
    ],
)
def test_whether_a_word_is_an_exclusion(word: str, expected: bool) -> None:
    assert is_exclusion(word) is expected


@pytest.mark.parametrize(
    "words",
    [
        ["git", "--literal-pathspecs", "grep", "x"],
        ["git", "--glob-pathspecs", "grep", "x"],
        ["GIT_LITERAL_PATHSPECS=1", "git", "grep", "x"],
        ["env", "GIT_GLOB_PATHSPECS=1", "git", "grep", "x"],
    ],
)
def test_a_command_that_gives_pathspecs_another_meaning(words: list[str]) -> None:
    assert pathspecs_are_redefined(words)
    assert not pathspecs_are_redefined(["git", "grep", "x"])
