# Callout: The pattern of a process search is text

**Plan**: 00672

**Audience**: everyone

**The secret guard no longer reads the quoted pattern of `pgrep` and `pkill` as a file pattern (issue #1181).** Such a pattern is compared with the names and command lines of processes and opens no file, but one that holds a star could be refused as a mention of a protected file.

The value of `-F` or `--pidfile` is a file, and is judged as before. So is every word of a command with an option the daemon does not know.

The guard against a process search that finds itself now knows the options `-O`, `-r`, `-q` and `--cgroup` with their values. It took the value for the pattern, so `pgrep -O 5 -f '[r]un_job'` was refused although it cannot find itself.
