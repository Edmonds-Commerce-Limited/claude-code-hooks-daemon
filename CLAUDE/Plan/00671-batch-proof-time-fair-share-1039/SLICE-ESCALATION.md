# Plan 00671: slice escalation, so a large batch never stalls

Design change to [DESIGN.md](DESIGN.md), ruled by the coordinator (2026-12-22) after the
Task 1.1 measurement, [MEASUREMENT.md](MEASUREMENT.md). The safety invariant of DESIGN.md
and [LIVE-RECHECK.md](LIVE-RECHECK.md) is unchanged: a saved record or a reused snapshot
may save time or cause a refusal, but never by itself allow a delete.

## The gap it closes

`delete_branches(until_judged=True)` repeats slices and stops when a slice cuts nothing
or records no new holder check. Each slice pays a fixed, non-resumable cost before its
first holder check: in the measurement, about 0.8 s on an 18-branch fixture. When the
slice budget is below that cost, a slice records nothing, the loop stops, and branches end
refused for time. That is the shape of the #1039 client re-runs (5 of 20 and 12 of 14
refused). Two smaller costs make it worse: the cheap plain-no branches wait behind costly
ones in progress-then-name order, and a cut loses the holder check in flight.

## Goal wording

A branch in a batch is never refused for time before the slice ceiling. A refusal at the
ceiling says the branch exceeds the ceiling, never that the batch budget ran out.

## The change

1. **Plain-no pass first.** Before any holder walk in a run, the plain "not merged" check
   runs over every branch of the batch. A branch it answers is judged for that run and no
   holder walk is spent on it, so a cheap answer never waits behind a costly branch. The
   check stays refusal-only. Such a branch stays a member of the batch, so it stays
   excluded as a holder for the other branches, exactly as before the pass. The pass
   changes when a branch is judged, never which branches can prove which.

2. **Escalating slice budget, in the CLI loop only.** After each slice of the
   `until_judged` loop, with `cut` the branches still unjudged and `recorded` the new
   holder checks it recorded:

   - `cut == 0`: every branch is judged, and the loop ends.
   - `cut > 0` and `recorded > 0`: the next slice runs at the same budget, so a run that
     is moving is not slowed.
   - `cut > 0` and `recorded == 0`, below the ceiling: the next slice's budget doubles,
     starting from the hook budget `Timeout.CHAIN_DEADLINE_DEFAULT` (20 s), up to the
     ceiling (20, 40, 60 at the default).
   - `cut > 0` and `recorded == 0` at the ceiling: the loop ends, and the unjudged
     branches get the ceiling refusal.

   The ceiling is a config key, `branches.delete.slice_ceiling_seconds`, default 60
   (coordinator ruling). A value below the 20 s hook budget is rejected at config load,
   with a test. The key's documentation says that raising it is a project decision,
   since a larger value lets one `delete-branch` run take longer. The whole run stays bounded by
   `MAX_PROOF_SLICES`. A hook call is still one slice at the normal budget and refuses
   naming the CLI route, because a hook cannot wait a minute. Growing the slice also
   covers a single holder check longer than the base budget: it completes once the slice
   grows past it.

   **Worst-case run time.** When the ceiling is reached on a slice that reused admission,
   the loop runs one more slice, live, also at the ceiling, because every verdict must come
   from a live slice. A run can therefore spend up to 2 x the ceiling (120 s at the
   default) beyond the last growth step, on top of the slices that grew up to it
   (20 + 40 at the default). The time before a slice's holder walk (ancestry proofs, which
   no record saves) is credited to that slice's walk, but the credit is capped so that the
   slice budget plus the credit never passes the ceiling.

   The refusal at the ceiling names the branch, its shape, the ceiling, and that a slice
   at the ceiling recorded nothing (a single check exceeds it). It never says "batch
   budget". The release note says a large batch can now take minutes, and that the
   progress lines show it moving.

3. **Lock between slices.** The lock taken for a slice is released before the next slice
   starts, so a long run never holds the main checkout's lock for more than one slice
   (.2's point (d) on DESIGN.md).

4. **Fixed cost paid once a run.** The first step of the build profiles the fixed cost and
   names its parts. Only parts whose result is refusal-only, or is re-verified at delete
   time, are reused across the slices of one run (the tracking-ref snapshot and the
   admitted holder list are the expected ones). A reused part is staleness-safe because of
   two rules:

   - It is used only to order holders and to choose which holders to check. A stale
     snapshot can therefore cause extra work or a refusal, never a proof.
   - The last slice of a run always re-reads admission live, as its final step before
     its verdicts are used: one `ls-remote`, and the tracking and holder tips the records
     key on. Every verdict in the result comes from that last slice, so its deciding
     holder checks run under that live admission (the `_search_holders` live admission
     and `_cherry` steps in LIVE-RECHECK.md), whatever the reused snapshot says. A proof
     never rests on an admission read in an earlier slice. A holder that moved or
     vanished between slices is judged on its live state.

   This is the larger part of the fix, so it is built first. The profile names each
   part's share of the fixed cost, including the `ls-remote`, the tracking snapshot, the
   never-candidate scan and the git version probe. If the `ls-remote` is most of it,
   reuse saves little, and the profile says where the cost really is.

## Tests, red first

- The Task 1.1 fixture at a budget below the fixed cost: every branch is judged, none
  refused for time.
- A batch with one branch whose proof needs more than the ceiling: it is refused naming
  the ceiling; every other branch is judged.
- A holder ref moved between two slices of one run (forward to gain the patch, and
  deleted), and a holder's server tip moved between slices: nothing is deleted on the
  stale admission, and the delete decision uses the live state. This is the seventh
  scenario of the warm-equals-cold differential.
- Plain-no first: at a budget that cuts the first holder walk, and at a zero holder
  budget, every plain-no branch is refused as not merged and never refused for time.
- A single holder check longer than the base budget completes once the slice grows past
  it.
- The lock is not held across a slice boundary.
- A plain-no branch that holds another batch branch's patch is not used as that branch's
  holder: the other branch's verdict is the same with and without the plain-no pass.
- A ceiling below 20 s is rejected at config load.
