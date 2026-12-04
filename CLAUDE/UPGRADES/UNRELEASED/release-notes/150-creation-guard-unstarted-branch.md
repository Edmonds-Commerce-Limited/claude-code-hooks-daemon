# Callout: the creation guard and branch-preflight no longer count a just-created branch as merged

**Plan**: 00646
**Audience**: everyone

- **What was wrong.** Release note 145 made the inventory read a branch just created at the default tip (no commit of its own, younger than `branches.unstarted_grace_hours`) as open work. The creation guard, `branch-preflight` and the pool banner read their pools through a separate path that asked git only whether the default branch held the ref, so such a branch still filled the merged pool and could make the guard refuse the next branch (R-BRANCH-MERGED-POOL).
- **What changed.** The guard's merged set now applies the same rule, through the same code as the inventory: a local branch that lists as merged but has no commit of its own and is inside the window counts as open work. All candidate reflogs are read with one `git log -g` call. Remote refs are never treated as just created.
- **Fallbacks.** With no readable reflog the age is the worktree's creation, else the loose ref file's time, else the tip commit's date, as in the inventory. A failed reflog call holds a branch open only while it is young, so the guard over-counts open work rather than under-counting it.
- **Past the window**, or once the branch has made a commit, it is merged again and counts in the merged pool as before.
