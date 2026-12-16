# Plan 00654: single branch repo mode

**Status**: Complete
**Created**: 2026-12-09
**Owner**: dev
**Priority**: Medium
**Recommended Executor**: Sonnet
**Execution Strategy**: Sub-Agent Orchestration
**GitHub Issue**: #616

Addresses #616.

## Overview

Owner request (relayed by a coordinator, a design request and not an approval): the daemon should
support "single branch" repositories, such as a coordination notes repository whose own CLAUDE.md
says no CI, no PRs, commit to main and push after every commit, with a gitleaks pre-commit hook as
the only gate. In such a repository pushing to the default branch is the normal act and branching
is what should be avoided.

Today every branch-related handler assumes feature-branch work: a coordinator seat needs a cited
human approval for each routine push, a named branch is allowed while under the WIP cap, and the
sweeps report branches the workflow should never have. No config key states the workflow:
`src/claude_code_hooks_daemon/config/models.py` had no `repo_mode`/`single_branch`; `BranchesConfig` (models.py:2628) has
`default`, `home`, `integration_lines`, `wip`, `stop_guard` and the pools only.

Related: Plan 00502 (merge requires approval) owns the approval-gate default for worktree merges;
this plan only exempts the push and landing on the default branch in single-branch mode and must
not decide 00502's question.

This plan adds one setting, `branches.mode: single-branch` (default `feature-branch`, the
current behaviour), and makes each branch handler read it.

## Design

**Home**: `branches.mode` on `BranchesConfig`, not a new top-level `repo_mode`. The block's
own docstring says it exists so the inventory, the guards and the CLI "cannot disagree about the
default branch"; the workflow is the same kind of fact. A top-level alias `repo_mode` is not
added (one home per fact).

In `single-branch` mode:

- A commit and a push whose destination is the default branch need no human-approval cite.
  Every other act `human_approval_check` gates (branch/ref/worktree delete, world-writable chmod)
  is unchanged.
- Creating a named branch (`git branch x`, `switch -c`, `checkout -b`, `worktree add -b`) is
  refused under a new rule `R-BRANCH-SINGLE-BRANCH-MODE`, whose fix is "commit on the default
  branch and push". The deny is by workflow, not by pool pressure.
- Ephemeral sub-agent worktree branches made by the daemon's `worktree_create` handler
  (Agent `isolation: worktree`) are allowed, see the worktree position below.
- Unchanged: force push, remote delete, `reset --hard`, amend, filter-history
  (`destructive_git`), squash/rebase-merge (`ancestry_preserving_merge`), secret and sensitive
  content guards, and the project's own pre-commit hook.
- The stop guard judges the default branch (as `stop_guard.include_default: true` does today):
  an unpushed commit on the default branch at stop is the finding that matters here.

## Worktree position

Options:

1. **Block every branch, worktree branches included.** Breaks: parallel sub-agents share one
   checkout and one `.git/index`, so a peer's bare `git commit` absorbs another agent's staged
   work silently (the failure `agent_isolation_advisor` exists to prevent);
   `subagent_worktree_write_guard` loses its binding and has nothing to judge; a TDD sub-agent's
   red phase (failing tests on disk) lands in the coordinator's tree and its commits; and
   `worktree_create` would have to refuse every `isolation: worktree` dispatch, so an agent
   definition that declares isolation can no longer be used at all.
2. **Allow only the daemon-made sub-agent worktree branch (coordinator's position).** A branch
   created through the `WorktreeCreate` event (`worktree_create_handler.py:261`, named by
   `worktree_dir_name`) is recorded as ephemeral. It lives under a TTL, must land on the default
   branch by fast-forward or a true merge, and is then deleted with its worktree. Every other
   branch is refused.
3. Allow any worktree branch (`git worktree add -b` by hand too). Reopens the named-branch door
   the mode exists to close.

**Recommendation: option 2, with one refinement.** The ephemeral branch is local only: in this
mode it is never pushed, so the sub-agent stop guard's unpushed check is replaced by a "landed or
still inside its TTL" check (pushing a throwaway branch to a single-branch remote is the very
branching the owner wants avoided). Identity is the daemon's own creation record, never a name
pattern alone, so `git worktree add -b agent-x` typed by hand is still refused. A branch past its
TTL that has not landed is reported by `branch_sweep` and blocks the next creation, with the
evacuation path that exists today.

