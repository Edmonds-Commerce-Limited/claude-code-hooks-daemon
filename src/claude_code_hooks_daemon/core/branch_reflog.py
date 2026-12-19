"""What a branch's reflog says about work: the one reading the stop guard and the inventory share.

A branch made for a sub-agent (``git worktree add -b name path origin/main``) sits
at the default tip until its first commit, and ancestry reads that as merged. The
reflog tells the two apart. Two predicates read it, with opposite safe defaults:

- the stop guard's :func:`never_worked`: an unknown entry counts as work, so an
  unknown entry still REPORTS the branch;
- the inventory's :func:`made_commits`: only an entry that made a commit counts as
  work, so an unknown entry (a ``rebase (finish)`` of an empty branch, say) never
  makes a new branch look merged and deletable.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.branch_park import empty_top_run
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import run_git

logger = logging.getLogger(__name__)

#: Reflog subjects that move a branch without adding work of its own: its
#: creation, a fast-forward onto commits that already exist, a reset, a rename.
#: Anything else (a commit, a real merge, a cherry-pick, an unlabelled
#: update-ref) counts as work, so an unknown entry still reports the branch.
NO_WORK_REFLOG = re.compile(
    r"^(branch: Created from |branch: Reset to |Branch: renamed |reset: moving to "
    r"|(merge|pull)\b[^:]*: Fast-forward)"
)

#: Reflog subjects of an entry that made a commit of the branch's own: a commit
#: (initial, amend, merge), a cherry-pick, a revert, or a merge/pull that says
#: ``Merge made by``. Nothing else is work for the inventory: a rebase records its
#: commits on HEAD, not on the branch, so ``rebase``/``pull --rebase`` ``(finish)``,
#: ``(start)`` and ``(pick)`` entries, a fast-forward, a reset and an unlabelled
#: ``update-ref`` all leave a young, never-committed branch "unstarted".
COMMIT_REFLOG = re.compile(r"^((commit|cherry-pick|revert)\b|(merge|pull)\b[^:]*: Merge made by)")

#: Subject prefix of the reflog entry that creates a branch.
CREATED_SUBJECT = "branch: Created from "

#: Subject prefix of the remote-tracking reflog entry a ``git clone`` writes.
_CLONE_REFLOG_PREFIX = "clone:"

_SELECTOR_TIME = re.compile(r"@\{(\d+)\}$")


class GitOutcome(Protocol):
    """The part of a finished git process this module reads."""

    returncode: int
    stdout: str


class Unstarted(StrEnum):
    """Whether a branch at a merged tip is work about to start."""

    YES = "yes"
    NO = "no"


@dataclass(frozen=True)
class ReflogEntry:
    """One reflog line: when it was written (unix seconds), its subject, and the commit it set.

    ``sha`` is empty when the read did not ask for it.
    """

    at: int
    subject: str
    sha: str = ""


def reflog_args(name: str) -> tuple[str, ...]:
    """The git arguments that list a local branch's reflog, newest entry first."""
    return ("reflog", "show", "--date=unix", "--format=%gd%x09%gs", f"refs/heads/{name}", "--")


def parse_reflog(result: GitOutcome | None) -> tuple[ReflogEntry, ...] | None:
    """The entries of a ``reflog_args`` run; None when the reflog could not be read.

    An empty reflog is an empty tuple: the branch has no history to vouch for it.
    A line without a time is unreadable, not skipped.
    """
    if result is None or result.returncode != 0:
        return None
    entries: list[ReflogEntry] = []
    # Keep empty subjects: an unlabelled ref update is work, not noise.
    for line in result.stdout.rstrip("\n").split("\n") if result.stdout else []:
        selector, _, subject = line.partition("\t")
        found = _SELECTOR_TIME.search(selector)
        if found is None:
            return None
        entries.append(ReflogEntry(int(found.group(1)), subject))
    return tuple(entries)


def reflogs_args(names: Sequence[str]) -> tuple[str, ...]:
    """The git arguments that walk the reflog of every named local branch in ONE process.

    A branch with no reflog (reflogs off, or expired) prints nothing and is not an
    error; a ref that does not exist fails the whole call, which the caller reads as
    "unreadable".
    """
    refs = tuple(f"refs/heads/{name}" for name in names)
    return ("log", "-g", "--date=unix", "--format=%gD %H%x09%gs", *refs, "--")


_BATCH_SELECTOR = re.compile(r"^refs/heads/(.+)@\{(\d+)\}(?: ([0-9a-f]{40,64}))?$")


