# Callout: choosing a side of a conflict works with line-ending attributes

**Plan**: 00672
**Audience**: everyone with `destructive_git` enabled

**`git checkout --ours|--theirs <file>` on an untouched conflicted file passes in a repository that sets `text` or `eol=lf`** (issue #1115). With the common line `* text=auto eol=lf` it was always refused.

These attributes change no byte on checkout, and the guard still compares the file with the conflict text git wrote, byte for byte. A hand edit, even one of the line endings only, is refused as before. So is an attribute that changes the bytes: `eol=crlf`, `filter`, `ident`, `working-tree-encoding`.
