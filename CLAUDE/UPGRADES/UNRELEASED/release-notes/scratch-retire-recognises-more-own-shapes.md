# Callout: `scratch retire` recognises five more shapes of its own background command (GitHub #1017)

**Plan**: none (bug fix)
**Audience**: operators

A `scratch retire` run in the background is recorded by the background tracker, and that record names the entry being retired. Since v3.80.13 the retire ignores its own statements in such a record, but five common shapes were not recognised, so the retire still refused the entry as "in use [LIVE]". They are now recognised:

- a quoted wrapper path, such as `"$CLAUDE_PROJECT_DIR/.claude/hooks-daemon/bin/hooks-daemon" scratch retire <name>`;
- an assignment with a quoted value before it (`KEEP_RUNNING_BECAUSE="…" bin/hooks-daemon scratch retire <name>`);
- a global option before `scratch` (`bin/hooks-daemon --project-root <dir> scratch retire <name>`);
- a subshell, `( … )`;
- a brace group, `{ …; }`.

A command that also uses the entry in another statement still holds it.
