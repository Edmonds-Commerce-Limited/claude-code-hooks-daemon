# Callout: PreToolUse and PermissionRequest hooks now fail closed

**Plan**: 00650
**Audience**: client projects

The daemon now registers its PreToolUse and PermissionRequest forwarders in
`.claude/settings.json` with `"onFailure": "block"`, so a forwarder that cannot
start, crashes, times out or prints invalid JSON refuses the tool call instead
of letting it through. This matters most in Claude Code's Code Mode, where since
v2.1.329 a failed PreToolUse hook otherwise lets a script's call go ahead. The
upgrade's settings merge adds the field to an existing install, and
`hook_registration_checker` reports a forwarder that lacks it. Claude Code
honours the field from v2.1.295. If the forwarder itself is broken, every tool
call is now refused, so run `bin/hooks-daemon repair` from a terminal outside
Claude Code to restore it.
