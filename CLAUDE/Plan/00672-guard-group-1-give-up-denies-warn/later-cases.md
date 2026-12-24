# Cases to judge before this group is done

Client cases that arrived after the red rows were written. Each needs a row in a test, and a protected file written out
in the same command must still refuse.

## Built, with rows in a test

- Recursive reads and moved folders (#1075, #737): the moves, loops, substitutions and `git grep` forms, a script
  written by a heredoc that holds a process substitution, and two substitutions in one `echo` of which one greps the
  pipe. Rows: `test_secret_file_guard_everyday_commands_1075.py`.
- Remote branch delete (#757): a `gh api` PATCH on a comment with a substitution in a field value. Rows:
  `test_gh_delete_routes_text_field_757.py`.
- A bracket beside a typed backslash (#842): `s=s[:a]+'x\n'+s[b:]` in the body of a quoted heredoc for `python3 -`
  matched every name, so it was refused as soon as the top level of the working directory held a link to a protected
  file. Rows: `test_secret_file_guard_bracket_beside_backslash_842.py`.
- Text taken for a file pattern (#842): `case` items, words in `[[ ]]`, quoted values, an `awk` alternation, Python
  source given by `-c` or a quoted heredoc. Rows: `test_secret_file_guard_string_patterns_842.py`,
  `test_secret_file_guard_quoted_text_842.py`, `test_python_text_globs.py`.
- Escaped backticks in a double-quoted `gh` body (#735). Rows: `test_destructive_git_gh_escaped_backtick_735.py`.
- Places the guard stood in for with the whole project (#1075): a `git -C` or `--git-dir` only the shell knows, `~-`,
  a `..` after a wildcard, a link to an unknown target, a `cd` to a glob without a match. Rows:
  `test_secret_file_guard_unknown_places_1075.py`.
- A `git` move the command writes out (`GIT_WORK_TREE=deep`, `--git-dir=.git`, `-c core.worktree=x`, `-C` with a glob),
  `~+`, and a link a program makes with both ends in plain strings are followed, and a protected file there still
  refuses. Rows: `test_secret_file_guard_git_relocation.py` and `test_secret_file_guard_unknown_places_1075.py`.
- Every warning is logged with its text, without a term of the secret word list. Rows:
  `test_not_judged_warnings_are_logged_1075.py`.
- `v='grep ...'; bash -c "$v"` and `eval "$v"` only warn. The release note says so.
- A folder in a literal variable (#1033): `G=<literal> && cd $G/<dir> && ...; grep ... $G/<file>` in the quarantine guard
  runs in silence, also with `;`. With `export G=...` it warns. Rows:
  `test_quarantine_artefact_read_guard_literal_variable_1033.py`.
- Scratch entry guard: a brace group with valid stamps, a `touch`, and `mkdir $D` with a value the command sets. Rows:
  `test_scratch_unowned_entry_spellings.py`.

## Left for a later release

- A root made by `$(pwd)` or `$(git rev-parse --show-toplevel)` warns: `grep -R x "$(pwd)/docs"`. Working both out
  would bring back the refusal for the likeliest accident.
- A search of a worktree seeded in the same command warns (`hooks-daemon seed-worktree wt && grep -R x wt`): the guard
  does not read the seed list. In a later command it sees the links themselves.
- An unknown `cd` inside a subshell also makes the reads after it a doubt: `(cd "$X" && make); grep -r x .`.

## Left to the branch-hygiene unit

- #1026: `git cherry main "$b"` in a loop over `$(git branch -r)` is refused by `write_protected_paths`, although it
  writes no file.
