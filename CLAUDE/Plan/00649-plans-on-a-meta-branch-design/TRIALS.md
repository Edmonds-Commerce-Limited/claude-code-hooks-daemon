# Plan 00649 trials: link mechanisms and the `CLAUDE/Plan` mount

Tasks 1.2 and 1.3 (T1 to T8), the second round for Task 1.5 (T9 to T16) and the third (T17, at the end). Every first-round trial ran in throwaway repositories under `/workspace/untracked/scratch/s-20261125T122917Z-897a829a/p649-trials/` (`t1/`, `t5/`, `t7/`), with git 2.47.3, `GIT_CONFIG_GLOBAL=/dev/null` and a fixed trial identity. Remotes are local bare repositories (`remote.git`). Each entry gives the commands that matter and the observed outcome; the full scripts ran under `set -euo pipefail` with `set -x`, so every command is in the run log.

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

## Second round (Task 1.5, after the independent review)

T9 to T16 answer the review's findings 1, 2, 3, 5, 6 and 7. They ran under `/workspace/untracked/scratch/s-20261125T122917Z-897a829a/p649-trials2/` (one directory per trial, one script per trial, logs `tN.log`), with the same git version, `GIT_CONFIG_GLOBAL=/dev/null` and trial identity as the first round. Each script runs under `set -euo pipefail` with `set -x`.

## T9: `plans push` by rebase versus by merge (finding 1)

Per mode: a seed `plans` branch with `/README.md merge=union`, pushed to a bare remote; clones `a` and `b`.

```bash
# clone a: plans commit P1, not pushed
echo '| 00002 | from a |' >> a/README.md; git -C a commit -q -am 'a: plan 00002'; P1=$(git -C a rev-parse HEAD)
# clone a: a code commit stamped with P1
git -C a worktree add -q --orphan -b main ../a-code
git -C a-code commit -q -m 'feat: app' --trailer "Plan-Number: 00002" --trailer "Plan-Commit: $P1"
# clone b pushes first, so a's push is rejected
git -C b commit -q -am 'b: plan 00003'; git -C b push -q origin plans
git -C a pull -q --rebase origin plans            # mode rebase
git -C a pull -q --no-rebase --no-edit origin plans   # mode merge
git -C a push -q origin plans; git -C a-code push -q origin main
# fresh clone c
git -C c cat-file -t "$stamped"; git -C c merge-base --is-ancestor "$stamped" origin/plans
```

Outcome, rebase: `cat-file` fails and the stamped sha is not reachable from `origin/plans`; P1 was rewritten as a new commit and the original was never pushed. The code commit names a plan commit nobody else can read.

Outcome, merge: the stamped sha is an ancestor of `origin/plans`, and `git show <stamped>:README.md` prints the index as it stood when the code commit was made. The union driver resolved the merge (both rows kept). History gains a merge commit per contended push.

## T10: union on every contended file, and the re-sort (finding 2)

`.gitattributes` on the seed: `/README.md`, `/Completed/README.md` and `/*-niggles-ledger-*/PLAN.md`, each `merge=union`; `git check-attr merge` confirmed all three. Clones `a`, `b`, `c`.

**T10a, merge with union on all three.** `a` and `b` each add a `Completed/README.md` row, an `N2` niggle in the ledger and an index row; `a` pushes; `b` is rejected and runs `git pull --no-rebase --no-edit`. Outcome: `Auto-merging` on all three files, no conflict, every line kept. Both clones chose niggle number `N2`, and the union kept both lines: union cannot see a duplicate number.

**T10b, re-sort after the merge.** The merged index held `00005` before `00004` (arrival order). The re-sort (header kept, rows `sort -u`) was committed and pushed. Outcome: sorted, one extra commit.

**T10c, a stale clone merges onto the re-sorted index.** `c`, still at the seed, appends `00002` and merges. Outcome: clean merge, no duplicate rows, `00002` sat out of order until `c` re-sorted and pushed.

