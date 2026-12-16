# Callout: scratch-sweep skips other users' processes, reports progress and resumes a cut-short walk

**Plan**: 00474
**Audience**: operators

Addresses #617. On a multi-user Linux host run as an ordinary user, `hooks-daemon scratch-sweep` reported every
entry STUCK with "liveness unknown: N process(es) whose working directory could not be read", because root's and
other users' processes (pid 1 included) never let an unprivileged user read their `/proc/<pid>/cwd`. Nothing could
be packed, so the scratch cap could not be relieved.

- A process whose `cwd`, `fd` or `maps` cannot be read, and none of whose uids (from the world-readable
  `/proc/<pid>/status`) is the sweeping user's or the owner's of the project root or its scratch directory, is now
  skipped and counted. The report carries a note with the count. Because removal is permanent, the checkout's owner is
  never skipped: across a bind mount (a host user and a container's root) that user's unreadable process makes liveness
  unknown and keeps every entry, as does one of the sweeping user. Root's daemons and unrelated users are still
  skipped, a readable process of another user is still checked as before, and run as root nothing is skipped. An entry
  that only a skipped process might use is deleted when due like any other. Inside a container the host's processes
  are not visible at all, so only the entry's expiry age protects one a host process uses (#652).
- The per-entry liveness check no longer compares every held path of every process against every entry; the paths
  are indexed once per process-table reading. Measured with 600 processes and 3,450 entries, the liveness checks
  took about 4.4 seconds, against an extrapolated 17 minutes before. The process table was, and is, read once per
  classification.
- `scratch-sweep` (dry run) and `housekeeping --run scratch-sweep-apply` print progress lines on
  stderr: what the process-table read found, then a line at least every 5 seconds or every 250 entries. Stdout
  still holds only the report, so `--json` output is unchanged.
- A walk the deadline cuts short now resumes. The apply pass (the housekeeping step) records the
  first entry its walk never started in `scratch-sweep-cursor.json` under the daemon's untracked directory, and
  the next run walks from there, wrapping round. Every classification of one run starts at the same entry, so the
  apply pass acts on what the run's first look judged. The entry that ran the budget out is retried only after the
  wrap, so one entry too large for a run cannot stall the sweep. A dry run starts at the cursor but never moves it, and `status` neither reads nor
  writes it.
