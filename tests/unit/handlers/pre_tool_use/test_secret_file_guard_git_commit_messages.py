"""A git commit with a signed or punctuated message reads no tree (#853).

While the link scan is unfinished, any command that could read a tree is denied
outright, so a commit must be proven treeless. A commit message is one argument:
parentheses, ``!``, ``~`` or a newline in it cannot turn into an option once the shell
has removed its quotes. ``-S``/``--gpg-sign`` signs the commit and reads no work tree.
A message value that the shell could still expand or split (``$``, a backtick, a glob
or a brace) stays untrusted, as does a key id attached to ``-S``, which this does not parse.
"""

from __future__ import annotations

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_git_after_computed_cd import (
    Project,
    project,
    unscanned,
)

from claude_code_hooks_daemon.utils import recursive_search
from claude_code_hooks_daemon.utils.resolution_failure import (
    IncompleteScanError,
    ResolutionFailedError,
)

_ = (project, unscanned)

TREELESS_COMMITS = [
    'cd - && git commit -q -S -m "WIP: bump the kit (parked behind a gate)"',
    'cd - && git commit -q -S -m "WIP: x (y)" -m "Held." -m "Co-Authored-By: A <a@b.c>"',
    'cd - && git commit -q -m "first line\n\nsecond line"',
    'cd - && git commit -q -m "Fix it! (finally) ~ done"',
    "cd - && git commit -q --gpg-sign -m 'signed'",
    "cd - && git commit -qS -m 'signed'",
    "cd - && git commit --no-gpg-sign -m 'unsigned (plain)'",
]

STILL_UNTRUSTED = [
    'cd - && git commit -q -m "$MSG"',
    "cd - && git commit -q -m `cat m`",
    "cd - && git commit -q -m *",
    "cd - && git commit -q -m {-v,-v}",
    "cd - && git commit -q -SABCDEF -m x",
    "cd - && git commit -q -S -m x -v",
]


@pytest.mark.parametrize("command", TREELESS_COMMITS)
def test_a_signed_or_punctuated_commit_is_no_search_while_the_scan_is_unfinished(
    unscanned: Project, command: str
) -> None:
    assert recursive_search.search_reads(command, str(unscanned.root)) == []


def test_the_reported_git_dash_c_commit_is_no_search_while_the_scan_is_unfinished(
    unscanned: Project,
) -> None:
    worktree = unscanned.root / "sub"
    command = (
        f'git -C {worktree} commit -q -S -m "WIP: bump the kit (parked behind a gate)"'
        f' -m "Held." && git -C {worktree} rev-parse --short HEAD'
    )
    assert recursive_search.search_reads(command, str(unscanned.root)) == []


@pytest.mark.parametrize("command", STILL_UNTRUSTED)
def test_a_commit_the_shell_may_still_rewrite_stays_a_reader(
    unscanned: Project, command: str
) -> None:
    with pytest.raises((IncompleteScanError, ResolutionFailedError)):
        recursive_search.search_reads(command, str(unscanned.root))
