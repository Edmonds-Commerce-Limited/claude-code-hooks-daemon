"""The Stop and SubagentStop branch decision (Plan 00558 Task 4.4, DESIGN.md sections 4 and 6).

:func:`decide_stop` turns the judgement of :mod:`core.branch_stop_guard` into
what a stop handler returns: a deny reason (at most ``MAX_STOP_BLOCKS`` times
per stopping identity, after which the guard gives way and records the branches
(as left unpushed when unpushed commits are a branch's only finding, otherwise as
abandoned); stops refused only on own harness-directory branches have a second
budget of the same size until Plan 00656 R4 dropped the hand-over) and context lines. The main thread also gets a once-an-hour line
naming branches idle at the noisy dormancy stage or later. Both handlers share
this function so the rules cannot drift apart.
"""

from __future__ import annotations

import logging
import re
import shlex
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.constants.branch_guard import BRANCH_LIMIT_PRINCIPLE, VALID_ROUTES
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core.branch_cleanup import sweep_clean_line
from claude_code_hooks_daemon.core.branch_inventory import (
    BranchInventory,
    BranchInventoryError,
    DormancyStage,
    build_inventory,
)
from claude_code_hooks_daemon.core.branch_keep import kept_branch_names
from claude_code_hooks_daemon.core.branch_ladder import ladder_notice_keyed
from claude_code_hooks_daemon.core.branch_open_pr_record import (
    OPEN_PR_RECORD_FILENAME,
    read_open_pr_record,
)
from claude_code_hooks_daemon.core.branch_stop_guard import (
    FilingOutcome,
    StopCheck,
    StopFinding,
    judge_stop,
)
from claude_code_hooks_daemon.core.branch_sweep import dormant_action
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.load_scaling import scaled_timeout
from claude_code_hooks_daemon.utils.session_load import (
    LiveAgent,
    finished_agents,
    finished_task_ids,
    live_agents,
)
from claude_code_hooks_daemon.utils.spend_ledger import read_state, state_path, write_state
from claude_code_hooks_daemon.utils.transcript_tail import subagents_dir

if TYPE_CHECKING:
    from claude_code_hooks_daemon.core.branch_removal_request import FiledRemoval

logger = logging.getLogger(__name__)

#: Stops denied per stopping identity before the guard gives way.
MAX_STOP_BLOCKS: Final[int] = 3
#: Spend-ledger state kind holding the block count and the noisy-line clock.
STATE_KIND: Final[str] = "branch-stop-guard"
#: The noisy line appears at most this often per session.
NOISY_INTERVAL_SECONDS: Final[float] = 3600.0
#: A running release owns the repository state; the guard stands aside.
RELEASE_STATE_FILENAME: Final[str] = "release-state.json"

_MAIN_KEY: Final[str] = "main"
#: State key: the block counter (capped at ``MAX_STOP_BLOCKS``).
_BLOCKS_KEY: Final[str] = "blocks"
_NOISY_STAGES: Final[frozenset[DormancyStage]] = frozenset(
    {DormancyStage.NOISY, DormancyStage.BLOCK}
)
_MAX_NOISY_NAMES: Final[int] = 10
#: State key: when the worktree verdict line was last read.
_WORKTREES_KEY: Final[str] = "worktrees_last"
#: Branches whose only finding is "no remote holds the commits": nothing is lost.
_UNPUSHED_KEY: Final[str] = "unpushed"
_UNPUSHED_RECORD: Final[str] = "left unpushed"
_UNPUSHED_TRUTH: Final[str] = (
    "The work is intact locally; what is missing is a merge, or a branch-park with a reason."
)
#: State key: the branches the last stop let through as in flight with a live agent.
_IN_FLIGHT_KEY: Final[str] = "in_flight"
#: State key: the advisory branch lines this session was last told at a stop (#391).
_ADVICE_KEY: Final[str] = "advice_told"
#: State key: this session has been given the branch-limit paragraph (Plan 00668 Task 2.2).
_PRINCIPLE_KEY: Final[str] = "principle_told"
#: The main thread's id on a touch record.
_MAIN_TOUCH: Final[str] = ""
_LEAVE_IT_TO_THE_AGENT: Final[str] = (
    "wait for that agent to finish, stop it (TaskStop), or have it commit its own work"
)


