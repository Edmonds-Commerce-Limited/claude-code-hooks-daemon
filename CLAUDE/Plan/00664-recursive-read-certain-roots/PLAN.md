# Plan 00664: Recursive-read guard warns on roots it cannot place

**Status**: Not Started
**Created**: 2026-12-12
**Owner**: dev
**Priority**: High
**Recommended Executor**: Opus
**Execution Strategy**: Single-Threaded

## Overview

The secret-file guard judges recursive reads in Bash command text (a recursive grep or rg, a find, a recursive listing and similar) by working out where each read starts and what it can reach. Today some ways of building or hiding a read root make the guard leave that read out silently: no deny, and no warning either.

This plan closes those gaps under the standing owner rule for the secret guard: it never fails closed. It denies only on a positive finding, and on doubt it allows the call with a loud advisory saying what was not checked (owner ruling A1, Plan 00483; `CLAUDE/ARCHITECTURE.md`, "What this ruling does not change"; the `secret_file_guard.py` module docstring, "Deny only on a positive finding"). So:

- A recursive read whose root the guard places, and which holds or reaches a protected file according to the protected-file index, is denied.
- A recursive read whose root, or working directory, the guard cannot place gets a WARNING naming what was not checked. It is never denied.
- No recursive read is left out without one of those two outcomes.

The commit gate still scans what reaches git, so an unplaceable read stays covered there.

## Scope

- In scope: recursive reads in Bash command text.
- Out of scope: `Write`/`Edit` content. That branch already only warns on words it cannot place, which matches the rule above.

## Goals

- Every way the guard can fail to place a recursive read's root ends in an advisory, never in the read being skipped silently.
- A placed root that reaches a protected file is denied, however the root was spelt.
- Plain everyday reads keep today's verdicts: a literal path, a quoted literal path, a plain variable the guard places exactly.
- Hot path: no new filesystem work for commands with no recursive read, and no tree walk during a call.

## Non-Goals

- No full shell interpreter. The guard models what it can model exactly and warns on the rest.
- No change to non-recursive reads.
- No new deny for an unplaceable root, now or as a later step; that would break the owner rule.
- Programs written to disk and then run are not judged here. The guard judges command text, so it judges script text only when that text is part of the command.

## Cases

Tests reference each case by its ID. Every test uses invented paths only. Cases are described by class; no exact command spelling is recorded here.

| ID    | Class                                                                                                | Expected                                 |
| ----- | ---------------------------------------------------------------------------------------------------- | ---------------------------------------- |
| RR-01 | Root is a literal path that reaches a protected file                                                 | Deny                                     |
| RR-02 | Root is a quoted literal path that reaches a protected file                                          | Deny                                     |
| RR-03 | Root is a plain variable the guard expands exactly, reaching a protected file                        | Deny                                     |
| RR-04 | Root is given via a variable the guard cannot expand                                                 | Advisory, allowed                        |
| RR-05 | Root is produced by a command substitution                                                           | Advisory, allowed                        |
| RR-06 | Root is reached through a working-directory change the guard cannot place                            | Advisory, allowed                        |
| RR-07 | Root comes from shell expansion the guard does not model (brace, tilde-user, glob it cannot resolve) | Advisory, allowed                        |
| RR-08 | Recursive read runs inside a shell body passed as an argument the guard does not unwrap              | Advisory, allowed                        |
| RR-09 | Recursive read receives its roots on standard input or from a file list                              | Advisory, allowed                        |
| RR-10 | Protected-file index not built yet, or a cap or deadline reached                                     | Advisory, allowed                        |
| RR-11 | Literal root that reaches no protected file                                                          | Allowed, no advisory                     |
| RR-12 | Command with no recursive read                                                                       | Allowed, no advisory, no filesystem work |

## Tasks

### Phase 1: Find every silent drop

- [ ] ⬜ **Task 1.1**: Audit the recursive-read resolver and the guard for every branch where a read, or its root, is dropped without a deny or an advisory. Map each branch to a case ID above; add a case row for any branch no ID covers.

### Phase 2: Test first, then fix

- [ ] ⬜ **Task 2.1**: A failing handler-level test per case ID, named after the ID.
- [ ] ⬜ **Task 2.2**: Turn each silent drop into an advisory naming what was not checked; keep RR-01 to RR-03 as denies.
- [ ] ⬜ **Task 2.3**: Revise any #676 resolver assertion that expects a deny for an unplaceable root so it expects an advisory.

### Phase 3: Review

- [ ] ⬜ **Task 3.1**: An independent security review of the change against the case table.

## Success Criteria

- [ ] All 12 cases RR-01 to RR-12 have a handler-level test carrying the case ID, and each test passes with the expected outcome in the table.
- [ ] No test expects a deny for a root the guard cannot place.
- [ ] The whole unit suite passes.
- [ ] No plain everyday read changes verdict.
- [ ] The change ships through the pending-release holding area `CLAUDE/UPGRADES/UNRELEASED/release-notes/`.

## Delivery & Milestones

- Targets the next minor release.
