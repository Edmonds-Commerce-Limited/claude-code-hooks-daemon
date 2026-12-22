# Callout: a quoted argument handed to a script is that script's data (GitHub #1032)

**Plan**: none (GitHub #1032)
**Audience**: everyone

A command that runs a script file and passes it a quoted string, such as `python split.py "git push --delete ..."`, was refused as if the shell ran the string. It never does: the string is an argument to `split.py`. The command-position reader that every command guard shares now treats the quoted literal arguments of a script run as data, so the guards no longer read them as commands.

The rule is narrow on purpose:

- The interpreter is `python` (any version suffix), `node`, `ruby`, `perl` or `php`, and its first operand is a plain script file name. A python run may also be `-m <module>` after flag-only options (`-u`, `-I`, `-B` and the like).
- Code given inline (`python -c`, `node -e`, `perl -e`), any option the reader does not know, and a script name that cannot be read keep the whole command judged as written.
- An argument that expands (`"$(...)"`, `"... $X"`) is still judged, because the shell does run its substitutions.
- A script run whose output is piped to a program that may run it (`python x.py '...' | sh`) is still judged.
- A shell (`bash -c`), `xargs` and the `env`/`timeout` style runners are unchanged.

What remains open: a script that itself runs its argument as a command (a `run.py` that hands `sys.argv[1]` to a shell) is not seen. The guards cannot read a script's body, so this is the same limit as for any other program that runs its arguments.
