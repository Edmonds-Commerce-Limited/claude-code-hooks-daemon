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
  file. The other shapes of #842 (`case` arms, `[[ == ]]`, quoted assignments, `awk` text) are not part of this group.
  Rows: `test_secret_file_guard_bracket_beside_backslash_842.py`.
- `v='grep ...'; bash -c "$v"` and `eval "$v"` only warn. The release note says so.

## Open

- #1033: `G=<literal> && cd $G/<dir> && ...; grep ... $G/<file>` in the quarantine guard, with its `;` and `export`
  variants.
- Scratch entry guard: `echo x > untracked/scratch/ttl-60m/{<valid>-a,<valid>-b}/f` is refused as "no valid stamp",
  because the braces are read as part of the name. Wanted: advice. `touch untracked/scratch/f` and `mkdir $D` are not
  seen as writes. Both wait for the merge of `main`, which holds the present version of that guard.

## Left to the branch-hygiene unit

- #1026: `git cherry main "$b"` in a loop over `$(git branch -r)` is refused by `write_protected_paths`, although it
  writes no file.