## Per-handler change list

| Handler                                                        | Site                                                                                                                          | Today                                                               | In single-branch mode                                                                                                                             |
| -------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| `human_approval_check`                                         | `handlers/pre_tool_use/human_approval_check.py:444` (matches), `:314` (classify_acts), `:266` (moves_main)                    | Coordinator seat: every push and every merge into main needs a cite | PUSH to the default branch and the fast-forward/merge landing of an ephemeral branch drop out of `classify_acts`; DELETE and PERMISSION unchanged |
| `merge_to_main_approval`                                       | `handlers/pre_tool_use/merge_to_main_approval.py:381`; key `worktree.merge_to_main_requires_human_approval` (models.py:2346)  | Off by default                                                      | Config validation refuses the key `true` together with single-branch mode (contradiction)                                                         |
| `branch_creation_guard`                                        | `handlers/pre_tool_use/branch_creation_guard.py:165`, `:218`; `core/branch_creation.py:1354`                                  | Denies only past the WIP cap plus grace                             | Denies every named creation under `R-BRANCH-SINGLE-BRANCH-MODE`; an isolated Agent dispatch is allowed                                            |
| `worktree_create`                                              | `handlers/worktree_create/worktree_create_handler.py:214`, `:261`, `:351` (cap)                                               | Creates `worktree add -b`, judged by the cap                        | Creates and records the branch as ephemeral with its creation time; refuses when an expired, unlanded ephemeral branch exists                     |
| `worktree_remove`                                              | `handlers/worktree_remove/worktree_remove_handler.py:146`, `:276`                                                             | Deletes the branch when merged                                      | Unchanged; it is the delete half of landing                                                                                                       |
| `branch_stop_guard` / `branch_subagent_stop_guard`             | `handlers/utils/branch_stop_guard_base.py:113`; `stop/branch_stop_guard.py`; `subagent_stop/branch_subagent_stop_guard.py:41` | Judges touched branches; default only with `include_default`        | Main thread: default branch judged (unpushed or dirty); sub-agent: ephemeral branch must be landed or inside its TTL, never told to push it       |
| `destructive_git`                                              | `handlers/pre_tool_use/destructive_git.py:256` (force push), `:353` (branch -D)                                               | Blocks force push, history rewrite, forced deletes                  | Unchanged. `branch -D` of a landed ephemeral branch is already lossless                                                                           |
| `ancestry_preserving_merge`                                    | `handlers/pre_tool_use/ancestry_preserving_merge.py:230`                                                                      | Blocks squash/rebase merges                                         | Unchanged (landing is ff or true merge)                                                                                                           |
| `agent_isolation_advisor`                                      | `handlers/pre_tool_use/agent_isolation_advisor.py:126`, `:155`                                                                | Suggests `isolation: worktree` with live peers                      | Unchanged advice; text adds "the branch lands on the default branch, it is never pushed"                                                          |
| `subagent_worktree_write_guard`                                | `handlers/pre_tool_use/subagent_worktree_write_guard.py:261`                                                                  | Binds an agent to its linked worktree                               | Unchanged                                                                                                                                         |
| `dispatch_declaration`                                         | `handlers/pre_tool_use/dispatch_declaration.py:238`                                                                           | Plan-folder declaration                                             | No branch assumption; unchanged                                                                                                                   |
| `branch_sweep`                                                 | `handlers/session_start/branch_sweep.py:116`, `:120`                                                                          | Reports unpushed, merged, dormant, over-cap                         | Reports any non-default branch as a violation, expired ephemeral branches with the land-or-evacuate fix; no pool/cap lines                        |
| `branch_pool_pressure_advisor` / `branch_pool_pressure_prompt` | `handlers/pre_tool_use/branch_pool_pressure_advisor.py:41`; `handlers/user_prompt_submit/branch_pool_pressure_prompt.py:36`   | Pool pressure warnings                                              | Silent (no pools in this mode)                                                                                                                    |
| `cleanup_after_merge`                                          | `handlers/post_tool_use/cleanup_after_merge.py:129`, `:150`                                                                   | Cleans branches merged into default                                 | Unchanged; it is how a landed ephemeral branch goes                                                                                               |
| `git_upstream_checker`                                         | `handlers/session_start/git_upstream_checker.py:104`, `:108`                                                                  | warn / agent-pull / auto-pull when behind; gone-branch report       | Mode default becomes `auto-pull` (ff-only, clean tree) unless set; gone-branch report kept                                                        |
| `merge_qa_advisor`                                             | `handlers/pre_tool_use/merge_qa_advisor.py:187`                                                                               | Changed-green ref for feature branches                              | Unchanged (applies to an ephemeral branch landing)                                                                                                |
| `release_merge_freeze`                                         | `.claude/project-handlers/pre_tool_use/release_merge_freeze.py:114`, `:256`                                                   | This repo's project handler; freezes main while a release is open   | Not shipped to client projects; no change                                                                                                         |
| `branch_touch_recorder`                                        | `handlers/post_tool_use/branch_touch_recorder.py:94`                                                                          | Records touched branches for the stop guard                         | Also records the default branch touch                                                                                                             |

