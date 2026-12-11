## 16:05 · finding · Task 2.2 — Task 2.2 carried items, and three defects in the ticked work

W11 (coordinator, owner Q18): finish 00649. This entry covers Task 2.2's three carried items, on branch `plan-00649-build`.

- Niggle-number uniqueness: the new plan QA check `niggle-number-unique`, per ledger, across `PLAN.md` and `STATUS-INDEX.md` rows headed `N<number>`. Numbering restarted in the early ledgers, so a repo-wide rule would fire on N1 to N18; a scan of every ledger on main found no duplicate within one ledger, so the check blocks from day one. The seed `.gitattributes` now also unions `STATUS-INDEX.md` and `NIGGLES.md`; this repo's ledger 00474 keeps its rows there, not in `PLAN.md`.
- Journalling an archived plan on `plans`: `mkplan.bash --journal` falls back to the meta worktree when the tree has no match, and commits there.
- Index re-sort: dropped as an engineering call. No plan QA check enforces row order, the design's "plan QA keeps checking the order" was wrong, and the index sections are hand-ordered. DESIGN.md is corrected.

Building these turned up three defects in work already ticked in Task 2.2. Each would have refused the first real hybrid plan in a block-mode project, and this repo is one, so each would have hit Task 2.3:

1. Meta-side plan QA scanned an empty tree. `_tree_and_readme` skipped entries whose real path is under the meta worktree, and on the meta side that is every entry. A probe showed zero folders and zero index numbers.
2. Commit-scoped checks built a `./` prefix from `plan_dir_rel="."`, so no staged path ever matched, and every finding about a touched plan fell to advice. Fixed with `plan_dir_prefix()` and `CheckContext.plan_dir_prefix` across nine sites.
3. The seeded plans index was a markdown table, which plan QA does not read as rows; the seed also had no `Completed/` archive. The index is now in the bullet row grammar, with `Completed/README.md` seeded, and `mkplan.bash` writes the new plan's row through a new `plans index-add` verb in the create commit.

The existing test `test_block_mode_denies_a_plan_folder_with_no_index_row` had been passing for the wrong reason (no `Completed/` archive). A twin now asserts that a correctly indexed plan is accepted.

Changing the seed changes the root commit every clone builds. That is safe only because `origin/plans` does not exist yet (`git ls-remote` was empty).

Open item for Task 2.5: `plans push` runs no plan QA on the merge tree, so a duplicate arriving by merge is only reported (by the sweep, and on the next commit to that ledger).
