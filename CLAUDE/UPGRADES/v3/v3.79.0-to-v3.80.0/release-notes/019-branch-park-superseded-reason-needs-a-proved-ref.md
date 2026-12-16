# Callout: a park that claims a branch is superseded must name and prove the superseding ref

**Plan**: 00665
**Audience**: everyone

`branch-park` accepted any single-line reason, including "superseded by the new work", with nothing behind the claim.

A reason containing the word "superseded" is now refused unless `--superseded-by <ref>` is given, and the ref is checked: it must exist, and it must already hold every commit of the branch. Park commits on the branch are ignored by that check, so a branch parked earlier can still be parked as superseded. A branch with commits the ref lacks is refused, and the message says how many.

Any other reason is unchanged, and `--clear` needs no ref.
