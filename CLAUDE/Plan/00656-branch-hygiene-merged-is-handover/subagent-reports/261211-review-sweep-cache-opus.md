STOPPING BECAUSE: the review is done; findings are below.

**Verdict: APPROVE.** I found no way for the cached path to miss a reference that the uncached path finds. The 8 tests in `tests/unit/core/test_scratch_references_cache.py` pass.

**Your scenarios, checked against `dad49c45b..e096fe974`:**
- **Sub-root pattern refinement:** this holds. Any text matching a sub-root's pattern also matches the parent's (`scratch/` followed by the path characters, which include `/` and `.`). Both matches run to the end of the path characters. So each sub-root match sits inside a parent hit, and `finditer` finds it (`scratch_references.py:239-249`). The "swallowed" and `//./sess2` fixture lines cover this. A sibling such as `sess2` against `sess/` is rejected by `startswith(f"{parent}/")` (`:265`). A symlinked root changes nothing, because derivation depends only on the path strings.
- **Worktrees on different HEADs:** commits are keyed by sha, and only the missing shas are grepped (`:283-297`). A grep output naming a revision that was not asked for is treated as unknown.
- **Each worktree's working tree:** keyed by `(scope, "tree:"+project.root)` (`:308`), so it is per checkout and not shared through the common git dir.
- **Key collision:** the scope is the realpath of the common git dir, and a sha names the same content in any repository.
- **Cache outliving a run:** in the daemon and the apply path, `project_git()` makes a new `ScanCache` for each `classify` (`scratch_apply.py:197`). Only the dry CLI report shares one (`cli.py:7139`), and it deletes nothing. The ls-remote result therefore never outlives a run that could delete.
- **Thread safety:** each call gets its own instance, so the branch-hygiene thread shares nothing.
- **Tests:** the equivalence test compares cached against uncached on 3 checkouts × 3 roots, with a detached commit, a dirty working tree and the unmerged `feat` branch. The count tests fail without the cache.

**Non-blocking (file as plan tasks):**
1. Low, `scratch_references.py:308-316`. A working-tree hit is now cached for the whole `classify` walk. Scenario: the root `untracked/scratch` is grepped at the start of the walk. An agent then writes `docs/x.md` naming `untracked/scratch/sess/foo`, and the sub-root `sess` is reached later. Before, `sess` was grepped again and saw the new line; now it is derived from the earlier hits and misses it. The root's own entries already had this window. Fix: re-check before deleting, or derive only revision hits and always grep the tree.
2. Suggestion, `scratch_apply.py:99`. Any caller can set the `scan_cache` field on a long-lived sources object, which would reuse old answers across runs. Document that it is for one dry report only, or create it inside `cmd_scratch_sweep` only.

I left `untracked/scratch/review-cache-tests.txt` in the worktree (it holds the test output).