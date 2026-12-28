# Callout: a text search behind `command`, `env`, `nice` or `timeout` is no delete

**Plan**: 00672

**Audience**: everyone who has the guard for destructive git commands enabled.

A program that only reads text, such as `grep`, is no longer refused as a remote delete when the text
it looks for names `gh` commands and one of the words `command`, `builtin`, `env`, `nice` or
`timeout` stands in front of it. Without such a word it was allowed before.

Refused as before: a delete in any part of the same command, a text that goes on to a shell, and any
other option of those words, or a value that `env` sets.
