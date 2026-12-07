# Plan 00649 design: plans on a meta branch

Task 1.4. Inputs: [INVENTORY.md](INVENTORY.md) (what changes) and [TRIALS.md](TRIALS.md) (what git does). Every claim about git behaviour below cites a trial by its id (T1 to T8).

## Decision summary

- **Meta branch**: `plans`, an orphan branch that shares no history with code (T1) and is never merged into it.
- **Mount**: `CLAUDE/Plan` in every checkout is a gitignored symlink into one shared worktree of `plans` per clone, at `<main checkout>/untracked/plan-meta`. Every existing path keeps working (T5b, T5h, T5j).
- **Link**: two commit trailers, `Plan-Number: NNNNN` and `Plan-Commit: <plans sha>`, stamped by a `commit-msg` hook. They survive merge, rebase, cherry-pick and push/fetch with no configuration (T2b to T2f, T2g, T2h).
- **CI side-step**: plan, journal and ledger commits happen only on `plans`, which no code workflow triggers on, and code branches stop carrying them.
- **Concurrency**: every plan commit goes through one daemon verb that holds an exclusive lock and commits only its own paths (T7a, T7b); pushes rebase with a union merge driver on the index files (T7c, T7d).

## Layout of the meta branch

The branch root is today's `CLAUDE/Plan/`, unchanged:

```text
plans (branch root)
├── README.md               plan index (merge=union)
├── CLAUDE.md               lifecycle notes
├── mkplan.bash             daemon-owned, deployed here
├── _planlib.inc.bash       daemon-owned, deployed here
├── .gitattributes          README.md and niggles ledgers: merge=union
├── NNNNN-name/             PLAN.md, supporting docs, JOURNAL/
└── Completed/              archived plans + Completed/README.md
```

Keeping the root identical to `CLAUDE/Plan/` means plan QA, `find-plan`, `plan_links` and every relative link inside a plan read the same tree whether it is a directory (tree mode) or the mount (meta mode). Release notes stay in the code tree (`CLAUDE/UPGRADES/UNRELEASED/`): they ship with the code they describe.

## Mount

| Checkout                            | `CLAUDE/Plan` is                                              | Why                                                                                 |
| ----------------------------------- | ------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| Main checkout                       | relative symlink `../untracked/plan-meta`                     | Survives moving the clone                                                           |
| Linked worktree (seat or sub-agent) | absolute symlink to the main checkout's `untracked/plan-meta` | A relative link would resolve inside the worktree, which has no meta checkout (T5h) |
| Fresh clone                         | absent until mounted (T5i)                                    | Ignored paths are not cloned                                                        |

- **One meta worktree per clone.** Git refuses a second checkout of `plans` (T5g), so every checkout of a clone shares the one at `untracked/plan-meta`.
- **Ignored, not tracked.** `.gitignore` carries `/CLAUDE/Plan`; with the meta worktree under `untracked/`, `git status` stays clean in every checkout (T5b, T5h, T5j).
- **The code repo cannot commit a plan file.** Staging a path through the symlink fails with "beyond a symbolic link" (T5c), and running git from inside the mount commits on `plans` (T5d).
- **`hooks-daemon plans mount`** (idempotent) fetches `plans`, creates the meta worktree if missing, creates this checkout's symlink, installs the `commit-msg` and `post-checkout` hooks, and reports what it did. It is called by install and upgrade, by worktree seeding for every new linked worktree (T5f), by `plan_workflow_asset_checker` at SessionStart when the mount is missing, and by the `post-checkout` hook.
- **Checking out a pre-migration commit** replaces the symlink with the old tracked directory, and coming back removes `CLAUDE/` (T5e). The meta worktree is untouched (T5e), so the `post-checkout` hook re-runs `plans mount` and nothing is lost.

## Read path

Reads go through the mount exactly as today. When the mount is missing (CI, a fresh clone before mounting) the read-only verbs (`find-plan`, `plan-state`, `release_slate`) fall back to `git show origin/plans:<path>` and `git ls-tree`, which need only the fetched branch (T2f, T2g).

## Write path

1. An agent writes plan files through `CLAUDE/Plan/...` with Write/Edit as today.
2. The daemon treats that write as a plan write: `ProjectLayout.is_plan_path()` also answers true for a path whose realpath is under the meta worktree. Today a resolved mounted path fails the test (T6).
3. `subagent_worktree_write_guard` exempts the meta worktree: it is shared by design. Without this every sub-agent plan write is denied, because git's markers put the target in another checkout (T6, and met live while running this task).
4. The agent commits with `hooks-daemon plans commit <paths> -m <message>` (or `mkplan.bash` / `mkplan.bash --journal`, which call it). The verb takes the plans lock, runs `git -C <meta worktree> add -- <paths>` and `git commit -- <paths>`, and releases the lock. `plan_qa_commit_gate` judges that commit's staged tree against the plan QA checks, with the plan root at the branch root.
5. `hooks-daemon plans push` fetches, rebases onto `origin/plans` and pushes, retrying on rejection. The coordinator (or any seat that needs its plan visible elsewhere) runs it; `mkplan.bash` runs it straight after allocating a number.

