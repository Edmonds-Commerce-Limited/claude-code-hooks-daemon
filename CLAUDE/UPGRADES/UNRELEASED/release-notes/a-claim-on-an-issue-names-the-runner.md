# Callout: A claim on an issue names the runner that made it

**Plan**: 00672

**Audience**: projects where several runners share one GitHub login

**`issue-validity N --claim` now also posts one comment that names the runner, so a second runner with the same login no longer gets the same issue as valid.** It exits 1 there, with or without `--claim`, and `--list-eligible` leaves the issue out.

A runner is a clone of the project, and a linked worktree counts as its main checkout. A claim ends 24 hours after it was last written; the same command renews it, and `--park` drops it. `--claim --take-over` replaces another runner's claim and says which.

An issue that somebody assigned by hand stays valid, and issues claimed before this version count as assigned by hand. The option `auto_claim` of the assignment guard still sets the assignee only.
