# Callout: a released integration line's worktree can be reaped, and the dry run says what --reap will do

**Plan**: none (GitHub #962)
**Audience**: operators

`worktree-reap` used to refuse every worktree whose branch matched `branches.integration_lines`, even after that line had been released and merged, so a release worktree had to be removed by hand. Such a worktree is now reapable when its HEAD is merged into the live default branch itself (a line's own pushed copy proves nothing) and the branch is no longer in the active-wip ledger. Step 13 of a release clears the line from the ledger. A line cut a moment ago already has the default's tip, so the ledger is what keeps an open line, and an unreadable ledger keeps it too. A worktree on the default branch is still never reaped.

The dry run now reads every check `--reap` reads, the merge proof included, so both give the same verdict: a worktree the dry run OFFERs is one `--reap` acts on, and one `--reap` would keep is shown as KEEP with the same reason.
