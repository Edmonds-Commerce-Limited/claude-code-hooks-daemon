# Callout: the pattern of a `git grep` in a written script is text

**Plan**: 00672

**Audience**: everyone whose agents write shell scripts

This narrows a false match. The quoted pattern of a `git grep` in a script is no longer read as the
name of a file, as was already so for `grep`. For both, the output may now go through a `head`,
`tail`, `wc`, or an `awk` that prints lines by their number. The paths the command searches are
judged as before, and so is a script that uses the output in any other way. The strict tests are in
`test_compared_text.py`. Nothing to do.
