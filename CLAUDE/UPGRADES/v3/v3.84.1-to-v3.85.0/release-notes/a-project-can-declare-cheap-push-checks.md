# Callout: A project can declare cheap push checks

**Plan**: 00672

**Audience**: client projects

**The new list `branches.push_checks` names commands the git pre-push hook runs when a push touches a declared path (issue #1015).** Each entry has a name, path globs, a command and a time limit. A command that fails refuses the push and its output is shown. The list is empty by default, so nothing changes until a project fills it.

A command that cannot start, runs out of time, or would judge another commit than the one checked out gives a warning and lets the push through. See "Cheap checks at push time" in `docs/guides/CONFIGURATION.md`.
