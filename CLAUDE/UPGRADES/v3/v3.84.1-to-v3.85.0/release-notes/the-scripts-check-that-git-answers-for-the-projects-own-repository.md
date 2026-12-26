# Callout: The scripts check that git answers for the project's own repository

**Plan**: 00672

**Audience**: everyone

**`init.sh`, `provision.sh` and `upgrade.sh` check that an answer from git is about the project's own repository (issue #1148).** Where they cannot confirm that, they go on without git's answer, and `init.sh` says so. A project that is a folder of a larger repository works as before.