@dataclass(frozen=True)
class StopDecision:
    """``reason`` is the deny text, or None to allow; ``context`` is non-blocking output."""

    reason: str | None
    context: tuple[str, ...]


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _describe(finding: StopFinding) -> list[str]:
    note = f" ({finding.note})" if finding.note else ""
    lines = [f"  - {finding.branch}: {finding.check.value} (tip {finding.tip[:12]}){note}"]
    lines.extend(f"      {command}" for command in finding.commands)
    return lines


def _principle(state: dict[str, Any]) -> str:
    """The branch-limit paragraph the first time this session meets it, then a citation.

    Plan 00668 Task 2.2: the paragraph rode every stop block and every noisy-stage line.
    It is given once per session; later ones name the rule and keep the valid routes,
    which are what the agent acts on, dropping only the prose before them.
    """
    if state.get(_PRINCIPLE_KEY):
        return (
            f"{RuleID.BRANCH_STOP_GUARD}: the branch limit exists so work finishes, "
            f"never so it disappears. {VALID_ROUTES}"
        )
    state[_PRINCIPLE_KEY] = True
    return BRANCH_LIMIT_PRINCIPLE


def _deny_reason(
    findings: list[StopFinding],
    tips: dict[str, str],
    *,
    block: int,
    handoff: bool,
    principle: str = BRANCH_LIMIT_PRINCIPLE,
) -> str:
    lines = ["BRANCHES LEFT BEHIND: this stop leaves branch work unfinished."]
    for finding in findings:
        lines.extend(_describe(finding))
    merged = [finding for finding in findings if finding.check == StopCheck.MERGED]
    if merged:
        lines.append(sweep_clean_line(remote=any(finding.on_remote for finding in merged)))
    if handoff:
        lines.append("Handoff: record these in the handoff note (branch @ tip):")
        lines.extend(f"  {name} @ {tip}" for name, tip in sorted(tips.items()))
    if all(finding.check == StopCheck.UNPUSHED for finding in findings):
        lines.append(
            f"Block {block} of {MAX_STOP_BLOCKS}; after that the stop is allowed and the "
            f"branches are recorded as {_UNPUSHED_RECORD}. {_UNPUSHED_TRUTH}"
        )
    else:
        lines.append(
            f"Block {block} of {MAX_STOP_BLOCKS}; after that the stop is allowed and the "
            f"branches are recorded as abandoned (or as {_UNPUSHED_RECORD} where unpushed "
            "commits are a branch's only finding)."
        )
    lines.append(principle)
    return "\n".join(lines)


def _record_given_way(state: dict[str, Any], blocking: list[StopFinding]) -> list[str]:
    """Record the branches a stop is let through on, and the context lines saying so.

    A branch whose only finding is unpushed commits is recorded under ``unpushed``
    with what is true (the work is intact locally; a push or a park is missing); any
    other branch is recorded under ``abandoned``.
    """
    unpushed_only = {f.branch for f in blocking} - {
        f.branch for f in blocking if f.check != StopCheck.UNPUSHED
    }
    abandoned = sorted({f.branch for f in blocking} - unpushed_only)
    lines: list[str] = []
    if unpushed_only:
        names = sorted(unpushed_only)
        state[_UNPUSHED_KEY] = names
        logger.warning("branch_stop_guard: left unpushed at stop: %s", ", ".join(names))
        lines.append(
            f"Branches {_UNPUSHED_RECORD} at stop after {MAX_STOP_BLOCKS} blocks: "
            + ", ".join(names)
            + f". {_UNPUSHED_TRUTH}"
        )
    if abandoned:
        state["abandoned"] = abandoned
        logger.warning("branch_stop_guard: abandoned at stop: %s", ", ".join(abandoned))
        lines.append(
            f"Branches abandoned at stop after {MAX_STOP_BLOCKS} blocks: " + ", ".join(abandoned)
        )
    return lines


