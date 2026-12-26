# Callout: the exit status is no file pattern

**Plan**: 00672
**Audience**: client projects

**`cd "$DIR" && run; echo exit $?` is allowed in a project with many folders that hold links.** After a `cd` whose target only the running shell knows, with more than 16 such folders, the secret guard read the `?` of `$?` as a pattern for a name of one letter. A command or script was refused when a link of one letter led to a protected file.

A `?` that bash does expand, as in `cat ?`, is judged as before.
