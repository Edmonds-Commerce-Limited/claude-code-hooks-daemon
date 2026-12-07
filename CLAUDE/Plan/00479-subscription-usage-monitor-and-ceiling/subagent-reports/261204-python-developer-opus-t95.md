# Plan 00479 Tasks 9.5 and 9.6 (history): report

Commits: `d207b6d82` (9.5), `69505217b` (9.6 history), plus this report and the plan ticks.

## 9.5 Status-line marker

- RED first: 6 failures (3 indicator tests, 3 core helper tests: missing `projected_minutes`, `status_context_tokens`, `_rise_meter`, the glyph).
- `usage_indicator.py` computes the marker from `pre_limit_compaction_due` (same inputs as the sidecar: snapshot, config, host ceiling, context tokens from the payload, projection from its own `UsageRiseMeter`). It does not read the sidecar, so it works with the sidecar handler off (default).
- Shape: `⏳ compact 7d 98%` or `⏳ compact 5h ~12m`. `explain_segment` adds the glyph and text.
- DRY: the observe/project loop and context-token maths moved to `core/usage_compaction.py` (`projected_minutes`, `status_context_tokens`); `context_sidecar.py` now uses them and lost two unused parameters and an unused constant.
- Docs: `CcySupervisor.md` section; release note 166. No config option.
- Verified: 878 status_line + usage_compaction tests passed; black, ruff, mypy clean.

## 9.6 History

- RED: collection error on the missing `HISTORY_FILE_NAME`.
- `core/usage_snapshot.py`: `usage-history.jsonl` beside the state file; a line is `observed_at`, `weekly_resets_at`, `five_hour`, `seven_day` (percentage and reset only). Appended on a change inside `_persist_locked` (under the tracker lock); heartbeats, repeats and a restart re-reading the same figures append nothing; trimmed to 2,000 lines via temp file and `replace`. A failure is logged and never raised.
- Two existing tests that listed the directory now ignore the history file.
- Verified: 98 tests (snapshot, session state) passed; ruff, mypy clean. Release note 167.

## Review fixes

- RED first: `test_no_marker_while_a_pause_owns_the_compaction` and `test_no_marker_from_another_sessions_reading` failed (marker rendered beside `⏸ usage`; marker rendered from another session's reading). Torn-line, headroom and constant tests were added before the implementation (they could not import `TRIMMED_HISTORY_LINES`).
- Pause chip: `handle` skips the compaction chip whenever the pause chip is set (a live pause owns the compaction, Task 9.3).
- Marker input: `_compaction_chip` builds a throwaway `UsageTracker` from this payload's own `rate_limits`, as the sidecar does; a payload without usage gives no marker.
- History I/O: the duplicate check reads only the last 4 KiB; the file is read in full only when its size could exceed the bound; passing 2,000 lines trims to 1,500 (`TRIMMED_HISTORY_LINES`) atomically, so rewrites happen once per 500 appends (test: inode unchanged on the next append).
- Torn line: a file not ending in a newline gets a leading newline before the next record (test).
- Verified: 888 tests (core usage snapshot, status_line) passed; black, ruff, mypy clean.

## Open

- Seeding `UsageRiseMeter` from the history after a restart: not done. The meter lives in two handlers and keys on `observed_at` stamps; seeding needs a loader plus a decision on whether history older than the 30-minute lookback matters (it does not, beyond the last half hour). Left as an open plan bullet.
