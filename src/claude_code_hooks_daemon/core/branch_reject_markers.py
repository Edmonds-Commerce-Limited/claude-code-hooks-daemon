"""The branch-reject review markers, apart from the large ``branch_reject`` module.

Handler discovery imports every handler on the daemon's start path. The handlers that
only need to recognise a review dispatch (its agent type, its prompt marker) import
these few names, and load ``branch_reject`` itself when they first act on one.
``branch_reject`` imports and re-exports these names, so there is one definition.
"""

from __future__ import annotations

import re

#: The shipped reviewer agent a vote-2 (defender) prompt must be dispatched to.
REVIEWER_AGENT_TYPE = "hooks-daemon-branch-reject-reviewer"

#: The shipped decider agent a vote-3 prompt must be dispatched to (Plan 00637 D4).
DECIDER_AGENT_TYPE = "hooks-daemon-branch-reject-decider"

#: Every agent type a review prompt may be dispatched to; which one is the request's.
REVIEW_AGENT_TYPES = frozenset({REVIEWER_AGENT_TYPE, DECIDER_AGENT_TYPE})

#: The first line of every review prompt is this marker followed by the nonce.
PROMPT_MARKER = "[branch-reject review] nonce "

#: The second line of a prompt composed with a store names the absolute path of the
#: state store its request was written to (#895), so a vote requested in one repository
#: and dispatched from a session in another reaches the requesting store.
STORE_MARKER = "[branch-reject review] store "

_PROMPT_FIRST_LINE = re.compile(re.escape(PROMPT_MARKER) + r"([0-9a-f]{32})")


def prompt_nonce(prompt: str) -> str | None:
    """The nonce of a well-formed review prompt's first line, else None."""
    match = _PROMPT_FIRST_LINE.fullmatch(prompt.split("\n", 1)[0])
    return match.group(1) if match else None


def is_reviewer_dispatch(subagent_type: str, prompt: str) -> bool:
    """Whether a dispatch is the gate's business: a review agent type, or a review prompt.

    Cheap and store-free, so a damaged store never blocks an unrelated dispatch.
    """
    return subagent_type in REVIEW_AGENT_TYPES or prompt.startswith(PROMPT_MARKER)
