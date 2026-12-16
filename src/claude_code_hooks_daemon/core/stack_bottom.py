"""The one rule for a stack bottom held by its child's remote branch (Plan 00665 C8).

Plan 00656 R1: a stack bottom whose tip is held by its child's remote branch is handed
over and removable, except while an open pull request names it as head or base. Every
caller (hand-over removal, worktree-reap, branch-sweep) asks :func:`stack_bottom_verdict`
so they cannot disagree.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class OpenPrState:
    """The head and base names of every open pull request, or why they could not be read."""

    names: frozenset[str] | None
    reason: str = ""

    @classmethod
    def known(cls, names: frozenset[str]) -> OpenPrState:
        """A successful read: ``names`` are the heads and bases of the open pull requests."""
        return cls(names=names)

    @classmethod
    def unreadable(cls, reason: str) -> OpenPrState:
        """A failed read (gh missing, network, auth, timeout): nothing may be removed."""
        return cls(names=None, reason=reason)


@dataclass(frozen=True)
class BottomVerdict:
    """Whether a stack bottom is removable, and the reason to show either way."""

    removable: bool
    reason: str


def stack_bottom_verdict(name: str, *, held_by: str | None, prs: OpenPrState) -> BottomVerdict:
    """Judge one stack bottom.

    Args:
        name: The bottom branch.
        held_by: The holder ref that holds the bottom's tip, or None when none does.
        prs: The open pull request state; an unreadable state keeps the bottom.
    """
    if held_by is None:
        return BottomVerdict(False, "its tip is not held by a child's remote branch")
    if prs.names is None:
        return BottomVerdict(
            False, f"open pull requests could not be read ({prs.reason}), so it is kept"
        )
    if name in prs.names:
        return BottomVerdict(False, "an open pull request names it as head or base")
    return BottomVerdict(True, f"handed over: its tip is held by {held_by}")


def stack_bottom_removable(name: str, *, held_by: str | None, prs: OpenPrState) -> bool:
    """True when :func:`stack_bottom_verdict` allows removing the bottom."""
    return stack_bottom_verdict(name, held_by=held_by, prs=prs).removable
