# Callout: an alternative in an `awk` rule is no pipe

**Plan**: 00672

**Audience**: everyone who has the guard for protected files enabled.

A search with `awk` whose later rule is chosen by a regular expression with alternatives is no
longer refused when an earlier rule prints. A program that pipes, redirects, reads or runs
anything is judged as before.
