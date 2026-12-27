# Callout: A printed text may be piped into a filter with a locale in front of it

**Plan**: 00672

**Audience**: everyone

`secret_file_guard` lets a quoted text pass that a command only prints and pipes into a line
filter such as `sort`. With a locale in front of the filter, as in `LC_ALL=C sort`, the same
text was refused. It is now judged like the command without the locale. A shell, `xargs` or a
loop that receives the text is judged as before, and so is any other assignment. Nothing to do.
