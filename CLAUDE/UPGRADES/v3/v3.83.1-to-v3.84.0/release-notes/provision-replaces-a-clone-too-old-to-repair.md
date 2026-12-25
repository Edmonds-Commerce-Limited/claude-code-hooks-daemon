# Callout: provision replaces a clone that is too old to repair itself

**Plan**: 00672
**Audience**: client projects

**`provision.sh` now syncs a daemon clone that has no venv and no `bin/hooks-daemon` to the version the project names (issue #834).** Such a clone comes from a release before that command existed, and the script told you to run the missing command. If the version of the clone cannot be read, or is already the expected one, the script tells you to move the clone aside and run it again.

A clone that has the command is not touched: the script still names `repair` for it.
