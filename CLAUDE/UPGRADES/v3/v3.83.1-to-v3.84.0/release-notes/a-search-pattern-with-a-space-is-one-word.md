# Callout: a search pattern with a space in it is one word to the secret guard

**Plan**: 00672
**Audience**: everyone

**`git log --grep="a [a-z]*"` and `find src -name "a *"` are no longer refused** (issue #1165). The secret guard cut a quoted search pattern at the space and took the piece behind it for a file pattern of the shell.

This covers the search options of git's history commands (`--grep`, `--author`, `--committer`, `--grep-reflog`, `-S`, `-G`) and the name and path tests of `find`.

**Still refused:** a `find` that opens, removes or hands on what it finds, such as `find . -name "a *" -exec cat {} +` or one piped to `xargs`, and a pattern without quotes.
