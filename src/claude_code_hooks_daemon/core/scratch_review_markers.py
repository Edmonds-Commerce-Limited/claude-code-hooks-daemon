"""The scratch-sweep review markers, apart from the ``scratch_review`` core (issue #608).

Handler discovery imports every handler on the daemon's start path; a handler that
only needs to recognise a scratch review dispatch imports these few names and loads
``scratch_review`` itself when it first acts on one.
"""

from __future__ import annotations

import re
from typing import Final

from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs

#: The shipped reviewer agent a scratch review prompt must be dispatched to.
REVIEWER_AGENT_TYPE: Final[str] = "hooks-daemon-scratch-sweep-reviewer"

#: The first line of every scratch review prompt is this marker followed by the nonce.
PROMPT_MARKER: Final[str] = "[scratch-sweep review] nonce "

_PROMPT_FIRST_LINE: Final[re.Pattern[str]] = re.compile(
    re.escape(PROMPT_MARKER) + r"([0-9a-f]{32})"
)


def prompt_nonce(prompt: str) -> str | None:
    """The nonce of a well-formed scratch review prompt's first line, else None."""
    match = _PROMPT_FIRST_LINE.fullmatch(prompt.split("\n", 1)[0])
    return match.group(1) if match else None


def reviewed_route_advice() -> str:
    """The reviewed clearing route as one sentence, for advice shown over the block cap.

    ``scratch-sweep --apply`` waits for a human at a terminal; this route does not.
    """
    request = daemon_cli_command_for_docs("scratch-sweep", "request")
    apply = daemon_cli_command_for_docs("scratch-sweep", "apply", "--reviewed")
    return (
        "With no human at a terminal, clear in-TTL entries through the reviewed route: "
        f'`{request} <entry...> --reason "<why>"`, dispatch the prompt it prints to the '
        f"{REVIEWER_AGENT_TYPE} agent, then `{apply} <request-id>` archives, restorably, "
        "only the entries the reviewer approved."
    )


def worktree_route_advice() -> str:
    """The agent command that clears detached worktrees and nested clones (issue #608 step 4).

    It removes each proven one and prints the reviewed-route request for the rest, so no
    step of it waits for a human.
    """
    route = daemon_cli_command_for_docs("scratch-sweep", "worktrees", "--apply")
    return (
        f"run `{route}` (an agent step: it removes each detached worktree proven safe and "
        "prints the reviewed-route request that archives the rest restorably)"
    )


def is_scratch_review_dispatch(subagent_type: str, prompt: str) -> bool:
    """Whether a dispatch is a scratch review: the reviewer type, or a review prompt."""
    return subagent_type == REVIEWER_AGENT_TYPE or prompt.startswith(PROMPT_MARKER)
