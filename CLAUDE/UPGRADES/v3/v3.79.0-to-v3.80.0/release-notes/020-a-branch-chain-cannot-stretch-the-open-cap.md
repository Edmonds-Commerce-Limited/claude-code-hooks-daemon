# Callout: the default stack depth drops from 5 to 2

**Plan**: 00665
**Audience**: everyone

A branch cut from a work branch is a link of that branch's stack in git's eyes, whether or not it depends on it. Up to `branches.wip.stack_max_depth` such links counted as one against `branches.wip.cap`, so a chain of unrelated branches could hold several times the cap. The built-in default of `branches.wip.stack_max_depth` is now `2`: a branch and one dependent count once, and every further link counts one more. A five-link chain counts 4 where it counted 1.

**Existing projects keep 5 if the setting is there.** The init template has written `stack_max_depth: 5` into `.claude/hooks-daemon.yaml` since the setting was introduced, and the upgrade does not rewrite your config. A project initialised from the template, or one that sets `stack_max_depth` itself, keeps its value. To adopt the new default, lower the value to `2` by hand, or delete the line.
