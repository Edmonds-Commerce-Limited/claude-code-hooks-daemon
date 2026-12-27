"""``worktree-reap --reap --whole``: a done worktree is reaped whole (Plan 00665 Task 3.2a).

The worktree rule of ``DESIGN-done-worktree-reap.md`` with its scratch half replaced by
``DESIGN-scratch-ttl.md``: a done worktree's leftover ``untracked/scratch`` entries are RENAMED
(never copied) into the main checkout's ``untracked/scratch/ttl-24h/<now>-<name>``, the worktree is
read again, then removed whole. Its other ignored files go with it: their number and folders are
said, no file is named. Untracked files that are not ignored mean real work and keep it. Commits
only the worktree's HEAD reflog holds are pinned under ``refs/reaped/<name>/<n>`` first and expire after 14 days.

The automatic cleanup calls the same reap for one worktree at a time
(:class:`AutomaticWholeReap`), which prints nothing and leaves the branch to its caller.

Every refusal is a verdict line (``KEEP``/``SKIPPED``) with its reason; nothing is moved before every
check has passed. A worktree whose removal was cut off part-way is judged by the same checks,
read through its admin entry (:mod:`half_removed_worktree`), and then finished: its folder is
deleted and its registration dropped. One flock per repository (in the git common dir) serialises runs.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import shlex
import shutil
import time
from collections import Counter
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import agent_ownership
from claude_code_hooks_daemon.core.branch_cleanup import policy_refusal
from claude_code_hooks_daemon.core.branch_delete_decision import HOLDER_TIER
from claude_code_hooks_daemon.core.branch_delete_exec import delete_local_branch
from claude_code_hooks_daemon.core.conceded_removals import ConcededRemoval, conceded_removal_fn
from claude_code_hooks_daemon.core.half_removed_worktree import (
    HalfRemoved,
    begin_removal,
    clear_removal_mark,
    find_half_removed,
    other_side_reason,
)
from claude_code_hooks_daemon.core.held_elsewhere import (
    DAEMON_IGNORE_FILE,
    UNTRACKED_CODE,
    LooseFile,
    clear_loose,
    loose_files,
)
from claude_code_hooks_daemon.core.landed_top import LandedTop, landed_top
from claude_code_hooks_daemon.core.scratch_ttl import (
    TTL_FOLDERS,
    collect_mount_points,
    holds_repository_here,
    linked_component,
    mount_within,
    scratch_root_for,
    stamp_into_ttl_24h,
)
from claude_code_hooks_daemon.core.submodule_names import worktree_note
from claude_code_hooks_daemon.core.worktree_judging import unstarted_refusal
from claude_code_hooks_daemon.core.worktree_paths import WORKTREE_DIR_PATTERNS
from claude_code_hooks_daemon.core.worktree_reaping import (
    LandedFn,
    LandedProof,
    LandedTipFn,
    LineHeldDelete,
    LiveReads,
    ProcessCwds,
    ProcessCwdsFn,
    RunGit,
    default_process_cwds,
    live_pids_under,
)
from claude_code_hooks_daemon.core.worktree_side import (
    JUDGE_FROM_OTHER_SIDE,
    ClassifiedWorktree,
    LiveHeadsFn,
    WorktreeSide,
    classify_listing,
    gone_unique_commit_reason,
    unique_commit_reason,
)
from claude_code_hooks_daemon.core.worktree_snapshot import SnapshotError
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir
from claude_code_hooks_daemon.utils import git_sync
from claude_code_hooks_daemon.utils.cli_command import (
    daemon_cli_command_for_docs,
    whole_reap_command,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import (
    GIT_TIMED_OUT,
    parse_worktree_porcelain,
    run_git,
)
from claude_code_hooks_daemon.utils.load_scaling import scaled_timeout
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to, path_relative_to

if TYPE_CHECKING:
    from claude_code_hooks_daemon.core.branch_removal_request import VotedChanges

logger = logging.getLogger(__name__)

LOCK_NAME: Final[str] = "hooks-daemon-reap.lock"
PINS_LEDGER_NAME: Final[str] = "hooks-daemon-reaped-pins.json"
PIN_REF_PREFIX: Final[str] = "refs/reaped"
#: The file ``git worktree lock`` writes in a worktree's admin entry.
_LOCK_FILE: Final[str] = "locked"
PIN_DAYS: Final[int] = 14
QUIET_MINUTES: Final[int] = 60
DEFAULT_WALK_BUDGET_SECONDS: Final[float] = 60.0
#: The walk budget of the prompt-time dry count: a walk past it is simply not counted.
COUNT_WALK_BUDGET_SECONDS: Final[float] = 5.0
#: The budget of that count for all worktrees together: past it, it says what it found (#1142).
COUNT_BUDGET_SECONDS: Final[float] = 20.0
_DAY: Final[float] = 86400.0
_SHORT: Final[int] = 12
_IN_PROGRESS: Final[tuple[str, ...]] = (
    "MERGE_HEAD",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "BISECT_LOG",
    "rebase-merge",
    "rebase-apply",
)
# What already keeps a reflog commit, so it needs no pin. A remote-tracking ref is left out: the
# forge can delete that branch, and the reap removes the only other holder, the reflog. A pin is
# left out too: another worktree's runs out on that worktree's day, not on this one's.
_REACHABLE_FROM: Final[tuple[str, ...]] = ("refs/heads", "refs/tags")
_SCRATCH: Final[Path] = Path("untracked") / "scratch"
#: How many folders of ignored files a line names.
_FOLDERS_NAMED: Final = 5
#: What an agent must check before a whole removal, said before one and while one waits.
WHOLE_WARNING: Final[str] = (
    "its git-ignored files are deleted with it, and its untracked/scratch/ entries move to the "
    "main checkout's untracked/scratch/ttl-24h/ for 24 hours, so copy out any ignored file you "
    "still need first"
)


class _Refusal(Exception):
    """A worktree this run leaves alone.

    ``skipped`` marks one it could not judge at all, ``waits`` one whose reason passes by
    itself (in use, just written to), so a later run may remove it.
    """

    def __init__(self, reason: str, *, skipped: bool = False, waits: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        self.skipped = skipped
        self.waits = waits


class _WalkBudgetSpent(Exception):
    """The one walk did not finish inside its budget."""


@dataclass(frozen=True)
class OpenFiles:
    """The files processes hold open: paths and command names by pid, and fd tables unreadable."""

    paths: Mapping[int, tuple[Path, ...]] = field(default_factory=dict)
    names: Mapping[int, str] = field(default_factory=dict)
    unreadable: int = 0


OpenFilesFn = Callable[[], OpenFiles]
_DELETED_SUFFIX: Final[str] = " (deleted)"


def _process_name(entry: Path) -> str:
    try:
        return (entry / "comm").read_text(encoding="utf-8").strip() or "?"
    except OSError:
        return "?"


def collect_open_files(proc_root: Path = Path("/proc")) -> OpenFiles:
    """The path every open file descriptor of every process names (the default open-files seam).

    A descriptor table the kernel refuses to show (another user's process: #617, #1102) is
    counted, never read as inside a worktree, so one such process cannot hold every reap. A
    process that exited between the listing and the read is simply not there. The reaper's own
    process is left out.
    """
    try:
        entries = sorted(p for p in proc_root.iterdir() if p.name.isascii() and p.name.isdigit())
    except OSError as exc:
        log_and_continue(logger, exc, reason="no open files: the process table cannot be listed")
        return OpenFiles()
    own = os.getpid()
    paths: dict[int, tuple[Path, ...]] = {}
    names: dict[int, str] = {}
    unreadable = 0
    for entry in entries:
        pid = int(entry.name)
        if pid == own:
            continue
        found: list[Path] = []
        try:
            for descriptor in (entry / "fd").iterdir():
                try:
                    target = str(descriptor.readlink())
                except OSError as exc:
                    log_and_continue(
                        logger, exc, reason="closed or unreadable descriptor", level=logging.DEBUG
                    )
                    continue
                if target.startswith("/"):
                    found.append(Path(target.removesuffix(_DELETED_SUFFIX)))
        except FileNotFoundError as exc:
            log_and_continue(logger, exc, reason="the process has exited", level=logging.DEBUG)
            continue
        except OSError:
            unreadable += 1
            continue
        if found:
            paths[pid] = tuple(found)
            names[pid] = _process_name(entry)
    return OpenFiles(paths=paths, names=names, unreadable=unreadable)


@dataclass(frozen=True)
class WholeReapSeams:
    """What a run reads from outside: the clock, the device, the caller and the process table."""

    run_fn: RunGit
    now_fn: Callable[[], float]
    device_of_fn: Callable[[Path], int]
    own_worktree_fn: Callable[[], Path | None]
    process_cwds_fn: ProcessCwdsFn
    before_reread_fn: Callable[[Path], None] | None = None
    walk_budget_seconds: float = DEFAULT_WALK_BUDGET_SECONDS
    open_files_fn: OpenFilesFn = collect_open_files
    mount_points_fn: Callable[[], tuple[Path, ...]] = collect_mount_points


def real_device(path: Path) -> int:
    """The ``st_dev`` of ``path``, a link not followed (the default device seam)."""
    return os.lstat(path).st_dev


def current_worktree() -> Path | None:
    """The top of the checkout the process runs in, or None (the default own-worktree seam)."""
    result = run_git(Path.cwd(), "rev-parse", "--show-toplevel")
    return Path(result.stdout.strip()) if result.returncode == 0 and result.stdout.strip() else None


def delete_tree(path: Path) -> None:
    """Delete the folder at ``path``; links in it are removed, never followed."""
    shutil.rmtree(path)


def _inside(
    item: ClassifiedWorktree, linked: Sequence[ClassifiedWorktree]
) -> list[ClassifiedWorktree]:
    """The worktrees of ``linked`` whose directory lies inside the one of ``item``."""
    path = item.record.path
    return [
        other
        for other in linked
        if other.record.path != path and path_is_relative_to(other.record.path, path)
    ]


@dataclass(frozen=True)
class TipProofs:
    """What else proves a tip the default does not hold, in a run a person typed.

    The rules are in ``DESIGN-reap-remote-held-tip.md`` (GitHub #807). The automatic cleanup
    and the prompt-time count are given none.
    """

    #: The proof that a pushed, declared line holds a branch, or a commit with no branch.
    branch_on_line: LandedFn
    tip_on_line: LandedTipFn
    live_heads_fn: LiveHeadsFn
    #: Why ``delete-branch`` would keep a branch no worktree held; None when it is safe or voted.
    branch_refusal: Callable[[str], str | None]
    #: Deletes the branch a line holds, once its worktree is gone.
    delete_on_line: Callable[[str, LandedProof], LineHeldDelete]


@dataclass(frozen=True)
class HeldTip:
    """A tip that is not merged and that the removal of its worktree does not lose."""

    words: str
    #: The local branch holds the tip and stays; otherwise the tip is pinned before anything moves.
    branch_stays: bool = False
    #: The proof that a line holds the branch, which its delete is judged by.
    line: LandedProof | None = None


@dataclass
class _Walk:
    newest: float = 0.0


def _ignored_words(names: tuple[str, ...], verb: str) -> str:
    """How many ignored files go with a worktree, and how many of them in which top folder.

    The folders with the fewest come first: a file somebody wrote is rarely among thousands.
    """
    files = "file" if len(names) == 1 else "files"
    words = f"{len(names)} ignored {files} {verb} with the worktree"
    if not names:
        return words
    counts = Counter(name.split("/", 1)[0] + "/" if "/" in name else "" for name in names)
    ordered = sorted(counts.items(), key=lambda item: (item[1], item[0]))
    parts = [
        f"{count} in {(folder if folder.isprintable() else repr(folder)) or 'its top folder'}"
        for folder, count in ordered[:_FOLDERS_NAMED]
    ]
    rest = ordered[_FOLDERS_NAMED:]
    if rest:
        noun = "folder" if len(rest) == 1 else "folders"
        parts.append(f"and {sum(count for _, count in rest)} in {len(rest)} more {noun}")
    return f"{words} ({', '.join(parts)})"


@dataclass(frozen=True)
class _Judged:
    """What a worktree that passed every check rests on."""

    tip: str
    scratch: tuple[Path, ...]
    #: The ignored files that go with it: not its scratch, not what a vote judged.
    ignored: tuple[str, ...]
    unreadable_fds: int = 0
    #: The recorded no-value removal that covers ``tip``; None when the tip is merged.
    conceded: ConcededRemoval | None = None
    #: What without work of its own stands above merged work; None when ``tip`` is merged.
    top: LandedTop | None = None
    #: What the vote on its uncommitted changes covers; empty when it has none.
    voted: str = ""
    #: What holds ``tip`` outside the default; None when another proof covers it.
    held: HeldTip | None = None

    def proof(self) -> str:
        """What the removal rests on, as the lines of a reap name it."""
        if self.held is not None:
            tip = f"tip {self.tip[:_SHORT]}: {self.held.words}"
        elif self.conceded is None:
            tip = f"tip {self.top.words() if self.top else f'{self.tip[:_SHORT]} merged'}"
        else:
            tip = f"tip {self.tip[:_SHORT]}: {self.conceded.describe()}"
        return f"{tip}; {self.voted}" if self.voted else tip

    def pinned_too(self) -> tuple[str, ...]:
        """The tip when only the remote is sure to hold it after the removal."""
        return (self.tip,) if self.held is not None and not self.held.branch_stays else ()


@dataclass(frozen=True)
class WholeOutcome:
    """What the automatic reap did with, or found about, one worktree.

    ``line`` is the ``REAPED`` line when ``removed``, else why the worktree is kept (empty when
    it is only ``reapable``). ``waits``: the reason passes by itself.
    """

    line: str
    removed: bool = False
    reapable: bool = False
    waits: bool = False


class WholeReap:
    """One run of the whole-worktree reap over a repository's registered worktrees."""

    def __init__(
        self,
        repo_root: Path,
        seams: WholeReapSeams,
        *,
        remote: str,
        base_branch: str,
        branches: BranchesConfig,
        only: tuple[str, ...] = (),
        say: Callable[[str], None] = print,
        delete_branches: bool = True,
        clock: Callable[[], float] = time.monotonic,
        proofs: TipProofs | None = None,
    ) -> None:
        self._say = say
        #: The added proofs of a typed run; None keeps every tip the default does not hold.
        self._proofs = proofs
        self._clock = clock
        #: Whether this run only says what it would do.
        self._planning = False
        #: When :meth:`count` stops judging; None in any other run.
        self._count_until: float | None = None
        self._delete_branches = delete_branches
        #: Why the one fetch of :meth:`one` failed ("" when it worked); None before it.
        self._fetched: str | None = None
        self._repo = repo_root
        self._seams = seams
        self._remote = remote
        self._base = base_branch
        self._branches = branches
        self._only = only
        self._common = repo_root
        self._proof_ref = f"{remote}/{base_branch}"
        self._proof_sha = ""
        self._table: tuple[ProcessCwds, OpenFiles] | None = None
        #: The repository's main checkout (None for a bare one), from the last listing.
        self._main: Path | None = None
        #: The worktree being judged when its removal was cut off, else None.
        self._half: HalfRemoved | None = None
        #: The loose files of the worktree being judged that a removal does not lose.
        self._loose: tuple[LooseFile, ...] = ()
        #: The vote that lets the worktree being judged go with its changes, else None.
        self._voted: VotedChanges | None = None

    # ---- git ----------------------------------------------------------------------------

    def _git(self, cwd: Path, *args: str, timeout: float | None = None) -> tuple[int, str]:
        """``(returncode, stdout)`` of git run through the run seam.

        In a half-removed worktree git is told the admin entry and the folder: on its own it
        would answer for the checkout around it.
        """
        if self._half is not None and cwd == self._half.path:
            args = (*self._half.git_args, *args)
        if timeout is None:
            result = self._seams.run_fn(cwd, *args)
        else:
            result = self._seams.run_fn(cwd, *args, timeout=timeout)
        return result.returncode, result.stdout

    def _git_ok(self, cwd: Path, *args: str) -> str:
        code, out = self._git(cwd, *args)
        if code != 0:
            raise _Refusal(f"git {' '.join(args[:2])} failed, so it cannot be judged")
        return out

    # ---- the run ------------------------------------------------------------------------

    def run(self) -> int:
        """Judge every registered worktree, print each verdict, and return 1 when one was kept."""
        code, common_text = self._git(
            self._repo, "rev-parse", "--path-format=absolute", "--git-common-dir"
        )
        if code != 0 or not common_text.strip():
            print("worktree-reap: the git common dir could not be read; nothing was changed")
            return 1
        self._common = Path(common_text.strip())
        with self._reap_lock() as busy:
            if busy is not None:
                print(f"worktree-reap: {busy}; nothing was changed")
                return 1
            return self._run_locked()

    def plan(self) -> int:
        """Print what :meth:`run` would do with every selected worktree, and change none of it.

        Each worktree passes the same checks, after the same fetch, so a KEEP line is the one the
        run prints. No lock is taken and no pin expires. The exit code is the run's.
        """
        code, common_text = self._git(
            self._repo, "rev-parse", "--path-format=absolute", "--git-common-dir"
        )
        code_list, listing = self._git(self._repo, "worktree", "list", "--porcelain")
        if code != 0 or code_list != 0 or not common_text.strip():
            print("worktree-reap: the worktrees could not be listed")
            return 1
        self._common = Path(common_text.strip())
        self._planning = True
        kept = self._judge_and_print(self._classified(listing))
        print(f"Nothing was changed. To do it: {whole_reap_command()}")
        return kept

    @contextmanager
    def _reap_lock(self) -> Iterator[str | None]:
        """Hold the repository's one reap lock; yields why it could not be taken, or None."""
        descriptor = os.open(self._common / LOCK_NAME, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            busy: str | None = None
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                busy = "another reap holds the lock"
                log_and_continue(logger, exc, reason=busy, level=logging.INFO)
            except OSError as exc:
                log_and_continue(logger, exc, reason="no reap without the reap lock")
                busy = f"could not take the reap lock ({exc})"
            yield busy
        finally:
            os.close(descriptor)

    def one(self, path: Path, *, act: bool) -> WholeOutcome:
        """Judge the worktree at ``path`` alone and, with ``act``, reap it.

        Without ``act`` nothing is fetched, locked, moved or removed.
        """
        try:
            code, common_text = self._git(
                self._repo, "rev-parse", "--path-format=absolute", "--git-common-dir"
            )
            if code != 0 or not common_text.strip():
                raise _Refusal("the git common dir could not be read")
            self._common = Path(common_text.strip())
            if not act:
                return self._one_judged(path)
            with self._reap_lock() as busy:
                if busy is not None:
                    raise _Refusal(busy, waits=True)
                return self._one_reaped(path)
        except _Refusal as refusal:
            return WholeOutcome(refusal.reason, waits=refusal.waits)
        except OSError as exc:
            log_and_continue(logger, exc, reason=f"{path} could not be read, so it is kept")
            return WholeOutcome(f"it could not be read ({type(exc).__name__})")

    def _classified(self, listing: str) -> list[ClassifiedWorktree]:
        """Every linked worktree of a porcelain listing with its side; notes the main checkout."""
        records = parse_worktree_porcelain(listing)
        self._main = records[0].path if records and not records[0].bare else None
        classified = classify_listing(records, self._common)
        return [item for item in classified[1:] if not item.record.bare]

    def _listed(self, path: Path) -> tuple[ClassifiedWorktree, list[ClassifiedWorktree]]:
        """The live worktree git lists at ``path``, and every linked one."""
        code, listing = self._git(self._repo, "worktree", "list", "--porcelain")
        if code != 0:
            raise _Refusal("the worktrees could not be listed")
        every = self._classified(listing)
        wanted = os.path.realpath(path)
        for item in every:
            if os.path.realpath(item.record.path) == wanted:
                self._refuse_by_side(item, self._name_of(item))
                if item.side is WorktreeSide.TRULY_GONE:
                    raise _Refusal("its directory is gone")
                return item, every
        raise _Refusal("git lists no linked worktree there")

    def _one_judged(self, path: Path) -> WholeOutcome:
        item, every = self._listed(path)
        unproven = self._resolve_proof()
        if unproven is not None:
            raise _Refusal(unproven)
        self._judge(item, every)
        return WholeOutcome("", reapable=True)

    def _one_reaped(self, path: Path) -> WholeOutcome:
        if self._fetched is None:
            # Once for all the worktrees this object is asked about.
            self._expire_pins()
            self._fetched = self._fetch() or ""
        item, every = self._listed(path)
        unproven = self._fetched or self._resolve_proof()
        if unproven:
            raise _Refusal(unproven, waits=True)
        return WholeOutcome(self._reap(item, every, self._name_of(item)), removed=True)

    def _run_locked(self) -> int:
        self._expire_pins()
        code, listing = self._git(self._repo, "worktree", "list", "--porcelain")
        if code != 0:
            print("worktree-reap: the worktrees could not be listed; nothing was changed")
            return 1
        return self._judge_and_print(self._classified(listing))

    def _judge_and_print(self, every: list[ClassifiedWorktree]) -> int:
        """One line for each selected worktree and the count; 1 when one of them is kept."""
        linked, ambiguous = self._selected(every)
        # The one fetch of the run, then the one read of the proof ref: every worktree is judged
        # against that SHA and the REAPED line names it, so a ref that moves mid-run changes nothing.
        fetch_failure = self._fetch() or self._resolve_proof()
        kept = skipped = 0
        # One inside another goes first: the outer one is kept while it is there.
        for item in sorted(linked, key=lambda each: len(_inside(each, linked))):
            kind, line = self._verdict(item, every, fetch_failure)
            print(line)
            kept += kind == "KEEP"
            skipped += kind == "SKIPPED"
        print(f"judged {len(linked) - skipped} of {len(linked)} listed; {skipped} skipped")
        return 1 if kept or ambiguous else 0

    def _selected(self, every: list[ClassifiedWorktree]) -> tuple[list[ClassifiedWorktree], int]:
        """The worktrees ``--only`` picks (all of them without it), and how many names it refused.

        A name is a directory name or a full path. A directory name two worktrees share picks
        neither: reaping both would take one nobody named.
        """
        if not self._only:
            return every, 0
        picked: list[ClassifiedWorktree] = []
        ambiguous = 0
        for name in self._only:
            found = [
                item for item in every if name in (item.record.path.name, str(item.record.path))
            ]
            if not found:
                print(
                    f"No agent worktree named {name!r}. Run without --only to list them."
                    + worktree_note(self._repo, name)
                )
            elif len(found) > 1:
                ambiguous += 1
                paths = ", ".join(str(item.record.path) for item in found)
                print(
                    f"KEEP    {name}: {len(found)} worktrees have this name, so none was reaped; "
                    f"give --only the full path of one: {paths}"
                )
            else:
                picked += [item for item in found if item not in picked]
        return picked, ambiguous

    def count(self, skip: Collection[Path] = ()) -> int:
        """How many worktrees a run would reap now: judged dry, nothing fetched, moved or removed.

        The prompt-time hygiene count. It takes no lock and expires no pin; a worktree whose
        judging cannot finish is not counted. Past :data:`COUNT_BUDGET_SECONDS` the rest are not
        judged, so the answer is then a least number. A worktree in ``skip`` was judged by the
        caller and is left out (GitHub #1155).
        """
        self._count_until = self._clock() + COUNT_BUDGET_SECONDS
        code, common_text = self._git(
            self._repo, "rev-parse", "--path-format=absolute", "--git-common-dir"
        )
        code_list, listing = self._git(self._repo, "worktree", "list", "--porcelain")
        if code != 0 or code_list != 0 or not common_text.strip() or self._resolve_proof():
            return 0
        self._common = Path(common_text.strip())
        every = self._classified(listing)
        judge = [item for item in every if item.record.path not in skip]
        reapable = 0
        for judged, item in enumerate(judge):
            if self.walk_budget_seconds() <= 0:
                logger.info(
                    "the count of done worktrees stopped after %d of %d: its time is up",
                    judged,
                    len(judge),
                )
                break
            try:
                self._refuse_by_side(item, self._name_of(item))
                self._judge(item, every)
            except _Refusal as refusal:
                log_and_continue(
                    logger, refusal, reason="a refused worktree is not counted", level=logging.DEBUG
                )
                continue
            except OSError as exc:
                log_and_continue(
                    logger, exc, reason="a worktree that cannot be read is not counted"
                )
                continue
            reapable += 1
        return reapable

    def walk_budget_seconds(self) -> float:
        """How long the walk of the next worktree may take: its own limit, within the count's."""
        own = self._seams.walk_budget_seconds
        if self._count_until is None:
            return own
        return min(own, self._count_until - self._clock())

    def _fetch(self) -> str | None:
        """None when the remote was fetched; else why no remote ref may be trusted."""
        code, _ = self._git(
            self._repo, "fetch", "--quiet", self._remote, timeout=Timeout.GIT_FETCH_SESSION
        )
        if code != 0:
            return f"the fetch of {self._remote} failed, so {self._remote}/{self._base} is stale"
        return None

    def _resolve_proof(self) -> str | None:
        """Read the proof ref once; None when it was read, else why no tip can be placed."""
        code, out = self._git(
            self._repo, "rev-parse", "--verify", "--quiet", f"{self._proof_ref}^{{commit}}"
        )
        if code != 0 or not out.strip():
            return f"{self._proof_ref} could not be read, so its tip cannot be placed"
        self._proof_sha = out.strip()
        return None

    # ---- one worktree -------------------------------------------------------------------

    def _name_of(self, item: ClassifiedWorktree) -> str:
        """The worktree's name: its admin entry's when the recorded path is not a directory here."""
        entries = self._admin_entries(item.record.path)
        return entries[0] if entries else item.record.path.name

    def _admin_entries(self, recorded: Path) -> list[str]:
        """Admin entry names whose ``gitdir`` file names ``recorded``'s ``.git``."""
        root = self._common / "worktrees"
        if not root.is_dir():
            return []
        wanted = str(recorded / ".git")
        found: list[str] = []
        for entry in sorted(root.iterdir()):
            link = entry / "gitdir"
            if link.is_file() and link.read_text(encoding="utf-8").strip() == wanted:
                found.append(entry.name)
        return found

    def _verdict(
        self, item: ClassifiedWorktree, linked: list[ClassifiedWorktree], fetch_failure: str | None
    ) -> tuple[str, str]:
        """``(KEEP|SKIPPED|REAPED, line)`` for one worktree; one that cannot be read is kept."""
        name = item.record.path.name
        try:
            name = self._name_of(item)
            self._refuse_by_side(item, name)
            if fetch_failure is not None:
                raise _Refusal(fetch_failure)
            gone = item.side is WorktreeSide.TRULY_GONE
            if self._planning:
                planned = self._plan_gone(item) if gone else self._plan_one(item, linked)
                return "WOULD REAP", f"WOULD REAP {name}: " + "; ".join(planned)
            if gone:
                return "REAPED", self._reap_gone(item, name)
            return "REAPED", self._reap(item, linked, name)
        except _Refusal as refusal:
            kind = "SKIPPED" if refusal.skipped else "KEEP"
            return kind, f"{kind:<7} {name}: {refusal.reason}"
        except OSError as exc:
            log_and_continue(logger, exc, reason=f"{name} could not be read, so it is kept")
            why = f"it could not be read ({type(exc).__name__}: {exc.strerror})"
        return "KEEP", f"{'KEEP':<7} {name}: {why}"

    def _refuse_by_side(self, item: ClassifiedWorktree, name: str) -> None:
        if item.side is WorktreeSide.FOREIGN_SIDE:
            raise _Refusal(
                f"foreign-side worktree, never touched from here: {JUDGE_FROM_OTHER_SIDE}"
            )
        if item.side is WorktreeSide.UNVERIFIABLE:
            for pattern in WORKTREE_DIR_PATTERNS:
                if (self._repo / pattern / name / ".git").is_file():
                    raise _Refusal("its gitdir names an unknown path, so it is not judged")
            raise _Refusal("its directory is gone and its side is unknown", skipped=True)

    def _reap(self, item: ClassifiedWorktree, linked: list[ClassifiedWorktree], name: str) -> str:
        path = item.record.path
        judged = self._judge(item, linked)
        pins = self._pin(path, name, judged.pinned_too())
        self._refuse_unpinned(path)
        if judged.ignored and self._proofs is not None:
            verb = "goes" if len(judged.ignored) == 1 else "go"
            self._say(f"REMOVING {name}: {_ignored_words(judged.ignored, verb)}")
        moved = self._move_scratch(judged, scratch_root_for(self._repo)[0])
        if self._seams.before_reread_fn is not None:
            self._seams.before_reread_fn(path)
        ignored = self._reread(item, judged.tip)
        finishing = self._half is not None
        if self._voted is not None:
            ignored = self._put_voted_back(path, self._voted)
        self._delete_judged(path, moved, ignored)
        return self._proof_line(item.record.branch, name, judged, moved, pins, finishing=finishing)

    def _plan_one(self, item: ClassifiedWorktree, linked: list[ClassifiedWorktree]) -> list[str]:
        """What :meth:`_reap` would do with a worktree that passes every check, in parts."""
        path = item.record.path
        judged = self._judge(item, linked)
        parts = [judged.proof()]
        if judged.scratch:
            noun = "entry" if len(judged.scratch) == 1 else "entries"
            parts.append(
                f"{len(judged.scratch)} scratch {noun} would move to untracked/scratch/ttl-24h/"
            )
        parts.append(_ignored_words(judged.ignored, "would go"))
        if judged.held is not None and judged.held.branch_stays:
            parts.append(f"branch {item.record.branch} would stay")
        return parts + self._plan_pins(path, path, also=judged.pinned_too())

    def _plan_gone(self, item: ClassifiedWorktree) -> list[str]:
        """What :meth:`_reap_gone` would do with a registration it accepts, in parts."""
        admin, landed, _remove = self._judge_gone(item)
        parts = [f"directory gone; HEAD {landed}", "its registration would go"]
        return parts + self._plan_pins(admin, item.record.path, gone=True)

    def _plan_pins(
        self, reads: Path, path: Path, *, gone: bool = False, also: tuple[str, ...] = ()
    ) -> list[str]:
        """The commits the reap would pin first; with none, its last check for lone commits.

        ``reads`` is where git reads the reflog. The last check comes after the pins, so with a
        commit to pin only the run itself can make it.
        """
        tips = list(dict.fromkeys((*also, *self._lone_tips(reads))))
        if not tips:
            self._refuse_unpinned(path, gone=gone)
            return []
        named = ", ".join(f"commit {sha[:_SHORT]}" for sha in tips)
        return [f"would pin {named} for {PIN_DAYS} days"]

    def _delete_judged(self, path: Path, moved: int, ignored: tuple[str, ...]) -> None:
        """Delete the judged worktree at ``path`` and its registration, or say how far it got.

        ``ignored`` are the files the last read found ignored. What a cut-off removal leaves is
        recognised by the next run, so its line says so.
        """
        entries = self._admin_entries(path)
        admin = self._common / "worktrees" / entries[0] if len(entries) == 1 else None
        if admin is not None:
            begin_removal(admin, self._main, ignored)
        if self._half is not None:
            try:
                delete_tree(path)
            except OSError as exc:
                raise _Refusal(
                    f"half deleted: a file in it could not be deleted ({type(exc).__name__}: "
                    f"{exc.strerror}); the next run tries again",
                    waits=True,
                ) from exc
            self._half = None
        why = clear_loose(path, self._loose, ignored, partial(self._git, path))
        if why is None:
            why = self._drop_worktree(path)
        if why is None:
            return
        if not os.path.lexists(path):
            raise _Refusal(
                f"its folder is deleted but its registration was not removed: {why}; the next run "
                "finishes it",
                waits=True,
            )
        if admin is not None:
            if find_half_removed(path, admin, self._seams.run_fn) is not None:
                raise _Refusal(f"half deleted: {why}; the next run finishes it", waits=True)
            clear_removal_mark(admin)
        raise _Refusal(f"removal failed after its scratch was moved ({moved} entries moved): {why}")

    def _drop_worktree(self, path: Path) -> str | None:
        """``git worktree remove`` of ``path``; None when it went, else why it did not.

        It deletes the whole tree file by file, so its limit is the one sized for that.
        """
        limit = scaled_timeout(Timeout.GIT_WORKTREE_REMOVE, Timeout.GIT_WORKTREE_REMOVE_MAX)
        result = self._seams.run_fn(self._repo, "worktree", "remove", str(path), timeout=limit)
        if result.returncode == 0:
            return None
        if result.returncode == GIT_TIMED_OUT:
            return f"git worktree remove was stopped at its time limit of {limit:.0f} seconds"
        said = " ".join(result.stderr.split())
        return f"git worktree remove exited {result.returncode}" + (f" ({said})" if said else "")

    def _reap_gone(self, item: ClassifiedWorktree, name: str) -> str:
        """Remove the ONE registration whose directory is gone, when its HEAD has landed.

        Never ``git worktree prune``: that drops every gone registration, the other side's
        included. The admin dir's HEAD is judged against the same proof SHA as a normal reap, the
        HEAD reflog's commits are pinned (removing the registration deletes that reflog), then
        ``git worktree remove`` of this path alone drops it.
        """
        path = item.record.path
        admin, landed, remove = self._judge_gone(item)
        pins = self._pin(admin, name)
        self._refuse_unpinned(path, gone=True)
        why = self._drop_worktree(path)
        if why is not None:
            raise _Refusal(
                f"its directory is gone but its registration was not removed: {why}; {remove}"
            )
        parts = [
            f"directory gone; HEAD {landed}; registration removed alone " f"with {remove}",
            f"proved against {self._proof_ref} {self._proof_sha}",
        ]
        if pins:
            until = time.strftime("%Y-%m-%d", time.gmtime(self._seams.now_fn() + PIN_DAYS * _DAY))
            parts.append(f"pinned {', '.join(pins)} until {until}")
        return f"REAPED {name}: " + "; ".join(parts)

    def _judge_gone(self, item: ClassifiedWorktree) -> tuple[Path, str, str]:
        """``(admin entry, its landed HEAD in words, command that drops it alone)`` of a gone one."""
        path = item.record.path
        remove = f"git worktree remove {shlex.quote(str(path))}"
        entries = self._admin_entries(path)
        if len(entries) != 1:
            raise _Refusal(
                f"its directory is gone and no single admin entry names it; {remove} is the "
                "single-target route",
                skipped=True,
            )
        admin = self._common / "worktrees" / entries[0]
        if item.record.locked or (admin / _LOCK_FILE).exists():
            raise _Refusal("its directory is gone and it is locked (`git worktree unlock` first)")
        code, head_text = self._git(admin, "rev-parse", "HEAD")
        head = head_text.strip()
        if code != 0 or not head:
            raise _Refusal(f"its directory is gone and its HEAD cannot be read; {remove}")
        code, _ = self._git(self._repo, "merge-base", "--is-ancestor", head, self._proof_sha)
        top = self._landed_top(head, item.record.branch) if code == 1 else None
        if code == 1 and top is None:
            raise _Refusal(
                f"its directory is gone and its HEAD {head[:_SHORT]} is not an ancestor of "
                f"{self._proof_ref}; {remove} drops only it"
            )
        if code not in (0, 1):
            raise _Refusal(f"{self._proof_ref} could not be read, so its HEAD cannot be placed")
        if top is not None:
            self._refuse_own_refs(admin)
        return admin, top.words() if top else f"{head[:_SHORT]} merged", remove

    def _proof_line(
        self,
        branch: str | None,
        name: str,
        judged: _Judged,
        moved: int,
        pins: tuple[str, ...],
        *,
        finishing: bool,
    ) -> str:
        now = self._seams.now_fn()
        parts = [judged.proof()]
        if finishing:
            parts.append("an earlier removal of it had been cut off and is now finished")
        if moved:
            due = time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime(now + _DAY))
            noun = "entry" if moved == 1 else "entries"
            parts.append(
                f"{moved} scratch {noun} moved to untracked/scratch/ttl-24h/, removed after {due}"
            )
        parts.append(_ignored_words(judged.ignored, "removed"))
        if judged.unreadable_fds:
            many = "tables" if judged.unreadable_fds != 1 else "table"
            parts.append(f"{judged.unreadable_fds} process fd {many} could not be read")
        if judged.held is None:
            parts.append(f"proved against {self._proof_ref} {self._proof_sha}")
        if pins:
            until = time.strftime("%Y-%m-%d", time.gmtime(now + PIN_DAYS * _DAY))
            parts.append(f"pinned {', '.join(pins)} until {until}")
        # A branch whose tip is not merged is deleted by delete-branch alone.
        stays = judged.held is not None and judged.held.branch_stays
        deletes = self._delete_branches and judged.conceded is None and not stays
        line = judged.held.line if judged.held is not None else None
        note: str | None
        if deletes and branch is not None and line is not None and self._proofs is not None:
            kept = self._proofs.delete_on_line(branch, line).refusal
            restore = f"git branch {shlex.quote(branch)} {judged.tip}"
            note = f"branch {branch} " + (
                f"deleted (restore: {restore})" if kept is None else f"kept: {kept}"
            )
        else:
            note = self._delete_branch(branch, judged.tip) if deletes else None
        if stays and branch is not None:
            delete = daemon_cli_command_for_docs("delete-branch", shlex.quote(branch))
            note = f"branch {branch} stays; `{delete}` deletes it"
        if note:
            parts.append(note)
        return f"REAPED {name}: " + "; ".join(parts)

    def _delete_branch(self, branch: str | None, tip: str) -> str | None:
        """Delete the merged branch at the tip that was judged; a note names the way back.

        The delete-branch core deletes only while the branch is still ``tip`` and drops the
        branch's ``branch.<name>.*`` config; the note carries the restore command.
        """
        if branch is None:
            return None
        refusal = policy_refusal(branch, self._branches, self._base)
        if refusal is not None:
            return f"branch {branch} kept: {refusal}"
        refused = delete_local_branch(self._repo, branch, tip)
        if refused is not None:
            return f"branch {branch} kept: {refused}"
        return f"branch {branch} deleted (restore: git branch {shlex.quote(branch)} {tip})"

    # ---- the checks ---------------------------------------------------------------------

    def _judge(self, item: ClassifiedWorktree, linked: list[ClassifiedWorktree]) -> _Judged:
        record = item.record
        path = record.path
        self._half = None
        own = self._seams.own_worktree_fn()
        real_path = Path(os.path.realpath(path))
        if own is not None and path_is_relative_to(Path(os.path.realpath(own)), real_path):
            raise _Refusal("the calling session's own worktree")
        self._refuse_owned(item)
        inside = [other for other in _inside(item, linked) if os.path.lexists(other.record.path)]
        if inside:
            raise _Refusal(f"a registered worktree inside it: {inside[0].record.path}")
        self._half = self._half_removed(path)
        self._refuse_git_state(path)
        tip = self._git_ok(path, "rev-parse", "HEAD").strip()
        top = self._landed_top(tip, record.branch)
        proof = None if top else self._refuse_unlanded(path, tip, record.branch)
        ignored = self._refuse_changes(path)
        self._refuse_unstarted(record.branch, path)
        unreadable = self._refuse_in_use(path)
        scratch = self._walk_and_list(path)
        # Its scratch is moved, not deleted.
        prefix = f"{_SCRATCH.as_posix()}/"
        judged_by_vote = frozenset(self._voted.state.paths if self._voted is not None else ())
        return _Judged(
            tip=tip,
            scratch=scratch,
            ignored=tuple(
                name
                for name in ignored
                if not name.startswith(prefix) and name not in judged_by_vote
            ),
            unreadable_fds=unreadable,
            conceded=proof if isinstance(proof, ConcededRemoval) else None,
            top=top,
            voted=self._voted.describe() if self._voted is not None else "",
            held=proof if isinstance(proof, HeldTip) else None,
        )

    def _half_removed(self, path: Path) -> HalfRemoved | None:
        """What a cut-off removal left at ``path``, None for a whole worktree.

        One that may be the other side's worktree is refused: without its ``.git`` file the
        folder does not say whose it is.
        """
        entries = self._admin_entries(path)
        if len(entries) != 1:
            if os.path.lexists(path / ".git"):
                return None
            raise _Refusal("its .git is gone and no single admin entry names it")
        half = find_half_removed(path, self._common / "worktrees" / entries[0], self._seams.run_fn)
        if half is not None:
            reason = other_side_reason(path, entries[0], self._main, self._common)
            if reason is not None:
                raise _Refusal(f"half deleted, and {reason}")
        return half

    def _refuse_owned(self, item: ClassifiedWorktree) -> None:
        """Refuse a worktree that is git-locked or an agent's, both read now.

        The listing is as old as the run, so the lock is read from the admin entry too.
        """
        path = item.record.path
        locked = item.record.locked or any(
            (self._common / "worktrees" / entry / _LOCK_FILE).exists()
            for entry in self._admin_entries(path)
        )
        if locked:
            raise _Refusal("locked (`git worktree unlock` first)")
        self._refuse_running_agent(item.record.branch, path)

    def _refuse_unstarted(self, branch: str | None, path: Path) -> None:
        """Refuse a worktree made inside the grace that has committed nothing of its own.

        Its tip is the base's, so it proves as merged, and an agent that has only read files
        or run tests writes nothing for longer than the quiet period. A detached worktree has
        no branch to ask, so its age alone decides.
        """
        grace_hours = self._branches.unstarted_grace_hours
        now = self._seams.now_fn()
        if branch is None:
            made = path / ".git" if self._half is None else self._half.admin / "gitdir"
            if now - made.stat().st_mtime < grace_hours * 3600:
                raise _Refusal(
                    "detached and created within branches.unstarted_grace_hours", waits=True
                )
            return
        refusal = unstarted_refusal(self._repo, branch, path, grace_hours=grace_hours, now=now)
        if refusal is not None:
            raise _Refusal(refusal, waits=True)

    def _refuse_running_agent(self, branch: str | None, path: Path) -> None:
        holds = agent_ownership.read_running_holds(get_untracked_dir(self._repo), self._repo)
        if holds is None:
            raise _Refusal(
                "the work queue could not be read, so a running agent is not ruled out", waits=True
            )
        canonical = agent_ownership.canonical_path(path, self._repo)
        if (branch is not None and branch in holds.branches) or canonical in holds.worktrees:
            raise _Refusal("a running work-queue agent owns it", waits=True)

    def _refuse_git_state(self, path: Path) -> None:
        gitdir = Path(self._git_ok(path, "rev-parse", "--absolute-git-dir").strip())
        for marker in _IN_PROGRESS:
            if (gitdir / marker).exists():
                raise _Refusal(f"operation in progress: {marker}")
        if (gitdir / "config.worktree").exists():
            raise _Refusal("it has a config.worktree")
        modules = gitdir / "modules"
        if modules.is_dir() and any(modules.iterdir()):
            raise _Refusal(
                f"submodule {self._submodule_name(path, modules)} has its own git dir; "
                "a per-commit check for submodules is not built, so it is kept"
            )
        self._refuse_own_refs(path)
        _, sparse = self._git(path, "config", "--get", "core.sparseCheckout")
        if sparse.strip() == "true":
            raise _Refusal("it is a sparse checkout")

    def _refuse_own_refs(self, reads: Path) -> None:
        """Refuse a worktree with refs of its own; ``reads`` is it or its admin entry."""
        code, refs = self._git(
            reads,
            *("for-each-ref", "--count=1", "--format=%(refname)", "refs/bisect", "refs/worktree"),
        )
        if code != 0 or refs.strip():
            raise _Refusal("it holds per-worktree refs (refs/bisect or refs/worktree)")

    def _submodule_name(self, path: Path, modules: Path) -> str:
        """The first submodule's path in the index; its git dir's name when the index names none."""
        _, staged = self._git(path, "ls-files", "--stage", "-z")
        for entry in sorted(filter(None, staged.split("\0"))):
            if entry.startswith("160000") and "\t" in entry:
                return entry.split("\t", 1)[1]
        return sorted(child.name for child in modules.iterdir())[0]

    def _landed_top(self, tip: str, branch: str | None) -> LandedTop | None:
        """What without work of its own stands above merged work at ``tip``, else None.

        Empty commits, as the delete decision reads them (GitHub #1174). On a detached
        HEAD also a clean merge of merged commits (#887); a branch is judged by the delete
        decision, which asks for more.
        """
        return landed_top(self._repo, tip, self._proof_sha, merges=branch is None)

    def _refuse_unlanded(
        self, path: Path, tip: str, branch: str | None
    ) -> ConcededRemoval | HeldTip | None:
        """Refuse a tip nothing proves; None for a merged one, else the proof.

        The recorded no-value removal that covers it, or in a typed run what else holds it.
        """
        target = self._proof_ref
        code, _ = self._git(path, "merge-base", "--is-ancestor", tip, self._proof_sha)
        if code == 0:
            return None
        if code != 1:
            raise _Refusal(f"{target} could not be read, so its tip cannot be placed")
        prove = conceded_removal_fn(self._repo, self._branches, run_fn=self._seams.run_fn)
        conceded = prove(tip, branch)
        if conceded is not None:
            return conceded
        reason = f"its tip {tip[:_SHORT]} is not an ancestor of {target}"
        if self._proofs is not None:
            if branch is None:
                return self._held_detached(self._proofs, tip, reason)
            return self._held_branch(self._proofs, path, tip, branch, reason)
        if branch is not None:
            reason += (
                f"; if a vote found that the branch holds no value, run "
                f"`hooks-daemon delete-branch {shlex.quote(branch)}` first"
            )
        raise _Refusal(reason)

    def _held_detached(self, proofs: TipProofs, tip: str, reason: str) -> HeldTip:
        """The proof that a live remote branch holds the ``tip`` of a detached worktree."""
        line = proofs.tip_on_line(tip)
        if line is not None:
            return HeldTip(line.detail)
        live = proofs.live_heads_fn(self._remote)
        if live is None:
            raise _Refusal(f"{reason}, and {self._remote} could not be read live")
        prefix = f"refs/remotes/{self._remote}/"
        code, listed = self._git(
            self._repo,
            "for-each-ref",
            "--contains",
            tip,
            "--format=%(objectname) %(refname)",
            prefix,
        )
        if code != 0:
            raise _Refusal(f"{reason}, and the branches of {self._remote} could not be listed")
        for sha, _, ref in (entry.partition(" ") for entry in listed.splitlines()):
            # A tracking ref that is not at the live tip says nothing about the remote now.
            name = ref.removeprefix(prefix)
            if live.get(name) == sha:
                return HeldTip(f"held by the live remote branch {self._remote}/{name}")
        raise _Refusal(f"{reason}, and no live branch of {self._remote} holds it")

    def _held_branch(
        self, proofs: TipProofs, path: Path, tip: str, branch: str, reason: str
    ) -> HeldTip:
        """The proof that lets the worktree of an unmerged ``branch`` go.

        A declared line that holds it, or, for a worktree this run names, the judgement
        ``delete-branch`` makes of the branch; the branch then stays.
        """
        line = proofs.branch_on_line(branch)
        if isinstance(line, LandedProof) and line.tip == tip and line.tier == HOLDER_TIER:
            return HeldTip(line.detail, line=line)
        if not self._only:
            delete = daemon_cli_command_for_docs("delete-branch", shlex.quote(branch))
            raise _Refusal(
                f"{reason}; when the branch is one `{delete}` may delete, "
                f"`{whole_reap_command(path.name)}` removes the worktree and leaves the branch"
            )
        refusal = proofs.branch_refusal(branch)
        if refusal is None:
            return HeldTip("its branch holds it", branch_stays=True)
        raise _Refusal(f"{reason}, and delete-branch would keep {refusal}{self._also(path)}")

    def _also(self, path: Path) -> str:
        """What the changes in ``path`` still need, said beside a refusal for its tip."""
        try:
            self._refuse_changes(path)
        except _Refusal as also:
            return f"; and {also.reason}"
        return ""

    def _refuse_changes(self, path: Path) -> tuple[str, ...]:
        """Refuse a worktree that holds work of its own; the names of its ignored files.

        The loose files that lose nothing are left in ``_loose`` for the removal.
        """
        self._loose = ()
        self._voted = None
        if self._half is not None:
            reason, ignored = self._half.files_left(self._seams.run_fn)
            if reason is not None:
                raise _Refusal(f"half deleted, and it still holds work or cannot be read: {reason}")
            self._refuse_hidden_changes(path)
            return ignored
        status = self._git_ok(path, "status", "--porcelain=v1", "--untracked-files=normal")
        work, self._loose = loose_files(
            path, status.splitlines(), partial(self._git, path), self._proof_sha
        )
        if work is not None:
            kind = "untracked file" if work[:2] == UNTRACKED_CODE else "uncommitted change"
            self._voted = self._vote_on_changes(path, f"{kind}: {work[3:]}")
            self._loose = ()
        self._refuse_hidden_changes(path)
        return self._ignored_files(path)

    def _vote_on_changes(self, path: Path, work: str) -> VotedChanges:
        """The vote on exactly the changes ``path`` holds now (#1199); without one, ``work`` keeps it."""
        from claude_code_hooks_daemon.core.branch_reject import RejectError, RejectRefusedError
        from claude_code_hooks_daemon.core.branch_removal_request import voted_changes

        try:
            return voted_changes(self._repo, self._branches, path.name)
        except (RejectError, RejectRefusedError) as exc:
            ask = f"`hooks-daemon branch-reject request --worktree {shlex.quote(path.name)}`"
            raise _Refusal(
                f"{work}; no vote covers its changes ({exc}), {ask} asks for one"
            ) from exc

    def _put_voted_back(self, path: Path, voted: VotedChanges) -> tuple[str, ...]:
        """Take the judged changes out of ``path``; the names of its ignored files after that.

        The removal is recorded first, as for a branch. The worktree is then a clean one, so
        git itself refuses to remove it when anything was written in the meantime.
        """
        from claude_code_hooks_daemon.core.branch_reject import RejectError

        try:
            voted.use()
        except RejectError as exc:
            raise _Refusal(f"its vote could not be used ({exc})") from exc
        held = f"commit {voted.state.commit[:_SHORT]} holds what was judged"
        try:
            voted.put_back(path)
        except SnapshotError as exc:
            raise _Refusal(f"changed while it was removed: {exc}; {held}", waits=True) from exc
        try:
            return self._refuse_changes(path)
        except _Refusal as refusal:
            raise _Refusal(
                f"changed while it was removed: {refusal.reason}; {held}", waits=True
            ) from refusal

    def _refuse_hidden_changes(self, path: Path) -> None:
        """Refuse an edit to a file whose index entry hides it from ``git status``."""
        for entry in filter(None, self._git_ok(path, "ls-files", "-v", "-z").split("\0")):
            tag, changed = entry[0], entry[2:]
            if not (tag.islower() or tag == "S"):
                continue
            if self._half is not None and not os.path.lexists(path / changed):
                continue
            kind = "skip-worktree" if tag in "Ss" else "assume-unchanged"
            _, expected = self._git(path, "rev-parse", f"HEAD:{changed}")
            _, actual = self._git(path, "hash-object", "--", changed)
            if expected.strip() != actual.strip():
                raise _Refusal(f"{kind} file differs from HEAD: {changed}")

    def _process_table(self, *, fresh: bool) -> tuple[ProcessCwds, OpenFiles]:
        """The process cwds and open files: one read for the run's judging, a new one when fresh.

        The re-read after a worktree's scratch moved asks for a fresh read, since what it must
        see is a process that arrived in that window.
        """
        if fresh or self._table is None:
            table = (self._seams.process_cwds_fn(), self._seams.open_files_fn())
            if fresh:
                return table
            self._table = table
        return self._table

    def _refuse_in_use(self, path: Path, *, fresh: bool = False) -> int:
        """Refuse a worktree a process sits in or holds a file open in; the unreadable fd count."""
        cwds, held = self._process_table(fresh=fresh)
        pids = live_pids_under(path, cwds)
        if pids:
            raise _Refusal(
                f"in use: process {pids[0]} has its working directory inside", waits=True
            )
        real = Path(os.path.realpath(path))
        for pid, targets in sorted(held.paths.items()):
            if any(path_is_relative_to(Path(os.path.realpath(each)), real) for each in targets):
                name = held.names.get(pid, "?")
                raise _Refusal(f"in use: process {pid} ({name}) has a file open inside", waits=True)
        return held.unreadable

    def _ignored_files(self, path: Path) -> tuple[str, ...]:
        listing = self._git_ok(
            path, "ls-files", "--others", "--ignored", "--exclude-standard", "-z"
        )
        return tuple(filter(None, listing.split("\0")))

    # ---- the one walk -------------------------------------------------------------------

    def _walk_and_list(self, path: Path) -> tuple[Path, ...]:
        """Walk the worktree once: quiet period, one filesystem, no nested repository.

        Returns the scratch entries to move. A walk past its budget is SKIPPED, never "quiet".
        """
        try:
            mount = mount_within(path, self._seams.mount_points_fn())
        except OSError as exc:
            raise _Refusal(
                f"the mount table could not be read ({type(exc).__name__}), so what a mount "
                "inside it holds is unknown",
                skipped=True,
            ) from exc
        if mount is not None:
            raise _Refusal(f"a mount at or inside it: {mount}")
        budget = self.walk_budget_seconds()
        deadline = time.monotonic() + budget
        walk = _Walk()
        scratch = path / _SCRATCH
        try:
            self._walk(path, path, scratch, self._seams.device_of_fn(path), deadline, walk)
        except _WalkBudgetSpent:
            raise _Refusal(
                f"its walk did not finish in {budget:.3g}s, "
                "so its quiet period and filesystem are unknown",
                skipped=True,
            ) from None
        age = self._seams.now_fn() - walk.newest
        if age < QUIET_MINUTES * 60:
            raise _Refusal(
                f"inside its quiet period: written {int(age // 60)} minutes ago", waits=True
            )
        linked = linked_component(path)
        if linked is not None:
            raise _Refusal(
                f"its {linked} is a link, so its scratch may be another checkout's; remove the "
                f"link (`rm {shlex.quote(str(path / linked))}`; what it points to stays), then "
                "reap it again"
            )
        return self._scratch_entries(scratch)

    def _walk(
        self,
        root: Path,
        directory: Path,
        scratch: Path,
        root_device: int,
        deadline: float,
        walk: _Walk,
    ) -> None:
        if time.monotonic() >= deadline:
            raise _WalkBudgetSpent
        in_scratch = path_is_relative_to(directory, scratch)
        with os.scandir(directory) as entries:
            for entry in entries:
                child = Path(entry.path)
                relative = path_relative_to(child, root)
                if self._tells_of_writing(relative, is_dir=entry.is_dir(follow_symlinks=False)):
                    walk.newest = max(walk.newest, entry.stat(follow_symlinks=False).st_mtime)
                if self._seams.device_of_fn(child) != root_device:
                    where = "its scratch is" if in_scratch or child == scratch else f"{relative} is"
                    raise _Refusal(f"{where} on another filesystem ({relative})")
                nested = entry.name == ".git" and directory != root
                if nested or (entry.is_dir(follow_symlinks=False) and holds_repository_here(child)):
                    if in_scratch:
                        top = path_relative_to(child, scratch).parts[0]
                        raise _Refusal(f"scratch entry holds a .git: {top}")
                    raise _Refusal(f"a nested repository: {relative}")
                if entry.is_dir(follow_symlinks=False):
                    self._walk(root, child, scratch, root_device, deadline, walk)

    def _tells_of_writing(self, relative: Path, *, is_dir: bool) -> bool:
        """Whether the time of the entry at ``relative`` says when somebody last wrote here.

        Deleting a file touches its folder, so in a leftover only the files tell. The folders
        down to a session directory, and the ignore file beside them, are made by the daemon
        when a session enters the worktree (#1073).
        """
        if is_dir:
            made = relative == _SCRATCH.parent or path_is_relative_to(relative, _SCRATCH)
            return self._half is None and not made
        return relative.as_posix() != DAEMON_IGNORE_FILE

    def _scratch_entries(self, scratch: Path) -> tuple[Path, ...]:
        """Top-level scratch entries (a ttl folder's children stand for themselves)."""
        if not os.path.lexists(scratch):
            return ()
        if scratch.is_symlink() or not scratch.is_dir():
            raise _Refusal("its scratch is not a plain directory")
        found: list[Path] = []
        for entry in sorted(scratch.iterdir()):
            if entry.name == ".gitignore":
                continue
            if entry.name in TTL_FOLDERS and entry.is_dir() and not entry.is_symlink():
                found.extend(sorted(entry.iterdir()))
            else:
                found.append(entry)
        if found:
            main_scratch = scratch_root_for(self._repo)[0]
            target = main_scratch
            while not target.exists():
                target = target.parent
            if self._seams.device_of_fn(target) != self._seams.device_of_fn(scratch):
                raise _Refusal("its scratch is on another filesystem than the main checkout's")
        return tuple(found)

    # ---- the moves ----------------------------------------------------------------------

    def _move_scratch(self, judged: _Judged, main_scratch: Path) -> int:
        moved = 0
        for entry in judged.scratch:
            try:
                stamp_into_ttl_24h(main_scratch, entry, now=self._seams.now_fn())
            except (OSError, ValueError) as exc:
                raise _Refusal(
                    f"scratch entry {entry.name} could not be moved ({type(exc).__name__}); "
                    f"{moved} entries already moved"
                ) from exc
            moved += 1
        return moved

    def _reread(self, item: ClassifiedWorktree, tip: str) -> tuple[str, ...]:
        """Read the worktree again after the moves: a change or a new owner keeps it, named.

        Returns the names of its ignored files, as this read found them.
        """
        path = item.record.path
        try:
            self._refuse_owned(item)
            now_tip = self._git_ok(path, "rev-parse", "HEAD").strip()
            if now_tip != tip:
                raise _Refusal(f"tip moved from {tip[:_SHORT]} to {now_tip[:_SHORT]}")
            ignored = self._refuse_changes(path)
            self._refuse_in_use(path, fresh=True)
        except _Refusal as refusal:
            raise _Refusal(
                f"changed after its scratch was moved: {refusal.reason}", waits=True
            ) from refusal
        return ignored

    # ---- pins ---------------------------------------------------------------------------

    def _read_ledger(self) -> dict[str, float]:
        try:
            data = json.loads((self._common / PINS_LEDGER_NAME).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            log_and_continue(logger, exc, reason="an unreadable pin ledger holds no pins")
            return {}
        if not isinstance(data, dict):
            return {}
        return {str(ref): float(at) for ref, at in data.items() if isinstance(at, int | float)}

    def _write_ledger(self, ledger: Mapping[str, float]) -> None:
        ledger_path = self._common / PINS_LEDGER_NAME
        temporary = ledger_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(dict(ledger), sort_keys=True), encoding="utf-8")
        temporary.replace(ledger_path)

    def _expire_pins(self) -> None:
        """Delete every pin older than its 14 days, naming each."""
        ledger = self._read_ledger()
        now = self._seams.now_fn()
        for ref, pinned_at in sorted(ledger.items()):
            if now < pinned_at + PIN_DAYS * _DAY:
                continue
            if not ref.startswith(f"{PIN_REF_PREFIX}/"):
                # The ledger is a file on disk; only refs this reap pins may ever be deleted from it.
                self._say(f"left {ref}: the pins ledger names it, but it is not a pin")
                del ledger[ref]
                continue
            code, _ = self._git(self._repo, "update-ref", "-d", ref)
            exists, _ = self._git(self._repo, "show-ref", "--verify", "--quiet", ref)
            if code != 0 and exists == 0:
                self._say(f"could not expire {ref}: git would not delete it")
                continue
            del ledger[ref]
            self._say(f"expired {ref}")
        if ledger or (self._common / PINS_LEDGER_NAME).exists():
            self._write_ledger(ledger)

    def _unreachable_reflog_commits(self, path: Path) -> list[str]:
        """Commits of the worktree's HEAD reflog that no ref reaches, newest first."""
        code, text = self._git(path, "reflog", "show", "--format=%H", "HEAD")
        if code != 0:
            raise _Refusal("its HEAD reflog could not be read")
        found: list[str] = []
        for sha in dict.fromkeys(text.split()):
            if self._git(path, "cat-file", "-e", f"{sha}^{{commit}}")[0] != 0:
                continue
            code, holders = self._git(
                path,
                "for-each-ref",
                "--contains",
                sha,
                "--count=1",
                "--format=%(refname)",
                *_REACHABLE_FROM,
            )
            if code != 0:
                raise _Refusal("reflog commits could not be placed on a ref")
            if not holders.strip():
                found.append(sha)
        return found

    def _refuse_unpinned(self, path: Path, *, gone: bool = False) -> None:
        """Refuse a worktree whose own record still holds a commit alone after the pins.

        The pins cover the HEAD reflog. A per-worktree ref, or its reflog, can hold one too.
        A half-removed worktree is read as a gone one: from its admin entry.
        """
        gone = gone or self._half is not None
        judge = gone_unique_commit_reason if gone else unique_commit_reason
        lost = judge(
            self._repo, path, timeout=Timeout.GIT_WORKTREE, live_heads_fn=LiveReads(self._repo)
        )
        if lost is not None:
            raise _Refusal(lost)

    def _lone_tips(self, path: Path) -> list[str]:
        """The commits only the reflog holds, less those another of them already reaches."""
        unreachable = self._unreachable_reflog_commits(path)
        return [
            sha
            for sha in unreachable
            if not any(
                other != sha and self._git(path, "merge-base", "--is-ancestor", sha, other)[0] == 0
                for other in unreachable
            )
        ]

    def _pin(self, path: Path, name: str, also: tuple[str, ...] = ()) -> tuple[str, ...]:
        """Pin ``also`` and the tips of the commits only the reflog holds; each with its commit.

        One this worktree's name already pins (a reap that was refused later) keeps its ref, and
        its days start again.
        """
        tips = list(dict.fromkeys((*also, *self._lone_tips(path))))
        if not tips:
            return ()
        ledger = self._read_ledger()
        _, listed = self._git(
            self._repo,
            "for-each-ref",
            "--format=%(refname) %(objectname)",
            f"{PIN_REF_PREFIX}/{name}/",
        )
        pins = [line.split() for line in listed.splitlines()]
        held = {sha: ref for ref, sha in pins}
        numbers = [int(ref.rsplit("/", 1)[1]) for ref, _sha in pins if ref[-1].isdigit()]
        number = max(numbers, default=0)
        pinned: list[str] = []
        for sha in tips:
            ref = held.get(sha)
            if ref is None:
                number += 1
                ref = f"{PIN_REF_PREFIX}/{name}/{number}"
                if self._git(self._repo, "update-ref", ref, sha)[0] != 0:
                    raise _Refusal(f"pinning {sha[:_SHORT]} as {ref} failed, so nothing was moved")
            ledger[ref] = self._seams.now_fn()
            pinned.append(f"{ref} (commit {sha[:_SHORT]})")
        self._write_ledger(ledger)
        return tuple(pinned)


def run_whole_reap(
    repo_root: Path,
    seams: WholeReapSeams,
    *,
    remote: str,
    base_branch: str,
    branches: BranchesConfig,
    only: tuple[str, ...] = (),
    act: bool = True,
    proofs: TipProofs | None = None,
) -> int:
    """Run the whole-worktree reap, or print its plan; 1 when a worktree was kept."""
    reap = WholeReap(
        repo_root,
        seams,
        remote=remote,
        base_branch=base_branch,
        branches=branches,
        only=only,
        proofs=proofs,
    )
    return reap.run() if act else reap.plan()


def _log_line(line: str) -> None:
    logger.info("automatic worktree reap: %s", line)


class AutomaticWholeReap:
    """The whole reap as the automatic cleanup calls it: one named worktree at a time.

    Every check of ``worktree-reap --reap --whole`` runs. Nothing is printed (a hook's stdout is
    its answer), the caller deletes the branch by its own proof, and ``repo`` itself counts as
    the calling session's own worktree. The remote is fetched once per object.
    """

    def __init__(
        self,
        repo: Path,
        config: BranchesConfig,
        base_branch: str,
        *,
        process_cwds: ProcessCwdsFn | None = None,
        open_files_fn: OpenFilesFn = collect_open_files,
        now_fn: Callable[[], float] = time.time,
        mount_points_fn: Callable[[], tuple[Path, ...]] = collect_mount_points,
    ) -> None:
        self._reap = WholeReap(
            repo,
            WholeReapSeams(
                run_fn=run_git,
                now_fn=now_fn,
                device_of_fn=real_device,
                own_worktree_fn=lambda: repo,
                process_cwds_fn=process_cwds if process_cwds is not None else default_process_cwds,
                open_files_fn=open_files_fn,
                mount_points_fn=mount_points_fn,
            ),
            remote=config.remote,
            base_branch=base_branch,
            branches=config,
            say=_log_line,
            delete_branches=False,
        )

    def judge(self, path: Path) -> WholeOutcome:
        """Whether :meth:`reap` would remove ``path``, as far as can be read without a fetch."""
        return self._reap.one(path, act=False)

    def reap(self, path: Path) -> WholeOutcome:
        """Remove the worktree at ``path`` whole when every check passes."""
        outcome = self._reap.one(path, act=True)
        if outcome.removed:
            _log_line(outcome.line)
        return outcome


def _no_open_files() -> OpenFiles:
    """No open files: the count only names the verb, and the explicit run judges them itself.

    Walking every process's descriptor table each interval is the expensive part on a loaded
    host, and a count that is one too high costs one run of the verb that finds it kept.
    """
    return OpenFiles()


def count_reapable(
    repo_root: Path,
    config: BranchesConfig,
    *,
    now_fn: Callable[[], float] = time.time,
    clock: Callable[[], float] = time.monotonic,
    skip: Collection[Path] = (),
) -> int:
    """How many done worktrees ``worktree-reap --reap --whole`` would reap now (a dry judging).

    Reads what the last fetch left (no network), moves and removes nothing, and counts the
    repository's own checkout as the calling session's, so it is never counted. 0 when the default
    branch is unknown.
    """
    base = git_sync.resolve_default_branch(config, repo_root)
    if base is None:
        return 0
    seams = WholeReapSeams(
        run_fn=run_git,
        now_fn=now_fn,
        device_of_fn=real_device,
        own_worktree_fn=lambda: repo_root,
        process_cwds_fn=default_process_cwds,
        walk_budget_seconds=COUNT_WALK_BUDGET_SECONDS,
        open_files_fn=_no_open_files,
    )
    return WholeReap(
        repo_root, seams, remote=config.remote, base_branch=base, branches=config, clock=clock
    ).count(skip)
