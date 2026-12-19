# Callout: `/release auto` names no bump, and a symbol after a release line refuses it

**Plan**: none (GitHub #658)
**Audience**: operators

A teamchat `/release` line now accepts `auto` in the bump position, meaning "no explicit bump" (the same as a bare `/release`). Only separator punctuation (`.`, `!`, a dash, a colon) may follow the arguments. An emoji or other symbol after them can ask, as `?` does, so the line is refused, and the refusal names the line to send. A refused line that still asks for a release, beside one that parses (`/release major` then `/release patch` with an emoji), refuses the whole message instead of being passed over as commentary; that includes a line whose first word is version-shaped (`3.0.0,`, `v1.2.3`, `1.2.3x`, full-width digits), a bare number alone on the line (`/release 3`), or a mode split by a space (`accept wip`). A line that opens with a number in a sentence (`/release 2 things to note`, `/release 3rd party`) is still commentary. A near-miss word such as `majro` gets a "did you mean" suggestion only when it is the last word on the line.
