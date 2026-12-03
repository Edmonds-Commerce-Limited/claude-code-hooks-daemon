## 16:58 · action · — — Task 2.4: stale background records no longer pin scratch

Task 2.4 (scratch cleanup with no human step), on branch fix-stop-tolerates-unknown-config-keys.

Fixed the three daemon bugs from subagent-reports/261203-scratch-live-investigation-opus.md:

- Background records expire. The tracker now writes `recorded_at`, plus `pid`/`pid_start` when the tool response carries a pid. In practice it does not: a `&` command's shell has exited, and `run_in_background` returns a task id. Readers count a pid record only while that pid is alive with the same start time. An unreadable /proc counts as alive. A record without a pid counts for `scratch.background_record_max_age_hours` (24 by default). A legacy line with no time is dated by the next dated line, or by the file's mtime.
- Matching is by whole path component (`command_names_path`). The session-directory hold now fires only when a command names the directory itself, so a command naming `<session>/child` pins that child alone.
- The inventory counts a session directory once, including in old inventory files. The cap guard's advisory no longer lists the container.
- The maximum-lifetime backstop now reads the statx birth.

Dry run from the worktree code against the main checkout: no change today (1,028 LIVE). The running daemon still writes undated lines, so every line is dated by the file's fresh mtime. Five of those lines assign `S=untracked/scratch/<session>;`, which names the session directory itself, so that hold is kept correctly while the lines count as recent. Once the daemon runs this code, those lines are dated by the first dated record and lapse 24h later.

Projection with the records lapsed: 61 DISPOSABLE and 789 UNCERTAIN (about 2.7 GB), all archivable; 177 LIVE (in TTL), 8 PROTECTED and 2 STUCK.
