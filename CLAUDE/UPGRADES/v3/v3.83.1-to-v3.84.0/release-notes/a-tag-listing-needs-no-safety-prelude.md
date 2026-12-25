# Callout: a tag listing needs no safety prelude

**Plan**: 00672

**Audience**: everyone

**`git tag -l`, `git tag --contains <commit>` and a bare `git tag` no longer count as a write for `bash_safe_mode` and `verification_result_gate`.** With `only_with_mutator`, `git status; git tag -l 'v3*'` was refused for want of `set -euo pipefail`. A `git tag` that makes, moves or deletes a tag counts as before.
