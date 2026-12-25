"""Judge the branches a stopping session or sub-agent leaves behind (Plan 00558 Task 4.4).

DESIGN.md section 6. The branches judged are the ones the touch records
(:mod:`core.branch_records`) name for the stopping identity; the checks are a
dirty worktree, commits no remote holds, and a branch that is merged but not
deleted. A sub-agent is judged on its own branches. The coordinator is judged on
its own branches, and also owns what its sub-agents leave behind: their unpushed
and merged-but-present branches (not their dirty worktrees).

Every git call here runs inside one fixed budget
(``Timeout.GIT_STOP_GUARD_BUDGET``). When it runs out, the branches not yet
judged are reported through ``StopJudgement.incomplete`` and never as findings:
an unjudged branch is not a defect.
"""

from __future__ import annotations

import logging
import shlex
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path
from typing import Final, Protocol

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.constants.branch_guard import REASONS_ARGUMENT
from claude_code_hooks_daemon.core.branch_inventory import (
    BranchInventory,
    BranchRecord,
    BranchState,
    DormancyStage,
    Pool,
    pool_of,
)
from claude_code_hooks_daemon.core.branch_keep import (
    CompletionKeep,
    completion_default_refs,
    completion_due,
    keep_lapsed,
)
from claude_code_hooks_daemon.core.branch_open_pr_record import HandedPr
from claude_code_hooks_daemon.core.branch_park import (
    EXPIRED_PARK_ROUTES,
    BranchParkError,
    park_covers_tip,
    park_expired,
    read_park_record,
    resolve_push_target,
)
from claude_code_hooks_daemon.core.branch_records import (
    creator_is_agent,
    has_creator_record,
    touched_by_session,
)
from claude_code_hooks_daemon.core.branch_reflog import never_worked, parse_reflog, reflog_args
from claude_code_hooks_daemon.core.branch_rescue import landing_targets
from claude_code_hooks_daemon.core.branch_sweep import open_work_count
from claude_code_hooks_daemon.core.claude_md_injector import outside_generated_block
from claude_code_hooks_daemon.core.ephemeral_branches import expired_unlanded, is_ephemeral
from claude_code_hooks_daemon.core.scratch_worktree_release import (
    unheld_reflog_commit,
    unlanded_commits,
)
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import (
    SEE_SUBMODULES,
    SEE_UNTRACKED,
    load_meta_worktree_spec,
    parse_worktree_porcelain,
    read_blobs,
    run_git,
)

logger = logging.getLogger(__name__)

#: The file holding the daemon's generated block, and the porcelain codes of an edit to it.
_GENERATED_FILE: Final[str] = "CLAUDE.md"
_TRACKED_EDITS: Final[frozenset[str]] = frozenset({" M", "M ", "MM"})

#: Printed with a merged finding made while the main worktree is unknown.
_MAIN_UNREADABLE_NOTE: Final[str] = (
    "the main worktree could not be read, so this may be the main checkout's own branch; "
    "no worktree removal is offered"
)

#: Issue 540: no baseline tells the shared main checkout's older dirt from the agent's,
#: so the dirt still holds the stop, and the wording blames nobody for it.
#: GitHub #1021: the remedies delete the directory the agent runs in.
_PARENT_CLEARS_NOTE: Final[str] = (
    "it is merged and checked out in this sub-agent's own worktree; the session that "
    "started the agent removes both after it has stopped, so nothing is left to do here"
)
_SHARED_MAIN_NOTE: Final[str] = (
    "checked out in the main worktree, which this sub-agent shares with its coordinator: "
    "some of this change may predate this sub-agent; commit only the files you changed, "
    "by name, and leave the rest to the coordinator"
)

#: Issue 540: the stopping sub-agent's worktree is unknown, so main's state is not its own.
_AGENT_TREE_UNKNOWN_NOTE: Final[str] = (
    "this sub-agent's own worktree could not be determined, so the state of the "
    "checkout this branch is in is reported, not held against it"
)

#: Why a judgement that ran to the end of its branches can still be incomplete.
_INCOMPLETE_REASON: Final[str] = (
    "a git call failed or the judging time budget ran out before every check ran"
)

#: Ancestry only: a patch-equivalent or content-preserved branch is open work.
_DONE_STATES = frozenset({BranchState.MERGED_DEFAULT, BranchState.MERGED_LINE})
#: Branches that are never a session's work, whatever the touch record says.
_NEVER_JUDGED = frozenset({BranchState.EXEMPT, BranchState.BOT_OWNED, BranchState.PROTECTED})
#: Default and integration lines: judged only with ``include_default``.
_LINES = frozenset({BranchState.DEFAULT, BranchState.INTEGRATION_LINE})


class StopCheck(StrEnum):
    """The three checks of DESIGN.md section 6."""

    DIRTY = "dirty worktree"
    UNPUSHED = "commits no remote holds"
    MERGED = "merged but not deleted"
    DORMANT = "dormant past the block stage"
    OVER_CAP = "open pool over cap"
    EXPIRED_PARK = "park clock expired"
    META_UNCOMMITTED = "uncommitted plan work in the meta worktree"
    META_UNPUSHED = "unpushed commits on the meta branch"
    OVERDUE_KEEP = "kept for completion and overdue"
    EPHEMERAL_UNLANDED = "sub-agent branch past its TTL and not landed"
    DETACHED_REFLOG_ONLY = "commits only a detached worktree's HEAD reflog holds"
    DETACHED_UNCHECKED = "detached worktrees that could not be checked"
    NO_CREATOR_RECORD = "no creator record"
    FILED_FOR_REMOVAL = "filed for the no-value removal vote"
    HANDED_TO_PR = "handed to an open pull request"


@dataclass(frozen=True)
class FilingOutcome:
    """What filing a branch for the removal vote came to: ``detail`` is the request or why not."""

    filed: bool
    detail: str


#: Files one branch for the no-value removal vote (Plan 00665 F1); never raises.
RemovalFiler = Callable[[str], FilingOutcome]


