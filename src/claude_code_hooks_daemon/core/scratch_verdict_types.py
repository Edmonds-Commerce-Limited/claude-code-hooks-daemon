"""The scratch verdict vocabulary: what an entry is judged to be, without the judging.

``core.scratch_verdict`` holds the rungs that decide a verdict and pulls in the walk,
the repository and the reference readers to do it. A handler that only names a
verdict, or the keep marker, must not load all of that when the daemon starts, so the
values they share live here and ``scratch_verdict`` re-exports the same objects.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass

from claude_code_hooks_daemon.core.scratch_walk import Node

#: A node of this name, of any kind, at the top of an entry or session directory
#: pins it for ever (R15; ``scratch_verdict.marker_keeps``).
KEEP_MARKER = ".scratch-keep"


class Verdict(enum.Enum):
    """The fate an entry is judged to have."""

    LIVE = "LIVE"
    STUCK = "STUCK"
    KEPT = "KEPT"
    PROTECTED = "PROTECTED"
    REFERENCED = "REFERENCED"
    DISPOSABLE = "DISPOSABLE"
    UNCERTAIN = "UNCERTAIN"


class Proof(enum.Enum):
    """A proof of no value that needs no git."""

    P1 = "P1"
    P2 = "P2"
    P3 = "P3"
    P4 = "P4"
    P5 = "P5"
    P7 = "P7"


class RepositoryMarker(enum.Enum):
    """Whether the walk found a ``.git`` marker; UNKNOWN when it stopped without one."""

    FOUND = "found"
    NONE = "none"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Judgement:
    """An entry's verdict and why."""

    verdict: Verdict
    reasons: tuple[str, ...]
    #: For DISPOSABLE, the proofs that covered the entry, in :class:`Proof` order.
    proofs: tuple[Proof, ...]
    repository: RepositoryMarker
    git_markers: tuple[str, ...]
    #: For UNCERTAIN, the first uncovered paths (at most ``MAX_UNCOVERED``).
    uncovered: tuple[str, ...] = ()
    uncovered_count: int = 0
    #: For LIVE "within its TTL" only: the verdict the full ladder gives the entry
    #: as if it were due. None for every other judgement, so an entry LIVE for a
    #: liveness reason (process, cwd, background command) never carries one.
    #: Pressure mode (DESIGN.md section 5.5) acts on this, never on LIVE itself.
    ttl_hold: Verdict | None = None
    ttl_hold_proofs: tuple[Proof, ...] = ()
    #: The reasons of the ladder behind :attr:`ttl_hold`: why the entry would be that, if due.
    ttl_hold_reasons: tuple[str, ...] = ()
    #: For UNCERTAIN (or a TTL-held UNCERTAIN): every node of an entry that is plain content
    #: (only files, links and directories, no repository, one filesystem), as judged. Only
    #: ``scratch retire`` acts on it, for the caller's own session (GitHub #1050).
    plain_nodes: tuple[Node, ...] = ()
    #: For UNCERTAIN: why the entry is NOT plain content, or "" when it is.
    plain_why: str = ""
