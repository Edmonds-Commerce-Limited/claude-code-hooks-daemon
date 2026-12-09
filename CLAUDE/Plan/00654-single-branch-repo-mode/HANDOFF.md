# Plan 00654 handoff

Context-budget handoff after Tasks 1.1 to 3.1.

## Where the state is

- Config: `branches.mode`, `ephemeral_ttl_hours`, `BranchesConfig.is_single_branch` and the
  validator refusing single-branch with `worktree.merge_to_main_requires_human_approval: true`:
  `src/claude_code_hooks_daemon/config/models.py`.
- `src/claude_code_hooks_daemon/core/single_branch.py`: ephemeral record reader and states,
  `expired_unlanded`, `expired_lines`, `local_branch_exists`, and the two fix texts
  (`SINGLE_BRANCH_FIX`, `EPHEMERAL_EXPIRED_FIX`).
- Rules `R-BRANCH-SINGLE-BRANCH-MODE` and `R-BRANCH-EPHEMERAL-EXPIRED` (`constants/rule_ids.py`),
  declared by `branch_creation_guard`; its `_single_branch_result` denies named Bash creations
  and lets an isolated dispatch through unless an expired unlanded ephemeral branch exists.
- `worktree_create._judge_branch_cap` skips the pools in single-branch mode and raises
  `BranchCapError(..., BRANCH_EPHEMERAL_EXPIRED)` while one is expired.
- Stop: `core/branch_stop_guard.py` judges the default branch in single-branch mode
  (`_judgeable`), and an ephemeral branch via `_ephemeral_findings` (new
  `StopCheck.EPHEMERAL_EXPIRED`, remedy a merge, never a push).
- Tests: `tests/unit/config/test_branches_mode.py`, `tests/unit/core/test_single_branch.py`,
  `tests/unit/core/test_branch_stop_guard_single_branch.py`,
  `tests/unit/handlers/pre_tool_use/test_human_approval_check_single_branch.py`,
  `tests/unit/handlers/pre_tool_use/test_branch_creation_guard_single_branch.py`,
  `tests/unit/handlers/worktree_create/test_worktree_create_single_branch.py`.
- Release note 158 and `CLAUDE/UPGRADES/UNRELEASED/config-changes/v3.79.0.yaml` still describe
  only Tasks 1.1 to 2.1: extend them with the creation deny, the worktree refusal and the stop
  behaviour.

## Left

- Task 3.2: `branch_sweep` (non-default branches as violations, expired ephemeral lines, no
  pool/cap lines), silence `branch_pool_pressure_advisor` / `branch_pool_pressure_prompt`,
  `git_upstream_checker` mode default `auto-pull` unless set.
- Task 4.1: docs (`docs/guides/CONFIGURATION.md` branches block, `docs/guides/HANDLER_REFERENCE.md`
  branch_creation_guard section, each changed handler's `get_claude_md`), example config.
- Task 4.2: acceptance tests (push allowed, branch refused) and a client-mode scratch repo test.
- Run tests with `PYTHONPATH=<worktree>/src`: the shared venv's editable install points at main's src.