@dataclass(frozen=True)
class _Filing:
    """The stopping sub-agent's identity and the filer its unmerged branches go through."""

    session_id: str
    agent_id: str
    file_removal: RemovalFiler


@dataclass(frozen=True)
class StopFinding:
    """One failed check on one branch, with the commands that finish it."""

    branch: str
    check: StopCheck
    tip: str
    commands: tuple[str, ...]
    #: True when the finding is reported but does not hold the stop.
    advisory: bool = False
    #: True when the remote holds a copy of the branch (names ``--clean --remote``).
    on_remote: bool = False
    #: The worktree a ``DIRTY`` finding is about, so its remedies can be rewritten.
    worktree: Path | None = None
    #: Why the finding is weaker than usual, printed beside it (empty when nothing to add).
    note: str = ""


@dataclass(frozen=True)
class StopJudgement:
    """What the guard found, the tip of every branch it judged, and whether it finished."""

    findings: tuple[StopFinding, ...]
    tips: dict[str, str]
    incomplete: bool = False
    #: Why it did not finish (empty when it did): an unjudged branch is allowed, never silently.
    incomplete_reason: str = ""
    #: The branches judged in full: those the stopping thread itself touched. Carried
    #: so the gate hands one over only on a queue record or a git lock, from this read.
    own: frozenset[str] = frozenset()
    #: Each judged branch with the agent ids that touched it (``""`` is the main
    #: thread), from the same touch-record read, so the gate can name a live author.
    touched_by: dict[str, frozenset[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class AgentWorktree:
    """The worktree a stopping sub-agent works in, read from its cwd (issue 540)."""

    path: Path
    #: True when it is the repository's main worktree (git dir is the common dir).
    is_main: bool


class _GitResult(Protocol):
    """The two fields read off a finished git command.

    Stated structurally because nothing here spawns a process: ``run_git``
    owns every git invocation, so importing ``subprocess`` only to name its
    return type would advertise a capability this module does not have.
    """

    returncode: int
    stdout: str


@dataclass(frozen=True)
class _Unanswered:
    """A git call the budget did not run: read as a failure, so nothing is concluded."""

    returncode: int = 1
    stdout: str = ""


class _Budget:
    """A deadline shared by every git call of one judgement."""

    def __init__(self, seconds: float, repo: Path | None = None) -> None:
        self._deadline = time.monotonic() + seconds
        self._repo = repo
        self._main: Path | None = None
        self._main_read = False

    def main_worktree(self) -> Path | None:
        """The main worktree, read once under this budget; None when it cannot be read."""
        if not self._main_read and self._repo is not None:
            self._main_read = True
            result = self.git(self._repo, "worktree", "list", "--porcelain")
            if result is not None and result.returncode == 0:
                records = parse_worktree_porcelain(result.stdout)
                if records:
                    self._main = records[0].path.resolve()
        return self._main

    def spent(self) -> bool:
        """True once the deadline has passed: no further git call will run."""
        return self._deadline - time.monotonic() <= 0

    def git(self, cwd: Path, *args: str) -> _GitResult | None:
        """Run git, or None when the budget is spent."""
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            return None
        return run_git(cwd, *args, timeout=min(Timeout.GIT_CONTEXT, remaining))


def _git_paths(budget: _Budget, cwd: Path, *flags: str) -> list[Path] | None:
    """Absolute paths git prints for ``rev-parse`` flags; None when git cannot answer."""
    result = budget.git(cwd, "rev-parse", "--path-format=absolute", *flags)
    if result is None or result.returncode != 0:
        return None
    lines = [line for line in result.stdout.splitlines() if line]
    if len(lines) != len(flags):
        return None
    return [Path(line).resolve() for line in lines]


def _agent_worktree(repo: Path, cwd: Path | None, budget: _Budget) -> AgentWorktree | None:
    """The worktree of ``repo`` that ``cwd`` lies in; None when it cannot be determined.

    A cwd in another repository, a missing cwd, and a git failure are all unknown:
    the agent's own worktree is never guessed to be the main one.
    """
    if cwd is None or not cwd.is_dir():
        return None
    common = _git_paths(budget, repo, "--git-common-dir")
    found = _git_paths(budget, cwd, "--show-toplevel", "--git-dir", "--git-common-dir")
    if common is None or found is None or found[2] != common[0]:
        return None
    return AgentWorktree(path=found[0], is_main=found[1] == found[2])


def _scope(touches: dict[str, set[str]], agent_id: str | None) -> tuple[set[str], set[str]]:
    """``(own, owned)``: branches judged in full, and sub-agent branches the coordinator owns."""
    who = agent_id or ""
    own = {name for name, agents in touches.items() if who in agents}
    if agent_id:
        return own, set()
    return own, {name for name, agents in touches.items() if agents - {""}} - own


def _judgeable(record: BranchRecord | None, config: BranchesConfig) -> bool:
    """Whether the stop judges ``record``; single-branch mode judges the default as ``include_default`` does."""
    if record is None or record.local_tip is None or record.state in _NEVER_JUDGED:
        return False
    return config.stop_guard.include_default or config.single_branch or record.state not in _LINES


def _ephemeral_record(repo: Path, name: str) -> bool:
    """Whether ``name`` is a daemon-made sub-agent branch; an unreadable record is not."""
    try:
        return is_ephemeral(repo, name)
    except RuntimeError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"branch_stop_guard: the creator record of {name} is unreadable, so it is "
            "judged as an ordinary branch",
        )
        return False


def _ephemeral_findings(
    repo: Path, record: BranchRecord, inventory: BranchInventory, config: BranchesConfig
) -> tuple[list[StopFinding], bool]:
    """Single-branch mode (Plan 00654): a sub-agent branch is landed or inside its TTL.

    It is never told to push: pushing a throwaway branch to a single-branch remote
    is the branching the mode exists to avoid. Past the TTL and not on the default
    branch, landing it holds the stop. An unreadable default or record judges nothing.
    """
    default = inventory.default_branch
    if default is None:
        return [], False
    try:
        overdue = expired_unlanded(
            repo, default, ttl_hours=config.ephemeral_ttl_hours, now=time.time()
        )
    except RuntimeError as exc:
        log_and_continue(
            logger,
            exc,
            reason="branch_stop_guard: the ephemeral branch records are unreadable, so the "
            "sub-agent branch is not judged",
        )
        return [], False
    if record.name not in {branch.name for branch in overdue}:
        return [], True
    name = shlex.quote(record.name)
    commands = [f"on {shlex.quote(default)}: git merge --no-ff {name}"]
    if record.worktree is not None:
        commands.append(f"git worktree remove {shlex.quote(str(record.worktree))}")
    commands.append(daemon_cli_command_for_docs("delete-branch", name))
    finding = StopFinding(
        record.name, StopCheck.EPHEMERAL_UNLANDED, record.local_tip or "", tuple(commands)
    )
    return [finding], True


def _merged_commands(record: BranchRecord, *, remove_worktree: bool = True) -> tuple[str, ...]:
    """Pasteable commands: every path and name is shell-quoted."""
    name = shlex.quote(record.name)
    commands: list[str] = []
    if remove_worktree and record.worktree is not None:
        commands.append(f"git worktree remove {shlex.quote(str(record.worktree))}")
    commands.append(daemon_cli_command_for_docs("delete-branch", name))
    if record.remote_tip is not None:
        commands.append(daemon_cli_command_for_docs("delete-branch", "--remote-only", name))
    return tuple(commands)


def _is_kept(record: BranchRecord, config: BranchesConfig) -> bool:
    """Whether a live ``branch-keep`` note holds the merged branch.

    The lapse is computed here from the note's age, not read from ``record.stale``:
    that is never set while ``branches.merged.mode`` is ``off``, which would leave a
    keep live forever.
    """
    if record.kept_reason is None:
        return False
    if record.kept_at is None:
        # Unreachable from the inventory, which sets ``kept_reason`` and ``kept_at``
        # together; a keep with no date is held, the safe reading.
        return True
    max_age = config.effective_pool_max_age(Pool.MERGED)
    return not keep_lapsed(record.kept_at, now=time.time(), max_age_days=max_age)


def _in_main_worktree(
    record: BranchRecord, budget: _Budget, agent: AgentWorktree | None = None
) -> bool | None:
    """Whether the branch is checked out in the repository's MAIN worktree.

    That checkout cannot be removed and its checked-out branch cannot be deleted, so a
    merged branch held there has no remedy a stopping session could run (issue 379).
    An unreadable listing or an exhausted budget answers None: the main worktree is
    unknown, and a removal command must never be offered on a guess (N883).
    """
    if record.worktree is None:
        return False
    main = budget.main_worktree()
    if main is not None:
        return record.worktree.resolve() == main
    # The listing is unreadable, but the agent's own cwd answers for its own worktree.
    if agent is not None and record.worktree.resolve() == agent.path:
        return agent.is_main
    return None


def _in_own_worktree(record: BranchRecord, agent: AgentWorktree | None) -> bool:
    """Whether the branch is checked out in the linked worktree the sub-agent runs in."""
    return (
        agent is not None
        and not agent.is_main
        and record.worktree is not None
        and record.worktree.resolve() == agent.path
    )


def _is_dirty(record: BranchRecord, budget: _Budget) -> bool | None:
    """Whether the branch's worktree has changes; None when unknown or out of budget."""
    if record.worktree is None:
        # A failed worktree listing says nothing about whether one exists.
        return False if record.worktree_known else None
    result = budget.git(record.worktree, "status", "--porcelain", SEE_SUBMODULES, SEE_UNTRACKED)
    if result is None or result.returncode != 0:
        return None
    lines = result.stdout.splitlines()
    if not any(line.strip() for line in lines):
        return False
    return not _only_generated_block_changed(record.worktree, lines, budget)


def _only_generated_block_changed(worktree: Path, lines: list[str], budget: _Budget) -> bool:
    """Whether the whole change is inside CLAUDE.md's generated block (ruling O8).

    The daemon rewrites that block identically, so a diff confined to it is not work.
    Anything else is dirty: another path, a block added or removed, one character
    outside the markers, or a side that cannot be read.
    """
    if any(line[:2] not in _TRACKED_EDITS or line[3:] != _GENERATED_FILE for line in lines):
        return False
    # Committed, staged and working copies are compared as raw bytes: git's text mode and
    # `read_text` fold CRLF and bare CR into LF, which would hide a line-ending change.
    names = (f"HEAD:{_GENERATED_FILE}", f":{_GENERATED_FILE}")
    listing = budget.git(worktree, "rev-parse", *names)
    if listing is None or listing.returncode != 0:
        return False
    shas = listing.stdout.split()
    if len(shas) != len(names) or budget.spent():
        return False
    blobs = read_blobs(worktree, shas)
    if blobs is None or any(sha not in blobs for sha in shas):
        return False
    try:
        copies = [blobs[sha].decode("utf-8") for sha in shas]
        copies.append((worktree / _GENERATED_FILE).read_bytes().decode("utf-8"))
    except (OSError, UnicodeDecodeError):
        return False
    outside = {outside_generated_block(copy) for copy in copies}
    return None not in outside and len(outside) == 1


def _held_by_remote(repo: Path, tip: str, budget: _Budget) -> bool | None:
    result = budget.git(
        repo, "for-each-ref", "--contains", tip, "--format=%(refname)", "refs/remotes/"
    )
    if result is None or result.returncode != 0:
        return None
    return bool(result.stdout.strip())


def _in_local_default(repo: Path, tip: str, default: str, budget: _Budget) -> bool | None:
    result = budget.git(repo, "merge-base", "--is-ancestor", tip, f"refs/heads/{default}")
    if result is None or result.returncode not in (0, 1):
        return None
    return result.returncode == 0


def _unpushed(
    repo: Path, record: BranchRecord, inventory: BranchInventory, budget: _Budget
) -> bool | None:
    """Whether the tip is on no remote and not handed over to the local default branch."""
    tip = record.local_tip or ""
    held = _held_by_remote(repo, tip, budget)
    if held is None or held:
        return None if held is None else False
    if record.state in _LINES or inventory.default_branch is None:
        return True
    handed = _in_local_default(repo, tip, inventory.default_branch, budget)
    return None if handed is None else not handed


def _handed_over_by_park(
    repo: Path, record: BranchRecord, config: BranchesConfig, budget: _Budget
) -> bool:
    """Whether the branch is parked and its tip is the parked commit or builds on it.

    A parked branch has been handed over with a reason, so its tip being on no
    remote (a sub-agent cannot push, or the push is refused) is not abandonment.
    The park follows the branch while later commits land on top of the recorded
    tip (Plan 00640): the recorded commit must be an ancestor of the current tip.
    A tip that does not descend from it (rewritten or unrelated history), a park
    older than the parked pool's ``max_age_days``, an unreadable record and a
    failed ancestry check are all not a park: the branch is judged again.
    """
    try:
        park = read_park_record(repo, record.name)
    except BranchParkError as exc:
        log_and_continue(
            logger,
            exc,
            reason="branch_stop_guard: the park record is unreadable, so the branch is judged "
            "as if unparked rather than waved through on a git failure",
        )
        return False
    if park is None or park_expired(
        park, config.effective_pool_max_age(Pool.PARKED), now=time.time()
    ):
        return False

    def is_ancestor(ancestor: str, descendant: str) -> bool:
        result = budget.git(repo, "merge-base", "--is-ancestor", ancestor, descendant)
        return result is not None and result.returncode == 0

    return park_covers_tip(
        park,
        record.local_tip or "",
        max_age_days=config.effective_pool_max_age(Pool.PARKED),
        is_ancestor=is_ancestor,
    )


def _overdue_keeps(
    repo: Path, config: BranchesConfig, names: set[str], default: str | None
) -> dict[str, CompletionKeep]:
    """The overdue completion keeps holding the local branches ``names`` (Plan 00637 D7).

    A keep is overdue past its date until its work merges, the branch stops carrying it,
    or a ``branch-reject request`` on the same work is lodged after that date. A local
    or a ``--remote-only`` record holds the local branch alike when that branch carries
    its work (:func:`overdue_keep`).
    """
    # Function-local: handler discovery must not load branch_reject (test_branch_reject_markers).
    from claude_code_hooks_daemon.core.branch_reject import (
        RejectError,
        RejectStore,
        completion_days,
        main_checkout,
        overdue_keep,
    )

    if not names:
        return {}
    try:
        store = RejectStore(main_checkout(repo) / config.reject.state_dir)
        now = time.time()
        days = completion_days(config)
        refs = completion_default_refs(default or "", config.remote)
        found = {
            name: overdue_keep(store, repo, name, default_refs=refs, now=now, days=days)
            for name in sorted(names)
        }
    except RejectError as exc:
        log_and_continue(
            logger,
            exc,
            reason="branch_stop_guard: the completion records or their branches are unreadable, "
            "so no overdue keep is judged; the stop is not held on a damaged store",
        )
        return {}
    return {name: keep for name, keep in found.items() if keep is not None}


def _overdue_finding(
    record: BranchRecord, keep: CompletionKeep, config: BranchesConfig
) -> StopFinding:
    """An overdue keep holds the stop until the work is merged or put to the vote."""
    from claude_code_hooks_daemon.core.branch_reject import completion_days

    due = time.strftime(
        "%Y-%m-%d", time.gmtime(completion_due(keep, max_age_days=completion_days(config)))
    )
    name = shlex.quote(record.name)
    request = daemon_cli_command_for_docs("branch-reject", "request", name)
    cited = keep.citation or "no completion work cited"
    return StopFinding(
        record.name,
        StopCheck.OVERDUE_KEEP,
        record.local_tip or "",
        (
            f"finish the kept work and merge {record.name}",
            f"or put it to the vote again: {request} --reasons '<why it should go>'",
        ),
        note=f"vote 3 kept it for completion ({cited}), due {due}",
    )


def _park_commands(record: BranchRecord) -> tuple[str, ...]:
    """Finish it, or park it with a reason; never a rename or someone else's branch."""
    return (
        f"merge {record.name} when its work is done",
        f"{daemon_cli_command_for_docs('branch-park', shlex.quote(record.name))} --reason ...",
    )


def _expired_park_finding(record: BranchRecord, *, advisory: bool) -> StopFinding:
    """The finding for work parked past ``parked.max_age_days`` in total (Plan 00637 D9).

    Blocks the session that owns or touched the branch; any other session is only told.
    Both routes are the same two everywhere: resume and complete, or a removal request.
    """
    name = shlex.quote(record.name)
    return StopFinding(
        record.name,
        StopCheck.EXPIRED_PARK,
        record.local_tip or "",
        (
            f"resume {name} and merge it when its work is done",
            f"{daemon_cli_command_for_docs('branch-reject', 'request')} {name} {REASONS_ARGUMENT}",
        ),
        advisory=advisory,
        note=f"its park clock ran out: {EXPIRED_PARK_ROUTES}",
    )


def _pressure_findings(
    record: BranchRecord, inventory: BranchInventory, config: BranchesConfig
) -> list[StopFinding]:
    """Findings on an OWN open branch: dormant past the block stage, or in an over-cap pool.

    Each follows its pool's mode as the creation guard does: ``off`` reports
    nothing and ``warn`` reports an advisory finding that does not hold the stop
    (Plan 00618 D-1). The open pool holds the stop only past ``cap +
    wip.creation_grace``, the same point the creation guard refuses at. The pool is counted by :func:`open_work_count`, so names on
    one tip count once, as in every other open-work count (Plan 00618 D-2).
    """
    if pool_of(record.state) != Pool.OPEN:
        return []
    tip = record.local_tip or ""
    findings: list[StopFinding] = []
    dormancy = config.dormancy.mode
    if dormancy != "off" and _past_block_stage(record, config):
        findings.append(
            StopFinding(
                record.name,
                StopCheck.DORMANT,
                tip,
                _park_commands(record),
                advisory=dormancy == "warn",
            )
        )
    wip = config.wip.mode
    cap = config.effective_wip_cap()
    count = open_work_count(inventory)
    if wip != "off" and count > cap:
        # The creation guard refuses a branch at ``cap + creation_grace``, so the pool a
        # session may legitimately leave is that many; past it the stop holds. Between the
        # cap and that point the pool is reported, never held.
        findings.append(
            StopFinding(
                record.name,
                StopCheck.OVER_CAP,
                tip,
                _park_commands(record),
                advisory=wip == "warn" or count <= cap + config.wip.creation_grace,
            )
        )
    return findings


def _past_block_stage(record: BranchRecord, config: BranchesConfig) -> bool:
    """Whether the branch is idle for the dormancy block age, whichever mode reports it.

    The inventory stages a branch ``BLOCK`` only in ``block`` mode; under ``warn`` the
    same age is staged ``NOISY``, so the age is read from the record there (N650).
    """
    if record.dormancy_stage == DormancyStage.BLOCK:
        return True
    if config.dormancy.mode != "warn" or record.age_days is None:
        return False
    return record.age_days >= config.dormancy.effective_days[2]


def judge_stop(
    repo: Path,
    inventory: BranchInventory,
    config: BranchesConfig,
    *,
    session_id: str,
    agent_id: str | None,
    handoff: bool = False,
    budget: float = Timeout.GIT_STOP_GUARD_BUDGET,
    agent_cwd: Path | None = None,
    file_removal: RemovalFiler | None = None,
    handed: Mapping[str, HandedPr] | None = None,
) -> StopJudgement:
    """Judge the branches this session (main thread) or this sub-agent touched.

    ``file_removal`` is given for a stopping sub-agent (F1): a branch of its own, made by
    it (its creator record names this session), with commits no remote holds and nothing
    merged, parked or handed off, is filed for the no-value removal vote instead of being
    told to push. A branch of its own with no creator record at all is named (F2).

    ``handoff`` is the hard-context-band path: the merged-but-not-deleted check
    is waived, because the work continues in a fresh agent. ``agent_cwd`` is a
    stopping sub-agent's cwd: it words findings on the main checkout it shares with
    the coordinator, and notes when its own worktree cannot be told (issue 540).

    ``handed`` is the runner's record of the open pull request each branch heads (Plan
    00665 A3), read from a file by the caller: an unmerged branch whose local tip equals
    the pull request's recorded head commit is reported as handed to it and its unpushed
    check is skipped. Any other tip keeps the normal check. Nothing here calls gh.
    """
    try:
        touches = touched_by_session(repo, session_id)
    except RuntimeError as exc:
        log_and_continue(
            logger,
            exc,
            reason="branch_stop_guard: the touch records are unreadable, so no branch can "
            "be judged; the stop is allowed rather than held on a git failure",
        )
        return StopJudgement(
            (), {}, incomplete=True, incomplete_reason=f"the touch records are unreadable ({exc})"
        )
    own, owned = _scope(touches, agent_id)
    overdue = _overdue_keeps(repo, config, own | owned, inventory.default_branch)
    clock = _Budget(budget, repo)
    agent = _agent_worktree(repo, agent_cwd, clock) if agent_id else None
    agent_gone = bool(agent_id) and agent_cwd is not None and not agent_cwd.exists()
    findings: list[StopFinding] = []
    tips: dict[str, str] = {}
    incomplete = False
    filing = (
        _Filing(session_id, agent_id, file_removal)
        if agent_id and file_removal is not None
        else None
    )
    for name in sorted(own | owned):
        record = inventory.records.get(name)
        if record is None or not _judgeable(record, config):
            continue
        tip = record.local_tip or ""
        tips[name] = tip
        # A parked branch is already handed over (the park names its reason); F2 names only
        # a branch still owed a hand-over.
        if agent_id and name in own and record.state != BranchState.PARKED:
            unrecorded = _no_creator_finding(repo, record)
            if unrecorded is not None:
                findings.append(unrecorded)
        found, finished = _judge_branch(
            repo,
            record,
            inventory,
            config,
            clock,
            full=name in own,
            subagent=agent_id is not None,
            handoff=handoff,
            overdue=overdue.get(name),
            agent=agent,
            agent_gone=agent_gone,
            filing=filing,
            pr=handed.get(name) if handed is not None else None,
        )
        findings.extend(found)
        incomplete = incomplete or not finished
    # Another session's expired park is named, never held: one stale park must not
    # stall every session of the repository (Plan 00637 D9).
    judged = own | owned
    findings.extend(
        _expired_park_finding(record, advisory=True)
        for name, record in sorted(inventory.records.items())
        if record.expired_park and name not in judged and _judgeable(record, config)
    )
    findings.extend(_meta_findings(repo, clock))
    if agent_id is None:
        detached, finished = _detached_reflog_findings(repo, clock, config)
        findings.extend(detached)
        incomplete = incomplete or not finished
    return StopJudgement(
        tuple(findings),
        tips,
        incomplete,
        incomplete_reason=_INCOMPLETE_REASON if incomplete else "",
        own=frozenset(own),
        touched_by={name: frozenset(touches[name]) for name in tips},
    )


def _no_creator_finding(repo: Path, record: BranchRecord) -> StopFinding | None:
    """Name a branch a sub-agent touched that has no creator record (F2); never holds the stop.

    Without the record nothing can say whose branch it is, so no vote is filed for it and
    the removal request is refused to a worker seat. An unreadable record is not "none".
    """
    try:
        if has_creator_record(repo, record.name):
            return None
    except RuntimeError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"branch_stop_guard: the creator record of {record.name} is unreadable, so "
            "it is not named as missing",
        )
        return None
    return StopFinding(
        record.name,
        StopCheck.NO_CREATOR_RECORD,
        record.local_tip or "",
        (),
        advisory=True,
        note="no creator record names this seat or its agent: say who made it, or hand it to the "
        "coordinator",
    )


