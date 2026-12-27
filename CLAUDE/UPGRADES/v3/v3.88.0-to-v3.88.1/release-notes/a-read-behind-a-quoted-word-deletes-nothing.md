# Callout: A `gh api` read is no longer refused as a remote delete because a quoted word stands before it

**Plan**: 00672

**Audience**: everyone

A `gh api` call that only reads was refused as `R-GIT-PUSH-DELETE-REMOTE` when it stood in a
command substitution and a quoted text came earlier, for example
`p="repos/O/R/pulls/1"; x=$(gh api "$p" --jq .state)`. It is now allowed there, behind a quoted
text that holds a substitution, in the condition of an `if` or a loop, and in the program of `bash -c '...'` beside such a call
(GitHub #1206).

A call that deletes is refused in each of those places as before, and so is one whose method or
arguments cannot be read, such as `gh api $p` without the quotes.
