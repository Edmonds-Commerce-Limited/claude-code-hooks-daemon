## 18:21 · action · —

Task 4.8 (D11) done: the human is never asked to delete a branch.

Reworded every removal, park and block message that asked a person to delete, confirm or approve: the branch-limit principle and pool delete condition (constants/branch_guard.py), branch_creation and branch_creation_guard fixes, branch_cleanup and branch_sweep remote-delete advice (no longer "for the owner"), the branch-reject unresolved-review refusal, the delete-branch refusals in cli.py, the worktree scratch blockers, the git_upstream_checker gone-branch advice and the destructive_git push-delete, evacuation and mass-delete wording. The route named instead is `hooks-daemon branch-reject request <name>` (an independent reviewer's verdict), or finish the work, or park it with a reason.

Pin: tests/unit/test_branch_messages_no_human_ask.py scans every string literal in src (docstrings skipped) and fails on a segment that asks a person about a branch, worktree or park; the stand-in policy strings are the only allow-listed files. Plan 00634: test_human_approval_check.py now asserts branch-reject request/approve and delete-branch commands name no ActClass.DELETE (they were already not counted; the test pins it).

Left for Task 4.9: docs/guides/HANDLER_REFERENCE.md line about "stop and ask the human to run it" and the branch practice templates.
