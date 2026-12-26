# Callout: A change to the plan helper can be reviewed and staged while the open pool is full

**Plan**: 00672

**Audience**: everyone

With as many open work branches as `branches.wip.cap` allows, a command that names `mkplan.bash` as a file was refused as new work (`R-BRANCH-WIP-CAP`): `git diff … -- CLAUDE/Plan/mkplan.bash`, `git add`, `git log`, `git ls-files | awk '/mkplan.bash/'`, `bash -n`, `diff`, `sha256sum`. They pass now (issue #1058). A command that makes a plan is refused at the cap as before. Nothing to do.
