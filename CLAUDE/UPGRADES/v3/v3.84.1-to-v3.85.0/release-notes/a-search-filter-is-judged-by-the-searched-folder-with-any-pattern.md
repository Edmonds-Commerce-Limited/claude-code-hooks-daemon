# Callout: A search filter is judged by the searched folder with any pattern

**Plan**: 00672

**Audience**: everyone

**The secret file guard no longer refuses a recursive search with an include filter over a folder that holds no protected file when the pattern contains a quoted `|` or is given with `-e` (issue #214).** Such a search was already allowed with a plain pattern.

A search whose folder does hold a protected file is refused as before. That now includes a folder named behind a redirect such as `2>&1`.
