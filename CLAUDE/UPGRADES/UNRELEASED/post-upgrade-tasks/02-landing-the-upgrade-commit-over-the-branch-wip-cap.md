# Task: Landing the upgrade commit in a repo over the branch WIP cap

**Type**: workflow-change
**Severity**: recommended
**Applies to**: projects whose open work branches are past `branches.wip.cap` plus `branches.wip.creation_grace`
**Idempotent**: yes

## Why

An upgrade changes tracked files in the working tree, and the upgrade commit needs a branch. When the open pool is already over the limit, creating that branch is refused. The cap itself only warns; the refusal starts past the cap plus `creation_grace`. A dedicated exemption for the upgrade branch is tracked as #645; until it lands, clear the pool first.

## How to detect if this applies to you

`bin/hooks-daemon branch-preflight` lists the open pool. It applies when the pool is past `branches.wip.cap` plus `branches.wip.creation_grace` and a new branch is refused.

## How to handle

1. Run the upgrade. It changes tracked files in the working tree; leave them uncommitted.
2. Clear the pool with the newly installed daemon, until it is under `branches.wip.cap` plus `creation_grace`:
   - `bin/hooks-daemon branch-sweep --clean --remote --apply` deletes the merged branches and their worktrees.
   - `bin/hooks-daemon branch-reject request <branch>` asks an independent reviewer about each unmerged branch that holds no value; delete only what the verdict clears.
3. Create the upgrade branch, commit the upgrade, and land it by merge commit.

## How to confirm

`bin/hooks-daemon branch-preflight` shows the pool under the limit and the upgrade branch merged into main.

## Rollback / if this goes wrong

The upgrade itself is not touched by clearing the pool. A branch removed in error is recoverable from its remote or the reflog until it is garbage collected.
