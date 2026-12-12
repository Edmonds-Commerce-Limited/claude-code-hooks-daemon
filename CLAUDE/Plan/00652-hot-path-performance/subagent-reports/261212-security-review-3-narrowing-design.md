# Security review 3: the hot spot 3 narrowing design (C1 + C2)

Reviewed: [DESIGN-hotspot3-narrowing.md](../DESIGN-hotspot3-narrowing.md) at `028294fad`, against the current
`utils/link_reach.py` (`_Links.beneath`, `_judge`), `utils/link_index.py` (`_verify_locked`, `link_scan_for`),
`utils/recursive_search.py` (`search_reads`, `_reads_of_roots`, `_place`, `_physical_root`, `protected_reached`,
`_glob_literal_directory`) and `ProtectedFileIndex.find_under`. Both earlier reviews and PLAN.md Task 2.8's frozen
note were read first.

The question: can scoping the fresh link check to the read root, or sharing it across one judgement's reads, let a
protected path through that today's whole-project verify denies?

## Verdict: SAFE WITH CONDITIONS

I found no leak in C1 or C2 as the design specifies them. A throwaway prototype of both (`verify_under` copied from
`_verify_locked`, BFS started at `_in_project(realpath(R))`, merge write-back, share keyed by scope) matched today's
verdict in all 14 constructed scenarios. It also matched the whole verify in 1,244 differential checks over random
trees with mutations (0 mismatches). Three things in the design are underspecified, and two of them, built the
obvious way, produce a leak or break the deadline. Conditions C-1 to C-5 below are required.

Separately, I found two pre-existing leaks in how read roots are derived (P-1, P-2). The design neither causes them
nor changes them, but they answer the coordinator's question about the guard as it stands, so they should be filed
on their own.

Drivers (uncommitted): `untracked/scratch/hs3-sec3/` in this worktree, holding `proto.py`, `scenarios.py`,
`whole_guard.py`, `difftest.py` and `amplify.py`. Every protected target is a dummy file in a scratch tree.

## Why the core claim holds

`beneath(R)` today verifies the whole index, then keeps the links strictly under `normpath(R)` or `realpath(R)`,
mapped into the index's spelling. The scoped BFS returns the same set:

- **Index keys are built by appending names from the root through real directories** (no link is followed). So every
  key strictly under `S` was reached through the directory keyed `S`, and its subtree is the same whichever BFS
  reaches it.
- **Dropping the lexical spelling changes nothing.** A lexical spelling that differs from the realpath has a symlink
  component, and the no-follow index holds no key below a link. The filter on it is therefore always empty. A
  stored key under an ancestor that was later swapped for a link is not reached by the whole BFS either, because the
  parent's ctime changed and it was re-listed. The one exception is a case-insensitive filesystem (P-4), where the
  design is stricter than today.
- **Each directory gets the same proof**: lstat, compare `(dev, ino, ctime_ns)`, re-list on any difference or inside
  `RACY_SECONDS`.
- **A stopped result needs no special handling.** Today a stopped whole verify makes `beneath` fall back to
  `_walk(lexical)`, which is a fresh walk of the same root. A stopped scoped verify takes the same fallback.
- **Followed directory links are still followed.** `_judge` calls `beneath(link)`, which becomes a scoped verify of
  the target's realpath (scenarios s4, s4b and s5 below).

Root derivation (relative roots, `cd`, `-C`, `~`, braces, globs, `..`) happens upstream in `search_reads` and is not
touched by the design. Whatever root it gets wrong, today's filter gets wrong equally. Measured, not assumed:

