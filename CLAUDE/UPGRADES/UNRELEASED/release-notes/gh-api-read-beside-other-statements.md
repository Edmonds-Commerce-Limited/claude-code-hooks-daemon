# Callout: A read with gh api is not refused for the statements beside it

**Plan**: 00672

**Audience**: everyone whose agents read from the forge with gh api

A `gh api` read is no longer refused as a remote delete for the other statements of the same command, where every other statement runs only a program of a closed list and a value without quotes in the address stands in a named place. Any other line is judged as before, and so is one with a call that deletes, writes or cannot be read. Every delete in the tests that was refused is refused as before. The check takes up to 0.6 ms more processor time for such a command, measured on a shared machine.
