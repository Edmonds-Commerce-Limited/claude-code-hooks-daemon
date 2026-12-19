"""The branch sweep report (Plan 00558 Tasks 2.2 and 2.3, DESIGN.md sections 2-4).

Turns a :class:`~claude_code_hooks_daemon.core.branch_inventory.BranchInventory`
into the three things people read: the ``hooks-daemon branch-sweep`` text, its
``--json`` document, and the short SessionStart summary. Nothing here runs git;
every verdict comes from the inventory, so the CLI and the SessionStart line
cannot disagree.

Fail-closed reading of the inventory: a dormant branch whose containment was
not measured is listed as dormant with "containment not measured", never as
contained (a cleanup candidate) and never silently dropped; an unclassified
branch is listed with its reason; a remote-only merged branch whose proof is an
unpushed local ref gets no delete command.
"""

from __future__ import annotations

import logging
import shlex
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.branch_guard import (
    BRANCH_LIMIT_PRINCIPLE,
    REASONS_ARGUMENT,
    VALID_ROUTES,
    local_fix_routes,
)
from claude_code_hooks_daemon.core.branch_cleanup import sweep_clean_command, sweep_clean_line
from claude_code_hooks_daemon.core.branch_inventory import (
    BranchInventory,
    BranchInventoryError,
    BranchRecord,
    BranchState,
    Containment,
    Pool,
    build_inventory,
    pool_of,
)
from claude_code_hooks_daemon.core.branch_park import EXPIRED_PARK_ROUTES
from claude_code_hooks_daemon.core.branch_records import has_creator_record
from claude_code_hooks_daemon.core.branch_stacks import (
    WorkStack,
    WorkUnit,
    group_stacks,
    open_work_charge,
    stack_line,
)
from claude_code_hooks_daemon.core.ephemeral_branches import expired_unlanded, is_ephemeral
from claude_code_hooks_daemon.core.other_remotes import (
    OTHER_REMOTES_LIST_LIMIT,
    OtherRemoteBranch,
    OtherRemotes,
)
from claude_code_hooks_daemon.core.ownership import HINT_TEXT, OwnershipHint
from claude_code_hooks_daemon.core.stack_bottom import OpenPrState, stack_bottom_verdict
from claude_code_hooks_daemon.core.worktree_side import WorktreeSide, other_side_note
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import AGENT_BRANCH_PREFIX

logger = logging.getLogger(__name__)

#: The report section for stack bottoms the shared rule hands over (Plan 00665 C8).
HANDED_OVER_TITLE = (
    "Handed over (stack bottom held by its child's remote branch; no open pull request "
    "names it, so branch hygiene removes it):"
)

#: Entry lines the SessionStart summary prints before "and N more".
MAX_SUMMARY_LINES = 10

#: Branches single-branch mode never reports: they are not work branches.
_SINGLE_BRANCH_IGNORED = frozenset(
    {BranchState.DEFAULT, BranchState.EXEMPT, BranchState.BOT_OWNED, BranchState.PROTECTED}
)


def _overdue_names(repo: Path, config: BranchesConfig, default: str | None) -> set[str]:
    if default is None:
        return set()
    overdue = expired_unlanded(repo, default, ttl_hours=config.ephemeral_ttl_hours, now=time.time())
    return {branch.name for branch in overdue}


def single_branch_lines(repo: Path, config: BranchesConfig) -> list[str]:
    """The SessionStart lines of a ``branches.mode: single-branch`` repository (Plan 00654).

    Every non-default branch is a violation, except a daemon-made sub-agent branch
    inside its TTL; one past its TTL and not landed is named with the landing fix.
    Nothing in feature-branch mode, and nothing when the branches cannot be read.
    """
    if not config.single_branch:
        return []
    try:
        inventory = build_inventory(repo, config)
        default = inventory.default_branch
        overdue = _overdue_names(repo, config, default)
        lines: list[str] = []
        for name, record in sorted(inventory.records.items()):
            if record.state in _SINGLE_BRANCH_IGNORED or name == default:
                continue
            if record.local_tip is not None and is_ephemeral(repo, name):
                if name in overdue:
                    lines.append(
                        f"  {name}: sub-agent branch past its TTL and not landed; land it on "
                        f"{default} (`git merge --no-ff {name}`), then remove "
                        "its worktree and branch"
                    )
                continue
            where = "local" if record.local_tip is not None else "on the remote only"
            lines.append(f"  {name} ({where}): a named branch in a single-branch repository")
    except (BranchInventoryError, RuntimeError):
        return []
    if not lines:
        return []
    return [
        "Single-branch repository (`branches.mode: single-branch`): commit on the default "
        "branch and push. Branches that should not be here:",
        *lines,
    ]


def sweep_command() -> str:
    """The ``branch-sweep`` invocation, spelled for this install's wrapper."""
    return daemon_cli_command_for_docs("branch-sweep")


def delete_command() -> str:
    """The ``delete-branch`` invocation, spelled for this install's wrapper."""
    return daemon_cli_command_for_docs("delete-branch")


#: The ``branch_count_advisor`` options read for one release as fallbacks, and
#: the ``branches.*`` key that replaces each (DESIGN.md section 1).
LEGACY_OPTION_KEYS: dict[str, str] = {
    "max_open_branches": "branches.wip.cap",
    "behind_main_threshold": "branches.sweep.behind_threshold",
}

