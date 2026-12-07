# Plan 00649 trials: link mechanisms and the `CLAUDE/Plan` mount

Tasks 1.2 and 1.3. Every trial ran in throwaway repositories under `/workspace/untracked/scratch/s-20261125T122917Z-897a829a/p649-trials/` (`t1/`, `t5/`, `t7/`), with git 2.47.3, `GIT_CONFIG_GLOBAL=/dev/null` and a fixed trial identity. Remotes are local bare repositories (`remote.git`). Each entry gives the commands that matter and the observed outcome; the full scripts ran under `set -euo pipefail` with `set -x`, so every command is in the run log.

What was not trialled and why: GitHub's own squash-merge message and GitHub Actions trigger rules cannot be run in a local repository. DESIGN.md marks the claims that rest on them as to be confirmed in Phase 2.

## T1: orphan meta branch beside code

```bash
git init -q --bare remote.git; git init -q -b main code; cd code
# commit app.py on main, push
git worktree add -q --orphan -b meta ../meta
# in ../meta: commit 00001-first/PLAN.md (meta1), then tick a task (meta2); push meta
git merge-base "$meta1" main
```

Outcome: `git merge-base` finds nothing. The meta branch shares no history with `main`, so it can never be merged into code by accident through a common ancestor, and `git worktree add --orphan` creates it in one step.

## T2: commit trailer `Plan-Commit: <meta sha>`

**T2a, stamp.** A `commit-msg` hook runs `git interpret-trailers --in-place --if-exists replace --trailer "Plan-Commit: $(git rev-parse refs/heads/meta)" "$1"`. A plain `git commit -am 'feature: step 1'` on branch `feature` carried `Plan-Commit: <meta2>`. Outcome: stamped.

The hook was then disabled (`core.hooksPath=/dev/null`) and `main` moved on, so every operation below shows what git itself carries.

**T2b, merge.** `git merge --no-ff main` into a copy of `feature`. Outcome: the original commit object is unchanged in history, trailer intact.

**T2c, rebase.** `git rebase main` on a copy of `feature`. Outcome: new sha, trailer carried (`%(trailers:key=Plan-Commit,valueonly)` equals meta2).

**T2d, cherry-pick.** `git cherry-pick <feature commit>` onto `main`. Outcome: trailer carried.

**T2e, squash.** `git merge --squash feature; git commit --no-edit`. Outcome: the squash message is `Squashed commit of the following:` followed by each commit's message indented four spaces. The `Plan-Commit:` line is present as text, but `%(trailers:...)` returns nothing: it is no longer a trailer. A squash keeps the text and loses the structure.

**T2f, push and fetch.** `git push origin feature`, then `git clone` the remote. Outcome: the clone reads the trailer on `origin/feature`, and `git cat-file -t <meta2>` answers `commit` because meta was pushed. A trailer needs no extra refspec; the commit it names is only readable where the meta branch has been pushed.

**T2g, hook in the common hooks dir, commit from a linked worktree.** Hook written to `.git/hooks/commit-msg` (`core.hooksPath` unset); `git worktree add -b plan-00007-demo ../wt-demo main`; commit there. Outcome: the hook ran for the linked worktree's commit and stamped `Plan-Commit`. `git show <Plan-Commit sha>:00001-first/PLAN.md` printed the plan as it stood at that meta commit, from the code checkout.

Same trial, second finding: the hook also added `--trailer "Plan: 00007"`, and the commit came out with only `Plan-Commit`. `--if-exists replace` matched the key `Plan` against `Plan-Commit` and replaced one with the other: trailer keys are matched by prefix.

**T2h, non-prefix keys.** Same hook with keys `Plan-Number` and `Plan-Commit`. Outcome: both present; `git log --format='%h %(trailers:key=Plan-Number,valueonly,separator=)' main..HEAD` lists each code commit's plan number.

## T3: git notes on `refs/notes/plans`

**Setup.** `git notes --ref=plans add -m "Plan-Commit: <meta2>" <feature commit>`; `git log --notes=plans` shows it.

**T3a, rebase without config.** `git rebase --force-rebase main`. Outcome: `git notes --ref=plans show HEAD` fails, `no note found`. The note stays on the old sha.

**T3b, rebase with `notes.rewriteRef=refs/notes/plans`.** Outcome: note copied to the rebased commit. Every clone needs the config.

