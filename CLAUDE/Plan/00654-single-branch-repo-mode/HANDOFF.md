# Plan 00654 handoff

Context-budget handoff after Tasks 1.1, 1.2 and 2.1.

## Where the state is

- `branches.mode` (`BranchMode`, `BRANCH_MODE_FEATURE`/`BRANCH_MODE_SINGLE`), `ephemeral_ttl_hours`,
  `BranchesConfig.is_single_branch` and the `Config` validator refusing single-branch with
  `worktree.merge_to_main_requires_human_approval: true`: `src/claude_code_hooks_daemon/config/models.py`.
- Ephemeral record reader and states (landed / live / expired):
  `src/claude_code_hooks_daemon/core/single_branch.py`. Identity is the existing creator record
  (route `worktree_create`) that WorktreeCreate already writes; no new record was needed.
- `human_approval_check.classify_acts(command, cwd, branches)` drops PUSH and ephemeral-landing
  MERGE_MAIN in single-branch mode; the handler declares `_branches` so the registry injects it.
- Tests: `tests/unit/config/test_branches_mode.py`, `tests/unit/core/test_single_branch.py`,
  `tests/unit/handlers/pre_tool_use/test_human_approval_check_single_branch.py`.
- Release note 158 and the `branches.mode` / `branches.ephemeral_ttl_hours` entries in
  `CLAUDE/UPGRADES/UNRELEASED/config-changes/v3.79.0.yaml` describe only what is live; extend them
  as the remaining tasks land. `config_surfaces/current.json` was regenerated.

## Left

- Task 2.2: add `RuleID.BRANCH_SINGLE_BRANCH_MODE` (`R-BRANCH-SINGLE-BRANCH-MODE`) and
  `RuleID.BRANCH_EPHEMERAL_EXPIRED`; declare both as Rules in `branch_creation_guard` (rule
  parity test requires every constant to be used by some handler's `get_rules`). Bash creation in
  single-branch mode denies; isolated dispatch allows unless `expired_unlanded` is non-empty.
- Task 2.3: `worktree_create._judge_branch_cap` in single-branch mode: skip pool verdict, raise
  `BranchCapError(..., RuleID.BRANCH_EPHEMERAL_EXPIRED)` when `expired_unlanded` is non-empty.
- Tasks 3.1, 3.2, 4.1, 4.2 as written in PLAN.md.
- Run tests with `PYTHONPATH=<worktree>/src`: the shared venv's editable install points at main's src.
