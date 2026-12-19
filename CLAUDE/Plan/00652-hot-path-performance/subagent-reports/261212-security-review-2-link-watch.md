# Security review 2: link index directory watch (Task 2.8)

Branch `perf-secret-link-index` at 1ac85f81c, whole feature reviewed (`git diff origin/main...HEAD`): `utils/link_watch.py`, `utils/link_index.py`, the `link_reach` and `secret_file_matching` consumers, the four new test files and `tests/unit/utils/conftest.py`, PLAN.md Task 2.8, and journal decisions 031613Z and 034813Z.
The question: can the watched index ALLOW a recursive read that the full scan (`_verify_locked`) would DENY?

## Verdict: LEAK FOUND (conditional)

The five fixes from review 1 all hold under reproduction. The filesystem allowlist that R1/R2 depend on (`watchable_filesystem`) can still be bypassed in two ways:

- it judges the root by its TEXT, not by the filesystem the directories actually live on;
- it reads the mount table BEFORE the descriptor whose poll is meant to catch later mounts is opened.

Either way the watch ends up armed on an overlay, and a write straight to the layer stays invisible for good: every verify answers `complete=True` with no link, while the full scan finds it. I reproduced both end to end against the real classes, in a user and mount namespace (`unshare -Urm`). Both need the ability to mount a filesystem the daemon can see, with a type off the allowlist (overlay, FUSE, NFS, ...). The daemon's namespace in this container cannot do that: there is no CAP_SYS_ADMIN and no `/dev/fuse`. A host install where the agent's user has `fusermount3`, or a privileged container, can. That is the same precondition the coordinator accepted as worth fixing for R1.

Driver: `untracked/scratch/review2/drive.py` (uncommitted). Every protected target is a fake file under `untracked/scratch/review2/t/outside/`.

## The five fixes from review 1

| ID                | Result                    | Evidence (driver case)                                                                                                                                                                                                                                                                                                                        |
| ----------------- | ------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| L1                | VERIFIED                  | `l1`. Held by an fd: replaced, link added, fd closed, later link. Held by a child process's cwd: replaced, link, released, later link. Every step gives watched == full scan, and the watch stays armed.                                                                                                                                      |
| R1                | VERIFIED                  | `r1`. Both tmpfs over `sub` and a bind mount over `sub` after the build: the drain returns None, the watch is dropped and the link is found.                                                                                                                                                                                                  |
| R1 poll semantics | VERIFIED, with one caveat | `poll`. A fresh fd polls quiet. After a mount it reports True. A second poll on the same fd reports False (the kernel consumes the event), which is safe only because every True drops the whole watch: `drain` returns None, then `_lose_watch`. An fd opened AFTER a mount does not report that mount, which is the root of new finding S2. |
| R2                | VERIFIED as written       | `r2`. An overlay root named directly gives `watchable_filesystem` False and no watch. But see S1.                                                                                                                                                                                                                                             |
| N1                | VERIFIED                  | `n1`. With the cap at 5 and 20 new directories: the watch is lost and the full scan answers stale (stopped).                                                                                                                                                                                                                                  |
| N2                | VERIFIED by test          | `test_a_chmod_of_a_watched_directory_names_it` passes. The driver runs as root here, so `chmod 000` cannot make a directory unlistable, and watched == full scan.                                                                                                                                                                             |

Branch tests: 116 passed (`test_link_watch*.py`, `test_link_index_watch*.py`, `test_link_index.py`).

## New findings

### S1 (LEAK, reproduced): the filesystem check reads the root's text, not the filesystem under it

`src/claude_code_hooks_daemon/utils/link_watch.py:357-364`: `watchable_filesystem` normalises `root` lexically and matches it against mount points by string prefix. `link_index.py:607` passes it the index key unchanged.

If any ancestor in the root's text is a symlink into an overlay, FUSE or NFS mount, the "holding" mount is computed for the TEXT path (here btrfs), so the check passes. `inotify_add_watch` follows intermediate components, so the watch is armed on the real (non-local) directories. Mounts under the real path are missed for the same reason (line 360).

Reproduction (case `ancestor`): overlay at `t/anc/merged`, `t/anc/via -> merged`, root `t/anc/via/tree`, where `tree/sub` exists only in the upper layer.

```
watchable(text path through link): True     watchable(real path): False
built watching=True: ok
ln -s FAKE upper/tree/sub/x                  (write straight to the layer)
layer-write: LEAK watched=[] complete=True watching=True full_scan=['sub/x']
again:       LEAK watched=[] complete=True watching=True full_scan=['sub/x']
visible through root: True
```

A directory that exists only in the upper layer is read live by overlay readdir, so `grep -R` sees the link. The inotify watch sits on the overlay inode, and the write went to the upper inode, so no event is raised.

Production reach: `ProjectContext` resolves the config path, so the root has no symlinked ancestor at daemon start. The agent must create one later. One route: mount a FUSE passthrough of `~/work` at `~/fmnt`, `mv ~/work ~/work-real`, `ln -s ~/fmnt ~/work`. The root's identity check (or the mount poll) loses the watch, and the rebuild at `link_index.py:607` judges the same text again and passes. Writes into `~/work-real/proj/...` then raise no event on the FUSE inodes that are watched. Steps: a user-level FUSE mount (`fusermount3`), a rename of an ancestor the agent owns, then a backing-store write.

