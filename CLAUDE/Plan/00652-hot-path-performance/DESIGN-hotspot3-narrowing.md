# Hot spot 3: narrowing the link scan, correct by construction (design)

Plan 00652 Task 2.8. This is a design only, with no code. The inotify watch index that cached the scan's answer is
frozen (see the Task 2.8 "Frozen" note in [PLAN.md](PLAN.md) and the two reports in `subagent-reports/`). This
document looks for a cheaper approach whose correctness follows from what it computes, not from case-by-case reasoning
about stale state. Its security review returned SAFE WITH CONDITIONS; the conditions are requirements R1 to R4 in
section 3. The re-review of the amended design
([security review 4](subagent-reports/261212-security-review-4-amended-design.md)) returned PASS WITH EDITS; its
edits E1 to E5 are folded into R1 to R4 and the section 4 tests.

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
  A scope whose lstat shows a symlink is the exception: it stops (requirement R4 in section 3).
- **Write-back replaces the scope's subtree.** `_verify_locked` ends with `self._listings = seen`. A scoped verify
  must instead replace only the keys at or under its scope (requirement R3 in section 3) and leave every other key
  alone.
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
`scan_project_links`. With C1 the share must be keyed by real-path scope and kept apart from that consumer's cache
(requirement R1 in section 3).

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

### Requirements from security review 3

[Security review 3](subagent-reports/261212-security-review-3-narrowing-design.md) returned **SAFE WITH
CONDITIONS**. A prototype of C1 and C2 matched today's verdict in all 14 constructed scenarios and in 1,244 randomised
differential checks. Four details were underspecified, and two of them, built the obvious way, leak or break the
deadline. The recommendation holds only with these four requirements. The tests named for each are in section 4.

- **R1 (review F1): key the C2 share by the real-path scope, separate from the computed-`cd` cache.** Today `_Links`
  caches one whole-project result per judgement. Keeping one cached result and filtering it for the next scope leaks,
  because the first scope's result lacks the links under a followed directory link's target, or under a second read
  root. Built that way, the share leaked in 5 of the review's 14 scenarios. Required:
  - The preferred shape shares proven directory listings per judgement (`{dir: listing verified in this judgement}`),
    so every scoped BFS reuses a directory already proved and no containment logic is needed. If per-scope results
    are shared instead, a result for scope `H` is reused for scope `N` only when `N == H` or
    `N.startswith(H.rstrip('/') + '/')`, never a bare string-prefix test, which would treat a sibling whose name
    merely starts with `H`'s name as contained.
  - Reuse replaces only the directory's identity check and re-listing. Every scoped BFS still visits every directory
    in its own scope, including ones already proved in this judgement, and reports all of their links. No directory,
    subtree or link is left out of a scope's answer because an earlier scope or read in the same judgement visited it.
    Today's once-per-`_Links` cache (`_scan_read` / `_indexed`) is replaced by the share, not kept beside it (review
    4, E1).
  - Only a listing that the index's per-directory proof produced or confirmed in this judgement enters the share. It
    is keyed in the index's spelling, the same key `verify_under` looks it up by. Results of the fallback `_walk`,
    which is spelled lexically, never enter the share (review 4, E2).
  - Only a complete result is reused. A stopped result is never filtered as if complete.
  - The share is a context variable set per `protected_reached` (or `reached_through_links`) call. It is separate
    from `_link_scan_scope`, whose dict is keyed by project root and feeds `scan_project_links`, which needs the whole
    project. A scoped result stored there would hand a partial scan to the computed-`cd` judgement.
  - Tests: section 4 items 2, 3 and 4.
