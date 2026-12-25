"""A quoted search pattern with a space in it is one word (GitHub #1165).

``git log --grep="a [a-z]*"`` searches commit messages and ``find sub -name "a [a-z]*"`` prints
names; the shell expands neither. The piece behind the space was judged as a file pattern of
its own. Where the names found are opened, or the shell expands the word, it is still refused.
Synthetic fixtures only: protected names are assembled at run time.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    _bash,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision

SEARCHED = {
    "git-grep-option": 'git log --grep="a [a-z]*"',
    "git-grep-option-whole-word-quoted": "git log '--grep=a [a-z]*' -3",
    "git-grep-option-separate": "git log --grep 'a [a-z]*' --oneline",
    "git-author": 'git log --author="A [A-Z]*" --oneline',
    "git-pickaxe": 'git -C sub log -G"a [a-z]*" -- src',
    "git-pickaxe-separate": "git log -S 'a [a-z]*'",
    "git-piped-to-text": 'git log --oneline --grep="a [a-z]*" | grep -c fix',
    "find-name": 'find sub -name "a [a-z]*"',
    "find-name-plain-star": 'find sub -name "a *"',
    "find-name-star-first": "find sub -type f -name '[a-z]* x'",
    "find-iname": 'find sub -iname "a [a-z]*" | sort',
    "find-path": 'find sub -path "*/a [a-z]*"',
}

REACHED = {
    "find-runs-a-reader": 'find . -name "[a-z]*" -exec cat {} +',
    "find-runs-a-reader-on-a-spaced-name": 'find . -name "a [a-z]*" -exec cat {} +',
    "find-piped-to-xargs": 'find . -name "a [a-z]*" | xargs cat',
    "find-read-in-a-loop": 'find . -name "a [a-z]*" | while read f; do cat "$f"; done',
    "find-last-argument-again": 'find . -name "a [a-z]*"; cat $_',
    "find-handed-to-a-shell-body": "bash -c 'cat a [a-z]*'",
    "git-last-argument-again": 'git log --grep "a [a-z]*"; cat $_',
    "git-blame-reads-the-file": 'git blame -S "a" [a-z]*',
    "find-in-a-substitution": 'cat $(find . -name "a [a-z]*")',
    "find-unquoted-word-beside-it": 'find [a-z]* -name "a [a-z]*"',
    "git-pathspec": 'git log -p -- "a" [a-z]*',
    "git-pathspec-beside-a-pattern": 'git log --grep="a [a-z]*" -p -- [a-z]*',
    "git-value-in-a-substitution-that-expands": 'git log --grep="$(cat [a-z]*)"',
    "git-alias-that-runs-it": "git -c alias.x='!cat [a-z]*' x",
}


@pytest.mark.parametrize("command", SEARCHED.values(), ids=SEARCHED.keys())
def test_a_pattern_that_is_only_searched_for_is_allowed(project: Path, command: str) -> None:
    assert _bash(project, command) == Decision.ALLOW


@pytest.mark.parametrize("command", REACHED.values(), ids=REACHED.keys())
def test_a_word_that_reaches_the_files_is_refused(project: Path, command: str) -> None:
    assert _bash(project, command) == Decision.DENY
