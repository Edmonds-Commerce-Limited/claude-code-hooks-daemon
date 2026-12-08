# Callout: the shipped health skill doc no longer shows a concrete checkout path

**Plan**: none (issue 547)
**Audience**: everyone

The example output in the shipped `health.md` skill doc named a concrete workspace path for the daemon socket, which read as your own checkout path. It now uses a `<project>` placeholder. The installed copy changes the next time the skills are installed.
