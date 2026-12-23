"""``hooks-daemon scratch retire``: a session removes its own finished scratch entries now.

The caller names entries directly inside ITS OWN session directory. Each is judged fresh,
by walking it now, with the verdict machinery the sweep uses (``scratch_sweep``,
``scratch_verdict``, ``scratch_repos``, ``scratch_references``, ``scratch_liveness``), and is
deleted, through the sweep's own deletion path (so the same disposal event line is
written), when the verdict is DISPOSABLE. The TTL, the minimum age and the "skip the
running session's directory" rule are ignored; nothing else is.

An UNCERTAIN entry whose content is all plain (regular files, links and directories; no
repository of any shape; one filesystem) is also removed, by this verb alone (GitHub #1050): the
sweep still holds it. The removal deletes only the inventory judged, each node re-checked just
before it goes (:mod:`~claude_code_hooks_daemon.core.scratch_own_plain`), and content changed
under five minutes ago is refused without ``allow_young``. Removal is final: no archive.

No cached inventory is read. Only the named entries are judged (GitHub #1051); every other
entry of the scratch root is walked for the git pointers that could lead into them and
nothing more (no liveness, no git state), because what protects an entry (another entry's
repository pointing into it, a tracked file naming it) can sit outside the session
directory. The root-wide inputs are read as the sweep reads them. A classification that is
incomplete refuses every entry. Content that cannot be read is a refusal, never a skip.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import stat
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.core.scratch_apply import (
    SCRATCH_SWEEP_DEFAULT_MAX_INODES,
    SCRATCH_SWEEP_DEFAULT_SECONDS,
    ScratchSources,
    delete_refusal,
    project_config,
    scratch_relative_root,
)
from claude_code_hooks_daemon.core.scratch_liveness import (
    BackgroundRecords,
    ProcessCwdReading,
    without_retire_statements,
)
from claude_code_hooks_daemon.core.scratch_own_plain import (
    NO_AUTOMATIC_ROUTE,
    OWN_PLAIN_MIN_AGE_SECONDS,
    disposal_event,
    newest_change_seconds,
    remove_inventory,
)
from claude_code_hooks_daemon.core.scratch_pointer_records import (
    RECORDS_FILE_NAME,
    PointerRecords,
)
from claude_code_hooks_daemon.core.scratch_session import is_session_dir_name
from claude_code_hooks_daemon.core.scratch_sweep import (
    EntryRow,
    SweepReport,
    blocking_reasons,
    container_file,
    pending_verdict,
)
from claude_code_hooks_daemon.core.scratch_verdict import Verdict
from claude_code_hooks_daemon.core.scratch_walk import Node
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

_LOG = logging.getLogger(__name__)

#: The ``reason`` the disposal event line carries for a retired entry.
RETIRE_EVENT_REASON = "retire"

#: How each verdict that is not DISPOSABLE reads in a refusal.
_REFUSAL_LABELS: dict[Verdict, str] = {
    Verdict.LIVE: "in use",
    Verdict.STUCK: "unreadable or not judged",
    Verdict.KEPT: "kept",
    Verdict.PROTECTED: "protected",
    Verdict.REFERENCED: "named by a tracked file",
    Verdict.UNCERTAIN: "uncertain",
}


@dataclass(frozen=True)
class RetireLine:
    """What happened to one named entry; ``retired`` is also True for a dry run's "would retire"."""

    entry: str
    retired: bool
    text: str


@dataclass(frozen=True)
class RetireResult:
    """One line per named entry, in the order named."""

    lines: tuple[RetireLine, ...]

    @property
    def refused(self) -> bool:
        """True when any named entry was not (or would not be) retired."""
        return any(not line.retired for line in self.lines)


@dataclass(frozen=True)
class _Judged:
    """The fresh verdict rows of the session directory's entries, or why there are none."""

    rows: dict[str, EntryRow]
    holders: dict[str, tuple[str, ...]]
    refusal: str = ""


def _refusal_line(entry: str, reason: str) -> RetireLine:
    return RetireLine(entry, False, f"refused: {reason}")