## Concurrency

- **Within one clone** (several seats and sub-agents sharing the meta worktree): uncoordinated commits fail on `index.lock` 7 times in 8 and leave other writers' files staged or untracked (T7a). Under an exclusive lock with pathspec-limited commits all 8 succeed and the worktree ends clean (T7b). The verb uses the lock `mkplan.bash` already uses (an exclusively created lock file, no `flock`), so plan numbering and plan commits are serialised by the same lock.
- **Across clones**: the second push is rejected and a rebase conflicts on appended index rows (T7c). A `merge=union` driver for `README.md`, `Completed/README.md` and the niggles ledgers resolves those rebases with every row kept (T7d). Union keeps arrival order, not number order (T7d), so `plans push` re-sorts the index rows after a rebase and commits the sort, and plan QA keeps checking the order.
- **Plan numbers across clones**: `mkplan.bash` already scans the remote before taking its lock; it scans `origin/plans` instead of code branches, and pushes at once, which shortens the window in which two clones can allocate the same number. The existing collision check in plan QA still catches the rest.
- **Journals** do not contend: each entry is its own file with a unique name.
- **Stop**: the stop guards add one check, uncommitted or unpushed work in the meta worktree, which no longer shows as a dirty code worktree (T5c).

## Link mechanism

| Mechanism                | Merge                                         | Rebase                                                     | Cherry-pick                              | Squash                               | Push and fetch                               | Parallel branches                                        |
| ------------------------ | --------------------------------------------- | ---------------------------------------------------------- | ---------------------------------------- | ------------------------------------ | -------------------------------------------- | -------------------------------------------------------- |
| Trailer                  | kept (T2b)                                    | kept (T2c)                                                 | kept (T2d)                               | text kept, no longer a trailer (T2e) | travels with the commit (T2f)                | no interaction                                           |
| Notes `refs/notes/plans` | kept on the old sha                           | lost unless every clone sets `notes.rewriteRef` (T3a, T3b) | lost, even with `notes.rewriteRef` (T3c) | lost (T3d)                           | needs explicit refspecs both ways (T3e, T3f) | concurrent pushes rejected, need `git notes merge` (T3g) |
| Gitlink pin              | conflicts when both sides moved the pin (T4a) | conflicts (T4b)                                            | not trialled                             | not trialled                         | travels, leaves an empty directory (T4c)     | every merge of two plan-active branches conflicts        |

**Chosen: the trailer.** It is the only mechanism that survives every history operation this repository allows with no per-clone configuration, and it costs nothing at merge time.

- **Stamping.** A `commit-msg` hook in the common hooks directory runs for commits made in every linked worktree (T2g). It appends `Plan-Number` (from the branch name `plan-NNNNN-*`, or omitted when the branch names no plan) and `Plan-Commit` (local `refs/heads/plans`). The keys must not be prefixes of one another, because `git interpret-trailers --if-exists replace` matched `Plan` against `Plan-Commit` and dropped one (T2g); `Plan-Number` and `Plan-Commit` both survive (T2h). If the repository already has a `commit-msg` hook, `plans mount` chains to it rather than replacing it.
- **Reachability.** A `Plan-Commit` sha is readable in another clone only once `plans` has been pushed (T2f). A PreToolUse check on `git push` of a code branch runs `plans push` first when any pushed commit names a `Plan-Commit` not yet on `origin/plans`. `plans` is never rewritten (force pushes are already denied by `destructive_git`), so a pushed sha stays reachable.
- **Squash.** This repository already denies squash merges (`ancestry_preserving_merge`). In a repository that allows them, the line survives as text (T2e); the reader falls back to matching a `Plan-Commit:` line in the body. GitHub's own squash message format is not trialled.
- **Reading back.** `hooks-daemon plan-state <code-commit> [NNNNN]` reads the two trailers and prints `git show <Plan-Commit>:<NNNNN-folder>/PLAN.md` (T2g), plus the plans commits between this code commit's `Plan-Commit` and its parent's. `git log --format='%h %(trailers:key=Plan-Number,valueonly,separator=)'` lists a branch's plan numbers with no daemon at all (T2h).
- **Rejected.** Notes: lost on rebase without per-clone config, lost on cherry-pick and squash, invisible to a plain clone, and a second shared ref that races (T3a to T3g). Gitlink: two branches that both touched plans conflict at every merge and rebase (T4a, T4b).

## CI side-step

The owner's goal: plan, journal and docs-only commits never trigger code CI.