**T10d, a re-sort on one side, an append beside the moved rows on the other.** Outcome: clean merge, no duplicate rows (`uniq -d` empty), rows out of order until re-sorted. No duplication was seen in this shape; the re-sort drops exact duplicates anyway (`sort -u`).

## T11: the `post-checkout` re-mount and per-checkout relative links (findings 2, 6, 8)

Repository `t11/code`: a pre-migration commit tracking `CLAUDE/Plan/00001-old/PLAN.md`, a `subtree split` to `plans`, the meta worktree at `untracked/plan-meta`, the migration commit. The `post-checkout` stand-in (`fixtures/post-checkout`) is local only: if `CLAUDE/Plan` is missing and the meta worktree exists, it creates `CLAUDE/Plan` as a link relative to this checkout (`realpath --relative-to`), and it always exits 0.

**T11a, first mount.** Running the hook in the main checkout created `CLAUDE/Plan -> ../untracked/plan-meta`; the plan reads through it; `git status` clean.

**T11b, re-mount after a pre-migration checkout.** `git switch --detach <pre>` turned `CLAUDE/Plan` into a tracked directory; `git switch main` removed it and the hook re-created the link. Outcome: link back, code and meta `git status` clean.

**T11c, a new linked worktree.** `git worktree add -b feat untracked/worktrees/feat main` ran the hook in the new worktree. Outcome: `CLAUDE/Plan -> ../../../plan-meta`, plan readable, `git -C feat/CLAUDE/Plan rev-parse --abbrev-ref HEAD` answers `plans`, `git status` clean. A relative link works for a linked worktree when it is computed from that worktree's own position.

**T11d, a failing `post-checkout`.** A hook that exits 1: `git worktree add` returned 1, although the worktree was created and listed. Any caller that trusts the status (`worktree_create_handler.py` reports a non-zero status as a failed creation) sees a failure that did not happen.

**T11e, no meta worktree in this clone.** The hook printed `plans: no meta worktree ...; run hooks-daemon plans mount` and exited 0; `git worktree add` returned 0.

**T11f, `project_containment` on a write through a linked worktree's mount.** A Python probe calls `ProjectContainmentHandler` with `ProjectContext.project_root` patched (`t11f_containment_probe.py`). Target: `<main>/untracked/worktrees/feat/CLAUDE/Plan/00001-old/PLAN.md`, whose realpath is `<main>/untracked/plan-meta/...`. Outcome: root = main checkout, not matched (allowed); root = the linked worktree, matched and denied.

## T12: moving the whole clone (finding 2)

`mv code code-moved` after T11. Outcome: both relative links still resolve (main and `feat`), and the main checkout's `git status` works. Every linked worktree's git is broken (`fatal: not a git repository: .../code/.git/worktrees/plan-meta`), because git records linked worktrees by absolute path. `git worktree repair` with no arguments fixed nothing; `git worktree repair <meta path> <feat path> <feat2 path>` from the main checkout fixed all three (`gitdir incorrect`, `.git file broken` repaired). Git 2.47 has no relative-path worktree option, so the repair step is needed whatever the link form.

## T13: chaining onto an existing `commit-msg` hook, and `core.hooksPath` (finding 2)

`fixtures/existing-commit-msg` adds `Existing-Hook: ran`. `fixtures/plans-commit-msg` runs `commit-msg.local` beside itself first (propagating its status), then stamps `Plan-Number` (from a `plan-NNNNN-*` branch) and `Plan-Commit`.

**T13a, no `core.hooksPath`.** The existing `.git/hooks/commit-msg` moved to `commit-msg.local`, the daemon's hook put in its place. Outcome: `Existing-Hook`, `Plan-Number` and `Plan-Commit` all present.

**T13b, `core.hooksPath=.githooks` (tracked).** `git rev-parse --git-path hooks` answers `.githooks`. The daemon's hook placed in `.git/hooks` is skipped: only `Existing-Hook` is stamped.

