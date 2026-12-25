# Callout: separate statements are not one plan number scan

**Plan**: 00672
**Audience**: everyone with `plan_number_helper` enabled

**`plan_number_helper` judges each statement on its own when it looks for an `ls` of the plan directory filtered for numbers** (issue #1120). An `ls` of a scratch file, a `git show` limited to the plan directory and a `git log --grep` with `[^0-9]` were read together as one scan and refused.

`ls <plan dir> | grep '^[0-9]'` is refused as before, also in a substitution, a `bash -c` body, a loop or a bracketed group piped on. An `ls` of the plan directory followed by a separate `grep` on another file is allowed now.
