# Security review 4: the amended hot spot 3 narrowing design

Reviewed: [DESIGN-hotspot3-narrowing.md](../DESIGN-hotspot3-narrowing.md) at `f632b27ca` (the amendment is
`git diff 3457104fe f632b27ca` of that file). I read it against security review 3's report as committed at
`3457104fe` and against the current `utils/link_reach.py` (`_Links.beneath`, `_Links._index_links`, `_walk`,
`reached_through_links`, `_judge`) and `utils/link_index.py` (`_verify_locked`, `link_scan_for`, `_start_build`,
`release`).

The question: does the amended design, read literally, require everything review 3 made a condition, so that an
implementer cannot build the leaking or the deadline-breaking variant?

## Verdict: PASS WITH EDITS

Every one of review 3's conditions (F1 to F4, with their sub-points) is now a requirement (R1 to R4) and has a cited
test. Nothing review 3 required was dropped or weakened. The required edits below close four ambiguities that a
literal reading leaves open. One of them (E3) concerns a new interaction that the amendment's own deadline wording
creates with today's rebuild trigger. None of them is a leak in the design as review 3 prototyped it. Each is a
place where an implementer could follow the text and still build something worse.

## Condition-to-requirement map

| Review 3 condition                                                                    | Design requirement       | Test (section 4) | Status                           |
| ------------------------------------------------------------------------------------- | ------------------------ | ---------------- | -------------------------------- |
| F1: share keyed by canonical scope, component-boundary containment (no bare prefix)   | R1 bullet 1              | 2                | Present                          |
| F1: only a complete result reused                                                     | R1 bullet 2              | 4                | Present                          |
| F1: share is a per-call context variable, separate from `_link_scan_scope`            | R1 bullet 3, C2 residual | 3                | Present                          |
| F1: preferred shape, per-directory proven listings                                    | R1 bullet 1              | 2, 5             | Present; reuse semantics: E1, E2 |
| F2: deadline checked before every `beneath`, `min(remaining, VERIFY_DEADLINE)` passed | R2 bullet 1              | 5                | Present; stop semantics: E3      |
| F2: bound of one whole verify per judgement                                           | R2 bullet 2              | 5                | Present                          |
| F3: subtree replace on complete scoped verify                                         | R3 bullet 1, C1 bullet   | 1, 6             | Present                          |
| F3: whole index size counted against `BUILD_DIRECTORY_CAP`                            | R3 bullet 2              | 6                | Present; overflow action: E4     |
| F3: stopped scoped verify writes nothing                                              | R3 bullet 3              | 6                | Present                          |
| F4: scope only from `_in_project(realpath(R))`; outside the project keeps `_walk`     | R4 bullet 1, C1 bullet   | 7                | Present                          |
| F4: scope lstat showing a link stops or re-resolves, never "empty"                    | R4 bullet 2, C1 bullet   | 7                | Present; wording: E5             |
| F4: assert scope equals its own realpath in index spelling                            | R4 bullet 3, C1 bullet   | 7                | Present                          |
| Review 3 test list items 1 to 9                                                       | Section 4 items 1 to 9   | n/a              | Carried over in its numbering    |

Specific points from the brief:

- **The shared result's key.** It is the real-path scope, and containment is component-bounded. Present.
- **Separation from the computed-`cd` cache.** Stated, with the reason (that consumer needs the whole project). Test 3
  checks it in both directions. Present.
- **Deadline placement and the bound across a judgement.** Both are present. E3 makes the stop path explicit.
- **Subtree replacement on write-back.** Present, and C1's shape bullet now points to R3 instead of describing a
  merge.
- **Scope from the real path only, and stopping on a link.** Present. E5 removes the open-ended "or re-resolves".

## Required edits

### E1 (R1): "reuse" must mean reusing a directory's proof, never skipping its links

The preferred shape says every scoped BFS "reuses a directory already proved", and R2 adds "prove each directory at
most once per judgement". Read literally, an implementer could skip a directory, or a whole subtree, that an earlier
scope in the same judgement already visited, and leave its links out of the later scope's answer. That is unsafe
when two reads in one tool call differ in link-follow mode. An earlier read that follows only file links ignores
directory links. A later read that follows all links, over a nested scope, would then never see those directory
links. The "at most once" bound is about the identity check and re-listing (the system calls), not about which links
a scope reports.

Add to R1, after the preferred-shape sentence:

> Reuse replaces only the directory's identity check and re-listing. Every scoped BFS still visits every directory in
> its own scope, including ones already proved in this judgement, and reports all of their links. No directory,
> subtree or link is left out of a scope's answer because an earlier scope or read in the same judgement visited it.
> Today's once-per-`_Links` cache (`_scan_read` / `_indexed`) is replaced by the share, not kept beside it.

