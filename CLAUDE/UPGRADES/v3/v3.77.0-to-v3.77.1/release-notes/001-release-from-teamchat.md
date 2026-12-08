# Callout: A human can start a release from teamchat

**Plan**: 00643
**Audience**: operators

A human's `/release [bump] [accept-wip|hotfix]` message in teamchat can now start a release, not only `/release` typed in the terminal: `bin/hooks-daemon release-authorise --teamchat <event-id> --team <team>` verifies the message through `teamchat verify`, accepts it only from a human in a team listed under the new `release_authorise.teams` option (empty by default, so the route is off), refuses a message older than 24 hours or already accepted, and prints the exact `invoke.sh` line to run. An agent's or a peer's message never counts.
