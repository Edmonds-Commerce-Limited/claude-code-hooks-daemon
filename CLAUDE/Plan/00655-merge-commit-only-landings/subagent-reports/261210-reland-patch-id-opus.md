# Task 2.7: re-landed topics detected by patch-id at push time

Branch `plan-00655-reland-patch-id`. Answers review finding I6 (`261210-guards-review-opus.md`) and issue #629 comment 2.

## Design

New module `src/claude_code_hooks_daemon/utils/reland_detection.py`, read by both push surfaces through `AncestryPreservingMergeHandler`:

- `_state_finding` (PreToolUse `git push`): `pushed_default_ranges()` (extracted from `direct_commits_pushed` in `default_branch_landing.py`) gives each `(repo, default, tip, base)` once; direct commits and re-landings are both read from the same ranges.
- `pre_push_finding` (git `pre-push` hook): `pre_push_relandings()` reads each default-branch update whose remote sha the clone has.

The reading (`relanded_commits`):

1. New commits: `git log --no-merges --name-only base..tip` (all parents), less `exempt_commit` (root, plan-only, generated CLAUDE.md). Empty commits are dropped.
2. Candidates: one `git log --no-merges --name-only --exclude=<default> --branches --exclude=*/<default> --exclude=*/HEAD --remotes --not <tip>`. That is the unmerged work on every other branch, local and remote-tracking.
3. Cheap prefilter: only commits whose changed-path set appears on both sides get a patch-id (equal patches change equal paths). In the common case no patch-id is computed at all.
4. One `git diff-tree -p --binary --full-index --no-renames --stdin` piped to one `git patch-id --stable` (new `stdin_text` parameter on `run_git`). `--binary` keeps two different binary changes from sharing the "Binary files differ" patch-id.
5. A match names a holding ref (local branch preferred) through `for-each-ref --contains`, on the refusal path only.

Window: each side reads at most `RELAND_WINDOW` (1000) commits, newest first. The reading records `window_capped`, and the refusal says the list may be incomplete. The merge base bounds the candidates naturally, because `--not <tip>` drops everything the default branch already holds.

New rule `R-GIT-PUSH-RELANDED-TOPIC`. When a push carries both re-landings and direct commits, the re-landing leads, because it names the branch to merge, and the direct commits follow in the same detail.

## Deviations from the brief, and why

- **`allow_direct_commits` does NOT exempt re-landings.** Issue #629 (owner): the setting "does not re-enable squash, rebase merges, cherry-pick landings or force pushes, which stay blocked." The brief listed it as an exemption, but the owner's text wins.
- **HEAD's own branch is NOT excluded from the candidates.** Everything the pushed tip holds is already excluded by reachability. Excluding HEAD's branch would only open a hole: pushing a rebased copy while the original topic is checked out is exactly the case to catch.
- **`base` unknown (no remote-tracking default) reads nothing** at command time. The pre-push hook always has the remote sha, or refuses as "remote moved", so the push-time surface still covers it.
- Remote-tracking default copies are excluded by the glob `*/<default>`, so a remote topic literally named `x/<default>` is not a candidate.

## Evidence

- `tests/unit/utils/test_reland_detection.py` (17): cherry-pick onto a merge branch then merged (refused, names `topic`), cherry-pick straight onto main, `--no-ff` merge (allowed), merged topic then revert (allowed), rebased copy merged while the original ref exists (refused), only `origin/topic` holds the original, plan-only exempt, same paths but a different change, empty commits, unknown base, window cap reported.
- `tests/unit/handlers/pre_tool_use/test_ancestry_preserving_merge.py` `TestRelandedTopicPush` (5) and `tests/unit/test_pre_push_guard.py` `TestPrePushRelandings` (4) plus a real `git push` through the installed hook (refused, names the topic).
- Real-repo smoke test on this repository (31 branch refs): the last 30, 300 and 2000 first-parent commits of `origin/main` gave 0 false positives, in 128 to 316 ms.
- Hot-path budget test passes. The reading only runs for a `git push` whose refspec reaches the default branch.

## Not done

- No acceptance test for the new rule. A deny needs repository state (a topic and its copy), which the acceptance harness's command-only tests cannot set up.
- Issue #628's branch-removal proof ("remove it once its work is proven held elsewhere") is the other way to resolve a refusal. The guidance names it but does not link a verb.
