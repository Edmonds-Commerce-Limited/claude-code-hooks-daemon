# Callout: mkplan names the repository it numbers from

**Plan**: 00672
**Audience**: projects that use `mkplan.bash`

**`mkplan.bash` no longer takes a plan number silently from a repository around the project** (issue #1148). In a project copy without a git repository of its own, inside another checkout, it used that checkout's counter, advanced it, and with plans on their own branch would have written the plan there.

It stops now when the repository around the copy ignores it, because the plan could not be committed there. The message names both ways on: `git init` in the copy, or `MKPLAN_PLAN_DIR` to go on all the same. A project that is kept in a subfolder of its repository works as before, and one line names the repository whose counter is used.
