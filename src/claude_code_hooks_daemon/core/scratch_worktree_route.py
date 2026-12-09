"""The agent route for detached worktrees under scratch and ``untracked/wt*`` (issue #608).

Agents leave registered worktrees with a detached HEAD under the scratch root and in
``untracked/wt*`` directories. ``branch-sweep`` skips them (no branch) and
``worktree-reap`` knows only agent worktrees, so nothing cleared them. Every step
here is agent-runnable; none needs a human:

- :func:`find_detached` lists the project's detached worktrees in those places.
- :func:`judge` skips one a ``.scratch-keep`` pins or a live process works in, and
  otherwise asks :func:`worktree_proof` whether nothing in it can be lost: its HEAD,
  every HEAD-reflog commit and every per-worktree ref are held by a shared ref, no
  tracked change, no untracked file and no nested repository (ignored ones included).
- A proven one is removed by :func:`remove_proven`: ``git worktree remove`` with no
  force, so git refuses anything dirty a second time.
- An unproven one goes to the reviewed route: ``scratch-sweep request --worktree``
  records a request whose prompt an Opus reviewer judges, and ``apply --reviewed``
  hands each approved worktree to :func:`archive_worktree`, which packs the whole tree
  restorably into the scratch archive store, removes it and prunes its record.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Final

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.branch_cleanup import worktree_blockers
from claude_code_hooks_daemon.core.scratch_archive import (
    ArchiveRecord,
    ArchiveStore,
    StoreRefused,
    new_archive_id,
)
from claude_code_hooks_daemon.core.scratch_archive_claim import (
    DEFAULT_MAX_DEPTH,
    Claimed,
    ClaimRefused,
    ClaimStuck,
    RenamedBack,
    WalkRefused,
    claim,
    fingerprint_of,
    open_dir,
    release,
    walk_tree,
)
from claude_code_hooks_daemon.core.scratch_archive_pack import PackRefused, TarTool, pack
from claude_code_hooks_daemon.core.scratch_archive_remove import (
    RemoveRefused,
    record_claim,
    remove_claimed,
)
from claude_code_hooks_daemon.core.scratch_repos import read_small_regular_file
from claude_code_hooks_daemon.core.scratch_review import EntryFacts, entry_git_state
from claude_code_hooks_daemon.core.scratch_verdict import keep_marker_present
from claude_code_hooks_daemon.core.scratch_worktree_release import WorktreeRelease, worktree_hold
from claude_code_hooks_daemon.utils.birth_time import birth_stamp
from claude_code_hooks_daemon.utils.git_repo import GitResult, parse_worktree_porcelain, run_git
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to, path_relative_to

#: The agent command that runs this route.
ROUTE_COMMAND: Final[str] = "hooks-daemon scratch-sweep worktrees --apply"
#: The request command for the worktrees the route could not prove.
REQUEST_COMMAND: Final[str] = (
    "hooks-daemon scratch-sweep request --worktree {ids} --reason '<why they can go>'"
)
#: The verdict a worktree request records for each entry.
UNPROVEN_VERDICT: Final[str] = "UNPROVEN WORKTREE"
#: The archive verdict (and retention class) of a reviewed worktree archive.
ARCHIVE_VERDICT: Final[str] = "UNCERTAIN"
#: Where the commits an archived worktree's record alone held are pinned.
PIN_PREFIX: Final[str] = "refs/scratch-archive/"
#: The copy of the worktree's git record packed inside the archived tree.
ADMIN_COPY: Final[str] = ".scratch-archive-worktree-record"
#: The manifest packed inside the archived tree: the pins and the restore commands.
MANIFEST: Final[str] = ".scratch-archive-worktree.json"
_PIN_AUTHOR: Final[str] = "hooks-daemon scratch-sweep"
_PIN_EMAIL: Final[str] = "scratch-sweep@hooks-daemon.invalid"
#: Directories walked for a nested repository before the scan gives up (and holds).
MAX_SCAN_NODES: Final[int] = 200_000

_UNTRACKED: Final[str] = "untracked"
_SCRATCH: Final[str] = "scratch"
_WT_PREFIX: Final[str] = "wt"
_GIT_MARKER: Final[str] = ".git"
_GITDIR_PREFIX: Final[str] = "gitdir:"
_PER_WORKTREE_REFS: Final[tuple[str, ...]] = ("refs/worktree/", "refs/bisect/", "refs/rewritten/")
_STATUS_PATH_OFFSET: Final[int] = 3
_SECONDS_PER_HOUR: Final[float] = 3600.0
_NS_PER_SECOND: Final[float] = 1e9

GitRunner = Callable[..., GitResult]
#: Why a live process holds a path, or "" when none does.
LiveCheck = Callable[[Path], str]


class WorktreeRouteError(RuntimeError):
    """A worktree could not be described or archived; the message says why."""


@dataclass(frozen=True)
class Candidate:
    """One detached worktree of the project under scratch or ``untracked/wt*``."""

    path: Path
    head: str
    #: The worktree's record name (``<common>/worktrees/<id>``): unique, no slash.
    record_id: str


@dataclass(frozen=True)
class Judgement:
    """What the route does with one candidate."""

    candidate: Candidate
    #: Why it is left alone this run (a keep marker, a live process); "" when it is not.
    skip: str
    #: Why it is not proven safe (so it goes to review); "" when proven.
    hold: str


def _place(main: Path, path: Path) -> bool:
    """Whether ``path`` lies under ``<main>/untracked/scratch/`` or ``<main>/untracked/wt*``."""
    untracked = Path(os.path.realpath(main / _UNTRACKED))
    real = Path(os.path.realpath(path))
    if real == untracked or not path_is_relative_to(real, untracked):
        return False
    parts = path_relative_to(real, untracked).parts
    return (parts[0] == _SCRATCH and len(parts) > 1) or parts[0].startswith(_WT_PREFIX)


def _record_id(path: Path) -> str:
    """The record id the worktree's ``.git`` file names, or its directory name."""
    raw = read_small_regular_file(path / _GIT_MARKER)
    text = raw.decode("utf-8", errors="replace").strip() if raw is not None else ""
    if text.startswith(_GITDIR_PREFIX):
        return Path(text[len(_GITDIR_PREFIX) :].strip()).name
    return path.name