def _noisy_line(inventory: BranchInventory, state: dict[str, Any]) -> str | None:
    names = sorted(
        name for name, record in inventory.records.items() if record.dormancy_stage in _NOISY_STAGES
    )
    if not names:
        return None
    shown = names[:_MAX_NOISY_NAMES]
    more = len(names) - _MAX_NOISY_NAMES
    lines = [
        "Idle branches at the noisy dormancy stage or later: unfinished work. This session "
        "should take this work on now, before starting anything new.",
        _principle(state),
    ]
    lines.extend(f"  {name}: {dormant_action(name)}" for name in shown)
    if more > 0:
        lines.append(f"  (and {more} more; see `branch-sweep`)")
    return "\n".join(lines)


def _noisy_context(
    inventory: BranchInventory, state: dict[str, Any], *, now: float
) -> tuple[str, ...]:
    last = state.get("noisy_last")
    if isinstance(last, (int, float)) and now - last < NOISY_INTERVAL_SECONDS:
        return ()
    line = _noisy_line(inventory, state)
    if line is None:
        return ()
    state["noisy_last"] = now
    return (line,)


def _worktree_context(
    repo: Path, branches: BranchesConfig, state: dict[str, Any], *, now: float
) -> tuple[str, ...]:
    """Plan 00646 Task 3.1: worktrees by verdict, at most once per ``NOISY_INTERVAL_SECONDS``.

    The read spends git time, so a common stop must not pay it every time: the
    attempt itself is throttled, whether or not it found anything to say. Context
    only, read after the decision, and it cannot raise.
    """
    last = state.get(_WORKTREES_KEY)
    if isinstance(last, (int, float)) and now - last < NOISY_INTERVAL_SECONDS:
        return ()
    state[_WORKTREES_KEY] = now
    # Loaded when the worktrees are read, not when the stop handler is registered (startup budget).
    from claude_code_hooks_daemon.core.worktree_judging import worktree_summary_lines

    line_budget = scaled_timeout(
        Timeout.STOP_WORKTREE_LINE_BUDGET, Timeout.STOP_WORKTREE_LINE_BUDGET_MAX
    )
    return tuple(
        worktree_summary_lines(
            repo,
            branches,
            budget_seconds=min(branches.sweep.budget_ms / 1000, line_budget),
        )
    )


def stop_guard_budget() -> float:
    """The guard's git budget for one stop: the idle base scaled by host load (#767).

    Bounded by ``GIT_STOP_GUARD_BUDGET_MAX``, which the Stop chain's deadline can afford
    alongside the inventory and the other Stop handlers.
    """
    return scaled_timeout(Timeout.GIT_STOP_GUARD_BUDGET, Timeout.GIT_STOP_GUARD_BUDGET_MAX)


def live_session_agents(
    untracked: Path,
    *,
    session_id: str,
    agent_id: str | None,
    transcript_path: str,
    background_tasks: object,
    now: float,
    deadline: float,
    only: frozenset[str] | None = None,
    limit: int | None = None,
) -> tuple[LiveAgent, ...]:
    """The session's sub-agents verifiably still working, the stopping agent excluded (N758).

    Read from daemon state only: an ``agent-<id>.jsonl`` transcript in the session's
    sub-agent directory that moved within ``Timeout.STOP_GUARD_AGENT_SILENCE``, whose
    turn has not ended, which passes the ``strict`` reading, and which neither the
    recorded ``background_tasks`` nor this payload's reports as no longer running.
    ``only``, ``limit`` and the monotonic ``deadline`` bound the reads. No transcript
    path means no reading, so the stop is judged as it always was.
    """
    directory = subagents_dir(transcript_path, session_id)
    if directory is None:
        return ()
    # The stopping agent is excluded with the finished ones, before any read.
    excluded = (
        finished_agents(untracked, session_id)
        | (finished_task_ids(background_tasks) or frozenset())
        | ({agent_id} if agent_id else frozenset())
    )
    live = live_agents(
        directory,
        liveness_seconds=Timeout.STOP_GUARD_AGENT_SILENCE,
        now=now,
        finished=excluded,
        strict=True,
        only=only,
        limit=limit,
        deadline=deadline,
    )
    return tuple(live)


