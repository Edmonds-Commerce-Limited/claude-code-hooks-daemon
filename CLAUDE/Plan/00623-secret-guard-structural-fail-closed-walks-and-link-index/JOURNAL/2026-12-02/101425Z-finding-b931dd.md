## 10:14 · finding · — — link-folder-count false positive past LINK_DIRECTORY_CAP

Peer-team report (owner approved removing false positives that keep the core protection): past `LINK_DIRECTORY_CAP` (16) link-holding folders, `_overflow_mention` returned `patterns[0]` for any relative word that `CwdSet.could_be_link`, so a computed `cd` then `shellscripts/toolbox/run.sh` (toolbox a harmless project link) was denied, while the same 8 shapes were allowed with 2 link folders. A pattern list matching nothing still denied.

Fix on branch `worktree-secret-guard-link-overflow`: `CwdSet.link_bases(token)` returns every existing directory whose listing holds the word's first component, and `_overflow_mention` resolves the word from each and denies only on a real protected match, as the under-cap path does. Still fail-closed (returns the first pattern): a glob component, a `..`, a directory that cannot be listed, and the past-the-scan-cap `LinkNames` regime (`named is not None`, over 512 holding directories).

Tests: `tests/unit/handlers/pre_tool_use/test_secret_file_guard_link_folder_count.py`, every case run at 2 and at 20 link folders (verdicts must agree): 8 shapes and a script preamble allowed, a nothing-matching pattern list allowed, 6 reaching words plus a link in the last holding folder denied, an unlistable directory denied. 15 failed before the fix.

Residual: over 512 link-holding directories the guard still judges by name and denies these shapes (N670 regime); not changed here.
