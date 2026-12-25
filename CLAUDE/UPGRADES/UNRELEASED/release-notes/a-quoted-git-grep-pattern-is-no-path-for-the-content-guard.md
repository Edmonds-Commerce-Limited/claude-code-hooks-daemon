# Callout: a quoted `git grep` pattern is no path for the content-channel guard

**Plan**: 00672

**Audience**: client projects

**A `git grep` whose quoted regular expression looks like a wildcard is no longer refused with "where this command's words lead could not be worked out" (issue #1055).** The guard read part of the pattern as a wildcard and expanded it from `/`, where the daemon runs. Some patterns led into the daemon's own process folder, which no guard can place, so the command was refused although its only path was written out.

This concerns projects that use `flaggable_content_channel_guard`. A search that reaches the flaggable directory is refused as before.