**T13c, chaining inside the tracked `.githooks/`.** All three trailers present, but `git status` shows ` M .githooks/commit-msg` and `?? .githooks/commit-msg.local`, in every branch: the install dirties the code tree.

**T13d, `core.hooksPath` outside the work tree.** Chaining there works (all three trailers) and dirties nothing, but that directory may serve other repositories, so the hook must do nothing in a repository without `storage: meta_branch`.

## T14: one lock for plan commits and `plans push` in a shared worktree (finding 5, and finding 2's lock)

One clone `w-<mode>` stands for the shared meta worktree. Six writers (`t14_writer.sh`: `git add` + `git commit -- <own file>`) and two pushers (`t14_pusher.sh`: `fetch`, `merge --no-edit origin/plans`, `push`, up to five attempts) start at once while another clone `z` pushes three commits. Locked mode wraps each writer and pusher in `flock <common git dir>/hooksdaemon-plans.lock`.

Outcome, unlocked: 5 of 6 writers failed (`index.lock: File exists`); afterwards one file sat staged and four folders untracked; one plan folder reached the remote.

Outcome, locked: 6 of 6 writers and both pushers succeeded (one pusher on its second attempt, after `z` won a race), worktree clean, no merge in progress, nothing local left unpushed after a final push, all six folders on `origin/plans`.

The lock was `flock(2)` on a file, which needs no deletion (the kernel drops it when the holder exits) and is what Python's `fcntl.flock` takes, the form the daemon verbs would use. `mkplan.bash` itself uses an exclusive-create lock file (`set -C`, `O_EXCL`) because `flock(1)` is not on macOS; that mechanism was not re-trialled here (T7b trialled `mkdir`).

## T15: a branch cut before the migration, merged after it (finding 3)

Repository `t15/code`: `old` is cut from the pre-migration commit in a linked worktree and commits a plan tick, a new plan folder, an index row and a code edit. `main` then migrates and mounts.

**T15a, detection.** `git diff --name-only $(git merge-base main old) old -- CLAUDE/Plan` lists the three plan paths the branch would bring in.

**T15b, a plain merge.** `git merge old` into `main`: `CONFLICT (modify/delete)` on `00001-old/PLAN.md` and `README.md`, the new plan staged as added. Git replaced the mount link with a real `CLAUDE/Plan/` directory holding the branch's copies; the meta worktree was untouched. Any plan edit made in that state lands in the code tree.

**T15c, the carry procedure.** `git merge --abort` left no `CLAUDE/` at all (`merge` and `merge --abort` do not run `post-checkout`); running the hook re-created the link. Then:

```bash
BASE=$(git merge-base main old)
git -C <old worktree> diff "$BASE" old -- CLAUDE/Plan > old-plan.patch
git -C untracked/plan-meta apply -p3 --index old-plan.patch   # strips a/CLAUDE/Plan/
git -C untracked/plan-meta commit -m 'plans: carry plan edits from branch old'
git -C <old worktree> rm -r -q --cached CLAUDE/Plan
git -C <old worktree> commit -m 'old: plan edits moved to the plans branch'
git merge old    # on main
```

Outcome: the patch applied cleanly on `plans` (tick, new plan and index row); the merge into `main` succeeded with only `src/app.py` changed, no tracked plan files, the link intact. The patch applies cleanly only while `plans` has not moved on under those files; `git apply -3` is the fallback.

## T16: no `plans` on the remote, no remote, offline (finding 7)

**T16a, origin without `plans`.** `git fetch origin plans` fails (`couldn't find remote ref plans`, status 128); `git ls-remote --exit-code --heads origin plans` returns 2, which tells "no such branch" apart from a network failure. `git worktree add --orphan -b plans untracked/plan-meta`, a first commit and `git push -u origin plans` start it.

**T16b, a later clone.** `git fetch origin plans` then `git worktree add untracked/plan-meta plans` creates a local `plans` tracking `origin/plans` (`branch.plans.remote=origin`).

**T16c, no remote.** `git remote` lists nothing; the orphan worktree and plan commits work locally; there is no `refs/remotes/origin/plans`, so reachability cannot be checked.

