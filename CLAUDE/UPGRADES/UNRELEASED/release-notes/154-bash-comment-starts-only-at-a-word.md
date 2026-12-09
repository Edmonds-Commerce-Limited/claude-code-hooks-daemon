# Callout: a `#` inside a word no longer ends the line for the Bash guards

**Plan**: 00474
**Audience**: operators

Addresses #609. The shared Bash lexer (`utils/linear_shlex.py`) started a comment at any unquoted `#`, as Python's
`shlex` does, so `${p#*|}`, `${x##y}`, `${#arr}` and `a#b` dropped the rest of their line. A quoted string spanning
lines after one then read as unbalanced, and `scratch_cap_guard` denied a command that creates no directory; a real
`mkdir` after `${x#y}` on the same line was missed. A comment now starts only where bash starts one: at the start of
a word, after unquoted whitespace or a metacharacter (`|&;()<>`). A real trailing `# comment` is still dropped, and
every guard that lexes Bash through this module reads such a command the same way.
