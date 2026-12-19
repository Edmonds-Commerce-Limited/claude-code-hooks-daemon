# Callout: branch-park writes nothing onto the branch by default

**Plan**: 00668
**Audience**: operators

Addresses #391 (Plan 00668 Phase 2b), #810 and #653.

`branches.park.commit` and `branches.park.push` now default to `false`. A plain `branch-park <name> --reason "..."` records the park in git config only:

- the branch tip is untouched, so QA already run on it stays valid;
- nothing is pushed;
- `branch-park --clear` removes the record and writes nothing.

Every reader treats the record as a park: the inventory, the pools, the stop guards, `branch-preflight` and the ladder.

**A record-only park is local to its clone.** Another checkout sees an ordinary open branch.

**Existing `Parked-Reason` commits are harmless.** The readers still skip them, and `delete-branch` still removes a merged branch that ends in one.

**To keep the old behaviour**, set:

```yaml
branches:
  park:
    commit: true
    push: true
```

Or pass `--commit` and `--push` on a single call.

`branch-keep` (a git note), `branch-block` (git config) and the branch-reject keep verdict (the reject store) already wrote nothing onto the branch, and are unchanged.