**T16d, offline.** With the remote unreachable, `git fetch` fails (status 128); the local `plans` and the meta worktree are unaffected and readable.

## Third round (Task 1.5, after the round-3 review)

T17 answers the round-3 findings 2 and 5; T18 is a TODO for the owner's lossless ruling (hybrid storage). Script `untracked/scratch/p649-t17.sh` in the design worktree (gitignored), run with git 2.47.3 and a fixed trial identity under `set -euo pipefail`; two clones `a` and `b` of one bare origin, each with a meta worktree at `untracked/plan-meta`.

## T17: the out-of-tree merge for `plans push`, and an orphan branch without `--orphan` (round-3 findings 2 and 5)

**T17a, orphan branch with no `--orphan`.** `EMPTY=$(git hash-object -t tree --stdin </dev/null)`, `git commit-tree "$EMPTY" -m 'plans: start'`, `git update-ref refs/heads/plans <sha> ""` (the empty old value refuses to overwrite an existing branch), then `git worktree add untracked/plan-meta plans`. Outcome: `git merge-base main plans` finds no base (status 1); `plans` has one commit; the worktree commits and pushes normally.

**T17b, a clean merge.** Both clones append an index row. In `b`: `git merge-tree --write-tree --name-only HEAD origin/plans` (status 0, prints the tree), `git commit-tree <tree> -p HEAD -p origin/plans`, then `git merge --ff-only <that commit>` in the meta worktree. Outcome: the worktree moved to the merge, status clean, both rows present: `merge-tree` honoured `merge=union` from `.gitattributes`.

**T17c, a real conflict.** Both clones change the same `Status:` line of one PLAN file. Outcome: `merge-tree` exits 1 and names `PLAN1.md` (`CONFLICT (content)`); no commit is made, `HEAD` is unchanged, there is no `MERGE_HEAD`, and the worktree file holds `b`'s own text with no conflict markers. The shared worktree stays usable; the verb reports the conflicting paths.

**T17d, an uncommitted edit elsewhere.** `b` has an uncommitted `PLAN1.md` while the merge changes only `README.md`. Outcome: the fast-forward succeeds and the uncommitted edit is kept.

**T17e, an uncommitted edit the merge also changes.** `b` has an uncommitted `PLAN1.md` and the remote changed the same file. Outcome: `git merge --ff-only` refuses ("Your local changes ... would be overwritten"), `HEAD` is unchanged and the edit is kept. (The trial script's own "merged" echo after that refusal is a script bug: `set -e` does not apply inside a function called from an `if`; git's result is as stated.)

## T18 (run, Phase 2): hybrid storage's per-folder links ignored through `info/exclude`

**Result: passed** (git 2.47.3, 2026-12-08). Outcome: `git status --short` printed nothing in the main checkout and in the linked worktree (the worktree link was `../../../../plan-meta/00002-new`, computed from its own position; the file read through it); `git add CLAUDE/Plan/00002-new/PLAN.md` failed in both with "beyond a symbolic link"; `git ls-files CLAUDE/Plan` listed only `00001-old/PLAN.md`. The exclude file was the common one (`.git/info/exclude`), shared by the linked worktree. Plan: in a scratch clone with a tracked `CLAUDE/Plan/00001-old/`, create `plans` as in T17a and a new plan `00002-new/` in the meta worktree; link `CLAUDE/Plan/00002-new` to it from the main checkout and from a linked worktree; add `/CLAUDE/Plan/00002-new` to `$(git rev-parse --git-common-dir)/info/exclude` only. Expect: `git status` clean in both checkouts, `git add` through the link refused (as T5c), `00001-old` still tracked. T8a showed the same shape with a `.gitignore` line.

Also TODO for Phase 2, following T17: the throwaway-worktree fallback for git older than 2.38, which has no `merge-tree --write-tree`; and the verbs' direct calls to the commit gates' checks (round-3 finding 1).
