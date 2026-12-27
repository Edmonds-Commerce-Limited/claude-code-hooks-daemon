# Callout: A first commit of Go files with an empty Go cache can pass unchecked, and says so

**Plan**: 00672

**Audience**: everyone

The first `go vet` on a machine builds the standard packages it needs, and that can take longer than the 5 seconds `staged_lint_gate` has for one commit. The commit then passes with a note that names the files that were not checked. The next commit finds the cache filled. To avoid it in a fresh container or CI job, run `go vet` once beforehand.
