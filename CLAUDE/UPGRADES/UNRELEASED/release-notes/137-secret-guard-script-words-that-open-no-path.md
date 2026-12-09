# Callout: secret_file_guard no longer denies a script for words that open no path

**Plan**: 00474
**Audience**: everyone

When a project's link scan could not finish (a large tree), a `Write` or `Edit` of a script with a computed directory change (`git -C "${ROOT}"`, `cd "$dir"`) was denied as `R-SECRET-SCRIPT-AUTHOR` for any later relative word, even one the shell never opens. Words that open no path are now placed: the braces and name of a function definition, the arguments of `echo`, `printf`, `local`, `declare` and similar, a command named inside `$( )`, a `REV:path` argument of `git show`, `log`, `diff` or `rev-parse`, and an option that closes a substitution. A redirect target, a file argument such as `cat notes.txt`, and any protected name are still judged and denied. `tar --directory="${DEST}" -xf a.tar` is still denied when the scan cannot finish, because `a.tar` is a real read (GitHub #474).