def _entry_name(argument: str, session_dir: Path, cwd: Path) -> tuple[str, str]:
    """``(name, "")`` when ``argument`` names an entry directly inside ``session_dir``, else ``("", why)``.

    A bare name is relative to the session directory. A path (relative to ``cwd``) is checked by where its parent
    really is, so another session's directory, the scratch root and a link that leads out are
    all "not directly inside". ``..`` is refused outright.
    """
    if not argument or "\0" in argument:
        return "", "not a usable entry name"
    if ".." in Path(argument).parts:
        return "", "a '..' path is never followed"
    name = argument
    if "/" in argument:
        # ``..`` is already refused, so joining is the whole normalisation; no link is followed.
        path = cwd / argument
        if path.parent.resolve() != session_dir:
            return "", "not directly inside this session's own scratch directory"
        name = path.name
    if name in {"", "."}:
        return "", "not directly inside this session's own scratch directory"
    if container_file(name):
        return "", "the session directory's own bookkeeping file, not an entry"
    return name, ""


def _lstat_problem(session_dir: Path, name: str) -> str:
    """Why ``name`` cannot be retired from what ``lstat`` shows; "" when nothing says so."""
    try:
        info = os.lstat(session_dir / name)
    except FileNotFoundError as exc:
        log_and_continue(_LOG, exc, reason=f"{name}: no such entry", level=logging.DEBUG)
        return "no such entry"
    except OSError as exc:
        log_and_continue(_LOG, exc, reason=f"{name}: unreadable, refused", level=logging.DEBUG)
        return f"unreadable: {type(exc).__name__}"
    if stat.S_ISLNK(info.st_mode):
        return "a link: never followed or removed"
    return ""


def _session_problem(repo: Path, session_dir: Path) -> str:
    """Why ``session_dir`` is not a real session directory of ``repo``'s scratch root."""
    scratch_root = (repo / "untracked" / "scratch").resolve()
    if session_dir.is_symlink() or not session_dir.is_dir():
        return f"{session_dir} is not a session directory"
    if session_dir.parent.resolve() != scratch_root or not is_session_dir_name(session_dir.name):
        return f"{session_dir} is not a session directory of {scratch_root}"
    return ""


def held_description(row: EntryRow) -> str:
    """``"<label> [<VERDICT>]: <reason>"``: why a judged row is not proven to hold no value."""
    verdict = pending_verdict(row)
    label = _REFUSAL_LABELS.get(verdict, "not proven to hold no value")
    # A row held by its TTL alone says "within its TTL", which retire ignores: the ladder's own
    # reasons are the cause.
    reasons = (row.ttl_hold_reasons or row.reasons) if row.ttl_hold is not None else row.reasons
    why = "; ".join(reasons) or "no reason recorded"
    return f"{label} [{verdict.value}]: {why}"


def _refusal_text(row: EntryRow) -> str:
    text = f"refused, {held_description(row)}"
    if row.plain_why and pending_verdict(row) is Verdict.UNCERTAIN:
        text += f"; not plain content: {row.plain_why}; {NO_AUTOMATIC_ROUTE}"
    return text


def _sub_report(report: SweepReport, session: str) -> SweepReport | None:
    return next((sub for sub in report.sessions if Path(sub.root).name == session), None)


def judge_scratch_root(sources: ScratchSources) -> tuple[SweepReport | None, str]:
    """One fresh classification of ``sources.repo``'s scratch root: ``(report, "")`` or ``(None, why)``."""
    from claude_code_hooks_daemon.core.untracked_roots import resolve_sweep_root

    repo, config = sources.repo, sources.config
    sweep_root = resolve_sweep_root(
        repo / "untracked" / "scratch",
        project_root=repo,
        config=config.scratch,
        reference_roots=tuple(config.reference_repos.roots),
    )
    refusal = delete_refusal(sweep_root)
    if refusal:
        return None, refusal
    report = sources.classify(sweep_root)
    if sources.pointer_records is not None:
        sources.pointer_records.save(sources.wall_clock())
    blocking = blocking_reasons(report)
    if blocking:
        return None, "the classification is incomplete: " + "; ".join(blocking)
    return report, ""


def _judge(sources: ScratchSources, session_dir: Path) -> _Judged:
    """One fresh classification of the scratch root; the session directory's rows from it."""
    report, refusal = judge_scratch_root(sources)
    if report is None:
        return _Judged({}, {}, refusal)
    sub = _sub_report(report, session_dir.name)
    if sub is None:
        return _Judged(
            {}, {}, f"session directory {session_dir.name} was not judged as a container of entries"
        )
    return _Judged(
        {row.name: row for row in sub.rows},
        {row.name: row.releasable_worktrees for row in sub.rows if row.releasable_worktrees},
    )


