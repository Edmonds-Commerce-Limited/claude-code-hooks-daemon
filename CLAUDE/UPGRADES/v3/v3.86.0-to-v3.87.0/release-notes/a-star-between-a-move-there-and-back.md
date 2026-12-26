# Callout: A star between a move into a folder and the move back is judged by that folder

**Plan**: 00672

**Audience**: everyone

`cd sub && wc -l * && cd ..` and `pushd sub && wc -l * && popd` were refused when the folder the command started in held a protected file, although the star opens only what lies in `sub`. `secret_file_guard` now judges the star by `sub`: `pushd <folder>` counts as `cd <folder>` does, and a move that is the last thing a command does changes nothing. A loop over folders written out, `for d in a b; do (cd $d && wc -l *); done`, is judged by those folders, and `D=sub; cd "$D" && wc -l *` by `sub`. A move back before the star, and a command with a `trap`, are judged as before. Nothing to do.
