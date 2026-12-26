# Callout: The branch pool warning knows which branches are in review

**Plan**: 00672

**Audience**: client projects

**The warning about a filling pool of open branches no longer tells you to finish or remove a branch that waits for its pull request** (issue #845). It names one without an open pull request first, and lists the others with the numbers of their pull requests. When every branch is in review, it names the merge of the oldest one's pull request as the way to free a place.

Such a branch still counts towards `branches.wip.cap`, as before. On a project whose open pull requests the daemon cannot read, the warning is worded as before.
