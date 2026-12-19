# Acceptance walk: Plan 00665 A1 to A7 against release tip 7125a9eb2

Walked by seat .4's builder in a detached worktree at the release tip. Probes used throwaway repositories with a bare
remote. A5 and A8 come after the release and were not walked.

| Criterion | Verdict | Evidence                                                                                                                                                   |
| --------- | ------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| A1        | PARTIAL | The sweep deletes the merged remote branch at once. The local branch and worktree go on the first run after the 3600 s worktree grace. No end-to-end test. |
| A2        | PASS    | No-backup-ref, lease, stale-tracking and surviving-content tests pass. The probe left unmerged and name-only branches untouched.                           |
| A3        | FAIL    | State 2 (recorded as handed to a named lane's open pull request) is not built. States 1 and 3 exist. No test rules out a fourth outcome.                   |
| A4        | PASS    | `test_branch_park_never_publishes` and the park expiry tests pass. An expired park is named once, with routes that push nothing.                           |
| A6a       | PASS    | `test_stop_guard_detached_reflog::TestAReflogOnlyCommitIsNamed`.                                                                                           |
| A6b       | PASS    | `TestAPrunableWorktreeIsChecked`.                                                                                                                          |
| A6c       | PARTIAL | The probe placed a foreign clone at a vendor path and under `.claude/worktrees/`. Pools counted 0 and the sweep changed nothing. No pool-level test.       |
| A7        | FAIL    | There is no table-driven fixture over the rule IDs. The stop guard's fix line for an unpublished branch with commits is `git push -u <remote> <branch>`.   |

## Release-line test fix found on the way

Three tests in `tests/unit/core/test_branch_remediation_quoting.py` failed on 7125a9eb2, for two reasons:

- The fixture branch had no commit of its own, so the restored young-branch protection kept it.
- One test expected a restore command from a merged delete. Since A1, a merged delete reports one line instead.

The fix is test-only and leaves the protection unchanged: commit 620f6bdc5, branch `fix/s2-remediation-quoting-fixture`.

## Decisions the findings need

- **A1:** decide whether "after a seat merges" allows the one-hour worktree grace, or whether a seat's own cleanup after
  merge must skip it.
- **A3:** state 2 needs a recorded hand-off (the branch, the lane and the open pull request) that the stop gate accepts.
  It is unbuilt, so A3 cannot pass as written.
- **A7:** the stop guard secures unpushed work by advising a push. The criterion forbids publishing. The fix line has
  to offer a local route first (park, or commit onto a held ref), or the criterion has to allow a push of the agent's
  own branch. The table-driven fixture is also unbuilt.

## Missing tests

- A1: an end-to-end test with a bare remote that merges and runs the hygiene pass, then asserts zero merged refs and
  zero worktrees, stating the grace.
- A2: a named test for the name-only match.
- A6c: pools and the sweep ignore a nested foreign clone, in both locations.
- A7: the table-driven fixture over the rule IDs.