**T3c, cherry-pick.** Plain `git cherry-pick`, and again with `-c notes.rewriteRef=refs/notes/plans`. Outcome: no note on the new commit in either case (run `t1b`). An earlier run appeared to copy the note; that was the rebased commit of T3b and the cherry-pick producing the identical sha within the same second, not a copy.

**T3d, squash.** Outcome: the squash commit has no note.

**T3e, plain push and clone.** Outcome: the clone has no `refs/notes/plans`; `git notes show` fails.

**T3f, explicit refspecs.** `git push origin refs/notes/plans` and `git fetch origin 'refs/notes/plans:refs/notes/plans'`. Outcome: the clone reads the note.

**T3g, two writers.** Two clones each add a note and push `refs/notes/plans`. Outcome: the second push is rejected (fetch first); recovery needs a fetch into a side ref and `git notes merge`.

## T4: gitlink pin (`160000` tree entry naming a meta commit)

**Setup.** `git update-index --add --cacheinfo "160000,<meta1>,.plan-pin"`, commit on branch `gitlink-a`; the same with `<meta2>` on `gitlink-b`.

**T4a, merge.** `git merge gitlink-b` into `gitlink-a`. Outcome: `CONFLICT (submodule): Merge conflict in .plan-pin` (`Failed to merge submodule .plan-pin (not checked out)`).

**T4b, rebase.** `git rebase gitlink-a` from `gitlink-b`. Outcome: the same conflict.

**T4c, push and clone.** Outcome: the gitlink travels with the code commit (`git ls-tree origin/gitlink-a .plan-pin` shows `160000 commit <meta1>`), the clone's checkout shows an empty `.plan-pin/` directory, and `git status` is clean with no `.gitmodules`.

