# Callout: a dotted identifier or id in source code is not a secret path

**Plan**: none (GitHub #969)
**Audience**: operators

`secret_file_guard` refused an Edit or Write of source in a non-shell language (`.go`, `.py`, `.ts`, `.js` and the rest) as R-SECRET-SCRIPT-AUTHOR when a dotted string id or member access held the protected word inside a longer identifier, for example a Go string id `gqaci.<word>s.local` matched by the shipped secret-named glob.

- **A dotted identifier is allowed.** A token with no slash, whose dot parts are all identifier-like and where every occurrence of the protected word runs on into a longer identifier, is a name in code and not a path.
- **Real protected names still deny.** A name that ends in the protected word or has a dot right after it (the file name the glob describes), a hidden name, a path with a slash, and a name of a file that exists in the project are judged as before.
- **Shell scripts are unchanged.** `.sh`, `.bash`, Makefiles and CI steps are still scanned with the stricter shell reading.