def _label(agent: LiveAgent) -> str:
    return f"{agent.name} ({agent.agent_id})" if agent.name else agent.agent_id


def _labels(agents: tuple[LiveAgent, ...]) -> str:
    return ", ".join(_label(agent) for agent in agents)


def _authors(dirty: list[StopFinding], touched_by: dict[str, frozenset[str]]) -> frozenset[str]:
    """The sub-agent ids on the dirty branches' touch records.

    The main thread's empty id is left out: a transcript file named ``agent-.jsonl``
    would otherwise read as the lead's own touch being a live sub-agent.
    """
    ids: set[str] = set()
    for finding in dirty:
        ids |= touched_by.get(finding.branch, frozenset())
    return frozenset(ids - {_MAIN_TOUCH})


def _in_flight(
    dirty: list[StopFinding],
    touched_by: dict[str, frozenset[str]],
    live: tuple[LiveAgent, ...],
) -> dict[str, tuple[LiveAgent, ...]]:
    """Each dirty branch a live sub-agent of the session touched, with those agents."""
    flying: dict[str, tuple[LiveAgent, ...]] = {}
    for finding in sorted(dirty, key=lambda f: f.branch):
        authors = touched_by.get(finding.branch, frozenset())
        agents = tuple(agent for agent in live if agent.agent_id in authors)
        if agents:
            flying[finding.branch] = agents
    return flying


def _in_flight_line(branch: str, agents: tuple[LiveAgent, ...]) -> str:
    return (
        f"Branch in flight (not abandoned): {branch}: its dirty worktree belongs to a live "
        f"agent of this session: {_labels(agents)}. Do not stage or commit its files from "
        f"here; {_LEAVE_IT_TO_THE_AGENT}. Any other finding on the branch still stands."
    )


def _shared_tree_remedies(finding: StopFinding, live: tuple[LiveAgent, ...]) -> StopFinding:
    """A dirty finding's remedies when another agent of the session is live: never ``add -A``.

    A blanket add would sweep that agent's half-done files into this commit. Only a
    ``DIRTY`` finding carries a ``worktree``, so any other finding is returned as is.
    """
    if not live or finding.worktree is None:
        return finding
    tree = shlex.quote(str(finding.worktree))
    return replace(
        finding,
        commands=(
            f"a live agent of this session ({_labels(live)}) may hold some of these files: "
            f"stage only your own, by name: git -C {tree} add -- <path>...",
            f"git -C {tree} commit",
            f"or {_LEAVE_IT_TO_THE_AGENT}",
        ),
    )


def _live_reading(
    blocking: list[StopFinding],
    touched_by: dict[str, frozenset[str]],
    untracked: Path,
    *,
    session_id: str,
    agent_id: str | None,
    transcript_path: str,
    background_tasks: object,
    now: float,
) -> tuple[dict[str, tuple[LiveAgent, ...]], tuple[LiveAgent, ...]]:
    """``(in-flight branches, live agents a held dirty finding's remedies must respect)``.

    Nothing is read unless a dirty finding would hold the stop. The dirty branches'
    authors are read first; only when a dirty finding is still held is one more live
    agent looked for, to keep ``add -A`` out of its remedies. Every read shares one
    ``Timeout.STOP_GUARD_LIVE_AGENT_READ_BUDGET``.
    """
    dirty = [f for f in blocking if f.check == StopCheck.DIRTY]
    if not dirty:
        return {}, ()
    deadline = time.monotonic() + Timeout.STOP_GUARD_LIVE_AGENT_READ_BUDGET

    def read(only: frozenset[str] | None, limit: int | None) -> tuple[LiveAgent, ...]:
        return live_session_agents(
            untracked,
            session_id=session_id,
            agent_id=agent_id,
            transcript_path=transcript_path,
            background_tasks=background_tasks,
            now=now,
            deadline=deadline,
            only=only,
            limit=limit,
        )

    authors = _authors(dirty, touched_by)
    live = read(authors, None) if authors else ()
    flying = _in_flight(dirty, touched_by, live)
    if live or all(f.branch in flying for f in dirty):
        return flying, live
    return flying, read(None, 1)


