# Callout: a play that was not checked names the missing file

**Plan**: 00672
**Audience**: client projects

**When Ansible stops because the vault key file its configuration names is absent, `lint_on_edit` names that file (issue #1068).** It used to quote the first line of the output, which on some hosts is a deprecation warning of Python. The text also says that no play is checked in this checkout until the file is there, which is the usual state of a linked worktree. The log line of `staged_lint_gate` gives the same cause.
