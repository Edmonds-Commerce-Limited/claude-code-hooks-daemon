# Callout: landings on the default branch must be merge commits

**Plan**: none (issue #629)
**Audience**: everyone

`ancestry_preserving_merge` now blocks every squash route, not only squash and rebase merges: an autosquash or scripted rebase, `git commit --fixup`/`--squash`, a reset followed by a commit, a fast-forward of the checked-out default branch onto other work, and a `git push` that adds non-merge commits to the default branch (the root commit, plan-directory-only commits and the daemon's own CLAUDE.md regeneration commit are exempt). The `MUST_SQUASH_BECAUSE` escape hatch is gone. A repository whose owner has agreed to direct commits on the default branch can set `options.allow_direct_commits: true`; it is off by default, is the owner's decision alone, and is reported as a guard weakening when switched on.
