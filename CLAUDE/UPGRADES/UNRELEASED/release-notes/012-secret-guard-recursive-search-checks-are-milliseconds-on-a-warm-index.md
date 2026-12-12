# Callout: The secret-file guard judges a recursive search in milliseconds on a warm link index

**Plan**: 00652
**Audience**: operators

A recursive read such as `grep -R x .` or `find . -exec cat {} +` made the secret-file guard re-check every directory under the project for a link into a protected path: about 340 ms over 36,000 directories, close to the guard's 2 second deadline on a loaded host, where it could deny an innocent command. The link index now keeps a kernel directory watch (inotify) on every directory it holds, so a warm check drains the watch and re-lists only the directories that changed: about 7 ms over the same tree, whatever its size. A link added, retargeted, removed or renamed is still seen by the very next judgement; if the watch cannot vouch for the index (queue overflow, a directory renamed or replaced, the root replaced, a mount or unmount anywhere on the host, a watch limit, a network, FUSE or overlay filesystem, a platform without inotify) the guard falls back to the full check and a background rebuild re-arms the watch, so the guard never judges from a stale index.

The first build of the index now also arms one watch per directory, about three times longer in the background (about 3 s over 40,000 directories). A very large tree can exceed the kernel's `fs.inotify.max_user_watches`; the index then stays unwatched and each recursive read costs what it did before.
