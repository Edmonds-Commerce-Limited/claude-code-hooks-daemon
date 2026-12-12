# Plan 00664: Recursive-read guard denies roots it cannot resolve with certainty

**Status**: Not Started
**Created**: 2026-12-12
**Owner**: dev
**Priority**: High
**Recommended Executor**: Opus
**Execution Strategy**: Single-Threaded

## Overview

The secret-file guard judges recursive reads (a recursive grep, a link-following find, a recursive archive and similar) by working out where each read starts and what it can reach. #676 made that resolution stricter: a read root the guard cannot place with certainty is now denied, with a message saying how to rephrase. That rule does not yet cover every way a command can build or hide a read root.

This plan extends the same rule across the guard: wherever the guard cannot resolve a recursive read's root, or the directory it runs in, with certainty, it denies rather than leaves the read out. A false deny costs an agent one rephrase. A read left out is allowed, so it costs the protection.

Held until after the v3.80.0 release. The working list of cases is kept privately by the team coordinator and is not reproduced here.

## Goals

- Every path by which the guard can fail to place a recursive read's root ends in a deny with a rephrase hint, never in the read being skipped.
- Plain everyday reads keep today's verdicts: a literal path, a quoted literal path, a plain variable the guard places exactly.
- Hot path: no new filesystem work for commands with no recursive read.

## Non-Goals

- No full shell interpreter. The guard models what it can model exactly and denies the rest.
- No change to non-recursive reads, which keep their current judgement.
- Cases that need a different technique are deferred to a later plan and tracked privately by the coordinator. One needs file identity across a whole tree, and one depends on filesystem behaviour this host cannot exercise. Neither fits a check that judges a command without walking the tree.
- Programs the agent writes to disk and then runs are out of scope here; they need a write-time defence. The guard judges command text, so it judges script text only when that text is part of the command (an inline body, a heredoc or here-string, or text piped to a shell). A script run from a file keeps today's verdict, like any other program on disk. This item is tracked with the two above.
- Wider recognition of less common shells, and of programs that run their argument as a shell command, moves to a follow-up plan after the point release. These forms behave the same on main today, and the list has no natural end, so it is better maintained as data than as a growing set of special cases.

## Tasks

### Phase 1: Find every place a root is left out

- [ ] ⬜ **Task 1.1**: Audit the recursive-read resolver and the guard for every branch where a read, or its root, is dropped instead of judged. Record the branch list in this plan's private working notes, not in the tracked tree.

### Phase 2: Fail closed, test first

- [ ] ⬜ **Task 2.1**: For each branch, a failing handler-level test with invented paths, then the change that turns "left out" into an uncertain-root deny.
- [ ] ⬜ **Task 2.2**: Regression cases for the plain everyday reads named in Goals.

### Phase 3: Review

- [ ] ⬜ **Task 3.1**: An independent security review of the change against the coordinator's private case list, plus a seat-level re-probe.

## Success Criteria

- [ ] Every case on the coordinator's private list is denied, shown by tests that use invented paths only.
- [ ] Every test on main passes, and the whole unit suite passes. The one exception is the resolver assertions added by #676 that expected an unplaceable root to be left out: they change to expect a deny, which is strictly stricter.
- [ ] No plain everyday read changes verdict.
- [ ] The change ships through the pending-release holding area `CLAUDE/UPGRADES/UNRELEASED/release-notes/`.

## Delivery & Milestones

- Plan filed after #676 merged; held for after v3.80.0.
- Ships as a point release right after v3.80.0, not in it.
