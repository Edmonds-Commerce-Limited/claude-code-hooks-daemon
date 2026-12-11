"""Remove a claimed, archived tree; resume a leftover claim (Plan 00627 Task 3.4).

DESIGN.md section 5.2 step 6 and section 5.3. This module holds every
``unlink`` and ``rmdir`` of entry content (a test pins that). It removes only
after its own proof, never on a caller's word:

* the name is one claim (``.sweeping-<name>``), the store lock is held, the
  record handed in is the one the index holds, and it names this entry;
* the tree is walked, the archive verified against it with the recorded
  SHA-256, and the tree walked again; both walks must be identical, and the
  skipped special files must be the ones the record lists.

Removal is driven by that second listing, never by a fresh scan. Each name is
``lstat``-ed through its directory's descriptor and must still be the listed
inode before it goes; directories are opened ``O_NOFOLLOW`` and must stay on
the root's device and mount (a same-filesystem bind mount keeps ``st_dev``, so
the mount id is compared too). A name that is not listed makes ``rmdir`` fail,
which stops the removal. Any refusal leaves the rest under its claimed name.

A leftover claim is resumed by :func:`resume_claimed`: removed when an archive
recorded for it verifies against what is left (whole, or a partly removed
tree), and renamed back otherwise. Only a claim a sweep recorded with
:func:`record_claim` before its rename is resumed; any other ``.sweeping-*``
name is reported foreign and left alone.
"""

from __future__ import annotations

import errno
import logging
import os
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath

from claude_code_hooks_daemon.core.scratch_archive import (
    ArchiveRecord,
    ArchiveStore,
    StoreRefused,
)
from claude_code_hooks_daemon.core.scratch_archive_claim import (
    DEFAULT_MAX_DEPTH,
    Fingerprint,
    Node,
    TreeListing,
    WalkRefused,
    check_entry_name,
    fingerprint_of,
    kind_of,
    open_child_dir,
    walk_tree,
)
from claude_code_hooks_daemon.core.scratch_archive_pack import (
    PackRefused,
    TarDidNotRun,
    TarTool,
    VerifyFailed,
    members_of,
    refuse_unrestorable,
    verify,
    verify_remaining,
)

_LOG = logging.getLogger(__name__)

#: The proof id an adopted archive carries (an archive taken over from an earlier store).
_ADOPT_PROOF = "P6"

_FDINFO_PARTS = ("", "proc", "self", "fdinfo")
_MNT_ID = "mnt_id:"


class RemoveRefused(Exception):
    """Nothing more was removed; what is left stays under its claimed name."""


class ProofUnavailable(RemoveRefused):
    """The archive could not be checked at all (tar did not run); nothing was learned."""


@dataclass(frozen=True)
class Removed:
    """A claimed entry that is gone; ``link_target`` is set when the entry was a link."""

    claimed_name: str
    archive_id: str
    removed: int
    link_target: str | None
    partial: bool




@dataclass(frozen=True)
class _Proof:
    claimed_name: str
    record: ArchiveRecord
    listing: TreeListing
    partial: bool




def _index(store: ArchiveStore) -> tuple[ArchiveRecord, ...]:
    try:
        store.require_lock("remove")
        return store.read_index().records
    except StoreRefused as exc:
        raise RemoveRefused(str(exc)) from exc












def _walk(parent_fd: int, claimed_name: str, max_inodes: int, max_depth: int) -> TreeListing:
    try:
        return walk_tree(parent_fd, claimed_name, max_inodes=max_inodes, max_depth=max_depth)
    except WalkRefused as exc:
        raise RemoveRefused(f"the claimed tree cannot be walked: {exc}") from exc