def _meta_findings(repo: Path, budget: _Budget) -> tuple[StopFinding, ...]:
    """Uncommitted plan work in the meta worktree, as an advisory pointing at ``plans commit``.

    The meta branch is never judged like a work branch (no push or park is asked for);
    this is its one check. Nothing in ``tree`` storage, with no worktree on disk, or
    when git cannot answer inside the budget.
    """
    main = budget.main_worktree()
    spec = load_meta_worktree_spec(main if main is not None else repo)
    if spec is None or not spec.worktree.is_dir():
        return ()
    findings: list[StopFinding] = []
    result = budget.git(spec.worktree, "status", "--porcelain", SEE_UNTRACKED)
    if result is not None and result.returncode == 0 and result.stdout.strip():
        findings.append(
            StopFinding(
                branch=spec.branch,
                check=StopCheck.META_UNCOMMITTED,
                tip="",
                commands=(
                    f"{daemon_cli_command_for_docs('plans', 'commit')} <paths> -m <message>",
                ),
                advisory=True,
                worktree=spec.worktree,
            )
        )
    if _meta_unpushed(spec.worktree, budget):
        findings.append(
            StopFinding(
                branch=spec.branch,
                check=StopCheck.META_UNPUSHED,
                tip="",
                commands=(daemon_cli_command_for_docs("plans", "push"),),
                advisory=True,
                worktree=spec.worktree,
            )
        )
    return tuple(findings)


