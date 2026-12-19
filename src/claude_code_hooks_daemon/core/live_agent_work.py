"""Whether an agent is working in a branch or worktree a cleanup is about to remove.

Every removal path asks one question before it removes anything: is an agent still
working here? A merged, clean worktree and a branch at a merged tip look finished to
git, but an agent that has not committed yet (or has just merged) is still in it, and
removing the directory takes the ground from under it.

The answer is a :data:`LiveCheck`: ``(branch, worktree or None) -> reason or None``.
The reason is shown as the keep reason. It is built from :class:`LivenessSources`,
four injectable readings, so a test needs no real process:

- a ``running`` work-queue record names the branch or the worktree, and git locks
  the worktree (both judged by :func:`agent_ownership.ownership_refusal`, the one
  place those signals live);
- a process has its working directory inside the worktree (the ``/proc`` reading
  the worktree reaper and the scratch sweep use);
- the branch has no commit of its own and is younger than
  ``branches.unstarted_grace_hours`` (the inventory's own rule).

A worktree under ``.claude/worktrees/`` is NOT live for being there: a finished
agent's merged worktree there is the hand-over's to remove. ``harness_directory``
turns that directory into an owner signal for the one caller (``branch-sweep
--clean``) whose policy leaves those worktrees to ``worktree-reap``.

It fails safe: a reading that cannot be made (the work queue, the worktree list, the
process table) keeps the branch or worktree.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.branch_guard import JUST_STARTED_FLOOR_SECONDS
from claude_code_hooks_daemon.core.agent_ownership import (
    LIVE_REASON,
    RunningHolds,
    ownership_refusal,
    read_running_holds,
)
from claude_code_hooks_daemon.core.branch_reflog import (
    NOT_EMPTY_STARTED,
    EmptyStart,
    ReflogEntry,
    Unstarted,
    creation_time,
    empty_started_bases,
    grace_keeping_shas,
    judge_branch,
    parse_reflogs,
    read_common_dir,
    reflogs_args,
    sits_at_a_target_tip,
)
from claude_code_hooks_daemon.utils import git_sync
from claude_code_hooks_daemon.utils.git_repo import parse_worktree_porcelain, run_git
from claude_code_hooks_daemon.utils.load_scaling import branch_metadata_timeout

logger = logging.getLogger(__name__)

__all__ = [
    "LIVE_REASON",
    "LiveCheck",
    "LivenessSources",
    "agent_liveness",
    "default_live_check",
    "default_sources",
]

#: ``(branch, its worktree or None) -> why it is live``, or None when nothing is working in it.
LiveCheck = Callable[[str, "Path | None"], "str | None"]


@dataclass(frozen=True)
class LivenessSources:
    """The four readings a verdict rests on; each is read at most once per verdict.

    Attributes:
        process_cwds: pid to working directory; empty when it cannot be read.
        holds: The branches and worktrees ``running`` work-queue records name; None
            when the queue cannot be read.
        locked: Resolved paths of git-locked worktrees; None when git cannot list them.
        unstarted: Whether the named branch has no commit of its own and is still young.
    """

    process_cwds: Callable[[], Mapping[int, Path]]
    holds: Callable[[], RunningHolds | None]
    locked: Callable[[], frozenset[Path] | None]
    unstarted: Callable[[str], bool]


def _unknown(what: str, where: Path | str) -> str:
    return f"whether an agent is working in it cannot be determined ({what}); kept: {where}"


def _read_target_tips(
    repo: Path, config: BranchesConfig, *, timeout: float
) -> tuple[frozenset[str], frozenset[str]]:
    """``(default tips, every target tip)`` from one ref listing; empty when unreadable.

    The default's tips are its local and remote refs. Every target adds the tip of
    each branch, local or remote, matching ``config.integration_lines``.
    """
    # Imported here: branch_safety imports the deletion modules that import this one.
    from claude_code_hooks_daemon.daemon import branch_safety

    default = git_sync.resolve_default_branch(config, repo)
    if default is None:
        return frozenset(), frozenset()
    listing = run_git(
        repo,
        "for-each-ref",
        "--format=%(refname)%09%(objectname)",
        "refs/heads/",
        f"refs/remotes/{config.remote}/",
        timeout=timeout,
    )
    if listing.returncode != 0:
        return frozenset(), frozenset()
    remote_prefix = f"refs/remotes/{config.remote}/"
    defaults: set[str] = set()
    lines: set[str] = set()
    for row in listing.stdout.splitlines():
        refname, _tab, sha = row.partition("\t")
        name = refname.removeprefix("refs/heads/").removeprefix(remote_prefix)
        if not sha or name == "HEAD":
            continue
        if name == default:
            defaults.add(sha)
        elif branch_safety.matches_any_glob(name, config.integration_lines):
            lines.add(sha)
    return frozenset(defaults), frozenset(defaults | lines)


class _Verdict:
    """One :data:`LiveCheck`'s lazily read, once-only sources."""

    def __init__(self, sources: LivenessSources, *, harness_directory: bool) -> None:
        self._sources = sources
        self._harness = harness_directory

    @cached_property
    def _holds(self) -> RunningHolds | None:
        return self._sources.holds()

    @cached_property
    def _locked(self) -> frozenset[Path] | None:
        return self._sources.locked()

    @cached_property
    def _cwds(self) -> Mapping[int, Path]:
        return self._sources.process_cwds()

    def __call__(self, branch: str, worktree: Path | None) -> str | None:
        holds = self._holds
        if holds is None:
            return _unknown("the work queue could not be read", worktree or branch)
        locked = self._locked
        if worktree is not None and locked is None:
            return _unknown("the worktree list could not be read", worktree)
        refusal = ownership_refusal(
            branch,
            worktree,
            locked=worktree is not None and locked is not None and worktree.resolve() in locked,
            holds=holds,
            harness_directory=self._harness,
        )
        if refusal is not None:
            return refusal
        if worktree is not None:
            reason = self._process_reason(worktree)
            if reason is not None:
                return reason
        if self._sources.unstarted(branch):
            return f"{LIVE_REASON}: it has no commit of its own yet and was just created"
        return None

    def _process_reason(self, worktree: Path) -> str | None:
        """Why a worktree is live by a process inside it, or None."""
        cwds = self._cwds
        if not cwds:
            return _unknown("no process working directory could be read", worktree)
        from claude_code_hooks_daemon.core.worktree_reaping import live_pids_under

        pids = live_pids_under(worktree, cwds)
        if pids:
            return (
                f"{LIVE_REASON}: a process has its working directory inside {worktree} "
                f"(pids {', '.join(map(str, pids))})"
            )
        return None


