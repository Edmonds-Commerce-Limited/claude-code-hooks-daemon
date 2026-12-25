"""The help of the two worktree removals names what decides about ignored files (GitHub #1096).

It named ``branches.cleanup_after_merge.regenerable``, which no removal reads: a project that
widened that list still found its worktree kept.
"""

from __future__ import annotations

import argparse

import pytest

from claude_code_hooks_daemon.core import branch_cleanup
from claude_code_hooks_daemon.daemon.cli import build_parser


def _help(verb: str, option: str) -> str:
    verbs = next(
        action
        for action in build_parser()._actions
        if isinstance(action, argparse._SubParsersAction)
    )
    return str(
        next(
            action.help
            for action in verbs.choices[verb]._actions
            if option in action.option_strings
        )
    )


@pytest.mark.parametrize(
    ("verb", "option"), [("worktree-reap", "--reap"), ("branch-sweep", "--apply")]
)
def test_the_help_says_what_really_decides(verb: str, option: str) -> None:
    text = _help(verb, option)
    assert "any ignored file" in text
    assert "no setting widens this" in text
    assert "cleanup_after_merge" not in text


def test_the_reap_help_names_the_route_that_removes_them() -> None:
    assert "--whole" in _help("worktree-reap", "--reap")


def test_no_removal_takes_an_ignored_store_unasked() -> None:
    """What the help says holds as long as this list is empty."""
    assert branch_cleanup.removal_regenerable() == ()
