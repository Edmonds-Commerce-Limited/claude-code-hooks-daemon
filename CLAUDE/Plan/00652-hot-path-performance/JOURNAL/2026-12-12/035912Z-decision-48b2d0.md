## 03:59 · decision · — — Task 2.8: the inotify watch index is frozen after a second leak path; the full scan stays

Task 2.8 (hot spot 3): the inotify watch index for the secret-file guard's link scan is frozen, and the full scan stays.

**What was built**: branch `perf-secret-link-index` (tip `06161d9a4`, not merged). It keeps an inotify watch on every directory under the checkout, armed before the directory is listed. It re-lists only the directories named by events, and falls back to the full scan on overflow, rename, read error or the relist cap. Warm `grep -R` / `find -L` / `find -exec` judgements fell from about 340 ms to 7 to 18 ms.

**Why it is frozen**: the coordinator made an independent security review a condition of any PR, with the stop rule that a second leak path freezes the approach ("a slower guard is acceptable; a leaky one isn't").

- **Review 1** found L1, reproduced. A directory removed and recreated at the same path while the old one was still held open (a background `cd` is enough) was never re-watched, so links in it stayed invisible. It also raised mounts and overlay as risks. All were fixed: inode reconciliation, end events keyed by watch descriptor, a mount-table poll, and overlay off the allowlist.

- **Review 2** confirmed those fixes and found two new leak paths, both reproduced:

  - S1: the root is judged by its unresolved path, so a symlink into an overlay escapes the allowlist.
  - S2: a mount landing between the mount-table read and the poll descriptor's open is missed by both.

  Both need the ability to mount a filesystem or swap a path component after the daemon starts. That isn't possible in this container, but it is on a host with `fusermount3` or in a privileged container.

**Judgement**: each round closed what it was shown and opened a new edge. That is the pattern the coordinator warned of: an event-driven cache under a security guard has a wide edge-case surface, and its correctness is argued case by case rather than by construction. The full scan is correct by construction, and about 340 ms is well inside the 2 s verify deadline.

**Next**: if hot spot 3 is pursued again, it should narrow what the scan has to cover (for example, skip subtrees that provably cannot hold a link into a protected path) rather than cache the scan's answer. Both review reports are filed in this plan's `subagent-reports/`.
