# Review r2: the v3.79.0 seed upgrade (674791038)

An independent `code-reviewer` reviewed commit 674791038 and the concurrent-commit test change (46d179ad3). It requested changes. Its full reply was auto-saved outside git, under `untracked/agent-reports/auto/`.

## Findings and outcomes

| #   | Finding                                                                                                                                                                                 | Kind       | Outcome                                                                                                                                                                                                     |
| --- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1   | An upgrade interrupted after writing its files but before committing reports `current` from then on. Its files are never committed, so the clone never makes the shared upgrade commit. | important  | Fixed. What to change is read from `HEAD`, and a work-tree file that already holds the wanted content is committed. A test makes the commit fail once, then mounts again.                                   |
| 2   | `mkplan.bash` learned that a table with rows refuses the row only after it had made the folder and advanced the counter. The empty-table refusal also gave the wrong reason.            | important  | Fixed. New verb `plans index-check`; mkplan runs it right after its first mount, before it takes a number. The refusal now separates "rows to rewrite" from "mount has not upgraded yet". Tests cover both. |
| 3   | A failing upgrade commit raised out of `mount`, before the links were synced and the hooks installed.                                                                                   | suggestion | Fixed. A failed commit is reported as `manual` and mount carries on. The same test asserts that the hook was still installed.                                                                               |
| 4   | No test covers two clones that upgrade on different parents and then merge in `push_plans`.                                                                                             | suggestion | Open. The reviewer's probe found the merge clean and the content converged (both upgrade commits make the same seed changes), and history keeps both upgrade commits.                                       |

## What the reviewer confirmed

- Two clones that upgrade the same root produce the same commit; the reviewer's probe reached the same tip in both.
- Mount never overwrites user content. `git commit -- paths` commits only the seed paths, and the upgrade runs under the plans lock.
- The TestSeedUpgrade tests each fail without the change. The relative commit count in the concurrent-commit test is correct.