#: Keys of every record in the ``--json`` document, in output order.
JSON_RECORD_KEYS: tuple[str, ...] = (
    "name",
    "state",
    "group",
    "local_tip",
    "remote_tip",
    "upstream",
    "worktree",
    "worktree_known",
    "worktree_side",
    "ahead",
    "behind",
    "lines",
    "committed_at",
    "age_days",
    "parked_reason",
    "plan",
    "issue",
    "merged_into",
    "proven_by",
    "reason",
    "same_tip_as",
    "dormancy_stage",
    "containment",
    "contained_in",
    "pool",
    "stale",
    "park_count",
    "kept_reason",
    "kept_by",
    "kept_at",
    "author",
    "author_email",
    "action",
)

_NEVER_WORK = frozenset(
    {
        BranchState.EXEMPT,
        BranchState.DEFAULT,
        BranchState.INTEGRATION_LINE,
        BranchState.PROTECTED,
    }
)
_MERGED = frozenset({BranchState.MERGED_DEFAULT, BranchState.MERGED_LINE})


def _creator_recorded(repo: Path, name: str) -> bool:
    """Whether a creator record exists; unreadable config reads as none, so no orphan is hidden."""
    try:
        return has_creator_record(repo, name)
    except RuntimeError as exc:
        log_and_continue(
            logger,
            exc,
            reason="an unreadable creator record must not hide an orphan: the branch is named",
            level=logging.DEBUG,
        )
        return False


def remote_agent_orphans(repo: Path, inventory: BranchInventory) -> tuple[BranchRecord, ...]:
    """Remote-only, unmerged agent branches no local record accounts for, sorted by name.

    A merged one is left to the merged-remote removal. A local copy or a creator
    record means a local session still owns the branch.
    """
    found: list[BranchRecord] = []
    for name in sorted(inventory.records):
        record = inventory.records[name]
        if record.local_tip is not None or record.remote_tip is None:
            continue
        if record.state in _NEVER_WORK or record.state in _MERGED:
            continue
        if record.state == BranchState.BOT_OWNED or record.proof_state in _MERGED:
            continue
        # is_agent_branch(name) without a record is exactly the name test.
        if not name.startswith(AGENT_BRANCH_PREFIX) or _creator_recorded(repo, name):
            continue
        found.append(record)
    return tuple(found)


def orphan_line(name: str) -> str:
    """One orphan, with the runnable no-value vote that starts its removal (no push, no delete)."""
    vote = daemon_cli_command_for_docs(
        "branch-reject", "request", shlex.quote(name), "--remote-only", REASONS_ARGUMENT
    )
    return (
        f"{name}: agent branch held only on the remote, no local copy or creator record, "
        f"not merged; `{vote}` reviews it for removal"
    )


@dataclass(frozen=True)
class SweepGroups:
    """Records by report group, actionable groups first; each sorted by name."""

    contained_nowhere: tuple[BranchRecord, ...]
    merged: tuple[BranchRecord, ...]
    patch_equivalent: tuple[BranchRecord, ...]
    park_carried: tuple[BranchRecord, ...]
    dormant: tuple[BranchRecord, ...]
    live: tuple[BranchRecord, ...]
    parked: tuple[BranchRecord, ...]
    unclassified: tuple[BranchRecord, ...]
    never_work: tuple[BranchRecord, ...]
    bot_owned: tuple[BranchRecord, ...] = ()
    foreign: tuple[BranchRecord, ...] = ()
    blocked: tuple[BranchRecord, ...] = ()
    rescued: tuple[BranchRecord, ...] = ()


def _group_name(record: BranchRecord) -> str:
    """The report group of one record (the ``group`` key of the JSON)."""
    state = record.state
    if state == BranchState.BOT_OWNED:
        return "bot-owned"
    if state == BranchState.FOREIGN:
        return "foreign"
    if state in _NEVER_WORK:
        return "not-work"
    if state in _MERGED:
        return "merged"
    if state == BranchState.PATCH_EQUIVALENT:
        return "patch-equivalent"
    if state == BranchState.PARK_CARRIED:
        return "park-carried"
    if state == BranchState.DORMANT:
        if record.containment == Containment.NOWHERE:
            return "contained-nowhere"
        return "dormant"
    if state == BranchState.PARKED:
        return "parked"
    if state == BranchState.BLOCKED:
        return "blocked"
    if state == BranchState.RESCUED:
        return "rescued"
    if state == BranchState.LIVE:
        return "live"
    return "unclassified"


def group_records(inventory: BranchInventory) -> SweepGroups:
    """Sort every record of ``inventory`` into its report group."""
    buckets: dict[str, list[BranchRecord]] = {}
    for name in sorted(inventory.records):
        record = inventory.records[name]
        buckets.setdefault(_group_name(record), []).append(record)

    def take(group: str) -> tuple[BranchRecord, ...]:
        return tuple(buckets.get(group, ()))

    return SweepGroups(
        contained_nowhere=take("contained-nowhere"),
        merged=take("merged"),
        patch_equivalent=take("patch-equivalent"),
        park_carried=take("park-carried"),
        dormant=take("dormant"),
        live=take("live"),
        parked=take("parked"),
        unclassified=take("unclassified"),
        never_work=take("not-work"),
        bot_owned=take("bot-owned"),
        foreign=take("foreign"),
        blocked=take("blocked"),
        rescued=take("rescued"),
    )


