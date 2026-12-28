# Callout: an operator in `awk` names no file

**Plan**: 00672

**Audience**: everyone who has the guard for protected files enabled.

A plain `awk` program that chooses between two values or multiplies is no longer refused for that
operator, in a command or in a script that is written. A text the program holds, and what stands
beside the program, are judged as before.
