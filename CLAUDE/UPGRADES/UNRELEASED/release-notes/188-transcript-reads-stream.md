# Callout: transcript reads stream instead of loading whole

**Plan**: 00648
**Audience**: operators

The daemon no longer loads a Claude Code transcript into memory in one piece.
Transcripts grow to hundreds of megabytes, and the cost ledger's first read of
a long one used to peak at about 320 MB of daemon memory on a 105 MB
transcript; it now peaks at about 10 MB. The readers that look at the end of a
transcript (the last human prompt, the model-fallback scan, the goal-loop
detector, the Stop handlers) now read it backwards or forwards in small chunks,
so their memory no longer depends on how large the transcript is. The goal-loop
detector and the human-presence reader no longer split a record on Unicode line
separators, so a prompt containing one is now read correctly. A long-running
daemon on a big session needs noticeably less memory, and a seat that lost its daemon to a memory kill during
a long session has one cause fewer.