1. **Plans commits never reach a code branch.** They are made on `plans` (T5d), and the code repository cannot stage a plan file even by accident (T5c). Code branches, their pull requests and `main` stop carrying plan and journal churn.
2. **Nothing triggers on `plans`.** `qa.yml` runs on `push: branches: [main]` and `pull_request: branches: [main]`; `release-gate.yml` on pull requests to `main`; `release-assets.yml` on `v*` tags. A push to `plans` matches none of them. GitHub also takes a push's workflow definitions from the pushed commit's own tree, and `plans` carries no `.github/`, so no workflow exists for it. This last point is GitHub's documented behaviour and is confirmed in Phase 2 by pushing `plans` and checking `gh run list --branch plans` is empty.
3. **`plans` is never pulled into a code PR.** It shares no history with `main` (T1), so it cannot be merged in through a common ancestor.
4. **Code CI stops reading plans.** `plan_qa` leaves `qa.yml`'s docs tier and `release-gate.yml`; the tests that read the repository's own plan tree (`test_plan_index_navigability` and others, see INVENTORY.md) move to plan QA on the `plans` side; the changed-tests map drops its `CLAUDE/Plan/**` entries. Plan QA runs at commit time in the meta worktree through `plan_qa_commit_gate`; a `plans`-side CI workflow is possible later but is not needed for the side-step (owner question 3).
5. **What this does not cover.** Agent and human docs (`CLAUDE/*.md`, `docs/`) stay in the code tree and still run the docs tier. That tier is narrowed rather than skipped on purpose: "9 of 34 markdown-only commits in the last 60 runs failed" (`qa.yml`), because tests read those docs. Owner question 2.

## Tooling changes

Sized from INVENTORY.md (49 rows): config and layout 2, handlers 17, plan and docs QA 5, CLI verbs and scripts 6, install and upgrade 4, CI 3, release 2, branch and worktree tooling 3, tests 4, documentation 3. Most handler rows are one change, applied once: plan-path recognition through `ProjectLayout`. The new pieces are:

- config: `plan_workflow.storage` (`tree` default, `meta_branch`), `meta_branch` (`plans`), `meta_worktree` (`untracked/plan-meta`);
- verbs: `plans mount`, `plans commit`, `plans push`, `plan-state`;
- git hooks: `commit-msg` (trailers), `post-checkout` (re-mount);
- handler changes: meta-worktree exemption in `subagent_worktree_write_guard`; realpath mapping in `ProjectLayout`; `plan_qa_commit_gate` on meta-worktree commits; stop-guard meta check; push-reachability check; the meta branch treated as permanent by the branch pools, sweeps and reaping;
- `mkplan.bash`: remote scan of `origin/plans`, commit and push through the verbs.

## Migration

### This repository

1. **Dogfood (Phase 2).** Create `plans` as an orphan branch holding only `00649-plans-on-a-meta-branch-design/` and mount that one folder: drop it from the code index, ignore it, and symlink `CLAUDE/Plan/00649-...` into the meta worktree. Code `git status` stays clean and edits commit on `plans` (T8a). Every other plan stays in the tree, so the daemon's plan handling is exercised by one real plan before anything else moves.
2. **Full migration (Phase 3), in one code commit.** `git subtree split --prefix=CLAUDE/Plan -b plans-split` keeps each plan's history (T5a); merging it into `plans` with `--allow-unrelated-histories` joins the dogfood history cleanly (T8b). Then one code commit: `git rm -r --cached CLAUDE/Plan`, add `/CLAUDE/Plan` to `.gitignore`, and `plans mount` (T5b). Plan numbers are folder names and the counter is git config, so numbering is unbroken; `Completed/` moves with the rest.
3. Push `plans`, then the code commit; every other clone and worktree runs `plans mount`.

### Other repositories that install the daemon

Opt-in through an upgrade step (Phase 3.2): `plan_workflow.storage: meta_branch` plus `hooks-daemon plans migrate`, which runs step 2 above and installs the hooks. Tree mode stays the default and keeps working unchanged.

## Rollback

- **Before the full migration**, undo the dogfood by copying the plan folder back into the tree, removing its ignore line and committing; `plans` can stay as an archive.
- **After it**, `git -C untracked/plan-meta archive plans | tar -x -C CLAUDE/Plan` restores the files at their latest state (not trialled: trial it before Phase 3 starts); remove `/CLAUDE/Plan` from `.gitignore`, commit, and set `storage: tree`. Code commits keep their trailers; `plan-state` still reads them while `plans` exists. Checkouts of pre-migration commits keep working throughout (T5e).

## Open questions for the owner

1. **Branch and directory names.** `plans` for the branch and `untracked/plan-meta` for its worktree, or other names?
2. **Docs.** Only plans, journals and niggles ledgers move. Agent docs (`CLAUDE/*.md`) and human docs (`docs/`) stay in code because they ship with it and tests read them, so a docs-only commit still runs the narrowed docs tier. Is that the intended scope, or should some docs move too?
3. **Plan QA in CI.** Is commit-time plan QA in the meta worktree enough, or add a small workflow on `plans` itself, which would then run only for plan pushes?
4. **When plan commits are made.** Agents commit plans explicitly with `plans commit`, and the stop guard flags uncommitted plan work. The alternative is an automatic commit after every plan write, with more commits and no message. Which?
5. **Who pushes `plans`.** Any seat as needed (proposed, with rebase-and-retry), or only the coordinator?
