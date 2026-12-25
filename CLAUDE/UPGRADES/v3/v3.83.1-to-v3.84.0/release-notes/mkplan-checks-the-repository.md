# Callout: mkplan checks that it works in the project's own repository

**Plan**: 00672

**Audience**: client projects

**`mkplan.bash` and `mkroutine.bash` check that they work in the project's own repository, and stop before they write anything when they cannot confirm that (issue #1148).** The message names what to look at.

`mkplan.bash --resolve-conflict` also leaves a journal file as it is when the repository ignores it.

**Nothing changes** for a project with a working repository, and for one kept in a subfolder of its repository.
