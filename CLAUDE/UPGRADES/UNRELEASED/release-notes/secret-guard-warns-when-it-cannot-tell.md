# Callout: the secret guard warns when it cannot tell, and refuses only what it finds

**Plan**: 00672
**Audience**: everyone

**A command the secret guard cannot fully work out now runs, with a warning that names the word and the cause.** Before, many such commands were refused although nothing protected was found in them, and the only way on was to rephrase (reported as issues #965, #1033 and #1075). You can stop rewriting commands that hold a variable, a substitution or a `cd` to a folder only the shell knows.

- **What is still refused.** A protected path written out anywhere in the command, whatever else in it is unknown, and a recursive read the guard can place over a protected file. A folder or value the command itself shows (`D=src; cd "$D"`, `for d in a b`, `"$PWD"` after a plain `cd`) is worked out and judged, not warned about.
- **The cost.** A command that reaches a protected file in a way the guard cannot see is no longer stopped, so what that file holds can end up in the session's transcript. Examples are `bash -c "$v"` and `eval "$v"` with a value from elsewhere, and `cd "$D" && grep -r x .` where `$D` is not set in the command. Treat a secret that was printed this way as exposed and replace it.
- **`cd -` and `cd ~-` count as unknown folders.** A relative search after one of them warns. So does a relative glob or link the guard could not follow to its end.
- **A clean absolute path after an unknown `cd` warns too**, although it does not depend on the `cd`. A protected one there is refused as before.
- **The quarantine guard warns in the same way** on a tree it cannot place. It still refuses an operand of a program run that it cannot model.
- **Every warning is logged with its cause**, so a doubt that comes up often can be found in the daemon log and reported.
