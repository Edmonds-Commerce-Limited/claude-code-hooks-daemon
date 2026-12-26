"""``git checkout --detach`` without a force option is allowed wherever it stands (#1074).

That git loses nothing by it is proven in ``test_destructive_git_detach_loses_nothing.py``.
"""

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use import test_destructive_git_detach_loses_nothing as proof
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

repo = proof.repo


@pytest.fixture(params=["clean", "changed", "staged"])
def tree(request: pytest.FixtureRequest, worktree: Path) -> Path:
    if request.param != "clean":
        (worktree / "f.txt").write_text("my unsaved work\n")
    if request.param == "staged":
        _git(worktree, "add", "f.txt")
    return worktree


@pytest.mark.parametrize(
    "command",
    [
        "git checkout --detach main",
        "git checkout -q --detach main",
        "git checkout main --detach",
        "git checkout --detach main f.txt",
        "git fetch -q origin && git checkout --detach origin/main",
        "git fetch -q origin; git checkout -q --detach FETCH_HEAD; make",
        "git checkout --detach $c",
        'git checkout -q --detach "$c" && make',
        'git -C "$d" checkout -q --detach main',
        "git -C {tree} checkout -q --detach main; git -C {tree} log -1",
        'cd "$d" && git checkout --detach main',
        "make; git checkout --detach main | cat",
    ],
)
def test_a_checkout_that_only_detaches_is_allowed(
    handler: DestructiveGitHandler, tree: Path, command: str
) -> None:
    assert _verdict(handler, command.format(tree=tree), tree) == (Decision.ALLOW, "")


@pytest.mark.parametrize(
    "command",
    [
        "git checkout -f --detach main",
        "git checkout --detach --force main",
        "git checkout --detach --forc main",
        "git checkout -qf --detach main",
        "git checkout --detach --merge main",
        "git checkout --detach --recurse-submodules main",
        "git checkout --detach -- f.txt",
        "git checkout main",
        "git checkout main -- f.txt",
        "git checkout --detach main; git checkout f.txt",
        "git checkout --detach main && git checkout -- f.txt",
        "echo -f | xargs git checkout --detach",
    ],
)
def test_any_other_checkout_is_judged_as_before(
    handler: DestructiveGitHandler, worktree: Path, command: str
) -> None:
    (worktree / "f.txt").write_text("my unsaved work\n")
    decision, rule = _verdict(handler, command, worktree)
    assert decision == Decision.DENY
    assert rule in {RuleID.GIT_CHECKOUT_DISCARD, RuleID.GIT_CHECKOUT_FORCE}


@pytest.mark.parametrize(
    "command",
    [
        "git checkout --detach",
        "git checkout --detach HEAD",
        "git checkout -q --detach old",
        "git -C {repo} checkout --detach HEAD",
        "git status --short; git checkout --detach HEAD && make",
    ],
)
@pytest.mark.parametrize("operation", ["merge", "cherry-pick", "revert", "rebase"])
def test_a_detach_during_an_operation_is_refused(
    handler: DestructiveGitHandler, repo: Path, operation: str, command: str
) -> None:
    proof.stopped_operation(repo, operation)
    command = command.format(repo=repo)
    assert _verdict(handler, command, repo) == (Decision.DENY, RuleID.GIT_CHECKOUT_DISCARD)
    event = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(repo)}
    reason = handler.handle(event).reason or ""
    assert f"a {operation} is in progress" in reason
    assert "in a call of its own" in reason
    assert f"`git {operation} --continue`" in reason
    assert f"`git {operation} --abort`" in reason


def test_a_detach_in_a_folder_only_the_shell_knows_is_allowed(
    handler: DestructiveGitHandler, repo: Path
) -> None:
    proof.stopped_operation(repo, "merge")
    command = 'git -C "$d" checkout --detach main'
    assert _verdict(handler, command, repo) == (Decision.ALLOW, "")