def _detached_reflog_findings(
    repo: Path, budget: _Budget, config: BranchesConfig
) -> tuple[tuple[StopFinding, ...], bool]:
    """Each linked detached worktree whose HEAD reflog alone holds a commit (#677).

    ``git worktree remove`` deletes that reflog, so the commit is one removal from
    lost. No touch record names a detached worktree, so whose it is cannot be read:
    the finding is advisory. The question is the scratch sweep's own
    (:func:`unheld_reflog_commit`). A prunable worktree (its directory gone) is asked
    about the HEAD git's record still names, which ``git worktree prune`` deletes.
    A spent budget leaves the judgement incomplete (the second value is False), as
    everywhere in this module; a reflog git could not read is said once, as one
    advisory, so a stop that let it through does not read as a clean check.
    The main worktree is never removed with its reflog, so it is not asked.
    """
    listing = budget.git(repo, "worktree", "list", "--porcelain")
    if listing is None or budget.spent():
        return (), False
    if listing.returncode != 0:
        return (_unchecked_finding(repo, ("the worktree list",)),), True
    findings: list[StopFinding] = []
    unchecked: list[str] = []
    # A commit whose patch the default branch or a declared line already carries is saved
    # work, not a loss (#832); no readable target means nothing is compared, so it is flagged.
    landed_on = landing_targets(repo, config) or []
    for record in parse_worktree_porcelain(listing.stdout)[1:]:
        if record.branch is not None or record.bare:
            continue
        if record.prunable:
            lost = _recorded_head_commit(repo, record.head, budget, landed_on)
            where = repo.resolve()
        elif record.path.is_dir():
            lost = unheld_reflog_commit(
                lambda *argv, at=record.path: budget.git(at, *argv) or _Unanswered(),
                landed_on=landed_on,
            )
            where = record.path.resolve()
        else:
            continue
        if lost is None:
            if budget.spent():
                return tuple(findings), False
            unchecked.append(str(record.path))
            continue
        if not lost:
            continue
        keep = f"git -C {shlex.quote(str(where))} branch <name> {lost[:12]}"
        held_by = (
            "git's record of the removed worktree, which `git worktree prune` deletes"
            if record.prunable
            else "its HEAD reflog, which is deleted with the worktree"
        )
        findings.append(
            StopFinding(
                branch=f"detached worktree {record.path}",
                check=StopCheck.DETACHED_REFLOG_ONLY,
                tip=lost,
                commands=(keep,),
                advisory=True,
                worktree=where,
                note=(
                    f"commit {lost[:12]} is held only by {held_by}: run `{keep}` so a ref holds "
                    "it (the branch guard admits that as a rescue, whatever the pools hold)"
                ),
            )
        )
    if unchecked:
        findings.append(_unchecked_finding(repo, tuple(unchecked)))
    return tuple(findings), True


