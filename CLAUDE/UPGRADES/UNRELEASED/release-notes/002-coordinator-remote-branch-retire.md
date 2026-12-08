# Callout: a coordinator can retire an unmerged remote branch judged no-value

**Plan**: 00637
**Audience**: operators

A declared teamchat coordinator seat can now delete an unmerged remote branch that no
closed pull request carries at its tip, through the existing no-value route:
`hooks-daemon branch-reject request <name> --remote-only`, an independent Opus-or-above
reviewer verdict for exactly that tip, then `hooks-daemon delete-branch --remote-only <name>`.
The guard writes and verifies a recovery bundle, appends the ledger line and deletes under a
lease on the reviewed tip. Any other seat keeps the closed-pull-request requirement. Every
seat is now refused while any pull request of the branch has an unresolved review thread, and
an unreadable `gh` answer refuses too. `hooks-daemon branch-reject report` prints one
daily-report line per retired remote branch (tip, verdict, reviewer, bundle). A bare
`git push --delete` of an unmerged branch stays denied.
