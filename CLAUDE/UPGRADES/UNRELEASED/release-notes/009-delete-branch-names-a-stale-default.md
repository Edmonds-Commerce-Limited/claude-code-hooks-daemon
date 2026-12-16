# Callout: a delete refusal now names a stale default instead of claiming "not merged"

**Audience**: operators

`hooks-daemon delete-branch` (and the cleanup that shares its decision) used to refuse a branch with "neither merged into the default nor held by a live remote branch" when the real cause was that your local copy of the remote default had not been fetched since the merge. The refusal now says the remote default has moved since the last fetch and names the fix: run `git fetch <remote>` and retry. When the live default tip cannot be read it says that instead. The text about an unmerged branch appears only when the default is current.

Nothing about what is proven changed: a stale tracking copy still never proves a delete, and the command still does not fetch for you.