def find_detached(project_root: Path, runner: GitRunner = run_git) -> list[Candidate]:
    """Every detached, unlocked worktree of the project under scratch or ``untracked/wt*``.

    Raises:
        WorktreeRouteError: If git cannot list the project's worktrees.
    """
    listing = runner(project_root, "worktree", "list", "--porcelain")
    if listing.returncode != 0:
        raise WorktreeRouteError(f"git worktree list failed: {listing.stderr.strip()}")
    records = parse_worktree_porcelain(listing.stdout)
    if not records:
        raise WorktreeRouteError("git listed no worktree of the project")
    main = records[0].path
    return [
        Candidate(record.path, record.head or "", _record_id(record.path))
        for record in records[1:]
        if record.branch is None
        and not record.bare
        and not record.locked
        and not record.prunable
        and _place(main, record.path)
    ]


def _nested_repository(top: Path, max_nodes: int) -> str:
    """The first nested ``.git`` below ``top`` (relative), "" for none; links never followed.

    Raises:
        WorktreeRouteError: If the tree holds more than ``max_nodes`` directories.
    """
    pending = [top]
    seen = 0
    while pending:
        directory = pending.pop()
        seen += 1
        if seen > max_nodes:
            raise WorktreeRouteError(f"more than {max_nodes} directories to scan")
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.name == _GIT_MARKER and directory != top:
                    return path_relative_to(Path(directory), top).as_posix()
                if entry.is_dir(follow_symlinks=False) and entry.name != _GIT_MARKER:
                    pending.append(Path(entry.path))
    return ""


def _per_worktree_hold(run: GitRunner) -> str:
    """A hold when a per-worktree ref (pruned with the record) holds an unshared commit."""
    refs = run("for-each-ref", "--format=%(objectname) %(refname)", *_PER_WORKTREE_REFS)
    if refs.returncode != 0:
        return "its per-worktree refs could not be listed"
    excludes = [f"--exclude={prefix}*" for prefix in _PER_WORKTREE_REFS]
    for line in refs.stdout.splitlines():
        sha, _, ref = line.partition(" ")
        unshared = run("rev-list", "--max-count=1", sha, "--not", *excludes, "--all")
        if unshared.returncode != 0 or unshared.stdout.strip():
            return f"its ref {ref} holds a commit no shared ref holds"
    return ""


