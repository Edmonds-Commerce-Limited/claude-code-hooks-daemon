# Callout: go and make run in the directory their -C option names

**Plan**: none (GitHub #950)
**Audience**: operators

`write_protected_paths` refused `go -C <dir> get ...`, `go -C <dir> mod tidy` and `make -C <dir> <target>` as R-WRITE-PROTECTED-PATH whenever `<dir>` held a protected file. It took the directory after `-C` to be a path the command might remove or move. `cd <dir> && go get ...` and `git -C <dir> ...` were allowed, so a go module beside a protected file had no allowed `-C` route to update its dependencies.

- **The value of a working-directory option is where the command runs.** It covers `go -C dir` (also `--C` and `-C=dir`) and GNU make's `-C dir`, `-Cdir`, `--directory dir` and `--directory=dir`. The directory is not judged as a path. Repeated make options build on each other, as make reads them.
- **Only an option the tool reads counts.** go reads `-C` only as its first argument, and make reads no option after `--`. A `-C` anywhere else names no directory, so `go run x.go -C sub <dir>/<protected file>` is still refused.
- **Later operands are placed against that directory, as after a `cd`.** `make -C dir clean` is exactly as strict as `cd dir && make clean`: an operand that names the protected file under that directory is still refused.
- **A directory the shell would still expand is judged as before.** A variable, a substitution, a wildcard or `~` cannot be followed, so it stays an operand.
- **Other commands are unchanged.** An unknown command with `-C` is judged as before, and so is `rm -rf <dir>`.
