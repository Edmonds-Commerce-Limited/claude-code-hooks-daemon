# Callout: `cd sub || exit 1;` counts as a move that took effect

**Plan**: 00672

**Audience**: everyone

Behind `cd sub || exit 1;` nothing runs unless the change of directory worked. The guards now read it like `cd sub &&`, so a write to `../file` after it is judged from `sub` and no longer refused as a write outside the project. After `cd sub;` alone, the guards still allow for the case that the move failed. Nothing to do.
