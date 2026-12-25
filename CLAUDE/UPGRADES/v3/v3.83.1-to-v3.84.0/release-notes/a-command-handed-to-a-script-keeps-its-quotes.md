# Callout: a command handed to a script or to Ansible is read by its own quotes

**Plan**: 00672
**Audience**: everyone

**`bash run.sh 'grep "<[a-z]*>"'` is no longer refused in a project that holds a protected file** (issue #1164). The secret guard cut the search pattern at the bracket, although it stands in quotes of its own, and took the rest for a file pattern.

When such a statement is refused, the guard now reads the quoted text as a command of its own, as it already did for `ssh`, and the rest of the statement beside it. It is allowed only if neither part mentions a protected file. This holds for a shell script (`bash run.sh '…'`, `./run.sh '…'`) and for `ansible … -a '…'` with the modules `shell`, `command` and `raw` (also by their full names, and through a wrapper of any name that is given such a module), when the quoted text comes last.

**Still refused:** a pattern without inner quotes (`bash run.sh 'grep -o x [a-z]*'`), a program that is no shell script, and a statement with a pipe, a redirection or a second statement beside it.
