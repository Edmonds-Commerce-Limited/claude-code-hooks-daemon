"""Whether a registered worktree inside scratch may be released by the scratch sweep (N880).

A sub-agent that runs ``git worktree add --detach`` under its session's scratch
directory leaves a registered worktree there. ``branch-sweep`` only removes one that
holds a merged branch, so a detached one was held for ever. It may be released, its
loose files deleted with the entry, when nothing about it can be lost:

- no branch is checked out (a branch is ``branch-sweep``'s to remove once merged);
- its HEAD commit, and every commit its HEAD reflog names, is reachable from a shared
  ref, so no commit goes with the record (the reflog is deleted with it); a
  remote-tracking ref counts only at the tip the live remote confirmed;
- git has not locked it (``git worktree lock``);
- no tracked file has a staged or unstaged change, and none is a gitlink (whose state
  ``status`` does not report);

Untracked content needs no check here: it is scratch, which the sweep deletes
permanently with the entry, and the daemon's own runtime stores in it are regenerable.

:func:`worktree_hold` answers with what holds the worktree, or ``""`` when it may go.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.worktree_side import (
    classify_worktrees,
    mark_origin,
    prune_sparing_other_side,
)
from claude_code_hooks_daemon.utils.git_repo import GitResult, run_git, run_git_records

#: Runs git in the worktree: ``run("status", ...)``.
WorktreeGit = Callable[..., GitResult]


class ReflogGitResult(Protocol):
    """The two fields the reflog question reads off a finished git command."""

    @property
    def returncode(self) -> int: ...

    @property
    def stdout(self) -> str: ...


#: Runs git in the worktree for the reflog question; ``worktree-reap``'s runner fits too.
ReflogGit = Callable[..., ReflogGitResult]
#: Whether git has locked the worktree record in a directory; raises ``OSError`` if unreadable.
LockReader = Callable[[Path], bool]

#: Reflog commits handed to one ``rev-list`` (40-64 bytes each, far below the argument limit).
_REFLOG_BATCH: Final[int] = 500
#: Unheld reflog commits compared by patch before the next one is reported unread.
PATCH_COMPARISONS: Final[int] = 50

#: Nested unsaved merges followed before a merge is called not saved (fails closed).
_MERGE_DEPTH: Final[int] = 20
_TWO_PARENTS: Final[int] = 2

_HEADS: Final[str] = "refs/heads/"
_REMOTES: Final[str] = "refs/remotes/"
_SHORT_SHA: Final[int] = 12
_GITLINK_MODE: Final[str] = "160000 "
#: Ref namespaces git stores in the worktree's own record, so they go when it is pruned.
_PER_WORKTREE_REFS: Final[tuple[str, ...]] = ("refs/worktree/", "refs/bisect/", "refs/rewritten/")
#: ``status --porcelain=v1 -z`` records are ``XY path``.
_STATUS_PATH_OFFSET: Final[int] = 3

BRANCH_HOLD: Final[str] = (
    "has branch {branch} checked out: branch-sweep removes it once the branch is merged"
)
UNREADABLE_HOLD: Final[str] = "could not be checked for release ({what} failed): left in place"
UNHELD_HEAD_HOLD: Final[str] = (
    "is detached at {sha}, which no ref holds (a ref private to the worktree, such as "
    "refs/worktree/* or refs/bisect/*, is deleted with it), so removing it would lose that commit: "
    "run `git branch <name> {sha}` in it so a ref holds it (the branch guard admits that as "
    "a rescue, whatever the pools hold), and the scratch sweep then releases it"
)
REFLOG_HOLD: Final[str] = (
    "has commits only its own HEAD reflog holds (first {sha}), and the reflog is deleted "
    "with its record: run `git branch <name> {sha}` in it so a ref holds them (the branch "
    "guard admits that as a rescue, whatever the pools hold), and the scratch sweep then "
    "releases it"
)
LOCKED_HOLD: Final[str] = (
    "is locked by git (`git worktree lock`): run `git worktree unlock` on it and the "
    "scratch sweep then releases it"
)
DIRTY_HOLD: Final[str] = (
    "is detached but has uncommitted tracked changes ({first}): commit or discard "
    "them in it, and the scratch sweep then releases it"
)
GITLINK_HOLD: Final[str] = (
    "is detached but holds {count} gitlink(s) whose state is not proved, first {first}: "
    "check them in it and remove the worktree yourself; the scratch sweep holds it until "
    "then"
)
#: Added to the reasons of an actionable entry that holds a releasable worktree.
RELEASE_REASON: Final[str] = (
    "holds a detached worktree that git has not locked, whose HEAD and every HEAD-reflog "
    "commit a shared ref holds, and with no tracked change: its files are deleted "
    "permanently with the entry, and `git worktree prune` then clears its stale record"
)
POINTER_HOLD: Final[str] = (
    "has a .git pointer that names no worktree record of this project: not released"
)


def unheld_reflog_commit(run: ReflogGit, landed_on: Sequence[str] = ()) -> str | None:
    """The newest commit only the worktree's HEAD reflog holds, "" when none, None if unreadable.

    The reflog is deleted with the worktree's record, so such a commit goes with it. The
    scratch sweep's release and ``worktree-reap`` (#677) both ask this one question.

    ``landed_on`` are refs (the default branch, declared integration lines) whose patches
    count as saved work: a commit patch-equivalent to one on any of them is not reported
    (#832). A commit whose patch cannot be compared is reported, never assumed saved.
    """
    return _reflog_scan(run, landed_on=landed_on)[0]


def unlanded_commits(
    run: ReflogGit,
    tip: str,
    candidates: Sequence[str],
    targets: Sequence[str],
    *,
    empty_saved: bool = True,
) -> list[str] | None:
    """The ``candidates`` of ``tip`` whose patch no ref in ``targets`` carries; None if unread.

    Patch-equivalence starts as git's own (``log --cherry-pick``: patch-ids from the
    merge-base) but git's patch-ids ignore whitespace, which Python makes meaningful, so
    a commit counts as landed only when a target commit also carries its whitespace-exact
    diff (an unreadable or over-long comparison is not landed). A cherry-pick or a rebase
    of the same change counts as landed. A merge commit is
    saved when it has exactly two parents, each saved (reachable from a target, patch
    landed, or itself a saved merge), and its tree is the one ``git merge-tree
    --write-tree`` makes of those parents: a clean automatic merge adds nothing of its
    own. A conflicted or octopus merge is never saved. An empty commit (its one parent's
    tree) holds no change, so it is saved, unless ``empty_saved`` is False. With no
    ``targets`` nothing is landed.
    """
    if not candidates or not targets:
        return list(candidates)
    merges = run("rev-list", "--no-walk", "--merges", *candidates)
    if merges.returncode != 0:
        return None
    merge_set = set(merges.stdout.split())
    unlanded_patches: list[set[str]] = []
    for target in targets:
        listed = run(
            "log",
            "--cherry-pick",
            "--right-only",
            "--no-merges",
            "--format=%H",
            f"{target}...{tip}",
        )
        if listed.returncode != 0:
            return None
        unlanded_patches.append(set(listed.stdout.split()))
    judge = _MergeJudge(run, targets, unlanded_patches, empty_saved=empty_saved)
    unlanded: list[str] = []
    for sha in candidates:
        saved = judge.merge_saved(sha) if sha in merge_set else judge.patch_saved(sha)
        if saved is None:
            return None
        if not saved:
            unlanded.append(sha)
    return unlanded


class _MergeJudge:
    """Whether a commit is saved on a landing target, memoised over one comparison."""

    def __init__(
        self,
        run: ReflogGit,
        targets: Sequence[str],
        unlanded_patches: list[set[str]],
        *,
        empty_saved: bool = True,
    ) -> None:
        self._run = run
        self._empty_saved = empty_saved
        self._targets = targets
        self._unlanded_patches = unlanded_patches
        self._memo: dict[str, bool | None] = {}
        self._texts: dict[str, bytes | None] = {}
        self._git_dir: Path | None = None

    def patch_saved(self, sha: str) -> bool:
        """Whether a non-merge commit is saved, whitespace included, on some target.

        ``--cherry-pick`` ignores whitespace, so its verdict is only a first filter: a
        commit it calls landed must also have a whitespace-exact twin on that target.
        An empty commit has no patch to lose (GitHub #1174).
        """
        return (self._empty_saved and self._is_empty(sha)) or any(
            (sha not in unlanded and self._exact_on(target, sha))
            or self._twin_in_history(target, sha)
            for target, unlanded in zip(self._targets, self._unlanded_patches, strict=True)
        )

    def _is_empty(self, sha: str) -> bool:
        """Whether ``sha``, no merge, stores its parent's tree; False when unread or a root."""
        trees = self._run(
            "--no-replace-objects", "rev-parse", f"{sha}^{{tree}}", f"{sha}^1^{{tree}}"
        )
        found = trees.stdout.split()
        return trees.returncode == 0 and len(found) == 2 and found[0] == found[1]

    def _twin_in_history(self, target: str, sha: str) -> bool:
        """Whether a recent target commit touching the same paths has ``sha``'s exact patch.

        ``target...sha`` only sees target commits after the merge-base, so a commit rebuilt
        on a parent past the commit that landed its patch finds no twin there (#832). This
        reads the target's own recent history, bounded by ``PATCH_COMPARISONS``, and
        compares whitespace-exact patch text; an unreadable read is not saved.
        """
        wanted = self._patch_text(sha)
        paths = self._run("diff-tree", "--no-commit-id", "--name-only", "-r", "--no-renames", sha)
        if wanted is None or paths.returncode != 0 or not paths.stdout.split():
            return False
        listed = self._run(
            "--literal-pathspecs",
            "log",
            "--no-merges",
            f"--max-count={PATCH_COMPARISONS}",
            "--format=%H",
            target,
            "--",
            *paths.stdout.splitlines(),
        )
        if listed.returncode != 0:
            return False
        return any(self._patch_text(twin) == wanted for twin in listed.stdout.split())

    def _exact_on(self, target: str, sha: str) -> bool:
        """Whether ``target`` reaches ``sha`` or carries a commit with its exact patch text."""
        range_ = f"{target}...{sha}"
        mine = self._equivalent(range_, "--right-only")
        if mine is None:
            return False
        if sha not in mine:
            # Not marked equivalent to anything, so it is saved only if the target reaches it.
            return self._run("merge-base", "--is-ancestor", sha, target).returncode == 0
        twins = self._equivalent(range_, "--left-only")
        if twins is None or len(twins) > PATCH_COMPARISONS:
            return False
        wanted = self._patch_text(sha)
        return wanted is not None and any(self._patch_text(twin) == wanted for twin in twins)

    def _equivalent(self, range_: str, side: str) -> list[str] | None:
        """The commits ``--cherry-mark`` marks patch-equivalent on one side; None if unread."""
        listed = self._run("log", "--cherry-mark", side, "--no-merges", "--format=%m %H", range_)
        if listed.returncode != 0:
            return None
        return [line[2:].strip() for line in listed.stdout.splitlines() if line.startswith("= ")]

    def _patch_text(self, sha: str) -> bytes | None:
        """The commit's diff minus the blob-id and line-number headers; None if unread.

        What git's ``patch-id --verbatim`` hashes (file headers and every hunk line,
        whitespace untouched), so equal text is the same patch byte for byte. It is read
        as BYTES: the runner decodes text, which folds ``\\r\\n`` into ``\\n``, and a line
        ending is content. Git reads it from the git directory the runner works in.
        """
        if sha not in self._texts:
            self._texts[sha] = self._read_patch(sha)
        return self._texts[sha]

    def _read_patch(self, sha: str) -> bytes | None:
        """Read ``sha``'s diff as raw bytes, or None when git cannot show it.

        This read goes through ``run_git_records``, not the runner the judge
        was given, because that runner decodes text and would fold CRLF into
        LF. It honours the active git deadline but not any custom environment
        the injected runner sets.
        """
        if self._git_dir is None:
            found = self._run("rev-parse", "--absolute-git-dir")
            if found.returncode != 0 or not found.stdout.strip():
                return None
            self._git_dir = Path(found.stdout.strip())
        chunks: list[bytes] = []
        status = run_git_records(
            self._git_dir,
            "show",
            "--format=",
            "--no-renames",
            "--no-color",
            "--no-ext-diff",
            # Without it a binary file's diff is only "Binary files ... differ", the same
            # text for every change to that path, so any two would read as twins (#832).
            "--binary",
            sha,
            on_record=chunks.append,
            timeout=Timeout.GIT_WORKTREE,
        )
        if status != 0:
            return None
        lines = b"\0".join(chunks).split(b"\n")
        return b"\n".join(line for line in lines if not line.startswith((b"index ", b"@@")))

    def merge_saved(self, sha: str, depth: int = 0) -> bool | None:
        """Whether merge ``sha`` is a clean two-parent merge of saved parents; None if unread."""
        if sha not in self._memo:
            self._memo[sha] = self._judge_merge(sha, depth)
        return self._memo[sha]

    def _judge_merge(self, sha: str, depth: int) -> bool | None:
        if depth > _MERGE_DEPTH:
            return False
        listed = self._run("rev-list", "--parents", "-n", "1", sha)
        if listed.returncode != 0:
            return None
        parents = listed.stdout.split()[1:]
        if len(parents) != _TWO_PARENTS:
            return False
        for parent in parents:
            saved = self._parent_saved(parent, depth)
            if not saved:
                return saved
        made = self._run("merge-tree", "--write-tree", *parents)
        if made.returncode == 1:
            return False
        if made.returncode != 0:
            return None
        own = self._run("rev-parse", f"{sha}^{{tree}}")
        if own.returncode != 0:
            return None
        return made.stdout.split("\n", 1)[0].strip() == own.stdout.strip()

    def _parent_saved(self, parent: str, depth: int) -> bool | None:
        for target in self._targets:
            held = self._run("merge-base", "--is-ancestor", parent, target)
            if held.returncode == 0:
                return True
            if held.returncode != 1:
                return None
        # A parent's own history no target reaches is judged with it: a landed patch on
        # the parent saves nothing beneath it.
        walked = self._run(
            "rev-list", f"--max-count={PATCH_COMPARISONS + 1}", parent, "--not", *self._targets
        )
        if walked.returncode != 0:
            return None
        chain = walked.stdout.split()
        if len(chain) > PATCH_COMPARISONS:
            return False
        merges = self._run("rev-list", "--no-walk", "--merges", *chain)
        if merges.returncode != 0:
            return None
        merge_set = set(merges.stdout.split())
        for sha in chain:
            saved = self.merge_saved(sha, depth + 1) if sha in merge_set else self.patch_saved(sha)
            if not saved:
                return saved
        return True


def _first_unlanded(run: ReflogGit, lost: Sequence[str], landed_on: Sequence[str]) -> str | None:
    """The first of ``lost`` (newest first) no ``landed_on`` ref carries; "" when all are landed.

    None when a comparison could not be read. The comparison is ONE :func:`unlanded_commits`
    call over the newest commit's history, so its cost does not grow with ``lost``. A
    commit outside that history's first ``PATCH_COMPARISONS``, or one the walk does not
    reach, is reported, never assumed saved.
    """
    if not landed_on:
        return lost[0]
    newest = lost[0]
    walked = run("rev-list", f"--max-count={PATCH_COMPARISONS}", newest)
    if walked.returncode != 0:
        return None
    reachable = set(walked.stdout.split())
    chain = [sha for sha in lost if sha in reachable]
    unlanded = unlanded_commits(run, newest, chain, landed_on)
    if unlanded is None:
        return None
    at_risk = set(unlanded) | {sha for sha in lost if sha not in reachable}
    return next((sha for sha in lost if sha in at_risk), "")


def _reflog_scan(
    run: ReflogGit, not_holders: Sequence[str] = (), landed_on: Sequence[str] = ()
) -> tuple[str | None, str]:
    """:func:`unheld_reflog_commit`'s answer, and which read failed when it is None.

    ``not_holders`` are full ref names that do not count as holders.
    """
    reflog = run("log", "-g", "--format=%H", "HEAD")
    if reflog.returncode != 0:
        return None, "log -g HEAD"
    shas = list(dict.fromkeys(line for line in reflog.stdout.split() if line))
    # The runner takes arguments only, so the commits go in bounded batches: one command
    # line holding every entry of a long reflog could overflow the OS argument limit.
    # The reflog is newest first, so the first batch with a loss names the newest tip.
    for start in range(0, len(shas), _REFLOG_BATCH):
        batch = shas[start : start + _REFLOG_BATCH]
        lost = _unreachable(run, batch, not_holders)
        if lost is None:
            return None, "rev-list of the HEAD reflog"
        if lost:
            found = _first_unlanded(run, lost, landed_on)
            if found is None:
                return None, "patch comparison of the HEAD reflog"
            if found:
                return found, ""
    return "", ""


def _reflog_hold(run: WorktreeGit, not_holders: Sequence[str]) -> str:
    """A hold when a commit only the worktree's HEAD reflog keeps would go with its record."""
    lost, failed = _reflog_scan(run, not_holders)
    if lost is None:
        return UNREADABLE_HOLD.format(what=failed)
    if lost:
        return REFLOG_HOLD.format(sha=lost[:_SHORT_SHA])
    return ""


def _unreachable(
    run: ReflogGit, shas: list[str], not_holders: Sequence[str] = ()
) -> list[str] | None:
    """The commits among ``shas`` no shared ref reaches, newest first; None when unreadable.

    A reflog entry whose object is gone holds nothing that could be lost, so it is
    dropped; any other failure of git is unreadable. ``not_holders`` are full ref names
    that do not count as holders.
    """
    command = (
        "--not",
        *(f"--exclude={prefix}*" for prefix in _PER_WORKTREE_REFS),
        *(f"--exclude={ref}" for ref in not_holders),
        "--all",
    )
    unheld = run("rev-list", *shas, *command)
    if unheld.returncode == 0:
        return unheld.stdout.split()
    present = [sha for sha in shas if run("cat-file", "-e", f"{sha}^{{commit}}").returncode == 0]
    if len(present) == len(shas):
        return None
    if not present:
        return []
    return _unreachable(run, present, not_holders)


def _stale_tracking_refs(run: WorktreeGit, live_tracking: Mapping[str, str]) -> list[str] | None:
    """The remote-tracking refs not at a live-verified tip; None when they cannot be listed."""
    listing = run("for-each-ref", "--format=%(objectname) %(refname)", _REMOTES)
    if listing.returncode != 0:
        return None
    stale: list[str] = []
    for line in listing.stdout.splitlines():
        sha, _, ref = line.partition(" ")
        if ref and live_tracking.get(ref) != sha:
            stale.append(ref)
    return stale


def _lock_present(admin: Path) -> bool:
    """Whether git has locked the worktree record at ``admin``.

    Raises:
        OSError: If the lock file cannot be inspected for a reason other than its absence.
    """
    try:
        (admin / "locked").lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return True


def worktree_hold(
    run: WorktreeGit,
    read_lock: LockReader = _lock_present,
    *,
    live_tracking: Mapping[str, str],
) -> str:
    """What holds the worktree ``run`` operates in, or ``""`` when the sweep may release it.

    ``read_lock`` answers whether git has locked a worktree record; one that raises
    ``OSError`` (a lock state that cannot be read) holds the worktree. ``live_tracking``
    maps each remote-tracking ref the live remote confirmed to its sha: any other
    tracking ref, or one at another sha, holds nothing, because a later pruning fetch
    deletes it and whatever only it held.
    """
    head = run("symbolic-ref", "-q", "HEAD")
    if head.returncode == 0:
        return BRANCH_HOLD.format(branch=head.stdout.strip().removeprefix(_HEADS))
    if head.returncode != 1:
        return UNREADABLE_HOLD.format(what="symbolic-ref HEAD")
    admin = run("rev-parse", "--absolute-git-dir")
    if admin.returncode != 0 or not admin.stdout.strip():
        return UNREADABLE_HOLD.format(what="rev-parse --absolute-git-dir")
    try:
        locked = read_lock(Path(admin.stdout.strip()))
    except OSError:
        return UNREADABLE_HOLD.format(what="the worktree lock state")
    if locked:
        return LOCKED_HOLD
    revision = run("rev-parse", "--verify", "-q", "HEAD^{commit}")
    sha = revision.stdout.strip()
    if revision.returncode != 0 or not sha:
        return UNREADABLE_HOLD.format(what="rev-parse HEAD")
    stale = _stale_tracking_refs(run, live_tracking)
    if stale is None:
        return UNREADABLE_HOLD.format(what=f"for-each-ref {_REMOTES}")
    holders = run("for-each-ref", "--contains", sha, "--format=%(refname)")
    if holders.returncode != 0:
        return UNREADABLE_HOLD.format(what="for-each-ref --contains")
    # Run on the worktree's record, git also lists the refs kept inside it, which the prune
    # deletes with the record: only a shared ref keeps the commit.
    not_holding = set(stale)
    if not any(
        ref and not ref.startswith(_PER_WORKTREE_REFS) and ref not in not_holding
        for ref in holders.stdout.splitlines()
    ):
        return UNHELD_HEAD_HOLD.format(sha=sha[:_SHORT_SHA])
    unheld = _reflog_hold(run, stale)
    if unheld:
        return unheld
    status = run("status", "--porcelain=v1", "-z", "--untracked-files=no")
    if status.returncode != 0:
        return UNREADABLE_HOLD.format(what="status")
    changed = [record for record in status.stdout.split("\0") if record]
    if changed:
        return DIRTY_HOLD.format(first=changed[0][_STATUS_PATH_OFFSET:])
    staged = run("ls-files", "--stage", "-z")
    if staged.returncode != 0:
        return UNREADABLE_HOLD.format(what="ls-files --stage")
    gitlinks = [
        record.partition("\t")[2]
        for record in staged.stdout.split("\0")
        if record.startswith(_GITLINK_MODE)
    ]
    if gitlinks:
        return GITLINK_HOLD.format(count=len(gitlinks), first=gitlinks[0])
    return ""


@dataclass(frozen=True)
class WorktreeRelease:
    """The two git-side steps around archiving a releasable worktree's entry.

    The tree is archived and removed by the sweep, which leaves its record stale, so
    ``git worktree remove`` has nothing left to remove: the record is pruned instead,
    through the project's own side-sparing prune. That prune only takes a record proved
    to belong to this side of a shared checkout, and a worktree made by plain
    ``git worktree add`` carries no such proof, so :meth:`mark` writes it while the
    tree still exists here.
    """

    project_root: Path

    def mark(self, worktree: Path) -> None:
        """Record that ``worktree`` is this side's own (the proof the prune needs).

        The worktree's status is read again first, as the deletion is about to follow:
        the classification's dirty check can be older than a tracked edit (GitHub #822).

        Raises:
            RuntimeError: If git cannot list the project's worktrees, the status cannot
                be read, or the worktree now has uncommitted tracked changes.
            OSError: If the marker cannot be written.
        """
        status = run_git(
            worktree,
            "status",
            "--porcelain=v1",
            "-z",
            "--untracked-files=no",
            timeout=Timeout.GIT_WORKTREE,
        )
        if status.returncode != 0:
            raise RuntimeError(f"git status of {worktree} failed: {status.stderr.strip()}")
        changed = [record for record in status.stdout.split("\0") if record]
        if changed:
            raise RuntimeError(
                f"{worktree} now has uncommitted tracked changes "
                f"({changed[0][_STATUS_PATH_OFFSET:]}), so it is kept"
            )
        listing = classify_worktrees(self.project_root)
        if not listing:
            raise RuntimeError("git listed no worktree of the project")
        mark_origin(worktree, listing[0].record.path)

    def prune(self) -> str:
        """Prune the stale records; returns a note for the apply result."""
        outcome = prune_sparing_other_side(self.project_root, timeout=Timeout.GIT_WORKTREE)
        if not outcome.pruned:
            reasons = "; ".join(outcome.problems) or "no reason given"
            return (
                f"a deleted worktree's registration was not pruned ({reasons}): "
                "run `hooks-daemon worktree-prune`"
            )
        return "the registrations of the deleted worktrees were pruned"


__all__ = [
    "BRANCH_HOLD",
    "DIRTY_HOLD",
    "GITLINK_HOLD",
    "LOCKED_HOLD",
    "POINTER_HOLD",
    "REFLOG_HOLD",
    "RELEASE_REASON",
    "UNHELD_HEAD_HOLD",
    "UNREADABLE_HOLD",
    "LockReader",
    "WorktreeGit",
    "WorktreeRelease",
    "worktree_hold",
]
