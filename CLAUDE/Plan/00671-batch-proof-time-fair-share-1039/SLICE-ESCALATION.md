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
   runs over every branch of the batch. A branch it answers leaves the batch for that run,
   so a cheap answer never waits behind a costly branch. The check stays refusal-only.

2. **Escalating slice budget, in the CLI loop only.** A slice that records no new holder
   check and cuts nothing does not end the `until_judged` loop. The next slice's budget
   doubles, starting from the hook budget `Timeout.CHAIN_DEADLINE_DEFAULT` (20 s): 20,
   40, then the ceiling. The loop ends only when a slice run AT the ceiling records
   nothing new. The ceiling is a config key, `branches.delete.slice_ceiling_seconds`,
   default 60 (coordinator ruling). A slice that does record progress keeps its budget,
   so a run that is moving is not slowed. The whole run stays bounded by
   `MAX_PROOF_SLICES`. A hook call is still one slice at the normal budget and refuses
   naming the CLI route, because a hook cannot wait a minute. Growing the slice also
   covers a single holder check longer than the base budget: it completes once the slice
   grows past it.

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
   - The slice whose verdict DELETES re-reads admission live: one `ls-remote`, and the
     tracking and holder tips the records key on. Its deciding holder's check then runs
     under that live admission (the `_search_holders` live admission and `_cherry` steps
     in LIVE-RECHECK.md), whatever the reused snapshot says. A proof never rests on an
     admission read in an earlier slice. A holder that moved or vanished between slices
     is judged on its live state.

   This is the larger part of the fix, so it is built first.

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
