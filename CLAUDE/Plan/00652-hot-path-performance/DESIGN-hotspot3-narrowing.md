# Hot spot 3: narrowing the link scan, correct by construction (design)

Plan 00652 Task 2.8. This is a design only, with no code. The inotify watch index that cached the scan's answer is
frozen (see the Task 2.8 "Frozen" note in [PLAN.md](PLAN.md) and the two reports in `subagent-reports/`). This
document looks for a cheaper approach whose correctness follows from what it computes, not from case-by-case reasoning
about stale state. It must pass a security review before any code is written.

## 1. What the scan answers, and the invariant

### The two consumers

`link_index.link_scan_for(project_root)` verifies the in-memory link index over the whole project, then returns every
link, every directory holding a link and every directory link. Two judgements call it:

| Consumer                                                                                                           | Question                                                             | Scope it really needs                                                               |
| ------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| `link_reach._Links.beneath` (from `recursive_search.protected_reached`, for a read that follows links)             | Does any link below the read root `R` lead to a protected file?      | The links below `R`, plus (recursively) below each followed directory link's target |
| `secret_file_matching.scan_project_links` (from `_SearchCwds.indeterminate` and the bash walker's `indeterminate`) | Where could a computed `cd` (`cd "$D"`, `cd -`) land next to a link? | The whole project: a computed move can land anywhere                                |

Measured on this checkout (synthetic project, fake protected file, `untracked/scratch/hs3-design/callers.py`), the
recursive reads reach the scan only through the first consumer:

- `grep -R x src/`, `rg -L x src`, `find src -exec cat {} +`, `tar cf - src` and `cp -r src d` each call
  `link_scan_for` once. `zip -r out.zip src` calls it twice, once per read root (`out.zip` and `src`).
- `grep -r`, `rg` and `grep -rL` follow no link (`LinkFollow.NONE`), so they never scan. `find .`,
  `find . -name x` and `find -L src -type f` read no file content, so they produce no read and never scan.
- A link-following read rooted at a directory that LEXICALLY holds a protected file (`grep -R x .` from a project
  root that holds one) is denied by `ProtectedFileIndex.find_under` before the link scan runs.

**The finding the design rests on.** `_Links.beneath(R)` verifies the WHOLE project index and then filters the links
to those strictly under `R`. A `grep -R x src/` therefore pays for every directory in the checkout, including the
27,088 directories under `untracked/` (worktrees, scratch, virtualenvs) of the 31,980 under `/workspace`. The current
code does NOT restrict the walk to the roots the command reads.

### The invariant

For a read `(R, follow)` with `follow` in `{FILES, ALL}`, let `Links(D)` be the set of symlink entries in the
directories reachable from `D` by descending real subdirectories without following any link, as the filesystem holds
them when the judgement runs. The judgement must deny when any link `L` in `Links(R)` meets either of these:

- `L` leads to a file (or `follow` is ALL and `L` leads to a directory) that `find_under` or
  `protecting_pattern_under` judges protected;
- `L` leads to a directory, `follow` is ALL, and the invariant holds recursively for the link's target.

It must also fail closed (deny) whenever `Links(R)` cannot be fully known: a directory that cannot be listed, a link
whose target cannot be stat-ed, a cap or a deadline passed, or a root that cannot be stat-ed.

"As the filesystem holds them when the judgement runs" carries the race that is already accepted (journal 0359 and both
reviews, "pre-existing, unchanged"): a link created after the judgement and before the command runs is not seen, by
the full scan or by anything else. A narrowing must not widen that window past the judgement itself.

### What "correct by construction" means here

A candidate qualifies only when one of these holds:

1. Every answer is computed from the filesystem during the call, by the same per-directory proof the full scan uses
   today; or
2. The region it skips provably cannot contain an element of `Links(R)` or of any recursively followed target.

The per-directory proof the full scan already relies on is `LinkIndex._verify_locked`: lstat each directory, compare
`(st_dev, st_ino, st_ctime_ns)` with the stored listing, re-list on any difference or inside the `RACY_SECONDS`
window, and descend only through children of a listing verified in this call. That proof is per directory and
independent of where the walk started. The design reuses it unchanged. It does not rely on events, a watch, a
filesystem allowlist or a mount table, which is where both frozen-branch leaks lived.

## 2. Candidates

Measurements were taken on this host (16 cores, load 1.9 to 2.7), warm page cache, median of 7. They come from
throwaway drivers in `untracked/scratch/hs3-design/` (not committed): `timing.py`, `profile.py`, `scoped.py` and
`callers.py`. Every protected target was a fake file in a scratch tree. Directory counts are for `/workspace`
(31,980 directories, 48 links), the daemon's real project root.

| Measurement                                                        | Time              |
| ------------------------------------------------------------------ | ----------------- |
| Current warm `verify()` of the whole index (nothing re-listed)     | 314 ms            |
| lstat of every stored directory, alone                             | 160 ms            |
| Fresh walk, lstat plus scandir per directory, no index             | 880 ms            |
| Fresh walk, scandir only (d_type), no index                        | 757 ms            |
| Fresh walk, threads 2 / 4 / 8 (scandir per directory in a pool)    | 3.6 / 4.5 / 6.3 s |
| Existing `verify()` rooted at `src` (122 dirs) / `tests` (163)     | 1.4 / 1.7 ms      |
| Existing `verify()` rooted at `CLAUDE` (1,710) / `.claude` (2,467) | 12 / 20 ms        |
| Existing `verify()` rooted at `untracked` (27,088)                 | 272 ms            |
| Worktree checkout alone (4,299 dirs): whole-index warm verify      | 36 ms             |

The warm index costs about 10 µs per directory, lstat included. Under cProfile the lstat is 34% of the verify's time,
`_well_formed` 21% and the loop itself 28%.

### C1. Scope the verify to the read root (RECOMMENDED)

**What it skips.** Every directory that is not reachable from `R` by descending real subdirectories. For a directory
link below `R` that the reader follows, `_judge` already calls `beneath(link)` on it, which becomes a scoped verify of
the link's real target. Nothing is skipped there.

**Shape.** Add `LinkIndex.verify_under(scope)`: the body of `_verify_locked`, unchanged, with the BFS starting at
`scope` instead of `self.root`. `_Links.beneath` calls it with the read root's real path in the index's spelling (the
existing `_in_project(realpath(R))`). A root above the project (`/`, `_EVERYTHING`) keeps the whole-project verify, as
today. A root outside the project keeps the existing bounded `_walk`, as today.

**Why it cannot change the answer.** `Links(R)` is defined by descent from `R` alone. A directory outside that descent
holds no entry of `Links(R)`, whatever it contains. The only way a reader starting at `R` reads elsewhere is through a
link in `Links(R)`, and every such link is judged (and, for a directory under ALL, scoped and walked in turn). Each
directory inside the descent is proved by the same lstat-and-compare-or-relist step as today, during this call. The
answer for `R` equals today's answer filtered to `R`, which is exactly what `beneath` computes now, by construction
rather than by argument about state.

**Conditions the implementation must hold** (each one is a review target, section 4):

- **Scope spelling.** The BFS starts only from `_in_project(realpath(R))`, never from the lexical spelling. A lexical
  path through a symlinked ancestor has no listing in a no-follow index; listing it fresh would succeed (scandir
  follows intermediate components) and would store keys spelled through a link. Assert that the scope equals its own
  realpath mapped into the index's spelling.
- **A root that is not a directory.** Today a file root, or a missing one, has no link strictly under it, so nothing
  is reported (the file root itself is `find_under`'s to judge). In `_verify_locked`, an unstored path that fails
  scandir is marked unlistable and stops the result, so a scoped verify of a file would DENY where today's code allows.
  `verify_under` must return an empty finished result for a scope whose lstat shows a non-directory, or ENOENT/ENOTDIR,
  and must stop (deny) on every other lstat error. That matches today's filter result exactly; it is not a new allow.
- **Write-back merges, never replaces.** `_verify_locked` ends with `self._listings = seen`. A scoped verify must
  instead store each visited listing under its key and leave every other key alone. A stored listing is only ever
  trusted after its own identity check in a later call, so an extra or orphaned key cannot produce a wrong answer.
  At worst it costs a re-list. The review must check that argument.
- **Fail-closed paths unchanged.** Unlistable, unclassified, cap, deadline and unreadable results stop the scoped
  result exactly as they stop the whole one. A scoped STALE (relist cap) or CORRUPT result releases and rebuilds the
  index, as today.
- **A scope not yet in the index** (a new directory, or an index that is still building) is listed fresh by the
  existing `current is None` branch. While no index exists, `beneath` already falls back to `_walk`, which is a
  scoped fresh walk capped at 4,096 directories. Keep that.

**Saving.** For a subtree read, cost becomes linear in the subtree, not the checkout: `src` 314 to 1.4 ms, `tests`
314 to 1.7 ms, `CLAUDE` 314 to 12 ms on `/workspace`. A read rooted at the project root, or at `untracked/`, saves
nothing (314 and 272 ms). Those rarely reach the scan in this project, because the root lexically holds protected
files and `find_under` denies first. In a project with no protected file at its root, they reach the full scan as
they do today.

**Residual risk.** A path-spelling bug: scoping the walk to the wrong directory, or to a lexical spelling, would be
a leak. The defence is to compute the scope from one function, assert its canonical form, and run a differential
test against the whole-index verify (section 4). A root swapped between the `realpath` and the verify is the accepted
answer-versus-execution race. The swap must happen before the command runs, and a link created after a whole scan is
equally unseen.

### C2. One verified scan per judgement, shared by its reads

**What it skips.** The second and later verifies within one tool call's `protected_reached`. Today each read builds a
new `_Links` and calls `link_scan_for` again (`zip -r out.zip src`: two scans).

**Why it cannot change the answer.** Both reads are judged against one snapshot taken during the judgement. The
command runs after the whole judgement either way. A link made between the first and second verify is no less visible
to the command than one made after the last. The existing `link_scan_scope` already does this for
`scan_project_links`. With C1 the share is keyed by scope, and a scope nested in one already verified in the same call
can reuse its result filtered by prefix.

**Saving.** (N - 1) verifies for N link-following reads in one command. Most commands have one.

**Residual risk.** The share must die with the tool call (a context variable set in `protected_reached`, as
`link_scan_scope` does), never module state. A share that outlived the call would be a cache with a staleness
argument, which is exactly what this design rejects.

### C3. Stop at the first protected link (deny early)

**What it skips.** The rest of the scope after the first link that reaches a protected path.

**Why it cannot change the answer.** A deny is a deny. `_judge` already returns at the first hit, but only after the
scan lists every link.

**Saving.** Only on commands that are denied anyway. An allowed command (the common case, and the one the cost
matters for) still needs the whole scope proved link-free. Not worth the extra coupling between `link_index` and the
judgement. **Verdict: correct, immaterial. Not recommended.**

### C4. Skip directories the command's own flags exclude (`--exclude-dir`, `-prune`, `--exclude`)

**What it skips.** Subtrees the reader would not enter.

**Why it is NOT correct by construction.** Whether an excluded subtree is unread depends on each tool's and version's
semantics. Does GNU or BSD `grep --exclude-dir` match the name of a followed link, or of its target? Does it apply to
command-line roots? Is `-prune` reached on a path when `-o` and `-L` reorder evaluation? Then there is `find`'s
`-depth`, ripgrep's ignore files, and options abbreviated or set through the environment. The guard would have to
model each correctly, and a modelling error is a silent leak. The lexical `find_under` already honours a `skip`
predicate, but extending it to the link scan widens the attack surface to every tool parser. **Verdict: rejected.**
It could be reconsidered for one tool with one fixed semantics, under its own review, and only if real traffic shows
excluded `node_modules`-sized trees dominating.

### C5. Use `os.scandir` d_type, avoid per-entry stats

**Already done.** `_list` and `_walk` use `DirEntry.is_symlink()` and `is_dir(follow_symlinks=False)`, which read
d_type with no stat. The remaining per-directory lstat is the identity check itself. Dropping it means re-listing
every directory, and a fresh scandir walk costs 757 ms against the warm verify's 314 ms. **Verdict: no saving
available. The index's lstat is already cheaper than a listing.**

### C6. Read only the directories that can hold links

**Impossible fresh.** Whether a directory holds a link is known only by listing it, or by proving it unchanged since
it was listed, which is the ctime check C1 keeps. Any cheaper oracle ("this directory cannot hold a link") is either
a cache, which is rejected, or a policy assumption, which an agent can falsify with one `ln -s`. **Verdict: rejected.
It needs knowledge that cannot be obtained fresh.**

### C7. Skip gitignored or "not project code" trees (`untracked/`, `node_modules/`, virtualenvs)

**NOT correct.** A reader rooted at or above such a tree reads it, and an agent can plant a link there as easily as
anywhere else. The saving that matters (a `src/` read not paying for `untracked/`) comes from C1 for free, without
any policy about which trees matter. **Verdict: rejected as a rule. Its benefit is subsumed by C1.**

### C8. Parallelise the walk

**Measured worse.** A thread pool over per-directory scandir took 3.6 to 6.3 s against 757 ms single-threaded for the
fresh walk. That is GIL hand-off and executor overhead per small directory. Processes would add IPC and fork hazards
in the daemon (the link index lock, open descriptors). **Verdict: rejected.**

### C9. Lower the per-directory cost of the verify

**What it trims.** `_well_formed` runs on every stored listing on every verify, 21% of the profile. Listings are
frozen dataclasses held only in memory, so the invariant can be checked once, when the listing is created
(`_list` and the test-only mutators), instead of on each verify. The loop overhead can also be cut.

**Why it cannot change the answer.** Nothing is skipped. The same directories are proved by the same lstat. The
corruption check moves from use to construction of an immutable value. The test seam `corrupt_for_tests` must then
build through the same check, or be kept as an explicit post-hoc check.

**Saving.** The finding's P2 prototype measured 8%. With the `_well_formed` move, roughly 20 to 30% of a whole-index
verify. That is a constant factor, linear in tree size. **Verdict: correct by construction, modest.** It is optional,
and worth it only for the root-rooted reads that C1 cannot help.

## 3. Recommendation

Implement **C1 (scope the verify to the read root)** with **C2 (one snapshot per judgement)**. Both reuse today's
per-directory proof unchanged and compute every answer from the filesystem during the call. A subtree read then costs
in proportion to its subtree: `src/` from 314 ms to 1.4 ms on `/workspace`. A read rooted at the project root still
costs the full scan (about 314 ms here, about 36 ms in a 4,299-directory worktree), which stays well inside the 2 s
deadline. C9 is an optional constant-factor follow-up. C3 is immaterial, and C4 to C8 are rejected.

The Task 2.8 acceptance criterion ("a `find .` on a warm index under 50 ms whatever the tree size") cannot be met by
any correct-by-construction narrowing. A read rooted at the project root must prove every directory under it, and
only a cache can avoid that. A bare `find .` no longer reaches the scan anyway (it reads no content). The criterion
should become: a link-following read rooted below the project root costs in proportion to its own subtree (a `src/`
read under 5 ms on this checkout), and a root-rooted read is no slower than today.

The share of real recursive reads rooted below the project root has not been measured on live traffic. Before C1
lands, the implementation should count it from the daemon's verdict log, so the saving is stated from data rather
than assumed.

## 4. Security review and test obligations

### What the review should attack

1. **Scope spelling.** Symlinked ancestors of `R` (inside and outside the project), `..` components, trailing and
   doubled slashes, a project root reached through a symlink (`_real_root` mapping), bind mounts that alias one
   directory at two paths, and case-insensitive filesystems where `realpath` does not canonicalise case. Can any
   spelling make the scoped BFS start at a directory other than the one the reader actually enters?
2. **Followed directory links.** A link below `R` to a directory outside `R`, to an ancestor of `R`, to the project
   root, outside the project, and a link loop. Does `_judge`'s recursion scope each target correctly, and does the
   `entered` set stop loops without skipping a distinct target?
3. **Write-back merge.** Is there any interleaving of scoped and whole verifies, re-lists and removals where a
   listing is trusted without passing its own identity check in the current call? Is an orphaned key ever descended
   into without verification? Compare with S4 (inode reuse inside the racy window): is the exposure the same as
   today's?
4. **Non-directory and missing roots.** Does returning "no links" for a file or ENOENT root open any path that today
   denies? Is a root that turns into a directory between the lstat and the listing handled? A directory root
   replaced by a link is resolved by `realpath` first.
5. **Mounts and overlay.** A mount over `R`, over an ancestor of `R` or over a directory inside the scope, after the
   index was built. Review 2's S1 (a root through a symlink into an overlay) and S2 (a mount racing a poll) attacked
   the watch's filesystem allowlist. This design has no allowlist, so check that their reproductions now give
   scoped == whole-index == truth, and that a direct write to an overlay layer is seen on the next lstat (ctime of the
   merged directory) or, if it is not, that the whole-index verify misses it equally (pre-existing, not a regression).
6. **TOCTOU between `realpath(R)` and the verify.** Confirm that it is bounded by the accepted
   answer-versus-execution race and opens no persistent leak.
7. **C2 share lifetime.** The share must not outlive one `protected_reached` call or leak across threads. A nested
   scope must reuse only a result whose scope truly contains it.
8. **Fail-closed parity.** Cap, deadline, unlistable, unclassified and exception paths (review 2's S3 injection)
   inside a scoped verify. A partial merge must leave no state that a later call trusts without re-checking.
9. **Glob, physical and `_EVERYTHING` reads.** `_glob_literal_directory` gives the scope for a glob read. A wildcard
   in the first component scopes the project root or `/`. A `link/..` physical read outside the project keeps the
   existing deny.

### What the implementation's tests must prove

- **Differential property test.** On generated trees with links (file, directory, dangling, looping, chained), and
  after random mutations (create, remove, rename, retarget, rmdir and mkdir at the same path), for every directory
  `S` in the tree: `verify_under(S).links == {l in verify().links : l strictly under S}`. Run it with and without a
  warm index and inside the racy window. Include the scope spellings from review target 1.
- **Every existing `test_link_reach.py` and `test_link_index.py` case passes on both sources** (walk, link index),
  and the guard's whole test suite is unchanged and green.
- **The frozen branch's leak reproductions, rerun against the scoped verify.** Read them with
  `git show 6956217b3:CLAUDE/Plan/00652-hot-path-performance/evidence/task-2-8-watch-index/<file>` from
  `origin/perf-secret-link-index`:
  - `review1_drive.py` and `review1_e2e.py` (L1: a directory recreated while held open by an fd or a child's cwd,
    then a link added): the scoped answer must contain the link at every step.
  - `review2_drive.py`: cases `ancestor` (S1), `toctou` (S2), `r1` (bind and tmpfs mounts after the build),
    `exc` (S3 injected exception), `reuse` (S4), `movein`, `cycle`, `hard`, `between`, `relist` and `threads`, each
    adapted to compare scoped against whole-index against a fresh walk. The cases that need `unshare -Urm` run where
    it is permitted and skip with a stated reason elsewhere.
- **Root shapes.** A file root, a missing root, a root that is a link, a root through a symlinked ancestor, a root
  above the project, a root outside the project and a glob root: each gives today's verdict.
- **Merge safety.** A scoped verify then a whole verify, and a whole verify then a scoped one, each equal a fresh
  build. An injected exception mid-scope leaves no later answer wrong.
- **C2.** Two reads in one call verify once. Two calls verify twice. The share is gone after the call.
- **Performance.** On the frozen branch's synthetic tree (`mk_tree.py`, about 40,000 directories), a scoped read of
  a 100-directory subtree is under 5 ms, and the root-rooted `bench_link.py` numbers are no worse than today. Use a
  generous bound, so the test does not flake under load.
