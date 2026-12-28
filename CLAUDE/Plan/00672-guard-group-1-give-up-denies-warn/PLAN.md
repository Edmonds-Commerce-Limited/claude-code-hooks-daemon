# Plan 00672: guard group 1 give up denies warn

**Status**: In Progress
**Created**: 2026-12-23
**Owner**: dev
**Priority**: High
**Recommended Executor**: Opus
**Execution Strategy**: Sub-Agent Orchestration
**GitHub Issue**: #1073, #737, #1072, #1033, #1075

## Overview

The read guards (secret_file_guard, flaggable_content_channel_guard, quarantine_artefact_read_guard) still deny commands they could not judge. A path they could not place, a link index past its cap, a variable root, a `cd` into a directory the command itself names through a variable: each of these ends in a "give-up deny" that names no protected file. The owner's rule is that the secret guard warns and never fails closed. So a command the guard could not judge is allowed, with a not-judged warning that names the case that fired. A literal protected path anywhere in the command is still denied.

This plan is the first guard group of v3.80.17. It runs after #1091 and before #1077 and #1067. It gathers the field cases filed on #737, #1072, #1033 and #1075, plus three shapes found since. Each case gets a red test before any fix. Each deny that becomes a warning gets its own red test and its own commit.

## Goals

- Every give-up deny in the three read guards becomes an allow plus a not-judged warning that names the case that fired, with the known literal substituted where the command assigned one.
- A literal protected path anywhere in the command still denies (ordering: a literal deny wins).
- A deny or advisory where no protected name matched never carries the "mentions a protected path" heading.
- Every case below has a red test on v3.80.16 before its fix, and the 5 passing #1033 forms stay passing.

## Non-Goals