def _record_in_flight(state: dict[str, Any], flying: dict[str, tuple[LiveAgent, ...]]) -> bool:
    """Record the in-flight branches, or clear an older record; True when ``state`` changed."""
    if flying:
        names = sorted(flying)
        logger.info("branch_stop_guard: in flight with a live agent at stop: %s", ", ".join(names))
        state[_IN_FLIGHT_KEY] = names
        return True
    return state.pop(_IN_FLIGHT_KEY, None) is not None


def branch_cited(name: str, headline: str) -> bool:
    """Whether ``headline`` names ``name`` as a whole token (Plan 00656 R6).

    The name must not touch a word character, ``-``, ``/`` or ``.`` on either side
    (a ``.`` ending a sentence is fine), so ``plan-1`` is not cited by ``plan-10``,
    ``origin/plan-1`` or ``plan-1.x``. Whitespace, quotes, backticks and other
    punctuation bound a name.
    """
    if not name:
        return False
    pattern = rf"(?<![\w./-]){re.escape(name)}(?![\w/-])(?!\.[\w/-])"
    return re.search(pattern, headline) is not None


def _without_cited_over_cap(
    blocking: list[StopFinding],
    waiting_headlines: Callable[[], Sequence[str] | None] | None,
) -> list[StopFinding]:
    """Drop the over-cap findings when an open human question cites every one of them.

    R6, all or nothing: a single over-cap branch no waiting question names keeps them
    all. An unknown reading (``None``) or no reader drops nothing, so this only ever
    loosens and every other finding is untouched. The reader is called only when there
    is an over-cap finding to judge.
    """
    over_cap = [f for f in blocking if f.check == StopCheck.OVER_CAP]
    if waiting_headlines is None or not over_cap:
        return blocking
    try:
        headlines = waiting_headlines()
    except Exception as exc:
        log_and_continue(
            logger,
            exc,
            reason="the waiting questions could not be read, so there is no over-cap exit "
            "and the stop stays blocked",
        )
        return blocking
    if headlines is None:
        return blocking
    if not all(any(branch_cited(f.branch, h) for h in headlines) for f in over_cap):
        return blocking
    logger.info(
        "branch_stop_guard: over-cap branches cited by an open question: %s",
        ", ".join(f.branch for f in over_cap),
    )
    return [f for f in blocking if f.check != StopCheck.OVER_CAP]


def file_removal(repo: Path, branches: BranchesConfig, name: str) -> FiledRemoval:
    """File ``name`` for the removal vote; imported late so handler discovery stays light.

    ``branch_removal_request`` imports ``branch_reject``, which discovery must not load.
    """
    from claude_code_hooks_daemon.core import branch_removal_request

    return branch_removal_request.file_removal(repo, branches, name)


def _removal_filer(repo: Path, branches: BranchesConfig) -> Callable[[str], FilingOutcome]:
    """The stopping sub-agent's way to file a branch for the removal vote (Plan 00665 F1).

    Filing stores a request and deletes nothing. A refusal or a fact git cannot read is an
    outcome, not an error: the guard then keeps its push finding for that branch.
    """

    def file_branch(name: str) -> FilingOutcome:
        from claude_code_hooks_daemon.core.branch_removal_request import RemovalNotFiled

        try:
            filed = file_removal(repo, branches, name)
        except RemovalNotFiled as exc:
            return FilingOutcome(False, str(exc))
        verb = "already on file" if filed.already_filed else f"vote {filed.vote} filed"
        return FilingOutcome(
            True,
            f"{verb} for the no-value removal vote (request {', '.join(n[:8] for n in filed.nonces)});"
            " nothing is pushed or deleted before the vote ends",
        )

    return file_branch


