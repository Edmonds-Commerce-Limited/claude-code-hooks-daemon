"""The scratch-sweep review markers, apart from the ``scratch_review`` core (issue #608).

Handler discovery imports every handler on the daemon's start path; a handler that
only needs to recognise a scratch review dispatch imports these few names and loads
``scratch_review`` itself when it first acts on one.
"""

from __future__ import annotations

import re
from typing import Final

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


def is_scratch_review_dispatch(subagent_type: str, prompt: str) -> bool:
    """Whether a dispatch is a scratch review: the reviewer type, or a review prompt."""
    return subagent_type == REVIEWER_AGENT_TYPE or prompt.startswith(PROMPT_MARKER)
