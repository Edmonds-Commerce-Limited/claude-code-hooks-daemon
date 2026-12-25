# Callout: an old daemon process over a synced clone is told to restart

**Plan**: 00672
**Audience**: client projects

**When the clone on disk is already at the expected version and only the running daemon is older, the session start notice now says so and names the restart (issue #1173).** This happens when two environments share one checkout and the other one synced it. The notice used to say that a background sync had started and that a restart could not help.

For a real drift the notice now says `BACKGROUND SYNC LAUNCHED`, with the reasons why a sync can end without a record. It said `STARTED` before anything on disk showed that the sync had begun.
