# Callout: A read with gh api is not refused for the statements beside it

**Plan**: 00672

**Audience**: everyone whose agents read from the forge with gh api

A `gh api` read is no longer refused as a remote delete for the other statements of the same command. One call that deletes, writes or cannot be read keeps the whole command judged as before, wherever it stands. Every delete in the tests that was refused is refused as before.
