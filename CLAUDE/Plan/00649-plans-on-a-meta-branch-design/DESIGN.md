# Plan 00649 design: plans on a meta branch

Task 1.4, revised in Task 1.5 after two rounds of independent review (13 findings, then 6 more in round 3; all answered in [Review findings and their fixes](#review-findings-and-their-fixes)). Inputs: [INVENTORY.md](INVENTORY.md) (what changes) and [TRIALS.md](TRIALS.md) (what git does). Every claim about git behaviour cites a trial (T1 to T17); a claim that has no trial says "not trialled".

## Decision summary

- **Meta branch**: `plans`, an orphan branch that shares no history with code (T1) and is never merged into it.
- **Mount**: `CLAUDE/Plan` in every checkout is a gitignored symlink, relative to that checkout's own position, into one shared worktree of `plans` per clone at `<main checkout>/untracked/plan-meta` (T5b, T11a, T11c).
- **Link**: two commit trailers, `Plan-Number: NNNNN` and `Plan-Commit: <plans sha>`, stamped by a `commit-msg` hook. They survive merge, rebase, cherry-pick and push/fetch with no configuration (T2b to T2h).
- **`plans` is only ever merged, never rebased.** `plans push` merges `origin/plans` in, so a sha stamped on a code commit before the push stays reachable after it (T9).
- **CI side-step**: plan, journal and ledger commits happen only on `plans`, which no code workflow triggers on, and code branches stop carrying them.
- **Concurrency**: every plan commit and every `plans push` holds one lock (T14); union merge on the index files and niggles ledgers (T10a), with no re-sort (see [Concurrency](#concurrency)). `plans push` merges out of tree, so a conflict never leaves the shared worktree mid-merge (T17).
- **Commit gates**: the `plans` verbs run the commit gates' checks themselves before every commit and push, and raw `git commit`, `git merge` and `git push` inside the meta worktree are denied (see [Commit gates on plans commits](#commit-gates-on-plans-commits)).
- **Opt-in**: everything here is behind `plan_workflow.storage` (`hybrid` or `meta_branch`). Tree mode, the default, sees no change, and Phase 2 adds tree-mode regression tests for every changed path (see [Tree mode stays unchanged](#tree-mode-stays-unchanged)).
- **Rollout in this repository is lossless** (owner ruling, 2026-12-08 11:44Z): existing plans stay in `CLAUDE/Plan` on `main`, untouched; only new plans are created on `plans`. That is `storage: hybrid`, described next. Moving the existing plans (`storage: meta_branch`, the whole-directory mount) is deferred to Phase 3 and needs the owner's go-ahead.

## Lossless dogfood: hybrid storage

The owner's ruling (teamchat, hooks-daemon questions room, 2026-12-08 11:44Z): "i want this planning branch stuff up and runnign adn actively dog fooded in this repo as well - ASAP . Keep it lossless for now - (i.e dont delete the planning in the main branch) start using hte new system for new plans and lets see how it goes."

So migration here is not a move. With `plan_workflow.storage: hybrid`:

- **Old plans** (every folder tracked in `CLAUDE/Plan` on `main` today, 00649 included) stay where they are, tracked, edited and committed with the code exactly as today. Their index stays `CLAUDE/Plan/README.md` on `main`.
- **New plans** are created on `plans`: `mkplan.bash` creates the folder in the meta worktree at `untracked/plan-meta/NNNNN-name/`, and journals, ledgers opened after the switch and the plan's index row live there too. `plans` carries its own `README.md` indexing only new plans.
- **Mount, per folder.** `CLAUDE/Plan` stays a real tracked directory. Each new plan folder appears in it as a relative symlink, `CLAUDE/Plan/NNNNN-name -> <relative path>/untracked/plan-meta/NNNNN-name`, computed per checkout as in [Mount](#mount). This is the T8a shape: code `git status` stays clean, edits through the link commit on `plans`, and the code repository cannot stage a file through the link (T5c). Every path a tool or seat uses (`CLAUDE/Plan/NNNNN-name/PLAN.md`) works for old and new plans alike.
- **Ignoring the links without a code commit.** `plans mount` writes one `/CLAUDE/Plan/NNNNN-name` line per new plan into `$(git rev-parse --git-common-dir)/info/exclude`, which every worktree of the clone shares, so adding a plan never needs a commit on a code branch. Not trialled for linked worktrees (T8a used `.gitignore`): Phase 2 trials it first (T18, TODO in TRIALS.md).
- **Keeping links current.** `plans mount` creates the link and exclude line for every top-level `NNNNN-*` folder in the meta worktree, and removes links whose target is gone. `mkplan.bash` calls it after creating a plan; `plans push` calls it after a merge brings in plans from another clone; the `post-checkout` hook and SessionStart call it as in [Mount](#mount).
- **Plan numbers** come from one sequence across both stores: `mkplan.bash` and `plan_numbering.py` take the highest of the git counter, the tree's folders (`Completed/` included), the meta worktree's folders and `origin/plans`'s folders, plus one. A number collision across the two stores is caught by a check in `find-plan` and plan QA (the same number on both sides).
- **Finding a plan.** `bin/hooks-daemon find-plan <number|text>` searches both stores: the tracked tree and the meta worktree, falling back to `origin/plans` (`git ls-tree`/`git show`) when the meta worktree is missing. Each result is labelled `tree` or `plans`. Through a mounted checkout, `CLAUDE/Plan/NNNNN-*/PLAN.md` resolves for either kind, so an agent that already has the path does nothing differently. The `main` index `CLAUDE/Plan/README.md` gains one line (a single code commit at the switch) saying that plans numbered from the first hybrid plan onwards are indexed in `README.md` on `plans` and listed by `find-plan`; `find-plan --list` prints both indexes, labelled.
- **Plan QA, two sides.** The meta side runs plan QA over the meta worktree root with `plans`'s own index, through the gated `plans commit` and `plans push` (findings 1 and 3). The tree side keeps running over `CLAUDE/Plan` on `main`, in CI too, and skips a folder whose realpath is in the meta worktree (hybrid mode only), so a mounted new plan is never read as a folder with no index row. In CI there are no links, so the tree side sees exactly today's tree.
- **Cross-store links.** A link from an old plan to a new one resolves locally through the mount but not in CI; plan QA and docs QA treat a link into a plan that exists only on `plans` as external when the mount is absent (the docs QA row in INVENTORY.md). A link from a new plan to an old one is checked on the meta side through `CLAUDE/Plan` only when mounted; otherwise reported as unverifiable, never as broken.
- **CI.** New plans' commits never touch a code branch, so they never trigger code CI. Edits to old plans still do, as today; that is the price of the lossless rule.
- **What hybrid needs from the rest of this design**: the meta branch and worktree, the orphan creation (T17a), the plans lock, `plans commit` and `plans push` with the out-of-tree merge (T17), the commit gates and the raw-git deny (round-3 finding 1), the realpath mapping in `ProjectLayout` and the two guard exemptions (T6, T11f), the second allowed root in `contained_authored_path` (round-3 finding 3), `is_meta_worktree()` (round-3 finding 4), and the stop-guard meta check. It does not need the whole-directory mount, the plan-path gate, `plans carry` or the subtree split: old plans legitimately stay tracked, so a branch open at the switch merges as today.

## Layout of the meta branch

The branch root is today's `CLAUDE/Plan/`, unchanged:

```text
plans (branch root)
├── README.md               plan index (merge=union)
├── CLAUDE.md               lifecycle notes
├── mkplan.bash             daemon-owned, deployed here
├── _planlib.inc.bash       daemon-owned, deployed here
├── .gitattributes          index, Completed index and niggles ledgers: merge=union
├── NNNNN-name/             PLAN.md, supporting docs, JOURNAL/
└── Completed/              archived plans + Completed/README.md
```

`.gitattributes` carries `/README.md`, `/Completed/README.md` and `/*-niggles-ledger-*/PLAN.md`, each `merge=union` (T10a confirmed with `git check-attr`). Keeping the root identical to `CLAUDE/Plan/` means plan QA, `find-plan`, `plan_links` and every relative link inside a plan read the same tree whether it is a directory (tree mode) or the mount (meta mode). Release notes stay in the code tree (`CLAUDE/UPGRADES/UNRELEASED/`): they ship with the code they describe.

## Mount

This section describes the whole-directory mount of `storage: meta_branch`. In `storage: hybrid` the same per-checkout relative links, `post-checkout` hook and `plans mount` rules apply to each new plan folder inside a tracked `CLAUDE/Plan` instead (see [Lossless dogfood](#lossless-dogfood-hybrid-storage)).

| Checkout                                        | `CLAUDE/Plan` is                                 | Trial    |
| ----------------------------------------------- | ------------------------------------------------ | -------- |
| Main checkout                                   | relative symlink `../untracked/plan-meta`        | T11a     |
| Linked worktree at `untracked/worktrees/<name>` | relative symlink `../../../plan-meta`            | T11c     |
| Linked worktree anywhere else                   | relative symlink computed from its own `CLAUDE/` | T11c     |
| Fresh clone                                     | absent until mounted                             | T5i, T16 |

- **Relative, computed per checkout.** `plans mount` computes the link from the checkout's own `CLAUDE/` to the meta worktree (`os.path.relpath`; the trial used `realpath --relative-to`). The first design used an absolute link for linked worktrees, because the main checkout's link text (`../untracked/plan-meta`) resolves inside a linked worktree (T5h); a link computed from the worktree's own position avoids that (T11c).
- **Moving the clone.** Every relative link still resolves after `mv` (T12). Git's own linked-worktree records are absolute and break; `git worktree repair <path>...`, naming each linked worktree, fixes them, and the bare form does not (T12). `plans mount` runs that repair when it finds the meta worktree's git broken. Git 2.47 has no relative worktree option.
- **One meta worktree per clone.** Git refuses a second checkout of `plans` (T5g), so every checkout of a clone shares the one at `untracked/plan-meta`.
- **Ignored, not tracked.** `.gitignore` carries `/CLAUDE/Plan`; `git status` stays clean in every checkout (T5b, T11a, T11c).
- **The code repo cannot stage a plan file through the link** ("beyond a symbolic link", T5c), and git run from inside the mount commits on `plans` (T5d). A merge of a pre-migration branch can still bring plan files back (T15b): see [Branches open at migration](#branches-open-at-migration).
- **`hooks-daemon plans mount`** (idempotent, needs no network to succeed): ensures the meta worktree (see [No remote, a new remote, offline](#no-remote-a-new-remote-offline)), repairs moved worktree records, creates this checkout's link, installs the git hooks, and reports what it did. Install and upgrade call it, worktree seeding and `worktree_create_handler` call it for every new linked worktree, and `plan_workflow_asset_checker` calls it at SessionStart when the link is missing.
- **The `post-checkout` hook** is a stand-in for the link step only: local (no fetch, no network), creates the link when `CLAUDE/Plan` is missing and the meta worktree exists, prints one line when the meta worktree is missing, and **always exits 0**. A failing `post-checkout` makes `git worktree add` return 1 although the worktree was created (T11d), and `worktree_create_handler.py` reports a non-zero status as a failed creation; with the meta worktree missing the hook exits 0 and `git worktree add` succeeds (T11e). It re-mounts after a checkout of a pre-migration commit (T11b) and mounts every new linked worktree (T11c). `git merge` and `git merge --abort` do not run it (T15c), so SessionStart repair stays the backstop.

## Read path

Reads go through the mount exactly as today. When the mount is missing (CI, a fresh clone before mounting) the read-only verbs (`find-plan`, `plan-state`, `release_slate`) fall back to `git show origin/plans:<path>` and `git ls-tree`, which need only the fetched branch (T2f, T2g). When `origin/plans` does not exist either they report "no plans branch" rather than an empty tree.

## Write path

1. An agent writes plan files through `CLAUDE/Plan/...` with Write/Edit as today.
2. The daemon treats that write as a plan write: `ProjectLayout.is_plan_path()` also answers true for a path whose realpath is under the meta worktree (T6).
3. Two guards exempt the meta worktree: `subagent_worktree_write_guard`, because it is shared by design (T6); and `project_containment`, which denies a mounted write when the daemon's project root is a linked worktree, because the realpath is outside it (T11f; allowed when the root is the main checkout).
4. The agent commits with `hooks-daemon plans commit <paths> -m <message>` (or `mkplan.bash` / `mkplan.bash --journal`, which call it). The verb takes the plans lock, runs `git -C <meta worktree> add -- <paths>`, runs the commit gates' checks on the staged tree (next section), then `git commit -- <paths>`, and releases the lock (T14). On a gate failure it unstages the paths, commits nothing and prints the gate's reason.
5. `hooks-daemon plans push` takes the same lock, fetches, and **merges** `origin/plans` out of tree (T17): `git merge-tree --write-tree HEAD origin/plans` (the union driver resolves the index and ledgers, T9, T10a, T17b), the commit gates' checks on the resulting tree, `git commit-tree <tree> -p HEAD -p origin/plans`, then `git merge --ff-only <merge commit>` in the meta worktree. It then pushes, and retries on rejection (T14); the outgoing commits are scanned for secrets and conflict markers first. It never rebases: a rebase rewrites unpushed plan commits, and a code commit already stamped with one of them then names a sha that never reaches the remote (T9).
   - **On conflict** (`merge-tree` exits 1, as when two clones change the same PLAN.md line, T17c) or a gate failure on the merge result (as with a cross-clone plan-number collision), nothing is committed: `HEAD`, the index and the worktree files are untouched, there is no `MERGE_HEAD`, and every seat in the clone can keep committing. The verb releases the lock and reports the conflicting paths or the gate's reason; resolving it is a normal plan edit followed by another `plans push`.
   - **An uncommitted edit** in the meta worktree that the merge would overwrite makes the fast-forward refuse, leaving `HEAD` and the edit as they were (T17e); an uncommitted edit to any other file is kept (T17d). The verb reports which.
   - **Git older than 2.38** has no `merge-tree --write-tree`. The verb then merges in a throwaway detached worktree under `<git common dir>/hooksdaemon-plans-merge/`, removes it after success or `git merge --abort`, and fast-forwards the meta worktree as above. Not trialled: Phase 2 trials it.

### Commit gates on plans commits

Commits made by the `plans` verbs run git as a subprocess, so the PreToolUse handlers that judge a Bash `git commit` never see them. Without a fix the plans branch would reach GitHub without the secret-word scan.

- **The verbs call each gate's check directly**, on the staged tree before `plans commit` and on the merge tree before `plans push` commits a merge: `sensitive_content` (added lines and the commit message), `conflict_marker_commit_gate`, `staged_lint_gate` and `plan_qa_commit_gate` (plan root at the branch root). Phase 2 exposes each gate's check as a function taking a repository, a tree or index and a message, used by both the handler and the verbs, so the two cannot drift. A failure denies the commit with the same reason text the handler would print. Not trialled: Phase 2 tests each gate through each verb.
- **Raw git in the meta worktree is denied.** A PreToolUse rule denies `git commit`, `git merge` and `git push` whose working directory or `-C` target resolves into the meta worktree (including through the `CLAUDE/Plan` mount, T5d), and names the verb to use instead. Read-only git there (`log`, `show`, `status`, `diff`) stays allowed. This also stops a raw commit skipping the plans lock.

## Concurrency

- **Within one clone** (seats and sub-agents sharing the meta worktree): without a lock, concurrent commits fail on `index.lock` and leave other writers' files staged or untracked (T7a, T14 unlocked: 5 of 6 failed). With commits and pushes all under one lock, 6 of 6 commits and both pushes succeeded with another clone pushing at the same time, and the worktree ended clean with no merge in progress (T14 locked).
- **The lock.** One `flock(2)` lock on `<git common dir>/hooksdaemon-plans.lock`, taken by the daemon verbs with Python's `fcntl.flock`, held by `plans commit` and `plans push` alike. The kernel releases it when the holder exits, so it never goes stale. `mkplan.bash` keeps its own exclusive-create lock (portable to macOS, which has no `flock(1)`) for number allocation only, releases it, and then calls `plans commit` and `plans push`, so the two locks are never nested. The exclusive-create lock itself was not re-trialled (T7b trialled `mkdir`); it is unchanged from today's `mkplan.bash`.
- **Across clones**: the second push is rejected (T7c, T9); the merge in `plans push` resolves appended rows in all three union files (T10a).
- **No re-sort (decided in Task 2.2).** Union keeps arrival order, not number order (T7d, T10a, T10c). An earlier draft re-sorted the index after each merge. It was dropped: no plan QA check enforces row order, and index sections are ordered by hand (the code-tree index's "Next" section is a priority order), which a number sort would destroy. Identical rows added on both sides merge as one change (T10c, T10d); rows that differ but share a number are caught by `row-folder-bijection` and `no-new-collisions`.
- **Niggle numbers.** Two clones that append a niggle at the same time pick the same number, and union keeps both lines (T10a). The plan QA check `niggle-number-unique` (per ledger, across its index rows in `PLAN.md` and `STATUS-INDEX.md` and its `### N<n> —` write-up headings, a `reopened` heading excepted) blocks a commit that adds the duplicate and reports one already present. `plans push` does not run plan QA on the merge tree: a duplicate that arrives by merge is reported by the sweep and on the next commit to that ledger. Open for Task 2.5 to decide whether the push should run it.
- **Plan numbers across clones**: `mkplan.bash` scans `origin/plans` instead of code branches before taking its lock and pushes at once; the existing collision check in plan QA catches the rest.
- **Journals** do not contend: each entry is its own file with a unique name.
- **Stop**: the stop guards add one check, uncommitted or unpushed work in the meta worktree, which no longer shows as a dirty code worktree (T5c).

## No remote, a new remote, offline

- **Origin exists, no `plans` yet.** `git ls-remote --exit-code --heads origin plans` returns 2, which tells "no such branch" apart from a network failure (T16a). `plans mount` then creates the orphan branch with `git commit-tree` on the empty tree and `git update-ref refs/heads/plans <sha> ""` (the empty old value refuses to overwrite a branch that appeared meanwhile), then `git worktree add untracked/plan-meta plans` (T17a); the first `plans push` publishes it with `-u` (T16a). This avoids `git worktree add --orphan`, which needs git 2.42 or later, so meta mode has no minimum git version for this step.
- **One root, then a seed upgrade.** The root commit is the v3.79.0 seed: the index with an empty table, and three union-merge lines. It has a fixed identity, date and message, so every clone creates the same root. On top of it, `plans mount` makes one upgrade commit with the same fixed identity. That commit removes the empty table and adds `Completed/README.md` and the niggles-ledger union lines. Two clones that upgrade the same history apart therefore make the same commit, and a branch first made by v3.79.0 is upgraded in place. `mount` never rewrites a table that already holds rows or a seed file with uncommitted edits; it reports `manual` on stderr instead.
- **Origin has `plans`.** `git fetch origin plans` and `git worktree add untracked/plan-meta plans` give a local `plans` tracking `origin/plans` (T16b).
- **No remote at all.** Everything works locally (T16c). The push-reachability check has nothing to compare with and warns once; it never denies.
- **Offline.** `git fetch` fails, the local `plans` and the mount are unaffected (T16d). `plans mount` uses the local branch and says the fetch failed; `plans push` fails with the git error and the stop guard reports unpushed plan commits. The push-reachability check on a code push warns rather than denies when the remote cannot be reached, since the code push will fail for the same reason.

## Link mechanism

| Mechanism                | Merge                                         | Rebase                                                     | Cherry-pick                              | Squash                               | Push and fetch                               | Parallel branches                                        |
| ------------------------ | --------------------------------------------- | ---------------------------------------------------------- | ---------------------------------------- | ------------------------------------ | -------------------------------------------- | -------------------------------------------------------- |
| Trailer                  | kept (T2b)                                    | kept (T2c)                                                 | kept (T2d)                               | text kept, no longer a trailer (T2e) | travels with the commit (T2f)                | no interaction                                           |
| Notes `refs/notes/plans` | kept on the old sha                           | lost unless every clone sets `notes.rewriteRef` (T3a, T3b) | lost, even with `notes.rewriteRef` (T3c) | lost (T3d)                           | needs explicit refspecs both ways (T3e, T3f) | concurrent pushes rejected, need `git notes merge` (T3g) |
| Gitlink pin              | conflicts when both sides moved the pin (T4a) | conflicts (T4b)                                            | not trialled                             | not trialled                         | travels, leaves an empty directory (T4c)     | every merge of two plan-active branches conflicts        |

**Chosen: the trailer.** It is the only mechanism that survives every history operation this repository allows with no per-clone configuration, and it costs nothing at merge time.

- **Stamping.** The `commit-msg` hook appends `Plan-Number` (from a branch named `plan-NNNNN-*`) and `Plan-Commit` (local `refs/heads/plans`). The keys must not be prefixes of one another (T2g, T2h). The hook runs `hooks-daemon plans stamp "$1" --if-enabled`, which does nothing in a repository whose config is not `storage: hybrid`, because a shared hooks directory can serve other repositories (T13d). A `--trailer` with `--if-exists replace` makes a restamp (amend, a rebase that reruns the hook) replace the old values instead of adding a second pair.
- **Stale `Plan-Commit`.** Plan commits are explicit (owner question 4), so a code commit can be stamped before the matching plan edit is committed, and `plan-state` would then show the older plan state. The `commit-msg` hook checks `git -C <meta worktree> status --porcelain -- <branch's plan folder>` and, when the folder has uncommitted changes, prints a warning naming `plans commit`. It never blocks: the code commit goes ahead with the current `Plan-Commit`. On a branch that names no plan it checks nothing. Tested in Task 2.4 (`tests/unit/test_plans_link.py`).
- **Where the hook goes.** `plans mount` installs into `git rev-parse --git-path hooks`, which honours `core.hooksPath` (T13b); a hook in `.git/hooks` is skipped once `core.hooksPath` is set (T13b).
  - This clone's own hooks directory: an existing hook is moved to `commit-msg.local` and the daemon's hook runs it first, propagating its status (T13a, T13d). If a `commit-msg.local` already exists, `plans mount` reports `manual`: merge or remove it.
  - Any other hooks directory (a tracked `.githooks/` inside the work tree, or a shared or global `core.hooksPath` outside it): `plans mount` never writes there. Chaining inside the work tree dirties the code tree in every branch (T13c), and a shared directory serves other repositories. It reports `manual` and prints a launcher snippet (it runs `hooks-daemon plans stamp "$1" --if-enabled --project-root "$ROOT"` through the checkout's launcher) for the project to add to its own hook. Until it does, code commits go unstamped; `plans mount` says so on stderr, even under `--quiet`, so every `mkplan.bash` run (which mounts quietly) shows it.
  - The same rules apply to `post-checkout`.
- **Branches that name no plan.** `Plan-Number` is omitted; `Plan-Commit` is still stamped, since the plans state at commit time is useful whatever the branch. Owner question 8 decides whether a missing `Plan-Number` is enforced.
- **Reachability.** A `Plan-Commit` sha is readable in another clone only once `plans` has been pushed (T2f), and stays readable because `plans push` merges instead of rebasing (T9). The daemon's existing git `pre-push` hook (Plan 00655) runs `plans push` first when any pushed commit names a `Plan-Commit` that is not an ancestor of `<remote>/plans`. It lives in the git hook rather than a PreToolUse check so that it covers every push, not only one an agent types. It never refuses the code push: with no remote it does nothing, and a failed `plans push` prints one warning line and the code push goes ahead. It is not a gate, so it adds no coordinator-level control. `plans` is never rewritten: force pushes are denied locally by `destructive_git`; owner question 7 asks for a server-side rule too.
- **Squash.** This repository already denies squash merges (`ancestry_preserving_merge`). In a repository that allows them, the line survives as text (T2e); the reader falls back to matching a `Plan-Commit:` line in the body. GitHub's own squash message format is not trialled.
- **Reading back.** `hooks-daemon plans state <code-commit> [NNNNN]` reads the two trailers (finding the folder at the top level, in `Completed/` or in `Cancelled/`) and prints `git show <Plan-Commit>:<NNNNN-folder>/PLAN.md` (T2g, T9 merge), plus the plans commits between this code commit's `Plan-Commit` and its parent's. `git log --format='%h %(trailers:key=Plan-Number,valueonly,separator=)'` lists a branch's plan numbers with no daemon at all (T2h).
- **Rejected.** Notes: lost on rebase without per-clone config, lost on cherry-pick and squash, invisible to a plain clone, and a second shared ref that races (T3a to T3g). Gitlink: two branches that both touched plans conflict at every merge and rebase (T4a, T4b).

## CI side-step

The owner's goal: plan, journal and docs-only commits never trigger code CI.

1. **Plans commits never reach a code branch.** They are made on `plans` (T5d), the code repository cannot stage a plan file through the link (T5c), and the plan-path gate below stops a merge from bringing them back (T15b).

2. **Nothing triggers on `plans`.** Checked against every workflow:

   - `qa.yml`: `push` and `pull_request` on `[main]`, plus `schedule` (which runs on the default branch only) and `workflow_dispatch`;
   - `release-gate.yml`: `pull_request` on `[main]`;
   - `release-assets.yml`: `v*` tags;
   - `test-shards.yml`: `workflow_call` only, so it runs only when `qa.yml` calls it.

   A push to `plans` matches none of them. GitHub also takes a push's workflow definitions from the pushed commit's own tree, and `plans` carries no `.github/`. This is GitHub's documented behaviour, not trialled locally; Phase 2 confirms it by pushing `plans` and checking that `gh run list --branch plans` is empty.

3. **`plans` is never pulled into a code PR.** It shares no history with `main` (T1).

4. **Code CI stops reading plans.** `plan_qa` leaves `qa.yml`'s docs tier and `release-gate.yml`; the tests that read the repository's own plan tree move to plan QA on the `plans` side; the changed-tests map drops its `CLAUDE/Plan/**` entries. Plan QA runs at commit time in the meta worktree through `plan_qa_commit_gate`'s check, called by the `plans` verbs (owner question 3).

5. **What this does not cover.** Agent and human docs (`CLAUDE/*.md`, `docs/`) stay in the code tree and still run the docs tier, which is narrowed rather than skipped on purpose because tests read those docs (owner question 2).

### CI during the dogfood (Phase 2)

Superseded by the owner's lossless ruling: in Phase 2 nothing moves, 00649 included, and new plans never had a row in the `main` index (see [Lossless dogfood](#lossless-dogfood-hybrid-storage)). The reasoning below applies if a later phase moves a single existing plan, written for the earlier proposal of moving 00649.

A fresh CI checkout has no mount, so if the code-tree `CLAUDE/Plan/README.md` kept 00649's row, `row_folder_bijection` and the tests that read the index would fail on a row with no folder. **Chosen: the row moves with the folder.** The same code commit that drops `CLAUDE/Plan/00649-*` from the index removes its row from the code-tree `README.md`; `plans` carries its own `README.md` holding that row. Code-side plan QA then sees a consistent tree with no 00649 at all, and needs no change before the dogfood. Rejected: teaching code-side plan QA to skip mounted folders, which needs a daemon change shipped before the dogfood can start and hides a real row/folder mismatch elsewhere. `docs_qa` link checks are unaffected: only the code-tree index links into 00649. The dogfood's own number allocation keeps working because the per-clone counter is already past 00649.

## Alternatives

**Keep plans in the tree and filter CI by path** (rejected). Add `paths-ignore: ['CLAUDE/Plan/**']` to the `push` and `pull_request` triggers of `qa.yml` and `release-gate.yml`, or filter in `scripts/ci/classify_changes.py`. It is much smaller. It was rejected for two reasons:

1. A required check that is skipped by a path filter never reports, and GitHub then blocks the plan-only pull request unless a stub job reports success under the same name. The stub is a second workflow to keep in step with the first.
2. It addresses only the CI cost. PLAN.md gives the main problem as plans, journals and ledger numbers drifting between branches and clashing at merge, so that the same plan reads differently on different branches. Path filters change nothing about that; one branch for all plans does.

## One config source: the main checkout

The storage decision, the plan directory and the meta worktree belong to the clone, not to whichever branch a linked worktree has checked out. Every reader of `plan_workflow` (`mkplan.bash`, the `plans` verbs, plan numbering, `find-plan`, the pre-push guard, the SessionStart advisory, the branch sweeps) reads the MAIN checkout's working-tree config (`main_checkout_of`, a path read of the common git directory).

- A linked worktree or sub-agent worktree resolves to the main checkout, even on a branch forked before the switch.
- A bare clone, a separate git directory or a submodule falls back to the checkout itself; outside git it is the directory.
- A missing config means tree; an unreadable or invalid `plan_workflow` block is a `PlansError` naming the cause.
- Consequence: a main checkout parked on a feature branch, or not yet pulled, stays in tree mode for every worktree of the clone, so plans made there land in the tree. The SessionStart advisory says so when a worktree's config says hybrid and the main checkout's says tree. After the switch merges, pull main in the main checkout first.

## Tree mode stays unchanged

Every behaviour in this design switches on `plan_workflow.storage` being `hybrid` or `meta_branch`: the realpath mapping in `ProjectLayout`, the two guard exemptions, the second allowed root in `contained_authored_path`, `is_meta_worktree()`, the raw-git deny in the meta worktree, the plans lock and verbs, the git hooks (and the hooks themselves no-op without it, T13d), the push-reachability check, the stop-guard meta check, the plan-path gate, and the branch-pool exemption for `plans`. Phase 2 (Task 2.2) adds a tree-mode regression test beside each changed path, asserting today's verdicts with `storage: tree` (the default): a real `CLAUDE/Plan/` directory, no `plans` branch, no hooks installed.

## Tooling changes

Sized from INVENTORY.md. Most handler rows are one change, applied once: plan-path recognition through `ProjectLayout`. The new pieces are:

- config: `plan_workflow.storage` (`tree` default, `hybrid`, `meta_branch`), `meta_branch` (`plans`), `meta_worktree` (`untracked/plan-meta`);
- verbs: `plans mount`, `plans commit`, `plans push` (merge, retry), `plans index-add` (the new plan's row, for `mkplan.bash`), `plans carry <branch>` (T15c), `plans stamp <msg-file>`, `plan-state`;
- git hooks: `commit-msg` (trailers), `post-checkout` (local re-mount, exits 0);
- handler changes: meta-worktree exemption in `subagent_worktree_write_guard` and `project_containment`; realpath mapping in `ProjectLayout`; a plan-path gate (below); stop-guard meta check; push-reachability check; `worktree_create_handler` mounting new worktrees; the meta branch treated as permanent by the branch pools, sweeps and reaping;
- commit gates: `sensitive_content`, `conflict_marker_commit_gate`, `staged_lint_gate` and `plan_qa_commit_gate` each expose their check as a function the `plans` verbs call (see [Commit gates on plans commits](#commit-gates-on-plans-commits)); a new rule denies raw `git commit`, `git merge` and `git push` in the meta worktree;
- `is_meta_worktree(path)` in `utils/git_repo.py`: true for the configured meta worktree in meta mode, or for any worktree whose branch is the configured meta branch. Every module that lists worktrees and may reap, evacuate, sweep, judge stale or offer one for removal skips a worktree for which it is true; INVENTORY.md lists them one row each. Tree mode: always false;
- `utils/authored_paths.py` `contained_authored_path`: in meta mode the meta worktree is a second allowed root, so a mounted plan path that resolves outside the checkout (from every linked worktree, since the meta worktree sits under the main checkout, the same shape as T11f) is still read by plan QA and docs QA rather than silently skipped. Tested from a linked-worktree fixture, beside a tree-mode test that keeps today's containment;
- `commit-msg` hook: the stale `Plan-Commit` warning (see [Link mechanism](#link-mechanism));
- plan QA: niggle-number uniqueness (T10a);
- `mkplan.bash`: remote scan of `origin/plans`, commit and push through the verbs after releasing its numbering lock.

## Migration

### Branches open at migration

A branch cut before the migration commit still tracks `CLAUDE/Plan/**`. Merging it into `main` afterwards gives modify/delete conflicts on the plans it edited, stages its new plan files as added, and replaces the mount link with a real directory holding the branch's copies, where any further plan edit lands in the code tree (T15b).

- **Gate.** With `storage: meta_branch`, a PreToolUse gate denies a code-repo `git commit` or `git merge` whose result would track any path under the plan directory. Detection is `git diff --name-only $(git merge-base main <branch>) <branch> -- CLAUDE/Plan` before a merge (T15a), and the staged tree at commit time. The deny names `plans carry <branch>`.
- **`plans carry <branch>`.** Applies the branch's plan diff since its merge base onto `plans` (`git apply -p3 --index`, falling back to `-3`), commits it there through the gated `plans commit` path under the plans lock, then commits `git rm -r --cached CLAUDE/Plan` on the branch; the branch then merges into `main` with no plan files and the link intact (T15c).
- **At migration.** The migration step lists every local and remote branch not merged into `main` that touched `CLAUDE/Plan/**` since its merge base, and runs `plans carry` on each, or reports them for the owner (owner question 6).

### This repository

Owner ruling 2026-12-08 11:44Z: lossless. Nothing is deleted from `CLAUDE/Plan` on `main`.

1. **Hybrid dogfood (Phase 2).** Set `storage: hybrid`, run `plans mount` (creates `plans` with an empty `README.md` index and the meta worktree), add the one pointer line to `CLAUDE/Plan/README.md` on `main`, and push `plans`. From then on every new plan is created on `plans` (see [Lossless dogfood](#lossless-dogfood-hybrid-storage)); every existing plan, 00649 included, stays in the tree. No branch needs carrying.
2. **Full migration (Phase 3, deferred; needs the owner's go-ahead), in one code commit.** Only once the hybrid dogfood has run and the owner asks for it. Carry open branches first (above). `git subtree split --prefix=CLAUDE/Plan -b plans-split` keeps each plan's history (T5a); merging it into `plans` with `--allow-unrelated-histories` joins the hybrid history (T8b). The hybrid `README.md` and the split's both hold an index; the join merges them (union) and re-sorts. Then one code commit: `git rm -r --cached CLAUDE/Plan`, add `/CLAUDE/Plan` to `.gitignore`, and `plans mount` (T5b, T11a). Plan numbers are folder names and the counter is git config, so numbering is unbroken.
3. Push `plans`, then the code commit; every other clone and worktree runs `plans mount`, and the `post-checkout` hook mounts linked worktrees created afterwards (T11c).

### Other repositories that install the daemon

Opt-in through an upgrade step (Phase 3.2): `plan_workflow.storage: meta_branch` plus `hooks-daemon plans migrate`, which runs the open-branch listing and step 2 above and installs the hooks by the rules in [Link mechanism](#link-mechanism). Tree mode stays the default and keeps working unchanged.

## Rollback

- **During the hybrid dogfood**, nothing was removed from the tree, so rollback is copying each new plan folder from the meta worktree into `CLAUDE/Plan` (replacing its link), appending its index row to the `main` index, dropping its `info/exclude` line, committing on `main`, and setting `storage: tree`; `plans` can stay as an archive. Not trialled: Phase 2 trials it once the first hybrid plan exists.
- **After it**, `git -C untracked/plan-meta archive plans | tar -x -C CLAUDE/Plan` restores the files at their latest state (not trialled: trial it before Phase 3 starts); remove `/CLAUDE/Plan` from `.gitignore`, commit, and set `storage: tree`. Code commits keep their trailers; `plan-state` still reads them while `plans` exists. Checkouts of pre-migration commits keep working throughout (T5e, T11b).

## Review findings and their fixes

| #   | Finding                                          | Fix                                                                                                                          | Trial           |
| --- | ------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------- | --------------- |
| 1   | Rebasing `plans` breaks the link                 | `plans push` merges, never rebases                                                                                           | T9              |
| 2   | Unsupported claims                               | Union on all three file kinds; re-sort; `post-checkout` re-mount; move; hook chaining and `core.hooksPath`; the `flock` lock | T10 to T14      |
| 3   | Branches open at migration                       | Plan-path gate, `plans carry`, migration lists open branches                                                                 | T15             |
| 4   | CI during the dogfood                            | The index row moves with the folder                                                                                          | design          |
| 5   | Concurrent pushes in one clone                   | `plans push` takes the same lock as `plans commit`                                                                           | T14             |
| 6   | Links in linked worktrees; `project_containment` | Relative link per checkout; meta-worktree exemption in `project_containment`                                                 | T11c, T11f, T12 |
| 7   | Offline commits, no remote, no `origin/plans`    | Create the orphan branch; warn, never deny, without a remote                                                                 | T16             |
| 8   | `post-checkout` can fail worktree creation       | Local only, always exits 0                                                                                                   | T11d, T11e      |
| 9   | Clients that do not opt in                       | Everything behind `storage: meta_branch`; tree-mode regression tests in Task 2.2                                             | design          |
| 10  | Inventory gaps                                   | Rows added to INVENTORY.md                                                                                                   | inventory       |
| 11  | CI list incomplete                               | `test-shards.yml` and the `schedule` trigger listed                                                                          | design          |
| 12  | Simpler alternative                              | Recorded under Alternatives, with why it was rejected                                                                        | design          |
| 13  | Missing owner questions                          | Questions 6, 7 and 8 below                                                                                                   | design          |
| 14  | Round 3, HIGH: verb commits skip commit gates    | Verbs call the four gates' checks directly; raw `git commit`/`merge`/`push` in the meta worktree denied                      | Phase 2 TODO    |
| 15  | Round 3, HIGH: failed merge strands the worktree | Out-of-tree merge (`merge-tree --write-tree`, `commit-tree`, `merge --ff-only`); on conflict nothing changes, verb reports   | T17b to T17e    |
| 16  | Round 3: plan QA skips in linked worktrees       | Meta worktree a second allowed root in `contained_authored_path`; linked-worktree fixture test                               | Phase 2 TODO    |
| 17  | Round 3: worktree tooling may reap meta worktree | One `is_meta_worktree()` in `utils/git_repo.py`, used by every worktree-listing module that acts; one inventory row each     | inventory       |
| 18  | Round 3: `worktree add --orphan` needs git 2.42  | Orphan branch by `commit-tree` on the empty tree plus `update-ref`; no minimum git version for it                            | T17a            |
| 19  | Round 3, LOW: stale `Plan-Commit`                | `commit-msg` hook warns, never blocks, when the branch's plan folder has uncommitted changes                                 | Phase 2 TODO    |

## Owner questions

Each has a recommended answer; the owner's ruling is recorded in this plan.

**Ruling (2026-12-08).** About this plan the owner said "YES get it done" (teamchat, hooks-daemon questions room). Under that instruction questions 1 to 6 and 8 are settled as their recommended answers below; the owner may overrule any of them. Question 7 stays open: a GitHub server-side rule on `plans` is a repository-admin step only the owner can take. Round-3 findings 5 and 6 were engineering calls made by the coordinator (orphan branch by `commit-tree`; a warning, never a block, for a stale `Plan-Commit`), so they add no owner question.

**Ruling (2026-12-08 11:44Z), quoted in [Lossless dogfood](#lossless-dogfood-hybrid-storage).** Get it running and dogfooded in this repository as soon as possible, losslessly: existing plans stay on `main`, new plans go on `plans`. This turns Phase 2 into the hybrid build and defers the move of existing plans. Question 6 (branches open at migration) therefore does not arise until a Phase 3 migration.

1. **Names.** `plans` for the branch and `untracked/plan-meta` for its worktree? Recommended: yes; both are short, and `untracked/` is already ignored and never swept for known roots.
2. **Docs scope.** Move only plans, journals and niggles ledgers, keeping `CLAUDE/*.md` and `docs/` in code? Recommended: yes; those docs ship with the code and tests read them, so moving them would break the tests the docs tier exists for.
3. **Plan QA in CI.** Commit-time plan QA in the meta worktree only, or also a workflow on `plans`? Recommended: commit time only for now; a `plans` workflow can be added later without changing the design, and it would run only for plan pushes.
4. **When plans are committed.** Explicit `plans commit`, with the stop guard flagging uncommitted plan work, or an automatic commit after every plan write? Recommended: explicit; automatic commits multiply commits with no message and race the lock on every write.
5. **Who pushes `plans`.** Any seat as needed, or only the coordinator? Recommended: any seat; the lock and merge-and-retry make it safe (T14), and a code push needs its plan commits pushed first.
6. **Branches open at migration.** Carry their plan edits onto `plans` automatically with `plans carry`, or list them for the owner to decide one by one? Recommended: list them, then carry each with the owner's approval; the carry is mechanical (T15c), but a stale branch may hold plan edits nobody wants.
7. **Server-side protection for `plans`.** Add a GitHub rule denying force pushes and deletion on `plans`? Recommended: yes; today only the local `destructive_git` handler prevents a rewrite, and every `Plan-Commit` trailer depends on `plans` never being rewritten. **Open**: a repository-admin step for the owner.
8. **`Plan-Number` on code commits.** Enforced or advisory, and what goes on a branch that names no plan? Recommended: advisory, with `Plan-Number` omitted and `Plan-Commit` still stamped on such branches; enforcing it would block release, dependency and hotfix branches that have no plan.
