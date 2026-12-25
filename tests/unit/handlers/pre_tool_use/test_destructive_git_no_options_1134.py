"""GitHub #1134: a git command with no options is judged, it does not crash the guard.

The reader that decides whether a here-document is a commit message pairs each option
with the one after it; ``git commit`` and ``git tag`` with none left it nothing to pair.
"""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import (
    DestructiveGitHandler,
)


def _matches(command: str) -> bool:
    return DestructiveGitHandler().matches(
        {"tool_name": "Bash", "tool_input": {"command": command}}
    )


@pytest.mark.parametrize("subcommand", ["commit", "tag", "commit -q"])
def test_text_on_stdin_is_judged(subcommand: str) -> None:
    assert _matches(f"git {subcommand} <<'EOT'\nsome text\nEOT\n") is False


@pytest.mark.parametrize("subcommand", ["commit", "tag"])
def test_a_destructive_command_after_it_is_denied(subcommand: str) -> None:
    command = f"git {subcommand} <<'EOT'\nsome text\nEOT\ngit reset --" + "hard"
    assert _matches(command) is True
