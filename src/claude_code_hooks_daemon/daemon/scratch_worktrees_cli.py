"""The agent route's verbs for detached worktrees (issue #608 step 4).

``scratch-sweep worktrees [--apply]`` judges every detached worktree of the project
under the scratch root and ``untracked/wt*``, printing one progress line each, and
with ``--apply`` removes each proven one. ``scratch-sweep request --worktree ID...``
records a review request for unproven ones, and ``scratch-sweep apply --reviewed ID``
archives the approved ones restorably. No step waits for a human.

Kept apart from ``daemon/cli.py`` so the scratch verbs there stay small.
"""

from __future__ import annotations

import datetime
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Final, Protocol

from claude_code_hooks_daemon.core.scratch_archive import ArchiveStore, StoreBusy, StoreRefused
from claude_code_hooks_daemon.core.scratch_archive_pack import PackRefused, find_gnu_tar
from claude_code_hooks_daemon.core.scratch_liveness import ProcessCwdReading
from claude_code_hooks_daemon.core.scratch_review import (
    WORKTREE_ROOT,
    EntryFacts,
    ReviewError,
    ReviewRequest,
    ReviewStore,
    new_request,
)
from claude_code_hooks_daemon.core.scratch_review_markers import REVIEWER_AGENT_TYPE
from claude_code_hooks_daemon.core.scratch_worktree_route import (
    REQUEST_COMMAND,
    ROUTE_COMMAND,
    ArchiveSettings,
    Candidate,
    Judgement,
    WorktreeRouteError,
    archive_worktree,
    entry_facts,
    find_detached,
    judge,
    prune_records,
    remove_proven,
    stamp_matches,
)
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to

_PREFIX: Final[str] = "scratch-sweep worktrees"
_REQUEST: Final[str] = "scratch-sweep request"
_APPLY: Final[str] = "scratch-sweep apply"


class WorktreeSources(Protocol):
    """What the worktree verbs read: the CLI's scratch sources satisfy it."""

    @property
    def repo(self) -> Path: ...

    @property
    def max_inodes(self) -> int: ...

    @property
    def store_path(self) -> Path: ...

    def wall_clock(self) -> float: ...

    def now(self) -> datetime.datetime: ...

    def retention_hours(self) -> Mapping[str, float]: ...

    def cwds(self) -> ProcessCwdReading: ...


def live_check(sources: WorktreeSources) -> Callable[[Path], str]:
    """Why a process holds a path (its working directory or an open file is in it), or ""."""
    reading = sources.cwds()

    def live(path: Path) -> str:
        real = Path(os.path.realpath(path))

        def inside(other: Path) -> bool:
            target = Path(os.path.realpath(other))
            return target == real or path_is_relative_to(target, real)

        for pid, cwd in reading.cwds.items():
            if inside(cwd):
                return f"process {pid} works in it"
        for pid, paths in reading.open_paths.items():
            if any(inside(opened) for opened in paths):
                return f"process {pid} holds a file in it open"
        return ""

    return live


def _candidates(sources: WorktreeSources) -> list[Candidate] | str:
    try:
        return find_detached(sources.repo)
    except WorktreeRouteError as exc:
        return str(exc)


def run_worktrees(sources: WorktreeSources, *, apply: bool, regenerable: Sequence[str] = ()) -> int:
    """Judge every detached worktree, one progress line each; with ``apply``, remove the proven.

    Returns:
        0 when the pass ran (whatever it found); 1 when git could not list worktrees.
    """
    found = _candidates(sources)
    if isinstance(found, str):
        print(f"{_PREFIX}: refused: {found}", file=sys.stderr)
        return 1
    print(f"{_PREFIX}: {len(found)} detached worktree(s) under scratch or untracked/wt*")
    live = live_check(sources)
    unproven: list[Judgement] = []
    removed = 0
    for index, candidate in enumerate(found, start=1):
        step = f"{_PREFIX}: [{index}/{len(found)}] {candidate.path}"
        verdict = judge(candidate, live=live, regenerable=regenerable)
        if verdict.skip:
            print(f"{step}: kept: {verdict.skip}", flush=True)
        elif verdict.hold:
            unproven.append(verdict)
            print(f"{step}: not proven ({verdict.hold}): goes to review", flush=True)
        elif not apply:
            print(f"{step}: proven safe: would remove", flush=True)
        else:
            problem = remove_proven(sources.repo, candidate)
            removed += 0 if problem else 1
            print(f"{step}: {problem or 'proven safe: removed'}", flush=True)
    if removed:
        print(f"{_PREFIX}: {prune_records(sources.repo)}")
    print(f"{_PREFIX}: removed {removed}, {len(unproven)} for review")
    if not apply and len(found) > len(unproven):
        print(f"{_PREFIX}: remove the proven ones with: {ROUTE_COMMAND}")
    if unproven:
        ids = " ".join(verdict.candidate.record_id for verdict in unproven)
        print(
            f"{_PREFIX}: archive the rest restorably through review: "
            + REQUEST_COMMAND.format(ids=ids)
        )
    return 0