def _pool_clusters(inventory: BranchInventory, pool: Pool) -> list[tuple[WorkUnit, frozenset[str]]]:
    """Each work unit of ``pool`` with every name it holds: ``same_tip_as`` links are one unit.

    A unit is named by its first name; its tips are every local and remote tip
    of its names.
    """
    work = {
        name: record for name, record in inventory.records.items() if pool_of(record.state) == pool
    }
    seen: set[str] = set()
    clusters: list[tuple[WorkUnit, frozenset[str]]] = []
    for name in sorted(work):
        if name in seen:
            continue
        tips: set[str] = set()
        names: set[str] = set()
        pending = [name]
        while pending:
            current = pending.pop()
            if current in seen or current not in work:
                continue
            seen.add(current)
            names.add(current)
            record = work[current]
            tips.update(tip for tip in (record.local_tip, record.remote_tip) if tip is not None)
            pending.extend(record.same_tip_as)
        clusters.append((WorkUnit(name, frozenset(tips)), frozenset(names)))
    return clusters


def _pool_units(inventory: BranchInventory, pool: Pool) -> list[WorkUnit]:
    """The work units of ``pool``: names linked by ``same_tip_as`` are one unit."""
    return [unit for unit, _names in _pool_clusters(inventory, pool)]


def _standing_keep(record: BranchRecord) -> bool:
    """A merged branch whose keep has a recorded reason and has not lapsed (N796)."""
    return record.kept_reason is not None and not record.stale


def _merged_charge(inventory: BranchInventory) -> int:
    """The merged pool's count: a unit whose every name stands kept leaves the cap count."""
    return sum(
        1
        for _unit, names in _pool_clusters(inventory, Pool.MERGED)
        if not names & inventory.ledgered
        if not all(_standing_keep(inventory.records[name]) for name in names)
    )


def _unledgered_count(inventory: BranchInventory, pool: Pool) -> int:
    """Units of ``pool`` holding no ledgered name: the ledger charges those to the open pool."""
    return sum(
        1 for _unit, names in _pool_clusters(inventory, pool) if not names & inventory.ledgered
    )


def open_stacks(inventory: BranchInventory) -> tuple[WorkStack, ...]:
    """The open pool's streams: stacked branches grouped (Plan 00594 Task 4.6)."""
    return group_stacks(_pool_units(inventory, Pool.OPEN), inventory.tip_ancestry)


def ledger_extra(inventory: BranchInventory) -> int:
    """What the active-wip ledger adds to the open count: one per ledgered branch not yet in it.

    A ledgered branch is open work whatever its state, so one the inventory files as
    merged, parked or gone is charged here, and one already in the open pool is not
    charged twice. The ledger is the one the inventory read (as last fetched, no
    network); an unreadable one adds nothing, since a count has no safe direction to
    fail in.
    """
    open_names = {name for _unit, names in _pool_clusters(inventory, Pool.OPEN) for name in names}
    return len(inventory.ledgered - open_names)


def pool_count(inventory: BranchInventory, pool: Pool) -> int:
    """Branches in ``pool``, identical tips counted once (Plan 00571 DESIGN.md section 1).

    Membership is the record's state (:func:`pool_of`); an unclassified
    branch is open work. Names of one pool linked by ``same_tip_as`` count as
    one. The open pool counts a stack once (:func:`branch_stacks.open_work_charge`)
    and adds the ledger's own charge (:func:`ledger_extra`), so the sweep, the stop
    guard, the census and the creation guard's preflight report one number.
    The merged pool leaves out a branch kept with a reason inside its age (N796).
    Every other pool leaves out a ledgered unit too: the ledger charges it to the open
    pool, so a ledgered branch is counted once.
    """
    if pool == Pool.OPEN:
        return open_work_charge(
            open_stacks(inventory), inventory.stack_max_depth, ledger_extra=ledger_extra(inventory)
        )
    if pool == Pool.MERGED:
        return _merged_charge(inventory)
    return _unledgered_count(inventory, pool)


def open_work_count(inventory: BranchInventory) -> int:
    """Open work (``branches.wip.cap``'s pool): identical tips once, a stack once."""
    return pool_count(inventory, Pool.OPEN)


def effective_wip_cap(config: BranchesConfig, legacy_options: Mapping[str, Any]) -> int:
    """``branches.wip.cap`` if set, else the old ``max_open_branches``, else the default."""
    explicit = config.explicit_wip_cap()
    if explicit is not None:
        return explicit
    legacy = legacy_options.get("max_open_branches")
    if isinstance(legacy, int) and not isinstance(legacy, bool) and legacy >= 1:
        return legacy
    return config.effective_wip_cap()


def effective_behind_threshold(config: BranchesConfig, legacy_options: Mapping[str, Any]) -> int:
    """``sweep.behind_threshold`` if set, else ``behind_main_threshold``, else the default."""
    explicit = config.explicit_behind_threshold()
    if explicit is not None:
        return explicit
    legacy = legacy_options.get("behind_main_threshold")
    if isinstance(legacy, int) and not isinstance(legacy, bool) and legacy >= 1:
        return legacy
    return config.sweep.behind_threshold


def _far_behind(inventory: BranchInventory, threshold: int) -> list[BranchRecord]:
    """Unmerged work branches more than ``threshold`` commits behind the default."""
    done = _NEVER_WORK | _MERGED
    return [
        inventory.records[name]
        for name in sorted(inventory.records)
        if inventory.records[name].state not in done
        and (inventory.records[name].behind or 0) > threshold
    ]


