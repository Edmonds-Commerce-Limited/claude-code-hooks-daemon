# Callout: a gh api GET is no remote branch delete, in a loop, a pipe, a timeout or a redirect

**Plan**: none (GitHub #851)
**Audience**: operators

`destructive_git` no longer refuses read-only `gh api` calls as a typed remote branch delete (R-GIT-PUSH-DELETE-REMOTE) in two shapes it could not fully parse. A redirect target holding an expansion (`J=1 && gh api repos/O/R/actions/jobs/$J/logs > $D/o.txt`) is a file name, not a `gh` argument, and is no longer read as an unknown method or endpoint. A `refs/heads/<name>` or `git/refs` word in the text (a `for r in refs/heads/x` value list, a query string) counts only together with a writing option (`-X`, `--method`, `-f`, `-F`, `--field`, `--raw-field`, `--input`), so a piped or `timeout`-wrapped GET in such a loop is allowed. Nothing that judges a real delete is loosened: `gh api -X DELETE` and `--method DELETE` stay refused in the same loop, pipe, timeout and redirect shapes, and an unresolvable method (`-X "$M"`) is still treated as a possible delete.
