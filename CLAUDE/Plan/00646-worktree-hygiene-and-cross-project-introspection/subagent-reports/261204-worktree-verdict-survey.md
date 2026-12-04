# Worktree verdict survey (Plan 00646 Tasks 2.1, 2.2, 3.1)

## What exists

- `core/worktree_reaping.py`: `WorktreeState` facts, `reap_refusal_reason` (uncommitted,
  commits ahead, unlanded patches, live process, age) as ONE joined string with no
  structure; `reap_worktree` (removal; re-reads only the blockers just before
  `git worktree remove`).
- `core/branch_cleanup.py`: `worktree_blocker_groups` / `worktree_blockers` (dirty plus
  ignored content a removal would lose), `scratch_only`, `clean_sweep` and `_run_batch`
  (merge proof by `_classify`; worktree removal re-reads blockers only).
- `daemon/worktree_evacuate.py`: `unstarted_refusal` (via `branch_reflog.judge_branch`),
  `machine_consent`, `only_scratch`, re-checks before and after packing.
- `daemon/cli.py cmd_worktree_reap`: the keep checks (lock listing, liveness probe,
  `agent_ownership.ownership_refusal`, `reap_refusal_reason`) live as local closures, so
  neither the sweep nor any hook can ask the same question.
- `core/worktree_side.py`: `classify_worktrees`, `WorktreeSide.FOREIGN_SIDE`; nothing in the
  reaper or the sweep names a foreign-side worktree (it falls out as "git status failed").
- Session start (`handlers/session_start/branch_sweep.py`) and stop
  (`core/branch_stop_gate.decide_stop`) count BRANCHES only; no worktree line.

## Gaps per task

- 2.1: no single verdict, no structured keep reason (unmerged / unpushed / dirty /
  live-process / young), no human verdict, foreign side unnamed. Build
  `core/worktree_verdict.py` (leaf: reasons, `judge_worktree`) over the existing predicates:
  `reap_refusal_reason` is rebuilt on a structured `reap_problems`, the blockers and
  `unstarted_refusal` stay where they are and are passed in.
- 2.2: removal re-reads blockers only; tip, status and untracked set are not re-read.
  Add `WorktreeProof` read/compare and call it in `reap_worktree` and the sweep apply.
- 3.1: add counts by verdict (kept, removable, human, foreign-side) with one clearing
  command per removable group to the session-start summary and the stop guard context.
