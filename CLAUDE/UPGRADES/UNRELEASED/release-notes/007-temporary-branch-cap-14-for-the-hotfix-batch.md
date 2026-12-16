# Callout: this repository's open-branch cap is 14 until the v3.80.2 hotfix merges

**Plan**: 00558
**Audience**: operators

The daemon's own repository sets `branches.wip.cap: 14` for the duration of the v3.80.2 hotfix batch, on the owner's ruling, because the cap refused the reviews and removal votes that would have shrunk the pool. The final step of the release pull request returns it to the default of 10 by removing the `wip:` block; this callout is deleted in the same commit. Nothing changes for client projects: the default cap stays 10.
