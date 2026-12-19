# Plan 00664: Deny-on-doubt test audit

**State: SEEDED, audit to complete in Task 1.1. Not final.** Entries below are what reviews found before the audit ran. Task 1.1 runs the search, adds what it finds, and confirms or corrects every row.

## Method (repeatable)

1. List every test file under `tests/` on the audited ref that exercises the secret-file guard: `git grep -lE 'SecretFileGuardHandler|secret_file_guard' <ref> -- tests/ ':!tests/fixtures/cyber-flag'` (the exclusion keeps the search clear of the flaggable fixture tree, which the content-channel guard refuses).
2. In those files, list every test that asserts a deny: `Decision.DENY` (`==` or `is`); a comparison against the string `"deny"`, directly or through a constant such as a module-level `_DENY = "deny"`; a negated allow (`!= ALLOW`, `is not ALLOW`, `!= Decision.ALLOW`, `is not Decision.ALLOW`); or a helper that asserts one (for example `assert_denied_once_the_deadline_passes`). A parametrised test counts once, and every helper's callers count.
3. Classify each by its trigger:
   - **Doubt** (becomes advisory): a deadline passed or a clock skewed; a cap or bound reached or lowered; an injected raise; an index cold, unbuilt, overflowed or not loadable; a link, a moved-to directory or a word that cannot be placed; an unplaceable read root.
   - **Positive finding** (stays deny): a literal protected path or name in the input, or a placed path, glob or recursive read that reaches a protected file in the fixture.
4. Record each as `file::test -> case ID -> becomes advisory | stays deny because <reason>`.

On the fixed branch, a re-run of steps 1-3 must find no doubt-triggered deny that is not listed here.

## Mechanisms (`secret_file_guard.py` on main)

- (a) Give-up beside a recursive search or glob is denied (review 614c P2; dispatch docstring near line 1714).
- (b) `_timed_out_finding` / `_too_slow_finding` deny any Bash command past its deadline (near lines 1735-1836).
- (c) `UncertainReadRootError` routes to `_unresolved_link_finding` (near lines 1778-1785).
- (d) `UnscannedWordError`, `LinkUnresolvedError`, `ResolutionFailedError` and `SpanNestingTooDeepError` deny on Bash via `_unresolved_link_finding` / `_unresolved_finding` (near lines 1762-1800; `_UNRESOLVED_CAUSE` near line 248: "denied rather than allowed").

## Entries

Paths are under `tests/unit/handlers/pre_tool_use/`, file prefix `test_secret_file_guard_` omitted.

### Becomes advisory

