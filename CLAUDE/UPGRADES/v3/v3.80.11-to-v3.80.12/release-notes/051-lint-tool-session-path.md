# Callout: lint tools are found on the session's PATH, and a miss says where it looked

**Plan**: none (GitHub #825)
**Audience**: operators

`lint_on_edit` and `staged_lint_gate` now also search the PATH of the connected hook process, the process environment Claude Code itself passes to its hooks. That is not necessarily the PATH an interactive shell holds after `.bashrc` runs, so a directory added only there is still not searched. The daemon stamps that PATH on every payload it receives, on the relay and event-socket transport and on the legacy socket alike, and removes any `hooks_daemon_session_path` a caller sent. A peer whose environment cannot be read stamps nothing and the gates fall back to their own search. The daemon also searches the existing `~/.local/bin`, `~/.cargo/bin` and `~/go/bin` of its own user. Edit-time lint no longer goes silently off after an upgrade restart whose PATH lacks the pipx or user-venv directory (reported as issue #825).

Whenever the session PATH is known, the lint subprocess runs with a `PATH` of the session's absolute entries followed by the daemon's, de-duplicated. No other variable changes. A launcher such as `ktlint` therefore finds the `java` that sits beside it on the session PATH.

For a strategy that does not declare its own findings exit codes, an exit of 126 or 127 (cannot execute, or command not found from a launcher) is now reported as "not checked", the same advisory as a missing tool, instead of a lint failure that denies the write or the commit.

A "lint tool not found" warning lists every directory searched, in order. The enforcement-status probe lists the same directories and notes that the session PATH is only known at hook time. Relative and empty PATH entries are ignored, and an absolute-path command override is no longer needed as a workaround.
