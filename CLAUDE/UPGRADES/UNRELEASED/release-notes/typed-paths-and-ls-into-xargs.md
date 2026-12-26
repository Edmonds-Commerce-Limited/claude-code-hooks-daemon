# Callout: Paths typed for echo and files named for ls are judged by name in front of xargs

**Plan**: 00672

**Audience**: client projects

`secret_file_guard` reads the list a command hands to `xargs`. It now also takes the paths typed for `echo` or `printf '%s\n'`, and the files `ls` is given by name or by a pattern such as `src/*.py`. A command like `ls src/*.py | xargs wc -l` is judged by those files and no longer by the whole folder. A list that a later command may change, a folder given to `ls`, and a name with a blank are judged as before.