| File::test                                                                                                  | Case                                                                        |
| ----------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| uncertain_read_roots::test_a_shell_that_may_read_startup_files_has_its_reads_denied                         | RR-08                                                                       |
| uncertain_read_roots::test_a_quoted_or_expanded_root_beside_a_glob_or_parent_is_denied                      | RR-04                                                                       |
| uncertain_read_roots::test_an_extended_glob_root_is_denied                                                  | RR-07                                                                       |
| uncertain_read_roots::test_a_root_hidden_by_a_group_dot_glob_or_moved_pwd_is_denied                         | RR-05, RR-06, RR-07                                                         |
| scan_timeout_denies::test_a_mention_scan_timeout_denies                                                     | RR-10a                                                                      |
| scan_timeout_denies::test_a_scan_deadline_already_passed_denies_a_plain_command                             | RR-10a                                                                      |
| scan_timeout_denies::test_a_literal_recheck_that_times_out_denies                                           | RR-10a                                                                      |
| scan_timeout_denies::test_the_scan_deadline_stops_a_running_scan                                            | RR-10a                                                                      |
| scan_timeout_denies::test_a_recursive_read_search_that_finds_nothing_past_its_deadline_denies               | RR-10a                                                                      |
| certain_roots::test_a_read_root_only_the_shell_can_place_is_denied_with_a_rephrase_hint                     | RR-04, RR-05, RR-07                                                         |
| certain_roots::test_a_root_holding_a_nul_byte_is_denied_with_a_rephrase_hint                                | RR-04                                                                       |
| certain_roots::test_a_read_inside_another_command_is_judged_and_denied                                      | RR-08, RR-09                                                                |
| certain_roots::test_an_error_while_judging_what_a_read_reaches_is_denied                                    | RR-10c                                                                      |
| certain_roots::test_an_error_while_placing_a_read_is_denied                                                 | RR-10c                                                                      |
| certain_roots::test_an_error_while_loading_the_index_for_a_read_is_denied                                   | RR-10d                                                                      |
| certain_roots::test_a_working_directory_or_tilde_that_cannot_be_placed_is_denied_with_a_hint                | RR-04, RR-06                                                                |
| certain_roots::test_a_read_through_a_cdpath_move_glob_or_archiver_is_denied                                 | RR-06, RR-07                                                                |
| cwd_fail_closed::test_a_raise_in_the_directory_walk_denies                                                  | RR-10c                                                                      |
| cwd_fail_closed::test_a_raise_in_link_resolution_denies                                                     | RR-10c                                                                      |
| cwd_fail_closed::test_a_raise_in_glob_resolution_denies                                                     | RR-10c                                                                      |
| cwd_fail_closed::test_a_raise_in_the_search_cwd_tracker_denies                                              | RR-10c                                                                      |
| cwd_fail_closed::test_a_wide_cd_past_the_scan_cap_denied                                                    | RR-10b                                                                      |
| cwd_fail_closed::test_a_move_to_the_top_level_past_the_scan_cap_denies                                      | RR-10b                                                                      |
| cwd_fail_closed::test_a_cap_hit_denies_a_search                                                             | RR-10b                                                                      |
| cwd_fail_closed::test_a_cap_hit_denies_a_glob                                                               | RR-10b                                                                      |
| cwd_fail_closed::test_a_deadline_hit_denies_a_search_or_glob                                                | RR-10a                                                                      |
| cwd_fail_closed::test_a_deadline_hit_with_no_cwd_still_denies_a_search                                      | RR-10a                                                                      |
| cwd_fail_closed::test_a_raise_judging_the_search_denies                                                     | RR-10c                                                                      |
| cwd_fail_closed::test_a_deadline_hit_with_no_search_or_glob_denies                                          | RR-10a                                                                      |
| cwd_fail_closed::test_a_deadline_hit_denies_a_glob_character_in_a_program                                   | RR-10a                                                                      |
| cwd_fail_closed::test_a_deadline_hit_on_braces_alone_denies                                                 | RR-10a                                                                      |
| cwd_fail_closed::test_an_unparseable_word_beside_a_search_denies                                            | RR-04                                                                       |
| cwd_fail_closed::test_an_internal_error_beside_a_search_denies                                              | RR-10c                                                                      |
| cwd_fail_closed::test_a_deadline_hit_on_the_grep_tool_denies                                                | RR-10a                                                                      |
| cwd_fail_closed::test_the_search_is_judged_quickly_and_denied                                               | RR-10b                                                                      |
| cwd_fail_closed::test_denied_under_the_cap                                                                  | RR-10b                                                                      |
| evaluation_deadline::test_a_reader_among_many_handed_words_is_denied_quickly                                | RR-10a                                                                      |
| evaluation_deadline::test_long_cdpath_chains_are_judged_quickly_and_denied                                  | RR-10a                                                                      |
| evaluation_deadline::test_an_evaluation_that_runs_past_the_deadline_denies_wherever_the_time_went           | RR-10a                                                                      |
| evaluation_deadline::test_passing_the_deadline_denies                                                       | RR-10a                                                                      |
| evaluation_deadline::test_passing_the_deadline_denies_a_plain_read_too                                      | RR-10a                                                                      |
| evaluation_deadline::test_the_production_deadline_is_half_a_second_and_passing_it_denies                    | RR-10a                                                                      |
| evaluation_budget::assert_denied_once_the_deadline_passes (helper; callers here and in scan_timeout_denies) | RR-10a                                                                      |
| evaluation_budget::test_an_oversized_command_is_denied_within_the_whole_budget                              | RR-10a                                                                      |
| advisory::test_the_scan_deadline_denies                                                                     | RR-10a                                                                      |
| link_resolution::test_many_absent_directories_past_the_deadline_are_denied                                  | RR-10a                                                                      |
| link_resolution::test_many_real_directories_fail_closed_on_a_link_word                                      | RR-10b                                                                      |
| glob_later_parts::test_more_linked_matches_than_the_cap_is_denied_on_bash_and_warns_on_write                | RR-10b                                                                      |
| glob_later_parts::test_more_listings_than_the_cap_is_denied_on_bash_and_warns_on_write                      | RR-10b                                                                      |
| glob_later_parts::test_more_paths_in_one_step_than_the_frontier_cap_warns_on_write_and_denies_bash          | RR-10b                                                                      |
| glob_later_parts::test_a_directory_that_cannot_be_listed_is_denied                                          | RR-10c                                                                      |
| link_folder_count::test_a_link_loop_past_the_cap_is_denied_on_bash_and_warns_on_write                       | RR-10b                                                                      |
| link_folder_count::test_a_globstar_past_the_cap_is_denied_on_bash_and_warns_on_write                        | RR-10b                                                                      |
| link_folder_count::test_a_glob_past_the_match_limit_is_denied_on_bash_and_warns_on_write                    | RR-10b                                                                      |
| link_folder_count::test_a_glob_past_the_cap_is_denied_on_bash_and_warns_on_write                            | RR-10b                                                                      |
| link_folder_count::test_a_glob_past_the_cap_in_an_unlistable_directory_denies                               | RR-10b                                                                      |
| cd_placement::test_a_relative_word_read_after_an_unplaced_cd_is_denied                                      | RR-06                                                                       |
| cd_placement::test_an_unplaced_word_is_named_in_the_denial                                                  | RR-06                                                                       |
| glob_bash_options::test_a_hostile_nesting_is_scanned_quickly_or_refused                                     | RR-10b                                                                      |
| glob_bash_options::test_nesting_past_the_scan_budget_is_refused                                             | RR-10b                                                                      |
| seeded_link_bypasses::test_too_many_spellings_is_denied                                                     | RR-10b                                                                      |
| issue_484::test_the_split_name_is_denied_past_the_word_cap                                                  | RR-10b                                                                      |
| ssh_remote_and_stdin::test_a_file_over_the_size_cap_is_denied                                               | RR-10b                                                                      |
| ssh_remote_and_stdin::test_the_deny_says_why_when_the_file_cannot_be_judged                                 | RR-10b                                                                      |
| link_index::test_before_the_index_is_built_the_bounded_scan_still_denies                                    | RR-10d (the read word is not protected; the deny comes from the cold index) |
| link_index::test_an_overflowed_index_denies (module level)                                                  | RR-10d (same)                                                               |
| many_link_directories::test_a_cold_index_still_denies                                                       | RR-10d (same)                                                               |
| many_link_directories::test_an_overflowed_index_still_denies                                                | RR-10d (same)                                                               |

