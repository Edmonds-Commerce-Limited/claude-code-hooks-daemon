# Plan 00664: Recursive-read guard warns on roots it cannot place

**Status**: Not Started (phase two; phase one shipped in v3.80.0)
**Created**: 2026-12-12 (phase two scoped 2026-12-16)
**Owner**: dev
**Priority**: High
**Recommended Executor**: Opus
**Execution Strategy**: Single-Threaded

## Overview

Phase one of this plan shipped in v3.80.0 as #676 (release note `CLAUDE/UPGRADES/v3/v3.79.0-to-v3.80.0/release-notes/012-recursive-reads-are-judged-with-certainty-or-refused.md`). It made the secret-file guard REFUSE a recursive read in Bash command text when it cannot place the read's roots with certainty, and refuse a command whose read search runs past its deadline. That is a fail-closed deny on doubt.

It contradicts the standing owner rule for this guard: deny only on a positive finding; anything the guard could not judge (an unresolved variable, a working directory it cannot place, a cap or deadline reached, an index not built yet) is allowed with a loud advisory saying what was not checked (owner ruling A1, Plan 00483; `CLAUDE/ARCHITECTURE.md`, "What this ruling does not change"; the `secret_file_guard.py` module docstring, "Deny only on a positive finding"). The commit gate still scans what reaches git.

Phase two turns those refusals back into warnings, and closes any branch the audit finds where a read is dropped with neither a deny nor an advisory:

- A recursive read whose root the guard places, and which holds or reaches a protected file according to the protected-file index, is denied.
- A recursive read whose root or working directory the guard cannot place, or whose judgement hits a cap or deadline, is allowed with an advisory. Never denied.

## Scope

- In scope: recursive reads in Bash command text (recursive grep or rg, find, a recursive listing and similar).
- Out of scope: `Write`/`Edit` content. That branch already only warns on words it cannot place.

## Goals

- Every doubt about a recursive read's root ends in an advisory, never a deny and never a silent skip.
- A placed root that reaches a protected file is still denied.
- Hot path: no new filesystem work for commands with no recursive read, and no tree walk during a call.

## Non-Goals

- No full shell interpreter. The guard models what it can model exactly and warns on the rest.
- No change to non-recursive reads.
- Programs written to disk and then run are not judged here. The guard judges command text only.

## Cases

Tests reference each case by its ID and use invented paths only. Cases are described by class; no exact command spelling is recorded here. On main (v3.80.0) RR-04 to RR-10 are denied.

| ID    | Class                                                                                 | Expected                                 |
| ----- | ------------------------------------------------------------------------------------- | ---------------------------------------- |
| RR-01 | Root is a literal path that reaches a protected file                                  | Deny                                     |
| RR-02 | Root is a quoted literal path that reaches a protected file                           | Deny                                     |
| RR-03 | Root is a plain variable the guard expands exactly, reaching a protected file         | Deny                                     |
| RR-04 | Root is given via a variable or expansion the guard cannot expand                     | Advisory, allowed                        |
| RR-05 | Root is produced by a command substitution or group                                   | Advisory, allowed                        |
| RR-06 | Root sits behind a working-directory change the guard cannot place                    | Advisory, allowed                        |
| RR-07 | Root uses a glob form the guard does not model (extended or dot glob beside a parent) | Advisory, allowed                        |
| RR-08 | Read runs in a shell that may read startup files, or a body the guard does not unwrap | Advisory, allowed                        |
| RR-09 | Read receives its roots on standard input or from a file list                         | Advisory, allowed                        |
| RR-10 | Judgement hits the deadline, a cap, an internal error, or an unbuilt index            | Advisory, allowed                        |
| RR-11 | Literal root that reaches no protected file                                           | Allowed, no advisory                     |
| RR-12 | Command with no recursive read                                                        | Allowed, no advisory, no filesystem work |

## Tasks

### Phase 1: Audit

- [ ] ⬜ **Task 1.1**: Audit the recursive-read resolver and the guard for every branch that denies on doubt, and every branch where a read is dropped with neither a deny nor an advisory. Map each to a case ID; add a row for any branch no ID covers.

### Phase 2: Test first, then fix