def _last_moment_in_use(
    sources: ScratchSources, directory: Path
) -> tuple[Path, Callable[[str], bool]]:
    """``directory`` resolved, and the "is this entry in use right now" read, taken fresh each call."""
    from claude_code_hooks_daemon.core.scratch_archive_facts import entry_in_use

    resolved, relative = scratch_relative_root(sources, _Root(directory))

    def in_use(name: str) -> bool:
        sources.discard_shared_reading()
        reading, background = _without_own_tree(sources, sources.cwds(), sources.background())
        return entry_in_use(
            name,
            root=resolved,
            relative_root=relative,
            reading=reading,
            background=background,
        )

    return resolved, in_use


def delete_entries(
    sources: ScratchSources,
    directory: Path,
    names: Sequence[str],
    holders: Mapping[str, tuple[str, ...]],
    *,
    reason: str,
) -> dict[str, str]:
    """Delete ``names`` of ``directory`` through the sweep's deletion path (one event line each).

    Returns ``{name: ""}`` for each deleted and ``{name: why}`` for each kept or refused. The
    caller judged the names DISPOSABLE; the keep marker, a link and "in use" are re-read here.
    """
    from claude_code_hooks_daemon.core.scratch_deletion import (
        EVENTS_FILE_NAME,
        run_scratch_deletion,
    )
    from claude_code_hooks_daemon.core.scratch_worktree_release import WorktreeRelease

    resolved, in_use = _last_moment_in_use(sources, directory)
    summary = run_scratch_deletion(
        resolved,
        list(names),
        in_use=in_use,
        now=sources.wall_clock(),
        events_path=(sources.store_checkout or sources.repo) / "untracked" / EVENTS_FILE_NAME,
        emit=_drop,
        reason=reason,
        worktrees=holders,
        release=WorktreeRelease(sources.repo),
    )
    outcome = dict.fromkeys(summary.names, "")
    outcome.update(dict(summary.skipped))
    for error in summary.errors:
        # An error reads "<name>: <why>" and a name may hold ": " itself, so match the names
        # that were passed (the longest wins) instead of splitting the text.
        name = max((each for each in names if error.startswith(f"{each}: ")), key=len)
        outcome[name] = f"not deleted: {error[len(name) + 2 :]}"
    for name in names:
        outcome.setdefault(name, "gone before it could be deleted")
    return outcome


def _without_own_tree(
    sources: ScratchSources, reading: ProcessCwdReading, background: BackgroundRecords
) -> tuple[ProcessCwdReading, BackgroundRecords]:
    """The last-moment in-use inputs without the retire's own naming of the entry (#1017).

    The same exclusion the classification applies: the ancestors' command lines and
    environments, and each background command's own ``scratch retire`` statements. An
    ancestor's working directory and open files are kept, so they still hold.
    """
    if not sources.retiring:
        return reading, background
    own = sources.waiting_pids()
    texts = {pid: text for pid, text in reading.texts.items() if pid not in own}
    return dataclasses.replace(reading, texts=texts), dataclasses.replace(
        background,
        commands=tuple(without_retire_statements(c) for c in background.commands),
        finished=tuple(without_retire_statements(c) for c in background.finished),
    )


def _delete(
    sources: ScratchSources, session_dir: Path, names: list[str], judged: _Judged
) -> dict[str, RetireLine]:
    """Delete ``names`` through the sweep's deletion path; one line for each."""
    outcome = delete_entries(
        sources, session_dir, names, judged.holders, reason=RETIRE_EVENT_REASON
    )
    return {
        name: (
            RetireLine(name, True, f"retired {name} (deleted, permanent)")
            if not why
            else _refusal_line(name, why)
        )
        for name, why in outcome.items()
    }


@dataclass(frozen=True)
class _Root:
    """The ``path`` of a directory, as :func:`scratch_relative_root` reads a sweep root."""

    path: Path


def _drop(_line: str) -> None:
    """The deletion's own lines are dropped: each entry gets one line of the verb's own."""