def parse_reflogs(result: GitOutcome | None) -> dict[str, tuple[ReflogEntry, ...]] | None:
    """Each branch's entries (newest first) from a ``reflogs_args`` run; None when unreadable.

    Entries are attributed by the ``%gD`` selector, so the order of the refs does not
    matter. A branch with no entries is absent from the result.
    """
    if result is None or result.returncode != 0:
        return None
    grouped: dict[str, list[ReflogEntry]] = {}
    for line in result.stdout.rstrip("\n").split("\n") if result.stdout else []:
        selector, _, subject = line.partition("\t")
        found = _BATCH_SELECTOR.match(selector)
        if found is None:
            return None
        grouped.setdefault(found.group(1), []).append(
            ReflogEntry(int(found.group(2)), subject, found.group(3) or "")
        )
    return {name: tuple(entries) for name, entries in grouped.items()}


def loose_ref_mtime(common_dir: Path, name: str, namespace: str = "heads") -> int | None:
    """When the branch's loose ref file was last written; None for a packed or missing ref.

    The age of a branch that has no reflog to read. A ref update rewrites the file, so
    this is the last update, never earlier than the creation. ``namespace`` is the
    directory under ``refs/``: ``heads`` for a local branch, ``remotes/<remote>`` for
    a remote-tracking ref.
    """
    with suppress(OSError):
        return int((common_dir / "refs" / namespace / name).stat().st_mtime)
    return None


def remote_reflog_created(common_dir: Path, remote: str, name: str) -> int | None:
    """When a remote-tracking ref was first recorded: its own reflog's oldest entry, else None.

    Git writes ``logs/refs/remotes/<remote>/<name>`` when a push or fetch stores the ref,
    and the file survives ``pack-refs``. An entry that only records a clone says when the
    clone was made, not when the branch was, so it is skipped. None when there is no such
    file, no entry is left, or the first qualifying line cannot be read as a reflog entry,
    so the caller falls back to a coarser age.
    """
    path = common_dir / "logs" / "refs" / "remotes" / remote / name
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"remote-tracking reflog {path} unreadable; ageing the ref by a coarser time",
        )
        return None
    for line in text.split("\n"):
        head, _, subject = line.partition("\t")
        if subject.startswith(_CLONE_REFLOG_PREFIX):
            continue
        fields = head.split(" ")
        if len(fields) < 2 or not fields[-2].isdigit():
            return None
        return int(fields[-2])
    return None


def worktree_created_at(worktree: Path) -> int | None:
    """When a linked worktree was made: its admin entry's ``gitdir`` file time, else None.

    The checkout's ``.git`` file names ``<common>/worktrees/<id>``; git writes that
    entry's ``gitdir`` file when ``worktree add`` runs. A main checkout (``.git`` is a
    directory) has no such entry, and an unreadable link is the same answer: the
    caller then ages the branch by its tip commit.
    """
    with suppress(OSError, UnicodeDecodeError):
        link = (worktree / ".git").read_text(encoding="utf-8").strip()
        if link.startswith("gitdir:"):
            admin = worktree / link.removeprefix("gitdir:").strip()
            stamp = admin / "gitdir"
            return int((stamp if stamp.exists() else admin).stat().st_mtime)
    return None


def read_common_dir(repo: Path, *, timeout: float) -> Path | None:
    """The repository's common git directory; None when git cannot say."""
    result = run_git(
        repo, "rev-parse", "--path-format=absolute", "--git-common-dir", timeout=timeout
    )
    found = result.stdout.strip() if result.returncode == 0 else ""
    return Path(found) if found else None


def creation_time(
    name: str,
    committed_at: float,
    *,
    worktrees: Mapping[str, Path] | None,
    common_dir: Path | None,
) -> int:
    """When the branch was made, for one with no reflog to say: the one ageing rule.

    The linked worktree's creation, else the loose ref file's time, else the tip
    commit's date. The inventory and the creation guard both age a reflog-less branch
    through this, so they cannot read it differently.
    """
    tree = worktrees.get(name) if worktrees is not None else None
    stamps = (
        worktree_created_at(tree) if tree is not None else None,
        loose_ref_mtime(common_dir, name) if common_dir is not None else None,
    )
    return next((stamp for stamp in stamps if stamp is not None), int(committed_at))


def never_worked(entries: tuple[ReflogEntry, ...]) -> bool:
    """True when no entry added work: nothing of the branch's own was ever committed or merged."""
    return bool(entries) and all(NO_WORK_REFLOG.match(e.subject) for e in entries)


def made_commits(entries: tuple[ReflogEntry, ...]) -> bool:
    """True when some entry made a commit of the branch's own (see :data:`COMMIT_REFLOG`)."""
    return any(COMMIT_REFLOG.match(e.subject) for e in entries)