def worktree_proof(
    path: Path,
    runner: GitRunner = run_git,
    *,
    regenerable: Sequence[str] = (),
    max_nodes: int = MAX_SCAN_NODES,
) -> str:
    """Why the worktree at ``path`` is not proven safe to remove; "" when it is.

    ``git worktree remove`` deletes ignored files too, so every ignored entry must lie
    under a ``regenerable`` glob (``branches.cleanup_after_merge.regenerable``), as
    ``branch-sweep --clean`` requires (:func:`worktree_blockers`).
    """

    def run(*args: str) -> GitResult:
        return runner(path, *args)

    hold = worktree_hold(run) or _per_worktree_hold(run)
    if hold:
        return hold if hold.startswith("its ") else f"it {hold}"
    blockers = worktree_blockers(path, regenerable)
    if blockers:
        return (
            f"it holds {len(blockers)} path(s) a removal would lose, first {blockers[0]} "
            "(untracked, or ignored and not regenerable)"
        )
    try:
        nested = _nested_repository(path, max_nodes)
    except (OSError, WorktreeRouteError) as exc:
        return f"it could not be scanned for nested repositories ({exc})"
    if nested:
        return f"it holds a nested repository at {nested}"
    return ""


def judge(
    candidate: Candidate,
    *,
    live: LiveCheck,
    regenerable: Sequence[str] = (),
    runner: GitRunner = run_git,
) -> Judgement:
    """Skip a pinned or live worktree; otherwise prove it or name its hold."""
    if keep_marker_present(candidate.path):
        return Judgement(candidate, "a .scratch-keep pins it", "")
    holder = live(candidate.path)
    if holder:
        return Judgement(candidate, holder, "")
    return Judgement(candidate, "", worktree_proof(candidate.path, runner, regenerable=regenerable))


def remove_proven(project_root: Path, candidate: Candidate, runner: GitRunner = run_git) -> str:
    """``git worktree remove`` (never forced) a proven worktree; "" on success, else why not."""
    result = runner(
        project_root, "worktree", "remove", str(candidate.path), timeout=Timeout.GIT_WORKTREE
    )
    if result.returncode != 0:
        return f"git worktree remove refused: {result.stderr.strip()}"
    return ""


def prune_records(project_root: Path) -> str:
    """Prune stale worktree records (sparing another side's); returns a note."""
    return WorktreeRelease(project_root).prune()


@dataclass(frozen=True)
class ArchiveSettings:
    """Where and how :func:`archive_worktree` packs."""

    project_root: Path
    checkout: str
    tar: TarTool
    max_inodes: int
    clock: Callable[[], datetime]
    retention_hours: Mapping[str, float]
    max_depth: int = DEFAULT_MAX_DEPTH


@dataclass(frozen=True)
class ArchiveOutcome:
    """The archive id of a packed and removed worktree, or why it was not."""

    archive_id: str = ""
    error: str = ""


def original_prefix(project_root: Path, candidate: Candidate) -> str:
    """The worktree's parent directory, from the project (an archive's root)."""
    parent = Path(os.path.realpath(candidate.path.parent))
    return path_relative_to(parent, Path(os.path.realpath(project_root))).as_posix()


def restore_command(prefix: str, archive_id: str, name: str) -> str:
    """The commands that put an archived worktree back: its files, then its git record."""
    return (
        f"hooks-daemon scratch-sweep --root {prefix} restore {archive_id} && "
        f"hooks-daemon scratch-sweep worktrees --reattach {prefix}/{name}"
    )


def _git(cwd: Path, *args: str) -> str:
    result = run_git(cwd, *args)
    if result.returncode != 0:
        raise WorktreeRouteError(f"git {args[0]} failed: {result.stderr.strip()[:200]}")
    return result.stdout.strip()