def retire_entries(
    repo: Path,
    session_dir: Path,
    entries: Sequence[str],
    *,
    dry_run: bool = False,
    allow_young: bool = False,
    store_checkout: Path | None = None,
    budget_seconds: float = SCRATCH_SWEEP_DEFAULT_SECONDS,
    max_inodes: int = SCRATCH_SWEEP_DEFAULT_MAX_INODES,
    scandir: Callable[[str], Any] = os.scandir,
    wall_clock: Callable[[], float] = time.time,
    budget_clock: Callable[[], float] = time.monotonic,
    process_cwds: Callable[[], Mapping[int, Path]] | None = None,
    git_runner: Callable[..., Any] | None = None,
    cwd: Path | None = None,
    proc_root: Path | None = None,
    own_pid: int | None = None,
) -> RetireResult:
    """Retire the named entries of ``session_dir``, the caller's own; one line per entry.

    Args:
        repo: The project root whose ``untracked/scratch`` holds ``session_dir``.
        session_dir: The caller's own session directory; the caller resolved it.
        entries: Entry names (or paths) directly inside ``session_dir``.
        dry_run: Judge and report; delete nothing and write no event.
        allow_young: Also remove plain content changed under
            :data:`~claude_code_hooks_daemon.core.scratch_own_plain.OWN_PLAIN_MIN_AGE_SECONDS` ago.
        store_checkout: The main checkout, where the disposal events go; ``repo`` when None.
        budget_seconds: The classification walk's time budget.
        max_inodes: The classification walk's inode budget.
        scandir: The directory lister (tests).
        wall_clock: Wall clock, seconds (tests).
        budget_clock: Monotonic clock for the walk budget (tests).
        process_cwds: Replaces the process-table read (tests).
        git_runner: Replaces the git runner (tests).
        cwd: What a relative path argument is relative to; the process's directory when None.
        proc_root: Replaces ``/proc`` (tests).
        own_pid: Replaces this process's pid, whose parent chain does not hold (tests).

    Returns:
        The line for each entry: retired (or "would retire"), or refused with its reason.
    """
    names = list(dict.fromkeys(entries))
    problem = _session_problem(repo, session_dir)
    if problem:
        return RetireResult(tuple(_refusal_line(each, problem) for each in names))
    session = session_dir.resolve()
    base = Path.cwd() if cwd is None else cwd
    outcome: dict[str, RetireLine] = {}
    candidates: dict[str, str] = {}
    for argument in names:
        name, why = _entry_name(argument, session, base)
        why = why or _lstat_problem(session, name)
        if why:
            outcome[argument] = _refusal_line(argument, why)
        else:
            candidates[argument] = name
    if candidates:
        try:
            config = project_config(repo)
        except (OSError, ValueError) as exc:
            log_and_continue(
                _LOG, exc, reason="config unreadable, every candidate refused", level=logging.DEBUG
            )
            reason = f"the project's config could not be read: {exc}"
            outcome.update({arg: _refusal_line(arg, reason) for arg in candidates})
            return RetireResult(tuple(outcome[each] for each in names))
        sources = ScratchSources(
            repo=repo,
            config=config,
            budget_seconds=budget_seconds,
            max_inodes=max_inodes,
            scandir=scandir,
            wall_clock=wall_clock,
            budget_clock=budget_clock,
            process_cwds=process_cwds,
            git_runner=git_runner,
            store_checkout=store_checkout or repo,
            classify_young_repos=True,
            retiring=True,
            priority_session=session.name,
            scoped_entries=frozenset(candidates.values()),
            pointer_records=PointerRecords(get_untracked_dir(repo) / RECORDS_FILE_NAME),
            proc_root=proc_root,
            own_pid=own_pid,
        )
        outcome.update(_decide(sources, session, candidates, dry_run, allow_young))
    return RetireResult(tuple(outcome[each] for each in names))


