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
from claude_code_hooks_daemon.utils.gh_view_comments import _inside_quoted_word


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker() -> Any:
    reset_data_layer()
    yield
    reset_data_layer()


def _bash(command: str) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}}


QUOTED_MENTIONS = [
    "gh {n} list --repo o/r --state all --search 'gh {n} view comments json' "
    "--limit 8 --json number,state,title",
    'gh {n} list --search "gh {n} view 5" --json number',
    "gh {n} list --search='gh {n} view 5' --json number",
    "bash script.sh 'gh {n} view 5'",
    "bash -c 'echo hi' 'gh {n} view 5'",
    "git commit -m 'gh {n} view 5 needs --json' -- notes.md",
    "grep -rn 'gh {n} view' docs",
    "echo 'try gh {n} view 5 --json body,comments' | cat",
    "grep -rn 'gh {n} view' docs | sort",
    # #1013: a here-string is data for the command it feeds, like a quoted argument.
    "teamchat reply x <<< 'see gh {n} view 701 --json title. thanks'",
    'teamchat reply x <<< "see gh {n} view 701 --json title. thanks"',
]

REAL_VIEWS = [
    "gh {n} view 7",
    # #1013: a here-string fed to a shell is still run.
    "bash <<< 'gh {n} view 7'",
    "teamchat reply x <<< 'y'; bash <<< 'gh {n} view 7'",
    "source /dev/stdin <<< 'gh {n} view 7'",
    "setsid bash <<< 'gh {n} view 7'",
    "busybox sh <<< 'gh {n} view 7'",
    "gh {n} view 7 --repo o/r --json title,body",
    "cd /tmp && gh {n} view 7",
    "true; gh {n} view 7",
    "gh {n} view 7 | cat",
    "echo $(gh {n} view 7)",
    "bash -c 'gh {n} view 7'",
    "timeout 20 gh {n} view 7",
    'eval "gh {n} view 7"',
    'echo "$(gh {n} view 7)"',
    "/usr/bin/gh {n} view 7",
    "FOO=1 timeout 20 gh {n} view 7 --repo o/r",
    "bash -c -e 'gh {n} view 7'",
    "sh -e -c 'gh {n} view 7'",
    "bash -xc 'gh {n} view 7'",
    "bash -o pipefail -c 'gh {n} view 7'",
    "bash -ec 'gh {n} view 7'",
    "zsh -c -- 'gh {n} view 7'",
    "/bin/dash -c 'gh {n} view 7'",
    # A bundled option ending in `o` takes the next word as its value (the safety prelude).
    "bash -euo pipefail -c 'gh {n} view 7'",
    "bash -eo pipefail -c 'gh {n} view 7'",
    "bash -euxo pipefail -c 'gh {n} view 7'",
    "sudo bash -euo pipefail -c 'gh {n} view 7'",
    # A program that runs a string as a command.
    "ssh host 'gh {n} view 7'",
    "su -c 'gh {n} view 7' someone",
    "watch 'gh {n} view 7'",
    "runuser -u someone -- sh -c 'gh {n} view 7'",
    "flock /tmp/lock -c 'gh {n} view 7'",
    "xargs -I{{}} sh -c 'gh {n} view {{}}'",
    # A quoted word fed to a shell on stdin, or by a here-string.
    "echo 'gh {n} view 7' | bash",
    "printf 'gh {n} view 7' | sh",
    "echo 'gh {n} view 7' | sudo bash",
    "bash <<< 'gh {n} view 7'",
    # sudo -s, fish, and interpreters whose code string can run a command.
    "sudo -s 'gh {n} view 7'",
    "sudo -u bob -s 'gh {n} view 7'",
    "fish -c 'gh {n} view 7'",
    "python3 -c \"run('gh {n} view 7')\"",
    "perl -e 'qx(gh {n} view 7)'",
    "node -e 'spawnSync(\"gh {n} view 7\")'",
    "awk 'BEGIN{{cmd=\"gh {n} view 7\"; cmd | getline}}'",
]

HANDLERS = [("issue", GhIssueCommentsHandler), ("pr", GhPrCommentsHandler)]


class TestQuotedArgumentIsMention:
    @pytest.mark.parametrize("noun,cls", HANDLERS)
    @pytest.mark.parametrize("command", QUOTED_MENTIONS)
    def test_quoted_mention_allowed(self, noun: str, cls: Any, command: str) -> None:
        assert cls().matches(_bash(command.format(n=noun))) is False

    @pytest.mark.parametrize("noun,cls", HANDLERS)
    @pytest.mark.parametrize("command", REAL_VIEWS)
    def test_real_view_still_denied(self, noun: str, cls: Any, command: str) -> None:
        assert cls().matches(_bash(command.format(n=noun))) is True

    @pytest.mark.parametrize("noun,cls", HANDLERS)
    def test_json_with_comments_allowed(self, noun: str, cls: Any) -> None:
        cmd = f"gh {noun} view 7 --json title,body,comments"
        assert cls().matches(_bash(cmd)) is False


class TestInsideQuotedWord:
    @pytest.mark.parametrize(
        "segment",
        [
            "gh issue list --search 'gh issue view x'",
            'gh issue list --search "gh issue view x"',
            "bash script.sh 'gh issue view x'",
            "bash -- -c 'gh issue view x'",
        ],
    )
    def test_text(self, segment: str) -> None:
        assert _inside_quoted_word(segment, segment.index("gh issue view")) is True

    @pytest.mark.parametrize(
        "segment",
        [
            "gh issue view x",
            "echo $(gh issue view x)",
            "echo '$(gh issue view x)'",
            "/usr/bin/gh issue view x",
            "eval 'gh issue view x'",
            "bash -c 'gh issue view x'",
            "bash -c -e 'gh issue view x'",
            "sh -e -c 'gh issue view x'",
            "bash -xc 'gh issue view x'",
            "bash -o pipefail -c 'gh issue view x'",
            "timeout 5 bash -euc 'gh issue view x'",
        ],
    )
    def test_code(self, segment: str) -> None:
        assert _inside_quoted_word(segment, segment.index("gh issue view")) is False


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
        # Every mention of the flag must sit in a sentence that warns against it.
        for line in text.splitlines():
            if "--comments" not in line:
                continue
            assert "**Allowed**" not in line, line
            assert "**Blocked**" not in line or "--comments" not in line.split("**Blocked**")[1]
            assert "alone omits the body" in line or "refuses" in line, line
        assert "always include" not in text

    def test_deny_message_suggests_json(self) -> None:
        result = GhIssueCommentsHandler().handle(_bash("gh issue view 7"))
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert "--json title,body,state,comments" in result.reason
