# Callout: SessionStart now says when a project has no compaction mechanism set up

**Plan**: 00428
**Audience**: operators

`ccy_supervisor_integrity` now also warns, never blocking, when neither the `autoCompactWindow` setting (project `.claude/settings.json` or `settings.local.json`) nor `CLAUDE_CODE_AUTO_COMPACT_WINDOW` is set, and, in a container (ccy) session, when the project has no `.claude/ccy/` supervisor files or they are not armed; the fix is `ccy.deploy_supervisor: true`, a daemon upgrade or install, then committing the files. It checks presence only and asserts no numeric ceiling (reported as issue #543).
