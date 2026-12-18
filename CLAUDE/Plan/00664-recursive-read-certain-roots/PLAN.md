# Plan 00664: Secret guard warns on doubt instead of denying

**Status**: Not Started (phase two; phase one shipped in v3.80.0)
**Created**: 2026-12-12 (phase two scoped 2026-12-16)
**Owner**: dev
**Priority**: High
**Recommended Executor**: Opus
**Execution Strategy**: Single-Threaded

## Overview

Phase one of this plan shipped in v3.80.0 as #676 (release note `CLAUDE/UPGRADES/v3/v3.79.0-to-v3.80.0/release-notes/012-recursive-reads-are-judged-with-certainty-or-refused.md`). It made the secret-file guard REFUSE a recursive read in Bash command text when it cannot place the read's roots, and refuse a command whose read search runs past its deadline. An older rule (review 614c P2) already denied a give-up (cap, deadline, unparseable word, internal error) beside a recursive search or glob, and the deadline path denies even a plain command. All of these deny on doubt.

They contradict the standing owner rule for this guard: deny only on a positive finding; anything the guard could not judge (an unresolved variable, a working directory it cannot place, a cap or deadline reached, an internal error, an index not built yet) is allowed with a loud advisory saying what was not checked (owner ruling A1, Plan 00483; `CLAUDE/ARCHITECTURE.md`, "What this ruling does not change"; the `secret_file_guard.py` module docstring, "Deny only on a positive finding"). The commit gate still scans what reaches git.

Phase two turns every deny-on-doubt back into a warning, and closes any branch where a read is dropped with neither a deny nor an advisory:

- A read whose root the guard places, and which holds or reaches a protected file according to the protected-file index, is denied. So is a literal protected path or name.
- Anything the guard cannot place or finish judging is allowed with an advisory. Never denied.

## Scope