- [ ] ⬜ **Task 2.1**: A failing handler-level test per case ID, named after the ID.
- [ ] ⬜ **Task 2.2**: Turn each deny-on-doubt and each silent drop into an advisory naming what was not checked; keep RR-01 to RR-03 as denies.
- [ ] ⬜ **Task 2.3**: Revise every existing test that expects a deny for an unplaceable root or a passed deadline so it expects an allow with an advisory. On main these are:
  - `tests/unit/handlers/pre_tool_use/test_secret_file_guard_uncertain_read_roots.py`: `test_a_shell_that_may_read_startup_files_has_its_reads_denied`, `test_a_quoted_or_expanded_root_beside_a_glob_or_parent_is_denied`, `test_an_extended_glob_root_is_denied`, `test_a_root_hidden_by_a_group_dot_glob_or_moved_pwd_is_denied`. The placed-root denies (`test_a_shell_started_physical_places_its_body_where_it_really_is`, `test_pwd_with_no_move_reaching_the_entry_is_denied`) stay.
  - `tests/unit/handlers/pre_tool_use/test_secret_file_guard_scan_timeout_denies.py`: `test_a_mention_scan_timeout_denies`, `test_a_scan_deadline_already_passed_denies_a_plain_command`, `test_a_literal_recheck_that_times_out_denies`, `test_the_scan_deadline_stops_a_running_scan`, `test_a_recursive_read_search_that_finds_nothing_past_its_deadline_denies`; rename the file to match.
  - `tests/unit/handlers/pre_tool_use/test_secret_file_guard_certain_roots.py`: `test_a_read_root_only_the_shell_can_place_is_denied_with_a_rephrase_hint`, `test_a_root_holding_a_nul_byte_is_denied_with_a_rephrase_hint`, `test_an_error_while_judging_what_a_read_reaches_is_denied`, `test_an_error_while_placing_a_read_is_denied`, `test_an_error_while_loading_the_index_for_a_read_is_denied`, `test_a_working_directory_or_tilde_that_cannot_be_placed_is_denied_with_a_hint`, `test_a_read_through_a_cdpath_move_glob_or_archiver_is_denied`; Task 1.1 confirms which parametrised cases of `test_a_read_inside_another_command_is_judged_and_denied` are placed-root denies.
  - `tests/unit/handlers/pre_tool_use/test_secret_file_guard_evaluation_deadline.py`: `test_a_reader_among_many_handed_words_is_denied_quickly`, `test_long_cdpath_chains_are_judged_quickly_and_denied`, `test_an_evaluation_that_runs_past_the_deadline_denies_wherever_the_time_went`, `test_passing_the_deadline_denies`, `test_passing_the_deadline_denies_a_plain_read_too`, `test_the_production_deadline_is_half_a_second_and_passing_it_denies`.
  - Resolver level, `tests/unit/utils/test_recursive_search_uncertain_roots.py` and `tests/unit/utils/test_recursive_search_certain_roots.py`: the `UncertainReadRootError` assertions stay if the resolver keeps raising and only the guard's response changes; revise them only if the resolver's contract changes.

### Phase 3: Release note and review

- [ ] ⬜ **Task 3.1**: A user-facing release note in `CLAUDE/UPGRADES/UNRELEASED/release-notes/` reversing v3.80.0 note 012: recursive reads the guard cannot place, and reads judged past the deadline, are allowed again with a warning; a placed read reaching a protected file is still refused.
- [ ] ⬜ **Task 3.2**: An independent security review of the change against the case table.

## Success Criteria

- [ ] All 12 cases RR-01 to RR-12 have a handler-level test carrying the case ID, each passing with the expected outcome in the table.
- [ ] Every test named in Task 2.3 expects an allow with an advisory, or is confirmed by Task 1.1 as a placed-root deny; no test expects a deny for a root the guard cannot place or a passed deadline.
- [ ] Plain everyday reads keep today's verdicts: RR-01, RR-02, RR-03 and RR-11 pass, as do the existing `test_reads_placed_with_certainty_stay_allowed` and `test_pwd_with_no_move_is_judged_at_the_hook_cwd`.
- [ ] The whole unit suite passes.
- [ ] A release note reversing v3.80.0 note 012 is in the pending-release holding area `CLAUDE/UPGRADES/UNRELEASED/release-notes/`.

## Delivery & Milestones

- Phase one shipped in v3.80.0 (#676), as the deny version.
- Phase two targets the next minor release.
