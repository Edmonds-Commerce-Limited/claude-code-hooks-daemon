# Callout: each event-socket request is decoded once and reads the session environment once

**Plan**: 00652
**Audience**: operators

The daemon used to decode a hook payload arriving on a per-event socket, encode it again and decode that a
second time, and to read the session's environment twice (once for the hostname override, once for the
teamchat variables). It now hands the decoded payload straight to the dispatcher and reads the environment
once: about 0.06 ms less daemon CPU per Read or Bash event and 0.14 ms per 16 KB Write. Every verdict is
unchanged.
