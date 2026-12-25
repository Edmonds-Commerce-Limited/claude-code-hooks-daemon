"""The fields the daemon and its transport add to a hook input (GitHub #986).

Claude Code never sent them. They are read from the connecting process, so a payload capture
or a debug log that somebody shares would carry that session's PATH, host name and seat.
"""

from __future__ import annotations

from typing import Any, Final

from claude_code_hooks_daemon.constants import HookInputField

STAMPED_FIELDS: Final[frozenset[str]] = frozenset(
    {
        HookInputField.SESSION_HOSTNAME,
        HookInputField.SESSION_PATH,
        HookInputField.PEER_PID,
        HookInputField.RAW_TEXT,
        HookInputField.TEAMCHAT_RUNTIME,
        HookInputField.TEAMCHAT_KIT,
        HookInputField.TERMINAL_COLUMNS,
        HookInputField.TERMINAL_LINES,
    }
)


def as_sent(hook_input: dict[str, Any]) -> dict[str, Any]:
    """A copy of ``hook_input`` with only what Claude Code sent."""
    return {name: value for name, value in hook_input.items() if name not in STAMPED_FIELDS}