def _decide(
    sources: ScratchSources,
    session: Path,
    candidates: dict[str, str],
    dry_run: bool,
    allow_young: bool,
) -> dict[str, RetireLine]:
    """Judge each candidate now; delete the DISPOSABLE ones, and the caller's own plain ones.

    UNCERTAIN content that is all plain (:func:`plain_refusal`) is removed by this verb alone,
    never by the sweep; ``dry_run`` deletes nothing.
    """
    judged = _judge(sources, session)
    result: dict[str, RetireLine] = {}
    deletable: dict[str, str] = {}
    plain: dict[str, str] = {}
    for argument, name in candidates.items():
        row = judged.rows.get(name)
        if judged.refusal:
            result[argument] = _refusal_line(argument, judged.refusal)
        elif row is None:
            result[argument] = _refusal_line(argument, "not judged: the walk did not list it")
        elif not row.walk_complete:
            result[argument] = RetireLine(argument, False, _refusal_text(row))
        elif pending_verdict(row) is Verdict.DISPOSABLE:
            if dry_run:
                result[argument] = RetireLine(argument, True, f"would retire {name}")
            else:
                deletable[name] = argument
        elif pending_verdict(row) is Verdict.UNCERTAIN and row.plain_nodes:
            young = _young_refusal(row, sources.wall_clock(), allow_young)
            if young:
                result[argument] = _refusal_line(argument, young)
            elif dry_run:
                count = len(row.plain_nodes)
                result[argument] = RetireLine(
                    argument, True, f"would retire {name} (own plain content, {count} path(s))"
                )
            else:
                plain[name] = argument
        else:
            result[argument] = RetireLine(argument, False, _refusal_text(row))
    if deletable:
        for name, line in _delete(sources, session, list(deletable), judged).items():
            result[deletable[name]] = RetireLine(deletable[name], line.retired, line.text)
    for name, argument in plain.items():
        line = _delete_plain(sources, session, name, judged.rows[name].plain_nodes)
        result[argument] = RetireLine(argument, line.retired, line.text)
    return result


def _young_refusal(row: EntryRow, now: float, allow_young: bool) -> str:
    """Why plain content is too young to remove without ``--now``; "" when it may go."""
    newest = newest_change_seconds(row.plain_nodes)
    if allow_young or now - newest >= OWN_PLAIN_MIN_AGE_SECONDS:
        return ""
    minutes = OWN_PLAIN_MIN_AGE_SECONDS / 60
    return (
        f"changed {max(0.0, now - newest):.0f}s ago, under {minutes:.0f} minutes: something may "
        "still be writing it; wait, or add --now if it is finished"
    )


def _delete_plain(
    sources: ScratchSources,
    directory: Path,
    name: str,
    nodes: tuple[Node, ...],
    *,
    label: str | None = None,
    described: str = "own plain content",
    event_extra: Mapping[str, object] | None = None,
    guard: Callable[[], str] | None = None,
) -> RetireLine:
    """Remove the judged inventory of a plain entry of scratch ``directory``; one line.

    The keep marker and "in use" are read again here, just before anything goes, and so is
    ``guard`` (a reason to refuse that only the caller can read, such as the state of the
    session directory the entry sits in). Only the nodes judged are removed, each re-checked
    (:func:`remove_inventory`); anything new or changed stays and the line says so. One event
    line is written for what was removed, with ``event_extra`` added to it.
    """
    from claude_code_hooks_daemon.core.scratch_deletion import (
        EVENTS_FILE_NAME,
        append_event,
        held_reason,
    )

    shown = label or name
    resolved, in_use = _last_moment_in_use(sources, directory)
    path = resolved / name
    try:
        held = held_reason(path, os.lstat(path).st_mode, name, in_use, resolved)
    except OSError as exc:
        log_and_continue(_LOG, exc, reason=f"{shown}: unreadable before removal, refused")
        return _refusal_line(shown, f"not deleted: unreadable: {type(exc).__name__}")
    held = held or (guard() if guard else "")
    if held:
        return _refusal_line(shown, f"{held}: nothing removed")
    try:
        removal = remove_inventory(resolved, nodes)
    except OSError as exc:
        log_and_continue(_LOG, exc, reason=f"{shown}: not removed, kept as it was")
        return _refusal_line(shown, f"not deleted: {exc}")
    if removal.removed:
        append_event(
            (sources.store_checkout or sources.repo) / "untracked" / EVENTS_FILE_NAME,
            {
                **disposal_event(
                    directory=resolved,
                    entry=name,
                    nodes=nodes,
                    removal=removal,
                    now=sources.wall_clock(),
                ),
                **(event_extra or {}),
            },
        )
    if removal.changed:
        return _refusal_line(
            shown,
            f"retired partially: {removal.changed} path(s) changed since judged and stay; "
            f"the rest ({removal.removed}) was removed for good, no archive",
        )
    size = sum(node.size for node in nodes)
    return RetireLine(
        shown,
        True,
        f"retired {shown} ({described}, {len(nodes)} path(s), {size} bytes: "
        "removed for good, no archive)",
    )
