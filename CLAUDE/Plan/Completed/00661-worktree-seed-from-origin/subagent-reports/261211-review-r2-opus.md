# Plan 00661 review r2 (code-reviewer, Opus): re-review of the r1 fixes

Reviewed commits after 64d38bc9f on `fix-655-seed-from-origin`.

**Verdict: approve.** All three r1 findings are fixed. No regressions found. The tests came first: at 1e6b977cc, 7 new tests fail and 107 pass. At HEAD, 597 targeted tests pass.

**1. Failed fetch: fixed** (`worktree_create_handler.py:416-438`).

- **Two creations at once:** the one that loses the ref lock exits non-zero, and `rev-parse` then reads the old or the new value. Both are valid origin commits.
- **Partial refs:** git swaps a ref in whole through its `.lock` file, so a half-written ref is never read.
- **Fetch timeout:** the fetch gets at most 15 s, which leaves about 5 s of the 20 s deadline for `rev-parse`. Everything before the fetch runs locally, so it cannot use up that 5 s.

**2. Warning channel: works, but nobody sees it.**

- The schema allows `systemMessage` (`response_schemas.py:314`).
- `init.sh` prints the warning on stderr and the bare path on stdout. Claude Code reads the path as the last non-empty line of stdout (`remote-docs/code.claude.com/docs/en/hooks.md:3463`), so path extraction is safe.
- Nit: a successful hook's stderr goes only to Claude Code's `--debug` log (`hooks.md:887`). Release note 010 read as if someone would see it, so it should point readers to the daemon log instead.

**3. Opt-out: fixed.**

- With `seed_from: head`, the handler returns before any git call, and a spy test confirms no fetch runs.
- `validate_options` rejects invalid values, and the registry injection test covers the option.
- HANDLER_REFERENCE.md and the release-note callout are correct.

**Nits**

- If a SIGKILL from the `run_git` timeout lands during the ref update, a stale `refs/remotes/<r>/<d>.lock` file can be left behind. Every later fetch then fails, and creation quietly stays on the last-fetched ref. The window is narrow.
- `test_seed_from_head_…` sets `_seed_from` directly. The registry test covers the wiring.

## Disposition

- **Release-note stderr nit:** fixed. Note 010 now names the daemon log as the place to look and says stderr reaches only the `--debug` log.
- **Stale `.lock` nit:** accepted, and recorded under the plan's Accepted Nits. The outcome is still safe (an origin commit, never local work), and only freshness suffers.
- **Test-wiring nit:** accepted, since it is covered by the registry injection test.
