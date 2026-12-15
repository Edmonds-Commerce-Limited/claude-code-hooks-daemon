"""Read-only detection of stale git worktrees and stale daemons (Plan 00470 Task 4.2).

An always-on session accumulates both. A worktree outlives the work it was cut
for, and a daemon outlives the checkout it served. Neither costs anything
visible until someone has to find the live one among the dead ones.

Everything here is REPORT-FIRST: it asks git, ``/proc`` and the filesystem
questions and removes nothing. Each finding carries the exact command a human
or agent MAY choose to run, and nothing in this module runs it.

**Unknown means not stale**, for the same reason ``core.worktree_reaping``
refuses on unknown: a report that names a live worktree sends someone to
delete work. A worktree whose age cannot be read, a daemon whose root cannot be
attributed and a pid file that cannot be read are all left off the report.

**A worktree with no history of its own is not evidence that it is finished.**
A branch cut a moment ago is an ancestor of the base branch, exactly like one
merged long ago, and a branch cut from an old commit has an old last-commit
time. So "merged" needs the worktree to be at least
``worktree_reaping.MINIMUM_AGE_SECONDS`` old, "idle" needs it to be at least as
old as the idle window, and a live process whose cwd is inside it vetoes both.
"""

from __future__ import annotations

import logging
import os
import shlex
import subprocess  # nosec B404 — CompletedProcess typing only; run_git owns the spawn
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.worktree_reaping import (
    MINIMUM_AGE_SECONDS,
    ProcessCwdsFn,
    RunGit,
    WorktreeAgeFn,
    default_process_cwds,
    default_worktree_age,
)
from claude_code_hooks_daemon.core.worktree_side import (
    ClassifiedWorktree,
    WorktreeSide,
    classify_listing,
    holds_other_side_records,
    other_side_note,
    read_common_git_dir,
)
from claude_code_hooks_daemon.daemon.paths import (
    is_pid_alive,
    parse_pid_text,
    pid_path_for,
    read_pid_file_text,
)
from claude_code_hooks_daemon.daemon.process_verification import (
    RootProof,
    daemon_process_project_root,
    find_all_daemon_processes,
    is_this_users_process,
)
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import (
    WorktreeRecord,
    branch_ref,
    parse_worktree_porcelain,
    run_git,
)
from claude_code_hooks_daemon.utils.git_sync import default_branch
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to

logger = logging.getLogger(__name__)

DEFAULT_MAX_IDLE_DAYS: Final[int] = 7

_SECONDS_PER_DAY: Final[float] = 86400.0

#: One overall budget for every git call of a scan, so a slow repository cannot
#: stall the prompt the advisory rides on. Each git call alone is capped at
#: ``Timeout.GIT_CONTEXT``; this bounds the sum.
SCAN_BUDGET_SECONDS: Final[float] = 10.0

#: Used only when git cannot name the repository's default branch.
FALLBACK_BASE_BRANCH: Final[str] = "main"

#: ``stop`` does NOT clear a stale pid file: it finds no live daemon, prints
#: "Daemon not running" and leaves the file (``cmd_stop``). No CLI verb removes
#: one, and the next ``start`` overwrites it. So the remedy is removing exactly
#: the file this report proved names no running process.
_REMOVE_PID_FILE_COMMAND: Final[str] = "rm -- {path}"

#: Read-only inspection offered for a daemon this report cannot prove stale.
_INSPECT_COMMAND: Final[str] = "ps -p {pid} -o lstart,args"


@dataclass(frozen=True)
class StaleWorktree:
    """A registered worktree that looks finished, and how to clear it.

    Attributes:
        path: Where git says the worktree is.
        branch: The bare branch it has checked out, or None when detached.
        reasons: Why it is reported, each one a short clause.
        commands: The commands that clear it, in the order to run them. Offered,
            never run.
    """

    path: Path
    branch: str | None
    reasons: tuple[str, ...]
    commands: tuple[str, ...]


@dataclass(frozen=True)
class StaleDaemon:
    """A pid file or process belonging to a daemon with no live owner.

    Attributes:
        subject: What is stale: a pid file path, or ``daemon pid <n>``.
        reason: Why it is reported.
        commands: The commands that clear it. Offered, never run.
    """

    subject: str
    reason: str
    commands: tuple[str, ...]


@dataclass(frozen=True)
class DaemonProcess:
    """A running daemon server and the project root it serves.

    Attributes:
        pid: The daemon's pid.
        root: The project root the daemon was started for, or None when it
            cannot be attributed. Such a daemon is never reported.
        root_exists: Whether ``root`` exists in the DAEMON's own mount namespace
            (a container's ``/workspace`` does not exist on this side). None when
            that cannot be read, which is never reported.
    """

    pid: int
    root: str | None
    root_exists: bool | None


