# Callout: read-only reviewer dispatches are no longer refused by the cap

**Plan**: none
**Audience**: operators

For every project that sets `branches.wip.cap`: with the open branch pool over its cap, a sub-agent dispatch of a reviewer-style agent is no longer refused by R-BRANCH-WIP-CAP when its declared tools are only read-only tools and Bash (for example `code-reviewer`) and it is dispatched without worktree isolation. Dispatching it creates no branch. A branch the agent makes through Bash gets the same Bash cap check the main thread gets, with that check's known limits: it recognises only some branch-making commands. A dispatch that can write, any isolated dispatch, and a type with no readable definition are capped exactly as before (GitHub #780).
