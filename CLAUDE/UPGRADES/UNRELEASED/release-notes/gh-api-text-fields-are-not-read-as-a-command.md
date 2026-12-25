# Callout: a comment sent through `gh api` is read as text

**Plan**: 00672
**Audience**: everyone whose agents comment on issues or pull requests through `gh api`

**The guards no longer read the `title` or `body` field of a `gh api` call as a command** (issue #735). `gh api repos/o/r/issues/1/comments -f body="git push --force is refused here"` was refused, while the same text in `gh issue comment --body` passed.

Judged as before: every other field, a value the shell computes, a value read from a file (`-F body=@file`), and a call whose output is piped to something that may run it, since `gh api` prints the text back.