def _recorded_head_commit(
    repo: Path, head: str | None, budget: _Budget, landed_on: Sequence[str] = ()
) -> str | None:
    """The prunable worktree's recorded HEAD when no shared ref holds it; None if unreadable.

    The worktree's directory is gone, so git cannot be run inside it, and its HEAD
    still counts in ``--all``: the question is asked of the refs alone, from the
    repository. A per-worktree ref (bisect, rewritten) holds nothing past a prune.
    A head whose patch a ``landed_on`` ref already carries is saved work (#832).
    """
    if not head:
        return None
    result = budget.git(repo, "for-each-ref", "--contains", head, "--format=%(refname)")
    if result is None or result.returncode != 0:
        return None
    shared = [
        ref
        for ref in result.stdout.split()
        if not ref.startswith(("refs/bisect/", "refs/worktree/", "refs/rewritten/"))
    ]
    if shared:
        return ""
    unlanded = unlanded_commits(
        lambda *argv: budget.git(repo, *argv) or _Unanswered(), head, [head], landed_on
    )
    if unlanded is None:
        return None
    return head if unlanded else ""


def _unchecked_finding(repo: Path, what: tuple[str, ...]) -> StopFinding:
    """One advisory naming the detached worktrees the reflog check could not read."""
    listing = f"git -C {shlex.quote(str(repo.resolve()))} worktree list --porcelain"
    return StopFinding(
        branch="detached worktrees",
        check=StopCheck.DETACHED_UNCHECKED,
        tip="",
        commands=(listing,),
        advisory=True,
        note="detached worktrees could not be checked for commits only a HEAD reflog "
        f"holds (git did not answer in time, or a reflog was unreadable): {', '.join(what)}",
    )