| Scenario (links made AFTER both indexes were built) | Command                           | Today | C1+C2 prototype | C2 keyed wrongly |
| --------------------------------------------------- | --------------------------------- | ----- | --------------- | ---------------- |
| s1 symlinked ancestor of the root                   | `grep -R foo alias/sub`           | DENY  | DENY            | DENY             |
| s2 root is itself a link                            | `grep -R foo src/rl`              | DENY  | DENY            | DENY             |
| s3 link under the root points out of it             | `grep -R foo src`                 | DENY  | DENY            | DENY             |
| s4 directory link to a sibling tree                 | `grep -R foo src`                 | DENY  | DENY            | **ALLOW**        |
| s4b chain of two directory links                    | `grep -R foo src`                 | DENY  | DENY            | **ALLOW**        |
| s5 directory-link loop                              | `grep -R foo src`                 | DENY  | DENY            | **ALLOW**        |
| s6 `link/..` (physical read)                        | `grep -R foo a/dl/../`            | DENY  | DENY            | DENY             |
| s7 `link/..` then a glob                            | `grep -R foo a/dl/../*/`          | ALLOW | ALLOW           | ALLOW            |
| s8 hard link to the protected file                  | `grep -R foo src`                 | ALLOW | ALLOW           | ALLOW            |
| s9 `cd` in a compound command                       | `cd src && grep -R foo .`         | DENY  | DENY            | DENY             |
| s10 `tar -C`                                        | `tar -C src -chf /dev/null .`     | DENY  | DENY            | DENY             |
| s11 two roots                                       | `grep -R foo docs src`            | DENY  | DENY            | **ALLOW**        |
| s12 `find -exec cat`                                | `find src -type f -exec cat {} +` | DENY  | DENY            | DENY             |
| s13 `src` beside `src2` (prefix boundary)           | `grep -R foo src docs`            | DENY  | DENY            | **ALLOW**        |
| s14 file root                                       | `grep -R foo src/ok.txt`          | ALLOW | ALLOW           | ALLOW            |

The s7 and s8 ALLOWs are pre-existing (P-1, P-3), not regressions.

## Findings on the design

### F1 (HIGH if built wrong; a required condition): the C2 share must be keyed by the canonical scope

Today `_Links` caches ONE whole-project result per judgement (`_scan_read`), and every `beneath` call filters it.
The natural edit of that cache under C1 keeps one cached result and filters it for the next scope. That is a leak:
the first scope's result does not contain the links under a followed directory link's target. The table shows it
leaking in 5 of 14 scenarios (s4, s4b, s5, s11, s13). For example, with tree `src/dl -> other`,
`other/l -> conf/vault.txt` and the command `grep -R foo src`, today DENIES and the mis-keyed share ALLOWS.

The design must add the following:

- A share entry is reused for scope `N` only when its own scope `H` satisfies `N == H` or
  `N.startswith(H.rstrip('/') + '/')`, never a bare `startswith` (s13: `src` and `src2`).
- Only a complete result is reused. A stopped result is never filtered as if complete.
- The share lives in a context variable set per `protected_reached` (or per `reached_through_links`) call. It is
  separate from `_link_scan_scope`, whose dict is keyed by project root and is consumed by `scan_project_links`
  (the computed-`cd` consumer, which needs the WHOLE project). A scoped result stored under the project-root key in
  that dict would hand a partial scan to the computed-`cd` judgement.
- Preferred shape, which also fixes F2: share proven DIRECTORY LISTINGS per judgement (`{dir: listing verified in this judgement}`), not per-scope results. Every scoped BFS then reuses any directory already proved in this
  judgement, so reuse is correct in both directions with no containment logic.

### F2 (MEDIUM, availability; fails closed, no leak): C1 removes the one-verify-per-judgement bound, and the 2 s deadline is no longer enforced

Today one judgement does at most one whole verify, shared by every followed directory link. Under C1 each distinct
followed target is a scoped verify. Nested targets overlap, so the work becomes quadratic. `_judge` checks its
deadline only inside the per-link loop, so a target with no link beneath it starts its verify unchecked.

Tree: `src/m0000 ... src/m0099`, each a link to one level of a nested chain `big/c0/c1/.../c99`. Each level holds
40 filler directories and no link. The links were created deepest first, and readdir returns them in creation order
on this btrfs.

| `reached_through_links(src, ALL)`   | Verdict | Time    | Verifies                                    |
| ----------------------------------- | ------- | ------- | ------------------------------------------- |
| today                               | ALLOW   | 222 ms  | 1 whole                                     |
| C1+C2 prototype (nested reuse only) | ALLOW   | 3630 ms | 101 scoped, past the 2 s `DEADLINE_SECONDS` |

