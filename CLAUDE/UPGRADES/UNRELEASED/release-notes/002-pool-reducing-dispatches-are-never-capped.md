# Callout: dispatches that cannot add a branch are no longer refused by the cap

**Plan**: none
**Audience**: operators

For every project that sets `branches.wip.cap`: with the open branch pool over its cap, a sub-agent dispatch that cannot add a branch is no longer refused by R-BRANCH-WIP-CAP. That covers a reviewer-style agent whose declared tools are only read-only tools and Bash (for example `code-reviewer`) dispatched without worktree isolation, and the branch-removal vote's reviewer and decider agents while they hold no write tool, isolated or not. A branch or plan such an agent creates through Bash is still judged at that command. A dispatch that can write, an isolated dispatch of any other type, and a type with no readable definition are capped exactly as before (GitHub #780, #752).
