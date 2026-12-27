# Design: `worktree-reap --whole` and a tip the default branch does not hold

An addition to [DESIGN-done-worktree-reap.md](DESIGN-done-worktree-reap.md) (GitHub #807). It adds three grounds on which a worktree counts as done. Each is asked only when the existing proofs (merged into the default, a recorded removal, commits without work of their own above merged work) say no.

## What a removal can lose

With a branch checked out, removing the worktree loses no commit: the local branch still holds them. Detached, only the tip and the commits its reflog names can be lost.

## The grounds

| Ground | Worktree           | Condition, read live from the remote                                                   | What goes                                                                 |
| ------ | ------------------ | -------------------------------------------------------------------------------------- | ------------------------------------------------------------------------- |
| A      | branch or detached | a declared integration line holds the tip                                              | the worktree; the branch by the rule the reap without `--whole` applies   |
| B      | detached           | any branch on the remote holds the tip                                                 | the worktree                                                              |
| C      | with a branch      | named with `--only`, and `delete-branch` would delete the branch if no worktree held it | the worktree; the branch stays, and the line names `delete-branch` for it |

C uses the judgement of `delete-branch` itself, a removal vote on exactly this tip included, never a second list of proofs. A worktree that was not named stays, and its line names `--only`. One that `delete-branch` would refuse stays, with that refusal as the reason.

A worktree with uncommitted changes needs the vote on those changes as well (GitHub #1199). The tip is judged first, then the changes. When both are missing, the line names both votes. A change made after its vote keeps the worktree.

## Safety

1. The remote is asked live, once per run, after the fetch. No answer, a commit this clone does not have, or a git error keeps the worktree, with that reason.
2. The tip is pinned under `refs/reaped/` for 14 days before anything moves: under A and B when the worktree is detached, and under A when the branch goes too.
3. Every other check runs as before: lock, running agent, process or open file, changes, untracked files, refs of its own, submodule, mount, nested worktree, quiet period, the grace for new worktrees, and the second read after the scratch has moved.
4. The automatic cleanup and the count at the prompt do not use A, B or C. `worktree-reap --whole` without `--reap` lists what they would take.
5. A worktree whose folder is gone is judged as before.

## Texts

The refusal of `delete-branch` says that the reap deletes the branch only where the reap does that.

## Tests

A real repository and a real remote; each fails before the change.

- **Goes**: A with a branch, A detached, B, and C named, once for each proof `delete-branch` calls safe and once for a vote on this tip. Each checks that every commit is still reachable, also after the remote branch was deleted. For C the local branch is still there.
- **The round trip**: `delete-branch`, then the command it names, then `delete-branch` again ends with the branch deleted, for every safe proof. The test also checks that its own list of proofs covers every safe tier. The same round trip with uncommitted changes and both votes.
- **Stays**: C not named; not safe and without a vote; a vote on an older tip; changes with only one of the two votes, or changed after the vote; a tip one commit ahead of the remote; a remote branch deleted while the tracking ref still shows it; a remote that cannot be reached; a commit this clone lacks; an untracked file; a lock; a process inside; and A, B and C under the automatic cleanup.