- New protected-path classes or reader verbs.
- The real-location resolver design note (quarantine findings and the #1033 read-guard half). It is a separate design note, reviewer first, in v3.80.17.
- The deny-names-the-searched-directory design note (after this group).

## Cases

01. **#1033 read guard: `cd` into a dir named by a known literal variable, then any read.** Today it is a give-up deny. Fix: allow plus a warning naming the case, with the known literal substituted. Red tests for the 3 failing forms; the 5 passing forms stay.

02. **#1033 script-argument advisory** does not substitute the known literal. Red test.

03. **#1075 binding conditions:**

    - every not-judged advisory and remaining deny names the case that fired;
    - the stdin-unreadable and unresolved-link denies become allow plus a warning, each with its own red test and commit;
    - the ResolutionFailedError branch in secret_file_guard becomes a warning;
    - nested-quote `bash -c "$(cat "$P")"`: locate the body from the parsed span, and warn rather than deny;
    - a smaller deadline for the redirected-script scan.

04. **#1075 comment cases:**

    - a for-loop over a literal dir list is misjudged;
    - `diff -r` with a variable root names the wrong cause;
    - `diff -r` with the root assigned in the same `&&` chain must be judged.

05. **#737:**

    - the script-author scanner and its ERE dot-star (comment 7975580497, plus a second data point: vault-password class entry 2 on a `.*--set-var` token in a new bash test suite);
    - the flaggable printf and the destructive_git gh title quoted-text cases.

06. **#1072: a `mv` inside a variable-rooted dir.** `S=<literal>; W=$S/x/y; mv $W/a $W/b` is denied with "root / ... protected file is behind a link below it" when no such file exists. Red test.

07. **#1073 worktree case.** A held worktree contains a directory named after the calling session. Red test on the `--worktree` route (see the #1073 second comment).

08. **printf -v building a `cd`/HOME command run by `script -qec`** (R-SECRET-SCRIPT-AUTHOR, "at a decoded form of a word"). Red tests in pytest, with the protected file created in `tmp_path`:

    - 8a. a fixture repo root WITH a vault-password-class file, SCRATCH from mktemp under it: allowed, at most with a not-judged warning naming the case;
    - 8b. the same WITHOUT that file. A deny only in 8a means a misplaced word; a deny in both means an invented match. The result sets the cause text, and the public issue is filed only once 8a or 8b is red;
    - 8c. a printf -v whose format builds a read of a real protected path, run by `script -qec` or `bash -c`, is still denied.

09. **quarantine_artefact_read_guard give-up deny.** A `bash -c` body that assigns literal paths, runs `git worktree add --detach $R <sha>`, `cd $R`, then reads, is denied "a path in this call could not be placed" with no artefact named. Red tests: the shape is allowed with the warning; the same shape with a literal artefact-glob path is still denied.

10. **Last item, its own branch: #335 with #1076 (error_hiding_blocker).** A Go discarded bool is not an error: `v, _ := answers(...)` returning `(string, bool)` is denied today (probe-confirmed on v3.80.16). The quiet-test idiom and an exact restore are not hidden errors (#1076). Red tests from the probe; reviewer-checked.

## Tasks

### Phase 1: Red tests

- [x] ✅ **Task 1.1**: Red tests for cases 1, 2 and 3, one test file per guard. Commit them alone.
  - Review notes (Task 1.3, round 1) binding the fix:
    - Case 1: G is a literal, so the guard substitutes it and judges the call; no not-judged text for it. The live #1033 deny needs the project's link-index state and is not a unit red: its evidence is Task 3.1's corpus comparison plus a client re-run. `_CD_CASE` is only for an unknown value (`G=$(pwd)`).
    - The "literal still denies" inverses assert the deny is the literal's own (mention heading, protected name, no "could NOT fully judge"). They force the fix to judge literal segments independently of a raising `_evaluate`: a literal deny wins in either order.
    - Task 2.4 adds `REDIRECTED_SCRIPT_DEADLINE_SECONDS` to the secret guard module; an expired nested deadline is ALLOW plus a warning naming the redirected script, never DENY.
- [x] ✅ **Task 1.2**: Red tests for cases 4 to 9. Commit them alone.
- [x] ✅ **Task 1.3**: Reviewer seat reviews the red tests before any fix.

### Phase 2: Fixes

- [x] ✅ **Task 2.1**: The shared not-judged warning: a case name, with the literal substituted.
- [x] ✅ **Task 2.2**: Each give-up deny becomes allow plus a warning, one commit per deny site.
- [x] ✅ **Task 2.3**: The case 4, 5, 6 and 8 misjudgments.
- [x] ✅ **Task 2.3a**: The case 7 fix (#1073) is not needed: Plan 00665 removed the `scratch retire` command (`1b7513da3`), so its red tests are removed too. `tests/unit/daemon/test_scratch_verbs_removed.py` pins the removal.
- [x] ✅ **Task 2.4**: The redirected-script scan deadline.

### Phase 3: Review and land

- [ ] ⬜ **Task 3.1**: DENY-to-ALLOW comparison against the line over the existing corpus: every flip is a give-up deny with no literal protected path.
- [ ] ⬜ **Task 3.2**: Independent adversarial review.
- [ ] ⬜ **Task 3.3**: `--no-ff` merge into `release/3.80.17`; comment each issue with what landed.

### Phase 4: Later units

- [x] ✅ **Task 4.1** (#1227): An edit that only moves lines a script already holds, or puts one of them into a block, is judged by what the script does afterwards. Three rows as tests first, each seen red, then the change; the strict rows of today stay.
- [x] ✅ **Task 4.2** (#1228): A star behind a folder held in a variable is judged in a written script as it is in a command. Rows as tests first, each seen red, then the change; the strict rows of today stay.
- [x] ✅ **Task 4.3** (#1229), after 4.1 and 4.2: A quoted text handed to a function of the same script is refused only when a protected file that it fits is there; otherwise the write goes through with a note. The design goes to the reviewer seat before any code. Limits: a text without slash, tilde or variable; a function defined once in that file; a script that changes its folder is judged as today. A test shows that the refusal comes back once such a file exists, and the release note names what stays unseen.
- [x] ✅ **Task 4.4** (#1240): A QA script that a test starts uses the environment that runs the tests, and no test makes one in the checkout. Seven test files hand it over: the dependency, format, lint, security and shell checks were found by reading, the semgrep check (10 failed) and the tests of the mapper on a moved main (23 failed) by a run of all of `tests/unit/qa` in a checkout without an environment: 37 failed, 2424 passed, 4 skipped. The other four are Task 4.6 and N1002. The same run afterwards: 2 failed, 2460 passed, 4 skipped. Of the 84 files of the folder, 22 start a process and name a script that looks for the environment, 19 start one and name none, 28 name one and start nothing, 15 do neither. Limits: a start hidden in an imported helper of another folder is seen only by the long run, and the check for a new environment sees `untracked/venv-*` only.
- [ ] ⬜ **Task 4.5**: The lint, format and type checks ask first whether the environment has the versions of the lock file, and stop with the names of those that differ. The question itself exists (`assert_venv_matches_lock` in `scripts/venv-include.bash`), but only the dependency check asks it, so a check run alone in an older environment answers for an older tool: that is how a lint finding reached the CI of v3.88.10.
- [x] ✅ **Task 4.6** (N971): The coverage measurements of the QA stage import this checkout's own package, whichever interpreter runs them.
- [x] ✅ **Task 4.7**: A start-up budget check that fails prints below its verdict where the start-up time went, and the verdict stays as it was. The rows for a ValueError and a TypeError are pins of the list of caught types, not proofs. A row for a loaded host was dropped, because the check ends before that place. Limit: four types of error become exit code 2 in the check itself, and all four are in the diagnosis's own list; a type outside every list ends Python with code 1 and a traceback in place of the verdict.
- [x] ✅ **Task 4.8**: The daemon runs no garbage collection while it builds its handlers. Cause: the start-up job 161700598860 judged v3.88.11 at 1.29 s against 1.21 s for v3.88.10, and its diagnosis showed one full collection of 0.081 s in the controller phase, in all three starts of the new head and in none of v3.88.10 (collections of generations 0/1/2: 121/11/1 against 121/11/0); the other phases were level. On the build machine v3.88.10 itself ran that full collection (121/11/1), so both versions stood at the limit and the machine decided: the red came with a change that costs nothing itself. The test counts the full collections of a build in a process of its own, from a state it makes itself in which the unrepaired code collects for certain. Its red is the build seat's own run, not a forge red: 190/95/1 collections, one of them full. Green on the forge: start-up job 161729624584, the new test in job 161729912212. The pause moves a collection out of the start and does not remove it. Known limit of the budget check: it calls the builder and not the daemon's start, so its reading ends after the collector is on again. The middle generation stands at 10 before the controller phase, and a full collection comes above 10, so one more middle collection in the imports or the configuration could bring the 0.08 s back into the reading, though not into the building.
- [x] ✅ **Task 4.9**: The serving daemon does not set the objects of its start aside (`gc.freeze()`): measured, and not built. In a fresh clone of v3.88.11, three starts each way in turn with 400 real calls each: with the pause alone the full collection falls into the deferred steps after the start (138, 114 and 128 ms of CPU) and never into a hook call; with the freeze none ran at all. The first 50 calls cost 645, 459 and 445 ms with the pause alone and 476, 441 and 447 ms with the freeze; the 645 is the first start of all in a new clone. The start-up check of the release passed without the freeze (CI job 161729624584). So 81 objects of garbage for good would buy nothing a call feels. The limit: a call that arrives while the deferred steps run is not measured.
- [ ] ⬜ **Task 4.10** (#1229): Four gaps are open since v3.88.11 let a quoted text go to a function of the script when no protected file fits it. (1) A protected file that is made after the script was written is not seen when the script runs: read in the code only. (2) A new protected file in another folder than the root, the current one and the script's own is not seen until the guard has renewed its list: read in the code only; `test_the_same_text_is_refused_once_a_file_fits` renews the list itself before it asks. (3) What a function reads after it has changed the text is not seen: read in the code only. (4) What a function reads outside the project, or on another machine, is not seen: shown as it is by the eight rows of `test_a_text_that_names_none_may_go_to_the_same_function`; a text that is a protected name by itself stays refused there, which is `test_a_text_that_names_a_protected_file_by_itself_is_refused`.
- [ ] 🔄 **Task 4.11** (#1248): The secret file guard judges a file pattern in a constant of a Python program like the same pattern in the call that uses it. Tests first, seen red without the change (e870d2019): 62 rows of the guard's file fail that have to, and the module's own file cannot be collected. The time of long programs on the code of today, in CPU seconds with long limits: as a here-document 100 constants with 100 globs 0.47, 250 with one 0.81, 500 with one 2.59, 1,000 with one 8.79, 1,000 with 1,000 19.78; so it grows nearly with the square. With the limits as they are the last two go through at the guard's own limit with a note, and that is no judged answer: a time row stands at a size that is judged in full (500 with one, 100 with 100) and checks that no such note came. Behind `-c` 1,000 with one take 1.10. Not measured: which step costs the here-document that. The two time rows ask a weaker question than 1,000 with 1,000 would, because the code of today ends at the guard's limit there. They pass without the change as well, and they pass when the new reading is made slow on purpose (each assignment counts the whole program once more, three lines), so for the guard's file the time of the new reading is proof by reading only. The module's own row with 4,000 constants, each in a glob, fails with that slow reading; the two other shapes of that row pass, and the row of an edit had not ended within 600 s with it. The 22 rows that came after the repair (21 harmless edits and one strict twin) were pinned from the code: proof by reading only. Limits, all as before: an edit that completes a use is looked at in `.sh` and `.bash` files only; Python programs only, so a constant in a program of another language is not followed (#1253); and what Tasks 4.15 to 4.17 name. On 82c1d19b5, in a fresh clone with the lock file's tools: steps 1 to 4 green, step 5 (the slow reading) incomplete: format, lint, types and the audit; 199 rows of the two new files; 15,759 rows of the guard's older files and the accessor's, none failed, 23 skipped by their own conditions. The same long programs on the new code, in the order above: 0.32, 0.82, 2.62, 9.41 and 3.39 instead of 19.78; the last one is now judged in full with the limits as they are (3.59). It is faster because a pattern that is known to be expanded is answered before the masked views of the whole command are built (read in the code). Behind `-c` the new code costs more, medians of five runs, old and new: 100 with 100 0.30 and 0.42, 250 with one 0.25 and 0.27, 500 with one 0.53 and 0.57, 1,000 with one 1.18 and 1.26, 1,000 with 1,000 3.94 and 4.62. Which run counts: a first one on 517512caf does not (its runner ended the older files at its own limit of 1,200 s, and its format tool changed two files); of the one on 82c1d19b5 the first four steps ran to their end, and the fifth, the slow reading, reached its limit of 600 s before the guard's file, so its two rows ran once more by themselves. Left: the forge's run with the next release.
- [ ] ⬜ **Task 4.12**: A glob of a Python program is judged below the folder it names. Today `D = "src"` with `print(*Path(D).glob("a*"))` is judged by its pattern alone, so it is refused when the project's root holds a protected file that begins with an a, though `src` holds none (seen in the red run of Task 4.11; with the folder written in the call it is read in the code only). The same holds for a folder of two parts, for one that is resolved first, for one given as the root of the glob, and for one kept as a path in a name, in an attribute or given as an argument, all refused before Task 4.17 as well. A unit of its own with a red test, among the false matches.
- [ ] ⬜ **Task 4.13** (#1251): A long Python program in a here-document is judged in full. Today the time grows nearly with the square of its length (numbers in Task 4.11), and one of 1,000 constants goes through at the guard's limit with a note. The test asks that program with the limits as they are, and the answer has to be a judged one, without the note. Apart from Task 4.11. A lead from its numbers: with every constant used by a glob the time falls to a sixth, and one unused constant brings it back, so the cost lies in the masked views of the whole command that the guard builds for a pattern it does not know to be expanded. Read in the code, not measured by step.
- [ ] ⬜ **Task 4.14**: A Python program behind `-c` with 100 constants of the form `src/<number>*.py`, each used by a glob of its own, is refused, though none reaches a protected file. The same program as a here-document is allowed, and so is one behind `-c` with 250 constants of which one is used. A harmless program behind `-c` with 95 blocks one inside the other is refused as well, and allowed as a here-document. The guard names the class of a vault password file, at a decoded form of a word, and shows an empty word; the project of the measurement holds no such file. So it is a false match; which step makes that word is not known yet. A unit of its own with a red test.
- [ ] ⬜ **Task 4.15** (#1248): A name in a Python program is read in the scope of its call, and it counts if that scope gives it one text. Then it is judged as if the text stood in the call. The name stands for what its function sets, else the enclosing ones, else the module; the same text may be assigned more than once. A name that is given more than one value is not decided here: it is judged as before. That holds for a value of any kind beside the text: a parameter, a loop, an import, `:=`, `del`, or a function that sets the name for another scope (`global`, `nonlocal`). Why: what a name may hold is wider than what it does hold, so each reading that tried to tell them apart refused harmless programs. Three attempts: f7544630c (each text counts), 6c3d55b81 (by the place of the assignments), 9d836455e (by the ways through the program). More limits, each with a row: a name that a class body and a scope around it both set is judged as before, and so is a name used as a pattern in a folder the program does not show; a name handed to another program is not followed into it. Whether a call is run at all is not looked at: v3.88.11 judges a pattern written in the call the same way, and the name is judged like its text. Tests first; the module of the third attempt leaves with the code.
- [ ] ⬜ **Task 4.16** (#1248): An answer that was cut short by the depth limit is not kept. Today a long chain of names that is read first makes a name in its middle unknown for a direct use behind it as well. Read in the code only; tests first, and the time of a long chain has to stay linear.
- [ ] ⬜ **Task 4.17** (#1248): The direct forms are judged like the ones with a constant: a pattern or folder given by keyword, one given to a shell text as its argument, and a shell text behind an option with a value or behind one of the programs listed in `utils/program_constants.py` (`_START_ANOTHER`); a program that is not listed is not followed. The arguments of a shell text are written in up to 256 combinations; past that the text is judged without them. Tests first, among them harmless texts for `bash -c` that stand in the call itself and are allowed today: a quoted name for `find`, a quoted expression for `grep`, escaped stars. The tests of Tasks 4.15 to 4.17 are cbec05544, and they were run there without the change. The guard's file: 20 of 185 rows fail, 11 for a pattern beside the first place, 2 for an edit that brings a keyword, 7 for a name in the scope of its call, `behind-a-long-chain` (Task 4.16) among them. The module's file: 5 of 64 fail, a call and a shell text without a constant, a keyword, a default value, and a name set more than once. Every one is a failed assertion. The new rows that pass there (patterns that reach no protected file, harmless texts for a shell, names that are not followed) are pinned, not proof of the change. So are the new time rows: they measure processor time and pass without the change, so for the time of the new reading they are proof by reading only. The first form of the code (f7544630c) was not taken: it refused a harmless program that sets a name anew. The rows for its repair are b9612c282 and 2e3c742a1, run on 9e3253564 with the code of f7544630c. The guard's file: 21 of 224 rows fail, 6 harmless programs, 8 strict rows, 3 edits that change only the folder, and 4 named limits; the module's file: 21 of 85. Every one is a failed assertion. The 4 limits (a function, a lambda and a generator that read a name set again behind them, and more than 64 assignments) hold the answer of the release before; they are limits, not proof of the repair. The run began before the reader had read the commit and was kept on its word afterwards.
- [ ] ⬜ **Task 4.18**: Harmless texts for a shell in the call of a Python program are refused when the project's root holds a protected file that fits the pattern. Measured on v3.88.11 and on 517512caf, in a here-document and in a script, with the same answers and reasons on both. With `bash -c` and with `getoutput`: a change into a folder without such a file and then a list by pattern there; a pattern in a comment; `ls *`; each in the call and as a whole text in a constant. With `bash -c` in the call only: a branch of a `case` and a comparison in `[[ ]]`. Read in the code, not measured: when the text is put together from parts, the change of folder and the comment are newly refused by 517512caf, with the answer the call has. `ls *` stays as it is. The other four are false matches: a unit of its own with a red test, for the call and the constant at once, and a read by pattern behind a change into a folder that does hold such a file stays refused. Also refused though harmless, and part of this unit: a text that a Python program gives to a shell together with another folder to start in, and a shell text that is only printed before its name is set anew.
- [ ] ⬜ **Task 4.19**: A row at the guard's level holds today's answer for a loop over the names of a listed folder as a known limit. It changes no behaviour; whether that answer stays is not decided here. In the round of false matches and limits, behind Task 4.17.
- [ ] ⬜ **Task 4.20**: A recursive read of a folder that a program starts from its own text gets a judged answer: refused where it reaches a protected file. A strict row comes first, with and without a nested shell. In the same round, as a unit of its own.
- [ ] ⬜ **Task 4.21**: How a name with several values can be judged without refusing harmless work. A gap, without a date. Only with a new method, and with the programs of the three attempts named in Task 4.15 as its rows.
- [ ] ⬜ **Task 4.22**: A Python program in which a star stands directly in front of an opening bracket, as in `print(*(glob.glob(W) for at in [1]))`, is refused, also when no text in it reaches a protected file. Measured on v3.88.11 and on 7c923c2da, with the same answers; which step of the guard refuses it is not known yet. Rows to be allowed, each red first: a name with two values, a name with one text that reaches nothing, and a name that is only printed that way. The strict twin: a glob that is used that way with one text that reaches a protected file stays refused. Today's answer for one harmless program and for the strict twin is held by `test_a_star_directly_before_a_bracket_is_refused`. The row `set-anew-before-a-generator` of Task 4.15 had this form: in the red run on 453da90fd it was red by its harmless half, for this reason and not for its own, so that run proves nothing for it. In the round of false matches, beside Task 4.18.

## Success Criteria

- [ ] Every case above has a red test that failed on v3.80.16 and passes on the branch.
- [ ] No literal protected path is allowed: the DENY-to-ALLOW comparison shows only give-up denies flipping.
- [ ] Every not-judged warning names its case.
- [ ] The reviewer seat approves the red tests and the fix.
- [ ] A release note is written to the pending-release holding area (`CLAUDE/UPGRADES/UNRELEASED/release-notes/`).

## Delivery & Milestones

- Branch `fix/3.80.17-guard-group-1`, cut from `release/3.80.17` at e2808b4f7.
