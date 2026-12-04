## 16:44 · action · — — Task 2.3: sweep archives merged worktree scratch; runtime files regenerable

Task 2.3 (N774, N776) implemented, test first.

- `branch-sweep --clean` now takes an evacuator (`worktree_evacuate.sweep_evacuator`). For a branch proven merged whose worktree would lose only `untracked/scratch/` (`branch_cleanup.scratch_only`: no dirty path, no other kept ignored entry), `--apply` archives the scratch through the existing `evacuate_scratch` route (same gate, same store, a `scratch-sweep restore <id>` line per entry). The branch proof stands in for the typed phrase. Then the usual no-`--force` worktree remove and branch delete run. A process with its cwd inside the worktree refuses, checked before the archive and again before packing.
- Unchanged refusals: tracked changes, untracked files, any other ignored entry (agent notes directly under `untracked/`), agent holds and git locks, and the evacuation gate's own refusals (session directories, referenced or live entries). `worktree-reap --reap` keeps its typed phrase.
- N776: eight daemon runtime paths were added to `DEFAULT_REGENERABLE_STORES`.
- Q1 was recorded as answered from the owner direction the coordinator relayed. N774 (2) was decided: a tracked line naming a scratch path still marks it referenced.
- A probe of the 10 real merged worktrees before the change: 5 hold only scratch (now archivable, subject to the gate) and 2 hold runtime files (now regenerable). 3 hold agent notes directly under `untracked/` and stay kept.
- Tests: tests/unit/daemon/test_branch_sweep_scratch_evacuation.py (17), plus targeted runs of the branch_cleanup, worktree_evacuate, worktree-reap, regenerable and config-manifest suites.
- Work was done in the secret-guard-glob-under-cap worktree. The sub-agent worktree guard pins this agent there, so it cannot write in worktree-plan-coordinator-release-approval.