def deprecation_line(config: BranchesConfig, legacy_options: Mapping[str, Any]) -> str | None:
    """The one-release notice for old options still set while their new key is not."""
    explicit = {
        "max_open_branches": config.explicit_wip_cap(),
        "behind_main_threshold": config.explicit_behind_threshold(),
    }
    stale = [
        f"`options.{old}` -> `{new}`"
        for old, new in LEGACY_OPTION_KEYS.items()
        if old in legacy_options and explicit[old] is None
    ]
    if not stale:
        return None
    return (
        "Deprecated: handlers.session_start.branch_count_advisor options are read for one "
        f"more release only; move {', '.join(stale)} in .claude/hooks-daemon.yaml."
    )


# --- per-record text ---------------------------------------------------------------


def _age(record: BranchRecord) -> str:
    return "age unknown" if record.age_days is None else f"{int(record.age_days)}d old"


def _where(record: BranchRecord) -> str:
    if not record.worktree_known:
        return ", worktree unknown"
    if record.worktree is None:
        return ""
    # A worktree with no recorded side is not proven this side's: fail closed.
    note = other_side_note(
        WorktreeSide(record.worktree_side or WorktreeSide.UNVERIFIABLE), record.worktree
    )
    return f", worktree {record.worktree}" + (f" ({note})" if note else "")


def secure_action(record: BranchRecord, inventory: BranchInventory) -> str:
    """How to secure a branch no remote holds: local routes only, never a push.

    This report cannot read ``branch.<name>.pushRemote``, so it never offers a push (a
    push would publish a branch the owner may have kept private); a branch that already
    has an upstream is updated by its owner's own ``git push``.
    """
    return local_fix_routes(
        record.name,
        inventory.default_branch,
        daemon_cli_command_for_docs(
            "branch-reject", "request", shlex.quote(record.name), REASONS_ARGUMENT
        ),
    )


def delete_action(
    record: BranchRecord,
    inventory: BranchInventory,
    config: BranchesConfig,
    remote_proven: frozenset[str] = frozenset(),
) -> str:
    """How to delete a done branch, never a raw force delete.

    A local copy is deleted through ``delete-branch``, which proves the claim
    again before it deletes; a target other than the default is passed as
    ``--protected-ref``. A remote-only branch proven only by an unpushed local
    ref gets no command: the push of that ref comes first.

    A remote delete is printed as a runnable line only for a name in
    ``remote_proven``, the names the remote-delete guard's own proof
    (``remote_branch_proof.prove_remote_merged``) accepted; any other remote-only
    branch gets owner-only wording, because the guard would refuse the line. The
    default is no proof, so no runnable line.
    """
    remote_prefix = f"{config.remote}/"
    proven = record.proven_by
    if record.local_tip is None:
        if proven is not None and proven.startswith(remote_prefix):
            if record.name in remote_proven:
                return (
                    "remote only: "
                    f"{daemon_cli_command_for_docs('delete-branch', '--remote-only', shlex.quote(record.name))}"
                )
            return (
                f"remote only: the remote-delete guard cannot prove {config.remote}/{record.name} "
                f"merged; `{daemon_cli_command_for_docs('branch-reject', 'request', shlex.quote(record.name), '--remote-only', REASONS_ARGUMENT)}` "
                "sends it for a reviewer's verdict"
            )
        return f"remote only, proven by the unpushed {proven}: push {proven} first"
    command = f"{delete_command()} {record.name}"
    if record.merged_into is not None and record.merged_into != inventory.default_branch:
        command += f" --protected-ref {proven or record.merged_into}"
    return command


def _done_line(
    record: BranchRecord,
    inventory: BranchInventory,
    config: BranchesConfig,
    remote_proven: frozenset[str],
) -> str:
    proof = f" (proven by {record.proven_by})" if record.proven_by else ""
    keep = (
        f"\n      keep it instead: {daemon_cli_command_for_docs('branch-keep')} "
        f"{record.name} --reason ..."
    )
    return (
        f"  {record.name}: merged into {record.merged_into}{proof}, "
        f"{_age(record)}{_where(record)}{_keep_text(record, config)}"
        f"\n      {delete_action(record, inventory, config, remote_proven)}{keep}"
    )


def _kept_date(epoch: int) -> str:
    """The UTC date a keep was recorded."""
    return time.strftime("%Y-%m-%d", time.gmtime(epoch))


def _keep_text(record: BranchRecord, config: BranchesConfig) -> str:
    """The keep and stale suffix of a merged line."""
    max_age = f"branches.merged.max_age_days {config.effective_pool_max_age(Pool.MERGED)}"
    text = ""
    if record.kept_reason is not None:
        kept_on = "" if record.kept_at is None else f" on {_kept_date(record.kept_at)}"
        text += f", kept: {record.kept_reason} (by {record.kept_by}{kept_on})"
    if record.stale:
        if record.kept_reason is not None:
            text += f", STALE (keep lapsed, past {max_age})"
        else:
            text += ", STALE (neither deleted nor kept)"
    return text


def _containment_text(record: BranchRecord) -> str:
    if record.containment is None:
        return "containment not measured"
    held = f" {record.contained_in}" if record.contained_in else ""
    if record.containment in {
        Containment.DEFAULT,
        Containment.REMOTE_REF,
        Containment.REMOTE_UNFETCHED,
    }:
        return f"contained in{held}: cleanup candidate"
    return f"{record.containment.value}{held}"


