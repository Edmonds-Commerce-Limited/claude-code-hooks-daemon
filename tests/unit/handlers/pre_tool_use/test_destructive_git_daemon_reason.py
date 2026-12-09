"""destructive_git reads a `hooks-daemon --reason` value as prose (GitHub #546).

`bin/hooks-daemon branch-park <name> --reason '<text>'` hands the reason to the
daemon CLI as one line of prose: no daemon subcommand runs it. A reason that
merely MENTIONS a forced branch delete was denied under R-GIT-BRANCH-FORCE-DELETE,
and the force-removal judgement then failed closed because no real delete could
be read. The same text through `echo` was allowed.

A reason bash would SUBSTITUTE is not prose, and a real delete chained after the
daemon call is still a delete: both stay denied.
"""

from typing import Any

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import (
    DestructiveGitHandler,
)
from claude_code_hooks_daemon.utils.command_position import command_position_view

# Assembled rather than written literally, so the file does not carry the shape itself.
_FORCE_DELETE = "git branch " + "-D"
_PROSE = f"was going to {_FORCE_DELETE} this but parked it instead"


@pytest.fixture
def handler() -> DestructiveGitHandler:
    return DestructiveGitHandler()


def _input(command: str) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}}


class TestDaemonReasonIsProse:
    """A literal `--reason` value of the daemon CLI is data."""

    @pytest.mark.parametrize(
        "command",
        [
            f"bin/hooks-daemon branch-park example-branch --reason '{_PROSE}'",
            f'bin/hooks-daemon branch-park example-branch --reason "{_PROSE}"',
            f"bin/hooks-daemon branch-park example-branch --reason='{_PROSE}'",
            f"hooks-daemon branch-keep example-branch --reason '{_PROSE}'",
            f"/abs/bin/hooks-daemon scratch keep a1 --reason '{_PROSE}' --hours 4",
        ],
    )
    def test_reason_mentioning_a_forced_delete_is_allowed(
        self, handler: DestructiveGitHandler, command: str
    ) -> None:
        assert handler.matches(_input(command)) is False

    def test_the_view_blanks_only_the_reason_value(self) -> None:
        view = command_position_view(
            f"bin/hooks-daemon branch-park example-branch --reason '{_PROSE}'"
        )
        assert _FORCE_DELETE not in view
        assert "example-branch" in view
        assert "--reason" in view


class TestWhatStillRuns:
    """Narrowing must not open a route to a real delete."""

    def test_a_substituting_reason_is_still_judged(self, handler: DestructiveGitHandler) -> None:
        command = f'bin/hooks-daemon branch-park b --reason "$({_FORCE_DELETE} other)"'
        assert handler.matches(_input(command)) is True

    def test_a_delete_chained_after_the_daemon_call_is_still_judged(
        self, handler: DestructiveGitHandler
    ) -> None:
        command = f"bin/hooks-daemon branch-park b --reason 'parked' && {_FORCE_DELETE} other"
        assert handler.matches(_input(command)) is True

    @pytest.mark.parametrize(
        "command",
        [
            f"bin/hooks-daemon branch-park b --reason <({_FORCE_DELETE} other)",
            f"bin/hooks-daemon branch-park b --reason=<({_FORCE_DELETE} other)",
            f"bin/hooks-daemon branch-park b --reason >({_FORCE_DELETE} other)",
            f"bin/hooks-daemon branch-park b --reason=>({_FORCE_DELETE} other)",
            f"bin/hooks-daemon branch-park b --reason x<({_FORCE_DELETE} other)",
        ],
    )
    def test_a_process_substituted_reason_is_still_judged(
        self, handler: DestructiveGitHandler, command: str
    ) -> None:
        """Bash runs a `<(...)` or `>(...)` word, so it is not prose to blank."""
        assert handler.matches(_input(command)) is True

    @pytest.mark.parametrize(
        "command",
        [
            f"gh pr create --title t --body <({_FORCE_DELETE} other)",
            f"gh pr create --title t --body=<({_FORCE_DELETE} other)",
            f"gh issue comment 5 --body >({_FORCE_DELETE} other)",
        ],
    )
    def test_a_process_substituted_gh_body_is_still_judged(
        self, handler: DestructiveGitHandler, command: str
    ) -> None:
        """The gh prose narrowing shares the blanker, so it shares the fix."""
        assert handler.matches(_input(command)) is True

    def test_another_command_named_like_a_flag_value_keeps_its_arguments(self) -> None:
        """Only the daemon CLI's reason is prose; `ssh host --reason ...` is not read so."""
        command = f"ssh host --reason '{_PROSE}'"
        assert _FORCE_DELETE in command_position_view(command)
