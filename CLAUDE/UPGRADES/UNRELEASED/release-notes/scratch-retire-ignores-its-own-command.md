# Callout: scratch retire no longer refuses an entry because its own command names it

**Plan**: none (GitHub #1017)
**Audience**: everyone

`scratch retire <entry>` run as a background command was refused with "in use". The processes waiting on it (the wrapper shell, a `timeout`) and the tracked background record of that same command all name the entry, and each counted as a user. A retire now ignores the command line and environment of the processes waiting on it, and the `scratch retire` statements of a background command, when it decides whether the entry is in use. Everything else still holds the entry: a waiting process whose working directory is inside it or that holds a file in it open, any process that is not waiting on the retire, a background command that also does something else with the entry, and a retire that redirects its own output into the entry. The sweep judges exactly as before. `scratch new`'s help now says that the entry it makes is always a directory to write inside, whatever its name.
