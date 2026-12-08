## 11:48 · decision · — — Round-3 review answered; owner rulings; hybrid dogfood

The round-3 review (verdict BUILD WITH CHANGES, 6 findings) is answered in DESIGN.md rows 14 to 19, and the owner's two rulings of 2026-12-08 are recorded.

- Finding 1: the `plans` verbs call the commit gates' checks (`sensitive_content`, `conflict_marker_commit_gate`, `staged_lint_gate`, `plan_qa_commit_gate`) themselves, and raw `git commit`, `merge` and `push` in the meta worktree are denied. Not trialled; Phase 2 tests each gate through each verb.
- Finding 2: `plans push` merges out of tree. T17 showed `git merge-tree --write-tree` honours `merge=union`, and on a real conflict it leaves HEAD, the worktree and MERGE_HEAD untouched; `merge --ff-only` then refuses rather than overwrite an uncommitted edit.
- Finding 3: `contained_authored_path` gets the meta worktree as a second allowed root; INVENTORY.md lists its ten callers.
- Finding 4: one `is_meta_worktree()` predicate; INVENTORY.md gains a row per worktree-listing module that acts, found by `git grep` under `src/`.
- Finding 5: orphan branch by `commit-tree` on the empty tree plus `update-ref` (T17a), so no git 2.42 requirement.
- Finding 6: the `commit-msg` hook warns, never blocks, on uncommitted plan-folder changes.
- Owner ruling "YES get it done": questions 1 to 6 and 8 settled as recommended; question 7 stays open as a repository-admin step.
- Owner ruling 11:44Z, lossless: Phase 2 became the hybrid build (`storage: hybrid`). Existing plans stay on `main`; new plans live on `plans`, mounted per folder and ignored through `info/exclude` (trial T18 is a TODO, because the secret-path guard refused the trial commands); `find-plan` searches both stores. Moving existing plans is deferred to Phase 3.
