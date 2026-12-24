# Scratch by declared time limit (owner ruling, 2026-12-23)

The owner's design: every scratch entry declares its time limit, and an automatic sweep removes what is
past it. No keep-forever, no judging. This REPLACES, for scratch, the judge, hold and archive parts of
DESIGN-done-worktree-reap.md: sections 4 and 6, 11 (S2, S3, S4, S7), 12 and 13 (T4 to T6, T10, T11).

## 1. Layout

- `untracked/scratch/` holds four folders only: `ttl-1m/`, `ttl-5m/`, `ttl-60m/`, `ttl-24h/`.
- There are no other time limits. Anything that must outlive 24 hours is not scratch: it goes in a plan
  folder, a commit or an issue.

## 2. The way in

- `scratch new <name> --ttl {1m,5m,60m,24h}` makes `untracked/scratch/ttl-<limit>/<unix>-<name>` and prints its
  absolute path.
- `--ttl` is REQUIRED; there is no default. A call without it is refused, and the refusal lists the four
  limits.
- The session directory made at SessionStart goes under `ttl-24h/`.
- Scratch always resolves to the MAIN checkout's `untracked/scratch/`, through the git common dir (S1,
  with the reviewer's T1 to T3).

## 3. The sweep

- For each folder, delete every top-level entry whose age is older than the limit. The age is the `<unix>`
  stamp in the entry's name (section 2); the entry's ctime is read only as the fallback for an unstamped
  stray. One filesystem.
- The prompt-time hygiene runner (`core/branch_hygiene_runner.py`) runs it automatically, once per
  interval. No human step.
- There is no verdict, no proof, no name rule, no in-use check, no hold, no archive and no hashing budget.
  `.scratch-keep` is retired.
- One event line per removed entry (path and age) goes to the existing disposal events file.
- The time limit is the writer's promise. An entry in use past its limit is removed anyway; the fix is the
  longer folder.

## 4. Anything outside the four folders

- A new entry written directly under `untracked/scratch/` is refused at write time, with the fix named:
  `scratch new <name> --ttl <limit>`. That is `scratch_unowned_entry` in block mode.
- Anything already there is moved by the migration in section 6.
- After the migration, anything found outside the four folders is stamped on sight: moved into `ttl-24h/`
  with the time it was found, the same move the migration makes, so it gets its full 24 hours. The sweep
  never judges the root itself.
  - This deviates from the first text, which had the sweep delete such an entry as 24h by ctime. A ctime
    sweep would delete a live session's old directory that the migration had skipped. Reviewed and
    approved on that ground.
  - The move skips what the migration skips: an entry holding a git repository (a bare one too), one
    with a process cwd inside, and the old directory of any session seen in the last 24 hours. Each
    skip is named.
  - An entry waits while anything in it was written in the last 60 minutes, on the first run too: a
    move takes the path away from a script that is still using it. It moves at a later run, stamped
    with that time. An entry that cannot be read stays. What remains: a script that only reads its
    directory for longer than that, with no cwd inside, can still lose the path.
  - A worktree's scratch reached through a link (`untracked` or `untracked/scratch`) is never a
    source: it may be another checkout's.

## 5. What is kept, and why that is not scratch judging

These are the worktree rule, not scratch:

- A worktree is kept only for real work: unmerged commits, uncommitted tracked changes, or a live process
  inside it. Otherwise it is done, and it is removed whole, with its own `untracked/` (named in the proof
  line).
- Reflog-only commits are pinned under `refs/reaped/<name>/<n>` before the removal (A1). Pins expire after
  14 days, cleared only at the start of a `worktree-reap --reap --whole` run, so nothing is kept for ever.
- The removal also keeps the reap lock (A5), never touches a foreign-side worktree (section 7) and keeps
  the filesystem checks (section 2).

## 6. Migration

From the announced date (8.07), at each run, for what section 4 does not make wait:

1. Every existing top-level entry under the main checkout's `untracked/scratch/`, and under each
   worktree's `untracked/scratch/`, is moved into the main checkout's `ttl-24h/` as
   `<migration time>-<name>`. Name clashes get a suffix. The stamp in the name is the age; mtime is never
   read.
2. Everything migrated therefore has exactly 24 hours before the sweep removes it. The upgrade notes and
   the SessionStart line say so, with the date.
3. After that, worktrees held only by their scratch are done, and section 5 removes them.

## 7. Disappears

- The scratch verdict states (REFERENCED, UNCERTAIN, STUCK, PROTECTED, LIVE) and the P1 to P5 proofs.
- The P3 hashing budget, the inventory cursor and the walk deadline for scratch.
- `scratch retire` and its manifests, the hold store, `restore-held` and `purge-held`, the sealed hold and
  the hold's time limits.
- `.scratch-keep`.
- ctime as the main clock. It stays only as the fallback for an unstamped stray (8.01).

## 8. The reviewer's round, answered

Every answer below is mechanical; none judges an entry. Each has one test, with an injected clock and a
real temporary tree.

