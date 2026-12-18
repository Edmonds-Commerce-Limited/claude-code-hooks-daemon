# Fix: one `branch-sweep --clean --remote --apply` deletes a branch's local copy after its remote copy

**Audience**: operators

The dry run reported that it would delete an agent branch locally and on the remote, but one `--apply` deleted only the remote copy and refused the local one ("is an agent branch that is not merged into a protected line and has a remote copy"); a second apply then removed it. The apply judged the local branch before the remote delete had happened. It now deletes the remote copies first and judges each local branch afterwards, so the dry run and a single apply agree. A branch whose remote delete failed keeps its tracking ref, so its local copy is still refused and nothing is orphaned.
