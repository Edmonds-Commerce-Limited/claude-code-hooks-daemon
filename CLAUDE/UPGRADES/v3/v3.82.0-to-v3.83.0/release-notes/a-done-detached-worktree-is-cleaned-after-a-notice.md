# Callout: A done detached worktree is cleaned after a notice

**Plan**: 00672
**Audience**: client projects

**A finished worktree on a detached HEAD is removed by the automatic cleanup, one day after a hygiene line that you were shown names it** (issue #1155). Until now the line counted such a worktree as done in every run, and no step ever took it. Worktrees of sub-agents are cleaned as before, without this notice.

It is taken only when all of this holds:

- it lies inside the main checkout's own folder. One outside is never taken; the daemon log names it with the command that removes it;
- it holds no change, no untracked file and no ignored file. Files in its `untracked/scratch/` do not keep it: they move into the main checkout for 24 hours, as with every whole removal;
- its commit is on the default branch of the live remote, and nothing in its own history would be lost;
- it is not locked, no process works in it, and it was not used in the last hour.

**To keep a detached worktree, lock it: `git worktree lock <path>`.** The line gives this command. The 24 hours start when the line is shown, not when the background run wrote it. The time is stored, so a restart of the daemon does not change it. A line names at most three worktrees; the others stay until a later line names them.

The number of done worktrees in the hygiene line no longer includes the ones the same run looked at itself.
