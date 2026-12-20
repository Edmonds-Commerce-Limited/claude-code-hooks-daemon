# Callout: make's -C is read inside a short-option cluster, and a substitution directory is not trusted

**Plan**: none (GitHub #973)
**Audience**: operators

`write_protected_paths` now reads make's short-option clusters the way make does. `make -kC work clean ../kit/<protected>` runs in `work`, so the operand names the protected file and is refused, exactly like `cd work && make -k clean ../kit/<protected>`; `make -sC kit clean` names no protected file and is allowed, like `cd kit && make -s clean`. An attached value (`-sCdir`) and a value-taking option ahead of `C` (`-fCwork` is the makefile name, not a directory) are read the same way. A `-C` directory given by a command substitution (`make -C "$(pwd)" clean kit/<protected>`, or backticks) cannot be followed and hides the words after it, so a protected file named anywhere in such a command is refused, as it already was for a plain variable. go's `-C` is a single flag, not a cluster, and is unchanged.
