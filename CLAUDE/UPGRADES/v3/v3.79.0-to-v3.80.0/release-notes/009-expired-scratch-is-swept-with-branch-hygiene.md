# Callout: expired scratch is deleted by the automatic branch-hygiene run

**Plan**: 00656
**Audience**: everyone

The automatic branch-hygiene run (at most once per interval, in the background) now also applies the expired-scratch sweep, in the daemon's own process, and adds the number of entries it deleted to the run's one summary line. It is the same apply as `hooks-daemon housekeeping --run scratch-sweep-apply` and keeps every guard: the TTL, a `.scratch-keep` marker, an entry in use, this session's directory, and the `scratch` config. Deletion is permanent. It prints nothing into the daemon's output; a failure is logged and never stops the branch part of the run.

- **Expect**: scratch entries past their TTL (24h by default) disappear without a `scratch-sweep-apply` run.
- **Turn it off**: set `scratch.sweep.auto_apply: false` (new, default `true`). That stops only the automatic delete; branch hygiene and `branch_pool_pressure_prompt` keep running, and `housekeeping --run scratch-sweep-apply` still works. Setting `scratch.untracked_ttl` for `scratch` to `"*"` (never cleared) also stops it.
- **Session and budget**: the automatic run is told which session is prompting and never touches that session's directory; with no session id it leaves every session directory alone. It walks on a small budget (5 seconds, 100000 inodes) and resumes a cut-short walk on the next run.
- **New, opt-in**: `scratch.finished_quiet_seconds` (unset by default, no change). Set it and a tracked background command that is no longer shown running stops holding its scratch entry once the entry has been unchanged that long; a running process, an open file or a path a live command names still holds it.
- **Over-cap stop exit (coordinator seat)**: a stop over `branches.wip.cap` is allowed when every over-cap branch is named in the headline of a waiting human question (`teamchat questions --waiting`, checked on each stop). It lapses when the question is answered; other seats and a missing teamchat keep the block-count fallback. No config key.
- **Faster dry `scratch-sweep`**: the sweep asks git each question once per run, not once per root. One revision `git grep` is shared by the main root, every session directory under it and every other registered worktree (a session directory is answered from its parent's matches; any revision or root the cache cannot answer for is grepped in full), and `ls-remote` runs once. No verdict changes. On this checkout (5 roots, 188 entries) the dry run fell from 64 s to 24 s; the gain grows with the number of unmerged branches.
- **Root-owned checkout**: a checkout owned by root and swept by a non-root user keeps every entry, because some root process is always unreadable. That fails safe.