## Goals

- One setting, `branches.mode`, states a single-branch workflow and every branch handler reads it.
- A coordinator seat's commit-and-push to the default branch passes with no cite in that mode.
- Named branch creation is refused in that mode; daemon-made sub-agent worktree branches are allowed,
  TTL-bound, landed and deleted.

## Non-Goals

- No change to force push, history rewrite, secret, sensitive-content or pre-commit gates.
- No auto-detection of the mode from a project's CLAUDE.md.
- No top-level `repo_mode` alias.

## Tasks

### Phase 1: Config

- [x] ✅ **Task 1.1**: TDD: `branches.mode` (`feature-branch` | `single-branch`) and
  `branches.ephemeral_ttl_hours` on `BranchesConfig`; validation refuses single-branch with
  `worktree.merge_to_main_requires_human_approval: true`. Tests in
  `tests/unit/config/test_branches_mode.py`; `BranchesConfig.single_branch` is the one check
  every handler reads.
- [x] ✅ **Task 1.2**: Ephemeral-branch record (written by `worktree_create`, read by the guards),
  beside the existing branch touch records. No new store: the creator record `worktree_create`
  already writes (`hooksDaemonRoute = worktree_create` plus `hooksDaemonCreated`) is the record.
  `core/ephemeral_branches.py` reads it (`ephemeral_branches`, `is_ephemeral`, `landed`,
  `expired_unlanded`); a hand-made branch with an agent-shaped name is not ephemeral.

### Phase 2: Gates

- [x] ✅ **Task 2.1**: `human_approval_check`: a push to the default branch is not an act in
  single-branch mode. Tests cover `git push`, `git push origin main`, `HEAD:main`, a push of
  another branch (still an act), `--force` (still `destructive_git`), and a delete (still an act).
  Only a plain push (`-u`, `-q`, `-v`, `--progress`, `--atomic`) whose every destination is the
  default counts; force, `+`, delete, `--all`, `--tags`, `--no-verify` and unreadable words stay
  acts. A fast-forward or true merge of ephemeral branches also drops out; a squash, a `gh`
  merge or a named branch does not (`test_human_approval_single_branch.py`).
