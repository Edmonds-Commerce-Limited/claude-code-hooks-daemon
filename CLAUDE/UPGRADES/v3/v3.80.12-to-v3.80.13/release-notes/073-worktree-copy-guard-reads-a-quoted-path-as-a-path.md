# Callout: the worktree copy guard no longer reads a quoted path as `install`, `cp` or `mv`

**Plan**: none (GitHub #1009)
**Audience**: operators

For agents working in git worktrees: `worktree_file_copy` denies a `cp`, `mv`, `rsync`, `install` or `dd` that moves a file from a worktree into the main checkout's code directories. It also reads a verb straight after an opening quote, so that `eval 'cp ...'` is caught. A quoted argument whose path ran through a directory named like one of those verbs, such as `cat "untracked/worktrees/x/scripts/install/relay.sh" tests/...` or `pytest '.../tests/cp/test_a.py' tests/`, was read as that command and denied as a relocation. So was a script named like one, such as `bash ".../install.sh" src/`. Ordinary reads, test runs and scripts that only named such a path were refused.

A verb now counts only when it ends where a program name ends: at whitespace, a separator, a quote, a closing parenthesis or backtick, or the end of the command. Real relocations are still denied, including a quoted verb, `/usr/bin/install`, `sudo cp`, `eval '...'`, `bash -c "..."` and `$(cp ...)`.
