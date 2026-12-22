"""Declared causes of a fail-closed deny, recorded in ``verdicts.jsonl`` (GitHub #999).

A deny on a fail-closed route says why in its reason, which reaches only the agent
and the in-memory log buffer. The verdict log keeps metadata only, never payloads,
so the cause it records is one of these fixed labels, never a message.
"""

from __future__ import annotations

from enum import StrEnum


class DenyCause(StrEnum):
    """Why a guard denied: a fail-closed route, or the finding of a guard that names every deny.

    A guard that declares a cause on each of its denies (GitHub #1037) uses
    ``ARTEFACT_REACHED`` for a positive finding, so a deny line with no cause
    is never one of its own.
    """

    #: A SAFETY+BLOCKING handler raised; the chain denied in its place.
    HANDLER_EXCEPTION = "handler-exception"
    #: The chain deadline or the dispatch ran out (or had no room) before the call was judged.
    NOT_JUDGED_IN_TIME = "not-judged-in-time"
    #: The input passed the SAFETY evaluation size limit, so no guard read it.
    INPUT_TOO_LARGE = "input-too-large"
    #: The input's size could not be measured against that limit, so no guard read it.
    INPUT_SIZE_UNMEASURED = "input-size-unmeasured"
    #: Where the command's words lead could not be worked out (a resolution failure).
    WORD_PLACEMENT_UNRESOLVED = "word-placement-unresolved"
    #: A link-following read stopped for a reason other than time or size (GitHub #998).
    LINK_WALK_FAILED_CLOSED = "link-walk-failed-closed"
    #: A give-up deny whose route the guard does not classify (a newer route).
    GIVE_UP_UNCLASSIFIED = "give-up-unclassified"
    #: The call was judged and reaches a protected artefact: a positive finding.
    ARTEFACT_REACHED = "artefact-reached"


__all__ = ["DenyCause"]