- [x] ✅ **Task 2.2**: `branch_creation_guard` + rule `R-BRANCH-SINGLE-BRANCH-MODE`: every creation
  route refused; isolated dispatch allowed; feature-branch mode unchanged (regression tests).
  The pools are not consulted in this mode (`test_branch_creation_single_branch.py`).
- [x] ✅ **Task 2.3**: `worktree_create`: record ephemeral branches; refuse while an expired
  unlanded one exists. The record is the creator record it already wrote; the pool caps are
  skipped in this mode, and an unreadable record or default branch refuses
  (`test_worktree_create_single_branch.py`).

### Phase 3: Stop and hygiene

- [x] ✅ **Task 3.1**: Stop guards: default branch judged; sub-agent ephemeral branch judged as
  landed-or-within-TTL, never "push it". Overdue: `StopCheck.EPHEMERAL_UNLANDED`, fixed by
  `git merge --no-ff`; pool pressure is not judged (`test_branch_stop_guard_single_branch.py`).
- [x] ✅ **Task 3.2**: `branch_sweep`, pool advisors, `git_upstream_checker` mode default.
  `ladder_notice` is silent, so every pool advisor is; the summary is `single_branch_lines`
  (`test_single_branch_hygiene.py`).
- [x] ✅ **Task 3.3** (found in Task 3.2): `ancestry_preserving_merge` (Plan 00655, merged
  while this plan was open) refused every direct push to the default branch. Single-branch mode
  now lets direct commits through as `allow_direct_commits` does; fast-forward landings stay
  refused, so every landing fix names `git merge --no-ff`. Setting the mode is reported by the
  guard-drift check as an owner-only switch.

### Phase 4: Docs and dogfood

- [x] ✅ **Task 4.1**: Document the mode in the branch config docs and `explain-handler` text of
  each changed handler; example config (`docs/guides/CONFIGURATION.md`,
  `examples/single_branch/hooks-daemon.yaml`, release callout 008, config-changes v3.80.0: this batch lands before v3.80.0 ships, so the two keys
  were folded into that release's staged manifest).
- [x] ✅ **Task 4.2**: Acceptance tests for the push-allowed and branch-refused cases; a client-mode
  test in a scratch single-branch repository. The acceptance tests are `harness_cannot_produce`
  (this repository is feature-branch); the client-mode probe is in
  `subagent-reports/261211-implementation-opus.md`, with the independent review's fixes.

## TDD notes

- Every handler change starts with a failing unit test parametrised over both modes, so the
  feature-branch default is pinned by the same test that adds the new behaviour.
- Git-shaped tests use real temporary repositories (as the existing branch-creation and stop-guard
  tests do), not mocked `git` output.
- `classify_acts` gets table tests for the push destinations it must and must not drop.

## Success Criteria

- [x] With `branches.mode: single-branch`, a coordinator seat's `git commit && git push` to the
  default branch is allowed with no cite.
- [x] Every named branch creation route is denied under `R-BRANCH-SINGLE-BRANCH-MODE`.
- [x] An `isolation: worktree` sub-agent works, lands on the default branch and its branch is deleted. The hook
  path and every landing guard ran live in a real client install in single-branch mode: the worktree-create hook
  made the branch from origin, a fast-forward landing was refused (`R-GIT-MERGE-FF-DEFAULT`), the true merge and push
  were allowed, and the worktree-remove hook deleted the worktree and its branch. The model-driven Agent dispatch
  could not run, because a nested `claude` cannot log in here (harness limit, as in Plans 00501 and 00467).
  Evidence: [evidence/live-run-261212/README.md](evidence/live-run-261212/README.md); coordinator ruling journalled.
- [x] Feature-branch mode behaviour is unchanged (full QA passes): CI on #659 at `56f094b33`, green.
- [x] The change is recorded in the pending-release holding area before the plan is marked Complete.

## Delivery & Milestones

- Issue #616 filed.
