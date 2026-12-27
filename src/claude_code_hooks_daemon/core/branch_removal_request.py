"""Filing a branch for the no-value removal vote, and who may ask for it (Plan 00665 F1, A7).

:func:`file_removal` is what a stopping sub-agent's guard does with an unmerged branch
nothing else disposes of: it files the request of Plan 00620's route (``branch-reject
request``) instead of demanding a push. Filing deletes nothing: the vote does, later.

:func:`requester_refusal` is the seat rule of the same request (owner ruling O5): the
coordinator may request any branch; a worker seat a branch whose creator record names
that seat or its sub-agents (:func:`core.branch_records.creator_names_session`), or a
branch with no creator record at all (#764). A seat that cannot be determined is told to
retry, never that it is "not a coordinator".
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import yaml

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_cleanup, branch_reject, worktree_vote
from claude_code_hooks_daemon.core.branch_creation import (
    LABELS_RELATIVE_PATH,
    WorkGroup,
    labels_snapshot,
    read_pools,
)
from claude_code_hooks_daemon.core.branch_delete_decision import (
    never_a_candidate,
    standard_refusals,
)
from claude_code_hooks_daemon.core.branch_inventory import Pool
from claude_code_hooks_daemon.core.branch_records import (
    creator_names_session,
    has_creator_record,
)
from claude_code_hooks_daemon.core.upstream_held import other_remotes
from claude_code_hooks_daemon.core.worktree_snapshot import Snapshot, SnapshotError, put_back
from claude_code_hooks_daemon.utils import git_sync
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import branch_ref
from claude_code_hooks_daemon.utils.remote_refs import LazyRemoteRefs
from claude_code_hooks_daemon.utils.teamchat_seat import (
    ROLE_COORDINATOR,
    ProbeReason,
    RoleKind,
    SeatContext,
    SeatState,
)

logger = logging.getLogger(__name__)

#: What a seat that cannot be read is told; the probe may answer next time.
SEAT_UNDETERMINED: Final[str] = "could not determine the seat, retry"

#: Why an unattended agent branch is filed (vote 1, quoted to the reviewers on one line).
AGENT_BRANCH_REASONS: Final[str] = (
    "Sub-agent branch left behind: its agent stopped with commits no remote holds and no "
    "merge, park or hand-off; nothing else disposes of it."
)


class RemovalNotFiled(RuntimeError):
    """The branch could not be filed for the vote; the message says why."""


@dataclass(frozen=True)
class FiledRemoval:
    """A branch filed for the vote: which vote, and the nonce of each stored request."""

    vote: int
    nonces: tuple[str, ...]
    #: True when a request for this tip was already on file, so none was added.
    already_filed: bool = False


def _removal_shrinks_open_pool(
    work: tuple[WorkGroup, ...], branch: str, remote: str, branches: BranchesConfig
) -> bool:
    """True when removing the ref ``branch`` (of scope ``remote``) takes its work out of the pool.

    The work must be a member of the open pool, and the ref must be the only ref that
    joins it: a name or a same-tip alias that stays, or a twin on the other side
    (a remote copy of a local branch, or the reverse), keeps the work open.
    """
    if remote and remote != branches.remote:
        return False
    for group in work:
        if branch not in group.names:
            continue
        if group.names != {branch}:
            return False
        return not group.on_remote if not remote else group.on_remote and not group.on_local
    return False


def open_pool_reader(
    repo: Path, branches: BranchesConfig
) -> Callable[[str, str], tuple[int, int] | None]:
    """A reader of the open branch pool for one removal, as ``(count, cap)``.

    The pool is read as the creation guard reads it (:func:`branch_creation.read_pools`,
    with the same labels snapshot) and the cap is ``branches.wip.cap`` as
    :meth:`BranchesConfig.effective_wip_cap` resolves it. The reader answers None, so
    the removal counts toward the brake, when the refs cannot be read, when the pool is
    not counted (``wip.mode: off``) and when the removal would not shrink the open pool
    (:func:`_removal_shrinks_open_pool`).
    """

    def read(branch: str, remote: str) -> tuple[int, int] | None:
        try:
            if branches.wip.mode == "off":
                return None
            labels = labels_snapshot(repo / LABELS_RELATIVE_PATH)
            if labels is None:
                # A label can be what marks a branch cleanable, so a snapshot that is
                # absent or unreadable cannot tell which branches are open work.
                return None
            reading = read_pools(repo, branches, labels=labels)
            if not _removal_shrinks_open_pool(
                tuple(reading.groups[Pool.OPEN]), branch, remote, branches
            ):
                return None
            return reading.counts[Pool.OPEN], branches.effective_wip_cap()
        except Exception as exc:  # an unreadable pool must leave the removal counted, not fail it
            log_and_continue(
                logger,
                exc,
                reason="a removal made while the pool cannot be read counts toward the brake",
                level=logging.WARNING,
            )
            return None

    return read


def text_scanner(main: Path) -> Callable[[str], str | None]:
    """The project's sensitive-content rules as a reader of one text.

    ``main`` is the main checkout: the gitignored word list exists only there. Rules that
    cannot be read are a finding of their own, so nothing unchecked reaches the ledger.
    """

    def scan(text: str) -> str | None:
        # Imported here: the handler modules import this package.
        from claude_code_hooks_daemon.handlers.pre_tool_use.sensitive_content import (
            configured_scanner,
        )

        try:
            finding = configured_scanner(main)(text)
        except (ImportError, RuntimeError, OSError, ValueError, yaml.YAMLError) as exc:
            log_and_continue(
                logger,
                exc,
                reason="the unread rules are reported as a finding, so the text is not stored",
                level=logging.WARNING,
            )
            finding = f"could not be checked against the project's rules ({type(exc).__name__})"
        return finding

    return scan


def reject_route(
    repo: Path, branches: BranchesConfig, default_ref: str, *, fetch: bool = False
) -> tuple[branch_reject.RejectRoute | None, str]:
    """The no-value route, or None and why it cannot be built (no main checkout).

    The state store lives under the MAIN checkout, so building the route fails on a bare
    repository or one with no main checkout. ``fetch`` is for a route that issues a vote
    request: it refreshes the bases first (:func:`measurement_refs`). A delete never
    fetches, since moving the remote-tracking refs would change what it proves.
    """
    config = branches.reject
    try:
        main = branch_reject.main_checkout(repo)
    except branch_reject.RejectError as exc:
        return None, str(exc)
    store_root = main / config.state_dir
    fetched, also, unread = measurement_refs(repo, branches, default_ref, fetch=fetch)
    route = branch_reject.RejectRoute(
        store=branch_reject.RejectStore(store_root),
        ledger_path=repo / config.ledger_path,
        config=config,
        now=time.time(),
        default_ref=default_ref,
        also_refs=also,
        upstream_remotes=other_remotes(repo, branches.remote) if fetch else (),
        bases_fetched=fetched,
        bases_unread=unread,
        completion_days=branch_reject.completion_days(branches),
        open_pool=open_pool_reader(repo, branches),
        scan_text=text_scanner(main),
    )
    return route, ""


def measurement_refs(
    repo: Path, branches: BranchesConfig, default_ref: str, *, fetch: bool = True
) -> tuple[bool, tuple[str, ...], str]:
    """The refs besides the local default the vote measures against (#908), fetched first.

    The remote's copy of the default and every integration line, local and remote
    (:func:`branch_cleanup.cleanup_targets`): work held on any of them is not the
    branch's own, so a stale local default or a release line holding the work no
    longer reads as unmerged. The fetch (only with ``fetch``) is additive and bounded;
    its answer is returned so the prompt can say the refs are as last fetched when it
    failed. Without ``fetch`` the answer is False: the refs are as last fetched.

    The third value is empty, or why those refs could not be read (#963): the vote is
    then measured against the local default alone, and the prompt says so.
    """
    fetched = git_sync.fetch_all(repo) if fetch else False
    try:
        targets = branch_cleanup.cleanup_targets(repo, branches, default_ref)
    except RuntimeError as exc:
        log_and_continue(
            logger,
            exc,
            reason="the vote then measures against the local default alone, and its prompt says so",
            level=logging.WARNING,
        )
        return fetched, (), str(exc) or type(exc).__name__
    local = {default_ref, branch_ref(default_ref)}
    return fetched, tuple(ref for ref in targets if ref not in local), ""


def file_removal(
    repo: Path, branches: BranchesConfig, name: str, *, reasons: str = AGENT_BRANCH_REASONS
) -> FiledRemoval:
    """Store the vote request for the local branch ``name``; delete nothing.

    The branch is classified as ``delete-branch`` would, except that the worktree holding
    it is ignored (the agent's own isolation worktree is removed before any delete, which
    classifies again). Only an ``unproven`` branch is filed. A request already on file for
    the same tip is not repeated.

    Raises:
        RemovalNotFiled: the default is unknown, the branch is not unproven, or the route
            refuses or cannot read a fact.
    """
    from claude_code_hooks_daemon.daemon import branch_safety

    default = git_sync.resolve_default_branch(branches, repo)
    if default is None:
        raise RemovalNotFiled("the default branch cannot be determined; set branches.default")
    never = never_a_candidate(name, branches, default)
    if never is not None:
        raise RemovalNotFiled(f"{name} {never}")
    verdict = branch_safety.classify_branch(
        repo,
        name,
        protected_ref=default,
        protected_names=(*branches.protected_names, *branches.exempt, default),
        refusals=standard_refusals(repo, remote=branches.remote),
        targets=branch_cleanup.default_targets(repo, branches, default),
        ignore_worktree=True,
        line_names=branches.integration_lines,
        line_targets=branch_cleanup.default_targets(repo, branches, default),
        remote_listing=LazyRemoteRefs(repo, branches.remote),
    )
    if verdict.refusal is not None:
        raise RemovalNotFiled(f"{name}: {verdict.detail}")
    if verdict.tier != branch_safety.TIER_UNPROVEN:
        raise RemovalNotFiled(f"{name} is proven ({verdict.tier}); it needs no vote")
    route, unavailable = reject_route(repo, branches, default, fetch=True)
    if route is None:
        raise RemovalNotFiled(f"the no-value route is unavailable here: {unavailable}")
    try:
        tip = branch_reject.branch_tip(repo, name)
        waiting = [
            request.nonce
            for request in route.store.requests()
            if request.branch == name and request.tip == tip and not request.remote
        ]
        if waiting:
            return FiledRemoval(vote=0, nonces=tuple(waiting), already_filed=True)
        issued = branch_reject.issue_requests(repo, name, route, reasons=reasons)
    except branch_reject.RejectError as exc:
        raise RemovalNotFiled(f"{name}: {exc}") from exc
    return FiledRemoval(
        vote=issued[0].request.vote, nonces=tuple(item.request.nonce for item in issued)
    )


@dataclass(frozen=True)
class VotedChanges:
    """A vote that lets one worktree go with its uncommitted changes, not yet used up."""

    approval: branch_reject.RemovalApproval
    route: branch_reject.RejectRoute
    #: The changes the vote judged.
    state: Snapshot

    def describe(self) -> str:
        """How a report names this proof."""
        return (
            f"its {len(self.approval.verdicts[0].inventory.paths)} changed file(s) were judged "
            f"no value by the vote on {self.approval.tip[:12]}"
        )

    def use(self) -> None:
        """Record the removal, which uses the vote up; raises RejectError when it cannot."""
        branch_reject.record_removal(self.approval, self.route)

    def put_back(self, worktree: Path) -> None:
        """Take exactly the judged changes away; raises SnapshotError at any other content."""
        put_back(worktree, self.state)


def voted_changes(repo: Path, branches: BranchesConfig, name: str) -> VotedChanges:
    """The vote on the worktree ``name`` in the state it has now (GitHub #1199).

    Raises:
        RejectRefusedError: No vote on exactly this state lets it go.
        RejectError: A fact could not be read.
    """
    subject = worktree_vote.subject_of(name)
    store = branch_reject.RejectStore(branch_reject.main_checkout(repo) / branches.reject.state_dir)
    # Asked first: every sweep judges every changed worktree, and reading one costs its size.
    if not store.verdicts_named(subject):
        raise branch_reject.RejectRefusedError("none is on file")
    default = git_sync.resolve_default_branch(branches, repo)
    if default is None:
        raise branch_reject.RejectError("the default branch cannot be determined")
    route, unavailable = reject_route(repo, branches, default)
    if route is None:
        raise branch_reject.RejectError(unavailable)
    try:
        state = worktree_vote.state_of(repo, subject)
    except SnapshotError as exc:
        raise branch_reject.RejectError(str(exc)) from exc
    approval = branch_reject.approve_removal(
        repo, subject, state.commit, route, default_ref=default
    )
    return VotedChanges(approval, route, state)


def requester_refusal(repo: Path, name: str, *, session_id: str, seat: SeatContext) -> str | None:
    """Why this seat may not request the removal of ``name``; None when it may (ruling O5).

    No team means no seat rule (any session may ask, as before). A coordinator in any
    held team may ask for any branch. A worker, or any other declared role, for a branch
    whose creator record names its session, or for a branch with no creator record at all
    (#764: the record is lost with the local branch and was never written for older
    branches, and the vote that follows is unchanged, so nobody's branch is left without
    a route). A branch recorded to another seat stays refused. A probe that gave no answer, or a
    role that cannot be read, refuses with :data:`SEAT_UNDETERMINED`: it says nothing
    about the seat being a worker.
    """
    if seat.state is SeatState.ABSENT and seat.reason is not ProbeReason.TEAM_UNCONFIRMED:
        return None
    if seat.state is not SeatState.RESOLVED:
        return SEAT_UNDETERMINED
    answers = [seat.role_for_team(team) for team in seat.teams_held()]
    if any(answer.holds_role(ROLE_COORDINATOR) for answer in answers):
        return None
    if any(answer.kind is RoleKind.UNKNOWN for answer in answers):
        return SEAT_UNDETERMINED
    try:
        recorded = has_creator_record(repo, name)
        owned = recorded and creator_names_session(repo, name, session_id)
    except RuntimeError as exc:
        return f"could not read the creator record of {name} ({exc}), retry"
    if not recorded or owned:
        return None
    return (
        f"this seat is not a coordinator and the creator record of {name} names another seat; "
        "a worker seat may request the removal only of its own branches or of a branch with "
        "no creator record"
    )
