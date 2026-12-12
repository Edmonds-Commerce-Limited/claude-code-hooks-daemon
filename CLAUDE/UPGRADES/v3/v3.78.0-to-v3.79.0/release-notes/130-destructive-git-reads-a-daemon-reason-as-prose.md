# Callout: a hooks-daemon --reason that mentions a forced branch delete is no longer denied

**Plan**: 00474
**Audience**: operators

`destructive_git` now reads the literal `--reason` value of a `hooks-daemon` call (`branch-park`, `branch-keep`, `scratch keep`, `cron-pause`, `branch-reject extend`) as prose, as it already did for `echo` and `printf`, so a reason that merely mentions a forced branch delete is no longer denied under R-GIT-BRANCH-FORCE-DELETE. A reason bash would substitute, and a real delete chained after the call, are still judged (reported as issue #546).
