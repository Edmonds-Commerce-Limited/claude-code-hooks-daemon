# Callout: the scratch sweep deletes only what is proven to hold no value

**Plan**: none (hot fix for GitHub #857)
**Audience**: everyone

Since 3.80.0, `housekeeping --run scratch-sweep-apply` and the automatic branch-hygiene run permanently deleted expired scratch entries judged UNCERTAIN (a file no no-value proof covers) or REFERENCED (a tracked file names it). Both may be real work. Now the sweep deletes only a DISPOSABLE entry; an UNCERTAIN or REFERENCED one is kept and reported with its verdict and reason, and the scratch cap guard no longer counts them as space the sweep can free. The disposal of a MERGED worktree still removes that worktree's expired scratch files without consulting a verdict; that is tracked as GitHub #861. If you set `scratch.sweep.auto_apply: false` as a stop-gap on 3.80.0–3.80.4, you can set it back to `true` after this upgrade.
