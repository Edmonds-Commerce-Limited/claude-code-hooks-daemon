"""Delete branches proven merged: after a merge, and from ``branch-sweep --clean``.

Plan 00558 Task 3.1 (DESIGN.md section 7). Two callers share this module so they
cannot disagree about what is safe:

- the ``cleanup_after_merge`` PostToolUse handler deletes ONLY the merged tier
  (every commit reachable from the merge target) and reports one line per delete
  (branch, short tip, the ref that holds it); no restore command. It never
  removes a worktree: ``git worktree remove`` deletes ignored files, and that loss
  is issue #155. It advises instead.
- ``branch-sweep --clean`` deletes the merged tier too, printing
  the same report lines, and removes a linked worktree only when it is clean and holds
  no ignored file a removal would lose (:func:`removal_regenerable`).

Ancestry is the only proof either runs, so only a merged branch can ever be deleted
here.
"""

from __future__ import annotations

import logging
import os
import shlex
import stat
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.branch_guard import REASONS_ARGUMENT
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import branch_inventory, branch_keep
from claude_code_hooks_daemon.core.active_wip import (
    ActiveWipError,
    ActiveWipNotLedgered,
    clear_active_wip,
    clear_ledger_on_merge,
    clear_orphaned_ledger_entries,
    read_active_wip,
)
from claude_code_hooks_daemon.core.agent_ownership import ownership_refusal, read_running_holds
from claude_code_hooks_daemon.core.branch_delete_decision import (
    RELEASE_GLOB,
    DeleteDecision,
    Scope,
    decide_deletions,
    detach_for_delete,
    live_heads,
    live_read_run,
    standard_refusals,
    undo_detach_note,
)
from claude_code_hooks_daemon.core.branch_delete_exec import push_leased_deletes
from claude_code_hooks_daemon.core.branch_inventory import BranchRecord, BranchState
from claude_code_hooks_daemon.core.branch_park import (
    ParkRecord,
    clear_park_history,
    clear_park_record,
    read_park_records,
)
from claude_code_hooks_daemon.core.live_agent_work import LiveCheck, default_live_check
from claude_code_hooks_daemon.core.open_pr_keeps import held_for_open_prs
from claude_code_hooks_daemon.core.orphan_remote_refs import (
    OrphanRef,
    delete_orphans,
    find_orphans,
)
from claude_code_hooks_daemon.core.remote_branch_proof import (
    RemoteProof,
    branch_name,
    named_ref_problem,
    prove_remote_merged,
)
from claude_code_hooks_daemon.core.scratch_ttl import TTL_FOLDERS
from claude_code_hooks_daemon.core.worktree_daemon_runtime import is_daemon_runtime
from claude_code_hooks_daemon.daemon.branch_safety import (
    MERGED_TIERS,
    TIER_MERGED,
    BranchClassification,
    DeletionReport,
    classify_branch,
    delete_branches,
    matches_any_glob,
)
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils.cli_command import (
    WHOLE_REAP_DOES,
    daemon_cli_command_for_docs,
    whole_reap_command,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import (
    GIT_COMMAND_ERRORS,
    GIT_TIMED_OUT,
    WorktreeRecord,
    branch_ref,
    git_seconds_allowed,
    parse_worktree_porcelain,
    run_git,
    run_worktree_status,
    worktree_remove_argv,
    worktree_status_seconds_allowed,
)
from claude_code_hooks_daemon.utils.load_scaling import scaled_timeout
from claude_code_hooks_daemon.utils.path_containment import (
    path_is_relative_to,
)
from claude_code_hooks_daemon.utils.regenerable_paths import (
    clone_probe_globs,
    is_loose_untracked_entry,
    is_regenerable,
    lock_regenerated_dirs,
    under_any,
)
from claude_code_hooks_daemon.utils.remote_refs import LazyRemoteRefs

if TYPE_CHECKING:
    from claude_code_hooks_daemon.core.whole_worktree_reap import (
        AutomaticWholeReap,
        WholeOutcome,
    )
    from claude_code_hooks_daemon.core.worktree_side import ClassifiedWorktree, MetaBranch
    from claude_code_hooks_daemon.core.worktree_verdict import WorktreeProof, WorktreeVerdict

logger = logging.getLogger(__name__)

CleanupMode = Literal["act", "advise", "off"]

#: Inventory states ``branch-sweep --clean`` considers: only a branch that is an
#: ancestor of the live default or of an integration line can be proven, and
#: ``classify_branch`` proves its local delete and :func:`prove_remote_merged` its
#: remote one.
CLEAN_STATES = frozenset(
    {
        BranchState.MERGED_DEFAULT,
        BranchState.MERGED_LINE,
    }
)

#: States ``--clean --remote`` considers: the same states as the local half.
REMOTE_CLEAN_STATES = CLEAN_STATES

_UNTRACKED = "untracked"
_REMOTES: Final = "refs/remotes/"

#: Blocking paths listed per skipped worktree before the rest are counted.
BLOCKER_PREVIEW = 10

#: Width of the ``XY `` status prefix in ``git status --porcelain``.
_STATUS_PREFIX = 3


#: Branches (local and remote together) one ``--clean --apply`` batch deletes: one
#: ``git push --delete`` per batch, so an interruption loses at most one.
BULK_BATCH_SIZE: Final = 50


#: Inventory time budget (ms) for ``--clean``: ten minutes, in place of the hook-sized default.
BULK_SWEEP_BUDGET_MS: Final = 600_000


def sweep_clean_command(
    *, remote: bool = False, apply: bool = True, on_remote: Sequence[str] = ()
) -> str:
    """The ``branch-sweep --clean`` invocation, spelled for this install's wrapper.

    ``remote`` adds ``--remote``: name it wherever a listed merged branch has a
    remote copy, so the one command clears that copy too. ``apply`` (the default)
    adds ``--apply``, without which ``--clean`` only previews. ``on_remote`` is the
    settings' ``on_remote_args``.
    """
    flags: tuple[str, ...] = ("--clean", "--remote") if remote else ("--clean",)
    if apply:
        flags = (*flags, "--apply")
    return daemon_cli_command_for_docs("branch-sweep", *flags, *on_remote)


def sweep_clean_line(*, remote: bool, on_remote: Sequence[str] = ()) -> str:
    """The one-step fix line every merged-branch listing carries (Plan 00571 Task 2.3)."""
    return (
        f"Delete every provably merged branch in one step: "
        f"`{sweep_clean_command(remote=remote, on_remote=on_remote)}`"
    )


@dataclass(frozen=True)
class CleanupReport:
    """What a cleanup did, skipped and advises.

    Attributes:
        deleted: Local branches removed.
        removed_worktrees: Linked worktrees removed before their branch.
        skipped: ``"<name>: <reason>"`` for every branch left alone.
        commands: Commands to run by hand (advice, restore lines, remote deletes).
        deleted_remote: Remote branches removed, as ``<remote>/<name>``.
        unmerged_remote: Names the remote proof judged and found to hold unmerged work.
        deleted_orphan_refs: Local remote-tracking refs no configured remote owns,
            removed locally only (full ref names; nothing is pushed).
        remaining: Branches proven for deletion that this run did not delete
            (``<name>``, or ``<remote>/<name>`` for a remote copy).
        stopped: Why a bulk run ended early (interrupt or failed batch), else None.
        next_command: The command to run next: apply after a preview, resume after a stop.
    """

    deleted: tuple[str, ...] = ()
    removed_worktrees: tuple[Path, ...] = ()
    #: For each removed worktree, the proof its removal rested on (tip, changes, untracked set).
    removal_proofs: Mapping[Path, str] = field(default_factory=dict)
    skipped: tuple[str, ...] = ()
    commands: tuple[str, ...] = ()
    deleted_remote: tuple[str, ...] = ()
    unmerged_remote: tuple[str, ...] = ()
    #: Local remote-tracking refs no configured remote owns, removed here only (full names).
    deleted_orphan_refs: tuple[str, ...] = ()
    park_cleared: tuple[str, ...] = ()
    remaining: tuple[str, ...] = ()
    stopped: str | None = None
    next_command: str | None = None


def _never_work(
    config: BranchesConfig, default: str, *, refuse_lines: bool = False
) -> tuple[str, ...]:
    """Names and globs no cleanup may delete (DESIGN.md section 1).

    An integration line is NOT among them unless ``refuse_lines``: a line is judged
    by the proof, which accepts it only once the DEFAULT branch holds every commit.
    """
    lines = config.integration_lines if refuse_lines else []
    # ``release/*`` is kept until merged by the decision, never by name: an older config
    # that still lists it must not turn that rule into a second, permanent one.
    protected = [p for p in config.protected_names if p != RELEASE_GLOB]
    return (*protected, *lines, *config.exempt, default)


def policy_refusal(
    name: str, config: BranchesConfig, default: str, *, refuse_lines: bool = False
) -> str | None:
    """Why policy forbids deleting ``name``, or None when it may be judged.

    ``refuse_lines`` refuses an integration line by name, for a caller that has no
    merged-into-the-default proof to offer (orphan pruning, a merge into a line).
    """
    if matches_any_glob(name, _never_work(config, default, refuse_lines=refuse_lines)):
        return "the default, protected or exempt" + (
            " (or an integration line)" if refuse_lines else ""
        )
    return None


def merge_target_qualifies(target: str | None, config: BranchesConfig, default: str) -> bool:
    """Whether a merge INTO ``target`` earns a cleanup: the default or a line."""
    if target is None:
        return False
    return target == default or matches_any_glob(target, config.integration_lines)


#: ``git show-ref --verify --quiet`` exits with this when the ref is not there.
_REF_ABSENT: Final = 1


def _ref_status(repo: Path, ref: str) -> bool | None:
    """True when ``ref`` exists, False when git says it does not, None when git could not say.

    A timed-out or failed ``show-ref`` is not the answer "absent": a loaded host makes it
    happen, and reading it as absence would report a branch still there as deleted.
    """
    code = run_git(repo, "show-ref", "--verify", "--quiet", ref).returncode
    if code == 0:
        return True
    return False if code == _REF_ABSENT else None


def _ref_exists(repo: Path, ref: str) -> bool:
    return _ref_status(repo, ref) is True


def default_targets(repo: Path, config: BranchesConfig, default: str) -> list[str]:
    """The default branch refs that exist (local, then the remote's): the only proof
    an integration line's own deletion accepts."""
    targets = [default] if _ref_exists(repo, branch_ref(default)) else []
    remote_default = f"refs/remotes/{config.remote}/{default}"
    if _ref_exists(repo, remote_default):
        targets.append(remote_default)
    return targets


def cleanup_targets(repo: Path, config: BranchesConfig, default: str) -> list[str]:
    """The refs a merge into counts as safe, only those that exist.

    The default by bare name (``classify_branch`` qualifies it), the remote's
    default, and every integration-line branch local and remote. A missing ref is
    left out because the ancestry and patch proofs fail on it.
    """
    targets = default_targets(repo, config, default)
    if not config.integration_lines:
        return targets
    remote_prefix = f"refs/remotes/{config.remote}/"
    listing = run_git(repo, "for-each-ref", "--format=%(refname)", "refs/heads", remote_prefix)
    if listing.returncode != 0:
        raise RuntimeError(f"git for-each-ref failed: {listing.stderr.strip()}")
    for ref in listing.stdout.splitlines():
        name = ref.removeprefix("refs/heads/").removeprefix(remote_prefix)
        if ref not in targets and matches_any_glob(name, config.integration_lines):
            targets.append(ref)
    return targets


def validated_proof_target(
    repo: Path, config: BranchesConfig, default: str, requested: str
) -> str | None:
    """The full ref ``requested`` names, if it may prove a deletion safe, else ``None``.

    The proof target is the config's, never the caller's: a caller that may name any
    ref (its own tip, a sha, a sibling holding it) chooses its own proof. Only the
    default and the declared integration lines (local or remote) qualify. A line with
    no local branch may be named without its remote (GitHub #1083).
    """
    allowed = {
        ref if ref.startswith("refs/") else branch_ref(ref)
        for ref in cleanup_targets(repo, config, default)
    }
    candidates = (
        [requested]
        if requested.startswith("refs/")
        else [
            branch_ref(requested),
            f"refs/remotes/{requested}",
            f"refs/remotes/{config.remote}/{requested}",
        ]
    )
    return next((ref for ref in candidates if ref in allowed), None)


def linked_worktree_classified(repo: Path) -> dict[str, ClassifiedWorktree]:
    """Branch name to classified record for every LINKED worktree (never the main one).

    The listing is classified once here (Plan 00646): a worktree made on the other
    side of a shared checkout has a recorded path that looks missing from this one.

    Raises:
        RuntimeError: If git cannot list worktrees or name the common git dir.
    """
    # Loaded when a sweep acts, not when a handler is registered (startup budget).
    from claude_code_hooks_daemon.core.worktree_side import classify_listing, read_common_git_dir

    listing = run_git(repo, "worktree", "list", "--porcelain")
    if listing.returncode != 0:
        raise RuntimeError(f"git worktree list failed: {listing.stderr.strip()}")
    common = read_common_git_dir(repo, run_git)
    if common is None:
        raise RuntimeError(f"git could not name the common git dir of {repo}")
    classified = classify_listing(parse_worktree_porcelain(listing.stdout), common)[1:]
    return {c.record.branch: c for c in classified if c.record.branch is not None}


def linked_worktree_records(repo: Path) -> dict[str, WorktreeRecord]:
    """Branch name to porcelain record for every LINKED worktree (never the main one)."""
    return {name: c.record for name, c in linked_worktree_classified(repo).items()}


def other_side_skips(classified: Mapping[str, ClassifiedWorktree]) -> dict[str, str]:
    """``branch -> reason`` for each worktree this side must not remove or judge.

    A ``foreign-side`` (or ``unverifiable``) worktree is skipped by ``--clean``
    rather than handed to git's own removal, which would refuse it.
    """
    from claude_code_hooks_daemon.core.worktree_side import other_side_note

    skips: dict[str, str] = {}
    for name, item in classified.items():
        note = other_side_note(item.side, item.record.path)
        if note is not None:
            skips[name] = (
                f"worktree {item.record.path}: {note} (not removed from here; "
                "the branch is kept with it)"
            )
    return skips


def linked_worktrees(repo: Path) -> dict[str, Path]:
    """Branch name to path for every LINKED worktree (never the main one)."""
    return {name: record.path for name, record in linked_worktree_records(repo).items()}


def _expand(root: Path, entry: str) -> list[str]:
    """Open a collapsed ``untracked/`` entry one level, so its stores can be told apart.

    ``ls-files --directory`` reports a WHOLLY ignored directory as one entry. For
    ``untracked/`` that hides the regenerable stores among the scratch notes, so
    its children are listed and judged one by one. Any other entry is as given.
    """
    if entry != f"{_UNTRACKED}/":
        return [_judged_form(root, entry)]
    children = sorted((root / _UNTRACKED).iterdir(), key=lambda child: child.name)
    return [_judged_form(root, f"{entry}{c.name}") for c in children]


def _judged_form(root: Path, entry: str) -> str:
    """``entry`` with a trailing ``/`` when it is a directory or a symlink.

    A symlink is judged as the directory it names: a removal deletes only the
    link, so a symlinked store (``untracked/lsp-venv``) matches its ``store/``
    glob whether or not its target is still there.
    """
    bare = entry.rstrip("/")
    target = root / bare
    if entry.endswith("/") or target.is_symlink() or target.is_dir():
        return f"{bare}/"
    return bare


def _holds_nothing(root: Path, entry: str) -> bool:
    """Whether ``entry`` is a real directory with no file anywhere beneath it.

    Removing such a directory loses nothing, so it is never a blocker. A
    symlink is not walked, and anything unreadable counts as holding something.
    """
    return entry.endswith("/") and _empty_tree(root / entry.rstrip("/"))


def _only_main_links(root: Path, entry: str, main: Path | None) -> bool:
    """Whether ``entry`` is a directory holding only directories and links into the main checkout.

    A ``worktree_create`` symlink-mode seed points at the main checkout's own
    file, so unlinking it loses nothing. A link counts only when it resolves to
    an existing path inside ``main`` and outside the worktree being removed;
    a dangling link, a link elsewhere and any real file all keep the entry a blocker.
    """
    if main is None or not entry.endswith("/"):
        return False
    return _links_only_tree(root / entry.rstrip("/"), main.resolve(), root.resolve())


def _links_only_tree(path: Path, main: Path, worktree: Path) -> bool:
    """A real directory whose subtree holds only directories and main-checkout links."""
    if path.is_symlink():
        resolved = path.resolve()
        return (
            resolved.exists()
            and path_is_relative_to(resolved, main)
            and not path_is_relative_to(resolved, worktree)
        )
    if not path.is_dir():
        return False
    try:
        children = list(path.iterdir())
    except OSError:
        return False
    return all(_links_only_tree(child, main, worktree) for child in children)


def _empty_tree(path: Path) -> bool:
    """A real directory whose subtree holds only directories (an unreadable one does not)."""
    if path.is_symlink() or not path.is_dir():
        return False
    try:
        children = list(path.iterdir())
    except OSError:
        return False
    return all(_empty_tree(child) for child in children)


def _lock_regenerated(path: Path) -> tuple[str, ...]:
    """Directories the worktree's committed manifest + lock pairs let a manager rebuild.

    Judged from the tree at HEAD, so only a pair that is actually committed counts.
    A git failure yields none: nothing is then called regenerable.
    """
    listing = run_git(path, "ls-tree", "-r", "--name-only", "-z", "HEAD")
    if listing.returncode != 0:
        return ()

    def read_committed(name: str) -> str | None:
        shown = run_git(path, "show", f"HEAD:{name}")
        return shown.stdout if shown.returncode == 0 else None

    rebuilt = lock_regenerated_dirs([p for p in listing.stdout.split("\0") if p], read_committed)
    probes = clone_probe_globs()
    return tuple(d for d in rebuilt if not _holds_git_clone(path / d, probes))


def _holds_git_clone(directory: Path, extra_probes: Sequence[str] = ()) -> bool:
    """Whether ``<directory>/.git``, ``<dir>/*/.git`` or ``<dir>/*/*/.git`` exists.

    A package manager can install a dependency as a real clone (``--prefer-source``),
    and commits made inside it exist nowhere else, so such a directory is work.
    Only those paths are statted, never every file, because this runs on the
    destructive-git guard path over directories that can hold thousands of packages.
    ``extra_probes`` are the package manager's own globs (relative to ``directory``)
    for clones it leaves deeper than that, each a fixed-depth pattern.
    A directory that is not there (an uninstalled ``vendor/``) holds nothing.
    """
    if not directory.is_dir():
        return False
    if os.path.lexists(directory / ".git"):
        return True
    if any(next(directory.glob(probe), None) is not None for probe in extra_probes):
        return True
    return any(
        os.path.lexists(Path(grandchild) / ".git")
        for child in _subdirectories(directory)
        for grandchild in (child, *_subdirectories(Path(child)))
    )


def _subdirectories(directory: Path) -> list[str]:
    """Paths of the real (non-symlink) subdirectories of ``directory``; none when unreadable."""
    try:
        with os.scandir(directory) as entries:
            return [e.path for e in entries if e.is_dir(follow_symlinks=False)]
    except OSError as exc:
        log_and_continue(
            logger, exc, reason="an unreadable directory is searched no further for a clone"
        )
        return []


#: The shape of :func:`worktree_blockers`, for a caller that takes it as a seam.
WorktreeBlockersFn = Callable[[Path, Sequence[str]], tuple[str, ...]]


def removal_regenerable() -> tuple[str, ...]:
    """The ignored output a removal of a worktree may delete unasked: none (Plan 00665 O10).

    Every automatic worktree removal judges the worktree's content against this list,
    never against ``branches.cleanup_after_merge.regenerable``, whose wide list covers
    reports and evidence a merged worktree may hold the only copy of. The list is empty:
    an environment or cache directory can hold a nested git repository with unpushed
    commits, so every ignored or untracked path keeps the worktree, except one that holds
    nothing, one that only links to the main checkout, and the daemon's own generated
    environment (see :func:`worktree_blockers`). The wide list may still be shown as
    advice; it must never gate a removal.
    """
    return ()


def removal_blockers(path: Path) -> tuple[str, ...]:
    """Paths an automatic removal of the worktree at ``path`` would lose (the O10 gate)."""
    return worktree_blockers(path, removal_regenerable())


def worktree_verdict_of(path: Path, regenerable: Sequence[str]) -> WorktreeVerdict:
    """The verdict on a worktree whose branch the sweep has already proven merged.

    The merge proof, ownership and keeps are the sweep's own; what is left to read is
    the worktree's content (:func:`worktree_blockers`), judged by the same
    :func:`judge_worktree` the reaper uses.
    """
    from claude_code_hooks_daemon.core.worktree_verdict import WorktreeFacts, judge_worktree

    return judge_worktree(
        WorktreeFacts(
            name=path.name,
            problems=(),
            problems_text="",
            blockers=lambda: worktree_blockers(path, regenerable),
            describe_blockers=lambda found: blockers_line(path, found),
            unstarted=lambda: None,
            unpushed=lambda: False,
        )
    )


def loose_untracked_blockers(path: Path, regenerable: Sequence[str]) -> tuple[str, ...]:
    """The kept ignored entries of ``path`` that are files or directories directly in ``untracked/``.

    A directory keeps its trailing ``/``.
    """
    _, ignored = worktree_blocker_groups(path, regenerable)
    return tuple(entry for entry in ignored if is_loose_untracked_entry(entry))


#: The git reads of a worktree check whose timeout is a check failure, not a path.
_CHECKED_READS: Final = ("status", "ls-files")


def _timed_out_mark(read: str) -> str:
    """Opens the blocker of ``read`` (a git subcommand) that could not finish."""
    return f"<git {read} timed out"


_TIMED_OUT_MARKS: Final = tuple(_timed_out_mark(read) for read in _CHECKED_READS)


def check_timed_out_blocker(read: str, path: Path, seconds: float) -> str:
    """The blocker for a git ``read`` of ``path`` that timed out (GitHub #405).

    Fails closed (an unread tree may hold work) and names the ways through: the read
    by hand, or the daemon's own CLI, which runs under no hook deadline and so waits
    the full retry limit (``seconds`` is what THIS check was allowed, which a hook
    deadline cuts short).
    """
    sweep = daemon_cli_command_for_docs("branch-sweep", "--clean", "--apply")
    reap = daemon_cli_command_for_docs("worktree-reap", "--reap")
    by_hand = "status --porcelain" if read == "status" else "ls-files --others --ignored"
    # Only the status has the longer retry limit; the listing just has no hook deadline.
    waits = (
        f"wait up to {Timeout.GIT_WORKTREE_STATUS_RETRY} s for the status"
        if read == "status"
        else "run"
    )
    return (
        f"{_timed_out_mark(read)} after {round(seconds):g} s, so the worktree could not be "
        f"checked: run `git -C {path} {by_hand}` yourself and retry, or run `{sweep}` "
        f"(or `{reap}`), which {waits} outside a hook deadline>"
    )


#: Opens the blocker of a git read that failed outright.
_FAILED_MARK: Final[str] = "<git "


def split_check_failures(blockers: Sequence[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """``(paths, failures)``: the real lost paths apart from timed-out checks."""
    failures = tuple(b for b in blockers if b.startswith(_TIMED_OUT_MARKS))
    paths = tuple(b for b in blockers if not b.startswith(_TIMED_OUT_MARKS))
    return paths, failures


def worktree_blockers(path: Path, regenerable: Sequence[str]) -> tuple[str, ...]:
    """Paths a removal of the worktree at ``path`` would lose.

    Modified and untracked files (git refuses those anyway) and every ignored
    entry outside the ``regenerable`` globs. A git failure is itself a blocker:
    an unread tree is never called clean.
    """
    dirty, ignored = worktree_blocker_groups(path, regenerable)
    return (*dirty, *ignored)


def worktree_blocker_groups(
    path: Path,
    regenerable: Sequence[str],
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The ``(dirty, ignored)`` split of :func:`worktree_blockers`.

    ``ignored`` are the kept ignored entries (scratch and the like), which the
    agent may delete itself; ``dirty`` also carries a git failure, which no
    delete can clear. A caller inside a hook deadline wraps this in
    :func:`git_deadline`: every git call here is then cut by what remains of it.
    """
    allowed = worktree_status_seconds_allowed()
    status = run_worktree_status(run_git, path)
    if status.returncode == GIT_TIMED_OUT:
        return ((check_timed_out_blocker("status", path, allowed),), ())
    if status.returncode != 0:
        return ((f"<git status failed: {status.stderr.strip()}>",), ())
    dirty = [line[_STATUS_PREFIX:] for line in status.stdout.splitlines() if line]
    # A large tree under load needs longer than the short metadata bound (N922); a
    # timeout is still a check failure that keeps the worktree, never a removal.
    listing_allowed = git_seconds_allowed(
        scaled_timeout(float(Timeout.GIT_CONTEXT), float(Timeout.GIT_WORKTREE_LISTING_MAX))
    )
    ignored = run_git(
        path,
        "ls-files",
        "--others",
        "--ignored",
        "--exclude-standard",
        "--directory",
        timeout=listing_allowed,
    )
    if ignored.returncode == GIT_TIMED_OUT:
        # A listing that could not finish says nothing about the tree: a check failure
        # (the removal is refused), never a path the removal would lose (GitHub #405).
        return ((*dirty, check_timed_out_blocker("ls-files", path, listing_allowed)), ())
    if ignored.returncode != 0:
        return ((*dirty, f"<git ls-files failed: {ignored.stderr.strip()}>"), ())
    entries = [e for line in ignored.stdout.splitlines() if line for e in _expand(path, line)]
    main = _main_checkout(path)
    # The gate's own regenerable list is empty (see removal_regenerable). Only the daemon
    # runtime files ruling B names, in a self-install worktree, pass (GitHub #1006); every
    # other runtime store stays a blocker like any other ignored path.
    undecided = [
        entry
        for entry in entries
        if not _only_main_links(path, entry, main)
        and not is_regenerable(entry, regenerable)
        and not _holds_nothing(path, entry)
        and not _is_generated_daemon_env(path, entry)
        and not is_daemon_runtime(path, entry)
    ]
    # Only a directory can be a package manager's output, so the committed tree is read
    # for the lock pairs only when one is still undecided. An empty list declares nothing
    # regenerable, so the lock pairs are not consulted either.
    has_directory = any(e.endswith("/") for e in undecided)
    rebuilt = _lock_regenerated(path) if regenerable and has_directory else ()
    kept = [entry for entry in undecided if not under_any(entry, rebuilt)]
    return tuple(dirty), tuple(_judge_seeded_copies(path, kept))


def _main_checkout(path: Path) -> Path | None:
    """The main checkout of the repository ``path`` belongs to, or None if not found."""
    common = run_git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common.returncode != 0:
        return None
    git_dir = Path(common.stdout.strip())
    return git_dir.parent if git_dir.name == ".git" else None


def _source_resolves_into(source: Path, worktree: Path) -> bool:
    """Whether ``source`` reaches the worktree being removed through a symlink.

    A parent directory of the seed in the main checkout can be a link into the
    worktree; the "source" is then the copy itself and would compare identical
    to it while holding the only copy of the work.
    """
    return path_is_relative_to(source.resolve(), worktree.resolve())


def _judge_seeded_copies(path: Path, entries: Sequence[str]) -> list[str]:
    """Drop the copy-mode seeded entries that still equal their source in the main checkout.

    The seed list is the one ``worktree_create`` is configured with, read from
    the main checkout. A copy cannot be lost while its source holds the same
    bytes. One that differs, or whose source is gone, stays a blocker and is
    named as differing from its source. Every other entry passes through.
    """
    # Imported here: the install package imports core, so a module-level import cycles.
    from claude_code_hooks_daemon.core.worktree_seed import SEED_MODE_COPY
    from claude_code_hooks_daemon.install.worktree_seed_report import configured_seed_entries
    from claude_code_hooks_daemon.utils.worktree_seeding import seed_copy_is_identical

    main = _main_checkout(path)
    if main is None or not entries:
        return list(entries)
    seeds = [
        seed.path.strip("/")
        for seed in configured_seed_entries(main)
        if seed.mode == SEED_MODE_COPY
    ]
    judged: list[str] = []
    for entry in entries:
        relative = entry.rstrip("/")
        covered = any(relative == seed or relative.startswith(f"{seed}/") for seed in seeds)
        if not covered:
            judged.append(entry)
        elif _source_resolves_into(main / relative, path) or not seed_copy_is_identical(
            main / relative, path / relative
        ):
            judged.append(f"{entry} (differs from its source in the main checkout)")
    return judged


#: The daemon env file every worktree gets from `scripts/setup_worktree.sh`.
_DAEMON_ENV_ENTRY: Final = ".claude/hooks-daemon.env"

#: The one assignment the installer's template writes; checkout-agnostic, so a
#: worktree's copy is regenerated identically by the next setup.
_GENERATED_DAEMON_ENV_LINE: Final = 'HOOKS_DAEMON_ROOT_DIR="$PROJECT_PATH"'


def _is_generated_daemon_env(path: Path, entry: str) -> bool:
    """True when ``entry`` is the daemon env file exactly as the installer writes it.

    Comments, blank lines and the single checkout-agnostic assignment, nothing
    else. Any other line is a hand edit the removal would lose, so it blocks;
    an unreadable file blocks too, and so does one the project protects (its
    bytes are never read, so it cannot be judged regenerable).
    """
    if entry != _DAEMON_ENV_ENTRY:
        return False
    if sfm.path_is_protected(str(path / entry), sfm.resolve_configured_patterns()):
        return False
    try:
        text = (path / entry).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"branch_cleanup: {entry} in {path} is unreadable, so it is kept as a "
            "blocker; an unread file is never called regenerable",
        )
        return False
    lines = [line.strip() for line in text.splitlines()]
    settings = [line for line in lines if line and not line.startswith("#")]
    return settings == [_GENERATED_DAEMON_ENV_LINE]


def preview_paths(paths: Sequence[str]) -> str:
    """The first ``BLOCKER_PREVIEW`` of ``paths``, then how many more there are."""
    shown = ", ".join(paths[:BLOCKER_PREVIEW])
    rest = len(paths) - BLOCKER_PREVIEW
    return f"{shown} and {rest} more" if rest > 0 else shown


def remote_delete_advice(
    repo: Path, config: BranchesConfig, default: str, name: str, *, prove: bool = True
) -> str | None:
    """What to tell a person about the remote copy of ``name``, when the remote holds one.

    The runnable line is the leased route (``delete-branch --remote-only``, which holds
    a lease on the proven tip and reports one line), and only when the
    remote-delete guard's own proof (:func:`prove_remote_merged`) accepts the branch.
    Otherwise owner-only wording, which is advice and not a command.

    ``prove=False`` is for a hook path, where the proof's ``ls-remote`` and history
    walks are too slow and need the network: the line is then owner-only wording that
    points at the sweep, which does prove and delete. The guard is not involved.
    """
    remote = config.remote
    if not _ref_exists(repo, f"refs/remotes/{remote}/{name}"):
        return None
    problem = named_ref_problem(remote, name, default, config)
    if problem is None and not prove:
        command = sweep_clean_command(remote=True, on_remote=config.on_remote_args)
        problem = f"run `{command}` to prove and delete it"
    elif problem is None:
        proof = prove_remote_merged(repo, remote, [name], default, config)
        problem = proof.problems.get(name)
        if problem is None and name in proof.tips:
            line = _line_name(remote, proof.holders.get(name), default)
            needed = held_for_open_prs(repo, remote, default, {name: line}).get(name)
            if needed is not None:
                return f"{remote}/{name} stays: {needed}"
            return daemon_cli_command_for_docs(
                "delete-branch", "--remote-only", *config.on_remote_args, shlex.quote(name)
            )
        problem = problem or "the proof did not accept it"
    return (
        f"remote delete of {remote}/{name} is not proven: {problem}; "
        f"`{daemon_cli_command_for_docs('branch-reject', 'request', shlex.quote(name), '--remote-only', *config.on_remote_args, REASONS_ARGUMENT)}` "
        "sends it for an independent reviewer's verdict"
    )


def _classify(
    repo: Path,
    name: str,
    targets: Sequence[str],
    never_work: Sequence[str],
    *,
    lines: Sequence[str] = (),
    line_targets: Sequence[str] | None = None,
    ignore_worktree: bool = False,
    content_tier: bool = False,
    meta_branch: MetaBranch | None = None,
) -> BranchClassification:
    """``classify_branch`` for cleanup; ``content_tier`` is True only from ``--clean``.

    ``meta_branch`` is resolved once by a caller classifying many branches.
    """
    return classify_branch(
        repo,
        name,
        protected_names=never_work,
        targets=targets,
        ignore_worktree=ignore_worktree,
        content_tier=content_tier,
        line_names=lines,
        line_targets=line_targets,
        meta_branch=meta_branch,
    )


def _park_snapshot(repo: Path, names: Sequence[str]) -> dict[str, ParkRecord]:
    """The park records of ``names`` as they stand now.

    Taken BEFORE a delete: deleting a branch takes its ``branch.<name>.*`` config
    with it, so the record can no longer be read afterwards to say what was cleared.
    """
    records = read_park_records(repo)
    return {name: records[name] for name in names if name in records}


def _clear_parks(
    repo: Path, names: Sequence[str], before: Mapping[str, ParkRecord] | None = None
) -> tuple[str, ...]:
    """Clear the park record of each merged branch; ``"<name>: <reason>"`` for each cleared.

    A merge ends a park, so the record goes with it and the report says so.
    ``before`` names a record read before a delete took the branch's config with it.
    """
    cleared: list[str] = []
    for name in names:
        record = clear_park_record(repo, name) or (before or {}).get(name)
        # A merge is the one end of the park clock: the work is done (Plan 00637 D9).
        clear_park_history(repo, name)
        if record is not None:
            cleared.append(f"{name}: {record.reason}")
    return tuple(cleared)


_SCRATCH_ROOT: Final = Path("untracked") / "scratch"


def holds_scratch(worktree: Path) -> bool:
    """True when ``<worktree>/untracked/scratch`` is a real directory with a child.

    One ``lstat`` and one ``scandir`` stopped at its first entry: no walk, no
    classification, no git. A link or a non-directory is not a scratch root.
    Any other failure to read it answers True, so the caller points at the
    human route rather than at a removal that could lose notes.
    """
    scratch = worktree / _SCRATCH_ROOT
    try:
        mode = os.lstat(scratch).st_mode
    except FileNotFoundError:
        return False
    except OSError as exc:
        log_and_continue(logger, exc, reason="an unreadable scratch root is treated as held")
        return True
    if not stat.S_ISDIR(mode):
        return False
    try:
        with os.scandir(scratch) as entries:
            return next(iter(entries), None) is not None
    except OSError as exc:
        log_and_continue(logger, exc, reason="an unreadable scratch root is treated as held")
        return True


def _held_worktree_advice(name: str, held_by: Path) -> tuple[str, list[str]]:
    """The skip line and commands for a merged branch checked out in ``held_by``.

    With scratch in the worktree the bare ``git worktree remove`` is not
    printed: it would lose the notes and the guard denies it. Only ``worktree-reap
    --reap --whole`` moves the entries out and then removes the worktree.
    """
    where = f"{name}: checked out in the worktree {held_by}"
    if not holds_scratch(held_by):
        return where, [f"git worktree remove {shlex.quote(str(held_by))}"]
    return (
        f"{where}, which holds scratch (untracked/scratch/) a removal would lose; "
        f"`worktree-reap --reap --whole` {WHOLE_REAP_DOES}; run the command below",
        [whole_reap_command(held_by.name)],
    )


def cleanup_after_merge(
    repo: Path,
    names: Sequence[str],
    *,
    config: BranchesConfig,
    target: str,
    mode: CleanupMode,
    default: str | None = None,
    live_check: LiveCheck | None = None,
) -> CleanupReport:
    """Delete (``act``) or advise deleting the branches just merged into ``target``.

    A branch an agent is working in (``live_check``, :mod:`live_agent_work`) is skipped
    with that reason, in either mode.

    Only the merged tiers are deleted: one report line is printed. A worktree holding the
    branch is only ever advised.

    ``default`` is the resolved default branch. It is never deleted, even when
    ``target`` is an integration line; it falls back to ``target`` when not given.
    """
    if mode == "off":
        return CleanupReport()
    # A merge into an integration line proves nothing about another line: lines are
    # refused by name unless the target is the default branch itself.
    refuse_lines = matches_any_glob(target, config.integration_lines)
    protected_default = default or target
    never_work = (*_never_work(config, protected_default, refuse_lines=refuse_lines), target)
    targets = [target]
    lines: Sequence[str] = () if refuse_lines else config.integration_lines
    classified_worktrees = linked_worktree_classified(repo)
    worktrees = {name: c.record.path for name, c in classified_worktrees.items()}
    other_side = other_side_skips(classified_worktrees)
    deleted: list[str] = []
    skipped: list[str] = []
    commands: list[str] = []
    park_cleared: list[str] = []

    def delete_command(name: str) -> str:
        return daemon_cli_command_for_docs(
            "delete-branch", shlex.quote(name), "--protected-ref", shlex.quote(target)
        )

    from claude_code_hooks_daemon.core.worktree_side import resolve_meta_branch

    meta_branch = resolve_meta_branch(repo)
    check = live_check or default_live_check(repo, config, untracked=get_untracked_dir(repo))
    for name in names:
        refusal = policy_refusal(name, config, protected_default, refuse_lines=refuse_lines)
        if refusal is not None:
            skipped.append(f"{name}: {refusal}")
            continue
        if name in other_side:
            skipped.append(f"{name}: {other_side[name]}")
            continue
        held_by = worktrees.get(name)
        # No worktree is passed: a held branch is only ever advised here, never removed,
        # so the question is whether the BRANCH is a live agent's.
        if (why := check(name, None)) is not None:
            skipped.append(f"{name}: {why}")
            continue
        verdict = _classify(
            repo,
            name,
            targets,
            never_work,
            lines=lines,
            line_targets=targets,
            ignore_worktree=held_by is not None,
            meta_branch=meta_branch,
        )
        if verdict.refusal is not None:
            skipped.append(f"{name}: {verdict.detail}")
            continue
        if verdict.tier not in MERGED_TIERS:
            skipped.append(f"{name}: {verdict.detail}")
            continue
        if held_by is not None:
            park_cleared += _clear_parks(repo, [name])
            line, removal = _held_worktree_advice(name, held_by)
            skipped.append(line)
            commands += [*removal, delete_command(name)]
        elif mode == "advise":
            park_cleared += _clear_parks(repo, [name])
            commands.append(delete_command(name))
        else:
            commands += clear_merged_ledger_entries(repo, config, [name], default=protected_default)
            decision = decide_local_batch(
                repo,
                config,
                protected_default,
                [name],
                live=None,
                refusals=standard_refusals(repo, remote=config.remote),
                live_check=_never_live,
            )[name]
            if not decision.allowed or decision.checkout is not None:
                why = decision.refusal or f"checked out in {decision.checkout}"
                skipped.append(_skip_line(name, why))
                continue
            before = _park_snapshot(repo, [name])
            report = delete_decided(repo, config, protected_default, [decision])
            if name not in report.deleted:
                skipped += [f"{name}: {blocker}" for blocker in report.blockers]
                continue
            park_cleared += _clear_parks(repo, [name], before)
            deleted.append(name)
            commands += report.report_lines
            commands += [n for n in (clear_release_ledger(repo, config, name),) if n]
        remote = remote_delete_advice(repo, config, protected_default, name, prove=False)
        if remote is not None:
            commands.append(remote)
    return CleanupReport(
        deleted=tuple(deleted),
        skipped=tuple(skipped),
        commands=tuple(dict.fromkeys(commands)),
        park_cleared=tuple(park_cleared),
    )


def _never_live(_branch: str, _tree: Path | None) -> str | None:
    """A live check that finds nothing: for a caller that does not act on a checkout."""
    return None


def decide_local_batch(
    repo: Path,
    config: BranchesConfig,
    default: str,
    names: Sequence[str],
    *,
    live: Mapping[str, str] | None,
    refusals: Sequence[Callable[[str], str | None]],
    live_check: LiveCheck | None = None,
) -> dict[str, DeleteDecision]:
    """The one local delete decision over ``names``, made over the set that will be deleted.

    The batch is the set to delete, not every branch asked about: a branch that cannot be
    proven is not deleted, so it may hold another. A branch the whole listing could not
    prove is first judged alone, and the final decision is made over exactly the
    branches that passed, so none of them vouches for another.
    """
    if not names:
        return {}

    def decide(batch: Sequence[str]) -> dict[str, DeleteDecision]:
        return decide_deletions(
            repo,
            config,
            default,
            batch,
            scope=Scope.LOCAL,
            live_tips=live,
            live_check=live_check,
            refusals=refusals,
        )

    first = decide(names)
    batch = {name for name, verdict in first.items() if verdict.allowed}
    batch.update(
        name for name, verdict in first.items() if verdict.unproven and decide([name])[name].allowed
    )
    final = decide(sorted(batch)) if batch else {}
    return {**first, **final}


def _skip_line(name: str, why: str) -> str:
    """``<name>: <why>``, without naming the branch twice when the reason already does."""
    return why if why.startswith(f"{name}:") or why.startswith(f"{name} ") else f"{name}: {why}"


def clear_release_ledger(repo: Path, config: BranchesConfig, name: str) -> str | None:
    """Clear the active-wip entry of a deleted ``release/*`` branch; the failure note, or None.

    The entry names a branch that is gone, so it is released with it. A ledger that
    cannot be read or written is logged and returned for the report; it never blocks
    the delete (already done) and never pretends the entry was cleared. None means there
    is nothing to report: not a release branch, no entry to clear (logged), or cleared and
    pushed; every caller appends the note only when it is not None.
    """
    if not matches_any_glob(name, [RELEASE_GLOB]):
        return None
    try:
        written = clear_active_wip(repo, name, "branch-cleanup", remote=config.remote)
    except ActiveWipNotLedgered as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"{name} has no active-wip entry, so there is nothing to clear for it",
        )
        return None
    except ActiveWipError as exc:
        logger.warning("branch cleanup: the active-wip entry of %s was not cleared: %s", name, exc)
        return f"{name} was deleted but its active-wip ledger entry was not cleared: {exc}"
    if written.pushed:
        return None
    logger.warning("branch cleanup: the active-wip clear of %s was not pushed", name)
    return (
        f"{name} was deleted but the clearing of its active-wip ledger entry was not pushed: "
        f"{written.push_error}; retry with `{written.retry_command}`"
    )


def clear_merged_ledger_entries(
    repo: Path,
    config: BranchesConfig,
    names: Sequence[str],
    *,
    default: str | None = None,
) -> list[str]:
    """Release the ledger entry of each of ``names`` that the default holds; the problem notes.

    A ledgered branch is never a delete candidate, so every cleanup route calls this
    BEFORE it judges a branch: a branch merged into the default is no longer held open,
    and an unmerged one stays ledgered. The proof is ancestry into the remote's default;
    a repository with no remote at all is judged against its local ``default``. The
    ledger is read once for the whole batch. A ledger that cannot be read or written is
    reported, never raised: the delete route that follows fails closed on it anyway.
    """
    # Entries whose live remote tip the default holds clear themselves on every route, so
    # they stop charging the cap. Under ``auto`` the default is the live remote HEAD, read in
    # the same live read as the proof: the caller's ``default`` may come from a tracking HEAD
    # that is stale, so only a repository with no remote uses it (below).
    orphans = clear_orphaned_ledger_entries(repo, remote=config.remote, default=config.default)
    if not names:
        return list(orphans.problems)
    reading = read_active_wip(repo, remote=config.remote)
    if reading.ledger_unavailable:
        return [f"the active-wip ledger is unavailable ({reading.error}); no entry was cleared"]
    ledgered = {entry.branch for entry in reading.entries}
    held = [name for name in names if name in ledgered]
    if not held:
        return list(orphans.problems)
    remotes = run_git(repo, "remote", timeout=Timeout.GIT_CONTEXT)
    local_default = f"refs/heads/{default}" if default and not remotes.stdout.strip() else None
    report = clear_ledger_on_merge(repo, held, remote=config.remote, default_ref=local_default)
    return [*orphans.problems, *report.problems]


def delete_decided(
    repo: Path, config: BranchesConfig, default: str, decisions: Sequence[DeleteDecision]
) -> DeletionReport:
    """Delete the branches ``decisions`` allow, the proof being each decision's own holder.

    The delete engine re-reads every tip against that holder, so a branch that moved since
    the decision stays. Nothing else may delete a local branch from a cleanup route.
    """
    holders = sorted(
        {
            f"{_REMOTES}{config.remote}/{d.holder}"
            for d in decisions
            if d.holder and d.proof != "superseded"
        }
    )
    return delete_branches(
        repo,
        [d.name for d in decisions],
        protected_names=_never_work(config, default),
        targets=holders or None,
        content_tier=False,
        skip_refused=True,
        remote=config.remote,
    )


def delete_if_merged(
    repo: Path,
    name: str,
    *,
    config: BranchesConfig,
    default: str,
    probe_timeout: float = Timeout.GIT_CONTEXT,
) -> CleanupReport:
    """Delete ``name`` when the one delete decision allows it.

    The WorktreeRemove cleanup (DESIGN.md section 8): the branch goes when its tip is an
    ancestor of the remote default, or of a live, up-to-date remote branch; the default,
    protected and exempt names, integration lines, ``release/*``, an active-wip branch
    and one checked out anywhere stay (one report line is printed). Anything else is
    left for ``branch-sweep --clean``. ``probe_timeout`` bounds the live read of the remote.
    """
    ledger_notes = clear_merged_ledger_entries(repo, config, [name], default=default)
    decision = decide_local_batch(
        repo,
        config,
        default,
        [name],
        live=live_heads(repo, config.remote, timeout=probe_timeout),
        refusals=standard_refusals(repo, remote=config.remote),
        live_check=_never_live,
    )[name]
    if not decision.allowed:
        why = (
            f"not merged; left for {sweep_clean_command()}"
            if decision.unproven
            else decision.refusal or "the delete decision refused it"
        )
        return CleanupReport(skipped=(_skip_line(name, why),), commands=tuple(ledger_notes))
    if decision.checkout is not None:
        return CleanupReport(
            skipped=(f"{name}: checked out in {decision.checkout}; its worktree keeps it",),
            commands=tuple(ledger_notes),
        )
    before = _park_snapshot(repo, [name])
    report = delete_decided(repo, config, default, [decision])
    if name not in report.deleted:
        return CleanupReport(
            skipped=tuple(f"{name}: {b}" for b in report.blockers), commands=tuple(ledger_notes)
        )
    park_cleared = _clear_parks(repo, [name], before)
    commands = [*ledger_notes, *report.report_lines]
    commands += [note for note in (clear_release_ledger(repo, config, name),) if note]
    remote = remote_delete_advice(repo, config, default, name, prove=False)
    if remote is not None:
        commands.append(remote)
    return CleanupReport(deleted=(name,), commands=tuple(commands), park_cleared=park_cleared)


def _line_name(remote: str, holder: str | None, default: str) -> str:
    """The branch name of a proof's holder (``<remote>/<line>`` read as ``<line>``)."""
    if holder is None:
        return default
    return holder.removeprefix(f"{remote}/")


def _proof_words(evidence: str | None, holder: str) -> str:
    """How a dry-run line states its proof against ``holder``, the line that proved it.

    Evidence other than :data:`TIER_MERGED` is a sentence that names its holders itself.
    """
    if evidence is None or evidence == TIER_MERGED:
        return f"proven merged into {holder}"
    return f"proven: {evidence}"


def whole_way_out(held_by: Path) -> str:
    """The route for a worktree whose leftovers hold no work, for every line that keeps one."""
    return (
        "if the work is done and they are ignored files (caches, build output, scratch), files "
        "a live branch holds unchanged at the same path, or what the daemon generates, "
        f"`{whole_reap_command(held_by.name)}` removes it whole"
    )


def _with_scratch_entries(held_by: Path, path: str) -> str:
    """``path``, and for the scratch root the entries in it, which git lists as one path.

    The entries of a time-limit folder are named with it (``ttl-24h/<entry>``). A folder that
    cannot be read is named alone: the line reports, it decides nothing.
    """
    if Path(path) != _SCRATCH_ROOT:
        return path
    names: list[str] = []
    try:
        for entry in sorted((held_by / _SCRATCH_ROOT).iterdir()):
            if entry.name in TTL_FOLDERS and entry.is_dir():
                names += [f"{entry.name}/{child.name}" for child in sorted(entry.iterdir())]
            else:
                names.append(entry.name)
    except OSError as exc:
        log_and_continue(logger, exc, reason="the scratch entries of a kept worktree go unnamed")
    return f"{path} ({preview_paths(names)})" if names else path


def blockers_line(held_by: Path, blockers: Sequence[str], *, way_out: bool = True) -> str:
    """Why a worktree is not removed: the paths a removal would lose, and the way out.

    The way out is named only when every check could be read: the whole reap refuses an
    unread tree too. ``way_out=False`` leaves it out, for a worktree that reap has refused.
    """
    paths, failures = split_check_failures(blockers)
    parts = []
    if paths:
        parts.append(
            f"the worktree {held_by} holds {len(paths)} path(s) a removal "
            f"would lose: {preview_paths([_with_scratch_entries(held_by, p) for p in paths])}"
        )
        if way_out and not failures and not any(p.startswith(_FAILED_MARK) for p in paths):
            parts.append(whole_way_out(held_by))
    parts.extend(failures)
    return "; ".join(parts)


def _remove_worktree(
    repo: Path, path: Path, *, regenerable: Sequence[str] | None = None
) -> str | None:
    """Remove a linked worktree without ``--force``; the refusal, or None when it went.

    With ``regenerable`` the loss check is read again as the last step, so a note
    written after the caller's own check keeps the worktree (N734); an unreadable
    check keeps it too. Without it the caller has just read the check itself.
    """
    if regenerable is not None:
        found = worktree_blockers(path, regenerable)
        if found:
            return (
                f"it gained or still holds paths a removal would lose: {blockers_line(path, found)}"
            )
    unique = own_history_reason(repo, path)
    if unique is not None:
        from claude_code_hooks_daemon.core.worktree_side import own_record_way_out

        return f"kept: {unique}{own_record_way_out(path, unique)}"
    budget = scaled_timeout(Timeout.GIT_WORKTREE_REMOVE, Timeout.GIT_WORKTREE_REMOVE_MAX)
    result = run_git(repo, *worktree_remove_argv(path), timeout=budget)
    if result.returncode == 0:
        return None
    return result.stderr.strip() or f"git worktree remove exited {result.returncode}"


@dataclass(frozen=True)
class LeftoverOutcome:
    """What became of a worktree that holds leftovers: exactly one of the two texts is set."""

    #: The whole reap's line for the worktree it removed.
    reaped: str | None = None
    #: Why it is kept.
    kept: str | None = None
    #: The reason passes by itself, so a later run removes the worktree.
    waits: bool = False


def whole_refusal_line(path: Path, held: str, refused: WholeOutcome) -> str:
    """Why the whole reap left ``path``; one that only waits carries the warning for its reader.

    ``held`` is why a plain removal keeps it.
    """
    if refused.waits:
        from claude_code_hooks_daemon.core.whole_worktree_reap import WHOLE_WARNING

        return (
            f"{held}; kept for now: {refused.line}; once that has passed the automatic cleanup "
            f"removes the worktree {path} whole: {WHOLE_WARNING}"
        )
    return f"{held}; not removed whole: {refused.line}"


def own_history_reason(repo: Path, path: Path) -> str | None:
    """Why a plain removal of ``path`` could lose a commit only its own record holds, or None."""
    from claude_code_hooks_daemon.core.worktree_reaping import LiveReads
    from claude_code_hooks_daemon.core.worktree_side import unique_commit_reason

    return unique_commit_reason(
        repo,
        path,
        timeout=scaled_timeout(Timeout.GIT_WORKTREE_REMOVE, Timeout.GIT_WORKTREE_REMOVE_MAX),
        # The removal deletes the worktree's own HEAD, reflog and per-worktree refs.
        live_heads_fn=LiveReads(repo),
    )


def reap_leftovers(
    repo: Path,
    path: Path,
    blockers: Sequence[str],
    *,
    history: str | None = None,
    reaper: AutomaticWholeReap,
    config: BranchesConfig,
    default: str,
    process_cwds: Callable[[], Mapping[int, Path]] | None = None,
) -> LeftoverOutcome:
    """Remove a done worktree whole, with the leftovers (``blockers``) a plain removal keeps.

    ``history`` is the other thing a plain removal stops at: a commit only the worktree's own
    record holds (:func:`own_history_reason`), which the whole reap pins first.

    A worktree that only has to wait keeps its branch: the later run finds it by that branch.
    From one that stays for another reason the merged branch is released
    (:func:`release_kept_branch`).
    """
    outcome = reaper.reap(path)
    if outcome.removed:
        return LeftoverOutcome(reaped=outcome.line)
    held = blockers_line(path, blockers, way_out=False) if blockers else history
    reason = whole_refusal_line(path, held or "a plain removal keeps it", outcome)
    if outcome.waits:
        return LeftoverOutcome(kept=reason, waits=True)
    if not blockers:
        return LeftoverOutcome(kept=reason)
    return LeftoverOutcome(
        kept=_kept_with_release(
            repo, path, reason, config=config, default=default, process_cwds=process_cwds
        )
    )


def _kept_with_release(
    repo: Path,
    path: Path,
    reason: str,
    *,
    config: BranchesConfig,
    default: str,
    process_cwds: Callable[[], Mapping[int, Path]] | None,
) -> str:
    """``reason`` a worktree is kept, with what :func:`release_kept_branch` did, if anything."""
    note = release_kept_branch(
        repo, path, config=config, default=default, process_cwds=process_cwds
    )
    return reason if note is None else f"{reason}; {note}"


def _worktree_record(repo: Path, path: Path) -> tuple[WorktreeRecord, bool] | None:
    """``(record, is_main_checkout)`` of the worktree listed at ``path``, or None."""
    listing = run_git(repo, "worktree", "list", "--porcelain", timeout=Timeout.GIT_CONTEXT)
    if listing.returncode != 0:
        return None
    wanted = path.resolve()
    for index, record in enumerate(parse_worktree_porcelain(listing.stdout)):
        if record.path.resolve() == wanted:
            return record, index == 0
    return None


def _read_oid(path: Path, ref: str) -> str | None:
    """The commit ``ref`` names in the checkout at ``path``, or None when git cannot say."""
    found = run_git(path, "rev-parse", "--verify", "--quiet", ref, timeout=Timeout.GIT_CONTEXT)
    text = found.stdout.strip()
    return text if found.returncode == 0 and text else None


def _tree_is_clean(path: Path) -> bool:
    """True when ``git status --porcelain`` shows nothing (ignored files, a venv, do not show)."""
    status = run_worktree_status(run_git, path)
    return status.returncode == 0 and not status.stdout.strip()


def release_kept_branch(
    repo: Path,
    path: Path,
    *,
    config: BranchesConfig,
    default: str,
    process_cwds: Callable[[], Mapping[int, Path]] | None = None,
) -> str | None:
    """Detach a kept worktree from its merged branch and delete the branch; the report, or None.

    The removal gate keeps a worktree that holds an environment, and its merged branch would
    stay checked out, so counted and undeletable. This is the one place that frees it. The
    one delete decision must allow the branch, proven by the remote ``default`` or by the
    live remote copy of a declared integration line, in a linked, unlocked, idle, clean
    checkout (no modified, staged or untracked-but-not-ignored path): HEAD is detached at
    that same tip (:func:`detach_for_delete`), the decision is made again, and only then is
    the branch deleted. A branch only an ordinary holder proves, an active-wip branch and
    any doubt delete nothing. No file is touched. The report names
    the one command that removes the kept worktree.
    """
    from claude_code_hooks_daemon.core.merged_proof import live_refusal

    found = _worktree_record(repo, path)
    if found is None:
        return None
    record, is_main = found
    branch = record.branch
    if is_main or branch is None or record.locked or record.prunable:
        return None

    def live_check(_branch: str, tree: Path | None) -> str | None:
        return None if tree is None else live_refusal(tree, process_cwds)

    live = live_heads(repo, config.remote)
    refusals = standard_refusals(repo, remote=config.remote)

    def decide() -> DeleteDecision:
        return decide_local_batch(
            repo,
            config,
            default,
            [branch],
            live=live,
            refusals=refusals,
            live_check=live_check,
        )[branch]

    decision = decide()
    if not decision.allowed or decision.checkout is None:
        return None
    if decision.checkout.resolve() != path.resolve():
        return None
    failure = detach_for_delete(repo, decision)
    if failure is not None:
        logger.warning("release_kept_branch: %s kept: %s", path, failure)
        return None
    again = decide()
    if not again.allowed or again.checkout is not None:
        logger.warning("release_kept_branch: %s changed after the detach", path)
        return (
            f"{branch}: HEAD was detached in {path} but the worktree changed after it, "
            f"so nothing was deleted{undo_detach_note(path, branch, decision.tip)}"
        )
    remove = _held_worktree_advice(branch, path)[1][0]
    before = _park_snapshot(repo, [branch])
    deleted = delete_decided(repo, config, default, [again])
    if branch in deleted.deleted:
        _clear_parks(repo, [branch], before)
        outcome = f"branch {branch} deleted"
        ledger_note = clear_release_ledger(repo, config, branch)
        if ledger_note is not None:
            outcome = f"{outcome} ({ledger_note})"
    else:
        undo = undo_detach_note(path, branch, decision.tip)
        outcome = f"branch {branch} kept: {'; '.join(deleted.blockers)}{undo}"
        return outcome
    tip = again.tip or ""
    return (
        f"detached {path} at {tip[:12]} (the {branch} tip), {outcome}; the worktree is kept, "
        f"remove it with `{remove}`"
    )


def _lift_stale_marks_of_kept_branches(repo: Path, records: Mapping[str, BranchRecord]) -> None:
    """Make the creation guard's labels snapshot agree with the keeps this sweep honours.

    ``branch-preflight`` and the creation guard read a snapshot SessionStart wrote,
    and only a local ``branch-keep`` cleared its stale mark. A keep written in
    another clone and fetched by this sweep was honoured here yet left the mark,
    so the guard kept refusing on a branch the sweep reported kept (Plan 00641).
    The snapshot is a derived cache, so correcting it is not a change a dry run
    promises to withhold.
    """
    # Function-local: branch_creation imports this module at load time.
    from claude_code_hooks_daemon.core.branch_creation import (
        LABELS_RELATIVE_PATH,
        clear_label_stale,
    )

    # By name, never by tip: a keep is a note on one tip, and a local and a remote
    # copy of a branch can sit at different tips, so clearing every label at either
    # tip would also lift the mark of an unkept branch that merely shares one.
    for name, record in records.items():
        if record.kept_reason is not None and not record.stale:
            clear_label_stale(repo / LABELS_RELATIVE_PATH, name)


def clean_sweep(
    repo: Path,
    config: BranchesConfig,
    *,
    dry_run: bool,
    remote: bool = False,
    untracked: Path | None = None,
    live_check: LiveCheck | None = None,
) -> CleanupReport:
    """Delete every merged local branch.

    A branch an agent is working in (``live_check``, :mod:`live_agent_work`: a process
    inside its worktree, a just-created branch) is skipped with that reason.

    With ``remote`` (``--clean --remote``) every merged branch the remote holds is
    deleted there too, by the remote-delete guard's proof. That path contacts the remote (``ls-remote``, ``push``).
    A run on another remote than the project's own (``--on-remote``) cleans that remote alone:
    a bulk run takes no local branch away on the word of a remote the project does not land on.

    Each candidate is classified on its own first, because ``delete_branches`` is
    all-or-nothing: only the proven ones are batched. A linked worktree is removed
    first, and only when a fresh worktree listing at apply time shows it still holds the
    planned branch. One :func:`worktree_blockers` finds leftovers in is removed whole
    (:class:`whole_worktree_reap.AutomaticWholeReap`) or kept with that reap's reason.

    Only an ancestor of the live default (or of an integration line) is a candidate;
    a squash-merged branch is open work and is never cleaned.

    A branch and worktree a live agent owns (:mod:`agent_ownership`: a ``running``
    work-queue record in ``untracked``, the harness's ``.claude/worktrees/``
    directory, a git lock) is skipped with its reason, locally and on the remote.

    A merged branch kept inside ``branches.merged.max_age_days`` (``branch-keep``)
    and any ``branches.bot_owned`` name are skipped, and the keep is reported; a
    lapsed keep is cleaned. With ``remote`` the keep notes are fetched first, so a
    keep written in another clone counts; if that fetch fails the remote half is
    refused (a keep cannot be ruled out) and only the local half runs.

    Raises:
        branch_inventory.BranchInventoryError: The refs could not be listed.
        ValueError: No default branch can be resolved.
    """
    keep_fetch_error = branch_keep.fetch_keeps(repo, config.remote) if remote else None
    # The hook-sized sweep budget would skip reading keep notes on a large repository
    # and leave a kept branch looking deletable; a bulk clean is not a hook.
    unhurried = config.model_copy(
        update={"sweep": config.sweep.model_copy(update={"budget_ms": BULK_SWEEP_BUDGET_MS})}
    )
    # Only the remote half asks the remote: a stale tracking ref is then known for what it is.
    inventory = branch_inventory.build_inventory(
        repo,
        unhurried,
        remote_refs=LazyRemoteRefs(repo, config.remote) if remote else None,
    )
    _lift_stale_marks_of_kept_branches(repo, inventory.records)
    default = inventory.default_branch
    if default is None:
        raise ValueError("cannot determine the default branch; set branches.default")
    classified_worktrees = linked_worktree_classified(repo)
    worktree_records = {name: c.record for name, c in classified_worktrees.items()}
    worktrees = {name: record.path for name, record in worktree_records.items()}
    other_side = other_side_skips(classified_worktrees)
    untracked_dir = untracked if untracked is not None else get_untracked_dir(repo)
    # The inventory holds a just-created branch open only while it sits at the default's
    # current tip; once main advances it counts as merged. Deletion therefore keeps its
    # own age-based young-branch reading here; the harness directory stays an owner
    # signal for a sweep.
    check = live_check or default_live_check(
        repo, config, untracked=untracked_dir, harness_directory=True
    )
    owned = {
        name: why
        for name in {*inventory.records, *worktree_records}
        if (why := check(name, worktrees.get(name))) is not None
    }
    spared = _spared(config, inventory.records)
    candidates = sorted(
        name
        for name, record in inventory.records.items()
        if not config.on_remote_args
        and record.state in CLEAN_STATES
        and record.local_tip is not None
        and policy_refusal(name, config, default) is None
    )
    proven: list[str] = []
    skipped: list[str] = []
    commands: list[str] = []
    from claude_code_hooks_daemon.core.whole_worktree_reap import (
        WHOLE_WARNING,
        AutomaticWholeReap,
    )
    from claude_code_hooks_daemon.core.worktree_verdict import read_proof

    reaper = AutomaticWholeReap(repo, config, default)
    proofs: dict[str, WorktreeProof] = {}
    if not dry_run:
        # A ledgered branch is never a candidate: release the merged ones before judging.
        commands += clear_merged_ledger_entries(
            repo,
            config,
            sorted(
                name
                for name, record in inventory.records.items()
                if record.state in CLEAN_STATES and record.local_tip is not None
            ),
            default=default,
        )
    decisions = decide_local_batch(
        repo,
        config,
        default,
        [name for name in candidates if name not in {*spared, *other_side, *owned}],
        live=live_heads(repo, config.remote),
        refusals=standard_refusals(repo, remote=config.remote),
        live_check=check,
    )
    for name in candidates:
        if name in spared:
            skipped.append(f"{name}: {spared[name]}")
            continue
        # Before ownership: a path under the other side's root would read as
        # a harness-owned one and send the reader to a reap that cannot judge it.
        if name in other_side:
            skipped.append(f"{name}: {other_side[name]}")
            continue
        if name in owned:
            skipped.append(f"{name}: {owned[name]}")
            continue
        held_by = worktrees.get(name)
        whole: Sequence[str] = ()
        if held_by is not None:
            worktree = worktree_verdict_of(held_by, removal_regenerable())
            if worktree.blockers:
                judged = reaper.judge(held_by)
                if not judged.reapable:
                    found = blockers_line(held_by, worktree.blockers, way_out=False)
                    why_kept = whole_refusal_line(held_by, found, judged)
                    skipped.append(f"{name}: {why_kept}")
                    continue
                whole = worktree.blockers
            # What the removal rests on, read now and compared again at the removal.
            proof = read_proof(held_by)
            if proof is None:
                skipped.append(
                    f"{name}: the tip and status of {held_by} could not be read, so no proof"
                )
                continue
            proofs[name] = proof
        decision = decisions[name]
        if not decision.allowed:
            skipped.append(_skip_line(name, decision.refusal or "the delete decision refused it"))
            continue
        if dry_run:
            if held_by is not None:
                warning = f" whole, with {preview_paths(whole)}: {WHOLE_WARNING}" if whole else ""
                commands.append(f"would remove the worktree {held_by}{warning}")
            proof_words = (
                decision.proof_detail()
                if decision.proof == "superseded"
                else f"proven merged into {decision.holder}"
            )
            # An agent's worktree is named after the branch it was made on (GitHub #1093).
            untouched = "".join(
                f"; the worktree {path} is on {branch} and is not touched"
                for branch, path in worktrees.items()
                if path.name == name and branch != name
            )
            commands.append(f"would delete the branch {name} ({proof_words}){untouched}")
        proven.append(name)

    remote_tips: dict[str, str] = {}
    remote_evidence: dict[str, str] = {}
    remote_holders: dict[str, str] = {}
    if remote and keep_fetch_error is not None:
        skipped.append(
            f"{config.remote}: keep notes could not be fetched ({keep_fetch_error}), "
            "so the remote half was refused"
        )
    elif remote:
        remote_tips, problems, remote_evidence, remote_holders = _proven_remote(
            repo, config, default, inventory.records, spared=frozenset({*owned, *spared})
        )
        skipped += [f"{config.remote}/{name}: {why}" for name, why in problems.items()]
        skipped += [
            f"{config.remote}/{name}: already gone from {config.remote} (stale remote-tracking "
            f"ref; `git fetch --prune {config.remote}` removes it), so nothing is pushed"
            for name in inventory.stale_tracking
        ]
        skipped += [
            f"{config.remote}/{name}: {spared[name]}"
            for name in sorted(spared)
            if inventory.records[name].remote_tip is not None
            and inventory.records[name].cleanup_state in REMOTE_CLEAN_STATES
        ]
    # GitHub #1025: refs no configured remote owns are local refs; only --remote names them.
    orphans = find_orphans(repo, remote=config.remote, default=default) if remote else None
    if orphans is not None:
        skipped += list(orphans.kept)
    apply_command = sweep_clean_command(remote=remote, on_remote=config.on_remote_args)
    if dry_run:
        if orphans is not None:
            commands += [_orphan_preview(o, f"{config.remote}/{default}") for o in orphans.proven]
        proven_by = {
            name: _line_name(config.remote, remote_holders.get(name), default)
            for name in remote_tips
        }
        commands += [
            f"would delete remote {config.remote}/{name} (tip {tip[:_TIP_PREVIEW]}, "
            f"{_proof_words(remote_evidence.get(name), proven_by[name])})"
            for name, tip in remote_tips.items()
        ]
        with live_read_run():
            for name in proven:
                if name in remote_tips:
                    continue
                advice = remote_delete_advice(repo, config, default, name)
                if advice is not None:
                    commands.append(advice)
        has_orphans = orphans is not None and bool(orphans.proven)
        return CleanupReport(
            skipped=tuple(skipped),
            commands=tuple(commands),
            next_command=apply_command if proven or remote_tips or has_orphans else None,
        )

    plan = _BulkPlan(
        repo=repo,
        config=config,
        default=default,
        proven=frozenset(proven),
        remote_tips=remote_tips,
        remote_evidence=remote_evidence,
        remote_holders=remote_holders,
        worktrees=worktrees,
        untracked=untracked_dir,
        reaper=reaper,
        proofs={name: proofs[name] for name in proven if name in proofs},
    )
    report = _apply_in_batches(plan, sorted({*proven, *remote_tips}), skipped, apply_command)
    if orphans is None or not orphans.proven or report.stopped is not None:
        return report
    removed, failed = delete_orphans(repo, orphans.proven)
    return replace(report, deleted_orphan_refs=removed, skipped=report.skipped + failed)


def _orphan_preview(orphan: OrphanRef, holder: str) -> str:
    if orphan.symbolic:
        return f"would delete the symbolic ref {orphan.ref} (no configured remote owns it)"
    return (
        f"would delete {orphan.ref} (tip {orphan.tip[:_TIP_PREVIEW]}, no configured remote "
        f"owns it, held by {holder})"
    )


#: Leading hex digits of a tip shown in the preview.
_TIP_PREVIEW: Final = 12


@dataclass(frozen=True)
class _BulkPlan:
    """What ``clean_sweep --apply`` decided before it deleted anything."""

    repo: Path
    config: BranchesConfig
    default: str
    proven: frozenset[str]
    remote_tips: Mapping[str, str]
    worktrees: Mapping[str, Path]
    #: The proof tier and the proving ref of each remote branch, for the delete's report line.
    remote_evidence: Mapping[str, str] = field(default_factory=dict)
    remote_holders: Mapping[str, str] = field(default_factory=dict)
    #: Where the running agents' records are.
    untracked: Path | None = None
    #: Removes a worktree that holds leftovers; None keeps every such worktree.
    reaper: AutomaticWholeReap | None = None
    #: The proof each held worktree's removal rests on, compared again at the removal.
    proofs: Mapping[str, WorktreeProof] = field(default_factory=dict)


@dataclass
class _Outcome:
    """What the batches did so far; every field only grows."""

    deleted: list[str] = field(default_factory=list)
    removed: list[Path] = field(default_factory=list)
    #: Each removed worktree with the proof its removal rested on, for the audit line.
    removal_proofs: dict[Path, str] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)
    deleted_remote: list[str] = field(default_factory=list)
    park_cleared: list[str] = field(default_factory=list)
    remaining: list[str] = field(default_factory=list)


def _apply_in_batches(
    plan: _BulkPlan, units: Sequence[str], skipped: list[str], apply_command: str
) -> CleanupReport:
    """Delete ``units`` ``BULK_BATCH_SIZE`` at a time, stopping cleanly on an interrupt.

    The only state is the repository: a deleted branch is no longer a candidate, so
    running the same command again continues where this one stopped. A SIGINT or a failed batch ends the loop;
    the units not yet handled are reported with the command that resumes.
    """
    outcome = _Outcome(skipped=skipped)
    batches = [list(units[i : i + BULK_BATCH_SIZE]) for i in range(0, len(units), BULK_BATCH_SIZE)]
    stopped: str | None = None
    for index, batch in enumerate(batches):
        try:
            _run_batch(plan, batch, outcome)
        except KeyboardInterrupt:
            logger.warning("branch cleanup interrupted during batch %d", index + 1)
            stopped = f"interrupted during batch {index + 1} of {len(batches)}"
        except GIT_COMMAND_ERRORS as exc:
            logger.warning("branch cleanup batch %d of %d failed: %s", index + 1, len(batches), exc)
            stopped = f"batch {index + 1} of {len(batches)} failed: {exc}"
        if stopped is not None:
            pending = [name for rest in batches[index:] for name in rest]
            outcome.remaining += [
                name
                for name in pending
                if name in plan.remote_tips or _ref_status(plan.repo, branch_ref(name)) is not False
            ]
            break
    needs_resume = bool(outcome.remaining)
    return CleanupReport(
        deleted=tuple(outcome.deleted),
        removed_worktrees=tuple(outcome.removed),
        removal_proofs=dict(outcome.removal_proofs),
        skipped=tuple(outcome.skipped),
        commands=tuple(outcome.commands),
        deleted_remote=tuple(outcome.deleted_remote),
        park_cleared=tuple(outcome.park_cleared),
        remaining=tuple(dict.fromkeys(outcome.remaining)),
        stopped=stopped,
        next_command=apply_command if needs_resume else None,
    )


def _run_batch(plan: _BulkPlan, batch: Sequence[str], outcome: _Outcome) -> None:
    """One batch: worktrees, local deletes, then one push for the remote copies.

    An already-deleted local branch is skipped, never an error. A batch whose delete
    is refused, or whose remote push is refused, adds what is left to ``remaining``
    so the report can name it; a later run retries exactly those.
    """
    from claude_code_hooks_daemon.core.worktree_verdict import proof_change, read_proof

    repo, config = plan.repo, plan.config
    local: list[str] = []
    # The plan's worktree map is as old as its proofs: re-read it once per batch, so
    # a worktree switched to another branch (or claimed afresh) is never removed.
    now_held: Mapping[str, Path] | None = {}
    if any(name in plan.worktrees for name in batch):
        try:
            now_held = {name: rec.path for name, rec in linked_worktree_records(repo).items()}
        except RuntimeError as exc:
            # Fail closed: an unread listing cannot show the worktree still holds it.
            log_and_continue(
                logger,
                exc,
                reason="branch cleanup: worktree list unreadable at apply, so every "
                "worktree-held branch in this batch is kept (fail closed)",
            )
            now_held = None
    # The ledger is read now (once per batch), not taken from the plan.
    refusals = standard_refusals(repo, remote=config.remote)
    for name in batch:
        if name not in plan.proven:
            continue
        present = _ref_status(repo, branch_ref(name))
        if present is False:
            outcome.skipped.append(f"{name}: already deleted")
            continue
        if present is None:
            # Fail closed, and say so: the branch stays and the next run retries it.
            outcome.skipped.append(
                f"{name}: its existence could not be checked (git timed out or failed), "
                "so it was kept"
            )
            outcome.remaining.append(name)
            continue
        # Ledgered since the plan was made: neither its worktree nor it is removed.
        kept_by_ledger = next((why for why in (check(name) for check in refusals) if why), None)
        if kept_by_ledger is not None:
            outcome.skipped.append(_skip_line(name, kept_by_ledger))
            continue
        held_by = plan.worktrees.get(name)
        if held_by is not None:
            if now_held is None:
                outcome.skipped.append(
                    f"{name}: the worktree list could not be re-read, so {held_by} was kept"
                )
                continue
            if now_held.get(name) != held_by:
                outcome.skipped.append(_worktree_changed_line(name, held_by, now_held))
                continue
            # Removing a worktree needs the default itself to hold the tip, read now:
            # being merged into an integration line only keeps the worktree.
            from claude_code_hooks_daemon.core.merged_proof import default_merged_proof

            unproven = default_merged_proof(config, plan.default)(held_by)
            if unproven is not None:
                outcome.skipped.append(
                    f"{name}: its worktree {held_by} is kept: not merged into the default: "
                    f"{unproven}"
                )
                continue
            # An agent may have claimed it since the plan was made.
            claimed = _owned_now(plan, name, held_by)
            if claimed is not None:
                outcome.skipped.append(f"{name}: {claimed}")
                continue
            proof = plan.proofs.get(name)
            if proof is None:
                # Fail closed: a removal with nothing to compare against is not proven.
                outcome.skipped.append(
                    f"{name}: the plan holds no proof of {held_by}, so it was kept"
                )
                continue
            moved = proof_change(proof, read_proof(held_by))
            if moved is not None:
                outcome.skipped.append(
                    f"{name}: the proof ({proof.describe()}) of {held_by} changed before "
                    f"the removal: {moved}"
                )
                continue
            # The plan's reading is old; files may have landed in the worktree since.
            remaining = worktree_verdict_of(held_by, removal_regenerable()).blockers
            shown = proof.describe()
            # The plain removal first; what it keeps, the whole reap judges.
            if remaining:
                refused: str | None = blockers_line(held_by, remaining, way_out=False)
            else:
                refused = _remove_worktree(repo, held_by)
                if refused is not None:
                    refused = f"git refused to remove {held_by}: {refused}"
            if refused is not None:
                if plan.reaper is None:
                    outcome.skipped.append(f"{name}: {refused}")
                    continue
                whole = plan.reaper.reap(held_by)
                if not whole.removed:
                    outcome.skipped.append(f"{name}: {whole_refusal_line(held_by, refused, whole)}")
                    continue
                shown = f"{shown}; {whole.line}"
            outcome.removed.append(held_by)
            outcome.removal_proofs[held_by] = shown
        local.append(name)
    tips = _remote_tips_still_allowed(
        plan, {name: plan.remote_tips[name] for name in batch if name in plan.remote_tips}, outcome
    )
    # The remote copies go first: a local agent branch is refused while its remote copy
    # stands (a local-only delete would orphan it), so the local verdict below must read
    # the state after these deletes, as the dry run already assumes. A delete that failed
    # leaves its tracking ref, so that local branch is still refused.
    if tips:
        gone, push_refusals = push_leased_deletes(repo, config.remote, tips)
        outcome.skipped += push_refusals
        outcome.deleted_remote += [f"{config.remote}/{name}" for name in gone]
        outcome.remaining += [name for name in tips if name not in gone]
        outcome.commands += [
            _remote_delete_line(
                config.remote,
                name,
                tips[name],
                plan.remote_evidence.get(name),
                plan.remote_holders.get(name),
            )
            for name in gone
        ]
    deleted: tuple[str, ...] = ()
    if local:
        before = _park_snapshot(repo, local)
        # Decided again, now: the delete never rests on the plan's (or a cache's) word,
        # and a worktree removed above no longer holds its branch.
        decisions = decide_local_batch(
            repo,
            config,
            plan.default,
            local,
            live=live_heads(repo, config.remote),
            refusals=standard_refusals(repo, remote=config.remote),
            live_check=_never_live,
        )
        allowed = [d for d in decisions.values() if d.allowed and d.checkout is None]
        outcome.skipped += [
            _skip_line(name, d.refusal or f"still checked out in {d.checkout}")
            for name, d in decisions.items()
            if not (d.allowed and d.checkout is None)
        ]
        if allowed:
            report = delete_decided(repo, config, plan.default, allowed)
            deleted = report.deleted
            outcome.park_cleared += _clear_parks(repo, deleted, before)
            outcome.skipped += report.blockers
            outcome.commands += [*report.report_lines, *report.restore_commands]
            outcome.commands += [
                note
                for name in deleted
                if (note := clear_release_ledger(repo, config, name)) is not None
            ]
    outcome.deleted += deleted
    outcome.remaining += [name for name in local if name not in deleted]
    with live_read_run():
        for name in deleted:
            advice = remote_delete_advice(repo, config, plan.default, name)
            if advice is not None and name not in tips:
                outcome.commands.append(advice)


def _remote_tips_still_allowed(
    plan: _BulkPlan, tips: Mapping[str, str], outcome: _Outcome
) -> dict[str, str]:
    """``tips`` minus every remote branch the delete decision refuses now.

    The plan's remote tips are as old as the plan: the ledger, the protected names and
    the release lines are asked again, and a tip that moved since is kept.
    """
    if not tips:
        return {}
    decisions = decide_deletions(
        plan.repo,
        plan.config,
        plan.default,
        list(tips),
        scope=Scope.REMOTE,
        refusals=standard_refusals(plan.repo, remote=plan.config.remote),
        live_check=_never_live,
    )
    kept: dict[str, str] = {}
    for name, tip in tips.items():
        decision = decisions.get(name)
        if decision is not None and decision.allowed and decision.tip == tip:
            kept[name] = tip
        else:
            why = (decision.refusal if decision else None) or "the delete decision refused it"
            outcome.skipped.append(_skip_line(name, f"remote copy kept: {why}"))
    return kept


def _owned_now(plan: _BulkPlan, name: str, held_by: Path) -> str | None:
    """Why a live agent owns ``name`` or its worktree ``held_by`` now, or None.

    Holds and locks are read afresh. An unreadable worktree list keeps the branch: a lock
    cannot then be ruled out. So does a listing that no longer puts the branch in
    ``held_by``: the lock is found by branch, so that worktree's own lock went unread.
    """
    untracked = plan.untracked if plan.untracked is not None else get_untracked_dir(plan.repo)
    try:
        records = linked_worktree_records(plan.repo)
    except RuntimeError as exc:
        log_and_continue(
            logger, exc, reason="branch cleanup: worktree list unreadable before a removal"
        )
        return "the worktree list could not be re-read, so a git lock cannot be ruled out"
    holds = read_running_holds(untracked, plan.repo)
    if holds is None:
        return "whether an agent is working in it cannot be determined (the work queue could not be read)"
    record = records.get(name)
    if record is None or record.path != held_by:
        return f"{held_by} no longer has the branch checked out, so it was kept"
    return ownership_refusal(name, record.path, locked=record.locked, holds=holds)


def _worktree_changed_line(name: str, planned: Path, now_held: Mapping[str, Path]) -> str:
    """Why a planned worktree removal was dropped: the worktree no longer holds ``name``."""
    holder = next((branch for branch, path in now_held.items() if path == planned), None)
    now = f"now holds {holder}" if holder is not None else "no longer holds it"
    return f"{name}: the worktree {planned} {now} (changed since the plan); rerun the sweep"


def _spared(config: BranchesConfig, records: Mapping[str, BranchRecord]) -> dict[str, str]:
    """``name -> reason`` for every branch ``--clean`` must leave alone on both sides.

    A keep inside its age, and any ``bot_owned`` name (defence in depth: the inventory
    already gives those a state outside CLEAN_STATES).
    """
    spared: dict[str, str] = {}
    for name, record in records.items():
        if matches_any_glob(name, config.bot_owned):
            spared[name] = "bot-owned (branches.bot_owned)"
        elif record.kept_reason is not None and not record.stale:
            spared[name] = f"kept: {record.kept_reason}"
    return spared


#: ``lstrip=2``, not ``short``: a tag of the same name makes ``short`` print ``heads/<name>``.
_LOCAL_HEADS_FORMAT: Final = "%(refname:lstrip=2)%00%(objectname)%00%(upstream)"


def _unpushed_local_work(repo: Path, remote: str, remote_tips: Mapping[str, str]) -> dict[str, str]:
    """``name -> reason`` for each remote branch a local branch is ahead of (#995).

    A local branch of the same name, or one whose upstream is the remote branch, that
    holds commits the remote tip does not is work meant for that branch and not yet
    pushed: a land flow seeds the remote branch at a line's tip (trivially merged) and
    pushes onto it next. Unreadable local branches refuse every name.
    """
    if not remote_tips:
        return {}
    listing = run_git(
        repo,
        "for-each-ref",
        f"--format={_LOCAL_HEADS_FORMAT}",
        "refs/heads",
        timeout=Timeout.GIT_CONTEXT,
    )
    if listing.returncode != 0:
        why = "the local branches could not be read, so unpushed work meant for it cannot be ruled out"
        return dict.fromkeys(remote_tips, why)
    locals_of: dict[str, list[tuple[str, str]]] = {}
    tracking_prefix = f"refs/remotes/{remote}/"
    for line in listing.stdout.splitlines():
        parts = line.split("\0")
        if len(parts) != 3:
            continue
        local, sha, upstream = parts
        targets = {local}
        if upstream.startswith(tracking_prefix):
            targets.add(upstream.removeprefix(tracking_prefix))
        for target in targets & remote_tips.keys():
            locals_of.setdefault(target, []).append((local, sha))
    in_use: dict[str, str] = {}
    for name, holders in locals_of.items():
        for local, sha in holders:
            if sha == remote_tips[name]:
                continue  # level with the remote: nothing unpushed, and no git call
            ahead = run_git(
                repo,
                "rev-list",
                "--count",
                f"{remote_tips[name]}..{sha}",
                timeout=Timeout.GIT_CONTEXT,
            )
            if ahead.returncode != 0 or ahead.stdout.strip() != "0":
                in_use[name] = (
                    f"the local `{local}` holds commits not yet pushed to it, so the remote "
                    f"branch is in use; push or delete `{local}` first"
                )
                break
    return in_use


def _proven_remote(
    repo: Path,
    config: BranchesConfig,
    default: str,
    records: Mapping[str, BranchRecord],
    *,
    spared: frozenset[str] = frozenset(),
) -> tuple[dict[str, str], dict[str, str], dict[str, str], dict[str, str]]:
    """``(name -> live tip, name -> problem, name -> evidence tier, name -> holder)`` per merged remote branch.

    Candidates are the inventory's merged records with a remote copy, past the cleanup
    policy; each is then judged by the remote-delete guard's own proof
    (:func:`prove_remote_merged`), so this deletes nothing the guard would refuse an
    agent. That proof accepts ancestry only. The head of an open pull request that only a
    line holds is a problem too (:func:`held_for_open_prs`, GitHub #966).
    """
    names: list[str] = []
    problems: dict[str, str] = {}
    for name in sorted(records):
        record = records[name]
        if (
            record.cleanup_state not in REMOTE_CLEAN_STATES
            or record.remote_tip is None
            or name in spared
            or policy_refusal(name, config, default) is not None
        ):
            continue
        problem = named_ref_problem(config.remote, name, default, config)
        if problem is None:
            names.append(name)
        else:
            problems[name] = problem
    in_use = _unpushed_local_work(
        repo, config.remote, {name: records[name].remote_tip or "" for name in names}
    )
    problems.update(in_use)
    names = [name for name in names if name not in in_use]
    if not names:
        return {}, problems, {}, {}
    proof = _less_open_pr_heads(
        repo, config, default, prove_remote_merged(repo, config.remote, names, default, config)
    )
    return proof.tips, {**problems, **proof.problems}, proof.evidence, proof.holders


def _less_open_pr_heads(
    repo: Path, config: BranchesConfig, default: str, proof: RemoteProof
) -> RemoteProof:
    """``proof`` with each head an open pull request needs as a problem, not a tip (#966)."""
    needed = held_for_open_prs(
        repo,
        config.remote,
        default,
        {name: _line_name(config.remote, proof.holders.get(name), default) for name in proof.tips},
    )
    return replace(
        proof,
        tips={name: tip for name, tip in proof.tips.items() if name not in needed},
        problems={**proof.problems, **needed},
    )


def proven_remote_only(
    repo: Path, config: BranchesConfig, inventory: branch_inventory.BranchInventory
) -> frozenset[str]:
    """Remote-only done branches the remote-delete guard's proof accepts.

    These are the only names the ``branch-sweep`` report may print a runnable remote
    delete for. The remote is contacted only when such a branch exists.
    """
    default = inventory.default_branch
    if default is None:
        return frozenset()
    remote_only = {
        name: record
        for name, record in inventory.records.items()
        if record.local_tip is None and record.remote_tip is not None
    }
    if not remote_only:
        return frozenset()
    tips = _proven_remote(repo, config, default, remote_only)[0]
    return frozenset(tips)


def judge_remote_branches(
    repo: Path, config: BranchesConfig, default: str, names: Sequence[str]
) -> tuple[RemoteProof, list[str]]:
    """Judge each remote branch on its own: ``(proof of the accepted ones, refusal lines)``.

    One refused name never refuses another; the whole batch is ``also_deleting`` so no
    branch vouches for another. The head of an open pull request that only a line holds is
    refused, as in the sweep (GitHub #966). Nothing is pushed:
    :func:`delete_remote_branches` deletes what this accepts, and a dry run reports it.
    """
    unique = list(dict.fromkeys(branch_name(name) for name in names))
    refused: list[str] = []
    judged: list[str] = []
    for name in unique:
        problem = named_ref_problem(config.remote, name, default, config)
        if problem is None:
            judged.append(name)
        else:
            refused.append(f"{config.remote}/{name}: {problem}")
    proof = RemoteProof(tips={}, problems={}, evidence={})
    if judged:
        merged = prove_remote_merged(
            repo, config.remote, judged, default, config, also_deleting=unique
        )
        proof = _less_open_pr_heads(repo, config, default, merged)
        refused += [
            f"{config.remote}/{name}: {proof.problems.get(name, 'the proof did not accept it')}"
            for name in judged
            if name not in proof.tips
        ]
    return proof, refused


def would_delete_lines(config: BranchesConfig, proof: RemoteProof) -> list[str]:
    """One ``Would delete`` verdict line per branch the proof accepted (a dry run)."""
    lines: list[str] = []
    for name, tip in proof.tips.items():
        holder = proof.holders.get(name)
        evidence = proof.evidence.get(name, "accepted")
        # Any other evidence names what holds the content; the tip itself is held by nothing.
        held = f", held by {holder}" if holder and evidence == TIER_MERGED else ""
        lines.append(f"Would delete {config.remote}/{name} at {tip[:12]} (proof: {evidence}{held})")
    return lines


def delete_remote_branches(
    repo: Path, config: BranchesConfig, default: str, names: Sequence[str]
) -> CleanupReport:
    """The agent's leased route to delete remote branches, each only when the proof accepts it.

    Every name is judged by the remote-delete guard's own proof
    (:func:`prove_remote_merged`, ancestry only), with the whole
    batch as ``also_deleting`` so no branch vouches for another. An accepted branch is
    deleted under a lease on its proven tip (:func:`push_leased_deletes`) and reported with
    one report line (remote branch, short tip, holder). A refused
    name is reported in ``skipped`` with the reason and nothing is pushed for it.
    """
    proof, refused = judge_remote_branches(repo, config, default, names)
    tips = proof.tips
    gone: list[str] = []
    if tips:
        gone, push_refusals = push_leased_deletes(repo, config.remote, tips)
        refused += push_refusals
    return CleanupReport(
        skipped=tuple(refused),
        commands=tuple(
            _remote_delete_line(
                config.remote, name, tips[name], proof.evidence.get(name), proof.holders.get(name)
            )
            for name in gone
        ),
        deleted_remote=tuple(f"{config.remote}/{name}" for name in gone),
        unmerged_remote=proof.unmerged,
    )


def _remote_delete_line(
    remote: str, name: str, tip: str, evidence: str | None, holder: str | None
) -> str:
    """What a remote delete reports: a merged one its holder, any other proof its restore line.

    ``holder`` is the ref the proof rested on (the default or the integration line that
    holds every commit), so a merged delete prints no restore command. Any other
    evidence keeps the ``git push <remote> <sha>:refs/heads/<name>`` line, as its
    content is not held by ancestry.
    """
    if evidence == TIER_MERGED and holder:
        return f"{remote}/{name} at {tip[:12]}, held by {holder}"
    return f"git push {shlex.quote(remote)} {shlex.quote(f'{tip}:{branch_ref(name)}')}"


def render(report: CleanupReport) -> list[str]:
    """Human lines for a report; empty when there is nothing to say."""
    lines: list[str] = []
    for path in report.removed_worktrees:
        proof = report.removal_proofs.get(path)
        lines.append(f"Removed worktree: {path}" + (f" (proof: {proof})" if proof else ""))
    if report.deleted:
        lines.append(f"Deleted branch(es): {', '.join(report.deleted)}")
    for cleared in report.park_cleared:
        name, _, reason = cleared.partition(": ")
        lines.append(f"Park cleared: {name} ({reason})")
    if report.deleted_remote:
        lines.append(f"Deleted remote branch(es): {', '.join(report.deleted_remote)}")
    lines += [
        f"Removed local remote-tracking ref {ref} (no configured remote owns it; nothing pushed)"
        for ref in report.deleted_orphan_refs
    ]
    lines += [f"Skipped {line}" for line in report.skipped]
    if report.commands:
        lines.append("Commands:")
        lines += [f"  {command}" for command in report.commands]
    if report.stopped is not None:
        lines.append(f"Stopped: {report.stopped}")
    if report.remaining:
        lines.append(
            f"Remaining {len(report.remaining)} not yet deleted: "
            f"{preview_paths(report.remaining)}"
        )
    if report.next_command is not None:
        label = "Resume with" if report.remaining else "Apply with"
        lines.append(f"{label}: {report.next_command}")
    return lines


__all__ = [
    "BLOCKER_PREVIEW",
    "BULK_BATCH_SIZE",
    "CLEAN_STATES",
    "MERGED_TIERS",
    "REMOTE_CLEAN_STATES",
    "CleanupMode",
    "CleanupReport",
    "WorktreeBlockersFn",
    "blockers_line",
    "clean_sweep",
    "cleanup_after_merge",
    "cleanup_targets",
    "delete_if_merged",
    "delete_remote_branches",
    "judge_remote_branches",
    "linked_worktrees",
    "loose_untracked_blockers",
    "merge_target_qualifies",
    "policy_refusal",
    "preview_paths",
    "proven_remote_only",
    "remote_delete_advice",
    "removal_blockers",
    "removal_regenerable",
    "render",
    "split_check_failures",
    "sweep_clean_command",
    "sweep_clean_line",
    "worktree_blockers",
    "worktree_verdict_of",
    "would_delete_lines",
]