def _unjudged_line(reason: str) -> str:
    """The context line for a stop the guard could not fully judge (N652).

    A guard that cannot judge allows the stop: holding a session on the guard's own
    failure would trap it. The allowance is stated, with its reason, never silent.
    """
    return (
        f"Branch stop guard: some branches could not be judged ({reason}); the stop is "
        "allowed rather than held on a failure to judge, so check `git branch -vv` and "
        "`git status` yourself"
    )


def decide_stop(
    repo: Path,
    branches: BranchesConfig,
    untracked: Path,
    *,
    session_id: str,
    agent_id: str | None,
    handoff: bool,
    now: float,
    transcript_path: str = "",
    background_tasks: object = None,
    agent_cwd: Path | None = None,
    waiting_headlines: Callable[[], Sequence[str] | None] | None = None,
) -> StopDecision:
    """Judge a stop; every failure to judge allows the stop rather than holding it.

    ``waiting_headlines`` reads the headlines of the team's waiting human questions
    (``None`` when unknown); see :func:`_without_cited_over_cap` for the R6 exit.

    ``transcript_path`` and ``background_tasks`` come from the stop payload and feed
    :func:`live_session_agents`: a branch a live sub-agent of the session touched is
    in flight (reported, never held or recorded as abandoned), and while any such
    agent is live no remedy stages a whole worktree. ``agent_cwd`` locates a stopping
    sub-agent's own worktree (:func:`judge_stop`).
    """
    allow = StopDecision(None, ())
    if branches.stop_guard.mode == "off" or (untracked / RELEASE_STATE_FILENAME).exists():
        return allow
    try:
        inventory = build_inventory(repo, branches)
    except BranchInventoryError as exc:
        log_and_continue(
            logger,
            exc,
            reason="branch_stop_guard: the branches cannot be listed, so none can be judged; "
            "the stop is allowed rather than held on a git failure",
        )
        return StopDecision(None, (_unjudged_line(f"the branches cannot be listed ({exc})"),))
    judgement = judge_stop(
        repo,
        inventory,
        branches,
        session_id=session_id,
        agent_id=agent_id,
        handoff=handoff,
        budget=stop_guard_budget(),
        agent_cwd=agent_cwd,
        file_removal=_removal_filer(repo, branches) if agent_id is not None else None,
        handed=read_open_pr_record(untracked / OPEN_PR_RECORD_FILENAME, now=now),
    )
    state_file = state_path(untracked, session_id, STATE_KIND, agent_id or _MAIN_KEY)
    state = read_state(state_file)
    # Plan 00656 R4: no branch is handed over to a running agent. A work-queue record,
    # a lock or a harness directory is a claim, and a claim never counts: every branch
    # is merged, parked or open, read from git.
    findings = list(judgement.findings)
    blocking = [f for f in findings if not f.advisory]
    # #391: a branch a standing completion record holds is still open work (D7), but
    # it is proven to need keeping, so no advisory line names it. Blocking is unchanged.
    kept = kept_branch_names(repo, branches, inventory.default_branch, now) if findings else ()
    advisory = [f for f in findings if f.advisory and f.branch not in kept]
    flying, live = _live_reading(
        blocking,
        judgement.touched_by,
        untracked,
        session_id=session_id,
        agent_id=agent_id,
        transcript_path=transcript_path,
        background_tasks=background_tasks,
        now=now,
    )
    # Only the dirty finding is the live agent's; any other finding on its branch (a
    # push, a merged leftover, a cap) is still owed.
    blocking = [
        _shared_tree_remedies(f, live)
        for f in blocking
        if not (f.check == StopCheck.DIRTY and f.branch in flying)
    ]
    # The reading is only worth its teamchat call when a block would be issued: not in
    # warn mode, and not once the guard has given way.
    blocks = _int(state.get(_BLOCKS_KEY))
    if branches.stop_guard.mode != "warn" and blocks < MAX_STOP_BLOCKS:
        blocking = _without_cited_over_cap(blocking, waiting_headlines)
    advice: list[str] = [
        f"Branch {'handed over' if f.check == StopCheck.HANDED_TO_PR else 'left behind (advisory)'}"
        f": {f.branch}: {f.check.value}" + (f" ({f.note})" if f.note else "")
        for f in advisory
    ]
    context: list[str] = []
    if judgement.incomplete:
        context.append(_unjudged_line(judgement.incomplete_reason or "it did not finish"))
    context.extend(_in_flight_line(name, agents) for name, agents in flying.items())
    state_changed = _record_in_flight(state, flying)
    reason: str | None = None
    if blocking and branches.stop_guard.mode == "warn":
        advice.extend(f"Branch left behind: {f.branch}: {f.check.value}" for f in blocking)
    elif blocking:
        if blocks < MAX_STOP_BLOCKS:
            state[_BLOCKS_KEY] = blocks + 1
            reason = _deny_reason(
                blocking,
                judgement.tips,
                block=blocks + 1,
                handoff=handoff,
                principle=_principle(state),
            )
        else:
            context.extend(_record_given_way(state, blocking))
    if reason is None and agent_id is None:
        context.extend(_noisy_context(inventory, state, now=now))
        context.extend(_worktree_context(repo, branches, state, now=now))
    if state or state_changed:
        write_state(state_file, state)
    ladder: list[str] = []
    ladder_keys: list[str] = []
    if agent_id is None:
        # Plan 00619: the warning ladder, from the first warning up to the block. Context
        # only and read AFTER the decision and its counter are settled and persisted: it
        # holds nothing, and it cannot raise (a failed read is no lines), so the stop
        # decision above is exactly the one it was before the ladder existed.
        ladder, ladder_keys = ladder_notice_keyed(
            repo, branches, session_id=None, throttle=None, now=now
        )
    told_before = state.get(_ADVICE_KEY)
    # #922 review: the record keys on each pool's ladder LEVEL, not its text, which
    # carries the count and branch ages that change with any seat's branch or the day.
    if _told_already(state, advice + ladder_keys):
        advice, ladder = [], []
    if state.get(_ADVICE_KEY) != told_before:
        write_state(state_file, state)
    return StopDecision(reason, tuple(advice + context + ladder))


def forget_told(untracked: Path, session_id: str) -> None:
    """Forget what this session's main thread was told at a stop (#391 review finding 2).

    Called when a compaction or clear drops the context that held it, so the next stop
    says the advice and the branch-limit paragraph in full again. The block counter
    and every other record stay.
    """
    path = state_path(untracked, session_id, STATE_KIND, _MAIN_KEY)
    state = read_state(path)
    if _ADVICE_KEY not in state and _PRINCIPLE_KEY not in state:
        return
    state.pop(_ADVICE_KEY, None)
    state.pop(_PRINCIPLE_KEY, None)
    write_state(path, state)


def _told_already(state: dict[str, Any], lines: list[str]) -> bool:
    """True when this session was last told exactly ``lines``; records them otherwise.

    #391 (the unmet Stop half of Plan 00656 R5): the advisory branch lines and the
    pool ladder repeated on every stop. They are now said once and then held until
    any of them changes; an empty set clears the record, so a pressure that goes and
    comes back is said again. A blocking reason never passes through here.
    """
    if not lines:
        state.pop(_ADVICE_KEY, None)
        return False
    if state.get(_ADVICE_KEY) == lines:
        return True
    state[_ADVICE_KEY] = list(lines)
    return False
