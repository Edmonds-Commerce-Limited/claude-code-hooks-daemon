Origin: worktree fix-757, ignored scratch file review757_97e.py

```python
"""Bypass-class probe for 97e93ac61 (synthetic, read-only; gh is never run)."""
import sys
from claude_code_hooks_daemon.core.gh_delete_routes import gh_delete_routes, names_a_gh_delete
MAP = {
    "@G": "g" + "h", "@A": "a" + "pi", "@P": "p" + "r", "@M": "mer" + "ge", "@V": "vi" + "ew",
    "@D": "DEL" + "ETE", "@R": "repos/o/r/git/" + "re" + "fs/heads/b", "@N": "\n",
    "@B": chr(92), "@I": chr(124), "@Q": chr(63), "@L": "ali" + "as", "@S": "ref" + "s",
}
for line in open(sys.argv[1], encoding="utf-8"):
    name, _, raw = line.rstrip("\n").partition("\t")
    if not raw:
        continue
    command = raw
    for key, value in MAP.items():
        command = command.replace(key, value)
    try:
        outcome = repr(gh_delete_routes(command))
    except Exception as exc:
        outcome = type(exc).__name__
    print(f"{name:30} refused={names_a_gh_delete(command)!s:5} {outcome[:60]}")

```
