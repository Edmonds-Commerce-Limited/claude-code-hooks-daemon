# Callout: A payload capture holds only what Claude Code sent

**Plan**: 00672

**Audience**: operators

**Payload captures and the daemon's debug log no longer hold the fields the daemon adds itself (issue #986).** These are the session's `PATH`, its host name, the process id of the hook, the terminal size and the names of a teamchat seat. The daemon needs them to judge a call, but a capture that you share would have given away user names and folders.

If a capture from an earlier release is still in `untracked/payload-capture/`, look at it before you share it. Captures are off unless `daemon.payload_capture.enabled` is set.