def _nowhere_scope(inventory: BranchInventory, config: BranchesConfig) -> str:
    """What was actually checked, said plainly, for the CONTAINED NOWHERE text."""
    listing = inventory.remote_refs
    if listing is None:
        return (
            f"no fetched remote-tracking ref of {config.remote} holds its commits (a remote "
            "may hold it outside refs/heads, which the CLI `hooks-daemon branch-sweep` and "
            "`delete-branch` can verify)"
        )
    if listing.failure is not None:
        return (
            f"no fetched remote-tracking ref of {config.remote} holds its commits, and the "
            f"remote could not be checked (`git ls-remote {config.remote}` failed: "
            f"{listing.failure})"
        )
    return (
        f"no fetched remote-tracking ref of {config.remote} holds its commits and the remote "
        "was checked: none of its refs is at or above the tip"
    )


def _nowhere_line(record: BranchRecord, inventory: BranchInventory, config: BranchesConfig) -> str:
    return (
        f"CONTAINED NOWHERE: {record.name} ({_age(record)}{_where(record)}): "
        f"{_nowhere_scope(inventory, config)}. Secure it locally: {secure_action(record, inventory)}"
    )


def _dormant_line(record: BranchRecord) -> str:
    stage = record.dormancy_stage.value if record.dormancy_stage else "unstaged"
    return f"  {record.name}: {stage}, {_age(record)}, {_containment_text(record)}{_where(record)}"


def dormant_action(name: str) -> str:
    """The next step for an idle branch: finish it, park it, or delete it when nothing is lost."""
    cli = daemon_cli_command_for_docs
    return (
        f"finish and merge it; or {cli('branch-park')} {name} --reason ...; "
        f"or {cli('delete-branch')} {name} (only when the guard proves nothing is lost)"
    )


def _dormant_section(records: Sequence[BranchRecord]) -> list[str]:
    """The Dormant lines, each with its next action, and the principle once."""
    if not records:
        return []
    lines = [BRANCH_LIMIT_PRINCIPLE]
    for record in records:
        lines += [_dormant_line(record), f"      {dormant_action(record.name)}"]
    return lines


def _work_line(record: BranchRecord) -> str:
    ahead = "" if record.ahead is None else f", {record.ahead} ahead"
    twins = f", same tip as {', '.join(record.same_tip_as)}" if record.same_tip_as else ""
    line = f"  {record.name}: {_age(record)}{ahead}{twins}{_where(record)}"
    if record.expired_park:
        line += (
            ", PARK EXPIRED (parked past branches.parked.max_age_days in total, so it counts "
            f"as open work): {EXPIRED_PARK_ROUTES}"
        )
    return line


def _parked_line(record: BranchRecord, config: BranchesConfig) -> str:
    line = f"{_work_line(record)}, reason: {record.parked_reason}"
    if record.stale:
        max_age = config.effective_pool_max_age(Pool.PARKED)
        line += f", STALE (past branches.parked.max_age_days {max_age})"
    if record.park_count is not None and record.park_count > 1:
        line += f", re-parked {record.park_count} times"
    return line


# --- the CLI report --------------------------------------------------------------------


def _foreign_line(record: BranchRecord) -> str:
    who = record.author or "unknown author"
    if record.author_email:
        who = f"{who} <{record.author_email}>"
    proof = f"; proven {record.proof_state.value}" if record.proof_state is not None else ""
    return f"  {record.name}: {_age(record)}, by {who}{proof}"


def _other_remote_line(branch: OtherRemoteBranch, default: str) -> str:
    age = "age unknown" if branch.age_days is None else f"{branch.age_days} days old"
    if branch.merged is None:
        state = f"merge state into {default} unknown"
    elif branch.merged:
        state = f"merged into {default}"
    else:
        state = f"not merged into {default}"
    return f"  {branch.remote}/{branch.name}: {age}, {state}"


def _other_remote_summary(remote: str, branches: Sequence[OtherRemoteBranch]) -> str:
    merged = sum(1 for b in branches if b.merged is True)
    unmerged = sum(1 for b in branches if b.merged is False)
    unknown = len(branches) - merged - unmerged
    ages = [b.age_days for b in branches if b.age_days is not None]
    parts = [f"{len(branches)} branches", f"{merged} merged", f"{unmerged} not merged"]
    if unknown:
        parts.append(f"{unknown} merge state unknown")
    if ages:
        parts.append(f"oldest {max(ages)} days old")
    return f"  {remote}: {', '.join(parts)}"


def _other_remotes_section(
    other: OtherRemotes, inventory: BranchInventory, *, show_all: bool
) -> list[str]:
    if other.failure is not None:
        return [f"WARNING: branches on other remotes could not be listed: {other.failure}", ""]
    default = inventory.default_ref or inventory.default_branch or "the default branch"
    by_remote: dict[str, list[OtherRemoteBranch]] = {}
    for branch in other.branches:
        by_remote.setdefault(branch.remote, []).append(branch)
    lines: list[str] = []
    for remote, branches in by_remote.items():
        lines.append(_other_remote_summary(remote, branches))
        # A merged branch is done; the rest (unmerged, or unjudged: kept on doubt) are listed.
        shown = branches if show_all else [b for b in branches if b.merged is not True]
        limit = None if show_all else OTHER_REMOTES_LIST_LIMIT
        lines += [_other_remote_line(b, default) for b in shown[:limit]]
        if not show_all and len(shown) > OTHER_REMOTES_LIST_LIMIT:
            hidden = len(shown) - OTHER_REMOTES_LIST_LIMIT
            lines.append(f"    and {hidden} more ({sweep_command()} --all lists every one)")
    return _section(
        "On other remotes (not branches.remote: in no pool, never cleaned or fetched; "
        "listed so they are not forgotten; land or retire them there):",
        lines,
    )


