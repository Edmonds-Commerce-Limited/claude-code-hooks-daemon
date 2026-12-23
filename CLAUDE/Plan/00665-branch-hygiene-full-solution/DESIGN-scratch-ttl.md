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
