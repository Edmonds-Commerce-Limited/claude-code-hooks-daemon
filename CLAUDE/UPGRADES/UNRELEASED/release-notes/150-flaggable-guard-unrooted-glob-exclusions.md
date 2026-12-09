# Callout: flaggable_content_channel_guard accepts exclusions of a glob with no fixed directory

**Plan**: 00474
**Audience**: operators

Addresses #598. A flaggable glob with a leading wildcard (`**/<name>-DETAIL*`) used to refuse every recursive
search in the checkout, because the guard only accepted exclusions of a literal directory. A recursive search is
now let through when it excludes that glob, written single-quoted: `rg -g '!**/<glob>'`, the Grep tool's
`glob: "!**/<glob>"`, `grep -r --exclude='<name>'` for a name pattern, or
`git grep PATTERN -- ':(exclude,glob)**/<glob>'` with every root at or below the working directory. Every flaggable
glob must still be covered, and the deny message prints the exact flag. A plain `':!**/<glob>'` is not accepted:
without `glob` magic git's `**/` needs a directory, so a top-level match would still be read. A short
`':!/<path>'` (exclude plus `top`) is no longer misread as relative to the working directory.
