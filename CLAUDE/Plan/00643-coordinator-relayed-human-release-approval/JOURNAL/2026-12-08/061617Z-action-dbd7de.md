## 06:16 · action · — — Issues 487 and 483 fixed and merged

Two downstream-reported defects fixed and merged after the v3.77.1 release.

**#487, PR #489 (merge commit 306db3712).** `branch-keep` stored the keep on the tip commit, so every branch at that commit inherited it.

- Keep entries now carry `Kept-Branch`; per-branch lifts are written as `Unkept-*`.
- The first review found a mixed-version deletion hazard. An older daemon ignored the new lift's branch field and read a one-branch lift as lifting the whole tip, so its `branch-sweep --clean --apply --remote` could delete a branch another clone had kept. Writing lifts under a field name old readers skip closes it: old readers now err toward keeping.
- The re-review approved it with 265 targeted tests.
- Known change in behaviour: renaming a branch drops its keep. This is documented and tested.

**#483, PR #490 (merge commit 1d698c1a0).** The upgrade refused to run from a linked worktree (`-d .git`), and stranded the daemon clone on the target tag.

- `.git` may now be a file in project_detection, rollback and health_check.
- An early Layer 2 stop now restores the clone.
- The first review found a CRITICAL flaw: the restore was armed before the self-install and own-repository-root refusals. In the daemon's own dev layout it hard-reset the developer's repository and lost an uncommitted edit (reproduced in a scratch clone).
- The rework arms the restore only after those checks, and guards the restore itself: own clean repository root only, otherwise refuse with the manual command. The re-review approved it with 70 tests and a mutation check.
- Open gaps: failures before the exit trap is installed, and on the fast path after the venv build starts.

Both downstream coordinators (fedora-desktop, lts-ops) were told. Post-merge on each: main fast-forwarded and the daemon restarted. Sweeps 73 and 74 left the Claude-owned agent worktrees alone.

In flight: #491 (R-PGREP-SELF-MATCH false positives), PR #492. Its review found a blocking regression (anchored `grep -v` let self-matching probes through) and is being reworked.
