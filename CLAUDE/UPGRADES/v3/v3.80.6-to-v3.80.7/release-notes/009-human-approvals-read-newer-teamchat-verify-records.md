# Callout: human approvals read newer teamchat verify records

**Plan**: none (GitHub #906)
**Audience**: operators

teamchat v0.1.25 added six keys to a `teamchat verify` record (`fallback`, `link`, `re`, `re_quote`, `thread`, `thread_quote`). The daemon required the record's key set to match exactly, so every verified human approval was refused as unreadable. That covered branch deletes approved by a human, and every other approval read through `utils/human_approval.py`.

A record now needs all of the 13 keys the daemon reads, and any other key is ignored. Every check that binds an approval is unchanged: kind `verified`, version 1, the team, the event id, the room, the sender being a declared human, and each known key's type. A missing key still refuses.

No action is needed. An approval that was refused for this reason can be re-checked after upgrading.
