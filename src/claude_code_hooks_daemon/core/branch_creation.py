"""The verdict on creating one more branch (Plan 00558 Task 4.2, DESIGN section 3).

ONE ``git for-each-ref`` call counts the open work branches; the slow
inventory (``build_inventory``) is never run here because this sits on the
PreToolUse path. Local and remote refs of one name, and refs at one tip, are
one piece of work (union-find over names and tips), so a pushed branch or a
copy never counts twice.

At the cap the creation is denied (``wip.mode: block``) or warned about
(``warn``), naming every open branch with the cheapest way to close it first.
A name that looks like an existing branch's work draws a duplicate warning,
never a deny. Any git failure allows with a "could not judge" line: a guard
that cannot read the repository must not stop work it cannot see.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path
from typing import Final, Literal, NamedTuple

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.branch_guard import (
    BRANCH_LIMIT_PRINCIPLE,
    POOL_DELETE_CONDITION,
    POOL_DETACHED_CLAUSE,
    POOL_PARK_CLAUSE,
    VOTE_REQUEST_LINE,
)
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.active_wip import ActiveWipError, add_active_wip
from claude_code_hooks_daemon.core.branch_block import (
    BranchBlockError,
    blocker_resolved,
    default_lookups,
    read_block_records,
)
from claude_code_hooks_daemon.core.branch_cleanup import sweep_clean_command, sweep_clean_line
from claude_code_hooks_daemon.core.branch_delete_decision import live_read_run, read_live_remote
from claude_code_hooks_daemon.core.branch_inventory import (
    DormancyStage,
    OwnerRule,
    Pool,
    is_work_branch,
    merge_proof_key,
    pool_for_ref,
    read_merge_proofs,
    worktrees_by_branch,
)
from claude_code_hooks_daemon.core.branch_keep import (
    COMPLETION_OVERDUE,
    KeptWork,
    completion_due,
    keep_lapsed,
    kept_branch_names,
    read_branch_keeps,
    read_completion_keeps,
    standing_kept_work,
)
from claude_code_hooks_daemon.core.branch_park import (
    EXPIRED_PARK_ROUTES,
    ParkRecord,
    park_covers_tip,
    park_expired,
    read_park_records,
)
from claude_code_hooks_daemon.core.branch_reflog import (
    CREATED_SUBJECT,
    ReflogEntry,
    created_at,
    creation_time,
    empty_started_bases,
    grace_keeping_shas,
    loose_ref_mtime,
    made_commits,
    parse_reflogs,
    read_common_dir,
    reflogs_args,
    remote_reflog_created,
    sits_at_a_target_tip,
    unstarted_names,
)
from claude_code_hooks_daemon.core.branch_rescue import (
    RescueCheck,
    RescueProof,
    RescueSource,
    lapsed_rescues,
    standing_rescues,
)
from claude_code_hooks_daemon.core.branch_rescue_record import RescueRecord
from claude_code_hooks_daemon.core.branch_stacks import (
    LedgerCharge,
    WorkStack,
    WorkUnit,
    group_stacks,
    ledger_charge,
    read_tip_ancestry,
    stack_joined_at,
    stack_line,
    unreadable_ledger_reason,
)
from claude_code_hooks_daemon.core.branch_stacks import open_work_charge as charge_streams
from claude_code_hooks_daemon.core.holder_refs import local_patterns
from claude_code_hooks_daemon.daemon.branch_safety import TIER_UNPROVEN, matches_any_glob
from claude_code_hooks_daemon.utils import git_sync
from claude_code_hooks_daemon.utils.cli_command import (
    WHOLE_REAP_DOES,
    daemon_cli_command_for_docs,
    whole_reap_command,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import SEE_UNTRACKED, run_git
from claude_code_hooks_daemon.utils.load_scaling import branch_metadata_timeout

logger = logging.getLogger(__name__)

#: The ledger is public: a reserved-name creation records only these fixed neutral words.
RESERVED_NAME_REASON = "created under a reserved name"
RESERVED_NAME_SEAT = "agent"

LABELS_RELATIVE_PATH: Final[Path] = Path("untracked/branch-inventory/labels.json")
DENY_LIST_LIMIT: Final[int] = 20
DUPLICATE_LIST_LIMIT: Final[int] = 5
#: ``branch-preflight`` exit status when creating a branch would be refused (1 is an
#: error, 2 a usage error, 3 is ``branch-park``'s "parked but not pushed").
EXIT_CREATION_REFUSED: Final[int] = 4

_HEADS: Final[str] = "refs/heads/"
_REMOTES: Final[str] = "refs/remotes/"
_FIELD_SEP: Final[str] = "\x00"
_FORMAT: Final[str] = (
    "%(refname)%00%(objectname)%00%(committerdate:unix)%00%(symref)"
    "%00%(trailers:key=Parked-Reason,valueonly,unfold,separator=%x1f)%00%(authoremail)"
)
_FIELD_COUNT: Final[int] = 6
_UNIT_SEP: Final[str] = "\x1f\n "
_SECONDS_PER_DAY: Final[float] = 86400.0
_STEM_PREFIXES: Final[tuple[str, ...]] = ("worktree-", "agent-")
_STEM_SUFFIX: Final[re.Pattern[str]] = re.compile(
    r"[-_](\d{1,2}|r\d+|v\d+|orig|old|new|retry\d*|again|redo|copy|bak|backup|[0-9a-f]{8})$"
)
_TOKEN_SPLIT: Final[re.Pattern[str]] = re.compile(r"[-_/.]")
_NUMBER_TOKEN: Final[re.Pattern[str]] = re.compile(r"^\d{2,5}$")
_ISSUE_TOKEN: Final[re.Pattern[str]] = re.compile(r"(?:issue|gh)-(\d+)")
_GROUP_ORDER: Final[tuple[str, ...]] = (
    "merged",
    "patch-equivalent",
    "contained-nowhere",
    "dormant",
    "live",
)

#: Snapshot groups ``branch-sweep --clean`` deletes, so the cap deny names it.
CLEANABLE_GROUPS: Final[frozenset[str | None]] = frozenset({"merged"})

Decision = Literal["allow", "warn", "deny"]
Labels = Mapping[str, Mapping[str, str | None]]


@dataclass(frozen=True)
class CreationVerdict:
    """What to do about one creation, and the lines that explain it."""

    decision: Decision
    lines: tuple[str, ...]
    rule_id: str | None = None
    #: The rescue proof that admitted a creation a pool would have refused, else None.
    rescue: RescueProof | None = None


@dataclass(frozen=True)
class ReportSection:
    """One block of the creation report: a pool that is full, or a notice.

    ``rule_id`` is None for a notice (a likely duplicate, a noisy-stage dormancy
    line, "could not judge"). ``refuses`` is True when the pool's mode is
    ``block``; a pool in ``warn`` mode is listed but only warns.
    """

    rule_id: str | None
    refuses: bool
    warns: bool
    lines: tuple[str, ...]
    #: The exact commands that clear this blocker, as they appear in ``lines``.
    fixes: tuple[str, ...] = ()
    #: True for the open pool's over-cap section (the one new work is judged by).
    open_pool: bool = False


@dataclass(frozen=True)
class CreationReport:
    """Everything that stands between the caller and one more branch.

    The single source for the creation deny and for ``branch-preflight``: both
    render :func:`render_creation_report` over the one report, so they cannot
    disagree about what blocks creation.
    """

    sections: tuple[ReportSection, ...] = ()
    #: The rescue proof that admitted this creation past a refusing pool, else None.
    rescued: RescueProof | None = None
    #: The open-pool count this report judged (None when git could not be read).
    open_count: int | None = None

    @property
    def blockers(self) -> tuple[ReportSection, ...]:
        """The full pools, in the order the guard denies them (cap, dormancy, parked, merged)."""
        return tuple(section for section in self.sections if section.rule_id is not None)

    @property
    def may_create(self) -> bool:
        """True when no blocker refuses (a warn-mode pool does not refuse)."""
        return not any(section.refuses for section in self.sections)

    def verdict(self) -> CreationVerdict:
        """The decision the guard takes on this report."""
        lines = tuple(render_creation_report(self))
        for section in self.sections:
            if section.refuses:
                return CreationVerdict("deny", lines, section.rule_id)
        if any(section.warns for section in self.sections):
            return CreationVerdict("warn", lines, rescue=self.rescued)
        return CreationVerdict("allow", lines, rescue=self.rescued)


def render_creation_report(report: CreationReport) -> list[str]:
    """The lines of every section, in order: what the deny and the preflight both print.

    Each full pool's section carries the limit principle so it stands alone (the JSON
    keeps it per blocker); one rendered message prints it once (#391).
    """
    lines: list[str] = []
    for section in report.sections:
        for line in section.lines:
            if line == BRANCH_LIMIT_PRINCIPLE and line in lines:
                continue
            lines.append(line)
    return lines


def creation_report_json(report: CreationReport) -> dict[str, object]:
    """The report as a JSON document: ``may_create``, the blockers, then the notices."""
    return {
        "may_create": report.may_create,
        "blockers": [
            {
                "rule_id": section.rule_id,
                "refuses": section.refuses,
                "fixes": list(section.fixes),
                "lines": list(section.lines),
            }
            for section in report.blockers
        ],
        "notices": [list(section.lines) for section in report.sections if section.rule_id is None],
    }


@dataclass(frozen=True)
class _Ref:
    name: str
    tip: str
    committed: float
    local: bool
    refname: str = ""
    #: The tip carries a ``Parked-Reason`` trailer.
    parked: bool = False
    #: The tip's author email (``<`` and ``>`` stripped).
    author_email: str = ""


@dataclass(frozen=True)
class _Work:
    """One connected piece of work: every name and tip that join it."""

    name: str
    names: frozenset[str]
    committed: float
    #: A remote ref is among the refs that join this work.
    on_remote: bool = False
    #: A local branch is among the refs that join this work.
    on_local: bool = True
    #: OPEN if any ref is open work, else PARKED if any is parked, else MERGED.
    #: None: a park marker over work the default holds, in no pool.
    pool: Pool | None = Pool.OPEN
    #: A ref still at its labelled tip carries the snapshot's stale mark.
    stale: bool = False
    #: The display label of the ref named ``name`` (see ``_display_label``).
    label: Mapping[str, str | None] = field(default_factory=dict)
    #: Every tip of the refs that join this work (stack grouping reads them).
    tips: frozenset[str] = frozenset()


#: The public name of one connected piece of work, for modules that read ``work_pools``.
WorkGroup = _Work


# --- naming ---------------------------------------------------------------------------


def stem(name: str, remote: str) -> str:
    """``name`` with its tool prefixes and retry/copy suffixes stripped, lower-cased."""
    current = name.lower()
    prefixes = (f"{remote.lower()}/", *_STEM_PREFIXES)
    changed = True
    while changed:
        changed = False
        for prefix in prefixes:
            if current.startswith(prefix) and len(current) > len(prefix):
                current = current.removeprefix(prefix)
                changed = True
    stripped = _STEM_SUFFIX.sub("", current)
    while stripped != current and stripped:
        current = stripped
        stripped = _STEM_SUFFIX.sub("", current)
    return current


def number_tokens(name: str) -> frozenset[str]:
    """The 2-5 digit tokens of ``name`` plus every ``issue-N``/``gh-N`` number."""
    tokens = {token for token in _TOKEN_SPLIT.split(name) if _NUMBER_TOKEN.match(token)}
    tokens.update(_ISSUE_TOKEN.findall(name.lower()))
    return frozenset(tokens)


# --- labels snapshot ------------------------------------------------------------------


def write_labels(path: Path, branches: list[dict[str, object]]) -> None:
    """Write ``{name: {group, action}}`` from ``report_json(...)["branches"]``."""
    labels = {
        str(record["name"]): {
            "group": record.get("group"),
            "action": record.get("action"),
            "stage": record.get("dormancy_stage"),
            "stale": "true" if record.get("stale") else None,
            # The tips the verdict was reached at: the guard trusts a pool/stale
            # label only while the ref it judges is still at the labelled tip.
            "local_tip": record.get("local_tip"),
            "remote_tip": record.get("remote_tip"),
        }
        for record in branches
    }
    _write_labels(
        path,
        labels,
        "the labels snapshot only orders the creation guard's deny list; "
        "without it the list falls back to names and ages",
    )


_REWRITE_REASON = "the next SessionStart rewrites the snapshot from the inventory"


def _write_labels(path: Path, labels: Mapping[str, object], reason: str) -> None:
    """Write the labels snapshot through a temporary file; a failure is logged, never raised."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(labels, sort_keys=True), encoding="utf-8")
        temporary.replace(path)
    except OSError as exc:
        log_and_continue(logger, exc, reason=reason)


def clear_label_stage(path: Path, name: str) -> None:
    """Mark ``name`` parked in the labels snapshot so a fresh park lifts its block at once."""
    labels = read_labels(path)
    if name not in labels:
        return
    labels[name] = {**labels[name], "group": "parked", "stage": None, "stale": None}
    _write_labels(path, labels, _REWRITE_REASON)


def clear_label_park(path: Path, name: str) -> None:
    """Undo the ``parked`` group :func:`clear_label_stage` staged, so an unpark shows at once.

    #947: a no-commit park and its clear never move the tip, so the label would stay
    trusted until the next SessionStart rewrites the snapshot. The group is dropped,
    not guessed: that SessionStart writes the real one. Any other group is left alone.
    """
    labels = read_labels(path)
    if labels.get(name, {}).get("group") != "parked":
        return
    labels[name] = {**labels[name], "group": None}
    _write_labels(path, labels, _REWRITE_REASON)


def clear_label_stale(path: Path, name: str) -> None:
    """Drop the stale mark of ``name`` so a fresh keep lifts the merged-pool block at once."""
    labels = read_labels(path)
    if name not in labels:
        return
    labels[name] = {**labels[name], "stale": None}
    _write_labels(path, labels, _REWRITE_REASON)


def labels_snapshot(path: Path) -> dict[str, dict[str, str | None]] | None:
    """The labels snapshot, or None when it is absent, unreadable or not an object.

    A snapshot that is present and empty is ``{}``: callers that must tell the two
    apart (a label may be what marks a branch cleanable) read it here.
    """
    try:
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log_and_continue(
            logger, exc, reason="an unreadable labels snapshot means names-only ordering"
        )
        return None
    if not isinstance(data, dict):
        logger.info("branch_creation: labels snapshot is not an object: %s", path)
        return None
    return {
        str(name): {str(key): value for key, value in entry.items()}
        for name, entry in data.items()
        if isinstance(entry, dict)
    }


def read_labels(path: Path) -> dict[str, dict[str, str | None]]:
    """The labels snapshot, or ``{}`` when it is absent or unreadable."""
    return labels_snapshot(path) or {}


# --- reading refs ---------------------------------------------------------------------


class _RefRead(NamedTuple):
    """What one ``for-each-ref`` of the branch guard reads."""

    refs: list[_Ref]
    default: str | None
    #: The local copies of the remote's non-branch holder refs (Plan 00656 R1).
    holders: tuple[str, ...]


def _read_refs(repo: Path, config: BranchesConfig) -> _RefRead | str:
    """Every local (and remote) ref, the default name and the holder copies, or git's error text.

    The holder copies ride the same ``for-each-ref`` so the creation verdict stays
    within its call budget; they are never refs of their own.
    """
    holder_namespaces = local_patterns(config)
    holder_prefixes = tuple(f"{namespace}/" for namespace in holder_namespaces)
    namespaces = [_HEADS.rstrip("/")]
    if config.wip.count_remote:
        namespaces.append(f"{_REMOTES}{config.remote}")
    namespaces.extend(holder_namespaces)
    result = run_git(
        repo, "for-each-ref", f"--format={_FORMAT}", *namespaces, timeout=branch_metadata_timeout()
    )
    if result.returncode != 0:
        return result.stderr.strip() or f"git exited {result.returncode}"
    remote_prefix = f"{_REMOTES}{config.remote}/"
    head_ref = f"{remote_prefix}HEAD"
    # The same resolution the branch inventory uses, so the guard and the report
    # agree on the default whatever `wip.count_remote` says.
    default = git_sync.resolve_default_branch(config, repo)
    refs: list[_Ref] = []
    holders: list[str] = []
    # Not splitlines(): it also breaks on \x1c-\x1e, which a trailer value may hold.
    for line in result.stdout.split("\n"):
        fields = line.split(_FIELD_SEP)
        if len(fields) != _FIELD_COUNT:
            continue
        refname, tip, committed, _symref, parked, author = fields
        if refname == head_ref:
            continue
        if holder_prefixes and refname.startswith(holder_prefixes):
            holders.append(refname)
            continue
        local = refname.startswith(_HEADS)
        name = refname.removeprefix(_HEADS) if local else refname.removeprefix(remote_prefix)
        refs.append(
            _Ref(
                name,
                tip,
                float(committed or 0),
                local,
                refname,
                bool(parked.strip(_UNIT_SEP)),
                author.strip().removeprefix("<").removesuffix(">"),
            )
        )
    return _RefRead(refs, default, tuple(holders))


def _is_ancestor(repo: Path, ancestor: str, descendant: str) -> bool:
    result = run_git(
        repo, "merge-base", "--is-ancestor", ancestor, descendant, timeout=Timeout.GIT_CONTEXT
    )
    return result.returncode == 0


def expired_park_names(
    records: Mapping[str, ParkRecord], config: BranchesConfig, *, now: float | None = None
) -> frozenset[str]:
    """Branches whose park record has used up ``parked.max_age_days`` in total (D9).

    ``parked.mode: off`` watches no park, so nothing expires then.
    """
    if config.parked.mode == "off":
        return frozenset()
    moment = time.time() if now is None else now
    max_age = config.effective_pool_max_age(Pool.PARKED)
    return frozenset(
        name for name, record in records.items() if park_expired(record, max_age, now=moment)
    )


def expired_park_lines(names: Sequence[str]) -> tuple[str, ...]:
    """The creation guard's naming of expired parks: each counts as open work, two routes."""
    return tuple(
        f"{name}: parked past branches.parked.max_age_days in total, so it counts as open "
        f"work. {EXPIRED_PARK_ROUTES[0].upper()}{EXPIRED_PARK_ROUTES[1:]}."
        for name in sorted(names)
    )


def _with_standing_parks(
    repo: Path, config: BranchesConfig, refs: list[_Ref], records: Mapping[str, ParkRecord]
) -> list[_Ref]:
    """``refs`` with each remote copy that sits behind a standing local park marked parked.

    A park whose push was rejected leaves the park commit only in the local
    branch; the remote still holds the older tip, so the same-tip group would
    otherwise read OPEN (DESIGN.md section 2.4). The park stands while the local
    tip covers it (:func:`park_covers_tip`: the recorded park commit, or later
    commits on top of it inside the parked pool's ``max_age_days``); the remote
    copy is then the park's own past, because its tip is an ancestor of the park
    commit.
    """
    max_age = config.effective_pool_max_age(Pool.PARKED)
    expired = expired_park_names(records, config)
    # Past its total parked time the work is open, whatever its tip says (Plan 00637 D9).
    refs = [replace(ref, parked=False) if ref.name in expired else ref for ref in refs]
    records = {name: record for name, record in records.items() if name not in expired}
    standing = {
        ref.name: record
        for ref in refs
        if ref.local
        and (record := records.get(ref.name))
        and park_covers_tip(
            record,
            ref.tip,
            max_age_days=max_age,
            is_ancestor=lambda ancestor, descendant: _is_ancestor(repo, ancestor, descendant),
        )
    }
    return [_with_standing_park(repo, ref, standing) for ref in refs]


def _with_standing_park(repo: Path, ref: _Ref, standing: dict[str, ParkRecord]) -> _Ref:
    """``ref`` marked parked when a standing park covers it, else unchanged.

    A local tip with a standing record but no park trailer is a park with no
    commit: it is parked, and its age is the record's. A remote copy is parked
    when it is the standing park's own past.
    """
    record = standing.get(ref.name)
    if record is None or ref.parked:
        return ref
    if ref.local:
        return replace(ref, parked=True, committed=float(record.parked_at))
    if _is_ancestor(repo, ref.tip, record.sha):
        return replace(ref, parked=True)
    return ref


def _owned_refs(repo: Path, refs: list[_Ref]) -> list[_Ref]:
    """``refs`` without the foreign branches, which no pool counts (DESIGN.md section 2.2).

    The owner rule is the inventory's (:class:`OwnerRule`): a branch is mine with
    a local ref, a creator record, or a remote tip authored by ``user.email``.
    """
    rule = OwnerRule(repo)
    local_names = {ref.name for ref in refs if ref.local}
    return [
        ref
        for ref in refs
        if ref.local
        or rule.is_mine(
            ref.name, has_local=ref.name in local_names, author_email=ref.author_email or None
        )
    ]


def _default_targets(config: BranchesConfig, refs: list[_Ref], default: str | None) -> list[str]:
    """The default branch's refs that exist (remote-tracking first, then local)."""
    if default is None:
        return []
    listed = {ref.refname for ref in refs}
    return [
        ref
        for ref in (f"{_REMOTES}{config.remote}/{default}", f"{_HEADS}{default}")
        if ref in listed
    ]


def _pushed_line_targets(config: BranchesConfig, refs: list[_Ref]) -> list[str]:
    """The remote copies of the declared integration lines, merge targets beside the default.

    A merge into a declared integration line finishes a branch as a merge into the
    default does (owner ruling Q33). Only the remote's copy of a line proves it: a
    merge made only in a local line can still be lost. The inventory also accepts a
    local line with no remote copy; the creation guard does not, so it never counts
    less open work than a pushed line proves.
    """
    return [
        ref.refname
        for ref in refs
        if ref.refname.startswith(f"{_REMOTES}{config.remote}/")
        and matches_any_glob(ref.name, config.integration_lines)
    ]


def _merged_refnames(
    repo: Path,
    config: BranchesConfig,
    refs: list[_Ref],
    default: str | None,
    holders: Sequence[str] = (),
    reflogs: _Reflogs | None = None,
) -> set[str]:
    """Refs already in the default branch (remote copy or local) or a pushed line, in one git call.

    Repeated ``--merged`` options OR together. A failed call returns the empty
    set, which leaves every branch in the pool its other facts decide: the
    guard then over-counts open work rather than under-counting it.
    """
    targets = _default_targets(config, refs, default)
    if not targets:
        return set()
    namespaces = [_HEADS.rstrip("/"), f"{_REMOTES}{config.remote}"]
    lines = _pushed_line_targets(config, refs)
    # A tip held by a copy of a remote holder ref (any configured non-branch namespace, refreshed
    # by the hygiene run) is handed over too (Plan 00656 R1), so it is not open work.
    # ``holders`` comes from the one :func:`_read_refs` listing.
    result = run_git(
        repo,
        "for-each-ref",
        *(f"--merged={target}" for target in (*targets, *lines, *holders)),
        "--format=%(refname)",
        *namespaces,
        timeout=branch_metadata_timeout(),
    )
    if result.returncode != 0:
        logger.info("branch_creation: merged listing failed: %s", result.stderr.strip())
        return set()
    merged = {line for line in result.stdout.splitlines() if line}
    merged -= _unstarted_refnames(repo, config, refs, default, merged, reflogs or _Reflogs(repo))
    return merged | _proven_refnames(repo, config, refs, targets, merged)


class _Reflogs:
    """The reflogs of one pool read, fetched by name and never twice.

    The unstarted rule and the stub rule both judge branches by reflog; this makes
    the second ask free when it names branches the first already read.
    """

    def __init__(self, repo: Path) -> None:
        self._repo = repo
        self._entries: dict[str, tuple[ReflogEntry, ...]] = {}
        self._asked: set[str] = set()
        self._failed: set[str] = set()
        self.stderr = ""

    def read(
        self, names: Sequence[str], timeout: float | None = None
    ) -> dict[str, tuple[ReflogEntry, ...]] | None:
        """The entries of ``names`` (a branch with none is absent); None when a read failed.

        ``timeout`` bounds the one git call this may make; None is the metadata budget.
        """
        missing = sorted(set(names) - self._asked)
        if missing:
            each = branch_metadata_timeout() if timeout is None else timeout
            result = run_git(self._repo, *reflogs_args(missing), timeout=each)
            parsed = parse_reflogs(result)
            self._asked.update(missing)
            if parsed is None:
                self._failed.update(missing)
                self.stderr = result.stderr.strip() or f"git exited {result.returncode}"
            else:
                self._entries.update(parsed)
        if self._failed & set(names):
            return None
        return {name: self._entries[name] for name in names if name in self._entries}


def _unstarted_refnames(
    repo: Path,
    config: BranchesConfig,
    refs: list[_Ref],
    default: str | None,
    merged: set[str],
    reflog_cache: _Reflogs,
) -> set[str]:
    """The merged-looking work refs that are just-created open work, not merged.

    The inventory's rule (:func:`branch_reflog.judge_branch`), read through the one
    batched ``git log -g`` its reflog read uses: a branch with no commit of its own,
    younger than ``unstarted_grace_hours``, sits at the tip of the default or of a
    pushed integration line and so lists as merged until its first commit. The first
    ref may be the remote one (a landing branch pushed before it exists locally): a
    remote ref whose name has no local candidate has no local reflog, so it is aged by
    its remote-tracking ref's own reflog, else that ref file's time, else the tip's
    date. A name whose local ref is a candidate is one branch, judged by the local
    reflog, and every ref of it is held open together; when the local ref is not a
    candidate (it moved on, or is not merged) the remote ref is judged on its own. A failed
    reflog call leaves the batch unreadable, which ages every candidate by its
    creation time instead, so it is held open only while young: the guard over-counts
    open work rather than under-counting it, the direction this module already takes.
    """
    target_refs = {*_default_targets(config, refs, default), *_pushed_line_targets(config, refs)}
    target_tips = {ref.tip for ref in refs if ref.refname in target_refs}
    candidates = [
        ref
        for ref in refs
        if ref.refname in merged
        and is_work_branch(ref.name, config, default)
        and sits_at_a_target_tip(ref.tip, target_tips)
    ]
    local = {ref.name: ref for ref in candidates if ref.local}
    remote_only = {ref.name: ref for ref in candidates if not ref.local and ref.name not in local}
    if not candidates:
        return set()
    names = sorted(local)
    reflogs = reflog_cache.read(names) if names else {}
    if reflogs is None:
        logger.info(
            "branch_creation: reflog read failed, ageing by creation time: %s", reflog_cache.stderr
        )

    @cache
    def worktrees() -> Mapping[str, Path] | None:
        return worktrees_by_branch(repo)

    @cache
    def common_dir() -> Path | None:
        return read_common_dir(repo, timeout=branch_metadata_timeout())

    def created(name: str) -> int:
        return creation_time(
            name, local[name].committed, worktrees=worktrees(), common_dir=common_dir()
        )

    def created_remote(name: str) -> int:
        directory = common_dir()
        if directory is not None:
            stamps = (
                remote_reflog_created(directory, config.remote, name),
                loose_ref_mtime(directory, name, f"remotes/{config.remote}"),
            )
            found = next((stamp for stamp in stamps if stamp is not None), None)
            if found is not None:
                return found
        return int(remote_only[name].committed)

    now = time.time()
    grace = config.unstarted_grace_hours * 3600
    young = unstarted_names(
        names, reflogs, now=now, grace_seconds=grace, fallback_created=created
    ) | unstarted_names(
        sorted(remote_only), {}, now=now, grace_seconds=grace, fallback_created=created_remote
    )
    return {ref.refname for ref in candidates if ref.name in young}


def _empty_topped_refnames(
    repo: Path,
    config: BranchesConfig,
    work_refs: list[_Ref],
    refs: list[_Ref],
    default: str | None,
    merged: set[str],
    reflog_cache: _Reflogs,
) -> set[str]:
    """Unmerged refs whose only commits beyond a merge target are empty-tree commits.

    The delete decision's rule (:func:`empty_top_run`): empty-tree commits at the top of a
    branch (a park marker is one) hold nothing, so a ref whose remaining tip is an ancestor
    of the default, or of a pushed integration line, is merged and the decision deletes it.
    Offline: the targets are the remote-tracking and local refs already listed. The range
    is walked only for a tip that is itself empty (:func:`empty_started_bases`). A local branch
    still inside the unstarted grace is open work about to start, not held here
    (:func:`_young_empty_started`).
    """
    targets = [*_default_targets(config, refs, default), *_pushed_line_targets(config, refs)]
    if not targets:
        return set()
    open_refs = [ref for ref in work_refs if ref.refname not in merged]
    # One batched read of every tip; a tip git cannot read stays open work (not held here).
    starts = empty_started_bases(
        repo, [ref.tip for ref in open_refs], targets, timeout=Timeout.GIT_CONTEXT
    )
    held = {ref.refname: base for ref in open_refs if (base := starts[ref.tip].base) is not None}
    return set(held) - _young_empty_started(repo, config, work_refs, held, reflog_cache)


def _young_empty_started(
    repo: Path,
    config: BranchesConfig,
    work_refs: list[_Ref],
    held: Mapping[str, str],
    reflog_cache: _Reflogs,
) -> set[str]:
    """The local ``held`` refs created at their base and still inside the unstarted grace.

    ``held`` maps a ref to the target tip its empty commits sit on.
    """
    local = {ref.name: ref for ref in work_refs if ref.local and ref.refname in held}
    names = sorted(local)
    if not names:
        return set()
    reflogs = reflog_cache.read(names)
    common = read_common_dir(repo, timeout=branch_metadata_timeout())
    kept = grace_keeping_shas(
        repo, reflogs, {name: local[name].tip for name in names}, timeout=Timeout.GIT_CONTEXT
    )
    young = unstarted_names(
        names,
        reflogs,
        now=time.time(),
        grace_seconds=config.unstarted_grace_hours * 3600,
        fallback_created=lambda name: creation_time(
            name, local[name].committed, worktrees=None, common_dir=common
        ),
        empty_base={name: held[local[name].refname] for name in names},
        kept_shas=kept,
    )
    return {local[name].refname for name in young}


def _proven_refnames(
    repo: Path, config: BranchesConfig, refs: list[_Ref], targets: list[str], merged: set[str]
) -> set[str]:
    """Refs whose net-change proof is cached for this tip and default.

    Creation READS cached proofs only and never computes one: it is read-only and
    offline, so it runs no ``git diff``, ``ls-tree`` or ``cherry`` itself. The proof
    is computed on the explicit commands (the remote delete proof, ``branch-sweep``)
    and cached by algorithm version, tip and default sha. A squash-merged branch
    therefore counts as open until one of those commands has proven it, which only
    over-counts open work (the safe direction). An integration line is never read
    this way: the proof is keyed by tip alone, so a line whose tip equals a proven
    feature tip would otherwise be taken for merged, and a line is only ever merged
    by ancestry.
    """
    # The writer (the remote-delete proof) keys by the REMOTE-tracking default's sha
    # alone (Plan 00626), so only that target's sha can find its entries.
    default_shas = [
        ref.tip for ref in refs if ref.refname in targets and ref.refname.startswith(_REMOTES)
    ]
    if not default_shas:
        return set()
    proofs = read_merge_proofs(repo)
    if not proofs:
        return set()
    return {
        ref.refname
        for ref in refs
        if ref.refname not in merged
        and not matches_any_glob(ref.name, config.integration_lines)
        and proofs.get(merge_proof_key(ref.tip, default_shas), TIER_UNPROVEN) != TIER_UNPROVEN
    }


def _tip_label(ref: _Ref, labels: Labels) -> Mapping[str, str | None]:
    """The snapshot label for ``ref``, or ``{}`` when the ref has moved since it was written.

    The snapshot is keyed by name and is written once per session, so a branch
    that gained commits afterwards would otherwise keep a "merged" verdict that
    no longer holds. A label with no recorded tip is not trusted either.
    """
    label = labels.get(ref.name, {})
    recorded = label.get("local_tip" if ref.local else "remote_tip")
    return label if recorded == ref.tip else {}


def _display_label(ref: _Ref, labels: Labels) -> Mapping[str, str | None]:
    """The label that orders and annotates ``ref`` in the deny list.

    Looser than :func:`_tip_label`: a label with no recorded tip still orders the list,
    but one recorded at a different tip describes a branch that has since moved, so its
    group and suggested action would mislead and it is dropped.
    """
    label = labels.get(ref.name, {})
    recorded = label.get("local_tip" if ref.local else "remote_tip")
    return {} if recorded and recorded != ref.tip else label


def _ref_pool(ref: _Ref, merged: set[str], labels: Labels) -> Pool | None:
    """One ref's pool, by the rule the sweep shares (:func:`pool_for_ref`)."""
    return pool_for_ref(
        merged=ref.refname in merged or _tip_label(ref, labels).get("group") in CLEANABLE_GROUPS,
        parked=ref.parked,
    )


def _group_pool(pools: list[Pool | None]) -> Pool | None:
    """A work group's pool: open beats parked, and parked beats merged."""
    if Pool.OPEN in pools:
        return Pool.OPEN
    if Pool.PARKED in pools:
        return Pool.PARKED
    return None if None in pools else Pool.MERGED


def _work_groups(
    refs: list[_Ref],
    merged: set[str] | None = None,
    labels: Labels | None = None,
) -> list[_Work]:
    """Union-find over names and tips: one entry per connected piece of work."""
    parent: dict[str, str] = {}

    def find(node: str) -> str:
        parent.setdefault(node, node)
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for ref in refs:
        parent[find(f"n:{ref.name}")] = find(f"t:{ref.tip}")
    members: dict[str, list[_Ref]] = {}
    for ref in refs:
        members.setdefault(find(f"n:{ref.name}"), []).append(ref)
    groups: list[_Work] = []
    for group in members.values():
        # A stale group is shown under a stale member: the verdict and the keep it
        # advises must name a branch the keep can actually clear, never a kept sibling.
        stale_refs = [ref for ref in group if _tip_label(ref, labels or {}).get("stale")]
        shown = stale_refs or group
        local = sorted(ref.name for ref in shown if ref.local)
        name = local[0] if local else sorted(ref.name for ref in shown)[0]
        groups.append(
            _Work(
                name=name,
                names=frozenset(ref.name for ref in group),
                committed=max(ref.committed for ref in group),
                on_remote=any(not ref.local for ref in group),
                on_local=any(ref.local for ref in group),
                pool=_group_pool([_ref_pool(ref, merged or set(), labels or {}) for ref in group]),
                stale=any(_tip_label(ref, labels or {}).get("stale") for ref in group),
                label=next(
                    (_display_label(ref, labels or {}) for ref in group if ref.name == name),
                    {},
                ),
                tips=frozenset(ref.tip for ref in group),
            )
        )
    return groups


# --- rendering ------------------------------------------------------------------------


def _detail(work: _Work, now: float, worktrees: Mapping[str, Path] | None) -> str:
    age = max(0, int((now - work.committed) // _SECONDS_PER_DAY))
    where = worktrees.get(work.name) if worktrees is not None else None
    place = f", worktree {where}" if where is not None else ""
    return f"{work.name} ({age}d old{place})"


def work_rank(work: _Work) -> int:
    """Sort key putting the cheapest-to-close group first (merged ... live)."""
    group = work.label.get("group")
    return _GROUP_ORDER.index(group) if group in _GROUP_ORDER else len(_GROUP_ORDER)


def _cap_lines(
    groups: list[_Work],
    stacks: tuple[WorkStack, ...],
    open_count: int,
    config: BranchesConfig,
    now: float,
    worktrees: Mapping[str, Path] | None,
) -> tuple[list[str], list[str]]:
    """``(lines, fixes)`` for the open-work cap: one line per stream, a stack as one line."""
    by_name = {work.name: work for work in groups}
    # Each stream is listed by its bottom link, the one to land (or close) first.
    ordered = sorted(
        stacks,
        key=lambda stack: (
            work_rank(by_name[stack.bottom]),
            by_name[stack.bottom].committed,
            stack.bottom,
        ),
    )
    lines = [
        f"Open work branches: {open_count} (cap {config.effective_wip_cap()}; a stack of "
        f"dependent branches counts once up to branches.wip.stack_max_depth "
        f"{config.wip.stack_max_depth}). Finish (merge) one, {POOL_PARK_CLAUSE}, or delete "
        f"it ({POOL_DELETE_CONDITION}), before starting another. Note that "
        f"{POOL_DETACHED_CLAUSE}:"
    ]
    park = daemon_cli_command_for_docs("branch-park")
    fixes: list[str] = []
    for stack in ordered[:DENY_LIST_LIMIT]:
        work = by_name[stack.bottom]
        group = work.label.get("group")
        # Merging is the better outcome, so a snapshot action wins; without one the
        # always-valid way out is a park, which keeps the work and frees the slot.
        action = work.label.get("action") or f"{park} {work.name} --reason ..."
        fixes.append(action)
        suffix = f"  [{group}]" if group else ""
        if stack.depth > 1:
            what = (
                f"{stack_line(stack, config.wip.stack_max_depth)}; {_detail(work, now, worktrees)}"
            )
        else:
            what = _detail(work, now, worktrees)
        lines.append(f"  - {what}{suffix}  -> {action}")
    if len(ordered) > DENY_LIST_LIMIT:
        lines.append(f"  ... and {len(ordered) - DENY_LIST_LIMIT} more")
    remote_only = _remote_only_clause(groups, config)
    if remote_only is not None:
        lines.append(remote_only)
    lines.append(BRANCH_LIMIT_PRINCIPLE)
    return lines, fixes


def _dormant_work(
    groups: list[_Work], config: BranchesConfig, labels: Labels
) -> tuple[list[_Work], list[_Work]]:
    """``(block-stage, noisy-stage)`` work from the labels snapshot's inventory stages.

    The inventory already aged and parked-checked each branch when the snapshot
    was written, so no age is computed here. ``dormancy.mode: warn`` folds the
    block stage into the noisy one; ``off`` reports nothing.
    """
    mode = config.dormancy.mode
    if mode == "off":
        return [], []
    blocking: list[_Work] = []
    noisy: list[_Work] = []
    for work in groups:
        stage = next(
            (
                labels[name].get("stage")
                for name in (work.name, *sorted(work.names))
                if labels.get(name, {}).get("stage")
            ),
            None,
        )
        if stage == DormancyStage.BLOCK and mode == "block":
            blocking.append(work)
        elif stage in (DormancyStage.NOISY, DormancyStage.BLOCK):
            noisy.append(work)
    return blocking, noisy


def _dormancy_deny_lines(
    blocking: list[_Work], now: float, worktrees: Mapping[str, Path] | None
) -> tuple[list[str], list[str]]:
    """``(lines, fixes)`` for the dormant branches at the block stage."""
    lines = [
        f"Dormant branches are blocking new work. Finish and merge each one, {POOL_PARK_CLAUSE} "
        f"(`hooks-daemon branch-park <name> --reason ...`), or delete it (`delete-branch`, "
        f"{POOL_DELETE_CONDITION}):"
    ]
    park = daemon_cli_command_for_docs("branch-park")
    delete = daemon_cli_command_for_docs("delete-branch")
    fixes: list[str] = []
    ordered = sorted(blocking, key=lambda work: (work.committed, work.name))
    for work in ordered[:DENY_LIST_LIMIT]:
        park_fix = f"{park} {work.name} --reason ..."
        delete_fix = f"{delete} {work.name}"
        fixes.extend((park_fix, delete_fix))
        lines.append(f"  - {_detail(work, now, worktrees)}")
        lines.append(
            f"      -> {park_fix}; or {delete_fix} (only when the guard proves nothing is lost)"
        )
    if len(ordered) > DENY_LIST_LIMIT:
        lines.append(f"  ... and {len(ordered) - DENY_LIST_LIMIT} more")
    lines.append(BRANCH_LIMIT_PRINCIPLE)
    return lines, fixes


def _dormancy_context_lines(
    noisy: list[_Work], now: float, worktrees: Mapping[str, Path] | None
) -> list[str]:
    ordered = sorted(noisy, key=lambda work: (work.committed, work.name))
    details = ", ".join(_detail(work, now, worktrees) for work in ordered[:DUPLICATE_LIST_LIMIT])
    return [
        f"Dormant branches need attention: {details}. Finish them, or {POOL_PARK_CLAUSE} "
        "(`hooks-daemon branch-park <name> --reason ...`), or delete them (only when the "
        f"guard proves nothing is lost, or a reviewer's verdict (`{VOTE_REQUEST_LINE}`) "
        "finds them to hold no value; your own assertion never counts)."
    ]


def _stale_parked(parked: list[_Work], config: BranchesConfig, now: float) -> list[_Work]:
    """Parked work whose park commit is at least ``parked.max_age_days`` old."""
    max_age = config.effective_pool_max_age(Pool.PARKED)
    return [work for work in parked if (now - work.committed) / _SECONDS_PER_DAY >= max_age]


def _parked_pool_lines(
    parked: list[_Work],
    stale: list[_Work],
    config: BranchesConfig,
    now: float,
    worktrees: Mapping[str, Path] | None,
) -> tuple[list[str], list[str]]:
    """``(lines, fixes)`` for the parked pool."""
    cap = config.effective_pool_cap(Pool.PARKED)
    stale_names = {work.name for work in stale}
    head = f"Parked branches: {len(parked)} (cap {cap}, branches.parked.cap)"
    if len(parked) >= cap:
        head += " are over the cap" if len(parked) > cap else " are at the cap"
    if stale:
        head += (
            f"; {len(stale)} stale (past branches.parked.max_age_days "
            f"{config.effective_pool_max_age(Pool.PARKED)})"
        )
    advice = (
        "Clear or merge one before starting another"
        if len(parked) > cap or stale
        else "Creating is still allowed, but clear or merge one soon"
    )
    lines = [
        f"{head}. {advice}, or delete it "
        f"({POOL_DELETE_CONDITION}); {POOL_PARK_CLAUSE} if it must be re-parked:"
    ]
    park = daemon_cli_command_for_docs("branch-park")
    delete = daemon_cli_command_for_docs("delete-branch")
    ordered = sorted(
        parked, key=lambda work: (work.name not in stale_names, work.committed, work.name)
    )
    fixes: list[str] = []
    for work in ordered[:DENY_LIST_LIMIT]:
        flag = "  [STALE]" if work.name in stale_names else ""
        clear = f"{park} {work.name} --clear"
        remove = f"{delete} {work.name}"
        action = f"{clear} (local for an unpublished branch), then merge it; or {remove} (only when the guard proves nothing is lost)"
        fixes.extend((clear, remove))
        if work.name in stale_names:
            repark = f"{park} {work.name} --reason ..."
            action += f"; or re-park it with a new reason: {repark}"
            fixes.append(repark)
        lines.append(f"  - {_detail(work, now, worktrees)}{flag}")
        lines.append(f"      -> {action}")
    if len(ordered) > DENY_LIST_LIMIT:
        lines.append(f"  ... and {len(ordered) - DENY_LIST_LIMIT} more")
    lines.append(BRANCH_LIMIT_PRINCIPLE)
    return lines, fixes


def _without_standing_keeps(
    repo: Path, config: BranchesConfig, merged: list[_Work], moment: float
) -> list[_Work]:
    """The merged work that still counts against the cap: a standing keep leaves the count.

    A keep with a recorded reason, inside ``branches.merged.max_age_days``, frees its
    slot (N796); a work whose every name stands kept leaves, so a twin with no keep holds
    it in. The keep notes are read offline; unreadable notes leave everything counted.
    """
    if not merged:
        return merged
    wanted = {name: work.tips for work in merged for name in work.names}
    keeps = read_branch_keeps(repo, wanted, config.remote)
    max_age = config.effective_pool_max_age(Pool.MERGED)

    def standing(name: str) -> bool:
        keep = keeps.get(name)
        return keep is not None and not keep_lapsed(keep.at, now=moment, max_age_days=max_age)

    return [work for work in merged if not all(standing(name) for name in work.names)]


def _stale_merged(merged: list[_Work]) -> list[_Work]:
    """Merged work the labels snapshot marks stale (unkept or lapsed) at its current tip."""
    return [work for work in merged if work.stale]


#: The route for a merged branch that has a worktree (N845): the whole reap first, a keep
#: only for what it still refuses (its KEEP line names the reason).
MERGED_WORKTREE_ROUTE: Final[str] = (
    "`{reap}` " + WHOLE_REAP_DOES + " and deletes the branch. If it keeps the worktree, its "
    "KEEP line names why: resolve that, or keep the branch on purpose with `{keep_fix}`"
)


def _merged_pool_lines(
    merged: list[_Work],
    stale: list[_Work],
    config: BranchesConfig,
    now: float,
    worktrees: Mapping[str, Path] | None,
) -> tuple[list[str], list[str]]:
    """``(lines, fixes)`` for the merged pool."""
    cap = config.effective_pool_cap(Pool.MERGED)
    stale_names = {work.name for work in stale}
    head = f"Merged branches: {len(merged)} (cap {cap}, branches.merged.cap)"
    if len(merged) >= cap:
        head += " are over the cap" if len(merged) > cap else " are at the cap"
    if stale:
        head += (
            f"; {len(stale)} stale (neither deleted nor kept: stale from day 0 whatever its "
            "age, since the age is the tip commit's and only a keep is aged; or kept and the "
            "keep lapsed past branches.merged.max_age_days "
            f"{config.effective_pool_max_age(Pool.MERGED)})"
        )
    keep = daemon_cli_command_for_docs("branch-keep")
    remote = any(work.on_remote for work in merged)
    lines = [
        f"{head}. Delete the merged branches (branch-sweep deletes only what its proof shows "
        f"loses nothing; a branch it will not delete goes through `{VOTE_REQUEST_LINE}`; "
        "your own assertion never counts), or keep one with a reason:",
        sweep_clean_line(remote=remote),
    ]
    sweep = sweep_clean_command(remote=remote)
    fixes = [sweep]
    ordered = sorted(
        merged, key=lambda work: (work.name not in stale_names, work.committed, work.name)
    )
    for work in ordered[:DENY_LIST_LIMIT]:
        flag = "  [STALE]" if work.name in stale_names else ""
        lines.append(f"  - {_detail(work, now, worktrees)}{flag}")
        keep_fix = f"{keep} {work.name} --reason ..."
        if worktrees is not None and work.name in worktrees:
            # N845: the whole reap takes a merged worktree's leftovers; a keep
            # is only the fallback for what it still refuses.
            reap = whole_reap_command(worktrees[work.name].name)
            route = MERGED_WORKTREE_ROUTE.format(reap=reap, keep_fix=keep_fix)
            lines.append(f"      -> {route}")
            continue
        fixes.append(keep_fix)
        lines.append(f"      -> keep it: {keep_fix}")
    if len(ordered) > DENY_LIST_LIMIT:
        lines.append(f"  ... and {len(ordered) - DENY_LIST_LIMIT} more")
    lines.append(BRANCH_LIMIT_PRINCIPLE)
    return lines, fixes


def _duplicates(new_name: str, groups: list[_Work], remote: str) -> list[_Work]:
    new_stem = stem(new_name, remote)
    new_numbers = number_tokens(new_stem)
    found: list[_Work] = []
    for work in groups:
        if new_name in work.names:
            continue
        other = stem(work.name, remote)
        if other == new_stem or new_numbers & number_tokens(other):
            found.append(work)
    return sorted(found, key=lambda work: -work.committed)


def _merges_onto_an_older_tip(
    repo: Path,
    config: BranchesConfig,
    refs: list[_Ref],
    default: str | None,
    works: Sequence[_Work],
) -> set[str]:
    """Names of ``works`` whose every tip is a merge onto an OLDER tip of the default.

    Such a branch (a ci/ merge that failed CI after the line moved on) cannot land
    more work: a further merge on it has the old merge as its first parent, not the
    line's current tip (GitHub #1011). A tip is that shape when its first parent is
    on the line but is not a current tip of it, AND it brings in a parent that is not
    on the line, AND no current tip of the line is already inside it. A branch that
    merged the line into its own work brings in only line commits, which is how a
    long-lived branch that landed part of its work and then synced is told apart. A
    git failure finds none, which leaves the general hint, and that already names a
    fresh branch.
    """
    wanted = _default_targets(config, refs, default)
    targets = {ref.refname: ref.tip for ref in refs if ref.refname in wanted}
    tips = sorted({tip for work in works for tip in work.tips})
    if not targets or not tips:
        return set()
    timeout = branch_metadata_timeout()
    listing = run_git(repo, "rev-list", "--no-walk=unsorted", "--parents", *tips, timeout=timeout)
    if listing.returncode != 0:
        logger.info("branch_creation: tip parents unreadable: %s", listing.stderr.strip())
        return set()
    known: dict[tuple[str, str], bool] = {}

    def on_line(commit: str) -> bool:
        """``commit`` is held by a current tip of the line (cached).

        A failed ``merge-base`` (exit 128) reads as "not on the line". For the first
        parent that fails safe (not stuck); for a later parent it leans to "stuck".
        Either way only the hint's wording changes, never a verdict.
        """
        for target in targets:
            if (commit, target) not in known:
                found = run_git(
                    repo, "merge-base", "--is-ancestor", commit, target, timeout=timeout
                )
                known[(commit, target)] = found.returncode == 0
            if known[(commit, target)]:
                return True
        return False

    def stuck(line: str) -> bool:
        tip, *parents = line.split()
        if len(parents) < 2 or parents[0] in targets.values():
            return False
        if not on_line(parents[0]) or all(on_line(parent) for parent in parents[1:]):
            return False
        # The literal test: the line's current tip is not already inside the branch.
        return not any(
            run_git(repo, "merge-base", "--is-ancestor", current, tip, timeout=timeout).returncode
            == 0
            for current in set(targets.values())
        )

    stuck_tips = {line.split()[0] for line in listing.stdout.splitlines() if stuck(line)}
    return {work.name for work in works if work.tips and work.tips <= stuck_tips}


def _duplicate_line(detail: str, default: str | None, stuck: bool) -> str:
    """The hint for one same-named branch: a possibility, never the only route (#1011)."""
    if stuck:
        line = default or "the default branch"
        return (
            f"A branch named like this one exists: {detail} -- its tip is a merge onto an "
            f"older tip of {line}, so a further merge on it would not sit on {line}'s "
            "current tip: open a fresh branch for this work."
        )
    return (
        f"A branch for this work may already exist: {detail} -- continue there if it can "
        "still take the work, or open a fresh branch where it cannot."
    )


# --- the verdict ----------------------------------------------------------------------


def _date(timestamp: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(timestamp))


def _kept_lines(kept: list[KeptWork], config: BranchesConfig) -> list[str]:
    """One line per kept branch that needs action: uncited, overdue, or unreadable (D7)."""
    from claude_code_hooks_daemon.core.branch_reject import cite_command, completion_days

    days = completion_days(config)
    lines: list[str] = []
    for work in kept:
        keep = work.keep
        if work.error:
            lines.append(f"  {keep.branch}: kept, but its state could not be read ({work.error})")
            continue
        due = _date(completion_due(keep, max_age_days=days))
        kept_on = _date(keep.recorded_at)
        if work.state == COMPLETION_OVERDUE:
            request = daemon_cli_command_for_docs("branch-reject", "request", keep.branch)
            lines.append(
                f"  {keep.branch}: kept and overdue (vote 3 kept it for completion on {kept_on}, "
                f"due {due}): finish and merge it, or put it to the vote again: "
                f"{request} --reasons '<why it should go>'"
            )
        elif not keep.citation:
            lines.append(
                f"  {keep.branch}: kept, no completion work (vote 3 answered complete on "
                f"{kept_on}, due {due}): file the work under a plan task or issue and cite it: "
                f"{cite_command(keep.branch)}"
            )
    return lines


def _standing_blocks(repo: Path, default: str | None) -> frozenset[str]:
    """Branches blocked on a blocker that has not resolved: in no capped pool (Plan 00637 D10).

    A blocker that cannot be read counts as resolved, so the branch stays counted as open.
    """
    standing: frozenset[str] = frozenset()
    try:
        records = read_block_records(repo)
        if records:
            lookups = default_lookups(repo, default)
            standing = frozenset(
                name
                for name, record in records.items()
                if not blocker_resolved(repo, record, lookups, blocks=records)
            )
    except BranchBlockError as exc:
        log_and_continue(
            logger,
            exc,
            reason="branch_creation: the blocks could not be read, so every branch is counted "
            "as open work rather than hidden from the pool",
        )
    return standing


def _monotonic() -> float:
    """The clock the stub budget runs on (a seam for tests)."""
    return time.monotonic()


def _verdict_start() -> float:
    """The moment a creation verdict began reading git."""
    return _monotonic()


class _StubDeadline:
    """The time the stub rule may spend on git: its own budget, never past the verdict's.

    The creation verdict is budgeted ``GIT_BRANCH_METADATA_MAX`` for each of its
    ``GIT_BRANCH_CREATION_CALLS`` calls (the WorktreeCreate event budget is sized
    for exactly that). The stub rule gets ``GIT_BRANCH_STUB_BUDGET`` of it, and
    whatever the verdict has already spent comes off, so it cannot extend the
    verdict. A stub not judged before the deadline stays counted.
    """

    def __init__(self, verdict_started: float) -> None:
        verdict_end = (
            verdict_started + Timeout.GIT_BRANCH_METADATA_MAX * Timeout.GIT_BRANCH_CREATION_CALLS
        )
        self._end = min(verdict_end, _monotonic() + Timeout.GIT_BRANCH_STUB_BUDGET)

    def timeout(self) -> float | None:
        """The timeout for the next git call; None when the deadline has passed."""
        left = self._end - _monotonic()
        if left <= 0:
            return None
        return min(branch_metadata_timeout(), left)


def _stub_refnames(
    repo: Path,
    config: BranchesConfig,
    refs: list[_Ref],
    work_refs: list[_Ref],
    merged: set[str],
    kept: frozenset[str],
    reflog_cache: _Reflogs,
    verdict_started: float,
) -> set[str]:
    """The local work refs that are a stub left at a dispatch base: no work, so not open work.

    An isolated agent's ``agent-<id>-<suffix>`` branch stays at the dispatch base
    while the agent works on a branch of its own. The branch holds no work when no
    reflog entry made a commit of its own (:func:`made_commits`), it is past the
    unstarted grace window (a younger one is work about to start), its tip is still
    the one it was created at (:func:`_made_nothing`), and its tip is contained in
    an integration line or in another counted branch. A branch whose worktree has uncommitted changes, or
    whose worktree cannot be read, is kept; so is any branch whose reflog cannot be
    read, and any branch not judged before the :class:`_StubDeadline`. Every doubt
    leaves the branch counted (over-counting is the safe direction).
    """
    candidates = [
        ref
        for ref in work_refs
        if ref.local and not ref.parked and ref.refname not in merged and ref.name not in kept
    ]
    integration = {
        ref.refname for ref in refs if matches_any_glob(ref.name, config.integration_lines)
    }
    # A stub needs something to be contained in: an integration line, or a second branch.
    if not candidates or not (integration or len(work_refs) > 1):
        return set()
    deadline = _StubDeadline(verdict_started)
    first = deadline.timeout()
    if first is None:
        return set()
    names = sorted(ref.name for ref in candidates)
    reflogs = reflog_cache.read(names, first)
    if reflogs is None:
        return set()
    now = time.time()
    grace = config.unstarted_grace_hours * 3600
    stubs = sorted(
        (
            ref
            for ref in candidates
            if _made_nothing(ref, reflogs.get(ref.name, ()))
            and _aged(reflogs[ref.name], now, grace)
        ),
        key=lambda ref: ref.name,
    )
    if not stubs:
        return set()
    listing = deadline.timeout()
    if listing is None:
        return set()
    # Two git calls: each gets half of what is left.
    worktrees = worktrees_by_branch(repo, listing / 2)
    if worktrees is None:
        return set()
    # No stub vouches for another, checked or not.
    stub_refnames = {ref.refname for ref in stubs}
    anchors = integration | {ref.refname for ref in work_refs if ref.refname not in stub_refnames}
    name_of = {ref.refname: ref.name for ref in refs}
    contained: dict[str, bool] = {}
    dropped: set[str] = set()
    for ref in stubs:
        # Past the deadline a stub stays counted.
        if ref.tip not in contained:
            allowed = deadline.timeout()
            if allowed is None:
                break
            contained[ref.tip] = _contained_in(repo, config, ref, anchors, name_of, allowed)
        if not contained[ref.tip]:
            continue
        worktree = worktrees.get(ref.name)
        allowed = deadline.timeout() if worktree is not None else 0.0
        if allowed is None:
            break
        if _worktree_clean(worktree, allowed):
            dropped.add(ref.refname)
    return dropped


def _made_nothing(ref: _Ref, entries: tuple[ReflogEntry, ...]) -> bool:
    """Whether the branch sits where it was created, with no commit of its own.

    The oldest reflog entry must be the creation (``branch: Created from``) and
    name the branch's current tip, so a branch that was rebased, fast-forwarded or
    reset since is not a stub, whatever its other entries say.
    """
    return (
        bool(entries)
        and not made_commits(entries)
        and entries[-1].subject.startswith(CREATED_SUBJECT)
        and bool(entries[-1].sha)
        and entries[-1].sha == ref.tip
    )


def _aged(entries: tuple[ReflogEntry, ...], now: float, grace: float) -> bool:
    """Whether the oldest reflog entry is past the unstarted grace window."""
    created = created_at(entries)
    return created is not None and now - created >= grace


def _contained_in(
    repo: Path,
    config: BranchesConfig,
    ref: _Ref,
    anchors: set[str],
    name_of: Mapping[str, str],
    timeout: float,
) -> bool:
    """Whether ``ref``'s tip is in some anchor ref other than a copy of ``ref`` itself."""
    result = run_git(
        repo,
        "for-each-ref",
        f"--contains={ref.tip}",
        "--format=%(refname)",
        _HEADS.rstrip("/"),
        f"{_REMOTES}{config.remote}",
        timeout=timeout,
    )
    if result.returncode != 0:
        return False
    return any(
        line in anchors and name_of.get(line) != ref.name for line in result.stdout.splitlines()
    )


def _worktree_clean(worktree: Path | None, timeout: float) -> bool:
    """Whether the branch's worktree has no uncommitted change; no worktree is clean.

    A status git cannot read counts as not clean.
    """
    if worktree is None:
        return True
    result = run_git(worktree, "status", "--porcelain", SEE_UNTRACKED, timeout=timeout)
    return result.returncode == 0 and not result.stdout.strip()


def rescued_names(refs: Sequence[_Ref], standing: Mapping[str, RescueRecord]) -> frozenset[str]:
    """The standing rescues whose every copy, local and remote, is at the rescued commit.

    A copy past that commit is new work on the name, so the rescue no longer holds it.
    """
    return frozenset(
        name
        for name, record in standing.items()
        if all(ref.tip == record.sha for ref in refs if ref.name == name)
    )


def _pool_groups(
    repo: Path,
    config: BranchesConfig,
    refs: list[_Ref],
    default: str | None,
    labels: Labels,
    parks: Mapping[str, ParkRecord],
    kept: frozenset[str] = frozenset(),
    holders: Sequence[str] = (),
    verdict_started: float | None = None,
    rescued: frozenset[str] = frozenset(),
) -> list[_Work]:
    """Every connected piece of work with its pool: the one builder verdict and report use.

    ``parks`` is the park records, read once by the caller (one git config process).
    A branch in ``rescued`` (a standing rescue, #821, every copy at the rescued commit)
    is in no pool, its pushed copy included.
    A branch in ``kept`` (a vote-3 ``complete`` holds it, D7) is open work even when
    parked: completion work counts in the open pool until it merges.
    """
    blocked = _standing_blocks(repo, default)
    work_refs = _with_standing_parks(
        repo,
        config,
        _owned_refs(
            repo,
            [
                ref
                for ref in refs
                if is_work_branch(ref.name, config, default)
                and ref.name not in blocked
                and ref.name not in rescued
            ],
        ),
        parks,
    )
    work_refs = [replace(ref, parked=False) if ref.name in kept else ref for ref in work_refs]
    reflog_cache = _Reflogs(repo)
    merged = _merged_refnames(repo, config, refs, default, holders, reflog_cache)
    started = _verdict_start() if verdict_started is None else verdict_started
    stubs = _stub_refnames(repo, config, refs, work_refs, merged, kept, reflog_cache, started)
    work_refs = [ref for ref in work_refs if ref.refname not in stubs]
    merged = merged | _empty_topped_refnames(
        repo, config, work_refs, refs, default, merged, reflog_cache
    )
    return _work_groups(work_refs, merged, labels)


def _ledger_of(
    repo: Path, config: BranchesConfig, open_groups: list[_Work], also: Sequence[str] = ()
) -> LedgerCharge:
    """What the active-wip ledger adds to the open count (the local copy; never fatal).

    ``also`` names branches counted elsewhere (the branch being created), so a ledger
    entry for one is not charged a second time.
    """
    counted = {name for work in open_groups for name in work.names} | set(also)
    return ledger_charge(repo, config.remote, counted)


def _open_stacks(
    repo: Path,
    config: BranchesConfig,
    refs: list[_Ref],
    default: str | None,
    open_groups: list[_Work],
) -> tuple[WorkStack, ...]:
    """The open groups' streams (Plan 00594 Task 4.6); unknown ancestry groups nothing."""
    return _open_streams(repo, config, refs, default, open_groups)[0]


def _open_streams(
    repo: Path,
    config: BranchesConfig,
    refs: list[_Ref],
    default: str | None,
    open_groups: list[_Work],
    start: str | None = None,
) -> tuple[tuple[WorkStack, ...], WorkStack | None]:
    """The open groups' streams, and the one a new branch cut at commit ``start`` would join.

    A branch just made still has the tip of the one it was cut from, so git alone cannot tell
    the two apart: a tip that two names share already has a dependent, and a further branch
    there would be a fork (GitHub #1169).
    """
    units = [WorkUnit(work.name, work.tips) for work in open_groups]
    ancestry = None
    tips = frozenset(tip for unit in units for tip in unit.tips)
    joins = start in tips and len({ref.name for ref in refs if ref.tip == start}) == 1
    if len(units) > 1 or joins:
        ancestry = read_tip_ancestry(repo, tips, _default_targets(config, refs, default))
    stacks = group_stacks(units, ancestry)
    if start is None or not joins:
        return stacks, None
    return stacks, stack_joined_at(units, stacks, ancestry, start, config.wip.stack_max_depth)


@dataclass(frozen=True)
class PoolsReading:
    """Each pool's work groups and the count it holds against its cap."""

    groups: dict[Pool, list[_Work]]
    counts: dict[Pool, int]
    #: The open pool's streams, stacked branches grouped.
    open_stacks: tuple[WorkStack, ...] = ()
    #: The stale members of the parked and merged pools, by the creation report's own
    #: tests (:func:`_stale_parked`, :func:`_stale_merged`): either refuses creation in
    #: ``block`` mode whatever the pool's count (GitHub #1010).
    stale: dict[Pool, tuple[str, ...]] = field(default_factory=dict)


def read_pools(repo: Path, config: BranchesConfig, *, labels: Labels | None = None) -> PoolsReading:
    """The work groups and counts of each pool as the creation guard reads them.

    The open count is :func:`branch_stacks.open_work_charge` over the open streams,
    the one function the sweep's :func:`branch_sweep.pool_count` reads too.

    Raises:
        RuntimeError: git could not list the refs.
    """
    started = _verdict_start()
    read = _read_refs(repo, config)
    if isinstance(read, str):
        raise RuntimeError(f"git for-each-ref failed: {read}")
    refs, default, holders = read
    groups: dict[Pool, list[_Work]] = {pool: [] for pool in Pool}
    kept = kept_branch_names(repo, config, default, time.time())
    parks = read_park_records(repo)
    rescued = rescued_names(refs, standing_rescues(repo, config))
    for work in _pool_groups(
        repo, config, refs, default, labels or {}, parks, kept, holders, started, rescued
    ):
        if work.pool is not None:
            groups[work.pool].append(work)
    stacks = _open_stacks(repo, config, refs, default, groups[Pool.OPEN])
    ledger = _ledger_of(repo, config, groups[Pool.OPEN])
    # The ledger charges a ledgered branch to the open pool, so no other pool counts it too.
    counts = {
        pool: sum(1 for work in works if not set(work.names) & ledger.names)
        for pool, works in groups.items()
    }
    # A standing keep leaves the merged COUNT only; the branch stays a member of the pool,
    # as it is in the sweep's inventory (see work_pools).
    moment = time.time()
    counted_merged = _without_standing_keeps(repo, config, groups[Pool.MERGED], moment)
    counts[Pool.MERGED] = sum(1 for work in counted_merged if not set(work.names) & ledger.names)
    counts[Pool.OPEN] = charge_streams(
        stacks, config.wip.stack_max_depth, ledger_extra=ledger.extra
    )
    stale = {
        Pool.PARKED: tuple(
            work.name for work in _stale_parked(groups[Pool.PARKED], config, moment)
        ),
        Pool.MERGED: tuple(work.name for work in _stale_merged(counted_merged)),
    }
    return PoolsReading(groups, counts, stacks, stale)


def work_pools(
    repo: Path, config: BranchesConfig, *, labels: Labels | None = None
) -> dict[Pool, list[_Work]]:
    """The work groups of each pool as the creation guard counts them.

    The sweep's pools are :func:`branch_inventory.pool_of` over the inventory; both
    reach their answer through :func:`pool_for_ref`, and a test asserts the two
    memberships are equal over varied repositories.

    Raises:
        RuntimeError: git could not list the refs.
    """
    return read_pools(repo, config, labels=labels).groups


def open_work_charge(repo: Path, config: BranchesConfig, *, labels: Labels | None = None) -> int:
    """The open-work count the creation guard and the preflight judge the cap by.

    Raises:
        RuntimeError: git could not list the refs.
    """
    return read_pools(repo, config, labels=labels).counts[Pool.OPEN]


def open_refuse_at(config: BranchesConfig) -> int:
    """The open-pool count at which creating work is refused: ``cap + creation_grace``.

    The one threshold the creation report, the pool banner and ``branch-preflight`` use.
    """
    return config.effective_wip_cap() + config.wip.creation_grace


@dataclass(frozen=True)
class OpenPoolStatus:
    """The open pool as the verdict reads it: its count against the cap and the refusal point."""

    count: int
    cap: int
    refuse_at: int
    #: True when the open pool refuses at all (``wip.mode: block``).
    refuses: bool

    @classmethod
    def of_report(cls, report: CreationReport, config: BranchesConfig) -> OpenPoolStatus | None:
        """The status of the count ``report`` judged; None when git could not be read."""
        if report.open_count is None:
            return None
        return cls(
            report.open_count,
            config.effective_wip_cap(),
            open_refuse_at(config),
            config.wip.mode == "block",
        )

    def as_json(self) -> dict[str, int]:
        """The preflight JSON form."""
        return {"count": self.count, "cap": self.cap, "refuse_at": self.refuse_at}

    def line(self) -> str:
        """The preflight line: the open pool against the cap, and where it refuses (block mode)."""
        line = f"Open pool: {self.count} of cap {self.cap}"
        if self.refuses:
            line += f" (the open pool refuses at {self.refuse_at})"
        return line


def _remote_only_clause(groups: Sequence[_Work], config: BranchesConfig) -> str | None:
    """The stale-tracking-ref note when a listed branch exists only as a remote-tracking ref.

    The count is read from refs offline, so a tracking ref whose branch is already gone
    from the remote still counts; only a fetch can tell, and `git fetch --prune` clears it.
    """
    if not any(work.on_remote and not work.on_local for work in groups):
        return None
    return (
        "Branches with no local ref are remote-tracking refs and count toward the pool; one "
        "whose branch is already gone from the remote is stale: "
        f"`git fetch --prune {config.remote}` removes it."
    )


def open_pool_over_cap(config: BranchesConfig, open_count: int) -> bool:
    """Whether the open pool is past its cap: the condition for a merged-pool refusal.

    The merged pool refuses creation only while this holds (Plan 00656 R3); the creation
    report and the stop-hook ladder both ask it, so they never disagree (GitHub #1003).
    """
    return config.wip.mode != "off" and open_count > config.effective_wip_cap()


def creation_report(
    repo: Path,
    config: BranchesConfig,
    new_name: str | None,
    *,
    labels: Labels | None = None,
    now: float | None = None,
    name_is_branch: bool = True,
    rescue: RescueSource | None = None,
    start: str | None = None,
) -> CreationReport:
    """Every reason creating one more branch in ``repo`` would be refused or warned about.

    The one builder behind the creation deny and ``branch-preflight``. Every pool
    is judged, not only the first rule that trips, so one report lists the whole
    way out.

    Args:
        repo: Any directory inside the repository.
        config: The ``branches:`` configuration.
        new_name: The name being created (or, for an Agent dispatch, the agent's
            name, used for the duplicate check only); None when unknown.
        labels: The SessionStart labels snapshot, ``{name: {group, action}}``.
        now: The clock, for ages; defaults to the current time.
        name_is_branch: When True a ``new_name`` already in ``refs/heads`` is a
            reset or a checkout, not a creation, and has nothing to report.
        rescue: The rescue proof for this creation (:mod:`branch_rescue`), or a function
            that makes it, called only when a pool refuses. A proof makes every
            refusing section non-refusing, whatever the pool, and is returned in
            ``CreationReport.rescued``; a refusal adds the failed check, the rescue
            command when a candidate exists, and (staged cap) the cap's own refusal.
        start: The commit the new branch is cut at, where that is certain. A branch that joins
            a stack there leaves the open count as it is, so the open cap only warns.

    Returns:
        The report; empty when creation is unremarkable.
    """
    started = _verdict_start()
    read = _read_refs(repo, config)
    if isinstance(read, str):
        line = f"Branch limit: could not judge this creation (git: {read})."
        return CreationReport((ReportSection(None, False, False, (line,)),))
    refs, default, holders = read
    if name_is_branch and new_name is not None:
        if any(ref.local and ref.name == new_name for ref in refs):
            return CreationReport()
        # Only the default branch is exempt (a local `main` in a detached CI checkout).
        # Every other name an agent creates counts toward the open pool and the cap,
        # protected, line, exempt and bot-owned names included: a name that matched
        # a never-work glob would otherwise be a free way past `branches.wip.cap`. A
        # release authorisation is the one exemption, applied by the creation guard.
        if new_name == default:
            return CreationReport()
    labels = labels or {}
    moment = time.time() if now is None else now
    keeps, keeps_unread = read_completion_keeps(repo, config)
    kept_work = standing_kept_work(repo, keeps, default, config, moment)
    parks = read_park_records(repo)
    all_groups = _pool_groups(
        repo,
        config,
        refs,
        default,
        labels,
        parks,
        frozenset(work.keep.branch for work in kept_work),
        holders,
        started,
        rescued_names(refs, standing_rescues(repo, config, now=moment)),
    )
    lapsed_lines = tuple(
        f"Rescued branch `{name}` is past its {config.rescue.max_age_hours}h rescue window "
        f"and now counts as open work: land or vote (merge it, or `{VOTE_REQUEST_LINE}`)."
        for name in sorted(lapsed_rescues(repo, config, now=moment))
    )
    # A local copy of work that already exists (a pushed-first branch) adds no open work:
    # the creation is judged on the pool without it, as the merged pool is (#797).
    all_open = [work for work in all_groups if work.pool == Pool.OPEN]
    creating = [new_name] if name_is_branch and new_name else []
    groups = [work for work in all_open if not (name_is_branch and new_name in work.names)]
    stacks, joined = _open_streams(repo, config, refs, default, groups, start)
    # The ledger is read against every open group and the new name: an entry for the
    # branch being created is never charged as an extra.
    ledger = _ledger_of(repo, config, all_open, creating)
    open_count = charge_streams(stacks, config.wip.stack_max_depth, ledger_extra=ledger.extra)
    # An unreadable ledger leaves the held count unknown: creation fails CLOSED on it.
    ledger_blind = config.wip.mode != "off" and ledger.unreadable
    over_cap = config.wip.mode != "off" and open_count >= config.effective_wip_cap()
    open_over_cap = open_pool_over_cap(config, open_count)
    duplicates = (
        _duplicates(new_name, all_groups, config.remote)
        if new_name and config.duplicates.mode == "warn"
        else []
    )
    blocking, noisy = _dormant_work(groups, config, labels)
    parked = [work for work in all_groups if work.pool == Pool.PARKED]
    stale_parked = _stale_parked(parked, config, moment)
    over_parked = config.parked.mode != "off" and (
        len(parked) >= config.effective_pool_cap(Pool.PARKED) or bool(stale_parked)
    )
    merged = _without_standing_keeps(
        repo,
        config,
        [
            work
            for work in all_groups
            # The branch being created is never counted against its own creation (#797):
            # a local copy of a merged-looking remote branch is not one more merged branch.
            if work.pool == Pool.MERGED and not (name_is_branch and new_name in work.names)
        ],
        moment,
    )
    stale_merged = _stale_merged(merged)
    over_merged = config.merged.mode != "off" and (
        len(merged) >= config.effective_pool_cap(Pool.MERGED) or bool(stale_merged)
    )
    kept_lines = _kept_lines(kept_work, config)
    if keeps_unread:
        kept_lines.append(f"  completion records could not be read: {keeps_unread}")
    expired_lines = expired_park_lines(
        sorted({work.name for work in groups} & expired_park_names(parks, config, now=moment))
    )
    if not (
        over_cap
        or ledger_blind
        or duplicates
        or blocking
        or noisy
        or over_parked
        or over_merged
        or kept_lines
        or expired_lines
        or lapsed_lines
    ):
        return CreationReport(open_count=open_count)
    worktrees = worktrees_by_branch(repo)
    sections: list[ReportSection] = []
    if lapsed_lines:
        sections.append(ReportSection(None, False, True, lapsed_lines))
    if kept_lines:
        header = (
            "Kept branches (vote 3 answered complete): each is completion work that must end "
            "merged, and counts as open work until it does:"
        )
        sections.append(ReportSection(None, False, True, (header, *kept_lines)))
    if expired_lines:
        sections.append(ReportSection(None, False, True, expired_lines))
    if duplicates:
        shown = duplicates[:DUPLICATE_LIST_LIMIT]
        stuck = _merges_onto_an_older_tip(repo, config, refs, default, shown)
        duplicate_lines = tuple(
            _duplicate_line(_detail(work, moment, worktrees), default, work.name in stuck)
            for work in shown
        )
        sections.append(ReportSection(None, False, True, duplicate_lines))
    if ledger_blind:
        sections.append(
            ReportSection(
                RuleID.BRANCH_WIP_CAP,
                config.wip.mode == "block",
                True,
                (unreadable_ledger_reason(ledger),),
            )
        )
    if over_cap:
        lines, fixes = _cap_lines(groups, stacks, open_count, config, moment, worktrees)
        # The limit's principle stays the last line.
        if joined is not None:
            lines.insert(
                -1,
                f"This branch joins the stack of `{joined.top}` and leaves the count at "
                f"{open_count}, so the cap does not refuse it.",
            )
        elif name_is_branch and config.wip.stack_max_depth > 1:
            lines.insert(
                -1,
                "One branch per command may still be made at the cap: a branch cut from the tip "
                "of one open branch, with no other branch cut there and at most "
                f"{config.wip.stack_max_depth} branches in the stack with it. It leaves the "
                "count as it is.",
            )
        sections.append(
            ReportSection(
                RuleID.BRANCH_WIP_CAP,
                # Creation is a backstop: below cap + grace the cap only warns.
                config.wip.mode == "block"
                and open_count >= open_refuse_at(config)
                and joined is None,
                True,
                tuple(lines),
                tuple(fixes),
                open_pool=True,
            )
        )
    if blocking:
        lines, fixes = _dormancy_deny_lines(blocking, moment, worktrees)
        # Plan 00656 R3: under the open cap nothing refuses a creation; dormancy is advice.
        sections.append(
            ReportSection(RuleID.BRANCH_DORMANT, open_over_cap, True, tuple(lines), tuple(fixes))
        )
    elif noisy:
        context = tuple(_dormancy_context_lines(noisy, moment, worktrees))
        sections.append(ReportSection(None, False, False, context))
    if over_parked:
        lines, fixes = _parked_pool_lines(parked, stale_parked, config, moment, worktrees)
        sections.append(
            ReportSection(
                RuleID.BRANCH_PARKED_POOL,
                # A cap is the number allowed: at it creation only warns (issue 387);
                # a pool over it, or a stale park, refuses.
                config.parked.mode == "block"
                and (len(parked) > config.effective_pool_cap(Pool.PARKED) or bool(stale_parked)),
                True,
                tuple(lines),
                tuple(fixes),
            )
        )
    if over_merged:
        lines, fixes = _merged_pool_lines(merged, stale_merged, config, moment, worktrees)
        sections.append(
            ReportSection(
                RuleID.BRANCH_MERGED_POOL,
                # Same as the parked pool: at the cap it warns, over it or stale it refuses,
                # but only while the open pool is over its cap (Plan 00656 R3).
                open_over_cap
                and config.merged.mode == "block"
                and (len(merged) > config.effective_pool_cap(Pool.MERGED) or bool(stale_merged)),
                True,
                tuple(lines),
                tuple(fixes),
            )
        )
    return _with_rescue(CreationReport(tuple(sections), open_count=open_count), rescue)


def _with_rescue(report: CreationReport, rescue: RescueSource | None) -> CreationReport:
    """Apply the rescue to a report: a proof admits it, a refusal explains itself.

    The rescue is only asked for when a section refuses, so the git reads behind it
    cost nothing on a creation no pool refuses.
    """
    if rescue is None or report.may_create:
        return report
    outcome = rescue() if callable(rescue) else rescue
    if isinstance(outcome, RescueProof):
        admitted = tuple(replace(section, refuses=False) for section in report.sections)
        note = (
            f"This creation passed as a rescue ({outcome.kind.value}): {outcome.summary}. "
            "It holds work that would otherwise be lost and is in no pool until its first "
            "new commit or the end of its rescue window."
        )
        return CreationReport(
            (*admitted, ReportSection(None, False, True, (note,))), outcome, report.open_count
        )
    sections = list(report.sections)
    if outcome.check is RescueCheck.CAP:
        sections.insert(0, ReportSection(RuleID.BRANCH_RESCUE_CAP, True, True, (outcome.detail,)))
    elif outcome.lines:
        sections.append(ReportSection(None, False, True, outcome.lines))
    return CreationReport(tuple(sections), open_count=report.open_count)


def creation_verdict(
    repo: Path,
    config: BranchesConfig,
    new_name: str | None,
    *,
    labels: Labels | None = None,
    now: float | None = None,
    name_is_branch: bool = True,
    rescue: RescueSource | None = None,
    start: str | None = None,
) -> CreationVerdict:
    """Judge creating one more branch in ``repo``: the decision on :func:`creation_report`.

    Args:
        repo: Any directory inside the repository.
        config: The ``branches:`` configuration.
        new_name: The name being created; None when unknown.
        labels: The SessionStart labels snapshot.
        now: The clock, for ages; defaults to the current time.
        name_is_branch: See :func:`creation_report`.
        rescue: See :func:`creation_report`.
        start: See :func:`creation_report`.

    Returns:
        The decision and its explanation lines.
    """
    return creation_report(
        repo,
        config,
        new_name,
        labels=labels,
        now=now,
        name_is_branch=name_is_branch,
        rescue=rescue,
        start=start,
    ).verdict()


def new_work_verdict(
    repo: Path, config: BranchesConfig, *, labels: Labels | None = None
) -> CreationVerdict:
    """Judge starting new work (a sub-agent dispatch, a new plan) that creates no branch name.

    Only the open pool refuses it: in ``wip.mode: block`` at ``open_refuse_at`` (the cap
    plus ``creation_grace``), the same count and threshold a branch creation and
    ``branch-preflight`` use. The parked and merged pools, the dormancy check and the
    ledger do not refuse new work; they judge a branch creation.

    Raises:
        RuntimeError: git could not list the refs (nothing is judged).
    """
    if config.wip.mode != "block":
        return CreationVerdict("allow", ())
    report = creation_report(repo, config, None, labels=labels, name_is_branch=False)
    if report.open_count is None:
        raise RuntimeError("the open pool could not be counted")
    sections = tuple(section for section in report.sections if section.open_pool)
    return CreationReport(sections, open_count=report.open_count).verdict()


def ledger_reserved_creation(repo: Path, config: BranchesConfig, name: str) -> str | None:
    """Ledger a branch an agent is allowed to create under a reserved name.

    A protected, line, exempt or bot-owned name is never counted by the inventory
    afterwards, so the creation ledgers it in the active-wip ledger (a fixed, neutral
    reason: the ledger is public) and it is held against ``branches.wip.cap`` like any
    other open branch. The default branch and a name already in ``refs/heads`` (a
    reset) are not creations of a reserved name and are left alone.

    Returns:
        None when nothing needed ledgering or the entry was written; else the reason
        the ledger write failed (the creation then fails closed).
    """
    default = git_sync.resolve_default_branch(config, repo)
    if name == default or is_work_branch(name, config, default):
        return None
    exists = run_git(repo, "show-ref", "--verify", "--quiet", f"refs/heads/{name}")
    if exists.returncode == 0:
        return None
    # A local copy of a line that already lives on the remote (``develop`` tracking
    # ``origin/develop``) is not new work. An unreadable remote proves nothing: ledger it.
    with live_read_run():
        live = read_live_remote(repo, config.remote, timeout=Timeout.GIT_HOOK_LS_REMOTE)
    if live is not None and name in live.heads:
        return None
    try:
        add_active_wip(repo, name, RESERVED_NAME_SEAT, RESERVED_NAME_REASON, remote=config.remote)
    except ActiveWipError as exc:
        return (
            f"`{name}` is a reserved name and must be recorded in the active-wip ledger "
            f"before it is created, but the ledger write failed: {exc}"
        )
    return None
