# Callout: lint tools are found on the session's PATH, and a miss says where it looked

**Plan**: none (GitHub #825)
**Audience**: operators

`lint_on_edit` and `staged_lint_gate` now find a lint tool wherever the session's own shell finds it: the daemon reads the PATH of the connected hook process, and also searches the existing `~/.local/bin`, `~/.cargo/bin` and `~/go/bin` of the daemon user. Edit-time lint no longer goes silently off after an upgrade restart whose PATH lacks the pipx or user-venv directory (reported as issue #825). A "lint tool not found" warning now lists every directory searched, in order. Relative and empty PATH entries are ignored, and an absolute-path command override is no longer needed as a workaround.