def created_at(entries: tuple[ReflogEntry, ...]) -> int | None:
    """When the oldest entry was written, or None when there is none."""
    return entries[-1].at if entries else None


def sits_at_a_target_tip(tip: str, target_tips: Collection[str]) -> bool:
    """True when ``tip`` is a merge target's CURRENT tip: the only place a branch is just created.

    A branch sitting at an older commit the target already holds is not new work: the
    target moved on after it was cut, so it is merged and never held open by the
    unstarted rule (N951). The inventory and the creation guard both ask this before
    they judge a branch's age, so they cannot disagree about it.
    """
    return tip in target_tips


def empty_started_base(
    repo: Path,
    tip: str,
    target_tips: Collection[str],
    *,
    timeout: float = Timeout.GIT_CONTEXT,
) -> str | None:
    """The target tip ``tip`` rests on when every commit beyond it is an empty-tree commit.

    None for a tip that sits AT a target tip, for one with a content commit, and when git
    cannot answer (the branch is then judged as it was). An agent that starts a branch
    with ``git commit --allow-empty`` reads as merged (:func:`branch_park.empty_top_run`)
    yet has made no work; the returned base is what :func:`judge_unstarted` compares with
    the branch's creation point to tell that from empty commits over work the target
    already holds. The inventory, the creation guard and the sweep's live check all ask
    this, so they cannot disagree.
    """
    if sits_at_a_target_tip(tip, target_tips):
        return None
    for target in sorted(target_tips):
        top = empty_top_run(repo, tip, target, timeout=timeout)
        if top is not None and top.dropped and sits_at_a_target_tip(top.effective_tip, target_tips):
            return top.effective_tip
    return None


def _started_empty(entries: tuple[ReflogEntry, ...], empty_base: str | None) -> bool:
    """True when the branch was created at ``empty_base`` and only empty commits came since."""
    return (
        empty_base is not None
        and entries[-1].subject.startswith(CREATED_SUBJECT)
        and entries[-1].sha == empty_base
    )


def judge_unstarted(
    entries: tuple[ReflogEntry, ...] | None,
    *,
    now: float,
    grace_seconds: float,
    fallback_created: Callable[[], int],
    empty_base: str | None = None,
) -> Unstarted:
    """Whether the branch made no commit of its own AND was created inside the grace window.

    A branch with reflog entries is aged by its oldest entry. Git expires old entries
    and a repository can have reflogs off, so an empty reflog, and one that could not
    be read at all (None), is aged by ``fallback_created`` (the worktree's creation,
    else the loose ref file's time, else the tip's committer date): a broken reflog
    must never hold a branch open for good.

    ``empty_base`` is :func:`empty_started_base` of the branch: when the reflog shows the
    branch was created at that base, its ``commit:`` entries are empty commits and made no
    work, so they do not end the grace.
    """
    created = created_at(entries) if entries else None
    if created is not None:
        young = now - created < grace_seconds
        worked = made_commits(entries or ()) and not _started_empty(entries or (), empty_base)
        return Unstarted.YES if young and not worked else Unstarted.NO
    return Unstarted.YES if now - fallback_created() < grace_seconds else Unstarted.NO


def judge_branch(
    name: str,
    reflogs: dict[str, tuple[ReflogEntry, ...]] | None,
    *,
    now: float,
    grace_seconds: float,
    fallback_created: Callable[[str], int],
    empty_base: str | None = None,
) -> Unstarted:
    """:func:`judge_unstarted` for ONE named branch of a batched ``reflogs_args`` read.

    ``reflogs`` None is an unreadable batch; a name absent from a readable one has no
    entries. Both are aged by ``fallback_created(name)``. The inventory and the
    creation guard both judge through this, so they cannot read a branch differently.
    """
    entries = None if reflogs is None else reflogs.get(name, ())
    return judge_unstarted(
        entries,
        now=now,
        grace_seconds=grace_seconds,
        fallback_created=lambda: fallback_created(name),
        empty_base=empty_base,
    )


def unstarted_names(
    names: Sequence[str],
    reflogs: dict[str, tuple[ReflogEntry, ...]] | None,
    *,
    now: float,
    grace_seconds: float,
    fallback_created: Callable[[str], int],
    empty_base: Mapping[str, str] | None = None,
) -> set[str]:
    """The named local branches that are just-created open work (see :func:`judge_branch`).

    ``empty_base`` maps a branch whose every commit beyond its target is empty-tree to that base.
    """
    return {
        name
        for name in names
        if judge_branch(
            name,
            reflogs,
            now=now,
            grace_seconds=grace_seconds,
            fallback_created=fallback_created,
            empty_base=(empty_base or {}).get(name),
        )
        == Unstarted.YES
    }
