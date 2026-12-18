## 19:32 · action · — — Set 1 build round (seat .4)

Set 1 build round for seat .4, all reviewed by an independent reviewer before hand-off.

- M2 (D1) merged into the release line at 7e9d379f5; M1 tests merged earlier.
- A1 and A13 merged at 220b2ce45. The first review caught a scope slip: non-merged deletes had lost their restore line too. It was fixed, and the re-review approved.
- A2 handed over at 2840409ca after two rounds. The merge exception had trusted a cached default; it now reads it live, so A2 merged A1 first.
- A6 (M3) handed over at 99314b84d. The approval format followed the coordinator's ruling: a questions-room reply `delete <branch>` under a headline that names the remote, branch and tip, plus a one-line form. The once-only rule is keyed on the thread, behind a cross-process lock, in one ledger shared by all worktrees.
- B10 handed over at 5376c36b9 after three rounds. The worktree directory alone is no longer read as live (O10), and an unreadable queue now keeps work rather than freeing it.

What the round taught about our own tooling (now gaps G5 to G9, plus B12 cases):

- The isolation seed file was missing.
- Sub-agent writes bind to the session directory.
- A remote delete cannot be previewed.
- Build output blocks worktree removal.
- The pool cap refuses read-only reviewers and counts isolation stubs.
- A session's own scratch directory makes a merged worktree unremovable.

Set 2 is next: one branch for group A (A8, A9, A10 with G7, A11, A14) and one for group D (D2, D3, D5, D7). They start as the pool frees.
