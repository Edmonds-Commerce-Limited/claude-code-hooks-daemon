# Callout: the stash listing passes inside brackets

**Plan**: 00672
**Audience**: everyone with `git_stash` enabled

**`git_stash` allows `git stash list` and `git stash show` wherever the shell accepts them** (issue #1114): in `$( )`, backticks or brackets, and with an operator directly behind them. They were refused as if they created a stash. A message that only names a stash and goes to a teamchat verb is text and passes too.

Each `git stash` is now judged on its own. `git stash push -m "$(git stash list)"` is refused, where the listing inside it let it through before.
