"""Stacked branches count once against the open cap (Plan 00594 Task 4.6, DESIGN.md 7.1).

A stack is a chain of open work units where each unit's tip is a strict ancestor
of the next one's. A dependent pull request is not independent work, and landing
the bottom first is already the practice, so a stack counts 1 against
``branches.wip.cap`` up to ``branches.wip.stack_max_depth`` links and 1 more for
each link past that: a too-deep stack is pressed, never hidden.

A fork (one unit with two nearest descendants) ends the chain: each arm is its own
stream, and the shared base goes with the first arm by name.

Grouping reads tips only (one ``git rev-list``, no forge call), because reported
stacks are pushed as separate pull requests and may exist only as remote-tracking
refs. The callers classify first: only units already in the OPEN pool are passed
in, so a parked, merged or foreign branch never joins a stack.

Fail closed: when the ancestry cannot be read, nothing is grouped and every unit
counts on its own. That over-counts, which is the safe direction for a cap.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from claude_code_hooks_daemon.core.active_wip import (
    ACTIVE_WIP_REF,
    ActiveWipError,
    read_active_wip,
)
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.load_scaling import branch_metadata_timeout

logger = logging.getLogger(__name__)

#: Tip sha -> the strict ancestors of that tip among the tips asked about.
TipAncestry = Mapping[str, frozenset[str]]

#: The words every surface uses for a stack's next step.
LAND_BOTTOM_FIRST = "land the bottom first"


@dataclass(frozen=True)
class WorkUnit:
    """One open piece of work: its display name and every tip that joins it."""

    name: str
    tips: frozenset[str]


@dataclass(frozen=True)
class WorkStack:
    """One stream of open work, its links bottom first; a lone unit is a stream of one."""

    links: tuple[str, ...]

    @property
    def depth(self) -> int:
        """How many units the stream holds."""
        return len(self.links)

    @property
    def bottom(self) -> str:
        """The unit to land first."""
        return self.links[0]

    @property
    def top(self) -> str:
        """The group key (DESIGN.md 7.1): the chain's top."""
        return self.links[-1]


def stack_charge(depth: int, max_depth: int) -> int:
    """What one stream of ``depth`` units counts against the open cap.

    Raises:
        ValueError: ``depth`` or ``max_depth`` is below 1.
    """
    if depth < 1 or max_depth < 1:
        raise ValueError(f"stack depth and max depth must be at least 1: {depth}, {max_depth}")
    return 1 + max(0, depth - max_depth)


def open_work_charge(stacks: Iterable[WorkStack], max_depth: int, *, ledger_extra: int = 0) -> int:
    """The open-work count: the ONE function the sweep, preflight, guard and ladder read.

    ``ledger_extra`` is the active-wip ledger's share (:attr:`LedgerCharge.extra`):
    ledgered branches the streams do not already count.
    """
    return ledger_extra + sum(stack_charge(stack.depth, max_depth) for stack in stacks)


@dataclass(frozen=True)
class LedgerCharge:
    """What the active-wip ledger adds to the open count.

    ``entries`` is every ledgered branch; ``extra`` those not already counted as
    open work; ``stale`` marks a count read from the last local copy, or not at all.
    """

    entries: int
    extra: int
    stale: bool
    #: The ledgered branch names themselves.
    names: frozenset[str] = frozenset()
    #: The ledger could not be read at all, so the count is unknown, not zero. Creation
    #: fails CLOSED on it (:func:`unreadable_ledger_reason`).
    unreadable: bool = False
    #: Why it could not be read.
    error: str | None = None


def unreadable_ledger_reason(charge: LedgerCharge) -> str:
    """The deny text for a creation judged against a ledger that cannot be read."""
    return (
        f"the active-wip ledger cannot be read ({charge.error}), so how many branches are held "
        "open is unknown and one more is not created; restore access to the ledger "
        f"({ACTIVE_WIP_REF}) or the remote, then retry"
    )


def ledger_charge(
    repo: Path, remote: str, counted: Collection[str], *, fetch: bool = False
) -> LedgerCharge:
    """The ledger's charge against the open cap; ``counted`` are the open branch names.

    A ledgered name with no branch anywhere is held wip and still counts. A ledger that
    cannot be read at all is marked ``unreadable`` (count unknown): a creation then fails
    CLOSED, while a failed fetch alone counts the last local copy and marks it stale.
    ``fetch`` asks the remote first (preflight); the creation guard reads the local copy.
    """
    try:
        reading = read_active_wip(repo, remote=remote, fetch=fetch)
    except (ActiveWipError, OSError, ValueError) as exc:
        logger.info("branch_stacks: active-wip ledger unreadable: %s", exc)
        return LedgerCharge(0, 0, True, unreadable=True, error=str(exc))
    if reading.unreadable:
        return LedgerCharge(0, 0, True, unreadable=True, error=reading.error)
    held = {entry.branch for entry in reading.entries}
    return LedgerCharge(len(held), len(held - set(counted)), reading.stale, frozenset(held))


def active_wip_line(charge: LedgerCharge) -> str:
    """The preflight line for the held-open (active-wip) list; printed only when it holds entries.

    It is a different quantity from the open pool, so it is labelled as the list and
    never printed as a count against the pool's cap.
    """
    stale = " (possibly stale)" if charge.stale else ""
    return (
        f"Held-open list (active wip): {charge.entries} entries, {charge.extra} of them "
        f"charged on top of the open pool{stale}"
    )


