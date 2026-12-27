# Callout: reading what `gh` downloaded deletes no branch

**Plan**: 00672

**Audience**: everyone whose agents use `gh` on the command line

A command that downloads with `gh` and lists, counts or prints the files through `xargs` is no
longer refused as the delete of a remote branch, and neither is a teamchat message about such a
command (GitHub #757). Where the output goes to a file or to a program that may run it, and where
`xargs` could hand its input to `gh`, the command is refused as before.

The tests hold both sides: what is allowed now, and what stays refused. Nothing to do.
