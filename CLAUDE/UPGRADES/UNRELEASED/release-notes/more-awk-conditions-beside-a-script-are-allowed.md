# Callout: more awk conditions beside a script are allowed

**Plan**: 00672
**Audience**: everyone

**Waiting for a quiet host with an awk condition such as `uptime | awk -F'load average:' '{split($2,a,","); exit !(a[1]<40)}' && bash run.sh` is no longer refused** (issue #1125). The secret guard took `!(…)` for a file pattern of the shell.

Allowed beside a script or a redirection are now also a program with values given by `-v`, a program with strings that prints nothing at all, and `awk` or `grep` behind a locale setting such as `LC_ALL=C`.

**Still refused:** a program that may print its own text into a file or a shell, and one with a shell variable spliced in between two quoted parts.
