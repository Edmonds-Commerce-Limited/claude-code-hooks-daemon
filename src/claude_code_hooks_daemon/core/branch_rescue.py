"""The rescue predicate: a creation that only puts existing work under a ref (#821).

One question, asked by every creation gate: is this branch creation saving work that
would otherwise be lost? It is answered from git alone, never from the branch's name or
an agent's claim. Two cases are proved.

The commit case needs all three of:

- **A**: no ref holds the commit (``refs/worktree/*``, ``refs/bisect/*`` and
  ``refs/rewritten/*`` go with a worktree and do not count);
- **B**: a worktree keeps it only by its detached HEAD, its HEAD reflog, or the head a
  pruned worktree's record still names;
- **C**: its patch is not already on the default branch or a declared integration line
  (git's patch-ids, bounded and timed; a comparison that cannot be read is not a rescue).

The staged case is tracked or staged changes in a detached LINKED worktree, with the
branch created (``switch -c`` or ``checkout -b``) at that worktree's HEAD. It is never
the main worktree, and it counts toward ``branches.rescue.staged_cap``.

``git worktree add -b`` starts new work and is not a rescue route. Anything that is not
proved is :class:`RescueRefusal`, which names the check that failed and, when a commit
that could be rescued exists, the command that rescues it.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_rescue_record import (
    RescueKind,
    RescueProof,
    RescueRecord,
    expired,
    is_standing,
    read_rescue_records,
    read_rescue_records_or_none,
)
from claude_code_hooks_daemon.core.scratch_worktree_release import (
    ReflogGitResult,
    unheld_reflog_commit,
    unlanded_commits,
)
from claude_code_hooks_daemon.core.worktree_reaping import LiveReads
from claude_code_hooks_daemon.core.worktree_side import LiveHeadsFn, stale_tracking_refs
from claude_code_hooks_daemon.daemon.branch_safety import matches_any_glob
from claude_code_hooks_daemon.utils import git_sync
from claude_code_hooks_daemon.utils.git_branch_creation import (
    ROUTE_BRANCH,
    ROUTE_CHECKOUT,
    ROUTE_SWITCH,
    ROUTE_WORKTREE,
    Creation,
)
from claude_code_hooks_daemon.utils.git_commit_parsing import GitInvocation
from claude_code_hooks_daemon.utils.git_repo import HEADS_PREFIX, parse_worktree_porcelain, run_git
from claude_code_hooks_daemon.utils.load_scaling import branch_metadata_timeout

__all__ = [
    "RescueCheck",
    "RescueKind",
    "RescueProof",
    "RescueRefusal",
    "RescueSource",
    "landing_targets",
    "lapsed_rescues",
    "rescue_count_line",
    "rescue_proof",
    "standing_rescues",
]

logger = logging.getLogger(__name__)

#: Creations that can put existing work under a ref. ``worktree add -b`` is not one.
_RESCUE_ROUTES: Final[frozenset[str]] = frozenset({ROUTE_SWITCH, ROUTE_CHECKOUT, ROUTE_BRANCH})
#: Unheld commits a patch comparison is run over; more is read as unprovable.
_MAX_UNHELD: Final[int] = 200
#: Ref namespaces git deletes with the worktree that owns them: they hold nothing.
_PER_WORKTREE_REFS: Final[tuple[str, ...]] = ("refs/worktree/", "refs/bisect/", "refs/rewritten/")
_SHORT_SHA: Final[int] = 12
#: Refs a refusal names when several hold the commit.
_HOLDERS_NAMED: Final[int] = 5
_NOT_A_SYMBOLIC_REF: Final[int] = 1
_REMOTES: Final[str] = "refs/remotes/"


class RescueCheck(StrEnum):
    """The check a rescue claim failed."""

    NOT_A_RESCUE_ROUTE = "route"
    HELD_BY_REF = "A: no ref holds the commit"
    NOT_IN_A_REFLOG = "B: only a reflog or a detached HEAD holds the commit"
    PATCH_ON_A_LINE = "C: the patch is not already on the default branch or a line"
    MAIN_WORKTREE = "staged work only counts in a detached linked worktree"
    START_NOT_HEAD = "the start point is the worktree's HEAD"
    CAP = "branches.rescue.staged_cap"
    UNREADABLE = "git could not answer"
    HEAD_MOVES = "an earlier step of the command moves HEAD"
    ALREADY_RESCUED = "one rescue per commit"


@dataclass(frozen=True)
class RescueRefusal:
    """The creation is not proved to be a rescue: the check that failed, and any way out."""

    check: RescueCheck
    detail: str
    #: A commit that WOULD pass as a rescue if a branch were made for it, else None.
    candidate: str | None = None
    #: The creation named a start point or sits on a detached HEAD, so it reads as a claim.
    claimed: bool = False

    @property
    def lines(self) -> tuple[str, ...]:
        """What a refusal adds to the report: the way out first, then the failed check."""
        lines: list[str] = []
        if self.candidate:
            short = self.candidate[:_SHORT_SHA]
            lines.append(
                f"Commit {short} is held only by this worktree's reflog or detached HEAD: "
                f"`git branch <name> {short}` passes as a rescue, whatever the pools hold."
            )
        if self.claimed:
            lines.append(f"Rescue check failed ({self.check.value}): {self.detail}")
        return tuple(lines)


#: What the creation report takes: a proof, a refusal, or a function that makes one, so the
#: git reads run only when a pool actually refuses.
RescueSource = RescueProof | RescueRefusal | Callable[[], RescueProof | RescueRefusal]


class _Git:
    """``git`` run in one directory under one bounded timeout; the arguments are the call."""

    def __init__(self, directory: Path, run: Callable[..., ReflogGitResult]) -> None:
        self.directory = directory
        self._run = run
        self._timeout = branch_metadata_timeout()

    def __call__(self, *argv: str) -> ReflogGitResult:
        return self._run(self.directory, *argv, timeout=self._timeout)

    def at(self, directory: Path, *argv: str) -> ReflogGitResult:
        """Run in another worktree of the same repository."""
        return self._run(directory, *argv, timeout=self._timeout)

    def text(self, *argv: str) -> str | None:
        """The stripped output, or None when git failed or timed out."""
        result = self(*argv)
        return result.stdout.strip() if result.returncode == 0 else None


def landing_targets(
    directory: Path,
    config: BranchesConfig,
    *,
    run: Callable[..., ReflogGitResult] = run_git,
    live_heads: LiveHeadsFn | None = None,
) -> list[str] | None:
    """The refs whose patches count as saved: the default branch and the declared lines.

    Local copies count, and so do remote-tracking copies the live remote still confirms
    at the same tip (``live_heads``, default one read per remote): a stale one is a
    memory a pruning fetch deletes, so it saves nothing, as on the removal path. None
    when the default branch cannot be resolved or the refs cannot be listed or checked,
    so no comparison is made against nothing.
    """
    default = git_sync.resolve_default_branch(config, directory)
    if default is None:
        return None
    timeout = branch_metadata_timeout()
    listed = run(
        directory,
        "for-each-ref",
        "--format=%(refname)",
        HEADS_PREFIX,
        f"{_REMOTES}{config.remote}/",
        timeout=timeout,
    )
    if listed.returncode != 0:
        return None
    prefix = f"{_REMOTES}{config.remote}/"
    targets: list[str] = []
    for refname in listed.stdout.split():
        name = (
            refname[len(prefix) :] if refname.startswith(prefix) else refname[len(HEADS_PREFIX) :]
        )
        if name == default or matches_any_glob(name, config.integration_lines):
            targets.append(refname)
    if not any(target.startswith(_REMOTES) for target in targets):
        return targets
    stale = stale_tracking_refs(directory, timeout, live_heads or LiveReads(directory))
    if isinstance(stale, str):
        logger.warning("landing_targets: %s, so no target is trusted", stale)
        return None
    return [target for target in targets if target not in stale]


def _refs_holding(git: _Git, sha: str) -> list[str] | None:
    """The refs that contain ``sha`` (per-worktree refs excluded); None when unreadable."""
    listed = git.text("for-each-ref", "--contains", sha, "--format=%(refname)")
    if listed is None:
        return None
    return [ref for ref in listed.split() if not ref.startswith(_PER_WORKTREE_REFS)]


def _worktree_keeping(git: _Git, sha: str) -> str | None:
    """How a worktree keeps ``sha`` with no ref (B), else None: its detached HEAD, a reflog, a record."""
    listing = git.text("worktree", "list", "--porcelain")
    if listing is None:
        return None
    for record in parse_worktree_porcelain(listing):
        if record.head == sha and record.branch is None and not record.bare:
            what = (
                "the head a pruned worktree's record names"
                if record.prunable
                else "the detached HEAD"
            )
            return f"{what} of {record.path}"
    for record in parse_worktree_porcelain(listing):
        if record.prunable or not record.path.is_dir():
            continue
        reflog = git.at(record.path, "log", "-g", "--format=%H", "HEAD")
        if reflog.returncode == 0 and sha in reflog.stdout.split():
            return f"the HEAD reflog of {record.path}"
    return None


def _unheld_from(git: _Git, sha: str) -> list[str] | None:
    """The commits reachable from ``sha`` that no ref reaches; None when unreadable or too many."""
    exclusions = [f"--exclude={prefix}*" for prefix in _PER_WORKTREE_REFS]
    listed = git.text(
        "rev-list", f"--max-count={_MAX_UNHELD + 1}", sha, "--not", *exclusions, "--glob=refs/*"
    )
    if listed is None:
        return None
    commits = listed.split()
    return None if len(commits) > _MAX_UNHELD else commits


def _candidate(git: _Git, targets: Sequence[str]) -> str | None:
    """A commit only a worktree keeps whose patch is not landed, else None (never raises)."""
    detached = git("symbolic-ref", "-q", "HEAD").returncode == _NOT_A_SYMBOLIC_REF
    if detached:
        head = git.text("rev-parse", "--verify", "--quiet", "HEAD^{commit}")
        holders = _refs_holding(git, head) if head else None
        if head and holders == [] and unlanded_commits(git, head, [head], targets) == [head]:
            return head
    lost = unheld_reflog_commit(git, landed_on=targets)
    return lost or None


def _refuse(
    git: _Git,
    check: RescueCheck,
    detail: str,
    *,
    claimed: bool,
    targets: Sequence[str] | None = (),
    look_for_candidate: bool = True,
) -> RescueRefusal:
    candidate = (
        _candidate(git, targets or ()) if look_for_candidate and targets is not None else None
    )
    return RescueRefusal(check, detail, candidate, claimed)


def _commit_case(
    git: _Git, sha: str, config: BranchesConfig, *, claimed: bool
) -> RescueProof | RescueRefusal:
    """Checks A, B and C for ``sha``."""
    short = sha[:_SHORT_SHA]
    targets = landing_targets(git.directory, config)
    holders = _refs_holding(git, sha)
    if holders is None:
        return _refuse(
            git,
            RescueCheck.UNREADABLE,
            "the refs could not be listed",
            claimed=claimed,
            targets=targets,
        )
    if holders:
        return _refuse(
            git,
            RescueCheck.HELD_BY_REF,
            f"{', '.join(holders[:_HOLDERS_NAMED])} holds {short}",
            claimed=claimed,
            targets=targets,
        )
    kept = _worktree_keeping(git, sha)
    if kept is None:
        return _refuse(
            git,
            RescueCheck.NOT_IN_A_REFLOG,
            f"{short} is in no worktree's detached HEAD, HEAD reflog or pruned record",
            claimed=claimed,
            targets=targets,
        )
    unheld = _unheld_from(git, sha)
    if unheld is None or targets is None:
        return _refuse(
            git,
            RescueCheck.UNREADABLE,
            "the unheld commits or the default branch could not be read, or there are more "
            f"than {_MAX_UNHELD}",
            claimed=claimed,
            targets=targets,
        )
    unlanded = unlanded_commits(git, sha, unheld, targets)
    if unlanded is None:
        return _refuse(
            git,
            RescueCheck.UNREADABLE,
            "the patch comparison with the default branch could not be read in time",
            claimed=claimed,
            targets=targets,
        )
    if not unlanded:
        return _refuse(
            git,
            RescueCheck.PATCH_ON_A_LINE,
            f"every patch of {short} is already on {', '.join(targets) or 'the default branch'}",
            claimed=claimed,
            targets=targets,
        )
    return RescueProof(
        RescueKind.COMMIT,
        sha,
        (
            f"A: no ref holds {short}",
            f"B: kept only by {kept}",
            f"C: {len(unlanded)} of {len(unheld)} unheld commit(s) have a patch not on "
            f"{', '.join(targets) or 'the default branch'}",
        ),
    )


def _staged_case(
    git: _Git, sha: str, config: BranchesConfig, now: float
) -> RescueProof | RescueRefusal:
    """The staged case for a detached worktree with tracked changes."""
    directory = git.directory
    git_dir = git.text("rev-parse", "--path-format=absolute", "--git-dir")
    common = git.text("rev-parse", "--path-format=absolute", "--git-common-dir")
    if git_dir is None or common is None:
        return RescueRefusal(
            RescueCheck.UNREADABLE, "the worktree could not be identified", None, True
        )
    if Path(git_dir).resolve() == Path(common).resolve():
        return RescueRefusal(
            RescueCheck.MAIN_WORKTREE, f"{directory} is the main worktree", None, True
        )
    head = git.text("rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    if head != sha:
        return RescueRefusal(
            RescueCheck.START_NOT_HEAD, "the branch must start at this worktree's HEAD", None, True
        )
    standing = _standing_or_none(directory, config, now=now)
    if standing is None:
        return RescueRefusal(
            RescueCheck.UNREADABLE,
            "the standing rescues could not be counted against branches.rescue.staged_cap",
            None,
            True,
        )
    staged = sum(1 for record in standing.values() if record.kind is RescueKind.STAGED)
    if staged >= config.rescue.staged_cap:
        return RescueRefusal(
            RescueCheck.CAP,
            f"{staged} staged rescues already stand (branches.rescue.staged_cap "
            f"{config.rescue.staged_cap}); land or vote one of them first",
            None,
            True,
        )
    return RescueProof(
        RescueKind.STAGED,
        sha,
        (
            f"tracked changes in the detached linked worktree {directory}",
            f"branch starts at that worktree's HEAD {sha[:_SHORT_SHA]}",
        ),
    )


#: Git subcommands that can move HEAD or make a commit: a proof about HEAD before the
#: command does not hold for a HEAD-relative start point after one of them has run.
_HEAD_MOVERS: Final[frozenset[str]] = frozenset(
    {
        "checkout",
        "switch",
        "reset",
        "commit",
        "merge",
        "rebase",
        "cherry-pick",
        "revert",
        "am",
        "pull",
        "bisect",
        "update-ref",
        "symbolic-ref",
    }
)


def _head_mover(start: str, earlier: Sequence[GitInvocation]) -> str | None:
    """The earlier git subcommand that can move a HEAD-relative ``start``, else None."""
    if not (start.startswith(("HEAD", "@")) or start == "-"):
        return None
    return next((run.subcommand for run in earlier if run.subcommand in _HEAD_MOVERS), None)


def certain_start(
    directory: Path, creation: Creation, *, earlier: Sequence[GitInvocation] = ()
) -> str | None:
    """The commit ``creation`` is cut at, or None where the command alone does not settle it.

    None for an orphan branch, a route whose start is not read, a start that is no commit here,
    and a HEAD-relative start when a git run in ``earlier`` can move HEAD.
    """
    if (
        creation.route not in {*_RESCUE_ROUTES, ROUTE_WORKTREE}
        or "--orphan" in creation.invocation.arguments
    ):
        return None
    start = creation.start_point or "HEAD"
    if _head_mover(start, earlier) is not None:
        return None
    sha = _Git(directory, run_git).text("rev-parse", "--verify", "--quiet", f"{start}^{{commit}}")
    return sha or None


def rescue_proof(
    directory: Path,
    creation: Creation,
    config: BranchesConfig,
    *,
    now: float | None = None,
    run: Callable[..., ReflogGitResult] = run_git,
    earlier: Sequence[GitInvocation] = (),
) -> RescueProof | RescueRefusal:
    """Whether ``creation`` (run in ``directory``) is proved to be a rescue.

    Args:
        directory: Where the git command runs.
        creation: The parsed creation (route, name, start point).
        config: The ``branches:`` configuration (default, lines, ``rescue``).
        now: The clock, for the cap's standing rescues.
        run: The git runner, ``run(directory, *argv, timeout=...)``.
        earlier: The git runs that precede ``creation`` in the same command. The proof
            reads HEAD as it stands before the command runs, so a HEAD-relative start
            point is refused when any of them can move HEAD or make a commit.

    Returns:
        The proof, or the refusal naming the check that failed. Never raises on a git
        failure: an answer git cannot give is a refusal, so the normal gates apply.
    """
    git = _Git(directory, run)
    moment = time.time() if now is None else now
    if creation.route not in _RESCUE_ROUTES or "--orphan" in creation.invocation.arguments:
        return _refuse(
            git,
            RescueCheck.NOT_A_RESCUE_ROUTE,
            f"`git {creation.route}` starts new work and is not a rescue route",
            claimed=True,
            look_for_candidate=False,
        )
    start = creation.start_point or "HEAD"
    mover = _head_mover(start, earlier)
    if mover is not None:
        return _refuse(
            git,
            RescueCheck.HEAD_MOVES,
            f"the start point is HEAD, which `git {mover}` earlier in the same command moves; "
            "name the commit instead",
            claimed=True,
            targets=landing_targets(directory, config, run=run),
        )
    sha = git.text("rev-parse", "--verify", "--quiet", f"{start}^{{commit}}")
    state = git("symbolic-ref", "-q", "HEAD").returncode
    detached = state == _NOT_A_SYMBOLIC_REF
    claimed = creation.start_point is not None or detached
    if not sha:
        return _refuse(
            git,
            RescueCheck.UNREADABLE,
            f"`{start}` is not a commit here",
            claimed=claimed,
            targets=None,
        )
    outcome = _commit_case(git, sha, config, claimed=claimed)
    if isinstance(outcome, RescueProof):
        return outcome
    changes = git.text("status", "--porcelain", "--untracked-files=no")
    if detached and changes:
        staged = _staged_case(git, sha, config, moment)
        if isinstance(staged, RescueRefusal) and outcome.candidate:
            return RescueRefusal(staged.check, staged.detail, outcome.candidate, True)
        return staged
    return outcome


def _local_tips(repo: Path) -> dict[str, str]:
    """Local branch name -> tip; empty when git cannot list them.

    No tip known means no record is tip-bound, so every branch is counted normally.
    """
    tips = _local_tips_or_none(repo)
    return {} if tips is None else tips


def _local_tips_or_none(repo: Path) -> dict[str, str] | None:
    """Local branch name -> tip; None when git cannot list them."""
    result = run_git(repo, "for-each-ref", "--format=%(refname)%00%(objectname)", HEADS_PREFIX)
    if result.returncode != 0:
        logger.warning(
            "local branches could not be listed for the rescues: %s", result.stderr.strip()
        )
        return None
    tips: dict[str, str] = {}
    for line in result.stdout.splitlines():
        refname, _nul, sha = line.partition("\x00")
        tips[refname[len(HEADS_PREFIX) :]] = sha
    return tips


def _tip_bound(repo: Path) -> dict[str, RescueRecord]:
    """The rescue records whose branch still exists at the recorded tip."""
    records = read_rescue_records(repo)
    if not records:
        return {}
    tips = _local_tips(repo)
    return {name: record for name, record in records.items() if tips.get(name) == record.sha}


def standing_rescues(
    repo: Path, config: BranchesConfig, *, now: float | None = None
) -> dict[str, RescueRecord]:
    """The rescues still standing: branch at the recorded tip and inside the window.

    Empty when git cannot answer, so every branch is counted in its pool as usual.
    """
    standing = _standing_or_none(repo, config, now=now)
    return {} if standing is None else standing


def _standing_or_none(
    repo: Path, config: BranchesConfig, *, now: float | None = None
) -> dict[str, RescueRecord] | None:
    """The standing rescues, or None when the records or the branch tips cannot be read."""
    moment = time.time() if now is None else now
    records = read_rescue_records_or_none(repo)
    if not records:
        return records
    tips = _local_tips_or_none(repo)
    if tips is None:
        return None
    return {
        name: record
        for name, record in records.items()
        if is_standing(record, tips.get(name), config, moment)
    }


def lapsed_rescues(
    repo: Path, config: BranchesConfig, *, now: float | None = None
) -> dict[str, RescueRecord]:
    """The rescued branches past the window and still at their tip: open work now."""
    moment = time.time() if now is None else now
    return {
        name: record for name, record in _tip_bound(repo).items() if expired(record, config, moment)
    }


def rescue_count_line(repo: Path, config: BranchesConfig, *, now: float | None = None) -> str:
    """The ``branch-preflight`` line for the rescues standing now."""
    standing = standing_rescues(repo, config, now=now)
    staged = sum(1 for record in standing.values() if record.kind is RescueKind.STAGED)
    return (
        f"Rescued branches: {len(standing)} standing ({staged} of {config.rescue.staged_cap} "
        f"staged rescues allowed); a rescue ends at its first new commit or after "
        f"{config.rescue.max_age_hours}h, then it counts as open work."
    )
