# Security review: link index directory watch (Task 2.8)

Branch `perf-secret-link-index`, commits 842179691 and c0b665f42, reviewed against `origin/main`.
The question was whether any race or stale state lets the guard ALLOW a recursive read that the old full scan would have DENIED.

## Verdict: LEAK FOUND

A directory that is removed and recreated at the same path, while any process still holds a reference to the old directory (an open fd, or a process whose cwd is inside it), leaves the watched index holding the OLD directory's listing. The new directory is never armed or listed. Links created in it afterwards stay invisible to `link_reach` permanently: the watch keeps reporting itself trusted and no fallback runs. I reproduced it against the real classes, including end to end through `link_reach._Links.beneath`, which is what the guard consumes for `grep -R` / `find -L`. The full scan (`_verify_locked`, the same algorithm as `origin/main`) finds the link in the same tree.

## Findings

### L1 (leak, reproduced): directory replaced at the same path while a reference is held

- `src/claude_code_hooks_daemon/utils/link_index.py:409-411` (`_refresh`): a child path that is already in `self._listings` is assumed to be the same watched inode. It is neither re-armed nor re-listed, and its identity is never compared.
- `src/claude_code_hooks_daemon/utils/link_watch.py:217-218` with `link_index.py:378` and `link_watch.py:169` (`forget`): `gone` is keyed by PATH, not by watch descriptor. When the delayed `IN_DELETE_SELF` for the old inode finally arrives, `_drop_subtree(path)` deletes the listing that should describe the new directory. Nothing then lists the new directory again unless its parent changes.

Mechanism: rmdir sends `IN_DELETE` to the parent at once. `IN_DELETE_SELF` and `IN_IGNORED` for the removed directory come only when its last dentry reference is dropped. If a process holds the directory open or has its cwd there, the drain that sees the parent's DELETE and CREATE has no `gone` entry. The parent is re-listed, `sub` is still a child by name and already in `_listings`, so the new inode is skipped.

Reproduction (scratch driver `untracked/scratch/lwreview/drive.py`, cases A1-A3, B1-B2 and G; plus `e2e.py`):

```
build_link_index(tree); verify()
fd = open(tree/sub, O_DIRECTORY)        # or: a background process with cwd in tree/sub
rmdir tree/sub; mkdir tree/sub; ln -s <protected> tree/sub/x
verify()  -> links = []                 # full scan: ['sub/x']
close(fd); verify() -> links = []       # still leaks: delayed DELETE_SELF drops 'sub' by path
ln -s <protected> tree/sub/l2; verify() -> links = []
```

Observed output: `A1 ... LEAK watched_answer=[] full_scan=['sub/l']`, still LEAK after the fd closed (A2) and for later links (A3). The same happens with a forked child that has its cwd in `sub` (B1/B2). The end-to-end run through the cached `link_scan_for` and `_Links.beneath` printed `links seen by link_reach = []` on five verifications in a row. The control case with no held reference (C) is correct.

How an agent hits it: `(cd tree/sub && sleep 600) &`, then `rmdir tree/sub && mkdir tree/sub`, then any command that triggers a verification, then `ln -s <protected> tree/sub/x`, then `grep -R . tree` is allowed. Background dev servers, editors, file watchers and `tail -f` also hold directory references, so this can happen by accident as well.

Suggested fix direction (fail closed):

- In `_refresh`, lstat every surviving child and compare `(st_dev, st_ino)` with its stored listing identity. On a mismatch, drop the subtree and re-arm and re-list it. Alternatively, re-arm each surviving child and treat a changed wd as LOST.
- Key `gone` by wd, and drop a path only when `_wds[path]` is still that wd.
- The simplest safe stop-gap: treat any `IN_DELETE|IN_ISDIR` or `IN_CREATE|IN_ISDIR` whose child path is still in `_listings` after the parent re-list as `_Applied.LOST`.
- Add a regression test that holds an fd across the verification.

### R1 (risk, not reproducible here): a mount over a watched subdirectory produces no event

