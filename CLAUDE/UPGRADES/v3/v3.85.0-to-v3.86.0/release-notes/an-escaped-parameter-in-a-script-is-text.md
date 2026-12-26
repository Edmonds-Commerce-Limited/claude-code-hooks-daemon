# Callout: An escaped parameter in a script is read as text

**Plan**: 00672

**Audience**: client projects

**A script that writes a stub with `\$*` or `\$?` in it is no longer refused for that text.** The guard for protected files read the star or question mark behind the escaped dollar sign as a file pattern. In an unquoted here-document it is a parameter of the script being written, and elsewhere it is plain text.

A real file pattern in the same script is judged as before.
