# Callout: GraphQL calls may be chained and redirected

**Plan**: 00672
**Audience**: everyone whose agents use `gh api graphql`

**`destructive_git` reads a GraphQL call in a list or with a redirect as it reads one on its own** (issue #851). Two harmless `gh api graphql` queries joined by `&&`, or one with `> out.json` or `2>&1`, were refused as a possible delete of a remote branch.

The call passes when its whole document is written out in the command and changes no git ref. Beside it only statements that handle data may stand (`echo`, `jq`, a plain assignment).

Refused as before: a document that deletes or moves a ref, one held in a shell variable, one read from a file or from `--input` in a list, and any field whose value may add words to the command (`-F n=$N`; write `-F n="$N"`).
