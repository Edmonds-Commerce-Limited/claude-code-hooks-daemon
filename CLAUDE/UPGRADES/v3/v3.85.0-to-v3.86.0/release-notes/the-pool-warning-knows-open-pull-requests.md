# Callout: The branch pool warning knows which branches are in review

**Plan**: 00672

**Audience**: client projects

**The warning about a filling pool of open branches no longer tells you to finish or remove a branch that waits for its pull request** (issue #845). It names one without an open pull request first, and lists up to five others with the numbers and targets of their pull requests. When every branch is in review, it names one pull request to merge: that of the oldest branch, or at the first level of the warning that of the branch cheapest to close. A place is free once the work is in the default branch or a declared integration line; the warning says so, because a merge into another branch does not free it.

Such a branch still counts towards `branches.wip.cap`, as before. On a project whose open pull requests the daemon cannot read, the warning is worded as before.
