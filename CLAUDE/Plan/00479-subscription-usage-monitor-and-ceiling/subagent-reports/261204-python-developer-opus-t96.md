# Task 9.6: seed UsageRiseMeter from the usage history

Commit `91a9e871f` (code, tests, release note 168); a second commit ticks PLAN.md and adds this report.

## Changes

- `core/usage_snapshot.py`: `read_recent_history(history_file, weekly_resets_at, since)` reads only the last 64 KiB (`_SEED_TAIL_BYTES`) via `_read_tail`, drops a first line the tail cut in half, skips torn or malformed lines (`log_and_continue` with a reason), and keeps lines whose `weekly_resets_at` matches and whose `observed_at >= since`. An unreadable file gives `[]` with a logged warning. Added `usage_history_file` and `resolve_usage_history_file`; the appender now uses `usage_history_file`.
- `core/usage_compaction.py`: `UsageRiseMeter.seed_from_history` (once per meter, flag set first; the lock is now an `RLock` so a concurrent render cannot slip a live reading ahead of the older seeded ones). Seeded readings go through `observe`, so the fall and over-25-point jump rules apply. `projected_minutes` takes `history_file` and seeds when the snapshot has a weekly window.
- Handlers `context_sidecar.py` and `usage_indicator.py` pass `resolve_usage_history_file()`.
- Release note `CLAUDE/UPGRADES/UNRELEASED/release-notes/168-usage-rise-meter-seeded-from-history.md`.

## Tests (written first)

`TestReadRecentHistory` in test_usage_snapshot.py and `TestSeedFromHistory` in test_usage_compaction.py: account filter, lookback, missing/unreadable/torn history, tail-only read, cut first line, once-per-meter, fall rule, jump rule.

## QA

pytest on the two test files plus `tests/unit/handlers/status_line`: 977 passed. black, ruff, mypy clean on touched files. error_hiding: 0 violations (the first run flagged `return None` inside an except; restructured). pyright reports only unresolved pytest/pydantic imports in two test files, an environment artefact (no venv on its path); no source-file findings.

## Not done

`git push` was denied by `human_approval_check` (needs a cited questions-room approval line), so the commits are local only. The coordinator needs to push branch `plan-00479-t92-compact-due`.