def _section(title: str, lines: list[str]) -> list[str]:
    return [title, *lines, ""] if lines else []


def _with_clean_line(lines: list[str], *, remote: bool) -> list[str]:
    """``lines`` plus the one-step ``branch-sweep --clean`` fix, when there are any."""
    return [*lines, f"  {sweep_clean_line(remote=remote)}"] if lines else []


def _hand_over_bottoms(
    stacks: Sequence[WorkStack],
    held_by: Mapping[str, str],
    prs: OpenPrState,
) -> tuple[list[WorkStack], list[tuple[str, str]], list[str]]:
    """Strip each stack's handed-over bottoms: the rest, the (name, reason) pairs, the notes.

    Every judgement is the shared :func:`stack_bottom_verdict`. A bottom whose pull
    request state is unreadable stays live, and the note says why.
    """
    rest: list[WorkStack] = []
    handed: list[tuple[str, str]] = []
    notes: list[str] = []
    for stack in stacks:
        links = list(stack.links)
        while links:
            name = links[0]
            if name not in held_by:
                break
            verdict = stack_bottom_verdict(name, held_by=held_by[name], prs=prs)
            if not verdict.removable:
                if prs.names is None:
                    notes.append(f"  {name}: {verdict.reason}")
                break
            handed.append((name, verdict.reason))
            links.pop(0)
        if links:
            rest.append(WorkStack(tuple(links)))
    return rest, handed, notes


def render_report(
    inventory: BranchInventory,
    config: BranchesConfig,
    *,
    cap: int,
    show_all: bool = False,
    remote_proven: frozenset[str] = frozenset(),
    ownership_hints: bool = False,
    other_remotes: OtherRemotes | None = None,
    held_by: Mapping[str, str] | None = None,
    open_prs: OpenPrState | None = None,
    orphans: Sequence[BranchRecord] = (),
) -> list[str]:
    """The ``branch-sweep`` text: actionable groups first, then the count against the cap.

    ``orphans`` (see :func:`remote_agent_orphans`) are listed with their vote command.

    ``held_by`` maps a branch whose tip a child's remote branch holds to that holder;
    with ``open_prs`` (None: never read, so unreadable) the shared stack-bottom rule
    lists the bottoms it hands over apart from live work.

    ``remote_proven`` names the remote-only branches the remote-delete guard's proof
    accepted (see :func:`delete_action`). ``ownership_hints`` (the CLI sets it only
    when ``claude_md.ownership`` is ``own``) adds the owned-branch hint after the actionable groups and the
    foreign-branch counter-hint under the foreign list.
    """
    groups = group_records(inventory)
    out: list[str] = []
    if inventory.default_ref is None:
        out += [
            "WARNING: the default branch could not be resolved to a ref "
            f"(branches.default: {config.default!r}); nothing is judged merged into it.",
            "",
        ]
    if not inventory.worktrees_known:
        out += ["WARNING: `git worktree list` failed; worktree paths are unknown.", ""]
    listing = inventory.remote_refs
    if listing is not None and listing.failure is not None:
        out += [
            f"WARNING: the remote could not be checked (`git ls-remote {config.remote}` failed: "
            f"{listing.failure}); containment below covers fetched remote-tracking refs only.",
            "",
        ]
    if inventory.stale_tracking:
        gone = ", ".join(f"{config.remote}/{name}" for name in inventory.stale_tracking)
        out += [
            f"Already gone from {config.remote} (stale remote-tracking ref, not a branch to "
            f"delete): {gone}. `git fetch --prune {config.remote}` removes the ref.",
            "",
        ]
    out += _section(
        f"CONTAINED NOWHERE (no fetched remote-tracking ref of {config.remote} holds these "
        "commits):",
        [f"  {_nowhere_line(r, inventory, config)}" for r in groups.contained_nowhere],
    )
    out += _section(
        "Merged, not deleted:",
        _with_clean_line(
            [_done_line(r, inventory, config, remote_proven) for r in groups.merged],
            remote=any(r.remote_tip is not None for r in groups.merged),
        ),
    )
    # A patch-equivalent branch is a label only: it is not an ancestor of the default,
    # so it is open work and no route here deletes it.
    out += _section(
        "Patch-equivalent (not merged: counted as open work, never deleted by the sweep):",
        [
            f"  {r.name}: every change is already in {r.merged_into}, but it is not an "
            f"ancestor, {_age(r)}{_where(r)}"
            for r in groups.patch_equivalent
        ],
    )
    out += _section(
        "Park-carried (not merged: a park marker over work the default already holds, "
        "never deleted by the sweep):",
        [
            f"  {r.name}: only the empty park marker is ahead of {r.merged_into}, but it is "
            f"not an ancestor, {_age(r)}{_where(r)}"
            + (f", park reason: {r.parked_reason}" if r.parked_reason else "")
            for r in groups.park_carried
        ],
    )
    out += _section(
        "Remote-only agent branches with no local copy or creator record (orphans):",
        [f"  {orphan_line(r.name)}" for r in orphans],
    )
    out += _section("Dormant:", _dormant_section(groups.dormant))
    if ownership_hints and (
        groups.contained_nowhere
        or groups.merged
        or groups.patch_equivalent
        or groups.park_carried
        or groups.dormant
    ):
        out += [HINT_TEXT[OwnershipHint.BRANCH_OWNED], ""]
    whole = [stack for stack in open_stacks(inventory) if stack.depth > 1]
    pending = open_prs if open_prs is not None else OpenPrState.unreadable("not read")
    kept, handed, unread = _hand_over_bottoms(whole, held_by or {}, pending)
    stacks = [stack for stack in kept if stack.depth > 1]
    stacked = {
        name
        for stack in stacks
        for link in stack.links
        for name in (link, *inventory.records[link].same_tip_as)
    }
    handed_names = {name for name, _ in handed}
    if unread and open_prs is not None:
        out += [
            "WARNING: open pull requests could not be read, so stack bottoms held by a "
            "child's remote branch stay live:",
            *unread,
            "",
        ]
    out += _section(HANDED_OVER_TITLE, [f"  {name}: {reason}" for name, reason in handed])
    out += _section(
        "Live work:",
        [
            _work_line(r)
            for r in groups.live
            if r.name not in stacked and r.name not in handed_names
        ],
    )
    out += _section(
        "Stacks (dependent branches; each counts once against branches.wip.cap):",
        [f"  {stack_line(stack, inventory.stack_max_depth)}" for stack in stacks],
    )
    out += _section(
        "Parked:",
        [_parked_line(r, config) for r in groups.parked],
    )
    out += _section(
        "Blocked (waiting on a checkable blocker; in no capped pool, no park clock; open work "
        "again when it resolves):",
        [f"{_work_line(r)}, blocked on {r.blocked_on}" for r in groups.blocked],
    )
    out += _section(
        "Rescued (existing work put under a ref; in no pool until its first new commit or "
        f"branches.rescue.max_age_hours, {config.rescue.max_age_hours}h; land it before then):",
        [_work_line(r) for r in groups.rescued],
    )
    out += _section(
        "Not yet classified:",
        [f"  {r.name}: {r.reason}" for r in groups.unclassified],
    )
    out += _section(
        "Bot-owned (branches.bot_owned: in no pool, never cleaned; the bot removes them):",
        [f"  {r.name}: {_age(r)}" for r in groups.bot_owned],
    )
    foreign_lines = [_foreign_line(r) for r in groups.foreign]
    if foreign_lines and ownership_hints:
        foreign_lines.append(f"  {HINT_TEXT[OwnershipHint.BRANCH_FOREIGN]}")
    out += _section(
        "Foreign (not this clone's branches: in no pool, never cleaned automatically; "
        "listed so they are not invisible):",
        foreign_lines,
    )
    if show_all:
        out += _section(
            "Not work (default, integration lines, protected, exempt):",
            [f"  {r.name}: {r.state.value}" for r in groups.never_work],
        )
    if other_remotes is not None:
        out += _other_remotes_section(other_remotes, inventory, show_all=show_all)
    out += pool_count_lines(inventory, config, cap=cap)
    return out


