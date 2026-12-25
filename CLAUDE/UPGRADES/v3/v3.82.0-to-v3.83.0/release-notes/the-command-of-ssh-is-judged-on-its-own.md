# Callout: the quoted command of `ssh` is judged like the same command run locally

**Plan**: 00672
**Audience**: everyone

**`ssh host 'python3 -c "print(100*(d[1]))"'` is no longer refused while the same Python line is allowed without `ssh`** (issue #842). When an `ssh` statement is refused, the secret guard now reads its quoted text as a command of its own, and the rest of the statement beside it. It is allowed only if neither part mentions a protected file.

This holds for a statement that is only `ssh`, its options, one host and one quoted text that the local shell does not compute. With a pipe, a redirection or a second statement beside it, the command is judged as a whole, as before.