The answer is correct (nothing protected), but the judgement overran its deadline and still answered. The cost
grows with depth squared. Past the 20 s chain deadline the chain fails closed: `core/chain.py` denies on
`DispatchTimeout` when a SAFETY+BLOCKING handler is present. The straggler thread keeps running and keeps taking
the link index lock, and enough stragglers saturate dispatch, which denies every call. This is a denial of service
that today's code does not have. It is not a leak.

The design must add both of the following:

- Check the judgement deadline before every `beneath`, and pass the remaining judgement deadline into
  `verify_under` (use the minimum of it and `VERIFY_DEADLINE_SECONDS`).
- Bound the total work per judgement to one whole verify. The per-directory share in F1 does this: each directory
  is proved at most once per judgement. Alternatively, switch to a single whole verify once the scoped directories
  visited exceed the index's size.

The design's claim that the fail-closed paths are unchanged is true for the cap, unlistable and unclassified paths.
It is false for the deadline until this is added.

### F3 (LOW): merge write-back lets orphans accumulate; the trust argument holds

I checked the design's argument and it holds. A stored listing is trusted only after `(dev, ino, ctime_ns)` matches
a fresh lstat of its key in the current call. Directory content changes always move the directory's ctime. Matching
a stale orphan would need inode reuse with an identical `ctime_ns`, which an unprivileged process cannot arrange:
the new inode's ctime is its creation time, later than the listing's `listed_at`, minus the racy window. That
exposure is the same as S4 (inode reuse) today.

What does change is lifetime. Today every verify replaces `_listings`, so orphans die at once. With merge, keys of
deleted trees (repeated `npm install` / `rm -rf` under `src/`) persist until a whole verify runs, and `_listings`
can grow past `BUILD_DIRECTORY_CAP` without the overflow check (that check counts `seen`, per call).

