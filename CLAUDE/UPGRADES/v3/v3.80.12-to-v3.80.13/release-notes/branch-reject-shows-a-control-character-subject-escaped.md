# Callout: branch-reject reviews a branch whose commit subject holds a control character

**Plan**: none (GitHub #1016)
**Audience**: operators

`branch-reject request` used to refuse a branch outright when one of its commit subjects held a control character, such as an ANSI colour escape from pasted type-checker output. Since `delete-branch` sends exactly such an unproven branch to `branch-reject`, both routes were closed and only the owner could remove it. The review prompt now shows the subject with each such character escaped (`\x1b[34m`, `\r`, `\u2028`), so the vote runs and the reviewer can still see what the character was. A control character in the requester's own reasons is still refused, since they can retype them, and so is one in a branch name or a file path.
