# Plan 00672 Task 1.1 r2: red tests revised per the Task 1.3 review

Branch `fix/3.80.17-gg1-red-b` (from `origin/fix/3.80.17-gg1-red-a`). Tests and plan notes only; no source change. Both files pass ruff, black and mypy. Run on current code: 96 tests, 56 RED, 40 PASS-now.

## Placement proof (first): it DENIES today, so no fail-open

`test_a_relative_read_after_a_cd_through_a_literal_is_denied`: `G=<plan dir> && cd $G && cat topic-opus-security-DETAIL.md` returns DENY (rule R-QUARANTINE-ARTEFACT-READ) on current code. PASS now, so there is no silent fail-open and no headline red. The deny reason names the matched glob, not the file, so the test asserts the rule id, not the basename.

## Per review item

1. Case 1 (quarantine file). Removed `test_the_warning_names_the_case` and `test_the_warning_shows_the_known_literal_substituted`. Added:
   - `test_a_known_literal_is_judged_not_warned_about` x4: neither the give-up text nor `_CD_CASE` in the context. PASS now.
   - the placement proof above. PASS now.
   - `test_a_cd_into_an_unknown_value_is_allowed_with_a_warning_naming_the_case` (`G=$(pwd) && cd $G/clone && grep x changed2.txt`): RED, allowed in silence, no warning names `_CD_CASE`.
   - PLAN.md note: the live deny's evidence is Task 3.1's corpus comparison plus a client re-run, not a unit red. Docstring updated to match.
2. Inverses assert the literal's own deny. New helper `_assert_the_literals_own_deny` (mention heading, `id_rsa` in the reason, "could NOT fully judge" and "runs text the guard did not see" absent). Applied to b, c, d (both orders), e (now also the literal-first order, `test_a_literal_protected_path_before_it_still_denies`). Results on current code:
   - c `test_a_literal_protected_path_beside_it_still_denies`: now RED (the deny is the give-up's: "No protected name matched", no `id_rsa`).
   - d `test_a_literal_protected_read_in_another_segment_still_denies` (error-first and literal-first): now RED, same reason.
   - b and e inverses stay PASS now (no injection, the literal is judged on its own).
   - The quarantine inverses also assert the rule id and that the give-up text is absent.
   - PLAN.md note: these force the fix to judge literal segments independently of a raising `_evaluate`, so a literal deny wins in either order.
3. Ordering inverses with real commands: `TestConditionGLiteralWinsBesideARealGiveUp.test_the_literal_denies_in_either_order` for `diff -r $UNSET_S/a $UNSET_S/b` and `cd $UNSET/x && cat y`, each in both orders with a literal protected read, asserting DENY plus the heading. All PASS now (both real commands already deny with a literal beside them and the right deny). They guard the fix against regressing the literal.
4. Real-command per site:
   - uncertain-root: the existing `diff -r $UNSET_S/a $UNSET_S/b` test (RED, wrong blame and a deny).
   - unscanned-word: new `test_an_unscanned_word_after_a_variable_cd_is_allowed_with_a_warning` (`cd $UNSET/x && cat y`): RED, a deny.
   - Injection-only: unresolved-link and resolution-failed (condition a sites and c/d). No command in a unit fixture reaches a raising `LinkUnresolvedError` or `ResolutionFailedError` without a link index or resolver state the fixtures cannot build. The injection tests for uncertain-root and unscanned-word stay as message plumbing.
5. h. Spy test kept (RED). Added:
   - `test_the_nested_deadline_is_bounded_by_a_named_constant`: reads `REDIRECTED_SCRIPT_DEADLINE_SECONDS` from the guard module (via `getattr`, so mypy stays clean), asserts it is below `SCAN_DEADLINE_SECONDS` and the nested ask is `<=` it. RED until the fix adds the constant (AttributeError): expected.
   - `test_an_expired_nested_deadline_warns_naming_the_script_and_never_denies`: the nested `deadline_within` answers an expired deadline. RED: today it is ALLOW with a generic "took too long to judge" warning that does not name `c/build.sh`. Never DENY already holds.
6. Wording: "runs text the guard did not see" and "a variable root whose value is unknown" kept as confirmed; `_CD_CASE` now only for an unknown value.

## Sibling test files

The existing `test_secret_file_guard*.py` and `test_quarantine_artefact_read_guard.py` run was cut off by my 550 s timeout at 65% with no failure before the cut. No source changed, only the two new test files. It was not re-run to completion.
