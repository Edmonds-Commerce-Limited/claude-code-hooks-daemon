"""Plan 00672 case 5 (GitHub #737): a ``gh`` title that quotes a git command is data.

``gh issue create --repo <repo> --title "<a title that quotes an amending commit>"
--body-file <file>`` publishes the title as text; ``gh`` never runs git. Today it is
denied under R-GIT-COMMIT-AMEND as if an amending commit were run. The same words in
a ``--body-file`` are not judged, and the message-value exemptions for ``git commit -m``
and ``gh`` bodies show the intended rule: a quoted value that a non-executing command
publishes is not a command. Each title shape is ALLOWED; a real amending commit in the
same command is still denied.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler

_AMEND = "git commit --" + "amend"
_REPO = "--repo owner/name"
_RULE = "R-GIT-COMMIT-AMEND"

_TITLES = {
    "issue-create-double-quoted": f'gh issue create {_REPO} --title "Guard denies {_AMEND} in a title" --body-file b.md',
    "issue-create-single-quoted": f"gh issue create {_REPO} --title 'Guard denies {_AMEND} in a title' --body-file b.md",
    "issue-create-short-flag": f'gh issue create {_REPO} -t "Guard denies {_AMEND} in a title" -F b.md',
    "pr-create": f'gh pr create --title "Guard denies {_AMEND} in a title" --body-file b.md',
    "issue-edit": f'gh issue edit 12 {_REPO} --title "Guard denies {_AMEND} in a title"',
}

#: Shapes of the field report: ``gh`` behind a wrapper (``timeout``, which the field
#: seats use), and a title fed from a variable.
_WRAPPED_TITLES = {
    "behind-timeout": f'timeout 30 gh issue create {_REPO} --title "Guard denies {_AMEND}" --body-file b.md',
    "behind-env": f'env GH_PAGER= gh issue create {_REPO} --title "Guard denies {_AMEND}" --body-file b.md',
    "title-held-in-a-variable": (
        f'T="Guard denies {_AMEND}"; gh issue create {_REPO} --title "$T" --body-file b.md'
    ),
}


def _decision(command: str, cwd: Path) -> tuple[Decision, str]:
    handler = DestructiveGitHandler()
    payload: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd),
    }
    if not handler.matches(payload):
        return Decision.ALLOW, ""
    result = handler.handle(payload)
    return result.decision, result.reason or ""


class TestAGhTitleIsPublishedTextNotACommand:
    @pytest.mark.parametrize("command", _TITLES.values(), ids=_TITLES.keys())
    def test_it_is_allowed(self, command: str, tmp_path: Path) -> None:
        """A title is allowed when `gh` starts its own segment."""
        decision, reason = _decision(command, tmp_path)
        assert decision == Decision.ALLOW, reason

    @pytest.mark.parametrize("command", _WRAPPED_TITLES.values(), ids=_WRAPPED_TITLES.keys())
    def test_a_wrapped_or_variable_fed_title_is_allowed(self, command: str, tmp_path: Path) -> None:
        """The words are published by `gh`, which never runs them."""
        decision, reason = _decision(command, tmp_path)
        assert decision == Decision.ALLOW, reason

    def test_the_same_words_in_a_body_file_are_not_judged(self, tmp_path: Path) -> None:
        """The body route the title route must match."""
        command = (
            f'printf "%s" "{_AMEND}" > b.md && gh issue create {_REPO} --title t --body-file b.md'
        )
        decision, reason = _decision(command, tmp_path)
        assert decision == Decision.ALLOW, reason


class TestARealAmendIsStillDenied:
    """Inverse safety."""

    def test_a_real_amend_alone_is_denied(self, tmp_path: Path) -> None:
        decision, reason = _decision(_AMEND, tmp_path)
        assert decision == Decision.DENY, reason
        assert _RULE in reason, reason

    @pytest.mark.parametrize(
        "command", [*_TITLES.values(), *_WRAPPED_TITLES.values()], ids=[*_TITLES, *_WRAPPED_TITLES]
    )
    def test_a_real_amend_beside_the_title_is_denied(self, command: str, tmp_path: Path) -> None:
        decision, reason = _decision(f"{command} && {_AMEND} --no-edit", tmp_path)
        assert decision == Decision.DENY, reason
        assert _RULE in reason, reason

    def test_a_title_in_a_variable_whose_command_feeds_a_shell_is_denied(
        self, tmp_path: Path
    ) -> None:
        publish = f'T="{_AMEND}"; gh issue create {_REPO} --title "$T" --body-file b.md'
        decision, reason = _decision(f"{publish} | bash", tmp_path)
        assert decision == Decision.DENY, reason
        assert _RULE in reason, reason
        decision, reason = _decision(f"{publish} 2>&1 | tail -1", tmp_path)
        assert decision == Decision.ALLOW, reason

    def test_a_real_amend_before_the_title_is_denied(self, tmp_path: Path) -> None:
        command = f'{_AMEND} --no-edit; gh issue create {_REPO} --title "t" --body-file b.md'
        decision, reason = _decision(command, tmp_path)
        assert decision == Decision.DENY, reason
