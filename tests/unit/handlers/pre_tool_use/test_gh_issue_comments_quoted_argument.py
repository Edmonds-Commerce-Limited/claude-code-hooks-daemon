"""GitHub #967: a quoted argument that mentions `gh issue view` is not a view.

Also: the blocked label and the guidance must not suggest `--comments` on a
`--json` call, which gh refuses.
"""

from __future__ import annotations

from typing import Any

import pytest

from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.core.hook_result import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.gh_issue_comments import GhIssueCommentsHandler
from claude_code_hooks_daemon.handlers.pre_tool_use.gh_pr_comments import GhPrCommentsHandler


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker() -> Any:
    reset_data_layer()
    yield
    reset_data_layer()


def _bash(command: str) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}}


QUOTED_MENTIONS = [
    "gh issue list --repo o/r --state all --search 'gh issue view comments json' "
    "--limit 8 --json number,state,title",
    'gh issue list --search "gh issue view 5" --json number',
    "gh issue list --search='gh issue view 5' --json number",
]

REAL_VIEWS = [
    "gh issue view 7",
    "gh issue view 7 --repo o/r --json title,body",
    "cd /tmp && gh issue view 7",
    "true; gh issue view 7",
    "gh issue view 7 | cat",
    "echo $(gh issue view 7)",
    "bash -c 'gh issue view 7'",
    "timeout 20 gh issue view 7",
    'eval "gh issue view 7"',
    'echo "$(gh issue view 7)"',
    "/usr/bin/gh issue view 7",
    "FOO=1 timeout 20 gh issue view 7 --repo o/r",
]


class TestQuotedArgumentIsMention:
    @pytest.mark.parametrize("command", QUOTED_MENTIONS)
    def test_quoted_mention_allowed(self, command: str) -> None:
        assert GhIssueCommentsHandler().matches(_bash(command)) is False

    @pytest.mark.parametrize("command", REAL_VIEWS)
    def test_real_view_still_denied(self, command: str) -> None:
        assert GhIssueCommentsHandler().matches(_bash(command)) is True

    def test_json_with_comments_allowed(self) -> None:
        cmd = "gh issue view 7 --json title,body,comments"
        assert GhIssueCommentsHandler().matches(_bash(cmd)) is False

    @pytest.mark.parametrize("command", ["gh pr list --search 'gh pr view 5'"])
    def test_pr_quoted_mention_allowed(self, command: str) -> None:
        assert GhPrCommentsHandler().matches(_bash(command)) is False

    def test_pr_real_view_still_denied(self) -> None:
        assert GhPrCommentsHandler().matches(_bash("timeout 20 gh pr view 7")) is True


class TestGuidanceDoesNotSuggestCommentsWithJson:
    @pytest.mark.parametrize("cls", [GhIssueCommentsHandler, GhPrCommentsHandler])
    def test_label_does_not_name_comments_flag(self, cls: Any) -> None:
        blocked = cls().get_rules()[0].blocked
        assert "--comments" not in blocked
        assert "--json" in blocked

    @pytest.mark.parametrize("cls", [GhIssueCommentsHandler, GhPrCommentsHandler])
    def test_claude_md_does_not_offer_comments_flag_as_allowed(self, cls: Any) -> None:
        text = cls().get_claude_md()
        assert text is not None
        assert "123 --comments`" not in text
        assert "always include --comments" not in text

    def test_deny_message_suggests_json(self) -> None:
        result = GhIssueCommentsHandler().handle(_bash("gh issue view 7"))
        assert result.decision == Decision.DENY
        assert "--json title,body,state,comments" in result.reason
