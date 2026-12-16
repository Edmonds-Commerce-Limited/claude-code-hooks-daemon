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

- [ ] ⬜ **Task 1.1**: Audit `secret_file_guard.py` on main for every deny-on-doubt and every silent drop. Known mechanisms: (a) the give-up-beside-a-recursive-search-or-glob rule (review 614c P2, predates #676; dispatch docstring near line 1714); (b) `_timed_out_finding` and `_too_slow_finding` (near lines 1735-1836), which deny any Bash command past its deadline; (c) the `UncertainReadRootError` branch (near lines 1778-1785), which routes an unplaceable root to `_unresolved_link_finding`. Map anything further to a case ID, adding a row if none fits.

### Phase 2: Test first, then fix

- [ ] ⬜ **Task 2.1**: A failing handler-level test per case ID, named after the ID; RR-10a has one Bash and one `Grep` tool test.
- [ ] ⬜ **Task 2.2**: Turn mechanisms (a), (b) and (c) into advisories naming what was not checked; keep RR-01 to RR-03 and literal-path findings as denies.
- [ ] ⬜ **Task 2.3**: Revise every existing test on main that expects a deny on doubt so it expects an allow with an advisory. Case ID in brackets. All under `tests/unit/handlers/pre_tool_use/` unless stated.
  - `test_secret_file_guard_uncertain_read_roots.py`: `test_a_shell_that_may_read_startup_files_has_its_reads_denied` [RR-08], `test_a_quoted_or_expanded_root_beside_a_glob_or_parent_is_denied` [RR-04], `test_an_extended_glob_root_is_denied` [RR-07], `test_a_root_hidden_by_a_group_dot_glob_or_moved_pwd_is_denied` [RR-05, RR-06, RR-07]. Stay denies (placed root reaching a protected file, RR-01): `test_a_shell_started_physical_places_its_body_where_it_really_is`, `test_pwd_with_no_move_reaching_the_entry_is_denied`.
  - `test_secret_file_guard_scan_timeout_denies.py` \[RR-10a\]: `test_a_mention_scan_timeout_denies`, `test_a_scan_deadline_already_passed_denies_a_plain_command`, `test_a_literal_recheck_that_times_out_denies`, `test_the_scan_deadline_stops_a_running_scan`, `test_a_recursive_read_search_that_finds_nothing_past_its_deadline_denies`; rename the file to match.
  - `test_secret_file_guard_certain_roots.py`: `test_a_read_root_only_the_shell_can_place_is_denied_with_a_rephrase_hint` [RR-04, RR-05, RR-07], `test_a_root_holding_a_nul_byte_is_denied_with_a_rephrase_hint` [RR-04], `test_a_read_inside_another_command_is_judged_and_denied` [RR-08, RR-09], `test_an_error_while_judging_what_a_read_reaches_is_denied` [RR-10c], `test_an_error_while_placing_a_read_is_denied` [RR-10c], `test_an_error_while_loading_the_index_for_a_read_is_denied` [RR-10d], `test_a_working_directory_or_tilde_that_cannot_be_placed_is_denied_with_a_hint` [RR-04, RR-06], `test_a_read_through_a_cdpath_move_glob_or_archiver_is_denied` [RR-06, RR-07].
  - `test_secret_file_guard_cwd_fail_closed.py`: `test_a_cap_hit_denies_a_search`, `test_a_cap_hit_denies_a_glob` [RR-10b]; `test_a_deadline_hit_denies_a_search_or_glob`, `test_a_deadline_hit_with_no_cwd_still_denies_a_search`, `test_a_deadline_hit_with_no_search_or_glob_denies`, `test_a_deadline_hit_denies_a_glob_character_in_a_program`, `test_a_deadline_hit_on_braces_alone_denies`, `test_a_deadline_hit_on_the_grep_tool_denies` [RR-10a]; `test_a_raise_judging_the_search_denies`, `test_an_internal_error_beside_a_search_denies` [RR-10c]; `test_an_unparseable_word_beside_a_search_denies` [RR-04]. Stay denies: `test_a_literal_protected_path_still_names_its_pattern`, `test_the_full_scan_judges_a_glob_spelled_in_code` (positive findings).
  - `test_secret_file_guard_evaluation_deadline.py` \[RR-10a\]: `test_a_reader_among_many_handed_words_is_denied_quickly`, `test_long_cdpath_chains_are_judged_quickly_and_denied`, `test_an_evaluation_that_runs_past_the_deadline_denies_wherever_the_time_went`, `test_passing_the_deadline_denies`, `test_passing_the_deadline_denies_a_plain_read_too`, `test_the_production_deadline_is_half_a_second_and_passing_it_denies`.
  - `test_secret_file_guard_evaluation_budget.py` \[RR-10a\]: helper `assert_denied_once_the_deadline_passes` and `test_an_oversized_command_is_denied_within_the_whole_budget`; the helper is also used by `test_secret_file_guard_scan_timeout_denies.py`.
  - `test_secret_file_guard_advisory.py`: `test_the_scan_deadline_denies` [RR-10a].
  - `test_secret_file_guard_link_resolution.py`: `test_many_absent_directories_past_the_deadline_are_denied` [RR-10a], `test_many_real_directories_fail_closed_on_a_link_word` [RR-10b].
  - Resolver level, `tests/unit/utils/test_recursive_search_uncertain_roots.py` and `tests/unit/utils/test_recursive_search_certain_roots.py`: the `UncertainReadRootError` assertions stay; the resolver keeps raising and only the guard's response changes.

### Phase 3: Release note and review

- [ ] ⬜ **Task 3.1**: A user-facing release note in `CLAUDE/UPGRADES/UNRELEASED/release-notes/` reversing v3.80.0 note 012: reads the guard cannot place, and commands judged past the deadline, a cap or an internal error, are allowed again with a warning; a placed read reaching a protected file is still refused.
- [ ] ⬜ **Task 3.2**: An independent security review of the change against the case table.

## Success Criteria

- [ ] All 15 cases (RR-01 to RR-09, RR-10a to RR-10d, RR-11, RR-12) have a handler-level test carrying the case ID, each passing with the expected outcome in the table.
- [ ] Every test named in Task 2.3 under RR-04 to RR-10d expects an allow with an advisory; every test named there as a stay-deny still expects a deny.
- [ ] Plain everyday reads keep today's verdicts: RR-01, RR-02, RR-03 and RR-11 pass, as do the existing `test_reads_placed_with_certainty_stay_allowed`, `test_pwd_with_no_move_is_judged_at_the_hook_cwd` and `test_everyday_reads_placed_with_certainty_stay_allowed`.
- [ ] The whole unit suite passes.
- [ ] A release note reversing v3.80.0 note 012 is in the pending-release holding area `CLAUDE/UPGRADES/UNRELEASED/release-notes/`.

## Delivery & Milestones

- Phase one shipped in v3.80.0 (#676), as the deny version.
- Phase two ships first in the next secret-guard hotfix.