def _prove(
    parent_fd: int,
    claimed_name: str,
    store: ArchiveStore,
    record: ArchiveRecord,
    *,
    tar: TarTool,
    max_inodes: int,
    max_depth: int,
    timeout: float,
    partial: bool,
    expected: Fingerprint | None = None,
) -> _Proof:
    """Walk, verify against the recorded SHA-256, walk again; refuse on any difference."""
    before = _walk(parent_fd, claimed_name, max_inodes, max_depth)
    if expected is not None and fingerprint_of(before) != expected:
        raise RemoveRefused("fingerprint changed since the claim")
    try:
        refuse_unrestorable(before, claimed_name)
        members = members_of(before, claimed_name)
    except PackRefused as exc:
        raise RemoveRefused(str(exc)) from exc
    skipped, recorded = set(members.skipped), set(record.skipped)
    if partial and not skipped <= recorded:
        raise RemoveRefused("special files the record does not list")
    if not partial and (skipped != recorded or members.counts != dict(record.counts)):
        raise RemoveRefused("the tree's special files or counts differ from the record")
    check = verify_remaining if partial else verify
    # The layout comes from the record's proof, never from the archive's content.
    adopted_root = (
        PurePosixPath(record.original_path).name if _ADOPT_PROOF in record.proof_ids else None
    )
    try:
        verified = check(
            parent_fd,
            claimed_name,
            store,
            record.archive_id,
            tar=tar,
            max_inodes=max_inodes,
            max_depth=max_depth,
            expected_sha256=record.sha256,
            timeout=timeout,
            adopted_root=adopted_root,
        )
    except TarDidNotRun as exc:
        raise ProofUnavailable(f"archive {record.archive_id} was not checked: {exc}") from exc
    except VerifyFailed as exc:
        raise RemoveRefused(f"archive {record.archive_id} does not verify: {exc}") from exc
    after = _walk(parent_fd, claimed_name, max_inodes, max_depth)
    if after.nodes != before.nodes or verified.members != members.names:
        raise RemoveRefused("the claimed tree changed while it was verified")
    return _Proof(claimed_name=claimed_name, record=record, listing=after, partial=partial)


def _lstat_at(dir_fd: int, name: str) -> os.stat_result:
    try:
        return os.lstat(name, dir_fd=dir_fd)
    except OSError as exc:
        raise RemoveRefused(f"cannot lstat {name!r}: {exc}") from exc


def _mount_id(fd: int) -> int:
    """The mount id of an open descriptor, from procfs; refuse when it cannot be read."""
    path = "/".join((*_FDINFO_PARTS, str(fd)))
    try:
        with open(path, encoding="ascii") as handle:
            for line in handle:
                if line.startswith(_MNT_ID):
                    return int(line[len(_MNT_ID) :].strip())
    except (OSError, ValueError) as exc:
        raise RemoveRefused(f"cannot read the mount id: {exc}") from exc
    raise RemoveRefused("no mount id for a descriptor")


def _require_listed(info: os.stat_result, node: Node) -> None:
    """The name must still be the listed inode; directories are matched by identity only."""
    same = (kind_of(info.st_mode), info.st_ino, info.st_dev) == (node.kind, node.ino, node.dev)
    if same and node.kind != "dir":
        same = (info.st_nlink, info.st_ctime_ns, info.st_mtime_ns, info.st_size) == (
            node.nlink,
            node.ctime_ns,
            node.mtime_ns,
            node.size,
        )
    if not same:
        raise RemoveRefused(f"{node.rel or 'the entry'!r} changed since it was verified")


def _open_listed_dir(dir_fd: int, name: str, info: os.stat_result, mount: int) -> int:
    try:
        fd = open_child_dir(dir_fd, name, info)
    except WalkRefused as exc:
        raise RemoveRefused(str(exc)) from exc
    try:
        if _mount_id(fd) != mount:
            raise RemoveRefused(f"{name!r} is on another mount")
    except RemoveRefused:
        os.close(fd)
        raise
    return fd


def _delete(dir_fd: int, name: str, *, directory: bool, inside: bool) -> None:
    """Remove one listed name. ``EACCES`` inside the tree adds u+wx through ``dir_fd`` once."""
    for attempt in (1, 2):
        try:
            if directory:
                os.rmdir(name, dir_fd=dir_fd)
            else:
                os.unlink(name, dir_fd=dir_fd)
            return
        except PermissionError as exc:
            if attempt == 2 or not inside or exc.errno != errno.EACCES:
                raise RemoveRefused(f"cannot remove {name!r}: {exc}") from exc
            try:
                mode = stat.S_IMODE(os.fstat(dir_fd).st_mode)
                os.fchmod(dir_fd, mode | stat.S_IWUSR | stat.S_IXUSR)
            except OSError as chmod_exc:
                raise RemoveRefused(f"cannot make a directory writable: {chmod_exc}") from exc
        except OSError as exc:
            raise RemoveRefused(f"cannot remove {name!r}: {exc}") from exc


def _children(listing: TreeListing) -> dict[str, list[Node]]:
    found: dict[str, list[Node]] = {}
    for node in listing.nodes[1:]:
        parent = node.rel.rpartition("/")[0]
        found.setdefault(parent, []).append(node)
    return found


def _fsync(dir_fd: int) -> None:
    try:
        os.fsync(dir_fd)
    except OSError as exc:
        raise RemoveRefused(f"cannot fsync the parent directory: {exc}") from exc


def _readlink(dir_fd: int, name: str) -> str:
    try:
        return os.readlink(name, dir_fd=dir_fd)
    except OSError as exc:
        raise RemoveRefused(f"cannot read the link {name!r}: {exc}") from exc


