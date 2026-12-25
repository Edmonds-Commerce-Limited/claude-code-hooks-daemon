"""A checkout that names nothing restores nothing, whatever ran before it (GitHub #1074).

`git checkout --detach` after another checkout was refused, because the first one may change
what the second one's operand means. With no operand there is nothing to misread. A checkout
that does name something after another one stays refused, and the reason says what is wrong.
"""

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_destructive_git_checkout_detach import (
    _git,
    _verdict,
    handler,
    worktree,
)

from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler

__all__ = ["handler", "worktree"]


@pytest.fixture
def repo(worktree: Path) -> Path:
    main = worktree.parent / "main"
    _git(main, "branch", "feature", "main~1")
    return main


def _reason(judge: DestructiveGitHandler, command: str, cwd: Path) -> str:
    result = judge.handle(
        {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}
    )
    return result.reason or ""


@pytest.mark.parametrize(
    "command",
    [
        "git checkout -q feature; git checkout -q --detach",
        "git checkout -q feature && git checkout --detach",
        "git -C {repo} checkout -q feature; git -C {repo} checkout -q --detach",
        "git checkout -q --detach && git checkout -q --detach",
        "touch f.txt; git checkout -q --detach",
        "git checkout -q --detach; git checkout -q feature",
    ],
)
def test_a_checkout_with_no_operand_is_allowed_after_another(
    handler: DestructiveGitHandler, repo: Path, command: str
) -> None:
    assert _verdict(handler, command.format(repo=repo), repo) == (Decision.ALLOW, "")


@pytest.mark.parametrize(
    "command",
    [
        "git checkout -q --detach; git checkout -q feature~1",
        "git checkout -q feature; git checkout f.txt",
        "git checkout -q feature; git checkout --detach; git checkout -- f.txt",
        "echo f.txt | xargs git checkout --detach",
    ],
)
def test_one_that_names_something_after_another_is_refused(
    handler: DestructiveGitHandler, repo: Path, command: str
) -> None:
    assert _verdict(handler, command, repo) == (Decision.DENY, RuleID.GIT_CHECKOUT_DISCARD)


def test_a_missing_directory_is_the_reason_given(
    handler: DestructiveGitHandler, repo: Path
) -> None:
    command = "git -C absent checkout -q feature && git log -1"
    assert _verdict(handler, command, repo) == (Decision.DENY, RuleID.GIT_CHECKOUT_DISCARD)
    reason = _reason(handler, command, repo)
    assert "the directory git runs in is not a directory" in reason
    assert "more than the one" not in reason