### S2 (LEAK in a race window, reproduced by injecting the mount into the window): mount between the table read and the poll fd open

`link_index.py:607` calls `watchable_filesystem(root)`, which reads `/proc/self/mountinfo`, and only then calls `DirectoryWatch.open()`. That opens the poll descriptor at `link_watch.py:193`. A mount that lands between the two is in neither: the table was read before it, and a descriptor opened after a mount never reports it (shown in case `poll`).

Reproduction (case `toctou`): `DirectoryWatch.open` is wrapped so that an overlay is mounted over `tree/sub` just before the real `open`.

```
built watching=True: ok
ln -s FAKE ov/upper/x
layer-write: LEAK watched=[] complete=True watching=True full_scan=['sub/x']
again:       LEAK ... (persistent)
```

The window is narrow (inotify_init plus a dlopen), but a miss costs the attacker nothing visible, and each unmount/mount cycle forces another rebuild to aim at. Fix: open the mountinfo descriptor FIRST and read the table through it (reading does not consume the poll event).

Fix direction for S1 and S2 together: judge the filesystem of each directory as armed, not of a path string. After `arm_checked`, `open(O_DIRECTORY|O_NOFOLLOW)`, `fstatfs` for `f_type` checked against local filesystem magic numbers, and `fstat` checked against the armed `(st_dev, st_ino)`. Any mismatch or unknown type closes the watch. Alternatively, check each directory's `st_dev` against the major:minor of the allowlisted mounts in a table read through the already-open poll fd, and refuse on any unknown device. That is slower for nested btrfs subvolumes, but never wrong.

### S3 (risk, injected only): an exception inside `_apply` leaves the watch armed with its events consumed

`link_index.py:346-363` (`_verify_watched`). `drain()` consumes the events, and `_apply` then mutates the listings. If anything raises in between, the exception leaves `verify()` with the watch still armed and the events gone. Every later verify answers from the stale listings.

Case `exc`: `_list` patched to raise RuntimeError once.

```
EXC raised out of verify: injected  watching after: True
after-injected-exception: LEAK watched=[] complete=True full_scan=['a/x']
```

I found no natural raiser: OSError is caught everywhere on this path, and `fsencode` cannot fail on names from scandir. What remains is MemoryError or an async exception. The fix costs one line: wrap the watched path in `try/except BaseException: self._lose_watch(); raise`, or lose the watch before `_apply` and re-arm only on DONE. This is the "every error path ends in the full scan" property, which holds today only by enumeration.

### S4 (nit, simulated): identity check by (st_dev, st_ino) only, if an inode is reused mid-refresh

`link_index.py:488-494`. A child replaced after the drain but before `_still_the_watched_directory`, with the old inode number reused (case `reuse`, simulated by patching `_lstat`), is missed for that ONE answer. The next verify heals it: the old wd's DELETE_SELF and the parent's events are still queued. This is the same TOCTOU class as the old scan's answer-versus-execution race, inode reuse does not happen on btrfs, and the result does not persist. Comparing ctime as well would close even this.

### S5 (nit): the conftest seam hides the integration that S1 lives in

`tests/unit/utils/conftest.py:22`. The autouse patch replaces `link_index.watchable_filesystem` for every utils test. No production code trusts the patched predicate other than `build_link_index`, so this is not a leak in itself. But no test builds an index with the real predicate, which is how S1 went unseen, and the full-scan-era tests in `test_link_index.py` now run on the watched path. Suggest one test without the patch, over a symlinked root and a synthetic mount table, and keeping full-scan coverage explicit.

## Checked and found sound (reproduced unless noted)

- Events between drain and answer (`between`), and a link plus a new subdirectory created during that directory's own listing (`relist`): missed only by the answer in flight (the TOCTOU class shared with the old scan), seen on the next verify.
- A directory moved in from outside with links inside (`movein`): MOVED_TO with ISDIR, so the watch is lost and the full scan finds the link. A link moved in: listed.
- Rename cycle of directories (`cycle`): watch lost, full scan. A chain of link renames: listed.
- wd reuse: wds are allocated cyclically (1, 2, 3, 4, 5 after forget and rmdir). Events for forgotten wds are ignored. A late IN_IGNORED only drops a path still mapped to that wd.
- Hard link of a symlink (`hard`): listed. A bind mount after the build is caught by the poll (`r1`).
- Threads (`threads`): 600 `link_scan_for` answers while a builder thread rebuilt and swapped indexes continuously, a new link before each answer: 0 leaks, 0 errors. All watch use is under `LinkIndex._lock`. A replaced index falls back to the full scan.
- Error paths: overflow, unmount, move-self, a directory move, read error, empty or truncated read, a failed arm or stat, an unlistable directory, the relist cap, the deadline and a poll error all end in LOST (full scan), DEADLINE or OVERFLOW (stopped), apart from S3.
- The `gone` handling with no parent event loses the watch. A changed directory that is now a symlink is dropped by its parent's re-list (sorted shallow first).