The design must add: on a complete scoped verify, delete every key strictly under the scope that is not in `seen`,
then insert `seen` (a subtree replace). Count the index's total size against `BUILD_DIRECTORY_CAP`. After a stopped
scoped verify, write nothing (today's `_verify_locked` writes nothing on any early return).

### F4 (LOW): scope derivation details

- The scope must come only from `_in_project(os.path.realpath(R))`. If an implementation keeps today's
  `placed = [lexical, real]` list and verifies `placed[0]`, it scopes the lexical spelling. For a root inside the
  project that is a link out (a glob's literal directory, which `find_under` is never asked about), that gives
  lstat S_ISLNK, then "non-directory", then empty. That equals today's result (today filters an empty set there),
  so it is no regression, but it hides the walk the design otherwise gets. Keep "real outside the project, so
  `_walk`".
- In `verify_under`, an lstat of the scope showing S_ISLNK (the scope was swapped for a link after the realpath)
  must STOP or re-resolve, not return the "non-directory: empty" result. The swap is within the accepted race, but
  answering a link as "no links" is the wrong default to code in.
- Keep the design's assertion that the scope equals its own realpath mapped into the index spelling. On this host it
  always held (asserted in the prototype on every call).

### TOCTOU, mounts and overlay

- **TOCTOU.** Every directory is still proved during the judgement, so the window ends where today's does, at the
  judgement's end. The realpath-to-verify gap is microseconds, and anything an attacker can do in it they can do
  after the judgement. F2's overrun is the only way the judgement gets longer, and fixing F2 restores the bound.
- **Mounts and overlay.** Review 2's S1 and S2 were defects in the watch's filesystem allowlist and mount poll. C1
  has neither: the per-directory proof is the whole verify's proof, byte for byte, so scoped equals whole for any
  filesystem by construction (the differential checks confirm the algorithmic equality). A direct overlay layer
  write that the merged directory's ctime does not show would be missed by the whole verify too (pre-existing). I
  did not re-run the `unshare -Urm` reproductions. They belong in the implementation's tests, as the design already
  lists.

## Pre-existing gaps found on the way (not caused or changed by the design)

### P-1 (HIGH, pre-existing LEAK): `link/..` followed by a glob

Tree: `a/dl -> x/y`, `x/sub/l -> <protected>` (inside or outside the project). Bash expands `a/dl/../*/` physically
to `a/dl/../sub/ a/dl/../y/`. A real `grep -R -l` over that expansion listed `a/dl/../sub/l` (dummy target).
`_physical_root` is skipped for roots containing `*?[`, because `_UNPLACEABLE_ROOT` matches them. The glob read is
`normpath`'d to `P/a/*/`, and `x/` is judged by nothing.

Whole `SecretFileGuardHandler`: ALLOW for `grep -R foo a/dl/../*/`, `grep -R foo a/dl/../s*/`,
`grep -R foo a/dl/../[s]ub/` and `zip -r /dev/null a/dl/../*/`. The control commands `grep -R foo a/dl/../` and
`grep -R foo x/` DENY. The fix lives upstream of the design: give a glob root containing `..` a physical read, or
fail closed.

### P-2 (HIGH, pre-existing LEAK): physical `cd`

Bash `cd a/dl/..` is logical (it lands in `a`, which is correctly allowed). `cd -P` and `set -P` are physical.
Whole handler, same tree, all ALLOWED, though the shell's cwd is `x`:

- `cd -P a/dl/.. && grep -R foo .`
- `set -P; cd a/dl/.. && grep -R foo .`
- `cd -P a/dl && cd .. && grep -R foo .`

The `_SearchCwds` tracker places every `cd` lexically. `cd -P a/dl && grep -R foo ..` is denied, because the search
root's own `..` takes the physical path.

### P-3 (pre-existing, unchanged): hard links

A hard link of a protected file into the read root (s8) is a regular file with a different name. Neither the index
nor `find_under` knows it, so today and the design both ALLOW. This matches review 1's note. The design neither
fixes it nor makes it worse.

### P-4 (pre-existing; analysis only, not testable on this host): case-insensitive filesystems

On APFS, or an ext4 casefold directory, `grep -R foo SRC` reads `src`. Today's filter compares `SRC` case-exact
with index keys spelled `src`, finds nothing, and allows. `find_under` has the same case-exact blind spot for
protected files directly under the root. The design's scoped BFS lists `SRC` fresh and finds the links, which is
stricter for links. The lexical gap in `find_under` remains.

## Tests the implementation must include

1. **Differential property test** (as the design specifies). Add a scoped verify of a random scope BEFORE each whole
   verify, to exercise the merge, and assert that the merged index's whole verify equals a fresh build.
2. **C2 keying.** Scenarios s4, s4b, s5, s11 and s13 above, each DENY. s13 in particular: `src` and `src2`, with the
   link only under `src2`, reached through `docs/d -> src2`.
3. **C2 isolation.** No scoped result appears in `_link_scan_scope`. `scan_project_links` returns a whole-project
   scan after a scoped read in the same call. The share is gone after the call and is not visible from another
   thread or context.
4. **Stopped results.** A stopped scoped result is never reused for a nested scope. An unlistable directory inside
   the scope denies. An unlistable directory outside the scope does not affect the scoped answer.
5. **Deadline.** The F2 tree (nested, link-free targets created deepest first) answers within
   `DEADLINE_SECONDS` plus a small margin, or fails closed. Total directories proved per judgement is at most the
   whole index's size.
6. **Merge hygiene.** After a scoped verify of a subtree whose children were deleted, no key under it remains that
   the filesystem lacks. A stopped scoped verify writes nothing. The index size is counted against
   `BUILD_DIRECTORY_CAP`.
7. **Scope shapes.** Each gives today's verdict: a symlinked ancestor (s1), a root that is a link (s2), a file root
   (s14), a missing root, a root swapped for a link between the realpath and the lstat (must stop, not return
   empty), a glob whose literal directory is a link out of the project, a root above the project, a root outside it,
   and `link/..` (s6).
8. **The frozen branch's reproductions**, adapted to scoped equals whole equals fresh walk, as the design lists.
9. **Regression pins for P-1 and P-2** belong to their own fix, not to this change. Until they are fixed, do not
   write tests that assert their current ALLOW.
