# Callout: landings on the default branch must be merge commits

**Plan**: 00655
**Audience**: everyone

`ancestry_preserving_merge` now blocks every squash route, not only squash and rebase merges: an autosquash or scripted rebase, `git commit --fixup`/`--squash`, a reset followed by a commit, a fast-forward of the checked-out default branch onto other work, and a `git push` that adds non-merge commits to the default branch (the root commit, plan-directory-only commits and the daemon's own CLAUDE.md regeneration commit are exempt). The `MUST_SQUASH_BECAUSE` escape hatch is gone. A repository whose owner has agreed to direct commits on the default branch can set `options.allow_direct_commits: true`; it is off by default, is the owner's decision alone, and is reported as a guard weakening when switched on.

While the default branch is checked out, `git cherry-pick`, `git rebase` and a rebasing `git pull` (`--rebase`, `-r` or `pull.rebase`) are blocked too: they put re-applied copies of commits onto it. On a topic branch they stay allowed.

`gh repo edit --enable-squash-merge`/`--enable-rebase-merge` and a `gh api` write switching on `allow_squash_merge`, `allow_rebase_merge`, `required_linear_history` or `allow_force_pushes` are blocked: those settings are the owner's decision. So are `gh pr merge -s`/`-r`, a `gh api` squash or rebase merge, and any `gh api` write to the default branch's ref. A new SessionStart advisory, `forge_settings_advisor` (on by default), reads the repository's GitHub settings through `gh api` once a day and names any that are already on; without a usable `gh` it stays silent and logs why.

Pushes are also checked at push time by a git `pre-push` hook the daemon installs (on by default; at start-up and on `hooks-daemon repair`) into the clone's own hooks directory. It refuses a push that adds non-merge commits to the default branch, with the same exemptions and `allow_direct_commits`, honours `enabled: false` and `mode: warn`, and runs an existing `pre-push` first (kept as `pre-push.local`; its failure aborts the push). A shared `core.hooksPath` is never written to. The hook fails open: with no daemon launcher, or one that crashes or cannot read its config, it warns on stderr and lets the push through, so a broken install never bricks every push.
