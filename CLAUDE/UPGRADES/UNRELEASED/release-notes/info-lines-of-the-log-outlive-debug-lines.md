# Callout: `hooks-daemon logs -l INFO` shows lines that debug lines used to push out

**Plan**: 00672

**Audience**: everyone who reads the daemon's log

The daemon keeps its last 1000 log records in memory. In a busy session debug lines fill
them within half a minute, and everything else was lost with them. Records from INFO
upwards now have 1000 places of their own, so `hooks-daemon logs -l INFO` still shows, for
example, how long an index build or a clean-up of the scratch folder took (GitHub #1214).

- `-n` counts the lines of the level asked for.
- `--follow` goes on showing new lines when the buffer is full, and says how many lines it
  could not show. As before, it ends when the daemon does not answer.
- The heading names the number of lines that follow it.
- The line "python3 program not readable as Python" is a debug line now: it asked nobody to
  do anything and came with every such command.

Nothing to do.
