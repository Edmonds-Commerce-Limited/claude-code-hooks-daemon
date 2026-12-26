# Callout: A test name pattern is no file pattern

**Plan**: 00672

**Audience**: client projects

**The value of `go test`'s `-run`, `-skip`, `-bench` and `-list` is read as a pattern for test names.** The guard for protected files no longer takes a star in it for a file pattern. The value may be quoted in place or come from a variable that only such commands use.

Every other word of the command, and what follows `-args`, is judged as before.