01. **Age is the creation stamp in the entry's NAME** (owner ruling, 2026-12-23: the unix time goes
    in the name). `scratch new` names every entry `<unix seconds>-<name>`, so a seat never types
    it. The sweep removes an entry when its stamp plus the folder's limit is before now. There is no record,
    no state and no mtime. A `mv`, a `cp -p` or a `tar -x` keeps the name, so it keeps the true age. Answers
    point 5.
    - An entry with NO stamp (written directly, or moved in under another name) is refused at write time,
      with the fix named. Any that still appear age from their ctime, which the kernel sets. The probe on
      this machine (btrfs) showed ctime fresh after mv, cp -p, tar -x, a write, touch -d and chmod, while
      mtime stayed months old after every one of them except the write. So the fallback can only delay a
      removal, never bring one forward.
    - ctime is never the main clock, because of #801: one downstream report says a container restart
      reset every ctime there, so a ctime-only sweep would remove nothing on such a container. That does
      NOT reproduce here (this container restarted at 06:56Z and old files kept their old ctimes), and the
      reporter's storage and mechanism are unknown. The stamp does not move either way.
    - The parser decides what is deleted, so it is strict. A stamp is exactly 10 ASCII digits and then `-`,
      with a value from 1,700,000,000 (2023-11) to `now + 300` seconds. Anything else is UNSTAMPED and ages
      by ctime, never by a misread number. That covers `2026-notes`, a 13-digit millisecond prefix,
      `20261223-report`, `0000000001-x` and `9999999999-x`. So no name can be read as long ago (deleted at
      once) or far ahead (kept for ever).
    - A stamp up to 300 seconds ahead (clock skew) is kept as stamped. One further ahead is unstamped, so a
      hand-made far-future stamp is no keep-for-ever loophole.
    - The migration STAMPS every existing entry once, so ctime is left only for strays made afterwards, and
      those are refused at write time.
02. **One session directory per UTC day.** It is `ttl-24h/<unix>-s-<YYYYMMDD>-<full session id>`: the full id, since two ids can share their first 8 characters, and the day is the UTC day. A write into a session directory other than today's (a path cached across midnight) is advised with today's path, and the prompt line announces the new path once at the boundary. A session lasting
    days gets a fresh directory each day, and the SessionStart and prompt lines print today's path. So a
    long session never loses the directory it is writing in. Answers point 1.
03. **An entry that is, or holds anywhere inside it, a `.git` is never removed or moved.** The sweep and
    the migration name it and leave it to the worktree rule. One walk (links never followed) finds it, the
    same walk that checks the device; the sweep's walk is inside its budget. S5 refuses creating one.
    Answers point 2.
04. **The release gate clone moves to `<worktree_root>/gate-<version>`.** RELEASING.md's last step
    removes it. Answers point 3.
05. **The upgrade notes say it plainly.** On a checkout shared by a container and a host, both sides'
    runners sweep one scratch, and work there is kept only as long as its declared limit. Answers point 4.
06. **`ttl-1m` is shorter than one agent turn.** This is flagged to the owner, not decided here. The
    recommendation is a floor of `ttl-5m`. Answers point 6.
07. **The migration runs on an announced date.** The SessionStart line names it at least one session ahead.
    As a one-off, the migration skips an entry with a process cwd inside and names it. Answers point 7.
08. **Concurrency and links:** an entry already gone (ENOENT) counts as success. A symlink entry is
    removed as a link, never followed. The removal stays on one filesystem and never descends a mount.
    Answers point 8.
09. **`scratch.sweep.auto_apply` is obsolete.** The time-limit sweep ignores it, and SessionStart and
    `config-validate` say the key is obsolete and may be removed. `scratch.sweep_root` set to anything but
    the default is refused, with the fix named. Answers point 9.
10. **Every text that names a scratch path moves in the same release.** That covers the CLAUDE.md block,
    agent briefs and docs, the SessionStart frame and the issue-report path rule. A docs test fails on any
    `untracked/scratch/<name>` path without a time-limit folder. Answers point 10.
11. **The `R-SCRATCH-CAP` block is retired.** A cap that refuses creation is the old fault again. The
    count line stays in the SessionStart report as information only. Answers point 11.

## 9. The old S9 to S13, resolved by this design rather than by fixes

DESIGN-done-worktree-reap.md T11 joined five issues to section 11 as S9 to S13. None needs its own fix
now:

- **#617** (another user's cwd that cannot be read), **#652** (host processes invisible from a
  container) and **#1102** (a setuid helper): each was a wrong LIVE or STUCK verdict. No liveness
  verdict exists any more; an entry goes at its declared limit. They vanish.
- **#801** (ctime reset on restart): it shrinks to the ctime fallback for unstamped strays, which the
  migration's stamping and the write-time refusal make rare. The fallback can delay a removal, never
  bring one forward.
- **#1060**'s expiry half: the expiry is the 24-hour sweep of `ttl-24h`.

Each of these issues gets a closing comment only after the release, on the reporter's re-run.

The table stays open until the four client reports arrive: one could name a case this design misses.
