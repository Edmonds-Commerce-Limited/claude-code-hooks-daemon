# Callout: printed text that is only shown or posted is text

**Plan**: 00672
**Audience**: everyone

**Quoted text that `echo` or `printf` prints names no file when it is only passed on by `cat` or posted by teamchat** (issue #740, issue #745). `secret_file_guard` read a star in such text as a file pattern, so `echo "a.*b" | cat` and `echo "More * text" > n.md && teamchat reply x < n.md` were refused. Text that goes on to a shell or to `xargs`, or into a script, is judged as before.
