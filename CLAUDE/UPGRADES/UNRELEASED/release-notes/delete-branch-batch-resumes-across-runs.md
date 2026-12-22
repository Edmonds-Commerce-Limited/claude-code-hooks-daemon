# Callout: a large `delete-branch` batch is finished across runs, and a plain "not merged" is found at once

**Plan**: 00671
**Audience**: operators

`delete-branch` now saves each holder check it completes (which of a branch's commits one holder carries) in `untracked/branch-inventory/superseded-proofs.json`, keyed by the branch tip, the holder and its tip, the scope, the admission config and the git version. The command runs proof slices back to back until every branch is judged, judging the branch with the least recorded progress first so no name at the end of a batch is starved, and prints `judged N of M branches, K holder checks recorded` after each slice. A re-run, or a lone `git branch -d` hook decision, continues from the records and repeats no check for an unchanged tip; a moved branch tip or holder tip, or a different scope, misses its record. A branch left unjudged at the end of a slice says how many of its holder checks are recorded, names its shape (unique commits, merges, holders) and that a re-run continues from there, instead of only that the time budget ran out.

A saved record only saves time or causes a refusal: every holder a proof rests on is checked live again in the run that deletes, so a stale, corrupt or forged file can cost re-work but never allows a delete. The file is gitignored and safe to delete.

A branch with a unique commit that changes a path no holder's history ever touched (read with `--full-history`, both sides of a rename, every remote branch and tag) is now refused as `not merged: <commit> changes <path>, which no holder's history touches` before any holder is walked, so a plain "not merged" answer no longer waits on the proof's time budget.
