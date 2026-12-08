## 11:22 · action · — — Phase 1 design drafted

Phase 1 (Tasks 1.1-1.4) drafted: INVENTORY.md (49 rows), TRIALS.md (T1-T8, scratch repos under untracked/scratch/s-20261125T122917Z-897a829a/p649-trials/), DESIGN.md.

Chosen: orphan `plans` branch; `CLAUDE/Plan` a gitignored symlink into one shared meta worktree per clone (`untracked/plan-meta`), absolute in linked worktrees; link by `Plan-Number` + `Plan-Commit` trailers from a common-dir commit-msg hook. Notes rejected (lost on rebase without config, on cherry-pick and squash; need refspecs; racing pushes). Gitlink rejected (conflicts at every merge and rebase of two plan-active branches).

CI side-step: plan commits exist only on `plans`, which no workflow triggers on and which carries no `.github/`; `plan_qa` and plan-reading tests leave code CI. Code-tree docs still run the narrowed docs tier (owner question 2).

Key finding: `subagent_worktree_write_guard` denies every sub-agent write through the mount (T6), and denied this task's own writes because the sub-agent's session cwd was a different linked worktree from the one it was told to use.

Next: Task 1.5, independent review, then the owner's five questions in DESIGN.md.