Outside `pre_tool_use/`: the seeding listed only that directory, and PR #681's CI found these after a merge of main. The search in step 1 matches them; read its output across the whole of `tests/`.

| File::test (under `tests/unit/handlers/test_safety_handlers_hostile_input_performance.py`)           | Case   |
| ---------------------------------------------------------------------------------------------------- | ------ |
| TestSweepVerdictIsHostIndependent::test_an_expired_scan_deadline_denies_a_wildcard_command (2 sizes) | RR-10a |
| TestSweepVerdictIsHostIndependent::test_the_deny_names_the_deadline                                  | RR-10a |
| TestSweepVerdictIsHostIndependent::test_an_expired_deadline_without_a_glob_denies                    | RR-10a |

### Stays deny

| File::test                                                                             | Reason                                       |
| -------------------------------------------------------------------------------------- | -------------------------------------------- |
| uncertain_read_roots::test_a_shell_started_physical_places_its_body_where_it_really_is | Placed root reaches a protected file (RR-01) |
| uncertain_read_roots::test_pwd_with_no_move_reaching_the_entry_is_denied               | Placed root reaches a protected file (RR-01) |
| cwd_fail_closed::test_a_literal_protected_path_still_names_its_pattern                 | Literal protected path                       |
| cwd_fail_closed::test_the_full_scan_judges_a_glob_spelled_in_code                      | Placed glob reaches a protected file         |

### Candidates found while seeding (classification provisional)

- many_link_directories::test_more_directory_links_than_their_bound_deny: likely RR-10b.
- link_index::TestAStoppedScanIsNotOverriddenByPlacement::test_a_cold_index_denies and ::test_an_overflowed_index_denies: likely RR-10d. The fixture's commands reach the protected dummy in real bash, but the deny comes from a stopped scan (cold or overflowed index), not from a reach the index proves. Under owner ruling A1 that is doubt. Task 1.1 confirms, and the security review (Task 3.2) checks this pair specifically.
