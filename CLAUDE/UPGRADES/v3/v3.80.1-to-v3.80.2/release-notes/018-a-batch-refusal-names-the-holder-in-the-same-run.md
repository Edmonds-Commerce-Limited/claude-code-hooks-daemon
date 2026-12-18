# Fix: a batch refusal names the holder that is in the same run

**Audience**: operators

`delete-branch` never deletes a branch together with its only holder, because that would lose the work. A batch such as `delete-branch --remote-only backup-1 backup-2`, where `backup-2` holds `backup-1`'s work, therefore refused `backup-1`, yet the refusal said it was "neither merged into the default nor held by a declared integration line or release/\* branch". That was untrue, and `backup-1` alone is deleted. The refusal now names the holder in the same run and says what to do: a branch and its only holder are never deleted together, so delete the branch on its own and keep the holder, or keep both. This applies to local and remote deletes. The remote wording also no longer omits the patch-equivalent route. No verdict changed; only the text.