- **R2 (review F2): check the deadline before every walk step and prove each directory at most once per
  judgement.** C1 removes today's bound of one whole verify per judgement, and `_judge` checks its deadline only in the
  per-link loop. Overlapping scoped verifies make the work grow quadratically, and a crafted tree took 3.6 s against
  the 2 s `DEADLINE_SECONDS`. It fails closed at the chain deadline, so there is no leak, but stragglers holding the index lock can
  saturate dispatch and deny every call: an availability cost today's code does not have. Required:
  - Check the judgement deadline before every `beneath`, and pass `min(remaining judgement deadline, VERIFY_DEADLINE_SECONDS)` into `verify_under`.
  - When the judgement deadline has passed before a `beneath`, the judgement stops and the read fails closed. Links
    collected so far are never returned as an answer. A scoped verify stopped because the judgement's remaining budget
    ran out, rather than because `VERIFY_DEADLINE_SECONDS` was exceeded, neither releases the index nor starts a
    rebuild. Its reason is distinguishable from the index's own deadline miss. Today's `link_scan_for` releases and
    rebuilds after any deadline stop, so without this a tree crafted to exhaust the judgement budget could keep
    whole-project builds running one after another (review 4, E3).
  - Share proven directories across the judgement (R1's preferred shape), so total work per judgement is at most one
    whole verify. Alternatively, switch to a single whole verify once the scoped directories visited exceed the
    index's size.
  - Tests: section 4 item 5.
- **R3 (review F3): write-back replaces the scope's subtree, it does not merge.** The trust argument for merge holds
  (a stored listing is trusted only after its identity check in the current call), but with merge, keys of deleted
  trees persist until a whole verify runs, and the index can grow past `BUILD_DIRECTORY_CAP` unchecked, since the
  overflow check counts only the current call's `seen`. Required:
  - On a complete scoped verify, delete every key strictly under the scope that is not in `seen`, then insert `seen`.
  - Count the index's total size against `BUILD_DIRECTORY_CAP`. Exceeding the cap takes today's overflow path: the
    result is stopped, the index is marked overflowed and cleared, and the rebuild is subject to the existing retry
    delay. Listings are never silently truncated or evicted to fit (review 4, E4).
  - For a scope whose lstat shows a non-directory or ENOENT/ENOTDIR (the empty finished result), the write-back either
    removes the stored keys at and under the scope or writes nothing. The implementation states which. Both are safe,
    because no stored listing is trusted without its identity check in the current call (review 4, E4).
  - A stopped scoped verify writes nothing, as `_verify_locked` writes nothing on any early return today.
  - Tests: section 4 items 1 and 6.
- **R4 (review F4): derive the scope from the real path only, and stop on a scope that is a link.** Verifying the
  lexical spelling (today's `placed[0]`) gives no regression but hides the walk the design otherwise does. A scope
  swapped for a link after the `realpath` is within the accepted race, yet answering a link as "no links" is the wrong
  default to code in. Required:
  - The scope comes only from `_in_project(os.path.realpath(R))`. A real path outside the project keeps `_walk`.
  - In `verify_under`, an lstat of the scope showing `S_ISLNK` stops the result, which then takes the same path as
    every other stopped scoped result (the bounded fresh walk under the judgement deadline, or a deny). It never
    returns the non-directory empty result. At most one re-resolve is allowed. If the re-resolved scope is again a
    link, the result stops (review 4, E5).
  - Keep the assertion that the scope equals its own realpath in the index's spelling.
  - Tests: section 4 item 7.

### Out of scope: pre-existing gaps

Security review 3 also found pre-existing gaps in the current guard. This design neither causes nor fixes them, and
they are tracked separately. They are recorded in
[the review report](subagent-reports/261212-security-review-3-narrowing-design.md) only. Tests for them belong to
their own fix; this change must not add tests that pin their current behaviour.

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

This list is security review 3's required test list, in its numbering, which section 3's requirements cite. The
review's scenarios are recorded in the report only; the implementation builds its own fixtures from these
descriptions.

1. **Differential property test** (R3). On generated trees with links of every kind, after random mutations, for
   every directory `S`: `verify_under(S).links == {l in verify().links : l strictly under S}`, with and without a
   warm index and inside the racy window. Run a scoped verify of a random scope before each whole verify, to exercise
   the write-back, and assert the resulting index's whole verify equals a fresh build.
2. **C2 keying** (R1). Every way a shared result could be reused for a scope it does not cover denies as today: a
   followed directory link's target, a chain and a loop of directory links, two read roots in one command, two
   sibling directories whose names share a prefix, and two reads in one call that differ in link-follow mode, the
   second over a scope nested in the first's, with a directory link only the second follows (review 4, E1). A result
   of the fallback `_walk` never enters the share (review 4, E2).
3. **C2 isolation** (R1). No scoped result appears in `_link_scan_scope`. `scan_project_links` returns a
   whole-project scan after a scoped read in the same call. The share is gone after the call and is not visible from
   another thread or context.
4. **Stopped results** (R1). A stopped scoped result is never reused for a nested scope. An unlistable directory
   inside the scope denies. An unlistable directory outside the scope does not affect the scoped answer.
5. **Deadline** (R2). A tree built to maximise overlapping scoped verifies answers within `DEADLINE_SECONDS` plus a
   small margin, or fails closed. The total directories proved per judgement is at most the whole index's size. A
   passed judgement deadline denies and never returns a partial answer, and repeated judgement-budget stops start no
   index build (review 4, E3).
6. **Write-back hygiene** (R3). After a scoped verify of a subtree whose children were deleted, no key under it
   remains that the filesystem lacks. A stopped scoped verify writes nothing. The index's total size is counted
   against `BUILD_DIRECTORY_CAP`, and exceeding it takes today's overflow path with no listing truncated or evicted.
   The write-back for a scope that is a file or missing does what the implementation states (review 4, E4).
7. **Scope shapes** (R4). Each gives today's verdict: a symlinked ancestor, a root that is a link, a file root, a
   missing root, a root swapped for a link between the `realpath` and the lstat (must stop, not return empty), a glob
   whose literal directory is a link out of the project, a root above the project, a root outside it, and a physical
   `..` read. A scope that is a link re-resolves at most once, and a stop takes the normal stopped-result path
   (review 4, E5).
8. **The frozen branch's reproductions as a regression corpus.** Every case in `review1_drive.py`,
   `review1_e2e.py` and `review2_drive.py`, read with
   `git show 6956217b3:CLAUDE/Plan/00652-hot-path-performance/evidence/task-2-8-watch-index/<file>` from
   `origin/perf-secret-link-index`, adapted so scoped equals whole-index equals a fresh walk. Cases that need
   `unshare -Urm` run where it is permitted and skip with a stated reason elsewhere.
9. **Pre-existing gaps** are out of scope (section 3): their tests belong to their own fix, and this change adds no
   test asserting their current behaviour.

Also required, from the design itself:

- **Every existing `test_link_reach.py` and `test_link_index.py` case passes on both sources** (walk, link index),
  and the guard's whole test suite is unchanged and green.
- **C2 count.** Two reads in one call verify once. Two calls verify twice.
- **Performance.** On the frozen branch's synthetic tree (`mk_tree.py`, about 40,000 directories), a scoped read of
  a 100-directory subtree is under 5 ms, and the root-rooted `bench_link.py` numbers are no worse than today. Use a
  generous bound, so the test does not flake under load.