def pin_worktree(project_root: Path, candidate: Candidate, archive_id: str) -> dict[str, str]:
    """Pin every commit the worktree's record alone holds under ``refs/scratch-archive/<id>/``.

    Pruning the record deletes its HEAD, index, HEAD reflog and per-worktree refs, so
    each is pinned in the shared ref store first: ``head``, ``reflog-N``, ``index`` (the
    staged tree as a commit whose parent is HEAD) and ``worktree/<name>``. Returns
    ref -> sha.

    Raises:
        WorktreeRouteError: If git cannot read or write one of them.
    """
    path = candidate.path
    prefix = f"{PIN_PREFIX}{archive_id}/"
    head = _git(path, "rev-parse", "--verify", "HEAD^{commit}")
    pins = {f"{prefix}head": head}
    reflog = run_git(path, "log", "-g", "--format=%H", "HEAD")
    shas = reflog.stdout.split() if reflog.returncode == 0 else []
    for index, sha in enumerate(dict.fromkeys(shas)):
        pins[f"{prefix}reflog-{index}"] = sha
    tree = _git(path, "write-tree")
    pins[f"{prefix}index"] = _git(
        path,
        "-c",
        f"user.name={_PIN_AUTHOR}",
        "-c",
        f"user.email={_PIN_EMAIL}",
        "commit-tree",
        tree,
        "-p",
        head,
        "-m",
        f"staged index of the archived worktree {candidate.record_id}",
    )
    listing = _git(path, "for-each-ref", "--format=%(objectname) %(refname)", *_PER_WORKTREE_REFS)
    for line in filter(None, listing.splitlines()):
        sha, _, ref = line.partition(" ")
        pins[f"{prefix}worktree/{ref.removeprefix('refs/')}"] = sha
    for ref, sha in pins.items():
        _git(project_root, "update-ref", ref, sha)
    return pins


def _unpin(project_root: Path, pins: Mapping[str, str]) -> None:
    """Drop the pins of an archive that was not made (its worktree is still in place)."""
    for ref in pins:
        result = run_git(project_root, "update-ref", "-d", ref)
        if result.returncode != 0:
            raise WorktreeRouteError(f"pin {ref} not removed: {result.stderr.strip()[:200]}")


def _stage_restore_kit(
    candidate: Candidate, archive_id: str, pins: Mapping[str, str], prefix: str
) -> None:
    """Copy the worktree's git record into the tree and write the manifest beside it.

    Both are packed with the tree, so a restore brings back the record whole (HEAD,
    index, reflog, per-worktree refs) and :func:`reattach_worktree` re-registers it.
    """
    admin = Path(_git(candidate.path, "rev-parse", "--absolute-git-dir"))
    shutil.copytree(admin, candidate.path / ADMIN_COPY, symlinks=True)
    manifest = {
        "archive_id": archive_id,
        "record_id": candidate.record_id,
        "head": pins[f"{PIN_PREFIX}{archive_id}/head"],
        "pins": dict(pins),
        "restore": restore_command(prefix, archive_id, candidate.path.name),
        "by_hand": (
            f"git worktree add --detach <path> {PIN_PREFIX}{archive_id}/head, then "
            f"git read-tree {PIN_PREFIX}{archive_id}/index in it"
        ),
    }
    (candidate.path / MANIFEST).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")


def _unstage_restore_kit(path: Path) -> None:
    if (path / ADMIN_COPY).is_dir():
        shutil.rmtree(path / ADMIN_COPY)
    (path / MANIFEST).unlink(missing_ok=True)


