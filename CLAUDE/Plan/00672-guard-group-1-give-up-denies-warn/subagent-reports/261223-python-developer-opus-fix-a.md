# Plan 00672 first fix (A to D)

Branch `fix/3.80.18-gg1-fix-a`, from `origin/fix/3.80.18-gg1-red-c` (962911cef).

## Root cause

`_segments` in `quarantine_artefact_read_guard.py` split only top-level statements, and the revealing-verb patterns are anchored at a segment's start, so a verb inside a quoted `bash -c` body was never matched (a recursive read was seen only because `recursive_search` unwraps the body itself). `lexical_reach.py` (`lexical_reach_from`) had the same gap, which hid the literal in the ordering case.

## Commits

| Sha       | Content                                                                                                                                                                                                     |
| --------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 533bbffa4 | A: `_segments` also holds the segments of each shell `-c` body (past wrappers, nested to depth 8); 16 extra tests (verbs, shells, wrapper, nesting)                                                         |
| 5c9975a97 | B: on a placement failure the literal artefact path is judged first (`_literal_finding`), so its own deny wins; `lexical_reach` reads shell bodies as commands (cd inside stays in the child); 2 unit tests |
| 37b208ae8 | C: `test_it_is_judged_by_its_contents` asserts both files disposed, exit 0, files gone; still red on the refusal                                                                                            |
| 7d8fbcce6 | D: PLAN.md Task 2.3a (case 7 must revise the opposite-pinning test); no box ticked                                                                                                                          |

## Tests

Quarantine suites (`test_quarantine_artefact_read_guard*.py`) before: the give_up_9 file had 23 failed of 30 (8 original reds plus my new ones, all red); the suites overall 9 failed (7 give_up_9, 2 in the 1033 file, both red on the base) and 646 passed after A. After B: 8 failed, 823 passed (with `test_lexical_reach.py` and the 994 never-stricter test). The 8 left: 6 give-up allow tests (a later task, kept red) and 2 existing 1033 reds, which fail identically on the base. `test_lexical_reach.py`: 52 passed. Case 7 file: 3 red, 1 pass (as before). ruff, black and mypy clean on every changed file.
