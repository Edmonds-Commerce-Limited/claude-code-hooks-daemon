# Callout: quoted text echoed into a note passes the secret guard

**Plan**: 00672
**Audience**: everyone

**`echo '* a point' >> notes.txt` is no longer refused in a folder that holds a protected file** (issue #842). The guard read the star as a file pattern, because a file that is written may be a script that runs later.

It is read as text now when the target is a plain name that ends in `.txt`, `.md`, `.rst`, `.log` or `.csv`, and every command beside it is `echo`, `printf`, `mkdir`, `cd`, `date` or `true`. With any other command, a pipe, a group or a variable beside it, or another target, it is judged as before: `echo 'cat *' > run.sh` stays refused, and so does a `CMakeLists.txt`.
