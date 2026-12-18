# Callout: a safe chmod is no longer refused because a path looks like a mode

**Plan**: none (GitHub #791)
**Audience**: operators

For every project: `dangerous_permissions` (`R-CHMOD-WORLD-WRITABLE`) now judges a `chmod` on its mode operand only, the first word after its options. `chmod +x`, `chmod 755` and `chmod u+x,g+x` on a path holding a number such as `2107` are allowed again. A world-writable mode is still refused wherever the options place it (`-R`, `--`, quoted, under `sudo`, `find -exec` or `xargs`). A command whose quoting cannot be split into words, or whose chmod arguments hold a command substitution, is judged on its whole text as before (GitHub #791).
