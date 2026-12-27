# Callout: A remote delete written into a `bash -c` program is refused also when its words come from a variable

**Plan**: 00672

**Audience**: everyone

The program of `bash -c '...'` is now read with the values the command itself gives to it: a
variable set in the program or in front of it, and the arguments behind the program. A `gh`
call that deletes or moves a remote branch once those values are put in is refused as
`R-GIT-PUSH-DELETE-REMOTE`, as it is when it is written out (GitHub #1207).

A value the command does not show, for example a variable set in an earlier command, says
nothing about a delete, and such a call is judged as before. Reads stay allowed.
