"""Whether an agent is working in a branch or worktree a cleanup is about to remove.

Every removal path asks one question before it removes anything: is an agent still
working here? A merged, clean worktree and a branch at a merged tip look finished to
git, but an agent that has not committed yet (or has just merged) is still in it, and
removing the directory takes the ground from under it.

The answer is a :data:`LiveCheck`: ``(branch, worktree or None) -> reason or None``.
The reason is shown as the keep reason. It is built from :class:`LivenessSources`,
four injectable readings, so a test needs no real process:

- a ``running`` work-queue record names the branch or the worktree;
- git locks the worktree, or it sits in the harness's ``.claude/worktrees/``
  directory, which Claude Code owns;
- a process has its working directory inside the worktree (the ``/proc`` reading
  the worktree reaper and the scratch sweep use);
- the branch has no commit of its own and is younger than
  ``branches.unstarted_grace_hours`` (the inventory's own rule).

It fails safe: a reading that cannot be made keeps a worktree.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.agent_ownership import (
    RunningHolds,
    canonical_path,
    in_harness_directory,
    running_holds,
)
from claude_code_hooks_daemon.core.branch_reflog import (
    Unstarted,
    creation_time,
    judge_branch,
    parse_reflogs,
    read_common_dir,
    reflogs_args,
)
from claude_code_hooks_daemon.utils.git_repo import parse_worktree_porcelain, run_git
from claude_code_hooks_daemon.utils.load_scaling import branch_metadata_timeout

logger = logging.getLogger(__name__)

#: The reason every keep begins with, so a report reads the same on every path.
LIVE_REASON: Final[str] = "an agent is working in it"

#: ``(branch, its worktree or None) -> why it is live``, or None when nothing is working in it.
LiveCheck = Callable[[str, "Path | None"], "str | None"]


@dataclass(frozen=True)
class LivenessSources:
    """The four readings a verdict rests on; each is read at most once per verdict.

    Attributes:
        process_cwds: pid to working directory; empty when it cannot be read.
        holds: The branches and worktrees ``running`` work-queue records name.
        locked: Resolved paths of git-locked worktrees; None when git cannot list them.
        unstarted: Whether the named branch has no commit of its own and is still young.
    """

    process_cwds: Callable[[], Mapping[int, Path]]
    holds: Callable[[], RunningHolds]
    locked: Callable[[], frozenset[Path] | None]
    unstarted: Callable[[str], bool]


def _unknown(tree: Path, what: str) -> str:
    return f"whether an agent is working in it cannot be determined ({what}); kept: {tree}"


class _Verdict:
    """One :data:`LiveCheck`'s lazily read, once-only sources."""

    def __init__(self, sources: LivenessSources) -> None:
        self._sources = sources

    @cached_property
    def _holds(self) -> RunningHolds:
        return self._sources.holds()

    @cached_property
    def _locked(self) -> frozenset[Path] | None:
        return self._sources.locked()

    @cached_property
    def _cwds(self) -> Mapping[int, Path]:
        return self._sources.process_cwds()

    def __call__(self, branch: str, worktree: Path | None) -> str | None:
        if branch in self._holds.branches or (
            worktree is not None and canonical_path(worktree, Path("/")) in self._holds.worktrees
        ):
            return f"{LIVE_REASON}: a running work-queue record names it"
        if worktree is not None:
            reason = self._worktree_reason(worktree)
            if reason is not None:
                return reason
        if self._sources.unstarted(branch):
            return f"{LIVE_REASON}: it has no commit of its own yet and was just created"
        return None

    def _worktree_reason(self, worktree: Path) -> str | None:
        """Why a worktree is live (lock, harness directory, a process inside it), or None."""
        locked = self._locked
        if locked is None:
            return _unknown(worktree, "the worktree list could not be read")
        if worktree.resolve() in locked:
            return f"{LIVE_REASON}: git locks the worktree {worktree}"
        if in_harness_directory(worktree):
            return f"{LIVE_REASON}: the worktree {worktree} is one Claude Code owns"
        cwds = self._cwds
        if not cwds:
            return _unknown(worktree, "no process working directory could be read")
        from claude_code_hooks_daemon.core.worktree_reaping import live_pids_under

        pids = live_pids_under(worktree, cwds)
        if pids:
            return (
                f"{LIVE_REASON}: a process has its working directory inside {worktree} "
                f"(pids {', '.join(map(str, pids))})"
            )
        return None


def agent_liveness(sources: LivenessSources) -> LiveCheck:
    """A :data:`LiveCheck` over ``sources``; each source is read lazily and once."""
    return _Verdict(sources)


def default_sources(
    repo: Path,
    config: BranchesConfig,
    *,
    untracked: Path,
    clock: Callable[[], float] = time.time,
) -> LivenessSources:
    """The real readings for ``repo``: ``/proc``, the work queue, git and the reflog."""
    from claude_code_hooks_daemon.core.worktree_reaping import default_process_cwds

    def locked() -> frozenset[Path] | None:
        listing = run_git(repo, "worktree", "list", "--porcelain")
        if listing.returncode != 0:
            return None
        return frozenset(
            record.path.resolve()
            for record in parse_worktree_porcelain(listing.stdout)
            if record.locked
        )

    def unstarted(name: str) -> bool:
        timeout = branch_metadata_timeout()
        reflogs = parse_reflogs(run_git(repo, *reflogs_args([name]), timeout=timeout))
        common = read_common_dir(repo, timeout=timeout)
        tip = run_git(
            repo, "log", "-1", "--format=%ct", f"refs/heads/{name}", "--", timeout=timeout
        )
        committed = int(tip.stdout.strip()) if tip.returncode == 0 and tip.stdout.strip() else 0
        found = judge_branch(
            name,
            reflogs,
            now=clock(),
            grace_seconds=config.unstarted_grace_hours * 3600,
            fallback_created=lambda branch: creation_time(
                branch, committed, worktrees=None, common_dir=common
            ),
        )
        return found == Unstarted.YES

    return LivenessSources(
        process_cwds=default_process_cwds,
        holds=lambda: running_holds(untracked, repo),
        locked=locked,
        unstarted=unstarted,
    )


def default_live_check(
    repo: Path, config: BranchesConfig, *, untracked: Path, judge_unstarted: bool = True
) -> LiveCheck:
    """The :data:`LiveCheck` every removal path uses when none is injected.

    ``judge_unstarted=False`` is for a caller that has already proven the branch carries
    commits of its own (the hand-over proof does), so the young-branch reading adds nothing.
    """
    sources = default_sources(repo, config, untracked=untracked)
    if not judge_unstarted:
        sources = replace(sources, unstarted=lambda _name: False)
    return agent_liveness(sources)
