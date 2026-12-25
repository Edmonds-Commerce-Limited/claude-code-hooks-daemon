# Plan 00672 third fix (name rule)

Branch `fix/3.80.18-gg1-fix-c`, local, from `fix/3.80.18-gg1-fix-b` (ec8912d38). Not pushed, not parked. Branch preflight was run through the main checkout's wrapper: open pool 10 of cap 10, parked pool at its cap of 1; it did not refuse.

## Design as built

The guard no longer gates on `_REVEALING_BASH_VERBS` (removed with `_cat_names_a_file`, `_REDIRECT_MARKER` and the `cat` special case). `_bash_mention` takes every segment from `_segments`, which now returns `(text, reading)` pairs, and looks for a quarantined name in what `named_file_reads.read_segment` says the segment reads.

- `_segments` also yields the segments of shell `-c`/`eval`/`su`/`script`/`flock -c`/`watch` bodies, of every `$( )`, backtick, `<( )` and `>( )` body, and of a here-string handed to a receiver that may run it (any receiver outside `DATA_SINKS` plus read/mapfile/readarray). Each carries an `output_escapes` flag: true for a segment before a pipe, in a body of a substitution, or when a group, loop or subshell is piped (`_GROUP_PIPE`). Bodies inherit it.
- `read_segment` (new, `utils/named_file_reads.py`): output-redirect targets and heredoc delimiters are dropped (E2); input sources (`<`, `<>`, `N<`, `{fd}<`) are always judged; here-strings are set apart (E3); the real verb comes from `simple_commands`; a verb on `NO_CONTENT_VERBS` (or `git add`/`git rm`) judges only the input sources, unless `output_escapes`; `git add -p/-i/-e` sets `interactive_add`, which the guard denies. A segment whose words cannot be split (an unquoted substitution) is judged as written with no exemption.
- Name matching reuses `find_protected_mention_strict` (literal, glob against the index, `rev:path`, `if=`, `--file=`, `@`, `file://`), now on the segment's words as written and as the shell spells them (quotes and backslashes removed, globs kept as written).
- Shared extensions, not special cases: `shell_segmentation._WRAPPER_GRAMMARS` gains stdbuf, ionice, time, chronic, doas and `flock FILE CMD`; `simple_commands` gains `substitution_bodies` and `watch` as a code-running verb. `script -c`, `su -c` already read as code.
- `>|` is rewritten to `>` before pipe splitting (it was split as a pipe).
- Deny text: Bash reaches add "Cause: a quarantined file is named in this command ... the file is quarantined ... summary is the paired `*-opus-security-SUMMARY*` artefact". Nothing from the file is printed (a test asserts it).

## Commits

| Sha       | Content                                                                                                 |
| --------- | ------------------------------------------------------------------------------------------------------- |
| ebadd19cd | Red tests for items 1 to 7, readers and controls: 164 tests, 93 red, 71 green (controls and old denies) |
| 3a5dd473e | Shared readers: wrapper grammars, `watch`, `substitution_bodies`, `named_file_reads` (+34 unit tests)   |
| bf1e75077 | The guard judges a command by the file it names; all 164 green                                          |
| 5acbee205 | Guidance text (docstring and `get_claude_md`)                                                           |

Deviation from the brief: tests are one red commit for all items (the items share one mechanism), and the fix is two commits (shared readers, then guard), not seven pairs. Per item, tests are in classes of `test_quarantine_artefact_read_guard_names_a_file.py`: item 1 substitutions (10 cases), item 2 pipe/substitution (13 + the named before-give-up test `test_the_pipe_deny_comes_before_the_give_up_warning`), item 3 interpreter bodies (4), item 4 word normalisation (13), item 5 wrappers (25), item 6 git add (9), item 7 input sources (14), readers (22 verbs + dd, relative, glob), controls (27 no-content + 21 write/data). All red before bf1e75077 (93 of 164), all green after, except one control that fixed itself at the `>|` split.

## Counts

Quarantine suites plus `test_lexical_reach.py`: base 8 failed, 710 passed. After: 8 failed, 993 passed (the 8 are the same base reds: 6 give-up allow tests in give_up_9 and 2 in the 1033 file). ruff, black and mypy clean on every changed file.

## Shared modules: base versus after

Files importing `simple_commands`/`shell_segmentation` (33 by git grep) plus the other tests importing the guard: after, 0 failing in the 28 non-performance files (3246 passed). One failure arose from my change: `test_simple_commands.py::test_an_unknown_wrapper_over_an_unknown_command_keeps_its_own_verb` used `flock` as its "unknown wrapper"; flock is now modelled, so the test uses `setsid` and a new test pins the modelled wrappers (85 passed). The performance files (`test_safety_handlers_hostile_input_performance`, `test_shell_segmentation_performance`, the three qa wiring files, `test_secret_file_guard_bounded_walks`) are slow on this host; see the note at the end for their result.

## Behaviour changes worth knowing

- `tee ART`, `cp x ART`, `git commit -- ART`, `git diff ART` and any verb not on the allowlist now deny when they name the file (ruled). `git add ART`/`git rm ART` stay allowed.
- An allowlisted verb whose stdout reaches a pipe denies (`ls plan/* | wc -l` denies when the glob reaches an artefact; `ls plan/ | wc -l` does not).

## Out of scope (next release), as ruled

Names produced only at run time (`find ... | xargs cat`, `cat $(<f)`), `git add` then `git diff --cached`, ANSI-C `$'..'` quoting, brace expansion, `cd` tracked within a segment for relative globs (also across `&&`: `cd DIR && cat topic-*-DETAIL*` is allowed), symlink target resolution (`ln -s` itself denies; a later `cat link` is not seen).

## New shapes found (probed, not fixed)

All three over-block (deny where a write or data is meant); none under-blocks:

1. An output redirect glued inside a word: `cat x>ART` and `cat NOTES>ART` deny (the word `x>ART` is not read as a redirect; only a standalone or leading operator is).
2. An UNQUOTED heredoc body naming the artefact fed to a data receiver (`cat <<EOF` with the name in the body) denies: unquoted bodies stay as statements, so they are judged. Quoted bodies to sinks stay blanked and allowed.
3. A write inside a process substitution (`tee >(cat > ART)`) denies, since a segment holding `<(`/`>(` is judged as written with no redirect exemption.
