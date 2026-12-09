# Callout: a checkout of a clean directory from a ref is no longer denied

**Plan**: 00474
**Audience**: everyone

`git checkout <ref> -- <directory>` was denied by `R-GIT-CHECKOUT-DISCARD` even when nothing in the directory could be lost, because only absent paths and single tracked regular files were proven. The guard now lists the directory's files, from the working tree and the index, and proves each one as it proves a single file. Any untracked or ignored file, deleted tracked file, symlink, staged or unstaged change, or a directory of more than 5000 files still denies. Addresses issue 506.