def active_wip_json(charge: LedgerCharge, cap: int) -> dict[str, object]:
    """The preflight JSON form of :func:`active_wip_line`."""
    return {"count": charge.entries, "cap": cap, "stale": charge.stale}


def read_tip_ancestry(
    repo: Path, tips: frozenset[str], exclude_refs: Sequence[str]
) -> TipAncestry | None:
    """Which of ``tips`` is a strict ancestor of which, in one ``git rev-list``.

    The walk stops at ``exclude_refs`` (the default branch), so it covers only
    unmerged commits. With no exclusion the walk would cover the whole history, so
    the answer is None (unknown) instead; a git failure is unknown too.
    """
    if not exclude_refs or not tips:
        return None
    result = run_git(
        repo,
        "rev-list",
        "--topo-order",
        "--parents",
        *sorted(tips),
        "--not",
        *exclude_refs,
        timeout=branch_metadata_timeout(),
    )
    if result.returncode != 0:
        logger.info("branch_stacks: ancestry walk failed: %s", result.stderr.strip())
        return None
    rows = [line.split() for line in result.stdout.splitlines() if line.strip()]
    below: dict[str, frozenset[str]] = {}
    # --topo-order lists children before parents, so reversed, parents come first.
    for row in reversed(rows):
        commit, parents = row[0], row[1:]
        found: frozenset[str] = frozenset()
        for parent in parents:
            if parent not in below:
                continue
            inherited = below[parent] | ({parent} if parent in tips else frozenset())
            found = inherited if not found else found | inherited
        below[commit] = found
    return {tip: below.get(tip, frozenset()) for tip in tips}


def _units_below(units: Sequence[WorkUnit], ancestry: TipAncestry) -> dict[str, frozenset[str]]:
    """Unit name -> the other units with a tip strictly below one of its tips.

    A pair that each claims to be below the other (two-tip units that cross) is
    related in neither direction: it is not a chain.
    """
    owner = {tip: unit.name for unit in units for tip in unit.tips}
    below: dict[str, set[str]] = {}
    for unit in units:
        found = {
            owner[ancestor]
            for tip in unit.tips
            for ancestor in ancestry.get(tip, frozenset())
            if ancestor in owner
        }
        found.discard(unit.name)
        below[unit.name] = found
    return {
        name: frozenset(other for other in found if name not in below[other])
        for name, found in below.items()
    }


def group_stacks(units: Sequence[WorkUnit], ancestry: TipAncestry | None) -> tuple[WorkStack, ...]:
    """Every unit in exactly one stream, streams sorted by their bottom link.

    ``ancestry`` None (unknown) groups nothing: each unit is its own stream.
    """
    names = sorted(unit.name for unit in units)
    if ancestry is None or len(names) < 2:
        return tuple(WorkStack((name,)) for name in names)
    below = _units_below(units, ancestry)
    nearest_below = {
        name: {a for a in found if not any(a in below[c] for c in found if c != a)}
        for name, found in below.items()
    }
    nearest_above: dict[str, list[str]] = {name: [] for name in names}
    for name in names:
        for lower in nearest_below[name]:
            nearest_above[lower].append(name)
    successor: dict[str, str] = {}
    claimed: set[str] = set()
    for name in names:
        for upper in sorted(nearest_above[name]):
            if upper not in claimed:
                successor[name] = upper
                claimed.add(upper)
                break
    visited: set[str] = set()
    stacks: list[WorkStack] = []
    # Unclaimed units start a stream; anything left (a cycle) starts its own after.
    for start in [n for n in names if n not in claimed] + names:
        if start in visited:
            continue
        links: list[str] = []
        current: str | None = start
        while current is not None and current not in visited:
            visited.add(current)
            links.append(current)
            current = successor.get(current)
        stacks.append(WorkStack(tuple(links)))
    return tuple(sorted(stacks, key=lambda stack: stack.bottom))


def stack_joined_at(
    units: Sequence[WorkUnit],
    stacks: Sequence[WorkStack],
    ancestry: TipAncestry | None,
    start: str,
    max_depth: int,
) -> WorkStack | None:
    """The stream a new branch cut at ``start`` would extend without a higher count, else None.

    The new branch is judged as if it had a commit of its own already (GitHub #1169): it
    extends a stream only when ``start`` is a tip of the stream's top unit, nothing is built on
    that tip yet (a second branch there is a fork, which counts on its own), and one more link
    stays within ``max_depth``. Unknown ancestry extends nothing.
    """
    if ancestry is None or any(start in below for below in ancestry.values()):
        return None
    owner = next((unit.name for unit in units if start in unit.tips), None)
    stack = next((stack for stack in stacks if stack.top == owner), None)
    if stack is None or stack_charge(stack.depth + 1, max_depth) > stack_charge(
        stack.depth, max_depth
    ):
        return None
    return stack


def stack_line(stack: WorkStack, max_depth: int) -> str:
    """The one line a stack of two or more links is printed as."""
    charge = stack_charge(stack.depth, max_depth)
    counted = "counts 1" if charge == 1 else f"counts {charge}, past stack_max_depth {max_depth}"
    return (
        f"stack of {stack.depth}, bottom {stack.bottom} ({' <- '.join(stack.links)}; "
        f"{counted}): {LAND_BOTTOM_FIRST}"
    )
