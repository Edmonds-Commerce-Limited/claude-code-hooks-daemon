STOPPING BECAUSE: the review is complete; findings are below.

**Verdict: changes requested.** No path in the daemon commits CLAUDE.md any more, but the new "commit it" notice can tell a session to commit the file onto `main`, which is the #648 failure again. The 4 targeted test files pass (32, 122, 7 and 8 tests).

**1. High: the uncommitted notice ignores where HEAD is now** (`core/claude_md_injector.py:950-967`). I reproduced this inline in a temporary repo:
- The daemon writes the block on `work` and leaves it uncommitted, then `git checkout main` carries the dirty CLAUDE.md along.
- `current_notices()` then says the block "was regenerated on main and left uncommitted… commit it with your work, and do not revert it".
- `_branch_notices` stays silent there, because the block is current, so nothing points the other way.

The session is told to commit an unreviewed CLAUDE.md onto home. Separately, `git pull` on main fails if upstream touched the file. A `git checkout` to a branch whose CLAUDE.md differs is refused while the file is dirty. Neither the PLAN table, the decision journal nor CONFIGURATION.md mentions the carry-over. Fix: only give the notice when the checkout is a work branch or a single-branch home, and on a feature-mode home say "carried onto home: switch back, or commit it on a work branch". Document the checkout and pull consequence.

**2. Medium: the notice is wrongly triggered by a no-op write or a hand edit** (`claude_md_injector.py:755` and `:960`). `_wrote_block` is set even when the write changed nothing. After that, any dirty CLAUDE.md earns "the block was regenerated… do not revert it". My probe showed this for a user's own unrelated edit. Fix: set the flag only when the bytes on disk changed. Better still, compare the working tree's block with HEAD's block rather than checking `status` on the whole file.

**3. Medium: the deprecation warning is logged on every load, not once** (`config/models.py:2749-2756`). The `model_validator` runs on every `Config.load`, and nothing caches the load. Loads happen at every SessionStart (`utils/session_action_items.py:70`), on every worktree creation (`utils/secret_file_matching.py:428`), and twice per `regenerate-docs` (`daemon/cli.py:4869` and `:4915`). Configs that set the key still load, and `test_pin_check.py` still covers it. Fix: a module-level once-guard, or warn at daemon start-up only.

**4. Medium: the upgrade script's messages are stale** (`scripts/upgrade_version.sh:153` and `:176`). They still say "in a pull-request worktree… it refuses on a home branch under branches.home_commit: false", which points users at a key that no longer does anything.

**5. Low: a detached HEAD in a linked worktree is written on request** (`claude_md_injector.py:240`). `is_linked_worktree` is checked before `current_branch`, so `regenerate-docs` writes there. The table says a detached HEAD is "Refused". Either check HEAD first, or add the exception to the table.

**6. Low: one notice path has no controller-level test.** The wiring itself is fine: `controller.py:461-480` hands the same injector instance to the provider and to `inject_claude_md`. But no controller-level test asserts the uncommitted notice, and it cannot appear in the SessionStart that starts the daemon, because injection is deferred until after that answer. Add a controller-level test that the notice shows up after `take_deferred_startup`.

**Other questions checked, no defects:**
- No `commit` or `add` path is left in src, cli or skills. `controller.py:442` "(and auto-committed)" is historical rationale.
- `single_branch` is wired correctly. An unresolved home or a detached main checkout is a no-write.
- The rewritten tests check HEAD and the commit count. The `run_git` spy test is real, and the removed tests are either replaced or covered commit plumbing that is now gone. The `work_branch=False` call sites keep home-branch coverage.
- The release note is accurate, apart from finding 1 not being documented.

I could not save a probe script because I have no Write tool here. The reproduction for findings 1 and 2 is an inline `python - <<'EOF'` run: init a repo, branch `work`, `inject()`, `git checkout main`, then `current_notices()`. It should be rewritten as a test. The scratch folder `/workspace/untracked/worktrees/fix-648/untracked/scratch/rv660/` holds the pytest output captures.