- In scope: the secret-file guard's verdict on doubt for Bash commands (recursive reads, globs, and plain commands whose scan hits the deadline, a cap or an error) and for the `Grep` tool.
- Out of scope: `Write`/`Edit` content. That branch already only warns on what it cannot judge (GitHub #516).

## Goals

- Every doubt ends in an advisory, never a deny and never a silent skip.
- A positive finding is still denied.
- Hot path: no new filesystem work for commands with no recursive read, and no tree walk during a call.

## Non-Goals

- No full shell interpreter. The guard models what it can model exactly and warns on the rest.
- No change to verdicts on positive findings.
- Programs written to disk and then run are not judged here. The guard judges command text only.

## Cases

Tests reference each case by its ID and use invented paths only. Cases are described by class; no exact command spelling is recorded here. On main (v3.80.0) RR-04 to RR-10d are denied whenever a recursive read or glob is present, and RR-10a is denied on any Bash command.

| ID     | Class                                                                                 | Expected                                 |
| ------ | ------------------------------------------------------------------------------------- | ---------------------------------------- |
| RR-01  | Root is a literal path that reaches a protected file                                  | Deny                                     |
| RR-02  | Root is a quoted literal path that reaches a protected file                           | Deny                                     |
| RR-03  | Root is a plain variable the guard expands exactly, reaching a protected file         | Deny                                     |
| RR-04  | Root is a word the guard cannot expand or parse                                       | Advisory, allowed                        |
| RR-05  | Root is produced by a command substitution or group                                   | Advisory, allowed                        |
| RR-06  | Root sits behind a working-directory change the guard cannot place                    | Advisory, allowed                        |
| RR-07  | Root uses a glob form the guard does not model (extended or dot glob beside a parent) | Advisory, allowed                        |
| RR-08  | Read runs in a shell that may read startup files, or a body the guard does not unwrap | Advisory, allowed                        |
| RR-09  | Read receives its roots on standard input or from a file list                         | Advisory, allowed                        |
| RR-10a | Judgement hits the deadline (Bash or the `Grep` tool)                                 | Advisory, allowed                        |
| RR-10b | Judgement hits a cap                                                                  | Advisory, allowed                        |
| RR-10c | Judgement raises an internal error                                                    | Advisory, allowed                        |
| RR-10d | Protected-file index not built yet or cannot be loaded                                | Advisory, allowed                        |
| RR-11  | Literal root that reaches no protected file                                           | Allowed, no advisory                     |
| RR-12  | Command with no recursive read                                                        | Allowed, no advisory, no filesystem work |

## Tasks

### Phase 1: Audit

- [ ] ⬜ **Task 1.1**: Complete [DENY-ON-DOUBT-AUDIT.md](DENY-ON-DOUBT-AUDIT.md), the authoritative list of deny-on-doubt tests. Run its repeatable search over `tests/` on main, add every match, and confirm or correct each seeded row as `file::test -> case ID -> becomes advisory | stays deny because <reason>`. Also map every deny-on-doubt branch in `secret_file_guard.py` to a case ID (add a row if none fits), and every silent drop. Known mechanisms:
  - (a) give-up beside a recursive search or glob is denied (review 614c P2, predates #676; dispatch docstring near line 1714);
  - (b) `_timed_out_finding` / `_too_slow_finding` (near lines 1735-1836) deny any Bash command past its deadline;
  - (c) the `UncertainReadRootError` branch (near lines 1778-1785);
  - (d) `UnscannedWordError`, `LinkUnresolvedError`, `ResolutionFailedError` and `SpanNestingTooDeepError` deny on Bash via `_unresolved_link_finding` / `_unresolved_finding` (near lines 1762-1800; `_UNRESOLVED_CAUSE` near line 248).

### Phase 2: Test first, then fix

- [ ] ⬜ **Task 2.1**: A failing handler-level test per case ID, named after the ID; RR-10a has one Bash and one `Grep` tool test.
- [ ] ⬜ **Task 2.2**: Turn mechanisms (a) to (d) into advisories on Bash and the `Grep` tool, naming what was not checked; keep RR-01 to RR-03 and literal-path findings as denies.
- [ ] ⬜ **Task 2.3**: For every "becomes advisory" entry in [DENY-ON-DOUBT-AUDIT.md](DENY-ON-DOUBT-AUDIT.md), convert the test to expect an allow with an advisory and name it after its case ID. Resolver-level `UncertainReadRootError` assertions in `tests/unit/utils/` stay: only the guard's response changes.

### Phase 3: Release note and review

- [ ] ⬜ **Task 3.1**: A user-facing release note in `CLAUDE/UPGRADES/UNRELEASED/release-notes/` reversing v3.80.0 note 012: reads the guard cannot place, and commands judged past the deadline, a cap or an internal error, are allowed again with a warning; a placed read reaching a protected file is still refused.
- [ ] ⬜ **Task 3.2**: An independent security review of the change against the case table.

## Success Criteria

- [ ] All 15 cases (RR-01 to RR-09, RR-10a to RR-10d, RR-11, RR-12) have a handler-level test carrying the case ID, each passing with the expected outcome in the table.
- [ ] Every entry in [DENY-ON-DOUBT-AUDIT.md](DENY-ON-DOUBT-AUDIT.md) is either converted (test named after its case ID) or carries a stays-deny reason, and a re-run of the audit search on the fixed branch finds no unlisted deny-on-doubt test.
- [ ] Plain everyday reads keep today's verdicts: RR-01, RR-02, RR-03 and RR-11 pass, as do the existing `test_reads_placed_with_certainty_stay_allowed`, `test_pwd_with_no_move_is_judged_at_the_hook_cwd` and `test_everyday_reads_placed_with_certainty_stay_allowed`.
- [ ] The whole unit suite passes.
- [ ] A release note reversing v3.80.0 note 012 is in the pending-release holding area `CLAUDE/UPGRADES/UNRELEASED/release-notes/`.

## Delivery & Milestones

- Phase one shipped in v3.80.0 (#676), as the deny version.
- Phase two is split across two releases, because downstream seats are being denied safe work now (#849) and the full phase is too large to wait for:
  - **Phase 2a, v3.80.6**: RR-10a, RR-10b and RR-10c become an advisory with their own text naming what was not checked, and the guard still runs the fast literal protected-name scan (no walks) on that path and denies a literal hit. Also #849: a ref-only git verb (`merge`, `pull` and the like) after a move is not a recursive read, and an add-and-commit chain is judged within its deadline (a timing test). RR-01, RR-02, RR-03, RR-11 and RR-12 get their tests here as the regression guard. An independent security review of the 2a diff comes before it merges.
  - **Phase 2b, v3.80.7**: RR-04 to RR-09, RR-10d, the full deny-on-doubt audit (Task 1.1) and the conversion of every listed test (Task 2.3).