def _meta_unpushed(worktree: Path, budget: _Budget) -> bool:
    """True when the meta branch holds commits no remote-tracking ref holds.

    With no remote there is nothing to push to, so nothing is flagged; an
    unanswered git call flags nothing either (the check is advisory).
    """
    remotes = budget.git(worktree, "remote")
    if remotes is None or remotes.returncode != 0 or not remotes.stdout.strip():
        return False
    ahead = budget.git(worktree, "rev-list", "--count", "HEAD", "--not", "--remotes")
    if ahead is None or ahead.returncode != 0:
        return False
    return ahead.stdout.strip().isdigit() and int(ahead.stdout.strip()) > 0


def _never_worked(repo: Path, name: str, budget: _Budget) -> bool:
    """True when no reflog entry of the branch added work: nothing of its own was merged.

    A worktree branch made for a sub-agent sits at the default tip until its
    first commit, and a `merge --ff-only main` only moves it to another commit
    main already has; ancestry reads both as merged. An unreadable reflog
    answers False, so the branch is still reported.
    """
    entries = parse_reflog(budget.git(repo, *reflog_args(name)))
    return entries is not None and never_worked(entries)


def _judge_branch(
    repo: Path,
    record: BranchRecord,
    inventory: BranchInventory,
    config: BranchesConfig,
    budget: _Budget,
    *,
    full: bool,
    subagent: bool,
    handoff: bool,
    overdue: CompletionKeep | None = None,
    agent: AgentWorktree | None = None,
    agent_gone: bool = False,
    filing: _Filing | None = None,
    pr: HandedPr | None = None,
) -> tuple[list[StopFinding], bool]:
    """The findings on one branch, and whether every check could run.

    ``agent_gone`` is a sub-agent whose cwd no longer exists (it removed its own
    worktree): the main checkout's dirt is then not its to finish, so a dirty finding
    on a branch in the main worktree is dropped. Unpushed and merged findings stay.
    An unreadable cwd or one outside the repository is not gone and fails closed.

    ``overdue`` is the branch's overdue completion keep: it holds the stop of the
    session that owns or touched the branch, and of no other session. A sub-agent
    in the main worktree is still held by every finding there; its dirt is worded
    neutrally and never remedied with ``add -A``. When the agent's worktree, or
    whether the branch's is the main one, cannot be told, every finding keeps the
    verdict it had before issue 540 and only gains a note saying so.
    """
    found, finished = _branch_findings(
        repo,
        record,
        inventory,
        config,
        budget,
        full=full,
        subagent=subagent,
        handoff=handoff,
        overdue=overdue,
        agent=agent,
        filing=filing,
        pr=pr,
    )
    if agent_gone and subagent and _in_main_worktree(record, budget, agent) is True:
        found = [f for f in found if f.check != StopCheck.DIRTY]
    note = _shared_checkout_note(record, budget, agent) if subagent and full else None
    if note is None:
        return found, finished
    if note == _SHARED_MAIN_NOTE:
        return [_shared_main_finding(f) for f in found], finished
    return [replace(f, note=f.note or note) for f in found], finished