#: The footer label of each pool, with the config key that caps it.
_POOL_LABELS: dict[Pool, tuple[str, str]] = {
    Pool.OPEN: ("Open work", "branches.wip.cap"),
    Pool.PARKED: ("Parked", "branches.parked.cap"),
    Pool.MERGED: ("Merged, not deleted", "branches.merged.cap"),
}


def pool_caps(config: BranchesConfig, *, cap: int) -> dict[Pool, int]:
    """Each pool's cap; ``cap`` is the WIP cap the caller resolved (legacy option included).

    A pool whose own cap is unset follows ``cap``, so the report and the
    creation guard agree even when only the retired option is set.
    """
    caps = {Pool.OPEN: cap}
    for pool in (Pool.PARKED, Pool.MERGED):
        own = config.parked.cap if pool == Pool.PARKED else config.merged.cap
        caps[pool] = cap if own is None else own
    return caps


def pool_count_lines(inventory: BranchInventory, config: BranchesConfig, *, cap: int) -> list[str]:
    """One ``<pool>: N of CAP (<key>)`` line per pool."""
    caps = pool_caps(config, cap=cap)
    return [
        f"{label}: {pool_count(inventory, pool)} of {caps[pool]} ({key})"
        for pool, (label, key) in _POOL_LABELS.items()
    ]


def _record_json(
    record: BranchRecord,
    inventory: BranchInventory,
    config: BranchesConfig,
    remote_proven: frozenset[str],
) -> dict[str, Any]:
    group = _group_name(record)
    action: str | None = None
    if group == "merged":
        action = delete_action(record, inventory, config, remote_proven)
    elif group == "contained-nowhere":
        action = secure_action(record, inventory)
    document: dict[str, Any] = {
        "name": record.name,
        "state": record.state.value,
        "group": group,
        "local_tip": record.local_tip,
        "remote_tip": record.remote_tip,
        "upstream": record.upstream,
        "worktree": str(record.worktree) if record.worktree is not None else None,
        "worktree_known": record.worktree_known,
        "worktree_side": record.worktree_side,
        "ahead": record.ahead,
        "behind": record.behind,
        "lines": record.lines,
        "committed_at": record.committed_at,
        "age_days": record.age_days,
        "parked_reason": record.parked_reason,
        "plan": record.plan,
        "issue": record.issue,
        "merged_into": record.merged_into,
        "proven_by": record.proven_by,
        "reason": record.reason,
        "same_tip_as": list(record.same_tip_as),
        "dormancy_stage": record.dormancy_stage.value if record.dormancy_stage else None,
        "containment": record.containment.value if record.containment else None,
        "contained_in": record.contained_in,
        "pool": pool.value if (pool := pool_of(record.state)) is not None else None,
        "stale": record.stale,
        "park_count": record.park_count,
        "kept_reason": record.kept_reason,
        "kept_by": record.kept_by,
        "kept_at": record.kept_at,
        "author": record.author,
        "author_email": record.author_email,
        "action": action,
    }
    return {key: document[key] for key in JSON_RECORD_KEYS}


