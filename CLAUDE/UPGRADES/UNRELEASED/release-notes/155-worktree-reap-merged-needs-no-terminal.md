# Callout: `worktree-reap --reap` no longer needs a typed phrase for a merged worktree

**Plan**: 00646
**Audience**: operators

- **What was wrong.** `branch-sweep --clean` skips every worktree under `.claude/worktrees/` and names `worktree-reap --reap --only <name>` as the route. When the only thing keeping such a merged worktree was `untracked/scratch/`, that command refused with "no typed confirmation at a terminal", so merged agent worktrees could never be cleared without a human typing a phrase.
- **What changed.** Under `--reap`, a worktree that passes every keep check (not locked, no running agent hold, no uncommitted path, no commit ahead of the base branch, no unlanded patch, no live process working directory inside it, old enough) gets machine consent, the same consent the sweep already gives, provided the branch is also judged started and merged by the sweep's own reflog judgement (`branch_reflog.judge_branch`). The all-or-nothing gate, the archive into the main checkout's store with a restore line per entry, the re-check before packing and the re-read after it are unchanged, and a live process at pack time still keeps the worktree.
- **Still kept.** A worktree made at the base that never committed (an investigation that wrote only scratch) and a detached-HEAD worktree are kept with "unstarted: never committed, so not proven merged" (or "detached HEAD"), since "no commit ahead" does not prove a merge. An empty process-working-directory read is also refused as "liveness unknown".
- **Dry run.** Without `--reap` the command prints `OFFER` lines saying `--reap` archives the scratch; they no longer mention a terminal.
- **Removed.** The interactive typed-phrase prompt and its `human_command` helper had no other user and are gone. `scratch-sweep --apply` keeps its own typed confirmation; it is a different route.
- **Wording.** The sweep's skip line for `.claude/worktrees/` and the cleanup-after-merge advice no longer say a human at a terminal must run the command.
