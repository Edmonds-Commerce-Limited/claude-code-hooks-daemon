"""The check for a call a guard could not judge: allowed, with a warning that says why.

The warning never claims that a protected path was mentioned, and never reads as a deny.
"""

from __future__ import annotations

from typing import Any, Protocol

from claude_code_hooks_daemon.core import Decision, GatingResult

_WARNING = "could NOT fully judge"
_DENY_HEADING = "mentions a protected path"


class _Guard(Protocol):
    def matches(self, hook_input: dict[str, Any]) -> bool: ...

    def handle(self, hook_input: dict[str, Any]) -> GatingResult: ...


def warning_for(guard: _Guard, hook_input: dict[str, Any]) -> str:
    """The warning ``guard`` gives for a call it could not judge; fails on any other verdict."""
    assert guard.matches(hook_input), "the call passed without a warning"
    result = guard.handle(hook_input)
    said = "\n".join([result.reason or "", result.guidance or "", *(result.context or [])])
    assert result.decision == Decision.ALLOW, said
    assert _WARNING in said, said
    assert _DENY_HEADING not in said, said
    return said
