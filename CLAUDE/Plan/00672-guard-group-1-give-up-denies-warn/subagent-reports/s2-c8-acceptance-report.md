# Acceptance walk: Plan 00665 against release tip 7125a9eb2

Worked in /workspace/untracked/worktrees/s2-c8 (detached at 7125a9eb2, plus the fixture-fix commit 620f6bdc5 on top).
Probes: /workspace/untracked/worktrees/s2-c8/untracked/scratch/accept/ (probe_a1.py, probe_a6c.py, outputs \*.out).
Probe command shape: `HOME=<dir> GIT_CONFIG_NOSYSTEM=1 PYTHONPATH=<worktree>/src python -P probe_aN.py <throwaway dir> [aged]`.
Test run: 69 passed (merged-remote-delete, remote-delete stale/surviving, park never publishes, park expiry,
detached/prunable stop guard, stop-guard/gate removal filing, nested-clone disposal) plus the cleanup suite (161 passed)
before the quoting-test fix.

## Pre-step: three failing tests in test_branch_remediation_quoting.py

Cause: two causes, not one. (1) Fixture branch had no commit of its own: the young-branch protection (ccdb34d84) kept it
("just created, no commit of its own") so held-branch and advised-delete tests got no commands. Fixed in the fixture by
giving the branch a commit and merging it. (2) test_the_restore_line_round_trips expected a restore command from a
MERGED delete; since Plan 00665 A1 a merged delete reports one line and no restore command (branch_safety.restore_commands
excludes merged tiers). Replaced by a test of the one-line report plus a patch-equivalent delete whose restore line
round-trips. Protection not weakened. Commit 620f6bdc5.

## A1 finished unit leaves nothing behind: PARTIAL (holds only after a one-hour worktree grace; no e2e test)

- Existing tests: test_branch_merged_remote_delete (bare remote, runner path, lease, no ref added), test_branch_hygiene_runner
  (runner with stubbed sweep). Unit parts only; no merge-then-daemon-cleanup test asserting zero merged refs and zero
  worktrees.
- Probe a1 (bare remote, two agent worktrees, one merged, one not; sweep_handed_over, no open PRs):
  immediately after the merge the sweep removed `origin/agent-merged` but kept the local branch and its worktree:
  `kept: ... it was used within the grace period`. With the 3600 s WORKTREE_GRACE_SECONDS simulated as elapsed
  (probe arg `aged`), the same sweep removed local branch, remote branch and worktree; the unmerged unit and the
  name-only local branch stayed; no new ref was created.
- So "no human step" holds on a later run; "after a seat merges" is not immediate for the worktree and local branch.
- Missing test: end-to-end merge + hygiene run asserting zero merged refs/worktrees, stating the grace behaviour.

## A2 merged remote branches go automatically, unmerged never: PASS (one named sub-case only partly covered)

- Tests: test_remote_delete_branch_adds_no_ref_anywhere, test_the_handover_delete_adds_no_ref_anywhere,
  lease-refused moved tip (handover and runner paths), stale-tracking handler tests (merged-since-fetch, failed live check,
  unmerged gets no hint), surviving-content tests. All pass.
- Probe a1: unmerged remote branch untouched; name-only local branch untouched; no refs added.
- Note: "name-only match" has no test named for it that I could identify; probe shows it untouched.

## A3 agents clean up after themselves: FAIL (state 2 not found) / tests PARTIAL

- State 3 (filed for the removal vote) is built and tested (test_branch_stop_guard_removal, test_branch_stop_gate_removal).
- State 1 (merged and removed) is covered by the hygiene sweep, not by an agent-stop fixture.
- State 2 ("recorded as handed to a named lane's open pull request"): I found no code in branch_stop_guard.py or
  branch_stop_gate.py that records a hand-off to a lane; the only hand-off text is the hard-context-band note. GAPS F1 says
  "merge or hand off to a named lane, or file ... automatically" as Build; the hand-off half is not present.
- No test asserts that no fourth outcome (unrecorded agent branch, local or remote) is possible.

## A4 parking is local and bounded: PASS

- test_branch_park_never_publishes: park and clear push nothing; branch pushRemote and push.default honoured;
  a published branch still goes to the configured remote. Park expiry tests: an expired park becomes open work, the sweep
  and the creation report name it once (`len(named) == 1`) with two routes (branch-reject request, resume and complete);
  neither route is a push. All pass.

## A6a detached worktree holding the only copy named at stop: PASS

- test_stop_guard_detached_reflog::TestAReflogOnlyCommitIsNamed: main-thread stop names the commit with the command that
  gives it a ref (advisory); a ref holding it clears it. Caveat: a sub-agent stop does not scan (by design).

## A6b prunable worktree's commits named before git prunes: PASS

- TestAPrunableWorktreeIsChecked::test_its_unheld_head_is_named_with_a_command_run_from_the_repository (directory removed,
  commit named, note mentions `worktree prune`); negative case where a branch holds the head.

## A6c nested foreign clone never counted or acted on: PARTIAL (holds on the probed paths; no pool-level test)

- Tests: test_merged_disposal_nested_repo (disposal refuses a nested clone), test_worktree_paths (nested checkout
  resolution). Nothing asserts pools or the sweep ignore a foreign clone.
- Probe a6c: a foreign clone with four unmerged branches placed both at vendor/foreign and at
  .claude/worktrees/agent-foreign. read_pools counts OPEN 0, PARKED 0, MERGED 0; sweep_handed_over with grace elapsed
  removed nothing and left both clones and their refs unchanged. Not probed: the worktree-reap CLI against that layout.
- Missing test: pools and sweep ignore a nested foreign clone (both locations).

## A7 every refusal names a fix that loses nothing and publishes nothing: FAIL

- No table-driven fixture over the rule IDs exists, and none fails on a new rule ID (searched tests for the IDs: only
  creation-guard, stop-guard and park-gap tests mention them individually).
- Evidence of a fix line that publishes: core/branch_stop_guard.py:1200, `_unpushed_commands` returns
  `git push -u <remote> <branch>` for an unpublished branch with unpushed commits; this is the fix line of the
  R-BRANCH-STOP-GUARD / R-BRANCH-SUBAGENT-STOP-GUARD finding. The criterion says the fix must not push an unpublished
  branch. (Pool refusals R-BRANCH-WIP-CAP and -DORMANT cite `branch-park`, which no longer pushes per A4.)
- Not walked line by line: the session-start pool report text and R-GIT-PUSH-DELETE-REMOTE fix text.
