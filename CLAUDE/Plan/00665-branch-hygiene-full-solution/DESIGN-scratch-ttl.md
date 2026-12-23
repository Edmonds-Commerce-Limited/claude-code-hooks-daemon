# Scratch by declared time limit (owner ruling, 2026-12-23)

The owner's design: every scratch entry declares its time limit, and an automatic sweep removes what is
past it. No keep-forever, no judging. This REPLACES, for scratch, the judge, hold and archive parts of
DESIGN-done-worktree-reap.md: sections 4 and 6, 11 (S2, S3, S4, S7), 12 and 13 (T4 to T6, T10, T11).

## 1. Layout

- `untracked/scratch/` holds four folders only: `ttl-1m/`, `ttl-5m/`, `ttl-60m/`, `ttl-24h/`.
- There are no other time limits. Anything that must outlive 24 hours is not scratch: it goes in a plan
  folder, a commit or an issue.

## 2. The way in

- `scratch new <name> --ttl {1m,5m,60m,24h}` makes `untracked/scratch/ttl-<limit>/<name>` and prints its
  absolute path.
- `--ttl` is REQUIRED; there is no default. A call without it is refused, and the refusal lists the four
  limits.
- The session directory made at SessionStart goes under `ttl-24h/`.
- Scratch always resolves to the MAIN checkout's `untracked/scratch/`, through the git common dir (S1,
  with the reviewer's T1 to T3).

## 3. The sweep

- For each folder, delete every top-level entry whose own mtime is older than the limit. That is
  `find <folder> -mindepth 1 -maxdepth 1 -mmin +N` and a remove, one filesystem.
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
- After the migration, the sweep deletes anything it finds outside the four folders, treating it as 24h.

## 5. What is kept, and why that is not scratch judging

These are the worktree rule, not scratch:

- A worktree is kept only for real work: unmerged commits, uncommitted tracked changes, or a live process
  inside it. Otherwise it is done, and it is removed whole, with its own `untracked/` (named in the proof
  line).
- Reflog-only commits are pinned under `refs/reaped/<name>/<n>` before the removal (A1). Pins expire after
  14 days through the same runner, so nothing is kept for ever.
- The removal also keeps the reap lock (A5), never touches a foreign-side worktree (section 7) and keeps
  the filesystem checks (section 2).

## 6. Migration, once

On the first run after the upgrade:

1. Every existing top-level entry under the main checkout's `untracked/scratch/`, and under each
   worktree's `untracked/scratch/`, is moved into the main checkout's `ttl-24h/`. Name clashes get a
   suffix. Each entry's mtime is set to the migration time.
2. Everything migrated therefore has exactly 24 hours before the sweep removes it. The upgrade notes and
   the SessionStart line say so, with the date.
3. After that, worktrees held only by their scratch are done, and section 5 removes them.

## 7. Disappears

- The scratch verdict states (REFERENCED, UNCERTAIN, STUCK, PROTECTED, LIVE) and the P1 to P5 proofs.
- The P3 hashing budget, the inventory cursor and the walk deadline for scratch.
- `scratch retire` and its manifests, the hold store, `restore-held` and `purge-held`, the sealed hold and
  the hold's time limits.
- `.scratch-keep`.
- The ctime clock.

## 8. The reviewer's round, answered

Every answer below is mechanical; none judges an entry. Each has one test, with an injected clock and a
real temporary tree.

01. **Age is the time the sweep first saw the entry, not its mtime.** A small first-seen record per entry
    path catches a `mv`, a `cp -p` or a `tar -x` that keeps an old mtime. The sweep removes an entry when
    its first-seen time is past its folder's limit. Answers point 5.
    - It stays a mechanical record. There is one small JSON file per folder, `<folder>/.first-seen`, mapping
      each top-level name to the time the sweep first listed it, and nothing else. It is rewritten
      atomically each run, it drops names that are gone, and it is never swept itself.
    - A lost or unreadable record means every entry in that folder ages from NOW, never earlier. Losing it
      can only delay a removal by one limit, never bring one forward.
02. **One session directory per UTC day.** It is `ttl-24h/s-<YYYYMMDD>-<session id>`. A session lasting
    days gets a fresh directory each day, and the SessionStart and prompt lines print today's path. So a
    long session never loses the directory it is writing in. Answers point 1.
03. **An entry that is, or holds at its top level, a `.git` is never removed or moved.** The sweep and the
    migration name it and leave it to the worktree rule. No walk is needed: it is one lstat. S5 refuses
    creating one. Answers point 2.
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
