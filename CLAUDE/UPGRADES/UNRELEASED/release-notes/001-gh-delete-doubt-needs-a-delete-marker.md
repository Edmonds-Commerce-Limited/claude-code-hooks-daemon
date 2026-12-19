# Callout: an unreadable `gh` command is judged a remote delete only when its text could carry one

**Plan**: none (GitHub #757, #851)
**Audience**: operators

R-GIT-PUSH-DELETE-REMOTE no longer refuses a command only because the guard could not parse it. Shell prose with an apostrophe (a `printf` of `"the merge's head sha gh run list"` piped to `cat >/dev/null` or run under `timeout`), an issue title such as `branch's`, a read-only `gh api` call with a jq regex, and a `gh api` GET with a `$VAR` in the path were all read as "possibly a `gh` branch delete" and denied. The doubt now counts as a delete only when the text holds something that could delete or move a ref: a `DELETE` method, a git refs path, `--delete-branch` or a `-d` flag on `gh pr merge|close`, a GraphQL document or `--input` body, a rename or `gh repo sync`, a force flag, a `gh alias` command, or a variable standing for the endpoint or method. Unreadable text with none of those is allowed. The regex source of the rule (`git push --delete`, `git push origin :x`) is unchanged.
