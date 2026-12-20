# Callout: the operands after a command substitution are judged like any other

**Plan**: none (GitHub #982)
**Audience**: operators

`write_protected_paths` read `rm $(echo x) kit/<protected>` as `rm` with no operands and allowed it, because the command was cut at the substitution and the words after it became a separate command whose first word was never judged as a file. The same command with backticks, or with `mv`, was already refused. A closed `$(...)` or backtick pair is now read as one opaque word, and its body is read as commands of their own, so the operands after it are judged exactly as they are without the substitution. `rm $(echo x) kit/<protected>` and `make clean $(echo x) kit/<protected>` are refused; `rm $(echo x) other/file` is still allowed. Nothing that was refused before is allowed now.
