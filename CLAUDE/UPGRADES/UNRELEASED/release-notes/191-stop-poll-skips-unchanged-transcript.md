# Callout: a Stop that waits for an unflushed turn no longer re-parses an unchanged transcript

**Plan**: 00648
**Audience**: operators

When Claude Code has not yet flushed the current turn's text, the Stop handler
polls the transcript for up to three seconds. Each poll used to re-parse the
last megabyte of the transcript, so a long session made every such Stop
slower. A poll now re-parses only when the file has changed since the last
parse, and otherwise costs one file stat. On a 2,000-request transcript the
extra time a Stop spent fell from about 0.8 s to about 0.1 s. A Stop whose turn
is already flushed never polled and is unchanged.
