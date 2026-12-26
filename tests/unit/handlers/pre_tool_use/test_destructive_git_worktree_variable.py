"""A worktree named by a variable the same command sets is judged as the path it holds."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_destructive_git_force_removal import (
    _allowed,
    _deny,
    handler,
    repo,
    wt,
)

from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler

_ = (handler, repo, wt)

_FORMS = [
    'W=WT; git worktree remove "$W"',
    "W=WT && git worktree remove $W",
    'W=WT\ngit worktree remove "${W}"',
    'P=PARENT; git worktree remove "$P/wt"',
    'R=REPO; W=WT; git -C "$R" worktree remove "$W"',
    'R=REPO; cd "$R" && git worktree remove WT',
]


def _spelled(command: str, repo: Path, wt: Path) -> str:
    spelled = command.replace("PARENT", str(wt.parent)).replace("REPO", str(repo))
    return spelled.replace("WT", str(wt))


@pytest.mark.parametrize("command", _FORMS)
def test_a_clean_worktree_is_removed(
    handler: DestructiveGitHandler, repo: Path, wt: Path, command: str
) -> None:
    assert _allowed(handler, _spelled(command, repo, wt), repo)


@pytest.mark.parametrize("command", _FORMS)
def test_a_worktree_with_work_in_it_is_named_and_kept(
    handler: DestructiveGitHandler, repo: Path, wt: Path, command: str
) -> None:
    (wt / "untracked").mkdir()
    (wt / "untracked" / "notes.txt").write_text("work")

    rule, reason = _deny(handler, _spelled(command, repo, wt), repo)

    assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE
    assert "notes.txt" in reason


@pytest.mark.parametrize(
    "command",
    [
        'git worktree remove "$W"',
        'W=$(pwd); git worktree remove "$W"',
        'W=WT; read W; git worktree remove "$W"',
        '(W=WT); git worktree remove "$W"',
        'for W in WT; do git worktree remove "$W"; done',
    ],
)
def test_a_value_the_command_does_not_show_stays_refused(
    handler: DestructiveGitHandler, repo: Path, wt: Path, command: str
) -> None:
    rule, _reason = _deny(handler, _spelled(command, repo, wt), repo)
    assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE


def test_a_repository_the_command_does_not_show_stays_refused(
    handler: DestructiveGitHandler, repo: Path, wt: Path
) -> None:
    rule, _reason = _deny(handler, f'W={wt}; git -C "$R" worktree remove "$W"', repo)
    assert rule == RuleID.GIT_WORKTREE_PRUNE_OTHER_SIDE


def test_work_copied_out_before_the_removal_is_seen(
    handler: DestructiveGitHandler, repo: Path, wt: Path
) -> None:
    (repo / "untracked").mkdir()
    copied = "git -C {0} diff main > untracked/lane.patch && git worktree remove {0}"
    literal = _deny(handler, copied.format(wt), repo)
    named = _deny(DestructiveGitHandler(), f"W={wt}; " + copied.format("$W"), repo)
    assert named[0] == literal[0] == RuleID.GIT_EVACUATE_THEN_DESTROY
