# Callout: pending release-note callouts are named by slug alone

**Plan**: none (GitHub #929)
**Audience**: handler authors

A pending callout in `CLAUDE/UPGRADES/UNRELEASED/release-notes/` was named `NNN-slug.md`, each pull request taking the next free number from the `main` it branched from, so pull requests open at the same time took the same number and the second to land was renamed by hand. A callout is now named by its kebab-case slug alone, starting with a letter. The release step folds and moves every callout whatever its name, and a name that already carries a three-digit prefix stays valid until the release that folds it in.
