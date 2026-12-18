# Re-check 2, the owner and coordinator rulings item by item, on 533b2fffb

Independent reviewer, read-only, did not build the code. Private quotes for R10 are held in the coordination evidence store, not here.

**Verdict: FAIL.** Rows R1, R10 and R11 are PARTLY. The other nine are MET.

**Tests:** 9 targeted files on the tip (chain invariant, typed local delete, `delete-branch`, the detached-HEAD guard and its authoring commands, the prose matcher, bulk clean, `test_audit_error_hiding`, shell segmentation): 801 passed in 327 s. A second run of three of those files: 527 passed.

## Rows

**R1 PARTLY.** Every Set 1 and Set 2 gap traceable to a fix commit is on the base, since `a06ba1eab` is an ancestor of `2df7c1dfc`. Three gaps fail:

- **A5 docs (Set 2, ruling O1): NOT done.** At `533b2fffb` the text still says a branch's pull request must have closed unmerged:
  - `core/branch_reject_remote.py:1` and the bullet at `:10`
  - the `delete-branch --remote-only` help at `daemon/cli.py:16004`
  - This contradicts `fef2cdc23`, which is on the base.
- **C3 grandfathering (Set 1): no evidence.** No commit or code lets the daemon's own upgrade commit past a full pool.
- **C1 (Set 2): no commit found** for naming the kept branch or the stale ladder wording.
- GAPS.md still lists many rows as "Build" that are now merged. It needs a refresh.

**R2 MET.**

- `git diff --stat 4399418d3 5180f41d9` is empty, and `5180f41d9` reverses all four files that `feb4efb0c` touched.
- The only net change to `secret_file_guard.py` (around lines 2299-2316) swaps `is_file()` for `path_is_file(unreadable_means=False)` and adds an INFO log. An unreadable stdin candidate is still skipped, and the existing "none read means unjudged" deny path is unchanged. Nothing new fails closed.
- Outside R2's scope, for the coordinator under A1: `78f48aa3e` (a ledger clear fails closed), `e92c290be`, and callout 166 (a ref reset whose old or new tip can't be read is refused). These keep data or deny a named dangerous command, so the reviewer reads them as consistent with A1.

**R3 MET.** `router.py:24` sets `_ALLOW_IS_FINAL_EVENTS` to PermissionRequest only; `chain.py:1176` makes `ends_on_allow` depend on `allow_is_final`; `test_allow_never_ends_the_chain.py` (`b3a98b6bf`) asserts `[R-GIT-RESET-HARD]` against the handler's declared rules and passes.

**R4 MET.** The refusal text at `destructive_git.py:588-591` and `:975-985` names `hooks-daemon delete-branch`. `test_destructive_git_typed_local_delete.py` covers the refusal. `2b87ec35d` adds a test where `delete-branch` really deletes a merged branch. All pass.

**R5 MET.** Priority 20 (`priority.py:505`). `_git_is_command_head` uses the shared `peel_command_wrappers` (guard lines 260-276); the private wrapper table was dropped in `bb6382601`. `_writes_no_commit` allows `--dry-run`/`--help`/`-h`, and a message value is skipped. Commit-message prose is not judged.

**R6 MET.** The harness runs against `build_fixture_repo` and `private_daemon` (`tests/acceptance/playbook_fixture.py`); HEAD moves only on the fixture. `failures.extend(branch_state)` replaced the old warning. No skip was added; `tests/acceptance/conftest.py` is unchanged in the range.

**R7 MET.** In `cd5cfa3a7`, a ref check that returns None keeps the branch, adds it to `skipped` with the reason, and appends it to `remaining`. The `_apply_in_batches` resume path counts anything that isn't False.

**R8 MET.** `error_hiding_exclusions.json` loses 138 lines and gains none. `_logs_the_caught_exception_at_warning` requires the sanctioned helper with a specific reason, the caught name as its second argument, no `**` unpacking, no rebinding of the caught name before the call, and WARNING or above; it counts only before the return in the same except body.

**R9 MET.** No suppression comment, skip or xfail was added. `--no-verify` appears in two git option-name tables and in one commit inside the throwaway playbook fixture repo (`playbook_fixture.py:121`); none skips this repo's own hooks.

**R10 PARTLY.** Five places say which forms a fix in this range newly covers, which reads as a list of what the installed release still misses: the message bodies of `bb6382601`, `767eaa347` and `07df749bc`, the subject of `f757f6122`, and the header line of `tests/unit/handlers/pre_tool_use/test_destructive_git_quoted_refspec.py`. Describing what a fix covers is normal practice, but the handoff's own norm is wording that lists no forms. The four commit messages are published history and cannot change without a rewrite.

**R11 PARTLY (ruled exception).** The range is linear: 53 first-parent commits, no merges, `2df7c1dfc` an ancestor. Every remote-ref reflog entry is an ancestor of the tip, so nothing was force-pushed or rewritten. Only `6679bd763` lacks the Co-Authored-By trailer, and the R12 ruling keeps it.

**R12 MET.** `6679bd763` is an empty commit, the first after the base.
