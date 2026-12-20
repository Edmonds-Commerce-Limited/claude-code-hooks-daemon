# Callout: A printed body that names a wrapper is no longer read as a remote branch delete

**Plan**: none (GitHub #851)
**Audience**: client projects

For anyone who enables `destructive_git`: `destructive_git` no longer denies a command such as `printf '<body>' > b.md && gh issue create --body-file b.md` as R-GIT-PUSH-DELETE-REMOTE when the body names a wrapper command such as `xargs` in backquotes. The arguments of a `printf` or `echo` statement are printed, never run, so they are now read as text. That holds when the backquotes sit in single quotes or are escaped. A real substitution in the body, or a `printf` whose output is piped on to another program, is still judged as before. The text check that judges a command the guard cannot read also follows a `gh api` call's redirect operators and positional parameters more closely.
