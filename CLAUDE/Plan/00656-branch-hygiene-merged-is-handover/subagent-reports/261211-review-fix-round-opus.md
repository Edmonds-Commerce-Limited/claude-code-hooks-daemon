STOPPING BECAUSE: the review of the fixed range is done.

**Verdict: approve. One important finding to file as non-blocking, plus nits.** I exported `dad49c45b` and ran the 9 touched test files: 341 passed. Each red commit comes before its fix. I exported `e90384628` as well, and both #654 tests fail there as they should.

**Checked, and correct:**
- **r1, 2.8:** The session ID is now passed in. When it is None, every session directory is left alone.
- **CLI own-session check:** `is_session_dir_of` is right. The old check, `name.endswith("-" + full_id)`, never matched a real ID, because directory names end in the 8-character short ID. The CLI's own-session guard was silently broken before, and now it actually keeps its own directory.
- **r1, budget:** The auto run gets 5 s / 100k inodes and classifies once.
- **r1, switch:** `auto_apply` and the TTL `"*"` test are in.
- **2.6:** All five fixes are in: finished states, the `team_seat` injection (the registry sets it by attribute), skipped teams, the lazy read, and redacted records.
- **#654:** I found no path to deleting something protected:
  - A link entry stops at the "link" check in `_held_reason` before any marker check.
  - A link to a directory that holds a marker is caught, because `lstat` follows intermediate links.
  - A link to a file gets ENOTDIR, then S_ISLNK, and reads as kept.
  - A plain file inside a kept directory is caught by the ancestor walk.
  - If the entry turns into a directory between checks, S_ISDIR reads it as kept.
- **`pre_push_guard`:** it now calls the same function the CLI aliases.

**IMPORTANT (confidence 75): the empty-session pass ignores `own_session`.**
- Location: `scratch_apply.py:500-503` calls `remove_empty_sessions` (`scratch_deletion.py:172`), which uses `held=lambda: False`. Only the None case skips it.
- Scenario: a session runs for more than its TTL without writing scratch. Its directory, created at SessionStart and holding only the manifest, is removed by any prompt's automatic run. That includes the session's own prompt, so the docstring's "its own session directory is never touched" (`branch_hygiene_runner.py:89`) is false.
- Fix: pass `own_session` into `remove_empty_sessions` and skip `is_session_dir_of` matches. Add a test.

**Nits:**
- `scratch_verdict.py:387`: the ancestor walk goes all the way to `/`. A marker in the scratch root (or above) keeps every top-level plain file, while a top-level directory under the same marker is still deleted. That is inconsistent.
- `branch_stop_gate.py:489`: in warn mode, and after the guard has given way, over-cap branches that a waiting question cites now show up in the advisory context and in `_record_given_way`. This is advisory only.

The two exported trees (`head/` and `red/`) and the test outputs are in `/workspace/untracked/worktrees/plan-00656-wrapup/untracked/scratch/rev656w/`.