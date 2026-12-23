# Plan 00672 Task 1.2: red tests for cases 4 to 9

Branch `fix/3.80.18-gg1-red-c`, from `origin/fix/3.80.17-gg1-red-b`, with `origin/main` (v3.80.17) merged in clean (no conflict). Tests only; no source change. All seven files pass ruff, black and mypy. Run on current code: 115 tests, 50 RED, 65 PASS-now (every inverse passes unless listed under "Findings").

## Per case

| Case                   | File                                                                     | Red                             | Pass now |
| ---------------------- | ------------------------------------------------------------------------ | ------------------------------- | -------- |
| 4 (#1075 comments)     | `test_secret_file_guard_not_judged_1075_comments.py`                     | 10 (5 tests x 2 fixture shapes) | 6        |
| 5 (#737 script author) | `test_secret_file_guard_pattern_operands_737.py`                         | 16                              | 17       |
| 5 (#737 gh title)      | `test_destructive_git_gh_title_data_737.py`                              | 3                               | 16       |
| 6 (#1072)              | `test_secret_file_guard_variable_root_mv_1072.py`                        | 5                               | 4        |
| 7 (#1073)              | `tests/unit/daemon/test_cli_scratch_retire_worktree_session_dir_1073.py` | 3                               | 1        |
| 8 (printf -v)          | `test_secret_file_guard_printf_v_script_8.py`                            | 5                               | 15       |
| 9 (quarantine)         | `test_quarantine_artefact_read_guard_give_up_9.py`                       | 8                               | 6        |

### Case 4

- RED: `for d in c x/y; do grep -r foo $d; done` is denied (unplaced `$d`, "No protected name matched"); the listed-protected-directory deny does not name the match; `D=$(pwd); diff -r $D/a $D/b` does not name "a variable root whose value is unknown"; `R=x && diff -r $R/sub $R/y` denies with "No protected name matched" instead of judging the literal (`x/sub` match); `R=x/y && diff -r $R c` is denied.
- PASS now (inverses): the loop over a protected directory is denied; a literal protected read beside a clean loop is the literal's own deny; `diff -r x/sub x/y` spelled out is denied with the match.

### Case 5

- Write/Edit of a `.bash` file, 9 pattern-operand lines, each as Write and as Edit. RED: `err.*<vault word>` grep regex, `[(].*<vault word> 1[)] failed$`, `.*--set-var-<vault word>`, `in_file ... -e "example_units: .*if ..."` (token `.*if`), `NOT_MOUNTED='|mountpoint: .*: No such...'` (token `.*:`), `[[ $output == *"<vault word>"* ]]`, `[[ "$a" != *"$b"* ]]`, and the `$(< "$log")` lhs form. These match the issue's tokens.
- PASS now: the two plain field shapes `grep -E '[(].*word 1[)] failed$'` and `grep -q '.*--set-var'`: their word does not overlap a default protected pattern in this fixture, so they are kept as green controls and each has a `-vault` twin that is RED. The client's config evidently differs.
- Inverses (all PASS now): a literal protected read alone, beside each operand, an unknown command given the literal, and an unquoted glob reaching a protected file are denied.
- gh title: RED are `timeout 30 gh issue create --title "...git commit --amend..."`, `env X= gh ...`, and the title held in a variable (`T="..."; gh ... --title "$T"`). The plain `gh issue create/edit`, `gh pr create` forms from the issue are ALREADY allowed on v3.80.17, so they are green regressions. A real amend beside any of them is denied (PASS).
- SKIPPED: the flaggable printf (`printf '%s\n' '...grep $G/f and cd $G/d...' > file && send`). Eleven variants (single/double quoted, with `G=` assigned, `cd`, a pipe to a messenger, `&&` and `;` inside the prose) all returned ALLOW in a unit fixture of the guard; the live deny needs state I could not rebuild from the issue. No test file kept.

### Case 6

- RED: `S=<root>/w; W=$S/x/y; mv $W/a $W/b && cat $W/b/log.txt`, the issue's relative form `mv scratch/fx/runs scratch/moved && cat scratch/moved/log.txt`, and `... && grep -r x scratch/moved` in a project with no protected file and no link, each denied with "Matched protected-path class" and "Root that reached it: `/` (the protected file is behind a link below it)". Two further RED tests assert that message is absent.
- PASS now: the lone `mv` is allowed (as the issue says); with a real protected entry present, a literal read, a literal read beside the mv and `grep -r` of its directory are denied.

### Case 7

- The `--worktree` route is buildable with `cmd_scratch_retire` and the existing GitProject fixture. A worktree whose scratch holds `s-20261201T000000Z-aaaaaaaa` with two old plain files, caller id `aaaaaaaa11112222`: RED, refused "is the calling session's own" (3 tests: not refused as own; judged by contents; a named entry inside it retires).
- The issue's main-checkout inverse has no unit form: the non-`--worktree` route retires entries of the caller's own session directory and never uses that refusal. Not written. Kept the unreadable-process-table refusal as the one inverse (PASS).
- Conflict to note for the fix: `tests/unit/daemon/test_cli_scratch_retire_worktree.py::test_the_callers_own_session_directory_in_the_worktree_is_kept` pins the OPPOSITE (own name in a worktree path kept). It must be revised by the fix, to the caller's own checkout.

### Case 8

- Bash route, `SCRATCH=$(mktemp -d <root>/untracked/scratch/XXXXXX) && printf -v cmd 'cd %q && HOME=%q bash -lc true' ... && <runner>`, with and without a vault-password-class file in the fixture root:
  - `bash -c "$cmd"`: RED in BOTH 8a and 8b (5 tests incl. the clean-file twin), denied "No protected name matched; the word denied ... `bash -c`". A deny in both means an invented match, not a misplaced word: cause text for the fix is the give-up on `bash -c "$cmd"`, not a protected-file match. The ordering test (8c literal beside it) PASSES.
  - `script -qec "$cmd" /dev/null`: PASS now in 8a, 8b and on the Write (`.bash` author) route for both runners. The reported "at a decoded form of a word" deny of R-SECRET-SCRIPT-AUTHOR was NOT reproduced; those tests stay as green regressions.
- 8c inverses (printf -v format building `cat <real protected path>`, run by `script -qec` and `bash -c`, Bash and Write routes) are denied (PASS).

### Case 9

- RED: in the worktree-add shape (`G=..; R=$G/wt; git worktree add --detach $R <sha>; cd $R; <read>`), `grep -rn foo $R` and `diff -r $G/a $G/b` are denied "a path in this call could not be placed", wrapped in `bash -c '...'` and unwrapped; the verdict-never-claims-the-cause test is RED too. A plain read (`cat`, `ls`, `git log`) in the same body is already allowed (PASS).
- Inverses PASS: a literal recursive read of the plan folder in the shape, a literal artefact read before the shape, the bare literal.

## Findings the fix must handle (RED, not asked for)

1. **Case 9, fail-open:** `bash -c 'cat <literal artefact path>'` (also with the assignments, add and `cd` before it) is ALLOWED today; the same `cat` written plain is denied, and a recursive read inside `bash -c` is denied. `TestFindingALiteralReadInsideBashCIsNotJudged::test_a_wrapped_literal_artefact_cat_is_denied` is RED. A literal artefact path must deny in the wrapped shape.
2. **Case 9 ordering:** `grep -rn foo $R; grep -rn foo <literal plan dir>` in the shape is RED: the deny is the give-up's, not the literal's own (same ordering rule as Task 1.1 case 3).

## Notes

- Probe scaffolding was deleted; no source or PLAN.md tick edited.
- Existing sibling suites were not run (not asked).
