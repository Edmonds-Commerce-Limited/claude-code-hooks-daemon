# Callout: the hint about a missing ssh agent fits commands too

**Plan**: 00672

**Audience**: operators

**When a remote cannot be read for want of an ssh agent, the hint gives the way on for a command and for a hook (issue #863).** It always asked for a restart of the daemon, which changes nothing for a `hooks-daemon` command: that one reads `SSH_AUTH_SOCK` from the shell it runs in.