Mounting over `tree/sub` (bind or tmpfs) generates no inotify event on the parent or on `sub`. The watch stays on the covered inode, so links inside the mounted tree are never listed. The old scan saw the new `(st_dev, st_ino)` of the mountpoint on its per-directory lstat and re-listed. `watchable_filesystem` (`link_watch.py:268`) runs only at build (`link_index.py:533`), so a later mount is never re-checked either.

In this container (rootless podman, uid 0, `CapEff=0x800405fb`, no `CAP_SYS_ADMIN`), `mount` fails with EPERM and `unshare -m` is refused. `unshare -Urm` can mount, but only in a new namespace that neither the daemon nor its old scan sees, so it is not a regression here. So the developer's claim holds for this container. It does NOT hold for a host install running as real root or a privileged container, where the old scan caught this and the watch does not.

Fix direction: on each watched verify, compare `/proc/self/mountinfo` with the copy taken at build. One read, or `poll()` on the mountinfo fd for `POLLPRI`, which signals a mount-table change. Lose the watch on any change.

### R2 (risk, not tested): overlay is on the allowlist

`overlay` is listed at `link_watch.py:68`. inotify on overlayfs reports changes made through the overlay mount. It does not report changes written straight to the upper or lower directories from outside, which needs host access to the container storage. This container's `/` is overlay, while `/workspace` is a btrfs bind mount (watched correctly). I did not test overlay, because writes outside the repository are policy-blocked. This is low severity, but dropping `overlay` from the allowlist costs only speed.

### N1 (nit, latency, not a leak): no deadline or relist cap on new directories in `_refresh`

The pending loop in `_refresh` (`link_index.py:412`) has no deadline check and is not counted against `VERIFY_RELIST_CAP`. One verification after `npm install` or `cp -r` of a large tree lists every new directory synchronously, up to `BUILD_DIRECTORY_CAP`, while holding the index lock. This is not an allow path, but it can blow far past `VERIFY_DEADLINE_SECONDS`.

### N2 (nit): `IN_ATTRIB` is not watched

After `chmod 000` on a listed directory, the old scan re-listed it and answered `_UNLISTED` (stopped). The watched path answers from the earlier listing. Contents cannot change without an entry event, so the answer is still accurate. This is a behaviour difference, not a leak.

### Pre-existing, unchanged by this branch (noted for completeness)

- Hard links to a protected file are regular files and are never in the index. `grep -R` reads them under either version.
- The race between the answer and command execution (a link created after the verify) is the same as the old scan's.

## Checked and found sound

- Arm-before-list in both build and `_refresh`. A link created between arm and list is either listed or queued for the next drain (driver D, D2 OK).
- `IN_Q_OVERFLOW`, `IN_UNMOUNT`, `IN_MOVE_SELF`, any directory move (`IN_ISDIR` with `MOVED_FROM/TO`, which also covers `RENAME_EXCHANGE`), a read error, an empty read and a truncated header all return None, then `_lose_watch`, then the full scan.
- A link moved in from outside (`IN_MOVED_TO` without a FROM) is listed (E OK).
- Link targets are re-stat-ed on every watched answer (`_result_from_listings` calls `_link_kind` per link). A chained retarget is still reported as a link (F), and `link_reach` resolves it.
- Root replaced or ancestor renamed: the root dev/ino check, then lose, then the full scan. Root unreadable gives a stopped result.
- wd reuse: the kernel allocates inotify wds cyclically. Events for a forgotten wd are ignored (path None). A second path to one inode is refused in `arm`.
- Every unlistable directory, failed arm, cap or deadline ends in LOST (full scan), OVERFLOW (stopped) or DEADLINE (stopped). None returns a cached allow. A partial apply that hits the deadline drops the watch.
- Locking: all `DirectoryWatch` use is under `LinkIndex._lock`, or in the builder thread before publication. A replaced index is closed after the swap, and its `close` waits for any in-flight verify. The fd is `O_CLOEXEC`, and the daemon's `os.fork` calls are in the CLI daemonize path, before indexes exist.
- The branch's tests pass (60 passed). They do not cover L1.

Scratch drivers: `untracked/scratch/lwreview/drive.py`, `untracked/scratch/lwreview/e2e.py`. They are uncommitted, and all fake protected targets are under `untracked/scratch/lwreview/t-*/outside/`.
