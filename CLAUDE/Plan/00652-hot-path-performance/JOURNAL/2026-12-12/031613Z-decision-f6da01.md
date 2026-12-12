## 03:16 · decision · — — Task 2.8: link index proved current by an inotify directory watch

Task 2.8 design: the link index is proved current by an inotify directory watch, not by a stat per directory.

Problem. `LinkIndex.verify` lstat-ed every stored directory on every use (about 340 ms over 36,000 directories for `grep -R x .` or `find . -exec cat {} +`, against a 2 s deadline). Linear in the tree, so a constant-factor trim could not reach the 50 ms acceptance.

Options weighed.

- Directory mtimes/ctimes: still one stat per directory to read them, so still linear. Rejected.
- Git index for tracked paths plus a scan of untracked ones: cannot see ignored or untracked trees, which is exactly where seeded links and worktrees live, and the untracked scan is the linear cost. Rejected.
- Trusting the index for a time window: not a proof. Rejected for a security guard.
- inotify on every directory (chosen). A link can only appear, vanish or move by changing the entries of some directory; the kernel queues the event inside the syscall, so by the time the creating call returns the event is readable. A warm verification is one non-blocking read plus a re-list of exactly the directories named.

Invalidation rule. Each directory is armed BEFORE it is listed (no gap). Events IN_CREATE, IN_DELETE, IN_MOVED_FROM, IN_MOVED_TO mark the directory changed; IN_DELETE_SELF and IN_IGNORED mark it gone (its subtree listings are dropped, so a same-named replacement is listed and armed afresh). A changed directory is re-listed, directories new under it are armed and listed recursively. Link kinds are still stat-ed on every call, because a target can change with no event in the link directory.

Fail closed, in every case the watch cannot be exact, it is dropped and the call answers from the existing full check (correct, just slow) while a background rebuild re-arms it: queue overflow, IN_UNMOUNT, a directory renamed (stored paths would be wrong), the root replaced or renamed, a read error, an arm that fails (watch limit) or maps one kernel watch to two paths (bind mount), an unlistable directory, more changed directories than VERIFY_RELIST_CAP. The 2 s deadline and the directory cap keep their meaning (deadline keeps the watch when missed up front; overflow drops everything). Watching is limited to local filesystems by mountinfo allowlist, because a network or FUSE mount can change with no event. A mount made over a directory inside the tree after the build is not seen (needs privilege, same limit as before for any non-stat approach).

Memory: one wd-to-path map entry per directory, bounded by BUILD_DIRECTORY_CAP; an index over the kernel watch limit simply stays unwatched. Concurrent worktrees: each project root has its own index and inotify instance, closed on eviction, replacement and reset (4 indexes at most). Long-lived daemon: events are drained at each verification; an overflow after hours of churn falls back and rebuilds.
