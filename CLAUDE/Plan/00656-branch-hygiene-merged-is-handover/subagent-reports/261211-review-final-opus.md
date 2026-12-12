STOPPING BECAUSE: the review is done and the report follows.

**Verdict: APPROVE.** I found no blocking defects in either part.

**A. Last range (5f13379be..c51b1bba7): all three claims check out.**
- **Working-tree grep:** `scratch_references.py:300` `_tree_records` now runs a fresh grep for every root and sub-root. Only `_revision_records` (around `:276-283`) still reads `_cached_hits`. `TestKeepWins` shows a reference written between two roots is still found.
- **`scan_cache`:** the field is gone from `ScratchSources`. It is now a parameter of `project_git` and `classify` (`scratch_apply.py:181,204`). The only callers that pass one are the dry report and its worktree reports (`cli.py:7140,7141,7372`). Apply (`scratch_apply.py:496`) and the daemon path (`cli.py:7490`) build a new cache for each classification.
- **`keep_marker_present` callers:** `root` is required (`scratch_verdict.py:338`). Every caller in src/ passes the swept root:
  - `scratch_apply.py:387` passes `resolved`
  - `scratch_sweep.py:855` passes `root`
  - `scratch_deletion.py:171` passes `root`
  - `scratch_verdict.py:394` passes `root` (the ancestor walk)

**B. Whole-branch hygiene sweep (origin/main...branch): clean.**
- No `noqa`, `type: ignore`, `nosec` or `pragma: no cover`.
- No `shell=True`, `os.system`, `eval`/`exec`, `pickle` or `yaml.load`. The new `subprocess.run` calls take a list of arguments.
- No dated or "Prior vX" comments, no secrets, no sed in any .sh file, and no files added under untracked/ or scratch paths.
- The added `print` calls are deliberate CLI output in `cli.py`.
- Every broad `except` either logs through `log_and_continue` or returns a named refusal. `branch_hygiene_runner.py:72` falls through on purpose, as its docstring says.
- ruff and mypy pass on all 26 changed Python files.
- The targeted pytest run over the scratch apply, references-cache, verdict and deletion tests passed: 209 tests.

**Nits:**
1. `test_scratch_apply.py` `TestEveryDeletionCallerPassesTheSweptRoot`: the test doesn't patch `scratch_deletion.keep_marker_present`, so it misses the `scratch_deletion.py:171` caller. mypy and the required argument cover that caller anyway.
2. `scratch_verdict.py:393-397`: if `entry` is not under `root`, the parent walk never meets `root` and keeps checking ancestors up to `/`. That only keeps more files, never fewer, but it is not the documented "up to root" behaviour.
3. The class name `TestKeepWins` in `test_scratch_references_cache.py` doesn't describe what it tests.