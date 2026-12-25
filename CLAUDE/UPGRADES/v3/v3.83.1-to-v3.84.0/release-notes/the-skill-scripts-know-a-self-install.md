# Callout: the health and upgrade scripts recognise the daemon's own repository

**Plan**: 00672
**Audience**: handler authors

**In a checkout of the daemon's own repository the skill's `health` step and its other verbs work again** (issue #1097). `.claude/hooks-daemon/` holds only a link there, and `health-check.sh`, `daemon-cli.sh` and `scripts/health_check.sh` took it for a client install and looked for the daemon's scripts and venv inside it.

**The upgrade script refuses such a checkout before it changes anything** (issue #1098). Until now it checked out the tag first, which left the repository on a detached HEAD, and was refused only then. The refusal names the way on: move the repository with git, then run `bin/hooks-daemon repair` and `bin/hooks-daemon restart`.

Client projects see no change.
