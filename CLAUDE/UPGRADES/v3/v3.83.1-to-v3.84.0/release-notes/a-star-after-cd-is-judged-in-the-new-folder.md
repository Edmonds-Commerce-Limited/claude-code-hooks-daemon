# Callout: a star after a first `cd` is judged in the new folder

**Plan**: 00672
**Audience**: everyone

**`cd sub && wc -l *` is judged by the files in `sub`** (issue #1170). `secret_file_guard` also matched the star against the folder the command started in, so a protected file there refused the command although `sub` holds none.

It holds for a command that starts with `cd` to a folder written out in full that exists when the command is judged. That is so with `&&`, and also with `;` or a line break, since such a `cd` does not fail. A folder that the command makes first counts too: `mkdir out && cd out && wc -l *`. A command that may go back (`cd -`, `popd`, `$OLDPWD`, a computed folder) is judged as before, and so is a plain file name.
