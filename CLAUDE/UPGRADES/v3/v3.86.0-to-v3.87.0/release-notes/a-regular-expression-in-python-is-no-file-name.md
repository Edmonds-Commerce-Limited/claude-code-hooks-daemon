# Callout: a regular expression in Python text is not judged as a file name

**Plan**: 00672
**Audience**: everyone

The secret file guard no longer refuses a command because a regular expression in its Python text begins with a protected word. It applies to a literal that is the first argument of a call of the `re` module, in `python3 -c`, in a here-document given to Python and in one that `cat` writes to a `.py` file.

The program must import only modules the guard knows as harmless, and must write out the name of each file it opens. A name that is opened, listed or handed on is judged as before.