**T4d, fsck.** Outcome: `git fsck` in the clone reports no error (a dangling commit, from the run's earlier operations, and the unborn default HEAD only).

## T5: the `CLAUDE/Plan` symlink mount

Repository `t5/code` with `.gitignore` = `untracked/`, a tracked `CLAUDE/Plan/00001-old/PLAN.md` and `src/app.py`.

**T5a, history-keeping split.** `git subtree split --prefix=CLAUDE/Plan -b meta`. Outcome: a `meta` branch whose root holds `00001-old/PLAN.md`, one commit per commit that touched the plan tree.

**T5b, migration commit and mount.** `git rm -r --cached CLAUDE/Plan`; `.gitignore` gains `/CLAUDE/Plan`; commit. `git worktree add untracked/plans meta`; `ln -s ../untracked/plans CLAUDE/Plan`. Outcome: `git status --short` shows nothing from the mount (`--ignored` lists `CLAUDE/` and `untracked/`).

**T5c, staging through the mount.** Edit `CLAUDE/Plan/00001-old/PLAN.md`, then `git add CLAUDE/Plan/00001-old/PLAN.md` in the code repo. Outcome: `fatal: pathspec ... is beyond a symbolic link`. The code repo cannot commit a plan file by accident, and `git status` in the code repo does not show the edit.

**T5d, committing through the mount.** `git -C CLAUDE/Plan rev-parse --show-toplevel --abbrev-ref HEAD` answers the meta worktree and `meta`; `git -C CLAUDE/Plan commit -am ...` commits on meta. Outcome: anything that runs git from the plan directory lands on the meta branch with no code change.

**T5e, checking out a pre-migration commit.** `git switch --detach <pre-migration commit>` with the mount present. Outcome: git replaced the ignored symlink with a real `CLAUDE/Plan/` directory from that commit; the meta worktree was untouched (`git -C untracked/plans status` clean, HEAD unchanged). Switching back to `main` removed `CLAUDE/` entirely. The mount does not survive a checkout across the migration commit and must be re-created (post-checkout hook or SessionStart repair); no plan data is lost.

**T5f, a new linked worktree.** `git worktree add -b feat untracked/worktrees/feat main`. Outcome: no `CLAUDE/Plan` in it. An ignored mount exists per checkout and has to be created in each.

**T5g, a second meta checkout.** `git worktree add untracked/worktrees/meta2 meta`. Outcome: `fatal: 'meta' is already used by worktree at .../untracked/plans`. One meta worktree per clone, shared by every checkout.

**T5h, mount from a linked worktree.** `ln -s <absolute path of untracked/plans> untracked/worktrees/feat/CLAUDE/Plan`. Outcome: the plan reads through it; `git -C .../feat/CLAUDE/Plan rev-parse` answers the meta worktree on `meta`; `git -C .../feat status` is clean. A relative link of the main tree's form (`../untracked/plans`) would resolve inside the linked worktree, where there is no meta checkout, so linked worktrees need the absolute form.

**T5i, fresh clone.** Outcome: no `CLAUDE/Plan` after `git clone` + `git switch main`.

**T5j, mounting a fresh clone.** `git worktree add untracked/plans meta`; `mkdir -p CLAUDE`; `ln -s ../untracked/plans CLAUDE/Plan`. Outcome: plans readable, `git status` clean.

## T6: what the daemon's path helpers see through the mount

Run with this repository's `src/` against `t5/code`: `utils.git_checkouts.enclosing_checkout()` and `ProjectLayout.built_in_default().is_plan_path()`.

| Path                                                          | `enclosing_checkout` root                | raw relative path, `is_plan_path`     | resolved relative path, `is_plan_path`     |
| ------------------------------------------------------------- | ---------------------------------------- | ------------------------------------- | ------------------------------------------ |
| `code/CLAUDE/Plan/00001-old/PLAN.md`                          | `code/untracked/plans` (linked)          | `CLAUDE/Plan/00001-old/PLAN.md`, True | `untracked/plans/00001-old/PLAN.md`, False |
| `code/untracked/worktrees/feat/CLAUDE/Plan/00001-old/PLAN.md` | `code/untracked/plans` (linked)          | `CLAUDE/Plan/00001-old/PLAN.md`, True | `../../plans/00001-old/PLAN.md`, False     |
| `code/untracked/worktrees/feat/src/app.py`                    | `code/untracked/worktrees/feat` (linked) | `src/app.py`, False                   | `src/app.py`, False                        |

Outcome: a plan write through the mount belongs, by git's own markers, to the meta worktree, a checkout other than the writer's. `subagent_worktree_write_guard` therefore denies it for a sub-agent bound to a code worktree, and any handler that resolves before it relativises stops seeing a plan path.

The same denial was met live while running this task: a sub-agent whose session cwd was one linked worktree was denied every `Write`/`Edit` into the worktree it had been told to use (`R-SUBAGENT-CROSS-WORKTREE-WRITE`). Under the mount every sub-agent plan write would meet it.

## T7: concurrent writers and racing pushes

**T7a, eight uncoordinated writers in one worktree.** Eight background jobs each `git add <own file> && git commit -- <own file>` at once. Outcome: 7 of 8 failed with `Unable to create '.../index.lock': File exists`; afterwards one file sat staged and six folders untracked. A later careless `git add -A` would have committed other writers' files under one message.

**T7b, the same with an exclusive lock.** Each job takes `mkdir ../meta.lock` (retry every 50 ms), runs `git add` + `git commit -- <own file>`, then `rmdir`. Outcome: 8 of 8 committed, worktree clean.

**T7c, two clones append an index row and push.** Clone `a` pushes first; `b`'s push is rejected (fetch first); `git pull --rebase` in `b` stops with `CONFLICT (content): Merge conflict in README.md`.

**T7d, the same with `README.md merge=union` in the meta branch's `.gitattributes`.** Outcome: both further races rebased cleanly and pushed; the index holds every row, in arrival order (`00001, 00002, 00004, 00003, 00005`), so the union keeps rows but not their sort.

## T8: the dogfood shape, then joining the full history

Repository `t8/code` with tracked `CLAUDE/Plan/00001-old/`, `CLAUDE/Plan/00002-dogfood/` and `CLAUDE/Plan/README.md`.

**T8a, one plan mounted inside a still-tracked `CLAUDE/Plan`.** `git worktree add --orphan -b plans untracked/plan-meta`; copy `00002-dogfood/` in and commit it on `plans`; in code, `git rm -r --cached CLAUDE/Plan/00002-dogfood`, add `/CLAUDE/Plan/00002-dogfood` to `.gitignore`, commit; `ln -s ../../untracked/plan-meta/00002-dogfood CLAUDE/Plan/00002-dogfood`. Outcome: code `git status` clean before and after editing the mounted `PLAN.md`; `git -C CLAUDE/Plan/00002-dogfood commit -am ...` commits on `plans`. One plan can live on the meta branch while every other plan stays in the tree.

**T8b, joining the rest with history.** `git subtree split --prefix=CLAUDE/Plan -b plans-split`; in the meta worktree `git merge --allow-unrelated-histories plans-split`. Outcome: a clean merge; the tree holds `00001-old/PLAN.md`, `00002-dogfood/PLAN.md` and `README.md`, and `git log --graph` shows both histories under one merge commit.