def reattach_worktree(project_root: Path, path: Path) -> str:
    """Re-register a restored worktree from the record packed with it; "" on success.

    The record copy goes back to ``<common>/worktrees/<id>`` with its ``gitdir``
    pointing at ``path``, so HEAD, index, reflog and per-worktree refs are as they were.
    """
    manifest_path = path / MANIFEST
    if not manifest_path.is_file() or not (path / ADMIN_COPY).is_dir():
        return f"{path} holds no archived-worktree manifest ({MANIFEST})"
    try:
        manifest = json.loads(manifest_path.read_text())
        record_id = str(manifest["record_id"])
        head = str(manifest["head"])
    except (OSError, ValueError, KeyError) as exc:
        return f"{manifest_path} is unreadable: {exc}"
    if not record_id or "/" in record_id or record_id in {".", ".."}:
        return f"{manifest_path} names no usable record id"
    try:
        common = Path(_git(project_root, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    except WorktreeRouteError as exc:
        return str(exc)
    admin = common / "worktrees" / record_id
    if os.path.lexists(admin):
        return (
            f"the worktree record {record_id} exists again: re-add it by hand from {manifest_path}"
        )
    try:
        shutil.copytree(path / ADMIN_COPY, admin, symlinks=True)
        (admin / "gitdir").write_text(f"{path / _GIT_MARKER}\n")
        (path / _GIT_MARKER).write_text(f"{_GITDIR_PREFIX} {admin}\n")
    except OSError as exc:
        return f"the record could not be put back: {exc}"
    found = run_git(path, "rev-parse", "HEAD")
    if found.returncode != 0 or found.stdout.strip() != head:
        return f"the reattached worktree's HEAD is not {head}"
    _unstage_restore_kit(path)
    return ""


def archive_worktree(
    store: ArchiveStore, candidate: Candidate, settings: ArchiveSettings, *, live: LiveCheck
) -> ArchiveOutcome:
    """Pack the whole worktree restorably, remove it, then prune its record.

    The caller holds ``store.lock()``. The claim, pack, record and remove steps are the
    scratch sweep's own, so a crash leaves what a sweep crash leaves: a recorded claim
    the next apply resumes.
    """
    holder = live(candidate.path)
    if keep_marker_present(candidate.path) or holder:
        return ArchiveOutcome(error=holder or "a .scratch-keep pins it")
    try:
        WorktreeRelease(settings.project_root).mark(candidate.path)
    except (OSError, RuntimeError) as exc:
        return ArchiveOutcome(error=f"not marked as this side's worktree: {exc}")
    prefix = original_prefix(settings.project_root, candidate)
    archive_id = new_archive_id()
    try:
        pins = pin_worktree(settings.project_root, candidate, archive_id)
    except WorktreeRouteError as exc:
        return ArchiveOutcome(error=str(exc))
    try:
        _stage_restore_kit(candidate, archive_id, pins, prefix)
        _pack_and_remove(store, candidate, settings, prefix, live, archive_id)
    except (WorktreeRouteError, OSError) as exc:
        _unstage_restore_kit(candidate.path)
        _unpin(settings.project_root, pins)
        return ArchiveOutcome(error=str(exc))
    note = prune_records(settings.project_root)
    if "not pruned" in note:
        return ArchiveOutcome(archive_id, note)
    return ArchiveOutcome(archive_id)


def _pack_and_remove(
    store: ArchiveStore,
    candidate: Candidate,
    settings: ArchiveSettings,
    prefix: str,
    live: LiveCheck,
    archive_id: str,
) -> str:
    name = candidate.path.name
    parent_fd = open_dir(candidate.path.parent)
    try:
        try:
            expected = fingerprint_of(
                walk_tree(
                    parent_fd, name, max_inodes=settings.max_inodes, max_depth=settings.max_depth
                )
            )
            record_claim(
                store,
                expected,
                parent_fd=parent_fd,
                name=name,
                archive_id=archive_id,
                original_path=str(PurePosixPath(prefix) / name),
                checkout=settings.checkout,
                at=settings.clock(),
            )
            claimed = claim(
                parent_fd,
                name,
                expected,
                max_inodes=settings.max_inodes,
                max_depth=settings.max_depth,
                liveness_check=lambda: live(candidate.path) or None,
            )
        except (WalkRefused, ClaimRefused, ClaimStuck, StoreRefused, OSError, ValueError) as exc:
            raise WorktreeRouteError(f"not claimed: {exc}") from exc
        if isinstance(claimed, RenamedBack):
            raise WorktreeRouteError(f"renamed back: {claimed.reason}")
        try:
            return _archive_claimed(store, claimed, archive_id, settings, prefix, name)
        finally:
            claimed.close()
    finally:
        os.close(parent_fd)


def _archive_claimed(
    store: ArchiveStore,
    claimed: Claimed,
    archive_id: str,
    settings: ArchiveSettings,
    prefix: str,
    name: str,
) -> str:
    try:
        packed = pack(
            claimed,
            store,
            archive_id,
            tar=settings.tar,
            max_inodes=settings.max_inodes,
            max_depth=settings.max_depth,
        )
    except (PackRefused, OSError) as exc:
        try:
            back = release(claimed, f"pack refused: {exc}")
        except ClaimStuck as stuck:
            raise WorktreeRouteError(f"stuck after a refused pack: {stuck}") from stuck
        raise WorktreeRouteError(f"renamed back: {back.reason}") from exc
    packed_at = settings.clock()
    record = ArchiveRecord(
        archive_id=packed.archive_id,
        original_path=str(PurePosixPath(prefix) / name),
        checkout=settings.checkout,
        verdict=ARCHIVE_VERDICT,
        proof_ids=(),
        packed_at=packed_at.isoformat(),
        expires_at=(
            packed_at + timedelta(hours=settings.retention_hours[ARCHIVE_VERDICT])
        ).isoformat(),
        counts=dict(packed.counts),
        archive_size=packed.size,
        sha256=packed.sha256,
        skipped=packed.skipped,
        restore_command=restore_command(prefix, packed.archive_id, name),
    )
    try:
        store.append(record)
        remove_claimed(
            claimed.parent_fd,
            claimed.claimed_name,
            store,
            record,
            tar=settings.tar,
            max_inodes=settings.max_inodes,
            max_depth=settings.max_depth,
            clock=settings.clock,
            retention_hours=settings.retention_hours,
            expected=claimed.fingerprint,
        )
    except (StoreRefused, RemoveRefused, OSError) as exc:
        raise WorktreeRouteError(
            f"archived as {packed.archive_id} but left claimed: {exc}"
        ) from exc
    return packed.archive_id


def entry_facts(candidate: Candidate, hold: str, *, now: float, max_inodes: int) -> EntryFacts:
    """The reviewer's facts for an unproven worktree, bound to the inode read now.

    Raises:
        WorktreeRouteError: If the tree cannot be walked or its birth time read.
    """
    parent_fd = open_dir(candidate.path.parent)
    try:
        try:
            listing = walk_tree(parent_fd, candidate.path.name, max_inodes=max_inodes)
            stamp = birth_stamp(parent_fd, candidate.path.name)
        except (WalkRefused, OSError) as exc:
            raise WorktreeRouteError(f"{candidate.record_id}: not walked: {exc}") from exc
    finally:
        os.close(parent_fd)
    if stamp is None:
        raise WorktreeRouteError(f"{candidate.record_id}: its birth time cannot be read")
    nodes = listing.nodes
    newest = max((node.mtime_ns for node in nodes), default=stamp.birth_ns)
    return EntryFacts(
        name=candidate.record_id,
        verdict=UNPROVEN_VERDICT,
        size_bytes=sum(node.size for node in nodes if node.kind == "file"),
        files=sum(1 for node in nodes if node.kind == "file"),
        directories=sum(1 for node in nodes if node.kind == "dir"),
        age_hours=max(0.0, now - stamp.birth_ns / _NS_PER_SECOND) / _SECONDS_PER_HOUR,
        idle_hours=max(0.0, now - newest / _NS_PER_SECOND) / _SECONDS_PER_HOUR,
        referenced=False,
        git=f"{entry_git_state(candidate.path)}; not proven: {hold}",
        stamp=(stamp.dev, stamp.ino, stamp.birth_ns),
        path=str(candidate.path),
    )


def stamp_matches(candidate: Candidate, facts: EntryFacts) -> bool:
    """Whether the worktree on disk is still the inode the request read."""
    try:
        parent_fd = open_dir(candidate.path.parent)
    except OSError:
        return False
    try:
        stamp = birth_stamp(parent_fd, candidate.path.name)
    except OSError:
        return False
    finally:
        os.close(parent_fd)
    return stamp is not None and (stamp.dev, stamp.ino, stamp.birth_ns) == facts.stamp


__all__ = [
    "ADMIN_COPY",
    "ARCHIVE_VERDICT",
    "MANIFEST",
    "MAX_SCAN_NODES",
    "PIN_PREFIX",
    "REQUEST_COMMAND",
    "ROUTE_COMMAND",
    "UNPROVEN_VERDICT",
    "ArchiveOutcome",
    "ArchiveSettings",
    "Candidate",
    "Judgement",
    "LiveCheck",
    "WorktreeRouteError",
    "archive_worktree",
    "entry_facts",
    "find_detached",
    "judge",
    "original_prefix",
    "pin_worktree",
    "prune_records",
    "reattach_worktree",
    "remove_proven",
    "restore_command",
    "stamp_matches",
    "worktree_proof",
]
