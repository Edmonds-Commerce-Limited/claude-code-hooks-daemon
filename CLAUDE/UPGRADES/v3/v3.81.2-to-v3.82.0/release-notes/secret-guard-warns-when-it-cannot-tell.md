# Callout: the secret guard warns when it cannot tell, and refuses only what it finds

**Plan**: 00672
**Audience**: everyone

**A command the secret guard cannot fully work out now runs, with a warning that names the word and the cause.** Before, many such commands were refused although nothing protected was found in them, and the only way on was to rephrase (reported as issues #965, #1033 and #1075). You can stop rewriting commands that hold a variable, a substitution or a `cd` to a folder only the shell knows.

- **What is still refused.** A protected path written out anywhere in the command, whatever else in it is unknown, and a recursive read the guard can place over a protected file. A plain assignment (`D=src; cd "$D"`), a loop list (`for d in a b`), `"$PWD"` after a plain `cd` and a `cd` to `~` or to a glob are worked out and judged, not warned about. Other ways to set a value (`declare d=x`, `printf -v d x`, `d=${U:-x}`, `${d%/}`, a value set in both arms of an `if`) warn.
- **The cost.** A command that reaches a protected file in a way the guard cannot see is no longer stopped, so what that file holds can end up in the session's transcript. Examples are `bash -c "$v"` and `eval "$v"` with a value from elsewhere, and `cd "$D" && grep -r x .` where `$D` is not set in the command. A root made by a substitution counts as unknown too, also when it is the project itself: `grep -R x "$(pwd)/docs"`, and `ROOT=$(git rev-parse --show-toplevel); grep -R x "$ROOT/docs"`. Treat a secret that was printed this way as exposed and replace it.
- **`cd -` and `cd ~-` count as unknown folders.** A relative search after one of them warns. So does a relative glob or link the guard could not follow to its end.
- **A link or a work tree only the shell knows warns.** Examples are `ln -s "$X" l && cat l/n.md`, `git -C "$X" grep x`, and a `..` after a wildcard (`grep -r x */../src`).
- **A clean absolute path after an unknown `cd` warns too**, although it does not depend on the `cd`. A protected one there is refused as before.
- **A very short glob such as `cat .*v` is refused only when it reaches a protected file.**
- **The quarantine guard warns in the same way** on a tree it cannot place. It still refuses an operand of a program run that it cannot model.
- **Every warning is logged with its cause**, so a doubt that comes up often can be found in the daemon log and reported.
