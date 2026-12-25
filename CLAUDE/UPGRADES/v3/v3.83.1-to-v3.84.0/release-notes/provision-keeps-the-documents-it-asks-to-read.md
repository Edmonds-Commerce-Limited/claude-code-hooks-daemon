# Callout: `provision` keeps the documents it asks to read

**Plan**: 00672

**Audience**: client projects

**When `provision` stops for the reading list, the listed files are still there (issue #827).** It named files in `.claude/hooks-daemon/untracked/sync-stage` and removed that folder before it ended, so the reader had to fetch the release a second time. The folder now stays until the next run, which replaces it.