Add to section 4 item 2: "two reads in one call that differ in link-follow mode, the second over a scope nested in the
first's, with a directory link only the second follows".

The traversal itself can still revisit directories across nested scopes. It is bounded by the per-directory deadline
check that `_verify_locked`'s loop already makes, given the R2 deadline. No further edit is needed for that.

### E2 (R1): what may enter the per-directory share

Add to R1:

> Only a listing that the index's per-directory proof produced or confirmed in this judgement enters the share. It is
> keyed in the index's spelling, the same key `verify_under` looks it up by. Results of the fallback `_walk`, which is
> spelled lexically, never enter the share.

### E3 (R2): what a deadline does, and no rebuild on a judgement-budget stop

R2 says to check the judgement deadline before every `beneath`, but not what happens when it has passed. It should
say this raises the judgement's stop, so the read fails closed, and never returns the links collected so far.

New, and introduced by the amendment's own wording: passing `min(remaining judgement deadline, VERIFY_DEADLINE_SECONDS)` into `verify_under` means a scoped verify late in a judgement can stop on a much shorter
budget than today's. "Fail-closed paths unchanged", combined with today's `link_scan_for`, turns every deadline stop
into a background whole-project rebuild. A tree crafted to exhaust the judgement budget could then keep a whole
project build running, one after another. The verdict is still fail-closed and nothing leaks, but this is the same
class of availability cost that R2 exists to remove.

Add to R2:

> When the judgement deadline has passed before a `beneath`, the judgement stops and the read fails closed. Links
> collected so far are never returned as an answer. A scoped verify stopped because the judgement's remaining budget
> ran out, rather than because `VERIFY_DEADLINE_SECONDS` was exceeded, neither releases the index nor starts a
> rebuild. Its reason is distinguishable from the index's own deadline miss.

Add to section 4 item 5: "repeated judgement-budget stops start no index build".

### E4 (R3): the overflow action, and the non-directory scope

R3 says to count the index's total size against `BUILD_DIRECTORY_CAP`, but not what happens when it is exceeded.
Add:

> Exceeding the cap takes today's overflow path: the result is stopped, the index is marked overflowed and cleared,
> and the rebuild is subject to the existing retry delay. Listings are never silently truncated or evicted to fit.
> For a scope whose lstat shows a non-directory or ENOENT/ENOTDIR (the empty finished result), the write-back either
> removes the stored keys at and under the scope or writes nothing. The implementation states which. Both are safe,
> because no stored listing is trusted without its identity check in the current call.

### E5 (R4): bound the re-resolve and name where a stop goes

"Stops the result (deny) or re-resolves" leaves a re-resolve loop unbounded. It also labels a stop "deny", where
today's code sends any stopped scan to the bounded fresh `_walk` fallback (which itself fails closed on its cap,
deadline and unlistable directories). Replace R4 bullet 2 with:

> In `verify_under`, an lstat of the scope showing `S_ISLNK` stops the result, which then takes the same path as every
> other stopped scoped result (the bounded fresh walk under the judgement deadline, or a deny). It never returns the
> non-directory empty result. At most one re-resolve is allowed. If the re-resolved scope is again a link, the result
> stops.

## Anything new the amendment introduced

- The deadline-budget-to-rebuild interaction (E3). This is the only new hazard I found.
- The out-of-scope paragraph points to review 3's report for the pre-existing gaps. That report's findings are now
  withheld (`59e032703`), so the pointer currently leads to a placeholder. This is acceptable while the related fix
  is pending, and needs no edit.
- No requirement was weakened. The amendment also adds "or `reached_through_links`" as an acceptable owner of the
  share's context variable, as review 3 allowed.

## Independence from the pre-existing gaps (P-1 to P-4)

The design does not depend on any of them staying unfixed:

- Scope derivation takes whatever read root `search_reads` produces and canonicalises it with `realpath`. A fix that
  changes how roots or working directories are derived upstream feeds the design a different root, and the design
  handles it the same way.
- Section 4 item 7's "physical `..` read" case is the one today's code already denies. It does not include the
  pre-existing allow.
- Item 9 forbids pinning current behaviour.
- On case-insensitive filesystems the design is stricter than today, not dependent on today's behaviour.

The differential test (item 1) compares scoped against whole, so it does not change when upstream root derivation
changes.

## Method

I read the design and the code only. I ran no experiments, built no fixtures and touched no protected path.
