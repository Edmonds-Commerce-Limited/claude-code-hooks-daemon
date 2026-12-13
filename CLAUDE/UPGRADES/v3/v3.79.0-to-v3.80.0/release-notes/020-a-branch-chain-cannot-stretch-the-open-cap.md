# Callout: the default stack depth drops from 5 to 2

**Plan**: 00665
**Audience**: everyone

A branch cut from a work branch is a link of that branch's stack in git's eyes, whether or not it depends on it. Up to `branches.wip.stack_max_depth` such links counted as one against `branches.wip.cap`, so a chain of unrelated branches could hold several times the cap. The default of `branches.wip.stack_max_depth` is now `2`: a branch and one dependent count once, and every further link counts one more. A five-link chain counts 4 where it counted 1. A project that sets `stack_max_depth` itself keeps its value.
