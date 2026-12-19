# Callout: a dotted identifier or id in source code is not a secret path

**Plan**: none (GitHub #969)
**Audience**: operators

`secret_file_guard` refused an Edit or Write of source in a non-shell language (`.go`, `.py`, `.ts`, `.js` and the rest) as R-SECRET-SCRIPT-AUTHOR when a dotted string id or member access held the protected word inside a longer identifier, for example a Go string id `gqaci.<word>s.local` matched by the shipped secret-named glob.

- **A dotted identifier is allowed.** A token with no slash, whose dot parts are all identifier-like and where every occurrence of the protected word runs on into a longer identifier, is a name in code and not a path. Only the dot-led secret-name pattern (a literal stem that begins with a dot, the `*.<word>*` shape) is affected; every other protected pattern, such as the vault-password stem, is judged as before.
- **Real protected names still deny.** A name that ends in the protected word or has a dot right after it (the file name the glob describes), a hidden name, and a path with a slash are judged as before.
- **A file of that name in the project denies.** The exemption does not apply when a file with that exact name exists in the edited file's directory, the hook's working directory or the project root, or when the project's protected-file index lists a protected file with that file name anywhere in the project. When the index is unavailable the guard does not fail closed: the identifier is allowed with an advisory saying it was not fully judged (the index of protected files was not available, so only the edited file's directory, the cwd and the project root were checked for a file of that name). A file found by those checks, or an index hit, still denies.
- **Shell scripts are unchanged.** `.sh`, `.bash`, Makefiles and CI steps are still scanned with the stricter shell reading.
