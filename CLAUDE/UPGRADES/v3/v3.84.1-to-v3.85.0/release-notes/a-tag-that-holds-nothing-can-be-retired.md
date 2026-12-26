# Callout: A tag that holds nothing can be retired

**Plan**: 00672

**Audience**: everyone

**`hooks-daemon retire-tag <tag>` removes a local tag when it is proven to hold nothing the default branch lacks (issue #957).** That is the case when its commit is on the default branch or a declared integration line, or when merging it, and each commit the default branch lacks, into the default branch changes nothing. `--dry-run` only reports.

It prints the line that restores each removed tag; that line works only until git cleans up unreachable objects. For a tag that still holds work it names the commits and the way on: merge them, or put a branch on the tag and ask for the no-value vote. A tag that is published on the remote is never removed.