def _shared_main_finding(finding: StopFinding) -> StopFinding:
    """A finding in the main checkout a sub-agent shares: its dirt holds, worded neutrally.

    The daemon records no snapshot of the checkout at a sub-agent's start, nor the
    files its calls wrote, so dirt it made and dirt it found look alike: both hold
    the stop, and the remedy stages files by name instead of sweeping in the rest.
    """
    if finding.check != StopCheck.DIRTY or finding.worktree is None:
        return finding
    tree = shlex.quote(str(finding.worktree))
    return replace(
        finding,
        commands=(f"git -C {tree} add -- <path>...", f"git -C {tree} commit"),
        note=finding.note or _SHARED_MAIN_NOTE,
    )


def _shared_checkout_note(
    record: BranchRecord, budget: _Budget, agent: AgentWorktree | None
) -> str | None:
    """Why a sub-agent's findings on ``record`` are not its own; None when they are.

    A branch with no worktree, or in a linked worktree known not to be the main
    one, is the agent's to finish. One in the main worktree is shared with the
    coordinator. When that cannot be told, the note says which side is unknown; the
    findings themselves are not eased.
    """
    in_main = _in_main_worktree(record, budget, agent)
    if in_main is False:
        return None
    if agent is None:
        return _AGENT_TREE_UNKNOWN_NOTE
    return _SHARED_MAIN_NOTE if in_main else _MAIN_UNREADABLE_NOTE


