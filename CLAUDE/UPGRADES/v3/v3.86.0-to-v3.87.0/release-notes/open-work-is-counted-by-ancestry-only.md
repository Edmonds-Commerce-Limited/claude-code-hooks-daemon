# Callout: Branch creation counts open work by ancestry only

**Plan**: 00672

**Audience**: everyone

A branch whose content reached the default branch by a squash or a rewrite is open work: `branch-preflight` and the pool warning have always counted it so. The guard that judges a new branch also looked up recorded proofs of such a merge, but nothing ever recorded one (#1057). That lookup is removed, so all of them count by one rule: a branch is merged when the default branch holds its commits.

The counts do not change. Nothing to do.