def run_worktree_request(
    sources: WorktreeSources,
    store: ReviewStore,
    ids: list[str],
    reason: str,
    regenerable: Sequence[str] = (),
) -> int:
    """``request --worktree ID...``: record a review request for unproven worktrees.

    Each id must name a detached worktree the route found, not pinned, not live and
    not proven (a proven one is removed by ``worktrees --apply``, with no review).
    """

    def refused(why: str) -> int:
        print(f"{_REQUEST}: refused: {why}", file=sys.stderr)
        return 1

    found = _candidates(sources)
    if isinstance(found, str):
        return refused(found)
    by_id = {candidate.record_id: candidate for candidate in found}
    live = live_check(sources)
    entries: list[EntryFacts] = []
    problems: list[str] = []
    for ident in ids:
        candidate = by_id.get(ident)
        if candidate is None:
            problems.append(f"{ident}: no detached worktree under scratch or untracked/wt*")
            continue
        verdict = judge(candidate, live=live, regenerable=regenerable)
        if verdict.skip:
            problems.append(f"{ident}: {verdict.skip}")
        elif not verdict.hold:
            problems.append(f"{ident}: proven safe, so `{ROUTE_COMMAND}` removes it unreviewed")
        else:
            try:
                entries.append(
                    entry_facts(
                        candidate,
                        verdict.hold,
                        now=sources.wall_clock(),
                        max_inodes=sources.max_inodes,
                    )
                )
            except WorktreeRouteError as exc:
                problems.append(str(exc))
    if problems:
        return refused("; ".join(problems))
    try:
        request, prompt = new_request(
            WORKTREE_ROOT, reason, tuple(entries), now=sources.wall_clock()
        )
        store.save_request(request)
    except (ReviewError, OSError) as exc:
        return refused(str(exc))
    print(prompt, end="")
    print(
        f"{_REQUEST}: recorded {request.request_id}; dispatch the prompt above, byte for "
        f"byte and with no model parameter, to the {REVIEWER_AGENT_TYPE} agent, then run: "
        f"hooks-daemon scratch-sweep apply --reviewed {request.request_id}",
        file=sys.stderr,
    )
    return 0


def run_worktree_apply(
    sources: WorktreeSources, store: ReviewStore, request: ReviewRequest, approved: frozenset[str]
) -> int:
    """Archive each approved worktree restorably; one progress line each.

    Each must still be the inode the request read and still be detached, unpinned and
    not live; anything else is left in place and named.
    """
    try:
        tar = find_gnu_tar()
    except PackRefused as exc:
        print(f"{_APPLY}: refused: {exc}; nothing was archived", file=sys.stderr)
        return 1
    found = _candidates(sources)
    if isinstance(found, str):
        print(f"{_APPLY}: refused: {found}; nothing was archived", file=sys.stderr)
        return 1
    by_id = {candidate.record_id: candidate for candidate in found}
    settings = ArchiveSettings(
        project_root=sources.repo,
        checkout=str(sources.repo.resolve()),
        tar=tar,
        max_inodes=sources.max_inodes,
        clock=sources.now,
        retention_hours=sources.retention_hours(),
    )
    live = live_check(sources)
    archived: dict[str, str] = {}
    chosen = [entry for entry in request.entries if entry.name in approved]
    try:
        with ArchiveStore.open(sources.store_path) as archive_store, archive_store.lock():
            for index, entry in enumerate(chosen, start=1):
                step = f"{_APPLY}: [{index}/{len(chosen)}] {entry.path or entry.name}"
                candidate = by_id.get(entry.name)
                if (
                    candidate is None
                    or str(candidate.path) != entry.path
                    or not stamp_matches(candidate, entry)
                ):
                    print(f"{step}: left: not the worktree the request read", flush=True)
                    continue
                outcome = archive_worktree(archive_store, candidate, settings, live=live)
                if outcome.archive_id:
                    archived[entry.name] = outcome.archive_id
                    print(f"{step}: archived as {outcome.archive_id}", flush=True)
                if outcome.error:
                    print(f"{step}: {outcome.error}", flush=True)
    except (StoreRefused, StoreBusy, OSError) as exc:
        print(f"{_APPLY}: refused: {exc}", file=sys.stderr)
        return 1
    if not store.create_applied(request.request_id, archived, sources.wall_clock()):
        print(f"{_APPLY}: {request.request_id} was applied by another run too", file=sys.stderr)
    print(
        f"{_APPLY}: {request.request_id}: archived {len(archived)} of {len(chosen)} approved "
        "worktree(s); restore one with `hooks-daemon scratch-sweep --root <its parent> "
        "restore <archive id>`"
    )
    return 0


__all__ = [
    "WorktreeSources",
    "live_check",
    "run_worktree_apply",
    "run_worktree_request",
    "run_worktrees",
]