def _branch_findings(
    repo: Path,
    record: BranchRecord,
    inventory: BranchInventory,
    config: BranchesConfig,
    budget: _Budget,
    *,
    full: bool,
    subagent: bool,
    handoff: bool,
    overdue: CompletionKeep | None,
    agent: AgentWorktree | None,
    filing: _Filing | None = None,
    pr: HandedPr | None = None,
) -> tuple[list[StopFinding], bool]:
    """Every check on one branch, before a sub-agent's shared-checkout findings are eased."""
    tip = record.local_tip or ""
    findings: list[StopFinding] = []
    finished = True
    merged = record.state in _DONE_STATES
    if record.expired_park and not merged:
        # Judged only for a branch this session or sub-agent touched (or, for the
        # coordinator, owns), so it is the owner's stop that is held.
        findings.append(_expired_park_finding(record, advisory=False))
    if full and not subagent and not handoff and not config.single_branch:
        findings.extend(_pressure_findings(record, inventory, config))
    if full:
        dirty = _is_dirty(record, budget)
        finished = finished and dirty is not None
        if dirty:
            tree = shlex.quote(str(record.worktree))
            findings.append(
                StopFinding(
                    record.name,
                    StopCheck.DIRTY,
                    tip,
                    (f"git -C {tree} add -A", f"git -C {tree} commit"),
                    worktree=record.worktree,
                )
            )
    if merged:
        if handoff or _is_kept(record, config):
            return findings, finished
        in_main = _in_main_worktree(record, budget, agent)
        if in_main is None:
            # Unknown main worktree (N883): the branch may be the main checkout's own, so
            # it is reported but never held, and no worktree removal is offered.
            findings.append(
                StopFinding(
                    record.name,
                    StopCheck.MERGED,
                    tip,
                    _merged_commands(record, remove_worktree=False),
                    advisory=True,
                    on_remote=record.remote_tip is not None,
                    note=_MAIN_UNREADABLE_NOTE,
                )
            )
            return findings, False
        if not in_main and not _never_worked(repo, record.name, budget):
            if subagent and _in_own_worktree(record, agent):
                findings.append(
                    StopFinding(
                        record.name,
                        StopCheck.MERGED,
                        tip,
                        (),
                        advisory=True,
                        on_remote=record.remote_tip is not None,
                        note=_PARENT_CLEARS_NOTE,
                    )
                )
                return findings, finished
            findings.append(
                StopFinding(
                    record.name,
                    StopCheck.MERGED,
                    tip,
                    _merged_commands(record),
                    on_remote=record.remote_tip is not None,
                )
            )
        return findings, finished
    if overdue is not None:
        findings.append(_overdue_finding(record, overdue, config))
    if config.single_branch and _ephemeral_record(repo, record.name):
        landing, judged = _ephemeral_findings(repo, record, inventory, config)
        return [*findings, *landing], finished and judged
    # Handed over only when the pull request's head IS this branch's tip: a string compare,
    # no git. Commits ahead of it, or a same-named head elsewhere, fall to the unpushed check.
    if pr is not None and tip and pr.head_sha == tip:
        findings.append(
            StopFinding(
                record.name,
                StopCheck.HANDED_TO_PR,
                tip,
                (),
                advisory=True,
                note=f"pull request #{pr.number} into {pr.base} is open with it as head; "
                "its lane owns it from here",
            )
        )
        return findings, finished
    mode = config.stop_guard.unpushed_subagent if subagent and full else "block"
    if mode == "off" or _handed_over_by_park(repo, record, config, budget):
        return findings, finished
    unpushed = _unpushed(repo, record, inventory, budget)
    finished = finished and unpushed is not None
    if unpushed and filing is not None and mode == "block" and full:
        filed = _filed_finding(
            repo,
            record,
            filing,
            held=any(f.check == StopCheck.DIRTY for f in findings),
            agent=agent,
            budget=budget,
        )
        if filed is not None:
            return [*findings, *filed], finished
    if unpushed:
        findings.append(
            StopFinding(
                record.name,
                StopCheck.UNPUSHED,
                tip,
                _unpushed_commands(repo, record, inventory, config),
                advisory=mode == "advise",
            )
        )
    return findings, finished


def _filed_finding(
    repo: Path,
    record: BranchRecord,
    filing: _Filing,
    *,
    held: bool,
    agent: AgentWorktree | None,
    budget: _Budget,
) -> list[StopFinding] | None:
    """File the sub-agent's own unmerged branch for the removal vote (F1); None to push instead.

    Only a branch this exact agent made is filed (its creator record equals its identity on
    a creation route, not a main-thread or sibling record or a rebound WorktreeCreate branch),
    and only when it is not checked out in the main worktree or any worktree but the
    agent's own: no one else is waiting on it. A dirty tree is committed first, so nothing is
    filed while a finding already holds this stop (``held``): the commit changes the tip.
    A branch that cannot be filed (refused, or no creator record) keeps the push finding.
    """
    if held:
        return []
    if record.worktree is not None and (
        agent is None
        or agent.is_main
        or record.worktree.resolve() != agent.path
        or _in_main_worktree(record, budget, agent) is not False
    ):
        return None
    try:
        mine = creator_is_agent(repo, record.name, filing.session_id, filing.agent_id)
    except RuntimeError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"branch_stop_guard: the creator record of {record.name} is unreadable, so "
            "the branch is not filed for removal",
        )
        return None
    if not mine:
        return None
    outcome = filing.file_removal(record.name)
    if not outcome.filed:
        logger.warning(
            "branch_stop_guard: %s was not filed for removal: %s", record.name, outcome.detail
        )
        return None
    return [
        StopFinding(
            record.name,
            StopCheck.FILED_FOR_REMOVAL,
            record.local_tip or "",
            (),
            advisory=True,
            note=outcome.detail,
        )
    ]


def _unpushed_commands(
    repo: Path, record: BranchRecord, inventory: BranchInventory, config: BranchesConfig
) -> tuple[str, ...]:
    """Local routes first: merge the branch, or file the no-value vote; nothing is published.

    A push line follows only for a branch that already has an upstream and whose push
    remote resolves (no ``branch.<name>.pushRemote`` block). In single-branch mode a named
    branch lands on the default instead.
    """
    name = shlex.quote(record.name)
    remote = shlex.quote(config.remote)
    default = inventory.default_branch
    if not config.single_branch or default is None or record.name == default:
        local = (
            f"on {shlex.quote(default or 'its target branch')}: git merge --no-ff {name}",
            daemon_cli_command_for_docs("branch-reject", "request", name, REASONS_ARGUMENT),
        )
        if record.upstream is None:
            return local
        target, _ = resolve_push_target(repo, record.name, config.remote)
        return local if target is None else (*local, f"git push {shlex.quote(target)} {name}")
    return (
        f"on {shlex.quote(default)}: git merge --no-ff {name} && git push {remote} "
        f"{shlex.quote(default)}",
        daemon_cli_command_for_docs("delete-branch", name),
    )