def agent_liveness(sources: LivenessSources, *, harness_directory: bool = False) -> LiveCheck:
    """A :data:`LiveCheck` over ``sources``; each source is read lazily and once."""
    return _Verdict(sources, harness_directory=harness_directory)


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

    tips_read: list[tuple[frozenset[str], frozenset[str]]] = []

    def target_tips() -> tuple[frozenset[str], frozenset[str]]:
        """``(default tips, every target tip)``, read once per call of this function.

        Every target tip is the default's local and remote tips plus the tip of each
        declared integration line, the same set the inventory builds.
        """
        if not tips_read:
            tips_read.append(_read_target_tips(repo, config, timeout=branch_metadata_timeout()))
        return tips_read[0]

    def behind_the_target(name: str) -> bool:
        """True for a branch at an older commit the default already holds (N951, #752).

        The inventory and the creation guard exempt such a branch from the unstarted
        rule before they judge its age; this asks the same question
        (:func:`sits_at_a_target_tip`, over the same targets) so the sweep cannot hold
        it open either. Anything unreadable answers False, leaving the reflog judgement.
        """
        defaults, every_target = target_tips()
        if not defaults:
            return False
        timeout = branch_metadata_timeout()
        tip = run_git(repo, "rev-parse", "--verify", "-q", f"refs/heads/{name}", timeout=timeout)
        if tip.returncode != 0:
            return False
        sha = tip.stdout.strip()
        if sits_at_a_target_tip(sha, every_target):
            return False
        return any(
            run_git(repo, "merge-base", "--is-ancestor", sha, held, timeout=timeout).returncode == 0
            for held in defaults
        )

    def empty_start(name: str) -> EmptyStart:
        """What the branch is, as empty-tree commits over a target's history (shared rule)."""
        _defaults, every_target = target_tips()
        timeout = branch_metadata_timeout()
        tip = run_git(repo, "rev-parse", "--verify", "-q", f"refs/heads/{name}", timeout=timeout)
        if tip.returncode != 0:
            return NOT_EMPTY_STARTED
        sha = tip.stdout.strip()
        if sits_at_a_target_tip(sha, every_target):
            return NOT_EMPTY_STARTED
        return empty_started_bases(repo, [sha], every_target, timeout=timeout)[sha]

    def unstarted(name: str) -> bool:
        # A branch the default has moved past holds nothing new (#752), so it is not
        # held for the whole unstarted grace; it keeps only the just-started floor, so
        # an agent that branched seconds ago is not swept as main moves on. A branch of
        # only empty commits keeps the whole grace (never less than that floor), as the
        # inventory and the creation guard hold it; one git cannot read is held.
        start = empty_start(name)
        if start.unknown:
            return True
        full_grace = config.unstarted_grace_hours * 3600
        if start.base is not None:
            grace_seconds = max(full_grace, JUST_STARTED_FLOOR_SECONDS)
        elif behind_the_target(name):
            grace_seconds = JUST_STARTED_FLOOR_SECONDS
        else:
            grace_seconds = full_grace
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
            grace_seconds=grace_seconds,
            fallback_created=lambda branch: creation_time(
                branch, committed, worktrees=None, common_dir=common
            ),
            empty_base=start.base,
            kept_shas=kept_grace(name, reflogs, timeout) if start.base is not None else frozenset(),
        )
        return found == Unstarted.YES

    def kept_grace(
        name: str, reflogs: dict[str, tuple[ReflogEntry, ...]] | None, timeout: float
    ) -> frozenset[str]:
        """The branch's reflog commits that keep its grace (:func:`grace_keeping_shas`)."""
        tip = run_git(repo, "rev-parse", "--verify", "-q", f"refs/heads/{name}", timeout=timeout)
        if tip.returncode != 0:
            # No readable tip: every commit entry keeps the grace, so the branch is held.
            return frozenset(entry.sha for entry in (reflogs or {}).get(name, ()) if entry.sha)
        return grace_keeping_shas(repo, reflogs, {name: tip.stdout.strip()}, timeout=timeout)

    return LivenessSources(
        process_cwds=default_process_cwds,
        holds=lambda: read_running_holds(untracked, repo),
        locked=locked,
        unstarted=unstarted,
    )


def default_live_check(
    repo: Path,
    config: BranchesConfig,
    *,
    untracked: Path,
    judge_unstarted: bool = True,
    harness_directory: bool = False,
) -> LiveCheck:
    """The :data:`LiveCheck` every removal path uses when none is injected.

    ``judge_unstarted=False`` is for a caller that already knows the branch carries
    commits of its own (the hand-over proof) or holds a just-created one open itself
    (the inventory), so the young-branch reading adds nothing.
    """
    sources = default_sources(repo, config, untracked=untracked)
    if not judge_unstarted:
        sources = replace(sources, unstarted=lambda _name: False)
    return agent_liveness(sources, harness_directory=harness_directory)
