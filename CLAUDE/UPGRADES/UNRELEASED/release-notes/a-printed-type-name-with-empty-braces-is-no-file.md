# Callout: A type name with empty braces that a script prints is no protected file

**Plan**: 00672

**Audience**: everyone

A script that writes source code may print a value such as `TokenField{}`. When the name began with
a word of the protected list, the secret guard took it for a file and refused the script
(GitHub #1212). It is now read as text in three places: a string of an `awk` program in single
quotes, a `-v` value of `awk`, and a quoted word of `printf` or `echo`. The name stays refused as a
file that `awk` reads or writes, and when the output goes on to another command. Nothing to do.