DaemonProcessesFn = Callable[[], tuple[DaemonProcess, ...]]
PidAliveFn = Callable[[int], bool]
PidPathFn = Callable[[Path], Path]


#: Return code of a git call this scan refused to make because its budget was spent.
_DEADLINE_RETURNCODE: Final[int] = 124


class ScanDeadline:
    """One overall time budget shared by every git call of a scan.

    A slow repository must not stall the prompt this scan runs inside. Each call
    gets only what is left of the budget; once it is spent, calls are refused
    with a non-zero result, which every reader here already treats as "git could
    not say" (so nothing is reported on a guess), and :attr:`exhausted` records
    that the scan is incomplete so the report can say so.
    """

    def __init__(
        self,
        budget_seconds: float,
        *,
        run_fn: Callable[..., subprocess.CompletedProcess[str]] = run_git,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._run_fn = run_fn
        self._clock = clock
        self._deadline = clock() + budget_seconds
        self.exhausted = False

    def expired(self) -> bool:
        """Whether the budget is spent. Records that the scan is incomplete when it is."""
        if self._clock() < self._deadline:
            return False
        self.exhausted = True
        return True

    def run(self, cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
        """Run git within the remaining budget, or refuse once it is spent."""
        remaining = self._deadline - self._clock()
        if remaining <= 0:
            self.exhausted = True
            return subprocess.CompletedProcess(
                args, _DEADLINE_RETURNCODE, "", "stale scan budget spent"
            )
        result = self._run_fn(cwd, *args, timeout=min(remaining, Timeout.GIT_CONTEXT))
        if result.returncode != 0 and self._clock() >= self._deadline:
            self.exhausted = True
        return result


def _classify_checked(
    repo_root: Path, run_fn: RunGit
) -> tuple[tuple[ClassifiedWorktree, ...], str | None]:
    """The listing and, when a worktree file could not be read, a sentence saying so.

    The listing is empty when git cannot say or a worktree file is unreadable (the
    fail-closed answer: nothing is judged on a guess). Only the unreadable-file case
    carries a sentence, so a report can tell its reader the worktrees were not read.
    """
    listing = run_fn(repo_root, "worktree", "list", "--porcelain")
    if listing.returncode != 0:
        return (), None
    common = read_common_git_dir(repo_root, run_fn)
    if common is None:
        return (), None
    try:
        return classify_listing(parse_worktree_porcelain(listing.stdout), common), None
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason="a worktree .git or gitdir file is unreadable, so the listing cannot "
            "be classified; the report says the worktrees could not be read",
        )
        return (), f"a worktree .git or gitdir file could not be read ({exc})"


def _list_classified(repo_root: Path, run_fn: RunGit) -> tuple[ClassifiedWorktree, ...]:
    """Every registered worktree with its side, the main checkout first.

    Empty when git cannot say. This is the ONE listing and classification a scan
    makes; every later step reads it rather than asking again.
    """
    return _classify_checked(repo_root, run_fn)[0]


def registered_checkouts(
    repo_root: Path,
    *,
    run_fn: RunGit = run_git,
    classified: tuple[ClassifiedWorktree, ...] | None = None,
) -> tuple[Path, ...]:
    """The main checkout and every linked worktree git knows, main first.

    A ``foreign-side`` record is read at the path it has on THIS side. Returns an
    empty tuple when the listing cannot be read: with no listing there is nothing
    to examine, which is the safe answer rather than a guess.

    Args:
        repo_root: Any checkout of the repository.
        run_fn: Runs git.
        classified: A listing a caller already classified, to avoid asking twice.
    """
    items = _list_classified(repo_root, run_fn) if classified is None else classified
    return tuple((item.local_path or item.record.path).resolve() for item in items)


def find_other_side_worktrees(
    classified: tuple[ClassifiedWorktree, ...],
) -> tuple[ClassifiedWorktree, ...]:
    """Linked records this side cannot judge: ``foreign-side`` and ``unverifiable``."""
    return tuple(item for item in classified[1:] if other_side_note(item.side) is not None)


def _is_merged(repo_root: Path, branch: str, base_branch: str, run_fn: RunGit) -> bool:
    """Whether ``branch`` is an ancestor of the base. False also covers "git could not say"."""
    result = run_fn(
        repo_root, "merge-base", "--is-ancestor", branch_ref(branch), branch_ref(base_branch)
    )
    return result.returncode == 0


def _last_commit_time(repo_root: Path, branch: str, run_fn: RunGit) -> float | None:
    """Committer time of the branch tip, or None when git could not supply one."""
    result = run_fn(repo_root, "log", "-1", "--format=%ct", branch_ref(branch))
    if result.returncode != 0:
        return None
    text = result.stdout.strip()
    # %ct is whole epoch seconds; anything else is git not supplying one.
    if not text.isascii() or not text.isdigit():
        logger.debug("No commit time for %s: git printed %r", branch, text)
        return None
    return float(text)


def _worktree_reasons(
    record: WorktreeRecord,
    *,
    repo_root: Path,
    base_branch: str,
    max_idle_days: int,
    now: float,
    run_fn: RunGit,
    process_cwds: Mapping[int, Path],
    age_fn: WorktreeAgeFn,
    prune_safe: bool,
) -> tuple[tuple[str, ...], bool]:
    """Why one worktree is stale, and whether its branch is merged.

    Returns no reasons for a worktree this module cannot vouch for as finished.
    """
    if not record.path.is_dir() or record.prunable:
        reasons = [
            (
                "its directory is missing (git worktree prune clears the registration)"
                if prune_safe
                else "its directory is missing (a bare git worktree prune would also drop "
                "records the other side owns, so none is offered)"
            )
        ]
        merged = record.branch is not None and _is_merged(
            repo_root, record.branch, base_branch, run_fn
        )
        if merged:
            reasons.append(f"branch fully merged into {base_branch}")
        return tuple(reasons), merged

    resolved = record.path.resolve()
    if any(path_is_relative_to(cwd, resolved) for cwd in process_cwds.values()):
        return (), False

    age = age_fn(record.path)
    if age is None or record.branch is None:
        return (), False

    reasons = []
    merged = False
    if age >= MINIMUM_AGE_SECONDS and _is_merged(repo_root, record.branch, base_branch, run_fn):
        merged = True
        reasons.append(f"branch fully merged into {base_branch}")

    last_commit = _last_commit_time(repo_root, record.branch, run_fn)
    if last_commit is not None and age >= max_idle_days * _SECONDS_PER_DAY:
        idle_days = int((now - last_commit) // _SECONDS_PER_DAY)
        if idle_days >= max_idle_days:
            reasons.append(f"no commit for {idle_days} days")
    return tuple(reasons), merged


def _cleanup_commands(record: WorktreeRecord, *, merged: bool, prune_safe: bool) -> tuple[str, ...]:
    """The commands a human may run to clear a stale worktree, in order.

    ``git worktree prune`` has no per-path form, so it is offered only when no
    record on the other side (or of unknown side) would be dropped with it.
    """
    commands: list[str] = []
    if not record.path.is_dir() or record.prunable:
        if prune_safe:
            commands.append("git worktree prune")
        else:
            # The bare prune would also drop records the other side owns; removing
            # this one record by path drops only it.
            commands.append(f"git worktree remove {shlex.quote(str(record.path))}")
    else:
        commands = [f"git worktree remove {shlex.quote(str(record.path.resolve()))}"]
    # `delete-branch` refuses a branch it cannot prove merged, so it is only offered
    # for one that is.
    if merged and record.branch is not None:
        commands.append(daemon_cli_command_for_docs("delete-branch", shlex.quote(record.branch)))
    return tuple(commands)


def find_stale_worktrees(
    repo_root: Path,
    base_branch: str,
    *,
    max_idle_days: int = DEFAULT_MAX_IDLE_DAYS,
    now: float | None = None,
    run_fn: RunGit = run_git,
    process_cwds_fn: ProcessCwdsFn = default_process_cwds,
    age_fn: WorktreeAgeFn = default_worktree_age,
    classified: tuple[ClassifiedWorktree, ...] | None = None,
) -> tuple[StaleWorktree, ...]:
    """Registered linked worktrees that look finished. Read-only.

    A worktree is reported when its branch is fully merged into ``base_branch``,
    when its directory is proven gone from this side (``truly-gone``), or when
    its branch has had no commit for ``max_idle_days``. The main checkout,
    locked worktrees (a deliberate hold), detached worktrees and any worktree
    with a live process inside it are never reported on merge or idleness grounds.

    A ``foreign-side`` or ``unverifiable`` record is never stale: its directory
    only looks missing from here (see :func:`find_other_side_worktrees`).
    While any exists, no bare ``git worktree prune`` is offered.

    Returns an empty tuple when git cannot list worktrees.

    Args:
        classified: A listing a caller already classified, to avoid asking twice.
    """
    items = _list_classified(repo_root, run_fn) if classified is None else classified
    records = tuple(item.record for item in items[1:] if other_side_note(item.side) is None)
    if not records:
        return ()
    prune_safe = not holds_other_side_records(items)

    # One /proc scan serves every worktree in this run.
    process_cwds = dict(process_cwds_fn())
    current = time.time() if now is None else now
    found: list[StaleWorktree] = []
    for record in records:
        if record.locked or record.branch == base_branch:
            continue
        reasons, merged = _worktree_reasons(
            record,
            repo_root=repo_root,
            base_branch=base_branch,
            max_idle_days=max_idle_days,
            now=current,
            run_fn=run_fn,
            process_cwds=process_cwds,
            age_fn=age_fn,
            prune_safe=prune_safe,
        )
        if reasons:
            found.append(
                StaleWorktree(
                    path=record.path.resolve(),
                    branch=record.branch,
                    reasons=reasons,
                    commands=_cleanup_commands(record, merged=merged, prune_safe=prune_safe),
                )
            )
    return tuple(found)


def _root_exists_in_namespace(pid: int, root: str, proc_dir: Path) -> bool | None:
    """Whether ``root`` exists as a directory in ``pid``'s own mount namespace.

    Reads through ``<proc>/<pid>/root``, so a container's ``/workspace`` is judged
    where it lives. None when that view cannot be read: absence is only proven
    when the namespace root itself is reachable. A permission error past that
    point is a genuine failure and propagates to the daemon's per-handler
    fail-open rather than being read as an answer.
    """
    namespace_root = proc_dir / str(pid) / "root"
    if not os.access(namespace_root, os.R_OK | os.X_OK):
        logger.debug("Cannot read pid %s's mount namespace at %s", pid, namespace_root)
        return None
    return (namespace_root / root.lstrip("/")).is_dir()


def default_daemon_processes(
    *,
    find_fn: Callable[[], list[int]] = find_all_daemon_processes,
    root_fn: Callable[[int], RootProof] = daemon_process_project_root,
    owner_fn: Callable[[int], bool] = is_this_users_process,
    proc_dir: Path = Path("/proc"),
) -> tuple[DaemonProcess, ...]:
    """Every daemon server of THIS user on this host, with the root it serves.

    The calling process is excluded by ``find_all_daemon_processes``, so the
    daemon that hosts the advisory never reports itself. Another user's daemon
    is skipped: it is not this user's to judge.
    """
    processes: list[DaemonProcess] = []
    for pid in find_fn():
        if not owner_fn(pid):
            continue
        root = root_fn(pid).root
        exists = None if root is None else _root_exists_in_namespace(pid, root, proc_dir)
        processes.append(DaemonProcess(pid=pid, root=root, root_exists=exists))
    return tuple(processes)


def _stale_pid_file(pid_file: Path, pid_alive_fn: PidAliveFn) -> list[StaleDaemon]:
    """``pid_file``, when it names no running process.

    ``pid_file`` is this host's own (``daemon-<host>.pid``): another host's is
    never read, because its pid lives in a pid namespace this host cannot probe.
    """
    content = read_pid_file_text(pid_file)
    if content.text is None:
        # Absent or unreadable: neither is proof the file names no process.
        return []
    pid = parse_pid_text(content.text)
    if pid is None:
        reason = "its pid file is corrupt"
    elif not pid_alive_fn(pid):
        reason = f"pid {pid} is not running"
    else:
        return []
    return [
        StaleDaemon(
            subject=str(pid_file),
            reason=reason,
            commands=(_REMOVE_PID_FILE_COMMAND.format(path=shlex.quote(str(pid_file))),),
        )
    ]


def find_stale_daemons(
    checkout_roots: Iterable[Path],
    *,
    processes_fn: DaemonProcessesFn = default_daemon_processes,
    pid_alive_fn: PidAliveFn = is_pid_alive,
    pid_path_fn: PidPathFn = pid_path_for,
) -> tuple[StaleDaemon, ...]:
    """Daemon pid files with no live process, and daemons whose root is gone. Read-only.

    Args:
        checkout_roots: The checkouts whose pid files are read.
        processes_fn: Lists running daemon servers. Injectable so a test uses a
            fake process table.
        pid_alive_fn: Liveness probe for a pid.
        pid_path_fn: Maps a checkout root to the pid file its daemon writes,
            including the relocation a long project path forces. A file that does
            not exist reads as "no proof", so nothing is reported for it.
    """
    found: list[StaleDaemon] = []
    for root in checkout_roots:
        found.extend(_stale_pid_file(pid_path_fn(root), pid_alive_fn))

    for process in processes_fn():
        if process.root is None or process.root_exists is not False:
            continue
        found.append(
            StaleDaemon(
                subject=f"daemon pid {process.pid}",
                reason=(
                    f"its project root {process.root} no longer exists; needs a human "
                    "look before anything signals it"
                ),
                commands=(_INSPECT_COMMAND.format(pid=process.pid),),
            )
        )
    return tuple(found)


def render_stale_report(
    worktrees: Iterable[StaleWorktree],
    daemons: Iterable[StaleDaemon],
    *,
    incomplete: bool = False,
    other_side: Iterable[ClassifiedWorktree] = (),
    unreadable: str | None = None,
) -> str | None:
    """The report text, or None when nothing is stale (quiet by default).

    A ``foreign-side`` record is listed only when something else is reported: it
    is not stale, so on its own it does not break the quiet default. An
    ``unverifiable`` record is always listed, with the per-path route out: no
    other surface will ever prompt for it, and a directory that only looks
    missing is exactly what an operator must be told about. ``unreadable`` (the
    worktrees could not be read at all) is never quiet either.

    An ``incomplete`` scan is never quiet: a short list from a scan that ran out
    of time is not the same statement as a short list from one that finished.
    """
    stale_worktrees = tuple(worktrees)
    stale_daemons = tuple(daemons)
    other_side_items = tuple(other_side)
    unverifiable = any(item.side is WorktreeSide.UNVERIFIABLE for item in other_side_items)
    if (
        not stale_worktrees
        and not stale_daemons
        and not incomplete
        and not unverifiable
        and unreadable is None
    ):
        return None

    lines = [
        "STALE CHECKOUTS (report only; this advisory does not run any of these - "
        "inspect, then choose):"
    ]
    if incomplete:
        lines.append(
            "SCAN INCOMPLETE: the time budget ran out before every git check finished, "
            "so checkouts may be missing from this list."
        )
    if unreadable is not None:
        lines.append(f"WORKTREES NOT READ: {unreadable}; none was judged.")
    if stale_worktrees:
        lines.append("Stale worktrees:")
        for worktree in stale_worktrees:
            branch = f" [{worktree.branch}]" if worktree.branch else ""
            lines.append(f"  - {worktree.path}{branch}: {'; '.join(worktree.reasons)}")
            lines.extend(f"      {command}" for command in worktree.commands)
    if other_side_items:
        lines.append("Not judged from this side (never pruned or removed from here):")
        for item in other_side_items:
            note = other_side_note(item.side, item.record.path)
            where = f" (on this side: {item.local_path})" if item.local_path else ""
            lines.append(f"  - {item.record.path}{where}: {note}")
    if stale_daemons:
        lines.append("Stale daemons:")
        for daemon in stale_daemons:
            lines.append(f"  - {daemon.subject}: {daemon.reason}")
            lines.extend(f"      {command}" for command in daemon.commands)
    return "\n".join(lines)


def collect_stale_report(
    repo_root: Path,
    base_branch: str | None,
    max_idle_days: int = DEFAULT_MAX_IDLE_DAYS,
    *,
    processes_fn: DaemonProcessesFn = default_daemon_processes,
    budget_seconds: float = SCAN_BUDGET_SECONDS,
    deadline: ScanDeadline | None = None,
) -> str | None:
    """Detect stale worktrees and daemons for ``repo_root`` and render the report.

    Every git call shares one budget, including the lookup of the default branch
    when ``base_branch`` is None; when it runs out the report says the scan was
    incomplete. The budget is ``deadline`` when a caller running several scans
    shares one, else a fresh ``budget_seconds``.
    """
    deadline = deadline or ScanDeadline(budget_seconds)
    base = base_branch or default_branch(repo_root, run_fn=deadline.run) or FALLBACK_BASE_BRANCH
    classified, unreadable = _classify_checked(repo_root, deadline.run)
    worktrees = find_stale_worktrees(
        repo_root,
        base,
        max_idle_days=max_idle_days,
        run_fn=deadline.run,
        classified=classified,
    )
    checkouts = registered_checkouts(repo_root, run_fn=deadline.run, classified=classified)
    daemons = find_stale_daemons(checkouts, processes_fn=processes_fn)
    return render_stale_report(
        worktrees,
        daemons,
        incomplete=deadline.exhausted,
        other_side=find_other_side_worktrees(classified),
        unreadable=unreadable,
    )