def report_json(
    inventory: BranchInventory,
    *,
    cap: int,
    config: BranchesConfig | None = None,
    remote_proven: frozenset[str] = frozenset(),
    other_remotes: OtherRemotes | None = None,
    orphans: Sequence[BranchRecord] | None = None,
) -> dict[str, Any]:
    """The ``--json`` document: every record, never-work ones included.

    ``orphans`` (None: not computed) adds the ``remote_orphans`` name list.
    """
    branches = config or BranchesConfig()
    document: dict[str, Any] = {
        "default_branch": inventory.default_branch,
        "default_ref": inventory.default_ref,
        "worktrees_known": inventory.worktrees_known,
        "stale_tracking": list(inventory.stale_tracking),
        "open_work": open_work_count(inventory),
        "cap": cap,
        "pools": {
            pool.value: {"count": pool_count(inventory, pool), "cap": pool_cap}
            for pool, pool_cap in pool_caps(branches, cap=cap).items()
        },
        "branches": [
            _record_json(inventory.records[name], inventory, branches, remote_proven)
            for name in sorted(inventory.records)
        ],
    }
    if orphans is not None:
        document["remote_orphans"] = [r.name for r in orphans]
    if other_remotes is not None:
        document["other_remotes"] = {
            "failure": other_remotes.failure,
            "branches": [
                {
                    "remote": b.remote,
                    "name": b.name,
                    "tip": b.tip,
                    "committed_at": b.committed_at,
                    "age_days": b.age_days,
                    "merged": b.merged,
                }
                for b in other_remotes.branches
            ],
        }
    return document


# --- the SessionStart summary ----------------------------------------------------------


def session_summary(
    inventory: BranchInventory,
    config: BranchesConfig,
    *,
    cap: int,
    new_session: bool,
    deprecation: str | None = None,
    behind_threshold: int | None = None,
    owned_hint: Callable[[], str | None] | None = None,
    open_pool_reported: bool = False,
    orphans: Sequence[BranchRecord] = (),
) -> list[str]:
    """The SessionStart lines; empty when there is nothing to say.

    ``orphans`` (see :func:`remote_agent_orphans`) are named on every source.

    ``open_pool_reported`` is True when the caller prints the full open-work pool
    report beside this summary, so the cap is not stated a second time here.

    ``owned_hint`` is asked for the owned-branch hint only when a new session has
    branches to act on; it returns the text, or ``None`` once it has been said
    (the caller owns the once-per-session state).

    Contained-nowhere branches are named on every source; the merged count,
    the dormant branches, the work branches more than ``behind_threshold``
    (default ``branches.sweep.behind_threshold``) commits behind the default,
    the unresolved-default warning and the count against the cap only on a new
    session. At most :data:`MAX_SUMMARY_LINES` branch lines, then one "and N
    more" line.
    """
    groups = group_records(inventory)
    entries = [_nowhere_line(r, inventory, config) for r in groups.contained_nowhere]
    entries += [f"Orphan: {orphan_line(r.name)}" for r in orphans]
    notes: list[str] = []
    if new_session:
        entries += [f"Dormant: {_dormant_line(r).strip()}" for r in groups.dormant]
        threshold = config.sweep.behind_threshold if behind_threshold is None else behind_threshold
        default = inventory.default_branch or "the default branch"
        entries += [
            f"Behind {default}: {r.name} is {r.behind} commits behind "
            f"(branches.sweep.behind_threshold: {threshold}); rebase or merge {default} "
            "into it, or delete it if it is done."
            for r in _far_behind(inventory, threshold)
        ]
        if inventory.default_ref is None:
            notes.append(
                "The default branch could not be resolved (branches.default: "
                f"{config.default!r}); nothing is judged merged."
            )
        if groups.merged:
            noun = "branch is" if len(groups.merged) == 1 else "branches are"
            remote = any(r.remote_tip is not None for r in groups.merged)
            notes.append(
                f"{len(groups.merged)} merged {noun} not deleted: "
                f"`{sweep_clean_command(remote=remote)}` deletes them in one step "
                f"(`{sweep_command()}` lists them)."
            )
        count = open_work_count(inventory)
        if count >= cap and not open_pool_reported:
            notes.append(
                f"Open work: {count} of {cap} (branches.wip.cap). Finish, park or delete "
                f"branches; `{sweep_command()}` lists them. {VALID_ROUTES}"
            )
    shown = entries[:MAX_SUMMARY_LINES]
    hidden = len(entries) - len(shown)
    lines = [*shown]
    if hidden:
        lines.append(f"  and {hidden} more: run `{sweep_command()}`")
    lines += notes
    if owned_hint is not None and new_session and (entries or groups.merged):
        hint = owned_hint()
        if hint is not None:
            lines.append(hint)
    if deprecation is not None:
        lines.append(deprecation)
    return lines
