# Routine 00004: scratch sweep

**Status**: Retired
**Created**: 2026-11-21
**Owner**: joseph
**Trigger**: schedule
**Period**: 7 days
**Grace**: 3 days

## Purpose

Retired by Plan 00665. Scratch entries are removed by their declared time limit (the `ttl-*` folder each sits in) by
the daemon's own runner at session start, so there is no sweep, no archive and no cap to run by hand. Nothing here is
left to do; the folder stays so the routine's number is never reused.
