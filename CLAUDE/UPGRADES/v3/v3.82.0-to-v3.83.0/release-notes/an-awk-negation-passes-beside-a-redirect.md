# Callout: a load check written with awk passes beside a redirection or a script

**Plan**: 00672
**Audience**: client projects

**A quoted awk program with a negation, such as `awk '{exit !($1<40)}' < /proc/loadavg && bash run-tests.sh`, is no longer refused by the secret guard (issue #1125).** Bash reads `!(…)` as a file pattern only outside quotes. The guard already let the plain form pass, but not with a redirection, in a group, or with another shell script in the same command.

It holds for an awk program that cannot print or run its own text: one without a string, `ARGV`, `system` or `getline`. **Still refused:** an unquoted `!(…)`, the same text given to `bash -c`, `eval` or `ssh`, a program that prints such a text from a string, and quoted `!(…)` text that `echo` writes to a file.
