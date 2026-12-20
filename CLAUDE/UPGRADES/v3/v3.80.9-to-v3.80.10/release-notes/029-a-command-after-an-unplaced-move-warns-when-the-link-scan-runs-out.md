# Callout: a command after an unplaced move warns when the link scan runs out

**Plan**: none (GitHub #958)
**Audience**: operators

In a project too large to scan for links in full, some commands that read nothing protected were refused as R-SECRET-BASH-MENTION, naming an "unscanned" word. One example is `git -C <dir> add f && git -C <dir> commit -m "<multi-line message>" && git -C <dir> push`. When a command moves to a directory the guard cannot place, the guard scans the project for links. When that scan stopped on its cap or its deadline, every relative word read after the move was denied, including `git` itself.

- **A scan stopped on time or size warns; it does not deny.** The secret guard warns and never fails closed on what it could not judge. A word read after such a move is allowed, with an advisory that names the word and why the scan stopped. The same applies to a recursive read after the move. The budget stops are the scan's directory cap, too many places for a move to land, and a link index that overflowed, went stale or missed its verify deadline.
- **A literal protected path is still refused.** The command is checked again for literal protected names, so `cd "$dir" && cat <protected file>` is still denied.
- **Other stops still deny.** These are a directory the scan cannot list, a link whose target cannot be told, a CDPATH entry only the shell expands, and an unreadable or corrupt index. GitHub #965 tracks aligning them with the same rule.
