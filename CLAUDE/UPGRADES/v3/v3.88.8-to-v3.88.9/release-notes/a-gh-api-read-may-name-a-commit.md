# Callout: A `gh api` read whose address holds the commit of a tag or branch

**Plan**: 00672

**Audience**: everyone who reads from GitHub with `gh api`

A `gh api` read is no longer refused because its address holds the answer of `git rev-parse` for one
plain name. Any other command in the address, and any call that may change or delete something, is
judged as before.

The tests hold both sides: what is allowed now, and what stays refused. Nothing to do.
