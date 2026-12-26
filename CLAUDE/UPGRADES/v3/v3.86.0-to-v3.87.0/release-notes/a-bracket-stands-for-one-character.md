# Callout: A bracket in a word always stands for one character

**Plan**: 00672

**Audience**: everyone

A test heading such as `run_case "[must-PASS] a"` was refused, in a script and as a command, when a protected file lay in the folder. The same held for a word like `[[:alpha:]]` (GitHub #1192). `secret_file_guard` now reads a bracket with a reversed range (`t-P`) or a named class as exactly one character, as the shell does.

**Still refused:** a star, and a protected name with one of its letters written as such a bracket. Nothing to do.
