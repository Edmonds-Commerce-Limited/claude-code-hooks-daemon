# Review: PR #660, the meta-worktree spec cache (Plan 00652 Task 2.7)

Independent review by a code-reviewer sub-agent of the whole PR against main. **Verdict: APPROVE**, with four low
findings, all fixed afterwards (see the end). Targeted tests at review time: 49 passed.

## Staleness: no stale serve found

The file is stat'ed before it is read (`git_repo.py:1002-1027`), so an edit that lands between the two is stored
under the old signature and re-parsed on the next call.

- **Same size, same tick:** caught by `st_ctime_ns`, and by the 2 s racy window.
- **Rename-replace:** caught by the new inode and ctime.
- **Edit through a symlink:** `stat()` follows the link, and the key uses `resolve()`.
- **Delete then recreate:** a reused inode still gets a new ctime.
- **Future mtime:** the age is negative, so the file counts as racy and is never cached.
- **2 s-granular filesystem:** the window equals the tick.

## Other checks

- **Thread safety:** every cache access is under `_META_SPEC_LOCK`; `MetaWorktreeSpec` is a frozen dataclass of a
  `str` and a `Path`, so callers cannot mutate it.
- **libyaml:** `CSafeLoader` uses the same constructor and resolver as `SafeLoader`, so tags, last-wins duplicate
  keys and YAML 1.1 booleans parse the same; the helper falls back to `SafeLoader` when libyaml is absent or the
  document is too deep. `Config.load` on main already uses it.
- **Invalid config:** still raises `ValueError` on every call; a failed parse is never cached.
- **TDD:** `7f8afd37a` is red for the right reason (4 tests fail on the parse count and the `yaml.safe_load` trap).
  `ef20153aa` is red only through an ImportError at collection. In `2ea27c915` every test errors at setup because
  `_now_ns` does not exist yet, so none proves the racy window on its own (finding B).

## Findings

- **A. Low: the broad `except OSError` could fail open** (`git_repo.py:1004`). The code before the cache used
  `Path.is_file()`, which re-raised anything other than ENOENT, ENOTDIR, EBADF or ELOOP. The cache turned EACCES or
  EIO on `stat` into "no meta spec", and `meta_worktree_raw_git.py:104` would then allow a raw `git commit` or `git push` in the meta worktree that it should deny.
- **B. Low:** the two staleness tests would pass without the racy window, because nanosecond ctime changes anyway.
- **C. Low:** on NFS a cached attribute can be stale for up to `acregmax`.
- **D. Docs:** PLAN.md Task 2.7 did not mention the racy window, the S_ISREG rule or the libyaml parse.

## Fixes

- **A:** `2c243b698` (red: PermissionError and EIO were not raised), `f02afdcc2` (green). Only ENOENT, ENOTDIR,
  EBADF and ELOOP count as absent (`_ABSENT_ERRNOS`); everything else re-raises so the caller fails closed.
- **B:** `d640b5058`. A `_stat_config` seam lets tests drop ctime and sub-second precision. With the window patched
  to 0 the coarse-filesystem tests fail (the same-tick edit is served stale); with the window they read fresh. The
  tests and the seam landed in one commit; the failure without the window was checked by a patched run.
- **C:** a docstring sentence on `load_meta_worktree_spec`, in `f02afdcc2`.
- **D:** `cfeb0f6e5`.

Targeted run after the fixes: 1,474 passed (the cache tests, `test_meta_worktree_raw_git.py` and the
`test_destructive_git*` files); ruff, black and mypy clean.
