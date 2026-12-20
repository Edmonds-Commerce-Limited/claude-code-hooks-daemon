# Callout: a string literal handed to a file-open or path-building call is a path

**Plan**: none (GitHub #972)
**Audience**: operators

The GitHub #969 exemption let a dotted, identifier-shaped token through in authored non-shell source (`.go`, `.py`, `.ts`, `.js` and the rest) when no file of that name existed yet. That also let a real file-name literal through when it was passed straight to a call that opens or builds a path, so `secret_file_guard` (R-SECRET-SCRIPT-AUTHOR) missed it.

- **A literal in a path call is judged as a path.** A string literal that is the argument of a known file-open or path-building call is judged against the protected patterns whatever its shape: Python `open(...)`, `os.path.join(...)`, `pathlib.Path(...)`, `Path(...) / "..."` and `.joinpath(...)`; Go `os.Open`, `os.ReadFile`, `os.WriteFile`, `filepath.Join(...)`; Node `fs.readFileSync`, `fs.writeFileSync`, `path.join(...)` and the other `fs` read, write and stream calls. A `"./" + "<name>"` concatenation is judged the same way.
- **Identifiers elsewhere stay allowed.** A dotted token used as a constant name, rule id, map key or log string, outside such a call, is still treated as #969 decided. A literal of a name that matches no protected pattern, inside `open(...)`, is allowed.
- **A dotted id prefix is an identifier (GitHub #969, reopened).** A Go table row, list or array whose first quoted string is an id prefix ending in a dot (a tool name, then the plural protected word, then a trailing dot) with the bare word as the second string was still refused. The token's trailing dot and the opening bracket attached to the quoted string are now set aside before it is judged, so the prefix, the full id and the bare word all pass. A name that spells the singular protected word then a dot, a path with a slash, and a real path-call literal still deny.
- **Scope.** The common call shapes are recognised; the guard does not try to follow a name through a variable or an obfuscated construction.
