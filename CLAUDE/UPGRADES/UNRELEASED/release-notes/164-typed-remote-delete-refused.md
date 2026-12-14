# Callout: a typed remote branch delete is refused and pointed at the leased command

**Plan**: 00665
**Audience**: operators

`destructive_git` no longer lets an agent delete a remote branch by typing the delete, even when the branch is
merged. Every spelling is refused: `git push --delete` (and its prefixes such as `--dele`), `-d`, a `:<name>` or
`+:<name>` refspec, `--mirror`, `--prune`, `gh api -X DELETE .../git/refs/heads/<name>` and
`gh pr merge|close --delete-branch`. The denial prints `hooks-daemon delete-branch --remote-only <name>` for each name:
that command proves the branch against the live remote, holds a lease on the proven tip and prints the restore line.
A branch it refuses still goes through the no-value verdict route or a human's approval.

Scripts and runbooks that typed `git push origin --delete release/X.Y.Z` must use the leased command instead; the
release runbook (`CLAUDE/development/RELEASING.md`, Step 15) already does.
