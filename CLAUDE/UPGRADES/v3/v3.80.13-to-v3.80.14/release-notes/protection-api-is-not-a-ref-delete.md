# Callout: Changing branch protection or a ruleset through `gh api` is no longer read as a remote branch delete (GitHub #1024)

**Plan**: none (GitHub #1024)
**Audience**: client projects

For anyone who enables `destructive_git`: a `gh api` POST, PUT or PATCH to a branch's protection (or one of its documented sub-paths) or to a repository's or organisation's rulesets moves no ref, and is no longer refused as R-GIT-PUSH-DELETE-REMOTE. A DELETE of protection or of a ruleset is still refused, in every spelling, because it removes the cover against force pushes and branch deletes; a ruleset DELETE used to pass as a plain call. Separately, a `printf` or `echo` whose text names `gh` and a delete word is no longer refused when it is piped only to programs that read text, such as `teamchat` behind `timeout` and `cut`.
