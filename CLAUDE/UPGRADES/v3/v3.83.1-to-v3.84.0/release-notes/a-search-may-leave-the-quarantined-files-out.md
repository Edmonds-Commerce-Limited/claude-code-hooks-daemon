# Callout: A `git grep` may leave the quarantined files out

**Plan**: 00672

**Audience**: client projects

**A `git grep` whose pathspec leaves the quarantined files out is allowed, in every shape (issue #840).** For example `git grep -o -h word -- ':!*-opus-security-DETAIL*' | sort`. Before, the guard took the pattern in the exclusion for a file the command reads and refused it, so there was no way to search around those files.

The forms `:!x`, `:^x`, `:(exclude)x` and `:(exclude,glob)**/x` count, and so does leaving out the folder that holds the files. The `--` before them may be left away, as git allows it. Other pathspec magic does not count, nor does an exclusion under `--literal-pathspecs`; such a search is judged as if the exclusion were not there.

**A gap is closed as well:** with only an exclusion as path and a redirect behind it (`git grep word -- ':!docs' > out.txt`), the guard took the redirect for the path and did not judge the search. It does now.

This concerns projects that use `quarantine_artefact_read_guard`. The secret guard reads exclusions in the same way for a search of a whole tree, but it still refuses a command that spells a protected name.
