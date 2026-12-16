"""The GitHub routes that delete a remote branch are refused and name the leased command.

`gh api -X DELETE repos/<o>/<r>/git/refs/heads/<b>` and `gh pr close|merge <n> --delete-branch`
delete a branch on the remote exactly as a push does, so they get the same verdict: refused,
pointing at `hooks-daemon delete-branch --remote-only`. Commands that delete no remote branch
are left alone.
"""

from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler

_ROUTE = "delete-branch --remote-only"
_REF = "repos/acme/widgets/git/refs/heads/merged"


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker() -> Any:
    reset_data_layer()
    yield
    reset_data_layer()


def _input(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


@pytest.mark.parametrize(
    "command",
    [
        f"gh api -X DELETE {_REF}",
        f"gh api --method DELETE {_REF}",
        f"gh api --method=DELETE {_REF}",
        f"gh api -XDELETE {_REF}",
        f"gh api -X delete {_REF}",
        f"gh api -X DELETE /{_REF}",
        f"gh api -X DELETE https://api.github.com/{_REF}",
        f"gh api --hostname github.com -X DELETE {_REF}",
        f"GH_TOKEN=x gh api -X DELETE {_REF}",
        f"GH_REPO=other/elsewhere gh api -X DELETE {_REF}",
        f"env GH_REPO=other/elsewhere gh api -X DELETE {_REF}",
        f"gh api -X DELETE {_REF} && gh api -X DELETE {_REF}2",
        "gh api -X DELETE repos/{owner}/{repo}/git/refs/heads/merged",
        "gh api graphql -f query='mutation { deleteRef(input: {refId: \"x\"}) { __typename } }'",
        "gh api graphql -F query=@/nonexistent/q.graphql",
    ],
)
def test_an_api_ref_delete_is_refused_with_the_route(tmp_path: Path, command: str) -> None:
    handler = DestructiveGitHandler()
    hook_input = _input(command, tmp_path)
    assert handler.matches(hook_input) is True
    result = handler.handle(hook_input)
    assert result.decision == "deny"
    assert result.rule == RuleID.GIT_PUSH_DELETE_REMOTE
    assert _ROUTE in (result.reason or "")


@pytest.mark.parametrize(
    "command",
    [
        "gh pr close 12 --delete-branch",
        "gh pr close 12 -d",
        "gh pr close -d 12",
        "gh pr close feature-x -d",
        "gh pr close 12 --comment done -d",
        "gh pr close 12 --repo acme/widgets --delete-branch",
        "gh -R acme/widgets pr close 12 --delete-branch",
        "GH_TOKEN=x gh pr close 12 --delete-branch",
        "GH_REPO=other/elsewhere gh pr close 12 --delete-branch",
        "env -C /tmp gh pr close 12 --delete-branch",
        "gh pr merge 12 --delete-branch",
        "gh pr merge 12 --squash --delete-branch",
        "gh pr merge 12 --rebase --delete-branch",
        "gh pr merge 12 --merge -d --auto",
        "gh pr merge 12 -sd -R acme/widgets",
        "gh pr merge 12 -t subject -b body --delete-branch",
    ],
)
def test_a_pr_delete_branch_is_refused_with_the_route(tmp_path: Path, command: str) -> None:
    handler = DestructiveGitHandler()
    hook_input = _input(command, tmp_path)
    assert handler.matches(hook_input) is True
    result = handler.handle(hook_input)
    assert result.decision == "deny"
    assert _ROUTE in (result.reason or "")


@pytest.mark.parametrize(
    "command",
    [
        "gh api repos/acme/widgets/pulls",
        "gh pr create -d",
        "gh pr close 12",
        "gh pr merge 12 --squash",
        "gh pr merge 12 --squash -R github.com/acme/widgets",
        "gh pr view 12 --json headRefName",
        "gh pr list",
        "gh pr merge 12",
    ],
)
def test_commands_that_delete_no_remote_branch_are_not_ours(tmp_path: Path, command: str) -> None:
    assert DestructiveGitHandler().matches(_input(command, tmp_path)) is False


@pytest.mark.parametrize(
    "command",
    [
        "gh api repos/acme/widgets/git/refs/heads/unmerged",
        "gh api -X DELETE repos/acme/widgets/issues/1/labels/bug",
        "git commit -m 'refuse gh pr close 5 -d unless canonical'",
    ],
)
def test_plain_api_calls_and_inert_message_text_are_not_ours(tmp_path: Path, command: str) -> None:
    hook_input = _input(command, tmp_path)
    handler = DestructiveGitHandler()
    assert not handler.matches(hook_input) or handler.handle(hook_input).decision == "allow"


@pytest.mark.parametrize(
    "command",
    [
        f"echo gh api -X DELETE {_REF}",
        "gh pr close 12 --comment 'no --delete-branch here'",
    ],
)
def test_a_gh_command_carrying_a_trigger_token_is_judged_as_a_whole(
    tmp_path: Path, command: str
) -> None:
    """Accepted over-refusal: a trigger token next to a `gh` token is judged, whatever it means."""
    handler = DestructiveGitHandler()
    hook_input = _input(command, tmp_path)
    assert handler.matches(hook_input) is True
    assert handler.handle(hook_input).decision == "deny"


def test_a_graphql_read_is_not_ours(tmp_path: Path) -> None:
    command = "gh api graphql -f query='query { viewer { login } }'"
    assert DestructiveGitHandler().matches(_input(command, tmp_path)) is False
