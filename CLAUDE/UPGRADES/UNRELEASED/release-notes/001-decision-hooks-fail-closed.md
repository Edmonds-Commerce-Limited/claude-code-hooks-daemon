# Callout: PreToolUse and PermissionRequest hooks fail closed on Claude Code 2.1.295+

**Plan**: 00650
**Audience**: client projects

When the upgrade's settings merge finds Claude Code v2.1.295 or later
(`claude --version`), it registers the PreToolUse and PermissionRequest
forwarders with `"onFailure": "block"`. On an older or unreadable version the
field is left out, because an older Claude Code may reject the whole settings
file over an unknown field. With it, a forwarder that crashes, cannot start,
times out or prints invalid JSON refuses the tool call instead of letting it
through. This matters most in Code Mode, where since v2.1.329 a failed
PreToolUse hook otherwise lets a script's call go ahead. A crashing
PermissionRequest forwarder now denies the request without asking, where it used
to fall back to the permission prompt. A merge that cannot read the version
(CI, or `claude` not on PATH) keeps whatever `onFailure` the file already has;
a known-older version has it removed, and the merge says so.

`.claude/settings.json` is committed and shared, but the version check runs on
the machine that ran the merge. A teammate on Claude Code older than 2.1.295
who pulls a settings file carrying the field may have the file rejected, so a
team on mixed versions should upgrade Claude Code everywhere first.

Only a crashing or missing forwarder locks the session. A daemon that is down,
restarting or mid-upgrade still gets an answer from the forwarder, exactly as
before. It is not documented whether `!` shell mode skips PreToolUse, so recover
from a terminal outside Claude Code: `.claude/hooks-daemon/bin/hooks-daemon repair-install`
redeploys the forwarders and `.claude/init.sh`.

The shipped template is now `.claude/settings.template.json` (the installers and
the upgrade baseline read it; an older checkout's `.claude/settings.json` is
still accepted as the baseline). It never carries `onFailure`; the field reaches
a project only through the version-gated settings merge. In the daemon's own
repository `.claude/settings.json` is that merge's committed result, refreshed
by `scripts/bootstrap-self-install.sh`.
