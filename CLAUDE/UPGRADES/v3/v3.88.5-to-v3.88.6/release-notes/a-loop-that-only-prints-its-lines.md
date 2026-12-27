# Callout: lines a loop only prints again are text

**Plan**: 00672

**Audience**: everyone who protects files with `secret_file_guard`

A quoted star among printed lines is no longer refused when a `while read` loop reads the lines and
only prints them with `echo` or `printf`, each variable in quotes. This holds with the lines from a
pipe and from `< <(printf ...)`, and with plain commands such as `git`, `ls` or `echo` beside the
loop. Every other loop is judged as before. Nothing to do.