def _remove(parent_fd: int, proof: _Proof, *, max_depth: int) -> Removed:
    name = proof.claimed_name
    root = proof.listing.root
    info = _lstat_at(parent_fd, name)
    if root.kind != "dir":
        _require_listed(info, root)
        target = _readlink(parent_fd, name) if root.kind == "symlink" else None
        _delete(parent_fd, name, directory=False, inside=False)
        _fsync(parent_fd)
        return Removed(name, proof.record.archive_id, 1, target, proof.partial)
    _require_listed(info, root)
    mount = _mount_id(parent_fd)
    children = _children(proof.listing)
    removed = 0
    stack: list[tuple[int, str, Iterator[Node]]] = []
    try:
        root_fd = _open_listed_dir(parent_fd, name, info, mount)
        stack.append((root_fd, "", iter(children.get("", []))))
        while stack:
            fd, rel, pending = stack[-1]
            node = next(pending, None)
            if node is None:
                stack.pop()
                os.close(fd)
                if stack:
                    leaf = rel.rpartition("/")[2]
                    _delete(stack[-1][0], leaf, directory=True, inside=True)
                else:
                    _delete(parent_fd, name, directory=True, inside=False)
                removed += 1
                continue
            leaf = node.rel.rpartition("/")[2]
            info = _lstat_at(fd, leaf)
            _require_listed(info, node)
            if node.kind != "dir":
                _delete(fd, leaf, directory=False, inside=True)
                removed += 1
                continue
            if len(stack) >= max_depth:
                raise RemoveRefused(f"{node.rel!r} is deeper than {max_depth} (depth cap)")
            child_fd = _open_listed_dir(fd, leaf, info, mount)
            stack.append((child_fd, node.rel, iter(children.get(node.rel, []))))
    finally:
        for fd, _rel, _pending in stack:
            os.close(fd)
    _fsync(parent_fd)
    return Removed(name, proof.record.archive_id, removed, None, proof.partial)




def delete_unarchived(parent_fd: int, name: str, *, max_depth: int = DEFAULT_MAX_DEPTH) -> int:
    """Remove top-level entry ``name`` under ``parent_fd`` with no archive; the count removed.

    The size gate and the merged-worktree disposal (Plan 00657) delete a tree that
    is too large to archive, so nothing is walked into a listing first: each
    directory is read once through its descriptor, each name is ``lstat``-ed and
    never followed, directories are opened ``O_NOFOLLOW`` and must stay on the
    root's mount. The caller holds no store lock and has already decided the entry
    may go (keep marker, liveness); this proves nothing about it. Raises
    :class:`RemoveRefused` when a name vanishes, changes kind or cannot be removed.
    """
    check_entry_name(name)
    info = _lstat_at(parent_fd, name)
    if not stat.S_ISDIR(info.st_mode):
        _delete(parent_fd, name, directory=False, inside=False)
        _fsync(parent_fd)
        return 1
    mount = _mount_id(parent_fd)
    removed = 0
    stack: list[tuple[int, list[tuple[str, bool]], str]] = []
    try:
        root_fd = _open_listed_dir(parent_fd, name, info, mount)
        stack.append((root_fd, _list_children(root_fd), name))
        while stack:
            fd, pending, own_name = stack[-1]
            if not pending:
                stack.pop()
                os.close(fd)
                if stack:
                    _delete(stack[-1][0], own_name, directory=True, inside=True)
                else:
                    _delete(parent_fd, name, directory=True, inside=False)
                removed += 1
                continue
            leaf, is_dir = pending.pop()
            child = _lstat_at(fd, leaf)
            if stat.S_ISDIR(child.st_mode) != is_dir:
                raise RemoveRefused(f"{leaf!r} changed kind while it was removed")
            if not is_dir:
                _delete(fd, leaf, directory=False, inside=True)
                removed += 1
                continue
            if len(stack) >= max_depth:
                raise RemoveRefused(f"{leaf!r} is deeper than {max_depth} (depth cap)")
            child_fd = _open_listed_dir(fd, leaf, child, mount)
            stack.append((child_fd, _list_children(child_fd), leaf))
    finally:
        for fd, _pending, _own in stack:
            os.close(fd)
    _fsync(parent_fd)
    return removed


def _list_children(dir_fd: int) -> list[tuple[str, bool]]:
    """``(name, is_directory)`` of each child of ``dir_fd``, links counted as non-directories."""
    try:
        with os.scandir(dir_fd) as listing:
            return [(each.name, each.is_dir(follow_symlinks=False)) for each in listing]
    except OSError as exc:
        raise RemoveRefused(f"cannot list a directory: {exc}") from exc


