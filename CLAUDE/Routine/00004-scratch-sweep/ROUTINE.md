# Routine 00004: scratch sweep

**Status**: Retired
**Created**: 2026-11-21
**Owner**: joseph
**Trigger**: schedule
**Period**: 7 days
**Grace**: 3 days

## Purpose

Retired by Plan 00665. Every scratch entry declares its time limit (the `ttl-*` folder it sits in). Expired entries are
removed by the daemon's background hygiene run, which a user prompt starts (UserPromptSubmit,
`branch_pool_pressure_prompt`) at most once every 10 minutes for each repository; session start removes nothing. So
there is no sweep, no archive and no cap to run by hand. Nothing here is left to do; the folder stays so the routine's
number is never reused.
