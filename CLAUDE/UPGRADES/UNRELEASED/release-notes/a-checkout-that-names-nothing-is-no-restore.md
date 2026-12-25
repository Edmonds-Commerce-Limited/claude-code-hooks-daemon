# Callout: A checkout that names nothing is no restore

**Plan**: 00672
**Audience**: everyone who uses the destructive git guard

**`git checkout --detach` after another checkout is allowed** (issue #1074). The guard refused it with R-GIT-CHECKOUT-DISCARD, since the first checkout may change what the second one's operand means. With no commit, branch or path there is no operand, and git writes no file. Two checkouts that each name a branch in one command stay refused: after the first one, the second name may be a file. Run them as two commands.

When the directory given with `-C` does not exist, the refusal says so. It named the number of checkouts before.
