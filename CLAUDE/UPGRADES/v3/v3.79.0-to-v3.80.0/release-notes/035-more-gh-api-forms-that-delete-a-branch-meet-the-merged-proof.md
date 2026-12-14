# Callout: more gh api forms that delete a remote branch are recognised and refused

**Plan**: 00665
**Audience**: operators

Further GitHub API forms that delete a remote branch are now recognised as deletes. Like every typed remote delete
(callout 164) they are refused, merged or not, and the refusal prints `hooks-daemon delete-branch --remote-only <name>`
as the route; a form the guard cannot identify is refused the same way. Query files are read bounded and only when they
are regular files.
