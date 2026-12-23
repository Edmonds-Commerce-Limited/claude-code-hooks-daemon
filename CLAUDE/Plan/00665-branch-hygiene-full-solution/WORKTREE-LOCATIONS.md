# Where worktrees live: the rules as they stand, and one recommended rule

Status: a write-up for the owner's ruling. It changes no code and no config.

## Where each tool puts a worktree today

| Who makes it                                                                   | Where                                                                                                              | Source of the rule                                                                                                                                                                                                                                                                                                                                                                |
| ------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Claude Code's own worktree tool, and agents dispatched with worktree isolation | `.claude/worktrees/<slug>-<shorthash>/`                                                                            | Fixed by the harness. The daemon's `WorktreeCreate` handler (`handlers/worktree_create/`, `core/worktree_naming.py`) uses the same root.                                                                                                                                                                                                                                          |
| A seat by hand, following the daemon's worktree guide                          | `untracked/worktrees/<branch-name>/`                                                                               | `CLAUDE/Worktree.md` (generated from `install/templates/core/Worktree.core.md`); `constants/paths.py` `WORKTREES_DIR`                                                                                                                                                                                                                                                             |
| A seat by hand, NOT following the guide                                        | anywhere, in practice often under the scratch root (gate, landing and review checkouts inside a session directory) | Two daemon documents steer checkouts there. `CLAUDE/development/RELEASING.md` Step 12.0 (since 4b23d7e16, #1020) makes the release gate a CLONE in scratch with `scratch new gate-X.Y.Z` and leaves it to the sweep. The SessionStart frame tells an agent to make each piece of throwaway work a scratch entry. The rest is habit, and issue #807 records the pile-up it causes. |

`untracked/worktrees/` and `.claude/worktrees/` are the two fixed worktree roots the daemon knows (`core/worktree_paths.py`). The worktree-reap and merged-branch cleanup routes look there.

## What the scratch cap and the scratch sweep apply to

- **Scratch** is the throwaway-file area: `untracked/scratch/`, plus a sweep root if the project config sets one (`utils/scratch_dir_creation.py` `scratch_roots`).
- **The scratch cap** (`scratch_cap_guard`, rule R-SCRATCH-CAP) refuses a command that creates a directory tree under a scratch root while the scratch inventory is at its block cap. `git worktree add` is one of those commands, alongside `mkdir`, `git clone`, `cp -r`, `tar -x` and `mktemp -d`. A worktree under `untracked/worktrees/` or `.claude/worktrees/` is not under a scratch root, so the cap never judges it, unless a project points its sweep root at `untracked/` or above.
- **The scratch sweep** judges every entry under a scratch root by age, liveness (a process working inside it) and git state, and removes the expired ones.

## Why a worktree under scratch is counted

The cap and the sweep work on directory trees under a scratch root. They don't know a worktree from any other directory, apart from extra refusals so that a registered checkout with work in it is never deleted. A worktree made there is therefore:

- counted against the cap, so one stuck checkout can block every new directory;
- held by the sweep for as long as git still registers it, or it has live work, so it never expires; and
- outside the routes built for worktrees (worktree-reap, merged-branch cleanup), which look only at the two worktree roots.

That mismatch is the root of several open scratch issues (#807, #1073, #1091, #596, #1027).

## Recommended single rule

**Every worktree lives under `untracked/worktrees/<name>/`, except a worktree Claude Code's own tool creates, which stays where the harness puts it (`.claude/worktrees/`). No worktree is ever made under scratch.** Scratch holds throwaway files only.

What follows from the rule:

1. The scratch cap and sweep never meet a worktree, so they stay simple file-expiry machinery.
2. The worktree lifecycle has a single owner: worktree-reap and merged-branch cleanup. A worktree that is done is removed by that route.
3. The daemon should enforce the rule rather than document it. `git worktree add` into a scratch root should be refused, with the fix in the message (the same command under `untracked/worktrees/`). The existing worktrees under scratch should be migrated once by the reap route, not by hand.

This rule is the owner's to accept or change. The build belongs with the scratch release now in progress (the done-worktree reap in this plan).
