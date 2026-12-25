# Plan 00672 second fix (E)

Branch `fix/3.80.18-gg1-fix-b`, from `origin/fix/3.80.18-gg1-fix-a` (2d8f52d78).

## Root cause

`_bash_mention` in `quarantine_artefact_read_guard.py` (the `verb == _AMBIGUOUS_WRITE_VERB and _REDIRECT_MARKER in segment` skip, about line 635) treated any `cat` segment containing `>` as authoring. A `cat` with a file operand reads that file whatever its redirects (`2>/dev/null`, `2>&1`, `> out`, `>> out`), so those reads were never judged.

## Fix

The skip now also requires `not _cat_names_a_file(segment)`. That helper reads the segment with `simple_commands` and `SimpleCommand.file_operands`, which already drops redirect words and their targets (standalone and glued, `2>&1` included). Words starting with `-` (options, and `-` for stdin) are not file operands; after `--` every word is one. No per-redirect special case.

## Commits

| Sha       | Content                                                                                            |
| --------- | -------------------------------------------------------------------------------------------------- |
| bee1ba213 | Red tests: new `test_quarantine_artefact_read_guard_cat_redirects.py` (6 reads, 4 controls, 1 pin) |
| 6c1820be7 | Fix in `_bash_mention` plus `_cat_names_a_file`                                                    |

## Tests

Quarantine suites before the fix: 14 failed, 652 passed (the 6 new reads red, plus the 8 reds already on the base: 6 give_up_9 allow tests, 2 in the 1033 file). After: 8 failed, 658 passed; the 8 are the base reds, unchanged. ruff, black and mypy clean on both changed files.

## Heredoc body naming the artefact file name

`cat > out.txt <<'EOF'` with a body line `see topic-opus-security-DETAIL.md`: ALLOWED before and after the fix (a cat with no file operand is skipped as authoring; the quoted body is data). Pinned by `TestAHeredocBodyNamingTheArtefactFile`; behaviour unchanged.
